"""Opt-in Web Push delivery from stored notifications, independent of visits."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
from hmac import compare_digest
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from flask import current_app, request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import func, select, update

from app.extensions import db
from app.models import Notification, NotificationKind, User
from app.models.device_push import DevicePushSubscription as Device

COOKIE = "aelms_push_device"
DEVICE_BINDING_AGE = 365 * 86400
ROLES = ("student", "teacher", "administrator", "researcher")
MESSAGE_FOREGROUND_GRACE = timedelta(seconds=4)


class SubscriptionConflict(ValueError):
    """The browser must renew its endpoint rather than transfer an account binding."""


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def settings():
    config = current_app.config
    enabled = config["DEVICE_PUSH_ENABLED"]
    public = config["PUSH_VAPID_PUBLIC_KEY"]
    private = config["PUSH_VAPID_PRIVATE_KEY_FILE"]
    subject = config["PUSH_VAPID_SUBJECT"]
    if enabled and (not re.fullmatch(r"[A-Za-z0-9_-]{87}", public)
                    or not private or not Path(private).is_file()
                    or not (subject.startswith("mailto:") or subject.startswith("https://"))):
        raise ValueError("Device notification keys are not configured")
    if enabled:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        try:
            key = serialization.load_pem_private_key(Path(private).read_bytes(), password=None)
            if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
                raise ValueError
            encoded = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            if base64.urlsafe_b64encode(encoded).decode().rstrip("=") != public:
                raise ValueError
        except (OSError, ValueError, TypeError):
            raise ValueError("Device notification keys are not configured") from None
    return enabled, public, private, subject


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="device-push-v1")


def device_cookie(device):
    return _serializer().dumps([device.public_id, device.user_id, device.auth_version])


def device_launch_ref(token, user):
    """Recognize a device notification launch for its signed-in recipient."""
    if not token or len(token) > 250:
        return None
    try:
        device_id, launch_ref = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='push-launch').loads(token, max_age=86400)
    except (BadSignature, TypeError, ValueError):
        return None
    from app.services.research_dictionary import is_opaque_ref
    if not is_opaque_ref(launch_ref):
        return None
    device = current_device(user.id)
    if device and device.public_id == device_id and device.auth_version == user.auth_version:
        return launch_ref
    return None


def current_device(user_id=None, *, lock=False):
    raw = request.cookies.get(COOKIE)
    if not raw:
        return None
    try:
        public_id, owner, version = _serializer().loads(raw, max_age=DEVICE_BINDING_AGE)
        if user_id is not None and owner != user_id:
            return None
    except (BadSignature, ValueError, TypeError):
        return None
    statement = select(Device).where(Device.public_id == public_id,
        Device.user_id == owner, Device.auth_version == version)
    return db.session.scalar(statement.with_for_update() if lock else statement)


def validate_subscription(body):
    if not isinstance(body, dict):
        raise ValueError("The device subscription is invalid.")
    endpoint = body.get("endpoint")
    if not isinstance(endpoint, str) or not 20 <= len(endpoint) <= 2048 or any(ord(c) < 33 for c in endpoint):
        raise ValueError("The device subscription is invalid.")
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        allowed = host in ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com") \
            or host.endswith(".push.services.mozilla.com") or host.endswith(".notify.windows.com")
        if url.scheme != "https" or url.port not in (None, 443) or url.username or url.password \
                or url.fragment or not allowed:
            raise ValueError
    except ValueError:
        raise ValueError("This browser's push service is not supported.") from None
    keys = body.get("keys")
    if not isinstance(keys, dict):
        raise ValueError("The device subscription keys are invalid.")
    def key(name, size):
        value = keys.get(name)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value):
            raise ValueError("The device subscription keys are invalid.")
        try:
            decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        except ValueError:
            raise ValueError("The device subscription keys are invalid.") from None
        if len(decoded) != size or (name == "p256dh" and decoded[0] != 4):
            raise ValueError("The device subscription keys are invalid.")
        if name == "p256dh":
            from cryptography.hazmat.primitives.asymmetric import ec
            try:
                ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decoded)
            except ValueError:
                raise ValueError("The device subscription keys are invalid.") from None
        return value.rstrip("=")
    public, auth = key("p256dh", 65), key("auth", 16)
    expiration = body.get("expirationTime")
    expires = now() + timedelta(days=90)
    if expiration is not None:
        if isinstance(expiration, bool) or not isinstance(expiration, (int, float)):
            raise ValueError("The device subscription expiry is invalid.")
        try:
            expires = min(expires, datetime.fromtimestamp(expiration / 1000, timezone.utc).replace(tzinfo=None))
        except (ValueError, OverflowError, OSError):
            raise ValueError("The device subscription expiry is invalid.") from None
        if expires <= now():
            raise ValueError("The device subscription has expired.")
    return endpoint, public, auth, expires


def save_subscription(actor, body, *, renewal=False):
    endpoint, public, auth, expires = validate_subscription(body)
    identity = actor.id, actor.auth_version
    cookie_id = current_device(actor.id)
    owned_id = cookie_id.id if cookie_id else None
    db.session.rollback()
    user = db.session.get(User, identity[0], populate_existing=True, with_for_update=True)
    if not user or not user.is_active_account() or user.auth_version != identity[1] or user.role not in ROLES:
        raise ValueError("Your account changed. Sign in again.")
    previous = db.session.get(Device, owned_id, populate_existing=True, with_for_update=True) if owned_id else None
    if renewal and (previous is None or not previous.enabled or previous.user_id != user.id
                    or previous.auth_version != user.auth_version):
        raise ValueError("Enable notifications on this device first.")
    digest = hashlib.sha256(endpoint.encode()).hexdigest()
    device = db.session.scalar(select(Device).where(Device.endpoint_hash == digest).with_for_update())
    if device and device.user_id != user.id:
        # Never move an active subscription between accounts implicitly.
        raise SubscriptionConflict("This device is linked to another account. Disable notifications in browser settings and try again.")
    active = device and device.enabled and device.auth_version == user.auth_version
    if not device:
        count = db.session.scalar(select(func.count()).select_from(Device).where(
            Device.user_id == user.id, Device.auth_version == user.auth_version,
            Device.enabled.is_(True), Device.expires_at > now()))
        if count >= 12:
            raise ValueError("Too many devices are enabled. Contact your centre administrator.")
        device = Device(user_id=user.id, auth_version=user.auth_version, endpoint_hash=digest,
                        endpoint=endpoint, p256dh=public, auth_key=auth)
        db.session.add(device)
    elif active and owned_id != device.id:
        raise SubscriptionConflict("Enable notifications again from this device's account settings.")
    device.auth_version = user.auth_version
    from app.i18n import ui_language
    device.language = ui_language()
    device.p256dh, device.auth_key, device.expires_at = public, auth, expires
    device.enabled, device.failures, device.retry_at = True, 0, None
    device.last_seen_at = now()
    if renewal and not active:
        device.last_notification_id = previous.last_notification_id
    elif not active:
        device.last_notification_id = db.session.scalar(select(func.max(Notification.id)).where(
            Notification.recipient_id == user.id)) or 0
    device.version = (device.version or 0) + 1
    if previous is not None and previous is not device and previous.enabled:
        # Stop the replaced endpoint while preserving the account's choice.
        previous.expires_at = now()
        previous.version += 1
    db.session.commit()
    return device


def existing_subscription(actor, body):
    """Recover a missing cookie only with proof of the original opted-in device."""
    endpoint, public, auth, _ = validate_subscription(body)
    device = db.session.scalar(select(Device).where(
        Device.endpoint_hash == hashlib.sha256(endpoint.encode()).hexdigest(),
        Device.user_id == actor.id, Device.auth_version == actor.auth_version,
        Device.enabled.is_(True)))
    if device and compare_digest(device.p256dh, public) and compare_digest(device.auth_key, auth):
        return device
    return None


def update_language(language, user_id=None):
    """A signed device binding can change its caption language, never its owner."""
    if language not in ('en', 'ar') or not current_app.config['DEVICE_PUSH_ENABLED']:
        return
    try:
        device = current_device(user_id)
        if device and device.language != language:
            device.language = language
            device.version += 1
            db.session.commit()
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning('Device language sync deferred type=%s', type(error).__name__)


def detach_other_account(user_id):
    """A shared browser must stop the previous account's private notifications."""
    try:
        device = current_device(lock=True)
        if device and device.user_id != user_id and device.enabled:
            # Suspend transport on shared sign-in; keep the owner's opt-in.
            device.expires_at = now()
            device.version += 1
            db.session.commit()
    except Exception as error:
        db.session.rollback()
        current_app.logger.warning('Device account switch deferred type=%s', type(error).__name__)


