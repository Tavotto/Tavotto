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
import { contextNow, resizable, sameContext } from './quickLayoutActions'
import { requestRender } from './renderScheduler'
import { exactPanelManifest, useRenderStore } from './renderStore'
import { finishActiveGesture } from './gestureCoordinator'

/** 等图出第一张图的上限（ms）；到点没回来的面板按没有几何处理 */
export const SUB_LABEL_SETTLE_MS = 15_000

export const useSubLabelStore = create<{ busy: boolean }>(() => ({ busy: false }))

export type SubLabelOutcome = 'added' | 'busy' | 'stale'

const panelsNow = (): PanelObject[] =>
  useDocumentStore.getState().doc.objects.filter((o): o is PanelObject => o.type === 'panel')

export async function addSubLabelsWhenReady(): Promise<SubLabelOutcome> {
  if (useSubLabelStore.getState().busy) return 'busy'
  finishActiveGesture()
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
    // 等待期间切了文档 / 画布 / 项目：放弃
    if (!sameContext(ctx)) return 'stale'
  }
  addSubLabels()
  return 'added'
}
