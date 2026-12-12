import { msg } from '@/i18n'
import { visualBounds } from '@/lib/geometry'
import { findFreeSlot, PLACE_GAP, placePanelInPage } from '@/lib/panelPlacement'
import { useUiStore } from '@/store/uiStore'
import type { CanvasObject, PageSetup, PanelObject } from '@/types/document'

/**
 * 加图自动缩放（2026-12-11，维护者「可以，自动缩小吧」）：加进来的图**绝不压住已有的图**。
 * 这是纯画布摆放缩放，不碰页面尺寸、脚本侧图幅与字号；比 一键排版 简单得多——不对齐坐标轴、不统一字号、不看期刊规范。
 *
 * 顺序（`planFigureAdd`）：
 * 1. 原尺寸有空位 → 原样（与此前一致，`placePanelInPage` / `findFreeSlot`）；
 * 2. 没有 → 把**新图**等比缩进最好的空区（`bestFreeRect`）；空区够像样（≥ `USEFUL_SCALE`）才用；
 * 3. 没有像样的空区 → 把画布上的图重新排成一个装得进页面的简单网格（`retilePlan`），各保长宽比、只缩不放；
 *    和新图在**同一条历史**里（调用方在同一次 commit 里应用 `moves`），一步撤销全部还原；
 *    有任何不安全因素（`retileUnsafeReason`）就不重排：退到「缩进现有的任何空区」，再没有就是老行为（级联偏移）；
 * 拖放有落点：落点不压东西就原样；压住了才以落点为中心缩新图；**拖放从不重排**。
 */

type Box = { x: number; y: number; w: number; h: number }

/** 步骤 2 里「像样的空区」的下限：新图缩到 base 的这个比例以下就改走重排（重排可行时）。 */
export const USEFUL_SCALE = 0.6
/** 任何自动缩放都不缩过这个比例（再小等于看不见）。自动缩放的两个比例阈值都只在这里定义，要调只改这一处。 */
export const FLOOR_SCALE = 0.4

export interface AutoFitMove extends Box {
  id: string
}
export interface AutoFitPlan {
  box: Box
  /** 被重排的既有图（只有 `how === 'retiled'` 才非空），调用方在加图的同一次 commit 里应用 */
  moves: AutoFitMove[]
  how: 'free' | 'drop' | 'shrunk' | 'retiled' | 'fallback'
  /** 这次动作里最小的缩放（相对各自原尺寸，1 = 没缩）；没缩 = 1 */
  minScale: number
}

const EPS = 1e-6
const overlap = (a: Box, b: Box) => a.x < b.x + b.w - EPS && a.x + a.w > b.x + EPS && a.y < b.y + b.h - EPS && a.y + a.h > b.y + EPS

const isGrouped = (o: CanvasObject) => !!o.groupId || !!o.groupPath?.length

/**
 * 画布上的图能不能安全地重新排：返回 null = 可以；否则是不重排的原因（给测试 / 调试看，不进界面）。
 * 不动：锁定的、成组的、带裁剪的（裁出来的小图）、放在别的图里面的（面板盒互相重叠）、
 * 以及任何非面板对象的存在（标注 / 文字 / 箭头跟着图的位置才有意义）。隐藏的对象不算。
 */
export function retileUnsafeReason(objects: readonly CanvasObject[]): string | null {
  const vis = objects.filter((o) => !o.hidden)
  if (!vis.length) return 'empty'
  const panels: PanelObject[] = []
  for (const o of vis) {
    if (o.type !== 'panel') return 'annotation'
    if (o.locked) return 'locked'
    if (isGrouped(o)) return 'grouped'
    if (o.crop) return 'cropped'
    panels.push(o)
  }
  for (let i = 0; i < panels.length; i++)
    for (let j = i + 1; j < panels.length; j++) if (overlap(panels[i], panels[j])) return 'nested'
  return null
}

/** 可用区域（扣掉页面安全边距） */
function areaOf(page: Pick<PageSetup, 'w' | 'h' | 'margin'>): Box {
  const inset = page.margin && page.margin > 0 ? page.margin : 0
  const w = page.w - 2 * inset
  const h = page.h - 2 * inset
  return w > 0 && h > 0 ? { x: inset, y: inset, w, h } : { x: 0, y: 0, w: page.w, h: page.h }
}

