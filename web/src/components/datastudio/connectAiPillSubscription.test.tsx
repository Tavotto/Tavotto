/**
 * 「连接 AI」胶囊遇到「已经连了订阅、只是自动不会用它」（后端 `none`，`options` 里有 `kind: 'subscription'`）：
 * 胶囊换成一键选用它（「用 Claude 分析数据」），点它写入 `mode: connection` + 那个订阅的 id，不打开「连接 AI」；
 * 没有订阅可选时仍是「连接 AI」并打开连接窗口；写入失败也退回打开连接窗口（12-07 beta 上手反馈：连了 Claude 仍提示连接、走不通）。
 * 胶囊是反色（`bg-ink text-surface`，与主按钮同一对 token）。接口全 mock。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataChoiceGet, aiDataChoiceSet, aiDataFilesAll, type AiCapabilities, type AiDataUnderstandingChoice } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useAiStore } from '@/store/aiStore'
import { useConnectAiStore } from '@/store/connectAiStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useProjectStore } from '@/store/projectStore'
import { DataDrawer } from './DataDrawer'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataChoiceGet: vi.fn(),
  aiDataChoiceSet: vi.fn(),
  fetchAiCapabilities: vi.fn(() => new Promise(() => {})),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const files = vi.mocked(aiDataFilesAll)
const set = vi.mocked(aiDataChoiceSet)
vi.mocked(aiDataChoiceGet)
let root: Root
let host: HTMLDivElement
const caps = { agents: [], vendors: [], connections: [] } as unknown as AiCapabilities
const settle = async () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
const claude = { id: 'sub:claude', label: 'Claude', logo: 'claude', vendor: 'anthropic', kind: 'subscription' as const, model: 'm' }
const choice = (o: Partial<AiDataUnderstandingChoice>): AiDataUnderstandingChoice => ({ state: 'none', mode: 'auto', connection: null, options: [], ...o })
const pills = () => document.querySelectorAll<HTMLButtonElement>('[data-data-connect]')
const dialogOpen = () => !!useConnectAiStore.getState().open

const start = async (understanding: AiDataUnderstandingChoice) => {
  files.mockImplementation(async () => ({ files: [{ path: 'a.csv', size: 12 }], truncated: false, understanding }))
  useAiStore.setState({ caps })
  await act(async () => { root.render(<TooltipProvider><DataDrawer /></TooltipProvider>) })
  await settle()
}
beforeEach(() => {
  vi.useFakeTimers()
  files.mockReset()
  set.mockReset()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  useConnectAiStore.setState({ open: false })
  useProjectStore.setState({ project: { open: true, name: 'proj', writable: true } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  useDataFigureStore.getState().clear()
  useAiStore.setState({ caps: null })
  vi.useRealTimers()
})

describe('「连接 AI」胶囊：已连订阅时一键选用', () => {
  it('none + 有订阅可选：胶囊是「用 Claude 分析数据」、反色；点它写入指定连接，不开连接窗口；写成 on 后胶囊消失', async () => {
    await start(choice({ options: [claude] }))
    expect(pills()).toHaveLength(1)
    const p = pills()[0]!
    expect(p.dataset.dataConnect).toBe('use')
    expect(p.textContent).toContain('Claude')
    expect(p.className).toContain('bg-ink')
    expect(p.className).toContain('text-surface')
    set.mockResolvedValue({ understanding: choice({ state: 'on', mode: 'connection', connection: 'sub:claude', chosen: 'sub:claude', options: [claude] }) })
    await act(async () => p.click())
    await settle()
    expect(set).toHaveBeenCalledTimes(1)
    expect(set.mock.calls[0]![0]).toEqual({ mode: 'connection', connection: 'sub:claude' })
    expect(dialogOpen()).toBe(false)
    expect(pills()).toHaveLength(0)
  })

  it('none + 没有订阅可选：仍是「连接 AI」，点它开连接窗口、不写选择', async () => {
    await start(choice({ options: [] }))
    expect(pills()).toHaveLength(1)
    expect(pills()[0]!.dataset.dataConnect).toBe('connect')
    await act(async () => pills()[0]!.click())
    await settle()
    expect(set).not.toHaveBeenCalled()
    expect(dialogOpen()).toBe(true)
  })

  it('写入失败：退回打开连接窗口，不卡住', async () => {
    await start(choice({ options: [claude] }))
    set.mockRejectedValue(new Error('400'))
    await act(async () => pills()[0]!.click())
    await settle()
    expect(dialogOpen()).toBe(true)
  })
})
