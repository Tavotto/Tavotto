// ChartModel / Binding 契约的前端镜像（ADR 0182；与 src/tavotto/engine/chartmodel.py
// 严格同源）。判据的唯一出处是引擎侧；这里只镜像闭集与校验，供 UI 判定
// 「这份模型能做什么」，不承担第二份权威。两侧共同消费
// tests/golden/chart_model_vectors.json（唯一产生者 scripts/gen_chart_model_vectors.py）。

import * as contract from './chartContract.generated'

export {
  MODEL_SCHEMA, SOURCE_KINDS, SCALES, AXIS_KINDS, SERIES_KINDS, SERIES_STYLE_KEYS, CHART_ERROR_CODES,
} from './chartContract.generated'

export type ChartSourceKind = (typeof contract.SOURCE_KINDS)[number]
export type ChartScale = (typeof contract.SCALES)[number]
export type ChartAxisKind = (typeof contract.AXIS_KINDS)[number]
export type ChartSeriesKind = (typeof contract.SERIES_KINDS)[number]
export type ChartSeriesStyleKey = (typeof contract.SERIES_STYLE_KEYS)[number]
export type ChartErrorCode = (typeof contract.CHART_ERROR_CODES)[number]

type WorksheetNumberFormat = { mode: 'auto' | 'fixed' | 'significant'; digits: number }

function validNumberFormat(format: WorksheetNumberFormat): boolean {
  return oneOf(contract.NUMBER_FORMAT_MODE_VALUES, format.mode) && Number.isInteger(format.digits)
    && format.digits >= (format.mode === 'significant' ? 1 : 0) && format.digits <= 15
}

// Match math.ulp on binary64. log2 can round up just below a power of two.
const binBits = new DataView(new ArrayBuffer(8))
function ulp(value: number) {
  binBits.setFloat64(0, value)
  const exponent = (binBits.getUint16(0) >>> 4) & 0x7ff
  return 2 ** (Math.max(1, exponent) - 1023 - 52)
}

function histogramBin(value: number, start: number, step: number) {
  const index = (value - start) / step
  if (!Number.isFinite(index)) return NaN
  // boxstats.bin_index uses Python round(), which rounds ties to even.
  const rounded = Math.round(index)
  const nearest = rounded % 2 !== 0 && rounded - index === 0.5 ? rounded - 1 : rounded
  const tolerance = 4 * (ulp(value) + ulp(start) + ulp(nearest * step))
  return Math.abs((value - start) - nearest * step) <= tolerance ? nearest : Math.floor(index)
}

function validHistogramExtent(cells: number[], start: number, step: number, bins?: number, groups = 1): boolean {
  // Only the two sample extrema determine the extent, as in boxstats.histogram_extent.
  let min = Infinity
  let max = -Infinity
  for (const cell of cells) {
    min = Math.min(min, cell)
    max = Math.max(max, cell)
  }
  let lo = histogramBin(min, start, step)
  let hi = histogramBin(max, start, step) + 1
  if (bins !== undefined) {
    lo = Math.min(0, lo)
    hi = Math.max(bins, hi)
  }
  return hi - lo <= Math.floor(contract.MAX_JSON_NODES / groups) && Number.isFinite(start + (lo + 0.5) * step)
    && Number.isFinite(start + (hi - 0.5) * step)
}

type DotBinning = { placement?: 'sample'; start: number; step: number; height: number; cache?: { digest: string; peak: number; occupied: number[] } }

interface TickClearance { outward: number; inward: number }
interface AxisTitleLayout extends TickClearance {
  arm_gap_pt?: number
  lift_em?: number
  offset_share?: number
  offset_pt: [number, number]
  fontfamily?: string
  tick_fontfamily?: string
  alignment?: { ha: 'left' | 'center' | 'right'; va: 'top' | 'center' | 'bottom' }
}

type ChartDashStroke = { patterns: Partial<Record<'--' | ':' | '-.', number[]>>, capstyle: 'butt' | 'round' | 'projecting' }
type ChartStrokeJoin = (typeof contract.STROKE_JOIN_VALUES)[number]

interface ChartGridPen {
  visible: boolean
  color: string
  linestyle: '-' | '--' | ':' | '-.'
  linewidth: number
}

type FloorAxisEdge = 'none' | 'line' | 'labels' | 'both'
interface WorksheetCaptionPart {
  column: string
  fallback: string
  include_unit: boolean
  prefer_comment: boolean
}

export interface ChartAxes {
  series_order?: string[][]
  /** 数据画在框线之上；未开 clip_data 时，记号中心全在范围内的线和散点整枚画出。 */
  data_on_top?: true
  /** 刻度文字画在数据之上。 */
  labels_over_data?: true
  /** 配合 data_on_top：仍按数据框裁剪记号。 */
  clip_data?: true
  /** 网格线压在数据之上、框线之下；三元、极坐标、投影和 spatial_major_grid 的轴不生效。 */
  grid_on_top?: true
  /** 网格线 / 参考线的虚线段长；unit_pt 缺省时按笔宽倍数原样画，给出时取整到该磅数网格。 */
  grid_dash_stroke?: ChartDashStroke & { unit_pt?: number }
  reference_dash_stroke?: ChartDashStroke & { unit_pt?: number }
  /** 三维视图各主网格共用一支笔，与 gridlines 互斥；projection 指投到哪些面、是否画深度刻度线。 */
  spatial_major_grid?: ChartGridPen & {
    projection?: { faces: ('floor' | 'side' | 'opposite' | 'sections')[]; depth: boolean; depth_color?: string; dash_stroke?: ChartDashStroke }
  }
  id: string
  /** 数据框，场景单位、y 向下。xlim / ylim 两端不同、通常升序，反向用 invert_*（降序加 true 互相抵消）。 */
  rect: [number, number, number, number]
  xlim: [number, number]
  ylim: [number, number]
  xscale: ChartScale
  yscale: ChartScale
  invert_x: boolean
  invert_y: boolean
  /** false 时隐藏本轴全部数据图元，轴与图例项保留；缺省 true。 */
  data_visible?: boolean
  collapse_hidden_columns?: boolean
  /** Hide scale marks after positioning the axis titles in their authored layout. */
  hidden_scales?: ('x' | 'y')[]
  xlabel?: string
  ylabel?: string
  axis_label_links?: Partial<Record<'x' | 'y', WorksheetCaptionPart>>
  axis_label_sources?: Partial<Record<'x' | 'y', { series: string; fallback: string }[]>>
  /** 径向柱图的内圈角轴，仅配合 bar_inner_ratio；percent 为相对半径下限的量程百分比，正值朝圆心。 */
  inner_angular_axis?: { units: 'percent' | 'radius'; position: number; visible: boolean; color: string; linewidth: number }
  // 按键依次判定：angle_scale、bar_inner_ratio、sector_column、angular_category、spoke_column，否则为等
  // 间隔。各字段含义见 chartfields.py 同名键组。注意：label_box 同时管摆位与层次（半径文字画到数据之上）；
  // layer_scale 不参与绘制，只看在不在。
  /** A polar worksheet supplies angles in degrees or ordered categories. Axis limits use radians. */
  polar?:
    | { angle_scale: { period: number; zero_deg: number; clockwise: boolean }; radial_grid?: { step: number; minor_count: number; count?: number }; angular_ticks?: { end: number; step: number; max_intervals: number; count?: number; automatic_step: number; inset_em: number; mark_offset: number; label_background?: string; rim?: { visible: boolean; color: string; linewidth: number; major: 'in' | 'out' | 'inout' | null; minor: 'in' | 'out' | 'inout' | null; minor_count: number; length_scale: number; outside_label_offset: number; minor_ratio: number } } }
    | { angular_step_deg: number; radial_intervals: number; label_angle_deg: number; angular_rim?: { color: string; linewidth: number; length: number; minor_count: number; major: 'in' | 'out' | 'inout' | null; minor: 'in' | 'out' | 'inout' | null }; label_box?: { angle_gap: number; radial_gap: number } }
    | { bar_inner_ratio: number }
    | { sector_column: string; rim_color: string }
    | { spoke_column: string; radial_step: number; label_angle_deg: number; rulers?: { length_scale: number; unit_pt: number; inward: number; outward: number; x_offset_em: [number, number]; y_offset_em: [number, number] } }
    | { angular_category: string; radial_category: string; angular_period: number; inner_ratio: number; radial_step: number; layer_scale?: number; category_rim?: { visible: boolean; color: string; linewidth: number; length: number; major: 'in' | 'out' | 'inout' | null; minor: 'in' | 'out' | 'inout' | null } }
  kind?: ChartAxisKind
  categories?: string[]
  /** 文本列，按首现顺序给类别槽位 1..n；与 categories 互斥。 */
  category_column?: string
  y_category_column?: string
  /** 三维落地填充带远端的名称；color 为 auto 时各条取 ink_series 线色。 */
  band_end_labels?: {
    items: { series_end: string; text: string; visible: boolean; ink_series?: string }[]
    fontsize: number; offset_em: [number, number]; color: string; bold: boolean; white_out: boolean
  }
  /** 三维轴标题（需相机）。有 orientation 时按实测刻度文字让位，不用 tick_gap / tick_fontsize；
   *  worksheet_label 或 column+header 代替 text。 */
  spatial_titles?: { axis: 'x' | 'y' | 'z'; sides: [number | 'front' | 'back', number | 'front' | 'back']; text: string; fontsize: number; rotation: number; visible: boolean; offset_em: [number, number]; tick_gap: number; orientation?: 'axis_plane' | 'screen'; tick_fontsize?: number; worksheet_label?: WorksheetCaptionPart; column?: string; header?: 'label' | 'unit' | 'comment' | 'parameter' }[]
  /** 第三根轴：无 camera 是沿 offset（坐标框分数）的斜投影，有 camera 是三维视图并排除
   *  offset/edges/grid_planes/floor_fill。camera.basis 有两种含义：有 view 时为旋转前的场景向量，无 view
   *  时直接是屏幕右、上、朝眼分量。其余见 chartfields.py。 */
  depth_projection?: {
    limits: [number, number]
    step: number
    offset?: [number, number]
    source?: 'label' | 'unit' | 'comment' | 'parameter'
    secondary_z?: { limits: [number, number]; step: number; minor_count?: number; sides: ['front' | 'back', 'front' | 'back'] }
    labels_in_plane?: true
    plane_titles?: Record<string, [number, number]>
    camera?: {
      base_xy_axes?: true
      spatial_ticks?: { edges?: ['both' | 'line', 'none' | 'line'][]; length: number; inward: boolean; outward: boolean; marks_in_plane: boolean; labels_in_plane: boolean; minor?: { length: number; inward: boolean; outward: boolean; depth_count: number }; labels: 'numeric' | 'worksheet' | 'degrees_minutes' | 'auto_numeric' }
      floor_axes?: { x: [FloorAxisEdge, FloorAxisEdge]; z: [FloorAxisEdge, FloorAxisEdge]; x_labels: 'numeric' | 'worksheet'; grid: ('x' | 'z')[]; headers?: { column: string; fallback: string }[]; frame?: boolean }
      back_planes?: Partial<Record<'xy' | 'xz' | 'yz', string>>
      floor_plane?: 'xy'
      light?: { direction: [number, number, number]; rgb: [number, number, number] }
      view?: { elev: number; azim: number; roll: number }
      z_grid_faces?: ('xz' | 'yz')[]
      axis_edges?: ['back' | 'front', 'back' | 'front' | 0 | 1][]
      depth_labels?: boolean
      front_ticks?: { length: number; clearance: number }
      marker_scale?: number
      clip_margin?: number
      clip_volume?: [[number, number], [number, number], [number, number]]
      perspective?: { distance: number; clip: [number, number] }
      basis: [number, number, number][]
      anchor: [number, number]
      extent: [number, number]
      planes: ({ value: number; color: string } | { fraction: number; color: string })[]
      floor: string
      palette?: string[]
      group_source?: 'comment' | 'unit' | 'label'
    }
    grid_planes?: ('xy' | 'yz' | 'xz')[]
    floor_fill?: string
    edges?: Record<'near' | 'far', { visible: boolean; color: string; linewidth: number; length: number; label_size: number; label_color: string; label_shift_em?: [number, number] }>
  }
  y_stack?: { group_starts: number[]; gap_fraction: number }
  calendar_ticks?: Partial<Record<'x' | 'y', { unix_day: number; interval: (typeof contract.DATE_INTERVALS)[number]; label: (typeof contract.DATE_LABELS)[number]; midpoint: boolean; include_end?: true; step_days?: number; week_start?: number }>>
  log_ticks?: Partial<Record<'x' | 'y', { increment: number, linear_decades: number, linear_region?: [number, number], linear_break?: { low: number, high: number, near_arm_pt?: number, far_arm_pt?: number }, max_ticks: number, minor_count?: number, decade_subs?: number[], label_subs?: number[], label_from?: 'lower' | 'upper', switchable?: true }>>
  decimal_digits?: Partial<Record<'x' | 'y', number>>
  /** 刻度文字显示“值/除数”；top/right 作用于 secondary_ticks 的边。 */
  tick_divisors?: Partial<Record<'x' | 'y' | 'top' | 'right', number>>
  decimal_exponents?: Partial<Record<'x' | 'y', [number, number]>>
  /** 各样本列均值处的记号；edge_width_ratio 与 markeredgewidth 二选一，cache 仅在 digest 匹配时使用。 */
  mean_markers?: {
    samples: { x: number; column: string; edge_series: string; cache?: { value: number; digest: string } }[]
    marker: string; visible: boolean; markersize: number; edge_width_ratio?: number; markeredgewidth?: number; markeredgecolor: string; markerfacecolor: string
  }
  /** 贴数据框四边的线（分面时逐面），与数据无关。 */
  bound_guides?: Partial<Record<'x_start' | 'x_end' | 'y_start' | 'y_end', ChartGridPen>>
  power_guides?: { factor: number; exponent: 1 | -1; pen: ChartGridPen; caption?: string; caption_x?: number }[]
  identity_line?: { color: string; linewidth: number; linestyle: string }
  /** x 为竖线、y 为横线，画在所列列的合并均值处。 */
  mean_lines?: Partial<Record<'x' | 'y', { columns: string[]; color: string; linewidth: number; linestyle: string }>>
  background?: { color: string; alpha: number }
  x_spans?: { left: number; right: number; facecolor: string; edgecolor: string; fill_alpha: number; linewidth: number; visible: boolean }[]
  frame_stroke?: { color: string; linewidth: number } | { follow_spine: 'left' | 'right' | 'top' | 'bottom'; visible: boolean }
  /** x：y=0 处横线用上下框线笔；y：x=0 处竖线用左右框线笔。 */
  zero_lines?: ('x' | 'y')[]
  hidden_axis_lines?: ('left' | 'right' | 'top' | 'bottom')[]
  /** 对边两条框线共用颜色与宽度；source 指墨色来自哪边，tick_widths 指线宽随框线的刻度级别。 */
  mirrored_axis_pens?: Partial<Record<'x' | 'y', { source: 'near' | 'far'; tick_widths: ('major' | 'minor')[] }>>
  /** 在对侧（上 / 右）重复主刻度文字。 */
  mirrored_tick_labels?: ('x' | 'y')[]
  /** 是否裁到数据框、是否画在框线之上（柱；line_frame 为线、散点、边界带）。 */
  bar_frame?: { clip_to_frame: boolean; above_axes: boolean }
  line_frame?: ChartAxes['bar_frame']
  /** 刻度文字偏出默认位置的量 `[右, 上]`，单位为字号。 */
  tick_label_shift?: { x?: [number, number]; y?: [number, number] }
  /** 主刻度文字离轴距离：磅数，或按臂长倍数的对象（模型有 tick_label_arms 时在未旋转的平面轴上被其替换）。 */
  tick_label_pad?: { x?: number | (TickClearance & { anchor?: 'auto' }); y?: number | TickClearance }
  date_tick_unit_pt?: number
  /** 范围两端各一条轴线笔，另一方向反向时换到对侧屏幕边；labels 缺省不改刻度数字显隐。 */
  x_axis_at_y_min?: Record<'lower' | 'upper', { visible: boolean; linewidth: number; color: string; labels?: boolean }>
  y_axis_at_x_min?: ChartAxes['x_axis_at_y_min']
  rotation?: number
  /** 独立轴的 Y 刻度与标题放右侧；不与 right_y_of 并用。 */
  y_axis_side?: 'right'
  /** Frame sides drawn clipped to the plot area, so only their inner half shows. */
  clipped_spines?: ('left' | 'right' | 'top' | 'bottom')[]
  /** Spines painted over the data in this order, each followed by its own tick marks. */
  /** Distance from the frame's bottom to the one baseline of the X tick labels. Slanted labels also
   * give how far right of its tick each one hangs (`dx`, pt) and which end it hangs by. */
  tick_label_baseline?: { x: number; dx?: number; align?: 'left' | 'center' | 'right' }
  /** The lines from the x ticks lie over those from the y ticks where they cross. */
  grid_x_over_y?: true
  axis_paint?: { side: 'left' | 'right' | 'top' | 'bottom'; cap: 'butt' | 'round' | 'projecting' }[]
  /** 与更早的某轴共用 X、自己的 Y 在右侧；框线由宿主画。 */
  right_y_of?: string
  component_layout?: 'cyclic'
  direction_arrows?: { start: [number, number]; end: [number, number]; head_pt: [number, number]; pen: ChartGridPen; tick_axis?: 'x' | 'y' | 'z'; space?: 'data' | 'figure' | 'axes'; dash_stroke?: ChartDashStroke & { unit_pt?: number } }[]
  /** 可见范围超过 max_intervals 个主步长时改用自动刻度。 */
  linear_ticks?: Partial<Record<'x' | 'y' | 'z', { max_intervals: number; minor_count: number }>>
  /** 上 / 右边缘另设样式的刻度与文字，null 为不画刻度线。 */
  secondary_ticks?: Partial<Record<'x' | 'y', Record<'major' | 'minor', 'in' | 'out' | 'inout' | null>>>
  /** near 为下 / 左边、far 为上 / 右边；length 是整根长度（inout 含两臂）；color 可为 'spine' 跟随框线。 */
  tick_marks?: Partial<Record<'x_major' | 'x_minor' | 'y_major' | 'y_minor' | 'z_major' | 'z_minor', {
    near: boolean
    far: boolean
    direction: 'in' | 'out' | 'inout'
    width?: number
    length?: number
    color?: string
    cap?: 'butt' | 'round' | 'projecting'
  }>>
  tick_label_spines?: { x?: 'bottom' | 'top'; y?: 'left' | 'right' }
  /** 左右框线或 Y 标题在用户改色前借用某系列的线色。 */
  curve_inks?: Partial<Record<(typeof contract.CURVE_INK_KEYS)[number], string>>
  spine_fill_links?: Partial<Record<'bottom' | 'top' | 'left' | 'right', { series: string; shade: number }>>
  /** 次刻度臂长相对主臂长的倍数（本项为上 / 右边，下一项为主边）。 */
  secondary_minor_tick_length_ratio?: Partial<Record<'x' | 'y', number>>
  minor_tick_length_ratio?: Partial<Record<'x' | 'y', number>>
  tick_geometry?: { length_scale: number; minor_arm_step?: number }
  /** X 轴下两行标签：内行 labels，外行固定 text 或 prefix + 列非空个数 + suffix。 */
  tick_label_table?: { labels: string[]; columns: string[]; padding_em?: number } & ({ text: string } | { prefix: string; suffix: string })
  /** 恰在范围两端的刻度文字留空。 */
  hidden_bound_labels?: Partial<Record<'x' | 'y', ('lower' | 'upper')[]>>
  /** 常规刻度之外追加的带文字刻度。 */
  named_ticks?: Partial<Record<'x' | 'y', { value: number; label: string }[]>>
  /** 全部主、次刻度的数据坐标；主刻度文字逐个给定。 */
  fixed_ticks?: Partial<Record<'x' | 'y', { major: { value: number; label: string }[]; minor: number[] }>>
  /** 整数位置 1..n 的标签。 */
  row_tick_labels?: Partial<Record<'x' | 'y', string | (string | WorksheetCaptionPart)[] | null | ({ column: string } & WorksheetNumberFormat)>>
  /** 主刻度位置取自数值列或序号 1..n；unlabelled_step 在首末之外续无文字刻度。 */
  tick_columns?: Partial<Record<'x' | 'y', ({ column: string; ordinal_count?: never } | { ordinal_count: number; column?: never }) & { include_min: boolean; unlabelled_step?: number }>>
  /** 上刻度文字之上的页面文字（text 为其 id）作轴标题，需 secondary_ticks.x。 */
  top_xlabel_layout?: { text: string; fontfamily: string; inward: number; outward: number }
  right_ylabel_layout?: ChartAxes['left_ylabel_layout']
  /** 左 Y 标题放在最宽刻度文字之外；不与 right_ylabel_layout 并用。 */
  left_ylabel_layout?: AxisTitleLayout
  xlabel_tick_clearance?: (TickClearance & { alignment?: never; offset_pt?: [number, number] }) | (AxisTitleLayout & Required<Pick<AxisTitleLayout, 'alignment'>>)
  /** 未列出的组用绘图默认。 */
  gridlines?: Partial<Record<'x_major' | 'x_minor' | 'y_major' | 'y_minor' | 'z_major' | 'z_minor', ChartGridPen>>
  /** 按实际边定位。从外臂端向右、向下的 pt 偏移，对齐点从文字左下角量，字高和基线距按字号缩放。 */
  tick_anchors?: Partial<Record<'bottom' | 'left' | 'top' | 'right', {
    offset_pt: [number, number]; align: [number, number]; cap_em: number; line_step: number
    /** 从最外侧刻度文字到轴标题的 pt 间隔。无文字时从外臂端量，无外臂则从轴线量。 */
    title_gap_pt?: number
  }>>
  /** 主轴对侧的主、次刻度，位置以主轴数据单位表示。主轴在上或右时，副轴在下或左。 */
  opposite_ticks?: ChartAxes['fixed_ticks']
  /** 横轴的刻度、标题及偏移文字放在上侧，网格仍跟随主轴。 */
  x_axis_side?: 'top'
}

export interface ChartBandGradient {
  vector: [number, number, number, number]
  end_color: string
  blend: number[]
}

interface ChartPalette {
  levels: number[]
  colors: string[]
  missing_color?: string
  under?: string
  over?: string
  palette?: string
}

interface ColorScaleEdge {
  visible: boolean
  labels: boolean
  direction: 'none' | 'in' | 'out' | 'inout'
  color: string
  width: number
  length: number
}

interface ChartColorScale extends ChartPalette {
  /** title 给出时关闭自动标题摆放；label_cell 按当前字号推导色带尺寸；layer_anchor 按坐标轴分数贴住色带；
   *  edges 为 bottom/top 时色条横向。 */
  colorbar_style?: {
    title?: { fontfamily: string; fontsize: number; color: string; gap: number; side?: 'bottom'; cell?: { unit_pt: number; em_scale?: number; offset: [number, number] } }
    label_fontfamily?: string
    label_cell?: { unit_pt: number; strip_percent: number; pad_percent: number; top_pt?: number; left_tick_scale?: number; em_scale?: number; include_leading?: boolean; center_end_labels?: boolean }
    layer_anchor?: { x: number; y: number; width?: number; height: number; unit_pt: number }
    minus_sign?: '-' | '−'
    label_pad?: number
    outline_color?: string
    outline_width?: number
    outline_visible?: boolean
    edges?: Record<'left' | 'right', ColorScaleEdge> | Record<'bottom' | 'top', ColorScaleEdge>
  }
  /** 与 colorbar_significant_digits 互斥；colorbar_trim_zeros 只配本项。 */
  colorbar_decimal_places?: number
  colorbar_trim_zeros?: boolean
  colorbar_significant_digits?: number
  /** 要标注的 levels 递增子集。 */
  colorbar_ticks?: number[]
  /** 横向色条端三角磅长（小于半宽），需 colorbar_extend 且刻度恰为首末边界。 */
  horizontal_endcap_pt?: number
  colorbar_extend?: 'neither' | 'min' | 'max' | 'both'
  /** [左, 上, 宽, 高]，场景单位；与 colorbar_title 同时出现，缺省不画色条。 */
  colorbar_rect?: [number, number, number, number]
  colorbar_title?: string
}

export interface ChartImageSpec extends ChartColorScale {
  masked_value?: number
  colorbar_tick_count?: number
  /** [x0, x1, y0, y1]，首行在 y0；普通网格为单元外缘，有 contour_axes 时为首末采样点。 */
  extent: [number, number, number, number]
  /** 总格缝占网格宽、高的分数。 */
  cell_gaps?: [number, number]
  contour_axes?: [number[], number[]]
  /** 分组单元布局与标注；gap_fraction 为组间总缝占网格宽的分数。 */
  cell_groups?: { x: (number | string)[] | string; y: (number | string)[] | string; gap_fraction: number; label_columns?: Partial<Record<'x' | 'y', string>>; triangle?: 'lower' | 'upper'; value_label_decimals?: number; value_label_size?: number; edge_segments?: true }
}

/** 闭集取值只有一份：`engine/chartfields.py` 的 `*_VALUES`，经生成合同给到这里。 */
function oneOf<T extends string>(values: readonly T[], value: unknown): value is T {
  return (values as readonly unknown[]).includes(value)
}

const rgb = new RegExp(`^${contract.RGB_PATTERN}$`)
function isRgb(value: unknown): boolean {
  return typeof value === 'string' && rgb.test(value)
}

function validChartPalette(spec: Partial<ChartPalette>): boolean {
  if ('palette' in spec && (typeof spec.palette !== 'string' || !spec.palette)) return false
  if ((['under', 'over', 'missing_color'] as const).some(k => k in spec && spec[k] !== 'none' && !isRgb(spec[k]))) return false
  const { colors, levels } = spec
  return Array.isArray(colors) && colors.length > 0 && colors.length <= 1024 && colors.every(isRgb)
    && Array.isArray(levels) && levels.length === colors.length + 1
    && levels.every((v, i) => isFiniteNumber(v) && (!i || v > levels[i - 1]))
}

const validSectorFont = (v: unknown) => isFiniteNumber(v) && v > 0 && v <= 1000

function validSectorRows(rows: SectorLabelRows | undefined, rowCount: number): boolean {
  if (rows !== undefined) {
    if (!rows || typeof rows !== 'object' || Array.isArray(rows)) return false
    for (const [row, style] of Object.entries(rows)) {
      if (!/^(?:0|[1-9][0-9]{0,6})$/.test(row) || Number(row) >= rowCount) return false
      if (style === null) continue
      if (!keysAllowed(style, contract.SECTOR_LABEL_STYLE_KEYS) ||
        ('bold' in style && typeof style.bold !== 'boolean') ||
        ('italic' in style && typeof style.italic !== 'boolean') ||
        ('fontfamily' in style && (typeof style.fontfamily !== 'string' || !style.fontfamily)) ||
        ('fontsize' in style && !validSectorFont(style.fontsize)) ||
        ('text' in style && (typeof style.text !== 'string' || [...style.text].length > 8192)) ||
        ('color' in style && !isRgb(style.color)) ||
        ('visible' in style && typeof style.visible !== 'boolean')) return false
    }
  }
  return true
}

function validColorScaleLayout(spec: Partial<ChartColorScale>, hasNode: boolean): boolean {
  const { colorbar_rect: rect, colorbar_title: title } = spec
  const hasScale = 'colorbar_rect' in spec
  if ('colorbar_style' in spec) {
    const style = spec.colorbar_style
    const dimension = (v: unknown) => isFiniteNumber(v) && v >= 0
    if (!hasScale || !style || typeof style !== 'object' || Array.isArray(style) || !Object.keys(style).length ||
      !keysAllowed(style, contract.COLOUR_SCALE_STYLE_KEYS) ||
      ('minus_sign' in style && ((!('colorbar_significant_digits' in spec) && !('colorbar_decimal_places' in spec)) || !oneOf(contract.MINUS_SIGN_VALUES, style.minus_sign as string))) ||
      ('label_fontfamily' in style && (typeof style.label_fontfamily !== 'string' || !style.label_fontfamily)) ||
      ('outline_color' in style && !isRgb(style.outline_color)) ||
      ('outline_visible' in style && typeof style.outline_visible !== 'boolean') ||
      (['outline_width', 'label_pad'] as const).some(k => k in style && !dimension(style[k]))) return false
    if ('label_cell' in style) {
      const cell = style.label_cell
      if (!keysAllowed(cell, contract.COLOUR_SCALE_CELL_KEYS) ||
        ('center_end_labels' in cell && (typeof cell.center_end_labels !== 'boolean' || !('horizontal_endcap_pt' in spec))) ||
        ('include_leading' in cell && typeof cell.include_leading !== 'boolean') ||
        ('em_scale' in cell && (!isFiniteNumber(cell.em_scale) || cell.em_scale <= 0 || cell.em_scale > 100)) ||
        !isFiniteNumber(cell.unit_pt) || cell.unit_pt < 1e-6 || cell.unit_pt > 1e4 ||
        !Number.isInteger(cell.strip_percent) || cell.strip_percent < 1 || cell.strip_percent > 65535 ||
        !Number.isInteger(cell.pad_percent) || cell.pad_percent < 0 || cell.pad_percent > 65535 ||
        ('left_tick_scale' in cell && (!style.edges || typeof style.edges !== 'object' || !('left' in style.edges) ||
          !isFiniteNumber(cell.left_tick_scale) || cell.left_tick_scale <= 0 || cell.left_tick_scale > 100)) ||
        ('top_pt' in cell) !== !!spec.horizontal_endcap_pt || ('top_pt' in cell && !isFiniteNumber(cell.top_pt))) return false
    }
    if ('layer_anchor' in style) {
      const a = style.layer_anchor
      const horizontal = !!style.edges && typeof style.edges === 'object' && 'top' in style.edges
      if (!keysAllowed(a, contract.COLOUR_SCALE_ATTACHMENT_KEYS) || ('width' in a) !== horizontal ||
        ('width' in a && (!isFiniteNumber(a.width) || a.width <= 0)) || !isFiniteNumber(a.x) || !isFiniteNumber(a.y) ||
        !isFiniteNumber(a.height) || a.height <= 0 || !isFiniteNumber(a.unit_pt) || a.unit_pt <= 0 || 'horizontal_endcap_pt' in spec) return false
    }
    if ('title' in style) {
      const t = style.title
      if (!keysAllowed(t, contract.COLOUR_SCALE_TITLE_KEYS) || ('side' in t && !oneOf(contract.SCALE_TITLE_SIDE_VALUES, t.side)) ||
        ('cell' in t && (!keysAllowed(t.cell, contract.COLOUR_SCALE_TITLE_CELL_KEYS) ||
          !isFiniteNumber(t.cell.unit_pt) || t.cell.unit_pt < 1e-6 || t.cell.unit_pt > 1e4 ||
          ('em_scale' in t.cell && (!isFiniteNumber(t.cell.em_scale) || t.cell.em_scale <= 0 || t.cell.em_scale > 100)) ||
          !Array.isArray(t.cell.offset) || t.cell.offset.length !== 2 ||
          !t.cell.offset.every(v => isFiniteNumber(v) && Math.abs(v) <= 100))) ||
        typeof t.fontfamily !== 'string' || !t.fontfamily ||
        !isFiniteNumber(t.fontsize) || t.fontsize <= 0 || !isRgb(t.color) || !dimension(t.gap)) return false
    }
    if ('edges' in style) {
      const edges = style.edges
      if (!edges || typeof edges !== 'object') return false
      if (Object.keys(edges).length !== 2 || !keysAllowed(edges, 'top' in edges ? contract.HORIZONTAL_SIDES_KEYS : contract.VERTICAL_SIDES_KEYS)) return false
      for (const edge of Object.values(edges)) {
        if (!keysAllowed(edge, contract.COLOUR_SCALE_EDGE_KEYS) ||
          typeof edge.visible !== 'boolean' || typeof edge.labels !== 'boolean' ||
          !oneOf(contract.SCALE_EDGE_DIRECTION_VALUES, edge.direction) || !isRgb(edge.color) ||
          !dimension(edge.width) || !dimension(edge.length)) return false
      }
    }
  }
  if ('colorbar_significant_digits' in spec) {
    const digits = spec.colorbar_significant_digits
    if (!hasScale || typeof digits !== 'number' || !Number.isInteger(digits) || digits < 1 || digits > 15) return false
  }
  if ('colorbar_decimal_places' in spec) {
    const places = spec.colorbar_decimal_places
    if (!hasScale || 'colorbar_significant_digits' in spec || typeof places !== 'number' ||
      !Number.isInteger(places) || places < 0 || places > 15) return false
  }
  if ('colorbar_trim_zeros' in spec && (typeof spec.colorbar_trim_zeros !== 'boolean' || !('colorbar_decimal_places' in spec))) return false
  if ('colorbar_ticks' in spec) {
    const ticks = spec.colorbar_ticks
    const levels = new Set(spec.levels)
    if (!hasScale || !Array.isArray(ticks) || !ticks.length ||
      !ticks.every((v, i) => isFiniteNumber(v) && levels.has(v) && (!i || v > ticks[i - 1]))) return false
  }
  if ('colorbar_extend' in spec && (!hasScale || !oneOf(contract.COLORBAR_EXTEND_VALUES, spec.colorbar_extend!))) return false
  if (hasScale !== ('colorbar_title' in spec) || (hasNode && !hasScale)) return false
  if (hasScale && (!Array.isArray(rect) || rect.length !== 4 || !rect.every(isFiniteNumber) ||
    rect[2] <= 0 || rect[3] <= 0 || typeof title !== 'string')) return false
  if ('horizontal_endcap_pt' in spec && (!rect || !Array.isArray(spec.levels) || !isFiniteNumber(spec.horizontal_endcap_pt) || spec.horizontal_endcap_pt < 0 ||
    spec.horizontal_endcap_pt >= rect[2] / 2 || !('colorbar_extend' in spec) || spec.colorbar_ticks?.length !== 2 ||
    spec.colorbar_ticks[0] !== spec.levels[0] || spec.colorbar_ticks[1] !== spec.levels[spec.levels.length - 1] || spec.colorbar_style?.edges)) return false
  return true
}


interface ChartVolumeSurface {
  shape?: typeof contract.VOLUME_SHAPES[number]
  shape_source?: string
  face_shading?: [number, number][]
  face_inset?: number
}

type SectorLabelRows = Record<string, { text?: string; color?: string; fontsize?: number; visible?: boolean; bold?: boolean; italic?: boolean; fontfamily?: string } | null>

interface ChartChord {
  weight: string
  color_column: string
  scale: Omit<ChartPalette, 'missing_color'>
  colors: string[]
  radius: number
  thickness: number
  start_angle: number
  gap_angle: number
  tick_step: number
  tick_fontsize: number
  label_fontsize: number
  fontfamily: string
  edgewidth: number
  link_alpha: number
  node_alpha: number
}

