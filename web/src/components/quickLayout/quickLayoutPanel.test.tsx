/**
 * 一键排版格子版面板：打开 → 推荐版先出、其余逐个补 → 改选项（旧结果淡出、旧任务丢掉）→ 排不下 / 某个候选失败 /
 * 全部失败 → 键盘 → 应用一次提交、撤销一次还原；组件不支持时原样直接排。后端只在这里打桩。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { QuickLayoutCandidateMeta, QuickLayoutGridList, QuickLayoutGridResult } from '@/lib/api'
import type { PanelObject } from '@/types/document'

const gridAvailable = vi.fn<() => Promise<boolean>>()
const gridList = vi.fn<(...a: unknown[]) => Promise<QuickLayoutGridList>>()
const gridCandidate = vi.fn<(job: string, id: string, signal: AbortSignal) => Promise<QuickLayoutGridResult>>()
const gridCancel = vi.fn()
const preview = vi.fn(async () => new Blob(['png']))
const plan = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  quickLayoutGridAvailable: () => gridAvailable(),
  quickLayoutGridList: (...a: unknown[]) => gridList(...a),
  quickLayoutGridCandidate: (job: string, id: string, signal: AbortSignal) => gridCandidate(job, id, signal),
  quickLayoutGridCancel: (job: string) => gridCancel(job),
  fetchLayoutPreviewPng: () => preview(),
  quickLayoutPlan: (...a: unknown[]) => plan(...a),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn(),
}))
vi.mock('@/lib/timelineCheckpoint', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/timelineCheckpoint')>()),
  takeCheckpoint: async () => null,
}))
vi.mock('@/store/renderStore', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderStore')>()),
  exactPanelManifest: (_s: unknown, p: PanelObject) => ({ stem: p.id, size_mm: [80, 60], elements: [] }),
}))

import { TooltipProvider } from '@/components/ui/Tooltip'
import { literal } from '@/i18n'
import { runUndoRedo } from '@/hooks/useKeyboard'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { closeQuickLayoutGrid, previewDocOf, startQuickLayout, useQuickLayoutGridStore } from '@/store/quickLayoutGridStore'
import { useQuickLayoutStore } from '@/store/quickLayoutActions'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { duplicateSelected } from '@/store/actions'
import { requestRender } from '@/store/renderScheduler'
import { handleCopyEvent, handlePasteEvent } from '@/lib/clipboard'
import { normalizeLayout } from '@/lib/migrate'
import { oldProject } from '@/test/oldProject'
import { arrange } from './arrange'
import { candidateName } from './candidateText'
import type { LayoutCandidate } from './types'
import { QuickLayoutPanel } from './QuickLayoutPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
class SizedResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = SizedResizeObserver as unknown as typeof ResizeObserver
// jsdom 不做布局：给候选区一个尺寸
Object.defineProperty(HTMLElement.prototype, 'offsetWidth', { configurable: true, get: () => 1000 })
Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, get: () => 700 })
let urls = 0
URL.createObjectURL = () => `blob:${++urls}`
const revoked: string[] = []
URL.revokeObjectURL = (u) => void revoked.push(u)

const panel = (id: string, x: number): PanelObject =>
  ({
    id,
    type: 'panel',
    x,
    y: 10,
    w: 80,
    h: 60,
    fileId: `f_${id}`,
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    script: 'fig.py',
    overrides: [],
  }) as unknown as PanelObject

const meta = (id: string, patch: Partial<QuickLayoutCandidateMeta> = {}): QuickLayoutCandidateMeta => ({
  id,
  name_code: 'columns',
  columns: 2,
  rows: 1,
  recommended: id === 'g1',
  renumber: false,
  page: { w: 180, h: 80 },
  ...patch,
})
const METAS = [meta('g1'), meta('g2', { name_code: 'one_row', columns: 5 }), meta('g3', { name_code: 'grouped', renumber: true })]
const listOf = (job: string, candidates = METAS, extra: Record<string, unknown> = {}): QuickLayoutGridList => ({
  ok: true,
  job,
  candidates: candidates.map((c) => ({ ...c })),
  ignored_options: [],
  reason: null,
  ...extra,
})
const resultOf = (id: string): QuickLayoutGridResult => ({
  ok: true,
  candidate: { ...(METAS.find((c) => c.id === id) ?? meta(id)) },
  result: {
    ok: true,
    panels: [
      { key: 'p1', patches: [{ gid: 'figure', prop: 'size_mm', value: [85, 60] }], box: [2, 2, 85, 60], layout_aspects: ['ax0'] },
      { key: 'p2', patches: [{ gid: 'figure', prop: 'size_mm', value: [85, 60] }], box: [90, 2, 85, 60] },
    ],
    labels: [],
    notes: [],
    spec_changes: [],
    page: { w: 177, h: 64 },
    grid: null,
    replay_required: false,
  },
})

/** 一个手动放行的请求 */
function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

