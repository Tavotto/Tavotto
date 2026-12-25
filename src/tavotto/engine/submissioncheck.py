"""投稿核对（ADR 0216，高级功能 `submission-pack`）：开源侧的「要求表」与权益判断。

**纯函数、纯标准库、只读**：把一本期刊在 v1 目录与 v2 刊包里的要求合成「一条要求一行」（ADR 0216 §九）。
每行分两部分：

* 发给闭源组件 `submission_check.plan` 的字段（`SIDECAR_FIELDS`）：检查项、关系、数值、单位、语气、阶段、
  `source_state`、有名字的条件、有没有文字条件——**不带引文、截图、链接**（ADR 0198 §三）；
* 只留在开源侧的出处（`quote` / `snapshot` / `link` …），界面与报告按 `ref` 对回去。

合并规则（ADR 0216 §九，与预检的 0155 §14 一致）：同一检查项 v2 有就用 v2、v1 的那几行不要；v2 直接读刊包事实，
不读 `fold()` 的折叠结果（`fold()` 不列 `interval`、`accepted` 会显示成 `any`），`fold()` 只用来认出哪几条事实
真的折进了预检。`source_state` 只有 `preflight` 能在界面上说「判过」；`advice`（如 Nature 的 5 pt 下限）与
`confirm` 都不能。

权益判断只在这里与投稿核对的端点（`license.has("submission-pack")`，ADR 0216 §七）；被它调用的检查、修正、
导出、核验模块里不出现任何判断。
"""

from __future__ import annotations

import copy
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from . import journalfacts_fold, journals, license as engine_license

LOG = logging.getLogger("tavotto.submissioncheck")

FEATURE = "submission-pack"

#: 组件认的检查项（ADR 0216 §九，与 ADR 0218 §一 A 档同名）。
CHECKS = (
    "width_final",
    "font_size_min",
    "font_size_max",
    "font_family",
    "raster_dpi_min",
    "line_width_min",
)
#: 开源侧自己判、不发给组件的检查项（ADR 0218 第 4 期）
HEIGHT_CHECK = "height_max"
WIDTH_MIN_CHECK = "width_min"
#: 同上；这一条要等保存后按文件的真实字节判，判定在前端（`lib/journalFileSize.ts`）
FILE_SIZE_CHECK = "file_size_max"
#: 同上；按保存出的 PDF 的产物核验结果判，判定在前端（`lib/journalFontEmbedding.ts`）
FONT_EMBEDDING_CHECK = "font_embedding"
SOURCE_STATES = ("preflight", "advice", "confirm")
#: 发给组件的字段；其余（出处）只留在开源侧。
SIDECAR_FIELDS = (  # `id` / `aliases`（稳定 id）只在开源侧
    "ref",
    "check",
    "relation",
    "value",
    "unit",
    "strength",
    "stage",
    "source_state",
    "conditions",
    "has_condition_text",
)
#: 组件认的有名字的条件（ADR 0218 §二 的 required 值集里，投稿核对用到的那几个）；别的键不发。
SIDECAR_CONDITIONS = ("column", "text_role")
MM_PER_IN = 25.4

#: v1 规则路径 → (检查项, 关系)。`page_columns` 另拆成每栏一行。
V1_PATHS: dict[str, tuple[str, str]] = {
    "min_effective_font_size_pt": ("font_size_min", "gte"),
    "max_font_size_pt": ("font_size_max", "lte"),
    "font_family.latin_accepted": ("font_family", "in"),
    "min_raster_dpi": ("raster_dpi_min", "gte"),
    "min_line_width_pt": ("line_width_min", "gte"),
    "info.min_line_width_pt": ("line_width_min", "gte"),
    "info.max_height_mm": (HEIGHT_CHECK, "lte"),
}
V1_UNITS = {
    "font_size_min": "pt",
    "font_size_max": "pt",
    "raster_dpi_min": "dpi",
    "line_width_min": "pt",
    "width_final": "mm",
    "height_max": "mm",
    "width_min": "mm",
}
#: v1 旧写法的栏宽（没有 `page_columns` 时才有意义；有它时这两项由它派生，见 `journals._override_of`）
V1_WIDTH_PATHS = {"widths_mm.single": "single", "widths_mm.double": "double"}
#: v1 `page_columns` 栏位 id → `column` 条件值
V1_COLUMNS = {"single-column": "single", "double-column": "double"}
#: v1 `affects` → `source_state`
V1_STATES = {"preflight": "preflight", "advice": "advice", "info": "confirm"}
#: v2 的阶段 → v1 三档：与预检折叠同一份（`profiles/check_catalog.yaml` 生成的 `V2_STAGE`，ADR 0218 §三），
#: 不在这里另写一份——另写的那份曾把 revision 落成 any，而预检把它归 production。
V2_STAGES = journalfacts_fold._STAGE


def licensed() -> bool:
    return engine_license.has(FEATURE)


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _v1_formats(path: str, value: object) -> list[str]:
    """v1 的 `info.formats_raw`（`{preferred, accepted}`）里不带限定的格式；「EPS (vector, line art)」这类只对部分图说的不算。"""
    if path != "info.formats_raw" or not isinstance(value, dict):
        return []
    names = [x for k in ("preferred", "accepted") for x in value.get(k) or [] if isinstance(x, str)]
    return journalfacts_fold.format_names([x for x in names if "(" not in x and "（" not in x])


#: v1 `info.color_mode` 里认得的整句写法（「RGB」「RGB recommended, CMYK accepted」）；带限定的自由文字不认
_V1_COLOR = re.compile(
    r"(rgb|cmyk)( (recommended|accepted))?(, (rgb|cmyk)( (recommended|accepted))?)*", re.I
)
#: v1 那一行在色彩模式归类里的事实 id
_V1_COLOR_ID = "v1:info.color_mode"


def _v1_color_fact(row: dict) -> dict | None:
    value = row["value"] if isinstance(row["value"], list) else [row["value"]]
    if not all(isinstance(x, str) and _V1_COLOR.fullmatch(x.strip()) for x in value):
        return None
    return {
        "id": _V1_COLOR_ID,
        "subject": "color_mode",
        "relation": "in",
        "value": value,
        "strength": row["strength"],
        "origin": "journal",
        "quote": row["origin"].get("quote", ""),
    }


def _mark_color_modes(rows: list[dict], bundle: dict | None) -> None:
    """色彩模式行带上归类结果（ADR 0218 第 4 期 `color_mode`）：新旧两处的要求合起来归类，互相矛盾就都不判。
    只发给前端，不发给组件（`SIDECAR_FIELDS` 不含它）。"""
    facts = list((bundle or {}).get("facts") or [])
    v1 = [r for r in rows if r["origin"].get("path") == "info.color_mode"]
    facts += [f for f in map(_v1_color_fact, v1) if f is not None]
    marks = journalfacts_fold.color_modes(facts)
    for row in rows:
        origin = row["origin"]
        key = origin.get("fact_id") if origin.get("catalog") == "v2" else None
        if origin.get("path") == "info.color_mode":
            key = _V1_COLOR_ID
        row["color_mode"] = marks.get(key)


def _mark_file_size(rows: list[dict], bundle: dict | None) -> list[dict]:
    """单个图文件大小上限（ADR 0218 第 4 期 `file_size_max`）：被取用的那一行带上两条字节线，同一上限的其余几行并进它。"""
    cap = journalfacts_fold.file_size_cap(list((bundle or {}).get("facts") or []))
    if cap is None:
        return rows
    rows, row = _take_row(rows, cap)
    if row is not None:
        row["check"] = FILE_SIZE_CHECK
        row["source_state"] = "confirm"
        row["file_size"] = {"pass_max": cap["pass_max"], "over_above": cap["over_above"]}
    return rows


