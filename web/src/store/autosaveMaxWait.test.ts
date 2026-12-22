/**
 * 本机恢复稿的最长等待：停手 1 s 就写的那只计时器每次编辑都重来，一直改就一直不写。
 * 另有一只从「最早一笔还没写进本机的编辑」起算、不随新编辑顺延的计时器（`LOCAL_MAX_MS`）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { LOCAL_MAX_MS, setProjectWriteCapability } from '@/lib/autosaveProject'
import { setCurrentProjectId } from '@/lib/session'
import type { CanvasData } from '@/types/document'
import { canvasToDoc } from '@/types/document'
import { flushAutosave, resumeAutosave, startAutosave, suspendAutosaveFor, useDocumentStore } from './documentStore'

let docId: string
let puts = 0
globalThis.fetch = (async (_url: unknown, init?: RequestInit) => {
  if (init?.method !== 'PUT') return new Response('{}', { status: 404 })
  puts++
  return new Response(JSON.stringify({ ok: true, saved_at: 1, revision: 'r1' }), { status: 200 })
}) as typeof fetch

const s = () => useDocumentStore.getState()
/** 每次写本机稿时里面的 x（写成即记，不管之后写盘成功清没清掉） */
const drafts: number[] = []
const realSet = Storage.prototype.setItem

function seed(): void {
  const canvas: CanvasData = {
    id: 'c1', name: 'Fig 1', page: { w: 150, h: 100 }, guides: [],
    objects: [{
      id: 'o1', type: 'panel', fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 80, nativeH: 60,
      overrides: [], x: 10, y: 20, w: 40, h: 30, script: null,
    }],
  }
  useDocumentStore.setState({
    doc: canvasToDoc(canvas), documentId: docId, projectMeta: { id: 'p1', name: '排版一', createdAt: 1 },
    canvases: [canvas], activeCanvasId: 'c1', openTabs: ['c1'], canvasSessions: {}, past: [], future: [],
    txn: null, dirty: false, saveState: 'clean', saveIssue: null, loadSeq: s().loadSeq + 1,
  })
}
const edit = (x: number) => s().commit(literal('挪一下'), (d) => { d.objects[0].x = x })
const drag = (x: number) => s().txnUpdate((d) => { d.objects[0].x = x })
/** 每 500 ms 改一笔，共 n 笔；第 i 笔的 x = i */
async function keepEditing(n: number, step: (x: number) => void = edit): Promise<void> {
  for (let i = 1; i <= n; i++) {
    step(i)
    await vi.advanceTimersByTimeAsync(500)
  }
}

let stop: () => void
beforeEach(({ task }) => {
  docId = `d_wait_${task.id}`
  vi.useFakeTimers()
  localStorage.clear()
  puts = 0
  drafts.length = 0
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, k: string, v: string) {
    realSet.call(this, k, v)
    if (k === `tavotto.autosave.${docId}`) drafts.push(JSON.parse(v).canvases[0].objects[0].x)
  })
  setCurrentProjectId('pj1')
  setProjectWriteCapability(false) // 项目写入的 30 s 那只不许替它兜着
  resumeAutosave()
  seed()
  stop = startAutosave()
})
afterEach(() => {
  stop()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('一直在改', () => {
  it('连续编辑 5 分钟，每 5 秒都有一份本机稿，内容是到点那一刻的', async () => {
    await keepEditing(600)
    // 每一份写成之后由下一笔编辑（500 ms 后）重新起算：间隔 ≤ LOCAL_MAX_MS + 一笔编辑的间隔
    expect(drafts.length).toBeGreaterThanOrEqual(Math.floor(300_000 / (LOCAL_MAX_MS + 500)))
    expect(drafts.length).toBeLessThanOrEqual(300_000 / LOCAL_MAX_MS)
    expect(drafts[0]).toBe(LOCAL_MAX_MS / 500)
    const gaps = drafts.map((x, i) => x - (drafts[i - 1] ?? 0))
    expect(Math.max(...gaps) * 500).toBeLessThanOrEqual(LOCAL_MAX_MS + 500)
  })

  it('停手 1 秒照旧只写一份，之后不再多写', async () => {
    edit(7)
    await vi.advanceTimersByTimeAsync(LOCAL_MAX_MS * 3)
    expect(drafts).toEqual([7])
    expect(puts).toBe(1)
  })

  it('别的路先冲刷过了：最长等待从下一笔编辑重新起算', async () => {
    await keepEditing(8) // 4 s
    flushAutosave()
    expect(drafts).toEqual([8])
    await keepEditing(4) // 又 2 s：旧的那只若还在走，此时已经到点
    expect(drafts).toEqual([8])
  })
})

describe('手势进行中', () => {
  it('拖着不放时不写中途坐标，松手后立刻补写', async () => {
    s().beginTxn(literal('拖动'))
    await keepEditing(20, drag) // 10 s，远超最长等待
    expect(drafts).toEqual([])
    drag(77)
    s().endTxn()
    expect(drafts).toEqual([]) // 不压在松手那一下的同步路径上
    await vi.advanceTimersByTimeAsync(0)
    expect(drafts).toEqual([77])
  })

  it('一次接一次地拖：等到的是事务边界，不是停手', async () => {
    for (let g = 1; g <= 10; g++) {
      s().beginTxn(literal('拖动'))
      await keepEditing(3, drag)
      drag(g * 100)
      s().endTxn()
      await vi.advanceTimersByTimeAsync(100)
    }
    expect(drafts.length).toBeGreaterThanOrEqual(2)
    expect(drafts.every((x) => x % 100 === 0)).toBe(true)
  })
})

describe('不该写的时候', () => {
  it('挂起自动保存（教程重置）后，到点也不写', async () => {
    await keepEditing(4)
    suspendAutosaveFor(docId)
    await vi.advanceTimersByTimeAsync(LOCAL_MAX_MS * 2)
    expect(drafts).toEqual([])
  })

  it('换了文档：新文档从自己的第一笔编辑起算，不接着旧文档的计时', async () => {
    await keepEditing(8) // 旧文档已经等了 4 s
    const next = s().buildProject()
    docId = `${docId}_next`
    const switched = s().switchDocument(next, docId)
    await vi.advanceTimersByTimeAsync(10)
    expect(await switched).toBe(true)
    drafts.length = 0
    await keepEditing(4) // 2 s：旧的那只若还在走，此时已经到点
    expect(drafts).toEqual([])
    await keepEditing(7)
    expect(drafts).toHaveLength(1)
  })
})
