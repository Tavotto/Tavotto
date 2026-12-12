/**
 * 面板序号落位（纯函数）：锚点是 `figure.ink_bbox`，三个候选、行列对齐、碰撞复核、无权威几何不猜。
 */
import { describe, expect, it } from 'vitest'
import type { Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import {
  inkRectMm,
  nearAnyPanel,
  nearPanelBox,
  SUB_LABEL_CLEAR_MM,
  placeSubLabels,
  SUB_LABEL_GAP_MM,
  subLabelSizeMm,
  type PlacementPanel,
} from './subLabelPlacement'

const PT = 10
const SZ = subLabelSizeMm(PT)

const panel = (id: string, x: number, y: number, partial: Partial<PanelObject> = {}): PanelObject =>
  ({
    id,
    type: 'panel',
    x,
    y,
    w: 80,
    h: 60,
    fileId: `f_${id}`,
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    script: 'fig.py',
    overrides: [],
    ...partial,
  }) as PanelObject

const el = (gid: string, role: string, bbox: [number, number, number, number], extra: Partial<ManifestElement> = {}) =>
  ({ gid, role, label: gid, bbox, editable: [], draggable: false, ...extra }) as ManifestElement

/** ink = 图幅分数 [x0, y0, x1, y1]；axes = 分数框 [x, y, w, h] */
const manifest = (
  ink: [number, number, number, number] | undefined,
  axes: [number, number, number, number] = [0.15, 0.1, 0.8, 0.8],
  more: ManifestElement[] = [],
): Manifest =>
  ({
    stem: 'f',
    size_mm: [80, 60],
    elements: [el('figure', 'figure', [0, 0, 1, 1], ink ? { ink_bbox: ink } : {}), el('axes_0', 'axes', axes), ...more],
  }) as Manifest

const PAGE: { w: number; h: number; margin?: number } = { w: 220, h: 170 }
const place = (panels: PlacementPanel[], page = PAGE, others: { x: number; y: number; w: number; h: number }[] = []) =>
  placeSubLabels({ panels, page, others, sizePt: PT })

describe('inkRectMm', () => {
  it('ink_bbox 的两个角点换算成页面 mm', () => {
    const p = panel('a', 20, 20)
    const r = inkRectMm(p, manifest([0.05, 0.05, 0.98, 0.97]))!
    expect(r.x).toBeCloseTo(24)
    expect(r.y).toBeCloseTo(23)
    expect(r.w).toBeCloseTo(0.93 * 80)
    expect(r.h).toBeCloseTo(0.92 * 60)
  })

  it('裁剪：与可见框求交（窗外的内容画布上看不见）', () => {
    // 可见的是右半张图：可见框 x 20..60，整图 x -20..60；内容左缘在窗外
    const p = panel('a', 20, 20, { w: 40, crop: { x: 0.5, y: 0, w: 0.5, h: 1 } })
    const r = inkRectMm(p, manifest([0.05, 0.05, 0.98, 0.97]))!
    expect(r.x).toBeCloseTo(20)
    expect(r.x + r.w).toBeCloseTo(-20 + 0.98 * 80)
  })

  it('旋转 90° 的面板：角点过同一变换', () => {
    const p = panel('a', 20, 20, { rotation: 90, w: 60, h: 80 })
    const r = inkRectMm(p, manifest([0, 0, 0.5, 0.5]))!
    // 内容 80 × 60 绕中心顺时针转 90°：内容左上角到页面右上角
    expect(r.w).toBeCloseTo(30)
    expect(r.h).toBeCloseTo(40)
    expect(r.x + r.w).toBeCloseTo(80)
    expect(r.y).toBeCloseTo(20)
  })

  it('缺 ink_bbox / 缺 manifest / 不成形 = null（不猜）', () => {
    const p = panel('a', 20, 20)
    expect(inkRectMm(p, manifest(undefined))).toBeNull()
    expect(inkRectMm(p, null)).toBeNull()
    expect(inkRectMm(p, manifest([0.5, 0.5, 0.4, 0.9]))).toBeNull()
  })
})

describe('placeSubLabels 候选', () => {
  it('刻度贴左缘：落到内容上方外侧，左缘与内容左缘对齐', () => {
    const a = panel('a', 20, 40)
    const [r] = place([{ panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97]) }])
    expect(r.kind).toBe('above')
    expect(r.conflict).toBe(false)
    expect(r.x).toBeCloseTo(24)
    expect(r.y).toBeCloseTo(43 - SUB_LABEL_GAP_MM - SZ.h)
  })

  it('上方被上一行图挡住：落到左侧外侧、顶边与内容顶边对齐', () => {
    // 上一行的图内容底边到 y=43−1，序号放不进中间的空隙
    const top = panel('t', 0, 0, { w: 140, h: 43 })
    const a = panel('a', 20, 40)
    const res = place([
      { panel: top, manifest: manifest([0, 0, 1, 1]) },
      { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97]) },
    ])
    expect(res[1].kind).toBe('left')
    expect(res[1].x).toBeCloseTo(24 - SUB_LABEL_GAP_MM - SZ.w)
    expect(res[1].y).toBeCloseTo(43)
  })

  it('两侧都不行：落到坐标轴内左上，并避开轴内元素', () => {
    const top = panel('t', 0, 0, { w: 140, h: 43 })
    const a = panel('a', 20, 40)
    // 页边距 20 mm：左侧（x≈17）出了页边；上方被上一行挡住
    const page = { ...PAGE, margin: 20 }
    const res = place(
      [
        { panel: top, manifest: manifest([0, 0, 1, 1]) },
        { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97]) },
      ],
      page,
    )
    expect(res[1].kind).toBe('inside')
    // 轴框 x = 20 + 0.15 × 80 = 32，y = 40 + 0.1 × 60 = 46，内缩 1 mm
    expect(res[1].x).toBeCloseTo(33)
    expect(res[1].y).toBeCloseTo(47)
  })

  it('坐标轴内左上有图例等元素：这个候选不合格，返回冲突并放在候选 1', () => {
    const top = panel('t', 0, 0, { w: 140, h: 43 })
    const a = panel('a', 20, 40)
    const legend = el('legend_0', 'legend', [0.16, 0.12, 0.2, 0.2])
    const res = place(
      [
        { panel: top, manifest: manifest([0, 0, 1, 1]) },
        { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97], undefined, [legend]) },
      ],
      { ...PAGE, margin: 20 },
    )
    expect(res[1].conflict).toBe(true)
    expect(res[1].kind).toBe('conflict')
    expect(res[1].x).toBeCloseTo(24)
    expect(res[1].y).toBeCloseTo(43 - SUB_LABEL_GAP_MM - SZ.h)
  })

  it('不压画布上别的对象', () => {
    const a = panel('a', 20, 40)
    // 一段文字正好占着上方外侧
    const note = { x: 22, y: 36, w: 30, h: 5 }
    const [r] = place([{ panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97]) }], PAGE, [note])
    expect(r.kind).toBe('left')
  })
})

