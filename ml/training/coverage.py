"""Private aggregate feasibility review for one Study archive.

No fitting or sufficiency thresholds here. B01 and C02 define the decision.
Only the current archive contributes counts. Optional comparisons check for
repeated archives and overlapping feedback keys without pooling observations.
"""

from collections import Counter
from collections.abc import Iterable

from .contract import ACTIVITY_TARGET, CONTEXT_TARGET, TRAINING_PARTITION
from .examples import Cohort, Pair
from .feedback import _TRAINING_RESPONSE_MS
from .manifest import ExportError


_REASONS = ("unanswered", "late", "insufficient_coverage", "other_export_exclusion")


def _exclusion(pair: Pair) -> str:
    """Assign a single descriptive reason in priority order. Never change eligibility."""
    delay = pair.feedback.response_delay_ms
    if delay is None:
        return "unanswered"
    if delay > _TRAINING_RESPONSE_MS:
        return "late"
    if not pair.snapshot.coverage_sufficient:
        return "insufficient_coverage"
    return "other_export_exclusion"


def _target_counts(cohort: Cohort, target: str) -> dict:
    rows = [pair for pair in cohort.development if pair.feedback.target_version == target]
    excluded = Counter(_exclusion(pair) for pair in rows if not pair.feedback.training_label_eligible)
    # Reuse the exact example selection used for fitting. One person may
    # contribute observations to both classes, so their counts need not add up.
    examples = cohort.examples(target_version=target)
    by_class = Counter(item.label for item in examples)
    people = {label: {item.subject_code for item in examples if item.label == label}
              for label in (0, 1)}
    if len(examples) + sum(excluded.values()) != len(rows):
        raise ExportError("Incomplete development accounting.")
    return {
        "development_rows": len(rows),
        "development_participants": len({pair.feedback.subject_code for pair in rows}),
        "eligible_rows": len(examples),
        "excluded_rows": sum(excluded.values()),
        "excluded_by_reason": {reason: excluded[reason] for reason in _REASONS},
        "eligible_rows_by_class": {str(label): by_class[label] for label in (0, 1)},
        "eligible_participants": len(people[0] | people[1]),
        "eligible_participants_by_class": {str(label): len(people[label]) for label in (0, 1)},
        "participants_with_both_classes": len(people[0] & people[1]),
    }


def _references(cohort: Cohort) -> set[str]:
    refs = set(cohort.monitoring_refs)
    for pair in cohort.development:
        row = pair.feedback
        if (row.analysis_partition != TRAINING_PARTITION
                or row.target_version not in (ACTIVITY_TARGET, CONTEXT_TARGET)):
            raise ExportError("Unexpected development scope.")
        if row.feedback_ref in refs:
            raise ExportError("Repeated feedback reference within one export.")
        refs.add(row.feedback_ref)
    return refs


def coverage_report(cohort: Cohort, *, compare_with: Iterable[Cohort] = ()) -> dict:
    """Report aggregate counts only. Compare each supplied archive with this one.

    Monitoring rows are counted once outside the target breakdown. No monitoring
    outcome, identifier, digest, free text or individual prediction is reported.
    A02 rejects participants crossing partitions within the source archive.
    """
    refs = _references(cohort)
    repeated = comparisons = 0
    overlap = set()
    for other in compare_with:
        comparisons += 1
        repeated += other.archive_sha256 == cohort.archive_sha256
        overlap.update(refs.intersection(_references(other)))

    return {
        "total_rows": len(refs),
        "monitoring_rows_excluded": len(cohort.monitoring_refs),
        "mixed_partitions": bool(cohort.development and cohort.monitoring_refs),
        "targets": {target: _target_counts(cohort, target)
                    for target in (ACTIVITY_TARGET, CONTEXT_TARGET)},
        "archives_compared": comparisons,
        # A single archive provides no evidence about cross-export overlap.
        "duplicate_archive": bool(repeated) if comparisons else None,
        "overlapping_feedback_rows": len(overlap) if comparisons else None,
    }
