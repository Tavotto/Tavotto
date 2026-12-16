/**
 * 最近项目缩略图格：有排版画草图（`CanvasThumb`）、没有排版退到第一张图（`<img>`）、都没有 / 取不到 / 图加载失败
 * 一律保留斜线占位，不报错、不加文案。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RecentThumb, resetRecentThumbCache } from './RecentThumb'
import { RENDER_RETRY_DELAYS_MS } from '@/lib/imgRetry'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const api = vi.hoisted(() => ({ fetchRecentThumb: vi.fn() }))
vi.mock('@/lib/api', async (orig) => ({ ...(await orig<Record<string, unknown>>()), ...api }))

let host: HTMLDivElement
let root: Root

async function mount(path = '/p/a', lastOpened = 1, size?: 'card' | 'detail') {
  await act(async () => {
    root.render(<RecentThumb path={path} lastOpened={lastOpened} size={size} />)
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

  it('详情卡：外框与斜线占位同尺寸，缩略图在框里居中', async () => {
    api.fetchRecentThumb.mockResolvedValue({
      kind: 'sketch',
      rev: 'r1',
      sketch: { page: { w: 80, h: 60 }, objects: [{ type: 'rect', x: 1, y: 1, w: 5, h: 5 }] },
    })
    await mount('/p/d', 1, 'detail')
    // 外框就是斜线占位那个框（同尺寸），装上缩略图后只是不画排线；缩略图在框里居中
    const frame = host.querySelector<HTMLElement>('.hatch-box')!
    expect(frame.className).toContain('h-37')
    expect(frame.hasAttribute('data-filled')).toBe(true)
    expect(frame.querySelector('[data-home-thumb="sketch"] [data-canvas-thumb]')).not.toBeNull()
    expect(frame.querySelector('[data-home-thumb="sketch"]')!.className).toContain('justify-center')
    // 外框里不再套一圈「页面」框（用户 12-16：不要内框，图按比例直接居中）
    expect(frame.querySelector('[data-thumb-page]')!.getAttribute('stroke')).toBe('none')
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

  it('图加载失败：先按背压退避重试同一地址，用完才静默退回斜线', async () => {
    api.fetchRecentThumb.mockResolvedValue({ kind: 'image', mtime: 1 })
    await mount('/p/e')
    vi.useFakeTimers()
    try {
      const fail = () => act(async () => void host.querySelector('img')!.dispatchEvent(new Event('error')))
      for (const [i, delay] of RENDER_RETRY_DELAYS_MS.entries()) {
        await fail()
        await act(async () => void vi.advanceTimersByTime(delay))
        expect(host.querySelector('img')!.getAttribute('src')).toContain(`&r=${i + 1}`)
      }
      await fail()
    } finally {
      vi.useRealTimers()
    }
    expect(host.querySelector('img')).toBeNull()
    expect(host.querySelector('[data-home-thumb-placeholder]')).not.toBeNull()
  })

  it('草图里的面板图遇到背压也重试', async () => {
    api.fetchRecentThumb.mockResolvedValue({
      kind: 'sketch',
      rev: 'r1',
      sketch: { page: { w: 80, h: 60 }, objects: [{ type: 'panel', fileId: 'a.pdf', x: 1, y: 1, w: 5, h: 5 }] },
    })
    await mount('/p/q')
    vi.useFakeTimers()
    try {
      await act(async () => void host.querySelector('image')!.dispatchEvent(new Event('error')))
      await act(async () => void vi.advanceTimersByTime(1000))
      expect(host.querySelector('image')!.getAttribute('href')).toContain('&r=1')
    } finally {
      vi.useRealTimers()
    }
  })

  it('再进主页（last_opened 没变）：先画上次的，同时重问，排版变了就换成新的', async () => {
    const sketch = (rev: string) => ({
      kind: 'sketch',
      rev,
      sketch: { page: { w: 80, h: 60 }, objects: [{ type: 'panel', fileId: 'a.pdf', x: 1, y: 1, w: 5, h: 5 }] },
    })
    const href = () => host.querySelector('image')!.getAttribute('href')
    api.fetchRecentThumb.mockResolvedValueOnce(sketch('old'))
    await mount('/p/f', 3)
    expect(href()).toContain('rev=old')
    act(() => root.unmount())
    root = createRoot(host)
    let answer!: (v: unknown) => void
    api.fetchRecentThumb.mockReturnValueOnce(new Promise((r) => (answer = r)))
    await mount('/p/f', 3)
    expect(api.fetchRecentThumb).toHaveBeenCalledTimes(2)
    expect(href()).toContain('rev=old') // 回来之前不闪回斜线
    await act(async () => answer(sketch('new')))
    expect(href()).toContain('rev=new')
  })
})
