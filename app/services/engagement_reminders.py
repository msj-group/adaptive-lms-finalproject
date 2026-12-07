"""Bounded operational reminders; no research rows, labels or progress writes."""
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import exists, select
from sqlalchemy.dialects.mysql import insert

from app.extensions import db
from app.models import (Assignment, DiscussionReply, DiscussionTopic, EngagementState,
                        LessonProgress, ListeningActivity, Notification, Quiz, QuizAttempt,
                        SpeakingActivity, SpeakingSubmission, Submission, User)
from app.services.notification_targets import _build_path, _validated, role_dashboard_target
from app.services.research_dictionary import is_opaque_ref

ABSENCE = timedelta(hours=12)
DEPARTURE_GRACE = timedelta(minutes=2)
SUGGESTION_INTERVAL = timedelta(days=1)
FEATURES = {"listening": 1, "quiz": 2, "speaking": 4, "assignment": 8, "discussion": 16}
FEATURE_COPY = {
    "listening": ("Try your first listening activity", "Create a listening activity for your students.", "A listening activity is available for you to try."),
    "quiz": ("Try your first quiz", "Create a short quiz for your students.", "A quiz is available for you to try."),
    "speaking": ("Try your first speaking activity", "Create a speaking activity for your students.", "A speaking activity is available for you to try."),
    "assignment": ("Try your first assignment", "Create an assignment for your students.", "An assignment is available for you to try."),
    "discussion": ("Join your first discussion", "Start a discussion with your students.", "Join an available discussion and share your ideas."),
}
TEACHER_TITLES = {
    "listening": "Create your first listening activity", "quiz": "Create your first quiz",
    "speaking": "Create your first speaking activity", "assignment": "Create your first assignment",
    "discussion": "Start your first discussion",
}


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def enabled():
    return current_app.config.get("ENGAGEMENT_REMINDERS_ENABLED", False)


def _lock(user_id, *, create=False, moment=None, auth_version=None, baseline_only=False):
    # Same order for requests, publishers and worker; no domain locks survive here.
    db.session.rollback()
    user = db.session.execute(select(User).where(User.id == user_id, User.status == "active",
        User.role.in_(("student", "teacher"))).with_for_update()).scalar_one_or_none()
    if user is None or auth_version is not None and user.auth_version != auth_version:
        return None, None
    if create:
        db.session.execute(insert(EngagementState).values(user_id=user.id, first_seen_at=moment,
            last_seen_at=moment, visit_started_at=moment, last_checked_at=moment,
            visit_closed_at=moment if baseline_only else None,
            survey_expected=False, used_features=0, suggested_features=0).on_duplicate_key_update(user_id=user.id))
    state = db.session.execute(select(EngagementState).where(
        EngagementState.user_id == user.id).with_for_update()).scalar_one_or_none()
    return user, state


def _exists(statement):
    return bool(db.session.scalar(select(exists(statement))))


def student_has_operational_group(student_id):
    from app.services.discussion_queries import member_groups
    groups, _ = member_groups(student_id, "student", limit=1)
    return bool(groups)


def task_completed(user_id, since):
    # Only committed business outcomes count; opening a page never completes a task.
    return any(_exists(select(model.id).where(owner == user_id, stamp >= since, *extra))
        for model, owner, stamp, extra in (
            (LessonProgress, LessonProgress.student_id, LessonProgress.completed_at, ()),
            (Submission, Submission.student_id, Submission.submitted_at, ()),
            (QuizAttempt, QuizAttempt.student_id, QuizAttempt.submitted_at, (QuizAttempt.status == "submitted",)),
            (SpeakingSubmission, SpeakingSubmission.student_id, SpeakingSubmission.submitted_at, ()),
            (DiscussionReply, DiscussionReply.author_id, DiscussionReply.created_at, ()),
        ))


def exit_reason(user, state):
    if user.role != "student" or state.confirmation_shown_at is not None:
        return None
    if not task_completed(user.id, state.visit_started_at):
        return "task"
    return "survey" if state.survey_expected and state.survey_shown_at is None else None


def pulse(user_id, auth_version, body, research_session_ref=None):
    moment = now()
    user, state = _lock(user_id, create=True, moment=moment, auth_version=auth_version,
                        baseline_only=not body["visible"])
    if state is None or (user.role == "student" and not student_has_operational_group(user.id)):
        db.session.rollback()
        return {"enabled": False}
    if body["visible"]:
        if state.visit_closed_at is not None or state.last_seen_at < moment - DEPARTURE_GRACE:
            state.visit_started_at = moment
            state.visit_closed_at = None
            state.confirmation_shown_at = state.survey_shown_at = None
            state.survey_expected = False
            state.research_session_ref = None
        state.last_seen_at = moment
        state.survey_expected = state.survey_expected or body.get("survey_expected", False)
        if body.get("survey_expected") and is_opaque_ref(research_session_ref):
            state.research_session_ref = research_session_ref
        # UI acknowledgements suppress reminders only; never scientific display evidence.
        same_visit = body.get("visit") == state.visit_started_at.isoformat()
        if same_visit and body.get("survey_shown"):
            state.survey_shown_at = moment
        if same_visit and body.get("confirmation_shown"):
            state.confirmation_shown_at = moment
    reason = exit_reason(user, state) if body["visible"] else None
    visit = state.visit_started_at.isoformat()
    db.session.commit()
    return {"enabled": True, "exit_reason": reason, "visit": visit}


