// chartBindStore 状态机测试（SG10）：编排正确、判据不做第二份、错误透传。
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { chartBind, chartCompute, chartInspect } from '@/lib/chartApi'
import type { SceneInventory } from '@/lib/chartApi'
import type { PanelChartState, PanelObject, PanelOverride } from '@/types/document'
import { chartBindConfirmReady, useChartBindStore } from './chartBindStore'
import { DEFAULT_FORM, DEFAULT_SERIES, formFor } from './chartBindStore'
import { renderRequestIdentity } from './renderStore'
import { setCurrentProjectId } from '@/lib/session'

vi.mock('@/lib/chartApi', () => ({
  chartInspect: vi.fn(),
  chartBind: vi.fn(),
  chartCompute: vi.fn(),
}))

const SCENE = {
  scene_digest: 'd'.repeat(64),
  w_pt: 360,
  h_pt: 252,
  view_box: [0, 0, 360, 252],
  nodes: [{ id: 'figure_1', tag: 'g' }, { id: 'curve', tag: 'path' }],
  truncated: false,
}

const CHART = {
  model: {
    schema: 'tavotto.chart-model/1',
    rev: 1,
    axes: [],
    series: [],
    dataset: { columns: {} },
    scene_digest: 'd'.repeat(64),
    data_digest: 'e'.repeat(64),
    engine: { matplotlib: '3.11.2', numpy: '2.1.0', tavotto: '0.20.0' },
  },
  binding: { model_rev: 1, scene_digest: 'd'.repeat(64), entries: [] },
}

it('打开有附件的panel时inspect/compute保留同版完整引用，不改为原file计算', async () => {
  const p = panel()
  p.chart = structuredClone(CHART) as unknown as PanelChartState
  p.chartSource = { schema: 1, sourceId: p.fileId, bytesSha256: 'a'.repeat(64), sizeBytes: 100,
    sceneDigest: p.chart.model.scene_digest }
  const original = structuredClone(p.chartSource)
  vi.mocked(chartInspect).mockResolvedValue(SCENE)
  vi.mocked(chartCompute).mockResolvedValue({ svg: '<svg/>', facts: {} } as never)
  useChartBindStore.getState().openFor(p)
  await vi.waitFor(() => expect(useChartBindStore.getState().busy).toBe(false))
  expect(chartInspect).toHaveBeenCalledWith(p.fileId, original)
  p.chartSource.bytesSha256 = 'b'.repeat(64)
  await useChartBindStore.getState().confirmBinding()
  expect(chartCompute).toHaveBeenCalledWith(p.fileId, expect.anything(), {
    render_profile: 'native-manifest/1', overrides: [], chart_source: original,
  })
})

function panel(id = 'p1'): PanelObject {
  return {
    id,
    type: 'panel',
    x: 0,
    y: 0,
    w: 100,
    h: 80,
    fileId: `${id}.svg`,
    fileKind: 'svg',
    nativeW: 360,
    nativeH: 252,
    overrides: [],
  } as unknown as PanelObject
}

beforeEach(() => {
  setCurrentProjectId(null)
  vi.mocked(chartInspect).mockReset()
  vi.mocked(chartBind).mockReset()
  vi.mocked(chartCompute).mockReset()
  useChartBindStore.setState({
    open: false,
    panelId: null,
    file: null,
    openSeq: 0,
    step: 'scene',
    scene: null,
    draftSource: 'new',
    draftChart: null,
    draftRender: null,
    resultRender: null,
    documentContext: null,
    panelInputKey: null,
    form: DEFAULT_FORM,
    formRev: 0,
    result: null,
    previewSvg: null,
    previewOk: false,
    error: null,
    busy: false,
  })
})

it('late compute cannot clear a newer request or restore obsolete preview', async () => {
  const first = deferred<Awaited<ReturnType<typeof chartCompute>>>()
  const second = deferred<Awaited<ReturnType<typeof chartCompute>>>()
  vi.mocked(chartCompute).mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
  useChartBindStore.setState({ file: 'chart.svg', result: { ...CHART, formRev: 0 }, formRev: 0 })
  const old = useChartBindStore.getState().runPreview()
  const current = useChartBindStore.getState().runPreview()
  first.resolve({ svg: '<svg id="old"/>', facts: {}, scene_digest: '', render_revision: '', model_digest: '', binding_digest: '', engine: CHART.model.engine })
  await old
  expect(useChartBindStore.getState().busy).toBe(true)
  expect(useChartBindStore.getState().previewSvg).toBeNull()
  second.resolve({ svg: '<svg id="new"/>', facts: {}, scene_digest: '', render_revision: '', model_digest: '', binding_digest: '', engine: CHART.model.engine })
  await current
  expect(useChartBindStore.getState().previewSvg).toContain('new')
})

it('changing projects closes the wizard and discards an in-flight bind', async () => {
  const job = deferred<PanelChartState>()
  vi.mocked(chartBind).mockReturnValue(job.promise)
  useChartBindStore.setState({ open: true, file: 'chart.svg', scene: SCENE, projectId: null })
  const running = useChartBindStore.getState().confirmBinding()
  setCurrentProjectId('other-project')
  job.resolve(CHART)
  await running
  expect(useChartBindStore.getState().open).toBe(false)
  expect(useChartBindStore.getState().result).toBeNull()
  expect(chartCompute).not.toHaveBeenCalled()
})

