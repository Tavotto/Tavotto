// T-005：画布角标「用脚本重画」——用户点了才重画；与进图内编辑同一套准入与对照确认，成功后画布 == 导出
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { EngineError } from '@/lib/api'
import { type PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { useUiStore } from './uiStore'
import { useAssetStore } from './assetStore'
import { useSelectionStore } from './selectionStore'
import { useEnvStore } from './envStore'
import { usePngAdmissionMemory } from './pngAdmissionMemory'
import { useSourceBackedReview } from './sourceBackedReview'
import { registerDialogOpen, useDialogLayerStore } from './dialogLayerStore'
import { useRenderStore } from './renderStore'
import { useScriptInputStore } from './scriptInputStore'
import { ScriptInputDialog } from '@/components/ScriptInputDialog'
import { enterElementEdit, redrawWithScript, reviewSourceBackedPanel } from './actions'
import { renderTargets } from '@/hooks/useEngineSync'
import { setCurrentProjectId } from '@/lib/session'
import {
  artifactEntryPending,
  clearAdoption,
  FIGSIZE_SOURCE_POLICY,
  isSourceBackedZeroEdit,
  originalArtifactOverrides,
  SCRIPT_BACKED_SOURCE_POLICY,
} from '@/lib/artifactValidation'
import { redrawOffered } from '@/lib/scriptedBitmaps'
import { oldProject } from '@/test/oldProject'

const world = vi.hoisted(() => ({ strictOk: false, status: 'needs_confirmation' as 'exact' | 'needs_confirmation', sha: '1'.repeat(64) }))
const render = vi.fn()
const preview = vi.fn()
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  engineRender: (...a: unknown[]) => render(...a),
  fetchScriptBackedEnabled: async () => true,
  enginePreviewPngSnapshot: (...a: unknown[]) => preview(...a),
}))
vi.mock('./styleWork', () => ({ hasPendingStyleWork: () => false }))

const FRAME = { gid: 'figure', prop: 'frame', value: 'figsize' }
const BYTES = 'a'.repeat(64)
const refused = (reason: string) =>
  new EngineError('refused', '', 'artifact_source_unavailable', '', undefined, undefined, { params: { reason } })
const verdictBody = () => ({
  status: world.status,
  reconstruction_sha256: world.sha,
  metrics: world.status === 'exact'
    ? { differing_pixels: 0, differing_ratio: 0, total_pixels: 1000, bbox: null }
    : { differing_pixels: 30, differing_ratio: 0.03, total_pixels: 1000, bbox: [2, 3, 12, 9] },
})
const sourceEcho = (policy: string) => ({ render_policy: policy, source_id: 'plot.png', origin: 'static', kind: 'png', bytes_sha256: BYTES, size_bytes: 10 })
const base = () => ({ rev: 1, svg: '<svg/>', manifest: { size_mm: [127, 81.28], elements: [] } })

const panel = (extra: Partial<PanelObject> = {}): PanelObject => ({
  id: 'p', type: 'panel', fileId: 'plot.png', fileKind: 'raster', script: 'figure.py', figureFrame: 1,
  nativeW: 126.99, nativeH: 81.13, pxW: 360, pxH: 230, x: 17, y: 21, w: 63, h: 47, overrides: [], ...extra,
})
const S = () => useDocumentStore.getState()
const P = () => S().doc.objects[0] as PanelObject
const review = () => useSourceBackedReview.getState()
const policies = () => render.mock.calls.map((c) => (c[2] as { source_policy?: string } | undefined)?.source_policy)

async function seed(p = panel()) {
  await S().switchDocument(oldProject(), 'redraw-with-script-test')
  S().commit(literal('seed'), (d) => { d.objects.push(p) })
  useDocumentStore.setState({ past: [], future: [] })
}

beforeEach(async () => {
  Object.assign(world, { strictOk: false, status: 'needs_confirmation', sha: '1'.repeat(64) })
  render.mockReset().mockImplementation(async (_id: unknown, _patches: unknown, opts?: Record<string, unknown>) => {
    const policy = opts?.source_policy as string | undefined
    if (policy === FIGSIZE_SOURCE_POLICY) {
      if (!world.strictOk) throw refused('source_mismatch')
      return { ...base(), artifact_source: sourceEcho(policy) }
    }
    if (policy === SCRIPT_BACKED_SOURCE_POLICY) {
      return { ...base(), artifact_source: sourceEcho(policy), source_backed: verdictBody() }
    }
    return base()
  })
  preview.mockReset().mockImplementation(async () => ({ url: 'data:image/png;base64,RECON', manifest: base().manifest, sourceBacked: verdictBody() }))
  useRenderStore.getState().clear(); useUiStore.getState().setElementPanel(null); useUiStore.getState().setStatus(null)
  useSelectionStore.getState().clear(); useAssetStore.setState({ byId: {} }); setCurrentProjectId('A')
  await seed()
  useEnvStore.getState().resetProject(); usePngAdmissionMemory.getState().clear(); review().clear()
  useDialogLayerStore.setState({ open: 0, epoch: 0, tag: null })
  useScriptInputStore.getState().clear()
})

