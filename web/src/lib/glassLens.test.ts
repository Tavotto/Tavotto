/** 对比玻璃的像素与几何（ADR 0206 修订 2026-12-22）：核心承诺是数据保真——中间逐像素原样、边缘不把图映出两份。 */
import { expect, it } from 'vitest'
import { AMP_MAX, coverage, lensPixels, lensWindows, rimShift, SLAB_AMP, WINDOW_AMP, type RasterPair } from './glassLens'

/** 每个像素的红 = 列号、绿 = 行号；蓝区分修改前（0）/ 修改后（255） */
function pair(w: number, h: number): RasterPair {
  const make = (blue: number) => {
    const d = new Uint8ClampedArray(w * h * 4)
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) d.set([x, y, blue, 255], (y * w + x) * 4)
    return d
  }
  return { w, h, dpr: 1, before: make(0), after: make(255) }
}
const px = (l: { w: number; data: Uint8ClampedArray }, x: number, y: number) => [...l.data.slice((y * l.w + x) * 4, (y * l.w + x) * 4 + 4)]

it('折射不折返：离边越远取样点越远（两种幅度、含超限的幅度），圈外位移为 0', () => {
  for (const amp of [WINDOW_AMP, SLAB_AMP, 5]) {
    let last = -Infinity
    for (let d = 0; d <= 40; d += 0.25) {
      const at = d + rimShift(d, 26, amp)
      expect(at).toBeGreaterThan(last)
      last = at
    }
  }
  expect(rimShift(26, 26, AMP_MAX)).toBe(0)
  expect(rimShift(0, 26, AMP_MAX)).toBeGreaterThan(5)
})

it('窗口中间逐像素就是原图；按分隔线左取修改前、右取修改后', () => {
  const l = lensPixels(pair(100, 80), { x: 10, y: 10, w: 60, h: 50, r: 8, rim: 10, amp: WINDOW_AMP, edge: 40 })
  expect(px(l, 20, 25)).toEqual([30, 35, 0, 255])
  expect(px(l, 35, 25)).toEqual([45, 35, 255, 255])
  // 圆角外不画
  expect(px(l, 0, 0)[3]).toBe(0)
  // 边上确实弯了
  expect(px(l, 0, 25)[0]).toBeGreaterThan(10)
})

it('玻璃板只有左缘弯、恒取修改后；上下右三边是画框，不弯', () => {
  const l = lensPixels(pair(100, 80), { x: 40, y: 0, w: 26, h: 80, r: 12, rim: 26, amp: SLAB_AMP, edge: 40, slab: true })
  expect(px(l, 0, 40)[0]).toBeGreaterThan(45)
  expect(px(l, 0, 40)[2]).toBe(255)
  // 圆角以内的最上一行：竖向不位移
  expect(px(l, 20, 0)[1]).toBe(0)
  expect(px(l, 25, 40).slice(0, 2)).toEqual([65, 40])
})

it('开窗：四边留余量；碰到旁边的字就收到字之前，改的就是那个字则不收', () => {
  const box = [0.2, 0.2, 0.2, 0.2] as const
  expect(lensWindows([box], [], 100, 100)).toEqual([{ x: 11, y: 11, w: 38, h: 38 }])
  // 右边 4px 处有字：右缘停在字左边，其余三边照旧
  const [r] = lensWindows([box], [[0.44, 0.25, 0.2, 0.05]], 100, 100)
  expect(r.x).toBe(11)
  expect(r.x + r.w).toBeLessThan(44)
  expect(r.x + r.w).toBeGreaterThanOrEqual(40)
  expect(lensWindows([box], [box], 100, 100)).toHaveLength(1)
  expect(lensWindows([box], [box], 100, 100)[0].w).toBe(38)
})

it('开窗：重叠的并成一扇（含连环重叠），不出画框，坏框丢掉', () => {
  const chain = [[0.1, 0.1, 0.1, 0.1], [0.5, 0.1, 0.1, 0.1], [0.15, 0.1, 0.4, 0.1]] as const
  expect(lensWindows(chain, [], 1000, 1000)).toHaveLength(1)
  const [edge] = lensWindows([[0, 0.9, 1, 0.1]], [], 200, 100)
  expect(edge).toEqual({ x: 0, y: 81, w: 200, h: 19 })
  expect(lensWindows([[NaN, 0, 1, 1], [3, 3, 0.1, 0.1]], [], 100, 100)).toEqual([])
  expect(coverage([edge], 200, 100)).toBeCloseTo(0.19)
})

it('开窗：并窗的外接框新切到原本避开的字时，把那段字整个收进来', () => {
  const boxes = [[0.1, 0.1, 0.2, 0.2], [0.25, 0.25, 0.2, 0.2]] as const
  const rects = lensWindows(boxes, [[0.5, 0.15, 0.2, 0.05]], 100, 100)
  expect(rects).toHaveLength(1)
  const [r] = rects
  expect(r.x + r.w).toBeGreaterThanOrEqual(70)
  expect(r).toEqual({ x: 1, y: 1, w: 70.5, h: 53 })
})
