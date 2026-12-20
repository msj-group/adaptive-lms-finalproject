"""Read-only, role-scoped navigation workspaces; existing writes stay authoritative."""

import re

from app.services.query_presentation import render_query_page
from datetime import timedelta

from flask import Blueprint, abort, current_app, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from jinja2 import pass_context
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import AcademicTerm, Course, Enrollment, Group, Unit, User
from app.security.decorators import roles_required
from app.services.course_pdf import lesson_document, serve_pdf_page
from app.services.dashboard_queries import student_dashboard, teacher_dashboard
from app.services.schedule_occurrences import app_now, to_app_local

workspace_bp = Blueprint("workspace", __name__)


@workspace_bp.app_template_filter("empower_cover")
def empower_cover(title, level="", code=""):
    """Match known titles to bundled artwork, never use a course name as a path."""
    title, code = str(title or "").lower(), str(code or "").lower()
    if "empower" not in title and not re.match(r"^emp(?:ower)?[-_ ]?[abc]\d", code):
        return None
    if re.search(r"\b(american|first edition|1st edition)\b", title):
        return None
    for label in (title, code, str(level or "").lower()):
        label = re.sub(r"[-_]+", " ", label)
        match = re.search(r"(?<![a-z0-9])(?:emp(?:ower)?\s*)?(b1\s*(?:\+|plus)|a1|a2|b1|b2|c1)(?![a-z0-9+])", label)
        if match:
            value = match.group(1)
            return "b1-plus" if value.startswith("b1") and value != "b1" else value
        for name, slug in (("pre intermediate", "b1"), ("upper intermediate", "b2"),
                           ("intermediate", "b1-plus"), ("starter", "a1"),
                           ("elementary", "a2"), ("advanced", "c1")):
            if re.search(rf"\b{name}\b", label):
                return slug
    return None


def private_page(template, **context):
    response = current_app.make_response(render_query_page(template, **context))
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@workspace_bp.get("/workspace/search")
@roles_required("student", "teacher", "administrator", "researcher")
def search():
    """Live escaped HTML, or its native GET fallback; queries never write.

    Preview requests render no shell or collector and emit no page view or
    new research outcome. Never accept a role, account or provenance from args.
    """
    from app.services.search_terms import normalize_query
    from app.services.workspace_search import search_records
    norm = normalize_query(request.args.get("q", ""))
    sections = search_records(current_user.role, current_user.id, norm,
        current_app.config.get("RESEARCH_DATA_PROVENANCE", "study"), url_for)
    template = "workspace/_search_results.html" if request.args.get("preview") == "1" \
        else "workspace/search.html"
    return private_page(template, search_query=norm.text, search_sections=sections,
        searchable=norm.is_searchable,
        result_count=sum(len(section["items"]) for section in sections))


def _tz():
    return current_app.config.get("APP_TIMEZONE", "UTC")


@workspace_bp.get("/student/courses")
@roles_required("student")
def student_courses():
    from app.services.lesson_progress_queries import (student_group_progress,
        recently_opened, build_recent_view, DASHBOARD_GROUP_LIMIT, RECENTLY_OPENED_LIMIT)
    data = student_dashboard(current_user.id, app_now(_tz()))
    progress, truncated = student_group_progress(current_user.id) if data["cards"] else ([], False)
    recent = build_recent_view(recently_opened(current_user.id,
        group_public_ids=[card["group_public_id"] for card in data["cards"]]), _tz()) if data["cards"] else []
    return private_page("student/courses/index.html", cards=data["cards"], teacher=False,
                        progress_groups=progress, progress_truncated=truncated,
                        progress_group_cap=DASHBOARD_GROUP_LIMIT,
                        recent_lessons=recent, recent_cap=RECENTLY_OPENED_LIMIT,
                        tz_name=_tz(), today=app_now(_tz()).date(), active_nav="courses")


