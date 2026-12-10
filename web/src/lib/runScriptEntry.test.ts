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
import { runScriptFromEntry } from './runScriptEntry'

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
