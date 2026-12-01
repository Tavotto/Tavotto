"""被测 agent（opencode / Codex CLI）的子进程：跑在自己的进程组里，退出或超时后整组结束。

单独成一个模块：这里起的是**编码 agent**，不是 Tavotto 实例——它们只经 stdio 连 Tavotto MCP，不打本机 HTTP；
harness 访问 Tavotto 一律经测试夹具起的 sidecar（凭据由夹具处理）。
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path


def run_agent_group(cmd: list[str], cwd: Path, env: dict, out, timeout: int) -> bool:
    """在自己的进程组里跑被测 agent，返回是否超时。超时（或任何退出）后把**整个进程组**结束掉再返回：
    `subprocess.run(timeout=…)` 只杀直接子进程，agent 起的 shell / 安装 / MCP 还活着会和随后的判分、清包抢着改项目
    与共享解释器，污染后面的运行（#2477 Codex 评审复现过）。"""
    proc = subprocess.Popen(  # noqa: S603
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=out,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        for sig, grace in ((signal.SIGTERM, 10), (signal.SIGKILL, 10)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                continue
            # 直接子进程退了，组里的后代可能还在：再探一次组是否已空
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(1)
    return timed_out
