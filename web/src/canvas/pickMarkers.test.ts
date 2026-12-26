import { describe, expect, it } from 'vitest'

import type { ElementGeometry, Manifest } from '@/lib/api'
import { pickElement } from './interactions'

// 两条横线相距 2mm；上面那条带直径 5mm 的标记，标记盖到了下面那条
const line = (gid: string, y: number, marker_pt?: number, paint_order = 1) => ({
  gid,
  role: 'line',
  label: gid,
  bbox: [0.2, y, 0.6, 0],
  editable: [],
  geometry: {
    kind: 'polyline',
    paths: [{ points: [[0.2, y], [0.8, y]], closed: false }],
    fill: false,
    stroke: true,
    paint_order,
    ...(marker_pt ? { marker_pt, marker_xy: [[0.2, y], [0.8, y]] as [number, number][] } : {}),
  } satisfies ElementGeometry,
})

const manifest = {
  size_mm: [100, 100],
  elements: [line('dense', 0.5, 14.17, 2), line('plain', 0.52)],
} as unknown as Manifest

const picked = (fy: number) => pickElement(manifest, 0.2, fy)?.gid

describe('点在标记上', () => {
  it('离别的线远时选中带标记的曲线', () => {
    expect(picked(0.479)).toBe('dense')
    // 离 plain 1mm：标记盖着这里，仍是带标记的那条
    expect(picked(0.51)).toBe('dense')
  })

  it('正落在另一条线上时不抢它的点击', () => {
    expect(picked(0.52)).toBe('plain')
  })
})

describe('标记压在别的对象上', () => {
  // 带标记的曲线画在最上层，标记盖住 (0.2, 0.5) 一带
  const marked = line('marked', 0.5, 14.17, 9)
  const pick = (elements: unknown[], fy: number) =>
    pickElement({ size_mm: [100, 100], elements } as unknown as Manifest, 0.2, fy)?.gid

  it.each(['legend', 'text'])('%s 仍然点得中', (role) => {
    const label = { gid: role, role, label: role, bbox: [0.1, 0.47, 0.2, 0.025], editable: [], paint_order: 3 }
    expect(pick([marked, label], 0.483)).toBe(role)
    // 框外、标记内：选曲线
    expect(pick([marked, label], 0.512)).toBe('marked')
  })

  it('两条曲线的标记重叠：正落在线上的那条优先', () => {
    const other = line('other', 0.52, 14.17, 2)
    expect(pick([marked, other], 0.5)).toBe('marked')
    expect(pick([marked, other], 0.52)).toBe('other')
  })

  it('两条曲线的标记重叠、都不在线上：同样长短时选画在上层的那条', () => {
    const under = line('under', 0.52, 14.17, 2)
    expect(pick([under, marked], 0.51)).toBe('marked')
    expect(pick([marked, under], 0.51)).toBe('marked')
  })
})
