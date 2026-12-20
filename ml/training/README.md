# Two-person training plan

**Compare exactly three models.** B01 defines the comparison before anyone
sees the data. Once B01 is done, B03, B04 and B05 can be claimed independently.
Each uses the same [Classifier interface](contract.py) and returns the
probability of the positive class. The [task list](tasks.csv) records
deliverables, prerequisites and ownership.

| Task | Candidate | What to check |
| --- | --- | --- |
| B03 | Explainable Boosting Machine (EBM) | Inspect feature contributions and limit interactions. Contributions describe predictions and cannot establish causes. |
| B04 | XGBoost | Limit tree depth and regularize. Keep early stopping inside training folds. |
| B05 | Random Forest | Limit tree depth and set a minimum leaf size. Evaluate on held-out participants. |

Report the positive fraction as a reference statistic. Only the three models
above enter selection. Select at most one candidate for the primary target,
with an explicit option to stop if the evidence is insufficient.

| Round | Lane A · inputs and execution | Lane B · models and evaluation |
| --- | --- | --- |
| 1 | **A01** Check export manifest and file integrity | **B01** Specify the comparison and when to stop |
| 2 | **A02** Validate responses and eligibility | **B02** Split by participant |
| 3 | **A03** Validate pre-completion features | **B03** Implement EBM |
| 4 | **A04** Join eligible examples | **B04** Implement XGBoost |
| 5 | **A05** Define the feasibility report | **B05** Implement Random Forest |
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

Inside the context manager, the [A02 response reader](https://github.com/msj-group/adaptive-lms-finalproject/blob/d8e9f43e83094a65303a11115f9430e9a338b0ba/ml/training/feedback.py)
consumes `export.feedback`. A03 reads `export.features` separately.
The streams close when the context ends. Keep `archive_sha256`,
`manifest_sha256` and `cutoff_ms` in the private run record. Stop on
`ExportError`. The reader checks file integrity and versions only. A04 must
still filter eligible development examples and enforce target separation.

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
6. B01 fixes the eligible rows, input fields, preprocessing, participant folds,
   seeds, model settings and stopping rules before data access. Use the same
   outer folds for all three models. Fit transforms, tune parameters and choose
   thresholds using only the training participants in each fold. Use grouped
   inner splits or fixed settings with internal validation disabled where
   participant separation cannot be enforced. Stop if a required fold lacks
   class or participant support.
7. Compare average precision against prevalence. Report precision, recall,
   Brier score, calibration and participant-level uncertainty. Predefine how to
   handle ties and false alarms. Keep the final test sealed until separate
   approval after model selection.

## How to evaluate proactive assistance

The current export supports one end-of-activity outcome per eligible response.
A rating of 4 out of 5 for an assignment does not reveal when frustration began.
Keep the candidate moments in `decision_windows.csv` unlabelled. Restrict claims
from D04 to the retrospective target, even if a model scores highly.

### Early warning with existing reports

One possible follow-up is to predict the **eventual report** at a fixed
point after an activity starts. First verify that the start, the attempt and
the report can be linked unambiguously. Use one example per eligible attempt
and only evidence available at the chosen point. Exclude ambiguous links,
report how often attempts finish too early, and leave missing answers unknown.
Never choose a prediction time by counting back from the eventual completion.
This analysis could measure warning time but could not locate frustration.

### Predicting a specific interval

Both follow-ups require separate approval. No collection, sampling, retention,
label or student-facing change is part of this plan.

1. **Define a future interval.** For example, at an eligible time T while an
   activity is ongoing, freeze up to 120 seconds of same-context evidence that
   occurred and was available strictly before T. Predict reported frustration
   over the next 30 seconds. Pick T using only information available then.
   Keep the forecast horizon separate from the feature window.
2. **Measure that interval.** In a limited pilot, sample moments independently
   of model scores, including ordinary use. At T + 30 seconds, ask an optional
   one-tap question about precisely those 30 seconds. Record actual timing.
   If the activity changed, the prompt arrived too late or the student skipped
   it, leave the interval unlabelled and report the missing coverage. Keep this
   new outcome separate from the completion survey. The response describes
   the interval and cannot pinpoint the onset of frustration.
3. **Evaluate silently first.** Train and validate the three candidates on the
   separately labelled intervals with participant separation. Score without
   showing hints. Measure missed reports, false alerts and alerts per active
   hour. Account for the sampling design and report uncertainty. Avoid selecting
   a threshold on the held-out participants.
4. **Evaluate help separately.** Once approved, let a qualifying prediction
   trigger a dismissible, context-appropriate hint without a student request.
   Apply a cooldown, respect assessment restrictions and abstain when evidence
   is insufficient. Compare an offer with usual support at randomly selected
   eligible moments. Predefine an outcome such as resuming progress and track
   dismissals. Separate intervention records from the original training data.

Related methods include [forecasting affect from earlier learning events](https://educationaldatamining.org/EDM2024/proceedings/2024.EDM-short-papers.58/index.html)
and [randomizing support at eligible moments](https://pmc.ncbi.nlm.nih.gov/articles/PMC4732571/).
The 30-second interval is an example for this project.
