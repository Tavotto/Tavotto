/**
 * 舞台的取景：只有舞台一个主人（ADR 0229）。
 *
 * 以前精修站用一个每帧跑 1.5 秒的对齐循环把图挪进镜头那一段画布，同时画布自己处在「适应」模式、随右栏展开的可视区宽度变化
 * 一次次重算缩放——两边互抢，最后落地者决定图的大小，多次运行间在几档之间跳。现在：
 * - 目标是纯函数 `frameTarget`：输入「图在画布世界坐标里的外框、可视区里要放图的那一段」，输出缩放与平移；
 * - `frameWhenSettled`：等可视区尺寸停止变化约 150ms 再量一次图的世界外框、算一次目标并直接设上（不在适应模式里）；
 * - `holdFraming`：之后画布若自行「适应」（`fitted` 由假变真：换图内编辑框、打开项目、可视区变化时产品会这样做），当场改回最近一次的目标
 *   （带补间的适应，补间一并掐断）。
 * 精修之后几站（助手 / 连接 AI / 导出 / 收尾）沿用同一份目标。
 */
import { useViewportStore } from '@/store/viewportStore'

export interface Box {
  left: number
  top: number
  right: number
  bottom: number
}
export interface Frame {
  zoom: number
  panX: number
  panY: number
}

/** 图宽取那一段的 82%，大屏上不超过 720px；水平居中于那一段、垂直居中于可视区（与原先的对齐同一套尺度） */
export function frameTarget(world: { x: number; y: number; w: number; h: number }, region: Box): Frame {
  const want = Math.min((region.right - region.left - 40) * 0.82, 720)
  const zoom = want / world.w
  const cx = (region.left + region.right) / 2
  const cy = (region.top + region.bottom) / 2
  return { zoom, panX: cx - (world.x + world.w / 2) * zoom, panY: cy - (world.y + world.h / 2) * zoom }
}

/** 画布上最大的那个对象（就是那张图；离线版精修会在图上放一段文字，它也是对象） */
function figureRect(): DOMRect | null {
  const rects = [...document.querySelectorAll('[data-canvas-stage] [data-object-id]')]
    .map((e) => e.getBoundingClientRect())
    .filter((r) => r.width > 0 && r.height > 0)
  return rects.sort((a, b) => b.width * b.height - a.width * a.height)[0] ?? null
}

/** 精修站要放图的那一段（可视区坐标）：镜头左边线右侧 28px 到右栏左缘左侧 28px，竖直方向整个可视区 */
export function regionOf(left: number): Box | null {
  const stage = document.querySelector('[data-canvas-stage]')?.getBoundingClientRect()
  const insp = document.querySelector('[data-inspector-panel]')?.getBoundingClientRect()
  if (!stage || !insp) return null
  return { left: left + 28 - stage.left, right: insp.left - 28 - stage.left, top: 0, bottom: stage.height }
}

let current: Frame | null = null

function apply(f: Frame): void {
  current = f
  useViewportStore.setState({ zoom: f.zoom, panX: f.panX, panY: f.panY, readoutZoom: f.zoom, readoutRolls: false, fitted: false, tweening: false })
}

/**
 * 等可视区尺寸停止变化（`quietMs` 内没有变化）后量一次、算一次、设上，然后回调 `done`。返回取消函数。
 * 量的是图此刻在屏幕上的外框，按此刻的视口换算回世界坐标（只量一次，不跟着动画追）。
 */
export function frameWhenSettled(region: () => Box | null, done?: () => void, quietMs = 150): () => void {
  let timer = 0
  let alive = true
  const settle = () => {
    window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      if (!alive) return
      const r = region()
      const fig = figureRect()
      const stage = document.querySelector('[data-canvas-stage]')?.getBoundingClientRect()
      if (!r || !fig || !stage) {
        settle()
        return
      }
      const { zoom, panX, panY } = useViewportStore.getState()
      const world = { x: (fig.left - stage.left - panX) / zoom, y: (fig.top - stage.top - panY) / zoom, w: fig.width / zoom, h: fig.height / zoom }
      apply(frameTarget(world, r))
      done?.()
    }, quietMs)
  }
  // 可视区尺寸每变一次重新计时（右栏展开、镜头换段时它会连续变化一阵）
  const off = useViewportStore.subscribe((st, prev) => {
    if (st.viewW !== prev.viewW || st.viewH !== prev.viewH) settle()
  })
  settle()
  return () => {
    alive = false
    window.clearTimeout(timer)
    off()
  }
}

/**
 * 守卫：画布自行「适应」（`fitted` 由假变真）时当场（同一拍、同步）改回最近一次的目标。返回取消函数。
 * 带补间的适应（`fitAnimated` / `fitRectAnimated`）先置 `fitted`、随后才起补间：改回之后同一拍里补间若同步落到适应结果
 * （减少动态效果时），跟着再改回；补间的取消句柄要等它那一段同步代码走完才挂上，所以在微任务里再用 `setView`
 * 掐断一次（否则之后几帧会把视口拖回适应结果）。
 */
export function holdFraming(): () => void {
  let holding = false
  return useViewportStore.subscribe((st, prev) => {
    const f = current
    if (!f) return
    if (st.fitted && !prev.fitted) {
      apply(f)
      holding = true
      queueMicrotask(() => {
        holding = false
        const s = useViewportStore.getState()
        if (current === f && (s.tweening || s.zoom !== f.zoom || s.panX !== f.panX || s.panY !== f.panY)) {
          s.setView(f)
          apply(f)
        }
      })
      return
    }
    if (holding && (st.zoom !== f.zoom || st.panX !== f.panX || st.panY !== f.panY)) apply(f)
  })
}

/** 测试与换故事用：忘掉目标 */
export function resetFraming(): void {
  current = null
}
