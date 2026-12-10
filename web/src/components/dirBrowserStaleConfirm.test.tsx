/**
 * DirBrowser 的「确认」选的一定是地址栏里写的那个目录：请求在飞时不可点、乱序响应作废、
 * 改了路径没按回车就点确认时先走过去再选（合并组 run 48504289040 的 export-location 红出来的竞态）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DirBrowser } from '@/components/DirBrowser'
import { initI18n } from '@/i18n'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
/** 每个在飞请求由用例决定何时、以什么结果落地 */
let flying: { path: string; land: () => Promise<void>; fail: () => Promise<void> }[]
const onPick = vi.fn()

beforeEach(async () => {
  initI18n('zh-CN')
  flying = []
  onPick.mockReset()
  globalThis.fetch = vi.fn((url: RequestInfo | URL) => {
    const path = new URL(String(url), 'http://x').searchParams.get('path') ?? ''
    return new Promise<Response>((resolve) => {
      const settle = (status: number, body: unknown) =>
        act(async () => resolve(new Response(JSON.stringify(body), { status })))
      flying.push({
        path,
        land: () => settle(200, { path, parent: '/p', dirs: [], roots: [], shortcuts: [], is_roots: false }),
        fail: () => settle(404, { error: 'nope' }),
      })
    })
  }) as unknown as typeof fetch
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<DirBrowser mode="open" initialPath="/old" onClose={() => {}} onPick={onPick} />))
  await flying[0].land()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

/** 唯一的控件：恰好一个才交出来（L-078） */
const only = <T extends HTMLElement>(selector: string) => {
  const found = [...document.querySelectorAll<T>(selector)]
  expect(found, selector).toHaveLength(1)
  return found[0]
}
const confirm = () => only<HTMLButtonElement>('[data-dir-browser-confirm]')
const input = () => only<HTMLInputElement>('[data-dir-browser-path]')
const type = (v: string) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input(), v)
    input().dispatchEvent(new Event('input', { bubbles: true }))
  })
const enter = () =>
  act(async () => {
    input().form!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
const click = () => act(async () => confirm().click())

describe('DirBrowser 的确认不会选走旧目录', () => {
  it('回车之后列表没回来：确认不可点；回来之后选的是新目录', async () => {
    expect(confirm().disabled).toBe(false)
    await type('/new')
    await enter()
    expect(confirm().disabled).toBe(true)
    await click()
    expect(onPick).not.toHaveBeenCalled()
    await flying[1].land()
    expect(confirm().disabled).toBe(false)
    await click()
    expect(onPick).toHaveBeenCalledExactlyOnceWith('/new', false)
  })

  it('改了路径没按回车就点确认：先走过去，到了才选', async () => {
    await type('/new')
    await click()
    expect(onPick).not.toHaveBeenCalled()
    expect(flying[1].path).toBe('/new')
    await flying[1].land()
    expect(onPick).toHaveBeenCalledExactlyOnceWith('/new', false)
  })

  it('改的路径走不到：不选旧目录，留在框里报错', async () => {
    await type('/nowhere')
    await click()
    await flying[1].fail()
    expect(onPick).not.toHaveBeenCalled()
    expect(input().value).toBe('/nowhere')
    expect(confirm().disabled).toBe(false)
  })

  it('响应乱序：先发的那条后回来，不覆盖后去的目录', async () => {
    await type('/first')
    await enter()
    await type('/second')
    await enter()
    await flying[2].land()
    await flying[1].land()
    await click()
    expect(onPick).toHaveBeenCalledExactlyOnceWith('/second', false)
  })

  it('点了确认、列表没回来就关掉框：之后回来也不选', async () => {
    await type('/new')
    await click()
    await act(async () => root.render(null))
    await flying[1].land()
    expect(onPick).not.toHaveBeenCalled()
  })
})
