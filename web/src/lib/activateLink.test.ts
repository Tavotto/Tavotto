/**
 * 官网激活链接（ADR 0242）：取码判据与壳 `src-tauri/src/activate_link.rs` 同读 `tests/golden/activate_link_vectors.json`；
 * 到达之后只预填、不覆盖已激活、入口没开就丢弃。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import golden from '../../../tests/golden/activate_link_vectors.json'
import { useLicenseStore } from '@/store/licenseStore'
import { useUiStore } from '@/store/uiStore'
import { listenActivateLinks, parseActivateCode, receiveActivateCode, ACTIVATE_LINK_DOM_EVENT } from './activateLink'

const CODE = 'TVK-ABCD-EFGH-JKMN'
const NONE = { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }

const setStatus = (status: unknown) => useLicenseStore.setState({ status: status as never })

beforeEach(() => {
  useLicenseStore.setState(useLicenseStore.getInitialState())
  useUiStore.setState({ proOpen: false })
})

describe('取码判据（与壳同一份向量）', () => {
  for (const v of golden.vectors) {
    it(v.name, () => expect(parseActivateCode(v.input)).toBe(v.expect))
  }
})

describe('链接到达之后', () => {
  it('合法码、还没激活：打开 Pro 页并预填，不联网', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    setStatus(NONE)
    expect(await receiveActivateCode(CODE)).toBe('prefilled')
    expect(useLicenseStore.getState().prefill).toBe(CODE)
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('已吊销也可以预填（吊销之后买了新码）', async () => {
    setStatus({ ...NONE, state: 'revoked' })
    expect(await receiveActivateCode(CODE)).toBe('prefilled')
  })

  it('非法码：丢弃，Pro 页不开、不预填', async () => {
    setStatus(NONE)
    for (const bad of ['', 'TVK-ABCD', 'TVK-ABCD-EFGH-JKM', 'XYZ-ABCD-EFGH-JKMN', 'TVK-<b>-EFGH-JKMN']) {
      expect(await receiveActivateCode(bad)).toBe('dropped')
    }
    expect(useLicenseStore.getState().prefill).toBeNull()
    expect(useUiStore.getState().proOpen).toBe(false)
  })

  it('已激活：不覆盖、不预填，只把 Pro 页打开给用户看当前状态', async () => {
    setStatus({ ...NONE, licensed: true, state: 'active', exp: 1_900_000_000 })
    expect(await receiveActivateCode(CODE)).toBe('opened')
    expect(useLicenseStore.getState().prefill).toBeNull()
    expect(useUiStore.getState().proOpen).toBe(true)
  })

  it('买断 / 过期同样不预填', async () => {
    for (const state of ['perpetual', 'expired', 'lapsed']) {
      useLicenseStore.setState({ prefill: null })
      setStatus({ ...NONE, state })
      expect(await receiveActivateCode(CODE)).toBe('opened')
      expect(useLicenseStore.getState().prefill).toBeNull()
    }
  })

  it('授权入口没开：整条丢弃', async () => {
    setStatus({ enabled: false })
    expect(await receiveActivateCode(CODE)).toBe('dropped')
    expect(useUiStore.getState().proOpen).toBe(false)
    expect(useLicenseStore.getState().prefill).toBeNull()
  })

  it('状态还没问过：先问一次再决定', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(NONE), headers: new Headers() })))
    expect(await receiveActivateCode(CODE.toLowerCase())).toBe('prefilled')
    expect(useLicenseStore.getState().prefill).toBe(CODE)
    vi.unstubAllGlobals()
  })
})

describe('DOM 接缝', () => {
  it('收到事件走同一道校验；取消订阅后不再响应', async () => {
    setStatus(NONE)
    const off = listenActivateLinks()
    window.dispatchEvent(new CustomEvent(ACTIVATE_LINK_DOM_EVENT, { detail: { code: 'nope' } }))
    await Promise.resolve()
    expect(useLicenseStore.getState().prefill).toBeNull()
    window.dispatchEvent(new CustomEvent(ACTIVATE_LINK_DOM_EVENT, { detail: { code: CODE } }))
    await vi.waitFor(() => expect(useLicenseStore.getState().prefill).toBe(CODE))
    off()
    useLicenseStore.setState({ prefill: null })
    window.dispatchEvent(new CustomEvent(ACTIVATE_LINK_DOM_EVENT, { detail: { code: CODE } }))
    await Promise.resolve()
    expect(useLicenseStore.getState().prefill).toBeNull()
  })
})
