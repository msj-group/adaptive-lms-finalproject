"""C01. Offline, one-target comparison. Start with python -m ml.training.run --plan."""

import argparse
import json
from pathlib import Path
import sys

from .contract import ACTIVITY_TARGET, CONTEXT_TARGET
from .coverage import coverage_report
from .examples import read_cohort
from .manifest import ExportError, open_verified_export
from .run_record import (
    CANDIDATES, check_expiry, configuration, fold_manifest, private_path,
    private_record, versions, write_record,
)
from .splits import InsufficientSupport, nested_folds
from .threshold import evaluate
from .uncertainty import participant_intervals


_TARGETS = {"activity": ACTIVITY_TARGET, "context": CONTEXT_TARGET}
_STAGES = ("verify", "coverage", "folds", "compare")


def _compare(rows, plan, target, expiry):
    results = {}
    alignment = None
    eligible = []
    for order, (name, classifier) in enumerate(CANDIDATES.items()):
        check_expiry(expiry)
        evaluation = evaluate(rows, plan=plan, classifier=classifier)
        keys = tuple((r.fold, r.subject_code, r.label) for r in evaluation.predictions)
        if alignment is not None and keys != alignment:
            raise ValueError("Misaligned outer predictions.")
        alignment = keys
        uncertainty = participant_intervals(evaluation)
        mean = evaluation.metrics["mean_outer"]
        lower = uncertainty["intervals"]["ap_lift"]["lower"]
        qualifies = (mean["precision"] is not None and mean["ap_lift"] > 0
                     and lower is not None and lower > 0)
        if qualifies:
            eligible.append((mean["f1"], mean["precision"], -order, name))
        results[name] = dict(metrics=evaluation.metrics, thresholds=evaluation.thresholds,
                             uncertainty=uncertainty, meets_performance_criteria=qualifies)

    selection = None
    if target == CONTEXT_TARGET:
        decision = "exploratory_only"
    elif not eligible:
        decision = "no_candidate"
    else:
        selection = max(eligible)[-1]
        decision = "pending_reproduction"
    return dict(candidates=results, decision=decision, candidate=selection)


def _previous(path, stage, record):
    if stage == "verify":
        if path is not None:
            raise ValueError("Verification starts a new run.")
        return None
    if path is None:
        raise ValueError("Supply the preceding stage's private record.")
    prior = json.loads(private_path(path).read_text(encoding="utf-8"))
    if (not isinstance(prior, dict) or prior.get("stage") != _STAGES[_STAGES.index(stage) - 1]
            or prior.get("record") != record or prior.get("status") != "complete"):
        raise ValueError("Previous stage is absent, incomplete or from a different run.")
    return prior


def run_stage(*, stage: str, target: str, archive: Path, digest_file: Path,
              output: Path, previous: Path | None = None) -> str:
    """Advance one reviewed stage. Reopen the same authenticated archive each time."""
    if stage not in _STAGES or target not in _TARGETS.values():
        raise ValueError("Unsupported stage or target.")
    destination = private_path(output)
    if destination.exists() or not destination.parent.is_dir() or destination.suffix.lower() != ".json":
        raise ValueError("Supply a new private JSON path in an existing directory.")
    digest = private_path(digest_file).read_text(encoding="utf-8-sig").strip()
    with open_verified_export(private_path(archive), expected_manifest_sha256=digest) as export:
        record = private_record(export, target)
        prior = _previous(previous, stage, record)
        result = dict(stage=stage, record=record, status="complete")
        if stage != "verify":
            cohort = read_cohort(export)
            coverage = coverage_report(cohort)
            if coverage["total_rows"] != export.feedback_rows:
                raise ExportError("Response count differs from the verified manifest.")
            if stage in ("folds", "compare") and prior.get("coverage") != coverage:
                raise ValueError("Coverage changed after review.")
            result["coverage"] = coverage
            rows = sorted(cohort.examples(target_version=target), key=lambda r: r.feedback_ref)
            try:
                plan = nested_folds(rows)
            except InsufficientSupport as exc:
                if stage != "coverage":
                    raise
                result.update(status="insufficient_support", reason=str(exc))
            else:
                if stage in ("folds", "compare"):
                    result["folds"] = fold_manifest(rows, plan)
                if stage == "compare":
                    if prior.get("folds") != result["folds"]:
                        raise ValueError("The frozen fold fingerprints changed.")
                    result["comparison"] = _compare(rows, plan, target, export.expiry_at_ms)
        write_record(destination, result)
    return result["status"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Print settings without opening any dataset")
    mode.add_argument("--stage", choices=_STAGES)
    parser.add_argument("--target", choices=_TARGETS)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--digest-file", type=Path, help="Independent Researcher manifest SHA-256 file")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    required = (args.target, args.archive, args.digest_file, args.output)
    if args.plan:
        if any((*required, args.previous)):
            parser.error("Use --plan alone.")
        print(json.dumps(dict(settings=configuration(), runtime=versions(), stages=_STAGES,
                              targets=_TARGETS, final_test="sealed"), indent=2))
        return 0
    if not all(required):
        parser.error("Require --target, --archive, --digest-file and --output.")
    try:
        status = run_stage(stage=args.stage, target=_TARGETS[args.target], archive=args.archive,
                           digest_file=args.digest_file, output=args.output, previous=args.previous)
    except (ExportError, InsufficientSupport) as exc:
        print(f"Stopped. {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # Third-party exceptions may contain data or paths. Never echo their contents.
        print(f"Stopped during {args.stage} ({type(exc).__name__}). Check private inputs and runtime.",
              file=sys.stderr)
        return 2
    print(f"Private {args.stage} record written. Status {status}.")
    return 0 if status == "complete" else 3


if __name__ == "__main__":
    sys.exit(main())
