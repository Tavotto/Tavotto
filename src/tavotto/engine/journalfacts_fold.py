"""v2 来源事实 → 预检能用的东西（ADR 0155 §14 修订，2026-11-17 用户拍板）。

纯函数、纯标准库：输入一份已验签的 v2 刊包，输出两样——

* `rules` / `sources`：**v1 同形**的期刊规则与来源（`journals.py` 的 rule / source 形状），
  前端叠到该刊的 v1 条目上之后走**现有**折叠与求值器（`journals.ts` 的 `overrideOf` 与两侧预检）；
  这里不判任何东西、不新增判据，只决定「哪些 v2 事实可以当 v1 规则用」。
* `confirm`：带文字条件（或名称条件判不出）、程序没法自动判断的数值要求，只给人看，不报警、不计数。

只折**无条件**（无 `conditions`、无 `condition_text`）、数值与方向相符、语气是必须 / 建议 / 偏好的事实（字体名单的偏好档除外，见 `FONT_FAMILY_FOLD_STRENGTHS`）；
**唯一的有条件例外**（ADR 0227 §五）：分辨率下限事实带单值 `conditions.image_kind`（只许再带 `V2_KIND_FOLD_RAW_KEYS` 里的原文写法键，没有 `condition_text`），
比较是 `gte`，或 `interval` 且下界是数、含下界（维护者 2026-12-01「窄规矩」：只在这三条路径上，含下界的区间下界算下限；无条件的区间照旧不折）→ 折成标量路径 `min_raster_dpi_<图类>`；
`image_origin` 等别的条件键一律不折；`eq` 不折；同一图类两个不同的下限不猜，全进 `confirm`。
期刊另写了**更希望**的分辨率（`_preferred_dpi`）→ 展示项 `info.preferred_raster_dpi`：导出初值取它，**不进判据**，最低值照旧判。
其余不折叠（示例、允许、通常不是约束，见 FACTS-V2.md）；语气没说清（`unspecified`）的数值要求只进 `confirm`。同一路径有两条不同的无条件值时不猜，全部进 `confirm`。
看护：`tests/test_journalfacts_fold.py` + `tests/golden/journal_v2_fold_vectors.json`；常量的出处与生成物守卫见 `tests/test_check_catalog.py`。
"""

from __future__ import annotations

from typing import Any

from .check_catalog import (
    V2_COLUMN_FOLD_CONDITION_KEY,
    V2_COLUMN_FOLD_PATHS,
    V2_COLUMN_FOLD_QUALIFIER,
    V2_COLUMN_FOLD_RELATION,
    V2_COLUMN_FOLD_SUBJECT,
    V2_COLUMN_FOLD_UNITS,
    V2_CONFIRM_LISTS,
    V2_CONFIRM_RELATIONS,
    V2_CONFIRM_UNITS,
    V2_EXTRA_LISTABLE,
    V2_FOLDABLE,
    V2_FONT_FAMILY_FOLD_STRENGTHS,
    V2_FONT_INTERVAL_FOLD,
    V2_FONT_INTERVAL_TARGET,
    V2_KIND_FOLD_CONDITION_KEY,
    V2_KIND_FOLD_PATHS,
    V2_KIND_FOLD_QUALIFIER,
    V2_KIND_FOLD_RAW_KEYS,
    V2_KIND_FOLD_RELATIONS,
    V2_KIND_FOLD_SUBJECT,
    V2_KIND_FOLD_UNIT,
    V2_LISTABLE,
    V2_PRESCRIPTIVE,
    V2_STAGE,
)

#: v2 来源 id 在叠加后的目录里的前缀；前端靠它认出「这条出处来自 v2」（出处卡标版本）。
V2_SOURCE_PREFIX = "v2:"

# 下面这些常量的唯一出处是 `profiles/check_catalog.yaml`（ADR 0218 第 1 期：取值与之前手写的逐字相同，
# 每条的来由写在 yaml 的 annotations.engine_v2_binding 里）。这里只留原名，别处 import 不用改。
#: 只有这几种语气是「对作者的要求」，才可能折叠；示例 / 允许 / 通常既不折叠也不进确认。
PRESCRIPTIVE = V2_PRESCRIPTIVE
#: 「需要你确认」另收原文没说清语气的（`unspecified`）。
LISTABLE = V2_LISTABLE
#: 字体 / 字号的「举例」「约」也列出来（用户 2026-11-17 裁决）。
EXTRA_LISTABLE = V2_EXTRA_LISTABLE
#: 字体名单只折必须 / 建议，偏好档只进「需要你确认」（维护者 2026-11-28 当面同意，#2357）。
FONT_FAMILY_FOLD_STRENGTHS = V2_FONT_FAMILY_FOLD_STRENGTHS
#: (subject, relation, unit) → (v1 规则路径, v1 qualifier)。方向相符才折叠（同 `QUALIFIER_DIRECTION`）。
FOLDABLE = V2_FOLDABLE
#: 进「需要你确认」的数值要求的（主语 × 单位）闭集（界面词表 `journal.field.v2_<主语>_<单位>`）。
CONFIRM_UNITS = V2_CONFIRM_UNITS
CONFIRM_RELATIONS = V2_CONFIRM_RELATIONS
#: 名单型要求（色彩模式、文件格式、字体）：预检没有对应判据，只列出来给人看。
CONFIRM_LISTS = V2_CONFIRM_LISTS
#: v1 只有三档阶段：v2 的 unknown 等同 any，revision / accepted 并入 production（ADR 0218 §三）。
_STAGE = V2_STAGE


