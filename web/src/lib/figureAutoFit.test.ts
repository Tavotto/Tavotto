import { describe, expect, it } from 'vitest'
import type { CanvasObject, PanelObject } from '@/types/document'
import { planFigureAdd, retileUnsafeReason } from './figureAutoFit'

/**
 * 加图自动缩放（2026-12-11，维护者「可以，自动缩小吧」）：
 * 1 原尺寸有空位 → 原样；2 没空位 → 缩新图进最好的空区；3 没有像样空区 → 把画布上的图重新排成网格；
 * 拖放保持落点；锁定 / 成组 / 裁剪 / 嵌套 / 带标注 → 不重排。页面尺寸、图内字号都不动。
 */
const PAGE = { w: 150, h: 100 }
type Box = { x: number; y: number; w: number; h: number }
const overlaps = (a: Box, b: Box) => a.x < b.x + b.w - 1e-6 && a.x + a.w > b.x + 1e-6 && a.y < b.y + b.h - 1e-6 && a.y + a.h > b.y + 1e-6
const inPage = (b: Box) => b.x >= -1e-6 && b.y >= -1e-6 && b.x + b.w <= PAGE.w + 1e-6 && b.y + b.h <= PAGE.h + 1e-6

const panel = (id: string, b: Box, extra: Partial<PanelObject> = {}): PanelObject =>
  ({ id, type: 'panel', fileId: id, fileKind: 'pdf', nativeW: b.w, nativeH: b.h, overrides: [], ...b, ...extra }) as PanelObject

describe('planFigureAdd', () => {
  it('空画布 / 有空位：原尺寸，不缩、不动别人', () => {
    const p = planFigureAdd({ nativeW: 60, nativeH: 40, page: PAGE, objects: [] })
    expect(p.how).toBe('free')
    expect([p.box.w, p.box.h]).toEqual([60, 40])
    const q = planFigureAdd({ nativeW: 60, nativeH: 40, page: PAGE, objects: [panel('a', { x: 3, y: 3, w: 60, h: 40 })] })
    expect(q.how).toBe('free')
    expect(q.moves).toEqual([])
    expect([q.box.w, q.box.h]).toEqual([60, 40])
  })

  it('没有空位、但有一块像样的空区：只缩新图（等比），不动别人', () => {
    // 左边一张占了 100 × 94，右边剩 ~44 宽的竖条
    const objs = [panel('a', { x: 3, y: 3, w: 100, h: 94 })]
    const p = planFigureAdd({ nativeW: 60, nativeH: 80, page: PAGE, objects: objs })
    expect(p.how).toBe('shrunk')
    expect(p.moves).toEqual([])
    expect(p.box.w / p.box.h).toBeCloseTo(60 / 80, 6)
    expect(p.box.w).toBeLessThan(60)
    expect(overlaps(p.box, objs[0])).toBe(false)
    expect(inPage(p.box)).toBe(true)
  })

  it('一张已占满页面：第二张触发重排，两张都在页内、互不重叠、保持各自长宽比', () => {
    const a = panel('a', { x: 0, y: 0, w: 150, h: 100 }, { nativeW: 190, nativeH: 120 })
    const p = planFigureAdd({ nativeW: 170, nativeH: 110, page: PAGE, objects: [a] })
    expect(p.how).toBe('retiled')
    const boxes = [p.box, ...p.moves.map((m) => m)]
    expect(p.moves.map((m) => m.id)).toEqual(['a'])
    for (const b of boxes) expect(inPage(b)).toBe(true)
    expect(overlaps(boxes[0], boxes[1])).toBe(false)
    const m = p.moves[0]
    expect(m.w / m.h).toBeCloseTo(150 / 100, 6)
    expect(p.box.w / p.box.h).toBeCloseTo(170 / 110, 6)
  })

  it('已有的图旋转了 90°/270°：重排上限按旋转后的原生宽高算，新图不压旧图（Codex #2808）', () => {
    // 200 × 200 页面；原 180 × 60 的图转成 60 × 180（w/h 已互换、nativeW/nativeH 仍是旋转前），放在 (70, 10)
    const page = { w: 200, h: 200 }
    const rot = panel('r', { x: 70, y: 10, w: 60, h: 180 }, { nativeW: 180, nativeH: 60, rotation: 270 })
    const p = planFigureAdd({ nativeW: 180, nativeH: 60, page, objects: [rot] })
    expect(p.how).not.toBe('fallback')
    const boxes = [p.box, ...p.moves]
    boxes.forEach((b) => expect(b.x >= -1e-6 && b.y >= -1e-6 && b.x + b.w <= 200 + 1e-6 && b.y + b.h <= 200 + 1e-6).toBe(true))
    const old = p.moves.find((m) => m.id === 'r') ?? rot
    expect(overlaps(p.box, old)).toBe(false)
  })

  it('已能放下的小图不被缩（也不触发重排）', () => {
    const objs = [panel('a', { x: 3, y: 3, w: 50, h: 40 }), panel('b', { x: 60, y: 3, w: 50, h: 40 })]
    const p = planFigureAdd({ nativeW: 30, nativeH: 20, page: PAGE, objects: objs })
    expect(p.how).toBe('free')
    expect([p.box.w, p.box.h]).toEqual([30, 20])
    expect(p.moves).toEqual([])
  })

  it('重排不放大超过原尺寸（小图留在小图的大小）', () => {
    const a = panel('a', { x: 0, y: 0, w: 150, h: 100 })
    const b = panel('b', { x: 0, y: 0, w: 20, h: 20 }) // 与 a 重叠 = 嵌套 → 不重排
    expect(retileUnsafeReason([a, b])).not.toBeNull()
  })
})

