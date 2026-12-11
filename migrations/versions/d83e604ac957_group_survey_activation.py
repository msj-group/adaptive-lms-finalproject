"""Enable surveys only after an instructor publishes a group activity."""

from alembic import op
import sqlalchemy as sa

revision = "d83e604ac957"
down_revision = "640da871b2e5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_group_survey_activation",
        sa.Column("group_id", sa.BigInteger, sa.ForeignKey("groups.id"), primary_key=True,
                  autoincrement=False),
        sa.Column("activated_at_ms", sa.BigInteger, nullable=False),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.add_column("research_activity_feedback", sa.Column("survey_group_id", sa.BigInteger))
    op.create_foreign_key("fk_activity_feedback_survey_group", "research_activity_feedback",
                          "research_group_survey_activation", ["survey_group_id"], ["group_id"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM research_group_survey_activation LIMIT 1")).first():
        raise RuntimeError("Preserve group survey activation before reverting.")
    op.drop_constraint("fk_activity_feedback_survey_group", "research_activity_feedback", type_="foreignkey")
    op.drop_column("research_activity_feedback", "survey_group_id")
    op.drop_table("research_group_survey_activation")
