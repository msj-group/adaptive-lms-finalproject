# Activity completion comparison v1

This protocol implements the [shared training plan](https://github.com/msj-group/adaptive-lms-finalproject/tree/codex/ml-training-plan/ml/training)
and takes precedence over the older model list in the A02 checkout. Freeze it
before inspecting examples. The estimand is performance per eligible completion
from held-out development participants. Frequent users contribute more rows.

## Population and timing

Use one unexpired, independently verified Researcher Study archive with
`activity-feedback.v1`. A01 to A05 enforce the export schema and count
exclusions. Select `activity_reported_frustration.v1` as primary. Report
`context_reported_frustration.v1` only as a separate exploratory run. Never
pool targets or substitute a context winner. Admit development only. Exclude
monitoring and keep unassigned and final-test participants sealed.

Use the exported eligible flag and binary label. Ratings 3–5 are positive
and 1–2 negative. Missing, late and ineligible reports stay excluded. Each
reference must join to one matching completion cutoff. Use the same-context
window of up to 120 seconds with both occurrence and receipt strictly before
completion. Require the export's 15 seconds of coverage and 15-minute response
limit. Leave earlier decision windows unlabelled. No early warning, causal
effect, real-time assistance or final-test claim follows from this analysis.

## Splits and preprocessing

Order examples by feedback reference. Use seed 20261221. Form five outer
folds and three inner folds within each outer training set, once per target.
At each level require at least twice as many participants as folds and at
least one distinct participant per fold for each class. Assign whole subjects
across all sessions and devices. Allocate mixed-class subjects first, then
positive-only and negative-only subjects. Within each group take larger row
counts first and break ties by a seeded digest of the subject code. Prefer
a fold lacking the corresponding class, then fewer people, fewer rows and
lower fold number. Require disjoint, exhaustive splits with both classes
and at least two people on each side. Each row gets exactly one held-out
prediction per level. Stop on failure without changing seeds or fold counts.
These are feasibility limits, not a statistical power calculation.

All three candidates use identical rows and folds. Fit a fresh A06
`FoldTransformer()` on each training subset. Use all A03 numeric values,
training medians and population standardization, missing flags, progress
censoring, support flags and one-hot activity context with an unseen category.
Constant and entirely missing measurements map to zero after scaling. Omit
optional denominators. Exclude identifiers, partition, release, quality fields,
timestamps, answers, notes, preferences and learning action reports.

## Fixed classifiers

Use positive-class probabilities, one CPU worker, seed 20261221, equal row
weights and the frozen library defaults for unspecified options. Do not use
row-level internal validation, early stopping, parameter searches or calibration
refits. Prevalence is a reference statistic outside the candidate set.

| Candidate | Fixed settings |
| --- | --- |
| [Explainable Boosting Machine](https://interpret.ml/docs/python/api/ExplainableBoostingClassifier.html) | Main effects only, 1 outer bag, 0 inner bags, validation size 0, early stopping rounds 0, 100 rounds, learning rate 0.03, 32 bins, minimum 3 samples per leaf |
| [XGBoost](https://xgboost.readthedocs.io/en/stable/python/python_api.html) | Binary logistic, histogram trees, 100 estimators, depth 3, learning rate 0.05, minimum child weight 2, L2 2, L1 0, full row and column samples |
| [Random Forest](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestClassifier.html) | 300 trees, depth 5, minimum 3 samples per leaf, square-root feature sampling, bootstrap enabled |

EBM contributions describe changes in the fitted score. They cannot show
that a behavior caused frustration.

## Thresholds, comparison and uncertainty

For each model and outer fold, choose a threshold from 0.00 to 1.00 by
0.01 using only its three inner held-out sets. Predict positive at or above
the threshold. Maximize mean inner F1, then mean precision, then the higher
threshold. Require a predicted positive in every inner fold for a threshold
to qualify. Refit on the entire outer training set and apply that threshold
unchanged. Never tune against an outer prediction.

Report fold and pooled prevalence, non-interpolated average precision (AP,
sum of precision times recall increments at distinct descending scores),
AP minus prevalence, Brier loss, five equal-width calibration bins including
1 in the last bin, confusion counts, false-positive rate, precision, recall
and F1. Report undefined precision as unavailable. A missing class or an
invalid probability stops the comparison. Retain all outer folds.

Resample whole participants with replacement 2,000 times using seed 20261221
and identical draws across candidates. Retain every row and its original
outer decision for each draw. Report usable counts and linearly interpolated
2.5% and 97.5% percentiles for pooled AP, AP minus prevalence, Brier loss,
precision, recall and F1. With fewer than 1,800 valid draws report the interval
as unavailable. These intervals condition on the fitted splits.

For primary selection require positive mean outer AP lift, a positive lower
interval bound for pooled AP lift and defined precision in every outer fold.
Rank qualifying candidates by mean outer F1, then mean precision, then EBM,
Random Forest and XGBoost in that order. Otherwise record no candidate.
This is development selection with uncertain generalization. Before any
later candidate freeze, choose its operating threshold anew by the same
three-fold procedure on all development participants and refit there.
Stop on a failed split, incomplete comparison or failed reproduction.
Release of any final test requires separate approval.
