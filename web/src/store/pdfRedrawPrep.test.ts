// QA 1207 P1-1：导出前，字体有问题（Type 3 / 缺字）的 PDF 原件默认换成脚本重画——一次可撤销的文档提交，
// 先试画、试不过的保留原件（与位图的 bitmapRedrawPrep 同一纪律）
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { type PanelObject } from '@/types/document'
import type { PanelFontFacts, PanelInfo } from '@/lib/api'
import { useDocumentStore } from './documentStore'
import { useAssetStore } from './assetStore'
import { pdfFontFactsOf, pdfRedrawSettled, usePdfFontFacts } from './pdfFontFacts'
import { useInteractionStore } from './interactionStore'
import { prepareScriptedPdfOriginalsForRedraw } from './actions'
import { setCurrentProjectId } from '@/lib/session'
import { REDRAW_FRAME_OVERRIDE } from '@/lib/scriptedBitmaps'
import { oldProject } from '@/test/oldProject'

const fetchFacts = vi.hoisted(() => vi.fn())
const render = vi.hoisted(() => vi.fn(async (..._a: unknown[]) => ({ rev: 1, svg: '<svg/>', manifest: { size_mm: [120, 80], elements: [] } })))
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  fetchPanelFontFacts: (...a: unknown[]) => fetchFacts(...a),
  engineRender: (...a: unknown[]) => render(...a),
}))
vi.mock('./styleWork', () => ({ hasPendingStyleWork: () => false }))

const facts = (extra: Partial<PanelFontFacts> = {}): PanelFontFacts =>
  ({ id: 'plot.pdf', readable: true, type3: false, missing_glyphs: false, not_embedded: false, ...extra })
const pdf = (extra: Partial<PanelObject> = {}): PanelObject => ({
  id: 'p', type: 'panel', fileId: 'plot.pdf', fileKind: 'pdf', script: 'figure.py', figureFrame: 1,
  nativeW: 120, nativeH: 80, x: 10, y: 10, w: 60, h: 40, overrides: [], ...extra,
})
const S = () => useDocumentStore.getState()
const byId = (id: string) => S().doc.objects.find((o) => o.id === id) as PanelObject
const asset = (mtime: number) => ({ id: 'plot.pdf', kind: 'pdf', mtime, script: 'figure.py' }) as unknown as PanelInfo

async function seed(...panels: PanelObject[]) {
  await S().switchDocument(oldProject(), 'pdf-redraw-prep-test')
  S().commit(literal('seed'), (d) => { d.objects.push(...panels) })
  useDocumentStore.setState({ past: [], future: [] })
}

beforeEach(async () => {
  fetchFacts.mockReset().mockResolvedValue(facts({ type3: true }))
  render.mockClear()
  setCurrentProjectId('A')
  useAssetStore.setState({ byId: { 'plot.pdf': asset(1) } })
  usePdfFontFacts.getState().clear()
  // 成组的面板：组只是 groupId 标记，对象仍在 doc.objects 的平铺列表里
  await seed(pdf(), pdf({ id: 'g', x: 80, groupId: 'grp' }))
})