export interface ChartSeries {
  orientation?: 'horizontal'
  /** 每行一个区间。center 仅指主线所在位置，不代表均值。low、high 是两端，
   * cap 为数据单位的端帽全宽。竖向 x、y 分别复用 center、high 两列，横向互换。 */
  interval?: { center: string; low: string; high: string; cap?: string }
  bar_gradient?: string[]
  /** 替换线型的段长与端帽。 */
  dash_stroke?: ChartDashStroke & { unit_pt?: number }
  line_cap?: ChartDashStroke['capstyle']
  line_join?: ChartStrokeJoin
  separate_strokes?: true
  /** 分组极坐标柱（轴须有 bar_inner_ratio）；grouped_intervals 为分组横向区间柱。 */
  radial_bars?: { group_column: string; gap_fraction: number; colors: string[] }
  grouped_intervals?: { gap_fraction: number; colors: string[]; labels_visible?: boolean; group_column?: string; row_label_colors?: string[]; row_labels_visible?: boolean }
  /** 逐行柱起点，此时 y（横向为 x）是终点值而非长度。 */
  baseline_column?: string
  id: string
  kind: ChartSeriesKind
  /** 弦图：x、y 是每行连接两端的节点；gap_angle 为每个节点之后的间隔（度）。 */
  chord?: ChartChord
  axes: string
  node: string
  x: string
  y: string
  connection?: (typeof contract.LINE_CONNECTIONS)[number]
  event_span?: { axis: 'x' | 'y'; filled_head?: boolean } & ({ length: number; baseline?: never; end_column?: never; head_pt?: never } | { baseline: number; length?: never; end_column?: never; head_pt?: [number, number] } | { end_column: string; head_pt?: [number, number]; length?: never; baseline?: never })
  /** x 为类别、y 为非负权重。global_categories 让这些列在各父扇区下同序；labels 仅单环，ring_labels 按环
   *  内到外。其余见 chartfields.py PIE_SECTORS_KEYS。 */
  pie?: {
    radius: number; start_angle: number; sweep_angle?: number; color_by_row?: true; clockwise: boolean; colors?: string[]
    subcategories?: string[]; scale?: ChartColorScale
    sector_order?: Record<string, number[]>
    /** These columns retain the same category order across parent sectors. */
    global_categories?: string[]
    sibling_lightness?: number[]
    /** The final sector can continue the preceding ramp when it starts a new parent. */
    continue_final_ramp?: boolean
    /** Central hole as a fraction of the outer radius. */
    hole_fraction?: number
    /** Signed spacing in ring widths. At −1 the rings coincide. */
    ring_gap?: number
    min_label_percent?: number
    ring_labels?: ({ content: 'category' | 'category_value'; decimals: number; fontsize: number; bold: boolean; fontfamily: string; radial_offset?: number; rows?: SectorLabelRows } | null)[]
    labels?: {
      fontsize: number; fontfamily?: string[]
      line_box?: [number, number, number]
      rows?: SectorLabelRows
    } & ({ distance: number; decimals: number } | { content: 'category'; radial_offset: number; bold: boolean })
  }
  region?: { shape: 'ellipse' | 'rectangle'; radius_x: string; radius_y: string; center_series?: string } | { shape: 'half_violin'; side: 'left' | 'right' | 'top' | 'bottom'; position: number; width: number; sample_bandwidth_sd?: number } | { shape: 'polygon'; interior_lines?: InteriorLines } | { shape: 'polygon_exterior' | 'radar_polygon' } | { shape: 'prediction_ellipses'; source: string; level: number; tint: number }
    | { shape: 'panel_span'; panel_edges: (typeof contract.PANEL_EDGE_VALUES)[number][] }
  /** 带填到当前 y 下限；row_x_start 把各行放在连续整数位置。 */
  to_axis_floor?: true
  row_x_start?: number
  skip_missing?: true
  /** 空串格：break 断开、connect 连接、close 每段闭合（仅线）。 */
  missing_rows?: 'break' | 'connect' | 'close'
  /** 带的另一条边界列。boundary_series 为堆叠带上下边所跟的两条线；y_offset 整条线上移（仅线）。 */
  y2?: string
  boundary_series?: [string, string]
  y_offset?: number
  /** 非负误差列，逐行对齐；grid 为图像系列的矩阵 id。 */
  yerr?: string
  grid?: string
  /** 逐柱厚度列。竖柱用 x 单位，横柱用 y 单位，非正值不画。 */
  width_column?: string
  /** 折线每点为一列样本的均值；marker_gap 为记号周围挖掉的半径（记号大小倍数）。 */
  sample_means?: { columns: string[]; marker_gap?: number }
  percentile_guide?: number
  /** 以样本正态曲线代替样本点，峰高对齐分箱最高密度。percentile_guide 为该分位处贯穿竖线。 */
  histogram_normal?: { start: number; step: number }
  sample_histogram?: { start: number; step: number; bins: number; baseline: number } & (
    { height: number } | { normalization: 'count'; group_column: string; group_index: number; group_count: number; cache?: { digest: string; counts: number[] } }
  )
  quartile_box?: { binning?: DotBinning; cache?: { digest: string; values: number[] }; whiskers?: 'min_max'; width_samples?: string[]; orientation?: 'horizontal'; markers?: ChartMarker[]; edge_width_ratio?: number; part: 'body' | 'binned_points' | 'sd_interval' | 'percentile_interval' | 'mean' | 'inner_outliers' | 'extreme_outliers' | 'outliers' | 'median' | 'lower' | 'upper' | 'low_cap' | 'high_cap'; width?: number } | SummaryBox
  notched_box?: { part: 'body' | 'outliers' | 'mean' | 'median' | 'lower' | 'upper' | 'low_cap' | 'high_cap'; width?: number; neck_fraction?: number }
  stored_box_summary?: Record<'whiskers' | 'quartiles' | 'mean' | 'extrema' | 'percentiles', string> & { positions: string[]; calculation?: { quantiles: 'averaged_inverted_cdf'; whiskers: 'min_max' } }
  box_summary?: { quantile_method: 'averaged_inverted_cdf'; whisker_iqr: number; q1: string; q3: string; lower: string; upper: string; median?: string }
  /** 一条线 / 散点按行组拆成不同样式的成员；profile_columns 时每行一条跨各 x 位置的线。 */
  row_groups?: {
    column?: string; colors: string[]; dashes?: number[][]
    profile_columns?: string[]
    profile_axes?: string[]
    zorder?: number
    marker_gap?: number
    spokes?: { center: 'mean'; linewidth: number }
    symbols?: { sequence_length?: number; legend_marker_only?: boolean; gap?: number; legend_gap?: number; fixed_shape?: string; markers: ChartMarker[] }
  }
  /** 瀑布柱：subtotal_rows 是面板内从 1 起的行号（0 为末行）；colors 为升、降、小计。 */
  bridge?: { subtotal_rows: number[]; colors: string[]; group_column?: string; panel_header?: { label?: string; fontsize: number; fontfamily: string; color: string; fill: string; weight?: string; style?: string } }
  /** 非负与负柱分色。 */
  signed_fill?: { positive: string; negative: string }
  /** 逐行方格加文字；width_x 为 X 数据单位，style 只可设 alpha。 */
  square_cells?: {
    width_x: number; unit_pt: number; edgewidth: number; edgecolor: string; fill: 'none' | 'scale'
    scale?: ChartColorScale & { column: string; missing_color: string }
    label: { column: string; anchor: 'center' | 'right'; offset_pt: [number, number]; fontsize: number; fontfamily: string; fontweight: 'normal' | 'bold'; color: string }
  }
  /** 气泡色阶与大小；category_color 时 edgecolor / edgewidth 必填。 */
  point_scale?: ChartColorScale & (
    { density: 'simplex_kde'; diameter_step?: number; column?: never; size_column?: never } |
    { density?: never; diameter_step?: never; column: string; size_column: string }
  ) & {
    diameter_factor: number
    float32_diameter_unit?: number
    category_color?: true
    edgecolor?: string
    edgewidth?: number
    size_key?: { rect: [number, number, number, number]; values?: number[]; range_count?: number; fontsize: number; fontfamily?: string; visible: boolean; stepped_leader?: boolean }
  }
  /** 沿用更早系列 stroke_scale 的色阶（深度投影）。contour_scale 为散点插值填充等高线。 */
  interval_scale_source?: string
  contour_scale?: ChartColorScale & { column: string }
  /** 按值给线段着色；vectors 改画箭头，links 改画节点间加权边。 */
  stroke_scale?: ChartColorScale & { column: string; links?: { node_keys: string; source: string; target: string; markers: string; page_unit_pt: number; curvature: number; transparency_percent: [number, number] }; vectors?: { direction: string; magnitude: string; factor: number; head_length_pt: number; head_angle: number; page_unit_pt?: number } }
  /** 按数据列给各柱分箱色。height_surface 把矩阵画成三维曲面。 */
  fill_scale?: ChartPalette & { column: string }
  height_surface?: { walls?: [string, string] }
  /** 连续图像的数据范围 [左, 右, 下, 上]，首行在上，关掉框与刻度、无色条。 */
  raster_extent?: [number, number, number, number]
  /** 分箱色阶与单元布局。 */
  image_spec?: ChartImageSpec
  /** 样式属性 → 供值的更早系列 id，编辑保持联动；该属性不能同时写在 style。 */
  style_sources?: Partial<Record<'color' | 'linewidth' | 'linestyle' | 'marker' | 'markersize' | 'markerfacecolor' | 'markeredgecolor' | 'edgecolor' | 'alpha' | 'visible' | 'facecolor' | 'hatch' | 'hatch_linewidth' | 'hatchcolor', string>>
  ternary?: { z: string, x_vertex: 'left' | 'right' }
  marker_geometry?: ChartMarker[]
  /** 同层首个系列的 id 与各行从零起的绘制次序。每组均为散点，或均为平面柱。 */
  row_order?: { group: string; rows: number[] }
  /** 三维实体柱：x 与 y_column 定位置、y 为终值；face_inset 与相机 basis 同一单位。 */
  bar_volume?: ChartVolumeSurface & { y_column: string; cell_grid?: { shape: [number, number]; extent: [number, number, number, number]; scale: ChartPalette; depth_fraction?: number; manual_bins?: Record<'x' | 'y', { column: string; start: number; step: number }> }; height_colors?: string[]; width_fraction?: number; width_source?: string; stack_by?: 'comment' | 'all'; depth_axis?: 'secondary' }
  /** 三维盒内坐标平面上的柱；有 shape / shape_source 时画成实体。 */
  bar_plane?: ChartVolumeSurface & { axes: 'xy' | 'xz'; position: number; depth_width?: number; key_edge?: string } & ({ width_fraction: number } | { width_source: string })
  /** 误差棒跟随同轴同 x、y 的记号系列；band_fill 给出时上下限连成带，须 linestyle 为 none 且无 capsize。 */
  error_anchor?: { symbol: string, color?: 'edge', band_fill?: number | string }
  /** 用更早柱系列的柱顶代替点位；markers 与 stem_profiles 互斥。 */
  bar_anchor?: { series: string, gaps?: true, color?: 'edge' | 'face', order?: 'x', marker_edge?: string, markers?: ChartMarker[], stem_profiles?: ChartMarker[] }
  /** 以 (x, anchor_y) 为中心的小堆叠柱；indexed_stack 为同组堆叠、异组并排。 */
  anchored_stack?: { anchor_y: string; members: string[]; width_fraction: number; height_fraction: number; normalize: boolean }
  indexed_stack?: { group: string, span: number, span_steps?: number, x_mode?: 'row' | 'data', paint_order?: 'row' }
  band_gradient?: ChartBandGradient
  /** 旧色条的场景节点，重画的色条替换它。 */
  cbar_node?: string
  /** marker_stride：每 N 点画一个记号（并画末点）。marker_shading='sphere'：球状明暗记号。
   *  hatch_spacing_pt：阴影线间距（磅）。bar_width_fraction：柱宽占平均柱距。face_tint：边色按百分比刷白
   *  作填色。fill_opacity：只改填充透明度。cap_thickness='linewidth'：帽线与误差棒同宽。error_direction：
   *  误差画哪一侧。label：图元名，分组图例条目读它。 */
  style?: Partial<Record<Exclude<ChartSeriesStyleKey, 'visible' | 'hatch_spacing_pt'>, number | string>> & { visible?: boolean; hatch_spacing_pt?: number | Record<string, number> }
  /** 每行原始坐标的实际位移，单位为数据单位（类别轴为一个类别的间距）。 */
  point_offsets?: [number, number][]
  /** 两端点直线的箭头，head_pt 依次为两翼的宽与尖端到翼底的长（pt）。 */
  segment_heads?: {
    ends: (typeof contract.SEGMENT_END_VALUES)[number]
    type: (typeof contract.SEGMENT_HEAD_VALUES)[number]
    head_pt: [number, number]
    fill?: string
  }
  /** 按当前范围求端点。单个位置共用同一列，斜线按 x、y 顺序存斜率与截距。 */
  reference_line?: { x: number } | { y: number } | { slope: number; intercept: number }
}

/** 由来源算好、不重新统计的整体箱线图。y 依次存下须、下四分位数、中位数、上四分位数、上须。 */
interface SummaryBox {
  part: 'summary'
  width: number
  orientation?: 'horizontal'
  cap_width?: number
  median_width_ratio?: number
  outliers?: { column: string; markersize: number; markeredgewidth: number; color?: string; alpha?: number; marker?: ChartMarker }
}

export type GridEncoding = keyof typeof contract.GRID_CELL_BYTES
export type ChartGrid = (
  | { encoding?: undefined; values: (number | null)[][] }
  | { encoding: GridEncoding; values: string[] }
) & { labels?: string[][] }

export function floatGridRow(encoded: string, encoding: GridEncoding, maxCells: number = contract.MAX_JSON_NODES): (number | null)[] {
  const width = contract.GRID_CELL_BYTES[encoding]
  if (encoded.length > 4 * Math.ceil(width * maxCells / 3)) throw new RangeError('Oversized matrix row')
  const bytes = atob(encoded)
  if (!bytes.length || bytes.length % width || bytes.length / width > maxCells || btoa(bytes) !== encoded) {
    throw new RangeError('Invalid packed matrix row')
  }
  const data = new Uint8Array(bytes.length)
  for (let i = 0; i < bytes.length; i++) data[i] = bytes.charCodeAt(i)
  const view = new DataView(data.buffer)
  const row = new Array<number | null>(bytes.length / width)
  for (let i = 0; i < row.length; i++) {
    const value = width === 4 ? view.getFloat32(i * width, true) : view.getFloat64(i * width, true)
    if (value === Infinity || value === -Infinity) throw new RangeError('Infinite packed matrix cell')
    row[i] = Number.isNaN(value) ? null : value
  }
  return row
}

export interface ChartDataset {
  columns: Record<string, (number | string)[]>
  grids?: Record<string, ChartGrid>
}

export interface ChartModel {
  schema: string
  rev: number
  metric_compatible_fonts?: true
  default_fontfamily?: string
  long_minus?: boolean
  /** Baseline distance between the lines of any multi-line text, in multiples of its font size. */
  line_step?: number
  tick_label_arms?: { outward: number; inward: number }
  axes: ChartAxes[]
  range_views?: { overview: string, span: number, detail: string, date_caption?: string, resize_label?: { id: string, text: string } }[]
  translated_range?: { parent: string; child: string; dimension: 'x' | 'y'; offset: number }
  shared_x_ranges?: string[][]
  tables?: { id: string, node: string, axes?: string, number_format?: typeof contract.PAGE_TABLE_FORMAT, rect: number[], columns: string[], widths: number[], facecolor: string, merged_rows?: number[] }[]
  texts?: { id: string, node: string, text: string, x: number, y: number, fontsize: number, color: string, caption_parts?: (string | WorksheetCaptionPart)[], font_cell_edge?: 'top' | 'bottom', font_cell_anchor?: { axes: string; x: number; y: number }, base_tick_clearance?: { axes: string; unit_pt: number }, series_end?: string, end_at_right?: true, cell_value?: { column: string, row: number, number_format: WorksheetNumberFormat }, bar_value?: { series: string, row: number, end_label_column?: string, number_format?: WorksheetNumberFormat & { minus_sign?: '-' | '−' }, page_unit_pt?: number, at_end?: true, x_max_factor?: number }, clip_to_axes?: boolean, rotation_mode?: 'anchor', data_anchor?: { axes: string, x: number, y: number, space?: 'axes' } | { axes: string, sample: string, percentile: number, y: number, axis_fraction?: true, decimal_places?: number } | { axes: string, row: number, x_column: string, y_column: string, text_column: string }, band?: { edge: (typeof contract.PAGE_BAND_EDGE_VALUES)[number], em: number, baseline_em: number } }[]
  series: ChartSeries[]
  dataset: ChartDataset
  column_views?: Record<string, { column: string, start: number }>
  column_differences?: Record<string, [string, string]>
  column_metadata?: Record<string, { label?: string, unit?: string, comment?: string, parameter?: string, result?: true }>
  scene_digest: string
  data_digest: string
  engine: { matplotlib: string, numpy: string, tavotto: string }
}

export interface ChartLegendEntry {
  /** 用户确认的原始序（≥0、唯一）。 */
  index: number
  /** 确认预览里旧图例该条目的显示文字（随合同持久化，不运行时反推旧 SVG）。 */
  label: string
  /** 缺席 = custom（保持脚本原样示意）；在场 = follow_source（模型 series id）。 */
  series?: string
  /** 与首个示意叠放的系列，按图中绘制次序。网格中的柱色块可叠同轴散点和区间。 */
  overlay?: string[]
  /** none 只占位；colormap 画图像系列色标条。 */
  sample?: (typeof contract.LEGEND_SAMPLE_VALUES)[number]
  member?: number
  /** 从表头取条目文字；comment_separator 时为“注释+分隔符+列名”，不回落到 label。 */
  worksheet_label?: { column: string; include_unit: boolean; prefer_comment: boolean; comment_separator?: string }
  group_label?: true
  /** 这些柱全部隐藏时改用该锚定折线作示意。 */
  when_hidden?: string
  sample_style?: LegendSampleStyle
  members?: string[]
  box_orientation?: (typeof contract.LEGEND_BOX_ORIENTATION_VALUES)[number]
}

export interface ChartLegendBinding {
  /** 承载图例的坐标轴；缺省按条目引用的系列归属推断。 */
  axes?: string
  /** 图例 role 名（`legend:<id>`），进 chartmanifest。 */
  id: string
  /** 旧 SVG 图例区域节点 id（场景节点；不得与 entries 的 node 重复）。 */
  node: string
  /** [x, y, w, h] 场景用户单位（与 axes.rect 同基准；区域外接矩形左上角对齐 legend 盒左上角）。 */
  rect: [number, number, number, number]
  /** 文字宽高变化时固定的矩形角。旧绑定保留初始左上定位。 */
  label_metrics?: 'typographic'
  /** tabs：逐列向下填并按制表位对齐；stacked：名称写在示意下方。label_metrics='typographic' 按字体排版度
   *  量留行高。 */
  column_layout?: (typeof contract.LEGEND_COLUMN_LAYOUT_VALUES)[number]
  handle_height?: number
  /** Extra left, top, right and bottom row padding in font units. */
  row_padding?: Record<'clear' | 'painted', [number, number, number, number]>
  // 字号倍数。三种效果：条目全带 member 时只收画出框的右、下边；否则向外扩框；带 anchor 且无
  // handle_height / row_padding 时另让框角落在锚点上。
  /** Distance the frame extends beyond the anchored content box, in font units. */
  frame_outset?: number
  /** 矩形示意高占示意框比例；row_offset 为 [名称右移, 各行下移]；sample_box 为 [水平平移, 水平拉伸, 矩形
   *  高]，给出时矩形不用 sample_ink。 */
  sample_ink?: number
  row_offset?: [number, number]
  sample_box?: [number, number, number]
  /** 系列隐藏时收起其行；frame_over_keys：仅描边的框画在示意之上。 */
  follow_visibility?: boolean
  frame_over_keys?: boolean
  title_align?: 'left' | 'center' | 'right'
  /** Space between the title and the first entry, in font units. */
  title_gap?: number
  /** How the legend follows the plot when page texts resize it: 0 its top, 1 its bottom. */
  plot_align?: number
  /** A swatch behind every patch key; the key itself is drawn smaller by `inset`. */
  key_background?: { color: string; inset: number; rise?: number; edge?: { color: string; width: number } }
  anchor?: 'upper left' | 'upper right' | 'lower left' | 'lower right'
  entries: ChartLegendEntry[]
  grid_layout?: LegendGridLayout
}

export interface ChartBinding {
  model_rev: number
  scene_digest: string
  entries: { object: string, node: string }[]
  legend?: ChartLegendBinding[]
}

export interface ChartVerdict {
  ok: boolean
  code?: ChartErrorCode
}

const ID_RE = /^[a-z][a-z0-9_]{0,63}$/
const OBJECT_RE = /^(axes|series|text|table):([a-z][a-z0-9_]{0,63})$/
const SCHEMA_RE = /^tavotto\.chart-model\/(\d+)$/

// ---------------------------------------------------------------------------
// 与引擎侧 digest_of 逐字节同源的摘要：identityBytes（类型标记 + IEEE 754 位
// 模式，见 engine/chartmodel.py 的 identity_bytes——1 与 1.0 是同一个值，非整值
// 按 big-endian double 的 hex 记）+ 同步 sha256（跨语言合同，必须与 Python
// hashlib 逐位一致，不能加盐不能截断）。
// ---------------------------------------------------------------------------

const INT53 = 2 ** 53

const hexByte = Array.from({ length: 256 }, (_, b) => b.toString(16).padStart(2, '0'))
const hexWord = (n: number) => n.toString(16).padStart(8, '0')

/**
 * Python `sorted()` 按 Unicode code point 排；JS 默认 `.sort()` 按 UTF-16
 * code unit 排，astral 字符（如 😀）会排到 BMP 字符前面。摘要必须逐字节
 * 同源，所以这里显式按 code point 比较。
 */
function compareCodePoints(a: string, b: string): number {
  const ca = Array.from(a)
  const cb = Array.from(b)
  const n = Math.min(ca.length, cb.length)
  for (let i = 0; i < n; i++) {
    const d = ca[i].codePointAt(0)! - cb[i].codePointAt(0)!
    if (d !== 0) return d
  }
  return ca.length - cb.length
}

// identityBytes and digestOf consume the same canonical ASCII fragments.
// Reuse one double buffer per traversal, including nested grids and columns.
function writeIdentity(value: unknown, write: (part: string) => void) {
  const double = new DataView(new ArrayBuffer(8))
  const utf8 = new TextEncoder()
  function visit(item: unknown): void {
    if (item === null) return write('N')
    if (typeof item === 'boolean') return write(item ? 'T' : 'F')
    if (typeof item === 'number') {
      if (Number.isInteger(item) && Math.abs(item) < INT53) return write(`i${item};`)
      double.setFloat64(0, item)
      write('d')
      for (let i = 0; i < 8; i++) write(hexByte[double.getUint8(i)])
      return
    }
    if (typeof item === 'string') {
      const bytes = utf8.encode(item)
      write(`s${bytes.length}:`)
      for (const byte of bytes) write(hexByte[byte])
      return
    }
    if (Array.isArray(item)) {
      write('[')
      item.forEach(visit)
      return write(']')
    }
    if (typeof item === 'object') {
      write('{')
      for (const key of Object.keys(item).sort(compareCodePoints)) {
        visit(key)
        visit((item as Record<string, unknown>)[key])
      }
      return write('}')
    }
    throw new Error('identity: unsupported value')
  }
  visit(value)
}

export function identityBytes(value: unknown): string {
  const parts: string[] = []
  writeIdentity(value, part => parts.push(part))
  return parts.join('')
}

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
])

/** Feed ASCII directly into the SHA-256 block, without copying the whole worksheet. */
export function digestOf(value: unknown): string {
  const H = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  ])
  const block = new Uint8Array(64)
  const dv = new DataView(block.buffer)
  const w = new Uint32Array(64)
  const rr = (x: number, n: number) => (x >>> n) | (x << (32 - n))
  function compress() {
    for (let i = 0; i < 16; i++) w[i] = dv.getUint32(i * 4)
    for (let i = 16; i < 64; i++) {
      const s0 = rr(w[i - 15], 7) ^ rr(w[i - 15], 18) ^ (w[i - 15] >>> 3)
      const s1 = rr(w[i - 2], 17) ^ rr(w[i - 2], 19) ^ (w[i - 2] >>> 10)
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0
    }
    let [a, b, c, d, e, f, g, h] = H
    for (let i = 0; i < 64; i++) {
      const S1 = rr(e, 6) ^ rr(e, 11) ^ rr(e, 25)
      const ch = (e & f) ^ (~e & g)
      const t1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0
      const S0 = rr(a, 2) ^ rr(a, 13) ^ rr(a, 22)
      const maj = (a & b) ^ (a & c) ^ (b & c)
      const t2 = (S0 + maj) >>> 0
      h = g; g = f; f = e
      e = (d + t1) >>> 0
      d = c; c = b; b = a
      a = (t1 + t2) >>> 0
    }
    H[0] = (H[0] + a) >>> 0; H[1] = (H[1] + b) >>> 0; H[2] = (H[2] + c) >>> 0; H[3] = (H[3] + d) >>> 0
    H[4] = (H[4] + e) >>> 0; H[5] = (H[5] + f) >>> 0; H[6] = (H[6] + g) >>> 0; H[7] = (H[7] + h) >>> 0
  }

  let size = 0, used = 0
  writeIdentity(value, part => {
    size += part.length
    for (let i = 0; i < part.length; i++) {
      block[used++] = part.charCodeAt(i)
      if (used === 64) {
        compress()
        used = 0
      }
    }
  })

  // Padding needs one marker byte and a big-endian 64-bit length in bits.
  block[used++] = 0x80
  block.fill(0, used)
  if (used > 56) {
    compress()
    block.fill(0)
  }
  const bitLen = size * 8
  dv.setUint32(56, Math.floor(bitLen / 2 ** 32))
  dv.setUint32(60, bitLen >>> 0)
  compress()
  return Array.from(H, hexWord).join('')
}

function invalid(): ChartVerdict {
  return { ok: false, code: 'chart_model_invalid' }
}

function reject(code: ChartErrorCode): ChartVerdict {
  return { ok: false, code }
}

type ChartMarker = { shape: string; width: number; height: number; offset_y: number; offset_x?: number; stem_bounds?: [number, number]; stroke_width?: number; min_stroke?: number; interior?: 'open' | 'cross' | 'dot'; stroke_cap?: ChartDashStroke['capstyle']; stroke_join?: ChartStrokeJoin }

function isFiniteNumber(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

function validDashStroke(value: unknown, pageUnits = false): boolean {
  const stroke = value as ChartDashStroke & { unit_pt?: number }
  return keysAllowed(stroke, pageUnits ? contract.PAGE_DASH_STROKE_KEYS : contract.DASH_STROKE_KEYS)
    && (!('unit_pt' in stroke) || (isFiniteNumber(stroke.unit_pt) && stroke.unit_pt >= 0.001 && stroke.unit_pt <= 72))
    && oneOf(contract.DASH_CAPSTYLE_VALUES, stroke.capstyle)
    && keysAllowed(stroke.patterns, contract.DASH_STYLES_KEYS) && !!Object.keys(stroke.patterns).length
    && Object.values(stroke.patterns).every(d => Array.isArray(d) && d.length >= 2 && d.length <= 32
      && !(d.length % 2) && d.every(v => isFiniteNumber(v) && v > 0))
}

function validSpatialGrid(grid: ChartAxes['spatial_major_grid'], camera: NonNullable<ChartAxes['depth_projection']>['camera']): boolean {
  if (!camera || !grid || typeof grid !== 'object' || Array.isArray(grid)) return false
  const { projection, ...pen } = grid
  if (!validGridPen(pen)) return false
  if (!('projection' in grid)) return true
  if (!keysAllowed(projection, contract.GRID_PROJECTION_KEYS)
    || ('dash_stroke' in projection && !validDashStroke(projection.dash_stroke))
    || ['back_planes', 'floor_plane', 'base_xy_axes', 'floor_axes', 'z_grid_faces'].some(k => k in camera)) return false
  const { faces, depth, depth_color: ink } = projection
  return Array.isArray(faces) && faces.length > 0 && faces.every(f => oneOf(contract.PROJECTED_GRID_FACE_VALUES, f))
    && new Set(faces).size === faces.length && faces.includes('sections') === !!camera.planes.length
    && typeof depth === 'boolean' && (!depth || faces.some(f => f !== 'sections'))
    && (!('depth_color' in projection) || (depth && isRgb(ink)))
}

function validGridPen(value: unknown): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const line = value as ChartGridPen
  return keysAllowed(line, contract.GRID_PEN_KEYS)
    && typeof line.visible === 'boolean' && isRgb(line.color)
    && oneOf(contract.GRID_LINESTYLE_VALUES, line.linestyle) && isFiniteNumber(line.linewidth) && line.linewidth >= 0
}

function validMarkers(value: unknown, line = false): value is ChartMarker[] {
  return Array.isArray(value) && value.length > 0 && value.length <= 1024 && value.every(m =>
    keysAllowed(m, contract.GROUP_MARKER_KEYS)
    && (line || !('stroke_cap' in m || 'stroke_join' in m))
    && (!('stroke_cap' in m) || oneOf(contract.LINE_CAP_VALUES, m.stroke_cap))
    && (!('stroke_join' in m) || oneOf(contract.STROKE_JOIN_VALUES, m.stroke_join))
    && ('interior' in m
      ? line && oneOf(contract.MARKER_INTERIOR_VALUES, m.interior) && oneOf(contract.INTERIOR_MARKER_SHAPE_VALUES, m.shape) && 'stroke_width' in m
      : 'stroke_cap' in m && (m.shape === '+' || m.shape === 'x') ? !('stroke_width' in m)
        : 'stroke_width' in m ? m.shape === '*' || oneOf(contract.STROKED_MARKER_SHAPE_VALUES, m.shape)
        : oneOf(contract.FILLED_MARKER_SHAPE_VALUES, m.shape))
    && (!('stroke_width' in m) || (isFiniteNumber(m.stroke_width) && m.stroke_width > 0 && m.stroke_width <= 1))
    && (!('min_stroke' in m) || ('stroke_width' in m && isFiniteNumber(m.min_stroke) && m.min_stroke > 0 && m.min_stroke <= 1))
    && [m.width, m.height].every(v => isFiniteNumber(v) && v > 0 && v <= 10)
    && (!('offset_x' in m) || (isFiniteNumber(m.offset_x) && Math.abs(m.offset_x) <= 10))
    && (!('stem_bounds' in m) || (Array.isArray(m.stem_bounds) && m.stem_bounds.length === 2 &&
      m.stem_bounds.every(isFiniteNumber) && m.stem_bounds[0] >= -10 && m.stem_bounds[0] <= 0 &&
      m.stem_bounds[1] >= 0 && m.stem_bounds[1] <= 10))
    && isFiniteNumber(m.offset_y) && Math.abs(m.offset_y) <= 10)
}

/** 页面文字逐段样式；与 chartmodel.py `_validate_text_runs` 同一套判据。 */
function validTextRuns(value: unknown): boolean {
  const runs = value as Record<string, unknown>
  if (!keysAllowed(runs, ['lines', 'follow', 'color', 'pitch'])) return false
  if ('pitch' in runs
    && !(Array.isArray(runs.pitch) && runs.pitch.every(step => isFiniteNumber(step) && step > 0))) return false
  if (typeof runs.follow !== 'boolean' || !isRgb(runs.color)) return false
  const { lines } = runs
  return Array.isArray(lines) && lines.every(line => Array.isArray(line) && line.every(run =>
    keysAllowed<Record<string, unknown>>(run, contract.TEXT_RUN_KEYS)
    && typeof run.text === 'string'
    && (!('weight' in run) || run.weight === 'bold')
    && (!('style' in run) || run.style === 'italic')
    && (!('underline' in run) || run.underline === true)
    && (!('color' in run) || isRgb(run.color))
    && (!('family' in run) || (typeof run.family === 'string' && run.family !== ''))
    && (!('scale' in run) || (isFiniteNumber(run.scale) && run.scale > 0))))
}

function keysAllowed<T>(obj: T, allowed: readonly string[]): obj is T & object {
  // Empty arrays and primitive numbers have no enumerable keys, but neither
  // represents a JSON object. Guard before membership checks on nested data.
  return typeof obj === 'object' && obj !== null && !Array.isArray(obj)
    && Object.keys(obj).every(k => allowed.includes(k))
}

/** Header references shared by axis titles, projected titles, group ticks and page text. */
export function worksheetCaptionParts(model: ChartModel): WorksheetCaptionPart[] {
  const parts = (model.texts ?? []).flatMap(title => title.caption_parts ?? [])
  for (const axis of model.axes) {
    parts.push(...Object.values(axis.axis_label_links ?? {}))
    for (const title of axis.spatial_titles ?? []) if (title.worksheet_label) parts.push(title.worksheet_label)
    for (const source of Object.values(axis.row_tick_labels ?? {})) if (Array.isArray(source)) parts.push(...source)
  }
  return parts.filter((part): part is WorksheetCaptionPart => typeof part !== 'string')
}

/** 与引擎侧 validate_model 同一判据（闭集、有限数、摘要一致性、唯一 id）。 */
function isWorksheetCaptionPart(value: unknown): value is WorksheetCaptionPart {
  const part = value as Partial<WorksheetCaptionPart> | null
  return keysAllowed(part, contract.CAPTION_FIELD_KEYS)
    && typeof part.column === 'string' && !!part.column
    && typeof part.fallback === 'string' && !!part.fallback
    && typeof part.include_unit === 'boolean' && typeof part.prefer_comment === 'boolean'
}

function validRowOrder(series: ChartSeries[], columns: Record<string, unknown[]>, axes: Map<string, ChartAxes>): boolean {
  const blocks = new Map<string, number[]>()
  for (const [i, sr] of series.entries()) {
    if (!('row_order' in sr)) continue
    const spec = sr.row_order
    const fields = 'point_offsets' in sr ? contract.OFFSET_POINT_KEYS : contract.ROW_ORDER_SERIES_KEYS
    if (sr.kind === 'bar') {
      const axis = axes.get(sr.axes)!
      if (!keysAllowed(sr, contract.PLAIN_BAR_SERIES_KEYS) || 'depth_projection' in axis
        || !['numeric', 'categorical'].includes(axis.kind ?? 'numeric')) return false
    } else if (sr.kind !== 'scatter' || !keysAllowed(sr, fields)) return false
    if (!keysAllowed(spec, contract.ROW_ORDER_KEYS)
      || typeof spec.group !== 'string'
      || 'marker_stride' in (sr.style ?? {}) || 'marker_shading' in (sr.style ?? {})
      || !Array.isArray(spec.rows) || !spec.rows.length || spec.rows.length !== columns[sr.y].length) return false
    if (!blocks.has(spec.group)) blocks.set(spec.group, [])
    blocks.get(spec.group)!.push(i)
  }
  for (const [head, block] of blocks) {
    const first = series[block[0]]
    if (block.length < 2 || first.id !== head) return false
    const count = block.reduce((n, i) => n + series[i].row_order!.rows.length, 0)
    const seen = new Set<number>()
    for (const [offset, i] of block.entries()) {
      if (i !== block[0] + offset || series[i].axes !== first.axes || series[i].kind !== first.kind) return false
      let previous = -1
      for (const rank of series[i].row_order!.rows) {
        if (!Number.isInteger(rank) || rank <= previous || rank >= count || seen.has(rank)) return false
        seen.add(rank)
        previous = rank
      }
    }
  }
  return true
}

