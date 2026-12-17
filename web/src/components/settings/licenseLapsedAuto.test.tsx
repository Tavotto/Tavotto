/**
 * 「需要联网确认一下授权」（lapsed）由后台自己办：载入时静默刷新、失败按退避重试，连续失败 3 次才露出那句话与「现在确认」。
 * 主语：`[data-license-line]` 的文字是否出现、`[data-license-action="refresh"]` 是否出现；不认文案内容。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { LicenseRow } from '@/components/settings/LicenseRow'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { LAPSED_HINT_AFTER, useLicenseStore } from '@/store/licenseStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
const BASE = { enabled: true, licensed: false, features: [], exp: 1_800_000_000, email_hint: 'm***@gmail.com', needs_refresh: false }
const LAPSED = { ...BASE, state: 'lapsed' }
const ACTIVE = { ...BASE, licensed: true, state: 'active' }
const json = (body: unknown, status = 200) =>
  Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body), headers: new Headers() })
const q = (sel: string) => document.querySelector<HTMLElement>(sel)

async function render() {
  const host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><LicenseRow /></TooltipProvider>))
}
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const refreshes = (f: ReturnType<typeof vi.fn>) => f.mock.calls.filter((c) => String(c[0]).includes('/api/license/refresh')).length

beforeEach(() => {
  vi.useFakeTimers()
  document.body.innerHTML = ''
  useLicenseStore.setState(useLicenseStore.getInitialState())
  useLicenseStore.getState().autoRefreshLapsed() // 状态已不是 lapsed：清掉上一条用例留下的排期
})
afterEach(async () => {
  await act(async () => root?.unmount())
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('lapsed 后台自动确认', () => {
  it('载入即静默刷新，成功后从头到尾没出现过那句话与按钮', async () => {
    const f = vi.fn((u: string) => (u.includes('/refresh') ? json(ACTIVE) : json(LAPSED)))
    vi.stubGlobal('fetch', f)
    await render()
    expect(q('[data-license-line]')?.textContent).toBe('')
    expect(q('[data-license-action="refresh"]')).toBeNull()
    await advance(10)
    expect(refreshes(f)).toBe(1)
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('active')
    expect(q('[data-license-action="refresh"]')).toBeNull()
  })

  it('失败按退避重试；连续失败 3 次才露出那句话和「现在确认」；之后后台仍在试，成功即消失', async () => {
    let ok = false
    const f = vi.fn((u: string) => (u.includes('/refresh') ? (ok ? json(ACTIVE) : json({ ok: false, error: 'network' }, 502)) : json(LAPSED)))
    vi.stubGlobal('fetch', f)
    await render()
    await advance(10) // 第 1 次失败（立即）
    expect(refreshes(f)).toBe(1)
    expect(q('[data-license-action="refresh"]')).toBeNull()
    await advance(61_000) // 第 2 次：跨过引擎 60 s 节流
    expect(refreshes(f)).toBe(2)
    expect(q('[data-license-action="refresh"]')).toBeNull()
    await advance(120_000) // 第 3 次：连续失败达到阈值
    expect(refreshes(f)).toBe(LAPSED_HINT_AFTER)
    expect(q('[data-license-action="refresh"]')).not.toBeNull()
    expect(q('[data-license-line]')?.textContent).not.toBe('')
    ok = true
    await advance(300_000)
    expect(refreshes(f)).toBe(4)
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('active')
    expect(q('[data-license-action="refresh"]')).toBeNull()
  })

  it('联网恢复（online）从头再来，立即试一次', async () => {
    let ok = false
    const f = vi.fn((u: string) => (u.includes('/refresh') ? (ok ? json(ACTIVE) : json({ ok: false, error: 'network' }, 502)) : json(LAPSED)))
    vi.stubGlobal('fetch', f)
    await render()
    await advance(181_010)
    expect(q('[data-license-action="refresh"]')).not.toBeNull()
    ok = true
    await act(async () => { window.dispatchEvent(new Event('online')); await vi.advanceTimersByTimeAsync(10) })
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('active')
  })

  it('被引擎节流挡回（refreshed: false）不算失败，不提前露出提示（Codex #3086）', async () => {
    const f = vi.fn((u: string) => (u.includes('/refresh') ? json({ ...LAPSED, refreshed: false }) : json(LAPSED)))
    vi.stubGlobal('fetch', f)
    await render()
    await advance(10)
    await advance(61_000)
    await advance(61_000)
    await advance(61_000)
    expect(refreshes(f)).toBe(4)
    expect(useLicenseStore.getState().lapsedFails).toBe(0)
    expect(q('[data-license-action="refresh"]')).toBeNull()
  })

  it('已吊销 / 已到期的回应：不再重试，直接露出手动入口', async () => {
    const f = vi.fn((u: string) => (u.includes('/refresh') ? json({ ok: false, error: 'revoked' }, 403) : json(LAPSED)))
    vi.stubGlobal('fetch', f)
    await render()
    await advance(10)
    await advance(60_000)
    expect(refreshes(f)).toBe(1)
    expect(q('[data-license-action="refresh"]')).not.toBeNull()
  })
})
