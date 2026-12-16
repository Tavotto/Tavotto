"""桌面 sidecar 的「启动阶段」标记（TVD-DT76）。**纯标准库**：打包入口在 import 任何重模块之前就要用它。

握手超时（壳报 `sidecar_timeout`）时，壳只知道「60 秒内没写 ready」，分不出卡在哪一步。sidecar 在启动的几个关键点
往 fd 2 写一行 `TAVOTTO_STARTUP_PHASE=<阶段>`，壳超时后只读**本次启动新增**的日志，取最后一个合法标记进最小诊断包
（`failure.startup_phase`），一个都没有记 `none`（解释器根本没跑起来，多半是杀软在扫 / 拦）。

* 阶段名是闭集 [`PHASES`]，与壳（`src-tauri/src/sidecar/startup_phase.rs`）严格同源：两侧各读
  `tests/golden/desktop_startup_phase.json`，不读对方源码。
* 直接 `os.write(2, ...)`：不经 `sys.stderr`（Windows 窗口化冻结 exe 里它可能是 None，或已被改道进 app.log），
  也没有缓冲，进程被杀前写出的标记一定落进壳重定向的 `sidecar.log`。
* 只在 `--desktop-sidecar` 下写（[`enabled`]）；写失败一律吞掉——标记是诊断，不是启动的前提。

**启动出错类别**（TVD-3HE6）：握手前 sidecar 以未处理异常退出时，Windows 冻结产物的运行时钩子
（`packaging/rthooks/pyi_rth_tavotto_no_crash_dialog.py`）在写堆栈之前调 [`mark_error`]，往同一个 fd 2 写一行
`TAVOTTO_STARTUP_ERROR=<类别>`。堆栈本身在 `_redirect_streams` 之后进 app.log、不进最小诊断包；类别是闭集
[`ERROR_KINDS`]，不带异常原文 / 路径 / 模块名。壳（`src-tauri/src/sidecar/startup_error.rs`）只在 `sidecar_exited`
上读它，一个都没有记 `none`（没有 Python 层面的未处理异常：多半是被外部结束）。闭集与 `ERROR_MARKER_PREFIX` 是与壳的
严格同源对：两侧各读 `tests/golden/desktop_startup_error.json`。
"""

from __future__ import annotations

import os
import sys

MARKER_PREFIX = "TAVOTTO_STARTUP_PHASE="
#: 按启动先后排列。
PHASES = (
    "interpreter",  # 打包入口最早处，重 import 之前
    "imports_done",  # app 模块 import 完、参数解析后
    "housekeeping",  # 启动清扫段开始
    "pdf_backend",  # PDF 后端预热前
    "project_open",  # 恢复 / 打开项目前
    "serving",  # 绑定端口、写 ready 之前
)


def enabled(argv: list[str] | None = None) -> bool:
    return "--desktop-sidecar" in (sys.argv[1:] if argv is None else argv)


def mark(phase: str, *, fd: int = 2) -> None:
    """写一行阶段标记。前导换行保证它独占一行（前一条日志没换行结尾也不粘连）。"""
    if phase not in PHASES:
        return
    try:
        os.write(fd, f"\n{MARKER_PREFIX}{phase}\n".encode("ascii"))
    except OSError:
        pass


ERROR_MARKER_PREFIX = "TAVOTTO_STARTUP_ERROR="
#: 未处理异常的类别（[`classify`]）。判定先后：系统策略 → 缺模块 → DLL 装载失败 → 没有权限 → 其他。
ERROR_KINDS = (
    "os_policy",  # Windows 应用程序控制策略 / 组策略拒绝装载（winerror 4551 / 1260，与 TVD-4H2M 同一判据）
    "module_missing",  # ModuleNotFoundError
    "dll_load",  # 其余「DLL load failed …」的 ImportError（文件损坏、依赖缺失、被拒绝装载）
    "permission",  # PermissionError
    "other",  # 别的一切
)
#: 认异常链最多走几层（与 `bridgeboot.os_policy_block_facts` 同一上限）
_CHAIN_MAX = 16


def _chain(exc: BaseException):
    """沿异常链往下走（有 cause 走 cause；否则上下文未被 `from None` 抑制时走 context），与 Python 打印 traceback 一致。"""
    cur, seen = exc, 0
    while cur is not None and seen < _CHAIN_MAX:
        yield cur
        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif not cur.__suppress_context__:
            cur = cur.__context__
        else:
            break
        seen += 1


def classify(exc: BaseException) -> str:
    """未处理异常 → [`ERROR_KINDS`] 里的一个。任何意外都当 `other`，绝不抛。"""
    try:
        try:
            from tavotto.engine import bridgeboot

            if bridgeboot.os_policy_block_facts(exc):
                return "os_policy"
        except Exception:  # noqa: BLE001 —— ctypes 本身被拦等：退回下面的形状判定
            pass
        chain = list(_chain(exc))
        if any(isinstance(e, ModuleNotFoundError) for e in chain):
            return "module_missing"
        for e in chain:
            msg = getattr(e, "msg", None) if isinstance(e, ImportError) else None
            if isinstance(msg, str) and msg.startswith("DLL load failed"):
                return "dll_load"
        if any(isinstance(e, PermissionError) for e in chain):
            return "permission"
    except Exception:  # noqa: BLE001
        pass
    return "other"


def mark_error(exc: BaseException, *, fd: int = 2) -> None:
    """写一行出错类别标记（只在 `--desktop-sidecar` 下）。写失败一律吞掉。"""
    if not enabled():
        return
    kind = classify(exc)
    try:
        os.write(fd, f"\n{ERROR_MARKER_PREFIX}{kind}\n".encode("ascii"))
    except OSError:
        pass
