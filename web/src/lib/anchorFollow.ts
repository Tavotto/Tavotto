import { boundsOf, visualBounds, type Rect } from '@/lib/geometry'
import { canvasPanelCrop } from '@/lib/panelTransform'
import { pathToMm, type MmNode } from '@/lib/pathEdit'
import { fitPathBox, rotateAbout as turn } from '@/lib/pathGeom'
import { objectRotation } from '@/types/document'
import type { AgentAnchorRole, ArrowObject, CanvasObject, PanelObject, PathNode, PathObject } from '@/types/document'

/**
 * 引线跟随（ADR 0208 §六、ADR 0223 §二之二 第 5 条）：对象移动 / 改尺寸之后，锚在它上面的箭头、连接线、标签跟着重新对准。
 *
 * 与后端 `engine/anchorfollow.py` 严格同源，黄金样本 `tests/golden/anchor_follow_vectors.json`；规则的全文写在后端那份的开头：
 * 目标上的锚点移动了多少，端点就移动多少；用户手动挪过的偏移因此保留。
 */
type XY = readonly [number, number]
const EPS = 1e-6

const POINTS: Record<string, XY> = {
  nw: [0, 0], n: [0.5, 0], ne: [1, 0],
  w: [0, 0.5], center: [0.5, 0.5], e: [1, 0.5],
  sw: [0, 1], s: [0.5, 1], se: [1, 1],
}

/** 要写的几何字段；`undefined` = 去掉这个键 */
export type FollowPatch = Partial<Record<'x' | 'y' | 'w' | 'h' | 'rotationDeg' | 'start' | 'end' | 'subpaths', unknown>>
const GEOMETRY = ['x', 'y', 'w', 'h', 'rotationDeg', 'start', 'end', 'subpaths'] as const

export interface FollowOptions {
  /** 这一步里自己几何也被改过的对象 */
  own?: ReadonlySet<string>
  /** 调用方点名放好的对象，一律不碰 */
  fixed?: ReadonlySet<string>
  /** 同一次手势里先前跟随过的：目标回到原位时把它们也放回原位 */
  restore?: ReadonlySet<string>
}

const entriesOf = (o: CanvasObject | undefined): AgentAnchorRole[] =>
  Array.isArray(o?.anchor?.anchors) ? o.anchor.anchors.filter((e) => !!e && typeof e === 'object') : []

const inGroup = (o: CanvasObject, gid: string) => o.groupId === gid || !!o.groupPath?.includes(gid)

/** 一条锚点指向的对象 id；组 = 组里不是引线 / 标签的成员（全是的话就取全部） */
export function anchorTargetIds(e: AgentAnchorRole, objects: readonly CanvasObject[]): string[] {
  if (e.item) {
    const gid = e.item.group
    if (typeof gid === 'string') {
      const members = objects.filter((o) => inGroup(o, gid))
      const solid = members.filter((o) => !entriesOf(o).length)
      return (solid.length ? solid : members).map((o) => o.id)
    }
    const id = typeof e.item.id === 'string' ? e.item.id : e.item.local_id
    return typeof id === 'string' ? [id] : []
  }
  const id = e.panel?.id ?? e.element?.panel ?? e.data?.panel
  return typeof id === 'string' ? [id] : []
}

const at = (b: Rect, point: string | undefined): XY => {
  const [px, py] = POINTS[point ?? 'center'] ?? POINTS.center
  return [b.x + px * b.w, b.y + py * b.h]
}

const rotateAbout = (p: XY, c: XY, deg: number): XY => (deg ? turn([p[0], p[1]], [c[0], c[1]], deg) : p)

/** 没转没翻的子图：未裁剪时的完整显示框（与 `elementGeom.panelFullRect` 同一条；那边连着界面模块，store 不引） */
function fullRect(p: PanelObject): Rect {
  const c = canvasPanelCrop(p)
  if (!c) return { x: p.x, y: p.y, w: p.w, h: p.h }
  return { x: p.x - (c.x / c.w) * p.w, y: p.y - (c.y / c.h) * p.h, w: p.w / c.w, h: p.h / c.h }
}

