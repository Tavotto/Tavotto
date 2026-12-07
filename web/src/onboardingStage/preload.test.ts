/**
 * 出图站提前加载精修站的夹具（`preloadStory`）：慢机上进精修站要等「加载 + 解码」约一秒多，落定赶不上外层的兜底露出（#2614）。
 * 预加载只是预热：命中就直接用；失败静默、由精修站自己的加载接手；还没加载完就进精修站时复用同一个 promise，不重复加载。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { loadStory, preloadStory } from './seed'

beforeEach(() => {
  // 空闲回调立即执行（jsdom 没有 requestIdleCallback）
  vi.stubGlobal('requestIdleCallback', (cb: () => void) => {
    cb()
    return 1
  })
  vi.stubGlobal('cancelIdleCallback', () => undefined)
})
afterEach(() => vi.unstubAllGlobals())

describe('preloadStory', () => {
  it('命中：预加载完成之后精修站的 loadStory 同步就拿到结果（缓存里已有）', async () => {
    preloadStory('line_band-0')
    expect(await loadStory('line_band-0')).toBe(true) // 与预加载共用 promise 或已缓存
    const again = loadStory('line_band-0')
    expect(await again).toBe(true)
  })

  it('预加载未完成就进精修站：同一份夹具同时只加载一次，拿到的是同一个 promise', async () => {
    const a = loadStory('line_band-1')
    const b = loadStory('line_band-1')
    expect(b).toBe(a)
    preloadStory('line_band-1') // 已在加载：什么都不做
    expect(loadStory('line_band-1')).toBe(a)
    expect(await a).toBe(true)
  })

  it('失败回退：加载不到的夹具，预加载静默（不抛、不留状态），精修站自己的加载照常走、得到 false', async () => {
    const cancel = preloadStory('nonexistent-0')
    expect(typeof cancel).toBe('function')
    await Promise.resolve()
    expect(await loadStory('nonexistent-0')).toBe(false)
    expect(await loadStory('nonexistent-0')).toBe(false) // 失败不被缓存成「已加载」
  })

  it('取消：空闲回调还没到就取消，不加载', () => {
    const cbs: (() => void)[] = []
    vi.stubGlobal('requestIdleCallback', (cb: () => void) => cbs.push(cb))
    const cancel = preloadStory('script-0')
    cancel()
    cbs.forEach((f) => f())
    // 取消之后即使回调被调也不会发起加载：此刻没有加载在跑，直接 loadStory 会开始新的一次（拿到真结果）
    return expect(loadStory('script-0')).resolves.toBe(true)
  })
})
