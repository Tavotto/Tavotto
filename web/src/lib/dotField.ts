/**
 * 主页拖放区的「点阵聚拢」（用户 2026-11-30 看过原型拍板，ADR 0168 修订）：点阵进度条那套语言的延伸——
 * 点一样大、一样颜色，只用疏密表达；点按物理像素画。
 *
 *   拖着文件进页面：整张卡铺上稀点（每 3×3 个密点格取 1 个）。
 *   光标附近：其余的点按交错梯度噪声（IGN）的阈值逐个出现，越近越密，最密 = 密点；光标在卡外时密区停在最近的卡边上、随距离变弱。
 *   压在文字上：密点减半（文字礼让），不另垫底色。
 *   松手：一圈密点从落点扩到最远的角（先快后慢），过了 35% 开始淡出。
 *
 * 这里只有纯几何与状态推进（`dotField.test.ts`）；量尺寸、听事件、画由 `components/home/DotDropField.tsx` 做。
 */

/** 密区半径（CSS px） */
export const FIELD_RADIUS = 88
/** 卡外多远就不再有密区（CSS px） */
export const OUTSIDE_REACH = 190
/** 稀点：每 SPARSE×SPARSE 个密点格取 1 个 */
export const SPARSE = 3
/** 松手波纹：走完用时（ms）、带宽（CSS px）、从哪儿开始淡出 */
export const WAVE_MS = 430
export const WAVE_BAND = 52
const WAVE_FADE_FROM = 0.35

export interface FieldGrid {
  /** 点边长（物理像素） */
  dot: number
  /** 密点间距（物理像素） */
  step: number
  cols: number
  rows: number
  ox: number
  oy: number
}

/** 位图 `devW × devH`、倍率 `dpr` 时的点阵：点径 1x 屏 1px、其余约 1.5 CSS px 取整个物理像素；间距 = 3 个点径；点阵居中 */
export function fieldGrid(devW: number, devH: number, dpr: number): FieldGrid {
  const dot = dpr < 1.5 ? 1 : Math.round(1.5 * dpr)
  const step = dot * 3
  const cols = Math.max(0, Math.floor((devW - dot) / step) + 1)
  const rows = Math.max(0, Math.floor((devH - dot) / step) + 1)
  const ox = Math.floor((devW - (cols - 1) * step - dot) / 2)
  const oy = Math.floor((devH - (rows - 1) * step - dot) / 2)
  return { dot, step, cols, rows, ox, oy }
}

/** 交错梯度噪声：无周期的抖动阈值（0..1），比 Bayer 4×4 少了横竖格纹 */
export function ign(i: number, j: number): number {
  const v = 52.9829189 * ((0.06711056 * i + 0.00583715 * j) % 1)
  return v - Math.floor(v)
}

export const isSparse = (i: number, j: number) => i % SPARSE === 0 && j % SPARSE === 0

/** 这一格的点画不画：稀点在铺开期间总在；其余的点在密度 `v` 越过它的抖动阈值时出现 */
export function dotShown(i: number, j: number, v: number, on: number): boolean {
  if (isSparse(i, j)) return on > 0.02 || v > 0
  return v > ign(i, j) * 0.98 + 0.01
}

export interface FieldState {
  /** 稀点铺开程度 0..1 */
  on: number
  /** 密区强度 0..1 */
  amp: number
  /** 密区中心（卡坐标，CSS px）；null = 没有 */
  c: { x: number; y: number } | null
  /** 松手波纹进度 0..1；-1 = 没有 */
  wave: number
  /** 波纹走到最远角的半径（CSS px） */
  waveMax: number
  /** 整体淡出 1..0 */
  fade: number
}

export const IDLE: FieldState = { on: 0, amp: 0, c: null, wave: -1, waveMax: 0, fade: 1 }

/** 静止：什么都不画（调用方据此卸掉画布） */
export const isIdle = (s: FieldState) => s.on <= 0.01 && s.amp <= 0.005 && s.wave < 0

/**
 * 推进一帧。`dragging` = 页面此刻有文件在拖；`cursor` = 光标的卡坐标（null = 不知道 / 已离开）；`size` = 卡的 CSS 尺寸；
 * `dtMs` = 距上一帧。回新状态与「还在动」。
 */
