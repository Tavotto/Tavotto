import type { ReviewBox, ReviewComment } from '@/lib/api'
import { refuseArtifactOperation } from '@/lib/artifactValidation'
import { panelFullRect } from '@/lib/elementGeom'
import { panelContentTransform, pageToContentVec } from '@/lib/panelTransform'
import { guideBox, owningPanel } from '@/lib/reviewGids'
import type { Placement } from '@/lib/reviewPlacement'
import { rectsOverlap } from '@/lib/reviewPlacement'
import { exactPanelManifest, structuralPanelManifest, type RenderState } from '@/store/renderStore'
import type { CanvasObject, PanelObject } from '@/types/document'

/**
 * 排版审阅「交给 Agent 修改」（ADR 0206 修订 2026-12-04）：一份排版的未处理意见**按图拆开**，每张图一份
 * 与单图同形的审阅方案请求。意见的锚点从「页面比例」换成「这张图的画面比例」（与单图审阅同一口径），
 * 这样后端、模型、卡片上的编号小圆都不用认识排版。
 *
 * 去向（终态全列，判据只在这里）：
 * - 元素意见 `<面板id>::<gid>`：落到那张图，gid 换成图内 gid，框取这张图**当前**元素表里的框（裁进画面）；
 * - 面板框本身（gid = 面板 id）：那张图的整体意见；
 * - 区域意见（只在 `placement === 'region'`，即画布与最新版一致时）：中心落在哪张图上就给哪张图（叠着取最上面那张），
 *   框按面板的裁剪 / 旋转 / 翻转反算回图内比例；中心不在任何图上 → 不分派（多半是图与图之间的排版问题）；
 * - 整页的整体意见：随**每一张**能交给 Agent 的图一起发（`shared`），由模型判断这张图要不要改；
 * - 旧版本上留的（与单图一样只交最新版本的）、原位置已变化（`moved`）、落在交不出去的图（没有脚本 / 隐藏 / 在页面外 / 来源驱动的图）上的：不分派。
 * 不分派的意见一律留在审阅页签里、照旧是未处理，不悄悄丢掉。
 */
export interface LayoutReviewBatch {
  panelId: string
  /** 锚点已换成这张图的画面比例 */
  comments: ReviewComment[]
  /** 意见 id → 审阅页签上的序号 */
  numbers: Record<string, number>
  /** 整页整体意见的 id（同一条会出现在多张图的请求里） */
  shared: string[]
}

export interface PlacedInput {
  comment: ReviewComment
  n: number
  placement: Placement
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v))

/** `[x, y, w, h]` 裁进 [0,1]²；裁完没有面积 = null */
export function clipBox(b: readonly number[]): ReviewBox | null {
  const x0 = clamp01(b[0])
  const y0 = clamp01(b[1])
  const x1 = clamp01(b[0] + b[2])
  const y1 = clamp01(b[1] + b[3])
  if (!(x1 > x0) || !(y1 > y0)) return null
  return [x0, y0, x1 - x0, y1 - y0]
}

/** 页面上的一点（mm）→ 这张图的画面比例（y 向下）：先绕面板中心反转旋转 / 翻转，再按未裁剪的完整内容矩形归一 */
export function pagePointToFigureFrac(panel: PanelObject, x: number, y: number): [number, number] | null {
  const full = panelFullRect(panel)
  if (!(full.w > 0) || !(full.h > 0)) return null
  const cx = panel.x + panel.w / 2
  const cy = panel.y + panel.h / 2
  const [u, v] = pageToContentVec(panelContentTransform(panel), x - cx, y - cy)
  return [(cx + u - full.x) / full.w, (cy + v - full.y) / full.h]
}

/** 页面比例的框 → 这张图的画面比例框（四个角各自换算再取包围盒，90° 旋转 / 翻转下仍是轴对齐的框）；落在图外 = null */
export function pageBoxToFigureBox(panel: PanelObject, box: ReviewBox, page: { w: number; h: number }): ReviewBox | null {
  const [bx, by, bw, bh] = box
  const corners = [
    [bx, by],
    [bx + bw, by],
    [bx, by + bh],
    [bx + bw, by + bh],
  ].map(([px, py]) => pagePointToFigureFrac(panel, px * page.w, py * page.h))
  if (corners.some((c) => c === null)) return null
  const xs = corners.map((c) => c![0])
  const ys = corners.map((c) => c![1])
  const x0 = Math.min(...xs)
  const y0 = Math.min(...ys)
  return clipBox([x0, y0, Math.max(...xs) - x0, Math.max(...ys) - y0])
}

