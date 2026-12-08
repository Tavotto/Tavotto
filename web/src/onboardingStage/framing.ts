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
import { replaceFigureHolds } from './figureHold'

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
  const rects = [...document.querySelectorAll('[data-canvas-stage] [data-world-transform] [data-object-id]')]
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

/** 复核的容差：新目标与此刻视口的缩放相差不到 1%、平移相差不到 2px，就当同一个取景、不再设（不产生肉眼可见的第二次变化） */
export const RECHECK_ZOOM = 0.01
export const RECHECK_PAN_PX = 2
function sameFrame(a: Frame, b: { zoom: number; panX: number; panY: number }): boolean {
  return Math.abs(a.zoom - b.zoom) <= RECHECK_ZOOM * b.zoom && Math.abs(a.panX - b.panX) <= RECHECK_PAN_PX && Math.abs(a.panY - b.panY) <= RECHECK_PAN_PX
}

/** 取景缩放的合理区间：算出来超出就不设（量错了——宁可留在原样，也不把图缩没或放到满屏一角） */
export const MIN_FRAME_ZOOM = 0.25
export const MAX_FRAME_ZOOM = 4
const SCALE = /scale\(([-+\d.e]+)\)/
const MATRIX = /^matrix(?:3d)?\(([^)]*)\)/

/**
 * 世界层此刻**排出来的**缩放：读计算样式里的变换（与 `getBoundingClientRect` 同一次排版），不读 style 字符串。
 * 「减少动态效果」下全局兜底给每个元素挂了 `transition-duration: 0.01ms !important`（`index.css`；`transition-property` 默认
 * `all`），世界层的 transform 一变就是一段真的过渡：style 字符串当场是新值，排版（外框、计算样式、画出来的样子）要到这扇窗下一次
 * 刷新画面才换过去——CI 的 WebKit 上舞台被遮着时这一段约 100ms（style 已是 142%、图的外框还是 303% 那一档的 916）。
 * 拿 style 的 scale 去除排版里旧的外框，世界外框就错一个比例；计算样式与外框总是同一档。
 */
function laidOutScale(layer: HTMLElement): number | null {
  const t = getComputedStyle(layer).transform
  const m = MATRIX.exec(t)
  const s = m ? Math.hypot(...m[1].split(',').slice(0, 2).map(Number)) : Number(SCALE.exec(t)?.[1])
  return s > 0 && Number.isFinite(s) ? s : null
}

function worldLayer(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-canvas-stage] [data-world-transform]')
}

/**
 * 图在世界坐标里的外框：按**此刻排出来的**世界层变换（`[data-world-transform]` 自己的外框与它计算样式里的缩放，`laidOutScale`）换算，
 * 不用 store 里的 zoom / pan，也不用 style 字符串。store 刚设了新视口、DOM 还没重排的那一帧（WebView2 上常见），用 store 的值去换算
 * DOM 里旧的外框，世界外框就错一个比例；逐帧「量 → 设视口」会把这个误差反复放大（Lab 真窗口：142% 起振荡、几秒内发散到 0% / 85916%）。
 * 几个量都取自同一次排版，结果与此刻的缩放无关——目标只由「世界外框 + 取景区域」决定，设一次就到位。
 */
function worldBox(): { x: number; y: number; w: number; h: number } | null {
  const layer = worldLayer()
  const fig = figureRect()
  if (!layer || !fig) return null
  const s = laidOutScale(layer)
  if (s == null) return null
  const l = layer.getBoundingClientRect()
  return { x: (fig.left - l.left) / s, y: (fig.top - l.top) / s, w: fig.width / s, h: fig.height / s }
}

/** 按此刻的几何量一次、算一次目标（量不到、或算出来不在合理区间，回 null） */
function measureTarget(region: () => Box | null): Frame | null {
  const r = region()
  const world = worldBox()
  if (!r || !world || !(world.w > 0) || r.right - r.left <= 40) return null
  const f = frameTarget(world, r)
  if (!(f.zoom >= MIN_FRAME_ZOOM && f.zoom <= MAX_FRAME_ZOOM) || !Number.isFinite(f.panX) || !Number.isFinite(f.panY)) return null
  return f
}

