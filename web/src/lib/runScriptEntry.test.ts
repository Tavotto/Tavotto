/**
 * QA 1207 P1-4：素材卡 ▷ / 菜单「运行」与脚本列表的「运行」走同一个入口——
 * 开关开着时都打开准备面板（失败落在同一张「未能生成图」卡上），并丢掉先前那条旧试运行失败行
 * （否则脚本列表里该行永远留在旧分组里）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

let panelOn = true
vi.mock('@/lib/preparationFlag', () => ({
  PREPARATION_PANEL_KEY: 'tavotto.preparationPanel',
  preparationPanelEnabled: () => panelOn,
}))
const open = vi.fn().mockResolvedValue(undefined)

import { useProjectPreparationStore } from '@/store/projectPreparationStore'
import { useScriptRunStore } from '@/store/scriptRunStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useUiStore } from '@/store/uiStore'
import { runScriptFromEntry, runScriptIntoCanvas, runScriptOrAdd } from './runScriptEntry'

const row = (phase: 'failed' | 'running') => ({
  phase,
  descriptors: [],
  droppedFigures: 0,
  error: null,
  cancelRequested: false,
  gen: 1,
})

describe('runScriptFromEntry', () => {
  beforeEach(() => {
    panelOn = true
    open.mockClear()
    useProjectPreparationStore.setState({ open } as never)
    useScriptRunStore.setState({ byScript: {} })
  })

  it('开关开：打开准备面板并运行，旧的试运行失败行被丢掉', () => {
    useScriptRunStore.setState({ byScript: { 'a.py': row('failed') } })
    runScriptFromEntry('a.py')
    expect(open).toHaveBeenCalledWith(expect.objectContaining({ script: 'a.py' }), { run: true })
    expect(useScriptRunStore.getState().byScript['a.py']).toBeUndefined()
  })

  it('开关关：回到同步试运行，不碰准备面板', () => {
    panelOn = false
    const run = vi.fn().mockResolvedValue(undefined)
    useScriptRunStore.setState({ run } as never)
    runScriptFromEntry('a.py')
    expect(run).toHaveBeenCalledWith('a.py')
    expect(open).not.toHaveBeenCalled()
  })

  it('正在跑：什么都不做', () => {
    useScriptRunStore.setState({ byScript: { 'a.py': row('running') } })
    runScriptFromEntry('a.py')
    expect(open).not.toHaveBeenCalled()
    expect(useScriptRunStore.getState().byScript['a.py']).toBeDefined()
  })
})

describe('没运行过的脚本卡放进当前画布', () => {
  const asset = (descriptor: unknown) => ({ id: 'runtime:a.py#fig', script: 'a.py', stem: 'fig', descriptor }) as never
  beforeEach(() => {
    panelOn = true
    open.mockClear()
    useProjectPreparationStore.setState({ open } as never)
    useScriptRunStore.setState({ byScript: {} })
    useUiStore.getState().setStatus(null)
  })

  it('运行它、记下要放进的画布与落点，并说一句「正在运行……出图后放进这张画布」', () => {
    runScriptIntoCanvas('sub/a.py', { canvasId: 'c1', at: { x: 10, y: 20 } })
    expect(open).toHaveBeenCalledWith(expect.objectContaining({ script: 'sub/a.py' }), { run: true, placeIn: { canvasId: 'c1', at: { x: 10, y: 20 }, stay: true } })
    expect(useUiStore.getState().status).toMatchObject({ key: 'canvasDrop.running', values: { name: 'a.py' } })
    expect(useUiStore.getState().statusTone).toBe('progress') // 进行中转圈，不是 ✓
  })

  it('已经在跑：不重入', () => {
    useScriptRunStore.setState({ byScript: { 'a.py': row('running') } })
    runScriptIntoCanvas('a.py', { canvasId: 'c1' })
    expect(open).not.toHaveBeenCalled()
  })

  it('没有描述符 = 运行；有描述符 = 照旧加图', () => {
    const addNow = vi.fn()
    useRuntimeAssetStore.setState({ assets: [asset(null)] } as never)
    runScriptOrAdd('runtime:a.py#fig', undefined, addNow)
    expect(open).toHaveBeenCalledTimes(1)
    expect(addNow).not.toHaveBeenCalled()
    useRuntimeAssetStore.setState({ assets: [asset({ asset_id: 'x' })] } as never)
    runScriptOrAdd('runtime:a.py#fig', undefined, addNow)
    expect(open).toHaveBeenCalledTimes(1)
    expect(addNow).toHaveBeenCalledTimes(1)
  })
})