let root: Root
const q = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector<T>(sel)
const all = (sel: string) => Array.from(document.querySelectorAll<HTMLElement>(sel))
const cards = () => all('[data-layout-candidate]')
const card = (id: string) => q(`[data-layout-candidate="${id}"]`)!
const apply = () => q<HTMLButtonElement>('[data-layout-apply]')!
const flush = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))))
const key = (el: Element, k: string) => act(async () => void el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })))
const doc = () => useDocumentStore.getState().doc

async function open() {
  await act(async () => void (await startQuickLayout()))
  await flush()
}

beforeEach(async () => {
  localStorage.clear()
  vi.clearAllMocks()
  revoked.length = 0
  gridAvailable.mockResolvedValue(true)
  gridList.mockImplementation(async () => listOf('j1'))
  gridCandidate.mockImplementation(async (_job, id) => resultOf(id))
  plan.mockReset()
  plan.mockResolvedValue({ ok: false, code: 'not_converged' })
  useSelectionStore.getState().clear()
  useQuickLayoutStore.setState({ busy: false })
  useQuickLayoutGridStore.setState({ available: null })
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_ql_grid')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push(panel('p1', 10), panel('p2', 100))
  })
  const host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () =>
    root.render(
      <TooltipProvider>
        <QuickLayoutPanel />
      </TooltipProvider>,
    ),
  )
})

afterEach(async () => {
  await act(async () => {
    closeQuickLayoutGrid()
    root.unmount()
  })
  document.body.innerHTML = ''
})

describe('放开过比例的轴（layoutAspects）', () => {
  const aspectsOf = () => doc().objects.flatMap((o) => (o.type === 'panel' ? [o.layoutAspects] : []))

  it('应用写进文档；撤销 / 重做、复制、粘贴、存盘重开都不丢', async () => {
    await open()
    await act(async () => apply().click())
    expect(aspectsOf()).toEqual([['ax0'], undefined])
    await act(async () => runUndoRedo(false))
    expect(aspectsOf()).toEqual([undefined, undefined])
    await act(async () => runUndoRedo(true))
    expect(aspectsOf()).toEqual([['ax0'], undefined])

    await act(async () => {
      useSelectionStore.getState().set(['p1'])
      duplicateSelected()
    })
    expect(aspectsOf()).toEqual([['ax0'], undefined, ['ax0']])

    // 粘贴前要认得出图的来源
    useAssetStore.setState({ byId: { f_p1: { id: 'f_p1' } } as unknown as ReturnType<typeof useAssetStore.getState>['byId'] })
    let clip = ''
    const event = () =>
      ({
        target: document.body,
        preventDefault: () => {},
        clipboardData: { files: [], items: [], setData: (_: string, v: string) => (clip = v), getData: (t: string) => (t === 'text/plain' ? clip : '') },
      }) as unknown as ClipboardEvent
    await act(async () => {
      useSelectionStore.getState().set(['p1'])
      handleCopyEvent(event())
      handlePasteEvent(event())
    })
    expect(aspectsOf()).toEqual([['ax0'], undefined, ['ax0'], ['ax0']])

    // 存盘 = 项目正文的 JSON；重开走打开排版同一条读取路径
    const saved = JSON.parse(JSON.stringify(useDocumentStore.getState().buildProject()))
    await act(async () => {
      await useDocumentStore.getState().switchDocument(oldProject(), 'd_ql_other')
    })
    await act(async () => {
      await useDocumentStore.getState().switchDocument(normalizeLayout(saved, 'x'), 'd_ql_reopen')
    })
    expect(aspectsOf()).toEqual([['ax0'], undefined, ['ax0'], ['ax0']])
  })
})

describe('组件不支持格子版', () => {
  it('不开面板，走原来的直接排版', async () => {
    gridAvailable.mockResolvedValue(false)
    plan.mockResolvedValue({ ok: false, code: 'unavailable' })
    await open()
    expect(q('[data-dialog="quick-layout"]')).toBeNull()
    expect(plan).toHaveBeenCalledTimes(1)
    expect(gridList).not.toHaveBeenCalled()
  })
})

