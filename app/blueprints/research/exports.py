"""Research export pages (Phase 6 replacement)::

    GET   /research/exports[?page=]
    POST  /research/exports
    GET   /research/exports/<export_public_id>
    GET   /research/exports/<export_public_id>/download

Active Researcher only. Creating an export builds its ZIP once and stores it
with its description and an audit event. Every download serves exactly
those stored bytes -- never regenerated -- after re-checking their SHA-256,
and is audited too. An archive the retention rule removed is answered as
gone (410); a corrupted one is refused. The server selects the deployment's
Study-only export scope.
No file carries a name, email address, account id, mapping or
content (``research_exports``).
"""

from flask import (
    abort, current_app, flash, make_response, redirect, render_template, request, url_for,
)
from flask_login import current_user

from app.blueprints.research import research_bp
from flask_wtf import FlaskForm
from app.models import UserRole
from app.security.decorators import roles_required
from app.services import research_exports as exporter
from app.services import research_workspace_queries as queries
from app.services.research_dataset_exports import activity_answer_counts

_RESEARCHER = UserRole.RESEARCHER.value


def _tz_name():
    return current_app.config.get("APP_TIMEZONE", "UTC")


def _provenance():
    return current_app.config["RESEARCH_DATA_PROVENANCE"]


@research_bp.route("/exports", methods=["GET", "POST"])
@research_bp.route("/exports/new", methods=["GET", "POST"], endpoint="export_create")
@roles_required(_RESEARCHER)
def exports():
    if request.endpoint == "research.export_create" and request.method == "GET":
        return redirect(url_for("research.exports"), code=303)
    form = FlaskForm()
    active = queries.active_configuration()
    if request.method == "POST" and form.validate_on_submit() and active:
        status, public_id = exporter.create_export(current_user.id, active.public_id, None,
                                                    None, _tz_name(), activity_only=True)
        if status == exporter.CREATED:
            return redirect(url_for("research.export_detail", export_public_id=public_id), code=303)
        flash("The export could not be created.", "warning")
    provenance = _provenance()
    rows, total, page = queries.exports_page(
        queries.normalize_page(request.args.get("page")), provenance)
    first = (page - 1) * queries.PAGE_SIZE + 1 if rows else 0
    last = (page - 1) * queries.PAGE_SIZE + len(rows)
    responses, included_answers = activity_answer_counts(active)
    return render_template(
        "research/exports/list.html",
        active_nav="exports",
        form=form, active=active,
        responses=responses, included_answers=included_answers,
        export_enabled=bool(active and current_app.config.get("RESEARCH_COLLECTION_ENABLED")),
        rows=rows,
        tz_name=_tz_name(),
        provenance=provenance,
        provenance_labels=queries.PROVENANCE_LABELS,
        to_local=lambda ms: queries.ms_to_local(_tz_name(), ms),
        pagination={
            "first": first, "last": last, "total": total,
            "prev_url": url_for("research.exports", page=page - 1,
                view="archive" if request.args.get("view") == "archive" else None) if page > 1 else None,
            "next_url": url_for("research.exports", page=page + 1,
                view="archive" if request.args.get("view") == "archive" else None) if last < total else None,
        },
    )


@research_bp.get("/exports/<export_public_id>")
@roles_required(_RESEARCHER)
def export_detail(export_public_id):
    export = queries.export_by_public_id(export_public_id, _provenance())
    if export is None:
        abort(404)
    return render_template(
        "research/exports/detail.html",
        active_nav="exports",
        export=export,
        version=queries.configuration_version_number(export.configuration_id),
        available=exporter.archive_available(export.id),
        tz_name=_tz_name(),
        to_local=lambda ms: queries.ms_to_local(_tz_name(), ms),
        provenance=_provenance(),
        provenance_labels=queries.PROVENANCE_LABELS,
    )


@research_bp.get("/exports/<export_public_id>/download")
@roles_required(_RESEARCHER)
def export_download(export_public_id):
    export = queries.export_by_public_id(export_public_id, _provenance())
    if export is None:
        abort(404)
    status, data = exporter.download_export(current_user.id, export_public_id)
    if status == exporter.EXPIRED:
        return render_template("research/exports/unavailable.html", active_nav="exports",
                               reason="expired"), 410
    if status == exporter.CORRUPT:
        return render_template("research/exports/unavailable.html", active_nav="exports",
                               reason="corrupt"), 409
    if status != exporter.SERVED:
        abort(404)
    response = make_response(data)
    response.headers["Content-Type"] = "application/zip"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="research-export-{_provenance()}-{export_public_id}.zip"'
    )
    return response
