/**
 * Pro 页：四种状态（未激活 / 已激活 / 创始 / 已过期）各自该有什么、不该有什么。
 * 主语：`data-pro-*` 稳定锚点，不认文案；数据由 `/api/license/{status,usage}` 的假响应给。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// licenseStore 在授权变化时会 fire-and-forget `import('./aiStore')`（整张 svgStyle / pathGeom 依赖图），
// 用例结束后才加载就撞上环境拆除（EnvironmentTeardownError）。本文件只测 Pro 页，不关心连接视图：换成桩。
const loadCaps = vi.hoisted(() => vi.fn())
vi.mock('@/store/aiStore', () => ({ useAiStore: { getState: () => ({ loadCaps }) } }))

import { TooltipProvider } from '@/components/ui/Tooltip'
import { t as translate } from '@/i18n'
import { formatMonthDay, formatTime } from '@/i18n/format'
import { licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { useUiStore } from '@/store/uiStore'
import { ProLinkRow } from '../settings/ProLinkRow'
import { ProDialog } from './ProDialog'
import { ProPage } from './ProPage'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
const EXP = Math.floor(Date.now() / 1000) + 200 * 86400
const BASE = { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }
const ACTIVE = {
  ...BASE,
  licensed: true,
  state: 'active',
  features: ['hosted-ai', 'review-plus'],
  exp: EXP,
  email_hint: 'l***@qq.com',
}
const ACCOUNT = { ok: true, tier: { key: 'year', term_days: 365 }, devices: { used: 1, limit: 2 }, paid_at: 1_760_000_000, exp: EXP }
const FOUNDING = { no: 37, since: 1_763_000_000, name: '' }

const json = (body: unknown, status = 200) =>
  Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body), headers: new Headers() })

/** `usage`：`{agent_used, review_new_left}` 或 null（取不到）；`account`：账户详情或 null（取不到） */
function mockApi(status: unknown, usage: { agent_used: number | null; review_new_left: number | null; period?: unknown; day_reset_at?: number } | null, account: unknown | null = ACCOUNT) {
  vi.stubGlobal(
    'fetch',
    vi.fn((u: string) => {
      const path = new URL(u, 'http://x').pathname
      if (path.endsWith('/license/usage')) return usage ? json({ agent_used: usage.agent_used, period: usage.period, day_reset_at: usage.day_reset_at }) : json({ error: 'x' }, 404)
      if (path.endsWith('/review/quota')) return usage ? json({ new_left: usage.review_new_left, update_left: null }) : json({ error: 'x' }, 404)
      if (path.endsWith('/license/account')) return account ? json(account) : json({ ok: false })
      return json(status)
    }),
  )
}
async function render(ui = <ProPage />) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{ui}</TooltipProvider>))
}
const q = (sel: string) => document.querySelector<HTMLElement>(sel)

