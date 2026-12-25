import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ChartBindDialog } from './ChartBindDialog'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ApiError } from '@/lib/api'
import { chartBind, chartCompute, chartInspect, chartTable } from '@/lib/chartApi'
import { takeProjectCheckpoint } from '@/lib/timelineCheckpoint'
import { literal, t } from '@/i18n'
import { useChartBindStore } from '@/store/chartBindStore'
import { useDocumentStore } from '@/store/documentStore'
import { emptyProject, type PanelChartState, type PanelObject, type PanelOverride } from '@/types/document'

vi.mock('@/lib/chartApi', () => ({ chartBind: vi.fn(), chartCompute: vi.fn(), chartInspect: vi.fn(), chartTable: vi.fn() }))
vi.mock('@/lib/timelineCheckpoint', () => ({ takeProjectCheckpoint: vi.fn(() => Promise.resolve({ version: { id: 'v-checkpoint' } })) }))

// Radix 的 Select 打开时会 scrollIntoView / 查 pointer capture；jsdom 没有
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
globalThis.IS_REACT_ACT_ENVIRONMENT = true
let host: HTMLDivElement, root: Root
const panel: PanelObject = { id: 'chart-panel', type: 'panel', fileId: 'chart.svg', fileKind: 'svg', nativeW: 100, nativeH: 100, x: 0, y: 0, w: 100, h: 100, overrides: [] }
const chart = {
  model: { schema: 'tavotto.chart-model/1', rev: 1, axes: [], series: [], dataset: { columns: {} }, scene_digest: 'a'.repeat(64), data_digest: 'b'.repeat(64), engine: { matplotlib: '3', numpy: '2', tavotto: '0' } },
  binding: { model_rev: 1, scene_digest: 'a'.repeat(64), entries: [] },
}
const preview = { svg: '<svg xmlns="http://www.w3.org/2000/svg"/>', facts: {}, scene_digest: chart.model.scene_digest, render_revision: 'revision', model_digest: 'model', binding_digest: 'binding', engine: chart.model.engine }
const restoredChart: PanelChartState = {
  model: { ...chart.model, axes: [{ id: 'ax1', rect: [10, 20, 70, 60], xlim: [1, 3], ylim: [2, 8],
    xscale: 'linear', yscale: 'linear', invert_x: false, invert_y: false }],
  series: [{ id: 's1', axes: 'ax1', node: 'curve-a', x: 'x', y: 'y', kind: 'line', style: { color: '#248acf' } }],
  dataset: { columns: { x: [1, 3], y: [2, 8] } } },
  binding: { ...chart.binding, entries: [{ object: 'series:s1', node: 'curve-a' }] },
}
const button = (value: string) => document.querySelector<HTMLButtonElement>(`[data-chart-bind-action="${value}"]`)!
const fillMinimal = () => act(async () => useChartBindStore.getState().patchForm({
  datasetText: 'x,a\n0,1', series: [{ node: 'curve-a', kind: 'line', xCol: 'x', yCol: 'a' }] }))
const currentPanel = () => useDocumentStore.getState().doc.objects.find(o => o.id === panel.id) as PanelObject
const fullEdits: PanelOverride[] = [
  { gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000', identity: 'line-owner' },
  { gid: 'axes_0', prop: 'xlim', value: [0, 10] },
  { gid: 'axes_0.lines_0', prop: 'color', value: '#0000ff', identity: 'line-owner' },
]
const recoveredScene = () => ({ scene_digest: restoredChart.model.scene_digest,
  w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }],
  truncated: false, restored_chart: restoredChart,
  restored_render: { render_profile: 'native-manifest/1' as const, overrides: structuredClone(fullEdits) } })

beforeEach(async () => {
  vi.resetAllMocks()
  vi.mocked(chartInspect).mockResolvedValue({ scene_digest: chart.model.scene_digest, w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }, { id: 'curve-b', tag: 'path' }], truncated: false })
  vi.mocked(chartTable).mockImplementation(async text => {
    const [header, ...rows] = text.split(/\r?\n/)
    return { columns: header.split(/[,\t]/), rows: rows.length, issue: null }
  })
  vi.mocked(chartBind).mockResolvedValue(chart)
  vi.mocked(chartCompute).mockResolvedValue(preview)
  useChartBindStore.getState().close()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'chart-dialog-test')
  useDocumentStore.getState().commit(literal('fixture'), d => { d.objects = [structuredClone(panel)] })
  host = document.createElement('div'); document.body.appendChild(host); root = createRoot(host)
  await act(async () => { root.render(<TooltipProvider><ChartBindDialog /></TooltipProvider>); useChartBindStore.getState().openFor(panel) })
})
afterEach(() => { act(() => root.unmount()); host.remove() })

