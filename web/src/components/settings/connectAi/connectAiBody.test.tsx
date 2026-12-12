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
/** 恰好一个：多渲染了一份（重复的首屏行 / 控件）要红，不许取第一个了事 */
function one(sel: string, within: ParentNode = document.body): HTMLElement {
  const hits = within.querySelectorAll<HTMLElement>(sel)
  expect(hits.length, `${sel} 应恰好一个`).toBe(1)
  return hits[0]!
}
/** 一个都没有 */
function none(sel: string, within: ParentNode = document.body): void {
  expect(within.querySelectorAll(sel).length, `${sel} 不应出现`).toBe(0)
}

describe('ConnectAiBody 脱离对话框单独使用', () => {
  it('新手首屏三行、「隐私政策」链接都在；首层显示调用方给的开头；「其他方式」进完整列表，「其他兼容接口…」交给外壳', async () => {
    const onManual = vi.fn()
    await render(<ConnectAiBody intro={<p data-test-intro />} onConnected={() => {}} onManual={onManual} />)
    one('[data-test-intro]')
    one('[data-connect-starter="subscription"]')
    one('[data-connect-starter="key"]')
    one('[data-connect-privacy]')
    // 不带对话框外壳：弹窗的锚点（`data-connect-ai-dialog`，下面最后一组用例是它的正对照）与外壳各件都不在
    none('[data-connect-ai-dialog]')
    none('[data-connect-brand]')
    none('[data-connect-later]')

    await act(async () => one('[data-connect-starter-other]').click())
    none('[data-connect-starter]')
    // 厂商多于 5 家：先「更多 AI…」，展开后才有「其他兼容接口…」
    await act(async () => one('[data-connect-more]').click())
    await act(async () => one('[data-connect-other]').click())
    expect(onManual).toHaveBeenCalledTimes(1)
  })
})

describe('StarterChoices 的行图标', () => {
  it('不传图标：订阅行仍是厂商标志、另两行没有图标', async () => {
    await render(<ConnectAiBody onConnected={() => {}} onManual={() => {}} />)
    const sub = one('[data-connect-starter="subscription"]')
    expect(sub.className).toBe('flex flex-col px-4 py-2')
    none('[data-test-icon]', sub)
    none('[aria-hidden] svg, [data-test-icon]', one('[data-connect-starter="key"]'))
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
    const sub = one('[data-connect-starter="subscription"]')
    one('[data-test-icon="subscription"]', sub)
    none('img', sub)
    one('[data-test-icon="key"]', one('[data-connect-starter="key"]'))
    one('[data-test-icon="other"]', one('[data-connect-starter-other]'))
  })
})

describe('连接弹窗仍由 ConnectAiBody 组成，外壳不变', () => {
  it('品牌区、标题开头、列表、「隐私政策」链接、「稍后」都在原处', async () => {
    await render(<ConnectAiDialog open onClose={() => {}} />)
    // 正对照：弹窗渲染时外壳的锚点确实在（上面「不带外壳」的断言查的是同一个锚点）
    one('[data-connect-ai-dialog]')
    const dialog = one('[data-connect-ai-dialog="general"]')
    one('[data-connect-brand]', dialog)
    const scroll = one('[data-connect-scroll]', dialog)
    one('[data-connect-privacy]', scroll)
    expect(scroll.className).toBe('min-h-0 flex-1 overflow-y-auto px-6 pb-2')
    one('[data-connect-later]', dialog)
  })
})
