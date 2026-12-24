/**
 * 样式刷点图套用的次序（ADR 0250）。与 `scripts/dev/startup_models/StyleBrush.tla` 的反例一一对应：
 * any-document / write-after-esc / ask-once / old-figure / no-deadline。
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineRenderOptions, LicenseStatus, Manifest, ProfileRecord } from '@/lib/api'
import type { BrushItem } from '@/lib/styleBrush'
import { loadStyleops, setStyleopsSource } from '@/lib/styleops/kernel'
import type { PanelObject, PanelOverride } from '@/types/document'
import { setOverride } from './actions'
import { applyBrushTo, applyBrushToAll, batchTargets, changeBrush, flushBrush, outcomeText, READ_MS, removeBrush, useBrushStore, type BatchOutcome } from './brushStore'
import { useDocumentStore } from './documentStore'
import { registerGesture } from './gestureCoordinator'
import { useLicenseStore } from './licenseStore'
import { useProfileStore } from './profileStore'
import { useRenderStore } from './renderStore'

type Reply = { rev: number; manifest: Manifest; svg?: string; preview?: { mode: 'raster'; reason: string } }
const calls: { file: string; overrides: PanelOverride[]; ok: (r: Reply) => void; no: (e: Error) => void }[] = []
const patch = vi.fn()
const specfix = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (file: string, overrides: PanelOverride[], _o?: EngineRenderOptions) =>
    new Promise<Reply>((ok, no) => calls.push({ file, overrides: structuredClone(overrides), ok, no })),
  engineSpecfix: (...a: unknown[]) => specfix(...a),
  updateProfile: (...a: unknown[]) => patch(...a),
  deleteProfile: async () => ({ ok: true }),
}))

const fig = (id: string): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 40, h: 30, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 40, nativeH: 30, script: 'fig.py', overrides: [] }) as unknown as PanelObject
const width: BrushItem = { id: 'w', role: 'line', prop: 'linewidth', value: 2, on: true }
const record = (items: BrushItem[], revision = 1): ProfileRecord =>
  ({ id: 'b1', kind: 'brush', revision, display_name: '投稿', data: { items } }) as unknown as ProfileRecord

/** 引擎按这次的 override 画完 */
async function reply(n = 0, x = 0, raster = false) {
  const c = calls.splice(n, 1)[0]
  const value = (c.overrides.find((o) => o.prop === 'linewidth')?.value ?? 1) as number
  c.ok({ rev: 1, ...(raster ? { preview: { mode: 'raster' as const, reason: 'complexity' } } : { svg: '<svg/>' }), manifest: { stem: c.file, size_mm: [40, 30], elements: [{ gid: 'l', role: 'line', label: '曲线', bbox: [x, 0, 1, 1], draggable: false, editable: [{ prop: 'linewidth', type: 'number', value }, { prop: 'alpha', type: 'number', value: 1 }] }] } as unknown as Manifest })
  await settle()
}
const settle = async () => {
  for (let i = 0; i < 12; i++) await vi.advanceTimersByTimeAsync(1)
}
/** 不算第一次改图时自动钉下的排版口径（`figure.text_box_centering`） */
const overrides = (id: string) => ((useDocumentStore.getState().doc.objects.find((o) => o.id === id) as PanelObject | undefined)?.overrides ?? []).filter((o) => o.gid !== 'figure')
const past = () => useDocumentStore.getState().past.length
const s = () => useBrushStore.getState()

beforeAll(async () => {
  setStyleopsSource(async () => new Uint8Array(readFileSync(path.resolve(process.cwd(), 'src/lib/styleops/styleops.wasm'))))
  // 先编译好：`settle` 只推进固定几轮，机器忙时冷编译会来不及
  await loadStyleops()
})
beforeEach(() => {
  vi.useFakeTimers()
  calls.length = 0
  patch.mockReset()
  specfix.mockReset()
  useRenderStore.getState().clear()
  useDocumentStore.setState((d) => ({ documentId: 'doc1', past: [], future: [], canvases: d.canvases.filter((c) => c.id === d.activeCanvasId), canvasSessions: {}, doc: { ...d.doc, objects: [fig('a'), fig('b')] } }))
  useLicenseStore.setState({ status: { enabled: true, licensed: true, state: 'active', features: ['style-brush'] } as unknown as LicenseStatus })
  useProfileStore.setState({ brushes: [record([width])], loaded: true, conflict: null, error: null })
  useBrushStore.setState({ armed: null, waiting: [], outcome: null, drafts: {}, editing: null, saveError: null })
})
afterEach(() => {
  s().cancel()
  vi.useRealTimers()
})

