"""One research response per authorized, finalized LMS attempt."""
from app.extensions import db


class ResearchGroupSurveyActivation(db.Model):
    """The first authorized activity publication for a Group in this protocol."""
    __tablename__ = "research_group_survey_activation"

    group_id = db.Column(db.BigInteger, db.ForeignKey("groups.id"),
                         primary_key=True, autoincrement=False)
    activated_at_ms = db.Column(db.BigInteger, nullable=False)


class ResearchActivityFeedback(db.Model):
    __tablename__ = "research_activity_feedback"
    __table_args__ = (
        db.CheckConstraint("kind IN ('assignment','quiz','listening','speaking','reading','navigation','messaging')",
                           name="ck_activity_feedback_kind"),
        db.CheckConstraint("completion IN ('submitted','expired','observed','sent')", name="ck_activity_feedback_completion"),
        db.CheckConstraint("(rating IS NULL AND answered_at_ms IS NULL) OR "
                           "(rating IS NOT NULL AND answered_at_ms IS NOT NULL AND rating BETWEEN 1 AND 5 AND answered_at_ms >= offered_at_ms)",
                           name="ck_activity_feedback_answer"),
        db.Index("ix_activity_feedback_session", "session_id", "completed_at_ms"),
    )

    attempt_ref = db.Column(db.String(36), primary_key=True)
    session_id = db.Column(db.BigInteger, db.ForeignKey("research_sessions.id"), nullable=False)
    survey_group_id = db.Column(
        db.BigInteger, db.ForeignKey("research_group_survey_activation.group_id",
                                     name="fk_activity_feedback_survey_group"),
    )
    context_ref = db.Column(db.String(36), nullable=False)
    kind = db.Column(db.String(16), nullable=False)
    completion = db.Column(db.String(16), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    return_path = db.Column(db.String(1024), nullable=False)
    completed_at_ms = db.Column(db.BigInteger, nullable=False)
    offered_at_ms = db.Column(db.BigInteger, nullable=False)
    reminded_at_ms = db.Column(db.BigInteger)
    answered_at_ms = db.Column(db.BigInteger)
    rating = db.Column(db.SmallInteger)
    note = db.Column(db.String(500))
