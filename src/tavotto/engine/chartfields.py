"""Closed chart field sets shared by the engine and web validators (ADR 0182).

Keep membership here, and value and cross-reference checks in chartmodel.
Run scripts/gen_chart_model_vectors.py --write after changing these tuples.
"""

from tavotto.rendercore.svgcheck import SVGBudget

MAX_JSON_NODES = SVGBudget().max_expanded_elements
# Each interval requires another pass over the grid, even for a uniform field.
MAX_CONTOUR_CELLS = 4 * MAX_JSON_NODES

# Model, series and binding
MODEL_KEYS = (
    "schema",
    "rev",
    "metric_compatible_fonts",
    "default_fontfamily",
    "long_minus",
    "tick_label_arms",
    "axes",
    "series",
    "texts",
    "tables",
    "dataset",
    "column_views",
    "column_metadata",
    "column_differences",
    "range_views",
    "shared_x_ranges",
    "translated_range",
    "scene_digest",
    "data_digest",
    "engine",
)
STYLE_SOURCE_KEYS = (
    "color",
    "linewidth",
    "linestyle",
    "marker",
    "markersize",
    "markerfacecolor",
    "markeredgecolor",
    "edgecolor",
    "alpha",
    "visible",
    "facecolor",
    "hatch",
    "hatch_linewidth",
    "hatchcolor",
)
AXES_KEYS = (
    "id",
    "series_order",
    "data_visible",
    "collapse_hidden_columns",
    "hidden_scales",
    "rotation",
    "rect",
    "xlim",
    "ylim",
    "xscale",
    "yscale",
    "invert_x",
    "invert_y",
    "xlabel",
    "ylabel",
    "kind",
    "categories",
    "category_column",
    "y_category_column",
    "gridlines",
    "grid_dash_stroke",
    "data_on_top",
    "clip_data",
    "grid_on_top",
    "reference_dash_stroke",
    "polar",
    "inner_angular_axis",
    "tick_marks",
    "tick_label_spines",
    "spine_fill_links",
    "curve_inks",
    "mirrored_tick_labels",
    "mirrored_axis_pens",
    "secondary_ticks",
    "right_y_of",
    "bar_frame",
    "line_frame",
    "x_axis_at_y_min",
    "y_axis_at_x_min",
    "tick_label_pad",
    "tick_label_shift",
    "y_axis_side",
    "linear_ticks",
    "component_layout",
    "direction_arrows",
    "named_ticks",
    "hidden_bound_labels",
    "zero_lines",
    "hidden_axis_lines",
    "identity_line",
    "power_guides",
    "bound_guides",
    "decimal_exponents",
    "tick_divisors",
    "decimal_digits",
    "calendar_ticks",
    "date_tick_unit_pt",
    "log_ticks",
    "minor_tick_length_ratio",
    "tick_geometry",
    "secondary_minor_tick_length_ratio",
    "tick_label_table",
    "row_tick_labels",
    "tick_columns",
    "axis_label_links",
    "axis_label_sources",
    "xlabel_tick_clearance",
    "left_ylabel_layout",
    "right_ylabel_layout",
    "spatial_titles",
    "band_end_labels",
    "spatial_major_grid",
    "top_xlabel_layout",
    "frame_stroke",
    "x_spans",
    "background",
    "mean_lines",
    "mean_markers",
    "y_stack",
    "depth_projection",
)
SERIES_KEYS = (
    "bar_plane",
    "bar_volume",
    "id",
    "kind",
    "axes",
    "node",
    "x",
    "y",
    "y2",
    "to_axis_floor",
    "row_x_start",
    "skip_missing",
    "missing_rows",
    "boundary_series",
    "orientation",
    "bar_gradient",
    "baseline_column",
    "radial_bars",
    "grouped_intervals",
    "dash_stroke",
    "connection",
    "event_span",
    "region",
    "pie",
    "chord",
    "y_offset",
    "yerr",
    "grid",
    "cbar_node",
    "image_spec",
    "raster_extent",
    "height_surface",
    "band_gradient",
    "indexed_stack",
    "anchored_stack",
    "bar_anchor",
    "error_anchor",
    "ternary",
    "style_sources",
    "width_column",
    "fill_scale",
    "stroke_scale",
    "contour_scale",
    "interval_scale_source",
    "point_scale",
    "signed_fill",
    "bridge",
    "square_cells",
    "marker_geometry",
    "row_groups",
    "box_summary",
    "stored_box_summary",
    "sample_histogram",
    "histogram_normal",
    "percentile_guide",
    "notched_box",
    "quartile_box",
    "sample_means",
    "style",
)
DATASET_KEYS = ("columns", "grids")
BINDING_KEYS = ("model_rev", "scene_digest", "entries", "legend")
ENTRY_KEYS = ("object", "node")
#: 绑定可选 ``legend`` 合同的闭式字段集（N4）：图例区域 ↔ 模型系列的显式关系。
#: 放 binding 不放 model——它是「场景区域 ↔ 模型对象」关系，与 binding 本职同构；
#: ``panel_identity`` 已把 binding digest 算进面板身份，图例关系变化自动产生新版本。
LEGEND_KEYS = (
    "id",
    "axes",
    "node",
    "rect",
    "entries",
    "anchor",
    "handle_height",
    "row_padding",
    "frame_outset",
    "follow_visibility",
    "frame_over_keys",
    "label_metrics",
    "column_layout",
    "sample_ink",
    "row_offset",
    "sample_box",
)
LEGEND_ITEM_KEYS = (
    "index",
    "sample",
    "series",
    "label",
    "member",
    "group_label",
    "when_hidden",
    "worksheet_label",
)
PALETTE_KEYS = ("levels", "colors", "under", "over", "palette")
XY_KEYS = ("x", "y")
XYZ_KEYS = (*XY_KEYS, "z")
TICK_DIVISOR_KEYS = (*XY_KEYS, "top", "right")
VERTICAL_SIDES_KEYS = ("left", "right")
HORIZONTAL_SIDES_KEYS = ("bottom", "top")
SIDES_KEYS = (*VERTICAL_SIDES_KEYS, *HORIZONTAL_SIDES_KEYS)
BASE_SERIES_KEYS = ("kind", "id", "axes", "node", "x", "y", "style")