async function click(id: string, keep = false) {
  s().arm('b1', keep)
  void applyBrushTo(id)
  await settle()
}

describe('点图套用', () => {
  it('没画过的图先请求渲染，读到后写成一条历史；单击只用一次', async () => {
    await click('a')
    expect(s().armed).toBeNull()
    expect(s().waiting).toEqual(['a'])
    expect(overrides('a')).toEqual([])
    await reply()
    expect(overrides('a')).toMatchObject([{ gid: 'l', prop: 'linewidth', value: 2 }])
    expect(past()).toBe(1)
    await reply()
    expect(s().waiting).toEqual([])
    expect(outcomeText(s().outcome!)).toBe('已应用于「a」，共 1 处')
  })

  it('已经是此样式：不写、不留历史', async () => {
    await click('a')
    await reply()
    await reply()
    await click('a')
    expect(past()).toBe(1)
    expect(outcomeText(s().outcome!)).toBe('「a」已是此样式')
  })

  it('等图期间换了文档：不写，也不在新文档里报旧结果', async () => {
    await click('a')
    useDocumentStore.setState({ documentId: 'doc2' })
    await reply()
    expect(overrides('a')).toEqual([])
    expect(s()).toMatchObject({ waiting: [], outcome: null })
  })

  it('等图期间按 Esc：不写；之后再点照常', async () => {
    await click('a')
    s().cancel()
    await reply()
    expect(overrides('a')).toEqual([])
    await click('a')
    expect(overrides('a')).toHaveLength(1)
  })

  it('等图期间那张图又被改了：按新的样子再请求，不用旧元素表，也不丢掉用户的改动', async () => {
    await click('a')
    setOverride('a', 'l', 'alpha', 0.5, { key: 'history.pasteStyle', ns: 'workspace' } as never)
    await settle()
    await reply()
    // 回来的是改动之前那一版：不能据此写
    expect(overrides('a').map((o) => o.prop)).toEqual(['alpha'])
    await vi.advanceTimersByTimeAsync(1000)
    await reply()
    expect(overrides('a').map((o) => [o.prop, o.value])).toEqual([['alpha', 0.5], ['linewidth', 2]])
  })

  it('等图期间撤销（自己不带渲染请求）：样式刷按撤销后的样子再请求一次', async () => {
    await click('a')
    useDocumentStore.setState((d) => ({ doc: { ...d.doc, objects: d.doc.objects.map((o) => (o.id === 'a' ? ({ ...o, overrides: [{ gid: 'l', prop: 'alpha', value: 0.2 }] } as PanelObject) : o)) } }))
    await settle()
    await reply()
    await vi.advanceTimersByTimeAsync(1000)
    expect(calls.map((c) => c.overrides)).toEqual([[{ gid: 'l', prop: 'alpha', value: 0.2 }]])
    await reply()
    expect(overrides('a').map((o) => o.prop)).toEqual(['alpha', 'linewidth'])
  })

  it('等图期间删了那张图：不写，说明未能读取', async () => {
    await click('a')
    useDocumentStore.setState((d) => ({ doc: { ...d.doc, objects: d.doc.objects.filter((o) => o.id !== 'a') } }))
    await settle()
    expect(s().waiting).toEqual([])
    expect(s().outcome?.kind).toBe('failed')
  })

  it('渲染出错立刻收尾；一直没有回音到时限收尾', async () => {
    await click('a')
    calls.shift()!.no(new Error('boom'))
    await settle()
    expect(outcomeText(s().outcome!)).toBe('未能读取「a」，未作修改')
    await click('b')
    expect(s().waiting).toEqual(['b'])
    await vi.advanceTimersByTimeAsync(READ_MS + 10)
    expect(s()).toMatchObject({ waiting: [], outcome: { kind: 'failed' } })
  })

  it('连续点两张：各写各的；等第一张时重新拿起不影响它', async () => {
    await click('a')
    await click('b', true)
    expect(s().armed).toEqual({ id: 'b1', keep: true })
    expect(s().waiting).toEqual(['a', 'b'])
    while (calls.length) await reply()
    expect([overrides('a').length, overrides('b').length]).toEqual([1, 1])
    expect(past()).toBe(2)
    expect(s().armed).not.toBeNull()
  })

  it.each([
    ['取消拖动', true, 1],
    ['拖动落定', false, 2],
  ])('等图期间开始拖另一张图：松手后才写，不并进拖动的历史（%s）', async (_n, discard, entries) => {
    await click('a')
    const doc = useDocumentStore.getState()
    doc.beginTxn({ key: 'history.pasteStyle', ns: 'workspace' } as never)
    doc.txnUpdate((d) => {
      d.objects.find((o) => o.id === 'b')!.x = 5
    })
    await reply()
    expect(overrides('a')).toEqual([])
    useDocumentStore.getState().endTxn({ discard })
    await settle()
    expect(overrides('a')).toHaveLength(1)
    expect(past()).toBe(entries)
  })

  it('等图期间开着连续编辑：先收掉它，套用单独一步撤销', async () => {
    await click('a')
    const doc = useDocumentStore.getState()
    doc.beginTxn({ key: 'history.pasteStyle', ns: 'workspace' } as never)
    doc.txnUpdate((d) => {
      d.objects.find((o) => o.id === 'b')!.x = 5
    })
    registerGesture(() => useDocumentStore.getState().endTxn())
    await reply()
    expect(overrides('a')).toHaveLength(1)
    expect(past()).toBe(2)
  })

  it('没有 Pro：放下，不写', async () => {
    useLicenseStore.setState({ status: { enabled: true, licensed: false, features: [] } as unknown as LicenseStatus })
    await click('a')
    expect(calls).toHaveLength(0)
    expect(s().armed).toBeNull()
  })

  it('内核加载不了：不写，说明未能读取', async () => {
    setStyleopsSource(async () => null)
    await click('a')
    expect(s().outcome?.kind).toBe('failed')
    setStyleopsSource(async () => new Uint8Array(readFileSync(path.resolve(process.cwd(), 'src/lib/styleops/styleops.wasm'))))
    await loadStyleops()
  })
})

