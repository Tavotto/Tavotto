/**
 * 「读懂数据」隐私说明只显示一次：出备选的响应表明这一次真的起了「读懂数据」、且这台机器上没确认过，才在数据页右栏显示已批原文。
 * 接口全 mock，不发网络请求；不用计时断言。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useUiStore } from '@/store/uiStore'
import { i18n } from '@/i18n'
import { aiDataChoiceSet, aiDataFigurePropose, aiDataFilesAll, aiDataOverview, type AiDataOverview, type AiDataUnderstanding } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useProjectStore } from '@/store/projectStore'
import { UNDERSTANDING_NOTICE_KEY, useUnderstandingNoticeStore } from '@/store/understandingNoticeStore'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataUnderstanding: vi.fn(async () => ({ id: 'U1', state: 'pending' })),
  aiDataChoiceSet: vi.fn(),
  fetchAiCapabilities: vi.fn(() => new Promise(() => {})),
  aiDataProgressCancel: vi.fn(async () => ({ cancelled: false, state: 'none' })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(sel: string) => document.querySelector<T>(sel)
const propose = vi.mocked(aiDataFigurePropose)
const choiceSet = vi.mocked(aiDataChoiceSet)
const ORIGINAL = i18n.t('dataFigureV2.privacy.read', { ns: 'ai' })

const ov = (): AiDataOverview => ({
  path: 'growth.csv', sheet: null, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 144, columns: 3, layout: null,
  fields: [{ name: 'day', kind: 'numeric', numeric: 3, text: 0, empty: 0, nan: 0, id_like: false }],
  preview_rows: [], truncated: false, lead_lines: [], raw_lines: [],
})
const roles = { x: 'day', y: ['tumor_volume'], group: null, facet: null, unit: null, options: { x: ['day'], y: ['tumor_volume'], group: [] } }
const cands = (understanding?: AiDataUnderstanding) => ({
  kind: 'candidates' as const, session: 'S1', dropped: [], render: 'lazy' as const, header_row: 1, roles, defaults: [], mixed_cells: [],
  items: [{ id: 'i1', title_code: 'line_band', why_code: 'line_band', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/1', thumbnail_status: 'pending' as const }],
  ...(understanding ? { understanding } : {}),
})
const store = () => useDataFigureStore.getState()
const settle = async () => act(async () => { await Promise.resolve() })
const pick = async () => {
  await act(async () => store().select({ path: 'growth.csv', sheet: null }))
  await settle()
  await settle()
}
const note = () => q('[data-data-understanding-notice]')

beforeEach(async () => {
  for (const f of [propose, choiceSet, vi.mocked(aiDataFilesAll), vi.mocked(aiDataOverview)]) f.mockReset()
  try { window.localStorage.clear() } catch { /* 无存储环境 */ }
  useUnderstandingNoticeStore.setState({ acked: false })
  setCurrentProjectId('pa')
  store().clear()
  useProjectStore.setState({ project: { open: true, name: 'proj', writable: true } })
  vi.mocked(aiDataFilesAll).mockResolvedValue({ files: [{ path: 'growth.csv', size: 1, table: { status: 'ok', code: null, delimiter: 'comma', header_row: 1, columns: 3, rows: 144 } }], truncated: false })
  vi.mocked(aiDataOverview).mockResolvedValue(ov())
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => { root.render(<TooltipProvider><DataPanel /></TooltipProvider>) })
})
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  document.body.innerHTML = ''
  store().clear()
  vi.restoreAllMocks()
})

