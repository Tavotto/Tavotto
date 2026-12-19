"""冻结包启动故障注入（规则 docs/rules/ci/windows-lab.md「启动故障注入（`startup-fault`）」，TVD-3HE6）。

    python scripts/winlab/startup_fault_driver.py --dist <解好的 Tavotto 目录> --repo <检出根> --work <一次性目录> \\
        --out <证据目录> --mode all|dll-corrupt|data-corrupt|kill-mid-import|deny-load

由 `agent.run_startup_fault_task` 在 Lab 的 venv 里拉起。被验对象是 CI 上传的冻结 sidecar（`windows-exe-dist-shard1`），
本驱动照壳的样子起它（`Tavotto.exe --desktop-sidecar`、stdin 管道、stdout / stderr 一起重定向进 `sidecar.log`，
见 `src-tauri/src/sidecar.rs`），只看壳会看的东西：`sidecar.log` 里的启动阶段标记与出错类别标记、退出码。

场景（先跑 `baseline`：原样的包能起到 `serving`，否则后面的结论没有意义）：

- `dll-corrupt`：把 `_lzma.pyd`（`app.py` 顶层 `import lzma`，落在 `interpreter` 与 `imports_done` 之间；两个分类模块
  `startupphase` / `bridgeboot` 不碰它）的 PE 头改坏 → 期望 `dll_load`、退出码 1；
- `data-corrupt`（TVD-T56B）：把导入期要读的 `ai_catalog.json` 清零 → 期望 `other`、退出码 1，且细节行说得出
  `ValueError` 与 `tavotto.engine.ai_catalog`；
- `kill-mid-import`：看到 `interpreter` 标记、还没到 `imports_done` 时从外部结束进程（TerminateProcess，退出码 1，
  与 `taskkill /F` 相同）→ 期望没有任何出错类别标记（壳记 `none`）、最后阶段 `interpreter`；
- `deny-load`：给本账户在同一个 `.pyd` 上加一条拒绝读取 / 执行的 ACL → 期望 `dll_load`（LoadLibrary 返回拒绝访问）、退出码 1。

**只改本次拷贝**：包先整份拷进 `--work`，故障只打在拷贝上，每个场景结束还原（ACL 先撤再删）；解包缓存从不改。
壳一侧怎么把标记写进诊断包、救援页给哪句话，不在冻结包上验（由 `cargo test` 的单测覆盖），这里按壳的同一条规则
（只认整行、类别在闭集里、取最后一个）从日志算出壳会记的值。系统级的应用程序控制策略（WDAC / 智能应用控制，`os_policy`）
要改系统配置，不在这里模拟。

输出：最后一行 stdout 是 JSON 报告；每个场景的 `sidecar.log` 拷进 `--out`（含本机路径，只留在 Lab）。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

# 执行器把 stdout / stderr 重定向进日志：Lab 是 cp936，报告里带中文路径或异常原文时不钉 UTF-8 就会编码失败
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

MODES = ("all", "dll-corrupt", "data-corrupt", "kill-mid-import", "deny-load")
FAULTS = ("dll-corrupt", "data-corrupt", "kill-mid-import", "deny-load")
#: 故障打在这个扩展模块上：`app.py` 顶层 `import lzma`；`shutil` 对它的导入包在 try 里，吞掉第一次失败
VICTIM = "_lzma.pyd"
#: `data-corrupt` 打在这份数据文件上（相对包根）
DATA_VICTIM = "_internal/tavotto/engine/ai_catalog.json"
#: 场景 → 期望的细节行（去掉前缀）
EXPECT_DETAIL = {"data-corrupt": "ValueError,-,-,tavotto.engine.ai_catalog"}
#: 场景 → (期望的出错类别, 期望的最后阶段或 None)
EXPECT: dict[str, tuple[str, str | None]] = {
    "dll-corrupt": ("dll_load", None),
    "data-corrupt": ("other", "interpreter"),
    "kill-mid-import": ("none", "interpreter"),
    "deny-load": ("dll_load", None),
}
EXPECT_EXIT = 1
FAULT_TIMEOUT_S = 180
BASELINE_TIMEOUT_S = 300
KILL_ATTEMPTS = 3
POLL_S = 0.005
CREATE_NO_WINDOW = 0x0800_0000


def load_goldens(repo: Path) -> dict:
    """两侧同源的闭集都从仓库的 golden 读，不在这里手抄。"""
    g = repo / "tests" / "golden"
    err = json.loads((g / "desktop_startup_error.json").read_text(encoding="utf-8"))
    phase = json.loads((g / "desktop_startup_phase.json").read_text(encoding="utf-8"))
    return {
        "error_prefix": err["marker_prefix"],
        "kinds": tuple(err["kinds"]),
        "detail_prefix": err["detail_prefix"],
        "none": err["none_value"],
        "phase_prefix": phase["marker_prefix"],
        "phases": tuple(phase["phases"]),
    }


def read_markers(text: str, golden: dict) -> dict:
    """按壳的规则读日志：只认去掉行尾空白后整行是「前缀 + 闭集里的值」的行。"""
    phases: list[str] = []
    kind = golden["none"]
    detail = None
    for line in text.splitlines():
        line = line.rstrip()
        if line.startswith(golden["phase_prefix"]):
            name = line[len(golden["phase_prefix"]) :]
            if name in golden["phases"]:
                phases.append(name)
        elif line.startswith(golden["error_prefix"]):
            name = line[len(golden["error_prefix"]) :]
            if name in golden["kinds"]:
                kind, detail = name, None
        elif line.startswith(golden["detail_prefix"]) and kind != golden["none"] and detail is None:
            detail = line[len(golden["detail_prefix"]) :]
    last = phases[-1] if phases else golden["none"]
    return {"phases": phases, "last_phase": last, "kind": kind, "detail": detail}


def judge(scenario: str, markers: dict, exit_code: int | None) -> tuple[str, str]:
    """一个故障场景的结论：(passed|failed, 说明)。"""
    want_kind, want_phase = EXPECT[scenario]
    problems = []
    if markers["kind"] != want_kind:
        problems.append(f"kind={markers['kind']} (want {want_kind})")
    want_detail = EXPECT_DETAIL.get(scenario)
    if want_detail is not None and markers["detail"] != want_detail:
        problems.append(f"detail={markers['detail']} (want {want_detail})")
    if exit_code != EXPECT_EXIT:
        problems.append(f"exit_code={exit_code} (want {EXPECT_EXIT})")
    if want_phase is not None and markers["last_phase"] != want_phase:
        problems.append(f"last_phase={markers['last_phase']} (want {want_phase})")
    if problems:
        return "failed", "; ".join(problems)
    return (
        "passed",
        f"kind={markers['kind']} exit_code={exit_code} last_phase={markers['last_phase']}",
    )


def aggregate(scenarios: list[dict]) -> tuple[str, str]:
    """ADR 0131 闭集：有失败 = failed，有 error = error，没失败但有 skipped = skipped，全过才 passed。"""
    statuses = [s.get("status") for s in scenarios]
    if not scenarios:
        return "error", "no scenario ran"
    brief = ", ".join(f"{s.get('id')}={s.get('status')}" for s in scenarios)
    for status in ("error", "failed", "skipped"):
        if status in statuses:
            return status, brief
    if all(s == "passed" for s in statuses):
        return "passed", brief
    return "error", brief


def _long(p: Path) -> str:
    s = str(p.resolve())
    if os.name == "nt" and not s.startswith("\\\\?\\"):
        return "\\\\?\\" + s
    return s


#: 刚解出来的包会被 Defender 实时扫描占住（WinError 32，Lab 实测）：逐个文件等一会儿再拷
COPY_RETRIES = 20
COPY_RETRY_S = 1.5


def retrying(fn):
    """Defender 扫描、刚被结束的进程还没放开句柄：PermissionError 一律等一会儿再试，最后一次照抛。"""
    for i in range(COPY_RETRIES):
        try:
            return fn()
        except PermissionError:
            if i == COPY_RETRIES - 1:
                raise
            time.sleep(COPY_RETRY_S)
    return None


def copy_retrying(src: str, dst: str) -> str:
    return retrying(lambda: shutil.copy2(src, dst))


def corrupt_header(victim: Path) -> None:
    """改掉 PE 头的 "MZ"：LoadLibrary 报「不是有效的 Win32 应用程序」。"""

    def write() -> None:
        os.chmod(victim, stat.S_IREAD | stat.S_IWRITE)
        with open(victim, "r+b") as fh:
            fh.write(b"XX")

    retrying(write)


def find_victim(dist: Path) -> Path | None:
    hits = sorted(dist.rglob(VICTIM))
    return hits[0] if hits else None


def isolated_env(base: dict, work: Path, handshake: Path) -> dict:
    """一次性的配置 / 数据目录；遥测、期刊同步、诊断上传、联系作者硬关。"""
    env = dict(base)
    for k in ("TAVOTTO_CONFIG_DIR", "TAVOTTO_DATA_DIR"):
        env.pop(k, None)
    cfg = work / "config"
    data = work / "data"
    cfg.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    env.update(
        {
            "TAVOTTO_CONFIG_DIR": str(cfg),
            "TAVOTTO_DATA_DIR": str(data),
            "TAVOTTO_NO_TELEMETRY": "1",
            "TAVOTTO_NO_JOURNAL_SYNC": "1",
            "TAVOTTO_NO_DIAG_UPLOAD": "1",
            "TAVOTTO_NO_CONTACT": "1",
            "TAVOTTO_DESKTOP_HANDSHAKE": str(handshake),
            "TAVOTTO_NETWORK_REGION": "cn",
        }
    )
    return env


def hello_line() -> bytes:
    """壳写进 stdin 的首行（`src-tauri/src/sidecar.rs`）：引擎在 `imports_done` 之后读它，读不到就一直等。"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    msg = {"nonce": secrets.token_hex(16), "parent_pid": os.getpid(), "preferred_port": port}
    return (json.dumps(msg) + "\n").encode("ascii")


