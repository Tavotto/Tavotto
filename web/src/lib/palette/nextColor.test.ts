import { describe, expect, it } from 'vitest'
import { deltaE } from './cvd'
import { nextColor } from './nextColor'
import { MIN_DELTA_E } from './rank'
import { STARTER_COLORS } from './userPalettes'

describe('再加一种颜色', () => {
  it.each(['categorical', 'colormap'] as const)('%s：连着加到 12 种，每次都是合法色号，与上一颗看得出不同', (use) => {
    const colors = [...STARTER_COLORS[use]]
    while (colors.length < 12) {
      const c = nextColor(colors, use)
      expect(c).toMatch(/^#[0-9a-f]{6}$/)
      expect(deltaE(c, colors[colors.length - 1])).toBeGreaterThan(5)
      colors.push(c)
    }
  })

  it('分类配色：新的一种与已有的每一种都分得开', () => {
    for (const from of [['#33658a', '#e07a5f'], ['#000000', '#ffffff'], ['#1b9e77', '#d95f02', '#7570b3']]) {
      const c = nextColor(from, 'categorical')
      expect(Math.min(...from.map((x) => deltaE(x, c)))).toBeGreaterThan(MIN_DELTA_E)
    }
  })

  it.each([['#ffffff', '#000000'], ['#000000', '#ffffff']])('数值配色末端已经到头（%s → %s）：折回来，不加出一模一样的', (a, b) => {
    expect(deltaE(nextColor([a, b], 'colormap'), b)).toBeGreaterThan(5)
  })
})
