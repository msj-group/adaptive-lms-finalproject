"""Separate retrospective outcomes from as-of decision features."""
from bisect import bisect_left
from collections import defaultdict
import json

from app.models.research_activity_feedback import ResearchActivityFeedback
from app.services.research_activity_feedback import CONTEXT_KINDS, TRAINING_RESPONSE_MS
from app.services.research_features import WINDOW_MS, build_features


MIN_VISIBLE_MS = 15_000
BIN_MS = 15_000
CONTRACT = {
    "outcomes": "One 1–5 self-report after a specific completed experience. Activity and context outcomes have different targets. Missing responses carry no rating.",
    "activity_feedback.csv": "Response metadata and eligibility for retrospective prediction only. Title, content and direct LMS identifiers are omitted.",
    "activity_feedback_notes.json": "Student-authored notes for qualitative review, joined by feedback_ref. Keep separate from predictor data and redact any identifiers before sharing.",
    "activity_completion_features.csv": "Features over up to 120 seconds in the same context. Observation and server receipt both precede completion.",
    "decision_windows.csv": "Unlabelled candidate decision moments over the whole platform. Predictors use only evidence available before the cutoff. Candidate class and join keys are metadata.",
    "candidate_families": "Ordinary visible use, revision, timeout, rejected workflow, media failure and explicit retry. These behaviors are not observed states of frustration.",
    "timing": "A final rating is not copied to earlier decision windows. Compare practical assistance triggers against later workflow outcomes or an intervention experiment.",
    "eligibility": "Response within 15 minutes of completion and at least 15 seconds of supported pre-completion visibility. This gate does not establish validity in a new domain.",
}


def _trigger(event):
    if event.event_type == "visible_interval" and event.detail_code == "visible":
        return "observed_use"
    if event.event_type == "workflow_outcome" and event.detail_code in {"rejected", "failed"}:
        return "workflow_problem"
    if event.event_type == "request_finish" and event.detail_code in {"timeout", "network_unknown"}:
        return "request_problem"
    if event.event_type == "media_action" and event.detail_code == "playback_error":
        return "media_problem"
    if event.event_type == "revision_count" or event.event_type == "action_intent" and event.action_code == "retry":
        return "retry_or_revision"
    return None


def add_activity_exports(add, events, session_map, cutoff_ms, max_uncertainty):
    from app.services.research_exports import ClockAhead, ExportTooLarge

    feedback = (ResearchActivityFeedback.query.filter(ResearchActivityFeedback.session_id.in_(session_map))
                .order_by(ResearchActivityFeedback.completed_at_ms).limit(5001).all()) if session_map else []
    if len(feedback) > 5000:
        raise ExportTooLarge()
    if any(max(row.completed_at_ms, row.offered_at_ms, row.answered_at_ms or 0) > cutoff_ms for row in feedback):
        raise ClockAhead()

    tracks = defaultdict(list)
    for event in events:
        if event.context_ref:
            tracks[event.session_id, event.context_ref].append(event)
    times, support = {}, {}
    for key, rows in tracks.items():
        rows.sort(key=lambda event: event.occurred_at_ms)
        times[key] = [event.occurred_at_ms for event in rows]
        first_support = {}
        for event in rows:
            if event.event_type == "measurement_support":
                first_support.setdefault(event.detail_code, event)
        support[key] = tuple(first_support.values())

    def before(key, at):
        time_index = times.get(key, [])
        rows = tracks.get(key, [])
        start = bisect_left(time_index, at - 2 * WINDOW_MS)
        stop = bisect_left(time_index, at)
        available = [event for event in (*support.get(key, ()), *rows[start:stop])
                     if event.occurred_at_ms < at and event.received_at_ms < at]
        return build_features(available, cutoff_ms=at,
                              minimum_observed_ms=MIN_VISIBLE_MS, maximum_clock_uncertainty_ms=max_uncertainty)

    outcomes, completion_features, decisions = [], [], []
    for row in feedback:
        session_ref, subject, release, partition = session_map[row.session_id]
        features = before((row.session_id, row.context_ref), row.completed_at_ms)
        delay = row.answered_at_ms - row.completed_at_ms if row.answered_at_ms is not None else None
        eligible = delay is not None and 0 <= delay <= TRAINING_RESPONSE_MS and features["quality"]["coverage_sufficient"]
        target = ("context" if row.kind in CONTEXT_KINDS else "activity") + "_reported_frustration.v1"
        outcomes.append((row.attempt_ref, session_ref, subject, partition, row.context_ref, row.kind, row.completion,
                         target, row.completed_at_ms, row.answered_at_ms, delay, row.rating, eligible,
                         int(row.rating >= 3) if eligible else None))
        completion_features.append((row.attempt_ref, release, row.completed_at_ms, json.dumps(features, separators=(",", ":"))))
    for key, rows in tracks.items():
        session_id, context_ref = key
        session_ref, subject, release, partition = session_map[session_id]
        selected = {}
        for event in rows:
            trigger = _trigger(event)
            at = max(event.occurred_at_ms, event.received_at_ms) + 1
            if not trigger or at > cutoff_ms:
                continue
            if event.source == "client" and (event.clock_uncertainty_ms is None
                    or event.clock_uncertainty_ms > max_uncertainty):
                continue
            bin_key = at // BIN_MS
            current = selected.get(bin_key)
            if current is None or ((trigger == "observed_use", at) < (current[0] == "observed_use", current[1])):
                selected[bin_key] = (trigger, at, event.context_code)
        for trigger, at, code in sorted(selected.values(), key=lambda item: item[1]):
            features = before(key, at)
            decisions.append((session_ref, subject, partition, release, context_ref, code, at, trigger,
                              json.dumps(features, separators=(",", ":"))))
    add("activity_feedback.csv", [
        "feedback_ref", "session_ref", "subject_code", "analysis_partition", "context_ref", "kind",
        "completion", "target_version", "completed_at_ms", "answered_at_ms", "response_delay_ms",
        "rating", "training_label_eligible", "moderate_or_higher_label"], outcomes)
    add("activity_completion_features.csv", ["feedback_ref", "release_ref", "cutoff_ms", "feature_payload_json"], completion_features)
    add("decision_windows.csv", ["session_ref", "subject_code", "analysis_partition", "release_ref",
        "context_ref", "context_code", "cutoff_ms", "candidate_class", "feature_payload_json"], decisions)
    notes = [{"feedback_ref": row.attempt_ref, "note": row.note} for row in feedback
             if row.answered_at_ms is not None and row.note]
    counts = {"experience_feedback": len(outcomes), "experience_training_labels": sum(bool(row[12]) for row in outcomes),
              "decision_windows": len(decisions)}
    return counts, notes
