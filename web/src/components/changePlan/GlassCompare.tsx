import './glassCompare.css'
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { coverage, drawLens, lensWindows, rasterPair, SLAB_AMP, WINDOW_AMP, type FracBox, type RasterPair, type Rect } from '@/lib/glassLens'
import { DURATION, prefersReducedMotion, tween } from '@/lib/motion'
import { cn } from '@/lib/utils'

/** 玻璃板左缘的折射圈宽与圆角（圆角 = `--radius-lg`） */
const SLAB_RIM = 26
const SLAB_R = 12
const FRAME_R = 6
const KNOB = { w: 30, h: 48, rim: 13 }
const WINDOW_R = 12
/** 拖得快时折射圈多宽出来的上限，停手后按 `slow` 收回 */
const SWELL_MAX = 12
/** 打开对比时玻璃板从右侧滑进来，一次（登记豁免：宪法第七节「对比玻璃板入场」，维护者 2026-12-22 批） */
export const SLAB_IN_MS = 520
/** 改动占了大半张图：再磨砂剩下的没有意义，退回细框 */
export const MASK_MAX_COVERAGE = 0.6

/** 这台机器画不画得了；系统开了「减少透明度」也不画（退回原来的分隔线与细框） */
let canvasOk: boolean | undefined
function glassSupported(): boolean {
  if (typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-transparency: reduce)').matches) return false
  if (typeof ResizeObserver === 'undefined') return false
  if (canvasOk === undefined) {
    try {
      canvasOk = !!document.createElement('canvas').getContext('2d')
    } catch {
      canvasOk = false
    }
  }
  return canvasOk
}

export interface Glass {
  /** `pending` = 画得了、图还没读完；`off` = 画不了 */
  state: 'off' | 'pending' | 'ready'
  pair: RasterPair | null
  w: number
  h: number
}

const loadImage = (src: string) =>
  new Promise<HTMLImageElement>((resolve, reject) => {
    const i = new Image()
    i.onload = () => resolve(i)
    i.onerror = reject
    i.src = src
  })

/** 跟着画框尺寸与两张图地址走的像素；换图期间留着上一份（旧图也还在屏上） */
export function useGlass(frame: HTMLElement | null, before: string, after: string, enabled: boolean): Glass {
  const [supported] = useState(glassSupported)
  const on = supported && enabled
  const [size, setSize] = useState({ w: 0, h: 0, dpr: 1 })
  const [imgs, setImgs] = useState<{ b: HTMLImageElement; a: HTMLImageElement } | null>(null)
  const [failed, setFailed] = useState(false)
  const [pair, setPair] = useState<RasterPair | null>(null)
  useLayoutEffect(() => {
    if (!on || !frame) return
    const read = () => {
      const next = { w: frame.clientWidth, h: frame.clientHeight, dpr: Math.min(2, window.devicePixelRatio || 1) }
      setSize((s) => (s.w === next.w && s.h === next.h && s.dpr === next.dpr ? s : next))
    }
    read()
    const ro = new ResizeObserver(read)
    ro.observe(frame)
    return () => ro.disconnect()
  }, [on, frame])
  useEffect(() => {
    if (!on) return
    let live = true
    Promise.all([loadImage(before), loadImage(after)]).then(
      ([b, a]) => {
        if (!live) return
        setFailed(false)
        setImgs({ b, a })
      },
      () => live && setFailed(true),
    )
    return () => {
      live = false
    }
  }, [on, before, after])
  useLayoutEffect(() => {
    if (!imgs || size.w < 1 || size.h < 1) return
    const p = rasterPair(imgs.b, imgs.a, size.w, size.h, size.dpr)
    setPair(p)
    if (!p) setFailed(true)
  }, [imgs, size])
  return { state: !on || failed ? 'off' : pair ? 'ready' : 'pending', pair, w: size.w, h: size.h }
}

/** 入场：玻璃第一次画得出来时从 100 滑到 `to`，返回此刻该画的位置（没在入场 = null）。`skip` = 这次不播 */
export function useSlabEntrance(state: Glass['state'], to: number, skip: boolean): { at: number | null; stop: () => void } {
  const still = skip || prefersReducedMotion()
  const [at, setAt] = useState<number | null>(() => (state === 'off' || still ? null : 100))
  const cancel = useRef<() => void>(() => {})
  const played = useRef(at === null)
  useEffect(() => {
    if (played.current || state === 'pending') return
    played.current = true
    if (state === 'off') return setAt(null)
    cancel.current = tween({ duration: SLAB_IN_MS, onUpdate: (p) => setAt(100 + (to - 100) * p), onDone: () => setAt(null) })
  }, [state, to])
  useEffect(() => () => cancel.current(), [])
  return {
    at,
    stop: () => {
      played.current = true
      cancel.current()
      setAt(null)
    },
  }
}

/** 拖得越快，折射圈越宽；停手收回 */
export function useSwell(): { swell: number; push: (delta: number) => void } {
  const [swell, setSwell] = useState(0)
  const cancel = useRef<() => void>(() => {})
  useEffect(() => () => cancel.current(), [])
  return {
    swell,
    push: (delta) => {
      cancel.current()
      const from = Math.min(SWELL_MAX, Math.abs(delta) * 2 + swell * 0.6)
      cancel.current = tween({ duration: DURATION.slow, onUpdate: (p) => setSwell(from * (1 - p)) })
    },
  }
}

