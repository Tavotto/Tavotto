import type { ReactNode } from 'react'
import type { QuickLayoutPrefs } from '@/lib/quickLayoutPrefs'

/** 组件回的排法代号（`name_code`）；名字归界面 */
export type LayoutNameCode = 'columns' | 'rows' | 'one_row' | 'composite_right' | 'fill' | 'grouped'

export interface LayoutCandidate {
  id: string
  nameCode: LayoutNameCode
  columns: number
  rows: number
  recommended: boolean
  /** 调换了先后、重编了序号 */
  renumber: boolean
  /** 页面宽高（mm） */
  page: { w: number; h: number }
  /** 整页预览，撑满给它的宽度；`null` = 这一个还在算（画占位） */
  preview: ReactNode | null
}

export interface LayoutOptions extends QuickLayoutPrefs {
  sameSize: boolean
  groupAdjacent: boolean
  innerReorder: boolean
}

/** 请求里的选项名；组件回 `ignored_options` 时原样带回，对应的项不画 */
export type LayoutOptionKey = 'same_size' | 'group_adjacent' | 'inner_reorder' | 'match_axis_text'
