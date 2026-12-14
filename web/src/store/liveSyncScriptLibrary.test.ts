/**
 * 「刷新项目」（`refreshProjectNow`）也要重取脚本库的 `/api/registry`：
 * 项目根新放进一份 .R 脚本后点刷新，「R / MATLAB 脚本」那一组（后端 `foreign_scripts`）要当场出现（#2893）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchRegistry, refreshProject, type RegistryView } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useAssetStore } from './assetStore'
import { refreshProjectNow } from './liveSync'
import { useProjectReadinessStore } from './projectReadinessStore'
import { useScriptLibraryStore } from './scriptLibraryStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  refreshProject: vi.fn(),
  fetchRegistry: vi.fn(),
}))
const registry = vi.mocked(fetchRegistry)
const refresh = vi.mocked(refreshProject)
const viewOf = (extra: Partial<RegistryView>) => ({ all_scripts: [], ...extra }) as unknown as RegistryView

beforeEach(() => {
  registry.mockReset()
  refresh.mockReset().mockResolvedValue(undefined as never)
  setCurrentProjectId('pa')
  useScriptLibraryStore.getState().clear()
  vi.spyOn(useAssetStore.getState(), 'load').mockResolvedValue(null as never)
  vi.spyOn(useProjectReadinessStore.getState(), 'load').mockResolvedValue(undefined as never)
})

describe('刷新项目 → 脚本库清单', () => {
  it('已读过的清单里没有 .R；刷新后出现 foreign_scripts', async () => {
    registry.mockResolvedValueOnce(viewOf({}))
    await useScriptLibraryStore.getState().load()
    expect(useScriptLibraryStore.getState().view?.foreign_scripts ?? []).toHaveLength(0)

    registry.mockResolvedValueOnce(viewOf({ foreign_scripts: [{ script: 'fig5_growth.R', language: 'r' }] }))
    await refreshProjectNow()
    await vi.waitFor(() => expect(useScriptLibraryStore.getState().view?.foreign_scripts).toHaveLength(1))
  })

  it('后端刷新失败时也照样重取', async () => {
    registry.mockResolvedValueOnce(viewOf({ foreign_scripts: [{ script: 'a.R', language: 'r' }] }))
    refresh.mockRejectedValueOnce(new Error('boom'))
    await refreshProjectNow().catch(() => undefined)
    await vi.waitFor(() => expect(useScriptLibraryStore.getState().view?.foreign_scripts).toHaveLength(1))
  })
})
