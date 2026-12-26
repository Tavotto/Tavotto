import { describe, expect, it } from 'vitest'

import type { ManifestElement } from './api'
import { markerFollows } from './markerFollows'

const line = (face?: string, edge?: string, half?: string) => ({
  gid: 'axes_0.lines_0',
  role: 'line',
  editable: [
    { prop: 'marker', type: 'enum', value: 'o', marker_current: { kind: 'named', name: 'o', ...(half ? { half } : {}) } },
    { prop: 'markerfacecolor', type: 'color', value: '#112233', ...(face ? { follows: face } : {}) },
    { prop: 'markeredgecolor', type: 'color', value: '#112233', ...(edge ? { follows: edge } : {}) },
  ],
}) as unknown as ManifestElement

describe('标记颜色跟不跟曲线色', () => {
  it('只认引擎给的 follows', () => {
    expect(markerFollows(line('color', 'color'), [])).toEqual({ face: true, edge: true })
    // 另设过的颜色恰好与曲线同色，也不跟
    expect(markerFollows(line(), [])).toEqual({ face: false, edge: false })
  })

  it('还没画回来的另设、半填充的面色都不跟', () => {
    const pending = [{ gid: 'axes_0.lines_0', prop: 'markerfacecolor', value: '#ff8800' }]
    expect(markerFollows(line('color', 'color'), pending)).toEqual({ face: false, edge: true })
    expect(markerFollows(line('color', 'color', 'left'), [])).toEqual({ face: false, edge: true })
  })

  it('不是曲线就没有这项事实', () => {
    expect(markerFollows({ ...line(), role: 'patch' }, [])).toBeUndefined()
  })
})
