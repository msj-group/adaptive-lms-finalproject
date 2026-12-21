"""Read only the pre-completion snapshots of a verified activity-feedback.v1 export.

The schema mirrors research_features.build_features and research_activity_exports.
Quality and row metadata are checked separately and never enter Predictors.
"""

import csv
from dataclasses import dataclass
from io import TextIOWrapper
import json
from math import isfinite
import re
from types import MappingProxyType
from uuid import UUID

from .contract import FEATURE_FILE, FEATURE_VERSION, Predictors
from .manifest import ExportError, VerifiedExport


_WINDOW_MS = 120_000
_MIN_VISIBLE_MS = 15_000
_MAX_ROWS = 5_000
_HEADER = ["feedback_ref", "release_ref", "cutoff_ms", "feature_payload_json"]
_PAYLOAD = {
    "feature_version", "cutoff_ms", "window_start_ms", "window_end_ms", "quantile_convention",
    "time_unit", "values", "support", "missing", "denominators", "quality",
}
_QUALITY_COUNTS = {
    "observed_ms", "minimum_observed_ms", "clock_unknown_events", "clock_uncertain_events",
    "excluded_unavailable_at_cutoff", "invalid_latency_count", "recovery_pending_count",
    "completed_latency_count", "action_terminal_count", "pending_action_count",
    "pending_request_action_count", "timeout_action_count", "network_unknown_action_count",
    "reported_gap_count",
}
_CONTEXTS = {
    "dashboard", "course_list", "course", "settings", "activity_list", "records", "lesson",
    "reader", "search", "assignment", "quiz", "listening", "speaking", "attendance", "grades",
    "announcement", "calendar", "discussion", "messaging", "notifications", "help", "unknown",
}
_CHANNELS = {
    "actions": ("action_count", "rapid_repeat_fraction", "rejection_fraction",
                "technical_failure_fraction", "unknown_action_fraction",
                "completed_latency_p50", "completed_latency_p90"),
    "requests": ("visible_wait_fraction", "pending_wait_max"),
    "visibility": ("confirmed_progress_count", "since_progress_visible_seconds",
                   "return_loop_count", "recovery_fraction"),
    "revisions": ("revision_count",),
    "help": ("ordinary_help_count",),
    "media": ("media_buffer_fraction", "media_replay_count", "media_error_count"),
}
SUPPORT_NAMES = tuple(_CHANNELS)
CHANNEL_VALUES = tuple(name for names in _CHANNELS.values() for name in names)
VALUE_NAMES = ("observed_fraction", "activity_context", "since_progress_censored", *CHANNEL_VALUES)
DENOMINATOR_NAMES = (
    "action_count", "rapid_repeat_fraction", "rejection_fraction", "technical_failure_fraction",
    "unknown_action_fraction", "visible_wait_fraction", "pending_wait_max", "completed_latency_p50",
    "completed_latency_p90", "recovery_fraction", "media_buffer_fraction",
)
# Pending waits and action counts may legitimately be zero with a zero denominator.
_NEED_SAMPLE = set(DENOMINATOR_NAMES) - {"action_count", "pending_wait_max"}
_SPECIAL_REASONS = {
    "pending_wait_max": "request_start_unknown",
    "since_progress_visible_seconds": "context_unknown",
}


@dataclass(frozen=True, slots=True, repr=False)
class Snapshot:
    feedback_ref: str
    release_ref: str
    cutoff_ms: int
    coverage_sufficient: bool
    predictors: Predictors


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ExportError("Duplicate JSON field.")
        result[key] = value
    return result


def _count(value: object) -> bool:
    return type(value) is int and 0 <= value <= 2**53 - 1


def _quality(quality: dict) -> bool:
    if (quality.keys() != _QUALITY_COUNTS | {"request_scope", "coverage_sufficient"}
            or not all(_count(quality[key]) for key in _QUALITY_COUNTS)
            or quality["request_scope"] != "declared_workflow_writers_only"):
        raise ExportError("Invalid measurement quality fields.")
    observed = quality["observed_ms"]
    enough = observed >= _MIN_VISIBLE_MS
    if (observed > _WINDOW_MS or quality["minimum_observed_ms"] != _MIN_VISIBLE_MS
            or quality["coverage_sufficient"] is not enough
            or quality["excluded_unavailable_at_cutoff"] != 0):
        raise ExportError("Invalid activity coverage or cutoff evidence.")
    return enough


