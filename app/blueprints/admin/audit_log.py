"""Administrator read access to preserved application audit events."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app, render_template, request
from sqlalchemy import case, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased

from app.blueprints.admin import admin_bp
from app.blueprints.admin.finance_registers import local_moment
from app.extensions import db
from app.models import (AcademicRevision, AccountRevision, Enrollment, EnrollmentEvent,
                        FinancialRevision, Group, Room, Schedule, SchedulingRevision, User)
from app.security.decorators import roles_required


CATEGORIES = {
    "account": "Accounts",
    "enrollment": "Enrollment",
    "schedule": "Schedules and rooms",
    "academic": "Grades, attendance and feedback",
    "financial": "Financial corrections",
}
PAGE_SIZE = 30


def _event(model, category, action, subject, identity, renamed_to=None):
    return select(
        model.created_at.label("at"), model.id.label("event_id"), model.actor_id,
        literal(category).label("category"), action.label("action"),
        subject.label("subject"), identity.label("identity"),
        (renamed_to if renamed_to is not None else literal(None)).label("renamed_to"),
    ).select_from(model)


def _sources():
    target = aliased(User)
    account_name = func.coalesce(AccountRevision.before_snapshot["full_name"].as_string(), target.full_name)
    account_email = func.coalesce(AccountRevision.before_snapshot["email"].as_string(), target.email)
    account_action = case(
        (AccountRevision.action == "password", "Password changed"),
        (AccountRevision.action == "profile", "Profile changed"),
        (AccountRevision.action == "status", case(
            (AccountRevision.after_snapshot["status"].as_string() == "active", "Account reactivated"),
            (AccountRevision.after_snapshot["status"].as_string() == "suspended", "Account suspended"),
            else_="Account status changed",
        )),
        else_=AccountRevision.action,
    )
    student_name = target.full_name
    academic_action = case(
        (AcademicRevision.grade_record_id.is_not(None), "Grade correction"),
        (AcademicRevision.attendance_record_id.is_not(None), "Attendance correction"),
        else_="Feedback correction",
    )

    return {
        "account": _event(AccountRevision, "account", account_action, account_name, account_email,
                          AccountRevision.after_snapshot["email"].as_string())
        .join(target, target.id == AccountRevision.user_id),
        "enrollment": _event(EnrollmentEvent, "enrollment", EnrollmentEvent.action, student_name, target.email)
        .join(Enrollment, Enrollment.id == EnrollmentEvent.enrollment_id).join(target, target.id == Enrollment.student_id),
        "schedule": _event(SchedulingRevision, "schedule", SchedulingRevision.action,
                           func.coalesce(Room.name, Group.name), func.coalesce(Room.public_id, Schedule.public_id))
        .outerjoin(Room, Room.id == SchedulingRevision.room_id)
        .outerjoin(Schedule, Schedule.id == SchedulingRevision.schedule_id).outerjoin(Group, Group.id == Schedule.group_id),
        "academic": _event(AcademicRevision, "academic", academic_action, student_name, target.email)
        .join(Enrollment, Enrollment.id == AcademicRevision.enrollment_id).join(target, target.id == Enrollment.student_id),
        "financial": _event(FinancialRevision, "financial", FinancialRevision.action, student_name, target.email)
        .join(target, target.id == FinancialRevision.student_id),
    }


def _parse_day(raw):
    try:
        day = date.fromisoformat(raw)
        if 2000 <= day.year <= 9998:
            return day
    except ValueError:
        pass
    return None


def _utc_start(day):
    local = ZoneInfo(current_app.config["APP_TIMEZONE"])
    return datetime.combine(day, time.min, local).astimezone(timezone.utc).replace(tzinfo=None)


@admin_bp.get("/audit")
@roles_required("administrator")
def audit_log():
    category = request.args.get("category", "")
    category = category if category in CATEGORIES else ""
    search = request.args.get("q", "").strip()[:120]
    start = _parse_day(request.args.get("from", ""))
    stop = _parse_day(request.args.get("to", ""))
    page = max(1, min(request.args.get("page", 1, type=int), 1000))

    sources = _sources()
    events = (sources[category] if category else union_all(*sources.values())).subquery()
    actor = aliased(User)
    query = select(events, actor.full_name.label("actor")).outerjoin(actor, actor.id == events.c.actor_id)
    if start:
        query = query.where(events.c.at >= _utc_start(start))
    if stop:
        query = query.where(events.c.at < _utc_start(stop + timedelta(days=1)))
    if search:
        query = query.where(or_(events.c.subject.icontains(search, autoescape=True),
                                events.c.identity.icontains(search, autoescape=True),
                                events.c.renamed_to.icontains(search, autoescape=True),
                                actor.full_name.icontains(search, autoescape=True),
                                events.c.action.icontains(search, autoescape=True)))
    query = query.order_by(events.c.at.desc(), events.c.category, events.c.event_id.desc())
    entries = db.session.execute(query.limit(PAGE_SIZE + 1).offset((page - 1) * PAGE_SIZE)).mappings().all()
    return render_template(
        "admin/audit_log.html", entries=entries[:PAGE_SIZE], categories=CATEGORIES, category=category,
        search=search, start=start, stop=stop, page=page, has_next=len(entries) > PAGE_SIZE and page < 1000,
        local_moment=local_moment,
    )
