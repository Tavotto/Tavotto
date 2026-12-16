/**
 * 项目选择页（phase === 'none'）也要挂通知轨：引擎退出的修复卡 / 上次没正常退出的提示卡不能等开了项目才看得见。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useOnboardingStore } from '@/store/onboardingStore'

vi.mock('@/components/ProjectPicker', () => ({ ProjectPicker: () => <div data-fake-picker /> }))
vi.mock('@/components/TelemetryConsentDialog', () => ({ TelemetryConsentDialog: () => null }))
vi.mock('@/components/DiagnosticsSendHost', () => ({ DiagnosticsSendHost: () => null }))
vi.mock('@/components/UpdateNoticeDialog', () => ({ UpdateNoticeDialog: () => null }))
vi.mock('@/components/NativeConfirmDialog', () => ({ NativeConfirmDialog: () => null }))
vi.mock('@/components/CloseGuardDialog', () => ({ CloseGuardDialog: () => null }))

import { App } from '@/App'
import { useExitNoticeStore } from '@/store/exitNoticeStore'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'
import { runMenuAction } from '@/hooks/menuActions'
import { useLicenseStore } from '@/store/licenseStore'
import { receiveActivateCode } from '@/lib/activateLink'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline'))))
  useProjectStore.setState({ phase: 'none', init: vi.fn(() => Promise.resolve()) } as never)
  // 首启欢迎页（ADR 0136）会盖在选择页上：这里测的是选择页自己的通知轨，记成欢迎页已经出现过
  useOnboardingStore.setState({ welcomeSeenAt: 1 })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  act(() => useExitNoticeStore.setState({ engineExit: null, restarting: false, previous: null }))
  vi.unstubAllGlobals()
})

describe('项目选择页的通知轨（#1040 B1）', () => {
  it('phase === none：引擎退出的修复卡出现，且只有一份', async () => {
    await act(async () => {
      root.render(<App />)
    })
    expect(host.querySelector('[data-fake-picker]')).not.toBeNull()
    expect(host.querySelector('[data-engine-exited-card]')).toBeNull()
    await act(async () => useExitNoticeStore.getState().setEngineExit('nonzero'))
    expect(host.querySelectorAll('[data-engine-exited-card]')).toHaveLength(1)
    expect(host.querySelectorAll('[data-picker-notification-host]')).toHaveLength(1)
  })

  it('选择页那份通知轨不贡献 role=alert（选择页自己的报错是唯一的 alert），assertive 播报区仍在', async () => {
    await act(async () => {
      root.render(<App />)
    })
    const rail = host.querySelector('[data-picker-notification-host]')!
    expect(rail.querySelectorAll('[role="alert"]')).toHaveLength(0)
    expect(rail.querySelectorAll('[aria-live="assertive"]').length).toBeGreaterThanOrEqual(2)
    await act(async () => useExitNoticeStore.getState().setEngineExit('nonzero'))
    expect(rail.querySelectorAll('[role="alert"]')).toHaveLength(0)
  })

  it('没打开项目时收到激活链接：Pro 对话框出现，激活码已预填，且只有一份（ADR 0242）', async () => {
    useLicenseStore.setState({
      status: { enabled: true, licensed: false, state: 'none', features: [], needs_refresh: false } as never,
      load: vi.fn(() => Promise.resolve()),
    } as never)
    await act(async () => {
      root.render(
        <TooltipProvider>
          <App />
        </TooltipProvider>,
      )
    })
    expect(document.querySelector('[data-pro-page]')).toBeNull()
    await act(async () => {
      await receiveActivateCode('TVK-ABCD-EFGH-JKMN')
    })
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(document.querySelectorAll('[data-pro-page]')).toHaveLength(1)
    expect((document.querySelector('[data-license-input]') as HTMLInputElement).value).toBe('ABCDEFGHJKMN')
    act(() => useUiStore.getState().setProOpen(false))
    useLicenseStore.setState({ prefill: null } as never)
  })
})

describe('项目选择页的设置（来信 TVM-3W7D）', () => {
  afterEach(() => {
    act(() => useUiStore.setState({ settingsOpen: false, settingsSection: null, proOpen: false }))
  })

  it('phase === none：菜单「设置…」真的把设置对话框开出来（以前这一层没挂它，点了毫无反应）', async () => {
    await act(async () => {
      // 不在外面套 TooltipProvider：生产里 App 之上没有它（main.tsx 直接渲染 App）
      root.render(<App />)
    })
    expect(document.querySelector('[data-settings-shell]')).toBeNull()
    await act(async () => runMenuAction('menu-settings'))
    expect(document.querySelectorAll('[data-settings-shell]')).toHaveLength(1)
    expect(document.querySelector('[data-section="packages"]')).toBeNull()
  })

  it('phase === none：「快捷键帮助」也开得出来（设置「通用」里那颗按钮、菜单都走它；Codex #3036）', async () => {
    await act(async () => {
      root.render(<App />)
    })
    await act(async () => runMenuAction('menu-shortcut-help'))
    expect(document.querySelectorAll('[data-dialog="shortcut-help"]')).toHaveLength(1)
    act(() => useUiStore.setState({ shortcutHelpOpen: false }))
  })
})
