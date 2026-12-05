/**
 * 外部审阅的线路（ADR 0233）：界面语言 → `cn` / `global` 只有一处映射；新建链接与查额度的请求带它；
 * 启动（审阅可用时）与切换界面语言时各向引擎报一次；界面上不出现线路。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { fetchReviewQuota, shareReview } from '@/lib/api'
import { setLocale } from '@/i18n'
import { currentReviewLine, reviewLineFor } from '@/lib/reviewLine'
import { useReviewStore } from '@/store/reviewStore'

const calls: { url: string; body: unknown }[] = []

beforeEach(() => {
  calls.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined })
      const payload = String(url).includes('/capability') ? { enabled: true } : { ok: true, new_left: 1 }
      return new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }),
  )
})

afterEach(async () => {
  vi.unstubAllGlobals()
  await setLocale('zh-CN')
})

const reviewCalls = () => calls.filter((c) => c.url.includes('/api/review/'))

describe('reviewLineFor', () => {
  it('maps every zh* tag to cn and anything else to global', () => {
    for (const tag of ['zh', 'zh-CN', 'zh_CN', 'zh-Hans', 'zh-TW', 'ZH-cn']) expect(reviewLineFor(tag)).toBe('cn')
    for (const tag of ['en', 'en-US', 'ja', 'fr-FR', 'de', '', null, undefined, 'zhx', 'azh']) {
      expect(reviewLineFor(tag)).toBe('global')
    }
  })

  it('follows the UI language', async () => {
    await setLocale('zh-CN')
    expect(currentReviewLine()).toBe('cn')
    await setLocale('en-US')
    expect(currentReviewLine()).toBe('global')
  })
})

describe('requests carry the line', () => {
  it('share and quota use the line of the current UI language', async () => {
    await setLocale('en-US')
    await shareReview({ kind: 'figure', id: 'a' }, 't', '', { canvas: { page_w_mm: 1, page_h_mm: 1, objects: [] } } as never)
    await fetchReviewQuota()
    await fetchReviewQuota('rs_abcdefghijklmnop')
    const [share, quota, quotaFor] = reviewCalls()
    expect((share.body as { line: string }).line).toBe('global')
    expect(quota.url).toContain('line=global')
    expect(quotaFor.url).toContain('line=global')
    expect(quotaFor.url).toContain('share_id=rs_abcdefghijklmnop')

    calls.length = 0
    await setLocale('zh-CN')
    await shareReview({ kind: 'figure', id: 'a' }, 't', '', { canvas: { page_w_mm: 1, page_h_mm: 1, objects: [] } } as never)
    await fetchReviewQuota()
    const [share2, quota2] = reviewCalls()
    expect((share2.body as { line: string }).line).toBe('cn')
    expect(quota2.url).toContain('line=cn')
  })
})

describe('reporting the line to the engine', () => {
  it('reports once when review is available and again on every language change', async () => {
    await setLocale('en-US')
    useReviewStore.setState({ enabled: false })
    const stop = useReviewStore.getState().watch()
    try {
      await useReviewStore.getState().loadCapability()
      await vi.waitFor(() => expect(reviewCalls().filter((c) => c.url.endsWith('/api/review/line'))).toHaveLength(1))
      expect(reviewCalls().find((c) => c.url.endsWith('/api/review/line'))?.body).toEqual({ line: 'global' })

      await setLocale('zh-CN')
      await vi.waitFor(() => expect(reviewCalls().filter((c) => c.url.endsWith('/api/review/line'))).toHaveLength(2))
      expect(reviewCalls().filter((c) => c.url.endsWith('/api/review/line')).at(-1)?.body).toEqual({ line: 'cn' })
    } finally {
      stop()
    }
  })

  it('stays silent while review is unavailable and after the watcher is stopped', async () => {
    useReviewStore.setState({ enabled: false })
    const stop = useReviewStore.getState().watch()
    await setLocale('en-US')
    await setLocale('zh-CN')
    expect(reviewCalls().filter((c) => c.url.endsWith('/api/review/line'))).toHaveLength(0)
    stop()
    useReviewStore.setState({ enabled: true })
    await setLocale('en-US')
    expect(reviewCalls().filter((c) => c.url.endsWith('/api/review/line'))).toHaveLength(0)
    useReviewStore.setState({ enabled: false })
  })
})
