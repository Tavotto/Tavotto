#!/usr/bin/env python3
"""Seeded fixed-chart checks. No user scripts, live projects or shared worker processes.

Run with the checkout's worker-enabled Python. Each row records a distinct
input, a clean first attempt and (optionally) a fault on the same input.
The fixture oracle checks the position of every emitted vertex, in addition
to the exact clean vs recovered reply. Timings here exclude the browser.
"""

from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import json
import logging
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from subprocess import Popen
from types import SimpleNamespace
from unittest.mock import patch

from _common import run_metadata

ROOT = Path(__file__).resolve().parents[2]
CLEAN = ROOT / "src/tavotto/engine/worker.py"
INTERRUPT = ROOT / "tests/support/interrupt_chart_worker.py"
SEED = 20261215


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()


class CheckError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(ok, code):
    if not ok:
        raise CheckError(code)


def chart(seed):
    from tavotto.engine import chartmodel, chartprofile

    rng = random.Random(seed)
    n = rng.randint(3, 24)
    data = {
        "columns": {
            "x": [i / (n - 1) for i in range(n)],
            "y1": [rng.randrange(1, 100) / 100 for _ in range(n)],
            "y2": [rng.randrange(1, 100) / 100 for _ in range(n)],
        }
    }
    return {
        "model": {
            "schema": chartmodel.MODEL_SCHEMA,
            "rev": 1,
            "axes": [
                {
                    "id": "ax1",
                    "rect": [10, 10, 80, 80],
                    "xlim": [0, 1],
                    "ylim": [0, 1],
                    "xscale": "linear",
                    "yscale": "linear",
                    "invert_x": False,
                    "invert_y": False,
                }
            ],
            "series": [
                {
                    "id": f"s{i}",
                    "kind": "line",
                    "axes": "ax1",
                    "node": f"curve{i}",
                    "x": "x",
                    "y": f"y{i}",
                    "style": {"color": color, "linewidth": 3},
                }
                for i, color in [(1, "red"), (2, "blue")]
            ],
            "dataset": data,
            "data_digest": chartmodel.digest_of(data),
            "scene_digest": digest("seeded-two-lines-v1"),
            "engine": chartmodel.engine_identity("test", "test", "test"),
        },
        "frame": {"view_box": [0, 0, 100, 100], "w_pt": 100, "h_pt": 100, "preserve": "none"},
        "render_profile": chartprofile.NATIVE_PROFILE,
        "patches": [{"gid": "axes_0.lines_0", "prop": "linewidth", "value": rng.randint(4, 7)}],
    }


def check_chart(payload, result):
    require(result.get("ok") and not result.get("unrestored"), "not_restored")
    svg = ET.fromstring(base64.b64decode(result["fragment_b64"], validate=True))
    cols = payload["model"]["dataset"]["columns"]
    elements = result["manifest"]["elements"]
    for i, color in enumerate(("#ff0000", "#0000ff")):
        sid = f"s{i + 1}"
        gid = f"axes_0.lines_{i}"
        require(result["roles"][f"series:{sid}"]["primary_gid"] == gid, "binding")
        points = [{"x": x, "y": y} for x, y in zip(cols["x"], cols[f"y{i + 1}"], strict=True)]
        # These facts are fractions of the *display* axes, after transData and
        # normalization. Binary64 roundoff differs from the original columns.
        # Input and recovered-output hashes must still match byte for byte.
        projected = result["facts"]["series_points"][sid]
        for actual, expected in zip(projected, points, strict=True):
            for axis in ("x", "y"):
                require(abs(actual[axis] - expected[axis]) <= 8 * math.ulp(1.0), "display_fraction")
        (line,) = (e for e in elements if e["gid"] == gid and e["role"] == "line")
        props = {e["prop"]: e["value"] for e in line["editable"]}
        width = payload["patches"][0]["value"] if i == 0 else 3
        require(props["color"] == color and props["linewidth"] == width, "series_edit")
        (group,) = (e for e in svg.iter() if e.get("id") == gid)
        (path,) = (p for p in group.iter() if p.tag.split("}")[-1] == "path")
        style = dict(
            part.strip().split(": ", 1) for part in path.attrib["style"].split(";") if part.strip()
        )
        require(style["stroke"] == color and float(style["stroke-width"]) == width, "svg_style")
        tokens = path.attrib["d"].split()
        require(len(tokens) == len(points) * 3, "point_count")
        for j, p in enumerate(points):
            cmd, x, y = tokens[3 * j : 3 * j + 3]
            require(cmd == ("M" if j == 0 else "L"), "path_command")
            # Matplotlib emits SVG positions with six fractional digits.
            require(abs(float(x) - (10 + 80 * p["x"])) <= 1e-6, "svg_x")
            require(abs(float(y) - (90 - 80 * p["y"])) <= 1e-6, "svg_y")


