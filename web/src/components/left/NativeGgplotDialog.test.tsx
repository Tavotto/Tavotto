/**
 * 「用 R 运行」对话框：图形对象名留空时先找（只解析、不执行），按找到几张分四条路——
 * 1 张直接用；多张让用户选；0 张但脚本画过 / 存过图就取 last_plot()；都没有给「一张都没找到」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchGgplotRuntime: vi.fn(),
  findNativeGgplotObjects: vi.fn(),
  startNativeGgplot: vi.fn(),
  inviteNativeGgplot: vi.fn(),
  installNativeGgplotPackages: vi.fn(),
}))
import { ApiError, fetchGgplotRuntime, findNativeGgplotObjects, installNativeGgplotPackages, startNativeGgplot } from '@/lib/api'
import { NativeGgplotDialog } from '@/components/left/NativeGgplotDialog'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useAiFixStore } from '@/store/aiFixStore'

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
  vi.mocked(fetchGgplotRuntime).mockReset()
  vi.mocked(fetchGgplotRuntime).mockResolvedValue({ ok: true, rscript: null, library: null })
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
    expect(document.body.textContent).toContain('这个 R 还缺这些包：ggplot2、jsonlite')
    await act(async () => {
      button('安装这些包').click()
      for (let i = 0; i < 5; i++) await Promise.resolve()
    })
    expect(vi.mocked(installNativeGgplotPackages).mock.calls[0]![0]).toMatchObject({ packages: ['ggplot2', 'jsonlite'] })
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toMatchObject({ object: 'p' })
  })
})

describe('NativeGgplotDialog 缺包态与按钮', () => {
  const lack = () =>
    vi.mocked(findNativeGgplotObjects).mockImplementation(() =>
      Promise.reject(new ApiError('missing', 422, { code: 'r_packages_missing', params: { packages: 'ggplot2,jsonlite' } })),
    )
  beforeEach(() => { vi.mocked(installNativeGgplotPackages).mockReset() })

  it('页脚主按钮是 primary、次按钮是 secondary（不再是纯文字）', async () => {
    expect(button('运行并捕获').dataset.variant).toBe('primary')
    expect(button('取消').dataset.variant).toBe('secondary')
    finds([{ name: 'p1', line: 1 }, { name: 'p2', line: 2 }])
    await click('运行并捕获')
    expect(button('用这张图').dataset.variant).toBe('primary')
    expect(button('返回').dataset.variant).toBe('secondary')
    await click('返回')
    finds([], false)
    await click('运行并捕获')
    expect(button('返回填写').dataset.variant).toBe('primary')
  })

  it('缺包提示是普通 ink-2 一行，不是红色错误，也不再叫人去 R 里 install.packages()', async () => {
    lack()
    await click('运行并捕获')
    const hint = document.body.querySelector('[data-native-ggplot-missing] p') as HTMLElement
    expect(hint.textContent).toBe('这个 R 还缺这些包：ggplot2、jsonlite')
    expect(hint.className).toContain('text-ink-2')
    expect(document.body.querySelector('[role="alert"]')).toBeNull()
    expect(document.body.textContent).not.toContain('install.packages()')
    expect(button('安装这些包').dataset.variant).toBe('primary')
  })

  it('安装中：提示行还在，旁边是「正在安装 …」加点阵，按钮置灰', async () => {
    lack()
    await click('运行并捕获')
    vi.mocked(installNativeGgplotPackages).mockReturnValue(new Promise(() => {}))
    await act(async () => { button('安装这些包').click() })
    const box = document.body.querySelector('[data-native-ggplot-missing]') as HTMLElement
    expect(box.textContent).toContain('这个 R 还缺这些包')
    expect(box.querySelector('[data-native-ggplot-installing]')!.textContent).toContain('正在安装 ggplot2、jsonlite…')
    expect(box.querySelector('[role="progressbar"]')).not.toBeNull()
    expect(button('安装这些包').disabled).toBe(true)
  })

  it('安装失败：主按钮改「重试」，小字「复制安装命令」复制 install.packages(c(...))，原因按码说', async () => {
    lack()
    await click('运行并捕获')
    vi.mocked(installNativeGgplotPackages).mockImplementation(() =>
      Promise.reject(new ApiError('x', 502, { code: 'r_package_unavailable', params: { packages: 'jsonlite' } })),
    )
    await click('安装这些包')
    expect(button('安装这些包')).toBeUndefined()
    expect(button('重试').dataset.variant).toBe('primary')
    expect(document.body.querySelector('[role="alert"]')!.textContent).toContain('CRAN 上没有这些包：jsonlite，检查包名是否写对。')
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    await act(async () => { (document.body.querySelector('[data-native-ggplot-copy]') as HTMLElement).click() })
    expect(writeText).toHaveBeenCalledWith('install.packages(c("ggplot2", "jsonlite"))')
  })

  it('装好后收掉同一套 R 环境里缺这些包的已结束卡片（别的脚本的也一并）；另一个包库的留着', async () => {
    const failed = (id: string) => ({ session_id: id, sequence: 1, state: 'failed', owner: 'desktop', capture_source: 'ggplot2', target_display: 'other.R',
      script_error: { message: 'x', code: 'r_packages_missing', params: { packages: 'ggplot2,jsonlite' } } })
    useNativeSessionStore.setState({
      sessions: { a: failed('a'), elsewhere: failed('elsewhere') } as never,
      ggplotLaunches: {
        a: { script: 'other.R', object: 'p', frame_pt: [1, 1] },
        elsewhere: { script: 'other.R', object: 'p', frame_pt: [1, 1], library: '/other/lib' },
      },
    })
    lack()
    await click('运行并捕获')
    vi.mocked(installNativeGgplotPackages).mockResolvedValue({ installed: ['ggplot2', 'jsonlite'], failed: [] })
    vi.mocked(findNativeGgplotObjects).mockReset()
    vi.mocked(findNativeGgplotObjects).mockResolvedValue({ objects: [], printed: false })
    await click('安装这些包')
    expect(useNativeSessionStore.getState().sessions.a).toBeUndefined()
    expect(useNativeSessionStore.getState().sessions.elsewhere, '装进的是默认库，另一个包库照旧缺包').toBeDefined()
  })
})

describe('NativeGgplotDialog 起不来 R：对话框里的「让 AI 修复」（ADR 0221 修订 §十二-1，第 15 期）', () => {
  const request = vi.fn()
  const notFound = () =>
    vi.mocked(findNativeGgplotObjects).mockRejectedValue(
      new ApiError('Rscript cannot run', 400, { code: 'interpreter_not_executable', params: { interpreter: 'Rscript' } }),
    )
  beforeEach(() => {
    request.mockReset()
    useAiFixStore.setState({ entries: {}, rDialogResults: {}, request: request as never })
  })

  it('R 环境类失败：报错那一行末尾给「让 AI 修复」，点了按失败码起 R 修复，修复显示在对话框里', async () => {
    notFound()
    await click('运行并捕获')
    const link = document.body.querySelector('[data-native-ggplot-ai-fix]') as HTMLButtonElement
    expect(link.textContent).toBe('让 AI 修复')
    expect(link.closest('[role="alert"]')).not.toBeNull()
    request.mockImplementation(async (key: string, ref: unknown) => {
      useAiFixStore.setState((s) => ({ entries: { ...s.entries, [key]: { phase: 'running', ref } as never } }))
    })
    await act(async () => { link.click(); await Promise.resolve() })
    expect(request).toHaveBeenCalledWith('r-dialog:plot.R', {
      session_id: 'r:plot.R',
      script: 'plot.R',
      attemptId: null,
      r: { error: { code: 'interpreter_not_executable', message: 'Rscript cannot run', params: { interpreter: 'Rscript' } } },
    })
    expect(document.body.querySelector('[data-native-ggplot-fix] [data-ai-fix-phase="running"]')).not.toBeNull()
    expect(button('运行并捕获'), '修复这一屏不显示表单的按钮').toBeUndefined()
  })

  it('条目落下前（先探测本机 AI）仍停在修复这一屏、显示正在开始；落下后接着显示修复', async () => {
    notFound()
    await click('运行并捕获')
    let land: () => void = () => {}
    request.mockImplementation((key: string, ref: unknown) => new Promise<void>((r) => {
      land = () => {
        useAiFixStore.setState((s) => ({ entries: { ...s.entries, [key]: { phase: 'running', ref } as never } }))
        r()
      }
    }))
    await act(async () => { (document.body.querySelector('[data-native-ggplot-ai-fix]') as HTMLButtonElement).click(); await Promise.resolve() })
    expect(document.body.querySelector('[data-native-ggplot-fix] [data-ai-fix-phase="starting"]'), '没有条目也不弹回表单').not.toBeNull()
    expect(button('运行并捕获')).toBeUndefined()
    await act(async () => { land(); await Promise.resolve() })
    expect(document.body.querySelector('[data-native-ggplot-fix] [data-ai-fix-phase="running"]')).not.toBeNull()
  })

  it('请求回来却没落条目（被作废）：回到表单', async () => {
    notFound()
    await click('运行并捕获')
    request.mockImplementation(async () => {})
    await act(async () => { (document.body.querySelector('[data-native-ggplot-ai-fix]') as HTMLButtonElement).click(); await Promise.resolve() })
    await act(async () => { await Promise.resolve() })
    expect(button('运行并捕获')).toBeDefined()
  })

  it('关掉对话框时修复请求还在途：条目照样被收起（在途的请求回来不再落条目）', async () => {
    notFound()
    await click('运行并捕获')
    request.mockImplementation(() => new Promise<void>(() => {}))
    await act(async () => { (document.body.querySelector('[data-native-ggplot-ai-fix]') as HTMLButtonElement).click(); await Promise.resolve() })
    const clear = vi.fn()
    const realClear = useAiFixStore.getState().clear
    useAiFixStore.setState({ clear } as never)
    await act(async () => { root.unmount() })
    root = createRoot(host) // 交给 afterEach 再卸一次
    useAiFixStore.setState({ clear: realClear } as never)
    expect(clear).toHaveBeenCalledWith('r-dialog:plot.R')
  })

  it('脚本自己的问题不给「让 AI 修复」', async () => {
    vi.mocked(findNativeGgplotObjects).mockRejectedValue(new ApiError('parse error', 400, { code: 'r_script_parse_failed' }))
    await click('运行并捕获')
    expect(document.body.querySelector('[role="alert"]')).not.toBeNull()
    expect(document.body.querySelector('[data-native-ggplot-ai-fix]')).toBeNull()
  })

  it('修好了：AI 记住的 Rscript / 包库写回表单，回到表单并按新值接着运行', async () => {
    notFound()
    await click('运行并捕获')
    request.mockImplementation(async (key: string, ref: unknown) => {
      useAiFixStore.setState((s) => ({ entries: { ...s.entries, [key]: { phase: 'running', ref } as never } }))
    })
    await act(async () => { (document.body.querySelector('[data-native-ggplot-ai-fix]') as HTMLButtonElement).click() })
    finds([{ name: 'p', line: 3 }])
    await act(async () => {
      useAiFixStore.setState({
        entries: {},
        rDialogResults: { 'r-dialog:plot.R': { fixed: true, runtime: { rscript: '/opt/R/bin/Rscript', library: null } } },
      })
      await Promise.resolve()
    })
    await act(async () => { await Promise.resolve() })
    expect(findNativeGgplotObjects).toHaveBeenLastCalledWith({ script: 'plot.R', rscript: '/opt/R/bin/Rscript' })
    expect(vi.mocked(startNativeGgplot).mock.calls.at(-1)![0]).toMatchObject({ object: 'p', rscript: '/opt/R/bin/Rscript' })
    expect(useAiFixStore.getState().rDialogResults, '结果被对话框取走').toEqual({})
  })
})

describe('默认图幅跟规范的单栏宽走', () => {
  const mm = (pt: number) => Math.round((pt * 25.4) / 72 * 10) / 10

  it('没手填时按规范单栏宽、3:2 抓图，不再是 R 的 152.4 × 101.6', async () => {
    finds([{ name: 'p', line: 3 }])
    await click('运行并捕获')
    const [w, h] = vi.mocked(startNativeGgplot).mock.calls[0]![0].frame_pt
    expect(mm(w)).toBe(80)
    expect(mm(h)).toBe(53.3)
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0].frame_auto, '脚本实际存过图就按实际的').toBe(true)
  })

  it('手填的宽高照旧优先', async () => {
    const inputs = document.body.querySelectorAll('input[inputmode="decimal"]')
    const set = (el: Element, v: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(el, v)
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    await act(async () => { set(inputs[0]!, '120'); set(inputs[1]!, '70') })
    finds([{ name: 'p', line: 3 }])
    await click('运行并捕获')
    const [w, h] = vi.mocked(startNativeGgplot).mock.calls[0]![0].frame_pt
    expect([mm(w), mm(h)]).toEqual([120, 70])
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0].frame_auto, '手填的不许被脚本盖掉').toBeUndefined()
  })
})

describe('脚本写过尺寸就按脚本的画', () => {
  const mm = (pt: number) => Math.round((pt * 25.4) / 72 * 10) / 10
  type Sizes = { size_mm: [number, number] | null; objects: Record<string, [number, number]> }
  const reopen = async (sizes: Sizes | Promise<Sizes>) => {
    vi.mocked(fetchGgplotRuntime).mockImplementation(async () => ({ ok: true, rscript: null, library: null, sizes: await sizes }))
    await act(async () => {
      root.render(<TooltipProvider><NativeGgplotDialog key="again" script="plot.R" onClose={onClose} /></TooltipProvider>)
    })
    await act(async () => { await new Promise((done) => setTimeout(done, 0)) })
  }
  const fields = () =>
    Array.from(document.body.querySelectorAll<HTMLInputElement>('input[inputmode="decimal"]')).map((el) => el.value)
  const settle = () => act(async () => { await new Promise((done) => setTimeout(done, 0)) })
  const sent = () => vi.mocked(startNativeGgplot).mock.calls.at(-1)![0].frame_pt.map(mm)

  it('ggsave 写了 12.2 × 6.5 英寸：框里预填 309.9 × 165.1，运行也按它', async () => {
    await reopen({ size_mm: [309.9, 165.1], objects: { p: [309.9, 165.1] } })
    expect(fields()).toEqual(['309.9', '165.1'])
    finds([{ name: 'p', line: 3 }])
    await click('运行并捕获')
    await settle()
    expect(sent()).toEqual([309.9, 165.1])
  })

  it('几张图各有尺寸：选中哪张按哪张的', async () => {
    await reopen({ size_mm: null, objects: { p1: [100, 60], p2: [200, 90] } })
    expect(fields()).toEqual(['80', '53.3'])
    finds([{ name: 'p2', line: 9 }])
    await click('运行并捕获')
    await settle()
    expect(sent()).toEqual([200, 90])
  })

  it('尺寸还没读回来就点了运行：等读完再按它画', async () => {
    let answer!: (sizes: Sizes) => void
    await reopen(new Promise<Sizes>((done) => { answer = done }))
    finds([{ name: 'p', line: 3 }])
    await click('运行并捕获')
    await settle()
    expect(startNativeGgplot).not.toHaveBeenCalled()
    answer({ size_mm: [120, 90], objects: {} })
    await settle()
    expect(sent()).toEqual([120, 90])
  })
})
