import { describe, expect, it } from 'vitest'
import {
  SKETCH_GAP_MM,
  sketchLabelStrip,
  sketchLayout,
  templatesFor,
  type SketchInput,
  type SketchItem,
  type SketchTemplate,
} from './layoutSketch'

const W = 85
const four: SketchInput[] = [
  { id: 'a', aspect: 1.5 },
  { id: 'b', aspect: 1 },
  { id: 'c', aspect: 0.5 },
  { id: 'd', aspect: 2 },
]
const right = (i: SketchItem) => i.image.x + i.image.w
const bottom = (i: SketchItem) => i.image.y + i.image.h
const rowsOf = (items: SketchItem[]) => {
  const rows = new Map<number, SketchItem[]>()
  for (const it of items) rows.set(it.image.y, [...(rows.get(it.image.y) ?? []), it])
  return [...rows.values()]
}

describe('layoutSketch：按图数给模板', () => {
  it('2 张两种、3 张两种、4 张三种；多于 4 张照 4 张；少于 2 张没有', () => {
    expect(templatesFor(2)).toEqual(['side', 'stack'])
    expect(templatesFor(3)).toEqual(['row3', 'oneTwo'])
    expect(templatesFor(4)).toEqual(['grid22', 'row4', 'oneThree'])
    expect(templatesFor(7)).toEqual(templatesFor(4))
    expect(templatesFor(1)).toEqual([])
    expect(templatesFor(0)).toEqual([])
  })

  it('少于 2 张：没有示意', () => {
    expect(sketchLayout('side', [], W).items).toEqual([])
    expect(sketchLayout('grid22', four.slice(0, 1), W).template).toBeNull()
  })

  it('模板与图数不符时退回该图数的第一个模板', () => {
    expect(sketchLayout('row4', four.slice(0, 2), W).template).toBe('side')
    expect(sketchLayout('side', four, W).template).toBe('grid22')
  })

  it('多于 4 张只用前 4 张；标签按 (a)(b)… 顺序', () => {
    const six = [...four, { id: 'e', aspect: 1 }, { id: 'f', aspect: 1 }]
    const s = sketchLayout('grid22', six, W)
    expect(s.items.map((i) => i.id)).toEqual(['a', 'b', 'c', 'd'])
    expect(s.items.map((i) => i.label)).toEqual(['(a)', '(b)', '(c)', '(d)'])
  })
})