it('first-time preview builds the binding and only explicit confirmation writes one undoable edit', async () => {
  const history = useDocumentStore.getState().past.length
  // 没贴数据、没选列时不让预览；填好后才能点
  expect(button('preview').disabled).toBe(true)
  await act(async () => document.querySelector<HTMLButtonElement>('[data-chart-series-add]')!.click())
  expect(document.querySelectorAll('[data-chart-series]')).toHaveLength(2)
  await act(async () => useChartBindStore.getState().patchForm({ datasetText: 'x,a,b\n0,1,2', axesNodes: ['axis-labels'], series: [
    { node: 'curve-a', kind: 'line', xCol: 'x', yCol: 'a' },
    { node: 'curve-b', kind: 'errorbar', xCol: 'x', yCol: 'b', yerrCol: 'err' },
  ] }))
  expect(button('preview').disabled).toBe(false)
  await act(async () => button('preview').click())
  expect(chartBind).toHaveBeenCalledWith(expect.objectContaining({ axes_id: 'ax1', axes_nodes: ['axis-labels'], series: [expect.objectContaining({ node: 'curve-a' }), expect.objectContaining({ node: 'curve-b', kind: 'errorbar', yerr_col: 'err' })] }))
  expect(chartCompute).toHaveBeenCalledTimes(1)
  expect(document.querySelector('[data-chart-comparison]')).not.toBeNull()
  expect(currentPanel().chart).toBeUndefined()
  await act(async () => button('confirm').click())
  expect(currentPanel().chart).toEqual(chart)
  expect(useDocumentStore.getState().past.length).toBe(history + 1)
  await act(async () => { useDocumentStore.getState().undo() })
  expect(currentPanel().chart).toBeUndefined()
  await act(async () => { useDocumentStore.getState().redo() })
  expect(currentPanel().chart).toEqual(chart)
})

it('failed preview and cancelling never change the document or history', async () => {
  const history = useDocumentStore.getState().past.length
  vi.mocked(chartCompute).mockRejectedValue(new Error('source changed'))
  await act(async () => button('preview').click())
  expect(document.querySelector('[data-chart-bind-action="confirm"]')).toBeNull()
  expect(currentPanel().chart).toBeUndefined()
  await act(async () => useChartBindStore.getState().close())
  expect(useDocumentStore.getState().past.length).toBe(history)
})

it('recovered SVG data remains a visible draft until preview and one explicit undoable confirmation', async () => {
  const history = useDocumentStore.getState().past.length
  vi.mocked(chartInspect).mockResolvedValue({ scene_digest: restoredChart.model.scene_digest,
    w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }],
    truncated: false, restored_chart: restoredChart })
  vi.mocked(chartBind).mockResolvedValue(restoredChart)
  await act(async () => useChartBindStore.getState().openFor(panel))
  const notice = document.querySelector('[data-chart-restored]')
  expect(notice).not.toBeNull()
  expect(notice?.textContent).toContain('上次的数据')
  expect(document.querySelector<HTMLTextAreaElement>('[data-chart-data]')?.value).toBe('x\ty\n1\t2\n3\t8')
  expect(currentPanel().chart).toBeUndefined()
  expect(useDocumentStore.getState().past.length).toBe(history)
  expect(chartCompute).not.toHaveBeenCalled()
  expect(document.querySelector('[data-chart-bind-action="confirm"]')).toBeNull()

  await act(async () => button('preview').click())
  expect(currentPanel().chart).toBeUndefined()
  expect(useDocumentStore.getState().past.length).toBe(history)
  await act(async () => button('confirm').click())
  expect(currentPanel().chart).toEqual(restoredChart)
  expect(useDocumentStore.getState().past.length).toBe(history + 1)
  await act(async () => useDocumentStore.getState().undo())
  expect(currentPanel().chart).toBeUndefined()
  await act(async () => useDocumentStore.getState().redo())
  expect(currentPanel().chart).toEqual(restoredChart)
})

it('previews a heatmap with only its grid data', async () => {
  const gridText = '1,2\n3,4'
  await act(async () => useChartBindStore.getState().patchSeries(0, { kind: 'image', node: 'curve-a' }))
  expect(button('preview').disabled).toBe(true)
  await act(async () => useChartBindStore.getState().patchForm({ gridText }))
  expect(button('preview').disabled).toBe(false)
  await act(async () => button('preview').click())
  expect(chartBind).toHaveBeenCalledWith(expect.objectContaining({ grid_text: gridText, dataset_text: undefined }))
})

