"""Retrospective research answers, distinct from sampled momentary labels."""
import uuid
from sqlalchemy import event, inspect
from app.extensions import db
from app.models.code_types import CODE_COLLATION
from app.models.research_common import ID_TYPE, ResearchDataError


class ResearchPostSessionFeedback(db.Model):
    __tablename__ = "research_post_session_feedback"
    __table_args__ = (
        db.UniqueConstraint("session_id", "visit_started_at_ms", name="uq_post_feedback_visit"),
        db.CheckConstraint("assessment_type='post_session' AND instrument_version='post-session.v1'", name="ck_post_feedback_type"),
        db.CheckConstraint("visit_started_at_ms>=0 AND reference_start_ms>=visit_started_at_ms AND reference_end_ms>=reference_start_ms AND reference_end_ms-reference_start_ms<=120000 AND created_at_ms>=reference_end_ms", name="ck_post_feedback_times"),
        db.CheckConstraint("CHAR_LENGTH(public_id)=36 AND CHAR_LENGTH(feedback_release_ref)=64 AND UNHEX(feedback_release_ref) IS NOT NULL AND feedback_release_ref=LOWER(HEX(UNHEX(feedback_release_ref)))", name="ck_post_feedback_refs"),
        db.CheckConstraint("status IN ('pending','answered','skipped')", name="ck_post_feedback_status"),
        db.CheckConstraint("(status='pending' AND responded_at_ms IS NULL AND rating IS NULL AND cause_mask IS NULL AND help_requested IS NULL AND display_locale IS NULL) OR (status='answered' AND responded_at_ms IS NOT NULL AND rating IS NOT NULL AND cause_mask IS NOT NULL AND display_locale IS NOT NULL AND responded_at_ms>=created_at_ms AND rating BETWEEN 1 AND 5 AND cause_mask BETWEEN 0 AND 31 AND display_locale IN ('ar','en')) OR (status='skipped' AND responded_at_ms IS NOT NULL AND display_locale IS NOT NULL AND responded_at_ms>=created_at_ms AND rating IS NULL AND cause_mask IS NULL AND help_requested IS NULL AND display_locale IN ('ar','en'))", name="ck_post_feedback_response"),
        db.CheckConstraint("help_requested IS NULL OR help_requested IN (0,1)", name="ck_post_feedback_help"),
        db.Index("ix_post_feedback_created", "created_at_ms", "id"),
    )
    id = db.Column(ID_TYPE, primary_key=True)
    public_id = db.Column(db.String(36), nullable=False, unique=True, default=lambda: str(uuid.uuid4()))
    session_id = db.Column(ID_TYPE, db.ForeignKey("research_sessions.id"), nullable=False)
    assessment_type = db.Column(db.String(16, collation=CODE_COLLATION), nullable=False, default="post_session")
    instrument_version = db.Column(db.String(32, collation=CODE_COLLATION), nullable=False, default="post-session.v1")
    visit_started_at_ms = db.Column(db.BigInteger, nullable=False)
    reference_start_ms = db.Column(db.BigInteger, nullable=False)
    reference_end_ms = db.Column(db.BigInteger, nullable=False)
    created_at_ms = db.Column(db.BigInteger, nullable=False)
    feedback_release_ref = db.Column(db.String(64, collation=CODE_COLLATION), nullable=False)
    status = db.Column(db.String(16, collation=CODE_COLLATION), nullable=False, default="pending")
    responded_at_ms = db.Column(db.BigInteger)
    rating = db.Column(db.SmallInteger)
    cause_mask = db.Column(db.SmallInteger)
    help_requested = db.Column(db.Boolean)
    display_locale = db.Column(db.String(2, collation=CODE_COLLATION))


@event.listens_for(ResearchPostSessionFeedback, "before_update")
def immutable_feedback(_mapper, connection, row):
    state = inspect(row)
    identity = {c.name for c in row.__table__.columns} - {
        "status", "responded_at_ms", "rating", "cause_mask", "help_requested", "display_locale"}
    if any(state.attrs[name].history.has_changes() for name in identity):
        raise ResearchDataError("Post-session feedback identity never changes.")
    stored = connection.execute(db.select(ResearchPostSessionFeedback.status).where(
        ResearchPostSessionFeedback.id == row.id)).scalar_one()
    if stored != "pending" and state.modified:
        raise ResearchDataError("A recorded post-session response never changes.")


@event.listens_for(ResearchPostSessionFeedback, "before_delete")
def preserve_feedback(_mapper, _connection, _row):
    raise ResearchDataError("Post-session research history uses authorized session retention.")