def _take_row(rows: list[dict], picked: dict) -> tuple[list[dict], dict | None]:
    """取用的那条 v2 事实的行（`picked["fact_id"]`）；`same` 里的几行并进它（`also`）。没有这一行 = None。"""
    by_fact = {r["origin"].get("fact_id"): r for r in rows if r["origin"].get("catalog") == "v2"}
    row = by_fact.get(picked["fact_id"])
    if row is None:
        return rows, None
    twins = [by_fact[fid] for fid in picked["same"] if fid in by_fact]
    row.setdefault("also", []).extend(t["origin"] for t in twins)
    return [r for r in rows if all(r is not t for t in twins)], row


def _mark_font_embedding(rows: list[dict], bundle: dict | None) -> list[dict]:
    """字体嵌入（ADR 0218 第 4 期 `font_embedding`）：可判的几条并成一行；语气由行上的「必须 / 建议」标签说。"""
    found = journalfacts_fold.font_embedding_requirement(list((bundle or {}).get("facts") or []))
    if found is None:
        return rows
    rows, row = _take_row(rows, found)
    if row is not None:
        row["check"] = FONT_EMBEDDING_CHECK
        row["source_state"] = "confirm"
    return rows


def _v1_rows(journal_id: str, catalog: dict | None) -> list[dict]:
    rows: list[dict] = []
    sources = journals.journal_sources(journal_id, catalog)
    for path, src in sources.items():
        if src.get("unset"):
            continue
        if path in V1_WIDTH_PATHS and "page_columns" in sources:
            continue  # 有 `page_columns` 时这两项由它派生，再列一遍就重了
        base = {
            "strength": src.get("strength", "unspecified"),
            "stage": src.get("stage", "any"),
            "source_state": V1_STATES.get(src["affects"], "confirm"),
            "has_condition_text": False,
            "origin": {
                "catalog": "v1",
                "path": path,
                "quote": src["quote"],
                "mark": src.get("mark", ""),
                "snapshot": copy.deepcopy(src.get("snapshot")),
                "link": src["link"],
                "retrieved": src["retrieved"],
            },
        }
        if path == "page_columns" and isinstance(src.get("value"), list):
            for col in src["value"]:
                width = col.get("width_mm") if isinstance(col, dict) else None
                if not _number(width):
                    continue
                column = V1_COLUMNS.get(str(col.get("id")))
                qualifier = col.get("qualifier", "exact")
                # 与预检同一口径（`preflight.judged_page_columns`）：只有 exact（等于）与 max（上限）真判过；
                # typical / recommended / range 只是写在指南里的数，记成 confirm，关系照旧是「等于这个宽度」
                judged = src["affects"] == "preflight" and qualifier in ("exact", "max")
                row = {
                    "check": "width_final",
                    "relation": "lte" if qualifier == "max" else "eq",
                    "value": width,
                    "unit": "mm",
                    "conditions": {"column": column} if column else {},
                    **base,
                }
                # 栏位 id 不在 `V1_COLUMNS` 里（Science 的 1-column / 2-columns / 3-columns）：条件里不写，
                # 稳定 id 仍要分得开，否则三档同 id，点一档等于点三档
                row["origin"] = {**base["origin"], "column_id": str(col.get("id") or width)}
                row["source_state"] = (
                    "preflight" if judged else "confirm"
                )  # 按这一栏的 qualifier，不按整条规则
                rows.append(row)
            continue
        if path in V1_WIDTH_PATHS:
            if _number(src.get("value")):
                rows.append(
                    {
                        "check": "width_final",
                        "relation": "eq",
                        "value": src["value"],
                        "unit": "mm",
                        "conditions": {"column": V1_WIDTH_PATHS[path]},
                        **base,
                    }
                )
            continue
        mapped = V1_PATHS.get(path)
        if mapped is None:
            rows.append(
                {
                    "check": None,
                    "relation": None,
                    "value": copy.deepcopy(src.get("value")),
                    "unit": None,
                    "conditions": {},
                    "formats": _v1_formats(path, src.get("value")),
                    **base,
                }
            )
            continue
        check, relation = mapped
        value = src.get("value")
        if check == "font_family":
            if not (isinstance(value, list) and value and all(isinstance(x, str) for x in value)):
                continue
        elif not _number(value):
            continue
        rows.append(
            {
                "check": check,
                "relation": relation,
                "value": copy.deepcopy(value),
                "unit": V1_UNITS.get(check),
                "conditions": {},
                **base,
            }
        )
    return rows


def _v2_check(fact: dict) -> tuple[str, str, Any, str | None] | None:
    """v2 事实 → (检查项, 关系, 值, 单位)；认不出的 = None（只进「需要你确认」，没有操作）。"""
    subject, relation, value, unit = (
        fact.get("subject"),
        fact.get("relation"),
        fact.get("value"),
        fact.get("unit"),
    )
    floor = journalfacts_fold.width_floor_mm(fact)
    if floor is not None and relation != "interval":
        return WIDTH_MIN_CHECK, "gte", floor, "mm"
    if subject == "width" and unit in ("mm", "in"):

        def mm(v):
            return round(v * MM_PER_IN, 3) if unit == "in" else v

        if relation == "eq" and _number(value):
            return "width_final", "eq", mm(value), "mm"
        # v2 的区间是对象 `{lower, upper, lower_inclusive, upper_inclusive}`（`journalfacts_contract._value`）
        if (
            relation == "interval"
            and isinstance(value, dict)
            and _number(value.get("lower"))
            and _number(value.get("upper"))
        ):
            return (
                "width_final",
                "interval",
                {**value, "lower": mm(value["lower"]), "upper": mm(value["upper"])},
                "mm",
            )
        return None
    height = journalfacts_fold.height_mm(fact)
    if height is not None:
        return HEIGHT_CHECK, "lte", height, "mm"
    if subject == "font_size" and unit == "pt" and _number(value):
        if relation in ("gte", "gt"):
            return "font_size_min", "gte", value, "pt"
        if relation in ("lte", "lt"):
            return "font_size_max", "lte", value, "pt"
        return None
    if subject == "font_family" and relation == "in" and isinstance(value, list) and value:
        if all(isinstance(x, str) and x.strip() for x in value):
            return "font_family", "in", list(value), None
        return None
    if subject == "raster_dpi" and unit == "dpi" and relation == "gte" and _number(value):
        return "raster_dpi_min", "gte", value, "dpi"
    if subject == "min_line_width" and unit == "pt" and relation == "gte" and _number(value):
        return "line_width_min", "gte", value, "pt"
    return None


def _is_requirement(fact: dict) -> bool:
    strength, subject = fact.get("strength"), fact.get("subject")
    return fact.get("origin") in ("journal", "publisher") and (
        strength in journalfacts_fold.LISTABLE
        or strength in journalfacts_fold.EXTRA_LISTABLE.get(subject, ())
    )


def _row_formats(fact: dict) -> list[str]:
    if fact.get("subject") not in journalfacts_fold.FORMAT_SUBJECTS:
        return []
    if fact.get("relation") != "in" or fact.get("conditions") or fact.get("condition_text"):
        return []
    return journalfacts_fold.format_names(fact.get("value"))


