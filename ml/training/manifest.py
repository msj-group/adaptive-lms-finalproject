"""Verify a private Study activity ZIP without extracting files or importing Flask.

Use open_verified_export(path, expected_manifest_sha256=digest) as a context
manager. Obtain the manifest digest separately from the Researcher export detail
page. The two binary streams are valid only inside the context. Eligibility,
partition and row checks still belong to the downstream readers.
"""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from typing import BinaryIO, Iterator
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from .contract import EXPORT_FORMAT, FEATURE_FILE, FEATURE_VERSION, FEEDBACK_FILE, PROTOCOL_VERSION


# Mirrors app/models/research_export_archive.py. Only the small JSON manifest
# is parsed in memory. Hash potentially large uncompressed members in chunks.
_MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
_MAX_MANIFEST_BYTES = 1024 * 1024
_MANIFEST = "manifest.json"
_PAYLOADS = frozenset({
    "sessions.csv", "events.csv", "delivery.csv", "data_dictionary.csv",
    FEEDBACK_FILE, FEATURE_FILE, "decision_windows.csv", "activity_feedback_notes.json",
})
_ACTIONS = "learning_actions.csv"
_VERSIONS = {
    "format": EXPORT_FORMAT,
    "protocol_version": PROTOCOL_VERSION,
    "collection_instrumentation_revision": PROTOCOL_VERSION,
    "feature_version": FEATURE_VERSION,
    "event_schema_version": "natural-use-events.v2",
    "context_feature_version": "recent-use-context.v1",
}


class ExportError(ValueError):
    """The supplied archive cannot be used as a verified activity export."""


@dataclass(frozen=True, repr=False)
class VerifiedExport:
    archive_sha256: str
    manifest_sha256: str
    cutoff_ms: int
    feedback: BinaryIO = field(repr=False)
    features: BinaryIO = field(repr=False)
    configuration_version: int
    expiry_at_ms: int
    feedback_rows: int


def _scope(manifest: dict) -> tuple[int, int, int]:
    """Reproduce the exporter's oldest-session retention limit from verified metadata."""
    counts = manifest.get("counts")
    version = manifest.get("configuration_version")
    days = manifest.get("retention_days")
    if (not isinstance(counts, dict) or type(version) is not int or version <= 0
            or type(days) is not int or days <= 0):
        raise ExportError("Missing collection or retention metadata.")
    sessions = counts.get("sessions")
    responses = counts.get("experience_feedback")
    oldest = counts.get("oldest_last_seen_ms")
    if (type(sessions) is not int or sessions < 0 or type(responses) is not int
            or not 0 <= responses <= 5000):
        raise ExportError("Invalid session or response count.")
    if sessions == 0:
        if oldest is not None or responses:
            raise ExportError("Inconsistent empty export.")
        oldest = manifest["cutoff_ms"]
    if type(oldest) is not int or not 0 < oldest <= manifest["cutoff_ms"]:
        raise ExportError("Invalid archive retention anchor.")
    return version, oldest + days * 86_400_000, responses


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ExportError("Duplicate field in the export manifest.")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ExportError("Invalid number in the export manifest.")


def _verify_manifest(archive: ZipFile, expected_digest: str) -> dict:
    members = archive.infolist()
    names = {info.filename for info in members}
    payloads = names - {_MANIFEST}
    if (len(names) != len(members) or _MANIFEST not in names
            or payloads not in (_PAYLOADS, _PAYLOADS | {_ACTIONS})):
        raise ExportError("Missing, unexpected or duplicate activity export members.")
    for info in members:
        if (info.orig_filename != info.filename or info.flag_bits & 1
                or info.compress_type not in (ZIP_DEFLATED, ZIP_STORED)):
            raise ExportError("Unsupported export member.")
    if archive.getinfo(_MANIFEST).file_size > _MAX_MANIFEST_BYTES:
        raise ExportError("Manifest exceeds the reader's size limit.")
    raw = archive.read(_MANIFEST)
    if sha256(raw).hexdigest() != expected_digest:
        raise ExportError("Manifest does not match the Researcher verification digest.")
    manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_invalid_constant)
    if not isinstance(manifest, dict) or manifest.get("dataset_kind") != "study":
        raise ExportError("Expected a Study dataset.")
    filters = manifest.get("filters")
    if not isinstance(filters, dict) or filters.get("provenance") != "study":
        raise ExportError("Expected Study provenance.")
    for key, version in _VERSIONS.items():
        if manifest.get(key) != version:
            raise ExportError(f"Unsupported export version for {key}.")
    contract = manifest.get("activity_contract")
    if not isinstance(contract, dict) or not {FEEDBACK_FILE, FEATURE_FILE} <= contract.keys():
        raise ExportError("Missing activity feedback contract.")
    # The newer exporter adds a descriptive subset of events. Authenticate
    # it with the rest of the archive, but never expose it as training input.
    if _ACTIONS in payloads:
        actions = manifest.get("learning_actions")
        if (not isinstance(actions, dict) or actions.get("file") != _ACTIONS
                or actions.get("version") != "learning-actions.v1"
                or actions.get("join") != ["session_ref", "event_uid"]):
            raise ExportError("Invalid learning actions contract.")
    elif "learning_actions" in manifest:
        raise ExportError("Missing declared learning actions file.")
    cutoff = manifest.get("cutoff_ms")
    if type(cutoff) is not int or cutoff <= 0:
        raise ExportError("Invalid snapshot cutoff.")
    hashes = manifest.get("files")
    if not isinstance(hashes, dict) or hashes.keys() != payloads:
        raise ExportError("Incomplete or unexpected manifest file list.")
    for name in sorted(payloads):
        digest = sha256()
        with archive.open(name) as source:
            while chunk := source.read(64 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != hashes[name]:
            raise ExportError(f"File verification failed for {name}.")
    return manifest


@contextmanager
def open_verified_export(
    path: str | Path, *, expected_manifest_sha256: str
) -> Iterator[VerifiedExport]:
    """Verify every payload, then expose only feedback and features from the same bytes."""
    if not isinstance(expected_manifest_sha256, str) or not re.fullmatch(
        r"[0-9a-fA-F]{64}", expected_manifest_sha256
    ):
        raise ExportError("Supply the 64-digit manifest SHA-256 from the Researcher page.")
    expected = expected_manifest_sha256.lower()
    with ExitStack() as stack:
        try:
            with Path(path).open("rb") as source:
                snapshot = source.read(_MAX_ARCHIVE_BYTES + 1)
            if not 0 < len(snapshot) <= _MAX_ARCHIVE_BYTES:
                raise ExportError("Archive size is outside the LMS export limits.")
            archive = stack.enter_context(ZipFile(BytesIO(snapshot)))
            manifest = _verify_manifest(archive, expected)
            version, expiry, responses = _scope(manifest)
            verified = VerifiedExport(
                archive_sha256=sha256(snapshot).hexdigest(),
                manifest_sha256=expected,
                cutoff_ms=manifest["cutoff_ms"],
                feedback=stack.enter_context(archive.open(FEEDBACK_FILE)),
                features=stack.enter_context(archive.open(FEATURE_FILE)),
                configuration_version=version,
                expiry_at_ms=expiry,
                feedback_rows=responses,
            )
        except ExportError:
            raise
        except (OSError, BadZipFile, EOFError, ValueError, NotImplementedError,
                RecursionError, zlib.error):
            raise ExportError("Cannot read the Study activity export.") from None
        yield verified
