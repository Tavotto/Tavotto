"""图形配方的校验（契约：`docs/figure-recipe-contract.md`）。不 import matplotlib。"""

from __future__ import annotations

import math

SCHEMA = "tavotto.figure-recipe/1"


def _form(required, same=(), *, when=None, broadcast=()):
    """一种系列数据的写法。`when` 认出这种写法（None = 缺省写法）；`same` 逐点对应、长度必须一致；
    `broadcast` 写单个值时对每个点通用，写数组时长度要和 `same` 一致。"""
    return {"when": when, "required": required, "same": same, "broadcast": broadcast}


def _points_form(*keys):
    return _form(keys, keys)


#: **系列字段的唯一定义**：校验器按 `forms` 验，`fields` 是这种画法读的全部字段（公共字段见 `COMMON_FIELDS`）。
#: 画法读了这里没有的字段、或这里多出画法不读的字段，`tests/test_figrecipe_fields.py` 会红。
MARK_SPECS = {
    "line": {
        "forms": (_points_form("x", "y"),),
        "fields": "x y line marker step separate stack order arrow",
    },
    "points": {
        "forms": (_points_form("x", "y"),),
        "fields": "x y marker size face edge edge_width values cmap limits stack order",
    },
    "bars": {
        "forms": (_points_form("pos", "base", "top"),),
        "fields": "pos width base top orient face edge edge_width edge_dash edge_cap edge_join edge_ring values cmap limits stack order",
    },
    "errorbars": {
        "forms": (_points_form("pos", "low", "high"),),
        "fields": "pos center low high orient cap line marker from_high stack order",
    },
    "band": {
        "forms": (_points_form("x", "low", "high"),),
        "fields": "x low high orient face edge",
    },
    "boxes": {
        "forms": (_points_form("pos", "median", "q1", "q3", "low", "high", "outliers"),),
        "fields": "pos width q1 median q3 low high outliers notch orient face line median_line whisker_line caps outlier stack order",
    },
    "violins": {
        "forms": (_points_form("pos", "at", "left", "right"),),
        "fields": "pos at left right orient face line stack order",
    },
    "segments": {
        "forms": (
            # 贴着面板边的短线（对数刻度线）：只给位置与长度
            _form(
                ("edge", "at", "length"),
                ("at",),
                when=lambda mark: bool(mark.get("edge")),
                broadcast=("length",),
            ),
            _points_form("x0", "y0", "x1", "y1"),
        ),
        "fields": "x0 y0 x1 y1 arrow line edge at length",
    },
    "rules": {
        "forms": (
            # 对数轴上的斜线：给线上两点
            _form(
                ("through",),
                when=lambda mark: mark.get("orient") == "slope" and "through" in mark,
            ),
            _form(("slope", "intercept"), when=lambda mark: mark.get("orient") == "slope"),
            _form(("at",)),
        ),
        "fields": "orient at slope intercept through line",
    },
    "grid": {
        "forms": (
            _form(("x_edges", "y_edges", "values"), when=lambda m: m.get("values") is not None),
            _form(("x_edges", "y_edges", "cells")),
        ),
        "fields": "x_edges y_edges cells values cmap limits edge interpolate",
    },
    "polygons": {
        "forms": (_form(("rings",)),),
        "fields": "rings face line rule",
    },
    "text": {
        "forms": (_points_form("x", "y", "text"),),
        "fields": "x y text math size color weight style family rotation ha va dx dy leading box stack order width math_drawn",
    },
}
#: 每种系列都有的字段（画法、图例与色条读）
COMMON_FIELDS = ("id", "kind", "panel", "label", "keys", "scale")
MARK_KINDS = tuple(MARK_SPECS)


class RecipeError(ValueError):
    """配方不合契约；消息带字段路径。"""


def validate(recipe: dict) -> None:
    """配方可能来自别人发来的项目包：类型、有限数值、数组等长都在建图之前说清楚。

    只验结构，不设点数 / 系列数上限（大小上限按内存定，见 `recipestore.max_bytes`）。
    来源语言把长度 1 的数组写成单个值，这里按长度 1 算。"""
    if not isinstance(recipe, dict) or recipe.get("schema") != SCHEMA:
        raise RecipeError("schema")
    for key in ("size", "panels", "marks", "guides", "texts", "unsupported"):
        if key not in recipe:
            raise RecipeError(key)
    _finite(recipe)
    for key in ("panels", "marks", "guides", "texts"):
        _objects(recipe[key], key)
    if recipe["unsupported"]:
        items = _objects(recipe["unsupported"], "unsupported")
        raise RecipeError("unsupported: " + ", ".join(str(u.get("what")) for u in items))
    if not all(value > 0 for value in _numbers(recipe["size"], 2, "size")):
        raise RecipeError("size")
    if not recipe["panels"]:
        raise RecipeError("panels: empty")
    panels: set[str] = set()
    for i, panel in enumerate(recipe["panels"]):
        where = f"panels[{i}]"
        if not isinstance(panel.get("id"), str) or panel["id"] in panels:
            raise RecipeError(f"{where}.id")
        panels.add(panel["id"])
        _numbers(panel.get("rect"), 4, f"{where}.rect")
        if not isinstance(panel.get("coord"), dict):
            raise RecipeError(f"{where}.coord")
        for dim in ("x", "y"):
            axis = panel.get(dim)
            if not isinstance(axis, dict):
                raise RecipeError(f"{where}.{dim}")
            _numbers(axis.get("limits"), 2, f"{where}.{dim}.limits")
            _objects(axis.get("ticks") or [], f"{where}.{dim}.ticks")
            _axis_scale(axis, f"{where}.{dim}")
    seen: set[str] = set()
    for i, mark in enumerate(recipe["marks"]):
        where = f"marks[{i}]"
        if mark.get("kind") not in MARK_KINDS:
            raise RecipeError(f"{where}.kind")
        if not isinstance(mark.get("panel"), str) or mark["panel"] not in panels:
            raise RecipeError(f"{where}.panel")
        if not isinstance(mark.get("id"), str) or mark["id"] in seen:
            raise RecipeError(f"{where}.id")
        seen.add(mark["id"])
        _mark_data(mark, where)