@workspace_bp.get("/student/courses/<group_public_id>")
@roles_required("student")
def student_course(group_public_id):
    from app.services.group_memberships import eligible_teacher_names_by_group
    from app.services.student_lessons import student_outline_group, outline_units
    from app.services.lesson_progress_queries import recently_opened
    group = student_outline_group(current_user.id, group_public_id)
    if group is None:
        abort(404)
    recent = recently_opened(current_user.id, limit=1, group_public_ids=[group_public_id])
    units = [] if recent else outline_units(group.id, current_user.id)
    destination = (recent[0][2], recent[0][0]) if recent else next(
        ((unit['public_id'], lesson['public_id']) for unit in units for lesson in unit['lessons']), None)
    if destination:
        response = redirect(url_for('student.lesson_detail', group_public_id=group_public_id,
            unit_public_id=destination[0], lesson_public_id=destination[1]))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    teacher_names = eligible_teacher_names_by_group([group.id]).get(group.id, ())
    return private_page("workspace/course.html", group=group,
                        units=units, teacher_names=teacher_names, active_nav="courses")


@workspace_bp.get("/teacher/groups")
@roles_required("teacher")
def teacher_groups():
    from app.services.teacher_group_directory import InvalidGroupFilter, teacher_group_directory
    now = app_now(_tz())
    data = teacher_dashboard(current_user.id, now)
    try:
        directory = teacher_group_directory(data["cards"], now.date(), request.args)
    except InvalidGroupFilter as error:
        abort(error.status_code)
    return private_page("teacher/groups.html", **directory,
                        tz_name=_tz(), today=now.date(), active_nav="groups")


@workspace_bp.get("/teacher/groups/<group_public_id>/workspace")
@roles_required("teacher")
def teacher_group(group_public_id):
    from app.blueprints.teacher.units import _group_is_operational, _teacher_group_or_404
    from app.models import Lesson
    group = _teacher_group_or_404(group_public_id)
    units = Unit.query.filter(Unit.in_group(group.id, group.course_id)).order_by(Unit.display_order, Unit.id).all()
    lessons = Lesson.query.join(Unit, Lesson.unit_id == Unit.id).filter(
        Unit.in_group(group.id, group.course_id)).order_by(Unit.display_order, Lesson.display_order, Lesson.id).all()
    by_unit = {}
    for lesson in lessons:
        by_unit.setdefault(lesson.unit_id, []).append(lesson)
    return private_page("workspace/teacher_group.html", group=group, units=units,
                        lessons_by_unit=by_unit, operational=_group_is_operational(group), active_nav="groups")


@workspace_bp.get("/teacher/groups/<group_public_id>/units/<unit_public_id>/lessons/<lesson_public_id>/preview")
@roles_required("teacher")
def lesson_preview(group_public_id, unit_public_id, lesson_public_id):
    from app.services.material_queries import student_visible_materials

    group, unit, lesson, visible = _lesson_preview_context(group_public_id, unit_public_id, lesson_public_id)
    materials = student_visible_materials(lesson.id, group.id) if visible else []
    return private_page("workspace/lesson_preview.html", group=group, unit=unit,
                        lesson=lesson, materials=materials, visible=visible,
                        course_document=lesson_document(lesson) if visible else None)


def _lesson_preview_context(group_public_id, unit_public_id, lesson_public_id):
    from app.blueprints.teacher.units import _group_is_operational, _teacher_group_or_404, _unit_for_group_or_404
    from app.blueprints.teacher.lessons import _lesson_for_unit_or_404
    from app.models import Lesson
    from app.services.curriculum_visibility import lesson_is_released
    group = _teacher_group_or_404(group_public_id)
    unit = _unit_for_group_or_404(group, unit_public_id, include_shared=True)
    lesson = _lesson_for_unit_or_404(unit, lesson_public_id)
    visible = _group_is_operational(group) and unit.status == "active" and (
        Lesson.query.join(Unit, Lesson.unit_id == Unit.id)
        .filter(Lesson.id == lesson.id, lesson_is_released(group.id)).first() is not None
    )
    return group, unit, lesson, visible


@workspace_bp.get(
    "/teacher/groups/<group_public_id>/units/<unit_public_id>/lessons/<lesson_public_id>"
    "/preview/document/<document_id>/pages/<int:page_number>"
)
@roles_required("teacher")
def lesson_preview_document_page(group_public_id, unit_public_id, lesson_public_id, document_id, page_number):
    _, _, lesson, visible = _lesson_preview_context(group_public_id, unit_public_id, lesson_public_id)
    document = lesson_document(lesson) if visible else None
    if (document is None or document.uploaded_file.public_id != document_id
            or not lesson.page_start <= page_number <= lesson.page_end):
        abort(404)
    return serve_pdf_page(document, page_number)


