/**
 * 数据行的右键菜单：打开 / 加入选择 / 移出选择（与 ⌘ 点同一套多选）。
 * 走真的 `DataDrawer` + 真的 `dataBatchStore`，接口全 mock（夹具与 dataBatchMenu.test 相同）。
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

const rightClick = (el: Element) =>
  act(async () => el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 40, clientY: 50 })))
const rowMenu = () => q('[data-studio-row-menu]')
const mi = (k: 'open' | 'add' | 'remove') => q<HTMLElement>(`[data-studio-row-menu-${k}]`)!
const sel = () => useDataBatchStore.getState().selection.map((r) => r.path)

describe('数据行的右键菜单', () => {
  it('右键一行：出菜单、拦下浏览器自己的菜单；三项文字', async () => {
    await mount()
    const ev = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 40, clientY: 50 })
    await act(async () => row('b.csv').dispatchEvent(ev))
    expect(ev.defaultPrevented).toBe(true)
    expect(rowMenu()!.getAttribute('role')).toBe('menu')
    expect(qa('[data-studio-row-menu] [role=menuitem]').map((e) => e.textContent)).toEqual(['打开', '加入选择', '移出选择'])
    expect(mi('remove').getAttribute('aria-disabled') ?? mi('remove').getAttribute('data-disabled')).not.toBeNull()
  })

  it('开着 a 时右键 b「加入选择」：a、b 一起选上，直接出「已选 2 个」', async () => {
    await mount()
    await click(row('a.csv'))
    await rightClick(row('b.csv'))
    await act(async () => mi('add').click())
    expect(sel()).toEqual(['a.csv', 'b.csv'])
    expect(menu()!.textContent).toContain('已选 2 个')
    // 菜单关掉、焦点还回 b 那一行：开着的仍是 a（不当成键盘走到 b）
    const b = row('b.csv')
    // 菜单卸载后才还焦点：relatedTarget 已经是 null
    await act(async () => b.dispatchEvent(new FocusEvent('focusin', { bubbles: true, relatedTarget: null })))
    expect(useDataFigureStore.getState().selected).toEqual({ path: 'a.csv', sheet: null })
    // 对照：真正的键盘走到 b（焦点不是从菜单回来的）照旧换预览
    await act(async () => row('c.csv').dispatchEvent(new FocusEvent('focusin', { bubbles: true, relatedTarget: b })))
    expect(useDataFigureStore.getState().selected).toEqual({ path: 'c.csv', sheet: null })
  })

  it('已有多选时「加入选择」只加这一份；「移出选择」移出', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    await rightClick(row('e.csv'))
    await act(async () => mi('add').click())
    expect(sel()).toEqual(['a.csv', 'c.csv', 'e.csv'])
    await rightClick(row('c.csv'))
    expect(menu()).toBeNull() // 右键菜单开着时「已选 N 个」先让开
    expect(mi('add').getAttribute('data-disabled')).not.toBeNull()
    await act(async () => mi('remove').click())
    expect(sel()).toEqual(['a.csv', 'e.csv'])
    expect(menu()!.textContent).toContain('已选 2 个') // 菜单关了，它回来
  })

  it('「打开」= 开它的临时标签，不清掉已有的多选', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    await rightClick(row('f.csv'))
    await act(async () => mi('open').click())
    expect(useDataFigureStore.getState().selected).toEqual({ path: 'f.csv', sheet: null })
    expect(sel()).toEqual(['a.csv', 'c.csv'])
  })

  it('读不了的行：只能打开，加入 / 移出都置灰', async () => {
    await mount()
    await rightClick(row('z.dat'))
    expect(mi('add').getAttribute('data-disabled')).not.toBeNull()
    expect(mi('remove').getAttribute('data-disabled')).not.toBeNull()
    expect(mi('open').getAttribute('data-disabled')).toBeNull()
  })

  it('键盘：行上按 ⇧F10 也开同一份菜单', async () => {
    await mount()
    const r = row('b.csv')
    r.focus()
    const e = key(r, 'F10', { shiftKey: true })
    await flush()
    expect(e.defaultPrevented).toBe(true)
    expect(rowMenu()).not.toBeNull()
  })

  it('「没认准」行的悬停说明：表头位置尚未确认，点开后可以核对', async () => {
    await mount()
    expect(row('a.csv').getAttribute('title')).toContain('表头位置尚未确认，点开后可以核对。')
  })
})
