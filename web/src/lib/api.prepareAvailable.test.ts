/** 「让 AI 整理数据」可用探测：只读「读懂数据」的选择，不再对编出来的会话号发请求（否则每次打开项目控制台都有一条红色 404） */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { aiDataPrepareAvailable } from './api'

const realFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = realFetch
})

const serve = (status: number, body: unknown) => {
  const spy = vi.fn(async () => new Response(JSON.stringify(body), { status }))
  globalThis.fetch = spy as unknown as typeof fetch
  return spy
}
const urls = (spy: ReturnType<typeof serve>) => spy.mock.calls.map((c) => String((c as unknown[])[0]))

describe('aiDataPrepareAvailable', () => {
  it('子开关开着 = 可用，且只请求 data-understanding', async () => {
    const spy = serve(200, { understanding: { state: 'on', prepare: true } })
    expect(await aiDataPrepareAvailable()).toBe(true)
    expect(urls(spy).every((u) => u.includes('/api/ai/data-understanding'))).toBe(true)
    expect(urls(spy).some((u) => u.includes('data-prepare'))).toBe(false)
  })
  it('子开关关着 = 不可用', async () => {
    serve(200, { understanding: { state: 'on', prepare: false } })
    expect(await aiDataPrepareAvailable()).toBe(false)
  })
  it('总开关关着（404 taf_disabled）= 不可用', async () => {
    serve(404, { error: 'x', code: 'taf_disabled' })
    expect(await aiDataPrepareAvailable()).toBe(false)
  })
})
