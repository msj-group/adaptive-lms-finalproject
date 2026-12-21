"""B03. Main-effect contributions describe fitted log odds, never causes."""

from collections.abc import Sequence
from dataclasses import dataclass

from .classifier import ProbabilityClassifier
from .contract import Matrix
from .splits import SEED


@dataclass(frozen=True, repr=False)
class Contributions:
    """Private scores. Sum one row and add the intercept to recover its model logit."""

    intercept: float
    names: tuple[str, ...]
    rows: Matrix


class EBM(ProbabilityClassifier):
    parameters = dict(
        interactions=0, outer_bags=1, inner_bags=0, validation_size=0,
        early_stopping_rounds=0, max_rounds=100, learning_rate=0.03, max_bins=32,
        min_samples_leaf=3, n_jobs=1, random_state=SEED,
    )

    def _new_model(self):
        from interpret.glassbox import ExplainableBoostingClassifier

        return ExplainableBoostingClassifier(**self.parameters)

    def contributions(self, x: Matrix, *, feature_names: Sequence[str]) -> Contributions:
        """Use the fitted transformer's column names in the estimator's term order."""
        import numpy as np

        model, data = self._inputs(x)
        terms = model.term_features_
        if (len(feature_names) != data.shape[1] or len(set(feature_names)) != len(feature_names)
                or any(len(term) != 1 for term in terms)):
            raise ValueError("Expected one name per input and additive terms only.")
        names = tuple(feature_names[term[0]] for term in terms)
        values = np.asarray(model.eval_terms(data))
        intercept = float(np.asarray(model.intercept_).item())
        if (values.shape != (len(data), len(names)) or not np.isfinite(values).all()
                or not np.isfinite(intercept)):
            raise ValueError("Invalid explanation scores.")
        return Contributions(intercept, names, tuple(tuple(map(float, row)) for row in values))