# Common fields, scales and labels
CAPTION_FIELD_KEYS = ("column", "fallback", "include_unit", "prefer_comment")
DASH_STROKE_KEYS = ("patterns", "capstyle")
PAGE_DASH_STROKE_KEYS = (*DASH_STROKE_KEYS, "unit_pt")
TICK_GROUP_KEYS = ("x_major", "x_minor", "y_major", "y_minor")
PROJECTED_GRID_KEYS = (*TICK_GROUP_KEYS, "z_major")
DEPTH_TICK_GROUP_KEYS = (*PROJECTED_GRID_KEYS, "z_minor")
DASH_STYLES_KEYS = ("--", ":", "-.")
GRID_PEN_KEYS = ("visible", "color", "linestyle", "linewidth")
BAND_END_LABELS_KEYS = ("items", "fontsize", "offset_em", "color", "bold", "white_out")
BAND_END_LABEL_KEYS = ("series_end", "text", "visible", "ink_series")
GRID_PROJECTION_KEYS = ("faces", "depth", "depth_color", "dash_stroke")
COLOR_SCALE_KEYS = (
    *PALETTE_KEYS,
    "colorbar_rect",
    "colorbar_ticks",
    "colorbar_title",
    "colorbar_style",
    "colorbar_extend",
    "colorbar_decimal_places",
    "colorbar_trim_zeros",
    "colorbar_significant_digits",
)
_SCALE_WITH_ENDCAP = (*COLOR_SCALE_KEYS, "horizontal_endcap_pt")
IMAGE_SPEC_KEYS = (
    *_SCALE_WITH_ENDCAP,
    "extent",
    "missing_color",
    "masked_value",
    "colorbar_tick_count",
    "cell_groups",
    "cell_gaps",
    "contour_axes",
)
CONTOUR_SCALE_KEYS = (*_SCALE_WITH_ENDCAP, "column")
STROKE_SCALE_KEYS = (*CONTOUR_SCALE_KEYS, "vectors", "links")
POINT_SCALE_KEYS = (
    *CONTOUR_SCALE_KEYS,
    "size_column",
    "density",
    "diameter_step",
    "diameter_factor",
    "float32_diameter_unit",
    "size_key",
    "category_color",
    "edgewidth",
    "edgecolor",
)
GROUP_MARKER_KEYS = (
    "shape",
    "width",
    "height",
    "offset_y",
    "offset_x",
    "stroke_width",
    "min_stroke",
    "interior",
    "stem_bounds",
)
CHORD_SERIES_KEYS = ("id", "node", "axes", "kind", "x", "y", "chord")
CHORD_KEYS = (
    "weight",
    "color_column",
    "scale",
    "colors",
    "radius",
    "thickness",
    "start_angle",
    "gap_angle",
    "tick_step",
    "label_fontsize",
    "tick_fontsize",
    "fontfamily",
    "edgewidth",
    "link_alpha",
    "node_alpha",
)
SQUARE_CELLS_KEYS = ("width_x", "unit_pt", "edgecolor", "edgewidth", "fill", "scale", "label")
SQUARE_CELL_SERIES_KEYS = (*BASE_SERIES_KEYS, "cbar_node", "square_cells")
ALPHA_STYLE_KEYS = ("alpha",)
SQUARE_LABEL_KEYS = (
    "column",
    "anchor",
    "offset_pt",
    "fontsize",
    "fontfamily",
    "fontweight",
    "color",
)
SQUARE_PALETTE_KEYS = (
    *PALETTE_KEYS,
    "column",
    "missing_color",
    "colorbar_extend",
    "colorbar_rect",
    "colorbar_title",
    "colorbar_ticks",
    "colorbar_decimal_places",
    "colorbar_style",
)
SECTOR_LABEL_STYLE_KEYS = ("text", "fontsize", "color", "visible", "bold", "italic", "fontfamily")
COLOUR_SCALE_STYLE_KEYS = (
    "label_fontfamily",
    "label_cell",
    "layer_anchor",
    "title",
    "minus_sign",
    "label_pad",
    "outline_color",
    "outline_visible",
    "outline_width",
    "edges",
)
COLOUR_SCALE_CELL_KEYS = (
    "unit_pt",
    "strip_percent",
    "pad_percent",
    "top_pt",
    "left_tick_scale",
    "include_leading",
    "center_end_labels",
    "em_scale",
)
COLOUR_SCALE_ATTACHMENT_KEYS = ("x", "y", "width", "height", "unit_pt")
COLOUR_SCALE_TITLE_KEYS = ("fontfamily", "fontsize", "color", "gap", "side", "cell")
COLOUR_SCALE_TITLE_CELL_KEYS = ("unit_pt", "em_scale", "offset")
COLOUR_SCALE_EDGE_KEYS = ("visible", "labels", "direction", "color", "width", "length")
CELL_GROUPS_KEYS = (
    "x",
    "y",
    "gap_fraction",
    "label_columns",
    "triangle",
    "value_label_decimals",
    "edge_segments",
    "value_label_size",
)