it('a result dropped because the document changed still releases the busy state', async () => {
  const job = deferred<PanelChartState>()
  vi.mocked(chartBind).mockReturnValue(job.promise)
  useChartBindStore.setState({ open: true, file: 'chart.svg', scene: SCENE, projectId: null,
    documentContext: { documentId: 'doc-a', loadSeq: 1 } })
  const running = useChartBindStore.getState().confirmBinding()
  expect(useChartBindStore.getState().busy).toBe(true)
  // 期间换了文档：这次结果作废，但没有新请求来接管 busy
  useChartBindStore.setState({ documentContext: { documentId: 'doc-b', loadSeq: 99 } })
  job.resolve(CHART)
  await running
  expect(useChartBindStore.getState().result).toBeNull()
  expect(useChartBindStore.getState().busy).toBe(false)
})

it('shows backend failures as a readable sentence instead of a raw Error string', async () => {
  vi.mocked(chartBind).mockRejectedValue(Object.assign(new Error('boom'), { code: 'chart_model_invalid' }))
  useChartBindStore.setState({ open: true, file: 'chart.svg', scene: SCENE, projectId: null, documentContext: null })
  await useChartBindStore.getState().confirmBinding()
  expect(useChartBindStore.getState().error?.message).not.toMatch(/^Error: /)
})

