import type { CanvasObject, PanelRotation } from '@/types/document'
import { isLinear, isSegmentPath, objectRotation, rotateVec } from '@/types/document'

export interface Rect {
  x: number
  y: number
  w: number
  h: number
}

export const rectOf = (o: CanvasObject): Rect => ({ x: o.x, y: o.y, w: o.w, h: o.h })

/**
 * 对象在页面上实际占的轴对齐包围盒：面板的 x/y/w/h 已是旋转后的盒；text/arrow/shape 的
 * x/y/w/h 是未旋转的盒，任意角度 `rotationDeg` 要绕中心转出来再取外接矩形。
 */
export function visualBounds(o: CanvasObject): Rect {
  const deg = objectRotation(o)
  if (!deg) return rectOf(o)
  const rad = (deg * Math.PI) / 180
  const c = Math.abs(Math.cos(rad))
  const s = Math.abs(Math.sin(rad))
  const w = o.w * c + o.h * s
  const h = o.w * s + o.h * c
  return { x: o.x + o.w / 2 - w / 2, y: o.y + o.h / 2 - h / 2, w, h }
}

/** 一组盒（对象本身或 `visualBounds` 取出的盒）的并 */
export function boundsOf(objs: readonly Rect[]): Rect | null {
  if (!objs.length) return null
  const x = Math.min(...objs.map((o) => o.x))
  const y = Math.min(...objs.map((o) => o.y))
  const x2 = Math.max(...objs.map((o) => o.x + o.w))
  const y2 = Math.max(...objs.map((o) => o.y + o.h))
  return { x, y, w: x2 - x, h: y2 - y }
}

export function rectsIntersect(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y
}

/* -------------------------------------------------------------------------- */
/*  吸附：候选线 = 页面边/中线 + 其他对象三线 + 用户参考线                       */
/* -------------------------------------------------------------------------- */

export interface SnapCandidates {
  xs: number[]
  ys: number[]
}

/** 吸附目标开关；页面边与中线始终参与，它们是版面本身的骨架 */
export interface SnapTargets {
  objects: boolean
  guides: boolean
  grid: boolean
  gridSize: number
}

export function snapCandidates(
  objs: CanvasObject[],
  exclude: ReadonlySet<string>,
  page: { w: number; h: number },
  guides: { axis: 'x' | 'y'; pos: number }[] = [],
  targets: SnapTargets = { objects: true, guides: true, grid: false, gridSize: 10 },
): SnapCandidates {
  const xs = [0, page.w / 2, page.w]
  const ys = [0, page.h / 2, page.h]
  if (targets.objects) {
    for (const o of objs) {
      if (exclude.has(o.id) || o.hidden) continue
      // 旋转过的标注取转出来的外接框：吸的是屏幕上看得见的边，不是未旋转盒那几条不存在的线
      const b = visualBounds(o)
      xs.push(b.x, b.x + b.w / 2, b.x + b.w)
      ys.push(b.y, b.y + b.h / 2, b.y + b.h)
    }
  }
  if (targets.guides) for (const g of guides) (g.axis === 'x' ? xs : ys).push(g.pos)
  if (targets.grid && targets.gridSize > 0) {
    for (let v = 0; v <= page.w + 1e-6; v += targets.gridSize) xs.push(v)
    for (let v = 0; v <= page.h + 1e-6; v += targets.gridSize) ys.push(v)
  }
  return { xs, ys }
}

function nearest(v: number, candidates: number[], tol: number): number | null {
  let best: number | null = null
  let bestD = tol
  for (const c of candidates) {
    const d = Math.abs(v - c)
    if (d < bestD) {
      bestD = d
      best = c
    }
  }
  return best
}

export interface SnapResult {
  dx: number
  dy: number
  guideXs: number[]
  guideYs: number[]
}

/**
 * 对拖动中的矩形做三线吸附（左/中/右 与 上/中/下），返回需要额外施加的位移。
 * 与 v1 一致：每个轴取第一个命中的边，命中即显示参考线。
 */
