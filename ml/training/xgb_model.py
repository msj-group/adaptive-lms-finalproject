"""B04. Fixed-round CPU boosting. No evaluation set or early stopping."""

from .classifier import ProbabilityClassifier
from .splits import SEED


class XGBoost(ProbabilityClassifier):
    parameters = dict(
        objective="binary:logistic", tree_method="hist", device="cpu",
        n_estimators=100, max_depth=3, learning_rate=0.05, min_child_weight=2,
        reg_lambda=2.0, reg_alpha=0.0, subsample=1.0, colsample_bytree=1.0,
        early_stopping_rounds=None, n_jobs=1, random_state=SEED,
    )

    def _new_model(self):
        from xgboost import XGBClassifier

        return XGBClassifier(**self.parameters)
