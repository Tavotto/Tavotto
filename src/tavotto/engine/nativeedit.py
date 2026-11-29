"""Desktop delegation for editing one already-captured native Figure.

The local offer file is discovery for MCP. Only the desktop's in-memory
authorization and the matching live Figure barrier can accept a request.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import atomicio, config, executionfact, exportreq, patchspec, pool, session_client

PATH = "/api/native/edit"
TOKEN_HEADER = "X-Tavotto-Native-Edit"
OFFER_SECONDS = 3600
RECONNECT = "native_edit_connection_required"
FORMATS = ("pdf", "svg", "png", "tiff")
_MAX_OFFERS = 32
_MAX_RESPONSE_BYTES = 48 * 1024 * 1024
_MESSAGE = "In Tavotto, allow MCP editing for the active R figure, then open it again."


def _offer_path(project: str, script: str, stem: str) -> Path:
    identity = json.dumps((pool._norm_dir(project), script, stem)).encode()
    return config.data_path(
        "session", "native-edit", hashlib.sha256(identity).hexdigest() + ".json"
    )


@dataclass(frozen=True)
class Grant:
    project: str
    script: str
    stem: str
    session_id: str
    execution_id: str
    snapshot_epoch: int
    token: str = field(repr=False)
    expiration: float


class Grants:
    def __init__(self):
        self._lock = threading.Lock()
        self._active: dict[str, Grant] = {}

    def issue(self, session, stem: str, port: int) -> None:
        # The one stable dispatch check used by native history reads and
        # writeback must also hold for all subsequent delegated reads.
        with session._figure_lock:
            epoch, execution_id = session.snapshot_epoch, session.execution_id
            session._existing_figure_context(execution_id, epoch)
            grant = Grant(
                session.project_root,
                session.target_display,
                stem,
                session.session_id,
                execution_id,
                epoch,
                secrets.token_urlsafe(32),
                time.monotonic() + OFFER_SECONDS,
            )
        path = _offer_path(grant.project, grant.script, grant.stem)
        with self._lock:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomicio.write_bytes(
                path,
                json.dumps(
                    {
                        "port": port,
                        "token": grant.token,
                        "capture_execution": grant.execution_id,
                        "expires": time.time() + OFFER_SECONDS,
                    }
                ).encode(),
                mode=0o600,
            )
            self._active = {
                token: item
                for token, item in self._active.items()
                if item.expiration > time.monotonic()
                and (item.project, item.script, item.stem) != (grant.project, grant.script, stem)
            }
            if len(self._active) >= _MAX_OFFERS:
                self._active.pop(next(iter(self._active)))
            self._active[grant.token] = grant

    def get(self, token: str | None) -> Grant | None:
        if not token or not token.isascii() or len(token) != 43:
            return None
        with self._lock:
            grant = self._active.get(token)
            if (
                grant
                and grant.expiration > time.monotonic()
                and hmac.compare_digest(grant.token, token)
            ):
                return grant
            return None


def unavailable() -> pool.WorkerError:
    return pool.WorkerError(_MESSAGE, code=RECONNECT)


def matches_layout_panel(panel: dict, target: dict) -> bool:
    """Only a normal saved panel with the granted capture's exact output may bind."""
    from .svgstore import validate_reference

    if (
        panel.get("type") != "panel"
        or panel.get("fileId") != target["source_id"]
        or "figureOrigin" in panel
        or panel.get("chart") is not None
    ):
        return False
    try:
        reference = validate_reference(panel.get("figureSnapshot"))
    except ValueError:
        return False
    return (
        reference["sourceId"] == target["source_id"]
        and reference["receiptId"] == target["receipt_id"]
        and reference["patchHash"] == patchspec.patch_hash(panel.get("overrides") or [])
    )


def render(worker, grant: Grant, patches: list) -> dict:
    from .nativeggplot import _write_ggplot_svg

    response = worker.preview_svg_snapshot(
        grant.stem,
        patches,
        expected_execution_id=grant.execution_id,
        expected_snapshot_epoch=grant.snapshot_epoch,
    )
    with tempfile.TemporaryDirectory(dir=worker.export_dir) as scratch:
        svg = _write_ggplot_svg(Path(scratch) / "view.svg", response["svg"])
    return {"manifest": response["manifest"], "svg": svg.decode("utf-8")}


def export(worker, grant: Grant, patches: list, fmt: str, dpi: int, *, include_svg: bool) -> dict:
    from .. import pdfbackend
    from . import artifactinspect

    if fmt not in FORMATS:
        raise pool.WorkerError("The R capture cannot export this format.", code="bad_format")
    if type(dpi) is not int or not exportreq.PPI_MIN <= dpi <= exportreq.PPI_MAX:
        raise pool.WorkerError("Export resolution is out of range.", code="bad_dpi")
    with tempfile.TemporaryDirectory(dir=worker.export_dir) as scratch:
        directory = Path(scratch)
        pdf, svg = directory / "capture.pdf", directory / "capture.svg"
        rendered = worker.export(
            grant.stem,
            patches,
            str(pdf),
            "pdf",
            dpi,
            expected_execution_id=grant.execution_id,
            expected_snapshot_epoch=grant.snapshot_epoch,
            svg_path=str(svg) if include_svg or fmt == "svg" else None,
        )
        artifactinspect.normalize_worker_pdf(pdf)
        if fmt == "svg":
            if not rendered.get("svg"):
                raise pool.WorkerError(
                    "The R capture did not produce SVG.", code="svg_source_unavailable"
                )
            path = svg
        elif fmt in ("png", "tiff"):
            path = directory / f"capture.{fmt}"
            convert = pdfbackend.original_png if fmt == "png" else pdfbackend.original_tiff
            convert(pdf, path, dpi, transparent=False)
        else:
            path = pdf
        response = {"file": base64.b64encode(path.read_bytes()).decode("ascii")}
        if fmt == "pdf" and include_svg and rendered.get("svg"):
            response["svg"] = base64.b64encode(svg.read_bytes()).decode("ascii")
        if rendered.get("svg_error"):
            response["svg_error"] = rendered["svg_error"]
        return response