/**
 * 页面可用区里最好的一块空区：每个已有对象外扩 `gap` 后当障碍，在压缩坐标网格上枚举全部空矩形，
 * 取放进去的缩放比最大的（并列取更靠上靠左）。`w × h` 是新图的原始尺寸。
 */
export function bestFreeRect(
  w: number,
  h: number,
  area: Box,
  occupied: Box[],
  gap = PLACE_GAP,
): (Box & { scale: number }) | null {
  const x0 = area.x
  const x1 = area.x + area.w
  const y0 = area.y
  const y1 = area.y + area.h
  const obst = occupied.map((o) => ({ x0: o.x - gap, y0: o.y - gap, x1: o.x + o.w + gap, y1: o.y + o.h + gap }))
  const cl = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi)
  const xs = [...new Set([x0, x1, ...obst.flatMap((o) => [cl(o.x0, x0, x1), cl(o.x1, x0, x1)])])].sort((a, b) => a - b)
  const ys = [...new Set([y0, y1, ...obst.flatMap((o) => [cl(o.y0, y0, y1), cl(o.y1, y0, y1)])])].sort((a, b) => a - b)
  const nx = xs.length - 1
  const ny = ys.length - 1
  // blocked[j][i]：压缩格 (i, j) 被障碍占着
  const blocked: number[][] = Array.from({ length: ny }, () => new Array(nx).fill(0))
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++) {
      const cx = (xs[i] + xs[i + 1]) / 2
      const cy = (ys[j] + ys[j + 1]) / 2
      if (obst.some((o) => cx > o.x0 + EPS && cx < o.x1 - EPS && cy > o.y0 + EPS && cy < o.y1 - EPS)) blocked[j][i] = 1
    }
  // 二维前缀和，O(1) 判一个格子范围是否全空
  const pre: number[][] = Array.from({ length: ny + 1 }, () => new Array(nx + 1).fill(0))
  for (let j = 0; j < ny; j++)
    for (let i = 0; i < nx; i++) pre[j + 1][i + 1] = pre[j][i + 1] + pre[j + 1][i] - pre[j][i] + blocked[j][i]
  const free = (i0: number, i1: number, j0: number, j1: number) =>
    pre[j1 + 1][i1 + 1] - pre[j0][i1 + 1] - pre[j1 + 1][i0] + pre[j0][i0] === 0
  let best: (Box & { scale: number }) | null = null
  for (let i0 = 0; i0 < nx; i0++)
    for (let i1 = i0; i1 < nx; i1++) {
      const rw = xs[i1 + 1] - xs[i0]
      for (let j0 = 0; j0 < ny; j0++)
        for (let j1 = j0; j1 < ny; j1++) {
          if (!free(i0, i1, j0, j1)) break
          const rh = ys[j1 + 1] - ys[j0]
          const scale = Math.min(1, rw / w, rh / h)
          if (scale <= 0) continue
          const better =
            !best ||
            scale > best.scale + EPS ||
            (Math.abs(scale - best.scale) <= EPS && (ys[j0] < best.y - EPS || (Math.abs(ys[j0] - best.y) <= EPS && xs[i0] < best.x - EPS)))
          if (better) best = { x: xs[i0], y: ys[j0], w: w * scale, h: h * scale, scale }
        }
    }
  return best
}

interface Item {
  id: string | null
  /** 该图在网格里最大能有的尺寸（只缩不放：不超过原尺寸 / 当前尺寸里较大的那个，保长宽比） */
  w: number
  h: number
  /** 阅读顺序键 */
  y: number
  x: number
  /** 缩放比的基准宽（相对原尺寸算缩放用） */
  baseW: number
}

/**
 * 重排成简单网格：行 × 列在 1..n 列里挑「最差的那张缩得最少」的（并列取总缩放更大的）；每张按格子等比缩、
 * 在格里居中；顺序 = 既有图按（上, 左）阅读顺序，新图排最后。返回 null = 缩过 `FLOOR_SCALE` 就不值得。
 */
