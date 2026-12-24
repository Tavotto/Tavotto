import { create } from 'zustand'
import { captureProjectEpoch, type ProjectEpochGuard } from '@/lib/projectEpoch'

/**
 * 图库（数据抽屉「浏览图库」）：开没开，以及用户点了「使用我的数据」之后想要的那种画法。
 * 想要的画法只在本项目、下一次出备选时用一次：备选里有它就选中那一张，没有就说一句、停在推荐的画法上（`useWantedChart`）。
 * 它只动「正在看哪一张」，不改列角色、不改推荐顺序，也不发给后端。
 */
export interface WantedChart {
  /** 任一命中即可（同一种画法可能有两个码，如分峰图的峰是否叠到背景上） */
  codes: string[]
  title: string
  guard: ProjectEpochGuard
  /** 点「使用我的数据」时已经开着的那次出图：它画不了不算数，继续等用户点开的下一张表 */
  before: string | null
  /** 已经为它换过一次理解（`takeReading`）：只换一次，换完还是画不了就照常说一句 */
  switched?: boolean
}

export const useChartGalleryStore = create<{
  open: boolean
  wanted: WantedChart | null
  setOpen: (open: boolean) => void
  want: (codes: string[], title: string, before: string | null) => void
  clearWanted: () => void
}>()((set) => ({
  open: false,
  wanted: null,
  setOpen: (open) => set({ open }),
  want: (codes, title, before) => set({ wanted: codes.length > 0 ? { codes, title, before, guard: captureProjectEpoch() } : null }),
  clearWanted: () => set({ wanted: null }),
}))
