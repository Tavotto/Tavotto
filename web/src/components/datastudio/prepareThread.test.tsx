/**
 * 「让 AI 整理数据」是一段对话（ADR 0215 修订 2026-12-01）：按轮的记录（用户的话 / 四步清单 / AI 的话 / 没做成的一行）、AI 提问时的等回复态、
 * 输入框的键盘与按钮、提交走 continue 还是 start、对话文字只在内存里。会话与对话记录直接灌进 store，接口全 mock；不推进计时器、不轮询。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import {
  ApiError,
  aiDataFigurePropose,
  aiDataPrepareAvailable,
  aiDataPrepareCancel,
  aiDataPrepareContinue,
  aiDataPrepareStart,
  aiDataPrepareTranscript,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
  type AiPrepareTranscriptItem,
} from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { dataFigureEpoch, useDataFigureStore } from '@/store/dataFigureStore'
import { prepareKey, usePrepareStore, type PrepareSess } from '@/store/dataPrepareStore'
import { DataDraft } from './DataDraft'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
Element.prototype.releasePointerCapture ??= () => {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareCancel: vi.fn(),
  aiDataPrepareContinue: vi.fn(),
  aiDataPrepareDiscard: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)
const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const cancel = vi.mocked(aiDataPrepareCancel)
const cont = vi.mocked(aiDataPrepareContinue)
const transcript = vi.mocked(aiDataPrepareTranscript)

const PATH = 'data/film.txt'
const SID = 'aaaaaaaaaaaa'
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const server = (o: Partial<AiPrepareSession> = {}): AiPrepareSession => ({
  sid: SID, state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET, question: false, transcript_rev: 1, ...o,
})
const key = (): AiDataUnderstandingChoice => ({ state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] })

type Item = AiPrepareTranscriptItem
const user = (round: number, text: string, isDefault = false): Item => ({ kind: 'user', round, text, default: isDefault })
const step = (round: number, code: 'reading' | 'writing' | 'running' | 'checking', n = 1): Item => ({ kind: 'step', round, code, ok: true, n })
const ai = (round: number, role: 'note' | 'question' | 'summary', text: string): Item => ({ kind: 'ai', round, role, text })
const end = (round: number, ok: boolean, reason = ''): Item => ({ kind: 'end', round, ok, reason })

const sessOf = (o: Partial<PrepareSess> = {}): PrepareSess => ({
  sid: SID, path: PATH, pj: 'pa', epoch: 0, state: 'ready', round: 1, phase: null, reason: '', lastRound: null, result: null,
  question: false, serverRev: 1, rev: 1, items: [], pending: null, ...o,
})
const seedSess = (o: Partial<PrepareSess> = {}) => {
  const cur = sessOf({ epoch: dataFigureEpoch(), ...o })
  usePrepareStore.setState({ probed: { pj: 'pa', ok: true }, sessions: { [prepareKey(PATH, 'pa')]: cur } })
}

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const qa = (s: string) => [...document.querySelectorAll<HTMLElement>(s)]
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
  await flush()
}
const seedDraft = () =>
  useDataFigureStore.setState({ selected: { path: PATH, sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', bindingCaptured: true, understandingChoice: key() })
const type = async (text: string) => {
  const el = q<HTMLTextAreaElement>('[data-prepare-input]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, text)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const keydown = async (init: KeyboardEventInit) => {
  const ev = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init })
  await act(async () => { q('[data-prepare-input]')!.dispatchEvent(ev) })
  await flush()
  return ev
}
const stepStates = (round: number) => qa(`[data-prepare-round="${round}"] [data-task-step]`).map((e) => `${e.getAttribute('data-task-step')}:${e.getAttribute('data-step-state')}`)

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  for (const m of [propose, avail, start, cancel, cont, transcript]) m.mockReset()
  // 整理好的会话会去出备选：这里不看备选，回一个「没有可画的」就行
  propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [], defaults: [], mixed_cells: [] } as never)
  avail.mockResolvedValue(true)
  transcript.mockResolvedValue({ rev: 1, items: [] })
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  seedDraft()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  vi.useRealTimers()
})

describe('对话记录按轮显示', () => {
  const twoRounds = (): Item[] => [
    user(1, '每一帧的平均 z 坐标'), step(1, 'reading'), step(1, 'writing'), ai(1, 'note', '先看了文件开头。'), step(1, 'running'), step(1, 'checking'), ai(1, 'summary', '每帧一行，共 **12** 行。'), end(1, true),
    user(2, '', true), step(2, 'reading'), ai(2, 'question', '你想按每一帧，还是每种原子？'), end(2, false, 'asked'),
  ]
  it('用户的话靠右成气泡、没写要求时是一句灰字；AI 的话用 Markdown 渲染；每轮一张四步清单', async () => {
    seedSess({ state: 'asking', round: 2, question: true, items: twoRounds() })
    await mount()
    expect(q('[data-prepare-round="1"] [data-prepare-user]')!.textContent).toBe('每一帧的平均 z 坐标')
    expect(q('[data-prepare-round="2"] [data-prepare-user="default"]')!.textContent).toBe('按默认方式整理')
    expect(qa('[data-prepare-round]').map((e) => e.querySelectorAll('[data-task-step]').length)).toEqual([4, 4]) // 每轮一张清单，四步列全
    expect(qa('[data-prepare-ai]').map((e) => e.getAttribute('data-prepare-ai'))).toEqual(['summary', 'question']) // 结束的轮次不再留途中的话
    expect(q('[data-prepare-ai="summary"] strong')!.textContent).toBe('12')
    expect(q('[data-prepare-ai="question"]')!.textContent).toBe('你想按每一帧，还是每种原子？')
  })
  it('一轮结束清单就收成一行（最新一轮也是），进行中的那一轮展开列全', async () => {
    seedSess({ state: 'asking', round: 2, question: true, items: twoRounds() })
    await mount()
    expect(q<HTMLElement>('[data-prepare-round="1"] [data-task-steps]')!.hidden).toBe(true)
    expect(q<HTMLElement>('[data-prepare-round="2"] [data-task-steps]')!.hidden).toBe(true)
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'running', round: 3, phase: 'reading', items: [...twoRounds(), user(3, 'y')] }) } }))
    expect(q<HTMLElement>('[data-prepare-round="3"] [data-task-steps]')!.hidden).toBe(false)
    expect(q<HTMLElement>('[data-prepare-round="2"] [data-task-steps]')!.hidden).toBe(true)
  })
  it('进行中清单下面只显示最新一句途中的话（次级灰）；提问句加粗一档、主文字色', async () => {
    seedSess({ state: 'running', phase: 'running', items: [user(1, 'x'), ai(1, 'note', '第一句旁白'), step(1, 'reading'), ai(1, 'note', '第二句旁白')] })
    await mount()
    expect(qa('[data-prepare-ai]').map((e) => e.textContent)).toEqual(['第二句旁白'])
    expect(q('[data-prepare-ai="note"]')!.className).toContain('text-ink-2')
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'asking', question: true, items: [user(1, 'x'), ai(1, 'note', '旁白'), ai(1, 'question', '问一句？'), end(1, false, 'asked')] }) } }))
    expect(qa('[data-prepare-ai]').map((e) => e.textContent)).toEqual(['问一句？'])
    expect(q('[data-prepare-ai="question"]')!.className).toContain('font-medium')
  })
  it('进行中输入框退后（禁用、占位「整理完成后可继续补充要求」），焦点给停止键', async () => {
    seedSess({ state: 'running', phase: 'reading', items: [user(1, 'x')] })
    await mount()
    const input = q<HTMLTextAreaElement>('[data-prepare-input]')!
    expect(input.disabled).toBe(true)
    expect(input.placeholder).toBe('整理完成后可继续补充要求')
    expect(document.activeElement).toBe(q('[data-prepare-send="stop"]'))
  })
  it('登录失败：对话记录里有连接名就写明是哪一个；没有（内置 AI、取不到）用通用那一句', async () => {
    const failed: Item = { kind: 'end', round: 1, ok: false, reason: 'auth', connection: 'Claude' }
    seedSess({ state: 'failed', reason: 'auth', items: [user(1, 'a'), failed] })
    await mount()
    const text = () => q('[data-prepare-round="1"]')!.textContent
    expect(text()).toContain('Claude 连接未通过验证，请在设置中检查 API Key 或重新登录。')
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'failed', reason: 'auth', items: [user(1, 'a'), end(1, false, 'auth')] }) } }))
    expect(text()).toContain('无法连接 AI，请检查连接设置。')
  })
  it('没做成 / 已停下后空着也能再发一次（占位「请调整要求后重试，或直接重试」）', async () => {
    seedSess({ state: 'failed', reason: 'quota', items: [user(1, 'a'), end(1, false, 'quota')] })
    await mount()
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(false)
  })
  it('四步状态由对话记录里的 step 与轮询的 phase 翻出来，进行中也不增减行', async () => {
    seedSess({ state: 'running', round: 1, phase: 'running', items: [user(1, 'x'), step(1, 'reading'), step(1, 'writing')] })
    await mount()
    expect(stepStates(1)).toEqual(['reading:done', 'writing:done', 'running:active', 'checking:pending'])
    expect(q('[data-prepare-checklist] [data-task-title]')!.textContent).toBe('正在试运行…')
    // 一开始（还没有任何记录、phase 也没有）：第一步进行中，四步都在
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'running', phase: null, rev: 0, items: [], pending: '头一句' }) } }))
    expect(stepStates(1)).toEqual(['reading:active', 'writing:pending', 'running:pending', 'checking:pending'])
    expect(q('[data-prepare-user]')!.textContent).toBe('头一句') // 记录还没取回来：在途的这一句先画成气泡
  })
  it('整理好了的一轮四步全部做完；问了 / 没做成的一轮只有出现过的步骤算做完', async () => {
    seedSess({ state: 'asking', round: 2, question: true, items: twoRounds() })
    await mount()
    expect(stepStates(1)).toEqual(['reading:done', 'writing:done', 'running:done', 'checking:done'])
    expect(stepStates(2)).toEqual(['reading:done', 'writing:pending', 'running:pending', 'checking:pending'])
    expect(q('[data-prepare-round="2"] [data-task-title]')!.textContent).toBe('需要你确认一个问题')
  })
  it('没做成的一轮：一行灰字说原因，输入框还在；前面有做成的就说还是上一张表；取消说已停下', async () => {
    seedSess({
      state: 'ready', round: 3, lastRound: { ok: false, reason: 'network' },
      items: [user(1, 'a'), step(1, 'reading'), end(1, true), user(2, 'b'), end(2, false, 'quota'), user(3, 'c'), end(3, false, 'network')],
    })
    await mount()
    expect(qa('[data-prepare-round] [data-prepare-line]').map((e) => e.textContent)).toEqual([
      'AI 的可用额度已用完。当前仍为上一次整理的表格。',
      '网络连接失败，未能连接 AI。当前仍为上一次整理的表格。',
    ])
    expect(q('[data-prepare-input]')).not.toBeNull()
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'cancelled', items: [user(1, 'a')] }) } }))
    expect(q('[data-prepare-round="1"] [data-task-title]')!.textContent).toBe('已停止整理')
  })
  it('反问发生在已有结果之后（state 还是 ready、question 为真）：同样是在等回复，不当成没做成', async () => {
    seedSess({ state: 'ready', round: 2, question: true, lastRound: { ok: false, reason: 'asked' }, items: [user(1, 'a'), end(1, true), user(2, 'b'), ai(2, 'question', '哪一种？'), end(2, false, 'asked')] })
    await mount()
    expect(q('[data-prepare-round="2"]')!.getAttribute('data-prepare-outcome')).toBe('asked')
    expect(qa('[data-prepare-line]').length).toBe(0)
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请输入回复')
  })
})

describe('AI 在等回复', () => {
  it('输入框自动聚焦、占位换成「请输入回复」；不出现带底色的提示块', async () => {
    seedSess({ state: 'asking', question: true, items: [user(1, 'a'), ai(1, 'question', '问一句？'), end(1, false, 'asked')] })
    await mount()
    expect(document.activeElement).toBe(q('[data-prepare-input]'))
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请输入回复')
    expect(q('[data-prepare-ai="question"]')!.className).not.toMatch(/\bbg-|border-l/)
  })
  it('占位按状态：没说过 / 整理好了 / 没做成', async () => {
    usePrepareStore.setState({ probed: { pj: 'pa', ok: true } })
    await mount()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请输入分析需求，可留空')
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'ready', items: [user(1, 'a'), end(1, true)] }) } }))
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('可继续补充要求，例如仅保留前 100 帧')
    await act(async () => usePrepareStore.setState({ sessions: { [prepareKey(PATH, 'pa')]: sessOf({ state: 'failed', reason: 'quota', items: [user(1, 'a'), end(1, false, 'quota')] }) } }))
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请调整要求后重试，或直接重试')
  })
  it('回复一句走 continue，同一个会话；记录里的提问还在', async () => {
    seedSess({ state: 'asking', question: true, items: [user(1, 'a'), ai(1, 'question', '问一句？'), end(1, false, 'asked')] })
    cont.mockResolvedValue(server({ round: 2, transcript_rev: 2 }))
    await mount()
    await type('按每一帧')
    await act(async () => { q<HTMLTextAreaElement>('[data-prepare-input]')!.form!.requestSubmit() })
    await flush()
    expect(cont).toHaveBeenCalledTimes(1)
    expect(cont.mock.calls[0]![0]).toBe(SID)
    expect(cont.mock.calls[0]![1]).toMatchObject({ instruction: '按每一帧' })
    expect(start).not.toHaveBeenCalled()
    // 用户亲手打的这句话同时记在出图草稿上（之后出候选作 `user_text` 带给规则，只判「是不是说了同一批对象」）
    expect(useDataFigureStore.getState().userText).toBe('按每一帧')
  })
})

describe('输入框', () => {
  it('Enter 发送、Shift+Enter 换行（不发）、输入法组字中的 Enter 不发', async () => {
    usePrepareStore.setState({ probed: { pj: 'pa', ok: true } })
    start.mockResolvedValue(server())
    await mount()
    await type('说一句')
    expect((await keydown({ key: 'Enter', shiftKey: true })).defaultPrevented).toBe(false)
    expect((await keydown({ key: 'Enter', isComposing: true })).defaultPrevented).toBe(false)
    expect(start).not.toHaveBeenCalled()
    expect((await keydown({ key: 'Enter' })).defaultPrevented).toBe(true)
    expect(start).toHaveBeenCalledTimes(1)
    expect(start.mock.calls[0]![0]).toMatchObject({ instruction: '说一句' })
  })
  it('说过之后空着不能发（Enter 也不发）；进行中发送钮是「停止」，点了走取消', async () => {
    seedSess({ state: 'ready', items: [user(1, 'a'), end(1, true)] })
    await mount()
    await keydown({ key: 'Enter' })
    expect(cont).not.toHaveBeenCalled()
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(true)
    seedSess({ state: 'running', phase: 'writing', items: [user(1, 'a')] })
    cancel.mockResolvedValue(server({ state: 'cancelled', phase: null }))
    await act(async () => usePrepareStore.setState({ sessions: { ...usePrepareStore.getState().sessions } }))
    expect(q('[data-prepare-send]')!.getAttribute('data-prepare-send')).toBe('stop')
    expect(q('[data-prepare-send]')!.getAttribute('aria-label')).toBe('停止')
    await act(async () => { q('[data-prepare-send]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await flush()
    expect(cancel).toHaveBeenCalledWith(SID, 'pa')
  })
})

describe('提交走 continue 还是 start', () => {
  const route = async (o: Partial<PrepareSess> | null) => {
    if (o) seedSess(o)
    else usePrepareStore.setState({ probed: { pj: 'pa', ok: true } })
    start.mockResolvedValue(server({ sid: 'bbbbbbbbbbbb' }))
    cont.mockResolvedValue(server())
    await mount()
    await act(async () => { await usePrepareStore.getState().submit(PATH, '一句') })
    return { cont: cont.mock.calls.length, start: start.mock.calls.length }
  }
  it.each([
    ['ready', { state: 'ready' as const }, { cont: 1, start: 0 }],
    ['asking', { state: 'asking' as const }, { cont: 1, start: 0 }],
    ['failed', { state: 'failed' as const }, { cont: 1, start: 0 }],
    ['cancelled', { state: 'cancelled' as const }, { cont: 1, start: 0 }],
    ['adopted', { state: 'adopted' as const }, { cont: 0, start: 1 }],
    ['没有会话', null, { cont: 0, start: 1 }],
    ['在跑', { state: 'running' as const }, { cont: 0, start: 0 }],
  ])('%s', async (_n, o, want) => {
    expect(await route(o)).toEqual(want)
  })
  it('continue 回 prepare_not_found（会话被清了）：退回 start，旧记录一并丢', async () => {
    seedSess({ state: 'ready', items: [user(1, '旧的话'), end(1, true)] })
    cont.mockRejectedValue(new ApiError('prepare_not_found', 404, { code: 'prepare_not_found' }))
    start.mockResolvedValue(server({ sid: 'bbbbbbbbbbbb', transcript_rev: 1 }))
    transcript.mockResolvedValue({ rev: 1, items: [user(1, '新的话')] })
    await mount()
    await act(async () => { await usePrepareStore.getState().submit(PATH, '新的话') })
    await flush()
    expect(start).toHaveBeenCalledTimes(1)
    const s = usePrepareStore.getState().sessions[prepareKey(PATH, 'pa')]!
    expect(s.sid).toBe('bbbbbbbbbbbb')
    expect(s.items.map((i) => (i.kind === 'user' ? i.text : ''))).toEqual(['新的话'])
  })
})

describe('对话记录的取回与存放', () => {
  it('服务器的版本号比手里的新：界面一出现就取一次（整份替换）', async () => {
    seedSess({ state: 'ready', serverRev: 5, rev: 1, items: [user(1, '旧')] })
    transcript.mockResolvedValue({ rev: 5, items: [user(1, '旧'), ai(1, 'summary', '新总结'), end(1, true)] })
    await mount()
    expect(transcript).toHaveBeenCalledWith(SID, 'pa')
    expect(q('[data-prepare-ai="summary"]')!.textContent).toBe('新总结')
    expect(usePrepareStore.getState().sessions[prepareKey(PATH, 'pa')]!.rev).toBe(5)
  })
  it('对话文字只在内存里：不写 localStorage / sessionStorage、不进 console', async () => {
    const spies = (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m).mockImplementation(() => {}))
    const l0 = window.localStorage.length
    const s0 = window.sessionStorage.length
    usePrepareStore.setState({ probed: { pj: 'pa', ok: true } })
    start.mockResolvedValue(server({ state: 'ready', phase: null, transcript_rev: 2 }))
    transcript.mockResolvedValue({ rev: 2, items: [user(1, '机密的话'), ai(1, 'summary', 'AI 的总结'), end(1, true)] })
    await mount()
    await type('机密的话')
    await act(async () => { await usePrepareStore.getState().submit(PATH, '机密的话') })
    await flush()
    expect(q('[data-prepare-ai="summary"]')!.textContent).toBe('AI 的总结')
    expect(window.localStorage.length).toBe(l0)
    expect(window.sessionStorage.length).toBe(s0)
    for (const sp of spies) expect(sp).not.toHaveBeenCalled()
    spies.forEach((sp) => sp.mockRestore())
  })
})

describe('左边备选区的空 / 失败状态居中', () => {
  it('「这次没画出来」连同原因、按钮一起居中；读表中不居中、仍从左上排', async () => {
    await mount()
    useDataFigureStore.setState({ phase: 'failed', error: null })
    await act(async () => root.render(<TooltipProvider><DataDraft /></TooltipProvider>))
    const box = q('[data-draft-centered]')!
    expect(box.className).toContain('justify-center')
    expect(box.className).toContain('text-center')
    expect(box.querySelector('[data-studio-problem]')!.textContent).toContain('这次没画出来，数据没问题。')
    expect(box.querySelector('[data-studio-retry]')!.textContent).toBe('再试一次')
    await act(async () => useDataFigureStore.setState({ phase: 'reading' }))
    expect(q('[data-draft-centered]')).toBeNull()
  })
})
