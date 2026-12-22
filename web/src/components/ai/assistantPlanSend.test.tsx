/**
 * 改图助手发送时「先出修改方案卡还是照旧改脚本」的接线（ADR 0206 PR 4）：判据本身在 `lib/assistantPlanRoute.test.ts`，
 * 方案状态机在 `store/changePlanAssistant.test.ts`；这里钉组件这一半——发送真的走了哪条路、输入框与后端草稿是否清掉、
 * 用户的原话是否出现在对话里、同步被拒时是否原样落回改脚本路径（一个字不丢）、方案在生成时发送被锁。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import '@/hooks/useServerEvents' // 注册会话收尾提示（setAiSettledNotifier）
import { aiRun, ApiError, createChangePlan, EngineError, fetchAiRequest, fetchAiSession, getChangePlan, getChangePlanRelayOpen, supersedeChangePlan } from '@/lib/api'
import { __resetWriteStampForTests } from '@/lib/aiDraft'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { setCurrentProjectId } from '@/lib/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAiStore } from '@/store/aiStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiRun: vi.fn(),
  fetchAiRequest: vi.fn(),
  fetchAiSession: vi.fn(),
  createChangePlan: vi.fn(),
  getChangePlan: vi.fn(),
  getChangePlanRelayOpen: vi.fn(),
  supersedeChangePlan: vi.fn(),
}))

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root | null = null
let host: HTMLDivElement

const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root!.render(
      <TooltipProvider>
        <AssistantPanel />
      </TooltipProvider>,
    )
  })
  await settle() // 草稿是异步从后端读回来的
}
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const qa = (sel: string) => [...host.querySelectorAll<HTMLElement>(sel)]
const input = () => q<HTMLTextAreaElement>('[data-ai-input]')!
const typeText = async (text: string) => {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(input(), text)
    input().dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const click = async (el: Element | null) => {
  expect(el, '要点的按钮不在').toBeTruthy()
  await act(async () => (el as HTMLElement).click())
}
const settle = async () => {
  for (let i = 0; i < 20; i++) await act(async () => Promise.resolve())
}

const panelOf = (fileId: string, id: string): PanelObject =>
  ({
    id, type: 'panel', x: 0, y: 0, w: 100, h: 75,
    fileId, fileKind: 'pdf', nativeW: 100, nativeH: 75,
    name: fileId, script: `${id}.py`, overrides: [],
  }) as unknown as PanelObject

let be: ReturnType<typeof createDraftBackend>

beforeEach(async () => {
  __resetWriteStampForTests() // 每条用例都是「新开的页面」：写入戳下限从 0 起步
  be = createDraftBackend()
  globalThis.fetch = (async (url: unknown, init?: RequestInit) =>
    be.handle(String(url), init) ?? new Response('{}')) as typeof fetch
  localStorage.clear()
  setCurrentProjectId('pa')
  vi.mocked(aiRun).mockReset()
  vi.mocked(fetchAiRequest).mockReset()
  vi.mocked(fetchAiRequest).mockRejectedValue(new TypeError('down')) // 默认读不到：还原出的未确认提交自动收尾时保持未确认（各用例按需改写）
  vi.mocked(createChangePlan).mockReset().mockResolvedValue({ plan_id: 'pl1', state: 'running' })
  vi.mocked(getChangePlan).mockReset().mockResolvedValue({ plan_id: 'pl1', state: 'running', phase: 'model' })
  vi.mocked(getChangePlanRelayOpen).mockReset().mockResolvedValue(false)
  useChangePlanStore.getState().clear()
  vi.mocked(fetchAiSession).mockReset()
  vi.mocked(fetchAiSession).mockRejectedValue(new ApiError('nf', 404, {})) // 后端明确没有详情：凭摘要往下走
  useUiStore.setState({ status: null, confirm: null, elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({
    sessions: [], submissions: {}, scope: 'figure',
    caps: capsOf([agentCaps()], { change_plan_enabled: true }), agent: 'codex', models: {}, efforts: {},
  })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_ai_draft')
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [panelOf('Fig1.pdf', 'p1'), panelOf('Fig2.pdf', 'p2'), { ...panelOf('Fig3.pdf', 'p3'), script: 'p1.py' } as PanelObject] } }) as never)
  useSelectionStore.setState({ ids: ['p1'] } as never)
})
afterEach(async () => {
  if (root) await act(async () => root!.unmount())
  root = null
  document.body.innerHTML = ''
})


const NEEDS_SCRIPT = {
  plan_id: 'pl1',
  state: 'ready',
  code: 'change_plan_empty',
  plan: {
    id: 'pl1', version: 1, source: 'assistant', base: { target: 'Fig1.pdf', fingerprint: 'x' }, base_patches: [], candidate_patches: [],
    groups: [], unhandled: [{ comment_id: 'a1', reason: 'needs_script' }], preview: { before: '/b.png', after: '/a.png' },
  },
} as never

const sendText = async (text: string) => {
  await mount()
  await typeText(text)
  await click(q('[data-ai-send="send"]'))
  await settle()
}

describe('发送路由', () => {
  it('默认（开关开）：走方案路径——带原话与图，不起改脚本会话；原话出现在对话里；模型回话前只一行「想一想…」不画方案卡（聊天不闪卡）；发送即清空输入框与后端草稿', async () => {
    await sendText('把线条加粗')
    expect(aiRun).not.toHaveBeenCalled()
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(vi.mocked(createChangePlan).mock.calls[0][0]).toMatchObject({ source: 'assistant', id: 'Fig1.pdf', instruction: '把线条加粗', patches: [] })
    expect(input().value).toBe('')
    expect(be.draft('pa', 'Fig1.pdf')).toBeUndefined()
    expect(q('[data-change-plan-user]')?.textContent).toBe('把线条加粗')
    expect(q('[data-change-plan-thinking]')).toBeTruthy()
    expect(q('[data-change-plan-card]')).toBeNull()
  })

  it('发送即清空：方案还在生成时输入框与后端草稿已经空了，落定后仍是空的', async () => {
    vi.mocked(getChangePlan).mockResolvedValue({
      plan_id: 'pl1', state: 'ready',
      plan: { id: 'pl1', version: 1, source: 'assistant', base: { target: 'Fig1.pdf', fingerprint: 'x' }, base_patches: [], candidate_patches: [],
        groups: [{ key: 'g1', label: 'x', comment_id: 'a1', atomic: false, changes: [], boxes: { after: [] } }], unhandled: [], preview: { before: '/b.png', after: '/a.png' } },
    } as never)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      await mount()
      await typeText('把线条加粗')
      await click(q('[data-ai-send="send"]'))
      await settle()
      expect(input().value).toBe('')
      expect(be.draft('pa', 'Fig1.pdf')).toBeUndefined()
      await act(async () => void vi.advanceTimersByTimeAsync(1500))
      await settle()
    } finally {
      vi.useRealTimers()
    }
    expect(input().value).toBe('')
    expect(be.draft('pa', 'Fig1.pdf')).toBeUndefined()
  })

  it('发送后立刻输入第二条：输入框里只有第二条（不拼接第一条），第一条原话留在方案卡 / 对话里', async () => {
    await sendText('把纵轴换成对数坐标')
    expect(input().value).toBe('')
    await typeText('标题字号调小一点')
    expect(input().value).toBe('标题字号调小一点')
    expect(q('[data-change-plan-user]')?.textContent).toBe('把纵轴换成对数坐标')
  })

  it('方案在生成：发送被锁（同一张图一次一份），不会起第二个任务', async () => {
    await sendText('把线条加粗')
    await typeText('再加粗一点')
    expect(q<HTMLButtonElement>('[data-ai-send]')!.disabled).toBe(true)
    expect(createChangePlan).toHaveBeenCalledOnce()
  })

  const generatingEntry = (over: Partial<PlanEntry>): PlanEntry => {
    const d = useDocumentStore.getState()
    return {
      key: 'g1', from: 'assistant', instruction: '把标题改大', pj: 'pa', panelId: 'p1', fileId: 'Fig1.pdf', source: { fileId: 'Fig1.pdf', script: 'p1.py' },
      documentId: d.documentId, loadSeq: d.loadSeq, canvasId: d.activeCanvasId, createdAt: 1, status: 'generating', planId: 'pl1', unchecked: {}, drafts: {},
      request: { instruction: '把标题改大', mode: 'script' }, comments: [], commentCount: 0, ...over,
    }
  }

  it('脚本方案在生成：发送不锁——补一句话并入当前修改（调 supersede、同一张卡），不再创建新方案、不起改脚本会话；发送即清空输入框', async () => {
    vi.mocked(supersedeChangePlan).mockReset().mockResolvedValue({ plan_id: 'pl2', state: 'running' })
    useChangePlanStore.setState({ entries: { g1: generatingEntry({}) }, order: ['g1'] })
    await mount()
    await typeText('再加图例')
    expect(q<HTMLButtonElement>('[data-ai-send]')!.disabled).toBe(false)
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(supersedeChangePlan).toHaveBeenCalledOnce()
    expect(vi.mocked(supersedeChangePlan).mock.calls[0]).toMatchObject(['pl1', { instruction: '再加图例', id: 'Fig1.pdf' }])
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).not.toHaveBeenCalled()
    expect(useChangePlanStore.getState().order).toEqual(['g1'])
    expect(useChangePlanStore.getState().entries.g1).toMatchObject({ planId: 'pl2', instruction: '把标题改大；再加图例' })
    expect(input().value).toBe('')
  })

  it('脚本方案在停止中：发送仍锁（后端不收停止之后的追加）', async () => {
    useChangePlanStore.setState({ entries: { g1: generatingEntry({ stopping: true }) }, order: ['g1'] })
    await mount()
    await typeText('再加图例')
    expect(q<HTMLButtonElement>('[data-ai-send]')!.disabled).toBe(true)
  })

  it('审阅来源的脚本方案在生成：发送仍锁（后端只收助手来源的追加）', async () => {
    useChangePlanStore.setState({ entries: { g1: generatingEntry({ from: undefined }) }, order: ['g1'] })
    await mount()
    await typeText('再加图例')
    expect(q<HTMLButtonElement>('[data-ai-send]')!.disabled).toBe(true)
  })

  it('开关关着（ai.change_plan.enabled = false）：照旧改脚本，一次 run，没有方案请求', async () => {
    useAiStore.setState({ caps: capsOf([agentCaps()], { change_plan_enabled: false }) })
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await sendText('把线条加粗')
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
    expect(q('[data-change-plan-user]')).toBeNull()
  })

  it.each(['change_plan_no_connection', 'change_plan_native_unsupported', 'change_plan_not_editable'])(
    '同步被拒（%s）：落回改脚本路径，同一句话、草稿照旧由账本清，没有留下方案卡',
    async (code) => {
      vi.mocked(createChangePlan).mockRejectedValue(new EngineError('x', '', code, ''))
      vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
      await sendText('把线条加粗')
      expect(aiRun).toHaveBeenCalledOnce()
      expect((vi.mocked(aiRun).mock.calls[0][0] as { prompt: string }).prompt).toBe('把线条加粗')
      expect(q('[data-change-plan-turn]')).toBeNull()
    },
  )

  it('整条指令都要改脚本：方案出来后自动续走现有改脚本路径（同一句话），对话里只留一行灰字', async () => {
    vi.mocked(getChangePlan).mockResolvedValue(NEEDS_SCRIPT)
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    // 脚本方案（PR 6）这条路不适用时落回现有的直接改脚本（脚本方案本身见 scriptPlanCard / changePlanScript 的测试）
    vi.mocked(createChangePlan).mockImplementation(async (b) => {
      if (b.mode === 'script') throw new EngineError('x', '', 'change_plan_script_unsupported', '')
      return { plan_id: 'pl1', state: 'running' }
    })
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      await mount()
      await typeText('把数据换成对数坐标')
      await click(q('[data-ai-send="send"]'))
      await settle()
      await act(async () => void vi.advanceTimersByTimeAsync(1500))
      await settle()
    } finally {
      vi.useRealTimers()
    }
    expect(aiRun).toHaveBeenCalledOnce()
    expect((vi.mocked(aiRun).mock.calls[0][0] as { prompt: string }).prompt).toBe('把数据换成对数坐标')
    expect(q('[data-change-plan-handoff]')).toBeTruthy()
    expect(q('[data-change-plan-user]')).toBeNull() // 气泡由改脚本那一轮自己画，不重复
    expect(qa('[data-ai-user]')).toHaveLength(1)
    expect(qa('[data-ai-user]')[0].textContent).toContain('把数据换成对数坐标')
  })

  it('附了参考图：照旧改脚本（结构化调用只有文字）', async () => {
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await mount()
    await typeText('照这张图的风格')
    // 模拟输入框里有一张参考图（上传结果已落定）
    const { useAiAttachStore, attachTargetKey } = await import('@/store/aiAttachStore')
    useAiAttachStore.setState({
      byTarget: { [attachTargetKey('pa', 'Fig1.pdf')]: [{ key: 'k1', serverId: 'srv1', kind: 'image', name: 'a.png', ext: 'png', status: 'ready' } as never] },
    } as never)
    await settle()
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
  })

  it('A 图发起、切到 B 图并在 B 的输入框里写了字：A 的方案落定时不清 B 的输入框', async () => {
    useChangePlanStore.getState().clear()
    vi.mocked(getChangePlan).mockResolvedValueOnce({ plan_id: 'pl1', state: 'running', phase: 'model' }).mockResolvedValue(NEEDS_SCRIPT)
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      await mount()
      await typeText('A 的指令')
      await click(q('[data-ai-send="send"]'))
      await settle()
      await act(async () => useSelectionStore.setState({ ids: ['p2'] } as never))
      await settle()
      await typeText('B 的草稿')
      await act(async () => void vi.advanceTimersByTimeAsync(2600)) // A 的方案落定（整条要改脚本，续走）
      await settle()
    } finally {
      vi.useRealTimers()
    }
    expect(input().value).toBe('B 的草稿')
  })

  it('A 发起 → 切 B → 切回 A 写新稿：编辑序号不复用，A 落定时不清这份没提交的新稿', async () => {
    useChangePlanStore.getState().clear()
    vi.mocked(getChangePlan).mockResolvedValueOnce({ plan_id: 'pl1', state: 'running', phase: 'model' }).mockResolvedValue(NEEDS_SCRIPT)
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      await mount()
      await typeText('A 的指令')
      await click(q('[data-ai-send="send"]'))
      await settle()
      await act(async () => useSelectionStore.setState({ ids: ['p2'] } as never))
      await settle()
      await act(async () => useSelectionStore.setState({ ids: ['p1'] } as never))
      await settle()
      await typeText('A 的新稿')
      await act(async () => void vi.advanceTimersByTimeAsync(2600))
      await settle()
    } finally {
      vi.useRealTimers()
    }
    expect(input().value).toBe('A 的新稿')
  })
})

describe('自动接力打开时，原本直写脚本的入口也先出方案卡（ADR 0243 §七 28）', () => {
  // 助手面板发送时才问接力状态（后端核对内置 AI 与服务器预算）；这里直接桩后端的答复
  const LONG = '把标题改成加粗。' + '再说明一下。'.repeat(500) // 约 3000 字：超过图内方案的 2000 字上限

  it('超过 2000 字：接力打开 → 直接出脚本方案（mode=script，不先发被拒的图内方案、不起改脚本会话）；接力没打开 → 照旧直接改脚本', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    await sendText(LONG)
    expect(aiRun).not.toHaveBeenCalled()
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(vi.mocked(createChangePlan).mock.calls[0][0]).toMatchObject({ mode: 'script', source: 'assistant', instruction: LONG })
  })

  it('超过 2000 字、接力没打开：直接改脚本，不发方案请求（与今天一致）', async () => {
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await sendText(LONG)
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
  })

  it('超过 8000 字：接力打开也照旧直接改脚本（脚本方案收不下）', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await sendText('a'.repeat(8001))
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
  })

  it('失败后的「重试」（钉着那一次的目标）：接力打开 → 出脚本方案；没打开 → 原样重发', async () => {
    // 先让一次直接改脚本发送失败（接力没打开），再打开接力点「重试」
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await mount()
    be.setPendingWriteFails(true) // 直写那条路的账本写不进：发送失败，出「重试」
    await typeText(LONG)
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(q('[data-ai-error="send"]')).toBeTruthy()
    expect(aiRun).not.toHaveBeenCalled()
    expect(createChangePlan).not.toHaveBeenCalled()
    be.setPendingWriteFails(false)
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    await click(q('[data-ai-retry]'))
    await settle()
    expect(aiRun).not.toHaveBeenCalled() // 重试没有再走直写
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(vi.mocked(createChangePlan).mock.calls[0][0]).toMatchObject({ mode: 'script', source: 'assistant' })
  })

  const attachOne = async () => {
    const { useAiAttachStore, attachTargetKey } = await import('@/store/aiAttachStore')
    useAiAttachStore.setState({
      byTarget: { [attachTargetKey('pa', 'Fig1.pdf')]: [{ key: 'k1', serverId: 'srv1', kind: 'image', name: 'a.png', ext: 'png', thumb: 'data:image/png;base64,AA', status: 'ready' } as never] },
    } as never)
    await settle()
    return useAiAttachStore
  }

  it('附了参考图、接力打开：直接出脚本方案（mode=script，图的暂存 id 随请求发，不先发图内方案、不起直写会话），输入框里的图交给方案', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    await mount()
    await typeText('照这张图的风格')
    const attach = await attachOne()
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(aiRun).not.toHaveBeenCalled()
    expect(createChangePlan).toHaveBeenCalledOnce()
    expect(vi.mocked(createChangePlan).mock.calls[0][0]).toMatchObject({ mode: 'script', source: 'assistant', instruction: '照这张图的风格', attachments: ['srv1'] })
    expect(Object.values(attach.getState().byTarget).flat()).toHaveLength(0) // 已交给方案：槽里不再留
    // 缩略图在方案的用户气泡下面（卡片外），不在卡片里
    expect(q('[data-change-plan-user] [data-ai-user-attachments]')).toBeTruthy()
  })

  it('附了参考图、接力没打开：照旧直接改脚本，不发方案请求（与今天一致）', async () => {
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await mount()
    await typeText('照这张图的风格')
    await attachOne()
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
    expect(vi.mocked(aiRun).mock.calls[0][0]).toMatchObject({ attachments: ['srv1'] })
  })

  it('附了参考图、方案卡开关关着：接力打开也直接改脚本，且不去问接力状态', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    useAiStore.setState({ caps: capsOf([agentCaps()], { change_plan_enabled: false }) })
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await mount()
    await typeText('照这张图的风格')
    await attachOne()
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(getChangePlanRelayOpen).not.toHaveBeenCalled()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
  })

  it('附了参考图、接力打开但脚本方案被同步拒绝（没连上模型等）：落回直接改脚本，图一张不少地交给直写', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    vi.mocked(createChangePlan).mockRejectedValue(new EngineError('x', '', 'change_plan_no_connection', ''))
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await mount()
    await typeText('照这张图的风格')
    await attachOne()
    await click(q('[data-ai-send="send"]'))
    await settle()
    expect(createChangePlan).toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
    expect(vi.mocked(aiRun).mock.calls[0][0]).toMatchObject({ attachments: ['srv1'] })
  })

  it('方案卡开关关着：接力打开也照旧直接改脚本，且根本不去问接力状态', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(true)
    useAiStore.setState({ caps: capsOf([agentCaps()], { change_plan_enabled: false }) })
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await sendText(LONG)
    expect(getChangePlanRelayOpen).not.toHaveBeenCalled()
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
  })

  it('接力状态读不到（后端 / 网络异常）：当没打开，直接改脚本', async () => {
    vi.mocked(getChangePlanRelayOpen).mockResolvedValue(false)
    vi.mocked(aiRun).mockResolvedValue({ session: 's-1', script: 'p1.py' })
    await sendText(LONG)
    expect(createChangePlan).not.toHaveBeenCalled()
    expect(aiRun).toHaveBeenCalledOnce()
  })
})
