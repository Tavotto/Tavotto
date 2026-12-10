import { describe, expect, it } from 'vitest'
import { buildScene, SCENE_PAPER, SCENE_TEMPLATES, TIDY_LABEL_PX, type SceneItem } from './layoutSketchScene'

const bottom = (i: SceneItem) => i.tidy.axes.y + i.tidy.axes.h
const spreadOf = (vals: number[]) => Math.max(...vals) - Math.min(...vals)

describe('layoutSketchScene：预览动画的乱放 / 排好两套摆法', () => {
  it('模板与张数：并排 2、一行三张 3、2 × 2 与一大三小 4；与画布上有几张图无关', () => {
    expect(SCENE_TEMPLATES.map((t) => buildScene(t).items.length)).toEqual([2, 3, 4, 4])
  })

  it('序号按 (a)(b)… 顺序', () => {
    expect(buildScene('grid22').items.map((i) => i.text)).toEqual(['(a)', '(b)', '(c)', '(d)'])
  })

  for (const tpl of SCENE_TEMPLATES) {
    describe(tpl, () => {
      const s = buildScene(tpl)

      it('排好：不歪斜、字号统一、刻度占位条同高、都在纸面内', () => {
        for (const it of s.items) {
          expect(it.tidy.rot).toBe(0)
          expect(it.tidy.label.size).toBe(TIDY_LABEL_PX)
          expect(it.tidy.tickH).toBe(s.items[0].tidy.tickH)
          expect(it.tidy.axes.x).toBeGreaterThanOrEqual(SCENE_PAPER.x)
          expect(it.tidy.axes.x + it.tidy.axes.w).toBeLessThanOrEqual(SCENE_PAPER.x + SCENE_PAPER.w)
          expect(it.tidy.axes.y).toBeGreaterThanOrEqual(SCENE_PAPER.y)
          expect(bottom(it)).toBeLessThanOrEqual(SCENE_PAPER.y + SCENE_PAPER.h)
        }
      })

      it('排好：至少有一条共用的行下边或列左边（绘图框真的对齐了）', () => {
        expect(s.guides.rows.length + s.guides.cols.length).toBeGreaterThan(0)
        for (const y of s.guides.rows) expect(s.items.filter((i) => Math.abs(bottom(i) - y) < 1e-6).length).toBeGreaterThanOrEqual(2)
        for (const x of s.guides.cols) expect(s.items.filter((i) => Math.abs(i.tidy.axes.x - x) < 1e-6).length).toBeGreaterThanOrEqual(2)
      })

      it('乱放：大小不一、有歪斜、字号不一、同行绘图框下边错开；都在纸面内', () => {
        expect(spreadOf(s.items.map((i) => i.messy.axes.w))).toBeGreaterThan(3)
        expect(s.items.some((i) => Math.abs(i.messy.rot) > 1)).toBe(true)
        expect(spreadOf(s.items.map((i) => i.messy.label.size))).toBeGreaterThan(1)
        expect(spreadOf(s.items.map((i) => i.messy.axes.y + i.messy.axes.h))).toBeGreaterThan(4)
        for (const it of s.items) {
          const a = it.messy.axes
          expect(a.x).toBeGreaterThanOrEqual(SCENE_PAPER.x)
          expect(a.x + a.w).toBeLessThanOrEqual(SCENE_PAPER.x + SCENE_PAPER.w)
          expect(a.y).toBeGreaterThanOrEqual(SCENE_PAPER.y)
          expect(a.y + a.h).toBeLessThanOrEqual(SCENE_PAPER.y + SCENE_PAPER.h)
          expect(a.w).toBeGreaterThan(8)
          expect(a.h).toBeGreaterThan(8)
        }
      })

      it('确定性：同一个模板每次算出来一样', () => {
        expect(buildScene(tpl)).toEqual(s)
      })
    })
  }
})
