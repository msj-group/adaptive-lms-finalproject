"""Private collection quality/partition review; never expose reserved test labels."""
from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError
from wtforms import HiddenField, SelectField, SubmitField
from wtforms.validators import DataRequired
from app.i18n import LocalizedFlaskForm
from app.blueprints.research import research_bp
from app.extensions import db
from app.models import ResearchConfiguration, ResearchSession, ResearchSubject, now_ms
from app.models.research_observations import ResearchEvaluationGroup as Partition, ResearchSamplingState
from app.security.decorators import roles_required
from app.services.research_quality import read_latest_reports
from app.services.research_storage_contract import COLLECTION_SCHEMA
from app.services.research_workspace_queries import active_configuration, ms_to_local


class PartitionForm(LocalizedFlaskForm):
    state = HiddenField(validators=[DataRequired()])
    partition = SelectField("Evaluation group", choices=[("", "Select a group"), ("development", "Model training"),
        ("locked_final_test", "Reserved final test"), ("prospective_monitor", "Future monitoring")], validators=[DataRequired()])
    submit = SubmitField("Assign group")


def _signer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="research.evaluation-group")


def _activity_subjects(configuration_id):
    """Include the full current activity cohort regardless of answers or ratings."""
    return db.select(ResearchSession.subject_id).join(
        ResearchSamplingState, ResearchSamplingState.session_id == ResearchSession.id
    ).where(ResearchSession.configuration_id == configuration_id,
            ResearchSession.provenance == "study",
            ResearchSamplingState.collection_mode == "activity_feedback")


@research_bp.get("/collection-quality")
@roles_required("researcher")
def collection_quality():
    if request.endpoint == "research.collection_quality":
        from app.blueprints.research.workspace import management_redirect
        return management_redirect("groups" if request.args.get("view") == "groups" else "quality")
    enabled = current_app.config.get("RESEARCH_COLLECTION_ENABLED", False)
    reports, development_reports, participants = [], [], []
    forms = {}
    live_readiness = None
    page = request.args.get("page", "1")
    if len(page) > 5 or not page.isascii() or not page.isdigit() or not 1 <= int(page) <= 10000:
        abort(400)
    page = int(page)
    if enabled and request.args.get("section") == "groups":
        active = active_configuration()
        if active and current_app.config["RESEARCH_DATA_PROVENANCE"] == "study":
            participants = db.session.query(
                ResearchSubject.subject_code, Partition.partition_code, Partition.version,
                Partition.development_exposed_at_ms,
            ).join(Partition, Partition.subject_id == ResearchSubject.id).filter(
                ResearchSubject.provenance == "study",
                ResearchSubject.id.in_(_activity_subjects(active.id)),
            ).order_by(ResearchSubject.id).offset((page - 1) * 50).limit(51).all()
            for row in participants[:50]:
                if row.partition_code != "unassigned":
                    continue
                form = PartitionForm()
                if row.development_exposed_at_ms is not None:
                    form.partition.choices = [choice for choice in form.partition.choices
                                              if choice[0] != "locked_final_test"]
                form.state.data = _signer().dumps(
                    [current_user.public_id, row.subject_code, row.version, active.public_id])
                forms[row.subject_code] = form
    elif enabled:
        from app.services.research_collection_readiness import collection_readiness
        live_readiness = collection_readiness(active_configuration(),
            current_app.config["RESEARCH_DATA_PROVENANCE"], now_ms())
        if live_readiness:
            live_readiness["since"] = ms_to_local(current_app.config["APP_TIMEZONE"], live_readiness["since_ms"])
            live_readiness["cutoff"] = ms_to_local(current_app.config["APP_TIMEZONE"], live_readiness["cutoff_ms"])
        reports = read_latest_reports(db.session.connection(), now_ms=now_ms(), limit=10)
        development_reports = read_latest_reports(db.session.connection(), now_ms=now_ms(), limit=5, scope_code="development")
    return render_template("research/collection_quality.html", active_nav="quality", enabled=enabled, reports=reports,
        development_reports=development_reports,
        participants=participants[:50], forms=forms, page=page, has_next=len(participants) > 50,
        now=now_ms(), live_readiness=live_readiness,
        to_local=lambda value: ms_to_local(current_app.config["APP_TIMEZONE"], value))


@research_bp.post("/participants/<subject_code>/evaluation-group")
@roles_required("researcher")
def assign_evaluation_group(subject_code):
    if (not current_app.config.get("RESEARCH_COLLECTION_ENABLED", False)
            or current_app.config["RESEARCH_DATA_PROVENANCE"] != "study"):
        abort(404)
    form = PartitionForm()
    if not form.validate_on_submit():
        abort(400)
    try:
        token = _signer().loads(form.state.data, max_age=3600)
    except BadData:
        abort(400)
    if (not isinstance(token, list) or len(token) != 4 or token[:2] != [current_user.public_id, subject_code]
            or type(token[2]) is not int or not isinstance(token[3], str)):
        abort(400)
    actor_id = current_user.id
    db.session.rollback()
    from app.services.research_configuration_transactions import _lock_researcher
    from app.services.research_control_gate import lock_all_configurations
    actor = _lock_researcher(actor_id)
    if actor is None:
        abort(403)
    lock_all_configurations()
    active = db.session.query(ResearchConfiguration).filter_by(
        current_marker=1, event_schema_version=COLLECTION_SCHEMA, public_id=token[3],
    ).with_for_update().first()
    if active is None:
        abort(409)
    subject = db.session.query(ResearchSubject).filter_by(
        subject_code=subject_code, provenance="study",
    ).with_for_update().first()
    if subject is None or not db.session.execute(
            _activity_subjects(active.id).where(ResearchSession.subject_id == subject.id)
            .limit(1).with_for_update()).first():
        abort(404)
    part = db.session.query(Partition).filter_by(subject_id=subject.id).with_for_update().first()
    if part is None:
        abort(404)
    if part.version != token[2] or part.partition_code != "unassigned":
        db.session.rollback()
        flash("This participant already has a group or the form is stale. Reload the page.", "warning")
        return redirect(url_for("research.manage", section="groups"))
    if form.partition.data == "locked_final_test" and part.development_exposed_at_ms is not None:
        abort(409)
    moment = now_ms()
    part.partition_code = form.partition.data
    part.assigned_by_id, part.assigned_at_ms = actor.id, moment
    part.locked_at_ms = moment if part.partition_code == "locked_final_test" else None
    part.assignment_reason = {"development": "development_pilot", "locked_final_test": "predeclared_split", "prospective_monitor": "prospective_review"}[part.partition_code]
    part.version += 1
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("The group could not be saved. Reload and try again.", "danger")
    else:
        flash("Evaluation group recorded. Final-test data stays quarantined.", "success")
    return redirect(url_for("research.manage", section="groups"))
