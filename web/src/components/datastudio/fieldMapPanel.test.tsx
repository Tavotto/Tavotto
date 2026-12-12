/**
 * 平面分布图（`field_map`，ADR 0178 修订 2026-12-11）的前端：
 * ① 右栏多一行「颜色」（`data-data-role="color"`），只在响应的 `roles.field` 为真时出现；别的图类不出现，也不改原有的横轴 / 纵轴 / 分组三行；
 * ② 场图的纵轴只有一列：即使下拉里有好几列数值列，也是单选下拉（不是趋势图那种多选）；
 * ③ 改颜色 = 带着 `answers.color` 重新出候选；响应的 `roles.color` 落进右栏；
 * ④ 候选卡标题与说明是批准的文案（zh-CN / en-US 都有），`roles` 的转换保留 `field` / `color` / `options.color`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataProposeResponse } from '@/lib/api'
import { candidatesFromResponse, rolesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataPanel } from './DataPanel'
import en from '@/i18n/locales/en-US/ai.json'
import zh from '@/i18n/locales/zh-CN/ai.json'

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

const COLS = ['x_A', 'y_A', 'h_A', 'h_rel_mean_A']
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const fieldRoles = (color = 'h_A') => ({
  x: 'x_A', y: ['y_A'], group: null, facet: null, unit: null, field: true, color,
  options: { x: ['x_A', 'y_A'], y: ['y_A', 'x_A', 'h_A'], group: [], color: ['h_A', 'h_rel_mean_A'] },
})
const resp = (roles: unknown): AiDataProposeResponse =>
  ({ kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', 'field_map')], roles }) as unknown as AiDataProposeResponse
const seed = (roles: ReturnType<typeof rolesFromResponse>, answers: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles, groupLevels: null,
    candidates: candidatesFromResponse([item('c0', 'field_map')], 'pa'), thumbs: { c0: 'ready' }, answers, bindingCaptured: true,
  })

describe('右栏「颜色」一行', () => {
  it('场图：出现一行「颜色」，取值是 roles.color；纵轴仍是单选下拉', async () => {
    seed(rolesFromResponse(resp(fieldRoles())))
    await mount(<DataPanel />)
    expect(one('[data-data-role="color"]').textContent).toContain('颜色')
    expect(one('[data-data-role="color"] [role=combobox]').textContent).toBe('h_A')
    // 纵轴下拉里有 3 列数值列，场图也只能选一列：单选，不出现多选控件
    expect(qa('[data-multi-select-trigger]')).toHaveLength(0)
    expect(one('[data-data-role="y"] [role=combobox]').textContent).toBe('y_A')
  })

  it('不是场图的响应：没有「颜色」行，三行照旧', async () => {
    seed(rolesFromResponse(resp({ x: 'x_A', y: ['h_A'], group: null, facet: null, unit: null, options: { x: COLS, y: COLS, group: [] } })))
    await mount(<DataPanel />)
    expect(qa('[data-data-role="color"]')).toHaveLength(0)
    expect(qa('[data-data-role="x"]')).toHaveLength(1)
    expect(qa('[data-data-role="y"]')).toHaveLength(1)
  })

  it('改颜色：请求带 answers.color，响应的 roles.color 落进右栏', async () => {
    seed(rolesFromResponse(resp(fieldRoles())))
    propose.mockResolvedValue(resp(fieldRoles('h_rel_mean_A')))
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('color', 'h_rel_mean_A'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ color: 'h_rel_mean_A' })
    expect(useDataFigureStore.getState().roles?.color).toBe('h_rel_mean_A')
    expect(one('[data-data-role="color"] [role=combobox]').textContent).toBe('h_rel_mean_A')
  })
})

describe('用户亲手选的横轴 / 纵轴', () => {
  it('改横轴或纵轴带 answers.axes = user（后端据此不改写成平面分布图）；改颜色不带', async () => {
    seed(rolesFromResponse(resp(fieldRoles())))
    propose.mockResolvedValue(resp(fieldRoles()))
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('y', 'h_A'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ y: 'h_A', axes: 'user' })
    useDataFigureStore.setState({ answers: {} })
    await act(async () => useDataFigureStore.getState().setRole('color', 'h_rel_mean_A'))
    await flush()
    expect(propose.mock.calls[1]![0].answers).not.toHaveProperty('axes')
  })
})

describe('roles 的转换与文案', () => {
  it('rolesFromResponse 保留 field / color / options.color；不是场图时都没有', () => {
    const r = rolesFromResponse(resp(fieldRoles()))!
    expect(r.field).toBe(true)
    expect(r.color).toBe('h_A')
    expect(r.options.color).toEqual(['h_A', 'h_rel_mean_A'])
    const plain = rolesFromResponse(resp({ x: 'x_A', y: ['h_A'], group: null, options: { x: COLS, y: COLS, group: [] } }))!
    expect(plain.field).toBeUndefined()
    expect(plain.options.color).toBeUndefined()
  })

  it('候选卡标题与说明：两种语言都有，各是一句话', () => {
    for (const [loc, tree] of [['zh-CN', zh], ['en-US', en]] as const) {
      const c = tree.dataFigureV2.candidate.field_map
      expect(c.title.length, loc).toBeGreaterThan(0)
      expect(c.why.length, loc).toBeGreaterThan(0)
      expect(c.why.split(/[。.]/).filter(Boolean), loc).toHaveLength(1)
    }
    expect(zh.dataFigureV2.panel.color).toBe('颜色')
    expect(en.dataFigureV2.panel.color).toBe('Color')
  })
})
