import type { CanvasObject, FigureDocument, PanelObject } from '@/types/document'

/**
 * 一张画布上「算数」的图：面板（figure）。**判据只有这一处**——runtime 图与磁盘图同为 `panel`、同等计；
 * 标注 / 文字 / 形状 / 箭头不是图，不计；**隐藏的图也计**（2026-10-21 用户拍板：隐藏是排版操作，不改模式、不发通知）。
 */
export function figuresOf(objects: readonly CanvasObject[]): PanelObject[] {
  return objects.filter((o): o is PanelObject => o.type === 'panel')
}

/**
 * 这张画布此刻是不是「单图编辑」，是就回那张图。**判据只有这一处**：恰好一张图，且画布没有标记「按页面显示」
 * （`pageView`，ADR 0253）。模式（`settleMode`）、问题检查、「自己的单图画布」都读它。
 */
export function singleFigureOf(doc: { objects: readonly CanvasObject[]; pageView?: true }): PanelObject | null {
  if (doc.pageView) return null
  const figs = figuresOf(doc.objects)
  return figs.length === 1 ? figs[0] : null
}

/**
 * 往画布上放一张图时怎么记显示方式（在同一条历史里、放图之前调）：`true` = 往页面上摆（拖入 / 加到画布），记下「按页面显示」；
 * `false` = 打开这张图来改，空画布上残留的标记清掉（已有图的画布不动）。
 */
export function markPageView(d: FigureDocument, page: boolean | undefined): void {
  if (page) d.pageView = true
  else if (page === false && figuresOf(d.objects).length === 0) delete d.pageView
}

/** 从多张删到只剩一张：页面保留，不跳进单图编辑（提交收尾集中补标记；撤销与版本恢复按存下的原样） */
export function keepPageOnShrink(d: FigureDocument, base: FigureDocument, next: FigureDocument): void {
  if (base.objects === next.objects || d.pageView) return
  if (figuresOf(base.objects).length >= 2 && figuresOf(next.objects).length === 1) d.pageView = true
}
