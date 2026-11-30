"""Add survey delivery history and frozen eligible retrospective predictors."""
from alembic import op
import sqlalchemy as sa

revision = "9fa78456d123"
down_revision = "8ef67345c012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("engagement_states", sa.Column("last_survey_answered_at", sa.DateTime))
    op.create_table("research_post_session_windows",
        sa.Column("feedback_id", sa.BigInteger, sa.ForeignKey("research_post_session_feedback.id"), primary_key=True, autoincrement=False),
        sa.Column("cutoff_ms", sa.BigInteger, nullable=False),
        sa.Column("frozen_at_ms", sa.BigInteger, nullable=False),
        sa.Column("minimum_observed_ms", sa.Integer, nullable=False),
        sa.Column("observed_ms", sa.Integer, nullable=False),
        sa.Column("feature_version", sa.String(48, collation="utf8mb4_0900_bin"), nullable=False),
        sa.Column("feature_payload", sa.JSON, nullable=False),
        sa.Column("member_event_uids", sa.JSON, nullable=False),
        sa.CheckConstraint("cutoff_ms>=120000 AND frozen_at_ms>=cutoff_ms AND minimum_observed_ms>=90000 AND minimum_observed_ms<=120000 AND observed_ms>=minimum_observed_ms AND observed_ms<=120000", name="ck_post_window_timing"),
        sa.CheckConstraint("JSON_TYPE(feature_payload)='OBJECT' AND JSON_TYPE(member_event_uids)='ARRAY' AND JSON_LENGTH(member_event_uids)<=10000", name="ck_post_window_payload"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4")


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM research_post_session_windows LIMIT 1")).first():
        raise RuntimeError("Preserve frozen retrospective training windows before reverting.")
    if op.get_bind().execute(sa.text("SELECT 1 FROM engagement_states WHERE last_survey_answered_at IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Preserve the operational survey delivery history before reverting.")
    op.drop_table("research_post_session_windows")
    op.drop_column("engagement_states", "last_survey_answered_at")