describe('套用后文字被挤出图幅', () => {
  const MARGIN = { gid: 'axes_0', prop: 'position', value: [0.2, 0.2, 0.7, 0.7] }
  /** 套用、等新图回来、发现出界、发出事务 */
  const cut = async (res: () => unknown) => {
    specfix.mockImplementationOnce((_f, patches: PanelOverride[]) => Promise.resolve(res()).then((r) => (r ? { ok: true, skipped: [], ...(r as object), patches: [...patches, MARGIN] } : Promise.reject(new Error('x')))))
    await click('a')
    await reply()
    await reply(0, -0.1)
    await settle()
  }

  it('调整边距收回来，与套用是同一步撤销', async () => {
    await cut(() => ({}))
    expect(specfix.mock.calls[0][4]).toEqual([{ rule: 'element-outside-figure', gid: 'l' }])
    expect(overrides('a').map((o) => o.gid)).toEqual(['l', 'axes_0'])
    expect(past()).toBe(1)
    expect(outcomeText(s().outcome!)).toBe('已应用于「a」，共 1 处；已调整边距以容纳文字')
    useDocumentStore.getState().undo()
    expect(overrides('a')).toEqual([])
  })

  it('放不下、出错：不改边距，如实说明', async () => {
    await cut(() => ({ skipped: [{ rule: 'element-outside-figure', gid: 'l', reason: 'no_fit' }] }))
    expect(overrides('a').map((o) => o.gid)).toEqual(['l'])
    expect(outcomeText(s().outcome!)).toContain('1 处文字超出图幅')
  })

  it('后端重画后量出来在容差内：没有真的裁掉，不提示', async () => {
    await cut(() => ({ ok: false, skipped: [{ rule: 'element-outside-figure', gid: 'l', reason: 'not_found' }] }))
    expect(s().outcome).toMatchObject({ fit: { moved: false, cut: 0 } })
  })

  it('等结果时用户又改了图：不写旧结果', async () => {
    let go!: () => void
    await cut(() => new Promise((ok) => { go = () => ok({}) }))
    setOverride('a', 'l', 'alpha', 0.5, { key: 'history.pasteStyle', ns: 'workspace' } as never)
    go()
    await settle()
    expect(overrides('a').map((o) => o.prop)).toEqual(['linewidth', 'alpha'])
  })

  it('等结果时系统只写回了派生字段：不算用户改了图，照样收回来', async () => {
    let go!: () => void
    await cut(() => new Promise((ok) => { go = () => ok({}) }))
    useDocumentStore.getState().silent((d) => { Object.assign(d.objects.find((o) => o.id === 'a')!, { figureSnapshot: { patchHash: 'x' } }) })
    go()
    await settle()
    expect(s().outcome).toMatchObject({ fit: { moved: true, cut: 0 } })
    expect(overrides('a').map((o) => o.gid)).toEqual(['l', 'axes_0'])
  })

  it('新图回来的同一刻派生写回又改了图：等稳定了再量，不当成没有裁切', async () => {
    specfix.mockImplementationOnce(async (_f, patches: PanelOverride[]) => ({ ok: true, skipped: [], patches: [...patches, MARGIN] }))
    await click('a')
    await reply()
    const stop = useRenderStore.subscribe(() => {
      stop()
      queueMicrotask(() => useDocumentStore.getState().silent((d) => { (d.objects.find((o) => o.id === 'a') as PanelObject).overrides.push({ gid: 'l', prop: 'alpha', value: 0.9 }) }))
    })
    await reply(0, -0.1)
    await vi.advanceTimersByTimeAsync(1000)
    while (calls.length) await reply(0, -0.1)
    expect(specfix).toHaveBeenCalledTimes(1)
    expect(s().outcome).toMatchObject({ fit: { moved: true, cut: 0 } })
  })

  it('套用前就在外面的不算这次的，不动边距', async () => {
    await click('a')
    await reply(0, -0.1)
    await reply(0, -0.1)
    expect(specfix).not.toHaveBeenCalled()
    expect(s().outcome).toMatchObject({ kind: 'done', fit: { moved: false, cut: 0 } })
  })
})

