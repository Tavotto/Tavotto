import { useEffect } from 'react'
import { chartSourceStyles } from '@/lib/chartApi'
import { setSourceOverrides, sourceOverridesOf } from '@/lib/overrideCounts'
import { currentProjectId } from '@/lib/session'
import { applyDerivedUpdate, useDocumentStore } from '@/store/documentStore'
import type { PanelObject, PanelOverride } from '@/types/document'

/** 问过的请求与结果：同一张旧排版重新打开时直接用上次的回答，不再请求 */
const asked = new Map<string, Promise<PanelOverride[] | null>>()
/** 没取到（断网、后端重启）的时刻：隔这么久才再问，拖动时连续的文档变动不会连发请求 */
const failedAt = new Map<string, number>()
export const BACKFILL_RETRY_MS = 30_000

/**
 * 给没有来源样式的旧 Origin 面板补来源样式。读的是面板引用的冻结输入（导入时那一份），
 * 拿不到就保持现状。由文件内容反推、不是用户的修改：走 `applyDerivedUpdate`，不进历史，也不把排版标成「未保存」。
 */
export function backfillSourceStyles(panel: PanelObject): void {
  const { chart, chartSource } = panel
  if (sourceOverridesOf(panel) || !panel.originProject || !chart || !chartSource) return
  const pj = currentProjectId()
  const key = JSON.stringify([pj, panel.fileId, chartSource.bytesSha256, chart])
  if (Date.now() - (failedAt.get(key) ?? -Infinity) < BACKFILL_RETRY_MS) return
  let styles = asked.get(key)
  if (!styles) asked.set(key, (styles = chartSourceStyles(panel.fileId, chart, chartSource)))
  void styles.then(
    (overrides) => {
      if (!overrides || currentProjectId() !== pj) return
      const { doc } = useDocumentStore.getState()
      const target = doc.objects.find((o) => o.id === panel.id)
      if (target?.type !== 'panel' || sourceOverridesOf(target) || target.fileId !== panel.fileId ||
        target.chartSource?.bytesSha256 !== chartSource.bytesSha256) return
      const filled = { ...target }
      setSourceOverrides(filled, structuredClone(overrides))
      applyDerivedUpdate({ doc: { ...doc, objects: doc.objects.map((o) => (o === target ? filled : o)) } })
    },
    // 不记成「没有」，也不提示：过了间隔，下一次文档变动（或下次打开）再问
    () => {
      asked.delete(key)
      failedAt.set(key, Date.now())
    },
  )
}

export function useSourceStyleBackfill(): void {
  const objects = useDocumentStore((s) => s.doc.objects)
  useEffect(() => {
    for (const o of objects) if (o.type === 'panel') backfillSourceStyles(o)
  }, [objects])
}
