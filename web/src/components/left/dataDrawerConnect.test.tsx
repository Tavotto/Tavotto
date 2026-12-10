/**
 * 左栏「数据」常驻：脚本入口进来、项目里还没有数据文件时，轨道上照样有「数据」；点开是空态（一句话 + 一个主按钮「连接数据文件夹」），
 * 点按钮走与主页「只有数据，还没有图」同一条选文件夹流程（`useProjectEntry`，按「整个文件夹」打开），连接后抽屉是正常的数据清单。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFilesAll } from '@/lib/api'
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
  fetchAiCapabilities: vi.fn(() => new Promise(() => {})),
}))
vi.mock('@/lib/desktop', async (orig) => ({
  ...(await orig<typeof import('@/lib/desktop')>()),
  isDesktop: () => true,
  pickDirectory: vi.fn(),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const files = vi.mocked(aiDataFilesAll)
const pick = vi.mocked(pickDirectory)

let root: Root
let host: HTMLDivElement
const q = (s: string) => host.querySelector<HTMLElement>(s)
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () =>
    root.render(
      <TooltipProvider>
        <LeftRail />
        {useUiStore.getState().leftTab === 'data' && <DataDrawer />}
      </TooltipProvider>,
    ),
  )
  await settle()
}

beforeEach(() => {
  files.mockReset()
  files.mockResolvedValue({ files: [], truncated: false }) // 脚本入口的项目：文件夹里没有数据文件
  pick.mockReset()
  useDataFigureStore.getState().clear()
  useTafFlagStore.setState({ enabled: true, settled: true })
  useUiStore.setState({ leftOpen: true, leftTab: 'data' })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('脚本入口的项目也有「数据」', () => {
  it('轨道上有「数据」，点开是空态：一句话 + 一个主按钮，没有清单', async () => {
    await mount()
    expect(q('[data-rail="data"]')).not.toBeNull()
    expect(q('[data-studio-no-files]')).not.toBeNull()
    expect(q('[data-studio-no-files] p')!.textContent).toBe('这个项目里还没有数据文件，连接数据文件夹后即可在此浏览、作图。')
    const buttons = host.querySelectorAll('[data-studio-no-files] button')
    expect(buttons.length).toBe(1)
    expect(buttons[0]!.textContent).toBe('连接数据文件夹')
    expect(q('[data-studio-data] ul[role=tree]')).toBeNull()
  })

  it('点「连接数据文件夹」：系统选择器选定后按「整个文件夹」打开项目，随后读数据清单、出正常的数据侧栏', async () => {
    const open = vi.fn(async () => {})
    useProjectStore.setState({ open } as never)
    pick.mockResolvedValue('/data/run1')
    await mount()
    files.mockResolvedValue({
      files: [{ path: 'growth.csv', size: 1, table: { status: 'ok', code: null, delimiter: 'comma', header_row: 1, columns: 3, rows: 144 } }],
      truncated: false,
    })
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    expect(open).toHaveBeenCalledWith('/data/run1', false, { entry: 'folder' })
    await settle()
    expect(q('[data-studio-no-files]')).toBeNull()
    expect(q('[data-studio-data] ul[role=tree]')).not.toBeNull()
    expect(host.textContent).toContain('growth.csv')
  })

  it('选择器取消：什么都不发生，空态还在', async () => {
    const open = vi.fn(async () => {})
    useProjectStore.setState({ open } as never)
    pick.mockResolvedValue(null)
    await mount()
    await act(async () => q('[data-studio-connect-folder]')!.click())
    await settle()
    expect(open).not.toHaveBeenCalled()
    expect(q('[data-studio-no-files]')).not.toBeNull()
  })

  it('开关关着：轨道上仍没有「数据」', async () => {
    useTafFlagStore.setState({ enabled: false, settled: true })
    useUiStore.setState({ leftOpen: true, leftTab: 'assets' })
    await mount()
    expect(q('[data-rail="data"]')).toBeNull()
  })
})
