"""Separate bounded dataset. Final-test/unassigned participants are quarantined.

Reads only the caller's consistent snapshot. Features use exact grant membership;
raw answers and predictor columns are separate files. No identity links are read.
"""
from collections import Counter
import hashlib
import io
import json
import zipfile

from flask import current_app
from sqlalchemy import case, func
from app.extensions import db
from app.models import ResearchConfiguration, ResearchSession, ResearchSubject
from app.models.research_observations import (
    ResearchObservation as Event, ResearchQuestion as Prompt, ResearchSamplingState as State,
    ResearchSamplingOpportunity as Opportunity, ResearchFeatureMembership as Membership,
    ResearchEvaluationGroup as Partition, ResearchProtocol as Protocol,
    ResearchDeliveryReceipt as Receipt,
)
from app.services.research_dictionary import EVENT_SCHEMA_VERSION, EXPORT_FORMAT, PROTOCOL_VERSION, FEATURE_VERSION
from app.services.research_pages import learning_action, section_code
from app.services.research_features import build_features, RENDER_TIMING_SEMANTICS
from app.services.research_context_features import build_context_features, CONTEXT_FEATURE_VERSION
from app.models.research_post_session_feedback import ResearchPostSessionFeedback as PostFeedback
from app.models.research_post_session_window import ResearchPostSessionWindow as PostWindow

SESSION_BATCH_SIZE = 500
DAY_MS = 86_400_000


def _export_sessions(configuration_id, provenance, *, activity_only):
    """Shared scope for the export and its aggregate preview, before optional filters."""
    from app.services.research_scope import export_session_provenances
    query = db.session.query(ResearchSession, ResearchSubject.subject_code, State.release_ref,
                             Partition.partition_code).select_from(ResearchSession).join(
        ResearchSubject, ResearchSubject.id == ResearchSession.subject_id).join(
        State, State.session_id == ResearchSession.id).join(Partition, Partition.subject_id == ResearchSession.subject_id).filter(
        ResearchSession.configuration_id == configuration_id,
        ResearchSession.provenance.in_(export_session_provenances(provenance)),
        ResearchSubject.provenance == "study",
        Partition.partition_code.in_(("development", "prospective_monitor")))
    if activity_only:
        query = query.filter(State.collection_mode == "activity_feedback")
    return query


def session_summary(configuration, moment_ms):
    """Study totals across settings, current usage and the exact full export scope."""
    provenance = current_app.config["RESEARCH_DATA_PROVENANCE"]
    expiry = ResearchSession.last_seen_at_ms + ResearchConfiguration.retention_days * DAY_MS
    stored, first_expiry, due, soon = db.session.query(
        func.count(ResearchSession.id), func.min(expiry),
        func.count(case((expiry <= moment_ms, 1))),
        func.count(case(((expiry > moment_ms) & (expiry <= moment_ms + 7 * DAY_MS), 1))),
    ).select_from(ResearchSession).join(
        ResearchConfiguration, ResearchConfiguration.id == ResearchSession.configuration_id
    ).filter(ResearchSession.provenance == provenance).one()
    current = used = events = included = 0
    export_expiry = None
    if configuration is not None:
        current, used, events = db.session.query(
            func.count(ResearchSession.id),
            func.count(case((ResearchSession.events_accepted > 0, 1))),
            func.coalesce(func.sum(ResearchSession.events_accepted), 0),
        ).select_from(ResearchSession).join(State, State.session_id == ResearchSession.id).filter(
            ResearchSession.configuration_id == configuration.id,
            ResearchSession.provenance == provenance,
            State.collection_mode == "activity_feedback",
        ).one()
        included, oldest = _export_sessions(configuration.id, provenance, activity_only=True).with_entities(
            func.count(ResearchSession.id), func.min(ResearchSession.last_seen_at_ms)).one()
        if oldest is not None:
            export_expiry = oldest + configuration.retention_days * DAY_MS
    return dict(stored=stored, current=current, used=used, events=int(events), included=included,
                first_expiry=first_expiry, export_expiry=export_expiry, due=due, soon=soon)


