"""Read-only query helpers backing the role dashboards (M09).

Flask-independent: plain functions over the ORM, no ``request`` /
``flash`` / route decorators, mirroring the other ``app/services``
modules. **Every function here is read-only** -- no locks, no writes.

Design rules (Part M09 sec. 7):

- all Student/Teacher ownership scoping is expressed in SQL, never by
  filtering an unscoped result later;
- ``Group -> Course -> Level`` and ``Group -> AcademicTerm`` are always
  eager-loaded;
- per-row membership / schedule lookups are replaced by grouped
  aggregates and a single batched schedule fetch;
- a Schedule occurrence is *operational* only when the Schedule, its
  Group, and that Group's AcademicTerm, Course, and Level are all active;
  a legacy inconsistent ancestor status is treated honestly as
  non-operational;
- an "eligible" Student/Teacher count requires the expected ``User.role``
  **and** an active ``User.status``.
"""

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import (
    AcademicStatus,
    AcademicTerm,
    Course,
    CourseReferenceBook,
    Enrollment,
    EnrollmentStatus,
    Group,
    GroupTeacherAssignment,
    GroupTeacherAssignmentStatus,
    Level,
    Schedule,
    User,
    UserRole,
    UserStatus,
    UploadedFile,
)
from app.models.course_document import CourseDocument
from app.models.group_curriculum import GroupCurriculum
from app.services.group_memberships import eligible_teacher_names_by_group
from app.services.schedule_occurrences import (
    current_or_next_occurrence,
    earliest_occurrence,
    slot_spec,
    upcoming_occurrences,
)

_ACTIVE = AcademicStatus.ACTIVE.value
_ENROLLMENT_ACTIVE = EnrollmentStatus.ACTIVE.value
_ASSIGNMENT_ACTIVE = GroupTeacherAssignmentStatus.ACTIVE.value
_USER_ACTIVE = UserStatus.ACTIVE.value


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------


def _schedule_context(schedule, group, *, use_room=False):
    """A plain dict of everything a dashboard template needs to describe
    one class occurrence -- so templates never touch the ORM. `group`
    must be an already eager-loaded row (``group.course.level`` and
    ``group.academic_term`` resolved)."""
    return {
        "group_name": group.name,
        "group_public_id": group.public_id,
        "course_title": group.course.title,
        "level_name": group.course.level.name,
        "term_name": group.academic_term.name,
        "location": schedule.location or (schedule.room.name if use_room and schedule.room else None),
        "day_of_week": schedule.day_of_week,
        "start_time": schedule.start_time,
        "end_time": schedule.end_time,
    }


def _group_is_operational(group):
    return (
        group.status == _ACTIVE
        and group.academic_term.status == _ACTIVE
        and group.course.status == _ACTIVE
        and group.course.level.status == _ACTIVE
    )


def _archived_ancestor_labels(group):
    return [
        label
        for label, ok in (
            ("Academic Term", group.academic_term.status == _ACTIVE),
            ("Course", group.course.status == _ACTIVE),
            ("Level", group.course.level.status == _ACTIVE),
            ("Group", group.status == _ACTIVE),
        )
        if not ok
    ]


def _active_schedules_by_group(group_ids, *, use_room=False):
    """`{group_id: [Schedule, ...]}` for every ACTIVE Schedule of the
    given groups, one query, ordered for display."""
    out = {}
    if not group_ids:
        return out
    query = Schedule.query.filter(
        Schedule.group_id.in_(group_ids), Schedule.status == _ACTIVE
    )
    if use_room:
        query = query.options(joinedload(Schedule.room))
    rows = query.order_by(Schedule.day_of_week, Schedule.start_time, Schedule.id).all()
    for row in rows:
        out.setdefault(row.group_id, []).append(row)
    return out


def _eligible_student_counts(group_ids):
    """`{group_id: count}` of ACTIVE Enrollment rows whose Student has
    role=student AND an active account -- one grouped aggregate."""
    if not group_ids:
        return {}
    rows = (
        db.session.query(Enrollment.group_id, func.count(Enrollment.id))
        .join(User, Enrollment.student_id == User.id)
        .filter(
            Enrollment.group_id.in_(group_ids),
            Enrollment.status == _ENROLLMENT_ACTIVE,
            User.role == UserRole.STUDENT.value,
            User.status == _USER_ACTIVE,
        )
        .group_by(Enrollment.group_id)
        .all()
    )
    return {gid: count for gid, count in rows}


