/** 「新功能」卡（ADR 0254）：只出一次、新用户不出、让位、不打断、多页不跳转、单页主按钮落地、同意并进最后一页。动画换成桩。 */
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
import { CURRENT, type AnnouncementId } from '@/lib/featureAnnouncement'
import { FeatureAnnouncementHost, SETTLE_MS } from './FeatureAnnouncementHost'

vi.mock('../hints/GalleryScene', () => ({ default: () => <i data-scene-stub /> }))
vi.mock('../hints/OriginScene', () => ({ default: () => <i data-scene-stub /> }))
vi.mock('../hints/PreviewScene', () => ({ default: () => <i data-scene-stub /> }))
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
/** 别的几项都看过，只剩这一项：单页的卡 */
const onlyLeft = (id: AnnouncementId) =>
  localStorage.setItem('tavotto.announcement.seen', JSON.stringify(CURRENT.map((a) => a.id).filter((x) => x !== id)))
const pages = () => document.querySelectorAll('[data-feature-card-page]').length
const escape = () => act(() => { card()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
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
  useTelemetryStore.setState({ settings: null, askOpen: false, askInCard: false, cardSkipped: false })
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
    while (document.querySelector('[data-feature-card-next]')) press('[data-feature-card-next]')
    press('[data-feature-card-done]')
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
    onlyLeft('styleBrush')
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

  it('只有一页：主按钮打开样式刷并收起卡片', async () => {
    onlyLeft('styleBrush')
    mount()
    await settle()
    press('[data-feature-card-action]')
    expect(card()).toBeNull()
    expect(useUiStore.getState().leftTab).toBe('style')
    expect(useStyleScopeStore.getState().scope).toBe('brush')
  })

  const pro = () => useLicenseStore.setState({ status: { enabled: true, licensed: true, features: ['mechanism-diagram'] } as never })
  const action = () => document.querySelector('[data-feature-card-action]')!.textContent

  it('只看第一页就关掉：后面几页下次也不再单独冒出来', async () => {
    mount()
    await settle()
    escape()
    expect(card()).toBeNull()
    await relaunch()
    expect(card()).toBeNull()
  })

  it('多页：人人能用的在前、Pro 的在后；没有跳转按钮，末页是「完成」', async () => {
    const badges = CURRENT.map((a) => a.badge === 'pro' || a.badge === 'early')
    expect(badges).toEqual([...badges].sort((a, b) => Number(a) - Number(b)))
    mount()
    await settle()
    expect(pages()).toBe(CURRENT.length)
    for (let i = 0; i < CURRENT.length; i++) {
      press(`[data-feature-card-page="${i}"]`)
      expect(document.querySelector(`[data-feature-card-page="${i}"]`)!.getAttribute('aria-current')).toBe('true')
      expect(document.querySelector('[data-feature-card-action]')).toBeNull()
      expect(!!document.querySelector('[data-feature-card-done]')).toBe(i === CURRENT.length - 1)
    }
  })

  it('没有授权入口时，人人能用的几页照出', async () => {
    useLicenseStore.setState({ status: { enabled: false } as never })
    mount()
    await settle()
    expect(pages()).toBe(CURRENT.filter((a) => a.badge !== 'pro' && a.badge !== 'early').length)
  })

  it.each([['能力已探测', { mechanism_draw: 'early_access' }], ['能力还没探测完', null]])('只有机理图一页 · 有 Pro（%s）：主按钮进助手的绘制状态', async (_name, caps) => {
    onlyLeft('diagram')
    pro()
    useAiStore.setState({ caps: caps as never })
    mount()
    await settle()
    press('[data-feature-card-action]')
    expect(card()).toBeNull()
    expect(useMechanismDrawStore.getState().active).toBe(true)
    expect(useUiStore.getState().rightTab).toBe('assistant')
    expect(useUiStore.getState().proOpen).toBe(false)
  })

  it('只有机理图一页 · 没有 Pro：主按钮是了解 Pro，不进绘制状态', async () => {
    onlyLeft('diagram')
    useAiStore.setState({ caps: { mechanism_draw: 'early_access' } as never })
    mount()
    await settle()
    expect(action()).toContain('Pro')
    press('[data-feature-card-action]')
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(useMechanismDrawStore.getState().active).toBe(false)
  })

  it.each([
    ['能力说关着', () => useAiStore.setState({ caps: { mechanism_draw: 'early_access', change_plan_enabled: false } as never })],
    ['能力还没探测完、本机记着已关', () => writeChangePlanCache(false)],
  ])('有 Pro 但绘制入口被关掉（%s）：不介绍机理图', async (_name, off) => {
    pro()
    off()
    mount()
    await settle()
    expect(pages()).toBe(CURRENT.length - 1)
  })
})

describe('隐私同意并进最后一页', () => {
  const choose = vi.fn(async () => {})
  const ask = () => useTelemetryStore.setState({ settings: { needs_reconsent: true, saved_consent_version: 8 } as never, askInCard: true, choose })
  const last = () => press(`[data-feature-card-page="${CURRENT.length}"]`)
  beforeEach(() => choose.mockClear())

  it('多出一页，排在最后；前一页是「下一项」不是「完成」', async () => {
    ask()
    mount()
    await settle()
    expect(pages()).toBe(CURRENT.length + 1)
    press(`[data-feature-card-page="${CURRENT.length - 1}"]`)
    expect(document.querySelector('[data-feature-card-done]')).toBeNull()
    press('[data-feature-card-next]')
    expect(document.querySelector('[data-telemetry-fact]')).not.toBeNull()
  })

  it.each([['[data-telemetry-allow]', 'enabled'], ['[data-telemetry-decline]', 'disabled']])('两颗按钮写下选择并收起：%s → %s', async (sel, consent) => {
    ask()
    mount()
    await settle()
    last()
    press(sel)
    expect(choose).toHaveBeenCalledExactlyOnceWith(consent, 'first_run')
    expect(card()).toBeNull()
  })

  it('同意页上 Esc 不算表态：卡还在、什么都没写，也没有 ×', async () => {
    ask()
    mount()
    await settle()
    last()
    escape()
    expect(card()).not.toBeNull()
    expect(choose).not.toHaveBeenCalled()
  })

  it.each([['pointerdown', 'pointerup'], ['keydown', 'keyup']])('用户先动了手（%s）：这一下走完后改由独立弹窗问', async (down, up) => {
    ask()
    mount()
    act(() => { document.body.dispatchEvent(new Event(down, { bubbles: true })) })
    await settle()
    expect(useTelemetryStore.getState().askOpen).toBe(false)
    act(() => { document.body.dispatchEvent(new Event(up, { bubbles: true })) })
    await settle()
    expect(card()).toBeNull()
    expect(useTelemetryStore.getState()).toMatchObject({ askOpen: true, askInCard: false })
    expect(choose).not.toHaveBeenCalled()
  })

  it('记不了账、卡出不来：改由独立弹窗问', async () => {
    ask()
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
    mount()
    await settle()
    spy.mockRestore()
    expect(useTelemetryStore.getState()).toMatchObject({ askOpen: true, askInCard: false })
  })

  it('没翻到同意页就关掉：不替用户写任何选择', async () => {
    ask()
    mount()
    await settle()
    escape()
    expect(card()).toBeNull()
    expect(choose).not.toHaveBeenCalled()
  })
})