describe('打开与出图', () => {
  it('清单回来前是占位块，没有说明文字，应用不可点', async () => {
    const list = deferred<QuickLayoutGridList>()
    gridList.mockReturnValue(list.promise)
    await open()
    expect(all('[data-layout-skeletons] [data-layout-skeleton]')).toHaveLength(4)
    expect(q('[data-layout-candidates]')!.textContent).toBe('')
    expect(apply().disabled).toBe(true)
    expect(doc().objects).toHaveLength(2)
  })

  it('推荐版先出、可应用，其余逐个补', async () => {
    const second = deferred<QuickLayoutGridResult>()
    gridCandidate.mockImplementation(async (_job, id) => (id === 'g1' ? resultOf(id) : second.promise))
    await open()
    expect(cards()).toHaveLength(3)
    expect(card('g1').querySelector('img')).not.toBeNull()
    expect(card('g2').querySelector('[data-layout-skeleton]')).not.toBeNull()
    expect(card('g1').getAttribute('aria-pressed')).toBe('true')
    expect(apply().disabled).toBe(false)
    expect(gridCandidate).toHaveBeenCalledTimes(2)
    second.resolve(resultOf('g2'))
    await flush()
    expect(card('g2').querySelector('img')).not.toBeNull()
  })

  it('名称、小字与读屏名称', async () => {
    await open()
    expect(card('g1').getAttribute('aria-label')).toBe('两列，推荐，页面高 64 mm')
    expect(card('g2').textContent).toContain('五图一行')
    expect(card('g3').textContent).toContain('同类图放一起')
    expect(card('g3').textContent).toContain('重编序号')
  })

  it('图内改过、带着渲染存档的图：出预览时不带旧存档，文档里那份不动', async () => {
    const snapshot = { receiptId: 'r' } as unknown as PanelObject['figureSnapshot']
    const source = structuredClone(doc())
    Object.assign(source.objects[0], { figureSnapshot: snapshot })
    const res = resultOf('g1')
    if (!res.ok) throw new Error('unreachable')
    const preview = previewDocOf(source, res.result)
    expect((preview.objects[0] as PanelObject).figureSnapshot).toBeUndefined()
    expect((source.objects[0] as PanelObject).figureSnapshot).toEqual(snapshot)
  })

  it('出图回包改了版式：名称按回包的更新', async () => {
    gridCandidate.mockImplementation(async (_job, id) => {
      const res = resultOf(id)
      if (res.ok && id === 'g2') res.candidate = meta('g2', { name_code: 'columns', columns: 3, rows: 2, recommended: true })
      return res
    })
    await open()
    expect(card('g2').textContent).toContain('三列')
    expect(card('g2').textContent).not.toContain('五图一行')
    // 「推荐」以清单为准
    expect(card('g2').textContent).not.toContain('推荐')
  })

  it('某个候选失败就不列，其余照出', async () => {
    gridCandidate.mockImplementation(async (_job, id) => (id === 'g2' ? { ok: false, code: 'not_converged' } : resultOf(id)))
    await open()
    expect(cards().map((c) => c.dataset.layoutCandidate)).toEqual(['g1', 'g3'])
  })

  it('全部失败、原来的排法也不行：收起面板，文档不动', async () => {
    gridCandidate.mockResolvedValue({ ok: false, code: 'render_failed' })
    plan.mockResolvedValue({ ok: false, code: 'render_failed' })
    const before = JSON.stringify(doc())
    await open()
    expect(useQuickLayoutGridStore.getState().open).toBe(false)
    expect(JSON.stringify(doc())).toBe(before)
  })

  /** `/plan` 的回包 */
  const classicPlan = () => {
    const ok = resultOf('g1')
    if (!ok.ok) throw new Error('unreachable')
    return { ...ok.result, page: { w: 177, h: 70 } }
  }

  it('结果里带位图：只移动它，应用后不去渲染它', async () => {
    const photo = { ...panel('photo', 200), fileKind: 'raster', script: undefined } as PanelObject
    await act(async () => useDocumentStore.getState().commit(literal('放照片'), (d) => void d.objects.push(photo)))
    gridCandidate.mockImplementation(async (_job, id) => {
      const res = resultOf(id)
      if (res.ok) res.result.panels.push({ key: 'photo', patches: [], box: [2, 70, 60, 45] })
      return res
    })
    await open()
    await act(async () => apply().click())
    expect(doc().objects.find((o) => o.id === 'photo')).toMatchObject({ x: 2, y: 70, w: 60, h: 45 })
    expect(vi.mocked(requestRender).mock.calls.map((c) => c[0].id)).toEqual(['p1', 'p2'])
  })

  it.each([
    ['候选全部没排成', () => gridCandidate.mockResolvedValue({ ok: false, code: 'not_converged' })],
    ['清单为空且不是换个宽度能解决的', () => gridList.mockImplementation(async () => listOf('j1', [], { reason: 'no_fit' }))],
  ])('%s：退回原来的排法当唯一候选，不起名字，可应用', async (_, arrangeFailure) => {
    arrangeFailure()
    plan.mockResolvedValue(classicPlan())
    await act(async () =>
      useDocumentStore.getState().commit(literal('放照片'), (d) => {
        d.objects.push({ ...panel('photo', 200), fileKind: 'raster', script: undefined } as PanelObject)
      }),
    )
    const before = JSON.stringify(doc())
    await open()
    expect(cards().map((c) => c.dataset.layoutCandidate)).toEqual(['classic'])
    expect(card('classic').getAttribute('aria-label')).toBe('页面高 70 mm')
    const body = plan.mock.calls[0][0] as { panels: { key: string }[]; fixed: { key: string }[] }
    expect(body.panels.map((p) => p.key)).toEqual(['p1', 'p2'])
    expect(body.fixed.map((p) => p.key)).toEqual(['photo'])
    // 宿主据此知道这是格子版的退回路径（看不清时回失败）
    expect((body as { grid?: boolean }).grid).toBe(true)
    expect(JSON.stringify(doc())).toBe(before)
    await act(async () => apply().click())
    expect(useQuickLayoutGridStore.getState().open).toBe(false)
    expect(doc().page.h).toBeGreaterThanOrEqual(70)
    expect((doc().objects[0] as PanelObject).overrides).toHaveLength(1)
  })

  it('任务过期：无声重列一次', async () => {
    gridCandidate.mockImplementationOnce(async () => ({ ok: false, code: 'expired' }))
    await open()
    expect(gridList).toHaveBeenCalledTimes(2)
    expect(cards()).toHaveLength(3)
    expect(plan).not.toHaveBeenCalled()
  })

  it('重列后仍过期：收起面板，说通用的没排好', async () => {
    gridList.mockImplementation(async () => ({ ok: false, code: 'expired' }))
    await open()
    expect(gridList).toHaveBeenCalledTimes(2)
    expect(useQuickLayoutGridStore.getState().open).toBe(false)
    expect(JSON.stringify(useUiStore.getState().status)).toContain('quickLayoutFailed')
  })

  it.each([
    ['列候选', () => gridList.mockImplementation(async () => ({ ok: false, code: 'cancelled' }))],
    ['出候选', () => gridCandidate.mockImplementation(async () => ({ ok: false, code: 'cancelled' }))],
  ])('%s被取消：无声收起', async (_, cancelled) => {
    cancelled()
    useUiStore.setState({ status: null })
    await open()
    expect(useQuickLayoutGridStore.getState().open).toBe(false)
    expect(useUiStore.getState().status).toBeNull()
    expect(gridList).toHaveBeenCalledTimes(1)
  })

  it('对这批图不起作用的勾选项不显示', async () => {
    gridList.mockImplementation(async () => listOf('j1', METAS, { ignored_options: ['inner_reorder'] }))
    await open()
    expect(q('[data-layout-check="inner_reorder"]')).toBeNull()
    expect(q('[data-layout-check="same_size"]')).not.toBeNull()
  })
})

