"""Shared types for offline activity-feedback experiments. No LMS or data access."""

from dataclasses import dataclass
from typing import Literal, Mapping, Protocol, Sequence

EXPORT_FORMAT = "natural-use-v2-export.v1"
PROTOCOL_VERSION = "activity-feedback.v1"
FEATURE_VERSION = "recent-frustration-features.v1"
ACTIVITY_TARGET = "activity_reported_frustration.v1"
CONTEXT_TARGET = "context_reported_frustration.v1"
TRAINING_PARTITION = "development"
FEEDBACK_FILE = "activity_feedback.csv"
FEATURE_FILE = "activity_completion_features.csv"

Label = Literal[0, 1]
Value = float | int | str | bool | None


@dataclass(frozen=True)
class Predictors:
    """The allowed parts of feature_payload_json. Quality is for checks only."""

    values: Mapping[str, Value]
    missing: Mapping[str, str]
    support: Mapping[str, bool | None]
    denominators: Mapping[str, int | float]


@dataclass(frozen=True)
class Example:
    """One eligible development observation. Only predictors enter a transformer."""

    feedback_ref: str
    subject_code: str
    target_version: str
    predictors: Predictors
    label: Label


@dataclass(frozen=True)
class Fold:
    """Indices into one target's examples. Keep every subject on exactly one side."""

    train: tuple[int, ...]
    validation: tuple[int, ...]


Matrix = Sequence[Sequence[float]]


class Transformer(Protocol):
    def fit(self, rows: Sequence[Predictors]) -> None: ...
    def transform(self, rows: Sequence[Predictors]) -> Matrix: ...


class Classifier(Protocol):
    def fit(self, x: Matrix, y: Sequence[Label]) -> None: ...
    def positive_probability(self, x: Matrix) -> Sequence[float]: ...


@dataclass(frozen=True)
class Prediction:
    """Private out-of-fold result. Use subject_code only for grouping."""

    subject_code: str
    fold: int
    label: Label
    probability: float
