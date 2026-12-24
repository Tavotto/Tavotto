/** 「配色库」对话框的请求（ADR 0210 修订 2026-12-24）。热图色图与画布配色两处打开它，选中 / 建好的那一套交回打开它的地方用上 */
import { create } from 'zustand'
import type { ProfileRecord } from '@/lib/api'
import type { PaletteUse } from '@/lib/palette/userPalettes'

/** 库里的一张卡（自建的之外）：`key` 由打开它的地方定，选中时原样交回 */
export interface PaletteLibraryItem {
  key: string
  name: string
  colors: readonly string[]
}

export interface PaletteLibraryRequest {
  use: PaletteUse
  view: 'new' | 'browse'
  /** 新建时的起点：图上现在的颜色。没有就用一套现成的 */
  seed?: { colors: readonly string[]; discrete?: boolean }
  /** 自建的之外还摆哪些，按组 */
  groups: { label: string; items: PaletteLibraryItem[] }[]
  /** 现在用着的那一套：`items` 的 key，或 `user.<id>.<revision>` */
  current: string | null
  onPick: (picked: PaletteLibraryItem | ProfileRecord) => void
}

interface PaletteLibraryState {
  open: boolean
  /** 关掉之后仍留着：退场那一拍对话框还要画得出来 */
  request: PaletteLibraryRequest | null
  /** 第几次打开：换一次就是一份新的表单状态 */
  seq: number
  show: (r: PaletteLibraryRequest) => void
  close: () => void
}

export const usePaletteLibrary = create<PaletteLibraryState>((set) => ({
  open: false,
  request: null,
  seq: 0,
  show: (request) => set((s) => ({ request, open: true, seq: s.seq + 1 })),
  close: () => set({ open: false }),
}))
