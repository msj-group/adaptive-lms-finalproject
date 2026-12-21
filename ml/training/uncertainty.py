"""B08. Conditional uncertainty in pooled development performance."""

from collections import defaultdict
from random import Random

from .metrics import score
from .splits import SEED
from .threshold import Evaluation


DRAWS = 2_000
MIN_USABLE = 1_800
_MEASURES = ("average_precision", "ap_lift", "brier", "precision", "recall", "f1")


def _percentile(ordered: list[float], p: float) -> float:
    position = (len(ordered) - 1) * p
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def participant_intervals(evaluation: Evaluation) -> dict:
    """Retain every row and its original fold decision each time a person is drawn.

    The same sorted subjects and seed yield matched draws across candidates.
    These intervals describe the existing held-out predictions, without refitting.
    """
    groups = defaultdict(list)
    assignment = {}
    for row in evaluation.predictions:
        if assignment.setdefault(row.subject_code, row.fold) != row.fold:
            raise ValueError("Participant crosses outer validation folds.")
        groups[row.subject_code].append(row)
    subjects = sorted(groups)
    if len(subjects) < 2:
        return dict(draws=0, available=False, reason="too_few_participants", intervals={})

    rng = Random(SEED)
    samples = {name: [] for name in _MEASURES}
    for _ in range(DRAWS):
        draw = rng.choices(subjects, k=len(subjects))
        rows = [row for subject in draw for row in groups[subject]]
        estimates = score(rows, thresholds=evaluation.thresholds, calibration=False)
        if not estimates["supported"]:
            continue
        for name in _MEASURES:
            if estimates[name] is not None:
                samples[name].append(estimates[name])

    intervals = {}
    for name, values in samples.items():
        usable = len(values)
        values.sort()
        intervals[name] = dict(
            usable=usable,
            lower=_percentile(values, 0.025) if usable >= MIN_USABLE else None,
            upper=_percentile(values, 0.975) if usable >= MIN_USABLE else None,
            reason=None if usable >= MIN_USABLE else "too_few_supported_resamples",
        )
    return dict(draws=DRAWS, seed=SEED, participants=len(subjects), intervals=intervals,
                available=all(entry["lower"] is not None for entry in intervals.values()))
