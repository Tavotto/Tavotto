/**
 * 首页「从数据到图」的初值：能力请求回来之前就画成之后会定下来的样子，常见情况（缺省开）首次启动零换版。
 * 缓存键 `tavotto.data-figure-enabled`；1.0 之前的 `tavotto.taf-enabled` 不再读。
 * 每条用例重新 import 模块（初值在模块求值时读存储），并订阅 store 记下 `enabled` 走过的全部取值。
 */
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

const NEW_KEY = 'tavotto.data-figure-enabled'
const OLD_KEY = 'tavotto.taf-enabled'

const api = vi.hoisted(() => ({ fetchAiCapabilities: vi.fn() }))
vi.mock('@/lib/api', async (orig) => ({ ...(await orig<typeof import('@/lib/api')>()), ...api }))

async function load() {
  vi.resetModules()
  const { useTafFlagStore } = await import('@/store/tafFlagStore')
  const seen: boolean[] = [useTafFlagStore.getState().enabled]
  useTafFlagStore.subscribe((s) => {
    if (seen[seen.length - 1] !== s.enabled) seen.push(s.enabled)
  })
  return { store: useTafFlagStore, seen }
}

// 每条用例都要重新 import 模块：先预热一次依赖（冷启动时 api 一族要几秒），免得第一条吃掉默认超时
beforeAll(async () => {
  await import('@/store/tafFlagStore')
}, 60_000)

beforeEach(() => {
  api.fetchAiCapabilities.mockReset()
  window.localStorage.clear()
})

describe('tafFlagStore 初值', () => {
  it('没有任何缓存（新装）：初值为开；能力回来为开 → enabled 全程为真，从没先假后真', async () => {
    api.fetchAiCapabilities.mockResolvedValue({ data_figure_enabled: true })
    const { store, seen } = await load()
    expect(store.getState().enabled).toBe(true)
    await store.getState().refresh()
    expect(seen).toEqual([true])
    expect(window.localStorage.getItem(NEW_KEY)).toBe('1')
  })

  it('旧键里是 0、新键没有（升级用户）：旧键被忽略，初值仍为开，全程不换版', async () => {
    window.localStorage.setItem(OLD_KEY, '0')
    api.fetchAiCapabilities.mockResolvedValue({ data_figure_enabled: true })
    const { store, seen } = await load()
    expect(store.getState().enabled).toBe(true)
    await store.getState().refresh()
    expect(seen).toEqual([true])
  })

  it('新键是 0（显式关过）：初值为关；能力回来仍为关 → 全程为假', async () => {
    window.localStorage.setItem(NEW_KEY, '0')
    api.fetchAiCapabilities.mockResolvedValue({ data_figure_enabled: false })
    const { store, seen } = await load()
    expect(store.getState().enabled).toBe(false)
    await store.getState().refresh()
    expect(seen).toEqual([false])
    expect(window.localStorage.getItem(NEW_KEY)).toBe('0')
  })

  it('缺省期的人刚把开关关掉：能力回来为关 → 写新键 0、只换一次版；之后的启动初值就是关', async () => {
    api.fetchAiCapabilities.mockResolvedValue({ data_figure_enabled: false })
    const first = await load()
    await first.store.getState().refresh()
    expect(first.seen).toEqual([true, false])
    expect(window.localStorage.getItem(NEW_KEY)).toBe('0')
    const second = await load()
    expect(second.store.getState().enabled).toBe(false)
    await second.store.getState().refresh()
    expect(second.seen).toEqual([false])
  })

  it('老后端（字段缺失）：当关，换一次（与 1.0 之前一致），写 0；下次启动不再换', async () => {
    api.fetchAiCapabilities.mockResolvedValue({})
    const first = await load()
    await first.store.getState().refresh()
    expect(first.seen).toEqual([true, false])
    const second = await load()
    await second.store.getState().refresh()
    expect(second.seen).toEqual([false])
  })

  it('能力读不到（网络 / 报错）：当没变，不写缓存、不换版', async () => {
    api.fetchAiCapabilities.mockRejectedValue(new Error('down'))
    const { store, seen } = await load()
    await store.getState().refresh()
    expect(seen).toEqual([true])
    expect(window.localStorage.getItem(NEW_KEY)).toBeNull()
  })

  it('localStorage 读写都抛错：不崩，初值按缺省（开）', async () => {
    const get = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    const set = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    try {
      api.fetchAiCapabilities.mockResolvedValue({ data_figure_enabled: true })
      const { store, seen } = await load()
      expect(store.getState().enabled).toBe(true)
      await expect(store.getState().refresh()).resolves.toBeUndefined()
      expect(seen).toEqual([true])
    } finally {
      get.mockRestore()
      set.mockRestore()
    }
  })

  it('没有后端的构建（试用版 / 内嵌画布）：入口挂载前钉成关且已定，不请求、不写缓存；全程为假', async () => {
    const { store, seen } = await load()
    const mod = await import('@/store/tafFlagStore')
    mod.pinTafFlagOff()
    expect(store.getState()).toMatchObject({ enabled: false, settled: true })
    await store.getState().refresh()
    expect(api.fetchAiCapabilities).not.toHaveBeenCalled()
    expect(window.localStorage.getItem(NEW_KEY)).toBeNull()
    expect(seen).toEqual([true, false]) // 钉之前的初值只存在于模块求值与入口 setState 之间，没有渲染
  })

  it('试用版与内嵌画布两个入口都在渲染前调了 pinTafFlagOff', async () => {
    const { readFileSync } = await import('node:fs')
    for (const entry of ['src/playground/main.tsx', 'src/mcp/main.tsx']) {
      const src = readFileSync(entry, 'utf8')
      const pin = src.indexOf('pinTafFlagOff()')
      expect(pin, entry).toBeGreaterThan(0)
      expect(pin, entry).toBeLessThan(src.indexOf('createRoot(rootEl).render('))
    }
  })
})