@workspace_bp.post("/teacher/material-preview")
@roles_required("teacher")
def material_preview():
    from app.services.material_content import sanitize_rich_text_html
    content = request.form.get("content_html", "")
    if len(content) > 100000:
        abort(413)
    response = jsonify(content_html=sanitize_rich_text_html(content) or "")
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@workspace_bp.get("/admin/students/<student_public_id>/enrollments")
@roles_required("administrator")
def student_enrollments(student_public_id):
    student = User.query.filter_by(public_id=student_public_id, role="student").filter(User.is_managed_account()).first_or_404()
    page = _page()
    rows = Enrollment.query.options(joinedload(Enrollment.group).joinedload(Group.course),
        joinedload(Enrollment.group).joinedload(Group.academic_term)).filter_by(
        student_id=student.id).order_by(Enrollment.created_at.desc(), Enrollment.id.desc()).paginate(
        page=page, per_page=25, error_out=False)
    return private_page("workspace/enrollments.html", student=student, rows=rows)


def _page():
    try:
        return max(1, min(100000, int(request.args.get("page", "1"))))
    except ValueError:
        return 1


@workspace_bp.get("/teacher/review")
@roles_required("teacher")
def review_queue():
    """Feedback is a comment, never an inferred grade or mastery decision."""
    from app.services.teacher_review_queries import review_page, review_view
    page = _page()
    kind = request.args.get("type", "")
    state = request.args.get("state", "pending")
    group_id = request.args.get("group", "")[:36]
    since = request.args.get("from", "")[:10]
    until = request.args.get("to", "")[:10]
    try:
        result, has_next = review_page(current_user.id, _tz(), page=page, kind=kind,
            state=state, group_id=group_id, since=since, until=until)
    except (ValueError, OverflowError):
        abort(400)
    rows = review_view(result, _tz(), url_for)
    groups = teacher_dashboard(current_user.id, app_now(_tz()))["cards"]
    return private_page("workspace/review_queue.html", rows=rows, groups=groups, page=page,
        has_next=has_next, selected_type=kind, selected_state=state, selected_group=group_id,
        since=since, until=until, tz_name=_tz(), active_nav="review")


@workspace_bp.get("/workspace/help")
@roles_required("student", "teacher", "administrator", "researcher")
def help_page():
    return _utility_redirect("help")


@workspace_bp.get("/workspace/preferences")
@roles_required("student", "teacher", "administrator", "researcher")
def preferences():
    return _utility_redirect("display")


def _utility_redirect(panel):
    home = {"student": "student.dashboard", "teacher": "teacher.dashboard",
            "administrator": "admin.dashboard", "researcher": "research.dashboard"}
    response = redirect(url_for(home[current_user.role], _utility=panel))
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@workspace_bp.app_context_processor
def workspace_context():
    return {"workspace_context": navigation_context, "workspace_local": lambda moment:
            to_app_local(_tz(), moment) if moment else None, "workspace_group_choices": group_choices,
            "workspace_nav_active": nav_active, "workspace_size": human_size,
            "workspace_calendar_weeks": calendar_weeks, "workspace_back": workspace_back_link,
            "workspace_is_section_root": workspace_is_section_root,
            "workspace_navigation": workspace_navigation,
            "workspace_breadcrumbs": workspace_breadcrumbs,
            "workspace_admin_navigation": admin_navigation,
            "workspace_mobile_shortcuts": mobile_shortcuts}


def mobile_shortcuts():
    """Owner-selected fixed destinations; shared predicates also own rail state."""
    definitions = {
        "student": [("Home", "student.dashboard", "dashboard", "nav_dashboard"),
            ("Courses", "workspace.student_courses", "book", "nav_courses"),
            ("Activities", "student.activities", "activity", "nav_activities"),
            ("Calendar", "student.calendar", "calendar", "nav_calendar")],
        "teacher": [("Home", "teacher.dashboard", "dashboard", None),
            ("Groups", "workspace.teacher_groups", "book", None),
            ("Review", "workspace.review_queue", "check", None),
            ("Attendance", "teacher.attendance_overview", "activity", None)],
        "administrator": [("Home", "admin.dashboard", "dashboard", None),
            ("Groups", "admin.groups_list", "book", None),
            ("Finance", "admin.student_accounts", "wallet", None),
            ("Messages", "messages.inbox", "message", None)],
        "researcher": [("Home", "research.dashboard", "dashboard", None),
            ("Exports", "research.exports", "file", None)],
    }
    finance_registers = {"admin.invoice_register", "admin.payments_overview",
        "admin.deleted_financial_records", "admin.financial_reports_index"}
    return [(label, target, icon, identity, nav_active(target) or
             label == "Finance" and (request.endpoint in finance_registers or
                                     (request.endpoint or "").startswith("admin.financial_report")))
            for label, target, icon, identity in definitions.get(current_user.role, [])]


