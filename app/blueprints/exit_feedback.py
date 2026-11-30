"""Owned, resumable research follow-up. This page emits no predictor observations."""
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from wtforms import RadioField, SelectMultipleField
from wtforms.validators import DataRequired, ValidationError
from app.extensions import db, limiter
from app.i18n import LocalizedFlaskForm, ui_language
from app.models import (CAUSE_COLUMNS, RATING_ANCHORS, ResearchPostSessionFeedback as Feedback,
                        ResearchConfiguration, ResearchSession, ResearchSubjectLink, ResearchPostSessionWindow, now_ms)
from app.security.decorators import roles_required
from app.services import research_collection as control
from app.services.research_dictionary import EVENT_SCHEMA_VERSION, CAUSE_BITS

exit_feedback_bp = Blueprint("exit_feedback", __name__, url_prefix="/student/feedback")


class FeedbackForm(LocalizedFlaskForm):
    rating = RadioField("Your rating", coerce=int, choices=RATING_ANCHORS, validators=[DataRequired()])
    causes = SelectMultipleField("Contributing factors", choices=[(code, label) for code, _, label in CAUSE_COLUMNS])
    help_requested = RadioField("Help preference", choices=[("", "No answer"), ("yes", "Yes"), ("no", "No")], default="")

    def validate_causes(self, field):
        if len(field.data) > 5 or len(field.data) != len(set(field.data)):
            raise ValidationError("Select each factor at most once.")


@exit_feedback_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


def _owned(public_id, user_id):
    return select(Feedback).join(ResearchSession, ResearchSession.id == Feedback.session_id).join(
        ResearchSubjectLink, ResearchSubjectLink.subject_id == ResearchSession.subject_id).where(
        Feedback.public_id == public_id, ResearchSubjectLink.user_id == user_id,
        ResearchSession.provenance == "study")


def _feedback_rate_limit_key():
    operator = g.get("preview_operator")
    if operator is not None:
        return f"preview:{operator.get_id()}"
    return current_user.get_id() or "anonymous"


@exit_feedback_bp.route("/<public_id>", methods=["GET", "POST"])
@roles_required("student")
@limiter.limit("30 per minute", key_func=_feedback_rate_limit_key)
def show(public_id):
    user_id, auth_version = current_user.id, current_user.auth_version
    row = db.session.scalar(_owned(public_id, user_id))
    if row is None:
        abort(404)
    from app.services.research_scope import collection_context
    context = collection_context(user_id) if current_app.config.get("RESEARCH_COLLECTION_ENABLED") else None
    research_visit = db.session.get(ResearchSession, row.session_id)
    configuration = db.session.get(ResearchConfiguration, research_visit.configuration_id)
    window = db.session.get(ResearchPostSessionWindow, row.id)
    available = bool(context and context.configuration_id == research_visit.configuration_id
        and window is not None and window.valid_for(row)
        and research_visit.last_seen_at_ms + configuration.retention_days * 86400000 > now_ms())
    form = FeedbackForm()
    if request.method == "POST":
        if not available:
            abort(410)
        action = request.form.get("action")
        if action not in ("answer", "skip") or len(request.form.getlist("action")) != 1:
            abort(400)
        if any(len(request.form.getlist(key)) > 1 for key in ("rating", "help_requested")):
            abort(400)
        valid = LocalizedFlaskForm().validate_on_submit() if action == "skip" else form.validate_on_submit()
        if valid:
            try:
                chain, refusal = control.lock_collection_chain(user_id, now_ms(), provision=False,
                    required_schema=EVENT_SCHEMA_VERSION)
                if refusal or chain.user.auth_version != auth_version:
                    abort(403)
                owned = db.session.scalar(_owned(public_id, user_id))
                if owned is None:
                    abort(404)
                visit = control._lock_session(db.session.get(ResearchSession, owned.session_id).public_id)
                if (visit.subject_id != chain.subject.id or visit.configuration_id != chain.configuration.id
                        or visit.last_seen_at_ms + chain.configuration.retention_days * 86400000 <= now_ms()):
                    abort(410)
                row = db.session.scalar(select(Feedback).where(Feedback.id == owned.id).with_for_update())
                window = db.session.get(ResearchPostSessionWindow, row.id)
                if window is None or not window.valid_for(row):
                    abort(410)
                if row.status == "pending":
                    row.status = "skipped" if action == "skip" else "answered"
                    row.responded_at_ms = max(now_ms(), row.created_at_ms)
                    row.display_locale = ui_language()
                    if action == "answer":
                        row.rating = form.rating.data
                        row.cause_mask = sum(CAUSE_BITS[code] for code in form.causes.data)
                        row.help_requested = {"": None, "yes": True, "no": False}[form.help_requested.data]
                answered_at = row.responded_at_ms if row.status == "answered" else None
                db.session.commit()
                if answered_at is not None:
                    from app.services.engagement_reminders import remember_survey_answer
                    remember_survey_answer(user_id, answered_at)
                return redirect(url_for("exit_feedback.show", public_id=public_id), code=303)
            except SQLAlchemyError as error:
                db.session.rollback()
                current_app.logger.warning("Post-session response deferred type=%s", type(error).__name__)
                flash("We could not confirm that your response was saved. Please try again.", "warning")
        else:
            flash("Check your answers and try again.", "warning")
    from app.services.research_workspace_queries import ms_to_local
    return render_template("student/post_session_feedback.html", feedback=row, form=form,
        anchors=RATING_ANCHORS, causes=CAUSE_COLUMNS, available=available,
        visit_time=ms_to_local(current_app.config["APP_TIMEZONE"], row.reference_end_ms))
