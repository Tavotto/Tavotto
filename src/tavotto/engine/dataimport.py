"""把一个文件作为**数据文件**放进当前项目的 `data/` 目录（ADR 0178 修订 2026-12-14：助手输入框拖入项目外的数据文件）。

只管「字节 → 项目里的一个数据文件」的纯规则：是不是数据按**内容**判、文件名清洗、同名处置、不覆盖地落盘。
「这份文件是不是数据文件」的判据**只有 `ai_data_figure` 那一份**（`sniff_content_kind` / `read_text_table`），这里不另写一套。
纯标准库（Flask 父进程一侧）。**只做本地复制：不经过任何模型、不上传**——用户附上的数据 AI 一律不读，这条链路上没有任何
AI 调用，端点也不把内容交给别的模块。

不变式：
  * **只写项目根下的 `data/`**，文件名只取 basename 并清洗；客户端永远不指定目录。
  * **绝不覆盖**：同名同内容复用已有那份，同名异内容改名 `名 (2).ext`（大小写不敏感）。
  * **落盘前先在隐藏临时文件上按内容验证**，不是数据就一个字节都不留；落盘用硬链接放到最终名（目标已存在由内核拒绝），不会留下半个文件。
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import ai_data_figure, assetimport

#: 放数据的目录（项目根下）。数据发现本来就遍历整个项目（`discover.walk_files`），`data/` 只是科研项目里最常见的约定位置
DIR_NAME = "data"

#: 单个文件上限，沿用素材导入的 100 MiB（整份字节要在内存里过一遍：验证 + 哈希 + 写盘，所以要有界）。
#: 比读表自己的 `ai_data_figure.MAX_BYTES`（500 MiB）严：更大的表放进项目文件夹或关联数据文件夹即可
MAX_BYTES = assetimport.MAX_BYTES

#: 本模块与 `POST /api/data/import` 会发出的**全部**错误码及其中文原文（`error` 字段的回退；文案归前端 errors.json）。
ERRORS = {
    "data_import_too_large": "文件过大，无法导入",
    "data_import_not_data": "无法识别为数据文件",
    "data_import_empty": "文件内容为空",
    "data_import_not_writable": "项目文件夹不可写入",
    "data_import_disk_full": "磁盘空间不足",
    "data_import_write_failed": "写入项目文件夹时出错",
    "data_import_name_exhausted": "项目中同名文件过多，请先重命名",
}
ERROR_CODES = tuple(ERRORS)

_SUFFIX_N = re.compile(r" \((\d+)\)$")
#: 内容判出的读法 → 缺省扩展名
_DEFAULT_EXT = {"csv": ".csv", "tsv": ".tsv", "text": ".txt", "xlsx": ".xlsx"}
#: 文本表的读法 → 用户给的扩展名属于它才沿用
_TEXT_SUFFIX_GROUPS = {
    "csv": ai_data_figure.CSV_SUFFIXES,
    "tsv": ai_data_figure.TSV_SUFFIXES,
    "text": tuple(ai_data_figure.TEXT_SUFFIXES) + tuple(ai_data_figure.XVG_SUFFIXES),
}


#: 兜底读法认的后缀：文本表 + JSON Lines（嗅探刻意不认 `{` 开头的文本，但数据出图有现成的 JSONL 读取器）
_FALLBACK_GROUPS = {**_TEXT_SUFFIX_GROUPS, "jsonl": tuple(ai_data_figure.JSONL_SUFFIXES)}


class ImportRefused(ValueError):
    def __init__(self, code: str, status: int, params: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.params = params or {}


def split_name(raw: str) -> tuple[str, str]:
    """客户端给的名字 → `(清洗后的基名, 它自带的小写扩展名或 "")`。扩展名只在它是常见短后缀时保留（别写法的参考，最终扩展名由内容决定）。"""
    name = unicodedata.normalize("NFC", raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(name).suffix.lower() if len(name) > len(Path(name).suffix) else ""
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        suffix = ""
    stem = name[: len(name) - len(suffix)] if suffix else name
    stem, _ = assetimport.clean_name(stem)
    return stem, suffix


def judge(path: Path, given_suffix: str) -> tuple[str, str] | None:
    """临时文件的内容是不是数据文件 → `(读法, 最终扩展名)`；不是 → None。**不看后缀，除非内容也认**。

    1. 按内容嗅探（`ai_data_figure.sniff_content_kind`）：认出 `xlsx` / `csv` / `tsv` / `text`；
    2. 嗅探不认、但用户给的后缀是文本表后缀：整份按那个后缀读一遍（`read_text_table`），读得出表（或只是行数过长）才收——
       小而规整的 CSV 嗅探门槛偏严，这里补上；二进制 / 空 / 不是表一律不收。
    """
    kind = ai_data_figure.sniff_content_kind(path)
    if kind in _DEFAULT_EXT:
        group = _TEXT_SUFFIX_GROUPS.get(kind, ())
        if kind == "xlsx":
            return kind, ".xlsx"
        return kind, given_suffix if given_suffix in group else _DEFAULT_EXT[kind]
    for k, group in _FALLBACK_GROUPS.items():
        if given_suffix in group:
            got = ai_data_figure.read_text_table(path, keep_rows=False)
            # 至少两列：单列的「表」（一行行的代码 / 散文）认不出是数据，宁可拒收
            if got.status in ("ok", "unsure") and (got.columns or 0) >= 2:
                return k, given_suffix
            if got.code == "data_too_long":
                return k, given_suffix
            return None
    return None


@dataclass(frozen=True)
class Placement:
    name: str
    reuse: Path | None = None


def choose(directory: Path, stem: str, ext: str, digest: str, size: int) -> Placement:
    """在 `directory`（`data/`，可能还不存在）里为 `stem + ext` 挑落点。**调用方须持有 `assetimport.LOCK`**。

    同名（不分大小写、NFC）已有文件：内容相同（大小 + 哈希）→ 复用；否则依次试 `stem (2)`、`stem (3)`…
    """
    try:
        names = [e.name for e in os.scandir(directory) if e.is_file()]
    except OSError:
        names = []
    taken = {unicodedata.normalize("NFC", n).casefold(): n for n in names}
    candidate, n = stem, 1
    while True:
        full = candidate + ext
        hit = taken.get(unicodedata.normalize("NFC", full).casefold())
        if hit is None:
            return Placement(name=full)
        try:
            p = directory / hit
            if p.stat().st_size == size and assetimport._digest(p) == digest:
                return Placement(name=hit, reuse=p)
        except OSError:
            pass
        n += 1
        if n > 9999:
            raise ImportRefused("data_import_name_exhausted", 409)
        candidate = f"{stem} ({n})"
