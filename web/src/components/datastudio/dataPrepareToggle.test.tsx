/**
 * AI 菜单里「让 AI 整理数据」那一项（与「自动 / 某个 AI / 不用 AI 分析」同一个菜单、同一个状态对象、同一个读写接口）：
 * 后端没给 `prepare` 字段（旧后端）= 不出这一项；有 = 带勾的开关项，点一下写相反的布尔值；
 * 写成功后数据页的整理输入框立刻消失 / 出现（重新探测，不重启）；写失败不改勾选、用胶囊说一句；
 * 没有任何新增说明文字。断言里的标签是写死的界面原文，不走翻译键。接口全 mock（后端以一个变量模拟）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { ApiError, aiDataChoiceGet, aiDataChoiceSet, aiDataPrepareAvailable, aiDataPrepareGet, aiDataPrepareStart, aiDataPrepareTranscript, type AiDataUnderstandingChoice, type AiPrepareSession } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { prepareKey, usePrepareStore } from '@/store/dataPrepareStore'
import { useUiStore } from '@/store/uiStore'
import { DataAiChoice } from './DataAiChoice'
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
  aiDataChoiceGet: vi.fn(),
  aiDataChoiceSet: vi.fn(),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const set = vi.mocked(aiDataChoiceSet)
const get = vi.mocked(aiDataChoiceGet)
const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const poll = vi.mocked(aiDataPrepareGet)

/** 模拟后端：子开关的值（`prepare_enabled()`）；整理探测 = 它为真 */
let backend = true
/** 旧后端：响应里没有 `prepare` 字段 */
let legacy = false
const base = (): AiDataUnderstandingChoice => ({
  state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }],
})

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string): T | null => {
  // 单例控件：至多一个（多渲染出一份时用例应当红，而不是悄悄取第一个）；没有则 null
  const all = document.querySelectorAll<T>(s)
  expect(all.length).toBeLessThanOrEqual(1)
  return all.length ? all[0] : null
}
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })

