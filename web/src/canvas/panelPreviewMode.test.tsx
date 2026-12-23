/**
 * 编辑预览的三档表示法（ADR 0022 / issue #181）。
 *
 * 一句话判据：**画法可以换，能编辑的东西一个都不许少。**
 *
 * `raster` 档最容易被做错成「图太大所以不能编辑了」——而 #181 的用户要的
 * 恰恰是编辑这张图。所以这里每一条 raster 用例都同时断言两件事：画布上
 * 挂的是位图，**且命中层还在**。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { PanelView } from './PanelView'
import { exactPanelManifest, usePanelDisplayManifest, renderKeyOf, renderRequestIdentity, useRenderStore, type PanelRender } from '@/store/renderStore'
import { useMountedPngStore } from '@/store/mountedPngStore'
import { useDocumentStore } from '@/store/documentStore'
import { seedExactRender } from '@/test/renderFixtures'
import { useViewportStore } from '@/store/viewportStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useUiStore } from '@/store/uiStore'
import { useAssetStore } from '@/store/assetStore'
import { VECTOR_PREVIEW, type PreviewMetadata } from '@/lib/previewBudget'
import { setCurrentProjectId } from '@/lib/session'
import type { EnginePngOptions, Manifest, PanelInfo } from '@/lib/api'
import type { PanelChartState, PanelObject } from '@/types/document'
import chartVectors from '../../../tests/golden/chart_model_vectors.json'
import { diagnosticHash } from '@/diagnostics'
import { chartRequestIdentity } from '@/lib/chartSource'
import {
  perfRenderApplied,
  perfRenderBegin,
  perfRenderResponse,
  perfStart,
  perfStop,
} from '@/perf/core'

const previewPng = vi.fn()
const chartPng = vi.fn()
const chartSourcePng = vi.fn()
let chartPngRevision: string | undefined = 'paired-svg'
/** 每条用例可换的取图实现；默认立即成功（与从前逐字节相同） */
let previewPngImpl: () => Promise<Blob> = () => Promise.resolve(new Blob(['png']))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  enginePreviewPngSnapshot: async (id: string, patches: unknown[], bucket: number, _signal?: AbortSignal, opts?: EnginePngOptions) => {
    previewPng(id, patches, bucket)
    if (opts?.chart) chartPng(opts.chart)
    if (opts?.chart_source !== undefined) chartSourcePng(opts.chart_source)
    const blob = await previewPngImpl()
    return { url: URL.createObjectURL(blob), manifest: pngManifest,
      ...(opts?.chart ? { chartRevision: chartPngRevision } : {}) }
  },
}))

const PANEL: PanelObject = {
  id: 'p1',
  type: 'panel',
  x: 0,
  y: 0,
  w: 100,
  h: 80,
  fileId: 'Fig1.pdf',
  fileKind: 'pdf',
  nativeW: 100,
  nativeH: 80,
  script: 'fig.py',
  overrides: [{ gid: 'title', prop: 'fontsize', value: 9 }],
} as unknown as PanelObject

/** 命中层要有东西可命中，否则「命中层还在」是句空话 */
const MANIFEST = {
  stem: 'Fig1',
  size_mm: [100, 80],
  elements: [
    { gid: 'figure', role: 'figure', bbox: [0, 0, 1, 1], editable: [] },
    {
      gid: 'axes_0.title',
      role: 'title',
      bbox: [0.3, 0.02, 0.4, 0.08],
      editable: [{ prop: 'fontsize', type: 'number', value: 9 }],
      draggable: true,
      anchor: [0.5, 0.06],
    },
  ],
} as unknown as Manifest

let pngManifest = MANIFEST

const RASTER: PreviewMetadata = {
  mode: 'raster',
  reason: 'svg_hard_limit',
  svg_bytes: 126_132_735,
  rasterized_artist_count: 0,
}

const HYBRID: PreviewMetadata = {
  mode: 'hybrid',
  reason: 'complexity_budget',
  svg_bytes: 900_000,
  rasterized_artist_count: 3,
}

let container: HTMLDivElement
let root: Root

beforeEach(() => {
  chartPng.mockClear()
  chartSourcePng.mockClear()
  chartPngRevision = 'paired-svg'
  pngManifest = MANIFEST
  useMountedPngStore.setState({ byPanel: {} })
  useViewportStore.setState({ zoom: 1 })
  previewPng.mockClear()
  previewPngImpl = () => Promise.resolve(new Blob(['png']))
  URL.createObjectURL = vi.fn(() => 'blob:mock/1')
  URL.revokeObjectURL = vi.fn()
  useRenderStore.getState().clear()
  // 排序用例靠「只置要测的那一对」把相邻对隔离开，所以每条都得从空开始
  useNativeSessionStore.setState({ sessions: {} })
  useRuntimeAssetStore.setState({ byId: {} })
  useUiStore.setState({ elementPanelId: PANEL.id }) // 编辑态：三档的区别只在这里显现
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
})

function seed(extra: Partial<PanelRender>, panel = PANEL) {
  useRenderStore.getState().patch(renderKeyOf(panel), {
    fileId: panel.fileId,
    manifest: MANIFEST,
    rev: 3,
    status: 'ready',
    lastPatches: renderRequestIdentity(panel.overrides, panel.chart, panel.chartSource),
    ...(panel.chart ? { chartRequest: chartRequestIdentity(panel.chart, panel.chartSource), chartRevision: 'paired-svg' } : {}),
    preview: VECTOR_PREVIEW,
    ...extra,
  })
}

async function mount(panel = PANEL) {
  await act(async () => {
    root.render(<PanelView obj={panel} />)
  })
}

