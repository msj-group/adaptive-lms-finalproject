"""Private two-participant correspondence.

Student/Teacher academic contacts keep their operational-Group authorization
and existing transaction chain. Active Administrators may contact other active
platform accounts; other roles may contact active Administrators. Administrative
sends use a separate locked current-role proof. Every read stays membership-scoped,
with signed actor/recipient/thread tokens and nonce idempotency on native POSTs.
No Administrator can inspect a conversation they do not participate in.
"""

from flask import (
    abort,
    current_app,
    flash,
    get_flashed_messages,
    jsonify,
    redirect,
    request,
    url_for,
)
from flask_login import current_user

from app.blueprints.collector.hooks import note_outcome
from app.extensions import db
from app.services.communication_presentation import live_requested
from app.services.query_presentation import render_query_page
from app.blueprints.messages import messages_bp
from app.models import MESSAGE_BODY_MAX_LENGTH, MESSAGE_SUBJECT_MAX_LENGTH, UserRole
from app.security.decorators import roles_required
from app.services import message_transactions, message_management, administrative_messages
from app.services.message_queries import (
    MESSAGE_ROLES, AdministrativeRelationship, administrative_pair,
    CONVERSATION_PAGE_SIZE,
    PAGE_SIZE,
    RECIPIENT_LIMIT,
    ROLE_LABELS,
    build_conversation_view,
    build_inbox_view,
    canonical_public_id,
    conversation_page,
    inbox_page,
    member_thread,
    latest_thread_for_pair,
    normalize_page,
    orient_pair,
    permitted_recipient,
    permitted_recipients,
    reply_sent_with_nonce,
    reply_state,
    recent_conversations,
    thread_created_with_nonce,
)
from app.services.message_text import (
    CONTROL,
    MISSING,
    RECIPIENT_QUERY_MAX_LENGTH,
    TOO_LONG,
    normalize_body,
    normalize_recipient_query,
    normalize_subject,
)
from app.services.message_tokens import (
    PURPOSE_CREATE,
    PURPOSE_REPLY,
    PURPOSE_EDIT, PURPOSE_HIDE, PURPOSE_CLEAR, make_action_token, load_action_token,
    load_token,
    make_token,
)
from app.services.notification_delivery import notify_message_received
from app.services.notification_queries import (
    acknowledge_conversation_notices, conversation_notice_cursor, unread_count,
)

_MEMBER_ROLES = MESSAGE_ROLES

_SUBJECT_ERRORS = {
    MISSING: "Enter a subject.",
    CONTROL: "The subject contains characters that cannot be used.",
    TOO_LONG: f"The subject must be at most {MESSAGE_SUBJECT_MAX_LENGTH} characters.",
}

_BODY_ERRORS = {
    MISSING: "Enter a message.",
    CONTROL: "The message contains characters that cannot be used.",
    TOO_LONG: f"The message must be at most {MESSAGE_BODY_MAX_LENGTH} characters.",
}

_RECIPIENT_UNAVAILABLE = (
    "That person is not available to message right now. Choose an available contact."
)
_FORM_UNVERIFIED = (
    "This form could not be verified. It may have expired or been opened for a different "
    "conversation. Review your message and send it again."
)
_READ_ONLY = (
    "Replies are unavailable because a participant is inactive or the required relationship has ended. "
    "You can still read your conversation."
)
_CONFLICT = "Your message could not be sent because of a conflicting change. Please try again."


#: Research outcomes are noted only for Student senders (Phase 6).
_STUDENT_ROLE = UserRole.STUDENT.value


def _tz_name():
    return current_app.config.get("APP_TIMEZONE", "UTC")


def _private(template, **context):
    response = render_query_page(template, **context)
    response.headers["Cache-Control"] = "private, no-store"
    response.vary.add("Cookie")
    return response


