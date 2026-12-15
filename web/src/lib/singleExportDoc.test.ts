import { describe, expect, it } from 'vitest'
import { type CanvasObject, type FigureDocument, type PanelObject } from '@/types/document'
import { annotationsBelow, annotationsOf, figureClipOf, singleAnnotatedDocument } from './singleExportDoc'
import { toExportObjects } from './exportPayload'
import type { OriginalOutputSpec } from './originalSpec'

const panel: PanelObject = {
  id: 'p1',
  type: 'panel',
  fileId: 'Fig1.pdf',
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x: 30,
  y: 20,
  w: 80,
  h: 60,
}
const text = (over: Partial<CanvasObject> = {}): CanvasObject =>
  ({ id: 't1', type: 'text', text: 'Label QA', sizePt: 9, x: 40, y: 30, w: 20, h: 6, ...over }) as never
const docOf = (objects: CanvasObject[]): FigureDocument => ({
  schema: 2,
  name: 't',
  page: { w: 180, h: 120 },
  objects,
  guides: [],
})
const spec = (w = 80, h = 60, fallback = false) => ({ widthMm: w, heightMm: h, fallback }) as OriginalOutputSpec

describe('singleAnnotatedDocument（QA-WIN-20）', () => {
  it('没有可见标注 / 隐藏标注 / 没有面板：null（请求保持纯原图）', () => {
    expect(singleAnnotatedDocument(docOf([panel]), panel, spec())).toBeNull()
    expect(singleAnnotatedDocument(docOf([panel, text({ hidden: true })]), panel, spec())).toBeNull()
    expect(singleAnnotatedDocument(docOf([text()]), null, spec())).toBeNull()
    expect(singleAnnotatedDocument(docOf([panel, { ...panel, id: 'p2' }, text()]), panel, spec())).toBeNull()
  })

  it('页面 = 原图图幅，面板落在 (0,0)，标注平移到图左上角为原点；不改入参', () => {
    const doc = docOf([panel, text()])
    const frozen = JSON.stringify(doc)
    const out = singleAnnotatedDocument(doc, panel, spec())!
    expect([out.page.w, out.page.h]).toEqual([80, 60])
    expect(out.objects.map((o) => [o.id, o.x, o.y, o.w, o.h])).toEqual([
      ['p1', 0, 0, 80, 60],
      ['t1', 10, 10, 20, 6],
    ])
    expect(JSON.stringify(doc)).toBe(frozen)
  })

  it('面板在画布上被缩放：位置与字号 / 线宽 / 内边距 / 描边 / 圆角同比映射（与图的相对大小同画布）', () => {
    const scaled = { ...panel, w: 40, h: 30 } // 画布上缩到一半，原图 80 × 60
    const objs = [
      scaled,
      text({ x: 40, y: 30, w: 10, h: 3, padding: 1, borderColor: '#000' }),
      { id: 'a1', type: 'arrow', x: 40, y: 30, w: 10, h: 5, strokePt: 0.5 } as never,
      { id: 's1', type: 'shape', shape: 'rect', x: 40, y: 30, w: 10, h: 5, strokePt: 1, cornerRadius: 2 } as never,
    ]
    const out = singleAnnotatedDocument(docOf(objs), scaled, spec())!
    const t = out.objects[1] as CanvasObject & { sizePt: number; padding: number; borderPt: number }
    expect([t.x, t.y, t.w, t.h]).toEqual([20, 20, 20, 6])
    // 画布上 9 pt 的字对着缩到一半的图摆；原图是两倍大，字也得是两倍（缺省 0.75 pt 的描边同样跟着缩）
    expect([t.sizePt, t.padding, t.borderPt]).toEqual([18, 2, 1.5])
    expect((out.objects[2] as CanvasObject & { strokePt: number }).strokePt).toBe(1)
    const s = out.objects[3] as CanvasObject & { strokePt: number; cornerRadius: number }
    expect([s.strokePt, s.cornerRadius]).toEqual([2, 4])
  })

  it('比例为 1：字号 / 线宽原样（只平移），不凭空补 borderPt', () => {
    const out = singleAnnotatedDocument(docOf([panel, text()]), panel, spec())!
    const t = out.objects[1] as CanvasObject & { sizePt: number }
    expect(t.sizePt).toBe(9)
    expect('borderPt' in t).toBe(false)
  })

  it('画布上的裁剪 / 旋转 / 翻转 / 透明度套用（所见即所得，ADR 0028 §6）：页面 = 图幅 × 裁剪、转 90° 对调；标注按面板框映射', () => {
    // 图幅 80 × 60，裁掉左半、转 90°：画布上面板框 30 × 40（= 60 × 0.5 转过来）摆在 (30, 20)
    const odd = { ...panel, crop: { x: 0.5, y: 0, w: 0.5, h: 1 }, rotation: 90, opacity: 0.5, flipH: true, w: 60, h: 40 } as PanelObject
    const out = singleAnnotatedDocument(docOf([odd, text({ x: 45, y: 30 })]), odd, spec())!
    expect([out.page.w, out.page.h]).toEqual([60, 40])
    const p = out.objects[0] as PanelObject
    expect([p.x, p.y, p.w, p.h]).toEqual([0, 0, 60, 40])
    expect([p.crop, p.rotation, p.opacity, p.flipH]).toEqual([odd.crop, 90, 0.5, true])
    // 标注相对面板框的位置不变（比例 1）
    expect([out.objects[1].x, out.objects[1].y]).toEqual([15, 10])
  })

  it('按原图导出时先把裁剪四边对齐源像素，再转向、加留白和映射标注', () => {
    const photo: PanelObject = {
      ...panel, fileId: 'lab.png', fileKind: 'raster', rotation: 90, flipV: true,
      crop: { x: 0.16, y: 0.12, w: 0.57, h: 0.66 }, w: 25, h: 25,
    }
    // 横轴 [1.6, 7.3] → [2, 7]，纵轴 [0.96, 6.24] → [1, 6]。每像素 10 mm。
    const raster: OriginalOutputSpec = { ...spec(100, 80), sourceKind: 'raster', pixelWidth: 10, pixelHeight: 8 }
    const out = singleAnnotatedDocument(docOf([photo, text()]), photo, raster, { l: 3, t: 2, r: 0, b: 1 })!
    expect(out.page).toMatchObject({ w: 53, h: 53 })
    expect(out.objects[0]).toMatchObject({ x: 3, y: 2, w: 50, h: 50, crop: { x: 0.2, y: 0.125, w: 0.5, h: 0.625 } })
    expect(out.objects[1]).toMatchObject({ x: 23, y: 22, w: 40, h: 12, sizePt: 18 })
    expect(photo.crop?.x).toBe(0.16)
  })

  it('虚线节距和沿路径文字的基线偏移与图、线宽一起缩放', () => {
    const small = { ...panel, w: 40, h: 30 }
    const line = { id: 'a', type: 'arrow', x: 40, y: 30, w: 12, h: 6, strokePt: 1, dashPattern: [2, 4] } as CanvasObject
    const label = { ...text(), id: 'pt', type: 'pathText', baselineOffsetPt: -2 } as CanvasObject
    const out = singleAnnotatedDocument(docOf([small, line, label]), small, spec())!
    expect(out.objects[1]).toMatchObject({ strokePt: 2, dashPattern: [4, 8] })
    expect(out.objects[2]).toMatchObject({ sizePt: 18, baselineOffsetPt: -4 })
  })

  it('只有裁剪 / 旋转、没有标注与留白：不合成（预览走单图预览按画布几何画，请求里照样带呈现）', () => {
    const cropped = { ...panel, crop: { x: 0.25, y: 0, w: 0.5, h: 1 }, rotation: 90, w: 60, h: 40 } as PanelObject
    expect(singleAnnotatedDocument(docOf([cropped]), cropped, spec())).toBeNull()
    // 有留白时合成，框按图幅 × 裁剪、转 90° 对调
    const out = singleAnnotatedDocument(docOf([cropped]), cropped, spec(), { l: 1, t: 1, r: 1, b: 1 })!
    expect([out.page.w, out.page.h]).toEqual([62, 42])
  })

  it('图幅外的标注保留坐标（页面就是图幅，由合成裁掉），不扩大页面', () => {
    const out = singleAnnotatedDocument(docOf([panel, text({ x: 200, y: 150 })]), panel, spec())!
    expect([out.page.w, out.page.h]).toEqual([80, 60])
    expect([out.objects[1].x, out.objects[1].y]).toEqual([170, 130])
  })

  it('没有规格：不合成（没有图幅就没有页面）；占位规格照样按请求里的图幅', () => {
    expect(singleAnnotatedDocument(docOf([panel, text()]), panel, null)).toBeNull()
    const out = singleAnnotatedDocument(docOf([panel, text()]), panel, spec(10, 10, true))!
    expect([out.page.w, out.page.h]).toEqual([10, 10])
  })

  it('annotationsBelow：z 序里排在面板前面的标注（图层树里放在图之下）', () => {
    const doc = docOf([text({ id: 'u1' }), panel, text({ id: 't2' })])
    const out = singleAnnotatedDocument(doc, panel, spec())!
    expect(annotationsOf(out).map((o) => o.id)).toEqual(['u1', 't2'])
    expect(annotationsBelow(out)).toBe(1)
    expect(annotationsBelow(singleAnnotatedDocument(docOf([panel, text()]), panel, spec())!)).toBe(0)
  })

  it('annotationsOf：只取可见的非面板对象', () => {
    const out = singleAnnotatedDocument(docOf([panel, text(), text({ id: 't2', hidden: true })]), panel, spec())!
    expect(annotationsOf(out).map((o) => o.id)).toEqual(['t1'])
  })
})