describe('prepareScriptedPdfOriginalsForRedraw', () => {
  it.each(['A → B', 'A → B → A'])('旧项目字体请求收尾后，导出仍等当前代同名文件的实测结果（%s）', async route => {
    let finishOld!: (value: PanelFontFacts) => void
    let finishNow!: (value: PanelFontFacts) => void
    fetchFacts.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { finishNow = resolve }))
    const old = usePdfFontFacts.getState().ensure('plot.pdf')
    setCurrentProjectId('B')
    usePdfFontFacts.getState().clear()
    if (route === 'A → B → A') {
      setCurrentProjectId('A')
      usePdfFontFacts.getState().clear()
    }
    const current = usePdfFontFacts.getState().ensure('plot.pdf')
    finishOld(facts({ type3: false }))
    await old
    expect(pdfFontFactsOf('plot.pdf')).toBeUndefined()
    const pending = prepareScriptedPdfOriginalsForRedraw(['p'])
    // 本轮微任务里只可能消费到旧请求的收尾，当前事实下一轮才返回。
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(render).not.toHaveBeenCalled()
    finishNow(facts({ type3: true }))
    await current
    expect(await pending).toEqual({ p: 'redrawn' })
    expect(byId('p').overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    expect(fetchFacts).toHaveBeenCalledTimes(2)
    expect(render).toHaveBeenCalledTimes(1)
  })

  it('还没问过字体事实就点导出：先等事实，再试画、一次提交（含成组的面板）', async () => {
    expect(pdfFontFactsOf('plot.pdf')).toBeUndefined()
    const out = await prepareScriptedPdfOriginalsForRedraw(['p', 'g'])
    expect(out).toEqual({ p: 'redrawn', g: 'redrawn' })
    expect(fetchFacts).toHaveBeenCalledTimes(1)
    // 试画带的就是提交的那一条 override
    expect(render).toHaveBeenCalledWith('plot.pdf', [REDRAW_FRAME_OVERRIDE])
    expect(byId('p').overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    expect(byId('g').overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    expect(S().past).toHaveLength(1)
    S().undo()
    expect(byId('p').overrides).toEqual([])
    expect(byId('g').overrides).toEqual([])
  })

  it('缺字同样重画', async () => {
    fetchFacts.mockResolvedValue(facts({ missing_glyphs: true }))
    expect(await prepareScriptedPdfOriginalsForRedraw(['p'])).toEqual({ p: 'redrawn' })
  })

  it('字体没嵌入（脚本开着 use14corefonts）同样重画', async () => {
    fetchFacts.mockResolvedValue(facts({ not_embedded: true }))
    expect(await prepareScriptedPdfOriginalsForRedraw(['p'])).toEqual({ p: 'redrawn' })
  })

  it('字体没问题：不试画、不提交、结果里没有它', async () => {
    fetchFacts.mockResolvedValue(facts())
    expect(await prepareScriptedPdfOriginalsForRedraw(['p', 'g'])).toEqual({})
    expect(render).not.toHaveBeenCalled()
    expect(S().past).toHaveLength(0)
    expect(byId('p').overrides).toEqual([])
  })

  it('读不出 / 请求失败：当作没问题，保留原件', async () => {
    fetchFacts.mockRejectedValue(new Error('down'))
    expect(await prepareScriptedPdfOriginalsForRedraw(['p'])).toEqual({})
    expect(render).not.toHaveBeenCalled()
    expect(S().past).toHaveLength(0)
  })

  it('试画失败的保留原件，成功的照换；整个导出不被拖垮', async () => {
    S().commit(literal('more'), (d) => { d.objects.push(pdf({ id: 'q', fileId: 'other.pdf', x: 150 })) })
    useDocumentStore.setState({ past: [], future: [] })
    useAssetStore.setState({ byId: { 'plot.pdf': asset(1), 'other.pdf': { ...asset(1), id: 'other.pdf' } as PanelInfo } })
    fetchFacts.mockImplementation(async (id: string) => facts({ id, type3: true }))
    render.mockImplementation(async (id: unknown) => {
      if (id === 'other.pdf') throw new Error('script failed')
      return { rev: 1, svg: '<svg/>', manifest: { size_mm: [120, 80], elements: [] } }
    })
    const out = await prepareScriptedPdfOriginalsForRedraw(['p', 'q'])
    expect(out).toEqual({ p: 'redrawn', q: 'kept' })
    expect(byId('p').overrides).toEqual([REDRAW_FRAME_OVERRIDE])
    expect(byId('q').overrides).toEqual([])
    expect(S().past).toHaveLength(1)
  })

  it('等待期间文档变了：一张都不换（结果不再算数）', async () => {
    render.mockImplementationOnce(async () => {
      S().commit(literal('user edit'), (d) => { d.objects.push(pdf({ id: 'z', fileId: 'z.pdf', script: null })) })
      return { rev: 1, svg: '<svg/>', manifest: { size_mm: [120, 80], elements: [] } }
    })
    const out = await prepareScriptedPdfOriginalsForRedraw(['p'])
    expect(out).toEqual({ p: 'kept' })
    expect(byId('p').overrides).toEqual([])
  })

  it('带编辑 / 没脚本 / 隐藏的面板不进结果', async () => {
    S().commit(literal('x'), (d) => {
      d.objects.push(pdf({ id: 'e', overrides: [{ gid: 'axes_0.title', prop: 'text', value: 'x' }] }))
      d.objects.push(pdf({ id: 'n', script: null }))
      d.objects.push(pdf({ id: 'h', hidden: true }))
    })
    expect(await prepareScriptedPdfOriginalsForRedraw(['e', 'n', 'h'])).toEqual({})
    expect(render).not.toHaveBeenCalled()
  })

  it('静默路径（auto）：失败 / 缺字有定论的文件一次都不再试；导出前那条（非 auto）照旧每次都试', async () => {
    render.mockRejectedValueOnce(new Error('script failed'))
    expect(await prepareScriptedPdfOriginalsForRedraw(['p'], { auto: true })).toEqual({ p: 'kept' })
    expect(render).toHaveBeenCalledTimes(1)
    // auto 再来：已记为定论，不问事实、不试画，结果里也没有它
    expect(await prepareScriptedPdfOriginalsForRedraw(['p', 'g'], { auto: true })).toEqual({})
    expect(render).toHaveBeenCalledTimes(1)
    // 用户点导出：不受那份记忆约束
    expect(await prepareScriptedPdfOriginalsForRedraw(['p'])).toEqual({ p: 'redrawn' })
    expect(render).toHaveBeenCalledTimes(2)
  })

  it('静默路径：只读窗口 / 手势进行中，试画回来也不提交、不记成定论', async () => {
    let done: (v: { rev: number; svg: string; manifest: { size_mm: number[]; elements: never[] } }) => void = () => {}
    render.mockImplementationOnce(() => new Promise((r) => { done = r }))
    const pending = prepareScriptedPdfOriginalsForRedraw(['p'], { auto: true })
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1))
    useInteractionStore.getState().begin('move')
    done({ rev: 1, svg: '<svg/>', manifest: { size_mm: [120, 80], elements: [] } })
    expect(await pending).toEqual({ p: 'kept' })
    useInteractionStore.getState().end()
    expect(byId('p').overrides).toEqual([])
    expect(pdfRedrawSettled('plot.pdf')).toBe(false)
    expect(S().past).toHaveLength(0)
  })
})
