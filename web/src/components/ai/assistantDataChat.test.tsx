/**
 * 助手面板里的「从数据出图」（ADR 0236 第 3b 期，入口并进输入框）：没有单独的按钮，也没有第二个输入框。
 *
 * - 没有目标（没选图、不是整张画布）而从数据出图可用：输入框可用，说的话直接进从数据出图；空态多一句提示；
 * - 选着图时：只有点名了项目里的数据文件（`@路径` 或带扩展名的文件名）才走从数据出图，其余照旧改这张图；
 * - `@` 弹出数据文件列表：上下键移动、回车选中写进输入框、Esc 收起；
 * - 对话在对话流里：交接卡片「在数据页打开」把表和 `x` / `y` / `group` 交给 `dataFigureStore.openFromAssistant`；AI 的选项点了就是回答；
 *   失败按闭集码出一句话；订阅登录时隐私说明换成订阅那一句。
 *
 * 选择器一律认 `data-*`。store 上的动作用 `setState` 注入 `vi.fn`（L-086）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { aiDataChatAvailability, aiDataChatGet, aiDataChatReply, aiDataChatStart, aiDataFilesAll, type AiDataChat } from '@/lib/api'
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
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataChatAvailability: vi.fn(),
  aiDataChatStart: vi.fn(),
  aiDataChatGet: vi.fn(),
  aiDataChatReply: vi.fn(),
  aiDataChatCancel: vi.fn(),
  aiDataFilesAll: vi.fn(),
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
const filesAll = vi.mocked(aiDataFilesAll)
const editStart = vi.fn(async () => {})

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
const panelObj = (): PanelObject =>
  ({
    id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75,
    name: 'Fig1', script: '/tmp/figs/fig1.py', overrides: [],
  }) as unknown as PanelObject

let root: Root
let host: HTMLDivElement

const textObj = () => ({ id: 't1', type: 'text', x: 10, y: 80, w: 20, h: 6, text: 'A', sizePt: 8 }) as unknown as PanelObject

async function mount(enabled: boolean, opts: { panel?: boolean; vector?: boolean } = {}) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_data_chat')
  const objects = [...(opts.panel ? [panelObj()] : []), ...(opts.vector ? [textObj()] : [])]
  if (objects.length) useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects } }) as never)
  useSelectionStore.setState({ ids: opts.panel ? ['p1'] : opts.vector ? ['t1'] : [] } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({
    sessions: [],
    caps: capsOf([agentCaps()], { data_figure_enabled: enabled, ...(opts.vector ? { change_plan_enabled: true } : {}) }),
    agent: 'codex',
    start: editStart,
  } as never)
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
const input = () => q<HTMLTextAreaElement>('[data-ai-input]')!
const type = async (v: string) => {
  const el = input()
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    el.focus()
    setter.call(el, v)
    el.setSelectionRange(v.length, v.length)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await flush()
}
const key = async (k: string, init: KeyboardEventInit = {}) => {
  await act(async () => {
    input().dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...init }))
  })
  await flush()
}
const send = () => key('Enter', { metaKey: true })

beforeEach(() => {
  localStorage.clear()
  setCurrentProjectId('pa')
  document.body.innerHTML = ''
  useDataChatStore.setState({ availability: null, session: null, pj: null, sending: false, error: null })
  useDataFigureStore.getState().clear()
  availability.mockReset()
  availability.mockResolvedValue({ available: true, connection: 'key', reason: null })
  filesAll.mockReset()
  filesAll.mockResolvedValue({ files: [{ path: 'data/growth.csv', size: 10 }, { path: 'data/patch_clamp.csv', size: 20 }], truncated: false } as never)
  start.mockReset()
  get.mockReset()
  reply.mockReset()
  editStart.mockClear()
})

afterEach(async () => {
  vi.useRealTimers()
  await act(async () => root?.unmount())
})

describe('入口：没有单独的按钮，就在输入框里', () => {
  it('任何状态下都没有「从数据出图」按钮，也没有第二个输入框', async () => {
    await mount(true)
    expect(q('[data-ai-data-figure-open]')).toBeNull()
    expect(host.querySelectorAll('textarea')).toHaveLength(1)
  })

  it('开关关着：没选图时输入框照旧灰掉，也不探测', async () => {
    await mount(false)
    expect(input().disabled).toBe(true)
    expect(availability).not.toHaveBeenCalled()
  })

  it('开着但此刻没有能用的 AI：没选图时输入框照旧灰掉', async () => {
    availability.mockResolvedValue({ available: false, connection: null, reason: 'no_connection' })
    await mount(true)
    expect(availability).toHaveBeenCalled()
    expect(input().disabled).toBe(true)
  })

  it('没选图且可用：输入框可用、占位说明可以 @，空态多一句提示', async () => {
    await mount(true)
    expect(input().disabled).toBe(false)
    expect(input().placeholder).toBe(ai('dataChat.placeholder'))
    expect(host.textContent).toContain(ai('dataChat.emptyHint'))
  })
})

describe('没选图时说的话：进从数据出图', () => {
  it('说一句 → 对话流里出现这一段 → 轮询到交接 → 「在数据页打开」只交表与 x / y / group', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const openFromAssistant = vi.fn()
    useDataFigureStore.setState({ openFromAssistant } as never)
    start.mockResolvedValue(session({}))
    get.mockResolvedValue(HANDOFF)
    await mount(true)
    await type('比较各组')
    await send()
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ text: '比较各组' }), 'pa')
    expect(input().value).toBe('')
    expect(q('[data-ai-transcript] [data-ai-data-chat]')).not.toBeNull()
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
    // 「结束」：这一段从对话流里收起，回到空态
    await act(async () => q('[data-ai-data-chat-new]')!.click())
    expect(q('[data-ai-data-chat]')).toBeNull()
  })

  it('AI 的问题带选项：点选项就是回答', async () => {
    start.mockResolvedValue(session({ state: 'asking', items: [{ kind: 'user', text: '画一下' }, { kind: 'ai', text: '用哪个文件？', options: ['a.csv', 'b.csv'] }] }))
    reply.mockResolvedValue(HANDOFF)
    await mount(true)
    await type('画一下')
    await send()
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
    await type('比较各组')
    await send()
    expect(q('[data-ai-data-chat-note="failed"]')!.textContent).toBe(ai('dataChat.reason.quota'))
    expect(q('[data-ai-data-chat-privacy]')!.textContent).toBe(ai('dataChat.privacyCli'))
  })
})

describe('@ 选数据文件', () => {
  it('打 @ 弹出项目里的数据文件，按已打的字筛；上下键移动、回车写进输入框；Esc 收起', async () => {
    await mount(true)
    await type('比较 @')
    expect(filesAll).toHaveBeenCalled()
    const opts = () => [...host.querySelectorAll('[data-ai-data-mention-option]')].map((o) => o.getAttribute('data-ai-data-mention-option'))
    expect(opts()).toEqual(['data/growth.csv', 'data/patch_clamp.csv'])
    expect(input().getAttribute('aria-controls')).toBe('ai-data-mention-list')
    await type('比较 @pa')
    expect(opts()).toEqual(['data/patch_clamp.csv'])
    await type('比较 @')
    await key('ArrowDown')
    expect(input().getAttribute('aria-activedescendant')).toBe('ai-data-mention-1')
    await key('Enter')
    expect(input().value).toBe('比较 @data/patch_clamp.csv ')
    expect(q('[data-ai-data-mention]')).toBeNull()
    expect(start).not.toHaveBeenCalled() // 回车是选文件，不是发送
    await type('看 @gr')
    await key('Escape')
    expect(q('[data-ai-data-mention]')).toBeNull()
    expect(input().value).toBe('看 @gr')
  })
})

describe('选着图时：只有点名数据文件才走从数据出图', () => {
  it('没有改图用的 AI 时：输入框仍可用（能 @ 数据文件），普通改图指令发不出去', async () => {
    await mount(true, { panel: true })
    await act(async () => useAiStore.setState({ caps: capsOf([], { data_figure_enabled: true }) } as never))
    await flush()
    expect(input().disabled).toBe(false)
    await type('把图例移到左上角')
    expect(q<HTMLButtonElement>('[data-ai-send]')!.disabled).toBe(true)
    await type('用 patch_clamp.csv 比较三组')
    expect(q<HTMLButtonElement>('[data-ai-send]')!.disabled).toBe(false)
  })

  it('普通改图指令照旧改这张图', async () => {
    await mount(true, { panel: true })
    await type('把图例移到左上角')
    await send()
    expect(start).not.toHaveBeenCalled()
    expect(editStart).toHaveBeenCalled()
  })

  it('@ 了数据文件 → 进从数据出图，不改这张图', async () => {
    start.mockResolvedValue(session({}))
    await mount(true, { panel: true })
    await type('@')
    await type('用 @data/patch_clamp.csv 比较三组')
    await send()
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ text: '用 @data/patch_clamp.csv 比较三组' }), 'pa')
    expect(editStart).not.toHaveBeenCalled()
    expect(q('[data-ai-data-chat]')).not.toBeNull()
  })
})

describe('有目标时的两条边', () => {
  it('AI 问了个不带选项的问题：选着图时打的回答回到这一段，不当成改图指令', async () => {
    start.mockResolvedValue(session({ state: 'asking', items: [{ kind: 'user', text: '用 patch_clamp.csv 画' }, { kind: 'ai', text: '想比较哪几组？', options: [] }] }))
    reply.mockResolvedValue(HANDOFF)
    await mount(true, { panel: true })
    await type('用 patch_clamp.csv 画')
    await send()
    expect(input().placeholder).toBe(ai('dataChat.answerPlaceholder'))
    await type('三组都要')
    await send()
    expect(reply).toHaveBeenCalledWith('abcdef123456', expect.objectContaining({ text: '三组都要' }), 'pa')
    expect(editStart).not.toHaveBeenCalled()
  })

  it('选着矢量对象时 @ 了数据文件：对话这一段照样出现在对话流里（不被矢量空态盖住）', async () => {
    start.mockResolvedValue(session({}))
    await mount(true, { vector: true })
    expect(q('[data-ai-empty="vector"]')).not.toBeNull()
    await type('@')
    await type('用 @data/growth.csv 看趋势')
    await send()
    expect(start).toHaveBeenCalled()
    expect(q('[data-ai-empty="vector"]')).toBeNull()
    expect(q('[data-ai-data-chat]')).not.toBeNull()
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
  })
})