it('lets the optional colorbar binding be cleared again', async () => {
  await fillMinimal()
  await act(async () => useChartBindStore.getState().patchSeries(0, { kind: 'image', node: 'curve-a' }))
  const trigger = () => document.querySelector<HTMLElement>('[data-chart-series-field="colorbar"] [data-select-trigger]')!
  const choose = async (value: string) => {
    await act(async () => { trigger().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })) })
    await act(async () => { document.querySelector(`[data-select-option="${value}"]`)!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })) })
  }
  await choose('curve-b')
  expect(useChartBindStore.getState().form.series[0].cbarNode).toBe('curve-b')
  await choose('__none__')
  expect(useChartBindStore.getState().form.series[0].cbarNode).toBeUndefined()
  await act(async () => useChartBindStore.getState().patchForm({ gridText: '1,2\n3,4' }))
  await act(async () => button('preview').click())
  expect(vi.mocked(chartBind).mock.calls[0][0]).toMatchObject({ series: [{ node: 'curve-a', cbar_node: undefined }] })
})

it('cancelling a recovered chart leaves its SVG panel unchanged', async () => {
  const history = useDocumentStore.getState().past.length
  vi.mocked(chartInspect).mockResolvedValue({ scene_digest: restoredChart.model.scene_digest,
    w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }],
    truncated: false, restored_chart: restoredChart })
  await act(async () => useChartBindStore.getState().openFor(panel))
  expect(document.querySelector('[data-chart-restored]')).not.toBeNull()
  await act(async () => useChartBindStore.getState().close())
  expect(currentPanel()).toEqual(panel)
  expect(useDocumentStore.getState().past.length).toBe(history)
})

it('uses the exact column keys returned by table inspection', async () => {
  vi.mocked(chartTable).mockResolvedValueOnce({ columns: ['x,unit', 'a'], rows: 1, issue: null })
  await act(async () => useChartBindStore.getState().patchForm({
    datasetText: '"x,unit",a\n0,1', series: [{ node: 'curve-a', kind: 'line', xCol: '', yCol: 'a' }],
  }))
  const xTriggers = document.querySelectorAll<HTMLElement>('[data-chart-series-field="x"] [data-select-trigger]')
  expect(xTriggers).toHaveLength(1)
  await act(async () => xTriggers[0].click())
  const options = [...document.body.querySelectorAll<HTMLElement>('[data-select-option]')]
  expect(options.filter(o => o.dataset.selectOption === 'x,unit')).toHaveLength(1)
  expect(options.filter(o => o.dataset.selectOption === 'unit')).toHaveLength(0)
})

it('categorical charts offer category evidence and omit the numeric x request', async () => {
  await act(async () => useChartBindStore.getState().patchForm({ xKind: 'categorical', categoriesCol: 'category',
    datasetText: 'category\ty\nA\t1\nB\t2', series: [{ kind: 'bar', node: 'curve-a', xCol: 'category', yCol: 'y' }] }))
  expect(document.querySelector('[data-chart-axis="x"]')).toBeNull()
  expect(document.querySelector('[data-chart-axis="y"]')).not.toBeNull()
  await act(async () => button('preview').click())
  const request = vi.mocked(chartBind).mock.calls[0]?.[0]
  expect(request).toMatchObject({ x_kind: 'categorical', categories_col: 'category' })
  expect(request).not.toHaveProperty('x')
})

it('v2 preview uses every ordered edit and confirmation restores model plus edits in one undoable transaction', async () => {
  vi.mocked(chartInspect).mockResolvedValue(recoveredScene())
  const before = structuredClone(currentPanel())
  const history = useDocumentStore.getState().past.length
  await act(async () => useChartBindStore.getState().openFor(currentPanel()))
  expect(currentPanel()).toEqual(before)
  await act(async () => button('preview').click())
  expect(chartCompute).toHaveBeenCalledWith('chart.svg', expect.objectContaining(restoredChart), {
    render_profile: 'native-manifest/1', overrides: fullEdits,
  })
  expect(currentPanel()).toEqual(before)
  expect(useDocumentStore.getState().past.length).toBe(history)
  await act(async () => button('confirm').click())
  expect(currentPanel().chart).toEqual(restoredChart)
  expect(currentPanel().overrides).toEqual(fullEdits)
  expect(useDocumentStore.getState().past.length).toBe(history + 1)
  await act(async () => useDocumentStore.getState().undo())
  expect(currentPanel()).toEqual(before)
  await act(async () => useDocumentStore.getState().redo())
  expect(currentPanel().chart).toEqual(restoredChart)
  expect(currentPanel().overrides).toEqual(fullEdits)
})

