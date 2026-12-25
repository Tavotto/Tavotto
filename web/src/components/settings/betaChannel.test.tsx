/**
 * 测试版（ADR 0234 第一期）在设置里的三处：更新、AI 编辑器、关于。
 * 主语：后端状态里的 `channel` / `app_name` 决定显示；更新照常问壳（来源由壳按通道定），接入命令一次都不许被调。
 */
import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/desktop', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/desktop')>()),
  isDesktop: () => true,
  desktopStartupCheckDisabled: () => false,
  checkDesktopUpdate: vi.fn(),
  downloadDesktopUpdate: vi.fn(),
  runHostIntegration: vi.fn(),
}))

import { TooltipProvider } from '@/components/ui/Tooltip'
import { t } from '@/i18n'
import { checkDesktopUpdate, runHostIntegration } from '@/lib/desktop'
import { checkUpdateOnStartup, useUpdateStore } from '@/store/updateStore'
import { HostsPanel } from './HostsPanel'
import { PrivacyAboutSettings } from './PrivacyAboutSettings'
import { UpdateSettings } from './UpdateSettings'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const STABLE = { desktop: true, current: '1.0.4', auto_check: false, repo_url: 'r', releases_url: 'u' }
const BETA = { ...STABLE, channel: 'beta', app_name: 'Tavotto Beta' }
const HOSTS = JSON.stringify({
  ok: true,
  action: 'list',
  server: true,
  hosts: [
    { id: 'cursor', label: 'Cursor', installed: true, connected: false },
    { id: 'zcode', label: 'ZCode', installed: true, connected: true },
  ],
})

let root: Root
async function render(node: ReactNode) {
  const host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))
}
const seed = (status: unknown) =>
  useUpdateStore.setState({
    ...useUpdateStore.getInitialState(),
    status: status as never,
    check: async () => {},
  })
const settle = async () => {
  for (let i = 0; i < 20; i++) await Promise.resolve()
  await new Promise((r) => setTimeout(r, 0))
}

beforeEach(() => {
  document.body.innerHTML = ''
  vi.clearAllMocks()
  vi.mocked(runHostIntegration).mockResolvedValue(HOSTS)
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
})
afterEach(async () => {
  await act(async () => root?.unmount())
  vi.unstubAllGlobals()
})

describe('测试版的设置页', () => {
  it('更新：与正式版同一个界面', async () => {
    seed(STABLE)
    await render(<UpdateSettings />)
    const shape = () => [...document.querySelectorAll('button, [id^="setting-"]')].map((e) => e.id || e.textContent)
    const stable = shape()
    expect(stable.length).toBeGreaterThan(0)
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    seed(BETA)
    await render(<UpdateSettings />)
    expect(shape()).toEqual(stable)
  })

  it('更新：用浏览器打开时没有更新通道，只有一行说明', async () => {
    seed({ ...BETA, desktop: false })
    await render(<UpdateSettings />)
    const row = document.querySelector('[data-update-beta]')!
    expect(row.textContent).toContain(t('settings.update.betaManual', { ns: 'dialogs' }))
    expect(document.querySelectorAll('button')).toHaveLength(0)
  })

  it('AI 编辑器：接入不可点且说得出原因，断开与全部断开不出现；正式版照旧', async () => {
    seed(BETA)
    await render(<HostsPanel />)
    const connect = document.querySelector<HTMLButtonElement>('[data-host-connect="cursor"]')!
    const inert = connect.disabled || connect.getAttribute('aria-disabled') === 'true'
    expect(inert).toBe(true)
    expect(connect.getAttribute('aria-description')).toBe(t('settings.hosts.error.beta_channel', { ns: 'dialogs' }))
    await act(async () => connect.click())
    expect(vi.mocked(runHostIntegration).mock.calls.map((c) => c[0])).toEqual(['list'])
    const betaButtons = document.querySelectorAll('button').length

    await act(async () => root.unmount())
    document.body.innerHTML = ''
    seed(STABLE)
    await render(<HostsPanel />)
    expect(document.querySelector<HTMLButtonElement>('[data-host-connect="cursor"]')!.disabled).toBe(false)
    expect(document.querySelectorAll('button').length).toBeGreaterThan(betaButtons)
  })

  it('关于：显示应用自己的名字；老后端没给就是产品名', async () => {
    seed(BETA)
    await render(<PrivacyAboutSettings />)
    const names = () => [...document.querySelectorAll('p.type-heading')].map((p) => p.textContent)
    expect(names()).toContain('Tavotto Beta')
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    seed(STABLE)
    await render(<PrivacyAboutSettings />)
    expect(names()).toContain('Tavotto')
  })

  it('启动与手动检查都问壳，但不同步编辑器', async () => {
    vi.mocked(checkDesktopUpdate).mockResolvedValue(null)
    const status = { ...useUpdateStore.getInitialState() }
    useUpdateStore.setState(status)
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(BETA) } as Response)),
    )
    checkUpdateOnStartup()
    await settle()
    expect(useUpdateStore.getState().status?.channel).toBe('beta')
    expect(checkDesktopUpdate).toHaveBeenCalledTimes(1)
    await useUpdateStore.getState().checkDesktop()
    expect(checkDesktopUpdate).toHaveBeenCalledTimes(2)
    expect(runHostIntegration).not.toHaveBeenCalled()
    expect(useUpdateStore.getState().desktopError).toBeNull()
  })
})
