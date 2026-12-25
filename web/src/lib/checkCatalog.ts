// 生成物，勿手改。源 = src/tavotto/profiles/check_catalog.yaml；生成器 = scripts/gen_check_catalog.py（ADR 0218）。
// 前端只用到清单与 v2 词表那几样；折叠本身只在后端（engine/journalfacts_fold.py）。

export const CATALOG_VERSION = "1"
export const ADR_REVISION = "0218"

export type CheckItemTier = 'A' | 'B' | 'C'
export interface CheckItemSpec {
  readonly tier: CheckItemTier
  readonly unit: string
  readonly input_units: readonly string[]
  readonly relations: readonly string[]
  readonly dimensions: readonly string[]
}

/** 检查项（ADR 0218 §一）。 */
export const CHECK_ITEMS: Readonly<Record<string, CheckItemSpec>> = {
  "width_final": {
    "tier": "A",
    "unit": "mm",
    "input_units": ["mm", "cm", "in", "pt"],
    "relations": ["eq", "lte", "interval"],
    "dimensions": ["column"],
  },
  "font_size_min": {
    "tier": "A",
    "unit": "pt",
    "input_units": ["pt"],
    "relations": ["gte"],
    "dimensions": ["text_role"],
  },
  "font_size_max": {
    "tier": "A",
    "unit": "pt",
    "input_units": ["pt"],
    "relations": ["lte"],
    "dimensions": ["text_role"],
  },
  "raster_dpi_min": {
    "tier": "A",
    "unit": "dpi",
    "input_units": ["dpi"],
    "relations": ["gte"],
    "dimensions": ["image_kind", "image_origin", "image_representation"],
  },
  "line_width_min": {
    "tier": "A",
    "unit": "pt",
    "input_units": ["pt"],
    "relations": ["gte"],
    "dimensions": [],
  },
  "font_family": {
    "tier": "A",
    "unit": "none",
    "input_units": [],
    "relations": ["in"],
    "dimensions": [],
  },
  "height_max": {
    "tier": "B",
    "unit": "mm",
    "input_units": ["mm", "cm", "in", "pt"],
    "relations": ["lte"],
    "dimensions": ["column"],
  },
  "width_min": {
    "tier": "B",
    "unit": "mm",
    "input_units": ["mm", "cm", "in", "px"],
    "relations": ["gte", "interval"],
    "dimensions": ["column", "image_kind", "image_representation"],
  },
  "file_format": {
    "tier": "B",
    "unit": "none",
    "input_units": [],
    "relations": ["in"],
    "dimensions": ["image_kind", "image_representation"],
  },
  "color_mode": {
    "tier": "B",
    "unit": "none",
    "input_units": [],
    "relations": ["in", "eq"],
    "dimensions": ["image_kind"],
  },
  "file_size_max": {
    "tier": "B",
    "unit": "MB",
    "input_units": ["KB", "MB", "GB"],
    "relations": ["lt", "lte"],
    "dimensions": [],
  },
  "font_embedding": {
    "tier": "B",
    "unit": "none",
    "input_units": [],
    "relations": ["eq"],
    "dimensions": ["image_representation"],
  },
  "panel_label_style": {
    "tier": "B",
    "unit": "none",
    "input_units": [],
    "relations": ["eq", "in", "text"],
    "dimensions": [],
  },
  "packaging": {
    "tier": "C",
    "unit": "none",
    "input_units": [],
    "relations": ["text"],
    "dimensions": [],
  },
  "file_naming": {
    "tier": "C",
    "unit": "none",
    "input_units": [],
    "relations": ["text"],
    "dimensions": [],
  },
  "caption_rules": {
    "tier": "C",
    "unit": "none",
    "input_units": [],
    "relations": ["text"],
    "dimensions": [],
  },
  "figure_count_max": {
    "tier": "C",
    "unit": "count",
    "input_units": ["count"],
    "relations": ["lte"],
    "dimensions": ["article_type"],
  },
  "package_size_max": {
    "tier": "C",
    "unit": "MB",
    "input_units": ["KB", "MB", "GB"],
    "relations": ["lt", "lte"],
    "dimensions": [],
  },
  "text_only": {
    "tier": "C",
    "unit": "none",
    "input_units": [],
    "relations": ["text"],
    "dimensions": [],
  },
}

/** 条件值集（ADR 0218 §二）。 */
export const VALUE_SETS = {
  "column": ["single", "one_half", "double"],
  "text_role": ["panel_label", "other_text", "script"],
  "image_kind": ["photo", "line_art", "combination"],
  "image_origin": ["scanned", "digital"],
  "image_representation": ["vector", "bitmap"],
  "stage": ["any", "submission", "production"],
  "article_type": ["research_review", "brief_communication", "other_content"],
} as const
export const VALUE_SET_BINDING = {
  "column": "required",
  "text_role": "required",
  "image_kind": "required",
  "image_origin": "required",
  "image_representation": "required",
  "stage": "required",
  "article_type": "extensible",
} as const

/** 「需要你确认」的（v2 主语 × 单位）闭集；每对在词表里有 `journal.field.v2_<主语>_<单位>`。 */
export const V2_CONFIRM_UNITS: Readonly<Record<string, readonly string[]>> = {
  "raster_dpi": ["dpi"],
  "min_line_width": ["pt"],
  "width": ["mm", "cm", "in"],
  "figure_piece_width": ["mm", "cm", "in"],
  "figure_size_max": ["mm", "cm", "in"],
  "font_size": ["pt"],
}
/** 名单型「需要你确认」；词表 `journal.field.v2_<主语>`。 */
export const V2_CONFIRM_LISTS = ["color_mode", "file_format", "font_family"] as const
/** 小开本期刊的栏宽（mm）：画布等于它时用小开本的高度上限。 */
export const SMALL_FORMAT_WIDTH_MM = 119.0
/** 高度上限只作建议的语气（检查不抬级）。 */
export const HEIGHT_ADVISED_STRENGTHS: readonly string[] = ["recommended", "preferred"]
/** v1 三档阶段（确认行的 stage 只认这几档，其余按 any）。 */
export const V1_STAGES = ["any", "submission", "production"] as const
