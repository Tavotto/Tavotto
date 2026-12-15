/**
 * 首次构建（冷启动 / 准备环境）图面上不压角标，进度与「停止」在左栏「正在准备图表」（`BuildProgressList`，界面精简提案 4）；
 * 停止（`stopBuildOf`）→ 后端收到停止、图面角标变成「已停止 · 重新运行」；点「重新运行」→ 回到可渲染。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const engineStop = vi.fn()
vi.mock('@/lib/api', async (orig) => {
  const real = await orig<typeof import('@/lib/api')>()
  return {
    ...real,
    fetchRuntimeStatus: vi.fn(),
    fetchRuntimeAssets: vi.fn(),
    engineStop: (id: string) => engineStop(id),
  }
})

import { t } from '@/i18n'
import { PanelView } from '@/canvas/PanelView'
import { useRenderStore } from '@/store/renderStore'
import { hasScheduledRender, requestRender, stopBuildOf } from '@/store/renderScheduler'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const label = (key: string) => t(`panelBadge.${key}`, { ns: 'workspace' })

const panel = (overrides: unknown[] = [{ op: 'x' }]): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    fileId: 'Fig1.pdf',
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    x: 0,
    y: 0,
    w: 80,
    h: 60,
    script: 'fig1.py',
    // 动过的面板才有角标（`relevant`）；构建中的提示挂在它上面
    overrides,
  }) as unknown as PanelObject

let host: HTMLDivElement
let root: Root
const draw = (p: PanelObject = panel()) => act(() => root.render(<PanelView obj={p} />))
const q = (sel: string) => host.querySelector<HTMLElement>(sel)

beforeEach(() => {
  engineStop.mockReset()
  engineStop.mockResolvedValue({ stopped: true })
  useRenderStore.getState().clear()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('构建中的「停止」', () => {
  it('冷启动构建中：图面不压角标；停止后角标变「已停止」并给「重新运行」', () => {
    useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' })
    draw()
    expect(q('[data-panel-badge]')).toBeNull()
    expect(q('[data-badge-stop]')).toBeNull()

    act(() => stopBuildOf('Fig1.pdf'))

    expect(engineStop).toHaveBeenCalledWith('Fig1.pdf')
    const badge = q('[data-panel-badge]')!
    expect(badge.textContent).toContain(label('stopped'))
    expect(q('[data-badge-stop]')).toBeNull()
    expect(q('[data-badge-resume]')!.textContent).toBe(label('resume'))
  })

  it('点「重新运行」：已停止的角标消失（交给同步器重新渲染），文件重新进入跟踪', () => {
    useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' })
    draw()
    act(() => stopBuildOf('Fig1.pdf'))
    act(() => q('[data-badge-resume]')!.click())

    expect(useRenderStore.getState().stopped['Fig1.pdf']).toBeFalsy()
    expect(useRenderStore.getState().tracked['Fig1.pdf']).toBe(true)
    expect(host.textContent).not.toContain(label('stopped'))
  })

  it('没在构建的面板：既没有「停止」也没有「已停止」', () => {
    draw()
    expect(q('[data-badge-stop]')).toBeNull()
    expect(q('[data-badge-resume]')).toBeNull()
  })

  it('没编辑、没覆盖的面板：文件冷构建中图面同样没有角标', () => {
    draw(panel([]))
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' }))
    expect(q('[data-panel-badge]')).toBeNull()
  })

  it('没编辑的面板遇到非冷启动的普通渲染：不立刻闪角标', () => {
    draw(panel([]))
    act(() => useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: false, cost: 'light' }))
    expect(q('[data-panel-badge]')).toBeNull()
  })

  it('点「停止」连这个文件已排的防抖渲染一起撤掉：到点后不会清掉「已停止」重新开跑', async () => {
    const render = vi.fn(async () => {})
    useRenderStore.setState({ render })
    useRenderStore.getState().noteBuilding('Fig1.pdf', { cold: true, cost: 'medium' })
    const p = panel()
    draw(p)
    requestRender(p, 'defer') // 构建在跑时又改了值：排了一次延时渲染
    expect(hasScheduledRender('p1')).toBe(true)
    act(() => stopBuildOf('Fig1.pdf'))
    expect(hasScheduledRender('p1')).toBe(false)
    await act(async () => { await new Promise((r) => setTimeout(r, 450)) })
    expect(render).not.toHaveBeenCalled()
    expect(useRenderStore.getState().stopped['Fig1.pdf']).toBe(true)
  })
})
