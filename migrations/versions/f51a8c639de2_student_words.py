"""Keep vocabulary and daily recall progress with the student account."""
from alembic import op
import sqlalchemy as sa

revision = "f51a8c639de2"
down_revision = "e49f2ca710b6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "student_words",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("public_id", sa.String(36), nullable=False),
        sa.Column("term", sa.String(100), nullable=False),
        sa.Column("meaning", sa.String(280), nullable=False),
        sa.Column("example", sa.String(280), nullable=False),
        sa.Column("word_key", sa.String(64)),
        sa.Column("reviewed_on", sa.Date()),
        sa.Column("interval_days", sa.SmallInteger()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.UniqueConstraint("user_id", "public_id", name="uq_student_word_owner_ref"),
        sa.UniqueConstraint("user_id", "word_key", name="uq_student_word_owner_key"),
        sa.CheckConstraint("revision >= 1", name="ck_student_word_revision"),
        sa.CheckConstraint(
            "(reviewed_on IS NULL AND interval_days IS NULL) OR "
            "(reviewed_on IS NOT NULL AND interval_days IS NOT NULL AND interval_days BETWEEN 1 AND 60)",
            name="ck_student_word_spacing",
        ),
        sa.CheckConstraint(
            "(word_key IS NOT NULL AND CHAR_LENGTH(term) > 0 AND CHAR_LENGTH(meaning) > 0) OR "
            "(word_key IS NULL AND term = '' AND meaning = '' AND example = '' AND reviewed_on IS NULL)",
            name="ck_student_word_content",
        ),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM student_words LIMIT 1")).first():
        raise RuntimeError("Preserve student words and import receipts before reverting.")
    op.drop_table("student_words")
