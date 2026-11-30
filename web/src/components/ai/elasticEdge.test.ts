import { describe, expect, it } from 'vitest'
import { AMP, buildRing, landAt, RANGE, ringPath, stepSpring, targetsFor } from './elasticEdge'

const W = 336
const H = 96
const R = 16

/** 跑到停下（或最多 n 帧），回最后一帧的位移 */
function settle(cursor: { x: number; y: number } | null, n = 600) {
  const pts = buildRing(W, H, R)
  for (let i = 0; i < n; i++) if (!stepSpring(pts, targetsFor(pts, W, H, cursor), 1)) break
  return pts
}

describe('elasticEdge：输入框的弹性边', () => {
  it('取点落在圆角矩形上、法线朝外', () => {
    const pts = buildRing(W, H, R)
    expect(pts.length).toBeGreaterThanOrEqual(48)
    for (const p of pts) {
      // 每个点都在外框上：贴着某条边，或在某个圆角弧上
      const onEdge = Math.abs(p.y) < 1e-6 || Math.abs(p.y - H) < 1e-6 || Math.abs(p.x) < 1e-6 || Math.abs(p.x - W) < 1e-6
      const cx = p.x < W / 2 ? R : W - R
      const cy = p.y < H / 2 ? R : H - R
      const onArc = Math.abs(Math.hypot(p.x - cx, p.y - cy) - R) < 1e-6
      expect(onEdge || onArc).toBe(true)
      // 法线朝外：沿法线走一步离中心更远
      const c = { x: W / 2, y: H / 2 }
      expect(Math.hypot(p.x + p.nx - c.x, p.y + p.ny - c.y)).toBeGreaterThan(Math.hypot(p.x - c.x, p.y - c.y))
    }
  })

  it('没在拖 / 离得比 RANGE 远：一点不动', () => {
    const pts = buildRing(W, H, R)
    expect(Math.max(...targetsFor(pts, W, H, null))).toBe(0)
    expect(Math.max(...targetsFor(pts, W, H, { x: -RANGE - 1, y: H / 2 }))).toBe(0)
  })

  it('从左边靠近：鼓的是左边那段，最高不超过 AMP，落在输入框外的 12px 留白里', () => {
    const pts = settle({ x: -10, y: H / 2 })
    const peak = pts.reduce((a, p) => (p.d > a.d ? p : a))
    expect(peak.x).toBe(0)
    expect(peak.d).toBeGreaterThan(AMP * 0.5)
    for (const p of pts) expect(p.d).toBeLessThanOrEqual(AMP + 0.5)
    expect(AMP).toBeLessThan(12)
    // 远端（右边）几乎不动
    for (const p of pts.filter((q) => q.x === W)) expect(Math.abs(p.d)).toBeLessThan(0.1)
  })

  it('鼓包是圆的不是尖的：顶端的折角远小于两肩的坡度（尖顶的二阶差 = 2 倍坡度）', () => {
    const pts = settle({ x: W / 2, y: -10 })
    const i = pts.reduce((best, p, k) => (p.d > pts[best].d ? k : best), 0)
    const bend = 2 * pts[i].d - pts[i - 1].d - pts[i + 1].d
    const slope = Math.max(...pts.slice(1).map((p, k) => Math.abs(p.d - pts[k].d)))
    expect(bend).toBeLessThan(0.5 * slope)
  })

  it('跨过边那一刻目标位移连续，不回抽', () => {
    const pts = buildRing(W, H, R)
    const out = targetsFor(pts, W, H, { x: -0.01, y: H / 2 })
    const inn = targetsFor(pts, W, H, { x: 0.01, y: H / 2 })
    expect(Math.abs(Math.max(...out) - Math.max(...inn))).toBeLessThan(0.3)
  })

  it('进框深了只留一点张力', () => {
    const t = targetsFor(buildRing(W, H, R), W, H, { x: W / 2, y: H / 2 })
    expect(Math.max(...t)).toBeLessThan(2)
    expect(Math.min(...t)).toBeGreaterThan(1)
  })

  it('拖走后回到 0 并停下（不会晃个没完）', () => {
    const pts = settle({ x: -10, y: H / 2 }, 200)
    let frames = 0
    while (stepSpring(pts, targetsFor(pts, W, H, null), 1) && frames < 600) frames++
    expect(frames).toBeLessThan(600)
    for (const p of pts) expect(Math.abs(p.d)).toBeLessThan(0.1)
  })

  it('松手接住：落点那段往里陷得比远端深，最后回到 0', () => {
    const pts = buildRing(W, H, R)
    landAt(pts, W, H, { x: 20, y: H / 2 })
    for (let i = 0; i < 4; i++) stepSpring(pts, targetsFor(pts, W, H, null), 1)
    const near = pts.find((p) => p.x === 0 && Math.abs(p.y - H / 2) < 6)!
    const far = pts.find((p) => p.x === W && Math.abs(p.y - H / 2) < 6)!
    expect(near.d).toBeLessThan(far.d)
    expect(near.d).toBeLessThan(0)
    let frames = 0
    while (stepSpring(pts, targetsFor(pts, W, H, null), 1) && frames < 600) frames++
    expect(frames).toBeLessThan(600)
  })

  it('路径闭合、点数对得上', () => {
    const pts = buildRing(W, H, R)
    const d = ringPath(pts)
    expect(d.startsWith('M')).toBe(true)
    expect(d.endsWith('Z')).toBe(true)
    expect(d.match(/C/g)!.length).toBe(pts.length)
  })
})