# Data sources
MATRIX_COLUMN_GRID_KEYS = ("shape", "extent", "scale", "manual_bins", "depth_fraction")
BINNING_AXIS_KEYS = ("column", "start", "step")

# Axes, projections and ticks
SPATIAL_TITLE_KEYS = (
    "axis",
    "sides",
    "text",
    "fontsize",
    "rotation",
    "visible",
    "offset_em",
    "orientation",
    "tick_gap",
    "tick_fontsize",
    "worksheet_label",
    "column",
    "header",
)
DEPTH_PROJECTION_KEYS = (
    "limits",
    "step",
    "offset",
    "source",
    "edges",
    "grid_planes",
    "floor_fill",
    "labels_in_plane",
    "plane_titles",
    "camera",
    "secondary_z",
)
ORTHOGRAPHIC_CAMERA_KEYS = (
    "basis",
    "anchor",
    "extent",
    "planes",
    "floor",
    "palette",
    "group_source",
    "view",
    "perspective",
    "clip_volume",
    "clip_margin",
    "marker_scale",
    "depth_labels",
    "front_ticks",
    "axis_edges",
    "z_grid_faces",
    "floor_axes",
    "base_xy_axes",
    "spatial_ticks",
    "floor_plane",
    "back_planes",
    "side_wall",
    "light",
)
CAMERA_BACKPLANES_KEYS = ("xy", "xz", "yz")
DIRECTIONAL_LIGHT_KEYS = ("direction", "rgb")
FIXED_FLOOR_AXES_KEYS = ("x", "z", "x_labels", "grid", "headers", "frame")
DEPTH_LABEL_KEYS = ("column", "fallback")
PROJECTED_TICKS_KEYS = (
    "length",
    "inward",
    "outward",
    "labels",
    "marks_in_plane",
    "labels_in_plane",
    "edges",
    "minor",
)
MINOR_TICKS_KEYS = ("length", "inward", "outward", "depth_count")
PERSPECTIVE_CAMERA_KEYS = ("distance", "clip")
ORTHOGRAPHIC_VIEW_KEYS = ("elev", "azim", "roll")
CAMERA_PLANE_KEYS = ("value", "fraction", "color")
SECONDARY_DEPTH_AXIS_KEYS = ("limits", "step", "sides", "minor_count")
DEPTH_EDGES_KEYS = ("near", "far")
DEPTH_EDGE_KEYS = (
    "visible",
    "color",
    "linewidth",
    "length",
    "label_size",
    "label_color",
    "label_shift_em",
)
PLOT_FRAME_KEYS = ("clip_to_frame", "above_axes")
TITLE_CLEARANCE_KEYS = ("outward", "inward", "offset_pt")
ALIGNED_TITLE_CLEARANCE_KEYS = (
    *TITLE_CLEARANCE_KEYS,
    "fontfamily",
    "tick_fontfamily",
    "arm_gap_pt",
    "lift_em",
    "alignment",
)
TICK_LABEL_CLEARANCE_KEYS = ("outward", "inward", "anchor")
ANCHORED_AXIS_KEYS = ("lower", "upper")
AXIS_PEN_KEYS = ("visible", "linewidth", "color", "labels")
NAMED_TICK_KEYS = ("value", "label")
DIRECTION_ARROW_KEYS = ("start", "end", "head_pt", "pen", "tick_axis", "space", "dash_stroke")
LINEAR_INTERVAL_POLICY_KEYS = ("max_intervals", "minor_count")
DATE_TICKS_KEYS = (
    "unix_day",
    "interval",
    "label",
    "midpoint",
    "step_days",
    "week_start",
    "include_end",
)
LINEAR_BREAK_KEYS = ("low", "high", "near_arm_pt", "far_arm_pt")
LOG_TICK_POLICY_KEYS = (
    "increment",
    "linear_decades",
    "linear_region",
    "linear_break",
    "max_ticks",
    "minor_count",
    "decade_subs",
    "label_subs",
    "label_from",
    "switchable",
)
AXIS_TITLE_ALIGNMENT_KEYS = ("ha", "va")
TICK_GEOMETRY_KEYS = ("length_scale", "minor_arm_step")
MIRRORED_PEN_KEYS = ("source", "tick_widths")
SECONDARY_TICK_MARKS_KEYS = ("major", "minor")
TICK_MARKS_KEYS = ("near", "far", "direction", "width", "length", "color")
AXES_BACKGROUND_KEYS = ("color", "alpha")
AXES_X_SPANS_KEYS = (
    "left",
    "right",
    "facecolor",
    "edgecolor",
    "fill_alpha",
    "linewidth",
    "visible",
)
LINKED_FRAME_KEYS = ("follow_spine", "visible")
FRAME_STROKE_KEYS = ("color", "linewidth")
INNER_ANGULAR_AXIS_KEYS = ("units", "position", "color", "linewidth", "visible")
POLAR_AXES_KEYS = (
    "id",
    "rect",
    "kind",
    "polar",
    "inner_angular_axis",
    "xlim",
    "ylim",
    "xscale",
    "yscale",
    "invert_x",
    "invert_y",
    "background",
    "gridlines",
    "grid_dash_stroke",
    "data_on_top",
    "tick_marks",
    "tick_label_spines",
)
CALIBRATED_POLAR_AXES_KEYS = ("angle_scale", "angular_ticks", "radial_grid")
RADIAL_GRID_KEYS = ("step", "minor_count", "count")
ANGULAR_SCALE_KEYS = ("period", "zero_deg", "clockwise")
ANGULAR_TICKS_KEYS = (
    "end",
    "step",
    "max_intervals",
    "count",
    "automatic_step",
    "inset_em",
    "mark_offset",
    "label_background",
    "rim",
)
ANGULAR_RIM_KEYS = (
    "visible",
    "color",
    "linewidth",
    "major",
    "minor",
    "minor_count",
    "length_scale",
    "outside_label_offset",
    "minor_ratio",
)
RADIAL_BAR_AXES_KEYS = ("bar_inner_ratio",)
MATRIX_POLAR_AXES_KEYS = ("sector_column", "rim_color")
CATEGORY_RIM_KEYS = ("visible", "color", "linewidth", "length", "major", "minor")
CATEGORICAL_POLAR_KEYS = (
    "angular_category",
    "radial_category",
    "angular_period",
    "inner_ratio",
    "radial_step",
    "layer_scale",
    "category_rim",
)
RADAR_KEYS = ("spoke_column", "radial_step", "label_angle_deg", "rulers")
POLAR_RULERS_KEYS = ("length_scale", "unit_pt", "inward", "outward", "x_offset_em", "y_offset_em")
POLAR_INTERVALS_KEYS = (
    "angular_step_deg",
    "radial_intervals",
    "label_angle_deg",
    "angular_rim",
    "label_box",
)
POLAR_LABEL_BOX_KEYS = ("angle_gap", "radial_gap")
INTERVAL_RIM_KEYS = ("color", "linewidth", "length", "minor_count", "major", "minor")

