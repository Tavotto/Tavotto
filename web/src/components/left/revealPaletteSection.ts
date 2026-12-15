import { useUiStore } from '@/store/uiStore'
import { useStyleScopeStore } from './styleScope'

/**
 * 从取色面板的「配色 ›」跳到样式面板画布档的「配色」一节：切左栏到「样式」、档位切到「画布」，
 * 等那一节挂上后把它滚到可见区顶上（左栏刚打开、画布档刚换上，最多等十几帧）。
 */
export function revealPaletteSection(): void {
  useStyleScopeStore.getState().setScope('canvas')
  useUiStore.getState().setLeftTab('style')
  let frames = 0
  const tick = () => {
    const el = document.querySelector<HTMLElement>('[data-palette-section]')
    if (el) {
      el.scrollIntoView({ block: 'start', behavior: 'smooth' })
      return
    }
    if (++frames < 20) requestAnimationFrame(tick)
  }
  requestAnimationFrame(tick)
}
