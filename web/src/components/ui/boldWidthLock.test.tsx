import { act, useRef } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useBoldWidthLock } from './useBoldWidthLock'

/**
 * jsdom 不排版，这里给元素装一套假几何：宽度只看内联字重与 `min-width`，外层横滚条像浏览器那样
 * 在内容变窄时把 `scrollLeft` 夹回去。真字体上的同一件事在 e2e/canvas-tabs-scroll.spec.ts 量
 */
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const LABEL = 'Figure 1'

function Probe() {
  const ref = useRef<HTMLSpanElement>(null)
  useBoldWidthLock(ref)
  return (
    <div data-strip>
      <span ref={ref} data-label>
        {LABEL}
      </span>
    </div>
  )
}

function layout(w400: number, w600: number, scrollFromEnd: number) {
  const VIEW = 50
  let left: number | null = null
  const widthOf = (el: HTMLElement) =>
    Math.max(el.style.fontWeight === '600' ? w600 : w400, parseFloat(el.style.minWidth) || 0)
  const max = () => widthOf(document.querySelector<HTMLElement>('[data-label]')!) - VIEW
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    if (!this.hasAttribute('data-label')) return new DOMRect()
    if (left !== null) left = Math.min(left, max())
    return new DOMRect(0, 0, widthOf(this), 20)
  })
  return {
    /** 渲染完成后把条滚到离最右 `scrollFromEnd` 处 */
    scrollNearEnd: () => (left = max() - scrollFromEnd),
    install: (strip: HTMLElement) =>
      Object.defineProperty(strip, 'scrollLeft', {
        configurable: true,
        get: () => left ?? 0,
        set: (v: number) => (left = Math.min(v, max())),
      }),
  }
}

let host: HTMLDivElement
let root: Root
const render = () => act(() => root.render(<Probe />))
const label = () => host.querySelector<HTMLElement>('[data-label]')!

beforeEach(() => {
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
})

describe('useBoldWidthLock', () => {
  it.each([
    ['加粗更宽', 138.47, 139.2, '140px'],
    ['加粗反而更窄（Segoe UI + 微软雅黑）', 138.47, 136.83, '139px'],
  ])('%s：min-width 取两种字重里较宽的那个', (_name, w400, w600, expected) => {
    layout(w400, w600, 0)
    render()
    expect(label().style.minWidth).toBe(expected)
    expect(label().style.fontWeight).toBe('')
    expect(label().style.transition).toBe('')
  })

  it('量宽不挪外层的横滚位置', () => {
    const geo = layout(138.47, 136.83, 0)
    render()
    const strip = host.querySelector<HTMLElement>('[data-strip]')!
    geo.install(strip)
    geo.scrollNearEnd()
    const before = strip.scrollLeft
    render()
    expect(strip.scrollLeft).toBe(before)
  })
})