/** 菜单与整理输入框同屏；菜单读的是 store 里的对象（与 `DataDrawer` 一样） */
function Host() {
  const choice = useDataFigureStore((s) => s.understandingChoice)
  return <TooltipProvider>{choice && <DataAiChoice choice={choice} />}<DataPanel /></TooltipProvider>
}
const mount = async (prepare: boolean | undefined) => {
  legacy = prepare === undefined
  backend = prepare ?? true
  useDataFigureStore.setState({
    selected: { path: 'data/film.txt', sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', bindingCaptured: true,
    understandingChoice: { ...base(), ...(prepare === undefined ? {} : { prepare }) },
  })
  await act(async () => root.render(<Host />))
  await flush()
}
const openMenu = async () => {
  await act(async () => {
    q('[data-data-ai-choice]')!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, pointerType: 'mouse' }))
  })
}
const row = () => q('[data-data-ai-prepare]')
const click = async () => {
  await act(async () => row()!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
  await flush()
}

beforeEach(() => {
  backend = true
  legacy = false
  for (const m of [set, get, avail, start, poll]) m.mockReset()
  vi.mocked(aiDataPrepareTranscript).mockResolvedValue({ rev: 0, items: [] })
  set.mockImplementation(async (body) => {
    if ('prepare' in body) backend = body.prepare
    return { understanding: { ...base(), prepare: backend } }
  })
  get.mockImplementation(async () => ({ understanding: { ...base(), ...(legacy ? {} : { prepare: backend }) } }))
  avail.mockImplementation(async () => backend)
  setCurrentProjectId('pa')
  useUiStore.setState({ status: null })
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})

describe('这一项出不出、写什么', () => {
  it('旧后端没有 prepare 字段：菜单里没有这一项', async () => {
    await mount(undefined)
    await openMenu()
    expect(q('[data-data-ai-menu]')).not.toBeNull()
    expect(row()).toBeNull()
  })

  it('开着：标签是「让 AI 整理数据」、勾着；与「自动」等同在一个菜单里；没有别的新增文字', async () => {
    await mount(true)
    await openMenu()
    expect(row()!.textContent).toBe('让 AI 整理数据')
    expect(row()!.getAttribute('role')).toBe('menuitemcheckbox')
    expect(row()!.getAttribute('aria-checked')).toBe('true')
    expect(row()!.getAttribute('data-data-ai-prepare')).toBe('on')
    expect(row()!.closest('[data-data-ai-menu]')).not.toBeNull()
    expect(row()!.getAttribute('title')).toBeNull()
  })

  it('关着：不勾', async () => {
    await mount(false)
    await openMenu()
    expect(row()!.getAttribute('aria-checked')).toBe('false')
  })

  it('点一下：开 → 发 {prepare: false}（布尔），关 → 发 {prepare: true}；菜单不关', async () => {
    await mount(true)
    await openMenu()
    await click()
    expect(set).toHaveBeenLastCalledWith({ prepare: false }, 'pa')
    expect(row()!.getAttribute('aria-checked')).toBe('false')
    expect(q('[data-data-ai-menu]')).not.toBeNull()
    await click()
    expect(set).toHaveBeenLastCalledWith({ prepare: true }, 'pa')
    expect(row()!.getAttribute('aria-checked')).toBe('true')
  })

  it('不动「读懂数据」用哪个 AI：图标状态不变、没有重取候选', async () => {
    await mount(true)
    await openMenu()
    const before = q('[data-data-ai-choice]')!.getAttribute('data-data-ai-choice')
    await click()
    expect(q('[data-data-ai-choice]')!.getAttribute('data-data-ai-choice')).toBe(before)
    expect(useDataFigureStore.getState().understandingChoice).toMatchObject({ state: 'on', mode: 'auto', connection: 'k1', prepare: false })
  })
})

describe('立即生效：整理输入框', () => {
  it('关 → 输入框消失；再开 → 回来（不重启）', async () => {
    await mount(true)
    expect(q('[data-prepare-input]')).not.toBeNull()
    await openMenu()
    await click()
    expect(q('[data-prepare-input]')).toBeNull()
    await click()
    expect(q('[data-prepare-input]')).not.toBeNull()
  })

  it('开关本来就关着（探测回 false）：没有输入框；打开后出现', async () => {
    await mount(false)
    expect(q('[data-prepare-input]')).toBeNull()
    await openMenu()
    await click()
    expect(q('[data-prepare-input]')).not.toBeNull()
  })
})

describe('写失败', () => {
  it('勾选不变、输入框不变，用胶囊说一句（后端那句），不卡在等待态', async () => {
    await mount(true)
    set.mockRejectedValue(new ApiError('配置写入失败', 500, { code: 'internal' }))
    await openMenu()
    await click()
    expect(row()!.getAttribute('aria-checked')).toBe('true')
    expect(q('[data-prepare-input]')).not.toBeNull()
    expect(useDataFigureStore.getState().understandingChoice?.prepare).toBe(true)
    expect(useUiStore.getState().status).not.toBeNull()
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  it('等回复的时候勾选先跟着点（不卡顿）', async () => {
    await mount(true)
    let release: () => void = () => {}
    set.mockImplementation(() => new Promise((r) => { release = () => r({ understanding: { ...base(), prepare: false } }) }))
    await openMenu()
    await act(async () => row()!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(row()!.getAttribute('aria-checked')).toBe('false')
    await act(async () => release())
    await flush()
    expect(row()!.getAttribute('aria-checked')).toBe('false')
  })
})

const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const sess = (o: Partial<AiPrepareSession> = {}): AiPrepareSession => ({ sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET, ...o })
const FILE = 'data/film.txt'
/** 直接放一条本地整理会话（模拟「已经整理过 / 在等回复」） */
const seedSession = (o: Partial<AiPrepareSession> & { question?: boolean } = {}) => {
  const s = sess(o)
  usePrepareStore.setState({
    sessions: {
      [prepareKey(FILE)]: {
        sid: s.sid, path: FILE, pj: 'pa', epoch: 0, state: s.state, round: 1, phase: s.phase, reason: '', lastRound: null, result: null,
        question: o.question === true, serverRev: 0, rev: 0, items: [], pending: null,
      },
    },
  })
}

describe('关掉时本地的整理会话', () => {
  it('在跑的整理：关 → 会话清空、对话与输入框都消失；再开 → 同一文件能重新开始（后端没有回 busy）', async () => {
    await mount(true)
    start.mockResolvedValue(sess())
    poll.mockResolvedValue(sess())
    await act(async () => { await usePrepareStore.getState().submit(FILE, '') })
    await flush()
    expect(Object.keys(usePrepareStore.getState().sessions)).toHaveLength(1)
    expect(q('[data-data-prepare]')).not.toBeNull()
    await openMenu()
    await click()
    expect(backend).toBe(false)
    expect(usePrepareStore.getState().sessions).toEqual({})
    expect(q('[data-data-prepare]')).toBeNull()
    await click()
    expect(q('[data-prepare-input]')).not.toBeNull()
    start.mockClear()
    await act(async () => { await usePrepareStore.getState().submit(FILE, '再来一次') })
    expect(start).toHaveBeenCalledTimes(1)
    expect(usePrepareStore.getState().errors[prepareKey(FILE)] ?? null).toBeNull()
  })

  it.each([
    ['整理好（ready）', { state: 'ready' as const, has_result: true }],
    ['在等回复（asking）', { state: 'asking' as const, question: true }],
    ['没做成（failed）', { state: 'failed' as const, reason: 'internal' }],
    ['已取消（cancelled）', { state: 'cancelled' as const }],
  ])('%s：关 → 对话消失、会话清空', async (_n, o) => {
    await mount(true)
    seedSession(o)
    await flush()
    expect(q('[data-data-prepare]')).not.toBeNull()
    await openMenu()
    await click()
    expect(usePrepareStore.getState().sessions).toEqual({})
    expect(q('[data-data-prepare]')).toBeNull()
  })

  it('第二道保险：整理不可用时即使本地还留着会话，没写字时发送钮禁用；输入框仍可输入（发送会打开「连接 AI」，见 prepareNoConnection）', async () => {
    await mount(true)
    seedSession({ state: 'ready', has_result: true })
    usePrepareStore.setState({ probed: { pj: 'pa', ok: false } })
    await flush()
    expect(q('[data-data-prepare]')).not.toBeNull()
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(true)
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.disabled).toBe(false)
  })

  it('第二道保险：已经敲了字、随后整理变得不可用：提交什么也发不出去（改为打开「连接 AI」），字保留', async () => {
    await mount(true)
    seedSession({ state: 'ready', has_result: true })
    await flush()
    const el = q<HTMLTextAreaElement>('[data-prepare-input]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, '再改一下')
      el.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(false)
    usePrepareStore.setState({ probed: { pj: 'pa', ok: false } })
    await flush()
    await act(async () => { q<HTMLTextAreaElement>('[data-prepare-input]')!.form!.requestSubmit() })
    await flush()
    expect(start).not.toHaveBeenCalled()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.value).toBe('再改一下')
  })

  it('第二道保险：在等回复且带选项时，选项按钮也是禁用的、点了不发', async () => {
    await mount(true)
    seedSession({ state: 'asking', question: true })
    const k = prepareKey(FILE)
    usePrepareStore.setState((st) => ({
      sessions: { ...st.sessions, [k]: { ...st.sessions[k]!, rev: 1, serverRev: 1, items: [
        { kind: 'user', round: 1, text: '问一下', default: false },
        { kind: 'ai', round: 1, role: 'question', text: '按哪种方式统计？', options: ['按每一帧统计', '两者都要'] },
        { kind: 'end', round: 1, ok: false, reason: 'asked' },
      ] as never } },
    }))
    usePrepareStore.setState({ probed: { pj: 'pa', ok: false } })
    await flush()
    const btns = [...document.querySelectorAll<HTMLButtonElement>('[data-prepare-choice]')]
    expect(btns).toHaveLength(2)
    expect(btns.every((b) => b.disabled)).toBe(true)
  })

  it('写 false 失败（500）：不清会话、勾选回到原状', async () => {
    await mount(true)
    seedSession({ state: 'ready', has_result: true })
    await flush()
    set.mockRejectedValue(new ApiError('配置写入失败', 500, { code: 'internal' }))
    await openMenu()
    await click()
    expect(row()!.getAttribute('aria-checked')).toBe('true')
    expect(Object.keys(usePrepareStore.getState().sessions)).toHaveLength(1)
    expect(q('[data-data-prepare]')).not.toBeNull()
  })
})
