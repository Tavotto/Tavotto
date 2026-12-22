/**
 * 批量「全部添加到画布」进行中：左侧脚本列表的行与画布进度卡读同一份状态（`batchPrepareStore.run.items[].state`），
 * 同一组状态词（`stage.batchItem.*`）；排队 / 生成中的脚本 ▷ 不可再点（防重复触发）；批量结束后回到行自己的常规显示。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchRegistry: vi.fn(),
  fetchPanels: vi.fn().mockResolvedValue({ figures_dir: '', panels: [] }),
  fetchRuntimeAssets: vi.fn().mockResolvedValue({ assets: [] }),
}))
const runFromEntry = vi.hoisted(() => vi.fn())
vi.mock('@/lib/runScriptEntry', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/runScriptEntry')>()),
  runScriptFromEntry: runFromEntry,
}))

import { fetchRegistry, type RegistryView } from '@/lib/api'
import { ScriptLibrary } from '@/components/left/ScriptLibrary'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { t } from '@/i18n'
import { useBatchPrepareStore, type BatchItem, type BatchItemState } from '@/store/batchPrepareStore'
import { useScriptLibraryStore } from '@/store/scriptLibraryStore'
import { useScriptRunStore } from '@/store/scriptRunStore'
import { useProjectPreparationStore } from '@/store/projectPreparationStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const view: RegistryView = {
  source: 'tavotto_registry.json',
  scripts: {},
  candidates: [],
  conflicts: {},
  all_scripts: ['bars_a.py', 'bars_b.py', 'other.py'].map((script) => ({
    script, registered: false, static_stems: [], entry_candidates: ['__main__'], reason: 'no_static_output' as const, can_probe: true,
  })),
}

const item = (script: string, state: BatchItemState): BatchItem => ({
  script, key: `script:${script}`, state, baseKey: null, opened: true, landed: null, figures: 0, waitingToLand: null, limitedAt: null,
})
const setBatch = (items: BatchItem[] | null) =>
  useBatchPrepareStore.setState({
    run: items && { id: 1, canvasId: 'c', items, added: 0, entry: null, documentId: 'd', cells: {} },
    active: !!items,
  })

let host: HTMLElement
let root: Root
const q = (script: string, sel: string) => host.querySelector<HTMLElement>(`[data-script-row="${script}"] ${sel}`)
const word = (k: string) => t(`stage.batchItem.${k}`, { ns: 'workspace' })

beforeEach(async () => {
  runFromEntry.mockClear()
  useScriptLibraryStore.getState().clear()
  useScriptRunStore.getState().clear()
  useProjectPreparationStore.setState({ entries: {} })
  setBatch(null)
  vi.mocked(fetchRegistry).mockResolvedValue(view)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <ScriptLibrary query="" />
      </TooltipProvider>,
    )
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  setBatch(null)
})

describe('批量添加期间的脚本列表', () => {
  it('排队 / 生成中的行与画布进度卡同一组状态词，▷ 置灰且点不动；不在本批的脚本照旧', async () => {
    await act(async () => setBatch([item('bars_a.py', 'running'), item('bars_b.py', 'queued')]))
    expect(q('bars_a.py', '[data-script-note]')!.textContent).toBe(word('running'))
    expect(q('bars_a.py', '[data-script-note]')!.getAttribute('data-script-batch')).toBe('running')
    expect(q('bars_b.py', '[data-script-note]')!.textContent).toBe(word('queued'))
    for (const s of ['bars_a.py', 'bars_b.py']) {
      const btn = q(s, '[data-script-run]') as HTMLButtonElement
      expect(btn.disabled).toBe(true)
      await act(async () => btn.click())
    }
    expect(runFromEntry).not.toHaveBeenCalled()
    expect(q('other.py', '[data-script-note]')!.hasAttribute('data-script-batch')).toBe(false)
    expect((q('other.py', '[data-script-run]') as HTMLButtonElement).disabled).toBe(false)
  })

  it('状态词随批量条目变化；需要处理 / 未能生成 / 已放入时行回到自己的显示、▷ 可点', async () => {
    await act(async () => setBatch([item('bars_a.py', 'queued')]))
    expect(q('bars_a.py', '[data-script-note]')!.textContent).toBe(word('queued'))
    await act(async () => setBatch([item('bars_a.py', 'running')]))
    expect(q('bars_a.py', '[data-script-note]')!.textContent).toBe(word('running'))
    for (const st of ['attention', 'failed', 'placed'] as const) {
      await act(async () => setBatch([item('bars_a.py', st)]))
      expect(q('bars_a.py', '[data-script-note]')!.hasAttribute('data-script-batch')).toBe(false)
      expect((q('bars_a.py', '[data-script-run]') as HTMLButtonElement).disabled).toBe(false)
    }
  })

  it('批量结束（run 清空）后恢复：▷ 可点并真的发起运行', async () => {
    await act(async () => setBatch([item('bars_a.py', 'running')]))
    await act(async () => setBatch(null))
    const btn = q('bars_a.py', '[data-script-run]') as HTMLButtonElement
    expect(btn.disabled).toBe(false)
    expect(q('bars_a.py', '[data-script-note]')!.textContent).toBe('')
    await act(async () => btn.click())
    expect(runFromEntry).toHaveBeenCalledWith('bars_a.py')
  })
})
