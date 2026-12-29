"""Chart payload adapter over the existing worker pool (ADR 0182)."""

from __future__ import annotations

import contextlib
import contextvars
import copy
import dataclasses
import hashlib
import json
import logging
import math
import time
from pathlib import Path

from . import chartwire, pool

LOG = logging.getLogger("tavotto.engine")

# One save can draw many large pages; the oldest drawings are given up past this.
MAX_REUSED_BYTES = 64 * 1024 * 1024

# Drawings of the current request only: every thread and request starts with none.
_DRAWINGS: contextvars.ContextVar[dict | None] = contextvars.ContextVar("drawings", default=None)


@contextlib.contextmanager
def reuse_drawings(store: dict | None = None):
    """Draw each distinct chart once inside this block, then hand out copies.

    Only the drawing is reused. Callers still read, parse and check their bytes.
    A caller that keeps ``store`` must also draw from the same project folder.
    """
    token = _DRAWINGS.set({} if store is None else store)
    try:
        yield
    finally:
        _DRAWINGS.reset(token)


def _drawing_key(figures_dir, worker, request: bytes) -> bytes:
    """Everything a drawing depends on: what is sent, and which environment draws it."""
    environment = [
        str(figures_dir),
        dataclasses.asdict(pool.pin_of_worker(worker)),
        getattr(worker, "env_overlay_key", ""),
    ]
    head = json.dumps(environment, sort_keys=True, default=str).encode()
    return hashlib.sha256(head + b"\0" + request).digest()


def _remember(drawings: dict, key: bytes, result: dict) -> None:
    """Keep a copy of one drawing, within the byte limit (oldest dropped first)."""
    size = len(json.dumps(result, ensure_ascii=False, default=str).encode())
    drawings.pop(key, None)
    if size > MAX_REUSED_BYTES:
        return
    held = size + sum(kept for kept, _ in list(drawings.values()))
    # A kept store is shared between threads, so another one may drop drawings too.
    for old in list(drawings):
        if held <= MAX_REUSED_BYTES:
            break
        held -= drawings.pop(old, (0,))[0]
    drawings[key] = (size, copy.deepcopy(result))


@pool.chart_recovery_budget()
def run_request(figures_dir: str | Path, payload: dict, *, timeout: float) -> dict:
    """Run one fixed chart operation; retain the existing public result shape."""
    if not isinstance(payload, dict):
        raise pool.WorkerError("Chart request must be an object", code="svg_scaffold_invalid")
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (float, int))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise pool.WorkerError("Invalid chart timeout", code="svg_scaffold_invalid")
    worker = None
    try:
        request = chartwire.json_bytes(payload, chartwire.MAX_REQUEST_BYTES)
        frozen = json.loads(request)
        prepared = frozen.get("prepared") if frozen.get("action") == "pack_eps" else None
        if frozen.get("action") == "pack_eps" and not isinstance(prepared, dict):
            prepared = {}
        worker = pool.acquire_chart(figures_dir)
        drawings, key = _DRAWINGS.get(), None
        # Actions package existing output; only a plain request draws.
        if drawings is not None and "action" not in frozen and not frozen.get("probe"):
            key = _drawing_key(figures_dir, worker, request)
            if (found := drawings.get(key)) is not None:
                return copy.deepcopy(found[1])
        deadline = time.monotonic() + timeout
        try:
            result = worker.chart_request(frozen, timeout)
        except pool.WorkerError as exc:
            # ADR 0182: this task accepts only a bounded data model, never a
            # project script. Keep the original immutable input and deadline.
            if (
                not pool.chart_session_lost(worker, exc)
                or time.monotonic() >= deadline
                or not pool.take_recovery()
            ):
                raise
            pin = pool.pin_of_worker(worker)
            overlay = getattr(worker, "env_overlay_key", "")
            LOG.warning("Chart worker session lost. Reopening once.")
            worker = pool.acquire_chart(figures_dir)
            if not pin.matches_worker(worker) or overlay != getattr(worker, "env_overlay_key", ""):
                raise pool.WorkerError(
                    "Chart environment changed", code=pool.ENVIRONMENT_CHANGED
                ) from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise pool.WorkerError(
                    "Chart deadline expired during recovery", code="worker_timeout"
                ) from exc
            result = worker.chart_request(json.loads(request), remaining)
        # Transport echoes belong to the shared protocol, not the chart contract.
        result = {
            k: v
            for k, v in result.items()
            if k
            not in {
                "protocol_version",
                "request_id",
                "worker_generation",
                "render_revision",
                "canonical_patch_hash",
                "hash_mismatch",
                "worker_patch_hash",
                "timings",
                "generation",
                "session_id",
                "supervisor_protocol_version",
                "queue_wait_ms",
                "total_ms",
            }
        }
        result = chartwire.response(result, frozen.get("probe") is True, prepared=prepared)
        if time.monotonic() > deadline:
            worker.force_kill()
            raise pool.WorkerError("Chart response exceeded the deadline", code="worker_timeout")
        if key is not None and result.get("ok"):
            # Keyed by the environment that drew it, which recovery may have reopened.
            _remember(drawings, _drawing_key(figures_dir, worker, request), result)
        return result
    except chartwire.ChartWireError as exc:
        if worker is not None:
            worker.force_kill()
        error = pool.WorkerError(str(exc), code=exc.code)
        error.extra = exc.extra
        raise error from exc
    except pool.WorkerError as exc:
        if exc.code == "svg_resource_limit" and worker is not None:
            worker.force_kill()
        if exc.extra.get("chart_error") and exc.code != "svg_resource_limit":
            return {"ok": False, "code": exc.code, "error": str(exc)}
        if exc.code == "worker_timeout":
            code = (
                "chart_engine_unavailable"
                if payload.get("probe") is True
                else "svg_scaffold_timeout"
            )
            raise pool.WorkerError(str(exc), code=code) from exc
        raise
