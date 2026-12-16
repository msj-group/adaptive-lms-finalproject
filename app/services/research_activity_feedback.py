"""Research association is server-derived and stays outside the LMS transaction."""
import hmac
import json
import uuid
from datetime import timezone

from flask import current_app, request, session, url_for
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.mysql import insert

from app.extensions import db
from app.models import Group, Notification, ResearchSession, ResearchSubjectLink, now_ms
from app.models.research_activity_feedback import ResearchActivityFeedback, ResearchGroupSurveyActivation
from app.models.research_observations import ResearchObservation, ResearchSamplingState
from app.security.account_preview import is_preview_request
from app.services.discussion_queries import operational_member_group_query
from app.services.research_collection import lock_collection_chain
from app.services.research_dictionary import EVENT_SCHEMA_VERSION


ACTIVITY_KEYS = {"assignment": "assignment_public_id", "quiz": "quiz_public_id",
                 "listening": "listening_public_id", "speaking": "speaking_public_id"}
RESPONSE_WINDOW_MS = 2 * 60 * 60 * 1000
TRAINING_RESPONSE_MS = 15 * 60 * 1000
CONTEXT_FEEDBACK_INTERVAL_MS = 24 * 60 * 60 * 1000
CONTEXT_KINDS = {'navigation', 'reading', 'messaging'}
AREA_LABELS = {
    'notebook': 'دفتر التعلّم', 'dashboard': 'الرئيسية', 'course_list': 'كورساتي', 'course': 'الكورس',
    'activity_list': 'الأنشطة', 'records': 'السجلات', 'calendar': 'التقويم',
    'messaging': 'الرسائل', 'notifications': 'الإشعارات', 'grades': 'الدرجات',
    'attendance': 'الحضور', 'announcement': 'الإعلانات', 'discussion': 'النقاشات',
    'settings': 'الإعدادات', 'help': 'المساعدة', 'search': 'البحث',
}


def epoch_ms(moment):
    return int(moment.replace(tzinfo=timezone.utc).timestamp() * 1000)


def opaque_ref(domain, *parts):
    secret = current_app.config["SECRET_KEY"]
    if isinstance(secret, str):
        secret = secret.encode()
    payload = json.dumps([domain, *parts], separators=(",", ":")).encode()
    digest = hmac.digest(secret, payload, "sha256")
    return str(uuid.UUID(bytes=digest[:16], version=4))


def activity_context(user_ref, kind, view_args):
    key = ACTIVITY_KEYS.get(kind)
    if not key or not view_args.get(key) or not view_args.get("group_public_id"):
        return None
    attempt = view_args.get("attempt_public_id")
    if kind in {"quiz", "listening"} and not attempt:
        return None
    return opaque_ref("activity-context-v1", user_ref, kind, view_args["group_public_id"],
                      view_args[key], attempt)


def activate_group_surveys(group_id):
    """Latch activation in the publisher's authorized transaction, with Group locked."""
    if not current_app.config.get("RESEARCH_COLLECTION_ENABLED", False):
        return
    table = ResearchGroupSurveyActivation.__table__
    statement = insert(table).values(group_id=group_id, activated_at_ms=now_ms())
    db.session.execute(statement.on_duplicate_key_update(group_id=table.c.group_id))


def _survey_groups(user_id):
    return operational_member_group_query(user_id, "student").with_entities(
        ResearchGroupSurveyActivation.group_id
    ).join(ResearchGroupSurveyActivation, ResearchGroupSurveyActivation.group_id == Group.id)


def _survey_group(user_id, completed_at_ms, group_public_id):
    query = _survey_groups(user_id).filter(ResearchGroupSurveyActivation.activated_at_ms <= completed_at_ms)
    if group_public_id is not None:
        query = query.filter(Group.public_id == group_public_id)
    row = query.order_by(Group.id).first()
    return row[0] if row else None


def _recovered_speaking_offer():
    # Staff recovery queues the reminder at the same time as the new offer.
    return and_(ResearchActivityFeedback.kind == "speaking",
                ResearchActivityFeedback.completion == "submitted",
                ResearchActivityFeedback.reminded_at_ms == ResearchActivityFeedback.offered_at_ms)


def _survey_access(user_id):
    return _survey_groups(user_id).filter(
        ResearchGroupSurveyActivation.group_id == ResearchActivityFeedback.survey_group_id,
        or_(ResearchGroupSurveyActivation.activated_at_ms <= ResearchActivityFeedback.completed_at_ms,
            and_(_recovered_speaking_offer(),
                 ResearchGroupSurveyActivation.activated_at_ms <= ResearchActivityFeedback.offered_at_ms)),
    ).exists()


