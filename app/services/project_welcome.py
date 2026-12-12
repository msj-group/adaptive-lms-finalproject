"""One project announcement per eligible student account."""

from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert

from app.extensions import db
from app.models import Group, Notification, NotificationKind, User
from app.services.discussion_queries import operational_member_group_query
from app.services.notification_targets import _build_path, _validated


GROUP_CODES = ("EMP-A1-2612", "EMP-B1-2612")
TARGET = "/student/project-welcome"
NOTICE_KEY = "24370e1e-232d-46e9-9bbb-450a0db6edf4"
TITLE = "ساعدونا في تطوير Youth Learn"
PHONE_MESSAGE = (
    "نطوّر مساعدًا ذكيًا يحاول التعرّف على علامات الإحباط وتقديم المساعدة عند الحاجة. "
    "مشاركتكم في الأنشطة والاستبيانات تساعدنا في تطويره. افتحوا الإعلان لمعرفة المطلوب."
)


def eligible(user_id):
    return operational_member_group_query(user_id, "student").filter(
        Group.code.in_(GROUP_CODES), func.lower(User.email).not_in(("test@youth.com", "test1@youth.com")),
    ).first() is not None


def notice(user_id):
    return db.session.scalar(select(Notification.public_id).where(
        Notification.recipient_id == user_id, Notification.curriculum_notice_key == NOTICE_KEY))


def create_once(user_id):
    public_id = str(uuid4())
    table = Notification.__table__
    statement = insert(table).values(
        public_id=public_id, recipient_id=user_id, curriculum_notice_key=NOTICE_KEY,
        kind=NotificationKind.ANNOUNCEMENT_PUBLISHED.value, title=TITLE, message=PHONE_MESSAGE,
        target_path=_validated("student", _build_path("student.project_welcome")),
    )
    db.session.execute(statement.on_duplicate_key_update(id=table.c.id))
    created = notice(user_id) == public_id
    db.session.commit()
    return created
