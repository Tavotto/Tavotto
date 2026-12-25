/** 刚改完、画面还没回来：小图示与属性栏显示新值；没有填充的柱不画成灰色 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it } from 'vitest'

import type { EditableField, GlyphFact, Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import { ElementSample } from './ElementSample'
import { freshMarkerShape, pendingElementGlyph, pendingLegendGlyph, sampleValues } from './pendingGlyph'
import { currentOf, fieldMixed } from './textStyleModel'

;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const f = (prop: string, value: unknown, extra: Partial<EditableField> = {}) => ({ prop, type: 'text', value, ...extra }) as EditableField
const el = (role: string, gid: string, editable: EditableField[], glyph?: GlyphFact) => ({ gid, role, editable, glyph }) as unknown as ManifestElement
const panel = (...o: [string, string, unknown][]) => ({ overrides: o.map(([gid, prop, value]) => ({ gid, prop, value })) }) as unknown as PanelObject

const line = (follows = true) =>
  el('line', 'l', [
    f('color', '#111111'), f('linestyle', '-'), f('linewidth', 1.5), f('marker', 'o'), f('alpha', 1),
    f('markerfacecolor', '#111111', follows ? { follows: 'color' } : {}),
    f('markeredgecolor', '#111111', follows ? { follows: 'color' } : {}),
  ], { line: { color: '#111111', style: '-', width: 1.5 }, marker: { shape: { kind: 'named', name: 'o' }, paints: [['#111111', '#111111']] } })

describe('画面还没回来时的小图示', () => {
  it('改曲线颜色：跟着走的标记颜色一起换，单独设过的不动', () => {
    const p = panel(['l', 'color', '#ff0000'])
    expect(pendingElementGlyph(p, line())).toMatchObject({ line: { color: '#ff0000' }, marker: { paints: [['#ff0000', '#ff0000']] } })
    expect(pendingElementGlyph(p, line(false))!.marker!.paints).toEqual([['#111111', '#111111']])
    expect(currentOf(p, line(), 'markerfacecolor')).toBe('#ff0000')
    expect(currentOf(p, line(false), 'markerfacecolor')).toBe('#111111')
    // 自己设过的优先于跟随
    expect(currentOf(panel(['l', 'color', '#ff0000'], ['l', 'markerfacecolor', '#00ff00']), line(), 'markerfacecolor')).toBe('#00ff00')
  })

  it('换标记、去标记、去连线、改不透明度都立刻体现；没改就是引擎说的样子', () => {
    expect(pendingElementGlyph(panel(), line())).toEqual(line().glyph)
    expect(pendingElementGlyph(panel(['l', 'marker', 's']), line())!.marker!.shape).toEqual({ kind: 'named', name: 's' })
    expect(pendingElementGlyph(panel(['l', 'marker', 'None']), line())!.marker).toBeUndefined()
    expect(pendingElementGlyph(panel(['l', 'linestyle', 'None']), line())!.line).toBeUndefined()
    expect(pendingElementGlyph(panel(['l', 'alpha', 0.4]), line())!.alpha).toBe(0.4)
  })

  it('多色散点统一改填充：跟着填充的描边不再说「多个值」', () => {
    const s = el('scatter', 's', [f('facecolor', '#ff0000', { mixed: true }), f('edgecolor', '#ff0000', { mixed: true, follows: 'facecolor' })],
      { marker: { shape: { kind: 'named', name: 'o' }, paints: [['#ff0000', '#ff0000'], ['#0000ff', '#0000ff']] } })
    const p = panel(['s', 'facecolor', '#00ff00'])
    expect(fieldMixed(p, s, 'edgecolor')).toBe(false)
    expect(fieldMixed(panel(), s, 'edgecolor')).toBe(true)
    expect(pendingElementGlyph(p, s)!.marker!.paints).toEqual([['#00ff00', '#00ff00'], ['#00ff00', '#00ff00']])
  })
})

describe('图例项改颜色，画面还没回来', () => {
  const recolor = (editable: EditableField[], glyph: GlyphFact) => pendingLegendGlyph(panel(['t', 'handle_color', '#123456']), el('legend_text', 't', editable, glyph))
  const paints: [string, string][] = [['#ffffff', '#d62728']]
  const marker = { shape: { kind: 'named', name: 'o' } as const, paints }
  it('没有连线的白芯标记只换描边；散点的示意换填充', () => {
    expect(recolor([f('handle_color', '#d62728'), f('handle_linestyle', 'None')], { marker }).marker!.paints).toEqual([['#ffffff', '#123456']])
    expect(recolor([f('handle_color', '#ffffff')], { marker }).marker!.paints).toEqual([['#123456', '#d62728']])
  })
  it('不填充的色块换描边，填充的换填充', () => {
    expect(recolor([f('handle_color', '#8c564b')], { patch: { face: 'none', edge: '#8c564b' } }).patch).toEqual({ face: 'none', edge: '#123456' })
    expect(recolor([f('handle_color', '#8c564b')], { patch: { face: '#8c564b', edge: '#000000' } }).patch).toEqual({ face: '#123456', edge: '#000000' })
  })
})

describe('半填充的标记换形状', () => {
  it('仍是半填充；没有面的 `x` 与去掉标记除外', () => {
    const half = { kind: 'named', name: 'o', half: 'left' } as const
    expect(freshMarkerShape('*', half)).toEqual({ kind: 'named', name: '*', half: 'left' })
    for (const name of ['x', '+', 'None']) expect(freshMarkerShape(name, half)).toEqual({ kind: 'named', name })
  })
})

describe('柱形小样张', () => {
  const m = { elements: [el('bar_series', 'b', [f('facecolor', '#111111')]), el('bar', 'b.bar_0', [f('facecolor', '#111111')]), el('bar', 'b.bar_1', [f('facecolor', '#111111')])] } as unknown as Manifest
  it('整组改色时，单独改过的那根留着自己的颜色', () => {
    expect(sampleValues('b', m, panel(['b', 'facecolor', '#ff0000'], ['b.bar_1', 'facecolor', '#00ff00']))('facecolor')).toEqual(['#ff0000', '#00ff00'])
  })
  it('无填充就不填，不顶上灰色', () => {
    const host = document.createElement('div')
    const root = createRoot(host)
    act(() => root.render(<ElementSample role="bar" v={(p) => (p === 'facecolor' ? 'none' : '#123456')} />))
    expect([...host.querySelectorAll('rect')].map((r) => r.getAttribute('fill'))).toEqual(['none', 'none', 'none', 'none'])
    act(() => root.unmount())
  })
})
