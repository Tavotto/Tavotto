/**
 * 改图助手对话区的质感（2026-09-15）：这些行为在 jsdom 里量得到的部分。
 *
 * - **状态行是唯一的「进行中」信号**：running 时一道亮带扫过文字（`text-shimmer`），
 *   完成即停；不再有第三方 loader / 骨架。
 * - **发送 ↔ 中止同一颗按钮**：正在跑时它是「中止」（可点、不看输入框空不空），
 *   点下去调 cancel；跑完回到「发送」。会话行上不再复制一颗中止钮。
 * - **贴底跟随只在看着底部时才跟**：往上翻着看旧回答时，新 delta 不把视口拽回底部，
 *   而是给一颗「回到底部」；到底了它自己消失。
 * - **过程步骤的展开是 Reveal**（跟着内容长高），按钮带 aria-expanded。
 * - **流式正文按 markdown 渲染、逐词 span**；终稿到达 span 消失。
 *
 * 动画本身（淡入、弹簧）jsdom 播不出来——只钉类名与 token（motion.test）。
 */
import { DURATION } from '@/lib/motion'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { aiCancel } from '@/lib/api'
import { t } from '@/i18n'
import { STREAM_WORD_CLASS } from '@/lib/streamMarkdown'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAiStore, type AiSession } from '@/store/aiStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiCancel: vi.fn(async () => ({ ok: true })),
}))

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const ai = (k: string, v?: Record<string, unknown>) => t(k, { ns: 'ai', ...(v ?? {}) })

const panel = (): PanelObject =>
  ({
    id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75,
    fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75,
    name: 'Fig1', script: '/tmp/figs/fig1.py', overrides: [],
  }) as unknown as PanelObject

const session = (over: Partial<AiSession> = {}): AiSession => ({
  id: 's1',
  project: null,
  agent: 'codex',
  agentLabel: 'Codex',
  prompt: '把图例移到左上角',
  script: '/tmp/figs/fig1.py',
  panelId: 'p1',
  fileId: 'Fig1.pdf',
  gid: null,
  scope: 'figure',
  target: '整张图',
  entries: [],
  status: 'running',
  changed: false,
  diff: '',
  startedAt: 1_756_000_000_000,
  ...over,
})

let root: Root
let host: HTMLDivElement

async function mount(sessions: AiSession[]) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_assistant_motion')
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [panel()] } }) as never)
  useSelectionStore.setState({ ids: ['p1'] } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({ sessions })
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
}

const sendButton = () => host.querySelector<HTMLButtonElement>('button[data-ai-send]')!
const statusLine = () => host.querySelector<HTMLElement>('[data-ai-status]')!
const scroller = () => host.querySelector<HTMLDivElement>('[data-ai-scroller]')!
const scrollPill = () => host.querySelector<HTMLButtonElement>('[data-ai-scroll-bottom]') ?? undefined

/**
 * jsdom 没有布局：把滚动几何装上去，scrollTop 才有「在不在底部」可言。
 * 返回的 grow 让 scrollHeight 长（内容长高 / 底边距长高都是它），scrollTop 原地不动——
 * 这正是真浏览器的行为，也是「末几行滑到玻璃底下」那个缺陷的几何。
 */
function fakeGeometry(el: HTMLElement, { scrollHeight, clientHeight }: { scrollHeight: number; clientHeight: number }) {
  let height = scrollHeight
  Object.defineProperty(el, 'scrollHeight', { configurable: true, get: () => height })
  Object.defineProperty(el, 'clientHeight', { configurable: true, get: () => clientHeight })
  let top = 0
  Object.defineProperty(el, 'scrollTop', {
    configurable: true,
    get: () => top,
    set: (v: number) => {
      top = Math.max(0, Math.min(v, height - clientHeight))
    },
  })
  return { grow: (by: number) => void (height += by) }
}

/**
 * jsdom 也没有 ResizeObserver：装一只假的，记下谁在观察谁，用例自己决定何时「尺寸变了」。
 * 面板里有两只：一只看玻璃输入框（写 --composer-h），一只看对话流的内容容器。
 */