const inlineSvg = () => container.querySelector('[data-element-svg]')
const latestPng = () => {
  const url = vi.mocked(URL.createObjectURL).mock.results.at(-1)?.value
  return [...container.querySelectorAll('img')].find((img) => img.getAttribute('src') === url)!
}
async function loadCurrentPng() {
  await act(async () => {
    latestPng().dispatchEvent(new Event('load'))
  })
}

const hitLayer = () => container.querySelector('[data-authority="ready"]')

describe('chart使用普通inlineSVG/mounted/PNG几何链', () => {
  function chartPanel(): PanelObject {
    const v = chartVectors.vectors.find(v => v.expect === 'ok')!
    const chart = structuredClone({ model: v.model, binding: v.binding }) as unknown as PanelChartState
    return { ...PANEL, fileId: 'chart.svg', script: null, fileKind: 'svg', chart }
  }

  it('同chart换附件的PNG不借旧来源，迟到回包不能覆盖新来源像素/几何', async () => {
    const a = chartPanel()
    a.chartSource = { schema: 1, sourceId: a.fileId, bytesSha256: 'a'.repeat(64), sizeBytes: 100,
      sceneDigest: a.chart!.model.scene_digest }
    const b = structuredClone(a); b.chartSource!.bytesSha256 = 'b'.repeat(64)
    let finishOld!: (blob: Blob) => void
    previewPngImpl = () => new Promise(resolve => { finishOld = resolve })
    seed({ svg: null, preview: RASTER }, a)
    await mount(a)
    expect(chartSourcePng).toHaveBeenLastCalledWith(a.chartSource)
    previewPngImpl = () => Promise.resolve(new Blob(['source-B']))
    await act(async () => { seed({ svg: null, preview: RASTER }, b) })
    await mount(b)
    expect(chartSourcePng).toHaveBeenLastCalledWith(b.chartSource)
    await loadCurrentPng()
    expect(useMountedPngStore.getState().byPanel[b.id].key).toBe(renderKeyOf(b))
    await act(async () => { finishOld(new Blob(['source-A'])) })
    expect(useMountedPngStore.getState().byPanel[b.id].key).toBe(renderKeyOf(b))
    expect(exactPanelManifest(useRenderStore.getState(), b)).not.toBeNull()
  })

  it('附件缺失科学模型不能以同名普通文件显示', async () => {
    useUiStore.setState({ elementPanelId: null })
    const panel: PanelObject = { ...PANEL, chartSource: { schema: 1, sourceId: PANEL.fileId,
      bytesSha256: 'a'.repeat(64), sizeBytes: 100, sceneDigest: 'b'.repeat(64) } }
    await act(async () => { root.render(<PanelView obj={panel} />) })
    expect(container.querySelector('img')).toBeNull()
    expect(previewPng).not.toHaveBeenCalled()
  })

  it('旧附件PNG已经显示，新附件仍等待时不以同chart文件名把旧像素作为退路', async () => {
    const a = chartPanel()
    a.chartSource = { schema: 1, sourceId: a.fileId, bytesSha256: 'a'.repeat(64), sizeBytes: 100,
      sceneDigest: a.chart!.model.scene_digest }
    seed({ svg: null, preview: RASTER }, a)
    await mount(a)
    await loadCurrentPng()
    const oldUrl = latestPng().getAttribute('src')
    const b = structuredClone(a); b.chartSource!.bytesSha256 = 'b'.repeat(64)
    previewPngImpl = () => new Promise(() => {})
    await act(async () => { seed({ svg: null, preview: RASTER }, b) })
    await mount(b)
    expect([...container.querySelectorAll('img')].some((img) => img.getAttribute('src') === oldUrl)).toBe(false)
    expect(hitLayer()).toBeNull()
  })

  it('配对chart进入普通inlineSVG与命中层，已撤独立chart img分支', async () => {
    const p = chartPanel()
    seed({ svg: '<svg id="native-chart"><g id="axes_0.title"/></svg>' }, p)
    await mount(p)
    expect(inlineSvg()?.innerHTML).toContain('id="native-chart"')
    expect(hitLayer()).not.toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  it.each(['raster', 'evicted'] as const)('%s chart转发完整模型给PNG，加载同版几何后才启用命中', async mode => {
    const p = chartPanel()
    seed({ svg: null, preview: mode === 'raster' ? RASTER : VECTOR_PREVIEW, svgEvicted: mode === 'evicted' }, p)
    await mount(p)
    expect(chartPng).toHaveBeenCalledWith(p.chart)
    expect(previewPng).toHaveBeenCalledWith(p.fileId, p.overrides, expect.any(Number))
    expect(hitLayer()).toBeNull()
    await loadCurrentPng()
    expect(hitLayer()).not.toBeNull()
    expect(useMountedPngStore.getState().byPanel[p.id].key).toBe(renderKeyOf(p))
  })

  it('chart PNG缺少配对身份时不会挂图或授予位图几何', async () => {
    const p = chartPanel()
    chartPngRevision = undefined
    seed({ svg: null, preview: RASTER }, p)
    await mount(p)
    expect(chartPng).toHaveBeenCalledOnce()
    expect(container.querySelector('img')).toBeNull()
    expect(hitLayer()).toBeNull()
  })

  it('精确渲染还没有 chartRevision 时，位图即使带 revision 也不收', async () => {
    const p = chartPanel()
    // 上一变体的 manifest 能先把请求发出去；精确那一版还没落 revision
    seed({ svg: null, preview: RASTER, chartRevision: undefined }, p)
    await mount(p)
    expect(chartPng).toHaveBeenCalledOnce()
    expect(container.querySelector('img')).toBeNull()
    expect(hitLayer()).toBeNull()
  })

  it('PNG身份与配对SVG渲染不同（后端漏 render_profile 按 /1 出图）不挂图也不授予几何', async () => {
    const p = chartPanel()
    chartPngRevision = 'wrong-profile'
    seed({ svg: null, preview: RASTER }, p)
    await mount(p)
    expect(chartPng).toHaveBeenCalledOnce()
    expect(container.querySelector('img')).toBeNull()
    expect(hitLayer()).toBeNull()
  })

  it('位图与配对渲染不在同一项目时不收（document owner ≠ 活动项目）', async () => {
    try {
      const p = chartPanel()
      setCurrentProjectId('proj-A')
      seed({ svg: null, preview: RASTER, projectId: 'proj-B' }, p)
      await mount(p)
      expect(chartPng).toHaveBeenCalledOnce()
      expect(container.querySelector('img')).toBeNull()
      expect(hitLayer()).toBeNull()
      // 同项目即恢复位图与命中层
      await act(async () => { seed({ svg: null, preview: RASTER, projectId: 'proj-A' }, p) })
      await mount(p)
      await loadCurrentPng()
      expect(hitLayer()).not.toBeNull()
      expect(useMountedPngStore.getState().byPanel[p.id].key).toBe(renderKeyOf(p))
    } finally {
      setCurrentProjectId(null)
    }
  })

  it('切换同文件chart后迟到旧PNG不覆盖新chart的像素/几何身份', async () => {
    const a = chartPanel(), b = structuredClone(a)
    b.chart!.model.axes[0].xlim[1] += 10
    let finishOld!: (blob: Blob) => void
    previewPngImpl = () => new Promise(resolve => { finishOld = resolve })
    seed({ svg: null, preview: RASTER }, a)
    await mount(a)
    previewPngImpl = () => Promise.resolve(new Blob(['new-chart']))
    await act(async () => { seed({ svg: null, preview: RASTER }, b) })
    await mount(b)
    await loadCurrentPng()
    expect(useMountedPngStore.getState().byPanel[b.id].key).toBe(renderKeyOf(b))
    await act(async () => { finishOld(new Blob(['old-chart'])) })
    expect(useMountedPngStore.getState().byPanel[b.id].key).toBe(renderKeyOf(b))
    expect(exactPanelManifest(useRenderStore.getState(), b)).not.toBeNull()
    expect(container.firstElementChild?.getAttribute('data-display-key')).toBe(diagnosticHash(renderKeyOf(b)))
  })
})

describe('PanelView：三档预览表示法', () => {
  it('vector：编辑态内联 SVG（今天的行为，一字不改）', async () => {
    seed({ svg: '<svg id="v"/>' })
    await mount()

    expect(inlineSvg()?.innerHTML).toContain('id="v"')
    expect(hitLayer()).not.toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  it('hybrid：有 SVG 就照旧内联（混合产物仍然是一份 SVG）', async () => {
    seed({ svg: '<svg id="h"/>', preview: HYBRID })
    await mount()

    expect(inlineSvg()?.innerHTML).toContain('id="h"')
    expect(hitLayer()).not.toBeNull()
  })

  it('raster：画布走位图，**命中层照旧在**', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()

    // 一个 dangerouslySetInnerHTML 都没有——这正是不变量 3 要的结果
    expect(inlineSvg()).toBeNull()
    const img = latestPng()
    expect(img?.getAttribute('src')).toBe('blob:mock/1')
    // 位图按**这个面板自己的 patches** 出（状态中立的既有链路）
    expect(previewPng).toHaveBeenCalledWith('Fig1.pdf', PANEL.overrides, expect.any(Number))

    await loadCurrentPng()
    // 「显示降级 ≠ 关闭语义编辑」：命中层在、且拿得到几何权威
    expect(hitLayer()).not.toBeNull()
    expect(container.querySelector('[data-authority="syncing"]')).toBeNull()
  })

  it('evicted：payload 被内存预算清掉，画法与 raster 同一档，命中层照旧在', async () => {
    // 这一版画出来过（manifest / rev / lastPatches 都在），只是它的 SVG 被
    // `SVG_RECENT_BUDGET_*` 收走了（issue #181 Session 04）。**成因不同，
    // 显示策略相同**——绝不能出现「manifest 有、画面无」。
    seed({ svg: null, svgBytes: 0, svgEvicted: true, preview: VECTOR_PREVIEW })
    await mount()

    expect(inlineSvg()).toBeNull()
    expect(latestPng().getAttribute('src')).toBe('blob:mock/1')
    expect(previewPng).toHaveBeenCalledWith('Fig1.pdf', PANEL.overrides, expect.any(Number))
    await loadCurrentPng()
    // 几何权威一个字都不放松（不变量 4）
    expect(hitLayer()).not.toBeNull()
    // 诊断上诚实地说「挂的就是这一版」，而不是 fallback 到别的变体
    expect(container.firstElementChild?.getAttribute('data-display')).toBe('evicted')
  })

  it('退回窗口里表示法跟着 SVG 走：raster 面板不闪一下矢量图', async () => {
    // 用户刚改完一个值：**自己这一版还没画出来**（新键，没有 manifest），
    // 画布退回该文件最近画好的那份——而那份是 raster。
    //
    // `mergeRender` 里表示法不跟着 SVG 走的话，这里拿到的是自己那份的默认值
    // （vector）：PanelView 于是既不内联 SVG（根本没有）、又不取引擎位图，
    // 退到磁盘原图——用户看到的是**没有任何编辑的那张图**闪一下。
    const other = { ...PANEL, overrides: [] } as unknown as PanelObject
    useRenderStore.getState().patch(renderKeyOf(other), {
      fileId: PANEL.fileId,
      manifest: MANIFEST,
      rev: 3,
      status: 'ready',
      lastPatches: '[]',
      svg: null,
      preview: RASTER,
    })
    useRenderStore.setState((s) => ({ latest: { ...s.latest, [PANEL.fileId]: renderKeyOf(other) } }))
    // 自己那一版只排了队，还没有结果
    useRenderStore.getState().patch(renderKeyOf(PANEL), {
      fileId: PANEL.fileId,
      status: 'rendering',
      wantPatches: JSON.stringify(PANEL.overrides),
    })
    await mount()

    expect(inlineSvg()).toBeNull()
    // 位图照旧在取（画布继续显示上一张 raster 预览），没有退到磁盘原图
    expect(previewPng).toHaveBeenCalled()
  })

  it('raster 面板不许拿同文件另一个变体的矢量 SVG 冒充自己', async () => {
    const other = { ...PANEL, overrides: [] } as unknown as PanelObject
    useRenderStore.getState().patch(renderKeyOf(other), {
      fileId: PANEL.fileId,
      manifest: MANIFEST,
      rev: 1,
      status: 'ready',
      lastPatches: '[]',
      svg: '<svg id="stale"/>',
      preview: VECTOR_PREVIEW,
    })
    useRenderStore.setState((s) => ({ latest: { ...s.latest, [PANEL.fileId]: renderKeyOf(other) } }))
    seed({ svg: null, preview: RASTER })
    await mount()

    expect(container.innerHTML).not.toContain('id="stale"')
    expect(inlineSvg()).toBeNull()
  })

  it('raster：画布说得出「挂的是这一版自己的图」', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()

    // fallback = 挂着**别人**的图（几何交互停摆）；raster = 挂着自己的，只是画法不同。
    // 诊断与 e2e 都读这个属性，报错就是报错。
    expect(container.querySelector('[data-display]')?.getAttribute('data-display')).toBe('raster')
  })

  it('raster：角标解释一次，不弹对话框、不责怪用户', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()

    const hint = container.querySelector('[data-badge-hint]') as HTMLElement | null
    expect(hint?.title).toContain('导出质量')
    expect(hint?.title).not.toContain('太大') // 不责怪用户
    expect(hint?.parentElement?.textContent).toContain('低内存编辑预览')
  })

  it('raster 角标不许吃掉画布的指针事件', async () => {
    // 角标画在面板左上角，而 raster 这一档**整个编辑期间常驻**——图内标题
    // 常常就在那儿。既有角标全是 pointer-events-none；带 tooltip 的那一档
    // 只有 ⓘ 那一小块把指针事件收回来，角标本体不许收。
    // （真浏览器实测撞见过：整枚角标接指针事件时，标题点不中。）
    seed({ svg: null, preview: RASTER })
    await mount()

    const hint = container.querySelector('[data-badge-hint]') as HTMLElement
    const badge = hint.parentElement as HTMLElement
    expect(badge.className).not.toContain('pointer-events-auto')
    expect(hint.className).toContain('pointer-events-auto')
    // 最外层那一格照旧完全透明
    const wrap = badge.parentElement as HTMLElement
    expect(wrap.className).toContain('pointer-events-none')
  })

  it('渲染态里根本没有 preview 字段：按 vector 走，不许崩', async () => {
    // **`seed()` 会填上 `VECTOR_PREVIEW`，所以它造不出这个形状。** 类型上
    // `preview` 是必填，但类型只活在编译期——老用例、老持久化状态、跨版本的
    // store 都能 `setState` 出一个没有它的 `PanelRender`。
    // 实测：`render?.preview.mode` 的可选链只保护 `render`，那时不是"按
    // vector 解读"，是当场 TypeError（#192 的角标用例正是这么被打红的）。
    useRenderStore.getState().patch(renderKeyOf(PANEL), {
      fileId: PANEL.fileId,
      manifest: MANIFEST,
      rev: 3,
      status: 'ready',
      lastPatches: JSON.stringify(PANEL.overrides),
      svg: '<svg id="nopreview"/>',
      preview: undefined as never, // ← 字段整个不在
    })
    await mount()

    expect(inlineSvg()?.innerHTML).toContain('id="nopreview"')
    expect(container.querySelector('img')).toBeNull()
  })

  it('老后端不返回 preview：行为与从前逐字节相同', async () => {
    // `EMPTY.preview` 就是 VECTOR_PREVIEW——这条钉的是「加字段协议没有把
    // 旧路径改掉」，而不是某个新分支好用
    seed({ svg: '<svg id="legacy"/>' })
    await mount()

    expect(inlineSvg()?.innerHTML).toContain('id="legacy"')
  })
})

/* -------------------------------------------------------------------------- */
/*  非编辑态：画布不许静默挂磁盘原图（预览与编辑结果不一致缺陷家族）              */
/* -------------------------------------------------------------------------- */

/**
 * 用户报的缺陷形状：面板有图内修改，画布预览却显示磁盘原图（脚本原值），
 * 双击进编辑显示的才是 override 之后的样子——两者不一致，而且**不吵**。
 * 这里钉三件事：
 *   1. 引擎位图没落地时优先挂这一版自己的 SVG，不退磁盘原图；
 *   2. 确实只能挂磁盘原图时，「近似预览」角标必须出现；
 *   3. 取图失败后，上一变体的位图不许继续冒充当前变体。
 */
describe('非编辑态：画布不许静默挂磁盘原图', () => {
  beforeEach(() => {
    useUiStore.setState({ elementPanelId: null }) // 非编辑态：缺陷只在这里显现
  })

  afterEach(() => {
    useAssetStore.setState({ byId: {}, panels: [], loaded: false })
  })

  it('打开画布时先画好的副本不能替换仍在等待的另一张图', async () => {
    const doc = useDocumentStore.getState().doc
    const sibling = { ...PANEL, id: 'sibling', overrides: [{ gid: 'title', prop: 'fontsize', value: 30 }] }
    try {
      useDocumentStore.setState({ doc: { ...doc, objects: [PANEL, sibling] } })
      seedExactRender(sibling, MANIFEST, { svg: '<svg id="sibling"/>' })
      useRenderStore.getState().patch(renderKeyOf(PANEL), {
        fileId: PANEL.fileId, wantPatches: JSON.stringify(PANEL.overrides),
      })
      await mount()
      expect(inlineSvg()).toBeNull()
      expect(container.textContent).toContain('近似预览')
      expect(previewPng).not.toHaveBeenCalled()
      await act(async () => seedExactRender(PANEL, MANIFEST, { rev: 2 }))
      expect(previewPng).toHaveBeenCalledTimes(1)
      expect(latestPng().getAttribute('src')).toBe('blob:mock/1')
    } finally {
      await act(async () => useDocumentStore.setState({ doc }))
    }
  })

  it('退路变化时不重复取当前面板的 PNG，也不能把借来的几何当作配对清单', async () => {
    const other = (rev: number) => seedExactRender({
      ...PANEL, id: 'other-' + rev, overrides: [{ gid: 'title', prop: 'fontsize', value: rev + 20 }],
    }, { ...MANIFEST, stem: 'other-' + rev }, { rev })
    useRenderStore.getState().patch(renderKeyOf(PANEL), {
      fileId: PANEL.fileId, wantPatches: JSON.stringify(PANEL.overrides),
    })
    other(1)
    await mount()
    const before = previewPng.mock.calls.length
    expect(before).toBe(1)
    for (const rev of [2, 3, 4]) await act(async () => other(rev))
    expect(previewPng).toHaveBeenCalledTimes(before)
    expect(useMountedPngStore.getState().byPanel[PANEL.id]?.source ?? null).toBeNull()

    await act(async () => seedExactRender(PANEL, MANIFEST, { rev: 5 }))
    await loadCurrentPng()
    expect(previewPng).toHaveBeenCalledTimes(before + 1)
    expect(previewPng).toHaveBeenLastCalledWith(PANEL.fileId, PANEL.overrides, expect.any(Number))
    expect(useMountedPngStore.getState().byPanel[PANEL.id]).toMatchObject({ source: MANIFEST, rev: 5 })
  })

  it('baked 基线在会话中被判失效（mtime 同秒不变）：面板必须切到引擎产物', async () => {
    // PR #215 评审 P2：`needsEngine` 读的 isJustBakedBaseline 走 getState 而非
    // 订阅；`/api/panels` 的 mtime 是整数秒，外部重写落在同一秒时 mtime 订阅
    // 接不到；该变体已有 exact 渲染时 syncEngine 那一轮又零 state 变更——三条
    // 唤醒通道全哑，画布把被重写的磁盘原图当基线继续挂着。本条钉的是
    // PanelView 对 `baked_current` 的直接订阅。
    const asset = {
      id: PANEL.fileId,
      mtime: 100, // 刻意全程不变：mtime 订阅在这个场景里就是接不到
      baked_overrides: structuredClone(PANEL.overrides),
      baked_current: true,
    } as unknown as PanelInfo
    useAssetStore.setState({ byId: { [PANEL.fileId]: asset } })
    seed({ svg: '<svg id="exact"/>' }) // 该变体已有 exact 渲染（评审设定的前提）
    await mount()

    // 基线有效：文件已是那个样子，画布走磁盘原图（不取引擎位图、不内联 SVG）
    const before = container.querySelector('img')?.getAttribute('src') ?? ''
    expect(before).not.toBe('blob:mock/1')
    expect(inlineSvg()).toBeNull()

    // 外部重写产物（同一整数秒）：后端刷新后只有 baked_current 翻 false
    await act(async () => {
      useAssetStore.setState({
        byId: { [PANEL.fileId]: { ...asset, baked_current: false } as PanelInfo },
      })
    })

    // 面板必须当场切到引擎产物——blob 落地前是这一版的 SVG，落地后是位图；
    // 无论哪一档，都不再是磁盘原图
    const now = container.querySelector('img')?.getAttribute('src')
    expect(now === 'blob:mock/1' || inlineSvg() != null).toBe(true)
    expect(now).not.toBe(before)
  })

  it('引擎位图还在路上：挂这一版自己的 SVG，而不是磁盘原图', async () => {
    previewPngImpl = () => new Promise<Blob>(() => {}) // 永不落地
    seed({ svg: '<svg id="own"/>' })
    await mount()

    expect(inlineSvg()?.innerHTML).toContain('id="own"')
    // 磁盘原图（/api/render 那条 URL）一张都不挂
    expect(container.querySelector('img')).toBeNull()
  })

  it('引擎位图落地后换位图（SVG 只是待位，不是常驻）', async () => {
    seed({ svg: '<svg id="own"/>' })
    await mount()

    expect(container.querySelector('img')?.getAttribute('src')).toBe('blob:mock/1')
    expect(inlineSvg()).toBeNull()
  })

  it('什么引擎产物都没有（rev=0）：挂磁盘原图，但「近似预览」角标必须在', async () => {
    // 渲染还没排上 / 排上了还没回来的第一帧：显示可以退磁盘原图（Phase F
    // 的诚实回退），但不许一声不吭——用户会把脚本原值当成自己的修改结果
    await mount()

    expect(inlineSvg()).toBeNull()
    const img = container.querySelector('img')
    expect(img).not.toBeNull()
    expect(img?.getAttribute('src')).not.toBe('blob:mock/1')
    expect(container.textContent).toContain('近似预览')
  })

  it('素材清单已加载、这张图的原文件不在其中：角标说「原文件缺失」，不是「近似预览」（QA 10）', async () => {
    useAssetStore.setState({ byId: {}, panels: [], loaded: true })
    await mount()

    expect(container.textContent).toContain('原文件缺失')
    expect(container.textContent).not.toContain('近似预览')
  })

  it('素材清单还没加载过：不能断言文件缺失，仍是「近似预览」', async () => {
    useAssetStore.setState({ byId: {}, panels: [], loaded: false })
    await mount()

    expect(container.textContent).not.toContain('原文件缺失')
    expect(container.textContent).toContain('近似预览')
  })

  it('正在渲染时轮不到「近似预览」说话：busy 角标压过它', async () => {
    useRenderStore.getState().patch(renderKeyOf(PANEL), {
      fileId: PANEL.fileId,
      status: 'rendering',
      wantPatches: JSON.stringify(PANEL.overrides),
    })
    await mount()

    expect(container.textContent).toContain('渲染中')
    expect(container.textContent).not.toContain('近似预览')
  })

  it('取图失败且这一版没有矢量 payload：退磁盘原图 + 「近似预览」，不吞', async () => {
    previewPngImpl = () => Promise.reject(new Error('boom'))
    seed({ svg: null, preview: RASTER })
    await mount()

    expect(inlineSvg()).toBeNull()
    const img = container.querySelector('img')
    expect(img?.getAttribute('src')).not.toBe('blob:mock/1')
    expect(container.textContent).toContain('近似预览')
  })

  it('取图失败后，上一变体的位图不许冒充当前变体（退位给这一版的 SVG）', async () => {
    // 第一变体的位图成功落地
    seed({ svg: '<svg id="v1"/>' })
    await mount()
    expect(container.querySelector('img')?.getAttribute('src')).toBe('blob:mock/1')

    // 用户又改了一个值：新变体渲染成功（SVG 在），但取位图失败
    previewPngImpl = () => Promise.reject(new Error('boom'))
    const changed = {
      ...PANEL,
      overrides: [{ gid: 'title', prop: 'fontsize', value: 11 }],
    } as unknown as PanelObject
    useRenderStore.getState().patch(renderKeyOf(changed), {
      fileId: PANEL.fileId,
      manifest: MANIFEST,
      rev: 4,
      status: 'ready',
      lastPatches: JSON.stringify(changed.overrides),
      svg: '<svg id="v2"/>',
      preview: VECTOR_PREVIEW,
    })
    await act(async () => {
      root.render(<PanelView obj={changed} />)
    })

    // 挂的是新变体自己的 SVG——绝不是 v1 的位图继续顶着
    expect(inlineSvg()?.innerHTML).toContain('id="v2"')
    expect(container.querySelector('img')).toBeNull()
  })
})

/* -------------------------------------------------------------------------- */
/*  角标优先级：相邻两档同时成立时谁说了算                                       */
/* -------------------------------------------------------------------------- */

/**
 * 最终链条（#192 合入后）：
 *
 *     error → nativeState → stale → rasterEditing → runtimeBadge
 *
 * **排序缺陷唯一藏得住的地方是「相邻」。** 所以每条夹具只置要测的那一对，
 * 链上位于两者之间的每一档都刻意留空——置了中间那档，测的就变成「A vs 中间
 * 那档」，而对调 A/B 的顺序根本不改结果（#192 那边的第一版排序用例正是这么
 * 变异完还绿的）。
 *
 * 变异纪律：每条**单独**变异，只对调那一对。一次变异把三条全打红 = 夹具没
 * 隔离开，红的不是要测的那件事。
 */
describe('角标优先级：相邻两档同时成立时谁说了算', () => {
  const badgeText = () =>
    [...container.querySelectorAll('span')].map((el) => el.textContent).find((t) => t) ?? ''

  /** 一条活着的 native 会话，descriptors 指着这个面板 */
  const liveSession = (editable: boolean) => ({
    sessions: {
      s1: {
        session_id: 's1',
        state: 'running',
        editable,
        descriptors: [{ asset_id: PANEL.fileId }],
      } as never,
    },
  })

  it("'running' + raster → 说 native（两档都在，阻塞性的先说）", async () => {
    useNativeSessionStore.setState(liveSession(false))
    seed({ svg: null, preview: RASTER, stale: false }) // ← 刻意不置 stale
    await mount()

    expect(badgeText()).toBe('脚本正在运行，停下来才能编辑')
    expect(container.textContent).not.toContain('低内存编辑预览')
  })

  it("'offline' + raster → 仍说 native（这一格论证最薄，不许抽代表）", async () => {
    // `'offline'` 与 `'running'` **同为阻塞性**：`_NATIVE_STATUS` 把
    // NATIVE_SESSION_OFFLINE 与 NATIVE_SESSION_NOT_AT_BARRIER 都映射成 409，
    // `enginesession.resolve()` 在 profile=native、无活会话时也直接抛。
    // 解锁动作不同（等屏障 vs 重跑原命令），但点进图内编辑都失败。
    const runtimePanel = { ...PANEL, fileKind: 'runtime' } as unknown as PanelObject
    // **`checked: true` 不是装饰**：少了它，PanelView 挂载后的 `ensure()`
    // effect 会去查后端、落回默认的 `profile: 'safe'`，把夹具冲掉——用例照样
    // 红，但红的原因不是被测的那件事（实测撞见过，`byId` 里 profile 变成了
    // safe）。用的是产品代码自己的短路条件（`byId[id]?.checked` → 直接返回）。
    useRuntimeAssetStore.setState({
      byId: {
        [PANEL.fileId]: {
          profile: 'native',
          checked: true,
          registered: true,
          cached: true,
          status: 'fresh',
        } as never,
      },
    })
    useRenderStore.getState().patch(renderKeyOf(runtimePanel), {
      fileId: PANEL.fileId,
      manifest: MANIFEST,
      rev: 3,
      status: 'ready',
      lastPatches: JSON.stringify(runtimePanel.overrides),
      svg: null,
      preview: RASTER,
      stale: false, // ← 刻意不置 stale
    })
    await act(async () => {
      root.render(<PanelView obj={runtimePanel} />)
    })

    expect(badgeText()).toMatch(/^(运行已结束|重新运行)$/)
    expect(container.textContent).not.toContain('低内存编辑预览')
  })

  it('stale + raster → 说 stale（native 挪走之后 raster 的新上游邻居）', async () => {
    // #192 把 nativeState 从 stale 后面挪到了前面，raster 的上游邻居于是从
    // native 变成了 stale。**原本「两格各钉一条」的设计一条都碰不到这个新对。**
    seed({ svg: null, preview: RASTER, stale: true }) // ← 刻意不置 native
    await mount()

    expect(badgeText()).toBe('脚本已更新')
    expect(container.textContent).not.toContain('低内存编辑预览')
  })
})

/**
 * 性能探针（ADR 0075；#504 评审 P1）：位图这一格没有「SVG 换进 DOM」那一刻，
 * 松手 → 图落定必须量到**这一版自己的位图加载完**。否则分析器拿 `applied`
 * 当落定，取图、解码、换图整段被漏掉——而 raster 恰恰是探针最该量的大图。
 *
 * 主语：探针那条渲染记录的 `painted`（真 `perf/core`，不 mock），按渲染键认。
 * 反证：把 PanelView 里 `onLoad={… perfRenderPainted …}` 拿掉 → 「加载完」那条红；
 * 把 `pngBlob.variant === variantNow` 那一项拿掉 → 「上一变体」那条红；把 `pngBlob.rev === renderRev`
 * 那一项拿掉 → 「上一 rev」那条红（提交前手工跑过）。
 */
describe('性能探针：位图这一格的「图落定」', () => {
  afterEach(() => {
    perfStop()
  })

  /** 探针开着，这个键的渲染已经写进 store（applied），等着上屏 */
  function recordApplied(obj: PanelObject): void {
    const h = perfRenderBegin(renderKeyOf(obj), obj.overrides.length)
    perfRenderResponse(h, true, {})
    perfRenderApplied(h)
  }

  const fireLoad = async (img: Element) => {
    await act(async () => {
      img.dispatchEvent(new Event('load'))
    })
  }

  it('raster：位图加载完才算落定，之前不算', async () => {
    expect(perfStart()).toBe(true)
    seed({ svg: null, preview: RASTER })
    recordApplied(PANEL)
    await mount()

    const img = latestPng()
    expect(img.getAttribute('src')).toBe('blob:mock/1')
    const r = perfStop()!.renders[0]
    // 位图已经取回来了，但还没加载完：不许提前收口
    expect(r.applied).not.toBeNull()
    expect(r.painted).toBeNull()
  })

  it('raster：这一版自己的位图加载完 → painted 落在 applied 之后', async () => {
    expect(perfStart()).toBe(true)
    seed({ svg: null, preview: RASTER })
    recordApplied(PANEL)
    await mount()

    await fireLoad(latestPng())
    const r = perfStop()!.renders[0]
    expect(r.painted).not.toBeNull()
    expect(r.painted!).toBeGreaterThanOrEqual(r.applied!)
    // 分析器靠它把这段说成「取位图 + 解码」，而不是 innerHTML
    expect(r.painted_via).toBe('png')
  })

  it('上一变体的位图（新图还在路上时的替身）加载完，不算这一版落定', async () => {
    seed({ svg: null, preview: RASTER })
    await mount() // 旧变体的位图已经挂上
    await loadCurrentPng()
    const img = latestPng()
    expect(img.getAttribute('src')).toBe('blob:mock/1')

    // 用户改了一下：新变体的渲染已写进 store，它的位图永不落地
    const next = { ...PANEL, overrides: [{ gid: 'title', prop: 'fontsize', value: 12 }] } as PanelObject
    previewPngImpl = () => new Promise<Blob>(() => {})
    // rev 刻意不变：只让「变体」这一项把它挡下（rev 那一项另有一条）
    useRenderStore.getState().patch(renderKeyOf(next), {
      fileId: next.fileId,
      manifest: MANIFEST,
      rev: 3,
      status: 'ready',
      lastPatches: JSON.stringify(next.overrides),
      preview: RASTER,
    })
    expect(perfStart()).toBe(true)
    recordApplied(next)
    await act(async () => {
      root.render(<PanelView obj={next} />)
    })
    // 画布上仍暂挂着上一变体那张：它此刻加载完，也不是新变体上屏
    expect(latestPng().getAttribute('src')).toBe('blob:mock/1')
    await fireLoad(latestPng())
    expect(perfStop()!.renders[0].painted).toBeNull()
  })

  it('同一变体的上一 rev 那张（新一版渲染后重取还在路上）加载完，不算这一版落定', async () => {
    seed({ svg: null, preview: RASTER })
    await mount() // rev 3 的位图已经挂上
    await loadCurrentPng()
    expect(latestPng().getAttribute('src')).toBe('blob:mock/1')

    // 同一变体重新渲染了一版（rev 4，比如脚本改了）：按 rev 重取的位图永不落地
    previewPngImpl = () => new Promise<Blob>(() => {})
    expect(perfStart()).toBe(true)
    await act(async () => {
      seed({ svg: null, preview: RASTER, rev: 4 })
      recordApplied(PANEL)
    })
    expect(latestPng().getAttribute('src')).toBe('blob:mock/1')
    await fireLoad(latestPng())
    expect(perfStop()!.renders[0].painted).toBeNull()
  })
})


describe('PNG geometry is paired with the image that loaded', () => {
  const exact = (panel = PANEL) => exactPanelManifest(useRenderStore.getState(), panel)
  const alternate = () => ({ ...MANIFEST, elements: MANIFEST.elements.map((e) => ({
    ...e, anchor: [0.6, 0.2], bbox: [0.4, 0.1, 0.4, 0.08],
  })) } as Manifest)

  it.each(['raster', 'evicted'] as const)('%s waits for the paired image, then uses its geometry', async (mode) => {
    pngManifest = alternate()
    seed({ svg: null, preview: mode === 'raster' ? RASTER : VECTOR_PREVIEW, svgEvicted: mode === 'evicted' })
    await mount()
    expect(exact()).toBeNull()
    expect(hitLayer()).toBeNull()
    await loadCurrentPng()
    expect(exact()).toBe(pngManifest)
    expect(exact()).not.toBe(MANIFEST)
    expect(hitLayer()).not.toBeNull()
  })

  it('a higher bucket replaces geometry only when that new bitmap loads', async () => {
    let serial = 0
    URL.createObjectURL = vi.fn(() => `blob:mock/${++serial}`)
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    expect(exact()).toBe(MANIFEST)
    const initialBucket = previewPng.mock.calls[0][2]
    pngManifest = alternate()
    await act(async () => { useViewportStore.setState({ zoom: 4 }) })
    expect(previewPng.mock.calls.at(-1)![2]).toBeGreaterThan(initialBucket)
    expect(exact()).toBeNull()
    await loadCurrentPng()
    expect(exact()).toBe(pngManifest)
  })

  it('same patches with a new revision cannot use the previous bitmap geometry', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    previewPngImpl = () => new Promise<Blob>(() => {})
    await act(async () => { seed({ svg: null, preview: RASTER, rev: 4 }) })
    expect(exact()).toBeNull()
    await loadCurrentPng()
    expect(exact()).toBeNull()
  })

  it('a cached identical URL is re-paired with the new revision manifest', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    pngManifest = alternate()
    await act(async () => { seed({ svg: null, preview: RASTER, rev: 4 }) })
    expect(exact()).toBe(pngManifest)
    expect(useMountedPngStore.getState().byPanel[PANEL.id].rev).toBe(4)
  })

  it('eviction recovery restores SVG geometry and removes the bitmap authority', async () => {
    pngManifest = alternate()
    seed({ svg: null, preview: VECTOR_PREVIEW, svgEvicted: true })
    await mount()
    await loadCurrentPng()
    expect(exact()).toBe(pngManifest)
    await act(async () => { seed({ svg: '<svg id="recovered"/>', svgEvicted: false }) })
    expect(inlineSvg()?.innerHTML).toContain('recovered')
    expect(exact()).toBe(MANIFEST)
    expect(useMountedPngStore.getState().byPanel[PANEL.id]).toBeUndefined()
  })
  it('replacing a file under the same panel/revision cannot pair the old bitmap', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    const previous = latestPng()
    let resolveNew!: (value: Blob) => void
    previewPngImpl = () => new Promise<Blob>(resolve => { resolveNew = resolve })
    const other = { ...PANEL, fileId: 'Other.pdf' }
    useRenderStore.getState().patch(renderKeyOf(other), {
      fileId: other.fileId, manifest: MANIFEST, rev: 3, status: 'ready',
      lastPatches: JSON.stringify(other.overrides), preview: RASTER,
    })
    await act(async () => { root.render(<PanelView obj={other} />) })
    expect(exact(other)).toBeNull()
    expect(previous.isConnected).toBe(false)
    await act(async () => previous.dispatchEvent(new Event('load')))
    expect(exact(other)).toBeNull()
    await act(async () => resolveNew(new Blob(['other'])))
    expect(latestPng()).not.toBe(previous)
    expect(exact(other)).toBeNull()
    await loadCurrentPng()
    expect(exact(other)).toBe(pngManifest)
  })

  it('a rebuilt worker reusing key/revision must fetch and load the new response', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    previewPngImpl = () => new Promise<Blob>(() => {})
    await act(async () => { seed({ svg: null, preview: RASTER, manifest: { ...MANIFEST } }) })
    expect(previewPng).toHaveBeenCalledTimes(2)
    expect(exact()).toBeNull()
    await loadCurrentPng()
    expect(exact()).toBeNull()
  })

  it('failed decoding cannot keep geometry for the unavailable bitmap', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    await act(async () => {
      latestPng().dispatchEvent(new Event('error'))
    })
    expect(exact()).toBeNull()
  })

  it('element lists use the loaded PNG tick set without replacing the canonical render', async () => {
    pngManifest = alternate()
    const Display = () => {
      const m = usePanelDisplayManifest(PANEL)
      return <output>{JSON.stringify(m?.elements[1].anchor)}</output>
    }
    seed({ svg: null, preview: RASTER })
    await act(async () => { root.render(<><PanelView obj={PANEL} /><Display /></>) })
    await loadCurrentPng()
    expect(container.querySelector('output')?.textContent).toBe('[0.6,0.2]')
    expect(useRenderStore.getState().byKey[renderKeyOf(PANEL)].manifest).toBe(MANIFEST)
  })

  it('returning from SVG to the same URL waits for the newly mounted image to load', async () => {
    seed({ svg: null, preview: RASTER })
    await mount()
    await loadCurrentPng()
    await act(async () => { seed({ svg: '<svg/>', preview: VECTOR_PREVIEW }) })
    expect(exact()).toBe(MANIFEST)
    await act(async () => { seed({ svg: null, preview: RASTER }) })
    expect(exact()).toBeNull()
    await loadCurrentPng()
    expect(exact()).toBe(MANIFEST)
  })

  it('an aborted old response cannot replace a newer revision image or geometry', async () => {
    let finishOld!: (blob: Blob) => void
    previewPngImpl = () => new Promise<Blob>((resolve) => { finishOld = resolve })
    seed({ svg: null, preview: RASTER })
    await mount()
    previewPngImpl = () => Promise.resolve(new Blob(['new']))
    pngManifest = alternate()
    await act(async () => { seed({ svg: null, preview: RASTER, rev: 4 }) })
    await loadCurrentPng()
    const current = exact()
    await act(async () => { finishOld(new Blob(['old'])) })
    expect(exact()).toBe(current)
    expect(useMountedPngStore.getState().byPanel[PANEL.id].rev).toBe(4)
  })

})
