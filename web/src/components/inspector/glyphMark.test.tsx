/**
 * 小图示照引擎说的图上样子画（`element.glyph`）：空心就是空心，没有连线就不画线，形状与图上一致。
 * 坏掉之后会怎样：图例卡里的方块散点变成一条色块，空心点变成实心，用户以为图画错了。
 */
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import type { GlyphFact, MarkerShape } from '@/lib/api'
import { ElementSample } from './ElementSample'
import { GlyphMark } from './GlyphMark'
import { MarkerGlyph } from './controls/MarkerPicker'

const dom = (node: React.ReactElement) => {
  const host = document.createElement('div')
  host.innerHTML = renderToStaticMarkup(<svg>{node}</svg>)
  return host
}
const square: MarkerShape = { kind: 'named', name: 's' }
const sample = (role: string, glyph: GlyphFact) => dom(<ElementSample role={role} v={() => undefined} glyph={glyph} />)

describe('GlyphMark', () => {
  it('空心标记只有描边', () => {
    const el = dom(<GlyphMark marker={{ shape: square, paints: [['none', '#ff0000']] }} />).querySelector('rect')!
    expect([el.getAttribute('fill'), el.getAttribute('stroke')]).toEqual(['none', '#ff0000'])
  })

  it('几种颜色轮着用', () => {
    const fill = (k: number) => dom(<GlyphMark k={k} marker={{ shape: square, paints: [['#ff0000', 'none'], ['#00ff00', 'none']] }} />).querySelector('rect')!.getAttribute('fill')
    expect([fill(0), fill(1), fill(2)]).toEqual(['#ff0000', '#00ff00', '#ff0000'])
  })

  it('半填充：裁掉一半填色，轮廓画全', () => {
    const host = dom(<MarkerGlyph code="o" fact={{ kind: 'named', name: 'o', half: 'right' }} />)
    expect(host.querySelector('clipPath rect')!.getAttribute('x')).toBe('6')
    expect([...host.querySelectorAll('circle')].map((c) => c.getAttribute('fill'))).toEqual(['currentColor', 'none'])
  })

  it('半填充从 matplotlib 切开的那条线分开，空心时看得见分隔线', () => {
    const half = (name: string, side: 'left' | 'top', face: string) =>
      dom(<MarkerGlyph code={name} fact={{ kind: 'named', name, half: side }} paint={{ face, edge: '#ff0000' }} />)
    // 星形、三角形不在正中间切
    expect(half('*', 'top', '#00ff00').querySelector('clipPath rect')!.getAttribute('height')).toBe('6.98')
    expect(half('<', 'left', '#00ff00').querySelector('clipPath rect')!.getAttribute('width')).toBe('6.56')
    const divide = half('o', 'left', 'none').querySelector('[data-marker-divide]')!
    expect([divide.getAttribute('d'), divide.getAttribute('stroke')]).toEqual(['M6 0V12', '#ff0000'])
    // 与填充同色的分隔线看不出来，不画
    expect(half('o', 'left', '#ff0000').querySelector('[data-marker-divide]')).toBeNull()
  })

  it('`*` 是填满的五角星，不是三条线', () => {
    const path = dom(<MarkerGlyph code="*" />).querySelector('path')!
    expect(path.getAttribute('fill')).toBe('currentColor')
    expect(path.getAttribute('d')!.match(/-?\d+\.\d+ -?\d+\.\d+/g)).toHaveLength(10)
  })
})

describe('小样张', () => {
  it('只有标记的曲线不画线，形状照图上的来', () => {
    const host = sample('line', { marker: { shape: square, paints: [['#336699', 'none']] } })
    expect(host.querySelectorAll('path')).toHaveLength(0)
    expect(host.querySelectorAll('[data-glyph-marker] rect')).toHaveLength(3)
  })

  it('没有标记的曲线只画线；不透明度带上', () => {
    const host = sample('line', { line: { color: '#336699', style: '--', width: 1 }, alpha: 0.3 })
    expect(host.querySelectorAll('[data-glyph-marker]')).toHaveLength(0)
    expect(host.querySelector('path')!.getAttribute('stroke-dasharray')).toBe('5 3')
    expect(host.querySelector('g')!.getAttribute('opacity')).toBe('0.3')
  })

  it('引擎没说时按取值画（样式刷只有取值）', () => {
    const v = (p: string) => ({ marker: '^', color: '#336699', linestyle: 'None' })[p]
    const host = dom(<ElementSample role="line" v={v} />)
    expect(host.querySelectorAll('[data-glyph-marker] path')).toHaveLength(3)
    expect(host.querySelectorAll('path')).toHaveLength(3)
  })

  it('按取值画时 `x` / `+` 带得出描边', () => {
    for (const role of ['line', 'scatter']) {
      for (const marker of ['x', '+']) {
        const v = (p: string) => ({ marker, color: '#336699', facecolor: '#336699', linestyle: 'None' })[p]
        const paths = [...dom(<ElementSample role={role} v={v} />).querySelectorAll('[data-glyph-marker] path')]
        expect(paths.length).toBeGreaterThan(0)
        expect(paths.every((el) => el.getAttribute('stroke') === '#336699')).toBe(true)
      }
    }
  })
})
