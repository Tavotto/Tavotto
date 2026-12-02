/**
 * `ConnectAiBody`（连接卡内容，不带对话框外壳）与 `StarterChoices` 的行图标参数。
 * 判据的主语：脱离对话框单独挂起来的连接卡渲染出的 DOM 与回调；不传图标时首屏三行的 DOM 与原样一致。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { TooltipProvider } from '@/components/ui/Tooltip'
import { useAiStore } from '@/store/aiStore'
import { resetAgentInstallStore } from '@/store/agentInstallStore'
import { agentCaps, connectCapsOf, VENDORS } from '../testCaps'
import { ConnectAiBody, ConnectAiDialog } from './ConnectAiDialog'

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
HTMLCanvasElement.prototype.getContext = (() => null) as never
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
const newUser = () =>
  connectCapsOf([], {
    vendors: VENDORS.map((v) => (v.id === 'chatgpt' ? { ...v, available: false } : v)),
    agents: [agentCaps({ id: 'codex', state: 'not_installed', installed: false, usable: false })],
  })

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  resetAgentInstallStore()
  globalThis.fetch = (async () => json({})) as typeof fetch
  useAiStore.setState({ caps: newUser(), agent: null, connection: null })
})
afterEach(async () => {
  await act(async () => root?.unmount())
  host?.remove()
  document.body.innerHTML = ''
  useAiStore.setState({ caps: null })
})

async function render(node: React.ReactNode) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))
  await act(async () => {})
}
const q = (sel: string) => document.body.querySelector<HTMLElement>(sel)

describe('ConnectAiBody 脱离对话框单独使用', () => {
  it('新手首屏三行、外发说明都在；首层显示调用方给的开头；「其他方式」进完整列表，「其他兼容接口…」交给外壳', async () => {
    const onManual = vi.fn()
    await render(<ConnectAiBody intro={<p data-test-intro>开头</p>} onConnected={() => {}} onManual={onManual} />)
    expect(q('[data-test-intro]')).not.toBeNull()
    expect(q('[data-connect-starter="subscription"]')).not.toBeNull()
    expect(q('[data-connect-starter="key"]')).not.toBeNull()
    expect(q('[data-connect-outbound]')).not.toBeNull()
    expect(q('[data-connect-dialog]')).toBeNull()

    await act(async () => q('[data-connect-starter-other]')!.click())
    expect(q('[data-connect-starter]')).toBeNull()
    // 厂商多于 5 家：先「更多 AI…」，展开后才有「其他兼容接口…」
    const more = q('[data-connect-more]')
    if (more) await act(async () => more.click())
    await act(async () => q('[data-connect-other]')!.click())
    expect(onManual).toHaveBeenCalledTimes(1)
  })
})

describe('StarterChoices 的行图标', () => {
  it('不传图标：订阅行仍是厂商标志、另两行没有图标', async () => {
    await render(<ConnectAiBody onConnected={() => {}} onManual={() => {}} />)
    const sub = q('[data-connect-starter="subscription"]')!
    expect(sub.className).toBe('flex flex-col px-4 py-2')
    expect(sub.querySelector('[data-test-icon]')).toBeNull()
    expect(q('[data-connect-starter="key"] [aria-hidden] svg, [data-connect-starter="key"] [data-test-icon]')).toBeNull()
  })

  it('传了图标：三行前面各是给定的图标，订阅行不再有厂商标志', async () => {
    await render(
      <ConnectAiBody
        onConnected={() => {}}
        onManual={() => {}}
        starterIcons={{
          subscription: <i data-test-icon="subscription" />,
          key: <i data-test-icon="key" />,
          other: <i data-test-icon="other" />,
        }}
      />,
    )
    expect(q('[data-connect-starter="subscription"] [data-test-icon="subscription"]')).not.toBeNull()
    expect(q('[data-connect-starter="subscription"] img')).toBeNull()
    expect(q('[data-connect-starter="key"] [data-test-icon="key"]')).not.toBeNull()
    expect(q('[data-connect-starter-other] [data-test-icon="other"]')).not.toBeNull()
  })
})

describe('连接弹窗仍由 ConnectAiBody 组成，外壳不变', () => {
  it('品牌区、标题开头、列表、外发说明、「稍后」都在原处', async () => {
    await render(<ConnectAiDialog open onClose={() => {}} />)
    const dialog = q('[data-connect-ai-dialog="general"]')!
    expect(dialog.querySelector('[data-connect-brand]')).not.toBeNull()
    expect(dialog.querySelector('[data-connect-scroll] [data-connect-outbound]')).not.toBeNull()
    expect(dialog.querySelector('[data-connect-scroll]')!.className).toBe('min-h-0 flex-1 overflow-y-auto px-6 pb-2')
    expect(dialog.querySelector('[data-connect-later]')).not.toBeNull()
  })
})
