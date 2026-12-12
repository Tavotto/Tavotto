import type { ManifestElement } from '@/lib/api'
import type { Rect } from '@/lib/geometry'
import { RAIL_W, type WorkspaceLayout } from '@/store/uiStore'
import { mmToPx, mmToViewX, mmToViewY, type ViewTransform } from '@/store/viewportStore'

/**
 * 浮动工具条的落位：纯函数，单选 / 图内元素 / 多选三种工具条共用一份。
 *
 * 抽成纯函数是为了能在没有真实布局的 jsdom 里把「上方放不下就放下方」「左右不越界」
 * 「避让停靠的侧栏」逐条量到；组件那边只负责把锚点、尺寸、视口喂进来。
 */

export const MARGIN = 8
/** 顶栏 + 标签条的高度：工具条不该盖到它们上面（2026-09-30 标签条改成与属性栏页签条同高 44：44 + 44） */
export const TOP_SAFE = 88
/**
 * 窗口底边留给画布底部浮动工具条（`CanvasToolbar`）的高度：工具条顶边离窗口底边约 64，再留 8 的缝。
 * 浮动栏翻到下方 / 夹在窗口底边时不许落进这一带，否则盖住工具条上的按钮。
 */
export const BOTTOM_SAFE = 72

/**
 * 通知轨（`noticeRailStore` 量到的最上面一条的顶边，窗口坐标；没有 = null）在场时窗口底边要留的高度：
 * 取工具条那一带与「窗口底边到通知轨顶边 + 一个缝」里大的那个。量真实的盒——长文案的通知会折成好几行，不能按条数估。
 */
export const bottomSafeFor = (noticeTop: number | null, viewportHeight: number): number =>
  noticeTop == null ? BOTTOM_SAFE : Math.max(BOTTOM_SAFE, viewportHeight - noticeTop + MARGIN)
/**
 * 完整多选栏（计数 + 参照 + 六向对齐 + 分布 / 尺寸 + 成组 + 更多）需要的最小可用宽度；
 * 侧栏之间比它窄时压缩成「对齐 / 分布 / 尺寸」三个弹层入口，不让它越界或压住侧栏
 */
export const FULL_BAR_MIN_WIDTH = 600

export interface ScreenRect {
  left: number
  top: number
  width: number
  height: number
}

export interface Insets {
  left: number
  right: number
}

export interface Placement {
  x: number
  y: number
  placement: 'above' | 'below'
}

/**
 * 宽窄三档。`minimal` 只由「压缩档量出来仍放不下」降到（没有静态阈值）：画布多选的
 * 排列三件收成一个「排列」弹层、全是文字时字号 / 加粗 / 斜体也进「文字」弹层
 */
export type BarVariant = 'full' | 'compact' | 'minimal'

const VARIANT_ORDER: readonly BarVariant[] = ['full', 'compact', 'minimal']

/** 两档里更窄的那个（静态阈值给的档与量出来降到的档取窄者） */
export const narrowerVariant = (a: BarVariant, b: BarVariant): BarVariant =>
  VARIANT_ORDER.indexOf(a) >= VARIANT_ORDER.indexOf(b) ? a : b

/** 再降一档；已经最窄就还是它 */
export const nextNarrowerVariant = (v: BarVariant): BarVariant =>
  VARIANT_ORDER[Math.min(VARIANT_ORDER.length - 1, VARIANT_ORDER.indexOf(v) + 1)]

/** 停靠布局下侧栏占掉的窗口宽度；narrow 断点的侧栏是覆盖层，工具条那时整个让位 */
export function sidebarInsets(ui: {
  layout: WorkspaceLayout
  leftOpen: boolean
  leftWidth: number
  rightOpen: boolean
  rightWidth: number
}): Insets {
  const docked = ui.layout !== 'narrow'
  return {
    left: docked && ui.leftOpen ? RAIL_W + ui.leftWidth : 0,
    right: docked && ui.rightOpen ? ui.rightWidth : 0,
  }
}

/**
 * 锚点（窗口坐标）→ 工具条左上角。
 * 水平居中于锚点、夹在两侧侧栏之间（放不下时贴左）；默认贴在锚点上方，
 * 顶部安全区放不下就翻到下方（再不够就贴窗口底边）。
 */
