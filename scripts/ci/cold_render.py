"""Cold backend benchmark for the fixed Line figure. Invoked by benchmark.py.

The reference comes from the same worker interpreter drawing without Tavotto.
Each measured attempt starts a new server and worker with new data/config dirs.
Reuse the installed dependencies and Matplotlib font cache. No browser or paint.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

_HERE = Path(__file__).resolve()
SCRIPTS = _HERE.parents[1]
sys.path.insert(0, str(SCRIPTS))
import bench_render as bench  # noqa: E402
from _common import CiError  # noqa: E402
from render_reliability import percentiles  # noqa: E402

FIXTURE = SCRIPTS / "winlab/fixtures/renderbench/fig1_line.py"
PANEL = FIXTURE.with_suffix(".pdf").name
TITLE = {"gid": "axes_0.title", "prop": "fontsize", "value": 12}
COLD_LIMIT_MS = 3000
MIN_RUNS = 60
METRIC = f"{PANEL}::launch_to_first_response_minus_script_p95_ms"


def native_reference(directory: Path) -> None:
    """Run only in the separate fixture process. Avoid importing pyplot into the CI parent."""
    directory.mkdir()
    os.chdir(directory)
    digest = runpy.run_path(str(SCRIPTS.parent / "tests/fixtures/figurebench/_probe.py"))["digest"]
    import matplotlib
    import matplotlib.pyplot as plt
    import numpy as np

    runpy.run_path(str(FIXTURE), run_name="__main__")
    figure = plt.gcf()
    (ax,) = figure.axes
    if ax.get_title() != "Line" or [line.get_label() for line in ax.lines] != ["sin", "cos"]:
        raise ValueError("unexpected Line fixture")
    ax.set_gid("axes_0")
    ax.title.set_gid(TITLE["gid"])
    ax.xaxis.label.set_gid("axes_0.xlabel")
    ax.yaxis.label.set_gid("axes_0.ylabel")
    legend = ax.get_legend()
    legend.set_gid("axes_0.legend")
    for i, label in enumerate(legend.get_texts()):
        label.set_gid(f"axes_0.legend.texts_{i}")
    arrays = {}
    for i, line in enumerate(ax.lines):
        line.set_gid(f"axes_0.lines_{i}")
        arrays[line.get_gid()] = digest(line.get_xydata())
    figure.savefig("reference.svg")
    Path("reference.json").write_text(
        json.dumps(
            {"arrays": arrays, "matplotlib": matplotlib.__version__, "numpy": np.__version__}
        ),
        encoding="utf-8",
    )


def preview_signature(svg: str) -> str:
    """Match actual outlines, positions, line paths and styles, ignoring generated SVG ids."""
    root = ET.fromstring(svg)
    paths = bench.curve_paths(root)
    if not paths or not bench.matching_glyphs(root, TITLE):
        raise ValueError("incomplete preview")
    uses = root.findall(f".//{{*}}g[@id='{TITLE['gid']}']/{{*}}g/{{*}}use")
    if len(uses) != len("Line"):
        raise ValueError("wrong title")
    # Compare the whole drawing (including ticks, legend, clips, and ancestor styles).
    # Only timestamps and local random names for marker paths/clip paths can differ.
    ids = set()
    names = {}
    for node in root.iter():
        name = node.get("id")
        if not name:
            continue
        if name in ids:
            raise ValueError("ambiguous SVG id")
        ids.add(name)
        if re.fullmatch(r"[mp][0-9a-f]{10}", name):
            names[name] = f"generated-{len(names)}"
    for node in root.iter():
        if node.tag == "{http://purl.org/dc/elements/1.1/}date":
            node.text = None
        for key, value in node.items():
            if key == "id" and value in names:
                node.set(key, names[value])
            elif (
                key in ("href", "{http://www.w3.org/1999/xlink}href")
                and value.startswith("#")
                and value[1:] in names
            ):
                node.set(key, value[:1] + names[value[1:]])
            elif value.startswith("url(#") and value.endswith(")") and value[5:-1] in names:
                node.set(key, f"url(#{names[value[5:-1]]})")
    canonical = ET.canonicalize(ET.tostring(root, encoding="unicode"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def correct_manifest(reply: dict, expected: dict) -> bool:
    if not bench.confirmed_edit(reply, [TITLE]):
        return False
    elements = reply["manifest"]["elements"]
    titles = [e for e in elements if e.get("gid") == TITLE["gid"]]
    if len(titles) != 1 or [
        f.get("value") for f in titles[0]["editable"] if f.get("prop") == "text"
    ] != ["Line"]:
        return False
    lines = [e for e in elements if e.get("role") == "line"]
    if len(lines) != 2 or {e.get("gid") for e in lines} != set(expected):
        return False
    for line in lines:
        data = line.get("data_fingerprint") or {}
        xy = data.get("parts", {}).get("xy", {})
        ref = expected[line["gid"]]
        if (
            data.get("status") != "ok"
            or xy.get("shape") != ref["shape"]
            or xy.get("finite") != math.prod(ref["shape"])
            or xy.get("sha256") != ref["sha256"]
        ):
            return False
    return True


def trial(python: str, project: Path, work: Path, reference: dict, row: dict) -> None:
    row["stage"] = "startup"
    with bench.running_backend(
        [python, "-m", "tavotto"], project, work, "python", None, poll_interval=0.025
    ) as (base, started, ready):
        row["boot_ms"] = (ready - started) * 1000
        row["stage"] = "panels"
        panels = bench._get(f"{base}/api/panels")["panels"]
        if [p["id"] for p in panels if p.get("script")] != [PANEL]:
            raise ValueError("missing cold script")
        row["stage"] = "render"
        sent = time.perf_counter()
        reply = bench._post(
            f"{base}/api/engine/render",
            {"id": PANEL, "patches": [], "inline_svg": True, "include_figure_execution": True},
            timeout=bench.RENDER_TIMEOUT_S,
        )
        end = time.perf_counter()
        row["http_ms"] = (end - sent) * 1000
        row["launch_ms"] = (end - started) * 1000
        timings = reply.get("timings") or {}
        row.update(bench.numeric_hot_sample(timings))
        script = timings.get("script_exec_ms")
        if type(script) in (int, float) and math.isfinite(script) and 0 <= script < 120_000:
            row["script_exec_ms"] = script
        row["stage"] = "manifest"
        row["manifest_ok"] = correct_manifest(reply, reference["arrays"])
        row["stage"] = "preview"
        row["signature"] = preview_signature(reply["svg"])
        row["preview_ok"] = row["signature"] == reference["signature"]
        row["stage"] = "shutdown"


def measure(python: str, runs: int, work: Path, evidence: dict) -> None:
    work = work.absolute()
    executable = str(Path(shutil.which(python) or python).absolute())
    project = work / "project"
    native = work / "native"
    samples = []
    evidence.update(
        panel=PANEL,
        runs=runs,
        samples=samples,
        worker_selection="explicit" if os.environ.get("TAVOTTO_WORKER_PYTHON") else "automatic",
        control_plane="python",
        polling_ms=25,
        fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
    )
    try:
        project.mkdir(parents=True)
        worker = os.environ.get("TAVOTTO_WORKER_PYTHON") or executable
        subprocess.run(
            [worker, str(_HERE), "--native-reference", str(native)],
            check=True,
            timeout=120,
            env={**os.environ, "MPLBACKEND": "Agg"},
        )
        shutil.copyfile(FIXTURE, project / FIXTURE.name)
        shutil.copyfile(native / PANEL, project / PANEL)
        reference = json.loads((native / "reference.json").read_text(encoding="utf-8"))
        reference["signature"] = preview_signature(
            (native / "reference.svg").read_text(encoding="utf-8")
        )
        evidence["reference"] = reference
    except (OSError, subprocess.SubprocessError, ET.ParseError, ValueError, KeyError) as exc:
        raise CiError("cold_fixture", "冷启动对照图生成或核验失败") from exc
    for i in range(runs):
        row = {"attempt": i + 1}
        samples.append(row)
        try:
            trial(executable, project, work / str(i), reference, row)
            row.pop("stage", None)
        except (
            OSError,
            subprocess.SubprocessError,
            bench.BenchError,
            ET.ParseError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ) as exc:
            # The failed attempt stays in the denominator. Never retry until the count looks good.
            row["failure"] = type(exc).__name__


def budget(evidence: dict, runs: int, *, smoke: bool) -> dict:
    samples = evidence["samples"]
    if len(samples) != runs or (smoke and runs != 1) or (not smoke and runs < MIN_RUNS):
        raise CiError("cold_count", "未采齐冷启动样本")
    failures = []
    for i, row in enumerate(samples, 1):
        fields = ("boot_ms", "http_ms", "launch_ms", "script_build_ms", "script_exec_ms")
        if not (
            row.get("attempt") == i
            and not row.get("failure")
            and row.get("manifest_ok") is True
            and row.get("preview_ok") is True
            and all(
                type(row.get(k)) in (int, float) and math.isfinite(row[k]) and row[k] > 0
                for k in fields
            )
            and row["script_exec_ms"] <= row["script_build_ms"] <= row["http_ms"]
            and row["launch_ms"] >= row["boot_ms"] + row["http_ms"]
        ):
            failures.append(i)
    evidence["failed_attempts"] = failures
    evidence["confirmed"] = runs - len(failures)
    if failures:
        raise CiError("cold_invalid", f"冷启动图形、脚本构建或计时核验失败，轮次 {failures}")
    # Subtract the script within each trial, never subtract two independently measured percentiles.
    return {
        "panel": PANEL,
        "limit_ms": None if smoke else COLD_LIMIT_MS,
        "stages": {
            k: percentiles([s[k] for s in samples])
            for k in ("boot_ms", "http_ms", "launch_ms", "script_exec_ms")
        },
        **percentiles([s["launch_ms"] - s["script_exec_ms"] for s in samples]),
    }


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-reference", type=Path, required=True)
    native_reference(parser.parse_args().native_reference)
