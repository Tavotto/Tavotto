// @vitest-environment jsdom
/**
 * 纵轴刻度（#3010，ADR 0215 修订 2026-12-16）：AI 按分析需求建议对数纵轴时，依据行末尾一句「纵轴已采用对数刻度」+ 行内切换；
 * 含 0 / 负值退回线性时只说原因。主语：界面只认后端的 `roles.y_scale` / `y_scale_note`，不自己看数；两个方向的切换都显式写进 `answers.y_scale`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataProposeResponse } from '@/lib/api'
import { yScaleOf } from '@/lib/dataBasis'
import { candidatesFromResponse, rolesFromResponse } from '@/lib/dataFigureAdapter'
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

const COLS = ['time_h', 'control']
const FACTS = { rows: 6, drawn: 6, groups: null, n_min: null, n_max: null, x_values: 6 }
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const rolesView = (over: Record<string, unknown> = {}) => ({
  x: 'time_h', y: 'control', yAll: ['control'], group: null, stack: false, yExtra: 0, xBasis: 'grid_named', yDefault: null,
  options: { x: ['time_h'], y: COLS, group: [] }, ...over,
})
const seed = (rolesOver: Record<string, unknown> = {}, over: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({
    selected: { path: 'growth.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', groupLevels: null,
    roles: rolesView(rolesOver) as never,
    candidates: candidatesFromResponse([item('c0', 'line_points', { values: { y: ['control'] }, facts: FACTS })], 'pa'), thumbs: { c0: 'ready' }, answers: {}, bindingCaptured: true, ...over,
  })
const basis = () => one('[data-candidate-basis]').textContent ?? ''
const REPLY = { kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', 'line_points')], roles: { x: 'time_h', y: ['control'], group: null, facet: null, unit: null, options: { x: ['time_h'], y: ['control'], group: [] } } } as unknown as AiDataProposeResponse

describe('yScaleOf', () => {
  it('只给趋势一族；后端没说就没有', () => {
    for (const c of ['line_points', 'line_band', 'line_units', 'line_err']) expect(yScaleOf({ yScale: 'log' }, c)).toBe('log')
    for (const c of ['scatter', 'points_mean']) expect(yScaleOf({ yScale: 'log' }, c)).toBeNull()
    expect(yScaleOf({ yScale: null }, 'line_points')).toBeNull()
    expect(yScaleOf(null, 'line_points')).toBeNull()
  })
})

describe('依据行上的纵轴刻度', () => {
  it('适配：后端的 y_scale / y_scale_note 原样进 roles', () => {
    const r = rolesFromResponse({ ...REPLY, roles: { ...(REPLY as never as { roles: object }).roles, y_scale: 'linear', y_scale_note: 'nonpositive' } } as never)
    expect(r?.yScale).toBe('linear')
    expect(r?.yScaleNote).toBe('nonpositive')
    expect(rolesFromResponse({ ...REPLY, roles: { ...(REPLY as never as { roles: object }).roles, y_scale: 'ln' } } as never)?.yScale).toBeNull()
  })

  it('对数：一句说明 + 纵轴改用线性刻度；点它写 y_scale=linear', async () => {
    seed({ yScale: 'log' })
    await mount(<DataDraft />)
    expect(basis()).toContain('纵轴已采用对数刻度。')
    expect(one('[data-candidate-y-scale="log"]').textContent).toBe('纵轴改用线性刻度')
    propose.mockResolvedValue(REPLY)
    await act(async () => one<HTMLButtonElement>('[data-candidate-y-scale="log"]').click())
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ y_scale: 'linear' })
  })

  it('已改成线性：没有那句说明；按钮是纵轴改用对数刻度，点它写 y_scale=log（压过 AI 的建议）', async () => {
    seed({ yScale: 'linear' }, { answers: { y_scale: 'linear' } })
    await mount(<DataDraft />)
    expect(basis()).not.toContain('已采用对数刻度')
    expect(one('[data-candidate-y-scale="linear"]').textContent).toBe('纵轴改用对数刻度')
    propose.mockResolvedValue(REPLY)
    await act(async () => one<HTMLButtonElement>('[data-candidate-y-scale="linear"]').click())
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ y_scale: 'log' })
  })

  it('含 0 / 负值退回线性：只说原因、没有切换按钮', async () => {
    seed({ yScale: 'linear', yScaleNote: 'nonpositive' })
    await mount(<DataDraft />)
    expect(basis()).toContain('纵轴含 0 或负值，无法使用对数刻度，已按线性刻度绘制。')
    expect(qa('[data-candidate-y-scale]')).toHaveLength(0)
  })

  it('别的表：没有说明也没有按钮', async () => {
    seed()
    await mount(<DataDraft />)
    expect(qa('[data-candidate-y-scale]')).toHaveLength(0)
    expect(basis()).not.toContain('纵轴')
  })
})