type ResizeCb = () => void
const observers: { cb: ResizeCb; targets: Element[] }[] = []
class FakeResizeObserver {
  private entry: { cb: ResizeCb; targets: Element[] }
  constructor(cb: ResizeCb) {
    this.entry = { cb, targets: [] }
    observers.push(this.entry)
  }
  observe(el: Element) {
    this.entry.targets.push(el)
  }
  disconnect() {
    this.entry.targets.length = 0
  }
}
/** 让「正在观察 el」的那只观察者报一次尺寸变化；没人观察它就是用例摆错了对象 */
async function resized(el: Element) {
  const hits = observers.filter((o) => o.targets.includes(el))
  expect(hits.length, '没有观察者盯着这个元素').toBeGreaterThan(0)
  await act(async () => {
    for (const o of hits) o.cb()
  })
}
const composerEl = () => host.querySelector<HTMLElement>('[data-ai-composer-dock]')!
const contentEl = () => host.querySelector<HTMLElement>('[data-ai-transcript]')!

beforeEach(() => {
  localStorage.clear()
  document.body.innerHTML = ''
  vi.mocked(aiCancel).mockClear()
  useAiStore.setState({
    sessions: [],
    scope: 'figure',
    caps: capsOf([agentCaps()]),
    agent: 'codex',
    models: {},
    efforts: {},
  })
})

afterEach(async () => {
  await act(async () => root?.unmount())
})

describe('进行中的信号', () => {
  it('running：状态行亮带扫过；完成后停、且没有别的 loader', async () => {
    await mount([session()])
    expect(statusLine().dataset.aiStatus).toBe('running')
    expect(statusLine().classList.contains('text-shimmer')).toBe(true)
    expect(statusLine().textContent).toBe(ai('session.running'))
    expect(statusLine().closest('[data-ai-edit-steps]')).not.toBeNull()

    await act(async () => {
      useAiStore.getState().finish({ session: 's1', status: 'done', changed: false, diff: '' })
    })
    expect(statusLine().dataset.aiStatus).toBe('done')
    expect(statusLine().classList.contains('text-shimmer')).toBe(false)
    expect(statusLine().textContent).toBe(ai('session.doneNoChange'))
    // 进行中那句话在改图任务清单的标题上；没改成就收掉清单，那句话回到状态行（用户 2026-11-26）
    expect(host.querySelector('[data-ai-edit-steps]')).toBeNull()
    // 整个面板里没有别的忙碌指示（旧版在这里摆过 loader + 骨架）；中止钮那圈轨道也随完成消失
    expect(host.querySelectorAll('.animate-spin')).toHaveLength(0)
  })

  it('每一轮对话落位带 settle-in；会话行上不再有第二颗中止钮', async () => {
    await mount([session()])
    const block = host.querySelector<HTMLElement>('[data-ai-session]')!
    expect(block.classList.contains('animate-settle-in')).toBe(true)
    const stops = Array.from(host.querySelectorAll('[data-ai-send="stop"], [data-ai-stop]'))
    expect(stops).toHaveLength(1)
    expect(stops[0]).toBe(sendButton())
  })
})

describe('发送 ↔ 中止同一颗按钮', () => {
  it('running 时是「中止」、输入框空着也能点、点了调 cancel、跑完回到「发送」', async () => {
    await mount([session()])
    const btn = sendButton()
    expect(btn.dataset.aiSend).toBe('stop')
    expect(btn.getAttribute('aria-label')).toBe(ai('panel.abort'))
    expect(btn.disabled).toBe(false)

    await act(async () => btn.click())
    // 第二个参数是会话所属的项目（#589：中止钉在会话自己的项目上）；夹具的会话不属于任何项目
    expect(aiCancel).toHaveBeenCalledWith('s1', null)
    // cancel 之后会话不再 running，但后端还没给最终结果（cancelled 未 finalize）：不再是「中止」，而是禁用的发送 +「正在结束上一次修改」
    expect(sendButton().dataset.aiSend).toBe('send')
    expect(sendButton().getAttribute('aria-label')).toBe(ai('panel.finishing'))
    expect(sendButton().disabled).toBe(true)
    // 真正结束（ai.done）后回到发送（输入框空着，所以仍禁用）
    await act(async () => {
      useAiStore.getState().finish({ session: 's1', status: 'cancelled', changed: false, diff: '' })
    })
    expect(sendButton().getAttribute('aria-label')).toBe(ai('panel.sendAria'))
    expect(sendButton().disabled).toBe(true)
  })

  it('取消后、最终结果到来之前按钮是禁用的「正在结束上一次修改」（输入框有字也一样）；final 之后回到发送', async () => {
    await mount([session()])
    await act(async () => sendButton().click())
    const ta = host.querySelector<HTMLTextAreaElement>('[data-ai-input]')!
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
      setter.call(ta, '下一条指令')
      ta.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(sendButton().disabled).toBe(true) // 对照：只认 running 时这里已解锁，点发送会撞 ai_script_busy
    expect(sendButton().getAttribute('aria-label')).toBe(ai('panel.finishing'))
    await act(async () => {
      useAiStore.getState().finish({ session: 's1', status: 'cancelled', changed: true, diff: 'D' })
    })
    expect(sendButton().getAttribute('aria-label')).toBe(ai('panel.sendAria')) // 回到「发送」（这个夹具没有账本，是否可点另有用例）
  })

  it('运行中最后一个可用 agent 被停用（noAgent）：「中止」仍可点、点了发出 cancel；没在跑时 noAgent 照样禁掉「发送」', async () => {
    await mount([session()])
    await act(async () => useAiStore.setState({ caps: capsOf([agentCaps({ usable: false })]) }))
    const btn = sendButton()
    expect(btn.dataset.aiSend).toBe('stop')
    expect(btn.disabled).toBe(false) // 任务就在跑，这是唯一的停止入口
    await act(async () => btn.click())
    expect(aiCancel).toHaveBeenCalledWith('s1', null)
    await act(async () => {
      useAiStore.getState().finish({ session: 's1', status: 'cancelled', changed: false, diff: '' })
    })
    // 跑完之后回到「发送」：noAgent 只影响发送，这时被禁掉
    expect(sendButton().dataset.aiSend).toBe('send')
    expect(sendButton().disabled).toBe(true)
  })

  it('没在跑：是「发送」，输入框空着时禁用', async () => {
    await mount([])
    expect(sendButton().dataset.aiSend).toBe('send')
    expect(sendButton().disabled).toBe(true)
  })
})

