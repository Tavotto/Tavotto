/**
 * 左栏「数据」常驻 + 关联外部数据文件夹（ADR 0178 修订 2026-12-10）：
 * 脚本入口进来、项目里没有数据文件时，轨道上照样有「数据」；点开是空态（一句话 + 一个主按钮「连接数据文件夹」）；
 * 点按钮走与主页数据入口同一条选文件夹流程，但**留在当前项目**（不开项目）、只把文件夹关联上，随后列出里面的数据；
 * 关联后标题行的「⋯」可更换 / 断开；关联的文件夹找不到时给「重新连接」，不拦着项目自己的数据。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFilesAll, aiDataLinkDelete, aiDataLinkSet, type DataLinkStatus } from '@/lib/api'
import { pickDirectory } from '@/lib/desktop'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useProjectStore } from '@/store/projectStore'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { useUiStore } from '@/store/uiStore'
import { DataDrawer } from '../datastudio/DataDrawer'
import { LeftRail } from './LeftRail'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataLinkSet: vi.fn(),
  aiDataLinkDelete: vi.fn(),
  fetchAiCapabilities: vi.fn(() => new Promise(() => {})),
}))
vi.mock('@/lib/desktop', async (orig) => ({
  ...(await orig<typeof import('@/lib/desktop')>()),
  isDesktop: () => true,
  pickDirectory: vi.fn(),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const files = vi.mocked(aiDataFilesAll)
const setLink = vi.mocked(aiDataLinkSet)
const delLink = vi.mocked(aiDataLinkDelete)
const pick = vi.mocked(pickDirectory)

const NONE: DataLinkStatus = { linked: false, valid: false, name: null, path: null }
const OK: DataLinkStatus = { linked: true, valid: true, name: 'run1', path: '/data/run1' }
const GONE: DataLinkStatus = { linked: true, valid: false, name: 'run1', path: '/data/run1' }
const tbl = { status: 'ok' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 3, rows: 144 }
const ext = { path: '@data/growth.csv', size: 1, table: tbl }
const own = { path: 'mine.csv', size: 1, table: tbl }

let root: Root
let host: HTMLDivElement
const q = (s: string) => document.querySelector<HTMLElement>(s)
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () =>
    root.render(
      <TooltipProvider>
        <LeftRail />
        <DataDrawer />
      </TooltipProvider>,
    ),
  )
  await settle()
  await settle()
}
const openMenu = async () => {
  await act(async () => {
    q('[data-studio-link-menu]')!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, pointerType: 'mouse' }))
  })
}

beforeEach(() => {
  files.mockReset()
  setLink.mockReset()
  delLink.mockReset()
  pick.mockReset()
  files.mockResolvedValue({ files: [], truncated: false, link: NONE }) // 脚本入口的项目：文件夹里没有数据文件
  useDataFigureStore.getState().clear()
  useTafFlagStore.setState({ enabled: true, settled: true })
  useUiStore.setState({ leftOpen: true, leftTab: 'data' })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

describe('脚本入口的项目也有「数据」', () => {
  it('轨道上有「数据」，点开是空态：一句话 + 一个主按钮 + 图库链接，没有清单、没有菜单', async () => {
    await mount()
    expect(q('[data-rail="data"]')).not.toBeNull()
    expect(q('[data-studio-no-files] [data-empty-state] p')!.textContent).toBe('项目里还没有数据文件')
    const buttons = document.querySelectorAll('[data-studio-no-files] button')
    expect([...buttons].map((b) => b.textContent)).toEqual(['连接数据文件夹', '浏览图库'])
    expect(q('[data-studio-data] ul[role=tree]')).toBeNull()
    expect(q('[data-studio-link-menu]')).toBeNull()
  })

  it('点「连接数据文件夹」：选定后只做关联（不开项目、不换项目），随后列出里面的数据，文件夹名是关联文件夹的真名', async () => {
    const open = vi.fn(async () => {})
    useProjectStore.setState({ open } as never)
    pick.mockResolvedValue('/data/run1')
    setLink.mockResolvedValue(OK)
    await mount()
    files.mockResolvedValue({ files: [ext], truncated: false, link: OK })
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    await settle()
    expect(setLink.mock.calls.map((c) => c[0])).toEqual(['/data/run1'])
    expect(open).not.toHaveBeenCalled() // 留在当前项目
    expect(q('[data-studio-no-files]')).toBeNull()
    expect(q('[data-studio-data] ul[role=tree]')).not.toBeNull()
    expect(document.body.textContent).toContain('run1')
    expect(document.body.textContent).toContain('growth.csv')
    expect(document.body.textContent).not.toContain('@data')
  })

  it('选文件夹的对话框标题是「选择数据文件夹」，不是项目文件夹的标题（#2859）', async () => {
    pick.mockResolvedValue(null)
    await mount()
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    expect(pick).toHaveBeenCalledWith('选择数据文件夹')
  })

  it('选的是项目自己的目录：后端不再报错、清单里直接出现项目里的数据文件（#2859）', async () => {
    pick.mockResolvedValue('/proj')
    setLink.mockResolvedValue(NONE)
    await mount()
    files.mockResolvedValue({ files: [own], truncated: false, link: NONE })
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    await settle()
    expect(setLink.mock.calls.map((c) => c[0])).toEqual(['/proj'])
    expect(q('[data-studio-no-files]')).toBeNull()
    expect(document.body.textContent).toContain('mine.csv')
  })

  it('用户在外面把文件放进项目文件夹：回到窗口时清单自己更新，不用换文件夹（#2859）', async () => {
    await mount()
    expect(q('[data-studio-no-files]')).not.toBeNull()
    files.mockResolvedValue({ files: [own], truncated: false, link: NONE })
    await act(async () => {
      window.dispatchEvent(new Event('focus'))
    })
    await settle()
    await settle()
    expect(q('[data-studio-no-files]')).toBeNull()
    expect(document.body.textContent).toContain('mine.csv')
  })

  it('清单还是空的时每几秒自己读一次：同屏摆着两个窗口也能等到新文件；有文件之后不再轮询', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      await mount()
      const before = files.mock.calls.length
      files.mockResolvedValue({ files: [own], truncated: false, link: NONE })
      await act(async () => {
        vi.advanceTimersByTime(5100)
      })
      await settle()
      await settle()
      expect(files.mock.calls.length).toBeGreaterThan(before)
      expect(document.body.textContent).toContain('mine.csv')
      const after = files.mock.calls.length
      await act(async () => {
        vi.advanceTimersByTime(20000)
      })
      expect(files.mock.calls.length).toBe(after)
    } finally {
      vi.useRealTimers()
    }
  })

  it('进入数据流程时清单还在读、抽屉这时才挂上：不触发尾随重读，单表项目照样自动选中（#2859）', async () => {
    let release!: (v: Awaited<ReturnType<typeof aiDataFilesAll>>) => void
    files.mockImplementation(() => new Promise((r) => (release = r)))
    useDataFigureStore.getState().enter()
    await mount() // 抽屉在读取进行中挂上
    expect(files).toHaveBeenCalledTimes(1)
    await act(async () => release({ files: [own], truncated: false, link: NONE }))
    await settle()
    await settle()
    expect(files).toHaveBeenCalledTimes(1)
    expect(useDataFigureStore.getState().selected?.path).toBe('mine.csv')
  })

  it('选择器取消：什么都不发生，空态还在', async () => {
    pick.mockResolvedValue(null)
    await mount()
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    expect(setLink).not.toHaveBeenCalled()
    expect(q('[data-studio-no-files]')).not.toBeNull()
  })

  it('关联被拒（在项目里 / 包住项目）：原因说出口，空态不变', async () => {
    const { ApiError } = await import('@/lib/api')
    pick.mockResolvedValue('/proj/inner')
    setLink.mockRejectedValue(new ApiError('data_link_overlaps_project', 400, { error: 'data_link_overlaps_project', code: 'data_link_overlaps_project' }))
    await mount()
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    expect(JSON.stringify(useUiStore.getState().status)).toContain('backend.data_link_overlaps_project')
    expect(q('[data-studio-no-files]')).not.toBeNull()
  })

  it('开关关着：轨道上仍没有「数据」', async () => {
    document.body.innerHTML = ''
    useTafFlagStore.setState({ enabled: false, settled: true })
    useUiStore.setState({ leftOpen: true, leftTab: 'assets' })
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => root.render(<TooltipProvider><LeftRail /></TooltipProvider>))
    expect(q('[data-rail="data"]')).toBeNull()
  })
})

describe('更换、断开、失效', () => {
  it('更换：菜单里「更换数据文件夹」→ 选新的 → 关联换成它，清单重读', async () => {
    files.mockResolvedValue({ files: [ext], truncated: false, link: OK })
    pick.mockResolvedValue('/data/run2')
    setLink.mockResolvedValue({ ...OK, name: 'run2', path: '/data/run2' })
    await mount()
    expect(q('[data-studio-link-menu]')).not.toBeNull()
    await openMenu()
    expect(q('[data-studio-link-change]')!.textContent).toBe('更换数据文件夹')
    files.mockResolvedValue({ files: [{ ...ext, path: '@data/dose.csv' }], truncated: false, link: { ...OK, name: 'run2' } })
    await act(async () => q('[data-studio-link-change]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    await settle()
    await settle()
    expect(setLink.mock.calls.map((c) => c[0])).toEqual(['/data/run2'])
    expect(document.body.textContent).toContain('run2')
    expect(document.body.textContent).toContain('dose.csv')
  })

  it('断开：菜单里「断开数据文件夹」→ 删记录，回到空态（项目自己的数据不受影响）', async () => {
    files.mockResolvedValue({ files: [ext], truncated: false, link: OK })
    delLink.mockResolvedValue(NONE)
    await mount()
    await openMenu()
    expect(q('[data-studio-link-disconnect]')!.textContent).toBe('断开数据文件夹')
    files.mockResolvedValue({ files: [], truncated: false, link: NONE })
    await act(async () => q('[data-studio-link-disconnect]')!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    await settle()
    await settle()
    expect(delLink).toHaveBeenCalledTimes(1)
    expect(q('[data-studio-no-files]')).not.toBeNull()
    expect(q('[data-studio-link-menu]')).toBeNull()
  })

  it('关联的文件夹里没有数据文件：一句话 + 「更换数据文件夹」', async () => {
    files.mockResolvedValue({ files: [], truncated: false, link: OK })
    await mount()
    expect(q('[data-studio-no-files] [data-empty-state] p')!.textContent).toBe('这个文件夹里没有数据文件')
    expect(q('[data-studio-connect-folder]')!.textContent).toBe('更换数据文件夹')
    expect(q('[data-studio-link-menu]')).not.toBeNull()
  })

  it('失效（文件夹找不到）、项目里也没有数据：一句话 + 「重新连接」，菜单里仍可断开', async () => {
    files.mockResolvedValue({ files: [], truncated: false, link: GONE })
    pick.mockResolvedValue('/data/run1b')
    setLink.mockResolvedValue({ ...OK, path: '/data/run1b' })
    await mount()
    expect(q('[data-studio-link-invalid] [data-empty-state] p')!.textContent).toBe('找不到已连接的数据文件夹')
    expect(q('[data-studio-reconnect-folder]')!.textContent).toBe('重新连接')
    expect(q('[data-studio-link-menu]')).not.toBeNull()
    await act(async () => q('[data-studio-reconnect-folder]')!.click())
    await settle()
    expect(setLink.mock.calls.map((c) => c[0])).toEqual(['/data/run1b'])
  })

  it('失效但项目自己有数据：提示在清单上面，项目自己的数据照常列出', async () => {
    files.mockResolvedValue({ files: [own], truncated: false, link: GONE })
    await mount()
    expect(q('[data-studio-link-invalid]')).not.toBeNull()
    expect(document.body.textContent).toContain('mine.csv')
  })
})
