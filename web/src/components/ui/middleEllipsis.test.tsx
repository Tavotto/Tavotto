/**
 * ui/MiddleEllipsis：按盒宽测量、窗口变宽 / 变窄重算、title 放全文、读屏拿全名。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MiddleEllipsis } from './MiddleEllipsis'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root
let width = 300
let roCb: (() => void) | null = null
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  width = 300
  roCb = null
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(cb: () => void) {
        roCb = cb
      }
      observe() {}
      disconnect() {}
      unobserve() {}
    },
  )
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    font: '',
    measureText: (t: string) => ({ width: Array.from(t).length * 10 }),
  } as never)
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const visible = () => host.querySelector<HTMLElement>('[data-middle-ellipsis-shown]')!
const outer = () => host.querySelector<HTMLElement>('[data-middle-ellipsis]')!

it('路径：放不下时保开头与结尾，title 是全路径，sr-only 是全路径', () => {
  const full = '/Users/jiaqi/Library/Scratchpad/e2e/tmpcpvzgpvb/figures'
  act(() => root.render(<MiddleEllipsis text={full} kind="path" />))
  const v = visible()
  expect(v.textContent).toMatch(/^\/Users.*\/…\/.*\/figures$/)
  expect(v.textContent!.length * 10).toBeLessThanOrEqual(300)
  expect(outer().getAttribute('title')).toBe(full)
  expect(v.getAttribute('aria-hidden')).toBe('true')
  expect(host.querySelector('.sr-only')!.textContent).toBe(full)
})

it('放得下完整显示，不加 title、不隐藏、没有 sr-only 副本', () => {
  act(() => root.render(<MiddleEllipsis text="/a/b/figures" kind="path" />))
  expect(visible().textContent).toBe('/a/b/figures')
  expect(visible().getAttribute('aria-hidden')).toBeNull()
  expect(host.querySelector('.sr-only')).toBeNull()
  expect(outer().getAttribute('title')).toBeNull()
})

it('宽度变化后重新计算', () => {
  const full = '/Users/jiaqi/Library/Scratchpad/e2e/tmpcpvzgpvb/figures'
  act(() => root.render(<MiddleEllipsis text={full} kind="path" />))
  const before = visible().textContent!
  width = 600
  act(() => roCb?.())
  expect(visible().textContent).toBe(full)
  width = 120
  act(() => roCb?.())
  expect(visible().textContent!.length).toBeLessThan(before.length)
  expect(visible().textContent!.endsWith('/figures')).toBe(true)
})

it('文件名：头 + … + 带扩展名的尾', () => {
  act(() => root.render(<MiddleEllipsis text="Q4-board-deck-final-v4-notes.pdf" />))
  expect(visible().textContent).toMatch(/^Q4-.*….*notes\.pdf$/)
})

it('量不了宽度（盒宽 0）时退回完整文字 + CSS 省略，全文仍在 DOM', () => {
  width = 0
  act(() => root.render(<MiddleEllipsis text="/a/b/c/d/figures" kind="path" />))
  expect(visible().textContent).toBe('/a/b/c/d/figures')
  expect(visible().className).toContain('text-ellipsis')
})

// 控件由内容撑宽时盒宽 = 文字宽（带小数）；clientWidth 会取整，舍掉的零点几像素不许让短名字被误省略（`pick.py` 43.03 px → 43）
it.each([
  ['盒宽向下取整', 'abcde', 10.08, 50, '50.4px'],
  ['画布量字比排版略宽', 'abcde', 10.08, 50, '50.2px'],
])('由内容撑宽时完整显示：%s', (_name, text, charWidth, client, cssWidth) => {
  width = client
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    font: '',
    measureText: (t: string) => ({ width: Array.from(t).length * charWidth }),
  } as never)
  const real = window.getComputedStyle.bind(window)
  vi.spyOn(window, 'getComputedStyle').mockImplementation((el, pseudo) => {
    const cs = real(el, pseudo)
    return new Proxy(cs, { get: (t, k) => (k === 'width' ? cssWidth : Reflect.get(t, k, t)) })
  })
  act(() => root.render(<MiddleEllipsis text={text} />))
  expect(visible().textContent).toBe(text)
  expect(visible().getAttribute('aria-hidden')).toBeNull()
})

it('真的放不下（差一个像素以上）仍然省略', () => {
  width = 99
  act(() => root.render(<MiddleEllipsis text="abcdefghij" />))
  expect(visible().textContent).toContain('…')
})
