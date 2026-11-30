from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.blueprints.auth.forms import LoginForm
from app.blueprints.collector.hooks import authenticated_user_id, end_session_on_logout
from app.extensions import limiter
from app.models.user import User, UserRole
from app.security.account_preview import PREVIEW_LOGIN_BINDING
from app.security.passwords import verify_password
from app.security.redirects import get_safe_redirect_target
from app.services.staff_activity import track

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

# All roles authenticate through this entry and reach their own home.
# Researcher authorization stays inside the separate workspace. An unknown
# role is refused rather than sent to a sample page or another workspace.
ROLE_HOME_ENDPOINT = {
    UserRole.ADMINISTRATOR.value: "admin.dashboard",
    UserRole.TEACHER.value: "teacher.dashboard",
    UserRole.STUDENT.value: "student.dashboard",
    UserRole.RESEARCHER.value: "research.dashboard",
}


def home_endpoint_for(user):
    endpoint = ROLE_HOME_ENDPOINT.get(user.role)
    if endpoint is None:
        abort(403)
    return endpoint


def login_target_for(user, candidate):
    """Honor safe return paths; Researchers return only to their workspace."""
    home = url_for(home_endpoint_for(user))
    target = get_safe_redirect_target(candidate)
    if user.role == UserRole.RESEARCHER.value:
        if target and (target == "/research" or target.startswith("/research/")) \
                and not target.startswith(("/research/login", "/research/logout")):
            return target
        return home
    return target or home


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.shared_limit("10 per minute", scope="account-login")
def login():
    if current_user.is_authenticated:
        return redirect(url_for(home_endpoint_for(current_user)))

    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data.strip().lower()).first()
        if (
            user
            and user.is_active_account()
            and verify_password(user.password_hash, form.password.data)
        ):
            login_user(user, remember=bool(form.remember_device.data))
            session.pop(PREVIEW_LOGIN_BINDING, None)
            from app.services.device_push import detach_other_account
            detach_other_account(user.id)
            track(user, "login")
            session.pop("workspace_opening_target", None)
            return redirect(login_target_for(user, request.args.get("next")))
        flash("Invalid email or password.", "danger")

    return render_template("auth/login.html", form=form)


@auth_bp.post("/remember-device")
@login_required
@limiter.limit("10 per minute")
def remember_device():
    # The signed identity includes auth_version; password changes revoke it.
    session["_remember"] = "set"
    response = jsonify(remembered=True)
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@auth_bp.get("/placement")
def placement():
    """Public presentation placeholder; no attempt, scoring or stored data."""
    return render_template("auth/placement.html")


@auth_bp.get("/opening")
@login_required
def opening():
    """Redirect old transition URLs without rendering an intermediate page."""
    home_endpoint = home_endpoint_for(current_user)
    candidate = session.pop("workspace_opening_target", None)
    target = login_target_for(current_user, candidate) if isinstance(candidate, str) else url_for(home_endpoint)
    response = redirect(target)
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    from app.services.engagement_reminders import on_logout
    on_logout(current_user.id, current_user.auth_version, request.form.get('engagement_confirmed') == '1')
    # Phase 6: close this browser's research session, if any. Best-effort:
    # it never raises, so research can never prevent a logout.
    end_session_on_logout(authenticated_user_id())
    track(current_user, "logout")
    session.pop("workspace_opening_target", None)
    # Device opt-in persists independently of this login session.
    session.pop(PREVIEW_LOGIN_BINDING, None)
    logout_user()
    response = redirect(url_for("auth.login"))
    return response
