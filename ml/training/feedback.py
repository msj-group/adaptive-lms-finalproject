"""Read activity_feedback.csv from an already verified activity-feedback.v1 export.

Keep the exporter's eligibility decision and binary label. No answer, timing
or identifier in this module is a predictor. No LMS or database imports.
"""

import csv
from collections.abc import Mapping
from dataclasses import dataclass, fields
from io import TextIOWrapper
import re
from uuid import UUID

from .contract import ACTIVITY_TARGET, CONTEXT_TARGET, FEEDBACK_FILE, TRAINING_PARTITION, Label
from .manifest import ExportError, VerifiedExport


# app/services/research_activity_feedback.py and research_activity_exports.py
_TRAINING_RESPONSE_MS = 15 * 60 * 1000
_MAX_RESPONSES = 5000
_CONTEXT_KINDS = {"reading", "navigation", "messaging"}
_COMPLETIONS = {
    "assignment": {"submitted"},
    "speaking": {"submitted"},
    "quiz": {"submitted", "expired"},
    "listening": {"submitted", "expired"},
    "reading": {"observed"},
    "navigation": {"observed"},
    "messaging": {"sent"},
}
_ELIGIBILITY = {"True": True, "False": False}
_LABELS: dict[str, Label | None] = {"": None, "0": 0, "1": 1}


@dataclass(frozen=True, slots=True, repr=False)
class Feedback:
    """Private outcome metadata in the exact column order of the activity export."""

    feedback_ref: str
    session_ref: str
    subject_code: str
    analysis_partition: str
    context_ref: str
    kind: str
    completion: str
    target_version: str
    completed_at_ms: int
    answered_at_ms: int | None
    response_delay_ms: int | None
    rating: int | None
    training_label_eligible: bool
    moderate_or_higher_label: Label | None


_HEADER = tuple(column.name for column in fields(Feedback))


@dataclass(frozen=True, slots=True, repr=False)
class FeedbackBatch:
    """Development outcomes by target, plus only the join keys for monitoring."""

    activity: tuple[Feedback, ...]
    context: tuple[Feedback, ...]
    monitoring_refs: frozenset[str]


def _milliseconds(text: str) -> int:
    if not re.fullmatch(r"0|[1-9][0-9]{0,18}", text):
        raise ExportError("Invalid millisecond value.")
    return int(text)


def _parse(row: dict[str, str], cutoff_ms: int) -> Feedback:
    for name in ("feedback_ref", "session_ref", "context_ref"):
        try:
            canonical = str(UUID(row[name]))
        except ValueError:
            raise ExportError(f"Invalid {name}.") from None
        if row[name] != canonical:
            raise ExportError(f"Noncanonical {name}.")
    if not re.fullmatch(r"RS-[23456789ABCDEFGHJKMNPQRSTVWXYZ]{10}", row["subject_code"]):
        raise ExportError("Invalid participant code.")
    if row["analysis_partition"] not in {TRAINING_PARTITION, "prospective_monitor"}:
        raise ExportError("Unexpected analysis partition.")
    kind = row["kind"]
    if kind not in _COMPLETIONS or row["completion"] not in _COMPLETIONS[kind]:
        raise ExportError("Inconsistent experience kind or completion.")
    expected_target = CONTEXT_TARGET if kind in _CONTEXT_KINDS else ACTIVITY_TARGET
    if row["target_version"] != expected_target:
        raise ExportError("Target does not match the experience kind.")

    try:
        eligible = _ELIGIBILITY[row["training_label_eligible"]]
        label = _LABELS[row["moderate_or_higher_label"]]
    except KeyError:
        raise ExportError("Invalid eligibility flag or binary label.") from None
    if eligible != (label is not None):
        raise ExportError("Eligibility and label presence disagree.")

    completed = _milliseconds(row["completed_at_ms"])
    if completed > cutoff_ms:
        raise ExportError("Completion exceeds the export cutoff.")
    if row["answered_at_ms"] == "":
        if row["rating"] or row["response_delay_ms"] or eligible:
            raise ExportError("Unanswered experience carries response data.")
        answered = delay = rating = None
    else:
        answered = _milliseconds(row["answered_at_ms"])
        delay = _milliseconds(row["response_delay_ms"])
        if answered > cutoff_ms or delay != answered - completed:
            raise ExportError("Inconsistent response timing.")
        if row["rating"] not in {"1", "2", "3", "4", "5"}:
            raise ExportError("Invalid raw rating.")
        rating = int(row["rating"])
        if eligible and (delay > _TRAINING_RESPONSE_MS or label != int(rating >= 3)):
            raise ExportError("Eligible response contradicts the activity label contract.")
        # Timely responses can still fail the source coverage check. Never upgrade them.

    return Feedback(
        row["feedback_ref"], row["session_ref"], row["subject_code"], row["analysis_partition"],
        row["context_ref"], kind, row["completion"], row["target_version"], completed, answered,
        delay, rating, eligible, label,
    )


def read_feedback(
    export: VerifiedExport, *, snapshot_cutoffs: Mapping[str, int] | None = None
) -> FeedbackBatch:
    """Optionally verify all completion times before discarding monitoring metadata."""
    activity: list[Feedback] = []
    context: list[Feedback] = []
    monitoring_refs: set[str] = set()
    seen: set[str] = set()
    partitions: dict[str, str] = {}
    session_subjects: dict[str, str] = {}
    line = 1
    try:
        with TextIOWrapper(export.feedback, encoding="utf-8", newline="") as text:
            reader = csv.reader(text, strict=True)
            if next(reader, None) != list(_HEADER):
                raise ExportError("Unexpected header.")
            for line, values in enumerate(reader, start=2):
                if len(seen) >= _MAX_RESPONSES or len(values) != len(_HEADER):
                    raise ExportError("Invalid row count or column count.")
                item = _parse(dict(zip(_HEADER, values)), export.cutoff_ms)
                if item.feedback_ref in seen:
                    raise ExportError("Duplicate feedback reference.")
                if (snapshot_cutoffs is not None
                        and snapshot_cutoffs.get(item.feedback_ref) != item.completed_at_ms):
                    raise ExportError("Missing snapshot or mismatched completion time.")
                seen.add(item.feedback_ref)
                if partitions.setdefault(item.subject_code, item.analysis_partition) != item.analysis_partition:
                    raise ExportError("Participant crosses analysis partitions.")
                if session_subjects.setdefault(item.session_ref, item.subject_code) != item.subject_code:
                    raise ExportError("Session crosses participants.")
                if item.analysis_partition != TRAINING_PARTITION:
                    monitoring_refs.add(item.feedback_ref)
                elif item.target_version == ACTIVITY_TARGET:
                    activity.append(item)
                else:
                    context.append(item)
    except ExportError as exc:
        raise ExportError(f"{FEEDBACK_FILE} record {line}: {exc}") from None
    except (csv.Error, UnicodeError, OSError, ValueError):
        raise ExportError(f"Cannot read {FEEDBACK_FILE} as UTF-8 CSV.") from None
    return FeedbackBatch(tuple(activity), tuple(context), frozenset(monitoring_refs))
