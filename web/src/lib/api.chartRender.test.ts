import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, enginePreviewPng, enginePreviewPngSnapshot, engineRender, originAxesLayoutEdit, originGuideRotationResets, originCopyPageError, originSpatialLayoutEdit, originLayerCaptionEdits, originSolidTextEdits, originLegendLayoutEdits, originLegendMetricEdit, originPositionEdits, originAxisStyleEdits, originSectorLabelsEdit, originSectorSizeEdits, originSourceLayoutEdit } from './api'
import { setCurrentProjectId } from './session'
import chartVectors from '../../../tests/golden/chart_model_vectors.json'
import type { PanelChartState, PanelObject } from '@/types/document'

const chart = () => {
  const v = chartVectors.vectors.find(v => v.expect === 'ok')!
  return structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
}
it('only previews stored column colours and hidden rows on their own bars', () => {
  const v = chartVectors.vectors.find(v => v.name === 'valid-categorical-bar')!
  const before = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const error = (patches: unknown[]) => new ApiError('preview', 409, {
    code: 'origin_copy_column_styles', params: { patches },
  })
  const gid = 'axes_0.barseries_0.bar_1'
  const fill = { gid, prop: 'facecolor', value: '#Ff00cC' }
  const edits = [fill, { ...fill, prop: 'edgecolor' }, { gid, prop: 'visible', value: false }]
  expect(originAxisStyleEdits(error(edits), before)).toEqual(edits)
  expect(originAxisStyleEdits(error(edits), chart())).toBeNull()
  expect(originAxisStyleEdits(error([fill, fill]), before)).toBeNull()
  for (const invalid of [null, { ...fill, value: 'red' }, { ...fill, prop: 'visible' },
    { ...fill, prop: 'visible', value: true }, { ...fill, gid: 'axes_0.barseries_0' }, { ...fill, gid: 'axes_0.barseries_0.bar_4' }])
    expect(originAxisStyleEdits(error([invalid]), before)).toBeNull()
  before.model.series.push(before.model.series[0])
  expect(originAxisStyleEdits(error(edits), before)).toBeNull()
})

it('only previews a shared whole-point font on an existing group header', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'faceted-cumulative-bars')!
  const before = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const preview = (gid: string, value: number) => originAxisStyleEdits(new ApiError('edit', 409, {
    code: 'origin_copy_axis_font', params: { patches: [{ gid, prop: 'fontsize', value }] },
  }), before)
  expect(preview('axes_0.texts_1', 12)).toBeNull()
  before.model.series[0].bridge!.panel_header = { fontsize: 9, fontfamily: 'Arial', color: '#000000', fill: '#cccccc' }
  expect(preview('axes_0.texts_1', 12)).toEqual([{ gid: 'axes_0.texts_1', prop: 'fontsize', value: 12 }])
  expect(preview('axes_0.texts_1', 12.5)).toBeNull()
  expect(preview('axes_0.texts_2', 12)).toBeNull()
  expect(preview('axes_1.texts_0', 12)).toBeNull()
  const guides = { x_start: { visible: true, linewidth: 2, color: '#888888', linestyle: '-' } }
  const upgrade = (guide: object) => originAxesLayoutEdit(new ApiError('edit', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [before.model.axes[0].id]: { bound_guides: guide } } },
  }), before)
  expect(upgrade(guides)?.model.axes[0].bound_guides).toEqual(guides)
  expect(upgrade({ unknown: guides.x_start })).toBeNull()
})

it('only restores a missing date grid on an eligible schedule axis', () => {
  const v = chartVectors.vectors.find(v => v.name === 'grouped-date-grid')!
  const before = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const axis = before.model.axes[0]
  const preview = (unit: number) => originAxesLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: { date_tick_unit_pt: unit } } },
  }), before)
  expect(preview(1)).toBeNull()
  delete axis.date_tick_unit_pt
  expect(preview(0.12)?.model.axes[0].date_tick_unit_pt).toBe(0.12)
  expect(axis.date_tick_unit_pt).toBeUndefined()
  expect(preview(0)).toBeNull()
  delete axis.calendar_ticks
  expect(preview(0.12)).toBeNull()
})

it('preserves existing tick owners when restoring the category row beneath a group header', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'faceted-cumulative-bars')!
  const before = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  before.model.series[0].bridge!.panel_header = { fontsize: 9, fontfamily: 'Arial', color: '#000000', fill: '#cccccc' }
  const axis = before.model.axes[0]
  const pen = { direction: 'out', near: true, far: false, width: 1, color: 'spine' } as const
  axis.tick_marks = { y_major: pen, y_minor: pen }
  axis.minor_tick_length_ratio = { y: 0.5 }
  axis.tick_label_spines = { y: 'left' }
  const marks = { ...axis.tick_marks, x_major: pen, x_minor: pen }
  const add = (fields: object) => originAxesLayoutEdit(new ApiError('edit', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: {
      tick_marks: marks, tick_label_spines: { x: 'bottom', y: 'left' }, minor_tick_length_ratio: { x: 0.5, y: 0.5 }, ...fields,
    } } },
  }), before)
  expect(add({})?.model.axes[0].tick_marks).toEqual(marks)
  expect(add({ tick_marks: { ...marks, y_major: { ...pen, width: 2 } } })).toBeNull()
  expect(add({ tick_label_spines: { x: 'bottom' } })).toBeNull()
  expect(add({ minor_tick_length_ratio: { x: 0.5, y: 0.8 } })).toBeNull()
})

it('restores log subdivision labels without moving their ticks', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'log-spacing-valid')!
  const before = { model: vector.model, binding: vector.binding } as unknown as PanelChartState
  const [axis] = before.model.axes
  const preview = (change: object) => originAxesLayoutEdit(new ApiError('edit', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: { log_ticks: {
      x: { ...axis.log_ticks!.x, label_subs: [4], ...change },
    } } } },
  }), before)
  expect(preview({})?.model.axes[0].log_ticks!.x!.label_subs).toEqual([4])
  expect(preview({ decade_subs: [4, 8] })).toBeNull()
  expect(preview({ label_subs: [3] })).toBeNull()
  expect(preview({ increment: 2 })).toBeNull()
})

it('releases only cached angles for newly attached guide captions', () => {
  const before = chart()
  before.model.texts = ['first', 'second'].map(id => ({
    id, node: id, text: id, x: 2, y: 3, fontsize: 12, color: '#000000',
  }))
  const gid = 'fig.texts_1'
  const error = new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: {
    axes: { [before.model.axes[0].id]: { power_guides: [{
      factor: 2, exponent: -1, caption: 'second', caption_x: 1,
      pen: { color: '#555555', visible: true, linewidth: 0.5, linestyle: '-' },
    }] } },
    reset_guide_rotations: { [gid]: 25, 'fig.texts_0': 25, 'fig.texts_8': 25 },
  } })
  const next = originAxesLayoutEdit(error, before)!
  expect(next.model.axes[0].power_guides).toHaveLength(1)
  const old = [gid, 'fig.texts_0', 'fig.texts_8'].map(gid => ({ gid, prop: 'rotation', value: 25 }))
  expect(originGuideRotationResets(error, before, next, old)).toEqual(new Set([gid]))
  expect(originGuideRotationResets(error, before, next, [...old, { gid, prop: 'rotation', value: 40 }]).size).toBe(0)
  expect(originGuideRotationResets(error, next, next, old).size).toBe(0)
})

const manifest = { stem: 'chart', size_mm: [80, 60], elements: [] }

it.each(['tick-mark-spine-color', 'tick-length-scale'])('restores %s without admitting unrelated overrides or another source', name => {
  const vector = chartVectors.vectors.find(v => v.name === name)!
  const chart = { model: vector.model, binding: vector.binding }
  const source = { schema: 1, sourceId: 'axes.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const error = (patches: unknown[]) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { chart, source, patches } })
  expect(originSourceLayoutEdit(error([]), 'axes.svg')).toEqual({ chart, source, patches: [] })
  expect(originSourceLayoutEdit(error([]), 'other.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ gid: 'axes_0.xticks', prop: 'mark_color', value: '#ff0000' }]), 'axes.svg')).toBeNull()
})

it('previews font cell positions from an older ternary panel without replacing its text edits', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'ternary-font-cell-edges')!
  const chart = { model: vector.model, binding: vector.binding }
  const source = { schema: 1, sourceId: 'phase.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const error = (patches: unknown[]) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { chart, source, patches } })
  expect(originSourceLayoutEdit(error([]), 'phase.svg')).toEqual({ chart, source, patches: [] })
  expect(originSourceLayoutEdit(error([{ gid: 'fig.texts_0', prop: 'text', value: 'overwritten' }]), 'phase.svg')).toBeNull()
})

it('scopes physical axis defaults to the Cartesian panel being upgraded', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'tick-mark-spine-color')!
  const chart = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const source = { schema: 1, sourceId: 'xy.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (patches: unknown[]) => originSourceLayoutEdit(new ApiError('preview', 409,
    { code: 'origin_copy_axis_layout', params: { chart, source, patches } }), 'xy.svg')
  const patches = [
    { gid: 'axes_0', prop: 'spine_left_linewidth', value: 1.32 },
    { gid: 'axes_0.xlabel', prop: 'fontsize', value: 19.36 },
    { gid: 'axes_0.yticks', prop: 'length', value: 7.04 },
  ]
  expect(preview(patches)).toBeNull()
  chart.model.axes[0].gridlines = { y_major: { visible: false, linewidth: 0.44, color: '#808080', linestyle: '-' } }
  expect(preview(patches)?.patches).toEqual(patches)
  for (const bad of [{ gid: 'axes_1' }, { prop: 'color' }, { value: -1 }, { value: NaN }]) {
    expect(preview([...patches, { ...patches[0], ...bad }])).toBeNull()
  }
  const top = { gid: 'axes_1.xticks', prop: 'width', value: 1.62 }
  expect(preview([top])).toBeNull()
  chart.model.axes[0].secondary_ticks = { x: { major: 'in', minor: 'in' } }
  expect(preview([top])?.patches).toEqual([top])
  for (const bad of [{ gid: 'axes_1.yticks' }, { gid: 'axes_2.xticks' }, { prop: 'color' }]) {
    expect(preview([{ ...top, ...bad }])).toBeNull()
  }
})