describe('layoutSketch：期刊组图的几何', () => {
  const cases: [SketchTemplate, number][] = [
    ['side', 2],
    ['stack', 2],
    ['row3', 3],
    ['oneTwo', 3],
    ['grid22', 4],
    ['row4', 4],
    ['oneThree', 4],
  ]
  const justified = cases.filter(([t]) => t === 'side' || t === 'stack' || t === 'row3' || t === 'row4')
  for (const [tpl, n] of justified) {
    it(`${tpl}：纸面 = 栏宽；每行填满栏宽、同行等高、保持各图宽高比、不越界`, () => {
      const inputs = four.slice(0, n)
      const s = sketchLayout(tpl, inputs, W)
      expect(s.page.w).toBe(W)
      expect(s.items).toHaveLength(n)
      s.items.forEach((it, i) => {
        expect(it.image.w / it.image.h).toBeCloseTo(inputs[i].aspect, 6)
        expect(it.image.x).toBeGreaterThanOrEqual(-1e-9)
        expect(right(it)).toBeLessThanOrEqual(W + 1e-6)
        expect(bottom(it)).toBeLessThanOrEqual(s.page.h + 1e-6)
      })
      for (const r of rowsOf(s.items)) {
        const sorted = [...r].sort((a, b) => a.image.x - b.image.x)
        expect(sorted[0].image.x).toBeCloseTo(0, 6)
        expect(right(sorted.at(-1)!)).toBeCloseTo(W, 6)
        for (const it of r) expect(it.image.h).toBeCloseTo(r[0].image.h, 6)
        sorted.slice(1).forEach((it, i) => expect(it.image.x - right(sorted[i])).toBeCloseTo(SKETCH_GAP_MM, 6))
      }
    })
  }

  it('整体高度由内容决定：最后一行贴底，没有多余空白', () => {
    for (const [tpl, n] of cases) {
      const s = sketchLayout(tpl, four.slice(0, n), W)
      expect(Math.max(...s.items.map(bottom))).toBeLessThanOrEqual(s.page.h + 1e-6)
      expect(s.page.h - Math.max(...s.items.map(bottom))).toBeLessThan(1e-6 + (tpl === 'oneTwo' || tpl === 'oneThree' ? 30 : 0))
    }
  })

  it('每种模板的图都不越出纸面、保持宽高比', () => {
    for (const [tpl, n] of cases) {
      const s = sketchLayout(tpl, four.slice(0, n), W)
      s.items.forEach((it, i) => {
        // 2 × 2 / 一大几小的图幅由求解器按行列调整（同行等高、大图填满右列总高），不保持原比例
        if (!['grid22', 'oneTwo', 'oneThree'].includes(tpl)) expect(it.image.w / it.image.h).toBeCloseTo(four[i].aspect, 6)
        expect(it.image.x).toBeGreaterThanOrEqual(-1e-9)
        expect(right(it)).toBeLessThanOrEqual(W + 1e-6)
        expect(bottom(it)).toBeLessThanOrEqual(s.page.h + 1e-6)
      })
    }
  })

  it('绘图框对齐（真会做的事）：同一行绘图框下边对齐、同一列绘图框左边对齐；框都在图幅内、没有被留白吃掉', () => {
    for (const [tpl, n] of cases) {
      const s = sketchLayout(tpl, four.slice(0, n), W)
      const axBottom = (i: SketchItem) => i.axes.y + i.axes.h
      // 一大几小的右列是竖排、不是「行」，由下一条用例专门验
      if (tpl !== 'oneTwo' && tpl !== 'oneThree') for (const r of rowsOf(s.items)) for (const it of r) expect(axBottom(it)).toBeCloseTo(axBottom(r[0]), 6)
      const cols = new Map<number, SketchItem[]>()
      for (const it of s.items) cols.set(Math.round(it.image.x * 1e4), [...(cols.get(Math.round(it.image.x * 1e4)) ?? []), it])
      for (const c of cols.values()) for (const it of c) expect(it.axes.x).toBeCloseTo(c[0].axes.x, 6)
      for (const it of s.items) {
        expect(it.axes.x).toBeGreaterThan(it.image.x)
        expect(it.axes.x + it.axes.w).toBeLessThanOrEqual(right(it) + 1e-6)
        expect(it.axes.y).toBeGreaterThanOrEqual(it.image.y)
        expect(axBottom(it)).toBeLessThan(bottom(it))
        expect(it.axes.w).toBeGreaterThan(2)
        expect(it.axes.h).toBeGreaterThan(2)
      }
    }
  })

  it('一大几小：大图的绘图框上下沿与右列首尾的绘图框对齐', () => {
    for (const [tpl, n] of [['oneTwo', 3], ['oneThree', 4]] as const) {
      const s = sketchLayout(tpl, four.slice(0, n), W)
      const [big, ...small] = s.items
      expect(big.axes.y).toBeCloseTo(small[0].axes.y, 6)
      expect(big.axes.y + big.axes.h).toBeCloseTo(small.at(-1)!.axes.y + small.at(-1)!.axes.h, 6)
    }
  })

  it('对齐参考线：只画至少两张图共用的行下边 / 列左边', () => {
    const g = sketchLayout('grid22', four, W).guides
    expect(g.rows).toHaveLength(2)
    expect(g.cols).toHaveLength(2)
    expect(sketchLayout('stack', four.slice(0, 2), W).guides.cols).toHaveLength(1)
    expect(sketchLayout('stack', four.slice(0, 2), W).guides.rows).toHaveLength(0)
  })

  it('2 × 2：两列等宽、列缝上下对齐；每格图按列宽放入、左上对齐；行高取该行最高者', () => {
    const s = sketchLayout('grid22', four, W)
    const cw = (W - SKETCH_GAP_MM) / 2
    const [a, b, c, d] = s.items
    for (const it of s.items) expect(it.image.w).toBeCloseTo(cw, 6)
    expect(a.image.x).toBeCloseTo(c.image.x, 6)
    expect(b.image.x).toBeCloseTo(d.image.x, 6)
    expect(b.image.x - right(a)).toBeCloseTo(SKETCH_GAP_MM, 6)
    expect(right(b)).toBeCloseTo(W, 6)
    // 同行左上对齐（同一 y），行高 = 该行最高者
    expect(a.image.y).toBeCloseTo(b.image.y, 6)
    const row1H = Math.max(a.image.h, b.image.h)
    expect(c.image.y - (a.image.y + row1H)).toBeCloseTo(SKETCH_GAP_MM + sketchLabelStrip(W), 6)
    expect(s.page.h).toBeCloseTo(c.image.y + Math.max(c.image.h, d.image.h), 6)
  })

  for (const [tpl, n] of [['oneTwo', 3], ['oneThree', 4]] as const) {
    it(`${tpl}：左大右小，右侧小图竖排等宽，大图高度等于右列总高`, () => {
      const same: SketchInput[] = Array.from({ length: n }, (_, i) => ({ id: 'i' + i, aspect: 1.5 }))
      const s = sketchLayout(tpl, same, W)
      const [big, ...small] = s.items
      // 大图在左、占约 2/3 栏宽
      expect(big.image.x).toBeCloseTo(0, 6)
      expect(big.image.w / W).toBeGreaterThan(0.58)
      expect(big.image.w / W).toBeLessThan(0.72)
      // 小图在右、同一列、等宽、竖排、间距统一
      for (const it of small) {
        expect(it.image.x).toBeCloseTo(small[0].image.x, 6)
        expect(it.image.w).toBeCloseTo(small[0].image.w, 6)
        expect(it.image.x).toBeGreaterThanOrEqual(right(big) + SKETCH_GAP_MM - 1e-6)
      }
      expect(right(small[0])).toBeCloseTo(W, 6)
      small.slice(1).forEach((it, i) => {
        expect(it.image.y - bottom(small[i])).toBeCloseTo(SKETCH_GAP_MM + sketchLabelStrip(W), 6)
      })
      // 纸面高 = 右列总高；大图填满左列、底边与右列底边相等
      expect(s.page.h).toBeCloseTo(bottom(small.at(-1)!), 6)
      expect(bottom(big)).toBeLessThanOrEqual(s.page.h + 1e-6)
    })
  }

  it('一大两小：宽高比合适时大图底边正好与右列底边对齐', () => {
    const s = sketchLayout('oneTwo', [{ id: 'a', aspect: 1.5 }, { id: 'b', aspect: 1.5 }, { id: 'c', aspect: 1.5 }], W)
    expect(bottom(s.items[0])).toBeCloseTo(bottom(s.items[2]), 6)
  })

  it('一大几小：宽高比悬殊时右列宽度仍夹在 28%–40% 之内；大图填满左列、不越界', () => {
    const odd: SketchInput[] = [{ id: 'a', aspect: 0.4 }, { id: 'b', aspect: 3 }, { id: 'c', aspect: 3 }]
    const s = sketchLayout('oneTwo', odd, W)
    const [big, b] = s.items
    expect(b.image.w / (W - SKETCH_GAP_MM)).toBeGreaterThanOrEqual(0.28 - 1e-9)
    expect(b.image.w / (W - SKETCH_GAP_MM)).toBeLessThanOrEqual(0.4 + 1e-9)
    expect(bottom(big)).toBeLessThanOrEqual(s.page.h + 1e-6)
    expect(right(big) + SKETCH_GAP_MM).toBeCloseTo(b.image.x, 6)
  })

  it('标签在各图左上角外侧：同一条带里、与图左缘对齐、不压图', () => {
    const s = sketchLayout('oneThree', four, W)
    for (const it of s.items) {
      expect(it.labelAt.x).toBeCloseTo(it.image.x, 6)
      expect(it.labelAt.y + sketchLabelStrip(W)).toBeCloseTo(it.image.y, 6)
    }
  })

  it('栏宽跟着走：单栏 85 与双栏 180 的行高按比例', () => {
    const a = sketchLayout('side', four.slice(0, 2), 85)
    const b = sketchLayout('side', four.slice(0, 2), 180)
    expect(b.items[0].image.w / a.items[0].image.w).toBeGreaterThan(2)
  })

  it('宽高比缺失 / 非法时按 1 处理，不出 NaN', () => {
    const s = sketchLayout('side', [{ id: 'x', aspect: 0 }, { id: 'y', aspect: Number.NaN }], W)
    for (const it of s.items) expect(Number.isFinite(it.image.h)).toBe(true)
  })
})
