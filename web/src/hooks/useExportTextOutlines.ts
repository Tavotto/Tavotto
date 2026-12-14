import { useEffect, useState } from 'react'
import { useExportPreviewPart } from './useExportPreviewStatus'
import { outlineText } from '@/lib/api'
import { engineTransport } from '@/lib/engineTransport'
import { toExportObjects } from '@/lib/exportPayload'
import type { PreviewOwner } from '@/lib/previewOwner'
import { textFrameInsets } from '@/lib/typography'
import { MM_PER_PT } from '@/lib/units'
import type { CanvasObject, PathObject } from '@/types/document'

type Outlines = Map<CanvasObject, PathObject[]>
type Drawing = { objects: readonly CanvasObject[]; owner: string; paths: Outlines }

// 页签和舞台同时打开，合用这次排字。正文换代后不保留上次的文字或字形。
const pending = new WeakMap<readonly CanvasObject[], { owner: string; task: Promise<Outlines> }>()

function needsLayout(o: CanvasObject) {
  if (o.hidden) return false
  if (o.type === 'pathText') return true
  if (o.type !== 'text') return false
  if (o.sourceFont || o.writingMode === 'vertical') return true
  // TextView 将浏览器测得的总高度写回对象。多行框可能含自动折行，SVG tspan 只认显式换行。
  const line = o.sizePt * MM_PER_PT * (o.lineHeight ?? 1.25)
  const { insetMm } = textFrameInsets(o)
  return line > 0 && Math.round((o.h - 2 * insetMm) / line) > 1
}

async function layout(objects: readonly CanvasObject[], owner: PreviewOwner): Promise<Outlines> {
  const result: Outlines = new Map()
  const labels = objects.filter(needsLayout)
  if (!labels.length) return result
  // 与文字转轮廓同一份导出载荷。坐标和旋转已经在字形里，外层仍按原 z 序与蒙版合成。
  const body = toExportObjects(labels, objects).map(({ clip: _clip, ...text }) => text)
  if (labels.length !== body.length) return result
  // 分批取，避免大页超过 /api/text/outline 的单次上限。失败的对象仍有本地 SVG 排版。
  const batchSize = 200 // app.TEXT_OUTLINE_MAX
  for (let i = 0; i < body.length && owner.still(); i += batchSize) {
    const chunk = body.slice(i, i + batchSize)
    try {
      const res = await outlineText(chunk)
      if (!res.ok || res.results.length !== chunk.length) continue
      res.results.forEach((r, j) => {
        if ('paths' in r) result.set(labels[i + j], r.paths as PathObject[])
      })
    } catch {
      // 断开连接时保留已经排好的批次。
      break
    }
  }
  return result
}

/** 只给完整导出预览排字。列表草图不请求正文，预览也不能更新编辑器里的路径文字微调起点。 */
export function useExportTextOutlines(objects: readonly CanvasObject[], owner: PreviewOwner) {
  const [drawing, setDrawing] = useState<Drawing | null>(null)
  const enabled = owner.still() && !engineTransport()
  useEffect(() => {
    if (!enabled || !owner.still() || !objects.some(needsLayout)) return
    let live = true
    const existing = pending.get(objects)
    const task = existing?.owner === owner.key ? existing.task : layout(objects, owner).catch(() => new Map())
    pending.set(objects, { owner: owner.key, task })
    void task.then(paths => {
      if (pending.get(objects)?.task === task) pending.delete(objects)
      if (live && owner.still()) setDrawing({ objects, owner: owner.key, paths })
    })
    return () => { live = false }
  }, [objects, owner, enabled])
  const paths = enabled && drawing?.objects === objects && drawing.owner === owner.key ? drawing.paths : undefined
  // 本地 SVG 仍可读，但未取到的自动折行 / 竖排字形不能当作完整预览。
  const missing = enabled && objects.some(o => needsLayout(o) && !paths?.has(o))
  useExportPreviewPart(!missing ? null : paths ? 'incomplete' : 'loading')
  return paths
}
