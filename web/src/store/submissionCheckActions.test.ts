/**
 * 投稿核对的落地（ADR 0216）：收集每块画布、逐块画布各记一条历史（非激活画布进它自己的撤销栈）、
 * 等待期间画布被改过就丢弃、停止后回来的结果丢弃、失败不改任何东西、点过的记「已改」。
 * 计算不在这里（`tests/test_submissioncheck*.py`），这里只桩 `submissionCheckPlan`。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { formatMessage, literal } from '@/i18n'
import type { SubmissionCheckRequirement, SubmissionCheckResponse } from '@/lib/api'
import { type PanelObject, type TextObject } from '@/types/document'

const submissionCheckPlan = vi.fn()
const requestRender = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  submissionCheckPlan: (...a: unknown[]) => submissionCheckPlan(...a),
}))
const runQuickLayoutToWidth = vi.fn()
vi.mock('./quickLayoutActions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./quickLayoutActions')>()),
  runQuickLayoutToWidth: (...a: unknown[]) => runQuickLayoutToWidth(...a),
}))
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: (...a: unknown[]) => requestRender(...a),
}))

import { captureFigureSnapshotSave, invalidateFigureSnapshots, mergeSavedFigureSnapshots, useDocumentStore } from './documentStore'
import { renderKeyOf, useRenderStore } from './renderStore'
import { useUiStore } from './uiStore'
import {
  closeSubmitDialog,
  columnChoices,
  fixTarget,
  layoutCanvasToWidth,
  layoutChoices,
  openConfirm,
  openSubmitDialog,
  runSubmitCheck,
  setSubmitJournal,
  stopSubmitCheck,
  useSubmitStore,
} from './submissionCheckActions'
import { oldProject } from '@/test/oldProject'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const s = () => useDocumentStore.getState()

const panel = (id: string, partial: Partial<PanelObject> = {}): PanelObject =>
  ({
    id,
    type: 'panel',
    x: 0,
    y: 0,
    w: 81.3,
    h: 60,
    fileId: `f_${id}.pdf`,
    fileKind: 'pdf',
    nativeW: 81.3,
    nativeH: 60,
    script: `${id}.py`,
    overrides: [],
    ...partial,
  }) as PanelObject

const text = (id: string, t: string): TextObject =>
  ({ id, type: 'text', text: t, sizePt: 8, bold: true, color: '#000', align: 'left', x: 1, y: 1, w: 5, h: 4 }) as TextObject

/** 两块画布：A（激活）一张 81.3 mm 的图；B 一张图 + 一个子图标签 */
async function seedTwo(): Promise<{ a: string; b: string }> {
  await s().switchDocument(oldProject(), 'd_submit')
  const a = s().activeCanvasId
  s().commit(literal('放入'), (d) => {
    d.page.w = 81.3
    d.page.h = 60
    d.objects.push(panel('pa'))
  })
  const b = s().addCanvas('B')
  s().commit(literal('放入'), (d) => {
    d.page.w = 81.3
    d.page.h = 60
    d.objects.push(panel('pb'), text('tb', '(a)'))
  })
  s().switchCanvas(a)
  return { a, b }
}

const req = (partial: Partial<SubmissionCheckRequirement>): SubmissionCheckRequirement => ({
  id: 'v1:page_columns#single',
  aliases: [],
  check: 'width_final',
  relation: 'eq',
  value: 89,
  unit: 'mm',
  strength: 'unspecified',
  stage: 'any',
  source_state: 'preflight',
  conditions: { column: 'single' },
  origin: { catalog: 'v1', path: 'page_columns' },
  state: 'fixed',
  per_canvas: [],
  ...partial,
})

const widened = (ids: { a: string; b: string }): Extract<SubmissionCheckResponse, { ok: true }> => ({
  ok: true,
  canvases: [
    { key: ids.a, page: { w: 89, h: 65.7 }, figures: [{ key: 'pa', box: [0, 0, 89, 65.7], patches: [{ gid: 'figure', prop: 'size_mm', value: [89, 65.7] }] }] },
    { key: ids.b, page: { w: 81.3, h: 60 }, figures: [{ key: 'pb', box: [0, 0, 81.3, 60], patches: [] }] },
  ],
  requirements: [
    req({ per_canvas: [{ canvas: ids.a, state: 'fixed' }, { canvas: ids.b, state: 'confirm' }], state: 'confirm' }),
  ],
  skipped: [],
})

