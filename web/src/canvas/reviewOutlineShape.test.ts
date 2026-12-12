import { describe, expect, it } from 'vitest'

import type { Manifest, ManifestElement } from '@/lib/api'
import type { PanelObject } from '@/types/document'
import type { ViewTransform } from '@/store/viewportStore'
import { shapeOf } from './ReviewOverlay'

// 一个 100 × 50 mm 的面板；柱组元素带三根柱的真实路径（上传的审阅元素表里它就是这个形状）
const panel = { id: 'p', type: 'panel', x: 0, y: 0, w: 100, h: 50, fileId: 'f', overrides: [] } as unknown as PanelObject
const bar = (x: number) => ({
  points: [[x, 0.2], [x + 0.1, 0.2], [x + 0.1, 0.8], [x, 0.8]] as [number, number][],
  closed: true,
})
const series = {
  gid: 'axes_0.barseries_3',
  role: 'bar_series',
  bbox: [0.1, 0.2, 0.7, 0.6],
  editable: [],
  geometry: { kind: 'multi_path', paths: [bar(0.1), bar(0.4), bar(0.7)], fill: true, stroke: true },
} as unknown as ManifestElement
const manifest = { elements: [series, { ...series, gid: 'axes_0.plain', geometry: undefined }] } as unknown as Manifest
const t = { zoom: 1, panX: 0, panY: 0 } as unknown as ViewTransform

describe('审阅意见选中时的描边', () => {
  it('柱组沿三根柱各自的路径描（不是并集大框）', () => {
    const s = shapeOf(panel, manifest, 'axes_0.barseries_3', t)!
    expect(s).not.toBeNull()
    expect(s.geom.paths).toHaveLength(3)
    // 路径点按面板满幅框换算：x 比例 0.1 → 面板宽的 10%
    const a = s.toPoint([0.1, 0.2])
    const b = s.toPoint([0.2, 0.8])
    expect(b.x).toBeGreaterThan(a.x)
    expect(b.y).toBeGreaterThan(a.y)
  })
  it('没有真实路径 / 元素不在 / 是整张图时回 null（调用方退回框）', () => {
    expect(shapeOf(panel, manifest, 'axes_0.plain', t)).toBeNull()
    expect(shapeOf(panel, manifest, 'missing', t)).toBeNull()
    expect(shapeOf(panel, null, 'axes_0.barseries_3', t)).toBeNull()
  })
  it('面板被裁剪时给出可见框（面板框），裁掉部分的路径点落在框外、由它剪掉', () => {
    // 只露左半边：crop 宽 0.5
    const cropped = { ...panel, w: 50, crop: { x: 0, y: 0, w: 0.5, h: 1 } } as unknown as PanelObject
    const s = shapeOf(cropped, manifest, 'axes_0.barseries_3', t)!
    // 可见框就是 50 × 50 mm 的面板框（屏幕像素）：宽高相等、从原点起
    expect(s.frame.x).toBe(0)
    expect(s.frame.y).toBe(0)
    expect(s.frame.width).toBeCloseTo(s.frame.height)
    // 满幅框是它的两倍宽：x 比例 0.5 恰在可见框右缘
    expect(s.toPoint([0.5, 0.5]).x).toBeCloseTo(s.frame.width)
    // 第三根柱（x 比例 0.7）在被裁掉的右半边：换算后落在可见框外
    expect(s.toPoint([0.7, 0.5]).x).toBeGreaterThan(s.frame.x + s.frame.width)
  })
})
