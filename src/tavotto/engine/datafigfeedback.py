"""「从数据到图」最近一次出图尝试的内存记录（ADR 0231 一期）：给诊断包的「数据出图」一节取材，三期「画不出」事件的去重**不**靠它（见 `datafigsettle`）。

**只在进程内存里**：不写盘、不进日志、不进任务历史库；本模块自己不出站（三期的匿名事件在 `datafigsettle`，**不读**这份记录也不受它的开关管）。按项目、按表**覆盖写**最近一次的状态
（`propose` 每次下拉都会重发，覆盖写让它天然去重），容量有界（每项目最近 `MAX_TABLES` 张表、最多 `MAX_PROJECTS` 个项目，LRU）。

**默认内容严格限于「列名 + 类型 + 统计」与闭集状态**（维护者 2026-12-04）：列名（作为值）、每列类型与各类计数、layout / 分组的取值个数、
行数与体积的**分档**、分隔符与编码（闭集名）、推荐的图类与图元（闭集）、原因码（闭集）、是否用了 AI 整理及整理会话的闭集状态码与轮数。
**绝不记**：单元格内容与文字样本、文件名 / 工作表名 / 路径（表标识只是一个哈希，只作内存里的键、不出内存）、大表预览行、对话记录、
AI 写的脚本、用户的话、「读懂数据」的解读、`sha256`。看护 `tests/test_data_figure_feedback.py`（哨兵字符串全文搜）。

记录由三处写入（都不抛）：`ai_data_propose._propose` 的返回处（nothing / ask / candidates）、`app._data_figure_commit_run`（采用的结局）、
`ai_data_prepare_session._finish_round`（整理失败 / 取消）。开关 `ai.data_figure.feedback` 关着时一律不记。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict
from pathlib import PurePosixPath

from . import ai_data_figure as adf, ai_data_gate

MAX_PROJECTS = 16
MAX_TABLES = 8
MAX_COLUMNS = 200
NAME_MAX = 120

#: 一次尝试此刻的状态（闭集）
STATES = (
    "nothing",
    "asked",
    "candidates",
    "drawn",
    "mismatch",
    "not_drawn",
    "prepare_failed",
    "prepare_cancelled",
)
#: 文件类型类别（闭集；不是原始后缀）
FILE_KINDS = ("csv", "tsv", "text", "xvg", "jsonl", "xlsx", "sniffed", "other", "none")
ROWS_BUCKETS = (
    "none",
    "r_le_10",
    "r_le_100",
    "r_le_1k",
    "r_le_10k",
    "r_le_100k",
    "r_le_1m",
    "r_gt_1m",
)
COLS_BUCKETS = ("none", "c_le_3", "c_le_10", "c_le_30", "c_gt_30")
SIZE_BUCKETS = ("none", "b_le_100k", "b_le_5m", "b_le_100m", "b_gt_100m")
LAYOUTS = adf.LAYOUTS + ("none",)
DELIMITERS = tuple(adf.DELIMITER_NAMES.values()) + ("none",)
ENCODINGS = adf.TEXT_ENCODINGS + ("other", "none")
COLUMN_KINDS = ("numeric", "date", "text", "mixed")

_LOCK = threading.Lock()
#: 项目键 → 表键（哈希）→ 记录。两层都是 LRU（最近用的在末尾）
_BY_PROJECT: "OrderedDict[str, OrderedDict[str, dict]]" = OrderedDict()


def enabled() -> bool:
    return ai_data_gate.feedback_enabled()


def reset_for_tests() -> None:
    with _LOCK:
        _BY_PROJECT.clear()


# --------------------------------------------------------------------------- 分档与闭集映射
def _bucket(n: int | None, edges: tuple[tuple[int, str], ...], top: str) -> str:
    if n is None:
        return "none"
    for limit, name in edges:
        if n <= limit:
            return name
    return top


def rows_bucket(n: int | None) -> str:
    return _bucket(
        n,
        (
            (10, "r_le_10"),
            (100, "r_le_100"),
            (1_000, "r_le_1k"),
            (10_000, "r_le_10k"),
            (100_000, "r_le_100k"),
            (1_000_000, "r_le_1m"),
        ),
        "r_gt_1m",
    )


def cols_bucket(n: int | None) -> str:
    return _bucket(n, ((3, "c_le_3"), (10, "c_le_10"), (30, "c_le_30")), "c_gt_30")


def size_bucket(n: int | None) -> str:
    return _bucket(
        n,
        ((100 * 1024, "b_le_100k"), (adf.SMALL_BYTES, "b_le_5m"), (100 * 1024 * 1024, "b_le_100m")),
        "b_gt_100m",
    )


def file_kind(values: adf.DataSummary | None) -> str:
    """文件类型类别：只看后缀所属的族与读表方式，**不带后缀原文与文件名**。"""
    if values is None:
        return "none"
    if values.kind == "xlsx":
        return "xlsx"
    suffix = PurePosixPath(str(values.path_name or "")).suffix.lower()
    if suffix in adf.CSV_SUFFIXES:
        return "csv"
    if suffix in adf.TSV_SUFFIXES:
        return "tsv"
    if suffix in adf.TEXT_SUFFIXES:
        return "text"
    if suffix in adf.XVG_SUFFIXES:
        return "xvg"
    if suffix in adf.JSONL_SUFFIXES:
        return "jsonl"
    if suffix in adf.XLSX_SUFFIXES:
        return "xlsx"
    return "sniffed" if suffix == "" or suffix not in adf.TABLE_SUFFIXES else "other"


def table_key(*parts) -> str:
    """表标识：只在内存里作键。哈希后不可逆，也不被任何输出读取。"""
    raw = json.dumps([str(p) for p in parts], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _name(text) -> str:
    return str(text)[:NAME_MAX]


_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _code(value) -> str:
    """稳定码形状（小写标识符）才原样记；别的一律 `other`——原因码来自内部闭集，这一道只防意外混进文字。"""
    return value if isinstance(value, str) and _CODE.fullmatch(value) else "other"


def _count(n) -> int:
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0


def shape_of(values: adf.DataSummary | None) -> dict:
    """一张表的受控摘要 → 记录里「数据长什么样」那一块（只有列名、类型与计数、分档、闭集名）。"""
    if values is None:
        return {
            "file_kind": "none",
            "size_bucket": "none",
            "rows_bucket": "none",
            "cols_bucket": "none",
            "large": False,
            "layout": "none",
            "delimiter": "none",
            "encoding": "none",
            "header_row": None,
            "repeats": None,
            "columns": [],
            "groups": [],
            "id_like": [],
        }
    n_rows = values.row_count if values.row_count is not None else len(values.rows)
    cols = []
    for name in list(values.columns)[:MAX_COLUMNS]:
        s = values.per_column.get(name)
        cols.append(
            {
                "name": _name(name),
                "kind": s.kind if s is not None and s.kind in COLUMN_KINDS else "text",
                "numeric": _count(s.numeric) if s is not None else 0,
                "empty": _count(s.empty) if s is not None else 0,
                "nan": _count(s.nan) if s is not None else 0,
                "text_count": _count(s.text_count) if s is not None else 0,
                "dates": _count(s.dates) if s is not None else 0,
            }
        )
    encoding = values.encoding
    return {
        "file_kind": file_kind(values),
        "size_bucket": size_bucket(values.size),
        "rows_bucket": rows_bucket(n_rows),
        "cols_bucket": cols_bucket(len(values.columns)),
        "large": values.large is not None,
        "layout": values.layout if values.layout in adf.LAYOUTS else "none",
        "delimiter": adf.DELIMITER_NAMES.get(values.delimiter or "", "none"),
        "encoding": "none"
        if encoding is None
        else (encoding if encoding in adf.TEXT_ENCODINGS else "other"),
        "header_row": _count(values.header_line) if values.header_line is not None else None,
        "repeats": values.repeats if isinstance(values.repeats, bool) else None,
        "columns": cols,
        "groups": [
            {"name": _name(c), "levels": _count(n)}
            for c, n in list(values.groups.items())[:MAX_COLUMNS]
        ],
        "id_like": [_name(c) for c in list(values.id_like)[:MAX_COLUMNS]],
    }


# --------------------------------------------------------------------------- 写入
def _store(
    project: str, key: str, update: dict, *, replace_shape: bool
) -> tuple[dict, dict | None]:
    """覆盖写一张表的记录；`nothing_counted` 跨覆盖保留（一期留的判据；三期事件的去重不用它，见 `datafigsettle`）。返回 (新记录, 旧记录)。"""
    with _LOCK:
        tables = _BY_PROJECT.get(project)
        if tables is None:
            tables = _BY_PROJECT[project] = OrderedDict()
        _BY_PROJECT.move_to_end(project)
        old = tables.get(key)
        base = dict(old) if old is not None else {}
        if replace_shape or old is None:
            base.update(update)
        else:
            base.update({k: v for k, v in update.items() if k not in _SHAPE_KEYS})
        base["nothing_counted"] = (
            bool(old and old.get("nothing_counted")) or base.get("state") == "nothing"
        )
        tables[key] = base
        tables.move_to_end(key)
        while len(tables) > MAX_TABLES:
            tables.popitem(last=False)
        while len(_BY_PROJECT) > MAX_PROJECTS:
            _BY_PROJECT.popitem(last=False)
        return dict(base), (dict(old) if old is not None else None)


_SHAPE_KEYS = frozenset(shape_of(None))


def note_propose(
    project: str,
    key: str,
    response: dict,
    values: adf.DataSummary | None,
    *,
    recipe=None,
    prepared: bool = False,
    merged: bool = False,
) -> bool:
    """`propose` 的返回处：记下这张表此刻的状态。返回「这是这张表第一次得到 nothing」（一期留的判据，目前没人读；三期匿名事件的去重在 `datafigsettle` 自己的内存表里，不依赖这份记录与它的开关）。"""
    if not enabled():
        return False
    kind = response.get("kind")
    state = {"nothing": "nothing", "ask": "asked", "candidates": "candidates"}.get(kind)
    if state is None:
        return False
    reasons = response.get("reasons") if state == "nothing" else None
    reason = "none"
    if isinstance(reasons, list) and reasons:
        reason = _code(reasons[0])
    items = response.get("items") if state == "candidates" else None
    family, mark = "none", "none"
    if recipe is not None:
        family = str(getattr(recipe, "family", "none"))
        layers = getattr(recipe, "layers", ())
        if layers:
            mark = str(getattr(layers[0], "mark", "none"))
    rec = {
        "state": state,
        "reason": reason,
        "source": "prepared" if prepared else "direct",
        "merged": bool(merged),
        "family": family,
        "mark": mark,
        "candidates": len(items) if isinstance(items, list) else 0,
        **shape_of(values),
    }
    _new, old = _store(project, key, rec, replace_shape=True)
    return state == "nothing" and not (old and old.get("nothing_counted"))


def note_commit(
    project: str,
    key: str,
    *,
    committed: bool,
    data_check: str,
    reason: str,
    recipe=None,
    chosen_rank: int = 0,
) -> None:
    """采用的结局（落盘与否、数据核对结论、失败码）。形状沿用该表 propose 时记下的那份。"""
    if not enabled():
        return
    state = "not_drawn" if not committed else ("mismatch" if data_check == "mismatch" else "drawn")
    rec = {
        "state": state,
        "reason": _code(reason) if reason else "none",
        "data_check": data_check
        if data_check in ("verified", "unverifiable", "mismatch", "unknown")
        else "none",
        "chosen_rank": _count(chosen_rank),
    }
    if recipe is not None:
        rec["family"] = str(getattr(recipe, "family", "none"))
        layers = getattr(recipe, "layers", ())
        if layers:
            rec["mark"] = str(getattr(layers[0], "mark", "none"))
    _store(project, key, rec, replace_shape=False)


def note_prepare(project: str, session: str, *, state: str, reason: str, rounds: int) -> None:
    """整理会话失败 / 取消（轮结局）。会话号只作内存里的键（哈希），不输出。"""
    if not enabled() or state not in ("prepare_failed", "prepare_cancelled"):
        return
    rec = {
        "state": state,
        "reason": _code(reason) if reason else "none",
        "source": "prepared",
        "merged": False,
        "family": "none",
        "mark": "none",
        "candidates": 0,
        "prepare_rounds": _count(rounds),
        **shape_of(None),
    }
    _store(project, table_key("prepare", session), rec, replace_shape=True)


def ai_prepared(project: str, key: str, *, rounds: int = 0) -> None:
    """这张表读的是 AI 整理好的表：记下标志与整理会话的轮数（对话与脚本一概不记）。"""
    if not enabled():
        return
    _store(
        project, key, {"ai_prepared": True, "prepare_rounds": _count(rounds)}, replace_shape=False
    )


# --------------------------------------------------------------------------- 读取（诊断包）
def attempts_for(project: str) -> list[dict]:
    """本项目最近的尝试（最新在前）。只给**默认内容**里的字段；表标识与 `nothing_counted` 不出内存。"""
    if not enabled():
        return []
    with _LOCK:
        tables = list((_BY_PROJECT.get(project) or {}).values())
    out = []
    for rec in reversed(tables):
        out.append({k: v for k, v in rec.items() if k != "nothing_counted"})
    return out
