import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emptyProject, type PanelObject } from '@/types/document'
import { isProjectCenteringOverride } from '@/lib/projectCenteringMarker'
import type { PanelInfo, QuickLayoutRequest } from '@/lib/api'

const plan = vi.hoisted(() => vi.fn())
const fetchFacts = vi.hoisted(() => vi.fn())
const render = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  quickLayoutPlan: plan,
  fetchPanelFontFacts: fetchFacts,
  engineRender: render,
  engineStop: vi.fn(async () => {}),
}))

import { clearFigureExecutionProofs, figureExecutionProofFor } from '@/lib/figureExecutionProof'
import { msg } from '@/i18n'
import { REDRAW_FRAME_OVERRIDE } from '@/lib/scriptedBitmaps'
import { setCurrentProjectId } from '@/lib/session'
import { useAssetStore } from './assetStore'
import { useDocumentStore } from './documentStore'
import { syncPanelNativeSize } from '@/lib/panelNativeSize'
import { notePreviewSize } from './previewQueue'
import { requestRender } from './renderScheduler'
import { renderKeyOf, useRenderStore } from './renderStore'
import { ENSURE_TIMEOUT_MS, pdfRedrawHeld, pdfRedrawSettled, usePdfFontFacts } from './pdfFontFacts'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'
import '@/hooks/useKeyboard' // 状态行「撤销」的入口（runUndoRedo）在它加载时交进来
import { beginElementPress, useInteractionStore } from './interactionStore'
import { openFastEdit, startWorkspaceModeSync, useWorkspaceStore } from './workspace'
import { enterElementEdit, pendingPdfRedraw, setOverride } from './actions'
import { setWindowHold } from './documentStore'
import { runQuickLayout, useQuickLayoutStore } from './quickLayoutActions'
import { useViewportStore } from './viewportStore'
import { oldProject } from '@/test/oldProject'

/**
 * 进单图编辑后，字体有问题的 PDF 原件后台换成脚本重画（体验报告 v3.1 2A）：
 * 只由用户动作（手动「打开」）触发；带 guard 的自动进入、打开项目、切换画布都不触发（ADR 0013 §6）；
 * 试画的 manifest 报缺字就不提交、保留原件。
 *
 * 2026-12-11：画布上没有字体角标了，转换只挂在「用户动作 → 进图内编辑」（`enterElementEdit`）：下面「静默转换的守则」一组钉住
 * 会触发的（手动打开 / 排版里进图内编辑）与不触发的（程序化进入、打开项目、选中、缩放、用户自己改值），以及失败 / 缺字 / 只读 / redo / 手势几条静默路径。
 */

const info = (id: string): PanelInfo => ({
  id, name: 'fig1', folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1, script: 'fig.py',
} as PanelInfo)
const good = { rev: 1, svg: '<svg/>', manifest: { size_mm: [80, 60], elements: [{ gid: 't', glyphs_missing: [] }] } }
const boxed = { rev: 1, svg: '<svg/>', manifest: { size_mm: [80, 60], elements: [{ gid: 't', glyphs_missing: ['浓', '度'] }] } }
const s = () => useDocumentStore.getState()
const panel = () => s().doc.objects.find((o) => o.type === 'panel') as PanelObject | undefined
const settle = () => vi.waitFor(() => expect(fetchFacts).toHaveBeenCalled()).then(() => new Promise((r) => setTimeout(r, 20)))

let stopSync: () => void = () => {}
beforeEach(async () => {
  setCurrentProjectId('P')
  localStorage.clear()
  fetchFacts.mockReset().mockResolvedValue({ id: 'a.pdf', readable: true, type3: true, missing_glyphs: false })
  render.mockReset().mockResolvedValue(good)
  usePdfFontFacts.getState().clear()
  useUiStore.setState({ status: null, statusAction: null } as never)
  useSelectionStore.getState().clear()
  useWorkspaceStore.getState().clear()
  useAssetStore.setState({ panels: [info('a.pdf')], byId: { 'a.pdf': info('a.pdf') } })
  await s().switchDocument(oldProject(), 'd_redraw')
  stopSync = startWorkspaceModeSync()
})
afterEach(() => stopSync())

