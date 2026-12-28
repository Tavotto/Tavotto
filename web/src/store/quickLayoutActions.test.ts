/**
 * 一键排版的落地（ADR 0199）：收集面板 / 固定盒子、一次 commit、标签沿用 addSubLabels 的约定、
 * 等待期间文档变了就丢弃、失败不改任何东西。后端求解不在这里（`tests/test_quicklayout*.py`），这里只桩 `quickLayoutPlan`。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { formatMessage } from '@/i18n'
import type { QuickLayoutResponse } from '@/lib/api'
import { type PanelObject, type TextObject } from '@/types/document'

const quickLayoutPlan = vi.fn()
const requestRender = vi.fn()
const takeCheckpoint = vi.fn(async () => null)
// 面板有没有精确 manifest：用例按 id 控制
const exact = new Set<string>()
const panelText = new Map<string, string>()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  quickLayoutPlan: (...a: unknown[]) => quickLayoutPlan(...a),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: (...a: unknown[]) => requestRender(...a),
}))
vi.mock('@/lib/timelineCheckpoint', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/timelineCheckpoint')>()),
  takeCheckpoint: (...a: unknown[]) => takeCheckpoint(...(a as [])),
}))
vi.mock('@/store/renderStore', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/store/renderStore')>()
  return {
    ...real,
    exactPanelManifest: (_s: unknown, p: PanelObject) => {
      if (!exact.has(p.id)) return null
      const value = panelText.get(p.id)
      const elements = value ? [{ editable: [{ prop: 'text', value }] }] : []
      return { stem: p.id, size_mm: [80, 60], elements }
    },
  }
})

import { addSubLabels, makeSubLabel } from './actions'
import { loadProfile } from '@/lib/profile'
import { CANVAS_TEXT_DEFAULT_FAMILY, effectiveCanvasFamily } from '@/lib/typography'
import { useDocumentStore } from './documentStore'
import { useRenderStore } from './renderStore'
import { runUndoRedo } from '@/hooks/useKeyboard' // 加载它 = 把「撤销」交给一键排版的胶囊
import { arrangedLayoutOf, intentLine, runQuickLayout, runQuickLayoutArrange, runQuickLayoutRatios, runQuickLayoutToWidth, useQuickLayoutStore } from './quickLayoutActions'
import { useLicenseStore } from './licenseStore'
import { setPageSize, startLayoutAutoReflow } from './actions'
import { currentSpec } from './issueFixActions'

void runUndoRedo
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'
import { useAiStore } from './aiStore'
import { useChangePlanStore } from './changePlanStore'
import { oldProject } from '@/test/oldProject'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const s = () => useDocumentStore.getState()

const panel = (id: string, partial: Partial<PanelObject> = {}): PanelObject =>
  ({
    id,
    type: 'panel',
    x: 10,
    y: 10,
    w: 80,
    h: 60,
    fileId: `f_${id}`,
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    script: 'fig.py',
    overrides: [{ gid: 'axes_0.title', prop: 'fontsize', value: 9 }],
    ...partial,
  }) as PanelObject

const seed = (...panels: PanelObject[]) => {
  s().commit(literal('放入'), (d) => {
    d.objects.push(...panels)
  })
  for (const p of panels) if (p.fileKind !== 'raster') exact.add(p.id)
}

const okPlan = (): QuickLayoutResponse => ({
  ok: true,
  panels: [
    { key: 'p1', patches: [{ gid: 'figure', prop: 'size_mm', value: [85, 60] }], box: [10, 10, 85, 60] },
    { key: 'p2', patches: [{ gid: 'figure', prop: 'size_mm', value: [85, 60] }], box: [98, 10, 85, 60] },
  ],
  labels: [
    { key: 'p1', x: 11, y: 11 },
    { key: 'p2', x: 99, y: 11 },
  ],
  notes: [],
  spec_changes: [],
  page: { w: 193, h: 80 },
  grid: { rows: 1, cols: 2, cells: { p1: [0, 0], p2: [0, 1] }, col_ratios: [1, 1], row_ratios: [1] },
  replay_required: false,
})

const statusText = () => formatMessage(useUiStore.getState().status)
const texts = () => s().doc.objects.filter((o): o is TextObject => o.type === 'text')
const lastRequest = () => quickLayoutPlan.mock.calls.at(-1)![0]

beforeEach(async () => {
  quickLayoutPlan.mockReset()
  requestRender.mockReset()
  takeCheckpoint.mockClear()
  exact.clear()
  panelText.clear()
  localStorage.clear()
  // 「改图前先给我看修改方案」开着也一样直接落地：一键排版不出卡，开关只管改图助手（ADR 0206 修订 2026-11-30）
  useAiStore.setState({ caps: { change_plan_enabled: true } as never })
  useChangePlanStore.getState().clear()
  useSelectionStore.getState().clear()
  useUiStore.getState().setStatus(null)
  await s().switchDocument(oldProject(), 'd_quick_layout')
})

describe('收集', () => {
  it('没选中 = 当前画布全部面板；有图内编辑入口（script）的进 panels，位图 / 旋转 / 翻转 / 没脚本的进 fixed', async () => {
    seed(
      panel('p1'),
      panel('p2'),
      panel('p3', { fileKind: 'raster' }),
      panel('p4', { rotation: 90 }),
      panel('p5', { flipH: true }),
      panel('p6', { script: undefined }),
    )
    exact.add('p3') // 位图即使有 manifest 也只当固定盒子
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    await runQuickLayout('double', 3)
    const body = lastRequest()
    expect(body.panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2'])
    expect(body.fixed.map((p: { key: string }) => p.key).sort()).toEqual(['p3', 'p4', 'p5', 'p6'])
    expect(body.panels[0]).toMatchObject({
      key: 'p1',
      id: 'f_p1',
      box: [10, 10, 80, 60],
      patches: [{ gid: 'axes_0.title', prop: 'fontsize', value: 9 }],
    })
    expect(body).toMatchObject({ target: 'double', gap_mm: 3, label_pt: 10 })
    expect(body.page).toMatchObject({ w: s().doc.page.w, h: s().doc.page.h })
    expect(body.profile).toBeTruthy()
  })

  it('没有多选时画布上有锁定的图：按固定处理，不进 panels、位置 / 尺寸 / overrides / 标签都不动、仍锁定', async () => {
    seed(panel('p1'), panel('p2'), panel('p3', { x: 200, locked: true }))
    const before = JSON.stringify(s().doc.objects.find((o) => o.id === 'p3'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    const body = lastRequest()
    expect(body.panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2'])
    expect(body.fixed.map((p: { key: string }) => p.key)).toEqual(['p3'])
    expect(JSON.stringify(s().doc.objects.find((o) => o.id === 'p3'))).toBe(before)
    expect((s().doc.objects.find((o) => o.id === 'p3') as PanelObject).locked).toBe(true)
  })

  it('锁定的图：把文件、改动和画布上的「(a)」一起发给后端，让新序号跳过已用的字母', async () => {
    const mark = (id: string, text: string, y: number) => ({ id, type: 'text', text, x: 201, y, w: 10, h: 5 }) as TextObject
    seed(panel('p1'), panel('p2'), panel('p3', { x: 200, locked: true }))
    s().commit(literal('t'), (d) => void d.objects.push(mark('t1', '(a)', 11), mark('t2', 'note', 20)))
    exact.delete('p3') // 前端还没有它的元素表：不知道图里有没有自带序号，请后端读
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    await runQuickLayout('double', 3)
    expect(lastRequest().fixed[0]).toMatchObject({ key: 'p3', id: 'f_p3', patches: expect.any(Array) })
    expect(lastRequest().page_labels).toEqual([{ text: '(a)', x: 201, y: 11 }])
    // 元素表里已知没有单个字母的文字：不多渲一次
    exact.add('p3')
    await runQuickLayout('double', 3)
    expect(lastRequest().fixed[0]).not.toHaveProperty('id')
  })

  it.each([
    [' (a)  Panel a ', true],
    ['$\\mathbf{D}$', true],
    ['A.', true],
    ['(a)lpha', false],
    ['A. Jones', false],
    ['Intensity (a.u.)', false],
  ] as const)('固定图中文字 %s 是否需要后端检查已有编号', async (text, send) => {
    seed(panel('p1'), panel('p2'), panel('p3', { x: 200, locked: true }))
    exact.add('p3')
    panelText.set('p3', text)
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    await runQuickLayout('double', 3)
    expect(lastRequest().fixed[0].id).toBe(send ? 'f_p3' : undefined)
  })

  it('选中 ≥ 2 张就只排选中的；只选了 1 张还是排全部', async () => {
    seed(panel('p1'), panel('p2'), panel('p3'))
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    useSelectionStore.getState().set(['p1', 'p3'])
    await runQuickLayout('single', 2)
    expect(lastRequest().panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p3'])
    // 没选中的那张原地不动，但要告诉后端避开它
    expect(lastRequest().fixed.map((p: { key: string }) => p.key)).toEqual(['p2'])
    useSelectionStore.getState().set(['p2'])
    await runQuickLayout('single', 2)
    expect(lastRequest().panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2', 'p3'])
  })

  describe('只排选中的图，等结果时没选中的图变了', () => {
    const addText = (text: string) =>
      s().commit(literal('补字'), (d) => {
        d.objects.push({ id: 'mark', type: 'text', text, x: 11, y: 201, w: 8, h: 5 } as TextObject)
      })
    const patch = (id: string, partial: Partial<PanelObject>) =>
      s().commit(literal('改'), (d) => {
        Object.assign(d.objects.find((o) => o.id === id)!, partial)
      })
    const run = async (during: () => void) => {
      seed(panel('p1'), panel('p2'), panel('p3', { y: 200 }), panel('p4', { y: 200, x: 200, hidden: true }))
      useSelectionStore.getState().set(['p1', 'p2'])
      let after = ''
      quickLayoutPlan.mockImplementation(async () => {
        during()
        after = JSON.stringify(s().doc.objects)
        return okPlan()
      })
      const outcome = await runQuickLayout('double', 3)
      return { outcome, untouched: JSON.stringify(s().doc.objects) === after }
    }

    it.each([
      ['挪动', () => patch('p3', { y: 40 })],
      ['缩放', () => patch('p3', { w: 160 })],
      ['新增', () => seed(panel('p5', { x: 100 }))],
      ['重新显示', () => patch('p4', { hidden: false })],
      ['新写了画布序号', () => addText('(a)')],
      ['固定图补了带编号的标题', () => patch('p3', { overrides: [{ gid: 'axes_0.title', prop: 'text', value: '(c) Control' }] })],
      ['替换了原图文件', () => patch('p3', { fileId: 'other' })],
    ])('%s：结果作废，图不动', async (_name, during) => {
      expect(await run(during)).toEqual({ outcome: 'stale', untouched: true })
      expect(requestRender).toHaveBeenCalled() // worker 停在候选上，重放回来
    })

    it.each([
      ['什么都没变', () => undefined],
      ['只改了样式', () => patch('p3', { overrides: [] })],
      ['新增普通文字', () => addText('采样窗口')],
      ['隐藏着的图挪了位置', () => patch('p4', { x: 0 })],
    ])('%s：照常应用', async (_name, during) => {
      expect((await run(during)).outcome).toBe('applied')
    })

    it('未选中的脚本图含有标题编号，排版期间移动了编号会使方案过期', async () => {
      panelText.set('p3', '(b) Control')
      const change = () => patch('p3', { overrides: [{ gid: 'axes_0.text_0', prop: 'pos_frac', value: [0.02, 0.98] }] })
      expect(await run(change)).toEqual({ outcome: 'stale', untouched: true })
      expect(lastRequest().fixed[0].id).toBe('f_p3')
    })
  })

  it('一张可排的图都没有：不发请求，胶囊说「请添加至少一张带坐标轴的可编辑脚本图。」', async () => {
    seed(panel('p1', { fileKind: 'raster' }), panel('p2', { fileKind: 'raster' }))
    expect(await runQuickLayout('double', 3)).toBe('too_few')
    expect(quickLayoutPlan).not.toHaveBeenCalled()
    expect(statusText()).toBe('请添加至少一张带坐标轴的可编辑脚本图。')
    expect(useUiStore.getState().statusTone).toBe('info')
  })

  it.each([
    [undefined, '至少要两张图'], // 旧版组件：单张图照原来的提示
    ['no_axes', '请添加至少一张带坐标轴的可编辑脚本图。'],
  ] as const)('只有一张可排的图也发给后端，too_few 按原因说话（%s）', async (why, text) => {
    seed(panel('p1'), panel('p2', { fileKind: 'raster' }))
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'too_few', why })
    expect(await runQuickLayout('double', 3)).toBe('too_few')
    expect(lastRequest().panels.map((p: { key: string }) => p.key)).toEqual(['p1'])
    expect(statusText()).toBe(text)
  })

  it('图内排版的两种失败各有一句话：组件太旧 / 图里有放不开的元素', async () => {
    seed(panel('p1'))
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'pro_outdated' })
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(statusText()).toBe('请先更新 Pro')
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'figure_obstacle' })
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(statusText()).toBe('有元素放不下，未排版')
    useUiStore.getState().statusAction!.run()
    expect(useSelectionStore.getState().ids).toEqual(['p1'])
  })
})

describe('应用', () => {
  it('一次 commit = 一条历史；覆盖整张换上、摆放落到 box、标签按返回顺序 (a)(b)', async () => {
    // 原生图幅已经是 85×60（没有「渲染回来再乘一遍」的换算），w / h 直接 = box
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValue(okPlan())
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(s().past.length).toBe(depth + 1)
    const [p1, p2] = ['p1', 'p2'].map((id) => s().doc.objects.find((o) => o.id === id) as PanelObject)
    expect(p1.overrides).toEqual([{ gid: 'figure', prop: 'size_mm', value: [85, 60] }])
    expect([p1.x, p1.y, p1.w, p1.h]).toEqual([10, 10, 85, 60])
    expect([p2.x, p2.y]).toEqual([98, 10])
    const labels = texts()
    expect(labels.map((l) => l.text)).toEqual(['(a)', '(b)'])
    expect(labels.map((l) => [l.x, l.y])).toEqual([[11, 11], [99, 11]])
    expect(labels.every((l) => l.bold && l.w === 10 && l.h === 5)).toBe(true)
    // 页面跟着内容收紧，在同一条历史里
    expect([s().doc.page.w, s().doc.page.h]).toEqual([193, 80])
    // 每张返回的图都重渲染
    expect(requestRender.mock.calls.map((c) => (c[0] as PanelObject).id).sort()).toEqual(['p1', 'p2'])
    expect(takeCheckpoint).toHaveBeenCalledTimes(1)
    expect(statusText()).toBe('已完成排版')
    expect(useUiStore.getState().statusAction).toBeTruthy()
    // 开关开着（beforeEach）也不出修改方案卡
    expect(useChangePlanStore.getState().order).toEqual([])
    expect(useChangePlanStore.getState().dialogKey).toBeNull()
  })

  it('已经整齐：文档、历史、检查点都不动，只说一句；序号或图里有变化就照常落地', async () => {
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    expect(await runQuickLayout('double', 3)).toBe('applied')
    const before = JSON.stringify(s().doc)
    const depth = s().past.length
    takeCheckpoint.mockClear()
    requestRender.mockClear()
    // 0.2 mm 的出入看不出来
    const close = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    close.panels[1].box = [98.2, 10, 85, 60]
    quickLayoutPlan.mockResolvedValue({ ...close, unchanged: true })
    expect(await runQuickLayout('double', 3)).toBe('unchanged')
    expect(JSON.stringify(s().doc)).toBe(before)
    expect(s().past.length).toBe(depth)
    expect(takeCheckpoint).not.toHaveBeenCalled()
    expect(statusText()).toBe('版面已经整齐，未作改动')
    expect(useUiStore.getState().statusAction).toBeFalsy()
    // worker 停在候选上：两张都按文档重放
    expect(requestRender.mock.calls.map((c) => (c[0] as PanelObject).id).sort()).toEqual(['p1', 'p2'])

    // 图里面有变化（后端没说 unchanged）
    quickLayoutPlan.mockResolvedValue({ ...okPlan(), unchanged: false } as QuickLayoutResponse)
    expect(await runQuickLayout('double', 3)).toBe('applied')
    // 摆放挪了 2 mm
    const moved = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    moved.panels[1].box = [100, 10, 85, 60]
    quickLayoutPlan.mockResolvedValue({ ...moved, unchanged: true })
    expect(await runQuickLayout('double', 3)).toBe('applied')
  })

  it('排版途中后台补记了渲染凭据：图没变，照常落地；真挪过才作废', async () => {
    seed(panel('p1'), panel('p2'))
    const during = (change: (p: PanelObject) => void) =>
      quickLayoutPlan.mockImplementationOnce(async () => {
        s().commit(literal('后台'), (d) => change(d.objects.find((o) => o.id === 'p1') as PanelObject))
        return okPlan()
      })
    during((p) => { p.figureSnapshot = { version: 1, snapshotId: 'x' } as never })
    expect(await runQuickLayout('double', 3)).toBe('applied')
    during((p) => { p.x += 5 })
    expect(await runQuickLayout('double', 3)).toBe('stale')
  })

  it('图没动但要补上子图序号：照常落地', async () => {
    seed(panel('p1', { w: 85, nativeW: 85 }), panel('p2', { x: 98, w: 85, nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue({ ...okPlan(), unchanged: true } as QuickLayoutResponse)
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(texts().map((l) => l.text)).toEqual(['(a)', '(b)'])
  })

  it('刚放上、还没出过图的图：先等它出第一张图（画布样式随之落上）再发请求', async () => {
    seed(panel('p1'), panel('p2'))
    exact.delete('p2')
    quickLayoutPlan.mockResolvedValue(okPlan())
    const run = runQuickLayout('double', 3)
    await Promise.resolve()
    expect(requestRender.mock.calls.map((c) => (c[0] as PanelObject).id)).toEqual(['p2'])
    expect(quickLayoutPlan).not.toHaveBeenCalled()
    exact.add('p2')
    useRenderStore.setState({ byKey: { ...useRenderStore.getState().byKey } })
    expect(await run).toBe('applied')
    expect(quickLayoutPlan).toHaveBeenCalledTimes(1)
  })

  it('再点一次不叠标签：参与排版的图原来范围里的旧子图标签换成新的，远处的文字不动', async () => {
    seed(panel('p1'), panel('p2', { x: 100 }))
    s().commit(literal('旧标签'), (d) => {
      d.objects.push(makeSubLabel(0, 11.5, 11), makeSubLabel(1, 101.5, 11))
      d.objects.push({ ...makeSubLabel(2, 300, 300) }, { ...makeSubLabel(0, 12, 40), text: 'note' })
    })
    quickLayoutPlan.mockResolvedValue(okPlan())
    expect(await runQuickLayout('double', 3)).toBe('applied')
    const all = texts().map((l) => [l.text, l.x, l.y])
    expect(all).toEqual([
      ['(c)', 300, 300],
      ['note', 12, 40],
      ['(a)', 11, 11],
      ['(b)', 99, 11],
    ])
  })

  it('参与排版的图原先在布局组里：排版后自动重排不会盖掉方案，撤销一次分组与位置一起回去', async () => {
    seed(panel('p1', { groupId: 'g1', nativeW: 85 }), panel('p2', { x: 10, y: 74, groupId: 'g1', nativeW: 85 }))
    s().commit(literal('布局组'), (d) => {
      d.layoutGroups = [{ id: 'g1', kind: 'col', order: ['p1', 'p2'], gap: 4, align: 'start', uniform: null }]
    })
    const snap = () => JSON.stringify([s().doc.objects, s().doc.layoutGroups ?? null])
    const before = snap()
    vi.useFakeTimers()
    const stop = startLayoutAutoReflow()
    try {
      quickLayoutPlan.mockResolvedValue(okPlan())
      expect(await runQuickLayout('double', 3)).toBe('applied')
      vi.advanceTimersByTime(500)
      const p2 = s().doc.objects.find((o) => o.id === 'p2') as PanelObject
      expect([p2.x, p2.y]).toEqual([98, 10])
      expect(s().doc.layoutGroups ?? []).toEqual([])
      expect(s().doc.objects.every((o) => !o.groupId)).toBe(true)
      s().undo()
      expect(snap()).toBe(before)
    } finally {
      stop()
      vi.useRealTimers()
    }
  })

  it('左侧半宽裁剪的两张图连续排两次：标签不叠，只有一个 (a)、一个 (b)', async () => {
    const crop = { x: 0.5, y: 0, w: 0.5, h: 1 }
    seed(panel('p1', { x: 50, w: 40, crop }), panel('p2', { x: 140, w: 40, crop }))
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      panels: [
        { key: 'p1', patches: [], box: [10, 10, 80, 60] },
        { key: 'p2', patches: [], box: [98, 10, 80, 60] },
      ],
    })
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(texts().map((l) => l.text)).toEqual(['(a)', '(b)'])
  })

  it('混选里有固定的图（位图）：只换「真拿到新标签」的图的旧标签，位图自己的 (c) 还在', async () => {
    seed(panel('p1'), panel('p2', { x: 100 }), panel('p3', { fileKind: 'raster', x: 10, y: 100 }))
    s().commit(literal('旧标签'), (d) => {
      d.objects.push(makeSubLabel(2, 11, 101))
    })
    quickLayoutPlan.mockResolvedValue(okPlan())
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(texts().map((l) => l.text)).toEqual(['(c)', '(a)', '(b)'])
  })

  it('只选了画布上 4 张里的 2 张、页面收紧：没参与的图原来在页面里的，排完仍在页面里', async () => {
    seed(panel('p1'), panel('p2', { x: 100 }), panel('p3', { x: 300, y: 200 }), panel('p4', { x: 200, y: 260 }))
    useSelectionStore.getState().set(['p1', 'p2'])
    quickLayoutPlan.mockResolvedValue(okPlan())
    expect(await runQuickLayout('double', 3)).toBe('applied')
    const { w, h } = s().doc.page
    for (const o of s().doc.objects) {
      if (o.type !== 'panel' || ['p1', 'p2'].includes(o.id)) continue
      expect(o.x + o.w).toBeLessThanOrEqual(w)
      expect(o.y + o.h).toBeLessThanOrEqual(h)
    }
  })

  it('图幅变了：页面上的框按「渲染回来会再乘一遍」的比例预除，渲染后正好是 box', async () => {
    seed(panel('p1'), panel('p2', { nativeW: 40, nativeH: 30 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    const p2 = s().doc.objects.find((o) => o.id === 'p2') as PanelObject
    // 原生 40×30 → 图幅 85×60：渲染回来 w *= 85/40，所以此刻存 85*40/85 = 40
    expect([p2.w, p2.h]).toEqual([40, 30])
  })

  it('被裁剪的图：规划发整图框，落位的可见框 = 整图框 × crop，显示比例与后端校验的一致；没裁剪的不变', async () => {
    seed(panel('p1', { x: 10, y: 10, w: 40, h: 60, crop: { x: 0.25, y: 0, w: 0.5, h: 1 } }), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    // 规划：整图框（可见框 40 宽是半幅 → 整图 80 宽，原点往左退 0.25 × 80）
    expect(lastRequest().panels[0].box).toEqual([-10, 10, 80, 60])
    const p1 = s().doc.objects.find((o) => o.id === 'p1') as PanelObject
    const p2 = s().doc.objects.find((o) => o.id === 'p2') as PanelObject
    // 求解整图 85×60 @ (10,10)：可见宽 = 85 × 0.5，位置 = 原点 + crop.x × 整图宽，crop 不动
    expect(p1.crop).toEqual({ x: 0.25, y: 0, w: 0.5, h: 1 })
    expect(p1.x).toBeCloseTo(10 + 0.25 * 85)
    expect(p1.y).toBeCloseTo(10)
    expect(p1.h).toBeCloseTo(60)
    // 渲染回来 native 同步再乘 85 / 80：可见宽正好是 42.5
    const synced = (p1.w * 85) / p1.nativeW
    expect(synced).toBeCloseTo(85 * 0.5)
    // 显示比例（可见框 / crop.w）= 求解整图宽 / 原生宽
    expect(synced / (p1.crop?.w ?? 1) / p1.nativeW).toBeCloseTo(85 / 80)
    // 没裁剪的图：框 = 求解 box
    expect([p2.x, p2.y, p2.w, p2.h]).toEqual([98, 10, (85 * 80) / 85, 60])
    // 网格记忆按页面上的框记（quickLayoutValid 拿它跟图比）
    expect(s().doc.quickLayout?.boxes.p1[2]).toBeCloseTo(42.5)
  })

  it('备注合成一行灰字，进同一枚胶囊', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      notes: [
        { code: 'equal_aspect', ref: 'p2' },
        { code: 'spec_not_fixed', ref: 'p1' },
      ],
    })
    await runQuickLayout('double', 3)
    const sub = formatMessage(useUiStore.getState().statusSubline)
    expect(sub).toBe('图 b 是等比例坐标，没参与轴线对齐；图 a 还有几处字号没修到规范，可在「问题」里看')
  })

  it('规范改动：排在备注前，类别按固定顺序、用「、」连、带规范名', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      spec_changes: ['other', 'font_size', 'font_family', 'legend_frame'],
      notes: [{ code: 'equal_aspect', ref: 'p2' }],
    })
    await runQuickLayout('double', 3)
    const sub = formatMessage(useUiStore.getState().statusSubline)
    const label = currentSpec().label
    expect(label).toBeTruthy()
    expect(sub).toBe(`已按「${label}」改了字体、字号、图例边框、其他样式；图 b 是等比例坐标，没参与轴线对齐`)
  })

  it('单图调整尺寸和留白，保留手加的文字，不生成序号，一步撤销', async () => {
    seed(panel('p1'))
    s().commit(literal('加注释'), (draft) => {
      draft.objects.push({ ...makeSubLabel(0, 12, 14), id: 'annotation', text: 'note' })
    })
    const original = JSON.stringify(s().doc)
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      mode: 'figure',
      panels: [{ key: 'p1', patches: [{ gid: 'figure', prop: 'size_mm', value: [85, 64] }], box: [0, 0, 85, 64] }],
      labels: [],
      page: { w: 85, h: 64 },
      grid: null,
      notes: [],
    })
    expect(await runQuickLayout('single', 3)).toBe('applied')
    expect(s().past.length).toBe(depth + 1)
    expect(s().doc.page).toMatchObject({ w: 85, h: 64 })
    // 一份脚本也可能画出多幅子图，主轴数由宿主从渲染结果识别。
    expect(lastRequest().match_axis_text).toBe(true)
    expect(texts().map((t) => t.text)).toEqual(['note'])
    expect(s().doc.quickLayout).toBeUndefined()
    s().undo()
    expect(JSON.stringify(s().doc)).toEqual(original)
  })

  it('图内排版：先说排的是图里面，再说规范；修不到的不按「图 a」点名；不留网格记忆', async () => {
    seed(panel('p1'))
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      mode: 'figure',
      panels: [{ key: 'p1', patches: [{ gid: 'figure', prop: 'size_mm', value: [80, 90] }], box: [0, 0, 80, 90] }],
      labels: [
        { key: 'p1', x: 2, y: 2 },
        { key: 'p1', x: 40, y: 2 },
      ],
      page: { w: 80, h: 90 },
      grid: null,
      spec_changes: ['font_size'],
      notes: [
        { code: 'in_figure', ref: 'p1' },
        { code: 'spec_not_fixed', ref: 'p1' },
        // 个别标签为绕开障碍物偏移不同：认这个码，但暂不出一行
        { code: 'label_offset_varied', ref: 'p1' },
      ],
    })
    expect(await runQuickLayout('single', 3)).toBe('applied')
    const sub = formatMessage(useUiStore.getState().statusSubline)
    expect(sub).toBe(
      `这次排的是图内子图；已按「${currentSpec().label}」改了字号；有几处字号还不合规范，去「问题」看看`,
    )
    expect(texts().map((l) => l.text)).toEqual(['(a)', '(b)'])
    expect(s().doc.quickLayout).toBeUndefined()
  })

  it('spec_changes 为空：没有规范那一项', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    expect(useUiStore.getState().statusSubline ?? null).toBeNull()
  })

  it('请求带上偏好里的 fix_spec（默认 true，关了是 false）', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    expect(lastRequest().fix_spec).toBe(true)
    expect(lastRequest().match_axis_text).toBe(true)
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ fixSpec: true, matchAxisText: false }))
    useUiStore.getState().setStatus(null)
    await runQuickLayout('double', 3)
    expect(lastRequest().fix_spec).toBe(true)
    expect(lastRequest().match_axis_text).toBeUndefined()
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ target: 'double', gapMm: 3, fixSpec: false }))
    useUiStore.getState().setStatus(null)
    await runQuickLayout('double', 3)
    expect(lastRequest().fix_spec).toBe(false)
    expect(lastRequest().match_axis_text).toBeUndefined()
  })

  it('协调过的字号和排版在同一条历史里：撤销一次，字号与手改项原样回来', async () => {
    const mine = [{ gid: 'axes_0.lines_0', prop: 'color', value: '#ff0000' }]
    seed(panel('p1', { overrides: mine }), panel('p2'))
    const before = JSON.stringify(s().doc)
    const depth = s().past.length
    const res = okPlan() as Extract<ReturnType<typeof okPlan>, { ok: true }>
    res.panels[1].patches = [...res.panels[1].patches, { gid: 'axes_0.xticks', prop: 'fontsize', value: 8 }]
    quickLayoutPlan.mockResolvedValue(res)
    await runQuickLayout('double', 3)
    expect(lastRequest().match_axis_text).toBe(true)
    expect(JSON.stringify(s().doc)).toContain('"prop":"fontsize","value":8')
    expect(s().past.length).toBe(depth + 1)
    s().undo()
    expect(JSON.stringify(s().doc)).toBe(before)
  })

  it('点「撤销」一步撤回整次排版', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    useUiStore.getState().statusAction!.run()
    expect(texts()).toHaveLength(0)
    expect((s().doc.objects.find((o) => o.id === 'p1') as PanelObject).overrides[0].prop).toBe('fontsize')
  })

  it('A 画布排完、切到同样历史深度的 B 画布再点胶囊撤销：B 的最近一次编辑不被撤', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    const depthA = s().past.length
    const action = useUiStore.getState().statusAction!
    s().addCanvas('B')
    for (let i = 0; i < depthA; i++) {
      s().commit(literal(`B 的编辑 ${i}`), (d) => {
        d.objects.push({ ...makeSubLabel(i, 1, 1), id: `b_${i}` })
      })
    }
    const docB = s().doc
    expect(s().past.length).toBe(depthA)
    action.run()
    expect(s().past.length).toBe(depthA)
    expect(s().doc).toBe(docB)
  })

  it('replay_required：没返回的发出去的图也重放', async () => {
    seed(panel('p1'), panel('p2'), panel('p3'))
    quickLayoutPlan.mockResolvedValue({ ...okPlan(), replay_required: true })
    await runQuickLayout('double', 3)
    expect(new Set(requestRender.mock.calls.map((c) => (c[0] as PanelObject).id))).toEqual(new Set(['p1', 'p2', 'p3']))
  })

  it('返回了没发过的图 = 方案作废，不 commit', async () => {
    seed(panel('p1'), panel('p2'))
    const bad = okPlan()
    if (bad.ok) bad.panels[0].key = 'zzz'
    quickLayoutPlan.mockResolvedValue(bad)
    const depth = s().past.length
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(s().past.length).toBe(depth)
  })
})

describe('等待期间与失败', () => {
  it('等待期间有一张图被改了：丢弃方案、不 commit、按此刻的列表重放、胶囊提示再点一次', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockImplementation(async () => {
      s().commit(literal('用户改了'), (d) => {
        const p = d.objects.find((o) => o.id === 'p1') as PanelObject
        p.overrides.push({ gid: 'axes_0.title', prop: 'color', value: '#f00' })
      })
      return okPlan()
    })
    const depth = s().past.length
    expect(await runQuickLayout('double', 3)).toBe('stale')
    expect(s().past.length).toBe(depth + 1) // 只有用户自己那一条
    expect(texts()).toHaveLength(0)
    expect(statusText()).toBe('图形已发生变化，请重新执行一键排版。')
    expect(requestRender).toHaveBeenCalled()
  })

  it('等首次渲染期间切换了文档：整条链路放弃，不是 applied，目标文档一个字没动', async () => {
    seed(panel('p1'), panel('p2'))
    exact.delete('p2')
    quickLayoutPlan.mockResolvedValue(okPlan())
    const run = runQuickLayout('double', 3)
    await Promise.resolve()
    await s().switchDocument(oldProject(), 'd_other')
    seed(panel('p1'), panel('p2'))
    const dest = s().doc
    const depth = s().past.length
    exact.add('p2')
    useRenderStore.setState({ byKey: { ...useRenderStore.getState().byKey } })
    expect(await run).not.toBe('applied')
    expect(quickLayoutPlan).not.toHaveBeenCalled()
    expect(s().doc).toBe(dest)
    expect(s().past.length).toBe(depth)
    expect(useQuickLayoutStore.getState().busy).toBe(false)
  })

  it('规划请求挂起期间开始了一次拖动事务：不把排版并进那次事务，取消拖动后与拖动前一致', async () => {
    seed(panel('p1'), panel('p2'))
    s().commit(literal('加标注'), (d) => {
      d.objects.push({ ...makeSubLabel(0, 150, 100), id: 'note1' })
    })
    const before = s().doc
    const depth = s().past.length
    quickLayoutPlan.mockImplementation(async () => {
      s().beginTxn(literal('拖动'))
      s().txnUpdate((d) => {
        d.objects.find((o) => o.id === 'note1')!.x += 5 // 拖的是不相干的标注：面板与页面都没变
      })
      return okPlan()
    })
    expect(await runQuickLayout('double', 3)).not.toBe('applied')
    s().endTxn({ discard: true })
    expect(s().doc).toEqual(before)
    expect(s().past.length).toBe(depth)
    expect(s().past.some((e) => formatMessage(e.label) === '一键排版')).toBe(false)
  })

  it('后端回失败：什么都不改，一句话，不是红色', async () => {
    seed(panel('p1'), panel('p2'))
    const before = JSON.stringify(s().doc)
    const depth = s().past.length
    for (const code of ['unavailable', 'invalid_plan', 'not_converged', 'render_failed'] as const) {
      quickLayoutPlan.mockResolvedValueOnce({ ok: false, code })
      expect(await runQuickLayout('double', 3)).toBe('failed')
      expect(statusText()).toBe(code === 'unavailable' ? 'Pro 组件暂时没有响应，请稍后重试。' : '本次排版未能完成，图形未作改动，请稍后重试。')
      expect(useUiStore.getState().statusTone).toBe('info')
    }
    expect(JSON.stringify(s().doc)).toBe(before)
    expect(s().past.length).toBe(depth)
  })

  it('一份组图和一张固定图，只点名实际参与求解的组图，删除后按钮失效', async () => {
    seed(panel('p1', { fileId: 'out/response.pdf' }), panel('p2', { fileKind: 'raster' }))
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    const depth = s().past.length
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(s().past.length).toBe(depth)
    expect(statusText()).toBe('当前画布无法容纳「response.pdf」，请尝试增大画布或调整标注位置。')
    const show = useUiStore.getState().statusAction!
    show.run()
    expect(useSelectionStore.getState().ids).toEqual(['p1'])
    useSelectionStore.getState().clear()
    s().commit(literal('删掉原图'), (draft) => {
      draft.objects = draft.objects.filter((o) => o.id !== 'p1')
    })
    show.run()
    expect(useSelectionStore.getState().ids).toEqual([])
  })

  it('原画布返回失败时已经换了项目，不给新项目同名面板挂旧操作', async () => {
    seed(panel('p1'))
    quickLayoutPlan.mockImplementation(async () => {
      await s().switchDocument(oldProject(), 'd_other')
      seed(panel('p1'))
      return { ok: false, code: 'figure_obstacle' }
    })
    expect(await runQuickLayout('double', 3)).toBe('stale')
    expect(useUiStore.getState().statusAction).toBeFalsy()
  })

  it('后端点了名：说清是哪张图、为什么，「查看该图」选中它；点名的图已不在就说通用的一句', async () => {
    seed(panel('p1'), panel('p2', { fileId: 'out/a_very_long_figure_name_for_route_comparison.pdf' }))
    for (const [code, want] of [
      ['render_failed', '暂时无法生成，修复后即可排版。'],
      ['not_converged', '的文字较多，当前宽度放不下，建议选用更宽的版面或减少列数。'],
    ] as const) {
      useSelectionStore.getState().clear()
      quickLayoutPlan.mockResolvedValueOnce({ ok: false, code, refs: ['p2'] })
      expect(await runQuickLayout('double', 3)).toBe('failed')
      expect(statusText()).toMatch(/^「a_very.*….*\.pdf」/) // 中间省略，保头保尾
      expect(statusText().endsWith(want)).toBe(true)
      useUiStore.getState().statusAction!.run()
      expect(useSelectionStore.getState().ids).toEqual(['p2'])
    }
    useSelectionStore.getState().clear()
    quickLayoutPlan.mockResolvedValueOnce({ ok: false, code: 'render_failed', refs: ['gone'] })
    await runQuickLayout('double', 3)
    expect(statusText()).toBe('本次排版未能完成，图形未作改动，请稍后重试。')
  })

  it('图例挪不开：点名是哪张图、说图例压住了数据或刻度（同一个 not_converged 码下的 why）', async () => {
    seed(panel('p1'), panel('p2', { fileId: 'out/fig_e.pdf' }))
    quickLayoutPlan.mockResolvedValueOnce({ ok: false, code: 'not_converged', refs: ['p2'], why: 'legend_overlap' })
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(statusText()).toBe('「fig_e.pdf」的图例压住了图中的数据或刻度，自动避让后仍有重叠，本次未作改动。')
    expect(useUiStore.getState().statusTone).toBe('info')
    useUiStore.getState().statusAction!.run()
    expect(useSelectionStore.getState().ids).toEqual(['p2'])
  })

  it.each([
    [80, '「f_p2」的绘图区偏小，建议加宽画布后重排。'],
    [180, '「f_p2」的绘图区偏小，建议减少列数后重排。'],
  ])('某张图画得偏小（页宽 %s mm）：点名说一句，撤销之外还能查看该图', async (w, line) => {
    seed(panel('p1'), panel('p2'))
    const plan = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    quickLayoutPlan.mockResolvedValueOnce({ ...plan, page: { w, h: 100 }, small_plot_mm: 5.5, small_plot_ref: 'p2' })
    expect(await runQuickLayout('single', 3)).toBe('applied')
    expect(formatMessage(useUiStore.getState().statusSubline)).toContain(line)
    expect(formatMessage(useUiStore.getState().statusAction!.label)).toBe('撤销')
    expect(formatMessage(useUiStore.getState().statusSecondaryAction!.label)).toBe('查看该图')
    useUiStore.getState().statusSecondaryAction!.run()
    expect(useSelectionStore.getState().ids).toEqual(['p2'])
  })

  it('没有更宽一档、每行本来就一张：两条建议都做不到，不提偏小', async () => {
    seed(panel('p1'), panel('p2'))
    const plan = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    const grid = { ...plan.grid!, rows: 2, cols: 1, per_row: [1, 1] }
    quickLayoutPlan.mockResolvedValueOnce({ ...plan, grid, page: { w: 180, h: 100 }, small_plot_mm: 5.5, small_plot_ref: 'p2' })
    expect(await runQuickLayout('single', 3)).toBe('applied')
    expect(formatMessage(useUiStore.getState().statusSubline)).not.toContain('偏小')
    expect(useUiStore.getState().statusSecondaryAction).toBeFalsy()
  })

  it('排成了但页高超过建议值时仍有撤销，并给出实际高度和建议值', async () => {
    seed(panel('p1'), panel('p2'))
    const plan = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    quickLayoutPlan.mockResolvedValueOnce({ ...plan, page: { w: 150, h: 252.671 }, height_advice_mm: 240, small_plot_mm: 6, small_plot_ref: 'p2' })
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(statusText()).toBe('已完成排版')
    expect(formatMessage(useUiStore.getState().statusSubline)).toContain('252.7 mm')
    expect(formatMessage(useUiStore.getState().statusSubline)).toContain('240 mm')
    expect(formatMessage(useUiStore.getState().statusAction!.label)).toBe('撤销')
  })

  it('排成了但某张图里的字还挤着：点名说一句', async () => {
    seed(panel('p1'), panel('p2'))
    const plan = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    quickLayoutPlan.mockResolvedValueOnce({ ...plan, notes: [{ code: 'crowded', ref: 'p2' }] })
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(formatMessage(useUiStore.getState().statusSubline)).toContain('「f_p2」中仍有文字拥挤或遮挡')
  })

  it('画布放不下：「自动调整画布」按内容重排一次；自动减了列数会说一句', async () => {
    seed(panel('p1'), panel('p2'))
    setPageSize(150, 90)
    quickLayoutPlan.mockResolvedValueOnce({ ok: false, code: 'page_too_small' })
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(lastRequest().canvas).toBe('keep')
    const plan = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    quickLayoutPlan.mockResolvedValueOnce({ ...plan, notes: [{ code: 'columns_reduced', ref: '', count: 1 }] })
    useUiStore.getState().statusAction!.run()
    await vi.waitFor(() => expect(statusText()).toBe('已完成排版'))
    expect(lastRequest().canvas).toBe('fit')
    expect(formatMessage(useUiStore.getState().statusSubline)).toContain('为避免内容重叠，已改为 1 列排版')
  })

  it('请求抛了（不知道服务端走到哪）：不 commit，所有发出去的图重放', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockRejectedValue(new Error('boom'))
    const depth = s().past.length
    expect(await runQuickLayout('double', 3)).toBe('failed')
    expect(s().past.length).toBe(depth)
    expect(requestRender).toHaveBeenCalledTimes(2)
    expect(statusText()).toBe('本次排版未能完成，图形未作改动，请稍后重试。')
  })

  it('not_licensed：不说话（交给 PremiumLock），不 commit', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_licensed' })
    expect(await runQuickLayout('double', 3)).toBe('not_licensed')
    expect(useUiStore.getState().status).toBeNull()
  })

  it('请求期间 busy 为真，再点是 no-op；结束后复位', async () => {
    seed(panel('p1'), panel('p2'))
    let release!: (r: QuickLayoutResponse) => void
    quickLayoutPlan.mockImplementation(() => new Promise((r) => (release = r)))
    const first = runQuickLayout('double', 3)
    expect(useQuickLayoutStore.getState().busy).toBe(true)
    expect(await runQuickLayout('double', 3)).toBe('busy')
    release({ ok: false, code: 'not_converged' })
    await first
    expect(useQuickLayoutStore.getState().busy).toBe(false)
    expect(quickLayoutPlan).toHaveBeenCalledTimes(1)
  })
})

describe('「序号」之后再一键排版', () => {
  it('不残留旧序号：按钮放的序号全在一键排版的清理半径之内，被这次排版的新标签换掉', async () => {
    seed(panel('p1', { x: 100, y: 10 }), panel('p2', { x: 10, y: 10 }))
    // 上方被一段文字占着：序号退到下一个候选
    s().commit(literal('备注'), (d) => {
      d.objects.push({ ...makeSubLabel(0, 8, 3), id: 'note', text: 'note', w: 40, h: 6 })
    })
    addSubLabels()
    const mine = () => texts().filter((t) => t.text !== 'note')
    expect(mine()).toHaveLength(2)
    quickLayoutPlan.mockResolvedValue(okPlan())
    expect(await runQuickLayout('double', 3)).toBe('applied')
    expect(mine().map((t) => t.text).sort()).toEqual(['(a)', '(b)'])
  })
})

describe('addSubLabels 样式没变', () => {
  it('没有精确内容外框时放在可见框外侧左上（不猜图内几何）、(a)(b) 按阅读顺序、加粗、10×5，选中新标签', async () => {
    seed(panel('p1', { x: 100, y: 10 }), panel('p2', { x: 10, y: 10 }))
    addSubLabels()
    const labels = texts()
    expect(labels.map((l) => ({ ...l, id: '' }))).toEqual([
      { id: '', type: 'text', text: '(a)', x: 10, y: 10 - 0.5 - ((10 * 25.4) / 72) * 1.2, w: 10, h: 5, sizePt: 10, color: '#000000', align: 'left', bold: true },
      { id: '', type: 'text', text: '(b)', x: 100, y: 10 - 0.5 - ((10 * 25.4) / 72) * 1.2, w: 10, h: 5, sizePt: 10, color: '#000000', align: 'left', bold: true },
    ])
    expect(useSelectionStore.getState().ids).toEqual(labels.map((l) => l.id))
  })

  it('子图标签画成无衬线（T-006）：规范没限定拉丁字体时不跟画布文字的衬线默认族走', async () => {
    const base = structuredClone(loadProfile(undefined, null))
    base.font_family = { latin: '', latin_accepted: [], latin_substitutes_flagged: [] } as typeof base.font_family
    s().commit(literal('绑定'), (d) => {
      d.profile = { id: 'x', snapshot: base } as never
    })
    const a = makeSubLabel(0, 5, 6)
    expect(effectiveCanvasFamily(a)).toBe('sans-serif')
    expect(CANVAS_TEXT_DEFAULT_FAMILY).toBe('serif') // 别的画布文字的默认没动
  })

  it('共用构造：一键排版的标签与它是同一个形状，只有位置不同', () => {
    const a = makeSubLabel(2, 5, 6)
    expect({ ...a, id: '' }).toEqual({
      id: '', type: 'text', text: '(c)', x: 5, y: 6, w: 10, h: 5, sizePt: 10, color: '#000000', align: 'left', bold: true,
    })
  })
})

describe('排列 / 画布 / 网格记忆（ADR 0199 修订）', () => {
  const prefs = (p: Record<string, unknown>) =>
    localStorage.setItem('tavotto.quickLayout', JSON.stringify({ target: 'double', gapMm: 3, fixSpec: true, ...p }))
  const run = async () => {
    useUiStore.getState().setStatus(null)
    return runQuickLayout('double', 3)
  }

  it('请求带 columns（默认 null）与解析后的 canvas（没定过画布大小 = fit）', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await run()
    expect(lastRequest().columns).toBeNull()
    expect(lastRequest().canvas).toBe('fit')
    expect(lastRequest().ratios).toBeUndefined()
    prefs({ columns: 2 })
    await run()
    expect(lastRequest().columns).toBe(2)
  })

  it('画布「自动」：用户定过画布大小 = keep；没定过 / 老文档没有这个字段 = fit；显式选择压过自动', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await run()
    expect(lastRequest().canvas).toBe('fit')
    s().commit(literal('定大小'), (d) => {
      d.page.userSized = true
    })
    await run()
    expect(lastRequest().canvas).toBe('keep')
    prefs({ canvas: 'fit' })
    await run()
    expect(lastRequest().canvas).toBe('fit')
    prefs({ canvas: 'keep' })
    s().commit(literal('取消'), (d) => {
      delete d.page.userSized
    })
    await run()
    expect(lastRequest().canvas).toBe('keep')
  })

  it('用户改页面尺寸（setPageSize）置 userSized；一键排版自己写页面尺寸不置', async () => {
    seed(panel('p1'), panel('p2'))
    expect(s().doc.page.userSized).toBeUndefined()
    quickLayoutPlan.mockResolvedValue(okPlan())
    await run()
    expect([s().doc.page.w, s().doc.page.h]).toEqual([193, 80])
    expect(s().doc.page.userSized).toBeUndefined()
    setPageSize(200, 100)
    expect(s().doc.page.userSized).toBe(true)
    // 已经是 true 的画布，排版之后仍是 true（不改它）
    await run()
    expect(s().doc.page.userSized).toBe(true)
  })

  it.each(['single', 'page'] as const)('目标 %s 放不下时可手动选用规范的下一档宽度，只改本次排版', async (target) => {
    seed(panel('p1'), panel('p2'), panel('p3'))
    setPageSize(85, 120)
    const profile = structuredClone(loadProfile(undefined, null))
    profile.widths_mm = { ...profile.widths_mm, single: 85, double: 193 }
    profile.page_columns = [193, 85, 121].map((width_mm, i) => ({
      id: 'col' + i, label: { zh: '栏', en: 'Column' }, width_mm, qualifier: 'exact' as const,
    }))
    s().commit(literal('绑定'), (d) => { d.profile = { id: 'x', snapshot: { ...profile } } })
    useSelectionStore.getState().set(['p1', 'p2'])
    prefs({ target, canvas: 'fit', columns: 2, fixSpec: false })
    const saved = localStorage.getItem('tavotto.quickLayout')
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValueOnce({ ok: false, code: 'page_too_small' })
    expect(await runQuickLayout(target, 2)).toBe('failed')
    expect(quickLayoutPlan).toHaveBeenCalledTimes(1)
    expect(s().doc.page.w).toBe(85)
    expect(s().past.length).toBe(depth)
    const retry = useUiStore.getState().statusAction!
    expect(formatMessage(retry.label)).toBe('按 121 mm 重排')
    // 画布已经随内容调整：不再建议「让画布随内容调整」
    expect(statusText()).toBe(lastRequest().canvas === 'fit' ? '当前画布空间不足，请尝试更宽的版面。' : '当前画布空间不足，请尝试更宽的版面或让画布随内容调整。')
    const first = lastRequest()
    const plan = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    quickLayoutPlan.mockResolvedValueOnce({ ...plan, page: { w: 121, h: 90 } })
    retry.run()
    await vi.waitFor(() => expect(s().doc.page.w).toBe(121))
    expect(lastRequest()).toEqual({ ...first, target: 'page', page: { ...first.page, w: 121 } })
    expect(lastRequest().panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2'])
    expect(lastRequest().fixed.map((p: { key: string }) => p.key)).toEqual(['p3'])
    expect(s().past.length).toBe(depth + 1)
    expect(localStorage.getItem('tavotto.quickLayout')).toBe(saved)
    useUiStore.getState().statusAction!.run()
    expect(s().doc.page.w).toBe(85)
  })

  it.each(['page', 'source', 'other', 'busy', 'profile', 'letter'])('重排前发生 %s 变化，不对过期的请求重试', async (change) => {
    seed(panel('p1'), panel('p2'))
    useSelectionStore.getState().set(['p1'])
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'page_too_small' })
    await runQuickLayout('single', 3)
    const retry = useUiStore.getState().statusAction!
    expect(retry).toBeTruthy()
    if (change === 'page') setPageSize(171, 123)
    else if (change === 'busy') useQuickLayoutStore.setState({ busy: true })
    else if (change === 'letter') {
      s().commit(literal('补字'), (d) => {
        d.objects.push({ id: 'newmark', type: 'text', text: '(b)', x: 15, y: 25, w: 8, h: 5 } as TextObject)
      })
    } else if (change === 'profile') {
      const profile = structuredClone(loadProfile(undefined, null))
      profile.label = 'Next'
      s().commit(literal('切换'), (d) => { d.profile = { id: 'y', snapshot: { ...profile } } })
    } else {
      s().commit(literal('调整'), (d) => {
        d.objects.find((o) => o.id === (change === 'source' ? 'p1' : 'p2'))!.x += 3
      })
    }
    retry.run()
    useQuickLayoutStore.setState({ busy: false })
    expect(quickLayoutPlan).toHaveBeenCalledTimes(1)
  })

  it.each(['返回前', '点重排前'])('%s锁定了同组普通注释，不能再排这组里的图', async (when) => {
    seed(panel('p1', { groupId: 'g' }), panel('p2'))
    s().commit(literal('注释'), (d) => {
      d.objects.push({ id: 'note', groupId: 'g', type: 'text', text: 'Control', x: 10, y: 5, w: 35, h: 6 } as TextObject)
    })
    const lock = () => s().commit(literal('锁定注释'), (d) => {
      d.objects.find((o) => o.id === 'note')!.locked = true
    })
    const before = structuredClone(s().doc.objects.find((o) => o.id === 'p1'))
    if (when === '返回前') {
      quickLayoutPlan.mockImplementationOnce(async () => {
        lock()
        return okPlan()
      })
      expect(await runQuickLayout('single', 3)).toBe('stale')
      expect(requestRender).toHaveBeenCalled()
    } else {
      quickLayoutPlan.mockResolvedValue({ ok: false, code: 'page_too_small' })
      expect(await runQuickLayout('single', 3)).toBe('failed')
      const retry = useUiStore.getState().statusAction!
      lock()
      retry.run()
    }
    expect(quickLayoutPlan).toHaveBeenCalledTimes(1)
    expect(lastRequest().panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2'])
    expect(s().doc.objects.find((o) => o.id === 'p1')).toEqual(before)
  })

  it('一次放宽仍然放不下时停止，不反复建议换宽，也不产生撤销记录', async () => {
    seed(panel('p1'))
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'page_too_small' })
    expect(await runQuickLayout('single', 3)).toBe('failed')
    const retry = useUiStore.getState().statusAction!
    retry.run()
    await vi.waitFor(() => expect(useUiStore.getState().statusAction).toBeFalsy())
    expect(quickLayoutPlan).toHaveBeenCalledTimes(2)
    expect(lastRequest().target).toBe('page')
    expect(s().past.length).toBe(depth)
  })

  it('投稿核对给的是硬宽度，放不下也不提供换宽按钮', async () => {
    seed(panel('p1'), panel('p2'))
    quickLayoutPlan.mockResolvedValueOnce({ ok: false, code: 'page_too_small' })
    expect(await runQuickLayoutToWidth(80)).toBe('failed')
    expect(lastRequest().page.w).toBe(80)
    expect(useUiStore.getState().statusAction).toBeFalsy()
  })

  it('带规范快照的普通排版也能写入新序号，一次撤销还原', async () => {
    seed(panel('p1'), panel('p2'))
    const profile = loadProfile(undefined, null)
    s().commit(literal('绑定'), (d) => {
      d.profile = { id: 'snapshot', snapshot: { ...profile }, journal: { widths_mm: { single: 91 } } }
    })
    const before = structuredClone(s().doc)
    quickLayoutPlan.mockResolvedValueOnce(okPlan())
    expect(await runQuickLayout('double', 2)).toBe('applied')
    expect(s().doc.objects.filter((o) => o.type === 'text')).toHaveLength(2)
    expect(s().doc.profile).toEqual(before.profile)
    useUiStore.getState().statusAction!.run()
    expect(s().doc.objects).toEqual(before.objects)
    expect(s().doc.profile).toEqual(before.profile)
  })

  it('超出规范所有栏位的画布不建议改窄', async () => {
    seed(panel('p1'))
    setPageSize(300, 175)
    prefs({ canvas: 'fit' })
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'page_too_small' })
    expect(await runQuickLayout('page', 3)).toBe('failed')
    expect(useUiStore.getState().statusAction).toBeFalsy()
  })

  it('page_too_small：一句话（info 色），图一个字没动，不留记忆', async () => {
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'page_too_small' })
    expect(await run()).toBe('failed')
    expect(statusText()).toBe('当前画布空间不足，请尝试更宽的版面。')
    expect(useUiStore.getState().statusTone).toBe('info')
    expect(s().past.length).toBe(depth)
    expect(s().doc.quickLayout).toBeUndefined()
  })

  it('排完同一次 commit 里存网格记忆（含 boxes、目标、间距、解析后的画布、fixSpec）；⌘Z 一起回去', async () => {
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    prefs({ canvas: 'keep', fixSpec: false })
    const depth = s().past.length
    await run()
    expect(s().past.length).toBe(depth + 1)
    expect(s().doc.quickLayout).toEqual({
      rows: 1,
      cols: 2,
      cells: { p1: [0, 0], p2: [0, 1] },
      colRatios: [1, 1],
      rowRatios: [1],
      boxes: { p1: [10, 10, 85, 60], p2: [98, 10, 85, 60] },
      target: 'double',
      gapMm: 3,
      canvas: 'keep',
      fixSpec: false,
    })
    s().undo()
    expect(s().doc.quickLayout).toBeUndefined()
  })

  it('后端没回网格（grid: null）/ 网格里有没发过的图：不留记忆，旧的也清掉', async () => {
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await run()
    expect(s().doc.quickLayout).toBeTruthy()
    quickLayoutPlan.mockResolvedValue({ ...okPlan(), grid: null })
    await run()
    expect(s().doc.quickLayout).toBeUndefined()
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      grid: { rows: 1, cols: 2, cells: { p1: [0, 0], zz: [0, 1] }, col_ratios: [1, 1], row_ratios: [1] },
    })
    await run()
    expect(s().doc.quickLayout).toBeUndefined()
  })

  it('图幅变了（nativeW ≠ size_mm）：commit 之后页面上的框是「渲染回来再乘一遍」前的预除值，记忆暂时无效；渲染同步到 box 后有效', async () => {
    const { quickLayoutValid } = await import('@/lib/quickLayoutGrid')
    // 原生 80 宽，求解器要 85 宽：obj.w = 85 * 80 / 85 = 80，与 box 差 5 mm
    seed(panel('p1', { nativeW: 80 }), panel('p2', { nativeW: 80 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await run()
    const memo = s().doc.quickLayout!
    expect(quickLayoutValid(memo, s().doc.objects)).toBe(false)
    // 渲染回来补图幅（syncPanelNativeSize 的结果）：w / h 乘回 box
    s().commit(literal('渲染同步'), (d) => {
      for (const o of d.objects) if (o.type === 'panel') [o.w, o.h] = memo.boxes[o.id].slice(2) as [number, number]
    })
    expect(quickLayoutValid(memo, s().doc.objects)).toBe(true)
  })

  it('记忆随画布存取：画布换算互逆，且不进 schema 升版', async () => {
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await run()
    const saved = JSON.parse(JSON.stringify(s().doc))
    expect(saved.quickLayout.cols).toBe(2)
    expect(saved.schema).toBe(2)
  })
})

describe('拖分隔线重排（runQuickLayoutRatios）', () => {
  /** 排好一版再说：两张 85×60 并排，记忆有效 */
  const laidOut = async () => {
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    await runQuickLayout('double', 3)
    quickLayoutPlan.mockClear()
    requestRender.mockClear()
    useUiStore.getState().setStatus(null)
  }

  it('一次请求：同样的图 / 目标 / 间距 / 画布，columns = 记忆的列数，fix_spec false，带 ratios；一次 commit、历史名「调整排版比例」', async () => {
    await laidOut()
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      panels: [
        { key: 'p1', patches: [{ gid: 'figure', prop: 'size_mm', value: [60, 60] }], box: [10, 10, 60, 60] },
        { key: 'p2', patches: [{ gid: 'figure', prop: 'size_mm', value: [110, 60] }], box: [73, 10, 110, 60] },
      ],
      grid: { rows: 1, cols: 2, cells: { p1: [0, 0], p2: [0, 1] }, col_ratios: [1, 2], row_ratios: [1] },
    })
    expect(await runQuickLayoutRatios({ cols: [1, 2], rows: [1] })).toBe('applied')
    expect(quickLayoutPlan).toHaveBeenCalledTimes(1)
    const req = lastRequest()
    expect(req.fix_spec).toBe(false)
    expect(req.match_axis_text).toBeUndefined()
    expect(req.columns).toBe(2)
    expect(req.ratios).toEqual({ cols: [1, 2], rows: [1] })
    expect(req.target).toBe('double')
    expect(req.gap_mm).toBe(3)
    expect(req.canvas).toBe('fit')
    expect(req.panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2'])
    expect(s().past.length).toBe(depth + 1)
    expect(formatMessage(s().past.at(-1)!.label)).toBe('调整排版比例')
    expect(s().doc.quickLayout?.colRatios).toEqual([1, 2])
    expect(s().doc.quickLayout?.boxes.p2).toEqual([73, 10, 110, 60])
    // 记忆里仍是那一次排版的 fixSpec 选择
    expect(s().doc.quickLayout?.fixSpec).toBe(true)
    // 静默：不说「已排好」
    expect(useUiStore.getState().status).toBeNull()
    // 标签仍是 (a)(b)，没叠
    expect(texts().map((l) => l.text)).toEqual(['(a)', '(b)'])
  })

  it('记忆已失效（用户挪过一张）：不发请求', async () => {
    await laidOut()
    s().commit(literal('挪'), (d) => {
      const p = d.objects.find((o) => o.id === 'p1')!
      p.x += 5
    })
    expect(await runQuickLayoutRatios({ cols: [1, 2], rows: [1] })).toBe('stale')
    expect(quickLayoutPlan).not.toHaveBeenCalled()
  })

  it('请求失败：不 commit、不留预览，一句话', async () => {
    await laidOut()
    const depth = s().past.length
    useQuickLayoutStore.setState({ preview: { p1: [10, 10, 60, 60] } })
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    expect(await runQuickLayoutRatios({ cols: [1, 2], rows: [1] })).toBe('failed')
    expect(s().past.length).toBe(depth)
    expect(useQuickLayoutStore.getState().preview).toBeNull()
    expect(statusText()).toBe('本次排版未能完成，图形未作改动，请稍后重试。')
  })

  it('page_too_small 同样一句话', async () => {
    await laidOut()
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'page_too_small' })
    await runQuickLayoutRatios({ cols: [1, 2], rows: [1] })
    expect(statusText()).toBe('当前画布空间不足，请尝试更宽的版面。')
  })

  it('等待期间文档变了：丢弃、不 commit', async () => {
    await laidOut()
    const depth = s().past.length
    quickLayoutPlan.mockImplementation(async () => {
      s().commit(literal('手改'), (d) => {
        d.objects.find((o) => o.id === 'p2')!.x += 1
      })
      return okPlan()
    })
    expect(await runQuickLayoutRatios({ cols: [1, 2], rows: [1] })).toBe('stale')
    expect(s().past.length).toBe(depth + 1) // 只有手改那一条
  })
})