const JOURNAL = { id: 'nature', label: 'Nature', binding: { id: 'journal-base-v1' } }

beforeEach(() => {
  submissionCheckPlan.mockReset()
  requestRender.mockReset()
  useSubmitStore.setState({ open: false, seq: 0, phase: 'setup', journal: null, busy: false, pendingId: null, canvases: [], requirements: [], done: {}, failure: null })
})

describe('关掉', () => {
  it('从导出对话框进来的：关闭 / ✕ / 取消回到导出对话框；存好后点「完成」才整个收起；从命令面板进来的直接关', () => {
    useUiStore.getState().setExportOpen(false)
    openSubmitDialog('export')
    closeSubmitDialog()
    expect(useSubmitStore.getState().open).toBe(false)
    expect(useUiStore.getState().exportOpen).toBe(true)

    useUiStore.getState().setExportOpen(false)
    openSubmitDialog('export')
    closeSubmitDialog({ toParent: false })
    expect(useUiStore.getState().exportOpen).toBe(false)

    openSubmitDialog()
    closeSubmitDialog()
    expect(useUiStore.getState().exportOpen).toBe(false)
  })
})

describe('收集', () => {
  it('每块画布一项：图的全量覆盖与整图框、画布上的文字只量不改、只有一张图才说 only_figure', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockResolvedValue(widened(ids))
    await runSubmitCheck()
    const body = submissionCheckPlan.mock.calls[0][0]
    expect(body.journal_id).toBe('nature')
    expect(body.accept).toEqual([])
    const [ca, cb] = body.canvases
    expect(ca).toMatchObject({ key: ids.a, only_figure: true, canvas_texts: [], canvas_labels_known: true })
    expect(ca.panels).toEqual([{ key: 'pa', id: 'f_pa.pdf', patches: [], box: [0, 0, 81.3, 60] }])
    expect(cb).toMatchObject({ key: ids.b, only_figure: false, canvas_labels_known: true })
    expect(cb.canvas_texts).toEqual([{ size_pt: 8, family: null, panel_label: true, label: '(a)', bold: true }])
  })

  it('一个字母却不是 (a) 写法的文字 = 认不全子图标签；位图 / 锁住的图那块画布先不带', async () => {
    const ids = await seedTwo()
    s().commit(literal('加'), (d) => {
      d.objects.push(text('ta', 'b'))
    })
    s().commitCanvas(ids.b, literal('锁'), (d) => {
      ;(d.objects[0] as PanelObject).locked = true
    })
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockResolvedValue({ ...widened(ids), canvases: [widened(ids).canvases[0]] })
    await runSubmitCheck()
    const body = submissionCheckPlan.mock.calls[0][0]
    expect(body.canvases.map((c: { key: string }) => c.key)).toEqual([ids.a])
    expect(body.canvases[0].canvas_labels_known).toBe(false)
    expect(useSubmitStore.getState().canvases.find((c) => c.id === ids.b)?.skipped).toBe('not_editable')
  })
})