function retilePlan(area: Box, items: Item[], gap = PLACE_GAP): { places: (Box & { scale: number })[]; minScale: number } | null {
  const n = items.length
  let best: { places: (Box & { scale: number })[]; min: number; sum: number } | null = null
  for (let cols = 1; cols <= n; cols++) {
    const rows = Math.ceil(n / cols)
    const cw = (area.w - (cols - 1) * gap) / cols
    const ch = (area.h - (rows - 1) * gap) / rows
    if (cw <= 0 || ch <= 0) continue
    const places = items.map((it, k) => {
      const s = Math.min(1, cw / it.w, ch / it.h)
      const w = it.w * s
      const h = it.h * s
      const c = k % cols
      const r = Math.floor(k / cols)
      return { x: area.x + c * (cw + gap) + (cw - w) / 2, y: area.y + r * (ch + gap) + (ch - h) / 2, w, h, scale: s }
    })
    const min = Math.min(...places.map((p) => p.scale))
    const sum = places.reduce((a, p) => a + p.scale, 0)
    if (!best || min > best.min + EPS || (Math.abs(min - best.min) <= EPS && sum > best.sum + EPS)) best = { places, min, sum }
  }
  if (!best || best.min < FLOOR_SCALE) return null
  return { places: best.places, minScale: best.min }
}

/**
 * 新图怎么摆（纯函数）。`nativeW × nativeH` 是新图的原始尺寸（mm）；`objects` 是当前画布的全部对象；
 * `at` = 拖放落点（mm）。「原尺寸」按 `placePanelInPage` 先缩进页面（2026-12-08 的既有裁决）。
 */
export function planFigureAdd(i: {
  nativeW: number
  nativeH: number
  page: Pick<PageSetup, 'w' | 'h' | 'margin'>
  objects: readonly CanvasObject[]
  at?: { x: number; y: number }
  /** false = 不重排已有的图（批量添加按自己的格子摆，重排会打乱它）；默认 true */
  allowRetile?: boolean
}): AutoFitPlan {
  const { nativeW, nativeH, page, objects, at } = i
  const visible = objects.filter((o) => !o.hidden)
  const occupied = visible.map(visualBounds)
  const base = placePanelInPage(nativeW, nativeH, page, at, [])
  const none = (box: Box, how: AutoFitPlan['how'], minScale = 1): AutoFitPlan => ({ box, moves: [], how, minScale })
  // 相对原始尺寸的缩放（新图的 base 已含「缩进页面」那一步，它不算这次自动缩放）
  const rel = (b: Box) => (base.w > 0 ? b.w / base.w : 1)

  if (at) {
    if (!occupied.some((o) => overlap(base, o))) return none(base, 'drop')
    // 落点压住别的图：缩小新图，并让它仍然盖着落点（放在哪一点还是用户说了算）；同一缩放下取离落点最近的不压图位置
    const STEP = 2
    for (let s = 0.95; s >= FLOOR_SCALE - EPS; s -= 0.05) {
      const w = base.w * s
      const h = base.h * s
      const loX = Math.max(0, at.x - w)
      const hiX = Math.min(at.x, page.w - w)
      const loY = Math.max(0, at.y - h)
      const hiY = Math.min(at.y, page.h - h)
      let best: Box | null = null
      let bestD = Infinity
      for (let x = loX; x <= hiX + EPS; x += STEP) {
        for (let y = loY; y <= hiY + EPS; y += STEP) {
          const d = Math.hypot(x + w / 2 - at.x, y + h / 2 - at.y)
          if (d >= bestD) continue
          const box = { x, y, w, h }
          if (!occupied.some((o) => overlap(box, o))) {
            best = box
            bestD = d
          }
        }
      }
      if (best) return none(best, 'shrunk', s)
    }
    // 落点本身就落在某张图里：用户是有意放在它上面的，照落点放、不挪；落点在空隙里却怎么缩都躲不开：放进画布里最大的空区（仍不重排）
    const onFigure = occupied.some((o) => at.x > o.x && at.x < o.x + o.w && at.y > o.y && at.y < o.y + o.h)
    if (!onFigure) {
      const near = bestFreeRect(base.w, base.h, areaOf(page), occupied, PLACE_GAP)
      if (near && near.scale >= FLOOR_SCALE - EPS) return none({ x: near.x, y: near.y, w: near.w, h: near.h }, 'shrunk', near.scale)
    }
    return none(base, 'drop')
  }

  if (!occupied.length) return none(base, 'free')
  const area = areaOf(page)
  const slot = findFreeSlot(base.w, base.h, area, occupied)
  if (slot) return none({ ...slot, w: base.w, h: base.h }, 'free')

  const rect = bestFreeRect(base.w, base.h, area, occupied)
  const safe = i.allowRetile !== false && retileUnsafeReason(objects) === null
  const need = safe ? USEFUL_SCALE : FLOOR_SCALE
  if (rect && rect.scale >= need - EPS) return none({ x: rect.x, y: rect.y, w: rect.w, h: rect.h }, 'shrunk', rect.scale)

  if (safe) {
    const figs = visible.filter((o): o is PanelObject => o.type === 'panel').sort((a, b) => a.y - b.y || a.x - b.x)
    const items: Item[] = figs.map((p) => {
      // 旋转 90° / 270° 的面板：w/h 已互换而 nativeW/nativeH 还是旋转前的——算上限时按旋转后的原生宽高
      const quarter = ((p.rotation ?? 0) / 90) % 2 !== 0
      const fit = placePanelInPage(quarter ? p.nativeH : p.nativeW, quarter ? p.nativeW : p.nativeH, page, undefined, [])
      const cap = Math.max(p.w, fit.w) / p.w
      return { id: p.id, w: p.w * cap, h: p.h * cap, y: p.y, x: p.x, baseW: p.w * cap }
    })
    items.push({ id: null, w: base.w, h: base.h, y: Infinity, x: Infinity, baseW: base.w })
    const tiled = retilePlan(area, items)
    if (tiled) {
      const moves: AutoFitMove[] = []
      let box: Box = base
      tiled.places.forEach((p, k) => {
        const id = items[k].id
        const b = { x: p.x, y: p.y, w: p.w, h: p.h }
        if (id) moves.push({ id, ...b })
        else box = b
      })
      // 缩放口径：每张相对「放进页面后的原尺寸」
      const minScale = Math.min(...tiled.places.map((p, k) => (p.w / (items[k].id ? figs.find((f) => f.id === items[k].id)!.w : base.w)) || 1), 1)
      return { box, moves, how: 'retiled', minScale }
    }
    if (rect && rect.scale >= FLOOR_SCALE - EPS) return none({ x: rect.x, y: rect.y, w: rect.w, h: rect.h }, 'shrunk', rect.scale)
  }
  // 老行为：缩一点找空位，再不行级联偏移（从不移动已有对象）
  const fb = placePanelInPage(nativeW, nativeH, page, undefined, occupied)
  return none(fb, 'fallback', rel(fb))
}

