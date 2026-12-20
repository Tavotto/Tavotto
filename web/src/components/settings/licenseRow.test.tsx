/**
 * 设置 › 关于与更新里的授权行（ADR 0193 §八）：入口没开整块不渲染；未激活 → 激活码胶囊（2026-11-28）→ 激活；失败一句话 + 一颗按钮。
 * 主语：`[data-license-state]` / `[data-license-action]` / `[data-license-input]`，不认文案。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { PremiumLock } from '@/components/license/PremiumLock'
import { LicenseRow } from '@/components/settings/LicenseRow'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useLicenseStore } from '@/store/licenseStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
const NONE = { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }
const ACTIVE = { ...NONE, licensed: true, state: 'active', features: ['review-plus'], exp: 1_800_000_000, email_hint: 'm***@gmail.com' }

const json = (body: unknown, status = 200) =>
  Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body), headers: new Headers() })

async function render(ui = <LicenseRow />) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{ui}</TooltipProvider>))
}
// 单例控件：最多一个匹配，多于一个就直接失败（web/AGENTS.md 禁止取第一个匹配）；没有时返回 null，供「不出现」的断言用
const q = (sel: string): HTMLElement | null => {
  const all = document.querySelectorAll<HTMLElement>(sel)
  if (all.length > 1) throw new Error(`expected at most one ${sel}, found ${all.length}`)
  return all[0] ?? null
}
const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
async function typeCode(raw: string) {
  const input = q('[data-license-input]') as HTMLInputElement
  await act(async () => {
    setter.call(input, raw)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
async function pressEnter() {
  await act(async () => {
    q('[data-license-input]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  })
}

beforeEach(() => {
  document.body.innerHTML = ''
  useLicenseStore.setState(useLicenseStore.getInitialState())
})
afterEach(async () => {
  await act(async () => root?.unmount())
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('授权行', () => {
  it('入口没开：整块不渲染', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json({ enabled: false })))
    await render()
    expect(q('[data-license-state]')).toBeNull()
  })

  it('未激活 → 输入激活码 → 激活成功变成已激活行', async () => {
    const fetchMock = vi.fn((u: string, _init?: RequestInit) => (u.includes('/activate') ? json(ACTIVE) : json(NONE)))
    vi.stubGlobal('fetch', fetchMock)
    await render()
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('none')
    expect(q('[data-license-input]')).toBeNull()
    await act(async () => q('[data-license-action="enter"]')!.click())
    expect(q('[data-license-input]')).not.toBeNull()
    // 粘贴进来带前缀、短横、小写都认；交给 activate() 的是标准写法
    await typeCode(' tvk-aaaa-bbbb-cccc ')
    expect((q('[data-license-input]') as HTMLInputElement).value).toBe('AAAABBBBCCCC')
    await pressEnter()
    const call = fetchMock.mock.calls.find((c) => String(c[0]).includes('/api/license/activate'))!
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ code: 'TVK-AAAA-BBBB-CCCC' })
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('active')
    expect(q('[data-license-line]')?.textContent).toContain('m***@gmail.com')
    expect(q('[data-license-action="release"]')).not.toBeNull()
    // 这一次激活成功：胶囊停在「已激活」上（随后收起）
    expect(q('[data-license-capsule]')?.dataset.licenseCapsule).toBe('done')
  })

  it('填满 12 位自动提交一次；没改码不重复提交', async () => {
    vi.useFakeTimers()
    try {
      const fetchMock = vi.fn((u: string) => (u.includes('/activate') ? json({ ok: false, error: 'invalid_code' }, 400) : json(NONE)))
      vi.stubGlobal('fetch', fetchMock)
      await render()
      await act(async () => q('[data-license-action="enter"]')!.click())
      await typeCode('AAAABBBBCCC')
      await act(async () => vi.advanceTimersByTime(1000))
      const activations = () => fetchMock.mock.calls.filter((c) => String(c[0]).includes('/activate')).length
      expect(activations()).toBe(0)
      await typeCode('AAAABBBBCCCD')
      await act(async () => vi.advanceTimersByTime(1000))
      expect(activations()).toBe(1)
      expect(q('[data-license-state]')?.dataset.licenseState).toBe('failed:invalid_code')
      // 码不对：格子染危险色，回到输入态，不自动再提交
      expect(q('[data-license-capsule]')?.dataset.licenseCapsule).toBe('entry')
      expect(q('[data-license-capsule]')?.hasAttribute('data-bad')).toBe(true)
      await act(async () => vi.advanceTimersByTime(2000))
      expect(activations()).toBe(1)
      // Codex #2360 P2：报错后再粘贴一整串正确的码 = 整串替换并再验证一次（不是接在后面被截掉）
      await typeCode('AAAABBBBCCCD' + 'TVK-WWWW-XXXX-YYYY')
      expect((q('[data-license-input]') as HTMLInputElement).value).toBe('WWWWXXXXYYYY')
      await act(async () => vi.advanceTimersByTime(1000))
      expect(activations()).toBe(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('输入框里已有几个字时再粘贴整串 TVK-XXXX-XXXX-XXXX：整串替换并自动提交，不用先删字 / 删 TVK', async () => {
    vi.useFakeTimers()
    try {
      const fetchMock = vi.fn((u: string, _init?: RequestInit) => (u.includes('/activate') ? json(ACTIVE) : json(NONE)))
      vi.stubGlobal('fetch', fetchMock)
      await render()
      await act(async () => q('[data-license-action="enter"]')!.click())
      await typeCode('AB')
      // 浏览器的粘贴 = 把剪贴板文字接在已有内容后面再触发 input
      await typeCode('AB' + 'TVK-7Q2M-K9XD-4HRT')
      expect((q('[data-license-input]') as HTMLInputElement).value).toBe('7Q2MK9XD4HRT')
      await act(async () => vi.advanceTimersByTime(1000))
      const call = fetchMock.mock.calls.find((c) => String(c[0]).includes('/activate'))!
      expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ code: 'TVK-7Q2M-K9XD-4HRT' })
    } finally {
      vi.useRealTimers()
    }
  })

  it('已输入一半后补粘后半截（无前缀）仍接在后面', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(NONE)))
    await render()
    await act(async () => q('[data-license-action="enter"]')!.click())
    await typeCode('7Q2M')
    await typeCode('7Q2M' + 'K9XD-4HRT')
    expect((q('[data-license-input]') as HTMLInputElement).value).toBe('7Q2MK9XD4HRT')
  })

  it('胶囊上直接 ⌘V（还没展开）：带 TVK、换行、前后空白的整串一次填满', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(NONE)))
    await render()
    const ev = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'clipboardData', { value: { getData: () => '\n 激活码：TVK-7Q2M-K9XD-4HRT \n' } })
    await act(async () => {
      q('[data-license-action="enter"]')!.dispatchEvent(ev)
    })
    expect((q('[data-license-input]') as HTMLInputElement).value).toBe('7Q2MK9XD4HRT')
  })

  it('autoEnter（从 Pro 入口进来）：没激活就直接展开格子；已激活不展开', async () => {
    vi.useFakeTimers()
    try {
      vi.stubGlobal('fetch', vi.fn(() => json(NONE)))
      await render(<LicenseRow autoEnter />)
      expect(q('[data-license-input]')).toBeNull()
      await act(async () => vi.advanceTimersByTime(400))
      expect(q('[data-license-input]')).not.toBeNull()
      await act(async () => root.unmount())
      useLicenseStore.setState(useLicenseStore.getInitialState())
      vi.stubGlobal('fetch', vi.fn(() => json(ACTIVE)))
      await render(<LicenseRow autoEnter />)
      await act(async () => vi.advanceTimersByTime(400))
      expect(q('[data-license-capsule]')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('购买：只在系统浏览器打开官网价格页，不调 checkout', async () => {
    const fetchMock = vi.fn((_u: string) => json(NONE))
    const open = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    vi.stubGlobal('open', open)
    await render()
    await act(async () => q('[data-license-action="buy"]')!.click())
    expect(open).toHaveBeenCalledTimes(1)
    expect(String(open.mock.calls[0][0])).toMatch(/\/premium\/$/)
    expect(fetchMock.mock.calls.some((c) => String(c[0]).includes('/checkout'))).toBe(false)
  })

  it('device_limit：一句话 + 一颗「再试一次」（用格子里的码重提），不弹窗', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => (u.includes('/activate') ? json({ ok: false, error: 'device_limit' }, 409) : json(NONE))),
    )
    await render()
    await act(async () => q('[data-license-action="enter"]')!.click())
    await typeCode('TVK-AAAA-BBBB-CCCC')
    await pressEnter()
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('failed:device_limit')
    // 不是码的错：不染色，码留着
    expect(q('[data-license-capsule]')?.hasAttribute('data-bad')).toBe(false)
    expect((q('[data-license-input]') as HTMLInputElement).value).toBe('AAAABBBBCCCC')
    expect(q('[data-license-action="retry"]')).not.toBeNull()
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })

  it('Codex #2071 P2 过期：续费之外还能「刷新」取回续费后的到期日；吊销：能输入新的激活码', async () => {
    const EXPIRED = { ...NONE, state: 'expired', exp: 1_700_000_000 }
    const fetchMock = vi.fn((u: string) => (u.includes('/refresh') ? json(ACTIVE) : json(EXPIRED)))
    vi.stubGlobal('fetch', fetchMock)
    await render()
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('expired')
    expect(q('[data-license-action="renew"]')).not.toBeNull()
    await act(async () => q('[data-license-action="refresh"]')!.click())
    expect(fetchMock.mock.calls.some((c) => String(c[0]).includes('/api/license/refresh'))).toBe(true)
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('active')
    await act(async () => root.unmount())

    useLicenseStore.setState(useLicenseStore.getInitialState())
    vi.stubGlobal('fetch', vi.fn(() => json({ ...NONE, state: 'revoked' })))
    await render()
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('revoked')
    await act(async () => q('[data-license-action="enter"]')!.click())
    expect(q('[data-license-input]')).not.toBeNull()
  })

  it('续费：给本机这一份建付款页（renew），不去官网价格页；建失败时「重试」重做续费', async () => {
    // 浏览器里先占住空白标签（等回包再开会被弹窗拦截），拿到地址再导航
    const tab = { opener: {} as unknown, closed: false, close: vi.fn(), location: { replace: vi.fn() } }
    const open = vi.fn(() => tab)
    vi.stubGlobal('open', open)
    let down = true
    const url = 'https://checkout.stripe.com/c/pay/cs_test_x'
    const fetchMock = vi.fn((u: string, _init?: RequestInit) => {
      if (u.includes('/checkout')) return down ? Promise.reject(new TypeError('offline')) : json({ ok: true, url })
      return json(ACTIVE)
    })
    vi.stubGlobal('fetch', fetchMock)
    await render(<LicenseRow renewable />)
    await act(async () => q('[data-license-action="renew"]')!.click())
    expect(q('[data-license-state]')?.dataset.licenseState).toMatch(/^failed:/)
    expect(tab.close).toHaveBeenCalledTimes(1)
    expect(tab.location.replace).not.toHaveBeenCalled()
    down = false
    await act(async () => q('[data-license-action="retry"]')!.click())
    const calls = fetchMock.mock.calls.filter((c) => String(c[0]).includes('/api/license/checkout'))
    expect(calls.length).toBe(2)
    expect(JSON.parse((calls[1]![1] as RequestInit).body as string)).toMatchObject({
      lookup_key: expect.stringMatching(/^renew_(cny|usd)$/),
      renew: true,
    })
    expect(tab.location.replace.mock.calls).toEqual([[url]])
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('active')
  })

  it('Codex #2071 P2 解绑失败（网络）后点「重试」：重做解绑，不拿刷新顶替', async () => {
    let down = true
    const fetchMock = vi.fn((u: string) => {
      if (u.includes('/release')) return down ? Promise.reject(new TypeError('offline')) : json(NONE)
      return json(ACTIVE)
    })
    vi.stubGlobal('fetch', fetchMock)
    await render()
    await act(async () => q('[data-license-action="release"]')!.click())
    expect(q('[data-license-state]')?.dataset.licenseState).toMatch(/^failed:/)
    down = false
    const before = fetchMock.mock.calls.length
    await act(async () => q('[data-license-action="retry"]')!.click())
    const after = fetchMock.mock.calls.slice(before).map((c) => String(c[0]))
    expect(after.some((u) => u.includes('/api/license/release'))).toBe(true)
    expect(after.some((u) => u.includes('/api/license/refresh'))).toBe(false)
    expect(q('[data-license-state]')?.dataset.licenseState).toBe('none')
  })
})

describe('付费功能的灰态', () => {
  it('入口没开或已解锁：原样；未解锁：包一层灰态', async () => {
    useLicenseStore.setState({ status: { enabled: false } })
    await render(<PremiumLock feature="review-plus"><button data-x /></PremiumLock>)
    expect(q('[data-premium-lock]')).toBeNull()
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    useLicenseStore.setState({ status: NONE as never })
    await render(<PremiumLock feature="review-plus"><button data-x /></PremiumLock>)
    expect(q('[data-premium-lock="review-plus"]')?.getAttribute('aria-disabled')).toBe('true')
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    useLicenseStore.setState({ status: ACTIVE as never })
    await render(<PremiumLock feature="review-plus"><button data-x /></PremiumLock>)
    expect(q('[data-premium-lock]')).toBeNull()
  })
})


describe('创始会员铭牌', () => {
  const FOUNDER = { ...ACTIVE, founding: { no: 37, since: 1_763_000_000, name: '' } }
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!

  it('非创始会员：什么都不显示', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(ACTIVE)))
    await render()
    expect(q('[data-founding-plate]')).toBeNull()
  })

  it('创始会员：席位号 NO. 037 / 200，没刻名字时用默认名；过期了铭牌还在', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json({ ...FOUNDER, state: 'expired', licensed: false })))
    await render()
    expect(q('[data-founding-plate]')).not.toBeNull()
    expect(q('[data-founding-seat]')?.textContent).toContain('NO. 037 / 200')
    expect(q('[data-founding-name]')?.hasAttribute('data-default')).toBe(true)
  })

  it('改名：POST 到本机引擎的 plate-name（不碰 localStorage、不碰别的端点）；清空回到默认名', async () => {
    let name = ''
    const fetchMock = vi.fn((u: string, init?: RequestInit) => {
      if (u.includes('/api/license/plate-name')) name = JSON.parse(String(init?.body)).name
      return json({ ...FOUNDER, founding: { ...FOUNDER.founding, name } })
    })
    vi.stubGlobal('fetch', fetchMock)
    window.localStorage.clear()
    await render()
    const typeAndEnter = async (text: string) => {
      await act(async () => q('[data-founding-name]')!.click())
      const input = q('[data-founding-name-input]') as HTMLInputElement
      await act(async () => {
        setter.call(input, text)
        input.dispatchEvent(new Event('input', { bubbles: true }))
      })
      await act(async () => input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })))
    }
    await typeAndEnter('  林小雨  ')
    expect(q('[data-founding-shown]')?.textContent).toBe('林小雨')
    const posts = fetchMock.mock.calls.filter((c) => (c[1] as RequestInit | undefined)?.method === 'POST')
    expect(posts.map((c) => new URL(String(c[0]), 'http://x').pathname)).toEqual(['/api/license/plate-name'])
    expect(JSON.parse(String((posts[0][1] as RequestInit).body))).toEqual({ name: '林小雨' })
    expect(window.localStorage.length).toBe(0)
    await typeAndEnter('')
    expect(q('[data-founding-name]')?.hasAttribute('data-default')).toBe(true)
  })

  it('没刻名字时没有「在官网支持页展示」复选框', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(FOUNDER)))
    await render()
    expect(q('[data-founding-public]')).toBeNull()
  })

  it('刻了名字才出现复选框：默认不勾，且与改名按钮在同一行', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json({ ...FOUNDER, founding: { ...FOUNDER.founding, name: '林小雨' } })))
    await render()
    const box = q('[data-founding-public]') as HTMLInputElement
    expect(box.checked).toBe(false)
    expect(box.closest('div')).toBe(q('[data-founding-name]')!.closest('div'))
  })

  it('勾选：只 POST plate-public {public:true}，别的端点都不碰', async () => {
    let isPublic = false
    const fetchMock = vi.fn((u: string, init?: RequestInit) => {
      if (u.includes('/api/license/plate-public')) isPublic = JSON.parse(String(init?.body)).public
      return json({ ...FOUNDER, founding: { ...FOUNDER.founding, name: '林小雨', public: isPublic } })
    })
    vi.stubGlobal('fetch', fetchMock)
    await render()
    await act(async () => (q('[data-founding-public]') as HTMLInputElement).click())
    const posts = fetchMock.mock.calls.filter((c) => (c[1] as RequestInit | undefined)?.method === 'POST')
    expect(posts.map((c) => new URL(String(c[0]), 'http://x').pathname)).toEqual(['/api/license/plate-public'])
    expect(JSON.parse(String((posts[0][1] as RequestInit).body))).toEqual({ public: true })
    expect((q('[data-founding-public]') as HTMLInputElement).checked).toBe(true)
  })
})

describe('激活链接预填（ADR 0242）', () => {
  const CODE = 'TVK-ABCD-EFGH-JKMN'
  const slept = () => act(async () => void (await new Promise((r) => setTimeout(r, 450))))

  it('码填进格子、展开、焦点在「激活」上；填满也不自动提交，点「激活」才联网', async () => {
    const fetchMock = vi.fn((u: string, _init?: RequestInit) => (u.includes('/activate') ? json(ACTIVE) : json(NONE)))
    vi.stubGlobal('fetch', fetchMock)
    await render(<LicenseRow autoEnter />)
    await act(async () => void useLicenseStore.setState({ prefill: CODE }))
    await slept() // 越过自动提交的 settle（260 ms）与第二次落焦点
    expect((q('[data-license-input]') as HTMLInputElement).value).toBe('ABCDEFGHJKMN')
    expect(useLicenseStore.getState().prefill).toBeNull()
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/activate'))).toBe(false)
    const btn = q('[data-license-action="activate"]')!
    expect(document.activeElement).toBe(btn)
    await act(async () => btn.click())
    const call = fetchMock.mock.calls.find(([u]) => String(u).includes('/activate'))!
    expect(String(call[1]?.body)).toContain(CODE)
  })

  it('用户改了一格就恢复常规：填满自动提交，「激活」按钮收回', async () => {
    const fetchMock = vi.fn((u: string, _init?: RequestInit) => (u.includes('/activate') ? json(ACTIVE) : json(NONE)))
    vi.stubGlobal('fetch', fetchMock)
    await render(<LicenseRow autoEnter />)
    await act(async () => void useLicenseStore.setState({ prefill: CODE }))
    await slept()
    await typeCode('ABCDEFGHJKM') // 删掉最后一格
    expect(q('[data-license-action="activate"]')).toBeNull()
    await typeCode('ABCDEFGHJKMP') // 再填满：这一次是用户自己输入的，照常自动提交
    await slept()
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/activate'))).toBe(true)
  })

  it('不是 Pro 页那一份（没有 autoEnter）不认领预填', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(NONE)))
    await render(<LicenseRow />)
    await act(async () => void useLicenseStore.setState({ prefill: CODE }))
    await slept()
    expect(useLicenseStore.getState().prefill).toBe(CODE)
    expect(q('[data-license-input]')).toBeNull()
  })

  it('已激活：预填不会出现（入口都没有）', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json(ACTIVE)))
    await render(<LicenseRow autoEnter />)
    await act(async () => void useLicenseStore.setState({ prefill: CODE }))
    await slept()
    expect(q('[data-license-input]')).toBeNull()
    expect(q('[data-license-action="activate"]')).toBeNull()
  })
})