describe('placeSubLabels 坐标轴内候选', () => {
  /** 上方被挡、左侧出页边，只剩坐标轴内：两张同列的图，轴框左缘不同 */
  const insideColumn = (axesA: [number, number, number, number], axesB: [number, number, number, number]) => {
    const top = panel('t', 0, 0, { w: 140, h: 43 })
    const top2 = panel('t2', 0, 100, { w: 140, h: 43 })
    const a = panel('a', 20, 40)
    const b = panel('b', 20, 143)
    return [
      { panel: top, manifest: manifest([0, 0, 1, 1]) },
      { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97], axesA) },
      { panel: top2, manifest: manifest([0, 0, 1, 1]) },
      { panel: b, manifest: manifest([0.05, 0.05, 0.98, 0.97], axesB) },
    ]
  }

  it('同列对齐不把「轴内」序号推到它自己那张图的刻度上', () => {
    // a 的轴框左缘 0.15、b 的 0.05：对齐目标 x 取最小（b 的 25），a 若跟过去就压在自己的 y 刻度标签（x 24..28、y 46..52）上
    const ytick = el('ytick', 'ticklabel', [0.05, 0.1, 0.05, 0.1])
    const panels = insideColumn([0.15, 0.1, 0.8, 0.8], [0.05, 0.1, 0.9, 0.8])
    panels[1] = { panel: panels[1].panel, manifest: manifest([0.05, 0.05, 0.98, 0.97], [0.15, 0.1, 0.8, 0.8], [ytick]) }
    const res = place(panels, { w: 220, h: 260, margin: 20 })
    expect(res[1].kind).toBe('inside')
    expect(res[3].kind).toBe('inside')
    expect(res[3].x).toBeCloseTo(25)
    // a 留在自己的位置（轴框左缘 32 + 内缩 1），没有被拉到 25
    expect(res[1].x).toBeCloseTo(33)
    expect(res[1].conflict).toBe(false)
  })

  it('数据曲线按真实路径判，不按包围盒：斜线不把左上角判死', () => {
    const top = panel('t', 0, 0, { w: 140, h: 43 })
    const a = panel('a', 20, 40)
    // 一条从轴框左下到右上的斜线：包围盒盖满轴框，真实路径不经过左上角
    const line = el('line', 'line', [0.15, 0.1, 0.8, 0.8], {
      geometry: { kind: 'polyline', paths: [{ points: [[0.15, 0.9], [0.95, 0.1]], closed: false }], fill: false, stroke: true },
    })
    const res = place(
      [
        { panel: top, manifest: manifest([0, 0, 1, 1]) },
        { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97], undefined, [line]) },
      ],
      { ...PAGE, margin: 20 },
    )
    expect(res[1].kind).toBe('inside')
    expect(res[1].conflict).toBe(false)
  })

  it('曲线真的穿过左上角：这个候选不合格', () => {
    const top = panel('t', 0, 0, { w: 140, h: 43 })
    const a = panel('a', 20, 40)
    const line = el('line', 'line', [0.15, 0.1, 0.8, 0.8], {
      geometry: { kind: 'polyline', paths: [{ points: [[0.15, 0.12], [0.95, 0.12]], closed: false }], fill: false, stroke: true },
    })
    const res = place(
      [
        { panel: top, manifest: manifest([0, 0, 1, 1]) },
        { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97], undefined, [line]) },
      ],
      { ...PAGE, margin: 20 },
    )
    expect(res[1].conflict).toBe(true)
  })
})

