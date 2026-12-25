/**
 * 一张工作表里放着几块数据（后端概览 `blocks`）：① 清单说有几块、不说读不了，也不能多选；② 点开列出每一块，点一块 = 只读那一块照常出备选（请求带 `region`）；
 * ③ 右栏「数据块」换到另一块；④ 小图用的临时会话离开时放掉、且不调模型；⑤ 清单高亮仍是那张工作表。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigureDiscard, aiDataFigurePropose, aiDataOverview, aiDataThumbnailBlob, type AiDataFileEntry } from '@/lib/api'
import { makeOrigin, readPanelOrigin, toPanelOrigin } from '@/lib/dataFigureOrigin'
import { fileRows, sameTable, sheetRefOf, tableKey, withOverview } from '@/lib/dataFigure'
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
  aiDataThumbnailBlob: vi.fn(async () => new Blob(['png'])),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)
const overview = vi.mocked(aiDataOverview)
const discard = vi.mocked(aiDataFigureDiscard)
const thumbBlob = vi.mocked(aiDataThumbnailBlob)
let urlSeq = 0
const revoked: string[] = []
URL.createObjectURL = () => `blob:${++urlSeq}`
URL.revokeObjectURL = (u) => void revoked.push(u)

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
  discard.mockReset()
  discard.mockResolvedValue({ ok: true })
  thumbBlob.mockReset()
  thumbBlob.mockResolvedValue(new Blob(['png']))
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

  it('块比后端名额多：同一时刻只占一个会话，小图取回来才放掉', async () => {
    await act(async () => useDataFigureStore.getState().closeDraft())
    const many = Array.from({ length: 9 }, (_, i) => ({ region: `A${i}:B9`, title: null, rows: 8, columns: ['x'], width: 1 }))
    overview.mockResolvedValue({ status: 'unreadable', code: 'data_header_invalid', path: 'fig6.xlsx', sheet: 'S', fields: [], preview_rows: [], raw_lines: [], blocks: many } as never)
    const live = new Set<string>()
    let peak = 0
    const base = propose.getMockImplementation()!
    propose.mockImplementation(async (b, ...rest) => {
      const res = (await base(b, ...rest)) as { session: string }
      live.add(res.session)
      peak = Math.max(peak, live.size)
      return res as never
    })
    discard.mockImplementation(async (s) => {
      live.delete(s)
      return { ok: true }
    })
    thumbBlob.mockImplementation(async (src) => {
      expect([...live].some((s) => src.includes(s.slice(2, s.lastIndexOf('-'))))).toBe(true)
      return new Blob(['png'])
    })
    useDataFigureStore.setState({ overviews: {} })
    await act(async () => useDataFigureStore.getState().select(SHEET))
    await flush()
    await flush()
    expect(qa('[data-block] img')).toHaveLength(9)
    expect(peak).toBe(1)
    expect(live.size).toBe(0)
  })

  it('文本表里的几块：清单与选块页都说「这个文件」，挑一块带着范围出备选', async () => {
    const file = { path: 'two.csv', size: 1, table: { status: 'unsure', code: null, blocks: 2 } } as unknown as AiDataFileEntry
    expect(fileRows([file])[0]!.rows[0]!.status).toEqual({ kind: 'blocks', count: 2, file: true })
    await act(async () => useDataFigureStore.getState().closeDraft())
    await act(async () => useDataFigureStore.getState().select({ path: 'two.csv', sheet: null }))
    await flush()
    expect(useDataFigureStore.getState().phase).toBe('pickblock')
    expect(qa('[data-block-picker] p')[0]!.textContent).toBe('这个文件里有 2 块数据可以绘图，请选择一块。')
    await act(async () => qa('[data-block="D1:E9"]')[0]!.click())
    await flush()
    expect(propose.mock.calls.at(-1)![0]).toMatchObject({ table: 'two.csv', region: 'D1:E9' })
    expect(propose.mock.calls.at(-1)![0]).not.toHaveProperty('sheet')
  })

  it('整张读得成、其实并排几张表：同样先让用户挑，清单也说几块；挑过的那一块照常出备选', async () => {
    await act(async () => useDataFigureStore.getState().closeDraft())
    const whole = { status: 'ok', code: null, path: 'fig6.xlsx', sheet: 'S', rows: 8, columns: 4, fields: [{ name: 'x', kind: 'numeric' }], preview_rows: [], raw_lines: [], blocks: BLOCKS }
    const base = overview.getMockImplementation()!
    overview.mockImplementation(async (q, ...rest) => (q.region ? base(q, ...rest) : (whole as never)))
    useDataFigureStore.setState({ overviews: {} })
    await act(async () => useDataFigureStore.getState().select(SHEET))
    await flush()
    expect(useDataFigureStore.getState().phase).toBe('pickblock')
    expect(qa('[data-block]')).toHaveLength(2)
    const row = { ref: SHEET, status: { kind: 'table', rows: 8, columns: 4 } } as const
    expect(withOverview(row, whole as never)).toEqual({ kind: 'blocks', count: 2 })
    await act(async () => qa('[data-block="A1:A9"]')[0]!.click())
    await flush()
    expect(useDataFigureStore.getState().phase).toBe('ready')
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

describe('图的来历带着数据块', () => {
  const origin = (region?: string) =>
    makeOrigin({
      script: 'tavotto_figures/a.py',
      item: { id: 'c0', title_code: 'bar_error', error: 'sd', error_source: 'computed' } as never,
      file: { ...SHEET, ...(region ? { region } : {}) },
      grouped: false,
      headerRow: null,
      answers: {},
      spec: null,
      fontRange: null,
      dataSha256: 'a'.repeat(64),
      pj: 'pa',
    })!

  it('登记 → 落盘 → 读回，`region` 一直在；整张表没有这个键', () => {
    const stored = toPanelOrigin(origin('D1:E9'), 'fp')!
    expect(stored.file).toEqual({ ...SHEET, region: 'D1:E9' })
    expect(readPanelOrigin({ dataOrigin: JSON.parse(JSON.stringify(stored)) })!.file).toEqual({ ...SHEET, region: 'D1:E9' })
    expect(toPanelOrigin(origin(), 'fp')!.file).toEqual(SHEET)
    expect(readPanelOrigin({ dataOrigin: { ...stored, file: { ...SHEET, region: 1 as never } } })).toBeNull()
  })
})
