/** 忙碌态不改按钮宽度：原内容留在流里只是看不见，转圈绝对居中；从真的点击进入忙碌。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { requireOne, queryAtMostOne } from '@/test/requireOne'
import { Button, IconButton } from './Button'
import { TooltipProvider } from './Tooltip'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const SAVE = '保存'

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

let done: () => void
const work = () => new Promise<void>((resolve) => (done = resolve))
const render = (node: React.ReactNode) => act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))
const button = () => requireOne<HTMLButtonElement>(host, 'button')

async function expectOverlay(assertContent: (b: HTMLButtonElement) => void) {
  await act(async () => button().click())
  const b = button()
  expect(b.getAttribute('aria-busy')).toBe('true')
  const spinner = requireOne(b, '[data-busy-spinner]')
  // 不占排版位置
  expect(spinner.classList.contains('absolute')).toBe(true)
  expect(spinner.classList.contains('inset-0')).toBe(true)
  expect(b.classList.contains('relative')).toBe(true)
  // 原内容还在按钮里（占着原来的宽、仍是可读名称），只是看不见
  assertContent(b)
  expect(b.className).toContain('[-webkit-text-fill-color:transparent]')
  expect(b.className).toContain('[&>:not([data-busy-spinner])]:opacity-0')
  await act(async () => done())
  expect(queryAtMostOne(button(), '[data-busy-spinner]')).toBeNull()
  expect(button().className).not.toContain('text-fill-color')
}

describe('Button 忙碌态', () => {
  it('文字按钮：文字原样留着，转圈叠在正中', async () => {
    await render(<Button onClick={work}>{SAVE}</Button>)
    await expectOverlay((b) => expect(b.textContent).toBe(SAVE))
  })

  it('图标钮：图标留着占位，名称不变', async () => {
    await render(
      <IconButton label="刷新" tip={false} onClick={work}>
        <svg data-glyph />
      </IconButton>,
    )
    await expectOverlay((b) => {
      requireOne(b, '[data-glyph]')
      expect(b.getAttribute('aria-label')).toBe('刷新')
    })
  })

  it('给了 loadingLabel 的照旧：两份文案叠放，不走覆盖层', async () => {
    await render(
      <Button onClick={work} loadingLabel="正在保存">
        {SAVE}
      </Button>,
    )
    await act(async () => button().click())
    expect(queryAtMostOne(button(), '[data-busy-spinner]')).toBeNull()
    expect(button().textContent).toContain('正在保存')
    await act(async () => done())
  })
})