def launch(exe: Path, log_path: Path, env: dict) -> tuple[subprocess.Popen, object]:
    """照壳的样子起 sidecar：stdin 管道写一行 hello（壳靠管道判父进程还在），stdout / stderr 进同一个日志文件。"""
    log = open(log_path, "ab")  # noqa: SIM115 — 由调用方在进程结束后关
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        [str(exe), "--desktop-sidecar"],
        stdin=subprocess.PIPE,
        stdout=log,
        stderr=log,
        env=env,
        cwd=str(exe.parent),
        creationflags=flags,
    )
    try:
        proc.stdin.write(hello_line())
        proc.stdin.flush()
    except OSError:
        pass  # 进程一起来就退了（故障场景正是如此）：与壳一样，退出码与日志说明一切
    return proc, log


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            check=False,
            timeout=60,
        )
    with contextlib.suppress(OSError):
        proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=30)


def _finish(proc: subprocess.Popen, log) -> None:
    with contextlib.suppress(OSError):
        if proc.stdin:
            proc.stdin.close()
    log.close()


def run_until_exit(exe: Path, log_path: Path, env: dict, timeout_s: int) -> dict:
    t0 = time.monotonic()
    proc, log = launch(exe, log_path, env)
    try:
        proc.wait(timeout=timeout_s)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
    _finish(proc, log)
    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - t0, 2),
    }


