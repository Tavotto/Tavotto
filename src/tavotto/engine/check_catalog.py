# 生成物，勿手改。源 = src/tavotto/profiles/check_catalog.yaml；生成器 = scripts/gen_check_catalog.py（ADR 0218）。
"""生成物，勿手改。源 = src/tavotto/profiles/check_catalog.yaml；生成器 = scripts/gen_check_catalog.py（ADR 0218）。

期刊规范检查项清单与 v2 事实折叠的现行常量；说明与出处都在 yaml 里。
"""

from __future__ import annotations

CATALOG_VERSION = "1"
ADR_REVISION = "0218"

#: 检查项（ADR 0218 §一）：tier / 规范单位 / 可用单位 / 允许的比较 / 对象维度。
CHECK_ITEMS: dict[str, dict] = {
    "width_final": {
        "tier": "A",
        "unit": "mm",
        "input_units": ("mm", "cm", "in", "pt"),
        "relations": ("eq", "lte", "interval"),
        "dimensions": ("column",),
    },
    "font_size_min": {
        "tier": "A",
        "unit": "pt",
        "input_units": ("pt",),
        "relations": ("gte",),
        "dimensions": ("text_role",),
    },
    "font_size_max": {
        "tier": "A",
        "unit": "pt",
        "input_units": ("pt",),
        "relations": ("lte",),
        "dimensions": ("text_role",),
    },
    "raster_dpi_min": {
        "tier": "A",
        "unit": "dpi",
        "input_units": ("dpi",),
        "relations": ("gte",),
        "dimensions": ("image_kind", "image_origin", "image_representation"),
    },
    "line_width_min": {
        "tier": "A",
        "unit": "pt",
        "input_units": ("pt",),
        "relations": ("gte",),
        "dimensions": (),
    },
    "font_family": {
        "tier": "A",
        "unit": "none",
        "input_units": (),
        "relations": ("in",),
        "dimensions": (),
    },
    "height_max": {
        "tier": "B",
        "unit": "mm",
        "input_units": ("mm", "cm", "in", "pt"),
        "relations": ("lte",),
        "dimensions": ("column",),
    },
    "width_min": {
        "tier": "B",
        "unit": "mm",
        "input_units": ("mm", "cm", "in", "px"),
        "relations": ("gte", "interval"),
        "dimensions": ("column", "image_kind", "image_representation"),
    },
    "file_format": {
        "tier": "B",
        "unit": "none",
        "input_units": (),
        "relations": ("in",),
        "dimensions": ("image_kind", "image_representation"),
    },
    "color_mode": {
        "tier": "B",
        "unit": "none",
        "input_units": (),
        "relations": ("in", "eq"),
        "dimensions": ("image_kind",),
    },
    "file_size_max": {
        "tier": "B",
        "unit": "MB",
        "input_units": ("KB", "MB", "GB"),
        "relations": ("lt", "lte"),
        "dimensions": (),
    },
    "font_embedding": {
        "tier": "B",
        "unit": "none",
        "input_units": (),
        "relations": ("eq",),
        "dimensions": ("image_representation",),
    },
    "panel_label_style": {
        "tier": "B",
        "unit": "none",
        "input_units": (),
        "relations": ("eq", "in", "text"),
        "dimensions": (),
    },
    "packaging": {
        "tier": "C",
        "unit": "none",
        "input_units": (),
        "relations": ("text",),
        "dimensions": (),
    },
    "file_naming": {
        "tier": "C",
        "unit": "none",
        "input_units": (),
        "relations": ("text",),
        "dimensions": (),
    },
    "caption_rules": {
        "tier": "C",
        "unit": "none",
        "input_units": (),
        "relations": ("text",),
        "dimensions": (),
    },
    "figure_count_max": {
        "tier": "C",
        "unit": "count",
        "input_units": ("count",),
        "relations": ("lte",),
        "dimensions": ("article_type",),
    },
    "package_size_max": {
        "tier": "C",
        "unit": "MB",
        "input_units": ("KB", "MB", "GB"),
        "relations": ("lt", "lte"),
        "dimensions": (),
    },
    "text_only": {
        "tier": "C",
        "unit": "none",
        "input_units": (),
        "relations": ("text",),
        "dimensions": (),
    },
}