it('retains fixed minor lengths only on the upgraded Cartesian tick owner', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'tick-length-scale')!
  const chart = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const axis = chart.model.axes[0]
  axis.gridlines = { x_major: { visible: false, linewidth: 1, color: '#888888', linestyle: '-' } }
  const source = { schema: 1, sourceId: 'xy.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (value: number) => originSourceLayoutEdit(new ApiError('preview', 409,
    { code: 'origin_copy_axis_layout', params: { chart, source, patches: [{ gid: 'axes_0.xticks', prop: 'minor_length', value }] } }), 'xy.svg')
  expect(preview(2)).toBeNull()
  axis.tick_marks!.x_minor = { ...axis.tick_marks!.x_major! }
  expect(preview(2)?.patches).toEqual([{ gid: 'axes_0.xticks', prop: 'minor_length', value: 2 }])
  expect(preview(0)).not.toBeNull()
  expect(preview(-1)).toBeNull()
  delete axis.tick_geometry
  expect(preview(2)).toBeNull()
})

it('accepts only native component tick defaults for a restored ternary grid', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'ternary-font-cell-edges')!
  const chart = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  chart.model.axes[0].linear_ticks = { x: { max_intervals: 128, minor_count: 1 }, y: { max_intervals: 128, minor_count: 1 }, z: { max_intervals: 128, minor_count: 2 } }
  const source = { schema: 1, sourceId: 'phase.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const error = (patches: unknown[]) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { chart, source, patches } })
  const patches = [{ gid: 'axes_0.yticks', prop: 'format', value: '%.1f' }, { gid: 'axes_0.xticks', prop: 'minor_visible', value: true }, { gid: 'axes_0.zticks', prop: 'fontsize', value: 14 }]
  expect(originSourceLayoutEdit(error(patches), 'phase.svg')?.patches).toEqual(patches)
  expect(originSourceLayoutEdit(error([{ ...patches[0], gid: 'axes_0.xticks' }]), 'phase.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ ...patches[0], value: 'invalid' }]), 'phase.svg')).toBeNull()
})

it('restores a frozen polar grid only for the matching asset and tick owners', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'calibrated-grid-native')!
  const chart = { model: vector.model, binding: vector.binding }
  const source = { schema: 1, sourceId: 'dial.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const patch = { gid: 'axes_0.yticks', prop: 'major_step', value: 12.5 }
  const error = (patches: unknown[]) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { chart, source, patches } })
  expect(originSourceLayoutEdit(error([patch]), 'dial.svg')).toEqual({ chart, source, patches: [patch] })
  expect(originSourceLayoutEdit(error([]), 'dial.svg')?.patches).toEqual([])
  expect(originSourceLayoutEdit(error([patch]), 'different.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ ...patch, gid: 'axes_1.yticks' }]), 'dial.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ ...patch, value: -1 }]), 'dial.svg')).toBeNull()
})

it('accepts only matrix guide defaults with an authenticated layout reference', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'colorbar-title-font-cell-gap')!
  const state = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const style = state.model.series[0].image_spec!.colorbar_style!
  style.label_cell = { unit_pt: 0.12, strip_percent: 200, pad_percent: 30 }
  const source = { schema: 1, sourceId: 'matrix.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: state.model.scene_digest }
  const size = { gid: 'axes_1.colorbar', prop: 'tick_fontsize', value: 12 }
  const error = (patches: unknown[]) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { chart: state, source, patches } })
  expect(originSourceLayoutEdit(error([size]), 'matrix.svg')?.patches).toEqual([size])
  expect(originSourceLayoutEdit(error([]), 'matrix.svg')?.patches).toEqual([])
  expect(originSourceLayoutEdit(error([size]), 'other.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ ...size, value: -1 }]), 'matrix.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ gid: 'axes_0.xticks', prop: 'weight', value: 'bold' }]), 'matrix.svg')).toBeNull()
  const frame = { gid: 'axes_0', prop: 'spine_top', value: true }
  expect(originSourceLayoutEdit(error([frame]), 'matrix.svg')).toBeNull()
  state.model.axes[0].mirrored_axis_pens = { x: { source: 'near', tick_widths: ['minor'] } }
  expect(originSourceLayoutEdit(error([frame, size]), 'matrix.svg')?.patches).toEqual([frame, size])
  expect(originSourceLayoutEdit(error([{ ...frame, prop: 'spine_bottom' }]), 'matrix.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ ...frame, prop: 'spine_right' }]), 'matrix.svg')).toBeNull()
  delete style.label_cell
  expect(originSourceLayoutEdit(error([size]), 'matrix.svg')).toBeNull()
})

it('previews inherited fonts only for the bottom title and its tick labels', () => {
  const state = chart()
  state.model.axes[0].xlabel_tick_clearance = { offset_pt: [0, 0], inward: 1, outward: 1 }
  const source = { schema: 1, sourceId: 'quarters.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: state.model.scene_digest }
  const title = { gid: 'axes_0.xlabel', prop: 'fontfamily', value: 'Arial' }
  const ticks = { ...title, gid: 'axes_0.xticks' }
  const error = (patches: unknown[]) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { chart: state, source, patches } })
  expect(originSourceLayoutEdit(error([title, ticks]), 'quarters.svg')?.patches).toEqual([title, ticks])
  expect(originSourceLayoutEdit(error([{ ...ticks, gid: 'axes_0.yticks' }]), 'quarters.svg')).toBeNull()
  expect(originSourceLayoutEdit(error([{ ...title, prop: 'text' }]), 'quarters.svg')).toBeNull()
  delete state.model.axes[0].xlabel_tick_clearance
  expect(originSourceLayoutEdit(error([title]), 'quarters.svg')).toBeNull()
})

it('adds automatic bottom tick anchors without replacing a saved placement', () => {
  const old = chart()
  const axis = old.model.axes[0]
  const ratio = { inward: 1.125, outward: 1.75 }
  const edit = (pad: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: { tick_label_pad: pad } } },
  })
  const pad = { x: { ...ratio, anchor: 'auto' } }
  const review = originAxesLayoutEdit(edit(pad), old)!
  expect(review.model.axes[0].tick_label_pad).toEqual(pad)
  expect(originAxesLayoutEdit(edit({ x: ratio, y: 2 }), review)).toBeNull()
  expect(originAxesLayoutEdit(edit({ ...pad, y: 2 }), review)?.model.axes[0].tick_label_pad).toEqual({ ...pad, y: 2 })
  expect(axis.tick_label_pad).toBeUndefined()
})

it('applies a batch preview only to the uniquely identified submitted page', () => {
  const panel = (page: string): PanelObject => ({
    id: page, type: 'panel', fileId: page + '.svg', fileKind: 'svg', script: '',
    x: 0, y: 0, w: 80, h: 60, nativeW: 80, nativeH: 60, overrides: [],
    originProject: { sha256: '0'.repeat(64), page },
  })
  const first = panel('Graph1'), second = panel('Graph2')
  const patches = [{ gid: 'axes_0.legend', prop: 'fontsize', value: 16 }]
  const err = new ApiError('', 409, { code: 'origin_copy_page_failed',
    params: { page: 'Graph2', reason: 'origin_copy_legend_size', cause: { patches } } })
  const result = originCopyPageError(err, [first, second])
  expect(result?.panel).toBe(second)
  expect(originLegendLayoutEdits(result?.cause)).toEqual(patches)
  expect(originCopyPageError(err, [first])).toBeNull()
  expect(originCopyPageError(err, [first, second, { ...second, id: 'duplicate' }])).toBeNull()
})

afterEach(() => { vi.unstubAllGlobals(); setCurrentProjectId(null) })

describe('计算图表走标准 engine HTTP 合同', () => {
  it('普通请求的 JSON 逐字段保持原样', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetcher)
    await engineRender('plot.pdf', [])
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({ id: 'plot.pdf', patches: [], inline_svg: true })
  })

  it('chart 与完整 patches 同次提交，保留项目头及配对渲染身份', async () => {
    setCurrentProjectId('chart-project')
    const response = { rev: 2, chart_revision: 'complete-render', svg: '<svg/>', manifest }
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(response)))
    vi.stubGlobal('fetch', fetcher)
    const state = chart()
    const patches = [{ gid: 'axes_0', prop: 'xlim', value: [0, 20] }]
    expect(await engineRender('chart.svg', patches, { chart: state })).toEqual(response)
    const [url, init] = fetcher.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/engine/render')
    expect(new Headers(init.headers).get('X-Tavotto-Project')).toBe('chart-project')
    expect(JSON.parse(init.body as string)).toEqual({ id: 'chart.svg', patches, chart: state, inline_svg: true })
  })

  it('PNG 第五参数保留来源合同并显式传 chart，读同响应的 manifest/revision', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ png: 'eA==', manifest, chart_revision: 'png-draw' })))
    vi.stubGlobal('fetch', fetcher)
    const state = chart()
    const patches = [{ gid: 'axes_0.lines_0', prop: 'color', value: '#f00' }]
    const result = await enginePreviewPngSnapshot('chart.svg', patches, 1000, undefined, { chart: state })
    expect(result).toMatchObject({ url: 'data:image/png;base64,eA==', manifest, chartRevision: 'png-draw' })
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({ id: 'chart.svg', patches, w: 1000, chart: state, with_manifest: true })
  })

  it('chart PNG 缺少配对身份时拒绝，而普通旧端点仍兼容', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ png: 'eA==', manifest })))))
    await expect(enginePreviewPngSnapshot('chart.svg', [], 512, undefined, { chart: chart() })).rejects.toMatchObject({ code: 'chart_render_pair_missing' })
    await expect(enginePreviewPngSnapshot('plot.pdf', [], 512)).resolves.toMatchObject({ manifest })
  })

  it('/2 面板的 render_profile 进 PNG 请求体；不给则请求形状逐字不变', async () => {
    const fetcher = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ png: 'eA==', manifest, chart_revision: 'paired' }))))
    vi.stubGlobal('fetch', fetcher)
    await enginePreviewPngSnapshot('chart.svg', [], 512, undefined, { chart: chart(), render_profile: 'native-manifest/2' })
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toMatchObject({ render_profile: 'native-manifest/2' })
    await enginePreviewPngSnapshot('chart.svg', [], 512, undefined, { chart: chart() })
    expect(JSON.parse(fetcher.mock.calls[1][1].body)).not.toHaveProperty('render_profile')
  })

  it('chart 的 Blob 显示接口同样经配对 PNG 请求，普通 Blob 保持原始载荷', async () => {
    const fetcher = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ png: 'eA==', manifest, chart_revision: 'paired' }))))
    vi.stubGlobal('fetch', fetcher)
    const blob = await enginePreviewPng('chart.svg', [], 512, undefined, { chart: chart() })
    expect(blob.type).toBe('image/png')
    expect(blob.size).toBe(1)
    expect(JSON.parse(fetcher.mock.calls[0][1].body).with_manifest).toBe(true)
    fetcher.mockResolvedValueOnce(new Response('original-png'))
    await enginePreviewPng('plot.pdf', [], 512)
    expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({ id: 'plot.pdf', patches: [], w: 512 })
  })
})

