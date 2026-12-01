/**
 * 备选区失败态的标题：数据本身读不成（读表类稳定码，`DATA_READ_FAILURE_CODES`）时不再说「数据没问题」；其余原因（出图 / 提交失败、没有码）仍是已上线的原句。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { DATA_READ_FAILURE_CODES } from '@/lib/dataFigure'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataDraft } from './DataDraft'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
const title = () => document.querySelector('[data-studio-problem] p')!.textContent
const show = async (errorCode: string | null) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  useDataFigureStore.setState({ selected: { path: 'data/a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'failed', error: null, errorCode })
  await act(async () => root.render(<TooltipProvider><DataDraft /></TooltipProvider>))
}

beforeEach(() => {
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
})

describe('失败态标题', () => {
  it('data_ragged（数据读不成）：「这次没画出来。」', async () => {
    await show('data_ragged')
    expect(title()).toBe('这次没画出来。')
  })
  it.each(['propose_failed', 'figure_name_exhausted', 'data_changed', 'data_figure_recipe_invalid', null])('非读表原因 %s：仍是原句', async (code) => {
    await show(code)
    expect(title()).toBe('这次没画出来，数据没问题。')
  })
  it('闭集里全是 data_ 开头、且不含整理 / 保存类与备选对不上的码', () => {
    expect(DATA_READ_FAILURE_CODES.every((c) => c.startsWith('data_'))).toBe(true)
    expect(DATA_READ_FAILURE_CODES).not.toContain('data_changed')
    expect(DATA_READ_FAILURE_CODES).not.toContain('data_folder_not_writable')
    expect(DATA_READ_FAILURE_CODES.some((c) => c.startsWith('data_figure'))).toBe(false)
  })
})
