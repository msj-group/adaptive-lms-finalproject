from app.services.query_presentation import render_query_page
from datetime import datetime, timezone

from flask import abort, current_app, g, jsonify, make_response, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from app.blueprints.student import student_bp
from app.extensions import db
from app.models import UserRole
from app.security.decorators import roles_required
from app.services.assignment_queries import DASHBOARD_DEADLINE_CAP
from app.services.announcement_queries import (
    DASHBOARD_PREVIEW_CAP,
    build_reader_view,
    student_dashboard_preview,
)
from app.services.dashboard_queries import student_dashboard
from app.services.lesson_progress_queries import (
    DASHBOARD_GROUP_LIMIT,
    continue_learning,
    student_group_progress,
)
from app.services.schedule_occurrences import app_now, utc_reference_now
from app.services.student_home_feedback import recent_student_feedback


def private_redirect(target):
    """Keep personalized compatibility redirects out of browser/shared caches."""
    response = redirect(target, code=303)
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


def private_no_store(template, **context):
    """Render `template` with the two headers every personal, time-gated
    Student page must carry.

    ``private, no-store`` because the content is per-Student and gated on
    a moment in time -- an Assignment can stop being visible, and a
    Student's own browser or an intermediary must not keep serving the
    old page. ``Vary: Cookie`` so a cache can never hand one session's
    page to another.

    Defined here rather than in ``student/assignments.py`` so both can
    share it without a circular import: this module imports nothing from
    ``student.assignments``, and ``__init__`` loads ``routes`` first.
    """
    response = make_response(render_query_page(template, **context))
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@student_bp.route("/project-welcome", methods=["GET", "POST"])
@roles_required(UserRole.STUDENT.value)
def project_welcome():
    from app.security.account_preview import is_preview_request
    from app.services import project_welcome as welcome
    from app.services.device_push import current_device, now

    if is_preview_request():
        abort(404)
    user_id = current_user.id
    if request.method == "GET":
        if not welcome.eligible(user_id) or not welcome.notice(user_id):
            return private_redirect(url_for("student.dashboard"))
        return private_no_store("student/project_welcome.html", welcome_title=welcome.TITLE)

    try:
        device = current_device(user_id) if current_app.config.get("DEVICE_PUSH_ENABLED") else None
        if not (device and device.enabled and device.auth_version == current_user.auth_version
                and device.expires_at > now()):
            return jsonify(show=False), 409
        show = welcome.eligible(user_id) and not welcome.notice(user_id) and welcome.create_once(user_id)
        response = jsonify(show=show)
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.warning("Project welcome announcement could not be queued")
        return jsonify(show=False), 503


@student_bp.get("/notebook")
@roles_required(UserRole.STUDENT.value)
def notebook():
    if g.get("preview_exit_url"):
        abort(404)
    return private_no_store("student/notebook.html")


@student_bp.get("/dashboard")
@roles_required(UserRole.STUDENT.value)
def dashboard():
    tz_name = current_app.config.get("APP_TIMEZONE", "UTC")
    # ONE reference moment for the whole response (Phase 4 / M01): the
    # local wall clock the M09 schedule sections already use, and the
    # naive-UTC instant the Assignment deadline section needs, are both
    # derived from it. Reading the clock twice could straddle a deadline
    # and render a page that contradicts itself.
    utc_now = datetime.now(timezone.utc)
    now = app_now(tz_name, utc_now)
    reference_utc = utc_reference_now(utc_now)

    data = student_dashboard(current_user.id, now)
    # The Activities hub's bounded four-type union uses the same reference
    # moment and SQL visibility rules. Submitted/final work is excluded here.
    from app.services.activity_queries import activities_page, activity_view
    activity_rows, _ = activities_page(current_user.id, reference_utc, upcoming=True, cap=DASHBOARD_DEADLINE_CAP)
    upcoming_deadlines = activity_view(activity_rows, tz_name, url_for)
    # Phase 4 / M09: one more bounded query, independent of how many
    # announcements exist. It applies the SAME visibility clause the
    # announcement feed applies, so nothing can be previewed here that the
    # feed would hide -- and a Student with no enrollment at all still
    # sees the center's announcements, which is why this section is
    # rendered outside the "no active enrollments" branch.
    announcements = build_reader_view(student_dashboard_preview(current_user.id), tz_name)
    # Phase 4 / M13: bounded progress and continue queries, independent of how many
    # Groups, Lessons or progress rows exist, and run only for a Student
    # with an active enrollment -- the only case the sections render. Each
    # one re-proves the whole Student visibility formula in SQL, so no
    # Group, Lesson or destination can appear here that this Student could
    # not open right now.
    progress_groups, progress_truncated = [], False
    continue_lesson = None
    recent_feedback = []
    if data["cards"]:
        progress_groups, progress_truncated = student_group_progress(current_user.id)
        continue_lesson = continue_learning(current_user.id)
        if not g.get("preview_exit_url"):
            recent_feedback = recent_student_feedback(current_user.id, reference_utc, tz_name, url_for)
    return private_no_store(
        "student/dashboard.html",
        tz_name=tz_name,
        now=now,
        upcoming_deadlines=upcoming_deadlines,
        deadline_cap=DASHBOARD_DEADLINE_CAP,
        announcements=announcements,
        announcement_cap=DASHBOARD_PREVIEW_CAP,
        progress_groups=progress_groups,
        progress_truncated=progress_truncated,
        progress_group_cap=DASHBOARD_GROUP_LIMIT,
        continue_lesson=continue_lesson,
        recent_feedback=recent_feedback,
        **data,
    )
