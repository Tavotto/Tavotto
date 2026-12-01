/**
 * 导出里实际包含的图类（ADR 0227 §六）：保守地「已定」才算——用户确认的位图、manifest 精确且没有图像元素的脚本图；
 * 其余（自动识别的位图、有 image 元素的图、没有 manifest）都算未定，整体回 null。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import type { Manifest } from './api'
import { exportImageKinds } from './exportImageKinds'
import { useRenderStore } from '@/store/renderStore'
import { seedExactRender } from '@/test/renderFixtures'
import type { PanelObject } from '@/types/document'

const raster = (id: string, extra: Partial<PanelObject> = {}): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 50, h: 40, fileId: `${id}.png`, fileKind: 'raster', nativeW: 50, nativeH: 40, overrides: [], ...extra }) as unknown as PanelObject
const vector = (id: string): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 50, h: 40, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 50, nativeH: 40, overrides: [], script: 'f.py' }) as unknown as PanelObject
const manifest = (roles: string[]): Manifest =>
  ({ stem: 's', size_mm: [50, 40], elements: roles.map((role, i) => ({ gid: `axes_0.e${i}`, role, bbox: [0, 0, 1, 1], draggable: false, editable: [] })) }) as unknown as Manifest

const state = () => useRenderStore.getState()

beforeEach(() => {
  useRenderStore.setState({ byKey: {}, latest: {} } as never)
})

describe('exportImageKinds', () => {
  it('用户确认的位图：收下它的图类；只是自动识别（没有 rasterKind）= 未定 → null', () => {
    expect(exportImageKinds([raster('a', { rasterKind: 'photo' }), raster('b', { rasterKind: 'line_art' })], state())).toEqual(new Set(['photo', 'line_art']))
    expect(exportImageKinds([raster('a', { rasterKind: 'photo' }), raster('b')], state())).toBeNull()
  })

  it('脚本图：manifest 精确且没有 image 元素 → 线条图；有 image 元素 / 没有 manifest = 未定', () => {
    const v = vector('v')
    seedExactRender(v, manifest(['line', 'ticks']))
    expect(exportImageKinds([v], state())).toEqual(new Set(['line_art']))
    const h = vector('h')
    seedExactRender(h, manifest(['line', 'image']))
    expect(exportImageKinds([h], state())).toBeNull()
    expect(exportImageKinds([vector('none')], state())).toBeNull()
  })

  it('隐藏的面板不算、文字与形状不是面板；一张面板都没有（空集）→ null', () => {
    expect(exportImageKinds([raster('a', { rasterKind: 'photo' }), raster('hid', { hidden: true })], state())).toEqual(new Set(['photo']))
    expect(exportImageKinds([{ id: 't', type: 'text' } as never], state())).toBeNull()
    expect(exportImageKinds([], state())).toBeNull()
  })

  it('位图确认 + 线条图脚本图混排：并集', () => {
    const v = vector('v')
    seedExactRender(v, manifest(['line']))
    expect(exportImageKinds([raster('a', { rasterKind: 'photo' }), v], state())).toEqual(new Set(['photo', 'line_art']))
  })
})