export function placeToolbar(
  anchor: ScreenRect,
  size: { w: number; h: number },
  viewport: { width: number; height: number },
  insets: Insets,
  bottomSafe: number = BOTTOM_SAFE,
): Placement {
  const minX = insets.left + MARGIN
  const maxX = viewport.width - insets.right - size.w - MARGIN
  const x = Math.max(minX, Math.min(anchor.left + anchor.width / 2 - size.w / 2, maxX))
  let y = anchor.top - size.h - MARGIN
  let placement: Placement['placement'] = 'above'
  if (y < TOP_SAFE) {
    y = Math.min(
      anchor.top + anchor.height + MARGIN,
      viewport.height - bottomSafe - size.h - MARGIN,
    )
    placement = 'below'
  }
  // 锚点本身落在底部浮动工具条（与通知轨）那一带时，「上方」也会压到它们：整体夹回去
  y = Math.min(y, viewport.height - bottomSafe - size.h - MARGIN)
  return { x, y, placement }
}

/**
 * 避开窗口右下角那一摞卡（反馈卡 / 失败卡 / 动画卡，`cornerCardsStore` 量到的真实盒）：浮动条（`z-overlay`）比卡（`z-drawer`）高，
 * 压在上面卡上的按钮就点不到。落位与任何一张卡相交时：① 往左挪到最左那张相交卡的左侧留 `MARGIN`
 * （左边放得下、且挪完不再碰任何卡）；② 不行就挪到相交卡的上方留 `MARGIN`（顶部安全区放得下）；③ 都不行就原样不动（宁可叠，不出界）。
 * 不改 `placement`（它描述的是相对锚点的上 / 下）。
 */
export function clearOfCards(
  p: Placement,
  size: { w: number; h: number },
  cards: readonly ScreenRect[],
  insets: Insets,
): Placement {
  const at = (x: number, y: number): ScreenRect => ({ left: x, top: y, width: size.w, height: size.h })
  const hit = (r: ScreenRect) => cards.filter((c) => overlapArea(r, c) > 0)
  const hits = hit(at(p.x, p.y))
  if (hits.length === 0) return p
  const x2 = Math.min(...hits.map((c) => c.left)) - MARGIN - size.w
  if (x2 >= insets.left + MARGIN && hit(at(x2, p.y)).length === 0) return { ...p, x: x2 }
  const y2 = Math.min(...hits.map((c) => c.top)) - MARGIN - size.h
  if (y2 >= TOP_SAFE && hit(at(p.x, y2)).length === 0) return { ...p, y: y2 }
  return p
}

/* ------------------------------ 避让 -------------------------------------- */

/**
 * 落位时不该被盖住的东西。
 *
 * `obstacles` 是别的文字元素在窗口里的矩形；`zone` 是锚点所在的整块区域
 * （图内元素 = 那张图的 SVG 容器）：贴着锚点的上下两档都盖到东西时，退到这块
 * 区域外面去——图的正上方 / 正下方通常是空白纸面，而且用户的视线不用离开
 * 这张图。
 */
export interface AvoidOptions {
  obstacles: readonly ScreenRect[]
  zone?: ScreenRect | null
}

const overlapArea = (a: ScreenRect, b: ScreenRect): number => {
  const w = Math.min(a.left + a.width, b.left + b.width) - Math.max(a.left, b.left)
  const h = Math.min(a.top + a.height, b.top + b.height) - Math.max(a.top, b.top)
  return w > 0 && h > 0 ? w * h : 0
}

/**
 * 与 `placeToolbar` 同一套边界规则，多一条：**不盖住别的文字**。
 *
 * 候选位按「离锚点近 → 远」试：锚点上方、锚点下方、区域上方、区域下方。
 * 第一个放得下（不进顶部安全区、不出窗口底边）且与任何障碍物零重叠的胜出；
 * 都有重叠就取重叠面积最小的；一个都放不下就退回 `placeToolbar` 的夹边逻辑
 * （宁可盖一点，不许出界）。
 *
 * 审计 T14 记的就是这条缺的那一半：选中图例项时工具条贴到它上方，正好压在
 * 图标题上（`21-legend-entry`）——旧规则只看顶部安全区，不看那里有什么。
 */