def admin_navigation():
    """Static own-role navigation for shared Help/Display/Account pages."""
    if not current_user.is_authenticated or current_user.role != "administrator":
        return ()
    from app.blueprints.admin.navigation import ADMIN_NAV_SECTIONS
    return ADMIN_NAV_SECTIONS


def _workspace_page_match(path):
    """Match a same-role GET page; destination authorization remains authoritative."""
    from werkzeug.exceptions import HTTPException

    if not current_user.is_authenticated or not path.startswith("/") or path.startswith("//") \
            or "\\" in path or any(ord(char) < 32 for char in path):
        return None
    try:
        endpoint, args = current_app.url_map.bind_to_environ(request.environ).match(path, method="GET")
    except HTTPException:
        return None
    if endpoint in {"teacher.submission_detail", "teacher.speaking_submission_detail",
                    "teacher.group_assignments", "teacher.group_quizzes",
                    "teacher.group_listening", "teacher.group_speaking"}:
        return None  # Retired URLs redirect to their canonical workspace.
    if any(word in endpoint for word in ("download", "attachment", "audio", "photo", "stream", "login", "logout")):
        return None
    role = current_user.role
    own_blueprint = {"administrator": "admin", "researcher": "research"}.get(role, role)
    shared = {
        "student": {"workspace.student_courses", "workspace.student_course"},
        "teacher": {"workspace.teacher_groups", "workspace.teacher_group", "workspace.lesson_preview", "workspace.review_queue"},
        "administrator": {"workspace.student_enrollments"},
    }
    allowed = endpoint.startswith(own_blueprint + ".") or endpoint in {"account.settings", "workspace.search"} \
        or endpoint.startswith(("messages.", "notifications.")) and role in ("student", "teacher", "administrator", "researcher") \
        or endpoint in shared.get(role, set())
    return (endpoint, args) if allowed else None


