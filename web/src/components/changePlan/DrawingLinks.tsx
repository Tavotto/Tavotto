/**
 * 从零画的整张图，以及画完后一句话改过的：「谁作用于谁」逐条核对（ADR 0223 修订 2026-12-24）。卡片那句话后面一个链接，点开是清单；
 * 指到哪一条，缩略图上就框出它的箭头。清单与疑点都来自后端（`svgdraw.shown_links`），这里只翻译。
 */
import { useRef, useState } from 'react'
import { t as translate } from '@/i18n'
import type { DrawingLink } from '@/lib/api'
import type { PlanEntry } from '@/store/changePlanStore'
import { cn } from '@/lib/utils'
import { ICON_SIZE, IconSlot } from '../ui/Icon'
import { TriangleAlert } from '../ui/icons'
import { Popover } from '../ui/Popover'
import { scrollFadeStyle, useScrollFade } from '../ui/scrollFade'
import { SUBTLE_LINK_CLASS } from '../ui/subtleLink'

const dt = (k: string) => translate(`draw.links.${k}` as 'draw.links.open', { ns: 'ai' })

export const drawingLinks = (e: Pick<PlanEntry, 'vector'>): DrawingLink[] => e.vector?.result?.links ?? []

interface ListProps {
  links: DrawingLink[]
  active: number | null
  onActive: (n: number | null) => void
}

export function DrawingLinks({ links, active, onActive }: ListProps) {
  const [open, setOpen] = useState(false)
  const link = useRef<HTMLButtonElement>(null)
  // 贴着整张卡的左边开，不盖住缩略图：框出的箭头要看得见
  const [gap, setGap] = useState(8)
  return (
    <Popover
      open={open}
      onOpenChange={(v) => {
        const at = link.current
        const card = at?.closest('[data-change-plan-card]')
        if (v && at && card) setGap(at.getBoundingClientRect().left - card.getBoundingClientRect().left + 8)
        setOpen(v)
        if (!v) onActive(null)
      }}
      side="left"
      align="center"
      offset={gap}
      width={320}
      ariaLabel={dt('title')}
      trigger={
        <button ref={link} type="button" className={SUBTLE_LINK_CLASS} data-drawing-links-open>
          {dt('open')}
          {links.some((k) => k.issue) && <TriangleAlert size={ICON_SIZE.xs} className="ml-1 inline-block align-[-0.1em] text-warn" data-drawing-links-issue />}
        </button>
      }
    >
      <p className="type-meta px-2 pb-1 pt-1.5">{dt('title')}</p>
      <LinkList links={links} active={active} onActive={onActive} />
    </Popover>
  )
}

const meanings = {
  '→': 'directed',
  '↔': 'bidirectional',
  '⇌': 'reversible',
  '⊣': 'inhibition',
  '—': 'association',
} as const

function RelationSymbol({ symbol: provided }: Pick<DrawingLink, 'symbol'>) {
  const symbol = provided ?? '→'
  return (
    <span role="img" className="text-ink" aria-label={dt(`symbol.${meanings[symbol]}`)} data-drawing-link-symbol={symbol}>
      {symbol}
    </span>
  )
}

function LinkList({ links, active, onActive }: ListProps) {
  const ref = useRef<HTMLUListElement>(null)
  const { fade } = useScrollFade(ref, 'y')
  return (
    <ul ref={ref} style={scrollFadeStyle(fade, 'y')} className="flex max-h-[60vh] flex-col overflow-y-auto" onPointerLeave={() => onActive(null)} data-drawing-links>
      {links.map((k) => (
        <li
          key={k.n}
          tabIndex={0}
          onPointerEnter={() => onActive(k.n)}
          onFocus={() => onActive(k.n)}
          className={cn('flex items-start gap-2 rounded-md px-2 py-1.5 outline-none transition-colors duration-fast focus-visible:focus-ring-inset', active === k.n && 'bg-selected')}
          data-drawing-link={k.n}
          data-issue={k.issue ?? undefined}
        >
          <span className="flex min-w-0 flex-1 flex-col gap-0.5 wrap-anywhere">
            <span className="text-sm text-ink">
              {k.from || dt('outside')} <RelationSymbol symbol={k.symbol} /> {k.to || dt('outside')}
            </span>
            {k.what && <span className="type-meta text-pretty">{k.what}</span>}
            {k.issue && (
              <span className="type-meta flex items-start gap-1 text-warn">
                <IconSlot>
                  <TriangleAlert size={ICON_SIZE.xs} />
                </IconSlot>
                {dt(`issue.${k.issue}`)}
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  )
}

/** 缩略图上的框：图在框里等宽、上下留纸（`MAX_THUMB_ASPECT`），所以按图自己的比例居中再摆 */
export function DrawingLinkMarks({ link, view }: { link: DrawingLink | undefined; view: { x: number; y: number; w: number; h: number } | undefined }) {
  if (!link || !view) return null
  const pct = (v: number, of: number) => `${(v / of) * 100}%`
  return (
    <span aria-hidden className="pointer-events-none absolute inset-x-0 top-1/2 -translate-y-1/2" style={{ aspectRatio: view.w / view.h }}>
      {link.boxes.map(([x, y, w, h], i) => (
        <span
          key={i}
          data-drawing-link-mark={link.n}
          className="absolute"
          style={{ left: pct(x - view.x, view.w), top: pct(y - view.y, view.h), width: pct(w, view.w), height: pct(h, view.h) }}
        >
          <span className="absolute -inset-1 rounded-xs bg-sel/10 inset-ring-2 inset-ring-sel" />
        </span>
      ))}
    </span>
  )
}
