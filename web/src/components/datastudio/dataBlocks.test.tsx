/**
 * 一张工作表里放着几块数据（后端概览 `blocks`）：① 清单说有几块、不说读不了，也不能多选；② 点开列出每一块，点一块 = 只读那一块照常出备选（请求带 `region`）；
 * ③ 右栏「数据块」换到另一块；④ 小图用的临时会话离开时放掉、且不调模型；⑤ 清单高亮仍是那张工作表。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigureDiscard, aiDataFigurePropose, aiDataOverview, type AiDataFileEntry } from '@/lib/api'
import { fileRows, sameTable, sheetRefOf, tableKey } from '@/lib/dataFigure'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataDraft } from './DataDraft'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
Element.prototype.releasePointerCapture ??= () => {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFigurePropose: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)
const overview = vi.mocked(aiDataOverview)
const discard = vi.mocked(aiDataFigureDiscard)

const SHEET = { path: 'fig6.xlsx', sheet: 'S' }
const BLOCKS = [
  { region: 'A1:A9', title: 'Figure 6B', rows: 7, columns: ['d'], width: 1 },
  { region: 'D1:E9', title: null, rows: 8, columns: ['x', 'y'], width: 2 },
]
const ENTRY = { path: 'fig6.xlsx', size: 1, sheets: [{ name: 'S', hidden: false, rows: null, columns: null, status: 'unreadable', code: 'data_header_invalid', blocks: 2 }] } as unknown as AiDataFileEntry

let root: Root
let host: HTMLDivElement
const qa = <T extends Element = HTMLElement>(s: string) => [...document.querySelectorAll<T>(s)]
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)) })
beforeEach(async () => {
  propose.mockReset()
  overview.mockReset()
  discard.mockClear()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  propose.mockImplementation(async (b) => ({ kind: 'candidates', session: `S-${b.region}-${b.understand === false ? 'thumb' : 'real'}`, items: [{ id: 'c0', title_code: 'scatter_fit', why_code: 'scatter_fit', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${b.region}`, thumbnail_status: 'pending' }], defaults: [], dropped: [] }) as never)
  overview.mockImplementation(async (q) => (q.region
    ? { status: 'ok', code: null, path: q.path, sheet: 'S', rows: 8, columns: 2, fields: [{ name: 'x', kind: 'numeric' }, { name: 'y', kind: 'numeric' }], preview_rows: [], raw_lines: [] }
    : { status: 'unreadable', code: 'data_header_invalid', path: q.path, sheet: 'S', fields: [], preview_rows: [], raw_lines: [], blocks: BLOCKS }) as never)
  useDataFigureStore.setState({ bindingCaptured: true, files: { status: 'ready', entries: [ENTRY], truncated: false } as never })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataDraft /><DataPanel /></TooltipProvider>))
  await act(async () => useDataFigureStore.getState().select(SHEET))
  await flush()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
})

describe('几块数据让用户挑', () => {
  it('清单里是「几块数据」，不是读不了', () => {
    expect(fileRows([ENTRY])[0]!.rows[0]!.status).toEqual({ kind: 'blocks', count: 2 })
  })

  it('点开列出每一块：名字、行列数、小图；小图不调模型', () => {
    expect(useDataFigureStore.getState().phase).toBe('pickblock')
    const cards = qa('[data-block]')
    expect(cards.map((c) => c.textContent)).toEqual(['Figure 6B7 行 · 1 列', 'x、y8 行 · 2 列'])
    expect(qa<HTMLImageElement>('[data-block] img')).toHaveLength(2)
    expect(propose.mock.calls.map(([b]) => [b.region, b.understand])).toEqual([['A1:A9', false], ['D1:E9', false]])
  })

  it('点一块：只读那一块出备选；临时会话放掉；高亮仍认得是那张工作表', async () => {
    await act(async () => qa('[data-block="D1:E9"]')[0]!.click())
    await flush()
    const s = useDataFigureStore.getState()
    expect(s.phase).toBe('ready')
    expect(s.selected).toEqual({ ...SHEET, region: 'D1:E9' })
    expect(sameTable(sheetRefOf(s.selected!), SHEET)).toBe(true)
    expect(propose.mock.calls.at(-1)![0]).toMatchObject({ table: 'fig6.xlsx', sheet: 'S', region: 'D1:E9' })
    expect(discard.mock.calls.map((c) => c[0])).toEqual(['S-A1:A9-thumb', 'S-D1:E9-thumb'])
    expect(qa('[data-block-picker]')).toHaveLength(0)
    expect(qa('[data-data-role="block"]')).toHaveLength(1)
  })

  it('两块是两份各自留存的草稿；没有块的表键不变', () => {
    expect(tableKey(SHEET)).toBe('["fig6.xlsx","S"]')
    expect(tableKey({ ...SHEET, region: 'A1:A9' })).not.toBe(tableKey({ ...SHEET, region: 'D1:E9' }))
  })

  it('一块的小图取不到：卡片还在，照样能选', async () => {
    await act(async () => useDataFigureStore.getState().closeDraft())
    propose.mockRejectedValueOnce(new Error('x'))
    await act(async () => useDataFigureStore.getState().select(SHEET))
    await flush()
    expect(qa('[data-block]')).toHaveLength(2)
    expect(qa('[data-block] img')).toHaveLength(1)
  })
})