describe('套用前就出界、套用后更糟', () => {
  it('也收回来', async () => {
    specfix.mockImplementationOnce(async (_f, patches: PanelOverride[]) => ({ ok: true, skipped: [], patches: [...patches, { gid: 'axes_0', prop: 'position', value: [0.2, 0.2, 0.7, 0.7] }] }))
    await click('a')
    await reply(0, -0.1)
    await reply(0, -0.2)
    await settle()
    expect(s().outcome).toMatchObject({ fit: { moved: true, cut: 0 } })
  })
})

describe('套用到整张画布 / 整份排版', () => {
  const start = async (scope: 'canvas' | 'layout') => {
    s().arm('b1')
    void applyBrushToAll(scope)
    await settle()
  }
  /** 第二块画布上放一张 c；返回它的 id */
  const second = () => {
    const d = useDocumentStore.getState()
    const first = d.activeCanvasId
    const id = d.addCanvas('图 2')
    useDocumentStore.getState().silent((x) => void x.objects.push(fig('c')))
    useDocumentStore.getState().switchCanvas(first)
    useDocumentStore.setState({ past: [], future: [] })
    return id
  }
  const away = (canvas: string) => {
    const d = useDocumentStore.getState()
    const objects = canvas === d.activeCanvasId ? d.doc.objects : d.canvases.find((c) => c.id === canvas)!.objects
    return (objects[0] as PanelObject).overrides.filter((o) => o.gid !== 'figure')
  }

  it('逐张读，全部读到之后一起写成一条历史，一次撤销全部还原', async () => {
    await start('canvas')
    expect(s()).toMatchObject({ armed: null, batch: { phase: 'read', done: 0, total: 2 } })
    expect(calls.map((c) => c.file)).toEqual(['a.pdf'])
    await reply()
    expect(overrides('a')).toEqual([])
    expect(s().batch).toMatchObject({ done: 1 })
    expect(s().batch!.marks.map((m) => [m.id, m.state])).toEqual([['a', 'read'], ['b', 'busy']])
    await reply()
    expect([overrides('a').length, overrides('b').length]).toEqual([1, 1])
    while (calls.length) await reply()
    expect(past()).toBe(1)
    expect(s().batch).toBeNull()
    expect(outcomeText(s().outcome!)).toBe('已应用于 2 张图，共 2 处')
    useDocumentStore.getState().undo()
    expect([...overrides('a'), ...overrides('b')]).toEqual([])
  })

  it('整份排版：别的画布也写，历史记在它自己那边，切过去能撤销；当前画布不多一步', async () => {
    const other = second()
    await start('layout')
    expect(s().batch).toMatchObject({ total: 3 })
    while (calls.length) await reply()
    expect(outcomeText(s().outcome!)).toBe('已应用于 3 张图，共 3 处')
    expect(past()).toBe(1)
    expect(away(other)).toMatchObject([{ gid: 'l', prop: 'linewidth', value: 2 }])
    useDocumentStore.getState().switchCanvas(other)
    expect(past()).toBe(1)
    useDocumentStore.getState().undo()
    expect(away(other)).toEqual([])
  })

  it('整张画布不动别的画布', async () => {
    const other = second()
    await start('canvas')
    while (calls.length) await reply()
    expect(away(other)).toEqual([])
    expect(useDocumentStore.getState().canvasSessions[other]?.past ?? []).toEqual([])
  })

  it('读图期间切到别的画布：照样写完，写在原来的画布上', async () => {
    const first = useDocumentStore.getState().activeCanvasId
    const other = second()
    await start('canvas')
    useDocumentStore.getState().switchCanvas(other)
    while (calls.length) await reply()
    expect(away(first)).toHaveLength(1)
    expect(away(other)).toEqual([])
    expect(useDocumentStore.getState().canvasSessions[first].past).toHaveLength(1)
  })

  it('还没读完就按 Esc：一处都不写', async () => {
    await start('canvas')
    await reply()
    s().cancel()
    while (calls.length) await reply()
    expect([...overrides('a'), ...overrides('b')]).toEqual([])
    expect(past()).toBe(0)
    expect(s()).toMatchObject({ batch: null, outcome: null })
  })

  it('还没读完就换了文档：不写，也不报结果', async () => {
    await start('canvas')
    await reply()
    useDocumentStore.setState({ documentId: 'doc2' })
    while (calls.length) await reply()
    expect([...overrides('a'), ...overrides('b')]).toEqual([])
    expect(s()).toMatchObject({ batch: null, outcome: null })
  })

  it('有一张读不到：其余照写，并说出是哪一张', async () => {
    await start('canvas')
    calls.shift()!.no(new Error('boom'))
    await settle()
    while (calls.length) await reply()
    expect([overrides('a').length, overrides('b').length]).toEqual([0, 1])
    expect(outcomeText(s().outcome!)).toBe('已应用于 1 张图，共 1 处；未能读取「a」，未作修改')
    const { marks } = s().outcome as BatchOutcome
    expect(marks.map((m) => [m.state, outcomeText(m.result!)])).toEqual([['look', '未能读取「a」，未作修改'], ['done', '已应用于「b」，共 1 处']])
  })

  it('全都读不到：只说未能读取，不说已是此样式', async () => {
    await start('canvas')
    for (let i = 0; i < 2; i++) {
      calls.shift()!.no(new Error('boom'))
      await settle()
    }
    expect(outcomeText(s().outcome!)).toBe('未能读取「a」、「b」，未作修改')
    expect(past()).toBe(0)
  })

  it('别的画布上的栅格预览图（没挂位图）：按这一版自己的元素表写，不等超时', async () => {
    const other = second()
    await start('layout')
    while (calls.length) await reply(0, 0, true)
    expect(away(other)).toMatchObject([{ gid: 'l', prop: 'linewidth', value: 2 }])
    expect(outcomeText(s().outcome!)).toBe('已应用于 3 张图，共 3 处')
  })

  it('读过的图又被改了：重读那一张再写，用户的改动还在', async () => {
    await start('canvas')
    await reply()
    setOverride('a', 'l', 'alpha', 0.5, { key: 'history.pasteStyle', ns: 'workspace' } as never)
    await vi.advanceTimersByTimeAsync(1000)
    while (calls.length) {
      expect(overrides('b')).toEqual([])
      const last = calls.length === 1 && calls[0].file === 'a.pdf'
      await reply()
      if (last) break
    }
    while (calls.length) await reply()
    expect(overrides('a').map((o) => [o.prop, o.value])).toEqual([['alpha', 0.5], ['linewidth', 2]])
    expect(overrides('b')).toHaveLength(1)
  })

  it('读图期间按住拖动：松手后才写，不并进拖动的历史', async () => {
    await start('canvas')
    const doc = useDocumentStore.getState()
    doc.beginTxn({ key: 'history.pasteStyle', ns: 'workspace' } as never)
    doc.txnUpdate((d) => void (d.objects[1].x = 5))
    while (calls.length) await reply()
    expect([...overrides('a'), ...overrides('b')]).toEqual([])
    useDocumentStore.getState().endTxn({ discard: true })
    await settle()
    while (calls.length) await reply()
    expect([overrides('a').length, overrides('b').length, past()]).toEqual([1, 1, 1])
  })

  it('最后一张读不到时正按住拖动：同样等松手才写', async () => {
    await start('canvas')
    await reply()
    const doc = useDocumentStore.getState()
    doc.beginTxn({ key: 'history.pasteStyle', ns: 'workspace' } as never)
    doc.txnUpdate((d) => void (d.objects[1].x = 5))
    calls.shift()!.no(new Error('boom'))
    await settle()
    expect(overrides('a')).toEqual([])
    useDocumentStore.getState().endTxn({ discard: true })
    await settle()
    expect([overrides('a').length, past()]).toEqual([1, 1])
  })

  it('别的画布上文字被挤出图幅：收回边距，仍是那块画布的同一步', async () => {
    const other = second()
    const MARGIN = { gid: 'axes_0', prop: 'position', value: [0.2, 0.2, 0.7, 0.7] }
    specfix.mockImplementation(async (_f, patches: PanelOverride[]) => ({ ok: true, skipped: [], patches: [...patches, MARGIN] }))
    await start('layout')
    while (calls.length) await reply(0, calls[0].file === 'c.pdf' && calls[0].overrides.some((o) => o.prop === 'linewidth') ? -0.1 : 0)
    expect(specfix).toHaveBeenCalledTimes(1)
    expect(away(other).map((o) => o.gid)).toEqual(['l', 'axes_0'])
    expect(useDocumentStore.getState().canvasSessions[other].past).toHaveLength(1)
    expect(outcomeText(s().outcome!)).toBe('已应用于 3 张图，共 3 处；已为 1 张图调整边距以容纳文字')
  })

  it('隐藏的图不算在内、不动', async () => {
    useDocumentStore.getState().silent((d) => void (d.objects[1].hidden = true))
    expect(batchTargets('canvas').map((t) => t.id)).toEqual(['a'])
    await start('canvas')
    while (calls.length) await reply()
    expect([overrides('a').length, overrides('b').length]).toEqual([1, 0])
  })

  it('没有 Pro：放下，不读也不写', async () => {
    useLicenseStore.setState({ status: { enabled: true, licensed: false, features: [] } as unknown as LicenseStatus })
    await start('layout')
    expect(calls).toHaveLength(0)
    expect(s()).toMatchObject({ armed: null, batch: null })
  })
})

