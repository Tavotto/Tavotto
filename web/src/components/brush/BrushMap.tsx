import { useState } from 'react'
import { revealObject } from '@/lib/issueFocus'
import { cn } from '@/lib/utils'
import { figureName, outcomeText, type BrushMark } from '@/store/brushStore'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { Card } from '../ui/Card'
import { ICON_SIZE } from '../ui/Icon'
import { Check, TriangleAlert } from '../ui/icons'
import { Spinner } from '../ui/Spinner'
import { Tip } from '../ui/Tooltip'

/** 小于这个边长（px）的图放不下图标，只用底色与描边区分 */
const ICON_FITS = 14
/** 小纸四边的留白（px） */
const EDGE = 10
const LOOK: Record<BrushMark['state'], string> = {
  wait: 'border-border',
  busy: 'border-border-strong text-ink',
  read: 'border-transparent bg-surface-active',
  done: 'border-transparent bg-surface-active text-ink',
  same: 'border-transparent bg-surface-hover text-ink-faint',
  look: 'border-dashed border-warn text-warn',
}

/** 收起时是一条分段的细线，一张图一段 */
const LINE: Record<BrushMark['state'], string> = {
  wait: 'bg-surface-active',
  busy: 'bg-ink',
  read: 'bg-ink-faint',
  done: 'bg-ink-2',
  same: 'bg-ink-faint',
  look: 'bg-warn',
}

/**
 * 批量套用的缩略版面（ADR 0250 §七）：每块画布画成一页小纸，图在自己的位置上。读到哪张、套好哪张、哪张要看一眼
 * 都画在图上；每张图的细节只在悬停时出现，点一下定位到它。
 * 平时收成一条分段的细线（一张图一段，画布之间留空），鼠标移上来或点一下才展开。
 */
export function BrushMap({ marks, documentId, label }: { marks: BrushMark[]; documentId: string | null; label: string }) {
  const { canvases, activeCanvasId, doc, documentId: here } = useDocumentStore()
  const [open, setOpen] = useState(false)
  const panelWidth = useUiStore((s) => s.leftWidth)
  if (here !== documentId) return null
  const pages = canvases.flatMap((c) => {
    const objects = c.id === activeCanvasId ? doc.objects : c.objects
    const figures = marks.flatMap((m) => {
      const o = m.canvas === c.id ? objects.find((x) => x.id === m.id) : undefined
      return o?.type === 'panel' ? [{ m, o }] : []
    })
    if (!figures.length) return []
    // 按图占的范围取景，四边留白一样
    const x = Math.min(...figures.map(({ o }) => o.x))
    const y = Math.min(...figures.map(({ o }) => o.y))
    const w = Math.max(...figures.map(({ o }) => o.x + o.w)) - x
    const h = Math.max(...figures.map(({ o }) => o.y + o.h)) - y
    return [{ id: c.id, figures, x, y, w, h }]
  })
  if (!open)
    return (
      <button
        type="button"
        aria-label={label}
        aria-expanded={false}
        data-brush-map="small"
        className="flex h-6 w-full items-center gap-2 rounded-sm outline-none focus-visible:focus-ring"
        onMouseEnter={() => setOpen(true)}
        onClick={() => setOpen(true)}
      >
        {pages.map(({ id, figures }) => (
          <span key={id} className="flex min-w-0 gap-0.5" style={{ flex: figures.length }}>
            {figures.map(({ m, o }) => <span key={o.id} className={cn('h-1 min-w-0 flex-1 rounded-full transition-colors', LINE[m.state])} />)}
          </span>
        ))}
      </button>
    )
  // 各页一样大，铺满整行：左右两边与上方的卡片齐平
  const columns = pages.length <= 2 ? pages.length : pages.length <= 6 ? 3 : 4
  const ratio = Math.max(columns === 1 ? 1.4 : 0.8, Math.min(...pages.map((p) => p.w / p.h)))
  const inner = (panelWidth - 24 - (columns - 1) * 8) / columns - 2 * EDGE
  return (
    <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }} data-brush-map="large" onMouseLeave={() => setOpen(false)}>
      {pages.map(({ id, figures, x, y, w, h }) => {
        const fit = Math.min(1, w / h / ratio)
        const k = (inner * fit) / w
        return (
          <Card key={id} padding="none" className="flex items-center justify-center" style={{ aspectRatio: ratio, padding: EDGE }} data-brush-page={id}>
            <div className="relative" style={{ width: `${fit * 100}%`, aspectRatio: w / h }}>
              {figures.map(({ m, o }) => {
                const text = m.result ? outcomeText(m.result) : figureName(o)
                const Icon = m.state === 'look' ? TriangleAlert : m.state === 'done' || m.state === 'same' ? Check : null
                return (
                  <Tip key={o.id} label={text} align="start">
                    <button
                      type="button"
                      aria-label={text}
                      data-brush-mark={m.state}
                      className={cn('absolute flex items-center justify-center rounded-xs border transition-colors', LOOK[m.state])}
                      style={{ left: `${((o.x - x) / w) * 100}%`, top: `${((o.y - y) / h) * 100}%`, width: `${(o.w / w) * 100}%`, height: `${(o.h / h) * 100}%` }}
                      onClick={() => void revealObject({ documentId: documentId ?? undefined, canvasId: id, objectId: o.id, gid: null })}
                    >
                      {Math.min(o.w, o.h) * k >= ICON_FITS && (m.state === 'busy' ? <Spinner size={ICON_SIZE.xs} /> : Icon && <Icon size={ICON_SIZE.xs} aria-hidden />)}
                    </button>
                  </Tip>
                )
              })}
            </div>
          </Card>
        )
      })}
    </div>
  )
}
