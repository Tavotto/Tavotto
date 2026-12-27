"""Bounded export-grade Figure snapshots, separate from preview caches.

The caller validates the PDF/SVG pair before saving it. This store never runs a
script, guesses a neighboring file, or promotes a preview into an export. An
optional static hash records an independently validated binding to disk bytes.

All processes use one advisory lock for publication, reads and eviction. Blobs
are content addressed, and metadata is the final atomic commit. ``load`` freezes
both byte strings before releasing the lock: returned paths are conveniences,
not leases against later eviction. Only public execution receipts belong here.
Captured input bytes, when supplied separately, are durable project attachments;
they never become receipt JSON or current execution authority.

The default store is a local, expiring cache. With an application-validated
``storage_root``, these are durable project assets: identities use project=".",
whole-project moves preserve lookups, and valid exports never expire or lose
their place to capacity eviction. Capacity refuses additions before mutation.
Durable saves also publish immutable, content-addressed versions for explicit
document references. Activation only changes current lookups, never these
versions. The record budget counts current and archived metadata separately
(normally at most 128 active variants); identical blobs share their byte cost.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import math
import os
import re
import stat
import threading
import time
from pathlib import Path, PurePosixPath

from . import (
    atomicio,
    config,
    figcapture,
    patchspec,
    projectroot,
    svgstore_inputs,
    svgtextstore,
)
from .inputdeclaration import InputArchive, validate_public_fact

VERSION = 1
CAPTURE_METADATA_VERSION = 2
InputStoreBudget = svgstore_inputs.InputStoreBudget
STORE_DIRNAME = "figure_snapshots"
MAX_SVG_BYTES = 64 * 1024 * 1024
MAX_PDF_BYTES = 128 * 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_SNAPSHOTS = 256
MAX_SOURCES = 256
MAX_AGE_SECONDS = 30 * 24 * 60 * 60
#: A full durable store is reclaimed down to half of each budget, so that a
#: project that keeps editing does not rescan its documents on every save.
RECLAIM_GRACE_SECONDS = 120.0
_LOCK_TIMEOUT_SECONDS = 5.0
_MAX_DIRECTORY_ENTRIES = 4096
_LOCK = threading.Lock()


class SnapshotBudgetExceeded(ValueError):
    """A durable project store is full; established records were left untouched."""


_HEX = re.compile(r"[0-9a-f]{64}\Z")
_BLOB = re.compile(r"[0-9a-f]{64}\.(?:pdf|svg)\Z")
_METADATA = re.compile(r"[0-9a-f]{64}\.json\Z")
_TEMP = re.compile(r"[0-9a-f]{64}\.(?:pdf|svg|json)\.\d+\.\d+\.tmp\Z")
_PRIVATE_RECEIPT_FIELDS = frozenset(
    {"private_invalidation_key", "interpreter", "project_root", "launcher", "instance"}
)


def input_store_budget() -> InputStoreBudget:
    """The single cumulative input policy, separate from the render quota."""
    return svgstore_inputs.default_budget(max_graphs=MAX_SNAPSHOTS)


def _input_policy(budget: InputStoreBudget | None) -> InputStoreBudget:
    return input_store_budget() if budget is None else budget


def _json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _text(value, *, empty: bool = False) -> bool:
    return (
        isinstance(value, str)
        and (empty or bool(value))
        and len(value) <= 16384
        and "\0" not in value
    )


def _hash(value, *, prefixed: bool = False) -> bool:
    if not isinstance(value, str):
        return False
    if prefixed:
        if not value.startswith("sha256:"):
            return False
        value = value[7:]
    return _HEX.fullmatch(value) is not None


def _identity(
    project_root, source_id, patch_hash, static_sha256, remap_fingerprint, *, portable=False
) -> dict:
    if not _text(source_id) or not _hash(patch_hash, prefixed=True):
        raise ValueError("invalid Figure snapshot identity")
    if static_sha256 is not None and not _hash(static_sha256):
        raise ValueError("invalid static source hash")
    if not _text(remap_fingerprint, empty=True):
        raise ValueError("invalid input remap fingerprint")
    project = (
        "."
        if portable
        else config.normalize_path_identity(Path(project_root).expanduser().resolve())
    )
    return {
        "project": project,
        "source_id": source_id,
        "patch_hash": patch_hash,
        "static_sha256": static_sha256,
        "remap_fingerprint": remap_fingerprint,
    }


def _key(identity: dict) -> str:
    return _digest(_json(identity))


def _execution_owner(value) -> dict:
    """The caller supplies provenance; opaque source IDs never imply ownership."""
    if not isinstance(value, dict) or set(value) != {"script", "run_config"}:
        raise ValueError("invalid Figure execution owner")
    script = value["script"]
    run_config = value["run_config"]
    if not _text(script) or (run_config is not None and not _text(run_config)):
        raise ValueError("invalid Figure execution owner")
    normalized = figcapture.normalize_relative_script(script)
    path = PurePosixPath(normalized)
    if normalized != script or path.as_posix() != script or not path.parts or ".." in path.parts:
        raise ValueError("Figure execution owner script must be a canonical project path")
    return {"script": script, "run_config": run_config}


def _directory(path: Path, *, create: bool = False) -> None:
    if create:
        path.mkdir(exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise ValueError("unsafe Figure snapshot directory")


def _root(
    *,
    create: bool,
    storage_root: Path | None = None,
    archived: bool = False,
    metadata_only: bool = False,
) -> Path:
    # The configured data parent is trusted and may itself resolve through an OS
    # alias (e.g. /var on macOS). No symlinks inside our store are admitted.
    if storage_root is None:
        parent = config.data_dir().expanduser().resolve()
        root = parent / STORE_DIRNAME
    else:
        requested = Path(storage_root).expanduser().absolute()
        if ".." in requested.parts:
            raise ValueError("unsafe Figure snapshot storage root")
        # The application supplies and validates the project-owned parent;
        # still refuse a symlink at the store itself and every owned subdirectory.
        parent = requested.parent.resolve()
        root = parent / requested.name
    if create:
        projectroot.check(parent)  # 项目根不在 / 已不是同一个目录时不替用户把它建回来（B4）
        parent.mkdir(parents=True, exist_ok=True)
    _directory(root, create=create)
    if metadata_only:
        for name in ("entries", "snapshots", "sources"):
            directory = root / name
            if directory.exists() or directory.is_symlink():
                _directory(directory)
        return root
    for name in ("blobs", "snapshots") if archived else ("entries", "blobs", "sources"):
        _directory(root / name, create=create)
    if storage_root is not None and not archived:
        snapshots = root / "snapshots"
        if create or snapshots.exists() or snapshots.is_symlink():
            _directory(snapshots, create=create)
    return root


def _read_file(path: Path, limit: int) -> bytes:
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
        raise ValueError("unsafe or oversized Figure snapshot file")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as handle:
        opened = os.fstat(handle.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
            raise ValueError("Figure snapshot file changed during open")
        # BufferedReader may reserve the entire request up front. Keep the
        # extra byte to detect growth even if the file shrinks before fstat.
        data = handle.read(before.st_size + 1)
        after = os.fstat(handle.fileno())
    if len(data) != before.st_size or len(data) > limit or after.st_size != before.st_size:
        raise ValueError("Figure snapshot file changed during read")
    if not os.path.samestat(before, path.lstat()):
        raise ValueError("Figure snapshot file replaced during read")
    return data


@contextlib.contextmanager
def _guard(root: Path):
    # flock is process-wide on some systems; the thread lock also serializes
    # handles within this process. Locks time out rather than blocking export.
    if not _LOCK.acquire(timeout=_LOCK_TIMEOUT_SECONDS):
        raise TimeoutError("Figure snapshot store is busy")
    fd = None
    locked = False
    try:
        for directory in (root, root / "entries", root / "blobs", root / "sources"):
            _directory(directory)
        path = root / ".lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        if not stat.S_ISREG(path.lstat().st_mode) or not os.path.samestat(
            path.lstat(), os.fstat(fd)
        ):
            raise ValueError("unsafe Figure snapshot lock")
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
        deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Figure snapshot store is busy") from None
                time.sleep(0.02)
        yield
    finally:
        if fd is not None:
            try:
                if locked:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        _LOCK.release()


def keep_text(storage_root: Path, outline: bytes, text: bytes) -> None:
    """旁存一份可编辑文字版（`svgtextstore`）；与存档的写入、回收同一把跨进程锁。"""
    root = _root(create=True, storage_root=storage_root)
    with _guard(root):
        svgtextstore.put(root, outline, text)


def _artifact(payload, identity: dict, kind: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("missing Figure source artifact")
    raw = dict(payload)
    version = raw.pop("source_artifact_version", None)
    if type(version) is not int or version != figcapture.SOURCE_ARTIFACT_VERSION:
        raise ValueError("unknown Figure source artifact version")
    try:
        artifact = figcapture.SourceArtifact(**raw)
    except TypeError as exc:
        raise ValueError("malformed Figure source artifact") from exc
    if (
        artifact.origin != figcapture.ORIGIN_EXECUTION
        or artifact.source_id != identity["source_id"]
        or artifact.patch_hash != identity["patch_hash"]
        or artifact.kind != kind
        or not _hash(artifact.receipt_id, prefixed=True)
        or not _hash(artifact.receipt_identity, prefixed=True)
        or type(artifact.generation) is not int
        or artifact.generation < 1
        or artifact.size_bytes > (MAX_PDF_BYTES if kind == "pdf" else MAX_SVG_BYTES)
    ):
        raise ValueError("Figure source artifact identity mismatch")
    return artifact.to_payload()


def _validate_receipt(receipt, artifact: dict) -> None:
    if not isinstance(receipt, dict) or _PRIVATE_RECEIPT_FIELDS.intersection(receipt):
        raise ValueError("a public execution receipt is required")
    identities = [receipt[k] for k in ("receipt_identity", "public_identity") if k in receipt]
    if (
        not identities
        or any(value != artifact["receipt_identity"] for value in identities)
        or receipt.get("receipt_id") != artifact["receipt_id"]
        or type(receipt.get("generation")) is not int
        or receipt["generation"] != artifact["generation"]
    ):
        raise ValueError("Figure receipt identity mismatch")
    runtime = receipt.get("runtime")
    if isinstance(runtime, dict) and {
        "executable",
        "prefix",
        "base_prefix",
        "cwd",
        "argv0",
    }.intersection(runtime):
        raise ValueError("private execution runtime cannot enter the snapshot store")


def _validate_record(record, *, expected: dict | None = None) -> dict:
    if not isinstance(record, dict) or set(record) != {"payload", "sha256"}:
        raise ValueError("malformed Figure snapshot metadata")
    payload = record["payload"]
    if not isinstance(payload, dict) or record["sha256"] != _digest(_json(payload)):
        raise ValueError("Figure snapshot metadata checksum mismatch")
    fields = {"version", "identity", "created_at", "pdf_artifact", "svg_artifact", "receipt"}
    version = payload.get("version")
    if type(version) is not int:
        raise ValueError("unknown Figure snapshot metadata version")
    if version == CAPTURE_METADATA_VERSION:
        fields = fields | {"input_archive"}
    elif version != VERSION:
        raise ValueError("unknown Figure snapshot metadata version")
    if "png_redraw" in payload:
        redraw = payload["png_redraw"]
        if (
            not isinstance(redraw, dict)
            or set(redraw) != {"bytes_sha256", "reconstruction_sha256"}
            or not all(_hash(value) for value in redraw.values())
        ):
            raise ValueError("invalid PNG redraw binding")
        fields = fields | {"png_redraw"}
    if set(payload) not in (fields, fields | {"execution_owner"}):
        raise ValueError("unknown Figure snapshot metadata version")
    if version == CAPTURE_METADATA_VERSION:
        descriptor = svgstore_inputs.validate_descriptor(payload["input_archive"])
        receipt = payload.get("receipt")
        fact = (
            validate_public_fact(receipt.get("captured_inputs"))
            if isinstance(receipt, dict)
            else None
        )
        if fact is None or fact["revision"] != descriptor["revision"]:
            raise ValueError("Figure input archive does not match its receipt")
    if "execution_owner" in payload:
        _execution_owner(payload["execution_owner"])
    identity = payload["identity"]
    if not isinstance(identity, dict) or set(identity) != {
        "project",
        "source_id",
        "patch_hash",
        "static_sha256",
        "remap_fingerprint",
    }:
        raise ValueError("malformed Figure snapshot identity")
    if (
        not _text(identity["project"])
        or identity
        != _identity(
            identity["project"],
            identity["source_id"],
            identity["patch_hash"],
            identity["static_sha256"],
            identity["remap_fingerprint"],
            portable=identity["project"] == ".",
        )
        or (expected is not None and identity != expected)
    ):
        raise ValueError("Figure snapshot identity mismatch")
    timestamp = payload["created_at"]
    if (
        type(timestamp) not in (float, int)
        or not 0 <= timestamp <= 1e12
        or not math.isfinite(timestamp)
    ):
        raise ValueError("invalid Figure snapshot timestamp")
    pdf = _artifact(payload["pdf_artifact"], identity, "pdf")
    svg = _artifact(payload["svg_artifact"], identity, "svg")
    for field in ("receipt_id", "receipt_identity", "generation"):
        if pdf[field] != svg[field]:
            raise ValueError("Figure snapshot pair identity mismatch")
    _validate_receipt(payload["receipt"], pdf)
    return payload


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate Figure snapshot metadata field")
        result[name] = value
    return result


def _read_payload(path: Path, *, expected: dict | None, verified: set[bytes] | None) -> dict:
    # Always reopen the actual file with all size, symlink and replacement
    # checks. Admission and cleanup may see different bytes at the same path.
    data = _read_file(path, MAX_METADATA_BYTES)
    if verified is not None and expected is None and data in verified:
        # The *exact bytes* already passed duplicate-key, digest and schema
        # validation in this transaction. Never share mutable decoded data.
        return json.loads(data)["payload"]
    record = json.loads(data, object_pairs_hook=_unique_object)
    payload = _validate_record(record, expected=expected)
    if (
        verified is not None
        and expected is None
        and len(verified) < MAX_SNAPSHOTS
        and len(data) <= 16 * 1024
        and payload["version"] == VERSION
        and payload["identity"]["project"] == "."
    ):
        # At most 4 MiB, only portable v1 records. No resolved paths, captured
        # input policies or bytes from previous operations can be reused.
        verified.add(data)
    return payload


def _read_record(
    path: Path, *, expected: dict | None = None, verified: set[bytes] | None = None
) -> dict:
    payload = _read_payload(path, expected=expected, verified=verified)
    if path.name != _key(payload["identity"]) + ".json":
        raise ValueError("Figure snapshot metadata filename mismatch")
    return payload


def _snapshot_id(payload: dict) -> str:
    identity = {
        "identity": payload["identity"],
        "receipt": _receipt_key(payload["receipt"]),
        "pdf": payload["pdf_artifact"]["bytes_sha256"],
        "svg": payload["svg_artifact"]["bytes_sha256"],
    }
    # Omission preserves every pre-owner immutable reference verbatim. A new
    # owner is bound to this exact receipt and pair, never attached retroactively.
    if "execution_owner" in payload:
        identity["execution_owner"] = _execution_owner(payload["execution_owner"])
    if "png_redraw" in payload:
        identity["png_redraw"] = payload["png_redraw"]
    if "input_archive" in payload:
        identity["input_archive"] = svgstore_inputs.validate_descriptor(payload["input_archive"])
    return _digest(_json(identity))


def _snapshot_reference(payload: dict) -> dict:
    reference = {
        "version": VERSION,
        "sourceId": payload["identity"]["source_id"],
        "patchHash": payload["identity"]["patch_hash"],
        "receiptId": payload["receipt"]["receipt_id"],
        "snapshotId": _snapshot_id(payload),
    }
    if "execution_owner" in payload:
        reference["executionOwner"] = _execution_owner(payload["execution_owner"])
    return reference


def validate_reference(reference) -> dict:
    """Validate the closed document/wire schema and detach it from its caller."""
    fields = {"version", "sourceId", "patchHash", "receiptId", "snapshotId"}
    if (
        not isinstance(reference, dict)
        or set(reference) not in (fields, fields | {"executionOwner"})
        or type(reference["version"]) is not int
        or reference["version"] != VERSION
        or not _text(reference["sourceId"])
        or not _hash(reference["patchHash"], prefixed=True)
        or not _hash(reference["receiptId"], prefixed=True)
        or not _hash(reference["snapshotId"])
    ):
        raise ValueError("invalid Figure snapshot reference")
    detached = dict(reference)
    if "executionOwner" in reference:
        detached["executionOwner"] = _execution_owner(reference["executionOwner"])
    return detached


def validate_origin(origin, *, source_id: str | None = None) -> dict:
    """Validate historical editing input without granting current execution.

    The original ordered patches are retained, including last-wins duplicates.
    Their canonical hash binds them to the full immutable snapshot reference;
    a hash alone cannot supply a missing baseline list.
    """
    if (
        not isinstance(origin, dict)
        or set(origin) != {"version", "snapshot", "patches"}
        or type(origin["version"]) is not int
        or origin["version"] != 1
        or not isinstance(origin["patches"], list)
    ):
        raise ValueError("invalid Figure origin")
    reference = validate_reference(origin["snapshot"])
    patches = origin["patches"]
    _canonical, dropped = patchspec.canonicalize_with_diagnostics(patches)
    if (
        dropped
        or patchspec.patch_hash(patches) != reference["patchHash"]
        or (source_id is not None and reference["sourceId"] != source_id)
    ):
        raise ValueError("Figure origin and baseline input disagree")
    return {"version": 1, "snapshot": reference, "patches": copy.deepcopy(patches)}


def panel_snapshot_inputs(panel: dict) -> list[tuple[str, dict, list]]:
    """Enumerate explicit output and origin roles using each role's own patches.

    Callers still verify each complete reference against the archive. The role
    identifies the document destination when relocation replaces a reference.
    No current-marker lookup or execution eligibility is implied.
    """
    result = []
    if panel.get("figureSnapshot") is not None:
        result.append(("figureSnapshot", panel["figureSnapshot"], panel.get("overrides") or []))
    if "figureOrigin" in panel:
        origin = validate_origin(panel["figureOrigin"], source_id=panel.get("fileId"))
        result.append(("figureOrigin", origin["snapshot"], origin["patches"]))
    return result


def _read_snapshot(
    path: Path, *, expected: dict | None = None, verified: set[bytes] | None = None
) -> dict:
    payload = _read_payload(path, expected=expected, verified=verified)
    if path.name != _snapshot_id(payload) + ".json":
        raise ValueError("immutable Figure snapshot filename mismatch")
    return payload


def _existing_reference(root: Path, payload: dict) -> dict | None:
    # Legacy current entries do not magically acquire document references.
    try:
        archived = _read_snapshot(
            root / "snapshots" / (_snapshot_id(payload) + ".json"), expected=payload["identity"]
        )
        if any(archived[name] != payload[name] for name in ("pdf_artifact", "svg_artifact")):
            raise ValueError("immutable Figure snapshot artifact mismatch")
        return _snapshot_reference(archived)
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def _blob_path(root: Path, artifact: dict) -> Path:
    return root / "blobs" / (artifact["bytes_sha256"] + "." + artifact["kind"])


def _result(
    root: Path,
    payload: dict,
    pdf: bytes,
    svg: bytes,
    *,
    reference: dict | None = None,
    input_budget: InputStoreBudget | None = None,
) -> dict:
    result = {
        "pdf_path": _blob_path(root, payload["pdf_artifact"]),
        "svg_path": _blob_path(root, payload["svg_artifact"]),
        "pdf_artifact": payload["pdf_artifact"],
        "svg_artifact": payload["svg_artifact"],
        "receipt": payload["receipt"],
        "execution_owner": payload.get("execution_owner"),
        "pdf": pdf,
        "svg": svg,
        "snapshot_ref": reference,
    }
    if "png_redraw" in payload:
        result["png_redraw"] = payload["png_redraw"]
    if "input_archive" in payload:
        result["captured_input_archive"] = _read_inputs(root, payload, input_budget)
    return result


def _read_inputs(root: Path, payload: dict, budget: InputStoreBudget | None) -> InputArchive:
    return svgstore_inputs.read(
        root,
        payload["input_archive"],
        receipt=payload["receipt"],
        execution_owner=payload.get("execution_owner"),
        budget=_input_policy(budget),
    )


def _entries(directory: Path) -> list[Path]:
    entries = []
    with os.scandir(directory) as iterator:
        for item in iterator:
            if len(entries) >= _MAX_DIRECTORY_ENTRIES:
                raise ValueError("Figure snapshot directory is oversized")
            entries.append(Path(item.path))
    return entries


def _source_identity(identity: dict) -> dict:
    return {key: identity[key] for key in ("project", "source_id", "remap_fingerprint")}


def _receipt_key(receipt: dict) -> dict:
    if not isinstance(receipt, dict):
        raise ValueError("a public execution receipt is required")
    result = {
        "receipt_id": receipt.get("receipt_id"),
        "receipt_identity": receipt.get("receipt_identity", receipt.get("public_identity")),
        "generation": receipt.get("generation"),
    }
    if (
        not _hash(result["receipt_id"], prefixed=True)
        or not _hash(result["receipt_identity"], prefixed=True)
        or type(result["generation"]) is not int
        or result["generation"] < 1
    ):
        raise ValueError("invalid Figure receipt identity")
    _validate_receipt(receipt, result)
    return result


def _current_path(root: Path, identity: dict) -> Path:
    return root / "sources" / (_key(_source_identity(identity)) + ".json")


def _read_current(path: Path) -> dict:
    record = json.loads(_read_file(path, MAX_METADATA_BYTES), object_pairs_hook=_unique_object)
    if not isinstance(record, dict) or set(record) != {"payload", "sha256"}:
        raise ValueError("malformed Figure source marker")
    payload = record["payload"]
    if (
        not isinstance(payload, dict)
        or set(payload) != {"version", "identity", "receipt", "updated_at"}
        or type(payload["version"]) is not int
        or payload["version"] != VERSION
        or record["sha256"] != _digest(_json(payload))
    ):
        raise ValueError("invalid Figure source marker")
    identity = payload["identity"]
    if (
        not isinstance(identity, dict)
        or set(identity) != {"project", "source_id", "remap_fingerprint"}
        or not _text(identity["project"])
        or not _text(identity["source_id"])
        or not _text(identity["remap_fingerprint"], empty=True)
        or path.name != _key(identity) + ".json"
    ):
        raise ValueError("invalid Figure source marker identity")
    _receipt_key(payload["receipt"])
    timestamp = payload["updated_at"]
    if (
        type(timestamp) not in (int, float)
        or not 0 <= timestamp <= 1e12
        or not math.isfinite(timestamp)
    ):
        raise ValueError("invalid Figure source marker timestamp")
    return payload


def _set_current(
    root: Path, identity: dict, receipt: dict, *, advance: bool, encoded: bytes | None = None
) -> None:
    path = _current_path(root, identity)
    if path.is_symlink():
        raise ValueError("unsafe Figure source marker")
    wanted = _receipt_key(receipt)
    if not advance and path.exists():
        current = _read_current(path)
        if current["identity"] != _source_identity(identity) or current["receipt"] != wanted:
            raise ValueError("Figure snapshot belongs to an inactive execution")
    payload = {
        "version": VERSION,
        "identity": _source_identity(identity),
        "receipt": wanted,
        "updated_at": time.time(),
    }
    atomicio.write_bytes(
        path, encoded or _json({"payload": payload, "sha256": _digest(_json(payload))}), mode=0o600
    )


def _durable_state(root: Path, *, verified: set[bytes] | None = None) -> tuple[dict, dict, dict]:
    """Read established records without turning a read failure into deletion."""
    markers = {}
    records = {}
    snapshots = {}
    for path in _entries(root / "sources"):
        if _METADATA.fullmatch(path.name):
            markers[path.stem] = (path, _read_current(path))
    for path in _entries(root / "entries"):
        if _METADATA.fullmatch(path.name):
            records[path.stem] = (path, _read_record(path, verified=verified))
    for path in _entries(root / "snapshots"):
        if _METADATA.fullmatch(path.name):
            snapshots[path.stem] = (path, _read_snapshot(path, verified=verified))
    return markers, records, snapshots


def _durable_bytes(
    root: Path,
    markers: dict,
    metadata: list,
    *,
    marker_size,
    record_size,
    incoming=frozenset(),
    lstat=Path.lstat,
) -> int:
    """The one final-state byte measure: metadata plus unique, verified blobs."""
    total = sum(marker_size(key, path) for key, (path, _) in markers.items())
    blobs = {}
    for path, record in metadata:
        total += record_size(path, record)
        for name in ("pdf_artifact", "svg_artifact"):
            artifact = record[name]
            blob = _blob_path(root, artifact)
            if blob.name in blobs and blobs[blob.name] != artifact["size_bytes"]:
                raise ValueError("inconsistent durable Figure blob size")
            blobs[blob.name] = artifact["size_bytes"]
    for name, size in blobs.items():
        try:
            info = lstat(root / "blobs" / name)
        except FileNotFoundError:
            if name in incoming:
                continue
            raise ValueError("missing durable Figure snapshot blob") from None
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise ValueError("unsafe or changed durable Figure snapshot blob")
    return total + sum(blobs.values())


def _durable_admission(
    root: Path,
    identity: dict,
    receipt: dict,
    *,
    advance: bool,
    payload: dict | None = None,
    encoded: bytes | None = None,
    captured_input_archive: InputArchive | None = None,
    input_budget: InputStoreBudget | None = None,
    archive_only: bool = False,
    verified: set[bytes] | None = None,
) -> bytes | None:
    """Preflight the final state; capacity refusal changes no established bytes.

    Valid records are never sacrificed for space. Only obsolete generations
    and blobs no longer referenced by the final state may be reclaimed.
    """
    markers, records, snapshots = _durable_state(root, verified=verified)
    established_payloads = [record for _, record in (*records.values(), *snapshots.values())]
    group = _key(_source_identity(identity))
    wanted = _receipt_key(receipt)
    marker_bytes = None
    if not archive_only:
        previous = markers.get(group)
        if previous is not None and not advance and previous[1]["receipt"] != wanted:
            raise ValueError("Figure snapshot belongs to an inactive execution")
        marker = {
            "version": VERSION,
            "identity": _source_identity(identity),
            "receipt": wanted,
            "updated_at": time.time(),
        }
        marker_bytes = _json({"payload": marker, "sha256": _digest(_json(marker))})
        markers[group] = (_current_path(root, identity), marker)
    kept = {}
    for key, (path, record) in records.items():
        owner = markers.get(_key(_source_identity(record["identity"])))
        if owner is None:
            raise ValueError("durable Figure snapshot has no source marker")
        if archive_only or owner[1]["receipt"] == _receipt_key(record["receipt"]):
            kept[key] = (path, record)
    if payload is not None:
        if not archive_only:
            kept[_key(identity)] = (root / "entries" / (_key(identity) + ".json"), payload)
        snapshot = _snapshot_id(payload)
        snapshots.setdefault(snapshot, (root / "snapshots" / (snapshot + ".json"), payload))
    if len(markers) > MAX_SOURCES or len(kept) + len(snapshots) > MAX_SNAPSHOTS:
        raise SnapshotBudgetExceeded("durable Figure snapshot budget exceeded")
    incoming = (
        {_blob_path(root, payload[name]).name for name in ("pdf_artifact", "svg_artifact")}
        if payload is not None
        else set()
    )
    total = _durable_bytes(
        root,
        markers,
        [*kept.values(), *snapshots.values()],
        marker_size=lambda key, path: (
            len(marker_bytes) if key == group and not archive_only else path.lstat().st_size
        ),
        record_size=lambda path, record: (
            len(encoded) if record is payload else path.lstat().st_size
        ),
        incoming=incoming,
    )
    if total > MAX_TOTAL_BYTES:
        raise SnapshotBudgetExceeded("durable Figure snapshot budget exceeded")
    final_payloads = [record for _, record in (*kept.values(), *snapshots.values())]
    try:
        (root / svgstore_inputs.DIRNAME).lstat()
        has_input_tree = True
    except FileNotFoundError:
        has_input_tree = False
    if has_input_tree or any("input_archive" in record for record in final_payloads):
        budget = _input_policy(input_budget)
        # The original guard excludes a live publisher. Reap only this writer's
        # closed temporary namespace, then reclaim verified unreferenced crash
        # orphans before applying the final-state capacity policy.
        svgstore_inputs.recover(root, budget=budget)
        svgstore_inputs.cleanup(root, established_payloads, budget=budget)
        svgstore_inputs.admit(
            root,
            final_payloads,
            incoming=captured_input_archive,
            budget=budget,
        )
    return marker_bytes


def _durable_cleanup(
    root: Path,
    *,
    input_budget: InputStoreBudget | None = None,
    archive_only: bool = False,
    verified: set[bytes] | None = None,
) -> None:
    markers, records, snapshots = _durable_state(root, verified=verified)
    referenced = {
        _blob_path(root, record[name]).name
        for _, record in snapshots.values()
        for name in ("pdf_artifact", "svg_artifact")
    }
    input_payloads = [record for _, record in snapshots.values()]
    for path, record in records.values():
        owner = markers.get(_key(_source_identity(record["identity"])))
        if owner is None:
            # An unreadable or absent authority is not permission to erase an
            # established portable export. Fail closed and retain its bytes.
            raise ValueError("durable Figure snapshot has no source marker")
        if not archive_only and owner[1]["receipt"] != _receipt_key(record["receipt"]):
            path.unlink()
        else:
            input_payloads.append(record)
            referenced.update(
                _blob_path(root, record[name]).name for name in ("pdf_artifact", "svg_artifact")
            )
    for path in _entries(root / "blobs"):
        if _BLOB.fullmatch(path.name) and path.name not in referenced:
            path.unlink(missing_ok=True)
    with contextlib.suppress(OSError):  # 旁存的文字版跟着轮廓版走；清不掉不算清理失败
        svgtextstore.prune(root)
    for directory in (root / "entries", root / "blobs", root / "sources", root / "snapshots"):
        if archive_only and directory.name in {"entries", "sources"}:
            continue
        for path in _entries(directory):
            if _TEMP.fullmatch(path.name):
                path.unlink(missing_ok=True)
    if any("input_archive" in record for record in input_payloads):
        svgstore_inputs.cleanup(root, input_payloads, budget=_input_policy(input_budget))


def reclaim(storage_root: Path, *, referenced, incoming_bytes: int) -> int:
    """Make room in a full durable project store by dropping unreferenced variants.

    A variant is one exported Figure pair: its current entry and immutable
    archive share blobs, so they are reclaimed together. Kept unconditionally:
    variants ``referenced(snapshot_id)`` reports (the caller scans every saved
    document, version and pending body), each source's newest variant,
    anything newer than ``RECLAIM_GRACE_SECONDS`` and input-capture (v2)
    records. Oldest candidates go first until the store is back under half of
    its budgets. If even every candidate would not make room for the incoming
    pair, nothing is removed. Returns the number of variants removed.
    """
    if type(incoming_bytes) is not int or incoming_bytes < 0:
        raise ValueError("invalid incoming Figure snapshot size")
    root = _root(create=False, storage_root=storage_root)
    with _guard(root):
        markers, records, snapshots = _durable_state(root)
        variants: dict[str, list] = {}
        for path, record in (*records.values(), *snapshots.values()):
            variants.setdefault(_snapshot_id(record), []).append((path, record))
        created = {
            sid: max(record["created_at"] for _, record in items) for sid, items in variants.items()
        }
        newest = {}
        for sid, items in variants.items():
            group = _key(_source_identity(items[0][1]["identity"]))
            if group not in newest or created[sid] > created[newest[group]]:
                newest[group] = sid
        now = time.time()
        candidates = sorted(
            (created[sid], sid)
            for sid, items in variants.items()
            if sid not in newest.values()
            and now - created[sid] >= RECLAIM_GRACE_SECONDS
            and all(
                record["version"] == VERSION and "input_archive" not in record
                for _, record in items
            )
            and not referenced(sid)
        )
        sizes: dict[Path, os.stat_result] = {}

        def lstat(path: Path) -> os.stat_result:
            if path not in sizes:
                sizes[path] = path.lstat()
            return sizes[path]

        def usage(removed: set) -> tuple[int, int]:
            metadata = [
                item for sid, items in variants.items() if sid not in removed for item in items
            ]
            total = _durable_bytes(
                root,
                markers,
                metadata,
                marker_size=lambda key, path: lstat(path).st_size,
                record_size=lambda path, record: lstat(path).st_size,
                lstat=lstat,
            )
            return len(metadata) + 2, total + incoming_bytes + incoming_metadata

        # The incoming pair writes an entry and an archive about as large as ours.
        incoming_metadata = 2 * max(
            (lstat(path).st_size for items in variants.values() for path, _ in items),
            default=0,
        )
        removed: set[str] = set()
        for _, sid in candidates:
            count, total = usage(removed)
            if count <= MAX_SNAPSHOTS // 2 and total <= MAX_TOTAL_BYTES // 2:
                break
            removed.add(sid)
        count, total = usage(removed)
        if not removed or count > MAX_SNAPSHOTS or total > MAX_TOTAL_BYTES:
            return 0
        touched = 0  # variants with at least one file removed
        try:
            for sid in sorted(removed, key=lambda sid: created[sid]):
                # Current entry first: an interrupted reclaim leaves an archive
                # (still a valid historical version), never a current entry
                # without the archive its ownership scan requires.
                for number, (path, _) in enumerate(
                    sorted(variants[sid], key=lambda item: item[0].parent.name)
                ):
                    path.unlink(missing_ok=True)
                    if number == 0:
                        touched += 1
        except OSError:
            # E.g. a Windows sharing violation part-way through. Every chosen
            # variant was reclaimable; report what is already gone, never 0.
            if not touched:
                raise
        with contextlib.suppress(OSError, ValueError):
            # Orphan blobs left by a failure here are collected by the next save.
            _durable_cleanup(root)
        return touched


@contextlib.contextmanager
def _published_inputs(root, archive, *, input_budget):
    """Publish inputs first, retaining anything an immutable record commits.

    The original store commits archives independently of current entries. A
    later entry failure must never roll back inputs already named by an archive.
    All calls, including cleanup, hold the original store guard.
    """
    if archive is None:
        yield
        return
    budget = _input_policy(input_budget)
    created = svgstore_inputs.publish(root, archive, budget=budget)
    try:
        yield
    except BaseException as failure:
        if created:
            try:
                _, records, snapshots = _durable_state(root)
                payloads = [record for _, record in (*records.values(), *snapshots.values())]
                svgstore_inputs.cleanup(root, payloads, budget=budget, created=created)
            except (OSError, ValueError, TypeError, RecursionError) as cleanup_failure:
                raise failure from cleanup_failure
        raise


def _prune(
    root: Path, *, protected: str = "", protected_source: str = "", reserve: int = 0
) -> None:
    now = time.time()
    # Holding the store lock proves no writer owns these interrupted writes.
    for directory in (root / "entries", root / "blobs", root / "sources"):
        for path in _entries(directory):
            if _TEMP.fullmatch(path.name):
                path.unlink(missing_ok=True)
    current = {}
    for path in _entries(root / "sources"):
        if not _METADATA.fullmatch(path.name):
            continue
        try:
            marker = _read_current(path)
            if not -60 <= now - marker["updated_at"] <= MAX_AGE_SECONDS:
                raise ValueError("expired Figure source marker")
        except (OSError, ValueError, TypeError, RecursionError):
            path.unlink(missing_ok=True)
            continue
        current[path.stem] = (path, marker)
    records = []
    for path in _entries(root / "entries"):
        if not _METADATA.fullmatch(path.name):
            continue
        try:
            payload = _read_record(path)
            group = _key(_source_identity(payload["identity"]))
            if (
                not -60 <= now - payload["created_at"] <= MAX_AGE_SECONDS
                or group not in current
                or current[group][1]["receipt"] != _receipt_key(payload["receipt"])
            ):
                raise ValueError("inactive or expired Figure snapshot")
        except (OSError, ValueError, TypeError, RecursionError):
            path.unlink(missing_ok=True)
            continue
        records.append((path, payload))
    records.sort(key=lambda entry: entry[1]["created_at"])

    def collect() -> int:
        referenced = {
            _blob_path(root, payload[name]).name
            for _, payload in records
            for name in ("pdf_artifact", "svg_artifact")
        }
        total = sum(path.lstat().st_size for path, _ in records)
        total += sum(path.lstat().st_size for path, _ in current.values())
        for path in _entries(root / "blobs"):
            if not _BLOB.fullmatch(path.name):
                continue
            info = path.lstat()
            if path.name not in referenced or not stat.S_ISREG(info.st_mode):
                path.unlink(missing_ok=True)
            else:
                total += info.st_size
        return total

    total = collect()
    new_entry = bool(reserve) and not any(path.stem == protected for path, _ in records)
    while (
        total + reserve > MAX_TOTAL_BYTES
        or len(records) + new_entry > MAX_SNAPSHOTS
        or len(current) > MAX_SOURCES
    ):
        candidate = next((i for i, (path, _) in enumerate(records) if path.stem != protected), None)
        if candidate is not None and len(current) <= MAX_SOURCES:
            path, _ = records.pop(candidate)
            path.unlink()
        else:
            groups = sorted(current, key=lambda key: current[key][1]["updated_at"])
            group = next((key for key in groups if key != protected_source), None)
            if group is None:
                raise ValueError("Figure snapshot cache budget exceeded")
            current.pop(group)[0].unlink()
            kept = []
            for path, payload in records:
                if _key(_source_identity(payload["identity"])) == group:
                    path.unlink()
                else:
                    kept.append((path, payload))
            records[:] = kept
        total = collect()


def activate(
    project_root,
    source_id: str,
    receipt: dict,
    *,
    remap_fingerprint: str = "",
    storage_root: Path | None = None,
    input_budget: InputStoreBudget | None = None,
) -> None:
    """Admit an explicit new run before attempting its snapshot capture.

    This revokes all older current patch/static lookups, including when new
    capture fails. Explicit immutable document references remain readable.
    Ordinary late exports cannot reactivate a superseded generation.
    Generations are scoped to a worker, so comparison uses the whole receipt
    identity and never assumes generation numbers are globally monotonic.
    """
    identity = _identity(
        project_root,
        source_id,
        "sha256:" + "0" * 64,
        None,
        remap_fingerprint,
        portable=storage_root is not None,
    )
    _receipt_key(receipt)
    root = _root(create=True, storage_root=storage_root)
    with _guard(root):
        verified: set[bytes] = set()
        marker = (
            _durable_admission(
                root, identity, receipt, advance=True, input_budget=input_budget, verified=verified
            )
            if storage_root is not None
            else None
        )
        _set_current(root, identity, receipt, advance=True, encoded=marker)
        if storage_root is not None:
            _durable_cleanup(root, input_budget=input_budget, verified=verified)
        else:
            _prune(root, protected_source=_key(_source_identity(identity)))


def save(
    project_root,
    source_id: str,
    patch_hash: str,
    *,
    pdf: bytes,
    svg: bytes,
    artifact: dict,
    receipt: dict,
    execution_owner: dict | None = None,
    static_sha256: str | None = None,
    remap_fingerprint: str = "",
    activate: bool = False,
    storage_root: Path | None = None,
    captured_input_archive: InputArchive | None = None,
    input_budget: InputStoreBudget | None = None,
    archive_only: bool = False,
    png_redraw: dict | None = None,
) -> dict:
    """Persist an already validated same-Figure pair; invalid input raises ValueError.

    ``static_sha256`` is an explicit, caller-validated binding, never inferred
    from a matching filename. The execution artifact still keeps the exact
    lookup source ID, patch, generation and receipt identity. ``storage_root``
    is a project-contained directory validated by the application, never an
    arbitrary request path. Durable additions fail before changing established
    records when their final state would exceed the storage budget.
    ``png_redraw`` binds a reviewed script reconstruction to its original
    PNG. It is not evidence that this pair reproduces the original pixels.
    ``execution_owner`` is optional, explicit script/run-configuration provenance
    bound to this receipt; it cannot include a launch spec or raw arguments.
    ``captured_input_archive`` is an optional private, capture-verified input
    closure, accepted only for durable project stores. Its canonical graph and
    the actual copied resource streams are checked before metadata publication.
    This emits metadata v2 and binds the input descriptor into the snapshot ID;
    omission preserves v1 records, references and the original render budget.
    ``input_budget`` controls the separate cumulative input quota; None uses
    ``input_store_budget`` only when a capture attachment is actually consumed.
    ``archive_only`` explicitly publishes durable historical versions without
    writing current entries or source markers. It cannot activate a run and
    keeps every established current record in the final-state capacity budget.
    """
    if type(archive_only) is not bool:
        raise ValueError("invalid Figure archive-only mode")
    if archive_only and (storage_root is None or activate):
        raise ValueError("archive-only Figure publication requires durable nonactivating storage")
    if captured_input_archive is not None and storage_root is None:
        raise ValueError("captured inputs require a durable Figure storage root")
    identity = _identity(
        project_root,
        source_id,
        patch_hash,
        static_sha256,
        remap_fingerprint,
        portable=storage_root is not None,
    )
    for data, limit in ((pdf, MAX_PDF_BYTES), (svg, MAX_SVG_BYTES)):
        if not isinstance(data, bytes) or not 0 < len(data) <= limit:
            raise ValueError("empty or oversized Figure snapshot bytes")
    pdf_artifact = _artifact(artifact, identity, "pdf")
    if pdf_artifact["bytes_sha256"] != _digest(pdf) or pdf_artifact["size_bytes"] != len(pdf):
        raise ValueError("Figure PDF bytes do not match its source artifact")
    svg_artifact = {
        **pdf_artifact,
        "kind": "svg",
        "bytes_sha256": _digest(svg),
        "size_bytes": len(svg),
    }
    payload = {
        "version": VERSION,
        "identity": identity,
        "created_at": time.time(),
        "pdf_artifact": pdf_artifact,
        "svg_artifact": svg_artifact,
        "receipt": receipt,
    }
    if execution_owner is not None:
        payload["execution_owner"] = _execution_owner(execution_owner)
    if png_redraw is not None:
        payload["png_redraw"] = png_redraw
    if captured_input_archive is not None:
        payload["input_archive"] = svgstore_inputs.descriptor(
            captured_input_archive,
            receipt=receipt,
            execution_owner=payload.get("execution_owner"),
            budget=_input_policy(input_budget),
        )
        payload["version"] = CAPTURE_METADATA_VERSION
    encoded = _json({"payload": payload, "sha256": _digest(_json(payload))})
    if len(encoded) > MAX_METADATA_BYTES:
        raise ValueError("oversized Figure snapshot metadata")
    # Detach the caller's mutable receipt and validate exactly what will persist.
    payload = _validate_record(json.loads(encoded), expected=identity)
    root = _root(create=True, storage_root=storage_root)
    key = _key(identity)
    with _guard(root):
        target = root / "entries" / (key + ".json")
        if any(
            path.is_symlink()
            for path in (target, _blob_path(root, pdf_artifact), _blob_path(root, svg_artifact))
        ):
            raise ValueError("unsafe Figure snapshot file")
        snapshot_path = None
        if storage_root is not None:
            snapshot_path = root / "snapshots" / (_snapshot_id(payload) + ".json")
            if snapshot_path.exists() or snapshot_path.is_symlink():
                # Existing immutable bytes win, including their original
                # timestamp/provenance. Never rewrite a previously issued ref.
                payload = _read_snapshot(snapshot_path, expected=identity)
                encoded = _json({"payload": payload, "sha256": _digest(_json(payload))})
        verified: set[bytes] = set()
        marker = (
            _durable_admission(
                root,
                identity,
                payload["receipt"],
                verified=verified,
                advance=activate,
                payload=payload,
                encoded=encoded,
                captured_input_archive=captured_input_archive,
                input_budget=input_budget,
                **({"archive_only": True} if archive_only else {}),
            )
            if storage_root is not None
            else None
        )
        with _published_inputs(root, captured_input_archive, input_budget=input_budget):
            if not archive_only:
                _set_current(root, identity, payload["receipt"], advance=activate, encoded=marker)
            group = _key(_source_identity(identity))
            if storage_root is None:
                _prune(
                    root,
                    protected=key,
                    protected_source=group,
                    reserve=len(pdf) + len(svg) + len(encoded),
                )
            for name, data in (("pdf_artifact", pdf), ("svg_artifact", svg)):
                path = _blob_path(root, payload[name])
                if path.exists() or path.is_symlink():
                    if _read_file(path, len(data)) != data:
                        raise ValueError("corrupt immutable Figure snapshot blob")
                else:
                    atomicio.write_bytes(path, data, mode=0o600)
            if snapshot_path is not None and not snapshot_path.exists():
                # The archive is independently committed only after both immutable
                # blobs. A later current-entry failure cannot destroy this version.
                atomicio.write_bytes(snapshot_path, encoded, mode=0o600)
            if not archive_only:
                target = root / "entries" / (key + ".json")
                if target.is_symlink():
                    raise ValueError("unsafe Figure snapshot metadata")
                atomicio.write_bytes(target, encoded, mode=0o600)
            if storage_root is not None:
                _durable_cleanup(
                    root,
                    verified=verified,
                    input_budget=input_budget,
                    **({"archive_only": True} if archive_only else {}),
                )
            else:
                _prune(root, protected=key, protected_source=group)
            return _result(
                root,
                payload,
                pdf,
                svg,
                reference=_snapshot_reference(payload) if storage_root is not None else None,
                input_budget=input_budget,
            )


def load(
    project_root,
    source_id: str,
    patch_hash: str,
    *,
    static_sha256: str | None = None,
    remap_fingerprint: str = "",
    storage_root: Path | None = None,
    input_budget: InputStoreBudget | None = None,
) -> dict | None:
    """Read only the exact admitted snapshot, freezing bytes before eviction can run.

    Missing, malformed, oversized, changed or unsafe records are a miss.
    Expiry applies only to the default local cache, never project-owned assets. No fallback search, source execution or source-file read occurs.
    """
    try:
        identity = _identity(
            project_root,
            source_id,
            patch_hash,
            static_sha256,
            remap_fingerprint,
            portable=storage_root is not None,
        )
        root = _root(create=False, storage_root=storage_root)
        with _guard(root):
            payload = _read_record(root / "entries" / (_key(identity) + ".json"), expected=identity)
            marker = _read_current(_current_path(root, identity))
            if (
                marker["identity"] != _source_identity(identity)
                or marker["receipt"] != _receipt_key(payload["receipt"])
                or (
                    storage_root is None
                    and not -60 <= time.time() - marker["updated_at"] <= MAX_AGE_SECONDS
                )
            ):
                return None
            age = time.time() - payload["created_at"]
            if storage_root is None and not -60 <= age <= MAX_AGE_SECONDS:
                return None
            data = []
            for name, limit in (("pdf_artifact", MAX_PDF_BYTES), ("svg_artifact", MAX_SVG_BYTES)):
                artifact = payload[name]
                blob = _read_file(_blob_path(root, artifact), limit)
                if len(blob) != artifact["size_bytes"] or _digest(blob) != artifact["bytes_sha256"]:
                    return None
                data.append(blob)
            return _result(
                root,
                payload,
                *data,
                reference=_existing_reference(root, payload) if storage_root is not None else None,
                input_budget=input_budget,
            )
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def load_snapshot(
    project_root,
    reference,
    *,
    source_id: str,
    patch_hash: str,
    static_sha256: str | None = None,
    remap_fingerprint: str = "",
    storage_root: Path | None = None,
    input_budget: InputStoreBudget | None = None,
) -> dict | None:
    """Read an explicit immutable project version, independent of current runs.

    Only durable project stores issue references. No mutable current marker,
    cache TTL, file discovery or execution participates. Reads take no write
    lock: archived metadata and its blobs are immutable and never evicted, so
    bounded checked reads also work on an entirely read-only project copy.
    """
    if storage_root is None:
        return None
    try:
        reference = validate_reference(reference)
        if reference["sourceId"] != source_id or reference["patchHash"] != patch_hash:
            return None
        identity = _identity(
            project_root, source_id, patch_hash, static_sha256, remap_fingerprint, portable=True
        )
        root = _root(create=False, storage_root=storage_root, archived=True)
        payload = _read_snapshot(
            root / "snapshots" / (reference["snapshotId"] + ".json"), expected=identity
        )
        expected_reference = _snapshot_reference(payload)
        if any(value != expected_reference.get(key) for key, value in reference.items()):
            return None
        data = []
        for name, limit in (("pdf_artifact", MAX_PDF_BYTES), ("svg_artifact", MAX_SVG_BYTES)):
            artifact = payload[name]
            blob = _read_file(_blob_path(root, artifact), limit)
            if len(blob) != artifact["size_bytes"] or _digest(blob) != artifact["bytes_sha256"]:
                return None
            data.append(blob)
        return _result(
            root, payload, *data, reference=expected_reference, input_budget=input_budget
        )
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def inspect_portable_snapshot(
    reference, *, storage_root: Path, input_budget: InputStoreBudget | None = None
) -> dict:
    """Freeze checked archive facts, without granting current execution authority.

    The complete reference (including an archived owner) must match a portable
    record and both content-addressed blobs. Its static hash and remap identity
    are archive facts, not claims about files or configuration on this machine.
    No current marker, cache age, write lock, source discovery or execution is
    consulted. Malformed archives raise ValueError; unavailable files raise
    OSError. Returned dictionaries and bytes are detached from the input/store.
    """
    if storage_root is None:
        raise ValueError("portable Figure snapshot inspection requires a storage root")
    reference = validate_reference(reference)
    root = _root(create=False, storage_root=storage_root, archived=True)
    try:
        payload = _read_snapshot(root / "snapshots" / (reference["snapshotId"] + ".json"))
    except (TypeError, RecursionError) as exc:
        raise ValueError("malformed Figure snapshot metadata") from exc
    if payload["identity"]["project"] != ".":
        raise ValueError("Figure snapshot archive is not portable")
    expected_reference = _snapshot_reference(payload)
    if reference != expected_reference:
        raise ValueError("Figure snapshot reference mismatch")
    data = []
    for name, limit in (("pdf_artifact", MAX_PDF_BYTES), ("svg_artifact", MAX_SVG_BYTES)):
        artifact = payload[name]
        blob = _read_file(_blob_path(root, artifact), limit)
        if len(blob) != artifact["size_bytes"] or _digest(blob) != artifact["bytes_sha256"]:
            raise ValueError("Figure snapshot blob does not match its source artifact")
        data.append(blob)
    result = _result(root, payload, *data, reference=expected_reference, input_budget=input_budget)
    inspected = {
        "reference": result["snapshot_ref"],
        "identity": payload["identity"],
        "receipt": result["receipt"],
        "pdf_artifact": result["pdf_artifact"],
        "svg_artifact": result["svg_artifact"],
        "pdf": result["pdf"],
        "svg": result["svg"],
        "execution_owner": result["execution_owner"],
    }
    if "captured_input_archive" in result:
        inspected["captured_input_archive"] = result["captured_input_archive"]
    if "png_redraw" in result:
        inspected["png_redraw"] = result["png_redraw"]
    return inspected


def load_document_snapshot(
    project_root,
    reference,
    *,
    source_id: str,
    patch_hash: str,
    remap_fingerprint: str = "",
    storage_root: Path | None = None,
    input_budget: InputStoreBudget | None = None,
    include_identity: bool = False,
) -> dict | None:
    """Read the exact document version, not a claim about the current static file.

    The complete reference selects its immutable static binding. Source, patch
    and the caller's actual remap identity must still match; all pair/input
    bytes are checked by the original historical inspector. Current execution
    authorization remains the application's responsibility.
    """
    if storage_root is None or type(include_identity) is not bool:
        return None
    try:
        record = inspect_portable_snapshot(
            reference, storage_root=storage_root, input_budget=input_budget
        )
        identity = _identity(
            project_root,
            source_id,
            patch_hash,
            record["identity"]["static_sha256"],
            remap_fingerprint,
            portable=True,
        )
        if record["identity"] != identity:
            return None
        root = _root(create=False, storage_root=storage_root, archived=True)
        result = _result(root, record, record["pdf"], record["svg"], reference=record["reference"])
        if "captured_input_archive" in record:
            result["captured_input_archive"] = record["captured_input_archive"]
        if include_identity:
            result["snapshot_identity"] = dict(record["identity"])
        return result
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def load_input_archive(
    reference, *, storage_root: Path, input_budget: InputStoreBudget | None = None
) -> InputArchive | None:
    """Read historical inputs only; never consult sources or grant execution.

    The entire issued reference must match its immutable portable metadata.
    Returned resource paths are checked at read time, not leases for a later
    copy: each consumer must rehash its actual stream at the next boundary.
    """
    if storage_root is None:
        return None
    try:
        reference = validate_reference(reference)
        root = _root(create=False, storage_root=storage_root, archived=True)
        payload = _read_snapshot(root / "snapshots" / (reference["snapshotId"] + ".json"))
        if (
            payload["identity"]["project"] != "."
            or reference != _snapshot_reference(payload)
            or "input_archive" not in payload
        ):
            return None
        return _read_inputs(root, payload, input_budget)
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def _portable_inventory(root: Path, *, input_budget: InputStoreBudget | None = None) -> dict:
    """Census the closed portable tree before any metadata/blob is consumed."""

    def checked_stat(path):
        info = path.lstat()
        if getattr(info, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise ValueError("unsafe portable Figure snapshot member")
        return info

    if not stat.S_ISDIR(checked_stat(root).st_mode):
        raise ValueError("unsafe portable Figure snapshot directory")
    members = {}
    for directory in _entries(root):
        info = checked_stat(directory)
        if directory.name == ".lock":
            if not stat.S_ISREG(info.st_mode) or not 0 <= info.st_size <= MAX_METADATA_BYTES:
                raise ValueError("unsafe or oversized Figure snapshot lock")
            members[".lock"] = (directory, info)
            continue
        if directory.name == svgstore_inputs.DIRNAME:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("unsafe portable Figure input directory")
            members.update(svgstore_inputs.inventory(root, budget=_input_policy(input_budget)))
            continue
        if directory.name not in {"entries", "snapshots", "sources", "blobs"}:
            raise ValueError("unknown portable Figure snapshot member")
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("unsafe portable Figure snapshot directory")
        for path in _entries(directory):
            pattern = _BLOB if directory.name == "blobs" else _METADATA
            if not pattern.fullmatch(path.name):
                raise ValueError("unknown portable Figure snapshot member")
            info = checked_stat(path)
            limit = MAX_METADATA_BYTES
            if directory.name == "blobs":
                limit = MAX_PDF_BYTES if path.suffix == ".pdf" else MAX_SVG_BYTES
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
                raise ValueError("unsafe or oversized portable Figure snapshot member")
            members[directory.name + "/" + path.name] = (path, info)
    return members


def inspect_portable_store(
    *, storage_root: Path, input_budget: InputStoreBudget | None = None
) -> dict:
    """Check every portable store member, returning metadata and a byte census.

    This is archive integrity, never current execution authority. Historical
    archives need no marker; a marker without a matching capture is a valid
    revocation. Entries must match their marker's receipt and immutable archive.
    Unreferenced blobs are also checked and included, since interrupted saves
    can leave them until the next successful cleanup. Each unique blob is read
    once and released; no PDF/SVG bytes or filesystem paths are returned.

    ``members`` lists relative files; ``entries`` and ``sources`` retain their
    complete payloads; each ``snapshots`` value includes its original ``payload``
    and complete ``reference``, plus the same identity/receipt/artifact/owner
    projections as single-snapshot inspection. ``blobs`` records kind/size/SHA.
    ``total_bytes`` counts all metadata
    and render blobs against the existing render-store quota. If typed input
    members are present, ``inputs`` separately describes every input graph and
    content-addressed blob and their total bytes. Those bytes use the explicit
    input policy, not the old render or directory limits. Optional advisory lock bytes
    are separately bounded by MAX_METADATA_BYTES, as the store quota excludes
    its lock. No lock is taken/created, and no expiry or machine remap is used.
    """
    if storage_root is None:
        raise ValueError("portable Figure store inspection requires a storage root")
    root = _root(create=False, storage_root=storage_root, archived=True)
    members = _portable_inventory(root, input_budget=input_budget)
    names = {
        directory: []
        for directory in ("entries", "snapshots", "sources", "blobs", svgstore_inputs.DIRNAME)
    }
    for name in members:
        if name != ".lock":
            names[name.split("/", 1)[0]].append(name)
    total = sum(
        info.st_size
        for name, (_, info) in members.items()
        if name != ".lock" and not name.startswith(svgstore_inputs.DIRNAME + "/")
    )
    if (
        len(names["entries"]) + len(names["snapshots"]) > MAX_SNAPSHOTS
        or len(names["sources"]) > MAX_SOURCES
        or total > MAX_TOTAL_BYTES
    ):
        raise ValueError("durable Figure snapshot budget exceeded")
    records = {}
    archives = {}
    markers = {}
    try:
        for directory, reader, target in (
            ("entries", _read_record, records),
            ("snapshots", _read_snapshot, archives),
            ("sources", _read_current, markers),
        ):
            for name in sorted(names[directory]):
                path = members[name][0]
                payload = reader(path)
                if payload["identity"]["project"] != ".":
                    raise ValueError("Figure snapshot archive is not portable")
                target[path.stem] = payload
    except (TypeError, RecursionError) as exc:
        raise ValueError("malformed Figure snapshot metadata") from exc
    for record in records.values():
        marker = markers.get(_key(_source_identity(record["identity"])))
        if marker is None or marker["receipt"] != _receipt_key(record["receipt"]):
            raise ValueError("portable Figure entry has no matching source marker")
        archived = archives.get(_snapshot_id(record))
        if archived is None or _json(archived) != _json(record):
            raise ValueError("portable Figure entry has no matching immutable archive")
    expected_blobs = {}
    for record in (*records.values(), *archives.values()):
        for name in ("pdf_artifact", "svg_artifact"):
            artifact = record[name]
            filename = _blob_path(root, artifact).name
            if filename in expected_blobs and expected_blobs[filename] != artifact["size_bytes"]:
                raise ValueError("inconsistent durable Figure blob size")
            expected_blobs[filename] = artifact["size_bytes"]
    if any("blobs/" + name not in members for name in expected_blobs):
        raise ValueError("missing durable Figure snapshot blob")
    inputs = None
    if names[svgstore_inputs.DIRNAME] or any(
        "input_archive" in record for record in (*records.values(), *archives.values())
    ):
        inspected_inputs = svgstore_inputs.inspect(
            root,
            [*records.values(), *archives.values()],
            budget=_input_policy(input_budget),
        )
        inputs = {
            "graphs": {
                revision: {**row["descriptor"], "graph": row["graph"]}
                for revision, row in inspected_inputs["graphs"].items()
            },
            "blobs": inspected_inputs["blobs"],
            "total_bytes": inspected_inputs["graph_bytes"] + inspected_inputs["blob_bytes"],
        }
    blobs = {}
    for name in sorted(names["blobs"]):
        path, info = members[name]
        kind = path.suffix[1:]
        blob = _read_file(path, MAX_PDF_BYTES if kind == "pdf" else MAX_SVG_BYTES)
        if (
            len(blob) != info.st_size
            or _digest(blob) != path.stem
            or (path.name in expected_blobs and len(blob) != expected_blobs[path.name])
        ):
            raise ValueError("Figure snapshot blob does not match its content address")
        blobs[path.name] = {"bytes_sha256": path.stem, "size_bytes": len(blob), "kind": kind}
        del blob
    if ".lock" in members and members[".lock"][1].st_size:
        _read_file(members[".lock"][0], MAX_METADATA_BYTES)
    final = _portable_inventory(root, input_budget=input_budget)
    if set(final) != set(members) or any(
        not os.path.samestat(before, final[name][1])
        or before.st_size != final[name][1].st_size
        or before.st_mtime_ns != final[name][1].st_mtime_ns
        or before.st_ctime_ns != final[name][1].st_ctime_ns
        for name, (_, before) in members.items()
    ):
        raise ValueError("portable Figure snapshot store changed during inspection")
    result = {
        "members": tuple(sorted(members)),
        "entries": records,
        "sources": markers,
        "snapshots": {
            key: {
                "payload": payload,
                "reference": _snapshot_reference(payload),
                "identity": payload["identity"],
                "receipt": payload["receipt"],
                "pdf_artifact": payload["pdf_artifact"],
                "svg_artifact": payload["svg_artifact"],
                "execution_owner": payload.get("execution_owner"),
            }
            for key, payload in sorted(archives.items())
        },
        "blobs": blobs,
        "total_bytes": total,
    }
    if inputs is not None:
        result["inputs"] = inputs
    return result


def source_records_for_owner(
    project_root,
    script: str,
    run_config: str | None,
    *,
    storage_root: Path | None = None,
) -> list[dict]:
    """List explicit historical ownership evidence, without loading any blobs.

    This is not current execution authority. The caller observes a real new run
    and decides which older receipts to revoke. Legacy ownerless records remain
    readable by explicit reference, but are never attributed by parsing source
    IDs or by guessing static filenames. Different run configurations are exact
    separate owners, including when they once wrote the same static source ID.

    ``current`` requires a matching owner in a current entry and its exact
    source marker's full receipt key. Historical same-name files owned by
    another execution are not promoted to current ownership.

    Reads require no writable lock or source-marker/blob directory. A missing
    store is empty; malformed, changed, unsafe or oversized metadata raises, so
    callers cannot mistake an incomplete scan for proof of no previous outputs.
    """
    owner = _execution_owner({"script": script, "run_config": run_config})
    project = _identity(
        project_root,
        "owner-scan",
        "sha256:" + "0" * 64,
        None,
        "",
        portable=storage_root is not None,
    )["project"]
    try:
        root = _root(create=False, storage_root=storage_root, metadata_only=True)
    except FileNotFoundError:
        return []
    paths = []
    for directory, reader in (("entries", _read_record), ("snapshots", _read_snapshot)):
        path = root / directory
        try:
            _directory(path)
        except FileNotFoundError:
            continue
        paths.extend((item, reader) for item in _entries(path) if _METADATA.fullmatch(item.name))
    if len(paths) > MAX_SNAPSHOTS:
        raise ValueError("Figure ownership metadata budget exceeded")
    total = 0
    records = []
    archives = set()
    current_records = set()
    for path, reader in paths:
        record = reader(path)
        records.append((path, record))
        total += path.lstat().st_size
        if total > MAX_TOTAL_BYTES:
            raise ValueError("Figure ownership metadata budget exceeded")
        if reader is _read_snapshot:
            archives.add(_snapshot_id(record))
        elif record.get("execution_owner") is not None:
            current_records.add(_snapshot_id(record))
    if storage_root is not None and not current_records.issubset(archives):
        raise ValueError("Figure execution ownership archive is missing")
    markers = {}
    found = {}
    now = time.time()
    for path, record in records:
        if record["identity"]["project"] != project or record.get("execution_owner") != owner:
            continue
        result = {"source_id": record["identity"]["source_id"], **_receipt_key(record["receipt"])}
        key = _key(result)
        result["current"] = False
        if _snapshot_id(record) in current_records:
            marker_path = _current_path(root, record["identity"])
            if marker_path not in markers:
                if len(markers) >= MAX_SOURCES:
                    raise ValueError("Figure ownership source budget exceeded")
                try:
                    marker = _read_current(marker_path)
                except FileNotFoundError:
                    marker = None
                if marker is not None:
                    total += marker_path.lstat().st_size
                    if total > MAX_TOTAL_BYTES:
                        raise ValueError("Figure ownership metadata budget exceeded")
                markers[marker_path] = marker
            marker = markers[marker_path]
            result["current"] = bool(
                marker is not None
                and marker["identity"] == _source_identity(record["identity"])
                and marker["receipt"] == _receipt_key(record["receipt"])
                and (
                    storage_root is not None
                    or (
                        -60 <= now - record["created_at"] <= MAX_AGE_SECONDS
                        and -60 <= now - marker["updated_at"] <= MAX_AGE_SECONDS
                    )
                )
            )
        if key not in found or result["current"]:
            found[key] = result
    return sorted(
        found.values(),
        key=lambda item: (
            item["source_id"],
            item["receipt_id"],
            item["receipt_identity"],
            item["generation"],
        ),
    )
