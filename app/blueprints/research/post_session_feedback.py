"""Pseudonymous retrospective research review with normal partition quarantine."""
from flask import abort, current_app, render_template, request
from sqlalchemy import select
from app.blueprints.research import research_bp
from app.extensions import db
from app.models import ResearchPostSessionFeedback as Feedback, ResearchSession, ResearchSubject, ResearchPostSessionWindow as Window
from app.models.research_observations import ResearchEvaluationGroup as Partition
from app.security.decorators import roles_required
from app.services.research_workspace_queries import ms_to_local


@research_bp.get("/post-session-feedback")
@roles_required("researcher")
def post_session_feedback():
    raw = request.args.get("page", "1")
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 10000:
        abort(400)
    page = int(raw)
    rows = db.session.execute(select(Feedback, ResearchSubject.subject_code, Partition.partition_code, Window).outerjoin(
        Window, Window.feedback_id == Feedback.id).join(
        ResearchSession, ResearchSession.id == Feedback.session_id).join(
        ResearchSubject, ResearchSubject.id == ResearchSession.subject_id).join(
        Partition, Partition.subject_id == ResearchSubject.id).where(
        ResearchSession.provenance == "study", ResearchSubject.provenance == "study",
        Partition.partition_code.in_(("development", "prospective_monitor")))
        .order_by(Feedback.id.desc()).offset((page - 1) * 50).limit(51)).all()
    return render_template("research/post_session_feedback.html", rows=rows[:50], page=page,
        has_next=len(rows) > 50, to_local=lambda ms: ms_to_local(current_app.config["APP_TIMEZONE"], ms))
