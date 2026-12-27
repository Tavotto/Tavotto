/**
 * 横轴依据与宽表默认列数（ADR 0178 修订 2026-12-09，F4 / x_basis）：
 * 依据行末尾的两句只拼后端给的码与数（`roles.x_basis`、`defaults` 里的 `pick_value`），前端不另作判断；
 * 用户点名的横轴不写句子，读懂数据套用的写成「依据 AI 对数据的解读」；宽表系列多于默认列数时说「共有 N 个数值列，已绘制前 3 列」，
 * 并且右栏纵轴的多选能把它加到上限 8 列。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataProposeResponse } from '@/lib/api'
import { xBasisOf } from '@/lib/dataBasis'
import { candidatesFromResponse, rolesFromResponse } from '@/lib/dataFigureAdapter'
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

describe('xBasisOf（只翻译后端的码）', () => {
  it('后端的码各对应一句；没有横轴 / 没有码 / 不认得的码 = 不写', () => {
    for (const code of ['wide_first', 'grid', 'grid_named', 'design_block', 'design_levels', 'date']) {
      expect(xBasisOf({ x: 'c', xBasis: code }, {}, {})).toEqual({ key: `dataFigureV2.basis.xBasis.${code}`, column: 'c' })
    }
    expect(xBasisOf({ x: null, xBasis: 'grid' }, {}, {})).toBeNull()
    expect(xBasisOf({ x: 'c', xBasis: null }, {}, {})).toBeNull()
    expect(xBasisOf({ x: 'c', xBasis: 'made_up' }, {}, {})).toBeNull()
    expect(xBasisOf(null, {}, {})).toBeNull()
  })

  it('点名：用户自己点的不写句子；读懂数据套用的（autoPicks.x 与 answers.x 同值）写成 AI 解读', () => {
    expect(xBasisOf({ x: 'c', xBasis: 'picked_user' }, { x: 'c' }, {})).toBeNull()
    expect(xBasisOf({ x: 'c', xBasis: 'picked_user' }, { x: 'c' }, { x: 'c' })).toEqual({ key: 'dataFigureV2.basis.xBasis.picked_ai', column: 'c' })
    expect(xBasisOf({ x: 'c', xBasis: 'picked_user' }, { x: 'c' }, { x: 'other' })).toBeNull()
  })
})

describe('rolesFromResponse：宽表默认只画前几列', () => {
  const resp = (defaults: unknown[], over: Record<string, unknown> = {}) =>
    ({ kind: 'candidates', session: 'S', dropped: [], render: 'lazy', header_row: 1, defaults, mixed_cells: [], items: [], roles: { x: 'time_h', y: ['s1', 's2', 's3'], group: null, facet: null, unit: null, x_basis: 'grid_named', options: { x: ['time_h'], y: COLS, group: [] }, ...over } }) as unknown as AiDataProposeResponse

  it('defaults 里有 pick_value 的「不确定」且还有没画的列：给 {shown, total}（total 不含横轴）', () => {
    const r = rolesFromResponse(resp([{ question_code: 'pick_value', answer: { y: 'unsure' } }]))
    expect(r?.yDefault).toEqual({ shown: 3, total: 5 })
    expect(r?.xBasis).toBe('grid_named')
  })

  it.each([
    ['没有默认答案（用户自己选的 y）', []],
    ['默认答案是别的问题', [{ question_code: 'pick_x', answer: { x: 'unsure' } }]],
  ])('%s：没有这一句', (_n, defaults) => {
    expect(rolesFromResponse(resp(defaults as unknown[]))?.yDefault).toBeNull()
  })

  it('备选一张画一列、排不下：照样给 {shown, total}', () => {
    const r = rolesFromResponse(resp([], { y: ['s1'], columns_left: { shown: 4, total: 5 } }))
    expect(r?.yDefault).toEqual({ shown: 4, total: 5 })
  })

  it('列已经全画了：没有这一句', () => {
    const r = rolesFromResponse(resp([{ question_code: 'pick_value', answer: { y: 'unsure' } }], { y: ['s1', 's2', 's3', 's4', 's5'] }))
    expect(r?.yDefault).toBeNull()
  })
})

describe('依据行末尾的两句（文案：维护者 2026-12-09 给定）', () => {
  it('横轴依据 + 宽表默认列数：各一句，接在依据之后', async () => {
    seed()
    await mount(<DataDraft />)
    expect(basis()).toContain('横轴采用「time_h」：该列按固定间隔递增，适合作为时间或条件。')
    expect(basis()).toContain('共有 5 个数值列，已绘制前 3 列。其余列可在「纵轴」中添加。')
  })

  it('没有码、没有默认列数：这两句都不出现', async () => {
    seed({ xBasis: null, yDefault: null })
    await mount(<DataDraft />)
    expect(document.body.textContent).not.toContain('横轴采用')
    expect(document.body.textContent).not.toContain('已绘制前')
  })

  it('用户已经自己点过纵轴（answers.y 在）：不再说「已绘制前 3 列」', async () => {
    seed({}, { answers: { y: ['s1', 's2', 's3', 's4'] } })
    await mount(<DataDraft />)
    expect(document.body.textContent).not.toContain('已绘制前')
  })

  it('读懂数据套用的横轴：写「依据 AI 对数据的解读」', async () => {
    seed({ xBasis: 'picked_user' }, { answers: { x: 'time_h' }, autoPicks: { x: 'time_h' } })
    await mount(<DataDraft />)
    expect(basis()).toContain('横轴依据 AI 对数据的解读选定；可在「横轴」中更改。')
  })
})

describe('纵轴多选能加到上限', () => {
  it('默认 3 列、选项共 5 列：多选里把另外两列勾上，请求里的 y 是 5 列的数组', async () => {
    seed()
    propose.mockResolvedValue({ kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', 'line_points')], roles: { x: 'time_h', y: ['s1', 's2', 's3', 's4', 's5'], group: null, facet: null, unit: null, options: { x: ['time_h'], y: COLS, group: [] } } } as unknown as AiDataProposeResponse)
    await mount(<DataPanel />)
    await act(async () => one<HTMLButtonElement>('[data-data-role="y"] [data-multi-select-trigger]').click())
    for (const c of ['s4', 's5']) await act(async () => one(`[data-multi-option="${c}"]`).click())
    await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ y: ['s1', 's2', 's3', 's4', 's5'] })
  })
})