describe('落地', () => {
  it('当前打开的画布改了图宽也直接落成最终框（重画回来之前保存，导出也不越出页面；Codex #2438 P1）', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockResolvedValue(widened(ids))
    await runSubmitCheck()
    const pa = s().doc.objects.find((o) => o.id === 'pa') as PanelObject
    expect([pa.w, pa.h]).toEqual([89, 65.7])
    expect([pa.nativeW, pa.nativeH]).toEqual([89, 65.7])
  })

  it('不在当前打开的画布改了图宽：框直接是新的整图框（不留等重画的过渡框，导出照它摆不会越出页面）', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockResolvedValue({
      ok: true,
      canvases: [
        { key: ids.a, page: { w: 81.3, h: 60 }, figures: [{ key: 'pa', box: [0, 0, 81.3, 60], patches: [] }] },
        { key: ids.b, page: { w: 89, h: 65.7 }, figures: [{ key: 'pb', box: [0, 0, 89, 65.7], patches: [{ gid: 'figure', prop: 'size_mm', value: [89, 65.7] }] }] },
      ],
      requirements: [],
      skipped: [],
    })
    await runSubmitCheck()
    const b = s().canvases.find((c) => c.id === ids.b)!
    expect(b.page).toMatchObject({ w: 89, h: 65.7 })
    const pb = b.objects.find((o) => o.id === 'pb') as PanelObject
    expect([pb.x, pb.y, pb.w, pb.h]).toEqual([0, 0, 89, 65.7])
    expect([pb.nativeW, pb.nativeH]).toEqual([89, 65.7])
  })

  it('改到的每块画布各记一条「投稿核对」：激活画布进当前栈，非激活画布进它自己的栈，切过去能撤销', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    const res = widened(ids)
    res.canvases[1] = { key: ids.b, page: { w: 89, h: 65.7 }, figures: [{ key: 'pb', box: [0, 0, 89, 65.7], patches: [{ gid: 'figure', prop: 'size_mm', value: [89, 65.7] }] }] }
    submissionCheckPlan.mockResolvedValue(res)
    expect(await runSubmitCheck()).toBeNull()
    expect(s().doc.page.w).toBe(89)
    expect(formatMessage(s().past.at(-1)!.label)).toBe(formatMessage(literal('投稿核对')))
    const pastBefore = s().past.length
    s().switchCanvas(ids.b)
    expect(s().doc.page.w).toBe(89)
    expect((s().doc.objects[0] as PanelObject).overrides).toEqual([{ gid: 'figure', prop: 'size_mm', value: [89, 65.7] }])
    s().undo()
    expect(s().doc.page.w).toBe(81.3)
    expect(pastBefore).toBeGreaterThan(0)
    // 第一次核对时的页宽留着：左列说「81.3 → 89 mm」
    expect(useSubmitStore.getState().canvases.map((c) => c.fromW)).toEqual([81.3, 81.3])
    expect(useSubmitStore.getState().phase).toBe('result')
  })

  describe('单图画布按图本身的尺寸交（文档里的页面只是默认值）', () => {
    /** 177.8 × 243.8 的图缩进默认的 150 × 100 页面，旁边一条 4 pt 的文字标注 */
    async function seedShrunk(withText = false): Promise<string> {
      await s().switchDocument(oldProject(), 'd_single')
      s().commit(literal('放入'), (d) => {
        delete d.pageView
        d.page.w = 150
        d.page.h = 100
        d.objects = [panel('pt', { x: 20, y: 0, w: 71.12, h: 97.52, nativeW: 177.8, nativeH: 243.8 })]
        if (withText) d.objects.push({ ...text('tt', 'n = 5'), x: 30, y: 10, sizePt: 4 })
      })
      openSubmitDialog()
      setSubmitJournal(JOURNAL)
      return s().activeCanvasId
    }
    const reply = (key: string, page: { w: number; h: number }, box: [number, number, number, number], patches: { gid: string; prop: string; value: unknown }[] = []) =>
      ({ ok: true, canvases: [{ key, page, figures: [{ key: 'pt', box, patches }] }], requirements: [], skipped: [] }) as unknown as SubmissionCheckResponse

    it('发出去的页面 = 图幅、缩放 = 1；没改动就不动文档、不记历史', async () => {
      const id = await seedShrunk()
      const before = structuredClone(s().doc)
      const depth = s().past.length
      submissionCheckPlan.mockResolvedValue(reply(id, { w: 177.8, h: 243.8 }, [0, 0, 177.8, 243.8]))
      expect(await runSubmitCheck()).toBeNull()
      const sent = submissionCheckPlan.mock.calls[0][0].canvases[0]
      expect(sent.page.w).toBeCloseTo(177.8)
      expect(sent.page.h).toBeCloseTo(243.8)
      expect(sent.panels[0].box.map((v: number) => Math.round(v * 10) / 10)).toEqual([0, 0, 177.8, 243.8])
      expect(s().doc).toEqual(before)
      expect(s().past.length).toBe(depth)
      expect(useSubmitStore.getState().canvases[0].fromW).toBeCloseTo(177.8)
    })

    it('改了图宽：文档落成图幅大小，标注跟着图等比换算；一步撤销回原样', async () => {
      const id = await seedShrunk(true)
      const before = structuredClone(s().doc)
      submissionCheckPlan.mockResolvedValue(
        reply(id, { w: 140, h: 192 }, [0, 0, 140, 192], [{ gid: 'figure', prop: 'size_mm', value: [140, 192] }]),
      )
      expect(await runSubmitCheck()).toBeNull()
      expect(submissionCheckPlan.mock.calls[0][0].canvases[0].canvas_texts[0].size_pt).toBeCloseTo(10)
      expect(s().doc.page).toMatchObject({ w: 140, h: 192 })
      const [p, t] = s().doc.objects as [PanelObject, TextObject]
      expect([p.x, p.y, p.w, p.h].map((v) => Math.round(v))).toEqual([0, 0, 140, 192])
      expect(t.x).toBeCloseTo(25)
      expect(t.sizePt).toBeCloseTo(10)
      s().undo()
      expect(s().doc.objects).toEqual(before.objects)
      expect(s().doc.page).toEqual(before.page)
    })

    it('标记了按页面显示、或有两张图的画布：照旧按页面', async () => {
      const id = await seedShrunk()
      submissionCheckPlan.mockResolvedValue(reply(id, { w: 150, h: 100 }, [20, 0, 71.12, 97.52]))
      s().commit(literal('按页面'), (d) => {
        d.pageView = true
      })
      await runSubmitCheck()
      expect(submissionCheckPlan.mock.calls[0][0].canvases[0].page).toEqual({ w: 150, h: 100 })
    })
  })

  it('没改动的画布不记历史', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockResolvedValue(widened(ids))
    await runSubmitCheck()
    s().switchCanvas(ids.b)
    expect(s().past.map((e) => formatMessage(e.label))).not.toContain(formatMessage(literal('投稿核对')))
  })

  it('等待期间画布被改过：不写、重放 worker、回起步页说一句', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockImplementation(async () => {
      s().commitCanvas(ids.b, literal('手改'), (d) => {
        d.page.h = 70
      })
      return widened(ids)
    })
    expect(await runSubmitCheck()).toBe('stale')
    expect(s().doc.page.w).toBe(81.3)
    expect(requestRender).toHaveBeenCalled()
    expect(useSubmitStore.getState()).toMatchObject({ phase: 'setup', failure: 'stale', busy: false })
  })

  it('核对开始前已排队的自动保存在等待期间落盘（回执写回 figureSnapshot）：不算用户改过，第一次就写进去（#2919）', async () => {
    // 复现：导出 → 投稿核对。顶栏「正在保存…」那一次自动保存的回执，恰好在计划请求在路上时回来，
    // 把 `figureSnapshot` 合进面板对象。它是保存链写回的派生证据，不是用户编辑；
    // 旧判据拿整个对象 JSON 比，第一次必报「画布被改过」，第二次回执已合入才过。
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockImplementation(async () => {
      mergeSavedFigureSnapshots(captureFigureSnapshotSave(s().buildProject()), {
        pa: { version: 1, sourceId: 'f_pa.pdf', patchHash: 'h', receiptId: 'r', snapshotId: 's' },
      })
      return widened(ids)
    })
    expect(await runSubmitCheck()).toBeNull()
    expect(s().doc.page.w).toBe(89)
    expect(useSubmitStore.getState()).toMatchObject({ phase: 'result', failure: null, busy: false })
  })

  it('同样的自动保存回执落盘时用户也真的改了图：照样报「画布被改过」', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockImplementation(async () => {
      mergeSavedFigureSnapshots(captureFigureSnapshotSave(s().buildProject()), {
        pa: { version: 1, sourceId: 'f_pa.pdf', patchHash: 'h', receiptId: 'r', snapshotId: 's' },
      })
      s().commit(literal('手改'), (d) => {
        d.page.h = 70
      })
      return widened(ids)
    })
    expect(await runSubmitCheck()).toBe('stale')
    expect(s().doc.page.w).toBe(81.3)
  })

  it('重开后挂着存档预览的图：后端第一次真跑脚本摘掉存档是核对自己引起的，不算「核对途中被改过」（#2866）', async () => {
    const ids = await seedTwo()
    // 重开后的样子：面板带着存档引用（只是存档预览，没真渲染过）
    s().commit(literal('存档'), (d) => {
      const pa = d.objects.find((o) => o.id === 'pa') as PanelObject
      pa.figureSnapshot = { version: 1, sourceId: 'f_pa.pdf', patchHash: 'h1', receiptId: 'r1', snapshotId: 's1' }
    })
    // 引擎真跑脚本 = 存档作废（与 `figure.snapshot_invalidated` 同一个写入口）；核对请求里同样会跑
    const execute = (ids_: string[]) => invalidateFigureSnapshots(ids_)
    requestRender.mockImplementation((p: PanelObject) => execute([p.fileId]))
    submissionCheckPlan.mockImplementation(async () => {
      execute(['f_pa.pdf'])
      return widened(ids)
    })
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    expect((s().doc.objects.find((o) => o.id === 'pa') as PanelObject).figureSnapshot).toBeDefined()
    expect(await runSubmitCheck()).toBeNull()
    expect(useSubmitStore.getState()).toMatchObject({ phase: 'result', failure: null })
    expect((s().doc.objects.find((o) => o.id === 'pa') as PanelObject).figureSnapshot).toBeUndefined()
    expect(s().doc.page.w).toBe(89)
  })

  it('存档摘掉但请求的那次渲染还在途中：等它进入终态再出发，不提前取起步样子（#2866）', async () => {
    const ids = await seedTwo()
    s().commit(literal('存档'), (d) => {
      const pa = d.objects.find((o) => o.id === 'pa') as PanelObject
      pa.figureSnapshot = { version: 1, sourceId: 'f_pa.pdf', patchHash: 'h1', receiptId: 'r1', snapshotId: 's1' }
    })
    const pa = () => s().doc.objects.find((o) => o.id === 'pa') as PanelObject
    // 用户代码一起跑存档就作废，但这次渲染还没回来
    requestRender.mockImplementation((p: PanelObject) => {
      invalidateFigureSnapshots([p.fileId])
      useRenderStore.getState().patch(renderKeyOf(pa()), { status: 'rendering' })
    })
    submissionCheckPlan.mockResolvedValue(widened(ids))
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    const run = runSubmitCheck()
    await new Promise((r) => setTimeout(r, 20))
    expect(pa().figureSnapshot).toBeUndefined()
    expect(submissionCheckPlan).not.toHaveBeenCalled() // 渲染没回来：还在等
    useRenderStore.getState().patch(renderKeyOf(pa()), { status: 'error' })
    expect(await run).toBeNull()
    expect(submissionCheckPlan).toHaveBeenCalledTimes(1)
  })

  it('停止之后回来的结果丢弃', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    let release: (v: SubmissionCheckResponse) => void = () => {}
    submissionCheckPlan.mockReturnValue(new Promise<SubmissionCheckResponse>((r) => (release = r)))
    const run = runSubmitCheck()
    expect(useSubmitStore.getState().phase).toBe('running')
    stopSubmitCheck()
    expect(useSubmitStore.getState()).toMatchObject({ phase: 'setup', busy: false })
    release(widened(ids))
    expect(await run).toBe('stale')
    expect(s().doc.page.w).toBe(81.3)
    expect(useSubmitStore.getState().phase).toBe('setup')
  })

  it('失败体与请求抛错：什么都不改；没授权顺手刷新授权状态', async () => {
    await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    submissionCheckPlan.mockResolvedValue({ ok: false, code: 'not_licensed' })
    expect(await runSubmitCheck()).toBe('not_licensed')
    submissionCheckPlan.mockRejectedValue(new Error('net'))
    expect(await runSubmitCheck()).toBe('failed')
    expect(s().doc.page.w).toBe(81.3)
    expect(useSubmitStore.getState().phase).toBe('setup')
  })

  it('返回里有没发过的图：整份作废', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    const res = widened(ids)
    res.canvases[0].figures[0].key = 'nope'
    submissionCheckPlan.mockResolvedValue(res)
    expect(await runSubmitCheck()).toBe('failed')
    expect(s().doc.page.w).toBe(81.3)
  })
})

