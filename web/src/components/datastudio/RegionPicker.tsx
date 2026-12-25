import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import type { AiDataGridRow } from '@/lib/api'
import type { TableRef } from '@/lib/dataFigure'
import { boxBetween, boxOfRegion, columnLetter, regionOf } from '@/lib/sheetRegion'
import { cn } from '@/lib/utils'
import { useDataFigureStore } from '@/store/dataFigureStore'

const ROW_H = 28
const HEAD_H = 24
const NUM_W = 44
const MIN_COL_W = 80
/** 可见范围上下各多画几行，滚动时不露白 */
const OVERSCAN = 10
/** 拖到离边缘这么近就开始自动滚动 */
const EDGE = 28

type Cell = { r: number; c: number }
const isNumber = (v: string) => v.trim() !== '' && Number.isFinite(Number(v))
/** 一段文字大约多宽（中日韩字按全宽算）：只用来决定要不要像表格软件那样伸进右边的空格子 */
const roughWidth = (v: string) => [...v].reduce((n, ch) => n + (ch.charCodeAt(0) > 0x2e7f ? 14 : 7.5), 16)

/**
 * 工作表认不出表头、也没有可挑的块（ADR 0247 修订 2026-12-25）：把整张表原样显示出来，用户拖动框住要画的一块（含列名），再按那一块照常出备选。
 * 框选的第一行就是列名，加粗显示。只画可见的行；行号、列号与工作表里的一致。表里的文字是不可信输入，只显示。
 */
