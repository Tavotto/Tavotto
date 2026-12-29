import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { GAP, arrange } from './arrange'
import { CandidateCell } from './CandidateCell'
import { CandidateZoom } from './CandidateZoom'
import type { LayoutCandidate } from './types'

export interface CandidateAreaProps {
  /** 推荐版在第一个；`null` = 清单还没回来（整块占位）。失败的候选不在清单里 */
  candidates: LayoutCandidate[] | null
  /** 手上这批是改选项之前的结果：淡出、不可点 */
  stale: boolean
  selected: string | null
  onSelect: (id: string) => void
  zoom: boolean
  onZoom: (v: boolean) => void
  onApply: (id: string) => void
}

function useSize() {
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  useLayoutEffect(() => {
    // 量内容框：offset 不受开场缩放动画影响
    const read = () => setSize({ w: ref.current!.offsetWidth, h: ref.current!.offsetHeight })
    read()
    const ro = new ResizeObserver(read)
    ro.observe(ref.current!)
    return () => ro.disconnect()
  }, [])
  return [ref, size] as const
}

const chunk = <T,>(list: T[], n: number) => Array.from({ length: Math.ceil(list.length / n) }, (_, i) => list.slice(i * n, i * n + n))

export function CandidateArea(p: CandidateAreaProps) {
  const { t } = useTranslation('workspace')
  const [ref, { w, h }] = useSize()
  const list = p.candidates ?? []
  const index = Math.max(0, list.findIndex((c) => c.id === p.selected))
  const current = list[index]
  const zoomed = p.zoom && !p.stale && current?.preview != null

  // 焦点：结果到了、大图退回时落到选中的那一张；正在右栏里改选项的焦点不抢
  const has = list.length > 0
  useEffect(() => {
    if (!has || zoomed) return
    const root = ref.current
    const active = document.activeElement
    const idle = !active || active === document.body || active.contains(root) || root?.contains(active)
    if (idle) root?.querySelector<HTMLElement>('[data-layout-candidate][tabindex="0"]')?.focus({ preventScroll: true })
  }, [has, zoomed, ref])

  const rove = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0
    if (!step) return
    e.preventDefault()
    const next = list[(index + step + list.length) % list.length]
    p.onSelect(next.id)
    Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[data-layout-candidate]'))
      .find((el) => el.dataset.layoutCandidate === next.id)
      ?.focus()
  }

  let body: ReactNode = null
  if (p.candidates === null)
    body = (
      <div data-layout-skeletons aria-hidden className="grid h-full grid-cols-2 grid-rows-2" style={{ gap: GAP, padding: GAP }}>
        {[0, 1, 2, 3].map((i) => (
          <span key={i} data-layout-skeleton className="rounded-lg bg-surface-active" />
        ))}
      </div>
    )
  else if (!w || !has) body = null
  else if (zoomed) body = <CandidateZoom candidate={current} w={w} h={h} onBack={() => p.onZoom(false)} />
  else {
    const layout = arrange(list.map((c) => c.page), w, h)
    const cell = (c: LayoutCandidate) => (
      <CandidateCell
        key={c.id}
        candidate={c}
        box={layout.cells[list.indexOf(c)]}
        checked={c === current}
        onSelect={() => p.onSelect(c.id)}
        onZoom={() => p.onZoom(true)}
        onApply={() => p.onApply(c.id)}
      />
    )
    const group = { role: 'group', 'aria-label': t('canvasTools.quickLayout'), onKeyDown: rove } as const
    body =
      layout.kind === 'lead' ? (
        <div {...group} data-arrange="lead" className="flex min-h-full items-center justify-center" style={{ gap: GAP, padding: GAP }}>
          {cell(list[0])}
          <div className="flex flex-col" style={{ gap: GAP }}>
            {list.slice(1).map(cell)}
          </div>
        </div>
      ) : (
        <div {...group} data-arrange="grid" className="flex min-h-full flex-col justify-center" style={{ gap: GAP, padding: GAP }}>
          {chunk(list, layout.cols).map((row, r) => (
            <div key={r} className="flex justify-center" style={{ gap: GAP }}>
              {row.map(cell)}
            </div>
          ))}
        </div>
      )
  }
  return (
    <div
      ref={ref}
      data-layout-candidates
      aria-busy={p.candidates === null || p.stale || undefined}
      inert={p.stale}
      className={cn('min-h-0 min-w-0 flex-1 overflow-y-auto bg-surface transition-opacity duration-fast', p.stale && 'opacity-40')}
    >
      {body}
    </div>
  )
}
