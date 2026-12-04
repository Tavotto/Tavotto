import { useMemo } from 'react'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { BatchApplyBar, STACK_FROM, useBatchPager } from './BatchApplyBar'
import { ChangePlanCard } from './ChangePlanCard'
import { BatchNoteCard } from './ReviewNoteCard'

/**
 * 排版审阅按图拆出来的一批卡画成一组（ADR 0206 修订 2026-12-04）：上面一张合并的「审阅意见」，下面紧挨着
 * 「N 张图的修改方案」那一行和各图的方案卡——不再每张卡各带一张审阅意见、被隔开（用户以为第一张没出卡）。
 * 到 `STACK_FROM` 张就叠起来：只露当前那一张，下面两道收窄的边，「‹ n / N ›」切换。
 */
export function BatchGroup({ batch, keys }: { batch: string; keys: readonly string[] }) {
  const all = useChangePlanStore((s) => s.entries)
  const entries = useMemo(() => keys.map((k) => all[k]).filter((e): e is PlanEntry => !!e), [keys, all])
  const at = useBatchPager((s) => s.at[batch] ?? 0)
  const go = useBatchPager((s) => s.go)
  const stacked = entries.length >= STACK_FROM
  const i = Math.min(Math.max(at, 0), entries.length - 1)
  const shown = stacked ? entries.slice(i, i + 1) : entries
  // 「查看」实心只给一张：叠起来时就是露出来的那张，排开时是第一张待确认的
  const primary = (stacked ? shown : entries).find((e) => e.status === 'ready')?.key
  return (
    <div className="flex flex-col gap-(--item-gap)" data-change-plan-turn={keys[0]} data-change-plan-batch-group={batch}>
      <BatchNoteCard entries={entries} current={stacked ? shown[0]?.key : undefined} onPick={stacked ? (k) => go(batch, keys.indexOf(k)) : undefined} />
      <BatchApplyBar batch={batch} />
      {shown.map((e) => (
        <div key={e.key} data-change-plan-batch-card={e.key}>
          <ChangePlanCard entry={e} latest={e.key === primary} />
        </div>
      ))}
      {/* 叠起来：卡下面露两道收窄的边，一眼看出后面还压着别的卡 */}
      {stacked && (
        <div aria-hidden className="-mt-(--item-gap) flex flex-col items-center" data-change-plan-stack-edges>
          <div className="h-1.5 w-[calc(100%-12px)] rounded-b-lg bg-surface shadow-card" />
          <div className="h-1.5 w-[calc(100%-24px)] rounded-b-lg bg-surface/70 shadow-card" />
        </div>
      )}
    </div>
  )
}
