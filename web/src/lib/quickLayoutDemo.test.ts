import { describe, expect, it } from 'vitest'
import manifest from '@/components/hints/quickLayoutPreview/manifest.json'
import { buildScene, SCENE_PAPER } from './quickLayoutDemo'

type Axes = number[] // [x, y, w, h] 图幅分数，y 向下
const frame = (p: { x: number; y: number; w: number; h: number }, a: Axes) => ({
  left: p.x + a[0] * p.w,
  right: p.x + (a[0] + a[2]) * p.w,
  top: p.y + a[1] * p.h,
  bottom: p.y + (a[1] + a[3]) * p.h,
})

describe('quickLayoutDemo', () => {
  const { figures } = buildScene()
  const axes = (id: string, v: 'messy' | 'tidy') => manifest.figures.find((f) => f.id === id)![v].axes

  it('两版都在纸面里', () => {
    expect(figures).toHaveLength(4)
    for (const f of figures) {
      for (const p of [f.messy, f.tidy]) {
        expect(p.x).toBeGreaterThanOrEqual(SCENE_PAPER.x - 0.01)
        expect(p.x + p.w).toBeLessThanOrEqual(SCENE_PAPER.x + SCENE_PAPER.w + 0.01)
        expect(p.y).toBeGreaterThanOrEqual(SCENE_PAPER.y - 0.01)
        expect(p.y + p.h).toBeLessThanOrEqual(SCENE_PAPER.y + SCENE_PAPER.h + 0.01)
      }
    }
  })

  it('排好版（求解器的结果）：2 × 2，同列图幅相同，同行绘图框上下边对齐，同列左右边对齐', () => {
    const [a, b, c, d] = figures
    expect(a.tidy.w).toBeCloseTo(b.tidy.w, 4)
    expect(a.tidy.w).toBeCloseTo(c.tidy.w, 4)
    expect(a.tidy.x).toBeCloseTo(c.tidy.x, 4)
    expect(b.tidy.x).toBeCloseTo(d.tidy.x, 4)
    const [fa, fb, fc, fd] = [a, b, c, d].map((f) => frame(f.tidy, axes(f.id, 'tidy')))
    expect(fa.top).toBeCloseTo(fb.top, 1)
    expect(fa.bottom).toBeCloseTo(fb.bottom, 1)
    expect(fc.top).toBeCloseTo(fd.top, 1)
    expect(fc.bottom).toBeCloseTo(fd.bottom, 1)
    expect(fa.left).toBeCloseTo(fc.left, 1)
    expect(fa.right).toBeCloseTo(fc.right, 1)
    expect(fb.left).toBeCloseTo(fd.left, 1)
    expect(fb.right).toBeCloseTo(fd.right, 1)
  })

  it('乱放版：图幅各不相同、绘图框位置与宽高各不相同（否则演示不出「整理」），并且全部水平放正（没有旋转字段）', () => {
    expect(new Set(figures.map((f) => `${f.messy.w.toFixed(2)}x${f.messy.h.toFixed(2)}`)).size).toBe(4)
    const frames = figures.map((f) => frame(f.messy, axes(f.id, 'messy')))
    expect(new Set(frames.map((r) => (r.right - r.left).toFixed(1))).size).toBeGreaterThan(2)
    expect(Math.abs(frames[0].bottom - frames[1].bottom)).toBeGreaterThan(1)
    for (const f of figures) expect(Object.keys(f.messy).sort()).toEqual(['h', 'w', 'x', 'y'])
  })
})