describe('不安全就不重排', () => {
  const fill = panel('a', { x: 0, y: 0, w: 150, h: 100 })
  const add = (objs: CanvasObject[]) => planFigureAdd({ nativeW: 170, nativeH: 110, page: PAGE, objects: objs })

  it.each([
    ['锁定', { locked: true }],
    ['成组', { groupId: 'g1' }],
    ['嵌套组', { groupId: 'g2', groupPath: ['g1', 'g2'] }],
    ['裁剪', { crop: { x: 0, y: 0, w: 0.5, h: 0.5 } }],
  ] as const)('%s：既有的图一个字节不动', (_n, extra) => {
    const a = { ...fill, ...extra } as PanelObject
    const p = add([a])
    expect(p.how).not.toBe('retiled')
    expect(p.moves).toEqual([])
  })

  it('页面上有标注：不重排（标注跟着图的位置才有意思）', () => {
    const txt = { id: 't', type: 'text', x: 5, y: 5, w: 20, h: 5, text: 'a' } as unknown as CanvasObject
    expect(add([fill, txt]).how).not.toBe('retiled')
  })

  it('图放在另一张图里面（嵌套）：不重排', () => {
    const inset = panel('i', { x: 100, y: 60, w: 40, h: 30 })
    expect(add([fill, inset]).how).not.toBe('retiled')
  })

  it('隐藏的对象不算：隐藏的锁定图不拦重排', () => {
    const hidden = panel('h', { x: 0, y: 0, w: 10, h: 10 }, { hidden: true, locked: true })
    expect(add([fill, hidden]).how).toBe('retiled')
  })

  it('不重排又没空区：回到老行为（不改页面、也不移动任何已有对象）', () => {
    const a = { ...fill, locked: true } as PanelObject
    const p = add([a])
    expect(p.moves).toEqual([])
    expect(p.box.w).toBeLessThanOrEqual(PAGE.w + 1e-6)
  })
})

describe('拖放落点', () => {
  it('落点处不压东西：保持落点与原尺寸', () => {
    const objs = [panel('a', { x: 3, y: 3, w: 40, h: 30 })]
    const p = planFigureAdd({ nativeW: 30, nativeH: 20, page: PAGE, objects: objs, at: { x: 100, y: 60 } })
    expect(p.how).toBe('drop')
    expect(p.box.x + p.box.w / 2).toBeCloseTo(100, 6)
    expect(p.box.y + p.box.h / 2).toBeCloseTo(60, 6)
    expect([p.box.w, p.box.h]).toEqual([30, 20])
  })

  it('落点会压住别人：只缩新图（以落点为中心），不重排', () => {
    const objs = [panel('a', { x: 80, y: 40, w: 30, h: 30 })]
    const p = planFigureAdd({ nativeW: 60, nativeH: 40, page: PAGE, objects: objs, at: { x: 60, y: 50 } })
    expect(p.moves).toEqual([])
    expect(p.how).toBe('shrunk')
    expect(overlaps(p.box, objs[0])).toBe(false)
    expect(p.box.w / p.box.h).toBeCloseTo(60 / 40, 6)
  })

  it('落点压住别人时新图仍盖着落点：缩小后挪到落点旁不压图的位置', () => {
    const objs = [panel('a', { x: 0, y: 0, w: 70, h: 100 })]
    const p = planFigureAdd({ nativeW: 100, nativeH: 60, page: PAGE, objects: objs, at: { x: 71, y: 50 } })
    expect(p.moves).toEqual([])
    expect(p.how).toBe('shrunk')
    expect(overlaps(p.box, objs[0])).toBe(false)
    expect(p.box.x <= 71 && 71 <= p.box.x + p.box.w && p.box.y <= 50 && 50 <= p.box.y + p.box.h).toBe(true)
  })

  it('落点上缩也躲不开：保持落点，永不重排', () => {
    const objs = [panel('a', { x: 0, y: 0, w: 150, h: 100 })]
    const p = planFigureAdd({ nativeW: 60, nativeH: 40, page: PAGE, objects: objs, at: { x: 75, y: 50 } })
    expect(p.moves).toEqual([])
    expect(p.how).toBe('drop')
  })
})