export function snapMove(rect: Rect, cands: SnapCandidates, tol: number): SnapResult {
  const res: SnapResult = { dx: 0, dy: 0, guideXs: [], guideYs: [] }
  for (const edge of [0, rect.w / 2, rect.w]) {
    const hit = nearest(rect.x + edge, cands.xs, tol)
    if (hit != null) {
      res.dx = hit - edge - rect.x
      res.guideXs.push(hit)
      break
    }
  }
  for (const edge of [0, rect.h / 2, rect.h]) {
    const hit = nearest(rect.y + edge, cands.ys, tol)
    if (hit != null) {
      res.dy = hit - edge - rect.y
      res.guideYs.push(hit)
      break
    }
  }
  return res
}

/* ---- 带元信息的候选线（ADR 0128 §一）：图内拖动用，画布对象层仍用上面的纯数字 ---- */

/** 候选线的语义类型；PR2 的「只配同类同边」、PR4 的反馈都读它 */
export type SnapKind =
  | 'frame'
  | 'axes'
  | 'colorbar'
  | 'legend'
  | 'xlabel'
  | 'ylabel'
  | 'title'
  | 'text'
  | 'figure'
  | 'page'
  | 'guide'
  | 'grid'
  | 'other'

/** 0/1/2 = 左中右（上中下）；整图 / 参考线这类没有「哪条边」的线是 null */
export type SnapEdge = 0 | 1 | 2

/** 一条候选线：`v` 是页面 mm 坐标，其余是它的出身（反馈与配对过滤用） */
export interface SnapLine {
  v: number
  kind: SnapKind
  edge: SnapEdge | null
  /** 线所属的面板（别的图的元素跨图对齐时用来指认「对方是谁」） */
  panelId?: string
  gid?: string
  /** 线所属元素在页面 mm 里的框（反馈用虚线框出它） */
  rect?: Rect
}

export interface SnapLineCandidates {
  xs: SnapLine[]
  ys: SnapLine[]
}

/** 被拖框的哪条边 / 吸到了哪条线 */
export interface SnapPick {
  selfEdge: SnapEdge
  line: SnapLine
}

/**
 * 吸住后保持（ADR 0128 §一）：一次手势一份，每轴记（自身锚点, 目标线在**本次手势候选表**里的下标）。
 * 用下标而不是浮点值：两条坐标相同的线是两条线。候选表在手势里必须是同一份数组。
 */
export interface SnapHold {
  x: { selfEdge: SnapEdge; idx: number; yielded?: boolean } | null
  y: { selfEdge: SnapEdge; idx: number; yielded?: boolean } | null
}

export function createSnapHold(): SnapHold {
  return { x: null, y: null }
}

export interface SnapNearestOptions {
  /** 档位，越小越优先；缺省全 0（只比距离） */
  rank?: (selfEdge: SnapEdge, line: SnapLine) => number
  /** 配对过滤：返回 false 的（自身边, 线）不参与 */
  pair?: (selfEdge: SnapEdge, line: SnapLine) => boolean
  /** 传了就吸住后保持，并被这次调用更新 */
  hold?: SnapHold
}

export interface SnapNearestResult extends SnapResult {
  /** 每轴胜出的一对；没吸上是 null */
  x: SnapPick | null
  y: SnapPick | null
}

/** 放开一对的距离 = 这个倍数 × 容差（2026-10-15 手感调试页上实拖后由 2 收到 1.75，ADR 0128） */
export const SNAP_HOLD_FACTOR = 1.75

/**
 * hold 的让位比例（ADR 0128 §一修订，2026-10-21 用户裁决）：已吸住一对时，若另一对（同档或更高档、
 * 且在容差内）的距离 < 被保持那一对当前距离的这个倍数，就让给更近的那条；其余情况 hold 照旧——
 * 两条线远近相近时不来回跳。前提：距离都是同一帧里「未吸附的原始框」到线的距离，所以可直接比。
 */
export const SNAP_HOLD_YIELD_RATIO = 0.25

/**
 * 三线吸附的「就近」版：左/中/右（上/中/下）里**离候选线最近**的那条边胜出，
 * 而不是按顺序第一个进入容差的。图内元素挨得近（相邻两行字、刻度与轴标题），
 * 按顺序取会让左边先吸到一条不相干的线上，想对齐的中线反而永远吸不到。
 *
 * X / Y 各自独立。容差内先比档位（`rank`）、同档比距离，再并列取表里靠前的。
 * 带 `hold` 时：上一帧吸着的那一对只要距离仍 < 1.75×容差就继续吸它，否则放开重挑。
 */