#: 条件值集（ADR 0218 §二）。
VALUE_SETS: dict[str, tuple[str, ...]] = {
    "column": ("single", "one_half", "double"),
    "text_role": ("panel_label", "other_text", "script"),
    "image_kind": ("photo", "line_art", "combination"),
    "image_origin": ("scanned", "digital"),
    "image_representation": ("vector", "bitmap"),
    "stage": ("any", "submission", "production"),
    "article_type": ("research_review", "brief_communication", "other_content"),
}
VALUE_SET_BINDING: dict[str, str] = {
    "column": "required",
    "text_role": "required",
    "image_kind": "required",
    "image_origin": "required",
    "image_representation": "required",
    "stage": "required",
    "article_type": "extensible",
}

# ---- 引擎现在怎样用 v2 事实（yaml 的 annotations.engine_v2_binding）----

V2_PRESCRIPTIVE = ("required", "recommended", "preferred", "unspecified")
V2_LISTABLE = ("required", "recommended", "preferred", "unspecified")

V2_EXTRA_LISTABLE: dict[str, tuple[str, ...]] = {
    "font_family": ("example", "typical"),
    "font_size": ("example", "typical"),
}

V2_FONT_FAMILY_FOLD_STRENGTHS = ("required", "recommended")

#: (v2 主语, 比较, 单位) → (v1 规则路径, v1 qualifier)。
V2_FOLDABLE: dict[tuple[str, str, str | None], tuple[str, str]] = {
    ("raster_dpi", "gte", "dpi"): ("min_raster_dpi", "min"),
    ("min_line_width", "gte", "pt"): ("min_line_width_pt", "min"),
    ("font_family", "in", None): ("font_family.latin_accepted", "exact"),
}

#: 折叠路径属于哪个检查项。
V2_FOLDABLE_CHECK_ITEM: dict[str, str] = {
    "min_raster_dpi": "raster_dpi_min",
    "min_line_width_pt": "line_width_min",
    "font_family.latin_accepted": "font_family",
    "min_raster_dpi_line_art": "raster_dpi_min",
    "min_raster_dpi_photo": "raster_dpi_min",
    "min_raster_dpi_combination": "raster_dpi_min",
    "widths_mm.single": "width_final",
    "widths_mm.double": "width_final",
    "min_effective_font_size_pt": "font_size_min",
    "max_height_mm": "height_max",
    "max_height_small_mm": "height_max",
    "max_height_large_mm": "height_max",
    "min_width_mm": "width_min",
    "panel_label_case": "panel_label_style",
    "panel_label_case_advised": "panel_label_style",
    "panel_label_bold": "panel_label_style",
    "panel_label_bold_advised": "panel_label_style",
}

#: 带图类条件的分辨率下限（ADR 0227 §五）：事实的（主语, 单位, 条件键, 比较）与折成的标量路径。
V2_KIND_FOLD_SUBJECT = "raster_dpi"
V2_KIND_FOLD_UNIT = "dpi"
V2_KIND_FOLD_QUALIFIER = "min"
V2_KIND_FOLD_CONDITION_KEY = "image_kind"
V2_KIND_FOLD_RAW_KEYS = ("artifact_type", "figure_type", "object", "figure_kind")
V2_KIND_FOLD_RELATIONS = ("gte", "interval")
V2_KIND_FOLD_PATHS: dict[str, str] = {
    "line_art": "min_raster_dpi_line_art",
    "photo": "min_raster_dpi_photo",
    "combination": "min_raster_dpi_combination",
}

