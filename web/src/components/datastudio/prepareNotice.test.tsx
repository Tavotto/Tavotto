/**
 * 「让 AI 整理数据」隐私说明（`PrivacyNote`）：默认收起，点入口才展开（ADR 0215 修订 2026-12-23）；按连接种类选句。接口全 mock，不用计时断言。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataPrepareAvailable, aiDataPrepareGet, aiDataPrepareStart, aiDataPrepareTranscript, type AiDataUnderstandingChoice, type AiPrepareSession } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore } from '@/store/dataPrepareStore'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))

const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const poll = vi.mocked(aiDataPrepareGet)
const transcript = vi.mocked(aiDataPrepareTranscript)
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const running = (): AiPrepareSession => ({ sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET })
const choice: AiDataUnderstandingChoice = { state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] }

let root: Root
let host: HTMLDivElement
/** 单例控件：必须恰好一个（多渲染出一份时用例应当红，而不是悄悄取第一个） */
const one = <T extends Element = HTMLElement>(s: string): T => {
  const all = document.querySelectorAll<T>(s)
  expect(all.length).toBe(1)
  return all[0]
}
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
// 入口是一颗按钮（aria-expanded 表示浮层开没开），原文在浮层里（Portal 挂在 body 下，开着才在）
const details = () => {
  const b = one<HTMLButtonElement>('[data-prepare-privacy]')
  return {
    get open() { return b.getAttribute('aria-expanded') === 'true' },
    get textContent() { return one('[data-prepare-privacy-text]').textContent ?? '' },
  }
}
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
  await flush()
}
const seed = () =>
  useDataFigureStore.setState({ selected: { path: 'data/film.txt', sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', bindingCaptured: true, understandingChoice: choice })
const unmount = async () => {
  await act(async () => root.unmount())
  host.remove()
}
const sendOnce = async () => {
  await act(async () => { one<HTMLTextAreaElement>('[data-prepare-input]').form!.requestSubmit() })
  await flush()
}
// 模拟用户点入口开 / 收浮层（状态已一致就不点）
const toggle = async (open: boolean) => {
  if (details().open === open) return
  await act(async () => { one<HTMLButtonElement>('[data-prepare-privacy]').click() })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  for (const m of [avail, start, poll, transcript]) m.mockReset()
  transcript.mockResolvedValue({ rev: 0, items: [] })
  avail.mockResolvedValue(true)
  start.mockResolvedValue(running())
  poll.mockResolvedValue(running())
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})
afterEach(async () => {
  vi.restoreAllMocks()
  usePrepareStore.getState().clear()
  useDataFigureStore.getState().clear()
  document.body.innerHTML = ''
  vi.useRealTimers()
})

describe('隐私说明默认收起', () => {
  it('第一次看到整理输入框、发送之后都是收起的；入口一直在，点了才展开', async () => {
    seed()
    await mount()
    expect(details().open).toBe(false)
    expect(document.querySelector('[data-prepare-privacy-text]')).toBeNull()
    await sendOnce()
    expect(start).toHaveBeenCalledTimes(1)
    expect(details().open).toBe(false)
    await toggle(true)
    expect(details().textContent).not.toBe('')
    await toggle(false)
    expect(details().open).toBe(false)
    await unmount()
  })
})

describe('隐私说明按连接种类选句（后端给种类，前端不猜）', () => {
  const ORIGINAL = '你写的要求、这份文件（路径、大小和内容），以及 AI 写的脚本和运行结果，会发给你连接的 AI。'
  const HOSTED = '你写的要求、这份文件（路径、大小和内容），以及 AI 写的脚本和运行结果，会经 Tavotto Agent 的转发服务发给模型服务商；转发服务不保存这些内容。'
  const text = async (c: AiDataUnderstandingChoice) => {
    seed()
    useDataFigureStore.setState({ understandingChoice: c })
    await mount()
    await toggle(true)
    const t = details().textContent
    await unmount()
    return t
  }
  it('内置 AI：新句、不含原句', async () => {
    const t = await text({ ...choice, connection: 'tavotto-agent', options: [], prepare_connection: true, prepare_connection_kind: 'hosted' })
    expect(t).toContain(HOSTED)
    expect(t).not.toContain(ORIGINAL)
  })
  it('订阅登录：换成订阅那一句（待批草稿）、不含原句', async () => {
    const t = await text({ ...choice, connection: 'sub:codex', prepare_connection: true, prepare_connection_kind: 'cli' })
    expect(t).toContain('通过你已登录的订阅账号发给对应的模型服务商')
    expect(t).not.toContain(ORIGINAL)
    expect(t).not.toContain(HOSTED)
  })
  it('自己的 Key：原句（一字不改）；旧后端没有字段：也是原句', async () => {
    expect(await text({ ...choice, prepare_connection: true, prepare_connection_kind: 'key' })).toContain(ORIGINAL)
    const old = await text(choice)
    expect(old).toContain(ORIGINAL)
    expect(old).not.toContain(HOSTED)
  })
})
