"""Join one verified export privately before selecting a single development target.

Within the A01 context call read_cohort(export) once. Use cohort.examples(target_version=...)
for a single experiment. The cohort also retains exclusions for the feasibility report.
"""

from dataclasses import dataclass
from itertools import chain

from .contract import ACTIVITY_TARGET, CONTEXT_TARGET, TRAINING_PARTITION, Example
from .feedback import Feedback, read_feedback
from .manifest import ExportError, VerifiedExport
from .snapshots import Snapshot, read_snapshots


@dataclass(frozen=True, slots=True, repr=False)
class Pair:
    feedback: Feedback
    snapshot: Snapshot


@dataclass(frozen=True, slots=True, repr=False)
class Cohort:
    """Private development pairs. Only opaque exclusion keys survive for monitoring."""

    archive_sha256: str
    development: tuple[Pair, ...]
    monitoring_refs: frozenset[str]

    def examples(self, *, target_version: str) -> tuple[Example, ...]:
        """Keep the export's label, including zero. Never infer a missing outcome."""
        if target_version not in (ACTIVITY_TARGET, CONTEXT_TARGET):
            raise ExportError("Choose exactly one supported training target.")
        result = []
        for pair in self.development:
            row = pair.feedback
            if row.analysis_partition != TRAINING_PARTITION:
                raise ExportError("Non-development response in training scope.")
            if row.target_version != target_version or not row.training_label_eligible:
                continue
            label = row.moderate_or_higher_label
            if label is None or not pair.snapshot.coverage_sufficient:
                raise ExportError("Invalid eligible example.")
            result.append(Example(row.feedback_ref, row.subject_code, target_version,
                                  pair.snapshot.predictors, label))
        return tuple(result)


def read_cohort(export: VerifiedExport) -> Cohort:
    """Require a bijection across both complete streams, including excluded rows."""
    snapshots = read_snapshots(export)
    by_ref = {snapshot.feedback_ref: snapshot for snapshot in snapshots}
    if len(by_ref) != len(snapshots):
        raise ExportError("Duplicate feature reference.")
    responses = read_feedback(
        export, snapshot_cutoffs={ref: item.cutoff_ms for ref, item in by_ref.items()}
    )
    # A02 checks every key and cutoff before it discards the monitoring rows.
    # Equal cardinality plus unique matching keys excludes orphan snapshots.
    if len(responses.activity) + len(responses.context) + len(responses.monitoring_refs) != len(by_ref):
        raise ExportError("Feature and feedback references do not match.")

    pairs = []
    releases = {}
    for row in chain(responses.activity, responses.context):
        snapshot = by_ref[row.feedback_ref]
        if releases.setdefault(row.session_ref, snapshot.release_ref) != snapshot.release_ref:
            raise ExportError("A session has inconsistent release references.")
        if row.training_label_eligible and not snapshot.coverage_sufficient:
            raise ExportError("Eligible response lacks required observation coverage.")
        pairs.append(Pair(row, snapshot))
    return Cohort(export.archive_sha256, tuple(pairs), responses.monitoring_refs)