describe('改选项', () => {
  it('旧结果淡出且不可应用，旧任务丢掉、请求中止；新的第一张出来再换下', async () => {
    const stuck = deferred<QuickLayoutGridResult>()
    let firstSignal: AbortSignal | undefined
    gridCandidate.mockImplementation(async (job, id, signal) => {
      if (job === 'j1' && id === 'g2') {
        firstSignal = signal
        return stuck.promise
      }
      return resultOf(id)
    })
    await open()
    const next = deferred<QuickLayoutGridList>()
    gridList.mockReturnValue(next.promise)
    await act(async () => q<HTMLInputElement>('[data-layout-check="same_size"]')!.click())
    expect(firstSignal?.aborted).toBe(true)
    expect(gridCancel).toHaveBeenCalledWith('j1')
    expect(q('[data-layout-candidates]')!.getAttribute('aria-busy')).toBe('true')
    expect(q('[data-layout-candidates]')!.className).toContain('opacity-40')
    expect(apply().disabled).toBe(true)
    expect(cards()).toHaveLength(3)
    const body = gridList.mock.calls.at(-1)![0] as { options: { same_size: boolean } }
    expect(body.options.same_size).toBe(false)
    next.resolve(listOf('j2', [meta('g1')]))
    await flush()
    expect(cards()).toHaveLength(1)
    expect(q('[data-layout-candidates]')!.getAttribute('aria-busy')).toBeNull()
    expect(revoked.length).toBeGreaterThan(0)
    // 迟到的旧结果不许写进来
    stuck.resolve(resultOf('g2'))
    await flush()
    expect(cards()).toHaveLength(1)
  })
})