describe('singleAnnotatedDocument：画布留白（ADR 0161）', () => {
  it('只有留白、没有标注也合成：页面 = 图幅 + 留白，图落在 (左, 上)', () => {
    const out = singleAnnotatedDocument(docOf([panel]), panel, spec(), { l: 5, t: 2, r: 3, b: 0 })!
    expect([out.page.w, out.page.h]).toEqual([88, 62])
    expect(out.objects.map((o) => [o.id, o.x, o.y])).toEqual([['p1', 5, 2]])
    expect(annotationsOf(out)).toEqual([])
  })
  it('标注跟着平移；负留白（紧凑 / 裁剪）页面比图幅小', () => {
    const out = singleAnnotatedDocument(docOf([panel, text()]), panel, spec(), { l: -4, t: -2, r: -1, b: 0 })!
    expect([out.page.w, out.page.h]).toEqual([75, 58])
    expect(out.objects.map((o) => [o.id, o.x, o.y])).toEqual([
      ['p1', -4, -2],
      ['t1', 6, 8],
    ])
  })
  it('全 0 留白与不给一样：没有标注时仍是 null（载荷不变）', () => {
    expect(singleAnnotatedDocument(docOf([panel]), panel, spec(), { l: 0, t: 0, r: 0, b: 0 })).toBeNull()
  })
})

