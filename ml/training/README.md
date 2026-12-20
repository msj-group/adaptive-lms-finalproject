# Two-person training plan

**Start with A01 and B01 in parallel.** Read the source and write the pipeline
before requesting a Study archive. The [task list](tasks.csv) gives every task a
deliverable, prerequisites and a completion criterion. The [shared types](contract.py)
let the two lanes develop independently of Flask, MySQL and the dataset.

| Round | Lane A · inputs and execution | Lane B · models and evaluation |
| --- | --- | --- |
| 1 | **A01** Check export manifest and file integrity | **B01** Specify the comparison and when to stop |
| 2 | **A02** Validate responses and eligibility | **B02** Split by participant |
| 3 | **A03** Validate pre-completion features | **B03** Predict the training prevalence |
| 4 | **A04** Join eligible examples | **B04** Implement regularized logistic regression |
| 5 | **A05** Define the feasibility report | **B05** Implement a shallow random forest |
| 6 | **A06** Fit preprocessing inside each fold | **B06** Score and check calibration |
| 7 | **A07** Run one held-out fold | **B07** Select a threshold inside training folds |
| 8 | **A08** Record reproducible private runs | **B08** Estimate uncertainty by participant |
| Integration | **C01** Wire the offline runner | **C02** Review the runner and freeze the protocol |
| Data last | **D01** Verify the approved archive | **D02** Decide whether class and participant support suffice |
| Data last | **D03** Freeze participant folds | **D04** Compare candidates on identical folds |
| Data last | **D05** Reproduce and check the result | **D06** Freeze the candidate or document a stop |

Lanes suggest a 12/12 split. Either person can claim any ready task. The
`needs` column controls the order, so teammates can proceed at different speeds.
All D tasks also require all 18 preparation tasks to be complete. Nothing on
this board downloads an archive, fits a model or gives permission to access data.

## Round 1 handoff