export function snapMoveNearest(
  rect: Rect,
  cands: SnapLineCandidates,
  tol: number,
  opts: SnapNearestOptions = {},
): SnapNearestResult {
  const { rank, pair, hold } = opts
  const pick = (
    start: number,
    size: number,
    lines: SnapLine[],
    axis: 'x' | 'y',
  ): { d: number; pick: SnapPick } | null => {
    const offs = [0, size / 2, size]
    const ok = (e: SnapEdge, l: SnapLine) => !pair || pair(e, l)
    type P = { d: number; r: number; idx: number; e: SnapEdge }
    const better = (c: P, cur: P | null) =>
      !cur || c.r < cur.r || (c.r === cur.r && Math.abs(c.d) < Math.abs(cur.d))
    // 被保持的那一对（仍在 1.75×容差内才算数）；让位对所有合格对判断，不只看总冠军（Codex P2）：
    // 档位更好但太远的一对不能遮住「档位不更差、且近到 0.25 倍以内」的另一对
    const held = hold?.[axis]
    const heldLine = held ? lines[held.idx] : undefined
    const heldD = held && heldLine && ok(held.selfEdge, heldLine) ? heldLine.v - (start + offs[held.selfEdge]) : null
    // 让位得来的 hold 是临时的：只在容差内保持（迟滞 1.75× 只给真正「吸住」的线），
    // 否则快速拖动时途经的一条无关线靠让位重新武装 1.75× 迟滞，把真正的目标挡在 0.25 倍之外
    const holdOk = heldD !== null && Math.abs(heldD) < tol * (held!.yielded ? 1 : SNAP_HOLD_FACTOR)
    const heldRank = holdOk && rank ? rank(held!.selfEdge, heldLine!) : 0
    let best: P | null = null
    let yieldTo: P | null = null
    for (const e of [0, 1, 2] as const) {
      for (let idx = 0; idx < lines.length; idx++) {
        const line = lines[idx]
        const d = line.v - (start + offs[e])
        if (Math.abs(d) >= tol || !ok(e, line)) continue
        const c: P = { d, r: rank ? rank(e, line) : 0, idx, e }
        if (better(c, best)) best = c
        if (
          holdOk &&
          (idx !== held!.idx || e !== held!.selfEdge) &&
          c.r <= heldRank &&
          Math.abs(d) < Math.abs(heldD!) * SNAP_HOLD_YIELD_RATIO &&
          better(c, yieldTo)
        )
          yieldTo = c
      }
    }
    if (holdOk && !yieldTo) return { d: heldD!, pick: { selfEdge: held!.selfEdge, line: heldLine! } }
    if (yieldTo) best = yieldTo
    if (hold) hold[axis] = best ? { selfEdge: best.e, idx: best.idx, ...(yieldTo ? { yielded: true } : {}) } : null
    return best && { d: best.d, pick: { selfEdge: best.e, line: lines[best.idx] } }
  }
  const res: SnapNearestResult = { dx: 0, dy: 0, guideXs: [], guideYs: [], x: null, y: null }
  const bx = pick(rect.x, rect.w, cands.xs, 'x')
  if (bx) {
    res.dx = bx.d
    res.guideXs.push(bx.pick.line.v)
    res.x = bx.pick
  }
  const by = pick(rect.y, rect.h, cands.ys, 'y')
  if (by) {
    res.dy = by.d
    res.guideYs.push(by.pick.line.v)
    res.y = by.pick
  }
  return res
}

/** 缩放时只吸附正在移动的那条边 */
export function snapEdge(value: number, cands: number[], tol: number): number | null {
  return nearest(value, cands, tol)
}

/* -------------------------------------------------------------------------- */
/*  对齐 / 分布                                                                */
/* -------------------------------------------------------------------------- */

export type AlignMode =
  | 'left'
  | 'hcenter'
  | 'right'
  | 'top'
  | 'vcenter'
  | 'bottom'
  | 'hdist'
  | 'vdist'
  | 'samew'
  | 'sameh'

export const ALIGN_NEEDS_THREE: AlignMode[] = ['hdist', 'vdist']