const isTurned = (p: PanelObject) => !!p.rotation || !!p.flipH || !!p.flipV

/** 子图里的一点 `p`（改前的页面坐标）随子图移动 / 缩放的位移 */
function shiftInPanel(a: PanelObject, b: PanelObject, p: XY): XY {
  if ((a.rotation || 0) !== (b.rotation || 0) || !!a.flipH !== !!b.flipH || !!a.flipV !== !!b.flipV) return [0, 0]
  if (isTurned(a)) {
    if (Math.abs(a.w - b.w) > EPS || Math.abs(a.h - b.h) > EPS) return [0, 0]
    return [b.x - a.x, b.y - a.y]
  }
  const fa = fullRect(a)
  const fb = fullRect(b)
  if (fa.w <= 0 || fa.h <= 0) return [0, 0]
  return [fb.x + ((p[0] - fa.x) / fa.w) * fb.w - p[0], fb.y + ((p[1] - fa.y) / fa.h) * fb.h - p[1]]
}

const centerOf = (o: Rect): XY => [o.x + o.w / 2, o.y + o.h / 2]

/** 单落点对象（文字、形状）贴在锚点上的那一点（页面 mm，转过的按转过的算）。
 *  旧锚点没记 `attach`：文字按对齐方向认左 / 右 / 中，别的取中心。 */
function attachPoint(o: CanvasObject, e: AgentAnchorRole): XY {
  let name = e.attach
  if (!name || !(name in POINTS)) {
    name = o.type !== 'text' || o.align === 'center' ? 'center' : o.align === 'right' ? 'e' : 'w'
  }
  return rotateAbout(at(o, name), centerOf(o), objectRotation(o))
}

/** 形状中心与目标中心差多少以内算「原来居中」（mm） */
const CENTERED = 0.05

/** 画在目标里面的形状的新位置（`a` / `b` = 目标改前 / 改后的外接框）；不在里面 = null。规则见后端 `anchorfollow` 开头 */
function placeInside(o: CanvasObject, base: CanvasObject, a: Rect, b: Rect): { x: number; y: number } | null {
  const c = centerOf(base)
  if (!(a.x + EPS < c[0] && c[0] < a.x + a.w - EPS && a.y + EPS < c[1] && c[1] < a.y + a.h - EPS)) return null
  const axis = (mid: number, pos: number, size: number, a0: number, a1: number, b0: number, b1: number) => {
    if (Math.abs(mid - (a0 + a1 / 2)) <= CENTERED) return round(mid + (b0 + b1 / 2) - (a0 + a1 / 2) - size / 2, 6)
    // 两条边同向 = 整体移动，跟挪得少的那边；否则只是改尺寸，不动
    const lo = b0 - a0
    const hi = b0 + b1 - (a0 + a1)
    return round(pos + (lo * hi <= 0 ? 0 : Math.abs(hi) < Math.abs(lo) ? hi : lo), 6)
  }
  return { x: axis(c[0], base.x, o.w, a.x, a.w, b.x, b.w), y: axis(c[1], base.y, o.h, a.y, a.h, b.y, b.h) }
}

function arrowEnds(o: ArrowObject): [XY, XY] {
  const one = (p: { rx: number; ry: number }) => rotateAbout([o.x + p.rx * o.w, o.y + p.ry * o.h], centerOf(o), objectRotation(o))
  return [one(o.start), one(o.end)]
}

interface LineNode { p: XY; in: XY; out: XY; smooth: boolean }

/** 一条不闭合的连接线的节点（页面 mm，转过的按转过的算）；别的路径回 null */
function lineNodes(o: PathObject): LineNode[] | null {
  const subs = pathToMm(o)
  if (subs.length !== 1 || subs[0].closed || subs[0].nodes.length < 2) return null
  const c = centerOf(o)
  const deg = objectRotation(o)
  return subs[0].nodes.map((n: MmNode) => ({
    p: rotateAbout(n.p, c, deg), in: rotateAbout(n.in, c, deg), out: rotateAbout(n.out, c, deg), smooth: n.smooth === true,
  }))
}

const round = (v: number, n: number) => Number(v.toFixed(n))