beforeEach(() => {
  document.body.innerHTML = ''
  useLicenseStore.setState(useLicenseStore.getInitialState())
  useUiStore.setState({ proOpen: false })
})
afterEach(async () => {
  vi.useRealTimers()
  await act(async () => root?.unmount())
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('Pro 页：银行卡自动续费', () => {
  const AUTO = { ...ACCOUNT, tier: { key: 'sprint', term_days: 30 }, auto_renew: { next_at: EXP - 2 * 86400 } }

  it('没开：照旧是「续费」与剩余天数', async () => {
    mockApi(ACTIVE, null)
    await render()
    expect(q('[data-license-action="renew"]')).not.toBeNull()
    expect(q('[data-license-action="manage"]')).toBeNull()
    expect(q('[data-pro-row="days"]')).not.toBeNull()
  })

  it.each([
    ['在用', ACTIVE],
    ['扣款没成、已过期', { ...BASE, state: 'expired', exp: 1_760_000_000 }],
  ])('开着（%s）：给「管理自动续费」，不给「续费」（免得重复付款），不显示剩余天数', async (_n, status) => {
    mockApi(status, null, AUTO)
    await render()
    expect(q('[data-license-action="manage"]')).not.toBeNull()
    expect(q('[data-license-action="renew"]')).toBeNull()
    expect(q('[data-pro-row="days"]')).toBeNull()
  })

  it('本期没扣成（next_at 为 null）：照实显示有效期与剩余天数，按钮仍是「管理自动续费」', async () => {
    mockApi(ACTIVE, null, { ...AUTO, auto_renew: { next_at: null } })
    await render()
    expect(q('[data-license-line]')!.textContent).toContain('有效期至')
    expect(q('[data-pro-row="days"]')).not.toBeNull()
    expect(q('[data-license-action="manage"]')).not.toBeNull()
    expect(q('[data-license-action="renew"]')).toBeNull()
  })

  it('点「管理自动续费」打开 Stripe 页面；在那里取消后回到窗口，恢复成「续费」', async () => {
    const url = 'https://billing.stripe.com/p/session/test_x'
    let on = true
    const tab = { opener: {} as unknown, closed: false, close: vi.fn(), location: { replace: vi.fn() } }
    const open = vi.fn(() => tab)
    vi.stubGlobal('open', open)
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        if (u.includes('/renewal-portal')) return json({ ok: true, url })
        if (u.includes('/license/account')) return json(on ? AUTO : ACCOUNT)
        if (u.includes('/license/status')) return json(ACTIVE)
        return json({ error: 'x' }, 404)
      }),
    )
    await render()
    await act(async () => q('[data-license-action="manage"]')!.click())
    expect(tab.location.replace.mock.calls).toEqual([[url]])
    on = false
    await act(async () => void window.dispatchEvent(new Event('focus')))
    expect(q('[data-license-action="renew"]')).not.toBeNull()
    expect(q('[data-license-action="manage"]')).toBeNull()
  })
})