#: 期刊更希望的分辨率：展示项，不折进 override（`journals.INFO_IDS`），导出初值读它（`journalExport.ts`）
PREFERRED_DPI_PATH = "info.preferred_raster_dpi"


def _unconditional(fact: dict) -> bool:
    return not fact.get("conditions") and not fact.get("condition_text")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _kind_floor(fact: dict) -> tuple[str, float | int] | None:
    """带图类条件的分辨率下限事实 → (标量规则路径, 下限数)；不符合这条窄规矩就是 None。

    只认：主语 / 单位对、没有 `condition_text`、`conditions` 里 `image_kind` 是值集内的**单个字符串**、
    其余条件键都在原文写法白名单里；比较 `gte`（值是数），或 `interval` 且 `lower` 是数、`lower_inclusive` 为 true
    （不含下界的开区间、`lower` 缺席都不折）。条件值本身不看（原文写法如何不影响）。"""
    if fact.get("subject") != V2_KIND_FOLD_SUBJECT or fact.get("unit") != V2_KIND_FOLD_UNIT:
        return None
    if fact.get("condition_text") or fact.get("relation") not in V2_KIND_FOLD_RELATIONS:
        return None
    conditions = fact.get("conditions")
    if not isinstance(conditions, dict):
        return None
    kind = conditions.get(V2_KIND_FOLD_CONDITION_KEY)
    if not isinstance(kind, str) or kind not in V2_KIND_FOLD_PATHS:
        return None
    if any(k != V2_KIND_FOLD_CONDITION_KEY and k not in V2_KIND_FOLD_RAW_KEYS for k in conditions):
        return None
    value = fact["value"]
    if fact["relation"] == "interval":
        if not (isinstance(value, dict) and value.get("lower_inclusive") is True):
            return None
        value = value.get("lower")
    if not _number(value):
        return None
    return V2_KIND_FOLD_PATHS[kind], value


def _column_width(fact: dict) -> tuple[str, float] | None:
    """按栏的成图宽度（维护者 2026-12-16）→ (widths_mm.single / .double, 毫米数)；不符合就是 None。

    只认：主语 / 比较对（width eq）、单位在换算表里（mm / cm / in，cm × 10、in × 25.4、保留 1 位）、没有 `condition_text`、
    `conditions` **只有**一个键 column 且值是 single / double（1.5 栏、带文章类型等别的条件一律不折）。"""
    if (
        fact.get("subject") != V2_COLUMN_FOLD_SUBJECT
        or fact.get("relation") != V2_COLUMN_FOLD_RELATION
    ):
        return None
    factor = V2_COLUMN_FOLD_UNITS.get(fact.get("unit"))
    if factor is None or fact.get("condition_text") or not _number(fact["value"]):
        return None
    conditions = fact.get("conditions")
    if not isinstance(conditions, dict) or set(conditions) != {V2_COLUMN_FOLD_CONDITION_KEY}:
        return None
    column = conditions[V2_COLUMN_FOLD_CONDITION_KEY]
    if not isinstance(
        column, str
    ):  # 结构化条件（{relation, value} / 列表）不折，也不能拿去查表（不可哈希）
        return None
    path = V2_COLUMN_FOLD_PATHS.get(column)
    if path is None:
        return None
    # 统一保留 1 位、整数写成 int：182 mm 与 7.165 in（= 182.0 mm）是同一个值，不能因 repr 不同判成冲突
    mm = round(fact["value"] * factor, 1)
    return path, (int(mm) if mm == int(mm) else mm)


def _font_interval_floor(fact: dict) -> float | int | None:
    """字号区间的下界（维护者 2026-12-16「约 9–10 pt」按「建议 9 pt」）：font_size interval、pt、无条件、含下界。"""
    if (fact.get("subject"), fact.get("relation"), fact.get("unit")) != V2_FONT_INTERVAL_FOLD:
        return None
    if not _unconditional(fact):
        return None
    value = fact["value"]
    if not (
        isinstance(value, dict)
        and value.get("lower_inclusive") is True
        and _number(value.get("lower"))
    ):
        return None
    return value["lower"]


