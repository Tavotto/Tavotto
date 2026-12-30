import type { ChartPresentation } from '@/lib/chartPresentation'
// SVG 计算图表的服务调用（ADR-XXXX，SG10）。判据在后端（chartmodel/chartbind/
// svgcompose）；这里只做形状化的请求/响应与稳定错误码透传，不做第二份判定。
import { ApiError, type Manifest } from './api'
import { apiUrl, withProject } from '@/lib/session'
import type { ChartBandGradient, ChartSeries, ChartBinding, ChartImageSpec, ChartModel } from '../types/chartModel'
import type { ChartSourceRef, PanelChartState, PanelOverride } from '../types/document'

export interface ChartComputeOptions {
  render_profile: 'native-manifest/1' | 'native-manifest/2'
  overrides: PanelOverride[]
  /** 重新绑定时由后端核对编辑的科学所有权；前端不按 gid 猜迁移。 */
  previous_chart?: PanelChartState | null
  chart_source?: ChartSourceRef
}

export interface SceneInventory {
  scene_digest: string
  w_pt: number
  h_pt: number
  view_box: number[] | null
  nodes: { id: string, tag: string, text?: string, fill?: string, stroke?: string }[]
  truncated: boolean
  /** 后端已验证完整冷重放的自包含 SVG；只预填草稿，确认前不写排版。 */
  restored_chart?: PanelChartState
  /** 仅 v2 完整编辑包提供，模型仍与渲染编辑状态分开。 */
  restored_render?: Pick<ChartComputeOptions, 'render_profile' | 'overrides'>
  /** 图自带的样式（文件里记了才有）：确认绑定时记到面板上，不算用户改的 */
  restored_source_overrides?: ChartComputeOptions['overrides']
  /** v3 包（ADR 0240）：导出时画布上的呈现；确认绑定时还给面板。 */
  restored_presentation?: ChartPresentation
  /** 新图才有：后端从 matplotlib 结构里读出的绘图区（SVG 用户单位）与两轴刻度；读不出的轴缺席。 */
  axes_guess?: { rect: [number, number, number, number], x?: ChartAxisEvidence, y?: ChartAxisEvidence }
}

export interface ChartAxisEvidence {
  p1_user: number
  p1_value: number
  p2_user: number
  p2_value: number
  scale: string
}

export interface ChartBindLegendEntryRequest {
  index: number
  label: string
  /** 跟随系列的场景节点（后端翻译成 series id）；缺席 = custom。 */
  series_node?: string
}

export interface ChartBindLegendRequest {
  id: string
  node: string
  rect: [number, number, number, number]
  entries: ChartBindLegendEntryRequest[]
}

interface ChartBindBaseRequest {
  file: string
  /** 校准时 /api/svg/chart/inspect 返回的场景摘要；后端核对 SVG 字节没变（ADR 0182 §1）。 */
  scene_digest: string
  chart_source?: ChartSourceRef
  axes_id: string
  rect: [number, number, number, number]
  axes_nodes?: string[]
  y?: ChartAxisEvidence
  series: {
    node: string
    x_col?: string
    y_col?: string
    y2_col?: string
    y_offset?: number
    yerr_col?: string
    contour_scale?: ChartSeries['contour_scale']
    stroke_scale?: ChartSeries['stroke_scale']
    image_spec?: ChartImageSpec
    indexed_stack?: ChartSeries['indexed_stack']
    band_gradient?: ChartBandGradient
    cbar_node?: string
    kind?: string
    style?: ChartSeries['style']
  }[]
  dataset_text?: string
  grid_text?: string
  grid?: import('@/types/chartModel').ChartGrid
  grid_labels?: string
  completeness?: string
  /** N4 图例合同：有才发（缺省请求身份逐字节不变）。 */
  legend?: ChartBindLegendRequest[]
}

export type ChartBindRequest = ChartBindBaseRequest & (
  | { x: ChartAxisEvidence, x_kind?: never, categories_col?: never }
  | { x?: never, x_kind: 'categorical', categories_col: string }
)

export interface ChartComputeResult {
  svg: string
  facts: {
    series_points?: Record<string, { x: number, y: number }[]>
    ticks?: unknown
  }
  scene_digest: string
  /** 完整渲染身份（来源+模型；后端 panel_identity） */
  render_revision: string
  model_digest: string
  binding_digest: string
  engine: { matplotlib: string, numpy: string, tavotto: string }
  /** 引擎算出 manifest 时就有（native-manifest/1、/2 都发）；老引擎不发。
   * `/2` 的外框声明只在这里的 `manifest.render_frame`（ADR 0182 §2 第 3 点：产物顶层不另发一份）。 */
  manifest?: Manifest
}

