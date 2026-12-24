/** 「新功能」卡（ADR 0254）：只出一次、新用户不出、让位、不打断、主按钮落地。动画换成桩。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useStyleScopeStore } from '@/components/left/styleScope'
import { writeChangePlanCache } from '@/lib/changePlanSwitch'
import { useAiStore } from '@/store/aiStore'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useLicenseStore } from '@/store/licenseStore'
import { configureOnboardingPersistence, useOnboardingStore } from '@/store/onboardingStore'
import { useMechanismDrawStore } from '@/store/mechanismDrawStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useUiStore } from '@/store/uiStore'
import { FeatureAnnouncementHost, SETTLE_MS } from './FeatureAnnouncementHost'

vi.mock('../hints/StyleBrushScene', () => ({ default: () => <i data-scene-stub /> }))
vi.mock('../hints/DiagramScene', () => ({ default: () => <i data-scene-stub /> }))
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
  useAiStore.setState({ caps: null })
  useMechanismDrawStore.setState({ active: false })
  useUiStore.setState({ leftTab: 'assets', rightTab: 'properties', proOpen: false })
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
    press('[data-feature-card-next]')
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

  const pro = () => useLicenseStore.setState({ status: { enabled: true, licensed: true, features: ['mechanism-diagram'] } as never })
  const action = () => document.querySelector('[data-feature-card-action]')!.textContent

  it('只看第一页就关掉：第二页下次也不再单独冒出来', async () => {
    mount()
    await settle()
    act(() => { card()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
    expect(card()).toBeNull()
    await relaunch()
    expect(card()).toBeNull()
  })

  it('页点来回翻，标着当前页', async () => {
    mount()
    await settle()
    press('[data-feature-card-page="1"]')
    expect(document.querySelector('[data-feature-card-page="1"]')!.getAttribute('aria-current')).toBe('true')
    expect(document.querySelector('[data-feature-card-next]')).toBeNull()
    press('[data-feature-card-page="0"]')
    expect(document.querySelector('[data-feature-card-next]')).not.toBeNull()
  })

  it.each([['能力已探测', { mechanism_draw: 'early_access' }], ['能力还没探测完', null]])('机理图 · 有 Pro（%s）：主按钮进助手的绘制状态', async (_name, caps) => {
    pro()
    useAiStore.setState({ caps: caps as never })
    mount()
    await settle()
    press('[data-feature-card-next]')
    press('[data-feature-card-action]')
    expect(card()).toBeNull()
    expect(useMechanismDrawStore.getState().active).toBe(true)
    expect(useUiStore.getState().rightTab).toBe('assistant')
    expect(useUiStore.getState().proOpen).toBe(false)
  })

  it('机理图 · 没有 Pro：主按钮是了解 Pro，不进绘制状态', async () => {
    useAiStore.setState({ caps: { mechanism_draw: 'early_access' } as never })
    mount()
    await settle()
    const first = action()
    press('[data-feature-card-next]')
    expect(action()).toContain('Pro')
    expect(action()).not.toBe(first)
    press('[data-feature-card-action]')
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(useMechanismDrawStore.getState().active).toBe(false)
  })

  it('有 Pro 但绘制入口被关掉：只剩一页，没有页点', async () => {
    pro()
    useAiStore.setState({ caps: { mechanism_draw: 'early_access', change_plan_enabled: false } as never })
    mount()
    await settle()
    expect(card()).not.toBeNull()
    expect(document.querySelector('[data-feature-card-page]')).toBeNull()
    expect(document.querySelector('[data-feature-card-dismiss]')).not.toBeNull()
  })

  it('能力还没探测完、本机记着开关已关：有 Pro 也不介绍机理图', async () => {
    pro()
    writeChangePlanCache(false)
    mount()
    await settle()
    expect(card()).not.toBeNull()
    expect(document.querySelector('[data-feature-card-page]')).toBeNull()
  })
})
