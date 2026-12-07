/**
 * 素材网格分批画卡：上千张图的文件夹一次全画会在 WebKit 里排版几十秒、整窗卡死（12-07 beta 真机：
 * 一个连着打包程序与图片目录的论文文件夹，切到「素材」卡 34 s）。先画一批，滚到底附近接着画；键盘走到的那张总在已画范围里。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchPanels: vi.fn().mockResolvedValue({ figures_dir: '/p', panels: [] }),
  refreshProject: vi.fn().mockResolvedValue({}),
  fetchRuntimeAssets: vi.fn().mockResolvedValue({ assets: [] }),
  fetchReadiness: vi.fn().mockResolvedValue(null),
  fetchRegistry: vi.fn().mockResolvedValue({
    source: '', scripts: {}, candidates: [], conflicts: {}, all_scripts: [],
  }),
}))

import type { PanelInfo, UnsupportedAsset } from '@/lib/api'
import { AssetBrowser } from '@/components/left/AssetBrowser'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useAssetBrowseStore } from '@/store/assetBrowseStore'
import { resetAssetLoadBookkeeping, useAssetStore } from '@/store/assetStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= () => {}
Element.prototype.hasPointerCapture ??= () => false
Element.prototype.releasePointerCapture ??= () => {}
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof ResizeObserver

const panel = (id: string, over: Partial<PanelInfo> = {}): PanelInfo => ({
  id,
  name: id.replace(/\.[^.]+$/, ''),
  folder: '.',
  kind: 'raster',
  native_w_mm: 80,
  native_h_mm: 60,
  mtime: 1,
  ...over,
})

let host: HTMLElement
let root: Root

async function mount(panels: PanelInfo[], unsupported: UnsupportedAsset[] = []) {
  useAssetStore.setState({
    panels,
    byId: Object.fromEntries(panels.map((p) => [p.id, p])),
    unsupported,
    loaded: true,
    loading: false,
    error: null,
  })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <AssetBrowser />
      </TooltipProvider>,
    )
  })
}

const cardOf = (id: string) =>
  host.querySelector<HTMLElement>(`[data-card="${CSS.escape(id)}"]`)!

beforeEach(() => {
  localStorage.clear()
  resetAssetLoadBookkeeping()
  useAssetBrowseStore.getState().clear()
  useRuntimeAssetStore.getState().clear()
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

const ids = Array.from({ length: 150 }, (_, i) => `fig${String(i).padStart(3, '0')}.png`)
const cards = () => {
  const lists = host.querySelectorAll('[data-asset-list]')
  expect(lists).toHaveLength(1)
  return lists[0].querySelectorAll(':scope > li').length
}
const scroller = () => {
  const all = host.querySelectorAll<HTMLElement>('[data-asset-scroll]')
  expect(all).toHaveLength(1)
  return all[0]
}

// jsdom 不排版（矩形全是 0）：默认把哨兵放在可视区底边下方很远（= 用户还没往下滚）
let viewportBottom = 0
beforeEach(() => {
  viewportBottom = 0
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    if (this.hasAttribute('data-asset-more')) return { top: 10_000, bottom: 10_001 } as DOMRect
    return { top: 0, bottom: viewportBottom } as DOMRect
  })
})
afterEach(() => vi.restoreAllMocks())

describe('素材网格分批画卡', () => {
  it('一百五十张图只先画第一批，列表底下留一个哨兵；计数仍是全部', async () => {
    await mount(ids.map((id) => panel(id)))
    expect(cards()).toBe(60)
    expect(host.querySelectorAll('[data-asset-more]')).toHaveLength(1)
    expect(host.textContent).toContain('150')
  })

  it('滚动后哨兵进到可视区下方 600px 之内：接着画下一批，画完哨兵消失', async () => {
    await mount(ids.map((id) => panel(id)))
    // 滚到底附近：可视区底边离哨兵不到 600px
    viewportBottom = 9_500
    for (let i = 0; i < 3; i++) {
      await act(async () => {
        scroller().dispatchEvent(new Event('scroll'))
        await new Promise((r) => requestAnimationFrame(() => r(null)))
      })
    }
    expect(cards()).toBe(150)
    expect(host.querySelectorAll('[data-asset-more]')).toHaveLength(0)
  })

  it('方向键走到还没画的那一张：先画出来再聚焦', async () => {
    await mount(ids.map((id) => panel(id)))
    const last = cardOf(ids[59])
    await act(async () => {
      last.focus()
    })
    await act(async () => {
      last.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
      await new Promise((r) => requestAnimationFrame(() => r(null)))
    })
    expect(cardOf(ids[60])).not.toBeNull()
    expect(document.activeElement).toBe(cardOf(ids[60]))
  })
})
