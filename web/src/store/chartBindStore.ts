// 绑定草稿与文档分离；只有当前请求的成功预览才允许一次文档事务确认。
import { create } from 'zustand'
import { worksheetCaptionParts } from '@/types/chartModel'
import type { ChartBandGradient, ChartLegendEntry, ChartModel, ChartSeries, ChartImageSpec, ChartSeriesKind } from '@/types/chartModel'
import { chartSourceFields } from '@/lib/chartSource'
import { chartErrorText, ReadableError } from '@/lib/chartErrorText'
import { t } from '@/i18n'
import { chartBind, chartCompute, chartInspect } from '@/lib/chartApi'
import type { ChartAxisEvidence, ChartComputeOptions, SceneInventory } from '@/lib/chartApi'
import { currentProjectId, onCurrentProjectChange } from '@/lib/session'
import type { ChartPresentation } from '@/lib/chartPresentation'
import type { ChartSourceRef, PanelChartState, PanelObject } from '@/types/document'
import { useDocumentStore } from '@/store/documentStore'
import { renderRequestIdentity } from '@/store/renderStore'
import { validComputedFrame, type PairedFrameAuthority } from '@/lib/chartFrame'
import { graphicRank } from '@/lib/chartSceneNodes'
import type { FigureOrigin } from '@/types/document'

export function editableMatrix(model?: ChartModel) {
  if (!model || model.series.some(sr => sr.kind === 'image')) return undefined
  const matrices = model.series.filter(sr => sr.bar_volume?.cell_grid)
  const matrix = matrices.length === 1 ? matrices[0] : undefined
  return matrix?.y && !Object.hasOwn(model.dataset.grids ?? {}, matrix.y) ? matrix : undefined
}

export function hasBoundLayout(model: ChartModel): boolean {
  return !!model.tables?.length || model.axes.length > 1 || model.axes.some(axis => axis.depth_projection || (axis.polar && !('angular_step_deg' in axis.polar))) ||
    model.series.some(series => series.kind === 'pie' || series.kind === 'chord' || series.raster_extent || series.square_cells || series.stroke_scale?.links || series.histogram_normal || series.region?.shape === 'prediction_ellipses')
}

const NO_GUESS = { x: false, y: false } as const
const axisFromGuess = (e: ChartAxisEvidence): ChartAxisForm => ({
  p1_user: e.p1_user, p1_value: e.p1_value, p2_user: e.p2_user, p2_value: e.p2_value,
  scale: e.scale === 'log' ? 'log' : 'linear',
})

export type ChartBindStep = 'scene' | 'data' | 'confirm' | 'error'
export interface ChartAxisForm {
  p1_user: number
  p1_value: number
  p2_user: number
  p2_value: number
  scale: 'linear' | 'log'
}
export interface ChartSeriesForm {
  node: string
  xCol: string
  yCol: string
  yerrCol?: string
  y2Col?: string
  yOffset?: number
  kind: ChartSeriesKind
  contourScale?: ChartSeries['contour_scale']
  strokeScale?: ChartSeries['stroke_scale']
  imageSpec?: ChartImageSpec
  indexedStack?: ChartSeries['indexed_stack']
  bandGradient?: ChartBandGradient
  cbarNode?: string
  style?: ChartSeries['style']
}
export interface ChartLegendEntryForm {
  /** 用户确认的原始序（区域内第几项，≥0）。 */
  index: number
  /** 确认预览里旧图例该条目的显示文字；初始取场景文本节点的文字、用户可改。 */
  label: string
  /** 跟随的系列（以其场景节点指认，确认请求里仍发 series_node）；空 = custom。 */
  seriesNode: string
}
export interface ChartLegendForm {
  id: string
  /** 旧 SVG 图例区域节点 id。 */
  node: string
  rect: [number, number, number, number]
  entries: ChartLegendEntryForm[]
}
export interface ChartBindForm {
  rect: [number, number, number, number]
  axesNodes: string[]
  x: ChartAxisForm
  y: ChartAxisForm
  xKind: 'numeric' | 'categorical'
  categoriesCol: string
  series: ChartSeriesForm[]
  datasetText: string
  depthHeaders?: ChartModel['column_metadata']
  arrowheadFills?: Record<string, boolean>
  ringLayouts?: Record<string, { hole_fraction: number; ring_gap?: number; radius?: number; sweep_angle?: number; min_label_percent?: number; colors?: string[] }>
  gridEdits?: Record<string, string>
  gridText: string
  gridLabels?: string
  /** N4 图例合同草稿：空列表 = 本请求不带 legend 键（请求身份不变）。 */
  legend: ChartLegendForm[]
}
export const DEFAULT_AXIS: ChartAxisForm = {
  p1_user: 0, p1_value: 0, p2_user: 1, p2_value: 10, scale: 'linear',
}
export const DEFAULT_SERIES: ChartSeriesForm = { node: '', xCol: '', yCol: '', kind: 'line' }
export const DEFAULT_LEGEND_ENTRY: ChartLegendEntryForm = { index: 0, label: '', seriesNode: '' }
export const DEFAULT_LEGEND: ChartLegendForm = {
  id: 'leg1', node: '', rect: [0, 0, 0, 0], entries: [{ ...DEFAULT_LEGEND_ENTRY }],
}
export const DEFAULT_FORM: ChartBindForm = {
  rect: [0, 0, 0, 0], axesNodes: [],
  x: { ...DEFAULT_AXIS }, y: { ...DEFAULT_AXIS, p2_value: 100 },
  xKind: 'numeric', categoriesCol: '', series: [{ ...DEFAULT_SERIES }],
  datasetText: '', gridText: '', legend: [],
}
/** The calibration form shows the caption a linked column currently supplies. */
function formLegendLabel(entry: ChartLegendEntry, model: ChartModel): string {
  const link = entry.worksheet_label
  if (!link) return entry.label
  const info = model.column_metadata?.[link.column]
  if (link.comment_separator !== undefined) return (info?.comment ?? '') + link.comment_separator + (info?.label ?? '')
  const name = (link.prefer_comment && info?.comment?.split(/\r\n|[\r\n]/, 1)[0]) || info?.label || entry.label
  return link.include_unit && info?.unit ? `${name} (${info.unit})` : name
}

