"""`run_environment_selftest(env)`：在用户机器上把产品的环境自检现场复现一次（ADR 0221 §五，run 档）。

跑的就是 `deprepair.worker_self_test`——同一条 argv、同一份 env、同一套守卫（safe 档的 worker）；探针只多做两件事：
build 请求带 `selftest_probe: true`，worker 才把账本的**位置类别**与摘要回来；worker 标准错误的尾部带回（脱敏、≤4 KiB）。
守卫照常拦，不放松、不改环境、不切代、不写项目、不进诊断记录（结果只给这一次会话看，不升 bundle schema）。

为什么不走 `trial.run_python`：它换 argv / env / 沙盒（跑的是一段 Python 源码，不是产品的 worker）。这个工具要回答的
恰恰是「产品自己的那条检查在这台机器上为什么没过」，所以走产品那条路；环境 id、档位、审计、超时照 ADR 0149 §三。

返回里**没有路径原文**：账本位置只有 `out / sandbox / project / temp / other`，本机路径事实只有布尔 / 枚举，
worker 标准错误里的自检临时根在 `deprepair` 里换成 `<selftest>`，其余再过 `readscope.scrub`。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

from ..agent_runner.wires import ToolResult
from . import readscope
from .base import err, ok

STDERR_TAIL_MAX = 4096
#: 临时目录路径长度达到这个值就报 `length_ge_200`（Windows 的 MAX_PATH 是 260，自检还要在里面再建几层）
LONG_PATH_AT = 200

#: 同步盘 / 重定向目录的判据（只看路径段与环境变量，不碰网络与注册表）：
#: * `onedrive`：临时目录在 `OneDrive` / `OneDriveConsumer` / `OneDriveCommercial` 指的目录下，或某一段以 `onedrive` 开头（不分大小写）
#: * `cloud_drive`：某一段是 `Dropbox` / `Google Drive` / `iCloudDrive` / `Mobile Documents` / `CloudStorage` / `Box Sync` 之一
#: * `network`：UNC 路径（`\\主机\共享` 或 `//主机/共享`），或在 `HOMESHARE` 指的目录下（Windows 文件夹重定向到网络共享）
#: * `none`：以上都不是
_ONEDRIVE_ENV = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
_CLOUD_SEGMENTS = frozenset(
    {"dropbox", "google drive", "iclouddrive", "mobile documents", "cloudstorage", "box sync"}
)
SYNC_STATES = ("none", "onedrive", "cloud_drive", "network")


def _is_windows() -> bool:
    return sys.platform == "win32"


def _long_path_name(path: str) -> str | None:
    """`GetLongPathNameW`：8.3 短名展开成长名；查不到回 None。只在 Windows 调用，import 时不碰 `ctypes.windll`。"""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        size = kernel32.GetLongPathNameW(path, None, 0)
        if size <= 0:
            return None
        buf = ctypes.create_unicode_buffer(size)
        if kernel32.GetLongPathNameW(path, buf, size) <= 0:
            return None
        return buf.value
    except Exception:  # noqa: BLE001 - 查不到就当没有短名
        return None


def _norm(path: str) -> str:
    return path.replace("/", "\\").rstrip("\\").lower()  # Windows 路径：不分大小写、两种斜杠


def _under(path: str, root: str) -> bool:
    p, r = _norm(path), _norm(root)
    return bool(r) and (p == r or p.startswith(r + "\\"))


def _segments(path: str) -> list[str]:
    return [seg for seg in path.replace("\\", "/").split("/") if seg]


def _sync_state(path: str) -> str:
    segs = [seg.lower() for seg in _segments(path)]
    roots = [os.environ.get(name, "") for name in _ONEDRIVE_ENV]
    if any(root and _under(path, root) for root in roots) or any(
        seg.startswith("onedrive") for seg in segs
    ):
        return "onedrive"
    if any(seg in _CLOUD_SEGMENTS for seg in segs):
        return "cloud_drive"
    share = os.environ.get("HOMESHARE", "")
    if path.startswith(("\\\\", "//")) or (share and _under(path, share)):
        return "network"
    return "none"


def path_facts(temp: str | None = None) -> dict:
    """自检用的临时目录的本机路径事实：只有布尔 / 枚举，不回路径原文。

    * `short_name_8dot3`：Windows 上路径含 `~` 且 `GetLongPathNameW` 展开后（不分大小写）与原路径不同；非 Windows 恒 false
    * `non_ascii`：路径里有非 ASCII 字符（用户名是中文之类）
    * `synced_or_redirected`：`SYNC_STATES` 之一（规则见模块上方）
    * `length_ge_200`：路径长度 ≥ 200
    """
    path = temp if temp is not None else tempfile.gettempdir()
    short = False
    if _is_windows() and "~" in path:
        long = _long_path_name(path)
        short = bool(long) and _norm(long) != _norm(path)
    return {
        "short_name_8dot3": short,
        "non_ascii": any(ord(ch) > 127 for ch in path),
        "synced_or_redirected": _sync_state(path),
        "length_ge_200": len(path) >= LONG_PATH_AT,
    }


# --------------------------------------------------------------------------- 回复投影（只认闭集成员）
def _int(value: object) -> int | None:
    from .. import figcapture

    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return min(value, figcapture.BlockedFileOps.MAX_COUNT)
    return None


def _rows(value: object, fields: tuple[tuple[str, tuple[str, ...]], ...]) -> list[dict]:
    """`[{<字段>: 闭集成员, …, count}]` 逐行重投影：每个字段都在闭集里、count 是非负整数才留，其余整行丢。"""
    rows: list[dict] = []
    for row in value if isinstance(value, list) else []:
        if not isinstance(row, dict):
            continue
        picked = {name: row.get(name) for name, _ in fields}
        count = _int(row.get("count"))
        if count is not None and all(picked[name] in allowed for name, allowed in fields):
            rows.append({**picked, "count": count})
        if len(rows) >= 16:
            break
    return rows


def ledger_shape(reply: object) -> dict:
    """worker 回复（成功或失败）里的账本事实 → `{operations, fidelity, zones}`，全是闭集枚举与计数。

    形状照 ADR 0221 第 1 期的 `selftest.operations` / `.fidelity`（`[{op, kind, count}]`、`{level, blocked, intercepted,
    signals}`），多一个 `zones`（`[{op, kind, zone, count}]`，位置类别）。#2370 合入后 `operations` / `fidelity` 的
    投影可换成 `envdiag` 的 `_ledger_rows` / `_selftest_fidelity`（同一份闭集）。"""
    from .. import figcapture

    ledger = figcapture.BlockedFileOps
    ops, kinds = (
        tuple(ledger.OPS),
        (
            ledger.KIND_RENAME,
            ledger.KIND_DELETE,
            ledger.KIND_DELETE_DIR,
            ledger.KIND_WRITE,
            ledger.KIND_SAVEFIG,
        ),
    )
    op_kind = (("op", ops), ("kind", kinds))
    resp = reply if isinstance(reply, dict) else {}
    error = resp.get("error") if isinstance(resp.get("error"), dict) else {}
    # 失败回复：`error` 里是 worker 的结构化错误（`extra` 并进了它）；成功回复：字段在响应体顶层与 `runtime.fidelity`
    source = error or resp
    runtime = resp.get("runtime") if isinstance(resp.get("runtime"), dict) else {}
    raw_fidelity = (
        source.get("selftest_fidelity") or source.get("fidelity") or runtime.get("fidelity")
    )
    fidelity = None
    if isinstance(raw_fidelity, dict) and raw_fidelity.get("level") in ledger.LEVELS:
        fidelity = {
            "level": raw_fidelity["level"],
            "blocked": _rows(raw_fidelity.get("blocked"), op_kind),
            "intercepted": _rows(raw_fidelity.get("intercepted"), op_kind),
            "signals": _rows(
                raw_fidelity.get("signals"),
                (("kind", kinds), ("via", tuple(ledger.SIGNAL_VIAS))),
            ),
        }
    blocked = error.get("code") == "safe_file_operation_blocked"
    return {
        "operations": _rows(error.get("operations"), op_kind) if blocked else [],
        "fidelity": fidelity,
        "zones": _rows(source.get("selftest_zones"), (*op_kind, ("zone", tuple(ledger.ZONES)))),
    }


def _failure(res: dict) -> dict | None:
    """自检失败的阶段 / 退出码 / worker 错误码 / 异常结构 / 引擎帧（`envdiag` 同一套闭集投影，不含报错文字与路径）。"""
    from .. import envdiag

    shape = envdiag._selftest(res.get("failure"))
    if shape is None:
        return None
    keys = ("stage", "exit_code", "worker_code", "structure", "engine_frame")
    return {k: shape.get(k) for k in keys}


def selftest_report(res: dict, probe: dict, facts: dict) -> dict:
    """一次自检的结果文档（纯函数，测试直接喂假的 `res` / `probe`）。"""
    done = bool(res.get("ok"))
    out: dict = {"outcome": "ok" if done else "failed"}
    if done:
        figures = res.get("figures")
        out["figures"] = figures if isinstance(figures, int) and figures >= 0 else None
    else:
        out["failure"] = _failure(res)
    out["ledger"] = ledger_shape(probe.get("reply"))
    tail = probe.get("stderr_tail")
    if isinstance(tail, str) and tail.strip():
        out["stderr_tail"] = readscope.scrub(tail)[-STDERR_TAIL_MAX:]
    out["path_facts"] = facts
    return out


def run_environment_selftest(ctx, args: dict) -> ToolResult:
    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    facts = path_facts()
    probe: dict = {}
    try:
        if ctx.selftest_runner is not None:
            res = ctx.selftest_runner(python, probe=probe)
        else:
            from .. import deprepair

            res = deprepair.worker_self_test(python, probe=probe)
    except Exception as exc:  # noqa: BLE001 - 自检起不来也要把本机路径事实交出去
        res = {"ok": False, "failure": None}
        report = selftest_report(res, probe, facts)
        report["outcome"] = "error"
        report["error_type"] = type(exc).__name__
        return _without_tail_in_transcript(
            err("selftest_crashed", json.dumps(report, ensure_ascii=False, indent=1)), report
        )
    report = selftest_report(res if isinstance(res, dict) else {}, probe, facts)
    return _without_tail_in_transcript(
        ok(
            json.dumps(report, ensure_ascii=False, indent=1),
            "environment self-test " + report["outcome"],
        ),
        report,
    )


def _without_tail_in_transcript(result: ToolResult, report: dict) -> ToolResult:
    """`stderr_tail` 只给本机模型（ADR 0221 §五，同 `read_environment_checks` 的 `detail_tail`）：进「修复经过」转录
    （→ 诊断包 detail-runs.json）的是去掉它的结构化投影。"""
    result.transcript_content = json.dumps(
        {k: v for k, v in report.items() if k != "stderr_tail"}, ensure_ascii=False, indent=1
    )
    return result
