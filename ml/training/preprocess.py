"""Fold-local transformation of A03 predictors, with no model or dataset access.

Use a fresh FoldTransformer in every inner and outer split. Fit on training
predictors only. Both sides then use the same transform and feature_names.
Denominator columns are opt-in so the protocol can avoid duplicate counts.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from statistics import fmean, median, pstdev

from .contract import Matrix, Predictors, Transformer
from .snapshots import CHANNEL_VALUES, DENOMINATOR_NAMES, SUPPORT_NAMES, VALUE_NAMES, _CONTEXTS


_NUMERIC = ("observed_fraction", *CHANNEL_VALUES)
_CONTEXT = "activity_context"
_CENSORED = "since_progress_censored"


@dataclass(frozen=True, slots=True)
class _Scale:
    fill: float
    center: float
    spread: float

    @classmethod
    def learn(cls, column: Sequence[float | None]) -> "_Scale":
        observed = [value for value in column if value is not None]
        if not observed:
            return cls(0.0, 0.0, 0.0)
        fill = float(median(observed))
        filled = [fill if value is None else value for value in column]
        return cls(fill, fmean(filled), pstdev(filled))

    def apply(self, value: float | None) -> float:
        # Neither held-out variation nor a first observation at validation
        # time can establish a scale for an all-missing or constant column.
        if self.spread == 0:
            return 0.0
        return ((self.fill if value is None else value) - self.center) / self.spread


def _number(value: object) -> float:
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Expected a finite predictor measurement.")
    return float(value)


def _context(row: Predictors) -> str:
    value = row.values[_CONTEXT]
    if not isinstance(value, str) or value not in _CONTEXTS:
        raise ValueError("Expected an approved activity context.")
    return value


def _check_row(row: Predictors) -> None:
    if (not isinstance(row, Predictors) or row.values.keys() != set(VALUE_NAMES)
            or row.support.keys() != set(SUPPORT_NAMES)
            or row.denominators.keys() != set(DENOMINATOR_NAMES)
            or row.missing.keys() != {key for key, value in row.values.items() if value is None}):
        raise ValueError("Expected a complete validated predictor record.")
    if (type(row.values[_CENSORED]) is not bool
            or any(value is not None and type(value) is not bool for value in row.support.values())):
        raise ValueError("Invalid categorical or support field.")


class FoldTransformer(Transformer):
    """Median imputation followed by population standardization and binary flags.

    Preserve unavailable measurements via missing flags. Each channel has
    separate supported and unknown flags, so unsupported differs from both.
    The reserved unseen column differs from an observed 'unknown' category.
    """

    def __init__(self, *, denominator_names: Sequence[str] = ()):
        names = tuple(denominator_names)
        if len(set(names)) != len(names) or not set(names) <= set(DENOMINATOR_NAMES):
            raise ValueError("Choose unique approved denominators.")
        self._denominators = names
        self._scales: tuple[_Scale, ...] = ()
        self._contexts: tuple[str, ...] = ()

    def _measurements(self, row: Predictors) -> tuple[float | None, ...]:
        _check_row(row)
        values = [None if row.values[key] is None else _number(row.values[key]) for key in _NUMERIC]
        for key in self._denominators:
            # A zero sample size is informative. A count from an unsupported
            # channel or unknown context cannot stand in for a measured zero.
            available = row.missing.get(key) in (None, "no_denominator")
            values.append(_number(row.denominators[key]) if available else None)
        return tuple(values)

    def fit(self, rows: Sequence[Predictors]) -> None:
        self._scales = ()
        self._contexts = ()
        if not rows:
            raise ValueError("A training fold cannot be empty.")
        measurements = [self._measurements(row) for row in rows]
        contexts = tuple(sorted({_context(row) for row in rows}))
        self._scales = tuple(_Scale.learn(column) for column in zip(*measurements, strict=True))
        self._contexts = contexts

    @property
    def feature_names(self) -> tuple[str, ...]:
        if not self._scales:
            raise RuntimeError("Fit the transformer on the training fold first.")
        numeric = (*_NUMERIC, *(f"denominator.{key}" for key in self._denominators))
        return (
            *numeric,
            *(f"missing.{key}" for key in numeric),
            _CENSORED,
            *(f"supported.{key}" for key in SUPPORT_NAMES),
            *(f"unknown_support.{key}" for key in SUPPORT_NAMES),
            *(f"context.{key}" for key in self._contexts),
            "unseen_context",
        )

    def transform(self, rows: Sequence[Predictors]) -> Matrix:
        if not self._scales:
            raise RuntimeError("Fit the transformer on the training fold first.")
        result = []
        for row in rows:
            measurements = self._measurements(row)
            context = _context(row)
            result.append((
                *(scale.apply(x) for scale, x in zip(self._scales, measurements, strict=True)),
                *(float(x is None) for x in measurements),
                float(row.values[_CENSORED] is True),
                *(float(row.support[key] is True) for key in SUPPORT_NAMES),
                *(float(row.support[key] is None) for key in SUPPORT_NAMES),
                *(float(context == key) for key in self._contexts),
                float(context not in self._contexts),
            ))
        return tuple(result)
