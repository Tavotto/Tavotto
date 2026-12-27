/** 元素树行首的系列小样：哪些角色有、跟着未重画的修改走、序列化稳定 */
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import { SeriesSwatch, seriesSwatchKey } from './SeriesSwatch'

const el = (role: string, values: Record<string, unknown>, extra: object = {}) =>
  ({ gid: 'g', role, label: role, editable: Object.entries(values).map(([prop, value]) => ({ prop, type: 'color', value })), ...extra }) as unknown as ManifestElement
const key = (e: ManifestElement, overrides: object[] = []) =>
  seriesSwatchKey({ id: 'p', type: 'panel', overrides } as unknown as PanelObject, e, { elements: [e] } as unknown as Manifest)
const html = (k: string) => renderToStaticMarkup(<SeriesSwatch swatch={k} />)

describe('系列小样', () => {
  it('曲线画自己的颜色；同样的事实得到同一个字符串', () => {
    const line = () => el('line', { color: '#0072B2', linestyle: '--' })
    expect(key(line())).toBe(key(line()))
    expect(html(key(line())!)).toContain('stroke="#0072B2"')
    expect(html(key(line())!)).toContain('stroke-dasharray="5 3"')
  })

  it('改了颜色、新图还没回来，小样先跟着变', () => {
    const k = key(el('line', { color: '#0072B2' }), [{ gid: 'g', prop: 'color', value: '#d55e00' }])!
    expect(k.toLowerCase()).toContain('#d55e00')
  })

  it('带标记的虚线用更密的节奏，两侧看得见断口', () => {
    const k = JSON.stringify(['line', { line: { color: '#111111', style: '--', width: 1 }, marker: { shape: { kind: 'named', name: 's' }, paints: [['#111111']] } }])
    expect(html(k)).toContain('stroke-dasharray="2.4 1.6"')
  })

  it('文字、坐标轴、色条，以及说不出颜色的系列没有小样，退回角色图标', () => {
    expect(key(el('title', { color: '#000000' }))).toBeUndefined()
    expect(key(el('ticks', { color: '#000000' }))).toBeUndefined()
    expect(key(el('line', { color: '#000000' }, { is_colorbar: true }))).toBeUndefined()
    expect(key(el('scatter', {}))).toBeUndefined()
  })
})

