import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type PointerEvent, type RefObject } from 'react'
import { hintDismissTimer } from '@/lib/onboarding/hints'
import { adoptedDismissTimer } from '@/store/envStore'
import { autofillDismissTimer } from '@/store/scriptInputStore'
import { statusDismissTimer } from '@/store/uiStore'

/**
 * 通知轨的折叠：两条以上时叠成一叠，只有最前面那条完整可读，后面的各露一道边、轻微模糊；指针移上去或键盘焦点
 * 落进来就向上展开成一列，离开再收拢。只动 `translate` / `scale`（不碰布局，也不与进退场动画的 `transform` 打架）。
 */

/** 收拢时后面每一条露出的高度（px） */
export const STACK_PEEK = 8
/** 展开后两条之间的缝（px） */
export const STACK_GAP = 6
/** 指针越过两条之间的缝不算离开 */
const LEAVE_MS = 160

/**
 * 谁在最前面：到时自己走的提示 > 引擎退出（「重新启动」是那时唯一能做的事） > 错误 > 其余；同一档里后来的在前。
 * 错误不能被一条不会自己走的提示一直压在后面，所以比它们高一档；普通提示走了，错误自己回到最前。
 */
export function stackOrder(arrival: number, kind: { passing?: boolean; urgent?: boolean; error?: boolean }): number {
  return arrival + (kind.passing ? 3_000_000 : kind.urgent ? 2_000_000 : kind.error ? 1_000_000 : 0)
}

export interface StackPlace {
  y: number
  sx: number
  sy: number
}

/** 纯函数：每条的尺寸（最前面的排第一）→ 各自相对底边的位移与缩放（缩放以底边中点为原点）。 */
export function stackPlaces(sizes: { w: number; h: number }[], expanded: boolean): StackPlace[] {
  let above = 0
  return sizes.map(({ w, h }, depth) => {
    if (expanded) {
      const y = -above
      above += h + STACK_GAP
      return { y, sx: 1, sy: 1 }
    }
    if (depth === 0) return { y: 0, sx: 1, sy: 1 }
    const front = sizes[0]
    const s = 1 - 0.05 * depth
    // 后面那条比前面宽时收到比前面略窄，两侧不露出半截文字
    const sx = w > 0 ? Math.min(s, (front.w * s) / w) : s
    return { y: -(front.h + STACK_PEEK * depth - h * s), sx, sy: s }
  })
}

const TIMERS = [statusDismissTimer, hintDismissTimer, adoptedDismissTimer, autofillDismissTimer]

/** `under`：对话框开着时留在遮罩下面的那条画布轨。上面的一叠搬走了，它要自己重排，否则还按「垫在后面」淡着内容，只剩一枚空壳 */
export function useToastStack(rail: RefObject<HTMLElement | null>, under?: RefObject<HTMLElement | null>) {
  const [expanded, setExpanded] = useState(false)
  const inside = useRef(false)
  const leaving = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  const place = useCallback(() => {
    const arrange = (box: HTMLElement | null | undefined, expanded: boolean) => {
    const open = [...(box?.querySelectorAll<HTMLElement>('[data-toast-layout][data-state="open"]') ?? [])].sort(
      (a, b) => Number(b.style.order) - Number(a.style.order),
    )
    const places = stackPlaces(open.map((el) => ({ w: el.offsetWidth, h: el.offsetHeight })), expanded)
    open.forEach((el, depth) => {
      const { y, sx, sy } = places[depth]
      el.style.translate = `0 ${y}px`
      el.style.scale = `${sx} ${sy}`
      el.style.setProperty('--stack-depth', String(depth))
      el.style.zIndex = String(open.length - depth)
      el.dataset.stack = expanded || depth === 0 ? 'front' : 'back'
    })
    return open.length
    }
    arrange(under?.current, false)
    return arrange(rail.current, expanded)
  }, [rail, under, expanded])

  // 每次渲染后重排：条数、文案、先后都可能变了
  useLayoutEffect(() => {
    if (place() < 2 && expanded) setExpanded(false)
  })
  useEffect(() => {
    window.addEventListener('resize', place)
    return () => window.removeEventListener('resize', place)
  }, [place])
  useEffect(() => () => clearTimeout(leaving.current), [])

  // 展开着读的时候，这一叠里谁都不走表
  useEffect(() => {
    if (!expanded) return
    TIMERS.forEach((timer) => timer.hold('stack'))
    return () => TIMERS.forEach((timer) => timer.release('stack'))
  }, [expanded])

  useEffect(() => {
    if (!expanded) return
    const away = (e: Event) => {
      if (!rail.current?.contains(e.target as Node)) setExpanded(false)
    }
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [expanded, rail])

  const enter = () => {
    clearTimeout(leaving.current)
    setExpanded(true)
  }
  const settle = () => {
    clearTimeout(leaving.current)
    leaving.current = setTimeout(() => {
      const el = document.activeElement
      if (!inside.current && !(el && rail.current?.contains(el) && el.matches(':focus-visible'))) setExpanded(false)
    }, LEAVE_MS)
  }

  return {
    expanded,
    stackProps: {
      onPointerEnter: () => {
        inside.current = true
        enter()
      },
      onPointerLeave: (e: PointerEvent<HTMLElement>) => {
        inside.current = false
        // 触屏抬手也会报离开：留着，点到别处才收
        if (e.pointerType !== 'touch') settle()
      },
      onFocus: (e: FocusEvent<HTMLElement>) => {
        if (e.target.matches(':focus-visible')) enter()
      },
      onBlur: settle,
    },
  }
}