def _v2_rows(bundle: dict) -> list[dict]:
    folded = journalfacts_fold.fold(bundle)
    # 编号写法的规则单独记：投稿核对从不说它「符合」，出处行照旧进「需要你确认」，只在不一致时加一句
    label_keys: dict[object, list[str]] = {}
    fold_paths: dict[object, str] = {}
    for path, rule in folded["rules"].items():
        if path in journalfacts_fold.PANEL_LABEL_RULE_KEYS:
            key = journalfacts_fold.PANEL_LABEL_RULE_KEYS[path]
            label_keys.setdefault(rule.get("fact_id"), []).append(key)
        else:
            fold_paths[rule.get("fact_id")] = path
    folded_ids = set(fold_paths)
    sources = bundle.get("sources") or {}
    rows: list[dict] = []
    for fact in bundle.get("facts") or []:
        fid = fact.get("id")
        # 是不是「对作者的要求」与 `fold()` 同一道门（origin 与语气）：示例 / 允许 / 外来 origin 不收。
        # 不再按 `fold()` 的确认清单过滤——那份清单不列 `interval`（1.5 栏），这里要
        if not _is_requirement(fact):
            continue
        mapped = _v2_check(fact)
        check, relation, value, unit = (
            mapped if mapped else (None, fact.get("relation"), fact.get("value"), fact.get("unit"))
        )
        conditions = fact.get("conditions") if isinstance(fact.get("conditions"), dict) else {}
        src = sources.get(fact.get("source")) or {}
        text = fact.get("condition_text")
        rows.append(
            {
                "check": check,
                "relation": relation,
                "value": copy.deepcopy(value),
                "unit": unit,
                "strength": fact.get("strength", "unspecified"),
                "stage": V2_STAGES.get(fact.get("stage"), "any"),
                "source_state": "preflight" if fid in folded_ids else "confirm",
                "conditions": copy.deepcopy(conditions),
                "has_condition_text": isinstance(text, str) and bool(text.strip()),
                # 不带条件的格式名单：前端拿「这次保存成什么格式」对它，在名单里才算通过（ADR 0218 第 4 期）
                "formats": _row_formats(fact),
                "label_keys": label_keys.get(fid, []),
                "includes_caption": check == HEIGHT_CHECK
                and journalfacts_fold.height_includes_caption(fact),
                "origin": {
                    "catalog": "v2",
                    "fact_id": fid,
                    "fold_path": fold_paths.get(fid),
                    "subject": fact.get("subject"),
                    "quote": fact.get("quote", ""),
                    "condition_text": text if isinstance(text, str) else "",
                    "mark": fact.get("mark", ""),
                    "snapshot": copy.deepcopy(fact.get("snapshot")),
                    "link": src.get("url", ""),
                    "retrieved": src.get("retrieved", ""),
                },
            }
        )
        # 区间的下界折成了最小宽度：就在区间这一行上判，不另出一行
        if fold_paths.get(fid) == "min_width_mm" and check != WIDTH_MIN_CHECK:
            factor = journalfacts_fold.V2_WIDTH_MIN_FOLD_UNITS[fact["unit"]]
            mms = {k: round(fact["value"][k] * factor, 1) for k in ("lower", "upper")}
            bounds = {k: int(mm) if mm == int(mm) else mm for k, mm in mms.items()}
            rows[-1].update(
                check=WIDTH_MIN_CHECK,
                relation="interval",
                value={**fact["value"], **bounds},
                unit="mm",
            )
    return rows


def _same(a: dict, b: dict) -> bool:
    """同一条要求：检查项、关系、数值相同，`column` 条件不冲突（一边没写算不冲突）。"""
    ca, cb = (a["conditions"] or {}).get("column"), (b["conditions"] or {}).get("column")
    return (
        a["check"] == b["check"]
        and a["relation"] == b["relation"]
        and a["value"] == b["value"]
        and (ca is None or cb is None or ca == cb)
    )


def _merge(v1: list[dict], bundle: dict | None) -> list[dict]:
    """v1 / v2 合并，**以预检实际怎么判为准**（与 0155 §14 一致）：

    * v2 真折进预检的那条 v1 路径（`fold()` 的 rules 键）：v1 那几行不要，用 v2；
    * v1 判过（preflight）或只给建议（advice）的行一律保留——v2 的栏宽、字号今天不折，预检仍按 v1 判；
      v2 里数值相同的那条并进去（条件取 v2 的、出处多记一份），不再单列；
    * v1 只是展示（confirm）的行：同一检查项 v2 有就让给 v2。

    **会就地改 `v1` 里的行**（并进 v2 时补 `conditions` / `also`）：调用方每次都传新造的行（`requirements()`），
    以后要复用同一份 v1 行先 `copy.deepcopy`。
    """
    if bundle is None:
        return v1
    folded_paths = set(journalfacts_fold.fold(bundle)["rules"])
    v2 = _v2_rows(bundle)
    v2_checks = {r["check"] for r in v2 if r["check"] is not None}
    kept: list[dict] = []
    for row in v1:
        path = row["origin"].get("path")
        if path in folded_paths:
            continue
        if row["source_state"] == "confirm" and row["check"] in v2_checks:
            continue
        kept.append(row)
    out = list(kept)
    for row in v2:
        twin = next(
            (
                k
                for k in kept
                if k["check"] is not None and k["source_state"] != "confirm" and _same(k, row)
            ),
            None,
        )
        if twin is None:
            out.append(row)
            continue
        twin["conditions"] = {**(twin["conditions"] or {}), **(row["conditions"] or {})}
        twin["has_condition_text"] = twin["has_condition_text"] or row["has_condition_text"]
        twin.setdefault("also", []).append(row["origin"])
    return out


def effective_catalog() -> dict | None:
    """本机已同步、已验签的 v1 目录（`journalremote.load_cached`）；没有缓存 = None（`journals` 用随包种子）。"""
    from . import journalremote

    cached = journalremote.load_cached()
    return cached.catalog if cached is not None else None


def requirements(
    journal_id: str, *, catalog: dict | None = None, bundle: dict | None = None
) -> list[dict]:
    """这本期刊的要求表（ADR 0216 §九）。`bundle` 是本机已验签的 v2 刊包（没有 = 只用 v1）。

    v1 里没有这本刊、只有 v2 的（ADR 0155：只在 v2 的期刊）也行；两边都没有抛 `JournalCatalogError`。
    """
    try:
        v1 = _v1_rows(journal_id, catalog)
    except journals.JournalCatalogError:
        if bundle is None:
            raise
        v1 = []
    rows = _mark_font_embedding(_mark_file_size(_merge(v1, bundle), bundle), bundle)
    _mark_color_modes(rows, bundle)
    for i, row in enumerate(rows, 1):
        row["ref"] = f"r{i}"
        row["id"] = stable_id(row["origin"], row["conditions"])
        row["aliases"] = [stable_id(o, {}) for o in row.get("also", [])]
    return rows


def color_category(
    journal_id: str, *, catalog: dict | None = None, bundle: dict | None = None
) -> str | None:
    """这本刊的色彩模式归类（`rgb` / `cmyk` / `print_cmyk`，判不了 = None）：与 `run()` 回包里那一行同一处算出来。"""
    rows = requirements(journal_id, catalog=catalog, bundle=bundle)
    marks = {r["color_mode"] for r in rows if r.get("color_mode")}
    return marks.pop() if len(marks) == 1 else None


_color_memo: dict[tuple, str | None] = {}


def cached_color_category(journal_id: str) -> str | None:
    """`color_category`，读本机缓存的两份期刊库。读 v1 要把整份目录重新校验（秒级），所以按两份缓存的版本记住答案。"""
    from . import journalfacts_remote, journalremote

    root = journalremote.cache_dir()
    stamps = []
    for path in (root / journalremote.INDEX_NAME, root / "bundles"):
        try:
            st = path.stat()
            stamps.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stamps.append(None)
    cached = journalfacts_remote.cached_bundle(journal_id)
    rev, bundle = cached if cached is not None else (None, None)
    key = (journal_id, str(root), *stamps, rev)
    if key not in _color_memo:
        mode = color_category(journal_id, catalog=effective_catalog(), bundle=bundle)
        if len(_color_memo) >= 64:
            _color_memo.clear()
        _color_memo[key] = mode
        return mode
    return _color_memo[key]


