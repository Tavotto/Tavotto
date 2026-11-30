import { describe, expect, it } from 'vitest'
import { graphicRank, inkOf } from './chartSceneNodes'

describe('chart scene node heuristics', () => {
  it('treats black, white and none as no ink', () => {
    expect(inkOf({ stroke: '#000000' })).toBeUndefined()
    expect(inkOf({ stroke: 'none', fill: '#FFF' })).toBeUndefined()
    expect(inkOf({ stroke: '#1f77b4' })).toBe('#1f77b4')
    expect(inkOf({ stroke: 'none', fill: 'rgb(31, 119, 180)' })).toBe('rgb(31, 119, 180)')
  })
  it('ranks coloured marks before axes chrome and groups', () => {
    const nodes = [
      { id: 'axes_1', tag: 'g' },
      { id: 'spine_left', tag: 'path', stroke: '#000' },
      { id: 'line2d_1', tag: 'path', stroke: '#1f77b4' },
      { id: 'path_9', tag: 'path' },
    ]
    expect([...nodes].sort((a, b) => graphicRank(a) - graphicRank(b)).map(n => n.id))
      .toEqual(['line2d_1', 'path_9', 'spine_left', 'axes_1'])
  })
})
