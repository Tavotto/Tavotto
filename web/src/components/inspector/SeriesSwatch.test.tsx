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
