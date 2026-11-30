/**
 * 推荐配色**界面入口**的总开关（ADR 0210；`docs/1.0-release-readiness.md` §1.8）。
 *
 * 2026-11-30 维护者同意随 1.0 打开：样式面板画布档里有「配色」一节，关于页有配色致谢。
 * 文档里没有 `colorKeys` 的画布，任何写入路径仍与之前一样（样式的配色循环照旧上色，
 * 选过方案之后才让位）。
 *
 * 常量保留作总开关（改回 `false` = 入口整个撤回，界面与之前逐像素相同）。开发期 localStorage 键
 * `tavotto.dev.paletteUi = '1'` 也保留：常量为 `false` 时靠它打开，用于单测 / 排查；用户界面不写它。
 */
export const RECOMMENDED_PALETTE_UI = true

/** 开发 / 排查用的覆盖键：值为 `'1'` 才算开（常量为 `false` 时才起作用） */
export const PALETTE_UI_DEV_KEY = 'tavotto.dev.paletteUi'

/** 推荐配色入口此刻开着吗（每次读，单测里改 localStorage 立即生效）。 */
export function paletteUi(): boolean {
  if (RECOMMENDED_PALETTE_UI) return true
  try {
    return window.localStorage.getItem(PALETTE_UI_DEV_KEY) === '1'
  } catch {
    return false
  }
}
