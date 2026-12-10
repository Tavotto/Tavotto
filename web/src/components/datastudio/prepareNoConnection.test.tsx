/**
 * 没有可用的整理连接时，右栏和数据对话的输入框照常显示（用户 12-07：不管点什么数据文件，都可以和 Agent 交流来进一步分析）：
 * 可聚焦、可打字；发送 / Enter 不外发任何内容，改为打开「连接 AI」，输入的字保留。子开关「让 AI 整理数据」关着时不显示。接口全 mock。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataPrepareAvailable, aiDataPrepareStart, type AiDataUnderstandingChoice } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore } from '@/store/dataPrepareStore'
import { PrepareThread } from './PrepareThread'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareTranscript: vi.fn(async () => ({ rev: 0, items: [] })),
}))
const connect = vi.hoisted(() => vi.fn())
vi.mock('@/store/connectAiStore', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/store/connectAiStore')>()), requestConnectAi: connect }))

const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const none: AiDataUnderstandingChoice = { state: 'none', mode: 'auto', connection: null, options: [], prepare: true, prepare_connection: false }

let root: Root
let host: HTMLDivElement
const input = () => document.querySelector<HTMLTextAreaElement>('[data-prepare-input]')
const mount = async (choice: AiDataUnderstandingChoice, path = 'data/a.csv') => {
  useDataFigureStore.setState({ selected: { path, sheet: null }, group: null, understandingChoice: choice })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><PrepareThread /></TooltipProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
}
const type = async (v: string) => {
  const el = input()!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, v)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  connect.mockReset()
  start.mockReset()
  avail.mockReset()
  avail.mockResolvedValue(false) // 没有可用连接：探测说不可用
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  usePrepareStore.getState().clear()
  useDataFigureStore.getState().clear()
})

describe('没有可用连接', () => {
  it('输入框显示、可打字', async () => {
    await mount(none)
    expect(input()).not.toBeNull()
    expect(input()!.disabled).toBe(false)
    await type('帮我算一下 Ra')
    expect(input()!.value).toBe('帮我算一下 Ra')
  })

  it('点发送：打开「连接 AI」，不调用整理接口，文字保留', async () => {
    await mount(none)
    await type('帮我算一下 Ra')
    await act(async () => document.querySelector<HTMLFormElement>('[data-prepare-form]')!.requestSubmit())
    expect(connect).toHaveBeenCalledTimes(1)
    expect(start).not.toHaveBeenCalled()
    expect(input()!.value).toBe('帮我算一下 Ra')
  })

  it('按 Enter 同样', async () => {
    await mount(none)
    await type('x')
    await act(async () => { input()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })) })
    expect(connect).toHaveBeenCalledTimes(1)
    expect(start).not.toHaveBeenCalled()
  })

  it('子开关关着：不显示', async () => {
    await mount({ ...none, prepare: false })
    expect(input()).toBeNull()
  })
})

describe('有可用连接', () => {
  it('照常发送整理要求，不打开连接', async () => {
    avail.mockResolvedValue(true)
    start.mockResolvedValue({ sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: { turns: [1, 32], tokens: [0, 1], seconds: [1, 900], checks: [0, 3] } } as never)
    await mount({ ...none, state: 'on', connection: 'k', prepare_connection: true, options: [{ id: 'k', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] })
    await type('hello')
    await act(async () => document.querySelector<HTMLFormElement>('[data-prepare-form]')!.requestSubmit())
    expect(start).toHaveBeenCalledTimes(1)
    expect(connect).not.toHaveBeenCalled()
  })
})

describe('关联的外部数据文件夹里的文件', () => {
  it('和项目里的文件一样：显示整理输入框，发送就发起整理（请求里带 @data/ 路径，不带任何绝对路径）', async () => {
    avail.mockResolvedValue(true)
    start.mockResolvedValue({ sid: 'bbbbbbbbbbbb', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: { turns: [1, 32], tokens: [0, 1], seconds: [1, 900], checks: [0, 3] } } as never)
    await mount({ ...none, state: 'on', connection: 'k', prepare_connection: true, options: [{ id: 'k', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] }, '@data/run1.log')
    expect(input()).not.toBeNull()
    expect(document.querySelector('[data-prepare-linked-note]')).toBeNull()
    await type('hello')
    await act(async () => document.querySelector<HTMLFormElement>('[data-prepare-form]')!.requestSubmit())
    expect(start).toHaveBeenCalledTimes(1)
    expect(start.mock.calls[0][0]).toMatchObject({ data: '@data/run1.log' })
    expect(connect).not.toHaveBeenCalled()
  })
})
