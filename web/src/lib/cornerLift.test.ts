import { describe, expect, it } from 'vitest'
import { CORNER_EDGE, cornerLiftBottom, mergeCornerStyle } from './cornerLift'

const tb = (left: number, width: number, top = 840) => ({ left, right: left + width, top, width, height: 40 })

describe('cornerLiftBottom：右下角的卡让开通知轨与底部工具栏', () => {
  it('大窗口、工具栏在卡左边：保持贴底', () => {
    expect(cornerLiftBottom({ viewportWidth: 1920, viewportHeight: 1080, railTop: null, rightOpen: false, toolbar: tb(600, 700, 1020) })).toBeNull()
  })
  it('工具栏右端够到卡那一带：抬到工具栏上方 8px（量真实的盒）', () => {
    expect(cornerLiftBottom({ viewportWidth: 1440, viewportHeight: 900, railTop: null, rightOpen: false, toolbar: tb(680, 520, 840) })).toBe(900 - 840 + 8)
    expect(cornerLiftBottom({ viewportWidth: 1440, viewportHeight: 900, railTop: null, rightOpen: false, toolbar: tb(680, 520, 820) })).toBe(900 - 820 + 8)
  })
  it('窄窗口工具栏整段在卡下面：同样抬高', () => {
    expect(cornerLiftBottom({ viewportWidth: 1280, viewportHeight: 720, railTop: null, rightOpen: false, toolbar: tb(500, 700, 660) })).toBe(720 - 660 + 8)
  })
  it('工具栏收成图标变窄、不再碰到卡：落回贴底；没挂工具栏也贴底', () => {
    expect(cornerLiftBottom({ viewportWidth: 1280, viewportHeight: 720, railTop: null, rightOpen: false, toolbar: tb(500, 300, 660) })).toBeNull()
    expect(cornerLiftBottom({ viewportWidth: 1280, viewportHeight: 720, railTop: null, rightOpen: false, toolbar: null })).toBeNull()
  })
  it('与通知轨合成：取最高的顶边；属性栏开着时通知轨不算', () => {
    const base = { viewportWidth: 1280, viewportHeight: 720, toolbar: tb(500, 700, 660) }
    expect(cornerLiftBottom({ ...base, railTop: 600, rightOpen: false })).toBe(720 - 600 + 8)
    expect(cornerLiftBottom({ ...base, railTop: 650, rightOpen: false })).toBe(78)
    expect(cornerLiftBottom({ ...base, railTop: 400, rightOpen: true })).toBe(720 - 660 + 8)
  })
})

describe('mergeCornerStyle：准备卡避让与抬高合成一个 style', () => {
  it('没有避让：只有抬高或什么都没有', () => {
    expect(mergeCornerStyle(null, null)).toBeUndefined()
    expect(mergeCornerStyle(null, 80)).toEqual({ bottom: 80 })
  })
  it('避让在上方：取高者', () => {
    expect(mergeCornerStyle({ bottom: 300 }, 80)).toEqual({ bottom: 300 })
    expect(mergeCornerStyle({ bottom: 40 }, 80)).toEqual({ bottom: 80 })
  })
  it('避让在左侧：保留，并仍带抬高', () => {
    expect(mergeCornerStyle({ right: 340 }, 80)).toEqual({ right: 340, bottom: 80 })
    expect(mergeCornerStyle({ right: 340 }, null)).toEqual({ right: 340 })
  })
  it('常量', () => {
    expect(CORNER_EDGE).toBe(16)
  })
})