def stable_id(origin: dict, conditions: dict) -> str:
    """跨次调用不变的行 id（ADR 0216 §九；`accept` 用它，`ref` 每次现编）：v2 `v2:<fact_id>`，
    v1 `v1:<规则路径>`，栏宽再加 `#<column>`。"""
    if origin.get("catalog") == "v2":
        return f"v2:{origin.get('fact_id')}"
    sid = f"v1:{origin.get('path')}"
    column = (conditions or {}).get("column") or origin.get("column_id")
    if origin.get("path") == "page_columns" and column:
        sid += f"#{column}"
    return sid


def sidecar_rows(rows: list[dict]) -> list[dict]:
    """只发组件认得的检查项、只发 `SIDECAR_FIELDS`；条件只留 `SIDECAR_CONDITIONS` 里的键（ADR 0198 §三）。"""
    out: list[dict] = []
    for row in rows:
        if row["check"] not in CHECKS:
            continue
        item = {k: copy.deepcopy(row[k]) for k in SIDECAR_FIELDS}
        raw = row["conditions"] or {}
        item["conditions"] = {
            k: v for k, v in raw.items() if k in SIDECAR_CONDITIONS and isinstance(v, str)
        }
        # 丢掉了任何条件（别的键：文章类型、图类……；或认得的键但值不是字符串）组件都判不了，
        # 记成「有文字条件」，组件只回 confirm
        if len(item["conditions"]) != len(raw):
            item["has_condition_text"] = True
        out.append(item)
    return out