def _sent_response(thread_public_id, message, category, message_id=None):
    """A committed native outcome, independent of visible flash filtering."""
    thread_url = url_for("messages.thread", thread_public_id=thread_public_id)
    if message_id is not None and current_user.role == _STUDENT_ROLE:
        from app.services.research_activity_feedback import feedback_destination, opaque_ref
        from app.models import now_ms
        offered = feedback_destination("messaging", message_id, "الرسائل", "sent", now_ms(), thread_url,
            context_override=opaque_ref("page-context-v1", current_user.public_id, "messaging"))
        if offered != thread_url:
            thread_url = url_for("messages.thread", thread_public_id=thread_public_id,
                                 activity_feedback=offered.rsplit("/", 1)[-1])
    if request.headers.get("X-Communication-Response") == "json":
        response = jsonify(status="sent", thread_public_id=thread_public_id,
            thread_url=thread_url,
            actor=f"{current_user.public_id}:{current_user.auth_version}:{current_user.role}")
        response.headers["Cache-Control"] = "private, no-store"
        response.vary.add("Cookie")
        return response
    flash(message, category)
    return redirect(thread_url, code=303)


def _audience_label(role):
    """How the acting role names the people it can message."""
    return {
        UserRole.STUDENT.value: "teachers and administrators",
        UserRole.TEACHER.value: "students and administrators",
        UserRole.ADMINISTRATOR.value: "platform contacts",
        UserRole.RESEARCHER.value: "administrators",
    }.get(role, "contacts")


# ----------------------------------------------------------------------
# Inbox
# ----------------------------------------------------------------------


@messages_bp.get("")
@roles_required(*_MEMBER_ROLES)
def inbox():
    """The acting user's own threads, newest message first, 20 per page."""
    tz_name = _tz_name()
    page = normalize_page(request.args.get("page"))
    query_text = normalize_recipient_query(request.args.get("q"))
    rows, has_next = inbox_page(current_user.id, page, query_text)
    if not rows and page > 1:
        page = 1
        rows, has_next = inbox_page(current_user.id, page, query_text)
    return _private(
        "messages/inbox.html",
        conversations=build_inbox_view(rows, current_user.id, tz_name),
        page=page,
        has_next=has_next,
        has_prev=page > 1,
        page_size=PAGE_SIZE,
        audience=_audience_label(current_user.role),
        recipients=() if live_requested() else permitted_recipients(current_user.id, current_user.role),
        query_text=query_text,
        tz_name=tz_name,
    )


# ----------------------------------------------------------------------
# New thread
# ----------------------------------------------------------------------


def _render_picker(actor_id, actor_role):
    query_text = normalize_recipient_query(request.args.get("q"))
    return _private(
        "messages/new.html",
        mode="picker",
        conversations=build_inbox_view(recent_conversations(actor_id, cap=8), actor_id, _tz_name()),
        recipients=permitted_recipients(actor_id, actor_role, query_text),
        query_text=query_text,
        query_max=RECIPIENT_QUERY_MAX_LENGTH,
        recipient_limit=RECIPIENT_LIMIT,
        audience=_audience_label(actor_role),
    )


def _render_compose(recipient, actor_public_id, subject="", body="", nonce=None,
                    errors=None, form_error=None):
    """The compose form for one permitted recipient, with a create token
    bound to this actor and this recipient. A re-render after a text error
    keeps the original nonce; any other render mints a new one."""
    return _private(
        "messages/new.html",
        mode="compose",
        conversations=build_inbox_view(recent_conversations(current_user.id, cap=8), current_user.id, _tz_name()),
        recipients=permitted_recipients(current_user.id, current_user.role),
        audience=_audience_label(current_user.role),
        recipient={
            "public_id": recipient["public_id"],
            "full_name": recipient["full_name"],
            "role_label": ROLE_LABELS[recipient["role"]],
        },
        message_state=make_token(
            PURPOSE_CREATE, actor_public_id, recipient["public_id"], nonce
        ),
        subject=subject,
        body=body,
        errors=errors or {},
        form_error=form_error,
        subject_max=MESSAGE_SUBJECT_MAX_LENGTH,
        body_max=MESSAGE_BODY_MAX_LENGTH,
    )


