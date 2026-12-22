/**
 * 修改方案对比舞台的玻璃：逐像素折射与「改动窗口」的几何（纯函数，不碰 React 与 store）。
 *
 * 为什么自己算、不用 `backdrop-filter: url(#位移滤镜)`：WKWebView（macOS 桌面版）不画它，两端会做不一致；
 * 而对比舞台上的两张图本来就是我们自己的，直接按像素取样两端逐像素相同。
 *
 * **数据保真**：只有边缘 `rim` 宽的一圈弯，圈内逐像素原样；位移对「离边距离」的导数恒小于 1（`AMP_MAX`），
 * 所以边缘只会拉伸、不会折返——同一个刻度数字 / 数据点不会被映出第二份。
 */
export type FracBox = readonly [number, number, number, number]
export interface Rect {
  x: number
  y: number
  w: number
  h: number
}

/** 位移 f(d) = amp · rim · (1 − d/rim)²，|f′| ≤ 2·amp；amp < 0.5 才不折返 */
export const AMP_MAX = 0.4
export const SLAB_AMP = 0.4
export const WINDOW_AMP = 0.2
/** 红蓝两路相对绿路多 / 少弯的比例（边缘一点点色散） */
const SPLIT = 0.03

export function rimShift(d: number, rim: number, amp: number): number {
  if (d >= rim || rim <= 0) return 0
  return Math.min(amp, AMP_MAX) * rim * (1 - Math.max(0, d) / rim) ** 2
}

/** 两张图按画框的设备像素栅格化（与界面上的 `object-contain` 同一摆法、纸白底） */
export interface RasterPair {
  w: number
  h: number
  dpr: number
  before: Uint8ClampedArray
  after: Uint8ClampedArray
}

function rasterOne(img: HTMLImageElement, w: number, h: number): Uint8ClampedArray | null {
  const c = document.createElement('canvas')
  c.width = w
  c.height = h
  const g = c.getContext('2d', { willReadFrequently: true })
  if (!g) return null
  g.fillStyle = 'white'
  g.fillRect(0, 0, w, h)
  g.imageSmoothingQuality = 'high'
  const k = Math.min(w / img.naturalWidth, h / img.naturalHeight)
  const iw = img.naturalWidth * k
  const ih = img.naturalHeight * k
  g.drawImage(img, (w - iw) / 2, (h - ih) / 2, iw, ih)
  return g.getImageData(0, 0, w, h).data
}

/** 画不出（图没尺寸 / 画布被污染 / 没有 2D 上下文）= null，调用方退回不带玻璃的样子 */
export function rasterPair(before: HTMLImageElement, after: HTMLImageElement, cssW: number, cssH: number, dpr: number): RasterPair | null {
  const w = Math.round(cssW * dpr)
  const h = Math.round(cssH * dpr)
  if (w < 1 || h < 1 || !before.naturalWidth || !after.naturalWidth || !before.naturalHeight || !after.naturalHeight) return null
  try {
    const b = rasterOne(before, w, h)
    const a = b && rasterOne(after, w, h)
    return a && b ? { w, h, dpr, before: b, after: a } : null
  } catch {
    return null
  }
}

export interface Lens extends Rect {
  /** 圆角、折射圈宽、最大位移比例（CSS px / 比例） */
  r: number
  rim: number
  amp: number
  /** 分隔线位置（CSS px）：左边取修改前、右边取修改后；`slab` 恒取修改后 */
  edge: number
  /** 整块玻璃板的左缘：只有左边（含两个左圆角）是边，上 / 下 / 右不弯 */
  slab?: boolean
}

/** 透镜里每个像素：把取样点沿「朝里的法线」推进 `rimShift`。返回 RGBA，圆角外透明 */
export function lensPixels(p: RasterPair, l: Lens): { w: number; h: number; data: Uint8ClampedArray } {
  const { dpr: D, w: W, h: H } = p
  const X = Math.round(l.x * D)
  const Y = Math.round(l.y * D)
  const w = Math.max(1, Math.round(l.w * D))
  const h = Math.max(1, Math.round(l.h * D))
  const R = l.r * D
  const rim = l.rim * D
  const edge = l.edge * D
  const out = new Uint8ClampedArray(w * h * 4)
  const src = (x: number) => (l.slab || x >= edge ? p.after : p.before)
  const at = (sx: number, sy: number, c: number) => {
    const x = Math.min(W - 1, Math.max(0, sx))
    const y = Math.min(H - 1, Math.max(0, sy))
    const x0 = Math.floor(x)
    const y0 = Math.floor(y)
    const x1 = Math.min(W - 1, x0 + 1)
    const y1 = Math.min(H - 1, y0 + 1)
    const fx = x - x0
    const fy = y - y0
    const s = src(x)
    const v = (a: number, b: number) => s[(b * W + a) * 4 + c]
    return (v(x0, y0) * (1 - fx) + v(x1, y0) * fx) * (1 - fy) + (v(x0, y1) * (1 - fx) + v(x1, y1) * fx) * fy
  }
  for (let v = 0; v < h; v++) {
    const py = v + 0.5
    const cy = py < R ? R : py > h - R ? h - R : py
    for (let u = 0; u < w; u++) {
      const px = u + 0.5
      const cx = px < R ? R : !l.slab && px > w - R ? w - R : px
      const dx = px - cx
      const dy = py - cy
      let d: number
      let nx = 0
      let ny = 0
      if (dx !== 0 && dy !== 0) {
        const len = Math.hypot(dx, dy)
        d = R - len
        nx = -dx / len
        ny = -dy / len
      } else if (l.slab) {
        d = px
        nx = 1
      } else {
        d = Math.min(px, w - px, py, h - py)
        if (d === px) nx = 1
        else if (d === w - px) nx = -1
        else ny = d === py ? 1 : -1
      }
      if (d <= -0.5) continue
      const k = (v * w + u) * 4
      const f = rimShift(d, rim, l.amp)
      if (f < 0.02) {
        const x = Math.min(W - 1, Math.max(0, X + u))
        const y = Math.min(H - 1, Math.max(0, Y + v))
        const s = src(x)
        const i = (y * W + x) * 4
        out[k] = s[i]
        out[k + 1] = s[i + 1]
        out[k + 2] = s[i + 2]
      } else {
        for (let c = 0; c < 3; c++) {
          const g = f * (1 + SPLIT * (1 - c))
          out[k + c] = at(X + u + nx * g, Y + v + ny * g, c)
        }
      }
      out[k + 3] = d < 0.5 ? (d + 0.5) * 255 : 255
    }
  }
  return { w, h, data: out }
}