it('旧 Origin 面板先预览已验证的均值线，保存重试保留当前数据与其他编辑', () => {
  const old = chart()
  const axis = old.model.axes[0]
  const base = structuredClone(old)
  const guide = { y: { columns: ['y1'], color: '#D73027', linewidth: 1.5, linestyle: '--' } }
  const error = (fields: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: fields } },
  })
  const reviewed = originAxesLayoutEdit(error({ mean_lines: guide }), old)
  expect(reviewed?.model.axes[0].mean_lines).toEqual(guide)
  expect(reviewed?.model.dataset).toEqual(old.model.dataset)
  expect(old).toEqual(base)
  expect(originAxesLayoutEdit(error({ mean_lines: guide }), reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(error({ xlim: [0, 5] }), old)).toBeNull()
  expect(originAxesLayoutEdit(error({ mean_lines: { y: { ...guide.y, columns: ['missing'] } } }), old)).toBeNull()
})

it('previews the saved bar clipping and order without replacing the worksheet or current edits', () => {
  const old = chart()
  const axis = old.model.axes[0]
  const options = { clip_to_frame: false, above_axes: true }
  const error = (frame: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: { bar_frame: frame } } },
  })
  const reviewed = originAxesLayoutEdit(error(options), old)
  expect(reviewed?.model.axes[0].bar_frame).toEqual(options)
  expect(reviewed?.model.dataset).toBe(old.model.dataset)
  expect(axis.bar_frame).toBeUndefined()
  expect(originAxesLayoutEdit(error(options), reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(error({ above_axes: true }), old)).toBeNull()
})

it('previews worksheet row label spacing from the saved major tick geometry', () => {
  const old = chart()
  const id = old.model.axes[0].id
  const error = (pad: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [id]: { tick_label_pad: { y: pad } } } },
  })
  const ratio = { outward: 1.75, inward: 1.125 }
  expect(originAxesLayoutEdit(error(ratio), old)?.model.axes[0].tick_label_pad).toEqual({ y: ratio })
  expect(originAxesLayoutEdit(error({ outward: -1, inward: 1 }), old)).toBeNull()
})

it('rebinds archived scatter members only to a verified shared pen and its own legend', () => {
  const v = chartVectors.vectors.find(x => x.name === 'marker-group-error-pen')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const source = { schema: 1, sourceId: 'xy.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (patches: unknown[] = [], status = 409, reset_legend_anchors?: string[]) => originSourceLayoutEdit(new ApiError('preview', status, {
    code: 'origin_copy_symbol_layout', params: { chart, source, patches, reset_legend_anchors },
  }), 'xy.svg')
  expect(preview()).toBeNull()
  const [head, member] = chart.model.series
  head.style = { ...head.style, linewidth: 1, markersize: 8 }
  member.style_sources = { ...member.style_sources, linewidth: head.id, markersize: head.id }
  expect(preview()).toEqual({ chart, source, patches: [] })
  expect(preview([{ gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000' }])).toBeNull()
  expect(preview([], 400)).toBeNull()
  const settings = [{ gid: 'axes_0.legend', prop: 'frame_linewidth', value: 0 }]
  const anchors = ['axes_0.legend']
  expect(preview(settings, 409, anchors)).toBeNull()
  chart.binding.legend = [{
    id: 'legend1', node: 'legend', rect: [10, 10, 40, 20], anchor: 'upper left',
    entries: [{ index: 0, label: 'A', series: member.id }],
  }]
  expect(preview(settings, 409, anchors)?.resetLegendAnchors).toEqual(new Set(anchors))
  expect(preview(settings, 409, ['axes_1.legend'])).toBeNull()
  expect(preview([{ ...settings[0], gid: 'axes_1.legend' }])).toBeNull()
  source.sourceId = 'different.svg'
  expect(preview()).toBeNull()
})

it('previews individual pens only for the same archived scatter group', () => {
  const v = chartVectors.vectors.find(x => x.name === 'marker-group-error-pen')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const [head, member] = chart.model.series
  head.style = { ...head.style, linewidth: 1, markersize: 8 }
  const previous = structuredClone(chart)
  const old = previous.model.series[1]
  old.style_sources = { ...old.style_sources, linewidth: head.id, markersize: head.id }
  const source = { schema: 1, sourceId: 'xy.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (status = 409) => originSourceLayoutEdit(new ApiError('preview', status, {
    code: 'origin_copy_symbol_layout', params: { chart, source, patches: [] },
  }), 'xy.svg', previous)
  expect(preview()).toBeNull()
  member.style = { ...member.style, marker: 'h', linewidth: 2, markersize: 9 }
  expect(preview()).toEqual({ chart, source, patches: [] })
  expect(preview(400)).toBeNull()
  old.axes = 'other'
  expect(preview()).toBeNull()
  old.axes = member.axes
  old.style_sources.linewidth = old.style_sources.markersize = 'absent'
  expect(preview()).toBeNull()
  old.style_sources.linewidth = old.style_sources.markersize = head.id
  previous.model.data_digest = 'a'.repeat(64)
  expect(preview()).toBeNull()
})

it('accepts a measured gap for a recovered open marker only on its linked legend', () => {
  const previous = chartVectors.vectors.find(v => v.name === 'marker-group-error-pen')! as unknown as PanelChartState
  const chart = structuredClone({ model: previous.model, binding: previous.binding })
  const head = chart.model.series[0]
  head.style = { ...head.style, markerfacecolor: '#FFFFFF' }
  const source = { schema: 1, sourceId: 'p.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (prop = 'handletextpad', reset_legend_anchors?: string[]) => originSourceLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_symbol_layout', params: { chart, source, patches: [{ gid: 'axes_0.legend', prop, value: 0 }], reset_legend_anchors },
  }), 'p.svg', previous)
  expect(preview()).toBeNull()
  chart.model.column_metadata = { [head.y]: { comment: 'Sample A' } }
  chart.binding.legend = [{
    id: 'main', node: 'legend', rect: [10, 10, 40, 20],
    entries: [{ index: 0, label: 'Y', series: head.id, worksheet_label: { column: head.y, include_unit: false, prefer_comment: true } }],
  }]
  expect(preview()?.chart).toEqual(chart)
  expect(preview('frame_linewidth')).toBeNull()
  expect(preview('handletextpad', ['axes_0.legend'])).toBeNull()
  head.style.markerfacecolor = '#123456'
  expect(preview()).toBeNull()
})

it('restores a scaled native legend only in place of its inherited free position', () => {
  const v = chartVectors.vectors.find(x => x.name === 'marker-group-error-pen')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  chart.binding.legend = [{
    id: 'key', node: 'legend', rect: [10, 10, 40, 20],
    entries: [{ index: 0, label: 'A', series: chart.model.series[0].id }],
  }]
  chart.model.axes.push({ ...chart.model.axes[0], id: 'other' })
  const peer = { ...chart.model.series[0], id: 'peer', axes: 'other' }
  chart.model.series.push(peer)
  const previous = structuredClone(chart)
  chart.binding.legend[0].anchor = 'upper left'
  const source = { schema: 1, sourceId: 'p.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const gid = 'axes_0.legend'
  const preview = (scale = 0.65, reset = gid, symbols = false) => originSourceLayoutEdit(new ApiError('preview', 409, {
    code: symbols ? 'origin_copy_symbol_layout' : 'origin_copy_annotation_layout', params: {
      chart, source, patches: [{ gid, prop: 'fontsize', value: 10.4 }], legend_scales: { [gid]: scale },
      half_point_legends: [gid], reset_legend_anchors: [reset], reset_annotations: [],
    },
  }), 'p.svg', previous)
  expect(preview()?.resetLegendAnchors).toEqual(new Set([gid]))
  expect(preview(1)).toBeNull()
  expect(preview(0.65, 'axes_1.legend')).toBeNull()
  // A marker in the other layer and this inherited text box can change together.
  expect(preview(0.65, gid, true)).toBeNull()
  peer.style = { ...peer.style, markerfacecolor: '#FFFFFF' }
  expect(preview(0.65, gid, true)?.resetLegendAnchors).toEqual(new Set([gid]))
  previous.binding.legend![0].anchor = 'upper left'
  expect(preview()).toBeNull()
  expect(preview(0.65, gid, true)).toBeNull()
  delete previous.binding.legend![0].anchor
  previous.model.data_digest = 'a'.repeat(64)
  expect(preview()).toBeNull()
})

it('accepts a shared line symbol only on a curve that carries a marker', () => {
  const v = chartVectors.vectors.find(x => x.name === 'shared-source-pens')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const source = { schema: 1, sourceId: 'xy.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = () => originSourceLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_symbol_layout', params: { chart, source, patches: [] },
  }), 'xy.svg')
  const peer = chart.model.series.find(s => s.id === 'peer')!
  expect(preview()).toBeNull()
  peer.style = { marker: '<' }
  expect(preview()?.chart).toEqual(chart)
})