def _to_picker(message=_RECIPIENT_UNAVAILABLE, category="warning"):
    flash(message, category)
    return redirect(url_for("messages.new_thread"))


@messages_bp.get("/new")
@roles_required(*_MEMBER_ROLES)
def new_thread():
    """Without ``to``: the bounded list of currently permitted recipients.
    With ``to=<public id>``: the compose form, only if that person is a
    permitted recipient right now -- otherwise the same generic notice for
    every reason."""
    actor_id, actor_role = current_user.id, current_user.role
    requested = request.args.get("to")
    if requested is None:
        return _render_picker(actor_id, actor_role)
    recipient = permitted_recipient(actor_id, actor_role, requested)
    if recipient is None:
        return _to_picker()
    existing = latest_thread_for_pair(actor_id, recipient["id"])
    if existing:
        return redirect(url_for("messages.thread", thread_public_id=existing))
    return _render_compose(recipient, current_user.public_id)


@messages_bp.post("/new")
@roles_required(*_MEMBER_ROLES)
def create_thread():
    """Create a thread with its first message.

    Order: identify the recipient field, verify the token (and resolve an
    already-used nonce back to its thread), re-check the recipient with a
    non-authoritative preview, validate the text, then hand over to the
    locked transaction, which proves everything again before writing.
    """
    # Captured once, before any transaction reset can expire the row.
    actor_id = current_user.id
    actor_role = current_user.role
    actor_public_id = current_user.public_id

    recipient_public_id = canonical_public_id(request.form.get("recipient"))
    if recipient_public_id is None:
        return _to_picker()
    subject_raw = request.form.get("subject", "Private conversation")
    body_raw = request.form.get("body", "")

    payload = load_token(
        PURPOSE_CREATE, request.form.get("message_state"), actor_public_id, recipient_public_id
    )
    if payload is not None:
        existing = thread_created_with_nonce(actor_id, payload["nonce"])
        if existing is not None:
            return _sent_response(existing, "This message was already sent.", "info")

    recipient = permitted_recipient(actor_id, actor_role, recipient_public_id)
    if recipient is None:
        return _to_picker()
    if payload is None:
        return _render_compose(
            recipient, actor_public_id, subject=subject_raw, body=body_raw,
            form_error=_FORM_UNVERIFIED,
        )

    subject, subject_error = normalize_subject(subject_raw)
    body, body_error = normalize_body(body_raw)
    errors = {}
    if subject_error:
        errors["subject"] = _SUBJECT_ERRORS[subject_error]
    if body_error:
        errors["body"] = _BODY_ERRORS[body_error]
    if errors:
        if actor_role == _STUDENT_ROLE:
            note_outcome("message_send", "rejected")
        return _render_compose(
            recipient, actor_public_id, subject=subject_raw, body=body_raw,
            nonce=payload["nonce"], errors=errors,
        )

    direct = administrative_pair(actor_id, actor_role, recipient["id"], recipient["role"])
    if direct is not None:
        outcome = administrative_messages.send_new_thread(
            actor_id, recipient["id"], subject, body, payload["nonce"])
    else:
        pair = orient_pair(actor_id, actor_role, recipient["id"], recipient["role"])
        if pair is None:
            return _to_picker()
        student_id, teacher_id = pair
        outcome = message_transactions.send_new_thread(
            actor_id, recipient["id"], student_id, teacher_id, subject, body, payload["nonce"]
        )

    if outcome.status == message_transactions.SENT:
        if actor_role == _STUDENT_ROLE:
            note_outcome("message_send", "sent")
        response = _sent_response(outcome.thread_public_id, "Message sent.", "success", outcome.message_id)
        notify_message_received(outcome.message_id)
        return response
    if outcome.status == message_transactions.DUPLICATE:
        return _sent_response(outcome.thread_public_id, "This message was already sent.", "info")
    if outcome.status == message_transactions.UNAVAILABLE:
        return _to_picker()
    return _to_picker(_CONFLICT, "danger")


