"""Extract numeric cold timings from the test's own, single-figure desktop session."""

from __future__ import annotations

import json
import math
from pathlib import Path

_STAGES = (
    "script_exec_ms",
    "script_build_ms",
    "server_ms",
    "worker_get_ms",
    "probe_facts_ms",
    "env_decide_ms",
    "resolve_python_ms",
    "handshake_ms",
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
        if (
            not 0
            < stages.get("script_exec_ms", 0)
            <= stages.get("script_build_ms", 0)
            <= stages.get("server_ms", 0)
            <= observed_ms
        ):
            raise ValueError("First render has no consistent cold timing")
        return stages
    raise ValueError("Missing measured render")
