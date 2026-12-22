import { describe, expect, it } from 'vitest'
import { applyRestoredPresentation, restoreFramePad } from '@/lib/chartPresentation'
import { originalExportBox, type PanelObject } from '@/types/document'

// 导出的文件：100 × 100 mm 的计算图，裁掉左 10% 与右 30%（框 60 × 100）、转 90°（框 100 × 60），四边留白 2 mm → 文件 104 × 64 mm
const presentation = {
  frame_mm: [100, 100] as [number, number],
  crop: { x: 0.1, y: 0, w: 0.6, h: 1 },
  rotation: 90,
  flip_h: true,
  opacity: 0.5,
  pad_mm: [2, 2, 2, 2] as [number, number, number, number],
}
// 重新打开后，文件按一半大小摆在 (10, 20)：52 × 32 mm
const opened = (): PanelObject => ({
  id: 'p1', type: 'panel', fileId: 'reopened.svg', fileKind: 'svg', nativeW: 104, nativeH: 64,
  overrides: [], x: 10, y: 20, w: 52, h: 32,
})

describe('applyRestoredPresentation（ADR 0240）', () => {
  it('面板收回到图的框（扣掉留白、保持缩放）；原生尺寸 = 计算框；呈现原样', () => {
    const p = opened()
    applyRestoredPresentation({ objects: [p] }, p, presentation, { rect_pt: [3, 4, 283.46, 283.46] } as never)
    expect([p.x, p.y, p.w, p.h]).toEqual([11, 21, 50, 30])
    expect([p.nativeW, p.nativeH]).toEqual([100, 100])
    expect([p.crop, p.rotation, p.flipH, p.flipV, p.opacity]).toEqual([presentation.crop, 90, true, undefined, 0.5])
    // 面板框与「图幅 × 裁剪、转 90° 对调」同一个比例：画出来与导出的文件一样
    const box = originalExportBox(p, { widthMm: 100, heightMm: 100 })
    expect(p.w / p.h).toBeCloseTo(box.w / box.h, 9)
    // 帧原点先对齐：随后的帧适配零位移，不再挪动裁剪
    expect(p.chartFrame?.originPt).toEqual([3, 4])
  })

  it('只有留白：面板收回留白里面，没有呈现字段', () => {
    const p = opened()
    applyRestoredPresentation({ objects: [p] }, p, { frame_mm: [100, 60], pad_mm: [2, 2, 2, 2] })
    expect([p.x, p.y, p.w, p.h]).toEqual([11, 21, 50, 30])
    expect([p.crop, p.rotation, p.flipH, p.opacity, p.chartFrame]).toEqual([undefined, undefined, undefined, undefined, undefined])
  })
})

describe('restoreFramePad（Codex #2851 P1）', () => {
  it('单图画布：导出时的留白写回 framePad（含负值），紧凑记号清掉', () => {
    const doc = { objects: [opened()], framePad: undefined, framePadTight: ['l' as const] }
    restoreFramePad(doc, { frame_mm: [10, 10], pad_mm: [3, -1, 2, 0] })
    expect(doc.framePad).toEqual({ l: 3, t: -1, r: 2, b: 0 })
    expect(doc.framePadTight).toBeUndefined()
  })
  it('多图排版不用单图留白：不写；没有留白也不写', () => {
    const two = { objects: [opened(), { ...opened(), id: 'p2' }], framePad: undefined as never }
    restoreFramePad(two, { frame_mm: [10, 10], pad_mm: [3, 3, 3, 3] })
    expect(two.framePad).toBeUndefined()
    const one = { objects: [opened()], framePad: undefined as never }
    restoreFramePad(one, { frame_mm: [10, 10] })
    expect(one.framePad).toBeUndefined()
  })
})