export function drawLens(cv: HTMLCanvasElement, p: RasterPair, l: Lens): void {
  const px = lensPixels(p, l)
  if (cv.width !== px.w) cv.width = px.w
  if (cv.height !== px.h) cv.height = px.h
  const g = cv.getContext('2d')
  if (!g) return
  const img = g.createImageData(px.w, px.h)
  img.data.set(px.data)
  g.putImageData(img, 0, 0)
}

const WINDOW_PAD = 9
/** 收到文字之前还留的缝 */
const TEXT_GAP = 1.5

/** 一处改动四边各留余量；碰到旁边的文字就把那一边收到文字之前——窗口不把一个字切成两半 */
function padded(b: FracBox, texts: readonly FracBox[], W: number, H: number): [number, number, number, number] {
  const o = [b[0] * W, b[1] * H, (b[0] + b[2]) * W, (b[1] + b[3]) * H]
  const m = [WINDOW_PAD, WINDOW_PAD, WINDOW_PAD, WINDOW_PAD]
  for (const t of texts) {
    const x = [t[0] * W, t[1] * H, (t[0] + t[2]) * W, (t[1] + t[3]) * H]
    if (x[0] >= o[2] + WINDOW_PAD || x[2] <= o[0] - WINDOW_PAD || x[1] >= o[3] + WINDOW_PAD || x[3] <= o[1] - WINDOW_PAD) continue
    // 它在哪一侧隔得最开，就收哪一边；与改动本身重叠的（改的就是它）不收
    const gap = [o[0] - x[2], o[1] - x[3], x[0] - o[2], x[1] - o[3]]
    const i = gap.indexOf(Math.max(...gap))
    if (gap[i] >= 0) m[i] = Math.min(m[i], Math.max(0, gap[i] - TEXT_GAP))
  }
  return [Math.max(0, o[0] - m[0]), Math.max(0, o[1] - m[1]), Math.min(W, o[2] + m[2]), Math.min(H, o[3] + m[3])]
}

type Edges = [number, number, number, number]
const overlaps = (a: Edges, b: Edges) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]
const contains = (a: Edges, b: Edges) => a[0] <= b[0] && a[1] <= b[1] && a[2] >= b[2] && a[3] >= b[3]
const union = (a: Edges, b: Edges): Edges => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]

/**
 * 两扇重叠的窗并成外接矩形。外接框比两扇原来占的地方大，可能新切到原本避开了的字：
 * 那样的字整个收进窗里（收不回去——往回缩会切掉改动本身）。原来哪扇窗就压着的字（改的就是它）不管。
 */
function merged(a: Edges, b: Edges, texts: readonly Edges[]): Edges {
  let m = union(a, b)
  for (;;) {
    const t = texts.find((t) => overlaps(t, m) && !contains(m, t) && !overlaps(t, a) && !overlaps(t, b))
    if (!t) return m
    m = union(m, t)
  }
}

/** 改动处的窗口（CSS px）：重叠的并成一扇；量不出大小的框丢掉 */
export function lensWindows(boxes: readonly FracBox[], texts: readonly FracBox[], W: number, H: number): Rect[] {
  const r = boxes
    .filter((b) => b.every(Number.isFinite) && b[2] >= 0 && b[3] >= 0)
    .map((b) => padded(b, texts, W, H))
    .filter((q) => q[2] - q[0] >= 1 && q[3] - q[1] >= 1)
  // 文字框（留缝、不出画框），并窗时用
  const words = texts.map(
    (t): Edges => [
      Math.max(0, t[0] * W - TEXT_GAP),
      Math.max(0, t[1] * H - TEXT_GAP),
      Math.min(W, (t[0] + t[2]) * W + TEXT_GAP),
      Math.min(H, (t[1] + t[3]) * H + TEXT_GAP),
    ],
  )
  for (let i = 0; i < r.length; i++) {
    for (let j = i + 1; j < r.length; j++) {
      const a = r[i]
      const b = r[j]
      if (!overlaps(a, b)) continue
      r[i] = merged(a, b, words)
      r.splice(j, 1)
      // 变大之后可能又碰到前面的：从头再来
      i = -1
      break
    }
  }
  return r.map((q) => ({ x: q[0], y: q[1], w: q[2] - q[0], h: q[3] - q[1] }))
}

/** 窗口占画框的面积比（窗口互不重叠） */
export const coverage = (rects: readonly Rect[], W: number, H: number): number => rects.reduce((s, r) => s + r.w * r.h, 0) / Math.max(1, W * H)
