/**
 * 顶栏左上角是应用名出现的地方（ADR 0234：测试版是「Tavotto Beta」，正式版仍是「Tavotto」）。
 * 主语：回项目列表那颗胶囊（`[data-home-button]`）里的字；名字来自后端状态的 `app_name`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { TooltipProvider } from '@/components/ui/Tooltip'
import { PRODUCT_NAME } from '@/lib/brand'
import { useUpdateStore } from '@/store/updateStore'
import { requireOne } from '@/test/requireOne'
import { TopBar } from './TopBar'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  useUpdateStore.setState({ ...useUpdateStore.getInitialState(), check: async () => {} })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

async function mount() {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () =>
    root.render(
      <TooltipProvider>
        <TopBar />
      </TooltipProvider>,
    ),
  )
}
const brand = () => requireOne(host, '[data-home-button]').textContent
const status = (patch: Record<string, unknown>) =>
  act(async () =>
    useUpdateStore.setState({
      status: { desktop: true, current: '1.0.3', auto_check: false, releases_url: 'u', ...patch } as never,
    }),
  )

describe('顶栏的应用名', () => {
  it('测试版显示后端给的应用名', async () => {
    await mount()
    await status({ channel: 'beta', app_name: 'Tavotto Beta' })
    expect(brand()).toBe('Tavotto Beta')
  })

  it('正式版与状态没到时一字不变', async () => {
    await mount()
    expect(brand()).toBe(PRODUCT_NAME)
    await status({ channel: 'stable', app_name: 'Tavotto' })
    expect(brand()).toBe('Tavotto')
    await status({})
    expect(brand()).toBe('Tavotto')
  })
})
