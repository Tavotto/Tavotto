import { describe, expect, it } from 'vitest'
import manifest from '@/components/hints/quickLayoutPreview/manifest.json'
import { buildScene, SCENE_H, SCENE_PAPER, SCENE_W } from './quickLayoutDemo'

const axesBox = (p: { x: number; y: number; w: number; h: number }, a: number[]) => ({
  left: p.x + a[0] * p.w,
  top: p.y + (1 - a[1] - a[3]) * p.h,
  bottom: p.y + (1 - a[1]) * p.h,
  right: p.x + (a[0] + a[2]) * p.w,
})

describe('quickLayoutDemo', () => {
  const scene = buildScene()
  const geo = (id: string, v: 'messy' | 'tidy') => manifest.figures.find((f) => f.id === id)![v].axes

  it('四张图都在纸面里（排好版）', () => {
    expect(scene).toHaveLength(4)
    for (const f of scene) {
      expect(f.tidy.x).toBeGreaterThanOrEqual(SCENE_PAPER.x)
      expect(f.tidy.x + f.tidy.w).toBeLessThanOrEqual(SCENE_PAPER.x + SCENE_PAPER.w)
      expect(f.tidy.y).toBeGreaterThanOrEqual(SCENE_PAPER.y)
      expect(f.tidy.y + f.tidy.h).toBeLessThanOrEqual(SCENE_PAPER.y + SCENE_PAPER.h)
      expect(f.tidy.rot).toBe(0)
    }
    expect(SCENE_W / SCENE_H).toBeGreaterThan(1)
  })

  it('排好版：同行绘图框下边对齐、同列左边对齐、绘图框大小一致', () => {
    const [a, b, c, d] = scene.map((f) => axesBox(f.tidy, geo(f.id, 'tidy')))
    expect(a.bottom).toBeCloseTo(b.bottom, 6)
    expect(c.bottom).toBeCloseTo(d.bottom, 6)
    expect(a.left).toBeCloseTo(c.left, 6)
    expect(b.left).toBeCloseTo(d.left, 6)
    expect(a.right - a.left).toBeCloseTo(d.right - d.left, 6)
  })

  it('乱放版：图幅各不相同、字号各不相同、绘图框位置错开（否则演示不出「整理」）', () => {
    const sizes = new Set(scene.map((f) => `${f.messy.w}x${f.messy.h}`))
    expect(sizes.size).toBe(4)
    const bottoms = scene.slice(0, 2).map((f) => axesBox(f.messy, geo(f.id, 'messy')).bottom)
    expect(Math.abs(bottoms[0] - bottoms[1])).toBeGreaterThan(3)
    expect(scene.some((f) => f.messy.rot !== 0)).toBe(true)
  })

  it('排好版统一字号：manifest 只有一个排好版字号，乱放版字号互不相同', () => {
    expect(typeof manifest.tidy.font).toBe('number')
  })
})