#: 按栏的成图宽度（维护者 2026-12-16）：事实的（主语, 比较, 条件键）、单位换算到 mm 的倍数、栏 → 规则路径。
V2_COLUMN_FOLD_SUBJECT = "width"
V2_COLUMN_FOLD_RELATION = "eq"
V2_COLUMN_FOLD_CONDITION_KEY = "column"
V2_COLUMN_FOLD_QUALIFIER = "exact"
V2_COLUMN_FOLD_UNITS: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
}
V2_COLUMN_FOLD_PATHS: dict[str, str] = {
    "single": "widths_mm.single",
    "double": "widths_mm.double",
}

#: 字号区间的下界作建议（维护者 2026-12-16）：事实的（主语, 比较, 单位）→（规则路径, qualifier）。
V2_FONT_INTERVAL_FOLD = ("font_size", "interval", "pt")
V2_FONT_INTERVAL_TARGET = ("min_effective_font_size_pt", "recommended")

#: 成图最大高度（ADR 0218 第 4 期）：认哪些事实、换算到 mm 的倍数、开本 → 规则路径；小开本栏宽；只给建议的语气。
V2_HEIGHT_FOLD_SUBJECTS = ("figure_height", "figure_depth")
V2_HEIGHT_FOLD_RELATIONS = ("lte", "lt")
V2_HEIGHT_FOLD_UNITS: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 0.3527777777777778,
}
V2_HEIGHT_FOLD_CONDITION_KEY = "journal_size"
V2_HEIGHT_FOLD_QUALIFIER = "max"
V2_HEIGHT_FOLD_PATH = "max_height_mm"
V2_HEIGHT_FOLD_PATHS: dict[str, str] = {
    "small": "max_height_small_mm",
    "large": "max_height_large_mm",
}
SMALL_FORMAT_WIDTH_MM = 119.0
HEIGHT_ADVISED_STRENGTHS = ("recommended", "preferred")

#: 图文件最小宽度（ADR 0218 第 4 期）：认哪些事实、换算到 mm 的倍数、许带的条件、下限的合理上限。
V2_WIDTH_MIN_FOLD_SUBJECTS = ("width", "figure_width")
V2_WIDTH_MIN_FOLD_RELATIONS = ("gte", "gt", "interval")
V2_WIDTH_MIN_FOLD_UNITS: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
}
V2_WIDTH_MIN_FOLD_CONDITION_KEY = "figure_size"
V2_WIDTH_MIN_FOLD_CONDITION_VALUES = ("small", "large")
V2_WIDTH_MIN_FOLD_QUALIFIER = "min"
V2_WIDTH_MIN_FOLD_PATH = "min_width_mm"
V2_WIDTH_MIN_FOLD_MAX_MM = 200.0

#: 子图编号写法（ADR 0218 第 4 期）：看哪些主语、大小写与粗体各按语气折到哪条规则路径。
V2_PANEL_LABEL_SUBJECTS = ("figure_guidance_text", "font_size", "font_family")
V2_PANEL_LABEL_QUALIFIER = "exact"
V2_PANEL_LABEL_PATHS: dict[str, dict[str, str]] = {
    "case": {
        "required": "panel_label_case",
        "advised": "panel_label_case_advised",
    },
    "bold": {
        "required": "panel_label_bold",
        "advised": "panel_label_bold_advised",
    },
}

V2_CONFIRM_UNITS: dict[str, tuple[str, ...]] = {
    "raster_dpi": ("dpi",),
    "min_line_width": ("pt",),
    "width": ("mm", "cm", "in"),
    "figure_piece_width": ("mm", "cm", "in"),
    "figure_size_max": ("mm", "cm", "in"),
    "font_size": ("pt",),
}

V2_CONFIRM_RELATIONS = ("gte", "lte", "eq")
V2_CONFIRM_LISTS = ("color_mode", "file_format", "font_family")

V2_STAGE: dict[str, str] = {
    "unknown": "any",
    "any": "any",
    "submission": "submission",
    "revision": "production",
    "accepted": "production",
    "production": "production",
}
