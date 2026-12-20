"""Closed semantic page/context mapping; never store raw request URLs."""
from uuid import UUID, uuid5

from app.services.research_event_dictionary import page_id_for_endpoint


def notebook_context_ref(session_ref):
    """Stable for this research session, independent of credentials and LMS identity."""
    return str(uuid5(UUID(session_ref), "student.notebook.v1"))


def section_code(code, context_ref, session_ref):
    # The installed CHECK uses a closed set. Resolve only the exact reference
    # issued for this session, including when exporting after a key rotation.
    if code == "unknown" and context_ref == notebook_context_ref(session_ref):
        return "notebook"
    return code


WORD_OUTCOMES = {
    "word_added": "save", "word_edited": "revise",
    "word_removed": "unknown",  # No remove action in the installed v2 enum.
    "word_reviewed": "answer",
}
_WORD_LABELS = {action: name for name, action in WORD_OUTCOMES.items()}


def learning_action(event, section):
    """Resolve marked controls and server-only outcomes without using card data."""
    if event.event_type == "workflow_outcome" and event.detail_code == "committed" and section == "notebook":
        return _WORD_LABELS.get(event.action_code)
    if event.event_type != "action_intent" or event.detail_code != "started":
        return None
    if event.action_code == "help":
        return "open_feature_guide"
    if section in {"reader", "lesson", "speaking", "assignment"}:
        follow_up = {"submit": "confirm_bookmark", "open": "open_notebook",
                     "start": "start_review"}.get(event.action_code)
        if follow_up:
            return follow_up
    if section in {"reader", "lesson"}:
        return {"download": "download_book_pages", "pause": "pause_book_download",
                "save": "bookmark_book_item"}.get(event.action_code)
    if section in {"speaking", "assignment"} and event.action_code == "save":
        return "bookmark_teacher_feedback"
    if section == "notebook" and event.action_code == "save":
        return "save_example"
    if section in {"notebook", "dashboard"}:
        return {"open": "open_saved_item", "start": "start_review", "next": "next_review",
                "answer": "rate_word_recall",
                "complete": "mark_reviewed", "close": "leave_review"}.get(event.action_code)
    return None


def page_code(endpoint):
    # Workbook HTML was added after the original page dictionary. Reuse the
    # existing reader code; do not collect private image/media responses.
    if endpoint in {"student.workbook", "student.workbook_lesson", "student.material_open"}:
        return "reader"
    if endpoint == "workspace.search":
        return "search"
    if endpoint == "workspace.help_page":
        return "help"
    page = page_id_for_endpoint(endpoint)
    if page is None:
        return None
    if page == "workspace.student_courses":
        return "course_list"
    if page == "workspace.student_course" or page == "student.group_units":
        return "course"
    if page == "account.settings":
        return "settings"
    if page == "student.notebook":
        return "notebook"
    if page.startswith("messages."):
        return "messaging"
    if page.startswith("notifications."):
        return "notifications"
    name = page.split(".", 1)[1]
    for prefix, code in (("assignment", "assignment"), ("quiz", "quiz"), ("listening", "listening"),
                         ("speaking", "speaking"), ("lesson", "lesson"), ("attendance", "attendance"),
                         ("grade", "grades"), ("group_grade", "grades"), ("announcement", "announcement"),
                         ("discussion", "discussion"), ("episode_record", "records")):
        if name.startswith(prefix):
            return code
    return {"dashboard": "dashboard", "activities": "activity_list", "records": "records",
            "calendar": "calendar", "search": "search"}.get(name, "unknown")
