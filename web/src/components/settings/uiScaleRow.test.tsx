import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useUiStore } from '@/store/uiStore'
import { TooltipProvider } from '../ui/Tooltip'
import { GeneralSettings } from './GeneralSettings'
import { SETTINGS_REGISTRY } from './settingsRegistry'

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn().mockResolvedValue(undefined) }))

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as never

const entry = SETTINGS_REGISTRY.find((e) => e.id === 'general.uiScale')!
const row = () => document.querySelector('[data-testid="settings-ui-scale"]')
let root: Root

const mount = () => act(async () => root.render(<TooltipProvider><GeneralSettings close={() => {}} /></TooltipProvider>))

beforeEach(() => {
  const host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
  useUiStore.setState({ uiScale: 100 })
})

it('浏览器里没有「界面大小」这一行，也搜不到', async () => {
  await mount()
  expect(document.querySelector('[data-settings-anchor="general.theme"]')).toBeTruthy()
  expect(row()).toBeNull()
  expect(entry.when?.()).toBe(false)
})

it('桌面版：三档，点哪档选哪档', async () => {
  Object.assign(window, { __TAURI_INTERNALS__: {} })
  await mount()
  const radios = [...row()!.querySelectorAll<HTMLElement>('[role="radio"]')]
  expect(radios.map((r) => r.textContent)).toEqual(['100%', '110%', '125%'])
  await act(async () => radios[2].click())
  expect(useUiStore.getState().uiScale).toBe(125)
  expect(entry.when?.()).toBe(true)
})