# ----------------------------------------------------------------------
# Conversation
# ----------------------------------------------------------------------


def _thread_or_404(user_id, thread_public_id):
    thread = member_thread(user_id, thread_public_id)
    if thread is None:
        abort(404)
    return thread


def _render_thread(thread, viewer_id, viewer_public_id, draft="", nonce=None,
                   body_error=None, form_error=None, edit_id=None, edit_draft=None, edit_error=None):
    """The conversation page. Read-only when the current relationship no
    longer allows a reply; a reply token is minted only when it does."""
    tz_name = _tz_name()
    page = normalize_page(request.args.get("page"))
    # Capture the notice cursor before reading messages, so a concurrent
    # arrival can only be acknowledged by a response that includes it.
    cursor = None
    if request.method == "GET" and page == 1:
        cursor = conversation_notice_cursor(
            viewer_id, url_for("messages.thread", thread_public_id=thread["public_id"]),
        )
    rows, has_older = conversation_page(thread["id"], page, viewer_id)
    if not rows and page > 1:
        page = 1
        rows, has_older = conversation_page(thread["id"], page, viewer_id)
    state = reply_state(thread["id"], viewer_id)
    can_reply = state.relationship is not None
    other = None
    if state.other is not None:
        other = {
            "full_name": state.other["full_name"],
            "role_label": ROLE_LABELS.get(state.other["role"], "Member"),
        }
    can_manage = message_management.available()
    message_views = build_conversation_view(rows, viewer_id, tz_name)
    live = live_requested()
    edit_id = None if live else edit_id or request.args.get("edit")
    for message in message_views:
        message["edit_state"] = None
        message["hide_state"] = None
        if can_manage and message["from_viewer"]:
            for purpose, key in ((PURPOSE_EDIT, "edit_state"), (PURPOSE_HIDE, "hide_state")):
                message[key] = make_action_token(purpose, viewer_public_id, thread["public_id"], message["public_id"], message["revision"])
        message["editing"] = can_manage and message["from_viewer"] and message["public_id"] == edit_id
        message["edit_body"] = edit_draft if message["editing"] and edit_draft is not None else message["body"]
    latest = message_management.latest_message_public_id(thread["id"]) if can_manage else None
    # Delivery acknowledgement is protocol data, independent of visible banners.
    outcomes = () if live else get_flashed_messages(with_categories=True)
    sent = {"Message sent.", "Reply sent.", "This message was already sent.", "This reply was already sent."}
    send_confirmed = any(category in {"success", "info"} and message in sent
                         for category, message in outcomes)
    send_blocked = bool(body_error or form_error or any(
        category in {"warning", "danger", "error"} for category, _ in outcomes))
    return _private(
        "messages/thread.html",
        thread={"public_id": thread["public_id"], "subject": thread["subject"]},
        messages=message_views,
        notification_cursor=cursor,
        can_manage=can_manage,
        message_send_confirmed=send_confirmed,
        message_send_blocked=send_blocked,
        clear_state=make_action_token(PURPOSE_CLEAR, viewer_public_id, thread["public_id"], thread["public_id"], latest) if latest else None,
        edit_error=edit_error,
        recipients=() if live else permitted_recipients(viewer_id, current_user.role),
        audience=_audience_label(current_user.role),
        conversations=build_inbox_view(recent_conversations(viewer_id, cap=8), viewer_id, tz_name),
        other=other,
        page=page,
        has_older=has_older,
        has_newer=page > 1,
        page_size=CONVERSATION_PAGE_SIZE,
        can_reply=can_reply,
        administrative_contact=isinstance(state.relationship, AdministrativeRelationship) or
            current_user.role in (UserRole.ADMINISTRATOR.value, UserRole.RESEARCHER.value) or
            bool(state.other and state.other["role"] == UserRole.ADMINISTRATOR.value),
        message_state=(
            make_token(PURPOSE_REPLY, viewer_public_id, thread["public_id"], nonce)
            if can_reply
            else None
        ),
        draft=draft,
        body_error=body_error,
        form_error=form_error,
        body_max=MESSAGE_BODY_MAX_LENGTH,
        tz_name=tz_name,
    )


