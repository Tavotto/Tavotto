/**
 * 最近项目缩略图格：有排版画草图（`CanvasThumb`）、没有排版退到第一张图（`<img>`）、都没有 / 取不到 / 图加载失败
 * 一律保留斜线占位，不报错、不加文案。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RecentThumb, resetRecentThumbCache } from './RecentThumb'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const api = vi.hoisted(() => ({ fetchRecentThumb: vi.fn() }))
vi.mock('@/lib/api', async (orig) => ({ ...(await orig<Record<string, unknown>>()), ...api }))

let host: HTMLDivElement
let root: Root

async function mount(path = '/p/a', lastOpened = 1) {
  await act(async () => {
    root.render(<RecentThumb path={path} lastOpened={lastOpened} />)
  })
  await act(async () => {})
}

beforeEach(() => {
  resetRecentThumbCache()
  api.fetchRecentThumb.mockReset()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('RecentThumb', () => {
  it('有排版：画草图，不再是斜线', async () => {
    api.fetchRecentThumb.mockResolvedValue({
      kind: 'sketch',
      rev: 'r1',
      sketch: { page: { w: 80, h: 60 }, objects: [{ type: 'rect', x: 1, y: 1, w: 5, h: 5 }] },
    })
    await mount()
    expect(host.querySelector('[data-home-thumb="sketch"] [data-canvas-thumb]')).not.toBeNull()
    expect(host.querySelector('[data-home-thumb="sketch"]')!.className).toContain('px-9')
    expect(host.querySelector('[data-home-thumb-placeholder]')).toBeNull()
  })

  it('图面板：按序号取真实的图（带修订标识），超过上限的保留空框，图缺失时空框仍在', async () => {
    const panels = Array.from({ length: 8 }, (_, i) => ({
      id: `p${i}`,
      type: 'panel',
      fileId: `f${i}.pdf`,
      x: i * 10,
      y: 0,
      w: 9,
      h: 9,
    }))
    api.fetchRecentThumb.mockResolvedValue({
      kind: 'sketch',
      rev: 'a b',
      sketch: { page: { w: 100, h: 20 }, objects: [{ type: 'text', x: 0, y: 12, w: 5, h: 3, text: 'x' }, ...panels] },
    })
    await mount('/p/g')
    const imgs = [...host.querySelectorAll('image')]
    expect(imgs).toHaveLength(6)
    expect(imgs[0].getAttribute('href')).toBe('/api/projects/thumb/image?path=%2Fp%2Fg&panel=0&rev=a%20b')
    expect(imgs[5].getAttribute('href')).toContain('panel=5')
    // 每个面板（含没取图的 2 个）都有一个结构矩形垫底
    expect(host.querySelectorAll('[data-canvas-thumb] g > rect, [data-canvas-thumb] g > g > rect').length).toBeGreaterThanOrEqual(8)
  })

  it('进入视口才取：没相交时不请求，相交后才取', async () => {
    const calls: Array<(e: unknown[]) => void> = []
    class IO {
      constructor(cb: (e: unknown[]) => void) {
        calls.push(cb)
      }
      observe() {}
      disconnect() {}
    }
    vi.stubGlobal('IntersectionObserver', IO)
    try {
      api.fetchRecentThumb.mockResolvedValue({ kind: 'none' })
      await mount('/p/h')
      expect(api.fetchRecentThumb).not.toHaveBeenCalled()
      await act(async () => calls[0]([{ isIntersecting: true }]))
      expect(api.fetchRecentThumb).toHaveBeenCalledTimes(1)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('只有图：<img> 指向后端缩略图，object-contain', async () => {
    api.fetchRecentThumb.mockResolvedValue({ kind: 'image', mtime: 7 })
    await mount('/p/b')
    const img = host.querySelector('img')!
    expect(img.getAttribute('src')).toBe('/api/projects/thumb/image?path=%2Fp%2Fb&m=7')
    expect(img.className).toContain('object-contain')
    expect(img.className).toContain('border-border-strong') // 与排版草图页面同款细描边
    // 左右留出 ⋯ 按钮的安全边距
    expect(host.querySelector('[data-home-thumb="image"]')!.className).toContain('px-9')
    expect(host.querySelector('[data-home-thumb-placeholder]')).toBeNull()
  })

  it('空项目：保留斜线占位', async () => {
    api.fetchRecentThumb.mockResolvedValue({ kind: 'none' })
    await mount('/p/c')
    expect(host.querySelector('[data-home-thumb-placeholder]')).not.toBeNull()
    expect(host.querySelector('img')).toBeNull()
  })

  it('取事实失败：静默保留斜线', async () => {
    api.fetchRecentThumb.mockRejectedValue(new Error('boom'))
    await mount('/p/d')
    expect(host.querySelector('[data-home-thumb-placeholder]')).not.toBeNull()
  })

  it('图加载失败：静默退回斜线', async () => {
    api.fetchRecentThumb.mockResolvedValue({ kind: 'image', mtime: 1 })
    await mount('/p/e')
    await act(async () => {
      host.querySelector('img')!.dispatchEvent(new Event('error'))
    })
    expect(host.querySelector('img')).toBeNull()
    expect(host.querySelector('[data-home-thumb-placeholder]')).not.toBeNull()
  })

  it('同一项目同一次「上次打开」只问一次', async () => {
    api.fetchRecentThumb.mockResolvedValue({ kind: 'none' })
    await mount('/p/f', 3)
    await mount('/p/f', 3)
    expect(api.fetchRecentThumb).toHaveBeenCalledTimes(1)
  })
})
