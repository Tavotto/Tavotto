/**
 * 数据优先的起步（新手夜跑 12-14 至 12-21，m1）：项目里有数据文件、画布上还没有图时，左栏先停在「数据」，
 * 画布中央说的也是数据（一句话指向左边的文件），不再陈列文件夹里由脚本生成的图；用户自己回到「素材」就照旧。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CanvasStage } from '@/canvas/CanvasStage'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { t } from '@/i18n'
import type { PanelInfo } from '@/lib/api'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useProjectScanStore } from '@/store/projectScanStore'
import { useProjectStore } from '@/store/projectStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

/** jsdom 没有 ResizeObserver；CanvasStage 的视口上报靠它 */
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver

vi.mock('@/components/datastudio/useHasDataFiles', () => ({ useHasDataFiles: () => hasData, useHasOpenableData: () => hasData }))
let hasData = true

const sg = (key: string, v?: Record<string, unknown>) => t(`stage.${key}`, { ns: 'workspace', ...v })

const asset = (id: string): PanelInfo => ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1 })

let root: Root
/** 「每个项目只帮切一次」的记录在模块级：每条用例用自己的项目 id，互不沾染 */
let seq = 0
async function mount(node: React.ReactNode) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  root = createRoot(el)
  await act(async () => {
    root.render(<TooltipProvider>{node}</TooltipProvider>)
  })
}

beforeEach(async () => {
  document.body.innerHTML = ''
  hasData = true
  useAssetStore.setState({ panels: [asset('a.pdf'), asset('b.pdf')], byId: {}, loaded: true })
  useProjectScanStore.setState({ scan: { scan_id: 's', state: 'complete', targets: [] } as never, error: null })
  useProjectStore.setState({ project: { open: true, id: `p-data-first-${++seq}`, figures_dir: '/figs' } })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_data_first')
  useSelectionStore.getState().clear()
  useUiStore.setState({ leftTab: 'assets', leftOpen: true, tool: 'select', cropTargetId: null })
})

afterEach(async () => {
  await act(async () => root?.unmount())
})

describe('有数据文件、画布上还没有图', () => {
  it('左栏先停在「数据」；画布中央一句话指向数据文件，不陈列文件夹里的图', async () => {
    await mount(<CanvasStage />)
    expect(useUiStore.getState().leftTab).toBe('data')
    expect(document.querySelector('[data-canvas-empty-data]')).not.toBeNull()
    expect(document.querySelector('[data-empty-pick]')).toBeNull()
    expect(document.body.textContent).toContain(sg('emptyDataTitle'))
  })

  it('「查看此文件夹中的 N 张图」回到素材，画布换回陈列选图卡', async () => {
    await mount(<CanvasStage />)
    const link = [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === sg('emptyDataFigures', { count: 2 }))
    expect(link).toBeTruthy()
    // 链接自己说清去哪里（数据页只列数据文件，新手找不到脚本）
    expect(link!.textContent).toContain('「素材」')
    await act(async () => link!.click())
    expect(useUiStore.getState().leftTab).toBe('assets')
    expect(document.querySelector('[data-empty-pick]')).not.toBeNull()
    expect(document.querySelector('[data-canvas-empty-data]')).toBeNull()
  })

  it('只替用户切一次：他自己回到「素材」之后不再被拉回去', async () => {
    await mount(<CanvasStage />)
    await act(async () => useUiStore.setState({ leftTab: 'assets' }))
    expect(useUiStore.getState().leftTab).toBe('assets')
  })

  it('已经在别的页签（例如问题页）就不动；左栏关着也不替他打开', async () => {
    useUiStore.setState({ leftTab: 'problems' })
    await mount(<CanvasStage />)
    expect(useUiStore.getState().leftTab).toBe('problems')
    await act(async () => root.unmount())
    document.body.innerHTML = ''
    useProjectStore.setState({ project: { open: true, id: 'p2', figures_dir: '/figs' } })
    useUiStore.setState({ leftTab: 'assets', leftOpen: false })
    await mount(<CanvasStage />)
    expect(useUiStore.getState().leftTab).toBe('assets')
  })

  it('没有数据文件：照旧停在素材、陈列选图卡', async () => {
    hasData = false
    await mount(<CanvasStage />)
    expect(useUiStore.getState().leftTab).toBe('assets')
    expect(document.querySelector('[data-empty-pick]')).not.toBeNull()
  })

  it('教程项目不动', async () => {
    useProjectStore.setState({ project: { open: true, id: 'p3', figures_dir: '/figs', tutorial: true } })
    await mount(<CanvasStage />)
    expect(useUiStore.getState().leftTab).toBe('assets')
  })
})
