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
    # fallback_fontfamilies：来源里正文族缺字时接手的族（照记来源名，1–8 个，须同时有 default_fontfamily）。
    "fallback_fontfamilies",
    # math_layout：上下标与 \mathit / \mathbf 段按图表自己的规则排，不用 mathtext 的。
    # script_size 是上下标相对字号的倍数，script_shift 是基线上下移多少倍字号。可缺省：
    # script_sizes 是来源实测的 [[正文字号, 上下标字号], …]（磅，至多 16 组），正文字号命中就用
    # 实测值，否则按 script_size；legend_shift 是带上下标的图例行里示意抬 / 压几倍基线移动量；
    # subscript_shift 是下标单独的下移量（缺省同 script_shift），paired_subscript_shift 是同一
    # 字符旁另有上标时的下移量（缺省同 subscript_shift）；单独下标随字符与字体另有 0.01–0.02 倍
    # 字号的出入，在核对容差内，不细分。upright_greek 为真时小写希腊字母直立（缺省斜体）。
    "math_layout",
    "long_minus",
    "line_step",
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
    # series_order：系列 id 分组，由下到上；同组一起移动，组内按系列先后画（如一个箱线图的各部件）。
    "series_order",
    # data_visible：false 时隐藏本轴全部数据图元，轴、位置与图例项保留；缺省为 true。
    "data_visible",
    "collapse_hidden_columns",
    "hidden_scales",
    "rotation",
    # rect：数据框 [x, y, 宽, 高]，场景单位、y 向下。xlim / ylim：轴单位的范围（类别轴为槽位号；极
    # 坐标 x 固定 [0, 2π]、y 为半径），两端不同，通常升序，反向用 invert_*（降序加 true 会互相抵消）。
    # xscale / yscale：linear 或 log（log 范围须为正）。
    "rect",
    "xlim",
    "ylim",
    "xscale",
    "yscale",
    # log_nonpositive（只取 mask）：对数轴上的零和负值不画，连线在该处断开；缺省按画图库默认。
    "log_nonpositive",
    "invert_x",
    "invert_y",
    "xlabel",
    "ylabel",
    "kind",
    "categories",
    # category_column：文本列，按首次出现顺序给类别槽位 1..n，各系列按行值就位；与 categories 互斥。
    "category_column",
    "y_category_column",
    # gridlines：按 x/y/z 与 major/minor 分组的网格笔，未列出的组用绘图默认。grid_dash_stroke /
    # reference_dash_stroke：网格线与 identity/mean 参考线的虚线段长；缺省用绘图库虚线（后者须有
    # identity_line 或 mean_lines）。
    # data_on_top（只取 true）：数据画在框线之上；未开 clip_data 时，记号中心全在范围内的线和散点
    # 整枚画出、不裁剪。clip_data：保留按数据框裁剪。grid_on_top：网格线压在数据之上、框线之下（仅
    # 非三元、非极坐标、非投影且无 spatial_major_grid 的轴生效）。
    "gridlines",
    "grid_dash_stroke",
    "data_on_top",
    # labels_over_data（只取 true）：刻度文字画在数据之上。
    "labels_over_data",
    "clip_data",
    "grid_on_top",
    "reference_dash_stroke",
    # polar：kind 为 polar 时必有，出现哪些键决定六种形式之一（见下方各极坐标键组）。
    "polar",
    "inner_angular_axis",
    "tick_marks",
    "tick_label_spines",
    "spine_fill_links",
    # curve_inks：左右框线或 Y 标题在用户改色前借用某系列的线色。mirrored_tick_labels：在对侧（上/
    # 右）重复主刻度文字。mirrored_axis_pens：对边两条框线共用颜色与宽度，改一条两条都变，未单独设
    # 色的刻度随 source 边。
    # secondary_ticks：上/右边缘在同一批刻度位置上另设样式与标签（仅线性数值轴，不与同向
    # mirrored_tick_labels 并用）。
    # right_y_of：本轴与更早的某轴共用 X，自己的 Y 放右侧（rect、xlim、xscale、invert_x、kind、
    # categories、category_column 须一致，框线由宿主画，每个宿主至多一个）。
    "curve_inks",
    "mirrored_tick_labels",
    "mirrored_axis_pens",
    "secondary_ticks",
    "right_y_of",
    # bar_frame / line_frame：柱、以及线/散点/边界带是否裁到数据框、是否画在框线之上；缺省用绘图默
    # 认。
    # x_axis_at_y_min / y_axis_at_x_min：垂直方向范围两端各一条轴线笔，另一方向反向时随之换到对侧
    # 屏幕边。
    # tick_label_pad：主刻度文字离轴距离，磅数或按臂长的对象；模型有 tick_label_arms 时在未旋转的
    # 平面轴上替换对象形式（纯数字不受影响）。y_axis_side：right 时独立轴的 Y 刻度与标题放右侧，不
    # 与 right_y_of 并用。x_axis_side：top 时 X 刻度与标题放上方，标题须写明 alignment；R 的
    # scale_x(position="top") 同样用它。
    # axis_paint：框线连同刻度线的先后。与 right_y_of 的那根轴都写了它时，两侧一起排：line_frame.above_axes
    # 为 true 的一侧，框线垫在左右两侧全部数据之下，否则压在全部数据之上；同一层里左侧先画。
    "bar_frame",
    "line_frame",
    "clipped_spines",
    "axis_paint",
    "grid_x_over_y",
    "x_axis_at_y_min",
    "y_axis_at_x_min",
    "tick_label_pad",
    "tick_label_shift",
    "tick_label_baseline",
    "y_axis_side",
    "x_axis_side",
    # linear_ticks：线性刻度的区间上限策略；主步长本身为 1 个数据单位，除非覆盖项给了 major_step。
    "linear_ticks",
    "component_layout",
    "direction_arrows",
    # named_ticks：在常规刻度之外追加带文字的刻度。hidden_bound_labels：恰在范围 lower/upper 端的
    # 刻度文字留空。
    # zero_lines：x 在 y=0（有 y_stack 时在各基线）用上下框线笔画横线，y 在 x=0 用左右框线笔画竖线；
    # 框线隐藏则不画。
    "named_ticks",
    # fixed_ticks：逐轴列出全部主刻度及其文字和次刻度位置，以原数据值表示。
    "fixed_ticks",
    "hidden_bound_labels",
    "zero_lines",
    "hidden_axis_lines",
    "identity_line",
    "power_guides",
    # bound_guides：贴数据框四边的可单独编辑线（分面时逐面画），与数据值无关。
    "bound_guides",
    "decimal_exponents",
    # tick_divisors：刻度文字显示“值/除数”，数据与范围不变；top/right 作用于 secondary_ticks 的边。
    "tick_divisors",
    "decimal_digits",
    "calendar_ticks",
    "date_tick_unit_pt",
    "log_ticks",
    # minor_tick_length_ratio / secondary_…：次刻度臂长相对主臂长的倍数（前者主边，后者上/右边且须
    # 有 secondary_ticks），改主臂长时联动，直接改次臂长则脱开。
    # tick_label_table：X 轴下两行标签（位置 1..n）。row_tick_labels：按整数位置 1..n 给标签（列名、
    # 字符串/列引用表、数字格式对象，null 为留空）。tick_columns：主刻度位置取自数值列或序号。
    "minor_tick_length_ratio",
    "tick_geometry",
    "secondary_minor_tick_length_ratio",
    "tick_label_table",
    "row_tick_labels",
    "tick_columns",
    "axis_label_links",
    "axis_label_sources",
    "xlabel_tick_clearance",
    # left_ylabel_layout：左 Y 标题放在最宽刻度文字之外（按臂长的间隙加 offset_pt），可带字体；不
    # 与 right_ylabel_layout 并用，只用于旋转 90 度的标题。top_xlabel_layout：上刻度文字之上的页面
    # 文字作轴标题，仅配合 secondary_ticks.x。
    "left_ylabel_layout",
    "right_ylabel_layout",
    # spatial_titles：三维相机视图的 1-6 个轴标题（需 depth_projection.camera）。band_end_labels：
    # 三维填充带末端的名称。spatial_major_grid：三维视图各主网格共用一支笔，与 gridlines 互斥。
    "spatial_titles",
    "band_end_labels",
    "spatial_major_grid",
    "top_xlabel_layout",
    "frame_stroke",
    "x_spans",
    "background",
    # mean_lines：按方向画所列数值列合并观测的均值线（x 为竖线，y 为横线）。mean_markers：各样本列
    # 均值处的记号。
    "mean_lines",
    "mean_markers",
    "y_stack",
    # depth_projection：增加第三根轴；无 camera 时是沿 offset 的斜投影，有 camera 时是三维相机视图。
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
    # y2：带的另一条边界列（仅带）。to_axis_floor：带不给第二列，填到当前 y 下限。row_x_start：各
    # 行放在从此整数起的连续位置（需 x 轴 row_tick_labels）。missing_rows：空串格 break 断开、
    # connect 连接观测点、close（仅线）每段闭合。
    "y2",
    "to_axis_floor",
    "row_x_start",
    "skip_missing",
    "missing_rows",
    # boundary_series：两条线系列，其 y_stack 位移分别加到堆叠带的上 (y)、下 (y2) 边。
    # baseline_column：逐行柱起点，此时 y（横向为 x）是终点值而非长度。radial_bars /
    # grouped_intervals：分组极坐标柱 / 分组横向区间柱。
    "boundary_series",
    "orientation",
    "bar_gradient",
    "baseline_column",
    "radial_bars",
    "grouped_intervals",
    # line_cap：实线的端头（虚线看 dash_stroke.capstyle），缺省为画图库默认。
    # 每个区间一行。center 仅指主线所在位置，不代表均值。low、high 为两端，
    # cap 是数据单位的端帽全宽。竖向 x、y 分别复用 center、high 两列，横向互换。
    "interval",
    # dash_stroke：替换线型的段长与端帽。chord：弦图设置，x、y 是每条连接两端的类别。y_offset：整
    # 条线上移（数据单位，仅线，不用于 y_stack 轴）。yerr：非负误差列（y 单位，逐行对齐）。grid：
    # 图像系列用的 dataset.grids id（代替 x、y）。
    "dash_stroke",
    "line_cap",
    "line_join",
    # above_frame（布尔，仅线）：这条线画在框线之上 / 之下，缺省跟随坐标区的 line_frame.above_axes。
    "above_frame",
    "separate_strokes",
    # connection：点之间怎么连，缺省直线。step_after 先横后竖（拐角在后一点的 x 处），step_before
    # 先竖后横，step_middle 在两点正中竖起；其余是各种平滑曲线。
    "connection",
    "event_span",
    "region",
    "pie",
    "chord",
    "y_offset",
    # yerr_minus：往下（横向误差棒为往左）的半长列，此时 yerr 只管往上；两列里空串格表示这一侧不画，
    # 0 仍画端帽。不与 style.error_direction 同用。仅误差棒。
    "yerr",
    "yerr_minus",
    "grid",
    # cbar_node：旧色条的场景节点，重画的色条替换它（需 colorbar_rect）。image_spec：分箱色阶与单
    # 元布局（默认首行在下，不含 style 的 cmap/vmin/vmax）。raster_extent [左,右,下,上]：连续图像
    # （首行在上，用 cmap/vmin/vmax），关掉框与刻度、无色条。
    # height_surface：矩阵画成三维曲面（须是相机轴上唯一系列）。band_gradient：带面改为到另一色的
    # 线性渐变。
    "cbar_node",
    "image_spec",
    "raster_extent",
    "height_surface",
    "band_gradient",
    # indexed_stack：同组柱堆叠（负值向下）、异组并排，空高度不画。anchored_stack：以 (x,
    # anchor_y) 为中心的小堆叠柱，尺寸按坐标框分数。error_anchor：误差棒挂到同轴同 x、y 的记号系列
    # 并随其编辑。width_column：逐柱厚度（竖柱用 x 单位，横柱用 y 单位，<=0 不画）。
    # fill_scale：按数据列给各柱分箱色。
    "indexed_stack",
    "anchored_stack",
    "bar_anchor",
    "error_anchor",
    "ternary",
    "style_sources",
    "width_column",
    "fill_scale",
    "stroke_scale",
    # contour_scale：散点 x/y 插值填充等高线的值列与色阶（等高系列必有且仅它用）。
    # interval_scale_source：深度投影上，本线或落地带沿用更早系列的 stroke_scale。signed_fill：非
    # 负与负柱分色。bridge：瀑布（累计）柱。square_cells：方格散点。marker_geometry：逐形状的记号
    # 尺寸、偏移与笔宽比（style.marker 须在列表内）。
    "contour_scale",
    "interval_scale_source",
    "point_scale",
    "signed_fill",
    "bridge",
    "square_cells",
    "marker_geometry",
    # 同层相邻的散点系列仍各自可编辑。group 指首个系列，rows 给每个点从零起的绘制次序。
    "row_order",
    "row_groups",
    "box_summary",
    "stored_box_summary",
    "sample_histogram",
    # histogram_normal：以样本均值、标准差的正态曲线代替样本点，峰高对齐 start/step 分箱的最高密度
    # （带则填到零）。percentile_guide：样本列该分位（0-100）处的贯穿竖线（x、y 同列）。
    # quartile_box：箱线图的一个部件，由 y 观测计算（缓存摘要匹配时用缓存）。sample_means：折线每
    # 点为一列样本的均值。
    "histogram_normal",
    "percentile_guide",
    "notched_box",
    "quartile_box",
    "sample_means",
    "style",
    # reference_line：贯穿当前坐标范围的直线，{x}、{y} 或 {slope, intercept}，端点画图时才定。列里只存
    # 这个值（x、y 同列），斜线依次存斜率与截距。
    "reference_line",
)
DATASET_KEYS = ("columns", "grids")
BINDING_KEYS = ("model_rev", "scene_digest", "entries", "legend")
ENTRY_KEYS = ("object", "node")
#: 绑定可选 ``legend`` 合同的闭式字段集（N4）：图例区域 ↔ 模型系列的显式关系。
#: 放 binding 不放 model——它是「场景区域 ↔ 模型对象」关系，与 binding 本职同构；
#: ``panel_identity`` 已把 binding digest 算进面板身份，图例关系变化自动产生新版本。
# 图例各键。长度除另说明外以图例字号的倍数计，rect 为场景单位。
# axes：承载图例的坐标轴；缺省按条目引用的系列归属推断（不引用系列时用主坐标轴，跨多个轴时挂到整图）。
# handle_height：示意框高（0-10）。row_padding：{clear, painted} 两组 [左,上,右,下] 内缩（0-10），
# painted 用于框线或底色可见时。两者任一存在时，带 anchor 的图例不再按 frame_outset 内缩图例盒。
# frame_outset（0-10）有三种效果：条目全带 member 时只把画出的框右、下两边收到该留白；否则向外扩框；
# 另在带 anchor 且无上述两键时让框角（而非文字）落在锚点上。
# follow_visibility：系列隐藏时收起其行，全部隐藏则整个图例隐藏。frame_over_keys：仅描边的框画在示
# 意之上。
# label_metrics：按字体的排版升部/降部留行高。column_layout：tabs 为逐列向下填、按制表位对齐、标题
# 独占一行；stacked 为名称写在示意下方。
# sample_ink（0-1]：矩形示意高占示意框的比例。row_offset：[名称相对示意右移, 各行下移]（0-1）。
# sample_box：[示意水平平移（-1..1）, 水平拉伸（0-3], 矩形高（0-3], 矩形上移（-1..1，可缺省）]，给出时
# 矩形不再用 sample_ink。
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
    "title_align",
    "title_gap",
    "key_background",
    "plot_align",
    "sample_ink",
    "row_offset",
    "sample_box",
)
# plot_align [0, 1]：页面文字让位、绘图区变高变矮时图例按什么比例跟着走——0 贴绘图区上端，
# 0.5 居中（缺省），1 贴下端。
# title_align / title_gap：图例标题的对齐与到首行的间距；key_background：示意框底色。
LEGEND_KEY_BACKGROUND_KEYS = ("color", "inset", "rise")
# label：条目文字，也是 worksheet_label 取不到列名时的兜底（带 comment_separator 时不兜底）；仅当
# 有 series 或 sample 时可为空。sample：none 只占位（不许带 series），colormap 画图像系列的色标条；
# contour 画等高线系列的三个同心椭圆，由外到内取色表的首、中、尾；
# 缺省用系列自身的画法。
# when_hidden：锚在本条柱系列上的折线（bar_anchor.series），这些柱全部隐藏时改用它作示意。
LEGEND_ITEM_KEYS = (
    "index",
    "sample",
    "series",
    "overlay",  # 按绘制顺序叠加的同轴折线、散点或竖直误差棒系列 id。普通柱色块上只叠散点。
    "label",
    "member",
    "group_label",
    "when_hidden",
    "worksheet_label",
    # 示意记号的大小（磅），只用于跟随系列的条目：max 是上限（系列记号改小，示意跟着小），
    # marker_size 是固定值（不随系列大小变）。两者不同时给。
    "marker_size_max",
    "marker_size",
    # 误差示意的竖棒高度（图例字号的倍数，缺省 0.8，0.2–3）；只用于叠有误差棒系列的条目。
    "overlay_height",
    # 误差示意端帽的全宽上限（磅，0–1000 不含 0）：系列帽更宽时示意按此画；缺省不限。
    "overlay_cap_max",
)
OVERLAY_HEIGHT_RANGE = (0.2, 3.0)
OVERLAY_CAP_LIMIT = 1000.0
# levels：分箱边界（严格递增，比 colors 多一个，末界归末箱）。under/over：越界色或 none，缺省不画。
# palette：色图名，仅当它能原样复现 colors/under/over 时使用。
PALETTE_KEYS = ("levels", "colors", "under", "over", "palette")
XY_KEYS = ("x", "y")
XYZ_KEYS = (*XY_KEYS, "z")
TICK_DIVISOR_KEYS = (*XY_KEYS, "top", "right")
VERTICAL_SIDES_KEYS = ("left", "right")
HORIZONTAL_SIDES_KEYS = ("bottom", "top")
SIDES_KEYS = (*VERTICAL_SIDES_KEYS, *HORIZONTAL_SIDES_KEYS)
BASE_SERIES_KEYS = ("kind", "id", "axes", "node", "x", "y", "style")
INTERVAL_KEYS = ("center", "low", "high", "cap")
INTERVAL_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "interval",
    "orientation",
    "dash_stroke",
    "line_cap",
    "line_join",
)
INTERVAL_STYLE_KEYS = ("color", "linewidth", "linestyle", "alpha", "alpha_steps", "label")