describe('「读懂数据」隐私说明只显示一次', () => {
  it('响应里起了读懂数据且没确认过：显示已批原文与两个按钮，位置在文件名之后、其余内容之前', async () => {
    propose.mockResolvedValue(cands({ id: 'U1', state: 'pending' }))
    await pick()
    const n = note()!
    expect(n).not.toBeNull()
    expect(n.firstChild!.textContent).toBe(ORIGINAL)
    expect(ORIGINAL.startsWith('「读懂数据」会把表名、列名、每列的类型和统计摘要')).toBe(true)
    expect(q('[data-data-understanding-ack]')!.textContent).toBe('已了解')
    expect(q('[data-data-understanding-ack]')!.getAttribute('title')).toBe('不再显示此说明')
    expect(q('[data-data-understanding-stop]')!.textContent).toBe('停用')
    expect(q('[data-data-understanding-stop]')!.getAttribute('title')).toBe('不再使用 AI 读懂数据，可在左下角的 AI 菜单中重新开启')
    const header = q('[data-data-panel] header')!
    expect(header.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(q('[data-data-roles]')!.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
  })

  it('终态（ready / failed）的响应也算真的起过', async () => {
    propose.mockResolvedValue(cands({ id: 'U1', state: 'failed', reason: 'timeout' }))
    await pick()
    expect(note()).not.toBeNull()
  })

  it('点「已了解」：消失、写入本机标记，再次出备选不再显示', async () => {
    propose.mockResolvedValue(cands({ id: 'U1', state: 'pending' }))
    await pick()
    await act(async () => q('[data-data-understanding-ack]')!.click())
    expect(note()).toBeNull()
    expect(window.localStorage.getItem(UNDERSTANDING_NOTICE_KEY)).toBe('1')
    await act(async () => store().setRole('x', 'none'))
    await settle()
    expect(propose.mock.calls.length).toBeGreaterThan(1)
    expect(note()).toBeNull()
  })

  it('点「停用」：走 AI 菜单「关闭」同一个动作，成功后消失、不再显示', async () => {
    propose.mockResolvedValue(cands({ id: 'U1', state: 'pending' }))
    choiceSet.mockResolvedValue({ understanding: { mode: 'off', chosen: null, connection: null, state: 'off', options: [] } } as never)
    await pick()
    await act(async () => q('[data-data-understanding-stop]')!.click())
    await settle()
    expect(choiceSet).toHaveBeenCalledTimes(1)
    expect(choiceSet.mock.calls[0]![0]).toEqual({ mode: 'off' })
    expect(note()).toBeNull()
    expect(window.localStorage.getItem(UNDERSTANDING_NOTICE_KEY)).toBe('1')
  })

  it('点「停用」但关闭没成功：说明留着，不假装已关', async () => {
    propose.mockResolvedValue(cands({ id: 'U1', state: 'pending' }))
    choiceSet.mockRejectedValue(new Error('boom'))
    await pick()
    await act(async () => q('[data-data-understanding-stop]')!.click())
    await settle()
    expect(note()).not.toBeNull()
    expect(window.localStorage.getItem(UNDERSTANDING_NOTICE_KEY)).toBeNull()
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  it('没起读懂数据（响应里没有 understanding / 状态是 off）：不显示', async () => {
    propose.mockResolvedValueOnce(cands())
    await pick()
    expect(note()).toBeNull()
    propose.mockResolvedValue(cands({ id: 'U1', state: 'off' }))
    await act(async () => store().setRole('x', 'none'))
    await settle()
    expect(note()).toBeNull()
  })

  it('本机已有标记：不显示', async () => {
    window.localStorage.setItem(UNDERSTANDING_NOTICE_KEY, '1')
    useUnderstandingNoticeStore.setState({ acked: true })
    propose.mockResolvedValue(cands({ id: 'U1', state: 'pending' }))
    await pick()
    expect(note()).toBeNull()
  })

  it('localStorage 抛错：不崩，确认后这次会话内不再显示', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('denied') })
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
    propose.mockResolvedValue(cands({ id: 'U1', state: 'pending' }))
    await pick()
    expect(note()).not.toBeNull()
    await act(async () => q('[data-data-understanding-ack]')!.click())
    expect(note()).toBeNull()
    await act(async () => store().setRole('x', 'none'))
    await settle()
    expect(note()).toBeNull()
  })
})
