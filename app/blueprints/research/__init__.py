"""The separate Researcher workspace (Phase 6 replacement).

Its own layout and navigation, and no link from or to any Administrator,
Teacher or Student page. Accounts use the shared login; workspace rules
require an active Researcher. The old login URL is a compatibility alias;
see ``access.py``.

**Headers.** Every response Flask finalizes for a path under ``/research`` --
pages, redirects, the login redirect, 403, 404 and 405 alike -- carries
``Cache-Control: private, no-store`` and ``Vary: Cookie`` through the
application-wide, path-scoped hook below (a blueprint hook would miss
Flask's own 404/405, which have no blueprint).
"""

from flask import Blueprint, abort, redirect, request, url_for
from flask_login import current_user

research_bp = Blueprint("research", __name__, url_prefix="/research")


def _is_research_path(path):
    prefix = research_bp.url_prefix
    return path == prefix or path.startswith(prefix + "/")


@research_bp.before_request
def collection_workspace():
    public = {"research.index", "research.dashboard", "research.live", "research.login", "research.logout",
              "research.exports", "research.export_create", "research.export_detail", "research.export_download"}
    # Keep other management, quality and collection controls closed.
    groups_view = (request.endpoint == "research.manage" and request.method in {"GET", "HEAD"}
                   and request.args.get("section") == "groups")
    group_assignment = (request.endpoint == "research.assign_evaluation_group" and request.method == "POST")
    if request.endpoint in public or groups_view or group_assignment:
        return None
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login", next=request.path))
    if current_user.role != "researcher":
        abort(403)
    if request.method in {"GET", "HEAD"}:
        return redirect(url_for("research.dashboard"), code=303)
    abort(410)


@research_bp.after_app_request
def _no_store_under_research(response):
    if _is_research_path(request.path):
        response.headers["Cache-Control"] = "private, no-store"
        response.vary.add("Cookie")
    return response


from app.blueprints.research import access  # noqa: E402,F401
from app.blueprints.research import workspace  # noqa: E402,F401
from app.blueprints.research import configurations  # noqa: E402,F401
from app.blueprints.research import exports  # noqa: E402,F401
from app.blueprints.research import storage  # noqa: E402,F401
from app.blueprints.research import collection_review  # noqa: E402,F401
from app.blueprints.research import controls  # noqa: E402,F401
from app.blueprints.research import live  # noqa: E402,F401
from app.blueprints.research import staff_activity  # noqa: E402,F401
from app.blueprints.research import post_session_feedback  # noqa: E402,F401