/**
 * 把对象**看得见的**外接框（`visualBounds`）对到参照框的某条边 / 中线，只平移 x/y。
 * 旋转过的标注 x/y/w/h 是未旋转的盒，直接拿它对齐会让可见图形偏出参照线（转 90° 的
 * 长条文字尤其明显）；未旋转对象的 `visualBounds` 就是它自己，结果与以前逐位相同。
 * `applyAlign` 与 `store/actions.alignIn` 共用这一处。
 */
export function alignOneVisual(o: CanvasObject, mode: AlignMode, box: Rect): void {
  const vb = visualBounds(o)
  if (mode === 'left') o.x += box.x - vb.x
  else if (mode === 'right') o.x += box.x + box.w - vb.w - vb.x
  else if (mode === 'hcenter') o.x += box.x + (box.w - vb.w) / 2 - vb.x
  else if (mode === 'top') o.y += box.y - vb.y
  else if (mode === 'bottom') o.y += box.y + box.h - vb.h - vb.y
  else if (mode === 'vcenter') o.y += box.y + (box.h - vb.h) / 2 - vb.y
}

/**
 * 就地对齐一组对象（会直接修改传入对象，供 immer draft 使用）。
 * 单选时以页面为基准框，多选时以选区包围盒为基准 —— 与 v1 行为一致。
 */
export function applyAlign(
  objs: CanvasObject[],
  mode: AlignMode,
  page: { w: number; h: number },
  primary?: CanvasObject,
): boolean {
  if (!objs.length) return false
  const box: Rect =
    objs.length === 1 ? { x: 0, y: 0, w: page.w, h: page.h } : boundsOf(objs.map(visualBounds))!
  const prim = primary ?? objs[objs.length - 1]

  if (mode === 'hdist' || mode === 'vdist') {
    if (objs.length < 3) return false
    const k = mode === 'hdist' ? 'x' : 'y'
    const s = mode === 'hdist' ? 'w' : 'h'
    // 量的是**看得见的**盒（旋转过的标注取转出来的外接框），写回时只平移 x/y
    const sorted = objs.slice().sort((a, b) => visualBounds(a)[k] - visualBounds(b)[k])
    const total = sorted.reduce((t, o) => t + visualBounds(o)[s], 0)
    const gap = (box[s] - total) / (sorted.length - 1)
    let cur = box[k]
    for (const o of sorted) {
      const vb = visualBounds(o)
      o[k] += cur - vb[k]
      cur += vb[s] + gap
    }
    return true
  }

  if (mode === 'samew' || mode === 'sameh') {
    for (const o of objs) {
      if (o === prim) continue
      const k = mode === 'samew' ? prim.w / o.w : prim.h / o.h
      o.w *= k
      // 面板与形状等比缩放，文字高度自适应
      if (o.type === 'panel') o.h *= k
      else if (mode === 'sameh') o.h = prim.h
    }
    return true
  }

  for (const o of objs) alignOneVisual(o, mode, box)
  return true
}

/**
 * 阅读顺序：先按行再按列，用于 (a)(b)(c) 自动编号与单图条。
 *
 * 行带 = 该行第一个（最靠上的）元素的纵向范围：后面元素的**中心**落在这条带里就算同一行，否则另起一行；
 * 行内按 x。没有 `h` 的元素（只有坐标）按 5mm 的带宽。旧写法拿两个元素的顶边差比 5mm，比较不具传递性，
 * 高矮不一的两张图（顶边差 > 5mm 但中心同行）会被排成「矮的在前」，上下叠放时也会和同行混序。
 */
export function readingOrder<T extends { x: number; y: number; h?: number }>(items: T[]): T[] {
  const byTop = items.slice().sort((a, b) => a.y - b.y || a.x - b.x)
  const rows: T[][] = []
  let bandEnd = -Infinity
  for (const it of byTop) {
    const center = it.y + (it.h ?? 0) / 2
    if (rows.length && center <= bandEnd) rows[rows.length - 1].push(it)
    else {
      rows.push([it])
      bandEnd = it.y + Math.max(it.h ?? 0, 5)
    }
  }
  return rows.flatMap((r) => r.sort((a, b) => a.x - b.x))
}

export type ResizeDir = 'nw' | 'ne' | 'sw' | 'se' | 'n' | 's' | 'e' | 'w'

