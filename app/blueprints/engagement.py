"""Authenticated presence for reminders, independent of research collection."""
from flask import Blueprint, abort, current_app, jsonify, redirect, request
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db, limiter
from app.security.decorators import roles_required
from app.services import engagement_reminders as reminders

engagement_bp = Blueprint("engagement", __name__, url_prefix="/engagement")


def enforce_engagement_body_limits():
    if request.endpoint and request.endpoint.startswith("engagement."):
        request.max_content_length = 1024
        request.max_form_memory_size = 1024
        request.max_form_parts = 2
    elif request.endpoint and request.endpoint.startswith("exit_feedback."):
        request.max_content_length = 8192
        request.max_form_memory_size = 8192
        request.max_form_parts = 16


@engagement_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@engagement_bp.post("/presence")
@roles_required("student", "teacher")
@limiter.limit("30 per minute", key_func=lambda: current_user.get_id() or "anonymous")
def presence():
    if not reminders.enabled():
        return jsonify(enabled=False)
    body = request.get_json(silent=True)
    allowed = {"visible", "survey_expected", "survey_shown", "confirmation_shown", "visit"}
    if (not isinstance(body, dict) or set(body) - allowed or "visible" not in body
            or any(type(value) is not bool for key, value in body.items() if key != "visit")
            or body.get("visit") is not None and (not isinstance(body["visit"], str) or len(body["visit"]) > 40)):
        return jsonify(error="Invalid presence update."), 400
    try:
        return jsonify(reminders.pulse(current_user.id, current_user.auth_version, body))
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.warning("Reminder presence unavailable type=%s", type(error).__name__)
        return jsonify(enabled=False), 503


@engagement_bp.get("/open/<public_id>")
@roles_required("student", "teacher")
def open_reminder(public_id):
    from app.models import Notification
    from app.services.notification_targets import validate_notification_target
    from app.services.project_welcome import TARGET as PROJECT_WELCOME_TARGET
    row = db.session.query(Notification.target_path, Notification.kind).filter_by(
        public_id=public_id, recipient_id=current_user.id).first()
    allowed = row and (row.kind == "engagement_reminder" or
                       row.kind == "announcement_published" and row.target_path == PROJECT_WELCOME_TARGET)
    target = validate_notification_target(current_user.role, row.target_path) if allowed else None
    from app.services.reminder_settings import activity_feedback_ref, is_survey_target
    if target and is_survey_target(target) and not activity_feedback_ref(target):
        abort(410)
    if not target:
        abort(404)
    # GET redirects only. The destination rechecks current domain authorization.
    return redirect(target)
