"""Add explicitly retrospective research feedback and its delivery reference."""
from alembic import op
import sqlalchemy as sa

revision = "8ef67345c012"
down_revision = "7de56234bf01"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("engagement_states", sa.Column("research_session_ref", sa.String(36)))
    op.create_table("research_post_session_feedback",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("public_id", sa.String(36), nullable=False, unique=True),
        sa.Column("session_id", sa.BigInteger, sa.ForeignKey("research_sessions.id"), nullable=False),
        sa.Column("assessment_type", sa.String(16, collation="utf8mb4_0900_bin"), nullable=False),
        sa.Column("instrument_version", sa.String(32, collation="utf8mb4_0900_bin"), nullable=False),
        *[sa.Column(name, sa.BigInteger, nullable=False) for name in
          ("visit_started_at_ms", "reference_start_ms", "reference_end_ms", "created_at_ms")],
        sa.Column("feedback_release_ref", sa.String(64, collation="utf8mb4_0900_bin"), nullable=False),
        sa.Column("status", sa.String(16, collation="utf8mb4_0900_bin"), nullable=False),
        sa.Column("responded_at_ms", sa.BigInteger),
        sa.Column("rating", sa.SmallInteger), sa.Column("cause_mask", sa.SmallInteger),
        sa.Column("help_requested", sa.Boolean),
        sa.Column("display_locale", sa.String(2, collation="utf8mb4_0900_bin")),
        sa.UniqueConstraint("session_id", "visit_started_at_ms", name="uq_post_feedback_visit"),
        sa.CheckConstraint("assessment_type='post_session' AND instrument_version='post-session.v1'", name="ck_post_feedback_type"),
        sa.CheckConstraint("visit_started_at_ms>=0 AND reference_start_ms>=visit_started_at_ms AND reference_end_ms>=reference_start_ms AND reference_end_ms-reference_start_ms<=120000 AND created_at_ms>=reference_end_ms", name="ck_post_feedback_times"),
        sa.CheckConstraint("CHAR_LENGTH(public_id)=36 AND CHAR_LENGTH(feedback_release_ref)=64 AND UNHEX(feedback_release_ref) IS NOT NULL AND feedback_release_ref=LOWER(HEX(UNHEX(feedback_release_ref)))", name="ck_post_feedback_refs"),
        sa.CheckConstraint("status IN ('pending','answered','skipped')", name="ck_post_feedback_status"),
        sa.CheckConstraint("(status='pending' AND responded_at_ms IS NULL AND rating IS NULL AND cause_mask IS NULL AND help_requested IS NULL AND display_locale IS NULL) OR (status='answered' AND responded_at_ms IS NOT NULL AND rating IS NOT NULL AND cause_mask IS NOT NULL AND display_locale IS NOT NULL AND responded_at_ms>=created_at_ms AND rating BETWEEN 1 AND 5 AND cause_mask BETWEEN 0 AND 31 AND display_locale IN ('ar','en')) OR (status='skipped' AND responded_at_ms IS NOT NULL AND display_locale IS NOT NULL AND responded_at_ms>=created_at_ms AND rating IS NULL AND cause_mask IS NULL AND help_requested IS NULL AND display_locale IN ('ar','en'))", name="ck_post_feedback_response"),
        sa.CheckConstraint("help_requested IS NULL OR help_requested IN (0,1)", name="ck_post_feedback_help"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4")
    op.create_index("ix_post_feedback_created", "research_post_session_feedback", ["created_at_ms", "id"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM research_post_session_feedback LIMIT 1")).first():
        raise RuntimeError("Preserve post-session research history before reverting.")
    op.drop_table("research_post_session_feedback")
    op.drop_column("engagement_states", "research_session_ref")
