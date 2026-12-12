// @vitest-environment jsdom
/**
 * 几列被认成重复测量（`Control_1..3`）：依据行说一句「已按重复测量合并」，行内「分别绘制各列」可改回（ADR 0178 修订 2026-12-11）。
 * 主语：界面只认后端的 `roles.replicates`；「分别绘制」只经 `answers.replicates = 'off'`，合并是缺省、不写进去。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataProposeResponse } from '@/lib/api'
import { basisOf } from '@/lib/dataBasis'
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



const YS = ['Control_1', 'Control_2', 'Drug_1', 'Drug_2']
const MERGED = { x: 't', y: 'Control_1', yAll: YS, xBasis: null, yDefault: null, replicates: [{ label: 'Control', columns: YS.slice(0, 2) }, { label: 'Drug', columns: YS.slice(2) }] }
const BAND = item('c0', 'line_band', { values: { y: YS, replicates: true }, facts: { rows: 24, drawn: 24, groups: 2, n_min: 12, n_max: 12, x_values: 6 }, error: 'sd' })
const REPLY = { kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', 'line_points')], roles: { x: 't', y: YS, group: null, facet: null, unit: null, options: { x: ['t'], y: YS, group: [] } } } as unknown as AiDataProposeResponse

describe('重复测量', () => {
  it('依据按条件数，不按列数', () => {
    expect(basisOf(BAND)?.main.map((b) => b.key)).toEqual(['groupsEqual', 'xAlso'])
  })

  it('合并画：一句说明 + 分别绘制各列；点它只多带 replicates=off', async () => {
    seed(MERGED, { candidates: candidatesFromResponse([BAND], 'pa') })
    await mount(<DataDraft />)
    expect(basis()).toContain('前缀相同、编号连续的列已按重复测量合并。')
    expect(basis()).toContain('按 2 组各 12 个数值绘制')
    propose.mockResolvedValue(REPLY)
    await act(async () => one<HTMLButtonElement>('[data-candidate-replicates="merged"]').click())
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ replicates: 'off' })
  })

  it('已分别绘制：按钮是合并重复测量；点它去掉这个键', async () => {
    seed({ ...MERGED, replicates: null }, { answers: { replicates: 'off' } })
    await mount(<DataDraft />)
    expect(basis()).not.toContain('已按重复测量合并')
    propose.mockResolvedValue(REPLY)
    await act(async () => one<HTMLButtonElement>('[data-candidate-replicates="split"]').click())
    await flush()
    expect(propose.mock.calls[0]![0].answers ?? {}).not.toHaveProperty('replicates')
  })

  it('别的表：没有按钮', async () => {
    seed()
    await mount(<DataDraft />)
    expect(qa('[data-candidate-replicates]')).toHaveLength(0)
  })
})
