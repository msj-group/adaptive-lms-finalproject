"""Store the student's optional note alongside the research response."""

from alembic import op
import sqlalchemy as sa

revision = "e49f2ca710b6"
down_revision = "d83e604ac957"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("research_activity_feedback", sa.Column("note", sa.String(500)))


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM research_activity_feedback WHERE note IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Preserve questionnaire notes before reverting.")
    op.drop_column("research_activity_feedback", "note")
