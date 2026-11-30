"""Research follow-up delivery; never create a sampling opportunity or primary label."""
from datetime import datetime, timezone
from flask import current_app
from sqlalchemy import func, select
from app.extensions import db
from app.models import (Notification, ResearchPostSessionFeedback as Feedback, ResearchSession,
                        ResearchPostSessionWindow as Window, now_ms)
from app.models.research_observations import ResearchProtocol, ResearchQuestion, ResearchSamplingOpportunity
from app.services import research_collection as control
from app.services.research_dictionary import EVENT_SCHEMA_VERSION, FEATURE_VERSION
from app.services.research_scope import configuration_is_live, subject_is_included, utc_naive

UNANSWERED_INTERVAL_MS = 12 * 60 * 60 * 1000
RETURNING_INTERVAL_MS = 3 * 24 * 60 * 60 * 1000


def _research_context(user):
    if (user.role != "student" or not current_app.config.get("RESEARCH_COLLECTION_ENABLED")
            or current_app.config.get("RESEARCH_DATA_PROVENANCE") != "study"):
        return None
    moment = now_ms()
    configuration = control._lock_active_configuration()
    if (not configuration_is_live(configuration, utc_naive(moment))
            or configuration.event_schema_version != EVENT_SCHEMA_VERSION):
        return None
    subject = control._lock_subject_for_user(user.id)
    if not subject_is_included(subject):
        return None
    return configuration, subject


def offer_after_visit(user, state):
    """Caller holds User -> EngagementState; research locks follow User's lock."""
    if not state.survey_expected or not state.research_session_ref:
        return None
    context = _research_context(user)
    if context is None:
        return None
    configuration, subject = context
    moment = now_ms()
    visit = db.session.scalar(select(ResearchSession).where(
        ResearchSession.public_id == state.research_session_ref,
        ResearchSession.subject_id == subject.id, ResearchSession.configuration_id == configuration.id,
        ResearchSession.provenance == "study").with_for_update())
    if visit is None or visit.last_seen_at_ms + configuration.retention_days * 86400000 <= moment:
        return None
    start = int(state.visit_started_at.replace(tzinfo=timezone.utc).timestamp() * 1000)
    end = int(state.last_seen_at.replace(tzinfo=timezone.utc).timestamp() * 1000)
    minimum = max(90000, configuration.min_observed_seconds * 1000)
    if end - start < minimum:
        return None
    # An explicit answer or skip during this visit ends the request for feedback.
    terminal = db.session.scalar(select(ResearchQuestion.id).join(ResearchSamplingOpportunity,
        ResearchSamplingOpportunity.id == ResearchQuestion.opportunity_id).where(
        ResearchSamplingOpportunity.session_id == visit.id,
        ResearchQuestion.status.in_(("answered", "skipped")),
        ResearchQuestion.response_received_at_ms >= start).limit(1))
    if terminal is not None:
        return None
    existing = db.session.scalar(select(Feedback).where(Feedback.session_id == visit.id,
        Feedback.visit_started_at_ms == start))
    if existing is not None:
        return existing if existing.status == "pending" and db.session.get(Window, existing.id) else None
    protocol = db.session.get(ResearchProtocol, configuration.id)
    if protocol is None:
        return None
    from app.services.research_observation_collection import _events, _feature_quality
    rows, overflow = _events(visit.id)
    feature, reason = _feature_quality(rows, end, configuration, protocol, overflow)
    if reason or feature["quality"]["observed_ms"] < minimum:
        return None
    members = [row.event_uid for row in rows if row.occurred_at_ms < end and row.received_at_ms < end]
    from app.blueprints.collector.routes import source_release
    row = Feedback(session_id=visit.id, visit_started_at_ms=start,
        reference_start_ms=end - 120000, reference_end_ms=end,
        created_at_ms=moment, feedback_release_ref=source_release())
    db.session.add(row)
    db.session.flush()
    db.session.add(Window(feedback_id=row.id, cutoff_ms=end, frozen_at_ms=moment,
        minimum_observed_ms=minimum, observed_ms=feature["quality"]["observed_ms"],
        feature_version=FEATURE_VERSION, feature_payload=feature, member_event_uids=members))
    db.session.flush()
    return row


def due_reminder(user, state):
    """Caller owns User's lock; notice commit is the account-wide delivery clock."""
    context = _research_context(user)
    if context is None:
        return False, None
    configuration, subject = context
    moment = now_ms()
    answers = [db.session.scalar(select(func.max(ResearchQuestion.response_received_at_ms)).join(
        ResearchSamplingOpportunity, ResearchSamplingOpportunity.id == ResearchQuestion.opportunity_id).join(
        ResearchSession, ResearchSession.id == ResearchSamplingOpportunity.session_id).where(
        ResearchSession.subject_id == subject.id, ResearchSession.provenance == "study",
        ResearchQuestion.status == "answered")),
        db.session.scalar(select(func.max(Feedback.responded_at_ms)).join(
            ResearchSession, ResearchSession.id == Feedback.session_id).where(
            ResearchSession.subject_id == subject.id, ResearchSession.provenance == "study",
            Feedback.status == "answered"))]
    if state.last_survey_answered_at is not None:
        answers.append(int(state.last_survey_answered_at.replace(tzinfo=timezone.utc).timestamp() * 1000))
    last_answer = max((stamp for stamp in answers if stamp is not None), default=None)
    if last_answer is not None:
        # Delivery history stores no rating/causes and outlives raw-answer retention.
        state.last_survey_answered_at = datetime.fromtimestamp(last_answer / 1000,
            tz=timezone.utc).replace(tzinfo=None, microsecond=0)
    query = select(Feedback).join(Window, Window.feedback_id == Feedback.id).join(
        ResearchSession, ResearchSession.id == Feedback.session_id).where(
        ResearchSession.subject_id == subject.id, ResearchSession.configuration_id == configuration.id,
        ResearchSession.provenance == "study", Feedback.status == "pending",
        ResearchSession.last_seen_at_ms + configuration.retention_days * 86400000 > moment)
    if last_answer is not None:
        # A new invitation refers to a later visit; never repeat a completed survey.
        query = query.where(Feedback.visit_started_at_ms > last_answer)
    row = db.session.scalar(query.order_by(Feedback.reference_end_ms.desc(), Feedback.id.desc()).limit(1))
    if row is None:
        return False, None
    last_notice = db.session.scalar(select(func.max(Notification.created_at)).where(
        Notification.recipient_id == user.id, Notification.kind == "engagement_reminder",
        Notification.target_path.startswith("/student/feedback/")))
    last_notice_ms = int(last_notice.replace(tzinfo=timezone.utc).timestamp() * 1000) if last_notice else None
    interval = UNANSWERED_INTERVAL_MS if last_answer is None else RETURNING_INTERVAL_MS
    anchor = max((stamp for stamp in (last_answer, last_notice_ms) if stamp is not None), default=None)
    if anchor is not None and moment - anchor < interval:
        return True, None
    from app.services.notification_targets import _build_path
    title = "Share your feedback" if last_answer is None else "Share your feedback again"
    message = ("Your opinion matters. Answer a short survey to help us improve your experience on the platform."
        if last_answer is None else
        "Thank you for your feedback. Share your opinion again in a short survey to help us keep improving your experience.")
    return True, (title, message, _build_path("exit_feedback.show", public_id=row.public_id))