describe('贴底跟随', () => {
  it('看着底部时新 delta 跟着滚；翻上去了就不拽，给一颗「回到底部」，点了回去', async () => {
    await mount([session({ entries: [{ kind: 'message', text: 'first', streaming: true }] })])
    const el = scroller()
    fakeGeometry(el, { scrollHeight: 1000, clientHeight: 300 })

    // 贴着底：一条新 delta 之后 scrollTop 到底
    el.scrollTop = 700
    await act(async () => el.dispatchEvent(new Event('scroll')))
    await act(async () => useAiStore.getState().appendDelta('s1', 'delta', ' more'))
    expect(el.scrollTop).toBe(700)
    expect(scrollPill()).toBeUndefined()

    // 翻上去看旧回答：新 delta 不动视口，出现回到底部
    el.scrollTop = 100
    await act(async () => el.dispatchEvent(new Event('scroll')))
    await act(async () => useAiStore.getState().appendDelta('s1', 'delta', ' and more'))
    expect(el.scrollTop).toBe(100)
    expect(scrollPill(), '翻上去之后该有「回到底部」').toBeTruthy()

    await act(async () => scrollPill()!.click())
    expect(el.scrollTop).toBe(700)
    // 退场：先进入 closed 态（播 pop-out），播完才卸载——不是到底的那一帧硬消失
    expect(scrollPill()?.getAttribute('data-state')).toBe('closed')
    await act(async () => {
      await new Promise((r) => setTimeout(r, DURATION.exit + 40))
    })
    expect(scrollPill()).toBeUndefined()
  })

  describe('底边不经过 store 也长（2026-09-16，学 beUI MessageScroller：盯内容尺寸）', () => {
    beforeEach(() => {
      observers.length = 0
      vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    })
    afterEach(() => {
      vi.unstubAllGlobals()
    })

    it('贴着底时玻璃输入框长高，视口跟到新的底：末几行不被长高的那截玻璃盖住', async () => {
      await mount([session({ status: 'done', entries: [{ kind: 'message', text: 'answer' }] })])
      const el = scroller()
      const geo = fakeGeometry(el, { scrollHeight: 1000, clientHeight: 300 })
      el.scrollTop = 700
      await act(async () => el.dispatchEvent(new Event('scroll')))
      // 输入框撑到四行：底边距长 80，scrollHeight 跟着长，scrollTop 原地
      geo.grow(80)
      expect(el.scrollTop).toBe(700)
      await resized(composerEl())
      expect(el.scrollTop).toBe(780)
    })

    it('贴着底时对话流自己长高（过程展开 / 排版重排），视口同样跟到底', async () => {
      await mount([session({ status: 'done', entries: [{ kind: 'message', text: 'answer' }] })])
      const el = scroller()
      const geo = fakeGeometry(el, { scrollHeight: 1000, clientHeight: 300 })
      el.scrollTop = 700
      await act(async () => el.dispatchEvent(new Event('scroll')))
      geo.grow(120)
      await resized(contentEl())
      expect(el.scrollTop).toBe(820)
    })

    it('翻上去看旧回答时，输入框或内容长高都不拽视口', async () => {
      await mount([session({ status: 'done', entries: [{ kind: 'message', text: 'answer' }] })])
      const el = scroller()
      const geo = fakeGeometry(el, { scrollHeight: 1000, clientHeight: 300 })
      el.scrollTop = 100
      await act(async () => el.dispatchEvent(new Event('scroll')))
      geo.grow(80)
      await resized(composerEl())
      geo.grow(120)
      await resized(contentEl())
      expect(el.scrollTop).toBe(100)
    })
  })

  it('跑完了就不摆「回到底部」：那颗钮只为「新内容还在来」服务', async () => {
    await mount([session({ status: 'done' })])
    const el = scroller()
    fakeGeometry(el, { scrollHeight: 1000, clientHeight: 300 })
    el.scrollTop = 0
    await act(async () => el.dispatchEvent(new Event('scroll')))
    expect(scrollPill()).toBeUndefined()
  })
})

