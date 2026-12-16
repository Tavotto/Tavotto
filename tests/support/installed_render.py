"""Extract numeric cold timings from the test's own, single-figure desktop session."""

from __future__ import annotations

import json
import math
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


def installed_render_stages(data_dir: Path, stem: str, observed_ms: float) -> dict[str, float]:
    """The first render must itself have executed the script. Never borrow a later timing."""
    log = data_dir / "cache" / "app.log"
    for line in log.read_text(encoding="utf-8").splitlines():
        prefix, sep, payload = line.partition(" timings=")
        if not sep or f" 引擎渲染: {stem} " not in prefix:
            continue
        record = json.loads(payload)
        if not isinstance(record, dict):
            raise ValueError("Missing render timings")
        stages = {}
        for key in _STAGES:
            if key not in record:
                continue
            value = record[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid {key}")
            stages[key] = value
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
        if any(k in stages for k in _BUILD_PHASES):
            if not all(k in stages for k in _BUILD_PHASES):
                raise ValueError("Incomplete build timings")
            total = stages["script_exec_ms"] + sum(stages[k] for k in _BUILD_PHASES)
            # Five components and the total are independently rounded to 0.001 ms.
            if round(abs(total - stages["script_build_ms"]), 6) > 0.003:
                raise ValueError("Inconsistent build timings")
        return stages
    raise ValueError("Missing measured render")


def installed_panel_edits(slot: Path, panel: str, *, title_size: float | None = None) -> list[dict]:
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
    if title_size is not None:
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
