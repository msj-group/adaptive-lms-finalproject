"""Public install metadata; private application content is never offline-cached."""
from hashlib import sha256
from pathlib import Path

from flask import Blueprint, jsonify, send_from_directory, current_app, request, url_for

pwa_bp = Blueprint("pwa", __name__)


@pwa_bp.record_once
def prepare_ui_revision(state):
    """Compute the marker once per app, not at the expense of each request."""
    app = state.app
    root = Path(app.root_path)
    digest = sha256()
    marker = root.parent / "release-commit.txt"
    if marker.is_file():
        digest.update(marker.read_bytes())
    else:
        # The local workstation has no deployment marker.
        for folder in ("templates", "locales", "static"):
            for path in sorted((root / folder).rglob("*")):
                if path.suffix in {".html", ".js", ".css", ".json"} and path.is_file():
                    digest.update(path.relative_to(root).as_posix().encode() + b"\0")
                    digest.update(path.read_bytes())
    revision = digest.hexdigest()[:20]
    app.extensions["ui_revision"] = revision
    app.jinja_env.globals["ui_revision"] = revision


@pwa_bp.app_url_defaults
def version_ui_assets(endpoint, values):
    # Keep manifest, start URL and worker scope stable across installations.
    if endpoint == "static" and str(values.get("filename", "")).endswith((".css", ".js")):
        values.setdefault("rev", current_app.extensions["ui_revision"])


@pwa_bp.get("/app-version")
def app_version():
    response = jsonify(revision=current_app.extensions["ui_revision"])
    response.headers["Cache-Control"] = "no-store"
    return response


@pwa_bp.get("/favicon.ico")
def favicon():
    """Serve the app icon for browsers that request the root fallback."""
    return current_app.send_static_file("pwa/learn-192.png")


@pwa_bp.get("/manifest.webmanifest")
def manifest():
    response = jsonify({
        "id": "/", "name": "Youth Learn", "short_name": "Youth Learn",
        "description": "Your Youth Learn learning workspace",
        "start_url": "/", "scope": "/", "lang": "en",
        "display": "fullscreen", "display_override": ["fullscreen", "standalone"],
        "orientation": "any", "theme_color": "#eaf4ff", "background_color": "#eaf4ff",
        "categories": ["education"],
        "related_applications": [{"platform":"webapp", "id":request.url_root,
                                  "url":url_for("pwa.manifest", _external=True)}],
        "icons": [{"src": url_for("static", filename=f"pwa/{asset}-{size}.png"),
                   "sizes": f"{size}x{size}", "type": "image/png", "purpose": purpose}
                  for asset, purpose in (("learn", "any"), ("learn-safe", "maskable"))
                  for size in (192, 512)],
    })
    response.mimetype = "application/manifest+json"
    response.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@pwa_bp.get("/service-worker.js")
def service_worker():
    response = send_from_directory(current_app.static_folder, "js/service_worker.js",
                                   mimetype="application/javascript", conditional=True)
    response.headers["Cache-Control"] = "no-cache, max-age=0, must-revalidate"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
