import { afterEach, beforeEach, expect, it } from 'vitest'
import { stageDimSelectors, syncDimInert } from './dimInert'

const CSS = `
[data-topbar] { transition: opacity 360ms; }
:root[data-stage-moment='C'] [data-inspector-panel] [data-prop]:not([data-prop='text']) { opacity: 0.35; }
:root[data-stage-focus='canvas'] [data-topbar] { opacity: 0.6; }
:root[data-stage-moment='C'] [data-keep] { opacity: 1; }
[data-product-dim] { opacity: 0.5; }
`

let style: HTMLStyleElement
beforeEach(() => {
  style = document.createElement('style')
  style.textContent = CSS
  document.head.appendChild(style)
  document.body.innerHTML = `
    <header data-topbar><button>撤销</button></header>
    <aside data-inspector-panel>
      <div data-prop="text"><input aria-label="内容"></div>
      <div data-prop="size"><input aria-label="字号"></div>
    </aside>
    <div data-product-dim><button>产品自己的</button></div>
    <div data-own inert></div>`
  document.documentElement.dataset.stageMoment = 'C'
  document.documentElement.dataset.stageFocus = 'canvas'
})
afterEach(() => {
  style.remove()
  document.body.innerHTML = ''
  delete document.documentElement.dataset.stageMoment
  delete document.documentElement.dataset.stageFocus
})

const inert = (sel: string) => document.querySelector(sel)!.hasAttribute('inert')

it('只读舞台自己的压淡规则（选择器带 data-stage-、不透明度 < 1）', () => {
  const sels = stageDimSelectors(document)
  expect(sels).toHaveLength(2)
  expect(sels.every((s) => s.includes('data-stage-'))).toBe(true)
})

it('能动手的那一站：压淡的区域标 inert，要操作的那一行和产品自己的样式不动', () => {
  syncDimInert(document, true)
  expect(inert('[data-topbar]')).toBe(true)
  expect(inert('[data-prop="size"]')).toBe(true)
  expect(inert('[data-prop="text"]')).toBe(false)
  expect(inert('[data-product-dim]')).toBe(false)
})

it('换站后不再压淡的摘掉标记；关掉时全部摘掉，产品自己标的 inert 不碰', () => {
  syncDimInert(document, true)
  document.documentElement.dataset.stageFocus = 'none'
  syncDimInert(document, true)
  expect(inert('[data-topbar]')).toBe(false)
  expect(inert('[data-prop="size"]')).toBe(true)
  syncDimInert(document, false)
  expect(inert('[data-prop="size"]')).toBe(false)
  expect(inert('[data-own]')).toBe(true)
})