def _validate_values(values, missing, support, denominators, enough: bool) -> None:
    if (values.keys() != set(VALUE_NAMES) or support.keys() != set(SUPPORT_NAMES)
            or denominators.keys() != set(DENOMINATOR_NAMES)
            or missing.keys() != {name for name, value in values.items() if value is None}):
        raise ExportError("Unexpected predictor schema or missingness.")
    if (any(v is not None and type(v) is not bool for v in support.values())
            or not all(_count(v) for v in denominators.values())
            or not all(isinstance(reason, str) for reason in missing.values())):
        raise ExportError("Invalid support, denominator or missing reason.")
    if (type(values["since_progress_censored"]) is not bool
            or not isinstance(values["activity_context"], str)
            or values["activity_context"] not in _CONTEXTS):
        raise ExportError("Invalid activity context or censoring flag.")

    for channel, names in _CHANNELS.items():
        for name in names:
            reason = missing.get(name)
            # The builder checks these two explicit reasons before channel support.
            if reason is not None and reason == _SPECIAL_REASONS.get(name):
                continue
            expected = None
            if support[channel] is not True:
                expected = "unsupported" if support[channel] is False else "support_unknown"
            elif not enough:
                expected = "coverage_low"
            elif name in _NEED_SAMPLE and denominators[name] == 0:
                expected = "no_denominator"
            if reason != expected:
                raise ExportError("Measurement availability contradicts its metadata.")
            if reason is not None:
                continue
            value = values[name]
            if name.endswith("_count"):
                if not _count(value):
                    raise ExportError("Invalid event count.")
            else:
                upper = 1 if name.endswith("_fraction") else _WINDOW_MS / 1000
                if type(value) not in (float, int) or not 0 <= value <= upper or not isfinite(value):
                    raise ExportError("Invalid fraction or duration.")


def _validate_denominators(values: dict, denominators: dict, quality: dict) -> None:
    terminals = quality["action_terminal_count"]
    actions = terminals + quality["pending_action_count"]
    completed = quality["completed_latency_count"]
    expected = {
        "action_count": actions, "rapid_repeat_fraction": actions, "unknown_action_fraction": actions,
        "rejection_fraction": terminals, "technical_failure_fraction": terminals,
        "completed_latency_p50": completed, "completed_latency_p90": completed,
        "pending_wait_max": quality["pending_request_action_count"],
        "visible_wait_fraction": quality["observed_ms"],
    }
    if (any(denominators[key] != count for key, count in expected.items())
            or completed + quality["invalid_latency_count"] != terminals
            or values["action_count"] not in (None, actions)
            or denominators["media_buffer_fraction"] > quality["observed_ms"]):
        raise ExportError("Inconsistent measurement denominators.")


def _parse_payload(raw: str, cutoff: int) -> tuple[Predictors, bool]:
    payload = json.loads(raw, object_pairs_hook=_unique_object)
    if (not isinstance(payload, dict) or payload.keys() != _PAYLOAD
            or payload["feature_version"] != FEATURE_VERSION or payload["time_unit"] != "seconds"
            or payload["quantile_convention"] != "linear_n_minus_one"):
        raise ExportError("Unsupported feature payload.")
    for name, expected in (("cutoff_ms", cutoff), ("window_end_ms", cutoff),
                           ("window_start_ms", cutoff - _WINDOW_MS)):
        if type(payload[name]) is not int or payload[name] != expected:
            raise ExportError("Inconsistent feature window.")
    for name in ("values", "missing", "support", "denominators", "quality"):
        if not isinstance(payload[name], dict):
            raise ExportError("Expected a feature object.")
    quality = payload["quality"]
    enough = _quality(quality)
    values, missing = payload["values"], payload["missing"]
    support, denominators = payload["support"], payload["denominators"]
    _validate_values(values, missing, support, denominators, enough)
    _validate_denominators(values, denominators, quality)
    observed = values["observed_fraction"]
    if type(observed) not in (float, int) or observed != quality["observed_ms"] / _WINDOW_MS:
        raise ExportError("Inconsistent visibility measurements.")
    predictors = Predictors(*(MappingProxyType(obj) for obj in (values, missing, support, denominators)))
    return predictors, enough


def read_snapshots(export: VerifiedExport) -> tuple[Snapshot, ...]:
    """Consume the A01 feature stream once. A malformed row invalidates the batch."""
    rows = []
    seen = set()
    line = 1
    try:
        with TextIOWrapper(export.features, encoding="utf-8", newline="") as text:
            reader = csv.reader(text, strict=True)
            if next(reader, None) != _HEADER:
                raise ExportError("Unexpected header.")
            for line, row in enumerate(reader, start=2):
                if len(rows) >= _MAX_ROWS or len(row) != len(_HEADER):
                    raise ExportError("Invalid row count or column count.")
                ref, release, stamp, raw = row
                if str(UUID(ref)) != ref or ref in seen:
                    raise ExportError("Invalid or duplicate feedback reference.")
                if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", release):
                    raise ExportError("Invalid release reference.")
                if not re.fullmatch(r"[1-9][0-9]{0,18}", stamp):
                    raise ExportError("Invalid cutoff.")
                cutoff = int(stamp)
                if not _WINDOW_MS <= cutoff <= export.cutoff_ms:
                    raise ExportError("Cutoff outside the export.")
                predictors, enough = _parse_payload(raw, cutoff)
                rows.append(Snapshot(ref, release, cutoff, enough, predictors))
                seen.add(ref)
    except ExportError as exc:
        raise ExportError(f"{FEATURE_FILE} record {line}: {exc}") from None
    except (csv.Error, OSError, ValueError, RecursionError):
        raise ExportError(f"Cannot decode {FEATURE_FILE} record {line}.") from None
    return tuple(rows)