# Page objects and worksheet references
TEXT_RUN_KEYS = ("text", "weight", "style", "family", "color", "scale", "underline")
PAGE_TEXT_KEYS = (
    "id",
    "node",
    "x",
    "y",
    "text",
    "fontsize",
    "color",
    "runs",
    "line_step",
    "series_end",
    "end_at_right",
    "font_cell_edge",
    "font_cell_anchor",
    "base_tick_clearance",
    "caption_parts",
    "cell_value",
    "bar_value",
    "data_anchor",
)
FONT_CELL_ANCHOR_KEYS = ("axes", "x", "y")
BASE_TICK_CLEARANCE_KEYS = ("axes", "unit_pt")
WORKSHEET_VALUE_LABEL_KEYS = ("column", "row", "number_format")
WORKSHEET_VALUE_FORMAT_KEYS = ("mode", "digits")
BAR_VALUE_LABEL_KEYS = (
    "series",
    "row",
    "end_label_column",
    "number_format",
    "at_end",
    "x_max_factor",
    "page_unit_pt",
)
BAR_VALUE_FORMAT_KEYS = ("mode", "digits", "minus_sign")
SAMPLE_PERCENTILE_LABEL_KEYS = (
    "axes",
    "sample",
    "percentile",
    "y",
    "axis_fraction",
    "decimal_places",
)
WORKSHEET_TEXT_ANCHOR_KEYS = ("axes", "row", "x_column", "y_column", "text_column")
TEXT_DATA_ANCHOR_KEYS = ("axes", "x", "y", "space")
TOP_X_TITLE_KEYS = ("text", "fontfamily", "inward", "outward")
TRANSLATED_RANGE_KEYS = ("parent", "child", "dimension", "offset")
RANGE_VIEW_KEYS = ("overview", "span", "detail", "date_caption", "resize_label")
RANGE_PRESET_LABEL_KEYS = ("id", "text")
COLUMN_METADATA_KEYS = ("label", "unit", "comment", "parameter")
MEAN_MARKERS_KEYS = (
    "samples",
    "visible",
    "marker",
    "markersize",
    "edge_width_ratio",
    "markeredgewidth",
    "markeredgecolor",
    "markerfacecolor",
)
MEAN_MARKER_KEYS = ("x", "column", "edge_series", "cache")
CACHED_MEAN_KEYS = ("value", "digest")
AXIS_BOUNDARY_GUIDES_KEYS = ("x_start", "x_end", "y_start", "y_end")
POWER_GUIDE_KEYS = ("factor", "exponent", "pen", "caption", "caption_x")
IDENTITY_LINE_KEYS = ("color", "linestyle", "linewidth")
MEAN_LINE_KEYS = ("columns", "color", "linewidth", "linestyle")
TICK_LABEL_TABLE_KEYS = ("labels", "columns", "text", "prefix", "suffix", "padding_em")
NUMERIC_WORKSHEET_TICK_LABELS_KEYS = ("column", "mode", "digits")
TICK_COLUMN_KEYS = ("column", "ordinal_count", "include_min", "unlabelled_step")
COLUMN_VIEW_KEYS = ("column", "start")
GRID_KEYS = ("values", "labels", "encoding")
PAGE_TABLE_FORMAT = "decimal5"
PAGE_TABLE_KEYS = (
    "id",
    "node",
    "axes",
    "number_format",
    "rect",
    "columns",
    "widths",
    "facecolor",
    "merged_rows",
)

