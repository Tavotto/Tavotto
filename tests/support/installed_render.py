"""Extract numeric render timings from the test's own, single-figure desktop session."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

_BUILD_PHASES = ("build_prepare_ms", "build_capture_ms", "build_instrument_ms", "build_record_ms")
_STAGES = (
    *_BUILD_PHASES,
    "script_exec_ms",
    "script_build_ms",
    "server_ms",
    "worker_get_ms",
    "probe_facts_ms",
    "env_decide_ms",
    "resolve_python_ms",
    "handshake_ms",
    "preloaded_handshake_ms",
    "manifest_ms",
    "canvas_draw_ms",
)


class _ModuleEntry(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type") == "module" and attrs.get("src"):
            self.sources.append(attrs["src"])


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def installed_build_proof(checkout: Path, exe: Path, loaded: list[str]) -> dict:
    """Compare the actual install and page against this job's build, after measurement.

    Only use fixed paths and the validated entry of the *build* as file names. Never
    use a URL supplied by WebView2 to read the filesystem or include it in artifacts.
    """
    built = checkout / "dist" / "Tavotto"
    installed = exe.parent / "sidecar" / "Tavotto"
    web = Path("_internal/tavotto/web")
    entry = _ModuleEntry()
    entry.feed((built / web / "index.html").read_text(encoding="utf-8"))
    entry.close()
    if len(entry.sources) != 1 or not re.fullmatch(r"/assets/index-[\w-]+\.js", entry.sources[0]):
        raise ValueError("Expected one local module entry in the built page")
    module = entry.sources[0]
    if loaded != [module]:
        raise ValueError("WebView2 loaded a different module entry")
    files = {
        # The NSIS job extracts only the top-level executable from this build's
        # installer. Tauri restores the unpatched release binary after bundling.
        "shell": (checkout / "src-tauri/target/release/nsis/packaged-shell/Tavotto.exe", exe),
    }
    for key, rel in {
        "sidecar": Path("Tavotto.exe"),
        "supervisor": Path("_internal/tavotto-workerd.exe"),
        "worker": Path("_internal/tavotto/engine/worker.py"),
        "html": web / "index.html",
        "entry": web / module[1:],
    }.items():
        files[key] = (built / rel, installed / rel)
    proof = {}
    for key, (reference, actual) in files.items():
        if reference.samefile(actual) or not reference.stat().st_size:
            raise ValueError(f"Missing independent build for {key}")
        expected, observed = _digest(reference), _digest(actual)
        if observed != expected:
            raise ValueError(f"Installed {key} changed: {observed} != {expected}")
        proof[key] = observed
    return proof


def prepare_desktop_profile(config: Path) -> None:
    """Only for a fresh test directory. No update may replace the binaries between launches."""
    config.mkdir()
    with (config / "config.json").open("x", encoding="utf-8") as f:
        json.dump({"updates": {"auto_download": False}}, f)


def _numeric_stages(record: dict, fields: tuple[str, ...]) -> dict[str, float]:
    stages = {}
    for key in fields:
        if key not in record:
            continue
        value = record[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid {key}")
        stages[key] = value
    return stages


def _render_records(data_dir: Path, stem: str) -> Iterator[dict]:
    log = data_dir / "cache" / "app.log"
    for line in log.read_text(encoding="utf-8").splitlines():
        prefix, sep, payload = line.partition(" timings=")
        if not sep or f" 引擎渲染: {stem} " not in prefix:
            continue
        record = json.loads(payload)
        if not isinstance(record, dict):
            raise ValueError("Missing render timings")
        yield record


def installed_render_completions(data_dir: Path, stem: str) -> list[dict[str, float]]:
    """Backend timings in log order, independent of transport, display and save."""
    completed = []
    for record in _render_records(data_dir, stem):
        stages = _numeric_stages(record, _STAGES)
        if "server_ms" not in stages:
            raise ValueError("Missing server timing")
        completed.append(stages)
    return completed


def installed_render_stages(
    data_dir: Path, stem: str, observed_ms: float, *, require_phases: bool = False
) -> dict[str, float]:
    """The first render must itself have executed the script. Never borrow a later timing."""
    for record in _render_records(data_dir, stem):
        stages = _numeric_stages(record, _STAGES)
        if stages.get("preloaded_handshake_ms", -1) > stages.get("handshake_ms", -1):
            raise ValueError("Invalid preloaded handshake timing")
        if (
            not 0
            < stages.get("script_exec_ms", 0)
            <= stages.get("script_build_ms", 0)
            <= stages.get("server_ms", 0)
            <= observed_ms
        ):
            raise ValueError("First render has no consistent cold timing")
        if require_phases or any(k in stages for k in _BUILD_PHASES):
            if not all(k in stages for k in _BUILD_PHASES):
                raise ValueError("Incomplete build timings")
            total = stages["script_exec_ms"] + sum(stages[k] for k in _BUILD_PHASES)
            # Five components and the total are independently rounded to 0.001 ms.
            if round(abs(total - stages["script_build_ms"]), 6) > 0.003:
                raise ValueError("Inconsistent build timings")
        return stages
    raise ValueError("Missing measured render")


_EDIT_PHASES = (
    "server_ms",
    "worker_get_ms",
    "patch_apply_ms",
    "manifest_layout_ms",
    "manifest_measure_ms",
    "manifest_final_geometry_ms",
    "canvas_draw_ms",
)
_EDIT_OPTIONAL = ("queue_wait_ms", "pool_wait_ms", "preview_plan_ms", "total_ms")


def installed_edit_stages(
    data_dir: Path, stem: str, before: bytes | None, count: int, *, after_first: bytes | None = None
) -> dict:
    """Report the batch separately from browser clocks. No joining by nearest timestamp.

    Measure only the log appended between title selection and the final edit.
    Rotation, extra renders, a worker restart or missing instrumentation invalidate
    the breakdown. Keep the user-visible times even if the breakdown is unavailable.
    """
    if before is None:
        return {"status": "no_log"}
    try:
        after = (data_dir / "cache" / "app.log").read_bytes()
    except OSError:
        return {"status": "no_log"}
    if not before or not after.startswith(before):
        return {"status": "log_changed"}
    if after_first is None:
        return _edit_batch(stem, after[len(before) :], count)
    if not after_first.startswith(before) or not after.startswith(after_first):
        return {"status": "log_changed"}
    # The automatic font repair can land in the first interval. Never trim
    # an extra record or use a matching grand total across two wrong windows.
    first = _edit_batch(stem, after_first[len(before) :], 1)
    rest = _edit_batch(stem, after[len(after_first) :], count - 1)
    if first["status"] == rest["status"] == "complete":
        return {"status": "complete", "samples": first["samples"] + rest["samples"]}
    status = "partial" if "complete" in (first["status"], rest["status"]) else "unattributed"
    return {"status": status, "first": first, "subsequent": rest}


def _edit_batch(stem: str, tail: bytes, count: int) -> dict:
    samples = []
    try:
        for line in tail.decode("utf-8").splitlines():
            prefix, sep, payload = line.partition(" timings=")
            if not sep or f" 引擎渲染: {stem} " not in prefix:
                continue
            fields = json.loads(payload)
            if not isinstance(fields, dict):
                return {"status": "invalid"}
            if "（冷启动）" in prefix or "script_exec_ms" in fields or "script_build_ms" in fields:
                return {"status": "cold_render"}
            if not all(k in fields for k in _EDIT_PHASES):
                return {"status": "incomplete"}
            samples.append(_numeric_stages(fields, _EDIT_PHASES + _EDIT_OPTIONAL))
    except (ValueError, OverflowError):
        return {"status": "invalid"}
    if len(samples) != count or not samples:
        return {"status": "count_mismatch", "observed": len(samples)}
    return {"status": "complete", "samples": samples}


def installed_panel_edits(
    slot: Path,
    panel: str,
    *,
    title_size: float | None = None,
    require_new_redraw: bool = False,
    facts: dict | None = None,
) -> list[dict]:
    """Read the actual disk copy after closing. A panel alone does not prove its edits survived."""
    doc = json.loads(slot.read_text(encoding="utf-8"))
    (saved,) = [
        obj for canvas in doc["canvases"] for obj in canvas["objects"] if obj["id"] == panel
    ]
    if saved["type"] != "panel" or saved["fileId"] != "Fig1_kinetics.pdf":
        raise ValueError("Wrong saved panel")
    edits = saved.get("overrides", [])
    if not isinstance(edits, list):
        raise ValueError("Invalid saved edits")
    if title_size is None:
        # The cold fixture is a Type 3 PDF. Entry redraw adds the savefig marker.
        # ADR 0241 expands centering only for a redrawn panel in a glyph project.
        # Old installed versions can still be waiting for automatic font repair.
        glyph = doc.get("textBoxCentering") == "glyph"
        frame = {"gid": "figure", "prop": "frame", "value": "savefig"}
        centering = {"gid": "figure", "prop": "text_box_centering", "value": "glyph"}
        if facts is not None:
            facts.update(
                glyph_project=glyph,
                frame=frame in edits,
                glyph=centering in edits,
                count=len(edits),
            )
        if not edits and not require_new_redraw:
            return edits
        expected = [frame, centering] if glyph else [frame]
        if (require_new_redraw and not glyph) or edits != expected:
            raise ValueError("Saved automatic redraw does not match the project")
    else:
        sizes = [
            edit["value"]
            for edit in edits
            if edit.get("gid") == "axes_0.title" and edit.get("prop") == "fontsize"
        ]
        if sizes != [title_size]:
            raise ValueError(f"Expected one title edit of {title_size} pt, found {sizes}")
    return edits


def timing_distribution(values) -> dict:
    """Nearest rank, milliseconds. No observations is distinct from a zero-duration sample."""
    ordered = sorted(values)
    if not ordered:
        return {"n": 0}
    if any(type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in ordered):
        raise ValueError("Invalid installed timing")
    return {
        "n": len(ordered),
        **{f"p{p}": ordered[math.ceil(p * len(ordered) / 100) - 1] for p in (50, 95, 99)},
        "max": ordered[-1],
    }


def installed_cold_summary(rows: list[dict], requested: int, *, require_selection=False) -> dict:
    """One process per ordinal. The WebView clock starts after process launch.

    Keep failed trials in the denominator. A late observer gives an upper bound.
    Multiple responses or an unknown HTTP status cannot identify the request that
    produced the first valid picture, even if the final view is correct.
    """
    if (
        requested <= 0
        or len(rows) != requested
        or any(type(r["ordinal"]) is not int or r["requested"] != requested for r in rows)
        or {r["ordinal"] for r in rows} != set(range(requested))
        or len({(r["sha"], r["os"]) for r in rows}) != 1
    ):
        raise ValueError("Incomplete or mixed cold launch series")
    keys = (
        "observed_ms",
        "excluding_script_ms",
        "first_selection_ms",
        "launch_to_selection_ms",
        "launch_to_request_ms",
        "request_to_ready_excluding_script_ms",
        "request_ms",
        "response_to_ready_ms",
        *_STAGES,
    )
    completed: dict[str, list] = {key: [] for key in keys}
    failed_after_timing: dict[str, list] = {key: [] for key in keys}
    failed, late, unconfirmed = [], [], []
    for r in sorted(rows, key=lambda row: row["ordinal"]):
        i = r["ordinal"]
        samples = completed
        if r.get("ok") is not True or r.get("stage") != "complete":
            failed.append(i)
            # Only this stage follows all clock, visibility and shutdown checks.
            # Keep its timings visible without treating persistence as successful.
            if r.get("stage") != "saved_panel" or r.get("ok") is not False:
                continue
            # Older series checked the panel before reading the script clock.
            if "stages" not in r and "excluding_script_ms" not in r:
                continue
            samples = failed_after_timing
        total = r["observed_ms"]
        script = r["stages"]["script_exec_ms"]
        dom = r["dom"]
        first = dom["first"]
        if (
            not 0 < script <= total
            or not 0 < first <= total
            or total - script != r["excluding_script_ms"]
        ):
            raise ValueError("Invalid launch clocks")
        samples["observed_ms"].append(total)
        samples["excluding_script_ms"].append(total - script)
        if require_selection or "selection" in r:
            selection = r.get("selection")
            if (
                dom.get("modalAtFirst") is not False
                or not isinstance(selection, dict)
                or selection.get("hit") is not True
            ):
                raise ValueError("Missing or obstructed first selection")
            at, response = selection.get("at"), selection.get("responseMs")
            if (
                any(type(v) not in (int, float) or not math.isfinite(v) for v in (at, response))
                or not 0 <= response <= at - first
            ):
                raise ValueError("Invalid first selection clocks")
            samples["first_selection_ms"].append(response)
            samples["launch_to_selection_ms"].append(total + (at - first))
        for k in _STAGES:
            if k in r["stages"]:
                samples[k].append(r["stages"][k])
        if dom["readyOnAttach"]:
            late.append(i)
        responses = dom.get("startup", {}).get("responses", [])
        statuses = [s for name, s in responses if name == "engine"]
        if len(dom["renders"]) != 1 or statuses != [200]:
            unconfirmed.append(i)
            continue
        start, end = dom["renders"][0]
        if not 0 <= start <= end <= first:
            raise ValueError("Invalid first render interval")
        samples["launch_to_request_ms"].append(total - first + start)
        samples["request_to_ready_excluding_script_ms"].append(first - start - script)
        samples["request_ms"].append(end - start)
        samples["response_to_ready_ms"].append(first - end)
    return {
        "sha": rows[0]["sha"],
        "os": rows[0]["os"],
        "requested": requested,
        "complete": requested - len(failed),
        "failed": failed,
        "ready_on_attach": late,
        "unconfirmed_first_response": unconfirmed,
        "ms": {k: timing_distribution(v) for k, v in completed.items()},
        "timed_ms": {k: timing_distribution(completed[k] + failed_after_timing[k]) for k in keys},
    }


def panel_drag_summary(rows: list[dict]) -> dict:
    """Count only consecutive callback intervals overlapping movement in the same drag."""
    gaps, animation_gaps, tasks = [], [], []
    by_feedback = {"guide": 0, "motion": 0}
    missing_tasks = missing_frames = 0
    for row in rows:
        first, last = row["firstMove"], row["moves"][-1][0]
        if not (row["down"] <= first == row["moves"][0][0] <= last <= row["up"]):
            raise ValueError("Inconsistent pointer timestamps")
        # The input driver holds still before and after the movement. A long frame
        # straddling either boundary still affects the user and must count in full.
        frames = row["frames"]
        intervals = [(a, b) for a, b in zip(frames, frames[1:]) if a[1] < last and b[1] > first]
        gaps.extend(b[1] - a[1] for a, b in intervals)
        animation_gaps.extend(b[0] - a[0] for a, b in intervals)
        kind = row.get("feedback")
        if kind not in by_feedback or row.get("feedbackMs") is None:
            raise ValueError("Missing drag feedback observation")
        if row["feedbackMs"] > row["dragMs"] or (
            kind == "motion" and row["feedbackMs"] != row["dragMs"]
        ):
            raise ValueError("Inconsistent drag feedback")
        by_feedback[kind] += 1
        missing_frames += not intervals
        if row["tasks"] is None:
            missing_tasks += 1
        else:
            tasks.extend(
                ms for start, ms in row["tasks"] if start < row["up"] and start + ms > row["down"]
            )
    return {
        "selection_ms": timing_distribution(row["selectionMs"] for row in rows),
        "feedback_ms": timing_distribution(row["feedbackMs"] for row in rows),
        "first_feedback": by_feedback,
        "drag_ms": timing_distribution(row["dragMs"] for row in rows),
        "animation_gaps_ms": timing_distribution(animation_gaps),
        "callback_gaps_ms": timing_distribution(gaps),
        "without_frame_interval": missing_frames,
        "long_tasks_ms": timing_distribution(tasks),
        "without_long_task_api": missing_tasks,
    }