def run_baseline(exe: Path, work: Path, out: Path, golden: dict, base_env: dict) -> dict:
    d = work / "baseline"
    d.mkdir(parents=True, exist_ok=True)
    log_path = d / "sidecar.log"
    env = isolated_env(base_env, d, d / "handshake.json")
    t0 = time.monotonic()
    proc, log = launch(exe, log_path, env)
    reached = False
    try:
        while time.monotonic() - t0 < BASELINE_TIMEOUT_S:
            if read_markers(_read(log_path), golden)["last_phase"] == "serving":
                reached = True
                break
            if proc.poll() is not None:
                break
            time.sleep(0.2)
    finally:
        exited_by_itself = proc.poll() is not None
        _kill_tree(proc)
        _finish(proc, log)
    markers = read_markers(_read(log_path), golden)
    _keep_log(log_path, out, "baseline")
    sc = {
        "id": "baseline",
        "seconds": round(time.monotonic() - t0, 2),
        "phases": markers["phases"],
        "kind": markers["kind"],
    }
    if reached:
        sc.update(status="passed", reason="reached serving")
    else:
        sc.update(
            status="error",
            reason=(
                f"unmodified package did not reach serving (last_phase={markers['last_phase']}, "
                f"exited_by_itself={exited_by_itself}, exit_code={proc.returncode})"
            ),
        )
    return sc


