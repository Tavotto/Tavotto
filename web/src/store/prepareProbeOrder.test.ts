/**
 * 「整理此刻可用吗」的探测只认最新一次：开关连点（关 → 开）时，先发出的探测晚到，不许盖掉后发出的。
 * 用可控的 deferred promise 排响应先后，不靠时间。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { aiDataPrepareAvailable } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore } from '@/store/dataPrepareStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataPrepareAvailable: vi.fn(),
}))
const avail = vi.mocked(aiDataPrepareAvailable)

const deferred = () => {
  let resolve!: (v: boolean) => void
  const promise = new Promise<boolean>((r) => { resolve = r })
  return { promise, resolve }
}

beforeEach(() => {
  avail.mockReset()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  usePrepareStore.getState().clear()
})
afterEach(() => {
  usePrepareStore.getState().clear()
  useDataFigureStore.getState().clear()
})

const settle = () => new Promise((r) => setTimeout(r, 0))

describe('探测乱序返回', () => {
  it('先发的（旧）晚到：最终以最后一次为准', async () => {
    const d1 = deferred()
    const d2 = deferred()
    avail.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise)
    const s = usePrepareStore.getState()
    void s.probe() // 第 1 次：开关还是开
    s.syncSwitch(false)
    s.syncSwitch(true) // 开关又打开：重新探测（第 2 次）
    d2.resolve(true) // 新的先到
    await settle()
    d1.resolve(false) // 旧的后到
    await settle()
    expect(usePrepareStore.getState().probed).toMatchObject({ ok: true })
  })

  it('旧的先到、新的后到：同样以最后一次为准', async () => {
    const d1 = deferred()
    const d2 = deferred()
    avail.mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise)
    const s = usePrepareStore.getState()
    void s.probe()
    s.syncSwitch(true)
    d1.resolve(false)
    await settle()
    expect(usePrepareStore.getState().probed).toBeNull() // 旧响应被丢，没有落进状态
    d2.resolve(true)
    await settle()
    expect(usePrepareStore.getState().probed).toMatchObject({ ok: true })
  })

  it('关掉之后到的「可用」旧响应不能把它改回可用', async () => {
    const d1 = deferred()
    avail.mockReturnValueOnce(d1.promise)
    const s = usePrepareStore.getState()
    void s.probe()
    s.syncSwitch(false)
    d1.resolve(true)
    await settle()
    expect(usePrepareStore.getState().probed).toMatchObject({ ok: false })
  })
})
