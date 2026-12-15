import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { __resetMathForTests, mathBoxOf, mathInterrupted, mathPathData, retryInterruptedMath, subscribeMath } from './mathtext'

const BOX = { ok: true, width: 2, ascent: 0.8, descent: 0.2, segments: [['M', 0, -0.2], ['L', 2, 0.8], ['Z']] }

describe('公式排版结果的前端缓存（ADR 0152 PR 4）', () => {
  let calls: unknown[] = []
  beforeEach(() => {
    calls = []
    __resetMathForTests()
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body))
      calls.push(body)
      return new Response(
        JSON.stringify({ ok: true, results: body.items.map((it: { src: string }) => (it.src === 'bad' ? { ok: false, error: 'E' } : BOX)) }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('同一拍里要的合成一次请求；结果到达时通知、之后直接命中', async () => {
    const seen: number[] = []
    const off = subscribeMath(() => seen.push(1))
    expect(mathBoxOf('x', 'serif')).toBeUndefined()
    expect(mathBoxOf('bad', 'serif')).toBeUndefined()
    expect(mathBoxOf('x', 'serif')).toBeUndefined() // 在途：不重复排
    await vi.waitFor(() => expect(seen.length).toBeGreaterThan(0))
    off()
    expect(calls).toEqual([{ items: [{ src: 'x', family: 'serif' }, { src: 'bad', family: 'serif' }] }])
    expect(mathBoxOf('x', 'serif')).toEqual(BOX)
    expect(mathBoxOf('bad', 'serif')).toEqual({ ok: false, error: 'E' })
    expect(mathBoxOf('x', 'sans-serif')).toBeUndefined() // 族不同是另一条
  })

  it('轮廓段 → SVG d：y 翻成向下', () => {
    expect(mathPathData(BOX)).toBe('M 0 0.2 L 2 -0.8 Z')
  })
})

describe('回答形状不对也不抛（未处理的拒绝会让整个测试进程判败）', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('fetch 回的 JSON 没有 results：不记结果，重试只取中断的公式', async () => {
    __resetMathForTests()
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json({ ok: true, results: [BOX] }))
      .mockResolvedValueOnce(Response.json({}))
      .mockResolvedValueOnce(Response.json({ ok: true, results: [BOX] }))
    vi.stubGlobal('fetch', fetch)
    mathBoxOf('x', 'serif')
    await vi.waitFor(() => expect(mathBoxOf('x', 'serif')).toEqual(BOX))
    expect(mathBoxOf('z', 'serif')).toBeUndefined()
    await vi.waitFor(() => expect(mathInterrupted('z', 'serif')).toBe(true))
    expect(mathBoxOf('z', 'serif')).toBeUndefined()
    retryInterruptedMath(['x', 'z', 'z'], 'serif')
    retryInterruptedMath(['z'], 'serif')
    await vi.waitFor(() => expect(mathBoxOf('z', 'serif')).toEqual(BOX))
    expect(mathInterrupted('z', 'serif')).toBe(false)
    expect(fetch).toHaveBeenCalledTimes(3)
    expect(JSON.parse(fetch.mock.calls[2][1].body).items).toEqual([{ src: 'z', family: 'serif' }])
  })
})