def _recovered_offer_can_stay_open():
    completed_before_activation = select(ResearchGroupSurveyActivation.group_id).where(
        ResearchGroupSurveyActivation.group_id == ResearchActivityFeedback.survey_group_id,
        ResearchGroupSurveyActivation.activated_at_ms > ResearchActivityFeedback.completed_at_ms,
        ResearchGroupSurveyActivation.activated_at_ms <= ResearchActivityFeedback.offered_at_ms,
    ).correlate(ResearchActivityFeedback).exists()
    return and_(_recovered_speaking_offer(), completed_before_activation)


def response_has_expired(row, moment):
    if row.completed_at_ms > moment - RESPONSE_WINDOW_MS:
        return False
    # A reminder sent after the normal window records a deliberate reopening.
    if row.reminded_at_ms is not None and row.reminded_at_ms >= row.completed_at_ms + RESPONSE_WINDOW_MS:
        return False
    if row.kind != "speaking" or row.reminded_at_ms != row.offered_at_ms:
        return True
    return db.session.scalar(select(ResearchActivityFeedback.attempt_ref).where(
        ResearchActivityFeedback.attempt_ref == row.attempt_ref, _recovered_offer_can_stay_open()
    )) is None


def _research_session(chain, ref):
    return ResearchSession.query.filter_by(public_id=ref, subject_id=chain.subject.id,
                                          configuration_id=chain.configuration.id).first()


def owned_feedback(chain, ref, *, lock=False):
    query = ResearchActivityFeedback.query.join(ResearchSession).filter(
        ResearchActivityFeedback.attempt_ref == ref, ResearchSession.subject_id == chain.subject.id,
        ResearchSession.configuration_id == chain.configuration.id, _survey_access(chain.user.id))
    return (query.with_for_update() if lock else query).first()


def feedback_destination(kind, attempt_ref, title, completion, completed_at_ms, return_path,
                         *, context_override=None, scope_group=None):
    """Call after an authorized LMS commit or from an authorized finalized result."""
    from app.blueprints.collector.hooks import SESSION_REF_KEY, authenticated_user_id
    from app.blueprints.collector.routes import source_release

    moment = now_ms()
    user_id = authenticated_user_id()
    browser_ref = session.get(SESSION_REF_KEY)
    if (not current_app.config.get("RESEARCH_COLLECTION_ENABLED") or is_preview_request()
            or not user_id or not browser_ref or moment - completed_at_ms >= RESPONSE_WINDOW_MS
            or completed_at_ms > moment):
        return return_path
    view_args = request.view_args or {}
    group_public_id = scope_group or view_args.get("group_public_id")
    app = current_app._get_current_object()
    release = source_release()
    with app.app_context():
        try:
            if _survey_group(user_id, completed_at_ms, group_public_id) is None:
                return return_path
            chain, refused = lock_collection_chain(user_id, moment, provision=False,
                                                   required_schema=EVENT_SCHEMA_VERSION)
            if refused:
                return return_path
            survey_group_id = _survey_group(user_id, completed_at_ms, group_public_id)
            if survey_group_id is None:
                return return_path
            visit = _research_session(chain, browser_ref)
            context_ref = context_override or activity_context(chain.user.public_id, kind, view_args)
            if visit is None or not context_ref or completed_at_ms < visit.started_at_ms:
                return return_path
            state = db.session.get(ResearchSamplingState, visit.id)
            if state is None or state.release_ref != release:
                return return_path
            ref = opaque_ref("activity-completion-v1", kind, attempt_ref)
            row = db.session.get(ResearchActivityFeedback, ref)
            if row is not None:
                if (row.rating is None and row.survey_group_id == survey_group_id
                        and owned_feedback(chain, ref) is not None):
                    return url_for("exit_feedback.activity", public_id=ref)
                return return_path
            if kind in CONTEXT_KINDS:
                recent = ResearchActivityFeedback.query.join(ResearchSession).filter(
                    ResearchSession.subject_id == chain.subject.id, ResearchActivityFeedback.kind == kind,
                    ResearchActivityFeedback.survey_group_id.is_not(None),
                    ResearchActivityFeedback.offered_at_ms >= moment - CONTEXT_FEEDBACK_INTERVAL_MS,
                ).first()
                if recent is not None:
                    return return_path
            if kind in {"reading", "navigation"}:
                observations = ResearchObservation.query.filter(
                    ResearchObservation.session_id == visit.id,
                    ResearchObservation.context_ref == context_ref,
                    ResearchObservation.occurred_at_ms < completed_at_ms,
                )
                if kind == "reading":
                    visible = observations.filter_by(event_type="visible_interval", detail_code="visible")
                    measured = visible.with_entities(func.sum(
                        ResearchObservation.occurred_at_ms - ResearchObservation.interval_started_at_ms
                    )).scalar()
                    if not measured or measured < 15000:
                        return return_path
                elif not observations.filter_by(event_type="context_enter").filter(
                        ResearchObservation.occurred_at_ms >= completed_at_ms - 5 * 60 * 1000).first():
                    return return_path
            row = ResearchActivityFeedback(
                attempt_ref=ref, session_id=visit.id, survey_group_id=survey_group_id,
                context_ref=context_ref, kind=kind,
                completion=completion, title=title[:255], return_path=return_path,
                completed_at_ms=completed_at_ms, offered_at_ms=moment,
            )
            db.session.add(row)
            db.session.commit()
            return url_for("exit_feedback.activity", public_id=ref)
        except Exception as exc:
            db.session.rollback()
            app.logger.warning("Activity questionnaire unavailable (%s)", type(exc).__name__)
    return return_path