function frameOf(pts: readonly XY[]): { box: Rect; rel: (p: XY) => [number, number] } {
  const xs = pts.map((p) => p[0])
  const ys = pts.map((p) => p[1])
  const x = Math.min(...xs)
  const y = Math.min(...ys)
  const w = Math.max(...xs) - x
  const h = Math.max(...ys) - y
  return {
    box: { x: round(x, 6), y: round(y, 6), w: round(w, 6), h: round(h, 6) },
    rel: (p) => [w > 1e-9 ? round((p[0] - x) / w, 9) : 0.5, h > 1e-9 ? round((p[1] - y) / h, 9) : 0.5],
  }
}

const near = (p: XY, q: XY) => Math.abs(p[0] - q[0]) < 1e-3 && Math.abs(p[1] - q[1]) < 1e-3

/** 两端位移 → 每个节点的位移，保持连接线原来的走法（折线仍是直角、括号仍是平的）。`ya` / `yb` = 两端锚点改前的 y */
function nodeShifts(nodes: LineNode[], da: XY, db: XY, ya: number, yb: number): XY[] {
  const n = nodes.length
  const p = nodes.map((m) => m.p)
  if (n === 3) {
    if (near(p[1], [p[2][0], p[0][1]])) return [da, [db[0], da[1]], db] // 先横后竖
    if (near(p[1], [p[0][0], p[2][1]])) return [da, [da[0], db[1]], db] // 先竖后横
  }
  if (n === 4 && near(p[1], [p[0][0], p[2][1]]) && near(p[2], [p[3][0], p[1][1]]) && Math.abs(p[0][1] - p[3][1]) < 1e-3) {
    // 括号：横线贴着两个锚点里更靠外的那个
    const pick = p[1][1] < p[0][1] ? Math.min : Math.max
    const dy = pick(ya + da[1], yb + db[1]) - pick(ya, yb)
    return [[da[0], dy], [da[0], dy], [db[0], dy], [db[0], dy]]
  }
  return p.map((_, k): XY => [da[0] + ((db[0] - da[0]) * k) / (n - 1), da[1] + ((db[1] - da[1]) * k) / (n - 1)])
}