# Series variants and styles
LINKED_SERIES_KEYS = (*BASE_SERIES_KEYS, "style_sources")
PROJECTED_CURVE_KEYS = (
    *LINKED_SERIES_KEYS,
    "y2",
    "to_axis_floor",
    "stroke_scale",
    "interval_scale_source",
    "cbar_node",
)
SPATIAL_CURVE_KEYS = (*LINKED_SERIES_KEYS, "yerr", "y2", "to_axis_floor", "skip_missing")
INTERVAL_LINE_KEYS = (*LINKED_SERIES_KEYS, "interval_scale_source")
INTERVAL_BAND_KEYS = (*INTERVAL_LINE_KEYS, "to_axis_floor")
MAPPED_SERIES_KEYS = (*BASE_SERIES_KEYS, "cbar_node")
DENSITY_SERIES_KEYS = (*MAPPED_SERIES_KEYS, "ternary")
POLAR_SERIES_KEYS = (*MAPPED_SERIES_KEYS, "stroke_scale")
CALIBRATED_POLAR_SERIES_KEYS = (*POLAR_SERIES_KEYS, "event_span")
ROW_POSITION_SERIES_KEYS = (*LINKED_SERIES_KEYS, "row_x_start", "marker_geometry", "signed_fill")
MISSING_ROWS_SERIES_KEYS = (
    *LINKED_SERIES_KEYS,
    "connection",
    "missing_rows",
    "marker_geometry",
    "dash_stroke",
    "y2",
)
BAR_VOLUME_KEYS = (
    "y_column",
    "cell_grid",
    "height_colors",
    "width_fraction",
    "width_source",
    "stack_by",
    "depth_axis",
    "face_shading",
    "face_inset",
    "shape",
    "shape_source",
)
BAR_VOLUME_STYLE_KEYS = (
    "facecolor",
    "edgecolor",
    "linewidth",
    "alpha",
    "hatch",
    "visible",
    "label",
)
BAR_VOLUME_SERIES_KEYS = (*LINKED_SERIES_KEYS, "bar_volume", "baseline_column")
BAR_PLANE_KEYS = (
    "axes",
    "position",
    "width_fraction",
    "width_source",
    "shape",
    "shape_source",
    "depth_width",
    "face_inset",
    "face_shading",
)
BAR_PLANE_SERIES_KEYS = (*LINKED_SERIES_KEYS, "bar_plane")
HEIGHT_SURFACE_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "grid",
    "height_surface",
    "image_spec",
    "cbar_node",
)
HEIGHT_SURFACE_KEYS = ("walls",)
COLUMN_TOP_SERIES_KEYS = (*LINKED_SERIES_KEYS, "bar_anchor", "connection")
COLUMN_TOP_ANCHOR_KEYS = ("series", "color")
LINE_ALPHA_STYLE_KEYS = ("alpha", "linewidth")
EVENT_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "marker_geometry",
    "event_span",
    "style_sources",
)
EVENT_SPAN_KEYS = ("axis", "length", "baseline", "end_column", "head_pt", "filled_head")
BAND_GRADIENT_KEYS = ("vector", "end_color", "blend")
PIE_SECTORS_KEYS = (
    "radius",
    "hole_fraction",
    "ring_gap",
    "min_label_percent",
    "start_angle",
    "sweep_angle",
    "color_by_row",
    "clockwise",
    "colors",
    "labels",
    "subcategories",
    "sector_order",
    "global_categories",
    "sibling_lightness",
    "continue_final_ramp",
    "scale",
    "ring_labels",
)
_SECTOR_LABEL = ("fontsize", "fontfamily", "rows", "line_box")
CENTERED_SECTOR_LABEL_KEYS = (*_SECTOR_LABEL, "content", "radial_offset", "bold")
SECTOR_LABEL_KEYS = (*_SECTOR_LABEL, "distance", "decimals")
PIE_SERIES_KEYS = (*BASE_SERIES_KEYS, "pie", "cbar_node")
SECTOR_PEN_KEYS = ("edgecolor", "linewidth")
RING_LABELS_KEYS = (
    "content",
    "decimals",
    "fontsize",
    "bold",
    "rows",
    "fontfamily",
    "radial_offset",
)
HORIZONTAL_BAR_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "orientation",
    "bar_gradient",
    "fill_scale",
    "baseline_column",
    "grouped_intervals",
)
GROUPED_INTERVAL_BARS_KEYS = (
    "gap_fraction",
    "colors",
    "labels_visible",
    "group_column",
    "row_label_colors",
    "row_labels_visible",
)
FLOATING_BAR_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "orientation",
    "baseline_column",
    "bar_volume",
    "grouped_intervals",
)
RADAR_SERIES_KEYS = (*LINKED_SERIES_KEYS, "region")
RADAR_POLYGON_KEYS = ("shape",)
RADIAL_BAR_SERIES_KEYS = (*BASE_SERIES_KEYS, "radial_bars")
RADIAL_BAR_GROUPS_KEYS = ("group_column", "gap_fraction", "colors")
TERNARY_SCATTER_KEYS = ("z", "x_vertex")
SAMPLE_MEANS_KEYS = ("columns", "marker_gap")
HISTOGRAM_NORMAL_KEYS = ("start", "step")
_HISTOGRAM = (*HISTOGRAM_NORMAL_KEYS, "bins", "baseline")
SAMPLE_HISTOGRAM_KEYS = (*_HISTOGRAM, "height")
GROUPED_HISTOGRAM_KEYS = (
    *_HISTOGRAM,
    "normalization",
    "group_column",
    "group_index",
    "group_count",
    "cache",
)
BOX_SUMMARY_SIZES = {"q1": 2, "q3": 2, "lower": 4, "upper": 4}
STORED_BOX_SUMMARY_SIZES = {
    "whiskers": 2,
    "quartiles": 3,
    "mean": 1,
    "extrema": 2,
    "percentiles": 2,
}
BOX_SUMMARY_KEYS = (*BOX_SUMMARY_SIZES, "median", "whisker_iqr", "quantile_method")
STORED_BOX_SUMMARY_KEYS = (*STORED_BOX_SUMMARY_SIZES, "positions", "calculation")
BOX_CALCULATION = {"quantiles": "averaged_inverted_cdf", "whiskers": "min_max"}
SAMPLE_MEANS_SERIES_KEYS = (*BASE_SERIES_KEYS, "sample_means")
PERCENTILE_GUIDE_SERIES_KEYS = (*BASE_SERIES_KEYS, "percentile_guide")
STORED_GROUP_COUNTS_KEYS = ("digest", "counts")
BOX_COMPONENT_KEYS = (
    "part",
    "width",
    "neck_fraction",
    "edge_width_ratio",
    "markers",
    "orientation",
    "cache",
    "binning",
    "width_samples",
    "whiskers",
)
STORED_BOX_COMPONENT_KEYS = ("digest", "values")
DOT_BINS_KEYS = ("start", "step", "height", "cache", "placement")
STORED_DOT_BINS_KEYS = ("digest", "peak", "occupied")
ROW_GROUPS_KEYS = (
    "column",
    "colors",
    "dashes",
    "symbols",
    "spokes",
    "profile_columns",
    "profile_axes",
    "marker_gap",
    "zorder",
)
GROUP_SPOKES_KEYS = ("center", "linewidth")
SCATTER_GROUP_STYLE_KEYS = (*ALPHA_STYLE_KEYS, "markersize")
LINE_GROUP_STYLE_KEYS = (*LINE_ALPHA_STYLE_KEYS, "markersize")
SCATTER_SYMBOLS_KEYS = ("markers", "fixed_shape", "sequence_length")
PROFILE_SYMBOLS_KEYS = ("markers", "fixed_shape", "legend_marker_only")
LINE_SYMBOLS_KEYS = ("markers", "gap", "legend_gap")
ROW_GROUP_SERIES_KEYS = (*LINKED_SERIES_KEYS, "row_groups")
SYMBOL_SOURCES_KEYS = ("marker", "markersize")
BRIDGE_SERIES_KEYS = (*BASE_SERIES_KEYS, "bridge")
BRIDGE_KEYS = ("subtotal_rows", "colors", "group_column", "panel_header")
PANEL_HEADER_KEYS = ("label", "fontsize", "fontfamily", "color", "fill", "weight", "style")
SIGNED_FILLS_KEYS = ("positive", "negative")
BUBBLE_SIZE_GUIDE_KEYS = (
    "rect",
    "values",
    "range_count",
    "fontsize",
    "fontfamily",
    "visible",
    "stepped_leader",
)
LINKS_KEYS = (
    "node_keys",
    "source",
    "target",
    "markers",
    "page_unit_pt",
    "curvature",
    "transparency_percent",
)
VECTORS_KEYS = ("direction", "magnitude", "factor", "head_length_pt", "head_angle", "page_unit_pt")
BAR_FILL_SCALE_KEYS = (*PALETTE_KEYS, "column")
ERROR_SYMBOL_SERIES_KEYS = (
    *LINKED_SERIES_KEYS,
    "missing_rows",
    "marker_geometry",
    "connection",
    "dash_stroke",
)
# Row positions can host measured markers, but an error anchor uses the original X column.
MARKER_GEOMETRY_SERIES_KEYS = (*ERROR_SYMBOL_SERIES_KEYS, "row_x_start")
ERROR_ANCHOR_KEYS = ("symbol", "color", "band_fill")
ANCHORED_ERROR_SERIES_KEYS = (*LINKED_SERIES_KEYS, "yerr", "error_anchor")
BAR_ANCHOR_KEYS = ("series", "color", "order", "marker_edge", "gaps", "markers", "stem_profiles")
GAP_ANCHOR_KEYS = ("series", "gaps")
ANCHORED_COLUMN_SERIES_KEYS = (*BASE_SERIES_KEYS, "anchored_stack")
ANCHORED_STACK_KEYS = ("anchor_y", "members", "width_fraction", "height_fraction", "normalize")
ANCHORED_COLUMN_STYLE_KEYS = (
    "facecolor",
    "edgecolor",
    "color",
    "linewidth",
    "alpha",
    "visible",
    "label",
)
INDEXED_COLUMN_STACK_KEYS = ("group", "span", "span_steps", "x_mode", "paint_order")
VIOLIN_KEYS = ("shape", "side", "position", "width", "sample_bandwidth_sd")
PREDICTION_ELLIPSES_KEYS = ("shape", "source", "level", "tint")
POLYGON_KEYS = ("shape",)
CENTERED_REGION_KEYS = ("shape", "radius_x", "radius_y", "center_series")
PREDICTION_STYLE_KEYS = ("linewidth", "fill_opacity")

