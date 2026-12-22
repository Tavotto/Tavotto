/**
 * 助手面板里的「从数据出图」（ADR 0236 第 3b 期，入口并进输入框）：没有单独的按钮，也没有第二个输入框。
 *
 * - 没有目标（没选图、不是整张画布）而从数据出图可用：输入框可用，说的话直接进从数据出图；空态多一句提示；
 * - 选着图时：`@` 了数据文件 = 从数据出图；没点名数据文件 = 改这张图；只写出文件名 / AI 在等回答时打的话 = 说不清，发出时问一次模型
 *   （`aiDataChatRoute`，判不成按规则 = 从数据出图）。没有去处控件：判的时候这句话像平常一样先出现在对话里；判完结果旁边一句很淡的
 *   「想改当前这张图？/ 想从数据出新图？」，点了就转过去（只留最近一次）；
 * - `@` 弹出数据文件列表：上下键移动、回车选中写进输入框、Esc 收起；
 * - 对话在对话流里：交接卡片「在数据页打开」把表和 `x` / `y` / `group` 交给 `dataFigureStore.openFromAssistant`；AI 的选项点了就是回答；
 *   失败按闭集码出一句话；订阅登录时隐私说明换成订阅那一句。
 *
 * 选择器一律认 `data-*`。store 上的动作用 `setState` 注入 `vi.fn`（L-086）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, aiDataChatAvailability, aiDataChatGet, aiDataChatReply, aiDataChatRoute, aiDataChatStart, aiDataFilesAll, importDataFile, type AiDataChat } from '@/lib/api'
import { t } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { setCurrentProjectId } from '@/lib/session'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { useAiStore } from '@/store/aiStore'
import { attachTargetKey, useAiAttachStore } from '@/store/aiAttachStore'
import { DATA_CHAT_POLL_MS, useDataChatStore } from '@/store/dataChatStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

/** 图内元素清单（`usePanelDisplayManifest`）：默认没有；要测「同一张图里换了元素」的用例自己摆 */
const manifest = vi.hoisted(() => ({ current: null as null | { elements: { gid: string; label: string }[] } }))
vi.mock('@/store/renderStore', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderStore')>()),
  usePanelDisplayManifest: () => manifest.current,
}))
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataChatAvailability: vi.fn(),
  aiDataChatStart: vi.fn(),
  aiDataChatGet: vi.fn(),
  aiDataChatReply: vi.fn(),
  aiDataChatCancel: vi.fn(),
  aiDataChatRoute: vi.fn(),
  aiDataFilesAll: vi.fn(),
  importDataFile: vi.fn(),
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
const importFile = vi.mocked(importDataFile)
const judge = vi.mocked(aiDataChatRoute)
const editStart = vi.fn(async () => {})
const previewSpy = vi.fn((..._a: unknown[]) => false)
/** 用例里会替换掉的数据页动作：每条开始前放回真的 */
const realFigureActions = (({ setConfirm, draw, showChatDraft, openFromAssistant }) => ({ setConfirm, draw, showChatDraft, openFromAssistant }))(useDataFigureStore.getState())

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