export function validateChartModel(model: unknown): ChartVerdict {
  const m = model as Record<string, unknown>
  if (!keysAllowed(m, contract.MODEL_KEYS)) return invalid()
  const schema = typeof m.schema === 'string' && SCHEMA_RE.exec(m.schema)
  if (!schema) return invalid()
  const major = Number(schema[1])
  if (major > contract.SUPPORTED_MAJOR) return reject('chart_model_unsupported')
  if (typeof m.rev !== 'number' || !Number.isInteger(m.rev) || m.rev < 1) return invalid()
  if ('metric_compatible_fonts' in m && m.metric_compatible_fonts !== true) return invalid()
  if ('default_fontfamily' in m && (typeof m.default_fontfamily !== 'string' || !m.default_fontfamily)) return invalid()
  if ('long_minus' in m && typeof m.long_minus !== 'boolean') return invalid()
  if ('line_step' in m && !(isFiniteNumber(m.line_step) && m.line_step > 0 && m.line_step <= 10)) return invalid()
  if ('tick_label_arms' in m) {
    const arms = m.tick_label_arms
    if (!arms || typeof arms !== 'object' || Object.keys(arms).length !== 2
      || !['outward', 'inward'].every((k) => Number.isFinite((arms as Record<string, unknown>)[k]) && ((arms as Record<string, number>)[k]) >= 0)) return invalid()
  }

  const axes = m.axes
  if (!Array.isArray(axes) || axes.length === 0) return invalid()
  const axesById = new Map<string, ChartAxes>()
  const volumeAxes = new Set(Array.isArray(m.series)
    ? m.series.filter(s => s && typeof s === 'object' && ('bar_volume' in s || 'height_surface' in s || (s.bar_plane && typeof s.bar_plane === 'object' && ('shape' in s.bar_plane || 'shape_source' in s.bar_plane)))).map(s => s.axes)
    : [])
  const pairedHosts = new Set<string>()
  for (const raw of axes) {
    const ax = raw as Record<string, unknown>
    if (!keysAllowed(ax, contract.AXES_KEYS)) return invalid()
    if ('collapse_hidden_columns' in ax && typeof ax.collapse_hidden_columns !== 'boolean') return invalid()
    if ('data_visible' in ax && typeof ax.data_visible !== 'boolean') return invalid()
    if (('xlabel' in ax && typeof ax.xlabel !== 'string') || ('ylabel' in ax && typeof ax.ylabel !== 'string')) return invalid()
    if ('axis_label_links' in ax) {
      const links = ax.axis_label_links
      if (!keysAllowed(links, contract.XY_KEYS)
        || !Object.keys(links).length) return invalid()
      for (const [dim, part] of Object.entries(links)) {
        if (!isWorksheetCaptionPart(part) || typeof ax[dim + 'label'] !== 'string'
          || (dim === 'x' && 'right_y_of' in ax)) return invalid()
      }
    }
    if ('spatial_titles' in ax) {
      const titles = ax.spatial_titles as ChartAxes['spatial_titles']
      if (!(ax.depth_projection as ChartAxes['depth_projection'])?.camera || !Array.isArray(titles) || !titles.length || titles.length > 6) return invalid()
      for (const t of titles) {
        if (!keysAllowed(t, contract.SPATIAL_TITLE_KEYS)
          || ('worksheet_label' in t && (!isWorksheetCaptionPart(t.worksheet_label) || 'header' in t || 'column' in t))
          || !oneOf(contract.SPATIAL_TITLE_AXIS_VALUES, t.axis) || typeof t.text !== 'string' || typeof t.visible !== 'boolean'
          || ('orientation' in t && (!oneOf(contract.SPATIAL_TITLE_ORIENTATION_VALUES, t.orientation)
            || !(ax.depth_projection as ChartAxes['depth_projection'])?.camera?.spatial_ticks || !Array.isArray(t.sides)
            || ((ax.depth_projection as ChartAxes['depth_projection'])?.camera?.floor_axes
              ? !['x', 'z'].includes(t.axis) || !t.sides.every(v => v === 0 || v === 1) || t.sides[t.axis === 'x' ? 0 : 1] !== 0
              : !t.sides.includes('front') || !t.sides.includes('back'))))
          || !isFiniteNumber(t.fontsize) || t.fontsize <= 0 || t.fontsize > 32767 || !isFiniteNumber(t.rotation) || !isFiniteNumber(t.tick_gap) || t.tick_gap < 0
          || ('tick_fontsize' in t && (!isFiniteNumber(t.tick_fontsize) || t.tick_fontsize <= 0 || t.tick_fontsize > 32767))
          || !Array.isArray(t.sides) || t.sides.length !== 2 || !t.sides.every(v => oneOf(contract.CAMERA_SIDE_VALUES, v) || (isFiniteNumber(v) && v >= 0 && v <= 1))
          || !Array.isArray(t.offset_em) || t.offset_em.length !== 2 || !t.offset_em.every(isFiniteNumber)
          || (('column' in t || 'header' in t) && (typeof t.column !== 'string' || !t.column.length || !t.header || !oneOf(contract.WORKSHEET_HEADER_VALUES, t.header)))) return invalid()
      }
    }
    if ('depth_projection' in ax) {
      const p = ax.depth_projection as ChartAxes['depth_projection']
      if (!keysAllowed(p, contract.DEPTH_PROJECTION_KEYS)
        || !(p.camera ? [p.limits] : [p.limits, p.offset]).every(pair => Array.isArray(pair) && pair.length === 2 && pair.every(isFiniteNumber))
        || p.limits[0] >= p.limits[1] || !Number.isFinite(p.limits[1] - p.limits[0])
        || !isFiniteNumber(p.step) || p.step <= 0 || (p.limits[1] - p.limits[0]) / p.step > 1000
        || !p.limits.every(v => Number.isFinite(v / p.step)) || (('source' in p || !p.camera) && !oneOf(contract.WORKSHEET_HEADER_VALUES, p.source as string))
        || ('labels_in_plane' in p && p.labels_in_plane !== true)
        || ('plane_titles' in p && !(typeof p.plane_titles === 'object' && p.plane_titles !== null && !Array.isArray(p.plane_titles)
          && Object.values(p.plane_titles).every(c => Array.isArray(c) && c.length === 2 && c.every(isFiniteNumber))))
        || ((ax.kind ?? 'numeric') !== 'numeric' && !(ax.kind === 'categorical' && p.camera && volumeAxes.has(ax.id))) || 'y_stack' in ax || 'right_y_of' in ax) return invalid()
      if ('secondary_z' in p) {
        const z = p.secondary_z
        if (!p.camera?.axis_edges || !keysAllowed(z, contract.SECONDARY_DEPTH_AXIS_KEYS) ||
          ('minor_count' in z && (!p.camera.spatial_ticks?.minor || !Number.isInteger(z.minor_count) || z.minor_count! < 0 || z.minor_count! > 255)) ||
          !Array.isArray(z.limits) || z.limits.length !== 2 || !z.limits.every(isFiniteNumber) ||
          !isFiniteNumber(z.step) || z.step <= 0 || z.limits[0] >= z.limits[1] ||
          (z.limits[1] - z.limits[0]) / z.step > 1000 || !z.limits.every(v => Number.isFinite(v / z.step)) ||
          !Array.isArray(z.sides) || z.sides.length !== 2 || !z.sides.every(s => oneOf(contract.CAMERA_SIDE_VALUES, s)) ||
          (p.camera.spatial_ticks && z.sides[0] === z.sides[1])) return invalid()
      }
      if ('camera' in p) {
        const camera = p.camera
        const vector = (v: unknown, n: number) => Array.isArray(v) && v.length === n && v.every(num => isFiniteNumber(num) && Math.abs(num) <= 100)
        if (!keysAllowed(camera, contract.ORTHOGRAPHIC_CAMERA_KEYS)
          || ('back_planes' in camera && (!camera.back_planes || !camera.axis_edges
            || !keysAllowed(camera.back_planes, contract.CAMERA_BACKPLANES_KEYS) || !Object.keys(camera.back_planes).length
            || Object.values(camera.back_planes).some(ink => typeof ink !== 'string' || (ink !== 'none' && !/^#[a-fA-F0-9]{8}$/.test(ink)))))
          || ('floor_plane' in camera && !oneOf(contract.FLOOR_PLANE_VALUES, camera.floor_plane))
          || ('side_wall' in camera && (camera.side_wall !== true || 'back_planes' in camera))
          || ('light' in camera && (!keysAllowed(camera.light, contract.DIRECTIONAL_LIGHT_KEYS) || !vector(camera.light.direction, 3) || camera.light.direction.some(v => Math.abs(v) > 1) || Math.abs(Math.hypot(...camera.light.direction) - 1) > 1e-6 || !vector(camera.light.rgb, 3) || camera.light.rgb.some(v => v < 0 || v > 1)))
          || ('clip_margin' in camera && (!('clip_volume' in camera) || !isFiniteNumber(camera.clip_margin) || camera.clip_margin < 0))
          || ('z_grid_faces' in camera && (!camera.axis_edges || !Array.isArray(camera.z_grid_faces) || camera.z_grid_faces.some(f => !oneOf(contract.Z_GRID_FACE_VALUES, f)) || new Set(camera.z_grid_faces).size !== camera.z_grid_faces.length))
          || ('axis_edges' in camera && (!Array.isArray(camera.axis_edges) || camera.axis_edges.length !== 3 || camera.axis_edges.some(pair =>
            !Array.isArray(pair) || pair.length !== 2 || !oneOf(contract.CAMERA_SIDE_VALUES, pair[0])
            || (!oneOf(contract.CAMERA_SIDE_VALUES, pair[1]) && !(camera.spatial_ticks?.edges && (pair[1] === 0 || pair[1] === 1))))))
          || ('depth_labels' in camera && typeof camera.depth_labels !== 'boolean')
          || ('front_ticks' in camera && (camera.depth_labels !== false
            || !keysAllowed(camera.front_ticks, ['length', 'clearance'])
            || ![camera.front_ticks?.length, camera.front_ticks?.clearance].every(v => isFiniteNumber(v) && v > 0)))
          || ('marker_scale' in camera && (!('clip_volume' in camera) || !isFiniteNumber(camera.marker_scale) || camera.marker_scale <= 0))
          || ('clip_volume' in camera && (!Array.isArray(camera.clip_volume) || camera.clip_volume.length !== 3
            || !camera.clip_volume.every(v => Array.isArray(v) && v.length === 2 && v.every(isFiniteNumber) && v[0] < v[1])))
          || ('perspective' in camera && (!keysAllowed(camera.perspective, contract.PERSPECTIVE_CAMERA_KEYS)
            || !isFiniteNumber(camera.perspective.distance) || camera.perspective.distance <= 0
            || !Array.isArray(camera.perspective.clip) || camera.perspective.clip.length !== 2
            || !camera.perspective.clip.every(isFiniteNumber) || !(0 < camera.perspective.clip[0] && camera.perspective.clip[0] < camera.perspective.clip[1])))
          || ('view' in camera && (!keysAllowed(camera.view, contract.ORTHOGRAPHIC_VIEW_KEYS)
            || !isFiniteNumber(camera.view.elev) || Math.abs(camera.view.elev) > 90
            || !isFiniteNumber(camera.view.azim) || Math.abs(camera.view.azim) > 180
            || !isFiniteNumber(camera.view.roll) || Math.abs(camera.view.roll) > 180))
          || ['offset', 'edges', 'grid_planes', 'floor_fill'].some(key => key in p)
          || !Array.isArray(camera.basis) || camera.basis.length !== 3 || !camera.basis.every(v => vector(v, 3))
          || !vector(camera.anchor, 2) || !vector(camera.extent, 2) || camera.extent.some(v => v < 0.0001)
          || (('group_source' in camera || 'palette' in camera) && (!oneOf(contract.CAMERA_GROUP_SOURCE_VALUES, camera.group_source ?? '') || !Array.isArray(camera.palette) || !camera.palette.length || camera.palette.length > 1024 || !camera.palette.every(isRgb)))
          || (camera.floor !== 'none' && !isRgb(camera.floor)) || !Array.isArray(camera.planes) || camera.planes.length > 1000
          || !camera.planes.every(plane => keysAllowed(plane, contract.CAMERA_PLANE_KEYS) && (('value' in plane) !== ('fraction' in plane)) && isFiniteNumber('value' in plane ? plane.value : plane.fraction) && (plane.color === 'none' || isRgb(plane.color)))) return invalid()
        if ('floor_axes' in camera) {
          const f = camera.floor_axes
          if (!keysAllowed(f, contract.FIXED_FLOOR_AXES_KEYS) || camera.axis_edges || !camera.spatial_ticks || camera.floor_plane
            || !oneOf(contract.FLOOR_X_LABELS_VALUES, f.x_labels) || ![f.x, f.z].every(s => Array.isArray(s) && s.length === 2 && s.every(v => oneOf(contract.FLOOR_SIDE_CONTENT_VALUES, v)))
            || !Array.isArray(f.grid) || !f.grid.every(d => oneOf(contract.FLOOR_GRID_VALUES, d)) || new Set(f.grid).size !== f.grid.length
            || ('frame' in f && typeof f.frame !== 'boolean')
            || ('headers' in f && (!Array.isArray(f.headers) || !f.headers.length || f.headers.length > 1000
              || !f.headers.every(h => keysAllowed(h, contract.DEPTH_LABEL_KEYS) && typeof h.column === 'string' && h.column && typeof h.fallback === 'string' && h.fallback)))) return invalid()
        }
        if ('base_xy_axes' in camera && (camera.base_xy_axes !== true || !camera.spatial_ticks || camera.floor_axes || camera.axis_edges)) return invalid()
        if ('spatial_ticks' in camera) {
          const t = camera.spatial_ticks
          if ((!camera.floor_axes && !camera.axis_edges && !camera.base_xy_axes) || camera.axis_edges?.some(pair => pair[0] === pair[1])
            || !keysAllowed(t, contract.PROJECTED_TICKS_KEYS)
            || !isFiniteNumber(t.length) || t.length < 0 || t.length > 6553.5
            || typeof t.inward !== 'boolean' || typeof t.outward !== 'boolean' || typeof t.marks_in_plane !== 'boolean' || typeof t.labels_in_plane !== 'boolean'
            || (t.labels !== 'numeric' && !(t.labels === 'auto_numeric' && camera.axis_edges) && t.labels !== (camera.base_xy_axes ? 'degrees_minutes' : 'worksheet'))) return invalid()
          if ('edges' in t && (!camera.axis_edges || p.secondary_z || camera.z_grid_faces || camera.back_planes
            || 'depth_labels' in camera || camera.floor_plane || !Array.isArray(t.edges) || t.edges.length !== 3
            || t.edges.some(pair => !Array.isArray(pair) || pair.length !== 2
              || !oneOf(contract.AXIS_EDGE_LINE_VALUES, pair[0]) || !oneOf(contract.AXIS_EDGE_PARTNER_VALUES, pair[1]))
            || !t.edges.some(pair => pair[0] === 'both'))) return invalid()
          if ('minor' in t) {
            const m = t.minor
            if ((!camera.axis_edges && !camera.floor_axes) || !keysAllowed(m, contract.MINOR_TICKS_KEYS)
              || !isFiniteNumber(m.length) || m.length < 0 || m.length > 6553.5
              || typeof m.inward !== 'boolean' || typeof m.outward !== 'boolean'
              || !Number.isInteger(m.depth_count) || m.depth_count < 0 || m.depth_count > 255) return invalid()
          }
        }
        if ('clip_volume' in camera || 'axis_edges' in camera || 'floor_axes' in camera || 'base_xy_axes' in camera || volumeAxes.has(ax.id)) {
          const [[a, b, c], [d, e, f], [g, h, i]] = camera.basis
          const det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
          const norms = camera.basis.reduce((n, row) => n * Math.max(...row.map(Math.abs)), 1)
          if (Math.abs(det) <= 1e-12 * norms) return invalid()
        }
      }
      if ('grid_planes' in p && (!Array.isArray(p.grid_planes) || !p.grid_planes.every(v => oneOf(contract.GRID_PLANE_VALUES, v)) || new Set(p.grid_planes).size !== p.grid_planes.length)) return invalid()
      if ('floor_fill' in p && !isRgb(p.floor_fill)) return invalid()
      if ('edges' in p) {
        if (!keysAllowed(p.edges, contract.DEPTH_EDGES_KEYS)) return invalid()
        for (const side of ['near', 'far'] as const) {
          const edge = p.edges[side]
          if (!keysAllowed(edge, contract.DEPTH_EDGE_KEYS)
            || typeof edge.visible !== 'boolean' || ![edge.color, edge.label_color].every(isRgb)
            || ![edge.linewidth, edge.length, edge.label_size].every(v => isFiniteNumber(v) && v >= 0)) return invalid()
          if ('label_shift_em' in edge && (!Array.isArray(edge.label_shift_em) || edge.label_shift_em.length !== 2
            || !edge.label_shift_em.every(isFiniteNumber))) return invalid()
        }
      }
    }
    if (typeof ax.id !== 'string' || !ID_RE.test(ax.id)) return invalid()
    if (axesById.has(ax.id)) return reject('chart_duplicate_id')
    for (const key of ['bar_frame', 'line_frame']) {
      if (!(key in ax)) continue
      const frame = ax[key] as Partial<NonNullable<ChartAxes['bar_frame']>> | null
      if (!keysAllowed(frame, contract.PLOT_FRAME_KEYS)
        || typeof frame.clip_to_frame !== 'boolean' || typeof frame.above_axes !== 'boolean') return invalid()
    }
    if ('clipped_spines' in ax) {
      const sides = ax.clipped_spines
      if (!Array.isArray(sides) || new Set(sides).size !== sides.length
        || !sides.every(side => oneOf(contract.SPINE_SIDE_VALUES, side))
        || oneOf(['polar', 'ternary'], ax.kind) || 'frame_stroke' in ax) return invalid()
    }
    if ('grid_x_over_y' in ax && ax.grid_x_over_y !== true) return invalid()
    if ('axis_paint' in ax) {
      const painted = ax.axis_paint
      if (!Array.isArray(painted) || oneOf(['polar', 'ternary'], ax.kind) || 'frame_stroke' in ax
        || !painted.every(entry => keysAllowed(entry, contract.AXIS_PAINT_KEYS)
          && oneOf(contract.SPINE_SIDE_VALUES, entry.side) && oneOf(contract.LINE_CAP_VALUES, entry.cap))
        || new Set(painted.map(entry => entry.side)).size !== painted.length) return invalid()
    }
    if ('tick_label_baseline' in ax) {
      const below = ax.tick_label_baseline as Partial<NonNullable<ChartAxes['tick_label_baseline']>> | null
      if (!keysAllowed(below, contract.TICK_BASELINE_KEYS) || oneOf(['polar', 'ternary'], ax.kind)
        || !isFiniteNumber(below.x) || below.x < 0
        || ('dx' in below && !isFiniteNumber(below.dx))
        || ('align' in below && !oneOf(contract.TITLE_ALIGN_HA_VALUES, below.align))) return invalid()
    }
    if ('tick_label_shift' in ax) {
      const shifts = ax.tick_label_shift
      if (!keysAllowed(shifts, contract.XY_KEYS)
        || !Object.values(shifts).every(pair => Array.isArray(pair) && pair.length === 2 && pair.every(isFiniteNumber))) return invalid()
    }
    if ('tick_label_pad' in ax) {
      const pad = ax.tick_label_pad
      if (!keysAllowed(pad, contract.XY_KEYS)) return invalid()
      for (const [dim, value] of Object.entries(pad)) {
        if (isFiniteNumber(value)) continue
        if (!keysAllowed(value, contract.TICK_LABEL_CLEARANCE_KEYS)
          || ('anchor' in value && (dim !== 'x' || !oneOf(contract.TICK_LABEL_ANCHOR_VALUES, value.anchor)))
          || !isFiniteNumber(value.outward) || value.outward < 0 || !isFiniteNumber(value.inward) || value.inward < 0) return invalid()
      }
    }
    for (const key of ['x_axis_at_y_min', 'y_axis_at_x_min']) {
      if (!(key in ax)) continue
      const edges = ax[key] as Partial<NonNullable<ChartAxes['x_axis_at_y_min']>> | null
      if (!keysAllowed(edges, contract.ANCHORED_AXIS_KEYS)) return invalid()
      for (const pen of [edges.lower, edges.upper]) {
        if (!keysAllowed(pen, contract.AXIS_PEN_KEYS) || ('labels' in pen && typeof pen.labels !== 'boolean') || typeof pen.visible !== 'boolean' ||
          !isFiniteNumber(pen.linewidth) || pen.linewidth < 0 || !isRgb(pen.color)) return invalid()
      }
    }
    if ('rotation' in ax && (!isFiniteNumber(ax.rotation) || Math.abs(ax.rotation) > 180 ||
      (ax.kind ?? 'numeric') !== 'numeric' || 'right_y_of' in ax || 'depth_projection' in ax)) return invalid()
    if ('y_axis_side' in ax && (!oneOf(contract.Y_AXIS_SIDE_VALUES, ax.y_axis_side) || 'right_y_of' in ax)) return invalid()
    if ('right_y_of' in ax) {
      const hostId = ax.right_y_of
      const host = typeof hostId === 'string' ? axesById.get(hostId) : undefined
      if (typeof hostId !== 'string' || !host || pairedHosts.has(hostId) || 'right_y_of' in host || ('depth_projection' in host && !host.depth_projection?.camera) ||
        !['numeric', 'categorical'].includes(host.kind ?? 'numeric') ||
        (['rect', 'xlim', 'xscale', 'invert_x', 'kind', 'category_column', 'categories'] as const).some(k =>
          JSON.stringify(ax[k]) !== JSON.stringify(host[k]))) return invalid()
      pairedHosts.add(hostId)
    }
    axesById.set(ax.id, raw as ChartAxes)
    const numericTickLabels = (dim: string, divided = false) => {
      const has = (key: string) => ax[key] && typeof ax[key] === 'object' && dim in (ax[key] as object)
      if (['calendar_ticks', 'tick_columns', 'row_tick_labels', 'fixed_ticks'].some(has)) return false
      const kind = ax.kind ?? 'numeric'
      const scale = ax[dim + 'scale']
      if (divided) {
        const numeric = kind === 'numeric' || (kind === 'categorical' && dim === 'y')
        return numeric && (scale === 'linear' || scale === 'log') &&
          !(dim === 'y' && 'y_category_column' in ax) && !(dim === 'x' && 'right_y_of' in ax)
      }
      return kind === 'numeric' && scale === 'linear' && !has('linear_ticks') && !has('secondary_ticks') &&
        !(Array.isArray(ax.mirrored_tick_labels) && ax.mirrored_tick_labels.includes(dim))
    }
    if ('tick_divisors' in ax) {
      const factors = ax.tick_divisors
      if (!keysAllowed(factors, contract.TICK_DIVISOR_KEYS) || !Object.keys(factors).length) return invalid()
      for (const [side, factor] of Object.entries(factors)) {
        const dim = side === 'top' ? 'x' : side === 'right' ? 'y' : side
        if (dim !== side && (!ax.secondary_ticks || typeof ax.secondary_ticks !== 'object' || !Object.hasOwn(ax.secondary_ticks, dim))) return invalid()
        if (!numericTickLabels(dim, true) || !isFiniteNumber(factor) || !factor) return invalid()
      }
    }
    if ('hidden_bound_labels' in ax) {
      const bounds = ax.hidden_bound_labels
      if (!keysAllowed(bounds, contract.XY_KEYS)) return invalid()
      for (const [dim, hidden] of Object.entries(bounds)) {
        if (!numericTickLabels(dim) || !Array.isArray(hidden) || !(hidden.length === 1 && ['lower', 'upper'].includes(hidden[0])
          || hidden.length === 2 && hidden[0] === 'lower' && hidden[1] === 'upper')) return invalid()
      }
    }
    for (const key of ['fixed_ticks', 'opposite_ticks'] as const) {
      if (!(key in ax)) continue
      const fixed = ax[key]
      if (!keysAllowed(fixed, contract.XY_KEYS) || !Object.keys(fixed).length || (ax.kind ?? 'numeric') !== 'numeric') return invalid()
      for (const [dim, spec] of Object.entries(fixed)) {
        const scale = ax[dim + 'scale']
        const has = (k: string) => ax[k] && typeof ax[k] === 'object' && dim in (ax[k] as object)
        if (!keysAllowed(spec, contract.FIXED_TICK_KEYS)) return invalid()
        if (key === 'opposite_ticks') {
          if (!has('secondary_ticks')) return invalid()
        } else if ((scale !== 'linear' && scale !== 'log')
          || ['linear_ticks', 'log_ticks', 'calendar_ticks', 'tick_columns', 'row_tick_labels'].some(has)
          || (has('secondary_ticks') && !has('opposite_ticks'))) return invalid()
        const positions = new Set<number>()
        for (const kind of ['major', 'minor'] as const) {
          const ticks = spec[kind]
          if (!Array.isArray(ticks) || ticks.length > 2048 || (kind === 'major' && !ticks.length)) return invalid()
          let previous = -Infinity
          for (const tick of ticks) {
            if (kind === 'major' && (!keysAllowed(tick, contract.NAMED_TICK_KEYS) || typeof tick.label !== 'string')) return invalid()
            const value = kind === 'major' ? tick.value : tick
            if (!isFiniteNumber(value) || (scale === 'log' && value <= 0) || value <= previous || positions.has(value)) return invalid()
            previous = value
            positions.add(value)
          }
        }
      }
    }
    if ('named_ticks' in ax) {
      const named = ax.named_ticks
      if (!keysAllowed(named, contract.XY_KEYS)) return invalid()
      for (const [dim, ticks] of Object.entries(named)) {
        if (!numericTickLabels(dim) || !Array.isArray(ticks) || !ticks.length) return invalid()
        const positions = new Set<number>()
        for (const tick of ticks) {
          if (!keysAllowed(tick, contract.NAMED_TICK_KEYS) || !isFiniteNumber(tick.value) ||
            typeof tick.label !== 'string' || positions.has(tick.value)) return invalid()
          positions.add(tick.value)
        }
      }
    }
    if ('direction_arrows' in ax) {
      const arrows = ax.direction_arrows
      if (!Array.isArray(arrows) || !arrows.length || arrows.length > 256) return invalid()
      const linkedAxes = new Set<string>()
      for (const arrow of arrows) {
        if (!keysAllowed(arrow, contract.DIRECTION_ARROW_KEYS) || !validGridPen(arrow.pen)) return invalid()
        if ('space' in arrow && (!oneOf(contract.ARROW_SPACE_VALUES, arrow.space) || 'tick_axis' in arrow
          || (ax.kind ?? 'numeric') !== 'numeric' || ax.xscale !== 'linear' || ax.yscale !== 'linear'
          || 'depth_projection' in ax)) return invalid()
        if ('tick_axis' in arrow) {
          const dim = arrow.tick_axis
          if (!oneOf(contract.COMPONENT_LAYOUT_VALUES, ax.component_layout) || (dim !== 'x' && dim !== 'y' && dim !== 'z') || linkedAxes.has(dim)) return invalid()
          linkedAxes.add(dim)
        }
        for (const key of ['start', 'end', 'head_pt']) {
          const pair = arrow[key]
          if (!Array.isArray(pair) || pair.length !== 2 || !pair.every(isFiniteNumber)) return invalid()
          if (key !== 'head_pt' && arrow.space === 'data') continue
          if (pair.some(v => v < (key === 'head_pt' ? 0 : -100) || v > 100)) return invalid()
        }
        if ('dash_stroke' in arrow && (!('space' in arrow) || !validDashStroke(arrow.dash_stroke, true))) return invalid()
        if (arrow.start[0] === arrow.end[0] && arrow.start[1] === arrow.end[1]) return invalid()
      }
    }
    if ('component_layout' in ax && (ax.kind !== 'ternary' || ax.component_layout !== 'cyclic'
      || !ax.linear_ticks || typeof ax.linear_ticks !== 'object'
      || !('x' in ax.linear_ticks && 'y' in ax.linear_ticks && 'z' in ax.linear_ticks))) return invalid()
    if ('linear_ticks' in ax) {
      const policies = ax.linear_ticks
      if (!keysAllowed(policies, ax.kind === 'ternary' ? contract.XYZ_KEYS : contract.XY_KEYS)) return invalid()
      for (const [dim, policy] of Object.entries(policies)) {
        if ((dim !== 'z' && ax[dim + 'scale'] !== 'linear') || !keysAllowed(policy, contract.LINEAR_INTERVAL_POLICY_KEYS) || !Number.isInteger(policy.max_intervals) ||
          policy.max_intervals < 2 || policy.max_intervals > 1000 || !Number.isInteger(policy.minor_count) ||
          policy.minor_count < 0 || policy.minor_count > 255) return invalid()
      }
    }
    if ('calendar_ticks' in ax) {
      const calendars = ax.calendar_ticks
      if (!keysAllowed(calendars, contract.XY_KEYS)) return invalid()
      for (const [dim, cal] of Object.entries(calendars)) {
        if (ax[dim + 'scale'] !== 'linear' || !keysAllowed(cal, contract.DATE_TICKS_KEYS)
          || !isFiniteNumber(cal.unix_day) || Math.abs(cal.unix_day) > 4000000
          || !contract.DATE_INTERVALS.some(i => i === cal.interval) || !contract.DATE_LABELS.some(l => l === cal.label)
          || ('include_end' in cal && (cal.interval !== 'days' || cal.include_end !== true))
          || typeof cal.midpoint !== 'boolean' || (cal.midpoint && cal.interval === 'endpoints')
          || ('week_start' in cal && (cal.interval !== 'days' || !Number.isInteger(cal.week_start) || (cal.week_start as number) < 0 || (cal.week_start as number) > 6))
          || ('step_days' in cal) !== (cal.interval === 'days')
          || ('step_days' in cal && (!Number.isSafeInteger(cal.step_days) || (cal.step_days as number) < 1))
          || [ax.tick_columns, ax.decimal_exponents].some(other => other && typeof other === 'object' && dim in other)) return invalid()
      }
    }
    if ('log_ticks' in ax) {
      const policies = ax.log_ticks
      if (!keysAllowed(policies, contract.XY_KEYS)) return invalid()
      for (const [dim, policy] of Object.entries(policies)) {
        const scale = ax[dim + 'scale']
        if (!keysAllowed(policy, contract.LOG_TICK_POLICY_KEYS)
          || ('switchable' in policy && (policy.switchable !== true || !('minor_count' in policy) || policy.increment === 0))
          || !(scale === 'log' || (scale === 'linear' && policy.switchable))
          || ('label_from' in policy && !oneOf(contract.LOG_LABEL_FROM_VALUES, policy.label_from))
          || !isFiniteNumber(policy.increment) || policy.increment < 0
          || !isFiniteNumber(policy.linear_decades) || policy.linear_decades < 0
          || !Number.isInteger(policy.max_ticks) || policy.max_ticks < 2 || policy.max_ticks > 1000) return invalid()
        if ('linear_break' in policy) {
          const range = policy.linear_break
          if (!policy.switchable || !keysAllowed(range, contract.LINEAR_BREAK_KEYS) ||
            !isFiniteNumber(range.low) || !isFiniteNumber(range.high) || range.low >= range.high ||
            !['near_arm_pt', 'far_arm_pt'].every(k => !(k in range) || (isFiniteNumber(range[k]) && range[k] >= 0))) return invalid()
        }
        if ('linear_region' in policy) {
          const range = policy.linear_region
          if (!Array.isArray(range) || range.length !== 2 || !range.every(v => isFiniteNumber(v) && v > 0) ||
            !Number.isFinite(range[0] * range[1]) || range[0] * range[1] <= 0) return invalid()
        }
        if ('minor_count' in policy || 'decade_subs' in policy || 'label_subs' in policy) {
          const subs = policy.decade_subs
          if (!Number.isInteger(policy.minor_count) || policy.minor_count < 0 || policy.minor_count > 255
            || !Array.isArray(subs) || subs.length !== policy.minor_count
            || !subs.every((v: unknown, i: number) => isFiniteNumber(v) && v > 1 && v < 10 && (!i || v > subs[i - 1]))) return invalid()
          if ('label_subs' in policy) {
            const selected = policy.label_subs
            const available = subs.length ? subs : [2, 3, 4, 5, 6, 7, 8, 9]
            if (!Array.isArray(selected) || !selected.length || selected.length > available.length ||
              !selected.every((v: unknown, i: number) => isFiniteNumber(v) && available.includes(v) && (!i || v > selected[i - 1]))) return invalid()
          }
        }
      }
    }
    if ('decimal_digits' in ax) {
      const digits = ax.decimal_digits
      if (!keysAllowed(digits, contract.XY_KEYS)) return invalid()
      for (const [dim, value] of Object.entries(digits)) {
        if (!ax.decimal_exponents || typeof ax.decimal_exponents !== 'object' || !Object.hasOwn(ax.decimal_exponents, dim)
          || !Number.isInteger(value) || value < 1 || value > 15) return invalid()
      }
    }
    if ('decimal_exponents' in ax) {
      const limits = ax.decimal_exponents
      if (!keysAllowed(limits, contract.XY_KEYS)) return invalid()
      for (const pair of Object.values(limits)) {
        if (!Array.isArray(pair) || pair.length !== 2
            || !pair.every(n => Number.isInteger(n) && n >= -308 && n <= 308) || pair[0] > pair[1]) return invalid()
      }
    }
    if ('right_ylabel_layout' in ax && ((!('right_y_of' in ax) && ax.y_axis_side !== 'right') || 'left_ylabel_layout' in ax)) return invalid()
    for (const key of ['xlabel_tick_clearance', 'left_ylabel_layout', 'right_ylabel_layout'] as const) {
      if (!(key in ax)) continue
      const gap = ax[key] as Record<string, unknown> | null
      if (!gap || typeof gap !== 'object' || Array.isArray(gap)) return invalid()
      const withAlignment = key !== 'xlabel_tick_clearance' || 'alignment' in gap
      if ('arm_gap_pt' in gap && (!isFiniteNumber(gap.arm_gap_pt) || gap.arm_gap_pt < 0)) return invalid()
      if ('lift_em' in gap && (!isFiniteNumber(gap.lift_em) || gap.lift_em < 0)) return invalid()
      // Only an aligned horizontal title is drawn from a share.
      if ('offset_share' in gap && (key !== 'xlabel_tick_clearance' || !('alignment' in gap)
        || !isFiniteNumber(gap.offset_share) || Math.abs(gap.offset_share) > 1)) return invalid()
      if ('alignment' in gap) {
        const anchor = gap.alignment
        if (!keysAllowed(anchor, contract.AXIS_TITLE_ALIGNMENT_KEYS)
          || !('ha' in anchor) || !oneOf(contract.TITLE_ALIGN_HA_VALUES, anchor.ha as string)
          || !('va' in anchor) || !oneOf(contract.TITLE_ALIGN_VA_VALUES, anchor.va as string)) return invalid()
      }
      if (!keysAllowed(gap, withAlignment ? contract.ALIGNED_TITLE_CLEARANCE_KEYS : contract.TITLE_CLEARANCE_KEYS)
        || ['fontfamily', 'tick_fontfamily'].some(name => name in gap && (typeof gap[name] !== 'string' || !gap[name]))
        || ((withAlignment || 'offset_pt' in gap) && (!Array.isArray(gap.offset_pt) || gap.offset_pt.length !== 2 || !gap.offset_pt.every(isFiniteNumber)))
        || !isFiniteNumber(gap.outward) || gap.outward < 0 || !isFiniteNumber(gap.inward) || gap.inward < 0) return invalid()
    }
    if ('tick_geometry' in ax) {
      const geometry = ax.tick_geometry as ChartAxes['tick_geometry']
      if (!keysAllowed(geometry, contract.TICK_GEOMETRY_KEYS)
        || !isFiniteNumber(geometry.length_scale) || geometry.length_scale <= 0 || geometry.length_scale > 10
        || ('minor_arm_step' in geometry && (!isFiniteNumber(geometry.minor_arm_step) || geometry.minor_arm_step <= 0))
        || !ax.tick_marks || !Object.keys(ax.tick_marks).length
        || !['numeric', 'categorical'].includes(String(ax.kind ?? 'numeric')) || 'depth_projection' in ax) return invalid()
    }
    if ('date_tick_unit_pt' in ax && (
      !isFiniteNumber(ax.date_tick_unit_pt) || ax.date_tick_unit_pt < 0.001 || ax.date_tick_unit_pt > 72
      || (ax.calendar_ticks as ChartAxes['calendar_ticks'])?.x?.interval !== 'days'
      || !ax.tick_geometry || !(ax.tick_marks as ChartAxes['tick_marks'])?.x_major || !ax.x_axis_at_y_min
    )) return invalid()
    for (const key of ['minor_tick_length_ratio', 'secondary_minor_tick_length_ratio'] as const) {
      if (!(key in ax)) continue
      const ratios = ax[key]
      if (!keysAllowed(ratios, contract.XY_KEYS)
        || (key === 'secondary_minor_tick_length_ratio' && (!ax.secondary_ticks || typeof ax.secondary_ticks !== 'object'
          || !Object.keys(ratios).every(dim => Object.hasOwn(ax.secondary_ticks as object, dim))))
        || !Object.values(ratios).every(r => isFiniteNumber(r) && r >= 0)) return invalid()
    }
    if ('mirrored_axis_pens' in ax) {
      const pens = ax.mirrored_axis_pens as ChartAxes['mirrored_axis_pens']
      if ((ax.kind ?? 'numeric') !== 'numeric' || !pens || typeof pens !== 'object' || !Object.keys(pens).length ||
        !keysAllowed(pens, contract.XY_KEYS) || Object.values(pens).some(pen => !keysAllowed(pen, contract.MIRRORED_PEN_KEYS) || !oneOf(contract.MIRRORED_PEN_SOURCE_VALUES, pen.source) || !Array.isArray(pen.tick_widths) ||
          pen.tick_widths.some(level => !oneOf(contract.TICK_LEVEL_VALUES, level)) || new Set(pen.tick_widths).size !== pen.tick_widths.length)) return invalid()
    }
    for (const option of ['mirrored_tick_labels', 'zero_lines', 'hidden_scales'] as const) {
      if (!(option in ax)) continue
      const dims = ax[option]
      if (!Array.isArray(dims) || (option === 'mirrored_tick_labels' && !dims.length) || dims.some(d => !oneOf(contract.TICK_DIMENSION_VALUES, d))
        || new Set(dims).size !== dims.length) return invalid()
    }
    if ('hidden_axis_lines' in ax) {
      const sides = ax.hidden_axis_lines
      if (!Array.isArray(sides) || !sides.length || sides.some(s => !oneOf(contract.SPINE_SIDE_VALUES, s))
        || new Set(sides).size !== sides.length) return invalid()
    }
    if ('secondary_ticks' in ax) {
      const edges = ax.secondary_ticks
      if (!edges || typeof edges !== 'object' || Array.isArray(edges) || !Object.keys(edges).length
        || !keysAllowed(edges, contract.XY_KEYS) || ('kind' in ax && ax.kind !== 'numeric')) return invalid()
      for (const [dim, marks] of Object.entries(edges)) {
        const fixedLog = ax[dim + 'scale'] === 'log' && ax.opposite_ticks
          && typeof ax.opposite_ticks === 'object' && dim in ax.opposite_ticks
        if ((ax[dim + 'scale'] !== 'linear' && !fixedLog) || (Array.isArray(ax.mirrored_tick_labels) && ax.mirrored_tick_labels.includes(dim))
          || !keysAllowed(marks, contract.SECONDARY_TICK_MARKS_KEYS)
          || !('major' in marks) || !('minor' in marks)
          || !Object.values(marks).every(v => v === null || oneOf(contract.TICK_MARK_DIRECTION_VALUES, v))) return invalid()
      }
    }
    if ('x_axis_side' in ax && (!oneOf(contract.X_AXIS_SIDE_VALUES, ax.x_axis_side)
      || (ax.kind ?? 'numeric') !== 'numeric'
      || ['depth_projection', 'rotation', 'right_y_of', 'top_xlabel_layout', 'x_axis_at_y_min',
        'xlabel_tick_clearance', 'tick_label_baseline'].some(k => k in ax)
      || (Array.isArray(ax.mirrored_tick_labels) && ax.mirrored_tick_labels.includes('x')))) return invalid()
    if (ax.y_axis_side === 'right' && ('tick_anchors' in ax || 'opposite_ticks' in ax)
      && ('y_axis_at_x_min' in ax || (Array.isArray(ax.mirrored_tick_labels) && ax.mirrored_tick_labels.includes('y')))) return invalid()
    if ('tick_anchors' in ax) {
      const anchors = ax.tick_anchors
      if (!keysAllowed(anchors, contract.SPINE_SIDE_VALUES) || !Object.keys(anchors).length
        || (ax.kind ?? 'numeric') !== 'numeric'
        || ['depth_projection', 'rotation', 'tick_label_shift', 'tick_label_baseline'].some(k => k in ax)) return invalid()
      for (const [side, anchor] of Object.entries(anchors)) {
        const dim = side === 'bottom' || side === 'top' ? 'x' : 'y'
        const primary = ax[dim + '_axis_side'] ?? (dim === 'x' ? 'bottom' : 'left')
        if (side !== primary && (!ax.secondary_ticks || typeof ax.secondary_ticks !== 'object'
          || !(dim in ax.secondary_ticks))) return invalid()
        if (!keysAllowed(anchor, contract.TICK_ANCHOR_KEYS)
          || ![anchor.offset_pt, anchor.align].every(v => Array.isArray(v) && v.length === 2 && v.every(isFiniteNumber))
          || ![anchor.cap_em, anchor.line_step].every(v => isFiniteNumber(v) && v > 0 && v <= 10)) return invalid()
        if ('title_gap_pt' in anchor) {
          const policies: Record<string, string> = {
            bottom: 'xlabel_tick_clearance', left: 'left_ylabel_layout',
            top: 'top_xlabel_layout', right: 'right_ylabel_layout',
          }
          if (!isFiniteNumber(anchor.title_gap_pt) || policies[side] in ax) return invalid()
        }
      }
    }
    if ('tick_label_spines' in ax) {
      const inks = ax.tick_label_spines
      if (!inks || typeof inks !== 'object' || Array.isArray(inks) || !Object.keys(inks).length
        || !keysAllowed(inks, contract.XY_KEYS) || 'depth_projection' in ax) return invalid()
      if (ax.kind === 'polar') {
        if (!ax.polar || typeof ax.polar !== 'object' || !('rulers' in ax.polar)
          || Object.entries(inks).some(([dim, side]) => side !== (dim === 'x' ? 'top' : 'left'))) return invalid()
      } else if (!['numeric', 'categorical'].includes(String(ax.kind ?? 'numeric'))
        || Object.entries(inks).some(([dim, side]) =>
          !(dim === 'x' ? ['bottom', 'top'] : ['left', 'right']).includes(side))) return invalid()
    }
    const baseTicks = ax.kind === 'ternary' && !!(ax.linear_ticks as ChartAxes['linear_ticks'])?.z
    if ('tick_marks' in ax) {
      const groups = ax.tick_marks
      const camera = (ax.depth_projection as ChartAxes['depth_projection'])?.camera
      const depthTicks = !!camera?.spatial_ticks && !camera.base_xy_axes && camera.depth_labels !== false
        && camera.spatial_ticks.edges?.[2]?.[0] !== 'line'
      if (!keysAllowed(groups, baseTicks || depthTicks ? contract.DEPTH_TICK_GROUP_KEYS : contract.TICK_GROUP_KEYS)) return invalid()
      for (const [group, marks] of Object.entries(groups)) {
        if (!keysAllowed(marks, contract.TICK_MARKS_KEYS)
          || ('length' in marks && (!isFiniteNumber(marks.length) || marks.length < 0
            || (group.endsWith('_minor') && Object.keys(ax.minor_tick_length_ratio || {}).includes(group[0]))))
          || ('color' in marks && (marks.color === 'spine'
            ? (!['numeric', 'categorical'].includes(String(ax.kind ?? 'numeric'))
              || 'depth_projection' in ax || group.startsWith('z_') || (marks.near && marks.far))
            : !isRgb(marks.color)))
          || ('width' in marks && (!isFiniteNumber(marks.width) || marks.width < 0))
          || ('cap' in marks && !oneOf(contract.LINE_CAP_VALUES, marks.cap))
          || (depthTicks && group.startsWith('z_') && marks.far)
          || typeof marks.near !== 'boolean' || typeof marks.far !== 'boolean'
          || !oneOf(contract.TICK_MARK_DIRECTION_VALUES, marks.direction)) return invalid()
      }
    }
    if ('background' in ax) {
      const bg = ax.background as Record<string, unknown> | null
      if (!keysAllowed(bg, contract.AXES_BACKGROUND_KEYS) || !isRgb(bg.color) || !isFiniteNumber(bg.alpha) || bg.alpha < 0 || bg.alpha > 1) return invalid()
    }
    if ('x_spans' in ax) {
      if (!Array.isArray(ax.x_spans) || !ax.x_spans.length) return invalid()
      for (const s of ax.x_spans) {
        if (!keysAllowed(s, contract.AXES_X_SPANS_KEYS)
            || !isFiniteNumber(s.left) || !isFiniteNumber(s.right) || !(0 <= s.left && s.left < s.right && s.right <= 1)
            || !isFiniteNumber(s.fill_alpha) || s.fill_alpha < 0 || s.fill_alpha > 1
            || !isFiniteNumber(s.linewidth) || s.linewidth < 0 || typeof s.visible !== 'boolean'
            || ![s.facecolor, s.edgecolor].every(isRgb)) return invalid()
      }
    }
    if ('frame_stroke' in ax) {
      const stroke = ax.frame_stroke as Record<string, unknown> | null
      if (!stroke || typeof stroke !== 'object' || Array.isArray(stroke)) return invalid()
      if ('follow_spine' in stroke) {
        if (!keysAllowed(stroke, contract.LINKED_FRAME_KEYS)
          || typeof stroke.follow_spine !== 'string' || !oneOf(contract.SPINE_SIDE_VALUES, stroke.follow_spine)
          || typeof stroke.visible !== 'boolean') return invalid()
      } else if (!keysAllowed(stroke, contract.FRAME_STROKE_KEYS)
        || !isRgb(stroke.color)
        || !isFiniteNumber(stroke.linewidth) || stroke.linewidth < 0) return invalid()
    }
    if ('spatial_major_grid' in ax && ('gridlines' in ax || !validSpatialGrid(ax.spatial_major_grid as ChartAxes['spatial_major_grid'], (ax.depth_projection as ChartAxes['depth_projection'])?.camera))) return invalid()
    if ('data_on_top' in ax && ax.data_on_top !== true) return invalid()
    if ('labels_over_data' in ax && ax.labels_over_data !== true) return invalid()
    if ('clip_data' in ax && (ax.clip_data !== true || !('data_on_top' in ax))) return invalid()
  if ('grid_on_top' in ax && (ax.grid_on_top !== true || !('gridlines' in ax))) return invalid()
    if ('grid_dash_stroke' in ax && (!ax.gridlines || !Object.keys(ax.gridlines).length
      || 'camera' in ((ax.depth_projection as object | undefined) ?? {}) || ('polar' in ax && !(ax.polar && typeof ax.polar === 'object' && ('radial_grid' in ax.polar || 'angular_category' in ax.polar))) || !validDashStroke(ax.grid_dash_stroke, true))) return invalid()
    if ('reference_dash_stroke' in ax
      && ((!ax.identity_line && !ax.mean_lines) || !validDashStroke(ax.reference_dash_stroke, true))) return invalid()
    if ('gridlines' in ax) {
      const groups = ax.gridlines
      if (!keysAllowed(groups, baseTicks ? contract.DEPTH_TICK_GROUP_KEYS : 'depth_projection' in ax ? contract.PROJECTED_GRID_KEYS : contract.TICK_GROUP_KEYS)) return invalid()
      if (!Object.values(groups).every(validGridPen)) return invalid()
    }
    const rect = ax.rect
    if (!Array.isArray(rect) || rect.length !== 4
      || !rect.every(v => isFiniteNumber(v))) return invalid()
    if ((rect[2] as number) <= 0 || (rect[3] as number) <= 0) return invalid()
    for (const key of ['xlim', 'ylim'] as const) {
      const lim = ax[key]
      if (!Array.isArray(lim) || lim.length !== 2 || !lim.every(isFiniteNumber)
        || (lim[0] as number) === (lim[1] as number)) return invalid()
      const sides = key === 'xlim' ? ['x', 'top'] as const : ['y', 'right'] as const
      for (const side of sides) {
        const factor = (ax.tick_divisors as ChartAxes['tick_divisors'])?.[side]
        if (!factor) continue
        const [lo, hi] = lim.map(value => value / factor)
        if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo === hi || (lim[0] && !lo) || (lim[1] && !hi)) return invalid()
      }
      for (const arrow of (ax.direction_arrows as ChartAxes['direction_arrows']) ?? []) {
        if (arrow.space !== 'data') continue
        for (const point of [arrow.start, arrow.end]) {
          const fraction = (point[key === 'xlim' ? 0 : 1] - lim[0]) / (lim[1] - lim[0])
          if (!(fraction >= -100 && fraction <= 100)) return invalid()
        }
      }
    }
    for (const key of ['xscale', 'yscale'] as const) {
      if (!contract.SCALES.includes(ax[key] as ChartScale)) return invalid()
    }
    for (const key of ['invert_x', 'invert_y'] as const) {
      if (typeof ax[key] !== 'boolean') return invalid()
    }
    const axisKind = ('kind' in ax ? ax.kind : 'numeric') as ChartAxisKind
    if (!contract.AXIS_KINDS.includes(axisKind)) return invalid()
    if ((axisKind === 'polar') !== ('polar' in ax)) return invalid()
    if ('inner_angular_axis' in ax) {
      const ring = ax.inner_angular_axis as Record<string, unknown> | null
      if (axisKind !== 'polar' || !ax.polar || typeof ax.polar !== 'object' || !('bar_inner_ratio' in ax.polar)
        || !keysAllowed(ring, contract.INNER_ANGULAR_AXIS_KEYS)
        || !oneOf(contract.POLAR_RING_UNITS_VALUES, ring.units) || !isFiniteNumber(ring.position)
        || typeof ring.visible !== 'boolean' || !isRgb(ring.color)
        || !isFiniteNumber(ring.linewidth) || ring.linewidth < 0) return invalid()
    }
    if (axisKind === 'polar') {
      if (!keysAllowed(ax, contract.POLAR_AXES_KEYS)) return invalid()
      const p = ax.polar as Record<string, unknown> | null
      if (!p || typeof p !== 'object' || (!('angle_scale' in p) && !('angular_category' in p) && !('sector_column' in p) && !('bar_inner_ratio' in p) && (!isFiniteNumber(p.label_angle_deg) || p.label_angle_deg < 0 || p.label_angle_deg >= 360))
        || (ax.xlim as number[])[0] !== 0 || (ax.xlim as number[])[1] !== 2 * Math.PI
        || ax.xscale !== 'linear' || ax.yscale !== 'linear' || ax.invert_x || ax.invert_y) return invalid()
      const [lo, hi] = ax.ylim as number[]
      if ('angle_scale' in p) {
        const s = p.angle_scale as Record<string, unknown> | null
        if (!keysAllowed(p, contract.CALIBRATED_POLAR_AXES_KEYS) || !keysAllowed(s, contract.ANGULAR_SCALE_KEYS)
          || !isFiniteNumber(s.period) || s.period <= 0 || !isFiniteNumber(s.zero_deg) || s.zero_deg < 0 || s.zero_deg >= 360
          || typeof s.clockwise !== 'boolean' || lo !== 0 || hi <= 0) return invalid()
        if ('radial_grid' in p) {
          const g = p.radial_grid as Record<string, unknown> | null
          if (!keysAllowed(g, contract.RADIAL_GRID_KEYS) || !('angular_ticks' in p)
            || !ax.gridlines || !Object.keys(ax.gridlines).length || !isFiniteNumber(g.step) || g.step < 0
            || ('count' in g && (!isFiniteNumber(g.count) || !Number.isInteger(g.count) || g.count < 0 || g.count > 65535))
            || !isFiniteNumber(g.minor_count) || !Number.isInteger(g.minor_count) || g.minor_count < 0 || g.minor_count > 255) return invalid()
        }
        if ('angular_ticks' in p) {
          const t = p.angular_ticks as Record<string, unknown> | null
          if (!keysAllowed(t, contract.ANGULAR_TICKS_KEYS)
            || !isFiniteNumber(t.end) || !isFiniteNumber(t.step) || t.step <= 0 || !(t.end > 0 && t.end < s.period)
            || ('label_background' in t && !isRgb(t.label_background))
            || !isFiniteNumber(t.max_intervals) || !Number.isInteger(t.max_intervals) || t.max_intervals < 1 || t.max_intervals > 256
            || ('count' in t && (!isFiniteNumber(t.count) || !Number.isInteger(t.count) || t.count < 0 || t.count > 65535))
            || !isFiniteNumber(t.automatic_step) || !(t.automatic_step > 0 && t.automatic_step <= t.end) || t.end / t.automatic_step > t.max_intervals
            || !isFiniteNumber(t.inset_em) || t.inset_em < 0 || t.inset_em > 20
            || !isFiniteNumber(t.mark_offset) || t.mark_offset < 0 || t.mark_offset > 5) return invalid()
          if ('rim' in t) {
            const r = t.rim as Record<string, unknown> | null
            if (!keysAllowed(r, contract.ANGULAR_RIM_KEYS)
              || typeof r.visible !== 'boolean' || !isRgb(r.color)
              || !isFiniteNumber(r.linewidth) || r.linewidth < 0
              || ![r.major, r.minor].every(v => v === null || oneOf(contract.TICK_MARK_DIRECTION_VALUES, v))
              || !isFiniteNumber(r.minor_count) || !Number.isInteger(r.minor_count) || r.minor_count < 0 || r.minor_count > 255
              || !isFiniteNumber(r.length_scale) || !(r.length_scale > 0 && r.length_scale <= 10)
              || !isFiniteNumber(r.outside_label_offset) || r.outside_label_offset < 0 || r.outside_label_offset > 5
              || !isFiniteNumber(r.minor_ratio) || r.minor_ratio <= 0 || r.minor_ratio > 1) return invalid()
          }
        }
      } else if ('bar_inner_ratio' in p) {
        if (!keysAllowed(p, contract.RADIAL_BAR_AXES_KEYS) || !isFiniteNumber(p.bar_inner_ratio)
          || p.bar_inner_ratio < 0 || p.bar_inner_ratio > 1 || lo !== 0 || hi <= lo) return invalid()
      } else if ('sector_column' in p) {
        if (!keysAllowed(p, contract.MATRIX_POLAR_AXES_KEYS) || typeof p.sector_column !== 'string' || !p.sector_column
          || !isRgb(p.rim_color)
          || !isFiniteNumber((ax.tick_marks as ChartAxes['tick_marks'])?.x_major?.width) || lo < 0 || hi <= lo) return invalid()
      } else if ('angular_category' in p) {
        if (!keysAllowed(p, contract.CATEGORICAL_POLAR_KEYS)
          || typeof p.angular_category !== 'string' || !p.angular_category || typeof p.radial_category !== 'string' || !p.radial_category
          || !isFiniteNumber(p.angular_period) || !Number.isInteger(p.angular_period) || p.angular_period < 2 || p.angular_period > 360
          || !isFiniteNumber(p.inner_ratio) || p.inner_ratio < 0 || p.inner_ratio > 1 || !isFiniteNumber(p.radial_step)
          || p.radial_step < 1 || !Number.isInteger(p.radial_step) || hi <= lo || !Number.isFinite(hi - lo)
          || ('layer_scale' in p && (!isFiniteNumber(p.layer_scale) || p.layer_scale <= 0))) return invalid()
        if ('category_rim' in p) {
          const rim = p.category_rim as Record<string, unknown> | null
          if (!keysAllowed(rim, contract.CATEGORY_RIM_KEYS) || typeof rim.visible !== 'boolean' || !isRgb(rim.color)
            || !isFiniteNumber(rim.linewidth) || rim.linewidth < 0 || !isFiniteNumber(rim.length) || rim.length < 0
            || ['major', 'minor'].some((level) => ![null, 'in', 'out', 'inout'].includes(rim[level] as string | null))) return invalid()
        }
      } else if ('spoke_column' in p) {
        if (!keysAllowed(p, contract.RADAR_KEYS) || (typeof p.spoke_column !== 'string' || !p.spoke_column)
          || !isFiniteNumber(p.radial_step) || p.radial_step < 0 || (!p.radial_step && !('rulers' in p)) || hi <= lo || !Number.isFinite(hi-lo)) return invalid()
        if ('rulers' in p) {
          const rulers = p.rulers as Record<string, unknown> | null
          const marks = ax.tick_marks as ChartAxes['tick_marks']
          if (!keysAllowed(rulers, contract.POLAR_RULERS_KEYS)
            || !isFiniteNumber(rulers.unit_pt) || rulers.unit_pt < 0.001 || rulers.unit_pt > 72
            || p.label_angle_deg !== 90 || !isFiniteNumber(rulers.length_scale) || rulers.length_scale <= 0 || rulers.length_scale > 10
            || !marks?.x_major || !marks.y_major || Object.keys(marks).length !== 2 || marks.x_major.near || marks.y_major.far
            || [marks.x_major, marks.y_major].some(m => m.color === undefined || m.width === undefined || m.length === undefined)
            || [rulers.inward, rulers.outward].some(v => !isFiniteNumber(v) || v < 0 || v > 10)
            || [rulers.x_offset_em, rulers.y_offset_em].some(pair => !Array.isArray(pair) || pair.length !== 2
              || pair.some(v => !isFiniteNumber(v) || Math.abs(v) > 10))) return invalid()
        }
      } else if (!keysAllowed(p, contract.POLAR_INTERVALS_KEYS)
        || !isFiniteNumber(p.angular_step_deg) || p.angular_step_deg < 1 || p.angular_step_deg > 360
        || !isFiniteNumber(p.radial_intervals) || !Number.isInteger(p.radial_intervals) || p.radial_intervals < 1 || p.radial_intervals > 100
        || lo !== 0 || hi <= 0) return invalid()
      else if ('angular_rim' in p) {
        const rim = p.angular_rim as Record<string, unknown> | null
        if (!keysAllowed(rim, contract.INTERVAL_RIM_KEYS) || !isRgb(rim.color)
          || [rim.linewidth, rim.length].some(v => !isFiniteNumber(v) || v < 0 || v > 100)
          || !isFiniteNumber(rim.minor_count) || !Number.isInteger(rim.minor_count) || rim.minor_count < 0 || rim.minor_count > 255
          || [rim.major, rim.minor].some(v => v !== null && v !== 'in' && v !== 'out' && v !== 'inout')) return invalid()
      }
      if ('label_box' in p) {
        const box = p.label_box as Record<string, unknown> | null
        if (!keysAllowed(box, contract.POLAR_LABEL_BOX_KEYS)
          || [box.angle_gap, box.radial_gap].some(v => !isFiniteNumber(v) || v < 0 || v > 200)) return invalid()
      }
    }
    if ('y_category_column' in ax && (ax.yscale !== 'linear'
      || typeof ax.y_category_column !== 'string')) return invalid()
    if ('category_column' in ax) {
      if (axisKind !== 'categorical' || ax.xscale !== 'linear' || 'categories' in ax
        || typeof ax.category_column !== 'string' || !ax.category_column) return invalid()
    } else if (axisKind === 'categorical') {
      const cats = ax.categories
      if (!Array.isArray(cats) || cats.length === 0
        || !cats.every(c => typeof c === 'string' && c)) return invalid()
    }
    // log 轴的范围必须为正（引擎侧同款判据）
    for (const pair of [['xlim', 'xscale'], ['ylim', 'yscale']] as const) {
      const [limKey, scaleKey] = pair
      if (ax[scaleKey] === 'log') {
        const lim = ax[limKey] as number[]
        if (!lim.every(v => (v as number) > 0)) return reject('chart_data_invalid')
      }
    }
  }

  const availableTitles = new Set<string>()
  const textIds = new Set<string>()
  const lineAnchors: string[] = []
  if (m.texts !== undefined) {
    if (!Array.isArray(m.texts)) return invalid()
    for (const item of m.texts) {
      if (!keysAllowed(item, contract.PAGE_TEXT_KEYS)
          || ('clip_to_axes' in item && (typeof item.clip_to_axes !== 'boolean' || !('data_anchor' in item)))
          || ('rotation_mode' in item && (item.rotation_mode !== 'anchor' || !('data_anchor' in item)))
          || ('font_cell_anchor' in item && (
            !item.font_cell_edge || !keysAllowed(item.font_cell_anchor, contract.FONT_CELL_ANCHOR_KEYS)
            || !isFiniteNumber(item.font_cell_anchor.x) || !isFiniteNumber(item.font_cell_anchor.y)
            || !axesById.has(item.font_cell_anchor.axes)
          ))
          || ('font_cell_edge' in item && (!oneOf(contract.FONT_CELL_EDGE_VALUES, item.font_cell_edge) || ['series_end', 'data_anchor', 'bar_value', 'cell_value'].some(k => k in item)))
          || ('end_at_right' in item && (item.end_at_right !== true || !('series_end' in item)))
          || typeof item.id !== 'string' || !ID_RE.test(item.id) || typeof item.text !== 'string'
          || typeof item.node !== 'string' || !item.node || !isFiniteNumber(item.x) || !isFiniteNumber(item.y)
          || !isFiniteNumber(item.fontsize) || item.fontsize <= 0
          || !((('series_end' in item || 'bar_value' in item) && item.color === 'auto') || isRgb(item.color))) return invalid()
      if ('runs' in item && !validTextRuns(item.runs)) return invalid()
      if ('line_step' in item && !(isFiniteNumber(item.line_step) && item.line_step > 0)) return invalid()
      if ('band' in item) {
        const band = item.band
        if (!keysAllowed(band, contract.PAGE_BAND_KEYS) || !oneOf(contract.PAGE_BAND_EDGE_VALUES, band.edge)
          || !isFiniteNumber(band.em) || band.em <= 0 || !isFiniteNumber(band.baseline_em) || band.baseline_em <= 0
          || ['series_end', 'bar_value', 'cell_value', 'data_anchor', 'font_cell_edge', 'base_tick_clearance'].some(k => k in item)) return invalid()
      }
      if ('base_tick_clearance' in item) {
        const clear = item.base_tick_clearance
        if (!keysAllowed(clear, contract.BASE_TICK_CLEARANCE_KEYS) || item.font_cell_edge !== 'top'
          || (item.font_cell_anchor && item.font_cell_anchor.axes !== clear.axes)
          || !isFiniteNumber(clear.unit_pt) || clear.unit_pt <= 0) return invalid()
        const axis = axesById.get(clear.axes)
        if (axis?.kind !== 'ternary' || !axis.linear_ticks?.z) return invalid()
      }
      if ('caption_parts' in item) {
        const parts = item.caption_parts
        if (!Array.isArray(parts) || !parts.some(p => typeof p === 'object')
          || ['cell_value', 'series_end', 'bar_value', 'data_anchor'].some(k => k in item)
          || !parts.every(p => typeof p === 'string' || isWorksheetCaptionPart(p))
          || parts.map(p => typeof p === 'string' ? p : p.fallback).join('') !== item.text) return invalid()
      }
      if ('cell_value' in item) {
        const cell = item.cell_value
        if (!keysAllowed(cell, contract.WORKSHEET_VALUE_LABEL_KEYS)
          || typeof cell.column !== 'string' || !cell.column || !Number.isInteger(cell.row) || cell.row < 0
          || !keysAllowed(cell.number_format, contract.WORKSHEET_VALUE_FORMAT_KEYS) || !validNumberFormat(cell.number_format)
          || item.text !== '' || 'series_end' in item || 'bar_value' in item || ('data_anchor' in item && !oneOf(contract.TEXT_ANCHOR_SPACE_VALUES, item.data_anchor?.space))) return invalid()
      }
      if ('bar_value' in item) {
        const v = item.bar_value
        if (!keysAllowed(v, contract.BAR_VALUE_LABEL_KEYS)
          || ('page_unit_pt' in v && (v.at_end !== true || !isFiniteNumber(v.page_unit_pt) || v.page_unit_pt <= 0))
          || ('at_end' in v && (v.at_end !== true || 'end_label_column' in v))
          || ('x_max_factor' in v && (!('end_label_column' in v) || !isFiniteNumber(v.x_max_factor)))
          || ('end_label_column' in v && (typeof v.end_label_column !== 'string' || !v.end_label_column || 'number_format' in v))
          || ('number_format' in v && (!keysAllowed(v.number_format, contract.BAR_VALUE_FORMAT_KEYS) || ('minus_sign' in v.number_format && !oneOf(contract.MINUS_SIGN_VALUES, v.number_format.minus_sign as string)) || !validNumberFormat(v.number_format))) || typeof v.series !== 'string' || !v.series || !Number.isInteger(v.row) || v.row < 0
          || item.text !== '' || 'data_anchor' in item || 'series_end' in item) return invalid()
      }
      if ('series_end' in item) {
        if (typeof item.series_end !== 'string') return invalid()
        lineAnchors.push(item.series_end)
      }
      if ('data_anchor' in item) {
        const a = item.data_anchor
        if ('series_end' in item || !a || typeof a !== 'object' || !axesById.has(a.axes)) return invalid()
        if ('sample' in a) {
          if ('decimal_places' in a && (typeof a.decimal_places !== 'number' || !validNumberFormat({ mode: 'fixed', digits: a.decimal_places }))) return invalid()
          if (!keysAllowed(a, contract.SAMPLE_PERCENTILE_LABEL_KEYS) || typeof a.sample !== 'string' || !a.sample || ('axis_fraction' in a && a.axis_fraction !== true) || !isFiniteNumber(a.percentile) || a.percentile < 0 || a.percentile > 100 || !isFiniteNumber(a.y)) return invalid()
        } else if ('row' in a) {
          if (!keysAllowed(a, contract.WORKSHEET_TEXT_ANCHOR_KEYS) || item.text !== '' || !Number.isInteger(a.row) || a.row < 0 ||
            [a.x_column, a.y_column, a.text_column].some(name => typeof name !== 'string' || !name)) return invalid()
        } else if (!keysAllowed(a, contract.TEXT_DATA_ANCHOR_KEYS) || ('space' in a && !oneOf(contract.TEXT_ANCHOR_SPACE_VALUES, a.space)) || !isFiniteNumber(a.x) || !isFiniteNumber(a.y)) return invalid()
      }
      if (!('series_end' in item) && !('data_anchor' in item) && !('bar_value' in item) && !('cell_value' in item)) availableTitles.add(item.id)
      if (textIds.has(item.id)) return reject('chart_duplicate_id')
      textIds.add(item.id)
    }
  }

  if ('translated_range' in m) {
    const link = m.translated_range as Record<string, unknown> | null
    if (!keysAllowed(link, contract.TRANSLATED_RANGE_KEYS) || !oneOf(contract.TRANSLATED_DIMENSION_VALUES, link.dimension)
      || !isFiniteNumber(link.offset) || link.parent === link.child || 'range_views' in m || 'shared_x_ranges' in m) return invalid()
    for (const key of [link.parent,link.child]) {
      if (typeof key !== 'string') return invalid()
      const axis = axesById.get(key)
      if (!axis || (axis.kind ?? 'numeric') !== 'numeric' || axis[link.dimension === 'x' ? 'xscale' : 'yscale'] !== 'linear') return invalid()
    }
  }
  if ('shared_x_ranges' in m) {
    if (!Array.isArray(m.shared_x_ranges) || !m.shared_x_ranges.length || 'range_views' in m) return invalid()
    const assigned = new Set<string>()
    for (const group of m.shared_x_ranges) {
      if (!Array.isArray(group) || group.length < 2) return invalid()
      const first = axesById.get(group[0])
      for (const id of group) {
        const axis = axesById.get(id)
        if (!first || !axis || assigned.has(id) || (axis.kind ?? 'numeric') !== 'numeric'
          || axis.xscale !== first.xscale || axis.invert_x !== first.invert_x
          || axis.xlim[0] !== first.xlim[0] || axis.xlim[1] !== first.xlim[1]) return invalid()
        assigned.add(id)
      }
    }
  }
  if ('range_views' in m) {
    if (!Array.isArray(m.range_views) || !m.range_views.length) return invalid()
    const overviews = new Set<string>()
    const details = new Set<string>()
    const captions = new Set<string>()
    for (const view of m.range_views) {
      if (!keysAllowed(view, contract.RANGE_VIEW_KEYS)) return invalid()
      const source = axesById.get(view.overview)
      const target = axesById.get(view.detail)
      const texts: string[] = []
      if ('date_caption' in view) {
        if (!target?.calendar_ticks?.x || typeof view.date_caption !== 'string') return invalid()
        texts.push(view.date_caption)
      }
      if ('resize_label' in view) {
        const label = view.resize_label
        if (!keysAllowed(label, contract.RANGE_PRESET_LABEL_KEYS) || typeof label.id !== 'string'
          || typeof label.text !== 'string' || !label.text) return invalid()
        texts.push(label.id)
      }
      if (!source || !target || source === target || details.has(source.id) || details.has(target.id) || overviews.has(target.id)
        || source.xscale !== 'linear' || target.xscale !== 'linear'
        || !Number.isInteger(view.span) || view.span < 0 || view.span >= (source.x_spans?.length ?? 0)
        || new Set(texts).size !== texts.length || texts.some(id => !textIds.has(id) || captions.has(id))) return invalid()
      overviews.add(source.id)
      details.add(target.id)
      texts.forEach(id => captions.add(id))
    }
  }
  for (const ax of axes) {
    if (!('top_xlabel_layout' in ax)) continue
    const policy = ax.top_xlabel_layout
    if (!keysAllowed(policy, contract.TOP_X_TITLE_KEYS)
      || !availableTitles.delete(policy.text) || !ax.secondary_ticks?.x || typeof policy.fontfamily !== 'string' || !policy.fontfamily
      || !isFiniteNumber(policy.inward) || policy.inward < 0 || !isFiniteNumber(policy.outward) || policy.outward < 0) return invalid()
  }

  const dataset = m.dataset
  if (typeof dataset !== 'object' || dataset === null) return invalid()
  const ds = dataset as Record<string, unknown>
  if (!keysAllowed(ds, contract.DATASET_KEYS)) return invalid()
  const rawColumns = ds.columns
  if (typeof rawColumns !== 'object' || rawColumns === null || Array.isArray(rawColumns)) return invalid()
  for (const axis of axes as ChartAxes[]) {
    if (axis.depth_projection?.camera?.floor_axes?.headers?.some(h => !Object.hasOwn(rawColumns, h.column))) return invalid()
  }
  const series = m.series
  if (!Array.isArray(series)) return invalid()
  const nullableColumns = new Set<string>()
  if (Array.isArray(m.tables)) {
    for (const t of m.tables) if (Array.isArray(t?.columns)) {
      for (const k of t.columns) if (typeof k === 'string') nullableColumns.add(k)
    }
  }
  for (const s of series) {
    if (s?.kind === 'bar' && 'indexed_stack' in s && typeof s.y === 'string') nullableColumns.add(s.y)
    if (s?.square_cells) {
      for (const key of [s.square_cells.label?.column, s.square_cells.scale?.column]) if (typeof key === 'string') nullableColumns.add(key)
    }
    if (s?.skip_missing === true || s?.missing_rows !== undefined) {
      if (typeof s.x === 'string') nullableColumns.add(s.x)
      if (typeof s.y === 'string') nullableColumns.add(s.y)
      if (typeof s.y2 === 'string') nullableColumns.add(s.y2)
    }
  }
  // Worksheet names such as "constructor" are ordinary keys. No inherited value is a column.
  const columns: Record<string, unknown[]> = Object.create(null)
  const hasColumn = (name: unknown): name is string => typeof name === 'string' && Object.hasOwn(columns, name)
  const columnsWithGaps = new Set<string>()
  const entries = Object.entries(rawColumns)
  for (const [name, col] of entries) {
    if (!name || !Array.isArray(col)) return invalid()
    // 数值列元素必须是有限数；文本列（类别/标签）允许非空字符串
    if (col.includes('')) {
      if (!nullableColumns.has(name)) return reject('chart_data_invalid')
      columnsWithGaps.add(name)
    }
    if (!col.every(v => isFiniteNumber(v) || typeof v === 'string')) return invalid()
    columns[name] = col
  }

  if ('column_differences' in m) {
    const differences = m.column_differences
    if (!differences || typeof differences !== 'object' || Array.isArray(differences) || !Object.keys(differences).length) return invalid()
    for (const [target, pair] of Object.entries(differences)) {
      if (!hasColumn(target) || !Array.isArray(pair) || pair.length !== 2 ||
        !pair.every(k => hasColumn(k) && !Object.hasOwn(differences, k)) ||
        Object.hasOwn(m.column_views ?? {}, target) || Object.values(m.column_views ?? {}).some(v => v?.column === target)) return invalid()
      const [left, right] = pair.map(k => columns[k])
      const result = columns[target]
      if (!result.length || result.length !== left.length || left.length !== right.length || !left.every(isFiniteNumber) ||
        !right.every(isFiniteNumber) || !result.every((v, i) => isFiniteNumber(v) && v === left[i] - right[i])) return reject('chart_data_invalid')
    }
  }

  if ('column_metadata' in m) {
    const metadata = m.column_metadata
    if (!metadata || typeof metadata !== 'object' || Array.isArray(metadata) || !Object.keys(metadata).length) return invalid()
    for (const [key, info] of Object.entries(metadata)) {
      if (!hasColumn(key) || !info || typeof info !== 'object' || Array.isArray(info) ||
        !Object.keys(info).length || !keysAllowed(info, contract.COLUMN_METADATA_KEYS) ||
        !Object.entries(info).every(([k, v]) => k === 'result' ? v === true : typeof v === 'string' && v.length > 0)) return invalid()
    }
  }

  if (Boolean(series.length) !== Boolean(entries.length || Object.keys(ds.grids ?? {}).length)) return invalid()

  // Resolve references once, before any rule looks up a different series.
  const seriesById = new Map<string, ChartSeries>()
  const membersByAxis = new Map<string, ChartSeries[]>()
  for (const id of axesById.keys()) membersByAxis.set(id, [])
  for (const sr of series) {
    if (!keysAllowed(sr, contract.SERIES_KEYS) || typeof sr.id !== 'string' || !ID_RE.test(sr.id)) return invalid()
    if (axesById.has(sr.id) || seriesById.has(sr.id)) return reject('chart_duplicate_id')
    if (!contract.SERIES_KINDS.includes(sr.kind) || typeof sr.node !== 'string' || !sr.node) return invalid()
    const members = membersByAxis.get(sr.axes)
    if (!members) return invalid()
    members.push(sr)
    seriesById.set(sr.id, sr)
  }
  for (const ax of axes as ChartAxes[]) {
    if ('mean_markers' in ax) {
      const spec = ax.mean_markers
      if (!keysAllowed(spec, contract.MEAN_MARKERS_KEYS)
        || (ax.kind ?? 'numeric') !== 'numeric' || typeof spec.visible !== 'boolean' || !oneOf(contract.SIMPLE_MARKER_SHAPE_VALUES, spec.marker)
        || !isFiniteNumber(spec.markersize) || spec.markersize <= 0 || ('markeredgewidth' in spec) === ('edge_width_ratio' in spec)
        || ('edge_width_ratio' in spec && (!isFiniteNumber(spec.edge_width_ratio) || spec.edge_width_ratio < 0 || spec.edge_width_ratio > 1))
        || ('markeredgewidth' in spec && (!isFiniteNumber(spec.markeredgewidth) || spec.markeredgewidth < 0))
        || !Array.isArray(spec.samples) || !spec.samples.length
        || !(spec.markeredgecolor === 'auto' || isRgb(spec.markeredgecolor))
        || !(spec.markerfacecolor === 'none' || isRgb(spec.markerfacecolor))) return invalid()
      for (const sample of spec.samples) {
        if (!keysAllowed(sample, contract.MEAN_MARKER_KEYS) || !isFiniteNumber(sample.x)) return invalid()
        const edge = seriesById.get(sample.edge_series)
        if (edge?.kind !== 'band' || edge.axes !== ax.id) return invalid()
        if (typeof sample.column !== 'string' || !sample.column) return invalid()
        if (!hasColumn(sample.column)) return reject('chart_data_invalid')
        const values = columns[sample.column]
        if (!values.length || !values.every(isFiniteNumber)) return reject('chart_data_invalid')
        if ('cache' in sample && (!keysAllowed(sample.cache, contract.CACHED_MEAN_KEYS)
          || !isFiniteNumber(sample.cache.value) || typeof sample.cache.digest !== 'string'
          || !/^[0-9a-f]{64}$/.test(sample.cache.digest))) return invalid()
      }
    }
    if ('bound_guides' in ax) {
      const bounds = ax.bound_guides
      if (!keysAllowed(bounds, contract.AXIS_BOUNDARY_GUIDES_KEYS) || !Object.keys(bounds).length
        || !['numeric', 'categorical'].includes(ax.kind ?? 'numeric') || 'depth_projection' in ax
        || !Object.values(bounds).every(validGridPen)) return invalid()
    }
    if ('power_guides' in ax) {
      const guides = ax.power_guides
      if ((ax.kind ?? 'numeric') !== 'numeric' || 'depth_projection' in ax ||
        !Array.isArray(guides) || guides.length === 0 || guides.length > 256) return invalid()
      for (const guide of guides) {
        if (!keysAllowed(guide, contract.POWER_GUIDE_KEYS) ||
          !isFiniteNumber(guide.factor) || guide.factor <= 0 || ![1, -1].includes(guide.exponent) ||
          ('caption_x' in guide && (!('caption' in guide) || !isFiniteNumber(guide.caption_x) || guide.caption_x <= 0)) ||
          !validGridPen(guide.pen) || ('caption' in guide && (typeof guide.caption !== 'string' || !availableTitles.delete(guide.caption)))) return invalid()
      }
    }
    if ('identity_line' in ax) {
      const line = ax.identity_line
      if (!keysAllowed(line, contract.IDENTITY_LINE_KEYS) ||
        (ax.kind ?? 'numeric') !== 'numeric' || 'depth_projection' in ax || !validGridPen({ ...line, visible: true })) return invalid()
    }
    if ('mean_lines' in ax) {
      const lines = ax.mean_lines
      if (!keysAllowed(lines, contract.XY_KEYS)
        || !Object.keys(lines).length || (ax.kind ?? 'numeric') !== 'numeric') return invalid()
      for (const line of Object.values(lines)) {
        if (!keysAllowed(line, contract.MEAN_LINE_KEYS)
          || !Array.isArray(line.columns) || !line.columns.length || !line.columns.every(k => typeof k === 'string')
          || !isRgb(line.color)
          || !oneOf(contract.GRID_LINESTYLE_VALUES, line.linestyle) || !isFiniteNumber(line.linewidth) || line.linewidth < 0) return invalid()
        if ([...new Set(line.columns)].some(k => !hasColumn(k) || !columns[k].every(isFiniteNumber))) return reject('chart_data_invalid')
      }
    }
    if (ax.polar && 'angular_category' in ax.polar) {
      const rows = [ax.polar.angular_category, ax.polar.radial_category].map(k => columns[k])
      if (rows.some(col => !Array.isArray(col) || !col.length || new Set(col).size > 1024 ||
        !col.every(v => typeof v === 'string' && v.length > 0)) || rows[0].length !== rows[1].length) return reject('chart_data_invalid')
    }
    if (ax.y_category_column !== undefined) {
      const values = columns[ax.y_category_column]
      if (!hasColumn(ax.y_category_column) || !values.length || !values.every(v => typeof v === 'string' && v)) return reject('chart_data_invalid')
    }
    if (ax.category_column !== undefined) {
      const values = columns[ax.category_column]
      if (!hasColumn(ax.category_column) || !values.length || !values.every(v => typeof v === 'string')) return reject('chart_data_invalid')
    }
    if ('tick_label_table' in ax) {
      const t = ax.tick_label_table as Record<string, unknown> | undefined
      if (!keysAllowed(t, contract.TICK_LABEL_TABLE_KEYS) ||
        ax.xscale !== 'linear' || (ax.kind ?? 'numeric') !== 'numeric' ||
        ('padding_em' in t && (typeof t.padding_em !== 'number' || !Number.isFinite(t.padding_em) || t.padding_em < 0)) ||
        !Array.isArray(t.labels) || !t.labels.length || t.labels.length > 1024 || !t.labels.every(v => typeof v === 'string') ||
        !Array.isArray(t.columns) || t.columns.length !== t.labels.length ||
        ('text' in t ? (typeof t.text !== 'string' || 'prefix' in t || 'suffix' in t) : (typeof t.prefix !== 'string' || typeof t.suffix !== 'string'))) return invalid()
      if (!t.columns.every(hasColumn)) return reject('chart_data_invalid')
    }
    if ('row_tick_labels' in ax) {
      const labels = ax.row_tick_labels
      if (!keysAllowed(labels, contract.XY_KEYS)) return invalid()
      for (const [dim, key] of Object.entries(labels)) {
        if (ax[dim === 'x' ? 'xscale' : 'yscale'] !== 'linear' || (ax.kind ?? 'numeric') !== 'numeric' ||
          [ax.decimal_exponents, ax.calendar_ticks, ax.log_ticks].some(cfg => cfg && dim in cfg)) return invalid()
        if (Array.isArray(key)) {
          if (!key.length || key.length > 1024) return invalid()
          for (const part of key) {
            if (typeof part === 'string') continue
            if (!isWorksheetCaptionPart(part)) return invalid()
            if (!hasColumn(part.column)) return reject('chart_data_invalid')
          }
        } else if (key !== null && typeof key === 'object') {
          if (!keysAllowed(key, contract.NUMERIC_WORKSHEET_TICK_LABELS_KEYS) || !validNumberFormat(key)) return invalid()
          if (!hasColumn(key.column) || !columns[key.column].every(isFiniteNumber)) return reject('chart_data_invalid')
        } else if (key !== null && (!hasColumn(key) ||
          !columns[key].every(v => typeof v === 'string'))) return reject('chart_data_invalid')
      }
    }
    if (!('tick_columns' in ax)) continue
    const sources = ax.tick_columns
    if (!keysAllowed(sources, contract.XY_KEYS)) return invalid()
    for (const [dim, source] of Object.entries(sources)) {
      if (!keysAllowed(source, contract.TICK_COLUMN_KEYS)
          || ('unlabelled_step' in source && (source.include_min || !isFiniteNumber(source.unlabelled_step) || source.unlabelled_step <= 0))
          || typeof source.include_min !== 'boolean' || ax[dim === 'x' ? 'xscale' : 'yscale'] !== 'linear' || (ax.kind ?? 'numeric') !== 'numeric') return invalid()
      if ('ordinal_count' in source) {
        if ('column' in source || !Number.isInteger(source.ordinal_count) || source.ordinal_count! < 1 || source.ordinal_count! > 1024) return invalid()
        continue
      }
      const values = columns[source.column]
      if (!hasColumn(source.column) || !values.length || !values.every(isFiniteNumber)) return reject('chart_data_invalid')
    }
  }

  if (m.column_views !== undefined) {
    const views = m.column_views
    if (!views || typeof views !== 'object' || Array.isArray(views)) return reject('chart_data_invalid')
    for (const [name, view] of Object.entries(views)) {
      if (!keysAllowed(view, contract.COLUMN_VIEW_KEYS) || typeof view.column !== 'string'
          || !hasColumn(name) || !hasColumn(view.column) || Object.prototype.hasOwnProperty.call(views, view.column)
          || !Number.isSafeInteger(view.start) || view.start < 0
          || view.start + columns[name].length > columns[view.column].length
          || columns[name].some((v, i) => v !== columns[view.column][view.start + i])) return reject('chart_data_invalid')
    }
  }
  if (m.tables !== undefined) {
    if (!Array.isArray(m.tables)) return invalid()
    const ids = new Set<string>()
    let cells = 0
    for (const v of m.tables) {
      if (!keysAllowed(v, contract.PAGE_TABLE_KEYS)
          || ('number_format' in v && v.number_format !== contract.PAGE_TABLE_FORMAT)
          || ('axes' in v && (typeof v.axes !== 'string' || !axesById.has(v.axes)))
          || typeof v.id !== 'string' || !ID_RE.test(v.id) || typeof v.node !== 'string' || !v.node
          || !Array.isArray(v.rect) || v.rect.length !== 4 || !v.rect.every(isFiniteNumber)
          || v.rect[2] <= 0 || v.rect[3] <= 0
          || !Array.isArray(v.columns) || !v.columns.length || !v.columns.every(hasColumn)
          || new Set(v.columns).size !== v.columns.length
          || !Array.isArray(v.widths) || v.widths.length !== v.columns.length || !v.widths.every((x: unknown) => isFiniteNumber(x) && x > 0)
          || !Number.isFinite(v.widths.reduce((sum: number, x: number) => sum + x, 0))
          || !isRgb(v.facecolor)) return invalid()
      if (ids.has(v.id)) return reject('chart_duplicate_id')
      ids.add(v.id)
      const rows = columns[v.columns[0]].length
      if (!rows || !v.columns.every((k: string) => columns[k].length === rows)) return invalid()
      cells += rows * v.columns.length
      if (cells > 4096) return invalid()
      if ('merged_rows' in v) {
        const merged = v.merged_rows
        if (v.columns.length < 3 || !Array.isArray(merged) || !merged.length || merged.length > rows ||
          !merged.every((r, i) => Number.isInteger(r) && r >= 0 && r < rows && (!i || r > merged[i - 1]) &&
            v.columns.slice(2).every((k: string) => columns[k][r] === ''))) return invalid()
      }
    }
  }

  // 网格（热图/标量场）：矩形、有限数（engine/chartmodel.py grids 同款判据）
  const grids = ds.grids
  const gridWidths = new Map<string, number>()
  const gridsWithGaps = new Set<string>()
  let contourBudget = contract.MAX_CONTOUR_CELLS
  if (grids !== undefined) {
    if (typeof grids !== 'object' || grids === null || Array.isArray(grids)) return invalid()
    for (const [name, g] of Object.entries(grids as Record<string, Record<string, unknown>>)) {
      if (!name || !keysAllowed(g, contract.GRID_KEYS)) return invalid()
      if ('encoding' in g && (typeof g.encoding !== 'string' || !Object.hasOwn(contract.GRID_CELL_BYTES, g.encoding))) return reject('chart_data_invalid')
      const values = g.values
      if (!Array.isArray(values) || values.length === 0) return reject('chart_data_invalid')
      let width = -1
      for (const stored of values as unknown[]) {
        let row = stored
        if (g.encoding) {
          if (typeof stored !== 'string') return reject('chart_data_invalid')
          try {
            row = floatGridRow(stored, g.encoding as GridEncoding, Math.floor(contract.MAX_JSON_NODES / values.length))
          } catch { return reject('chart_data_invalid') }
        }
        if (!Array.isArray(row) || row.length === 0) return reject('chart_data_invalid')
        if (width === -1) width = row.length
        else if (row.length !== width) return reject('chart_data_invalid')
        if (row.includes(null)) gridsWithGaps.add(name)
        if (!g.encoding && !row.every(v => v === null || isFiniteNumber(v))) return invalid()
      }
      gridWidths.set(name, width)
      if ('labels' in g && (!Array.isArray(g.labels) || g.labels.length !== values.length ||
        !g.labels.every(row => Array.isArray(row) && row.length === width &&
          row.every(v => typeof v === 'string' && !/[\t\r\n\0]/.test(v))))) return reject('chart_data_invalid')
    }
  }

  const priorBars = new Map<string, ChartSeries>()
  const volumeWidths = new Map<string, { axes: unknown; x: unknown; y: unknown; stack?: string }>()
  const solidPlanes = new Set<string>()
  const planeWidths = new Map<string, { axes: unknown; x: unknown }>()
  const lineStyles = new Map<string,object>()
  const bandStyles = new Map<string, object>()
  const groupedScatters = new Map<string, ChartSeries>()
  const fixedGroupShapes = new Map<string, Set<string>>()
  const regionIds = new Set<string>()
  const anchoredMarkers = new Map<string,string>()
  const clearances: [string, string][] = []
  const symbolParents = new Map<string, ChartSeries>()
  const indexedBars = new Map<string, { axes: unknown, x: unknown, y: unknown }>()
  const stackOwners = new Map<string, Map<string, string>>()
  const stackAxes = new Map<string, { x: unknown, span: number, steps?: number }>()
  for (const axis of axes) {
    const key = axis.polar?.spoke_column
    if (key !== undefined) {
      const labels = columns[key]
      if (!labels || labels.length < 3 || labels.length > 360 || !labels.every(v => typeof v === 'string' && v.length > 0)) return reject('chart_data_invalid')
    }
  }
  const summaryTargets = new Set<string>(), summaryInputs = new Set<string>()
  for (const raw of series) {
    const sr = raw as Record<string, unknown> & Pick<ChartSeries, 'id' | 'axes' | 'node'>
    const axis = axesById.get(sr.axes)!
    const soleSeries = membersByAxis.get(sr.axes)!.length === 1
    const projection = (axis.right_y_of ? axesById.get(axis.right_y_of) : axis)?.depth_projection
    if ('style' in sr && !keysAllowed(sr.style, contract.SERIES_STYLE_KEYS)) return invalid()
    if ('square_cells' in sr) {
      const cell = sr.square_cells as ChartSeries['square_cells']
      const xy = [sr.x, sr.y]
      if (sr.kind !== 'scatter' || (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear'
        || !keysAllowed(sr, contract.SQUARE_CELL_SERIES_KEYS)
        || (sr.style !== undefined && (!keysAllowed(sr.style, contract.ALPHA_STYLE_KEYS)))
        || !keysAllowed(cell, contract.SQUARE_CELLS_KEYS)
        || !isFiniteNumber(cell.width_x) || cell.width_x < 0 || !isFiniteNumber(cell.unit_pt) || cell.unit_pt < 0.001 || cell.unit_pt > 72
        || !isFiniteNumber(cell.edgewidth) || cell.edgewidth < 0 || !(cell.edgecolor === 'none' || isRgb(cell.edgecolor))
        || !oneOf(contract.SQUARE_CELL_FILL_VALUES, cell.fill)) return invalid()
      const label = cell.label
      if (!keysAllowed(label, contract.SQUARE_LABEL_KEYS)
        || !oneOf(contract.SQUARE_LABEL_ANCHOR_VALUES, label.anchor) || !Array.isArray(label.offset_pt) || label.offset_pt.length !== 2 || !label.offset_pt.every(isFiniteNumber)
        || !isFiniteNumber(label.fontsize) || label.fontsize <= 0 || label.fontsize > 512 || typeof label.fontfamily !== 'string' || !label.fontfamily
        || !oneOf(contract.FONT_WEIGHT_VALUES, label.fontweight) || !(label.color === 'contrast' || isRgb(label.color))) return invalid()
      const scale = cell.scale
      if (('scale' in cell) !== (cell.fill === 'scale' || label.color === 'contrast')) return invalid()
      if ('scale' in cell && (!keysAllowed(scale, contract.SQUARE_PALETTE_KEYS)
        || !('missing_color' in scale) || !validChartPalette(scale) || !validColorScaleLayout(scale,'cbar_node' in sr))) return invalid()
      if ('cbar_node' in sr && !scale?.colorbar_rect) return invalid()
      if (typeof label.column !== 'string' || !label.column || (scale && (typeof scale.column !== 'string' || !scale.column))) return invalid()
      const n = columns[sr.x as string]?.length
      if (!n || xy.some(key => !hasColumn(key) || columns[key].length !== n || !columns[key].every(isFiniteNumber))
        || !hasColumn(label.column) || !columns[label.column].length || columns[label.column].length > n
        || (scale && (!hasColumn(scale.column) || !columns[scale.column].length || columns[scale.column].length > n || !columns[scale.column].every(v => v === '' || isFiniteNumber(v))))) return reject('chart_data_invalid')
    }
    if ('marker_geometry' in sr) {
      const geometry = sr.marker_geometry
      if ((sr.kind !== 'scatter' && sr.kind !== 'line') || !keysAllowed(sr, 'event_span' in sr ? contract.EVENT_SERIES_KEYS : contract.MARKER_GEOMETRY_SERIES_KEYS) || !validMarkers(geometry, true)) return invalid()
      const shapes = new Set(geometry.map(m => m.shape))
      // A group member may draw its group head's symbol shape.
      const source = (sr.style_sources as ChartSeries['style_sources'] | null)?.marker
      const owner = Object.hasOwn(sr.style ?? {}, 'marker') || typeof source !== 'string' ? sr.style : lineStyles.get(source)
      const marker = (owner as ChartSeries['style'] | undefined)?.marker
      if (typeof marker !== 'string' || !shapes.has(marker) || shapes.size !== geometry.length) return invalid()
    }
    if ('y_offset' in sr && (sr.kind !== 'line' || !isFiniteNumber(sr.y_offset))) return invalid()
    if ('band_gradient' in sr) {
      const g = sr.band_gradient as Partial<ChartBandGradient> | null
      if (sr.kind !== 'band' || !keysAllowed(g, contract.BAND_GRADIENT_KEYS)) return invalid()
      const unit = (v: unknown) => isFiniteNumber(v) && v >= 0 && v <= 1
      if (!isRgb(g.end_color) ||
        !Array.isArray(g.vector) || g.vector.length !== 4 || !g.vector.every(unit) ||
        (g.vector[0] === g.vector[2] && g.vector[1] === g.vector[3]) ||
        !Array.isArray(g.blend) || g.blend.length < 2 || g.blend.length > 256 || !g.blend.every(unit) ||
        g.blend[0] !== 0 || g.blend[g.blend.length - 1] !== 1) return invalid()
    }
    if ('connection' in sr && (sr.kind !== 'line' || !contract.LINE_CONNECTIONS.some(c => c === sr.connection)
      || (axis.kind ?? 'numeric') !== 'numeric')) return invalid()
    if (sr.connection === 'akima') {
      const a = sr.bar_anchor as ChartSeries['bar_anchor']
      if (a?.color !== 'face') return invalid()
      if (!hasColumn(sr.x)) return reject('chart_data_invalid')
      const xs = columns[sr.x]
      if (axis.row_tick_labels?.x !== sr.x &&
          !(xs.every(isFiniteNumber) && (xs.every((x, i) => !i || x > xs[i-1]) || xs.every((x, i) => !i || x < xs[i-1])))) return reject('chart_data_invalid')
    }
    if ('event_span' in sr) {
      const span = sr.event_span as Partial<NonNullable<ChartSeries['event_span']>> | null
      if (sr.kind !== 'line' || 'connection' in sr || 'y_offset' in sr || 'bar_anchor' in sr ||
        !span || typeof span !== 'object' || ((axis.kind ?? 'numeric') !== 'numeric' && !(axis.polar && 'angle_scale' in axis.polar && span.axis === 'y' && 'baseline' in span)) ||
        !keysAllowed(span, contract.EVENT_SPAN_KEYS) || !oneOf(contract.EVENT_SPAN_AXIS_VALUES, span.axis) ||
        (axis[span.axis === 'x' ? 'xscale' : 'yscale'] ?? 'linear') !== 'linear' ||
        ['length', 'baseline', 'end_column'].filter(k => k in span).length !== 1 ||
        ('head_pt' in span && !('end_column' in span || 'baseline' in span)) ||
        ('filled_head' in span && (!('head_pt' in span) || typeof span.filled_head !== 'boolean')) ||
        ('length' in span && (!isFiniteNumber(span.length) || span.length <= 0)) ||
        ('baseline' in span && !isFiniteNumber(span.baseline))) return invalid()
      if ('end_column' in span) {
        const dim = span.axis, other = dim === 'x' ? 'y' : 'x'
        if (typeof span.end_column !== 'string') return reject('chart_data_invalid')
        const start = columns[sr[dim] as string], end = columns[span.end_column], rows = columns[sr[other] as string]
        const numbered = (axis.row_tick_labels as ChartAxes['row_tick_labels'])?.[other] === sr[other]
        if (![start, end, rows].every(Array.isArray) || !start.length || start.length !== end.length || start.length !== rows.length
          || !start.every(isFiniteNumber) || !end.every(isFiniteNumber) || (!numbered && !rows.every(isFiniteNumber))) return reject('chart_data_invalid')
      }
      if ('head_pt' in span && (!Array.isArray(span.head_pt) || span.head_pt.length !== 2 || !span.head_pt.every(v => isFiniteNumber(v) && v >= 0))) return invalid()
    }
    if ('image_spec' in sr) {
      const spec = sr.image_spec as Partial<ChartImageSpec> | null
      if (sr.kind !== 'image' || !keysAllowed(spec, contract.IMAGE_SPEC_KEYS)) return invalid()
      if ('colorbar_tick_count' in spec && (!Number.isInteger(spec.colorbar_tick_count) || spec.colorbar_tick_count! < 2 ||
        spec.colorbar_tick_count! > 1024 || 'colorbar_ticks' in spec || !spec.colorbar_rect)) return invalid()
      if ('masked_value' in spec && !isFiniteNumber(spec.masked_value)) return invalid()
      if ('cell_gaps' in spec && ('cell_groups' in spec || !Array.isArray(spec.cell_gaps) || spec.cell_gaps.length !== 2 ||
        !spec.cell_gaps.every(v => isFiniteNumber(v) && v >= 0 && v < 1))) return invalid()
      if (!validChartPalette(spec)) return invalid()
      if (!validColorScaleLayout(spec, 'cbar_node' in sr)) return invalid()
      const { extent } = spec
      if (!Array.isArray(extent) || extent.length !== 4 || !extent.every(isFiniteNumber) ||
        extent[0] === extent[1] || extent[2] === extent[3] ||
        (sr.style && typeof sr.style === 'object' &&
        ['cmap', 'vmin', 'vmax'].some(k => Object.hasOwn(sr.style as object, k)))) return invalid()
    }
    if (sr.kind === 'image') {
      if (typeof sr.grid !== 'string') return reject('chart_data_invalid')
      const width = gridWidths.get(sr.grid)
      if (width === undefined) return reject('chart_data_invalid')
      const spec = sr.image_spec as ChartImageSpec | undefined
      if (spec && 'contour_axes' in spec) {
        const grid = (ds.grids as ChartDataset['grids'])![sr.grid]
        const height = grid.values.length
        contourBudget -= width * height * (spec.levels.length + 1)
        if (contourBudget < 0) return reject('chart_data_invalid')
        const axes = spec.contour_axes
        if (!Array.isArray(axes) || axes.length !== 2 || (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear'
          || 'height_surface' in sr || 'masked_value' in spec || 'cell_groups' in spec || 'cell_gaps' in spec || 'labels' in grid) return invalid()
        for (const [i, count] of [width, height].entries()) {
          const samples = axes[i]
          if (!Array.isArray(samples) || samples.length !== count || count < 2 || samples[0] !== spec.extent[2 * i] ||
            samples[count - 1] !== spec.extent[2 * i + 1] || !samples.every((v, j) => isFiniteNumber(v) && (!j || v > samples[j - 1]))) return invalid()
        }
        if (gridsWithGaps.has(sr.grid)) return reject('chart_data_invalid')
      }
      if (spec && 'cell_groups' in spec) {
        if ((axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear') return invalid()
        const groups = spec.cell_groups
        if (!keysAllowed(groups, contract.CELL_GROUPS_KEYS)
          || !isFiniteNumber(groups.gap_fraction) || groups.gap_fraction < 0 || groups.gap_fraction >= 1) return invalid()
        if ('edge_segments' in groups && groups.edge_segments !== true) return invalid()
        if ('label_columns' in groups && (!groups.label_columns || typeof groups.label_columns !== 'object' ||
          Array.isArray(groups.label_columns) || !Object.keys(groups.label_columns).length || !keysAllowed(groups.label_columns, contract.XY_KEYS))) return invalid()
        const grid = (ds.grids as ChartDataset['grids'])![sr.grid]
        const height = grid.values.length
        if ('triangle' in groups && (!oneOf(contract.CELL_TRIANGLE_VALUES, groups.triangle) || height !== width)) return invalid()
        if ('value_label_decimals' in groups && (typeof groups.value_label_decimals !== 'number' || !Number.isInteger(groups.value_label_decimals) ||
          groups.value_label_decimals < 0 || groups.value_label_decimals > 15 || 'labels' in grid)) return invalid()
        if ('value_label_size' in groups && (!('value_label_decimals' in groups) || !isFiniteNumber(groups.value_label_size) ||
          groups.value_label_size <= 0 || groups.value_label_size > 512)) return invalid()
        for (const [axis, count] of [['x', width], ['y', height]] as const) {
          const group = groups[axis]
          const labels = hasColumn(group) ? columns[group] : group
          if (!Array.isArray(labels) || labels.length !== count
            || !labels.every(v => isFiniteNumber(v) || (typeof v === 'string' && v.length > 0))) return invalid()
          if (groups.label_columns && axis in groups.label_columns) {
            const key = groups.label_columns[axis]
            if (!hasColumn(key) || columns[key].length !== count ||
              !columns[key].every(v => typeof v === 'string' && v.length > 0)) return invalid()
          }
        }
      }
    } else {
      for (const key of ['x', 'y'] as const) {
        if (!hasColumn(sr[key]) ||
          (!sr.skip_missing && !('missing_rows' in sr) && columnsWithGaps.has(sr[key] as string) && (key !== 'y' || !('indexed_stack' in sr)))) return reject('chart_data_invalid')
      }
      const category = axis.category_column
      if (category !== undefined && (sr.x !== category || columns[category].length !== columns[sr.y as string].length
          || (!axis.y_category_column && !columns[sr.y as string].every(isFiniteNumber)))) return reject('chart_data_invalid')
    }
    if ('row_x_start' in sr) {
      if (!isFiniteNumber(sr.row_x_start) || !Number.isInteger(sr.row_x_start) || sr.row_x_start < 1 || sr.row_x_start > 2 ** 31 ||
        !['bar', 'line', 'scatter'].includes(sr.kind as string) || projection || (axis.kind ?? 'numeric') !== 'numeric' ||
        axis.xscale !== 'linear' || !axis.row_tick_labels || !('x' in axis.row_tick_labels) ||
        sr.style && typeof sr.style === 'object' && 'bar_width_fraction' in sr.style ||
        !keysAllowed(sr, contract.ROW_POSITION_SERIES_KEYS)) return invalid()
      const ys = columns[sr.y as string]
      if (columns[sr.x as string].length !== ys.length || !ys.every(isFiniteNumber)) return reject('chart_data_invalid')
    }
    const surface = (sr.bar_volume ?? sr.bar_plane) as ChartSeries['bar_volume'] | ChartSeries['bar_plane']
    if (surface && typeof surface === 'object') {
      if (('shape_source' in surface && ('shape' in surface || !('width_source' in surface) || surface.shape_source !== surface.width_source)) ||
          ('shape' in surface && !contract.VOLUME_SHAPES.includes(surface.shape!)) ||
          ('face_shading' in surface && (!Array.isArray(surface.face_shading) || surface.face_shading.length !== 3 ||
            surface.face_shading.some(pair => !Array.isArray(pair) || pair.length !== 2 || pair.some(v => !isFiniteNumber(v) || v < 0 || v > 1)))) ||
          ('face_inset' in surface && (!isFiniteNumber(surface.face_inset) || surface.face_inset < 0 || surface.face_inset > 1))) return invalid()
    }
    if ('bar_volume' in sr) {
      const spec = sr.bar_volume as ChartSeries['bar_volume']
      if (!keysAllowed(spec, contract.BAR_VOLUME_KEYS) ||
          !keysAllowed(sr, contract.BAR_VOLUME_SERIES_KEYS) ||
          !keysAllowed(sr.style ?? {}, contract.BAR_VOLUME_STYLE_KEYS) ||
          !projection?.camera || 'source' in projection || sr.kind !== 'bar' || ('width_fraction' in spec) === ('width_source' in spec) ||
          ('height_colors' in spec && (!Array.isArray(spec.height_colors) || spec.height_colors.length < 2 || spec.height_colors.length > 256 ||
            !spec.height_colors.every(isRgb))) ||
          ('stack_by' in spec && (!oneOf(contract.STACK_BY_VALUES, spec.stack_by) || 'baseline_column' in sr || 'height_colors' in spec || 'depth_axis' in spec)) ||
          ('depth_axis' in spec && (!oneOf(contract.DEPTH_AXIS_VALUES, spec.depth_axis) || !projection.secondary_z)) ||
          axis.xscale !== 'linear' || axis.yscale !== 'linear' ||
          ('width_fraction' in spec && (!isFiniteNumber(spec.width_fraction) || spec.width_fraction <= 0 || spec.width_fraction > 1)) ||
          typeof spec.y_column !== 'string' || !spec.y_column) return invalid()
      const xy = [columns[String(sr.x)], columns[spec.y_column], columns[String(sr.y)]]
      if (!xy[0]?.length || xy.some(c => !c || c.length !== xy[0].length) || !xy[2].every(isFiniteNumber) ||
          (axis.y_category_column && spec.y_column !== axis.y_category_column) ||
          (sr.x !== axis.category_column && !xy[0].every(isFiniteNumber)) ||
          (spec.y_column !== axis.y_category_column && !xy[1].every(isFiniteNumber))) return reject('chart_data_invalid')
      if ('cell_grid' in spec) {
        const grid = spec.cell_grid
        if (!keysAllowed(grid, contract.MATRIX_COLUMN_GRID_KEYS)) return invalid()
        if (!Array.isArray(grid.shape)
          || grid.shape.length !== 2 || !grid.shape.every(n => Number.isInteger(n) && n >= 2)
          || grid.shape[0] * grid.shape[1] !== xy[2].length || !Array.isArray(grid.extent)
          || grid.extent.length !== 4 || !grid.extent.every(isFiniteNumber) || grid.extent[0] === grid.extent[1]
          || grid.extent[2] === grid.extent[3] || sr.x !== sr.y || spec.y_column !== sr.y
          || 'height_colors' in spec || 'stack_by' in spec || 'width_source' in spec || 'depth_axis' in spec
          || 'baseline_column' in sr) return reject('chart_data_invalid')
        if (!keysAllowed(grid.scale, contract.PALETTE_KEYS) || !validChartPalette(grid.scale)) return invalid()
        if ('depth_fraction' in grid && (!isFiniteNumber(grid.depth_fraction) || grid.depth_fraction <= 0 || grid.depth_fraction > 1)) return invalid()
        if ('manual_bins' in grid) {
          const bins = grid.manual_bins
          if (!keysAllowed(bins, contract.XY_KEYS)) return invalid()
          for (const dim of ['x', 'y'] as const) {
            const axis = bins[dim]
            if (!keysAllowed(axis, contract.BINNING_AXIS_KEYS)) return invalid()
            if (typeof axis.column !== 'string' || axis.column === sr.y || !Array.isArray(columns[axis.column])) return reject('chart_data_invalid')
            if (!columns[axis.column].every(isFiniteNumber) || !isFiniteNumber(axis.start) || !isFiniteNumber(axis.step) || axis.step <= 0) return invalid()
          }
          if (columns[bins.x.column].length !== columns[bins.y.column].length) return reject('chart_data_invalid')
        }
      }
      if ('width_fraction' in spec) volumeWidths.set(String(sr.id), { axes: sr.axes, x: sr.x, y: spec.y_column, stack: spec.stack_by })
      else {
        const owner = volumeWidths.get(spec.width_source ?? '')
        if (!owner || owner.axes !== sr.axes || owner.x !== sr.x || owner.y !== spec.y_column || owner.stack !== spec.stack_by) return invalid()
      }
    } else if ('bar_plane' in sr) {
      const plane = sr.bar_plane as ChartSeries['bar_plane']
      if (!keysAllowed(plane, contract.BAR_PLANE_KEYS) ||
          !keysAllowed(sr, contract.BAR_PLANE_SERIES_KEYS) ||
          !projection?.camera || 'source' in projection || sr.kind !== 'bar' ||
          !oneOf(contract.BAR_PLANE_AXES_VALUES, plane.axes) || axis.xscale !== 'linear' || axis.yscale !== 'linear' ||
          !isFiniteNumber(plane.position) || ('width_fraction' in plane) === ('width_source' in plane) ||
          (sr.style && typeof sr.style === 'object' && ('bar_width' in sr.style || 'bar_width_fraction' in sr.style))) return invalid()
      if (typeof sr.x !== 'string' || typeof sr.y !== 'string') return reject('chart_data_invalid')
      if ('width_fraction' in plane) {
        if (!isFiniteNumber(plane.width_fraction) || plane.width_fraction < 0 || plane.width_fraction > 1) return invalid()
        planeWidths.set(String(sr.id), { axes: sr.axes, x: sr.x })
      } else {
        const owner = planeWidths.get(plane.width_source)
        if (!owner || owner.axes !== sr.axes || owner.x !== sr.x) return invalid()
      }
      const xs = columns[String(sr.x)], ys = columns[String(sr.y)]
      const solid = 'shape' in plane || 'shape_source' in plane
      if (solid) {
        if (plane.axes !== 'xy' || ('shape_source' in plane && !solidPlanes.has(plane.shape_source!))) return invalid()
        if ('depth_width' in plane && (!isFiniteNumber(plane.depth_width) || plane.depth_width < 0)) return invalid()
        if ('key_edge' in plane && !isRgb(plane.key_edge)) return invalid()
        solidPlanes.add(String(sr.id))
        indexedBars.set(String(sr.id), { axes: sr.axes, x: sr.x, y: sr.y })
      } else if (['depth_width', 'face_inset', 'face_shading', 'key_edge'].some(k => k in plane)) return invalid()
      if (!xs?.length || xs.length !== ys?.length || !ys.every(isFiniteNumber) ||
          ((!solid || (axis.row_tick_labels?.x !== sr.x && axis.category_column !== sr.x)) && !xs.every(isFiniteNumber))) return reject('chart_data_invalid')
    } else if ('height_surface' in sr) {
      const spec = sr.image_spec as ChartImageSpec | undefined
      const grid = (ds.grids as ChartDataset['grids'])?.[sr.grid as string]
      const surface = sr.height_surface as ChartSeries['height_surface']
      if (!keysAllowed(sr, contract.HEIGHT_SURFACE_SERIES_KEYS) ||
        !keysAllowed(surface, contract.HEIGHT_SURFACE_KEYS) ||
        ('walls' in surface && (!Array.isArray(surface.walls) || surface.walls.length !== 2 || !surface.walls.every(c => c === 'none' || isRgb(c)))) ||
        sr.kind !== 'image' || !soleSeries || !projection?.camera?.view || !spec || typeof spec !== 'object' || !grid ||
        (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear' || axis.right_y_of ||
        'cell_gaps' in spec || 'cell_groups' in spec || 'masked_value' in spec || (grid && 'labels' in grid)) return invalid()
    } else if (projection && (sr.bar_anchor as ChartSeries['bar_anchor'])?.color === 'face') {
      if (!keysAllowed(sr, contract.COLUMN_TOP_SERIES_KEYS) ||
          !keysAllowed(sr.bar_anchor as object, contract.COLUMN_TOP_ANCHOR_KEYS)) return invalid()
    } else if (projection) {
      if (!projection.source) return invalid()
      if ('stroke_scale' in sr) {
        const scale = sr.stroke_scale as ChartSeries['stroke_scale']
        if (!scale || scale.column !== sr.y || 'vectors' in scale) return invalid()
      }
      if (!(projection.camera ? ['line', 'errorbar', 'band'] : ['line', 'band']).includes(sr.kind as string) || typeof sr.y !== 'string') return invalid()
      if (!keysAllowed(sr, projection.camera ? contract.SPATIAL_CURVE_KEYS : contract.PROJECTED_CURVE_KEYS)) return invalid()
      const header = (m.column_metadata as ChartModel['column_metadata'])?.[sr.y]?.[projection.source]
      if (typeof header !== 'string' || !/^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/.test(header)
        || header.trim() !== header || !Number.isFinite(Number(header))) return reject('chart_data_invalid')
      if (projection.camera && !Number.isFinite((Number(header) - projection.limits[0]) / (projection.limits[1] - projection.limits[0]))) return reject('chart_data_invalid')
    }
    if (sr.kind !== 'image' && !('bar_volume' in sr) && axis.y_category_column
      && ((!('point_scale' in sr) && sr.orientation !== 'horizontal') || sr.y !== axis.y_category_column)) return reject('chart_data_invalid')
    if ('interval' in sr) {
      const spec = sr.interval as ChartSeries['interval']
      const horizontal = 'orientation' in sr
      if (sr.kind !== 'line' || (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear' || 'y_stack' in axis
        || !keysAllowed(sr, contract.INTERVAL_SERIES_KEYS) || ('style' in sr && !keysAllowed(sr.style, contract.INTERVAL_STYLE_KEYS))
        || !keysAllowed(spec, contract.INTERVAL_KEYS) || (horizontal && !oneOf(contract.SERIES_ORIENTATION_VALUES, sr.orientation))
        || spec.center !== (horizontal ? sr.y : sr.x) || spec.high !== (horizontal ? sr.x : sr.y)
        || typeof spec.low !== 'string' || !spec.low || ('cap' in spec && (typeof spec.cap !== 'string' || !spec.cap))) return invalid()
      const center = columns[spec.center], low = columns[spec.low], high = columns[spec.high]
      if (!center?.length || !center.every(isFiniteNumber) || low?.length !== center.length || high?.length !== center.length
        || !low.every(isFiniteNumber) || !high.every(isFiniteNumber) || low.some((v, i) => v > high[i])) return reject('chart_data_invalid')
      if (spec.cap) {
        const cap = columns[spec.cap]
        if (cap?.length !== center.length || cap.some((w, i) => !isFiniteNumber(w) || w <= 0 || !Number.isFinite(Math.abs(center[i]) + w / 2))) return reject('chart_data_invalid')
      }
    } else if ('orientation' in sr) {
      if (!oneOf(contract.SERIES_ORIENTATION_VALUES, sr.orientation) || sr.kind !== 'bar' || (axis.kind ?? 'numeric') !== 'numeric'
        || axis.xscale !== 'linear' || axis.yscale !== 'linear'
        || !keysAllowed(sr, contract.HORIZONTAL_BAR_SERIES_KEYS)) return invalid()
      const xs = columns[sr.x as string], ys = columns[sr.y as string]
      if (xs.length !== ys.length || !xs.every(isFiniteNumber) || (!axis.y_category_column && !ys.every(isFiniteNumber))) return reject('chart_data_invalid')
    }
    if ('grouped_intervals' in sr) {
      const spec = sr.grouped_intervals as Partial<NonNullable<ChartSeries['grouped_intervals']>> | null
      if (!keysAllowed(spec, contract.GROUPED_INTERVAL_BARS_KEYS) || ('labels_visible' in spec && typeof spec.labels_visible !== 'boolean') || sr.orientation !== 'horizontal'
        || ('baseline_column' in sr) === ('group_column' in spec) || axis.y_category_column !== sr.y
        || !isFiniteNumber(spec.gap_fraction) || spec.gap_fraction < 0 || spec.gap_fraction >= 1
        || !Array.isArray(spec.colors) || !spec.colors.length || spec.colors.length > 1024
        || !spec.colors.every(isRgb)) return invalid()
      if ('group_column' in spec) {
        if (typeof spec.group_column !== 'string' || !spec.group_column) return invalid()
        const groups = columns[spec.group_column]
        if (!Array.isArray(groups) || groups.length !== columns[sr.y as string].length || !groups.every(v => typeof v === 'string')) return reject('chart_data_invalid')
      }
      if ('row_label_colors' in spec || 'row_labels_visible' in spec) {
        const palette = spec.row_label_colors
        if (!('group_column' in spec) || typeof spec.row_labels_visible !== 'boolean' || !Array.isArray(palette) || !palette.length || palette.length > 1024
          || !palette.every(isRgb)) return invalid()
      }
    }
    if ('baseline_column' in sr) {
      if (sr.kind !== 'bar' || axis.yscale !== 'linear' || typeof sr.baseline_column !== 'string' || !sr.baseline_column ||
        !keysAllowed(sr, contract.FLOATING_BAR_SERIES_KEYS)) return invalid()
      const start = columns[sr.baseline_column], end = columns[sr.orientation ? sr.x as string : sr.y as string]
      if (!Array.isArray(start) || start.length !== end.length || (!sr.orientation && !columns[sr.x as string].every(isFiniteNumber)) || columns[sr.x as string].length !== columns[sr.y as string].length ||
        start.some((v, i) => !isFiniteNumber(v) || !isFiniteNumber(end[i]) || !Number.isFinite((end[i] as number) - v))) return reject('chart_data_invalid')
      if (!sr.orientation) indexedBars.set(sr.id as string, {axes: sr.axes, x: sr.x, y: sr.y})
    }
    if ('bar_gradient' in sr && (sr.orientation !== 'horizontal' || 'fill_scale' in sr || !Array.isArray(sr.bar_gradient)
      || sr.bar_gradient.length < 2 || sr.bar_gradient.length > 256 || !sr.bar_gradient.every(isRgb))) return invalid()
    const polarPolicy: Record<string, unknown> | undefined = axis.polar
    const radar = (sr.region as Record<string, unknown> | undefined)?.shape === 'radar_polygon'
    if (radar !== Boolean(polarPolicy && 'spoke_column' in polarPolicy)) return invalid()
    if (radar) {
      if (sr.kind !== 'region' || sr.x !== polarPolicy?.spoke_column || !keysAllowed(sr.region as object, contract.RADAR_POLYGON_KEYS) ||
        !keysAllowed(sr, contract.RADAR_SERIES_KEYS)) return invalid()
      if (columns[sr.x as string].length !== columns[sr.y as string].length || !columns[sr.y as string].every(isFiniteNumber)) return reject('chart_data_invalid')
    } else if (polarPolicy && 'bar_inner_ratio' in polarPolicy) {
      const spec = sr.radial_bars as Partial<NonNullable<ChartSeries['radial_bars']>> | undefined
      if (sr.kind !== 'bar' || !keysAllowed(sr, contract.RADIAL_BAR_SERIES_KEYS)
        || !keysAllowed(spec, contract.RADIAL_BAR_GROUPS_KEYS) || typeof spec.group_column !== 'string' || !spec.group_column
        || !isFiniteNumber(spec.gap_fraction) || spec.gap_fraction < 0 || spec.gap_fraction >= 1 || !Array.isArray(spec.colors)
        || !spec.colors.length || spec.colors.length > 1024 || !spec.colors.every(isRgb)) return invalid()
      const xs = columns[sr.x as string], ys = columns[sr.y as string], gs = columns[spec.group_column]
      if (!gs || xs.length < 2 || xs.length > 360 || xs.length !== ys.length || xs.length !== gs.length
        || ![...xs, ...gs].every(v => typeof v === 'string' && v) || !ys.every(v => isFiniteNumber(v) && v >= 0)) return reject('chart_data_invalid')
    } else if (polarPolicy && 'sector_column' in polarPolicy) {
      const labels = columns[polarPolicy.sector_column as string]
      const spec = sr.image_spec as ChartImageSpec | undefined
      const grid = (ds.grids as ChartDataset['grids'])?.[sr.grid as string]
      if (sr.kind !== 'image' || !grid || grid.labels || !spec?.extent || spec.cell_groups || spec.cell_gaps
        || !Array.isArray(labels) || labels.length < 2 || labels.length > 360 || !labels.every(v => typeof v === 'string')
        || gridWidths.get(sr.grid as string) !== labels.length || spec.extent[0] !== 0.5 || spec.extent[1] !== labels.length + 0.5
        || spec.extent[2] < 0 || spec.extent[2] >= spec.extent[3]) return invalid()
    } else if (polarPolicy && 'angular_category' in polarPolicy) {
      if (sr.kind !== 'scatter' || (sr.point_scale as ChartSeries['point_scale'])?.category_color !== true
        || sr.x !== polarPolicy.angular_category || sr.y !== polarPolicy.radial_category) return invalid()
    } else if (polarPolicy) {
      if ((sr.kind !== 'line' && sr.kind !== 'scatter') || !keysAllowed(sr, 'angle_scale' in polarPolicy ? contract.CALIBRATED_POLAR_SERIES_KEYS : contract.POLAR_SERIES_KEYS)) return invalid()
      const xs = columns[sr.x as string], ys = columns[sr.y as string]
      if (xs.length !== ys.length || !xs.every(isFiniteNumber) || !ys.every(isFiniteNumber)) return reject('chart_data_invalid')
    }
    if (('radial_bars' in sr) !== !!(polarPolicy && 'bar_inner_ratio' in polarPolicy)) return invalid()
    if ((axis.kind === 'ternary') !== ('ternary' in sr)) return invalid()
    if ('ternary' in sr) {
      const spec = sr.ternary as Partial<NonNullable<ChartSeries['ternary']>> | null
      if (sr.kind !== 'scatter' || !keysAllowed(spec, contract.TERNARY_SCATTER_KEYS) ||
        !oneOf(contract.TERNARY_VERTEX_VALUES, spec.x_vertex) ||
        axis.xscale !== 'linear' || axis.yscale !== 'linear' || 'y_offset' in sr || 'yerr' in sr || 'bar_anchor' in sr) return invalid()
      const names = [sr.x, sr.y, spec.z]
      if (!names.every(hasColumn)) return reject('chart_data_invalid')
      const [a, b, c] = names.map(key => columns[key])
      if (!a.length || a.length !== b.length || a.length !== c.length ||
        ![a, b, c].every(col => col.every(v => isFiniteNumber(v) && v >= 0))) return reject('chart_data_invalid')
    }
    if ('sample_means' in sr) {
      const spec = sr.sample_means as Partial<NonNullable<ChartSeries['sample_means']>> | null
      if (!keysAllowed(spec, contract.SAMPLE_MEANS_KEYS) || sr.kind !== 'line' || (axis.kind ?? 'numeric') !== 'numeric'
        || !keysAllowed(sr, contract.SAMPLE_MEANS_SERIES_KEYS)
        || !Array.isArray(spec.columns) || !spec.columns.length || !spec.columns.every(k => typeof k === 'string') || spec.columns[0] !== sr.y
        || ('marker_gap' in spec && (!isFiniteNumber(spec.marker_gap) || spec.marker_gap < 0 || spec.marker_gap > 2))) return invalid()
      const xs = columns[sr.x as string]
      if (xs.length !== spec.columns.length || !xs.every(isFiniteNumber) || [...new Set(spec.columns)].some(k => !hasColumn(k) || !columns[k]?.length || !columns[k].every(isFiniteNumber))) return reject('chart_data_invalid')
    }
    if ('percentile_guide' in sr) {
      if (sr.kind !== 'line' || sr.x !== sr.y || !keysAllowed(sr, contract.PERCENTILE_GUIDE_SERIES_KEYS) || !isFiniteNumber(sr.percentile_guide) || sr.percentile_guide < 0 || sr.percentile_guide > 100) return invalid()
      const cells = columns[sr.x as string]
      if (!Array.isArray(cells) || !cells.length || !cells.every(isFiniteNumber)) return reject('chart_data_invalid')
    }
    if ('sample_histogram' in sr || 'histogram_normal' in sr) {
      const normal = 'histogram_normal' in sr
      const field = normal ? 'histogram_normal' : 'sample_histogram'
      const spec = sr[field] as Record<string, unknown> | undefined
      const grouped = !normal && spec?.normalization === 'count'
      if (!keysAllowed(spec, normal ? contract.HISTOGRAM_NORMAL_KEYS : grouped ? contract.GROUPED_HISTOGRAM_KEYS : contract.SAMPLE_HISTOGRAM_KEYS) ||
        !keysAllowed(sr, [...contract.LINKED_SERIES_KEYS, field]) ||
        (normal ? sr.kind !== 'line' && sr.kind !== 'band' : sr.kind !== 'bar') || sr.x !== sr.y ||
        (normal && (axis.kind ?? 'numeric') !== 'numeric') ||
        !isFiniteNumber(spec.start) || (!normal && (!isFiniteNumber(spec.baseline) || (!grouped && (!isFiniteNumber(spec.height) || spec.height <= 0)))) ||
        !isFiniteNumber(spec.step) || spec.step <= 0 ||
        (!normal && (!isFiniteNumber(spec.bins) || !Number.isInteger(spec.bins) || spec.bins < 1 || spec.bins > contract.MAX_JSON_NODES))) return invalid()
      const cells = columns[sr.x as string]
      if (!Array.isArray(cells) || !cells.length || !cells.every(isFiniteNumber)) return reject('chart_data_invalid')
      if (grouped) {
        if (typeof spec.group_column !== 'string' || !spec.group_column) return invalid()
        const groups = columns[spec.group_column]
        if (!Array.isArray(groups) || groups.length !== cells.length || !isFiniteNumber(spec.group_index) || !Number.isInteger(spec.group_index) || !isFiniteNumber(spec.group_count) ||
          !groups.every(v => typeof v === 'string' && v.length) || spec.group_index < 0 || spec.group_index >= spec.group_count || spec.group_count * groups.length > contract.MAX_JSON_NODES || spec.group_count !== new Set(groups).size) return reject('chart_data_invalid')
        if ('cache' in spec) {
          const cache = spec.cache as Record<string, unknown> | undefined
          if (!keysAllowed(cache, contract.STORED_GROUP_COUNTS_KEYS) || typeof cache.digest !== 'string' || !/^[0-9a-f]{64}$/.test(cache.digest) ||
            !Array.isArray(cache.counts) || cache.counts.length !== spec.bins ||
            !cache.counts.every(n => isFiniteNumber(n) && Number.isInteger(n) && n >= 0)) return invalid()
          const total = cache.counts.reduce((a, b) => a + b, 0)
          if (total < 1 || total > contract.MAX_JSON_NODES) return invalid()
          if (cache.digest === digestOf([cells, groups, spec.start, spec.step, spec.bins, spec.group_index])) {
            const level = [...new Set(groups)][spec.group_index]
            if (total !== groups.filter(g => g === level).length) return reject('chart_data_invalid')
          }
        }
      }
      if (normal && !cells.some(v => v !== cells[0])) return reject('chart_data_invalid')
      if (!validHistogramExtent(cells, spec.start, spec.step, normal ? undefined : spec.bins as number, grouped ? spec.group_count as number : 1)) return reject('chart_data_invalid')
    }
    if ('point_offsets' in sr) {
      const pairs = sr.point_offsets
      if (sr.kind !== 'scatter' || (axis.kind ?? 'numeric') !== 'numeric' || projection ||
        ('missing_rows' in sr && sr.missing_rows !== 'break') || !keysAllowed(sr, contract.OFFSET_POINT_KEYS) || !Array.isArray(pairs) ||
        !pairs.every(p => Array.isArray(p) && p.length === 2 && p.every(isFiniteNumber))) return invalid()
      const xs = columns[sr.x as string], ys = columns[sr.y as string]
      if (!pairs.length || xs?.length !== pairs.length || ys?.length !== pairs.length ||
        !xs.every((v, i) => isFiniteNumber(v) ? Number.isFinite(v + pairs[i][0]) : sr.missing_rows === 'break' && v === '' && pairs[i][0] === 0) ||
        !ys.every((v, i) => isFiniteNumber(v) ? Number.isFinite(v + pairs[i][1]) : sr.missing_rows === 'break' && v === '' && pairs[i][1] === 0)) return reject('chart_data_invalid')
    }
    const box = sr.quartile_box as SummaryBox | undefined
    if (!('notched_box' in sr) && box?.part === 'summary') {
      if (sr.kind !== 'region' || (axis.kind ?? 'numeric') !== 'numeric' ||
        !keysAllowed(sr, [...contract.BASE_SERIES_KEYS, 'quartile_box', 'dash_stroke']) ||
        !keysAllowed(box, contract.SUMMARY_BOX_KEYS) || !isFiniteNumber(box.width) || box.width <= 0 ||
        ('orientation' in box && box.orientation !== 'horizontal') ||
        ('cap_width' in box && (!isFiniteNumber(box.cap_width) || box.cap_width < 0)) ||
        ('median_width_ratio' in box && (!isFiniteNumber(box.median_width_ratio) || box.median_width_ratio <= 0))) return invalid()
      const x = columns[sr.x as string], y = columns[sr.y as string]
      if (x?.length !== 1 || y?.length !== 5 || !x.every(isFiniteNumber) || !y.every(isFiniteNumber) ||
        y.some((v, i) => i > 0 && v < y[i-1])) return reject('chart_data_invalid')
      if ('outliers' in box) {
        const dots = box.outliers
        if (!keysAllowed(dots, contract.SUMMARY_OUTLIER_KEYS) || !isFiniteNumber(dots.markersize) || dots.markersize <= 0 ||
          ('marker' in dots && !validMarkers([dots.marker], true)) ||
          !isFiniteNumber(dots.markeredgewidth) || dots.markeredgewidth < 0 || ('color' in dots && !isRgb(dots.color)) ||
          ('alpha' in dots && (!isFiniteNumber(dots.alpha) || dots.alpha < 0 || dots.alpha > 1))) return invalid()
        if (typeof dots.column !== 'string' || !Object.prototype.hasOwnProperty.call(columns, dots.column) ||
          !columns[dots.column].length || !columns[dots.column].every(isFiniteNumber)) return reject('chart_data_invalid')
      }
    } else if ('notched_box' in sr || 'quartile_box' in sr) {
      const field = 'notched_box' in sr ? 'notched_box' : 'quartile_box'
      const spec = sr[field] as Record<string, unknown> | undefined
      if (!keysAllowed(spec, contract.BOX_COMPONENT_KEYS) || ('whiskers' in spec && (field !== 'quartile_box' || !oneOf(contract.BOX_WHISKERS_VALUES, spec.whiskers))) || typeof spec.part !== 'string') return invalid()
      const part = spec.part
      if ('cache' in spec) {
        const cache = spec.cache as Record<string, unknown> | undefined
        if (field !== 'quartile_box' || !oneOf(contract.BOX_CACHED_PART_VALUES, part) || !keysAllowed(cache, contract.STORED_BOX_COMPONENT_KEYS) || typeof cache.digest !== 'string' || !/^[0-9a-f]{64}$/.test(cache.digest) ||
          !Array.isArray(cache.values) || cache.values.length !== (part === 'mean' || part === 'median' ? 1 : 2) ||
          !cache.values.every(isFiniteNumber) || cache.values[0] > cache.values[cache.values.length - 1]) return invalid()
      }
      if ('orientation' in spec && (field !== 'quartile_box' || !oneOf(contract.BOX_ORIENTATION_VALUES, spec.orientation))) return invalid()
      if ('markers' in spec && (field !== 'quartile_box' || !oneOf(contract.BOX_MARKER_PART_VALUES, part) || !validMarkers(spec.markers) ||
        new Set(spec.markers.map(m => m.shape)).size !== spec.markers.length)) return invalid()
      const needsWidth = oneOf(contract.BOX_WIDTH_PART_VALUES, part)
      if ('width_samples' in spec) {
        const peers = spec.width_samples
        if (field !== 'quartile_box' || !needsWidth || !Array.isArray(peers) || !peers.includes(sr.y) ||
          peers.some(k => typeof k !== 'string' || !Object.prototype.hasOwnProperty.call(columns, k)) || new Set(peers).size !== peers.length) return invalid()
      }
      const points = field === 'quartile_box' ? ['outliers', 'mean', 'inner_outliers', 'extreme_outliers', 'binned_points'] : ['outliers', 'mean']
      const kind = part === 'body' ? 'region' : points.includes(part) ? 'scatter' : 'line'
      if (!['body', ...points, ...(field === 'quartile_box' ? ['percentile_interval', 'sd_interval'] : []), 'median', 'lower', 'upper', 'low_cap', 'high_cap'].includes(part) || sr.kind !== kind ||
        (axis.kind ?? 'numeric') !== 'numeric' || !keysAllowed(sr, [...contract.LINKED_SERIES_KEYS, field]) ||
        ('edge_width_ratio' in spec && (part !== 'mean' || !isFiniteNumber(spec.edge_width_ratio) || spec.edge_width_ratio < 0 || spec.edge_width_ratio > 1)) ||
        ('width' in spec) !== needsWidth || (needsWidth && (!isFiniteNumber(spec.width) || spec.width <= 0)) ||
        ('neck_fraction' in spec) !== (part === 'body' && field === 'notched_box') || ('neck_fraction' in spec && (!isFiniteNumber(spec.neck_fraction) || spec.neck_fraction <= 0 || spec.neck_fraction > 1))) return invalid()
      const seat = columns[sr.x as string], sample = columns[sr.y as string]
      if (('binning' in spec) !== (part === 'binned_points')) return invalid()
      const bins = spec.binning as DotBinning | undefined
      if ('binning' in spec && (!keysAllowed(bins, contract.DOT_BINS_KEYS) || ('placement' in bins && !oneOf(contract.DOT_BIN_PLACEMENT_VALUES, bins.placement)) || !isFiniteNumber(bins.start) ||
        !isFiniteNumber(bins.step) || bins.step <= 0 || !isFiniteNumber(bins.height) || bins.height <= 0)) return invalid()
      if (bins && 'cache' in bins) {
        const cache = bins.cache
        if (!keysAllowed(cache, contract.STORED_DOT_BINS_KEYS) || typeof cache.digest !== 'string' ||
          !/^[0-9a-f]{64}$/.test(cache.digest) || !Number.isInteger(cache.peak) || cache.peak < 1 || cache.peak > contract.MAX_JSON_NODES ||
          !Array.isArray(cache.occupied) || !cache.occupied.length || cache.occupied.some((v, i, values) =>
            !Number.isInteger(v) || Math.abs(v) > 2 * contract.MAX_JSON_NODES || i > 0 && values[i-1] >= v)) return invalid()
      }
      if (seat.length !== 1 || sample.length < 2 || !seat.every(isFiniteNumber) || !sample.every(isFiniteNumber)) return reject('chart_data_invalid')
      if (bins && !validHistogramExtent(sample, bins.start, bins.step)) return reject('chart_data_invalid')
    }
    if ('box_summary' in sr || 'stored_box_summary' in sr) {
      if (sr.kind !== 'scatter' || ('box_summary' in sr && 'stored_box_summary' in sr)) return invalid()
      const spec = ('box_summary' in sr ? sr.box_summary : sr.stored_box_summary) as Record<string, unknown> | undefined
      if (!spec || typeof spec !== 'object') return invalid()
      let sizes: Record<string, number>
      if ('box_summary' in sr) {
        sizes = { ...contract.BOX_SUMMARY_SIZES }
        if (!keysAllowed(spec, contract.BOX_SUMMARY_KEYS)
          || !oneOf(contract.QUANTILE_METHOD_VALUES, spec.quantile_method) || !isFiniteNumber(spec.whisker_iqr)
          || spec.whisker_iqr < 0 || spec.whisker_iqr > 100) return invalid()
        if ('median' in spec) sizes.median = 2
      } else {
        sizes = contract.STORED_BOX_SUMMARY_SIZES
        if ('calculation' in spec) {
          const rule = spec.calculation as Record<string, unknown> | undefined
          if (!keysAllowed(rule, Object.keys(contract.BOX_CALCULATION))
            || Object.entries(contract.BOX_CALCULATION).some(([name, value]) => rule[name] !== value)) return invalid()
        }
        if (!keysAllowed(spec, contract.STORED_BOX_SUMMARY_KEYS) || !Array.isArray(spec.positions)
          || !spec.positions.length || spec.positions.length > 4) return invalid()
        if (typeof sr.x !== 'string' || !spec.positions.includes(sr.x)) return reject('chart_data_invalid')
        const x = columns[sr.x]
        for (const name of spec.positions) {
          if (typeof name !== 'string' || !name) return invalid()
          if (!x?.length || !columns[name]?.length || summaryTargets.has(name) || Object.hasOwn(m.column_views ?? {}, name)
            || !columns[name].every(v => isFiniteNumber(v) && v === x[0])) return reject('chart_data_invalid')
          summaryTargets.add(name)
        }
      }
      const source = sr.y
      if (typeof source !== 'string' || !source) return invalid()
      if (!columns[source]?.length || !columns[source].every(isFiniteNumber)) return reject('chart_data_invalid')
      summaryInputs.add(source)
      for (const [key, size] of Object.entries(sizes)) {
        const name = spec[key]
        if (typeof name !== 'string' || !name) return invalid()
        if (summaryTargets.has(name) || Object.hasOwn(m.column_views ?? {}, name) || !Array.isArray(columns[name])
          || columns[name].length !== size || !columns[name].every(isFiniteNumber)) return reject('chart_data_invalid')
        summaryTargets.add(name)
      }
    }
    if ('row_groups' in sr) {
      const group = sr.row_groups as Partial<NonNullable<ChartSeries['row_groups']>> | null
      const scatter = sr.kind === 'scatter'
      if (!keysAllowed(group, contract.ROW_GROUPS_KEYS)) return invalid()
      const styleKeys = scatter ? contract.SCATTER_GROUP_STYLE_KEYS
        : 'symbols' in group || 'marker_gap' in group ? contract.LINE_GROUP_STYLE_KEYS : contract.LINE_ALPHA_STYLE_KEYS
      if (('zorder' in group && (!isFiniteNumber(group.zorder) || group.zorder < -5 || group.zorder > 50))
        || (!scatter && sr.kind !== 'line') || (axis.kind ?? 'numeric') !== 'numeric'
        || (scatter && ('dashes' in group || !('symbols' in group)))
        || !keysAllowed(sr, contract.ROW_GROUP_SERIES_KEYS)
        || ('style_sources' in sr && (!('profile_columns' in group) || !group.symbols || typeof group.symbols !== 'object'
          || !keysAllowed(sr.style_sources, contract.SYMBOL_SOURCES_KEYS) || !Object.keys(sr.style_sources).length
          || ('marker' in sr.style_sources && 'fixed_shape' in group.symbols)))
        || (sr.style !== undefined && !keysAllowed(sr.style, styleKeys))
        || !Array.isArray(group.colors) || !group.colors.length || group.colors.length > 1024
        || !group.colors.every(isRgb)
        || (!scatter && (!Array.isArray(group.dashes) || !group.dashes.length || group.dashes.length > 1024
        || !group.dashes.every(d => Array.isArray(d) && d.length <= 32 && !(d.length % 2) && d.every(v => isFiniteNumber(v) && v > 0))))
        || ('column' in group ? typeof group.column !== 'string' || !group.column : !('profile_columns' in group))
        || ('profile_axes' in group && !('profile_columns' in group))) return invalid()
      const profiles = 'profile_columns' in group
      if (profiles && scatter) return invalid()
      if (scatter) groupedScatters.set(String(sr.id), raw as ChartSeries)
      if ('marker_gap' in group && (!profiles || 'symbols' in group || !isFiniteNumber(group.marker_gap) || group.marker_gap <= 0 || group.marker_gap > 10
        || !isFiniteNumber((sr.style as ChartSeries['style'])?.markersize) || Number((sr.style as ChartSeries['style'])?.markersize) <= 0)) return invalid()
      if ('spokes' in group) {
        const spokes = group.spokes
        if (!scatter || !keysAllowed(spokes, contract.GROUP_SPOKES_KEYS)
          || !oneOf(contract.SPOKE_CENTER_VALUES, spokes.center) || !isFiniteNumber(spokes.linewidth) || spokes.linewidth <= 0 || spokes.linewidth > 100) return invalid()
      }
      if ('symbols' in group) {
        const s = group.symbols
        const owner = (sr.style_sources as ChartSeries['style_sources'])?.markersize
        const size = ((owner ? lineStyles.get(owner) : sr.style) as Record<string, unknown> | undefined)?.markersize
        if (!keysAllowed(s, profiles ? contract.PROFILE_SYMBOLS_KEYS : scatter ? contract.SCATTER_SYMBOLS_KEYS : contract.LINE_SYMBOLS_KEYS)
          || ('legend_marker_only' in s && typeof s.legend_marker_only !== 'boolean')
          || (!scatter && !profiles && ![s.gap, s.legend_gap].every(v => isFiniteNumber(v) && v >= 0 && v <= 10))
          || !validMarkers(s.markers)
          || ('sequence_length' in s && ('fixed_shape' in s || !isFiniteNumber(s.sequence_length)
            || !Number.isInteger(s.sequence_length) || s.sequence_length < s.markers.length || s.sequence_length > 1024))
          || !isFiniteNumber(size) || size <= 0) return invalid()
        const shapeOwner = (sr.style_sources as ChartSeries['style_sources'])?.marker
        if (shapeOwner !== undefined) {
          const shared = fixedGroupShapes.get(shapeOwner)
          const shapes = new Set(s.markers.map(m => m.shape))
          if (!shared || shapes.size !== s.markers.length || shared.size !== shapes.size || [...shapes].some(shape => !shared.has(shape))) return invalid()
        }
        if ('fixed_shape' in s) {
          const names = new Set(s.markers.map(m => m.shape))
          if (typeof s.fixed_shape !== 'string' || !names.has(s.fixed_shape) || names.size !== s.markers.length) return invalid()
        }
      }
      const xs = columns[String(sr.x)], ys = columns[String(sr.y)]
      if (group.column === undefined && ys.length > 1024) return reject('chart_data_invalid')
      const levels = group.column === undefined ? ys.map((_, i) => i + 1) : columns[group.column]
      const markers = group.symbols?.markers.length ?? 1024
      const incomplete = (group.symbols?.sequence_length ?? markers) > markers
      if (!Array.isArray(levels) || !levels.length || !(levels.every(v => typeof v === 'string' && v) || (scatter || group.column === undefined) && levels.every(isFiniteNumber))
        || new Set(levels).size > ((scatter || profiles) && !incomplete ? 1024 : markers) || levels.length !== ys.length || (!profiles && xs.length !== ys.length)
        || !xs.every(isFiniteNumber) || !ys.every(isFiniteNumber)) return reject('chart_data_invalid')
      if ('profile_axes' in group) {
        const owners = group.profile_axes
        if (!Array.isArray(owners) || owners.length !== xs.length || new Set(xs).size !== xs.length
          || !owners.every(k => typeof k === 'string' && (k === sr.axes || axesById.get(k)?.right_y_of === sr.axes))) return invalid()
      }
      if (profiles) {
        const names = group.profile_columns
        if (!Array.isArray(names) || !names.length || names.length !== xs.length || names[0] !== sr.y
          || names.includes(String(sr.x)) || new Set(names).size !== names.length
          || !names.every(k => hasColumn(k) && columns[k].length === levels.length
            && columns[k].every(isFiniteNumber))) return reject('chart_data_invalid')
      }
    }
    if ('bridge' in sr) {
      const spec = sr.bridge as Partial<NonNullable<ChartSeries['bridge']>> | null
      const style = sr.style
      if (!keysAllowed(sr, contract.BRIDGE_SERIES_KEYS)
        || sr.kind !== 'bar' || axis.kind !== 'categorical' || axis.category_column !== sr.x || axis.xscale !== 'linear' || axis.yscale !== 'linear'
        || !keysAllowed(spec, contract.BRIDGE_KEYS)
        || !Array.isArray(spec.colors) || spec.colors.length !== 3
        || !spec.colors.every(isRgb)
        || !Array.isArray(spec.subtotal_rows)
        || !spec.subtotal_rows.every((n, i, rows) => Number.isInteger(n) && n >= 0 && n <= 999999999 && (!i || n > rows[i - 1]))
        || (style !== undefined && (!style || typeof style !== 'object' || Array.isArray(style)
          || ['color', 'facecolor', 'face_tint', 'fill_opacity'].some(k => Object.hasOwn(style, k))))) return invalid()
      if ('group_column' in spec && !soleSeries) return invalid()
      if ('panel_header' in spec) {
        const h = spec.panel_header
        if (!keysAllowed(h, contract.PANEL_HEADER_KEYS) || !('group_column' in spec)
          || ('label' in h && typeof h.label !== 'string') || !isFiniteNumber(h.fontsize) || h.fontsize <= 0 || h.fontsize > 256
          || typeof h.fontfamily !== 'string' || !h.fontfamily || ('weight' in h && h.weight !== 'normal' && h.weight !== 'bold')
          || ('style' in h && !oneOf(contract.FONT_STYLE_VALUES, h.style))
          || ![h.color, h.fill].every(isRgb)) return invalid()
      }
      if ('group_column' in spec) {
        if (typeof spec.group_column !== 'string' || !spec.group_column) return invalid()
        const groups = columns[spec.group_column]
        if (!Array.isArray(groups) || groups.length !== columns[sr.y as string].length || !groups.every(g => typeof g === 'string' && g)
          || new Set(groups).size * new Set(columns[sr.x as string]).size > 4096) return reject('chart_data_invalid')
      }
    }
    if ('signed_fill' in sr) {
      const inks = sr.signed_fill as Partial<NonNullable<ChartSeries['signed_fill']>> | null
      const style = sr.style
      if (sr.kind !== 'bar' || 'indexed_stack' in sr || 'fill_scale' in sr ||
        (style !== undefined && (!style || typeof style !== 'object' || Array.isArray(style) ||
          ['color', 'facecolor', 'face_tint', 'fill_opacity'].some(key => Object.hasOwn(style, key)))) ||
        !keysAllowed(inks, contract.SIGNED_FILLS_KEYS) ||
        ![inks.positive, inks.negative].every(isRgb)) return invalid()
      const heights = columns[sr.y as string]
      const positions = columns[sr.x as string]
      if (!heights?.length || heights.length !== positions?.length || heights.some(v => typeof v === 'string')) return reject('chart_data_invalid')
    }
    const contour = sr.kind === 'contour'
    if (contour !== ('contour_scale' in sr)) return invalid()
    if ('stroke_scale' in sr || 'point_scale' in sr || contour) {
      const points = 'point_scale' in sr
      const field = contour ? 'contour_scale' : points ? 'point_scale' : 'stroke_scale'
      const scale = sr[field] as Partial<NonNullable<ChartSeries['point_scale']>> | null
      const density = points && scale && typeof scale === 'object' && 'density' in scale
      if (!keysAllowed(scale, points ? contract.POINT_SCALE_KEYS : contour ? contract.CONTOUR_SCALE_KEYS : contract.STROKE_SCALE_KEYS) ||
        !validChartPalette(scale) || !validColorScaleLayout(scale, 'cbar_node' in sr) ||
        sr.kind !== (contour ? 'contour' : points ? 'scatter' : 'line') || (!points && !['numeric', 'polar'].includes(axis.kind ?? 'numeric')) ||
        !keysAllowed(sr, [...(density ? contract.DENSITY_SERIES_KEYS : contract.MAPPED_SERIES_KEYS), field]) ||
        (sr.style !== undefined && !keysAllowed(sr.style, points || contour ? contract.ALPHA_STYLE_KEYS : contract.LINE_ALPHA_STYLE_KEYS))) return invalid()
      if ('diameter_step' in scale && (!density || !isFiniteNumber(scale.diameter_step) || scale.diameter_step < 1e-9 || scale.diameter_step > 1)) return invalid()
      if (density && (!oneOf(contract.SCATTER_DENSITY_VALUES, scale.density) || !('ternary' in sr)
        || ['column', 'size_column', 'size_key', 'float32_diameter_unit', 'category_color'].some(k => k in scale)
        || !Number.isFinite(scale.levels![scale.levels!.length - 1] - scale.levels![0]))) return invalid()
      const categorical = points && 'category_color' in scale
      if (categorical) {
        if (scale.category_color !== true || scale.column !== sr.y || !polarPolicy || !('angular_category' in polarPolicy)
          || !scale.levels?.every((v, i) => v === i + 0.5)
          || !isRgb(scale.edgecolor)
          || !isFiniteNumber(scale.edgewidth) || scale.edgewidth < 0 || scale.edgewidth > 100) return invalid()
      } else if ('edgewidth' in scale || 'edgecolor' in scale) return invalid()
      const numeric: unknown[] = categorical || density ? [] : [scale.column]
      const stroke = sr.stroke_scale as Partial<NonNullable<ChartSeries['stroke_scale']>> | undefined
      if (stroke && 'links' in stroke) {
        const links = stroke.links
        if (!keysAllowed(links, contract.LINKS_KEYS)
          || !isFiniteNumber(links.curvature) || links.curvature < 0 || links.curvature > 0.5
          || !Array.isArray(links.transparency_percent) || links.transparency_percent.length !== 2
          || !links.transparency_percent.every(v => Number.isInteger(v) && v >= 0 && v <= 100)
          || 'vectors' in stroke || (axis.kind ?? 'numeric') !== 'numeric' || axis.depth_projection
          || axis.xscale !== 'linear' || axis.yscale !== 'linear' || !isFiniteNumber(links.page_unit_pt) || links.page_unit_pt <= 0) return invalid()
        const marker = seriesById.get(links.markers)
        if (!keysAllowed(marker, contract.BASE_SERIES_KEYS) || marker.kind !== 'line' || marker.axes !== sr.axes || marker.x !== sr.x || marker.y !== sr.y
          || marker.style?.marker !== 'o' || marker.style?.linestyle !== 'none') return invalid()
        const refs = [links.node_keys, links.source, links.target, stroke.column]
        if (refs.some(key => !hasColumn(key))) return reject('chart_data_invalid')
        const [names, starts, ends, weights] = refs.map(key => columns[key!])
        const known = new Set(names)
        if (names.length !== columns[sr.x as string].length || !names.every(k => typeof k === 'string' && k.length > 0)
          || known.size !== names.length || !weights.length || starts.length !== weights.length || ends.length !== weights.length
          || !weights.every(w => isFiniteNumber(w) && Math.abs(w) <= 1)
          || starts.some((a, i) => !known.has(a) || !known.has(ends[i]))) return reject('chart_data_invalid')
        numeric.length = 0
      }
      const vectors = stroke?.vectors
      if (stroke && 'vectors' in stroke) {
        if (!keysAllowed(vectors, contract.VECTORS_KEYS)
          || (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear'
          || !isFiniteNumber(vectors.factor) || vectors.factor <= 0 || !isFiniteNumber(vectors.head_length_pt) || vectors.head_length_pt <= 0
          || ('page_unit_pt' in vectors && (!isFiniteNumber(vectors.page_unit_pt) || vectors.page_unit_pt <= 0))
          || !isFiniteNumber(vectors.head_angle) || vectors.head_angle <= 0 || vectors.head_angle >= 180) return invalid()
        numeric.push(vectors.direction, vectors.magnitude)
      }
      if (points) {
        const factor = scale.diameter_factor
        if ('float32_diameter_unit' in scale && (!isFiniteNumber(scale.float32_diameter_unit) || scale.float32_diameter_unit <= 0)) return invalid()
        if (!isFiniteNumber(factor) || factor <= 0) return invalid()
        if ('size_key' in scale) {
          const key = scale.size_key
          if (!keysAllowed(key, contract.BUBBLE_SIZE_GUIDE_KEYS) ||
            !Array.isArray(key.rect) || key.rect.length !== 4 || !key.rect.every(isFiniteNumber) || Math.min(...key.rect.slice(2)) <= 0 ||
            ('range_count' in key ? ('values' in key || !isFiniteNumber(key.range_count) || !Number.isInteger(key.range_count) || key.range_count < 2 || key.range_count > 32)
              : (!Array.isArray(key.values) || !key.values.length || key.values.length > 256 || !key.values.every(v => isFiniteNumber(v) && v >= 0 && Number.isFinite((v * factor) ** 2)))) ||
            !isFiniteNumber(key.fontsize) || key.fontsize <= 0 || key.fontsize > 256 ||
            ('fontfamily' in key && (typeof key.fontfamily !== 'string' || !key.fontfamily)) || typeof key.visible !== 'boolean' ||
            ('stepped_leader' in key && typeof key.stepped_leader !== 'boolean')) return invalid()
        }
        if (density && !Number.isFinite(factor * factor)) return invalid()
        if (!density) numeric.push(scale.size_column)
      }
      if (!categorical && (!points || !axis.category_column)) numeric.push(sr.x)
      if (!categorical && (!points || !axis.y_category_column)) numeric.push(sr.y)
      if (numeric.some(k => !hasColumn(k) || !columns[k].length ||
        columns[k].length !== columns[sr.x as string].length || !columns[k].every(isFiniteNumber))) return reject('chart_data_invalid')
      if (contour) {
        if ((axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear') return invalid()
        const xs = columns[sr.x as string] as number[]
        const ys = columns[sr.y as string] as number[]
        if (xs.length < 3 || new Set(xs.map((x, i) => JSON.stringify([x, ys[i]]))).size !== xs.length ||
          !xs.some((x, i) => (xs[1] - xs[0]) * (ys[i] - ys[0]) !== (ys[1] - ys[0]) * (x - xs[0]))) return reject('chart_data_invalid')
      }
      if (vectors && !(columns[vectors.magnitude] as number[]).every(v => v >= 0 && Number.isFinite(v * vectors.factor))) return reject('chart_data_invalid')
      if (points && !density && !(columns[scale.size_column!] as number[]).every(v => v >= 0 && Number.isFinite((v * scale.diameter_factor!) ** 2))) return reject('chart_data_invalid')
    }
    if ('width_column' in sr || 'fill_scale' in sr) {
      if (sr.kind !== 'bar' || 'indexed_stack' in sr) return invalid()
      const required = sr.orientation === 'horizontal' ? [sr.x] : [sr.x, sr.y]
      if ('width_column' in sr) {
        if ('grouped_intervals' in sr || axis.xscale !== 'linear' || (sr.style && typeof sr.style === 'object' &&
          ('bar_width' in sr.style || 'bar_width_fraction' in sr.style))) return invalid()
        required.push(sr.width_column)
      }
      if ('fill_scale' in sr) {
        const scale = sr.fill_scale as Partial<NonNullable<ChartSeries['fill_scale']>> | null
        if (!keysAllowed(scale, contract.BAR_FILL_SCALE_KEYS) || !validChartPalette(scale)) return invalid()
        required.push(scale.column)
      }
      if (required.some(key => !hasColumn(key) || !columns[key].length
          || columns[key].length !== columns[sr.x as string].length || !columns[key].every(isFiniteNumber))) return reject('chart_data_invalid')
    }
    if ('style_sources' in sr) {
      const links = sr.style_sources
      if (!keysAllowed(links, contract.STYLE_SOURCE_KEYS)) return invalid()
      for (const [prop, source] of Object.entries(links)) {
        if (typeof source !== 'string') return invalid()
        if (prop === 'alpha' && priorBars.has(source) && (sr.kind === 'line' || sr.kind === 'errorbar')) {
          const anchor = sr.bar_anchor as ChartSeries['bar_anchor']
          const parent = priorBars.get(anchor?.series ?? source)
          if (!parent || 'error_anchor' in sr || (sr.kind === 'line' && !anchor) ||
            (sr.style && typeof sr.style === 'object' && prop in sr.style) ||
            !Object.hasOwn(priorBars.get(source)?.style ?? {}, prop) ||
            (parent.style_sources?.alpha ?? parent.id) !== source ||
            parent.axes !== sr.axes || parent.x !== sr.x || parent.y !== sr.y) return invalid()
          continue
        }
        if (sr.kind === 'errorbar') {
          const parent = symbolParents.get((sr.error_anchor as ChartSeries['error_anchor'])?.symbol ?? '')
          if (prop !== 'alpha' || !parent || (parent.style_sources?.alpha ?? parent.id) !== source ||
            !Object.hasOwn(lineStyles.get(source) ?? {}, prop) || (sr.style && typeof sr.style === 'object' && prop in sr.style)) return invalid()
          continue
        }
        if (sr.kind === 'band') {
          if (!['alpha', 'facecolor'].includes(prop) || !Object.hasOwn(bandStyles.get(source) ?? {}, prop) || (sr.style && typeof sr.style === 'object' && prop in sr.style)) return invalid()
          continue
        }
        if (sr.kind === 'bar') {
          const owner = 'sample_histogram' in sr && regionIds.has(source) && ['facecolor', 'edgecolor', 'linewidth'].includes(prop) ? lineStyles.get(source) : priorBars.get(source)?.style
          if (!['visible', 'facecolor', 'hatch', 'hatch_linewidth', 'hatchcolor', 'edgecolor', 'linewidth', 'alpha'].includes(prop) || !Object.hasOwn(owner ?? {}, prop) ||
            (sr.style && typeof sr.style === 'object' && prop in sr.style)) return invalid()
          continue
        }
        if (sr.kind === 'line' && prop === 'visible' && bandStyles.has(source)) {
          if (!Object.hasOwn(bandStyles.get(source) ?? {}, prop) || (sr.style && typeof sr.style === 'object' && prop in sr.style)) return invalid()
          continue
        }
        const owner = lineStyles.get(source) ?? {}
        const sourceProp = prop === 'color' && regionIds.has(source) ? 'edgecolor' : prop
        if (!['line', 'scatter', 'region'].includes(sr.kind as string) || ['hatch', 'hatch_linewidth', 'hatchcolor'].includes(prop) ||
          (prop === 'visible' && (sr.kind !== 'line' || (sr.bar_anchor as ChartSeries['bar_anchor'])?.color !== 'face')) ||
          (prop === 'facecolor' && (sr.kind !== 'region' || !regionIds.has(source))) ||
          (sr.kind === 'region' && !['facecolor', 'edgecolor', 'linewidth', 'alpha'].includes(prop) && !(radar && prop === 'linestyle')) ||
          (prop === 'edgecolor' && sr.kind !== 'region') || (prop === 'linestyle' && sr.kind !== 'line' && !radar) ||
          !Object.hasOwn(owner, sourceProp) || (sr.style && typeof sr.style === 'object' && prop in sr.style)) return invalid()
      }
    }
    if (sr.kind === 'band' && sr.style && typeof sr.style === 'object') bandStyles.set(String(sr.id), sr.style)
    if (sr.kind === 'bar') priorBars.set(sr.id, raw)
    if ((sr.kind === 'line' || sr.kind === 'scatter' || sr.kind === 'region') && sr.style && typeof sr.style === 'object') {
      if (sr.kind === 'region') regionIds.add(sr.id as string)
      lineStyles.set(sr.id as string, Object.fromEntries(Object.entries(sr.style).filter(([key]) =>
        (sr.kind !== 'region' || ['facecolor', 'edgecolor', 'linewidth', 'alpha'].includes(key) || (radar && key === 'linestyle')) && (key !== 'linestyle' || sr.kind === 'line' || radar))))
    }
    const symbols = (sr.row_groups as ChartSeries['row_groups'])?.symbols
    if (symbols?.fixed_shape) {
      lineStyles.set(String(sr.id), { ...lineStyles.get(String(sr.id)), marker: symbols.fixed_shape })
      fixedGroupShapes.set(String(sr.id), new Set(symbols.markers.map(m => m.shape)))
    }
    if ('dash_stroke' in sr || 'line_cap' in sr || 'line_join' in sr) {
      if ((sr.kind !== 'line' && box?.part !== 'summary') || ['row_groups', 'stroke_scale', 'sample_means'].some(key => key in sr)
        || ('line_cap' in sr && !oneOf(contract.LINE_CAP_VALUES, sr.line_cap))
        || ('line_join' in sr && !oneOf(contract.STROKE_JOIN_VALUES, sr.line_join))
        || ('dash_stroke' in sr && !validDashStroke(sr.dash_stroke, box?.part !== 'summary'))) return invalid()
    }
    if ('separate_strokes' in sr && (sr.separate_strokes !== true || sr.kind !== 'line' || sr.missing_rows !== 'break')) return invalid()
    if ((sr.kind === 'scatter' || sr.kind === 'line') && keysAllowed(sr, contract.ERROR_SYMBOL_SERIES_KEYS) &&
      !(sr.style && typeof sr.style === 'object' && 'marker_stride' in sr.style) && !projection) {
      symbolParents.set(sr.id, sr as unknown as ChartSeries)
    }
    if ('error_anchor' in sr) {
      const a = sr.error_anchor as Partial<NonNullable<ChartSeries['error_anchor']>> | null
      if (!keysAllowed(a, contract.ERROR_ANCHOR_KEYS) || typeof a.symbol !== 'string') return invalid()
      const parent = symbolParents.get(a.symbol)
      if (sr.kind !== 'errorbar' || typeof sr.yerr !== 'string' || !sr.yerr || !keysAllowed(sr, contract.ANCHORED_ERROR_SERIES_KEYS) ||
        !parent || (parent.kind === 'line' && !('band_fill' in a)) || parent.axes !== sr.axes || parent.x !== sr.x || parent.y !== sr.y ||
        ('color' in a && (a.color !== 'edge' || (sr.style && typeof sr.style === 'object' && 'color' in sr.style)))) return invalid()
      if ('band_fill' in a) {
        const fill = a.band_fill, style = sr.style
        if (!(isRgb(fill) || fill === 'none' ||
              (isFiniteNumber(fill) && Number.isInteger(fill) && fill >= 0 && fill <= 100)) ||
            !style || typeof style !== 'object' || !('linestyle' in style) || style.linestyle !== 'none' ||
            'capsize' in style || 'cap_thickness' in style || 'style_sources' in sr ||
            (fill === 'none' && 'alpha' in style)) return invalid()
      }
    }
    if ('bar_anchor' in sr) {
      const a = sr.bar_anchor as Partial<NonNullable<ChartSeries['bar_anchor']>> | null
      if (!keysAllowed(a, contract.BAR_ANCHOR_KEYS) || typeof a.series !== 'string') return invalid()
      const parent = indexedBars.get(a.series)
      if (!parent || !['line', 'scatter', 'errorbar'].includes(sr.kind as string) || 'y_offset' in sr ||
        parent.axes !== sr.axes || parent.x !== sr.x || parent.y !== sr.y ||
        ('order' in a && (!oneOf(contract.BAR_ANCHOR_ORDER_VALUES, a.order) || sr.kind !== 'line')) ||
        ('gaps' in a && (a.gaps !== true || sr.kind !== 'line' || !keysAllowed(a, contract.GAP_ANCHOR_KEYS) || 'connection' in sr)) ||
        ('marker_edge' in a && (typeof a.marker_edge !== 'string' || !a.marker_edge || sr.kind !== 'errorbar' || typeof sr.yerr !== 'string' || !sr.yerr)) ||
        ('color' in a && (!((a.color === 'edge' && sr.kind === 'errorbar') || (a.color === 'face' && sr.kind === 'line' && solidPlanes.has(a.series))) ||
          (sr.style && typeof sr.style === 'object' && 'color' in sr.style)))) return invalid()
      if ('markers' in a || 'stem_profiles' in a) {
        if (sr.kind !== 'line' || a.order !== 'x' || ('markers' in a && 'stem_profiles' in a)) return invalid()
        if (!validMarkers('markers' in a ? a.markers : a.stem_profiles)) return invalid()
        if ('stem_profiles' in a && a.stem_profiles?.some(m => !('stem_bounds' in m))) return invalid()
      }
      if ((sr.kind === 'line' || sr.kind === 'scatter') && !(sr.style && typeof sr.style === 'object' && 'marker_stride' in sr.style))
        anchoredMarkers.set(sr.id as string, a.series)
      if (a.marker_edge) clearances.push([a.marker_edge, a.series])
    }
    if ('anchored_stack' in sr) {
      const spec = sr.anchored_stack as Partial<NonNullable<ChartSeries['anchored_stack']>> | null
      const members = spec?.members
      if (!keysAllowed(sr, contract.ANCHORED_COLUMN_SERIES_KEYS) ||
          !keysAllowed(spec, contract.ANCHORED_STACK_KEYS) ||
          sr.kind !== 'bar' || (axis.kind ?? 'numeric') !== 'numeric' || projection ||
          axis.xscale !== 'linear' || axis.yscale !== 'linear' || typeof spec.anchor_y !== 'string' ||
          !Array.isArray(members) || !members.length || members.length > 64 || !members.every(k => typeof k === 'string') ||
          new Set(members).size !== members.length || !members.includes(sr.y as string) || typeof spec.normalize !== 'boolean' ||
          ![spec.width_fraction, spec.height_fraction].every(v => isFiniteNumber(v) && v > 0 && v <= 1) ||
          ('style' in sr && (!keysAllowed(sr.style, contract.ANCHORED_COLUMN_STYLE_KEYS)))) return invalid()
      const rows = columns[sr.x as string]?.length
      if (!rows || ![sr.x as string, spec.anchor_y, ...members].every(k => hasColumn(k) && columns[k].length === rows &&
          columns[k].every(v => isFiniteNumber(v) && (!members.includes(k) || v >= 0)))) return reject('chart_data_invalid')
    }
    if ('indexed_stack' in sr) {
      indexedBars.set(sr.id as string, { axes: sr.axes, x: sr.x, y: sr.y })
      const stack = sr.indexed_stack as Partial<NonNullable<ChartSeries['indexed_stack']>> | null
      const host = axis.right_y_of ?? axis.id
      const previous = stackAxes.get(host)
      const owners = stackOwners.get(host) ?? new Map<string, string>()
      if (sr.kind !== 'bar' || !keysAllowed(stack, contract.INDEXED_COLUMN_STACK_KEYS) ||
        ('x_mode' in stack && !oneOf(contract.STACK_X_MODE_VALUES, stack.x_mode)) || ('paint_order' in stack && !oneOf(contract.STACK_PAINT_ORDER_VALUES, stack.paint_order)) ||
        typeof stack.group !== 'string' || !stack.group || !isFiniteNumber(stack.span) || stack.span <= 0 || stack.span > 1 ||
        ('span_steps' in stack && (!isFiniteNumber(stack.span_steps) || !Number.isInteger(stack.span_steps) || stack.span_steps < 1 || stack.span_steps > 65535 ||
          Math.round(stack.span * stack.span_steps) < 1 || Math.abs(stack.span * stack.span_steps - Math.round(stack.span * stack.span_steps)) > 1e-9)) ||
        ((axis.kind ?? 'numeric') !== 'numeric' && axis.category_column !== sr.x) || axis.xscale !== 'linear' || axis.yscale !== 'linear' ||
        (sr.style && typeof sr.style === 'object' && 'bar_width' in sr.style) ||
        (previous && (previous.x !== sr.x || previous.span !== stack.span || previous.steps !== stack.span_steps))) return invalid()
      if (owners.has(stack.group) && owners.get(stack.group) !== axis.id) return invalid()
      owners.set(stack.group, axis.id)
      stackOwners.set(host, owners)
      stackAxes.set(host, { x: sr.x, span: stack.span, steps: stack.span_steps })
      if (stack.x_mode === 'data' && ((axis.kind ?? 'numeric') !== 'numeric' || !columns[sr.x as string].every(isFiniteNumber))) return reject('chart_data_invalid')
      const heights = columns[sr.y as string]
      if (!heights.length || heights.length !== columns[sr.x as string].length || !heights.every(v => v === '' || isFiniteNumber(v))) return reject('chart_data_invalid')
    }
    if ('raster_extent' in sr) {
      const extent = sr.raster_extent
      if (sr.kind !== 'image' || 'image_spec' in sr || 'cbar_node' in sr || projection ||
        (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear' ||
        !soleSeries ||
        !Array.isArray(extent) || extent.length !== 4 || !extent.every(isFiniteNumber) ||
        extent[0] >= extent[1] || extent[2] >= extent[3]) return invalid()
    }
    if (sr.kind === 'chord' || 'chord' in sr) {
      const spec = sr.chord as ChartChord | undefined
      if (sr.kind !== 'chord' || !spec || typeof spec !== 'object' || !keysAllowed(sr, contract.CHORD_SERIES_KEYS)
        || !keysAllowed(spec, contract.CHORD_KEYS)
        || (axis.kind ?? 'numeric') !== 'numeric' || projection || axis.xscale !== 'linear' || axis.yscale !== 'linear'
        || !soleSeries
        || !isFiniteNumber(spec.radius) || spec.radius <= 0 || spec.radius > 10
        || !isFiniteNumber(spec.thickness) || spec.thickness <= 0 || spec.thickness >= 1
        || ![spec.start_angle, spec.gap_angle].every(a => isFiniteNumber(a) && a >= 0 && a < 360)
        || !isFiniteNumber(spec.tick_step) || spec.tick_step <= 0
        || ![spec.tick_fontsize, spec.label_fontsize].every(a => isFiniteNumber(a) && a > 0 && a <= 512)
        || !isFiniteNumber(spec.edgewidth) || spec.edgewidth < 0 || spec.edgewidth > 512
        || ![spec.link_alpha, spec.node_alpha].every(a => isFiniteNumber(a) && a >= 0 && a <= 1)
        || typeof spec.fontfamily !== 'string' || !spec.fontfamily.length || !keysAllowed(spec.scale, contract.PALETTE_KEYS) || !validChartPalette(spec.scale)
        || !Array.isArray(spec.colors) || !spec.colors.length || spec.colors.length > 1024
        || !spec.colors.every(isRgb)) return invalid()
      const keys = [sr.x, sr.y, spec.weight, spec.color_column]
      if (keys.some(k => typeof k !== 'string' || !k.length)) return invalid()
      if (!keys.every(hasColumn) || new Set(keys).size !== 4) return reject('chart_data_invalid')
      const [xs, ys, weights, signed] = keys.map(k => columns[k as string])
      if (!xs.length || xs.length > 16384 || ![ys, weights, signed].every(col => col.length === xs.length)
        || ![xs, ys].every(col => col.every(v => typeof v === 'string' && v.length))
        || !weights.every(v => isFiniteNumber(v) && v >= 0) || !signed.every(isFiniteNumber)) return reject('chart_data_invalid')
      const totals = new Map<unknown, number>()
      const rows = new Map<unknown, Set<unknown>>()
      for (let i = 0; i < xs.length; ++i) {
        const a = xs[i]
        const b = ys[i]
        const destinations = rows.get(a) ?? new Set<unknown>()
        if (destinations.has(b)) return reject('chart_data_invalid')
        rows.set(a, destinations.add(b))
        const weight = a === b ? 0 : Number(weights[i])
        totals.set(a, (totals.get(a) ?? 0) + weight)
      }
      if (rows.size < 2 || rows.size > 128 || rows.size * spec.gap_angle >= 360
        || [...rows].some(([a, ends]) => [...ends].some(b => !rows.get(b)?.has(a)))
        || [...totals.values()].some(w => w <= 0) || !Number.isFinite([...totals.values()].reduce((sum, w) => sum + w, 0))) return reject('chart_data_invalid')
    }
    if (sr.kind === 'pie' || 'pie' in sr) {
      const spec = sr.pie as ChartSeries['pie']
      const pen = (sr.style ?? {}) as Record<string, unknown>
      const levels = spec?.subcategories
      const scale = spec?.scale
      const colors = scale ? scale.colors : spec?.colors
      if (sr.kind !== 'pie' || !keysAllowed(spec, contract.PIE_SECTORS_KEYS) ||
        ('scale' in spec || 'sibling_lightness' in spec) !== ('subcategories' in spec) || ('colors' in spec) === ('scale' in spec) ||
        ('sibling_lightness' in spec && ('scale' in spec || !Array.isArray(spec.sibling_lightness) || spec.sibling_lightness.length !== levels?.length ||
          spec.sibling_lightness.some(step => !Number.isInteger(step) || Math.abs(step) > 240))) ||
        ('scale' in spec && (!keysAllowed(scale, contract.COLOR_SCALE_KEYS) || !validChartPalette(scale) || !validColorScaleLayout(scale, 'cbar_node' in sr))) ||
        ('cbar_node' in sr && !scale?.colorbar_rect) ||
        ('subcategories' in spec && (!Array.isArray(levels) || !levels.length || levels.length > 15 ||
          levels.some(key => !hasColumn(key)) || new Set([sr.x, sr.y, ...levels]).size !== levels.length + 2 || 'labels' in spec)) ||
        !keysAllowed(sr, contract.PIE_SERIES_KEYS) || !keysAllowed(pen, contract.SECTOR_PEN_KEYS) ||
        ('edgecolor' in pen && pen.edgecolor !== 'none' && !isRgb(pen.edgecolor)) ||
        ('linewidth' in pen && (!isFiniteNumber(pen.linewidth) || pen.linewidth < 0)) ||
        (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' || axis.yscale !== 'linear' ||
        !soleSeries ||
        !isFiniteNumber(spec.radius) || spec.radius <= 0 || spec.radius > 655.35 ||
        ('sweep_angle' in spec && (!isFiniteNumber(spec.sweep_angle) || spec.sweep_angle <= 0 || spec.sweep_angle > 360)) ||
        ('color_by_row' in spec && (spec.color_by_row !== true || levels || scale)) ||
        !isFiniteNumber(spec.start_angle) || spec.start_angle < 0 || spec.start_angle >= 360 ||
        ('hole_fraction' in spec && (!isFiniteNumber(spec.hole_fraction) || spec.hole_fraction < 0 || spec.hole_fraction >= 1)) ||
        ('min_label_percent' in spec && (!levels || !isFiniteNumber(spec.min_label_percent) || spec.min_label_percent < 0 || spec.min_label_percent > 100)) ||
        ('ring_gap' in spec && (!levels || !isFiniteNumber(spec.ring_gap) || spec.ring_gap < -1)) ||
        typeof spec.clockwise !== 'boolean' || !Array.isArray(colors) || !colors.length || colors.length > 1024 ||
        !colors.every(isRgb)) return invalid()
      const xs = columns[sr.x as string], ys = columns[sr.y as string]
      if (levels?.some(key => columns[key].length !== xs?.length || !columns[key].every(v => typeof v === 'string' && v))) return reject('chart_data_invalid')
      if (!xs?.length || xs.length !== ys?.length || !xs.every(v => typeof v === 'string' && v.length > 0) ||
        new Set(xs).size > 1024 || !ys.every(v => isFiniteNumber(v) && v >= 0) || !ys.some(v => isFiniteNumber(v) && v > 0)) return reject('chart_data_invalid')
      if ('continue_final_ramp' in spec && (!('sibling_lightness' in spec) || typeof spec.continue_final_ramp !== 'boolean')) return invalid()
      if ('global_categories' in spec) {
        const keys = spec.global_categories
        if (!Array.isArray(keys) || !keys.length || keys.some(key => ![sr.x, ...(levels ?? [])].includes(key)) ||
          new Set(keys).size !== keys.length) return invalid()
      }
      if ('sector_order' in spec) {
        const order = spec.sector_order
        if (!order || typeof order !== 'object' || Array.isArray(order) || !Object.keys(order).length ||
          Object.entries(order).some(([key, rows]) => ![sr.x, ...(levels ?? [])].includes(key) ||
            !Array.isArray(rows) || !rows.length || rows.length > 1024 ||
            rows.some(row => !Number.isInteger(row) || row < 0 || row >= xs.length) || new Set(rows).size !== rows.length)) return invalid()
      }
      if (levels) {
        const paths = new Set<string>()
        const sources = [xs, ...levels.map(key => columns[key])]
        for (let row = 0; row < xs.length; row++) {
          const prefix = []
          for (const source of sources) {
            prefix.push(source[row])
            paths.add(JSON.stringify(prefix))
          }
          if (paths.size > 1024) return reject('chart_data_invalid')
        }
      }
      if ('labels' in spec) {
        const labels = spec.labels
        if (!labels || typeof labels !== 'object' || Array.isArray(labels) ||
          ('fontfamily' in labels && (!Array.isArray(labels.fontfamily) || !labels.fontfamily.length || labels.fontfamily.length > 16 ||
            !labels.fontfamily.every(s => typeof s === 'string' && s.length > 0))) || !validSectorFont(labels.fontsize)) return invalid()
        if ('content' in labels) {
          if (!keysAllowed(labels, contract.CENTERED_SECTOR_LABEL_KEYS) || labels.content !== 'category' ||
            typeof labels.bold !== 'boolean' || !isFiniteNumber(labels.radial_offset) || Math.abs(labels.radial_offset) > 328) return invalid()
        } else if (!keysAllowed(labels, contract.SECTOR_LABEL_KEYS) || !isFiniteNumber(labels.distance) || labels.distance < 0 ||
          labels.distance > 10 || !Number.isInteger(labels.decimals) || labels.decimals < 0 || labels.decimals > 12) return invalid()
        if ('line_box' in labels && (!Array.isArray(labels.line_box) || labels.line_box.length !== 3 ||
          !labels.line_box.every(n => isFiniteNumber(n) && n > 0 && n <= 10))) return invalid()
        if (!validSectorRows(labels.rows, xs.length)) return invalid()
      }
      if ('ring_labels' in spec) {
        const policies = spec.ring_labels
        if (!levels || !Array.isArray(policies) || policies.length !== levels.length + 1 || !policies.every(p => p === null ||
          (keysAllowed(p, contract.RING_LABELS_KEYS) &&
           oneOf(contract.SECTOR_LABEL_CONTENT_VALUES, p.content) && typeof p.bold === 'boolean' && typeof p.fontfamily === 'string' && p.fontfamily.length > 0 &&
           (!('radial_offset' in p) || (isFiniteNumber(p.radial_offset) && Math.abs(p.radial_offset) <= 328)) &&
           Number.isInteger(p.decimals) && p.decimals >= 0 && p.decimals <= 12 && validSectorFont(p.fontsize) && validSectorRows(p.rows, xs.length)))) return invalid()
      }
    }
    if ((sr.kind === 'bar' || sr.kind === 'errorbar') && 'yerr' in sr) {
      if (!hasColumn(sr.yerr)) return reject('chart_data_invalid')
      const errors = columns[sr.yerr]
      if (!errors.length || errors.length !== columns[sr.x as string].length || errors.length !== columns[sr.y as string].length ||
        !errors.every(v => isFiniteNumber(v) && v >= 0)) return reject('chart_data_invalid')
    }
    const polygonRuns = sr.kind === 'region' && sr.missing_rows === 'break' &&
      (sr.region as Record<string, unknown> | undefined)?.shape === 'polygon'
    if (sr.kind === 'region' && 'missing_rows' in sr && !polygonRuns) return invalid()
    if (!radar && (sr.kind === 'region' || 'region' in sr) && !('notched_box' in sr || 'quartile_box' in sr)) {
      const spec = sr.region as Record<string, unknown> | undefined
      const polygon = spec?.shape === 'polygon' || spec?.shape === 'polygon_exterior'
      const violin = spec?.shape === 'half_violin'
      const prediction = spec?.shape === 'prediction_ellipses'
      const span = spec?.shape === 'panel_span'
      const regionKeys = violin ? contract.VIOLIN_KEYS : prediction ? contract.PREDICTION_ELLIPSES_KEYS
        : spec?.shape === 'polygon' ? contract.INTERIOR_POLYGON_KEYS
        : polygon ? contract.POLYGON_KEYS : span ? contract.PANEL_SPAN_KEYS : contract.CENTERED_REGION_KEYS
      if (sr.kind !== 'region' || !keysAllowed(spec, regionKeys)
        || !oneOf(contract.REGION_SHAPE_VALUES, spec.shape)
        || (axis.kind ?? 'numeric') !== 'numeric') return invalid()
      if (prediction) {
        const source = typeof spec.source === 'string' ? groupedScatters.get(spec.source) : undefined
        if (!source || source.kind !== 'scatter' || !source.row_groups?.symbols || !source.row_groups.column ||
          source.axes !== sr.axes || source.x !== sr.x || source.y !== sr.y ||
          !isFiniteNumber(spec.level) || spec.level <= 0 || spec.level >= 1 ||
          !isFiniteNumber(spec.tint) || !Number.isInteger(spec.tint) || spec.tint < 0 || spec.tint > 100 ||
          !keysAllowed(sr.style, contract.PREDICTION_STYLE_KEYS) ||
          !('linewidth' in sr.style && 'fill_opacity' in sr.style)) return invalid()
      }
      if (violin && (('sample_bandwidth_sd' in spec && (!isFiniteNumber(spec.sample_bandwidth_sd) || spec.sample_bandwidth_sd <= 0)) || sr.x !== sr.y || typeof spec.side !== 'string' || !oneOf(contract.VIOLIN_SIDE_VALUES, spec.side) ||
        !isFiniteNumber(spec.position) || !isFiniteNumber(spec.width) || spec.width <= 0 ||
        !Number.isFinite(spec.position + (spec.side === 'left' || spec.side === 'bottom' ? -spec.width : spec.width)))) return invalid()
      if (violin && (columns[sr.y as string]?.length ?? 0) < 2) return reject('chart_data_invalid')
      if (span) {
        const edges = spec.panel_edges
        if (!Array.isArray(edges) || edges.length < 1 || edges.length > 4 || new Set(edges).size !== edges.length ||
          edges.some(e => !oneOf(contract.PANEL_EDGE_VALUES, e))) return invalid()
        for (const dim of ['x', 'y'] as const) {
          const values = columns[sr[dim] as string]
          if (values.length + edges.filter(e => e[0] === dim).length !== 2 || !values.every(isFiniteNumber) ||
            (values.length === 2 && values[0] >= values[1]) ||
            (axis[dim === 'x' ? 'xscale' : 'yscale'] === 'log' && values.some(v => v <= 0))) return reject('chart_data_invalid')
        }
      }
      const keys = span ? [] : violin || prediction || polygon ? [sr.x, sr.y] : [sr.x, sr.y, spec.radius_x, spec.radius_y]
      if (polygon && (columns[sr.x as string]?.length ?? 0) < 3) return reject('chart_data_invalid')
      if (!keys.every(k => hasColumn(k)
        && columns[k].length === columns[sr.x as string].length && columns[k].every(v => isFiniteNumber(v) || (polygonRuns && v === '')))) return reject('chart_data_invalid')
      if ('interior_lines' in spec && ('missing_rows' in sr ||
        !validInteriorLines(spec.interior_lines, columns[sr.x as string].length))) return invalid()
    }
    const observation = (v: unknown) => isFiniteNumber(v) || ((sr.skip_missing === true || 'missing_rows' in sr) && v === '')
    if ('missing_rows' in sr) {
      if (!oneOf(contract.MISSING_ROWS_VALUES, sr.missing_rows as string) || (sr.missing_rows === 'close' && sr.kind !== 'line') || (!polygonRuns && !['line', 'scatter', 'band'].includes(sr.kind as string)) ||
        (axis.kind ?? 'numeric') !== 'numeric' || projection ||
        ('connection' in sr && (sr.connection !== 'bspline' || sr.missing_rows === 'close')) ||
        !keysAllowed(sr, contract.MISSING_ROWS_SERIES_KEYS)) return invalid()
    }
    if ('skip_missing' in sr) {
      if (sr.skip_missing !== true || !projection?.camera || !['line', 'band'].includes(sr.kind as string) || (sr.kind === 'band' && sr.to_axis_floor !== true)) return invalid()
    }
    if ('skip_missing' in sr || 'missing_rows' in sr) {
      const xs = columns[sr.x as string], ys = columns[sr.y as string]
      if (!xs?.length || xs.length !== ys?.length || !xs.every(observation) || !ys.every(observation)) return reject('chart_data_invalid')
      if (sr.missing_rows === 'close' || polygonRuns) {
        let vertices = 0
        for (let row = 0; row < xs.length; row++) {
          if (xs[row] === '' || ys[row] === '') {
            if (xs[row] !== '' || ys[row] !== '' || vertices < 3) return reject('chart_data_invalid')
            vertices = 0
          } else vertices++
        }
        if (vertices < 3) return reject('chart_data_invalid')
      }
    }
    if ('interval_scale_source' in sr) {
      if (typeof sr.interval_scale_source !== 'string') return invalid()
      const owner = seriesById.get(sr.interval_scale_source)
      if (!owner || !('stroke_scale' in owner) || !projection || owner.axes !== sr.axes ||
        !['line', 'band'].includes(sr.kind as string) || (sr.kind === 'band' && sr.to_axis_floor !== true) ||
        !keysAllowed(sr, sr.kind === 'band' ? contract.INTERVAL_BAND_KEYS : contract.INTERVAL_LINE_KEYS) || !keysAllowed(sr.style ?? {}, contract.LINE_ALPHA_STYLE_KEYS)) return invalid()
    }
    const floor = 'to_axis_floor' in sr
    if (floor && (sr.to_axis_floor !== true || sr.kind !== 'band' || 'y2' in sr || 'boundary_series' in sr)) return invalid()
    if ('boundary_series' in sr && (sr.kind !== 'band' || !axis.y_stack)) return invalid()
    if (sr.kind === 'band') {
      const y2 = floor || 'histogram_normal' in sr ? sr.y : sr.y2
      if (!hasColumn(y2)) return reject('chart_data_invalid')
      const xs = columns[sr.x as string], ys = columns[sr.y as string], other = columns[y2]
      if (!xs.length || xs.length !== ys.length || xs.length !== other.length) return reject('chart_data_invalid')
      if ('missing_rows' in sr && [xs, ys, other].some(c => c.includes(''))) {
        const known = xs.filter(isFiniteNumber)
        if (!known.every((v, i) => !i || v > known[i - 1]) && !known.every((v, i) => !i || v < known[i - 1])) return reject('chart_data_invalid')
        if ((axis.xscale === 'log' && known.some(v => v <= 0)) ||
          (axis.yscale === 'log' && [ys, other].some(col => col.some(v => isFiniteNumber(v) && v <= 0)))) return reject('chart_data_invalid')
      }
      const categories = axis.categories
      const validX = axis.kind === 'categorical'
        ? axis.category_column !== undefined || (categories && xs.length === categories.length && xs.every((v, i) => v === categories[i]))
        : xs.every(observation)
      if (!validX || !ys.every(observation) || !other.every(observation)) return reject('chart_data_invalid')
    } else if ('y2' in sr) return invalid()
    if (sr.style !== undefined) {
      // 与 chartmodel.validate_model 同一取值判据：数值键必须有限，
      // alpha ∈ [0,1]，vmin/vmax 同时在场时 vmin < vmax。
      const style = sr.style as Record<string, unknown>
      if ('hatch' in style && (sr.kind !== 'bar' || typeof style.hatch !== 'string' || !/^[/\\|+xXoO.*-]{0,32}$/.test(style.hatch))) return invalid()
      if ('hatchcolor' in style && (sr.kind !== 'bar' || (style.hatchcolor !== 'edge' && !isRgb(style.hatchcolor)))) return invalid()
      if ('hatch_spacing_pt' in style) {
        const pitches = style.hatch_spacing_pt
        if (sr.kind !== 'bar') return invalid()
        if (pitches && typeof pitches === 'object' && !Array.isArray(pitches)) {
          const entries = Object.entries(pitches)
          if (!entries.length || entries.some(([pattern, pitch]) =>
            !/^([/\\x+|-])\1{0,2}$/.test(pattern) || !isFiniteNumber(pitch) || pitch <= 0)) return invalid()
        } else if (!isFiniteNumber(pitches) || pitches <= 0) return invalid()
      }
      if ('hatch_linewidth' in style && (sr.kind !== 'bar' || !isFiniteNumber(style.hatch_linewidth) || style.hatch_linewidth < 0)) return invalid()
      if ('visible' in style && (!['bar', 'line', 'scatter', 'band', 'errorbar'].includes(sr.kind as string) || typeof style.visible !== 'boolean')) return invalid()
      if ('cap_thickness' in style && (sr.kind !== 'errorbar' || style.cap_thickness !== 'linewidth' || !('linewidth' in style))) return invalid()
      for (const key of ['face_tint', 'fill_opacity'] as const) {
        if (!(key in style)) continue
        const value = style[key]
        if ((sr.kind !== 'bar' && sr.kind !== 'region') || 'fill_scale' in sr || !isFiniteNumber(value) ||
          value < 0 || value > (key === 'face_tint' ? 100 : 1)) return invalid()
        if (key === 'face_tint' && (!Number.isInteger(value) || 'facecolor' in style ||
          !isRgb(style.edgecolor))) return invalid()
      }
      if ('bar_width_fraction' in style) {
        if (sr.kind !== 'bar' || 'indexed_stack' in sr || 'bar_width' in style ||
          (axis.kind ?? 'numeric') !== 'numeric' || axis.xscale !== 'linear' ||
          !isFiniteNumber(style.bar_width_fraction) || style.bar_width_fraction < 0) return invalid()
        const xs = columns[sr.x as string], ys = columns[sr.y as string]
        if (!xs.length || xs.length !== ys.length || !xs.every(isFiniteNumber) || !ys.every(isFiniteNumber)) return reject('chart_data_invalid')
      }
      if ('marker_shading' in style && ((sr.kind !== 'line' && sr.kind !== 'scatter') || style.marker_shading !== 'sphere')) return invalid()
      if ('marker_stride' in style && ((sr.kind !== 'line' && sr.kind !== 'scatter') ||
        !isFiniteNumber(style.marker_stride) || !Number.isInteger(style.marker_stride) ||
        style.marker_stride < 1 || style.marker_stride > 65535)) return invalid()
      for (const key of ['markerfacecolor', 'markeredgecolor']) {
        const ink = style[key]
        if (key in style && ((sr.kind !== 'line' && sr.kind !== 'scatter') ||
          !(key === 'markerfacecolor' && ink === 'none') && !isRgb(ink))) return invalid()
      }
      if ('alpha_steps' in style && ((sr.kind !== 'line' && sr.kind !== 'scatter' && sr.kind !== 'errorbar' && sr.kind !== 'band' && sr.kind !== 'bar' && sr.kind !== 'region') || !isFiniteNumber(style.alpha_steps) ||
        !Number.isInteger(style.alpha_steps) || style.alpha_steps < 1 || style.alpha_steps > 65535)) return invalid()
      for (const key of ['linewidth', 'markersize', 'markeredgewidth', 'alpha', 'capsize'] as const) {
        if (key in style && !isFiniteNumber(style[key])) return invalid()
      }
      if ('markeredgewidth' in style && ((style.markeredgewidth as number) < 0 || (sr.kind !== 'line' && sr.kind !== 'scatter'))) return invalid()
      if ('capsize' in style && ((style.capsize as number) < 0 || (sr.kind !== 'bar' && sr.kind !== 'errorbar'))) return invalid()
      if ('error_direction' in style && (
        (sr.kind !== 'bar' && sr.kind !== 'errorbar') || !sr.yerr ||
        !oneOf(contract.ERROR_DIRECTION_VALUES, style.error_direction as string)
      )) return invalid()
      if ('alpha' in style && ((style.alpha as number) < 0 || (style.alpha as number) > 1)) return invalid()
      for (const key of ['vmin', 'vmax'] as const) {
        if (key in style && !isFiniteNumber(style[key])) return invalid()
      }
      if ('vmin' in style && 'vmax' in style && (style.vmin as number) >= (style.vmax as number)) return invalid()
    }
    if ('segment_heads' in sr) {
      const head = sr.segment_heads as Record<string, unknown>
      if (!keysAllowed(head, contract.SEGMENT_HEAD_KEYS) || sr.kind !== 'line' ||
        (axis.kind ?? 'numeric') !== 'numeric' || 'y_stack' in axis ||
        !keysAllowed(sr, contract.SEGMENT_SERIES_KEYS) || !keysAllowed(sr.style ?? {}, contract.INTERVAL_STYLE_KEYS) ||
        !oneOf(contract.SEGMENT_END_VALUES, head.ends) || !oneOf(contract.SEGMENT_HEAD_VALUES, head.type) ||
        !Array.isArray(head.head_pt) || head.head_pt.length !== 2 || !head.head_pt.every(v => isFiniteNumber(v) && v > 0) ||
        ('fill' in head && (head.type !== 'closed' || typeof head.fill !== 'string' || !/^(none|#[0-9a-fA-F]{6})$/.test(head.fill)))) return invalid()
      for (const dim of ['x', 'y'] as const) {
        const data = columns[sr[dim] as string]
        if (data.length !== 2 || data.some(v => !isFiniteNumber(v) || (axis[dim === 'x' ? 'xscale' : 'yscale'] === 'log' && v <= 0))) return reject('chart_data_invalid')
      }
    }
    if ('reference_line' in sr) {
      const rule = sr.reference_line as Record<string, unknown>
      if (!keysAllowed(rule, contract.REFERENCE_LINE_KEYS) || sr.kind !== 'line' ||
        (axis.kind ?? 'numeric') !== 'numeric' || 'y_stack' in axis ||
        !keysAllowed(sr, contract.REFERENCE_LINE_SERIES_KEYS) || !keysAllowed(sr.style ?? {}, contract.INTERVAL_STYLE_KEYS)) return invalid()
      const count = Object.keys(rule).length
      let first: number, second: number
      if (count === 1 && ('x' in rule || 'y' in rule)) {
        const dim = 'x' in rule ? 'x' : 'y'
        const value = rule[dim]
        if (!isFiniteNumber(value) || sr.x !== sr.y || (axis[dim === 'x' ? 'xscale' : 'yscale'] === 'log' && value <= 0)) return invalid()
        first = second = value
      } else if (count === 2 && isFiniteNumber(rule.slope) && isFiniteNumber(rule.intercept) &&
        axis.xscale === 'linear' && axis.yscale === 'linear') {
        first = rule.slope
        second = rule.intercept
      } else return invalid()
      const x = columns[sr.x as string], y = columns[sr.y as string]
      if (x.length !== 1 || x[0] !== first || y.length !== 1 || y[0] !== second) return reject('chart_data_invalid')
    }
  }
  if (!validRowOrder(series, columns, axesById)) return invalid()
  if (clearances.some(([symbol, parent]) => anchoredMarkers.get(symbol) !== parent)) return invalid()

  for (const ax of axes as ChartAxes[]) {
    if ('curve_inks' in ax) {
      const inks = ax.curve_inks
      if (!keysAllowed(inks, contract.CURVE_INK_KEYS) || !Object.keys(inks).length ||
        'right_y_of' in ax || 'depth_projection' in ax || 'spine_fill_links' in ax) return invalid()
      for (const id of Object.values(inks)) {
        const source = seriesById.get(id)
        if (source?.kind !== 'line' || 'row_groups' in source || source.axes !== ax.id ||
          !isRgb(source.style?.color)) return invalid()
      }
    }
    if ('spine_fill_links' in ax) {
      const links = ax.spine_fill_links
      if (!links || typeof links !== 'object' || Array.isArray(links) || !Object.keys(links).length ||
        !keysAllowed(links, contract.SIDES_KEYS) || 'right_y_of' in ax || 'depth_projection' in ax) return invalid()
      for (const link of Object.values(links)) {
        if (!keysAllowed(link, contract.SPINE_FILL_LINK_KEYS) ||
          !Number.isInteger(link.shade) || link.shade < 0 || link.shade > 100) return invalid()
        const source = seriesById.get(link.series)
        if (source?.kind !== 'bar' || !source.indexed_stack ||
          (axesById.get(source.axes)?.right_y_of ?? source.axes) !== ax.id ||
          !isRgb(source.style?.facecolor)) return invalid()
      }
    }
    if (ax.kind === 'ternary' && ax.linear_ticks) {
      const vertices = new Set(membersByAxis.get(ax.id)!.map(sr => sr.ternary?.x_vertex))
      if (vertices.size !== 1) return invalid()
    }
    if ('y_stack' in ax) {
      const spec = ax.y_stack
      const members = membersByAxis.get(ax.id)!
      const traces = members.filter(sr => sr.kind !== 'band')
      for (const band of members.filter(sr => sr.kind === 'band')) {
        const edges = band.boundary_series
        if (!Array.isArray(edges) || edges.length !== 2 || edges[0] === edges[1] ||
          edges.some((id, i) => {
            const trace = seriesById.get(id)
            return trace?.kind !== 'line' || trace.axes !== ax.id || trace.x !== band.x || trace.y !== (i === 0 ? band.y : band.y2)
          })) return invalid()
      }
      if (!keysAllowed(spec, contract.Y_STACK_KEYS)
        || (ax.kind ?? 'numeric') !== 'numeric' || ax.yscale !== 'linear'
        || !isFiniteNumber(spec.gap_fraction) || spec.gap_fraction < 0
        || !Array.isArray(spec.group_starts) || spec.group_starts[0] !== 0
        || spec.group_starts.some((v, i, starts) => !Number.isInteger(v) || v >= traces.length || (i > 0 && v <= starts[i - 1]))
        || traces.some(sr => sr.kind !== 'line' || (sr.event_span && !('baseline' in sr.event_span)) || ['y_offset', 'connection', 'bar_anchor', 'ternary', 'row_groups'].some(k => k in sr))) return invalid()
      if (traces.some(sr => !columns[sr.y].length)) return reject('chart_data_invalid')
    }
  }
  const differences = m.column_differences ?? {}
  if ([...summaryInputs, ...Object.keys(differences), ...Object.values(differences).flat(), ...Object.values(m.column_views ?? {}).map(v => v.column)].some(k => summaryTargets.has(k))) return reject('chart_data_invalid')
  for (const sr of series as ChartSeries[]) {
    if (!sr.region || !('center_series' in sr.region)) continue
    if (typeof sr.region.center_series !== 'string') return invalid()
    const center = seriesById.get(sr.region.center_series)
    if (center?.kind !== 'scatter' || 'ternary' in center || 'bar_anchor' in center || 'y_offset' in center
      || center.axes !== sr.axes || center.x !== sr.x || center.y !== sr.y) return invalid()
  }
  if ((axes as ChartAxes[]).some(ax => ax.spatial_titles?.some(t =>
    (t.column !== undefined && !hasColumn(t.column)) ||
    (t.worksheet_label && !hasColumn(t.worksheet_label.column))))) return reject('chart_data_invalid')
  for (const ax of axes as ChartAxes[]) {
    if (!('band_end_labels' in ax)) continue
    const group = ax.band_end_labels
    if (!group || !ax.depth_projection?.camera || !keysAllowed(group, contract.BAND_END_LABELS_KEYS)
        || !isFiniteNumber(group.fontsize) || group.fontsize <= 0 || group.fontsize > 512
        || !Array.isArray(group.offset_em) || group.offset_em.length !== 2 || group.offset_em.some(v => !isFiniteNumber(v) || Math.abs(v) > 328)
        || !(group.color === 'auto' || isRgb(group.color))
        || typeof group.bold !== 'boolean' || typeof group.white_out !== 'boolean'
        || !Array.isArray(group.items) || !group.items.length || group.items.length > seriesById.size
        || group.items.some(t => {
          if (!keysAllowed(t, contract.BAND_END_LABEL_KEYS) || typeof t.text !== 'string' || typeof t.visible !== 'boolean') return true
          const source = seriesById.get(t.series_end)
          if ((group.color === 'auto') !== (t.ink_series !== undefined)) return true
          if (t.ink_series !== undefined && seriesById.get(t.ink_series)?.kind !== 'line') return true
          return !source?.to_axis_floor || source.axes !== ax.id
        })
        || new Set(group.items.map(t => t.series_end)).size !== group.items.length) return invalid()
  }
  if ((axes as ChartAxes[]).some(ax => Object.values(ax.axis_label_links ?? {})
    .some(part => !hasColumn(part.column)))) return reject('chart_data_invalid')
  for (const ax of axes as ChartAxes[]) {
    if ('series_order' in ax) {
      const order = ax.series_order
      const members = membersByAxis.get(ax.id)!
      if (!Array.isArray(order) || order.length < 2 || order.length > members.length
        || order.some(group => !Array.isArray(group) || !group.length || group.some(id => typeof id !== 'string'))
        || members.some(s => !['line', 'scatter', 'band'].includes(s.kind) || 'row_groups' in s)) return invalid()
      const ids = order.flat()
      const names = new Set(ids)
      if (ids.length !== members.length || names.size !== ids.length || members.some(s => !names.has(s.id))) return invalid()
      const layers = new Map<string, number>()
      order.forEach((group, i) => group.forEach(id => layers.set(id, i)))
      if (members.some(s => s.row_order && layers.get(s.id) !== layers.get(s.row_order.group))) return invalid()
    }
    if (!('axis_label_sources' in ax)) continue
    const choices = ax.axis_label_sources
    if (!choices || typeof choices !== 'object' || Array.isArray(choices) || !Object.keys(choices).length ||
      !keysAllowed(choices, contract.XY_KEYS)) return invalid()
    for (const dim of ['x', 'y'] as const) {
      if (!(dim in choices)) continue
      const rows = choices[dim]
      const link = ax.axis_label_links?.[dim]
      if (!link || !Array.isArray(rows) || !rows.length) return invalid()
      const seen = new Set<string>()
      for (const row of rows) {
        if (!keysAllowed(row, contract.AXIS_TITLE_SOURCE_KEYS) ||
          typeof row.fallback !== 'string' || !row.fallback || typeof row.series !== 'string') return invalid()
        const sr = seriesById.get(row.series)
        if (!sr || sr.axes !== ax.id || !['line', 'scatter', 'bar'].includes(sr.kind) || seen.has(row.series) ||
          (!seen.size && sr[dim] !== link.column)) return invalid()
        seen.add(row.series)
      }
    }
  }
  for (const item of (m.texts ?? []) as NonNullable<ChartModel['texts']>) {
    if (item.caption_parts?.some(p => typeof p !== 'string' && !hasColumn(p.column))) return reject('chart_data_invalid')
    if (item.cell_value && !isFiniteNumber(columns[item.cell_value.column]?.[item.cell_value.row])) return reject('chart_data_invalid')
    if (item.bar_value) {
      const value = item.bar_value
      const bar = seriesById.get(value.series)
      if (value.end_label_column && typeof columns[value.end_label_column]?.[value.row] !== 'string') return reject('chart_data_invalid')
      if ('x_max_factor' in value && !bar?.grouped_intervals?.row_label_colors) return invalid()
      if (!bar || (bar.orientation !== 'horizontal' && !bar.radial_bars) || value.row >= columns[bar.x].length) return reject('chart_data_invalid')
    }
    const a = item.data_anchor
    if (a && 'sample' in a) {
      const cells = columns[a.sample]
      if (!Array.isArray(cells) || !cells.length || !cells.every(isFiniteNumber)) return reject('chart_data_invalid')
    }
    if (!a || !('row' in a)) continue
    if (![a.x_column, a.y_column].every(key => Array.isArray(columns[key]) && isFiniteNumber(columns[key][a.row])) ||
      !Array.isArray(columns[a.text_column]) || typeof columns[a.text_column][a.row] !== 'string') return reject('chart_data_invalid')
  }
  for (const id of lineAnchors) {
    const line = seriesById.get(id)
    if (line?.kind !== 'line' || !columns[line.x].length) return invalid()
  }

  if (typeof m.scene_digest !== 'string' || !m.scene_digest) return invalid()
  if (typeof m.data_digest !== 'string' || !m.data_digest) return invalid()
  // 摘要口径与引擎侧一致：有 grids 时一并进入（否则只按 columns）
  const digestPayload
    = ds.grids !== undefined && Object.keys(ds.grids as object).length > 0
      ? { columns, grids: ds.grids }
      : { columns }
  if (m.data_digest !== digestOf(digestPayload)) return reject('chart_data_changed')
  const engine = m.engine
  const en = engine as Record<string, unknown>
  if (!keysAllowed(en, contract.ENGINE_KEYS)) return invalid()
  for (const key of contract.ENGINE_KEYS) {
    if (typeof en[key] !== 'string' || !(en[key] as string)) return invalid()
  }
  return { ok: true }
}

/** 与引擎侧 validate_binding 同一判据（代际一致 + 场景一致 + 对象/节点唯一）。 */
export function validateChartBinding(binding: unknown, model: ChartModel): ChartVerdict {
  const b = binding as Record<string, unknown>
  if (!keysAllowed(b, contract.BINDING_KEYS)) return invalid()
  if (typeof b.model_rev !== 'number' || !Number.isInteger(b.model_rev) || b.model_rev < 1) return invalid()
  if (b.model_rev !== model.rev) return reject('chart_binding_stale')
  if (b.scene_digest !== model.scene_digest) return reject('chart_source_mismatch')
  const entries = b.entries
  if (!Array.isArray(entries) || entries.length === 0) return invalid()
  const pageNodes = new Map<string, string>()
  for (const t of model.texts ?? []) pageNodes.set(`text:${t.id}`, t.node)
  for (const t of model.tables ?? []) pageNodes.set(`table:${t.id}`, t.node)
  const boundPageObjects = new Set<string>()
  const known = new Set([
    ...pageNodes.keys(),
    ...model.axes.map(ax => `axes:${ax.id}`),
    ...model.series.map(sr => `series:${sr.id}`),
  ])
  const seriesObjects = new Set<string>()
  const nodes = new Set<string>()
  for (const raw of entries) {
    const e = raw as Record<string, unknown>
    if (!keysAllowed(e, contract.ENTRY_KEYS)) return invalid()
    if (typeof e.object !== 'string' || !OBJECT_RE.test(e.object) || !known.has(e.object)) return invalid()
    // 系列与数据节点一一对应；轴区域可指定多个节点（普通 SVG 的轴是散件）
    if (e.object.startsWith('series:')) {
      if (seriesObjects.has(e.object)) return reject('chart_duplicate_id')
      seriesObjects.add(e.object)
    }
    if (typeof e.node !== 'string' || !e.node) return invalid()
    if (pageNodes.has(e.object)) {
      if (e.node !== pageNodes.get(e.object)) return invalid()
      boundPageObjects.add(e.object)
    }
    if (nodes.has(e.node)) return reject('chart_duplicate_id')
    nodes.add(e.node)
  }
  if (boundPageObjects.size !== pageNodes.size) return invalid()
  // 可选 legend 合同（N4）：与 engine/chartmodel.py validate_legend_spec 同一判据。
  if (b.legend !== undefined) {
    const legend = b.legend
    if (!Array.isArray(legend) || legend.length === 0) return invalid()
    const seriesById = new Map(model.series.map(sr => [sr.id, sr]))
    const seriesOrder = new Map(model.series.map((sr, i) => [sr.id, i]))
    const legendIds = new Set<string>()
    const legendNodes = new Set<string>()
    for (const rawItem of legend) {
      const item = rawItem as Record<string, unknown>
      if (!keysAllowed(item, contract.LEGEND_KEYS)) return invalid()
      if ('sample_ink' in item && (!isFiniteNumber(item.sample_ink) || item.sample_ink <= 0 || item.sample_ink > 1)) return invalid()
      if ('row_offset' in item) {
        const offset = item.row_offset
        if (!Array.isArray(offset) || offset.length !== 2 || !offset.every(v => isFiniteNumber(v) && v >= 0 && v <= 1)) return invalid()
      }
      if ('sample_box' in item) {
        const box = item.sample_box
        if (!Array.isArray(box) || box.length !== 3 || !isFiniteNumber(box[0]) || Math.abs(box[0]) > 1
          || !box.slice(1).every(v => isFiniteNumber(v) && v > 0 && v <= 3)) return invalid()
      }
      if ('frame_outset' in item && (!isFiniteNumber(item.frame_outset) || item.frame_outset < 0 || item.frame_outset > 10)) return invalid()
      if ('column_layout' in item && !oneOf(contract.LEGEND_COLUMN_LAYOUT_VALUES, item.column_layout)) return invalid()
      if ('label_metrics' in item && !oneOf(contract.LEGEND_LABEL_METRICS_VALUES, item.label_metrics)) return invalid()
      if ('follow_visibility' in item && typeof item.follow_visibility !== 'boolean') return invalid()
      if ('frame_over_keys' in item && typeof item.frame_over_keys !== 'boolean') return invalid()
      if ('title_align' in item && !oneOf(contract.LEGEND_TITLE_ALIGN_VALUES, item.title_align)) return invalid()
      if ('plot_align' in item && !(isFiniteNumber(item.plot_align) && item.plot_align >= 0 && item.plot_align <= 1)) return invalid()
      if ('title_gap' in item && (!isFiniteNumber(item.title_gap) || item.title_gap < -1 || item.title_gap > 10)) return invalid()
      if ('key_background' in item) {
        const backing = item.key_background as Record<string, unknown>
        if (!keysAllowed(backing, contract.LEGEND_KEY_BACKGROUND_KEYS)) return invalid()
        if (typeof backing.color !== 'string' || !(backing.color === 'none' || /^#[0-9A-Fa-f]{6}$/.test(backing.color))) return invalid()
        if (!isFiniteNumber(backing.inset) || backing.inset < 0 || backing.inset > 1) return invalid()
        if ('rise' in backing && (!isFiniteNumber(backing.rise) || backing.rise < -2 || backing.rise > 2)) return invalid()
        if ('edge' in backing) {
          const edge = backing.edge as Record<string, unknown>
          if (!keysAllowed(edge, contract.LEGEND_KEY_EDGE_KEYS) || !isRgb(edge.color)
            || !isFiniteNumber(edge.width) || edge.width <= 0) return invalid()
        }
      }
      if ('row_padding' in item) {
        const padding = item.row_padding
        if (!keysAllowed(padding, contract.LEGEND_ROW_PADDING_KEYS)) return invalid()
        for (const mode of contract.LEGEND_ROW_PADDING_KEYS) {
          const edges = (padding as Record<string, unknown>)[mode]
          if (!Array.isArray(edges) || edges.length !== 4 || !edges.every(v => isFiniteNumber(v) && v >= 0 && v <= 10)) return invalid()
        }
      }
      if ('handle_height' in item && (!isFiniteNumber(item.handle_height) || item.handle_height <= 0 || item.handle_height > 10)) return invalid()
      if (item.anchor !== undefined && !oneOf(contract.LEGEND_ANCHOR_VALUES, item.anchor)) return invalid()
      if (typeof item.id !== 'string' || !ID_RE.test(item.id)) return invalid()
      if (legendIds.has(item.id)) return reject('chart_duplicate_id')
      legendIds.add(item.id)
      if (typeof item.node !== 'string' || !item.node) return invalid()
      if (legendNodes.has(item.node)) return reject('chart_duplicate_id')
      legendNodes.add(item.node)
      const rect = item.rect
      if (!Array.isArray(rect) || rect.length !== 4 || !rect.every(isFiniteNumber)) return invalid()
      if ((rect[2] as number) <= 0 || (rect[3] as number) <= 0) return invalid()
      if ('axes' in item && (typeof item.axes !== 'string' || !known.has('axes:' + item.axes))) return invalid()
      const items = item.entries
      if (!Array.isArray(items) || items.length === 0) return invalid()
      if ('grid_layout' in item && ('column_layout' in item || !validLegendGrid(item.grid_layout, items.length))) return invalid()
      const indexes = new Set<number>()
      for (const rawEntry of items) {
        const le = rawEntry as Record<string, unknown>
        if (!keysAllowed(le, contract.LEGEND_ITEM_KEYS)) return invalid()
        if (typeof le.index !== 'number' || !Number.isInteger(le.index) || le.index < 0) return invalid()
        // 图像系列没有线段或记号可画，图例里只能是它的色标条（`colormap`）。
        const ramp = le.sample === 'colormap'
        if (('sample' in le && !ramp && (!oneOf(contract.LEGEND_SAMPLE_VALUES, le.sample) || (le.sample === 'none' && 'series' in le))) || ((ramp || le.sample === 'series_style') && !('series' in le))) return invalid()
        if (indexes.has(le.index)) return reject('chart_duplicate_id')
        indexes.add(le.index)
        if (typeof le.label !== 'string' || (!le.label && le.series === undefined && le.sample === undefined)) return invalid()
        const sourceSeries = typeof le.series === 'string' ? seriesById.get(le.series) : undefined
        if ('series' in le && (!sourceSeries || (sourceSeries.kind === 'image') !== ramp)) return invalid()
        if ('members' in le) {
          if (!('grid_layout' in item) || !validRegionSample(le, sourceSeries, seriesById, seriesOrder)) return invalid()
        } else if ('box_orientation' in le) return invalid()
        let keyFill = false
        const grouped = sourceSeries?.row_groups || sourceSeries?.radial_bars || sourceSeries?.point_scale?.category_color
        if ('overlay' in le) {
          const others = le.overlay
          const swatch = le.sample === 'series_style'
          if (!sourceSeries || ('sample' in le && !swatch) || 'when_hidden' in le
            || !Array.isArray(others) || !others.length || others.length > 255 || !others.every(id => typeof id === 'string')
            || new Set([le.series, ...others]).size !== others.length + 1
            || items.filter(entry => entry?.series === le.series).length !== 1) return invalid()
          let composite = 'grid_layout' in item && bandOverlay(sourceSeries, others.map(id => seriesById.get(id)), swatch)
          if ('members' in le) {
            const point = seriesById.get(others[0])
            if (others.length !== 1 || point?.kind !== 'scatter' || point.axes !== sourceSeries.axes || 'point_scale' in point || 'row_groups' in point) return invalid()
            composite = true
          }
          if (composite && sourceSeries.kind === 'bar') {
            const band = seriesById.get(others[0])
            keyFill = band?.kind === 'band' && band.style?.facecolor === 'none'
          }
          if (swatch && !composite && (sourceSeries.kind !== 'bar' || !keysAllowed(sourceSeries, contract.PLAIN_BAR_SERIES_KEYS))) return invalid()
          const ribbon = 'grid_layout' in item && sourceSeries.kind === 'band'
          const names = swatch || ribbon ? others : [sourceSeries.id, ...others]
          for (const id of composite ? [] : names) {
            const member = seriesById.get(id)
            if (!member || member.axes !== sourceSeries.axes || !['line', 'scatter'].includes(member.kind)
              || 'row_groups' in member || 'point_scale' in member || 'stroke_scale' in member) return invalid()
            if (ribbon && member.kind !== 'line') return invalid()
            if (swatch && (member.kind === 'scatter' ? !keysAllowed(member, contract.BAR_OVERLAY_POINT_KEYS)
              : !('grid_layout' in item && 'interval' in member))) return invalid()
          }
        }
        if ('sample_style' in le && !('members' in le)) {
          if (keyFill) {
            const style = le.sample_style as Record<string, unknown>
            if (!validLegendFill(style)) return invalid()
          } else if ('sample' in le || !sourceSeries || !['line', 'scatter'].includes(sourceSeries.kind) || !validLegendSample(le.sample_style)) return invalid()
        }
        if ('worksheet_label' in le) {
          const link = le.worksheet_label as Partial<NonNullable<ChartLegendEntry['worksheet_label']>>
          if (!keysAllowed(link, contract.WORKSHEET_LEGEND_CAPTION_KEYS) || typeof link.column !== 'string'
            || !Object.hasOwn(model.dataset.columns ?? {}, link.column) || typeof link.include_unit !== 'boolean'
            || typeof link.prefer_comment !== 'boolean' || ('comment_separator' in link && (typeof link.comment_separator !== 'string'
              || [...link.comment_separator].length > 32 || link.include_unit || link.prefer_comment)) || 'member' in le) return invalid()
        }
        if ('when_hidden' in le) {
          const fallback = typeof le.when_hidden === 'string' ? seriesById.get(le.when_hidden) : undefined
          if (!sourceSeries || fallback?.kind !== 'line' || fallback.bar_anchor?.series !== sourceSeries.id) return invalid()
        }
        if (grouped || 'member' in le || 'group_label' in le) {
          if ((!grouped && sourceSeries?.kind !== 'pie') || typeof le.member !== 'number' || !Number.isInteger(le.member) || le.member < 0 || le.member >= 1024
            || ('group_label' in le && le.group_label !== true)) return invalid()
        }
      }
    }
    // 图例区域节点与绑定条目节点互斥（engine 侧同一判据）
    for (const node of legendNodes) {
      if (nodes.has(node)) return reject('chart_duplicate_id')
    }
  }
  return { ok: true }
}

type LegendPair = [number, number]
type LegendPadding = [number, number, number, number]

interface LegendGridText {
  side: (typeof contract.SIDES_KEYS)[number]
  align: LegendPair
  padding: LegendPadding
  /** Cap height and descent, in em. */
  metrics: LegendPair
}

interface LegendGridLayout {
  /** Minimum key dimensions in points, one per column and row. */
  widths: number[]
  heights: number[]
  by_row: boolean
  gap: LegendPair
  padding: LegendPadding
  label?: LegendGridText
  title?: LegendGridText
  /** Guides sharing a frame stack in binding order. */
  direction: (typeof contract.LEGEND_GRID_DIRECTION_VALUES)[number]
  spacing: number
  align: LegendPair
  box_padding: LegendPadding
  position: LegendPair
  justify: LegendPair
  /** Fraction of key width or height used by a line sample. Defaults to 0.8. */
  sample_fraction?: number
}

interface LegendSampleStyle {
  edgecolor?: string
  fill_opacity?: number
  color?: string
  markerfacecolor?: string
  marker?: (typeof contract.LEGEND_SAMPLE_MARKER_VALUES)[number]
  markersize?: number
  linestyle?: (typeof contract.LEGEND_SAMPLE_LINE_VALUES)[number]
  linewidth?: number
  alpha?: number
  /** 图例样本自己的填色，面板里对应图形没有填色时使用。 */
  facecolor?: string
}

function validLegendGrid(raw: unknown, count: number): boolean {
  const grid = raw as Record<string, unknown>
  if (!keysAllowed(grid, contract.LEGEND_GRID_KEYS)) return false
  const numbers = (v: unknown, length: number, min: number, max = Infinity): v is number[] =>
    Array.isArray(v) && v.length === length && v.every(x => isFiniteNumber(x) && x >= min && x <= max)
  const track = (v: unknown): v is number[] => Array.isArray(v) && v.length > 0 && v.every(x => isFiniteNumber(x) && x > 0)
  const caption = (key: string) => {
    if (!(key in grid)) return true
    const text = grid[key] as Record<string, unknown>
    return keysAllowed(text, contract.LEGEND_GRID_TEXT_KEYS) && oneOf(contract.SIDES_KEYS, text.side)
      && numbers(text.align, 2, 0, 1) && numbers(text.padding, 4, -Infinity)
      && numbers(text.metrics, 2, 0) && text.metrics[0]! > 0
  }
  return track(grid.widths) && track(grid.heights) && grid.widths.length * grid.heights.length >= count
    && typeof grid.by_row === 'boolean' && numbers(grid.gap, 2, 0) && numbers(grid.padding, 4, -Infinity)
    && caption('label') && caption('title') && oneOf(contract.LEGEND_GRID_DIRECTION_VALUES, grid.direction)
    && isFiniteNumber(grid.spacing) && grid.spacing >= 0 && numbers(grid.align, 2, 0, 1)
    && numbers(grid.box_padding, 4, -Infinity) && numbers(grid.position, 2, 0, 1)
    && numbers(grid.justify, 2, 0, 1)
    && (!('sample_fraction' in grid) || (isFiniteNumber(grid.sample_fraction) && grid.sample_fraction >= 0 && grid.sample_fraction <= 1))
}

function validLegendFill(style: Record<string, unknown>, members = false): boolean {
  const keys = members ? contract.LEGEND_REGION_STYLE_KEYS : contract.LEGEND_SAMPLE_FILL_KEYS
  return keysAllowed(style, keys) && (isRgb(style.facecolor) || (members && style.facecolor === 'none'))
}

function validRegionSample(entry: Record<string, unknown>, source: ChartSeries | undefined,
  byId: Map<string, ChartSeries>, order: Map<string, number>): boolean {
  const kind = (series?: ChartSeries) => {
    if (series?.kind !== 'region') return undefined
    if (series.quartile_box?.part === 'summary') return 'box'
    return series.region?.shape === 'polygon' ? 'polygon' : undefined
  }
  const ids = entry.members
  const style = entry.sample_style as Record<string, unknown>
  const shape = kind(source)
  return !!shape && !!source && !('sample' in entry) && Array.isArray(ids) && ids.length > 0 && ids[0] === source.id
    && ids.every((id, i) => typeof id === 'string' && kind(byId.get(id)) === shape && byId.get(id)?.axes === source.axes
      && (!i || (order.get(ids[i - 1]) ?? Infinity) < (order.get(id) ?? -1)))
    && (!('box_orientation' in entry) || (shape === 'box' && oneOf(contract.LEGEND_BOX_ORIENTATION_VALUES, entry.box_orientation)))
    && validLegendFill(style, true)
    && (style.edgecolor === 'none' || isRgb(style.edgecolor))
    && oneOf(contract.GRID_LINESTYLE_VALUES, style.linestyle)
    && isFiniteNumber(style.linewidth) && style.linewidth >= 0
    && isFiniteNumber(style.fill_opacity) && style.fill_opacity >= 0 && style.fill_opacity <= 1
}

function validLegendSample(raw: unknown): boolean {
  const style = raw as Record<string, unknown>
  return keysAllowed(style, contract.LEGEND_SAMPLE_STYLE_KEYS) && Object.keys(style).length > 0
    && ['color', 'markerfacecolor'].every(k => !(k in style) || (typeof style[k] === 'string' && /^(none|#[0-9a-fA-F]{6})$/.test(style[k])))
    && (!('marker' in style) || oneOf(contract.LEGEND_SAMPLE_MARKER_VALUES, style.marker))
    && (!('linestyle' in style) || oneOf(contract.LEGEND_SAMPLE_LINE_VALUES, style.linestyle))
    && (!('markersize' in style) || (isFiniteNumber(style.markersize) && style.markersize >= 0))
    && (!('linewidth' in style) || (isFiniteNumber(style.linewidth) && style.linewidth >= 0))
    && (!('alpha' in style) || (isFiniteNumber(style.alpha) && style.alpha >= 0 && style.alpha <= 1))
}

function bandOverlay(source: ChartSeries, others: (ChartSeries | undefined)[], outline: boolean): boolean {
  if (others.length > 2) return false
  const parts: string[] = []
  for (const member of [source, ...others]) {
    if (!member || member.axes !== source.axes || 'row_groups' in member || 'point_scale' in member ||
      'stroke_scale' in member || 'interval' in member) return false
    if (member.kind === 'bar' && !keysAllowed(member, contract.PLAIN_BAR_SERIES_KEYS)) return false
    parts.push(member.kind === 'region' && member.region?.shape === 'polygon' ? 'band' : member.kind)
  }
  return (outline
    ? ['band line', 'band line line', 'bar band line']
    : ['band line', 'band line scatter', 'scatter band line']
  ).includes(parts.join(' '))
}

type InteriorLines = {
  paths: number[][]
  color?: string
  linewidth?: number
  alpha?: number
  dashes?: number[]
}

function validInteriorLines(value: unknown, vertices: number): boolean {
  const pen = value as InteriorLines
  if (!keysAllowed(pen, contract.INTERIOR_LINES_KEYS) || !Array.isArray(pen.paths) ||
    !pen.paths.length || pen.paths.length > contract.MAX_INTERIOR_PATHS) return false
  let used = 0
  for (const path of pen.paths) {
    if (!Array.isArray(path) || path.length < 2 || (used += path.length) > contract.MAX_INTERIOR_VERTICES ||
      !path.every(i => Number.isInteger(i) && i >= 0 && i < vertices)) return false
  }
  return (!('color' in pen) || isRgb(pen.color)) &&
    (!('linewidth' in pen) || (isFiniteNumber(pen.linewidth) && pen.linewidth > 0)) &&
    (!('alpha' in pen) || (isFiniteNumber(pen.alpha) && pen.alpha >= 0 && pen.alpha <= 1)) &&
    (!('dashes' in pen) || (Array.isArray(pen.dashes) && pen.dashes.length >= 2 && pen.dashes.length <= 32 &&
      !(pen.dashes.length % 2) && pen.dashes.every(v => isFiniteNumber(v) && v > 0)))
}