def published(user_id, kind):
    """Called only after an actual publisher's domain commit succeeded."""
    if not enabled():
        return
    try:
        moment = now()
        user, state = _lock(user_id, create=True, moment=moment)
        if state is not None and user.role == "teacher":
            state.last_published_at = moment
            state.used_features |= FEATURES[kind]
        db.session.commit()
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning("Publication reminder state deferred type=%s", type(error).__name__)


def remember_survey_answer(user_id, answered_at_ms):
    """After a committed answer, retain only the operational delivery clock."""
    if not enabled():
        return
    try:
        moment = now()
        user, state = _lock(user_id, create=True, moment=moment, baseline_only=True)
        if state is not None and user.role == "student":
            stamp = datetime.fromtimestamp(answered_at_ms / 1000, tz=timezone.utc).replace(tzinfo=None, microsecond=0)
            state.last_survey_answered_at = max(state.last_survey_answered_at or stamp, stamp)
        db.session.commit()
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning("Survey reminder history deferred type=%s", type(error).__name__)


def _notice(user, title, message, target=None):
    db.session.add(Notification(recipient_id=user.id, kind="engagement_reminder", title=title,
        message=message, target_path=_validated(user.role, target or role_dashboard_target(user.role))))


def _close_visit(user, state, moment):
    if state.visit_closed_at is not None:
        return
    from app.services.research_post_session_feedback import offer_after_visit
    offer_after_visit(user, state)
    state.visit_closed_at = moment


def _survey_notice(user, state):
    from app.services.research_post_session_feedback import due_reminder
    available, notice = due_reminder(user, state)
    if notice:
        _notice(user, *notice)
    if (available or user.role != "student" or state.visit_closed_at is None
            or state.visit_closed_at <= state.visit_started_at
            or state.last_survey_answered_at is not None and state.last_survey_answered_at >= state.visit_started_at):
        return
    last = db.session.scalar(select(Notification.created_at).where(Notification.recipient_id == user.id,
        Notification.kind == "engagement_reminder", Notification.title == "Continue learning")
        .order_by(Notification.id.desc()).limit(1))
    if last is None or now() - last >= ABSENCE:
        _notice(user, "Continue learning",
            "Take a little time to explore a lesson or activity. Your next learning step is waiting for you.")


def on_logout(user_id, auth_version, confirmed):
    if not enabled():
        return
    try:
        user, state = _lock(user_id, auth_version=auth_version)
        if state is not None and (user.role != "student" or student_has_operational_group(user.id)):
            if confirmed:
                state.confirmation_shown_at = now()
            _close_visit(user, state, now())
            _survey_notice(user, state)
        db.session.commit()
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning("Departure reminder deferred type=%s", type(error).__name__)


def _student_used(user_id):
    queries = {
        "assignment": select(Submission.id).join(Assignment, Assignment.id == Submission.assignment_id).where(
            Submission.student_id == user_id, ~exists(select(SpeakingActivity.id).where(SpeakingActivity.assignment_id == Assignment.id))),
        "speaking": select(SpeakingSubmission.id).where(SpeakingSubmission.student_id == user_id),
        "listening": select(QuizAttempt.id).join(ListeningActivity, ListeningActivity.quiz_id == QuizAttempt.quiz_id).where(
            QuizAttempt.student_id == user_id, QuizAttempt.status == "submitted"),
        "quiz": select(QuizAttempt.id).where(QuizAttempt.student_id == user_id, QuizAttempt.status == "submitted",
            ~exists(select(ListeningActivity.id).where(ListeningActivity.quiz_id == QuizAttempt.quiz_id))),
        "discussion": select(DiscussionReply.id).where(DiscussionReply.author_id == user_id),
    }
    return sum(FEATURES[kind] for kind, query in queries.items() if _exists(query))