class Worker:
    """Worker-like view of a captured figure. Release only drops this view."""

    def __init__(self, project: str, script: str, stem: str):
        self._identity = [pool._norm_dir(project), script, stem]
        self._offer = _offer_path(project, script, stem)
        try:
            offer = self._read_offer()
            self._port = offer["port"]
            self._token = offer["token"]
            self._expires = offer["expires"]
            self.capture_execution = offer["capture_execution"]
            if (
                type(self._port) is not int
                or not 1 <= self._port <= 65535
                or not isinstance(self._token, str)
                or len(self._token) != 43
                or not self._token.isascii()
                or not self._within_offer_lifetime()
                or not executionfact.valid_id(self.capture_execution)
            ):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise unavailable() from exc

    def _read_offer(self) -> dict:
        with self._offer.open("rb") as source:
            payload = json.loads(source.read(1024))
        if not isinstance(payload, dict):
            raise ValueError
        return payload

    def _within_offer_lifetime(self) -> bool:
        return type(self._expires) in (int, float) and self._expires > time.time()

    def alive(self) -> bool:
        if not self._within_offer_lifetime():
            return False
        try:
            offer = self._read_offer()
        except (OSError, ValueError):
            return False
        token = offer.get("token")
        return (
            offer.get("port") == self._port
            and isinstance(token, str)
            and token.isascii()
            and hmac.compare_digest(token, self._token)
        )

    def end(self) -> None:
        self._expires = 0

    def _request(self, action: str, patches: list, **kwargs) -> dict:
        if not self.alive():
            raise unavailable()
        try:
            status, raw = session_client.loopback_request(
                self._port,
                PATH,
                timeout=120,
                payload=json.dumps(
                    {
                        "figure": self._identity,
                        "capture_execution": self.capture_execution,
                        "action": action,
                        "patches": patches,
                        **kwargs,
                    }
                ).encode(),
                headers={"Content-Type": "application/json", TOKEN_HEADER: self._token},
                max_bytes=_MAX_RESPONSE_BYTES,
            )
            if status == 401:
                raise unavailable()
            if status == 400 and action == "layout_target" and not raw.startswith(b"{"):
                return {}  # Older desktop supports capture editing without project binding.
            response = json.loads(raw)
            if not isinstance(response, dict):
                raise ValueError
        except (http.client.HTTPException, OSError, ValueError) as exc:
            raise unavailable() from exc
        if status != 200:
            error = pool.WorkerError(
                response.get("error") or "Tavotto could not render this capture.",
                code=response.get("code") or RECONNECT,
            )
            if isinstance(response.get("detail"), dict):
                error.extra = response["detail"]
            raise error
        return response

    def layout_target(self) -> dict:
        return self._request("layout_target", [])

    def write_layout(self, binding: dict, patches: list) -> tuple[str, str]:
        result = self._request(
            "commit_layout",
            patches,
            layout=binding["layout"],
            canvas=binding["canvas_id"],
            panel=binding["panel_id"],
            revision=binding["revision"],
        )
        return result["revision"], result["undo_token"]

    def override(self, stem: str, patches: list, preview_dpi=None, inline_svg=False) -> dict:
        return self._request("render", patches)

    def preview_png(self, stem: str, patches: list, width_px: int, tag: str) -> bytes:
        data = self._request("preview_png", patches, width=width_px)
        try:
            return base64.b64decode("".join(data["png"].split()), validate=True)
        except (KeyError, TypeError, ValueError) as exc:
            raise pool.WorkerError(
                "Tavotto returned an invalid PNG.", code="preview_failed"
            ) from exc

    def export(
        self,
        stem: str,
        patches: list,
        path: str,
        fmt: str,
        dpi: int,
        *,
        svg_path: str | None = None,
    ) -> dict:
        data = self._request(
            "export", patches, format=fmt, dpi=dpi, include_svg=svg_path is not None
        )
        result = {"path": path}
        try:
            atomicio.write_bytes(Path(path), base64.b64decode(data["file"], validate=True))
            if svg_path is not None and data.get("svg"):
                svg = base64.b64decode(data["svg"], validate=True)
                atomicio.write_bytes(Path(svg_path), svg)
                result["svg"] = {
                    "path": svg_path,
                    "sha256": hashlib.sha256(svg).hexdigest(),
                    "size_bytes": len(svg),
                }
            if "svg_error" in data:
                result["svg_error"] = data["svg_error"]
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise pool.WorkerError(
                "Could not save the delegated render.", code="export_failed"
            ) from exc
        return result
