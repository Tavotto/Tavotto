import { create } from 'zustand'
import { useTimelineStore } from '@/store/timelineStore'

/**
 * 顶栏「命名排版」按钮此刻看得见吗（界面精简提案第 9 条）：看得见时命名框是它的 Popover，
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

type CtxText = { ctx: string; text: string } | null

/**
 * 命名框里的草稿 / 失败 / 在途：放在组件外面。窗口宽窄跨过 900px 时，命名框从「命名排版」按钮的 Popover
 * 换到浮动位置（或反过来），两处各挂一个 `QuickNameBody`——状态放组件里就会随卸载丢掉，打了一半的名字清空
 * （Codex #2968 P2）。框关上时清草稿与错误（下次打开是空的，与原先卸载即清一致）；在途标记不清，由保存本身收尾。
 */
export const useQuickNameDraft = create<{
  draft: CtxText
  failure: CtxText
  busyCtx: string | null
}>(() => ({ draft: null, failure: null, busyCtx: null }))

export const resetQuickNameDraft = () => useQuickNameDraft.setState({ draft: null, failure: null })

// 框一关（Esc / 点外面 / 存成 / 换项目）就清：不管从哪条路关的
useTimelineStore.subscribe((s, prev) => {
  if (prev.namingOpen && !s.namingOpen) resetQuickNameDraft()
})