/** 既有 chart → 表单草稿（纯函数；导出给测试与恢复路径复用）。 */
export function formFor(chart?: PanelChartState): ChartBindForm {
  const form = structuredClone(DEFAULT_FORM)
  const ax = chart?.model.axes[0]
  if (!chart || !ax) return form
  const depths: NonNullable<ChartModel['column_metadata']> = Object.create(null)
  for (const part of worksheetCaptionParts(chart.model)) {
    const key = chart.model.column_views?.[part.column]?.column ?? part.column
    const info = chart.model.column_metadata?.[part.column]
    depths[key] = { ...depths[key], label: info?.label ?? '',
      ...(part.include_unit && { unit: info?.unit ?? '' }), ...(part.prefer_comment && { comment: info?.comment ?? '' }) }
  }
  for (const axis of chart.model.axes) {
    const host = axis.right_y_of ? chart.model.axes.find(a => a.id === axis.right_y_of) : axis
    for (const { column } of host?.depth_projection?.camera?.floor_axes?.headers ?? []) {
      const key = chart.model.column_views?.[column]?.column ?? column
      depths[key] = { ...depths[key], label: chart.model.column_metadata?.[column]?.label ?? '' }
    }
    const field = host?.depth_projection?.source
    if (!field) continue
    for (const sr of chart.model.series.filter(s => s.axes === axis.id)) {
      const key = chart.model.column_views?.[sr.y]?.column ?? sr.y
      const value = chart.model.column_metadata?.[sr.y]?.[field]
      if (value !== undefined) depths[key] = { ...depths[key], [field]: value }
    }
  }
  for (const sr of chart.model.series) {
    if (sr.bar_volume?.stack_by === 'comment') {
      const owner = chart.model.column_views?.[sr.y]?.column ?? sr.y
      depths[owner] = { ...depths[owner], comment: chart.model.column_metadata?.[sr.y]?.comment ?? '' }
    }
  }
  for (const legend of chart.binding.legend ?? []) {
    for (const { worksheet_label: link } of legend.entries) {
      if (!link) continue
      const field = link.prefer_comment ? 'comment' : 'label'
      const column = link.column
      const owner = chart.model.column_views?.[column]?.column ?? column
      if (link.comment_separator !== undefined) depths[owner] = { ...depths[owner], comment: chart.model.column_metadata?.[column]?.comment ?? '' }
      depths[owner] = { ...depths[owner], [field]: chart.model.column_metadata?.[column]?.[field] ?? '' }
    }
  }
  if (Object.keys(depths).length) form.depthHeaders = depths
  for (const { id, axes, pie, event_span } of chart.model.series) {
    const polar = chart.model.axes.find(ax => ax.id === axes)?.polar
    if (event_span?.head_pt && (event_span.filled_head !== undefined || (polar && 'angle_scale' in polar))) {
      (form.arrowheadFills ??= {})[id] = event_span.filled_head ?? true
    }
    if (pie) {
      (form.ringLayouts ??= {})[id] = {
        hole_fraction: pie.hole_fraction ?? 0,
        ...(pie.subcategories ? { ring_gap: pie.ring_gap ?? 0 } : { radius: pie.radius, sweep_angle: pie.sweep_angle ?? 360 }),
        ...(pie.min_label_percent != null ? { min_label_percent: pie.min_label_percent } : {}),
        ...(pie.sibling_lightness && pie.colors ? { colors: [...pie.colors] } : {}),
      }
    }
  }
  const columns = chart.model.dataset.columns
  const calculated = new Set<string>()
  for (const { box_summary: summary, stored_box_summary: stored, notched_box: notch, quartile_box: quartile, sample_means: means, row_groups: groups, x } of chart.model.series) {
    if ((notch || quartile || means || groups?.profile_columns) && x) calculated.add(x)
    if (stored) {
      for (const name of stored.positions) calculated.add(name)
      for (const field of ['quartiles', 'whiskers', 'mean', 'extrema', 'percentiles'] as const) calculated.add(stored[field])
    }
    if (summary) for (const key of ['q1', 'q3', 'lower', 'upper', 'median'] as const) {
      const column = summary[key]
      if (column) calculated.add(column)
    }
  }
  const matrix = editableMatrix(chart.model)
  if (matrix?.y && matrix.bar_volume?.cell_grid) {
    const [rows, width] = matrix.bar_volume.cell_grid.shape
    const values = columns[matrix.y]
    form.gridText = Array.from({ length: rows }, (_, i) => values.slice(i * width, (i + 1) * width).join('\t')).join('\n')
    calculated.add(matrix.y)
  }
  const names = Object.keys(columns).filter(name => !calculated.has(name))
  const quote = (v: string | number) => /[,;\t\r\n"]/.test(String(v)) || String(v) !== String(v).trim()
    ? `"${String(v).replaceAll('"', '""')}"` : String(v)
  form.datasetText = [names, ...Array.from(
    { length: Math.max(0, ...names.map(name => columns[name].length)) },
    (_, i) => names.map(name => columns[name][i] ?? ''),
  )].map(row => row.map(quote).join('\t')).join('\n')
  form.rect = [...ax.rect]
  const colorbarNodes = new Set(chart.model.series.map(sr => sr.cbar_node).filter(Boolean))
  // 图例区域节点也按「已被合同接管」排除在轴区域之外（对齐 colorbar 先例）
  const legendNodes = new Set((chart.binding.legend ?? []).map(lg => lg.node))
  form.axesNodes = chart.binding.entries
    .filter(e => e.object.startsWith('axes:') && !colorbarNodes.has(e.node)
      && !legendNodes.has(e.node)).map(e => e.node)
  // N4 图例合同还原：series id → 其场景节点（表单以节点指认，确认请求发 series_node）
  const seriesNodeOf = (id: string) => chart.model.series.find(sr => sr.id === id)?.node ?? ''
  form.legend = (chart.binding.legend ?? []).map(lg => ({
    id: lg.id,
    node: lg.node,
    rect: [...lg.rect],
    entries: lg.entries.map(e => ({
      index: e.index,
      label: formLegendLabel(e, chart.model),
      seriesNode: e.series ? seriesNodeOf(e.series) : '',
    })),
  }))
  form.x = { ...DEFAULT_AXIS, scale: ax.xscale, p1_value: ax.xlim[ax.invert_x ? 1 : 0], p2_value: ax.xlim[ax.invert_x ? 0 : 1] }
  form.y = { ...DEFAULT_AXIS, scale: ax.yscale, p1_value: ax.ylim[ax.invert_y ? 1 : 0], p2_value: ax.ylim[ax.invert_y ? 0 : 1] }
  form.xKind = ax.kind === 'categorical' ? 'categorical' : 'numeric'
  form.series = chart.model.series.map(sr => ({
    node: sr.node, kind: sr.kind, xCol: sr.x, yCol: sr.y,
    y2Col: sr.y2, yOffset: sr.y_offset, yerrCol: sr.yerr, cbarNode: sr.cbar_node, imageSpec: sr.image_spec, contourScale: sr.contour_scale, strokeScale: sr.stroke_scale, indexedStack: sr.indexed_stack, bandGradient: sr.band_gradient, style: { ...sr.style },
  }))
  form.categoriesCol = form.xKind === 'categorical' ? form.series[0]?.xCol ?? '' : ''
  const image = chart.model.series.find(sr => sr.kind === 'image')
  const grid = image?.grid ? chart.model.dataset.grids?.[image.grid] : undefined
  if (grid?.encoding) form.gridEdits = {}
  else if (grid) form.gridText = grid.values.map(row => row.map(value => value ?? 'NA').join('\t')).join('\n')
  if (grid?.labels) form.gridLabels = grid.labels.map(row => row.join('\t')).join('\n')
  return form
}
interface ChartBindState {
  open: boolean
  panelId: string | null
  file: string | null
  chartSource: ChartSourceRef | undefined
  projectId: string | null
  /** 打开那一刻面板的 figureOrigin（/2 配对帧身份的一部分，确认后不得漂移）。 */
  figureOrigin: FigureOrigin | undefined
  openSeq: number
  requestSeq: number
  step: ChartBindStep
  scene: SceneInventory | null
  draftSource: 'new' | 'panel' | 'svg'
  /** 这一轴的两端刻度是从原图自动读出的（只对全新草稿成立；用户一改就由对话框接管）。 */
  axesGuessed: { x: boolean, y: boolean }
  draftChart: PanelChartState | null
  /** 只属于当前草稿的原序编辑；不改变 PanelChartState 的语义模型。 */
  draftRender: ChartComputeOptions | null
  /** 由 v3 包恢复的画布呈现（ADR 0240）；首次确认绑定时还给面板。只在从包恢复时有。 */
  draftPresentation: ChartPresentation | null
  /** 同一次恢复带回来的图自带样式 */
  draftStyles: ChartComputeOptions['overrides'] | null
  resultRender: ChartComputeOptions | null
  documentContext: { documentId: string; loadSeq: number } | null
  panelInputKey: string | null
  form: ChartBindForm
  formRev: number
  result: (PanelChartState & { formRev: number }) | null
  /** /2 预览这次 draw 的配对帧权威；确认时随同一事务采纳（ADR 0182 §2）。/1 预览为 null。 */
  resultFrame: PairedFrameAuthority | null
  previewSvg: string | null
  previewOk: boolean
  error: { code?: string, message: string } | null
  busy: boolean
}
interface ChartBindActions {
  openFor: (panel: PanelObject) => void
  close: () => void
  setStep: (step: ChartBindStep) => void
  patchForm: (patch: Partial<ChartBindForm>) => void
  patchSeries: (index: number, patch: Partial<ChartSeriesForm>) => void
  addSeries: () => void
  removeSeries: (index: number) => void
  addLegend: () => void
  removeLegend: (index: number) => void
  patchLegend: (index: number, patch: Partial<ChartLegendForm>) => void
  patchLegendEntry: (legendIndex: number, entryIndex: number, patch: Partial<ChartLegendEntryForm>) => void
  addLegendEntry: (legendIndex: number) => void
  removeLegendEntry: (legendIndex: number, entryIndex: number) => void
  loadScene: () => Promise<void>
  confirmBinding: () => Promise<void>
  runPreview: () => Promise<void>
}
const invalidPreview = { result: null, resultRender: null, resultFrame: null, previewSvg: null, previewOk: false, busy: false, error: null }
const panelInputKey = (panel: PanelObject) => JSON.stringify(panel.chartSource === undefined
  ? [panel.fileId, panel.chart, panel.overrides] : [panel.fileId, panel.chart, panel.overrides, panel.chartSource])
const ownsDocument = (s: ChartBindState) => {
  const doc = useDocumentStore.getState()
  return !s.documentContext || (s.documentContext.documentId === doc.documentId && s.documentContext.loadSeq === doc.loadSeq)
}
export const useChartBindStore = create<ChartBindState & ChartBindActions>()((set, get) => {
  const startRequest = () => {
    const requestSeq = get().requestSeq + 1
    set({ requestSeq, busy: true, error: null })
    return { ...get(), requestSeq }
  }
  const ownsRequest = (s: ChartBindState) => {
    const cur = get()
    return cur.requestSeq === s.requestSeq && cur.openSeq === s.openSeq
      && cur.file === s.file && cur.formRev === s.formRev
      && currentProjectId() === s.projectId && ownsDocument(s)
  }
  // 结果作废但这仍是最近一次请求（例如期间切了文档）：没有新请求来接管 busy，得在这里放掉，
  // 否则按钮会一直置灰
  const drop = (s: ChartBindState) => {
    if (get().requestSeq === s.requestSeq && get().busy) set({ busy: false })
  }
  const fail = (s: ChartBindState, err: unknown) => {
    if (!ownsRequest(s)) return drop(s)
    set({ ...invalidPreview, error: { code: (err as { code?: string }).code, message: chartErrorText(err) } })
  }
  return {
    open: false, panelId: null, file: null, chartSource: undefined, figureOrigin: undefined, projectId: currentProjectId(),
    openSeq: 0, requestSeq: 0, step: 'scene', scene: null, draftSource: 'new', axesGuessed: { ...NO_GUESS }, draftChart: null,
    draftRender: null, draftPresentation: null, draftStyles: null, documentContext: null, panelInputKey: null,
    form: structuredClone(DEFAULT_FORM), formRev: 0, ...invalidPreview,
    openFor: (panel) => {
      if (panel.fileKind !== 'svg' || !panel.fileId) return
      const doc = useDocumentStore.getState()
      set(s => ({
        open: true, panelId: panel.id, file: panel.fileId,
        chartSource: panel.chartSource === undefined ? undefined : structuredClone(panel.chartSource),
        figureOrigin: panel.figureOrigin === undefined ? undefined : structuredClone(panel.figureOrigin),
        projectId: currentProjectId(),
        openSeq: s.openSeq + 1, requestSeq: s.requestSeq + 1, step: 'scene', scene: null,
        form: formFor(panel.chart), draftSource: panel.chart ? 'panel' : 'new', axesGuessed: { ...NO_GUESS },
        draftChart: panel.chart ? structuredClone(panel.chart) : null,
        draftRender: panel.chart || panel.overrides.length
          ? { render_profile: panel.chartFrame?.renderProfile ?? 'native-manifest/1', overrides: structuredClone(panel.overrides) } : null,
        draftPresentation: null, draftStyles: null,
        documentContext: { documentId: doc.documentId, loadSeq: doc.loadSeq },
        panelInputKey: panelInputKey(panel),
        formRev: 0, ...invalidPreview,
      }))
      void get().loadScene()
    },
    close: () => set(s => ({
      open: false, panelId: null, file: null, chartSource: undefined, figureOrigin: undefined, scene: null, draftSource: 'new', axesGuessed: { ...NO_GUESS }, draftChart: null,
      draftRender: null, draftPresentation: null, draftStyles: null, documentContext: null, panelInputKey: null,
      projectId: currentProjectId(), openSeq: s.openSeq + 1, requestSeq: s.requestSeq + 1,
      ...invalidPreview,
    })),
    setStep: step => set({ step, error: null }),
    patchForm: patch => set(s => ({
      form: { ...s.form, ...patch }, formRev: s.formRev + 1, requestSeq: s.requestSeq + 1,
      ...invalidPreview,
    })),
    patchSeries: (index, patch) => get().patchForm({
      series: get().form.series.map((sr, i) => i === index ? { ...sr, ...patch } : sr),
    }),
    addSeries: () => get().patchForm({ series: [...get().form.series, { ...DEFAULT_SERIES }] }),
    removeSeries: index => {
      if (get().form.series.length > 1) get().patchForm({ series: get().form.series.filter((_, i) => i !== index) })
    },
    // N4 图例合同：首批 UI 只建一个区域（后端合同允许多个）；条目至少一条，
    // 「只绑区域不列条目」在合同层就是半接，UI 不放行。
    addLegend: () => {
      if (get().form.legend.length === 0) {
        get().patchForm({ legend: [{ ...structuredClone(DEFAULT_LEGEND) }] })
      }
    },
    removeLegend: index => get().patchForm({ legend: get().form.legend.filter((_, i) => i !== index) }),
    patchLegend: (index, patch) => get().patchForm({
      legend: get().form.legend.map((lg, i) => i === index ? { ...lg, ...patch } : lg),
    }),
    patchLegendEntry: (legendIndex, entryIndex, patch) => get().patchForm({
      legend: get().form.legend.map((lg, i) => i === legendIndex ? {
        ...lg,
        entries: lg.entries.map((e, k) => k === entryIndex ? { ...e, ...patch } : e),
      } : lg),
    }),
    addLegendEntry: legendIndex => get().patchForm({
      legend: get().form.legend.map((lg, i) => i === legendIndex ? {
        ...lg,
        entries: [...lg.entries, { ...DEFAULT_LEGEND_ENTRY, index: lg.entries.length }],
      } : lg),
    }),
    removeLegendEntry: (legendIndex, entryIndex) => {
      const lg = get().form.legend[legendIndex]
      if (!lg || lg.entries.length <= 1) return
      get().patchLegend(legendIndex, { entries: lg.entries.filter((_, k) => k !== entryIndex) })
    },
    loadScene: async () => {
      if (!get().file) return
      const s = startRequest()
      try {
        const scene = await (s.chartSource !== undefined ? chartInspect(s.file!, structuredClone(s.chartSource)) : chartInspect(s.file!))
        if (!ownsRequest(s)) return drop(s)
        // 默认挑最像数据的图元：有颜色的线 / 点 / 柱优先，坐标轴与刻度其次，容器 <g> 最后
        const graphic = scene.nodes
          .filter(n => ['path', 'rect', 'circle', 'ellipse', 'line', 'polygon', 'polyline', 'image', 'use', 'g'].includes(n.tag)
            && !['figure_1', 'patch_1'].includes(n.id))
          .sort((a, b) => graphicRank(a) - graphicRank(b))[0]
        const restored = s.draftSource === 'new' && s.formRev === 0 ? scene.restored_chart : undefined
        const render = restored && !s.draftRender ? scene.restored_render : s.draftRender
        const form = restored ? formFor(restored) : s.form
        // 全新草稿且用户还没动过：用后端从原图读出的绘图区与两端刻度预填（ADR 0182 §自动识别坐标轴）
        const guess = !restored && s.draftSource === 'new' && s.formRev === 0 ? scene.axes_guess : undefined
        const axesGuessed = { x: !!guess?.x, y: !!guess?.y }
        set({ scene, busy: false, step: 'data', draftSource: restored ? 'svg' : s.draftSource, axesGuessed,
          draftRender: render ? structuredClone(render) : null,
          draftPresentation: restored && scene.restored_presentation ? structuredClone(scene.restored_presentation) : s.draftPresentation,
          draftStyles: restored && scene.restored_source_overrides ? structuredClone(scene.restored_source_overrides) : s.draftStyles,
          draftChart: restored ? structuredClone(restored) : s.draftChart, form: {
          ...form,
          series: form.series.map(sr => ({ ...sr, node: sr.node || graphic?.id || '' })),
          ...(guess?.x ? { x: axisFromGuess(guess.x) } : {}),
          ...(guess?.y ? { y: axisFromGuess(guess.y) } : {}),
          rect: guess ? [...guess.rect] as ChartBindForm['rect']
            : form.rect[2] > 0 ? form.rect : scene.view_box ? [...scene.view_box] as ChartBindForm['rect'] : form.rect,
        } })
      } catch (err) { fail(s, err) }
    },
    confirmBinding: async () => {
      if (!get().file || !get().scene) return
      const s = startRequest()
      set({ result: null, previewSvg: null, previewOk: false })
      try {
        if (s.draftChart && s.formRev === 0) {
          if (!ownsRequest(s)) return drop(s)
          set({ result: { ...structuredClone(s.draftChart), formRev: s.formRev },
            resultRender: s.draftRender ? structuredClone(s.draftRender) : null, busy: false, step: 'confirm' })
          await get().runPreview()
          return
        }
        const f = s.form
        const originalForm = s.draftChart ? formFor(s.draftChart) : null
        const dataOnly = s.draftChart && originalForm &&
          JSON.stringify({ ...f, datasetText: originalForm.datasetText, gridText: originalForm.gridText, gridEdits: originalForm.gridEdits, gridLabels: originalForm.gridLabels, depthHeaders: originalForm.depthHeaders, ringLayouts: originalForm.ringLayouts, arrowheadFills: originalForm.arrowheadFills }) === JSON.stringify(originalForm)
          && (hasBoundLayout(s.draftChart.model) || s.draftChart.model.axes.some(ax => ax.category_column || ax.y_category_column || ax.row_tick_labels) ||
            s.draftChart.model.series.some(sr => sr.skip_missing || sr.missing_rows || sr.indexed_stack || sr.baseline_column || sr.row_groups || sr.image_spec?.cell_groups?.label_columns) || f.datasetText === originalForm.datasetText ||
            Object.values(s.draftChart.model.dataset.columns).every(col => col.every(v => typeof v === 'number')))
        let bound = s.draftChart
        if (bound && JSON.stringify(f.ringLayouts) !== JSON.stringify(originalForm?.ringLayouts)) {
          bound = structuredClone(bound)
          const owner = useDocumentStore.getState().doc.objects.find(o => o.id === s.panelId)
          for (const { id, pie } of bound.model.series) {
            const dimensions = f.ringLayouts?.[id]
            if (!pie || !dimensions) continue
            if (dimensions.min_label_percent != null && dimensions.min_label_percent !== pie.min_label_percent) {
              // The OPJU root plot stores this percentage as a 32-bit float.
              // Preview the exact cutoff the user will reopen in the native file.
              pie.min_label_percent = owner?.type === 'panel' && owner.originProject
                ? Math.fround(dimensions.min_label_percent) : dimensions.min_label_percent
            }
            if (dimensions.colors && pie.sibling_lightness) pie.colors = [...dimensions.colors]
            if (dimensions.radius !== undefined) pie.radius = dimensions.radius
            if (dimensions.sweep_angle !== undefined && dimensions.sweep_angle !== (pie.sweep_angle ?? 360)) {
              if (dimensions.sweep_angle === 360) delete pie.sweep_angle
              else pie.sweep_angle = dimensions.sweep_angle
            }
            for (const key of ['hole_fraction', 'ring_gap'] as const) {
              if (dimensions[key] === undefined || dimensions[key] === (pie[key] ?? 0)) continue
              if (dimensions[key] === 0) delete pie[key]
              else pie[key] = dimensions[key]
            }
          }
        }
        if (bound && JSON.stringify(f.arrowheadFills) !== JSON.stringify(originalForm?.arrowheadFills)) {
          bound = structuredClone(bound)
          for (const { id, event_span } of bound.model.series) {
            const filled = f.arrowheadFills?.[id]
            if (event_span && originalForm?.arrowheadFills?.[id] !== undefined && filled !== undefined) event_span.filled_head = filled
          }
        }
        const gridId = bound?.model.series.find(sr => sr.kind === 'image')?.grid
        const edits: [number, number, number | null][] = Object.entries(f.gridEdits ?? {}).map(([key, text]) => {
          const [row, col] = key.split(',').map(Number)
          const cell = text.trim()
          if (!cell || cell.toUpperCase() === 'NA') return [row, col, null]
          if (!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(cell) || !Number.isFinite(Number(cell))) throw new ReadableError(t('chartBind.invalidCell', { ns: 'workspace' }))
          return [row, col, Number(cell)]
        })
        if (!dataOnly && bound && edits.length) {
          bound = await chartBind({ file: s.file!, scene_digest: s.scene!.scene_digest,
            ...chartSourceFields(s.chartSource), existing_chart: bound, grid_id: gridId, grid_edits: edits })
        }
        const storedGrid = gridId ? bound?.model.dataset.grids?.[gridId] : undefined
        const result = dataOnly && bound ? await chartBind({
          file: s.file!, scene_digest: s.scene!.scene_digest, ...chartSourceFields(s.chartSource),
          existing_chart: bound,
          ...(JSON.stringify(f.depthHeaders) !== JSON.stringify(originalForm.depthHeaders)
            ? { depth_headers: f.depthHeaders } : {}),
          ...(f.datasetText !== originalForm.datasetText ? { dataset_text: f.datasetText } : {}),
          ...(edits.length || f.gridText !== originalForm.gridText || f.gridLabels !== originalForm.gridLabels
            ? { grid_id: bound.model.series.find(sr => sr.kind === 'image')?.grid ?? editableMatrix(bound.model)?.y } : {}),
          ...(f.gridText !== originalForm.gridText ? { grid_text: f.gridText } : {}),
          ...(edits.length ? { grid_edits: edits } : {}),
          ...(f.gridLabels !== originalForm.gridLabels ? { grid_labels: f.gridLabels } : {}),
        }) : await chartBind({
          file: s.file!, scene_digest: s.scene!.scene_digest, ...chartSourceFields(s.chartSource),
          axes_id: 'ax1', rect: f.rect, axes_nodes: f.axesNodes,
          y: { ...f.y },
          ...(f.xKind === 'categorical'
            ? { x_kind: 'categorical' as const, categories_col: f.categoriesCol }
            : { x: { ...f.x } }),
          series: f.series.map(sr => ({ node: sr.node, kind: sr.kind,
            x_col: sr.kind === 'image' ? undefined : sr.xCol,
            y_col: sr.kind === 'image' ? undefined : sr.yCol,
            y2_col: sr.kind === 'band' ? sr.y2Col : undefined,
            y_offset: sr.kind === 'line' ? sr.yOffset : undefined,
            indexed_stack: sr.kind === 'bar' ? sr.indexedStack : undefined,
            band_gradient: sr.kind === 'band' ? sr.bandGradient : undefined,
            yerr_col: sr.yerrCol || undefined, cbar_node: sr.cbarNode || undefined, contour_scale: sr.kind === 'contour' ? sr.contourScale : undefined, stroke_scale: sr.kind === 'line' ? sr.strokeScale : undefined, image_spec: sr.kind === 'image' ? sr.imageSpec : undefined, style: sr.style,
          })),
          dataset_text: f.datasetText || undefined,
          ...(f.series.some(sr => sr.kind === 'image') ? storedGrid?.encoding ? { grid: storedGrid } : { grid_text: f.gridText } : {}),
          ...(f.gridLabels !== undefined && f.series.some(sr => sr.kind === 'image') ? { grid_labels: f.gridLabels } : {}),
          // N4 图例合同：有才发——缺省请求与既有身份逐字节相同
          ...(f.legend.length
            ? { legend: f.legend.map(lg => ({
                id: lg.id,
                node: lg.node,
                rect: [...lg.rect] as [number, number, number, number],
                entries: lg.entries.map(e => ({
                  index: e.index,
                  label: e.label,
                  ...(e.seriesNode ? { series_node: e.seriesNode } : {}),
                })),
              })) }
            : {}),
          completeness: 'self-contained',
        })
        if (!ownsRequest(s)) return drop(s)
        let render = s.draftRender ? structuredClone(s.draftRender) : null
        // A newly bound legend needs the full frame. Editing only the table
        // retains the frame and page geometry of the existing chart.
        if (!dataOnly && f.legend.length) {
          render = { render_profile: 'native-manifest/2', overrides: render?.overrides ?? [] }
        }
        if (render?.overrides.length) render.previous_chart = s.draftChart ? structuredClone(s.draftChart) : null
        set({ result: { ...result, formRev: s.formRev }, resultRender: render, busy: false, step: 'confirm' })
        await get().runPreview()
      } catch (err) {
        if (!ownsRequest(s)) return drop(s)
        fail(s, err)
        // ADR 0182 §1：源字节已变（409 chart_source_changed）就重新盘点场景，让用户对着新场景重新校准；
        // 失败原因不静默吞掉——重查落定后把码回填到界面上。
        // 旧校准（rect / 轴证据 / 选中节点 / 由旧来源恢复的图表）只对旧场景成立：新 digest 配旧值
        // 再点一次预览，等于把旧轴刻度绑到替换后的图上。这里连同草稿一起作废，只保留用户敲的数据。
        if ((err as { code?: string }).code === 'chart_source_changed') {
          const data = { datasetText: get().form.datasetText, gridText: get().form.gridText, gridLabels: get().form.gridLabels }
          set({
            form: { ...structuredClone(DEFAULT_FORM), ...data },
            formRev: 0, draftSource: 'new', axesGuessed: { ...NO_GUESS }, draftChart: null, draftRender: null,
            draftPresentation: null, draftStyles: null, ...invalidPreview,
          })
          const reload = get().loadScene()
          const reloadRequest = get()
          void reload.then(() => {
            if (ownsRequest(reloadRequest)) {
              set({ error: { code: 'chart_source_changed', message: chartErrorText(err) } })
            }
          })
        }
      }
    },
    runPreview: async () => {
      const { file, result, formRev } = get()
      if (!file || !result || result.formRev !== formRev) return
      const s = startRequest()
      set({ previewSvg: null, previewOk: false })
      try {
        const opts: ChartComputeOptions | null = s.resultRender ? structuredClone(s.resultRender)
          : s.chartSource !== undefined
            ? { render_profile: 'native-manifest/1', overrides: [] }
            : null
        if (opts && s.chartSource !== undefined) Object.assign(opts, chartSourceFields(s.chartSource))
        const preview = opts ? await chartCompute(file, result, opts) : await chartCompute(file, result)
        if (!ownsRequest(s)) return drop(s)
        // /2 完整显示框：这次 draw 的 render_frame 就是配对帧权威，确认时随同一事务采纳。
        // 它在响应的 `manifest.render_frame`（ADR 0182 §2 第 3 点：产物顶层不另发一份）。
        // inputIdentity 按「确认后面板」的形状取（overrides/chart/chartSource/figureOrigin/profile；
        // chart 只取落盘的 model+binding，不带草稿的 formRev 临时键），与 exactFrameAuthority
        // 事后重算的是同一串；/1 预览没有 render_frame，保持 null。
        const frame = opts?.render_profile === 'native-manifest/2' ? preview.manifest?.render_frame : undefined
        const resultFrame = frame && validComputedFrame(frame)
          ? { frame, renderRevision: preview.render_revision,
              inputIdentity: renderRequestIdentity(opts?.overrides ?? [],
                { model: result.model, binding: result.binding }, s.chartSource, s.figureOrigin, 'native-manifest/2') }
          : null
        set({ previewSvg: preview.svg, previewOk: true, busy: false, resultFrame })
      } catch (err) { fail(s, err) }
    },
  }
})
onCurrentProjectChange(() => useChartBindStore.getState().close())
export function chartBindConfirmReady(s: ChartBindState): boolean {
  return Boolean(s.file && !s.busy && !s.error && s.projectId === currentProjectId()
    && ownsDocument(s) && s.result && s.result.formRev === s.formRev && s.previewOk && s.previewSvg !== null)
}

/** 确认只作用于打开时那份面板输入，不能覆盖预览期间的新编辑。 */
export function chartBindPanelUnchanged(s: ChartBindState, panel: PanelObject): boolean {
  return ownsDocument(s) && s.panelId === panel.id && s.panelInputKey === panelInputKey(panel)
}
