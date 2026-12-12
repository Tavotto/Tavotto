/**
 * 面板序号 (a)(b)(c) 的落位（纯函数，不碰 store）。
 *
 * 锚点不是面板的可见框，而是图的「内容外框」`figure.ink_bbox`（含刻度标签，ADR 0161）：序号放在内容外面，
 * 压不到刻度数字。每个序号依次试三个候选，取第一个合格的：
 *   1. 上方外侧、与内容左缘对齐（期刊惯例）；
 *   2. 左侧外侧、与内容顶边对齐；
 *   3. 主坐标轴内左上，且避开 manifest 里所有元素的框（刻度、标题、图例、数据）。
 * 合格 = 在页边内、不压其他图的内容、不压已放的序号、不压画布上别的对象。
 * 之后同列取同一个 x、同行取同一个 y，对齐后再复核一遍碰撞，不合格的退回它自己的候选。
 *
 * 几何权威（ADR 0017）：manifest 只能是调用方经 `exactPanelManifest` 取来的；没有（位图、尚未渲染）= 传 null，
 * 这里不猜图内几何，只拿面板可见框当「内容」放在它外侧左上；全放不下时退回传入的原位置并标冲突。
 *
 * 序号尺寸是近似值，不是实测：与引擎 `quicklayout.py` 的 `lh = pt × PT_MM × 1.2`、`lw = pt × PT_MM × 0.6 × 3`
 * 同一口径（两处要一起改，否则一键排版与这里对「标签占多大」各说各的）。
 * **免费能力的模块，不放任何权益判断。**
 */
import type { Manifest } from '@/lib/api'
import { isElementHidden, panelFullRect } from '@/lib/elementGeom'
import { geomContains, geomHitsRect } from '@/lib/pathGeom'
import { contentToPageVec, panelContentTransform } from '@/lib/panelTransform'
import { MM_PER_PT } from '@/lib/units'
import { panelRotation, type PanelObject } from '@/types/document'

export interface MmRect {
  x: number
  y: number
  w: number
  h: number
}

/**
 * 序号锚点（左上角）离面板可见框最远多少 mm：一键排版（`applyPlanToDoc`）清理旧序号认的就是这个半径
 * （同源对 layout_arrange 的 golden 钉着 5 mm）。「序号」按钮的候选位置、对齐结果、旧序号清理都受它约束——
 * 否则按钮放的序号离图太远，之后再一键排版就清不掉、叠出两套。**不要在别处另抄这个数。**
 */
export const SUB_LABEL_CLEAR_MM = 5
/** 序号与内容之间的空隙（mm） */
export const SUB_LABEL_GAP_MM = 0.5
/** 同一行 / 同一列的判定容差（mm，按面板可见框的上沿 / 左沿比） */
export const SUB_LABEL_ALIGN_TOL_MM = 2
/** 两个矩形重叠面积小于这个宽度的擦边不算压住（mm） */
const EPS = 0.01
/** 「坐标轴内」候选离轴框左上角的内缩（mm） */
const INSIDE_INSET_MM = 1

/** 一个序号的外框（mm）。与 `engine/quicklayout.py` 同口径，见文件头 */
export function subLabelSizeMm(pt: number): { w: number; h: number } {
  const unit = pt * MM_PER_PT
  return { w: unit * 0.6 * 3, h: unit * 1.2 }
}

export interface PlacementPanel {
  panel: PanelObject
  /** 几何权威的 manifest（`exactPanelManifest`）；没有 = null，不猜 */
  manifest: Manifest | null
}

export interface PlacementInput {
  /** 已按阅读顺序排好（第 i 张面板配第 i 个序号） */
  panels: PlacementPanel[]
  page: { w: number; h: number; margin?: number }
  /** 画布上别的对象的框（已剔除将被移除的旧序号） */
  others: MmRect[]
  sizePt: number
}

export type SubLabelKind = 'above' | 'left' | 'inside' | 'fallback' | 'conflict'

