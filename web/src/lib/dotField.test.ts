import { describe, expect, it } from 'vitest'
import {
  densityAt,
  dotShown,
  FIELD_RADIUS,
  fieldGrid,
  frameAlpha,
  ign,
  IDLE,
  isIdle,
  isSparse,
  landField,
  OUTSIDE_REACH,
  stepField,
  type FieldState,
} from './dotField'

const SIZE = { w: 720, h: 220 }

function run(s: FieldState, dragging: boolean, cursor: { x: number; y: number } | null, frames: number) {
  let cur = s
  for (let i = 0; i < frames; i++) cur = stepField(cur, dragging, cursor, SIZE, 1000 / 60).state
  return cur
}

describe('dotField：主页拖放区的点阵聚拢', () => {
  it('点按整数物理像素画：1x 屏 1px，2x 屏 3px；间距 = 3 个点径；点阵居中、不出界', () => {
    for (const [dpr, dot] of [[1, 1], [1.25, 1], [2, 3], [3, 5]] as const) {
      const W = Math.round(SIZE.w * dpr)
      const H = Math.round(SIZE.h * dpr)
      const g = fieldGrid(W, H, dpr)
      expect(g.dot).toBe(dot)
      expect(Number.isInteger(g.dot)).toBe(true)
      expect(g.step).toBe(dot * 3)
      expect(g.ox).toBeGreaterThanOrEqual(0)
      expect(g.oy).toBeGreaterThanOrEqual(0)
      expect(g.ox + (g.cols - 1) * g.step + g.dot).toBeLessThanOrEqual(W)
      expect(g.oy + (g.rows - 1) * g.step + g.dot).toBeLessThanOrEqual(H)
      // 左右 / 上下留白相差不过 1 个物理像素（居中）
      expect(Math.abs(W - (g.ox + (g.cols - 1) * g.step + g.dot) - g.ox)).toBeLessThanOrEqual(1)
    }
  })

  it('疏密而不是深浅：稀点 = 每 3×3 取 1；密度 0 时只有稀点，密度 1 时每格都有', () => {
    let sparse = 0
    let total = 0
    for (let j = 0; j < 30; j++)
      for (let i = 0; i < 30; i++) {
        total++
        if (isSparse(i, j)) sparse++
        expect(dotShown(i, j, 0, 1)).toBe(isSparse(i, j))
        expect(dotShown(i, j, 1, 1)).toBe(true)
      }
    expect(sparse / total).toBeCloseTo(1 / 9, 2)
  })

  it('抖动阈值铺满 0..1、没有短周期（不出横竖格纹）', () => {
    const v = Array.from({ length: 64 * 64 }, (_, k) => ign(k % 64, Math.floor(k / 64)))
    expect(Math.min(...v)).toBeGreaterThanOrEqual(0)
    expect(Math.max(...v)).toBeLessThan(1)
    // 中间密度约一半的点出现
    const half = v.filter((t) => 0.5 > t * 0.98 + 0.01).length / v.length
    expect(half).toBeGreaterThan(0.4)
    expect(half).toBeLessThan(0.6)
    // 横向 4 格周期上不重复（Bayer 4×4 会完全重复）
    const repeats = Array.from({ length: 60 }, (_, i) => Math.abs(ign(i, 7) - ign(i + 4, 7)) < 1e-9).filter(Boolean).length
    expect(repeats).toBe(0)
  })

  it('静止什么都不画；拖进来稀点铺开、密区跟到光标，越近越密，同一帧同一个透明度', () => {
    expect(isIdle(IDLE)).toBe(true)
    expect(frameAlpha(IDLE, false)).toBe(0)
    const s = run(IDLE, true, { x: 200, y: 110 }, 90)
    expect(s.on).toBeGreaterThan(0.95)
    expect(s.c!.x).toBeCloseTo(200, 0)
    expect(densityAt(s, 200, 110, false)).toBeGreaterThan(0.9)
    expect(densityAt(s, 200 + FIELD_RADIUS / 2, 110, false)).toBeLessThan(densityAt(s, 200 + 10, 110, false))
    expect(densityAt(s, 200 + FIELD_RADIUS + 1, 110, false)).toBe(0)
    expect(frameAlpha(s, false)).toBeGreaterThan(0.3)
  })

  it('光标在卡外：密区停在最近的卡边上，越远越弱，够远就没有', () => {
    const near = run(IDLE, true, { x: 300, y: SIZE.h + 20 }, 120)
    expect(near.c!.y).toBeCloseTo(SIZE.h, 0)
    const far = run(IDLE, true, { x: 300, y: SIZE.h + 120 }, 120)
    expect(far.amp).toBeLessThan(near.amp)
    const gone = run(IDLE, true, { x: 300, y: SIZE.h + OUTSIDE_REACH + 5 }, 120)
    expect(gone.amp).toBeLessThan(0.01)
  })

  it('文字礼让：落在文字上的密度减半', () => {
    const s = run(IDLE, true, { x: 360, y: 110 }, 90)
    expect(densityAt(s, 360, 110, true)).toBeCloseTo(densityAt(s, 360, 110, false) / 2, 5)
  })

  it('松手：波纹从落点扩到最远的角，约半秒后回到静止；密团立刻散开、不在中心留斑', () => {
    let s = run(IDLE, true, { x: 100, y: 60 }, 60)
    s = landField(s, { x: 100, y: 60 }, SIZE)
    expect(s.waveMax).toBeCloseTo(Math.hypot(SIZE.w - 100, SIZE.h - 60), 3)
    let ms = 0
    let ampAt200 = 1
    while (!isIdle(s) && ms < 2000) {
      s = stepField(s, false, null, SIZE, 1000 / 60).state
      ms += 1000 / 60
      if (Math.abs(ms - 200) < 9) ampAt200 = s.amp
    }
    expect(isIdle(s)).toBe(true)
    expect(ms).toBeLessThan(700)
    expect(ampAt200).toBeLessThan(0.05)
  })

  it('拖走（不松手）：慢慢收回到静止', () => {
    let s = run(IDLE, true, { x: 100, y: 60 }, 60)
    let frames = 0
    while (!isIdle(s) && frames < 600) {
      s = stepField(s, false, null, SIZE, 1000 / 60).state
      frames++
    }
    expect(frames).toBeLessThan(600)
  })

  it('上一次的波纹还没播完又拖进来：波纹收掉，但这次拖动的状态保留（不回到静止）', () => {
    let s = run(IDLE, true, { x: 100, y: 60 }, 60)
    s = landField(s, { x: 100, y: 60 }, SIZE)
    // 松手后 200ms 又拖进来，光标在别处
    for (let i = 0; i < 12; i++) s = stepField(s, false, null, SIZE, 1000 / 60).state
    for (let i = 0; i < 60; i++) s = stepField(s, true, { x: 500, y: 100 }, SIZE, 1000 / 60).state
    expect(s.wave).toBe(-1)
    expect(isIdle(s)).toBe(false)
    expect(s.on).toBeGreaterThan(0.9)
    expect(s.c!.x).toBeGreaterThan(400)
    expect(densityAt(s, 500, 100, false)).toBeGreaterThan(0.5)
  })
})
