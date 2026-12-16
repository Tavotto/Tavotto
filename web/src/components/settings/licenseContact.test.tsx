/**
 * 授权激活失败时的「联系作者」（那一句失败提示下的次要入口）：
 *   - 只在「重试不会好」（local_storage / client_error）或「重试过一次仍失败」（network / server 的第二次起）出现；
 *   - 点了打开现有的联系作者窗，预填标题与失败码、预先勾选附带诊断信息，且**不含激活码**；
 *   - 联系作者功能关着（capability = null）时不出现。
 * 主语：`[data-license-contact]` / `[data-license-state]`，不认文案。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { LicenseRow } from '@/components/settings/LicenseRow'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { ContactCapability, LicenseFailureCode } from '@/lib/api'
import { useContactStore } from '@/store/contactStore'
import { contactOffered, useLicenseStore } from '@/store/licenseStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
const NONE = { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }
const CAP = { max_attachments: 5, max_total_bytes: 50 * 1024 * 1024 } as unknown as ContactCapability
const CODE = 'AAAABBBBCCCC'

const json = (body: unknown, status = 200) =>
  Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body), headers: new Headers() })

async function render() {
  const host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><LicenseRow /></TooltipProvider>))
}
const contactLink = () => document.querySelector<HTMLElement>('[data-license-contact]')
const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
async function submitCode() {
  const input = document.querySelector<HTMLInputElement>('[data-license-input]')!
  await act(async () => {
    setter.call(input, CODE)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  })
}
/** 激活请求一律回这个失败码；其余请求回「未激活」 */
function failWith(error: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn((u: string) => {
      if (!u.includes('/api/license/activate')) return json(NONE)
      return json({ ok: false, error }, 400)
    }),
  )
}

beforeEach(() => {
  document.body.innerHTML = ''
  useLicenseStore.setState(useLicenseStore.getInitialState())
  useContactStore.setState({ ...useContactStore.getInitialState(), capability: CAP })
})
afterEach(async () => {
  await act(async () => root?.unmount())
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('contactOffered 判据', () => {
  const CODES: LicenseFailureCode[] = [
    'invalid_code', 'device_limit', 'device_cooldown', 'revoked', 'expired', 'price_unavailable',
    'rate_limited', 'network', 'server', 'local_storage', 'client_error',
  ]
  it('重试不会好的码：第一次失败就出现', () => {
    for (const c of ['local_storage', 'client_error'] as const) expect(contactOffered(c, 1)).toBe(true)
  })
  it('network / server：第一次不出现，重试过一次仍失败才出现', () => {
    for (const c of ['network', 'server'] as const) {
      expect(contactOffered(c, 1)).toBe(false)
      expect(contactOffered(c, 2)).toBe(true)
    }
  })
  it('其余码（有明确下一步）无论失败几次都不出现；没有失败也不出现', () => {
    const rest = CODES.filter((c) => !['local_storage', 'client_error', 'network', 'server'].includes(c))
    for (const c of rest) expect(contactOffered(c, 9)).toBe(false)
    expect(contactOffered(null, 9)).toBe(false)
  })
})

describe('授权行的「联系作者」', () => {
  it('local_storage：第一次失败就出现；点了打开联系作者窗，预填标题 + 失败码、预先勾选诊断、不含激活码', async () => {
    failWith('local_storage')
    await render()
    await act(async () => document.querySelector<HTMLElement>('[data-license-action="enter"]')!.click())
    expect(contactLink()).toBeNull()
    await submitCode()
    expect(document.querySelector('[data-license-state]')?.getAttribute('data-license-state')).toBe('failed:local_storage')
    expect(contactLink()).not.toBeNull()
    expect(useContactStore.getState().open).toBe(false)
    await act(async () => contactLink()!.click())
    const s = useContactStore.getState()
    expect(s.open).toBe(true)
    expect(s.view).toBe('write')
    expect(s.draft.subject).not.toBe('')
    expect(s.draft.body).toContain('local_storage')
    expect(s.draft.attachDiag).toBe(true)
    // 激活码绝不进预填内容（任何写法）
    for (const text of [s.draft.subject, s.draft.body]) {
      expect(text).not.toContain(CODE)
      expect(text).not.toContain('TVK')
    }
  })

  it('network：第一次失败不出现；点「再试一次」再失败，第二次起出现', async () => {
    failWith('network')
    await render()
    await act(async () => document.querySelector<HTMLElement>('[data-license-action="enter"]')!.click())
    await submitCode()
    expect(document.querySelector('[data-license-state]')?.getAttribute('data-license-state')).toBe('failed:network')
    expect(contactLink()).toBeNull()
    await act(async () => document.querySelector<HTMLElement>('[data-license-action="retry"]')!.click())
    expect(contactLink()).not.toBeNull()
  })

  it('network 只失败一次（failCount = 1）：不出现', async () => {
    useLicenseStore.setState({ status: NONE as never, failure: 'network', failCount: 1 })
    await render()
    expect(contactLink()).toBeNull()
  })

  it('有明确下一步的码不出现（invalid_code / device_limit / rate_limited）', async () => {
    useLicenseStore.setState({ status: NONE as never, failure: 'device_limit', failCount: 5 })
    await render()
    expect(contactLink()).toBeNull()
    for (const f of ['invalid_code', 'rate_limited'] as const) {
      await act(async () => useLicenseStore.setState({ failure: f, failCount: 5 }))
      expect(contactLink()).toBeNull()
    }
  })

  it('联系作者功能关着（capability = null）：不出现', async () => {
    useContactStore.setState({ capability: null })
    useLicenseStore.setState({ status: NONE as never, failure: 'local_storage', failCount: 1 })
    await render()
    expect(contactLink()).toBeNull()
  })

  it('用户已经写了标题 / 正文：预填只补空位，不盖掉', async () => {
    useContactStore.setState({ draft: { ...useContactStore.getState().draft, subject: '我的标题', body: '' } })
    useLicenseStore.setState({ status: NONE as never, failure: 'client_error', failCount: 1 })
    await render()
    await act(async () => contactLink()!.click())
    const d = useContactStore.getState().draft
    expect(d.subject).toBe('我的标题')
    expect(d.body).toContain('client_error')
  })
})
