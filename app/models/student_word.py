"""Private vocabulary and the next recall interval for one student."""
from app.extensions import db


class StudentWord(db.Model):
    __tablename__ = "student_words"
    __table_args__ = (
        db.UniqueConstraint("user_id", "public_id", name="uq_student_word_owner_ref"),
        db.UniqueConstraint("user_id", "word_key", name="uq_student_word_owner_key"),
        db.CheckConstraint("revision >= 1", name="ck_student_word_revision"),
        db.CheckConstraint(
            "(reviewed_on IS NULL AND interval_days IS NULL) OR "
            "(reviewed_on IS NOT NULL AND interval_days IS NOT NULL AND interval_days BETWEEN 1 AND 60)",
            name="ck_student_word_spacing",
        ),
        db.CheckConstraint(
            "(word_key IS NOT NULL AND CHAR_LENGTH(term) > 0 AND CHAR_LENGTH(meaning) > 0) OR "
            "(word_key IS NULL AND term = '' AND meaning = '' AND example = '' AND reviewed_on IS NULL)",
            name="ck_student_word_content",
        ),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.BigInteger, primary_key=True)
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    public_id = db.Column(db.String(36), nullable=False)
    term = db.Column(db.String(100), nullable=False)
    meaning = db.Column(db.String(280), nullable=False)
    example = db.Column(db.String(280), nullable=False)
    # A cleared key leaves an empty receipt so a retried import cannot restore a removed word.
    word_key = db.Column(db.String(64))
    reviewed_on = db.Column(db.Date)
    interval_days = db.Column(db.SmallInteger)
    revision = db.Column(db.Integer, nullable=False, default=1)
