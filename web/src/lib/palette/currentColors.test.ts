import { describe, expect, it } from 'vitest'
import type { Manifest } from '@/lib/api'
import type { ColorGroup } from './colorKeys'
import { currentGroupColors } from './currentColors'

const manifest = (color: unknown) =>
  ({ elements: [{ gid: 'l0', editable: [{ prop: 'color', value: color }] }] }) as unknown as Manifest
const group = (panels: string[]) =>
  ({ key: 'k', series: panels.map((panelId) => ({ panelId, gid: 'l0', prop: 'color' })) }) as unknown as ColorGroup

describe('currentGroupColors：组在图上此刻的真实颜色', () => {
  const by: Record<string, Manifest> = { a: manifest('#FF0000'), b: manifest('#ff0000'), c: manifest('#0000ff'), d: manifest(['#111111', '#222222']) }
  const of = (panels: string[]) => currentGroupColors([group(panels)], (id) => by[id]).get('k')

  it('同色去重（不分大小写），跨图不同色各留一颗、按出现顺序', () => {
    expect(of(['a', 'b'])).toEqual(['#ff0000'])
    expect(of(['c', 'a', 'b'])).toEqual(['#0000ff', '#ff0000'])
  })

  it('逐点上色与还没出图的读不出来：空，不编颜色', () => {
    expect(of(['d'])).toEqual([])
    expect(of(['missing'])).toEqual([])
  })
})
