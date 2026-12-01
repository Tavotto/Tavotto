/**
 * 请求在途 / 整理进行中的两处边界（Codex #2467 P1 / P2）：
 *  - 发送请求在途时输入框里新打的字、或切到别的文件后打的字，请求成功回来也不能被清掉；发出去的那段没被改过才照常清空；
 *  - 整理新一轮进行中改列角色触发 propose，后端对在跑的会话回 `prepare_not_ready`：这只是「此刻还没好」，不是整理好的表没了——
 *    保留 `prepared`、会话和对话，这一轮结束后按新结果重新出备选；`prepare_not_found` 等才是「丢了」。
 * 接口全 mock，用可控的 Promise 卡住请求；不推进计时器。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import {
  ApiError,
  aiDataFigurePropose,
  aiDataPrepareAvailable,
  aiDataPrepareStart,
  aiDataPrepareTranscript,
  type AiDataProposeResponse,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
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
const transcript = vi.mocked(aiDataPrepareTranscript)

const A = 'data/a.txt'
const B = 'data/b.txt'
const SID = 'aaaaaaaaaaaa'
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const server = (o: Partial<AiPrepareSession> = {}): AiPrepareSession => ({
  sid: SID, state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET, question: false, transcript_rev: 0, ...o,
})
const key = (): AiDataUnderstandingChoice => ({ state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] })
const candidates = (): AiDataProposeResponse =>
  ({
    kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: [{ id: 'c0', title_code: 'line_points', why_code: 'line_points', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/c0', thumbnail_status: 'pending' as const }],
    roles: { x: 'step', y: ['mean_z'], group: null, facet: null, unit: null, options: { x: ['step'], y: ['mean_z'], group: [] } },
    prepared: { tier: 'B', session: SID, rows_read: 192, rows_written: 12, rows_dropped: 0 },
  }) as unknown as AiDataProposeResponse
const sessOf = (o: Partial<PrepareSess> = {}): PrepareSess => ({
  sid: SID, path: A, pj: 'pa', epoch: dataFigureEpoch(), state: 'ready', round: 1, phase: null, reason: '', lastRound: null, result: null,
  question: false, serverRev: 0, rev: 0, items: [], pending: null, ...o,
})
const putSess = (o: Partial<PrepareSess> = {}) => usePrepareStore.setState({ probed: { pj: 'pa', ok: true }, sessions: { [prepareKey(A, 'pa')]: sessOf(o) } })

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
  await flush()
}
const type = async (text: string) => {
  const el = q<HTMLTextAreaElement>('[data-prepare-input]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, text)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const submitNoWait = async () => { await act(async () => { q<HTMLTextAreaElement>('[data-prepare-input]')!.form!.requestSubmit() }) }
const value = () => q<HTMLTextAreaElement>('[data-prepare-input]')!.value
const gate = () => {
  let release!: (s: AiPrepareSession) => void
  const p = new Promise<AiPrepareSession>((r) => { release = r })
  return { p, release }
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  for (const m of [propose, avail, start, transcript]) m.mockReset()
  avail.mockResolvedValue(true)
  transcript.mockResolvedValue({ rev: 0, items: [] })
  propose.mockResolvedValue(candidates())
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  useDataFigureStore.setState({ selected: { path: A, sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', bindingCaptured: true, understandingChoice: key() })
  usePrepareStore.setState({ probed: { pj: 'pa', ok: true } })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  vi.useRealTimers()
})

describe('发送在途时输入框里的字（P1）', () => {
  it('① 发出后又改了输入框：请求成功回来，新内容还在', async () => {
    const g = gate()
    start.mockReturnValue(g.p)
    await mount()
    await type('发出去的话')
    await submitNoWait()
    await type('等的时候又打的字')
    await act(async () => g.release(server({ state: 'ready', phase: null })))
    await flush()
    expect(start).toHaveBeenCalledTimes(1)
    expect(value()).toBe('等的时候又打的字')
  })
  it('② 发出后切到另一份文件并在那边输入：请求成功回来，那份文件的输入还在', async () => {
    const g = gate()
    start.mockReturnValue(g.p)
    await mount()
    await type('发出去的话')
    await submitNoWait()
    await act(async () => useDataFigureStore.setState({ selected: { path: B, sheet: null } }))
    await type('另一份文件里的字')
    await act(async () => g.release(server({ state: 'ready', phase: null })))
    await flush()
    expect(value()).toBe('另一份文件里的字')
  })
  it('③ 没有改过：成功后照常清空', async () => {
    const g = gate()
    start.mockReturnValue(g.p)
    await mount()
    await type('发出去的话')
    await submitNoWait()
    await act(async () => g.release(server({ state: 'ready', phase: null })))
    await flush()
    expect(value()).toBe('')
  })
})

describe('整理进行中触发 propose（P2）', () => {
  // 已整理好（第 1 轮）并出过备选，之后接着说的第 2 轮在跑
  const withPrepared = async () => {
    putSess({ state: 'ready', round: 1 })
    await mount()
    await flush()
    expect(useDataFigureStore.getState().prepared).toBe(SID)
    expect(propose).toHaveBeenCalledTimes(1)
  }
  it('④ prepare_not_ready：不是「丢了」——会话、prepared 都在，没有 preparedEnded', async () => {
    await withPrepared()
    await act(async () => putSess({ state: 'running', round: 2, phase: 'reading', pending: '再改' }))
    propose.mockRejectedValueOnce(new ApiError('prepare_not_ready', 409, { code: 'prepare_not_ready' }))
    await act(async () => useDataFigureStore.getState().setConfirm('purpose', 'trend'))
    await flush()
    const df = useDataFigureStore.getState()
    expect(df.prepared).toBe(SID)
    expect(df.preparedKey).toBe(`${SID}#1`)
    expect(df.preparedEnded).toBeNull()
    expect(usePrepareStore.getState().sessions[prepareKey(A, 'pa')]?.state).toBe('running')
  })
  it('⑤ 这一轮结束（回到 ready、轮次变了）：按新结果重新出备选', async () => {
    await withPrepared()
    await act(async () => putSess({ state: 'running', round: 2, phase: 'reading', pending: '再改' }))
    propose.mockRejectedValueOnce(new ApiError('prepare_not_ready', 409, { code: 'prepare_not_ready' }))
    await act(async () => useDataFigureStore.getState().setConfirm('purpose', 'trend'))
    await flush()
    expect(useDataFigureStore.getState().phase).toBe('failed')
    propose.mockResolvedValue(candidates())
    await act(async () => putSess({ state: 'ready', round: 2, lastRound: { ok: true, reason: '' } }))
    await flush()
    expect(propose.mock.calls.at(-1)![0].prepared).toBe(SID)
    expect(useDataFigureStore.getState().preparedKey).toBe(`${SID}#2`)
    expect(useDataFigureStore.getState().phase).toBe('ready')
  })
  it('⑥ prepare_not_found 仍走「丢了」：放下 prepared、发 preparedEnded、收掉会话', async () => {
    await withPrepared()
    propose.mockRejectedValueOnce(new ApiError('prepare_not_found', 404, { code: 'prepare_not_found' }))
    await act(async () => useDataFigureStore.getState().setConfirm('purpose', 'trend'))
    await flush()
    expect(useDataFigureStore.getState().prepared).toBeNull()
    expect(useDataFigureStore.getState().preparedEnded).toMatchObject({ sid: SID, why: 'lost' })
    expect(usePrepareStore.getState().sessions).toEqual({})
  })
})