it('existing panel edits override embedded state and survive confirming the unchanged preview', async () => {
  const currentEdits: PanelOverride[] = [{ gid: 'axes_0.lines_0', prop: 'linewidth', value: 7 }]
  const currentChart = structuredClone(restoredChart)
  currentChart.model.dataset.columns.y = [20, 80]
  await act(async () => useDocumentStore.getState().commit(literal('existing edit'), d => {
    const p = d.objects[0] as PanelObject
    p.chart = currentChart
    p.overrides = currentEdits
  }))
  vi.mocked(chartInspect).mockResolvedValue(recoveredScene())
  await act(async () => useChartBindStore.getState().openFor(currentPanel()))
  await act(async () => button('preview').click())
  expect(chartCompute).toHaveBeenCalledWith('chart.svg', expect.objectContaining(currentChart), {
    render_profile: 'native-manifest/1', overrides: currentEdits,
  })
  await act(async () => button('confirm').click())
  expect(currentPanel().chart).toEqual(currentChart)
  expect(currentPanel().overrides).toEqual(currentEdits)
})

it('cancelling while v2 preview is pending leaves the panel and history unchanged after its late response', async () => {
  let finish!: (value: typeof preview) => void
  vi.mocked(chartInspect).mockResolvedValue(recoveredScene())
  vi.mocked(chartCompute).mockReturnValue(new Promise(resolve => { finish = resolve }))
  const before = structuredClone(currentPanel()), history = useDocumentStore.getState().past.length
  await act(async () => useChartBindStore.getState().openFor(currentPanel()))
  await act(async () => { button('preview').click() })
  await act(async () => useChartBindStore.getState().close())
  await act(async () => finish(preview))
  expect(currentPanel()).toEqual(before)
  expect(useDocumentStore.getState().past.length).toBe(history)
  expect(useChartBindStore.getState().resultRender).toBeNull()
})

it('confirmation cannot overwrite edits changed after the preview started', async () => {
  vi.mocked(chartInspect).mockResolvedValue(recoveredScene())
  await act(async () => useChartBindStore.getState().openFor(currentPanel()))
  await act(async () => button('preview').click())
  await act(async () => useDocumentStore.getState().commit(literal('newer edit'), d => {
    (d.objects[0] as PanelObject).overrides = [{ gid: 'axes_0', prop: 'ylim', value: [0, 500] }]
  }))
  const afterNewEdit = structuredClone(currentPanel()), history = useDocumentStore.getState().past.length
  await act(async () => button('confirm').click())
  expect(currentPanel()).toEqual(afterNewEdit)
  expect(useDocumentStore.getState().past.length).toBe(history)
})

it('a late v2 preview after reloading the same document identity never grants confirmation or writes edits', async () => {
  let finish!: (value: typeof preview) => void
  vi.mocked(chartInspect).mockResolvedValue(recoveredScene())
  vi.mocked(chartCompute).mockReturnValue(new Promise(resolve => { finish = resolve }))
  await act(async () => useChartBindStore.getState().openFor(currentPanel()))
  await act(async () => { button('preview').click() })
  const next = useDocumentStore.getState().buildProject()
  await act(async () => { await useDocumentStore.getState().switchDocument(next, 'chart-dialog-test') })
  const before = structuredClone(currentPanel()), history = useDocumentStore.getState().past.length
  await act(async () => finish(preview))
  expect(document.querySelector('[data-chart-bind-action="confirm"]')).toBeNull()
  expect(currentPanel()).toEqual(before)
  expect(useDocumentStore.getState().past.length).toBe(history)
})

