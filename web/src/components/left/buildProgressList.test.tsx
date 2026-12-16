/** 界面精简提案 4：首次构建的进度只在左栏「正在准备图」说一次；停止复用 stopBuildOf；轨道图标上有进度标记。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const engineStop = vi.fn()
vi.mock('@/lib/api', async (orig) => {
  const real = await orig<typeof import('@/lib/api')>()
  return { ...real, engineStop: (id: string) => engineStop(id) }
})

import { BuildProgressList } from './BuildProgressList'
import { LeftRail } from './LeftRail'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useRenderStore } from '@/store/renderStore'
import { emptyDocument, type PanelObject } from '@/types/document'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const panels = ['Fig1.pdf', 'Fig2.pdf', 'Fig3.pdf'].map((fileId, i) => ({
  id: `p${i}`, type: 'panel', fileId, name: `Fig${i + 1}_demo`, script: `f${i}.py`,
  x: 0, y: 0, w: 80, h: 60, nativeW: 80, nativeH: 60, overrides: [],
}) as unknown as PanelObject)

let host: HTMLDivElement
let root: Root
const q = (s: string) => host.querySelector<HTMLElement>(s)
const mount = (node: React.ReactNode) => act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))

beforeEach(() => {
  engineStop.mockReset()
  engineStop.mockResolvedValue({ stopped: true })
  useRenderStore.getState().clear()
  useDocumentStore.setState({ doc: { ...emptyDocument(), objects: panels }, past: [], future: [], txn: null })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('正在准备图', () => {
  it('没有首次构建：不渲染；热路径的普通重画也不算', async () => {
    await mount(<BuildProgressList />)
    expect(q('[data-build-progress]')).toBeNull()
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: false, cost: 'light' }))
    expect(q('[data-build-progress]')).toBeNull()
  })

  it('每张图一行（图名 + 停止），点停止只停那一张', async () => {
    await mount(<BuildProgressList />)
    act(() => {
      const s = useRenderStore.getState()
      s.noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' })
      s.noteBuilding('Fig2.pdf', { cold: false, cost: '', phase: 'preparing' })
    })
    expect(host.querySelectorAll('[data-build-row]')).toHaveLength(2)
    expect(q('[data-build-row="Fig1.pdf"]')!.textContent).toContain('Fig1_demo')
    act(() => q('[data-build-row="Fig1.pdf"] [data-build-stop]')!.click())
    expect(engineStop).toHaveBeenCalledWith('Fig1.pdf')
    expect(engineStop).toHaveBeenCalledTimes(1)
    expect(useRenderStore.getState().stopped['Fig1.pdf']).toBe(true)
    expect(host.querySelectorAll('[data-build-row]')).toHaveLength(1)
  })

  it('列表封顶、行与运行详情在自己的滚动区里（多张图同时准备时停止仍够得着，Codex #2966 P2）', async () => {
    await mount(<BuildProgressList />)
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' }))
    const section = q('[data-build-progress]')!
    expect(section.className).toMatch(/max-h-\[45%\]/)
    expect(section.className).toMatch(/min-h-0/)
    expect(section.className).not.toMatch(/shrink-0/)
    const scroll = q('[data-build-progress-scroll]')!
    expect(scroll.className).toMatch(/overflow-y-auto/)
    expect(scroll.querySelector('[data-build-row="Fig1.pdf"] [data-build-stop]')).not.toBeNull()
    expect(scroll.querySelector('[data-build-details]')).not.toBeNull()
  })

  it('「运行详情」默认收起，展开后才有阶段与用时', async () => {
    await mount(<BuildProgressList />)
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' }))
    expect(q('[data-build-detail]')).toBeNull()
    act(() => q('[data-build-details] button')!.click())
    expect(q('[data-build-detail="Fig1.pdf"]')!.textContent).toContain('已用时')
  })

  it('左轨「图内」图标上有进度标记，没有构建时没有', async () => {
    await mount(<LeftRail />)
    expect(q('[data-rail-building]')).toBeNull()
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' }))
    expect(q('[data-rail="elements"] [data-rail-building]')).not.toBeNull()
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', null))
    expect(q('[data-rail-building]')).toBeNull()
  })
})