describe('逐条一键改', () => {
  it('点过、改成了的记 fixed；之后再算一次它变成「满足、没按钮」时仍记着', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    const max = req({ id: 'v2:max', check: 'font_size_max', relation: 'lte', value: 7, unit: 'pt', source_state: 'confirm', conditions: {} })
    submissionCheckPlan.mockResolvedValueOnce({
      ...widened(ids),
      requirements: [{ ...max, state: 'fixable', per_canvas: [{ canvas: ids.a, state: 'fixable', target: { op: 'text.size', size_pt: 7 } }] }],
    })
    await runSubmitCheck()
    let st = useSubmitStore.getState()
    expect(fixTarget(st.requirements[0])).toEqual({ op: 'text.size', size_pt: 7 })
    expect(openConfirm(st.requirements, st.done).map((r) => r.id)).toEqual(['v2:max'])

    submissionCheckPlan.mockResolvedValueOnce({ ...widened(ids), requirements: [{ ...max, state: 'fixed', per_canvas: [{ canvas: ids.a, state: 'fixed' }] }] })
    await runSubmitCheck(['v2:max'], 'v2:max')
    expect(submissionCheckPlan.mock.calls[1][0].accept).toEqual(['v2:max'])
    st = useSubmitStore.getState()
    expect(st.done['v2:max']).toBe('fixed')

    // 第三次（点别的）：它已满足，组件回 confirm、没按钮——仍算处理过
    submissionCheckPlan.mockResolvedValueOnce({ ...widened(ids), requirements: [{ ...max, state: 'confirm', per_canvas: [{ canvas: ids.a, state: 'confirm' }] }] })
    await runSubmitCheck(['v2:other'])
    st = useSubmitStore.getState()
    expect(st.done['v2:max']).toBe('fixed')
    expect(openConfirm(st.requirements, st.done)).toEqual([])
  })

  it('只在一块画布上改成了：不记已改，仍在「需要你确认」里', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    const max = req({ id: 'v2:max', check: 'font_size_max', relation: 'lte', value: 7, unit: 'pt', source_state: 'confirm', conditions: {} })
    submissionCheckPlan.mockResolvedValueOnce({
      ...widened(ids),
      requirements: [{ ...max, state: 'confirm', per_canvas: [{ canvas: ids.a, state: 'fixed' }, { canvas: ids.b, state: 'confirm' }] }],
    })
    useSubmitStore.setState({ phase: 'result' })
    await runSubmitCheck(['v2:max'], 'v2:max')
    const st = useSubmitStore.getState()
    expect(st.done['v2:max']).toBeUndefined()
    expect(openConfirm(st.requirements, st.done).map((r) => r.id)).toEqual(['v2:max'])
  })

  it('某块画布上要选栏宽：两档按宽度排好，带栏名', () => {
    const reqs = [
      req({ id: 'v1:page_columns#double', value: 183, conditions: { column: 'double' }, per_canvas: [{ canvas: 'c3', state: 'choose', target: { op: 'canvas.width', width_mm: 183 } }] }),
      req({ id: 'v1:page_columns#single', per_canvas: [{ canvas: 'c3', state: 'choose', target: { op: 'canvas.width', width_mm: 89 } }, { canvas: 'c1', state: 'fixed' }] }),
    ]
    expect(columnChoices(reqs, 'c3')).toEqual([
      { id: 'v1:page_columns#single', widthMm: 89, column: 'single', judged: true },
      { id: 'v1:page_columns#double', widthMm: 183, column: 'double', judged: true },
    ])
    expect(columnChoices(reqs, 'c1')).toEqual([])
  })
})

