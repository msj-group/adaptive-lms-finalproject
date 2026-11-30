"""Add operational reminder state without changing research data."""
from alembic import op
import sqlalchemy as sa

revision = "7de56234bf01"
down_revision = "6cd45123ae90"
branch_labels = None
depends_on = None

KINDS = ("announcement_published", "discussion_topic_created", "enrollment_activated",
         "enrollment_withdrawn", "lesson_published", "material_available", "message_received",
         "schedule_changed", "teacher_assignment_activated", "teacher_assignment_removed")


def _replace_kind_check(kinds):
    values = ",".join("'" + value + "'" for value in kinds)
    op.execute("ALTER TABLE notifications DROP CHECK ck_notifications_kind_valid, "
               "ADD CONSTRAINT ck_notifications_kind_valid CHECK (kind IN (" + values + "))")


def upgrade():
    op.create_table(
        "engagement_states",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id"), primary_key=True, autoincrement=False),
        *[sa.Column(name, sa.DateTime, nullable=False) for name in
          ("first_seen_at", "last_seen_at", "visit_started_at", "last_checked_at")],
        *[sa.Column(name, sa.DateTime) for name in
          ("visit_closed_at", "last_published_at", "absence_notified_at", "publication_notified_at",
           "suggestion_notified_at", "confirmation_shown_at", "survey_shown_at")],
        sa.Column("survey_expected", sa.Boolean, nullable=False),
        sa.Column("used_features", sa.SmallInteger, nullable=False),
        sa.Column("suggested_features", sa.SmallInteger, nullable=False),
        sa.CheckConstraint("used_features BETWEEN 0 AND 31 AND suggested_features BETWEEN 0 AND 31", name="ck_engagement_features"),
        sa.CheckConstraint("last_seen_at >= first_seen_at AND visit_started_at >= first_seen_at", name="ck_engagement_times"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_engagement_due", "engagement_states", ["last_checked_at", "user_id"])
    _replace_kind_check((*KINDS, "engagement_reminder"))


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM engagement_states LIMIT 1")).first() or bind.execute(
            sa.text("SELECT 1 FROM notifications WHERE kind='engagement_reminder' LIMIT 1")).first():
        raise RuntimeError("Preserve reminder state and notification history before reverting.")
    _replace_kind_check(KINDS)
    op.drop_table("engagement_states")