const slabRadius = (x: number) => Math.min(SLAB_R, FRAME_R + x / 3)

/** 「修改后」那张图的裁切：与玻璃板同一条左缘（带两个左圆角） */
export const slabClip = (x: number): string => `inset(0 0 0 ${x}px round ${slabRadius(x)}px 0 0 ${slabRadius(x)}px)`

function useLens(ref: RefObject<HTMLCanvasElement | null>, draw: (cv: HTMLCanvasElement) => void) {
  // 每次渲染都重画：位置、图、尺寸任何一个变了都算，而舞台只在这些变时才渲染
  useLayoutEffect(() => {
    if (ref.current) draw(ref.current)
  })
}

/** 与图等大的玻璃板，左缘在 `x`；画框负责裁掉伸出右边的部分。`busy` = 只画边不画折射（正在重新出图 / 上面有蒙版：折射取的是没蒙的图） */
export function GlassSlab({ glass, x, swell, busy }: { glass: Glass; x: number; swell: number; busy?: boolean }) {
  const rim = SLAB_RIM + swell
  const width = Math.min(rim, glass.w - x)
  const ref = useRef<HTMLCanvasElement>(null)
  const shown = x > 0.5 && width > 1
  useLens(ref, (cv) => {
    if (glass.pair && shown) drawLens(cv, glass.pair, { x, y: 0, w: width, h: glass.h, r: slabRadius(x), rim, amp: SLAB_AMP, edge: x, slab: true })
  })
  return (
    <span aria-hidden data-change-plan-slab className="pointer-events-none absolute inset-0 overflow-hidden rounded-sm">
      {shown && !busy && <canvas ref={ref} className="absolute top-0" style={{ left: x, width, height: glass.h }} />}
      {x < glass.w - 0.5 && <span data-glass-slab style={{ transform: `translateX(${x}px)`, '--glass-r': `${slabRadius(x)}px` } as React.CSSProperties} />}
    </span>
  )
}

/** 把手里的折射（把手本身的语义 / 键盘在 `CompareStage`）；`top` = 把手中心离画框顶边 */
export function KnobLens({ glass, x, top }: { glass: Glass; x: number; top: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useLens(ref, (cv) => {
    if (glass.pair) drawLens(cv, glass.pair, { x: x - KNOB.w / 2, y: top - KNOB.h / 2, w: KNOB.w, h: KNOB.h, r: KNOB.w / 2, rim: KNOB.rim, amp: SLAB_AMP, edge: x })
  })
  return <canvas ref={ref} aria-hidden />
}

function Window({ glass, rect, edge }: { glass: Glass; rect: Rect; edge: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const r = Math.min(WINDOW_R, rect.w / 2, rect.h / 2)
  useLens(ref, (cv) => {
    if (glass.pair) drawLens(cv, glass.pair, { ...rect, r, rim: Math.min(10, rect.w / 4, rect.h / 4), amp: WINDOW_AMP, edge })
  })
  return (
    <span data-glass-window className="absolute" style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h, '--glass-r': `${r}px` } as React.CSSProperties}>
      <canvas ref={ref} className="absolute inset-0 size-full" />
    </span>
  )
}

/** 这几处改动该开哪些窗；不该蒙（没有改动 / 画不了 / 改动占大半张图）= null */
export function maskWindows(glass: Glass, boxes: readonly FracBox[], texts: readonly FracBox[]): Rect[] | null {
  if (glass.state !== 'ready' || boxes.length === 0) return null
  const rects = lensWindows(boxes, texts, glass.w, glass.h)
  return rects.length > 0 && coverage(rects, glass.w, glass.h) <= MASK_MAX_COVERAGE ? rects : null
}

/** 与图等大的磨砂蒙版，只在改动处开清晰的窗。`x` = 分隔线（左边画修改前、右边画修改后） */
export function GlassMask({ glass, before, after, x, windows, busy }: { glass: Glass; before: string; after: string; x: number; windows: Rect[]; busy?: boolean }) {
  const img = (src: string, clipPath: string) => (
    <span className="absolute inset-0" style={{ clipPath }}>
      <img src={src} alt="" draggable={false} className="absolute inset-0 size-full object-contain" />
    </span>
  )
  return (
    <span aria-hidden data-change-plan-mask className={cn('pointer-events-none absolute inset-0 animate-fade-in', busy && 'opacity-60')}>
      <span data-glass-frost className="absolute inset-0 overflow-hidden rounded-sm bg-paper">
        {x > 0 && img(before, `inset(0 ${Math.max(0, glass.w - x)}px 0 0)`)}
        {x < glass.w && img(after, `inset(0 0 0 ${x}px)`)}
      </span>
      {windows.map((r) => (
        <Window key={`${r.x},${r.y},${r.w},${r.h}`} glass={glass} rect={r} edge={x} />
      ))}
    </span>
  )
}