def _outside_bounds(fact: dict, dpi: float | int) -> bool:
    """这条无条件要求是否不容许 `dpi`：上下限（`lte` / `lt` / `gt`）与区间两端，开的端点连本身也不容许。

    `gte` 下限不在这里：它和「更希望」值相等时还要看语气与比较方式，见 `_preferred_dpi`。"""
    relation, value = fact["relation"], fact["value"]
    if relation == "interval":
        lower, upper = value["lower"], value["upper"]
        return (
            dpi < lower
            or dpi > upper
            or (dpi == lower and not value["lower_inclusive"])
            or (dpi == upper and not value["upper_inclusive"])
        )
    if relation == "lte":
        return dpi > value
    if relation == "lt":
        return dpi >= value
    return relation == "gt" and dpi <= value


def _preferred_dpi(facts: list[dict]) -> dict | None:
    """期刊更希望的位图分辨率（「最低 300，更希望 600」的 600）→ 那条事实；没有就是 None。只作导出建议，不是判据。

    只认：raster_dpi、dpi、无条件、`eq` / `gte`、语气 preferred / recommended、值是数；取最高的一条。
    只有一条 `gte` 时它自己就折成 `min_raster_dpi`，这里不重复；别的无条件下限不低于它（600 必须、300 更希望）、
    或它超出任一上限 / 区间（含开端点）时，都不建议。"""
    mine = [
        f
        for f in facts
        if f.get("subject") == "raster_dpi"
        and f.get("unit") == "dpi"
        and _unconditional(f)
        and f["stage"] in _STAGE
    ]
    wanted = [
        f
        for f in mine
        if f["strength"] in ("preferred", "recommended")
        and f["relation"] in ("eq", "gte")
        and _number(f["value"])
    ]
    if not wanted:
        return None
    # 同值时取 `eq`：`gte` 那条可能已经折成最低值，别让一条事实出现两次
    best = max(wanted, key=lambda f: (f["value"], f["relation"] == "eq"))
    top = best["value"]
    floors = {f["value"] for f in mine if f["relation"] == "gte"}
    if best["relation"] == "gte" and floors == {top}:
        return None
    if any(v > top or (v == top and best["relation"] == "eq") for v in floors):
        return None
    if any(_outside_bounds(f, top) for f in mine):
        return None
    return best


def _listable(fact: dict) -> bool:
    value = fact["value"]
    return (
        fact["subject"] in CONFIRM_LISTS
        and fact["relation"] == "in"
        and isinstance(value, list)
        and bool(value)
        and all(isinstance(x, str) and x.strip() for x in value)
    )


def _confirmable(fact: dict) -> bool:
    """能进「需要你确认」清单的事实：单位在表里的数值要求，或名单型（色彩模式 / 文件格式 / 字体）。"""
    return (
        fact.get("unit") in CONFIRM_UNITS.get(fact["subject"], ())
        and fact["relation"] in CONFIRM_RELATIONS
        and _number(fact["value"])
    ) or _listable(fact)


def _source_id(fact: dict) -> str:
    return f"{V2_SOURCE_PREFIX}{fact['source']}:{fact['origin']}"


def _rule(fact: dict, qualifier: str, value: Any) -> dict:
    """`value` 由调用方给：通常是事实原值，按窄规矩折的区间给下界（引文照旧逐字）。"""
    rule: dict[str, Any] = {
        "value": value,
        "src": _source_id(fact),
        "quote": fact["quote"],
        "qualifier": qualifier,
        "strength": fact["strength"],
        "stage": _STAGE[fact["stage"]],
    }
    for key in ("anchor", "mark", "derivation", "snapshot"):
        if key in fact:
            rule[key] = fact[key]
    return rule


def _source(bundle: dict, fact: dict) -> dict:
    src = bundle["sources"][fact["source"]]
    out: dict[str, Any] = {
        "url": src["url"],
        "kind": src.get("kind", "html"),
        "retrieved": src["retrieved"],
        "coverage": "journal_specific" if fact["origin"] == "journal" else "publisher_general",
    }
    page = src.get("page")
    if type(page) is int and page >= 1:
        out["page"] = page
    return out


def _condition_text(fact: dict) -> str:
    """原文条件**逐字**；只有名称条件（没有 `condition_text`）时没有原文可引，留空——不拼技术键名给人看。"""
    text = fact.get("condition_text")
    return text if isinstance(text, str) and text.strip() else ""


