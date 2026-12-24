/** 「新功能」卡（ADR 0254）：只出一次、新用户不出、让位、不打断、主按钮落地。动画换成桩。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useStyleScopeStore } from '@/components/left/styleScope'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useLicenseStore } from '@/store/licenseStore'
import { configureOnboardingPersistence, useOnboardingStore } from '@/store/onboardingStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useUiStore } from '@/store/uiStore'
import { FeatureAnnouncementHost, SETTLE_MS } from './FeatureAnnouncementHost'

vi.mock('../hints/StyleBrushScene', () => ({ default: () => <i data-scene-stub /> }))
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
const card = () => document.querySelector<HTMLElement>('[data-dialog="feature-card"][data-state="open"]')
const press = (sel: string) => act(() => document.querySelector<HTMLElement>(sel)!.click())
const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(SETTLE_MS + 50) })
const mount = () => {
  root = createRoot(host)
  act(() => root.render(<FeatureAnnouncementHost />))
}
const relaunch = async () => {
  act(() => root.unmount())
  mount()
  await settle()
}

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
  configureOnboardingPersistence(null)
  useOnboardingStore.setState({ activeDays: 5, surface: 'none' })
  useDialogLayerStore.setState({ open: 0 })
  useTelemetryStore.setState({ askOpen: false })
  useLicenseStore.setState({ status: { enabled: true, licensed: false, features: [] } as never })
  useUiStore.setState({ leftTab: 'assets' })
  useStyleScopeStore.setState({ scope: null })
  host = document.body.appendChild(document.createElement('div'))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
})

describe('「新功能」卡', () => {
  it('老用户升级后出一次；关掉后下次启动不再出', async () => {
    mount()
    expect(card()).toBeNull()
    await settle()
    expect(card()).not.toBeNull()
    press('[data-feature-card-dismiss]')
    expect(card()).toBeNull()
    await relaunch()
    expect(card()).toBeNull()
  })

  it('新用户第一天不出，之后也不补', async () => {
    useOnboardingStore.setState({ activeDays: 1 })
    mount()
    await settle()
    expect(card()).toBeNull()
    useOnboardingStore.setState({ activeDays: 2 })
    await relaunch()
    expect(card()).toBeNull()
  })

  it('入口不在界面上：不出也不记账，入口出现后的下次启动再出', async () => {
    useLicenseStore.setState({ status: { enabled: false } as never })
    mount()
    await settle()
    expect(card()).toBeNull()
    useLicenseStore.setState({ status: { enabled: true, licensed: false, features: [] } as never })
    await relaunch()
    expect(card()).not.toBeNull()
  })

  it.each([
    ['别的对话框', () => useDialogLayerStore.setState({ open: 1 }), () => useDialogLayerStore.setState({ open: 0 })],
    ['新手引导', () => useOnboardingStore.setState({ surface: 'story' }), () => useOnboardingStore.setState({ surface: 'none' })],
    ['统计询问', () => useTelemetryStore.setState({ askOpen: true }), () => useTelemetryStore.setState({ askOpen: false })],
  ])('让位给%s，等它关掉再出', async (_name, on, off) => {
    on()
    mount()
    await settle()
    expect(card()).toBeNull()
    act(() => { window.dispatchEvent(new Event('pointerdown')) })
    act(off)
    expect(card()).not.toBeNull()
  })

  it.each(['pointerdown', 'keydown'])('用户先动了手（%s）：这次不打断，下次启动再出', async (type) => {
    mount()
    act(() => { document.body.dispatchEvent(new Event(type, { bubbles: true })) })
    await settle()
    expect(card()).toBeNull()
    await relaunch()
    expect(card()).not.toBeNull()
  })

  it('存不下记录就不出', async () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
    mount()
    await settle()
    spy.mockRestore()
    expect(card()).toBeNull()
  })

  it('主按钮打开样式刷并收起卡片', async () => {
    mount()
    await settle()
    press('[data-feature-card-action]')
    expect(card()).toBeNull()
    expect(useUiStore.getState().leftTab).toBe('style')
    expect(useStyleScopeStore.getState().scope).toBe('brush')
  })
})