it('previews the measured symbol without replacing an archived scatter’s worksheet or ink', () => {
  const old = chart()
  const sr = old.model.series[0]
  sr.kind = 'scatter'
  sr.style = { color: '#123456', marker: 'o' }
  const geometry = [{ shape: 'o', width: 1.16, height: 1.16, offset_y: 0 }]
  const error = (geometry: unknown, style: object = { markeredgewidth: 0 }, status = 409) => new ApiError('preview', status, {
    code: 'origin_copy_symbol_layout',
    params: { axes: {}, symbols: { [sr.id]: { style, marker_geometry: geometry } } },
  })
  const reviewed = originAxesLayoutEdit(error(geometry), old)
  expect(reviewed?.model.series[0]).toEqual({ ...sr, style: { ...sr.style, markeredgewidth: 0 }, marker_geometry: geometry })
  expect(reviewed?.model.dataset).toBe(old.model.dataset)
  expect(sr.marker_geometry).toBeUndefined()
  expect(originAxesLayoutEdit(error(geometry), reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(error([{ ...geometry[0], width: -1 }]), old)).toBeNull()

  const open = [{ ...geometry[0], interior: 'open', stroke_width: 0.08 }]
  expect(originAxesLayoutEdit(error(open, sr.style, 400), old)).toBeNull()
  expect(originAxesLayoutEdit(error(geometry, sr.style), old)).toBeNull()
  expect(originAxesLayoutEdit(error(open, sr.style), old)?.model.series[0]).toEqual({ ...sr, marker_geometry: open })
  sr.style.markerfacecolor = '#FFFFFF'
  const outline = originAxesLayoutEdit(error(open, { ...sr.style, color: '#ee6699' }), old)
  expect(outline?.model.series[0]).toEqual({ ...sr, marker_geometry: open })
  expect(originAxesLayoutEdit(error(open, { marker: 's' }), old)).toBeNull()
  expect(originAxesLayoutEdit(error(open, sr.style), outline!)).toBeNull()

  sr.kind = 'line'
  sr.style.markerfacecolor = '#FF0000'
  const plus = [{ shape: '+', width: 1.03, height: 1.03, offset_y: 0, stroke_width: 0.08 }]
  sr.style.marker = '+'
  const pens = originAxesLayoutEdit(error(plus, { ...sr.style, color: '#ee6699' }), old)
  expect(pens?.model.series[0]).toEqual({ ...sr, marker_geometry: plus })
  expect(originAxesLayoutEdit(error(plus, { ...sr.style, markeredgewidth: 0 }), old)).toBeNull()
})

it('restores only numeric native legend spacing and placement from an older Origin layout', () => {
  const error = (patches: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_legend_layout', params: { patches },
  })
  const patches = [
    { gid: 'axes_0.legend', prop: 'handlelength', value: 2.2 },
    { gid: 'axes_1.legend', prop: 'loc_frac', value: [0.4, 0.7] },
    { gid: 'axes_0.legend', prop: 'ncol', value: 2 },
    { gid: 'axes_0.legend', prop: 'columnspacing', value: 2 },
  ]
  expect(originLegendLayoutEdits(error(patches))).toEqual(patches)
  for (const patch of [
    { ...patches[0], gid: 'axes_0' }, { ...patches[0], prop: 'visible' },
    { ...patches[0], value: -1 }, { ...patches[1], value: [0.4, Infinity] },
    { ...patches[2], value: 1.5 }, { ...patches[2], value: 7 }, { ...patches[3], value: -1 },
  ]) expect(originLegendLayoutEdits(error([patch]))).toBeNull()
})

it('accepts only colour and width previews for a hidden Origin legend frame', () => {
  const error = (patches: unknown, status = 409) => new ApiError('preview', status, {
    code: 'origin_copy_legend_frame', params: { patches },
  })
  const paints = [
    { gid: 'axes_0.legend', prop: 'facecolor', value: '#FFFFFF' },
    { gid: 'axes_0.legend', prop: 'edgecolor', value: '#333333' },
    { gid: 'axes_0.legend', prop: 'frame_linewidth', value: 1 },
  ]
  expect(originLegendLayoutEdits(error(paints))).toEqual(paints)
  expect(originLegendLayoutEdits(error(paints, 500))).toBeNull()
  expect(originLegendLayoutEdits(error([]))).toBeNull()
  for (const edit of [
    { ...paints[0], gid: 'axes_0' }, { ...paints[1], value: 'red' },
    { ...paints[0], prop: 'text' }, { ...paints[2], value: Infinity },
    { ...paints[2], value: -1 }, { ...paints[2], prop: 'fontsize' },
  ]) expect(originLegendLayoutEdits(error([...paints, edit]))).toBeNull()
})

it('limits the native title reset to the legend title size on that owner', () => {
  const reset = { gid: 'axes_0.legend', prop: 'title_fontsize', value: 10 }
  const preview = (patch: typeof reset) => originLegendLayoutEdits(new ApiError('preview', 409, {
    code: 'origin_copy_legend_title', params: { patches: [patch] },
  }))
  expect(preview(reset)).toEqual([reset])
  expect(preview({ ...reset, prop: 'fontsize' })).toBeNull()
  expect(preview({ ...reset, prop: 'frame_linewidth', value: 1 })).toBeNull()
  expect(preview({ ...reset, gid: 'axes_0.title' })).toBeNull()
  expect(preview({ ...reset, value: Infinity })).toBeNull()
})

it('previews whole-point size suggestions only on native legends', () => {
  const patch = { gid: 'axes_0.legend', prop: 'fontsize', value: 24 }
  const preview = (p: typeof patch) => originLegendLayoutEdits(new ApiError('preview', 409, {
    code: 'origin_copy_legend_size', params: { patches: [p] },
  }))
  expect(preview(patch)).toEqual([patch])
  expect(preview({ ...patch, value: 12.5 })).toEqual([{ ...patch, value: 12.5 }])
  for (const value of [0, 12.4, 32768]) expect(preview({ ...patch, value })).toBeNull()
  expect(preview({ ...patch, prop: 'handlelength' })).toBeNull()
  expect(preview({ ...patch, gid: 'axes_0.title' })).toBeNull()
})

it('verifies scaled column legend sizes against their own nominal point steps', () => {
  const gid = 'axes_0.legend'
  const patch = { gid, prop: 'fontsize', value: 18.26 }
  const preview = (scale: unknown, value = patch.value, owner = gid) => originLegendLayoutEdits(new ApiError('preview', 409, {
    code: 'origin_copy_legend_size', params: { patches: [{ ...patch, value }], legend_scales: { [owner]: scale } },
  }))
  expect(preview(0.83)).toEqual([patch])
  const half = { ...patch, value: 17.16 }
  const scaled = (owner: string) => originLegendLayoutEdits(new ApiError('preview', 409, {
    code: 'origin_copy_legend_size', params: { patches: [half], legend_scales: { [gid]: 0.88 }, half_point_legends: [owner] },
  }))
  expect(scaled(gid)).toEqual([half])
  expect(scaled('axes_1.legend')).toBeNull()
  expect(preview(0.88, half.value)).toBeNull()
  expect(preview(0.83, 18)).toBeNull()
  expect(preview(0.83, patch.value, 'axes_1.legend')).toBeNull()
  for (const scale of [0, -1, Infinity, '0.83', null]) expect(preview(scale)).toBeNull()
  const pen = { gid, prop: 'frame_linewidth', value: 904 / 500 * 0.83 }
  const widths = (value: number) => originLegendLayoutEdits(new ApiError('preview', 409, {
    code: 'origin_copy_legend_size', params: { patches: [{ ...pen, value }], legend_scales: { [gid]: 0.83 } },
  }))
  expect(widths(pen.value)).toEqual([pen])
  expect(widths(1.5)).toBeNull()
  expect(widths(65536 / 500 * 0.83)).toBeNull()
})

it('restores a previously computed position only on the matching attached legend', () => {
  const v = chartVectors.vectors.find(v => v.name === 'valid-legend-follow-custom')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  chart.binding.legend![0].anchor = 'upper left'
  chart.model.axes[0].tick_marks = { y_major: { direction: 'out', near: true, far: false, width: 1.32 } }
  chart.model.axes[0].gridlines = { y_major: { visible: false, linewidth: 0.44, color: '#808080', linestyle: '-' } }
  const source = { schema: 1, sourceId: 'xy.svg', bytesSha256: 'b'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const legend = 'axes_0.legend'
  const restore = (anchors: unknown) => originSourceLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: {
      chart, source, reset_legend_anchors: anchors, legend_scales: { [legend]: 0.88 }, half_point_legends: [legend],
      patches: [{ gid: 'axes_0.yticks', prop: 'length', value: 7.04 }, { gid: legend, prop: 'fontsize', value: 19.36 }],
    },
  }), source.sourceId)
  expect(restore([legend])?.resetLegendAnchors).toEqual(new Set([legend]))
  expect(restore([])?.resetLegendAnchors).toBeUndefined()
  expect(restore(['axes_1.legend'])).toBeNull()
  expect(restore([legend, 'axes_0.yticks'])).toBeNull()
  delete chart.binding.legend![0].anchor
  expect(restore([legend])).toBeNull()
})

it('previews a snapped plot frame only for the axes whose position changed', () => {
  const patch = { gid: 'axes_2', prop: 'position', value: [-0.1, 0.2, 0.4, 0.6] }
  const preview = (p: typeof patch) => originPositionEdits(new ApiError('preview', 409, {
    code: 'origin_copy_viewport', params: { patches: [p] },
  }))
  expect(preview(patch)).toEqual([patch])
  expect(preview({ ...patch, gid: 'axes_2.legend' })).toBeNull()
  expect(preview({ ...patch, prop: 'pos_frac' })).toBeNull()
  expect(preview({ ...patch, value: [0.1, 0.2, 0, 0.6] })).toBeNull()
  expect(preview({ ...patch, value: [0.1, NaN, 0.4, 0.6] })).toBeNull()
})

