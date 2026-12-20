import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { formatMessage, literal } from '@/i18n'
import { useDiagSendStore } from './diagSendStore'
import type { CapturedFigureDescriptor, ProbeResult } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { type PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { createCanvasAndActivate, activateCanvas } from './canvasSession'
import { useFigurePickerStore } from './figurePickerStore'
import { useRuntimeAssetStore } from './runtimeAssetStore'
import { useSelectionStore } from './selectionStore'
import { useScriptRunStore } from './scriptRunStore'
import { useUiStore } from './uiStore'
import { useWorkspaceStore } from './workspace'
import { runPngRebuild } from './pngAdmissionMemory'
import { useEnvStore } from './envStore'
import { GATE_CANCEL_GRACE_MS, rebuildEditableFromScript } from './pngRebuild'
import { oldProject } from '@/test/oldProject'

const probe = vi.fn()
const stemApi = vi.fn()
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  probeScript: (...a: unknown[]) => probe(...a),
  fetchRuntimeAssets: vi.fn().mockResolvedValue({ assets: [] }),
  fetchPanels: vi.fn().mockResolvedValue({ figures_dir: '', panels: [] }),
  fetchPanelStem: (...a: unknown[]) => stemApi(...a),
  engineRender: vi.fn().mockRejectedValue(new Error('no render in this test')),
}))
vi.mock('./figureSnapshotInvalidation', () => ({}))

const desc = (stem: string, script = 'fig.py'): CapturedFigureDescriptor => ({
  asset_id: `runtime:${script}#${stem}`, script, entry: '__main__', stem, capture_source: 'savefig', execution_profile: 'safe',
  original_artifact: null, size_mm: [50, 40], source_fingerprint: 'sha256:x', can_writeback_artifact: false, can_writeback_source: false,
})
const ok = (descriptors: CapturedFigureDescriptor[]): ProbeResult => ({
  script: 'fig.py', entry: '__main__', stems: descriptors.map((d) => d.stem), descriptors, error: null, tried: ['__main__'], registered: true,
})
const pngPanel = (): PanelObject => ({
  id: 'p', type: 'panel', fileId: 'out/same.png', fileKind: 'raster', script: 'fig.py', figureFrame: 1,
  nativeW: 50, nativeH: 40, pxW: 400, pxH: 320, x: 10, y: 12, w: 50, h: 40, overrides: [],
})
// 后端按 fileId 给的权威 stem（`Registry.artifact_stem`）；缺省 = 文件名 stem，null = 取不到
const backendStem = (stem: string | null = 'same') =>
  stemApi.mockImplementation(async (id: string) => {
    if (stem === null) throw new Error('no stem')
    return { id, stem }
  })
const S = () => useDocumentStore.getState()
const panels = () => S().doc.objects.filter((o): o is PanelObject => o.type === 'panel')

beforeEach(async () => {
  probe.mockReset()
  setCurrentProjectId('A')
  useScriptRunStore.getState().clear()
  useRuntimeAssetStore.getState().clear()
  useFigurePickerStore.getState().close()
  useWorkspaceStore.getState().clear()
  useUiStore.getState().setStatus(null)
  useEnvStore.setState({ dependencyPreparation: null, workdirConfirmation: null })
  await S().switchDocument(oldProject(), 'rebuild-test')
  S().commit(literal('seed'), (d) => { d.objects.push(pngPanel()) })
  useDocumentStore.setState({ past: [], future: [] })
  stemApi.mockReset()
  backendStem()
})

