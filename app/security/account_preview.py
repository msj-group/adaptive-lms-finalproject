"""Account inspection using the real operator's authenticated browser session."""

import re
from secrets import compare_digest, token_urlsafe

from flask import (
    Blueprint, abort, current_app, g, has_request_context, redirect,
    render_template, request, session, url_for,
)
from flask.sessions import SecureCookieSessionInterface
from flask_login import current_user, login_fresh, login_required
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import event, or_, select

from app.extensions import db
from app.models.user import User, UserRole, UserStatus

_DIRECTORY_PATH = "/research/account-preview"
preview_bp = Blueprint("account_preview", __name__, url_prefix=_DIRECTORY_PATH)

_COOKIE = "aelms_account_preview"
PREVIEW_LOGIN_BINDING = "account_preview_login"
_MOUNT = "/account-preview/view"
_MOUNTED = re.compile(r"^(/account-preview/view/([A-Za-z0-9_-]{24}))(?=/|$)")
_REQUEST_KEY = "aelms.preview.id"
_DURATION_SECONDS = 15 * 60
_ROLES = (UserRole.STUDENT.value, UserRole.TEACHER.value, UserRole.ADMINISTRATOR.value)
_READ_BLUEPRINTS = {"account", "admin", "appearance", "messages", "notifications",
                    "student", "teacher", "workspace"}
_READ_ENDPOINTS = {"index", "engagement.open_reminder", "exit_feedback.show"}


def can_preview_accounts(user):
    return (user.is_authenticated and user.role == UserRole.RESEARCHER.value
            and user.email.lower() in current_app.config["RESEARCHER_EMAIL_ALLOWLIST"])


@preview_bp.before_request
@login_required
def _require_preview_operator():
    if not can_preview_accounts(current_user):
        abort(403)


def is_preview_request():
    return has_request_context() and _REQUEST_KEY in request.environ


class PreviewMount:
    """Mount the same read routes under a separate URL scope for each preview."""

    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        environ.pop(_REQUEST_KEY, None)
        path = environ.get("PATH_INFO", "")
        mount = _MOUNTED.match(path)
        if mount:
            environ[_REQUEST_KEY] = mount[2]
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + mount[1]
            environ["PATH_INFO"] = path[len(mount[1]):] or "/"
        return self.application(environ, start_response)


class PreviewSessionInterface(SecureCookieSessionInterface):
    def save_session(self, app, view_session, response):
        if not is_preview_request():
            return super().save_session(app, view_session, response)
        response.headers.pop("Set-Cookie", None)
        if g.get("preview_ended"):
            response.delete_cookie(_COOKIE, path=_cookie_path(), secure=app.config["SESSION_COOKIE_SECURE"],
                                   httponly=True, samesite="Lax")


def _begin_read_only(connection):
    if is_preview_request():
        # SQLAlchemy's MySQL dialect does not issue BEGIN at the DBAPI layer.
        # Use the driver directly here to avoid triggering recursive autobegin.
        with connection.connection.cursor() as cursor:
            cursor.execute("START TRANSACTION READ ONLY")


def _app_root():
    return request.script_root.rsplit(_MOUNT + "/", 1)[0] if is_preview_request() else request.script_root


def _cookie_path():
    return _app_root() + _MOUNT + "/"


def _grant_serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="aelms.account-preview.v2")


def _active_accounts():
    return select(User).where(User.role.in_(_ROLES), User.status == UserStatus.ACTIVE.value)


def _audit(action, operator, target_ref, role):
    # Production application diagnostics go to the service log, independently
    # of Researcher-visible staff activity. Use public IDs and route names only.
    current_app.logger.warning(
        f"Account preview {action} operator={operator.public_id} "
        f"target={target_ref} role={role} endpoint={request.endpoint}"
    )


