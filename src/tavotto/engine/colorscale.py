"""Common color-scale manifest fields and the shipped palette vocabulary."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_ENGINE_DIR = Path(__file__).resolve().parent
# The browser unpacks a flat engine and its resources in one directory.
_RESOURCE_ROOT = _ENGINE_DIR if sys.platform == "emscripten" else _ENGINE_DIR.parent
PALETTE_CATALOG_PATH = _RESOURCE_ROOT / "resources" / "color_palettes.json"
with PALETTE_CATALOG_PATH.open(encoding="utf-8") as source:
    CMAPS = list(json.load(source)["palettes"])

#: 自带色标的色图至少 / 至多几个颜色。上限 = matplotlib 默认查找表的格数，再多也画不出来
MIN_CMAP_STOPS = 2
MAX_CMAP_STOPS = 256
MAX_CMAP_NAME = 80
#: 造出来的 Colormap 上记着它的定义：manifest 据此认出「这是写进来的那张」，不是脚本自定义的
CMAP_DEFINITION_ATTR = "_tavotto_cmap_definition"
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def cmap_definition(value) -> dict:
    """`cmap` override 的第二种取值：**自带色标的定义**（ADR 0210 修订 2026-12-24）。

        {"name": "batlow", "stops": ["#011959", …], "discrete": false}

    目录里的数值配色与用户自建的都写成这一种。色标跟着值走，热态、冷重放、导出、写回与换一台机器
    打开读到的是同一份，不需要在每个解释器里先注册名字；目录以后改了也不动已经存下的图。
    不合规就抛 ValueError（这一条 override 应用失败并说明原因），不猜、不截断。
    """
    if not isinstance(value, dict):
        raise ValueError("colormap definition must be an object")
    name, stops = value.get("name"), value.get("stops")
    discrete = value.get("discrete", False)
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_CMAP_NAME:
        raise ValueError("colormap definition needs a name")
    if not isinstance(discrete, bool):
        raise ValueError("colormap definition: discrete must be true or false")
    if not isinstance(stops, list) or not MIN_CMAP_STOPS <= len(stops) <= MAX_CMAP_STOPS:
        raise ValueError(f"colormap definition needs {MIN_CMAP_STOPS} to {MAX_CMAP_STOPS} colours")
    if not all(isinstance(c, str) and _HEX.match(c) for c in stops):
        raise ValueError("colormap definition: colours must be #rrggbb")
    return {"name": name.strip(), "stops": [c.lower() for c in stops], "discrete": discrete}


def resolve_cmap(value):
    """override 的取值 → `set_cmap` 吃得下的东西：定义造成 Colormap，名字 / Colormap 对象原样交回。"""
    if not isinstance(value, dict):
        return value
    from matplotlib.colors import (  # noqa: PLC0415 — 本模块父进程也 import，matplotlib 只在 worker 里
        LinearSegmentedColormap,
        ListedColormap,
    )

    d = cmap_definition(value)
    if d["discrete"]:
        cm = ListedColormap(d["stops"], name=d["name"])
    else:
        cm = LinearSegmentedColormap.from_list(d["name"], d["stops"])
    setattr(cm, CMAP_DEFINITION_ATTR, d)
    return cm


COLORBAR_ORIENTATIONS = ("vertical", "horizontal")
COLORBAR_EXTENSIONS = ("neither", "both", "min", "max")


def colorbar_layout_fields(orientation, extend):
    """Guide layout is independent of the data-to-color mapping."""
    fields = []
    for prop, value, options in (
        ("orientation", orientation, COLORBAR_ORIENTATIONS),
        ("extend", extend, COLORBAR_EXTENSIONS),
    ):
        if value is not None:
            fields.append({"prop": prop, "type": "enum", "value": value, "options": list(options)})
    return fields


def colorbar_outline_fields(visible, width, color):
    fields = [
        {"prop": "outline_visible", "type": "bool", "value": bool(visible)},
        {
            "prop": "outline_width",
            "type": "number",
            "value": round(float(width), 2),
            "min": 0,
            "max": 10,
            "step": 0.1,
            "unit": "pt",
        },
    ]
    if color is not None:
        fields.append({"prop": "outline_color", "type": "color", "value": color})
    return fields


def colorbar_tick_fields(size, color):
    """Shared presentation of continuous colorbar tick typography."""
    fields = []
    if size is not None:
        fields.append(
            {
                "prop": "tick_fontsize",
                "type": "number",
                "value": round(float(size), 2),
                "min": 3,
                "max": 200,
                "step": 0.5,
                "unit": "pt",
                "group": "刻度",
            }
        )
    if color is not None:
        fields.append({"prop": "tick_color", "type": "color", "value": color, "group": "刻度"})
    return fields


def color_scale_fields(vmin, vmax, cmap_field, *, precision=4):
    """Project and inspector properties for a continuous data-to-color scale."""
    span = abs(float(vmax) - float(vmin)) if vmin is not None and vmax is not None else 1.0
    step = max(span / 100.0, 1e-6)

    def number(value):
        if value is None:
            return None
        value = float(value)
        return value if precision is None else round(value, precision)

    step = number(step)
    return [
        cmap_field,
        {
            "prop": "vmin",
            "type": "number",
            "value": number(vmin),
            "step": step,
            "group": "颜色映射",
        },
        {
            "prop": "vmax",
            "type": "number",
            "value": number(vmax),
            "step": step,
            "group": "颜色映射",
        },
    ]
