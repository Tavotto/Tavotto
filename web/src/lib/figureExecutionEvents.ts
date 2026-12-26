import type { FigureSnapshotInvalidation } from '@/lib/api'
import type { FigureOrigin } from '@/types/document'

/** `user` = 用户主动发起的运行（数据可能变了）；`passive` = 渲染 / SSE / 自动运行带出来的执行事实 */
export type FigureExecutionOrigin = 'user' | 'passive'
type Consumer = (execution: FigureSnapshotInvalidation, pj: string | null, origin: FigureExecutionOrigin) => void
let consumer: Consumer | undefined
const early: Parameters<Consumer>[] = []

// 主动重跑次数（项目 × 源）。导出指纹读它：源 ID / 尺寸 / overrides 都没变时，数据仍可能变了（#3621）。
const userReruns = new Map<string, number>()
export function recordUserRerun(pj: string | null, sourceId: string): void {
  const key = JSON.stringify([pj, sourceId])
  userReruns.set(key, (userReruns.get(key) ?? 0) + 1)
}
export function userRerunCount(pj: string | null, sourceId: string): number {
  return userReruns.get(JSON.stringify([pj, sourceId])) ?? 0
}

type OriginAdoption = (sent: FigureOrigin, adopted: FigureOrigin, pj: string | null) => void
let adoptionConsumer: OriginAdoption | undefined

/** A store-free relay keeps renderStore outside the document coordinator's import graph. */
export function registerFigureExecutionConsumer(next: Consumer): void {
  consumer = next
  for (const event of early.splice(0)) next(...event)
}

/** Verified cold-replay adoptions reach the document coordinator through the same relay. */
export function registerFigureOriginAdoptionConsumer(next: OriginAdoption): void {
  adoptionConsumer = next
}

export function observeFigureOriginAdoption(sent: FigureOrigin, adopted: FigureOrigin, pj: string | null): void {
  adoptionConsumer?.(sent, adopted, pj)
}

/** Missing/unknown execution evidence is never converted into a default owner or a guessed run. */
export function observeFigureExecution(
  value: unknown,
  pj: string | null,
  origin: FigureExecutionOrigin = 'passive',
): boolean {
  if (!value || typeof value !== 'object') return false
  const fact = value as Record<string, unknown>
  const nonempty = (v: unknown): v is string => typeof v === 'string' && v.length > 0
  if ((fact.scope !== 'owner' && fact.scope !== 'sources') || !nonempty(fact.script) ||
      (fact.run_config !== null && !nonempty(fact.run_config)) || !nonempty(fact.execution_id) ||
      !Array.isArray(fact.source_ids) || !fact.source_ids.every(nonempty) ||
      (fact.receipt_ids !== undefined && (!Array.isArray(fact.receipt_ids) || !fact.receipt_ids.every(nonempty)))) return false
  const execution = value as FigureSnapshotInvalidation
  if (consumer) consumer(execution, pj, origin)
  else early.push([execution, pj, origin])
  return true
}
