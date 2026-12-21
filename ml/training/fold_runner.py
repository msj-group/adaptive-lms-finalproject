"""A07. Run an already assigned split without reusing fitted state."""

from collections.abc import Callable, Sequence

from .contract import Classifier, Example, Fold, Prediction, Transformer
from .metrics import check_predictions
from .preprocess import FoldTransformer
from .splits import check_fold


def run_fold(
    rows: Sequence[Example], fold: Fold, *, number: int,
    classifier: Callable[[], Classifier],
    transformer: Callable[[], Transformer] = FoldTransformer,
) -> tuple[Prediction, ...]:
    """Return private validation predictions in the exact order of fold.validation."""
    if type(number) is not int or number < 0:
        raise ValueError("Expected a nonnegative fold number.")
    check_fold(rows, fold)
    training = [rows[i].predictors for i in fold.train]
    held_out = [rows[i].predictors for i in fold.validation]
    transform = transformer()
    transform.fit(training)
    model = classifier()
    model.fit(transform.transform(training), [rows[i].label for i in fold.train])
    probabilities = model.positive_probability(transform.transform(held_out))
    predictions = tuple(
        Prediction(rows[i].subject_code, number, rows[i].label, p)
        for i, p in zip(fold.validation, probabilities, strict=True)
    )
    check_predictions(predictions)
    return predictions