def _advance(identity, **values):
    device_id, version = identity
    db.session.execute(update(Device).where(Device.id == device_id, Device.version == version,
        Device.enabled.is_(True)).values(**values))
    db.session.commit()


def deliver_device(device_id):
    """Deliver the next unread notice, retaining later notices for the next cycle."""
    from pywebpush import webpush, WebPushException
    import requests
    device = db.session.get(Device, device_id)
    if not device or not device.enabled:
        return
    identity = device.id, device.version
    user = db.session.get(User, device.user_id)
    if not user or not user.is_active_account() or user.auth_version != device.auth_version \
            or user.role not in ROLES:
        _advance(identity, enabled=False)
        return
    if device.expires_at <= now():
        return
    notices = db.session.execute(select(Notification.id, Notification.public_id, Notification.read_at,
        Notification.title, Notification.message, Notification.kind, Notification.created_at, Notification.target_path).where(
        Notification.recipient_id == user.id, Notification.id > device.last_notification_id)
        .order_by(Notification.id).limit(50)).all()
    # A foreground chat can acknowledge a newly displayed reply before
    # it generates a second alert on the device. Leave the cursor before
    # deferred notices so an unread reply is still sent on a later cycle.
    cutoff = now() - MESSAGE_FOREGROUND_GRACE
    for index, notice in enumerate(notices):
        if (notice.kind == NotificationKind.MESSAGE_RECEIVED.value
                and notice.read_at is None and notice.created_at > cutoff):
            notices = notices[:index]
            break
    if not notices:
        db.session.rollback()
        return
    last_id = notices[-1].id
    from app.services.project_welcome import TARGET as PROJECT_WELCOME_TARGET
    unread = [row for row in notices if row.read_at is None or row.target_path == PROJECT_WELCOME_TARGET]
    from app.services.reminder_settings import is_survey_target, queued_notice_allowed, read as reminder_settings
    if any(row.kind == "engagement_reminder" for row in unread):
        from app.services.engagement_reminders import student_has_operational_group
        activity = reminder_settings("activity")
        operational = user.role != "student" or student_has_operational_group(user.id)
        unread = [row for row in unread if row.kind != "engagement_reminder" or (
            operational and current_app.config.get("ENGAGEMENT_REMINDERS_ENABLED", False)
            and queued_notice_allowed(row, user.role, activity, user.id))]
    if not unread:
        _advance(identity, last_notification_id=last_id, failures=0, retry_at=None)
        return
    subscription = {"endpoint":device.endpoint, "keys":{"p256dh":device.p256dh,"auth":device.auth_key}}
    failures = device.failures
    latest = unread[0]
    last_id = latest.id
    from app.services.notification_previews import preview
    from app.i18n import gettext_in_language
    from uuid import uuid4
    launch = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='push-launch').dumps([device.public_id, str(uuid4())])
    launch_url = ('/engagement/open/' + latest.public_id if latest.kind == 'engagement_reminder'
                  else '/notifications?device_launch=' + launch)
    if latest.target_path == PROJECT_WELCOME_TARGET:
        launch_url = '/engagement/open/' + latest.public_id
        copy = dict(title=latest.title, body=latest.message, lang="ar", dir="rtl")
    else:
        copy = preview(latest.title, latest.message, device.language)
    payload = json.dumps(dict(copy,
                             url=launch_url, tag='youth-notice-' + latest.public_id,
                             survey=latest.kind == 'engagement_reminder' and is_survey_target(latest.target_path),
                             survey_action=gettext_in_language('Answer survey', device.language)), ensure_ascii=False)
    db.session.rollback()  # No database or domain lock across network I/O.
    enabled, _, private, subject = settings()
    if not enabled:
        return
    class NoRedirectSession(requests.Session):
        def post(self, url, **kwargs):
            kwargs["allow_redirects"] = False
            return super().post(url, **kwargs)
    try:
        with NoRedirectSession() as http:
            http.trust_env = False
            webpush(subscription_info=subscription, data=payload, vapid_private_key=private,
                    vapid_claims={"sub":subject}, ttl=86400, timeout=5, requests_session=http)
        _advance(identity, last_notification_id=last_id, failures=0, retry_at=None)
    except WebPushException as error:
        status = error.response.status_code if error.response is not None else None
        if status in (404, 410):
            _advance(identity, expires_at=now(), version=identity[1] + 1)
        else:
            # Keep the cursor for retry. Never log endpoints, keys or payloads.
            delay = min(3600, 15 * 2 ** min(failures, 8))
            retry = getattr(error, "retry_after", None)
            if retry is not None:
                from email.utils import parsedate_to_datetime
                try:
                    seconds = int(retry)
                except (TypeError, ValueError):
                    try:
                        seconds = int((parsedate_to_datetime(str(retry)).astimezone(timezone.utc).replace(tzinfo=None) - now()).total_seconds())
                    except (ValueError, TypeError, OverflowError):
                        seconds = 0
                delay = max(delay, min(86400, seconds))
            _advance(identity, failures=min(failures + 1, 20), retry_at=now() + timedelta(seconds=delay))
            current_app.logger.warning("Device notification delivery deferred status=%s", status)
    except Exception as error:
        db.session.rollback()
        _advance(identity, failures=min(failures + 1, 20), retry_at=now() + timedelta(minutes=5))
        current_app.logger.warning("Device notification delivery deferred type=%s", type(error).__name__)
