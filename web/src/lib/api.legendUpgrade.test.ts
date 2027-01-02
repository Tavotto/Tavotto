import { expect, it } from 'vitest'
import { ApiError, originLegendMetricEdit } from './api'
import data from '../../../tests/fixtures/origin_legend_layout_cases.json'
import chartVectors from '../../../tests/golden/chart_model_vectors.json'
import type { PanelChartState } from '@/types/document'
import { validateChartBinding } from '@/types/chartModel'

// 后端给得出的每一种图例升级，界面都得认，否则只提示“请先预览”却没有按钮。
// 这些用例由 tests/test_origin_legend_upgrade_fields.py 对着后端函数核对。
it.each(data.cases)('previews: $name', ({ saved, layout }) => {
  const v = chartVectors.vectors.find(v => v.name === 'valid-legend-follow-custom')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const original = chart.binding.legend![0]
  chart.binding.legend![0] = { ...original, ...saved } as typeof original
  const error = new ApiError('preview', 409, {
    code: 'origin_copy_legend_layout', params: { sample_layouts: { [original.id]: layout }, patches: [] },
  })
  const updated = originLegendMetricEdit(error, chart)
  expect(updated?.binding.legend![0]).toMatchObject(layout)
  expect(originLegendMetricEdit(error, updated!)).toBeNull()
})

it('keeps a valid grid layout out of the Origin metric upgrade', () => {
  const v = chartVectors.vectors.find(v => v.name === 'legend-grid-full')!
  const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
  const original = chart.binding.legend![0]
  const layout = { grid_layout: original.grid_layout }
  expect(layout.grid_layout).toBeDefined()
  expect(validateChartBinding(chart.binding, chart.model)).toEqual({ ok: true })
  delete original.grid_layout
  expect(validateChartBinding(chart.binding, chart.model)).toEqual({ ok: true })
  const error = new ApiError('preview', 409, {
    code: 'origin_copy_legend_layout', params: { sample_layouts: { [original.id]: layout }, patches: [] },
  })
  expect(originLegendMetricEdit(error, chart)).toBeNull()
  expect(original.grid_layout).toBeUndefined()
})
