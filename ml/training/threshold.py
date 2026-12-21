"""B07. Nested threshold selection for one prespecified candidate."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import fmean

from .contract import Classifier, Example, Fold, Prediction
from .fold_runner import run_fold
from .metrics import decisions, score_folds
from .splits import INNER, InsufficientSupport, NestedFold, grouped_folds, nested_folds


@dataclass(frozen=True, repr=False)
class Evaluation:
    """Private results. Only aggregate metrics and thresholds belong in the report."""

    predictions: tuple[Prediction, ...]
    thresholds: dict[int, float]
    metrics: dict


def choose_threshold(
    training: Sequence[Example], *, classifier: Callable[[], Classifier],
    folds: tuple[Fold, ...] | None = None,
) -> float:
    """Tune on the training subset only. Indices in folds are relative to training."""
    planned = grouped_folds(training, n_splits=INNER)
    if folds is not None and folds != planned:
        raise ValueError("Unexpected inner fold assignment.")
    # Each model fits only once per inner fold, independently of the threshold grid.
    held = tuple(run_fold(training, fold, number=k, classifier=classifier)
                 for k, fold in enumerate(planned))
    candidates = []
    for step in range(101):
        threshold = step / 100
        scores = [decisions(group, {k: threshold}) for k, group in enumerate(held)]
        if any(s["precision"] is None for s in scores):
            continue
        candidates.append((fmean(s["f1"] for s in scores),
                           fmean(s["precision"] for s in scores), threshold))
    if not candidates:
        raise InsufficientSupport("No supported inner threshold.")
    return max(candidates)[2]


def evaluate(
    rows: Sequence[Example], *, plan: tuple[NestedFold, ...], classifier: Callable[[], Classifier],
) -> Evaluation:
    """Lock each threshold before scoring that fold. Never consult outer performance to tune."""
    if plan != nested_folds(rows):
        raise ValueError("Unexpected nested fold assignment.")
    thresholds = {}
    predictions = []
    for k, split in enumerate(plan):
        training = [rows[i] for i in split.outer.train]
        thresholds[k] = choose_threshold(training, classifier=classifier, folds=split.inner)
        predictions.extend(run_fold(rows, split.outer, number=k, classifier=classifier))

    metrics = score_folds(predictions, thresholds=thresholds)
    if not metrics["supported"]:
        raise InsufficientSupport("At least one held-out fold lacks support.")
    folds = tuple(metrics["folds"].values())
    metrics["mean_outer"] = {
        key: fmean(f[key] for f in folds) if all(f[key] is not None for f in folds) else None
        for key in ("average_precision", "ap_lift", "precision", "recall", "f1", "brier")
    }
    return Evaluation(tuple(predictions), thresholds, metrics)
