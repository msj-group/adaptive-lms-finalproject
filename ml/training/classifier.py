"""Shared probability contract for the three offline binary classifiers."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any

from .contract import Label, Matrix


def _matrix(x: Matrix, width: int | None = None):
    import numpy as np

    data = np.asarray(x)
    if (data.ndim != 2 or min(data.shape) == 0 or data.dtype.kind not in "fiu"
            or (width is not None and data.shape[1] != width) or not np.isfinite(data).all()):
        raise ValueError("Expected a nonempty finite numeric matrix of the fitted width.")
    return data.astype(np.float64, copy=False)


class ProbabilityClassifier(ABC):
    """Create a fresh estimator on every fit. No validation rows or labels are accepted."""

    parameters: dict[str, Any]

    def __init__(self):
        self._model = None
        self._width = None

    @abstractmethod
    def _new_model(self) -> Any:
        """Import the estimator lazily so plan and coverage need no ML runtime."""

    def fit(self, x: Matrix, y: Sequence[Label]) -> None:
        import numpy as np

        self._model = self._width = None
        data = _matrix(x)
        labels = np.asarray(y)
        if (labels.shape != (len(data),) or labels.dtype.kind not in "iu"
                or set(labels.tolist()) != {0, 1}):
            raise ValueError("Training requires aligned labels and both binary classes.")
        model = self._new_model()
        model.fit(data, labels)
        if tuple(model.classes_) != (0, 1):
            raise ValueError("Unexpected fitted class order.")
        self._model, self._width = model, data.shape[1]

    def _inputs(self, x: Matrix):
        if self._model is None:
            raise RuntimeError("Fit the classifier on training participants first.")
        return self._model, _matrix(x, self._width)

    def positive_probability(self, x: Matrix) -> tuple[float, ...]:
        import numpy as np

        model, data = self._inputs(x)
        scores = np.asarray(model.predict_proba(data))
        if (scores.shape != (len(data), 2) or not np.isfinite(scores).all()
                or (scores < 0).any() or (scores > 1).any()
                or not np.allclose(scores.sum(axis=1), 1)):
            raise ValueError("Invalid binary probabilities.")
        return tuple(float(value) for value in scores[:, 1])
