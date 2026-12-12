/**
 * 窗口右下角那一摞卡（反馈卡 / 失败卡 / 动画卡）默认贴底（`bottom-4`），会压住别的底部浮层：
 * 通知轨（属性栏收起时它也在右下）与画布底部工具栏（`CanvasToolbar`，窗口窄时右端够到卡那一带）。
 * 卡该让开的最高顶边只算一次：取这些顶边里最高的，卡抬到它上面 `GAP` 的位置；都不相交就保持贴底。
 * 纯几何放这里（jsdom 没有真实布局），hook 只负责量盒子喂进来。
 */
export const CORNER_EDGE = 16
export const CORNER_W = 320
export const CORNER_GAP = 8

export interface LiftRect {
  left: number
  right: number
  top: number
  width: number
  height: number
}

/** 卡该用的 `bottom`（px）；不用抬 = null（保持 `bottom-4`） */
export function cornerLiftBottom(input: {
  viewportWidth: number
  viewportHeight: number
  /** 通知轨最上面一条的顶边（窗口坐标）；没有 = null */
  railTop: number | null
  rightOpen: boolean
  /** 画布底部工具栏的真实盒；没挂 = null */
  toolbar: LiftRect | null
}): number | null {
  const { viewportWidth: vw, viewportHeight: vh, railTop, rightOpen, toolbar } = input
  let bottom = CORNER_EDGE
  if (!rightOpen && railTop !== null) bottom = Math.max(bottom, vh - railTop + CORNER_GAP)
  if (toolbar && toolbar.width > 0 && toolbar.height > 0) {
    const cardLeft = vw - CORNER_EDGE - CORNER_W
    const cardRight = vw - CORNER_EDGE
    if (toolbar.right > cardLeft && toolbar.left < cardRight) bottom = Math.max(bottom, vh - toolbar.top + CORNER_GAP)
  }
  return bottom > CORNER_EDGE ? Math.round(bottom) : null
}

type Clearance = { bottom: number } | { right: number } | null

/** 准备卡避让（上方 / 左侧）与抬高合成一个 style：同在 bottom 上取高者，左侧避让保留并仍带抬高 */
export function mergeCornerStyle(clearance: Clearance, lift: number | null): { bottom?: number; right?: number } | undefined {
  if (!clearance) return lift === null ? undefined : { bottom: lift }
  if ('bottom' in clearance) return { bottom: Math.max(clearance.bottom, lift ?? 0) }
  return lift === null ? clearance : { ...clearance, bottom: lift }
}