describe('N4 legend region', () => {
  const input = (selector: string) => document.querySelector<HTMLInputElement>(selector)!
  const change = (el: HTMLInputElement, value: string) => {
    // React 受控输入：走原型 value setter 再发 input 事件，onChange 才会触发
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setter.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  }

  it('has no legend editor until a region is explicitly added (no fake switch)', async () => {
    expect(document.querySelector('[data-chart-legend]')).toBeNull()
    expect(document.querySelector('[data-chart-legend-add]')).not.toBeNull()
    await act(async () => document.querySelector<HTMLButtonElement>('[data-chart-legend-add]')!.click())
    expect(document.querySelector('[data-chart-legend="0"]')).not.toBeNull()
    expect(document.querySelector('[data-chart-legend-add]')).toBeNull()
    await act(async () => document.querySelector<HTMLButtonElement>('[data-chart-legend-remove="0"]')!.click())
    expect(document.querySelector('[data-chart-legend]')).toBeNull()
  })

  it('adds a region with follow/custom entries and the bind request carries the legend contract', async () => {
    await act(async () => useChartBindStore.getState().patchForm({ datasetText: 'x,a,b\n0,1,2\n1,3,4', series: [
      { node: 'curve-a', kind: 'line', xCol: 'x', yCol: 'a' },
      { node: 'curve-b', kind: 'line', xCol: 'x', yCol: 'b' },
    ] }))
    await act(async () => document.querySelector<HTMLButtonElement>('[data-chart-legend-add]')!.click())
    await act(async () => {
      change(input('[data-chart-legend-node]'), 'legendbox')
      change(input('[data-chart-legend-entry-index]'), '0')
      change(input('[data-chart-legend-entry-label]'), 'curve one')
    })
    // 条目 0 跟随 curve-a（Select 由 store 断言覆盖；这里直接写表单走完整请求）
    await act(async () => useChartBindStore.getState().patchLegendEntry(0, 0, { seriesNode: 'curve-a' }))
    await act(async () => useChartBindStore.getState().addLegendEntry(0))
    await act(async () => {
      const entries = document.querySelectorAll('[data-chart-legend-entry]')
      expect(entries).toHaveLength(2)
      change(input('[data-chart-legend-entry="1"] [data-chart-legend-entry-index]'), '1')
      change(input('[data-chart-legend-entry="1"] [data-chart-legend-entry-label]'), 'note only')
    })
    await act(async () => button('preview').click())
    const request = vi.mocked(chartBind).mock.calls[0]?.[0]
    expect(request).toMatchObject({ legend: [{
      id: 'leg1', node: 'legendbox',
      entries: [
        { index: 0, label: 'curve one', series_node: 'curve-a' },
        { index: 1, label: 'note only' },
      ],
    }] })
    expect(request && 'legend' in request && request.legend?.[0].rect).toEqual([0, 0, 0, 0])
  })

  it('restores the legend editor from a chart that already carries the contract', async () => {
    const restored = structuredClone(restoredChart)
    restored.binding.legend = [{
      id: 'leg1', node: 'legendbox', rect: [12, 8, 40, 20],
      entries: [{ index: 0, label: 'series A', series: 's1' }],
    }]
    vi.mocked(chartInspect).mockResolvedValue({ scene_digest: restored.model.scene_digest,
      w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }, { id: 'legendbox', tag: 'g', text: undefined }],
      truncated: false, restored_chart: restored })
    vi.mocked(chartBind).mockResolvedValue(restored)
    await act(async () => useChartBindStore.getState().openFor(panel))
    await act(async () => button('preview').click())
    expect(document.querySelector('[data-chart-legend="0"]')).not.toBeNull()
    expect(input('[data-chart-legend-node]').value).toBe('legendbox')
    expect(input('[data-chart-legend-entry-label]').value).toBe('series A')
    await act(async () => button('confirm').click())
    expect(currentPanel().chart).toEqual(restored)
    expect(currentPanel().chart?.binding.legend?.[0]?.entries[0]).toEqual({ index: 0, label: 'series A', series: 's1' })
  })
})

it('confirms a /2 preview by adopting the full frame in the same undoable transaction', async () => {
  const MM = 25.4 / 72
  // 面板原生尺寸 = 源 viewport（100×100 pt）的 mm，是采纳换算的基准
  useDocumentStore.getState().commit(literal('尺寸'), d => {
    const p = d.objects[0]
    if (p.type === 'panel') { p.nativeW = 100 * MM; p.nativeH = 100 * MM; p.w = 100 * MM; p.h = 100 * MM }
  })
  const frame = { version: 1 as const, source: 'computed-svg' as const,
    source_viewport_pt: [100, 100] as [number, number], rect_pt: [-8, -6, 116, 112] as [number, number, number, number], edit_basis: 'source-viewport-pt' as const }
  vi.mocked(chartInspect).mockResolvedValue({ scene_digest: restoredChart.model.scene_digest,
    w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }],
    truncated: false, restored_chart: restoredChart,
    restored_render: { render_profile: 'native-manifest/2' as const, overrides: [] } })
  // 真实响应把外框放在 manifest 里（ADR 0182 §2 第 3 点），顶层没有 render_frame
  vi.mocked(chartCompute).mockResolvedValue({ ...preview, manifest: { render_frame: frame } as never })
  const history = useDocumentStore.getState().past.length
  await act(async () => useChartBindStore.getState().openFor(panel))
  await act(async () => button('preview').click())
  await act(async () => button('confirm').click())
  const p = currentPanel()
  // model/binding 与显示框原点、原生尺寸、面板几何落在同一条历史里（ADR 0182 §2）
  expect(p.chart).toEqual(restoredChart)
  expect(p.chartFrame).toEqual({ version: 1, renderProfile: 'native-manifest/2', originPt: [-8, -6] })
  expect(p.nativeW).toBeCloseTo(116 * MM, 6)
  expect(p.nativeH).toBeCloseTo(112 * MM, 6)
  expect(p.w).toBeCloseTo(116 * MM, 6)
  expect(p.h).toBeCloseTo(112 * MM, 6)
  // 内容在页面上不动：外框居中长大，左上角按增量外移
  expect(p.x).toBeCloseTo(((100 - 116) * MM) / 2, 6)
  expect(p.y).toBeCloseTo(((100 - 112) * MM) / 2, 6)
  expect(useDocumentStore.getState().past.length).toBe(history + 1)
  await act(async () => useDocumentStore.getState().undo())
  const before = currentPanel()
  expect(before.chart).toBeUndefined()
  expect(before.chartFrame).toBeUndefined()
  expect(before.nativeW).toBeCloseTo(100 * MM, 6)
})