describe('排不下', () => {
  const emptyOnce = () => gridList.mockImplementationOnce(async () => listOf('j1', [], { reason: 'no_fit_width' }))
  const text = () => q('[data-dialog="quick-layout"]')!.textContent
  const pageWidth = (w: number) => useDocumentStore.getState().commit(literal('页宽'), (d) => void (d.page.w = w))
  const REDUCE = '当前设置排不下这些图，请减少所选的图后重试'
  const sentTarget = () => (gridList.mock.calls.at(-1)![0] as { target: string }).target

  // 默认规范：单栏 80、双栏 150
  it.each([
    ['single', 150, 'double', '当前宽度排不下这些图，可改用双栏', '改用双栏'],
    ['single', 80, 'double', '当前宽度排不下这些图，可改用双栏', '改用双栏'],
    ['double', 210, 'page', '当前宽度排不下这些图，可改用整页', '改用整页'],
    ['auto', 210, 'page', '当前宽度排不下这些图，可改用整页', '改用整页'],
    ['page', 90, 'double', '当前宽度排不下这些图，可改用双栏', '改用双栏'],
  ])('%s（页宽 %d）：给更宽一档 %s，点了按它重新列', async (from, w, to, line, button) => {
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ v: 2, target: from }))
    pageWidth(w)
    emptyOnce()
    await open()
    expect(text()).toContain(line)
    expect(q('[data-layout-apply]')).toBeNull()
    expect(q('[data-layout-widen]')!.textContent).toBe(button)
    await act(async () => q('[data-layout-widen]')!.click())
    await flush()
    expect(sentTarget()).toBe(to)
    expect(cards()).toHaveLength(3)
  })

  it.each([
    [{ target: 'auto' }, 150],
    [{ target: 'double' }, 120],
    [{ target: 'page' }, 210],
    [{ canvas: 'keep' }, 210],
  ])('%o（页宽 %d）：换不出更宽的版面，只说一句、不给按钮', async (prefs, w) => {
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ v: 2, ...prefs }))
    pageWidth(w)
    emptyOnce()
    await open()
    expect(text()).toContain(REDUCE)
    expect(q('[data-layout-widen]')).toBeNull()
    expect(q('[data-layout-apply]')).toBeNull()
  })

  it('出图与退回原排法都排不成：面板不关、不弹提示；换宽后仍不成就到头，不来回换', async () => {
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ v: 2, target: 'single' }))
    pageWidth(150)
    gridCandidate.mockResolvedValue({ ok: false, code: 'not_converged' })
    const before = structuredClone(doc().objects)
    useUiStore.setState({ status: null })
    await open()
    expect(text()).toContain('当前宽度排不下这些图，可改用双栏')
    expect(useUiStore.getState().status).toBeNull()
    await act(async () => q('[data-layout-widen]')!.click())
    await flush()
    expect(sentTarget()).toBe('double')
    expect(text()).toContain(REDUCE)
    expect(q('[data-layout-widen]')).toBeNull()
    expect(doc().objects).toEqual(before)
  })

  it.each([
    ['figure_obstacle', {}, '有元素放不下，未排版'],
    ['page_too_small', { canvas: 'keep' }, '当前画布空间不足，请尝试更宽的版面或让画布随内容调整。'],
  ])('%s：换宽度帮不上，面板留着说原来那句、不给按钮', async (code, prefs, line) => {
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ v: 2, target: 'single', ...prefs }))
    gridCandidate.mockResolvedValue({ ok: false, code } as QuickLayoutGridResult)
    plan.mockResolvedValue({ ok: false, code })
    useUiStore.setState({ status: null })
    await open()
    expect(text()).toContain(line)
    expect(q('[data-layout-widen]')).toBeNull()
    expect(q('[data-layout-apply]')).toBeNull()
    expect(useUiStore.getState().status).toBeNull()
  })

  it('page_too_small 而画布随内容：是宽度不够，照常给更宽一档', async () => {
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ v: 2, target: 'single' }))
    gridCandidate.mockResolvedValue({ ok: false, code: 'page_too_small' })
    plan.mockResolvedValue({ ok: false, code: 'page_too_small' })
    await open()
    expect(q('[data-layout-widen]')).not.toBeNull()
  })
})

