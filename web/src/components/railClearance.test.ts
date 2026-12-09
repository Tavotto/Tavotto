import { describe, expect, it } from 'vitest'
import { railClearance } from './railClearance'

// 画布列 364..1072 × 44..854（QA 1207 截图 01 的尺寸）
const column = { left: 364, top: 44, right: 1072, bottom: 854 }

describe('railClearance：通知轨让开准备卡 / 角标', () => {
  it('没有准备卡：不让', () => {
    expect(railClearance(column, null)).toBeNull()
  })
  it('右下角标（约 235 宽）：轨的右边界收到角标左边再留 8px', () => {
    const pill = { left: 825, top: 755, right: 1060, bottom: 790 }
    expect(railClearance(column, pill)).toEqual({ right: 1072 - 825 + 8 })
  })
  it('剩下的宽度放不下一条通知（窄窗口 / 展开的 400 宽卡）：整条抬到卡的上方', () => {
    const card = { left: 600, top: 400, right: 1060, bottom: 790 }
    expect(railClearance(column, card)).toEqual({ bottom: 854 - 400 + 8 })
  })
  it('卡不在这一列里：不让', () => {
    expect(railClearance(column, { left: 10, top: 10, right: 100, bottom: 50 })).toBeNull()
  })
  it('卡几乎占满列高、上方放不下整条轨：不抬（会被裁掉），退回收右边界（Codex #2664）', () => {
    const tall = { left: 600, top: 60, right: 1060, bottom: 840 }
    expect(railClearance(column, tall, 120)).toEqual({ right: 1072 - 600 + 8 })
  })
  it('上方放得下整条轨：照旧抬到卡上方', () => {
    const card = { left: 600, top: 400, right: 1060, bottom: 790 }
    expect(railClearance(column, card, 120)).toEqual({ bottom: 854 - 400 + 8 })
  })
})
