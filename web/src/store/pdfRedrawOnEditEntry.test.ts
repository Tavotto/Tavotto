import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emptyProject, type PanelObject } from '@/types/document'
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

/**
 * 进单图编辑后，字体有问题的 PDF 原件后台换成脚本重画（体验报告 v3.1 2A）：
 * 只由用户动作（手动「打开」）触发；带 guard 的自动进入、打开项目、切换画布都不触发（ADR 0013 §6）；
 * 试画的 manifest 报缺字就不提交、保留原件。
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
  await s().switchDocument(emptyProject(), 'd_redraw')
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
      { ...emptyProject(), canvases: undefined } as never,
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
    await s().switchDocument(emptyProject(), 'd_other2')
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
