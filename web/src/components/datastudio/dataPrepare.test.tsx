/**
 * 「让 AI 整理数据」的界面（ADR 0215 接线）：对话框只在可用时出现（没连 Key 类 AI / 开关没开 = 不出）、提交 → 轮询 → 用整理好的表出备选（请求体
 * 只有 `prepared`、没有 `table`）、停止、接着说、预算用完、失败一句话、B 档那一行与它的 title、两句隐私说明**逐字**（断言里是写死的原文，不走翻译键）。接口全 mock。
 * 对话本身（按轮的记录、清单、AI 提问）在 `prepareThread.test.tsx`。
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
  aiDataPrepareDiscard,
  aiDataPrepareGet,
  aiDataPrepareStart,
  aiDataPrepareTranscript,
  type AiDataProposeResponse,
  type AiDataUnderstandingChoice,
  type AiPrepareSession,
} from '@/lib/api'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { prepareKey, usePrepareStore } from '@/store/dataPrepareStore'
import { useAiStore } from '@/store/aiStore'
import { CandidateStage } from './CandidateStage'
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
const poll = vi.mocked(aiDataPrepareGet)
const cancel = vi.mocked(aiDataPrepareCancel)
const cont = vi.mocked(aiDataPrepareContinue)
const discard = vi.mocked(aiDataPrepareDiscard)
const transcript = vi.mocked(aiDataPrepareTranscript)

// 维护者逐字批准的两句原文：写死在这里，不从翻译文件取
const PRIVACY_SEND =
  '「让 AI 整理数据」时，你写的要求、这份文件在项目里的路径和大小、文件的内容（开头、抽样的行，需要时是更多内容），以及 AI 写的脚本和运行结果，会发给你连接的 AI。'
const PRIVACY_READ = '「读懂数据」会把表名、列名、每列的类型和统计摘要，以及每列最多 20 条文字样本发给你连接的 AI；数据行本身不会发送。'

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
// 假时钟下不能用真的 setTimeout 当「让出一拍」：用假时钟推进 0 ms（会把已就绪的微任务都跑完）
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(0) })
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const sess = (o: Partial<AiPrepareSession> = {}): AiPrepareSession => ({
  sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET, ...o,
})
const READY = sess({ state: 'ready', phase: null, has_result: true, result: { rows_in: 192, rows_out: 12, dropped_rows: 0, columns: 4, numeric_columns: 4, accounting: 'x', determinism: 'full' } })
const key = (id = 'k1'): AiDataUnderstandingChoice => ({ state: 'on', mode: 'auto', connection: id, options: [{ id, label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] })
const item = (id: string) => ({ id, title_code: 'line_points', why_code: 'line_points', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const })
const candidatesResponse = (): AiDataProposeResponse =>
  ({
    kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('c0')],
    roles: { x: 'step', y: ['mean_z'], group: null, facet: null, unit: null, options: { x: ['step'], y: ['mean_z'], group: [] } },
    prepared: { tier: 'B', session: 'aaaaaaaaaaaa', rows_read: 192, rows_written: 12, rows_dropped: 0 },
  }) as unknown as AiDataProposeResponse

const mount = async (ui: React.ReactNode = <DataPanel />) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{ui}</TooltipProvider>))
  await flush()
}
const seed = (choice: AiDataUnderstandingChoice | null = key()) =>
  useDataFigureStore.setState({ selected: { path: 'data/film.txt', sheet: null }, draftOpen: true, draftActive: true, phase: 'pickrow', bindingCaptured: true, understandingChoice: choice })
const type = async (text: string) => {
  const el = q<HTMLTextAreaElement>('[data-prepare-input]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, text)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const submit = async () => {
  await act(async () => { q<HTMLTextAreaElement>('[data-prepare-input]')!.form!.requestSubmit() })
  await flush()
}
const tick = (ms = 1000) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: false })
  for (const m of [propose, avail, start, poll, cancel, cont, discard, transcript]) m.mockReset()
  transcript.mockResolvedValue({ rev: 0, items: [] })
  avail.mockResolvedValue(true)
  discard.mockResolvedValue(sess({ state: 'cancelled' }))
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  window.localStorage.removeItem('tavotto.demo.privacy')
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
  vi.useRealTimers()
})

describe('对话框出不出现', () => {
  it('Key 类连接在用 + 后端开着：出现；留空提交也行', async () => {
    seed()
    await mount()
    expect(q('[data-prepare-input]')).not.toBeNull()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请输入分析需求，可留空')
  })
  it('订阅与 Key 并存、在用的是 Key：出现（「读懂数据」auto 先挑 Key，与整理同一口径）', async () => {
    seed({ ...key('k1'), options: [{ ...key().options[0]!, id: 'sub:x', kind: 'subscription' }, key('k1').options[0]!] })
    await mount()
    expect(q('[data-data-prepare]')).not.toBeNull()
  })
  it.each([
    ['没连 AI（none）', () => seed({ state: 'none', mode: 'auto', connection: null, options: [] })],
    ['用户关了（off）', () => seed({ ...key(), state: 'off' })],
    ['在用的是订阅（整理不认）', () => seed({ ...key(), options: [{ ...key().options[0]!, kind: 'subscription' }] })],
    ['还没取到「用哪个 AI」', () => seed(null)],
  ])('%s：不出现', async (_n, setup) => {
    setup()
    await mount()
    expect(q('[data-data-prepare]')).toBeNull()
  })
  it('两道开关没开（探测回 false）：不出现；起的时候才发现不可用：收起并用状态胶囊说一句', async () => {
    seed()
    avail.mockResolvedValue(false)
    await mount()
    expect(q('[data-data-prepare]')).toBeNull()
    await act(async () => root.unmount())
    host.remove()
    avail.mockResolvedValue(true)
    usePrepareStore.getState().clear()
    start.mockRejectedValue(new ApiError('prepare_no_connection', 409, { code: 'prepare_no_connection' }))
    await mount()
    await submit()
    expect(q('[data-data-prepare]')).toBeNull()
  })
})

describe('提交 → 轮询 → 出备选', () => {
  it('带上这份文件的路径与那句话；进行中清单的标题跟着阶段走、发送钮换成停止；整理好后只用 prepared 出备选（没有 table）', async () => {
    seed()
    start.mockResolvedValue(sess())
    poll.mockResolvedValueOnce(sess({ phase: 'writing' })).mockResolvedValue(READY)
    propose.mockResolvedValue(candidatesResponse())
    await mount()
    await type('每一帧的平均 z 坐标')
    await submit()
    expect(start.mock.calls[0]![0]).toMatchObject({ data: 'data/film.txt', instruction: '每一帧的平均 z 坐标' })
    expect(q('[data-prepare-send]')!.getAttribute('data-prepare-send')).toBe('stop')
    expect(q('[data-prepare-checklist] [data-task-title]')!.textContent).toBe('正在读取文件…')
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.value).toBe('') // 发出去的话已经在对话里，输入框清空
    await tick()
    expect(q('[data-prepare-checklist] [data-task-title]')!.textContent).toBe('正在编写整理脚本…')
    await tick()
    await flush()
    const body = propose.mock.calls[0]![0]
    expect(body.prepared).toBe('aaaaaaaaaaaa')
    expect(body).not.toHaveProperty('table')
    expect(body).not.toHaveProperty('header_rows')
    expect(useDataFigureStore.getState().phase).toBe('ready')
    expect(useDataFigureStore.getState().preparedInfo).toMatchObject({ tier: 'B', rows_read: 192 })
    expect(q('[data-prepare-checklist] [data-task-title]')!.textContent).toBe('整理完成')
    expect(q('[data-prepare-send]')!.getAttribute('data-prepare-send')).toBe('send')
  })

  it('留空提交 = 不带 instruction（用默认要求）', async () => {
    seed()
    start.mockResolvedValue(sess())
    await mount()
    await submit()
    expect(start.mock.calls[0]![0]).not.toHaveProperty('instruction')
  })

  it('停止：调取消接口；第一轮取消后会话留着（还能接着说），记「已停止整理」，发送钮回来', async () => {
    seed()
    start.mockResolvedValue(sess())
    cancel.mockResolvedValue(sess({ state: 'cancelled', phase: null }))
    await mount()
    await submit()
    await act(async () => { q('[data-prepare-send="stop"]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await flush()
    expect(cancel).toHaveBeenCalledWith('aaaaaaaaaaaa', 'pa')
    expect(q('[data-prepare-send]')!.getAttribute('data-prepare-send')).toBe('send')
    expect(q('[data-prepare-checklist] [data-task-title]')!.textContent).toBe('已停止整理')
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请调整要求后重试，或直接重试')
    expect(usePrepareStore.getState().sessions[prepareKey('data/film.txt')]?.state).toBe('cancelled')
  })

  it('失败：一行灰字说原因（闭集码），输入框还在；码传丢按「没成功」说，不猜原因', async () => {
    seed()
    start.mockResolvedValue(sess())
    poll.mockResolvedValue(sess({ state: 'failed', phase: null, reason: 'quota' }))
    await mount()
    await submit()
    await tick()
    expect(q('[data-prepare-round] [data-prepare-line]')!.textContent).toBe('AI 的可用额度已用完。')
    expect(q('[data-prepare-input]')).not.toBeNull()
    // 未知原因
    usePrepareStore.getState().clear()
    await act(async () => root.unmount())
    host.remove()
    poll.mockResolvedValue(sess({ state: 'failed', phase: null, reason: 'something_new' }))
    seed()
    await mount()
    await submit()
    await tick()
    expect(q('[data-prepare-round] [data-prepare-line]')).toBeNull() // 原因不在闭集里：不猜，标题「没整理成」已经够了
  })
})

describe('接着说', () => {
  const ready = async () => {
    seed()
    start.mockResolvedValue(sess())
    poll.mockResolvedValue(READY)
    propose.mockResolvedValue(candidatesResponse())
    await mount()
    await type('第一句')
    await submit()
    await tick()
  }
  it('整理好后同一个输入框占位变「可继续补充要求，例如仅保留前 100 帧」，交出去走 continue', async () => {
    await ready()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('可继续补充要求，例如仅保留前 100 帧')
    cont.mockResolvedValue(sess({ round: 2, phase: 'reading' }))
    poll.mockResolvedValue({ ...READY, round: 2, last_round: { ok: true, reason: '' } })
    await type('第二句')
    await submit()
    expect(cont.mock.calls[0]![1]).toMatchObject({ instruction: '第二句' })
    expect(start).toHaveBeenCalledTimes(1)
    await tick()
    expect(usePrepareStore.getState().sessions[prepareKey('data/film.txt')]?.round).toBe(2)
  })
  it('这一句没做成：说原因，并说明仍用上一次的表', async () => {
    await ready()
    cont.mockResolvedValue(sess({ round: 2 }))
    poll.mockResolvedValue({ ...READY, round: 2, last_round: { ok: false, reason: 'network' } })
    await type('第二句')
    await submit()
    await tick()
    const lines = [...document.querySelectorAll('[data-prepare-round] [data-prepare-line]')].map((e) => e.textContent)
    expect(lines).toEqual(['网络连接失败，未能连接 AI。当前仍为上一次整理的表格。'])
  })
  it('预算用完：如实说一句 + 「重新开始」；输入框不能再用', async () => {
    await ready()
    cont.mockRejectedValue(new ApiError('prepare_budget_exhausted', 409, { code: 'prepare_budget_exhausted' }))
    await type('第二句')
    await submit()
    expect(q('[data-prepare-line="refused"]')!.textContent).toContain('本次整理可用的次数已用完，当前表格仍可直接使用。')
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.disabled).toBe(true)
    await act(async () => { q('[data-prepare-restart]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await flush()
    expect(discard).toHaveBeenCalledWith('aaaaaaaaaaaa', 'pa')
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.disabled).toBe(false)
  })
})

describe('这一轮的打字与按钮', () => {
  const readyFlow = async () => {
    seed()
    start.mockResolvedValue(sess())
    poll.mockResolvedValue(READY)
    propose.mockResolvedValue(candidatesResponse())
    await mount()
    await type('第一句')
    await submit()
    await tick()
  }
  it('还没说过：空着也能发；说过之后输入框为空时发送钮禁用、有字才可点', async () => {
    seed()
    await mount()
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(false)
    await act(async () => root.unmount())
    host.remove()
    usePrepareStore.getState().clear()
    await readyFlow()
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(true)
    await type('第二句')
    expect(q<HTMLButtonElement>('[data-prepare-send]')!.disabled).toBe(false)
  })
  it('「接着说」那一轮的第一阶段是「正在按新的要求调整…」，首次仍是「正在读取文件…」', async () => {
    await readyFlow()
    cont.mockResolvedValue(sess({ round: 2, phase: 'reading' }))
    await type('第二句')
    await submit()
    expect(q('[data-prepare-round="2"] [data-task-title]')!.textContent).toBe('正在按新的要求调整…')
  })
  it('请求被拒（没发出去）时输入框里还留着刚打的那句话；发出去了就清空', async () => {
    seed()
    start.mockRejectedValueOnce(new ApiError('prepare_busy', 409, { code: 'prepare_busy' }))
    await mount()
    await type('保留这句')
    await submit()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.value).toBe('保留这句')
    start.mockResolvedValue(sess())
    await submit()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.value).toBe('')
  })
})

describe('会话收场', () => {
  const ready = async () => {
    seed()
    start.mockResolvedValue(sess())
    poll.mockResolvedValue(READY)
    propose.mockResolvedValue(candidatesResponse())
    await mount()
    await submit()
    await tick()
  }
  it('采用（提交落盘）之后本地会话收掉：不再显示「接着说」，下一次提交是重新起', async () => {
    await ready()
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('可继续补充要求，例如仅保留前 100 帧')
    await act(async () => useDataFigureStore.setState({ preparedEnded: { sid: 'aaaaaaaaaaaa', why: 'adopted' } }))
    expect(q<HTMLTextAreaElement>('[data-prepare-input]')!.placeholder).toBe('请输入分析需求，可留空')
    expect(usePrepareStore.getState().sessions).toEqual({})
  })
  it('出备选时整理好的表已经没了（prepare_not_found）：放下它，回到读原文件，不反复撞同一个错', async () => {
    seed()
    start.mockResolvedValue(sess())
    poll.mockResolvedValue(READY)
    propose.mockRejectedValue(new ApiError('prepare_not_found', 404, { code: 'prepare_not_found' }))
    await mount()
    await submit()
    await tick()
    await flush()
    expect(useDataFigureStore.getState().prepared).toBeNull()
    expect(usePrepareStore.getState().sessions).toEqual({})
    expect(propose).toHaveBeenCalledTimes(1)
  })
})

describe('B 档那一行', () => {
  const stage = (prepared: unknown) =>
    mount(
      <CandidateStage
        items={candidatesFromResponse([item('c0')], 'pa')} thumbs={{ c0: 'ready' }} drawingId={null} previewKey={null}
        onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} prepared={prepared as never}
      />,
    )
  it('候选来自整理好的表：依据行写明「这张表由 AI 编写的脚本整理得到」，来源证明的数在 title 里', async () => {
    await stage({ tier: 'B', session: 's', rows_read: 192, rows_written: 12, rows_dropped: 3 })
    const el = q('[data-candidate-basis]')!
    expect(el.textContent).toBe('依据：这张表由 AI 编写的脚本整理得到。')
    expect(el.getAttribute('title')).toBe('读取 192 行，写出 12 行，丢弃 3 行')
    expect(el.getAttribute('data-candidate-basis-tier')).toBe('B')
  })
  it('不是整理好的表：没有这句，依据行原样', async () => {
    await stage(null)
    expect(q('[data-candidate-basis]')).toBeNull()
  })
})

describe('两句隐私说明（逐字）', () => {
  it('B：默认是「发送给 AI 的内容」小入口，点开才见；一个字不差', async () => {
    seed()
    await mount()
    const entry = q('[data-prepare-privacy-entry]')!
    expect(entry.textContent).toBe('发送给 AI 的内容')
    const details = q<HTMLDetailsElement>('[data-prepare-privacy]')!
    expect(details.open).toBe(false)
    await act(async () => { details.open = true })
    expect(details.querySelector('p')!.textContent).toBe(PRIVACY_SEND)
  })
  it('B：常显一行方案：第一次提交之前看得到、原文逐字；提交后收起', async () => {
    window.localStorage.setItem('tavotto.demo.privacy', 'line')
    seed()
    start.mockResolvedValue(sess())
    await mount()
    expect(q('[data-prepare-privacy]')!.textContent).toBe(PRIVACY_SEND)
    await submit()
    expect(q('[data-prepare-privacy]')).toBeNull()
  })
  const choiceMenu = async () => {
    useAiStore.setState({ caps: null })
    await mount(<DataAiChoice choice={key()} />)
    await act(async () => {
      q('[data-data-ai-choice]')!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, pointerType: 'mouse' }))
    })
  }
  it('A：常显一行方案，在选 AI 的菜单里，原文逐字', async () => {
    window.localStorage.setItem('tavotto.demo.privacy', 'line')
    await choiceMenu()
    expect(q('[data-data-ai-privacy]')!.textContent).toBe(PRIVACY_READ)
  })
  it('A：小入口方案：点「发送给 AI 的内容」才展开（菜单不关），原文逐字', async () => {
    await choiceMenu()
    expect(q('[data-data-ai-privacy]')).toBeNull()
    await act(async () => { q('[data-data-ai-privacy-entry]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(q('[data-data-ai-privacy]')!.textContent).toBe(PRIVACY_READ)
    expect(q('[data-data-ai-menu]')).not.toBeNull()
  })
})