export interface SubLabelPlacement {
  /** 序号左上角（页面 mm） */
  x: number
  y: number
  kind: SubLabelKind
  /** 没找到合格位置（压住了图内文字 / 别的对象，或页面放不下） */
  conflict: boolean
}

const overlaps = (a: MmRect, b: MmRect): boolean =>
  a.x < b.x + b.w - EPS && b.x < a.x + a.w - EPS && a.y < b.y + b.h - EPS && b.y < a.y + a.h - EPS

const intersect = (a: MmRect, b: MmRect): MmRect | null => {
  const x = Math.max(a.x, b.x)
  const y = Math.max(a.y, b.y)
  const r = Math.min(a.x + a.w, b.x + b.w)
  const bt = Math.min(a.y + a.h, b.y + b.h)
  return r > x && bt > y ? { x, y, w: r - x, h: bt - y } : null
}

/** 面板可见框 */
export const panelBoxMm = (p: PanelObject): MmRect => ({ x: p.x, y: p.y, w: p.w, h: p.h })

/** figure 分数框（content 坐标）→ 页面 mm 矩形：两个角点过同一变换（旋转 / 翻转）后取包围盒 */
function fracRectToPage(p: PanelObject, x0: number, y0: number, x1: number, y1: number): MmRect {
  const full = panelFullRect(p)
  const tf = panelContentTransform(p)
  const cx = p.x + p.w / 2
  const cy = p.y + p.h / 2
  const corner = (fx: number, fy: number): [number, number] => {
    const [dx, dy] = contentToPageVec(tf, full.x + fx * full.w - cx, full.y + fy * full.h - cy)
    return [cx + dx, cy + dy]
  }
  const [ax, ay] = corner(x0, y0)
  const [bx, by] = corner(x1, y1)
  return { x: Math.min(ax, bx), y: Math.min(ay, by), w: Math.abs(bx - ax), h: Math.abs(by - ay) }
}

const finite4 = (b: unknown): b is [number, number, number, number] =>
  Array.isArray(b) && b.length === 4 && b.every((v) => typeof v === 'number' && Number.isFinite(v))

/**
 * 这张图的「内容外框」（页面 mm，已与可见框求交——裁剪后窗外的内容画布上看不见）。
 * 缺 manifest / 缺 `ink_bbox` / 不成形 = null（调用方退回可见框，不猜）。
 */
export function inkRectMm(panel: PanelObject, manifest: Manifest | null | undefined): MmRect | null {
  const ink = manifest?.elements.find((e) => e.gid === 'figure')?.ink_bbox
  if (!finite4(ink) || !(ink[2] > ink[0]) || !(ink[3] > ink[1])) return null
  return intersect(fracRectToPage(panel, ink[0], ink[1], ink[2], ink[3]), panelBoxMm(panel))
}

/** 候选 3 的障碍：manifest 里除整张图 / 坐标轴底板外所有看得见的元素；判「这个序号框压没压住它」 */
type Obstacle = (r: MmRect) => boolean

function innerObstacles(panel: PanelObject, manifest: Manifest): Obstacle[] {
  const out: Obstacle[] = []
  const plain = !panelRotation(panel) && !panel.flipH && !panel.flipV
  for (const el of manifest.elements) {
    if (el.gid === 'figure' || el.role === 'figure' || el.role === 'axes' || el.role === 'axes3d') continue
    if (isElementHidden(el)) continue
    const geom = el.geometry
    if (geom && plain) {
      // 数据几何（曲线 / 填充）：按真实路径判，不按整段数据的包围盒——斜线的包围盒几乎盖满坐标轴，会把这个候选永远判死。
      // 填充区域里面也算压住
      out.push((r) => {
        const full = panelFullRect(panel)
        const f = { x: (r.x - full.x) / full.w, y: (r.y - full.y) / full.h, w: r.w / full.w, h: r.h / full.h }
        return geomHitsRect(geom, f) || (geom.fill && geomContains(geom, f.x + f.w / 2, f.y + f.h / 2))
      })
      continue
    }
    const b = el.clip_bbox ?? el.bbox
    if (!finite4(b)) continue
    const box = fracRectToPage(panel, b[0], b[1], b[0] + b[2], b[1] + b[3])
    out.push((r) => overlaps(r, box))
  }
  return out
}