describe('redrawOffered：画布上挂的是有脚本的位图原件', () => {
  it('没动过的 PNG 源图给；没脚本 / 带编辑 / 隐藏 / 历史版本不给', () => {
    expect(redrawOffered(panel())).toBe(true)
    expect(redrawOffered(panel({ script: null }))).toBe(false)
    expect(redrawOffered(panel({ overrides: [{ gid: 'axes_0.title', prop: 'text', value: 'x' }] }))).toBe(false)
    expect(redrawOffered(panel({ hidden: true }))).toBe(false)
    expect(redrawOffered(panel({ fileId: 'plot.pdf', fileKind: 'pdf' }))).toBe(false)
  })

  it('只看文档、不执行：判一遍不发任何渲染', () => {
    redrawOffered(P())
    expect(render).not.toHaveBeenCalled()
    expect(renderTargets([P()], null, {}).map((o) => o.id)).toEqual([])
  })
})

describe('redrawWithScript', () => {
  it('脚本已经变动的 PNG 原件只在明确要求重画并核对后切换，撤销回到原件', async () => {
    const before = structuredClone(P())
    useRenderStore.getState().markStale([P().fileId])
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request?.mode).toBe('adopt'))
    expect(policies()).toEqual([FIGSIZE_SOURCE_POLICY, SCRIPT_BACKED_SOURCE_POLICY])
    useRenderStore.getState().markStale(['another.png'])
    expect(review().request?.fileId).toBe(P().fileId)
    expect(P()).toEqual(before)
    review().answer(true)
    expect(await pending).toBe(true)
    expect(P().showsRedraw).toBe(true)
    expect(originalArtifactOverrides(P())).toEqual([FRAME])
    S().undo()
    expect(P()).toEqual(before)
  })

  it('在核对期间脚本再次变化，先前的确认不能切换原件', async () => {
    const before = structuredClone(P())
    useRenderStore.getState().markStale([P().fileId])
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request?.mode).toBe('adopt'))
    useRenderStore.getState().markStale([P().fileId])
    expect(review().request).toBeNull()
    review().answer(true)
    expect(await pending).toBe(false)
    expect(P()).toEqual(before)
    expect(S().past).toHaveLength(0)
  })

  it('重画与原件有差异：先对照，确认后一次提交——来源驱动采用 + showsRedraw，不进图内编辑', async () => {
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request).not.toBeNull())
    expect(review().request!.mode).toBe('adopt')
    expect(S().past).toHaveLength(0)
    review().answer(true)
    expect(await pending).toBe(true)
    expect(policies().slice(0, 2)).toEqual([FIGSIZE_SOURCE_POLICY, SCRIPT_BACKED_SOURCE_POLICY])
    expect(P().overrides).toEqual([FRAME])
    expect(P().sourceBackedFigure).toMatchObject({ status: 'reconstructed', reconstructionSha256: world.sha })
    expect(P().showsRedraw).toBe(true)
    expect(S().past).toHaveLength(1)
    expect(useUiStore.getState().elementPanelId).toBeNull()
    // 画布显示重画（不是原像素）、自动渲染接手它；原图导出也发 FRAME（同一份重画）
    expect(isSourceBackedZeroEdit(P())).toBe(false)
    expect(renderTargets([P()], null, {}).map((o) => o.id)).toEqual(['p'])
    expect(originalArtifactOverrides(P())).toEqual([FRAME])
    expect(redrawOffered(P())).toBe(false)
  })

  it('对照时取消：什么都不写，角标还在', async () => {
    const before = structuredClone(P())
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request).not.toBeNull())
    review().answer(false)
    expect(await pending).toBe(false)
    expect(P()).toEqual(before)
    expect(S().past).toHaveLength(0)
    expect(redrawOffered(P())).toBe(true)
  })

  it('精确策略通过：严格 guard，不记 showsRedraw（精确采用本来就显示引擎图）', async () => {
    world.strictOk = true
    expect(await redrawWithScript('p')).toBe(true)
    expect(policies()).toEqual([FIGSIZE_SOURCE_POLICY])
    expect(review().request).toBeNull()
    expect(Object.hasOwn(P(), 'artifactValidation')).toBe(true)
    expect(P().showsRedraw).toBeUndefined()
    expect(redrawOffered(P())).toBe(false)
    expect(useUiStore.getState().elementPanelId).toBeNull()
  })

  it('撤销回到原像素与角标', async () => {
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request).not.toBeNull())
    review().answer(true)
    await pending
    S().undo()
    expect(P().showsRedraw).toBeUndefined()
    expect(Object.hasOwn(P(), 'sourceBackedFigure')).toBe(false)
    expect(redrawOffered(P())).toBe(true)
  })

  it('之前进编辑时已对照确认过：重画摘要没变就不再对照，只记 showsRedraw', async () => {
    const entering = enterElementEdit('p')
    await vi.waitFor(() => expect(review().request).not.toBeNull())
    review().answer(true)
    expect(await entering).toBe(true)
    useUiStore.getState().setElementPanel(null)
    review().clear()
    expect(isSourceBackedZeroEdit(P())).toBe(true)
    expect(redrawOffered(P())).toBe(true)
    const past = S().past.length
    expect(await redrawWithScript('p')).toBe(true)
    expect(review().request).toBeNull()
    expect(P().showsRedraw).toBe(true)
    expect(S().past).toHaveLength(past + 1)
    expect(useUiStore.getState().elementPanelId).toBeNull()
  })

  it('不给角标的面板：不跑脚本', async () => {
    await seed(panel({ script: null }))
    expect(await redrawWithScript('p')).toBe(false)
    expect(render).not.toHaveBeenCalled()
  })

  it('清采用一并清 showsRedraw（换素材 / 重置后不能留半个状态）', () => {
    const p: Partial<PanelObject> = { sourceBackedFigure: undefined, showsRedraw: true }
    clearAdoption(p)
    expect(Object.hasOwn(p, 'showsRedraw')).toBe(false)
  })

  it('重画渲染在飞期间用户打开了其他模态（如导出），静默让位、不压出对照确认框也不报误导错误', async () => {
    let releaseRender!: () => void
    render.mockImplementationOnce(async () => { throw refused('source_mismatch') })
    render.mockImplementationOnce(() => new Promise((resolve) => {
      releaseRender = () => resolve({
        ...base(),
        artifact_source: sourceEcho(SCRIPT_BACKED_SOURCE_POLICY),
        source_backed: verdictBody(),
      })
    }))
    const before = structuredClone(P())
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(releaseRender).toBeTypeOf('function'))
    expect(artifactEntryPending('p')).toBe(true)

    const closeExport = registerDialogOpen()
    try {
      expect(artifactEntryPending('p')).toBe(false)
      releaseRender()
      expect(await pending).toBe(false)
      expect(review().request).toBeNull()
      expect(useUiStore.getState().status).toBeNull()
      expect(P()).toEqual(before)
      expect(S().past).toHaveLength(0)
    } finally {
      closeExport()
    }
  })

  it('对照预览图在飞期间打开其他模态，同样不压出对照确认框', async () => {
    let releasePreview!: () => void
    preview.mockImplementationOnce(() => new Promise((resolve) => {
      releasePreview = () => resolve({
        url: 'data:image/png;base64,RECON',
        manifest: base().manifest,
        sourceBacked: verdictBody(),
      })
    }))
    const before = structuredClone(P())
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(releasePreview).toBeTypeOf('function'))

    const closeModal = registerDialogOpen()
    try {
      releasePreview()
      expect(await pending).toBe(false)
      expect(review().request).toBeNull()
      expect(useUiStore.getState().status).toBeNull()
      expect(P()).toEqual(before)
    } finally {
      closeModal()
    }
  })

  it('对照确认框自身挂载（推进 dialogLayerStore.open）不会误取消用户确认', async () => {
    const pending = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request?.mode).toBe('adopt'))
    const closeOwnReview = registerDialogOpen()
    try {
      // 模拟 React 在 answer(true) 之后才异步卸载 Dialog 清理 effect
      review().answer(true)
      expect(await pending).toBe(true)
      expect(P().showsRedraw).toBe(true)
    } finally {
      closeOwnReview()
    }
  })

  it('重新对照确认在飞期间打开新模态时让位；从已有模态发起且未新开模态时仍正常打开', async () => {
    // 先完成一次采用
    const adopt = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request?.mode).toBe('adopt'))
    review().answer(true)
    expect(await adopt).toBe(true)

    // 后端摘要变化，触发 reviewSourceBackedPanel
    world.sha = '2'.repeat(64)
    let releaseFirst!: () => void
    render.mockImplementationOnce(() => new Promise((resolve) => {
      releaseFirst = () => resolve({
        ...base(),
        artifact_source: sourceEcho(SCRIPT_BACKED_SOURCE_POLICY),
        source_backed: verdictBody(),
      })
    }))
    const first = reviewSourceBackedPanel('p')
    await vi.waitFor(() => expect(releaseFirst).toBeTypeOf('function'))
    const closeOther = registerDialogOpen()
    try {
      releaseFirst()
      expect(await first).toBe(false)
      expect(review().request).toBeNull()
    } finally {
      closeOther()
    }

    // 在已有模态（如导出弹窗）打开状态下发起重新对照，期间未新开模态：仍正常弹出对照
    const closeExisting = registerDialogOpen()
    try {
      const second = reviewSourceBackedPanel('p')
      await vi.waitFor(() => expect(review().request?.mode).toBe('changed'))
      const closeOwn = registerDialogOpen()
      try {
        review().answer(true)
        expect(await second).toBe(true)
        expect(P().sourceBackedFigure?.reconstructionSha256).toBe('2'.repeat(64))
      } finally {
        closeOwn()
      }
    } finally {
      closeExisting()
    }
  })

  /** 真挂上 `ScriptInputDialog`：它经 `ui/Dialog` 自己登记模态，与产品里的路径同一条 */
  async function withScriptInputDialog(run: () => Promise<void>) {
    ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
    const host = document.body.appendChild(document.createElement('div'))
    const root = createRoot(host)
    act(() => root.render(createElement(ScriptInputDialog)))
    try {
      await run()
    } finally {
      act(() => root.unmount())
      host.remove()
    }
  }
  const ask = (id: string, script: string) =>
    act(() => useScriptInputStore.getState().onRequested({
      id, script, index: 0, input_kind: 'input', prompt: '?', stdout_tail: '',
    }))
  const answered = (id: string) => act(() => useScriptInputStore.getState().onClosed(id))

  /** 第二次渲染（来源驱动档）停住，等用例放行 */
  function holdRender() {
    const held = { release: undefined as undefined | (() => void) }
    render.mockImplementationOnce(async () => { throw refused('source_mismatch') })
    render.mockImplementationOnce(() => new Promise((resolve) => {
      held.release = () => resolve({
        ...base(),
        artifact_source: sourceEcho(SCRIPT_BACKED_SOURCE_POLICY),
        source_backed: verdictBody(),
      })
    }))
    return held
  }

  it('本次重画的脚本自己要输入：输入框不算让位，答完后照常弹出对照确认', async () => {
    await withScriptInputDialog(async () => {
      const held = holdRender()
      const pending = redrawWithScript('p')
      await vi.waitFor(() => expect(held.release).toBeTypeOf('function'))
      ask('q1', 'figure.py')
      expect(useDialogLayerStore.getState().open).toBe(1)
      expect(artifactEntryPending('p')).toBe(true)
      answered('q1')
      // 同一脚本再问一次（输入框关了又开）同样算自己的
      ask('q2', 'figure.py')
      expect(artifactEntryPending('p')).toBe(true)
      answered('q2')
      held.release!()
      await vi.waitFor(() => expect(review().request?.mode).toBe('adopt'))
      review().answer(true)
      expect(await pending).toBe(true)
      expect(P().showsRedraw).toBe(true)
    })
  })

  it.each([
    ['另一个脚本的输入框弹出来', false],
    ['自己的问答完后，同一个框直接换成另一个脚本的问', true],
  ])('%s：照样让位', async (_name, ownFirst) => {
    await withScriptInputDialog(async () => {
      const held = holdRender()
      const before = structuredClone(P())
      const pending = redrawWithScript('p')
      await vi.waitFor(() => expect(held.release).toBeTypeOf('function'))
      if (ownFirst) ask('mine', 'figure.py')
      ask('other', 'other.py')
      if (ownFirst) {
        expect(artifactEntryPending('p')).toBe(true)
        answered('mine')
        expect(useDialogLayerStore.getState().open).toBe(1)
      }
      expect(artifactEntryPending('p')).toBe(false)
      held.release!()
      expect(await pending).toBe(false)
      expect(review().request).toBeNull()
      expect(P()).toEqual(before)
    })
  })

  it('重新对照途中脚本要输入：同样不让位', async () => {
    const adopt = redrawWithScript('p')
    await vi.waitFor(() => expect(review().request?.mode).toBe('adopt'))
    review().answer(true)
    expect(await adopt).toBe(true)
    world.sha = '2'.repeat(64)
    await withScriptInputDialog(async () => {
      let release!: () => void
      render.mockImplementationOnce(() => new Promise((resolve) => {
        release = () => resolve({
          ...base(),
          artifact_source: sourceEcho(SCRIPT_BACKED_SOURCE_POLICY),
          source_backed: verdictBody(),
        })
      }))
      const pending = reviewSourceBackedPanel('p')
      await vi.waitFor(() => expect(release).toBeTypeOf('function'))
      ask('q1', 'figure.py')
      answered('q1')
      release()
      await vi.waitFor(() => expect(review().request?.mode).toBe('changed'))
      review().answer(true)
      expect(await pending).toBe(true)
    })
  })
})