/** 稳定错误码从响应体透传（后端 ERROR_CODES / BindError / SceneError 闭集）。 */
async function readError(res: Response): Promise<ApiError & { code?: string }> {
  let payload: Record<string, unknown> = {}
  try {
    payload = (await res.json()) as Record<string, unknown>
  } catch {
    /* 非 JSON 错误体，保留状态码 */
  }
  const message = typeof payload?.error === 'string' ? payload.error : `HTTP ${res.status}`
  // 必须是 ApiError：界面按 `body.code` 取当前语言的文案，普通 Error 会把后端的英文原文原样显示
  return Object.assign(new ApiError(message, res.status, payload ?? {}), {
    code: typeof payload?.code === 'string' ? payload.code : undefined,
  })
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(apiUrl(url), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
  if (!res.ok) throw await readError(res)
  return res.json() as Promise<T>
}

/** 只读场景盘点（同一份字节重新校验 + 稳定节点清单）。 */
export async function chartInspect(file: string, source?: ChartSourceRef): Promise<SceneInventory> {
  const ref = source === undefined ? '' : `&chart_source=${encodeURIComponent(JSON.stringify(source))}`
  const res = await fetch(
    apiUrl(`/api/svg/chart/inspect?id=${encodeURIComponent(file)}${ref}`),
    withProject(),
  )
  if (!res.ok) throw await readError(res)
  return res.json() as Promise<SceneInventory>
}

/** 旧 Origin 面板的来源样式（从它引用的冻结输入里读）；拿不到回 null */
export async function chartSourceStyles(
  id: string, chart: PanelChartState, source: ChartSourceRef,
): Promise<PanelOverride[] | null> {
  const res = await fetch(apiUrl('/api/svg/chart/source-styles'), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, chart, chart_source: source }),
  }))
  if (!res.ok) throw await readError(res)
  return ((await res.json()) as { overrides: PanelOverride[] | null }).overrides
}

export interface ChartTableSummary {
  columns: string[]
  rows: number
  /** 第一处阻断诊断：`code` 是 `data_*`，`row` / `col`（及列名）给界面定位；`detail` 是英文诊断原文，不显示 */
  issue: { code: string, detail: string, row?: number, col?: number, column?: string } | null
}

/** 列名沿用绑定端点的表格解析规则。 */
export async function chartTable(text: string, signal: AbortSignal, boundWidth?: number): Promise<ChartTableSummary> {
  const query = boundWidth ? `?bound_width=${boundWidth}` : ''
  const res = await fetch(apiUrl(`/api/svg/chart/table${query}`), withProject({
    method: 'POST',
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
    body: text,
    signal,
  }))
  if (!res.ok) throw await readError(res)
  return res.json() as Promise<ChartTableSummary>
}

/** 显式建模确认：校准证据 + 系列选择 → 模型 + 绑定（后端判据，未落盘）。 */
interface BoundTableRequest {
  file: string
  scene_digest: string
  chart_source?: ChartSourceRef
  existing_chart: PanelChartState
  depth_headers?: ChartModel['column_metadata']
  dataset_text?: string
  grid_edits?: [number, number, number | null][]
  grid_id?: string
  grid_text?: string
  grid_labels?: string
}

export function chartBind(request: ChartBindRequest | BoundTableRequest): Promise<PanelChartState> {
  return postJson('/api/svg/chart/bind', request)
}

/** 按模型重算绑定区域 → 组合后的场景 SVG + 事实。 */
export function chartCompute(
  file: string,
  chart: PanelChartState,
  opts?: ChartComputeOptions,
): Promise<ChartComputeResult> {
  return postJson('/api/svg/chart/compute', {
    file,
    model: chart.model as unknown as ChartModel,
    binding: chart.binding as unknown as ChartBinding,
    ...(opts ? { render_profile: opts.render_profile, overrides: opts.overrides,
      ...(opts.previous_chart !== undefined ? { previous_chart: opts.previous_chart } : {}),
      ...(opts.chart_source !== undefined ? { chart_source: structuredClone(opts.chart_source) } : {}),
    } : {}),
  })
}
