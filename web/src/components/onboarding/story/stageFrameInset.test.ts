/**
 * 画框留白（`frameInset`）：Windows 无框窗右上角的窗口按钮（`WindowControls`，压在引导层之上、高 44）
 * 落在画框上方的留白里，不压在舞台里的页签 / 缩放上（Lab 真窗口 1024×688 截图：两个「×」叠在一起）。
 */
import { describe, expect, it } from 'vitest'
import { WINDOW_CONTROLS_HEIGHT } from '@/lib/desktop'
import { frameInset } from './StageFrame'

describe('frameInset', () => {
  it('浏览器 / macOS：上、左留白 22；超大屏多出来的宽度均分成留白', () => {
    expect(frameInset(600, 'native')).toBe(22)
    expect(frameInset(600, 'overlay')).toBe(22)
    expect(frameInset(22 + 1500 + 200, 'native')).toBe(22 + 100)
  })
  it('Windows 无框窗：留白至少是窗口按钮那一条的高，窗口按钮整个落在画框之上', () => {
    expect(frameInset(600, 'menu-button')).toBe(WINDOW_CONTROLS_HEIGHT)
    expect(frameInset(600, 'menu-button')).toBeGreaterThanOrEqual(44)
    expect(frameInset(44 + 1500 + 200, 'menu-button')).toBe(44 + 100)
  })
})
