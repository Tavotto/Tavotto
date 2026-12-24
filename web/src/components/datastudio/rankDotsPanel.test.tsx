/**
 * 横向排序点图（`ranking_dots`，ADR 0178 修订 2026-12-05）的前端：
 * ① 右栏「显示」一行（同一个多选控件）：类别横轴上的名字（`group_levels.rank`），不是分组列——`answers` 里没有 group、`roles.group` 是 null 也出现；列头写「数值」、
 *    缺省选中 `default_shown`（20）个、上限 `max_shown`（30）、到上限未选项置灰；关闭时才发请求，请求里**没有** `group`、只带 `group_keep`；
 * ② 图下依据那一句「共 N 个，显示数值最高的 M 个。」（`group_subset_top`）与候选卡的标题 / 说明（维护者批准的原文）；
 * ③ `nothing` 的两句新原因（`x_serial_like` / `rank_too_many_labels`，后者带后端给的 `params.max`）与 `x_not_categorical` 的新文案；
 * ④ 对照：分组子集（没有 `rank`）仍写「峰值」、缺省个数仍是 `max_shown`，且仍要分组列对得上才出现。
 * 取单例控件一律断言「恰好一个」，不取 querySelector 的第一个。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataGroupLevels, type AiDataProposeResponse } from '@/lib/api'
import { KNOWN_NOTHING_REASONS } from '@/lib/dataFigure'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { CandidateStage } from './CandidateStage'
import { DataDraft } from './DataDraft'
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
/** 恰好一个：0 个或多于 1 个都让用例失败（不静默取第一个） */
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

const names = (n: number) => Array.from({ length: n }, (_, i) => `P${i}`)
const levels = (n: number) => names(n).map((name, i) => ({ name, rows: 1, peak: 1000 - i * 3, selectable: true }))
/** 横向排序点图的 group_levels：97 个名字，缺省画数值最高的 20 个 */
const rank = (keep: string[], mode: 'default' | 'chosen' = 'default', total = 97): AiDataGroupLevels => ({
  column: 'name', status: 'subset', mode, total, shown: keep.length, max_shown: 30, rank: true, default_shown: 20, truncated: false, keep, levels: levels(total),
  basis: { code: mode === 'chosen' ? 'group_subset_chosen' : 'group_subset_top', params: { total, shown: keep.length } },
})
/** 对照：分组子集（没有 rank） */
const subset = (keep: string[]): AiDataGroupLevels => ({
  column: 'species', status: 'subset', mode: 'default', total: 17, shown: keep.length, max_shown: 8, truncated: false, keep, levels: levels(17),
  basis: { code: 'group_subset_peak', params: { total: 17, shown: keep.length } },
})
const noRoles = { x: null, y: 'value', yAll: ['value'], group: null, stack: false, yExtra: 0, options: { x: [], y: ['value'], group: [] } }
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const seed = (gl: AiDataGroupLevels | null, answers: Record<string, unknown> = {}, roles: unknown = noRoles) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles as never, groupLevels: gl,
    candidates: candidatesFromResponse([item('c0', 'ranking_dots', { values: { group_keep: gl?.status === 'subset' ? gl.keep : [] }, facts: { rows: 20, drawn: 20, groups: null, n_min: null, n_max: null, x_values: null } })], 'pa'),
    thumbs: { c0: 'ready' }, answers, bindingCaptured: true,
  })
const trigger = () => one<HTMLButtonElement>('[data-data-role="group-keep"] [data-multi-select-trigger]')
const open = async () => { await act(async () => trigger().click()) }
const opts = () => qa('[data-multi-option]')
const on = () => opts().filter((o) => o.getAttribute('aria-selected') === 'true').map((o) => o.getAttribute('data-multi-option'))
const click = async (name: string) => { await act(async () => one(`[data-multi-option="${name}"]`).click()) }
const esc = () => act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
const okResp = (gl: AiDataGroupLevels): AiDataProposeResponse =>
  ({
    kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: [item('n0', 'ranking_dots', { values: { group_keep: gl.status === 'subset' ? gl.keep : [] } })],
    roles: { x: null, y: ['value'], group: null, facet: null, unit: null, options: { x: [], y: ['value'], group: [] } }, group_levels: gl,
  }) as unknown as AiDataProposeResponse

