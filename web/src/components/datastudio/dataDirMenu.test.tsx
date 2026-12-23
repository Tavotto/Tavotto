/**
 * 文件夹行的右键菜单「全部加入选择」（新手路径 m5）：只加文件夹里能出图的行（table / unsure，与 canPick 一致，含子文件夹），
 * 「开着的那份一起带上」照旧。走真的 `DataDrawer` + 真的 `dataBatchStore`，接口全 mock（夹具同 dataRowMenu.test）。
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
import { queryAllOf, queryAtMostOne } from '@/test/requireOne'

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
// 单例一律经 requireOne / queryAtMostOne 取：多渲染出一份要当场失败，不悄悄取第一个（M-10，web/AGENTS.md）
const q = <T extends Element = HTMLElement>(s: string) => queryAtMostOne<T>(document, s)
const qa = <T extends Element = HTMLElement>(s: string) => queryAllOf<T>(document, s)
const only = (els: HTMLElement[], what: string) => {
  if (els.length !== 1) throw new Error(`期望恰好一个${what}，实际 ${els.length} 个`)
  return els[0]
}
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })

const okT = (rows: number) => ({ status: 'ok' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 2, rows })
const unsureT = { status: 'unsure' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 2, rows: 6, preview: [] }
const entries: AiDataFileEntry[] = [
  { path: 'o.csv', size: 1, table: okT(5) },
  { path: 'data/a.csv', size: 1, table: okT(10) },
  { path: 'data/b.csv', size: 1, table: unsureT },
  { path: 'data/bad.dat', size: 1, table: { status: 'unreadable' as const, code: 'data_binary', delimiter: null, header_row: null, columns: null, rows: null, preview: [] } },
  { path: 'data/sub/c.csv', size: 1, table: okT(7) },
]

const mount = async () => {
  files.mockResolvedValue({ files: entries, truncated: false, understanding: null } as never)
  await act(async () => root.render(<TooltipProvider><DataDrawer /></TooltipProvider>))
  await flush()
  await flush()
}
const row = (name: string) => only(qa('[data-studio-nav]').filter((r) => r.textContent!.includes(name)), `数据行「${name}」`)
const folder = (name: string) => only(qa('[data-studio-folder]').filter((r) => r.textContent!.includes(name)), `文件夹行「${name}」`)
const click = (el: Element, init: MouseEventInit = {}) => act(async () => el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, ...init })))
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
const dirMenu = () => q('[data-studio-dir-menu]')
const addAll = () => q<HTMLElement>('[data-studio-dir-menu-add-all]')!
const sel = () => useDataBatchStore.getState().selection.map((r) => r.path).sort()

describe('文件夹行的右键菜单', () => {
  it('右键文件夹：只有「全部加入选择」一项、拦下浏览器菜单', async () => {
    await mount()
    const ev = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 40, clientY: 50 })
    await act(async () => folder('data').dispatchEvent(ev))
    expect(ev.defaultPrevented).toBe(true)
    expect(qa('[data-studio-dir-menu] [role=menuitem]').map((e) => e.textContent)).toEqual(['全部加入选择'])
  })

  it('只加文件夹里能出图的行（含子文件夹），读不了的不加；文件夹外的不动', async () => {
    await mount()
    await rightClick(folder('data'))
    await act(async () => addAll().click())
    expect(sel()).toEqual(['data/a.csv', 'data/b.csv', 'data/sub/c.csv'])
    expect(dirMenu()).toBeNull()
  })

  it('开着文件夹外的一份时一起带上；已在选择里的不重复加（不会被切成移出）', async () => {
    await mount()
    await click(row('o.csv'))
    await rightClick(folder('data'))
    await act(async () => addAll().click())
    expect(sel()).toEqual(['data/a.csv', 'data/b.csv', 'data/sub/c.csv', 'o.csv'])
    // 再来一次：已经全在选择里，菜单项置灰、选择不变
    await rightClick(folder('data'))
    expect(addAll().getAttribute('data-disabled')).not.toBeNull()
    expect(sel()).toEqual(['data/a.csv', 'data/b.csv', 'data/sub/c.csv', 'o.csv'])
  })

  it('已有部分选中：只补没选的', async () => {
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await rightClick(folder('data'))
    await act(async () => addAll().click())
    expect(sel()).toEqual(['data/a.csv', 'data/b.csv', 'data/sub/c.csv'])
  })

  it('文件夹里一份能出图的都没有：置灰', async () => {
    files.mockResolvedValue({ files: [{ path: 'x/bad.dat', size: 1, table: entries[3].table }], truncated: false, understanding: null } as never)
    await act(async () => root.render(<TooltipProvider><DataDrawer /></TooltipProvider>))
    await flush()
    await flush()
    await rightClick(folder('x'))
    expect(addAll().getAttribute('data-disabled')).not.toBeNull()
  })
})