describe('chartBindStore', () => {
  it('openFor loads the scene and lands on the data step', async () => {
    vi.mocked(chartInspect).mockResolvedValue(SCENE)
    await useChartBindStore.getState().openFor(panel())
    const s = useChartBindStore.getState()
    expect(s.open).toBe(true)
    expect(s.step).toBe('data')
    expect(s.scene?.scene_digest).toBe(SCENE.scene_digest)
    expect(s.form.series[0].node).toBe('curve') // 候选识别只辅助：预填第一个图形节点
    expect(s.form.rect).toEqual([0, 0, 360, 252])
  })

  it('a fresh chart takes the plot area and tick values read from the original', async () => {
    const x = { p1_user: 0.05, p1_value: 0, p2_user: 0.95, p2_value: 10, scale: 'linear' }
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, axes_guess: { rect: [51, 26, 297, 183], x } })
    useChartBindStore.getState().openFor(panel())
    await vi.waitFor(() => expect(useChartBindStore.getState().busy).toBe(false))
    const s = useChartBindStore.getState()
    expect(s.form.rect).toEqual([51, 26, 297, 183])
    expect(s.form.x).toEqual(x)
    expect(s.form.y.p2_value).toBe(100) // y 没读出来：保持默认，等用户填
    expect(s.axesGuessed).toEqual({ x: true, y: false })
  })

  it('never lets a guess overwrite the axes of a chart the panel already has', async () => {
    const p = panel()
    p.chart = structuredClone(CHART) as unknown as PanelChartState
    p.chart.model.axes = [{ id: 'ax1', rect: [20, 30, 200, 150], xlim: [1, 9], ylim: [2, 8],
      xscale: 'linear', yscale: 'linear', invert_x: false, invert_y: false }] as never
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, axes_guess: { rect: [1, 2, 3, 4],
      x: { p1_user: 0, p1_value: 5, p2_user: 1, p2_value: 6, scale: 'linear' } } })
    useChartBindStore.getState().openFor(p)
    await vi.waitFor(() => expect(useChartBindStore.getState().busy).toBe(false))
    const s = useChartBindStore.getState()
    expect(s.form.rect).toEqual([20, 30, 200, 150])
    expect(s.form.x.p1_value).toBe(1)
    expect(s.axesGuessed).toEqual({ x: false, y: false })
  })

  it('inspect failure surfaces the stable code and stays open', async () => {
    vi.mocked(chartInspect).mockRejectedValue(
      Object.assign(new Error('nope'), { code: 'svg_dtd_forbidden' }),
    )
    await useChartBindStore.getState().openFor(panel())
    const s = useChartBindStore.getState()
    expect(s.error?.code).toBe('svg_dtd_forbidden')
    expect(s.step).toBe('scene')
  })

  it('openFor ignores non-svg panels', async () => {
    const raster = { ...panel(), fileKind: 'raster' } as unknown as PanelObject
    await useChartBindStore.getState().openFor(raster)
    expect(useChartBindStore.getState().open).toBe(false)
    expect(chartInspect).not.toHaveBeenCalled()
  })

  it('confirmBinding posts the form and fetches a preview', async () => {
    vi.mocked(chartBind).mockResolvedValue(CHART)
    vi.mocked(chartCompute).mockResolvedValue({
      svg: '<svg/>',
      facts: {},
      scene_digest: CHART.model.scene_digest,
      render_revision: 'rev-1',
      model_digest: 'md',
      binding_digest: 'bd',
      engine: { matplotlib: '3.11.2', numpy: '2.1.0', tavotto: '0.20.0' },
    })
    const store = useChartBindStore.getState()
    useChartBindStore.setState({
      file: 'chart.svg',
      scene: SCENE,
      form: {
        ...store.form,
        series: [{ ...store.form.series[0], node: 'curve', xCol: 'x', yCol: 'y' }],
      },
    })
    await useChartBindStore.getState().confirmBinding()
    const s = useChartBindStore.getState()
    expect(s.step).toBe('confirm')
    expect(s.result).toEqual({ ...CHART, formRev: expect.any(Number) })
    expect(s.previewSvg).toBe('<svg/>')
    // 证据按表单透传（判据在后端，这里只看形状）
    const bindCall = vi.mocked(chartBind).mock.calls[0]?.[0]
    expect(bindCall && 'x' in bindCall && bindCall.x?.scale).toBe('linear')
    // ADR 0182 §1：绑定请求必须带上校准时那次的场景摘要
    expect(bindCall?.scene_digest).toBe(SCENE.scene_digest)
  })

  it('bind errors keep the wizard open with the code', async () => {
    vi.mocked(chartBind).mockRejectedValue(
      Object.assign(new Error('bad data'), { code: 'bind_evidence_invalid' }),
    )
    useChartBindStore.setState({ file: 'chart.svg', scene: SCENE })
    await useChartBindStore.getState().confirmBinding()
    const s = useChartBindStore.getState()
    expect(s.step).not.toBe('confirm')
    expect(s.error?.code).toBe('bind_evidence_invalid')
  })

  it('chart_source_changed re-inspects so the user recalibrates against the fresh scene', async () => {
    vi.mocked(chartBind).mockRejectedValue(
      Object.assign(new Error('source moved'), { code: 'chart_source_changed' }),
    )
    vi.mocked(chartInspect).mockResolvedValue(SCENE)
    useChartBindStore.setState({ open: true, file: 'chart.svg', scene: SCENE })
    await useChartBindStore.getState().confirmBinding()
    // 自动重查（ADR 0182 §1：重新检查并校准）——场景换新、步骤回到 data，失败码在重查落定后回填
    await vi.waitFor(() => expect(useChartBindStore.getState().busy).toBe(false))
    const s = useChartBindStore.getState()
    expect(s.error?.code).toBe('chart_source_changed')
    expect(chartInspect).toHaveBeenCalledTimes(1)
    expect(s.step).toBe('data')
    expect(s.scene?.scene_digest).toBe(SCENE.scene_digest)
  })

  it('confirm readiness mirrors required fields without judging data', () => {
    const base = useChartBindStore.getState()
    expect(chartBindConfirmReady({ ...base, file: null })).toBe(false)
    // 无成功预览：即使有 result 也没有提交资格（F3）
    expect(
      chartBindConfirmReady({
        ...base,
        file: 'chart.svg',
        form: { ...base.form, series: [{ ...base.form.series[0], node: 'curve', xCol: 'x', yCol: 'y' }] },
        result: { ...staleChart, formRev: base.formRev } as never,
        previewSvg: null,
        previewOk: false,
      }),
    ).toBe(false)
    expect(
      chartBindConfirmReady({
        ...base,
        file: 'chart.svg',
        form: { ...base.form, series: [{ ...base.form.series[0], node: 'curve', xCol: 'x', yCol: 'y' }] },
        result: { ...staleChart, formRev: base.formRev } as never,
        previewSvg: '<svg/>',
        previewOk: true,
      }),
    ).toBe(true)
    expect(
      chartBindConfirmReady({
        ...base,
        file: 'chart.svg',
        form: {
          ...base.form,
          series: [{ ...base.form.series[0], kind: 'image' }],
          gridText: '',
        },
      }),
    ).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// NEXT_PHASE R00：F1–F3 状态缺陷回归（当前实现 xfail；R04 修复后摘标记）
// ---------------------------------------------------------------------------

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((r, j) => {
    resolve = r
    reject = j
  })
  return { promise, resolve, reject }
}

const staleChart = {
  model: { rev: 1, scene_digest: 'old-scene', data_digest: 'old-data' },
  binding: { model_rev: 1 },
  formRev: 0,
} as PanelChartState & { formRev: number }

function restorableChart(): PanelChartState {
  return {
    model: {
      ...CHART.model,
      axes: [{ id: 'ax1', rect: [20, 30, 200, 150], xlim: [1, 100], ylim: [2, 200],
        xscale: 'log', yscale: 'linear', invert_x: true, invert_y: false }],
      series: [
        { id: 's1', axes: 'ax1', node: 'curve', kind: 'errorbar', x: 'time', y: 'value', yerr: 'error',
          style: { color: '#248acf', linewidth: 2, label: 'sample' } },
        { id: 's2', axes: 'ax1', node: 'heatmap', kind: 'image', x: '-', y: '-', grid: 'grid',
          cbar_node: 'colorbar', style: { cmap: 'viridis', vmin: 0, vmax: 4 } },
      ],
      dataset: { columns: { time: [1, 10], value: [2, 20], error: [0.1, 0.2] },
        grids: { grid: { values: [[1, 2], [3, 4]] } } },
    },
    binding: { ...CHART.binding, entries: [
      { object: 'series:s1', node: 'curve' },
      { object: 'series:s2', node: 'heatmap' },
      { object: 'axes:ax1', node: 'axis-x' },
      { object: 'axes:ax1', node: 'axis-y' },
      { object: 'axes:ax1', node: 'colorbar' },
    ] },
  }
}

const nativeEdits: PanelOverride[] = [
  { gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000', identity: 'owned-line' },
  { gid: 'axes_0', prop: 'xlim', value: [1, 100] },
  { gid: 'axes_0.lines_0', prop: 'color', value: '#0000ff', identity: 'owned-line' },
]
const nativeRender = () => ({ render_profile: 'native-manifest/1' as const, overrides: structuredClone(nativeEdits) })
const computed = () => ({ svg: '<svg/>', facts: {}, scene_digest: '', render_revision: '', model_digest: '', binding_digest: '', engine: CHART.model.engine })

describe('v2 full edit recovery', () => {
  it('keeps the exact ordered edits as a draft, then previews and retains the same native result state', async () => {
    const restored = restorableChart(), render = nativeRender()
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored, restored_render: render })
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    expect(useChartBindStore.getState().draftRender).toEqual(render)
    expect(chartCompute).not.toHaveBeenCalled()
    expect(chartBindConfirmReady(useChartBindStore.getState())).toBe(false)
    await useChartBindStore.getState().confirmBinding()
    expect(chartBind).not.toHaveBeenCalled()
    expect(chartCompute).toHaveBeenCalledWith('p1.svg', expect.objectContaining(restored), render)
    expect(useChartBindStore.getState().resultRender).toEqual(render)
    expect(chartBindConfirmReady(useChartBindStore.getState())).toBe(true)
    expect(render.overrides).toEqual(nativeEdits)
  })

  it('/2 preview keeps the paired frame authority keyed to the post-confirm panel shape', async () => {
    const restored = restorableChart()
    const edits = [{ gid: 'g', prop: 'loc_frac', value: [0.5, 0.5] }] as PanelOverride[]
    const frame = { version: 1 as const, source: 'computed-svg' as const,
      source_viewport_pt: [100, 100] as [number, number], rect_pt: [-8, -6, 116, 112] as [number, number, number, number], edit_basis: 'source-viewport-pt' as const }
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored,
      restored_render: { render_profile: 'native-manifest/2' as const, overrides: structuredClone(edits) } })
    vi.mocked(chartCompute).mockResolvedValue({ ...computed(), render_revision: 'rev-2', manifest: { render_frame: frame } as never })
    useChartBindStore.getState().openFor(panel())
    await vi.waitFor(() => expect(useChartBindStore.getState().scene).not.toBeNull())
    await useChartBindStore.getState().confirmBinding()
    const s = useChartBindStore.getState()
    // 身份串按「确认后的面板」取：落盘的 model+binding（无 formRev 临时键）+ /2 profile
    expect(s.resultFrame).toEqual({
      frame,
      renderRevision: 'rev-2',
      inputIdentity: renderRequestIdentity(edits, { model: restored.model, binding: restored.binding },
        undefined, undefined, 'native-manifest/2'),
    })
    // 表单一动，预览与配对帧一起作废
    useChartBindStore.getState().patchForm({ datasetText: 'x\n1' })
    expect(useChartBindStore.getState().resultFrame).toBeNull()
  })

  it.each([
    { overrides: [{ gid: 'axes_0.lines_0', prop: 'linewidth', value: 7 }] as PanelOverride[] },
    { overrides: [] as PanelOverride[] },
  ])('prefers the current panel model and all current ordered edits (%j) over an older embedded package', async ({ overrides }) => {
    const existing = restorableChart()
    existing.model.dataset.columns.value = [99, 100]
    const currentPanel = { ...panel(), chart: existing, overrides: structuredClone(overrides) }
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restorableChart(), restored_render: nativeRender() })
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.getState().openFor(currentPanel)
    await Promise.resolve()
    await useChartBindStore.getState().confirmBinding()
    expect(chartCompute).toHaveBeenCalledWith('p1.svg', expect.objectContaining(existing), {
      render_profile: 'native-manifest/1', overrides,
    })
    expect(useChartBindStore.getState().resultRender?.overrides).toEqual(overrides)
  })

  it('freezes panel edits when opening and does not let later caller mutation change the preview', async () => {
    const p = { ...panel(), chart: restorableChart(), overrides: structuredClone(nativeEdits) }
    vi.mocked(chartInspect).mockResolvedValue(SCENE)
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.getState().openFor(p)
    p.overrides[0].value = '#00ff00'
    await Promise.resolve()
    await useChartBindStore.getState().confirmBinding()
    expect(vi.mocked(chartCompute).mock.calls[0]?.[2]?.overrides).toEqual(nativeEdits)
  })

  it('sends the original chart as backend ownership evidence after form changes, retaining all edits', async () => {
    const restored = restorableChart()
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored, restored_render: nativeRender() })
    vi.mocked(chartCompute).mockResolvedValue(computed())
    vi.mocked(chartBind).mockResolvedValue(CHART)
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    useChartBindStore.getState().patchForm({ datasetText: 'time\tvalue\terror\n1\t9\t1\n10\t90\t2' })
    await useChartBindStore.getState().confirmBinding()
    expect(chartCompute).toHaveBeenCalledWith('p1.svg', expect.objectContaining(CHART), {
      ...nativeRender(), previous_chart: restored,
    })
    expect(useChartBindStore.getState().resultRender?.overrides).toEqual(nativeEdits)
  })

  it('keeps edits and draft when the backend refuses ownership migration, without granting confirmation', async () => {
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restorableChart(), restored_render: nativeRender() })
    vi.mocked(chartBind).mockResolvedValue(CHART)
    vi.mocked(chartCompute).mockRejectedValue(Object.assign(new Error('chart_binding_stale'), { code: 'chart_binding_stale' }))
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    useChartBindStore.getState().patchSeries(0, { node: 'another-node' })
    await useChartBindStore.getState().confirmBinding()
    expect(useChartBindStore.getState().draftRender?.overrides).toEqual(nativeEdits)
    expect(useChartBindStore.getState().form.series[0].node).toBe('another-node')
    expect(useChartBindStore.getState().error?.code).toBe('chart_binding_stale')
    expect(chartBindConfirmReady(useChartBindStore.getState())).toBe(false)
  })

  it('explicitly sends null prior science for existing edits on an unmodeled ordinary SVG', async () => {
    vi.mocked(chartInspect).mockResolvedValue(SCENE)
    vi.mocked(chartBind).mockResolvedValue(CHART)
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.getState().openFor({ ...panel(), overrides: structuredClone(nativeEdits) })
    await Promise.resolve()
    await useChartBindStore.getState().confirmBinding()
    expect(vi.mocked(chartCompute).mock.calls[0]?.[2]).toEqual({ ...nativeRender(), previous_chart: null })
  })

  it('late v2 preview after closing cannot revive result or restore edits', async () => {
    const pending = deferred<ReturnType<typeof computed>>()
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restorableChart(), restored_render: nativeRender() })
    vi.mocked(chartCompute).mockReturnValue(pending.promise)
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    const preview = useChartBindStore.getState().confirmBinding()
    useChartBindStore.getState().close()
    pending.resolve(computed())
    await preview
    expect(useChartBindStore.getState().draftRender).toBeNull()
    expect(useChartBindStore.getState().resultRender).toBeNull()
    expect(chartBindConfirmReady(useChartBindStore.getState())).toBe(false)
  })
})

