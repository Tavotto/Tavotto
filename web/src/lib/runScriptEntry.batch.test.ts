/** 批量添加正在排队 / 生成的脚本：所有「运行」入口（行 ▷、素材卡、菜单、拖放）都不再重复发起；批量结束后恢复 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { runScriptFromEntry, runScriptIntoCanvas } from '@/lib/runScriptEntry'
import { useBatchPrepareStore, type BatchItemState } from '@/store/batchPrepareStore'
import { useProjectPreparationStore } from '@/store/projectPreparationStore'

const open = vi.fn().mockResolvedValue(undefined)
const setBatch = (state: BatchItemState | null) =>
  useBatchPrepareStore.setState({
    run: state && {
      id: 1, canvasId: 'c', added: 0, entry: null, documentId: 'd', cells: {},
      items: [{ script: 'a.py', key: 'script:a.py', state, baseKey: null, opened: true, landed: null, figures: 0, waitingToLand: null, limitedAt: null }],
    },
    active: !!state,
  })
afterEach(() => { setBatch(null); open.mockClear() })

describe('runScriptEntry 与批量添加', () => {
  it('排队 / 生成中不再发起；需要处理与批量结束后照常', () => {
    useProjectPreparationStore.setState({ open } as never)
    for (const st of ['queued', 'running'] as const) {
      setBatch(st)
      runScriptFromEntry('a.py')
      runScriptIntoCanvas('a.py', { canvasId: 'c' })
    }
    expect(open).not.toHaveBeenCalled()
    runScriptFromEntry('b.py') // 不在本批的脚本照常
    expect(open).toHaveBeenCalledTimes(1)
    setBatch('attention')
    runScriptFromEntry('a.py')
    setBatch(null)
    runScriptFromEntry('a.py')
    expect(open).toHaveBeenCalledTimes(3)
  })
})
