/**
 * `Button` 的 `disabledReason`（「不许无声失败」的共享载体）：置灰时落成原生 `title` + `aria-description`，
 * 可点 / 忙碌转圈时不带；`IconButton` 经 `...props` 同样生效。静态门禁见 `../../disabledReasons.test.ts`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { Button, IconButton } from './Button'
import { TooltipProvider } from './Tooltip'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

const render = async (node: React.ReactNode) => {
  await act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))
}
const T = 'merge'
const btn = () => host.querySelector('button')!

describe('Button.disabledReason', () => {
  it('置灰时：title 与 aria-description 都是那句原因', async () => {
    await render(<Button disabled disabledReason="至少选两项">{T}</Button>)
    expect(btn().getAttribute('title')).toBe('至少选两项')
    expect(btn().getAttribute('aria-description')).toBe('至少选两项')
  })
  it('可点时不带（不在可用的按钮上挂一句过时的原因）', async () => {
    await render(<Button disabledReason="至少选两项">{T}</Button>)
    expect(btn().hasAttribute('title')).toBe(false)
    expect(btn().hasAttribute('aria-description')).toBe(false)
  })
  it('忙碌转圈时不带（转圈自己就是原因）', async () => {
    await render(<Button loading disabled disabledReason="至少选两项">{T}</Button>)
    expect(btn().hasAttribute('title')).toBe(false)
  })
  it('IconButton 经 props 透传', async () => {
    await render(<IconButton label="合并" disabled disabledReason="至少选两项"><span /></IconButton>)
    expect(btn().getAttribute('title')).toBe('至少选两项')
    expect(btn().getAttribute('aria-label')).toBe('合并')
  })
})
