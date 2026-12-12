import { useEffect, useState, type RefObject } from 'react'

/**
 * 底部通知轨与准备引导卡 / 角标（`PreparationCard`，同一列的右下角，`data-prep-card` / `data-prep-pill`）不叠
 * （QA 1207 P2-1：通知居中、横向铺开，长一点就钻到右下角那枚「待确认包名」角标底下去）。
 *
 * 通知轨是整列居中；准备卡在右下。卡在场时轨的右边界收到卡的左边；收完剩下的宽度放不下一条通知（窄窗口）就改为整条抬到卡的上方——
 * 宁可让一让，也不让通知上的按钮被盖住点不到。盒都是窗口坐标，量真实的盒，不估。
 */
export type RailClearance = { right: number } | { bottom: number } | null

export interface Box {
  left: number
  top: number
  right: number
  bottom: number
}

/** 通知轨至少要留给通知的宽度（px）：再窄就换成抬到卡上方 */
export const RAIL_MIN_WIDTH_PX = 280
const GAP_PX = 8

/** 纯函数：列的盒 + 准备卡的盒（没有 = null）→ 轨要让的那一边。 */
export function railClearance(column: Box, prep: Box | null, railHeight = 0): RailClearance {
  if (!prep) return null
  // 卡不在这一列里 / 没有占到右下角：不用让
  if (prep.right <= column.left || prep.left >= column.right) return null
  const sideWidth = prep.left - GAP_PX - column.left
  const toRight = { right: Math.round(column.right - prep.left + GAP_PX) }
  if (sideWidth >= RAIL_MIN_WIDTH_PX) return toRight
  // 抬到卡上方之前先量上方放不放得下整条轨：卡展开后几乎占满列高时，抬上去会被列的 overflow 裁到看不见
  // （Codex #2664）——放不下就退回「收右边界」（窄一点的通知也比看不见好），连这点宽度都没有才不让
  if (prep.top - GAP_PX - column.top >= railHeight) {
    return { bottom: Math.round(column.bottom - prep.top + GAP_PX) }
  }
  return sideWidth > 0 ? toRight : null
}

const union = (rects: DOMRect[]): Box | null => {
  const r = rects.filter((b) => b.width > 0 && b.height > 0)
  if (r.length === 0) return null
  return {
    left: Math.min(...r.map((b) => b.left)),
    top: Math.min(...r.map((b) => b.top)),
    right: Math.max(...r.map((b) => b.right)),
    bottom: Math.max(...r.map((b) => b.bottom)),
  }
}

/** 观察准备卡 / 角标的出现、消失与尺寸，算出通知轨此刻要让的那一边。`active` 为 false（轨在模态层里）时不观察。 */
export function useRailClearance(active: boolean, rail: RefObject<HTMLElement | null>): RailClearance {
  const [clearance, setClearance] = useState<RailClearance>(null)
  useEffect(() => {
    if (!active || typeof document === 'undefined') {
      setClearance(null)
      return
    }
    const observed = new Set<Element>()
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => measure())
    const watch = (el: Element | null | undefined) => {
      if (el && !observed.has(el)) {
        observed.add(el)
        ro?.observe(el)
      }
    }
    function measure() {
      const column = (rail.current?.offsetParent ?? null) as HTMLElement | null
      const preps = Array.from(document.querySelectorAll('[data-prep-card], [data-prep-pill]'))
      preps.forEach(watch)
      watch(column)
      const colRect = column?.getBoundingClientRect()
      const next = colRect
        ? railClearance(
            colRect,
            union(preps.map((el) => el.getBoundingClientRect())),
            rail.current?.getBoundingClientRect().height ?? 0,
          )
        : null
      setClearance((cur) => (JSON.stringify(cur) === JSON.stringify(next) ? cur : next))
    }
    measure()
    const mo = new MutationObserver(measure)
    mo.observe(document.body, { childList: true, subtree: true })
    window.addEventListener('resize', measure)
    return () => {
      mo.disconnect()
      ro?.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [active, rail])
  return clearance
}