/** 主坐标轴（最靠左上的 axes）的页面 mm 框；没有 = null */
function mainAxesMm(panel: PanelObject, manifest: Manifest): MmRect | null {
  let best: MmRect | null = null
  for (const el of manifest.elements) {
    if ((el.role !== 'axes' && el.role !== 'axes3d') || isElementHidden(el) || !finite4(el.bbox)) continue
    const q = fracRectToPage(panel, el.bbox[0], el.bbox[1], el.bbox[0] + el.bbox[2], el.bbox[1] + el.bbox[3])
    if (!best || q.y < best.y - EPS || (Math.abs(q.y - best.y) <= EPS && q.x < best.x)) best = q
  }
  return best
}

interface Subject {
  /** 内容外框（无 manifest = 可见框） */
  ink: MmRect
  exact: boolean
  /** 候选 3 才用 */
  axes: MmRect | null
  inner: Obstacle[]
}

/** 同一页上，序号放进去之后各种障碍的合格判定 */
function qualifies(
  r: MmRect,
  page: PlacementInput['page'],
  obstacles: MmRect[],
): boolean {
  const m = page.margin ?? 0
  if (r.x < m - EPS || r.y < m - EPS || r.x + r.w > page.w - m + EPS || r.y + r.h > page.h - m + EPS) return false
  return !obstacles.some((o) => overlaps(r, o))
}

