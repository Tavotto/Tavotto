"""`check_package_availability` 的核心（ADR 0221 §三）：不弹卡、不做参数校验，只回「在这个环境里装 X 会得到哪一版、为什么不是最新版」。

从 `packagecheck.py`（工具的壳）拆出来，让 `change.install_packages(allow_source_build=…)` 的守门也能用同一份判因而不形成 import 环
（`change` ← 壳 `packagecheck` 要 `approve`；`change` → 这里）。调用方负责先拿到用户同意。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from packaging.version import InvalidVersion, Version

from packaging import tags as _tags

from .. import deprepair, packagecheck as pc, packageindex
from ..agent_runner.wires import ToolResult
from . import executors
from .base import FixContext, err


def _script_rel(ctx: FixContext) -> str:
    """被诊断脚本的项目相对路径（与 `change._script_rel` 同口径）；没有脚本回空串。"""
    if ctx.script_path is None:
        return ""
    try:
        return Path(ctx.script_path).relative_to(ctx.project_root).as_posix()
    except ValueError:
        return ""


def _parse_tags(raw: object) -> set:
    out: set = set()
    if isinstance(raw, list):
        for s in raw[:20000]:
            try:
                out |= set(_tags.parse_tag(str(s)))
            except Exception:  # noqa: BLE001 - 一个坏标签不拖垮整个判断
                continue
    return out


def _version(text: object) -> Version | None:
    try:
        return Version(str(text))
    except InvalidVersion:
        return None


def _body(
    would: str | None,
    latest: str | None,
    requires: dict,
    reason: str,
    index: str,
    *,
    installed: str = "",
    suggest: str | None = None,
) -> dict:
    body: dict = {
        "would_install": would,
        "latest": latest,
        "latest_requires": requires,
        "reason": reason,
        "index": index,
    }
    if installed:
        body["already_installed"] = installed
    if suggest:
        body["suggest"] = {"tool": "change_python", "python": suggest}
    return body


def availability(
    ctx: FixContext, python: str, canonical: str, info: dict | None = None
) -> dict | ToolResult:
    """查包的核心（不弹卡）：回结果 dict（`reason` 闭集等，形状同工具输出），或闭集错误 `ToolResult`。
    调用方负责先拿到用户同意（`check_package_availability` 每会话第一次问；`install_packages(allow_source_build=…)` 要求已经问过）。
    `info`（可选）带回内部事实 `has_sdist`：最新版有没有源码包（不进工具输出）。"""
    hooks = ctx.package_check or pc.PackageCheckHooks()
    cancel = ctx.cancel or threading.Event()
    facts = _call(hooks.env_probe or pc.default_env_probe, python, canonical) or {}
    env_python = str(facts.get("python") or "")
    env_tags = _parse_tags(facts.get("tags"))
    installed = str(facts.get("installed") or "")

    dry = _call(hooks.dry_run or pc.default_dry_run, python, canonical, cancel)
    if not isinstance(dry, dict):
        return err("check_failed", "The installer could not be asked what it would install.")
    code = str(dry.get("code") or "")
    source = str(dry.get("source") or deprepair.PIP_SOURCE_UNKNOWN)
    label = {
        deprepair.PIP_SOURCE_PYPI: pc.INDEX_PYPI,
        deprepair.PIP_SOURCE_MIRROR: pc.INDEX_MIRROR,
        deprepair.PIP_SOURCE_USER: pc.INDEX_USER,
    }.get(source, pc.INDEX_UNKNOWN)

    would: str | None = None
    net_failed = False
    pip_not_found = False
    if code == "":
        report = pc.parse_report(str(dry.get("out") or ""))
        if report is None:
            return err("check_failed", "The installer's report could not be read.")
        would = pc.reported_version(report, canonical)
        if would is None and installed:
            would = installed  # 已装且满足：安装器什么都不会换，就是现在这一版
        env_python = env_python or str(
            (report.get("environment") or {}).get("python_full_version") or ""
        )
    elif code in (deprepair.ERROR_NETWORK, deprepair.ERROR_TIMEOUT):
        net_failed = True
    elif code == deprepair.ERROR_NOT_FOUND:
        pip_not_found = True  # `from versions: none`：索引上没有这个名字
    elif code == deprepair.ERROR_REQUIRES_BUILD:
        pass  # 索引上有版本、没有这个环境能装的 wheel：would_install 为空，下面看最新版
    elif code == deprepair.ERROR_CANCELLED:
        return err("cancelled", "The check was cancelled.")
    else:
        detail = executors.failure_detail(deprepair._sanitize(str(dry.get("out") or "")))
        return err(
            "check_failed",
            "The installer could not work out what it would install"
            + (f":\n{detail}" if detail else "."),
        )

    empty = {"python_tags": [], "platforms": []}
    if net_failed:
        return _body(None, None, empty, pc.REASON_UNREACHABLE, label, installed=installed)

    index_url = dry.get("index_url")
    files = None
    index_code = packageindex.CODE_UNREACHABLE
    if isinstance(index_url, str) and index_url:
        try:
            files, _cached = packageindex.project_files(
                index_url, canonical, fetcher=hooks.index_fetcher, now=hooks.now or time.time
            )
        except packageindex.IndexFetchError as exc:
            index_code = exc.code
    if files is None:
        if pip_not_found or index_code == packageindex.CODE_NOT_FOUND and would is None:
            return _body(None, None, empty, pc.REASON_NOT_FOUND, label)
        return _body(would, None, empty, pc.REASON_UNREACHABLE, label, installed=installed)

    releases = pc.group_releases(files, canonical)
    rel = pc.latest_release(releases)
    if info is not None:
        info["has_sdist"] = bool(rel is not None and rel.has_sdist)
    if rel is None:
        if would is None:
            return _body(None, None, empty, pc.REASON_NOT_FOUND, label)
        return _body(would, None, empty, pc.REASON_HELD_BACK, label, installed=installed)

    interp, plats = pc._format_tags([w for w in rel.wheels if not w[3]])
    requires = {"python_tags": interp, "platforms": plats}
    latest = str(rel.version)
    have = _version(would)
    if have is not None and have >= rel.version:
        return _body(would, latest, requires, pc.REASON_UP_TO_DATE, label, installed=installed)
    if not env_tags or not env_python:
        return _body(would, latest, requires, pc.REASON_HELD_BACK, label, installed=installed)
    reason = pc.explain(rel, env_python, env_tags)
    suggest = None
    if reason == pc.REASON_NO_WHEEL_PYTHON:
        offered = hooks.python_offered or pc.default_python_offered(
            str(ctx.project_root), _script_rel(ctx)
        )
        suggest = pc.suggest_python(rel, env_python, env_tags, offered)
    return _body(would, latest, requires, reason, label, installed=installed, suggest=suggest)


def _call(fn, *a):
    try:
        return fn(*a)
    except Exception:  # noqa: BLE001 - 执行器的缺陷只算「这一步没做成」，不抛出会话
        return None