export function stepField(
  s: FieldState,
  dragging: boolean,
  cursor: { x: number; y: number } | null,
  size: { w: number; h: number },
  dtMs: number,
): { state: FieldState; moving: boolean } {
  const dt = Math.min(48, dtMs) / (1000 / 60)
  const k = (rate: number) => 1 - Math.pow(1 - rate, dt)
  const n: FieldState = { ...s, c: s.c ? { ...s.c } : null }
  let moving = false
  const onT = dragging ? 1 : 0
  n.on += (onT - n.on) * k(n.wave >= 0 ? 0.12 : 0.18)
  if (Math.abs(onT - n.on) > 0.005) moving = true
  if (dragging && cursor) {
    const nx = Math.min(Math.max(cursor.x, 0), size.w)
    const ny = Math.min(Math.max(cursor.y, 0), size.h)
    const D = Math.hypot(cursor.x - nx, cursor.y - ny)
    const ampT = Math.max(0, 1 - D / OUTSIDE_REACH) ** 2
    if (!n.c) n.c = { x: nx, y: ny }
    n.c.x += (nx - n.c.x) * k(0.3)
    n.c.y += (ny - n.c.y) * k(0.3)
    n.amp += (ampT - n.amp) * k(0.15)
    if (Math.abs(nx - n.c.x) + Math.abs(ny - n.c.y) > 0.3 || Math.abs(ampT - n.amp) > 0.005) moving = true
  } else {
    // 松手 / 拖走：密团很快散开，把能量交给波纹
    n.amp += (0 - n.amp) * k(n.wave >= 0 ? 0.28 : 0.15)
    if (n.amp > 0.005) moving = true
  }
  if (n.wave >= 0) {
    n.wave = Math.min(1, n.wave + Math.min(48, dtMs) / WAVE_MS)
    if (n.wave > WAVE_FADE_FROM) n.fade = Math.max(0, 1 - (n.wave - WAVE_FADE_FROM) / (1 - WAVE_FADE_FROM))
    if (n.wave >= 1) {
      // 波纹播完时如果又有文件在拖（上一次松手后半秒内再拖进来），只收掉波纹，保留这次拖动的状态
      if (dragging) return { state: { ...n, wave: -1, waveMax: 0, fade: 1 }, moving: true }
      return { state: { ...IDLE }, moving: false }
    }
    moving = true
  }
  return { state: n, moving }
}

/** 松手：从落点（卡坐标）起一圈波纹，走到离落点最远的那个角 */
export function landField(s: FieldState, at: { x: number; y: number }, size: { w: number; h: number }): FieldState {
  const x = Math.min(Math.max(at.x, 0), size.w)
  const y = Math.min(Math.max(at.y, 0), size.h)
  const waveMax = Math.max(Math.hypot(x, y), Math.hypot(size.w - x, y), Math.hypot(x, size.h - y), Math.hypot(size.w - x, size.h - y))
  return { ...s, c: { x, y }, wave: 0, waveMax, fade: 1 }
}

const easeOut = (t: number) => 1 - (1 - t) ** 3

/** 某一点（卡坐标，CSS px）此刻该多密 0..1；`inText` = 落在文字礼让区里 */
export function densityAt(s: FieldState, x: number, y: number, inText: boolean): number {
  const d = s.c ? Math.hypot(x - s.c.x, y - s.c.y) : Infinity
  let v = s.amp * Math.max(0, 1 - d / FIELD_RADIUS) ** 1.9
  if (s.wave >= 0) {
    const r = easeOut(s.wave) * s.waveMax
    v = Math.max(v, Math.max(0, 1 - Math.abs(d - r) / WAVE_BAND) * (1 - s.wave * 0.5))
  }
  return inText ? v * 0.5 : v
}

/** 整帧的透明度：同一帧所有点同一个值，只靠疏密表达 */
export function frameAlpha(s: FieldState, dark: boolean): number {
  const base = dark ? 0.46 : 0.4
  return base * Math.max(s.on, s.wave >= 0 ? 1 : 0, s.amp > 0.01 ? 1 : 0) * s.fade
}