describe('键盘', () => {
  it('打开后焦点在推荐版；方向键换候选，回车应用', async () => {
    await open()
    expect(document.activeElement).toBe(card('g1'))
    await key(card('g1'), 'ArrowRight')
    expect(document.activeElement).toBe(card('g2'))
    expect(card('g2').getAttribute('aria-pressed')).toBe('true')
    await key(card('g2'), 'ArrowLeft')
    await key(card('g1'), 'Enter')
    expect(useQuickLayoutGridStore.getState().open).toBe(false)
    expect(doc().page.w).toBe(177)
  })

  it('空格看大图，Esc 先退回再关闭', async () => {
    await open()
    await key(card('g1'), ' ')
    expect(q('[data-layout-zoomed]')).not.toBeNull()
    await key(q('[data-layout-zoomed]')!, 'Escape')
    expect(q('[data-layout-zoomed]')).toBeNull()
    expect(useQuickLayoutGridStore.getState().open).toBe(true)
    await key(card('g1'), 'Escape')
    expect(useQuickLayoutGridStore.getState().open).toBe(false)
  })
})

describe('应用', () => {
  it('一次提交；撤销一次还原', async () => {
    const before = JSON.stringify(doc())
    const history = useDocumentStore.getState().past.length
    await open()
    await act(async () => apply().click())
    expect(useDocumentStore.getState().past.length).toBe(history + 1)
    const p1 = doc().objects.find((o) => o.id === 'p1') as PanelObject
    expect([p1.x, p1.y]).toEqual([2, 2])
    expect(p1.layoutAspects).toEqual(['ax0'])
    await act(async () => runUndoRedo(false))
    expect(JSON.stringify(doc())).toBe(before)
  })

  it('预览期间文档改过：不套旧方案，重新列', async () => {
    await open()
    const lists = gridList.mock.calls.length
    await act(async () =>
      useDocumentStore.getState().commit(literal('挪动'), (d) => {
        d.objects[0].x = 33
      }),
    )
    await act(async () => apply().click())
    await flush()
    expect(doc().objects[0].x).toBe(33)
    expect(gridList.mock.calls.length).toBe(lists + 1)
  })
})

describe('摆法', () => {
  const page = { w: 150, h: 105 }
  it('每个候选都有非零的格子；两个候选用网格', () => {
    expect(arrange([page, page, page], 1000, 700).cells).toHaveLength(3)
    expect(arrange([page, page], 1000, 700).kind).toBe('grid')
    const four = arrange([page, page, page, page], 1000, 700)
    expect(four.cells).toHaveLength(4)
    expect(four.cells.every((c) => c.s > 0)).toBe(true)
  })

  const pages = (...list: [number, number][]) => list.map(([w, h]) => ({ w, h }))
  it('推荐版是被宽度卡住的扁页时占半个展示区宽：四个排两行两列，三个左大右两格', () => {
    const flat = pages([180, 51], [180, 151], [80, 203], [180, 51])
    const four = arrange(flat, 1056, 732)
    expect(`${four.kind}${four.cols}`).toBe('grid2')
    expect(flat[0].w * four.cells[0].s).toBeGreaterThan(1056 * 0.4)
    const three = arrange(flat.slice(0, 3), 1056, 732)
    expect(three.kind).toBe('lead')
    expect(flat[0].w * three.cells[0].s).toBeGreaterThan(1056 * 0.4)
  })
  it('照片五图在更宽或更矮的窗口下同样是两行两列', () => {
    const p5 = pages([150, 105.2], [150, 37.3], [150, 220.6], [150, 105.2])
    for (const [w, h] of [[1488, 900], [912, 570]]) expect(arrange(p5, w, h).cols).toBe(2)
  })
  it('第五版已批的四组在样稿尺寸（1440x860）下摆法不变', () => {
    const at = (list: { w: number; h: number }[]) => {
      const a = arrange(list, 1056, 696)
      return `${a.kind}${a.cols}`
    }
    expect(at(pages([150, 153.9], [150, 149.8], [150, 149.8], [150, 155.8]))).toBe('grid2') // 018
    expect(at(pages([150, 99.9]))).toBe('grid1') // 046
    expect(at(pages([150, 105.2], [150, 37.3], [150, 220.6], [150, 105.2]))).toBe('grid2') // 照片五图
    expect(at(pages([150, 124.9], [150, 36.3], [150, 36.3]))).toBe('lead2') // 四张简单图
  })
})