describe('rebuild as editable figure (ADR 0139 PR1)', () => {
  it('adds a new runtime panel beside the PNG and leaves the PNG panel exactly as it was', async () => {
    probe.mockResolvedValue(ok([desc('same')]))
    const before = structuredClone(panels()[0])
    expect(await rebuildEditableFromScript('p')).toBe('rebuilt')
    const all = panels()
    expect(all).toHaveLength(2)
    expect(all[0]).toEqual(before) // overrides / guard / position / pixels source: untouched
    expect(all[0].artifactValidation).toBeUndefined()
    const added = all[1]
    expect(added.fileKind).toBe('runtime')
    expect(added.fileId).toBe('runtime:fig.py#same')
    expect(added.overrides).toEqual([])
    expect(added.artifactValidation).toBeUndefined()
    const overlap = !(added.x >= before.x + before.w || before.x >= added.x + added.w || added.y >= before.y + before.h || before.y >= added.y + added.h)
    expect(overlap).toBe(false)
    expect(useUiStore.getState().status).toEqual({ key: 'artifact.rebuilt', ns: 'errors' })
    expect(useUiStore.getState().statusTone).toBe('done')
    expect(probe).toHaveBeenCalledTimes(1)
  })
  it('QA-WIN-22：同 asset id 的旧面板在另一张画布上：新面板落在发起重建的画布、PNG 旁边，不跳画布、不动旧面板', async () => {
    const home = S().activeCanvasId
    const other = createCanvasAndActivate('新排版')
    const old: PanelObject = {
      ...pngPanel(), id: 'old', fileId: 'runtime:fig.py#same', fileKind: 'runtime', name: 'same',
      overrides: [{ target: 'title', prop: 'text', value: 'Third QA' }] as unknown as PanelObject['overrides'],
    }
    S().commit(literal('seed'), (d) => { d.objects.push(old) })
    activateCanvas(home)
    useDocumentStore.setState({ past: [], future: [] })
    const oldBefore = structuredClone(S().canvases.find((c) => c.id === other)!.objects)
    probe.mockResolvedValue(ok([desc('same')]))
    expect(await rebuildEditableFromScript('p')).toBe('rebuilt')
    expect(S().activeCanvasId).toBe(home)
    expect(panels().map((p) => p.fileId)).toEqual(['out/same.png', 'runtime:fig.py#same'])
    expect(panels()[1].id).not.toBe('old')
    expect(useSelectionStore.getState().ids).toEqual([panels()[1].id])
    expect(S().canvases.find((c) => c.id === other)!.objects).toEqual(oldBefore)
  })
  it('never defaults to the first figure: no unique script+stem match hands over to the Figure picker', async () => {
    probe.mockResolvedValue(ok([desc('other'), desc('another')]))
    expect(await rebuildEditableFromScript('p')).toBe('picker')
    expect(useFigurePickerStore.getState().script).toBe('fig.py')
    expect(panels()).toHaveLength(1)
  })
  it('picks the matching figure out of several, not the first one', async () => {
    probe.mockResolvedValue(ok([desc('other'), desc('same')]))
    expect(await rebuildEditableFromScript('p')).toBe('rebuilt')
    expect(panels().map((p) => p.fileId)).toEqual(['out/same.png', 'runtime:fig.py#same'])
  })
  it('后端给的权威 stem 是 same-2：按它建对图，不按文件名 stem（same）（#1251）', async () => {
    backendStem('same-2')
    probe.mockResolvedValue(ok([desc('same'), desc('same-2')]))
    expect(await rebuildEditableFromScript('p')).toBe('rebuilt')
    expect(panels().map((p) => p.fileId)).toEqual(['out/same.png', 'runtime:fig.py#same-2'])
  })
  it('取不到后端的权威 stem：不猜文件名 stem，交给选择器，不建任何图', async () => {
    backendStem(null) // 取不到权威 stem（后端失败）
    probe.mockResolvedValue(ok([desc('same')])) // 文件名 stem 恰好唯一匹配，也不自动选
    expect(await rebuildEditableFromScript('p')).toBe('picker')
    expect(useFigurePickerStore.getState().script).toBe('fig.py')
    expect(panels()).toHaveLength(1)
  })
  it('a failed script run says so once and leaves the PNG untouched', async () => {
    probe.mockResolvedValue({ ...ok([]), error: { code: 'script_error', message: 'boom', params: {} } })
    const before = structuredClone(panels()[0])
    expect(await rebuildEditableFromScript('p')).toBe('failed')
    expect(panels()).toEqual([before])
    expect(useUiStore.getState().status).toEqual({ key: 'artifact.rebuildFailed', ns: 'errors' })
  })
  describe('失败出口：脚本没跑出图时挂「再试一次」', () => {
    const failRun = () => probe.mockResolvedValue({ ...ok([]), error: { code: 'script_error', message: 'boom', params: {} } })
    const button = () => useUiStore.getState().statusAction
    const buttonLabel = () => formatMessage(button()?.label ?? null)

    it('提示带「再试一次」，点下去重做同一次重建，成功后新图出现、提示收掉', async () => {
      failRun()
      expect(await rebuildEditableFromScript('p')).toBe('failed')
      expect(buttonLabel()).toBe('再试一次')
      probe.mockResolvedValue(ok([desc('same')]))
      button()!.run()
      await vi.waitFor(() => expect(panels()).toHaveLength(2))
      expect(probe).toHaveBeenCalledTimes(2)
      expect(useUiStore.getState().statusAction).toBeNull()
    })

    it('点的时候那张 PNG 已不在：只收提示，不重跑脚本', async () => {
      failRun()
      await rebuildEditableFromScript('p')
      const retry = button()! // 删图时提示可能被别处收掉；这里要钉的是「点着旧按钮也不重放」
      S().commit(literal('delete'), (d) => { d.objects = d.objects.filter((o) => o.id !== 'p') })
      retry.run()
      await Promise.resolve()
      expect(probe).toHaveBeenCalledTimes(1)
      expect(useUiStore.getState().status).toBeNull()
    })

    it('点的时候换了项目：只收提示，不重跑脚本', async () => {
      failRun()
      await rebuildEditableFromScript('p')
      setCurrentProjectId('B')
      button()!.run()
      await Promise.resolve()
      expect(probe).toHaveBeenCalledTimes(1)
      expect(useUiStore.getState().status).toBeNull()
    })

    it('重试又失败：换成「发送问题报告」', async () => {
      useDiagSendStore.setState({ capability: { enabled: true } as never })
      failRun()
      await rebuildEditableFromScript('p')
      button()!.run()
      await vi.waitFor(() => expect(probe).toHaveBeenCalledTimes(2))
      await vi.waitFor(() => expect(buttonLabel()).toBe('发送问题反馈'))
      expect(useUiStore.getState().status).toEqual({ key: 'artifact.rebuildFailed', ns: 'errors' })
    })
  })
  it('the toast button reaches this implementation through the registered runner', async () => {
    probe.mockResolvedValue(ok([desc('same')]))
    runPngRebuild('p')
    await vi.waitFor(() => expect(panels()).toHaveLength(2))
    expect(probe).toHaveBeenCalledTimes(1)
  })
})

