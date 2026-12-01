import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { dotShown, densityAt, fieldGrid, frameAlpha, IDLE, isIdle, landField, stepField, type FieldState } from '@/lib/dotField'
import { prefersReducedMotion } from '@/lib/motion'
import { useEffectiveTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'

/**
 * 主页拖放区的点阵聚拢层（用户 2026-11-30 拍板，ADR 0168 修订；几何与状态在 `lib/dotField.ts`）。
 *
 * **静止时不挂**：只在页面有文件在拖、以及松手波纹那半秒挂一张画布，停下即卸掉——拖放区的 DOM 与改版前一样。
 * 只**读**坐标：window 捕获阶段听 dragover / drop，不 preventDefault、不设 dropEffect；收不收文件仍是 HomeView 那套。
 * 桌面壳关掉了 Tauri 的拖放处理器（`native_drop*.rs`），页面在 mac / Windows 都收得到 dragover 坐标。
 * 减少动态效果时整套不启动，接收态照旧是 `ui/dropZone`。
 *
 * `hostRef` = 拖放区按钮。为了静止时拖放区的 DOM 与改版前逐字相同（`HomeView.taf.test` 的摘要看护），拖放区上不加任何
 * class / 属性：挂着时才用行内样式把按钮临时设成 `position: relative`，卸掉时还原。画布叠在内容上，用混合模式让点落在字 / 线稿上
 * 不显色（浅色 multiply：深字乘任何色仍是深字；深色 screen：浅字滤任何色仍是浅字），看起来就在内容之下，不用 z-index。
 * 礼让区 = 按钮里除画布与 aria-hidden 线稿之外的直接子元素（标题、说明块）。
 */
export function DotDropField({ hostRef, dragging }: { hostRef: RefObject<HTMLElement | null>; dragging: boolean }) {
  const theme = useEffectiveTheme()
  const [active, setActive] = useState(false)
  const canvas = useRef<HTMLCanvasElement>(null)
  const state = useRef<FieldState>({ ...IDLE })
  const cursor = useRef<{ x: number; y: number } | null>(null)
  const draggingRef = useRef(dragging)
  draggingRef.current = dragging
  const raf = useRef(0)
  const last = useRef(0)
  const dark = useRef(theme === 'dark')
  dark.current = theme === 'dark'

  const draw = useCallback(() => {
    const host = hostRef.current
    const cv = canvas.current
    const ctx = cv?.getContext('2d')
    if (!host || !cv || !ctx) return
    const dpr = window.devicePixelRatio || 1
    const w = host.clientWidth
    const h = host.clientHeight
    const W = Math.round(w * dpr)
    const H = Math.round(h * dpr)
    if (cv.width !== W || cv.height !== H) {
      cv.width = W
      cv.height = H
    }
    ctx.clearRect(0, 0, W, H)
    const s = state.current
    if (isIdle(s)) return
    const g = fieldGrid(W, H, dpr)
    const base = host.getBoundingClientRect()
    const boxes = Array.from(host.children)
      .filter((el) => el !== cv && el.getAttribute('aria-hidden') !== 'true')
      .map((el) => {
      const b = el.getBoundingClientRect()
      return { l: b.left - base.left - 12, t: b.top - base.top - 12, r: b.right - base.left + 12, b: b.bottom - base.top + 12 }
    })
    const rr = parseFloat(getComputedStyle(host).borderTopLeftRadius) * dpr || 0
    ctx.fillStyle = getComputedStyle(cv).color
    ctx.globalAlpha = frameAlpha(s, dark.current)
    for (let j = 0; j < g.rows; j++) {
      for (let i = 0; i < g.cols; i++) {
        const px = g.ox + i * g.step
        const py = g.oy + j * g.step
        // 圆角外不画
        const dx = Math.max(rr - px, px - (W - rr), 0)
        const dy = Math.max(rr - py, py - (H - rr), 0)
        if (dx * dx + dy * dy > (rr - g.dot) ** 2) continue
        const x = px / dpr
        const y = py / dpr
        const inText = boxes.some((b) => x > b.l && x < b.r && y > b.t && y < b.b)
        if (dotShown(i, j, densityAt(s, x, y, inText), s.on)) ctx.fillRect(px, py, g.dot, g.dot)
      }
    }
    ctx.globalAlpha = 1
  }, [hostRef])

  const step = useCallback(
    (now: number) => {
      const host = hostRef.current
      const dt = now - last.current
      last.current = now
      const size = { w: host?.clientWidth ?? 0, h: host?.clientHeight ?? 0 }
      const { state: next, moving } = stepField(state.current, draggingRef.current, cursor.current, size, dt)
      state.current = next
      draw()
      if (moving) {
        raf.current = requestAnimationFrame(step)
        return
      }
      raf.current = 0
      if (isIdle(next)) setActive(false)
    },
    [draw, hostRef],
  )

  const kick = useCallback(() => {
    if (raf.current) return
    last.current = performance.now()
    raf.current = requestAnimationFrame(step)
  }, [step])

  // 进入 / 离开拖动：开关画布与动画
  useEffect(() => {
    if (prefersReducedMotion()) return
    if (dragging) setActive(true)
    else cursor.current = null
    kick()
  }, [dragging, kick])

  useEffect(() => {
    const onOver = (e: DragEvent) => {
      const host = hostRef.current
      if (!host || !draggingRef.current) return
      const r = host.getBoundingClientRect()
      cursor.current = { x: e.clientX - r.left, y: e.clientY - r.top }
      // 画布万一已经卸了（例如上一次的波纹刚播完），拖动中就重新挂上
      if (!prefersReducedMotion()) setActive(true)
      kick()
    }
    const onDrop = (e: DragEvent) => {
      const host = hostRef.current
      if (!host || !draggingRef.current || prefersReducedMotion()) return
      const r = host.getBoundingClientRect()
      state.current = landField(state.current, { x: e.clientX - r.left, y: e.clientY - r.top }, { w: r.width, h: r.height })
      cursor.current = null
      setActive(true)
      kick()
    }
    window.addEventListener('dragover', onOver, true)
    window.addEventListener('drop', onDrop, true)
    return () => {
      window.removeEventListener('dragover', onOver, true)
      window.removeEventListener('drop', onDrop, true)
      if (raf.current) cancelAnimationFrame(raf.current)
      raf.current = 0
    }
  }, [hostRef, kick])

  // 挂着时把拖放区按钮临时设成定位容器，卸掉时还原（静止时 DOM 不变）
  useEffect(() => {
    const host = hostRef.current
    if (!active || !host) return
    const prev = host.style.position
    host.style.position = 'relative'
    return () => {
      host.style.position = prev
    }
  }, [active, hostRef])

  // 换主题当场重画（点色读画布自己计算后的 color）
  useEffect(() => {
    if (active) draw()
  }, [active, theme, draw])

  if (!active) return null
  return (
    <canvas
      ref={canvas}
      aria-hidden
      data-home-dot-field
      className={cn(
        'pointer-events-none absolute inset-0 size-full rounded-lg text-accent',
        theme === 'dark' ? 'mix-blend-screen' : 'mix-blend-multiply',
      )}
    />
  )
}
