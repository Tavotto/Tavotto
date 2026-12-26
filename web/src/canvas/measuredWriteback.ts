/**
 * 「量完写回」的历史规则（ADR 0163 竖排一节）。
 *
 * 画布文字的框有一边由渲染撑出来（横排的高、竖排的宽），`TextView` 量完要写回文档。
 * 这笔写回有三种处境，**全路径只此一套规则**：
 *
 * 1. **手势事务开着**（拖柄、拖动……）：`txnUpdate`——并进这一条事务，撤销一次连它一起退；
 * 2. **刚刚有一条历史动过这个对象**（切排向、改字、改字号 / 行距……）：`amendLast`——并进**那一条**历史。
 *    竖排的写回会挪 `x`（右边缘不动），`x` 不是量一次就能重新推出来的值——写回留在历史之外，
 *    撤销后就回不到操作前的位置（切竖排再撤销，`x` 停在量出来的那个值上）；
 * 3. **没有触发它的历史**（打开项目、字体 / 公式晚到、窗口缩放）：`silent`——纯派生值，下次量还会一样。
 *
 * 「刚刚」= 最后一条历史是 `FRESH_MS` 内才落下的，且补丁真的碰过这个对象：
 * 量到的是那一次操作的后果，而不是很久以前某条历史的。
 */
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { useDocumentStore, type HistoryEntry } from '@/store/documentStore'
import type { CanvasObject } from '@/types/document'

/** 一次操作落下历史之后，渲染量到结果的最长等待（同一帧 / 布局之后；留足一帧慢的余量） */
export const FRESH_MS = 600

let seen: unknown = null
let seenAt = 0
let seenDepth = 0

function noteHistory(): HistoryEntry | undefined {
  const { past } = useDocumentStore.getState()
  const last = past.at(-1)
  if (last !== seen) {
    // 撤销让栈变浅、露出更早的一条：那不是「刚刚落下的」，不记新鲜（撤销之后的重量只能静默）
    seenAt = past.length < seenDepth ? Number.NEGATIVE_INFINITY : performance.now()
    seen = last
  }
  seenDepth = past.length
  return last
}

// 历史一落下就记时（订阅里记，不等量的人来问——来问时可能已经过了很久）
useDocumentStore.subscribe(noteHistory)

export type MeasuredChange = { id: string; apply: (o: CanvasObject) => void }
type Indexed = MeasuredChange & { at: number }

/** 先在不可变快照上按 id 定位，避免为找一个对象把前面几百个对象都代理一遍。 */
function locate(changes: MeasuredChange[], objects: CanvasObject[]): Indexed[] {
  // 同一标注可能既改行长又改行高。保持读数顺序，二者都在同一份草稿上运算。
  const pending = new Map<string, MeasuredChange[]>()
  for (const change of changes) {
    const list = pending.get(change.id)
    if (list) list.push(change)
    else pending.set(change.id, [change])
  }
  const result: Indexed[] = []
  for (let at = 0; at < objects.length && pending.size; at++) {
    const id = objects[at].id
    const list = pending.get(id)
    if (!list) continue
    for (const change of list) result.push({ ...change, at })
    pending.delete(id)
  }
  return result
}

function update(changes: Indexed[]) {
  return (doc: { objects: CanvasObject[] }) => {
    for (const { at, id, apply } of changes) {
      const object = doc.objects[at]
      if (object?.id === id) apply(object)
    }
  }
}

function changedIndices(entry: HistoryEntry): Set<number> | 'all' {
  const indices = new Set<number>()
  for (const patch of entry.patches) {
    if (patch.path[0] !== 'objects') continue
    if (patch.path.length === 1) return 'all'
    const at = patch.path[1]
    if (typeof at === 'number') indices.add(at)
  }
  return indices
}

/**
 * 一轮布局或 ResizeObserver 回调可能送来整张机理图的文字。只在本轮内合并，
 * 不把测量拖到下一帧，不跨用户操作，也不放松「这条历史真的碰过这个对象」。
 * 同条历史内只写一次。与手势或最后一条历史无关的变化，至多另写一次。
 */
export function writeMeasurements(changes: MeasuredChange[]): void {
  if (!changes.length) return
  const state = useDocumentStore.getState()
  const items = locate(changes, state.doc.objects)
  if (!items.length) return
  if (state.txn) {
    state.txnUpdate(update(items))
    return
  }
  const last = noteHistory()
  if (!last || performance.now() - seenAt > FRESH_MS) {
    state.silent(update(items))
    return
  }
  const touched = changedIndices(last)
  const linked: Indexed[] = []
  const other: Indexed[] = []
  for (const item of items) {
    if (touched === 'all' || touched.has(item.at)) linked.push(item)
    else other.push(item)
  }
  // 单次写入没有重入窗口。两笔之间即使项目 ID 回到原值，前一次排版也已过期。
  const project = linked.length && other.length ? captureProjectEpoch() : null
  if (linked.length && !state.amendLast(last, update(linked))) return
  if (!other.length || (project && !project.still())) return

  // amendLast 会同步通知订阅者。若在其中换图、换文档或产生下一笔操作，不能把本轮
  // 剩下的测量写到另一处。即使 id 相同，也只接受最初量的对象。
  const current = useDocumentStore.getState()
  if (current.loadSeq !== state.loadSeq || current.documentId !== state.documentId ||
      current.activeCanvasId !== state.activeCanvasId || current.txn) return
  const unchanged = other.filter(({ at }) => current.doc.objects[at] === state.doc.objects[at])
  if (unchanged.length) current.silent(update(unchanged))
}

export function writeMeasured(id: string, apply: (o: CanvasObject) => void): void {
  writeMeasurements([{ id, apply }])
}
