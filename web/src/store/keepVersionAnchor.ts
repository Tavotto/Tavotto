import { create } from 'zustand'

/**
 * 顶栏「保留版本」按钮此刻看得见吗（界面精简提案第 9 条）：看得见时命名框是它的 Popover，
 * 看不见（窄窗口 / 没有顶栏 / 空排版）时 `NamedNodeQuickBox` 退回工作面板顶部那个浮动位置——命名框总有地方落。
 * 只由 `KeepVersionButton` 写；运行时状态，不持久化。
 */
export const useKeepVersionAnchor = create<{
  anchored: boolean
  setAnchored: (v: boolean) => void
  /** 这次命名是从排版菜单里点出来的：浮动框锚到菜单触发按钮下方，而不是工作面板顶部居中 */
  fromMenu: boolean
  setFromMenu: (v: boolean) => void
}>((set) => ({
  anchored: false,
  setAnchored: (anchored) => set({ anchored }),
  fromMenu: false,
  setFromMenu: (fromMenu) => set({ fromMenu }),
}))
