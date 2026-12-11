"""Record research feedback linked to a finalized activity."""

from alembic import op
import sqlalchemy as sa

revision = "640da871b2e5"
down_revision = "9fa78456d123"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("research_v2_sampling_state", sa.Column(
        "collection_mode", sa.String(20), nullable=False, server_default="legacy_sampling"))
    op.create_table(
        "research_activity_feedback",
        sa.Column("attempt_ref", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.BigInteger, sa.ForeignKey("research_sessions.id"), nullable=False),
        sa.Column("context_ref", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("completion", sa.String(16), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("return_path", sa.String(1024), nullable=False),
        sa.Column("completed_at_ms", sa.BigInteger, nullable=False),
        sa.Column("offered_at_ms", sa.BigInteger, nullable=False),
        sa.Column("reminded_at_ms", sa.BigInteger),
        sa.Column("answered_at_ms", sa.BigInteger),
        sa.Column("rating", sa.SmallInteger),
        sa.CheckConstraint("kind IN ('assignment','quiz','listening','speaking','reading','navigation','messaging')",
                           name="ck_activity_feedback_kind"),
        sa.CheckConstraint("completion IN ('submitted','expired','observed','sent')", name="ck_activity_feedback_completion"),
        sa.CheckConstraint("(rating IS NULL AND answered_at_ms IS NULL) OR "
                           "(rating IS NOT NULL AND answered_at_ms IS NOT NULL AND "
                           "rating BETWEEN 1 AND 5 AND answered_at_ms >= offered_at_ms)",
                           name="ck_activity_feedback_answer"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_activity_feedback_session", "research_activity_feedback", ["session_id", "completed_at_ms"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM research_activity_feedback LIMIT 1")).first():
        raise RuntimeError("Preserve activity feedback before reverting.")
    op.drop_table("research_activity_feedback")
    op.drop_column("research_v2_sampling_state", "collection_mode")
