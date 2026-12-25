/**
 * `useCompactBadge` 布局读取节流与收放正确性回归测试。
 *
 * 目标：
 *   1. 父组件发生与角标尺寸无关的重渲染（如拖动坐标变化）时，不再触发同步强制布局读取
 *      （`offsetParent` / `clientWidth` / `scrollWidth` 计数为 0）；
 *   2. `zoom` 变化、面板宽度 `obj.w` 变化、角标文案/语言变化、角标由隐藏变为挂载，
 *      以及宿主容器独立变更尺寸（ResizeObserver）时，仍按 `host.clientWidth * zoom - 8`
 *      与 `+ 0.5` 阈值准确收放。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (orig) => {
  const real = await orig<typeof import('@/lib/api')>()
  return { ...real, fetchRuntimeStatus: vi.fn(), fetchRuntimeAssets: vi.fn(), engineRender: vi.fn() }
})

import { applyLocale } from '@/i18n'
import { PanelView } from '@/canvas/PanelView'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useViewportStore } from '@/store/viewportStore'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const png = (extra: Partial<PanelObject> = {}): PanelObject => ({
  id: 'p1',
  type: 'panel',
  fileId: 'plot.png',
  fileKind: 'raster',
  script: 'figure.py',
  figureFrame: 1,
  nativeW: 127,
  nativeH: 81.28,
  pxW: 360,
  pxH: 230,
  x: 10,
  y: 10,
  w: 80,
  h: 60,
  overrides: [],
  ...extra,
})

let host: HTMLDivElement
let root: Root
let naturalWidth = 184
let panelPx = 300
/** 所在标签页 display:none：浏览器此时 `offsetParent` 为 null、宽度为 0 */
let tabHidden = false
let reads = { scrollWidth: 0, offsetParent: 0, clientWidth: 0 }
let roCallbacks: Array<() => void> = []
const OriginalResizeObserver = globalThis.ResizeObserver

const installLayoutSpies = () => {
  reads = { scrollWidth: 0, offsetParent: 0, clientWidth: 0 }
  Object.defineProperty(HTMLElement.prototype, 'scrollWidth', {
    configurable: true,
    get() {
      if ((this as HTMLElement).hasAttribute('data-panel-badge')) {
        reads.scrollWidth++
        return naturalWidth
      }
      return 0
    },
  })
  Object.defineProperty(HTMLElement.prototype, 'offsetParent', {
    configurable: true,
    get() {
      if ((this as HTMLElement).hasAttribute('data-state')) {
        reads.offsetParent++
        return tabHidden ? null : (this as HTMLElement).parentElement
      }
      return null
    },
  })
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get() {
      if ((this as HTMLElement).hasAttribute('data-display')) {
        reads.clientWidth++
        return panelPx
      }
      return 0
    },
  })
}

const resetReads = () => {
  reads = { scrollWidth: 0, offsetParent: 0, clientWidth: 0 }
}

const chip = () => host.querySelector<HTMLElement>('[data-panel-badge]')

beforeEach(() => {
  naturalWidth = 184
  panelPx = 300
  tabHidden = false
  roCallbacks = []
  globalThis.ResizeObserver = class MockResizeObserver {
    private cb: () => void
    constructor(cb: ResizeObserverCallback) {
      this.cb = () => cb([], this as unknown as ResizeObserver)
    }
    observe() {
      roCallbacks.push(this.cb)
    }
    unobserve() {}
    disconnect() {
      roCallbacks = roCallbacks.filter((c) => c !== this.cb)
    }
  } as unknown as typeof ResizeObserver

  installLayoutSpies()
  useRenderStore.getState().clear()
  useSelectionStore.getState().clear()
  useViewportStore.setState({ zoom: 1 })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  act(() => root.unmount())
  host.remove()
  await applyLocale('zh-CN')
  delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollWidth
  delete (HTMLElement.prototype as unknown as Record<string, unknown>).offsetParent
  delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientWidth
  globalThis.ResizeObserver = OriginalResizeObserver
  useSelectionStore.getState().clear()
  useViewportStore.setState({ zoom: 1 })
})