def ms(start, end):
    return (end - start) / 1e6


def exercise(project, plane, fault, row, *, shared_pool=False):
    from tavotto.engine import chartprocess, pool

    # The mixed workload keeps ordinary script workers alive during an isolated chart fault.
    require(not shared_pool or fault == "draw", "shared_fault_kind")
    owner = threading.get_ident()
    payload = chart(row["seed"])
    row["input_sha256"] = digest(payload)
    cls = pool.EngineWorker if plane == "python" else pool.WorkerdWorker
    acquire = pool.acquire_chart
    dispatch = cls.chart_request
    starts, calls, detected, workers = [], [], [], []

    def observe_acquire(directory):
        if threading.get_ident() != owner:
            return acquire(directory)
        starts.append(time.monotonic_ns())
        worker = acquire(directory)
        require(isinstance(worker, cls), "control_plane_changed")
        workers.append(worker)
        return worker

    def observe_dispatch(worker, *args, **kw):
        if threading.get_ident() != owner:
            return dispatch(worker, *args, **kw)
        calls.append(time.monotonic_ns())
        try:
            return dispatch(worker, *args, **kw)
        except pool.WorkerError:
            detected.append(time.monotonic_ns())
            raise

    before = time.monotonic_ns()
    with (
        patch.object(pool, "acquire_chart", observe_acquire),
        patch.object(cls, "chart_request", observe_dispatch),
    ):
        clean = chartprocess.run_request(project, payload, timeout=20)
    row["first_ms"] = ms(before, time.monotonic_ns())
    require(len(calls) == 1 and len(starts) == 1, "first_used_retry")
    check_chart(payload, clean)
    row["engine"] = clean["engine"]
    row["clean_sha256"] = digest(clean)
    require(digest(payload) == row["input_sha256"], "input_changed")
    row["first_ok"] = True
    if fault == "none":
        return

    pool.shutdown_all(figures_dir=str(project) if shared_pool else None, wait=True)
    starts.clear()
    calls.clear()
    workers.clear()
    rejected = []
    launches = []

    def launch(argv, *args, **kwargs):
        if str(CLEAN) in argv:
            launches.append(time.monotonic_ns())
            if not rejected:
                rejected.append(launches[0])
                raise OSError(errno.EAGAIN, "test transient spawn failure")
        return Popen(argv, *args, **kwargs)

    # Restrict injection to this pool. Leave the process-wide subprocess module
    # (including the supervisor and environment probes) completely untouched.
    spawner = subprocess
    if fault == "spawn":
        spawner = SimpleNamespace(**vars(subprocess))
        spawner.Popen = launch
    if fault == "draw":
        build = pool.execspec.worker_argv

        def chart_argv(spec, **kw):
            if (
                threading.get_ident() == owner
                and spec.target_kind == pool.execspec.TARGET_MODULE
                and spec.target == pool.execspec.CHART_MODULE
                and Path(spec.project_root).resolve() == project.resolve()
                and kw.get("worker_py") == CLEAN
            ):
                kw["worker_py"] = INTERRUPT
            return build(spec, **kw)

        with patch.object(pool.execspec, "worker_argv", chart_argv):
            victim = acquire(project)
            require(isinstance(victim, cls), "injection_plane_changed")
            offset = victim.log_path.stat().st_size if victim.log_path.exists() else 0
    before = time.monotonic_ns()
    try:
        with (
            patch.object(pool, "acquire_chart", observe_acquire),
            patch.object(cls, "chart_request", observe_dispatch),
            patch.object(pool, "subprocess", spawner),
        ):
            recovered = chartprocess.run_request(project, payload, timeout=20)
        done = time.monotonic_ns()
    finally:
        row["dispatches"] = len(calls)
        row["acquisitions"] = len(starts)
        if fault == "draw":
            with victim.log_path.open("rb") as log:
                log.seek(offset)
                markers = re.findall(rb"test interrupted chart draw (\d+) (\d+) (\w+)", log.read())
            row["injections"] = len(markers)
            if len(markers) == 1 and detected:
                row["phase"] = markers[0][2].decode("ascii")
                death = int(markers[0][1])
                row["detect_ms"] = ms(death, detected[0])
                if len(starts) >= 2:
                    row["begin_recovery_ms"] = ms(detected[0], starts[1])
        else:
            row["injections"] = len(rejected)
            row["launches"] = len(launches)
            if len(launches) == 2:
                row["begin_recovery_ms"] = ms(*launches)
    require(row["injections"] == 1, "fault_not_observed")
    if fault == "draw":
        require(len(calls) == len(starts) == 2 and len(detected) == 1, "retry_count")
        require(
            workers[0] is victim and not victim.alive() and workers[1] is not victim, "retirement"
        )
        require(before <= death <= detected[0] <= starts[1] <= done, "event_order")
        row["recovery_ms"] = ms(death, done)
    else:
        require(len(calls) == 1 and len(starts) == 1 and len(launches) == 2, "spawn_dispatch_count")
        row["recovery_ms"] = ms(rejected[0], done)
    check_chart(payload, recovered)
    row["recovered_sha256"] = digest(recovered)
    require(clean == recovered, "recovery_output_changed")
    require(digest(payload) == row["input_sha256"], "recovery_input_changed")
    if shared_pool:
        require(acquire(project) is workers[1] and workers[1].alive(), "replacement_lost")
        row.update(live=pool.alive_count(), capacity=pool.max_alive())
        require(0 < row["live"] <= row["capacity"], "worker_count")
    else:
        require(pool.alive_count() == 1, "worker_count")
    row["recovered"] = True


