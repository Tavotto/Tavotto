/**
 * 关于页的配色来源致谢（ADR 0210 §三）：跟着推荐配色的入口开关走——入口关着，关于页与之前一字不差；
 * 打开后多一句来源说明 + Crameri 要求的引用（引文是出版物原文，不翻译）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { initI18n } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { paletteSource } from '@/lib/palette/catalog'
import { PALETTE_UI_DEV_KEY } from '@/lib/paletteUi'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useUpdateStore } from '@/store/updateStore'
import { PrivacyAboutSettings } from './PrivacyAboutSettings'

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  initI18n('zh-CN')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  useTelemetryStore.setState({
    settings: { consent: 'disabled', enabled: false, hard_disabled: false, needs_reconsent: false } as never,
  })
  useUpdateStore.setState({
    status: { current: '0.17.0', auto_check: true, desktop: false, repo_url: '', releases_url: '' } as never,
    desktopChecked: true,
    desktopPhase: 'idle',
    desktopUpdate: null,
  })
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('no network') }))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  localStorage.removeItem(PALETTE_UI_DEV_KEY)
  vi.unstubAllGlobals()
})

const render = () =>
  act(async () => {
    root.render(
      <TooltipProvider>
        <PrivacyAboutSettings />
      </TooltipProvider>,
    )
  })

/** 单例：恰好一个才往下用（重复渲染要红，不许默默取第一个） */
const only = <T extends HTMLElement>(selector: string, scope: ParentNode = host): T => {
  const all = [...scope.querySelectorAll<T>(selector)]
  expect(all, selector).toHaveLength(1)
  return all.at(0)!
}

const openCredits = async () => {
  const btn = only<HTMLButtonElement>('[data-about-credits] button')
  await act(async () => btn.click())
}

it('入口默认开着：不设开发键，关于页最底部有默认收起的「致谢」', async () => {
  await render()
  expect(localStorage.getItem(PALETTE_UI_DEV_KEY)).toBeNull()
  const fold = only('[data-about-credits]')
  const trigger = only('button', fold)
  expect(trigger.textContent).toContain('致谢')
  expect(trigger.getAttribute('aria-expanded')).toBe('false')
  // 在页面最底部：它后面只有页底那一行许可与源代码
  const page = fold.closest('.contents')!
  expect(page.lastElementChild!.hasAttribute('data-about-license')).toBe(true)
  expect(page.lastElementChild!.previousElementSibling!.contains(fold)).toBe(true)
  // 与上面几段同一种卡片行
  expect(fold.closest('[data-ui-field-group]')).not.toBeNull()
  // 版本那一块里不再有这一大段
  expect(host.querySelector('[data-about-product] [data-about-palette-credits]')).toBeNull()
})

it('展开「致谢」：来源说明 + Crameri 的引用与 doi 一个字不少', async () => {
  await render()
  await openCredits()
  const credits = only('[data-about-palette-credits]')
  expect(credits.textContent).toContain('Okabe–Ito')
  expect(credits.textContent).toContain('THIRD_PARTY_NOTICES.txt')
  const cite = only('[data-about-palette-cite]').textContent!
  const crameri = paletteSource('crameri')!
  expect(cite).toContain(crameri.cite!)
  expect(cite).toContain(`doi:${crameri.doi}`)
})
