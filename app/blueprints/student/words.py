"""Private JSON transport for the student notebook, never a research page."""
from flask import abort, current_app, jsonify, make_response, request
from flask_login import current_user
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.blueprints.student import student_bp
from app.blueprints.collector.hooks import note_outcome
from app.extensions import db, limiter
from app.models import UserRole
from app.security.account_preview import is_preview_request
from app.security.decorators import roles_required
from app.services import student_words
from app.services.actor_authorization import require_current_actor
from app.services.schedule_occurrences import app_now


def enforce_word_body_limit():
    if request.endpoint == "student.words" and request.method == "POST":
        if not request.is_json:
            abort(415)
        # Up to 500 cards of UTF-8 text, including JSON escaping and review metadata.
        request.max_content_length = 2 * 1024 * 1024


def _response(body=None, status=200):
    response = make_response(jsonify(body) if body is not None else "", status)
    response.headers.update({"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
    response.vary.add("Cookie")
    return response


@student_bp.route("/notebook/words", methods=["GET", "POST"])
@roles_required(UserRole.STUDENT.value)
@limiter.limit("60 per minute", methods=["POST"], key_func=lambda: current_user.get_id() or "anonymous")
def words():
    if is_preview_request() or not current_user.is_active_account():
        abort(403)
    # A stale tab must never send the previous student's cards into a new session.
    if request.headers.get("X-Word-Owner") != current_user.public_id:
        abort(403)
    owner = current_user.id
    notebook = request.args.get("view") == "notebook"
    zone = current_app.config.get("APP_TIMEZONE", "UTC")
    try:
        if request.method != "POST":
            state = student_words.snapshot(owner, app_now(zone).date(), notebook,
                                           request.headers.get("X-Word-Version"))
            return _response(state) if state else _response(status=204)
        try:
            payload = request.get_json(silent=True)
        except RecursionError:
            payload = None
        if not isinstance(payload, dict):
            return _response({"error": "invalid"}, 400)
        db.session.rollback()
        actor = require_current_actor(owner, UserRole.STUDENT.value)
        if actor.public_id != request.headers.get("X-Word-Owner"):
            abort(403)
        today = app_now(zone).date()
        changed = student_words.mutate(owner, today, payload)
        db.session.flush()
        result = student_words.snapshot(owner, today, notebook)
        result["changed"] = changed
        db.session.commit()
        # Only explicit, committed actions. Never send a card, its ID, the
        # chosen recall level, or automatic imports to the collector.
        if changed and current_app.config.get("RESEARCH_COLLECTION_ENABLED"):
            event = {"add": "word_added", "edit": "word_edited",
                     "remove": "word_removed", "rate": "word_reviewed"}[payload["action"]]
            note_outcome(event, "saved")
        return _response(result)
    except student_words.WordProblem as exc:
        db.session.rollback()
        code = str(exc)
        return _response({"error": code}, 400 if code == "invalid" else 409)
    except IntegrityError:
        db.session.rollback()
        return _response({"error": "changed"}, 409)
    except SQLAlchemyError:
        db.session.rollback()
        return _response({"error": "unavailable"}, 503)
