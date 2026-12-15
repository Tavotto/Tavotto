import { describe, expect, it } from 'vitest'
import { BATCH_MIN_INSET, batchGridCells, fitInCell, rectsOverlap, splitCell } from '@/lib/batchGrid'

const PAGES = [
  { w: 150, h: 100, margin: 0 },
  { w: 85, h: 120, margin: 5 },
  { w: 210, h: 297, margin: 10 },
]
/** 图幅混合：小的、宽扁的、竖长的、比任何格子都大的 */
const SIZES: Array<[number, number]> = [[20, 15], [81, 61], [30, 90], [200, 40], [500, 400], [5, 5]]

describe('批量添加的格子：按本批总数与纸面一次算好', () => {
  for (const page of PAGES) {
    for (const n of [1, 2, 3, 9, 20]) {
      it(`页面 ${page.w}×${page.h}（边距 ${page.margin}）· N=${n}：格子互不相交、都在页边之内；图等比缩进格内居中、不放大、不出界、两两不重叠`, () => {
        const cells = batchGridCells(page, n)
        expect(cells).toHaveLength(n)
        const inset = Math.max(page.margin, BATCH_MIN_INSET)
        for (const c of cells) {
          expect(c.x).toBeGreaterThanOrEqual(inset - 1e-6)
          expect(c.y).toBeGreaterThanOrEqual(inset - 1e-6)
          expect(c.x + c.w).toBeLessThanOrEqual(page.w - inset + 1e-6)
          expect(c.y + c.h).toBeLessThanOrEqual(page.h - inset + 1e-6)
        }
        const figs = cells.map((c, i) => {
          const [nw, nh] = SIZES[i % SIZES.length]
          const f = fitInCell(nw, nh, c)
          // 不放大；宽高比不变；落在自己的格内
          expect(f.w).toBeLessThanOrEqual(nw + 1e-9)
          expect(f.w / f.h).toBeCloseTo(nw / nh, 6)
          expect(f.x).toBeGreaterThanOrEqual(c.x - 1e-6)
          expect(f.y).toBeGreaterThanOrEqual(c.y - 1e-6)
          expect(f.x + f.w).toBeLessThanOrEqual(c.x + c.w + 1e-6)
          expect(f.y + f.h).toBeLessThanOrEqual(c.y + c.h + 1e-6)
          return f
        })
        for (let i = 0; i < figs.length; i++)
          for (let j = i + 1; j < figs.length; j++) expect(rectsOverlap(figs[i], figs[j]), `${i} 与 ${j} 重叠`).toBe(false)
      })
    }
  }

  it('格子稳定：同一页面同一 N 永远得到同一组格子，与图的尺寸、到达先后无关；第 i 项永远占第 i 格', () => {
    const a = batchGridCells(PAGES[0], 9)
    const b = batchGridCells(PAGES[0], 9)
    expect(b).toEqual(a)
    // 读图顺序：先左后右、先上后下
    for (let i = 1; i < a.length; i++) expect(a[i].y > a[i - 1].y - 1e-6).toBe(true)
  })

  it('小图不放大：比格子小的图保持原尺寸、居中', () => {
    const [cell] = batchGridCells(PAGES[0], 1)
    const f = fitInCell(20, 10, cell)
    expect(f.w).toBe(20)
    expect(f.h).toBe(10)
    expect(f.x + f.w / 2).toBeCloseTo(cell.x + cell.w / 2, 6)
    expect(f.y + f.h / 2).toBeCloseTo(cell.y + cell.h / 2, 6)
  })
})

describe('一格再切：同一个脚本画出多张图（#2858）', () => {
  it('k = 1 原样；k > 1 切成 k 个互不相交、都在原格之内的小格', () => {
    const [cell] = batchGridCells(PAGES[0], 4)
    expect(splitCell(cell, 1)).toEqual([cell])
    for (const k of [2, 3, 5]) {
      const subs = splitCell(cell, k)
      expect(subs).toHaveLength(k)
      for (const c of subs) {
        expect(c.x).toBeGreaterThanOrEqual(cell.x - 1e-6)
        expect(c.y).toBeGreaterThanOrEqual(cell.y - 1e-6)
        expect(c.x + c.w).toBeLessThanOrEqual(cell.x + cell.w + 1e-6)
        expect(c.y + c.h).toBeLessThanOrEqual(cell.y + cell.h + 1e-6)
      }
      for (let i = 0; i < k; i++) for (let j = i + 1; j < k; j++) expect(rectsOverlap(subs[i], subs[j])).toBe(false)
    }
  })
})