describe('self-contained SVG recovery draft', () => {
  it('fills data, calibration, series styles and grid without granting confirmation', async () => {
    const restored = restorableChart()
    const before = structuredClone(restored)
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored })
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    const s = useChartBindStore.getState()
    expect(s.draftSource).toBe('svg')
    expect(s.form.rect).toEqual([20, 30, 200, 150])
    expect(s.form.x).toEqual({ p1_user: 0, p1_value: 100, p2_user: 1, p2_value: 1, scale: 'log' })
    expect(s.form.y).toEqual({ p1_user: 0, p1_value: 2, p2_user: 1, p2_value: 200, scale: 'linear' })
    expect(s.form.datasetText).toBe('time\tvalue\terror\n1\t2\t0.1\n10\t20\t0.2')
    expect(s.form.series).toEqual([
      expect.objectContaining({ node: 'curve', kind: 'errorbar', yerrCol: 'error', style: restored.model.series[0].style }),
      expect.objectContaining({ node: 'heatmap', kind: 'image', cbarNode: 'colorbar', style: restored.model.series[1].style }),
    ])
    expect(s.form.axesNodes).toEqual(['axis-x', 'axis-y'])
    expect(s.form.gridText).toBe('1\t2\n3\t4')
    expect(s.result).toBeNull()
    expect(chartBindConfirmReady(s)).toBe(false)
    expect(chartBind).not.toHaveBeenCalled()
    expect(chartCompute).not.toHaveBeenCalled()
    expect(restored).toEqual(before)
  })

  it('keeps this panel edits instead of replacing them with the embedded older chart', async () => {
    const existing = restorableChart()
    existing.model.axes[0].xlim = [10, 1000]
    existing.model.dataset.columns.value = [50, 100]
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restorableChart() })
    useChartBindStore.getState().openFor({ ...panel(), chart: existing })
    await Promise.resolve()
    const s = useChartBindStore.getState()
    expect(s.draftSource).toBe('panel')
    expect(s.form.x.p1_value).toBe(1000)
    expect(s.form.datasetText).toContain('1\t50\t0.1')
  })

  it('keeps the existing report and plot binding when editing one observation', async () => {
    const restored = restorableChart()
    restored.model.tables = [{ id: 'stats', node: 'report', rect: [0, 0, 100, 60], widths: [1, 1],
      columns: ['label', 'fit'], facecolor: '#ffffff' }]
    restored.binding.entries.push({ object: 'table:stats', node: 'report' })
    Object.assign(restored.model.dataset.columns, { label: ['Peak', 'R2'], fit: ['1.2 ± 0.3', 0.99] })
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored })
    vi.mocked(chartBind).mockResolvedValue(restored)
    vi.mocked(chartCompute).mockResolvedValue(computed())
    const store = useChartBindStore
    store.getState().openFor(panel())
    await Promise.resolve()
    const next = store.getState().form.datasetText.replace('1\t2\t', '1\t8\t')
    expect(next).toContain('1\t8\t')
    store.getState().patchForm({ datasetText: next })
    await store.getState().confirmBinding()
    expect(chartBind).toHaveBeenCalledWith(expect.objectContaining({
      existing_chart: restored, dataset_text: next,
    }))
  })

  it('previews a recovered model intact and edits the selected grid by its existing identity', async () => {
    const restored = restorableChart()
    const imageSpec = { extent: [0, 2, 0, 2] as [number, number, number, number],
      levels: [0, 1, 4], colors: ['#112233', '#AACCEE'],
      colorbar_rect: [250, 10, 12, 160] as [number, number, number, number], colorbar_title: 'Counts' }
    restored.model.series[1].style = {}
    restored.model.series[1].image_spec = imageSpec
    restored.model.axes[0].xlabel = 'preserved axis label'
    restored.model.dataset.grids!.unused = { values: [[8, 9]] }
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored })
    vi.mocked(chartCompute).mockResolvedValue({ svg: '<svg/>', facts: {}, scene_digest: '', render_revision: '', model_digest: '', binding_digest: '', engine: CHART.model.engine })
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    await useChartBindStore.getState().confirmBinding()
    expect(chartBind).not.toHaveBeenCalled()
    expect(chartCompute).toHaveBeenCalledWith('p1.svg', expect.objectContaining(restored))
    expect(chartBindConfirmReady(useChartBindStore.getState())).toBe(true)
    expect(useChartBindStore.getState().result?.model.dataset.grids?.unused).toEqual({ values: [[8, 9]] })
    useChartBindStore.getState().patchForm({ gridText: '4\t3\n2\t1' })
    vi.mocked(chartBind).mockResolvedValue(CHART)
    await useChartBindStore.getState().confirmBinding()
    expect(chartBind).toHaveBeenCalledWith(expect.objectContaining({
      existing_chart: restored, grid_id: 'grid', grid_text: '4\t3\n2\t1',
    }))
  })

  it('retains delimiters, quotes and line breaks in restored table cells', async () => {
    const restored = restorableChart()
    const categories = ['A\tB', 'C\n"D"']
    restored.model.dataset.columns.category = categories
    restored.model.axes[0].kind = 'categorical'
    restored.model.axes[0].categories = categories
    restored.model.series[0].x = 'category'
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restored })
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    const s = useChartBindStore.getState()
    expect(s.form.xKind).toBe('categorical')
    expect(s.form.categoriesCol).toBe('category')
    expect(s.form.datasetText).toContain('"A\tB"')
    expect(s.form.datasetText).toContain('"C\n""D"""')
    expect(restored.model.dataset.columns).toHaveProperty('category', categories)
  })

  it('does not overwrite changed recovery drafts when the scene is loaded again', async () => {
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, restored_chart: restorableChart() })
    useChartBindStore.getState().openFor(panel())
    await Promise.resolve()
    useChartBindStore.getState().patchForm({ datasetText: 'time\tvalue\n1\t99' })
    await useChartBindStore.getState().loadScene()
    expect(useChartBindStore.getState().form.datasetText).toBe('time\tvalue\n1\t99')
    expect(useChartBindStore.getState().draftSource).toBe('svg')
  })

  it('late embedded data from another panel cannot mark the active ordinary SVG as recovered', async () => {
    const first = deferred<SceneInventory>()
    vi.mocked(chartInspect).mockReturnValueOnce(first.promise).mockResolvedValueOnce(SCENE)
    useChartBindStore.getState().openFor(panel('old'))
    useChartBindStore.getState().openFor(panel('current'))
    await Promise.resolve()
    first.resolve({ ...SCENE, restored_chart: restorableChart() })
    await Promise.resolve()
    const s = useChartBindStore.getState()
    expect(s.file).toBe('current.svg')
    expect(s.draftSource).toBe('new')
    expect(s.form.datasetText).toBe('')
  })

  it('project changes invalidate pending restoration without opening or confirming it', async () => {
    const pending = deferred<SceneInventory>()
    vi.mocked(chartInspect).mockReturnValueOnce(pending.promise)
    useChartBindStore.getState().openFor(panel())
    setCurrentProjectId('different-project')
    pending.resolve({ ...SCENE, restored_chart: restorableChart() })
    await Promise.resolve()
    const s = useChartBindStore.getState()
    expect(s.open).toBe(false)
    expect(s.scene).toBeNull()
    expect(s.draftSource).toBe('new')
    expect(s.result).toBeNull()
  })

  it('sends categorical column evidence without conflicting numeric x calibration', async () => {
    vi.mocked(chartBind).mockImplementation(async request => {
      // 与后端 categorical 合同相同：类别位置由数据列决定，不能同时给 numeric x。
      expect(request).not.toHaveProperty('x')
      expect(request).toMatchObject({ x_kind: 'categorical', categories_col: 'category' })
      return CHART
    })
    vi.mocked(chartCompute).mockResolvedValue({ svg: '<svg/>', facts: {}, scene_digest: '', render_revision: '', model_digest: '', binding_digest: '', engine: CHART.model.engine })
    useChartBindStore.setState({ file: 'category.svg', scene: SCENE })
    useChartBindStore.getState().patchForm({ xKind: 'categorical', categoriesCol: 'category',
      datasetText: 'category\tvalue\nA\t1\nB\t2', series: [{ node: 'bars', kind: 'bar', xCol: 'category', yCol: 'value' }] })
    await useChartBindStore.getState().confirmBinding()
    expect(chartBind).toHaveBeenCalledOnce()
    expect(chartCompute).toHaveBeenCalledOnce()
    expect(chartBindConfirmReady(useChartBindStore.getState())).toBe(true)
  })
})