describe('singleAnnotatedDocument：留白与标注同比缩放一起生效（ADR 0161 × #1653）', () => {
  it('图在画布上缩到一半、带留白：标注位置先按图幅比例映射再平移留白，字号按同一比例放大', () => {
    const scaled = { ...panel, w: 40, h: 30 } // 画布上缩到一半，原图 80 × 60
    const out = singleAnnotatedDocument(
      docOf([scaled, text({ x: 40, y: 30, w: 10, h: 3 })]),
      scaled,
      spec(),
      { l: 5, t: 2, r: 0, b: 0 },
    )!
    expect([out.page.w, out.page.h]).toEqual([85, 62])
    const t = out.objects[1] as CanvasObject & { sizePt: number }
    expect([t.x, t.y, t.w, t.h]).toEqual([25, 22, 20, 6])
    expect(t.sizePt).toBe(18)
  })
})

describe('剪切蒙版裁这张图（ADR 0191）', () => {
  const mask = {
    id: 'm',
    type: 'shape',
    shape: 'ellipse',
    x: 30,
    y: 20,
    w: 40,
    h: 60,
    strokePt: 1,
    color: '#000000',
    fill: null,
    groupId: 'g',
    clipMask: true,
    hidden: true,
  } as unknown as CanvasObject
  const clippedPanel = { ...panel, groupId: 'g' } as PanelObject

  it('只有蒙版（隐藏）没有可见标注：照样合成，original.clip 有一条、坐标换到图幅里', () => {
    const doc = docOf([clippedPanel, mask])
    const out = singleAnnotatedDocument(doc, clippedPanel, spec())!
    expect(out).not.toBeNull()
    const clip = figureClipOf(out)
    expect(clip).toHaveLength(1)
    expect(clip[0].type).toBe('path')
    // 画布上蒙版左边贴着图左边（x = 30）：换到图幅里 ≈ 0（再加描边内缩）
    expect(clip[0].x_mm).toBeLessThan(1)
    expect(clip[0].x_mm).toBeGreaterThanOrEqual(0)
  })

  it('蒙版进 annotationsOf（给 toExportObjects 找 clip 用），但不进载荷；被裁的标注带 clip', () => {
    const t = text({ groupId: 'g' })
    const out = singleAnnotatedDocument(docOf([clippedPanel, t, mask]), clippedPanel, spec())!
    const anns = annotationsOf(out)
    expect(anns.map((o) => o.id)).toEqual(['t1', 'm'])
    const payload = toExportObjects(anns)
    expect(payload.map((o) => o.type)).toEqual(['text'])
    expect(payload[0].clip).toHaveLength(1)
    expect(annotationsBelow(out)).toBe(0)
  })

  it('没被裁：figureClipOf 为空，没有标注照旧返回 null', () => {
    expect(singleAnnotatedDocument(docOf([panel]), panel, spec())).toBeNull()
    expect(figureClipOf(singleAnnotatedDocument(docOf([panel, text()]), panel, spec())!)).toEqual([])
  })
})