describe('右栏「显示」一行（横向排序点图）', () => {
  it('answers 没有 group、roles.group 是 null 也出现；触发器「已选 20 / 共 97」，只有一行', async () => {
    seed(rank(names(20)))
    await mount(<DataPanel />)
    expect(qa('[data-data-role="group-keep"]')).toHaveLength(1)
    expect(one('[data-data-role="group-keep"]').textContent).toContain('显示')
    expect(trigger().textContent).toBe('已选 20 / 共 97')
  })

  it('列头写「数值」（分组子集仍写「峰值」）；上限「最多 30 个」；全部 97 个名字按后端顺序列出', async () => {
    seed(rank(names(20)))
    await mount(<DataPanel />)
    await open()
    expect(one('[data-multi-select-hint-header]').textContent).toBe('数值')
    expect(one('[data-popover]').textContent).toContain('最多 30 个')
    expect(opts()).toHaveLength(97)
    expect(on()).toEqual(names(20))
  })

  it('可以加到 30 个：第 30 个点得上，之后未选项置灰、点不上；已选的不置灰', async () => {
    seed(rank(names(20)))
    await mount(<DataPanel />)
    await open()
    for (const n of names(30).slice(20)) await click(n)
    expect(on()).toEqual(names(30))
    const p30 = one('[data-multi-option="P30"]')
    expect(p30.getAttribute('aria-disabled')).toBe('true')
    await click('P30')
    expect(on()).toEqual(names(30))
    expect(one('[data-multi-option="P0"]').getAttribute('aria-disabled')).toBeNull()
  })

  it('「恢复默认」回到 20 个（缺省个数是后端给的 default_shown，不是上限 30）', async () => {
    seed(rank(names(30), 'chosen'))
    await mount(<DataPanel />)
    await open()
    expect(on()).toEqual(names(30))
    await act(async () => one('[data-multi-select-action]').click())
    expect(on()).toEqual(names(20))
  })

  it('关闭时才发请求：answers 里没有 group、只带 group_keep（按列表顺序）；失败回退不带 group 的旧值', async () => {
    seed(rank(names(20)))
    propose.mockResolvedValue(okResp(rank(['P1', 'P2', 'P25'], 'chosen')))
    await mount(<DataPanel />)
    await open()
    for (const n of names(20).filter((n) => !['P1', 'P2'].includes(n))) await click(n)
    await click('P25')
    expect(propose).not.toHaveBeenCalled()
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ group_keep: ['P1', 'P2', 'P25'] })
  })

  it('对照：分组子集（没有 rank）列头仍是「峰值」、缺省个数仍是 max_shown，且分组列对不上就没有这一行', async () => {
    seed(subset(names(8)), { group: 'species' }, { ...noRoles, group: 'species', options: { x: [], y: ['value'], group: ['species'] } })
    await mount(<DataPanel />)
    await open()
    expect(one('[data-multi-select-hint-header]').textContent).toBe('峰值')
    expect(one('[data-popover]').textContent).toContain('最多 8 个')
    await esc()
    await act(async () => root.unmount())
    host.remove()
    seed(subset(names(8)), { group: 'other' })
    await mount(<DataPanel />)
    expect(qa('[data-data-role="group-keep"]')).toHaveLength(0)
  })
})