def _confirm_item(bundle: dict, fact: dict, *, lower_bound: Any = None) -> dict:
    """`lower_bound` 只给按窄规矩算下限的区间：确认行露下界、比较写成 gte，引文照旧逐字。"""
    as_floor = lower_bound is not None
    return {
        "id": fact["id"],
        "subject": fact["subject"],
        "relation": "gte" if as_floor else fact["relation"],
        "value": lower_bound if as_floor else fact["value"],
        "unit": fact.get("unit"),
        "condition": _condition_text(fact),
        "quote": fact["quote"],
        "strength": fact["strength"],
        "stage": _STAGE.get(fact["stage"], "any"),
        **{key: fact[key] for key in ("anchor", "mark", "derivation", "snapshot") if key in fact},
        "source": _source(bundle, fact),
    }


def fold(bundle: dict) -> dict:
    """把一份已校验的 v2 刊包折成 `{rules, sources, confirm}`（见模块说明）。"""
    facts = [
        f
        for f in bundle.get("facts", [])
        if f.get("origin") in ("journal", "publisher")
        and (
            f.get("strength") in LISTABLE
            or f.get("strength") in EXTRA_LISTABLE.get(f.get("subject"), ())
        )
    ]
    candidates: dict[str, list[tuple[dict, str, Any]]] = {}
    confirm: list[dict] = []
    for fact in facts:
        floor = _kind_floor(fact)
        if floor is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            candidates.setdefault(floor[0], []).append((fact, V2_KIND_FOLD_QUALIFIER, floor[1]))
            continue
        column = _column_width(fact)
        if column is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            candidates.setdefault(column[0], []).append((fact, V2_COLUMN_FOLD_QUALIFIER, column[1]))
            continue
        font_floor = _font_interval_floor(fact)
        if font_floor is not None and fact["strength"] in PRESCRIPTIVE and fact["stage"] in _STAGE:
            # 只作建议（qualifier recommended → advisories body_min），不是判据
            candidates.setdefault(V2_FONT_INTERVAL_TARGET[0], []).append(
                (fact, V2_FONT_INTERVAL_TARGET[1], font_floor)
            )
            continue
        key = (fact["subject"], fact["relation"], fact.get("unit"))
        target = FOLDABLE.get(key)
        foldable = (
            target is not None
            and fact["strength"] in PRESCRIPTIVE
            and (fact["subject"] != "font_family" or fact["strength"] in FONT_FAMILY_FOLD_STRENGTHS)
            and _unconditional(fact)
            and fact["stage"] in _STAGE
            and (
                (fact["subject"] == "font_family")
                and isinstance(fact["value"], list)
                and bool(fact["value"])
                and all(isinstance(x, str) and x.strip() for x in fact["value"])
                or (fact["subject"] != "font_family" and _number(fact["value"]))
            )
        )
        if foldable and target is not None:
            candidates.setdefault(target[0], []).append((fact, target[1], fact["value"]))
            continue
        if _confirmable(fact):
            confirm.append(_confirm_item(bundle, fact))
    rules: dict[str, dict] = {}
    sources: dict[str, dict] = {}
    for path in sorted(candidates):
        items = candidates[path]
        values = {repr(value) for _, _, value in items}
        if len(values) > 1:
            # 同一项两个不同的无条件值：不猜，全交给人确认（数值型与名单型——字体——都进；形状进不了清单的才丢）
            for fact, _, value in items:
                if fact["relation"] == "interval":
                    # 区间的下界按窄规矩算下限：确认行也只露这个数（比较写成 gte），引文照旧逐字
                    confirm.append(_confirm_item(bundle, fact, lower_bound=value))
                elif _listable(fact) or _number(fact["value"]):
                    confirm.append(_confirm_item(bundle, fact))
            continue
        fact, qualifier, value = items[0]
        # `fact_id` 挂在**规则**上：同一来源 + origin 下的多条事实（如分辨率与线宽）共用一个来源条目，
        # 挂在来源上会被后一条覆盖（Codex #2331）。期刊线索（ADR 0213）用 `v2:<fact id>` 指认是哪条事实
        rules[path] = {**_rule(fact, qualifier, value), "fact_id": fact["id"]}
        sources[_source_id(fact)] = _source(bundle, fact)
    best = _preferred_dpi(facts)
    if best is not None:
        rules[PREFERRED_DPI_PATH] = {
            **_rule(best, "recommended", best["value"]),
            "fact_id": best["id"],
        }
        sources[_source_id(best)] = _source(bundle, best)
        # 已经作为建议列出来了，「需要你确认」里不再重复同一条
        confirm = [row for row in confirm if row["id"] != best["id"]]
    return {"rules": rules, "sources": sources, "confirm": confirm}
