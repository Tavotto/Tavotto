import { describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/layout_spec_vectors.json'
import type { FigureDocument } from '@/types/document'
import type { PanelInfo } from './api'
import { buildSpec } from './preflight'

/**
 * 整页预检的画布 spec 同源向量（ADR 0248 第 1 期）：`tests/golden/layout_spec_vectors.json` 由
 * `python scripts/gen_layout_spec_vectors.py --write` 按 Python 侧（`engine/layoutexport.canvas_spec`）生成，
 * pytest（`tests/test_layout_spec_vectors.py`）与这里读同一份。只比几何与事实类字段；缺席与 null 同义。
 */

const PANEL_KEYS = [
  'id',
  'name',
  'kind',
  'rect_mm',
  'scale',
  'px_w',
  'raster_kind',
  'figure_rect_mm',
  'transformed',
  'hidden',
]
const TEXT_KEYS = ['id', 'text', 'size_pt', 'bold', 'font_family', 'rect_mm', 'hidden']
const OBJECT_KEYS = ['id', 'type', 'rect_mm', 'hidden', 'stroke_pt']

function pick(o: object, keys: string[]): Record<string, unknown> {
  const r = o as Record<string, unknown>
  const out: Record<string, unknown> = {}
  for (const k of keys) if (r[k] !== undefined && r[k] !== null) out[k] = r[k]
  return out
}

/** 数字按 1e-9 比（旋转的三角函数两侧位级可能差一个 ulp），其余全等 */
function close(a: unknown, b: unknown, path = ''): void {
  if (typeof a === 'number' && typeof b === 'number') {
    expect(a, path).toBeCloseTo(b, 9)
  } else if (Array.isArray(a) && Array.isArray(b)) {
    expect(a.length, path).toBe(b.length)
    a.forEach((x, i) => close(x, b[i], `${path}[${i}]`))
  } else if (a && b && typeof a === 'object' && typeof b === 'object') {
    expect(Object.keys(a).sort(), path).toEqual(Object.keys(b).sort())
    for (const k of Object.keys(a))
      close((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k], `${path}.${k}`)
  } else {
    expect(a, path).toEqual(b)
  }
}

describe('整页预检的画布 spec（Python ↔ TS 同源向量）', () => {
  for (const v of vectors.vectors) {
    it(v.name, () => {
      const doc = v.doc as unknown as FigureDocument
      // 向量里的子图都是磁盘 PDF 原件：素材表里有、没有渲染态
      const assets = {
        'F.pdf': {
          id: 'F.pdf',
          name: 'F.pdf',
          kind: 'pdf',
          native_w_mm: 40,
          native_h_mm: 30,
        } as unknown as PanelInfo,
        'R.png': {
          id: 'R.png',
          name: 'R.png',
          kind: 'raster',
          native_w_mm: 50,
          native_h_mm: 40,
        } as unknown as PanelInfo,
      }
      const spec = buildSpec(doc, assets, { byKey: {}, latest: {} })
      close(
        {
          page: spec.page,
          panels: spec.panels.map((p) => pick(p, PANEL_KEYS)),
          texts: spec.texts.map((t) => pick(t, TEXT_KEYS)),
          objects: spec.objects.map((o) => pick(o, OBJECT_KEYS)),
        },
        v.expected,
      )
    })
  }
})