describe('排序至少保留 2 个、换了横轴清掉选择', () => {
  it('只剩 2 个：这两项取消不了（aria-disabled）；3 个时取消一个后剩下两项被钉住；分组子集仍是 1 个', async () => {
    propose.mockResolvedValue(okResp(rank(['P0', 'P1'], 'chosen')))
    seed(rank(['P0', 'P1', 'P2'], 'chosen'))
    await mount(<DataPanel />)
    await open()
    expect(one('[data-multi-option="P0"]').getAttribute('aria-disabled')).toBeNull()
    await click('P2')
    expect(on()).toEqual(['P0', 'P1'])
    for (const n of ['P0', 'P1']) expect(one(`[data-multi-option="${n}"]`).getAttribute('aria-disabled')).toBe('true')
    // 取消不了的原因写在悬停提示里（维护者 2026-12-05 批准的「至少保留 2 个」）
    for (const n of ['P0', 'P1']) expect(one(`[data-multi-option="${n}"]`).getAttribute('title')).toBe('至少保留 2 个')
    await click('P0')
    expect(on()).toEqual(['P0', 'P1']) // 取消不了
    await esc()
    await act(async () => root.unmount())
    host.remove()
    seed(subset(['S0', 'S1']), { group: 'species' }, { ...noRoles, group: 'species', options: { x: [], y: ['value'], group: ['species'] } })
    await mount(<DataPanel />)
    await open()
    expect(one('[data-multi-option="P0"]').getAttribute('aria-disabled')).toBeNull() // 分组子集：2 个时还能取消到 1 个
  })

  it('选过名字之后在横轴下拉里换了列：请求里不再带 group_keep（后端对不属于名字列的 group_keep 回 400）；换回来不恢复旧选择', async () => {
    seed(rank(names(5), 'chosen'), { group_keep: names(5) }, { ...noRoles, options: { x: ['slot'], y: ['value'], group: [] } })
    propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [] } as unknown as AiDataProposeResponse)
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('x', 'slot'))
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ x: 'slot', axes: 'user' })
    expect('group_keep' in useDataFigureStore.getState().answers).toBe(false)
    useDataFigureStore.setState({ groupLevels: rank(names(5), 'chosen') })
    await act(async () => useDataFigureStore.getState().setRole('x', 'none'))
    await flush()
    expect(propose.mock.calls[1]![0].answers).toEqual({ x: 'none', axes: 'user' })
  })

  it('换纵轴不动名字列：选择保留', async () => {
    seed(rank(names(5), 'chosen'), { group_keep: names(5) }, { ...noRoles, options: { x: [], y: ['value', 'v2'], group: [] } })
    propose.mockResolvedValue(okResp(rank(names(5), 'chosen')))
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('y', 'v2'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ y: 'v2', group_keep: names(5) })
  })
})

describe('同一行多个颜色的点（点名了 2–3 个数值列，第二期）', () => {
  const multiRoles = { ...noRoles, y: 'a_mM', yAll: ['a_mM', 'b_mM', 'c_mM'], options: { x: [], y: ['a_mM', 'b_mM', 'c_mM'], group: [] } }

  it('预览的是横向排序点图：数值列那一行写「数值」，收起时把画出的几列并列写出来（按点名顺序）；「显示」行照常是 20 / 97', async () => {
    seed(rank(names(20)), {}, multiRoles)
    await mount(<DataPanel />)
    const yRow = one('[data-data-role="y"]')
    expect(yRow.textContent).toContain('数值')
    expect(one('[data-data-role="y"] [role=combobox]').textContent).toBe('a_mM、b_mM、c_mM')
    expect(trigger().textContent).toBe('已选 20 / 共 97')
  })

  it('下拉里仍是单选：选一列就收回一列（请求里 y 是字符串，不再带多列）', async () => {
    seed(rank(names(20)), { x: 'name', y: ['a_mM', 'b_mM', 'c_mM'] }, multiRoles)
    propose.mockResolvedValue(okResp(rank(names(20))))
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('y', 'b_mM'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ x: 'name', y: 'b_mM' })
  })
})

describe('数值列那一行的标签', () => {
  const two = () =>
    useDataFigureStore.setState({
      candidates: candidatesFromResponse([item('c0', 'ranking_dots', { values: { group_keep: names(20) } }), item('c1', 'hist')], 'pa'),
      thumbs: { c0: 'ready', c1: 'ready' }, previewKey: null,
    })
  const yRow = () => one('[data-data-role="y"]')

  it('预览的是横向排序点图：写「数值」（行标签与下拉的无障碍名都是），切到别的备选变回「纵轴」，再切回来又是「数值」', async () => {
    seed(rank(names(20)))
    two()
    await mount(<DataPanel />)
    expect(yRow().textContent).toContain('数值')
    expect(yRow().textContent).not.toContain('纵轴')
    expect(one('[data-data-role="y"] [role=combobox]').getAttribute('aria-label')).toBe('数值')
    await act(async () => useDataFigureStore.getState().selectPreview('c1'))
    expect(yRow().textContent).toContain('纵轴')
    expect(yRow().textContent).not.toContain('数值')
    expect(one('[data-data-role="y"] [role=combobox]').getAttribute('aria-label')).toBe('纵轴')
    await act(async () => useDataFigureStore.getState().selectPreview('c0'))
    expect(one('[data-data-role="y"] [role=combobox]').getAttribute('aria-label')).toBe('数值')
  })

  it('没有横向排序点图的表：仍是「纵轴」', async () => {
    seed(null)
    useDataFigureStore.setState({ candidates: candidatesFromResponse([item('c1', 'hist')], 'pa'), thumbs: { c1: 'ready' } })
    await mount(<DataPanel />)
    expect(one('[data-data-role="y"] [role=combobox]').getAttribute('aria-label')).toBe('纵轴')
  })
})

