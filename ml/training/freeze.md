# C02 · Offline development freeze

The implementation checkpoint is [63fc6f5](https://github.com/msj-group/adaptive-lms-finalproject/commit/63fc6f59bab088389b3254de3fa6c9c0a95741e0).
Use the [B01 protocol](protocol.md) and [live board](https://github.com/msj-group/adaptive-lms-finalproject/blob/codex/ml-training-plan/ml/training/tasks.csv).
The older model list and task states in this work branch predate the live board.
This freeze covers the development comparison only. The design choices below
are prespecified engineering and analysis decisions. Data access, final testing
and deployment require their own authority.

## Source review

Reviewed the training contract against the [activity exporter](https://github.com/msj-group/adaptive-lms-finalproject/blob/c8f51b7e338abed14185ad4e1bc6596574b8e3f4/app/services/research_activity_exports.py),
[feature builder](https://github.com/msj-group/adaptive-lms-finalproject/blob/c8f51b7e338abed14185ad4e1bc6596574b8e3f4/app/services/research_features.py)
and [archive builder](https://github.com/msj-group/adaptive-lms-finalproject/blob/c8f51b7e338abed14185ad4e1bc6596574b8e3f4/app/services/research_dataset_exports.py).

| Boundary | Frozen behavior |
| --- | --- |
| Archive | One audited Researcher Study activity ZIP. Verify the independent manifest digest, exact payloads and all hashes. The optional versioned learning actions file is integrity-checked only. |
| Retention | The oldest session's last seen time plus the recorded retention days sets expiry. Use the cutoff for an empty archive. Stop at expiry, including before output. Keep private copies under the same retention policy. |
| Rows | Match each completion reference and timestamp exactly, including excluded rows. Reconcile the manifest count. Retain only eligible development labels. Exclude monitoring examples, decision windows, notes and other survey targets. |
| Inputs | The 120-second activity snapshot is limited to pre-completion events and receipts by the exporter. A03 validates the payload, without independently reconstructing raw events. Use A06 defaults on training rows only. |
| Evaluation | Five outer and three inner participant folds with seed 20261221. Require 10 development people overall and 5 contributing each class at minimum. Recheck inner support and both sides of every split. Stop on unsupported folds. |
| Candidates | EBM, Random Forest and XGBoost use the fixed B01 parameters, same fold assignments and threshold rule. The only exploratory target is context in a separate run. |
| Selection | Apply B01's AP lift, precision availability, uncertainty and ranking rules. No candidate is a valid outcome. No performance claim precedes actual analysis. |

## Isolated runtime

Freeze Windows AMD64 CPython 3.12.10 and the following versions for comparison
and reproduction. Keep this environment outside the application and Git.

```text
cloudpickle==3.1.3
interpret-core==0.7.8
joblib==1.6.0
numpy==2.4.4
pandas==3.0.2
python-dateutil==4.0.0
scikit-learn==1.8.0
scipy==1.17.1
threadpoolctl==3.8.0
tzdata==2026.6
xgboost==3.4.1
```

Run `python -B -m ml.training.run --plan` from the checkout root with the
isolated interpreter. Check the displayed environment and settings before
D01. Stop for review on drift. Source parsing, compilation, dependency checks,
estimator construction and the data-free plan were reviewed. No study archive,
fit, browser workflow or automated regression suite was required for this freeze.

## Private execution after separate authorization

Keep all inputs and outputs under this checkout's ignored `instance/`.
Supply the independent manifest SHA-256 from the Researcher detail page in a
private text file. Never derive the expected value from the ZIP. Example
paths below assume an existing private directory and the isolated interpreter.

```powershell
$common = @('--target', 'activity', '--archive', 'instance/study.zip', '--digest-file', 'instance/manifest.sha256')
python -B -m ml.training.run --stage verify @common --output instance/receipt.json
```

Inspect each private result before advancing. For each subsequent stage use
the same command with the stage name below, add `--previous` and choose a new
`--output`. Every stage verifies the same input and matches the previous
record's source, configuration, target and environment.

| Stage | Previous record | New record |
| --- | --- | --- |
| coverage | receipt.json | coverage.json |
| folds | coverage.json | folds.json |
| compare | folds.json | comparison.json |
| compare for reproduction | folds.json | reproduction.json |

Exit 3 means insufficient support. Stop and retain the private exclusion report.
Exit 2 means a failed operation. Never substitute another split or target.
Compare both private runs before any D06 decision. Do not publish archives,
digests, prediction rows, fitted objects or reports. A final-test release,
student intervention or forecast is outside this workflow.
