/** 右栏「参考图」一行：外发说明、加图 / 粘贴 / 去掉、做到了什么如实说、过期的结果不套用。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigureLook, aiDataFigurePropose, ApiError } from '@/lib/api'
import { prepareAttachment } from '@/lib/aiAttachments'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { CandidateStage } from './CandidateStage'
import { DataPanel } from './DataPanel'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureLook: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/lib/aiAttachments', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/aiAttachments')>()),
  prepareAttachment: vi.fn(),
  blobToBase64: vi.fn(async () => 'QUJD'),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)
const readLook = vi.mocked(aiDataFigureLook)

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const line = () => q('[data-reference-line]')!.textContent
const flush = () => act(async () => { for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0)) })
const file = (name = 'fig.png', type = 'image/png') => new File(['x'], name, { type })
const answered = (look?: unknown) => ({ kind: 'candidates', session: 'S2', dropped: [], items: [{ id: 'c1', title_code: 'bar_error', why_code: 'bar_error', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/c1', thumbnail_status: 'pending' }], ...(look ? { look } : {}) }) as never
const done = (over: object = {}) => ({ matched: true, unmet: [], known: true, colors: true, ...over })
const add = async (f = file()) => { await act(async () => void useDataFigureStore.getState().setReference(f)); await flush(); await act(async () => useDataFigureStore.setState((st) => ({ thumbs: Object.fromEntries(st.candidates.map((c) => [c.id, 'ready' as const])) }))) }

beforeEach(async () => {
  propose.mockReset()
  readLook.mockReset().mockResolvedValue({ look: { chart: 'bar', panels: 1 } })
  vi.mocked(prepareAttachment).mockReset().mockImplementation(async (f) => ({ ok: true, item: { kind: 'image', blob: f, thumb: 'data:,', name: f.name, ext: 'png', size: 1 } }) as never)
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  const roles = { x: 'x', y: 'y', yAll: ['y'], group: 'g', stack: false, yExtra: 0, options: { x: ['x'], y: ['y'], group: ['g'] } }
  useDataFigureStore.setState({ selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles as never, candidates: candidatesFromResponse([{ id: 'c0', title_code: 'points_mean', why_code: 'points_mean', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/c0', thumbnail_status: 'pending' }] as never, 'pa'), thumbs: { c0: 'ready' }, answers: { purpose: 'trend', error: 'sem' }, bindingCaptured: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><DataPanel /></TooltipProvider>))
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useDataFigureStore.getState().clear()
})

describe('右栏「参考图」', () => {
  it('没有图时写明外发（维护者批准的原文）', () => {
    expect(line()).toBe('参考图会发给你连接的 AI，Tavotto 不保存。')
  })

  it('加图：画法放进 answers.look 重出，去掉更早点的目的，别的回答留着；× 去掉后不再带', async () => {
    propose.mockResolvedValue(answered(done()))
    await add()
    expect(propose.mock.lastCall![0].answers).toEqual({ error: 'sem', look: { chart: 'bar', panels: 1 } })
    expect(line()).toBe('已采用参考图的图表类型与配色。')
    expect(q<HTMLImageElement>('[data-reference-pick] img')!.src).toBe('data:image/png;base64,QUJD')
    propose.mockResolvedValue(answered())
    await act(async () => q('[data-reference-remove]')!.click())
    await flush()
    expect(propose.mock.lastCall![0].answers).toEqual({ error: 'sem' })
    expect(line()).toContain('Tavotto 不保存')
  })

  it.each([
    [done({ unmet: ['horizontal', 'log_y'] }), '已采用参考图的样式，以下内容除外：横向排列、纵轴对数刻度。'],
    [done({ matched: false, unmet: ['chart'] }), '当前数据不适用参考图的图表类型，仅采用其配色。'],
    [done({ matched: false, unmet: ['chart'], colors: false }), '当前数据不适用参考图的图表类型，已保留推荐图形。'],
    [done({ matched: false, unmet: ['chart'], known: false, colors: false }), '未能识别参考图的图表类型，已保留推荐图形。'],
  ])('没做到的如实说 %#', async (look, text) => {
    propose.mockResolvedValue(answered(look))
    await add()
    expect(line()).toBe(text)
  })

  it('多个子图时说明按最大的一个画', async () => {
    readLook.mockResolvedValue({ look: { chart: 'bar', panels: 3 } })
    propose.mockResolvedValue(answered(done()))
    await add()
    expect(line()).toBe('参考图包含多个子图，已采用其中最大的一个。')
  })

  it.each([
    ['no_connection', '连接 AI 后即可使用参考图。'],
    ['no_vision', '当前 AI 模型不支持图片，请更换模型后重试。'],
    ['reference_too_large', '图片无法读取，请选择 PNG、JPEG 或 WebP 格式的文件。'],
    ['failed', '参考图分析未完成，请重试。'],
  ])('读不成（%s）：说一句，不重出备选', async (code, text) => {
    readLook.mockRejectedValue(new ApiError('x', 409, { code } as never))
    await add()
    expect(line()).toBe(text)
    expect(propose).not.toHaveBeenCalled()
    expect(q('[data-reference-remove]')).toBeNull()
  })

  it('换的那张没读成：旧画法也去掉，不留看不见的参考图', async () => {
    propose.mockResolvedValue(answered(done()))
    await add()
    readLook.mockRejectedValue(new ApiError('x', 502, { code: 'failed' } as never))
    await add(file('b.png'))
    expect(propose.mock.lastCall![0].answers).toEqual({ error: 'sem' })
    expect(line()).toBe('参考图分析未完成，请重试。')
  })

  it('读图途中去掉了：迟到的结果不套用', async () => {
    let land!: (v: never) => void
    readLook.mockReturnValue(new Promise((r) => (land = r as never)) as never)
    await add()
    await act(async () => useDataFigureStore.getState().clearReference())
    await act(async () => land({ look: { chart: 'box' } } as never))
    await flush()
    expect(propose).not.toHaveBeenCalled()
    expect(useDataFigureStore.getState().answers.look).toBeUndefined()
  })

  it('读图途中换了文件：迟到的结果不套到另一份数据上', async () => {
    let land!: (v: never) => void
    propose.mockResolvedValue(answered())
    readLook.mockReturnValue(new Promise((r) => (land = r as never)) as never)
    await add()
    await act(async () => useDataFigureStore.getState().select({ path: 'b.csv', sheet: null }))
    await act(async () => land({ look: { chart: 'box' } } as never))
    await flush()
    expect(useDataFigureStore.getState().answers.look).toBeUndefined()
    expect(useDataFigureStore.getState().reference).toBeNull()
  })

  it('粘贴截图直接加；在输入框里粘贴不抢', async () => {
    propose.mockResolvedValue(answered(done()))
    const paste = (target: EventTarget) => {
      const e = new Event('paste', { bubbles: true, cancelable: true })
      Object.defineProperty(e, 'clipboardData', { value: { files: [file('shot.png')] } })
      target.dispatchEvent(e)
    }
    const box = document.createElement('textarea')
    host.appendChild(box)
    await act(async () => paste(box))
    await flush()
    expect(readLook).not.toHaveBeenCalled()
    await act(async () => paste(document.body))
    await flush()
    expect(readLook).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['画不出任何图', () => propose.mockResolvedValue({ kind: 'nothing', session: null, dropped: [], reasons: ['no_numeric'] } as never)],
    ['重出请求失败', () => propose.mockRejectedValue(new ApiError('x', 500, { code: 'failed' } as never))],
  ])('加图后%s：不一直写「正在分析」', async (_name, prepare) => {
    prepare()
    await add()
    expect(['nothing', 'failed']).toContain(useDataFigureStore.getState().phase)
    expect(line()).toBe('参考图会发给你连接的 AI，Tavotto 不保存。')
  })

  it('读图途中换文件再切回来：退回原来的状态，迟到的结果不套用', async () => {
    let land!: (v: never) => void
    propose.mockResolvedValue(answered())
    useDataFigureStore.setState({ files: { status: 'ready', entries: [{ path: 'a.csv', size: 1, sheets: [] }, { path: 'b.csv', size: 1, sheets: [] }] } as never })
    await act(async () => useDataFigureStore.getState().clearReference())
    await act(async () => useDataFigureStore.getState().setConfirm('error', 'sd')) // 走一次真的出备选，草稿才留得住
    await flush()
    await act(async () => useDataFigureStore.setState({ thumbs: { c1: 'ready' } }))
    readLook.mockReturnValue(new Promise((r) => (land = r as never)) as never)
    await add()
    expect(line()).toBe('正在分析参考图…')
    const a = useDataFigureStore.getState().selected!
    await act(async () => useDataFigureStore.getState().select({ path: 'b.csv', sheet: null }))
    await act(async () => useDataFigureStore.getState().select(a))
    expect(useDataFigureStore.getState()).toMatchObject({ phase: 'ready', session: 'S2', reference: null, referenceState: null })
    expect(line()).toContain('Tavotto 不保存')
    propose.mockClear()
    await act(async () => land({ look: { chart: 'box' } } as never))
    await flush()
    expect(propose).not.toHaveBeenCalled()
    expect(useDataFigureStore.getState().answers.look).toBeUndefined()
  })

  it('读图期间点了出图：正在用的会话不动，说没有完成', async () => {
    let land!: (v: never) => void
    readLook.mockReturnValue(new Promise((r) => (land = r as never)) as never)
    await add()
    await act(async () => useDataFigureStore.setState({ drawingId: 'c0' }))
    await act(async () => land({ look: { chart: 'box' } } as never))
    await flush()
    expect(propose).not.toHaveBeenCalled()
    expect(useDataFigureStore.getState()).toMatchObject({ session: 'S1', drawingId: 'c0', reference: null, referenceState: 'failed' })
    expect(line()).toBe('参考图分析未完成，请重试。')
  })

  it('读图期间已经画完、草稿收起了：不再重出', async () => {
    let land!: (v: never) => void
    readLook.mockReturnValue(new Promise((r) => (land = r as never)) as never)
    await add()
    await act(async () => useDataFigureStore.setState({ draftOpen: false, draftActive: false }))
    await act(async () => land({ look: { chart: 'box' } } as never))
    await flush()
    expect(propose).not.toHaveBeenCalled()
    expect(useDataFigureStore.getState().referenceState).toBeNull()
  })

  it('重试出备选时，画法和界面上的参考图一起留着', async () => {
    propose.mockResolvedValue(answered(done()))
    await add()
    await act(async () => useDataFigureStore.setState({ phase: 'failed', candidates: [], session: null }))
    await act(async () => useDataFigureStore.getState().retry())
    await flush()
    const st = useDataFigureStore.getState()
    expect('look' in st.answers).toBe(true)
    expect(st.reference?.name).toBe('fig.png')
  })

  it.each([
    ['开着的弹窗', '<div role="dialog" data-state="open"><p id="t" tabindex="0"></p></div>'],
    ['页面外别的地方', '<aside><p id="t" tabindex="0"></p></aside>'],
  ])('在%s里粘贴图片：不接，也不外发', async (_name, html) => {
    const other = document.createElement('div')
    other.innerHTML = html
    document.body.appendChild(other)
    const paste = (target: EventTarget) => {
      const e = new Event('paste', { bubbles: true, cancelable: true })
      Object.defineProperty(e, 'clipboardData', { value: { files: [file('shot.png')] } })
      target.dispatchEvent(e)
      return e.defaultPrevented
    }
    let taken = false
    await act(async () => { taken = paste(other.querySelector('#t')!) })
    // 焦点不在弹窗里也一样：弹窗还盖着
    if (html.includes('dialog')) await act(async () => { taken = paste(document.body) || taken })
    await flush()
    other.remove()
    expect(taken).toBe(false)
    expect(readLook).not.toHaveBeenCalled()
  })

  it('首选图还没画出来时，不先说「已按参考图」', async () => {
    propose.mockResolvedValue(answered(done()))
    await add()
    await act(async () => useDataFigureStore.setState({ thumbs: { c1: 'pending' } }))
    expect(line()).toBe('正在分析参考图…')
    await act(async () => useDataFigureStore.setState({ thumbs: { c1: 'ready' } }))
    expect(line()).toBe('已采用参考图的图表类型与配色。')
  })

  it('主图图名旁：照参考图来画时写「按参考图」，否则写「推荐」', async () => {
    const stage = () => <CandidateStage items={useDataFigureStore.getState().candidates} thumbs={{ c0: 'ready' }} pending={false} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} />
    await act(async () => root.render(<TooltipProvider>{stage()}</TooltipProvider>))
    const tag = () => q('[data-candidate-title]')!.nextElementSibling!.textContent
    expect(tag()).toBe('推荐')
    await act(async () => useDataFigureStore.setState({ lookResult: done() as never }))
    expect(tag()).toBe('按参考图')
  })

  it('把图拖进框里直接加，不交给外层当导入文件', async () => {
    propose.mockResolvedValue(answered(done({ colors: false })))
    const e = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(e, 'dataTransfer', { value: { files: [file('drag.png')], types: ['Files'] } })
    await act(async () => void q('[data-reference-pick]')!.dispatchEvent(e))
    await flush()
    expect(readLook).toHaveBeenCalledTimes(1)
    expect(e.defaultPrevented).toBe(true)
    await act(async () => useDataFigureStore.setState({ thumbs: { c1: 'ready' } }))
    expect(line()).toBe('已采用参考图的图表类型。')
  })
})
