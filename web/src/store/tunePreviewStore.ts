import { create } from 'zustand'
import { isAdoptedPanel } from '@/lib/artifactValidation'
import { engineTransport } from '@/lib/engineTransport'
import { figureOriginFor } from '@/lib/figureSnapshot'
import type { PanelObject } from '@/types/document'

/**
 * 回答卡的画布预览（ADR 0245，Desk c-675aae202d）：调数时、停在某套配色 / 色带上时，画布上那张图按它重画给人看。
 *
 * 只改显示：不写文档、不进历史、不进导出（同 `cvdPreviewStore`）。同一时刻只有一份；`docKey` 是开始时那张图的变体键，
 * 图一改（别处编辑、撤销、换源）键就对不上，画布不再挂它。
 */
export interface TunePreview {
  /** 哪张回答卡在预览：别的卡收不走它 */
  owner: string
  panelId: string
  docKey: string
  changes: { gid: string; prop: string; value: unknown }[]
}

interface TunePreviewState {
  active: TunePreview | null
  show: (p: TunePreview) => void
  /** 只收自己那一份 */
  stop: (owner: string) => void
}

export const useTunePreviewStore = create<TunePreviewState>((set) => ({
  active: null,
  show: (active) => set({ active }),
  stop: (owner) => set((s) => (s.active?.owner === owner ? { active: null } : s)),
}))

/** 这张图能不能这样预览：历史 Figure、计算图表、采用的产物与内嵌画布各有自己的取图约束，不在这里另开一路 */
export const canTunePreview = (obj: PanelObject): boolean =>
  !engineTransport() && figureOriginFor(obj) === undefined && !obj.chart && obj.chartSource === undefined && !isAdoptedPanel(obj)
