"""B06. Descriptive scores for held-out predictions, without fitting or tuning."""

from collections.abc import Mapping, Sequence
from itertools import groupby
from math import fsum, isfinite

from .contract import Prediction
from .splits import InsufficientSupport


def check_predictions(rows: Sequence[Prediction]) -> None:
    for row in rows:
        if (not row.subject_code or type(row.fold) is not int or row.fold < 0
                or type(row.label) is not int or row.label not in (0, 1)
                or type(row.probability) not in (float, int)
                or not isfinite(row.probability) or not 0 <= row.probability <= 1):
            raise ValueError("Invalid held-out prediction.")


def _average_precision(rows: Sequence[Prediction], positives: int) -> float:
    # A tied score advances recall once, regardless of row order.
    ranked = sorted(rows, key=lambda row: -row.probability)
    seen = hits = 0
    terms = []
    for _, tied in groupby(ranked, key=lambda row: row.probability):
        new_hits = 0
        for row in tied:
            seen += 1
            new_hits += row.label
        hits += new_hits
        terms.append(new_hits / positives * (hits / seen))
    return fsum(terms)


def _calibration(rows: Sequence[Prediction]) -> list[dict]:
    bins = [[] for _ in range(5)]
    for row in rows:
        bins[min(int(row.probability * 5), 4)].append(row)
    return [
        dict(lower=i / 5, upper=(i + 1) / 5, count=len(group),
             mean_probability=fsum(r.probability for r in group) / len(group) if group else None,
             positive_fraction=sum(r.label for r in group) / len(group) if group else None)
        for i, group in enumerate(bins)
    ]


def decisions(rows: Sequence[Prediction], thresholds: Mapping[int, float]) -> dict:
    """Use a separate preselected decision threshold for each held-out fold."""
    if any(type(t) not in (int, float) or not 0 <= t <= 1 for t in thresholds.values()):
        raise ValueError("Invalid probability threshold.")
    tp = fp = tn = fn = 0
    for row in rows:
        if row.fold not in thresholds:
            raise ValueError("A held-out threshold is missing.")
        if row.probability >= thresholds[row.fold]:
            tp += row.label
            fp += 1 - row.label
        else:
            fn += row.label
            tn += 1 - row.label
    if tp + fn == 0 or fp + tn == 0:
        raise InsufficientSupport("Threshold metrics require both classes.")
    return dict(tp=tp, fp=fp, tn=tn, fn=fn, precision=tp / (tp + fp) if tp + fp else None,
                recall=tp / (tp + fn), false_positive_rate=fp / (fp + tn),
                f1=2 * tp / (2 * tp + fp + fn))


def score(rows: Sequence[Prediction], *, thresholds: Mapping[int, float] | None = None,
          calibration: bool = True) -> dict:
    """Score a single fold or pooled predictions. A single-class set has no AP estimate."""
    check_predictions(rows)
    size = len(rows)
    positives = sum(row.label for row in rows)
    prevalence = positives / size if size else None
    result = dict(rows=size, participants=len({r.subject_code for r in rows}),
                  positives=positives, prevalence=prevalence)
    if positives == 0 or positives == size:
        return dict(result, supported=False, reason="empty" if not size else "single_class",
                    average_precision=None, ap_lift=None, brier=None)
    ap = _average_precision(rows, positives)
    result.update(supported=True, average_precision=ap, ap_lift=ap - prevalence,
                  brier=fsum((r.probability - r.label) ** 2 for r in rows) / size)
    if calibration:
        result["calibration"] = _calibration(rows)
    if thresholds is not None:
        result.update(decisions(rows, thresholds))
    return result


def score_folds(rows: Sequence[Prediction], *, thresholds: Mapping[int, float]) -> dict:
    """Report every planned fold, even if it has no observations. Never average a subset."""
    groups = {key: [] for key in thresholds}
    assignment = {}
    for row in rows:
        if row.fold not in groups or assignment.setdefault(row.subject_code, row.fold) != row.fold:
            raise ValueError("Unknown fold or participant crossing validation folds.")
        groups[row.fold].append(row)
    folds = {str(k): score(group, thresholds=thresholds) for k, group in groups.items()}
    return dict(supported=bool(folds) and all(f["supported"] for f in folds.values()),
                folds=folds, pooled=score(rows, thresholds=thresholds))
