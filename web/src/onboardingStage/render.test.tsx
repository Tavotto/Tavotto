/**
 * 舞台渲染冒烟：把夹具的每一刻放回真 store，再挂真工作台（`WorkspaceFrame`），看它挂得起来、该有的区块都在。
 * 判据的主语：放回快照之后**真组件树**的渲染结果——不抛错、没有「找不到 store」、画布 / 右栏 / 左轨这几个舞台取景要用的
 * 区块都在。产品改了组件、快照放回去组件就挂不起来时，这里红（`fixtures.test.ts` 只核键名，核不到值的形状）。
 * 中英两种界面语言各挂一遍（舞台跟外层同一门语言，`StageCommand.locale`）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { WorkspaceFrame } from '@/components/WorkspaceFrame'
import { IconProvider } from '@/components/ui/Icon'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { applyLocale, initI18n, type Locale } from '@/i18n'
import { EngineError } from '@/lib/api'
import { setEngineTransport } from '@/lib/engineTransport'
import { applyMoment, loadStory, type Moment } from './seed'

/** jsdom 没有 ResizeObserver（画布视口上报靠它） */
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver

const DATA: Moment[] = ['C', 'D', 'E', 'F', 'G', 'H', 'I', 'J']
const SCRIPT: Moment[] = ['S0', 'S1', 'S2', 'S3', 'F', 'G', 'H', 'I', 'J']
const MOMENTS: [string, Moment][] = [
  ...(['0', 'A', 'B'] as Moment[]).map((m) => ['', m] as [string, Moment]),
  ...DATA.map((m) => ['line_band-1', m] as [string, Moment]),
  ...SCRIPT.map((m) => ['script-0', m] as [string, Moment]),
]
const LOCALES: Locale[] = ['zh-CN', 'en-US']
const CASES: [Locale, string, Moment][] = LOCALES.flatMap((l) => MOMENTS.map(([k, m]) => [l, k, m] as [Locale, string, Moment]))

beforeAll(async () => {
  initI18n('zh-CN')
  setEngineTransport({
    render: () => new Promise(() => {}),
    previewPngUrl: () => Promise.reject(new EngineError('stage has no engine')),
    panelSrc: () => null,
  })
  for (const key of ['line_band-1', 'script-0']) expect(await loadStory(key)).toBe(true)
})

let root: Root | null = null
let host: HTMLDivElement | null = null
afterAll(async () => {
  await applyLocale('zh-CN')
})
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  root = null
  host = null
})

describe('夹具每一刻放回真 store 后，真工作台挂得起来', () => {
  it.each(CASES)('%s：%s 时刻 %s', async (locale, key, m) => {
    await applyLocale(locale)
    const warn = vi.spyOn(console, 'warn')
    const error = vi.spyOn(console, 'error')
    applyMoment(m, key || null)
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => {
      root!.render(
        <IconProvider>
          <TooltipProvider>
            <WorkspaceFrame />
          </TooltipProvider>
        </IconProvider>,
      )
    })
    expect(host.querySelector('[data-rail]'), '左轨').not.toBeNull()
    expect(host.querySelector('[data-inspector-panel]'), '右栏').not.toBeNull()
    expect(warn.mock.calls.filter((c) => String(c[0]).includes('[stage] stores not found'))).toEqual([])
    // React 的渲染错误（组件抛错、非法子节点）会走 console.error
    expect(error.mock.calls.filter((c) => /The above error occurred|Objects are not valid as a React child|Cannot read properties/.test(String(c[0])))).toEqual([])
    warn.mockRestore()
    error.mockRestore()
  })
})

describe('放回快照不带回抓取窗口的视口几何', () => {
  it('可视区宽高与原点保持这扇窗量到的值（之后的「适应」按它算）', async () => {
    const { useViewportStore } = await import('@/store/viewportStore')
    useViewportStore.setState({ viewW: 1234, viewH: 567, originX: 11, originY: 22 })
    applyMoment('E', 'line_band-1')
    const v = useViewportStore.getState()
    expect([v.viewW, v.viewH, v.originX, v.originY]).toEqual([1234, 567, 11, 22])
  })
})