Coordinate the B01 protocol in [issue #1](https://github.com/msj-group/adaptive-lms-finalproject/issues/1).
The issue is public. Keep all verification digests and data private.

[A01](manifest.py) exposes `open_verified_export(path, expected_manifest_sha256=digest)`.
Only use it during the authorized data phase. Get the **Manifest SHA-256** from
the Researcher export detail page independently of the downloaded archive.
The reader checks the LMS archive size limit of 16 MiB and applies a local
1 MiB limit to the manifest. It verifies the manifest and all eight payloads
before exposing two binary streams from the same snapshot. No extraction is
needed. The caller must still respect the archive's retention deadline.

Inside the context manager, A02 reads `export.feedback` and A03 reads
`export.features`. The streams close when the context ends. Keep `archive_sha256`,
`manifest_sha256` and `cutoff_ms` in the private run record. Stop on
`ExportError`. The reader checks file integrity and versions only. A04 must
still filter eligible development examples and enforce target separation.

## A02 response reader

[read_feedback](feedback.py) consumes the verified feedback stream once.
During the authorized data phase, use it inside the A01 context.

```python
from ml.training.feedback import read_feedback
from ml.training.manifest import open_verified_export

with open_verified_export(path, expected_manifest_sha256=digest) as export:
    responses = read_feedback(export)
    # The feature stream remains available for A03 here.
```

`responses.activity` and `responses.context` hold separate development outcomes.
Each includes ineligible rows for exclusion counts. A missing label stays
`None`, while an eligible low rating has the label `0`. Timely answers can
still be ineligible. Never turn them into training examples based on timing.
`responses.monitoring_refs` contains only the feedback references needed to
exclude monitoring snapshots from the join. A malformed record stops the
whole read with `ExportError`. No row contents appear in the error.

## Reserve a task

The [GitHub board](https://github.com/msj-group/adaptive-lms-finalproject/blob/codex/ml-training-plan/ml/training/tasks.csv)
on `codex/ml-training-plan` is the team's shared record. The local CSV in
a checkout or an earlier kit can be stale. Always use `--github` for live
ownership. Earlier file-based boards are archived.

Run these commands from a checkout with `ml/training/board.py`. Use Python
3.10+ and your own GitHub CLI login with write access to the project.
Check the account with `gh api user --jq .login`. Keep credentials private.

```powershell
python -B -m ml.training.board list --github
python -B -m ml.training.board list B01 --github
```

For example, if B01 is ready and you intend to draft the evaluation protocol,
reserve it before starting work.

```powershell
python -B -m ml.training.board claim B01 --github
```

Check for a confirmed commit and `active` beside your own login. If the command
fails or times out, refresh with `list B01 --github` before doing any work.
Choose one of the following actions when appropriate.

| Action | Command |
| --- | --- |
| Finish after sharing the reviewed deliverable | `python -B -m ml.training.board done B01 --github` |
| Return unfinished work to the queue | `python -B -m ml.training.board release B01 --github` |

A write creates a public commit changing only `ml/training/tasks.csv` on the
board branch. The command reads the file and its commit together and supplies
[`expectedHeadOid`](https://docs.github.com/en/graphql/reference/commits#createcommitonbranchinput)
on update. If either person changed the branch in between, refresh the board
and retry only if still appropriate. There is no offline fallback.

### Handoff rules

- Claim **before** starting. Only the active owner can finish or release through
  the tool. A completed task stays closed. To hand off, release it and have the
  other person claim it. A task never has two owners.
- Use separate work branches for deliverables. Keep the board branch for
  coordination. Share the reviewed deliverable with the teammate before marking
  it done so dependent tasks can use it.
- The tool coordinates trusted collaborators. Direct editing by a filesystem
  or repository writer can bypass its rules. Do not edit, sort or replace
  the board manually. Use separate accounts so ownership is meaningful.
- Keep archive contents, notes, identifiers, individual predictions, fitted
  models and private reports out of Git and task updates.

## Training boundary

The initial question is whether behavior **before completion** predicts a
student's later self-report of moderate or higher frustration about that activity.
Use the [Researcher export route](../../app/blueprints/research/exports.py),
[dataset manifest](../../app/services/research_dataset_exports.py),
[activity export](../../app/services/research_activity_exports.py) and
[feature builder](../../app/services/research_features.py) at source checkpoint
`3b941d2`. Recheck versions before using a future archive.

1. Accept only a Study export using `activity-feedback.v1`. Join
   `activity_feedback.csv` to `activity_completion_features.csv` one-to-one by
   `feedback_ref`. Check `cutoff_ms == completed_at_ms` and payload window/version.
   Snapshot inputs must have occurred and been received before completion.
2. Use `training_label_eligible=True` and the exported
   `moderate_or_higher_label`. Eligible ratings 3–5 map to 1 and 1–2 to 0.
   Missing or ineligible answers stay unlabeled. Preserve source decisions.
   The exporter requires a response within 15 minutes and at least 15 seconds
   of supported visibility in the preceding window of up to 120 seconds.
3. Start with `activity_reported_frustration.v1` for assignments, quizzes,
   listening and speaking. Treat `context_reported_frustration.v1` for reading,
   navigation and messaging as a separate experiment. Never propagate a final
   rating to the unlabelled rows of `decision_windows.csv`.
4. Use only approved fields inside `feature_payload_json.values` and their
   missingness, support and denominators. Exclude notes, identities, quality,
   response timing, target version, partition and all outcome fields from model
   inputs. Keep unknown measurements distinct from observed zeros.
5. Fit and compare on `development` only. Keep every session and device of a
   participant together using `subject_code`. Exclude `prospective_monitor`.
   Keep unassigned and locked final-test participants quarantined. Never
   release the final test as part of this plan.
6. B01 should specify the proposed prevalence baseline, L2 logistic regression
   and shallow random forest before data access. Fix preprocessing, seeds,
   fold feasibility, model selection, threshold criteria and uncertainty
   reporting. Fit transformations only on training rows. Evaluate with grouped
   held-out predictions, average precision, prevalence, precision, recall,
   calibration and participant-level uncertainty. Stop if class or participant
   support is inadequate. Record a no-model outcome when justified.

This study concerns retrospective self-reports. The comparison cannot establish
real-time detection or the benefit of an intervention. No LMS change, model
service, deployment, dependency installation or database operation is required
to plan the work.