it('cancelling while the pre-upgrade checkpoint is pending never commits the chart', async () => {
  let settle!: () => void
  vi.mocked(takeProjectCheckpoint).mockImplementationOnce(() => new Promise((resolve) => {
    settle = () => resolve({ version: { id: 'v-late' } })
  }) as never)
  const history = useDocumentStore.getState().past.length
  await fillMinimal()
  await act(async () => button('preview').click())
  await act(async () => { button('confirm').click() })
  // 备份还在路上：用户取消（取消是对话框的唯一出口，close 会把 openSeq 推走）
  await act(async () => { useChartBindStore.getState().close() })
  await act(async () => { settle(); await Promise.resolve(); await Promise.resolve() })
  expect(currentPanel().chart).toBeUndefined()
  expect(useDocumentStore.getState().past.length).toBe(history)
})

it('requires fresh confirmation if a new preview replaces the one awaiting a checkpoint', async () => {
  let finishCheckpoint!: () => void
  vi.mocked(takeProjectCheckpoint).mockImplementationOnce(() => new Promise(resolve => {
    finishCheckpoint = () => resolve({ version: { id: 'v-delayed' } })
  }) as never)
  const history = useDocumentStore.getState().past.length
  await fillMinimal()
  await act(async () => button('preview').click())
  await act(async () => { button('confirm').click() })

  vi.mocked(chartBind).mockResolvedValueOnce(restoredChart)
  await act(async () => useChartBindStore.getState().patchForm({ datasetText: 'x,y\n1,2\n3,8' }))
  await act(async () => button('preview').click())
  expect(button('confirm').disabled).toBe(false)
  await act(async () => finishCheckpoint())

  expect(currentPanel().chart).toBeUndefined()
  expect(useDocumentStore.getState().past.length).toBe(history)
  await act(async () => button('confirm').click())
  expect(currentPanel().chart).toEqual(restoredChart)
  expect(useDocumentStore.getState().past.length).toBe(history + 1)
})

it('aborts the confirmation with zero document writes when the pre-upgrade backup fails', async () => {
  vi.mocked(takeProjectCheckpoint).mockRejectedValueOnce(new Error('timeline offline'))
  const history = useDocumentStore.getState().past.length
  await fillMinimal()
  await act(async () => button('preview').click())
  await act(async () => button('confirm').click())
  expect(currentPanel().chart).toBeUndefined()
  expect(useDocumentStore.getState().past.length).toBe(history)
  expect(document.querySelector('[data-chart-confirm-error]')).not.toBeNull()
  // 对话框还开着，用户可以重试
  expect(button('confirm')).not.toBeNull()
  expect(vi.mocked(takeProjectCheckpoint).mock.calls[0]?.[0]).toMatchObject({ auto: true, programName: true })
})

describe('axes read from the original chart', () => {
  const guessed = (axes: { x?: boolean, y?: boolean }) => ({
    scene_digest: chart.model.scene_digest, w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100],
    nodes: [{ id: 'curve-a', tag: 'path' }], truncated: false,
    axes_guess: { rect: [10, 10, 80, 80] as [number, number, number, number],
      ...(axes.x ? { x: { p1_user: 0.1, p1_value: 0, p2_user: 0.9, p2_value: 8, scale: 'linear' } } : {}),
      ...(axes.y ? { y: { p1_user: 0.1, p1_value: 0, p2_user: 0.9, p2_value: 50, scale: 'linear' } } : {}) },
  })
  const reopen = async (axes: { x?: boolean, y?: boolean }) => {
    vi.mocked(chartInspect).mockResolvedValue(guessed(axes))
    await act(async () => { useChartBindStore.getState().close(); useChartBindStore.getState().openFor(panel) })
    await vi.waitFor(() => expect(useChartBindStore.getState().busy).toBe(false))
  }
  const step3 = () => document.querySelector('[data-chart-step="3"]')!.getAttribute('data-chart-step-state')

  it('says the axes were read and keeps the tick quiet until the earlier steps are done', async () => {
    await reopen({ x: true, y: true })
    expect(document.querySelector('[data-chart-axes-read]')!.getAttribute('data-chart-axes-read')).toBe('all')
    expect(step3()).toBe('read')
    await fillMinimal()
    expect(step3()).toBe('done')
  })

  it('asks the user to fill the axes when only one of them was read', async () => {
    await reopen({ y: true })
    expect(document.querySelector('[data-chart-axes-read]')!.getAttribute('data-chart-axes-read')).toBe('one')
    expect(document.querySelector('[data-chart-axes-read]')!.textContent).toContain('X 轴请填')
    expect(step3()).toBe('todo')
  })
})