# Common fields, scales and labels
# 从 column 的表头取一段题注：没有列名时用 fallback；include_unit 追加括号单位；prefer_comment 优
# 先用注释首行。
CAPTION_FIELD_KEYS = ("column", "fallback", "include_unit", "prefer_comment")
DASH_STROKE_KEYS = ("patterns", "capstyle")
# patterns：各线型交替的线段/间隙长，以笔宽倍数计，未列出的线型保持原样。unit_pt（0.001-72，可缺省）：
# 笔宽与段端取整到该磅数网格。
PAGE_DASH_STROKE_KEYS = (*DASH_STROKE_KEYS, "unit_pt")
# from_far_end：网格虚线从线的另一端起笔（缺省竖线从上端、横线从左端；置真后从下端、右端）。
GRID_DASH_STROKE_KEYS = (*PAGE_DASH_STROKE_KEYS, "from_far_end")
TICK_GROUP_KEYS = ("x_major", "x_minor", "y_major", "y_minor")
PROJECTED_GRID_KEYS = (*TICK_GROUP_KEYS, "z_major")
DEPTH_TICK_GROUP_KEYS = (*PROJECTED_GRID_KEYS, "z_minor")
DASH_STYLES_KEYS = ("--", ":", "-.")
# 网格与参考线的笔；color 为 RGB，linewidth 单位磅（>=0）。
GRID_PEN_KEYS = ("visible", "color", "linestyle", "linewidth")
# 三维落地填充带远端的名称，共用样式：fontsize 磅（再乘 marker_scale 与透视），offset_em 沿投影
# x/y 的字号倍数，color 为 RGB 或 auto（取各条 ink_series 的线色），white_out 垫白底（并让近处带名
# 盖住远处的）。
BAND_END_LABELS_KEYS = ("items", "fontsize", "offset_em", "color", "bold", "white_out")
# series_end：所标的落地填充系列；ink_series：供色的线系列，当且仅当组颜色为 auto 时出现。
BAND_END_LABEL_KEYS = ("series_end", "text", "visible", "ink_series")
# faces：主网格投到 floor、side（x 向后墙）、opposite（近墙）、sections（当且仅当有截面）。depth：
# 深度刻度线也画。depth_color：网格色被编辑前深度线用色。dash_stroke：在场景空间施加虚线，随投影缩
# 短。
GRID_PROJECTION_KEYS = ("faces", "depth", "depth_color", "dash_stroke")
# colorbar_rect [左, 上, 宽, 高]（场景单位）与 colorbar_title（可空串）同时出现，缺省不画色条。
# colorbar_ticks：要标注的 levels 递增子集，缺省约六段加末界。colorbar_extend 缺省 both。
# colorbar_decimal_places（0-15）与 colorbar_significant_digits（1-15）互斥；trim_zeros 只配前者。
# 有效数字时默认负号为 U+2212。colorbar_named_ticks：[{value, label}]，在色阶范围内任意数值处的刻度
# 与照写的文字，不必落在分色边界上；独占刻度，不与上面几项并用。
# colorbar_minor_ticks：没有文字的短刻度，values 递增且在色阶范围内，length 磅；笔与所在边的刻度相同，
# 需 colorbar_style.edges。level_spacing（可缺省，只取 log）：对数色阶，边界须全为正；改色阶范围时各
# 边界按比例（而不是按差值）挪。色条每段等长，所以边界等比时刻度自然落在对数位置。
COLORBAR_MINOR_TICKS_KEYS = ("values", "length")
LEVEL_SPACING_VALUES = ("log",)
COLOR_SCALE_KEYS = (
    *PALETTE_KEYS,
    "level_spacing",
    "colorbar_minor_ticks",
    "colorbar_rect",
    "colorbar_ticks",
    "colorbar_named_ticks",
    "colorbar_title",
    "colorbar_style",
    "colorbar_extend",
    "colorbar_decimal_places",
    "colorbar_trim_zeros",
    "colorbar_significant_digits",
)
# horizontal_endcap_pt：横向色条两端三角的磅长（小于半宽）；有它即横向，需 colorbar_extend、刻度恰
# 为首末边界、无 edges。
_SCALE_WITH_ENDCAP = (*COLOR_SCALE_KEYS, "horizontal_endcap_pt")
# extent [x0,x1,y0,y1]：首行在 y0；普通网格为单元外缘，有 contour_axes 时为首末采样点；扇区图 x 为
# [0.5, 列数+0.5]、y 为半径范围。missing_color：缺失/遮蔽格填色。masked_value：等于它的格按缺失画。
# colorbar_tick_count：含两端的等分刻度数（不与 colorbar_ticks 并用）。
# cell_groups：分组单元布局，格子画成独立多边形（受系列描边控制），刻度在格心。cell_gaps：[x, y]
# 总格缝占网格宽、高的分数。contour_axes [xs, ys]：采样坐标，有它时画填充等高线。
# exact_cells（可缺省，只取 true）：格子边按 extent 精确落位，不先对齐到整磅的像素；不与
# cell_groups、cell_gaps、contour_axes 同用。
IMAGE_SPEC_KEYS = (
    *_SCALE_WITH_ENDCAP,
    "extent",
    "missing_color",
    "masked_value",
    "colorbar_tick_count",
    "cell_groups",
    "cell_gaps",
    "contour_axes",
    "contours",
    "exact_cells",
)
# contours（可缺省，需 contour_axes）：等高线切在 levels 这些高度上，与色阶 levels（连续色阶、色条）分开。
# filled：高度间填色，取该段下界在色阶里的颜色，最低一条以下不填。line：等高线描边，width 磅；color
# 缺省 = 各线取自己高度在色阶里的颜色；linestyle 缺省实线，虚线段长另由 dash_stroke 给（线宽的倍数，
# 同普通线条），不给时用画图库默认。filled 与 line 至少有一个。缺 contours 时按色阶 levels 切、只填色。
# labels（可缺省，需 line）：写在等高线上的数值，线在文字处断开。texts 与 levels 逐条对应；at 每处
# [第几条 level, x, y, 角度, 前断口, 后断口]：x、y 为文字中心的数据坐标，角度逆时针（度，按页面）；
# 断口从文字中心正上或正下方（按文字朝向）碰到线的那点量起，沿线往文字开头、结尾各断开多少磅。
# color 缺省 = 各处取所在等高线的颜色；bold 缺省为否。来源自动摆放的标注也按摆好的位置写在这里。
CONTOURS_KEYS = ("levels", "filled", "line", "labels")
CONTOUR_LABELS_KEYS = ("texts", "at", "fontsize", "color", "bold")
CONTOUR_LINE_KEYS = ("width", "color", "linestyle", "dash_stroke")
# column：给颜色值的数值列（stroke/point 色阶同用；线段取起点行的值）。
CONTOUR_SCALE_KEYS = (*_SCALE_WITH_ENDCAP, "column")
# vectors：每行在 (x, y) 画一支箭头而非着色线。links：按节点、起点、终点列在伴随圆点系列间画加权边。
STROKE_SCALE_KEYS = (*CONTOUR_SCALE_KEYS, "vectors", "links")
# size_key：气泡大小图例。category_color（只取 true）：按类别列首现顺序配色，该列须为分类极坐标的
# y；此时 edgecolor、edgewidth（0-100 磅，计入直径）必填，其余情形禁止。diameter_step（仅密度散点）：
# 改大小时吸附的直径步长（磅）。float32_diameter_unit：改大小时按该单位的单精度倍数取值。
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
# width / height / offset_x / offset_y 以记号大小为单位（offset_y 向上为正，必填；offset_x 缺省 0）。
# stroke_width：描线形记号笔宽占记号大小（0-1]，min_stroke：其磅值下限（<=1）。interior：线记号的
# 空心、加叉或加点。无 interior 而带 stroke_width 的 * 画成八条射线。stem_bounds：锚定误差臂起点的
# [下, 上] 偏移，代替轮廓范围。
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
    # outline：记号的实际轮廓。子路径列表，点在 [-1, 1] 内，落点 = (x*width/2 + offset_x,
    # y*height/2 + offset_y)，按原样画、不按外框拉伸。首尾相同是闭合轮廓（按面色、边色画），
    # 否则是一段笔画（恰两点，按边线画）。至多 16 条、共 64 点。
    "outline",
    # 仅 marker_geometry 可指定原生描边的端帽、转角，线宽仍由系列的记号边宽控制。
    "stroke_cap",
    "stroke_join",
)
# x / y：每行连接的源、目标节点文本列；节点序为 x 首现序，两侧节点集须相同且每对须有双向两行。
# chord 系列须独占线性轴，框隐藏。
CHORD_SERIES_KEYS = ("id", "node", "axes", "kind", "x", "y", "chord")
# weight：非负列，该行连接在源端的宽度（自连忽略）。color_column 经 scale 取色，一对节点取首行（无
# 色条）。colors：节点弧色，按节点序循环。radius：外圈半径 / 坐标框最大内切圆（<=10）。thickness：
# 环厚占半径（0-1）。
# start_angle：首节点起点（自正上顺时针，度）。gap_angle：每个节点之后的间隔（度），总间隔为它乘节
# 点数。tick_step：权重单位，小于总量 1/40 时改用约 1/30 的整步长。
# label_fontsize / tick_fontsize：节点名与刻度/合计字号（磅），也决定离环距离。edgewidth：连接描边
# （磅，同连接色）。link_alpha 只乘填充不乘描边；node_alpha 为节点弧不透明度。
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
# width_x：边长（X 数据单位，随当前范围）。unit_pt：显示边长取整网格。edgewidth 磅，含在边长内。
# fill：none 空心或 scale 按色阶；fill 为 scale 或文字色为 contrast 时须给 scale。
SQUARE_CELLS_KEYS = ("width_x", "unit_pt", "edgecolor", "edgewidth", "fill", "scale", "label")
# square_cells：把线性数值散点逐行画成数据尺寸的方格加可选文字，系列 style 只可设 alpha。cbar_node：
# 被本色阶替换的旧色条节点，需 scale.colorbar_rect。
SQUARE_CELL_SERIES_KEYS = (*BASE_SERIES_KEYS, "cbar_node", "square_cells")
ALPHA_STYLE_KEYS = ("alpha",)
# column：按行的文字（可短于 X，空串不画）。anchor：center 居中于点，right 从方格右边缘起。
# offset_pt [dx, dy]：基线偏移（磅，上正）。color 可为 contrast（按该行色阶色取黑白）。
SQUARE_LABEL_KEYS = (
    "column",
    "anchor",
    "offset_pt",
    "fontsize",
    "fontfamily",
    "fontweight",
    "color",
)
# column：着色数值列，空串与超出行数视为缺失，用 missing_color。
SQUARE_PALETTE_KEYS = (
    *PALETTE_KEYS,
    "column",
    "missing_color",
    "colorbar_extend",
    "colorbar_rect",
    "colorbar_title",
    "colorbar_ticks",
    "colorbar_named_ticks",
    "colorbar_decimal_places",
    "colorbar_style",
)
# 逐扇区覆盖标签策略。color 给出后不再随配色变化；visible 压过 min_label_percent（空扇区仍隐藏）；
# fontfamily 会补上回退字体。
SECTOR_LABEL_STYLE_KEYS = ("text", "fontsize", "color", "visible", "bold", "italic", "fontfamily")
# title：给出时关闭自动标题摆放，按 gap 放在色带外。label_cell：按当前字号推导色带厚度、文字间隙与
# 端帽尺寸，覆盖 colorbar_rect 对应维。layer_anchor：按分数贴在所属坐标轴上随其移动（显式改位置优
# 先）。
# minus_sign：仅配合小数位或有效数字。label_pad：色带到文字（磅），有 label_cell 时重算。edges：两
# 条长边各自的刻度与文字，bottom/top 形式即横向色条。label_shift_em [右, 上]：刻度文字再挪多少，
# 单位为字号。
COLOUR_SCALE_STYLE_KEYS = (
    "label_fontfamily",
    "label_cell",
    "layer_anchor",
    "title",
    "minus_sign",
    "label_pad",
    "label_shift_em",
    "outline_color",
    "outline_visible",
    "outline_width",
    "edges",
)
# unit_pt：字号与派生尺寸的取整步长；em_scale：字号先在细这么多倍的网格上取整。top_pt：横条顶边的
# 页面 y 基准（当且仅当端帽非零时必填）。left_tick_scale：左刻度外伸长度换算成色带前留白。
# include_leading：字格高含内部行距（缺省 true）。center_end_labels：横条两端值按整个字格居中。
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
# x / y：色带左、上边在坐标轴内的分数（y 自顶向下）。width：仅横条有。height：色带高；横条且标题在
# 上时是色带顶到刻度线底的跨度。unit_pt：位置取整步长。
COLOUR_SCALE_ATTACHMENT_KEYS = ("x", "y", "width", "height", "unit_pt")
# gap：色带与标题字格间距（磅）；side：bottom 放下方，right / left 竖排在该侧、对准色带中点（仅竖色条、不与
# cell 并用），缺省上方；cell：用取整网格与偏移代替字体自身
# 度量。
COLOUR_SCALE_TITLE_KEYS = ("fontfamily", "fontsize", "color", "gap", "side", "cell")
# unit_pt / em_scale：标题字号与摆放的取整；offset [dx, dy]：字格高的倍数，dy 向下为正。
COLOUR_SCALE_TITLE_CELL_KEYS = ("unit_pt", "em_scale", "offset")
# cap（可缺省）：刻度线的线端。labels：本边是否带刻度文字；width 线与刻度宽（磅）；length 刻度记号长（磅，inout 为总长）。
COLOUR_SCALE_EDGE_KEYS = ("visible", "labels", "direction", "color", "width", "length", "cap")
# x / y：每列、行的组值（列表或列 id），相邻同值成组。gap_fraction：组间总缝占网格宽的分数，纵向取
# 同样屏幕长度。label_columns：格心刻度文字列。triangle：只留下三角或上三角（方阵）。
# value_label_decimals：在格内写值（黑白按对比，去尾零，不与 grid.labels 并用）。value_label_size
# 缺省为短边 0.36。edge_segments：各边单独平头描边。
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
# shape [行, 列]（行主序），extent [x0,x1,y0,y1] 外缘，scale 按终值取色，depth_fraction 柱深占 y
# 格距（缺省 1）。manual_bins 只记录计数的分箱来源，不参与绘制。
MATRIX_COLUMN_GRID_KEYS = ("shape", "extent", "scale", "manual_bins", "depth_fraction")
BINNING_AXIS_KEYS = ("column", "start", "step")