/**
 * 等可视区尺寸停止变化（`quietMs` 内没有变化）后量一次、算一次、设上，然后回调 `done`。返回取消函数。
 * 量的是图此刻在屏幕上的外框，按已经排进 DOM 的世界层变换换算回世界坐标（`worldBox`；只量一次，不跟着动画追）。
 * 每轮只写一次视口，不逐帧「量 → 设」（2026-12-04 Lab：逐帧跟随在 WebView2 上即使目标算对，中间值也一帧帧看得见）。
 * 已有目标且新目标与此刻视口差不到 1%（`RECHECK_ZOOM` / `RECHECK_PAN_PX`）就不再写。
 *
 * `stable`（精修那几刻）：落定要求连着两次检查（相隔 `quietMs`）量到同一个目标，第一次只记下、不写视口不报。图刚出现的那一帧
 * 右栏常常还没展开（只是还没开始动，可视区尺寸也还没变），量到的是「没有右栏」的宽区域；只看可视区尺寸安静，会把那一档当成落定、
 * 报「放好了」，外层随即露出舞台，紧接着右栏展开再缩一次（Lab 打包版：露出时 177%，几百毫秒后 142%）。
 *
 * `done` 不在写视口的同一拍回调：等写下的取景真的排进画面（`whenLanded`）再回调——外层收到就露出舞台。
 */
export function frameWhenSettled(
  region: () => Box | null,
  done?: () => void,
  quietMs = 150,
  opts: { stable?: boolean } = {},
): () => void {
  let timer = 0
  let alive = true
  let candidate: Frame | null = null
  let landing: (() => void) | null = null
  const settle = () => {
    window.clearTimeout(timer)
    landing?.()
    landing = null
    timer = window.setTimeout(() => {
      if (!alive) return
      const f = measureTarget(region)
      if (!f) {
        settle()
        return
      }
      if (opts.stable && !(candidate && sameFrame(f, candidate))) {
        candidate = f
        settle()
        return
      }
      if (current === null || !sameFrame(f, useViewportStore.getState())) apply(f)
      if (done) landing = whenLanded(useViewportStore.getState().zoom, done)
    }, quietMs)
  }
  // 可视区尺寸每变一次重新计时（右栏展开、镜头换段时它会连续变化一阵）
  const off = useViewportStore.subscribe((st, prev) => {
    if (st.viewW !== prev.viewW || st.viewH !== prev.viewH) {
      candidate = null
      settle()
    }
  })
  settle()
  return () => {
    alive = false
    window.clearTimeout(timer)
    landing?.()
    off()
  }
}

/** 写下的取景最多等这么久排进画面（毫秒）：到点照常回调（宁可露出，也不一直遮着；外层换组的遮挡上限 `SWAP_MAX_MS` 另算） */
export const LAND_MAX_MS = 1000

/**
 * 写下的缩放真的排进画面（世界层计算样式里的缩放与 `zoom` 差不到 0.5%，`laidOutScale`）之后回调 `done`；每帧（rAF）看一次。
 * rAF 回调在这一帧的过渡推进之后跑：「减少动态效果」下那段 0.01ms 的过渡（见 `laidOutScale`）最晚第二帧就落到新值；舞台被遮着、
 * 这扇窗刷新得慢时，就等到它真刷新过。超过 `maxMs` 照常回调。返回取消函数。
 */
export function whenLanded(zoom: number, done: () => void, maxMs = LAND_MAX_MS): () => void {
  let raf = 0
  let fired = false
  const finish = () => {
    if (fired) return
    fired = true
    cancelAnimationFrame(raf)
    window.clearTimeout(cap)
    // 外层收到就露出舞台：先把钉住的那一帧摆到排好的外框上（rAF 在被遮着的窗口里不跑，见 `replaceFigureHolds`）
    replaceFigureHolds()
    done()
  }
  const tick = () => {
    const layer = worldLayer()
    const s = layer ? laidOutScale(layer) : null
    if (s != null && Math.abs(s - zoom) <= zoom * 0.005) return finish()
    raf = requestAnimationFrame(tick)
  }
  // 上限走计时器，不靠 rAF：这扇窗的 rAF 被节流 / 暂停时照样到点回调
  const cap = window.setTimeout(finish, maxMs)
  raf = requestAnimationFrame(tick)
  return () => {
    fired = true
    cancelAnimationFrame(raf)
    window.clearTimeout(cap)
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
