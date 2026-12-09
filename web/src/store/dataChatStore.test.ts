/**
 * 助手「从数据出图」会话 store 的收场（ADR 0236 第 3b 期）：
 * - 换项目后重新探测 = 上一个项目的会话、在飞的请求、轮询一律作废：不留卡住的「发送中 / 进行中」，A 项目的交接不出现在 B 项目；
 * - 轮询时后端说会话不在了（`data_chat_not_found`）：停止轮询，这一轮按失败收场，不无限重试。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { aiDataChatAvailability, aiDataChatGet, aiDataChatStart, ApiError, type AiDataChat } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { DATA_CHAT_POLL_MS, useDataChatStore } from './dataChatStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataChatAvailability: vi.fn(),
  aiDataChatStart: vi.fn(),
  aiDataChatGet: vi.fn(),
  aiDataChatReply: vi.fn(),
  aiDataChatCancel: vi.fn(),
}))
const availability = vi.mocked(aiDataChatAvailability)
const start = vi.mocked(aiDataChatStart)
const get = vi.mocked(aiDataChatGet)
const st = () => useDataChatStore.getState()
const flush = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve()
}
const session = (over: Partial<AiDataChat> = {}): AiDataChat => ({
  id: 's1', state: 'running', reason: null, connection: 'key', rounds: 1, max_rounds: 6, rev: 1,
  items: [{ kind: 'user', text: '比较各组' }], handoff: null, ...over,
})
const HANDOFF = session({
  state: 'handoff',
  handoff: { file: { path: 'data/a.csv', sheet: null }, picks: { y: 'v' }, candidates: 2, recommended: null },
})

beforeEach(() => {
  vi.useRealTimers()
  setCurrentProjectId('pa')
  useDataChatStore.setState({ availability: null, session: null, pj: null, sending: false, error: null, hint: null })
  for (const f of [availability, start, get]) f.mockReset()
  availability.mockResolvedValue({ available: true, connection: 'key', reason: null })
})

describe('换项目：上一个项目的会话一律作废', () => {
  it('发送中换项目：请求回来也不写回，「发送中」被清掉，B 项目能直接发', async () => {
    let resolve!: (s: AiDataChat) => void
    start.mockImplementationOnce(() => new Promise((r) => (resolve = r)))
    const p = st().send('比较各组')
    await flush()
    expect(st().sending).toBe(true)
    setCurrentProjectId('pb')
    await st().probe()
    expect(st().sending).toBe(false)
    expect(st().pj).toBe('pb')
    resolve(HANDOFF)
    await p
    expect(st().session).toBeNull()
  })

  it.each([
    ['进行中', session()],
    ['已交接', HANDOFF],
  ])('%s的会话：换项目后不再出现（A 项目的表不交给 B 项目）', async (_label, s) => {
    start.mockResolvedValue(s)
    vi.useFakeTimers()
    await st().send('比较各组')
    expect(st().session?.id).toBe('s1')
    setCurrentProjectId('pb')
    await st().probe()
    expect(st().session).toBeNull()
    await vi.advanceTimersByTimeAsync(DATA_CHAT_POLL_MS * 3)
    expect(get).not.toHaveBeenCalled()
  })
})

describe('轮询：会话不在了就停', () => {
  it('data_chat_not_found：按失败收场，不再轮询', async () => {
    vi.useFakeTimers()
    start.mockResolvedValue(session())
    get.mockRejectedValue(new ApiError('gone', 404, { code: 'data_chat_not_found' }))
    await st().send('比较各组')
    await vi.advanceTimersByTimeAsync(DATA_CHAT_POLL_MS + 10)
    expect(st().session?.state).toBe('failed')
    await vi.advanceTimersByTimeAsync(DATA_CHAT_POLL_MS * 5)
    expect(get).toHaveBeenCalledTimes(1)
  })

  it('一次网络抖动：下一拍再来，拿到结局就停', async () => {
    vi.useFakeTimers()
    start.mockResolvedValue(session())
    get.mockRejectedValueOnce(new TypeError('network')).mockResolvedValue(HANDOFF)
    await st().send('比较各组')
    await vi.advanceTimersByTimeAsync(DATA_CHAT_POLL_MS * 2 + 20)
    expect(st().session?.state).toBe('handoff')
    await vi.advanceTimersByTimeAsync(DATA_CHAT_POLL_MS * 3)
    expect(get).toHaveBeenCalledTimes(2)
  })
})

describe('去处由 AI 判过的那一句（hint）', () => {
  it('结束对话清掉发到从数据出图的那一句（发到改图的留着）；换项目全清', async () => {
    setCurrentProjectId('pa')
    const st = useDataChatStore.getState()
    st.setHint({ to: 'data', text: '用 b.csv 画', target: 'p:p1' })
    expect(useDataChatStore.getState().hint).toEqual({ to: 'data', text: '用 b.csv 画', target: 'p:p1', pj: 'pa' })
    st.reset()
    expect(useDataChatStore.getState().hint).toBeNull()
    st.setHint({ to: 'edit', text: '改成读 b.csv', target: 'p:p1' })
    st.reset()
    expect(useDataChatStore.getState().hint?.to).toBe('edit')
    useDataChatStore.setState({ pj: 'pa' })
    setCurrentProjectId('pb')
    await useDataChatStore.getState().probe()
    expect(useDataChatStore.getState().hint).toBeNull()
  })
})
