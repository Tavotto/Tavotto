/**
 * 整理进行中、子开关（或总开关）被关掉：轮询回 404 `prepare_disabled` / `taf_disabled` 时，不再每秒一直问——
 * 这条会话按「不可用」收起（本地不留）、探测结果变为不可用（输入框随之收起）。别的错误（网络抖动）下一拍照旧再问。接口全 mock，假时钟。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, aiDataPrepareGet, aiDataPrepareStart, aiDataPrepareTranscript, type AiPrepareSession } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore } from '@/store/dataPrepareStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataPrepareStart: vi.fn(),
  aiDataPrepareGet: vi.fn(),
  aiDataPrepareTranscript: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
const start = vi.mocked(aiDataPrepareStart)
const poll = vi.mocked(aiDataPrepareGet)
const BUDGET = { turns: [1, 32], tokens: [0, 800000], seconds: [1, 900], checks: [0, 3] } as AiPrepareSession['budget']
const running = { sid: 'aaaaaaaaaaaa', state: 'running', round: 1, phase: 'reading', reason: '', last_round: null, has_result: false, budget: BUDGET } as AiPrepareSession
const tick = (ms = 1000) => vi.advanceTimersByTimeAsync(ms)

beforeEach(() => {
  vi.useFakeTimers()
  start.mockReset()
  poll.mockReset()
  vi.mocked(aiDataPrepareTranscript).mockResolvedValue({ rev: 0, items: [] })
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})
afterEach(() => {
  usePrepareStore.getState().clear()
  useDataFigureStore.getState().clear()
  vi.useRealTimers()
})

describe('轮询命中「已关」', () => {
  it.each(['prepare_disabled', 'taf_disabled'])('%s：会话收起、探测变不可用、不再轮询', async (code) => {
    start.mockResolvedValue(running)
    poll.mockResolvedValueOnce(running).mockRejectedValue(new ApiError('x', 404, { code }))
    await usePrepareStore.getState().submit('data/film.txt', '')
    await tick()
    expect(Object.keys(usePrepareStore.getState().sessions)).toHaveLength(1)
    await tick()
    expect(Object.keys(usePrepareStore.getState().sessions)).toHaveLength(0)
    expect(usePrepareStore.getState().probed).toMatchObject({ ok: false })
    const calls = poll.mock.calls.length
    await tick(5000)
    expect(poll.mock.calls.length).toBe(calls)
  })

  it('别的错误（如网络抖动）：会话还在、下一拍照旧再问', async () => {
    start.mockResolvedValue(running)
    poll.mockRejectedValue(new ApiError('x', 500, { code: 'internal' }))
    await usePrepareStore.getState().submit('data/film.txt', '')
    await tick(3000)
    expect(Object.keys(usePrepareStore.getState().sessions)).toHaveLength(1)
    expect(poll.mock.calls.length).toBeGreaterThanOrEqual(2)
  })
})