def inline_context_feedback(browser_ref, code, context_ref, book_title):
    """Derive a feedback offer from a completed transition between rendered pages."""
    if request.method != "GET" or request.headers.get("Sec-Purpose") == "prefetch":
        return None
    moment = now_ms()
    previous = session.get("research.last_rendered")
    group_public_id = (request.view_args or {}).get("group_public_id")
    session["research.last_rendered"] = [
        browser_ref, code, context_ref, moment, book_title[:180] if book_title else None, group_public_id,
    ]
    supplied = request.args.get("activity_feedback")
    if supplied:
        from app.services.research_dictionary import is_opaque_ref
        if not is_opaque_ref(supplied):
            return None
        from app.blueprints.collector.hooks import authenticated_user_id
        row = pending_feedback(authenticated_user_id(), supplied, moment)
        if row and row.kind == "messaging" and row.return_path == request.path:
            return {"attempt_ref": row.attempt_ref, "kind": row.kind, "title": row.title}
        return None
    if not previous or len(previous) != 6 or previous[0] != browser_ref or moment - previous[3] > 5 * 60 * 1000:
        return None
    _, old_code, old_ref, old_at, old_book, old_group = previous
    if old_book and not book_title:
        kind, title, scope_group = "reading", old_book, old_group
    elif not old_book and not book_title and code != old_code and code in AREA_LABELS:
        kind, title, scope_group = "navigation", AREA_LABELS[code], group_public_id or old_group
    else:
        return None
    offered_path = feedback_destination(kind, f"{browser_ref}/{old_ref}/{old_at}", title, "observed",
                                        moment, request.path, context_override=old_ref, scope_group=scope_group)
    if offered_path != request.path:
        return {"attempt_ref": offered_path.rsplit("/", 1)[-1], "kind": kind, "title": title}
    return None


def pending_feedback(user_id, ref, moment):
    if not current_app.config.get("RESEARCH_COLLECTION_ENABLED", False):
        return None
    return (ResearchActivityFeedback.query.join(ResearchSession).join(
        ResearchSubjectLink, ResearchSubjectLink.subject_id == ResearchSession.subject_id
    ).filter(
        ResearchSubjectLink.user_id == user_id, ResearchActivityFeedback.attempt_ref == ref,
        _survey_access(user_id), ResearchActivityFeedback.answered_at_ms.is_(None),
        or_(ResearchActivityFeedback.completed_at_ms > moment - RESPONSE_WINDOW_MS,
            ResearchActivityFeedback.reminded_at_ms >= ResearchActivityFeedback.completed_at_ms + RESPONSE_WINDOW_MS,
            _recovered_offer_can_stay_open()),
    ).first())


def queue_departure_notification(user_id, visit_start):
    """Queue at most one unanswered, already offered survey for this visit."""
    if not visit_start or not current_app.config.get("RESEARCH_COLLECTION_ENABLED", False):
        return
    from app.services.notification_targets import _build_path
    moment = now_ms()
    try:
        chain, refused = lock_collection_chain(user_id, moment, provision=False,
                                               required_schema=EVENT_SCHEMA_VERSION)
        if refused:
            return
        since = max(epoch_ms(visit_start), moment - RESPONSE_WINDOW_MS)
        row = ResearchActivityFeedback.query.join(ResearchSession).filter(
            ResearchSession.subject_id == chain.subject.id,
            ResearchSession.configuration_id == chain.configuration.id,
            ResearchActivityFeedback.offered_at_ms >= since, _survey_access(user_id),
            ResearchActivityFeedback.answered_at_ms.is_(None),
            ResearchActivityFeedback.reminded_at_ms.is_(None),
            ResearchActivityFeedback.completed_at_ms > moment - RESPONSE_WINDOW_MS,
        ).order_by(ResearchActivityFeedback.offered_at_ms.desc()).with_for_update().first()
        if row is None:
            db.session.rollback()
            return
        path = _build_path("exit_feedback.activity", public_id=row.attempt_ref)
        row.reminded_at_ms = moment
        db.session.add(Notification(recipient_id=user_id, kind="engagement_reminder", target_path=path,
            title="أكمل تقييم تجربتك", message="بقي سؤال واحد عن تجربتك الأخيرة على المنصة."))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning("Activity feedback reminder unavailable (%s)", type(exc).__name__)