export function placeToolbarAvoiding(
  anchor: ScreenRect,
  size: { w: number; h: number },
  viewport: { width: number; height: number },
  insets: Insets,
  avoid: AvoidOptions,
  bottomSafe: number = BOTTOM_SAFE,
): Placement {
  const minX = insets.left + MARGIN
  const maxX = viewport.width - insets.right - size.w - MARGIN
  const x = Math.max(minX, Math.min(anchor.left + anchor.width / 2 - size.w / 2, maxX))
  const maxY = viewport.height - bottomSafe - size.h - MARGIN
  const zone = avoid.zone ?? null
  const candidates: { y: number; placement: Placement['placement'] }[] = [
    { y: anchor.top - size.h - MARGIN, placement: 'above' },
    { y: anchor.top + anchor.height + MARGIN, placement: 'below' },
    ...(zone
      ? [
          { y: zone.top - size.h - MARGIN, placement: 'above' as const },
          { y: zone.top + zone.height + MARGIN, placement: 'below' as const },
        ]
      : []),
  ]
  let best: (typeof candidates)[number] | null = null
  let bestArea = Number.POSITIVE_INFINITY
  for (const c of candidates) {
    if (c.y < TOP_SAFE || c.y > maxY) continue
    const rect: ScreenRect = { left: x, top: c.y, width: size.w, height: size.h }
    let area = 0
    for (const o of avoid.obstacles) area += overlapArea(rect, o)
    if (area === 0) return { x, y: c.y, placement: c.placement }
    if (area < bestArea) {
      bestArea = area
      best = c
    }
  }
  if (best) return { x, y: best.y, placement: best.placement }
  return placeToolbar(anchor, size, viewport, insets, bottomSafe)
}

/**
 * 被盖住会妨碍阅读的角色：文字、图例、刻度、色条。曲线 / 填充 / 子图本身的
 * bbox 是一大块矩形，把它们也算作障碍物的话工具条在图里就无处可放。
 */
export const COVER_SENSITIVE_ROLES: ReadonlySet<string> = new Set([
  'title',
  'text',
  'axis_label',
  'legend_text',
  'legend',
  'ticks',
  'ticklabel',
  'colorbar',
])

/** manifest 的 bbox（占整图的分数，y 向下）→ 窗口矩形；`host` 是那张图的 SVG 容器 */
export function bboxToScreen(
  bbox: readonly [number, number, number, number] | readonly number[],
  host: ScreenRect,
): ScreenRect {
  const [bx, by, bw, bh] = bbox
  return {
    left: host.left + bx * host.width,
    top: host.top + by * host.height,
    width: bw * host.width,
    height: bh * host.height,
  }
}

/**
 * 图内元素工具条的障碍物：同一张图里**别的**文字类元素。锚点自己不算
 * （工具条贴着它放，本来就在它旁边），隐藏的不算（画布上看不见它）。
 */
export function elementObstacles<T extends Pick<ManifestElement, 'gid' | 'role' | 'bbox'>>(
  elements: readonly T[],
  host: ScreenRect,
  exceptGid: string | null,
  hidden: (el: T) => boolean = () => false,
): ScreenRect[] {
  return elements
    .filter((e) => e.gid !== exceptGid && COVER_SENSITIVE_ROLES.has(e.role) && !hidden(e))
    .map((e) => bboxToScreen(e.bbox, host))
}

export const freeWidthOf = (viewportWidth: number, insets: Insets): number =>
  viewportWidth - insets.left - insets.right

export const barVariant = (freeWidth: number): BarVariant =>
  freeWidth >= FULL_BAR_MIN_WIDTH ? 'full' : 'compact'

/**
 * 联合选区（mm）→ 窗口坐标。**与 `OverlaySvg` 画联合框用的是同一份换算**
 * （`mmToViewX/Y` + `mmToPx`，再加视口在窗口里的原点）——不是量 DOM 再套另一套
 * 公式，缩放 / 平移 / 侧栏变化后两者永远重合。
 */
export function selectionScreenRect(bounds: Rect, t: ViewTransform): ScreenRect {
  return {
    left: t.originX + mmToViewX(bounds.x, t),
    top: t.originY + mmToViewY(bounds.y, t),
    width: mmToPx(bounds.w, t),
    height: mmToPx(bounds.h, t),
  }
}

/**
 * 拖动状态胶囊（`DragStatusBar`）的落位：贴在被拖对象框的**下方**，放不下（会压到底部浮动区）贴上方；
 * 水平居中于框并夹进两侧栏之间。与 `placeToolbar` 同一套边距 / 禁区常量，只是首选方向相反。
 */
export function placeStatus(
  anchor: ScreenRect,
  size: { w: number; h: number },
  viewport: { width: number; height: number },
  insets: Insets,
  bottomSafe: number = BOTTOM_SAFE,
): Placement {
  const minX = insets.left + MARGIN
  const maxX = viewport.width - insets.right - size.w - MARGIN
  const x = Math.max(minX, Math.min(anchor.left + anchor.width / 2 - size.w / 2, maxX))
  const below = anchor.top + anchor.height + MARGIN
  const limit = viewport.height - bottomSafe - size.h - MARGIN
  if (below <= limit) return { x, y: below, placement: 'below' }
  return { x, y: Math.max(TOP_SAFE, Math.min(anchor.top - size.h - MARGIN, limit)), placement: 'above' }
}
