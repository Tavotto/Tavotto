/**
 * 整理失败 / 被取消的那一轮标题行最右的「反馈绘图问题」（ADR 0231 二期后续二）。
 * 判据的主语：入口在哪几种状态出现、点击时交给发送窗口的上下文（`{ prepared: 会话号 }`）、开关关着不出现；整理还在跑 / 成功 / 只是后来某一轮没成（会话仍是整理好）都不出现。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import {
  ApiError,
  aiDataFigurePropose,
  aiDataPrepareAvailable,
  aiDataPrepareCancel,
  aiDataPrepareContinue,
  aiDataPrepareStart,
  aiDataPrepareTranscript,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
  type AiPrepareTranscriptItem,
} from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useAiStore } from '@/store/aiStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { dataFigureEpoch, useDataFigureStore } from '@/store/dataFigureStore'
import { prepareKey, usePrepareStore, type PrepareSess } from '@/store/dataPrepareStore'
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
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareCancel: vi.fn(),
  aiDataPrepareContinue: vi.fn(),
  aiDataPrepareDiscard: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)
const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const cancel = vi.mocked(aiDataPrepareCancel)
const cont = vi.mocked(aiDataPrepareContinue)
const transcript = vi.mocked(aiDataPrepareTranscript)

const PATH = 'data/film.txt'
const SID = 'aaaaaaaaaaaa'
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const server = (o: Partial<AiPrepareSession> = {}): AiPrepareSession => ({
  sid: SID, state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET, question: false, transcript_rev: 1, ...o,
})
const key = (): AiDataUnderstandingChoice => ({ state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] })

type Item = AiPrepareTranscriptItem
const user = (round: number, text: string, isDefault = false): Item => ({ kind: 'user', round, text, default: isDefault })
const step = (round: number, code: 'reading' | 'writing' | 'running' | 'checking', n = 1): Item => ({ kind: 'step', round, code, ok: true, n })
const ai = (round: number, role: 'note' | 'question' | 'summary', text: string): Item => ({ kind: 'ai', round, role, text })
const end = (round: number, ok: boolean, reason = ''): Item => ({ kind: 'end', round, ok, reason })

const sessOf = (o: Partial<PrepareSess> = {}): PrepareSess => ({
  sid: SID, path: PATH, pj: 'pa', epoch: 0, state: 'ready', round: 1, phase: null, reason: '', lastRound: null, result: null,
  question: false, serverRev: 1, rev: 1, items: [], pending: null, ...o,
})
const seedSess = (o: Partial<PrepareSess> = {}) => {
  const cur = sessOf({ epoch: dataFigureEpoch(), ...o })
  usePrepareStore.setState({ probed: { pj: 'pa', ok: true }, sessions: { [prepareKey(PATH, 'pa')]: cur } })
}

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const qa = (s: string) => [...document.querySelectorAll<HTMLElement>(s)]
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
  await flush()
}
const seedDraft = () =>
  useDataFigureStore.setState({ selected: { path: PATH, sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', bindingCaptured: true, understandingChoice: key() })

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  for (const m of [propose, avail, start, cancel, cont, transcript]) m.mockReset()
  propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [], defaults: [], mixed_cells: [] } as never)
  avail.mockResolvedValue(true)
  transcript.mockResolvedValue({ rev: 1, items: [] })
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  useAiStore.setState({ caps: { data_feedback_available: true } as never })
  useDiagSendStore.setState({ capability: { enabled: true } as never, open: false, dataContext: null })
  seedDraft()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  vi.useRealTimers()
})

const links = () => qa('[data-prepare-round] [data-studio-feedback]')
const FAILED = [user(1, 'a'), end(1, false, 'quota')]

describe('整理失败 / 取消的最新一轮：标题行最右有「反馈绘图问题」', () => {
  it.each([
    ['failed', FAILED],
    ['cancelled', [user(1, 'a'), end(1, false, 'cancelled')]],
  ] as const)('%s：入口在最新一轮的块里、不在折叠按钮里；点击交出 { prepared: 会话号 }', async (state, items) => {
    seedSess({ state, reason: state === 'failed' ? 'quota' : 'cancelled', items: [...items] })
    await mount()
    expect(links()).toHaveLength(1)
    const link = links()[0]
    expect(link.textContent).toBe('反馈绘图问题')
    expect(link.closest('[data-task-toggle]')).toBeNull() // 按钮里不再放按钮
    expect(link.closest('[data-prepare-round="1"]')).not.toBeNull()
    expect(link.className).toContain('whitespace-nowrap') // 不换行
    await act(async () => link.click())
    const s = useDiagSendStore.getState()
    expect(s.open).toBe(true)
    expect(s.dataContext).toEqual({ pj: 'pa', ctx: { prepared: SID } })
  })

  it('只在最新一轮：前面失败过、最新一轮也失败时只有一个入口', async () => {
    seedSess({ state: 'failed', round: 2, reason: 'quota', items: [user(1, 'a'), end(1, false, 'network'), user(2, 'b'), end(2, false, 'quota')] })
    await mount()
    expect(links()).toHaveLength(1)
    expect(links()[0].closest('[data-prepare-round="2"]')).not.toBeNull()
  })

  it.each([
    ['整理还在跑', { state: 'running', phase: 'reading', items: [user(1, 'a')] }],
    ['整理好了', { state: 'ready', items: [user(1, 'a'), end(1, true)] }],
    ['在等回复', { state: 'asking', question: true, items: [user(1, 'a'), end(1, false, 'asked')] }],
    ['后来某一轮没成、会话仍是整理好的（走原有登记路径）', { state: 'ready', round: 2, lastRound: { ok: false, reason: 'network' }, items: [user(1, 'a'), end(1, true), user(2, 'b'), end(2, false, 'network')] }],
  ] as const)('%s：不出现', async (_n, o) => {
    seedSess({ ...(o as Partial<PrepareSess>) })
    await mount()
    expect(links()).toHaveLength(0)
  })

  it('后端开关关着（能力字段为假）或发送入口被关掉：不出现', async () => {
    useAiStore.setState({ caps: { data_feedback_available: false } as never })
    seedSess({ state: 'failed', reason: 'quota', items: FAILED })
    await mount()
    expect(links()).toHaveLength(0)
    await act(async () => useAiStore.setState({ caps: { data_feedback_available: true } as never }))
    expect(links()).toHaveLength(1)
    await act(async () => useDiagSendStore.setState({ capability: null }))
    expect(links()).toHaveLength(0)
  })
})