describe('直接排（多图排版助手，ADR 0235 第 3 期）', () => {
  const grant = () =>
    useLicenseStore.setState({ status: { enabled: true, licensed: true, features: ['quick-layout'] } as never })
  const intent = { order: ['p2', 'p1'], compare: [['p1', 'p2']], emphasis: null, rationale: '先说结果' }

  it('没有授权：不发请求、不改文档（只看建议）', async () => {
    useLicenseStore.setState({ status: null })
    seed(panel('p1'), panel('p2'))
    const depth = s().past.length
    expect(await runQuickLayoutArrange(['p1', 'p2'], intent)).toBe('not_licensed')
    expect(quickLayoutPlan).not.toHaveBeenCalled()
    expect(s().past.length).toBe(depth)
  })

  it('有授权：意图随请求发出（面板用对象 id）；一次 commit、一个自动检查点、胶囊带「撤销」，⌘Z 一步回原样', async () => {
    grant()
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }), panel('p3'))
    const before = JSON.stringify(s().doc.objects)
    const depth = s().past.length
    quickLayoutPlan.mockResolvedValue({ ...okPlan(), intent: { applied: true, tier: 2 } })
    expect(await runQuickLayoutArrange(['p1', 'p2'], intent)).toBe('applied')
    expect(lastRequest().intent).toEqual(intent)
    expect(lastRequest().match_axis_text).toBe(true)
    expect(lastRequest().panels.map((p: { key: string }) => p.key)).toEqual(['p1', 'p2']) // 范围外的 p3 不动
    expect(s().past.length).toBe(depth + 1)
    expect(takeCheckpoint).toHaveBeenCalledTimes(1)
    expect(statusText()).toBe('已完成排版')
    expect(useUiStore.getState().statusAction).toBeTruthy()
    s().undo()
    expect(JSON.stringify(s().doc.objects)).toBe(before)
  })

  it('组件没排成意图（applied=false）：照常排好，并用一句话说原因', async () => {
    grant()
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue({ ...okPlan(), intent: { applied: false, tier: 2, reason: 'group_not_aligned' } })
    expect(await runQuickLayoutArrange(['p1', 'p2'], intent)).toBe('applied')
    const sub = formatMessage(useUiStore.getState().statusSubline)
    expect(sub).toBe('要比较的几张图排不到同一行或同一列，已按位置顺序排好')
  })

  it('原因按类别各一句：主图放不下 / 组件太旧 / 档 1 略去的主图跨格与比较组；意图排成了就不说', () => {
    const base = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    const line = (it: NonNullable<typeof base.intent>) => intentLine({ ...base, intent: it })
    expect(line({ applied: false, tier: 2, reason: 'span_too_big' })).toBe('主图放不下跨格，已按普通网格排好')
    expect(line({ applied: false, tier: 2, reason: 'pro_outdated' })).toContain('还不能按所说的方式排版')
    expect(line({ applied: false, tier: 0, reason: 'bad_shape' })).toContain('没能按所说的顺序排版')
    expect(line({ applied: true, tier: 1, dropped: ['emphasis'] })).toContain('主图跨格需要更新Pro组件')
    expect(line({ applied: true, tier: 1, dropped: ['compare'] })).toContain('排不到同一行')
    // 方位没落实（旧组件不认 side）：沿用「需要更新高级版组件」那一句，不新增文案
    expect(line({ applied: true, tier: 2, dropped: ['placement'] })).toContain('主图跨格需要更新Pro组件')
    expect(line({ applied: true, tier: 2 })).toBeUndefined()
    expect(intentLine(base)).toBeUndefined()
  })

  it('网格带主图跨格：照常落地、但不留网格记忆（分隔线还不认跨格）', async () => {
    grant()
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      grid: { rows: 1, cols: 2, cells: { p1: [0, 0], p2: [0, 1] }, col_ratios: [1, 1], row_ratios: [1], spans: { p1: [1, 2] } },
      intent: { applied: true, tier: 2 },
    })
    expect(await runQuickLayoutArrange(['p1', 'p2'], intent)).toBe('applied')
    expect(s().doc.quickLayout).toBeUndefined()
  })

  it('主图大小与方位随意图发出；落地后按求解结果回调版面（主图用此刻的序号字母）', async () => {
    grant()
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue({
      ...okPlan(),
      intent: { applied: true, tier: 2, layout: { rows: 1, cols: 2, main: { key: 'p2', span: [1, 1], side: 'right' } } },
    })
    const withSide = { ...intent, emphasis: 'p2', span: [1, 1] as [number, number], placement: 'right' as const }
    const landed = vi.fn()
    expect(await runQuickLayoutArrange(['p1', 'p2'], withSide, landed)).toBe('applied')
    expect(lastRequest().intent).toEqual(withSide)
    expect(landed).toHaveBeenCalledTimes(1)
    expect(landed.mock.calls[0][0]).toEqual({ rows: 1, cols: 2, main: { label: 'b', span: [1, 1], side: 'right' } })
  })

  it('版面事实形状不对：说不出版面（undefined），不说错', () => {
    const base = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    const bad = (layout: unknown) => arrangedLayoutOf({ ...base, intent: { applied: true, tier: 2, layout } as never })
    expect(bad({ rows: 0, cols: 2 })).toBeUndefined()
    expect(bad({ rows: 1, cols: 2, main: { key: 'p1', span: [1, 1], side: 'middle' } })).toBeUndefined()
    expect(bad({ rows: 1, cols: 2, main: { key: 'p1', span: [1], side: null } })).toBeUndefined()
    expect(bad({ rows: 1, cols: 2, main: { key: 'p1', span: [1, 1], side: null } })).toEqual({ rows: 1, cols: 2, main: { label: 'a', span: [1, 1], side: null } })
  })

  it('不带意图（按当前位置排）：回包没有 intent.layout，版面行列取自回包的网格，不点主图', async () => {
    grant()
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue(okPlan())
    const landed = vi.fn()
    expect(await runQuickLayoutArrange(['p1', 'p2'], undefined, landed)).toBe('applied')
    expect(lastRequest()).not.toHaveProperty('intent')
    expect(landed.mock.calls[0][0]).toEqual({ rows: 1, cols: 2 })
    // 网格说不出（后端没回网格）= 说不出版面，不说错
    const base = okPlan() as Extract<QuickLayoutResponse, { ok: true }>
    expect(arrangedLayoutOf({ ...base, grid: null })).toBeUndefined()
  })

  it('没排成（求解失败）：不回调版面', async () => {
    grant()
    seed(panel('p1', { nativeW: 85 }), panel('p2', { nativeW: 85 }))
    quickLayoutPlan.mockResolvedValue({ ok: false, code: 'not_converged' })
    const landed = vi.fn()
    expect(await runQuickLayoutArrange(['p1', 'p2'], intent, landed)).toBe('failed')
    expect(landed).not.toHaveBeenCalled()
  })
})
