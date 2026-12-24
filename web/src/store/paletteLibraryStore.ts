/** 「自建配色」对话框开着哪一种（ADR 0210 修订 2026-12-24）。两处选择器打开它，保存后把新配色交回去直接用上 */
import { create } from 'zustand'
import type { ProfileRecord } from '@/lib/api'
import type { PaletteUse } from '@/lib/palette/userPalettes'

export interface PaletteLibraryRequest {
  use: PaletteUse
  view: 'new' | 'manage'
  /** 新建并保存成功：把它用上 */
  onCreated?: (r: ProfileRecord) => void
}

interface PaletteLibraryState {
  request: PaletteLibraryRequest | null
  open: (r: PaletteLibraryRequest) => void
  close: () => void
}

export const usePaletteLibrary = create<PaletteLibraryState>((set) => ({
  request: null,
  open: (request) => set({ request }),
  close: () => set({ request: null }),
}))