export function placeSubLabels(input: PlacementInput): SubLabelPlacement[] {
  const { panels, page, others, sizePt } = input
  const size = subLabelSizeMm(sizePt)
  const gap = SUB_LABEL_GAP_MM

  const subjects: Subject[] = panels.map(({ panel, manifest }) => {
    const ink = inkRectMm(panel, manifest)
    return {
      ink: ink ?? panelBoxMm(panel),
      exact: !!ink && !!manifest,
      axes: ink && manifest ? mainAxesMm(panel, manifest) : null,
      inner: ink && manifest ? innerObstacles(panel, manifest) : [],
    }
  })

  /** 别的图的内容外框（序号不许压别人的字）+ 画布上别的对象 */
  const baseObstacles = (i: number): MmRect[] => [
    ...subjects.filter((_, j) => j !== i).map((s) => s.ink),
    ...others,
  ]

  const rect = (x: number, y: number): MmRect => ({ x, y, w: size.w, h: size.h })

  const candidates = (i: number): { kind: SubLabelKind; r: MmRect }[] => {
    const s = subjects[i]
    const list: { kind: SubLabelKind; r: MmRect }[] = [
      { kind: 'above', r: rect(s.ink.x, s.ink.y - gap - size.h) },
      { kind: 'left', r: rect(s.ink.x - gap - size.w, s.ink.y) },
    ]
    if (s.exact && s.axes) {
      const r = rect(s.axes.x + INSIDE_INSET_MM, s.axes.y + INSIDE_INSET_MM)
      // 在轴框里、且不压 manifest 里任何看得见的元素
      if (
        r.x + r.w <= s.axes.x + s.axes.w &&
        r.y + r.h <= s.axes.y + s.axes.h &&
        !s.inner.some((hit) => hit(r))
      ) {
        list.push({ kind: 'inside', r })
      }
    }
    return list
  }

  const chosen: (SubLabelPlacement & { r: MmRect }) [] = []
  const placed = () => chosen.map((c) => c.r)

  subjects.forEach((s, i) => {
    const cands = candidates(i)
    const box = panelBoxMm(panels[i].panel)
    const ok = cands.find((c) => nearPanelBox(c.r.x, c.r.y, box) && qualifies(c.r, page, [...baseObstacles(i), ...placed()]))
    if (ok) {
      chosen.push({ x: ok.r.x, y: ok.r.y, kind: ok.kind, conflict: false, r: ok.r })
      return
    }
    if (s.exact) {
      // 三个都不合格：放在候选 1，不静默压叠（调用方给提示）；只夹住页面硬边界，不让坐标掉到页外
      const first = cands[0].r
      const x = Math.max(0, Math.min(first.x, page.w - size.w))
      const y = Math.max(0, Math.min(first.y, page.h - size.h))
      chosen.push({ x, y, kind: 'conflict', conflict: true, r: rect(x, y) })
      return
    }
    // 没有精确几何：不猜，保持原位置（可见框内左上，与改前一致），并标冲突
    const p = panels[i].panel
    const r = rect(p.x + 1.5, p.y + 1)
    chosen.push({ x: r.x, y: r.y, kind: 'fallback', conflict: true, r })
  })

  // 行列对齐：同一列取同一个 x（最左的），同一行取同一个 y（最上的）；只在同种候选之间对齐
  const group = (key: (i: number) => number): number[][] => {
    const idx = panels.map((_, i) => i).sort((a, b) => key(a) - key(b))
    const out: number[][] = []
    for (const i of idx) {
      const last = out[out.length - 1]
      if (last && key(i) - key(last[0]) <= SUB_LABEL_ALIGN_TOL_MM) last.push(i)
      else out.push([i])
    }
    return out
  }
  const aligned = (kinds: SubLabelKind[]) => (i: number) => !chosen[i].conflict && kinds.includes(chosen[i].kind)
  const tryMove = (i: number, nx: number, ny: number) => {
    if (nx === chosen[i].x && ny === chosen[i].y) return
    const r = rect(nx, ny)
    // 对齐也不许把序号带出一键排版清理得掉的范围
    if (!nearPanelBox(nx, ny, panelBoxMm(panels[i].panel))) return
    // 对齐不许把序号推到它自己那张图的内容上：外侧候选不压自己的内容外框，坐标轴内候选仍在轴框里且不压轴内元素
    const s = subjects[i]
    if (chosen[i].kind === 'inside') {
      if (!s.axes || r.x < s.axes.x || r.y < s.axes.y || r.x + r.w > s.axes.x + s.axes.w || r.y + r.h > s.axes.y + s.axes.h) return
      if (s.inner.some((hit) => hit(r))) return
    } else if (overlaps(r, s.ink)) return
    const others2 = chosen.filter((_, j) => j !== i).map((c) => c.r)
    // 对齐后的复核：不合格就留在它自己的位置
    if (!qualifies(r, page, [...baseObstacles(i), ...others2])) return
    chosen[i] = { ...chosen[i], x: nx, y: ny, r }
  }
  const kindSets: SubLabelKind[][] = [['above'], ['left'], ['inside']]
  for (const kinds of kindSets) {
    const eligible = aligned(kinds)
    for (const col of group((i) => panels[i].panel.x)) {
      const mem = col.filter(eligible)
      if (mem.length < 2) continue
      const x = Math.min(...mem.map((i) => chosen[i].x))
      for (const i of mem) tryMove(i, x, chosen[i].y)
    }
    for (const row of group((i) => panels[i].panel.y)) {
      const mem = row.filter(eligible)
      if (mem.length < 2) continue
      const y = Math.min(...mem.map((i) => chosen[i].y))
      for (const i of mem) tryMove(i, chosen[i].x, y)
    }
  }

  return chosen.map(({ x, y, kind, conflict }) => ({ x, y, kind, conflict }))
}

/** 序号左上角 (x, y) 是否在面板可见框外扩 `SUB_LABEL_CLEAR_MM` 之内（一键排版清理旧序号与「序号」按钮共用这一个判据） */
export function nearPanelBox(x: number, y: number, box: MmRect): boolean {
  const n = SUB_LABEL_CLEAR_MM
  return x >= box.x - n && x <= box.x + box.w + n && y >= box.y - n && y <= box.y + box.h + n
}

/** 旧序号是否靠近某张面板（重复点「序号」先移除这些旧序号再放新的） */
export function nearAnyPanel(label: MmRect, panels: readonly PanelObject[]): boolean {
  return panels.some((p) => nearPanelBox(label.x, label.y, panelBoxMm(p)))
}