describe('小样说的必须是图上真有的', () => {
  const marker = (kind: string, paints = [['#111111', '#111111']]) => ({ shape: kind === 'named' ? { kind, name: 'o' } : { kind }, paints })
  const none = (e: ManifestElement, o: object[] = []) => expect(key(e, o)).toBeUndefined()

  it('误差棒用误差线自己的颜色，改了还没重画也立刻跟', () => {
    const bar = () => el('errorbar', { color: '#111111', ecolor: '#ff0000' })
    expect(key(bar())).toContain('#ff0000')
    expect(key(bar())).not.toContain('#111111')
    expect(key(bar(), [{ gid: 'g', prop: 'ecolor', value: '#00ff00' }])).toContain('#00ff00')
    // 整条改色会连误差线一起改
    expect(key(bar(), [{ gid: 'g', prop: 'color', value: '#0000ff' }])).toContain('#0000ff')
    expect(key(el('errorbar', { color: '#111111' }))).toContain('#111111')
  })

  it('线宽 0 不画线：没别的可画就退回角色图标，有标记只画标记', () => {
    none(el('line', { color: '#111111', linestyle: '-', linewidth: 0 }))
    none(el('errorbar', { color: '#111111', linewidth: 0 }))
    none(el('line', { color: '#111111', linestyle: 'None' }))
    const glyph = { line: { color: '#111111', style: '-', width: 1.5 }, marker: marker('named') }
    const k = key(el('line', { color: '#111111', linestyle: '-', linewidth: 1.5 }, { glyph }), [{ gid: 'g', prop: 'linewidth', value: 0 }])!
    expect(JSON.parse(k)[1].line).toBeUndefined()
    expect(JSON.parse(k)[1].marker).toBeDefined()
    none(el('line', { color: '#111111', linestyle: '-', linewidth: 1.5 }, { glyph: { line: glyph.line } }), [{ gid: 'g', prop: 'linewidth', value: 0 }])
  })

  it('认不出的散点形状不画成圆点', () => {
    for (const kind of ['multiple', 'too_complex', 'none']) none(el('scatter', {}, { glyph: { marker: marker(kind) } }))
    expect(key(el('scatter', {}, { glyph: { marker: marker('named') } }))).toBeDefined()
    // 引擎没给 glyph 的散点不拿柱子冒充
    none(el('scatter', { facecolor: '#111111' }))
  })

  it('看不见的系列没有小样', () => {
    none(el('line', { color: '#111111', linestyle: '-', visible: false }))
    none(el('line', { color: '#111111', linestyle: '-' }), [{ gid: 'g', prop: 'visible', value: false }])
    none(el('line', { color: '#111111', linestyle: '-', alpha: 0 }))
    none(el('scatter', { alpha: 0 }, { glyph: { marker: marker('named') } }))
    none(el('scatter', { visible: false }, { glyph: { marker: marker('named') } }))
    none(el('scatter', {}, { glyph: { marker: marker('named', [['none', 'none']]) } }))
    none(el('line', { color: 'none', linestyle: '-' }))
  })

  it('空心、边线宽 0、fill 关着的色块照实说', () => {
    const patch = (values: Record<string, unknown>) => JSON.parse(key(el('bar', values))!)[1].patch
    expect(patch({ facecolor: 'none', edgecolor: '#111111', linewidth: 1 })).toEqual({ face: 'none', edge: '#111111' })
    expect(patch({ facecolor: '#222222', edgecolor: '#111111', linewidth: 0 })).toEqual({ face: '#222222', edge: 'none' })
    none(el('bar', { facecolor: 'none', edgecolor: '#111111', linewidth: 0 }))
    none(el('fill', { facecolor: '#222222', fill: false, edgecolor: 'none' }))
    const dots = key(el('scatter', { linewidth: 0 }, { glyph: { marker: marker('named', [['none', '#111111']]) } }))
    expect(dots).toBeUndefined()
  })

  it('柱形系列跳过看不见的柱子', () => {
    const series = el('bar_series', { facecolor: '#aaaaaa', edgecolor: '#000000', linewidth: 0, visible: false }, { gid: 's' })
    ;(series.editable.find((f) => f.prop === 'visible') as { mixed?: boolean }).mixed = true
    const bar = (i: number, values: Record<string, unknown>) => el('bar', values, { gid: `s.bar_${i}` })
    const k = seriesSwatchKey({ id: 'p', type: 'panel', overrides: [] } as unknown as PanelObject, series, {
      elements: [series, bar(0, { facecolor: '#aaaaaa', visible: false }), bar(1, { facecolor: '#bbbbbb', edgecolor: '#000000', linewidth: 0, visible: true })],
    } as unknown as Manifest)!
    expect(JSON.parse(k)[1].patch).toEqual({ face: '#bbbbbb', edge: 'none' })
  })

  it('各点颜色不同的散点退回角色图标；整组改成一种颜色立刻恢复', () => {
    const paints = [['#111111', '#111111'], ['#222222', '#222222']]
    const dots = () => {
      const e = el('scatter', { facecolor: '#111111', edgecolor: '#111111' }, { glyph: { marker: marker('named', paints) } })
      Object.assign(e.editable[0], { mixed: true })
      Object.assign(e.editable[1], { mixed: true, follows: 'facecolor' })
      return e
    }
    none(dots())
    for (const value of ['#333333', '#111111']) expect(key(dots(), [{ gid: 'g', prop: 'facecolor', value }])).toContain(value)
    expect(key(el('scatter', {}, { glyph: { marker: marker('named', [paints[0], paints[0]]) } }))).toContain('#111111')
  })

  it('各柱颜色不同的系列退回角色图标，单根柱照旧；同色与整组改色有小样', () => {
    const series = el('bar_series', { facecolor: '#aaaaaa' }, { gid: 's' })
    const bar = (i: number, facecolor: string) => el('bar', { facecolor }, { gid: `s.bar_${i}` })
    const of = (e: ManifestElement, bars: ManifestElement[], overrides: object[] = []) =>
      seriesSwatchKey({ id: 'p', type: 'panel', overrides } as unknown as PanelObject, e, { elements: [series, ...bars] } as unknown as Manifest)
    const two = [bar(0, '#aaaaaa'), bar(1, '#bbbbbb')]
    expect(of(series, two)).toBeUndefined()
    expect(of(two[1], two)).toContain('#bbbbbb')
    expect(of(series, [bar(0, '#aaaaaa'), bar(1, '#aaaaaa')])).toContain('#aaaaaa')
    expect(of(series, two, [{ gid: 's', prop: 'facecolor', value: '#cccccc' }])).toContain('#cccccc')
    const mixed = el('fill', { facecolor: '#aaaaaa' })
    Object.assign(mixed.editable[0], { mixed: true })
    none(mixed)
  })
})