def _keep_log(log_path: Path, out: Path, name: str) -> None:
    with contextlib.suppress(OSError):
        shutil.copyfile(log_path, out / f"{name}-sidecar.log")


def _whoami_sid() -> str | None:
    try:
        r = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    parts = [p.strip().strip('"') for p in r.stdout.strip().split(",")]
    sid = parts[-1] if parts else ""
    return sid if sid.startswith("S-1-") else None


def _icacls(path: Path, *args: str) -> int:
    r = subprocess.run(["icacls", str(path), *args], capture_output=True, check=False, timeout=60)
    return r.returncode


def run_fault(
    scenario: str, exe: Path, victim: Path, work: Path, out: Path, golden: dict, base_env: dict
) -> dict:
    d = work / scenario
    d.mkdir(parents=True, exist_ok=True)
    log_path = d / "sidecar.log"
    env = isolated_env(base_env, d, d / "handshake.json")
    sc: dict = {"id": scenario, "expected": EXPECT[scenario][0]}
    if scenario == "data-corrupt":
        victim = exe.parent / DATA_VICTIM
        if not victim.is_file():
            return dict(sc, status="error", reason=f"{DATA_VICTIM} is not in the package")
    backup = d / (victim.name + ".orig")
    sid = None
    try:
        if scenario == "dll-corrupt":
            retrying(lambda: shutil.copyfile(victim, backup))
            corrupt_header(victim)
            run = run_until_exit(exe, log_path, env, FAULT_TIMEOUT_S)
        elif scenario == "data-corrupt":
            retrying(lambda: shutil.copyfile(victim, backup))
            retrying(lambda: victim.write_bytes(b"\0" * victim.stat().st_size))
            run = run_until_exit(exe, log_path, env, FAULT_TIMEOUT_S)
        elif scenario == "deny-load":
            sid = _whoami_sid()
            if sid is None:
                return dict(sc, status="error", reason="cannot read the current account SID")
            if _icacls(victim, "/deny", f"*{sid}:(RX)") != 0:
                sid = None
                return dict(sc, status="error", reason="icacls /deny failed")
            run = run_until_exit(exe, log_path, env, FAULT_TIMEOUT_S)
        else:
            run = _kill_mid_import(exe, log_path, env, golden, sc)
            if run is None:
                return sc
    finally:
        if (
            scenario == "deny-load"
            and sid is not None
            and _icacls(victim, "/remove:d", f"*{sid}") != 0
        ):
            sc["restore_error"] = "icacls /remove:d failed"
        if scenario in ("dll-corrupt", "data-corrupt") and backup.is_file():
            retrying(lambda: shutil.copyfile(backup, victim))
        _keep_log(log_path, out, scenario)
    markers = read_markers(_read(log_path), golden)
    sc.update(run)
    sc.update(phases=markers["phases"], last_phase=markers["last_phase"], kind=markers["kind"])
    sc["detail"] = markers["detail"]
    if run.get("timed_out"):
        sc.update(status="error", reason=f"sidecar still running after {FAULT_TIMEOUT_S}s")
    else:
        sc["status"], sc["reason"] = judge(scenario, markers, run.get("exit_code"))
    if sc.get("restore_error"):
        sc.update(status="error", reason=sc["restore_error"])
    return sc


