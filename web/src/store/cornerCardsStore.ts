import { create } from 'zustand'

/**
 * 窗口右下角那一摞卡（反馈卡 `FeedbackCorner`、失败卡 `RenderFailureCard`、动画卡 `HintCard`）此刻占着的矩形，窗口坐标。
 * 各卡在场时量自己的真实盒写进来（`useCornerCardRect`），退场 / 让位时清掉。画布浮动条（`ContextBar`）据此把这些盒当禁区：
 * 落位与卡相交就先往左挪、再不行挪到卡上方（`position.clearOfCards`），不然浮动条（`z-overlay`）盖住卡上的按钮点不到。
 * 与 `noticeRailStore`（通知轨顶边）同一个做法，只是这里是一组矩形，不是一条线。
 */
export interface CornerRect {
  left: number
  top: number
  width: number
  height: number
}

export const useCornerCardsStore = create<{
  rects: Readonly<Record<string, CornerRect>>
  set: (id: string, rect: CornerRect | null) => void
}>((set, get) => ({
  rects: {},
  set: (id, rect) => {
    const cur = get().rects[id]
    if (!rect) {
      if (!cur) return
      const next = { ...get().rects }
      delete next[id]
      set({ rects: next })
      return
    }
    if (cur && cur.left === rect.left && cur.top === rect.top && cur.width === rect.width && cur.height === rect.height) return
    set({ rects: { ...get().rects, [id]: rect } })
  },
}))