@messages_bp.get("/threads/<thread_public_id>")
@roles_required(*_MEMBER_ROLES)
def thread(thread_public_id):
    """One conversation, 50 messages per page in reading order. Reads
    never write."""
    found = _thread_or_404(current_user.id, thread_public_id)
    return _render_thread(found, current_user.id, current_user.public_id)


@messages_bp.post("/threads/<thread_public_id>/notifications/read")
@roles_required(*_MEMBER_ROLES)
def read_thread_notifications(thread_public_id):
    """A foreground timeline acknowledges its displayed conversation."""
    found = _thread_or_404(current_user.id, thread_public_id)
    cursor = canonical_public_id(request.form.get("cursor"))
    if cursor is None:
        abort(400)
    target = url_for("messages.thread", thread_public_id=found["public_id"])
    acknowledge_conversation_notices(current_user.id, target, cursor)
    db.session.commit()
    response = jsonify(unread_count=unread_count(current_user.id))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@messages_bp.post("/threads/<thread_public_id>/reply")
@roles_required(*_MEMBER_ROLES)
def reply(thread_public_id):
    """Append one reply, only while the relationship still allows it."""
    actor_id = current_user.id
    actor_public_id = current_user.public_id
    actor_role = current_user.role

    found = _thread_or_404(actor_id, thread_public_id)
    thread_url = url_for("messages.thread", thread_public_id=found["public_id"])
    body_raw = request.form.get("body", "")

    payload = load_token(
        PURPOSE_REPLY, request.form.get("message_state"), actor_public_id, found["public_id"]
    )
    if payload is not None and reply_sent_with_nonce(actor_id, found["id"], payload["nonce"]):
        return _sent_response(found["public_id"], "This reply was already sent.", "info")

    state = reply_state(found["id"], actor_id)
    if state.relationship is None:
        flash(_READ_ONLY, "warning")
        return redirect(thread_url)
    if payload is None:
        return _render_thread(
            found, actor_id, actor_public_id, draft=body_raw, form_error=_FORM_UNVERIFIED
        )

    body, body_error = normalize_body(body_raw)
    if body_error:
        if actor_role == _STUDENT_ROLE:
            note_outcome("message_send", "rejected")
        return _render_thread(
            found, actor_id, actor_public_id, draft=body_raw, nonce=payload["nonce"],
            body_error=_BODY_ERRORS[body_error],
        )

    if isinstance(state.relationship, AdministrativeRelationship):
        outcome = administrative_messages.send_reply(
            actor_id, state.other["user_id"], found["id"], body, payload["nonce"])
    else:
        outcome = message_transactions.send_reply(
            actor_id, state.other["user_id"], state.student_id, state.teacher_id,
            found["id"], body, payload["nonce"],
        )
    if outcome.status == message_transactions.SENT:
        if actor_role == _STUDENT_ROLE:
            note_outcome("message_send", "sent")
        response = _sent_response(found["public_id"], "Reply sent.", "success", outcome.message_id)
        notify_message_received(outcome.message_id)
        return response
    if outcome.status == message_transactions.DUPLICATE:
        return _sent_response(found["public_id"], "This reply was already sent.", "info")
    if outcome.status == message_transactions.UNAVAILABLE:
        flash(_READ_ONLY, "warning")
        return redirect(thread_url)
    flash(_CONFLICT, "danger")
    return redirect(thread_url)


