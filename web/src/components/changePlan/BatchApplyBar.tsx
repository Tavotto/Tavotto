import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { panelOf, pendingConfirm, sourceOf, useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { Button } from '../ui/Button'
import { cp, effectiveStatus, isScriptPlan } from './changePlanModel'

/** 这一批里每张卡此刻的状态（各自对着自己那张图判） */
function statusOf(e: PlanEntry) {
  const panel = panelOf(e)
  return effectiveStatus(e, panel?.overrides ?? null, panel ? sourceOf(panel) : null)
}

/**
 * 排版审阅按图拆出来的一批卡（ADR 0206 修订 2026-12-04）此刻能不能「全部应用」：
 * - `figures`：这一批有几张图的卡（不到 2 张不出这一行）；
 * - `ready`：能一次应用的卡（待确认、没有要先回答的确认、不是脚本方案）；
 * - `waiting`：还有卡在生成——全部出好之前按钮灰着，免得先出来的那张被单独应用、后出来的被漏掉。
 */
export function batchApplyState(entries: readonly PlanEntry[], status: (e: PlanEntry) => string = statusOf) {
  const live = entries.filter((e) => e.status !== 'discarded' && e.status !== 'failed')
  const ready = live.filter((e) => status(e) === 'ready' && !pendingConfirm(e) && !isScriptPlan(e) && !e.scriptBusy)
  return {
    figures: new Set(live.map((e) => e.panelId)).size,
    ready,
    waiting: live.some((e) => e.status === 'generating'),
  }
}

/** 一批卡上方的一行：「N 张图的修改方案」+「全部应用」。逐张撤销照旧在各自的卡上 */
export function BatchApplyBar({ batch }: { batch: string }) {
  useTranslation('ai')
  const order = useChangePlanStore((s) => s.order)
  const all = useChangePlanStore((s) => s.entries)
  const entries = useMemo(() => order.map((k) => all[k]).filter((e): e is PlanEntry => !!e && e.request.batch === batch), [order, all, batch])
  // 各卡的状态对着各自那张图的覆盖判：文档 / 素材一变就重算
  useDocumentStore((s) => s.doc.objects)
  useAssetStore((s) => s.byId)
  const { figures, ready, waiting } = batchApplyState(entries)
  if (figures < 2 || (!waiting && ready.length === 0)) return null
  return (
    <div className="flex items-center gap-2" data-change-plan-batch={batch}>
      <span className="min-w-0 flex-1 truncate type-meta">{cp('batch.title', { count: figures })}</span>
      <Button
        variant="secondary"
        size="sm"
        disabled={waiting}
        title={waiting ? cp('batch.waiting') : undefined}
        onClick={() => {
          for (const e of ready) useChangePlanStore.getState().apply(e.key)
        }}
        data-change-plan-batch-apply
      >
        {cp('batch.applyAll')}
      </Button>
    </div>
  )
}
