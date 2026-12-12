import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { BatchApplyBar, STACK_FROM, useBatchPager } from './BatchApplyBar'
import { ChangePlanCard } from './ChangePlanCard'
import { cp } from './changePlanModel'
import { AssistantNoteBubble } from './AssistantNoteBubble'
import { BatchNoteCard } from './ReviewNoteCard'

/** 压在后面的卡（最多两张）各自的错开：像聊天里叠起来的一摞照片，一眼看得出后面还有（用户 2026-12-04：要 iMessage 那样交错，不要整齐的边） */
const BEHIND = ['translate-x-[7px] translate-y-[8px] rotate-[2.4deg]', '-translate-x-[6px] translate-y-[12px] -rotate-[2.8deg] bg-surface-2'] as const

/**
 * 排版审阅按图拆出来的一批卡画成一组（ADR 0206 修订 2026-12-04）：上面一张合并的「审阅意见」，下面紧挨着
 * 「N 张图的修改方案」那一行和各图的方案卡——不再每张卡各带一张审阅意见、被隔开（用户以为第一张没出卡）。
 * 到 `STACK_FROM` 张就叠起来：只露当前那一张，后面的卡错开、带一点旋转露出边角；卡下面一排「上一张 / 下一张」。
 */
export function BatchGroup({ batch, keys }: { batch: string; keys: readonly string[] }) {
  useTranslation('ai')
  const all = useChangePlanStore((s) => s.entries)
  const entries = useMemo(() => keys.map((k) => all[k]).filter((e): e is PlanEntry => !!e), [keys, all])
  const at = useBatchPager((s) => s.at[batch] ?? 0)
  const go = useBatchPager((s) => s.go)
  const stacked = entries.length >= STACK_FROM
  const i = Math.min(Math.max(at, 0), entries.length - 1)
  const shown = stacked ? entries.slice(i, i + 1) : entries
  // 「查看」实心只给一张：叠起来时就是露出来的那张，排开时是第一张待确认的
  const primary = (stacked ? shown : entries).find((e) => e.status === 'ready')?.key
  const behind = Math.min(BEHIND.length, entries.length - 1)
  return (
    <div className="flex flex-col gap-(--item-gap)" data-change-plan-turn={keys[0]} data-change-plan-batch-group={batch}>
      {/* 画布级请求扇出的一批：顶上是用户在整张画布上说的那句话（审阅来源的批没有这一条） */}
      {entries[0]?.from === 'assistant' && !!entries[0].request.canvasInstruction && <AssistantNoteBubble entry={entries[0]} />}
      <BatchNoteCard entries={entries} current={stacked ? shown[0]?.key : undefined} onPick={stacked ? (k) => go(batch, keys.indexOf(k)) : undefined} />
      <BatchApplyBar batch={batch} />
      {stacked ? (
        <>
          {/* 一摞卡：后面的错开压着，露出来的那张在最上面；底下留出错开的余量，不让边角贴着下一排按钮 */}
          <div className="relative px-1.5 pb-3.5">
            {/* 远的先画、近的后画：都是定位元素，后画的压在上面（不写内联 z-index） */}
            {BEHIND.slice(0, behind)
              .map((cls, n) => (
                <Card key={n} aria-hidden padding="none" className={`absolute inset-x-1.5 top-0 bottom-3.5 border border-border ${cls}`} data-change-plan-stack-behind />
              ))
              .reverse()}
            {shown.map((e) => (
              <div key={e.key} className="relative animate-settle-in" data-change-plan-batch-card={e.key}>
                <ChangePlanCard entry={e} latest={e.key === primary} />
              </div>
            ))}
          </div>
          <div className="mt-1 flex items-center gap-2" data-change-plan-batch-pager>
            <Button variant="secondary" size="lg" className="min-w-[5.5rem]" disabled={i === 0} onClick={() => go(batch, i - 1)} data-change-plan-batch-prev>
              {cp('batch.prev')}
            </Button>
            <span className="flex-1 text-center type-meta tabular-nums" data-change-plan-batch-at>
              {i + 1} / {entries.length}
            </span>
            <Button variant="secondary" size="lg" className="min-w-[5.5rem]" disabled={i === entries.length - 1} onClick={() => go(batch, i + 1)} data-change-plan-batch-next>
              {cp('batch.next')}
            </Button>
          </div>
        </>
      ) : (
        shown.map((e) => (
          <div key={e.key} data-change-plan-batch-card={e.key}>
            <ChangePlanCard entry={e} latest={e.key === primary} />
          </div>
        ))
      )}
    </div>
  )
}