# Axis links and legend entries
CURVE_INK_KEYS = ("left", "right", "ylabel")
SPINE_FILL_LINK_KEYS = ("series", "shade")
Y_STACK_KEYS = ("group_starts", "gap_fraction")
AXIS_TITLE_SOURCE_KEYS = ("series", "fallback")
ENGINE_KEYS = ("matplotlib", "numpy", "tavotto")
LEGEND_ROW_PADDING_KEYS = ("clear", "painted")
WORKSHEET_LEGEND_CAPTION_KEYS = ("column", "include_unit", "prefer_comment", "comment_separator")

# Closed string values of individual fields. The web validator reads the same
# tuples from the generated contract; a value added here reaches both sides.
NUMBER_FORMAT_MODE_VALUES = ("auto", "fixed", "significant")
DASH_CAPSTYLE_VALUES = ("butt", "round", "projecting")
GRID_LINESTYLE_VALUES = ("-", "--", ":", "-.")
PROJECTED_GRID_FACE_VALUES = ("floor", "side", "opposite", "sections")
STROKED_MARKER_SHAPE_VALUES = ("+", "x", "asterisk", "_", "|")
MARKER_INTERIOR_VALUES = ("open", "cross", "dot")
SIMPLE_MARKER_SHAPE_VALUES = ("s", "o", "^", "v", "D")
INTERIOR_MARKER_SHAPE_VALUES = ("s", "o", "^", "v", "D", "*", "<", ">", "h", "p")
FILLED_MARKER_SHAPE_VALUES = ("s", "o", "^", "v", "D", "*", "<", ">", "h", "p")
SQUARE_CELL_FILL_VALUES = ("none", "scale")
SQUARE_LABEL_ANCHOR_VALUES = ("center", "right")
FONT_WEIGHT_VALUES = ("normal", "bold")
FONT_STYLE_VALUES = ("normal", "italic")
MINUS_SIGN_VALUES = ("-", "−")
SCALE_TITLE_SIDE_VALUES = ("bottom",)
SCALE_EDGE_DIRECTION_VALUES = ("none", "in", "out", "inout")
COLORBAR_EXTEND_VALUES = ("neither", "min", "max", "both")
CELL_TRIANGLE_VALUES = ("lower", "upper")
Y_AXIS_SIDE_VALUES = ("right",)
SPATIAL_TITLE_AXIS_VALUES = ("x", "y", "z")
SPATIAL_TITLE_ORIENTATION_VALUES = ("axis_plane", "screen")
CAMERA_SIDE_VALUES = ("front", "back")
WORKSHEET_HEADER_VALUES = ("label", "unit", "comment", "parameter")
GRID_PLANE_VALUES = ("xy", "yz", "xz")
Z_GRID_FACE_VALUES = ("xz", "yz")
FLOOR_PLANE_VALUES = ("xy",)
FLOOR_X_LABELS_VALUES = ("numeric", "worksheet")
FLOOR_SIDE_CONTENT_VALUES = ("none", "line", "labels", "both")
FLOOR_GRID_VALUES = ("x", "z")
CAMERA_GROUP_SOURCE_VALUES = ("comment", "unit", "label")
AXIS_EDGE_LINE_VALUES = ("both", "line")
AXIS_EDGE_PARTNER_VALUES = ("none", "line")
TICK_LABEL_ANCHOR_VALUES = ("auto",)
ARROW_SPACE_VALUES = ("data", "figure", "axes")
COMPONENT_LAYOUT_VALUES = ("cyclic",)
LOG_LABEL_FROM_VALUES = ("lower", "upper")
TITLE_ALIGN_HA_VALUES = ("left", "center", "right")
TITLE_ALIGN_VA_VALUES = ("top", "center", "bottom")
MIRRORED_PEN_SOURCE_VALUES = ("near", "far")
TICK_LEVEL_VALUES = ("major", "minor")
TICK_DIMENSION_VALUES = ("x", "y")
TICK_MARK_DIRECTION_VALUES = ("in", "out", "inout")
SPINE_SIDE_VALUES = ("left", "right", "top", "bottom")
POLAR_RING_UNITS_VALUES = ("percent", "radius")
FONT_CELL_EDGE_VALUES = ("top", "bottom")
TEXT_ANCHOR_SPACE_VALUES = ("axes",)
TRANSLATED_DIMENSION_VALUES = ("x", "y")
MISSING_ROWS_VALUES = ("break", "connect", "close")
DEPTH_AXIS_VALUES = ("secondary",)
STACK_BY_VALUES = ("comment", "all")
BAR_PLANE_AXES_VALUES = ("xy", "xz")
SERIES_ORIENTATION_VALUES = ("horizontal",)
BAR_ANCHOR_ORDER_VALUES = ("x",)
STACK_X_MODE_VALUES = ("row", "data")
STACK_PAINT_ORDER_VALUES = ("row",)
EVENT_SPAN_AXIS_VALUES = ("x", "y")
SECTOR_LABEL_CONTENT_VALUES = ("category", "category_value")
TERNARY_VERTEX_VALUES = ("left", "right")
BOX_CACHED_PART_VALUES = (
    "mean",
    "percentile_interval",
    "sd_interval",
    "body",
    "median",
    "lower",
    "upper",
)
BOX_MARKER_PART_VALUES = ("mean", "inner_outliers", "extreme_outliers", "binned_points")
BOX_WIDTH_PART_VALUES = ("body", "median", "low_cap", "high_cap")
DOT_BIN_PLACEMENT_VALUES = ("sample",)
BOX_WHISKERS_VALUES = ("min_max",)
BOX_ORIENTATION_VALUES = ("horizontal",)
QUANTILE_METHOD_VALUES = ("averaged_inverted_cdf",)
SPOKE_CENTER_VALUES = ("mean",)
SCATTER_DENSITY_VALUES = ("simplex_kde",)
ERROR_DIRECTION_VALUES = ("both", "plus", "minus")
REGION_SHAPE_VALUES = (
    "rectangle",
    "ellipse",
    "polygon",
    "polygon_exterior",
    "prediction_ellipses",
    "half_violin",
)
VIOLIN_SIDE_VALUES = ("left", "right", "bottom", "top")
LEGEND_ANCHOR_VALUES = ("upper left", "upper right", "lower left", "lower right")
LEGEND_COLUMN_LAYOUT_VALUES = ("tabs", "stacked")
LEGEND_LABEL_METRICS_VALUES = ("typographic",)
LEGEND_SAMPLE_VALUES = ("none", "colormap")