it('previews a native title position for a Cartesian axis label or a ternary vertex caption', () => {
  const patch = { gid: 'axes_1.ylabel', prop: 'pos_frac', value: [0.11, 0.8] }
  const preview = (p: typeof patch) => originPositionEdits(new ApiError('preview', 409, {
    code: 'origin_copy_title_position', params: { patches: [p] },
  }))
  expect(preview(patch)).toEqual([patch])
  const vertex = { ...patch, gid: 'fig.texts_2' }
  expect(preview(vertex)).toEqual([vertex])
  expect(preview({ ...vertex, prop: 'position' })).toBeNull()
  expect(preview({ ...patch, gid: 'axes_1.legend' })).toBeNull()
  expect(preview({ ...patch, value: [NaN, 0] })).toBeNull()
  expect(preview({ ...patch, value: [0.3] })).toBeNull()
})

it('refreshes archived Origin annotations without clearing curve edits', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'segment-page')!
  const legend = { id: 'key', node: 'key', rect: [1, 1, 20, 10], entries: [{ index: 0, series: 's1', label: 'CO' }] }
  const chart = { model: vector.model, binding: { ...vector.binding, legend: [legend] } }
  const source = { schema: 1, sourceId: 'a.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (patches: unknown[], reset_annotations: unknown = ['fig.texts_1']) =>
    originSourceLayoutEdit(new ApiError('preview', 409, {
      code: 'origin_copy_annotation_layout', params: { chart, source, patches, reset_annotations },
    }), 'a.svg')
  const text = { gid: 'axes_0.legend.texts_0', prop: 'text', value: 'CO₂' }
  const anchor = { gid: 'axes_0.legend', prop: 'loc_frac', value: [0.5, 0.75] }
  expect(preview([text, anchor])?.resetAnnotations).toEqual(new Set(['fig.texts_1']))
  expect(preview([text], ['axes_0.lines_0'])).toBeNull()
  expect(preview([text], {})).toBeNull()
  expect(preview([{ ...text, gid: 'axes_0.legend.texts_1' }])).toBeNull()
  expect(preview([{ ...text, gid: 'axes_0.lines_0' }])).toBeNull()
  expect(preview([{ ...anchor, value: [0, NaN] }])).toBeNull()
})

it('previews attached drawing lines and mixed captions in the same archived panel', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'segment-page')!
  const legend = { id: 'key', node: 'key', rect: [1, 1, 20, 10], entries: [{ index: 0, series: 's1', label: 'CO' }] }
  const chart = { model: vector.model, binding: { ...vector.binding, legend: [legend] } }
  const source = { schema: 1, sourceId: 'lines.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 120, sceneDigest: chart.model.scene_digest }
  const preview = (patches: unknown[]) => originSourceLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_drawing_layout', params: { chart, source, patches },
  }), 'lines.svg')
  const title = { gid: 'axes_0.xlabel', prop: 'text', value: 'ν / Hz' }
  expect(preview([])?.patches).toEqual([])
  expect(preview([title])?.patches).toEqual([title])
  const entry = { gid: 'axes_0.legend.texts_0', prop: 'text', value: 'CO₂' }
  expect(preview([title, entry])?.patches).toEqual([title, entry])
  expect(preview([{ ...entry, gid: 'axes_0.legend.texts_1' }])).toBeNull()
  expect(preview([{ ...entry, gid: 'axes_1.legend.texts_0' }])).toBeNull()
  expect(preview([{ ...title, gid: 'axes_0.lines_0' }])).toBeNull()
  expect(preview([{ ...title, gid: 'axes_1.ylabel' }])).toBeNull()
  expect(preview([{ ...title, prop: 'fontsize', value: 26 }])).toBeNull()
})

it('previews linked captions on their own axes without editing the legend symbols', () => {
  const page = chart()
  const axis = page.model.axes[0]
  page.model.axes.push({ ...axis, id: 'b' }, { ...axis, id: 'c' })
  page.model.texts = [{ id: 'label', node: 'label', text: 'old', x: 2, y: 3, fontsize: 12, color: '#000000' }]
  page.binding.legend = [{ id: 'key', node: 'key', axes: 'c', rect: [1, 1, 20, 10],
    entries: [{ index: 1, series: page.model.series[0].id, label: 'Other sheet' }] }]
  const labels = [
    { gid: 'axes_0.xlabel', prop: 'text', value: 'First axis' },
    { gid: 'axes_2.legend.texts_1', prop: 'text', value: 'Other sheet' },
  ]
  const preview = (patches: unknown) => originLayerCaptionEdits(new ApiError('preview', 409, {
    code: 'origin_copy_layer_captions', params: { patches },
  }), page)
  expect(preview(labels)).toEqual(labels)
  const caption = { gid: 'fig.texts_0', prop: 'text', value: 'alpha\nbeta' }
  const size = { gid: caption.gid, prop: 'fontsize', value: 23.6 }
  const location = { gid: caption.gid, prop: 'pos_frac', value: [0.4, 0.5] }
  expect(preview([caption, size, location])).toEqual([caption, size, location])
  const bold = { gid: labels[0].gid, prop: 'weight', value: 'bold' }
  const italic = { gid: caption.gid, prop: 'style', value: 'italic' }
  const scaled = { ...size, gid: bold.gid }
  const linked = [bold, ...labels, scaled, caption, italic, { gid: caption.gid, prop: 'color', value: '#bb8800' }]
  expect(preview(linked)).toEqual(linked)
  expect(preview([italic, bold])).toEqual([italic, bold])
  expect(preview([{ ...bold, gid: labels[1].gid }])).toBeNull()
  expect(preview([{ ...bold, gid: 'axes_3.xlabel' }])).toBeNull()
  expect(preview([{ ...italic, gid: 'fig.texts_1' }])).toBeNull()
  expect(preview([{ ...bold, value: 'normal' }])).toBeNull()
  expect(preview([caption, { ...italic, prop: 'color', value: 'url(#fill)' }])).toBeNull()
  expect(preview([labels[1], scaled])).toBeNull()
  // Without an explicit layer a key follows its samples, including a right-hand Y axis.
  const legend = page.binding.legend[0]
  delete legend.axes
  page.model.series[0].axes = 'c'
  expect(preview(labels)).toEqual(labels)
  const onB = { ...labels[1], gid: 'axes_1.legend.texts_1' }
  expect(preview([onB])).toBeNull()
  page.model.axes[2].right_y_of = 'b'
  expect(preview([onB])).toEqual([onB])
  expect(preview(labels)).toBeNull()
  page.model.series.push({ ...page.model.series[0], id: 'other', axes: axis.id })
  legend.entries.push({ index: 2, series: 'other', label: 'Other axis' })
  expect(preview([onB])).toBeNull()
  expect(preview([size])).toBeNull()
  expect(preview([caption, { ...size, value: 0 }])).toBeNull()
  expect(preview([caption, { ...location, value: [1, Infinity] }])).toBeNull()
  expect(preview([caption, { ...location, gid: 'fig.texts_1' }])).toBeNull()
  expect(preview([{ ...labels[0], gid: 'axes_0.lines_0' }])).toBeNull()
  expect(preview([{ ...labels[1], prop: 'color' }])).toBeNull()
  expect(preview([{ ...labels[0], value: 1 }])).toBeNull()
})

it('previews named tick positions and the displayed native title on an archived axis', () => {
  const old = chart()
  const axis = old.model.axes[0]
  axis.ylabel = '%(?X)'
  const fields = { ylabel: '% (?X)', named_ticks: { x: [{ value: 5019, label: '5019' }] } }
  const edit = (value: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: value } },
  })
  const reviewed = originAxesLayoutEdit(edit(fields), old)
  expect(reviewed?.model.axes[0]).toMatchObject(fields)
  expect(axis.ylabel).toBe('%(?X)')
  expect(originAxesLayoutEdit(edit(fields), reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(edit({ named_ticks: { y: [{ value: true, label: 'wrong' }] } }), old)).toBeNull()
})

it('previews corrections to archived axis labels without changing other settings', () => {
  const old = chart()
  const axis = old.model.axes[0]
  const arms = { inward: 1.6, outward: 2.2 }
  axis.xlabel_tick_clearance = { ...arms, offset_pt: [0, 498] }
  axis.left_ylabel_layout = { ...arms, offset_pt: [246, 1] }
  const fields = {
    xlabel_tick_clearance: { ...arms, offset_pt: [0, -14] },
    left_ylabel_layout: { ...arms, offset_pt: [-10, 1] },
    tick_divisors: { x: 1000, y: 0.01 },
  }
  const edit = (value: unknown, status = 409) => new ApiError('preview', status, {
    code: 'origin_copy_axis_layout', params: { axes: { [axis.id]: value } },
  })
  const reviewed = originAxesLayoutEdit(edit(fields), old)
  expect(reviewed?.model.axes[0]).toMatchObject(fields)
  expect(axis.left_ylabel_layout.offset_pt).toEqual([246, 1])
  expect(axis.tick_divisors).toBeUndefined()
  expect(originAxesLayoutEdit(edit({ tick_divisors: { y: 0 } }), old)).toBeNull()
  expect(originAxesLayoutEdit(edit({ tick_divisors: { y: 2 } }), reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(edit(fields), reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(edit(fields, 400), old)).toBeNull()
  expect(originAxesLayoutEdit(edit({ left_ylabel_layout: { ...fields.left_ylabel_layout, inward: 5 } }), old)).toBeNull()
  expect(originAxesLayoutEdit(edit({ xlabel_tick_clearance: { ...arms, offset_pt: [2] } }), old)).toBeNull()
})

it('extends an archived axis title and tick spacing only when their original distances match', () => {
  const old = chart()
  const axis = old.model.axes[0]
  const id = axis.id
  axis.xlabel_tick_clearance = { inward: 1.6, outward: 2.2 }
  axis.tick_label_pad = { y: 2 }
  const full = {
    ...axis.xlabel_tick_clearance, alignment: { ha: 'left', va: 'top' }, offset_pt: [0, 0], fontfamily: 'Arial',
  }
  const edit = (fields: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: { [id]: fields } },
  })
  const pad = { x: { inward: 1.125, outward: 1.75 }, y: 2 }
  const upgrade = edit({ xlabel_tick_clearance: full, tick_label_pad: pad })
  const reviewed = originAxesLayoutEdit(upgrade, old)
  expect(reviewed?.model.axes[0]).toMatchObject({ xlabel_tick_clearance: full, tick_label_pad: pad })
  expect(originAxesLayoutEdit(upgrade, reviewed!)).toBeNull()
  expect(originAxesLayoutEdit(edit({ xlabel_tick_clearance: { ...full, inward: 0 } }), old)).toBeNull()
  expect(originAxesLayoutEdit(edit({ tick_label_pad: { ...pad, y: 3 } }), old)).toBeNull()
  expect(originAxesLayoutEdit(edit({ xlabel_tick_clearance: { ...full, alignment: { ha: 'wrong' } } }), old)).toBeNull()
})

