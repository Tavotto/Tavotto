import { describe, expect, it } from 'vitest'
import {
  SKETCH_GAP_MM,
  SKETCH_LABEL_STRIP_MM,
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
  for (const [tpl, n] of cases) {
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
      expect(Math.max(...s.items.map(bottom))).toBeCloseTo(s.page.h, 6)
    }
  })

  it('行与行之间只隔一个统一间距加标签带', () => {
    const s = sketchLayout('grid22', four, W)
    const [r1, r2] = rowsOf(s.items)
    expect(r2[0].image.y - (r1[0].image.y + r1[0].image.h)).toBeCloseTo(SKETCH_GAP_MM + SKETCH_LABEL_STRIP_MM, 6)
  })

  it('标签在各图左上角外侧：同一条带里、与图左缘对齐、不压图', () => {
    const s = sketchLayout('oneThree', four, W)
    for (const it of s.items) {
      expect(it.labelAt.x).toBeCloseTo(it.image.x, 6)
      expect(it.labelAt.y + SKETCH_LABEL_STRIP_MM).toBeCloseTo(it.image.y, 6)
    }
  })

  it('一大几小：大图占满栏宽在上，其余在下一行', () => {
    const s = sketchLayout('oneThree', four, W)
    expect(s.items[0].image.w).toBeCloseTo(W, 6)
    expect(new Set(s.items.slice(1).map((i) => i.image.y)).size).toBe(1)
    expect(s.items[1].image.y).toBeGreaterThan(bottom(s.items[0]))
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
