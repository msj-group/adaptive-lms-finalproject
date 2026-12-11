"""Durable notification settings shared by the application and push worker."""
from datetime import datetime, timezone
import json
from pathlib import Path
import os
from tempfile import NamedTemporaryFile

from flask import current_app

from app.services.material_config import current_material_config


ACTIVITY_FIELDS = {
    "student_enabled": True,
    "student_hours": 48,
    "teacher_enabled": True,
    "teacher_hours": 48,
}
SURVEY_FIELDS = {
    "enabled": False,
    "delay_minutes": 0,
    "unanswered_hours": 12,
    "returning_hours": 72,
}
FIELDS = {"activity": ACTIVITY_FIELDS, "survey": SURVEY_FIELDS}


def bounds(field):
    return (0, 1440) if field == "delay_minutes" else (1, 720)


def settings_path(scope):
    return current_material_config().storage_root / ".reminder-settings" / f"{scope}.json"


def _valid(field, value, default):
    if isinstance(default, bool):
        return type(value) is bool
    minimum, maximum = bounds(field)
    return type(value) is int and minimum <= value <= maximum


def read(scope):
    defaults = FIELDS[scope]
    path = settings_path(scope)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not all(
            _valid(name, data.get(name), default) for name, default in defaults.items()
        ):
            raise ValueError("Invalid settings")
        stamp = datetime.fromisoformat(data["changed_at"])
        if stamp.tzinfo is not None:
            raise ValueError("Expected a UTC timestamp")
        return {**{name: data[name] for name in defaults}, "changed_at": stamp}
    except FileNotFoundError:
        return {**defaults, "changed_at": None}
    except (OSError, ValueError, TypeError, KeyError):
        current_app.logger.warning("Could not read %s reminder settings", scope)
        return {**{name: False if isinstance(default, bool) else default
                   for name, default in defaults.items()}, "changed_at": None}


def parse_form(scope, form):
    data = {}
    for name, default in FIELDS[scope].items():
        raw = form.get(name, "")
        if isinstance(default, bool):
            data[name] = raw == "1"
            continue
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 4:
            raise ValueError("Expected a positive whole number or zero for a delay")
        value = int(raw)
        if not _valid(name, value, default):
            raise ValueError("Value out of range")
        data[name] = value
    return data


def save(scope, data):
    path = settings_path(scope)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump({**data, "changed_at": stamp}, stream)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def is_survey_target(target):
    return (target or "").startswith("/student/feedback/")


def activity_feedback_ref(target):
    prefix = "/student/feedback/activity/"
    if (target or "").startswith(prefix):
        from app.services.research_dictionary import is_opaque_ref
        ref = target[len(prefix):]
        return ref if is_opaque_ref(ref) else None
    return None


def queued_notice_allowed(row, role, activity, user_id):
    from app.models import now_ms
    from app.services.research_activity_feedback import pending_feedback

    ref = activity_feedback_ref(row.target_path)
    if ref:
        return role == "student" and pending_feedback(user_id, ref, now_ms()) is not None
    if row.kind != "engagement_reminder":
        return True
    if (is_survey_target(row.target_path) or row.title == "Continue learning"
            or "12 hours" in row.message):
        return False
    return activity.get(f"{role}_enabled", False) and (
        activity["changed_at"] is None or row.created_at >= activity["changed_at"])