describe('过程与正文', () => {
  it('过程步骤：按钮带 aria-expanded，展开是 Reveal', async () => {
    await mount([session({ entries: [{ kind: 'thinking', text: '先看一眼脚本' }] })])
    const toggle = host.querySelector<HTMLButtonElement>('[data-ai-process-toggle]')!
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(host.querySelector('[data-reveal]')).toBeNull()
    await act(async () => toggle.click())
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    const reveal = host.querySelector<HTMLElement>('[data-reveal]')!
    expect(reveal.dataset.state).toBe('open')
    expect(reveal.textContent).toContain('先看一眼脚本')
  })

  it('流式正文按 markdown 渲染、逐词 span；终稿到达后 span 消失', async () => {
    await mount([session({ entries: [{ kind: 'message', text: 'move **legend** now', streaming: true }] })])
    expect(host.querySelector('strong')?.textContent).toBe('legend')
    expect(host.querySelectorAll(`.${STREAM_WORD_CLASS}`)).toHaveLength(3)
    await act(async () => useAiStore.getState().appendDelta('s1', 'message', 'move **legend** now'))
    expect(host.querySelector('strong')?.textContent).toBe('legend')
    expect(host.querySelectorAll(`.${STREAM_WORD_CLASS}`)).toHaveLength(0)
  })
})

describe('改图任务清单（ai_bridge._EditStage 的事实）', () => {
  const stepStates = () => [...host.querySelectorAll<HTMLElement>('[data-ai-edit-steps] [data-task-step]')].map((x) => `${x.dataset.taskStep}:${x.dataset.stepState}`)

  it('进行中按 stage 勾，自动修正第 2 轮在「改脚本」上挂轮次；改成功收尾清单收掉、只剩一行状态', async () => {
    await mount([session()])
    expect(stepStates()).toEqual(['read:active', 'edit:pending', 'verify:pending'])
    await act(async () => useAiStore.getState().setStage('s1', { step: 'verify', round: 1 }))
    expect(stepStates()).toEqual(['read:done', 'edit:done', 'verify:active'])
    await act(async () => useAiStore.getState().setStage('s1', { step: 'edit', round: 2 }))
    expect(stepStates()).toEqual(['read:done', 'edit:active', 'verify:pending'])
    expect(host.querySelector('[data-task-meta]')!.textContent).toBe(ai('session.round', { n: 2 }))
    await act(async () => useAiStore.getState().finish({ session: 's1', status: 'done', changed: true, diff: '-a\n+b' }))
    expect(host.querySelector('[data-ai-edit-steps]')).toBeNull()
    expect(statusLine().closest('[data-ai-finished]')).not.toBeNull()
  })

  it('失败收尾：清单收掉，那句话回到状态行', async () => {
    await mount([session({ stage: { step: 'edit', round: 1 } })])
    expect(host.querySelector('[data-ai-edit-steps]')).not.toBeNull()
    await act(async () => useAiStore.getState().finish({ session: 's1', status: 'failed', changed: false, diff: '' }))
    expect(host.querySelector('[data-ai-edit-steps]')).toBeNull()
    expect(statusLine().closest('[data-ai-edit-steps]')).toBeNull()
  })
})