describe('chart bind state safety (F1-F3)', () => {
  it('F1: keeps B inventory when A inspect resolves after opening B', async () => {
    const a = deferred<SceneInventory>()
    const b = deferred<SceneInventory>()
    vi.mocked(chartInspect).mockReturnValueOnce(a.promise).mockReturnValueOnce(b.promise)
    useChartBindStore.getState().openFor(panel('A'))
    useChartBindStore.getState().openFor(panel('B'))
    b.resolve({ ...SCENE, scene_digest: 'B' })
    await Promise.resolve()
    a.resolve({ ...SCENE, scene_digest: 'A' })
    await Promise.resolve()
    const s = useChartBindStore.getState()
    expect(s.file).toBe('B.svg')
    expect(s.scene?.scene_digest).toBe('B')
  })

  it('keeps the newer calibration when an obsolete bind reports a source change', async () => {
    const request = deferred<PanelChartState>()
    vi.mocked(chartBind).mockReturnValueOnce(request.promise)
    vi.mocked(chartInspect).mockResolvedValue(SCENE)
    useChartBindStore.getState().openFor(panel('A'))
    await vi.waitFor(() => expect(useChartBindStore.getState().scene).toEqual(SCENE))
    const binding = useChartBindStore.getState().confirmBinding()
    expect(chartBind).toHaveBeenCalledTimes(1)

    const rect: [number, number, number, number] = [5, 10, 30, 40]
    useChartBindStore.getState().patchForm({ rect })
    request.reject(Object.assign(new Error('old source changed'), { code: 'chart_source_changed' }))
    await binding

    expect(useChartBindStore.getState().form.rect).toEqual(rect)
    expect(useChartBindStore.getState().error).toBeNull()
    expect(chartInspect).toHaveBeenCalledTimes(1)
  })

  it('F2: invalidates confirmed result and preview when the data form changes', () => {
    useChartBindStore.setState({
      file: 'A.svg',
      step: 'confirm',
      result: staleChart,
      previewSvg: '<svg id="old"/>',
      form: {
        ...DEFAULT_FORM,
        series: [{ ...DEFAULT_SERIES, node: 'curve', xCol: 'x', yCol: 'y' }],
        datasetText: 'x,y\n1,2',
      },
    })
    useChartBindStore.getState().patchForm({ datasetText: 'x,y\n1,999' })
    const s = useChartBindStore.getState()
    expect(s.result).toBeNull()
    expect(s.previewSvg).toBeNull()
  })

  it('F3: does not permit final confirmation after replacement preview fails', async () => {
    useChartBindStore.setState({
      file: 'A.svg',
      step: 'confirm',
      result: { ...staleChart, formRev: useChartBindStore.getState().formRev },
      previewSvg: '<svg id="old"/>',
      form: {
        ...DEFAULT_FORM,
        series: [{ ...DEFAULT_SERIES, node: 'curve', xCol: 'x', yCol: 'y' }],
      },
    })
    vi.mocked(chartCompute).mockRejectedValue(
      Object.assign(new Error('wrong source'), { code: 'chart_source_mismatch' }),
    )
    await useChartBindStore.getState().runPreview()
    const s = useChartBindStore.getState()
    expect(chartBindConfirmReady(s)).toBe(false)
    expect(s.previewSvg).toBeNull()
    expect(s.previewOk).toBe(false)
    expect(s.error?.code).toBe('chart_source_mismatch')
  })
})