def _guard_preview_request():
    if not is_preview_request():
        if request.endpoint == "account_preview.start":
            request.max_content_length = 4096
        return

    g.preview_exit_url = _app_root() + _DIRECTORY_PATH
    ending = request.endpoint == "account_preview.end" and request.method == "POST"
    if not ending and request.method not in {"GET", "HEAD"}:
        abort(405)
    if request.endpoint == "static":
        return
    if not ending and request.blueprint not in _READ_BLUEPRINTS and request.endpoint not in _READ_ENDPOINTS:
        abort(404)
    if ending:
        request.max_content_length = 4096

    try:
        grant = _grant_serializer().loads(request.cookies.get(_COOKIE, ""), max_age=_DURATION_SECONDS)
    except BadSignature:
        abort(403)
    login_binding = session.get(PREVIEW_LOGIN_BINDING, "")
    if (not compare_digest(grant["id"], request.environ[_REQUEST_KEY])
            or not compare_digest(grant["login_binding"], login_binding)):
        abort(403)
    operator = current_user._get_current_object()
    if not can_preview_accounts(operator) or not login_fresh() or operator.get_id() != grant["operator"]:
        abort(403)

    g.preview_operator = operator
    target = db.session.scalar(_active_accounts().where(User.public_id == grant["target"]))
    if not ending and (target is None or target.get_id() != grant["target_version"]):
        abort(403)
    g.preview_target = target
    g.preview_target_ref = grant["target"]

    # Only the operator is ever logged in. The alternate identity and CSRF seed
    # live in this request and are discarded before sending a response.
    session.clear()
    session[current_app.config["WTF_CSRF_FIELD_NAME"]] = grant["csrf"]
    if not ending:
        g._login_user = target
        _audit("read", operator, target.public_id, target.role)


def _protect_preview_response(response):
    if is_preview_request() and request.endpoint != "static":
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "same-origin"
        response.vary.add("Cookie")
        # Known saved links may use bare application-relative paths.
        location = response.headers.get("Location", "")
        root = request.script_root
        if not g.get("preview_ended") and location.startswith("/") and not location.startswith("//"):
            if location != root and not location.startswith(root + "/"):
                app_root = _app_root()
                if app_root:
                    location = location.removeprefix(app_root)
                response.headers["Location"] = root + location
    return response


def init_account_preview(app):
    app.wsgi_app = PreviewMount(app.wsgi_app)
    app.session_interface = PreviewSessionInterface()
    app.jinja_env.globals["can_preview_accounts"] = can_preview_accounts
    app.before_request(_guard_preview_request)
    app.after_request(_protect_preview_response)
    app.register_blueprint(preview_bp)
    with app.app_context():
        for engine in db.engines.values():
            event.listen(engine, "begin", _begin_read_only)


@preview_bp.get("")
def index():
    query = _active_accounts()
    search = request.args.get("q", "").strip()[:100]
    if search:
        query = query.where(or_(User.email.icontains(search, autoescape=True),
                                User.full_name.icontains(search, autoescape=True)))
    accounts = db.paginate(query.order_by(User.full_name, User.public_id), per_page=25, max_per_page=25)
    response = current_app.make_response(render_template(
        "research/account_preview.html", accounts=accounts, search=search, can_start=login_fresh(),
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@preview_bp.post("/start/<uuid:public_id>")
def start(public_id):
    from app.blueprints.auth.routes import home_endpoint_for

    if not login_fresh():
        abort(403)
    account = db.session.scalar(_active_accounts().where(User.public_id == str(public_id)))
    if account is None:
        abort(404)
    preview_id = token_urlsafe(18)
    if PREVIEW_LOGIN_BINDING not in session:
        session[PREVIEW_LOGIN_BINDING] = token_urlsafe(32)
    grant = {
        "login_binding": session[PREVIEW_LOGIN_BINDING],
        "id": preview_id,
        "csrf": token_urlsafe(32),
        "operator": current_user.get_id(),
        "target": account.public_id,
        "target_version": account.get_id(),
    }
    _audit("start", current_user, account.public_id, account.role)
    home = url_for(home_endpoint_for(account)).removeprefix(request.script_root)
    response = redirect(f"{request.script_root}{_MOUNT}/{preview_id}{home}", code=303)
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(_COOKIE, _grant_serializer().dumps(grant), max_age=_DURATION_SECONDS,
                        path=_cookie_path(), secure=current_app.config["SESSION_COOKIE_SECURE"],
                        httponly=True, samesite="Lax")
    return response


@preview_bp.post("/end")
def end():
    if not is_preview_request():
        abort(404)
    g.preview_ended = True
    role = g.preview_target.role if g.preview_target is not None else "unavailable"
    _audit("end", g.preview_operator, g.preview_target_ref, role)
    return redirect(g.preview_exit_url, code=303)