describe('保存', () => {
  const draft = (value: number) => ({ id: 'b1', name: '投稿', items: [{ ...width, value }] })

  it('连续改动合成一次写入；写的途中又改，再写一次且带新的 revision', async () => {
    let finish!: () => void
    patch.mockImplementationOnce((_k, _id, p) => new Promise((ok) => { finish = () => ok(record(p.data.items, 2)) }))
    patch.mockImplementationOnce(async (_k, _id, p) => record(p.data.items, 3))
    changeBrush(draft(3))
    changeBrush(draft(4))
    await vi.advanceTimersByTimeAsync(500)
    expect(patch).toHaveBeenCalledTimes(1)
    changeBrush(draft(5))
    finish()
    await vi.advanceTimersByTimeAsync(500)
    expect(patch.mock.calls.map((c) => [c[2].data.items[0].value, c[3]])).toEqual([[4, 1], [5, 2]])
    expect(s().drafts).toEqual({})
  })

  it('没存上：草稿留着、说明原因，下次还能存', async () => {
    patch.mockRejectedValueOnce(new Error('offline'))
    changeBrush(draft(3))
    await vi.advanceTimersByTimeAsync(500)
    expect(s().drafts.b1.items[0].value).toBe(3)
    expect(s().saveError).toBeTruthy()
    patch.mockImplementationOnce(async (_k, _id, p) => record(p.data.items, 2))
    await flushBrush('b1')
    expect(s()).toMatchObject({ drafts: {}, saveError: null })
  })

  it('另一个窗口先改了：换成那一版，不盖过去', async () => {
    patch.mockRejectedValueOnce(Object.assign(new Error('409'), { status: 409, body: { code: 'profile_revision_conflict', current: record([{ ...width, value: 9 }], 7) } }))
    changeBrush(draft(3))
    await vi.advanceTimersByTimeAsync(500)
    expect(s().drafts).toEqual({})
    expect(useProfileStore.getState().brushes[0]).toMatchObject({ revision: 7, data: { items: [{ value: 9 }] } })
  })

  it('删除时放下它、关掉编辑页', async () => {
    s().edit('b1')
    s().arm('b1', true)
    await removeBrush('b1')
    expect(s()).toMatchObject({ armed: null, editing: null })
    expect(useProfileStore.getState().brushes).toEqual([])
  })
})