describe('数据表诊断显示正式文案，不露英文原文与码名', () => {
  it('已登记的 data_* 码按行列取文案', async () => {
    vi.mocked(chartTable).mockResolvedValueOnce({ columns: ['x', 'a'], rows: 2, issue: { code: 'data_not_numeric', detail: "column 'a': 'abc'", row: 3, col: 2, column: 'a' } })
    await act(async () => useChartBindStore.getState().patchForm({ datasetText: 'x,a\n0,1\n1,abc' }))
    const text = document.body.textContent ?? ''
    expect(text).toContain('第 3 行第 2 列')
    expect(text).not.toContain("column 'a'")
    expect(text).not.toContain('data_not_numeric')
  })

  it('未登记的诊断码走通用正式句，不显示后端原文', async () => {
    vi.mocked(chartTable).mockResolvedValueOnce({ columns: ['x'], rows: 1, issue: { code: 'data_from_the_future', detail: 'raw english detail' } })
    await act(async () => useChartBindStore.getState().patchForm({ datasetText: 'x\n1' }))
    const text = document.body.textContent ?? ''
    expect(text).toContain('数据或校准信息有误')
    expect(text).not.toContain('raw english detail')
    expect(text).not.toContain('data_from_the_future')
  })

  it('确认被 422 拒绝：bind_evidence_invalid + 诊断参数 → 按行列取文案；未知码 → 通用句', async () => {
    const coded = (body: Record<string, unknown>) => new ApiError('dataset has issues: [{...}]', 422, body)
    vi.mocked(chartBind).mockRejectedValueOnce(coded({ code: 'bind_evidence_invalid', error: 'dataset has issues: []', params: { issue_code: 'data_thousands_separator', row: 4, col: 2 } }))
    await fillMinimal()
    await act(async () => button('preview').click())
    expect(document.body.textContent).toContain('第 4 行第 2 列')
    expect(document.body.textContent).not.toContain('dataset has issues')
    vi.mocked(chartBind).mockRejectedValueOnce(coded({ code: 'bind_from_the_future', error: 'raw english detail' }))
    await act(async () => button('preview').click())
    expect(document.body.textContent).toContain('数据或校准信息有误')
    expect(document.body.textContent).not.toContain('bind_from_the_future')
  })
})

it('v3 包恢复（ADR 0240）：首次确认时导出时的呈现还给面板，与帧采纳同一条历史、裁剪不被帧适配挪动', async () => {
  const MM = 25.4 / 72
  // 重新打开的是导出的文件：100 × 100 pt 的计算图裁掉右 40%、转 90°（框 100 × 60 pt），按原大摆放
  useDocumentStore.getState().commit(literal('尺寸'), d => {
    const p = d.objects[0]
    if (p.type === 'panel') { p.x = 10; p.y = 20; p.nativeW = 100 * MM + 4; p.nativeH = 60 * MM + 2; p.w = 100 * MM + 4; p.h = 60 * MM + 2 }
  })
  const frame = { version: 1 as const, source: 'computed-svg' as const,
    source_viewport_pt: [100, 100] as [number, number], rect_pt: [0, 0, 100, 100] as [number, number, number, number], edit_basis: 'source-viewport-pt' as const }
  const crop = { x: 0, y: 0, w: 0.6, h: 1 }
  vi.mocked(chartInspect).mockResolvedValue({ scene_digest: restoredChart.model.scene_digest,
    w_pt: 100, h_pt: 100, view_box: [0, 0, 100, 100], nodes: [{ id: 'curve-a', tag: 'path' }],
    truncated: false, restored_chart: restoredChart,
    restored_render: { render_profile: 'native-manifest/2' as const, overrides: [] },
    restored_presentation: { frame_mm: [100 * MM, 100 * MM], crop, rotation: 90, flip_v: true, pad_mm: [2, 1, 2, 1] } })
  vi.mocked(chartCompute).mockResolvedValue({ ...preview, manifest: { render_frame: frame } as never })
  const history = useDocumentStore.getState().past.length
  await act(async () => useChartBindStore.getState().openFor(panel))
  await act(async () => button('preview').click())
  await act(async () => button('confirm').click())
  const p = currentPanel()
  expect(p.chart).toEqual(restoredChart)
  expect([p.crop, p.rotation, p.flipV]).toEqual([crop, 90, true])
  expect(p.nativeW).toBeCloseTo(100 * MM, 6)
  expect(p.nativeH).toBeCloseTo(100 * MM, 6)
  // 面板收回留白里面（文件按原大摆放：留白 2 / 1 mm），留白写回单图画布（Codex #2851 P1）
  expect(p.x).toBeCloseTo(12, 6)
  expect(p.y).toBeCloseTo(21, 6)
  expect(useDocumentStore.getState().doc.framePad).toEqual({ l: 2, t: 1, r: 2, b: 1 })
  expect(p.w).toBeCloseTo(100 * MM, 6)
  expect(p.h).toBeCloseTo(60 * MM, 6)
  expect(useDocumentStore.getState().past.length).toBe(history + 1)
})