describe('进单图编辑后的后台重画', () => {
  it('手动打开：Type 3 原件换成脚本重画，一条可撤销的提交，状态行带「撤销」', async () => {
    expect(openFastEdit('a.pdf')).toBe('editing')
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    expect(render).toHaveBeenCalledTimes(1)
    expect(render).toHaveBeenCalledWith('a.pdf', [REDRAW_FRAME_OVERRIDE], { signal: expect.any(AbortSignal) })
    const ui = useUiStore.getState()
    expect(ui.status?.key).toBe('artifact.redrawnAuto')
    expect(ui.statusAction?.label.key).toBe('artifact.undoRedraw')
    act_undo()
    expect(panel()?.overrides).toEqual([])
  })

  it('带 guard 的自动进入（恢复会话等）不触发', async () => {
    expect(openFastEdit('a.pdf', { guard: () => true })).toBe('editing')
    await new Promise((r) => setTimeout(r, 50))
    expect(render).not.toHaveBeenCalled()
    expect(panel()?.overrides).toEqual([])
  })

  it('字体没问题：不试画、不提交', async () => {
    fetchFacts.mockResolvedValue({ id: 'a.pdf', readable: true, type3: false, missing_glyphs: false })
    openFastEdit('a.pdf')
    await settle()
    expect(render).not.toHaveBeenCalled()
    expect(panel()?.overrides).toEqual([])
  })

  it('缺字闸：试画的 manifest 报缺字 → 不提交，保留原件并记下原因', async () => {
    render.mockResolvedValue(boxed)
    openFastEdit('a.pdf')
    const depth = s().past.length // 放图那一条；重画不该再添一条
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1))
    await new Promise((r) => setTimeout(r, 20))
    expect(panel()?.overrides).toEqual([])
    expect(s().past.length).toBe(depth)
    expect(pdfRedrawHeld('a.pdf')).toBe(true)
    expect(useUiStore.getState().statusAction?.label.key).not.toBe('artifact.undoRedraw')
  })

  it('打开项目 / 切换画布：不触发', async () => {
    await s().switchDocument(
      { ...oldProject(), canvases: undefined } as never,
      'd_other',
    )
    await new Promise((r) => setTimeout(r, 50))
    expect(render).not.toHaveBeenCalled()
    expect(fetchFacts).not.toHaveBeenCalled()
  })
})

describe('撤销顺序（#2736）：新建面板时重画并进「加图」那一条历史', () => {
  it('重画不新增撤销步；撤销一次撤掉加图（连重画），重做一起回来', async () => {
    openFastEdit('a.pdf')
    const depth = s().past.length
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    expect(s().past.length).toBe(depth)
    s().undo()
    expect(panel()).toBeUndefined()
    s().redo()
    expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE])
  })

  it('新建的项目（ADR 0241）：重画带上项目默认的文字居中标记；状态行「撤销」照样去掉重画（标记随之撤掉）', async () => {
    await s().switchDocument(emptyProject(), 'd_redraw_glyph')
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(panel()?.overrides.some((o) => o.prop === REDRAW_FRAME_OVERRIDE.prop)).toBe(true))
    expect(panel()!.overrides.some(isProjectCenteringOverride)).toBe(true)
    // 试画的就是提交后的那一份（#3097）：否则提交补上标记后要再画一次，图在用户点选时被换掉
    expect(render).toHaveBeenCalledTimes(1)
    expect(render).toHaveBeenCalledWith('a.pdf', panel()!.overrides, { signal: expect.any(AbortSignal) })
    useUiStore.getState().statusAction?.run()
    expect(panel()?.overrides).toEqual([])
  })

  it('图已在画布上、用户点「编辑」进入：重画仍单独一步，撤销回原件', async () => {
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    s().undo() // 先回到加图之前再重放：这里直接清掉重画记号模拟「图已在文档里」
    s().redo()
    s().commit(msg('清掉记号'), (d) => { (d.objects.find((o) => o.type === 'panel') as PanelObject).overrides = [] })
    useUiStore.setState({ status: null, statusAction: null } as never)
    openFastEdit('a.pdf')
    const depth = s().past.length
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    expect(s().past.length).toBe(depth + 1)
    s().undo()
    expect(panel()?.overrides).toEqual([])
    expect(panel()).toBeDefined()
  })
})

describe('状态行「撤销」的守卫', () => {
  const entered = async () => {
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    depthAtEntry = s().past.length
  }
  let depthAtEntry = 0

  it('手势进行中点「撤销」：走 runUndoRedo 的守卫，什么也不撤', async () => {
    await entered()
    useInteractionStore.getState().begin('move')
    act_undo()
    useInteractionStore.getState().end()
    expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE])
  })

  it('切换文档后撤销栈深度相同：不撤别的文档的编辑', async () => {
    await entered()
    const run = useUiStore.getState().statusAction?.run
    await s().switchDocument(oldProject(), 'd_other2')
    const same = depthAtEntry // 新文档里补到与来源文档同样的撤销栈深度
    for (let i = 0; s().past.length < same; i++) s().commit(msg('无关编辑'), (d) => { d.objects.push({ ...(panel() as PanelObject), id: `x${i}` }) })
    const depth = s().past.length
    run?.()
    expect(s().past.length).toBe(depth)
    expect(s().doc.objects.some((o) => o.id === 'x0')).toBe(true)
  })

  it('同一文档里用户又改了别的：只去掉重画记号，不碰他后来的编辑', async () => {
    await entered()
    const run = useUiStore.getState().statusAction?.run
    s().commit(msg('又改了别的'), (d) => { d.objects.push({ ...(panel() as PanelObject), id: 'x2' }) })
    run?.()
    expect(panel()?.overrides).toEqual([])
    expect(s().doc.objects.some((o) => o.id === 'x2')).toBe(true)
  })

  it('用户已在这张图上改过 override：状态行「撤销」不去掉他的改动', async () => {
    await entered()
    const run = useUiStore.getState().statusAction?.run
    s().commit(msg('改了点别的'), (d) => {
      const o = d.objects.find((x) => x.type === 'panel') as PanelObject
      o.overrides.push({ gid: 'axes_0', prop: 'xlabel', value: 'x' } as never)
    })
    run?.()
    expect(panel()?.overrides).toHaveLength(2)
  })

  it('缺字试画回来前换了项目：旧结果不记到新项目上（不 hold）', async () => {
    let done: (v: unknown) => void = () => {}
    render.mockImplementation(() => new Promise((r) => { done = r }))
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1))
    setCurrentProjectId('Q')
    done(boxed)
    await new Promise((r) => setTimeout(r, 30))
    expect(pdfRedrawHeld('a.pdf')).toBe(false)
  })
})

