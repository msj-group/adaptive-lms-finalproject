"""B02. Split one development target by participant before fitting anything."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

from .contract import ACTIVITY_TARGET, CONTEXT_TARGET, Example, Fold


SEED = 20261221
OUTER = 5
INNER = 3


class InsufficientSupport(ValueError):
    """Stop the comparison. Do not replace a failed split with a row split."""


@dataclass(frozen=True, slots=True)
class NestedFold:
    outer: Fold
    # Indices refer to the ordered subset selected by outer.train.
    inner: tuple[Fold, ...]


def check_examples(rows: Sequence[Example]) -> None:
    if not rows:
        raise InsufficientSupport("No eligible observations for this target.")
    target = rows[0].target_version
    if target not in (ACTIVITY_TARGET, CONTEXT_TARGET):
        raise ValueError("Unsupported target.")
    seen = set()
    for row in rows:
        if (row.target_version != target or not row.subject_code or not row.feedback_ref
                or row.feedback_ref in seen or type(row.label) is not int or row.label not in (0, 1)):
            raise ValueError("Mixed targets, repeated keys or invalid examples.")
        seen.add(row.feedback_ref)


def check_fold(rows: Sequence[Example], fold: Fold) -> None:
    """Also guard externally supplied indices at the point of use."""
    check_examples(rows)
    indices = fold.train + fold.validation
    if (any(type(i) is not int for i in indices) or len(indices) != len(rows)
            or set(indices) != set(range(len(rows)))):
        raise ValueError("Fold must partition the input exactly once.")
    groups = []
    for side in (fold.train, fold.validation):
        people = {rows[i].subject_code for i in side}
        if len(people) < 2 or {rows[i].label for i in side} != {0, 1}:
            raise InsufficientSupport("Each side needs both classes and at least two participants.")
        groups.append(people)
    if groups[0] & groups[1]:
        raise ValueError("Participant overlap across a fold.")


def grouped_folds(rows: Sequence[Example], *, n_splits: int = OUTER) -> tuple[Fold, ...]:
    check_examples(rows)
    if type(n_splits) is not int or n_splits < 2:
        raise ValueError("Invalid number of folds.")
    members = defaultdict(list)
    for index, row in enumerate(rows):
        members[row.subject_code].append(index)
    classes = {key: {rows[i].label for i in indices} for key, indices in members.items()}
    if len(members) < 2 * n_splits or any(
        sum(label in labels for labels in classes.values()) < n_splits for label in (0, 1)
    ):
        raise InsufficientSupport("Too few participants overall or per class for grouped folds.")

    def priority(key):
        labels = classes[key]
        bucket = 0 if len(labels) == 2 else (1 if 1 in labels else 2)
        tie = sha256(f"{SEED}/{key}".encode()).digest()
        return bucket, -len(members[key]), tie

    held = [[] for _ in range(n_splits)]
    covered = [set() for _ in held]
    people = [0] * n_splits
    for key in sorted(members, key=priority):
        labels = classes[key]
        slot = min(range(n_splits), key=lambda k: (
            -len(labels - covered[k]), people[k], len(held[k]), k
        ))
        held[slot].extend(members[key])
        covered[slot].update(labels)
        people[slot] += 1

    all_indices = set(range(len(rows)))
    folds = []
    for indices in held:
        fold = Fold(tuple(sorted(all_indices.difference(indices))), tuple(sorted(indices)))
        check_fold(rows, fold)
        folds.append(fold)
    if sorted(i for fold in folds for i in fold.validation) != list(range(len(rows))):
        raise ValueError("Incomplete held-out coverage.")
    return tuple(folds)


def nested_folds(rows: Sequence[Example]) -> tuple[NestedFold, ...]:
    """Materialize and validate the complete comparison design before a first fit."""
    return tuple(
        NestedFold(outer, grouped_folds([rows[i] for i in outer.train], n_splits=INNER))
        for outer in grouped_folds(rows)
    )
