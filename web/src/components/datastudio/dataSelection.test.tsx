/**
 * 多选数据（维护者 2026-12-14）：⌘ 点 / ⌘ 空格在开着一份时把它一起带上；选了 ≥ 2 份时右栏显示「已选 N 个」面板，
 * 清单旁的浮动小清单不再重复那一组按钮（右栏不在 / 作图中时照旧由它兜底）。
 * 走真的 `DataDrawer` + `DataSelectionPanel` + 真的 `dataBatchStore`，接口全 mock（夹具与 dataRowMenu.test 相同）。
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
import { DataSelectionPanel, useRaiseSelectionPanel, useSelectionPanelShown } from './DataSelectionPanel'
import { MAX_MERGE_TABLES } from '@/lib/dataFigure'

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
  await act(async () => root.render(<TooltipProvider><DataDrawer /><Probe /></TooltipProvider>))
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


/** 右栏：照 Inspector 的判法，hook 为真才挂面板 */
function Probe() {
  useRaiseSelectionPanel()
  return useSelectionPanelShown() ? <DataSelectionPanel /> : null
}
const panel = () => q('[data-data-selection-panel]')
const sel = () => useDataBatchStore.getState().selection.map((r) => r.path)
const dataSide = (right = true) => act(async () => useUiStore.setState({ layout: 'wide', leftOpen: true, leftTab: 'data', rightOpen: right, rightTab: 'properties' }))

describe('⌘ 点在开着一份时把它一起带上', () => {
  it('开着 a，⌘ 点 b：a、b 一起选上', async () => {
    await mount()
    await click(row('a.csv'))
    await click(row('b.csv'), { metaKey: true })
    expect(sel()).toEqual(['a.csv', 'b.csv'])
  })

  it('⌘ 空格同理', async () => {
    await mount()
    await click(row('a.csv'))
    key(row('d.csv'), ' ', { metaKey: true })
    await flush()
    expect(sel()).toEqual(['a.csv', 'd.csv'])
  })

  it('已经有多选：⌘ 点只加 / 减这一份；没开着任何一份时也只加这一份', async () => {
    await mount()
    await click(row('b.csv'), { metaKey: true })
    expect(sel()).toEqual(['b.csv'])
    await click(row('d.csv'), { metaKey: true })
    await click(row('b.csv'), { metaKey: true })
    expect(sel()).toEqual(['d.csv'])
  })

  it('开着的是读不了的那份：不带上它', async () => {
    await mount()
    await click(row('z.dat'))
    await click(row('b.csv'), { metaKey: true })
    expect(sel()).toEqual(['b.csv'])
  })
})

describe('右栏「已选 N 个」', () => {
  it('数据抽屉 + 右栏都开着、选了 2 份：右栏出面板，浮动小清单不重复', async () => {
    await dataSide()
    await mount()
    await click(row('a.csv'))
    await click(row('b.csv'), { metaKey: true })
    expect(panel()!.querySelector('h2')!.textContent).toBe('已选 2 个')
    const items = [...panel()!.querySelectorAll('[data-selection-item]')].map((e) => e.textContent)
    expect(items[0]).toContain('a.csv')
    expect(items[0]).toContain('没认准')
    expect(items[1]).toContain('b.csv')
    expect(items[1]).toContain('11 行')
    expect(panel()!.querySelectorAll('[data-selection-sketch] polyline')).toHaveLength(2)
    expect(menu()).toBeNull()
  })

  it('只选 1 份：没有面板', async () => {
    await dataSide()
    await mount()
    await click(row('b.csv'), { metaKey: true })
    expect(panel()).toBeNull()
  })

  it('右栏关着（窄布局左右互斥）：没有面板，浮动小清单照旧', async () => {
    await dataSide(false)
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    expect(panel()).toBeNull()
    expect(menu()!.textContent).toContain('已选 2 个')
  })

  it('「合并作图」「分别作图」各调一次', async () => {
    const merge = vi.fn()
    const run = vi.fn(async () => {})
    useDataBatchStore.setState({ merge, run })
    await dataSide()
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    await click(q('[data-selection-merge]')!)
    expect(merge).toHaveBeenCalledTimes(1)
    await click(q('[data-selection-each]')!)
    expect(run).toHaveBeenCalledWith('all')
  })

  it('超过合并上限：「合并作图」置灰并说上限', async () => {
    await dataSide()
    await mount()
    for (const n of names.slice(0, MAX_MERGE_TABLES + 1)) await click(row(`${n}.csv`), { metaKey: true })
    const m = q<HTMLButtonElement>('[data-selection-merge]')!
    expect(m.disabled).toBe(true)
    expect(m.getAttribute('title')).toContain(String(MAX_MERGE_TABLES))
  })

  it('右栏切到别的页签：面板让开、浮动小清单回来；只在选到第二份的那一下切回属性一次（Codex #2936）', async () => {
    await dataSide()
    await act(async () => useUiStore.getState().setRightTab('canvas'))
    expect(useUiStore.getState().leftOpen).toBe(true) // 宽布局：切右栏页签不收数据清单
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    expect(useUiStore.getState().rightTab).toBe('properties') // 选到第二份：切回属性一次
    expect(panel()).not.toBeNull()
    await act(async () => useUiStore.getState().setRightTab('timeline'))
    expect(panel()).toBeNull()
    expect(menu()!.textContent).toContain('已选 2 个')
    await click(row('e.csv'), { metaKey: true }) // 已经 ≥ 2 份：不再抢页签
    expect(useUiStore.getState().rightTab).toBe('timeline')
  })

  it('窄布局（左右栏互斥）：选到第二份不切右栏页签，数据清单不被收掉', async () => {
    await act(async () => useUiStore.setState({ layout: 'narrow', leftOpen: true, leftTab: 'data', rightOpen: false, rightTab: 'canvas' }))
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    expect(useUiStore.getState().leftOpen).toBe(true)
    expect(useUiStore.getState().rightTab).toBe('canvas')
    expect(menu()!.textContent).toContain('已选 2 个')
  })

  it('作图中：面板让给浮动小清单报进度', async () => {
    await dataSide()
    await mount()
    await click(row('a.csv'), { metaKey: true })
    await click(row('c.csv'), { metaKey: true })
    await act(async () => useDataBatchStore.setState({ running: true, progress: { done: 0, total: 2 } }))
    expect(panel()).toBeNull()
    expect(menu()).not.toBeNull()
  })
})