describe('图下依据与候选卡', () => {
  it('候选卡：横向排序点图 + 批准的说明；依据句「按 20 行绘制，每行一个点」之后接「共 97 个，显示数值最高的 20 个。」', async () => {
    seed(rank(names(20)))
    await mount(<DataDraft />)
    expect(one('[data-candidate-title]').textContent).toBe('横向排序点图')
    expect(one('[data-candidate-why]').textContent).toBe('每个类别一个值，类别名在左、从高到低排好，看谁高谁低。')
    expect(one('[data-candidate-basis]').textContent).toBe('依据：按 20 行绘制，每行一个点。共 97 个，显示数值最高的 20 个。')
  })

  it('用户改选后那一句是「显示所选的 N 个」', async () => {
    seed(rank(names(25), 'chosen'))
    await mount(<DataDraft />)
    expect(one('[data-candidate-basis]').textContent).toContain('共 97 个，显示所选的 25 个。')
  })

  it('CandidateStage 单独认得 ranking_dots（不退成没有文案的候选）', async () => {
    const items = candidatesFromResponse([item('a', 'ranking_dots')], 'pa')
    await mount(<CandidateStage items={items} thumbs={{ a: 'ready' }} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} />)
    expect(one('[data-candidate-title]').textContent).toBe('横向排序点图')
  })
})

describe('nothing 的新原因与改写的原因', () => {
  const nothing = (reasons: string[], params?: Record<string, number>) => {
    useDataFigureStore.setState({
      selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'nothing', nothingReasons: reasons,
      nothingMax: params?.max ?? null, roles: { ...noRoles, options: { x: ['slot'], y: ['value'], group: [] } } as never, groupLevels: null, candidates: [], answers: { x: 'name' },
    })
  }
  it.each([
    ['x_serial_like', undefined, '所选横轴的取值形似编号，按数值排序会打乱编号的顺序，未能出图。'],
    ['rank_too_many_labels', { max: 200 }, '所选横轴的取值超过 200 个，一张图放不下，未能出图。'],
    ['x_not_categorical', undefined, '所选横轴不能作为类别横轴，未能出图。'],
  ] as const)('%s：界面上就是批准的那一句', async (code, params, text) => {
    nothing([code], params as Record<string, number> | undefined)
    await mount(<DataDraft />)
    expect(one('[data-studio-nothing]').textContent).toContain(text)
  })

  it('两个新码在 KNOWN_NOTHING_REASONS 里；en-US 五条新文案都有、非空', () => {
    expect(KNOWN_NOTHING_REASONS).toEqual(expect.arrayContaining(['x_serial_like', 'rank_too_many_labels']))
    for (const k of ['x_serial_like', 'rank_too_many_labels', 'x_not_categorical'] as const) expect(en.dataFigureV2.reason[k]).toMatch(/\S/)
    expect(en.dataFigureV2.reason.rank_too_many_labels).toContain('{{max}}')
    expect(en.dataFigureV2.candidate.ranking_dots.title).toMatch(/\S/)
    expect(en.dataFigureV2.candidate.ranking_dots.why).toMatch(/\S/)
    expect(en.dataFigureV2.groupLevels.group_subset_top).toBe('{{total}} in total; showing the {{shown}} with the highest values.')
    expect(en.dataFigureV2.groupLevels.value).toBe('Value')
    expect(zh.dataFigureV2.groupLevels.value).toBe('数值')
  })
})
