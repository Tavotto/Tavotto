#!/usr/bin/env python3
"""Linux browser soak of a source build, with real app authentication and no DevTools.

Run after building the isolated frontend with web/scripts/build-browser-soak.mjs.
This checks DOM and animation-frame observations, not installed desktop latency.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import render_reliability as rr
import soak
from _common import run_metadata
from benchmark import HOT_P95_LIMIT_MS

ROOT = Path(__file__).resolve().parents[2]
SUPERVISOR = ROOT / "workerd/target/release/tavotto-workerd"
CYCLES, WARMUP, EDITS, PERIOD_MS = 120, 8, 10, 240_000
ENDPOINT = "/api/mixed-soak"
METRICS = ("ink", "exact", "nextFrame", "http", "gap")
ROLES = ("host", "app_children", "browser")
ROLE_MEMORY = tuple(f"{r}_pss_kib" for r in ROLES)
RESOURCES = ("rss_kib", "pss_kib", "fds", "threads", "processes", *ROLE_MEMORY)
INK_LIMIT_MS = 50
SETTLE_MS = 60_000
LEAD_MS = 6000


def append(path, row):
    with path.open("a", encoding="utf-8") as stream:
        print(json.dumps({"ms": time.monotonic_ns() / 1e6, **row}, allow_nan=False), file=stream)


def serve(tmp, web, port, smoke):
    """Only available in this disposable test process. The normal authentication guard applies."""
    from flask import request

    from tavotto import app as server
    from tavotto.engine import pool

    rr.require(pool.WORKER_PY == rr.CLEAN and server.app.static_folder is None, "checkout")
    server.WEB_DIST = web
    charts = tmp / "charts"
    charts.mkdir()
    projects = []
    for name in ("a", "b"):
        projects.append(str(shutil.copytree(soak.DEFAULT_FIGURES, tmp / name)))
    cycles, warmup = (2, 1) if smoke else (CYCLES, WARMUP)
    lock = threading.Lock()
    count = 0

    @server.app.post(ENDPOINT)
    def measure():
        nonlocal count
        if not 0 < (request.content_length or 0) <= 65_536:
            return "", 413
        data = request.get_json()
        if not isinstance(data, dict) or "ms" in data:
            return "", 400
        event = data.get("event")
        with lock:
            if event == "interrupt":
                if count >= cycles + warmup or data.get("i") != count - warmup:
                    return "", 409
                row = {"index": count, "seed": rr.SEED + count}
                count += 1
                try:
                    rr.exercise(charts, "workerd", "draw", row, shared_pool=True)
                except Exception as exc:
                    row["error"] = getattr(exc, "code", None) or type(exc).__name__
                data["fault"] = row
            elif event not in {"start", "edits", "stable", "cycle", "done", "failed"}:
                return "", 400
            data["workers"] = {"live": pool.alive_count(), "capacity": pool.max_alive()}
            append(tmp / "events.jsonl", data)
            if event == "start":
                return dict(
                    cycles=cycles,
                    warmup=warmup,
                    period=0 if smoke else PERIOD_MS,
                    lead=LEAD_MS,
                    projects=projects,
                )
            if event == "interrupt":
                return {"recovered": row.get("recovered", False)}
            return {"ok": True}

    sys.argv = [
        "tavotto",
        "--no-browser",
        "--port",
        str(port),
        "--figures",
        projects[0],
        "--open-stem",
        Path(soak.SIMPLE_PANEL).stem,
    ]
    server.main()


def observe(app, browser, observed):
    result = dict.fromkeys(RESOURCES, 0)
    for label, proc in (("app", app), ("browser", browser)):
        rr.require(proc.poll() is None, label + "_exited")
        tree = soak._proc_children(proc.pid)
        result[label] = len(tree)
        result["processes"] += len(tree)
        for pid in tree:
            birth = soak._birth(pid)
            if not birth:
                return None
            observed.add((pid, birth))
            path = Path(f"/proc/{pid}")
            try:
                rss = soak._rss_kib(pid)
                threads = soak._threads(pid)
                fds = len(list((path / "fd").iterdir()))
                pss = next(
                    int(line.split()[1])
                    for line in (path / "smaps_rollup").read_text(encoding="utf-8").splitlines()
                    if line.startswith("Pss:")
                )
            except (OSError, StopIteration):
                return None
            if birth != soak._birth(pid) or min(rss, threads, fds, pss) <= 0:
                return None
            role = (
                "browser" if label == "browser" else ("host" if pid == proc.pid else "app_children")
            )
            result[role + "_pss_kib"] += pss
            result["rss_kib"] += rss
            result["threads"] += threads
            result["fds"] += fds
            result["pss_kib"] += pss
        if set(tree) != set(soak._proc_children(proc.pid)):
            return None
    return result


def read_rows(file):
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def launch(tmp, web, browser, smoke, status, stop):
    port = soak.SA._free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    for name in (
        "HOME",
        "TMPDIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "MPLCONFIGDIR",
        "TAVOTTO_DATA_DIR",
        "TAVOTTO_CONFIG_DIR",
    ):
        folder = tmp / name
        folder.mkdir()
        env[name] = str(folder)
    env.update(
        PYTHONPATH=str(ROOT / "src"),
        PYTHONUNBUFFERED="1",
        TAVOTTO_WORKERD=str(SUPERVISOR),
        TAVOTTO_WORKER_PYTHON=sys.executable,
        TAVOTTO_ALLOW_SHUTDOWN="1",
        TAVOTTO_INSECURE_NO_AUTH="0",
        TAVOTTO_NO_TELEMETRY="1",
        TAVOTTO_NO_CONTACT="1",
        TAVOTTO_NO_UPDATE_CHECK="1",
        TAVOTTO_NO_JOURNAL_SYNC="1",
        TAVOTTO_NO_HOSTED_AI="1",
        TAVOTTO_NO_DIAG_UPLOAD="1",
    )
    log = tmp / "private.log"
    events = tmp / "events.jsonl"
    samples = tmp / "resources.jsonl"
    observed = set()
    front = None
    args = [sys.executable, __file__, "--serve", str(tmp), "--web", str(web), "--port", str(port)]
    if smoke:
        args.append("--smoke")
    with log.open("xb") as stream:
        child = subprocess.Popen(args, env=env, stdout=stream, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 90
            while True:
                rr.require(child.poll() is None and time.monotonic() < deadline, "startup")
                match = re.search(
                    re.escape(base) + r"/[^\s#]*#dnonce=[\w-]+",
                    log.read_text(encoding="utf-8", errors="replace"),
                )
                if match:
                    break
                time.sleep(0.1)
            soak.SA._assert_auth_enforced(base, Path(env["TAVOTTO_DATA_DIR"]), port)
            try:
                with urllib.request.urlopen(base + ENDPOINT, data=b"{}", timeout=5):
                    raise rr.CheckError("unguarded_probe")
            except urllib.error.HTTPError as exc:
                rr.require(exc.code == 401, "probe_auth")
                status["deny"] = exc.code
            entry = tmp / "local.html"
            entry.write_text(
                '<meta name="referrer" content="no-referrer"><script>location.replace('
                + json.dumps(match[0]).replace("<", "\\u003c")
                + ")</script>",
                encoding="utf-8",
            )
            front = subprocess.Popen(
                [
                    str(browser),
                    "--headless",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-extensions",
                    "--disable-breakpad",
                    "--disable-sync",
                    "--disable-dev-shm-usage",
                    "--disable-background-timer-throttling",
                    "--disable-renderer-backgrounding",
                    "--window-size=1400,900",
                    f"--user-data-dir={tmp / 'profile'}",
                    entry.as_uri(),
                ],
                env=env,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )
            # Advance only when the browser supplies the next event. Keep the driver
            # out of the page and sample complete process trees independently.
            events.touch(exist_ok=True)
            deadline = time.monotonic() + 150
            with events.open(encoding="utf-8") as reader:
                while True:
                    rr.require(not stop.exists(), "cancelled")
                    rr.require(time.monotonic() < deadline, "missing_checkpoint")
                    metrics = observe(child, front, observed)
                    append(samples, {"metrics": metrics, "load_1m": os.getloadavg()[0]})
                    position = reader.tell()
                    line = reader.readline()
                    while line.endswith("\n"):
                        item = json.loads(line)
                        deadline = time.monotonic() + PERIOD_MS / 1000 + 90
                        if item["event"] in ("cycle", "failed", "done"):
                            print(item["event"], item.get("i"), item.get("reason", ""), flush=True)
                        if item["event"] in ("failed", "done"):
                            return
                        position = reader.tell()
                        line = reader.readline()
                    reader.seek(position)
                    time.sleep(2)
        finally:
            if front and front.poll() is None:
                front.terminate()
                try:
                    front.wait(15)
                except subprocess.TimeoutExpired:
                    front.kill()
                    front.wait(10)
                    status["browser_killed"] = True
            if child.poll() is None:
                try:
                    soak.SA._post(base + "/api/shutdown", {}, timeout=60)
                    child.wait(15)
                    status["shutdown"] = child.returncode == 0
                except Exception:
                    child.kill()
                    child.wait(10)
            for _ in range(20):
                survivors = [pid for pid, born in observed if soak._birth(pid) == born]
                if not survivors:
                    break
                time.sleep(0.25)
            status["survivors"] = len(survivors)


def valid_ms(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def verify_window(samples, end, check):
    """Inspect the final minute only, after this cycle has completed all work."""
    window = [s for s in samples if 0 <= end - s["ms"] < SETTLE_MS and s["metrics"]]
    times = [end - SETTLE_MS, *(s["ms"] for s in window), end]
    check(
        len(window) >= 20 and max(b - a for a, b in zip(times, times[1:])) <= 10_000,
        "missing_memory",
    )
    if not window:
        return None
    rows = [s["metrics"] for s in window]
    check(
        all(
            r["app"] >= 2
            and r["browser"] >= 2
            and r["app"] + r["browser"] == r["processes"]
            and sum(r[k] for k in ROLE_MEMORY) == r["pss_kib"] <= r["rss_kib"]
            and all(type(r[k]) is int and r[k] > 0 for k in RESOURCES)
            for r in rows
        ),
        "process_coverage",
    )
    return {k: statistics.median(r[k] for r in rows) for k in RESOURCES}


def validate(events, samples, status, *, smoke=False):
    """Missing observations and partial runs are failures. Short integration runs never qualify."""
    cycles, warmup = (2, 1) if smoke else (CYCLES, WARMUP)
    result = {"smoke": smoke, "failures": [], "cycles": cycles, "qualified": False}
    failed = result["failures"]

    def check(ok, label):
        if not ok and label not in failed:
            failed.append(label)

    def science(row):
        check(row["vertices"] == [36, 32] and row["glyphs"] == 17, "science")

    def checkpoint(row, size):
        science(row)
        check(row["size"] == size, "persisted_size")
        for name, expected in (
            ("objects", 1),
            ("history", 0),
            ("svg", 1),
            ("png", 0),
            ("byKey", 1),
            ("latest", 1),
        ):
            check(row[name] == expected, "retained_" + name)

    check(status == {"deny": 401, "shutdown": True, "survivors": 0}, "auth_or_cleanup")
    names = [("start", None)]
    for i in range(-warmup, cycles):
        names.extend((event, i) for event in ("edits", "interrupt", "stable"))
        if i >= 0:
            names.append(("cycle", i))
    names.append(("done", None))
    if [(e["event"], e.get("i")) for e in events] != names:
        failed.append("incomplete_or_repeated_cycle")
        return result
    science(events[0])
    counts = [e["workers"] for e in events]
    check(
        all(0 <= c["live"] <= c["capacity"] and c["capacity"] > 0 for c in counts), "worker_limit"
    )
    result["peak_live_at_checkpoints"] = max(c["live"] for c in counts)
    times = [e["ms"] for e in events]
    for name, timeline in (("clock", times), ("sample_clock", [s["ms"] for s in samples])):
        check(
            all(map(valid_ms, timeline)) and all(b > a for a, b in zip(timeline, timeline[1:])),
            name,
        )
    origin = next(e["ms"] for e in events if e.get("i") == -1 and e["event"] == "stable")
    size = [9, 9]
    readings = []
    faults = []
    windows = []
    stable = []
    tasks = []
    current, want = 0, 0
    for event in events[1:-1]:
        i = event["i"]
        sequence = i + warmup
        kind = event["event"]
        if kind == "edits":
            current = sequence % 2
            check(len(event["edits"]) == EDITS, "edit_count")
            for j, edit in enumerate(event["edits"]):
                target = (95 + (sequence * 7 + j // 2 * 3) % 19 + (30 if j % 2 else 0)) / 10
                check(edit["prior"] == size[current] and edit["target"] == target, "edit_sequence")
                size[current] = target
                check(edit["requests"] == 1 and edit["status"] == 200, "render_count")
                science(edit)
                for key in METRICS:
                    val = edit[key]
                    check(type(val) in (float, int) and math.isfinite(val) and val > 0, "timing")
                check(
                    edit["ink"] <= edit["exact"] <= edit["nextFrame"]
                    and edit["gap"] <= edit["nextFrame"]
                    and edit["http"] <= edit["exact"],
                    "timing_order",
                )
                if i >= 0:
                    readings.append(edit)
        elif kind == "interrupt":
            row = event["fault"]
            check(row["index"] == sequence and row["seed"] == rr.SEED + sequence, "fault_sequence")
            check(row["input_sha256"] == rr.digest(rr.chart(rr.SEED + sequence)), "fault_input")
            check(
                re.fullmatch(r"[0-9a-f]{64}", row["clean_sha256"])
                and row["recovered_sha256"] == row["clean_sha256"]
                and row["phase"] in ("draw_start", "first_series", "draw_end")
                and row["detect_ms"] + row["begin_recovery_ms"] <= row["recovery_ms"] + 1e-6
                and row["dispatches"] == row["acquisitions"] == 2,
                "recovery_output",
            )
            check(0 < row["live"] <= row["capacity"], "worker_limit")
            faults.append(row)
        elif kind == "stable":
            check(event["current"] == current, "project_sequence")
            want = size[1 - current]
            checkpoint(event["state"], want)
            stable = event
        elif kind == "cycle":
            checkpoint(event["state"], want)
            check(
                all(
                    len(t) == 2 and valid_ms(t[0]) and valid_ms(t[1]) and t[1] >= 50
                    for t in event["tasks"]
                ),
                "long_task",
            )
            tasks.extend(t[1] for t in event["tasks"])
            if smoke:
                continue
            end = event["ms"]
            due = (i + 1) * PERIOD_MS
            check(end - stable["ms"] >= SETTLE_MS, "insufficient_settling")
            # Both timestamps cover this particular period. A final long idle
            # wait cannot disguise a burst of operations at the beginning.
            check(
                valid_ms(event["elapsed"]) and due - LEAD_MS - 1 <= event["elapsed"] <= due,
                "browser_period",
            )
            check(due - LEAD_MS - 1000 <= end - origin <= due + 1000, "server_period")
            window = verify_window(samples, end, check)
            if window:
                windows.append(window)

    done = events[-1]
    check(size == done["sizes"], "last_edit")
    checkpoint(done["state"], size[current])
    check(samples and any(s["metrics"] for s in samples), "no_sampling")
    check(len(readings) == cycles * EDITS, "missing_edits")
    stats = rr.summarize(faults, "draw")
    failed.extend("fault_" + k for k in rr.failures(stats, "draw", cycles + warmup))
    result.update(
        edits=len(readings),
        faults=stats,
        elapsed_ms=done["elapsed"],
        frame_observations={k: rr.percentiles([r[k] for r in readings]) for k in METRICS},
        long_tasks=rr.percentiles(tasks),
        retained=windows,
    )
    if smoke:
        return result
    # Require independent clocks on both sides of the loopback connection.
    minimum = CYCLES * PERIOD_MS
    check(
        valid_ms(done["elapsed"]) and done["elapsed"] >= minimum and done["ms"] - origin >= minimum,
        "elapsed",
    )
    check(result["frame_observations"]["ink"]["p95"] <= INK_LIMIT_MS, "ink_p95")
    check(result["frame_observations"]["nextFrame"]["p95"] <= HOT_P95_LIMIT_MS, "hot_p95")
    check(len(windows) == cycles, "incomplete_memory")
    drift = {}
    for series, width, metrics, key in (
        (readings, 100, METRICS, "p95"),
        (windows, 10, RESOURCES, "p50"),
    ):
        if len(series) < 2 * width:
            failed.append("insufficient_windows")
            continue
        for metric in metrics:
            head, tail = [
                rr.percentiles([row[metric] for row in group])
                for group in (series[:width], series[-width:])
            ]
            check(
                head[key] > 0 and tail[key] * 100 <= head[key] * (100 + soak.DRIFT_LIMIT_PCT),
                "drift_" + metric,
            )
            drift[metric] = {
                "before": head,
                "after": tail,
                "percent": (tail[key] / head[key] - 1) * 100 if head[key] else None,
            }
    # A rising median in every single ten-cycle block also fails under 10%.
    for k in ("pss_kib", *ROLE_MEMORY):
        blocks = [
            statistics.median(w[k] for w in windows[i : i + 10]) for i in range(0, len(windows), 10)
        ]
        if len(blocks) == CYCLES // 10:
            check(not all(b > a for a, b in zip(blocks, blocks[1:])), "continuous_" + k)
    result["drift"] = drift
    result["qualified"] = not failed
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", type=Path, required=True)
    parser.add_argument("--browser", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--smoke", action="store_true", help="integration check only; never qualifies"
    )
    parser.add_argument("--serve", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    web = args.web.resolve()
    if args.serve:
        serve(args.serve, web, args.port, args.smoke)
        return 0
    if not args.out or not args.browser or not soak._supported() or not SUPERVISOR.is_file():
        parser.error("requires --out, --browser, Linux /proc and the release supervisor")
    if args.smoke and os.environ.get("LAB_MODE") in {"weekly", "release"}:
        parser.error("smoke cannot qualify")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    browser = args.browser.resolve()
    status = {}
    report = {
        **run_metadata(),
        "sources": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                Path(__file__),
                Path(rr.__file__),
                rr.CLEAN,
                rr.INTERRUPT,
                ROOT / "src/tavotto/engine/pool.py",
                ROOT / "src/tavotto/engine/chartprocess.py",
            )
        },
        "status": status,
        "smoke": args.smoke,
        "qualified": False,
        "browser": subprocess.check_output(
            [str(browser), "--version"], text=True, timeout=10
        ).strip(),
        "web": rr.digest(
            {
                p.relative_to(web).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in web.rglob("*")
                if p.is_file()
            }
        ),
        "workerd": hashlib.sha256(SUPERVISOR.read_bytes()).hexdigest(),
    }
    try:
        with tempfile.TemporaryDirectory(prefix="tavotto-mixed-") as work:
            tmp = Path(work)
            try:
                launch(tmp, web, browser, args.smoke, status, out.parent / "control" / "stop")
            finally:
                for name in ("events.jsonl", "resources.jsonl"):
                    if (tmp / name).is_file():
                        shutil.copyfile(tmp / name, out / name)
        report.update(
            validate(
                read_rows(out / "events.jsonl"),
                read_rows(out / "resources.jsonl"),
                status,
                smoke=args.smoke,
            )
        )
    except Exception as exc:
        report["failures"] = [getattr(exc, "code", None) or type(exc).__name__]
        raise
    finally:
        (out / "report.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    print("Browser soak", report["failures"], "qualified", report["qualified"])
    return int(bool(report["failures"]) or not (args.smoke or report["qualified"]))


if __name__ == "__main__":
    sys.exit(main())