def _recommendation(user, state, moment):
    from app.services.discussion_queries import member_groups
    if user.role == "teacher":
        from app.services.teacher_activity_queries import activity_groups, activity_statement
        groups = [g for g in activity_groups(user.id) if g["operational"]]
        if not groups:
            return None
        group = groups[0]["group_public_id"]
    else:
        state.used_features |= _student_used(user.id)
    for kind, bit in FEATURES.items():
        if (state.used_features | state.suggested_features) & bit:
            continue
        if user.role == "teacher":
            if kind == "discussion":
                used = _exists(select(DiscussionTopic.id).where(DiscussionTopic.author_id == user.id))
            else:
                # Old content has group ownership, not publisher identity. Suppress a
                # first-use claim conservatively when any assigned group has this type.
                used = db.session.execute(activity_statement(user.id, kind=kind)).first() is not None
            if used:
                state.used_features |= bit
                continue
            endpoint = {"assignment": "assignment_create", "quiz": "quiz_create", "listening": "listening_create",
                        "speaking": "speaking_create", "discussion": "discussions_new"}[kind]
            target = _build_path("teacher." + endpoint, group_public_id=group)
        elif kind == "discussion":
            groups, _ = member_groups(user.id, "student", limit=20)
            topic = db.session.execute(select(DiscussionTopic.public_id, DiscussionTopic.group_id).where(
                DiscussionTopic.group_id.in_([g["id"] for g in groups]), DiscussionTopic.status == "open")
                .order_by(DiscussionTopic.created_at.desc(), DiscussionTopic.id.desc()).limit(1)).first()
            if topic is None:
                continue
            group = next(g["public_id"] for g in groups if g["id"] == topic.group_id)
            target = _build_path("student.discussions_topic", group_public_id=group, topic_public_id=topic.public_id)
        else:
            from app.services.activity_queries import activities_page
            rows, _ = activities_page(user.id, moment, kind=kind, state="open", cap=1)
            if not rows:
                continue
            row = rows[0]
            target = _build_path("student." + kind + "_detail", group_public_id=row["group_public_id"],
                                 **{kind + "_public_id": row["public_id"]})
        title, teacher_copy, student_copy = FEATURE_COPY[kind]
        if user.role == "teacher":
            title = TEACHER_TITLES[kind]
        return bit, title, teacher_copy if user.role == "teacher" else student_copy, target
    return None


def sync_user(user_id):
    moment = now()
    user, state = _lock(user_id)
    if state is None:
        db.session.rollback()
        return
    state.last_checked_at = moment
    if user.role == "student" and not student_has_operational_group(user.id):
        if state.visit_closed_at is None:
            state.visit_closed_at = moment
        db.session.commit()
        return
    if state.last_seen_at <= moment - DEPARTURE_GRACE:
        _close_visit(user, state, moment)
    _survey_notice(user, state)
    teacher = user.role == "teacher"
    anchor = (state.last_published_at or state.first_seen_at) if teacher else state.last_seen_at
    sent = state.publication_notified_at if teacher else state.absence_notified_at
    reminder_due = moment - anchor >= ABSENCE and (sent is None or sent < anchor)
    suggestion_due = (state.suggestion_notified_at is None or moment - state.suggestion_notified_at >= SUGGESTION_INTERVAL)
    # The clock starts at tracking activation; past use only suppresses suggestions.
    suggestion = _recommendation(user, state, moment) if moment - state.first_seen_at >= ABSENCE and suggestion_due else None
    if reminder_due or suggestion:
        notified = False
        if suggestion:
            bit, title, message, target = suggestion
            if reminder_due:
                message = ("It has been 12 hours without a new published activity. " if teacher else
                           "You have not visited the platform in the past 12 hours. ") + message
            _notice(user, title, message, target)
            state.suggested_features |= bit
            state.suggestion_notified_at = moment
            notified = True
        elif teacher:
            from app.services.teacher_activity_queries import activity_groups
            if any(g["operational"] for g in activity_groups(user.id)):
                _notice(user, "Time for a new activity for your students?",
                        "It has been 12 hours without a new published activity. Add a short task for your students.")
                notified = True
        else:
            _notice(user, "Time for your next learning step?",
                    "You have not visited the platform in the past 12 hours. Continue learning when it suits you.")
            notified = True
        if reminder_due and notified:
            if teacher:
                state.publication_notified_at = moment
            else:
                state.absence_notified_at = moment
    db.session.commit()


def initialize_missing(limit=25):
    """Start an operational clock without recording an open visit or departure."""
    if not enabled():
        return
    moment = now()
    ids = list(db.session.scalars(select(User.id).where(User.status == "active",
        User.role.in_(("student", "teacher")), ~exists(select(EngagementState.user_id).where(
            EngagementState.user_id == User.id))).order_by(User.id).limit(limit)))
    db.session.rollback()
    for user_id in ids:
        try:
            # Closed from the start: no exit notice until a real visible visit.
            # Duplicate insertion preserves a simultaneous real visit unchanged.
            _lock(user_id, create=True, moment=moment, baseline_only=True)
            db.session.commit()
        except Exception as error:
            db.session.rollback()
            current_app.logger.warning("Reminder activation deferred type=%s", type(error).__name__)


def sync_due(limit=25):
    if not enabled():
        return
    initialize_missing(limit)
    ids = list(db.session.scalars(select(EngagementState.user_id).join(User, User.id == EngagementState.user_id).where(
        User.status == "active", User.role.in_(("student", "teacher")),
        EngagementState.last_checked_at <= now() - timedelta(minutes=1))
        .order_by(EngagementState.last_checked_at, EngagementState.user_id).limit(limit)))
    db.session.rollback()
    for user_id in ids:
        try:
            sync_user(user_id)
        except Exception as error:
            db.session.rollback()
            current_app.logger.warning("Engagement reminder deferred type=%s", type(error).__name__)