/** `引线 id → 要写的几何字段`；没有要动的回空表 */
export function anchorFollow(
  before: readonly CanvasObject[],
  after: readonly CanvasObject[],
  { own, fixed, restore }: FollowOptions = {},
): Map<string, FollowPatch> {
  const out = new Map<string, FollowPatch>()
  // 拖动的每一帧都经过这里：没有带锚点的对象时立刻返回
  if (!after.some((o) => entriesOf(o).length)) return out
  const was = new Map(before.map((o) => [o.id, o]))
  const now = new Map(after.map((o) => [o.id, o]))
  const done = new Set<string>()
  const busy = new Set<string>()

  const current = (id: string): CanvasObject => ({ ...now.get(id)!, ...out.get(id) }) as CanvasObject

  /** 位移与改前的锚点；目标不在了 = null。`place` = 引线这一端改前的位置 */
  const shift = (e: AgentAnchorRole, place: XY): { d: XY; p: XY } | null => {
    const ids = anchorTargetIds(e, after).filter((t) => was.has(t) && now.has(t))
    if (!ids.length) return null
    ids.forEach(visit)
    const a = ids.map((t) => was.get(t)!)
    const b = ids.map(current)
    if (e.item || e.panel) {
      const point = (e.item ?? e.panel)!.point
      const p = at(boundsOf(a.map(visualBounds))!, point)
      const q = at(boundsOf(b.map(visualBounds))!, point)
      return { d: [q[0] - p[0], q[1] - p[1]], p }
    }
    if (a[0].type !== 'panel' || b[0].type !== 'panel') return null
    const off = e.offset_mm ?? [0, 0]
    const p: XY = [place[0] - off[0], place[1] - off[1]]
    return { d: shiftInPanel(a[0], b[0], p), p }
  }

  function visit(id: string): void {
    if (done.has(id) || busy.has(id)) return
    busy.add(id)
    const o = now.get(id)!
    const base = was.get(id)
    if (base && entriesOf(o).length && !fixed?.has(id) && !o.locked) {
      const got = solve(o, base)
      if (got) out.set(id, got)
    }
    busy.delete(id)
    done.add(id)
  }

  const back = (base: CanvasObject): FollowPatch | null =>
    restore?.has(base.id) ? Object.fromEntries(GEOMETRY.map((k) => [k, (base as unknown as Record<string, unknown>)[k]])) : null

  function solve(o: CanvasObject, base: CanvasObject): FollowPatch | null {
    const entries = entriesOf(o)
    const nodes = base.type === 'path' ? lineNodes(base) : null
    const asNodes = entries.filter((e) => e.role === 'node')
    let ends: XY[]
    let pair: (AgentAnchorRole | undefined)[]
    if (base.type === 'arrow') {
      ends = arrowEnds(base)
      pair = [entries.findLast((e) => e.role === 'from'), entries.findLast((e) => e.role === 'to')]
    } else if (nodes && asNodes.length === 2) {
      ends = [nodes[0].p, nodes[nodes.length - 1].p]
      pair = asNodes // 首尾两端，按记下的先后
    } else {
      const s = shift(entries[0], attachPoint(base, entries[0]))
      if (!s || own?.has(o.id)) return null
      const ids = anchorTargetIds(entries[0], after).filter((t) => was.has(t) && now.has(t))
      if (entries[0].item && (base.type === 'shape' || base.type === 'path') && !ids.some((t) => (was.get(t) as { frameBox?: unknown }).frameBox)) {
        const a = boundsOf(ids.map((t) => visualBounds(was.get(t)!)))!
        const b = boundsOf(ids.map((t) => visualBounds(current(t))))!
        const got = placeInside(o, base, a, b)
        if (got) {
          const still = (['x', 'y', 'w', 'h'] as const).every((k) => Math.abs(a[k] - b[k]) < EPS)
          return still || (Math.abs(got.x - base.x) < EPS && Math.abs(got.y - base.y) < EPS) ? back(base) : got
        }
      }
      if (Math.abs(s.d[0]) < EPS && Math.abs(s.d[1]) < EPS) return back(base)
      return { x: round(base.x + s.d[0], 6), y: round(base.y + s.d[1], 6) }
    }

    const shifts = pair.map((e, k) => (e ? shift(e, ends[k]) : null))
    if (!shifts.some((s) => s && Math.max(Math.abs(s.d[0]), Math.abs(s.d[1])) >= EPS)) return back(base)
    // 引线自己也被改过、而这一端没有活着的目标：以它自己被放到的位置为准
    let moved = ends
    if (own?.has(o.id)) {
      const mine = { ...base, x: o.x, y: o.y, w: o.w, h: o.h } as CanvasObject
      if (mine.type === 'arrow') moved = arrowEnds(mine)
      else {
        const m = lineNodes(mine as PathObject) ?? nodes!
        moved = [m[0].p, m[m.length - 1].p]
      }
    }
    const d = shifts.map((s, k): XY => s?.d ?? [moved[k][0] - ends[k][0], moved[k][1] - ends[k][1]])
    if (!nodes) {
      const pts = ends.map((p, k): XY => [p[0] + d[k][0], p[1] + d[k][1]])
      const { box, rel } = frameOf(pts)
      const [a, b] = pts.map(rel)
      return { ...box, start: { rx: a[0], ry: a[1] }, end: { rx: b[0], ry: b[1] }, rotationDeg: undefined }
    }
    const ys = shifts.map((s, k) => s?.p[1] ?? ends[k][1])
    const each = nodeShifts(nodes, d[0], d[1], ys[0], ys[1])
    const plus = (q: XY, v: XY): [number, number] => [q[0] + v[0], q[1] + v[1]]
    const made = nodes.map((m, k): PathNode => ({
      p: plus(m.p, each[k]),
      ...(near(m.in, m.p) ? {} : { in: plus(m.in, each[k]) }),
      ...(near(m.out, m.p) ? {} : { out: plus(m.out, each[k]) }),
      ...(m.smooth ? { smooth: true as const } : {}),
    }))
    // 节点已经在页面坐标里（旋转算进去了），所以按不旋转收框
    const fit = fitPathBox([{ closed: false, nodes: made }], 0, [0, 0])!
    const r6 = (q: readonly [number, number]): [number, number] => [round(q[0], 6), round(q[1], 6)]
    return {
      x: round(fit.x, 6), y: round(fit.y, 6), w: round(fit.w, 6), h: round(fit.h, 6),
      subpaths: fit.subpaths.map((sp) => ({
        closed: sp.closed,
        nodes: sp.nodes.map((n) => ({ ...n, p: r6(n.p), ...(n.in ? { in: r6(n.in) } : {}), ...(n.out ? { out: r6(n.out) } : {}) })),
      })),
      rotationDeg: undefined,
    }
  }

  for (const id of now.keys()) visit(id)
  return out
}