# ---------------------------------------------------------------------------
# Administrator dashboard
# ---------------------------------------------------------------------------


def _role_counts(role):
    total = db.session.query(func.count(User.id)).filter(User.role == role).scalar()
    active = (
        db.session.query(func.count(User.id))
        .filter(User.role == role, User.status == _USER_ACTIVE)
        .scalar()
    )
    return {"total": total, "active": active, "suspended": total - active}


def admin_dashboard_stats():
    def _count(model, only_active=False):
        q = db.session.query(func.count(model.id))
        if only_active:
            q = q.filter(model.status == _ACTIVE)
        return q.scalar()

    return {
        # preserved keys (existing dashboard + test contract)
        "academic_terms_total": _count(AcademicTerm),
        "academic_terms_active": _count(AcademicTerm, only_active=True),
        "levels_total": _count(Level),
        "levels_active": _count(Level, only_active=True),
        "courses_total": _count(Course),
        "courses_active": _count(Course, only_active=True),
        # new in M09
        "groups_total": _count(Group),
        "groups_active": _count(Group, only_active=True),
        "students": _role_counts(UserRole.STUDENT.value),
        "teachers": _role_counts(UserRole.TEACHER.value),
        "active_enrollment_rows": db.session.query(func.count(Enrollment.id))
        .filter(Enrollment.status == _ENROLLMENT_ACTIVE)
        .scalar(),
        "active_teacher_assignment_rows": db.session.query(func.count(GroupTeacherAssignment.id))
        .filter(GroupTeacherAssignment.status == _ASSIGNMENT_ACTIVE)
        .scalar(),
    }


def _operational_schedules():
    """Every ACTIVE Schedule whose Group + AcademicTerm + Course + Level
    are all active, eager-loaded for display. Ownership: none (admin sees
    the whole center)."""
    return (
        Schedule.query.join(Group, Schedule.group_id == Group.id)
        .join(Course, Group.course_id == Course.id)
        .join(Level, Course.level_id == Level.id)
        .join(AcademicTerm, Group.academic_term_id == AcademicTerm.id)
        .options(
            joinedload(Schedule.group).joinedload(Group.course).joinedload(Course.level),
            joinedload(Schedule.group).joinedload(Group.academic_term),
        )
        .filter(
            Schedule.status == _ACTIVE,
            Group.status == _ACTIVE,
            Course.status == _ACTIVE,
            Level.status == _ACTIVE,
            AcademicTerm.status == _ACTIVE,
        )
        .order_by(Schedule.id)
        .all()
    )


def admin_operational_classes(now, cap=12):
    specs = [slot_spec(s, ref=_schedule_context(s, s.group)) for s in _operational_schedules()]
    return upcoming_occurrences(specs, now, cap=cap)


def admin_setup_indicators():
    """Setup health of the *operational* active Groups (Group + Course +
    Level + AcademicTerm all active):

    - ``operational_group_count``: how many such Groups exist -- so the
      dashboard can tell "an empty center" apart from "every group is
      fully configured";
    - ``missing_teacher``: those with no ACTIVE assignment to an active
      teacher-role account;
    - ``missing_schedule``: those with no ACTIVE Schedule row.

    At most three queries, independent of Group count.
    """
    groups = (
        db.session.query(Group.id, Group.public_id, Group.name, Course.title.label("course_title"))
        .join(Course, Group.course_id == Course.id)
        .join(Level, Course.level_id == Level.id)
        .join(AcademicTerm, Group.academic_term_id == AcademicTerm.id)
        .filter(
            Group.status == _ACTIVE,
            Course.status == _ACTIVE,
            Level.status == _ACTIVE,
            AcademicTerm.status == _ACTIVE,
        )
        .order_by(Group.name, Group.id)
        .all()
    )
    if not groups:
        return {"operational_group_count": 0, "missing_teacher": [], "missing_schedule": []}

    group_ids = [g.id for g in groups]
    with_eligible_teacher = {
        row[0]
        for row in db.session.query(GroupTeacherAssignment.group_id)
        .join(User, GroupTeacherAssignment.teacher_id == User.id)
        .filter(
            GroupTeacherAssignment.group_id.in_(group_ids),
            GroupTeacherAssignment.status == _ASSIGNMENT_ACTIVE,
            User.role == UserRole.TEACHER.value,
            User.status == _USER_ACTIVE,
        )
        .distinct()
        .all()
    }
    with_active_schedule = {
        row[0]
        for row in db.session.query(Schedule.group_id)
        .filter(Schedule.group_id.in_(group_ids), Schedule.status == _ACTIVE)
        .distinct()
        .all()
    }
    return {
        "operational_group_count": len(groups),
        "missing_teacher": [g for g in groups if g.id not in with_eligible_teacher],
        "missing_schedule": [g for g in groups if g.id not in with_active_schedule],
    }