describe('多图画布排到一档栏宽', () => {
  const widths = [
    req({ id: 'v1:page_columns#single', value: 57, conditions: { column: 'single' }, source_state: 'confirm' }),
    req({ id: 'v1:page_columns#double', value: 121, conditions: { column: 'double' }, source_state: 'confirm' }),
    req({ id: 'v2:w184', value: 184, conditions: {}, source_state: 'confirm' }),
    req({ id: 'v2:w184b', value: 184, conditions: {}, source_state: 'confirm' }),
  ]
  it('几张图、宽度不是任何一档：每档一颗按钮（同宽合一）；一张图或已是某一档就没有', () => {
    expect(layoutChoices(widths, 150, 4).map((l) => l.widthMm)).toEqual([57, 121, 184])
    expect(layoutChoices(widths, 150, 1)).toEqual([])
    expect(layoutChoices(widths, 121.2, 4)).toEqual([])
  })

  it('点了：切到那块画布、排到那个宽、再核对一次；排版没成就不再核对', async () => {
    const ids = await seedTwo()
    openSubmitDialog()
    setSubmitJournal(JOURNAL)
    useSubmitStore.setState({ phase: 'result' })
    runQuickLayoutToWidth.mockResolvedValueOnce('applied')
    submissionCheckPlan.mockResolvedValue(widened(ids))
    expect(await layoutCanvasToWidth(ids.b, 121)).toBeNull()
    expect(s().activeCanvasId).toBe(ids.b)
    expect(runQuickLayoutToWidth).toHaveBeenCalledWith(121)
    expect(submissionCheckPlan).toHaveBeenCalledTimes(1)
    runQuickLayoutToWidth.mockResolvedValueOnce('failed')
    expect(await layoutCanvasToWidth(ids.a, 121)).toBe('failed')
    expect(submissionCheckPlan).toHaveBeenCalledTimes(1)
  })
})