describe('rebuild: setup gates and the originating layout (Codex #1204)', () => {
  const offer = {
    code: 'dependency_preparation_required', script: 'fig.py',
    plan: { status: 'ready', script: 'fig.py', requirements: ['adjusttext'] },
    target_kind: 'tavotto_managed', targets: [], rounds_remaining: 3, skipped: false,
  }
  const confirmation = {
    kind: 'workdir', code: 'workdir_confirmation_required', script: 'fig.py', reason: 'script_dir_evidence',
    recommended: 'project', options: [], conflicts: [], reads: [],
  }
  const gated = (code: string, extra: Record<string, unknown>): ProbeResult => ({
    ...ok([]), error: { code, message: 'gate', ...extra } as ProbeResult['error'],
  })
  const row = () => useScriptRunStore.getState().byScript['fig.py']
  afterEach(() => { vi.useRealTimers() })

  const approve = (phase: 'needs_workdir' | 'needs_preparation') => {
    useEnvStore.setState({ dependencyPreparation: null, workdirConfirmation: null })
    useScriptRunStore.getState().rerunGated(phase, 'fig.py')
  }

  it.each([
    ['needs_workdir', gated('workdir_confirmation_required', { confirmation })],
    ['needs_preparation', gated('dependency_preparation_required', { dependency_preparation: offer })],
  ] as const)('%s: after the user approves and the re-run lands, the editable panel appears with one extra run', async (phase, gate) => {
    probe.mockResolvedValueOnce(gate)
    const done = rebuildEditableFromScript('p')
    await vi.waitFor(() => expect(row()?.phase).toBe(phase))
    expect(panels()).toHaveLength(1)
    probe.mockResolvedValueOnce(ok([desc('same')]))
    approve(phase)
    expect(await done).toBe('rebuilt')
    expect(panels().map((p) => p.fileId)).toEqual(['out/same.png', 'runtime:fig.py#same'])
    expect(probe).toHaveBeenCalledTimes(2) // 第一次撞门 + 门后唯一一次重跑
    expect(useUiStore.getState().status).toEqual({ key: 'artifact.rebuilt', ns: 'errors' })
  })

  it('a gate the user cancels ends quietly: no panel, no error toast', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    probe.mockResolvedValueOnce(gated('workdir_confirmation_required', { confirmation }))
    const done = rebuildEditableFromScript('p')
    await vi.waitFor(() => expect(row()?.phase).toBe('needs_workdir'))
    useEnvStore.getState().dismissWorkdirConfirmation()
    await vi.advanceTimersByTimeAsync(GATE_CANCEL_GRACE_MS + 10)
    expect(await done).toBe('failed')
    expect(panels()).toHaveLength(1)
    expect(useUiStore.getState().status).toBeNull()
    expect(probe).toHaveBeenCalledTimes(1)
  })

  it('opening another saved layout mid-run adds nothing to either layout and leaves the PNG panel alone', async () => {
    let release!: (r: ProbeResult) => void
    probe.mockReturnValueOnce(new Promise<ProbeResult>((r) => { release = r }))
    const before = structuredClone(panels()[0])
    const done = rebuildEditableFromScript('p')
    await vi.waitFor(() => expect(probe).toHaveBeenCalled())
    // 另一份已保存的排版里恰好有同 id 的面板：只看「面板还在」会放行
    await S().switchDocument(oldProject(), 'other-layout')
    S().commit(literal('seed'), (d) => { d.objects.push(pngPanel()) })
    const other = structuredClone(panels())
    release(ok([desc('same')]))
    expect(await done).toBe('stale')
    expect(panels()).toEqual(other)
    expect(other).toHaveLength(1)
    expect(before.fileKind).toBe('raster')
    expect(useUiStore.getState().status).toBeNull()
  })
})
