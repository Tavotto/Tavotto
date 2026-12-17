/**
 * 选中文件时自动启动「让 AI 整理数据」（ADR 0215 修订 2026-12-07，用户原话：「只要写脚本能够得到更深层次更好的结果，就优先写脚本进行分析」）。
 * 触发：文件名属于需要脚本的格式（轨迹 / 日志……），或读懂数据回了 `script.recommended`（只对用户点选的那份）。
 * 不触发：合画 / 多选 / 方向键漫游 / 该文件已有整理会话 / 整理此刻不可用；每个（项目, 文件）只自动起一次。
 * 自动起的会话里右栏的外发说明必须摆在眼前；整理在跑时主图上方那一行是「正在编写并运行分析脚本」。接口全 mock。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataPrepareAvailable, aiDataPrepareContinue, aiDataPrepareGet, aiDataPrepareStart, aiDataPrepareTranscript, type AiDataUnderstandingChoice, type AiPrepareSession } from '@/lib/api'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { needsScriptByName } from '@/lib/prepareAuto'
import { setCurrentProjectId } from '@/lib/session'
import { controlledCall, drain, switchProject } from '@/test/asyncContext'
import { useDataBatchStore } from '@/store/dataBatchStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { prepareKey, resetAutoPrepareForTests, usePrepareStore } from '@/store/dataPrepareStore'
import { usePrepareNoticeStore } from '@/store/prepareNoticeStore'
import { DataDraft } from './DataDraft'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataPrepareAvailable: vi.fn(),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareContinue: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))

const avail = vi.mocked(aiDataPrepareAvailable)
const start = vi.mocked(aiDataPrepareStart)
const cont = vi.mocked(aiDataPrepareContinue)
const poll = vi.mocked(aiDataPrepareGet)
const transcript = vi.mocked(aiDataPrepareTranscript)
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const running = (): AiPrepareSession => ({ sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET })
const keyChoice: AiDataUnderstandingChoice = { state: 'on', mode: 'auto', connection: 'k1', options: [{ id: 'k1', label: 'K', logo: 'openai', vendor: 'v', kind: 'key', model: 'm' }] }
const subChoice: AiDataUnderstandingChoice = { ...keyChoice, options: [{ ...keyChoice.options[0]!, kind: 'subscription' }] }

const show = (path: string, over: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({ selected: { path, sheet: null }, group: null, draftOpen: true, draftActive: true, drawingId: null, understandingChoice: keyChoice, ...over })
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const auto = async (path: string, via: 'pick' | 'hint') => {
  await usePrepareStore.getState().autoStart(path, via)
  await settle()
}

beforeEach(() => {
  for (const m of [avail, start, cont, poll, transcript]) m.mockReset()
  transcript.mockResolvedValue({ rev: 0, items: [] })
  avail.mockResolvedValue(true)
  start.mockResolvedValue(running())
  poll.mockResolvedValue(running())
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  useDataBatchStore.setState({ pickMode: false })
  usePrepareStore.getState().clear()
  resetAutoPrepareForTests()
})
afterEach(() => {
  usePrepareStore.getState().clear()
  useDataFigureStore.getState().clear()
  useDataBatchStore.setState({ pickMode: false })
  document.body.innerHTML = ''
})

describe('哪些文件名需要脚本', () => {
  it('轨迹 / 日志 / 结构文件认，普通表格不认', () => {
    for (const p of ['a/random_roughness_sq2.0.lammpstrj', 'x.dump', 'm.xyz', 'p.gro', 'run.log', 'species.out', 'XDATCAR', 'sim/OUTCAR', 'POSCAR', 'log.lammps']) expect(needsScriptByName(p), p).toBe(true)
    for (const p of ['a.csv', 'b.xlsx', 'c.txt', 'd.tsv', 'xyz.csv', 'catalog', 'logic.csv']) expect(needsScriptByName(p), p).toBe(false)
  })
})

describe('自动启动整理', () => {
  it('点选轨迹文件：整理可用 → 不带指令自动起一次，会话标记为自动', async () => {
    show('data/t.lammpstrj')
    await auto('data/t.lammpstrj', 'pick')
    expect(start).toHaveBeenCalledTimes(1)
    expect(start.mock.calls[0]![0]).toMatchObject({ data: 'data/t.lammpstrj' })
    expect(start.mock.calls[0]![0]).not.toHaveProperty('instruction')
    expect(usePrepareStore.getState().sessions[prepareKey('data/t.lammpstrj', 'pa')]?.auto).toBe(true)
  })

  it('普通表格点选不起；读懂数据建议写脚本时才起', async () => {
    show('data/t.csv')
    await auto('data/t.csv', 'pick')
    expect(start).not.toHaveBeenCalled()
    await act(async () => useDataFigureStore.setState({ scriptHint: 'data/t.csv' })) // 订阅会调 autoStart('hint')
    await settle()
    await settle()
    expect(start).toHaveBeenCalledTimes(1)
  })

  it('读懂数据的建议只对用户点选的那份生效：方向键漫游到的文件不起', async () => {
    show('data/a.csv')
    await auto('data/a.csv', 'pick') // 用户点的是 a
    show('data/b.csv') // 漫游到 b
    await act(async () => useDataFigureStore.setState({ scriptHint: 'data/b.csv' }))
    await settle()
    await settle()
    expect(start).not.toHaveBeenCalled()
  })

  it('合画 / 多选态 / 出图中：不起', async () => {
    show('data/t.lammpstrj', { group: [{ path: 'data/t.lammpstrj', sheet: null }, { path: 'data/u.csv', sheet: null }] })
    await auto('data/t.lammpstrj', 'pick')
    show('data/t.lammpstrj')
    useDataBatchStore.setState({ pickMode: true })
    await auto('data/t.lammpstrj', 'pick')
    useDataBatchStore.setState({ pickMode: false })
    show('data/t.lammpstrj', { drawingId: 'd1' })
    await auto('data/t.lammpstrj', 'pick')
    expect(start).not.toHaveBeenCalled()
  })

  it('等探测期间用户已经点了别的文件：不起', async () => {
    show('data/t.lammpstrj')
    let release!: (v: boolean) => void
    avail.mockReturnValueOnce(new Promise<boolean>((r) => { release = r }))
    const p = usePrepareStore.getState().autoStart('data/t.lammpstrj', 'pick')
    show('data/other.csv')
    release(true)
    await p
    expect(start).not.toHaveBeenCalled()
  })

  it('探测未回就切到另一个项目并点开同名文件：前一次的续走丢弃，不借新项目的探测结果发出', async () => {
    show('data/run.log')
    let release!: (v: boolean) => void
    avail.mockReturnValueOnce(new Promise<boolean>((r) => { release = r }))
    const p = usePrepareStore.getState().autoStart('data/run.log', 'pick')
    // 切到项目 B（换代 + 清状态），B 里点开同名文件，B 自己的探测已回
    setCurrentProjectId('pb')
    useDataFigureStore.getState().clear()
    show('data/run.log')
    usePrepareStore.setState({ probed: { pj: 'pb', ok: true } })
    release(true)
    await p
    await settle()
    expect(start).not.toHaveBeenCalled()
  })

  it('夹具：A 的探测停在栅栏里，切到 B 并摆好同名文件、B 的探测结果已就绪，再放行 A 的探测——B 里没有悄悄起整理（#2647 P1）', async () => {
    show('data/run.log')
    const probing = controlledCall<[(string | null)?], boolean>()
    avail.mockImplementation(probing.fn)
    const p = usePrepareStore.getState().autoStart('data/run.log', 'pick')
    await probing.reached(1)
    expect(probing.calls[0]!.args[0]).toBe('pa') // 探测发出时属于 A
    switchProject('pb')
    useDataFigureStore.getState().clear()
    show('data/run.log') // B 里同名文件，但用户没有在 B 里点它
    usePrepareStore.setState({ probed: { pj: 'pb', ok: true } })
    probing.resolve(1, true)
    await p
    await drain()
    // 用户可观察的结果：没有向 AI 发出任何整理请求，两个项目里都没有整理会话
    expect(start).not.toHaveBeenCalled()
    expect(Object.keys(usePrepareStore.getState().sessions)).toEqual([])
    // 「每个（项目, 文件）只自动起一次」的记号也没被白白占掉：B 里用户真点一下，照常自动起一次
    probing.resolveAll(true)
    await auto('data/run.log', 'pick')
    expect(start).toHaveBeenCalledTimes(1)
    expect(Object.keys(usePrepareStore.getState().sessions)).toEqual([prepareKey('data/run.log', 'pb')])
  })

  it('已有整理会话（整理好 / 在问 / 失败 / 取消）：不再起新一轮，也不替用户接着说', async () => {
    for (const state of ['ready', 'asking', 'failed', 'cancelled'] as const) {
      resetAutoPrepareForTests()
      show('data/t.lammpstrj')
      usePrepareStore.setState({ sessions: { [prepareKey('data/t.lammpstrj', 'pa')]: { sid: 's', path: 'data/t.lammpstrj', pj: 'pa', epoch: 0, state, round: 1, phase: null, reason: '', lastRound: null, result: null, question: false, serverRev: 0, rev: 0, items: [], pending: null } } })
      await auto('data/t.lammpstrj', 'pick')
      expect(start, state).not.toHaveBeenCalled()
      expect(cont, state).not.toHaveBeenCalled()
    }
  })

  it('每个（项目, 文件）只自动起一次：会话被放下之后再点选不再起', async () => {
    show('data/t.lammpstrj')
    await auto('data/t.lammpstrj', 'pick')
    expect(start).toHaveBeenCalledTimes(1)
    await act(async () => { await usePrepareStore.getState().restart('data/t.lammpstrj') })
    await auto('data/t.lammpstrj', 'pick')
    expect(start).toHaveBeenCalledTimes(1)
  })

  it('后端说有整理连接（内置 AI）而清单里没有这条：照样触发；后端说没有则不触发', async () => {
    const hosted = { ...keyChoice, connection: null, options: [], prepare_connection: true, prepare_connection_kind: 'hosted' as const }
    show('data/t.lammpstrj', { understandingChoice: hosted })
    await auto('data/t.lammpstrj', 'pick')
    expect(start).toHaveBeenCalledTimes(1)
    resetAutoPrepareForTests()
    usePrepareStore.setState({ sessions: {} })
    start.mockClear()
    show('data/t.lammpstrj', { understandingChoice: { ...keyChoice, prepare_connection: false } })
    await auto('data/t.lammpstrj', 'pick')
    expect(start).not.toHaveBeenCalled()
  })

  it('整理不可用（探测说不可用 / 用的是订阅连接）：不起，也不占掉「只一次」', async () => {
    show('data/t.lammpstrj', { understandingChoice: subChoice })
    await auto('data/t.lammpstrj', 'pick')
    expect(start).not.toHaveBeenCalled()
    show('data/t.lammpstrj') // 换成 Key 连接后再点，还能起
    await auto('data/t.lammpstrj', 'pick')
    expect(start).toHaveBeenCalledTimes(1)
  })
})

describe('界面', () => {
  let root: Root
  let host: HTMLDivElement
  const mount = async () => {
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
    await settle()
  }

  it('自动起的会话：隐私说明即使这台机器上已看过也是展开的（手动发的不改变原行为）', async () => {
    usePrepareNoticeStore.setState({ seen: true })
    show('data/t.lammpstrj', { phase: 'pickrow', bindingCaptured: true })
    await mount()
    await auto('data/t.lammpstrj', 'pick')
    expect(document.querySelector('[data-prepare-privacy]')?.getAttribute('aria-expanded')).toBe('true')
    await act(async () => root.unmount())
    host.remove()
  })

  it('自己发的整理（没有自动标记）+ 已看过：说明保持折叠', async () => {
    usePrepareNoticeStore.setState({ seen: true })
    show('data/t.csv', { phase: 'pickrow', bindingCaptured: true })
    await mount()
    await act(async () => { await usePrepareStore.getState().submit('data/t.csv', '') })
    await settle()
    expect(document.querySelector('[data-prepare-privacy]')?.getAttribute('aria-expanded')).toBe('false')
    await act(async () => root.unmount())
    host.remove()
  })
  const sessionOf = (state: 'running' | 'ready'): void =>
    usePrepareStore.setState({ sessions: { [prepareKey('data/t.lammpstrj', 'pa')]: { sid: 's', path: 'data/t.lammpstrj', pj: 'pa', epoch: 0, state, round: 1, phase: 'reading', reason: '', lastRound: null, result: null, question: false, serverRev: 0, rev: 0, items: [], pending: null, auto: true } } })
  const seedStage = () =>
    show('data/t.lammpstrj', {
      phase: 'ready', session: 'S', bindingCaptured: true,
      candidates: candidatesFromResponse([{ id: 'c0', title_code: 'line_points', why_code: 'line_points', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/c0', thumbnail_status: 'pending' as const }], 'pa'),
      thumbs: { c0: 'ready' },
    })

  it('整理在跑：主图上方那一行是「正在编写并运行分析脚本」；整理没在跑 = 没有这一行', async () => {
    seedStage()
    sessionOf('running')
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => root.render(<TooltipProvider><DataDraft /></TooltipProvider>))
    await settle()
    expect(document.querySelector('[data-candidate-ai="scripting"]')?.textContent).toContain('分析脚本')
    await act(async () => usePrepareStore.setState({ sessions: {} }))
    expect(document.querySelector('[data-candidate-ai]')).toBeNull()
    await act(async () => root.unmount())
    host.remove()
  })
})