describe('placeSubLabels 对齐', () => {
  const grid = () => {
    const a = panel('a', 20, 20)
    const b = panel('b', 110, 20)
    const c = panel('c', 20, 100)
    const d = panel('d', 110, 100)
    return [
      // 第一行内容顶边不同（a 23、b 26）；第一列内容左缘不同（a 24、c 28）
      { panel: a, manifest: manifest([0.05, 0.05, 0.98, 0.97]) },
      { panel: b, manifest: manifest([0.05, 0.1, 0.98, 0.97]) },
      { panel: c, manifest: manifest([0.1, 0.05, 0.98, 0.97]) },
      { panel: d, manifest: manifest([0.1, 0.1, 0.98, 0.97]) },
    ]
  }

  it('同列取同一个 x（最左的）、同行取同一个 y（最上的）', () => {
    const r = place(grid())
    expect(r.map((x) => x.kind)).toEqual(['above', 'above', 'above', 'above'])
    expect(r[0].x).toBeCloseTo(r[2].x)
    expect(r[1].x).toBeCloseTo(r[3].x)
    expect(r[0].y).toBeCloseTo(r[1].y)
    expect(r[2].y).toBeCloseTo(r[3].y)
    expect(r[0].x).toBeCloseTo(24)
    expect(r[0].y).toBeCloseTo(23 - SUB_LABEL_GAP_MM - SZ.h)
  })

  it('对齐后复核碰撞：对齐位置被占着，就留在自己的候选', () => {
    // 对齐目标 y（比 b 自己的位置高约 3 mm）被一个别的对象占着：b 不动，a 仍在自己的位置
    const blocker = { x: 100, y: 17, w: 100, h: 3 }
    const r = place(grid(), PAGE, [blocker])
    const own = 26 - SUB_LABEL_GAP_MM - SZ.h
    const target = 23 - SUB_LABEL_GAP_MM - SZ.h
    expect(target).toBeLessThan(20)
    expect(own).toBeGreaterThan(20)
    expect(r[1].y).toBeCloseTo(own)
    expect(r[0].y).toBeCloseTo(target)
  })
})