it('upgrades only the named legacy legend and preserves its source links and geometry', () => {
  const v = chartVectors.vectors.find(v => v.name === 'valid-legend-follow-custom')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const original = chart.binding.legend![0]
  const preview = (ids: unknown, patches: unknown = []) => new ApiError('preview', 409, {
    code: 'origin_copy_legend_layout', params: { typographic_legends: ids, patches },
  })
  const error = preview([original.id])
  const updated = originLegendMetricEdit(error, chart)!
  expect(updated.binding.legend).toEqual([{ ...original, label_metrics: 'typographic' }])
  expect(original.label_metrics).toBeUndefined()
  expect(originLegendMetricEdit(error, updated)).toBeNull()
  expect(originLegendMetricEdit(preview(['other']), chart)).toBeNull()
  expect(originLegendMetricEdit(preview([original.id, original.id]), chart)).toBeNull()
  expect(originLegendMetricEdit(preview([original.id], [{ prop: 'color' }]), chart)).toBeNull()
})

it('restores a colour scale font dependency without changing existing pens', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'mapped-scale-cell')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const series = old.model.series[0]
  const scale = series.stroke_scale!
  const cell = scale.colorbar_style!.label_cell!
  delete scale.colorbar_style!.label_cell
  const error = (label_cell: unknown) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: {
    axes: {}, scales: { [series.id]: { colorbar_rect: scale.colorbar_rect, colorbar_style: { label_cell, outline_width: 9 } } },
  } })
  const restored = originAxesLayoutEdit(error(cell), old)
  expect(restored?.model.series[0].stroke_scale?.colorbar_style).toEqual({ ...scale.colorbar_style, label_cell: cell })
  expect(scale.colorbar_style?.label_cell).toBeUndefined()
  expect(originAxesLayoutEdit(error(cell), restored!)).toBeNull()
  expect(originAxesLayoutEdit(error({ ...cell, unit_pt: 0 }), old)).toBeNull()
  scale.colorbar_style!.label_cell = { ...cell }
  delete scale.colorbar_style!.label_cell.left_tick_scale
  const inset = originAxesLayoutEdit(error({ ...cell, strip_percent: 999 }), old)
  expect(inset?.model.series[0].stroke_scale?.colorbar_style?.label_cell).toEqual(cell)
  expect(originAxesLayoutEdit(error({ ...cell, left_tick_scale: 0 }), old)).toBeNull()
})

it('restores missing colour scale edges once, preserving the existing outline', () => {
  const v = chartVectors.vectors.find(v => v.name === 'mapped-scale-cell')!
  const old = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const series = old.model.series[0]
  const scale = series.stroke_scale!
  const style = scale.colorbar_style!
  const { edges } = style
  delete style.edges
  delete style.label_cell!.left_tick_scale
  const preview = (pens: unknown) => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: {
    axes: {}, scales: { [series.id]: {
      colorbar_rect: scale.colorbar_rect,
      colorbar_style: { edges: pens, label_cell: { ...style.label_cell, left_tick_scale: 72 / 70, include_leading: false }, label_pad: 3.36, outline_width: 9 },
    } },
  } })
  const next = originAxesLayoutEdit(preview(edges), old)!
  expect(next.model.series[0].stroke_scale?.colorbar_style).toEqual({
    ...style, edges, label_cell: { ...style.label_cell, left_tick_scale: 72 / 70, include_leading: false }, label_pad: 3.36,
  })
  expect(style.edges).toBeUndefined()
  expect(originAxesLayoutEdit(preview(edges), next)).toBeNull()
  expect(originAxesLayoutEdit(preview({ left: {} }), old)).toBeNull()
})

it('upgrades a missing scale precision only alongside validated layout fields', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'mapped-scale-cell')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const series = old.model.series[0]
  const spec = series.stroke_scale!
  delete spec.colorbar_significant_digits
  delete spec.colorbar_style!.minus_sign
  const { colorbar_rect, colorbar_style } = spec
  spec.colorbar_style = { outline_width: 2, edges: colorbar_style!.edges }
  const review = (extra: object) => originAxesLayoutEdit(new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: {
    axes: {}, scales: { [series.id]: { colorbar_rect, colorbar_style, ...extra } },
  } }), old)
  const format = { colorbar_decimal_places: 3, colorbar_trim_zeros: true }
  expect(review(format)?.model.series[0].stroke_scale).toMatchObject(format)
  expect(review({ ...format, colorbar_decimal_places: 16 })).toBeNull()
  expect(review({ ...format, levels: [] })).toBeNull()
  expect(review({ colorbar_trim_zeros: true })).toBeNull()
  expect(review({ ...format, colorbar_trim_zeros: 'true' })).toBeNull()
})

it('restores fixed precision and the page minus sign without moving an archived scale', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'fixed-scale-page-minus')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const series = old.model.series[0]
  const spec = series.stroke_scale!
  const { colorbar_rect, colorbar_style } = spec
  spec.colorbar_style = { ...colorbar_style }
  delete spec.colorbar_style.minus_sign
  const review = (extra: object) => originAxesLayoutEdit(new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: {
    axes: {}, scales: { [series.id]: { colorbar_rect, colorbar_style, ...extra } },
  } }), old)
  expect(review({})?.model.series[0].stroke_scale?.colorbar_style).toEqual(colorbar_style)
  expect(review({ colorbar_decimal_places: 2 })).toBeNull()
  delete spec.colorbar_decimal_places
  expect(review({ colorbar_decimal_places: 0, colorbar_style: spec.colorbar_style })?.model.series[0].stroke_scale)
    .toEqual({ ...spec, colorbar_decimal_places: 0 })
  expect(review({ colorbar_decimal_places: -1 })).toBeNull()
  expect(review({ colorbar_decimal_places: 0, levels: [] })).toBeNull()
  expect(spec.colorbar_style.minus_sign).toBeUndefined()
})

it('adds colour scale end swatches only to a previously unextended guide', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'mapped-scale-cell')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const series = old.model.series[0]
  const scale = series.stroke_scale!
  scale.colorbar_extend = 'neither'
  const review = (colorbar_extend: string) => originAxesLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: {}, scales: { [series.id]: {
      colorbar_rect: scale.colorbar_rect, colorbar_style: scale.colorbar_style, colorbar_extend,
    } } },
  }), old)
  for (const cap of ['min', 'max', 'both']) {
    expect(review(cap)?.model.series[0].stroke_scale?.colorbar_extend).toBe(cap)
  }
  expect(review('invalid')).toBeNull()
  expect(scale.colorbar_extend).toBe('neither')
  scale.colorbar_extend = 'min'
  expect(review('both')).toBeNull()
})

it('retains a newly recovered scale attachment even when the cached rectangle matches', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'layer-relative-colour-scale')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const series = old.model.series[0]
  const scale = series.stroke_scale!
  const style = scale.colorbar_style!
  const anchor = style.layer_anchor!
  delete style.layer_anchor
  const preview = (layer_anchor: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { axes: {}, scales: { [series.id]: {
      colorbar_rect: scale.colorbar_rect, colorbar_style: { ...style, outline_width: 9, layer_anchor },
    } } },
  })
  const restored = originAxesLayoutEdit(preview(anchor), old)!
  expect(restored.model.series[0].stroke_scale?.colorbar_style).toEqual({ ...style, layer_anchor: anchor })
  expect(style.layer_anchor).toBeUndefined()
  expect(originAxesLayoutEdit(preview({ ...anchor, height: 0 }), old)).toBeNull()
  expect(originAxesLayoutEdit(preview({ ...anchor, height: 0.4 }), restored)).toBeNull()
})

it('restores the colour scale title and its layer attachment on an older panel', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'colorbar-title-font-cell-gap')!
  const current = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const old = structuredClone(current)
  const series = old.model.series[0]
  const scale = series.image_spec!
  const title = scale.colorbar_style!.title!
  scale.colorbar_style = { outline_width: 1.5 }
  const rect = [180, 50, 12, 90]
  const error = new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: {
    axes: {}, scales: { [series.id]: { colorbar_rect: rect, colorbar_style: { title, outline_width: 2 } } },
  } })
  const restored = originAxesLayoutEdit(error, old)
  expect(restored?.model.series[0].image_spec).toMatchObject({
    colorbar_rect: rect, colorbar_style: { title, outline_width: 1.5 },
  })
  expect(originAxesLayoutEdit(error, restored!)).toBeNull()
})