def percentiles(values):
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(values),
        **{f"p{p}": ordered[math.ceil(len(values) * p / 100) - 1] for p in (50, 95, 99)},
    }


def summarize(rows, fault):
    keys = ["first_ms"]
    if fault != "none":
        keys.extend(("recovery_ms", "begin_recovery_ms"))
    if fault == "draw":
        keys.append("detect_ms")
    valid = {
        key: percentiles(
            [
                v
                for r in rows
                if type(v := r.get(key)) in (int, float) and math.isfinite(v) and v >= 0
            ]
        )
        for key in keys
    }
    return {
        "trials": len(rows),
        "distinct_inputs": len({r["input_sha256"] for r in rows if r.get("input_sha256")}),
        "first_correct": sum(r.get("first_ok") is True for r in rows),
        "injected": sum(r.get("injections") == 1 for r in rows),
        "recovered": sum(r.get("recovered") is True for r in rows),
        "errors": sum("error" in r for r in rows),
        "phases": {
            p: sum(r.get("phase") == p for r in rows)
            for p in ("draw_start", "first_series", "draw_end")
        },
        **valid,
    }


def failures(stats, fault, requested):
    """No partial denominators. Cold process replacement has no spare-worker SLA."""
    checks = ["trials", "distinct_inputs", "first_correct"]
    timings = ["first_ms"]
    if fault != "none":
        checks.extend(("injected", "recovered"))
        timings.extend(("begin_recovery_ms", "recovery_ms"))
    if fault == "draw":
        timings.append("detect_ms")
    failed = [key for key in checks if stats[key] != requested]
    if stats["errors"]:
        failed.append("errors")
    for key in timings:
        if stats[key]["n"] != requested:
            failed.append(key + ".incomplete")
        elif (
            requested >= 100
            and key in ("begin_recovery_ms", "detect_ms")
            and stats[key]["p95"] > 1000
        ):
            failed.append(key + ".p95")
    if fault == "draw" and requested >= 100 and not all(stats["phases"].values()):
        failed.append("draw_phase_missing")
    return failed