@pass_context
def workspace_breadcrumbs(context, page_title):
    """Build a hierarchy from registered pages and already-authorized render data.

    No extra queries, raw identifiers as labels, referrers or stored history.
    Unknown ancestors are omitted rather than inventing a destination.
    """
    from app.blueprints.auth.routes import home_endpoint_for
    from werkzeug.routing import BuildError

    if not current_user.is_authenticated:
        return []
    endpoint = request.endpoint or ""
    role = current_user.role
    home = home_endpoint_for(current_user)
    if endpoint == home:
        return []
    sections = {
        "student": [("My courses", "workspace.student_courses"), ("Activities", "student.activities"),
            ("My records", "student.records"), ("Attendance", "student.attendance_list"),
            ("Grades", "student.grades_list"), ("Calendar", "student.calendar"),
            ("Announcements", "student.announcements_list"), ("Discussions", "student.discussions_overview")],
        "teacher": [("My groups", "workspace.teacher_groups"), ("Activities", "teacher.activities"),
            ("Review queue", "workspace.review_queue"), ("Attendance", "teacher.attendance_overview"),
            ("Gradebook", "teacher.gradebook_overview"), ("Calendar", "teacher.calendar"),
            ("Announcements", "teacher.announcements_feed"), ("Discussions", "teacher.discussions_overview")],
        "researcher": [("Exports", "research.exports")],
    }
    if role == "administrator":
        from app.blueprints.admin.navigation import ADMIN_NAV_SECTIONS
        sections[role] = [(item["label"], item["endpoint"]) for section in ADMIN_NAV_SECTIONS
                          for item in section["links"] if item.get("endpoint")]
    destinations = sections.get(role, []) + [("Messages", "messages.inbox"),
        ("Notifications", "notifications.inbox"), ("Account", "account.settings"), ("Search", "workspace.search")]
    labels = {target: label for label, target in destinations}
    labels.update({"student.group_units": "Lessons", "teacher.group_units": "Units & lessons",
        "teacher.group_activities": "Activities", "teacher.group_attendance": "Attendance",
        "teacher.group_gradebook": "Gradebook", "teacher.group_announcements": "Announcements"})
    crumbs = [dict(label="Home", url=url_for(home), owned=True)]

    def add(label, target, owned=True, **params):
        if not label or target == endpoint:
            return
        try:
            link = url_for(target, **params)
        except BuildError:
            return
        if _workspace_page_match(link.split("?", 1)[0]) and all(crumb["url"] != link for crumb in crumbs):
            crumbs.append(dict(label=label, url=link, owned=owned))

    def value(item, name):
        return item.get(name) if isinstance(item, dict) else getattr(item, name, None)

    def object_label(args):
        identity = next((args[key] for key in ("lesson_public_id", "material_public_id", "question_public_id",
            "attempt_public_id", "quiz_public_id", "assignment_public_id", "listening_public_id", "speaking_public_id",
            "unit_public_id", "student_public_id", "teacher_public_id", "configuration_public_id", "public_id", "group_public_id")
            if args.get(key)), None)
        for name in ("lesson", "unit", "quiz", "assignment", "listening", "speaking",
                     "student", "teacher", "course", "level", "academic_term", "room", "configuration", "group"):
            item = context.get(name)
            public_id = value(item, "public_id")
            if public_id and public_id == identity:
                return value(item, "title") or value(item, "name") or value(item, "full_name")
        return None

    args = request.view_args or {}
    group_id = args.get("group_public_id")
    teacher_activity = role == "teacher" and (
        nav_active("teacher.activities") or bool(group_id) and nav_active("workspace.review_queue"))
    if teacher_activity:
        add("Activities", "teacher.activities", **({"group": group_id} if group_id else {}))
    elif group_id and role in ("student", "teacher"):
        add("My courses" if role == "student" else "My groups",
            "workspace.student_courses" if role == "student" else "workspace.teacher_groups")
        group_label = object_label({"group_public_id": group_id})
        if not group_label:
            for name in ("quiz", "assignment", "listening", "speaking"):
                group_label = value(context.get(name), "group_name")
                if group_label:
                    break
        add(group_label or "Group", "workspace.student_course" if role == "student" else "workspace.teacher_group",
            owned=not bool(group_label), group_public_id=group_id)
        if role == "student" and nav_active("student.activities"):
            add("Activities", "student.activities", group=group_id)
    else:
        for label, target in destinations:
            if nav_active(target) or target == "teacher.gradebook_overview" and "grade" in endpoint:
                add(label, target)
                break
    parents = []
    path = request.path.rstrip("/").rsplit("/", 1)[0]
    while path:
        match = _workspace_page_match(path)
        if match:
            target, params = match
            label = labels.get(target) or object_label(params)
            if label and not (teacher_activity and target in {"workspace.teacher_groups", "workspace.teacher_group"}):
                parents.append((label, target, params, target in labels))
        path = path.rsplit("/", 1)[0]
    for label, target, params, owned in reversed(parents):
        add(label, target, owned=owned, **params)
    crumbs.append(dict(label=str(page_title).strip() or "Page", url=None, owned=False))
    return crumbs


def _workspace_previous_page():
    """Accept only a same-origin, same-role registered GET page as an origin."""
    from urllib.parse import urlsplit

    try:
        previous = urlsplit(request.referrer or "")
        current = urlsplit(request.url)
        if (previous.netloc == current.netloc and previous.scheme == current.scheme
                and not previous.username and not previous.password
                and len(previous.query) <= 2048
                and (previous.path, previous.query) != (current.path, current.query)
                and not any(ord(char) < 32 for char in previous.query)
                and _workspace_page_match(previous.path)):
            return previous.path + ("?" + previous.query if previous.query else "")
    except ValueError:
        pass
    return None


def workspace_navigation():
    """Ephemeral tab navigation is isolated by account and authentication version.

    The opaque scope exposes neither identity nor credentials. No server session,
    database, collector, or business record is changed by navigation metadata.
    """
    import hashlib
    import hmac

    if not current_user.is_authenticated:
        return {}
    identity = f"workspace-navigation:v1:{current_user.public_id}:{current_user.auth_version}:{current_user.role}"
    secret = current_app.secret_key
    scope = hmac.new(secret.encode() if isinstance(secret, str) else secret,
                     identity.encode(), hashlib.sha256).hexdigest()[:32]
    return {"scope": scope, "previous": _workspace_previous_page(),
            "get": request.method == "GET"}