export function RegionPicker({ sheet, grid }: { sheet: TableRef; grid: AiDataGridRow[] }) {
  const { t } = useTranslation('ai')
  const leadId = useId()
  // 带着 region 回到这里 = 上一次框选的那一块读不成：框还留着，换一句提示
  const failed = sheet.region ?? null
  const start = useMemo(() => boxOfRegion(failed), [failed])
  const [anchor, setAnchor] = useState<Cell | null>(start && { r: start.r0, c: start.c0 })
  const [focus, setFocus] = useState<Cell | null>(start && { r: start.r1, c: start.c1 })
  const scroller = useRef<HTMLDivElement>(null)
  const drag = useRef<{ x: number; y: number; raf: number } | null>(null)
  const [view, setView] = useState({ top: 0, height: 0, width: 0 })

  const byLine = useMemo(() => new Map(grid.map((g) => [g.line, g.cells])), [grid])
  const rows = grid[grid.length - 1]?.line ?? 0
  const cols = useMemo(() => grid.reduce((n, g) => Math.max(n, g.cells.length), 1), [grid])
  const colW = Math.max(MIN_COL_W, (view.width - NUM_W) / cols)

  const measure = useCallback(() => {
    const el = scroller.current
    if (el) setView({ top: el.scrollTop, height: el.clientHeight, width: el.clientWidth })
  }, [])
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    if (start) el.scrollTop = Math.max(0, (start.r0 - 3) * ROW_H)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [measure, start])
  useEffect(() => () => cancelAnimationFrame(drag.current?.raf ?? 0), [])

  const box = anchor && focus ? boxBetween(anchor, focus) : null
  const region = box ? regionOf(box) : null
  const ready = box != null && box.r1 > box.r0 && region !== failed
  const showFailed = failed != null && region === failed
  const draw = () => {
    if (ready && region) useDataFigureStore.getState().select({ path: sheet.path, sheet: sheet.sheet, region })
  }

  const cellAt = (x: number, y: number): Cell => {
    const el = scroller.current!
    const b = el.getBoundingClientRect()
    const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
    return {
      r: clamp(Math.floor((y - b.top + el.scrollTop - HEAD_H) / ROW_H) + 1, 1, rows),
      c: clamp(Math.floor((x - b.left + el.scrollLeft - NUM_W) / colW), 0, cols - 1),
    }
  }
  /** 拖到边缘外 / 边缘附近：每帧滚一点，框跟着长 */
  const tick = () => {
    const d = drag.current
    const el = scroller.current
    if (!d || !el) return
    const b = el.getBoundingClientRect()
    const push = (v: number, lo: number, hi: number) => (v < lo ? v - lo : v > hi ? v - hi : 0)
    const dy = push(d.y, b.top + HEAD_H + EDGE, b.bottom - EDGE)
    const dx = push(d.x, b.left + NUM_W + EDGE, b.right - EDGE)
    if (dx || dy) {
      el.scrollLeft += dx / 3
      el.scrollTop += dy / 3
      setFocus(cellAt(d.x, d.y))
    }
    d.raf = requestAnimationFrame(tick)
  }
  const stopDrag = () => {
    cancelAnimationFrame(drag.current?.raf ?? 0)
    drag.current = null
  }
  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = scroller.current!
    const b = el.getBoundingClientRect()
    // 点在滚动条上不算框选
    if (e.button !== 0 || e.clientX - b.left > el.clientWidth || e.clientY - b.top > el.clientHeight) return
    const at = cellAt(e.clientX, e.clientY)
    if (!(e.shiftKey && anchor)) setAnchor(at)
    setFocus(at)
    e.currentTarget.setPointerCapture?.(e.pointerId)
    stopDrag()
    drag.current = { x: e.clientX, y: e.clientY, raf: requestAnimationFrame(tick) }
  }
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return
    drag.current.x = e.clientX
    drag.current.y = e.clientY
    setFocus(cellAt(e.clientX, e.clientY))
  }
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      draw()
      return
    }
    const step = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key]
    if (!step) return
    e.preventDefault()
    const from = focus ?? { r: (grid[0]?.line ?? 1) - step[0]!, c: -step[1]! }
    const to = { r: Math.min(rows, Math.max(1, from.r + step[0]!)), c: Math.min(cols - 1, Math.max(0, from.c + step[1]!)) }
    if (!e.shiftKey || !anchor) setAnchor(to)
    setFocus(to)
    const el = scroller.current!
    const y = (to.r - 1) * ROW_H
    if (y < el.scrollTop) el.scrollTop = y
    else if (y + ROW_H + HEAD_H > el.scrollTop + el.clientHeight) el.scrollTop = y + ROW_H + HEAD_H - el.clientHeight
    const x = to.c * colW
    if (x < el.scrollLeft) el.scrollLeft = x
    else if (x + colW + NUM_W > el.scrollLeft + el.clientWidth) el.scrollLeft = x + colW + NUM_W - el.clientWidth
  }

  const first = Math.max(1, Math.floor(view.top / ROW_H) + 1 - OVERSCAN)
  const last = Math.min(rows, Math.ceil((view.top + view.height) / ROW_H) + OVERSCAN)
  const head = 'flex shrink-0 items-center justify-center border-b border-r border-border bg-surface-2'
  return (
    <div data-region-picker className="flex h-full min-h-0 flex-col gap-3.5">
      <div className="flex min-h-8 items-center gap-4">
        <p id={leadId} data-region-lead={showFailed ? 'failed' : 'pick'} className="min-w-0 flex-1 text-base text-ink" role="status">
          {t(showFailed ? 'dataFigureV2.region.failed' : 'dataFigureV2.region.lead')}
        </p>
        {box && box.r1 > box.r0 && (
          <span className="shrink-0 text-sm text-ink-3 tabular-nums">{t('dataFigureV2.list.fileMeta', { rows: box.r1 - box.r0, columns: box.c1 - box.c0 + 1 })}</span>
        )}
        <Button variant="primary" size="lg" className="shrink-0" data-studio-primary data-region-draw aria-describedby={ready ? undefined : leadId} disabled={!ready} onClick={draw}>
          {t('dataFigureV2.region.draw')}
        </Button>
      </div>
      <div
        ref={scroller}
        role="grid"
        tabIndex={0}
        aria-label={t('dataFigureV2.region.lead')}
        aria-multiselectable
        aria-rowcount={rows}
        aria-colcount={cols}
        data-region={region ?? undefined}
        onScroll={measure}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={stopDrag}
        onPointerCancel={stopDrag}
        onKeyDown={onKeyDown}
        className="relative min-h-0 flex-1 cursor-cell touch-none select-none overflow-auto text-sm text-ink tabular-nums outline-none focus-visible:focus-ring"
      >
        <div className="relative" style={{ width: NUM_W + cols * colW, height: HEAD_H + rows * ROW_H }}>
          <div role="row" className="sticky top-0 z-sticky flex border-t border-border text-xs" style={{ height: HEAD_H }}>
            <span className={cn(head, 'sticky left-0 border-l')} style={{ width: NUM_W }} />
            {Array.from({ length: cols }, (_, c) => (
              <span key={c} role="columnheader" className={cn(head, box && c >= box.c0 && c <= box.c1 ? 'text-ink' : 'text-ink-3')} style={{ width: colW }}>
                {columnLetter(c)}
              </span>
            ))}
          </div>
          {/* 自成一层：行号压住格子与选框，但不压上面的列号 */}
          <div className="isolate">
          {Array.from({ length: Math.max(0, last - first + 1) }, (_, i) => first + i).map((r) => {
            const cells = byLine.get(r) ?? []
            const inRow = box != null && r >= box.r0 && r <= box.r1
            let spill = 0 // 左边那格的长文字还要占几格
            return (
              <div key={r} role="row" aria-rowindex={r} className="absolute left-0 flex" style={{ top: HEAD_H + (r - 1) * ROW_H, height: ROW_H }}>
                <span role="rowheader" className={cn(head, 'sticky left-0 z-sticky border-l text-xs', inRow ? 'text-ink' : 'text-ink-3')} style={{ width: NUM_W }}>
                  {r}
                </span>
                {Array.from({ length: cols }, (_, c) => {
                  const v = cells[c] ?? ''
                  const num = isNumber(v)
                  if (spill > 0) spill -= 1
                  if (v && !num) {
                    const want = Math.ceil(roughWidth(v) / colW) - 1
                    let free = 0
                    while (free < want && c + free + 1 < cols && !cells[c + free + 1]) free += 1
                    spill = free
                  }
                  const on = inRow && c >= box!.c0 && c <= box!.c1
                  return (
                    <span
                      key={c}
                      role="gridcell"
                      aria-selected={on}
                      className={cn(
                        'relative flex shrink-0 items-center border-b border-r border-border px-2',
                        num ? 'justify-end' : 'justify-start',
                        spill > 0 && 'border-r-transparent',
                        on && 'bg-accent/6',
                        on && r === box!.r0 && 'font-medium',
                      )}
                      style={{ width: colW }}
                    >
                      <span
                        data-literal
                        title={roughWidth(v) > colW * (1 + spill) ? v : undefined}
                        className="pointer-events-none truncate whitespace-pre"
                        style={v && spill > 0 ? { position: 'absolute', left: 8, width: colW * (1 + spill) - 16 } : undefined}
                      >
                        {v}
                      </span>
                    </span>
                  )
                })}
              </div>
            )
          })}
          {box && (
            <div
              aria-hidden
              className="pointer-events-none absolute rounded-xs border-[1.5px] border-accent"
              style={{ left: NUM_W + box.c0 * colW - 1, top: HEAD_H + (box.r0 - 1) * ROW_H - 1, width: (box.c1 - box.c0 + 1) * colW + 1, height: (box.r1 - box.r0 + 1) * ROW_H + 1 }}
            />
          )}
          </div>
        </div>
      </div>
    </div>
  )
}
