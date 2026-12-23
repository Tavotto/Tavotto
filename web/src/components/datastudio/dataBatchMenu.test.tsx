/**
 * 多选之后贴着最后点的那一行弹出的小列表（取代标题行下的动作区）：Shift / ⌘ 点任何时候都能用（不需要先按「多选」），
 * 「没认准」的行也能选；选 ≥ 2 份出「已选 N 个」+「分别作图」「合并作图」；进行中 / 没画成的进度与出路在同一块浮层里；
 * 画完一轮、合画一次、切走再回来之后再 Shift 多选照常可用。走真的 `DataDrawer` + 真的 `dataBatchStore`，接口全 mock。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigureCommit, aiDataFigurePropose, aiDataFilesAll, type AiDataFileEntry, type AiDataProposeResponse } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { useAiStore } from '@/store/aiStore'
import { useDataBatchStore } from '@/store/dataBatchStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'
import { DataDrawer } from './DataDrawer'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataChoiceGet: vi.fn(async () => ({ understanding: null })),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureCommit: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  fetchAiCapabilities: vi.fn(() => new Promise(() => {})),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const files = vi.mocked(aiDataFilesAll)
const propose = vi.mocked(aiDataFigurePropose)
const commit = vi.mocked(aiDataFigureCommit)

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const qa = <T extends Element = HTMLElement>(s: string) => [...document.querySelectorAll<T>(s)]
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })

const okT = (rows: number) => ({ status: 'ok' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 2, rows })
const unsureT = { status: 'unsure' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 2, rows: 6, preview: [] }
const names = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j']
const entries: AiDataFileEntry[] = [
  ...names.map((n, i) => ({ path: `${n}.csv`, size: 1, table: i % 2 === 0 ? unsureT : okT(10 + i) })),
  { path: 'z.dat', size: 1, table: { status: 'unreadable' as const, code: 'data_binary', delimiter: null, header_row: null, columns: null, rows: null, preview: [] } },
]

const mount = async () => {
  files.mockResolvedValue({ files: entries, truncated: false, understanding: null } as never)
  await act(async () => root.render(<TooltipProvider><DataDrawer /></TooltipProvider>))
  await flush()
  await flush()
}
const row = (name: string) => qa('[data-studio-nav]').find((r) => r.textContent!.includes(name))!
const click = (el: Element, init: MouseEventInit = {}) => act(async () => el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, ...init })))
const menu = () => q('[data-studio-batch-menu]')
const items = () => qa<HTMLButtonElement>('[data-studio-batch-menu] button')
const key = (el: Element, k: string, init: KeyboardEventInit = {}) => {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...init })
  act(() => void el.dispatchEvent(e))
  return e
}
const cands = (): AiDataProposeResponse => ({ kind: 'candidates', session: 's1', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [{ id: 'c1', title_code: 'line', why_code: 'w', thumbnail_url: '/t.png', values: {} }], roles: null } as unknown as AiDataProposeResponse)

const { run: realRun, merge: realMerge } = useDataBatchStore.getState()
beforeEach(() => {
  useDataBatchStore.setState({ run: realRun, merge: realMerge }) // 个别用例换过动作：每条用例换回真的
  files.mockReset()
  propose.mockReset()
  commit.mockReset()
  propose.mockImplementation(async () => cands())
  commit.mockImplementation(async () => ({ script: 'x.py', stem: 'x', data_check: 'verified' }) as never)
  setCurrentProjectId('pa')
  useUiStore.setState({ status: null })
  useDataFigureStore.getState().clear()
  useDataBatchStore.getState().clear()
  useAiStore.setState({ caps: null })
  useProjectStore.setState({ project: { open: true, name: 'proj', writable: true } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
  useDataBatchStore.getState().clear()
})

describe('多选浮层', () => {
  it('Shift 点选一段不需要先按「多选」；起点是先点的那一行；「没认准」的行也在里面，读不了的不在', async () => {
    await mount()
    await click(row('a.csv')) // 普通单击 = 开它（也是起点）
    expect(menu()).toBeNull()
    await click(row('d.csv'), { shiftKey: true })
    expect(useDataBatchStore.getState().selection.map((r) => r.path)).toEqual(['a.csv', 'b.csv', 'c.csv', 'd.csv'])
    expect(useDataBatchStore.getState().pickMode).toBe(false) // 手势不进入「多选」态
    expect(menu()!.getAttribute('role')).toBe('menu')
    expect(menu()!.textContent).toContain('已选 4 个')
    expect(items().map((b) => b.textContent)).toEqual(['分别作图', '合并作图'])
    expect(items().every((b) => !b.disabled && b.getAttribute('role') === 'menuitem')).toBe(true)
    // 读不了的行：Shift 点 = 看一眼它的说明（临时标签开它），不悄悄没反应，也不清掉已有的选择
    await click(row('z.dat'), { shiftKey: true })
    expect(useDataBatchStore.getState().selection).toHaveLength(4)
    expect(useDataFigureStore.getState().selected).toEqual({ path: 'z.dat', sheet: null })
    expect(menu()).not.toBeNull()
  })

  it('不抢焦点：点选与加选之后焦点不在浮层里；⌘ 点继续加选，数量跟着变', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    expect(menu()).toBeNull() // 1 份不出
    await click(row('c.csv'), { metaKey: true })
    expect(menu()!.textContent).toContain('已选 2 个')
    expect(menu()!.contains(document.activeElement)).toBe(false)
    await click(row('e.csv'), { metaKey: true })
    expect(menu()!.textContent).toContain('已选 3 个')
  })

  it('「分别作图」：开画并换成进行中（「作图中」+「停止」，不自动关）；全部画成后浮层与多选一起收起', async () => {
    let release!: () => void
    propose.mockImplementationOnce(() => new Promise((r) => (release = () => r(cands()))))
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    await click(items()[0]!)
    expect(menu()!.getAttribute('data-phase')).toBe('running')
    expect(menu()!.textContent).toContain('作图中 1/2')
    expect(items().map((b) => b.textContent)).toEqual(['停止'])
    await act(async () => release())
    await flush()
    await flush()
    expect(useDataBatchStore.getState().running).toBe(false)
    expect(menu()).toBeNull()
    expect(propose).toHaveBeenCalledTimes(2)
  })

  it('画完一轮之后 Shift 多选照常可用（起点不丢）', async () => {
    await mount()
    await click(row('a.csv'))
    await click(row('c.csv'), { shiftKey: true })
    await click(items()[0]!) // 分别作图
    await flush()
    await flush()
    expect(useDataBatchStore.getState().running).toBe(false)
    expect(useDataBatchStore.getState().selection).toHaveLength(0)
    // 再来一轮：没有重新点起点，直接 Shift 点
    await click(row('f.csv'), { shiftKey: true })
    const sel = useDataBatchStore.getState().selection.map((r) => r.path)
    expect(sel.length).toBeGreaterThanOrEqual(2)
    expect(sel).toContain('f.csv')
    expect(menu()!.textContent).toContain(`已选 ${sel.length} 个`)
  })

  it('合画一次之后（浮层收起、开了合并标签）再 Shift 多选照常可用', async () => {
    await mount()
    await click(row('b.csv'))
    await click(row('d.csv'), { shiftKey: true })
    expect(menu()!.textContent).toContain('已选 3 个')
    await click(items()[1]!) // 合并作图
    expect(menu()).toBeNull()
    expect(useDataFigureStore.getState().group).toHaveLength(3)
    await click(row('g.csv'), { shiftKey: true })
    expect(useDataBatchStore.getState().selection.length).toBeGreaterThanOrEqual(2)
    expect(menu()).not.toBeNull()
  })

  it('切走再回来（先点别的行开临时标签，再点另一行）之后 Shift 多选：起点退到此刻开着的那一行，不会只选一份', async () => {
    await mount()
    await click(row('a.csv'))
    await click(row('h.csv'))
    // 模拟起点丢了（清单重读 / 换过项目代际）：起点退到此刻开着的那一行
    useDataBatchStore.setState({ anchor: null })
    await click(row('j.csv'), { shiftKey: true })
    expect(useDataBatchStore.getState().selection.map((r) => r.path)).toEqual(['h.csv', 'i.csv', 'j.csv'])
  })

  it('起点没了、也没有开着的行：第一下 Shift 点当加选（它成为起点），第二下 Shift 点就是一段', async () => {
    await mount()
    await click(row('b.csv'), { shiftKey: true })
    expect(useDataBatchStore.getState().selection.map((r) => r.path)).toEqual(['b.csv'])
    await click(row('e.csv'), { shiftKey: true })
    expect(useDataBatchStore.getState().selection.map((r) => r.path)).toEqual(['b.csv', 'c.csv', 'd.csv', 'e.csv'])
  })

  it('Esc 清掉选择并收起；普通单击别的行也一样（并照常开那一行）', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    expect(menu()).not.toBeNull()
    row('b.csv').focus()
    key(row('b.csv'), 'Escape')
    await flush()
    expect(menu()).toBeNull()
    expect(useDataBatchStore.getState().selection).toHaveLength(0)
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    expect(menu()).not.toBeNull()
    await click(row('e.csv'))
    expect(menu()).toBeNull()
    expect(useDataBatchStore.getState().selection).toHaveLength(0)
  })

  it('超过 8 份：「合并作图」置灰、title 是后端那一句，「分别作图」仍可用', async () => {
    await mount()
    await click(row('a.csv'))
    await click(row('j.csv'), { shiftKey: true }) // 10 份
    const [draw, merge] = items()
    expect(draw!.disabled).toBe(false)
    expect(merge!.disabled).toBe(true)
    expect(merge!.getAttribute('title')).toBe('一次最多合并 8 个文件。')
    // 原因也写在项里（灰字一行），不只在 title 里
    expect(merge!.textContent).toBe('合并作图一次最多合并 8 个文件。')
    expect(draw!.textContent).toBe('分别作图')
  })

  it('键盘：Tab 顺序里浮层在清单之后；浮层里方向键在两项之间移动；Esc 收起并把焦点还给那一行', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    expect(menu()!.getAttribute('aria-labelledby')).toBeTruthy()
    expect(document.getElementById(menu()!.getAttribute('aria-labelledby')!)!.textContent).toBe('已选 2 个')
    const [draw, merge] = items()
    draw!.focus()
    key(draw!, 'ArrowDown')
    expect(document.activeElement).toBe(merge)
    key(merge!, 'ArrowDown')
    expect(document.activeElement).toBe(draw)
    key(draw!, 'Escape')
    await flush()
    expect(menu()).toBeNull()
    expect(document.activeElement).toBe(row('b.csv'))
  })

  it('没画成：同一块浮层里「X 张已完成，Y 张失败」+「查看素材」「重试」，重试 = run(failed)；不再占抽屉顶部', async () => {
    const run = vi.fn(async () => {})
    useDataBatchStore.setState({ run })
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    act(() => useDataBatchStore.setState({ rows: { x: { state: 'done' }, y: { state: 'failed', reason: null } } }))
    expect(menu()!.getAttribute('data-phase')).toBe('partial')
    expect(menu()!.textContent).toContain('已完成 1 张，1 张失败')
    expect(items().map((b) => b.textContent)).toEqual(['查看素材', '重试'])
    await click(items()[1]!)
    expect(run).toHaveBeenCalledWith('failed')
    expect(q('[data-studio-batch-zone]')).toBeNull()
  })

  it('点「停止」= stopRequested；写不进文件夹时主项是「换个文件夹」', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    act(() => useDataBatchStore.setState({ running: true, progress: { done: 0, total: 2 } }))
    await click(items()[0]!)
    expect(useDataBatchStore.getState().stopRequested).toBe(true)
    expect(items()[0]!.disabled).toBe(true)
    act(() => useDataBatchStore.setState({ running: false, stopRequested: false, stop: 'unwritable', rows: { y: { state: 'failed', reason: null } } }))
    expect(items().map((b) => b.textContent)).toEqual(['换个文件夹', '重试'])
  })

  it('抽屉顶部不再有动作区；标题行的「多选」按钮还在，按下后单击 = 加选', async () => {
    await mount()
    expect(q('[data-studio-batch-zone]')).toBeNull()
    const pick = q('[data-studio-pick-mode]')!
    expect(pick.textContent).toBe('多选')
    await click(pick)
    expect(q('[data-studio-batch-zone]')).toBeNull()
    await click(row('a.csv'))
    await click(row('c.csv'))
    expect(useDataBatchStore.getState().selection.map((r) => r.path)).toEqual(['a.csv', 'c.csv'])
    expect(menu()).not.toBeNull()
    expect(q('[data-studio-pick-mode]')!.textContent).toBe('取消')
  })

  it('位置：抽屉右沿外侧（fixed、挂在 body 上，浮在工作区上）；窄窗口外面放不下时退回清单里（absolute）', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    expect(menu()!.className).toContain('fixed')
    expect(menu()!.parentElement).toBe(document.body)
    // 在行的右边：从左上角出来
    expect(menu()!.getAttribute('data-side')).toBe('right')
    expect(menu()!.classList.contains('origin-top-left')).toBe(true)
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 100 })
    await act(async () => void window.dispatchEvent(new Event('resize')))
    expect(menu()!.className).toContain('absolute')
    expect(menu()!.parentElement).not.toBe(document.body)
    expect(['top', 'bottom']).toContain(menu()!.getAttribute('data-side'))
    expect(menu()!.classList.contains('origin-top-left')).toBe(false)
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: w })
  })

  it('浮层在 body 上：点浮层不清选择、不抢焦点、不让抽屉收起；Tab 从清单行走进浮层，Shift+Tab 退回那一行', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    act(() => void menu()!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })))
    await click(menu()!)
    expect(useDataBatchStore.getState().selection).toHaveLength(2)
    expect(menu()).not.toBeNull()
    row('c.csv').focus()
    expect(key(row('c.csv'), 'Tab').defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(items()[0])
    expect(key(items()[0]!, 'Tab', { shiftKey: true }).defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(row('c.csv'))
  })

  it('一批没画成之后（B）：直接 Shift 点新的行 = 新的一次选择，相位回到「已选」，浮层又有「分别作图 / 合并作图」，没画成的行仍是已选卡片', async () => {
    useDataBatchStore.setState({ stop: 'unwritable', rows: { [JSON.stringify(['a.csv', null])]: { state: 'failed', reason: null } }, selection: [{ path: 'a.csv', sheet: null }, { path: 'b.csv', sheet: null }] })
    await mount()
    expect(menu()!.getAttribute('data-phase')).toBe('partial')
    await click(row('d.csv'), { shiftKey: true })
    expect(menu()!.getAttribute('data-phase')).toBe('picked')
    expect(items().map((b) => b.textContent)).toEqual(['分别作图', '合并作图'])
    expect(useDataBatchStore.getState().stop).toBeNull()
    expect(row('a.csv').getAttribute('aria-selected')).toBe('true')
  })

  it('单击没画成的行：照旧不清选择（「重试」要用），但它成为 Shift 的起点', async () => {
    useDataBatchStore.setState({ rows: { [JSON.stringify(['c.csv', null])]: { state: 'failed', reason: null } }, selection: [{ path: 'c.csv', sheet: null }, { path: 'e.csv', sheet: null }] })
    await mount()
    await click(row('c.csv'))
    expect(useDataBatchStore.getState().selection).toHaveLength(2)
    expect(useDataBatchStore.getState().anchor).toEqual({ path: 'c.csv', sheet: null })
  })

  it('进行中（A）：Shift / ⌘ 点别的行照常加选、立刻是已选卡片；这一批的行不动；画完后是「已选 N 个」', async () => {
    let release!: () => void
    const held: (() => void)[] = []
    propose.mockImplementation(() => new Promise((r) => held.push(() => r(cands()))))
    release = () => held.splice(0).forEach((f) => f())
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    await click(items()[0]!)
    expect(menu()!.getAttribute('data-phase')).toBe('running')
    await click(row('e.csv'), { metaKey: true })
    await click(row('h.csv'), { shiftKey: true })
    expect(row('e.csv').getAttribute('aria-selected')).toBe('true')
    expect(row('h.csv').getAttribute('aria-selected')).toBe('true')
    expect(row('a.csv').querySelector('[data-studio-row-state]')).not.toBeNull()
    for (let n = 0; n < 6 && useDataBatchStore.getState().running; n++) {
      await act(async () => release())
      await flush()
    }
    expect(useDataBatchStore.getState().running).toBe(false)
    expect(menu()!.getAttribute('data-phase')).toBe('picked')
    expect(menu()!.textContent).toContain('已选 4 个')
  })

  it('不把文件名 / 列名放进 data-*', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    for (const el of menu()!.querySelectorAll('*')) for (const a of el.getAttributeNames()) if (a.startsWith('data-')) expect(el.getAttribute(a)).not.toMatch(/csv|xlsx/)
  })
})
