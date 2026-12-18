import { afterEach, expect, it, vi } from 'vitest'
import * as desktop from './desktop'
import { openAfterFetch } from './openAfterFetch'

const URL_ = 'https://checkout.stripe.com/c/pay/x'
const fakeTab = () => ({ opener: {} as unknown, closed: false, close: vi.fn(), location: { replace: vi.fn() } })

afterEach(() => vi.restoreAllMocks())

it('浏览器：点击的同步段里就占住标签，拿到地址再导航', async () => {
  const tab = fakeTab()
  const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window)
  let give!: (u: string) => void
  const done = openAfterFetch(() => new Promise((r) => (give = r)))
  expect(open).toHaveBeenCalledTimes(1)
  expect(tab.opener).toBeNull()
  give(URL_)
  await done
  expect(tab.location.replace).toHaveBeenCalledWith(URL_)
  expect(open).toHaveBeenCalledTimes(1)
})

it('取地址失败：关掉空白标签，错误照旧往外抛', async () => {
  const tab = fakeTab()
  vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window)
  await expect(openAfterFetch(() => Promise.reject(new Error('offline')))).rejects.toThrow('offline')
  expect(tab.close).toHaveBeenCalled()
})

it('桌面壳：不开空白页，拿到地址后直接打开', async () => {
  vi.spyOn(desktop, 'hasDesktopShell').mockReturnValue(true)
  const open = vi.spyOn(window, 'open').mockReturnValue(null)
  await openAfterFetch(() => Promise.resolve(URL_))
  expect(open.mock.calls).toEqual([[URL_, '_blank', 'noopener,noreferrer']])
})
