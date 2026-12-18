import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emptyProject, type PanelObject } from '@/types/document'
import { isProjectCenteringOverride } from '@/lib/projectCenteringMarker'
import type { PanelInfo } from '@/lib/api'

const fetchFacts = vi.hoisted(() => vi.fn())
const render = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  fetchPanelFontFacts: fetchFacts,
  engineRender: render,
}))

import { msg } from '@/i18n'
import { REDRAW_FRAME_OVERRIDE } from '@/lib/scriptedBitmaps'
import { setCurrentProjectId } from '@/lib/session'
import { useAssetStore } from './assetStore'
import { useDocumentStore } from './documentStore'
import { pdfRedrawHeld, usePdfFontFacts } from './pdfFontFacts'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'
import '@/hooks/useKeyboard' // 状态行「撤销」的入口（runUndoRedo）在它加载时交进来
import { useInteractionStore } from './interactionStore'
import { openFastEdit, startWorkspaceModeSync, useWorkspaceStore } from './workspace'
import { enterElementEdit, setOverride } from './actions'
import { setWindowHold } from './documentStore'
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
    expect(render).toHaveBeenCalledWith('a.pdf', [REDRAW_FRAME_OVERRIDE])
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
    expect(render).toHaveBeenCalledWith('a.pdf', panel()!.overrides)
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