def admin_dashboard(now):
    return {
        "stats": admin_dashboard_stats(),
        "operational_classes": admin_operational_classes(now),
        "setup": admin_setup_indicators(),
    }


# ---------------------------------------------------------------------------
# Teacher dashboard -- scoped to the Teacher's own ACTIVE assignments
# ---------------------------------------------------------------------------


def teacher_dashboard(teacher_id, now):
    assignments = (
        GroupTeacherAssignment.query.join(Group, GroupTeacherAssignment.group_id == Group.id)
        .options(
            joinedload(GroupTeacherAssignment.group)
            .joinedload(Group.course)
            .joinedload(Course.level),
            joinedload(GroupTeacherAssignment.group).joinedload(Group.academic_term),
        )
        .filter(
            GroupTeacherAssignment.teacher_id == teacher_id,
            GroupTeacherAssignment.status == _ASSIGNMENT_ACTIVE,
        )
        .order_by(Group.name, GroupTeacherAssignment.id)
        .all()
    )
    group_ids = [a.group_id for a in assignments]
    schedules_by_group = _active_schedules_by_group(group_ids)
    student_counts = _eligible_student_counts(group_ids)
    # A Student belongs to the dashboard once, even across assigned Groups.
    student_total = (db.session.query(func.count(func.distinct(Enrollment.student_id)))
        .join(User, Enrollment.student_id == User.id)
        .filter(Enrollment.group_id.in_(group_ids), Enrollment.status == _ENROLLMENT_ACTIVE,
                User.role == UserRole.STUDENT.value, User.status == _USER_ACTIVE)
        .scalar()) if group_ids else 0
    course_ids = {assignment.group.course_id for assignment in assignments}
    reference_books = set(db.session.query(CourseReferenceBook.course_id, CourseReferenceBook.kind)
        .join(UploadedFile, CourseReferenceBook.uploaded_file_id == UploadedFile.id)
        .filter(CourseReferenceBook.course_id.in_(course_ids), UploadedFile.extension == "pdf").all()) if course_ids else set()
    main_books = {row[0] for row in db.session.query(CourseDocument.course_id)
        .join(UploadedFile, CourseDocument.uploaded_file_id == UploadedFile.id)
        .filter(CourseDocument.course_id.in_(course_ids), UploadedFile.extension == "pdf")} if course_ids else set()
    group_books = {row.group_id: (row.course_id, row.extension == "pdf") for row in
        db.session.query(GroupCurriculum.group_id, GroupCurriculum.course_id, UploadedFile.extension)
        .outerjoin(UploadedFile, GroupCurriculum.uploaded_file_id == UploadedFile.id)
        .filter(GroupCurriculum.group_id.in_(group_ids))} if group_ids else {}

    cards, operational_specs = _build_membership_cards(
        assignments,
        group_of=lambda a: a.group,
        now=now,
        schedules_by_group=schedules_by_group,
        extra=lambda a: {
            "student_count": student_counts.get(a.group_id, 0),
            "course_public_id": a.group.course.public_id,
            "term_public_id": a.group.academic_term.public_id,
            "teacher_book_available": (a.group.course_id, "teacher_book") in reference_books,
            "workbook_available": (a.group.course_id, "workbook") in reference_books,
            "student_book_available": (group_books[a.group_id] == (a.group.course_id, True)
                                       if a.group_id in group_books else a.group.course_id in main_books),
        },
    )
    return {
        "cards": cards,
        "student_total": student_total,
        "next_class": earliest_occurrence(operational_specs, now),
        "upcoming": upcoming_occurrences(operational_specs, now),
    }


