/**
 * 浮动卡片的关闭钮只有 `ui/CardClose` 一份：放在与标题同一行的 `IconSlot` 里居中于首行，
 * 不再各写各的 `absolute right-2 top-2` / `-mt-*`。像素对齐在真浏览器里量，这里守结构。
 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'

import { CardClose } from './CardClose'
import { TooltipProvider } from './Tooltip'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const SOURCES = import.meta.glob('/src/components/**/*.tsx', { query: '?raw', import: 'default', eager: true }) as Record<
  string,
  string
>
const CARDS = [
  '/src/components/FeedbackCorner.tsx',
  '/src/components/RenderFailureCard.tsx',
  '/src/components/RFix.tsx',
  '/src/components/inspector/PageBoundsHint.tsx',
  '/src/components/NativeSessionCards.tsx',
]

describe('CardClose', () => {
  it('钮在首行图标槽里，有名字、点了回调', async () => {
    const onClose = vi.fn()
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    await act(async () =>
      root.render(
        <TooltipProvider>
          <CardClose onClick={onClose} data-x />
        </TooltipProvider>,
      ),
    )
    const button = host.querySelector<HTMLButtonElement>('[data-x]')!
    expect(button.parentElement!.hasAttribute('data-icon-slot')).toBe(true)
    expect(button.getAttribute('aria-label')).toBeTruthy()
    await act(async () => button.click())
    expect(onClose).toHaveBeenCalledTimes(1)
    await act(async () => root.unmount())
    host.remove()
  })

  it.each(CARDS)('%s 的关闭钮走 CardClose', (path) => {
    expect(SOURCES[path]).toContain('<CardClose')
    expect(SOURCES[path]).not.toMatch(/absolute right-2 top-2|-mr-1\.5 -mt-1/)
  })
})
