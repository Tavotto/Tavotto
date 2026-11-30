/**
 * 「用 R 运行」对话框：图形对象名留空时先找（只解析、不执行），按找到几张分四条路——
 * 1 张直接用；多张让用户选；0 张但脚本画过 / 存过图就取 last_plot()；都没有给「一张都没找到」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  findNativeGgplotObjects: vi.fn(),
  startNativeGgplot: vi.fn(),
  inviteNativeGgplot: vi.fn(),
  installNativeGgplotPackages: vi.fn(),
}))
import { ApiError, findNativeGgplotObjects, installNativeGgplotPackages, startNativeGgplot } from '@/lib/api'
import { NativeGgplotDialog } from '@/components/left/NativeGgplotDialog'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useNativeSessionStore } from '@/store/nativeSessionStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
const onClose = vi.fn()

const session = { session_id: 'native-new', sequence: 1, state: 'running_script', owner: 'desktop', capture_source: 'ggplot2' }

beforeEach(() => {
  vi.mocked(findNativeGgplotObjects).mockReset()
  vi.mocked(startNativeGgplot).mockReset()
  vi.mocked(startNativeGgplot).mockResolvedValue({ session } as never)
  onClose.mockReset()
  useNativeSessionStore.getState().clear()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  act(() => root.render(<TooltipProvider><NativeGgplotDialog script="plot.R" onClose={onClose} /></TooltipProvider>))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

const button = (text: string) =>
  Array.from(document.body.querySelectorAll('button')).find((b) => b.textContent?.trim() === text) as HTMLButtonElement
const click = async (text: string) => {
  await act(async () => {
    button(text).click()
    await Promise.resolve()
  })
}
const finds = (objects: { name: string; line: number }[], printed = false) =>
  vi.mocked(findNativeGgplotObjects).mockResolvedValue({ objects, printed })

describe('NativeGgplotDialog 图形对象名留空自动找', () => {
  it('对象名框的占位字是「留空自动找」，留空也能点运行', () => {
    const input = document.body.querySelector('input[aria-label="图形对象名"]') as HTMLInputElement
    expect(input.placeholder).toBe('留空自动找')
    expect(button('运行并捕获').disabled).toBe(false)
  })

  it('只找到 1 个：直接用它运行，不再问', async () => {
    finds([{ name: 'p', line: 3 }])
    await click('运行并捕获')
    expect(findNativeGgplotObjects).toHaveBeenCalledWith({ script: 'plot.R' })
    expect(startNativeGgplot).toHaveBeenCalledTimes(1)
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toMatchObject({ script: 'plot.R', object: 'p' })
    expect(onClose).toHaveBeenCalled()
  })

  it('找到多个：切到单选列表（名字 + 行号），选中后「用这张图」才运行', async () => {
    finds([{ name: 'p1', line: 12 }, { name: 'p2', line: 21 }, { name: 'q', line: 30 }])
    await click('运行并捕获')
    expect(startNativeGgplot).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('脚本里有 3 张图，用哪一张？')
    expect(document.body.textContent).toContain('第 21 行')
    const second = document.body.querySelector('[data-native-ggplot-candidate="p2"] input') as HTMLInputElement
    await act(async () => second.click())
    await click('用这张图')
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toMatchObject({ object: 'p2' })
    expect(onClose).toHaveBeenCalled()
  })

  it('一个变量都没有、但脚本画过图：用 last_plot() 运行', async () => {
    finds([], true)
    await click('运行并捕获')
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toMatchObject({ object: 'last_plot()' })
  })

  it('一张都没找到：不运行，给「一张都没找到」，「返回填写」回到表单并聚焦对象名', async () => {
    finds([], false)
    await click('运行并捕获')
    expect(startNativeGgplot).not.toHaveBeenCalled()
    expect(document.body.querySelector('[data-native-ggplot-none]')?.textContent).toContain('脚本里没找到 ggplot 图')
    await click('返回填写')
    await act(async () => { await new Promise((r) => setTimeout(r, 5)) })
    const input = document.body.querySelector('input[aria-label="图形对象名"]') as HTMLInputElement
    expect(document.activeElement).toBe(input)
  })

  it('写了对象名就不找，原样运行', async () => {
    const input = document.body.querySelector('input[aria-label="图形对象名"]') as HTMLInputElement
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'fig')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await click('运行并捕获')
    expect(findNativeGgplotObjects).not.toHaveBeenCalled()
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toMatchObject({ object: 'fig' })
  })

  it('启动参数被 store 记住（缺包装好后用同一组重新运行）', async () => {
    finds([{ name: 'p', line: 1 }])
    await click('运行并捕获')
    expect(useNativeSessionStore.getState().ggplotLaunches['native-new']).toMatchObject({ script: 'plot.R', object: 'p' })
  })
})

describe('NativeGgplotDialog 找图这一步就缺包', () => {
  it('给「安装这些包」，装好后接着找图并运行', async () => {
    vi.mocked(installNativeGgplotPackages).mockReset()
    vi.mocked(installNativeGgplotPackages).mockResolvedValue({ installed: ['ggplot2', 'jsonlite'], failed: [] } as never)
    vi.mocked(findNativeGgplotObjects)
      .mockRejectedValueOnce(new ApiError('missing', 422, { code: 'r_packages_missing', params: { packages: 'ggplot2, jsonlite' } }))
      .mockResolvedValueOnce({ objects: [{ name: 'p', line: 2 }], printed: false })
    await click('运行并捕获')
    expect(button('安装这些包')).toBeTruthy()
    expect(document.body.textContent).toContain('ggplot2, jsonlite')
    await act(async () => {
      button('安装这些包').click()
      for (let i = 0; i < 5; i++) await Promise.resolve()
    })
    expect(vi.mocked(installNativeGgplotPackages).mock.calls[0]![0]).toMatchObject({ packages: ['ggplot2', 'jsonlite'] })
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toMatchObject({ object: 'p' })
  })
})
