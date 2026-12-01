/**
 * 位图图类进预检的输入（ADR 0227）：面板上用户确认的优先，否则取素材条目上后端自动识别的三类结论。
 * 求值器本身的同源看护在 `preflight.golden.test.ts`（`raster-kind-*` 向量）。
 */
import { describe, expect, it } from 'vitest'
import type { PanelInfo } from './api'
import { buildSpec } from './preflight'
import type { FigureDocument, PanelObject } from '@/types/document'

const panel = (extra: Partial<PanelObject> = {}): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 0,
    y: 0,
    w: 80,
    h: 60,
    fileId: 'scan.png',
    fileKind: 'raster',
    nativeW: 80,
    nativeH: 60,
    pxW: 1600,
    pxH: 1200,
    overrides: [],
    ...extra,
  }) as unknown as PanelObject

const docOf = (p: PanelObject): FigureDocument =>
  ({ page: { w: 80, h: 60 }, objects: [p] }) as unknown as FigureDocument

const assetWith = (rk?: PanelInfo['raster_kind']): Record<string, PanelInfo> => ({
  'scan.png': { id: 'scan.png', kind: 'raster', ...(rk ? { raster_kind: rk } : {}) } as unknown as PanelInfo,
})

const noRender = { byKey: {}, latest: {} }
const kindOf = (p: PanelObject, assets: Record<string, PanelInfo>) =>
  buildSpec(docOf(p), assets, noRender).panels[0].raster_kind

describe('buildSpec：面板的 raster_kind', () => {
  it('用户确认的优先于自动识别', () => {
    const auto = assetWith({ status: 'line_art', basis: 'auto', version: 1 })
    expect(kindOf(panel({ rasterKind: 'photo' }), auto)).toEqual({ status: 'photo', basis: 'user' })
  })

  it('没确认：取素材条目上自动识别的三类结论，basis 是 auto', () => {
    for (const status of ['line_art', 'photo', 'combination'] as const) {
      expect(kindOf(panel(), assetWith({ status, basis: 'auto', version: 1 }))).toEqual({
        status,
        basis: 'auto',
      })
    }
  })

  it('unknown、还没算完（条目上没有 raster_kind）、认不出的用户值：都不写这个键', () => {
    const unknown = assetWith({ status: 'unknown', basis: 'auto', version: 1 })
    expect('raster_kind' in buildSpec(docOf(panel()), unknown, noRender).panels[0]).toBe(false)
    expect('raster_kind' in buildSpec(docOf(panel()), assetWith(), noRender).panels[0]).toBe(false)
    const bad = panel({ rasterKind: 'halftone' as never })
    expect('raster_kind' in buildSpec(docOf(bad), assetWith(), noRender).panels[0]).toBe(false)
  })
})
