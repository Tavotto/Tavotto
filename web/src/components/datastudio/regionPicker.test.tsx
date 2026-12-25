/**
 * 工作表认不出表头、也没有可挑的块（后端概览 `grid`）：① 清单说「待框选」、不能多选；② 拖动框选一块 = 只读那一块照常出备选（请求带 `region`）；
 * ③ 框选的一块读不成：框还在、换一句提示，改了框才能再点；④ 键盘也能框选；⑤ 行多时只画可见的行。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, aiDataOverview, type AiDataFileEntry } from '@/lib/api'
import { fileRows, withOverview } from '@/lib/dataFigure'
import { setCurrentProjectId } from '@/lib/session'
import { boxOfRegion, columnLetter, regionOf } from '@/lib/sheetRegion'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataDraft } from './DataDraft'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFigurePropose: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)
const overview = vi.mocked(aiDataOverview)

const SHEET = { path: 'g.xlsx', sheet: 'S' }
const GRID = [
  { line: 1, cells: ['记录'] },
  { line: 4, cells: ['', '时间', '对照'] },
  { line: 5, cells: ['', '0', '0.1'] },
  { line: 6, cells: ['', '1', '0.2'] },
]
const ENTRY = { path: 'g.xlsx', size: 1, sheets: [{ name: 'S', hidden: false, rows: null, columns: null, status: 'unreadable', code: 'data_header_invalid', selectable: true }] } as unknown as AiDataFileEntry
const bad = (path: string, grid = GRID) => ({ status: 'unreadable', code: 'data_header_invalid', path, sheet: null, fields: [], preview_rows: [], raw_lines: [], grid })

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)) })
const phase = () => useDataFigureStore.getState().phase
/** jsdom 没有布局：滚动区在 (0,0)，列宽 80、行高 28、行号栏 44、列号栏 24 */
const at = (r: number, c: number) => ({ clientX: 44 + c * 80 + 5, clientY: 24 + (r - 1) * 28 + 5 })
const fire = (type: string, r: number, c: number, more: object = {}) =>
  act(async () => void q('[role=grid]')!.dispatchEvent(new MouseEvent(type, { bubbles: true, button: 0, ...at(r, c), ...more })))
const key = (k: string, shiftKey = false) => act(async () => void q('[role=grid]')!.dispatchEvent(new KeyboardEvent('keydown', { key: k, shiftKey, bubbles: true, cancelable: true })))
const drag = async (a: [number, number], z: [number, number]) => {
  await fire('pointerdown', ...a)
  await fire('pointermove', ...z)
  await fire('pointerup', ...z)
}
const drawButton = () => q<HTMLButtonElement>('[data-region-draw]')!

beforeEach(async () => {
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 284 })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 400 })
  propose.mockReset()
  overview.mockReset()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  propose.mockResolvedValue({ kind: 'nothing', reasons: ['no_numeric'], defaults: [], dropped: [] } as never)
  overview.mockImplementation(async (o) => (o.region === 'B4:C6'
    ? { status: 'ok', code: null, path: o.path, sheet: 'S', rows: 2, columns: 2, fields: [{ name: '时间', kind: 'numeric' }, { name: '对照', kind: 'numeric' }], preview_rows: [], raw_lines: [] }
    : bad(o.path)) as never)
  useDataFigureStore.setState({ bindingCaptured: true, files: { status: 'ready', entries: [ENTRY], truncated: false } as never })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataDraft /></TooltipProvider>))
  await act(async () => useDataFigureStore.getState().select(SHEET))
  await flush()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useDataFigureStore.getState().clear()
  Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth')
  Reflect.deleteProperty(HTMLElement.prototype, 'clientHeight')
})

