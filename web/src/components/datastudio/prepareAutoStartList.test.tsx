/**
 * 自动启动整理的接线（ADR 0215 修订 2026-12-07）：从数据清单里**点**一份轨迹文件才会起；点普通表格、方向键漫游（焦点移动）不起；
 * 读懂数据回 `script.recommended` 时，对点选的那份起。接口全 mock。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import {
  aiDataFigurePropose,
  aiDataFilesAll,
  aiDataOverview,
  aiDataPrepareAvailable,
  aiDataPrepareGet,
  aiDataPrepareStart,
  aiDataPrepareTranscript,
  aiDataUnderstanding,
  type AiDataOverview,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
} from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { resetAutoPrepareForTests, usePrepareStore } from '@/store/dataPrepareStore'
import { useProjectStore } from '@/store/projectStore'
import { DataDrawer } from './DataDrawer'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataUnderstanding: vi.fn(),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
  fetchAiCapabilities: vi.fn(() => new Promise(() => {})),
  aiDataProgressCancel: vi.fn(async () => ({ cancelled: false, state: 'none' })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))

const files = vi.mocked(aiDataFilesAll)
const overview = vi.mocked(aiDataOverview)
const propose = vi.mocked(aiDataFigurePropose)
const poll = vi.mocked(aiDataUnderstanding)
const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const pget = vi.mocked(aiDataPrepareGet)
const transcript = vi.mocked(aiDataPrepareTranscript)
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const running = (): AiPrepareSession => ({ sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET })
const choice: AiDataUnderstandingChoice = { state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] }
const tbl = (path: string) => ({ path, size: 1, table: { status: 'ok' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 3, rows: 144 } })
const ov = (path: string): AiDataOverview => ({
  path, sheet: null, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 144, columns: 2, layout: null,
  fields: [{ name: 'a', kind: 'numeric', numeric: 3, text: 0, empty: 0, nan: 0, id_like: false }],
  preview_rows: [], truncated: false, lead_lines: [], raw_lines: [],
})
const cands = (extra: Record<string, unknown> = {}) => ({
  kind: 'candidates' as const, session: 'S1', dropped: [], render: 'lazy' as const, header_row: 1, defaults: [], mixed_cells: [],
  roles: { x: 'a', y: ['b'], group: null, facet: null, unit: null, options: { x: ['a'], y: ['b'], group: [] } },
  items: [{ id: 'i1', title_code: 'line_points', why_code: 'line_points', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/1', thumbnail_status: 'pending' as const }],
  ...extra,
})

let root: Root
let host: HTMLDivElement
const row = (name: string) => [...document.querySelectorAll<HTMLElement>('[data-studio-nav]')].find((r) => r.textContent!.includes(name))!
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })

beforeEach(async () => {
  for (const m of [files, overview, propose, poll, avail, start, pget, transcript]) m.mockReset()
  files.mockResolvedValue({ files: [tbl('t.lammpstrj'), tbl('a.csv')], truncated: false, understanding: choice })
  overview.mockImplementation(async (ref: { path: string }) => ov(ref.path))
  propose.mockResolvedValue(cands())
  avail.mockResolvedValue(true)
  start.mockResolvedValue(running())
  pget.mockResolvedValue(running())
  transcript.mockResolvedValue({ rev: 0, items: [] })
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  resetAutoPrepareForTests()
  useProjectStore.setState({ project: { open: true, name: 'proj', writable: true } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => { root.render(<TooltipProvider><DataDrawer /><DataPanel /></TooltipProvider>) })
  await settle()
  await settle()
})
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  document.body.innerHTML = ''
  usePrepareStore.getState().clear()
  useDataFigureStore.getState().clear()
})

describe('清单里的点选', () => {
  it('点轨迹文件：自动起一次整理（不带指令）', async () => {
    await act(async () => row('t.lammpstrj').click())
    await settle()
    await settle()
    expect(start).toHaveBeenCalledTimes(1)
    expect(start.mock.calls[0]![0]).toMatchObject({ data: 't.lammpstrj' })
  })

  it('点普通表格：不起', async () => {
    await act(async () => row('a.csv').click())
    await settle()
    await settle()
    expect(start).not.toHaveBeenCalled()
  })

  it('方向键漫游（焦点移到轨迹文件上、此刻临时标签开着）：不起', async () => {
    await act(async () => row('a.csv').click())
    await settle()
    await act(async () => row('t.lammpstrj').focus())
    await settle()
    await settle()
    expect(useDataFigureStore.getState().selected?.path).toBe('t.lammpstrj') // 漫游确实换了文件
    expect(start).not.toHaveBeenCalled()
  })

  it('点普通表格后读懂数据建议写脚本：起一次', async () => {
    propose.mockResolvedValue(cands({ understanding: { id: 'U1', state: 'ready', answers: {}, header_rows: {}, roles: [], dropped: 0, script: { recommended: true, reason_code: 'per_record' } } }))
    await act(async () => row('a.csv').click())
    await settle()
    await settle()
    await settle()
    expect(start).toHaveBeenCalledTimes(1)
    expect(start.mock.calls[0]![0]).toMatchObject({ data: 'a.csv' })
  })

  it('读懂数据没建议脚本（或明确 false）：不起', async () => {
    propose.mockResolvedValue(cands({ understanding: { id: 'U1', state: 'ready', answers: {}, header_rows: {}, roles: [], dropped: 0, script: { recommended: false, reason_code: '' } } }))
    await act(async () => row('a.csv').click())
    await settle()
    await settle()
    await settle()
    expect(start).not.toHaveBeenCalled()
  })
})
