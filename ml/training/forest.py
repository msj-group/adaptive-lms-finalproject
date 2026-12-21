"""B05. Fixed shallow Random Forest on the shared fold-local input matrix."""

from .classifier import ProbabilityClassifier
from .splits import SEED


class RandomForest(ProbabilityClassifier):
    parameters = dict(
        n_estimators=300, max_depth=5, min_samples_leaf=3, max_features="sqrt",
        bootstrap=True, oob_score=False, class_weight=None, n_jobs=1, random_state=SEED,
    )

    def _new_model(self):
        from sklearn.ensemble import RandomForestClassifier

        return RandomForestClassifier(**self.parameters)