async function mount(enabled: boolean, opts: { panel?: boolean; vector?: boolean; plan?: boolean; panels?: number; select?: string[] } = {}) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_data_chat')
  const extra = Array.from({ length: opts.panels ?? 0 }, (_, i) => ({ ...panelObj(), id: `pp${i}`, fileId: `F${i}.pdf` }))
  const objects = [...(opts.panel ? [panelObj()] : []), ...extra, ...(opts.vector ? [textObj()] : [])]
  if (objects.length) useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects } }) as never)
  useSelectionStore.setState({ ids: opts.select ?? (opts.panel ? ['p1'] : opts.vector ? ['t1'] : []) } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({
    sessions: [],
    caps: capsOf([agentCaps()], { data_figure_enabled: enabled, ...(opts.vector || opts.plan ? { change_plan_enabled: true } : {}) }),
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
  manifest.current = null
  setCurrentProjectId('pa')
  document.body.innerHTML = ''
  useDataChatStore.setState({ availability: null, session: null, pj: null, sending: false, error: null, hint: null, made: {} })
  useAiAttachStore.setState({ byTarget: {} } as never)
  useDataFigureStore.getState().clear()
  // 对话里的备选卡片接数据页状态：默认接不上（退成静态摘要），要测活卡片的用例自己摆状态
  previewSpy.mockReset()
  previewSpy.mockReturnValue(false)
  useDataFigureStore.setState({ ...realFigureActions, previewFromAssistant: previewSpy } as never)
  availability.mockReset()
  availability.mockResolvedValue({ available: true, connection: 'key', reason: null })
  filesAll.mockReset()
  importFile.mockReset()
  filesAll.mockResolvedValue({ files: [{ path: 'data/growth.csv', size: 10 }, { path: 'data/patch_clamp.csv', size: 20 }], truncated: false } as never)
  start.mockReset()
  get.mockReset()
  reply.mockReset()
  editStart.mockClear()
  judge.mockReset()
  judge.mockResolvedValue({ route: 'data', via: 'model', reason: null })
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

  it('没选图且可用：输入框可用、占位说明可以 @（空态不再重复一句同样的话）', async () => {
    await mount(true)
    expect(input().disabled).toBe(false)
    expect(input().placeholder).toBe(ai('dataChat.placeholder'))
  })
})

describe('没选图时说的话：进从数据出图', () => {
  it('后端没收下（网络 / 被拒）：这句话放回输入框；用户已经接着打了字就不盖', async () => {
    start.mockRejectedValueOnce(new ApiError('bad', 400, { code: 'data_chat_input_invalid' }))
    await mount(true)
    await type('比较各组')
    await send()
    await flush()
    expect(input().value).toBe('比较各组')
    expect(q('[data-ai-data-chat-note="error"]')).not.toBeNull()
    // 第二次：发出之后、失败回来之前用户又打了别的字
    let fail!: (e: unknown) => void
    start.mockImplementationOnce(() => new Promise((_, rej) => (fail = rej)))
    await send()
    expect(input().value).toBe('')
    await type('另一句')
    await act(async () => fail(new ApiError('x', 500, { code: 'data_chat_failed' })))
    await flush()
    expect(input().value).toBe('另一句')
  })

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
    // 交接一到就在对话里出备选（与数据页同一份状态），key = 会话 id + 第几项
    expect(previewSpy).toHaveBeenCalledWith({ path: 'data/b.csv', sheet: null }, { y: 'value_mV', group: 'group', x: 'none' }, 'abcdef123456:1')
    // 接不上（数据页正在出图）：退成静态摘要 +「在数据页打开」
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

  it('AI 一次问几件事（ADR 0245 第三期）：画「先问清」表单，点「确定」把选好的值拼成一句回答', async () => {
    const fields = [{ label: '文件', options: ['a.csv', 'b.csv'], initial: 'b.csv' }, { label: '误差', options: ['SD', 'SEM'], initial: 'SD' }]
    start.mockResolvedValue(session({ state: 'asking', items: [{ kind: 'user', text: '画一下' }, { kind: 'ai', text: '先定两件事', options: [], fields }] }))
    reply.mockResolvedValue(HANDOFF)
    await mount(true)
    await type('画一下')
    await send()
    expect(host.querySelectorAll('[data-ai-data-chat-form] [data-answer-field]').length).toBe(2)
    expect(q('[data-ai-data-chat-option]')).toBeNull()
    await act(async () => q<HTMLButtonElement>('[data-ai-data-chat-form] [data-answer-submit]')!.click())
    await flush()
    expect(reply).toHaveBeenCalledWith('abcdef123456', expect.objectContaining({ text: '文件：b.csv；误差：SD' }), 'pa')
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
    // 浮在输入框上方：从下沿展开、带入场
    expect(q('[data-ai-data-mention]')!.getAttribute('data-side')).toBe('top')
    expect(q('[data-ai-data-mention]')!.classList.contains('animate-pop-in')).toBe(true)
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

describe('选着图时：点名数据文件才牵涉从数据出图', () => {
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
    await type('用 @data/patch_clamp.csv 画')
    await send()
    expect(input().placeholder).toBe(ai('dataChat.answerPlaceholder'))
    await type('三组都要')
    // 选着图、AI 在等回答：说不清是回答还是改图，发出时把那句问题一起给模型（界面上没有任何去处控件）
    await send()
    expect(judge).toHaveBeenCalledWith(expect.objectContaining({ text: '三组都要', question: '想比较哪几组？', target: 'figure', fallback: 'data' }), 'pa', expect.any(AbortSignal))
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

const reroute = (to: 'edit' | 'data') => q<HTMLButtonElement>(`[data-ai-reroute="${to}"]`)
/** 换选另一张图（只有一张可编辑的图时，取消选中仍对着它，所以要真有第二张） */
const selectOther = async () => {
  await act(async () => {
    useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [...st.doc.objects, { ...panelObj(), id: 'p2', fileId: 'Fig2.pdf', name: 'Fig2', script: '/tmp/figs/fig2.py' }] } }) as never)
    useSelectionStore.setState({ ids: ['p2'] } as never)
  })
  await flush()
}

describe('去处说不清时由 AI 判断，界面上不多任何控件', () => {
  it('普通改图指令：不问模型，也没有那一句纠正', async () => {
    await mount(true, { panel: true })
    await type('把图例移到左上角')
    await send()
    expect(judge).not.toHaveBeenCalled()
    expect(editStart).toHaveBeenCalled()
    expect(q('[data-ai-reroute]')).toBeNull()
  })

  it('@ 了数据文件：规则说得清，不问模型，也没有那一句纠正', async () => {
    start.mockResolvedValue(session({}))
    await mount(true, { panel: true })
    await type('@')
    await type('用 @data/growth.csv 看趋势')
    await send()
    expect(judge).not.toHaveBeenCalled()
    expect(start).toHaveBeenCalled()
    expect(q('[data-ai-reroute]')).toBeNull()
  })

  it('只写出文件名、模型判是改图：交给改图；模型拿到文件名与脚本；改图那一轮后面一句「想从数据出新图？」，点了转去从数据出图', async () => {
    judge.mockResolvedValue({ route: 'edit', via: 'model', reason: null })
    start.mockResolvedValue(session({}))
    await mount(true, { panel: true })
    await type('@')
    await type('改成读 data/patch_clamp.csv')
    await send()
    expect(judge).toHaveBeenCalledWith(
      { text: '改成读 data/patch_clamp.csv', files: ['data/patch_clamp.csv'], script: '/tmp/figs/fig1.py', question: null, target: 'figure', fallback: 'data' },
      'pa',
      expect.any(AbortSignal),
    )
    expect(editStart).toHaveBeenCalledWith(expect.objectContaining({ prompt: '改成读 data/patch_clamp.csv' }))
    expect(start).not.toHaveBeenCalled()
    expect(reroute('data')!.textContent).toBe(ai('dataChat.reroute.toData'))
    await act(async () => reroute('data')!.click())
    await flush()
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ text: '改成读 data/patch_clamp.csv' }), 'pa')
    expect(q('[data-ai-reroute]')).toBeNull()
  })

  it('只写出文件名、模型判是出新图：进从数据出图；那一段后面一句「想改当前这张图？」，点了按原话改这张图', async () => {
    start.mockResolvedValue(session({}))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(start).toHaveBeenCalledWith(expect.objectContaining({ text: '用 growth.csv 看趋势' }), 'pa')
    expect(editStart).not.toHaveBeenCalled()
    expect(reroute('edit')!.textContent).toBe(ai('dataChat.reroute.toEdit'))
    await act(async () => reroute('edit')!.click())
    await flush()
    expect(editStart).toHaveBeenCalledWith(expect.objectContaining({ prompt: '用 growth.csv 看趋势' }))
    expect(q('[data-ai-reroute]')).toBeNull()
  })

  it('那一句只留最近一次：下一次从输入框发送就消失', async () => {
    start.mockResolvedValue(session({ state: 'answered', items: [{ kind: 'user', text: '用 growth.csv 看趋势' }, { kind: 'ai', text: '好的' }] as never }))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(reroute('edit')).not.toBeNull()
    await type('把图例移到左上角')
    await send()
    expect(q('[data-ai-reroute]')).toBeNull()
  })

  it('判不成（请求失败）：按规则进从数据出图', async () => {
    judge.mockRejectedValue(new Error('offline'))
    start.mockResolvedValue(session({}))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(start).toHaveBeenCalled()
    expect(editStart).not.toHaveBeenCalled()
  })

  it('附了参考文件：说不清时按改图，不问模型', async () => {
    await mount(true, { panel: true })
    await type('@')
    await act(async () =>
      useAiAttachStore.setState({
        byTarget: { [attachTargetKey('pa', 'Fig1.pdf')]: [{ key: 'k1', kind: 'image', name: 'ref.png', ext: 'png', size: 10, thumb: '', status: 'ready', serverId: 's1' }] },
      } as never),
    )
    await flush()
    await type('照着附图改，数据用 growth.csv')
    await send()
    expect(judge).not.toHaveBeenCalled()
  })

  it('判的时候：这句话先出现在对话里、输入框看上去是空的，发送钮是平常的「中止」；中止 = 什么都不发，字回到输入框', async () => {
    judge.mockImplementation((_b, _pj, signal) => new Promise((_res, rej) => signal!.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')))))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(q('[data-ai-pending]')!.textContent).toContain('用 growth.csv 看趋势')
    expect(input().value).toBe('')
    expect(input().readOnly).toBe(true)
    const btn = q<HTMLButtonElement>('[data-ai-send]')!
    expect(btn.getAttribute('data-ai-send')).toBe('stop')
    expect(btn.getAttribute('aria-label')).toBe(ai('panel.abort'))
    await act(async () => btn.click())
    await flush()
    expect(q('[data-ai-pending]')).toBeNull()
    expect(input().readOnly).toBe(false)
    expect(input().value).toBe('用 growth.csv 看趋势')
    expect(start).not.toHaveBeenCalled()
    expect(editStart).not.toHaveBeenCalled()
  })

  it.each(['data', 'edit'] as const)('判的途中换了选中的目标：判成 %s 也作废，什么都不发', async (out) => {
    start.mockResolvedValue(session({}))
    let resolve!: (v: { route: 'edit' | 'data'; via: 'model'; reason: null }) => void
    judge.mockImplementation(() => new Promise((r) => (resolve = r)))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(judge).toHaveBeenCalled()
    await selectOther()
    await act(async () => resolve({ route: out, via: 'model', reason: null }))
    await flush()
    expect(start).not.toHaveBeenCalled()
    expect(editStart).not.toHaveBeenCalled()
    expect(q('[data-ai-pending]')).toBeNull()
  })

  it('判的途中在同一张图里换了选中的元素：判成改图也作废（不改到另一个元素上）', async () => {
    manifest.current = { elements: [{ gid: 'axes_0', label: '子图 1' }, { gid: 'axes_0.line_1', label: '曲线 A' }, { gid: 'axes_0.line_2', label: '曲线 B' }] } as never
    let resolve!: (v: { route: 'edit' | 'data'; via: 'model'; reason: null }) => void
    judge.mockImplementation(() => new Promise((r) => (resolve = r)))
    await mount(true, { panel: true })
    await act(async () => {
      useUiStore.setState({ selectedGids: ['axes_0.line_1'] } as never)
      useAiStore.setState({ scope: 'element' } as never)
    })
    await flush()
    await type('改成读 growth.csv')
    await send()
    expect(judge).toHaveBeenCalled()
    await act(async () => useUiStore.setState({ selectedGids: ['axes_0.line_2'] } as never))
    await flush()
    await act(async () => resolve({ route: 'edit', via: 'model', reason: null }))
    await flush()
    expect(editStart).not.toHaveBeenCalled()
    expect(start).not.toHaveBeenCalled()
    expect(q('[data-ai-pending]')).toBeNull()
  })

  it('那一句跟着目标：换选别的 / 取消选中就不显示，选回来又在', async () => {
    start.mockResolvedValue(session({ state: 'answered', items: [{ kind: 'user', text: '用 growth.csv 看趋势' }, { kind: 'ai', text: '好的' }] as never }))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(reroute('edit')).not.toBeNull()
    await selectOther()
    expect(q('[data-ai-reroute]')).toBeNull()
    await act(async () => useSelectionStore.setState({ ids: ['p1'] } as never))
    await flush()
    expect(reroute('edit')).not.toBeNull()
  })

  it('判的途中换了项目：结果作废，什么都不发', async () => {
    start.mockResolvedValue(session({}))
    let resolve!: (v: { route: 'edit' | 'data'; via: 'model'; reason: null }) => void
    judge.mockImplementation(() => new Promise((r) => (resolve = r)))
    await mount(true, { panel: true })
    await type('@')
    await type('用 growth.csv 看趋势')
    await send()
    expect(judge).toHaveBeenCalled()
    setCurrentProjectId('pb')
    await act(async () => resolve({ route: 'data', via: 'model', reason: null }))
    await flush()
    expect(start).not.toHaveBeenCalled()
    expect(editStart).not.toHaveBeenCalled()
  })
})

describe('对话里的备选卡片（用户 2026-12-09：备选直接在对话里展示，确认题也在这里点）', () => {
  const ref = { path: 'data/b.csv', sheet: null }
  const live = (over: Record<string, unknown> = {}) =>
    useDataFigureStore.setState({
      chatKey: 'abcdef123456:1',
      selected: ref,
      group: null,
      phase: 'ready',
      session: 'S1',
      candidates: [{ id: 'c1', title_code: 'points_err', why_code: 'points_err', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/c1', thumb: '/t/c1', error: 'unknown', error_source: 'column', error_column: 'err' }],
      thumbs: { c1: 'ready' },
      previewKey: null,
      answers: { y: 'value_mV' },
      errorConfirmed: false,
      designAsked: true,
      drawingId: null,
      problem: null,
      ...over,
    } as never)
  const mountHandoff = async () => {
    start.mockResolvedValue(HANDOFF)
    await mount(true)
    await type('比较各组')
    await send()
    await flush()
  }

  it('活的卡片：确认题是用户点出来的，点击直接进 setConfirm；对话 AI 的请求里没有确认答案', async () => {
    const setConfirm = vi.fn()
    useDataFigureStore.setState({ setConfirm } as never)
    live()
    await mountHandoff()
    expect(q('[data-ai-data-chat-cards]')).not.toBeNull()
    expect(q('[data-ai-data-chat-open]')).toBeNull()
    // 头一行的数据文件路径走中间省略
    expect(q('[data-ai-data-chat-cards] [data-middle-ellipsis="path"]')).not.toBeNull()
    // 误差棒三种、重复测量只给明确的两种（没有「不确定」）；没有任何一项是预选的
    const opts = [...host.querySelectorAll<HTMLButtonElement>('[data-chat-confirm-option]')].map((b) => b.dataset.chatConfirmOption)
    expect(opts).toEqual(['error:sd', 'error:sem', 'error:ci95', 'design:independent', 'design:repeated'])
    await act(async () => q<HTMLButtonElement>('[data-chat-confirm-option="design:repeated"]')!.click())
    expect(setConfirm).toHaveBeenCalledWith('design', 'repeated')
    for (const call of [...start.mock.calls, ...reply.mock.calls]) expect(JSON.stringify(call)).not.toMatch(/"(design|error|purpose)"/)
  })

  it('点的列没被照办：卡片上和数据页说同样的话（横轴编号列没采用、多列纵轴只画了一部分），建之前就看得到', async () => {
    live({ answers: { y: ['value_mV', 'other'], x: 'id' }, xNotes: [{ column: 'id', why: 'id_like' }], roles: { x: null, y: ['value_mV'], yAll: ['value_mV'], group: null, facet: null, unit: null, options: {} } })
    await mountHandoff()
    const card = q('[data-ai-data-chat-cards]')!
    expect(card.textContent).toContain(ai('dataFigureV2.basis.xNotUsedId', { column: 'id' }))
    expect(card.textContent).toContain(ai('dataFigureV2.basis.yNotAdopted', { columns: 'value_mV' }))
  })

  it('确认过的题收起；没有待确认的就没有这一块', async () => {
    live({ answers: { y: 'value_mV', error: 'sem', design: 'independent' } })
    await mountHandoff()
    expect(q('[data-chat-confirm]')).toBeNull()
  })

  it('新建：走数据页的 draw；成了收成「已新建」，右栏留在助手页', async () => {
    const draw = vi.fn(async () => {
      useDataFigureStore.setState({ phase: 'idle', session: null, candidates: [], problem: null })
    })
    useDataFigureStore.setState({ draw } as never)
    const hold = vi.spyOn(useUiStore.getState(), 'holdAssistant')
    live()
    await mountHandoff()
    await act(async () => q<HTMLButtonElement>('[data-ai-data-chat-cards] [data-candidate-create]')!.click())
    await flush()
    expect(draw).toHaveBeenCalledWith('c1')
    expect(hold).toHaveBeenCalledWith(expect.any(Number))
    expect(hold.mock.calls.at(-1)![0]).toBeGreaterThan(0)
    expect(q('[data-ai-data-chat-made]')).not.toBeNull()
    expect(q('[data-ai-data-chat-cards]')).toBeNull()
  })

  it('数据页换了文件：卡片退成静态摘要', async () => {
    live({ selected: { path: 'data/other.csv', sheet: null } })
    await mountHandoff()
    expect(q('[data-ai-data-chat-cards]')).toBeNull()
    expect(q('[data-ai-data-chat-open]')).not.toBeNull()
  })

  it('「在数据页调整」翻到数据页', async () => {
    const showChatDraft = vi.fn()
    useDataFigureStore.setState({ showChatDraft } as never)
    live()
    await mountHandoff()
    await act(async () => q<HTMLButtonElement>('[data-chat-cards-adjust]')!.click())
    expect(showChatDraft).toHaveBeenCalled()
  })
})

/**
 * 没选中图时把文件拖进输入框（1.0.0 验收 F29，#2918）：放下区亮着就必须有结果。
 * 判据的主语：松手之后输入框里的文字（项目里的数据文件 = 等同于 `@` 它）与那一句说明（`data-ai-drop-note`）——不许什么都不发生。
 */
describe('没选图时拖入文件：复制进项目再 @，复制不成说一句', () => {
  const PNG = Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='), (c) => c.charCodeAt(0))
  const drop = async (files: File[]) => {
    const ev = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', { value: { files, types: ['Files'] } })
    await act(async () => {
      q('[data-ai-composer]')!.dispatchEvent(ev)
    })
    await flush()
    await act(async () => new Promise((r) => setTimeout(r, 0)))
    await flush()
  }
  const data = (name: string, size: number) => new File([new Uint8Array(size)], name, { type: 'text/csv' })

  const copied = (path: string, extra: Partial<{ reused: boolean; renamed: boolean }> = {}) =>
    importFile.mockImplementation(async (_f, name) => ({ path, file: String(name), reused: false, renamed: false, bytes: 1, ...extra }))

  it('拖入的数据文件：交给后端复制进项目 data/，输入框里 @ 复制后的路径，并说一句已复制', async () => {
    copied('data/growth.csv')
    await mount(true, { plan: true })
    await drop([data('growth.csv', 10)])
    expect(importFile).toHaveBeenCalledTimes(1)
    expect(importFile.mock.calls[0]![1]).toBe('growth.csv')
    expect(input().value).toBe('@data/growth.csv ')
    expect(q('[data-ai-drop-note="copied"]')?.textContent).toBe(ai('dataChat.dropCopied'))
  })

  it('不按「同名同大小」就当成项目里那一份：内容不同的同名同大小文件照样交给后端，@ 的是后端给的路径', async () => {
    // 项目里已有 data/growth.csv（10 字节）；拖进来的同名同大小但内容不同：后端改名为 `growth (2).csv`，绝不能 @ 到旧文件上
    copied('data/growth (2).csv', { renamed: true })
    await mount(true, { plan: true })
    await drop([data('growth.csv', 10)])
    expect(importFile).toHaveBeenCalledTimes(1)
    expect(input().value).toBe('@data/growth (2).csv ')
  })

  it('已经打了字：接在后面；同一份再拖一次（后端复用同一路径）不重复', async () => {
    copied('data/growth.csv')
    await mount(true, { plan: true })
    await type('比较各组')
    await drop([data('growth.csv', 10)])
    expect(input().value).toBe('比较各组 @data/growth.csv ')
    copied('data/growth.csv', { reused: true })
    await drop([data('growth.csv', 10)])
    expect(input().value).toBe('比较各组 @data/growth.csv ')
  })

  it('复制成功后会重读数据文件清单（`@` 列表里要有它）', async () => {
    copied('data/new.csv')
    await mount(true, { plan: true })
    filesAll.mockClear()
    await drop([data('new.csv', 5)])
    expect(filesAll).toHaveBeenCalled()
  })

  it('一批里有的复制成功、有的被拒：成功的 @ 上，再说一句失败', async () => {
    importFile.mockImplementation(async (_f, name) => {
      if (name === 'notes.csv') throw new ApiError('no', 415, { code: 'data_import_not_data' })
      return { path: `data/${name}`, file: String(name), reused: false, renamed: false, bytes: 1 }
    })
    await mount(true, { plan: true })
    await drop([data('a.csv', 5), data('notes.csv', 9)])
    expect(input().value).toBe('@data/a.csv ')
    expect(q('[data-ai-drop-note="notProjectData"]')).not.toBeNull()
  })

  it('后端拒收（不是数据 / 超大 / 写不进）：不动输入框，说一句；再打字说明收起', async () => {
    importFile.mockRejectedValue(new ApiError('no', 415, { code: 'data_import_not_data' }))
    await mount(true, { plan: true })
    await drop([data('notes.csv', 99)])
    expect(input().value).toBe('')
    expect(q('[data-ai-drop-note="notProjectData"]')?.textContent).toBe(ai('dataChat.dropNotProjectData'))
    await type('画图')
    expect(q('[data-ai-drop-note]')).toBeNull()
  })

  it('复制期间换了项目：文件按拖入那一刻的项目复制，结果不写进现在的输入框', async () => {
    setCurrentProjectId('pj-a')
    let finish: ((v: unknown) => void) | undefined
    importFile.mockImplementation(() => new Promise((r) => (finish = r)) as never)
    await mount(true, { plan: true })
    const pending = drop([data('growth.csv', 10)])
    await vi.waitFor(() => expect(finish).toBeTypeOf('function'))
    expect(importFile.mock.calls[0]![2]).toBe('pj-a') // 复制属于拖入时的项目
    setCurrentProjectId('pj-b')
    await act(async () => finish!({ path: 'data/growth.csv', file: 'growth.csv', reused: false, renamed: false, bytes: 1 }))
    await pending
    expect(input().value).toBe('')
    expect(q('[data-ai-drop-note]')).toBeNull()
  })

  it('换项目发生在读文件头的异步过程中：一个字节都不复制', async () => {
    setCurrentProjectId('pj-a')
    await mount(true, { plan: true })
    const f = data('growth.csv', 10)
    const slice = f.slice.bind(f)
    f.slice = ((...a: Parameters<Blob['slice']>) => {
      setCurrentProjectId('pj-b') // 拖入处理刚开始、还在读文件头时用户切走了
      return slice(...a)
    }) as typeof f.slice
    await drop([f])
    expect(importFile).not.toHaveBeenCalled()
  })

  it('位图仍进矢量助手的参考图，不当数据文件', async () => {
    await mount(true, { plan: true })
    await drop([new File([PNG], 'ref.png', { type: 'image/png' })])
    expect(q('[data-ai-vector-ref]')).not.toBeNull()
    expect(input().value).toBe('')
    expect(q('[data-ai-drop-note]')).toBeNull()
  })

  it('只有「从数据出图」、没有矢量助手：位图也不静默丢，说先选一张图', async () => {
    await mount(true)
    await drop([new File([PNG], 'ref.png', { type: 'image/png' })])
    expect(q('[data-ai-drop-note="imageNeedsFigure"]')?.textContent).toBe(ai('dataChat.dropImageNeedsFigure'))
  })

  it('只有矢量助手、没有「从数据出图」：非位图文件说一句只收哪几种参考图', async () => {
    await mount(false, { plan: true })
    await drop([data('growth.csv', 10)])
    expect(q('[data-ai-drop-note="notImage"]')?.textContent).toBe(ai('dataChat.dropNotImage'))
  })

  describe('只有一张图时附加文件直接用它', () => {
    const attach = () => q<HTMLButtonElement>('[data-ai-attach-btn]')!
    it('画布上恰好一张图、没选中：附加按钮可用，没有「请先选中」的提示', async () => {
      await mount(false, { panels: 1 })
      expect(attach().disabled).toBe(false)
      expect(attach().title).toBe('')
    })
    it('多张图且没选中：仍然不可用，保持原提示', async () => {
      await mount(false, { panels: 2 })
      expect(attach().disabled).toBe(true)
      expect(attach().title).toBe(ai('panel.attachOffNoTarget'))
    })
    it('零张图：同样保持原提示', async () => {
      await mount(false)
      expect(attach().disabled).toBe(true)
      expect(attach().title).toBe(ai('panel.attachOffNoTarget'))
    })
  })
})
