/**
 * 改图助手输入框的「弹性边」：拖着文件靠近时，离光标最近的那段边朝它鼓起一个圆润的小包；进了输入框收拢成一点张力；
 * 松手时以落点为中心往里轻轻陷一下再回来（用户 2026-11-30 看过原型拍板）。
 *
 * 这里只有纯几何与弹簧：沿圆角矩形周长取点，每点一条外法线、一个沿法线的位移 d 与速度 v。
 * 画在哪、何时挂上去由 `ElasticComposerEdge` 管；这里不碰 DOM，便于单测。
 *
 * 幅度上限 `AMP` 落在输入框外 12px 的留白（`data-ai-composer-dock` 的 px-3 / pb-3）里，不碰布局。
 */

export interface EdgePoint {
  x: number
  y: number
  nx: number
  ny: number
  d: number
  v: number
}

/** 最大外鼓（px）：只画在输入框外的留白里 */
export const AMP = 6
/** 光标离边多远开始有反应（px） */
export const RANGE = 84
/** 鼓包宽度（px，super-Gaussian 的 σ） */
export const SIGMA = 30
/** 平顶指数：>1 时中间一段一起被拽出来，两侧圆滑接回去，不是一个尖 */
const FLAT = 1.15
/** 进了输入框后留的那一点张力（px） */
const REST_INSIDE = 1.5
/** 进框后鼓包收拢完的深度（px） */
const INSIDE_FADE = 36
/** 弹簧：刚度 / 每帧（60 Hz）保留的速度。阻尼比约 0.6：一次温润回落就停 */
const K = 0.1
const C = 0.72
/** 松手时往里陷的初速度（px / 帧）与它的影响半径 */
const LAND_IMPULSE = 1.8
const LAND_SIGMA = 64

const smooth = (f: number) => f * f * (3 - 2 * f)
const bump = (p: EdgePoint, ex: number, ey: number, sig: number) =>
  Math.exp(-Math.pow(((p.x - ex) ** 2 + (p.y - ey) ** 2) / (2 * sig * sig), FLAT))

/** 沿 w×h、圆角 r 的矩形周长取点（顺时针，从顶边左端起），约每 `step` px 一个 */
export function buildRing(w: number, h: number, r: number, step = 6): EdgePoint[] {
  const R = Math.max(0, Math.min(r, w / 2, h / 2))
  const q = (Math.PI * R) / 2
  const segs = [w - 2 * R, q, h - 2 * R, q, w - 2 * R, q, h - 2 * R, q]
  const per = segs.reduce((a, b) => a + b, 0)
  const n = Math.max(48, Math.round(per / step))
  const pts: EdgePoint[] = []
  for (let i = 0; i < n; i++) {
    let s = (i / n) * per
    let k = 0
    while (k < 7 && s > segs[k]) s -= segs[k++]
    let x = 0
    let y = 0
    let nx = 0
    let ny = 0
    const arc = (cx: number, cy: number, a0: number) => {
      const a = a0 + (R > 0 ? s / R : 0)
      nx = Math.cos(a)
      ny = Math.sin(a)
      x = cx + R * nx
      y = cy + R * ny
    }
    if (k === 0) [x, y, nx, ny] = [R + s, 0, 0, -1]
    else if (k === 1) arc(w - R, R, -Math.PI / 2)
    else if (k === 2) [x, y, nx, ny] = [w, R + s, 1, 0]
    else if (k === 3) arc(w - R, h - R, 0)
    else if (k === 4) [x, y, nx, ny] = [w - R - s, h, 0, 1]
    else if (k === 5) arc(R, h - R, Math.PI / 2)
    else if (k === 6) [x, y, nx, ny] = [0, h - R - s, -1, 0]
    else arc(R, R, Math.PI)
    pts.push({ x, y, nx, ny, d: 0, v: 0 })
  }
  return pts
}

/**
 * 每点的目标位移。`cursor` 是光标在输入框坐标系里的位置（null = 没在拖）。
 * 框外：最近点附近朝光标鼓，越近越高、越聚拢；框内：最近那段边随深入收拢到 `REST_INSIDE`，跨边那一刻连续不回抽。
 */