def _kill_mid_import(exe: Path, log_path: Path, env: dict, golden: dict, sc: dict) -> dict | None:
    """看到 `interpreter`、还没到 `imports_done` 时从外部结束；窗口太短没抓到就重试，都没抓到记 skipped。"""
    attempts = []
    for i in range(KILL_ATTEMPTS):
        with contextlib.suppress(OSError):
            log_path.unlink()
        t0 = time.monotonic()
        proc, log = launch(exe, log_path, env)
        killed_at = None
        try:
            while time.monotonic() - t0 < FAULT_TIMEOUT_S:
                if proc.poll() is not None:
                    break
                phases = read_markers(_read(log_path), golden)["phases"]
                if phases and phases[-1] == "interpreter":
                    proc.terminate()  # Windows 上是 TerminateProcess(handle, 1)：与 taskkill /F 同一个退出码
                    killed_at = round(time.monotonic() - t0, 3)
                    break
                if len(phases) > 1:
                    break
                time.sleep(POLL_S)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=60)
        finally:
            if proc.poll() is None:
                _kill_tree(proc)
            _finish(proc, log)
        phases = read_markers(_read(log_path), golden)["phases"]
        attempts.append({"attempt": i + 1, "killed_at_s": killed_at, "phases": phases})
        if killed_at is not None and phases == ["interpreter"]:
            sc["attempts"] = attempts
            return {"exit_code": proc.returncode, "timed_out": False, "seconds": killed_at}
        _kill_tree(proc)
    sc.update(
        attempts=attempts,
        status="skipped",
        reason=f"import window too short to hit in {KILL_ATTEMPTS} attempts",
    )
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dist", required=True, type=Path)
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--mode", required=True, choices=MODES)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    golden = load_goldens(a.repo)
    report: dict = {"mode": a.mode, "victim": VICTIM, "scenarios": []}
    copy = a.work / "Tavotto"
    try:
        if copy.exists():
            shutil.rmtree(_long(copy))
        a.work.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        shutil.copytree(_long(a.dist), _long(copy), copy_function=copy_retrying)
        report["copy_seconds"] = round(time.monotonic() - t0, 1)
        exe = copy / "Tavotto.exe"
        victim = find_victim(copy)
        if not exe.is_file() or victim is None:
            report["error"] = f"package has no Tavotto.exe or {VICTIM}"
        else:
            report["victim_path"] = str(victim.relative_to(copy))
            base_env = dict(os.environ)
            baseline = run_baseline(exe, a.work, a.out, golden, base_env)
            report["scenarios"].append(baseline)
            if baseline["status"] == "passed":
                wanted = FAULTS if a.mode == "all" else (a.mode,)
                for scenario in wanted:
                    report["scenarios"].append(
                        run_fault(scenario, exe, victim, a.work, a.out, golden, base_env)
                    )
    except Exception as exc:  # noqa: BLE001 — 驱动自己出错也要交一份报告，不让执行器只看到退出码
        report["error"] = f"driver failed: {type(exc).__name__}: {exc}"[:500]
    finally:
        with contextlib.suppress(OSError):
            shutil.rmtree(_long(copy))
    report["result"], report["summary"] = (
        ("error", report["error"]) if report.get("error") else aggregate(report["scenarios"])
    )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
