import type { FigureDocument } from '@/types/document'
import { revealObject } from '@/lib/issueFocus'
import { cn } from '@/lib/utils'
import { figureName, outcomeText, type BrushMark } from '@/store/brushStore'
import { useDocumentStore } from '@/store/documentStore'
import { ICON_SIZE } from '../ui/Icon'
import { Check, TriangleAlert } from '../ui/icons'
import { Spinner } from '../ui/Spinner'
import { Tip } from '../ui/Tooltip'

/** 小于这个边长（px）的图放不下图标，只用底色与描边区分 */
const ICON_FITS = 14
/** 小纸四边的留白（px）：贴着页边的图不压到纸边 */
const EDGE = 4
const LOOK: Record<BrushMark['state'], string> = {
  wait: 'border-border',
  busy: 'border-border-strong text-ink',
  read: 'border-transparent bg-surface-active',
  done: 'border-transparent bg-surface-active text-ink',
  same: 'border-transparent bg-surface-hover text-ink-faint',
  look: 'border-dashed border-warn text-warn',
}

/**
 * 批量套用的缩略版面（ADR 0250 §七）：每块画布画成一页小纸，图在自己的位置上。读到哪张、套好哪张、哪张要看一眼
 * 都画在图上；每张图的细节只在悬停时出现，点一下定位到它。
 */
export function BrushMap({ marks, documentId }: { marks: BrushMark[]; documentId: string | null }) {
  const { canvases, activeCanvasId, doc, documentId: here } = useDocumentStore()
  if (here !== documentId) return null
  const pages = canvases
    .map((c) => ({ id: c.id, page: c.id === activeCanvasId ? doc : (c as Pick<FigureDocument, 'page' | 'objects'>) }))
    .filter((c) => marks.some((m) => m.canvas === c.id))
  // 一行排 2、3 或 4 页，右侧留出「取消」的位置，结束时版面不跳
  const width = pages.length <= 2 ? 120 : pages.length <= 6 ? 76 : 56
  return (
    <div className="flex max-h-60 flex-wrap items-start gap-2 overflow-y-auto p-px" data-brush-map>
      {pages.map(({ id, page: { page, objects } }) => {
        const figures = marks.flatMap((m) => {
          const o = m.canvas === id ? objects.find((x) => x.id === m.id) : undefined
          return o?.type === 'panel' ? [{ m, o }] : []
        })
        // 图可以摆到页面外：把它们也框进来
        const x0 = Math.min(0, ...figures.map(({ o }) => o.x))
        const y0 = Math.min(0, ...figures.map(({ o }) => o.y))
        const w = Math.max(page.w, ...figures.map(({ o }) => o.x + o.w)) - x0
        const h = Math.max(page.h, ...figures.map(({ o }) => o.y + o.h)) - y0
        const k = Math.min((width - 2 * EDGE) / w, (width * 1.5) / h)
        return (
          <div key={id} className="relative shrink-0 rounded-sm border border-border bg-surface" style={{ width: w * k + 2 * EDGE, height: h * k + 2 * EDGE }} data-brush-page={id}>
            {figures.map(({ m, o }) => {
              const name = figureName(o)
              const text = m.result ? outcomeText(m.result) : name
              const Icon = m.state === 'look' ? TriangleAlert : m.state === 'done' || m.state === 'same' ? Check : null
              return (
                <Tip key={o.id} label={text} align="start">
                  <button
                    type="button"
                    aria-label={text}
                    data-brush-mark={m.state}
                    className={cn('absolute flex items-center justify-center rounded-xs border transition-colors', LOOK[m.state])}
                    style={{ left: (o.x - x0) * k + EDGE, top: (o.y - y0) * k + EDGE, width: Math.max(4, o.w * k - 3), height: Math.max(4, o.h * k - 3) }}
                    onClick={() => void revealObject({ documentId: documentId ?? undefined, canvasId: id, objectId: o.id, gid: null })}
                  >
                    {Math.min(o.w, o.h) * k >= ICON_FITS && (m.state === 'busy' ? <Spinner size={ICON_SIZE.xs} /> : Icon && <Icon size={ICON_SIZE.xs} aria-hidden />)}
                  </button>
                </Tip>
              )
            })}
          </div>
        )
      })}
    </div>
  )
}