def workspace_is_section_root():
    """One presentation predicate for main-section Back and bell visibility."""
    if not current_user.is_authenticated:
        return False
    role = current_user.role
    section_roots = {
        "student.dashboard", "workspace.student_courses", "student.activities", "student.records",
        "student.attendance_list", "student.grades_list", "student.calendar", "student.announcements_list",
        "student.discussions_overview", "teacher.dashboard", "workspace.teacher_groups", "teacher.activities",
        "workspace.review_queue", "teacher.attendance_overview", "teacher.gradebook_overview",
        "teacher.calendar", "teacher.announcements_feed", "teacher.discussions_overview",
        "research.dashboard", "research.sessions", "research.exports", "research.configurations",
        "research.exclusions", "research.storage", "research.activity_log", "research.collection_quality", "research.manage",
        "account_preview.index",
        "admin.dashboard", "messages.inbox", "notifications.inbox", "account.settings", "workspace.search",
    }
    if role == "administrator":
        from app.blueprints.admin.navigation import ADMIN_NAV_SECTIONS
        section_roots.update(item["endpoint"] for section in ADMIN_NAV_SECTIONS
                             for item in section["links"] if item.get("endpoint"))
    return request.endpoint in section_roots and not request.view_args


def workspace_back_link():
    """Return a registered parent as the safe no-script/direct-entry fallback.

    JavaScript enhances this native link from an ephemeral per-tab trail; using
    the referrer as the fallback would create A -> B -> A -> B loops. Ordinary
    links preserve activity save/leave guards and destination authorization.
    """
    from app.blueprints.auth.routes import home_endpoint_for

    if not current_user.is_authenticated or workspace_is_section_root():
        return None
    home = home_endpoint_for(current_user)
    role = current_user.role
    teacher_activity = role == "teacher" and (
        nav_active("teacher.activities") or bool((request.view_args or {}).get("group_public_id"))
        and nav_active("workspace.review_queue"))

    parent = request.path.rstrip("/").rsplit("/", 1)[0]
    while parent:
        match = _workspace_page_match(parent)
        if match and not (teacher_activity and match[0] in {"workspace.teacher_groups", "workspace.teacher_group"}):
            return parent
        parent = parent.rsplit("/", 1)[0]
    if role in ("student", "teacher") and (request.view_args or {}).get("group_public_id"):
        if teacher_activity:
            return url_for("teacher.activities", group=request.view_args["group_public_id"])
        return url_for("workspace.student_course" if role == "student" else "workspace.teacher_group",
                       group_public_id=request.view_args["group_public_id"])
    return url_for(home)


def calendar_weeks(days, start, end):
    """Presentation dates only; all entries arrive from authorized calendar queries."""
    from app.services.calendar_queries import MAX_RANGE_DAYS
    if not start or not end or (end - start).days not in range(MAX_RANGE_DAYS):
        return []
    by_date = {day["date"] if isinstance(day, dict) else day.date:
               day["rows"] if isinstance(day, dict) else day.rows for day in days}
    weeks = []
    cursor = start - timedelta(days=start.weekday())
    while cursor <= end:
        week = []
        for offset in range(7):
            day = cursor + timedelta(days=offset)
            week.append({"date": day, "rows": by_date.get(day, []), "in_range": start <= day <= end})
        weeks.append(week)
        cursor += timedelta(days=7)
    return weeks


def human_size(value):
    from decimal import Decimal
    amount = Decimal(value or 0)
    unit = "B"
    for candidate in ("B", "KiB", "MiB", "GiB", "TiB"):
        unit = candidate
        if abs(amount) < 1024 or candidate == "TiB":
            break
        amount /= 1024
    return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"