function act_undo() {
  const run = useUiStore.getState().statusAction?.run
  run?.()
}


/** 排版里（多图画布）已有的一张零编辑 PDF 原件：不经 openFastEdit 新建面板 */
const layoutPanel = (): PanelObject => ({
  id: 'lp', type: 'panel', fileId: 'a.pdf', fileKind: 'pdf', script: 'fig.py', figureFrame: 1,
  nativeW: 80, nativeH: 60, x: 10, y: 10, w: 60, h: 40, overrides: [],
})
async function seedLayoutPanel() {
  s().commit(msg('放一张图'), (d) => { d.objects.push(layoutPanel()) })
  useUiStore.setState({ status: null, statusAction: null } as never)
}
const lp = () => s().doc.objects.find((o) => o.id === 'lp') as PanelObject
const nothingRan = async () => {
  await new Promise((r) => setTimeout(r, 40))
  expect(render).not.toHaveBeenCalled()
  expect(fetchFacts).not.toHaveBeenCalled()
  expect(lp().overrides).toEqual([])
}

describe('首图与静默字体试画共用一个脚本会话', () => {
  const tick = () => vi.advanceTimersByTimeAsync(0)
  const store = useRenderStore.getState
  const blockOne = () => {
    type Result = typeof good | typeof boxed
    let release!: (result: Result) => void
    render.mockImplementationOnce(() => new Promise<Result>((resolve) => { release = resolve }))
    return (value: Result = good) => release(value)
  }

  beforeEach(async () => {
    clearFigureExecutionProofs()
    store().clear()
    await seedLayoutPanel()
    vi.useFakeTimers()
  })

  afterEach(() => {
    clearFigureExecutionProofs()
    store().clear()
    vi.useRealTimers()
  })

  it('首图先到，引擎只收到一个请求。首图返回后才试画，仍然通过缺字闸并可撤销', async () => {
    const release = blockOne()
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    expect(fetchFacts).toHaveBeenCalledTimes(1)
    expect(render.mock.calls.map(c => c[1])).toEqual([[]])
    release()
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[], [REDRAW_FRAME_OVERRIDE]])
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    act_undo()
    expect(lp().overrides).toEqual([])
  })

  describe('刚进图内编辑就点一键排版', () => {
    beforeEach(() => {
      plan.mockReset().mockImplementation(async ({ panels }: QuickLayoutRequest) => {
        const p = panels[0]
        return {
          ok: true, mode: 'figure', labels: [], notes: [], spec_changes: [], replay_required: false,
          panels: [{ key: p.key, patches: p.patches, box: [0, 0, 80, 60] }],
          page: { w: 80, h: 60 },
        }
      })
    })

    const start = async () => {
      requestRender(lp(), true)
      await tick()
      const release = blockOne()
      enterElementEdit('lp')
      await tick()
      expect(render.mock.calls.map(c => c[1])).toEqual([[], [REDRAW_FRAME_OVERRIDE]])
      const result = runQuickLayout('auto', 3)
      await tick()
      return { result, release }
    }

    it.each([false, true])('等已经启动的试画落定再取原稿，试画缺字 %s', async (missing) => {
      const { release, result } = await start()
      const before = plan.mock.calls.length
      release(missing ? boxed : good)
      await tick()
      expect(before).toBe(0)
      expect(await result).toBe('applied')
      expect(plan).toHaveBeenCalledOnce()
      const input = plan.mock.calls[0][0].panels[0]
      const patches = missing ? [] : [REDRAW_FRAME_OVERRIDE]
      expect(input.patches).toEqual(patches)
      expect(lp()).toMatchObject({ x: 0, y: 0, overrides: patches })
      s().undo()
      expect(lp()).toMatchObject({ x: 10, y: 10, overrides: patches })
    })

    it('排版回包晚于试画（两边排同一个脚本会话时就是这个次序），第一次点击照样排上', async () => {
      let answer!: () => void
      const gate = new Promise<void>(resolve => { answer = resolve })
      const reply = plan.getMockImplementation()!
      plan.mockImplementation(async (req: QuickLayoutRequest) => { await gate; return reply(req) })
      const { release, result } = await start()
      release()
      await tick()
      answer()
      await tick()
      expect(await result).toBe('applied')
    })

    it('试画开始之后、点击之前改过图，试画作废，这次点击仍按改后的图排', async () => {
      requestRender(lp(), true)
      await tick()
      const release = blockOne()
      enterElementEdit('lp')
      await tick()
      s().commit(msg('移动'), (d) => { (d.objects[0] as PanelObject).x = 37 })
      const result = runQuickLayout('auto', 3)
      await tick()
      release()
      await tick()
      expect(await result).toBe('applied')
      expect(plan).toHaveBeenCalledOnce()
    })

    it.each([false, true])('等待期间首图补正了实际尺寸，不算用户改过图。补正之后又移了图 %s', async (moved) => {
      const { release, result } = await start()
      s().silent((d) => { (d.objects[0] as PanelObject).nativeW! += 2 },
        (before, after) => notePreviewSize('lp', before, after))
      if (moved) s().commit(msg('移动'), (d) => { (d.objects[0] as PanelObject).x = 37 })
      release(boxed)
      await tick()
      expect(await result).toBe(moved ? 'stale' : 'applied')
      expect(plan).toHaveBeenCalledTimes(moved ? 0 : 1)
    })

    it('等待期间用户移了图，不能在新位置上继续旧操作', async () => {
      const { release, result } = await start()
      s().commit(msg('移动'), (d) => { (d.objects[0] as PanelObject).x = 37 })
      release()
      await tick()
      expect(await result).toBe('stale')
      expect(plan).not.toHaveBeenCalled()
      expect(lp().x).toBe(37)
    })

    it('切换画布后立刻退出，不等旧试画超时，也不排新画布', async () => {
      const { release, result } = await start()
      await s().switchDocument(oldProject(), 'd_layout_new')
      await tick()
      expect(await result).toBe('stale')
      release()
      await tick()
      expect(plan).not.toHaveBeenCalled()
      expect(panel()).toBeUndefined()
    })

    it('只等这一轮。用户再次点击不并发，试画一直未返回也会释放按钮', async () => {
      const { release, result } = await start()
      expect(await runQuickLayout('auto', 3)).toBe('busy')
      await vi.advanceTimersByTimeAsync(30_001)
      expect(await result).toBe('stale')
      expect(plan).not.toHaveBeenCalled()
      expect(useQuickLayoutStore.getState().busy).toBe(false)
      release()
      await tick()
      expect(plan).not.toHaveBeenCalled()
    })

    it('同文件另一个面板不等试画，也不借它的覆盖', async () => {
      s().commit(msg('另一张图'), (d) => { d.objects.push({ ...layoutPanel(), id: 'other' }) })
      const release = blockOne()
      enterElementEdit('lp')
      await tick()
      expect(pendingPdfRedraw([lp()])).toBeDefined()
      expect(pendingPdfRedraw([s().doc.objects.find(o => o.id === 'other') as PanelObject])).toBeUndefined()
      release()
      await tick()
      expect(pendingPdfRedraw([lp()])).toBeUndefined()
    })
  })

  const proof = {
    version: 1, sourceId: 'a.pdf', receiptId: 'frame-render', patchHash: 'frame-patches',
    executionOwner: { script: 'fig.py', run_config: null },
  }

  it('首图之后的完整重画一旦提交，当场提供这一版的 SVG、命中几何与执行凭据，不再空等第三次请求', async () => {
    const frame = { ...good, rev: 7, svg: '<svg><g id="new"/></svg>', figure_execution: proof }
    render.mockResolvedValueOnce(good).mockResolvedValueOnce(frame)
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    const key = renderKeyOf(lp())
    expect(store().get(key)).toMatchObject({
      status: 'ready', rev: 7, manifest: frame.manifest, lastPatches: JSON.stringify(lp().overrides),
    })
    expect(store().get(key).svg).toContain('id="new"')
    expect(store().latest[lp().fileId]).toBe(key)
    expect(render.mock.calls.map(c => [c[1], c[2].includeFigureExecution])).toEqual([
      [[], true], [[REDRAW_FRAME_OVERRIDE], true],
    ])
    expect(figureExecutionProofFor('P', 'a.pdf', lp().overrides)).toEqual(proof)
    expect(figureExecutionProofFor('P', 'a.pdf', [])).toBeUndefined()
    act_undo()
    expect(store().get(renderKeyOf(lp())).rev).toBe(1)
  })

  it.each(['missing', 'malformed', 'empty', 'geometry', 'superseded', 'newer'] as const)('重画 %s 不替换可用首图、不留下凭据', async change => {
    const result = change === 'missing' ? boxed : change === 'malformed' ? { ...good, svg: '<svg>' }
      : change === 'empty' ? { ...good, svg: '' } : good
    render.mockResolvedValueOnce(good)
    const finish = blockOne()
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    const source = renderKeyOf(lp())
    const frameKey = renderKeyOf({ ...lp(), overrides: [{ ...REDRAW_FRAME_OVERRIDE }] })
    expect(store().get(source).status).toBe('ready')
    expect(store().byKey[frameKey]).toBeUndefined()
    if (change === 'superseded') store().markStale(['a.pdf'])
    if (change === 'newer') await store().render('a.pdf', [{ gid: 't', prop: 'fontsize', value: 16 }])
    const reply = { ...result, rev: 7, figure_execution: proof }
    if (change === 'geometry') {
      reply.manifest = { ...reply.manifest }
      Reflect.deleteProperty(reply.manifest, 'elements')
    }
    finish(reply)
    await tick()
    expect(lp().overrides).toEqual([])
    expect(store().byKey[frameKey]).toBeUndefined()
    expect(figureExecutionProofFor('P', 'a.pdf', [REDRAW_FRAME_OVERRIDE])).toBeUndefined()
    if (change !== 'superseded') expect(store().get(source)).toMatchObject({ status: 'ready', rev: 1 })
    expect(pdfRedrawHeld('a.pdf')).toBe(change === 'missing')
  })

  it('试画先到，首图也不能顶掉它。试画缺字只保留原件，首图仍正常上画布', async () => {
    const release = blockOne()
    enterElementEdit('lp')
    await tick()
    requestRender(lp(), true)
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[REDRAW_FRAME_OVERRIDE]])
    release(boxed)
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[REDRAW_FRAME_OVERRIDE], []])
    expect(pdfRedrawHeld('a.pdf')).toBe(true)
    expect(lp().overrides).toEqual([])
    expect(store().get(renderKeyOf(lp())).status).toBe('ready')
  })

  const lateFacts = () => {
    let reply!: () => void
    fetchFacts.mockImplementationOnce(() => new Promise(resolve => {
      reply = () => resolve({ id: 'a.pdf', readable: true, type3: true, missing_glyphs: false })
    }))
    return () => reply()
  }

  it('按住标题时字体已超时，期限外返回的事实不能借松手继续执行', async () => {
    const fonts = lateFacts()
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    const up = beginElementPress('lp')
    try {
      await vi.advanceTimersByTimeAsync(ENSURE_TIMEOUT_MS)
      fonts()
      await tick()
    } finally {
      up(true)
      useInteractionStore.getState().end()
    }
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[]])
    expect(lp().overrides).toEqual([])
    // 下一次明确进入应能使用已经到达的字体事实。
    enterElementEdit('lp')
    await tick()
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
  })

  it.each(['font', 'reply'] as const)('等松手时停止应立即释放 %s 的等待与定时器', async phase => {
    const fonts = lateFacts()
    render.mockResolvedValueOnce(good)
    const reply = phase === 'reply' ? blockOne() : undefined
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    if (reply) { fonts(); await tick() }
    const up = beginElementPress('lp')
    try {
      if (reply) reply()
      else fonts()
      await tick()
      const waiting = vi.getTimerCount()
      expect(waiting).toBeGreaterThan(0)
      store().stopBuild('a.pdf')
      store().resumeBuild('a.pdf')
      await tick()
      expect(vi.getTimerCount()).toBeLessThan(waiting)
    } finally {
      up(true)
      useInteractionStore.getState().end()
    }
    await tick()
    expect(lp().overrides).toEqual([])
    enterElementEdit('lp')
    await tick()
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
  })

  it.each(['font', 'reply'] as const)('同一张图上只点选，%s 到达后等松手再接续一次', async phase => {
    const fonts = lateFacts()
    render.mockResolvedValueOnce(good)
    const reply = blockOne()
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    const first = store().get(renderKeyOf(lp()))
    expect(first.status).toBe('ready')
    const frame = { ...good, rev: 7, figure_execution: proof }
    if (phase === 'reply') { fonts(); await tick() }
    const up = beginElementPress('lp')
    try {
      if (phase === 'font') fonts()
      else reply(frame)
      await tick()
      expect(render).toHaveBeenCalledTimes(phase === 'font' ? 1 : 2)
      expect(lp().overrides).toEqual([])
      expect(store().get(renderKeyOf(lp()))).toBe(first)
    } finally {
      up(true)
      useInteractionStore.getState().end()
    }
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[], [REDRAW_FRAME_OVERRIDE]])
    if (phase === 'font') { reply(frame); await tick() }
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    expect(store().get(renderKeyOf(lp()))).toMatchObject({ status: 'ready', rev: 7 })
    expect(figureExecutionProofFor('P', 'a.pdf', [REDRAW_FRAME_OVERRIDE])).toEqual(proof)
    act_undo()
    expect(lp().overrides).toEqual([])
  })

  it.each(['cancel', 'other', 'edit', 'switch', 'newer', 'stopped', 'stale', 'pruned', 'timeout', 'dragBeforeReply', 'cancelBeforeReply'] as const)(
    '按下时临时保留的试画在 %s 后作废，不写文档和执行凭据', async change => {
      render.mockResolvedValueOnce(good)
      const reply = blockOne()
      enterElementEdit('lp')
      requestRender(lp(), true)
      await tick()
      const up = beginElementPress(change === 'other' ? 'foreign' : 'lp')
      const early = change === 'dragBeforeReply' || change === 'cancelBeforeReply'
      const frame = { ...good, rev: 7, figure_execution: proof }
      try {
        if (!early) reply(frame)
        await tick()
        expect(lp().overrides).toEqual([])
        if (change === 'edit') s().commit(msg('移动'), d => { d.objects[0].x = 24 })
        if (change === 'switch') { setCurrentProjectId('Q'); setCurrentProjectId('P') }
        if (change === 'newer') await store().render('a.pdf', [{ gid: 't', prop: 'fontsize', value: 16 }])
        if (change === 'stopped') { store().stopBuild('a.pdf'); store().resumeBuild('a.pdf') }
        if (change === 'stale') store().markStale(['a.pdf'])
        if (change === 'pruned') store().prune(new Set(), new Set())
        if (change === 'timeout') await vi.advanceTimersByTimeAsync(ENSURE_TIMEOUT_MS + 1)
        if (change === 'dragBeforeReply') up(false)
      } finally {
        if (change !== 'cancelBeforeReply') up(change !== 'cancel')
        useInteractionStore.getState().end()
      }
      if (early) reply(frame)
      await tick()
      expect(lp().overrides).toEqual([])
      if (change === 'edit') expect(lp().x).toBe(24)
      expect(pdfRedrawSettled('a.pdf')).toBe(false)
      expect(figureExecutionProofFor('P', 'a.pdf', [REDRAW_FRAME_OVERRIDE])).toBeUndefined()
    },
  )

  it.each(['own', 'other', 'edit', 'stopped', 'stale', 'pruned', 'switch', 'unrelated'] as const)(
    '首图先于字体事实，试画仅承接本图校正，取消后不复活（%s）', async change => {
      const finish = lateFacts()
      enterElementEdit('lp')
      requestRender(lp(), true)
      await tick()
      expect(store().get(renderKeyOf(lp())).status).toBe('ready')
      expect(render).toHaveBeenCalledTimes(1)
      if (['own', 'other', 'edit', 'unrelated'].includes(change)) {
        s().silent(d => {
          syncPanelNativeSize(d.objects.find(o => o.id === 'lp') as PanelObject, 160, 120)
        }, (before, after) => notePreviewSize(change === 'other' ? 'other' : 'lp', before, after))
      }
      if (change === 'unrelated') {
        store().markStale(['other.pdf'])
        store().prune(new Set([renderKeyOf(lp())]), new Set(['a.pdf']))
      }
      if (change === 'edit') s().commit(msg('移动'), d => { d.objects[0].x = 23 })
      if (change === 'stopped') {
        store().stopBuild('a.pdf')
        store().resumeBuild('a.pdf')
      }
      if (change === 'stale') store().markStale(['a.pdf'])
      if (change === 'pruned') store().prune(new Set(), new Set())
      if (change === 'switch') {
        setCurrentProjectId('Q')
        setCurrentProjectId('P')
      }
      finish()
      await tick()
      const expected = change === 'own' || change === 'unrelated'
      expect(render.mock.calls.map(c => c[1])).toEqual(expected ? [[], [REDRAW_FRAME_OVERRIDE]] : [[]])
      expect(lp().overrides).toEqual(expected ? [REDRAW_FRAME_OVERRIDE] : [])
      if (expected) {
        expect(lp().nativeW).toBe(160)
        act_undo()
        expect(lp().overrides).toEqual([])
      }
      if (change === 'edit') expect(lp().x).toBe(23)
      expect(pdfRedrawSettled('a.pdf')).toBe(false)
    },
  )

  it.each(['prune', 'stale', 'stop', 'timeout'] as const)(
    '等待字体期间 %s 应释放这次进入，下一次明确进入仍可重画一次', async change => {
      const finish = lateFacts()
      enterElementEdit('lp')
      await tick()
      if (change === 'prune') store().prune(new Set(), new Set())
      if (change === 'stale') store().markStale(['a.pdf'])
      if (change === 'stop') {
        store().stopBuild('a.pdf')
        store().resumeBuild('a.pdf')
      }
      if (change === 'timeout') await vi.advanceTimersByTimeAsync(ENSURE_TIMEOUT_MS)
      await tick()
      expect(render).not.toHaveBeenCalled()
      expect(pdfRedrawSettled('a.pdf')).toBe(false)
      enterElementEdit('lp')
      await tick()
      finish()
      await tick()
      expect(fetchFacts).toHaveBeenCalledTimes(1)
      expect(render.mock.calls.map(c => c[1])).toEqual([[REDRAW_FRAME_OVERRIDE]])
      expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    },
  )

  it.each(['own', 'other', 'silent', 'before', 'after', 'during'] as const)(
    '等待首图时只续接这张图的一次原生尺寸同步（%s）', async change => {
      const release = blockOne()
      enterElementEdit('lp')
      requestRender(lp(), true)
      await tick()
      const move = () => s().silent(d => { (d.objects.find(o => o.id === 'lp') as PanelObject).x += 1 })
      const fit = () => s().silent((d) => {
        const p = d.objects.find(o => o.id === 'lp') as PanelObject
        syncPanelNativeSize(p, 160, 120)
      }, (before, after) => {
        if (change !== 'silent') notePreviewSize(change === 'other' ? 'other-panel' : 'lp', before, after)
      })
      if (change === 'before') move()
      if (change !== 'during') fit()
      if (change === 'after') move()
      const finish = blockOne()
      release()
      await tick()
      if (change === 'during') fit()
      const sent = change === 'own' || change === 'during'
      expect(render).toHaveBeenCalledTimes(sent ? 2 : 1)
      if (sent) finish()
      await tick()
      expect(lp().overrides).toEqual(change === 'own' ? [REDRAW_FRAME_OVERRIDE] : [])
      expect(lp().nativeW).toBe(160)
      expect(lp().x).toBe(change === 'before' || change === 'after' ? 11 : 10)
    },
  )

  it.each(['stop', 'invalidate', 'prune', 'clear'] as const)('试画在途 %s，立即释放，迟到的回复不提交也不修改字体结论', async change => {
    const release = blockOne()
    enterElementEdit('lp')
    await tick()
    const signal = render.mock.calls[0][2].signal as AbortSignal
    expect(signal.aborted).toBe(false)
    if (change === 'stop') store().stopBuild('a.pdf')
    if (change === 'invalidate') store().markStale(['a.pdf'])
    if (change === 'prune') store().prune(new Set(), new Set())
    if (change === 'clear') store().clear()
    expect(signal.aborted).toBe(true)
    await tick()
    expect(pdfRedrawSettled('a.pdf')).toBe(false)
    expect(lp().overrides).toEqual([])
    store().resumeBuild('a.pdf')
    enterElementEdit('lp')
    await tick()
    expect(render).toHaveBeenCalledTimes(2)
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    release(boxed)
    await tick()
    expect(pdfRedrawHeld('a.pdf')).toBe(false)
    expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE])
  })

  it('首图真正失败后保留错误，不自动再跑脚本', async () => {
    render.mockRejectedValueOnce(new Error('first render failed'))
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[]])
    expect(store().get(renderKeyOf(lp())).status).toBe('error')
    expect(lp().overrides).toEqual([])
  })

  it('试画连接不返回，看门狗撤掉等待，首图仍能开始，旧结果不再生效', async () => {
    const release = blockOne()
    const win = window as Window & { __MM_RENDER_TIMEOUT_MS__?: number }
    win.__MM_RENDER_TIMEOUT_MS__ = 500
    try {
      enterElementEdit('lp')
      await tick()
      requestRender(lp(), true)
      await vi.advanceTimersByTimeAsync(501)
      expect(render.mock.calls[0][2].signal.aborted).toBe(true)
      expect(render.mock.calls.map(c => c[1])).toEqual([[REDRAW_FRAME_OVERRIDE], []])
      expect(store().get(renderKeyOf(lp())).status).toBe('ready')
      release()
      await tick()
      expect(lp().overrides).toEqual([])
    } finally {
      delete win.__MM_RENDER_TIMEOUT_MS__
    }
  })

  it.each(['stop', 'invalidate', 'edit', 'prune', 'project'] as const)('等首图期间 %s，作废的试画不再执行或留结论', async change => {
    const release = blockOne()
    enterElementEdit('lp')
    requestRender(lp(), true)
    await tick()
    if (change === 'stop') store().stopBuild('a.pdf')
    if (change === 'invalidate') store().markStale(['a.pdf'])
    if (change === 'prune') store().prune(new Set(), new Set())
    if (change === 'project') {
      setCurrentProjectId('Q')
      setCurrentProjectId('P')
    }
    if (change === 'edit') s().commit(msg('用户修改'), (d) => {
      const p = d.objects.find(o => o.id === 'lp') as PanelObject
      p.x += 1
    })
    release()
    await tick()
    expect(render.mock.calls.map(c => c[1])).toEqual([[]])
    expect(lp().overrides).toEqual([])
    expect(pdfRedrawHeld('a.pdf')).toBe(false)
    expect(pdfRedrawSettled('a.pdf')).toBe(false)
  })
})

