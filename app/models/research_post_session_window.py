"""Frozen pre-departure predictors for retrospective training labels."""
from sqlalchemy import event
from app.extensions import db
from app.models.research_common import ID_TYPE, ResearchDataError
from app.models.code_types import CODE_COLLATION


class ResearchPostSessionWindow(db.Model):
    __tablename__ = "research_post_session_windows"
    __table_args__ = (
        db.CheckConstraint("cutoff_ms>=120000 AND frozen_at_ms>=cutoff_ms AND minimum_observed_ms>=90000 AND minimum_observed_ms<=120000 AND observed_ms>=minimum_observed_ms AND observed_ms<=120000", name="ck_post_window_timing"),
        db.CheckConstraint("JSON_TYPE(feature_payload)='OBJECT' AND JSON_TYPE(member_event_uids)='ARRAY' AND JSON_LENGTH(member_event_uids)<=10000", name="ck_post_window_payload"),
    )
    feedback_id = db.Column(ID_TYPE, db.ForeignKey("research_post_session_feedback.id"), primary_key=True, autoincrement=False)
    cutoff_ms = db.Column(db.BigInteger, nullable=False)
    frozen_at_ms = db.Column(db.BigInteger, nullable=False)
    minimum_observed_ms = db.Column(db.Integer, nullable=False)
    observed_ms = db.Column(db.Integer, nullable=False)
    feature_version = db.Column(db.String(48, collation=CODE_COLLATION), nullable=False)
    feature_payload = db.Column(db.JSON, nullable=False)
    member_event_uids = db.Column(db.JSON, nullable=False)

    def valid_for(self, feedback):
        from app.services.research_dictionary import FEATURE_VERSION
        payload = self.feature_payload if isinstance(self.feature_payload, dict) else {}
        quality = payload.get("quality", {})
        return bool(self.feature_version == FEATURE_VERSION
            and self.cutoff_ms == feedback.reference_end_ms
            and feedback.reference_start_ms == self.cutoff_ms - 120000
            and payload.get("window_end_ms") == self.cutoff_ms
            and payload.get("window_start_ms") == feedback.reference_start_ms
            and quality.get("coverage_sufficient") is True
            and quality.get("observed_ms") == self.observed_ms >= self.minimum_observed_ms >= 90000
            and quality.get("clock_unknown_events") == 0 and quality.get("clock_uncertain_events") == 0)


@event.listens_for(ResearchPostSessionWindow, "before_update")
@event.listens_for(ResearchPostSessionWindow, "before_delete")
def preserve_window(_mapper, _connection, _row):
    raise ResearchDataError("Frozen post-session windows use authorized session retention only.")