it('previews the native column keys on an older legend without replacing its entries', () => {
  const v = chartVectors.vectors.find(v => v.name === 'valid-legend-follow-custom')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const original = chart.binding.legend![0]
  const sample = {
    anchor: 'upper left', handle_height: 0.96, frame_over_keys: true,
    row_padding: { clear: [0.125, 0, 0.125, 0], painted: [0.25, 0.125, 0, 0] },
  }
  const patches = [
    { gid: 'axes_0.legend', prop: 'edgecolor', value: 'none' },
    { gid: 'axes_0.legend.texts_0', prop: 'fontfamily', value: 'Arial' },
  ]
  const preview = (layout: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_legend_layout', params: { sample_layouts: { [original.id]: layout }, patches },
  })
  const result = originLegendMetricEdit(preview(sample), chart)!
  expect(result.binding.legend).toEqual([{ ...original, ...sample }])
  expect(originLegendLayoutEdits(preview(sample))).toEqual(patches)
  expect(originLegendMetricEdit(preview(sample), result)).toBeNull()
  expect(originLegendMetricEdit(preview({ ...sample, entries: [] }), chart)).toBeNull()
  expect(originLegendMetricEdit(preview({ ...sample, handle_height: -1 }), chart)).toBeNull()
  expect(originLegendMetricEdit(preview({ frame_over_keys: 1 }), chart)).toBeNull()
  // 旧版导入的色块高度换成工程里的高度；别的字段不能搭车改
  const taller = originLegendMetricEdit(preview({ handle_height: 1.3 }), result)!
  expect(taller.binding.legend).toEqual([{ ...original, ...sample, handle_height: 1.3 }])
  expect(originLegendMetricEdit(preview({ handle_height: 1.3, anchor: 'upper right' }), result)).toBeNull()
  expect(originLegendMetricEdit(preview({ handle_height: -1 }), result)).toBeNull()
  const named = new ApiError('preview', 409, { code: 'origin_copy_legend_layout', params: { patches: [patches[1]] } })
  expect(originLegendLayoutEdits(named)).toEqual([patches[1]])
  expect(originLegendMetricEdit(named, chart)).toBeNull()
  const positioned = { anchor: 'upper left', frame_outset: 0.125, rect: [14, 23, 50, 18] }
  const corrected = originLegendMetricEdit(preview(positioned), chart)!
  expect(corrected.binding.legend).toEqual([{ ...original, ...positioned }])
  expect(originLegendMetricEdit(preview(positioned), corrected)).toBeNull()
  expect(originLegendMetricEdit(preview({ rect: positioned.rect }), chart)).toBeNull()
  expect(originLegendMetricEdit(preview({ ...positioned, rect: [1, 2] }), chart)).toBeNull()
  const previousPadding = { clear: [0, 1 / 6, 0, 0], painted: [0, 1 / 6, 0, 0] }
  const prior = originLegendMetricEdit(preview({ frame_outset: 0.125, row_padding: previousPadding }), chart)!
  const newPadding = { ...previousPadding, painted: [0.125, 1 / 6 + 0.125, 0.125, 0.125] }
  const tabbed = originLegendMetricEdit(preview({ column_layout: 'tabs' }), prior)!
  expect(tabbed.binding.legend![0].column_layout).toEqual('tabs')
  expect(originLegendMetricEdit(preview({ column_layout: 'tabs' }), tabbed)).toBeNull()
  expect(originLegendMetricEdit(preview({ column_layout: 'other' }), chart)).toBeNull()
  const outer = preview({ frame_outset: 0, row_padding: newPadding })
  const migrated = originLegendMetricEdit(outer, prior)!
  expect(migrated.binding.legend).toEqual([{ ...original, frame_outset: 0, row_padding: newPadding }])
  expect(originLegendMetricEdit(outer, migrated)).toBeNull()
  expect(originLegendMetricEdit(preview({ frame_outset: 0 }), prior)).toBeNull()
  expect(originLegendMetricEdit(preview({ frame_outset: 0, row_padding: {} }), prior)).toBeNull()
  const paintOnly = originLegendMetricEdit(preview({ frame_over_keys: true }), chart)!
  expect(paintOnly.binding.legend).toEqual([{ ...original, frame_over_keys: true }])
})

it('restores the worksheet floor, linked captions and font edits together on an archived chart', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'fixed-floor-source')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const axis = old.model.axes[0]
  const camera = axis.depth_projection!.camera!
  const { floor_axes, spatial_ticks } = camera
  const spatial_titles = axis.spatial_titles
  delete camera.floor_axes
  delete camera.spatial_ticks
  delete axis.spatial_titles
  const owner = old.model.series[0]
  old.binding.legend = [{ id: 'legend1', node: 'legend1', rect: [2, 2, 5, 6], entries: [{ index: 0, series: owner.id, label: 'Height' }] }]
  const base = structuredClone(old)
  const link = { index: 0, label: 'Height', worksheet_label: { column: owner.y, include_unit: true, prefer_comment: false } }
  const delta = { axes: { [axis.id]: { camera: { floor_axes, spatial_ticks }, spatial_titles } },
    labels: { legend1: [link] }, patches: [{ gid: 'axes_0.xticks', prop: 'fontsize', value: 18 }] }
  const error = () => new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { floor_layout: delta } })
  const result = originSpatialLayoutEdit(error(), old)
  expect(result?.chart.model.axes[0].depth_projection?.camera?.floor_axes).toEqual(floor_axes)
  expect(result?.chart.binding.legend?.[0].entries[0]).toMatchObject(link)
  expect(result?.patches).toEqual(delta.patches)
  expect(old).toEqual(base)
  link.worksheet_label.column = 'missing'
  expect(originSpatialLayoutEdit(error(), old)).toBeNull()
})

it('restores the three projected scale edges without replacing camera or series edits', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'axis-plane-ticks-source')!
  const chart = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const axis = chart.model.axes[0]
  const camera = axis.depth_projection!.camera!
  const { axis_edges, spatial_ticks } = camera
  delete camera.axis_edges
  delete camera.spatial_ticks
  const original = structuredClone(chart)
  const patches = [
    { gid: 'axes_0.zticks', prop: 'fontsize', value: 18 },
    { gid: 'axes_0.zticks', prop: 'axline_color', value: '#D42330' },
    { gid: 'axes_0.zticks', prop: 'axline_width', value: 1.5 },
  ]
  const delta = { axes: { [axis.id]: { camera: { axis_edges, spatial_ticks } } }, labels: {}, patches }
  const error = new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { floor_layout: delta } })
  const result = originSpatialLayoutEdit(error, chart)
  expect(result?.chart.model.axes[0].depth_projection?.camera).toEqual({ ...camera, axis_edges, spatial_ticks })
  expect(result?.patches).toEqual(patches)
  expect(result?.chart.model.series).toEqual(chart.model.series)
  expect(chart).toEqual(original)
  expect(originSpatialLayoutEdit(error, result?.chart)).toBeNull()
})

it('restores the second depth count without replacing the associated scale', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'secondary-depth-minors-0')!
  const chart = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const axis = chart.model.axes[0]
  const projection = axis.depth_projection!
  const spatial_ticks = structuredClone(projection.camera!.spatial_ticks!)
  delete projection.camera!.spatial_ticks!.minor
  delete projection.secondary_z!.minor_count
  const restore = (count: number) => originSpatialLayoutEdit(new ApiError('preview', 409, {
    code: 'origin_copy_axis_layout', params: { floor_layout: {
      axes: { [axis.id]: { camera: { spatial_ticks }, secondary_minor_count: count } }, labels: {}, patches: [],
    } },
  }), chart)
  const updated = restore(0)?.chart.model.axes[0].depth_projection
  expect(updated?.secondary_z).toEqual({ ...projection.secondary_z, minor_count: 0 })
  expect(updated?.camera?.spatial_ticks).toEqual(spatial_ticks)
  expect(projection.secondary_z).not.toHaveProperty('minor_count')
  for (const count of [256, -1, 1.5]) expect(restore(count)).toBeNull()
  delete projection.secondary_z
  expect(restore(1)).toBeNull()
})

it.each(['axis-plane-ticks-subdivisions', 'fixed-floor-subdivisions'])('restores %s without replacing its edges', (name) => {
  const vector = chartVectors.vectors.find(v => v.name === name)!
  const chart = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const axis = chart.model.axes[0]
  const camera = axis.depth_projection!.camera!
  const spatial_ticks = structuredClone(camera.spatial_ticks!)
  delete camera.spatial_ticks!.minor
  camera.spatial_ticks!.labels = 'numeric'
  const delta = { axes: { [axis.id]: { camera: { spatial_ticks } } }, labels: {}, patches: [] }
  const error = new ApiError('preview', 409, { code: 'origin_copy_axis_layout', params: { floor_layout: delta } })
  const next = originSpatialLayoutEdit(error, chart)?.chart
  expect(next?.model.axes[0].depth_projection?.camera).toEqual({ ...camera, spatial_ticks })
  expect(camera.spatial_ticks?.minor).toBeUndefined()
  expect(originSpatialLayoutEdit(error, next)).toBeNull()
  camera.spatial_ticks!.length += 2
  expect(originSpatialLayoutEdit(error, chart)).toBeNull()
})

it('previews sector labels from the archived project without replacing worksheet edits', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'pie-weighted-repeated-category')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const labels = { fontsize: 18, decimals: 1, distance: 1.01, rows: { '0': { text: 'Sample' } } }
  const response = (params: Record<string, unknown>) => new ApiError('preview', 409, { code: 'origin_copy_sector_labels', params })
  const id = old.model.series[0].id
  const next = originSectorLabelsEdit(response({ labels: { [id]: labels } }), old)
  expect(next?.model.series[0].pie?.labels).toEqual(labels)
  expect(old.model.series[0].pie?.labels).toBeUndefined()
  expect(next?.model.dataset).toBe(old.model.dataset)
  expect(originSectorLabelsEdit(response({ labels: { missing: labels } }), old)).toBeNull()
  expect(originSectorLabelsEdit(response({ labels: { [id]: { ...labels, fontsize: -2 } } }), old)).toBeNull()
  expect(originSectorLabelsEdit(response({ labels: { [id]: labels } }), next!)).toBeNull()
})

it('previews only sector label sizes when the native layer rounds the font', () => {
  const patch = { gid: 'axes_0.ring_1_label_0', prop: 'fontsize', value: 15.6 }
  const preview = (patches: unknown[]) => originSectorSizeEdits(new ApiError('preview', 409, {
    code: 'origin_copy_sector_size', params: { patches },
  }))
  const pie = { ...patch, gid: 'axes_0.sector_label_5', value: 18 }
  expect(preview([patch, pie])).toEqual([patch, pie])
  expect(preview([])).toBeNull()
  for (const invalid of [{ gid: 'axes_0.xticks' }, { gid: 'axes_0.ring_0_label_3' }, { prop: 'text' },
    { value: NaN }, { value: 0 }, { value: 1001 }, { value: '15' }]) {
    expect(preview([pie, { ...patch, ...invalid }])).toBeNull()
  }
})