/** 自动缩放缩过东西：在顶栏胶囊里说出来（复用既有的「缩放 x% → y%」，`contextBar.layoutScale`）。 */
let noticeFor: string | null = null
/** `statusBefore`：加图的 commit 之前胶囊里的状态——commit 里换成「已进入多图排版」才算这一下刚切的 */
export function announceAutoFit(plan: AutoFitPlan, panelId: string, statusBefore: unknown, nativeW: number): void {
  noticeFor = null
  if (plan.how !== 'shrunk' && plan.how !== 'retiled') return
  // 提示里的比例 = 刚加的这张现在相对原尺寸的比例（与属性栏「缩放」同口径）；重排时各图比例不同，不报数字
  const pct = nativeW > 0 ? Math.round((plan.box.w / nativeW) * 100) : 100
  if (plan.how === 'shrunk' && pct >= 100) return
  noticeFor = panelId
  const scale =
    plan.how === 'retiled'
      ? msg('contextBar.layoutAutoFitRearranged', undefined, 'workspace')
      : msg('contextBar.layoutScale', { from: 100, to: pct }, 'workspace')
  const ui = useUiStore.getState()
  // 这一下刚把单图编辑切成多图排版：「已进入多图排版」留作主句，缩放说明放它下面一行灰字（胶囊是单槽位）
  if (ui.status !== statusBefore && ui.status?.key === 'fastEdit.enteredLayout') ui.setStatus(ui.status, 'info', { subline: scale })
  else ui.setStatus(scale, 'info')
}
/** 这张刚加的图是否已经说过「缩放了」（说过就不再用「已加入」盖掉那条单槽位提示） */
export const autoFitAnnounced = (panelId: string): boolean => noticeFor === panelId

/** 把重排的位置尺寸写进草稿（与加图在同一次 commit 里调） */
export function applyMoves(objects: CanvasObject[], moves: readonly AutoFitMove[]): void {
  for (const m of moves) {
    const o = objects.find((x) => x.id === m.id)
    if (!o) continue
    o.x = m.x
    o.y = m.y
    o.w = m.w
    o.h = m.h
  }
}
