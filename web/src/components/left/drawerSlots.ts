import { createContext } from 'react'

/**
 * 抽屉标题行的两个槽（`LeftPanel` 给、`DrawerHeader` 的 `DrawerHeaderActions` / `DrawerTitleMeta` 用）。
 * 单独一个文件：context 与组件同文件会让 fast refresh 整页重载。
 */
export interface DrawerSlots {
  meta: HTMLElement | null
  actions: HTMLElement | null
}

export const DrawerSlotsContext = createContext<DrawerSlots | null>(null)

/**
 * 抽屉此刻是停靠（灰底）还是覆盖（白底浮层）：`LeftPanel` 给、问题面板的分组卡片用它选 `raised` / `subtle`
 * （附录 C §6）。不在组件里比较颜色；没有 `LeftPanel` 包着（单测）时按停靠。
 */
export type DrawerMode = 'docked' | 'overlay'
export const DrawerModeContext = createContext<DrawerMode>('docked')