it('previews native rounded lengths and widths together, without other overrides', () => {
  const edits = [
    { gid: 'axes_0.yticks', prop: 'minor_length', value: 5.456 },
    { gid: 'axes_0.yticks', prop: 'width', value: 3.19968 },
    { gid: 'axes_0', prop: 'grid_linewidth', value: 1.32 },
    { gid: 'axes_0', prop: 'spine_bottom_linewidth', value: 1.76 },
    { gid: 'axes_0.lines_3', prop: 'markersize', value: 9.0002 },
    { gid: 'axes_0.lines_3', prop: 'linewidth', value: 1.0998 },
  ]
  const preview = (patches: unknown[]) => originAxisStyleEdits(new ApiError('preview', 409,
    { code: 'origin_copy_axis_points', params: { patches } }))
  expect(preview(edits)).toEqual(edits)
  expect(preview([{ ...edits[4], gid: 'axes_0.barseries_0' }])).toBeNull()
  expect(preview([{ ...edits[5], prop: 'width' }])).toBeNull()
  for (const bad of [{ prop: 'fontsize' }, { value: -1 }, { gid: 'axes_0.zticks' }, { value: Infinity }]) {
    expect(preview([...edits, { ...edits[0], ...bad }])).toBeNull()
  }
})

it('previews only positive minor steps, once per tick group', () => {
  const preview = (patches: unknown[]) => originAxisStyleEdits(new ApiError('preview', 409, {
    code: 'origin_copy_minor_step', params: { patches },
  }))
  const z = { gid: 'axes_0.zticks', prop: 'minor_step', value: 6.25 }
  const x = { ...z, gid: 'axes_1.xticks' }
  const far = { ...z, gid: 'axes_0.z2ticks', value: 1000 }
  expect(preview([x, { ...z, identity: 'other' }, far])).toEqual([x, z, far])
  expect(preview([far, far])).toBeNull()
  expect(preview([{ ...far, gid: 'axes_0.z3ticks' }])).toBeNull()
  expect(preview([])).toBeNull()
  for (const invalid of [z, null, { ...z, prop: 'major_step' }, { ...z, gid: 'axes_0.legend' },
    ...[Infinity, NaN, '6', 0, -1].map(value => ({ ...x, value }))]) {
    expect(preview([z, invalid])).toBeNull()
  }
})

it('previews a native tick pen width on its own tick group', () => {
  const patch = { gid: 'axes_1.yticks', prop: 'width', value: 1.00044 }
  const preview = (p: typeof patch) => originAxisStyleEdits(new ApiError('preview', 409, {
    code: 'origin_copy_scale_tick_width', params: { patches: [p] },
  }))
  expect(preview(patch)).toEqual([patch])
  for (const prop of ['axline_width', 'width', 'minor_width']) {
    const depth = { gid: 'axes_0.zticks', prop, value: 1.252 }
    expect(preview(depth)).toEqual([depth])
  }
  for (const invalid of [{ gid: 'axes_1' }, { gid: 'axes_0.wticks' }, { prop: 'length' }, { value: 0 }, { value: Infinity }]) {
    expect(preview({ ...patch, ...invalid })).toBeNull()
  }
})

it('accepts a complete fixed colour scale selection on one tick axis at a time', () => {
  const preview = (patches: unknown[]) => originAxisStyleEdits(new ApiError('preview', 409, {
    code: 'origin_copy_scale_ticks', params: { patches },
  }))
  const gid = 'axes_1.xticks'
  const mode = { gid, prop: 'major_mode', value: 'fixed' }
  const step = { gid, prop: 'major_step', value: 0 }
  const positions = { gid, prop: 'major_values', value: [-2, 0.5, 1] }
  const fixed = [mode, step, positions]
  expect(preview(fixed)).toEqual(fixed)
  expect(preview([...fixed, ...fixed])).toBeNull()
  expect(preview([mode, positions])).toBeNull()
  expect(preview([mode, { ...step, value: 2 }, positions])).toBeNull()
  expect(preview([mode, step, { ...positions, gid: 'axes_1.yticks' }])).toBeNull()
  for (const value of [[], [0, 0], [1, -1], [NaN], ['1'], [Infinity], Array.from({ length: 1026 }, (_, i) => i)]) {
    expect(preview([mode, step, { ...positions, value }])).toBeNull()
  }
})

it('previews only finite tick lengths on the source axis group', () => {
  const patch = { gid: 'axes_1.xticks', prop: 'length', value: 10.9 }
  const preview = (p: typeof patch) => originAxisStyleEdits(new ApiError('preview', 409, {
    code: 'origin_copy_scale_tick_length', params: { patches: [p] },
  }))
  expect(preview(patch)).toEqual([patch])
  const minor = { gid: 'axes_1.yticks', prop: 'minor_length', value: 3.4 }
  expect(preview(minor)).toEqual([minor])
  const depth = { ...minor, gid: 'axes_0.zticks' }
  expect(preview(depth)).toEqual([depth])
  expect(preview({ ...patch, gid: 'axes_3.yticks', value: 0 })).not.toBeNull()
  for (const invalid of [{ gid: 'axes_1.xaxis' }, { prop: 'width' }, { value: Infinity }, { value: -1 }]) {
    expect(preview({ ...patch, ...invalid })).toBeNull()
  }
})

it('applies scaled font previews only to axis titles and tick labels', () => {
  const patch = { gid: 'axes_0.xticks', prop: 'fontsize', value: 14.94 }
  const preview = (p: { gid: string; prop: string; value: unknown }) => originAxisStyleEdits(new ApiError('preview', 409, {
    code: 'origin_copy_axis_font', params: { patches: [p] },
  }))
  expect(preview(patch)).toEqual([patch])
  const title = { ...patch, gid: 'axes_1.ylabel', value: 18.26 }
  expect(preview(title)).toEqual([title])
  const depth = { ...patch, gid: 'axes_0.zticks', value: 18.05 }
  expect(preview(depth)).toEqual([depth])
  expect(preview({ ...depth, gid: 'axes_0.zlabel' })).toBeNull()
  const scale = { gid: 'axes_1.colorbar', prop: 'tick_fontsize', value: 13.44 }
  expect(preview(scale)).toEqual([scale])
  expect(preview({ ...scale, gid: 'axes_1.yticks' })).toBeNull()
  expect(preview({ ...scale, prop: 'fontsize' })).toBeNull()
  expect(preview({ ...scale, value: 0 })).toBeNull()
  const face = { gid: 'axes_0.yticks', prop: 'fontfamily', value: 'Arial' }
  expect(preview(face)).toEqual([face])
  expect(preview({ ...face, gid: 'axes_0.legend' })).toBeNull()
  expect(preview({ ...face, value: ' ' })).toBeNull()
  for (const [prop, value] of [['style', 'italic'], ['weight', 'bold']]) {
    const attribute = { gid: 'axes_1.xticks', prop, value }
    expect(preview(attribute)).toEqual([attribute])
    expect(preview({ ...attribute, value: 'unknown' })).toBeNull()
    expect(preview({ ...attribute, gid: 'axes_1.title' })).toBeNull()
  }
  const ink = { gid: 'axes_1.colorbar', prop: 'tick_color', value: '#186A83' }
  expect(preview(ink)).toEqual([ink])
  expect(preview({ ...ink, value: '#186A83FF' })).toBeNull()
  expect(preview({ ...ink, gid: 'axes_1.yticks' })).toBeNull()
  for (const invalid of [{ gid: 'axes_1.legend' }, { prop: 'length' }, { value: Infinity }, { value: 0 }, { value: 32768 }]) {
    expect(preview({ ...patch, ...invalid })).toBeNull()
  }
})

it('previews column marker clearance without moving an error to another column', () => {
  const vector = chartVectors.vectors.find(v => v.name === 'column-stem-independent-pen')!
  const old = structuredClone({ model: vector.model, binding: vector.binding }) as unknown as PanelChartState
  const line = old.model.series[2]
  const measured = { ...line.bar_anchor! }
  delete line.bar_anchor!.stem_profiles
  const update = (anchor: unknown) => new ApiError('preview', 409, {
    code: 'origin_copy_symbol_layout', params: { axes: {}, symbols: { [line.id]: { bar_anchor: anchor } } },
  })
  const preview = originAxesLayoutEdit(update(measured), old)
  expect(preview?.model.series[2]).toEqual({ ...line, bar_anchor: measured })
  expect(preview?.model.dataset).toBe(old.model.dataset)
  expect(line.bar_anchor!.stem_profiles).toBeUndefined()
  expect(originAxesLayoutEdit(update(measured), preview!)).toBeNull()
  expect(originAxesLayoutEdit(update({ ...measured, series: 'other' }), old)).toBeNull()
  expect(originAxesLayoutEdit(update({ ...measured, stem_profiles: [] }), old)).toBeNull()
})

it('requires a complete solid ink and opacity pair for each text preview', () => {
  const preview = (patches: unknown, status = 409) => originSolidTextEdits(new ApiError('preview', status, {
    code: 'origin_copy_text_opacity', params: { patches },
  }))
  const pair = (gid: string) => [{ gid, prop: 'color', value: '#91b3e6' }, { gid, prop: 'alpha', value: 1 }]
  const [color, reset] = pair('axes_0.xlabel')
  const both = [...pair('fig.texts_0'), ...pair('axes_1.ylabel')]
  expect(preview(both)).toEqual(both)
  expect(preview(both, 500)).toBeNull()
  const box = [{ gid: 'fig.texts_0', prop: 'bbox_facecolor', value: '#c0e8ff' }, { gid: 'fig.texts_0', prop: 'bbox_alpha', value: 1 }]
  expect(preview([...pair('fig.texts_0'), ...box])).toEqual([...pair('fig.texts_0'), ...box])
  expect(preview([box[0], { ...box[1], prop: 'alpha' }])).toBeNull()
  for (const bad of [
    [], [color], [null, reset], [reset, color], [...both, ...both],
    [color, { ...reset, gid: 'axes_0.ylabel' }], [color, { ...reset, value: .5 }],
    [{ ...color, value: '#AA000099' }, reset], pair('axes_0.lines_0'), pair('figure'),
  ]) expect(preview(bad)).toBeNull()
})