describe('useCompactBadge 布局读取与收放行为', () => {
  it('无关父重渲染（如移动面板坐标）不触发任何同步强制布局读取', () => {
    useSelectionStore.getState().set(['p1'])
    panelPx = 300
    naturalWidth = 184
    const base = png()

    act(() => root.render(<PanelView obj={base} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)

    resetReads()
    for (let i = 1; i <= 10; i++) {
      act(() => root.render(<PanelView obj={{ ...base, x: 10 + i, y: 10 + i }} />))
    }

    expect(reads.offsetParent).toBe(0)
    expect(reads.clientWidth).toBe(0)
    expect(reads.scrollWidth).toBe(0)
  })

  it('zoom 缩放按 host.clientWidth * zoom - 8 与 + 0.5 精确阈值收放', () => {
    useSelectionStore.getState().set(['p1'])
    // natural = 184; 临界点：hostW * zoom - 8 = 183.5 → hostW * zoom = 191.5
    naturalWidth = 184
    panelPx = 200
    const base = png()

    // zoom = 1 → avail = 192, 184 > 192.5 为 false → 展开
    act(() => root.render(<PanelView obj={base} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)

    // zoom = 0.95 → avail = 182, 184 > 182.5 为 true → 收成图标
    act(() => useViewportStore.setState({ zoom: 0.95 }))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(true)

    // zoom = 0.9575 → avail = 183.5, 184 > 184.0 为 false（刚好贴齐 +0.5 阈值）→ 展开
    act(() => useViewportStore.setState({ zoom: 0.9575 }))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)

    // zoom = 0.957 → avail = 183.4, 184 > 183.9 为 true → 收成图标
    act(() => useViewportStore.setState({ zoom: 0.957 }))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(true)
  })

  it('面板宽度 obj.w 变化时同步重新判定收放', () => {
    useSelectionStore.getState().set(['p1'])
    naturalWidth = 184
    panelPx = 300
    const base = png({ w: 100 })

    act(() => root.render(<PanelView obj={base} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)

    // 缩窄面板
    panelPx = 90
    act(() => root.render(<PanelView obj={{ ...base, w: 30 }} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(true)

    // 再拉宽面板
    panelPx = 300
    act(() => root.render(<PanelView obj={{ ...base, w: 100 }} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)
  })

  it('角标文案或语言变化时从 compact 展开重测自然宽度', async () => {
    const base = png({ w: 50 })
    const key = renderKeyOf(base)
    useRenderStore.setState({
      byKey: { [key]: { stale: true, status: 'idle' } },
      latest: {},
      building: {},
      tracked: {},
    } as never)

    // 初始窄容器 + 长文案（184 > 132.5）→ 收成图标
    panelPx = 140
    naturalWidth = 184
    act(() => root.render(<PanelView obj={base} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(true)

    // 切语言后新文案较短（80 <= 132.5）→ 先展开重测，再保持展开态
    naturalWidth = 80
    await act(async () => {
      await applyLocale('en-US')
    })
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)
  })

  it('角标由未挂载变为挂载（info: null → non-null）时立即测量并收起', () => {
    panelPx = 80
    naturalWidth = 184
    const base = png()

    // 未选中：无角标
    act(() => root.render(<PanelView obj={base} />))
    expect(chip()).toBeNull()

    // 选中后角标挂载，应立即识别窄面板并收起
    act(() => useSelectionStore.getState().set(['p1']))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(true)
  })

  it('宿主容器尺寸通过 ResizeObserver 独立变化（如隐藏标签页切回可见）时重新测量', () => {
    useSelectionStore.getState().set(['p1'])
    // 角标在 display: none 的隐藏标签页里挂上：没有 offsetParent、量不到宽度，但观察者必须已经装上
    tabHidden = true
    panelPx = 0
    naturalWidth = 0
    const base = png()

    act(() => root.render(<PanelView obj={base} />))
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(false)

    expect(roCallbacks.length).toBeGreaterThan(0)

    // 切回可见后宿主有了真实宽度，但 obj.w 与 zoom 均未变
    tabHidden = false
    panelPx = 80
    naturalWidth = 184
    act(() => {
      for (const cb of roCallbacks) cb()
    })
    expect(chip()?.hasAttribute('data-badge-compact')).toBe(true)
  })
})
