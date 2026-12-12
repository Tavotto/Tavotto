// @vitest-environment jsdom
/**
 * 横轴按倍数取值（剂量、稀释倍数）：依据行末尾一句「已采用对数刻度」+ 行内「改用线性刻度」（ADR 0178 修订 2026-12-11）。
 * 主语：界面只认后端的 `roles.x_scale`，不自己看数；换刻度只经 `answers.x_scale`，且只有 `linear` 写进去（对数是缺省）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataProposeResponse } from '@/lib/api'
import { xScaleOf } from '@/lib/dataBasis'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { DataDraft } from './DataDraft'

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
  if (root) await act(async () => root.unmount())
  host?.remove()
  root = undefined as never
  host = undefined as never
  document.body.innerHTML = ''
  useDataFigureStore.getState().clear()
})
beforeEach(() => {
  propose.mockReset()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
})

const COLS = ['time_h', 's1', 's2', 's3', 's4', 's5']
const FACTS = { rows: 13, drawn: 13, groups: null, n_min: null, n_max: null, x_values: 13 }
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const rolesView = (over: Record<string, unknown> = {}) => ({
  x: 'time_h', y: 's1', yAll: ['s1', 's2', 's3'], group: null, stack: false, yExtra: 2, xBasis: 'grid_named', yDefault: { shown: 3, total: 5 },
  options: { x: ['time_h'], y: COLS, group: [] }, ...over,
})
const seed = (rolesOver: Record<string, unknown> = {}, over: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({
    selected: { path: 'wide.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', groupLevels: null,
    roles: rolesView(rolesOver) as never,
    candidates: candidatesFromResponse([item('c0', 'line_points', { values: { y: ['s1', 's2', 's3'] }, facts: FACTS })], 'pa'), thumbs: { c0: 'ready' }, answers: {}, bindingCaptured: true, ...over,
  })
const basis = () => one('[data-candidate-basis]').textContent ?? ''


const REPLY = { kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', 'line_points')], roles: { x: 'dose', y: ['r'], group: null, facet: null, unit: null, options: { x: ['dose'], y: ['r'], group: [] } } } as unknown as AiDataProposeResponse
const DOSE = { x: 'dose', y: 'r', yAll: ['r'], xBasis: null, yDefault: null }

describe('xScaleOf', () => {
  it('只给趋势一族；后端没说就没有', () => {
    for (const c of ['line_points', 'line_band', 'line_units', 'line_err']) expect(xScaleOf({ xScale: 'log' }, c)).toBe('log')
    for (const c of ['scatter', 'scatter_fit', 'points_mean']) expect(xScaleOf({ xScale: 'log' }, c)).toBeNull()
    expect(xScaleOf({ xScale: null }, 'line_points')).toBeNull()
    expect(xScaleOf(null, 'line_points')).toBeNull()
  })
})

describe('依据行上的刻度', () => {
  it('对数：一句说明 + 改用线性刻度；点它只多带 x_scale=linear', async () => {
    seed({ ...DOSE, xScale: 'log' }, { answers: { y: 'r' } })
    await mount(<DataDraft />)
    expect(basis()).toContain('横轴取值按倍数递增，已采用对数刻度。')
    propose.mockResolvedValue(REPLY)
    await act(async () => one<HTMLButtonElement>('[data-candidate-x-scale="log"]').click())
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ y: 'r', x_scale: 'linear' })
  })

  it('已改成线性：没有那句说明，按钮是改用对数刻度；点它去掉这个键', async () => {
    seed({ ...DOSE, xScale: 'linear' }, { answers: { x_scale: 'linear' } })
    await mount(<DataDraft />)
    expect(basis()).not.toContain('已采用对数刻度')
    expect(one('[data-candidate-x-scale="linear"]').textContent).toBe('改用对数刻度')
    propose.mockResolvedValue(REPLY)
    await act(async () => one<HTMLButtonElement>('[data-candidate-x-scale="linear"]').click())
    await flush()
    expect(propose.mock.calls[0]![0].answers ?? {}).not.toHaveProperty('x_scale')
  })

  it('别的表：没有按钮', async () => {
    seed()
    await mount(<DataDraft />)
    expect(qa('[data-candidate-x-scale]')).toHaveLength(0)
  })

  it('换了横轴：为原来那根横轴选的刻度一并清掉', async () => {
    seed({ ...DOSE, xScale: 'linear' }, { answers: { x_scale: 'linear' } })
    propose.mockResolvedValue(REPLY)
    await act(async () => useDataFigureStore.getState().setRole('x', 'time'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ x: 'time', axes: 'user' })
  })
})