def activity_answer_counts(configuration):
    """Count answered records only. Never read ratings or infer training eligibility."""
    from app.models.research_activity_feedback import ResearchActivityFeedback as Feedback

    if configuration is None:
        return 0, 0
    provenance = current_app.config["RESEARCH_DATA_PROVENANCE"]
    included = _export_sessions(configuration.id, provenance, activity_only=True).with_entities(
        ResearchSession.id.label("session_id")).subquery()
    return db.session.query(func.count(), func.count(included.c.session_id)).select_from(
        Feedback).join(ResearchSession, ResearchSession.id == Feedback.session_id).outerjoin(
        included, included.c.session_id == Feedback.session_id).filter(
        ResearchSession.configuration_id == configuration.id,
        ResearchSession.provenance == provenance,
        Feedback.answered_at_ms.is_not(None),
    ).one()


def _append_batch(sessions, configuration, protocol, cutoff_ms, activity_only, add, totals, notes):
    """Keep every session and its complete context together in the same batch."""
    from app.services.research_exports import ExportTooLarge, ClockAhead
    session_map = {s.id: (s.public_id, code, release, partition) for s, code, release, partition in sessions}
    ids = list(session_map)
    events = db.session.query(Event).filter(Event.session_id.in_(ids)).order_by(Event.id).limit(100001).all() if ids else []
    opportunities = db.session.query(Opportunity).filter(Opportunity.session_id.in_(ids)).order_by(Opportunity.id).limit(100001).all() if ids else []
    opp_map = {o.id: o for o in opportunities}
    prompts = db.session.query(Prompt).filter(Prompt.opportunity_id.in_(list(opp_map))).order_by(Prompt.id).limit(5001).all() if opp_map else []
    receipts = db.session.query(Receipt).filter(Receipt.session_id.in_(ids)).order_by(Receipt.id).limit(100001).all() if ids else []
    post_feedback = db.session.query(PostFeedback).filter(PostFeedback.session_id.in_(ids)).order_by(PostFeedback.id).limit(5001).all() if ids else []
    post_windows = db.session.query(PostWindow).filter(PostWindow.feedback_id.in_([f.id for f in post_feedback])).all() if post_feedback else []
    post_window_map = {w.feedback_id:w for w in post_windows}
    totals.update(events=len(events), opportunities=len(opportunities), prompts=len(prompts),
                  receipts=len(receipts), post_session_feedback=len(post_feedback))
    if (totals["events"] > 100000 or totals["opportunities"] > 100000 or totals["prompts"] > 5000
            or totals["receipts"] > 100000 or totals["post_session_feedback"] > 5000):
        raise ExportTooLarge()
    server_times = [s.last_seen_at_ms for s, *_ in sessions]
    server_times += [e.received_at_ms for e in events]
    server_times += [o.decided_at_ms for o in opportunities]
    server_times += [r.received_at_ms for r in receipts]
    server_times += [stamp for f in post_feedback for stamp in (f.created_at_ms, f.responded_at_ms) if stamp is not None]
    server_times += [w.frozen_at_ms for w in post_windows]
    for p in prompts:
        server_times += [x for x in (p.granted_at_ms, p.render_received_at_ms, p.response_received_at_ms, p.terminal_at_ms) if x is not None]
    if max(server_times, default=0) > cutoff_ms:
        raise ClockAhead()
    event_map = {e.id: e for e in events}
    memberships = db.session.query(Membership).filter(Membership.prompt_id.in_([p.id for p in prompts])).limit(500001).all() if prompts else []
    totals["memberships"] += len(memberships)
    if totals["memberships"] > 500000:
        raise ExportTooLarge()
    members = {}
    for m in memberships:
        if m.event_id not in event_map:
            raise ValueError("Incomplete decision membership.")
        members.setdefault(m.prompt_id, []).append(event_map[m.event_id])
    add("sessions.csv", ["session_ref", "subject_code", "release_ref", "analysis_partition", "provenance", "started_at_ms", "last_seen_at_ms", "ended_at_ms"],
        [(*session_map[s.id], s.provenance, s.started_at_ms, s.last_seen_at_ms, s.ended_at_ms) for s, *_ in sessions])
    event_columns = [c.name for c in Event.__table__.columns if c.name not in {"id", "session_id"}]
    add("events.csv", ["session_ref", *event_columns],
        [(session_map[e.session_id][0], *(getattr(e, c) for c in event_columns)) for e in events])

    # Derive from this same filtered snapshot. No join to private notebook
    # data and no change to the raw event or training table schemas.
    def named_actions():
        for event in events:
            if event.event_type not in {"workflow_outcome", "action_intent"}:
                continue
            session_ref = session_map[event.session_id][0]
            section = section_code(event.context_code, event.context_ref, session_ref)
            name = learning_action(event, section)
            if name:
                confirmed = event.event_type == "workflow_outcome" and event.source == "server"
                yield session_ref, event.event_uid, section, name, "committed" if confirmed else "intent"

    add("learning_actions.csv", ["session_ref", "event_uid", "section", "learning_action", "evidence"],
        named_actions())
    add("opportunities.csv", ["session_ref", "opportunity_slot", "due_visible_ms", "decided_at_ms", "decision", "reason_code", "selection_permille", "reserved_at_ms"],
        [(session_map[o.session_id][0], o.opportunity_slot, o.due_visible_ms, o.decided_at_ms, o.decision, o.reason_code, o.selection_permille, o.reserved_at_ms) for o in opportunities])
    receipt_columns = [c.name for c in Receipt.__table__.columns if c.name not in {"id", "session_id"}]
    add("delivery.csv", ["session_ref", *receipt_columns],
        [(session_map[r.session_id][0], *(getattr(r, c) for c in receipt_columns)) for r in receipts])
    labels, feature_rows, membership_rows, context_rows, assistance_rows = [], [], [], [], []
    for p in prompts:
        session_ref, code, release, partition = session_map[opp_map[p.opportunity_id].session_id]
        derived = ("expired" if p.status == "reserved" and cutoff_ms >= p.expires_at_ms else
                   "no_response" if p.status == "rendered" and cutoff_ms > p.response_deadline_ms else p.status)
        eligible = p.status == "answered" and p.answer_timely and p.quality_code == "eligible"
        labels.append((p.public_id, session_ref, code, partition, derived, p.granted_at_ms, p.rendered_at_ms,
                       p.reference_start_ms, p.reference_end_ms, p.response_received_at_ms,
                       p.rating, p.cause_mask, p.help_requested, p.answer_timely, p.quality_code, bool(eligible),
                       int(p.rating >= 3) if eligible else None, p.display_locale, p.help_question_shown,
                       p.render_clock_uncertainty_ms, p.render_received_at_ms, p.response_deadline_ms, p.expires_at_ms))
        selected = members.get(p.id, [])
        feature = build_features(selected, cutoff_ms=p.granted_at_ms,
            minimum_observed_ms=configuration.min_observed_seconds * 1000,
            maximum_clock_uncertainty_ms=protocol.maximum_clock_uncertainty_ms)
        feature_rows.append((p.public_id, code, partition, release, p.granted_at_ms,
                             json.dumps(feature, sort_keys=True, separators=(",", ":"))))
        context_feature = build_context_features(selected, cutoff_ms=p.granted_at_ms, base_features=feature)
        context_rows.append((p.public_id, code, partition, release, p.granted_at_ms,
                             json.dumps(context_feature, sort_keys=True, separators=(",", ":"))))
        # Optional preferences are outcomes of the questionnaire, not predictors.
        answered = p.status == "answered"
        mask = p.cause_mask if answered else None
        assistance_rows.append((p.public_id, partition, bool(eligible), p.help_question_shown,
            p.help_requested if answered else None,
            *(bool(mask & bit) if mask is not None else None for bit in (1, 2, 4, 8, 16))))
        membership_rows.extend((p.public_id, e.event_uid) for e in selected)
    add("labels.csv", ["prompt_ref", "session_ref", "subject_code", "analysis_partition", "derived_status", "granted_at_ms", "rendered_at_ms",
        "reference_start_ms", "reference_end_ms", "response_received_at_ms", "rating", "cause_mask", "help_requested", "answer_timely", "quality_code", "primary_label_eligible",
        "moderate_or_higher_label", "display_locale", "help_question_shown", "render_clock_uncertainty_ms", "render_received_at_ms", "response_deadline_ms", "expires_at_ms"], labels)
    add("features.csv", ["prompt_ref", "subject_code", "analysis_partition", "release_ref", "cutoff_ms", "feature_payload_json"], feature_rows)
    add("membership.csv", ["prompt_ref", "event_uid"], membership_rows)
    add("context_features.csv", ["prompt_ref", "subject_code", "analysis_partition", "release_ref", "cutoff_ms", "feature_payload_json"], context_rows)
    add("assistance_preferences.csv", ["prompt_ref", "analysis_partition", "primary_label_eligible", "help_question_shown",
        "help_requested", "cause_interface", "cause_technical", "cause_content", "cause_other", "cause_unsure"], assistance_rows)
    post_labels, post_features, post_membership = [], [], []
    events_by_uid = {event.event_uid:event for event in events}
    for feedback in post_feedback:
        window = post_window_map.get(feedback.id)
        valid = window is not None and window.valid_for(feedback)
        eligible = valid and feedback.status == "answered"
        post_labels.append((feedback.public_id, *session_map[feedback.session_id], feedback.assessment_type,
            feedback.instrument_version, feedback.feedback_release_ref, feedback.visit_started_at_ms,
            feedback.reference_start_ms, feedback.reference_end_ms, feedback.created_at_ms, feedback.status,
            feedback.responded_at_ms, feedback.responded_at_ms-feedback.reference_end_ms if feedback.responded_at_ms is not None else None,
            feedback.rating, feedback.cause_mask, feedback.help_requested, feedback.display_locale, False,
            bool(eligible), int(feedback.rating >= 3) if eligible else None,
            window.observed_ms if window else None, "post_session_reported_frustration.v1"))
        if valid:
            if not isinstance(window.member_event_uids,list) or len(window.member_event_uids)>10000:
                raise ValueError("Invalid frozen post-session membership.")
            for uid in window.member_event_uids:
                event = events_by_uid.get(uid)
                if (event is None or event.session_id != feedback.session_id or event.occurred_at_ms >= window.cutoff_ms
                        or event.received_at_ms >= window.cutoff_ms):
                    raise ValueError("Incomplete frozen post-session membership.")
                post_membership.append((feedback.public_id,uid))
            if totals["post_memberships"] + len(post_membership) > 500000:
                raise ExportTooLarge()
            post_features.append((feedback.public_id, session_map[feedback.session_id][1],
                session_map[feedback.session_id][3], feedback.feedback_release_ref, window.cutoff_ms,
                window.frozen_at_ms, window.feature_version,
                json.dumps(window.feature_payload,sort_keys=True,separators=(",", ":"))))
    add("post_session_feedback.csv", ["feedback_ref", "session_ref", "subject_code", "session_release_ref", "analysis_partition",
        "assessment_type", "instrument_version", "feedback_release_ref", "visit_started_at_ms", "reference_start_ms", "reference_end_ms",
        "created_at_ms", "status", "response_received_at_ms", "response_delay_ms", "rating", "cause_mask", "help_requested", "display_locale", "primary_label_eligible",
        "post_session_training_label_eligible", "post_session_moderate_or_higher_label", "observed_ms", "training_target_version"], post_labels)
    add("post_session_features.csv", ["feedback_ref", "subject_code", "analysis_partition", "release_ref", "cutoff_ms", "frozen_at_ms", "feature_version", "feature_payload_json"],post_features)
    add("post_session_membership.csv", ["feedback_ref", "event_uid"],post_membership)
    totals["post_memberships"] += len(post_membership)
    totals["post_session_training_labels"] += sum(bool(row[20]) for row in post_labels)
    if activity_only:
        from app.services.research_activity_exports import add_activity_exports
        batch_counts, batch_notes = add_activity_exports(add, events, session_map, cutoff_ms,
                                                         protocol.maximum_clock_uncertainty_ms)
        totals.update(batch_counts)
        if totals["experience_feedback"] > 5000:
            raise ExportTooLarge()
        notes.extend(batch_notes)


