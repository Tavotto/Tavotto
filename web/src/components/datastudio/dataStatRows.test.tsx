/** 附着的汇总行（均值 / 标准误 / 样本量）不绘制：接在行列数后面说一句，悬停列出是哪几行；没有就不出现。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import type { AiDataOverview } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { overviewKeyOf, useDataFigureStore } from '@/store/dataFigureStore'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const ref = { path: 'a.csv', sheet: null }
let root: Root
let host: HTMLDivElement
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useDataFigureStore.getState().clear()
})
const mount = async (stat_rows?: AiDataOverview['stat_rows'], group: (typeof ref)[] | null = null) => {
  const data: AiDataOverview = {
    ...ref, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 12, columns: 4, layout: null, fields: [],
    preview_rows: [], truncated: false, lead_lines: [], raw_lines: [], ...(stat_rows ? { stat_rows } : {}),
  }
  useDataFigureStore.setState({ selected: ref, group, phase: 'ready', roles: null, overviews: { [overviewKeyOf(ref, {})]: { phase: 'ready', data } } } as never)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
}
const meta = () => document.querySelector('[data-data-panel-meta]')

describe('汇总行的说明', () => {
  it('接在行列数后面，悬停列出名字与行号；行号不知道时只写名字', async () => {
    await mount([{ name: 'Mean', line: 2 }, { name: 'SEM', line: 3 }, { name: 'n', line: 0 }])
    expect(meta()!.textContent).toBe('12 行 · 4 列 · 已排除 3 行汇总')
    expect(document.querySelector('[data-data-stat-rows]')!.getAttribute('title')).toBe('Mean（第 2 行）、SEM（第 3 行）、n')
  })
  it('没有汇总行的表与原来一样', async () => {
    await mount()
    expect(meta()!.textContent).toBe('12 行 · 4 列')
  })
  it('合画不显示（概览只有第一份的）', async () => {
    await mount([{ name: 'Mean', line: 2 }], [ref, { path: 'b.csv', sheet: null }])
    expect(document.querySelector('[data-data-stat-rows]')).toBeNull()
  })
})
