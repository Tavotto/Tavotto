import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { startActiveInterval } from './activeInterval'

const EVERY = 60_000
const IDLE = 5 * 60_000
let visibility: DocumentVisibilityState = 'visible'
let run: ReturnType<typeof vi.fn<() => void>>
let stop: () => void

beforeEach(() => {
  vi.useFakeTimers()
  visibility = 'visible'
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility)
  run = vi.fn<() => void>()
  stop = startActiveInterval(run, EVERY, IDLE)
})
afterEach(() => {
  stop()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

const input = () => window.dispatchEvent(new Event('pointermove'))

describe('startActiveInterval', () => {
  it('有人在用时按原节奏跑', () => {
    for (let i = 1; i <= 10; i++) {
      input()
      vi.advanceTimersByTime(EVERY)
      expect(run).toHaveBeenCalledTimes(i)
    }
  })

  it('切走的窗口（收不到输入）过了空闲时限就停，回来立刻补一次（只补一次）再恢复节奏', () => {
    vi.advanceTimersByTime(EVERY * 600)
    const n = run.mock.calls.length
    expect(n).toBeLessThanOrEqual(IDLE / EVERY)
    window.dispatchEvent(new Event('focus'))
    expect(run).toHaveBeenCalledTimes(n + 1)
    vi.advanceTimersByTime(EVERY)
    expect(run).toHaveBeenCalledTimes(n + 2)
  })

  it('hasFocus 恒为假的环境里照样刷新', () => {
    vi.spyOn(document, 'hasFocus').mockReturnValue(false)
    vi.advanceTimersByTime(EVERY)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('页面不可见时不跑，变可见立刻补一次', () => {
    visibility = 'hidden'
    vi.advanceTimersByTime(EVERY * 3)
    expect(run).not.toHaveBeenCalled()
    visibility = 'visible'
    document.dispatchEvent(new Event('visibilitychange'))
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('窗口开着但没人动：过了空闲时限就停，动一下立刻补', () => {
    vi.advanceTimersByTime(IDLE * 100)
    const n = run.mock.calls.length
    expect(n).toBeLessThanOrEqual(IDLE / EVERY)
    input()
    expect(run).toHaveBeenCalledTimes(n + 1)
  })

  it('没到点时来回切窗口、不停操作都不会多跑', () => {
    for (let i = 0; i < 50; i++) {
      window.dispatchEvent(new Event('focus'))
      input()
    }
    vi.advanceTimersByTime(EVERY - 1)
    expect(run).not.toHaveBeenCalled()
  })

  it('停掉之后不再跑', () => {
    visibility = 'hidden'
    vi.advanceTimersByTime(EVERY * 2)
    stop()
    visibility = 'visible'
    window.dispatchEvent(new Event('focus'))
    vi.advanceTimersByTime(EVERY * 2)
    expect(run).not.toHaveBeenCalled()
  })
})