def nav_active(target):
    endpoint = request.endpoint or ""
    if endpoint == target:
        return True
    if target.startswith("research."):
        families = {"research.sessions": ("research.session_detail",),
            "research.exports": ("research.export_",),
            "research.configurations": ("research.configuration_",)}
        return any(endpoint.startswith(prefix) for prefix in families.get(target, ()))
    if target == "workspace.student_courses":
        return endpoint in {"workspace.student_course", "student.group_units"} or endpoint.startswith(("student.lesson_", "student.material_"))
    if target == "student.activities":
        return endpoint.startswith(("student.quiz_", "student.assignment_", "student.listening_", "student.speaking_"))
    if target == "student.records":
        return endpoint == "student.episode_records"
    if target == "student.attendance_list":
        return endpoint.startswith("student.") and "attendance" in endpoint
    if target == "student.grades_list":
        return endpoint.startswith("student.") and "grade" in endpoint
    if target == "student.announcements_list":
        return endpoint.startswith("student.") and "announcement" in endpoint
    if target == "student.discussions_overview":
        return endpoint.startswith("student.discussions_")
    if target == "messages.inbox":
        return request.blueprint == "messages"
    if target == "workspace.review_queue":
        return endpoint.startswith(("teacher.submission_", "teacher.assignment_submissions",
            "teacher.speaking_submission", "teacher.speaking_feedback", "teacher.quiz_attempt",
            "teacher.listening_attempt"))
    if target == "teacher.attendance_overview":
        return endpoint.startswith("teacher.") and "attendance" in endpoint
    if target == "teacher.activities":
        return endpoint.startswith("teacher.") and not nav_active("workspace.review_queue") and (
            any(token in endpoint for token in ("assignment", "quiz", "question", "listening", "speaking"))
            or endpoint in {"teacher.activities", "teacher.group_activities"})
    if target == "workspace.teacher_groups":
        return endpoint in {"workspace.teacher_group", "workspace.lesson_preview"} or (
            endpoint.startswith("teacher.") and any(token in endpoint for token in ("unit", "lesson", "material", "progress")))
    if target == "admin.student_accounts":
        return endpoint in {"admin.student_accounts", "admin.student_financial_record", "admin.student_money_new", "admin.student_money_preview",
            "admin.student_document_correct", "admin.student_document_detail", "admin.student_financial_history", "admin.student_account_receipt"}
    if target == "admin.students_list":
        return endpoint.startswith("admin.student_") and not nav_active("admin.student_accounts") or endpoint == "workspace.student_enrollments"
    families = {"admin.academic_terms_list":"admin.academic_term", "admin.levels_list":"admin.level",
        "admin.courses_list":"admin.course", "admin.teachers_list":"admin.teacher", "admin.groups_list":"admin.group",
        "admin.rooms_list":"admin.room", "admin.schedules_overview":"admin.schedule", "admin.attendance_overview":"admin.attendance",
        "admin.gradebook_overview":"admin.grade", "admin.announcements_overview":"admin.announcement",
        "admin.financial_reports_index":"admin.financial_report"}
    if target == "admin.groups_list":
        return (endpoint.startswith("admin.group") and endpoint != "admin.group_schedules") or "enrollment" in endpoint and endpoint.startswith("admin.")
    if target == "admin.schedules_overview":
        return endpoint.startswith("admin.schedule") or endpoint == "admin.group_schedules"
    return endpoint.startswith(families[target]) if target in families else False


def group_choices():
    if not current_user.is_authenticated or current_user.role != "administrator":
        return []
    if not hasattr(g, "workspace_group_choices"):
        g.workspace_group_choices = db.session.query(Group.public_id, Group.name,
            Course.title, AcademicTerm.name.label("term_name")).join(Course, Course.id == Group.course_id).join(
            AcademicTerm, AcademicTerm.id == Group.academic_term_id).order_by(Group.name, Course.title, Group.id).limit(500).all()
    return g.workspace_group_choices