# ---------------------------------------------------------------------------
# Student dashboard -- scoped to the Student's own ACTIVE enrollments
# ---------------------------------------------------------------------------


def student_dashboard(student_id, now):
    from app.models import CourseReferenceBook
    enrollments = (
        Enrollment.query.join(Group, Enrollment.group_id == Group.id)
        .options(
            joinedload(Enrollment.group).joinedload(Group.course).joinedload(Course.level),
            joinedload(Enrollment.group).joinedload(Group.academic_term),
        )
        .filter(
            Enrollment.student_id == student_id,
            Enrollment.status == _ENROLLMENT_ACTIVE,
        )
        .order_by(Group.name, Enrollment.id)
        .all()
    )
    group_ids = [e.group_id for e in enrollments]
    schedules_by_group = _active_schedules_by_group(group_ids, use_room=True)
    teacher_names = eligible_teacher_names_by_group(
        [e.group_id for e in enrollments if _group_is_operational(e.group)]
    )

    cards, operational_specs = _build_membership_cards(
        enrollments,
        group_of=lambda e: e.group,
        now=now,
        schedules_by_group=schedules_by_group,
        extra=lambda e: {"teacher_names": teacher_names.get(e.group_id, ()), "enrollment_public_id": e.public_id,
                         "course_code": e.group.course.code},
        use_room=True,
    )
    # The same own-enrollment cards feed Home and Courses. Resolve book
    # availability once, with no per-card lookup or change to file access.
    public_ids = [card["group_public_id"] for card in cards]
    workbook_groups = {row[0] for row in db.session.query(Group.public_id)
        .join(CourseReferenceBook, CourseReferenceBook.course_id == Group.course_id)
        .filter(Group.public_id.in_(public_ids), CourseReferenceBook.kind == "workbook").all()} if public_ids else set()
    for card in cards:
        card["has_workbook"] = card["group_public_id"] in workbook_groups
    return {
        "cards": cards,
        "next_class": earliest_occurrence(operational_specs, now),
        "upcoming": upcoming_occurrences(operational_specs, now),
    }


def _build_membership_cards(rows, group_of, now, schedules_by_group, extra, *, use_room=False):
    """Shared assembly for the Teacher/Student per-membership cards.

    Returns ``(cards, operational_specs)`` where each card is a plain
    dict (no ORM objects reachable from the template beyond the display
    strings it already carries), and ``operational_specs`` is the flat
    list of :class:`SlotSpec` for every operational schedule, used for
    the combined next/upcoming lists.
    """
    cards = []
    operational_specs = []
    for row in rows:
        group = group_of(row)
        operational = _group_is_operational(group)
        group_schedules = schedules_by_group.get(group.id, [])
        specs = (
            [slot_spec(s, ref=_schedule_context(s, group, use_room=use_room)) for s in group_schedules]
            if operational
            else []
        )
        operational_specs.extend(specs)
        card = {
            "group_name": group.name,
            "group_public_id": group.public_id,
            "course_title": group.course.title,
            "level_name": group.course.level.name,
            "term_name": group.academic_term.name,
            "term_start": group.academic_term.start_date,
            "term_end": group.academic_term.end_date,
            "operational": operational,
            "archived_labels": [] if operational else _archived_ancestor_labels(group),
            "schedules": [
                {
                    "day_of_week": s.day_of_week,
                    "start_time": s.start_time,
                    "end_time": s.end_time,
                    "location": s.location,
                }
                for s in group_schedules
            ],
            "next_class": earliest_occurrence(specs, now) if operational else None,
        }
        card.update(extra(row))
        cards.append(card)
    return cards, operational_specs