describe('静默转换的守则（2026-12-11）', () => {
  it('触发 A：排版里对一张图进图内编辑（双击 / 右键菜单 / 键盘同一个入口）：单独一步，撤销回原件', async () => {
    await seedLayoutPanel()
    const depth = s().past.length
    enterElementEdit('lp')
    await vi.waitFor(() => expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    expect(s().past.length).toBe(depth + 1)
    expect(render).toHaveBeenCalledTimes(1)
    expect(useUiStore.getState().status?.key).toBe('artifact.redrawnAuto')
    act_undo()
    expect(lp().overrides).toEqual([])
  })

  it('触发 B：「打开」一张还不在画布上的图（新建面板）：并进加图那一步，⌘Z 一次撤掉、redo 留得住', async () => {
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    s().undo()
    expect(panel()).toBeUndefined()
    expect(s().future.length).toBeGreaterThan(0)
  })

  it('触发 C：图已在画布上，用户点「打开」：重画单独一步', async () => {
    await seedLayoutPanel()
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(s().doc.objects.some((o) => o.type === 'panel' && o.overrides.length === 1)).toBe(true))
    expect(render).toHaveBeenCalledTimes(1)
  })

  it('程序化进入（redraw:false，如 liveSync 补进的进入）不触发', async () => {
    await seedLayoutPanel()
    enterElementEdit('lp', { redraw: false })
    await nothingRan()
  })

  it('用户自己改一个值：面板有了 override 就由引擎画 / 导出，不再叠一次试画，也不多一步历史', async () => {
    await seedLayoutPanel()
    const depth = s().past.length
    setOverride('lp', 'axes_0.title', 'text', 'x', true)
    await new Promise((r) => setTimeout(r, 40))
    expect(fetchFacts).not.toHaveBeenCalled()
    // engineRender 只被调了一次，带的就是用户这一个值（渲染调度器发的）；没有带重画记号的试画
    expect(render).toHaveBeenCalledTimes(1)
    expect(render.mock.calls[0]?.[1]).toEqual([{ gid: 'axes_0.title', prop: 'text', value: 'x' }])
    expect(lp().overrides).toHaveLength(1)
    expect(s().past.length).toBe(depth + 1)
  })

  it('打开项目 / 选中 / 缩放：不问字体事实、不试画、不写文档', async () => {
    await s().switchDocument({ ...oldProject(), canvases: undefined } as never, 'd_reopen')
    await seedLayoutPanel()
    useUiStore.setState({ status: null, statusAction: null } as never)
    useSelectionStore.getState().set(['lp'])
    useViewportStore.getState().zoomBy(1.5)
    useViewportStore.getState().zoomBy(0.5)
    await nothingRan()
  })

  it('试画失败：不出任何提示、不改文档；同一份文件不再自动重跑', async () => {
    render.mockRejectedValue(new Error('script failed'))
    await seedLayoutPanel()
    const depth = s().past.length
    enterElementEdit('lp')
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1))
    await new Promise((r) => setTimeout(r, 30))
    expect(lp().overrides).toEqual([])
    expect(s().past.length).toBe(depth)
    expect(useUiStore.getState().status).toBeNull()
    enterElementEdit('lp')
    await new Promise((r) => setTimeout(r, 40))
    expect(render).toHaveBeenCalledTimes(1)
    // 文件换了（mtime 变）身份键就变，重新有机会
    useAssetStore.setState({ byId: { 'a.pdf': { ...info('a.pdf'), mtime: 2 } } })
    enterElementEdit('lp')
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(2))
  })

  it('缺字：保留原件、不出提示，再次进入也不重跑', async () => {
    render.mockResolvedValue(boxed)
    await seedLayoutPanel()
    enterElementEdit('lp')
    await vi.waitFor(() => expect(pdfRedrawHeld('a.pdf')).toBe(true))
    expect(lp().overrides).toEqual([])
    expect(useUiStore.getState().status).toBeNull()
    enterElementEdit('lp')
    await new Promise((r) => setTimeout(r, 40))
    expect(render).toHaveBeenCalledTimes(1)
  })

  it('只读窗口：不问字体事实、不跑脚本、不写文档', async () => {
    await seedLayoutPanel()
    setWindowHold({ role: 'yielded', docId: s().documentId })
    try {
      enterElementEdit('lp')
      await nothingRan()
    } finally {
      setWindowHold(null)
    }
  })

  it('撤销栈上有可重做的步：不转换（提交会清掉 redo）', async () => {
    await seedLayoutPanel()
    s().commit(msg('另一件事'), (d) => { (d.objects.find((o) => o.id === 'lp') as PanelObject).x = 20 })
    s().undo()
    expect(s().future.length).toBe(1)
    enterElementEdit('lp')
    await nothingRan()
    expect(s().future.length).toBe(1)
  })

  it('进行中的手势：不转换；试画期间用户开始手势：丢弃这次、不动文档、redo 不丢，下次动作还能再试', async () => {
    await seedLayoutPanel()
    useInteractionStore.getState().begin('move')
    enterElementEdit('lp')
    await nothingRan()
    useInteractionStore.getState().end()

    let done: (v: unknown) => void = () => {}
    render.mockImplementation(() => new Promise((r) => { done = r }))
    enterElementEdit('lp')
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1))
    useInteractionStore.getState().begin('move')
    done(good)
    await new Promise((r) => setTimeout(r, 30))
    useInteractionStore.getState().end()
    expect(lp().overrides).toEqual([])
    expect(useUiStore.getState().status).toBeNull()
    render.mockResolvedValue(good)
    enterElementEdit('lp')
    await vi.waitFor(() => expect(lp().overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
  })
})

describe('切换项目时上一个项目的试画还没回来', () => {
  it('新项目里同名同 mtime 的图照样转换；旧的那次回来也不动新项目', async () => {
    let finishOld!: (v: typeof good) => void
    render.mockReturnValueOnce(new Promise((r) => { finishOld = r }))
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1))

    // 换到另一个项目（`projectStore` 换项目时清字体事实）：文件名与 mtime 都一样
    setCurrentProjectId('Q')
    usePdfFontFacts.getState().clear()
    useWorkspaceStore.getState().clear()
    useSelectionStore.getState().clear()
    await s().switchDocument(oldProject(), 'd_copy')
    openFastEdit('a.pdf')
    await vi.waitFor(() => expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE]))
    expect(render).toHaveBeenCalledTimes(2)
    const depth = s().past.length
    finishOld(good)
    await new Promise((r) => setTimeout(r, 20))
    expect(s().past.length).toBe(depth)
    expect(panel()?.overrides).toEqual([REDRAW_FRAME_OVERRIDE])
  })
})