def navigation_context():
    """No private queries for login, errors, Researcher pages or unrelated objects."""
    if hasattr(g, "workspace_context"):
        return g.workspace_context
    context = None
    args = request.view_args or {}
    endpoint = request.endpoint or ""
    if current_user.is_authenticated and current_user.role in ("student", "teacher") and args.get("group_public_id"):
        group_id = args["group_public_id"]
        if current_user.role == "student":
            from app.services.student_lessons import student_outline_group
            group = student_outline_group(current_user.id, group_id)
            tabs = [("Overview", "workspace.student_course", {}), ("Lessons", "student.group_units", {}),
                    ("Activities", "student.activities", {"course": group.course.public_id, "group": group_id} if group else {}),
                    ("Discussions", "student.discussions_group", {})]
        else:
            from app.blueprints.teacher.units import _teacher_group_or_404
            group = _teacher_group_or_404(group_id)
            section = ("Content" if any(token in endpoint for token in ("unit", "lesson", "material")) else
                "Activities" if any(token in endpoint for token in ("assignment", "quiz", "question", "listening", "speaking", "submission", "activities")) else
                "Class records" if any(token in endpoint for token in ("attendance", "grade", "progress")) else
                "Communication" if any(token in endpoint for token in ("announcement", "discussion")) else "Overview")
            sections = [("Overview", "workspace.teacher_group"), ("Content", "teacher.group_units"),
                ("Activities", "teacher.group_activities"), ("Class records", "teacher.group_attendance"),
                ("Communication", "teacher.group_announcements")]
            tabs = {
                "Overview": [],
                "Content": [("Course outline", "workspace.teacher_group", {"_anchor": "group-content"})],
                "Activities": [],
                "Class records": [("Attendance", "teacher.group_attendance", {}), ("Gradebook", "teacher.group_gradebook", {}),
                                  ("Progress", "teacher.group_progress", {})],
                "Communication": [("Announcements", "teacher.group_announcements", {}), ("Discussions", "teacher.discussions_group", {})],
            }[section]
        if group:
            links = []
            for label, target, extra in tabs:
                params = extra if target == "student.activities" else {"group_public_id": group_id, **extra}
                families = {"Content": ("unit", "lesson", "material"), "Lessons": ("unit", "lesson", "material"),
                    "Assignments": ("assignment", "submission"), "Quizzes": ("quiz", "question"),
                    "Listening": ("listening",), "Speaking": ("speaking",), "Attendance": ("attendance",),
                    "Gradebook": ("grade",), "Progress": ("progress",), "Announcements": ("announcement",),
                    "Discussions": ("discussion",)}
                active = endpoint == target or any(token in endpoint for token in families.get(label, ()))
                if label == "Quizzes" and "listening" in endpoint:
                    active = False
                if label == "Assignments" and "speaking" in endpoint:
                    active = False
                links.append(dict(label=label, url=url_for(target, **params), active=active))
            context = dict(title=group.name, subtitle=group.course.title + " · " + group.academic_term.name,
                course_title=group.course.title, course_public_id=group.course.public_id, group_public_id=group_id,
                term_name=group.academic_term.name,
                parent=url_for("workspace.student_courses" if current_user.role == "student" else "workspace.teacher_groups"),
                parent_label="My courses" if current_user.role == "student" else "My groups", tabs=links)
            if current_user.role == "teacher":
                context["sections"] = [dict(label=label, url=url_for(target, group_public_id=group_id),
                    active=label == section) for label, target in sections]
    elif current_user.is_authenticated and current_user.role == "administrator":
        student_id = args.get("student_public_id") or (args.get("public_id") if endpoint.startswith("admin.student_") else None)
        if student_id:
            student = User.query.filter_by(public_id=student_id, role="student").filter(User.is_managed_account()).first()
            if student:
                tabs = [("Overview", "admin.student_detail", {"public_id": student_id}),
                    ("Enrollments", "workspace.student_enrollments", {"student_public_id": student_id}),
                    ("Finance", "admin.student_financial_record", {"student_public_id": student_id}),
                    ("Financial history", "admin.student_financial_history", {"student_public_id": student_id}),
                    ("Account history", "admin.operational_history", {"kind": "student", "public_id": student_id})]
                context = dict(title=student.full_name, subtitle="Student account", parent=url_for("admin.students_list"),
                    parent_label="Students", tabs=[dict(label=label, url=url_for(target, **params), active=endpoint == target or label == "Finance" and nav_active("admin.student_accounts") and endpoint != "admin.student_financial_history")
                    for label, target, params in tabs])
        group_id = args.get("group_public_id") or (args.get("public_id") if endpoint.startswith("admin.group_") else None)
        if not context and group_id:
            group = Group.query.options(joinedload(Group.course), joinedload(Group.academic_term)).filter_by(public_id=group_id).first()
            if group:
                tabs = [("Overview", "admin.group_detail", {"public_id": group_id}),
                    ("Members & staff", "admin.group_members", {"group_public_id": group_id}),
                    ("Schedule", "admin.group_schedules", {"group_public_id": group_id}),
                    ("Attendance", "admin.attendance_overview", {"group": group_id}),
                    ("Grades", "admin.gradebook_overview", {"group": group_id}),
                    ("History", "admin.operational_history", {"kind": "group", "public_id": group_id})]
                context = dict(title=group.name, subtitle=group.course.title + " · " + group.academic_term.name,
                    parent=url_for("admin.groups_list"), parent_label="Groups", tabs=[dict(label=label,
                    url=url_for(target, **params), active=endpoint == target) for label, target, params in tabs])
    g.workspace_context = context
    return context
