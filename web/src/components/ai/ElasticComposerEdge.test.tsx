import { act, useRef, type ReactElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useElasticComposerEdge } from './ElasticComposerEdge'

function Host({ enabled = true, accepting = false }: { enabled?: boolean; accepting?: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  const { active, layer } = useElasticComposerEdge({ hostRef: ref, enabled, accepting })
  return (
    <div ref={ref} data-host data-elastic={active || undefined}>
      {layer}
    </div>
  )
}

/** 输入框在视口里的位置：左上 (100, 400)，336×96 */
function placeHost() {
  const host = document.querySelector<HTMLElement>('[data-host]')!
  host.getBoundingClientRect = () => ({ left: 100, top: 400, right: 436, bottom: 496, width: 336, height: 96, x: 100, y: 400, toJSON: () => ({}) })
  Object.defineProperty(host, 'offsetWidth', { configurable: true, value: 336 })
  Object.defineProperty(host, 'offsetHeight', { configurable: true, value: 96 })
  return host
}

function drag(type: 'dragover' | 'drop' | 'dragleave', x: number, y: number, types: string[] = ['Files'], relatedTarget: EventTarget | null = document.body) {
  const e = new Event(type, { bubbles: true, cancelable: true }) as DragEvent
  Object.assign(e, { clientX: x, clientY: y, dataTransfer: { types }, relatedTarget })
  act(() => {
    document.body.dispatchEvent(e)
  })
  return e
}

const svg = () => document.querySelector('[data-ai-composer-elastic]')

let root: Root | null = null
let box: HTMLDivElement | null = null
function render(el: ReactElement) {
  box = document.createElement('div')
  document.body.appendChild(box)
  const r = createRoot(box)
  root = r
  act(() => r.render(el))
  return {
    rerender: (next: ReactElement) => act(() => r.render(next)),
    unmount: () => {
      act(() => r.unmount())
      box?.remove()
      root = null
    },
  }
}

let reduce = false
beforeEach(() => {
  reduce = false
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame', 'performance'] })
  window.matchMedia = ((q: string) => ({ matches: q.includes('reduce') && reduce, media: q, addEventListener() {}, removeEventListener() {} })) as never
})
afterEach(() => {
  if (root) act(() => root!.unmount())
  root = null
  box?.remove()
  vi.useRealTimers()
})

describe('改图助手输入框的弹性边', () => {
  it('静止时什么都不挂（DOM 与改版前一样）', () => {
    render(<Host />)
    expect(svg()).toBeNull()
    expect(document.querySelector('[data-host]')!.hasAttribute('data-elastic')).toBe(false)
  })

  it('拖着文件靠近才挂上；只读坐标，不 preventDefault（收不收文件仍归输入框自己）', () => {
    render(<Host />)
    placeHost()
    const e = drag('dragover', 80, 440)
    expect(svg()).not.toBeNull()
    expect(document.querySelector('[data-host]')!.hasAttribute('data-elastic')).toBe(true)
    expect(e.defaultPrevented).toBe(false)
  })

  it('离得远、拖的不是文件、输入框不收文件、减少动态效果：都不动', () => {
    const { unmount } = render(<Host />)
    placeHost()
    drag('dragover', 10, 10)
    drag('dragover', 80, 440, ['text/plain'])
    expect(svg()).toBeNull()
    unmount()

    const off = render(<Host enabled={false} />)
    placeHost()
    drag('dragover', 80, 440)
    expect(svg()).toBeNull()
    off.unmount()

    reduce = true
    render(<Host />)
    placeHost()
    drag('dragover', 80, 440)
    expect(svg()).toBeNull()
  })

  it('接收态画在这层上（输入框接住时才是 accent 虚线）', () => {
    const { rerender } = render(<Host />)
    placeHost()
    drag('dragover', 120, 440)
    expect(svg()!.hasAttribute('data-accepting')).toBe(false)
    rerender(<Host accepting />)
    expect(svg()!.hasAttribute('data-accepting')).toBe(true)
  })

  it('没有 dragend 也能收尾：dragover 断流、拖出窗口、松手后都回弹并卸掉这层', () => {
    for (const end of ['idle', 'leave', 'drop'] as const) {
      const { unmount } = render(<Host />)
      placeHost()
      drag('dragover', 120, 440)
      expect(svg()).not.toBeNull()
      if (end === 'leave') drag('dragleave', 0, 0, ['Files'], null)
      if (end === 'drop') drag('drop', 120, 440)
      act(() => {
        vi.advanceTimersByTime(10_000)
      })
      expect(svg(), end).toBeNull()
      expect(document.querySelector('[data-host]')!.hasAttribute('data-elastic')).toBe(false)
      unmount()
    }
  })
})
