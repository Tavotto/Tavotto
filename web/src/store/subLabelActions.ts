/**
 * 「序号」按钮的入口：先让还没有精确 manifest 的面板出图，再一次 commit 落位。
 *
 * 序号要读图的内容外框（`figure.ink_bbox`，几何权威 ADR 0017），而排版模式下的图常常还没被引擎渲染过——
 * 不等的话，首次点按几乎都只能走「放在图框外侧」的兜底。做法参照一键排版（`settleNewFigures`）：
 * 对缺精确 manifest 的面板 `requestRender`，等它们回来（有上限），拿到 `exactPanelManifest` 后再调 `addSubLabels`。
 * 位图、旋转 / 翻转、原生执行的图永远没有 manifest（`resizable` 为假），不等，直接走兜底。
 * 等待期间按钮忙碌；换了文档 / 画布 / 项目就放弃，不对新活动的那份做任何事。
 * **免费能力的模块，不放任何权益判断。**
 */
import { create } from 'zustand'
import type { PanelObject } from '@/types/document'
import { addSubLabels } from './actions'
import { useDocumentStore } from './documentStore'
import { deferUserEntry, takeDeferredEntryOutcome } from './documentRestore'
import { contextNow, resizable, sameContext } from './quickLayoutActions'
import { requestRender } from './renderScheduler'
import { exactPanelManifest, useRenderStore } from './renderStore'
import { finishActiveGesture } from './gestureCoordinator'

/** 等图出第一张图的上限（ms）；到点没回来的面板按没有几何处理 */
export const SUB_LABEL_SETTLE_MS = 15_000

export const useSubLabelStore = create<{ busy: boolean }>(() => ({ busy: false }))

/** `deferred`：恢复门 / 只读窗口关着，动作已交给恢复流程记着（门开后重新执行，界面由那边说明）；`blocked`：写入口仍被挡（它自己会说原因） */
export type SubLabelOutcome = 'added' | 'busy' | 'stale' | 'blocked' | 'deferred'

/** 恢复门关着时已记下的那一次点按（同一时刻最多一条） */
let deferredToken: number | null = null
let deferredSeq = 0

const panelsNow = (): PanelObject[] =>
  useDocumentStore.getState().doc.objects.filter((o): o is PanelObject => o.type === 'panel')

export async function addSubLabelsWhenReady(): Promise<SubLabelOutcome> {
  if (useSubLabelStore.getState().busy) return 'busy'
  finishActiveGesture()
  // 文档还在恢复（占位文档不许写）/ 恢复没成等用户选：这次点按交给恢复流程记着，文档定下来后重新走一遍本入口——
  // 绑着排队那一刻的恢复代际；被更新的显式意图取代、换了项目就丢并说一句；needs_user 按失败原因走和其它入口一样的出口
  // 已经记着一次就不再排第二条：门开后逐条执行会多出撤销步骤（序号撤一次还在）
  if (deferredToken !== null) return 'deferred'
  const token = ++deferredSeq
  const clear = () => {
    if (deferredToken === token) deferredToken = null
  }
  deferredToken = token
  const gate = deferUserEntry(() => {
    clear()
    void addSubLabelsWhenReady()
  })
  if (gate !== 'run') {
    void takeDeferredEntryOutcome()?.then(clear)
    return 'deferred'
  }
  clear()
  // 等图出第一张图期间同一份文档被重新载入（项目文件落地，loadSeq 前进、文档 / 画布没换）：对着新载入的那份重来一次，
  // 而不是静默放弃——用户在加图之后立刻点，正好会撞上这次重载
  for (let attempt = 0; attempt < 2; attempt++) {
    const outcome = await settleThenPlace()
    if (outcome !== 'reloaded') return outcome
  }
  return 'stale'
}

async function settleThenPlace(): Promise<SubLabelOutcome | 'reloaded'> {
  const ctx = contextNow()
  const ready = (id: string) => {
    const cur = useDocumentStore.getState().doc.objects.find((o) => o.id === id)
    return !cur || cur.type !== 'panel' || !!exactPanelManifest(useRenderStore.getState(), cur)
  }
  const pending = panelsNow().filter((p) => resizable(p) && !ready(p.id))
  if (pending.length) {
    useSubLabelStore.setState({ busy: true })
    try {
      for (const p of pending) requestRender(p)
      await new Promise<void>((resolve) => {
        const done = () => pending.every((p) => ready(p.id))
        if (done()) return resolve()
        const timer = setTimeout(() => {
          unsubscribe()
          resolve()
        }, SUB_LABEL_SETTLE_MS)
        const unsubscribe = useRenderStore.subscribe(() => {
          if (!done()) return
          clearTimeout(timer)
          unsubscribe()
          resolve()
        })
      })
    } finally {
      useSubLabelStore.setState({ busy: false })
    }
    if (!sameContext(ctx)) {
      const now = contextNow()
      // 文档 / 画布没换、只是被重新载入：重来；换了文档 / 画布 / 项目：放弃，不对新活动的那份做任何事
      return now.documentId === ctx.documentId && now.canvasId === ctx.canvasId ? 'reloaded' : 'stale'
    }
  }
  return addSubLabels() ? 'added' : 'blocked'
}