# Axes, projections and ticks
# axis：x/y/z。sides：标题所在棱在另两维的位置（front/back 或 0-1）。fontsize 磅，透视下随屏幕朝向
# 标题缩放；rotation 度。offset_em：[离轴, 沿轴] 字号倍数。
# orientation（需 spatial_ticks）：axis_plane 或 screen 字形，按实测刻度文字让位，此时不用
# tick_gap / tick_fontsize；缺省为正立文字，tick_gap（磅）给间距，该轴由 spatial_ticks.edges 标数
# 时改按实测；tick_fontsize 用于估计文字宽。
# worksheet_label（带兜底的表头引用）代替 text；否则 column + header（注释只取首行）取标题，取空回
# 落到 text。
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
# limits（升序）/ step：第三轴范围与主刻度间隔（至多 1000 段）。offset（仅无相机）：[dx, dy] 坐标
# 框分数，上限面与坐标框重合，下限面平移 (-dx,-dy)。source：给系列深度的表头字段，无相机时必填且超
# 出 limits 的系列不画。
# edges：两条斜深度轴。grid_planes：画网格的面，缺省 x/y 网格在背面、深度网格在 xz 与 yz。
# floor_fill：斜底面色。labels_in_plane（只取 true）：深度文字错切进底面。plane_titles：页面文字
# id → [dx, dy]（图幅分数，y 向下，锚点到中心）。
# camera：三维相机，有它时不许 offset/edges/grid_planes/floor_fill。secondary_z：第二高度轴（需
# camera.axis_edges），供 depth_axis 为 secondary 的柱体。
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
    # basis：3x3，x、y、深度各一行；有 view 时是旋转前的场景向量（可含错切），无 view 时直接是屏幕
    # 右、屏幕上、朝眼分量。anchor：数据盒中心在坐标框内的分数（左下起）。extent：投影单位下的宽高，
    # 等比缩放装进坐标框。
    "basis",
    "anchor",
    "extent",
    # planes（必填，可空）：水平截面，前后分隔数据。floor：底面色或 none。palette + group_source：
    # 按该表头字段分组给曲线配色，组值一变从头轮换。view：旋转 basis 的视角。perspective：缺省为正
    # 交。
    "planes",
    "floor",
    "palette",
    "group_source",
    "view",
    "perspective",
    # clip_volume：三轴各 [低, 高]（轴量程分数）的数据裁剪盒。clip_margin（与 basis 同一单位，向外）
    # 与 marker_scale（三维记号与带名称大小系数，缺省 1）都须有 clip_volume。depth_labels：false 时
    # 不写深度数字。front_ticks：{length, clearance} 磅，双纵轴正面刻度长与文字间隙（次刻度减半），
    # 须 depth_labels 为 false。axis_edges：x、y、深度各自所在的棱（另两维取 front/back；仅配
    # spatial_ticks.edges 时第二个可为 0/1）。z_grid_faces：画高度网格的背面，有它时其余深度盒棱不
    # 画。floor_axes：把轴钉在底面棱上，代替 axis_edges。base_xy_axes（只取 true）：只画底面 x、y
    # 轴。二者与 spatial_ticks 配套。spatial_ticks：投影轴的刻度与文字，缺省时数字平写在盒旁。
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
    # floor_plane：xy 时 floor 填后侧 x-y 面而非底面。back_planes：带自身网格的后侧填充面，代替底
    # 面（需 axis_edges）。side_wall（只取 true）：描出未填充的 x 向后墙，与 back_planes 互斥。
    # light：三维柱体与高度曲面的方向光，缺省不打光。
    "floor_plane",
    "back_planes",
    "side_wall",
    "light",
)
# 各后侧面的填充：#RRGGBBAA 或 none。
CAMERA_BACKPLANES_KEYS = ("xy", "xz", "yz")
# direction：指向光源的单位向量，视图坐标（屏幕右、上、朝眼）。rgb：三通道光强 0-1。
DIRECTIONAL_LIGHT_KEYS = ("direction", "rgb")
# x / z：底面两条 x 棱（低、高深度）与两条深度棱（低、高 x）各显示 none/line/labels/both。x_labels：
# x 文字取数值还是工作表（覆盖 spatial_ticks.labels）。grid：底面网格方向。headers：深度位置 1..n
# 的名称。frame：floor 为 none 时仍描边。
FIXED_FLOOR_AXES_KEYS = ("x", "z", "x_labels", "grid", "headers", "frame")
# 深度位置名取 column 的表头标签，没有时用 fallback。
DEPTH_LABEL_KEYS = ("column", "fallback")
# length：单臂长（磅），inward、outward 都开时总长加倍；朝外还把文字推远。labels：numeric、
# worksheet、auto_numeric（需 axis_edges，精度随间隔）或 degrees_minutes（仅 base_xy_axes，且此时
# 只另可用 numeric）。
# marks_in_plane / labels_in_plane：刻度线、文字是否躺在轴平面内（否则按屏幕朝向）。edges：x、y、
# 深度各 [主边 both/line, 对边 none/line]，至少一轴 both。minor：缺省无次刻度样式（有 back_planes
# 时次臂取主臂一半）。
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
# length：单臂磅数；depth_count：深度轴每个主区间的次刻度数。
MINOR_TICKS_KEYS = ("length", "inward", "outward", "depth_count")
# distance：眼到盒中心距离（与 extent、basis 同一投影单位）。clip [near, far]：该眼距范围外的几何
# 不画。
PERSPECTIVE_CAMERA_KEYS = ("distance", "clip")
# 角度单位为度：elev ±90，azim、roll ±180。
ORTHOGRAPHIC_VIEW_KEYS = ("elev", "azim", "roll")
# value（深度数据单位）与 fraction（量程分数）二选一；color 为面色，none 只画网格。
CAMERA_PLANE_KEYS = ("value", "fraction", "color")
# sides：在 x、y 上所贴的面（front/back），配 spatial_ticks 时恰有一个 front。minor_count 覆盖
# minor.depth_count，需 spatial_ticks.minor。
SECONDARY_DEPTH_AXIS_KEYS = ("limits", "step", "sides", "minor_count")
# near：左上那条斜轴，文字在其左；far：右下那条，文字在其右。
DEPTH_EDGES_KEYS = ("near", "far")
# linewidth、length（水平刻度长）单位磅；label_size 为 0 不写文字。label_shift_em [右, 上]：给出时
# 改按基线摆放。
DEPTH_EDGE_KEYS = (
    "visible",
    "color",
    "linewidth",
    "length",
    "label_size",
    "label_color",
    "label_shift_em",
)
# clip_to_frame：裁到数据框；above_axes：画在框线之上。trim_to_limits（可缺省，只取 true）：裁法改为
# 先按坐标范围切几何、再按全线宽描边（记号与散点按中心取舍），要求 clip_to_frame 为 true；只认不带
# 误差、填充带等附属几何的线、散点与柱（箱线图的须、帽、中位线与离群点也算）。
# 单独的误差棒系列随 bar_frame：须从点往两头各切各的，帽按中心取舍。等高线 contours.line
# 随 line_frame 一样切，填色照旧裁到数据框。
PLOT_FRAME_KEYS = ("clip_to_frame", "above_axes", "trim_to_limits")
# 能按 trim_to_limits 画的系列：只有自己的几何；connection 只许阶梯三种。
TRIMMED_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "point_scale",
    "cbar_node",
    "reference_line",
    "above_frame",
    "dash_stroke",
    "line_cap",
    "marker_geometry",
    "orientation",
    "missing_rows",
    "baseline_column",
    "connection",
    "style_sources",
    "quartile_box",
    "notched_box",
)
TITLE_CLEARANCE_KEYS = ("outward", "inward", "offset_pt")
ALIGNED_TITLE_CLEARANCE_KEYS = (
    *TITLE_CLEARANCE_KEYS,
    "fontfamily",
    "tick_fontfamily",
    "arm_gap_pt",
    "lift_em",
    "offset_share",
    "alignment",
)
# outward / inward：刻度朝外（或双向）/ 朝内时，文字间隙相对主刻度臂长的倍数；隐藏的刻度按朝内（按
# 臂长摆字且连框线一起隐藏时仍按存着的朝向）。anchor（仅 x，'auto'）：按旋转角决定文字挂点。
TICK_LABEL_CLEARANCE_KEYS = ("outward", "inward", "anchor")
# dx / align：斜排文字挂点相对刻度的水平偏移与挂哪一端。
TICK_BASELINE_KEYS = ("x", "dx", "align")
# lower / upper：数据范围下端与上端的轴线笔。
ANCHORED_AXIS_KEYS = ("lower", "upper")
# linewidth 单位磅；labels 缺省时不改该边主刻度数字的显隐。
AXIS_PEN_KEYS = ("visible", "linewidth", "color", "labels")
# value：数据坐标位置（本轴内唯一）；label：代替数字显示的文字。
NAMED_TICK_KEYS = ("value", "label")
# auto_when_rescaled（布尔）：只在范围与刻度方式还是文件里那样时用这组刻度，改过就自动取。
FIXED_TICK_KEYS = ("major", "minor", "auto_when_rescaled")
DIRECTION_ARROW_KEYS = ("start", "end", "head_pt", "pen", "tick_axis", "space", "dash_stroke")
# 可见范围超过 max_intervals（2-1000）个主步长时改用自动刻度；minor_count：每个主区间的次刻度数。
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
# low < high 为断开区间。near_arm_pt / far_arm_pt：下（左）、上（右）框线上断轴记号半长，缺省用主
# 刻度臂长。
LINEAR_BREAK_KEYS = ("low", "high", "near_arm_pt", "far_arm_pt")
# linear_region [阈值, 跨度]：阈值以下绕零转为线性段，占 span 个数量级的轴长。linear_break：线性
# 显示时从轴上挖掉的区间（需 switchable，且须严格落在范围内才生效）。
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
# source：共享墨色取 near（下/左）还是 far（上/右）边。tick_widths：线宽跟随该框线（直到被编辑）的
# 刻度级别。
MIRRORED_PEN_KEYS = ("source", "tick_widths")
# 对侧边主/次刻度方向 in/out/inout，null 为不画；两键都必填。
SECONDARY_TICK_MARKS_KEYS = ("major", "minor")
# near / far：下（x、z）或左（y）边、上或右边是否画。width 缺省主刻度 0.8 磅。length 为整根长度（
# inout 含两臂），缺省主刻度 3.5 磅；次刻度组不能同时给 length 与 minor_tick_length_ratio。color
# 可为 'spine'（跟随该侧框线，仅单侧有刻度的平面 x/y）。
# cap：刻度线的线端形状。
TICK_MARKS_KEYS = ("near", "far", "direction", "width", "length", "color", "cap")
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
# 径向柱图的内圈角轴，仅配合 bar_inner_ratio；没有它时整个框隐藏。units 为 radius 时 position 是半
# 径数据值；percent 时是相对半径下限的量程百分比，正值朝圆心。linewidth 单位磅。
INNER_ANGULAR_AXIS_KEYS = ("units", "position", "color", "linewidth", "visible")
# polar 的形式按键依次判定：angle_scale、bar_inner_ratio、sector_column、angular_category、
# spoke_column，否则为等间隔。
# xlim 必须恰为 [0, 2π]；ylim 为半径数据范围，除雷达、分类、扇区矩阵外须从 0 起。tick_label_spines
# 在极坐标上仅雷达标尺可用。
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
# angle_scale：数据角度到圆周的映射，系列 x 用其单位，负半径画在反向射线上。angular_ticks：角刻度
# 与画出的角范围 0..end，缺省时整个框隐藏。radial_grid：无半径文字的同心弧，需 angular_ticks 与
# gridlines。
CALIBRATED_POLAR_AXES_KEYS = ("angle_scale", "angular_ticks", "radial_grid")
# step：弧间隔（半径单位），得 1-10 段时采用，否则自动。count 给出时覆盖 step：0 无弧，1 只次弧，2
# 无内部主弧，3-10 取 end/(count-1) 附近的 1/2/5 整数，更大走自动。minor_count：主弧之间次弧数。
RADIAL_GRID_KEYS = ("step", "minor_count", "count")
# period：一整圈的数据单位；zero_deg：数据 0 的方向（自正 x 逆时针，度，[0,360)）；clockwise：角度
# 顺时针增加。
ANGULAR_SCALE_KEYS = ("period", "zero_deg", "clockwise")
# end：末角（小于 period），扇区、外弧、网格都裁到 0..end。step：间隔（数据单位），区间数不在
# 1..max_intervals 时改用 automatic_step。count：覆盖 step；0 无文字，1 只标 0，2 两端，其余为
# end/(count-1) 取两位有效数字，超限用 automatic_step。
# 文字偏移 = mark_offset×刻度长 − inset_em×字号。label_background：文字底色；有 rim 时还使角度文字
# 画到数据之上。rim 缺省时只有文字。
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
# 外弧及其刻度。major/minor：in/out/inout/null；minor_count：相邻主角之间的次刻度数。length_scale
# 只放大画出的刻度长，文字让位仍按名义长度。outside_label_offset：主刻度朝外时文字另加的偏移（刻度
# 长倍数）。minor_ratio：次/主长度比（0-1]，编辑时联动。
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
# 中心孔半径 / 数据半径量程（0-1），孔在半径下限之内；与 CATEGORICAL 的 inner_ratio 换算相同。该形
# 式不画刻度与框。
RADIAL_BAR_AXES_KEYS = ("bar_inner_ratio",)
# sector_column：各扇区名（对应矩阵列），自正上顺时针、错开半格；半径轴无刻度。rim_color：外圈与扇
# 区刻度色，宽取 tick_marks.x_major.width。
MATRIX_POLAR_AXES_KEYS = ("sector_column", "rim_color")
# length：主刻度长（磅），次刻度减半、位于类别中间；major/minor 为 in/out/inout/null。
CATEGORY_RIM_KEYS = ("visible", "color", "linewidth", "length", "major", "minor")
# angular_category（系列 x）自正上顺时针占 angular_period（2-360）个槽；radial_category（系列 y）
# 按首现顺序取半径 1..n。inner_ratio：中心孔/半径量程。radial_step：主环间隔（整数>=1），次环居中。
# category_rim：文件自带的外圈，有它时左半圆文字转正、按基线居中且不留刻度间距。layer_scale 不参与绘制，
# 只看键在不在（决定重放方式）。
CATEGORICAL_POLAR_KEYS = (
    "angular_category",
    "radial_category",
    "angular_period",
    "inner_ratio",
    "radial_step",
    "layer_scale",
    "category_rim",
)
# spoke_column：辐名，自正上顺时针。radial_step：环间隔，视图含 1-10 段时保持；0 表示自动，仅
# rulers 时允许。label_angle_deg：半径文字方向（自正 x 逆时针），有 rulers 时须为 90。rulers：外圈
# 加竖直半径标尺。
RADAR_KEYS = ("spoke_column", "radial_step", "label_angle_deg", "rulers")
# length_scale：画出的刻度长系数，也影响文字字号取整从而移动文字。unit_pt：字号取整单位。inward /
# outward：刻度不朝外/朝外时的文字间隙（刻度长倍数）。x_offset_em [沿圆周顺时针, 离圆]、
# y_offset_em [沿标尺向上, 向左离开]，单位字号。
POLAR_RULERS_KEYS = ("length_scale", "unit_pt", "inward", "outward", "x_offset_em", "y_offset_em")
# angular_step_deg：辐与角度文字间隔（从 0 起）。radial_intervals：视图内半径区间目标数（1-100），
# 外端总有文字。angular_rim：外圈刻度。label_box：按文字框摆放角度与半径文字，同时把半径文字画到数
# 据之上、最外一个再外移。
POLAR_INTERVALS_KEYS = (
    "angular_step_deg",
    "radial_intervals",
    "label_angle_deg",
    "angular_rim",
    "label_box",
)
# 圆周到角度文字框、半径轴到半径文字框的距离（磅，0-200）。
POLAR_LABEL_BOX_KEYS = ("angle_gap", "radial_gap")
# length：主刻度单臂长（磅），inout 加倍、次刻度减半；minor_count：相邻辐线间次刻度数，密到分不开
# 时全部省略。
INTERVAL_RIM_KEYS = ("color", "linewidth", "length", "minor_count", "major", "minor")