# --------------------------------------------------------------------------- 量值、给组件的请求、校验（ADR 0216 §九）
class SubmissionCheckError(Exception):
    """这次没法一键改：`code` 给前端选一句话（`not_licensed` / `unavailable` / `invalid_plan` …）。
    组件给的结果一条不对就整份作废（所有要求退回 confirm，文档不动）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


STATES = ("pass", "choose", "fixable", "confirm", "not_applicable")
OPS = ("canvas.width", "text.size", "text.family", "line.width")
MAX_LINE_PT = 20.0
MIN_PT, MAX_PT = 1.0, 200.0
MAX_WIDTH_MM = 2000.0


def _label_letter(text: object) -> bool:
    from .quicklayoutfig import LABEL_RE

    return isinstance(text, str) and LABEL_RE.match(text.strip()) is not None


def measure_figure(
    manifest: dict, scale: float, prefix: str
) -> tuple[list[dict], dict[str, str], bool]:
    """一张图里画出来的文字：`(texts, ref → gid, 分图标签是否都认出了归属)`。

    `size_pt` 是读者在页面上量到的字号（脚本字号 × 缩放）。分图标签用一键排版同一套识别
    （`quicklayoutfig.analyze`，一个字母、从 a 起连续、每个都认得出管哪个轴）；看着像标签（单个字母）
    却没认出来的，算「认不出」——这块画布上那条字号上限只能 confirm（ADR 0216 §九）。
    """
    from . import preflight, quicklayoutfig

    try:
        labels = {lab.gid for lab in quicklayoutfig.analyze(manifest).labels}
    except ValueError:
        labels = set()
    hidden = preflight._hidden_legends(manifest)
    texts: list[dict] = []
    refs: dict[str, str] = {}
    known = True
    for i, (el, size) in enumerate(preflight._iter_font_elements(manifest, hidden), 1):
        gid = str(el.get("gid") or "")
        if not gid:
            continue
        is_label = gid in labels
        if not is_label and _label_letter(preflight._field(el, "text")):
            known = False
        ref = f"{prefix}t{i}"
        refs[ref] = gid
        family = preflight._field(el, "fontfamily")
        texts.append(
            {
                "ref": ref,
                "role": str(el.get("role") or "text"),
                "size_pt": round(size * scale, 3),
                "family": family if isinstance(family, str) else None,
                "panel_label": is_label,
                "editable": True,
            }
        )
    return texts, refs, known


def canvas_texts(raw: object, prefix: str) -> list[dict]:
    """前端送来的画布级文字（排版文档里的子图标签、文字框）：只量不改（`editable = false`）。"""
    out: list[dict] = []
    for i, t in enumerate(raw if isinstance(raw, list) else [], 1):
        if not isinstance(t, dict) or not _number(t.get("size_pt")):
            continue
        out.append(
            {
                "ref": f"{prefix}k{i}",
                "role": "canvas-text",
                "size_pt": float(t["size_pt"]),
                "family": t.get("family") if isinstance(t.get("family"), str) else None,
                "panel_label": t.get("panel_label") is True,
                "editable": False,
            }
        )
    return out


def validate_result(result: object, payload: dict) -> dict:
    """组件结果的逐条校验（ADR 0216 §九）。任何一条不过抛 `invalid_plan`，不做部分采用。

    形状不对（集合类型错、ref 不是字符串……）同样是 `invalid_plan`，不让 `TypeError` 之类漏出去。"""
    try:
        return _validate_result(result, payload)
    except SubmissionCheckError:
        raise
    except (TypeError, KeyError, AttributeError, ValueError) as exc:
        raise SubmissionCheckError("invalid_plan", f"shape: {exc}") from exc


def _strs(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise SubmissionCheckError("invalid_plan", "expected a list of refs")
    return value


def _validate_result(result: object, payload: dict) -> dict:
    if not isinstance(result, dict):
        raise SubmissionCheckError("invalid_plan", "result")
    rows = {r["ref"]: r for r in payload["requirements"]}
    canvases = {c["ref"]: c for c in payload["canvases"]}
    texts = {t["ref"]: (c["ref"], t) for c in payload["canvases"] for t in c["texts"]}
    ops: dict[str, dict] = {}
    raw_ops, raw_reqs = result.get("ops", []), result.get("requirements", [])
    if not isinstance(raw_ops, list) or not isinstance(raw_reqs, list):
        raise SubmissionCheckError("invalid_plan", "ops / requirements")
    for op in raw_ops:
        if (
            not isinstance(op, dict)
            or op.get("op") not in OPS
            or not isinstance(op.get("ref"), str)
        ):
            raise SubmissionCheckError("invalid_plan", "op")
        if op["ref"] in ops or op.get("canvas") not in canvases:
            raise SubmissionCheckError("invalid_plan", "op ref / canvas")
        canvas = canvases[op["canvas"]]
        if op["op"] == "canvas.width":
            w = op.get("width_mm")
            if not canvas.get("width_adjustable") or not _number(w) or not 0 < w <= MAX_WIDTH_MM:
                raise SubmissionCheckError("invalid_plan", "canvas.width")
        elif op["op"] == "line.width":
            w = op.get("width_pt")
            if not _number(w) or not 0 < w <= MAX_LINE_PT:
                raise SubmissionCheckError("invalid_plan", "line.width")
        else:
            refs = _strs(op.get("texts"))
            if not refs:
                raise SubmissionCheckError("invalid_plan", "texts")
            for ref in refs:
                owner = texts.get(ref)
                if owner is None or owner[0] != canvas["ref"] or not owner[1]["editable"]:
                    raise SubmissionCheckError("invalid_plan", "text ref")
            if op["op"] == "text.size":
                size = op.get("size_pt")
                if not _number(size) or not MIN_PT <= size <= MAX_PT:
                    raise SubmissionCheckError("invalid_plan", "size_pt")
            elif not isinstance(op.get("family"), str) or not op["family"].strip():
                raise SubmissionCheckError("invalid_plan", "family")
        ops[op["ref"]] = op
    states: dict[str, dict] = {}
    for item in raw_reqs:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("ref"), str)
            or item["ref"] not in rows
            or item["ref"] in states
        ):
            raise SubmissionCheckError("invalid_plan", "requirement ref")
        row = rows[item["ref"]]
        if item.get("state") not in STATES:
            raise SubmissionCheckError("invalid_plan", "state")
        per = item.get("per_canvas") or []
        if not isinstance(per, list):
            raise SubmissionCheckError("invalid_plan", "per_canvas")
        for pc in per:
            if (
                not isinstance(pc, dict)
                or not isinstance(pc.get("canvas"), str)
                or pc["canvas"] not in canvases
            ):
                raise SubmissionCheckError("invalid_plan", "per_canvas ref")
            if pc.get("state") not in STATES:
                raise SubmissionCheckError("invalid_plan", "per_canvas state")
            for oref in _strs(pc.get("ops", [])):
                op = ops.get(oref)
                if op is None or op["canvas"] != pc["canvas"]:
                    raise SubmissionCheckError("invalid_plan", "per_canvas op")
                _check_op_against_row(op, row, texts)
        if row["check"] == "font_size_max":
            for pc in per:
                if pc["state"] == "fixable" and not canvases[pc["canvas"]].get(
                    "panel_labels_known"
                ):
                    raise SubmissionCheckError(
                        "invalid_plan", "max size on a canvas with unknown labels"
                    )
        if (
            "pass" in {item["state"], *(pc["state"] for pc in per)}
            and row["source_state"] != "preflight"
        ):
            raise SubmissionCheckError("invalid_plan", "pass on a row the engine did not judge")
        states[item["ref"]] = item
    return {"requirements": states, "ops": ops}


def _check_op_against_row(op: dict, row: dict, texts: dict) -> None:
    """操作必须对得上它所属的那条要求：字体在名单里；字号上限不碰分图标签（这本刊另有分图标签要求时）。"""
    if op["op"] == "text.family":
        if row["check"] != "font_family" or op["family"] not in (row["value"] or []):
            raise SubmissionCheckError("invalid_plan", "family not in the list")
    if op["op"] == "text.size":
        if row["check"] not in ("font_size_min", "font_size_max"):
            raise SubmissionCheckError("invalid_plan", "text.size on a non-size row")
        if row["conditions"].get("text_role") == "other_text" or row["check"] == "font_size_max":
            if any(texts[r][1]["panel_label"] for r in op["texts"]):
                raise SubmissionCheckError("invalid_plan", "panel label in a body-text op")
    if op["op"] == "canvas.width" and row["check"] != "width_final":
        raise SubmissionCheckError("invalid_plan", "canvas.width on a non-width row")
    if op["op"] == "line.width" and (
        row["check"] != "line_width_min" or op["width_pt"] < row["value"] - 0.05
    ):
        raise SubmissionCheckError(
            "invalid_plan", "line.width on a non-line row / below the minimum"
        )


def chosen_ops(
    checked: dict,
    rows: list[dict],
    accept: list[str],
    scoped: dict[str, set[str]] | None = None,
) -> list[dict]:
    """这次要落的操作：判过（preflight）的行自动落；别的行只有用户点过（`accept` 里有它的稳定 id 或别名）才落。
    `scoped`：只在某几块画布上点过的（稳定 id → 画布短号；如「图 3 放单栏」只给图 3，不连带别的也要选栏的图）。
    同一个操作被几条要求引用只落一次。图宽先落（字号要按新的缩放算）。"""
    wanted = set(accept)
    scoped = scoped or {}
    by_ref = {r["ref"]: r for r in rows}
    picked: dict[str, dict] = {}
    for ref, item in checked["requirements"].items():
        row = by_ref[ref]
        names = {row["id"], *row["aliases"]}
        everywhere = bool(names & wanted)
        here = set().union(*(scoped.get(n, set()) for n in names))
        if row["source_state"] != "preflight" and not everywhere and not here:
            continue
        for pc in item.get("per_canvas") or []:
            accepted = everywhere or pc.get("canvas") in here
            if row["source_state"] != "preflight" and not accepted:
                continue
            # 判过的行只自动落「能改」的；「要你选」（如栏宽二选一）只在用户点了那一条之后才落（ADR 0216 §五）
            ok_states = ("fixable", "choose") if accepted else ("fixable",)
            if pc.get("state") not in ok_states:
                continue
            for oref in pc.get("ops") or []:
                picked.setdefault(oref, {**checked["ops"][oref], "row": ref})
    # 一块画布只能是一档宽度：同一块画布挑中了不止一个改宽度（如组头「全部处理」把单栏、双栏都点了）就一个都不落，
    # 那几条留在「要你选」
    widths: dict[str, set] = {}
    for o in picked.values():
        if o["op"] == "canvas.width":
            widths.setdefault(o["canvas"], set()).add(float(o["width_mm"]))
    picked = {
        k: o
        for k, o in picked.items()
        if o["op"] != "canvas.width" or len(widths[o["canvas"]]) == 1
    }
    order = {"canvas.width": 0, "text.size": 1, "text.family": 2, "line.width": 3}
    return sorted(picked.values(), key=lambda o: (order[o["op"]], o["ref"]))


def specfix_request(
    op: dict, row: dict, refs: dict[str, str], profile: dict
) -> tuple[dict, list[dict]]:
    """把一条字号 / 字体操作翻成免费 specfix 事务的输入：`(这次用的规范, only)`（ADR 0216 §九）。
    只修 `texts` 对应的 gid；目标值写进这次事务的规范，层级、回滚、真实渲染裁决都照单图修正走。"""
    prof = copy.deepcopy(profile)
    gids = [refs[r] for r in op["texts"] if r in refs]
    if op["op"] == "text.family":
        fam = dict(prof.get("font_family") or {})
        fam["latin"], fam["latin_accepted"] = op["family"], [op["family"]]
        prof["font_family"] = fam
        rule = "font-family-substituted"
    elif row["check"] == "font_size_max":
        prof["max_font_size_pt"] = float(op["size_pt"])
        rule = "font-too-large"
    else:
        target = float(op["size_pt"])
        prof["min_effective_font_size_pt"] = target
        floor = prof.get("absolute_min_font_size_pt")
        if _number(floor) and floor > target:
            prof["absolute_min_font_size_pt"] = target
        rule = "font-too-small"
    sev = dict(prof.get("severity") or {})
    sev[rule] = "warn"
    prof["severity"] = sev
    # 低于绝对下限的字报的是 `font-below-absolute-floor`，不是 `font-too-small`：抬字号时两条都点名，否则修不到它
    rules = [rule, "font-below-absolute-floor"] if rule == "font-too-small" else [rule]
    return prof, [{"rule": r, "gid": g} for g in gids for r in rules]


def satisfied(row: dict, value: float | str | None) -> bool:
    """重新量到的值满足这条要求没有（不信组件给的数，ADR 0216 §九）。"""
    target = row["value"]
    if row["check"] == "font_family":
        return isinstance(value, str) and value.lower() in {str(x).lower() for x in target}
    if not _number(value):
        return False
    tol = 0.05
    if row["relation"] == "lte":
        return value <= target + tol
    if row["relation"] == "gte":
        return value >= target - tol
    if row["relation"] == "eq":
        return abs(value - target) <= (0.5 if row["check"] == "width_final" else tol)
    if row["relation"] == "interval" and isinstance(target, dict):
        return target["lower"] - tol <= value <= target["upper"] + tol
    return False


CMD = "submission_check.plan"


def ask(payload: dict, *, solver=None) -> dict:
    """问闭源组件、校验结果。`solver` 给测试注入；缺省经 `prohost.call`（调用方已判过 `licensed()`）。
    组件不在、版本旧、超时、崩溃一律 `unavailable`；结果不合契约一律 `invalid_plan`。"""
    from . import prohost

    try:
        result = (
            solver(payload) if solver is not None else prohost.call(CMD, payload, feature=FEATURE)
        )
    except prohost.ProUnavailable as exc:
        raise SubmissionCheckError("unavailable", exc.code) from exc
    return validate_result(result, payload)


# --------------------------------------------------------------------------- 编排（ADR 0216 §八.2：只算不写）
@dataclass(eq=False)
class Figure:
    """画布上的一张图。`render(patches)` 由调用方给（app.py 用 worker，测试注入）；本模块不碰文档、不落盘。"""

    key: str
    rel_id: str
    base: list
    box: list[float]  # 画布上的摆放 [x, y, w, h]（mm）
    render: Callable[[list], dict]
    patches: list = field(default_factory=list)
    manifest: dict | None = None
    refs: dict[str, str] = field(default_factory=dict)  # 文字短号 → gid
    labels_known: bool = True

    @property
    def size_mm(self) -> list[float]:
        size = (self.manifest or {}).get("size_mm")
        return [float(size[0]), float(size[1])]

    @property
    def scale(self) -> float:
        w = self.size_mm[0]
        return self.box[2] / w if w > 0 else 1.0


@dataclass
class Canvas:
    key: str
    page: dict  # {w, h}（mm）
    figures: list[Figure]
    canvas_texts: list = field(default_factory=list)  # 前端送来的画布级文字
    canvas_labels_known: bool = True
    only_figure: bool = False  # 前端说画布上除了这张图没有别的对象（改图宽的前提，见 `_fills`）
    profile: dict | None = None


#: 单图画布：图铺满画布（摆放与页面之差不超过这个数）才算「改图宽 = 改这张图的图幅」
FILL_TOL_MM = 0.5
SCALE_TOL = 0.01


def _render(fig: Figure, patches: list) -> None:
    resp = fig.render(patches)
    m = resp.get("manifest") if isinstance(resp, dict) else None
    size = (m or {}).get("size_mm")
    if (
        not isinstance(m, dict)
        or resp.get("warnings")
        or not (
            isinstance(size, list) and len(size) == 2 and all(_number(v) and v > 0 for v in size)
        )
    ):
        raise SubmissionCheckError("render_failed", fig.rel_id)
    fig.manifest = m
    fig.patches = list(patches)


def _fills(c: Canvas) -> bool:
    """改图宽 = 改这张图的图幅，只在最稳妥的情形下成立：画布上只有这一张图、铺满画布、按原尺寸显示（缩放 = 1），
    并且前端说了画布上没有别的对象（箭头、形状、子图标签——它们不会跟着挪）。别的情形改宽度是一键排版的事。"""
    if len(c.figures) != 1 or not c.only_figure:
        return False
    fig = c.figures[0]
    x, y, w, h = fig.box
    return (
        abs(x) <= FILL_TOL_MM
        and abs(y) <= FILL_TOL_MM
        and abs(w - float(c.page["w"])) <= FILL_TOL_MM
        and abs(h - float(c.page["h"])) <= FILL_TOL_MM
        and abs(fig.scale - 1.0) <= SCALE_TOL
    )


def _measure(ci: int, c: Canvas) -> tuple[dict, dict[str, tuple[Figure, str]]]:
    """一块画布的量值（给组件）与这次发出去的文字短号 → (图, gid)。短号只在这一次解析，之后一律用 gid。"""
    texts: list[dict] = []
    known = c.canvas_labels_known
    where: dict[str, tuple[Figure, str]] = {}
    for fi, fig in enumerate(c.figures, 1):
        t, refs, ok = measure_figure(fig.manifest or {}, fig.scale, f"c{ci}f{fi}")
        where |= {r: (fig, g) for r, g in refs.items()}
        texts += t
        known = known and ok
    texts += canvas_texts(c.canvas_texts, f"c{ci}")
    payload = {
        "ref": f"c{ci}",
        "width_mm": round(float(c.page["w"]), 3),
        "height_mm": round(float(c.page["h"]), 3),
        "width_adjustable": _fills(c),
        "texts": texts,
        "panel_labels_known": known,
        "preflight": sorted({i["id"] for f in c.figures for i in _issues(f, c.profile)}),
        # 页面上最细的那根数据线（pt；与预检「数据线宽下限」同一个求值器量）；没有数据线 = None
        "line_width_min_pt": _min_line_pt(c),
    }
    return payload, where


def _issues(fig: Figure, profile: dict | None) -> list[dict]:
    """这张图此刻的免费预检问题（与问题面板同一个求值器；`specfix.profile_issues`）。"""
    from . import specfix

    if profile is None or fig.manifest is None:
        return []
    return specfix.profile_issues(fig.manifest, profile, fig.scale)


def _upsert(patches: list, gid: str, prop: str, value) -> list:
    out = [p for p in patches if not (p.get("gid") == gid and p.get("prop") == prop)]
    return out + [{"gid": gid, "prop": prop, "value": value}]


def _touched(before: list, after: list) -> set[str]:
    old = {(p.get("gid"), p.get("prop"), repr(p.get("value"))) for p in before}
    return {
        p.get("gid")
        for p in after
        if (p.get("gid"), p.get("prop"), repr(p.get("value"))) not in old
    }


def _apply_width(c: Canvas, op: dict) -> bool:
    """单图画布改图宽（只在 `_fills` 成立时会到这里）：缩放本来就是 1，高度等比，摆放与页面跟着改。"""
    fig = c.figures[0]
    ratio = float(c.page["h"]) / float(c.page["w"])
    w = float(op["width_mm"])
    h = round(w * ratio, 3)
    _render(fig, _upsert(fig.patches, "figure", "size_mm", [w, h]))
    fig.box = [0.0, 0.0, w, h]
    c.page = {"w": w, "h": h}
    return True


def _apply_text(
    c: Canvas, op: dict, row: dict, profile: dict, gids: dict[Figure, set[str]]
) -> bool:
    """字号 / 字体：逐张图交给免费的 specfix 事务；实际改到的元素必须都在这条操作里、且不是分图标签。"""
    from . import specfix

    done = True
    for fig, wanted in gids.items():
        refs = {f"g{i}": g for i, g in enumerate(sorted(wanted))}
        prof, only = specfix_request({**op, "texts": list(refs)}, row, refs, profile)
        before = list(fig.patches)
        out = specfix.transaction(fig.render, before, fig.scale, prof, only)
        after = out.get("patches") if out.get("ok") else None
        if not isinstance(after, list) or not _touched(before, after) <= wanted:
            _render(fig, before)  # specfix 改到了别处（层级补齐等）或没修成：这张图不采用
            done = False
            continue
        _render(fig, after)
    return done


def _applicable(row: dict, t: dict) -> bool:
    """这条要求管不管这段文字：正文字号上限、写明「其余文字」的字号要求都不管分图标签；分图标签那条只管分图标签。"""
    role = (row["conditions"] or {}).get("text_role")
    if role == "panel_label":
        return t["panel_label"]
    if role == "other_text" or row["check"] == "font_size_max":
        return not t["panel_label"]
    return True


def _thin_lines(fig: Figure, profile: dict | None, below: float) -> list[tuple[str, float]]:
    """这张图上页面有效线宽低于 `below` 的数据线 `(gid, 有效 pt)`：照预检「数据线宽下限」同一个求值器
    （`line-width-below-min`），把下限临时设成 `below` 来量。"""
    from . import specfix

    if fig.manifest is None:
        return []
    prof = copy.deepcopy(profile or {})
    prof["min_line_width_pt"] = below
    sev = dict(prof.get("severity") or {})
    sev["line-width-below-min"] = "warn"
    prof["severity"] = sev
    out = []
    for i in specfix.profile_issues(fig.manifest, prof, fig.scale):
        eff = (i.get("detail") or {}).get("effective_pt")
        if i.get("id") == "line-width-below-min" and i.get("gids") and _number(eff):
            out.append((str(i["gids"][0]), float(eff)))
    return out


#: 量最细数据线时的「下限」：比任何期刊的要求都大，所有数据线都会被报出来
_LINE_PROBE_PT = 1000.0


def _min_line_pt(c: Canvas) -> float | None:
    vals = [eff for f in c.figures for _, eff in _thin_lines(f, c.profile, _LINE_PROBE_PT)]
    return round(min(vals), 3) if vals else None


def _apply_lines(c: Canvas, op: dict) -> bool:
    """线宽：把这块画布上低于目标的数据线加粗到目标（页面有效值），直接写 `linewidth` 覆盖再渲染。
    免费的 specfix 没有「数据线宽下限」这条修法（它只把线宽吸到档位），所以这一步在这里做；改完由调用方重新量。"""
    from .specfix import _field, _has

    want = float(op["width_pt"])
    done = True
    for fig in c.figures:
        thin = dict(_thin_lines(fig, c.profile, want - 1e-9))
        if not thin:
            continue
        by_gid = {str(e.get("gid")): e for e in (fig.manifest or {}).get("elements") or []}
        patches = list(fig.patches)
        for gid in thin:
            el = by_gid.get(gid)
            if el is None or not _has(el, "linewidth") or not _number(_field(el, "linewidth")):
                done = False  # 这根线没有可改的线宽：改不了，留在「需要你确认」
                continue
            patches = _upsert(patches, gid, "linewidth", round(want / fig.scale, 3))
        if patches != fig.patches:
            _render(fig, patches)
    return done


def _remeasure_ok(op: dict, row: dict, c: Canvas) -> bool:
    """落完之后对真实渲染重新量：**这块画布上这条要求管的全部文字**都满足才算（不只看改过的那几处，
    也算上改不了的画布级文字）。改了的照样保留；还有不满足的，这条在这块画布上留在「需要你确认」。"""
    if op["op"] == "canvas.width":
        return satisfied(row, float(c.page["w"]))
    if op["op"] == "line.width":
        low = _min_line_pt(c)
        return low is not None and satisfied(row, low)
    key = "family" if op["op"] == "text.family" else "size_pt"
    texts: list[dict] = []
    for fig in c.figures:
        got, _, _ = measure_figure(fig.manifest or {}, fig.scale, "z")
        texts += got
    texts += canvas_texts(c.canvas_texts, "z")
    values = [t[key] for t in texts if _applicable(row, t)]
    return bool(values) and all(satisfied(row, v) for v in values)


def _rule_of(row: dict) -> str | None:
    """判过的行对应预检的哪条规则（`journals.SEVERITY_BUMP`）；栏宽另按页面宽度判。"""
    path = row["origin"].get("path") or row["origin"].get("fold_path")
    return journals.SEVERITY_BUMP.get(path) if path else None


def _rejudge(row: dict, c: Canvas) -> bool | None:
    """最终画布上重新判一次判过的行：True = 符合、False = 不符合、None = 这条判不了（交给组件的说法）。"""
    if row["source_state"] != "preflight":
        return None
    if row["check"] == "width_final":
        return satisfied(row, float(c.page["w"]))
    rule = _rule_of(row)
    if rule is None:
        return None
    return not any(i["id"] == rule for f in c.figures for i in _issues(f, c.profile))


def _column_choice(row: dict) -> bool:
    """栏宽的几档（等于某个宽度、或 1.5 栏那种区间）互为备选：图只要是其中一档就行。上限（lte）不算备选。"""
    return row["check"] == "width_final" and row["relation"] in ("eq", "interval")


def _fits_a_column(rows: list[dict], c: Canvas) -> bool:
    """最终页宽是不是这本刊的某一档栏宽。"""
    width = float(c.page["w"])
    return any(_column_choice(r) and satisfied(r, width) for r in rows)


#: 还没落的操作给前端的目标值（按钮上的字：「加宽到 89 mm」「改成 7 pt」「换成 Arial」）；不给文字短号
TARGET_KEYS = {
    "canvas.width": "width_mm",
    "text.size": "size_pt",
    "text.family": "family",
    "line.width": "width_pt",
}


def _pending_target(pc: dict, ops: dict[str, dict]) -> dict | None:
    for oref in pc.get("ops") or []:
        op = ops.get(oref)
        if op is not None:
            key = TARGET_KEYS[op["op"]]
            return {"op": op["op"], key: op[key]}
    return None


def _final_state(
    row: dict,
    item: dict | None,
    results: dict,
    canvases: dict,
    fits: dict[str, bool] | None = None,
    ops: dict[str, dict] | None = None,
) -> dict:
    """每条要求最后怎么说（开源侧判，ADR 0216 §九）：
    落了操作的按重新量到的值记 `fixed`，没成退回 `confirm`；没落操作的判过的行在**最终画布**上重新判，
    `pass` 只给重新判过还符合的；改宽度后不再符合的退回 `confirm`。

    栏宽几档互为备选（`fits`：画布最终页宽是不是某一档）：图已经是单栏宽，双栏那条在这块画布上就是
    `not_applicable`，不退回 confirm、也不再给「加宽到双栏」的按钮；一档都不是，判过的那几档照旧退回 confirm。"""
    per = []
    for pc in (item or {}).get("per_canvas") or []:
        c = canvases[pc["canvas"]]
        ran = [results[o] for o in pc.get("ops") or [] if o in results]
        st = pc["state"]
        if ran:
            st = "fixed" if all(ran) else "confirm"
            if st == "fixed" and row["check"] == "width_final":
                # 后面的操作可能又改了页宽：按最终页宽再核一次
                st = "fixed" if satisfied(row, float(c.page["w"])) else "confirm"
        elif (
            _column_choice(row)
            and (fits or {}).get(pc["canvas"])
            and not satisfied(row, float(c.page["w"]))
        ):
            st = "not_applicable"
        else:
            ok = _rejudge(row, c)
            if st == "pass" and ok is not True:
                st = "confirm"
            elif ok is False and st in ("not_applicable",):
                st = "confirm"
        item_out = {"canvas": pc["canvas"], "state": st}
        if st in ("fixable", "choose"):
            target = _pending_target(pc, ops or {})
            if target:
                item_out["target"] = target
        per.append(item_out)
    if not per:
        state = (item or {}).get("state", "confirm")
        if state in ("pass", "fixed"):
            state = "confirm"  # 没有逐画布的依据就不说「判过」
        return {"state": state, "per_canvas": per}
    for worst in ("confirm", "choose", "fixable"):
        if any(p["state"] == worst for p in per):
            return {"state": worst, "per_canvas": per}
    if any(p["state"] == "fixed" for p in per):
        return {"state": "fixed", "per_canvas": per}
    if all(p["state"] == "not_applicable" for p in per):
        return {"state": "not_applicable", "per_canvas": per}
    return {"state": "pass", "per_canvas": per}


def _height_state(row: dict, canvases: dict) -> dict:
    """最大高度（ADR 0218 第 4 期）：开源侧直接拿画布高度判，与预检 `page_height_cap` 同一口径。

    大小开本两档只有一档管这块画布，另一档 `not_applicable`；含图注的上限没超过也只能 `confirm`。"""
    from . import preflight

    path = row["origin"].get("fold_path")
    if row["source_state"] != "preflight" or not path:
        return {"state": "confirm", "per_canvas": []}
    per = []
    for ref, c in canvases.items():
        over = False
        found = preflight.page_height_cap(c.profile, float(c.page["w"]))
        if found is None or found[0] != path:
            state = "not_applicable"
        elif over := preflight.over_height_cap(found[1], float(c.page["h"]), c.profile):
            state = "confirm"
        else:
            state = "confirm" if row.get("includes_caption") else "pass"
        # 超出和「含图注、判不了」都是 confirm，超出的要说得出来
        per.append({"canvas": ref, "state": state, **({"over": True} if over else {})})
    states = {p["state"] for p in per}
    for state in ("confirm", "pass"):
        if state in states:
            return {"state": state, "per_canvas": per}
    return {"state": "not_applicable" if per else "confirm", "per_canvas": per}


def _width_min_state(row: dict, canvases: dict) -> dict:
    """最小宽度（ADR 0218 第 4 期）：开源侧按整页宽判，与预检 `reports_width_floor` 同一口径。

    窄于下限但页宽另报、或正好是某一栏宽的：`confirm`，不说「小于下限」也不说「符合」。
    原文是一段区间的，超出上界同样只留 `confirm`：上界没有对应的预检判据，不下结论。"""
    from . import preflight

    if row["source_state"] != "preflight" or row["origin"].get("fold_path") != "min_width_mm":
        return {"state": "confirm", "per_canvas": []}
    upper = row["value"]["upper"] if row["relation"] == "interval" else None
    per = []
    for ref, c in canvases.items():
        w = float(c.page["w"])
        under = preflight.reports_width_floor(c.profile, w, w)
        short = preflight.below_width_floor(c.profile, w)
        above = upper is not None and w > upper + preflight.width_tolerance(c.profile)
        unknown = short or above or preflight.width_floor(c.profile) is None
        state = "confirm" if unknown else "pass"
        per.append({"canvas": ref, "state": state, **({"under": True} if under else {})})
    state = "confirm" if not per or any(p["state"] == "confirm" for p in per) else "pass"
    return {"state": state, "per_canvas": per}


def _label_state(row: dict, canvases: dict) -> dict:
    """子图编号写法（ADR 0218 第 4 期）：开源侧看画布上自己的编号，与预检 `panel_label_mismatch` 同一口径。
    一律 `confirm`，只有不一致的画布记一笔 `mismatch`。"""
    from . import preflight

    per = []
    for ref, c in canvases.items():
        if any(
            set(preflight.panel_label_mismatch(c.profile, t.get("label"), t.get("bold")))
            & set(row["label_keys"])
            for t in c.canvas_texts
            if isinstance(t, dict) and t.get("panel_label") is True
        ):
            per.append({"canvas": ref, "state": "confirm", "mismatch": True})
    return {"state": "confirm", "per_canvas": per}


def _with_label_mismatch(final: dict, row: dict, canvases: dict) -> dict:
    """同一句原文既管字号 / 字体又管编号写法：判过的结论照留，编号写法不一致的画布补记 `mismatch`，不再说「符合」。
    还有东西可改的画布留着原来的状态，一键改的按钮不丢。"""
    bad = {pc["canvas"] for pc in _label_state(row, canvases)["per_canvas"]}
    if not bad:
        return final
    per = {pc["canvas"]: pc for pc in final["per_canvas"]}
    for ref in canvases:
        if ref in bad:
            pc = per.get(ref) or {"canvas": ref, "state": "confirm"}
            keep = pc["state"] in ("fixable", "choose")
            per[ref] = {**pc, "state": pc["state"] if keep else "confirm", "mismatch": True}
    states = {pc["state"] for pc in per.values()}
    state = next(s for s in ("confirm", "choose", "fixable") if s in states)
    return {"state": state, "per_canvas": list(per.values())}


def run(
    canvases: list[Canvas],
    *,
    journal_id: str,
    profile: dict,
    accept: list[str] | None = None,
    solver=None,
    catalog: dict | None = None,
    bundle: dict | None = None,
) -> dict:
    """投稿核对的一次计算（ADR 0216 §九）。**只算不写**：回每块画布每张图的最终全量覆盖与逐条要求的状态，
    由前端一次 commit。某块画布按 B0 都出不了图就放进 `skipped`，其余照常（§五）；
    其余失败抛 `SubmissionCheckError`，调用方把每张图的 worker 回到 B0（或作废）。"""
    if not licensed():
        raise SubmissionCheckError("not_licensed")
    rows = requirements(journal_id, catalog=catalog, bundle=bundle)
    ready: list[Canvas] = []
    skipped: list[dict] = []
    for c in canvases:
        c.profile = profile
        try:
            for fig in c.figures:
                _render(fig, list(fig.base))
        except Exception as exc:  # noqa: BLE001 — 这块画布这次先不带，其余照常
            LOG.info("投稿核对：画布 %s 出不了图，先不带它: %s", c.key, exc)
            skipped.append({"key": c.key, "reason": "render_failed"})
            continue
        ready.append(c)
    measured = [_measure(i, c) for i, c in enumerate(ready, 1)]
    payload = {"requirements": sidecar_rows(rows), "canvases": [m[0] for m in measured]}
    checked = ask(payload, solver=solver)
    where = {r: loc for _, refs in measured for r, loc in refs.items()}
    by_ref = {r["ref"]: r for r in rows}
    by_canvas = {f"c{i}": c for i, c in enumerate(ready, 1)}
    results: dict[str, bool] = {}
    # 「<稳定 id>@<画布 key>」= 只在那块画布上点了它
    key_ref = {c.key: ref for ref, c in by_canvas.items()}
    plain: list[str] = []
    scoped: dict[str, set[str]] = {}
    for a in accept or []:
        rid, sep, ckey = a.rpartition("@")
        if sep and rid and ckey in key_ref:
            scoped.setdefault(rid, set()).add(key_ref[ckey])
        elif not sep:
            plain.append(a)
    for op in chosen_ops(checked, rows, plain, scoped):
        c = by_canvas[op["canvas"]]
        row = by_ref[op["row"]]
        gids: dict[Figure, set[str]] = {}
        for ref in op.get("texts") or []:
            fig, gid = where[ref]
            gids.setdefault(fig, set()).add(gid)
        if _remeasure_ok(op, row, c):
            # 前面的操作已经让这条成立了（同一句原文在两个刊库各记一条、或两档同宽）：不再改，算改成了
            results[op["ref"]] = True
            continue
        if op["op"] == "canvas.width":
            ok = _apply_width(c, op)
        elif op["op"] == "line.width":
            ok = _apply_lines(c, op)
        else:
            ok = _apply_text(c, op, row, profile, gids)
        results[op["ref"]] = ok and _remeasure_ok(op, row, c)
    fits = {ref: _fits_a_column(rows, c) for ref, c in by_canvas.items()}
    reqs = []
    for row in rows:
        item = checked["requirements"].get(row["ref"])
        if row["check"] in CHECKS:
            final = _final_state(row, item, results, by_canvas, fits, checked["ops"])
            if row.get("label_keys"):
                final = _with_label_mismatch(final, row, by_canvas)
        elif row["check"] == HEIGHT_CHECK:
            final = _height_state(row, by_canvas)
        elif row["check"] == WIDTH_MIN_CHECK:
            final = _width_min_state(row, by_canvas)
        elif row.get("label_keys"):
            final = _label_state(row, by_canvas)
        else:
            final = {"state": "confirm", "per_canvas": []}
        reqs.append(
            {
                "id": row["id"],
                "aliases": row["aliases"],
                "check": row["check"],
                "relation": row["relation"],
                "value": row["value"],
                "unit": row["unit"],
                "strength": row["strength"],
                "stage": row["stage"],
                "source_state": row["source_state"],
                "conditions": row["conditions"],
                "origin": row["origin"],
                "formats": row.get("formats", []),
                "file_size": row.get("file_size"),
                "color_mode": row.get("color_mode"),
                "also": row.get("also", []),
                "state": final["state"],
                "per_canvas": [
                    {**pc, "canvas": by_canvas[pc["canvas"]].key} for pc in final["per_canvas"]
                ],
            }
        )
    return {
        "ok": True,
        "canvases": [
            {
                "key": c.key,
                "page": dict(c.page),
                "figures": [{"key": f.key, "patches": f.patches, "box": f.box} for f in c.figures],
            }
            for c in ready
        ],
        "requirements": reqs,
        "skipped": skipped,
    }