#: 轴的刻度类型 → 它另带的参数（契约「变换轴」）
AXIS_SCALES = {
    "linear": (),
    "log": (),
    "power": ("p",),
    "log1p": (),
    "exp": ("base",),
    "asinh": ("width",),
    "logit": (),
    "probit": (),
    "atanh": (),
}


def _axis_scale(axis: dict, where: str) -> None:
    scale = axis.get("scale")
    if not isinstance(scale, str) or scale not in AXIS_SCALES:
        raise RecipeError(f"{where}.scale")
    for key in AXIS_SCALES[scale]:
        value = axis.get(key)
        if type(value) not in (int, float) or value == 0 or (key != "p" and value < 0):
            raise RecipeError(f"{where}.{key}")
    if scale == "exp" and axis["base"] == 1:
        raise RecipeError(f"{where}.base")
    if (offset := axis.get("offset")) is not None:
        if type(offset) not in (int, float) or offset <= 0:
            raise RecipeError(f"{where}.offset")


def mark_form(mark: dict) -> int:
    """这个系列用的是 `MARK_SPECS[kind]["forms"]` 里的第几种写法。"""
    forms = MARK_SPECS[mark["kind"]]["forms"]
    return next(i for i, form in enumerate(forms) if form["when"] is None or form["when"](mark))


def _mark_data(mark: dict, where: str) -> None:
    kind = mark["kind"]
    form = MARK_SPECS[kind]["forms"][mark_form(mark)]
    for key in form["required"]:
        if key not in mark:
            raise RecipeError(f"{where}.{key}")
    if form["same"]:
        arrays = [key for key in form["broadcast"] if isinstance(mark[key], list)]
        _same_length(mark, (*form["same"], *arrays), where)
    if mark.get("order") is not None:
        _paint_order(mark, form["same"], where)
    if kind == "violins":
        columns = [_column(mark[key]) for key in ("at", "left", "right")]
        for j, parts in enumerate(zip(*columns)):
            _same_length(dict(enumerate(parts)), range(3), f"{where}.at[{j}]")
    elif kind == "segments":
        if mark.get("edge") and mark["edge"] not in ("b", "t", "l", "r"):
            raise RecipeError(f"{where}.edge")
    elif kind == "rules":
        if mark.get("orient") not in ("h", "v", "slope"):
            raise RecipeError(f"{where}.orient")
        if "through" in form["required"]:
            if not isinstance(mark["through"], list):
                raise RecipeError(f"{where}.through")
            for j, at in enumerate(mark["through"]):
                _numbers(at, 4, f"{where}.through[{j}]")
    elif kind == "grid":
        key = form["required"][-1]
        columns, rows = (len(_column(mark[edge])) - 1 for edge in ("x_edges", "y_edges"))
        table = mark[key]
        if (
            columns < 1
            or rows < 1
            or not isinstance(table, list)
            or len(table) != rows
            or any(not isinstance(row, list) or len(row) != columns for row in table)
        ):
            raise RecipeError(f"{where}.{key}")
    elif kind == "polygons":
        rings = mark["rings"]
        if not isinstance(rings, list) or any(
            not isinstance(ring, list)
            or any(not isinstance(at, list) or len(at) != 2 for at in ring)
            for ring in rings
        ):
            raise RecipeError(f"{where}.rings")


def _paint_order(mark: dict, same, where: str) -> None:
    """`order` 与数据逐点对应。配方可能随项目包从别处来：长度或内容不对就在读入时拒绝，不留到绘制时出错。"""
    order = mark["order"]
    columns = [_column(mark[key]) for key in same]
    if not isinstance(order, list) or len(order) != len(columns[0]):
        raise RecipeError(f"{where}.order")
    for row, at in enumerate(order):
        gap = mark["kind"] == "line" and any(column[row] is None for column in columns)
        if type(at) not in (int, float) and not (at is None and gap):
            raise RecipeError(f"{where}.order[{row}]")


def _column(value) -> list:
    return value if isinstance(value, list) else [value]


def _same_length(mark: dict, keys, where: str) -> None:
    lengths = set()
    for key in keys:
        if key not in mark:
            raise RecipeError(f"{where}.{key}")
        lengths.add(len(_column(mark[key])))
    if len(lengths) > 1:
        raise RecipeError(f"{where}: array lengths differ")


def _objects(value, where: str) -> list:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise RecipeError(where)
    return value


def _numbers(value, count: int, where: str) -> list:
    if (
        not isinstance(value, list)
        or len(value) != count
        or not all(type(item) in (int, float) for item in value)
    ):
        raise RecipeError(where)
    return value


def _finite(recipe: dict) -> None:
    """非有限数与装不进浮点的整数一律拒绝（缺的数据点写 null）。用显式栈，嵌套再深也不递归。"""
    stack = [recipe]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
        elif (type(value) is float and not math.isfinite(value)) or (
            type(value) is int and value.bit_length() > 1023
        ):
            raise RecipeError("number is not finite")
