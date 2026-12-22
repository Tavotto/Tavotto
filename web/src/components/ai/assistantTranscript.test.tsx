/**
 * 改图助手转录重做（2026-10-07 设计审计 §6.1–§6.7，宪法第十八节「2026-10-07 重做」）在 jsdom 里量得到的部分。
 *
 * - 用户消息是右对齐气泡，超 3 行折叠；hover 操作「复制 / 重新发送」真的复制、真的按原话再发一次；
 * - 助手回答不装卡（转录里没有 Card），正文 type-reading；
 * - 过程折成一行「已思考 Ns · N 步」，耗时来自条目到达时刻；进行中那一行是最新一步原位替换（shimmer）；
 * - 失败是 danger Notice + 「重试」；发送失败同样是 Notice + 「重试」；
 * - 改了脚本是显著卡：文件头 + 计数 + 回滚 / 复制补丁 / 放大；行有行号、变更条、hunk 间隔、字级高亮；
 * - 代码块：语言标签 + 复制（✓ 1.2s）+ 语法色；没写语言的围栏块也是代码块；流式时代码块不被逐词切开；
 * - 任务历史是弹层，打开时对话流还在原处。
 *
 * 选择器一律认 `data-*`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, aiRevert, checkAiConnection, fetchAiHistory, type AiConnectResult } from '@/lib/api'
import { t } from '@/i18n'
import { PRODUCT_NAME } from '@/lib/brand'
import { STREAM_WORD_CLASS } from '@/lib/streamMarkdown'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAiStore, type AiSession } from '@/store/aiStore'
import { useConnectAiStore } from '@/store/connectAiStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'
import { COPIED_MS } from './CopyAction'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { setCurrentProjectId } from '@/lib/session'
import { Markdown } from './Markdown'
import { connectCapsOf, connection } from '../settings/testCaps'
import { AGENT_ERROR_ACTION, formatDuration, parseUnifiedDiff, splitConclusion, type LineRow } from './transcriptModel'

const refreshProjectNow = vi.hoisted(() => vi.fn(async () => {}))
const requestCheckConnection = vi.hoisted(() => vi.fn())
vi.mock('@/store/connectAiStore', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/connectAiStore')>()),
  requestCheckConnection,
}))
vi.mock('@/store/liveSync', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/liveSync')>()),
  refreshProjectNow,
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiRevert: vi.fn(async () => ({ ok: true })),
  checkAiConnection: vi.fn(),
  fetchAiHistory: vi.fn(async () => ({ sessions: [], total: 0 })),
}))

// 草稿 / 账本存后端（ADR 0132）：助手面板挂载会对账一次，账本读成功才放开发送——这里换成同语义的替身后端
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

const panel = (): PanelObject =>
  ({
    id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75,
    fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75,
    name: 'Fig1', script: '/tmp/figs/fig1.py', overrides: [],
  }) as unknown as PanelObject

const T0 = 1_756_000_000_000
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
  status: 'done',
  changed: false,
  diff: '',
  startedAt: T0,
  finishedAt: T0 + 18_000,
  ...over,
})

const DIFF = [
  '--- fig1.py (修改前)',
  '+++ fig1.py (修改后)',
  '@@ -41,3 +41,4 @@',
  ' fig, ax = plt.subplots()',
  '-ax.set_yscale("linear")',
  '+ax.set_yscale("log")',
  '+ax.yaxis.set_major_formatter(f)',
  ' ax.legend()',
  '',
].join('\n')

let root: Root | undefined
let host: HTMLDivElement
const start = vi.fn(async () => {})
const writeText = vi.fn(async () => {})

async function mount(sessions: AiSession[]) {
  if (root) {
    await act(async () => root?.unmount())
    root = undefined
  }
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_assistant_transcript')
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [panel()] } }) as never)
  useSelectionStore.setState({ ids: ['p1'] } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({ sessions, start } as never)
  host = document.createElement('div')
  document.body.appendChild(host)
  const mountedRoot = createRoot(host)
  root = mountedRoot
  await act(async () => {
    mountedRoot.render(
      <TooltipProvider>
        <AssistantPanel />
      </TooltipProvider>,
    )
  })
  for (let i = 0; i < 20; i++) await act(async () => Promise.resolve()) // 账本对账
}

const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const qa = <T extends Element = HTMLElement>(sel: string) => Array.from(host.querySelectorAll<T>(sel))

const realStart = useAiStore.getState().start
beforeEach(() => {
  localStorage.clear()
  setCurrentProjectId('pa')
  document.body.innerHTML = ''
  start.mockReset()
  start.mockImplementation(async () => {})
  writeText.mockClear()
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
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
  root = undefined
  useAiStore.setState({ start: realStart } as never)
  vi.useRealTimers()
})

describe('用户消息与助手回答分开（§6.1）', () => {
  it('用户消息是右对齐气泡；助手回答不装卡，正文 type-reading', async () => {
    await mount([session({ entries: [{ kind: 'message', text: '已把 y 轴改成对数刻度。' }] })])
    const user = q('[data-ai-user]')!
    expect(user.className).toContain('items-end')
    expect(user.textContent).toContain('把图例移到左上角')
    // 转录里一张卡都没有：一轮不再是一张卡，回答直接坐在面板上
    expect(q('[data-ai-transcript] [data-card]')).toBeNull()
    const p = q('[data-ai-markdown] p')!
    expect(p.className).toContain('type-reading')
    // 轮次节奏由列表容器给：轮 16、项 8
    expect(q('[data-ai-transcript]')!.className).toContain('[--turn-gap:16px]')
    expect(q('[data-ai-session]')!.className).toContain('gap-(--item-gap)')
  })

  it('超过 3 行的提示词折叠，可展开 / 收起；3 行以内不摆折叠钮', async () => {
    const long = ['第一行', '第二行', '第三行', '第四行'].join('\n')
    await mount([session({ prompt: long }), session({ id: 's2', prompt: '短的一句' })])
    const folds = qa<HTMLButtonElement>('[data-ai-user-fold]')
    expect(folds).toHaveLength(1)
    const text = qa('[data-ai-user]')[0].querySelector('p')!
    expect(text.className).toContain('line-clamp-3')
    await act(async () => folds[0].click())
    expect(folds[0].getAttribute('aria-expanded')).toBe('true')
    expect(text.className).not.toContain('line-clamp-3')
  })

  it('右栏变窄后软换行超过 3 行：重新量，摆出折叠钮（Codex #827 P2）', async () => {
    const observers: ResizeObserverCallback[] = []
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(cb: ResizeObserverCallback) {
          observers.push(cb)
        }
        observe() {}
        disconnect() {}
      },
    )
    try {
      await mount([session({ prompt: '一句很长但没有换行的话' })])
      expect(q('[data-ai-user-fold]')).toBeNull()
      const p = q('[data-ai-user] p')!
      Object.defineProperty(p, 'scrollHeight', { configurable: true, value: 120 })
      Object.defineProperty(p, 'clientHeight', { configurable: true, value: 60 })
      await act(async () => observers.forEach((cb) => cb([], {} as ResizeObserver)))
      expect(q('[data-ai-user-fold]')).not.toBeNull()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('复制：写进剪贴板，图标换 ✓，1.2s 后换回', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    await mount([session()])
    const copy = q<HTMLButtonElement>('[data-ai-user-copy]')!
    await act(async () => copy.click())
    expect(writeText).toHaveBeenCalledWith('把图例移到左上角')
    expect(copy.dataset.copied).toBe('true')
    await act(async () => {
      vi.advanceTimersByTime(COPIED_MS + 10)
    })
    expect(copy.dataset.copied).toBeUndefined()
  })

  it('重新发送：按那一轮的原话再发一次，不动输入框里的草稿', async () => {
    await mount([session()])
    await act(async () => q<HTMLButtonElement>('[data-ai-resend]')!.click())
    expect(start).toHaveBeenCalledTimes(1)
    expect((start.mock.calls[0] as unknown as [{ prompt: string }])[0].prompt).toBe('把图例移到左上角')
  })

  it('同一个脚本正在跑时，重新发送不可点（与发送钮同一条判据）', async () => {
    await mount([session({ status: 'running', finishedAt: undefined })])
    expect(q<HTMLButtonElement>('[data-ai-resend]')!.disabled).toBe(true)
  })
})

describe('过程：环境行（§6.2）', () => {
  const steps = [
    { kind: 'thinking' as const, text: '先看一眼脚本', at: T0 + 1000 },
    { kind: 'action' as const, text: '$ python fig1.py', at: T0 + 7000 },
    { kind: 'action' as const, text: '✎ Edit fig1.py', at: T0 + 8800 },
    { kind: 'message' as const, text: '改好了', at: T0 + 9000 },
  ]

  it('完成后折成一行「已思考 Ns · N 步」，耗时来自条目到达时刻', async () => {
    await mount([session({ entries: steps })])
    const toggle = q('[data-ai-process-toggle]')!
    expect(toggle.textContent).toBe(
      `${ai('process.thought', { duration: formatDuration(6000) })} · ${ai('panel.processSteps', { count: 2 })}`,
    )
    expect(toggle.querySelector('.text-shimmer')).toBeNull()
  })

  it('展开后每步一行，耗时右对齐；动作行可再展开看完整参数', async () => {
    await mount([session({ entries: steps })])
    await act(async () => q<HTMLButtonElement>('[data-ai-process-toggle]')!.click())
    const rows = qa('[data-ai-step]')
    expect(rows.map((r) => r.dataset.aiStep)).toEqual(['thinking', 'action', 'action'])
    expect(rows[1].textContent).toContain(formatDuration(1800))
    expect(rows[2].textContent).toContain(formatDuration(200))
    const stepToggle = rows[1].querySelector<HTMLButtonElement>('[data-ai-step-toggle]')!
    expect(stepToggle.getAttribute('aria-expanded')).toBe('false')
    await act(async () => stepToggle.click())
    expect(stepToggle.getAttribute('aria-expanded')).toBe('true')
    expect(rows[1].querySelector('[data-reveal] pre')!.textContent).toBe('python fig1.py')
  })

  it('store 自己给条目盖到达时刻、给会话盖结束时刻：经 appendDelta / finish 走一遍，耗时照样说得出', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: false })
    vi.setSystemTime(T0)
    await mount([session({ status: 'running', finishedAt: undefined })])
    await act(async () => useAiStore.getState().appendDelta('s1', 'thinking', '想一想'))
    vi.setSystemTime(T0 + 6000)
    await act(async () => useAiStore.getState().appendDelta('s1', 'action', '$ python fig1.py'))
    vi.setSystemTime(T0 + 8000)
    await act(async () => {
      useAiStore.getState().finish({ session: 's1', status: 'done', changed: false, diff: '' })
    })
    expect(q('[data-ai-process-toggle]')!.textContent).toBe(
      `${ai('process.thought', { duration: formatDuration(6000) })} · ${ai('panel.processSteps', { count: 1 })}`,
    )
    expect(q('[data-ai-turn-meta]')!.textContent).toContain(formatDuration(8000))
  })

  it('没有到达时刻（旧数据）就不说耗时，不编一个数', async () => {
    await mount([session({ entries: [{ kind: 'thinking', text: '想一想' }] })])
    expect(q('[data-ai-process-toggle]')!.textContent).toBe(ai('process.thoughtNoTime'))
  })

  it('进行中：那一行是最新一步原位替换，带亮带', async () => {
    await mount([
      session({ status: 'running', finishedAt: undefined, entries: steps.slice(0, 2) }),
    ])
    const toggle = q('[data-ai-process-toggle]')!
    const live = toggle.querySelector('.text-shimmer')!
    expect(live.textContent).toBe(`${ai('panel.stepRan')} python fig1.py`)
    // 中止钮上那圈轨道只在跑的时候有
    expect(q('[data-ai-orbit]')).toBeTruthy()
  })

  it('跑着的一轮转成失败：同一组过程就地展开（Codex #827 P2）', async () => {
    await mount([session({ status: 'running', finishedAt: undefined, entries: steps.slice(0, 2) })])
    expect(q('[data-ai-process-toggle]')!.getAttribute('aria-expanded')).toBe('false')
    await act(async () => {
      useAiStore.setState({
        sessions: [session({ status: 'failed', error: 'boom', entries: steps.slice(0, 2) })],
      } as never)
    })
    expect(q('[data-ai-process-toggle]')!.getAttribute('aria-expanded')).toBe('true')
  })

  it('失败的一轮：最后一组过程自动展开，失败说明是 danger Notice + 重试', async () => {
    await mount([
      session({ status: 'failed', error: 'ValueError: no positive values', entries: steps.slice(0, 2) }),
    ])
    expect(q('[data-ai-process-toggle]')!.getAttribute('aria-expanded')).toBe('true')
    const notice = q('[data-ai-error="session"]')!
    expect(notice.dataset.notice).toBe('danger')
    expect(notice.textContent).toContain('ValueError')
    await act(async () => notice.querySelector<HTMLButtonElement>('[data-ai-retry]')!.click())
    expect(start).toHaveBeenCalledTimes(1)
  })
})

describe('只读窗口（ADR 0181）', () => {
  it('发送不发起（窗口里的 override 可能是旧的，会成为改图助手的上下文）：记住，编辑权放开后才发', async () => {
    const { setWindowHold, useDocumentStore } = await import('@/store/documentStore')
    const { heldEntryCount, takeWindowEntries } = await import('@/store/documentRestore')
    await mount([])
    const box = q<HTMLTextAreaElement>('[data-ai-input]')!
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setter.call(box, '加粗线条')
      box.dispatchEvent(new Event('input', { bubbles: true }))
    })
    setWindowHold({ role: 'yielded', docId: useDocumentStore.getState().documentId })
    try {
      await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
      expect(start).not.toHaveBeenCalled()
      expect(heldEntryCount()).toBe(1)
      const entries = takeWindowEntries()
      setWindowHold(null)
      await act(async () => entries.run())
      expect(start).toHaveBeenCalledTimes(1)
    } finally {
      setWindowHold(null)
    }
  })
})

describe('发送失败（§6.7）', () => {
  it('是 danger Notice，带「重试」；重试按原话再发', async () => {
    start.mockImplementationOnce(async () => {
      throw new Error('boom')
    })
    await mount([])
    const box = q<HTMLTextAreaElement>('[data-ai-input]')!
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setter.call(box, '加粗线条')
      box.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    const notice = q('[data-ai-error="send"]')!
    expect(notice.dataset.notice).toBe('danger')
    await act(async () => notice.querySelector<HTMLButtonElement>('[data-ai-retry]')!.click())
    expect(start).toHaveBeenCalledTimes(2)
    expect((start.mock.calls[1] as unknown as [{ prompt: string }])[0].prompt).toBe('加粗线条')
    expect(q('[data-ai-error="send"]')).toBeNull()
  })

  it('一句话「没有发出去 · 原因」+「重试」：HTTP 状态 / 稳定码 / 诊断引用折在「详情」里，不再只显示 HTTP 500', async () => {
    start.mockImplementationOnce(async () => {
      throw new ApiError('HTTP 500', 500, { code: 'upstream_timeout' }, 'ref-3f9a')
    })
    await mount([])
    const box = q<HTMLTextAreaElement>('[data-ai-input]')!
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setter.call(box, '加粗线条')
      box.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    const notice = q('[data-ai-error="send"]')!
    // 正文：一句话，原因是通用原因（后端只给了裸状态码），状态码不在正文里
    expect(notice.textContent).toContain(`${ai('panel.sendFailed')} · ${ai('panel.sendFailedReason')}`)
    expect(notice.textContent).not.toContain('HTTP 500')
    // 一个主动作：重试
    expect(notice.querySelectorAll('[data-ai-retry]')).toHaveLength(1)
    // 详情默认折叠；展开才见状态 / 稳定码 / 诊断引用
    expect(notice.querySelector('[data-notice-detail]')).toBeNull()
    await act(async () => notice.querySelector<HTMLButtonElement>('[data-notice-detail-toggle]')!.click())
    const detail = notice.querySelector('[data-notice-detail]')!.textContent!
    expect(detail).toContain('HTTP 500')
    expect(detail).toContain('upstream_timeout')
    expect(detail).toContain('ref ref-3f9a')
  })

  it('图的文件找不到了（ai_panel_file_missing）：一句话 + 主按钮「刷新项目」，不给只会再 404 的「重试」', async () => {
    start.mockImplementationOnce(async () => {
      throw new ApiError('HTTP 404', 404, { code: 'ai_panel_file_missing', params: {} })
    })
    await mount([])
    const box = q<HTMLTextAreaElement>('[data-ai-input]')!
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setter.call(box, '加粗线条')
      box.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    const notice = q('[data-ai-error="send"]')!
    expect(notice.textContent).toContain(t('backend.ai_panel_file_missing', { ns: 'errors' }))
    expect(notice.textContent).not.toContain('HTTP 404')
    expect(notice.querySelector('[data-ai-retry]')).toBeNull()
    const refresh = notice.querySelector<HTMLButtonElement>('[data-ai-refresh-project]')!
    expect(refresh.textContent).toBe(t('topbar.refreshProject', { ns: 'workspace' }))
    await act(async () => refresh.click())
    expect(refreshProjectNow).toHaveBeenCalledTimes(1)
    expect(start).toHaveBeenCalledTimes(1)
    expect(q('[data-ai-error="send"]')).toBeNull()
  })

  it('发送失败钉在那一张图上：换到别的图就不摆它的重试，回来照常重试原处（Codex #827 P1）', async () => {
    start.mockImplementationOnce(async () => {
      throw new Error('boom')
    })
    await mount([])
    const box = q<HTMLTextAreaElement>('[data-ai-input]')!
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    await act(async () => {
      setter.call(box, '加粗线条')
      box.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    const first = (start.mock.calls[0] as unknown as [{ scope: string }])[0]
    expect(first.scope).toBe('figure')
    // 失败之后选了另一张图：那条失败与它的「重试」不跟过去（否则会把 p1 的话改到 p2 上）
    await act(async () => {
      useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [...s.doc.objects, { ...panel(), id: 'p2', fileId: 'fig2.pdf' }] } }) as never)
      useSelectionStore.setState({ ids: ['p2'] } as never)
    })
    expect(q('[data-ai-error="send"]')).toBeNull()
    // 回到 p1：失败还在，重试发往 p1
    await act(async () => useSelectionStore.setState({ ids: ['p1'] } as never))
    await act(async () => q('[data-ai-error="send"]')!.querySelector<HTMLButtonElement>('[data-ai-retry]')!.click())
    expect((start.mock.calls[1] as unknown as [{ panelId: string }])[0].panelId).toBe('p1')
  })
})

describe('会话失败的重试', () => {
  it('连接地址打开的是网页（agent_html_response）：一句话 + 主按钮「检查连接」，不给只会再失败的重试', async () => {
    requestCheckConnection.mockClear()
    await mount([session({ status: 'failed', error: 'agent_html_response' })])
    const notice = q('[data-ai-error="session"]')!
    expect(notice.textContent).not.toContain(ai('notice.taskRejected'))
    expect(notice.querySelector('[data-ai-retry]')).toBeNull()
    const btn = notice.querySelector<HTMLButtonElement>('[data-ai-check-connection]')!
    expect(btn.textContent).toContain(ai('notice.checkConnection'))
    expect(notice.textContent).toContain(ai('notice.conn.unreachable', { name: 'Codex' }))
    await act(async () => btn.click())
    expect(requestCheckConnection).toHaveBeenCalledTimes(1)
  })

  it('兄弟面板（同一脚本的另一张图）发起的失败轮次：看得到，但不给重试（Codex #827 P1）', async () => {
    await mount([session({ status: 'failed', error: 'boom', panelId: 'p-sibling' })])
    expect(q('[data-ai-error="session"]')).not.toBeNull()
    expect(q('[data-ai-error="session"] [data-ai-retry]')).toBeNull()
  })

  it('按那一轮自己的目标重发（元素 / gid），不跟着此刻的作用范围（Codex #827 P1）', async () => {
    await mount([
      session({ status: 'failed', error: 'boom', scope: 'element', gid: 'g7', target: '图例' }),
    ])
    await act(async () => q('[data-ai-error="session"] [data-ai-retry]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    const call = (start.mock.calls[0] as unknown as [{ scope: string; gid: string | null; label: string | null }])[0]
    expect(call.scope).toBe('element')
    expect(call.gid).toBe('g7')
    expect(call.label).toBe('图例')
  })
})

describe('任务结局（TAF Phase 3c）：只翻译 task.outcome', () => {
  const status = () => q('[data-ai-status]')!.textContent
  const unmet = [
    { constraint_id: 'data.unchanged', reason_code: 'data_changed' },
    { constraint_id: 'axis.range', reason_code: 'out_of_range' },
  ]
  const task = (outcome: NonNullable<AiSession['task']>['outcome'], withUnmet = false): AiSession['task'] => ({
    task_type: 'edit_figure',
    outcome,
    ...(withUnmet ? { unmet } : {}),
  })
  const openDetail = async () => {
    await act(async () => q('[data-notice-detail-toggle]')!.click())
    return q('[data-notice-detail]')!.textContent ?? ''
  }

  it('无 task 的 done / failed：状态行与卡片与改动前逐字一致', async () => {
    await mount([
      session({ id: 'a', changed: true, diff: DIFF }),
      session({ id: 'b', changed: false }),
      session({ id: 'c', status: 'failed', error: 'boom' }),
    ])
    const rows = qa('[data-ai-status]').map((e) => e.textContent)
    expect(rows).toEqual([ai('session.doneChanged'), ai('session.doneNoChange'), t('status.failed', { ns: 'ai' })])
    expect(qa('[data-ai-task-outcome]')).toHaveLength(0)
    expect(qa('[data-ai-error="session"]')).toHaveLength(1)
    expect(q('[data-ai-error="session"]')!.dataset.notice).toBe('danger')
  })

  it('completed + changed：状态行说「数据核对一致」，不出结局卡', async () => {
    await mount([session({ changed: true, diff: DIFF, task: task('completed') })])
    expect(status()).toBe(ai('session.taskVerified'))
    expect(q('[data-ai-task-outcome]')).toBeNull()
    expect(q('[data-ai-error="session"]')).toBeNull()
  })

  const withTask = (outcome: NonNullable<AiSession['task']>['outcome']) =>
    task(outcome) as NonNullable<AiSession['task']>

  it('自动修正过：completed 的状态行带上修正次数；没修正（0 / 老后端没有字段）照旧', async () => {
    await mount([
      session({ id: 'a', changed: true, diff: DIFF, task: { ...withTask('completed'), corrections: 1 } }),
      session({ id: 'b', changed: true, diff: DIFF, task: { ...withTask('completed'), corrections: 0 } }),
      session({ id: 'c', changed: true, diff: DIFF, task: task('completed') }),
    ])
    expect(qa('[data-ai-status]').map((e) => e.textContent)).toEqual([
      ai('session.taskVerifiedCorrected', { count: 1 }),
      ai('session.taskVerified'),
      ai('session.taskVerified'),
    ])
  })

  it('正在自动修正：运行中的状态行换成「正在自动修正」；没有阶段时仍是「正在修改脚本」', async () => {
    await mount([
      session({ id: 'a', status: 'running', task: { ...withTask(null), phase: 'correcting' } }),
      session({ id: 'b', status: 'running', task: task(null) }),
    ])
    expect(qa('[data-ai-status]').map((e) => e.textContent)).toEqual([
      ai('session.correcting'),
      ai('session.running'),
    ])
  })

  it('partial：warn 卡（不是 danger 失败卡）+ 状态行 + 详情列出 unmet id', async () => {
    await mount([session({ changed: true, diff: DIFF, task: task('partial', true) })])
    expect(status()).toBe(ai('session.taskPartial'))
    const card = q('[data-ai-task-outcome="partial"]')!
    expect(card.dataset.notice).toBe('warn')
    expect(card.textContent).toContain(ai('notice.taskPartial'))
    expect(q('[data-ai-error="session"]')).toBeNull()
    expect(qa('[data-notice="danger"]')).toHaveLength(0)
    const detail = await openDetail()
    expect(detail.startsWith(`${ai('notice.unmetHeading')}\ndata.unchanged\naxis.range`)).toBe(true)
  })

  it('done + partial 即使带着 error 文本也不进 danger 失败卡', async () => {
    await mount([session({ changed: true, diff: DIFF, error: 'stale', task: task('partial') })])
    expect(q('[data-ai-error="session"]')).toBeNull()
    expect(q('[data-ai-task-outcome="partial"]')!.dataset.notice).toBe('warn')
  })

  it('failed + changed：danger 卡、无重试按钮（回滚在 diff 卡上），详情列出 unmet id', async () => {
    await mount([session({ changed: true, diff: DIFF, task: task('failed', true) })])
    expect(status()).toBe(ai('session.taskFailedChanged'))
    const card = q('[data-ai-task-outcome="failed"]')!
    expect(card.dataset.notice).toBe('danger')
    expect(card.textContent).toContain(ai('notice.taskFailedChanged'))
    expect(card.querySelector('button:not([data-notice-detail-toggle])')).toBeNull()
    expect(q('[data-ai-error="session"]')).toBeNull()
    expect(q('[data-ai-diff]')).not.toBeNull()
    expect(await openDetail()).toContain('data.unchanged')
  })

  it('status failed + outcome failed + 未改动：正文是 taskRejected，错误码与 unmet 进详情，仍可重试', async () => {
    await mount([session({ status: 'failed', changed: false, error: 'plan_rejected', task: task('failed', true) })])
    expect(status()).toBe(ai('session.taskRejected'))
    const card = q('[data-ai-error="session"]')!
    expect(card.dataset.aiTaskOutcome).toBe('failed')
    expect(card.textContent).toContain(ai('notice.taskRejected'))
    expect(card.querySelector('[data-ai-retry]')).not.toBeNull()
    const detail = await openDetail()
    expect(detail).toContain('plan_rejected')
    expect(detail).toContain('axis.range')
  })

  it('AI 这一侧没跑成（agent_network）+ outcome failed：说具体原因，不说「没通过写回前检查」；原始码只在详情，主按钮「检查连接」', async () => {
    await mount([session({ status: 'failed', changed: false, error: 'agent_network', task: task('failed', true) })])
    expect(status()).toBe(ai('status.failed'))
    const card = q('[data-ai-error="session"]')!
    expect(card.textContent).toContain(ai('notice.conn.unreachable', { name: 'Codex' }))
    expect(card.textContent).not.toContain(ai('notice.taskRejected'))
    expect(card.textContent).not.toContain('agent_network')
    expect(card.dataset.aiTaskOutcome).toBeUndefined()
    // 连不上：重试只会再失败，主按钮是「检查连接」（AGENT_ERROR_ACTION）
    expect(card.querySelector('[data-ai-check-connection]')).not.toBeNull()
    expect(card.querySelector('[data-ai-retry]')).toBeNull()
    expect(await openDetail()).toContain('agent_network')
  })

  it('凭据无效（agent_auth）：主按钮「检查连接」；不认识的 agent_* / executor_error:* 落到通用的「AI 运行出错」', async () => {
    requestCheckConnection.mockClear()
    await mount([
      session({ id: 'a', status: 'failed', changed: false, error: 'agent_auth', task: task('failed') }),
    ])
    const card = q('[data-ai-error="session"]')!
    expect(card.textContent).toContain(ai('notice.conn.unauthorized', { name: 'Codex' }))
    expect(card.querySelector('[data-ai-retry]')).toBeNull()
    // 密钥不对：不让用户去「检查」，直接去重填密钥（表单聚焦密钥框）
    expect(card.querySelector('[data-ai-check-connection]')).toBeNull()
    const refill = card.querySelector<HTMLButtonElement>('[data-ai-conn-action="refill_key"]')!
    expect(refill.textContent).toContain(ai('notice.refillKey'))
    await act(async () => refill.click())
    expect(requestCheckConnection).toHaveBeenCalledWith('key')
    for (const error of ['agent_something_new', 'executor_error:KeyError']) {
      await mount([session({ id: 'b', status: 'failed', changed: false, error, task: task('failed') })])
      const c = q('[data-ai-error="session"]')!
      expect(c.textContent).toContain(ai('sessionError.agent_internal'))
      expect(c.textContent).not.toContain(error)
    }
  })

  it('Tavotto Agent（内置 AI）连接类失败：没有密钥可重填、没有地址可改、不给「检查连接」——一句话 + 「换个 AI」（改用自己的 Key）', async () => {
    useAiStore.setState({
      caps: connectCapsOf([connection('tavotto-agent', { label: 'Tavotto Agent', hosted: true } as never)]),
      connection: 'tavotto-agent',
    } as never)
    for (const error of ['agent_auth', 'agent_network', 'agent_quota']) {
      await mount([session({ id: error, status: 'failed', changed: false, error, task: task('failed') })])
      const card = q('[data-ai-error="session"]')!
      expect(card.textContent).toContain(ai('notice.conn.hosted', { name: 'Tavotto Agent' }))
      expect(card.querySelector('[data-ai-conn-action="switch_ai"]')!.textContent).toContain(ai('notice.switchAi'))
      for (const sel of ['[data-ai-check-connection]', '[data-ai-conn-action="refill_key"]', '[data-ai-conn-action="edit_address"]', '[data-ai-retry]']) {
        expect(card.querySelector(sel), sel).toBeNull()
      }
    }
  })

  describe('「检查连接」调 /check（Key 连接）', () => {
    const check = vi.mocked(checkAiConnection)
    const probe = (reason: string | null) => ({ checked: true, protocol: null, requested: null, switched: false, reason, reasons: {} }) as never
    const setup = async (result: Partial<AiConnectResult> | (() => Promise<never>)) => {
      requestCheckConnection.mockClear()
      check.mockReset()
      typeof result === 'function' ? check.mockImplementation(result) : check.mockResolvedValue({ ok: true, ...result } as AiConnectResult)
      useAiStore.setState({
        caps: connectCapsOf([connection('deepseek', { state: 'error', error: 'endpoint_unusable' }), connection('openai')]),
        connection: 'deepseek',
        loadCaps: vi.fn(async () => {}),
      } as never)
      await mount([session({ status: 'failed', changed: false, error: 'agent_network', task: task('failed') })])
      return q('[data-ai-error="session"]')!
    }
    const btn = (sel: string) => q<HTMLButtonElement>(`[data-ai-error="session"] ${sel}`)
    const settle = async () => {
      for (let i = 0; i < 5; i++) await act(async () => Promise.resolve())
    }

    it('连不上：一句话带连接名；点「检查连接」发 /check、不去开表单；通了 → 「连接正常了」+ 主按钮换回「重试」', async () => {
      const card = await setup({ connection: connection('deepseek'), probe: probe(null) })
      expect(card.textContent).toContain(ai('notice.conn.unreachable', { name: 'deepseek' }))
      await act(async () => btn('[data-ai-check-connection]')!.click())
      await settle()
      expect(check).toHaveBeenCalledWith('deepseek')
      expect(requestCheckConnection).not.toHaveBeenCalled()
      expect(q('[data-ai-error="session"]')!.textContent).toContain(ai('notice.connectionOk'))
      expect(btn('[data-ai-check-connection]')).toBeNull()
      expect(btn('[data-ai-retry]')).not.toBeNull()
    })

    it('检查中按钮转圈禁用；仍不通且是额度 → 「额度用完了」+ 「换个 AI」（点它开「连接一个 AI」）', async () => {
      let release!: () => void
      await setup(
        () =>
          new Promise((r) => {
            release = () =>
              r({ ok: true, connection: connection('deepseek', { state: 'error', error: 'endpoint_unusable', error_reason: 'quota' }), probe: probe('quota') } as never)
          }),
      )
      await act(async () => void btn('[data-ai-check-connection]')!.click())
      expect(btn('[data-ai-check-connection]')!.disabled).toBe(true)
      expect(btn('[data-ai-check-connection]')!.getAttribute('aria-busy')).toBe('true')
      await act(async () => release())
      await settle()
      expect(q('[data-ai-error="session"]')!.textContent).toContain(ai('notice.conn.quota', { name: 'deepseek' }))
      expect(btn('[data-ai-check-connection]')).toBeNull()
      expect(btn('[data-ai-retry]')).toBeNull()
      const sw = btn('[data-ai-conn-action="switch_ai"]')!
      expect(sw.textContent).toContain(ai('notice.switchAi'))
      await act(async () => sw.click())
      expect(useConnectAiStore.getState().open).toBe(true)
      useConnectAiStore.setState({ open: false })
    })

    it('请求没到后端：落成「连不上这个地址」+ 「改地址」（打开编辑表单、聚焦地址），不停在检查中', async () => {
      await setup(async () => {
        throw new Error('offline')
      })
      await act(async () => btn('[data-ai-check-connection]')!.click())
      await settle()
      expect(q('[data-ai-error="session"]')!.textContent).toContain(ai('notice.conn.unreachable', { name: 'deepseek' }))
      expect(btn('[data-ai-check-connection]')).toBeNull()
      const edit = btn('[data-ai-conn-action="edit_address"]')!
      expect(edit.textContent).toContain(ai('notice.editAddress'))
      await act(async () => edit.click())
      expect(requestCheckConnection).toHaveBeenCalledWith('url')
    })
  })

  it('失败卡主按钮按错误码表走：每个码一条（检查连接 / 重试）', async () => {
    for (const [error, action] of Object.entries(AGENT_ERROR_ACTION)) {
      await mount([session({ id: 'e-' + error, status: 'failed', changed: false, error, task: task('failed') })])
      const card = q('[data-ai-error="session"]')!
      const check = card.querySelector('[data-ai-conn-action]')
      const retry = card.querySelector('[data-ai-retry]')
      if (action === 'check_connection') {
        expect(check, error).not.toBeNull()
        expect(retry, error).toBeNull()
      } else {
        expect(check, error).toBeNull()
        expect(retry, error).not.toBeNull()
      }
    }
  })

  it('completed + 没改动：有意说「已完成，脚本没有变化」，不说「核对一致」（没写回就没有渲染层核对）', async () => {
    await mount([session({ status: 'done', changed: false, task: task('completed') })])
    expect(status()).toBe(ai('session.doneNoChange'))
    expect(status()).not.toBe(ai('session.taskVerified'))
    expect(qa('[data-ai-task-outcome]')).toHaveLength(0)
  })

  it('未知 / null / needs_input 结局：原逻辑不变', async () => {
    await mount([
      session({ id: 'a', changed: true, diff: DIFF, task: task(null) }),
      session({ id: 'b', changed: true, diff: DIFF, task: task('needs_input') }),
      session({ id: 'c', changed: true, diff: DIFF, task: task('weird' as never) }),
    ])
    expect(qa('[data-ai-status]').map((e) => e.textContent)).toEqual(Array(3).fill(ai('session.doneChanged')))
    expect(qa('[data-ai-task-outcome]')).toHaveLength(0)
  })
})

describe('从数据出图的一轮（TAF Phase 5c）', () => {
  const dataSession = (over: Partial<AiSession> = {}): AiSession =>
    session({
      id: 'df-1',
      agent: 'tavotto',
      agentLabel: 'Tavotto',
      prompt: '画 y 随 x 的变化',
      script: '',
      panelId: null,
      fileId: null,
      target: 'data/standard.csv',
      task: { task_type: 'data_to_figure', outcome: 'completed', unmet: [], script: 'data/standard.py' },
      ...over,
    })
  const status = () => q('[data-ai-status]')!.textContent
  const meta = () => q('[data-ai-turn-meta]')!.textContent ?? ''

  it('进行中：状态行是「正在读取数据并出图」，执行者是品牌名', async () => {
    await mount([
      dataSession({ status: 'running', finishedAt: undefined, task: { task_type: 'data_to_figure', outcome: null } }),
    ])
    expect(status()).toBe(ai('session.dataFigureRunning'))
    expect(meta()).toContain(PRODUCT_NAME)
    expect(q('[data-ai-user]')!.textContent).toContain('画 y 随 x 的变化')
  })

  it('completed：状态行带脚本名，没有卡、没有 diff', async () => {
    await mount([dataSession({ changed: true })])
    expect(status()).toBe(ai('session.dataFigureDone', { script: 'data/standard.py' }))
    expect(qa('[data-ai-task-outcome]')).toHaveLength(0)
    expect(q('[data-ai-error="session"]')).toBeNull()
    expect(q('[data-ai-diff]')).toBeNull()
  })

  it('partial：warn 卡（一句话）+ 详情列 unmet id，不是 danger', async () => {
    await mount([
      dataSession({
        changed: true,
        task: {
          task_type: 'data_to_figure',
          outcome: 'partial',
          script: 'data/standard.py',
          unmet: [{ constraint_id: 'data.rows', reason_code: 'non_numeric' }],
        },
      }),
    ])
    expect(status()).toBe(ai('session.dataFigurePartial', { script: 'data/standard.py' }))
    const card = q('[data-ai-task-outcome="partial"]')!
    expect(card.dataset.notice).toBe('warn')
    expect(card.textContent).toContain(ai('notice.dataFigurePartial'))
    expect(qa('[data-notice="danger"]')).toHaveLength(0)
    await act(async () => q('[data-notice-detail-toggle]')!.click())
    expect(q('[data-notice-detail]')!.textContent).toContain('data.rows')
  })

  it('needs_input：warn 卡教用户点名 x 和 y 列，有 preview 时给出例子', async () => {
    await mount([
      dataSession({
        task: { task_type: 'data_to_figure', outcome: 'needs_input', unmet: [], preview: { x: '温度', y: ['压力'] } },
      }),
    ])
    expect(status()).toBe(ai('session.dataFigureNeedsInput'))
    const card = q('[data-ai-task-outcome="needs_input"]')!
    expect(card.dataset.notice).toBe('warn')
    expect(card.textContent).toContain(ai('notice.dataFigureNeedsInputExample', { x: '温度', y: '压力' }))
    expect(q('[data-ai-diff]')).toBeNull()
  })

  it('needs_input 没有 preview：只教点名，不带例子', async () => {
    await mount([dataSession({ task: { task_type: 'data_to_figure', outcome: 'needs_input', unmet: [] } })])
    expect(q('[data-ai-task-outcome="needs_input"]')!.textContent).toContain(ai('notice.dataFigureNeedsInput'))
  })

  it('failed：现有失败卡，正文就是 error；没有「写回前检查」的措辞，也没有重试', async () => {
    await mount([
      dataSession({
        status: 'failed',
        error: '数据文件不存在',
        task: { task_type: 'data_to_figure', outcome: 'failed', unmet: [] },
      }),
    ])
    const card = q('[data-ai-error="session"]')!
    expect(card.textContent).toContain('数据文件不存在')
    expect(card.textContent).not.toContain(ai('notice.taskRejected'))
    expect(card.querySelector('[data-ai-retry]')).toBeNull()
    expect(status()).toBe(ai('status.failed'))
  })

  it('failed 但文件已写（task.script 在）：状态行说已生成，danger 卡说清楚，不出重试', async () => {
    await mount([
      dataSession({
        status: 'done',
        changed: true,
        error: '核对没通过',
        task: {
          task_type: 'data_to_figure',
          outcome: 'failed',
          script: 'data/standard.py',
          unmet: [{ constraint_id: 'data.voltage_mV', reason_code: 'data_mismatch' }],
        },
      }),
    ])
    expect(status()).toBe(ai('session.dataFigureFailedWritten', { script: 'data/standard.py' }))
    const card = q('[data-ai-task-outcome="failed"]')!
    expect(card.dataset.notice).toBe('danger')
    expect(card.textContent).toContain(ai('notice.dataFigureFailedWritten'))
    expect(q('[data-ai-error="session"]')).toBeNull()
    expect(q('[data-ai-retry]')).toBeNull()
    await act(async () => q('[data-notice-detail-toggle]')!.click())
    expect(q('[data-notice-detail]')!.textContent).toContain('data.voltage_mV')
  })

  it('结果不确定：warn 卡 + 「查询结果」；点它调 reconcileDataFigure；不是失败卡', async () => {
    const reconcile = vi.fn(async () => {})
    useAiStore.setState({ reconcileDataFigure: reconcile } as never)
    await mount([
      dataSession({
        status: 'failed',
        unconfirmed: true,
        requestId: 'rid-1',
        task: { task_type: 'data_to_figure', outcome: null, unmet: [] },
      }),
    ])
    useAiStore.setState({ reconcileDataFigure: reconcile } as never)
    const card = q('[data-ai-data-figure-unconfirmed]')!
    expect(card.dataset.notice).toBe('warn')
    expect(card.textContent).toContain(ai('notice.dataFigureUnconfirmed'))
    expect(q('[data-ai-error="session"]')).toBeNull()
    expect(q('[data-ai-retry]')).toBeNull()
    expect(status()).toBe(ai('session.dataFigureUnconfirmed'))
    await act(async () => q('[data-ai-data-figure-reconcile]')!.click())
    expect(reconcile).toHaveBeenCalledWith('df-1')
  })

  it('没有选中任何图时，这一轮照样显示在对话里（它不属于任何面板）', async () => {
    await mount([dataSession({ changed: true })])
    await act(async () => useSelectionStore.setState({ ids: [] } as never))
    expect(q('[data-ai-transcript]')).not.toBeNull()
    expect(qa('[data-ai-session]')).toHaveLength(1)
  })
})

describe('改了脚本 = 显著卡（§6.2 / §6.4）', () => {
  it('文件头：已修改 · 文件名 · +N −N；回滚在文件头里', async () => {
    await mount([session({ changed: true, diff: DIFF })])
    const card = q('[data-ai-diff]')!
    expect(card.textContent).toContain(ai('diff.edited'))
    expect(card.textContent).toContain('fig1.py')
    expect(card.querySelector('[data-ai-diff-counts]')!.textContent).toBe('+2−1')
    // 转录里不再有游离的那颗回滚钮：唯一的一颗在卡头里
    expect(qa('[data-ai-revert]')).toHaveLength(1)
    await act(async () => card.querySelector<HTMLButtonElement>('[data-ai-revert]')!.click())
    expect(vi.mocked(aiRevert)).toHaveBeenCalledWith('s1', null)
    // 回滚之后会话不再算「改了脚本」，卡随之撤下
    expect(q('[data-ai-diff]')).toBeNull()
  })

  it('行：增删各自的行号与变更条，hunk 之前的未改动行数，字级高亮', async () => {
    await mount([session({ changed: true, diff: DIFF })])
    const rows = qa('[data-diff-row]')
    expect(rows.map((r) => r.dataset.diffRow)).toEqual(['gap', 'ctx', 'del', 'add', 'add', 'ctx'])
    expect(rows[0].textContent).toBe(ai('diff.unchanged', { count: 40 }))
    expect(rows[2].textContent).toContain('42')
    expect(rows[3].textContent).toContain('42')
    expect(rows[4].textContent).toContain('43')
    expect(rows[2].querySelector('[data-diff-word]')!.textContent).toBe('linear')
    expect(rows[3].querySelector('[data-diff-word]')!.textContent).toBe('log')
  })

  it('文件头可收起 / 展开行', async () => {
    await mount([session({ changed: true, diff: DIFF })])
    const toggle = q<HTMLButtonElement>('[data-ai-diff-toggle]')!
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    await act(async () => toggle.click())
    expect(qa('[data-diff-row]')).toHaveLength(0)
  })

  it('复制补丁：整段 diff 进剪贴板', async () => {
    await mount([session({ changed: true, diff: DIFF })])
    await act(async () => q<HTMLButtonElement>('[data-ai-diff-copy]')!.click())
    expect(writeText).toHaveBeenCalledWith(DIFF)
  })
})

describe('parseUnifiedDiff', () => {
  it('两段 hunk 之间的间隔由旧行号算出；无逗号的 hunk 头按 1 行', () => {
    const rows = parseUnifiedDiff(
      ['@@ -1 +1 @@', '-a', '+b', '@@ -10,2 +10,2 @@', ' x', '-y', '+z', ''].join('\n'),
    )
    expect(rows.map((r) => (r.kind === 'gap' ? `gap${r.count}` : `${r.kind}${r.no}`))).toEqual([
      'del1',
      'add1',
      'gap8',
      'ctx10',
      'del11',
      'add11',
    ])
  })

  it('hunk 里以「--」开头的删除行不是文件头', () => {
    const rows = parseUnifiedDiff(['--- a.py', '+++ a.py', '@@ -1,1 +1,1 @@', '--- old', '+++ new', ''].join('\n'))
    expect(rows.map((r) => r.kind)).toEqual(['del', 'add'])
  })

  // 前后缀按 UTF-16 码元比：𝛼/𝛽、😀/🙀 共用高代理位，𝐀(U+1D400)/🐀(U+1F400) 共用低代理位——边界不得落在代理对中间
  const LONE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/
  const pieces = (oldLine: string, newLine: string) => {
    const rows = parseUnifiedDiff(['@@ -1 +1 @@', `-${oldLine}`, `+${newLine}`, ''].join('\n')) as LineRow[]
    return rows.map((r) => {
      expect(r.pair).toBeDefined()
      const [a, b] = r.pair!
      return [r.text.slice(0, a), r.text.slice(a, b), r.text.slice(b)]
    })
  }
  it.each([
    ['x = 𝛼 + 1', 'x = 𝛽 + 1', [['x = ', '𝛼', ' + 1'], ['x = ', '𝛽', ' + 1']]],
    ['label="😀 ok"', 'label="🙀 ok"', [['label="', '😀', ' ok"'], ['label="', '🙀', ' ok"']]],
    ['a = "𝐀"', 'a = "🐀"', [['a = "', '𝐀', '"'], ['a = "', '🐀', '"']]],
    ['f(👨‍👩‍👧)', 'f(👨‍👩‍👦)', [['f(', '👨‍👩‍👧', ')'], ['f(', '👨‍👩‍👦', ')']]],
  ])('字级高亮的边界不劈开字：%s → %s', (oldLine, newLine, expected) => {
    const got = pieces(oldLine, newLine)
    for (const piece of got.flat()) expect(LONE.test(piece)).toBe(false)
    expect(got).toEqual(expected)
  })
})

describe('代码块（§6.3）', () => {
  let mroot: Root
  let mhost: HTMLDivElement
  const render = async (text: string, streaming = false) => {
    mhost = document.createElement('div')
    document.body.appendChild(mhost)
    mroot = createRoot(mhost)
    await act(async () => mroot.render(<TooltipProvider><Markdown text={text} streaming={streaming} /></TooltipProvider>))
  }
  afterEach(async () => {
    await act(async () => mroot?.unmount())
  })

  it('有语言标签、语法色、复制（✓ 后换回）', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    await render('```python\nfrom x import y\nax.set_yscale("log")  # note\n```')
    const block = mhost.querySelector<HTMLElement>('[data-ai-code]')!
    expect(block.dataset.aiCode).toBe('python')
    expect(block.className).toContain('rounded-lg')
    expect(block.className).not.toMatch(/\bborder\b/)
    const kinds = Array.from(block.querySelectorAll<HTMLElement>('[data-syntax]')).map((s) => s.dataset.syntax)
    expect(kinds).toEqual(expect.arrayContaining(['keyword', 'function', 'string', 'comment']))
    expect(block.querySelectorAll('[data-code-line]')).toHaveLength(2)
    const copy = block.querySelector<HTMLButtonElement>('[data-ai-code-copy]')!
    await act(async () => copy.click())
    expect(writeText).toHaveBeenCalledWith('from x import y\nax.set_yscale("log")  # note')
    expect(copy.dataset.copied).toBe('true')
    await act(async () => {
      vi.advanceTimersByTime(COPIED_MS + 10)
    })
    expect(copy.dataset.copied).toBeUndefined()
  })

  it('没写语言的围栏块也是代码块（此前落进了行内代码的样式）', async () => {
    await render('```\nprint(1)\n```')
    const block = mhost.querySelector<HTMLElement>('[data-ai-code]')!
    expect(block.dataset.aiCode).toBe('plain')
    expect(block.querySelector('[data-syntax="builtin"]')!.textContent).toBe('print')
  })

  it('流式时代码块不被逐词切开（整块交给高亮），正文照样逐词', async () => {
    await render('正文 words\n\n```python\nx = 1\n```', true)
    expect(mhost.querySelectorAll(`[data-ai-code] .${STREAM_WORD_CLASS}`)).toHaveLength(0)
    expect(mhost.querySelectorAll(`p .${STREAM_WORD_CLASS}`).length).toBeGreaterThan(0)
  })

  it('行内代码 box-decoration-clone；链接 accent（助手转录的例外）', async () => {
    await render('用 `ax.set_yscale` 见 [文档](https://matplotlib.org)')
    expect(mhost.querySelector('code')!.className).toContain('box-decoration-clone')
    expect(mhost.querySelector('[data-ai-link]')!.className).toContain('text-accent')
  })
})

describe('任务历史是弹层（§6.6）', () => {
  it('点历史钮：弹出历史列表，对话流仍在原处', async () => {
    await mount([session()])
    await act(async () => {
      q<HTMLButtonElement>('[data-ai-history-trigger]')!.click()
      await new Promise<void>((r) => setTimeout(r, 0))
    })
    expect(document.querySelector('[data-ai-history]')).toBeTruthy()
    expect(vi.mocked(fetchAiHistory)).toHaveBeenCalled()
    // 弹层不在面板子树里（portal），面板里的转录没有被一层盖住
    expect(host.contains(document.querySelector('[data-ai-history]'))).toBe(false)
    expect(q('[data-ai-transcript]')).toBeTruthy()
    await act(async () => document.querySelector<HTMLButtonElement>('[data-ai-history-close]')!.click())
    expect(document.querySelector('[data-ai-history]')).toBeNull()
  })
})

describe('思考小球（ADR 0165）', () => {
  const orbOf = (sel: string) => q(sel)!.querySelector<HTMLCanvasElement>('canvas[data-thinking-orb]')!
  const running = (entries: AiSession['entries']) => session({ status: 'running', finishedAt: undefined, entries })

  it('进行中：组首小球按最新一步换形态——思考 breathing、运行脚本 solving、其余动作 composing', async () => {
    await mount([running([{ kind: 'thinking', text: '先看一眼脚本', at: T0 + 1000 }])])
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrb).toBe('breathing')
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrbTone).toBe('live')

    await mount([running([{ kind: 'action', text: '$ python fig1.py', at: T0 + 1000 }])])
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrb).toBe('solving')

    await mount([running([{ kind: 'action', text: '✎ Edit fig1.py', at: T0 + 1000 }])])
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrb).toBe('composing')
  })

  it('结束后仍是小球（settled）：纯思考是 breathing，动过手是 listening', async () => {
    await mount([session({ entries: [{ kind: 'thinking', text: '想一想', at: T0 + 1000 }] })])
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrb).toBe('breathing')
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrbTone).toBe('settled')

    await mount([
      session({
        entries: [
          { kind: 'thinking', text: '想一想', at: T0 + 1000 },
          { kind: 'action', text: '$ python fig1.py', at: T0 + 2000 },
        ],
      }),
    ])
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrb).toBe('listening')
    expect(orbOf('[data-ai-process-toggle]').dataset.thinkingOrbTone).toBe('settled')
  })

  it('发出后还没回第一个字：状态行前一颗 connecting；一有过程输出就交给过程行', async () => {
    await mount([running([])])
    expect(orbOf('[data-ai-awaiting-first]').dataset.thinkingOrb).toBe('connecting')
    await mount([running([{ kind: 'thinking', text: '想一想', at: T0 + 1000 }])])
    expect(q('[data-ai-awaiting-first]')).toBeNull()
    await mount([session({ entries: [] })])
    expect(q('[data-ai-awaiting-first]')).toBeNull()
  })
})

describe('改完只留三样（2026-12-22 用户）', () => {
  const LONG = '图例已移到右下角。\n\n**导出：**\n\n- 已导出文件 `Fig1.pdf`\n- 保存在 `/tmp/figs/Fig1.pdf`'
  const done = (over: Partial<AiSession> = {}) =>
    session({
      status: 'done',
      changed: true,
      diff: '-a\n+b',
      stage: { step: 'verify', round: 1 },
      entries: [
        { kind: 'message', text: '我先看一下脚本。', at: 1000 },
        { kind: 'action', text: '✎ Edit fig1.py', at: 2000 },
        { kind: 'message', text: LONG, at: 3000 },
      ],
      ...over,
    } as Partial<AiSession>)
  const finished = () => q('[data-ai-finished]')

  it('只露结论、改动卡与一行状态；其余点开才看得到', async () => {
    await mount([done()])
    const turn = q('[data-ai-session]')!
    const outside = [...turn.children].filter((c) => !c.hasAttribute('data-ai-finished')).map((c) => c.textContent).join('')
    expect(outside).toContain('图例已移到右下角。')
    for (const s of ['我先看一下脚本', '已导出文件', '保存在']) expect(outside).not.toContain(s)
    expect(turn.querySelector('[data-ai-diff]')).not.toBeNull()
    expect(turn.querySelector('[data-ai-edit-steps]')).toBeNull()
    const toggle = q('[data-ai-finished-toggle]')!
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    await act(async () => (toggle as HTMLButtonElement).click())
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    for (const s of ['我先看一下脚本', '已导出文件', '保存在']) expect(finished()!.textContent).toContain(s)
    expect(finished()!.querySelector('[data-ai-trace]')).not.toBeNull()
  })

  it('只回答没改、失败：回答照常完整显示', async () => {
    await mount([done({ changed: false, diff: '' })])
    expect(finished()).toBeNull()
    expect(q('[data-ai-session]')!.textContent).toContain('已导出文件')
  })

  it('splitConclusion：标题略过、冒号引子连下一段、有代码围栏不拆', () => {
    expect(splitConclusion('## 结果\n\n改好了。\n\n其余')).toEqual({ lead: '改好了。', rest: '其余' })
    expect(splitConclusion('改了两处：\n\n- a\n- b\n\n其余')).toEqual({ lead: '改了两处：\n\n- a\n- b', rest: '其余' })
    const code = '改好了。\n\n```py\na\n\nb\n```'
    expect(splitConclusion(code)).toEqual({ lead: code, rest: '' })
    expect(splitConclusion('一句')).toEqual({ lead: '一句', rest: '' })
  })
})