def build_export(configuration_id, period_from, period_to, cutoff_ms, tz_name, group_public_ids=None,
                 *, activity_only=False):
    from app.services.research_exports import _bounds, _csv
    from app.services.research_export_groups import normalize_groups, group_condition
    provenance = current_app.config["RESEARCH_DATA_PROVENANCE"]
    selected_groups = normalize_groups(group_public_ids)
    configuration = db.session.get(ResearchConfiguration, configuration_id)
    protocol = db.session.get(Protocol, configuration_id)
    if configuration is None or protocol is None:
        raise ValueError("Select a prepared collection configuration.")
    lower, upper = _bounds(period_from, period_to, tz_name)
    query = _export_sessions(configuration_id, provenance, activity_only=activity_only).filter(
        group_condition(selected_groups))
    if lower is not None:
        query = query.filter(ResearchSession.started_at_ms >= lower)
    if upper is not None:
        query = query.filter(ResearchSession.started_at_ms < upper)

    buffers, dictionary, notes = {}, [], []
    old_prefixes = ("opportunities.csv", "labels.csv", "features.csv", "membership.csv",
                    "context_features.csv", "assistance_preferences.csv", "post_session_")

    def add(name, header, rows):
        if activity_only and name.startswith(old_prefixes):
            return
        if name in buffers:
            buffers[name].write(_csv(None, rows))
            return
        buffers[name] = io.BytesIO()
        buffers[name].write(_csv(header, rows))
        if name == "learning_actions.csv":
            descriptions = {
                "session_ref": "Join to events.csv together with event_uid.",
                "event_uid": "Existing event. Never count this row as an additional event.",
                "section": "Resolved control context or notebook domain for a committed write.",
                "learning_action": "Optional named interaction. Absence does not imply non-use.",
                "evidence": "intent means a control activation. committed confirms a saved server change, not learning success.",
            }
            dictionary.extend((name, key, descriptions[key]) for key in header)
            return
        dictionary.extend((name, key, "Optional questionnaire outcome; never a detector predictor or proof of help effectiveness. Missing is not no; unselected causes do not prove absence."
            if name in {"assistance_preferences.csv", "post_session_feedback.csv"} else "Server source metadata; never a predictor." if key in {
            "rating", "cause_mask", "help_requested", "quality_code", "answer_timely", "derived_status",
            "rendered_at_ms", "response_received_at_ms"} else "See the versioned data contract and feature missing/support metadata.") for key in header)

    # All pages share the caller's repeatable-read snapshot. Emit headers even for an empty scope.
    totals, refs, subjects = Counter(), [], set()
    oldest = last_id = None
    while True:
        page = query if last_id is None else query.filter(ResearchSession.id > last_id)
        sessions = page.order_by(ResearchSession.id).limit(SESSION_BATCH_SIZE).all()
        if not sessions and refs:
            break
        _append_batch(sessions, configuration, protocol, cutoff_ms, activity_only, add, totals, notes)
        for session, *_ in sessions:
            refs.append(session.public_id)
            subjects.add(session.subject_id)
            if oldest is None or session.last_seen_at_ms < oldest:
                oldest = session.last_seen_at_ms
        if len(sessions) < SESSION_BATCH_SIZE:
            break
        last_id = sessions[-1][0].id

    files = {name: buffer.getvalue() for name, buffer in buffers.items()}
    if activity_only:
        files["activity_feedback_notes.json"] = json.dumps(notes, ensure_ascii=False).encode("utf-8")
    files["data_dictionary.csv"] = _csv(["file", "column", "description"], dictionary)
    expiry = (oldest if oldest is not None else cutoff_ms) + configuration.retention_days * DAY_MS
    counts = {key: totals[key] for key in ("events", "prompts", "post_session_feedback", "post_session_training_labels")}
    counts.update(subjects=len(subjects), sessions=len(refs), oldest_last_seen_ms=oldest,
                  _session_refs=refs, _subject_ids=sorted(subjects), _expiry_at_ms=expiry)
    manifest = {"format": EXPORT_FORMAT, "event_schema_version": EVENT_SCHEMA_VERSION,
        "learning_actions": {"file": "learning_actions.csv", "version": "learning-actions.v1",
            "join": ["session_ref", "event_uid"], "usage": "Descriptive subset of events, not additional observations, labels or training features."},
        "protocol_version": PROTOCOL_VERSION, "feature_version": FEATURE_VERSION,
        "context_feature_version": CONTEXT_FEATURE_VERSION,
        "post_session_feedback_contract": {
            "file": "post_session_feedback.csv", "instrument_version": "post-session.v1",
            "kind": "Retrospective training self-report delivered after a visit with sufficient recorded activity.",
            "reference": "The 120-second window before the last server presence heartbeat, requiring at least max(90 seconds, configured minimum) of valid visible coverage and known/acceptable event clocks. Insufficient visits receive learning reminders instead.",
            "question": "During the final two minutes of that visit, how frustrated did you feel on this platform?",
            "timing": "created_at_ms and response_received_at_ms are server times; response_delay_ms measures delay from reference_end_ms.",
            "analysis": "Answered valid frozen windows supply post_session_training_label_eligible=true for target post_session_reported_frustration.v1. Raw 3–5 maps to 1 and 1–2 to 0. primary_label_eligible remains the distinct momentary-target flag; never silently mix target types or treat missing/skipped answers as negatives.",
            "predictors": "post_session_features.csv stores frozen pre-departure predictors; post_session_membership.csv proves event membership. No event occurring or received at/after cutoff enters the snapshot. Questionnaire answers, response delay and invitation metadata are not predictors.",
            "recall": "Response delay is retained. Retrospective labels can be used to train the explicitly retrospective target and compared by delay strata; a dataset's coverage gate alone does not establish accuracy or suitability for a momentary detector.",
            "scope": "Same session, subject, cohort, partition quarantine and retention rules as this export."},
        "collection_instrumentation_revision": "reader-workbook-context.20261108",
        "cross_device_contract": {
            "activation": "Native semantic click/change/submit events cover touch, mouse and keyboard activation. No key identities or typed text are collected.",
            "viewport": "Closed phone/tablet/desktop codes mean narrow/medium/wide viewport classes, not hardware identity; a resized desktop can change class.",
            "capabilities": "PointerEvent availability does not establish a physical mouse and is not required for semantic action features. Unsupported or unknown channels remain missing, never emotional labels.",
            "evaluation": "Keep every session/device of one participant in the same train/test partition. Review delivery, eligible-label yield and model performance across supported viewport/input journeys; viewport alone cannot establish physical-device fairness.",
        },
        "assistance_contract": {
            "context": "context_features.csv uses frozen pre-grant membership only; labels and preferences are separate.",
            "preferences": "help_requested and reported causes are optional labels. Missing is not no; unselected causes do not prove absence.",
            "effectiveness": "Not measured by this baseline. No adaptive intervention is delivered by collection.",
            "future_evaluation": "Record model/policy version, offered help type, offer/render/accept/decline/use, pre-intervention context, outcomes and an appropriate comparison. Keep intervention data separate from baseline detector training.",
        },
        "dataset_kind": "study", "cutoff_ms": cutoff_ms,
        "configuration_version": configuration.version_number, "retention_days": configuration.retention_days,
        "configuration_policy": {k: getattr(configuration, k) for k in (
            "session_inactivity_minutes", "max_prompts_per_session", "max_prompts_per_day", "lookback_seconds",
            "min_observed_seconds", "random_prompt_permille", "activity_end_prompt_permille", "offer_ttl_seconds", "response_window_seconds")},
        "protocol_policy": {k: getattr(protocol, k) for k in ("study_timezone", "first_opportunity_seconds", "opportunity_step_seconds",
            "minimum_spacing_seconds", "heartbeat_seconds", "maximum_gap_seconds", "maximum_clock_uncertainty_ms")},
        "filters": {"provenance": provenance, "group_public_ids": list(selected_groups),
                    "group_filter_basis": "active_enrollment_at_export_snapshot" if selected_groups else "all_groups",
                    "timezone": tz_name, "session_start_local_from": str(period_from) if period_from else None,
                    "session_start_local_to": str(period_to) if period_to else None},
        "counts": {k: v for k, v in counts.items() if not k.startswith("_")},
        "quarantine": "Unassigned and locked-final-test participants are excluded from all normal review files, including events and ratings.",
        "time_contract": "One committed read snapshot before export cutoff. Each prompt uses only immutable event membership frozen at grant G; W=[G-120000,G). Browser render T is separate; late/uncertain/misaligned answers never primary labels.",
        "render_timing_semantics": {"version": RENDER_TIMING_SEMANTICS,
            "new_validation": "Keep E unchanged. Known 0<=u<=protocol maximum and R>=G are required; J=[E-u,E+u] intersect [G,R] must be nonempty with max(J)<=G+5000.",
            "recorded_eligibility": "Stored quality and primary eligibility record the decision made at collection. Export does not reclassify them.",
            "answer_deadline": "Unchanged: stored rendered_at_ms plus the recorded response window."},
        "predictor_allowlist": "Only feature_payload_json.values with its missing/support/denominator metadata. Never label fields, identities, subject/session IDs, render/response timing, causes, help preference, partition, sampling decisions or quality metadata.",
        "missing_label_rule": "Only primary_label_eligible=true supplies the momentary target; only post_session_training_label_eligible=true supplies the separately versioned retrospective target. Skip, nonresponse, unprompted and poor-quality windows are not negatives. Raw 1–5 answers remain unchanged.",
        "primary_label_mapping": "Predeclared study moderate-or-higher reported frustration: raw 3–5 -> 1; raw 1–2 -> 0, only for eligible windows. This is an operational self-report target, not a diagnosis or proof of helpful intervention.",
        "evaluation": "Split by participant before model fitting/tuning. Model-training and prospective-monitor groups remain separate. Final-test release requires a separate frozen-model approval.",
        "question": "In the two minutes before this question was sent, how frustrated did you feel on this platform?",
        "limitations": ["Viewport class is not physical device identity.", "Browser delivery/render reports do not prove attention.", "Actual device and data-quality verification remains required."],
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}}
    if activity_only:
        from app.services.research_activity_exports import CONTRACT
        activity_counts = {key: totals[key] for key in ("experience_feedback", "experience_training_labels", "decision_windows")}
        counts.update(activity_counts)
        manifest["counts"].update(activity_counts)
        for key in ("post_session_feedback_contract", "question", "render_timing_semantics",
                    "primary_label_mapping", "time_contract", "missing_label_rule",
                    "assistance_contract", "protocol_policy", "configuration_policy"):
            manifest.pop(key)
        manifest.update(collection_instrumentation_revision="activity-feedback.v1",
                        protocol_version="activity-feedback.v1", activity_contract=CONTRACT)
    raw_manifest = json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=True).encode("utf-8")
    files["manifest.json"] = raw_manifest
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue(), manifest, counts, hashlib.sha256(raw_manifest).hexdigest()