describe('placeSubLabels 没有权威几何', () => {
  it('没有 manifest：不猜图内几何，放在可见框外侧左上', () => {
    const a = panel('a', 20, 40)
    const [r] = place([{ panel: a, manifest: null }])
    expect(r.kind).toBe('above')
    expect(r.conflict).toBe(false)
    expect(r.x).toBeCloseTo(20)
    expect(r.y).toBeCloseTo(40 - SUB_LABEL_GAP_MM - SZ.h)
  })

  it('页面放不下：保持原位置（可见框内左上）并标冲突', () => {
    const a = panel('a', 1, 1)
    const [r] = place([{ panel: a, manifest: null }], { ...PAGE, margin: 3 })
    expect(r.kind).toBe('fallback')
    expect(r.conflict).toBe(true)
    expect(r.x).toBeCloseTo(2.5)
    expect(r.y).toBeCloseTo(2)
  })

  it('manifest 缺 ink_bbox 同样不猜', () => {
    const a = panel('a', 20, 40)
    const [r] = place([{ panel: a, manifest: manifest(undefined) }])
    expect(r.kind).toBe('above')
    expect(r.x).toBeCloseTo(20)
  })
})

describe('nearAnyPanel / nearPanelBox', () => {
  it('靠近面板可见框（外扩 SUB_LABEL_CLEAR_MM）算旧序号落点', () => {
    const a = panel('a', 20, 40)
    const n = SUB_LABEL_CLEAR_MM
    expect(nearAnyPanel({ x: 21.5, y: 41, w: 10, h: 5 }, [a])).toBe(true)
    expect(nearAnyPanel({ x: 20, y: 40 - n + 0.1, w: 6, h: 4 }, [a])).toBe(true)
    expect(nearAnyPanel({ x: 20, y: 40 - n - 0.1, w: 6, h: 4 }, [a])).toBe(false)
    expect(nearAnyPanel({ x: 200, y: 150, w: 10, h: 5 }, [a])).toBe(false)
  })

  it('候选与对齐结果都不超出这个半径（否则一键排版清不掉）', () => {
    const grid = [
      { panel: panel('a', 20, 20), manifest: manifest([0.0, 0.0, 1, 1]) },
      { panel: panel('b', 110, 20), manifest: manifest([0.06, 0.0, 1, 1]) },
    ]
    // 内容贴着可见框左缘：左侧外侧候选离框 ≈ 6.9 mm，超出半径，必须不被选
    const r = place(grid, { w: 220, h: 170, margin: 0 }, [{ x: 0, y: 0, w: 220, h: 19 }])
    for (const [i, x] of r.entries()) {
      const box = { x: grid[i].panel.x, y: grid[i].panel.y, w: 80, h: 60 }
      expect(nearPanelBox(x.x, x.y, box) || x.conflict).toBe(true)
    }
    expect(r.some((x) => x.kind === 'left' && x.x < 20 - SUB_LABEL_CLEAR_MM)).toBe(false)
  })
})
