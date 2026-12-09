/**
 * 画布文字（含序号）压住图内文字（ux31 第 8 条）：求值器本身由 `preflight.golden.test.ts`（`canvas-text-*` 向量）看护；
 * 这里钉的是**输入怎么来**——`buildSpec` 给裁剪过的面板写整图矩形、给旋转 / 翻转的面板写 `transformed`，
 * 以及从文档一路走到问题清单：序号压住刻度标签会报，挪到图外就不报，判不了的（旋转）报「无法核验」而不是通过。
 */
import { describe, expect, it } from 'vitest'
import { loadProfile } from './profile'
import { buildSpec, runSpec } from './preflight'
import type { PanelInfo } from './api'
import type { FigureDocument, PanelObject, TextObject } from '@/types/document'

const profile = loadProfile()
const manifest = {
  stem: 'f', size_mm: [80, 60] as [number, number],
  elements: [
    { gid: 'axes_0.yticks.label_0', role: 'ticklabel', label: '6', bbox: [0.05, 0.5, 0.1, 0.05] as [number, number, number, number],
      draggable: false, editable: [{ prop: 'fontsize', type: 'number', value: 9 }] },
  ],
}
const panel = (over: Partial<PanelObject> = {}): PanelObject =>
  ({ id: 'p1', type: 'panel', fileId: 'f.pdf', fileKind: 'pdf', nativeW: 80, nativeH: 60, overrides: [], x: 0, y: 0, w: 80, h: 60, ...over }) as unknown as PanelObject
const label = (x: number, y: number): TextObject =>
  ({ id: 't1', type: 'text', text: '(a)', x, y, w: 10, h: 5, sizePt: 9, color: '#000', align: 'left', bold: true }) as unknown as TextObject
const assets = { 'f.pdf': { id: 'f.pdf', mtime: 1, script: 'f.py' } as unknown as PanelInfo }
const render = (p: PanelObject) => {
  const key = `${p.fileId} ${JSON.stringify(p.overrides)}`
  return { byKey: { [key]: { manifest, lastPatches: JSON.stringify(p.overrides) } as never }, latest: { [p.fileId]: key } }
}
const ids = (p: PanelObject, t: TextObject) => {
  const doc = { page: { w: 120, h: 80, margin: 0 }, objects: [p, t] } as unknown as FigureDocument
  const spec = buildSpec(doc, assets, render(p))
  return { spec, ids: runSpec(spec, profile).map((i) => i.id) }
}

describe('画布文字压住图内文字', () => {
  it('序号压在刻度标签上：报；挪到图外：不报', () => {
    expect(ids(panel(), label(3, 29)).ids).toContain('canvas-text-over-figure-text')
    expect(ids(panel(), label(3, 20)).ids).not.toContain('canvas-text-over-figure-text')
  })

  it('裁剪过的面板：整图矩形随 figure_rect_mm 写进 spec，被裁掉那半边的字不算', () => {
    // 可见的是右半张图（x 0..40），整图 x -40..40；刻度标签在整图的 x 0.05..0.15 → 页面 -36..-28：被裁掉
    const p = panel({ w: 40, crop: { x: 0.5, y: 0, w: 0.5, h: 1 } } as Partial<PanelObject>)
    const r = ids(p, label(1, 29))
    expect(r.spec.panels[0].figure_rect_mm).toEqual([-40, 0, 80, 60])
    expect(r.ids).not.toContain('canvas-text-over-figure-text')
    expect(r.ids).not.toContain('canvas-text-not-verifiable')
  })

  it('没裁剪：不写 figure_rect_mm（既有 spec 形状不变）', () => {
    expect(ids(panel(), label(3, 20)).spec.panels[0].figure_rect_mm).toBeUndefined()
  })

  it('旋转 / 翻转过的面板：写 transformed，报「无法核验」而不是通过', () => {
    for (const over of [{ rotation: 90, w: 60, h: 80 }, { flipH: true }] as Partial<PanelObject>[]) {
      const r = ids(panel(over), label(3, 29))
      expect(r.spec.panels[0].transformed).toBe(true)
      expect(r.ids).toContain('canvas-text-not-verifiable')
      expect(r.ids).not.toContain('canvas-text-over-figure-text')
    }
  })
})
