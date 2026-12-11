"""请求超时的现场（#2775）：服务当时在做哪一步、是停住还是只是慢。

请求迟迟没有回应时就开始隔一段时间记一次，超时之后再补两次：R 写回工作目录走到了哪一步、服务的每个子进程用了
多少 CPU，最后附服务日志末尾。两次之间什么都不动 = 停住；有东西在动 = 慢。只取证：不改变超时，也不改变用例的
结论；请求按时回来就什么都不打印。

为什么等待中途就要记：第一次抓到的现场里，重放在超时前就已经做完，只在超时后看，看不出时间花在哪。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

#: 请求发出后第几秒还没回应就记一次；超时之后第几秒再各记一次。
WAITING_S = (45, 75, 105)
AFTER_S = (0, 20)
_LOG_TAIL = 4000


def _windows_cpu(win32, pid: int) -> str:
    """进程已用的 CPU；打不开（权限不够 / 刚退出）就写「?」，别让一个进程毁掉整张表。"""
    handle = win32.kernel32.OpenProcess(win32.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return "?"
    try:
        times = [win32.FILETIME() for _ in range(4)]
        if not win32.kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return "?"
        return f"{sum((t.hi << 32) | t.lo for t in times[2:]) / 1e7:.2f}s"
    finally:
        win32.kernel32.CloseHandle(handle)


def _processes() -> list[tuple[int, int, str, str]]:
    """本机每个进程的 (pid, 父 pid, 名字, 已用 CPU)。

    Windows 上直接问系统，不经 PowerShell / WMI：2026-12-11 在 Windows Lab 的非管理员会话里那条命令会失败。
    """
    if sys.platform == "win32":
        from desktop_windows import _win32

        return [(p.pid, p.ppid, p.name, _windows_cpu(_win32, p.pid)) for p in _win32.processes()]
    listing = subprocess.run(
        ["ps", "-Ao", "pid=,ppid=,time=,comm="],
        capture_output=True,
        check=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    ).stdout
    rows = [line.split(None, 3) for line in listing.splitlines()]
    return [(int(r[0]), int(r[1]), os.path.basename(r[3]), r[2]) for r in rows if len(r) == 4]


def _process_tree(root: int) -> list[str]:
    rows = _processes()
    family = {root}
    while more := {pid for pid, parent, *_ in rows if parent in family} - family:
        family |= more
    return [
        f"  pid={pid} parent={parent} cpu={cpu} {name}"
        for pid, parent, name, cpu in sorted(rows)
        if pid in family
    ]


def _workspaces(work: Path, now: float) -> list[str]:
    """R 写回的临时工作目录：每一步都会留下自己的文件，看到哪个就走到了哪一步。"""
    lines = []
    for folder in sorted(work.rglob("ggplot-source/replay-*")):
        lines.append(f"  {folder.name}/")
        for entry in sorted(folder.iterdir()):
            info = entry.stat()
            size = f"{sum(1 for _ in entry.rglob('*'))} 项" if entry.is_dir() else info.st_size
            lines.append(f"    {entry.name}  {size}  {now - info.st_mtime:.0f} 秒前改动")
    return lines or ["  （没有正在进行的 R 写回）"]


def _section(title: str, collect) -> list[str]:
    # 工作目录随时会被服务删掉；取证失败不能盖住原来的超时。
    try:
        return [title, *collect()]
    except Exception as exc:
        return [title, f"  取不到：{type(exc).__name__}: {exc}"]


class Watch:
    """盯着一个请求：`with` 里请求按时回来就安静结束，超时由调用方 `report()`。"""

    def __init__(self, path: str, timeout: float, pid: int, work: Path, log_path: Path) -> None:
        self.path, self.timeout, self.pid = path, timeout, pid
        self.work, self.log_path = work, log_path
        self._samples: list[str] = []
        self._answered = threading.Event()

    def __enter__(self) -> Watch:
        due = [after for after in WAITING_S if after < self.timeout]
        if due:
            threading.Thread(target=self._wait, args=(due, time.monotonic()), daemon=True).start()
        return self

    def __exit__(self, *_exc) -> None:
        self._answered.set()

    def _wait(self, due: list[float], started: float) -> None:
        for after in due:
            if self._answered.wait(max(0.0, started + after - time.monotonic())):
                return
            self._samples.append(self._sample(f"-- 等待中，第 {after:g} 秒"))

    def _sample(self, title: str) -> str:
        lines = [title]
        lines += _section("R 写回工作目录：", lambda: _workspaces(self.work, time.time()))
        lines += _section("服务进程与子进程：", lambda: _process_tree(self.pid))
        return "\n".join(lines)

    def report(self) -> None:
        """打到标准输出：pytest 只在用例失败时显示它。"""
        timed_out = time.monotonic()
        print(f"\n== 请求 {self.path} 在 {self.timeout:g} 秒内没有回应（#2775） ==")
        print("\n".join(self._samples), flush=True)
        for after in AFTER_S:
            time.sleep(max(0.0, timed_out + after - time.monotonic()))
            print(self._sample(f"-- 超时后 {after:g} 秒"), flush=True)
        log = _section(
            "服务日志末尾：",
            lambda: [self.log_path.read_text("utf-8", errors="replace")[-_LOG_TAIL:]],
        )
        print("\n".join(log), flush=True)