describe('N4 legend contract draft', () => {
  const legendChart = (): PanelChartState => {
    const chart = restorableChart()
    chart.binding.legend = [{
      id: 'leg1', node: 'legendbox', rect: [300, 40, 60, 40],
      entries: [
        { index: 0, label: 'curve one', series: 's1' },
        { index: 1, label: 'note only' },
      ],
    }]
    return chart
  }

  it('formFor restores the legend with series ids translated back to nodes and excludes the legend node from axesNodes', () => {
    const chart = legendChart()
    chart.binding.entries = [...chart.binding.entries, { object: 'axes:ax1', node: 'legendbox' }]
    useChartBindStore.setState({ form: formFor(chart) })
    const f = useChartBindStore.getState().form
    expect(f.legend).toEqual([{
      id: 'leg1', node: 'legendbox', rect: [300, 40, 60, 40],
      entries: [
        { index: 0, label: 'curve one', seriesNode: 'curve' },
        { index: 1, label: 'note only', seriesNode: '' },
      ],
    }])
    // 图例区域节点不再算轴区域（对齐 colorbar 排除的先例）
    expect(f.axesNodes).toEqual(['axis-x', 'axis-y'])
    expect(f.axesNodes).not.toContain('legendbox')
  })

  it('combines projected titles, ticks and legend references into one editable worksheet header', () => {
    const chart = legendChart()
    const link = { column: 'y', fallback: 'B', include_unit: true, prefer_comment: false }
    const axis = chart.model.axes[0]
    axis.spatial_titles = [{ axis: 'y', sides: [0, 1], text: 'B', fontsize: 12, rotation: 90, visible: false,
      offset_em: [0, 0], tick_gap: 5, worksheet_label: link }]
    axis.row_tick_labels = { x: ['literal', { ...link, include_unit: false }, { ...link, column: 'x', include_unit: false }] }
    chart.binding.legend![0].entries[0].worksheet_label = { column: 'y', include_unit: false, prefer_comment: true }
    chart.model.column_metadata = { y: { label: 'Mass', unit: 'kg' } }
    expect(formFor(chart).depthHeaders).toEqual({ x: { label: '' }, y: { label: 'Mass', unit: 'kg', comment: '' } })
  })

  it('restores the worksheet caption separately from the legend sample and its fallback', () => {
    const chart = legendChart()
    chart.model.column_metadata = { y: { label: 'Long name', comment: 'Sensor 1\r\nNotes', unit: 'mV' } }
    const entry = chart.binding.legend![0].entries[0]
    entry.label = 'Y'
    entry.worksheet_label = { column: 'y', include_unit: false, prefer_comment: true }
    const form = formFor(chart)
    expect(form.legend[0].entries[0]).toEqual({ index: 0, label: 'Sensor 1', seriesNode: 'curve' })
    expect(form.depthHeaders).toEqual({ y: { comment: 'Sensor 1\r\nNotes' } })
    delete chart.model.column_metadata.y.comment
    expect(formFor(chart).legend[0].entries[0].label).toBe('Long name')
    expect(formFor(chart).depthHeaders).toEqual({ y: { comment: '' } })
    entry.worksheet_label.prefer_comment = false
    expect(formFor(chart).depthHeaders).toEqual({ y: { label: 'Long name' } })
  })

  it('confirmBinding omits the legend key when the form has none (request identity unchanged)', async () => {
    vi.mocked(chartBind).mockResolvedValue(CHART)
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.setState({
      file: 'chart.svg',
      scene: SCENE,
      form: {
        ...DEFAULT_FORM,
        series: [{ ...DEFAULT_SERIES, node: 'curve', xCol: 'x', yCol: 'y' }],
        datasetText: 'x,y\n1,2',
      },
    })
    await useChartBindStore.getState().confirmBinding()
    expect(vi.mocked(chartBind).mock.calls[0]?.[0]).not.toHaveProperty('legend')
  })

  it('confirmBinding sends legend entries with series_node when the form has a legend', async () => {
    vi.mocked(chartBind).mockResolvedValue(CHART)
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.setState({
      file: 'chart.svg',
      scene: SCENE,
      form: {
        ...DEFAULT_FORM,
        series: [{ ...DEFAULT_SERIES, node: 'curve', xCol: 'x', yCol: 'y' }],
        datasetText: 'x,y\n1,2',
        legend: [{
          id: 'leg1', node: 'legendbox', rect: [300, 40, 60, 40],
          entries: [
            { index: 0, label: 'curve one', seriesNode: 'curve' },
            { index: 1, label: 'note only', seriesNode: '' },
          ],
        }],
      },
    })
    await useChartBindStore.getState().confirmBinding()
    expect(vi.mocked(chartBind).mock.calls[0]?.[0]).toMatchObject({
      legend: [{
        id: 'leg1', node: 'legendbox', rect: [300, 40, 60, 40],
        entries: [
          { index: 0, label: 'curve one', series_node: 'curve' },
          { index: 1, label: 'note only' },
        ],
      }],
    })
  })

  it('a first-time legend preview explicitly requests native-manifest/2', async () => {
    vi.mocked(chartBind).mockResolvedValue(CHART)
    vi.mocked(chartCompute).mockResolvedValue(computed())
    useChartBindStore.setState({
      file: 'chart.svg',
      scene: SCENE,
      form: {
        ...DEFAULT_FORM,
        series: [{ ...DEFAULT_SERIES, node: 'curve', xCol: 'x', yCol: 'y' }],
        datasetText: 'x,y\n1,2',
        legend: [{
          id: 'leg1', node: 'legendbox', rect: [0, 0, 10, 10],
          entries: [{ index: 0, label: 'A', seriesNode: '' }],
        }],
      },
    })
    await useChartBindStore.getState().confirmBinding()
    // 缺省 profile 会落 legacy 脚手架，组合端按 N4 合同拒掉图例归属；首次绑图例也得显式要 /2
    expect(chartCompute).toHaveBeenCalledWith('chart.svg', expect.anything(),
      expect.objectContaining({ render_profile: 'native-manifest/2' }))
  })

  it('a source change discards the old calibration before re-inspecting', async () => {
    vi.mocked(chartBind).mockRejectedValueOnce(Object.assign(new Error('source changed'), { code: 'chart_source_changed' }))
    vi.mocked(chartInspect).mockResolvedValue({ ...SCENE, scene_digest: 'n'.repeat(64) })
    useChartBindStore.setState({
      open: true,
      file: 'chart.svg',
      scene: SCENE,
      formRev: 3,
      form: {
        ...DEFAULT_FORM,
        rect: [10, 20, 30, 40],
        axesNodes: ['axis-1'],
        datasetText: 'x,y\n1,2',
        series: [{ ...DEFAULT_SERIES, node: 'old-node', xCol: 'x', yCol: 'y' }],
      },
    })
    await useChartBindStore.getState().confirmBinding()
    await vi.waitFor(() => expect(useChartBindStore.getState().error?.code).toBe('chart_source_changed'))
    const s = useChartBindStore.getState()
    // 旧校准属于旧场景：新 digest 不能配旧 rect / 轴节点 / 选中系列再点一次预览
    expect(s.form.rect).toEqual(SCENE.view_box)
    expect(s.form.axesNodes).toEqual([])
    expect(s.form.series[0]?.node).not.toBe('old-node')
    expect(s.form.datasetText).toBe('x,y\n1,2')
    expect(s.scene?.scene_digest).toBe('n'.repeat(64))
  })

  it('legend editing actions keep at least one entry and one region', () => {
    useChartBindStore.getState().addLegend()
    expect(useChartBindStore.getState().form.legend).toHaveLength(1)
    useChartBindStore.getState().addLegend()
    expect(useChartBindStore.getState().form.legend).toHaveLength(1)
    useChartBindStore.getState().removeLegendEntry(0, 0)
    expect(useChartBindStore.getState().form.legend[0]?.entries).toHaveLength(1)
    useChartBindStore.getState().addLegendEntry(0)
    expect(useChartBindStore.getState().form.legend[0]?.entries).toHaveLength(2)
    useChartBindStore.getState().removeLegendEntry(0, 0)
    expect(useChartBindStore.getState().form.legend[0]?.entries).toHaveLength(1)
    useChartBindStore.getState().removeLegend(0)
    expect(useChartBindStore.getState().form.legend).toHaveLength(0)
  })
})