describe('Pro 页', () => {
  it('未激活：没有铭牌与通行证详情，不画用量；只有一句话加「了解 Pro」链接', async () => {
    mockApi(BASE, null)
    await render()
    expect(q('[data-pro-state="none"]')).not.toBeNull()
    expect(q('[data-founding-plate]')).toBeNull()
    expect(q('[data-pro-row]')).toBeNull()
    expect(q('[role="progressbar"]')).toBeNull()
    expect(q('[data-pro-usage]')).toBeNull()
    const open = vi.fn()
    vi.stubGlobal('open', open)
    await act(async () => q('[data-pro-learn] button')!.click())
    expect(String(open.mock.calls[0][0])).toMatch(/\/premium\/$/)
  })

  it('已激活：类型写在通行证那一行的名字上，下面剩余 / 电脑两行；Agent 用量进度条是已用比例；外部审阅一行字', async () => {
    mockApi(ACTIVE, { agent_used: 0.37, review_new_left: 3 })
    await render()
    expect([...document.querySelectorAll('[data-pro-row]')].map((e) => (e as HTMLElement).dataset.proRow)).toEqual([
      'days',
      'devices',
    ])
    expect(q('[data-license-action="renew"]')).not.toBeNull() // 通行证块里有续费入口
    expect(q('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('37')
    expect(q('[data-pro-usage-pct]')?.textContent).toContain('37')
    expect(q('[data-pro-usage="review"]')?.textContent).toContain('3')
    expect(q('[data-founding-plate]')).toBeNull()
  })

  it('用到 80% 起多一行灰字；取不到用量时写「暂时看不到」而不是空进度条', async () => {
    mockApi(ACTIVE, { agent_used: 0.86, review_new_left: 0 })
    await render()
    expect(q('[data-pro-usage="agent"] [data-pro-usage-note]')).not.toBeNull()
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    useLicenseStore.setState(useLicenseStore.getInitialState())
    mockApi(ACTIVE, { agent_used: null, review_new_left: null })
    await render()
    expect(q('[role="progressbar"]')).toBeNull()
    expect(q('[data-pro-usage="agent"] [data-pro-usage-note]')).not.toBeNull()
  })

  it.each([
    ['先发期内', { agent_used: 0.05, period: { kind: 'refill', at: 1_805_000_000, front_days: 90 } }, 'front'],
    ['叠加购买，等下一笔', { agent_used: 0.05, period: { kind: 'refill', at: 1_805_000_000 } }, 'refill'],
    ['按天补充', { agent_used: 0.42, period: { kind: 'daily' } }, 'daily'],
    ['不再补充', { agent_used: 0.3, period: { kind: 'until', at: 1_805_000_000 } }, 'until'],
    ['今日到上限（优先于即将用完）', { agent_used: 0.9, period: { kind: 'daily' }, day_reset_at: 1_805_000_000 }, 'dayFull'],
    ['即将用完', { agent_used: 0.86, period: { kind: 'refill', at: 1_805_000_000 } }, 'nearEndWhen'],
    ['老服务端没给时间', { agent_used: 0.05 }, null],
  ] as const)('用量下面只说一句这是哪段时间的额度：%s', async (_name, usage, key) => {
    mockApi(ACTIVE, { review_new_left: 1, ...usage })
    await render()
    const at = 1_805_000_000_000
    const u = (k: string, v: Record<string, string> = {}) => translate(`pro.usage.${k}`, { ns: 'dialogs', ...v })
    const want = {
      front: () => u('front', { days: '90', date: formatMonthDay(at) }),
      refill: () => u('refill', { date: formatMonthDay(at) }),
      daily: () => u('daily'),
      until: () => u('until', { date: formatMonthDay(at) }),
      dayFull: () => u('dayFull', { time: formatTime(at) }),
      nearEndWhen: () => u('nearEndWhen', { when: u('refill', { date: formatMonthDay(at) }) }),
    }
    const notes = [...document.querySelectorAll('[data-pro-usage="agent"] [data-pro-usage-note]')].map((e) => e.textContent)
    expect(notes).toEqual(key ? [want[key]()] : [])
  })

  it.each([
    ['页面一直开着：到点自己重取', async () => void (await vi.advanceTimersByTimeAsync(62_000))],
    [
      '睡过了恢复时刻（定时器没走）：回到窗口时重取',
      async () => {
        vi.setSystemTime(Date.now() + 3_600_000)
        window.dispatchEvent(new Event('focus'))
      },
    ],
  ])('今日上限到恢复时刻后撤掉那句（%s）', async (_name, pass) => {
    vi.useFakeTimers()
    let calls = 0
    const reset = Math.floor(Date.now() / 1000) + 60
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        const path = new URL(u, 'http://x').pathname
        if (path.endsWith('/license/usage')) return json(++calls === 1 ? { agent_used: 0.3, day_reset_at: reset } : { agent_used: 0.3 })
        if (path.endsWith('/review/quota')) return json({ new_left: 1, update_left: null })
        if (path.endsWith('/license/account')) return json(ACCOUNT)
        return json(ACTIVE)
      }),
    )
    await render()
    expect(q('[data-pro-usage="agent"] [data-pro-usage-note]')).not.toBeNull()
    await act(async () => void window.dispatchEvent(new Event('focus'))) // 没到点：不重取
    expect(calls).toBe(1)
    await act(pass)
    expect(calls).toBe(2)
    expect(q('[data-pro-usage="agent"] [data-pro-usage-note]')).toBeNull()
  })

  it('用量请求还没回来：画占位短横、不写「暂不可用」；请求结束仍没有值才写', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((r) => {
      release = r
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        const path = new URL(u, 'http://x').pathname
        if (path.endsWith('/license/usage')) return gate.then(() => json({ agent_used: null }))
        if (path.endsWith('/review/quota')) return gate.then(() => json({ new_left: null, update_left: null }))
        if (path.endsWith('/license/account')) return json(ACCOUNT)
        return json(ACTIVE)
      }),
    )
    await render()
    expect(document.querySelectorAll('[data-pro-usage-loading]').length).toBe(2)
    expect(q('[data-pro-usage-note]')).toBeNull()
    await act(async () => release())
    expect(q('[data-pro-usage-loading]')).toBeNull()
    expect(document.querySelectorAll('[data-pro-usage-note]').length).toBe(2)
  })

  it('创始会员：页顶一枚铭牌（只有一枚，授权那一行里不再重复）', async () => {
    mockApi({ ...ACTIVE, founding: FOUNDING }, { agent_used: 0.1, review_new_left: 1 })
    await render()
    expect(document.querySelectorAll('[data-founding-plate]').length).toBe(1)
  })

  it('已过期：铭牌还在；有类型与电脑、没有剩余天数；用量写「已到期」', async () => {
    mockApi({ ...ACTIVE, licensed: false, state: 'expired', founding: FOUNDING }, null)
    await render()
    expect(q('[data-founding-plate]')).not.toBeNull()
    expect([...document.querySelectorAll('[data-pro-row]')].map((e) => (e as HTMLElement).dataset.proRow)).toEqual([
      'devices',
    ])
    expect(q('[data-license-action="renew"]')).not.toBeNull()
    expect(q('[role="progressbar"]')).toBeNull()
    expect(document.querySelectorAll('[data-pro-usage-note]').length).toBe(2)
  })

  it('已过期：打开这一页就静默刷新一次授权（后台过期 30 天后不再每天刷新，续费后靠这一次生效）', async () => {
    mockApi({ ...ACTIVE, licensed: false, state: 'expired', founding: FOUNDING }, null)
    await render()
    const calls = (fetch as unknown as { mock: { calls: [string, RequestInit?][] } }).mock.calls
    expect(calls.filter(([u]) => new URL(u, 'http://x').pathname.endsWith('/license/refresh')).length).toBe(1)
  })

  it('已过期、静默刷新拿回 Tavotto Agent：重读 AI 连接视图（与手动刷新同一条通知）', async () => {
    loadCaps.mockClear()
    const expired = { ...ACTIVE, licensed: false, state: 'expired', features: [] }
    // 服务端续费过：刷新一次之后，本机引擎的各个接口都回有效（假服务器要有状态，否则页面在过期 / 有效之间来回刷）
    let renewed = false
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        const path = new URL(u, 'http://x').pathname
        if (path.endsWith('/license/refresh')) renewed = true
        if (path.endsWith('/license/account')) return json(ACCOUNT)
        if (path.endsWith('/license/usage') || path.endsWith('/review/quota')) return json({ error: 'x' }, 404)
        return json(renewed ? ACTIVE : expired)
      }),
    )
    await render()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0))
    })
    const st = useLicenseStore.getState().status
    expect(licenseVisible(st) && st.state).toBe('active')
    expect(loadCaps).toHaveBeenCalledWith(true)
  })

  it('有效期内：打开这一页不刷新授权', async () => {
    mockApi(ACTIVE, { agent_used: 0.1, review_new_left: 1 })
    await render()
    const calls = (fetch as unknown as { mock: { calls: [string, RequestInit?][] } }).mock.calls
    expect(calls.some(([u]) => new URL(u, 'http://x').pathname.endsWith('/license/refresh'))).toBe(false)
  })

  it('买断（在线期内）：类型「买断」、剩余天数写「在线服务剩余」、设备 1 台；没有续费，只有解绑', async () => {
    const perp = { features: ['quick-layout'], maint_until: EXP }
    mockApi({ ...ACTIVE, perpetual: perp }, { agent_used: 0.1, review_new_left: 1 }, {
      ...ACCOUNT,
      tier: { key: 'perpetual', term_days: 365 },
      devices: { used: 1, limit: 1 },
      maint_until: EXP,
    })
    await render()
    expect(q('[data-pro-page]')?.textContent).toContain('买断')
    expect(q('[data-pro-row="days"]')?.textContent).toContain('在线服务剩余')
    expect(q('[data-pro-row="devices"]')?.textContent).toContain('1 / 1')
    expect(q('[data-license-action="renew"]')).toBeNull()
    expect(q('[data-license-action="release"]')).not.toBeNull()
    expect(q('[data-license-line]')?.textContent).toContain('本地功能永久可用')
  })

  it('买断（在线期过后，state = perpetual）：一句「本地功能永久可用 · 在线服务已到期」；不出用量段（在线服务回到免费套餐）也不出「了解 Pro」；没有续费', async () => {
    const perp = { features: ['quick-layout'], maint_until: EXP }
    mockApi({ ...ACTIVE, state: 'perpetual', features: ['quick-layout'], perpetual: perp }, null, {
      ...ACCOUNT,
      tier: { key: 'perpetual', term_days: 365 },
      devices: { used: 1, limit: 1 },
    })
    await render()
    expect(q('[data-pro-state="perpetual"]')).not.toBeNull()
    expect(q('[data-license-line]')?.textContent).toContain('本地功能永久可用')
    expect(q('[data-pro-row="days"]')).toBeNull()
    expect(q('[data-pro-row="devices"]')).not.toBeNull()
    expect(q('[data-license-action="renew"]')).toBeNull()
    expect(q('[data-license-action="release"]')).not.toBeNull()
    expect(q('[data-license-line]')?.textContent).toContain('在线服务已到期')
    expect(q('[data-pro-usage]')).toBeNull()
    expect(q('[data-pro-learn]')).toBeNull()
    expect(document.body.textContent?.split('在线服务已到期').length).toBe(2)
  })

  it('服务端没给类型 / 设备名额（现在就是这样）：电脑行不出现，不臆造', async () => {
    mockApi(ACTIVE, { agent_used: 0.2, review_new_left: 2 }, null)
    await render()
    expect([...document.querySelectorAll('[data-pro-row]')].map((e) => (e as HTMLElement).dataset.proRow)).toEqual(['days'])
  })

  it('打开时账户接口发现已作废、引擎把本机令牌标了 revoked：页面跟着变成未激活的样子（不再显示有效通行证）', async () => {
    let accountCalled = false
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        const path = new URL(u, 'http://x').pathname
        if (path.endsWith('/license/account')) {
          accountCalled = true
          return json({ ok: false })
        }
        if (path.endsWith('/license/usage')) return json({ agent_used: 0.2 })
        if (path.endsWith('/review/quota')) return json({ new_left: 1, update_left: null })
        // 账户接口调过之后，本机令牌已被标作废
        return json(accountCalled ? { ...BASE, state: 'revoked' } : ACTIVE)
      }),
    )
    await render()
    expect(q('[data-pro-state="revoked"]')).not.toBeNull()
    expect(q('[data-pro-row]')).toBeNull()
    expect(q('[role="progressbar"]')).toBeNull()
    expect(q('[data-license-action="enter"]')).not.toBeNull() // 重新输入激活码的口子
  })

  /** 用量接口前 `nullFor` 次回 null（服务端刚激活给不出），之后回 0.2；返回调用计数 */
  function mockActivation(nullFor: number) {
    const calls = { usage: 0, activated: false }
    vi.stubGlobal(
      'fetch',
      vi.fn((u: string) => {
        const path = new URL(u, 'http://x').pathname
        if (path.endsWith('/license/activate')) {
          calls.activated = true
          return json({ ok: true, ...ACTIVE })
        }
        if (path.endsWith('/license/usage')) {
          calls.usage += 1
          return json({ agent_used: calls.usage > nullFor ? 0.2 : null })
        }
        if (path.endsWith('/review/quota')) return json({ new_left: 3, update_left: null })
        if (path.endsWith('/license/account')) return json(ACCOUNT)
        return json(calls.activated ? ACTIVE : BASE)
      }),
    )
    return calls
  }
  const activate = () =>
    act(async () => {
      await useLicenseStore.getState().activate('TVK-AAAA-BBBB-CCCC')
    })

  it('同一个窗口里激活成功：用量一开始给不出时按退避间隔补取，第三次取到，之后不再请求', async () => {
    const calls = mockActivation(2)
    vi.useFakeTimers()
    await render()
    await activate()
    expect(q('[data-pro-state="active"]')).not.toBeNull()
    expect(calls.usage).toBe(1)
    expect(q('[data-pro-usage-pct]')).toBeNull()
    await act(async () => void (await vi.advanceTimersByTimeAsync(3100)))
    expect(calls.usage).toBe(2)
    expect(q('[data-pro-usage-pct]')).toBeNull()
    await act(async () => void (await vi.advanceTimersByTimeAsync(8100)))
    expect(calls.usage).toBe(3)
    expect(q('[data-pro-usage-pct]')?.textContent).toContain('20')
    expect(q('[data-pro-usage="review"]')?.textContent).toContain('3')
    await act(async () => void (await vi.advanceTimersByTimeAsync(120_000)))
    expect(calls.usage).toBe(3)
  })

  it('一直给不出：约一分钟（共五次）后停，不再续排', async () => {
    const calls = mockActivation(99)
    vi.useFakeTimers()
    await render()
    await activate()
    await act(async () => void (await vi.advanceTimersByTimeAsync(300_000)))
    expect(calls.usage).toBe(5)
  })

  it('用量还没取到时窗口回到前台：再取一次；取到后回前台不再请求', async () => {
    const calls = mockActivation(5)
    vi.useFakeTimers()
    await render()
    await activate()
    await act(async () => void (await vi.advanceTimersByTimeAsync(300_000))) // 五次都没取到，退避已停
    expect(calls.usage).toBe(5)
    await act(async () => void window.dispatchEvent(new Event('focus')))
    expect(calls.usage).toBe(6)
    expect(q('[data-pro-usage-pct]')?.textContent).toContain('20')
    await act(async () => void window.dispatchEvent(new Event('focus')))
    expect(calls.usage).toBe(6)
  })

  it('退避重试还排着时窗口回到前台：额外取一次，后面排着的重试照常进行', async () => {
    const calls = mockActivation(3)
    vi.useFakeTimers()
    await render()
    await activate()
    expect(calls.usage).toBe(1)
    await act(async () => void window.dispatchEvent(new Event('focus'))) // 第一次重试（3 s）还没到
    expect(calls.usage).toBe(2)
    expect(q('[data-pro-usage-pct]')).toBeNull()
    await act(async () => void (await vi.advanceTimersByTimeAsync(3100)))
    expect(calls.usage).toBe(3)
    await act(async () => void (await vi.advanceTimersByTimeAsync(8100)))
    expect(calls.usage).toBe(4)
    expect(q('[data-pro-usage-pct]')?.textContent).toContain('20')
  })

  it('入口没开：对话框整个不渲染', async () => {
    mockApi({ enabled: false }, null)
    useUiStore.setState({ proOpen: true })
    await render(<ProDialog />)
    expect(document.querySelector('[role="dialog"]')).toBeNull()
  })
})

describe('设置里的 Pro 一行链接', () => {
  it('入口开着：一行名字 + 现状 + 「打开」，点它收设置、开 Pro 页；没开：不渲染', async () => {
    mockApi(ACTIVE, null)
    useUiStore.setState({ settingsOpen: true, proOpen: false })
    await render(<ProLinkRow />)
    expect(q('[data-license-link]')).not.toBeNull()
    expect(q('[data-license-line]')?.textContent).toContain('20')
    await act(async () => q('[data-license-open]')!.click())
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(useUiStore.getState().settingsOpen).toBe(false)
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    useLicenseStore.setState(useLicenseStore.getInitialState())
    mockApi({ enabled: false }, null)
    await render(<ProLinkRow />)
    expect(q('[data-license-link]')).toBeNull()
  })
})
