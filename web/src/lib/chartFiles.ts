import { useMemo } from 'react'
import { useDocumentStore } from '@/store/documentStore'
import type { CanvasObject } from '@/types/document'

type Docs = Pick<ReturnType<typeof useDocumentStore.getState>, 'doc' | 'canvases' | 'activeCanvasId'>

/**
 * 这份排版里已经作为计算图表（Origin 图页等）打开的素材文件。它们没有源脚本，后端的接入状态是 `layout_only`，
 * 但图内元素改得动——顶栏胶囊与素材卡不该再说「仅可排版」。
 */
export function chartFileIds(s: Docs): string[] {
  const ids = new Set<string>()
  const add = (objects: readonly CanvasObject[]) => {
    for (const o of objects) if (o.type === 'panel' && o.chart) ids.add(o.fileId)
  }
  add(s.doc.objects)
  // 当前画布以 `doc` 为准，`canvases` 里那份可能还没同步
  for (const c of s.canvases) if (c.id !== s.activeCanvasId) add(c.objects)
  return [...ids].sort()
}

export function useChartFileIds(): ReadonlySet<string> {
  const key = useDocumentStore((s) => JSON.stringify(chartFileIds(s)))
  return useMemo(() => new Set(JSON.parse(key) as string[]), [key])
}