def run(args, tmp):
    workerd = (
        ROOT
        / "workerd/target/release"
        / ("tavotto-workerd.exe" if os.name == "nt" else "tavotto-workerd")
    )
    if args.plane == "workerd" and not workerd.is_file():
        raise SystemExit("build workerd with cargo build --release --locked first")
    os.environ.update(
        TAVOTTO_DATA_DIR=str(tmp / "data"),
        TAVOTTO_CONFIG_DIR=str(tmp / "config"),
        TAVOTTO_NO_TELEMETRY="1",
        TAVOTTO_NO_UPDATE_CHECK="1",
        TAVOTTO_WORKER_PYTHON=sys.executable,
        TAVOTTO_WORKERD=str(workerd) if args.plane == "workerd" else "0",
        PYTHONPATH=str(ROOT / "src"),
    )
    sys.path.insert(0, str(ROOT / "src"))
    from tavotto.engine import pool, workerd_client

    require(pool.WORKER_PY == CLEAN, "checkout_mismatch")
    project = tmp / "project"
    project.mkdir()
    rows = []
    meta = {
        **run_metadata(),
        "seed": args.seed,
        "fault": args.fault,
        "plane": args.plane,
        "requested": args.trials,
        "corpus": "seeded-two-lines-v1",
        "input_scope": "fixed native chart only",
        "time_origin": "monotonic, draw marker immediately before process termination",
        "worker_python": sys.version.split()[0],
        "workerd_sha256": hashlib.sha256(workerd.read_bytes()).hexdigest()
        if args.plane == "workerd"
        else None,
        "sources": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                ROOT / "src/tavotto/engine/pool.py",
                ROOT / "src/tavotto/engine/chartprocess.py",
                CLEAN,
                INTERRUPT,
                Path(__file__),
            )
        },
    }
    logging.getLogger("tavotto.engine").setLevel(logging.ERROR)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    with args.json.with_suffix(".jsonl").open("w", encoding="utf-8") as stream:
        try:
            for i in range(args.trials):
                row = {"index": i, "seed": args.seed + i}
                try:
                    exercise(project, args.plane, args.fault, row)
                except Exception as exc:
                    row["error"] = getattr(exc, "code", None) or type(exc).__name__
                    if args.debug:
                        import traceback

                        traceback.print_exc()
                rows.append(row)
                print(json.dumps(row), file=stream, flush=True)
                if i % 25 == 0:
                    print(json.dumps(summarize(rows, args.fault)), flush=True)
        finally:
            pool.shutdown_all(wait=True)
            workerd_client.reset_client()
    stats = summarize(rows, args.fault)
    failed = failures(stats, args.fault, args.trials)
    report = {**meta, "summary": stats, "failed": failed, "samples": rows}
    args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats))
    if failed:
        print("Failed checks", ", ".join(failed), file=sys.stderr)
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, required=True)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--plane", choices=("python", "workerd"), required=True)
    parser.add_argument("--fault", choices=("draw", "spawn", "none"), required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    if args.trials < 1 or args.json.suffix != ".json":
        parser.error("positive --trials and a .json report path are required")
    if args.fault == "spawn" and args.plane != "python":
        parser.error("spawn injection operates at the Python subprocess boundary")
    with tempfile.TemporaryDirectory(prefix="tavotto-reliability-") as directory:
        return run(args, Path(directory))


if __name__ == "__main__":
    raise SystemExit(main())
