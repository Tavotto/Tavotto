/**
 * 改图助手的确认卡（ADR 0248 §五）：卡上的字照定稿；只有点按钮才回答；刷新（重新挂载）后按服务端的卡画回来；
 * 画布上出画面的那一步与确认时带的是同一张图的出图描述；没等到确认原地说明。过程行用人话写工具名、「取工具」那步不显示。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { answerAiConfirm, ApiError, fetchAiConfirm, renderAiConfirm, type AiConfirmCard } from '@/lib/api'
import { buildReviewRender } from '@/lib/reviewRender'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useAgentConfirmStore } from '@/store/agentConfirmStore'
import { useDocumentStore } from '@/store/documentStore'
import type { AiSession } from '@/store/aiStore'
import { Turn } from './Transcript'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchAiConfirm: vi.fn(),
  renderAiConfirm: vi.fn(async () => ({ ok: true })),
  answerAiConfirm: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/lib/reviewRender', () => ({ buildReviewRender: vi.fn(() => ({ original: { figure_id: 'Fig1.pdf' } })) }))

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const card = (over: Partial<AiConfirmCard> = {}): AiConfirmCard => ({
  id: 'cf_1',
  session: 's1',
  kind: 'share',
  view: { title: '组图' },
  figure: { object_id: 'p1', panel_id: 'Fig1.pdf' },
  preview: true,
  needs_preview: false,
  ...over,
})

const session = (over: Partial<AiSession> = {}): AiSession =>
  ({
    id: 's1',
    project: null,
    agent: 'claude',
    agentLabel: 'Tavotto Agent',
    prompt: '分享这张图',
    script: '/tmp/fig1.py',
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
  }) as AiSession

let root: Root
let host: HTMLDivElement

async function mount(s: AiSession = session()) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <Turn session={s} onResend={() => {}} onRetry={() => {}} canResend canRetry />
      </TooltipProvider>,
    )
  })
}

const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const click = async (sel: string) => {
  await act(async () => {
    q<HTMLButtonElement>(sel)!.click()
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  useAgentConfirmStore.setState({ cards: {}, notices: {} })
  useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [{ id: 'p1', type: 'panel' }] } }) as never)
  vi.mocked(fetchAiConfirm).mockResolvedValue({ card: card() })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('改图助手的确认卡', () => {
  it('分享卡：定稿文字、画面、两个按钮；只有点了才回答，回答带同一张图的出图描述', async () => {
    await mount()
    const el = q('[data-ai-confirm="share"]')!
    for (const text of ['为这张图生成审阅链接？', '标题：组图', '只上传画面，脚本和数据不出本机。拿到链接的人都能看到。', '生成链接', '暂不生成']) {
      expect(el.textContent).toContain(text)
    }
    expect(q('[data-ai-confirm-preview]')).not.toBeNull()
    expect(host.textContent).toContain('等待你确认')
    expect(host.querySelector('.text-shimmer')).toBeNull()
    expect(answerAiConfirm).not.toHaveBeenCalled()
    await click('[data-ai-confirm-yes]')
    expect(buildReviewRender).toHaveBeenLastCalledWith('p1')
    expect(answerAiConfirm).toHaveBeenCalledWith('s1', null, {
      card_id: 'cf_1',
      answer: 'yes',
      render: { original: { figure_id: 'Fig1.pdf' } },
    })
  })

  it('等确认时不收起：卡可见，不画三步清单，不扫光', async () => {
    await mount(
      session({
        changed: true,
        stage: { step: 'edit', round: 1 },
        entries: [{ kind: 'action', text: '✎ edit_file fig1.py', at: 1 }],
      } as Partial<AiSession>),
    )
    expect(q('[data-ai-confirm="share"]')).not.toBeNull()
    expect(q('[data-ai-finished]')).toBeNull()
    expect(q('[data-ai-edit-steps]')).toBeNull()
    expect(q('[data-ai-status]')!.textContent).toBe('等待你确认')
    expect(host.querySelector('.text-shimmer')).toBeNull()
  })

  it('画面没出好时不能同意：先按这张图交出图描述', async () => {
    vi.mocked(fetchAiConfirm)
      .mockResolvedValueOnce({ card: card({ preview: false, needs_preview: true }) })
      .mockResolvedValue({ card: card() })
    await mount()
    expect(renderAiConfirm).toHaveBeenCalledTimes(1)
    expect(vi.mocked(renderAiConfirm).mock.calls[0][2]).toMatchObject({ card_id: 'cf_1', render: { original: { figure_id: 'Fig1.pdf' } } })
  })

  it('回复卡给出全文；变量卡看不到值的页面不能同意；拒绝只发 no', async () => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({
      card: card({ kind: 'reply', view: { author: '林老师', body: '改好了' }, figure: undefined, preview: false }),
    })
    await mount()
    expect(host.textContent).toContain('把这条回复发给林老师？')
    expect(host.textContent).toContain('改好了')
    await click('[data-ai-confirm-no]')
    expect(answerAiConfirm).toHaveBeenCalledWith('s1', null, { card_id: 'cf_1', answer: 'no' })
    act(() => root.unmount())
    host.remove()

    vi.mocked(fetchAiConfirm).mockResolvedValue({
      card: card({ kind: 'env', view: { names: ['A'] }, figure: undefined, preview: false }),
    })
    await mount()
    expect(host.textContent).toContain('为这个项目的脚本设置环境变量？')
    expect(q<HTMLButtonElement>('[data-ai-confirm-yes]')!.disabled).toBe(true)
    expect(q('[data-ai-confirm-why]')!.textContent).toBe('这次操作是在另一个浏览器里发起的。请回到那里确认，也可以在这里取消。')
    // 变量名照样列出，值不给
    expect([...host.querySelectorAll('[data-ai-confirm] li')].map((li) => li.textContent)).toEqual(['A=已隐藏'])
  })

  it('没等到确认：原地一行说明', async () => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    await mount()
    await act(async () => useAgentConfirmStore.getState().onHint('s1', null, 'timeout', 'share'))
    expect(q('[data-ai-confirm-notice]')!.textContent).toBe('等待确认超过 10 分钟，已自动取消，没有发送任何内容。如仍需要，请重新告诉助手。')
    await act(async () => useAgentConfirmStore.getState().onHint('s1', null, 'timeout', 'env'))
    expect(q('[data-ai-confirm-notice]')!.textContent).toBe('等待确认超过 10 分钟，已自动取消，没有做任何改动。如仍需要，请重新告诉助手。')
  })

  it('过程行写工具的人话名字，「取工具」那步不显示', async () => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    await mount(
      session({
        status: 'done',
        entries: [
          { kind: 'action', text: '✎ more_tools ok', at: 1 },
          { kind: 'action', text: '✎ share_review ok', at: 2 },
        ],
      } as Partial<AiSession>),
    )
    await click('[data-ai-process-toggle]')
    expect(host.textContent).toContain('生成审阅链接')
    expect(host.textContent).not.toContain('more_tools')
    expect(host.textContent).not.toContain('share_review')
  })

  it('状态行：做成了才写对外动作；任务没成不写', async () => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    await mount(session({ status: 'done', task: { outward: ['review_shared'] } } as never))
    expect(host.textContent).toContain('已完成，生成了审阅链接')
    expect(host.textContent).not.toContain('脚本没有变化')
  })

  it.each(['failed', 'timeout', 'cancelled'])('发出去之后任务 %s：说明已经发出，不当作完成', async (status) => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    // 改过脚本的失败轮也一样：不收成一行，提示留在外面
    await mount(session({ status, changed: true, task: { outward: ['reply_sent'] } } as never))
    expect(q('[data-ai-finished]')).toBeNull()
    expect([...host.querySelectorAll('[data-ai-sent-but-failed]')].map((p) => p.textContent)).toEqual([
      '回复已经发出，但任务没有全部完成。无需重复发送。',
    ])
    expect(host.textContent).not.toContain('已完成')
    expect(answerAiConfirm).not.toHaveBeenCalled()
  })

  it('原有步骤也写人话名字；排版与运行参数、运行参数与导出各有一句状态', async () => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    const done = (task: Record<string, unknown>) =>
      session({ status: 'done', task, entries: [{ kind: 'action', text: '✎ read_file ok', at: 1 }] } as never)
    await mount(done({ layout_written: true, run_settings_written: true }))
    await click('[data-ai-process-toggle]')
    expect(host.textContent).toContain('读取文件')
    expect(host.textContent).not.toContain('read_file')
    expect(host.textContent).toContain('已完成，修改了排版和运行参数')
    act(() => root.unmount())
    host.remove()
    await mount(done({ run_settings_written: true, exports: [{ dir: '/tmp', files: ['a.pdf'], failed: [] }] }))
    expect(host.textContent).toContain('已完成，修改了运行参数，导出了文件')
  })

  it('画布在确认前改过：卡收起，原地说明没有发送', async () => {
    vi.mocked(answerAiConfirm).mockResolvedValueOnce({ ok: true, outcome: 'changed' })
    await mount()
    await click('[data-ai-confirm-yes]')
    expect(q('[data-ai-confirm]')).toBeNull()
    expect(q('[data-ai-confirm-notice]')!.textContent).toBe('确认之前画布有改动，所以没有上传。如仍需要，请重新告诉助手。')
  })

  it('画面出不来：原地说明没有发送', async () => {
    vi.mocked(fetchAiConfirm)
      .mockResolvedValueOnce({ card: card({ preview: false, needs_preview: true }) })
      .mockResolvedValue({ card: null })
    vi.mocked(renderAiConfirm).mockResolvedValueOnce({ ok: false })
    await mount()
    expect(q('[data-ai-confirm-notice]')!.textContent).toBe('没能生成要上传的画面，所以没有上传。请重新告诉助手，再试一次。')
  })

  it('图不在当前画布上：卡里说明、不能同意；切回那个画布后自动接着出画面', async () => {
    useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [] } }) as never)
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: card({ preview: false, needs_preview: true }) })
    await mount()
    expect(q('[data-ai-confirm-why]')!.textContent).toBe('这张图不在当前画布上。请先打开它所在的画布，再确认。')
    expect(q<HTMLButtonElement>('[data-ai-confirm-yes]')!.disabled).toBe(true)
    expect(renderAiConfirm).not.toHaveBeenCalled()
    vi.mocked(fetchAiConfirm).mockResolvedValueOnce({ card: card({ preview: false, needs_preview: true }) }).mockResolvedValue({ card: card() })
    await act(async () => {
      useDocumentStore.setState((st) => ({ doc: { ...st.doc, objects: [{ id: 'p1', type: 'panel' }] } }) as never)
    })
    expect(renderAiConfirm).toHaveBeenCalledTimes(1)
    expect(q('[data-ai-confirm-why]')).toBeNull()
    expect(q<HTMLButtonElement>('[data-ai-confirm-yes]')!.disabled).toBe(false)
  })

  it('别的浏览器里点同意被拒：原因写在卡里', async () => {
    vi.mocked(answerAiConfirm).mockRejectedValueOnce(new ApiError('x', 403, { code: 'ai_confirm_other_page' }))
    await mount()
    await click('[data-ai-confirm-yes]')
    expect(q('[data-ai-confirm-why]')!.textContent).toBe('这次操作是在另一个浏览器里发起的。请回到那里确认，也可以在这里取消。')
    // 那句话说「也可以在这里取消」：取消按钮必须还点得动
    expect(q<HTMLButtonElement>('[data-ai-confirm-no]')!.disabled).toBe(false)
  })

  it('失败只写「未完成」，不露原因码；只用过对外工具的任务不摆读改脚本的清单', async () => {
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    await mount(
      session({
        stage: { step: 'read', round: 1 },
        entries: [{ kind: 'action', text: '✎ share_review error: changed', at: 1 }],
      } as Partial<AiSession>),
    )
    expect(host.textContent).toContain('生成审阅链接 · 未完成')
    expect(host.textContent).not.toContain('changed')
    expect(host.textContent).not.toContain('读脚本')
    expect(host.textContent).not.toContain('正在修改脚本')
    act(() => root.unmount())
    host.remove()
    await mount(
      session({
        stage: { step: 'read', round: 1 },
        entries: [{ kind: 'action', text: '✎ read_file ok', at: 1 }],
      } as Partial<AiSession>),
    )
    expect(host.textContent).toContain('读脚本')
  })
})
