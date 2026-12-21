/**
 * AI 的提问是选择题（记录里 question 带 options）时：选项画成可点的按钮，点一下就是把那句话原样作为回复（走 continue）；
 * 只有最新一条、正在等回复的提问才可点；开放题不画选项。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import {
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
  // 整理好的会话会去出备选：这里不看备选，回一个「没有可画的」就行
  propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [], defaults: [], mixed_cells: [] } as never)
  avail.mockResolvedValue(true)
  transcript.mockResolvedValue({ rev: 1, items: [] })
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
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


const choicesQ = (): Item[] => [user(1, '问一下'), step(1, 'reading'), { kind: 'ai', round: 1, role: 'question', text: '按哪种方式统计？', options: ['按每一帧统计', '按每种原子统计', '两者都要'] }, end(1, false, 'asked')]
const choices = () => qa('[data-prepare-choice]')

describe('选择题', () => {
  it('有 options：渲染成一组按钮（带「可选回复」标签），占位换成「请选择一项，或输入回复」', async () => {
    seedSess({ state: 'asking', question: true, items: choicesQ() })
    await mount()
    expect(choices().map((b) => b.textContent)).toEqual(['按每一帧统计', '按每种原子统计', '两者都要'])
    expect(choices().every((b) => b.tagName === 'BUTTON' && b.getAttribute('type') === 'button')).toBe(true)
    const g = q('[data-prepare-choices]')!
    expect(g.getAttribute('role')).toBe('group')
    expect(g.getAttribute('aria-label')).toBe('可选回复')
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请选择一项，或输入回复')
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.disabled).toBe(false) // 仍可自己打字
  })
  it('点一个选项：走 continue，文本就是该选项，同一个会话；连点只发一次', async () => {
    seedSess({ state: 'asking', question: true, items: choicesQ() })
    cont.mockResolvedValue(server({ round: 2, transcript_rev: 2 }))
    await mount()
    await act(async () => {
      choices()[1]!.click()
      choices()[1]!.click()
    })
    await flush()
    expect(cont).toHaveBeenCalledTimes(1)
    expect(cont.mock.calls[0]![0]).toBe(SID)
    expect(cont.mock.calls[0]![1]).toMatchObject({ instruction: '按每种原子统计' })
    expect(start).not.toHaveBeenCalled()
  })
  it('没有 options（开放题）：不渲染选项，占位仍是「请输入回复」', async () => {
    seedSess({ state: 'asking', question: true, items: [user(1, 'a'), ai(1, 'question', '想看哪一帧？'), end(1, false, 'asked')] })
    await mount()
    expect(q('[data-prepare-choices]')).toBeNull()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请输入回复')
  })
  it('已经回复过（这一轮已过去）的旧提问不再有选项；进行中不可点', async () => {
    seedSess({ state: 'running', round: 2, phase: 'reading', question: false, items: [...choicesQ(), user(2, '按每一帧统计')] })
    await mount()
    expect(choices().length).toBe(0)
    expect(q('[data-prepare-round="1"] [data-prepare-ai="question"]')!.textContent).toBe('按哪种方式统计？')
  })
  it('出图中（与发送钮同一条禁用条件）：选项禁用，点了不发', async () => {
    seedSess({ state: 'asking', question: true, items: choicesQ() })
    await mount()
    await act(async () => useDataFigureStore.setState({ drawingId: 'x' }))
    expect(choices().every((b) => (b as HTMLButtonElement).disabled)).toBe(true)
    await act(async () => { choices()[0]!.click() })
    expect(cont).not.toHaveBeenCalled()
  })
})

const formQ = (): Item[] => [
  user(1, '问一下'),
  { kind: 'ai', round: 1, role: 'question', text: '先定两件事', fields: [{ label: '用哪组', options: ['第一组', '第二组'], initial: '第一组' }, { label: '误差', options: ['SD', 'SEM'], initial: 'SEM' }] },
  end(1, false, 'asked'),
]

describe('一次问几件事（ADR 0245 第三期：「先问清」表单）', () => {
  it('有 fields：画改图助手同一张表单，不画选项气泡；点「确定」把选好的值拼成一句走 continue', async () => {
    seedSess({ state: 'asking', question: true, items: formQ() })
    cont.mockResolvedValue(server({ round: 2, transcript_rev: 2 }))
    await mount()
    expect(q('[data-prepare-ask] [data-answer-ask]')).not.toBeNull()
    expect(qa('[data-prepare-ask] [data-answer-field]').length).toBe(2)
    expect(q('[data-prepare-choices]')).toBeNull()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.disabled).toBe(false) // 仍可自己打字
    await act(async () => {
      q<HTMLButtonElement>('[data-prepare-ask] [data-answer-submit]')!.click()
    })
    await flush()
    expect(cont).toHaveBeenCalledTimes(1)
    expect(cont.mock.calls[0]![1]).toMatchObject({ instruction: '用哪组：第一组；误差：SEM' })
  })
  it('出图中：表单只读，没有「确定」', async () => {
    seedSess({ state: 'asking', question: true, items: formQ() })
    await mount()
    await act(async () => useDataFigureStore.setState({ drawingId: 'x' }))
    expect(q('[data-prepare-ask] [data-answer-submit]')).toBeNull()
  })
  it('换到另一份整理会话（同一轮都在问表单）：表单状态跟着换，不带着上一份的作答', async () => {
    seedSess({ state: 'asking', question: true, items: formQ() })
    cont.mockResolvedValue(server({ round: 2, transcript_rev: 2 }))
    await mount()
    const three: Item[] = [
      user(1, '另一个文件'),
      { kind: 'ai', round: 1, role: 'question', text: '先定三件事', fields: [{ label: '单位', options: ['甲', '乙'], initial: '甲' }, { label: '布局', options: ['SEM', 'TEM'], initial: 'SEM' }, { label: '基准', options: ['零', '一'], initial: '零' }] },
      end(1, false, 'asked'),
    ]
    await act(async () => { seedSess({ sid: 'other-sid', state: 'asking', question: true, items: three }) })
    await flush()
    expect(qa('[data-prepare-ask] [data-answer-field]').length).toBe(3)
    await act(async () => { q<HTMLButtonElement>('[data-prepare-ask] [data-answer-submit]')!.click() })
    await flush()
    expect(cont.mock.calls[0]![1]).toMatchObject({ instruction: '单位：甲；布局：SEM；基准：零' })
  })
  it('已经回复过的旧提问不再画表单', async () => {
    seedSess({ state: 'running', round: 2, phase: 'reading', question: false, items: [...formQ(), user(2, '用哪组：第一组；误差：SEM')] })
    await mount()
    expect(q('[data-prepare-ask]')).toBeNull()
  })
})
