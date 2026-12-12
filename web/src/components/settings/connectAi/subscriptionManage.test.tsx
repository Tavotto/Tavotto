/**
 * 已连接的订阅登录（Claude / Codex 的命令行登录）能断开、能换账号。
 *
 * 判据的主语是**发出去的请求**：断开只关掉 Tavotto 对它的使用（PATCH enabled=false），绝不替用户退出命令行登录；
 * 换账号走官方登录命令；两者都先确认，取消就什么也不发。
 */
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { TooltipProvider } from '@/components/ui/Tooltip'
import type { AiCapabilities, AiConnection, AiVendor } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'
import { useUiStore } from '@/store/uiStore'
import { capsOf, claudeCaps, connection } from '../testCaps'
import { MethodList } from './MethodList'
import { VendorRow } from './VendorRow'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const SUB = { id: 'claude:login', kind: 'login', agent: 'claude', label_key: 'method.subscription', connection_id: 'sub:claude', available: true } as const
const CLAUDE: AiVendor = {
  id: 'claude',
  label: 'Claude',
  logo: 'claude',
  region: 'global',
  connect: 'login',
  available: true,
  methods: [SUB, { id: 'anthropic:key', kind: 'key', catalog_id: 'anthropic', available: true }],
}
const READY = connection('sub:claude', { vendor: 'claude', label: 'Claude', logo: 'claude', route: 'cli:claude', method: 'claude:login' })

const before = (): AiCapabilities => capsOf([claudeCaps()], { vendors: [CLAUDE], connections: [READY] })
const after = (): AiCapabilities =>
  capsOf([claudeCaps({ state: 'disabled', enabled: false, usable: false })], {
    vendors: [CLAUDE], // 真后端：停用后方式的 `available` 仍为真（它只说 CLI 装了）
    connections: [],
  })

let calls: { url: string; method: string; body: unknown }[]
let enabled: boolean
let failPatch: boolean
let connected: AiConnection[]
let host: HTMLDivElement
let root: Root
const q = <T extends HTMLElement = HTMLElement>(s: string) => document.body.querySelector<T>(s)
const click = (el: Element | null) =>
  act(async () => {
    ;(el as HTMLElement).click()
    await new Promise((r) => setTimeout(r, 0))
  })
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { 'Content-Type': 'application/json' } })

/** 真组件 + 真 store：列表跟着 capabilities 重画 */
function Live() {
  const caps = useAiStore((s) => s.caps)!
  return <MethodList vendor={caps.vendors![0]} connections={caps.connections} onConnected={(c) => connected.push(c)} />
}
const render = async (node: ReactNode) => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))
}
const answer = (ok: boolean) =>
  act(async () => {
    const c = useUiStore.getState().confirm!
    useUiStore.getState().setConfirm(null)
    c.resolve(ok)
    await new Promise((r) => setTimeout(r, 10))
  })
const sent = () => calls.filter((c) => c.method !== 'GET')

beforeEach(() => {
  calls = []
  enabled = true
  failPatch = false
  connected = []
  useAiStore.setState({ caps: before() })
  globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
    const c = { url: String(url), method: (init?.method ?? 'GET').toUpperCase(), body: init?.body ? JSON.parse(String(init.body)) : undefined }
    calls.push(c)
    if (c.url.includes('/api/ai/agents/claude/login')) return json(c.method === 'POST' ? { started: true, mode: 'background' } : { status: 'running' })
    if (c.method === 'PATCH') {
      if (failPatch) return json({ error: 'x', code: 'ai_agent_not_installed', params: { agent: 'claude' } }, 400)
      enabled = (c.body as { enabled: boolean }).enabled
    }
    return json(enabled ? before() : after())
  }) as typeof fetch
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('断开订阅', () => {
  it('先说明再断开：只发 enabled=false，不碰命令行登录；之后这一行给「重新连接」', async () => {
    await render(<Live />)
    await click(q('[data-connect-disconnect]'))
    expect(sent()).toEqual([])
    await answer(true)
    expect(sent()).toEqual([{ url: '/api/ai/agents/claude', method: 'PATCH', body: { enabled: false } }])
    const row = q('[data-connect-method="claude:login"]')!
    expect(row.textContent).toContain('已断开')
    expect(row.textContent).toContain('重新连接')
    await click(row.querySelector('[data-connect-action]'))
    await act(async () => void (await new Promise((r) => setTimeout(r, 10))))
    expect(sent().at(-1)?.body).toEqual({ enabled: true })
    expect(q('[data-connect-method-state="ready"]')).toBeTruthy()
  })

  it('取消：什么也不发', async () => {
    await render(<Live />)
    await click(q('[data-connect-disconnect]'))
    await answer(false)
    expect(sent()).toEqual([])
  })

  it('没断成：说一句，仍显示已连接', async () => {
    failPatch = true
    await render(<Live />)
    await click(q('[data-connect-disconnect]'))
    await answer(true)
    expect(q('[role="alert"]')).toBeTruthy()
    expect(q('[data-connect-method-state="ready"]')).toBeTruthy()
  })
})

describe('更换账号', () => {
  it('确认后走官方登录命令，行内显示等待；不当成「新连上一个」通知外层', async () => {
    await render(<Live />)
    await click(q('[data-connect-change-account]'))
    expect(sent()).toEqual([])
    await answer(true)
    expect(sent().map((c) => c.url)).toEqual(['/api/ai/agents/claude/login'])
    expect(q('[data-connect-login="waiting"]')).toBeTruthy()
    expect(q('[data-connect-state="ready"]')).toBeNull() // 等待时只有一个状态
    expect(connected).toEqual([])
  })
})

it('只有订阅登录一种方式的厂商：行右同样有这两个动作', async () => {
  const only = { ...CLAUDE, methods: [SUB] }
  await render(
    <ul>
      <VendorRow vendor={only} connection={READY} onConnected={() => {}} />
    </ul>,
  )
  expect(q('[data-connect-change-account]')).toBeTruthy()
  expect(q('[data-connect-disconnect]')).toBeTruthy()
  // 断开之后：「重新连接」，不是会走进死路的「登录」
  await act(async () => {
    useAiStore.setState({ caps: after() })
    root.render(
      <TooltipProvider>
        <ul>
          <VendorRow vendor={only} onConnected={() => {}} />
        </ul>
      </TooltipProvider>,
    )
  })
  expect(q('[data-connect-vendor]')!.textContent).toContain('重新连接')
  expect(q('[data-connect-action="login"]')).toBeNull()
})