# Sender-owned display operations remain available for historical conversations.
# Sending separately re-proves the applicable academic or administrative policy.
@messages_bp.post("/threads/<thread_public_id>/messages/<message_public_id>/edit")
@roles_required(*_MEMBER_ROLES)
def edit_message(thread_public_id, message_public_id):
    return _change_message(thread_public_id, message_public_id, PURPOSE_EDIT)


@messages_bp.post("/threads/<thread_public_id>/messages/<message_public_id>/hide")
@roles_required(*_MEMBER_ROLES)
def hide_message(thread_public_id, message_public_id):
    return _change_message(thread_public_id, message_public_id, PURPOSE_HIDE)


def _change_message(thread_public_id, message_public_id, purpose):
    actor_id, actor_public_id = current_user.id, current_user.public_id
    found = _thread_or_404(actor_id, thread_public_id)
    if canonical_public_id(message_public_id) is None:
        abort(404)
    thread_url = url_for("messages.thread", thread_public_id=found["public_id"], page=normalize_page(request.args.get("page")))
    if not message_management.available():
        flash("Message editing and deletion are not available yet.", "warning")
        return redirect(thread_url)
    payload = load_action_token(purpose, request.form.get("message_state"), actor_public_id, found["public_id"], message_public_id)
    if payload is None:
        if purpose == PURPOSE_EDIT:
            return _render_thread(found, actor_id, actor_public_id, edit_id=message_public_id, edit_draft=request.form.get("body", ""), edit_error="This edit form could not be verified. Review your edit before saving again.")
        flash("This action could not be verified. Refresh the conversation and try again.", "warning")
        return redirect(thread_url)
    body = None
    if purpose == PURPOSE_EDIT:
        body, error = normalize_body(request.form.get("body", ""))
        if error:
            return _render_thread(found, actor_id, actor_public_id, edit_id=message_public_id, edit_draft=request.form.get("body", ""), edit_error=_BODY_ERRORS[error])
    outcome = message_management.change_message(actor_id, found["id"], message_public_id, "edit" if purpose == PURPOSE_EDIT else "hide", body, payload["revision"], payload["nonce"])
    if outcome in ("saved", "duplicate"):
        flash("Message updated." if purpose == PURPOSE_EDIT else "Message deleted for both participants.", "success")
    elif outcome == "stale":
        if purpose == PURPOSE_EDIT:
            return _render_thread(found, actor_id, actor_public_id, edit_id=message_public_id, edit_draft=request.form.get("body", ""), edit_error="This message changed since you opened the form. Review your edit before saving again.")
        flash("This message changed. Refresh it before deleting.", "warning")
    else:
        flash("The message could not be changed. Refresh the conversation and try again.", "warning")
    return redirect(thread_url)


@messages_bp.post("/threads/<thread_public_id>/clear")
@roles_required(*_MEMBER_ROLES)
def clear_conversation(thread_public_id):
    actor_id, actor_public_id = current_user.id, current_user.public_id
    found = _thread_or_404(actor_id, thread_public_id)
    thread_url = url_for("messages.thread", thread_public_id=found["public_id"])
    if not message_management.available():
        flash("Conversation deletion is not available yet.", "warning")
        return redirect(thread_url)
    payload = load_action_token(PURPOSE_CLEAR, request.form.get("message_state"), actor_public_id, found["public_id"], found["public_id"])
    if payload is None:
        flash("This action could not be verified. Refresh the conversation and try again.", "warning")
        return redirect(thread_url)
    outcome = message_management.clear_thread(actor_id, found["id"], payload["revision"], payload["nonce"])
    if outcome in ("saved", "duplicate"):
        flash("Conversation deleted from your messages. New replies will appear again.", "success")
        return redirect(url_for("messages.inbox"))
    flash("A newer reply may have arrived. Refresh the conversation before deleting it.", "warning")
    return redirect(thread_url)
