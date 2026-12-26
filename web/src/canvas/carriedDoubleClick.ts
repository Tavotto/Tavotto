/**
 * 第一下点击让版面挪了的双击（issue #3588）。
 *
 * 1280 以下左右栏互斥、未固定的属性栏盖在画布上：第一下点中图内元素，属性栏换掉左栏、画布变宽，
 * 适应模式随即重新取景。指针没动，第二下按到的已经是别处（画布上的另一个元素，或盖上来的属性栏）。
 * 这时第二下仍算给第一下点中的那个元素：按下 / 松开 / click / dblclick 一概不落到现在指针下的东西上，
 * 松手时做第一下那个位置的双击动作。属性栏照旧当场打开，没有任何延迟。
 *
 * 版面没挪（取景没变、指针下仍是舞台）时什么都不做，走浏览器自己的 dblclick。
 */
import { useViewportStore } from '@/store/viewportStore'

/** 两下按下之间的间隔上限（Windows 默认双击时间）与位移上限（屏幕 px） */
export const DOUBLE_PRESS_MS = 500
export const DOUBLE_PRESS_SLOP_PX = 4

interface Press {
  clientX: number
  clientY: number
  timeStamp: number
}

/** 图此刻画在屏幕哪儿、多大：视口原点与平移、缩放 */
const placement = () => {
  const v = useViewportStore.getState()
  return { x: v.originX + v.panX, y: v.originY + v.panY, zoom: v.zoom }
}

const near = (a: Press, b: { clientX: number; clientY: number }) =>
  Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) <= DOUBLE_PRESS_SLOP_PX

/**
 * 在第一下主键按下时调用。返回撤销函数（宿主卸载时调）。
 * `complete` 收到第二下的松手事件，只在版面挪过时调用。
 */
export function armCarriedDoubleClick(first: Press, complete: (up: PointerEvent) => void): () => void {
  const before = placement()
  const off: (() => void)[] = []
  const listen = <K extends keyof WindowEventMap>(type: K, fn: (e: WindowEventMap[K]) => void) => {
    window.addEventListener(type, fn, true)
    off.push(() => window.removeEventListener(type, fn, true))
  }
  const disarm = () => off.splice(0).forEach((f) => f())
  const swallow = (e: Event) => {
    e.stopPropagation()
    e.preventDefault()
  }

  // 第一下拖出去了就不是双击的开头
  listen('pointermove', (e) => {
    if (e.buttons & 1 && !near(first, e)) disarm()
  })
  listen('keydown', disarm)
  listen('pointerdown', (e) => {
    disarm()
    if (e.button !== 0 || e.altKey || e.shiftKey || e.ctrlKey || e.metaKey) return
    if (e.timeStamp - first.timeStamp > DOUBLE_PRESS_MS || !near(first, e)) return
    const now = placement()
    const moved =
      Math.abs(now.x - before.x) > 0.5 || Math.abs(now.y - before.y) > 0.5 || now.zoom !== before.zoom
    const covered = !(e.target instanceof Element && e.target.closest('[data-canvas-stage]'))
    if (!moved && !covered) return

    swallow(e)
    // preventDefault 只挡掉兼容的 mouse 事件，click / dblclick 照发：这一下整个收掉
    listen('click', swallow)
    listen('dblclick', swallow)
    listen('pointercancel', disarm)
    // 第二下按住拖开了：不是双击，这一下仍整个收掉，但不补做动作
    let dragged = false
    listen('pointermove', (m) => {
      dragged ||= !near(first, m)
    })
    listen('pointerup', (up) => {
      up.stopPropagation()
      if (!dragged && near(first, up)) complete(up)
      // click / dblclick 紧跟在 pointerup 之后同一轮派发
      setTimeout(disarm, 0)
    })
  })
  return disarm
}