export function targetsFor(pts: readonly EdgePoint[], w: number, h: number, cursor: { x: number; y: number } | null): Float64Array {
  const t = new Float64Array(pts.length)
  if (!cursor) return t
  const { x: cx, y: cy } = cursor
  const inside = cx >= 0 && cx <= w && cy >= 0 && cy <= h
  if (inside) {
    const dl = cx
    const dr = w - cx
    const dt = cy
    const db = h - cy
    const m = Math.min(dl, dr, dt, db)
    const ex = m === dl ? 0 : m === dr ? w : cx
    const ey = m === dt ? 0 : m === db ? h : cy
    const amp = (AMP - REST_INSIDE) * smooth(Math.max(0, 1 - m / INSIDE_FADE))
    for (let i = 0; i < pts.length; i++) t[i] = REST_INSIDE + amp * bump(pts[i], ex, ey, SIGMA * 0.8)
    return t
  }
  const nx = Math.min(Math.max(cx, 0), w)
  const ny = Math.min(Math.max(cy, 0), h)
  const D = Math.hypot(cx - nx, cy - ny)
  const pull = Math.max(0, 1 - D / RANGE)
  if (pull === 0) return t
  const amp = AMP * smooth(pull)
  const sig = SIGMA * (1.15 - 0.35 * pull)
  // 朝向用「最近点 → 光标」这一个方向：同一条直边上处处一样，鼓包才是圆的（逐点算方向会把顶端拧成尖）
  const ux = (cx - nx) / (D || 1)
  const uy = (cy - ny) / (D || 1)
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i]
    const facing = Math.max(0, p.nx * ux + p.ny * uy)
    t[i] = amp * bump(p, nx, ny, sig) * (0.35 + 0.65 * facing)
  }
  return t
}

/** 推进一步弹簧（dt 以 60 Hz 的一帧为 1），回「还在动」 */
export function stepSpring(pts: EdgePoint[], targets: Float64Array, dt: number): boolean {
  let moving = false
  const n = pts.length
  for (let i = 0; i < n; i++) {
    const p = pts[i]
    p.v = (p.v + (targets[i] - p.d) * K * dt) * Math.pow(C, dt)
    if (Math.abs(p.v) > 0.01 || Math.abs(targets[i] - p.d) > 0.02) moving = true
  }
  // 相邻点互相牵一下：鼓包是一整块软的，不是一根刺
  const nv = pts.map((p, i) => (pts[(i - 1 + n) % n].v + 2 * p.v + pts[(i + 1) % n].v) / 4)
  for (let i = 0; i < n; i++) {
    pts[i].v = nv[i]
    pts[i].d += nv[i] * dt
  }
  return moving
}

/** 松手接住：以落点（输入框坐标，夹到边上）为中心往里陷，远端几乎不动 */
export function landAt(pts: EdgePoint[], w: number, h: number, at: { x: number; y: number }): void {
  const ex = Math.min(Math.max(at.x, 0), w)
  const ey = Math.min(Math.max(at.y, 0), h)
  for (const p of pts) p.v -= LAND_IMPULSE * (0.3 + 0.7 * bump(p, ex, ey, LAND_SIGMA))
}

/** 闭合 Catmull-Rom → 三次贝塞尔：边缘顺滑没有折角。坐标保留两位小数 */
export function ringPath(pts: readonly EdgePoint[]): string {
  const n = pts.length
  if (!n) return ''
  const P = pts.map((p) => [p.x + p.nx * p.d, p.y + p.ny * p.d])
  const f = (v: number) => v.toFixed(2)
  let s = `M${f(P[0][0])} ${f(P[0][1])}`
  for (let i = 0; i < n; i++) {
    const p0 = P[(i - 1 + n) % n]
    const p1 = P[i]
    const p2 = P[(i + 1) % n]
    const p3 = P[(i + 2) % n]
    s += `C${f(p1[0] + (p2[0] - p0[0]) / 6)} ${f(p1[1] + (p2[1] - p0[1]) / 6)} ${f(p2[0] - (p3[0] - p1[0]) / 6)} ${f(p2[1] - (p3[1] - p1[1]) / 6)} ${f(p2[0])} ${f(p2[1])}`
  }
  return `${s}Z`
}