/** 把跟随结果写进草稿（只写真的变了的字段） */
export function applyFollow(objects: CanvasObject[], patches: ReadonlyMap<string, FollowPatch>): void {
  if (!patches.size) return
  for (const o of objects) {
    const p = patches.get(o.id)
    if (!p) continue
    const rec = o as unknown as Record<string, unknown>
    for (const [k, v] of Object.entries(p)) {
      if (v === undefined) delete rec[k]
      else if (JSON.stringify(rec[k]) !== JSON.stringify(v)) rec[k] = v
    }
  }
}

const GEOMETRY_KEYS = GEOMETRY as readonly string[]

/** 这一步里自己几何被改过的带锚点对象（`next` 里引用没换的不用比） */
export function selfMoved(before: readonly CanvasObject[], next: readonly CanvasObject[]): string[] {
  const was = new Map(before.map((o) => [o.id, o]))
  return next
    .filter((o) => {
      const b = was.get(o.id) as unknown as Record<string, unknown> | undefined
      if (!b || !o.anchor || (b as unknown) === o) return false
      const n = o as unknown as Record<string, unknown>
      return GEOMETRY_KEYS.some((k) => b[k] !== n[k] && JSON.stringify(b[k]) !== JSON.stringify(n[k]))
    })
    .map((o) => o.id)
}

/**
 * 这个对象跟着**别的**对象走（活着的目标里没有这张面板、也没有落在它里面的）：拖这张面板时不按几何包含带走它，
 * 否则压在图上、指着图外对象的说明会被带离它指的东西（ADR 0208 §六）。
 */
export function followsElsewhere(o: CanvasObject, panelId: string, objects: readonly CanvasObject[], inside: (t: CanvasObject) => boolean): boolean {
  const ids = new Set(entriesOf(o).flatMap((e) => anchorTargetIds(e, objects)))
  const live = objects.filter((t) => ids.has(t.id))
  return live.length > 0 && !live.some((t) => t.id === panelId || inside(t))
}

/** 复制 / 粘贴 / 阵列：副本的锚点改指同一批里的副本；目标没一起复制的那一条去掉（副本不该跟着原件跑） */
export function remapAnchors(copies: CanvasObject[], ids: ReadonlyMap<string, string>, groups: ReadonlyMap<string, string>): void {
  for (const c of copies) {
    if (!c.anchor) continue
    const kept: AgentAnchorRole[] = []
    for (const e of entriesOf(c)) {
      const n = structuredClone(e)
      const spec = n.item ?? n.panel ?? n.element ?? n.data
      if (n.item) {
        const g = n.item.group
        if (typeof g === 'string') {
          if (!groups.has(g)) continue
          n.item.group = groups.get(g)
        } else {
          const id = n.item.id ?? n.item.local_id
          if (!id || !ids.has(id)) continue
          if (n.item.id) n.item.id = ids.get(id)
          else n.item.local_id = ids.get(id)
        }
      } else if (spec) {
        const key = n.panel ? 'id' : 'panel'
        const rec = spec as unknown as Record<string, string>
        if (!ids.has(rec[key])) continue
        rec[key] = ids.get(rec[key])!
      } else continue
      kept.push(n)
    }
    // 连接线的两端靠先后认，只剩一端就认不出是哪端
    const halfLine = kept.length === 1 && kept[0].role === 'node'
    if (kept.length && !halfLine) c.anchor = { ...c.anchor, anchors: kept }
    else delete c.anchor
  }
}
