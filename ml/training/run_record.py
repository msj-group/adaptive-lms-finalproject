"""A08. Private run metadata, deterministic split fingerprints and exclusive output."""

from collections.abc import Sequence
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import platform
from time import time_ns

from .contract import EXPORT_FORMAT, FEATURE_VERSION, PROTOCOL_VERSION, Example, Fold
from .ebm_model import EBM
from .forest import RandomForest
from .manifest import ExportError, VerifiedExport
from .splits import INNER, OUTER, SEED, NestedFold
from .uncertainty import DRAWS, MIN_USABLE
from .xgb_model import XGBoost


CANDIDATES = {"ebm": EBM, "random_forest": RandomForest, "xgboost": XGBoost}
PACKAGES = ("interpret-core", "xgboost", "scikit-learn", "numpy", "scipy", "pandas",
            "joblib", "threadpoolctl", "cloudpickle", "python-dateutil", "tzdata")
_SOURCE = Path(__file__).resolve().parent
_PRIVATE = _SOURCE.parents[1] / "instance"


def configuration() -> dict:
    """Data-free settings for the plan and the reproducibility record."""
    return dict(
        experiment="activity-completion.v1", export_format=EXPORT_FORMAT,
        protocol=PROTOCOL_VERSION, features=FEATURE_VERSION, seed=SEED,
        preprocessing="FoldTransformer", denominator_names=[], outer=OUTER, inner=INNER,
        threshold="0 through 1 by 0.01, mean F1 then precision then highest cutoff",
        bootstrap_draws=DRAWS, min_usable=MIN_USABLE,
        candidates={name: dict(cls.parameters) for name, cls in CANDIDATES.items()},
    )


def versions() -> dict:
    result = {"python": platform.python_version(), "platform": platform.system(),
              "machine": platform.machine()}
    for name in PACKAGES:
        try:
            result[name] = version(name)
        except PackageNotFoundError:
            result[name] = None
    return result


def _digest(data) -> str:
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def _fingerprint(rows: Sequence[Example], fold: Fold) -> dict:
    def signature(indices):
        selected = [rows[i] for i in indices]
        # Bind membership, labels and order without writing the input records.
        return dict(rows=len(indices), participants=len({r.subject_code for r in selected}),
                    sha256=_digest([(r.subject_code, r.feedback_ref, r.label) for r in selected]))

    return dict(train=signature(fold.train), validation=signature(fold.validation))


def fold_manifest(rows: Sequence[Example], plan: Sequence[NestedFold]) -> list[dict]:
    result = []
    for split in plan:
        training = [rows[i] for i in split.outer.train]
        result.append(dict(outer=_fingerprint(rows, split.outer),
                           inner=[_fingerprint(training, item) for item in split.inner]))
    return result


def check_expiry(expiry_at_ms: int) -> None:
    if time_ns() // 1_000_000 >= expiry_at_ms:
        raise ExportError("Archive retention period has ended.")


def private_record(export: VerifiedExport, target: str) -> dict:
    check_expiry(export.expiry_at_ms)
    sources = sorted(_SOURCE.glob("*.py")) + [_SOURCE / "protocol.md"]
    return dict(
        archive_sha256=export.archive_sha256, manifest_sha256=export.manifest_sha256,
        cutoff_ms=export.cutoff_ms, expiry_at_ms=export.expiry_at_ms,
        configuration_version=export.configuration_version, target=target,
        source_sha256=_digest({f.name: sha256(f.read_bytes()).hexdigest() for f in sources}),
        configuration=configuration(), versions=versions(),
    )


def private_path(path: Path) -> Path:
    """Use only the ignored instance directory of this checkout."""
    root = _PRIVATE.resolve(strict=True)
    resolved = path.resolve()
    if root != _PRIVATE or not resolved.is_relative_to(root) or root == resolved:
        raise ValueError("Use a private path under this checkout's instance directory.")
    return resolved


def write_record(path: Path, data: dict) -> None:
    """Create one private JSON document. Refuse to replace an existing record."""
    destination = private_path(path)
    if destination.suffix.lower() != ".json":
        raise ValueError("Choose a private JSON output.")
    text = json.dumps(data, sort_keys=True, indent=2, allow_nan=False)
    check_expiry(data["record"]["expiry_at_ms"])
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
        output.write(text + "\n")
