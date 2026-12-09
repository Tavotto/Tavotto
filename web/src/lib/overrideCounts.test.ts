import { describe, expect, it } from 'vitest'
import type { PanelOverride } from '@/types/document'
import { overrideCounts, userEditCount } from './overrideCounts'

const ov = (gid: string, prop: string): PanelOverride => ({ gid, prop, value: 1 })

describe('overrideCounts：恢复动作的对象与数量', () => {
  const overrides = [
    ov('axes_0.title', 'fontsize'),
    ov('axes_0.title', 'color'),
    ov('axes_0.xlabel', 'fontsize'),
    ov('figure', 'size_mm'),
  ]

  it('元素数只算落在该 gid 上的，整图数是全部', () => {
    expect(overrideCounts(overrides, 'axes_0.title')).toEqual({ element: 2, figure: 4 })
    expect(overrideCounts(overrides, 'axes_0.xlabel')).toEqual({ element: 1, figure: 4 })
  })

  it('没有 gid（选中的是整张图）时元素数为 0，整图数不受影响', () => {
    expect(overrideCounts(overrides, null)).toEqual({ element: 0, figure: 4 })
    expect(overrideCounts(overrides, undefined)).toEqual({ element: 0, figure: 4 })
  })

  it('这个元素上一项都没有时元素数为 0，而不是把别的元素的算进来', () => {
    expect(overrideCounts(overrides, 'axes_0.ylabel')).toEqual({ element: 0, figure: 4 })
    expect(overrideCounts([], 'axes_0.title')).toEqual({ element: 0, figure: 0 })
  })
})

describe('「用脚本重画」那条记号不算用户改的', () => {
  const redraw = { gid: 'figure', prop: 'frame', value: 'savefig' }
  const edit = { gid: 'axes_0.legend', prop: 'fontsize', value: 9 }
  it('整张图的数不数它；单独一条时是 0', () => {
    expect(userEditCount([redraw])).toBe(0)
    expect(overrideCounts([redraw], null).figure).toBe(0)
    expect(overrideCounts([redraw, edit], null).figure).toBe(1)
  })
  it('选中「整张图」元素时也不数它；别的 figure.* 属性照数', () => {
    expect(overrideCounts([redraw], 'figure').element).toBe(0)
    expect(overrideCounts([{ gid: 'figure', prop: 'frame', value: 'tight' }], 'figure').element).toBe(1)
  })
})
