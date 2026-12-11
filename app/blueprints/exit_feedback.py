"""Owned feedback following a confirmed activity completion."""
from flask import Blueprint, abort, current_app, redirect, render_template, request
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db, limiter
from app.models import now_ms
from app.security.account_preview import is_preview_request
from app.security.decorators import roles_required
from app.services.research_activity_feedback import RESPONSE_WINDOW_MS, owned_feedback
from app.services.research_collection import lock_collection_chain
from app.services.research_dictionary import EVENT_SCHEMA_VERSION, is_opaque_ref


exit_feedback_bp = Blueprint("exit_feedback", __name__, url_prefix="/student/feedback")


@exit_feedback_bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@exit_feedback_bp.route("/<public_id>", methods=["GET", "POST"])
@roles_required("student")
def show(public_id):
    abort(410)


@exit_feedback_bp.route("/activity/<public_id>", methods=["GET", "POST"])
@roles_required("student")
@limiter.limit("30 per minute", key_func=lambda: current_user.get_id() or "anonymous")
def activity(public_id):
    if not is_opaque_ref(public_id) or is_preview_request():
        abort(404)
    if not current_app.config.get("RESEARCH_COLLECTION_ENABLED", False):
        abort(410)
    moment = now_ms()
    try:
        chain, refused = lock_collection_chain(current_user.id, moment, provision=False,
                                               required_schema=EVENT_SCHEMA_VERSION)
        if refused:
            abort(404)
        row = owned_feedback(chain, public_id, lock=request.method == "POST")
        if row is None:
            abort(404)
        destination = row.return_path
        if row.answered_at_ms is not None or moment - row.completed_at_ms >= RESPONSE_WINDOW_MS:
            db.session.rollback()
            return redirect(destination, code=303)
        if request.method == "POST":
            rating = request.form.get("rating")
            note = request.form.get("note", "").replace("\r\n", "\n").strip()
            if rating not in {"1", "2", "3", "4", "5"} or len(note) > 500 or "\x00" in note:
                abort(400)
            row.rating = int(rating)
            row.note = note or None
            row.answered_at_ms = max(row.offered_at_ms, moment)
            db.session.commit()
            return redirect(destination, code=303)
        # Release the collection locks before rendering the student shell.
        db.session.expunge(row)
        db.session.rollback()
        return render_template("student/activity_feedback.html", feedback=row)
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.warning("Activity feedback could not be stored (%s)", type(exc).__name__)
        abort(503)