it('工作表列信息是一张表：列名只写一次，属性只在表头写一次，没有的属性是一道短横', async () => {
  await act(async () => useChartBindStore.getState().patchForm({ depthHeaders: { A: { label: 'Time', unit: 's' }, B: { label: 'Yield', comment: 'run 1' } } }))
  const table = document.querySelector('[data-chart-header-table]')!
  expect(table.textContent).toBe(['长名称', '单位', '注释', 'A', '–', 'B', '–', 'run 1'].join(''))
  const input = (column: string, field: string) =>
    table.querySelector<HTMLInputElement>(`[data-chart-depth="${column}"][data-header-field="${field}"]`)
  expect(input('A', 'unit')!.getAttribute('aria-label')).toBe('A · 单位')
  expect(input('A', 'comment')).toBeNull()
  expect(input('B', 'comment')!.value).toBe('run 1')
})

// 走真的 chartApi（只换掉网络）：后端的 `error` 是英文原文，弹窗任何情况下都不许显示它
it.each([
  ['chart_source_mismatch', 'errors:backend.chart_source_mismatch'],
  ['svg_unsafe_element', 'errors:backend.svg_asset_unsupported'],
  ['svgir_gradient', 'errors:backend.svg_asset_unsupported'],
  ['svg_timeout', 'errors:backend.svg_resource_limit'],
  ['compose_node_missing', 'workspace:chartBind.dataFallback'],
  ['some_future_code', 'workspace:chartBind.dataFallback'],
  ['', 'workspace:chartBind.dataFallback'],
])('a refused scene read (%s) never shows the backend sentence', async (code, key) => {
  const actual = await vi.importActual<typeof import('@/lib/chartApi')>('@/lib/chartApi')
  vi.mocked(chartInspect).mockImplementation(actual.chartInspect)
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ code, error: 'raw backend sentence' }), { status: 422 })))
  try {
    await act(async () => { await useChartBindStore.getState().loadScene() })
    expect(document.body.textContent).toContain(t(key))
    expect(document.body.textContent).not.toContain('raw backend sentence')
  } finally {
    vi.unstubAllGlobals()
  }
})

it('a plain Error shows the general sentence, not its own message', async () => {
  vi.mocked(chartInspect).mockRejectedValue(new Error('raw internal sentence'))
  await act(async () => { await useChartBindStore.getState().loadScene() })
  expect(document.body.textContent).toContain(t('workspace:chartBind.dataFallback'))
  expect(document.body.textContent).not.toContain('raw internal sentence')
})

it('scrolls a new dialog error fully into view, every time, but not a table error', async () => {
  const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {})
  const revealed = () => scroll.mock.contexts.filter(el => (el as Element).classList.contains('text-danger-content'))
  vi.mocked(chartTable).mockRejectedValue(new Error('bad table'))
  await act(async () => useChartBindStore.getState().patchForm({ datasetText: 'x,a\n0,1' }))
  await act(async () => { await new Promise(r => setTimeout(r, 400)) })
  expect(document.body.textContent).toContain(t('workspace:chartBind.dataFallback'))
  expect(revealed()).toHaveLength(0)
  vi.mocked(chartInspect).mockRejectedValue(new Error('refused'))
  await act(async () => { await useChartBindStore.getState().loadScene() })
  expect(revealed()).toHaveLength(1)
  await act(async () => { await useChartBindStore.getState().loadScene() })
  expect(revealed()).toHaveLength(2)
  expect(scroll).toHaveBeenLastCalledWith({ block: 'nearest', behavior: 'instant' })
  scroll.mockRestore()
})