export const ALL_DIRS: ResizeDir[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']

/** 某个对象给哪些缩放手柄（唯一出处；OverlaySvg 照此画，单测直接调） */
export function dirsFor(obj: CanvasObject): ResizeDir[] {
  // 文字只有「行长」一个自由度：横排是宽（东 / 西柄），竖排是高（北 / 南柄，ADR 0163）；
  // 另一边由内容撑开（横排的高、竖排的宽），不给柄
  if (obj.type === 'text') return obj.writingMode === 'vertical' ? ['n', 's'] : ['w', 'e']
  // 箭头与直线走端点手柄，不给包围盒缩放柄：侧边手柄丢弃竖直位移（掰不斜），
  // 还会把 0.01mm 的包围盒撑到 minH=2mm，凭空多出一个与线对不上的外框
  if (isLinear(obj)) return []
  // 线段路径（单个开放子路径、两个锚点）同理：只画两个端点手柄（`OverlaySvg.SegmentEndpoints`）
  if (isSegmentPath(obj)) return []
  return ALL_DIRS
}

/** 由手柄方向计算新矩形；proportional 时以变化较大的一维为准等比缩放 */
export function resizeRect(
  orig: Rect,
  dir: ResizeDir,
  dxMm: number,
  dyMm: number,
  proportional: boolean,
  minW = 3,
  minH = 2,
): Rect {
  const east = dir.includes('e')
  const west = dir.includes('w')
  const south = dir.includes('s')
  const north = dir.includes('n')

  let w = orig.w + (east ? dxMm : west ? -dxMm : 0)
  let h = orig.h + (south ? dyMm : north ? -dyMm : 0)
  w = Math.max(minW, w)
  h = Math.max(minH, h)

  if (proportional && (east || west) && (north || south)) {
    const k = Math.max(w / orig.w, h / orig.h)
    w = orig.w * k
    h = orig.h * k
  } else if (proportional && (east || west)) {
    h = orig.h * (w / orig.w)
  } else if (proportional && (north || south)) {
    w = orig.w * (h / orig.h)
  }

  return {
    x: west ? orig.x + (orig.w - w) : orig.x,
    y: north ? orig.y + (orig.h - h) : orig.y,
    w,
    h,
  }
}

/* -------------------------------------------------------------------------- */
/*  任意角度旋转（text / arrow / shape 的 rotationDeg）                          */
/* -------------------------------------------------------------------------- */

/**
 * 任意角度的向量旋转（度，顺时针、y 向下——与 CSS rotate 及面板那套 rotateVec 同向）。
 * 直角整数倍直接借道 rotateVec：`Math.cos(π/2)` 是 6.1e-17 而不是 0，那点残差会让
 * 「转过去再转回来」不再逐位还原，也会凭空多出一个与面板 90° 步进不完全相等的 90°。
 */
export function rotateVecDeg(x: number, y: number, deg: number): [number, number] {
  const q = ((deg % 360) + 360) % 360
  if (q % 90 === 0) return rotateVec(x, y, q as PanelRotation)
  const rad = (q * Math.PI) / 180
  const c = Math.cos(rad)
  const s = Math.sin(rad)
  return [x * c - y * s, x * s + y * c]
}

/**
 * 旋转角的规范形：(-180, 180]，顺时针为正，保留 0.1° 精度（属性页与旋转柄共用，
 * 落盘值只有这一种写法；270 与 -90 是同一个朝向，只存 -90）。
 * 0 返回 0（调用方据此删字段）；-180 归到 180。
 */
export function normalizeRotationDeg(deg: number): number {
  if (!Number.isFinite(deg)) return 0
  const r = Math.round(deg * 10) / 10
  let q = ((r % 360) + 360) % 360
  if (q > 180) q -= 360
  return q === 0 ? 0 : q
}

/**
 * 旋转柄拖动换算：指针相对旋转中心的方位角（度，正上方为 0、顺时针为正，y 向下坐标系）。
 */
export function pointerBearingDeg(cx: number, cy: number, px: number, py: number): number {
  return (Math.atan2(px - cx, -(py - cy)) * 180) / Math.PI
}

/** 旋转柄离选框顶边的屏幕距离（px，与缩放无关）与圆点命中半径；覆盖层与浮动栏的避让共用 */
export const ROTATE_KNOB_GAP = 22
export const ROTATE_KNOB_RADIUS = 8

/**
 * 旋转柄圆心相对对象中心的屏幕偏移（px）：未旋转时在正上方 `h/2 + GAP`，随对象顺时针转 `deg`。
 * 浮动栏据此把柄并进锚点，别压在柄上。
 */
export function rotateKnobCenterOffset(heightPx: number, deg: number): { dx: number; dy: number } {
  const [dx, dy] = rotateVecDeg(0, -(heightPx / 2 + ROTATE_KNOB_GAP), deg)
  return { dx, dy }
}

/** 旋转柄吸附：每 step 度一档（⇧ 的 15°）。 */
export const snapRotationDeg = (deg: number, step = 15): number => Math.round(deg / step) * step

/** 页面空间向量 → 对象局部空间（rotateVecDeg 的逆） */
export const unrotateVecDeg = (x: number, y: number, deg: number): [number, number] =>
  rotateVecDeg(x, y, -deg)

/** 被拖手柄「对面」的锚点：拖 e 锚在西边中点，拖 se 锚在西北角 */
function anchorOf(r: Rect, dir: ResizeDir): { x: number; y: number } {
  return {
    x: dir.includes('e') ? r.x : dir.includes('w') ? r.x + r.w : r.x + r.w / 2,
    y: dir.includes('s') ? r.y : dir.includes('n') ? r.y + r.h : r.y + r.h / 2,
  }
}

/**
 * 旋转对象缩放后的落位。resizeRect 在**局部系**里算新包围盒（x/y/w/h 恒为未旋转
 * 值），但包围盒中心一变，绕中心旋转的图形就会在屏幕上整体平移——手柄拖一下，
 * 图形先跳一段。这里把新包围盒挪到「被拖手柄对面那个锚点在页面上纹丝不动」的
 * 位置（Illustrator 语义）：
 *
 *   锚点局部坐标 A、旧中心 c0 → 锚点在页面上的位置 Aw = R(θ)·(A−c0) + c0；
 *   锚点相对新中心的偏移 d = A − c1（平移不改变它，所以可以拿 resizeRect 的
 *   原始输出算）→ 新中心 c' = Aw − R(θ)·d，x/y 由 c' 与新宽高反推。
 *
 * θ=0 直接返回 next：不走一遍浮点数学，行为与吸附结果逐位保持原样。
 */
export function anchoredRect(orig: Rect, next: Rect, dir: ResizeDir, deg: number): Rect {
  if (!deg) return next
  const a = anchorOf(orig, dir)
  const c0 = { x: orig.x + orig.w / 2, y: orig.y + orig.h / 2 }
  const c1 = { x: next.x + next.w / 2, y: next.y + next.h / 2 }
  const [ax, ay] = rotateVecDeg(a.x - c0.x, a.y - c0.y, deg)
  const [dx, dy] = rotateVecDeg(a.x - c1.x, a.y - c1.y, deg)
  return {
    x: c0.x + ax - dx - next.w / 2,
    y: c0.y + ay - dy - next.h / 2,
    w: next.w,
    h: next.h,
  }
}

/**
 * 端点拖拽的屏幕位移 → 局部位移。
 *
 * 线状对象的包围盒是由两个端点现算出来的，旋转又绕包围盒中心——拖动一端时支点
 * 自己也在动（另一端在屏幕上同样会挪），所以「把位移反旋转回局部系」并不能让
 * 端点跟住指针，误差和不反旋转一样大（都是半个角）。解可见位置方程
 * W(P) = F + (R+I)·(P−F)/2 得 P = P₀ + 2(R+I)⁻¹·δ，而 2(R+I)⁻¹ 正好是
 * R(−θ/2)/cos(θ/2)：绕回半个角，再放大 1/cos(θ/2)。
 *
 * θ→180° 时 (R+I) 退化（两端在屏幕上重合，端点根本不可能跟住指针，这是
 * 「包围盒 + rotationDeg」这套模型的固有极限），退回纯反旋转保住方向。
 */
export function endpointDelta(dx: number, dy: number, deg: number): [number, number] {
  if (!deg) return [dx, dy]
  const half = (((deg % 360) + 360) % 360) / 2
  const c = Math.cos((half * Math.PI) / 180)
  if (Math.abs(c) < 1e-6) return unrotateVecDeg(dx, dy, deg)
  const [x, y] = rotateVecDeg(dx, dy, -half)
  return [x / c, y / c]
}
