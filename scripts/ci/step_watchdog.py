#!/usr/bin/env python3
"""给一个 CI 步骤加「有界时间 + 超时前取证 + 清场后重试一次」（issue #1911）。

背景：发行构建的「构建前端 + workerd + sidecar」在 macos-26-intel 腿上偶发挂死到 job 超时
（正常 6–10 分钟、实际挂了约 50 分钟），日志事后取不回来，不知道挂在哪一段。本脚本把那一步包起来：

1. 子进程放进自己的会话（进程组），超过 `--timeout-min` 视为挂死；
2. **杀之前**取证：`ps` 进程树、`df -h`，macOS 上对存活最久的几个后代 `sample <pid> 5`；
   全文写进 `--diag-dir`（由 workflow 在 `if: always()` 里传成 artifact），同时打进日志；
3. 只杀「自己起的」：子进程的后代（ps 的 ppid 链）+ 它自己的进程组，先 SIGTERM、再 SIGKILL；
4. 清掉 `--clean` 指的半成品，原地重试，总共 `--attempts` 次（默认 2 = 重试一次）；
5. 最后一次仍超时 → `::error::` 并以 124 退出。

只对**超时**重试：命令自己失败（非零退出）原样透传、不重试——真编译错误重跑一遍只会
把红灯延后。`--timeout-min 0` = 不设看门狗，直接 exec 透传（Windows 腿走这条）。

用法：
    step_watchdog.py --timeout-min 20 --diag-dir "$RUNNER_TEMP/diag" \
        --clean dist/Tavotto --clean build -- python scripts/build_desktop.py --skip-tauri
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

EXIT_TIMEOUT = 124  # 与 coreutils `timeout` 同一个约定
KILL_GRACE_SECONDS = 10.0
PS_COLUMNS = "pid,ppid,etime,stat,command"


def now() -> str:
    return time.strftime("%H:%M:%S")


def parse_etime(text: str) -> int:
    """`ps` 的 etime（`[[dd-]hh:]mm:ss`）→ 秒。读不懂返回 0。"""
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", text.strip())
    if not m:
        return 0
    days, hours, mins, secs = (int(g) if g else 0 for g in m.groups())
    return ((days * 24 + hours) * 60 + mins) * 60 + secs


def snapshot_processes() -> list[dict]:
    """当前全部进程：`{pid, ppid, etime(秒), stat, command}`。ps 不可用时返回空表。"""
    try:
        out = subprocess.run(
            ["ps", "-axo", PS_COLUMNS],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    procs = []
    for line in out.splitlines()[1:]:
        parts = line.split(None, 4)
        if len(parts) < 5 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        procs.append(
            {
                "pid": int(parts[0]),
                "ppid": int(parts[1]),
                "etime": parse_etime(parts[2]),
                "stat": parts[3],
                "command": parts[4],
            }
        )
    return procs


def descendants(root_pid: int, procs: list[dict]) -> list[dict]:
    """root_pid 的全部后代（不含它自己），沿 ppid 链往下找。"""
    children: dict[int, list[dict]] = {}
    for p in procs:
        children.setdefault(p["ppid"], []).append(p)
    found: list[dict] = []
    stack = [root_pid]
    seen = {root_pid}
    while stack:
        for child in children.get(stack.pop(), []):
            if child["pid"] not in seen:
                seen.add(child["pid"])
                found.append(child)
                stack.append(child["pid"])
    return found


def _capture(cmd: list[str], timeout: float) -> str:
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"（{' '.join(cmd)} 失败：{exc}）\n"
    return (r.stdout or "") + (r.stderr or "")


def collect_diagnostics(
    root_pid: int, attempt: int, diag_dir: Path, sample_top: int, sample_secs: int
) -> Path:
    """杀之前取证：进程树 + 磁盘 +（macOS）对最久的几个后代 sample。返回主报告路径。"""
    diag_dir.mkdir(parents=True, exist_ok=True)
    report = diag_dir / f"attempt-{attempt}.txt"
    procs = snapshot_processes()
    kids = sorted(descendants(root_pid, procs), key=lambda p: p["etime"], reverse=True)
    lines = [
        f"# 看门狗取证 第 {attempt} 次尝试  {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"# 被监视进程 pid={root_pid}，后代 {len(kids)} 个（按已运行时长降序）",
        "",
        "## ps -axo " + PS_COLUMNS + "（全机；后代见下一节）",
        _capture(["ps", "-axo", PS_COLUMNS], 30),
        "## 后代进程",
        *[
            f"{p['pid']:>7} {p['ppid']:>7} {p['etime']:>6}s {p['stat']:<4} {p['command']}"
            for p in kids
        ],
        "",
        "## df -h",
        _capture(["df", "-h"], 30),
    ]
    sampled: list[Path] = []
    if sys.platform == "darwin":
        for p in kids[:sample_top]:
            out = _capture(["sample", str(p["pid"]), str(sample_secs)], sample_secs + 60)
            target = diag_dir / f"attempt-{attempt}-sample-{p['pid']}.txt"
            target.write_text(out, encoding="utf-8")
            sampled.append(target)
            head = "\n".join(out.splitlines()[:40])
            lines += [
                "",
                f"## sample {p['pid']} {sample_secs}（前 40 行；全文见 {target.name}）",
                head,
            ]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"::group::看门狗取证（第 {attempt} 次尝试，pid {root_pid}）", flush=True)
    print(report.read_text(encoding="utf-8"), flush=True)
    print("::endgroup::", flush=True)
    return report


def kill_own_tree(proc: subprocess.Popen, victims: list[int]) -> None:
    """只杀自己起的：已记下的后代 pid + 子进程的进程组。先 TERM 后 KILL。"""
    pgid = None
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pass

    def send(sig: int) -> None:
        if pgid is not None:
            try:
                os.killpg(pgid, sig)
            except OSError:
                pass
        for pid in [*victims, proc.pid]:
            try:
                os.kill(pid, sig)
            except OSError:
                pass

    send(signal.SIGTERM)
    deadline = time.monotonic() + KILL_GRACE_SECONDS
    while time.monotonic() < deadline:
        alive = [pid for pid in [*victims, proc.pid] if _alive(pid)]
        if proc.poll() is not None and not alive:
            return
        time.sleep(0.2)
    send(getattr(signal, "SIGKILL", signal.SIGTERM))
    try:
        proc.wait(timeout=KILL_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def _alive(pid: int) -> bool:
    if os.name == "nt":  # Windows 上 os.kill(pid, 0) 会终止进程（#523）；本看门狗只在 macOS 腿用
        raise NotImplementedError("step_watchdog 只支持 POSIX")
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # 僵尸进程 kill(0) 也成功；父进程是本脚本的子进程在 poll() 后已回收，其余后代由 init 回收
    stat = _capture(["ps", "-o", "stat=", "-p", str(pid)], 10).strip()
    return bool(stat) and not stat.startswith("Z")


def clean_paths(paths: list[str]) -> None:
    for raw in paths:
        p = Path(raw)
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.exists() or p.is_symlink():
                p.unlink()
            else:
                continue
            print(f"* 清理半成品：{raw}", flush=True)
        except OSError as exc:
            print(f"::warning::清理 {raw} 失败：{exc}", flush=True)


def run_attempt(cmd: list[str], timeout_s: float) -> tuple[int | None, subprocess.Popen]:
    """返回 (退出码 | None=超时, proc)。超时时 proc 仍活着，由调用方取证后再杀。"""
    proc = subprocess.Popen(cmd, start_new_session=True)  # noqa: S603
    try:
        return proc.wait(timeout=timeout_s), proc
    except subprocess.TimeoutExpired:
        return None, proc


def main(argv: list[str] | None = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    if "--" not in args_in:
        print("::error::step_watchdog.py 缺少 `--` 与被包装的命令", flush=True)
        return 2
    cut = args_in.index("--")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--timeout-min", type=float, required=True, help="单次尝试的上限（分钟）；0 = 不设"
    )
    ap.add_argument("--attempts", type=int, default=2, help="总尝试次数（默认 2 = 超时后重试一次）")
    ap.add_argument("--diag-dir", default="", help="取证输出目录（workflow 在 always() 里上传）")
    ap.add_argument("--clean", action="append", default=[], help="重试前清掉的半成品（可重复）")
    ap.add_argument("--label", default="步骤", help="日志里的名字")
    ap.add_argument("--sample-top", type=int, default=3, help="macOS：对最久的前 N 个后代 sample")
    ap.add_argument("--sample-secs", type=int, default=5)
    args = ap.parse_args(args_in[:cut])
    cmd = args_in[cut + 1 :]
    if not cmd:
        print("::error::step_watchdog.py 没有被包装的命令", flush=True)
        return 2

    if args.timeout_min <= 0:
        print(f"[watchdog] {now()} {args.label}：未设看门狗，直接运行", flush=True)
        return subprocess.run(cmd, check=False).returncode  # noqa: S603
    if os.name == "nt":
        print("::error::step_watchdog.py 只支持 POSIX（进程组 / ps）", flush=True)
        return 2

    timeout_s = args.timeout_min * 60
    diag_dir = Path(args.diag_dir) if args.diag_dir else None
    attempts = max(1, args.attempts)
    for attempt in range(1, attempts + 1):
        print(
            f"[watchdog] {now()} {args.label}：第 {attempt}/{attempts} 次尝试开始"
            f"（上限 {args.timeout_min:g} 分钟）",
            flush=True,
        )
        started = time.monotonic()
        rc, proc = run_attempt(cmd, timeout_s)
        if rc is not None:
            took = time.monotonic() - started
            print(
                f"[watchdog] {now()} {args.label}：第 {attempt} 次尝试退出码 {rc}（{took:.0f}s）",
                flush=True,
            )
            if rc != 0 and attempt > 1:
                print(f"::error::{args.label}：重试后仍失败（退出码 {rc}，不是超时）", flush=True)
            return rc
        # 超时：先取证，再杀。
        print(
            f"::warning::{args.label}：第 {attempt} 次尝试超过 {args.timeout_min:g} 分钟仍未结束，"
            "判为挂死，先取证再终止",
            flush=True,
        )
        victims = [p["pid"] for p in descendants(proc.pid, snapshot_processes())]
        if diag_dir is not None:
            try:
                collect_diagnostics(proc.pid, attempt, diag_dir, args.sample_top, args.sample_secs)
            except Exception as exc:  # noqa: BLE001 - 取证失败不能挡住终止与重试
                print(f"::warning::取证失败：{exc}", flush=True)
        kill_own_tree(proc, victims)
        if attempt < attempts:
            clean_paths(args.clean)
            print(f"[watchdog] {now()} {args.label}：清场完毕，原地重试", flush=True)
    print(
        f"::error title={args.label}挂死::连续 {attempts} 次尝试都超过 {args.timeout_min:g} 分钟"
        "未结束（issue #1911）。诊断见 artifact build-hang-diag-*。",
        flush=True,
    )
    return EXIT_TIMEOUT


def _force_utf8() -> None:
    """Windows 上输出被捕获时 stdout/stderr 会退回本地代码页，中文直接炸掉；钉成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    _force_utf8()
    sys.exit(main())
