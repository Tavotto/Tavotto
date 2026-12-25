// golden vectors 腿：与 pytest（tests/test_chart_model_vectors.py）共跑同一份
// tests/golden/chart_model_vectors.json，断言两侧同一「接受 / 拒绝 + 同码」。
import { createHash } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/chart_model_vectors.json'
import { digestOf, floatGridRow, identityBytes, validateChartBinding, validateChartModel, type ChartModel } from './chartModel'

const caseList = vectors.vectors as {
  name: string
  model: unknown
  binding: unknown
  expect: string
}[]

it('keeps worksheet doubles in the contour grid cell editor', () => {
  const model = caseList.find(v => v.name === 'contour-grid-packed')!.model as ChartModel
  const grid = model.dataset.grids!.g1
  if (!grid.encoding) throw new Error('Expected packed worksheet grid')
  const encoding = grid.encoding
  expect(floatGridRow(grid.values[0], encoding)).toEqual([0.04, 0.3, 0.8])
  expect(() => floatGridRow(grid.values[0], encoding, 2)).toThrow(RangeError)
})

it('rejects non-finite tick label shifts that JSON vectors cannot carry', () => {
  const model = structuredClone(caseList.find(v => v.name === 'tick-label-shift-ok')!.model) as ChartModel
  for (const bad of [NaN, Infinity, -Infinity]) {
    model.axes[0].tick_label_shift = { x: [bad, 0] }
    expect(validateChartModel(model)).toEqual({ ok: false, code: 'chart_model_invalid' })
  }
})

describe('chart model golden vectors', () => {
  for (const v of caseList) {
    it(v.name, () => {
      const modelVerdict = validateChartModel(v.model)
      if (v.expect.startsWith('binding:')) {
        // N4 legend 合同等向量：模型本身合法，判据落在 validateChartBinding。
        expect(modelVerdict).toEqual({ ok: true })
        expect(validateChartBinding(v.binding, v.model as never)).toEqual({
          ok: false,
          code: v.expect.slice('binding:'.length),
        })
        return
      }
      if (v.expect === 'ok') {
        expect(modelVerdict).toEqual({ ok: true })
        const bindingVerdict = validateChartBinding(v.binding, v.model as never)
        expect(bindingVerdict).toEqual({ ok: true })
        return
      }
      if (v.expect === 'chart_binding_stale' || v.expect === 'chart_source_mismatch') {
        expect(modelVerdict).toEqual({ ok: true })
        expect(validateChartBinding(v.binding, v.model as never)).toEqual({
          ok: false,
          code: v.expect,
        })
        return
      }
      expect(modelVerdict).toEqual({ ok: false, code: v.expect })
    })
  }

  it('vectors file is the shared one and non-empty', () => {
    expect(vectors.schema).toBe(1)
    expect(caseList.length).toBeGreaterThan(5)
  })
})

it('keeps Python column bytes across consecutive fractional runs and integer boundaries', () => {
  const data = [...Array(1025).fill(0.5), -0, 1, true, null, 2 ** 53, '', ...Array(513).fill(-0.25)]
  const expected = '[' + 'd3fe0000000000000'.repeat(1025) + 'i0;i1;TNd4340000000000000s0:'
    + 'dbfd0000000000000'.repeat(513) + ']'
  expect(identityBytes(data)).toBe(expected)
  expect(digestOf(data)).toBe(createHash('sha256').update(expected).digest('hex'))
})

it('keeps integer runs distinct from booleans and large doubles', () => {
  const values = Array(128).fill([0, -0, -17, 2 ** 53 - 1]).flat()
  const data = [...values, false, 2 ** 53, -(2 ** 53), true, ...values]
  const run = 'i0;i0;i-17;i9007199254740991;'.repeat(128)
  const expected = '[' + run + 'Fd4340000000000000dc340000000000000T' + run + ']'
  expect(identityBytes(data)).toBe(expected)
  expect(digestOf(data)).toBe(createHash('sha256').update(expected).digest('hex'))
})

it('hashes the Python identity across Unicode ordering, numeric and SHA-256 block boundaries', () => {
  const row = { '😀': 1, '\ue000': -0, 'μ': [true, false, null, 0.5, 2 ** 53] }
  const canonical = '{s2:cebc[TFNd3fe0000000000000d4340000000000000]s3:ee8080i0;s4:f09f9880i1;}'
  expect(identityBytes(row)).toBe(canonical)
  // Each null adds one byte, covering every final block length and both padding paths.
  for (let n = 0; n < 128; n++) {
    const expected = createHash('sha256').update('[' + canonical + 'N'.repeat(n) + ']').digest('hex')
    expect(digestOf([row, ...Array(n).fill(null)])).toBe(expected)
  }
})