/** 这张图能不能交给审阅方案（只挡前端就能确定走不通的；native 等由后端回稳定码，卡上照常说明） */
export function panelHandable(o: PanelObject, page: { w: number; h: number }): boolean {
  if (o.hidden || !o.script || o.fileKind === 'raster') return false
  if (!rectsOverlap(o, { x: 0, y: 0, w: page.w, h: page.h })) return false
  try {
    refuseArtifactOperation(o)
  } catch {
    return false
  }
  return true
}

/** 图内元素此刻的框（画面比例，裁进画面）：元素表里的 bbox，边框线 / 网格线 / 刻度线这类合成 gid 走 `guideBox` */
function elementBox(panel: PanelObject, render: Pick<RenderState, 'byKey' | 'latest'>, inner: string): ReviewBox | null {
  const m = exactPanelManifest(render, panel) ?? structuralPanelManifest(render, panel)
  if (!m) return null
  const el = m.elements.find((e) => e.gid === inner)
  const raw = el ? el.bbox : guideBox(m.elements, inner)
  return raw ? clipBox(raw) : null
}

export function layoutReviewBatches(
  placed: readonly PlacedInput[],
  objects: readonly CanvasObject[],
  render: Pick<RenderState, 'byKey' | 'latest'>,
  page: { w: number; h: number },
  /** 分享的最新版本号：与单图那条路（后端按 `share_id` 取）同一口径，只交最新版本上留的意见 */
  latestVersion: number,
): LayoutReviewBatch[] {
  const panels = objects.filter((o): o is PanelObject => o.type === 'panel')
  const handable = new Set(panels.filter((o) => panelHandable(o, page)).map((o) => o.id))
  const out = new Map<string, LayoutReviewBatch>()
  const add = (panelId: string, c: ReviewComment, n: number, anchor: ReviewComment['anchor'], shared = false) => {
    let b = out.get(panelId)
    if (!b) {
      b = { panelId, comments: [], numbers: {}, shared: [] }
      out.set(panelId, b)
    }
    b.comments.push({ ...c, anchor })
    b.numbers[c.id] = n
    if (shared) b.shared.push(c.id)
  }
  const pageWide: PlacedInput[] = []
  for (const p of placed) {
    const c = p.comment
    if (c.resolved || c.v !== latestVersion || p.placement === 'moved') continue
    const a = c.anchor
    if (a.kind === 'overall') {
      pageWide.push(p)
      continue
    }
    if (a.kind === 'element') {
      // 面板前缀 `<面板id>::` 本身就说明是哪张图：那张图的元素表还没到（刚打开项目、还没渲染完）时也认得出，不能因此把意见丢掉
      const sep = a.gid.indexOf('::')
      const owner = owningPanel(objects, render, a.gid) ?? (sep > 0 ? (panels.find((o) => o.id === a.gid.slice(0, sep)) ?? null) : null)
      if (!owner || !handable.has(owner.id)) continue
      if (owner.id === a.gid) {
        add(owner.id, c, p.n, { kind: 'overall' })
        continue
      }
      const inner = a.gid.slice(sep + 2)
      // 框：优先这张图当前元素表里的；表还没到就把审阅时的页面框反算回图内；都算不出就给整张图（gid 才是准的，框只是位置提示）
      const box = elementBox(owner, render, inner) ?? pageBoxToFigureBox(owner, a.box, page) ?? ([0, 0, 1, 1] as ReviewBox)
      add(owner.id, c, p.n, { kind: 'element', gid: inner, box })
      continue
    }
    // 区域：中心点落在哪张图上（叠着取最上面那张 = 对象数组里靠后的）
    const cx = (a.box[0] + a.box[2] / 2) * page.w
    const cy = (a.box[1] + a.box[3] / 2) * page.h
    const hit = [...panels].reverse().find((o) => !o.hidden && cx >= o.x && cx <= o.x + o.w && cy >= o.y && cy <= o.y + o.h)
    if (!hit || !handable.has(hit.id)) continue
    const box = pageBoxToFigureBox(hit, a.box, page)
    if (box) add(hit.id, c, p.n, { kind: 'region', box })
  }
  // 整页整体意见：每张能交出去的图都带上（按画布上的次序）
  if (pageWide.length) {
    for (const o of panels) {
      if (!handable.has(o.id)) continue
      for (const p of pageWide) add(o.id, p.comment, p.n, { kind: 'overall' }, true)
    }
  }
  // 每份请求里的意见按审阅页签上的序号排（整页意见与图上的意见混排时，卡上的编号仍是递增的）
  const batches = panels.flatMap((o) => (out.has(o.id) ? [out.get(o.id)!] : []))
  for (const b of batches) b.comments.sort((x, y) => b.numbers[x.id] - b.numbers[y.id])
  return batches
}
