/** Copy contract for the normal network actions reachable from Settings.
 * This renders both channels; it is not packet capture or an OS-level privacy audit.
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { initI18n } from '@/i18n'
import { PrivacyAboutSettings } from './PrivacyAboutSettings'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useUpdateStore } from '@/store/updateStore'
import { useTelemetryStore } from '@/store/telemetryStore'

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  useTelemetryStore.setState({ settings: { consent: 'disabled', enabled: false, hard_disabled: false, needs_reconsent: false } as never })
  vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('No network needed for copy test') }))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  initI18n('zh-CN')
  vi.unstubAllGlobals()
})

it.each(['en-US', 'zh-CN'] as const)('discloses package and assistant networking and channel-specific controls in %s', async (locale) => {
  initI18n(locale)
  for (const desktop of [false, true]) {
    useUpdateStore.setState({
      status: { current: '0.17.0', auto_check: true, desktop, repo_url: '', releases_url: '' } as never,
      desktopChecked: true, desktopPhase: 'idle', desktopUpdate: null,
    })
    await act(async () => { root.render(<TooltipProvider><PrivacyAboutSettings /></TooltipProvider>) })
    const disclosure = () => host.querySelector('[data-privacy-disclosure]')!
    const control = disclosure().querySelector('button')!
    if (control.getAttribute('aria-expanded') === 'false') act(() => control.click())
    const text = host.querySelector('[data-privacy-network-summary]')?.textContent ?? ''
    // 2026-12-12 维护者批准的「关于」页隐私说明：主动联网逐项点名、授权过期 30 天后停止、Agent 经中转
    if (locale === 'en-US') {
      expect(text).toContain('server when you connect to a remote instance')
      expect(text).toContain('download new versions in the background')
      expect(text).toContain('sync the journal standards catalog once a day')
      expect(text).toContain('while Pro is activated (stopping 30 days after it expires)')
      expect(text).toContain('downloads when you install packages or tools')
      expect(text).toContain('When you use Tavotto Agent')
      expect(text).toContain('the relay does not store them')
      expect(text).toContain('desktop app checks for updates at startup and has no in-app switch')
    } else {
      expect(text).toContain('连接远程实例时为对应的服务器')
      expect(text).toContain('默认在后台下载新版本')
      expect(text).toContain('每天同步一次期刊规范目录')
      expect(text).toContain('已激活 Pro 时，每天刷新一次授权（授权过期 30 天后停止）')
      expect(text).toContain('安装软件包或工具时的下载请求')
      expect(text).toContain('使用 Tavotto Agent 时')
      expect(text).toContain('中转不保存内容')
      expect(text).toContain('桌面版在启动时检查更新，目前没有应用内关闭开关')
    }
    expect(text).not.toContain('{{')
    // 自动检查开关只在浏览器通道有（桌面版启动必查、关不掉，2026-11-04 起那颗停用的开关去掉了——
    // 这件事由上面那句「桌面版在启动时检查，目前没有应用内关闭开关」如实交代）
    const auto = host.querySelector<HTMLButtonElement>('#setting-update-auto')
    expect(!!auto).toBe(!desktop)
  }
  // 唯一允许的请求：授权行读本机引擎的 `GET /api/license/status`（纯本机、不联网，ADR 0193 §五）
  const calls = vi.mocked(fetch).mock.calls.map((c) => String(c[0]))
  expect(calls.filter((u) => !u.includes('/api/license/status'))).toEqual([])
})

// 「支持 Tavotto」只是一条去官网支持页的链接：语言跟着界面走，新窗口打开，页内不发请求
it.each([
  ['en-US', 'https://www.tavotto.com/support/', 'Support Tavotto'],
  ['zh-CN', 'https://www.tavotto.com/zh/support/', '支持 Tavotto'],
] as const)('links the About page to the website support page in %s', async (locale, href, label) => {
  initI18n(locale)
  useUpdateStore.setState({
    status: { current: '0.17.0', auto_check: true, desktop: false, repo_url: '', releases_url: '' } as never,
    desktopChecked: true, desktopPhase: 'idle', desktopUpdate: null,
  })
  await act(async () => { root.render(<TooltipProvider><PrivacyAboutSettings /></TooltipProvider>) })
  const link = host.querySelector<HTMLAnchorElement>('[data-about-support]')!
  expect(link.getAttribute('href')).toBe(href)
  expect(link.getAttribute('target')).toBe('_blank')
  expect(link.textContent).toBe(label)
  const heart = link.querySelector<SVGElement>('[data-about-support-heart]')!
  expect(heart, '文字前有一颗爱心').not.toBeNull()
  expect(heart.getAttribute('aria-hidden')).toBe('true')
  expect(heart.getAttribute('class')).toContain('text-danger')
  expect(heart.querySelector('path')!.getAttribute('fill'), '实心').not.toBe('none')
  expect(link.querySelectorAll('svg').length, '爱心 + 外链箭头').toBe(2)
  expect(link.lastElementChild!.tagName.toLowerCase()).toBe('svg')
})

// 「隐私政策」链接按界面语言打开对应版本（中文版是英文版的译本）
it.each([
  ['en-US', 'https://github.com/Tavotto/Tavotto/blob/main/docs/privacy.md'],
  ['zh-CN', 'https://github.com/Tavotto/Tavotto/blob/main/docs/privacy.zh-CN.md'],
] as const)('opens the privacy policy in the interface language (%s)', async (locale, href) => {
  initI18n(locale)
  useUpdateStore.setState({
    status: { current: '0.17.0', auto_check: true, desktop: false, repo_url: '', releases_url: '' } as never,
    desktopChecked: true, desktopPhase: 'idle', desktopUpdate: null,
  })
  await act(async () => { root.render(<TooltipProvider><PrivacyAboutSettings /></TooltipProvider>) })
  const hrefs = [...host.querySelectorAll<HTMLAnchorElement>('a')].map((a) => a.getAttribute('href'))
  expect(hrefs).toContain(href)
})
