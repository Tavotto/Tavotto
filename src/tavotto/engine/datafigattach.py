"""「从数据到图」反馈包里两个可选附件的来源登记与打包前核对（ADR 0231 二期）。

**只在进程内存里**：不写盘、不进日志、不进遥测、不进诊断包的默认一节（`datafigfeedback.attempts_for` 读不到这里）。
登记的是「某一次出备选读了哪几个项目内文件」：项目相对路径、读表那一刻的 `sha256` 与字节数、整理会话号。
**按请求签名登记**（`request_sig`：与数据页发 `propose` 时用的同一组参数的哈希），所以发送窗口带来的「表上下文」只是查表的键——
**请求里的路径从不用来拼文件路径**，打包读的是这里登记的相对路径，并在打包前重新核对：

* 普通文件、路径上没有符号链接（含上级目录）、仍在项目文件夹内；
* 体积与登记一致，合计 ≤ `MAX_DATA_BYTES`（先比体积、再哈希：超限就直接「不可选」，绝不去哈希 GB 级文件）；
* 读出的字节的 `sha256` 与登记一致，**打包用的就是这一次读到的字节**（核对与取用之间没有第二次读）。

任何一条不符 → 状态 `none`（附件选项不出现，不写说明）。整理会话的对话与脚本只在会话还在内存里时出现。
开关 `ai.data_figure.feedback` 关着时一律 `none`、也不登记。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import stat
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from . import ai_data_figure as adf, ai_data_gate, projectenv

MiB = 1024 * 1024
#: 数据文件合计上限（维护者 2026-12-04）：超过则选项显示为不可选，不截取
MAX_DATA_BYTES = 32 * MiB
MAX_ENTRIES = 128
MAX_FILES = 8  # 合画上限（`ai_data_merge.MAX_TABLES`）；这里只防畸形登记

STATUS_NONE = "none"
STATUS_OK = "ok"
STATUS_TOO_LARGE = "too_large"

#: 包内中性名允许的后缀闭集；不在里面的一律 `.bin`（不把用户起的后缀带出去）
_KNOWN_SUFFIXES = frozenset(adf.TABLE_SUFFIXES)

_LOCK = threading.Lock()
#: (项目键, 请求签名) → 登记。LRU：最近用的在末尾
_REG: "OrderedDict[tuple[str, str], dict]" = OrderedDict()


def reset_for_tests() -> None:
    with _LOCK:
        _REG.clear()


# --------------------------------------------------------------------------- 请求签名
def request_sig(folder, table, sheet, tables, prepared) -> str:
    """数据页某一次出备选的**请求参数**的哈希：`folder` / `table` / `sheet`（原样字符串或 None）、`tables`（`parse_tables` 之后的
    `[(path, sheet)]`）、`prepared`（整理会话号或 None）。出备选一侧与发送窗口一侧都从这里取，所以两边必然同值。只作内存里的键。"""
    raw = json.dumps(
        [
            folder,
            table,
            sheet,
            [list(t) for t in tables] if tables is not None else None,
            str(prepared) if prepared is not None else None,
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def context_sig(raw) -> str | None:
    """发送窗口带来的「表上下文」（`{table, sheet?}` | `{tables: [{path, sheet?}]}` | `{prepared}`，可带 `folder`）→ 请求签名。
    形状不对一律 None（不抛）。只做形状校验，**不碰文件系统**。"""
    if not isinstance(raw, dict) or not set(raw) <= {
        "folder",
        "table",
        "sheet",
        "tables",
        "prepared",
    }:
        return None
    from . import ai_data_propose as P  # 惰性：出备选模块反过来 import 本模块

    try:
        folder = P._text(raw.get("folder"), "folder", 1024)
        table = P._text(raw.get("table"), "table")
        sheet = P._text(raw.get("sheet"), "sheet")
        tabs = P.parse_tables(raw.get("tables"))
        prepared = P._text(raw.get("prepared"), "prepared", 128)
    except Exception:  # noqa: BLE001 — 形状不对就是没有上下文
        return None
    given = [table is not None, tabs is not None, prepared is not None]
    if sum(given) != 1:  # 恰好指名一种读法
        return None
    return request_sig(folder, table, sheet, tabs, prepared)


# --------------------------------------------------------------------------- 登记
def register(
    project: str,
    sig: str,
    files: list[tuple[str, str, int]],
    *,
    prepare: str | None = None,
) -> None:
    """登记「这次出备选读了哪几个项目内文件」。`files` = `[(项目相对路径, sha256, 字节数)]`（同一文件只记一次）。开关关着不登记。"""
    if not ai_data_gate.feedback_enabled():
        return
    uniq: list[tuple[str, str, int]] = []
    seen: set[str] = set()
    for rel, sha, size in files:
        if rel in seen or not isinstance(rel, str) or not rel:
            continue
        if not isinstance(sha, str) or not isinstance(size, int) or isinstance(size, bool):
            continue
        seen.add(rel)
        uniq.append((rel, sha, size))
    if not uniq or len(uniq) > MAX_FILES:
        return
    with _LOCK:
        _REG[(project, sig)] = {"files": tuple(uniq), "prepare": prepare}
        _REG.move_to_end((project, sig))
        while len(_REG) > MAX_ENTRIES:
            _REG.popitem(last=False)


def _lookup(project: str, sig: str) -> dict | None:
    with _LOCK:
        rec = _REG.get((project, sig))
        if rec is not None:
            _REG.move_to_end((project, sig))
        return rec


# --------------------------------------------------------------------------- 打包前核对
@dataclasses.dataclass
class AttachedFile:
    name: str  # 包内中性名 `table-<n>.<后缀>`
    data: bytes | None  # 核对时读到的字节（只在 `keep_bytes` 时保留）
    sha256: str
    size: int
    file_kind: str  # 闭集类别（`datafigfeedback.FILE_KINDS`），不是原始后缀


@dataclasses.dataclass
class Attach:
    """一次备包的附件事实：`data_files` ∈ {none, ok, too_large}；`prepare_log` = 整理会话还在内存里。"""

    data_files: str = STATUS_NONE
    files: list[AttachedFile] = dataclasses.field(default_factory=list)
    prepare_log: bool = False
    #: 取整理会话的对话记录与脚本原文（只在 `prepare_log` 为真时有；调用时才读，读不到返回 None）
    load_prepare: Callable[[], dict | None] | None = None

    def public(self) -> dict:
        """给界面的摘要：只有闭集状态与布尔，没有路径、哈希、体积。"""
        return {"data_files": self.data_files, "prepare_log": self.prepare_log}


def _neutral_name(n: int, rel: str) -> str:
    suffix = PurePosixPath(rel).suffix.lower()
    return f"table-{n}{suffix if suffix in _KNOWN_SUFFIXES else '.bin'}"


def _kind_of(rel: str) -> str:
    suffix = PurePosixPath(rel).suffix.lower()
    if suffix in adf.XLSX_SUFFIXES:
        return "xlsx"
    for names, kind in (
        (adf.CSV_SUFFIXES, "csv"),
        (adf.TSV_SUFFIXES, "tsv"),
        (adf.TEXT_SUFFIXES, "text"),
        (adf.XVG_SUFFIXES, "xvg"),
        (adf.JSONL_SUFFIXES, "jsonl"),
    ):
        if suffix in names:
            return kind
    return "sniffed" if suffix == "" or suffix not in _KNOWN_SUFFIXES else "other"


def _stat_ok(root: Path, rel: str, size: int) -> str | None:
    """路径是项目内的普通文件、路径上（含上级目录）没有链接、体积与登记一致 → 返回真实路径；否则 None。只 `lstat`，不读内容。"""
    try:
        real = projectenv.contained_path(root, rel)
        if real is None:
            return None
        root_real = os.path.realpath(root)
        joined = os.path.normpath(os.path.join(root_real, *rel.split("/")))
        if os.path.normpath(real) != joined:  # 路径上有链接（含上级目录）
            return None
        st = os.lstat(joined)
        if not stat.S_ISREG(st.st_mode) or st.st_size != size:
            return None
        return joined
    except (OSError, ValueError):
        return None


def resolve(project: str, root: Path, scope: str, ctx_raw, *, keep_bytes: bool) -> Attach:
    """发送窗口的「表上下文」+ 本项目 → 这两个附件此刻能不能附。**不抛**；任何不符都是 `none`。
    `keep_bytes`：用户勾了数据文件时才把读到的字节留给打包（否则读完核对即丢，只回状态）。"""
    if not ai_data_gate.feedback_enabled():
        return Attach()
    try:
        return _resolve(project, root, scope, ctx_raw, keep_bytes)
    except Exception:  # noqa: BLE001 — 采集失败不让备包失败
        return Attach()


def _resolve(project: str, root: Path, scope: str, ctx_raw, keep_bytes: bool) -> Attach:
    sig = context_sig(ctx_raw)
    if sig is None:
        return Attach()
    rec = _lookup(project, sig)
    if rec is None:
        return _failed_prepare_only(ctx_raw, scope, root)
    out = Attach()
    if rec.get("prepare"):
        out.prepare_log, out.load_prepare = _prepare_source(str(rec["prepare"]), scope, root)
    files = rec["files"]
    paths: list[str] = []
    for rel, _sha, size in files:
        real = _stat_ok(root, rel, size)
        if real is None:
            return out  # 任何一份不符 → 数据文件选项不出现
        paths.append(real)
    if sum(size for _r, _s, size in files) > MAX_DATA_BYTES:
        out.data_files = STATUS_TOO_LARGE
        return out
    from .ai_data_prepare_figure import _read_regular_nofollow

    loaded: list[AttachedFile] = []
    for n, ((rel, sha, size), real) in enumerate(zip(files, paths, strict=True), start=1):
        try:
            data = _read_regular_nofollow(real, size, MAX_DATA_BYTES)
        except OSError:
            return out
        if hashlib.sha256(data).hexdigest() != sha:
            return out
        loaded.append(
            AttachedFile(
                _neutral_name(n, rel), data if keep_bytes else None, sha, size, _kind_of(rel)
            )
        )
    out.files = loaded
    out.data_files = STATUS_OK
    return out


def _prepare_source(
    sid: str, scope: str, root: Path
) -> tuple[bool, Callable[[], dict | None] | None]:
    """整理会话还在内存里（本项目、对话记录取得到）才有这个附件。"""
    from . import ai_data_prepare_figure as figure, ai_data_prepare_session as ps

    try:
        ps.SESSIONS.transcript(sid, scope)
    except Exception:  # noqa: BLE001 — 不在 / 别的项目 / 已过期：选项不出现
        return False, None

    def load() -> dict | None:
        try:
            talk = ps.SESSIONS.transcript(sid, scope)
        except Exception:  # noqa: BLE001
            return None
        script: dict | None
        try:
            script = figure.read_script(sid, scope, root)
        except Exception:  # noqa: BLE001 — 脚本取不到（被改 / 换成链接 / 状态不对）：只带对话记录
            script = None
        return {"transcript": talk, "script": script}

    return True, load


def _failed_prepare_only(ctx_raw, scope: str, root: Path) -> Attach:
    """整理**失败 / 被取消**的会话（还在内存里、属于本项目）：只给「与 AI 的对话和整理脚本」，不给数据文件。

    登记里没有这个上下文（失败的会话从没走到出备选，没有登记过来源身份），所以只认 `{prepared: <会话号>}`（可带 `folder`）这一种形状；
    会话号只作内存里会话表的键，**必须在本项目 scope 里、状态是 failed / cancelled**——成功态（ready / adopted / 在等回复）仍只走原有登记路径，不放宽。
    会话号形状不对 / 查不到 / 别的项目 / 已过期 / 状态不对一律 `Attach()`，不区分原因、不抛。"""
    from . import ai_data_prepare_session as ps, ai_data_propose as P

    try:
        if not isinstance(ctx_raw, dict) or not set(ctx_raw) <= {"folder", "prepared"}:
            return Attach()
        sid = P._text(ctx_raw.get("prepared"), "prepared", 128)
        if sid is None or ps.SESSIONS.state_of(sid, scope) not in (
            ps.STATE_FAILED,
            ps.STATE_CANCELLED,
        ):
            return Attach()
        ok, load = _prepare_source(sid, scope, root)
    except Exception:  # noqa: BLE001 — 查不到就是没有
        return Attach()
    return Attach(prepare_log=ok, load_prepare=load)
