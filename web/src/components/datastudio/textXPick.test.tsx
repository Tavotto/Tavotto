/**
 * 右栏「横轴」下拉里的文字列（ADR 0178 修订 2026-12-05）：没有 AI 连接的用户也能手动把文字列选作类别横轴。
 * 事实在后端（`roles.options.x` 末尾是文字列、`roles.x` 是所选的那一列、各种结果沿用既有原因码）；这里量的是前端把它们**如实**摆出来：
 * ① 下拉里数值 / 日期列在前、文字列在后，选了之后显示所选那一列；
 * ② 选它 → 请求带 `answers.x`；响应是编号样 / 名字太多 → 「画不出」那一句如实出现（既有文案，不新增）；
 * ③ 改回数值列 / 「不要横轴」→ 请求里 `answers.x` 跟着变，没有残留；
 * ④ 横向排序点图的名字选择（`group_keep`）随换横轴清掉（与既有 `setRole` 的清理规则一致）；不是排序模式时不误清。
 * 取单例控件一律断言「恰好一个」。不写计时 / 像素断言。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataGroupLevels, type AiDataProposeResponse } from '@/lib/api'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataDraft } from './DataDraft'
import { DataPanel } from './DataPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false
Element.prototype.releasePointerCapture ??= () => {}

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))
const propose = vi.mocked(aiDataFigurePropose)

let root: Root
let host: HTMLDivElement
const qa = <T extends Element = HTMLElement>(s: string) => [...document.querySelectorAll<T>(s)]
const one = <T extends Element = HTMLElement>(s: string): T => {
  const all = qa<T>(s)
  expect(all, `${s} 应当恰好一个`).toHaveLength(1)
  return all[0]!
}
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const mount = async (ui: React.ReactNode) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{ui}</TooltipProvider>))
}
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
})
beforeEach(() => {
  propose.mockReset()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
})

const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
/** 后端口径：数值 / 日期列在前、文字列在后；`x` 是此刻显示的那一列（所选文字列也是） */
const rolesOf = (x: string | null) => ({ x, y: 'value', yAll: ['value'], group: null, stack: false, yExtra: 0, options: { x: ['time', 'name'], y: ['value'], group: [] } })
const respRoles = (x: string | null) => ({ x, y: ['value'], group: null, facet: null, unit: null, options: { x: ['time', 'name'], y: ['value'], group: [] } })
const seed = (over: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: rolesOf('time') as never,
    candidates: candidatesFromResponse([item('c0', 'scatter_fit')], 'pa'), thumbs: { c0: 'ready' }, answers: {}, bindingCaptured: true, ...over,
  })
const combo = () => one<HTMLButtonElement>('[data-data-role="x"] [role=combobox]')
const openX = async () => {
  await act(async () => {
    combo().dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, pointerType: 'mouse' }))
  })
}
const labels = () => qa('[role=option]').map((o) => o.textContent)
const choose = async (label: string) => {
  await openX()
  const hits = qa('[role=option]').filter((o) => o.textContent === label)
  expect(hits, `选项 ${label} 应当恰好一个`).toHaveLength(1)
  await act(async () => {
    hits[0]!.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, button: 0, pointerType: 'mouse' }))
    hits[0]!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await flush()
}
const nothing = (reasons: string[], x: string | null, params: Record<string, unknown> = {}): AiDataProposeResponse =>
  ({ kind: 'nothing', reasons, params, dropped: [], roles: respRoles(x) }) as unknown as AiDataProposeResponse
const ok = (x: string | null): AiDataProposeResponse =>
  ({
    kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: [item('n0', 'points_mean')], roles: respRoles(x),
  }) as unknown as AiDataProposeResponse

describe('「横轴」下拉里的文字列', () => {
  it('数值列在前、文字列在后，「不要横轴」在最前；没选文字列时显示当前的数值列', async () => {
    seed()
    await mount(<DataPanel />)
    expect(combo().textContent).toBe('time')
    await openX()
    expect(labels()).toEqual(['不要横轴', 'time', 'name'])
  })

  it('选文字列：请求带 answers.x；响应回来下拉显示所选那一列', async () => {
    seed()
    propose.mockResolvedValue(ok('name'))
    await mount(<DataPanel />)
    await choose('name')
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ x: 'name' })
    expect(combo().textContent).toBe('name')
  })

  it('选了编号样 / 名字太多的列：「画不出」那一句是既有文案（带后端给的上限），下拉仍显示所选', async () => {
    seed()
    propose.mockResolvedValueOnce(nothing(['x_serial_like'], 'name'))
    await mount(
      <>
        <DataDraft />
        <DataPanel />
      </>,
    )
    await choose('name')
    expect(one('[data-studio-nothing]').textContent).toContain('所选横轴的取值形似编号，按数值排序会打乱编号的顺序，未能出图。')
    expect(combo().textContent).toBe('name')
    propose.mockResolvedValueOnce(nothing(['rank_too_many_labels'], 'name', { max: 200 }))
    await choose('time')
    await choose('name')
    expect(one('[data-studio-nothing]').textContent).toContain('所选横轴的取值超过 200 个，一张图放不下，未能出图。')
  })

  it('改回数值列 / 「不要横轴」：请求里的 answers.x 跟着变，不残留文字列', async () => {
    seed({ answers: { x: 'name' }, roles: rolesOf('name') as never })
    propose.mockResolvedValueOnce(ok('time')).mockResolvedValueOnce(ok(null))
    await mount(<DataPanel />)
    await choose('time')
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ x: 'time' })
    expect(combo().textContent).toBe('time')
    await choose('不要横轴')
    expect(propose.mock.calls[1]![0].answers).toMatchObject({ x: 'none' })
    expect(combo().textContent).toBe('不要横轴')
  })
})

describe('横向排序点图的名字选择随换横轴清掉', () => {
  const levels = Array.from({ length: 40 }, (_, i) => ({ name: `P${i}`, rows: 1, peak: 100 - i, selectable: true }))
  const gl = (rank: boolean): AiDataGroupLevels => ({
    column: 'name', status: 'subset', mode: 'chosen', total: 40, shown: 3, max_shown: rank ? 30 : 8, ...(rank ? { rank: true, default_shown: 20 } : {}), truncated: false,
    keep: ['P0', 'P1', 'P2'], levels, basis: { code: 'group_subset_chosen', params: { total: 40, shown: 3 } },
  }) as AiDataGroupLevels

  it('排序模式：换成数值列 / 另一个文字列，请求里没有 group_keep', async () => {
    seed({ answers: { x: 'name', group_keep: ['P0', 'P1', 'P2'] }, roles: rolesOf('name') as never, groupLevels: gl(true) })
    propose.mockResolvedValue(ok('time'))
    await mount(<DataPanel />)
    await choose('time')
    const sent = propose.mock.calls[0]![0].answers as Record<string, unknown>
    expect(sent.x).toBe('time')
    expect('group_keep' in sent).toBe(false)
  })

  it('对照：不是排序模式（分组子集）换横轴不清它的选择', async () => {
    seed({ answers: { group: 'name', group_keep: ['P0', 'P1', 'P2'] }, roles: rolesOf('time') as never, groupLevels: gl(false) })
    propose.mockResolvedValue(ok('name'))
    await mount(<DataPanel />)
    await choose('name')
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ x: 'name', group: 'name', group_keep: ['P0', 'P1', 'P2'] })
  })
})
