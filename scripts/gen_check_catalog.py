#!/usr/bin/env python3
"""生成 / 校对期刊规范检查项清单的两份生成物（ADR 0218 §四）。

    python scripts/gen_check_catalog.py                  # 校对（生成物或锁文件对不上就非零退出）
    python scripts/gen_check_catalog.py --write          # 按 yaml 重写两份生成物
    python scripts/gen_check_catalog.py --write --accept-breaking   # 破坏性改动：同时更新锁文件

源：`src/tavotto/profiles/check_catalog.yaml`（LinkML schema，唯一出处）。生成物：
`src/tavotto/engine/check_catalog.py` 与 `web/src/lib/checkCatalog.ts`，都是纯字面量，运行时不读 yaml、
不 import linkml。锁文件 `src/tavotto/profiles/check_catalog.lock.json` 记上一次接受的清单形状；
删检查项、改单位、收窄值集（删值、required 改 extensible 以外的绑定变化）而 `adr_revision` 没变时判红
（思路借 Buf breaking）。

只依赖 PyYAML（开发依赖）。LinkML 本身只用来人工校验 schema 合法：
`uvx --from linkml linkml-lint src/tavotto/profiles/check_catalog.yaml`。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "tavotto" / "profiles" / "check_catalog.yaml"
LOCK = ROOT / "src" / "tavotto" / "profiles" / "check_catalog.lock.json"
PY_OUT = ROOT / "src" / "tavotto" / "engine" / "check_catalog.py"
TS_OUT = ROOT / "web" / "src" / "lib" / "checkCatalog.ts"

#: 值集枚举名 → 生成物里的键（对象维度用的名字）。
VALUE_SET_ENUMS = {
    "column": "Column",
    "text_role": "TextRole",
    "image_kind": "ImageKind",
    "image_origin": "ImageOrigin",
    "image_representation": "ImageRepresentation",
    "stage": "Stage",
    "article_type": "ArticleType",
}
TIERS = ("A", "B", "C")
BINDINGS = ("required", "extensible")
HEADER = "生成物，勿手改。源 = src/tavotto/profiles/check_catalog.yaml；生成器 = scripts/gen_check_catalog.py（ADR 0218）。"


class CatalogError(ValueError):
    pass


def load(path: Path = SRC) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _strs(value: Any, where: str) -> list[str]:
    """「一串取值」在 yaml 里写成空格分隔的字符串（LinkML 的注解值只收标量或对象）。"""
    if not isinstance(value, str) or not value.split():
        raise CatalogError(f"{where}: 要一串空格分隔的非空取值")
    value = value.split()
    if len(set(value)) != len(value):
        raise CatalogError(f"{where}: 有重复")
    return list(value)


def model(schema: dict) -> dict:
    """yaml → 与语言无关的清单模型（同时做结构校验）。"""
    enums = schema.get("enums") or {}
    value_sets: dict[str, dict] = {}
    for key, enum_name in VALUE_SET_ENUMS.items():
        enum = enums.get(enum_name)
        if not isinstance(enum, dict):
            raise CatalogError(f"缺值集 {enum_name}")
        binding = (enum.get("annotations") or {}).get("binding")
        if binding not in BINDINGS:
            raise CatalogError(f"{enum_name}.binding 只能是 {BINDINGS}")
        values = list((enum.get("permissible_values") or {}).keys())
        if not values:
            raise CatalogError(f"{enum_name} 没有取值")
        value_sets[key] = {"binding": binding, "values": values}

    items: dict[str, dict] = {}
    for item_id, spec in ((enums.get("CheckItem") or {}).get("permissible_values") or {}).items():
        ann = (spec or {}).get("annotations") or {}
        where = f"CheckItem.{item_id}"
        if ann.get("tier") not in TIERS:
            raise CatalogError(f"{where}.tier 只能是 {TIERS}")
        if not isinstance(ann.get("unit"), str) or not ann["unit"]:
            raise CatalogError(f"{where}.unit 要写（无单位写 none）")
        dims = _strs(ann["dimensions"], f"{where}.dimensions") if ann.get("dimensions") else []
        unknown = [d for d in dims if d not in VALUE_SETS_KEYS]
        if unknown:
            raise CatalogError(f"{where}.dimensions 不在值集里：{unknown}")
        items[item_id] = {
            "tier": ann["tier"],
            "unit": ann["unit"],
            "input_units": _strs(ann["input_units"], f"{where}.input_units")
            if ann.get("input_units")
            else [],
            "relations": _strs(ann.get("relations"), f"{where}.relations"),
            "dimensions": dims,
        }
    if not items:
        raise CatalogError("CheckItem 没有检查项")

    ann = schema.get("annotations") or {}
    b = ann.get("engine_v2_binding")
    if not isinstance(b, dict):
        raise CatalogError("缺 annotations.engine_v2_binding")
    prescriptive = _strs(b["prescriptive"], "prescriptive")
    foldable = []
    for v1_path, row in b["foldable"].items():
        if row.get("check_item") not in items:
            raise CatalogError(f"foldable {v1_path}: check_item 不在清单里")
        foldable.append(
            {
                "v1_path": v1_path,
                **{k: row[k] for k in ("subject", "relation", "unit", "qualifier", "check_item")},
            }
        )
    by_kind = b["foldable_by_kind"]
    if by_kind["check_item"] not in items:
        raise CatalogError("foldable_by_kind: check_item 不在清单里")
    kinds = {str(k): str(v) for k, v in by_kind["paths"].items()}
    bad_kinds = sorted(set(kinds) - set(value_sets[by_kind["condition_key"]]["values"]))
    if bad_kinds:
        raise CatalogError(f"foldable_by_kind.paths 的图类不在值集里：{bad_kinds}")
    by_col = b["foldable_by_column"]
    if by_col["check_item"] not in items:
        raise CatalogError("foldable_by_column: check_item 不在清单里")
    cols = {str(k): str(v) for k, v in by_col["paths"].items()}
    bad_cols = sorted(set(cols) - set(value_sets[by_col["condition_key"]]["values"]))
    if bad_cols:
        raise CatalogError(f"foldable_by_column.paths 的栏不在值集里：{bad_cols}")
    font_iv = b["foldable_font_interval"]
    if font_iv["check_item"] not in items:
        raise CatalogError("foldable_font_interval: check_item 不在清单里")
    height = b["foldable_height"]
    if height["check_item"] not in items:
        raise CatalogError("foldable_height: check_item 不在清单里")
    advised = _strs(height["advised"], "foldable_height.advised")
    if not set(advised) <= set(prescriptive):
        raise CatalogError("foldable_height.advised 里有不折叠的语气")
    floor = b["foldable_width_min"]
    if floor["check_item"] not in items:
        raise CatalogError("foldable_width_min: check_item 不在清单里")
    labels = b["foldable_panel_label"]
    if labels["check_item"] not in items:
        raise CatalogError("foldable_panel_label: check_item 不在清单里")
    stage = b["stage"]
    bad_stage = sorted(set(stage.values()) - set(value_sets["stage"]["values"]))
    if bad_stage:
        raise CatalogError(f"engine_v2_binding.stage 指向值集外的档：{bad_stage}")
    return {
        "version": str(schema["version"]),
        "adr_revision": str(ann["adr_revision"]),
        "items": items,
        "value_sets": value_sets,
        "v2": {
            "prescriptive": prescriptive,
            # 去重保序：unspecified 2026-12-16 起也在 prescriptive 里
            "listable": list(
                dict.fromkeys([*prescriptive, *_strs(b["listable_extra"], "listable_extra")])
            ),
            "extra_listable": {
                k: _strs(v, f"extra_listable.{k}") for k, v in b["extra_listable"].items()
            },
            "font_family_fold_strengths": _strs(
                b["font_family_fold_strengths"], "font_family_fold_strengths"
            ),
            "foldable": foldable,
            "foldable_by_kind": {
                **{k: by_kind[k] for k in ("subject", "unit", "qualifier", "check_item")},
                "condition_key": by_kind["condition_key"],
                "raw_condition_keys": _strs(by_kind["raw_condition_keys"], "raw_condition_keys"),
                "relations": _strs(by_kind["relations"], "foldable_by_kind.relations"),
                "paths": kinds,
            },
            "foldable_by_column": {
                **{
                    k: by_col[k]
                    for k in ("subject", "relation", "condition_key", "qualifier", "check_item")
                },
                "units": {str(k): float(v) for k, v in by_col["units"].items()},
                "paths": cols,
            },
            "foldable_font_interval": {
                k: font_iv[k]
                for k in ("subject", "relation", "unit", "path", "qualifier", "check_item")
            },
            "foldable_height": {
                **{k: height[k] for k in ("condition_key", "qualifier", "check_item", "path")},
                "subjects": _strs(height["subjects"], "foldable_height.subjects"),
                "relations": _strs(height["relations"], "foldable_height.relations"),
                "units": {str(k): float(v) for k, v in height["units"].items()},
                "paths": {str(k): str(v) for k, v in height["paths"].items()},
                "small_width_mm": float(height["small_width_mm"]),
                "advised": advised,
            },
            "foldable_width_min": {
                **{k: floor[k] for k in ("condition_key", "qualifier", "check_item", "path")},
                "subjects": _strs(floor["subjects"], "foldable_width_min.subjects"),
                "relations": _strs(floor["relations"], "foldable_width_min.relations"),
                "condition_values": _strs(floor["condition_values"], "condition_values"),
                "units": {str(k): float(v) for k, v in floor["units"].items()},
                "max_mm": float(floor["max_mm"]),
            },
            "foldable_panel_label": {
                **{k: labels[k] for k in ("qualifier", "check_item")},
                "subjects": _strs(labels["subjects"], "foldable_panel_label.subjects"),
                "paths": {str(k): dict(v) for k, v in labels["paths"].items()},
            },
            "confirm_units": [
                {"subject": k, "units": _strs(v, f"confirm_units.{k}")}
                for k, v in b["confirm_units"].items()
            ],
            "confirm_relations": _strs(b["confirm_relations"], "confirm_relations"),
            "confirm_lists": _strs(b["confirm_lists"], "confirm_lists"),
            "stage": {str(k): str(v) for k, v in stage.items()},
        },
    }


VALUE_SETS_KEYS = tuple(VALUE_SET_ENUMS)


# ---------- 锁文件与破坏性改动 ----------


def lock_of(m: dict) -> dict:
    return {
        "_doc": "上一次接受的检查项清单形状（scripts/gen_check_catalog.py --write --accept-breaking 写）。勿手改。",
        "adr_revision": m["adr_revision"],
        "items": {
            k: {"unit": v["unit"], "input_units": v["input_units"]} for k, v in m["items"].items()
        },
        "value_sets": {k: v for k, v in m["value_sets"].items()},
    }


def breaking_changes(old: dict, new: dict) -> list[str]:
    out = []
    for item, spec in old["items"].items():
        now = new["items"].get(item)
        if now is None:
            out.append(f"删了检查项 {item}")
            continue
        if now["unit"] != spec["unit"]:
            out.append(f"{item} 改了单位 {spec['unit']} → {now['unit']}")
        gone = sorted(set(spec["input_units"]) - set(now["input_units"]))
        if gone:
            out.append(f"{item} 不再收单位 {gone}")
    for key, vs in old["value_sets"].items():
        now = new["value_sets"].get(key)
        if now is None:
            out.append(f"删了值集 {key}")
            continue
        gone = sorted(set(vs["values"]) - set(now["values"]))
        if gone:
            out.append(f"值集 {key} 删了取值 {gone}")
        if vs["binding"] == "extensible" and now["binding"] == "required":
            out.append(f"值集 {key} 从 extensible 收紧成 required")
    return out


# ---------- 生成 ----------


def _py(value: Any, indent: int = 0) -> str:
    """输出与 `ruff format` 一致的字面量：容器一律展开、逐项尾逗号；只含标量的短元组 / 列表留在一行。"""
    pad = " " * (indent + 4)
    if isinstance(value, dict):
        if not value:
            return "{}"
        rows = [f"{pad}{_py(k)}: {_py(v, indent + 4)}," for k, v in value.items()]
        return "{\n" + "\n".join(rows) + "\n" + " " * indent + "}"
    if isinstance(value, tuple):
        if all(not isinstance(x, (dict, tuple, list)) for x in value):
            if len(value) == 1:
                return f"({_py(value[0])},)"
            inline = "(" + ", ".join(_py(x) for x in value) + ")"
            if indent + len(inline) <= 80:
                return inline
        rows = [f"{pad}{_py(x, indent + 4)}," for x in value]
        return "(\n" + "\n".join(rows) + "\n" + " " * indent + ")"
    if value is None:
        return "None"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _t(values: list) -> tuple:
    return tuple(values)


def render_py(m: dict) -> str:
    v2 = m["v2"]
    items = {
        k: {
            "tier": s["tier"],
            "unit": s["unit"],
            "input_units": _t(s["input_units"]),
            "relations": _t(s["relations"]),
            "dimensions": _t(s["dimensions"]),
        }
        for k, s in m["items"].items()
    }
    blocks = [
        f'"""{HEADER}\n\n期刊规范检查项清单与 v2 事实折叠的现行常量；说明与出处都在 yaml 里。\n"""',
        "from __future__ import annotations",
        f"CATALOG_VERSION = {_py(m['version'])}\nADR_REVISION = {_py(m['adr_revision'])}",
        "#: 检查项（ADR 0218 §一）：tier / 规范单位 / 可用单位 / 允许的比较 / 对象维度。\n"
        f"CHECK_ITEMS: dict[str, dict] = {_py(items)}",
        "#: 条件值集（ADR 0218 §二）。\n"
        f"VALUE_SETS: dict[str, tuple[str, ...]] = {_py({k: _t(v['values']) for k, v in m['value_sets'].items()})}\n"
        f"VALUE_SET_BINDING: dict[str, str] = {_py({k: v['binding'] for k, v in m['value_sets'].items()})}",
        "# ---- 引擎现在怎样用 v2 事实（yaml 的 annotations.engine_v2_binding）----",
        f"V2_PRESCRIPTIVE = {_py(_t(v2['prescriptive']))}\nV2_LISTABLE = {_py(_t(v2['listable']))}",
        "V2_EXTRA_LISTABLE: dict[str, tuple[str, ...]] = "
        + _py({k: _t(x) for k, x in v2["extra_listable"].items()}),
        f"V2_FONT_FAMILY_FOLD_STRENGTHS = {_py(_t(v2['font_family_fold_strengths']))}",
        "#: (v2 主语, 比较, 单位) → (v1 规则路径, v1 qualifier)。\n"
        "V2_FOLDABLE: dict[tuple[str, str, str | None], tuple[str, str]] = "
        + _py(
            {
                (r["subject"], r["relation"], r["unit"]): (r["v1_path"], r["qualifier"])
                for r in v2["foldable"]
            }
        ),
        "#: 折叠路径属于哪个检查项。\n"
        "V2_FOLDABLE_CHECK_ITEM: dict[str, str] = "
        + _py(
            {
                **{r["v1_path"]: r["check_item"] for r in v2["foldable"]},
                **{
                    p: v2["foldable_by_kind"]["check_item"]
                    for p in v2["foldable_by_kind"]["paths"].values()
                },
                **{
                    p: v2["foldable_by_column"]["check_item"]
                    for p in v2["foldable_by_column"]["paths"].values()
                },
                v2["foldable_font_interval"]["path"]: v2["foldable_font_interval"]["check_item"],
                **{
                    p: v2["foldable_height"]["check_item"]
                    for p in (
                        v2["foldable_height"]["path"],
                        *v2["foldable_height"]["paths"].values(),
                    )
                },
                v2["foldable_width_min"]["path"]: v2["foldable_width_min"]["check_item"],
                **{
                    path: v2["foldable_panel_label"]["check_item"]
                    for paths in v2["foldable_panel_label"]["paths"].values()
                    for path in paths.values()
                },
            }
        ),
        "#: 带图类条件的分辨率下限（ADR 0227 §五）：事实的（主语, 单位, 条件键, 比较）与折成的标量路径。\n"
        f"V2_KIND_FOLD_SUBJECT = {_py(v2['foldable_by_kind']['subject'])}\n"
        f"V2_KIND_FOLD_UNIT = {_py(v2['foldable_by_kind']['unit'])}\n"
        f"V2_KIND_FOLD_QUALIFIER = {_py(v2['foldable_by_kind']['qualifier'])}\n"
        f"V2_KIND_FOLD_CONDITION_KEY = {_py(v2['foldable_by_kind']['condition_key'])}\n"
        f"V2_KIND_FOLD_RAW_KEYS = {_py(_t(v2['foldable_by_kind']['raw_condition_keys']))}\n"
        f"V2_KIND_FOLD_RELATIONS = {_py(_t(v2['foldable_by_kind']['relations']))}\n"
        f"V2_KIND_FOLD_PATHS: dict[str, str] = {_py(v2['foldable_by_kind']['paths'])}",
        "#: 按栏的成图宽度（维护者 2026-12-16）：事实的（主语, 比较, 条件键）、单位换算到 mm 的倍数、栏 → 规则路径。\n"
        f"V2_COLUMN_FOLD_SUBJECT = {_py(v2['foldable_by_column']['subject'])}\n"
        f"V2_COLUMN_FOLD_RELATION = {_py(v2['foldable_by_column']['relation'])}\n"
        f"V2_COLUMN_FOLD_CONDITION_KEY = {_py(v2['foldable_by_column']['condition_key'])}\n"
        f"V2_COLUMN_FOLD_QUALIFIER = {_py(v2['foldable_by_column']['qualifier'])}\n"
        f"V2_COLUMN_FOLD_UNITS: dict[str, float] = {_py(v2['foldable_by_column']['units'])}\n"
        f"V2_COLUMN_FOLD_PATHS: dict[str, str] = {_py(v2['foldable_by_column']['paths'])}",
        "#: 字号区间的下界作建议（维护者 2026-12-16）：事实的（主语, 比较, 单位）→（规则路径, qualifier）。\n"
        f"V2_FONT_INTERVAL_FOLD = {_py((v2['foldable_font_interval']['subject'], v2['foldable_font_interval']['relation'], v2['foldable_font_interval']['unit']))}\n"
        f"V2_FONT_INTERVAL_TARGET = {_py((v2['foldable_font_interval']['path'], v2['foldable_font_interval']['qualifier']))}",
        "#: 成图最大高度（ADR 0218 第 4 期）：认哪些事实、换算到 mm 的倍数、开本 → 规则路径；小开本栏宽；只给建议的语气。\n"
        f"V2_HEIGHT_FOLD_SUBJECTS = {_py(_t(v2['foldable_height']['subjects']))}\n"
        f"V2_HEIGHT_FOLD_RELATIONS = {_py(_t(v2['foldable_height']['relations']))}\n"
        f"V2_HEIGHT_FOLD_UNITS: dict[str, float] = {_py(v2['foldable_height']['units'])}\n"
        f"V2_HEIGHT_FOLD_CONDITION_KEY = {_py(v2['foldable_height']['condition_key'])}\n"
        f"V2_HEIGHT_FOLD_QUALIFIER = {_py(v2['foldable_height']['qualifier'])}\n"
        f"V2_HEIGHT_FOLD_PATH = {_py(v2['foldable_height']['path'])}\n"
        f"V2_HEIGHT_FOLD_PATHS: dict[str, str] = {_py(v2['foldable_height']['paths'])}\n"
        f"SMALL_FORMAT_WIDTH_MM = {_py(v2['foldable_height']['small_width_mm'])}\n"
        f"HEIGHT_ADVISED_STRENGTHS = {_py(_t(v2['foldable_height']['advised']))}",
        "#: 图文件最小宽度（ADR 0218 第 4 期）：认哪些事实、换算到 mm 的倍数、许带的条件、下限的合理上限。\n"
        f"V2_WIDTH_MIN_FOLD_SUBJECTS = {_py(_t(v2['foldable_width_min']['subjects']))}\n"
        f"V2_WIDTH_MIN_FOLD_RELATIONS = {_py(_t(v2['foldable_width_min']['relations']))}\n"
        f"V2_WIDTH_MIN_FOLD_UNITS: dict[str, float] = {_py(v2['foldable_width_min']['units'])}\n"
        f"V2_WIDTH_MIN_FOLD_CONDITION_KEY = {_py(v2['foldable_width_min']['condition_key'])}\n"
        f"V2_WIDTH_MIN_FOLD_CONDITION_VALUES = {_py(_t(v2['foldable_width_min']['condition_values']))}\n"
        f"V2_WIDTH_MIN_FOLD_QUALIFIER = {_py(v2['foldable_width_min']['qualifier'])}\n"
        f"V2_WIDTH_MIN_FOLD_PATH = {_py(v2['foldable_width_min']['path'])}\n"
        f"V2_WIDTH_MIN_FOLD_MAX_MM = {_py(v2['foldable_width_min']['max_mm'])}",
        "#: 子图编号写法（ADR 0218 第 4 期）：看哪些主语、大小写与粗体各按语气折到哪条规则路径。\n"
        f"V2_PANEL_LABEL_SUBJECTS = {_py(_t(v2['foldable_panel_label']['subjects']))}\n"
        f"V2_PANEL_LABEL_QUALIFIER = {_py(v2['foldable_panel_label']['qualifier'])}\n"
        f"V2_PANEL_LABEL_PATHS: dict[str, dict[str, str]] = {_py(v2['foldable_panel_label']['paths'])}",
        "V2_CONFIRM_UNITS: dict[str, tuple[str, ...]] = "
        + _py({r["subject"]: _t(r["units"]) for r in v2["confirm_units"]}),
        f"V2_CONFIRM_RELATIONS = {_py(_t(v2['confirm_relations']))}\n"
        f"V2_CONFIRM_LISTS = {_py(_t(v2['confirm_lists']))}",
        f"V2_STAGE: dict[str, str] = {_py(v2['stage'])}",
    ]
    return f"# {HEADER}\n" + "\n\n".join(blocks) + "\n"


def _ts(value: Any, indent: int = 0) -> str:
    pad = " " * (indent + 2)
    if isinstance(value, dict):
        if not value:
            return "{}"
        rows = [f"{pad}{_ts(k)}: {_ts(v, indent + 2)}," for k, v in value.items()]
        return "{\n" + "\n".join(rows) + "\n" + " " * indent + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_ts(x, indent) for x in value) + "]"
    if value is None:
        return "null"
    return json.dumps(value, ensure_ascii=False)


def render_ts(m: dict) -> str:
    v2 = m["v2"]
    items = {k: {**s} for k, s in m["items"].items()}
    lines = [
        f"// {HEADER}",
        "// 前端只用到清单与 v2 词表那几样；折叠本身只在后端（engine/journalfacts_fold.py）。",
        "",
        f"export const CATALOG_VERSION = {_ts(m['version'])}",
        f"export const ADR_REVISION = {_ts(m['adr_revision'])}",
        "",
        "export type CheckItemTier = 'A' | 'B' | 'C'",
        "export interface CheckItemSpec {",
        "  readonly tier: CheckItemTier",
        "  readonly unit: string",
        "  readonly input_units: readonly string[]",
        "  readonly relations: readonly string[]",
        "  readonly dimensions: readonly string[]",
        "}",
        "",
        "/** 检查项（ADR 0218 §一）。 */",
        f"export const CHECK_ITEMS: Readonly<Record<string, CheckItemSpec>> = {_ts(items)}",
        "",
        "/** 条件值集（ADR 0218 §二）。 */",
        "export const VALUE_SETS = "
        + _ts({k: v["values"] for k, v in m["value_sets"].items()})
        + " as const",
        "export const VALUE_SET_BINDING = "
        + _ts({k: v["binding"] for k, v in m["value_sets"].items()})
        + " as const",
        "",
        "/** 「需要你确认」的（v2 主语 × 单位）闭集；每对在词表里有 `journal.field.v2_<主语>_<单位>`。 */",
        "export const V2_CONFIRM_UNITS: Readonly<Record<string, readonly string[]>> = "
        + _ts({r["subject"]: r["units"] for r in v2["confirm_units"]}),
        "/** 名单型「需要你确认」；词表 `journal.field.v2_<主语>`。 */",
        f"export const V2_CONFIRM_LISTS = {_ts(v2['confirm_lists'])} as const",
        "/** 小开本期刊的栏宽（mm）：画布等于它时用小开本的高度上限。 */",
        f"export const SMALL_FORMAT_WIDTH_MM = {_ts(v2['foldable_height']['small_width_mm'])}",
        "/** 高度上限只作建议的语气（检查不抬级）。 */",
        f"export const HEIGHT_ADVISED_STRENGTHS: readonly string[] = {_ts(v2['foldable_height']['advised'])}",
        "/** v1 三档阶段（确认行的 stage 只认这几档，其余按 any）。 */",
        f"export const V1_STAGES = {_ts(m['value_sets']['stage']['values'])} as const",
        "",
    ]
    return "\n".join(lines)


def outputs(m: dict) -> dict[Path, str]:
    return {PY_OUT: render_py(m), TS_OUT: render_ts(m)}


def _force_utf8() -> None:
    """报文是中文：Windows 上流被重定向时会退回系统区域编码，钉成 UTF-8（同 gen_canvas_coverage.py）。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--accept-breaking", action="store_true")
    args = ap.parse_args(argv)
    m = model(load())
    problems: list[str] = []
    old = json.loads(LOCK.read_text(encoding="utf-8")) if LOCK.exists() else None
    if old is not None:
        breaks = breaking_changes(old, m)
        if breaks and m["adr_revision"] == old["adr_revision"]:
            problems.append("破坏性改动但 adr_revision 没变：" + "；".join(breaks))
        elif (breaks or lock_of(m) != old) and not args.accept_breaking:
            problems.append("清单形状变了：用 --write --accept-breaking 更新锁文件")
    else:
        problems.append("缺锁文件：用 --write --accept-breaking 生成")
    if args.write and any(p.startswith("破坏性") for p in problems):
        pass  # 破坏性改动没带新修订号：什么都不写，先改 ADR 与 adr_revision
    elif args.write:
        for path, text in outputs(m).items():
            path.write_text(text, encoding="utf-8")
        if args.accept_breaking and not any(p.startswith("破坏性") for p in problems):
            LOCK.write_text(
                json.dumps(lock_of(m), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
            problems = [p for p in problems if not p.startswith(("清单形状", "缺锁"))]
    else:
        for path, text in outputs(m).items():
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                problems.append(f"{path.relative_to(ROOT)} 与 yaml 不一致：跑 --write")
    for p in problems:
        print(p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