describe('排法代号与位图', () => {
  it('退回原有排法与不认识的代号：不起名、不标推荐，照常显示页高并可应用', async () => {
    gridList.mockResolvedValue(listOf('j1', [meta('g1', { name_code: 'classic' })]))
    gridCandidate.mockImplementation(async (_job, id) => {
      const res = resultOf(id)
      if (res.ok) res.candidate = meta(id, { name_code: 'classic' })
      return res
    })
    await open()
    expect(card('g1').textContent).toContain('64 mm')
    expect(card('g1').textContent).not.toContain('推荐')
    expect(card('g1').textContent).not.toContain('quickLayout.')
    expect(apply().disabled).toBe(false)
    expect(candidateName({ nameCode: 'something_new' } as LayoutCandidate)).toBe('')
  })

  it('位图照片参加格子版：按空覆盖发给宿主，不当固定盒子', async () => {
    useDocumentStore.getState().commit(literal('换成照片'), (d) => {
      const photo = d.objects[1] as PanelObject
      photo.fileKind = 'raster'
      delete photo.script
    })
    await open()
    const body = gridList.mock.calls[0][0] as { panels: { key: string; patches: unknown[] }[]; fixed: unknown[] }
    expect(body.panels.map((x) => x.key)).toEqual(['p1', 'p2'])
    expect(body.panels[1].patches).toEqual([])
    expect(body.fixed).toEqual([])
  })
})

describe('旋转 / 翻转 / 裁剪过的图整块参排', () => {
  const panels = () => doc().objects.filter((o): o is PanelObject => o.type === 'panel')
  const size = [{ gid: 'figure', prop: 'size_mm', value: [90, 70] }]
  const crop = { x: 0, y: 0, w: 0.5, h: 1 }

  it('按页面上看得见的框带 rigid 发出；应用只挪框，改动与变换不动，撤销一次还原', async () => {
    useDocumentStore.getState().commit(literal('变换'), (d) => {
      const [a, b] = d.objects as PanelObject[]
      Object.assign(a, { rotation: 90, w: 60, h: 80, overrides: size })
      Object.assign(b, { crop, flipH: true, w: 40 })
    })
    const before = structuredClone(panels())
    gridCandidate.mockImplementation(async (_job, id) => {
      const res = resultOf(id)
      if (res.ok && res.result.ok) {
        res.result.panels = [
          { key: 'p1', patches: size, box: [2, 2, 45, 60] },
          { key: 'p2', patches: [], box: [50, 2, 30, 45] },
        ]
      }
      return res
    })
    await open()
    const body = gridList.mock.calls[0][0] as { panels: { box: number[]; rigid?: boolean; view?: unknown }[]; fixed: unknown[] }
    expect(body.panels.map((p) => p.view)).toEqual([
      { rotation: 90, crop: null },
      { rotation: 0, crop },
    ])
    expect(body.panels.map((p) => [p.box, p.rigid])).toEqual([
      [[10, 10, 60, 80], true],
      [[100, 10, 40, 60], true],
    ])
    expect(body.fixed).toEqual([])

    await act(async () => apply().click())
    const [a, b] = panels()
    expect([a.x, a.y, a.w, a.h, a.rotation, a.overrides]).toEqual([2, 2, 45, 60, 90, size])
    expect([b.x, b.y, b.w, b.h, b.crop, b.flipH, b.overrides]).toEqual([50, 2, 30, 45, crop, true, []])
    await act(async () => runUndoRedo(false))
    expect(panels()).toEqual(before)
  })
})