# Page objects and worksheet references
MATH_LAYOUT_KEYS = (
    "script_size",
    "script_shift",
    "script_sizes",
    "legend_shift",
    "subscript_shift",
    "paired_subscript_shift",
    "upright_greek",
)
LEGEND_SHIFT_KEYS = ("up", "down")
TEXT_RUN_KEYS = ("text", "weight", "style", "family", "color", "scale", "underline")
# follows_ticks（x 或 y，须有 data_anchor）：字号与颜色跟着那根轴的刻度文字，自己改过的照自己的。
# 用于 ×10ⁿ 这类属于刻度的文字。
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
    "follows_ticks",
    "band",
)
# 页面文字独占上 / 下页边的一条高度，绘图区随它让位。条带高 = em×字号 + (行数-1)×line_step×字号
# （清空的文字仍占一行），首行基线在条带上沿下 baseline_em×字号；页边的固定留白不随文字改，故不记。
# 两个常数按打开时的字体和字重量得：改字体或字重后不再适用（来源脚本目前只写得回文字、字号和颜色）。
PAGE_BAND_KEYS = ("edge", "em", "baseline_em")
PAGE_BAND_EDGE_VALUES = ("top", "bottom")
FONT_CELL_ANCHOR_KEYS = ("axes", "x", "y")
BASE_TICK_CLEARANCE_KEYS = ("axes", "unit_pt")
WORKSHEET_VALUE_LABEL_KEYS = ("column", "row", "number_format")
WORKSHEET_VALUE_FORMAT_KEYS = ("mode", "digits")
# series + row（从 0 起）：横向或径向柱的数值标签并随柱定位。end_label_column：改显示该列文字并放
# 柱远端。number_format 缺省至多 15 位有效数字。at_end：放远端且 auto 色取柱面色。x_max_factor：x
# 放在 x 上限乘该系数处。page_unit_pt：判断零长柱时的页面网格步长（决定端标签朝向）。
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
# text 是页面文字 id；fontfamily 同时作用于上刻度文字。inward / outward：上刻度朝内或隐藏 / 朝外时
# 的间隙（臂长倍数）。
TOP_X_TITLE_KEYS = ("text", "fontfamily", "inward", "outward")
TRANSLATED_RANGE_KEYS = ("parent", "child", "dimension", "offset")
RANGE_VIEW_KEYS = ("overview", "span", "detail", "date_caption", "resize_label")
RANGE_PRESET_LABEL_KEYS = ("id", "text")
# parameter：列名、单位、注释之外的附加表头值；depth_projection.source 可指它作曲线的深度（须为纯
# 数字）。
# result：这一列是计算结果，不能由原始数据重算。
COLUMN_METADATA_KEYS = ("label", "unit", "comment", "parameter", "result")
# 各均值记号共用一套样式。markersize 为含边的外径（磅）；edge_width_ratio（边宽/尺寸，随尺寸保持比
# 例）与 markeredgewidth（磅）二选一。markeredgecolor 可为 auto（跟随样本带的描边）；
# markerfacecolor 可为 none。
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
# x：数据坐标；column 的均值定 y；edge_series：所属带系列，给自动边色与绘制次序。cache 仅在 digest
# 仍匹配时代替重算。
MEAN_MARKER_KEYS = ("x", "column", "edge_series", "cache")
# digest：算出 value 时该列数值的 SHA-256。
CACHED_MEAN_KEYS = ("value", "digest")
# x_start/x_end：左、右边；y_start/y_end：下、上边的网格笔。
AXIS_BOUNDARY_GUIDES_KEYS = ("x_start", "x_end", "y_start", "y_end")
POWER_GUIDE_KEYS = ("factor", "exponent", "pen", "caption", "caption_x")
IDENTITY_LINE_KEYS = ("color", "linestyle", "linewidth")
# columns：合并观测的数值列，重复列计两次；linewidth 单位磅。
MEAN_LINE_KEYS = ("columns", "color", "linewidth", "linestyle")
# labels：内行名称；columns：与之一一对应、决定位置数。外行为固定 text，或 prefix + 该列非空个数 +
# suffix。padding_em：标签表额外间距（字号倍数，缺省 0）。
TICK_LABEL_TABLE_KEYS = ("labels", "columns", "text", "prefix", "suffix", "padding_em")
# 以数值列按 mode（auto/fixed/significant）与 digits 格式化作行标签。
NUMERIC_WORKSHEET_TICK_LABELS_KEYS = ("column", "mode", "digits")
# column 与 ordinal_count（1..n，n<=1024）二选一。include_min：视图下端也放刻度。unlabelled_step：
# 首末之外按此间距续无文字主刻度（要求 include_min 为 false）。
TICK_COLUMN_KEYS = ("column", "ordinal_count", "include_min", "unlabelled_step")
COLUMN_VIEW_KEYS = ("column", "start")
# values：矩形矩阵（null 为缺格），给 encoding 时每行一个 base64 串。labels：同形状的格心文字。
# encoding：float32le/float64le，NaN 为缺失。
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
# style_sources：样式属性 → 供值的更早系列 id，编辑保持联动；同一属性不能又在 style 里给。
LINKED_SERIES_KEYS = (*BASE_SERIES_KEYS, "style_sources")
# stroke_scale：深度投影里按曲线自身 y 值分段着色（column 须等于 y），并封到底面。
PROJECTED_CURVE_KEYS = (
    *LINKED_SERIES_KEYS,
    "y2",
    "to_axis_floor",
    "stroke_scale",
    "interval_scale_source",
    "cbar_node",
)
# skip_missing（只取 true，需相机）：x 或 y 为空的行先丢掉。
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
    "line_cap",
    "line_join",
    "separate_strokes",
    "y2",
)
# 柱的缺行（missing_rows: break）：缺的是柱高，那一行仍占一根柱的位置与编号，只是不画；有
# baseline_column 时起点在同一行也空着。
MISSING_BAR_SERIES_KEYS = (*BASE_SERIES_KEYS, "orientation", "missing_rows", "baseline_column")
# y_column：第二个底面坐标（文本按首现编号）。cell_grid：y 值按行主序矩阵看待，格心定位、按终值取
# 色。height_colors：沿高度色带（按最高柱缩放，首色换成系列面色）。
# width_fraction（相对最小位置间距，并排组共分）与 width_source（沿用更早系列的底面宽与并排分组）
# 二选一。stack_by：同底面系列全部堆叠（all）或按列注释堆叠、组间并排（comment）。depth_axis：
# secondary 按第二深度轴量高。
# face_shading：x、y、高三对面的 [低侧, 高侧] 亮度系数，缺省 1。face_inset（0-1，与 basis 同一单位）：
# 各实体内缩留缝。shape 缺省 box；shape_source 取 width_source 系列的形状（须同 id，与 shape 互斥）。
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
# bar_volume：每行一根三维柱（需相机），x 与 y_column 定位置、y 是深度轴上的终值。baseline_column：
# 起值列，缺省自深度下限。
BAR_VOLUME_SERIES_KEYS = (*LINKED_SERIES_KEYS, "bar_volume", "baseline_column")
# axes：xy（y 沿 y、深度固定）或 xz（y 沿深度、y 固定）；position 为固定坐标。width_fraction（相对
# 相邻 x 最小步长）与 width_source 二选一。
# shape / shape_source：有则画成实体（shape 仅 xy，shape_source 取更早实体系列）。depth_width：实
# 体深度向厚度，缺省方底。face_inset / face_shading 仅实体，含义同 BAR_VOLUME_KEYS。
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
    "key_edge",
)
# key_edge（仅实体）：实体本身不描边时，图例色块仍要用的框色。
# bar_plane：柱画在三维盒内的一个坐标平面上。
BAR_PLANE_SERIES_KEYS = (*LINKED_SERIES_KEYS, "bar_plane")
# height_surface：图像网格画成曲面，高为格值、在格心采样，需带 view 的相机。
HEIGHT_SURFACE_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "grid",
    "height_surface",
    "image_spec",
    "cbar_node",
)
# walls：落到底面的两种填色（色或 none）：先首末行两侧，后首末列两侧。
HEIGHT_SURFACE_KEYS = ("walls",)
COLUMN_TOP_SERIES_KEYS = (*LINKED_SERIES_KEYS, "bar_anchor", "connection")
# series：所连的实体平面柱系列；color 为 face 时线色随柱面色。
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
# radius：外半径 / 坐标框最大内切圆。hole_fraction：中心孔占 radius [0,1)。ring_gap：环距占环宽（
# >=-1），外半径不变；min_label_percent：占比更低的环标签隐藏（行覆盖可显示，不影响 labels）；两者
# 仅 subcategories 时可用。
# start_angle（自正 x 逆时针，度）、sweep_angle（缺省 360）、clockwise。colors 与 scale 二选一：
# colors 按最内层扇区循环，color_by_row（单环）改按首数据行取色；scale 按扇区各行权重均值填色（需
# subcategories）。
# subcategories（1-15 列）：逐层外环细分。sibling_lightness：每个外环一个亮度步（240 级 HLS），乘
# 以在父扇区内的序号加到父色。continue_final_ramp：整环末扇区即使换父也继续计序。
# sector_order：每列按组首行排兄弟扇区，未列的排后。global_categories：这些列在各父扇区下用同一排
# 列顺序（sector_order 所列行在先，再按首现）。labels（仅单环）与 ring_labels（分层时内到外每环一
# 项或 null）。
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
# fontsize 磅。fontfamily：依次尝试的 1-16 个族（ring_labels 是单个字符串）。rows：按扇区首数据行
# 号覆盖，null 去掉该标签。line_box [上伸, 下伸, 行距]（字号倍数）：固定未旋转标签的行盒。
_SECTOR_LABEL = ("fontsize", "fontfamily", "rows", "line_box")
# content 为 category：环内写类别，黑白按对比。radial_offset：离环中线的环宽倍数，向外为正。
CENTERED_SECTOR_LABEL_KEYS = (*_SECTOR_LABEL, "content", "radial_offset", "bold")
# distance：离圆心的 radius 倍数（0-10）。decimals：百分数小数位（去尾零）。
SECTOR_LABEL_KEYS = (*_SECTOR_LABEL, "distance", "decimals")
# pie：扇区布局，x 为类别、y 为非负权重；须独占线性轴，框隐藏。
PIE_SERIES_KEYS = (*BASE_SERIES_KEYS, "pie", "cbar_node")
# 扇区描边：edgecolor 缺省 none，linewidth 缺省 0 磅。
SECTOR_PEN_KEYS = ("edgecolor", "linewidth")
# content：category 或 category_value（追加扇区首行权重，decimals 位、去尾零）；沿圆周旋转。
# radial_offset 同上，缺省 0。
RING_LABELS_KEYS = (
    "content",
    "decimals",
    "fontsize",
    "bold",
    "rows",
    "fontfamily",
    "radial_offset",
)
# 横向误差棒：``yerr`` 列是沿 x 的半长，端帽仍以 pt 计。
HORIZONTAL_ERROR_SERIES_KEYS = (*BASE_SERIES_KEYS, "orientation", "yerr", "yerr_minus")
HORIZONTAL_BAR_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "orientation",
    "bar_gradient",
    "fill_scale",
    "baseline_column",
    "width_column",
    "grouped_intervals",
    "missing_rows",
)
# gap_fraction [0,1)：行向组中心收拢。colors / row_label_colors 按组首现顺序循环。group_column：y
# 为行类别时的组列；缺省时 y 即组名（与 baseline_column 互斥）。labels_visible /
# row_labels_visible：数值与行名标签的初始显隐。
GROUPED_INTERVAL_BARS_KEYS = (
    "gap_fraction",
    "colors",
    "labels_visible",
    "group_column",
    "row_label_colors",
    "row_labels_visible",
)
PLAIN_BAR_SERIES_KEYS = (*BASE_SERIES_KEYS, "orientation", "baseline_column", "width_column")
BAR_OVERLAY_POINT_KEYS = (*LINKED_SERIES_KEYS, "marker_geometry")
FLOATING_BAR_SERIES_KEYS = (
    *PLAIN_BAR_SERIES_KEYS,
    "bar_volume",
    "grouped_intervals",
    "missing_rows",
)
# region：闭合雷达多边形，x 为辐列，y 是各辐上的半径。
RADAR_SERIES_KEYS = (*LINKED_SERIES_KEYS, "region")
# shape 须为 radar_polygon。
RADAR_POLYGON_KEYS = ("shape",)
# radial_bars：当且仅当坐标轴有 bar_inner_ratio 时必填；行槽自正 x 逆时针。
RADIAL_BAR_SERIES_KEYS = (*BASE_SERIES_KEYS, "radial_bars")
# group_column：每柱的组名。gap_fraction [0,1)：同组连续段向中心压缩以留组间缝。colors 按组首现顺
# 序循环。
RADIAL_BAR_GROUPS_KEYS = ("group_column", "gap_fraction", "colors")
TERNARY_SCATTER_KEYS = ("z", "x_vertex")
# columns：逐 x 位置的样本列（首列为系列 y）。marker_gap：记号周围从连线中挖掉的半径（记号大小倍数，
# 0-2）。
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
REFERENCE_LINE_KEYS = ("x", "y", "slope", "intercept")
REFERENCE_LINE_SERIES_KEYS = (
    *BASE_SERIES_KEYS,
    "reference_line",
    "dash_stroke",
    "line_cap",
    "line_join",
    "above_frame",
)
STORED_GROUP_COUNTS_KEYS = ("digest", "counts")
# quantile_method：四分位数算法，缺省 averaged_inverted_cdf；hazen 在 (i-0.5)/n 之间线性插值（MATLAB
# boxchart 与 prctile 用它），只用于按分位数计算的部件。notch_iqr：缺口半高 = 该系数 × 四分位距 / √n
# ，缺省 1.58（R 的取法），MATLAB 与 Matplotlib 为 1.57。
# fill_extent：只取 notch，填色只涂缺口那一段（MATLAB 的画法），边框仍是整个箱子；缺省涂满。
BOX_COMPONENT_KEYS = (
    "fill_extent",
    "quantile_method",
    "notch_iqr",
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
# 须、帽与中位线可以带线端与虚线样式。
BOX_PEN_KEYS = ("line_cap", "dash_stroke")
STORED_BOX_COMPONENT_KEYS = ("digest", "values")
DOT_BINS_KEYS = ("start", "step", "height", "cache", "placement")
STORED_DOT_BINS_KEYS = ("digest", "peak", "occupied")
# column：组标签列（按首现排序；仅剖面线可省，每行一条）。colors / dashes（空表为实线）按组序循环。
# symbols：记号形状与留白，散点必填。spokes：从组均值点连到各观测。
# profile_columns：每行连成跨各 x 位置的线，首列为系列 y；profile_axes：各位置用的 y 轴（宿主或其
# 右轴）。marker_gap：剖面点周围留白（记号大小倍数）。zorder：组成员绘制层次。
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
# center 只有 mean；linewidth 单位磅。
GROUP_SPOKES_KEYS = ("center", "linewidth")
SCATTER_GROUP_STYLE_KEYS = (*ALPHA_STYLE_KEYS, "markersize")
LINE_GROUP_STYLE_KEYS = (*LINE_ALPHA_STYLE_KEYS, "markersize")
# fixed_shape：所有组用同一个记号形状，不按 markers 轮换。
SCATTER_SYMBOLS_KEYS = ("markers", "fixed_shape", "sequence_length")
# legend_marker_only：图例示意只画记号不画线。
PROFILE_SYMBOLS_KEYS = ("markers", "fixed_shape", "legend_marker_only")
# markers 按组序取用；gap / legend_gap：图中与图例示意线在记号周围留白（记号大小的倍数）。
LINE_SYMBOLS_KEYS = ("markers", "gap", "legend_gap")
# row_groups：一条线/散点系列按行组拆成不同样式的成员（剖面时一行一条线）。
ROW_GROUP_SERIES_KEYS = (*LINKED_SERIES_KEYS, "row_groups")
# 各为一个系列 id：剖面各组的记号形状 / 大小取自并跟随该系列。
SYMBOL_SOURCES_KEYS = ("marker", "markersize")
BRIDGE_SERIES_KEYS = (*BASE_SERIES_KEYS, "bridge")
# subtotal_rows：每个面板内从 1 起的行号（0 表示末行），该行从零起画自身值并重置累计。colors：升、
# 降、小计三色。group_column：分成并排面板、各自累计。panel_header：面板标题条，缺省无。
BRIDGE_KEYS = ("subtotal_rows", "colors", "group_column", "panel_header")
# label 缺省用组名；fontsize 磅（也定条高）；fill 条底色（边框取上框线）；weight / style 缺省
# normal。
PANEL_HEADER_KEYS = ("label", "fontsize", "fontfamily", "color", "fill", "weight", "style")
# positive：高 >=0 的柱色；negative：负柱色。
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
# column：决定各柱颜色的数值列。
BAR_FILL_SCALE_KEYS = (*PALETTE_KEYS, "column")
ERROR_SYMBOL_SERIES_KEYS = (
    *LINKED_SERIES_KEYS,
    "missing_rows",
    "marker_geometry",
    "connection",
    "dash_stroke",
    "line_cap",
    "line_join",
    "separate_strokes",
)
# Row positions can host measured markers, but an error anchor uses the original X column.
MARKER_GEOMETRY_SERIES_KEYS = (*ERROR_SYMBOL_SERIES_KEYS, "row_x_start", "row_order")
ROW_ORDER_SERIES_KEYS = (*LINKED_SERIES_KEYS, "marker_geometry", "row_order")
ROW_ORDER_KEYS = ("group", "rows")
# symbol：误差棒所跟随的线或散点系列。color：edge 取其记号边色（不给 style.color）。band_fill：误
# 差上下限连成带，RGB、0-100 的线色刷淡百分比或 none（只留限线）；给出时须 linestyle 为 none，且无
# capsize/cap_thickness/style_sources。
ERROR_ANCHOR_KEYS = ("symbol", "color", "band_fill")
ANCHORED_ERROR_SERIES_KEYS = (*LINKED_SERIES_KEYS, "yerr", "error_anchor")
# series：同轴同 x、y 的更早柱系列，用其柱顶代替点位。color：edge（误差棒）或 face（实体平面柱上的
# 线），此时不给 style.color。order：x 按水平位置排序后连线（仅线）。
# marker_edge：误差臂从该柱顶记号系列的边缘起。gaps：线只跨相邻柱端之间的空隙。markers：柱顶记号几
# 何，也定误差臂起点；stem_profiles 只给臂端不改形状，二者互斥。
BAR_ANCHOR_KEYS = ("series", "color", "order", "marker_edge", "gaps", "markers", "stem_profiles")
GAP_ANCHOR_KEYS = ("series", "gaps")
ANCHORED_COLUMN_SERIES_KEYS = (*BASE_SERIES_KEYS, "anchored_stack")
# anchor_y：小柱中心的 y 列。members：自下而上的堆叠列（系列 y 须在其中）。width_fraction /
# height_fraction：占坐标框宽、高（0-1]。normalize：各柱按比例撑满，否则相对最大行和。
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
# group：同名堆叠、异名并排。span（0-1]：一簇并排总宽，以行步长计（x_mode 为 data 时以平均 x 间距
# 计）。span_steps：编辑柱宽时吸附的每单位级数。x_mode：data 按 x 值、row 按行号；缺省按行号且 x
# 列作刻度文字。paint_order row：后行盖前行。
INDEXED_COLUMN_STACK_KEYS = ("group", "span", "span_steps", "x_mode", "paint_order")
VIOLIN_KEYS = ("shape", "side", "position", "width", "sample_bandwidth_sd")
PREDICTION_ELLIPSES_KEYS = ("shape", "source", "level", "tint")
POLYGON_KEYS = ("shape",)
CENTERED_REGION_KEYS = ("shape", "radius_x", "radius_y", "center_series")
PREDICTION_STYLE_KEYS = ("linewidth", "fill_opacity")

# Axis links and legend entries
# 各为一个系列 id：左框线、右框线、Y 标题借其线色。
CURVE_INK_KEYS = ("left", "right", "ylabel")
SPINE_FILL_LINK_KEYS = ("series", "shade")
Y_STACK_KEYS = ("group_starts", "gap_fraction")
AXIS_TITLE_SOURCE_KEYS = ("series", "fallback")
ENGINE_KEYS = ("matplotlib", "numpy", "tavotto")
LEGEND_ROW_PADDING_KEYS = ("clear", "painted")
# 从 column 的表头取条目文字。include_unit 追加括号单位；prefer_comment 用非空注释首行代替列名；
# comment_separator（至多 32 字符）改为“注释+分隔符+列名”，与前两项互斥且不回落到 label。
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
SCALE_TITLE_SIDE_VALUES = ("bottom", "right", "left")
SCALE_EDGE_DIRECTION_VALUES = ("none", "in", "out", "inout")
COLORBAR_EXTEND_VALUES = ("neither", "min", "max", "both")
CELL_TRIANGLE_VALUES = ("lower", "upper")
Y_AXIS_SIDE_VALUES = ("right",)
X_AXIS_SIDE_VALUES = ("top",)
# 这些都按底边摆 X 刻度文字，或自己在上方另画一排
BOTTOM_X_AXIS_KEYS = (
    "right_y_of",
    "depth_projection",
    "rotation",
    "tick_label_baseline",
    "tick_label_table",
    "date_tick_unit_pt",
    "top_xlabel_layout",
    "secondary_ticks",
    "mirrored_tick_labels",
)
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
#: 一条坐标轴线怎么画：哪一边、线端形状。
AXIS_PAINT_KEYS = ("side", "cap")
LINE_CAP_VALUES = ("butt", "round", "projecting")
STROKE_JOIN_VALUES = ("round", "miter", "bevel")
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
BOX_MARKER_PART_VALUES = (
    "mean",
    "outliers",
    "inner_outliers",
    "extreme_outliers",
    "binned_points",
)
BOX_QUANTILE_PART_VALUES = (
    "body",
    "median",
    "lower",
    "upper",
    "low_cap",
    "high_cap",
    "outliers",
    "inner_outliers",
    "extreme_outliers",
    "percentile_interval",
)
BOX_WIDTH_PART_VALUES = ("body", "median", "low_cap", "high_cap")
DOT_BIN_PLACEMENT_VALUES = ("sample",)
BOX_FILL_EXTENT_VALUES = ("notch",)
BOX_WHISKERS_VALUES = ("min_max",)
BOX_ORIENTATION_VALUES = ("horizontal",)
QUANTILE_METHOD_VALUES = ("averaged_inverted_cdf", "hazen")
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
LEGEND_TITLE_ALIGN_VALUES = ("left", "center", "right")
LEGEND_SAMPLE_VALUES = ("none", "colormap", "contour", "series_style")
