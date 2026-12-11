/**
 * 右栏纵轴 / 数值那一行可多选（ADR 0178 修订 2026-12-05，第二期；复用 `MultiSelect`，不造新控件）：
 * 显示的是**实际画出的**列（`roles.y`），不是用户勾的；选择按点选顺序（排序点图按第一列排）；只剩一列 = 单选（`answers.y` 是字符串，与从前逐字相同）；
 * 至少 1 个、最多 8 个（= 后端 `MULTI_Y_MAX`）；与排序名字选择（`group_keep`）、文字横轴的组合；多列时的说明句与依据句（维护者 2026-12-05 批准的原文）。
 * 取单例控件一律断言「恰好一个」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataGroupLevels, type AiDataProposeResponse } from '@/lib/api'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { CandidateStage } from './CandidateStage'
import { DataDraft } from './DataDraft'
import { DataPanel } from './DataPanel'
import { yNotAdopted } from '@/lib/dataBasis'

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

const COLS = ['a_mM', 'b_mM', 'c_mM', 'd_mM']
const roles = (yAll: string[], options = COLS) => ({ x: null, y: yAll[0] ?? null, yAll, group: null, stack: false, yExtra: 0, options: { x: ['name'], y: options, group: [] } })
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const seed = (yAll: string[], answers: Record<string, unknown> = {}, over: Record<string, unknown> = {}, options = COLS) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles(yAll, options) as never, groupLevels: null,
    candidates: candidatesFromResponse([item('c0', 'line_points')], 'pa'), thumbs: { c0: 'ready' }, answers, bindingCaptured: true, ...over,
  })
const trigger = () => one<HTMLButtonElement>('[data-data-role="y"] [data-multi-select-trigger]')
const open = async () => { await act(async () => trigger().click()) }
const on = () => qa('[data-multi-option]').filter((o) => o.getAttribute('aria-selected') === 'true').map((o) => o.getAttribute('data-multi-option'))
const click = async (name: string) => { await act(async () => one(`[data-multi-option="${name}"]`).click()) }
const esc = () => act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
const okResp = (yAll: string[]): AiDataProposeResponse =>
  ({ kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', 'line_points')], roles: { x: null, y: yAll, group: null, facet: null, unit: null, options: { x: ['name'], y: COLS, group: [] } } }) as unknown as AiDataProposeResponse

describe('纵轴多选', () => {
  it('数值列多于一列：这一行是多选（恰好一个）；只有一列数值时仍是原来的单选下拉', async () => {
    seed(['a_mM'])
    await mount(<DataPanel />)
    expect(trigger().textContent).toBe('a_mM')
    await act(async () => root.unmount())
    host.remove()
    seed(['a_mM'], {}, {}, ['a_mM'])
    await mount(<DataPanel />)
    expect(qa('[data-data-role="y"] [data-multi-select-trigger]')).toHaveLength(0)
    expect(one('[data-data-role="y"] [role=combobox]').textContent).toBe('a_mM')
  })

  it('收起时按实际画出的列并列写出来（点选顺序），浮层里勾的就是它们；最多「8 个」、至少「保留 1 个」', async () => {
    seed(['b_mM', 'a_mM'])
    await mount(<DataPanel />)
    expect(trigger().textContent).toBe('b_mM、a_mM')
    await open()
    expect(on().sort()).toEqual(['a_mM', 'b_mM'])
    expect(one('[data-popover]').textContent).toContain('最多 8 个')
  })

  it('点选顺序就是 answers.y 的顺序：先 b 后 a（取消 a 再点回来）→ 请求里 y = [b, a]；多列是数组', async () => {
    seed(['a_mM'])
    propose.mockResolvedValue(okResp(['b_mM', 'a_mM']))
    await mount(<DataPanel />)
    await open()
    await click('b_mM')
    await click('a_mM') // 取消
    await click('a_mM') // 再点回来：排到后面
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ y: ['b_mM', 'a_mM'] })
  })

  it('只剩一列 = 单选：answers.y 是字符串（与从前逐字相同）；最后一个取消不了', async () => {
    seed(['a_mM', 'b_mM'])
    propose.mockResolvedValue(okResp(['b_mM']))
    await mount(<DataPanel />)
    await open()
    await click('a_mM')
    expect(on()).toEqual(['b_mM'])
    expect(one('[data-multi-option="b_mM"]').getAttribute('aria-disabled')).toBe('true')
    await click('b_mM')
    expect(on()).toEqual(['b_mM'])
    await esc()
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ y: 'b_mM', axes: 'user' })
  })

  it('最多 8 列：第 9 个点不上', async () => {
    const nine = Array.from({ length: 9 }, (_, i) => `v${i}`)
    seed(nine.slice(0, 8), {}, {}, nine)
    await mount(<DataPanel />)
    await open()
    expect(one('[data-multi-option="v8"]').getAttribute('aria-disabled')).toBe('true')
    await click('v8')
    expect(on()).toHaveLength(8)
  })

  it('后端只采用了一部分：显示实际采用的（roles.y），不显示用户勾的——勾了三个、只画了第一个，控件里就只有第一个被勾', async () => {
    seed(['a_mM'], { y: ['a_mM', 'b_mM', 'c_mM'] })
    await mount(<DataPanel />)
    expect(trigger().textContent).toBe('a_mM')
    await open()
    expect(on()).toEqual(['a_mM'])
  })

  it('请求在途时先显示刚选的（不闪），回来后以响应为准', async () => {
    seed(['a_mM'])
    let resolve!: (r: AiDataProposeResponse) => void
    propose.mockReturnValue(new Promise((r) => { resolve = r }))
    await mount(<DataPanel />)
    await open()
    await click('b_mM')
    await esc()
    await flush()
    expect(trigger().textContent).toBe('a_mM、b_mM')
    await act(async () => resolve(okResp(['a_mM'])))
    await flush()
    expect(trigger().textContent).toBe('a_mM')
  })
})

describe('改多选时横轴原样保留（Codex P2）', () => {
  it('「不要横轴」+ 两列 → 再加第三列：answers.x 仍是 none（几列当分组，不变成以 time 为横轴的折线图）', async () => {
    seed(['a_mM', 'b_mM'], { x: 'none', y: ['a_mM', 'b_mM'] })
    propose.mockResolvedValue(okResp(['a_mM', 'b_mM', 'c_mM']))
    await mount(<DataPanel />)
    await open()
    await click('c_mM')
    await esc()
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ x: 'none', y: ['a_mM', 'b_mM', 'c_mM'] })
  })

  it('多列减到单列：沿用原有行为（放掉「不要横轴」的绑定，与单选逐字相同）', async () => {
    seed(['a_mM', 'b_mM'], { x: 'none', y: ['a_mM', 'b_mM'] })
    propose.mockResolvedValue(okResp(['a_mM']))
    await mount(<DataPanel />)
    await open()
    await click('b_mM')
    await esc()
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ y: 'a_mM', axes: 'user' })
  })

  it('点了文字横轴 + 多列：加列、减列（仍是多列）时文字横轴保留', async () => {
    seed(['a_mM', 'b_mM', 'c_mM'], { x: 'name', y: ['a_mM', 'b_mM', 'c_mM'] })
    propose.mockResolvedValue(okResp(['a_mM', 'b_mM']))
    await mount(<DataPanel />)
    await open()
    await click('c_mM')
    await esc()
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ x: 'name', y: ['a_mM', 'b_mM'] })
  })
})

describe('与别的控件的组合', () => {
  const rank = (): AiDataGroupLevels => ({
    column: 'name', status: 'subset', mode: 'chosen', total: 97, shown: 5, max_shown: 30, rank: true, default_shown: 20, truncated: false, keep: ['P0', 'P1', 'P2', 'P3', 'P4'],
    levels: Array.from({ length: 97 }, (_, i) => ({ name: `P${i}`, rows: 1, peak: 100 - i, selectable: true })),
    basis: { code: 'group_subset_chosen', params: { total: 97, shown: 5 } },
  })

  it('排序名字选择在时：改纵轴的请求同时带 x、y 数组和 group_keep（名字列没换，选择保留）', async () => {
    seed(['a_mM'], { x: 'name', group_keep: ['P0', 'P1', 'P2', 'P3', 'P4'] }, { groupLevels: rank() })
    propose.mockResolvedValue(okResp(['a_mM', 'b_mM']))
    await mount(<DataPanel />)
    expect(qa('[data-data-role="group-keep"]')).toHaveLength(1) // 两个多选并存
    await open()
    await click('b_mM')
    await esc()
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ x: 'name', group_keep: ['P0', 'P1', 'P2', 'P3', 'P4'], y: ['a_mM', 'b_mM'] })
  })

  it('换了横轴：纵轴的多选保留（后端按新横轴能不能画全决定实际采用几列）；排序名字选择照 #2597 清掉', async () => {
    seed(['a_mM', 'b_mM'], { x: 'name', y: ['a_mM', 'b_mM'], group_keep: ['P0', 'P1'] }, { groupLevels: rank() })
    propose.mockResolvedValue(okResp(['a_mM', 'b_mM']))
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('x', 'none'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ x: 'none', y: ['a_mM', 'b_mM'], axes: 'user' })
  })
})

describe('多列时的说明句与依据句（维护者 2026-12-05 批准）', () => {
  const show = async (code: string, y: string[]) => {
    const items = candidatesFromResponse([item('a', code, { values: { y }, facts: { rows: 20, drawn: 20, groups: null, n_min: null, n_max: null, x_values: null } })], 'pa')
    await mount(<CandidateStage items={items} thumbs={{ a: 'ready' }} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} />)
  }

  it('横向 / 竖向排序点图画了 3 列：说明句换成多列的那句，依据是「每行 3 个点」', async () => {
    await show('ranking_dots', ['a', 'b', 'c'])
    expect(one('[data-candidate-why]').textContent).toBe('每个类别的几个值并排在同一行，按第一列从高到低排好，看谁高谁低。')
    expect(one('[data-candidate-basis]').textContent).toBe('依据：按 20 行绘制，每行 3 个点。')
  })

  it('竖向', async () => {
    await show('ranking_points', ['a', 'b'])
    expect(one('[data-candidate-why]').textContent).toBe('每个类别的几个值并排在同一列，按第一列从高到低排好，看谁高谁低。')
    expect(one('[data-candidate-basis]').textContent).toBe('依据：按 20 行绘制，每行 2 个点。')
  })

  it('单列时三句保持原文不变', async () => {
    await show('ranking_dots', ['a'])
    expect(one('[data-candidate-why]').textContent).toBe('每个类别一个值，类别名在左、从高到低排好，看谁高谁低。')
    expect(one('[data-candidate-basis]').textContent).toBe('依据：按 20 行绘制，每行一个点。')
  })
})

describe('点名了多列、后端只采用了一部分：依据行末尾一句（维护者 2026-12-05 批准）', () => {
  const FACTS = { rows: 40, drawn: 20, groups: null, n_min: null, n_max: null, x_values: null }
  const seedDraft = (asked: unknown, adopted: string[], over: Record<string, unknown> = {}) =>
    useDataFigureStore.setState({
      selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles(adopted, ['a_mM', 'b_mM', 'c_mM', 'd_mM']) as never, groupLevels: null,
      candidates: candidatesFromResponse([item('c0', 'ranking_dots', { values: { y: adopted }, facts: FACTS })], 'pa'), thumbs: { c0: 'ready' }, answers: { y: asked }, bindingCaptured: true, ...over,
    })
  const SENT = (cols: string) => `所选的几列无法画在同一张图里，已只画「${cols}」。`
  const count = () => (document.body.textContent ?? '').split('所选的几列无法画在同一张图里').length - 1

  it('单位不同只画了一列：出现，列名是实际画出的那一列；恰好一处、就在依据行里', async () => {
    seedDraft(['energy_kJ', 'temp_K'], ['temp_K'])
    await mount(<DataDraft />)
    expect(one('[data-candidate-basis]').textContent).toContain(SENT('temp_K'))
    expect(count()).toBe(1)
  })

  it('超过排序点图的 3 列：画出的几列用「、」并列', async () => {
    seedDraft(['a_mM', 'b_mM', 'c_mM', 'd_mM'], ['a_mM', 'b_mM', 'c_mM'])
    await mount(<DataDraft />)
    expect(one('[data-candidate-basis]').textContent).toContain(SENT('a_mM、b_mM、c_mM'))
    expect(count()).toBe(1)
  })

  it.each([
    ['点名的几列全部采用', ['a_mM', 'b_mM'], ['a_mM', 'b_mM']],
    ['只点名一列（字符串）', 'a_mM', ['a_mM']],
    ['没点名', undefined, ['a_mM']],
    ['采用的不在点名里（换成了别的）', ['a_mM', 'b_mM'], ['c_mM']],
  ])('%s：不出现', async (_name, asked, adopted) => {
    seedDraft(asked, adopted as string[])
    await mount(<DataDraft />)
    expect(count()).toBe(0)
  })

  it('请求在途（phase 为 loading）时不出现：候选区本身在途时不画（answers.y 已是新的而 roles.y 还是旧的那一瞬不会闪出这句）', async () => {
    seedDraft(['energy_kJ', 'temp_K'], ['temp_K'], { phase: 'loading' })
    await mount(<DataDraft />)
    expect(count()).toBe(0)
  })

  it('yNotAdopted：真子集才有结果', () => {
    expect(yNotAdopted(['a', 'b'], ['a'])).toEqual(['a'])
    expect(yNotAdopted(['a', 'b'], ['a', 'b'])).toBeNull()
    expect(yNotAdopted('a', ['a'])).toBeNull()
    expect(yNotAdopted(['a', 'b'], ['c'])).toBeNull()
    expect(yNotAdopted(['a', 'b'], [])).toBeNull()
  })
})
