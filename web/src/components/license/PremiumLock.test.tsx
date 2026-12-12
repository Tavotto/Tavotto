/**
 * PremiumLock 的三种点击：不给 learn / panel = 去「关于与更新」；给 learn = 原地一句 + 链接；
 * 给 panel（ADR 0199 修订）= 原位弹出自带内容的浮层，点一下不碰设置窗口。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useLicenseStore } from '@/store/licenseStore'
import { useUiStore } from '@/store/uiStore'
import { PremiumLock } from './PremiumLock'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver

let root: Root
let host: HTMLDivElement
const status = (features: string[]) => ({
  enabled: true as const,
  licensed: features.length > 0,
  state: 'active' as const,
  features,
  exp: null,
  email_hint: '',
  needs_refresh: false,
})

async function mount(props: Partial<Parameters<typeof PremiumLock>[0]> = {}) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <PremiumLock feature="quick-layout" {...props}>
          <button type="button" data-btn />
        </PremiumLock>
      </TooltipProvider>,
    )
  })
}
const lock = () => host.querySelector<HTMLElement>('[data-premium-lock]')!

beforeEach(() => {
  useUiStore.setState({ settingsOpen: false, proOpen: false })
  useLicenseStore.setState({ status: status([]) })
})
afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
})

describe('PremiumLock', () => {
  it('不给 learn / panel：点一下打开 Pro 页（不是设置）', async () => {
    await mount()
    await act(async () => lock().click())
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(useUiStore.getState().settingsOpen).toBe(false)
    expect(document.querySelector('[data-premium-lock-panel]')).toBeNull()
  })

  it('给 panel：点一下原位弹出浮层，不调用 setSettingsOpen', async () => {
    await mount({ panel: <span data-x /> })
    await act(async () => lock().click())
    expect(useUiStore.getState().settingsOpen).toBe(false)
    expect(document.querySelector('[data-premium-lock-panel="quick-layout"] [data-x]')).toBeTruthy()
  })

  it('给 panel：浮层开着时悬停气泡不再出现（盖在浮层上）；关上后恢复', async () => {
    await mount({ panel: <span data-x />, tip: 'hover-tip' })
    const hover = async () => {
      await act(async () => {
        lock().dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerType: 'mouse' }))
        lock().focus()
      })
    }
    await hover()
    expect(document.querySelector('[data-tooltip]')).toBeTruthy()
    await act(async () => lock().click())
    expect(document.querySelector('[data-x]')).toBeTruthy()
    expect(document.querySelector('[data-tooltip]')).toBeNull()
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    expect(document.querySelector('[data-x]')).toBeNull()
    await hover()
    expect(document.querySelector('[data-tooltip]')).toBeTruthy()
  })

  it('给 panel：键盘 Enter 同样原位弹出', async () => {
    await mount({ panel: <span data-x /> })
    await act(async () => {
      lock().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    expect(document.querySelector('[data-x]')).toBeTruthy()
    expect(useUiStore.getState().settingsOpen).toBe(false)
  })

  it('panel 可以是函数，拿到 close 能把自己关上', async () => {
    await mount({ panel: ({ close }) => <button data-close onClick={close} /> })
    await act(async () => lock().click())
    await act(async () => document.querySelector<HTMLElement>('[data-close]')!.click())
    expect(document.querySelector('[data-close]')).toBeNull()
    expect(useUiStore.getState().settingsOpen).toBe(false)
  })

  it('点浮层里的内容不会冒泡回锁再开一次', async () => {
    await mount({ panel: <button data-inner /> })
    await act(async () => lock().click())
    await act(async () => document.querySelector<HTMLElement>('[data-inner]')!.click())
    expect(document.querySelectorAll('[data-premium-lock-panel]')).toHaveLength(1)
  })

  it('learn 行为兼容：点一下弹那一句 + 链接，点链接才去 Pro 页', async () => {
    await mount({ learn: 'learn', tip: 'tip' })
    await act(async () => lock().click())
    expect(useUiStore.getState().settingsOpen).toBe(false)
    await act(async () => document.querySelector<HTMLElement>('[data-premium-lock-learn]')!.click())
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(useUiStore.getState().settingsOpen).toBe(false)
  })

  it('已解锁：原样渲染，没有锁', async () => {
    useLicenseStore.setState({ status: status(['quick-layout']) })
    await mount({ panel: <span>x</span> })
    expect(host.querySelector('[data-premium-lock]')).toBeNull()
    expect(host.querySelector('[data-btn]')).toBeTruthy()
  })
})
