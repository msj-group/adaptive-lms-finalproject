"""Operational reminder state; never a research observation or completion."""
from app.extensions import db


class EngagementState(db.Model):
    __tablename__ = "engagement_states"
    __table_args__ = (
        db.CheckConstraint("used_features BETWEEN 0 AND 31 AND suggested_features BETWEEN 0 AND 31", name="ck_engagement_features"),
        db.CheckConstraint("last_seen_at >= first_seen_at AND visit_started_at >= first_seen_at", name="ck_engagement_times"),
        db.Index("ix_engagement_due", "last_checked_at", "user_id"),
    )
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), primary_key=True, autoincrement=False)
    first_seen_at = db.Column(db.DateTime, nullable=False)
    last_seen_at = db.Column(db.DateTime, nullable=False)
    visit_started_at = db.Column(db.DateTime, nullable=False)
    visit_closed_at = db.Column(db.DateTime)
    last_published_at = db.Column(db.DateTime)
    last_checked_at = db.Column(db.DateTime, nullable=False)
    absence_notified_at = db.Column(db.DateTime)
    publication_notified_at = db.Column(db.DateTime)
    suggestion_notified_at = db.Column(db.DateTime)
    confirmation_shown_at = db.Column(db.DateTime)
    survey_shown_at = db.Column(db.DateTime)
    survey_expected = db.Column(db.Boolean, nullable=False, default=False)
    research_session_ref = db.Column(db.String(36))
    last_survey_answered_at = db.Column(db.DateTime)
    used_features = db.Column(db.SmallInteger, nullable=False, default=0)
    suggested_features = db.Column(db.SmallInteger, nullable=False, default=0)
