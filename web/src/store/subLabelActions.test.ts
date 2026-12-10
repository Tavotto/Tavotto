/**
 * 「序号」按钮的入口 `addSubLabelsWhenReady`：缺精确 manifest 的图先出图再落位；位图不等；等待中换项目就放弃；忙碌时不重复。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { Manifest } from '@/lib/api'
import { emptyProject, type PanelObject, type TextObject } from '@/types/document'

const manifests = new Map<string, Manifest>()
const requestRender = vi.fn()

vi.mock('@/store/renderStore', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/store/renderStore')>()
  return { ...real, exactPanelManifest: (_s: unknown, p: PanelObject) => manifests.get(p.id) ?? null }
})
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: (...a: unknown[]) => requestRender(...a),
}))

import { addSubLabelsWhenReady, useSubLabelStore } from './subLabelActions'
import { beginRestore, settleRestore, useDocumentStore } from './documentStore'
import { useRenderStore } from './renderStore'
import { useSelectionStore } from './selectionStore'
import { registerGesture } from './gestureCoordinator'

const s = () => useDocumentStore.getState()
const panel = (id: string, x: number, y: number, partial: Partial<PanelObject> = {}): PanelObject =>
  ({
    id, type: 'panel', x, y, w: 80, h: 60, fileId: `f_${id}`, fileKind: 'pdf',
    nativeW: 80, nativeH: 60, script: 'fig.py', overrides: [], ...partial,
  }) as PanelObject
const arrive = (id: string) => {
  manifests.set(id, {
    stem: id, size_mm: [80, 60],
    elements: [{ gid: 'figure', role: 'figure', label: '整张图', bbox: [0, 0, 1, 1], ink_bbox: [0.1, 0.1, 0.98, 0.97], editable: [], draggable: false }],
  } as unknown as Manifest)
  useRenderStore.setState({ byKey: { ...useRenderStore.getState().byKey } }) // 通知订阅者：一份渲染回来了
}
const texts = () => s().doc.objects.filter((o): o is TextObject => o.type === 'text')

beforeEach(async () => {
  manifests.clear()
  requestRender.mockReset()
  localStorage.clear()
  useSelectionStore.getState().clear()
  useSubLabelStore.setState({ busy: false })
  await s().switchDocument(emptyProject(), 'd_sublabel_ready')
  s().commit(literal('页面'), (d) => {
    d.page.w = 220
    d.page.h = 170
  })
})
const seed = (...ps: PanelObject[]) =>
  s().commit(literal('放入'), (d) => {
    d.objects.push(...ps)
  })

describe('addSubLabelsWhenReady', () => {
  it('还没出图的图：先请求渲染并等待，manifest 到了再一次落位（按内容外框，不是兜底）', async () => {
    seed(panel('p1', 100, 40))
    const run = addSubLabelsWhenReady()
    await Promise.resolve()
    expect(requestRender).toHaveBeenCalledTimes(1)
    expect(useSubLabelStore.getState().busy).toBe(true)
    expect(texts()).toHaveLength(0)
    arrive('p1')
    expect(await run).toBe('added')
    expect(useSubLabelStore.getState().busy).toBe(false)
    // 内容左缘 100 + 8 = 108（兜底会是 100）
    expect(texts()[0].x).toBeCloseTo(108)
  })

  it('等待中重复点按：忙碌，不叠', async () => {
    seed(panel('p1', 100, 40))
    const first = addSubLabelsWhenReady()
    await Promise.resolve()
    expect(await addSubLabelsWhenReady()).toBe('busy')
    arrive('p1')
    await first
    expect(texts()).toHaveLength(1)
  })

  it('等待中切了项目：放弃，对新活动的文档什么都不做', async () => {
    seed(panel('p1', 100, 40))
    const run = addSubLabelsWhenReady()
    await Promise.resolve()
    await s().switchDocument(emptyProject(), 'd_other')
    seed(panel('p1', 100, 40)) // 新文档里恰好有同 id 的图
    arrive('p1')
    expect(await run).toBe('stale')
    expect(texts()).toHaveLength(0)
    expect(useSubLabelStore.getState().busy).toBe(false)
  })

  it('文档还在恢复（占位文档不许写）时点按：交给恢复流程记着，门开后再落位，不静默吞掉', async () => {
    seed(panel('p1', 100, 40))
    arrive('p1')
    const token = beginRestore(null)
    expect(await addSubLabelsWhenReady()).toBe('deferred')
    expect(texts()).toHaveLength(0)
    settleRestore(token, { state: 'ready', reason: 'restored' })
    await vi.waitFor(() => expect(texts()).toHaveLength(1))
  })

  it('恢复没成（needs_user）时点按：和其它入口一样由恢复流程接手，不静默丢弃', async () => {
    seed(panel('p1', 100, 40))
    arrive('p1')
    const token = beginRestore(null)
    expect(settleRestore(token, { state: 'needs_user', issue: {
      pj: null, gen: token.gen, kind: 'missing', ref: { id: 'x', name: 'X' }, alternatives: [],
    } })).toBe(true)
    expect(await addSubLabelsWhenReady()).toBe('deferred')
    await vi.waitFor(() => expect(useDocumentStore.getState().restoreGate.state).toBe('ready'))
  })

  it('门关着时连点 3 次：门开后只提交一次，一次撤销就清掉序号', async () => {
    seed(panel('p1', 100, 40))
    arrive('p1')
    const token = beginRestore(null)
    expect(await addSubLabelsWhenReady()).toBe('deferred')
    expect(await addSubLabelsWhenReady()).toBe('deferred')
    expect(await addSubLabelsWhenReady()).toBe('deferred')
    settleRestore(token, { state: 'ready', reason: 'restored' })
    await vi.waitFor(() => expect(texts()).toHaveLength(1))
    await new Promise((r) => setTimeout(r, 20))
    expect(texts()).toHaveLength(1)
    s().undo()
    expect(texts()).toHaveLength(0)
  })

  it('恢复期间换了排版：记着的点按不加到新排版上', async () => {
    seed(panel('p1', 100, 40))
    arrive('p1')
    const token = beginRestore(null)
    expect(await addSubLabelsWhenReady()).toBe('deferred')
    await s().switchDocument(emptyProject(), 'd_other_layout')
    seed(panel('p1', 100, 40))
    settleRestore(token, { state: 'ready', reason: 'restored' })
    await new Promise((r) => setTimeout(r, 20))
    expect(texts()).toHaveLength(0)
  })

  it('等出图期间同一份文档被重新载入（文档 / 画布没换）：对新载入的那份重来，不静默放弃', async () => {
    seed(panel('p1', 100, 40))
    const run = addSubLabelsWhenReady()
    await Promise.resolve()
    useDocumentStore.setState({ loadSeq: s().loadSeq + 1 })
    arrive('p1')
    expect(await run).toBe('added')
    expect(texts()).toHaveLength(1)
  })

  it('位图永远没有 manifest：不请求渲染、不等待，直接走兜底', async () => {
    seed(panel('p1', 100, 40, { fileKind: 'raster', script: undefined }))
    expect(await addSubLabelsWhenReady()).toBe('added')
    expect(requestRender).not.toHaveBeenCalled()
    expect(texts()).toHaveLength(1)
    expect(texts()[0].x).toBeCloseTo(100)
  })

  it('已有精确 manifest 的图不等待', async () => {
    seed(panel('p1', 100, 40))
    arrive('p1')
    expect(await addSubLabelsWhenReady()).toBe('added')
    expect(requestRender).not.toHaveBeenCalled()
  })

  it('等待中用户开始了新的手势：落位前先收掉它，序号不并进手势的事务，撤销各自一步', async () => {
    seed(panel('p1', 100, 40))
    s().commit(literal('备注'), (d) => {
      d.objects.push({ id: 'note', type: 'text', text: 'note', x: 150, y: 120, w: 20, h: 5 } as TextObject)
    })
    const run = addSubLabelsWhenReady()
    await Promise.resolve()
    // 等渲染期间开始拖动那段文字：事务开着，手势登记自己的收尾
    s().beginTxn(literal('拖动'))
    s().txnUpdate((d) => {
      const n = d.objects.find((o) => o.id === 'note')!
      n.x = 160
    })
    registerGesture(() => s().endTxn())
    arrive('p1')
    expect(await run).toBe('added')
    const note = () => s().doc.objects.find((o) => o.id === 'note')!
    expect(texts().filter((t) => t.id !== 'note')).toHaveLength(1)
    expect(note().x).toBe(160)
    // 手势先落成自己的一步；序号是后一步：撤销一次只拿走序号，手势的移动还在
    s().undo()
    expect(texts().filter((t) => t.id !== 'note')).toHaveLength(0)
    expect(note().x).toBe(160)
    s().undo()
    expect(note().x).toBe(150)
  })
})