describe('工作表读不出时让用户框选', () => {
  it('清单里是「待框选」，不是读不了；没有可框选的仍是读不了', () => {
    const row = fileRows([ENTRY])[0]!.rows[0]!
    expect(row.status).toEqual({ kind: 'select' })
    expect(withOverview(row, { ...bad('g.xlsx'), sheet: 'S' } as never)).toEqual({ kind: 'select' })
    const none = { ...ENTRY, sheets: [{ ...(ENTRY as { sheets: object[] }).sheets[0], selectable: undefined }] } as never
    expect(fileRows([none])[0]!.rows[0]!.status).toEqual({ kind: 'unreadable', code: 'data_header_invalid' })
  })

  it('拖动框住一块再点「绘图」：只读那一块；没框选时按钮不能点；空行照样占一行', async () => {
    expect(phase()).toBe('pickregion')
    expect(drawButton().disabled).toBe(true)
    expect(document.querySelectorAll('[role=rowheader]')).toHaveLength(6)
    await drag([4, 1], [6, 2])
    expect(q('[role=grid]')!.dataset.region).toBe('B4:C6')
    expect(document.querySelectorAll('[aria-selected=true]')).toHaveLength(6)
    await act(async () => drawButton().click())
    await flush()
    expect(useDataFigureStore.getState().selected).toEqual({ ...SHEET, region: 'B4:C6' })
    expect(propose.mock.calls.at(-1)![0]).toMatchObject({ table: 'g.xlsx', sheet: 'S', region: 'B4:C6' })
  })

  it('框选的一块读不成：框还在、换成那句提示；改了框才能再点', async () => {
    await drag([5, 1], [6, 2])
    await act(async () => drawButton().click())
    await flush()
    expect(phase()).toBe('pickregion')
    expect(propose).not.toHaveBeenCalled()
    expect(q('[data-region-lead]')!.dataset.regionLead).toBe('failed')
    expect(q('[role=grid]')!.dataset.region).toBe('B5:C6')
    expect(drawButton().disabled).toBe(true)
    // 重新打开时滚到框的上方两行；浏览器会按内容高度收回来，jsdom 不会
    expect(q('[role=grid]')!.scrollTop).toBe(56)
    q('[role=grid]')!.scrollTop = 0
    await drag([4, 1], [6, 2])
    expect(q('[data-region-lead]')!.dataset.regionLead).toBe('pick')
    expect(drawButton().disabled).toBe(false)
  })

  it('键盘：方向键移动、按住 Shift 扩大、回车绘图；Shift+点选也扩大', async () => {
    await fire('pointerdown', 4, 0)
    await fire('pointerup', 4, 0)
    await key('ArrowRight')
    await key('ArrowDown', true)
    expect(q('[role=grid]')!.dataset.region).toBe('B4:B5')
    await fire('pointerdown', 6, 2, { shiftKey: true })
    await fire('pointerup', 6, 2, { shiftKey: true })
    expect(q('[role=grid]')!.dataset.region).toBe('B4:C6')
    await key('Enter')
    await flush()
    expect(useDataFigureStore.getState().selected?.region).toBe('B4:C6')
  })

  it('行很多时只画可见的行', async () => {
    const many = Array.from({ length: 5000 }, (_, i) => ({ line: i + 1, cells: ['a', String(i)] }))
    overview.mockResolvedValue(bad('g.xlsx', many) as never)
    await act(async () => useDataFigureStore.getState().closeDraft())
    await act(async () => useDataFigureStore.getState().select(SHEET))
    await flush()
    expect(q('[role=grid]')!.getAttribute('aria-rowcount')).toBe('5000')
    expect(document.querySelectorAll('[role=rowheader]').length).toBeLessThan(60)
  })
})

it('列号与区域互转', () => {
  expect([0, 25, 26, 63, 701, 702].map(columnLetter)).toEqual(['A', 'Z', 'AA', 'BL', 'ZZ', 'AAA'])
  for (const r of ['A1:B2', 'Z9:AB120', 'AAA3:AAB4']) expect(regionOf(boxOfRegion(r)!)).toBe(r)
  expect(boxOfRegion('B4')).toBeNull()
})
