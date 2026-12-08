/**
 * 助手面板里的「从数据出图」（ADR 0236 第 3b 期）：入口、一段小对话、交接给数据页。界面只翻译后端的 `state` / `items` / `handoff`。
 *
 * - 入口跟随 `caps.data_figure_enabled`，且此刻有能用的 AI（`/api/ai/data-chat/availability`）；不可用 = 整个不渲染（旧的 `taf_enabled` 不再管它）；
 * - 说一句话 → `start`；轮询到 `handoff` → 卡片写出表与列，「在数据页打开」把表和 `x` / `y` / `group` 交给 `dataFigureStore.openFromAssistant`；
 * - AI 的问题带选项：点选项就是回答（`reply`）；失败按闭集码出一句话；订阅登录时隐私说明换成订阅那一句。
 *
 * 选择器一律认 `data-*`。store 上的动作用 `setState` 注入 `vi.fn`（L-086）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { aiDataChatAvailability, aiDataChatGet, aiDataChatReply, aiDataChatStart, type AiDataChat } from '@/lib/api'
import { t } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { setCurrentProjectId } from '@/lib/session'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { useAiStore } from '@/store/aiStore'
import { DATA_CHAT_POLL_MS, useDataChatStore } from '@/store/dataChatStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataChatAvailability: vi.fn(),
  aiDataChatStart: vi.fn(),
  aiDataChatGet: vi.fn(),
  aiDataChatReply: vi.fn(),
  aiDataChatCancel: vi.fn(),
  fetchAiHistory: vi.fn(async () => ({ sessions: [], total: 0 })),
}))

const draftBackend = createDraftBackend()
globalThis.fetch = (async (url: unknown, init?: RequestInit) =>
  draftBackend.handle(String(url), init) ?? new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const ai = (k: string, v?: Record<string, unknown>) => t(k, { ns: 'ai', ...(v ?? {}) })
const availability = vi.mocked(aiDataChatAvailability)
const start = vi.mocked(aiDataChatStart)
const get = vi.mocked(aiDataChatGet)
const reply = vi.mocked(aiDataChatReply)

const session = (over: Partial<AiDataChat>): AiDataChat => ({
  id: 'abcdef123456',
  state: 'running',
  reason: null,
  connection: 'key',
  rounds: 1,
  max_rounds: 6,
  rev: 1,
  items: [{ kind: 'user', text: '比较各组' }],
  handoff: null,
  ...over,
})
const HANDOFF = session({
  state: 'handoff',
  items: [
    { kind: 'user', text: '比较各组' },
    { kind: 'handoff', file: { path: 'data/b.csv', sheet: null }, picks: { y: 'value_mV', group: 'group', x: 'none' } },
  ],
  handoff: { file: { path: 'data/b.csv', sheet: null }, picks: { y: 'value_mV', group: 'group', x: 'none' }, candidates: 3, recommended: 'box_points' },
})

let root: Root
let host: HTMLDivElement

async function mount(enabled: boolean) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_data_chat')
  useSelectionStore.setState({ ids: [] } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({ sessions: [], caps: capsOf([agentCaps()], { data_figure_enabled: enabled }), agent: 'codex' } as never)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <AssistantPanel />
      </TooltipProvider>,
    )
  })
  await flush()
}

const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const flush = async () => {
  for (let i = 0; i < 10; i++) await act(async () => Promise.resolve())
}
const type = async (v: string) => {
  const el = q<HTMLTextAreaElement>('[data-ai-data-chat-input]')!
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(el, v)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const openEntry = async () => {
  await act(async () => q('[data-ai-data-figure-open]')!.click())
  await flush()
}

beforeEach(() => {
  localStorage.clear()
  setCurrentProjectId('pa')
  document.body.innerHTML = ''
  useDataChatStore.setState({ availability: null, session: null, pj: null, sending: false, error: null })
  availability.mockReset()
  availability.mockResolvedValue({ available: true, connection: 'key', reason: null })
  start.mockReset()
  get.mockReset()
  reply.mockReset()
})

afterEach(async () => {
  vi.useRealTimers()
  await act(async () => root?.unmount())
})

describe('入口', () => {
  it('data_figure_enabled 关着：没有按钮，也不探测', async () => {
    await mount(false)
    expect(q('[data-ai-data-figure-open]')).toBeNull()
    expect(availability).not.toHaveBeenCalled()
  })

  it('开着但此刻没有能用的 AI（含数据页选了「不用 AI」）：没有按钮', async () => {
    availability.mockResolvedValue({ available: false, connection: null, reason: 'no_connection' })
    await mount(true)
    expect(availability).toHaveBeenCalled()
    expect(q('[data-ai-data-figure-open]')).toBeNull()
  })

  it('可用：有按钮，点开是对话框，不是旧的选文件表单', async () => {
    await mount(true)
    await openEntry()
    expect(q('[data-ai-data-chat]')).not.toBeNull()
    expect(q('[data-ai-data-figure-form]')).toBeNull()
    expect(q('[data-ai-data-chat-privacy]')!.textContent).toBe(ai('dataChat.privacy'))
  })
})

describe('对话与交接', () => {
  it('说一句话 → 轮询到交接 → 卡片写出表和列；「在数据页打开」只交表与 x / y / group', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const openFromAssistant = vi.fn()
    useDataFigureStore.setState({ openFromAssistant } as never)
    start.mockResolvedValue(session({}))
    get.mockResolvedValue(HANDOFF)
    await mount(true)
    await openEntry()
    await type('比较各组')
    await act(async () => q('[data-ai-data-chat-send]')!.click())
    await flush()
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ text: '比较各组' }), 'pa')
    expect(q('[data-ai-data-chat-note="running"]')).not.toBeNull()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DATA_CHAT_POLL_MS + 10)
    })
    await flush()
    const card = q('[data-ai-data-chat-item="handoff"]')!
    expect(card.textContent).toContain('data/b.csv')
    expect(card.textContent).toContain(ai('dataChat.role.y', { column: 'value_mV' }))
    expect(card.textContent).not.toContain(ai('dataChat.role.x', { column: 'none' }))
    await act(async () => q('[data-ai-data-chat-open]')!.click())
    expect(openFromAssistant).toHaveBeenCalledWith({ path: 'data/b.csv', sheet: null }, { y: 'value_mV', group: 'group', x: 'none' })
  })

  it('AI 的问题带选项：点选项就是回答', async () => {
    start.mockResolvedValue(
      session({ state: 'asking', items: [{ kind: 'user', text: '画一下' }, { kind: 'ai', text: '用哪个文件？', options: ['a.csv', 'b.csv'] }] }),
    )
    reply.mockResolvedValue(HANDOFF)
    await mount(true)
    await openEntry()
    await type('画一下')
    await act(async () => q('[data-ai-data-chat-send]')!.click())
    await flush()
    expect(q('[data-ai-data-chat-item="ai"]')!.textContent).toBe('用哪个文件？')
    const opts = host.querySelectorAll<HTMLButtonElement>('[data-ai-data-chat-option]')
    expect([...opts].map((b) => b.textContent)).toEqual(['a.csv', 'b.csv'])
    await act(async () => opts[1]!.click())
    await flush()
    expect(reply).toHaveBeenCalledWith('abcdef123456', expect.objectContaining({ text: 'b.csv' }), 'pa')
    expect(q('[data-ai-data-chat-item="handoff"]')).not.toBeNull()
  })

  it('失败按闭集码出一句话；订阅登录时隐私说明换成订阅那一句', async () => {
    start.mockResolvedValue(session({ state: 'failed', reason: 'quota', connection: 'cli' }))
    await mount(true)
    await openEntry()
    await type('比较各组')
    await act(async () => q('[data-ai-data-chat-send]')!.click())
    await flush()
    expect(q('[data-ai-data-chat-note="failed"]')!.textContent).toBe(ai('dataChat.reason.quota'))
    expect(q('[data-ai-data-chat-privacy]')!.textContent).toBe(ai('dataChat.privacyCli'))
  })
})

describe('旧的 v1 数据出图会话仍是对话里的一轮', () => {
  it('没选图时，数据出图的会话也显示在对话流里（不是空状态）', async () => {
    await mount(true)
    await act(async () =>
      useAiStore.setState({
        sessions: [
          {
            id: 'df-1', agent: 'tavotto', agentLabel: 'Tavotto', prompt: '画 y 随 x 的变化', script: '', project: 'pa',
            panelId: null, fileId: null, gid: null, scope: 'figure', target: 'data/a.csv', entries: [],
            status: 'running', changed: false, diff: '', startedAt: 1,
            task: { task_type: 'data_to_figure', outcome: null },
          },
        ],
      } as never),
    )
    expect(q('[data-ai-transcript]')).not.toBeNull()
    expect(q('[data-ai-user]')!.textContent).toContain('画 y 随 x 的变化')
    expect(q('[data-ai-send="send"]')).not.toBeNull()
  })
})
