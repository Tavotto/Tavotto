/**
 * 拖 / 粘贴文件进画布（ADR 0176）的前端判据。主语：**发给后端的上传（名字 / 项目）、放上画布的次数与落点、说给用户的那一句
 * （问题是否带「发送问题反馈」主按钮）**。上传与素材清单用桩，`addPanelToCanvas` 走真的（恢复门因此真的生效）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import golden from '../../../tests/golden/asset_import_extensions.json'
import { finishOriginPageChoice, useOriginPagePicker } from '@/store/originPagePicker'
import { useOriginPageReference } from '@/store/originPageReference'
import chartVectors from '../../../tests/golden/chart_model_vectors.json'
import { formatMessage } from '@/i18n'
import { ApiError, type ImportedAsset, type PanelInfo } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useAssetStore } from '@/store/assetStore'
import { registerGesture } from '@/store/gestureCoordinator'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { controlledCall, deferred, switchProject, switchProjectBack } from '@/test/asyncContext'
import { canvasToDoc, emptyProject } from '@/types/document'

const imports = vi.hoisted(() => ({ importAsset: vi.fn(), checkpoint: vi.fn() }))
vi.mock('@/lib/timelineCheckpoint', async orig => ({
  ...(await orig<typeof import('@/lib/timelineCheckpoint')>()), takeProjectCheckpoint: imports.checkpoint,
}))
vi.mock('@/lib/api', async (orig) => ({ ...(await orig<typeof import('@/lib/api')>()), importAsset: imports.importAsset }))
const gate = vi.hoisted(() => ({
  deferUserEntry: vi.fn((_run: () => void) => 'run' as 'run' | 'deferred' | 'blocked'),
  takeDeferredEntryOutcome: vi.fn(),
}))
vi.mock('@/store/documentRestore', async (orig) => ({ ...(await orig<typeof import('@/store/documentRestore')>()), ...gate }))

import {
  ASSET_EXTENSIONS,
  feedbackAction,
  importAndPlace,
  layoutFolderNames,
  intakeKindOf,
  pastedAssetFiles,
  pastedImageName,
  planIntake,
  reportImageResult,
  reportProblems,
} from './canvasFileIntake'

const file = (name: string, type = '') => new File([new Uint8Array([1])], name, { type })
const info = (id: string): PanelInfo =>
  ({ id, name: id.replace(/\.\w+$/, ''), folder: '.', mtime: 1, kind: 'raster', native_w_mm: 40, native_h_mm: 30, px_w: 400, px_h: 300 }) as PanelInfo
const asset = (name: string, over: Partial<ImportedAsset> = {}): ImportedAsset => ({
  id: name,
  name: name.replace(/\.\w+$/, ''),
  file: name,
  kind: 'raster',
  reused: false,
  renamed: false,
  bytes: 1,
  ...over,
})
const objects = () => useDocumentStore.getState().doc.objects
const say = () => formatMessage(useUiStore.getState().status)

beforeEach(() => {
  vi.clearAllMocks()
  imports.checkpoint.mockResolvedValue({ version: { id: 'v-1' } })
  gate.deferUserEntry.mockReturnValue('run')
  setCurrentProjectId('pj_a')
  const canvases = emptyProject().canvases
  const first = canvases[0]
  useDocumentStore.setState({ canvases, activeCanvasId: first.id, openTabs: [first.id], canvasSessions: {},
    doc: canvasToDoc(first), past: [], future: [], txn: null })
  useUiStore.getState().setStatus(null)
  useDiagSendStore.setState({ capability: { enabled: true } as never, open: false })
  useAssetStore.setState({ panels: [], byId: {}, unsupported: [], loaded: true } as never)
  // 重扫：把「刚导入的」素材装进清单
  vi.spyOn(useAssetStore.getState(), 'load').mockImplementation(async () => {
    const ids = imports.importAsset.mock.results.map((r) => (r.value as Promise<ImportedAsset>))
    const got = await Promise.all(ids.map((p) => p.catch(() => null)))
    const panels = got.filter((a): a is ImportedAsset => !!a).map((a) => info(a.id))
    useAssetStore.setState({ panels, byId: Object.fromEntries(panels.map((p) => [p.id, p])) } as never)
    return { panels } as never
  })
})

describe('layoutFolderNames（项目里的排版目录不是项目包）', () => {
  const item = (name: string, isDirectory: boolean, kind = 'file') => ({
    kind,
    webkitGetAsEntry: () => ({ name, isDirectory }),
  })
  it('只认名字以 .tavotto 结尾的文件夹；同名的普通文件（真项目包）照旧', () => {
    expect([...layoutFolderNames([item('a.tavotto', true), item('b.tavotto', false), item('c', true)])]).toEqual(['a.tavotto'])
    expect(layoutFolderNames(undefined).size).toBe(0)
    expect(layoutFolderNames([{ kind: 'string' }]).size).toBe(0)
  })
})

describe('分类', () => {
  it('后缀表与后端 golden 同源', () => {
    expect([...ASSET_EXTENSIONS].sort()).toEqual(golden.extensions)
  })

  it.each([
    ['fig.png', '', 'asset'],
    ['IRIS.OPJU', '', 'asset'],
    ['FIG.JPG', '', 'asset'],
    ['a.tiff', '', 'asset'],
    ['a.pdf', '', 'asset'],
    ['a.svg', '', 'asset'],
    ['plot.py', '', 'script'],
    ['plot.R', '', 'foreign'],
    ['plot.m', '', 'foreign'],
    ['p.tavotto', '', 'package'],
    ['p.zip', '', 'package'],
    ['photo.webp', '', 'otherImage'],
    ['x.gif', '', 'otherImage'],
    ['data.csv', '', 'other'],
    ['nb.ipynb', '', 'notebook'],
    ['NB.IPYNB', '', 'other'],
    ['.ipynb', '', 'other'],
    ['noext', '', 'other'],
    ['Old Figure.OPJ', '', 'other'],
    ['image', 'image/png', 'asset'],
    ['blob', 'application/pdf', 'asset'],
    ['clip', 'image/webp', 'otherImage'],
  ])('%s (%s) → %s', (name, type, kind) => {
    expect(intakeKindOf({ name, type })).toBe(kind)
  })

  it('一批文件按类型分开，没有哪个被丢', () => {
    const plan = planIntake([file('a.png'), file('b.py'), file('c.R'), file('d.tavotto'), file('e.csv'), file('f.webp')])
    expect(plan.assets.map((f) => f.name)).toEqual(['a.png'])
    expect(plan.scripts.map((f) => f.name)).toEqual(['b.py'])
    expect(plan.foreign.map((f) => f.name)).toEqual(['c.R'])
    expect(plan.packages.map((f) => f.name)).toEqual(['d.tavotto'])
    expect(plan.unsupported).toEqual([
      { name: 'e.csv', image: false },
      { name: 'f.webp', image: true },
    ])
  })
})

describe('importAndPlace', () => {
  it('opens only the rejected graph thumbnail, with no panel or cross-project reuse', async () => {
    const sample = new File(['0123456789'], 'Density.opju')
    imports.importAsset.mockRejectedValueOnce(new ApiError('density', 422, {
      code: 'origin_import_unsupported', params: { page: 'Graph1', preview: [3, 7] },
    }))
    const result = await importAndPlace([sample])
    reportImageResult(result)
    const action = useUiStore.getState().statusAction!
    action.run()
    const preview = useOriginPageReference.getState().reference
    expect(preview).toMatchObject({ kind: 'thumbnail', name: 'Density.opju · Graph1' })
    expect(preview?.kind === 'thumbnail' && preview.png.size).toBe(4)
    expect(objects()).toHaveLength(0)
    setCurrentProjectId('pj_b')
    setCurrentProjectId('pj_a')
    action.run()
    expect(useOriginPageReference.getState().reference).toBeNull()
  })

  it('一张图：按文件名上传、成为素材、放在落点；发起项目随请求带走', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    const canvasId = useDocumentStore.getState().activeCanvasId
    const res = await importAndPlace([file('fig.png')], { place: { canvasId, at: { x: 50, y: 40 } } })
    expect(imports.importAsset).toHaveBeenCalledWith(expect.any(File), 'fig.png', 'pj_a', undefined, undefined)
    expect(res).toMatchObject({ placed: ['fig'], problems: [], aborted: false })
    expect(objects()).toHaveLength(1)
    const [p] = objects()
    // 以落点为中心（与素材卡拖入同一个 `placePanelInPage`）
    expect(p.x + p.w / 2).toBeCloseTo(50, 0)
    expect(p.y + p.h / 2).toBeCloseTo(40, 0)
  })

  it('多张图：全部放上去，只有第一张用落点，其余自然错开不叠在一起', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    const canvasId = useDocumentStore.getState().activeCanvasId
    const res = await importAndPlace([file('a.png'), file('b.png'), file('c.png')], { place: { canvasId, at: { x: 60, y: 40 } } })
    expect(res.placed).toEqual(['a', 'b', 'c'])
    expect(objects()).toHaveLength(3)
    const boxes = objects().map((o) => `${o.x},${o.y}`)
    expect(new Set(boxes).size).toBe(3)
  })

  it('selects an Origin page and places its editable chart with its saved overrides', async () => {
    const vector = chartVectors.vectors.find(v => v.name === 'band-valid')!
    const payload = { chart: { model: vector.model, binding: vector.binding }, omissions: ['calendar_ticks', 'native_range_controls'],
      overrides: [{ gid: 'axes_0.fill_0', prop: 'facecolor', value: '#007788' }] } as unknown as NonNullable<ImportedAsset['imported_chart']>
    imports.importAsset.mockRejectedValueOnce(new ApiError('page', 422, {
      code: 'origin_page_required', params: { pages: ['Graph1', 'Graph2'] },
    }))
    imports.importAsset.mockResolvedValueOnce(asset('graphs - Graph2.svg', { imported_chart: payload, kind: 'svg' }))
    const project = file('graphs.opju')
    const pending = importAndPlace([project])
    await vi.waitFor(() => expect(useOriginPagePicker.getState().request?.pages).toEqual(['Graph1', 'Graph2']))
    finishOriginPageChoice('Graph2')
    const result = await pending
    expect(imports.importAsset).toHaveBeenLastCalledWith(project, project.name, 'pj_a', 'Graph2', undefined)
    expect(result.problems).toEqual([])
    expect(result.numericDateAxes).toEqual(['graphs.opju'])
    reportImageResult(result)
    expect(say()).toContain('日期标签和日历刻度间距尚未还原')
    expect(say()).toContain('播放、预设时段和自动切换刻度模式需要在 Origin 中操作')
    expect(objects()[0]).toMatchObject({ chart: payload.chart, overrides: payload.overrides })
  })

  const chartAsset = (id: string) => {
    const { model, binding } = chartVectors.vectors.find(v => v.name === 'band-valid')!
    return asset(id, { kind: 'svg', imported_chart: {
      chart: { model, binding }, overrides: [], omissions: [],
    } as unknown as NonNullable<ImportedAsset['imported_chart']> })
  }

  it('waits for a full schema 3 checkpoint before placing the first chart in a restored project', async () => {
    const ready = deferred<'ran'>()
    gate.deferUserEntry.mockReturnValueOnce('deferred')
    gate.takeDeferredEntryOutcome.mockReturnValueOnce(ready.promise)
    const saved = deferred<{ skipped: true; version: { id: string } }>()
    imports.checkpoint.mockReturnValueOnce(saved.promise)
    imports.importAsset.mockResolvedValueOnce(chartAsset('restored.svg'))
    const pending = importAndPlace([file('restored.svg')])
    await vi.waitFor(() => expect(gate.deferUserEntry).toHaveBeenCalled())
    expect(imports.checkpoint).not.toHaveBeenCalled()
    const state = useDocumentStore.getState
    state().addCanvas('Second')
    const before = state().buildProject()
    gate.deferUserEntry.mock.calls[0][0]()
    ready.resolve('ran')
    await vi.waitFor(() => expect(imports.checkpoint).toHaveBeenCalledOnce())
    expect(imports.checkpoint.mock.calls[0][0]).toMatchObject({ auto: true, programName: true, allowEmpty: true })
    expect(imports.checkpoint.mock.calls[0][1]).toMatchObject({ schema: 3, canvases: before.canvases })
    expect(objects()).toHaveLength(0)
    saved.resolve({ skipped: true, version: { id: 'v-prev' } })
    expect((await pending).placed).toEqual(['restored'])
    expect(state().buildProject().schema).toBe(4)
  })

  it('does not upgrade a document after a queued import was discarded', async () => {
    gate.deferUserEntry.mockReturnValueOnce('deferred')
    gate.takeDeferredEntryOutcome.mockResolvedValueOnce('dropped')
    imports.importAsset.mockResolvedValueOnce(chartAsset('discarded.svg'))
    expect((await importAndPlace([file('discarded.svg')])).aborted).toBe(true)
    expect(imports.checkpoint).not.toHaveBeenCalled()
    expect(objects()).toHaveLength(0)
  })

  it.each(['offline', 'empty', 'skipped without a version'])('keeps only ordinary images when the backup is %s', async cause => {
    imports.importAsset.mockResolvedValueOnce(chartAsset('a.svg')).mockResolvedValueOnce(asset('b.png'))
    if (cause === 'offline') imports.checkpoint.mockRejectedValueOnce(new Error('timeline offline'))
    else imports.checkpoint.mockResolvedValueOnce(cause === 'empty' ? null : { skipped: true })
    const result = await importAndPlace([file('a.opju'), file('b.png')])
    expect(result.placed).toEqual(['b'])
    expect(result.problems).toMatchObject([{ name: 'a.opju' }])
    expect(objects()).toMatchObject([{ fileId: 'b.png' }])
    expect(useDocumentStore.getState().buildProject().schema).toBe(3)
  })

  it.each(['project', 'reload', 'canvas', 'edit'])('drops an obsolete chart checkpoint after a %s change', async change => {
    const saved = deferred<{ version: { id: string } }>()
    imports.checkpoint.mockReturnValueOnce(saved.promise)
    imports.importAsset.mockResolvedValueOnce(chartAsset('late.svg'))
    const pending = importAndPlace([file('late.opju')])
    await vi.waitFor(() => expect(imports.checkpoint).toHaveBeenCalledOnce())
    const state = useDocumentStore.getState
    if (change === 'project') {
      switchProject('pj_b')
      switchProjectBack()
    } else if (change === 'reload') useDocumentStore.setState({ loadSeq: state().loadSeq + 1 })
    else if (change === 'canvas') state().addCanvas('Other')
    else useDocumentStore.setState({ doc: { ...state().doc, name: 'Edited while saving' } })
    const before = state().buildProject()
    saved.resolve({ version: { id: 'v-old' } })
    expect((await pending).aborted).toBe(true)
    expect(state().buildProject().canvases).toEqual(before.canvases)
  })

  it.each([false, true])('导回完整显示框的 SVG，在同一条历史中恢复图与留白（带呈现 %s）', async (withLook) => {
    const { model, binding } = chartVectors.vectors.find(v => v.name === 'band-valid')!
    const crop = { x: 0.1, y: 0, w: 0.65, h: 1 }
    // 文件 40 × 30。带呈现时，原图宽 40 裁成 26，转 90° 得 36 × 26，每边再加 2。
    const imported_chart = {
      chart: { model, binding }, omissions: [], overrides: [],
      computed_frame: { version: 1, source: 'computed-svg', edit_basis: 'source-viewport-pt',
        source_viewport_pt: [100, 80], rect_pt: [-1, -2, 40 * 72 / 25.4, (withLook ? 36 : 30) * 72 / 25.4] },
      presentation: withLook ? { frame_mm: [40, 36], crop, rotation: 90, flip_v: true, opacity: 0.6, pad_mm: [2, 2, 2, 2] } : undefined,
    } as NonNullable<ImportedAsset['imported_chart']>
    imports.importAsset.mockResolvedValueOnce(asset('again.svg', { kind: 'svg', imported_chart }))
    const state = useDocumentStore.getState
    const before = state().doc
    await importAndPlace([file('again.svg')])
    const after = state().doc
    expect(objects()[0]).toMatchObject({
      chart: imported_chart.chart, chartFrame: { version: 1, renderProfile: 'native-manifest/2', originPt: [-1, -2] },
      ...(withLook ? { nativeW: 40, nativeH: 36, w: 36, h: 26, crop, rotation: 90, flipV: true, opacity: 0.6 }
        : { nativeW: 40, nativeH: 30, w: 40, h: 30 }),
    })
    expect(after.framePad).toEqual(withLook ? { l: 2, t: 2, r: 2, b: 2 } : before.framePad)
    state().undo()
    expect(state().doc).toEqual(before)
    state().redo()
    expect(state().doc).toEqual(after)
  })

  it('reports stored group counts even when all native objects are present', async () => {
    const vector = chartVectors.vectors.find(v => v.name === 'stored-group-count-current')!
    const payload = { chart: { model: vector.model, binding: vector.binding }, omissions: [], overrides: [],
      origin_source: { sha256: 'a'.repeat(64), page: 'Graph1' } } as unknown as NonNullable<ImportedAsset['imported_chart']>
    imports.importAsset.mockResolvedValueOnce(asset('counts.svg', { imported_chart: payload, kind: 'svg' }))
    const result = await importAndPlace([file('counts.opju')])
    expect(result.storedHistogramCounts).toEqual(['counts.opju'])
    reportImageResult(result)
    expect(say()).toContain('直方图沿用工程保存的计数')
  })

  it('opens all chosen pages in order and retains successful pages around a failed page', async () => {
    const pages = ['Image1', 'Missing', 'Graph1']
    const digest = 'a'.repeat(64)
    const chart = chartVectors.vectors.find(v => v.name === 'band-valid')!
    const native = (page: string) => asset(`Atlas - ${page}.svg`, { kind: 'svg', imported_chart: {
      chart: { model: chart.model, binding: chart.binding }, overrides: [],
      omissions: page === 'Graph1' ? ['axis_format', 'axis_break', 'axis_break'] : ['axis_format'],
      origin_source: { sha256: digest, page },
    } as unknown as NonNullable<ImportedAsset['imported_chart']> })
    imports.importAsset.mockRejectedValueOnce(new ApiError('choose', 422, { code: 'origin_page_required', params: { pages } }))
      .mockResolvedValueOnce(native('Image1'))
      .mockRejectedValueOnce(new ApiError('unsupported', 422, { code: 'origin_import_unsupported', params: { detail: 'plot' } }))
      .mockResolvedValueOnce(native('Graph1'))
    const input = file('Atlas.opju')
    const pending = importAndPlace([input])
    await vi.waitFor(() => expect(useOriginPagePicker.getState().request?.pages).toEqual(pages))
    finishOriginPageChoice(pages)
    const result = await pending
    expect(result.placed).toEqual(['Atlas - Image1', 'Atlas - Graph1'])
    expect(result.problems.map(p => p.name)).toEqual(['Atlas.opju · Missing'])
    expect(result.axisBreaks).toEqual(['Atlas.opju · Graph1'])
    reportImageResult(result)
    expect(say()).toContain('Atlas.opju · Missing')
    expect(say()).toContain('Atlas.opju · Graph1 的原图有断轴')
    expect(result.axisFormatDefaults).toEqual(['Atlas.opju · Image1', 'Atlas.opju · Graph1'])
    const state = useDocumentStore.getState()
    expect(state.openTabs).toHaveLength(2)
    expect(state.buildProject().canvases.map(c => c.objects.map(p => p.type === 'panel' && p.originProject?.page)))
      .toEqual([['Image1'], ['Graph1']])
    expect(imports.importAsset.mock.calls.slice(2).map(args => [args[0], args[3]])).toEqual([
      [{ originSha256: digest }, 'Missing'], [{ originSha256: digest }, 'Graph1'],
    ])
  })

  it('keeps other dropped files on their canvas and retries an unavailable page archive with the original file', async () => {
    const pages = ['Left', 'Right']
    let digest = 'b'.repeat(64)
    const chart = chartVectors.vectors.find(v => v.name === 'band-valid')!
    const input = file('Pair.opju')
    const photo = file('photo.png')
    const home = useDocumentStore.getState().activeCanvasId
    imports.importAsset.mockImplementation(async (source: File | { originSha256: string }, name: string, _pj: string, page?: string) => {
      if (name === photo.name) return asset(photo.name)
      if (!page) throw new ApiError('choose', 422, { code: 'origin_page_required', params: { pages } })
      if ('originSha256' in source) throw new ApiError('gone', 409, { code: 'origin_import_source_unavailable' })
      return asset(`Pair - ${page}.svg`, { imported_chart: { origin_source: { sha256: digest, page }, omissions: [],
        overrides: [], chart: { model: chart.model, binding: chart.binding } } as unknown as ImportedAsset['imported_chart'] })
    })
    const open = async (files: File[]) => {
      const pending = importAndPlace(files)
      await vi.waitFor(() => expect(useOriginPagePicker.getState().request?.pages).toEqual(pages))
      finishOriginPageChoice(pages)
      expect((await pending).problems).toEqual([])
    }
    await open([input, photo])
    expect(imports.checkpoint).toHaveBeenCalledOnce()
    expect(imports.checkpoint.mock.calls[0][1]).toMatchObject({ schema: 3, canvases: [{ objects: [] }] })
    expect(imports.importAsset.mock.calls.slice(2, 4).map(call => [call[0], call[3]])).toEqual([
      [{ originSha256: digest }, 'Right'], [input, 'Right'],
    ])
    const state = useDocumentStore.getState()
    const original = state.buildProject().canvases
    expect(original[0].id).toBe(home)
    expect(original.map(c => c.objects.map(p => p.type === 'panel' && p.fileId)))
      .toEqual([['photo.png'], ['Pair - Left.svg'], ['Pair - Right.svg']])
    await open([input])
    expect(useDocumentStore.getState().buildProject().canvases).toEqual(original)
    // Two different OPJUs can supply identical page SVGs. Save each one back to its own native source.
    digest = 'd'.repeat(64)
    await open([input])
    const reopened = useDocumentStore.getState().buildProject().canvases
    expect(imports.checkpoint).toHaveBeenCalledOnce()
    expect(reopened.slice(0, 3)).toEqual(original)
    expect(reopened.slice(3).map(c => c.objects.map(p => p.type === 'panel' && p.originProject)))
      .toEqual(pages.map(page => [{ page, sha256: digest }]))
  })

  it('defers opening the full set of graph pages as one action during document restore', async () => {
    const pages = Array.from({ length: 10 }, (_, i) => `Graph${i + 1}`)
    const held: (() => void)[] = []
    gate.deferUserEntry.mockImplementation(run => { held.push(run); return 'deferred' })
    imports.importAsset.mockImplementation(async (_file: File, _name: string, _pj: string, page?: string) => {
      if (!page) throw new ApiError('choose', 422, { code: 'origin_page_required', params: { pages } })
      return asset(page + '.svg')
    })
    const pending = importAndPlace([file('report.opju')])
    await vi.waitFor(() => expect(useOriginPagePicker.getState().request?.pages).toEqual(pages))
    finishOriginPageChoice(pages)
    await pending
    expect(held).toHaveLength(1)
    expect(objects()).toHaveLength(0)
    gate.deferUserEntry.mockReturnValue('run')
    held[0]()
    expect(useDocumentStore.getState().buildProject().canvases.map(c => c.objects[0]?.name)).toEqual(pages)
  })

  it('says why a layer is missing before the choice and after the page is placed', async () => {
    imports.importAsset.mockRejectedValueOnce(new ApiError('layer', 422, {
      code: 'origin_layer_required',
      params: { page: 'Graph1', total: 2, missing: 1, layers: [1], reasons: ['origin_automatic_bins'] },
    }))
    const chart = chartVectors.vectors.find(v => v.name === 'band-valid')!
    imports.importAsset.mockResolvedValueOnce(asset('CornerHist - Graph1 - L1.svg', { kind: 'svg', imported_chart: {
      chart: { model: chart.model, binding: chart.binding }, overrides: [], omissions: ['other_layers'], hidden_layers: 1,
      origin_source: { sha256: 'a'.repeat(64), page: 'Graph1', layer: 1 },
    } as unknown as NonNullable<ImportedAsset['imported_chart']> }))
    const pending = importAndPlace([file('CornerHist.opju')])
    await vi.waitFor(() => expect(useOriginPagePicker.getState().request?.layers).toMatchObject({ total: 2, missing: 1 }))
    expect(formatMessage(useOriginPagePicker.getState().request!.layers!.reason!))
      .toBe('直方图使用了自动分箱。在 Origin 中指定箱宽并保存后，可再次尝试。')
    finishOriginPageChoice('1')
    const result = await pending
    expect(result.hiddenLayers).toEqual({ 1: ['CornerHist.opju'] })
    reportImageResult(result)
    expect(say()).toContain('CornerHist.opju 另有 1 层未显示，请在 Origin 中查看。')
  })

  it('carries page and layer choices through the same file import', async () => {
    imports.importAsset.mockRejectedValueOnce(new ApiError('page', 422, {
      code: 'origin_page_required', params: { pages: ['Graph1', 'Graph2'] },
    }))
    imports.importAsset.mockRejectedValueOnce(new ApiError('layer', 422, {
      code: 'origin_layer_required', params: { page: 'Graph2', total: 3, layers: [1, 3] },
    }))
    imports.importAsset.mockResolvedValueOnce(asset('graphs - Graph2 - L3.svg', { kind: 'svg' }))
    const project = file('graphs.opju')
    const pending = importAndPlace([project])
    await vi.waitFor(() => expect(useOriginPagePicker.getState().request?.pages).toContain('Graph2'))
    finishOriginPageChoice('Graph2')
    await vi.waitFor(() => expect(useOriginPagePicker.getState().request).toMatchObject({
      name: 'Graph2', pages: ['1', '3'], layers: { total: 3, missing: 1 },
    }))
    finishOriginPageChoice('3')
    expect((await pending).problems).toEqual([])
    expect(imports.importAsset).toHaveBeenLastCalledWith(project, project.name, 'pj_a', 'Graph2', 3)
  })

  it('没有项目（playground / MCP 画布）：不发请求，说清没有项目文件夹可放', async () => {
    setCurrentProjectId(null)
    const res = await importAndPlace([file('a.png'), file('b.png')])
    expect(imports.importAsset).not.toHaveBeenCalled()
    expect(res.placed).toEqual([])
    expect(res.problems).toHaveLength(2)
    expect(formatMessage(res.problems[0].reason)).toContain('项目文件夹')
    reportImageResult(res)
    expect(say()).toContain('2')
  })

  it('上传期间切到了别的画布：不带落点（旧画布的页面坐标放到别处会落在页外）', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    const res = await importAndPlace([file('a.png')], { place: { canvasId: 'c_gone', at: { x: 9999, y: 9999 } } })
    expect(res.placed).toEqual(['a'])
    const [p] = objects()
    expect(p.x).toBeLessThan(500)
  })

  it('指定了画布：上传期间切到同项目的另一张画布 → 整批作废，不放进新画布（Codex 线程 4656678194）', async () => {
    const origin = useDocumentStore.getState().activeCanvasId
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => {
      useDocumentStore.setState({ activeCanvasId: 'c_other' })
      return asset(name)
    })
    const res = await importAndPlace([file('a.png')], { canvasId: origin })
    expect(res).toMatchObject({ aborted: true, placed: [], problems: [] })
    expect(objects()).toHaveLength(0)
  })

  it('指定了画布：重扫素材清单期间换了画布 → 同样作废', async () => {
    const origin = useDocumentStore.getState().activeCanvasId
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    vi.spyOn(useAssetStore.getState(), 'load').mockImplementation(async () => {
      useDocumentStore.setState({ activeCanvasId: 'c_other' })
      useAssetStore.setState({ byId: { 'a.png': info('a.png') } } as never)
      return null as never
    })
    const res = await importAndPlace([file('a.png')], { canvasId: origin })
    expect(res.aborted).toBe(true)
    expect(objects()).toHaveLength(0)
  })

  it('指定了画布且没换：照常放', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    const res = await importAndPlace([file('a.png')], { canvasId: useDocumentStore.getState().activeCanvasId })
    expect(res).toMatchObject({ placed: ['a'], aborted: false })
    expect(objects()).toHaveLength(1)
  })

  it('有的成、有的不成：成的照放，不成的带着后端原因', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => {
      if (name === 'bad.png') throw new ApiError('x', 415, { code: 'asset_import_unsupported_type', params: {} })
      return asset(name)
    })
    const res = await importAndPlace([file('ok.png'), file('bad.png')])
    expect(res.placed).toEqual(['ok'])
    expect(res.problems).toHaveLength(1)
    expect(res.problems[0].name).toBe('bad.png')
    expect(formatMessage(res.problems[0].reason)).toContain('PNG')
  })

  it('上传完项目换了：整批作废，什么都不放、什么都不说', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => {
      setCurrentProjectId('pj_b')
      return asset(name)
    })
    const res = await importAndPlace([file('a.png')])
    expect(res).toMatchObject({ aborted: true, placed: [], problems: [] })
    expect(objects()).toHaveLength(0)
    reportImageResult(res)
    expect(useUiStore.getState().status).toBeNull()
  })

  it('重扫素材清单期间项目换了：同样整批作废，A 项目的素材绝不放进 B 项目的画布', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    vi.spyOn(useAssetStore.getState(), 'load').mockImplementation(async () => {
      setCurrentProjectId('pj_b')
      useAssetStore.setState({ byId: { 'a.png': info('a.png') } } as never)
      return null as never
    })
    const res = await importAndPlace([file('a.png')])
    expect(res.aborted).toBe(true)
    expect(objects()).toHaveLength(0)
  })

  it('后端说放进去了、重扫的清单里却没有：算没成，不静默', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    vi.spyOn(useAssetStore.getState(), 'load').mockImplementation(async () => ({ panels: [] }) as never)
    const res = await importAndPlace([file('ghost.png')])
    expect(res.placed).toEqual([])
    expect(res.problems).toHaveLength(1)
    expect(objects()).toHaveLength(0)
  })

  it('恢复门关着：不丢，排到文档就绪再放（经 addPanelToCanvas 的 deferUserEntry）', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    let queued: (() => void) | null = null
    gate.deferUserEntry.mockImplementation(((run: () => void) => {
      queued = run
      gate.deferUserEntry.mockReturnValue('run')
      return 'deferred'
    }) as never)
    await importAndPlace([file('late.png')])
    expect(objects()).toHaveLength(0)
    expect(queued).not.toBeNull()
    queued!()
    expect(objects()).toHaveLength(1)
  })

  it('上传挂起期间用户开了手势（事务）：放置先收手势再放，取消手势不丢图、一次撤销只撤图', async () => {
    let release!: () => void
    imports.importAsset.mockImplementation(
      (_f: Blob, name: string) => new Promise<ImportedAsset>((r) => (release = () => r(asset(name)))),
    )
    const pending = importAndPlace([file('late.png')])
    // 用户在上传期间开始了一次拖动：事务开着，手势登记了自己的收尾
    const doc = useDocumentStore.getState()
    doc.beginTxn({ key: 'x' } as never)
    const unregister = registerGesture(() => useDocumentStore.getState().endTxn())
    release()
    await pending
    unregister()
    expect(useDocumentStore.getState().txn).toBeNull()
    // 手势已被收尾（提交），之后「取消」不会回滚图
    useDocumentStore.getState().endTxn({ discard: true })
    expect(objects()).toHaveLength(1)
    // 撤销一次：图作为独立一条历史被撤掉，且只撤了它
    const before = useDocumentStore.getState().past.length
    expect(before).toBeGreaterThanOrEqual(1)
    useDocumentStore.getState().undo()
    expect(objects()).toHaveLength(0)
  })

  it('素材重扫挂起期间用户开始拖动：回来放图先收手势，之后取消拖动图仍在、一次撤销只撤图（异步上下文夹具，#1831 P1）', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name))
    const rescan = controlledCall<[], null>()
    const listed = async () => {
      useAssetStore.setState({ panels: [info('late.png')], byId: { 'late.png': info('late.png') } } as never)
      return rescan.fn()
    }
    vi.spyOn(useAssetStore.getState(), 'load').mockImplementation(listed as never)
    const canvasId = useDocumentStore.getState().activeCanvasId
    const pending = importAndPlace([file('late.png')], { place: { canvasId, at: { x: 20, y: 20 } } })
    await rescan.reached(1) // 上传已完成，停在素材清单重扫里
    // 此刻用户按下鼠标开始拖动一个对象：事务开着，手势登记了自己的收尾
    useDocumentStore.getState().beginTxn({ key: 'drag' } as never)
    const unregister = registerGesture(() => useDocumentStore.getState().endTxn())
    rescan.resolve(1, null)
    const res = await pending
    unregister()
    expect(res.placed).toEqual(['late'])
    expect(useDocumentStore.getState().txn).toBeNull() // 手势已被收尾，放图没有并进它
    // 之后「取消」那次拖动：不应回滚图
    useDocumentStore.getState().endTxn({ discard: true })
    expect(objects()).toHaveLength(1)
    useDocumentStore.getState().undo() // 一次撤销只撤图
    expect(objects()).toHaveLength(0)
  })

  it('同名同内容复用：照样放上画布（用户要的是放一张）', async () => {
    imports.importAsset.mockImplementation(async (_f: Blob, name: string) => asset(name, { reused: true }))
    const res = await importAndPlace([file('fig.png')])
    expect(res.placed).toEqual(['fig'])
    expect(objects()).toHaveLength(1)
  })
})

describe('说给用户的那一句', () => {
  it('说明已经放上的 Origin 图使用了默认轴样式', () => {
    reportImageResult({ placed: ['iris.svg'], problems: [], aborted: false, axisBreaks: ['iris.opju'] })
    expect(say()).toContain('iris.opju 的原图有断轴')
    reportImageResult({ placed: ['iris.svg'], problems: [], aborted: false, axisFormatDefaults: ['iris.opju'] })
    expect(say()).toContain('iris.opju')
    expect(say()).toContain('默认样式')
  })

  it('按文件说明自动标题的取列方式和仍待解析的图例引用', () => {
    reportImageResult({ placed: ['a.svg', 'b.svg'], problems: [], aborted: false,
      captionDefaults: ['auto.opju'], unresolvedCaptions: ['custom.opju'], approximateTextStyles: ['labels.opju'] })
    expect(say()).toContain('auto.opju')
    expect(say()).toContain('第一条曲线')
    expect(say()).toContain('custom.opju')
    expect(say()).toContain('引用表达式')
    expect(say()).toContain('labels.opju')
    expect(say()).toContain('Origin 代码')
  })

  it('分别提示已导入的报表外观与未解析的单元格', () => {
    reportImageResult({ placed: ['fit', 'custom'], problems: [], aborted: false,
      approximateTableStyles: ['fit.opju'], unresolvedTables: ['custom.opju'] })
    expect(say()).toContain('「fit.opju」中的报表保留原结果')
    expect(say()).toContain('改数据不会重算')
    expect(say()).toContain('「custom.opju」中有工作表')
  })

  it('说明柱宽估算并保留同批次其他图的轴样式提示', () => {
    reportImageResult({ placed: ['tips.svg'], problems: [], aborted: false, estimatedBarWidths: ['tips.opju'] })
    expect(say()).toContain('tips.opju')
    expect(say()).toContain('柱宽')
    reportImageResult({ placed: ['tips.svg', 'iris.svg'], problems: [], aborted: false,
      approximateBoxLayouts: ['penguins.opju'], estimatedBarWidths: ['tips.opju'], axisFormatDefaults: ['iris.opju'], colorbarStyleDefaults: ['flights.opju'],
      missingReferenceLines: ['response.opju'] })
    expect(say()).toContain('response.opju')
    expect(say()).toContain('penguins.opju')
    expect(say()).toContain('flights.opju')
    expect(say()).toContain('tips.opju')
    expect(say()).toContain('iris.opju')
  })

  it('放成了：静默做完并说一句（单张说名字，多张说张数），没有按钮', () => {
    reportImageResult({ placed: ['fig'], problems: [], aborted: false })
    expect(say()).toContain('fig')
    expect(useUiStore.getState().statusAction).toBeNull()
    reportImageResult({ placed: ['a', 'b', 'c'], problems: [], aborted: false })
    expect(say()).toContain('3')
  })

  it('有问题：一句话 + 「发送问题反馈」主按钮，错误语气；按钮打开反馈对话框', () => {
    reportProblems([{ name: 'a.csv' }])
    const s = useUiStore.getState()
    expect(s.statusTone).toBe('error')
    expect(s.statusAction).not.toBeNull()
    expect(formatMessage(s.statusAction!.label)).toBe('发送问题反馈')
    s.statusAction!.run()
    expect(useDiagSendStore.getState().open).toBe(true)
  })

  it('旧版 .opj 说清怎么转，不引去发反馈；和别的文件一起时照旧报个数', () => {
    reportProblems([{ name: 'Old Figure.OPJ' }])
    expect(say()).toBe('暂不支持旧版 .opj 工程。在 Origin 中另存为 .opju 后即可打开「Old Figure.OPJ」。')
    expect(useUiStore.getState().statusAction).toBeNull()
    reportProblems([{ name: 'a.opj' }, { name: 'b.csv' }])
    expect(say()).toContain('2')
  })

  it('图片格式接不住的那一句点出能放的格式；别的类型点出能放图片、脚本和项目包', () => {
    reportProblems([{ name: 'p.webp', image: true }])
    expect(say()).toContain('p.webp')
    expect(say()).toContain('PNG')
    reportProblems([{ name: 'data.csv' }])
    expect(say()).toContain('data.csv')
    expect(say()).toContain('项目包')
    expect(say()).not.toContain('Python 脚本')
  })

  it('Origin 工程打不开：第一行只说没放进去，第二行说怎么做；英文原因只在「详情」里', async () => {
    imports.importAsset.mockRejectedValueOnce(new ApiError('refused', 422, {
      code: 'origin_import_unsupported',
      params: { detail: 'Unsupported Origin 10.4 heatmap transparency', reasons: ['origin_heatmap_transparency'] },
    }))
    const result = await importAndPlace([new File(['0123456789'], '透明热图.opju')])
    reportImageResult(result)
    expect(say().trim()).toBe('「透明热图.opju」没能放进画布。')
    const { statusSubline, statusSecondaryAction } = useUiStore.getState()
    expect(formatMessage(statusSubline!)).toBe('在 Origin 中将热图的透明度恢复为默认后，可再次尝试。')
    statusSecondaryAction!.run()
    const confirm = useUiStore.getState().confirm!
    expect(formatMessage(confirm.note!)).toBe('Unsupported Origin 10.4 heatmap transparency')
    confirm.resolve(false)
  })

  it('多个没成：汇成一句，仍带按钮；混着成功也是问题说话', () => {
    reportImageResult({ placed: ['ok'], problems: [{ name: 'a' }, { name: 'b' }], aborted: false })
    expect(say()).toContain('2')
    expect(useUiStore.getState().statusAction).not.toBeNull()
  })

  it('反馈入口被关掉（引擎说不可用）：不给按钮，句子照说', () => {
    useDiagSendStore.setState({ capability: null })
    expect(feedbackAction()).toBeUndefined()
    reportProblems([{ name: 'a.csv' }])
    expect(say()).toContain('a.csv')
    expect(useUiStore.getState().statusAction).toBeNull()
  })

  it('没有问题也没有成功：什么都不说', () => {
    expect(reportProblems([])).toBe(false)
    reportImageResult({ placed: [], problems: [], aborted: false })
    expect(useUiStore.getState().status).toBeNull()
  })
})

describe('剪贴板图片', () => {
  const at = new Date(2026, 10, 10, 21, 34, 55)
  it('截图的占位名换成 pasted-时间戳；真有名字的沿用；扩展名按媒体类型', () => {
    expect(pastedImageName({ name: 'image.png', type: 'image/png' }, at)).toBe('pasted-20261110-213455.png')
    expect(pastedImageName({ name: '', type: 'image/jpeg' }, at)).toBe('pasted-20261110-213455.jpg')
    expect(pastedImageName({ name: 'image.png', type: '' }, at, 1)).toBe('pasted-20261110-213455-2.png')
    expect(pastedImageName({ name: 'Fig 3.png', type: 'image/png' }, at)).toBe('Fig 3.png')
  })

  it('只取能放上画布的文件；files 空时看 items', () => {
    const png = file('image.png', 'image/png')
    expect(pastedAssetFiles({ files: [png, file('a.csv')] as never, items: [] as never })).toEqual([png])
    const item = { kind: 'file', getAsFile: () => png }
    expect(pastedAssetFiles({ files: [] as never, items: [item, { kind: 'string', getAsFile: () => null }] as never })).toEqual([png])
    expect(pastedAssetFiles(null)).toEqual([])
  })
})
