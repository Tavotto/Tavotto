/**
 * 右栏「显示」一行（分组水平很多时选画哪几个，ADR 0178 修订 2026-12-03）与图下依据行末尾的那一句：
 * 出现条件、多选浮层（已选 / 上限 / 不可选 / 至少一个）、关闭时才提交、恢复默认、键盘与 ARIA、被拒的说明、多句依据拼接。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataGroupLevels, type AiDataProposeResponse } from '@/lib/api'
import { joinBasisSentences } from '@/lib/dataBasis'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { CandidateStage } from './CandidateStage'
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
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
const qa = <T extends Element = HTMLElement>(s: string) => [...document.querySelectorAll<T>(s)]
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

const names = (n: number) => Array.from({ length: n }, (_, i) => `S${i}`)
const subset = (n: number, keep: string[], mode: 'default' | 'chosen' = 'default', over: Partial<{ selectable: (i: number) => boolean }> = {}): AiDataGroupLevels => ({
  column: 'species', status: 'subset', mode, total: n, shown: keep.length, max_shown: 8, truncated: false, keep,
  levels: names(n).map((name, i) => ({ name, rows: 100, peak: i === 12 ? null : 100 - i * 5, selectable: over.selectable?.(i) ?? true })),
  basis: { code: mode === 'chosen' ? 'group_subset_chosen' : 'group_subset_peak', params: { total: n, shown: keep.length } },
})
const roles = { x: 'step', y: 'v', yAll: ['v'], group: 'species', stack: false, yExtra: 0, options: { x: ['step'], y: ['v'], group: ['species'] } }
const item = (id: string, extra: Record<string, unknown> = {}) => ({ id, title_code: 'line_points', why_code: 'line_points', recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra })
const seed = (gl: AiDataGroupLevels | null, answers: Record<string, unknown> = { group: 'species' }) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: roles as never, groupLevels: gl,
    candidates: candidatesFromResponse([item('c0')], 'pa'), thumbs: { c0: 'ready' }, answers, bindingCaptured: true,
  })
const trigger = () => q<HTMLButtonElement>('[data-data-role="group-keep"] [data-multi-select-trigger]')
const open = async () => { await act(async () => trigger()!.click()) }
const opts = () => qa('[data-multi-option]')
const on = () => opts().filter((o) => o.getAttribute('aria-selected') === 'true').map((o) => o.getAttribute('data-multi-option'))
const click = async (name: string) => { await act(async () => q(`[data-multi-option="${name}"]`)!.click()) }
const esc = () => act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
const key = (el: Element, k: string) => act(async () => { el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })) })
const okResp = (gl: AiDataGroupLevels): AiDataProposeResponse =>
  ({ kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [item('n0', { values: { group_keep: gl.status === 'subset' ? gl.keep : [] } })], roles: { x: 'step', y: ['v'], group: 'species', facet: null, unit: null, options: { x: ['step'], y: ['v'], group: ['species'] } }, group_levels: gl }) as AiDataProposeResponse

beforeEach(() => {
  propose.mockReset()
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
})

describe('右栏「显示」一行', () => {
  it('subset：紧跟在「分组」后面、在「目的」前面；标签「显示」，触发器「已选 8 / 共 17」', async () => {
    seed(subset(17, names(8)))
    useDataFigureStore.setState({ purpose: { code: 'trend', source: 'data', options: ['trend', 'compare_groups'] } as never })
    await mount(<DataPanel />)
    const row = q('[data-data-role="group-keep"]')!
    expect(row.textContent).toContain('显示')
    expect(trigger()!.textContent).toBe('已选 8 / 共 17')
    const order = qa('[data-data-role]').map((e) => e.getAttribute('data-data-role'))
    expect(order.indexOf('group-keep')).toBe(order.indexOf('group') + 1)
    expect(order.indexOf('purpose')).toBeGreaterThan(order.indexOf('group-keep'))
  })

  it('没有 group_levels（5 个水平）/ 被拒 / 分组列不是它说的那一列：没有这一行', async () => {
    for (const [gl, answers] of [
      [null, { group: 'species' }],
      [{ column: 'sample_id', status: 'rejected', reason: 'one_row_per_level', levels: 40, max: 200, basis: { code: 'group_levels_one_row_per_level', params: { column: 'sample_id', levels: 40, max: 200 } } }, { group: 'sample_id' }],
      [subset(17, names(8)), { group: 'other' }],
      [subset(17, names(8)), { group: 'none' }],
    ] as [AiDataGroupLevels | null, Record<string, unknown>][]) {
      seed(gl, answers)
      await mount(<DataPanel />)
      expect(q('[data-data-role="group-keep"]'), JSON.stringify(gl?.status)).toBeNull()
      await act(async () => root.unmount())
      host.remove()
    }
  })

  it('分组列由后端建议（answers 没有 group、响应 roles.group 是它）：照样有这一行，改选后请求带同一分组列与 group_keep', async () => {
    seed(subset(17, names(8)), {})
    propose.mockResolvedValue(okResp(subset(17, ['S1', 'S2'], 'chosen')))
    await mount(<DataPanel />)
    expect(trigger()).not.toBeNull()
    await open()
    for (const n of ['S0', 'S3', 'S4', 'S5', 'S6', 'S7']) await click(n)
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ group: 'species', group_keep: ['S1', 'S2'] })
  })

  it('浮层：全部水平按后端顺序、已选是对勾（aria-selected）、峰值是次级灰字、没有复选框；listbox 是 aria-multiselectable', async () => {
    seed(subset(17, names(8)))
    await mount(<DataPanel />)
    await open()
    expect(opts().map((o) => o.getAttribute('data-multi-option'))).toEqual(names(17))
    expect(on()).toEqual(names(8))
    expect(q('[role=listbox]')!.getAttribute('aria-multiselectable')).toBe('true')
    expect(q('[role=popover], [data-popover] input[type=checkbox]')).toBeNull()
    expect(opts()[0]!.textContent).toBe('S0100') // 行右侧只有数字
    expect(q('[data-multi-select-hint-header]')!.textContent).toBe('峰值') // 列头固定在列表外（不随列表滚动）
    expect(q('[data-multi-select-hint-header]')!.parentElement).toBe(q('[role=listbox]')!.parentElement)
    expect(q('[data-multi-select-hint-header]')!.nextElementSibling).toBe(q('[role=listbox]'))
    expect(opts()[12]!.textContent).toBe('S12') // 没有有限值：右侧留空
    expect(q('[data-popover]')!.textContent).toContain('最多 8 个')
  })

  it('到 8 个：未选的置灰、点不上；取消一个后恢复；已选的从不置灰', async () => {
    seed(subset(17, names(8)))
    await mount(<DataPanel />)
    await open()
    const s9 = () => q('[data-multi-option="S9"]')!
    expect(s9().getAttribute('aria-disabled')).toBe('true')
    expect(s9().className).toContain('text-ink-3') // 不叠整行 opacity
    expect(s9().className).not.toContain('opacity')
    await click('S9')
    expect(on()).toEqual(names(8))
    expect(q('[data-multi-option="S0"]')!.className).not.toContain('text-ink-3')
    await click('S0')
    expect(on()).toEqual(names(8).slice(1))
    expect(s9().getAttribute('aria-disabled')).toBeNull()
    await click('S9')
    expect(on()).toContain('S9')
  })

  it('只剩 1 个：它取消不了（aria-disabled + title 说明）', async () => {
    seed(subset(17, ['S0']))
    await mount(<DataPanel />)
    await open()
    await click('S0')
    expect(on()).toEqual(['S0'])
    expect(q('[data-multi-option="S0"]')!.getAttribute('aria-disabled')).toBe('true')
    expect(q('[data-multi-option="S0"]')!.getAttribute('title')).toBe('至少保留 1 个')
    await click('S1')
    await click('S0')
    expect(on()).toEqual(['S1'])
  })

  it('不可选的水平：置灰、点不上、title 说明', async () => {
    seed(subset(17, names(8), 'default', { selectable: (i) => i !== 10 }))
    await mount(<DataPanel />)
    await open()
    await click('S1') // 先腾一个位置，排除「到上限」的干扰
    const el = q('[data-multi-option="S10"]')!
    expect(el.className).toContain('text-ink-3')
    expect(el.getAttribute('title')).toBe('名称过长，无法选择')
    await click('S10')
    expect(on()).not.toContain('S10')
  })

  it('关闭时有变化才带 group_keep 重新出候选；点十下也只发一次；没变化（含点了又点回来）不发', async () => {
    seed(subset(17, names(8)))
    propose.mockResolvedValue(okResp(subset(17, ['S1', 'S2', 'S8'], 'chosen')))
    await mount(<DataPanel />)
    await open()
    await click('S0')
    await click('S0') // 点回来
    await esc()
    expect(propose).not.toHaveBeenCalled()
    await open()
    for (const n of ['S0', 'S3', 'S4', 'S5', 'S6', 'S7']) await click(n)
    await click('S8')
    expect(propose).not.toHaveBeenCalled() // 浮层开着，不发
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ group: 'species', group_keep: ['S1', 'S2', 'S8'] }) // 按列表顺序，不按点选顺序
  })

  it('请求在途：触发器先显示所选的个数（不闪），回来以响应为准', async () => {
    seed(subset(17, names(8)))
    let release!: (v: AiDataProposeResponse) => void
    propose.mockReturnValue(new Promise((r) => (release = r)))
    await mount(<DataPanel />)
    await open()
    await click('S7')
    await click('S6')
    await esc()
    expect(trigger()!.textContent).toBe('已选 6 / 共 17')
    expect(trigger()!.getAttribute('aria-busy')).toBe('true')
    await act(async () => release(okResp(subset(17, names(6), 'chosen'))))
    await flush()
    expect(trigger()!.textContent).toBe('已选 6 / 共 17')
    expect(trigger()!.getAttribute('aria-busy')).toBeNull()
  })

  it('浮层打开期间：触发器的「已选 N / 共 M」与「恢复默认」的可用态跟着浮层里当前的勾选即时变；不发请求', async () => {
    seed(subset(17, names(8)))
    await mount(<DataPanel />)
    await open()
    const reset = () => q<HTMLButtonElement>('[data-multi-select-action]')!
    expect(reset().disabled).toBe(true) // 与缺省相同
    await click('S7')
    await click('S6')
    expect(trigger()!.textContent).toBe('已选 6 / 共 17')
    expect(reset().disabled).toBe(false)
    await click('S6')
    await click('S7')
    expect(trigger()!.textContent).toBe('已选 8 / 共 17')
    expect(reset().disabled).toBe(true) // 点回缺省集合又置灰
    expect(propose).not.toHaveBeenCalled()
  })

  it('已确认的是用户选的：浮层里勾成缺省的 8 个时「恢复默认」置灰、勾成别的时可用', async () => {
    seed(subset(17, ['S1', 'S2', 'S3'], 'chosen'), { group: 'species', group_keep: ['S1', 'S2', 'S3'] })
    await mount(<DataPanel />)
    await open()
    const reset = () => q<HTMLButtonElement>('[data-multi-select-action]')!
    expect(reset().disabled).toBe(false)
    for (const n of ['S0', 'S4', 'S5', 'S6', 'S7']) await click(n)
    await click('S1')
    await click('S2')
    await click('S3') // 现在是 S0 S4–S7：只有 5 个，再补三个到缺省 S0–S7
    expect(on()).toEqual(['S0', 'S4', 'S5', 'S6', 'S7'])
    for (const n of ['S1', 'S2', 'S3']) await click(n)
    expect(on()).toEqual(names(8))
    expect(reset().disabled).toBe(true)
  })

  it('恢复默认：浮层里的勾选立刻回到缺省集合（不关浮层、不发请求），关闭时与提交前不同才提交，且不带 group_keep', async () => {
    seed(subset(17, ['S1', 'S2'], 'chosen'), { group: 'species', group_keep: ['S1', 'S2'] })
    propose.mockResolvedValue(okResp(subset(17, names(8))))
    await mount(<DataPanel />)
    await open()
    await click('S5')
    await act(async () => q<HTMLButtonElement>('[data-multi-select-action]')!.click())
    expect(q('[role=listbox]')).not.toBeNull() // 没关
    expect(on()).toEqual(names(8))
    expect(trigger()!.textContent).toBe('已选 8 / 共 17')
    expect(propose).not.toHaveBeenCalled()
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ group: 'species' })
  })

  it('键盘焦点在「恢复默认」上按回车 / 空格：不拦原生激活（没有 preventDefault）、不切换高亮的选项', async () => {
    seed(subset(17, ['S1', 'S2'], 'chosen'), { group: 'species', group_keep: ['S1', 'S2'] })
    await mount(<DataPanel />)
    await open()
    const reset = q<HTMLButtonElement>('[data-multi-select-action]')!
    for (const k of ['Enter', ' ']) {
      const ev = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })
      await act(async () => { reset.dispatchEvent(ev) })
      expect(ev.defaultPrevented, k).toBe(false)
      expect(on(), k).toEqual(['S1', 'S2'])
    }
    await act(async () => reset.click()) // 原生激活（回车 / 空格最终就是这一下）：回到缺省
    expect(on()).toEqual(names(8))
  })

  it('恢复默认之后又手动改回提交前的选择再关闭：没有变化，不发', async () => {
    seed(subset(17, ['S1', 'S2'], 'chosen'), { group: 'species', group_keep: ['S1', 'S2'] })
    await mount(<DataPanel />)
    await open()
    await act(async () => q<HTMLButtonElement>('[data-multi-select-action]')!.click())
    for (const n of names(8).filter((x) => x !== 'S1' && x !== 'S2')) await click(n)
    expect(on()).toEqual(['S1', 'S2'])
    await esc()
    await flush()
    expect(propose).not.toHaveBeenCalled()
  })

  it('水平多：超过 12 个有筛选框（占位「筛选」），筛选按名字；列表有固定最大高度并可滚动', async () => {
    seed(subset(150, names(8)))
    await mount(<DataPanel />)
    await open()
    const search = q<HTMLInputElement>('[data-multi-select-search]')!
    expect(search.placeholder).toBe('筛选')
    expect(q('[role=listbox]')!.className).toContain('max-h-66')
    expect(q('[role=listbox]')!.className).toContain('overflow-y-auto')
    expect(opts()).toHaveLength(150)
    await act(async () => {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      set.call(search, 'S14')
      search.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(opts().map((o) => o.getAttribute('data-multi-option'))).toEqual(['S14', 'S140', 'S141', 'S142', 'S143', 'S144', 'S145', 'S146', 'S147', 'S148', 'S149'])
  })

  it('12 个及以下没有筛选框', async () => {
    seed(subset(12, names(8)))
    await mount(<DataPanel />)
    await open()
    expect(q('[data-multi-select-search]')).toBeNull()
  })

  it('键盘（列表上）：↑↓ 移高亮、空格 / 回车切换、Esc 关闭并提交；ARIA 指向高亮项', async () => {
    seed(subset(10, names(8)))
    propose.mockResolvedValue(okResp(subset(10, names(8).slice(1), 'chosen')))
    await mount(<DataPanel />)
    await open()
    const list = q('[role=listbox]')!
    expect(list.getAttribute('aria-label')).toBe('显示')
    const active = () => q('[data-multi-option][data-active]')!.getAttribute('data-multi-option')
    expect(active()).toBe('S0')
    expect(list.getAttribute('aria-activedescendant')).toBe(q('[data-multi-option="S0"]')!.id)
    await key(list, 'ArrowDown')
    expect(active()).toBe('S1')
    await key(list, 'ArrowUp')
    await key(list, 'ArrowUp')
    expect(active()).toBe('S9') // 回绕
    await key(list, 'ArrowDown')
    expect(active()).toBe('S0')
    await key(list, ' ')
    expect(on()).not.toContain('S0')
    await key(list, 'ArrowDown')
    await key(list, 'ArrowDown')
    await key(list, 'ArrowDown') // S3
    await key(list, 'Enter')
    expect(on()).not.toContain('S3')
    await key(list, 'ArrowDown')
    await key(list, 'ArrowDown')
    await key(list, 'ArrowDown') // S6 → 再往下到 S8（未选），没满，Enter 选上
    await key(list, 'ArrowDown')
    await key(list, 'ArrowDown')
    await key(list, 'Enter')
    expect(on()).toContain('S8')
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers!.group_keep).toEqual(['S1', 'S2', 'S4', 'S5', 'S6', 'S7', 'S8'])
  })

  it('键盘（筛选框里）：空格是打字，回车才切换高亮项', async () => {
    seed(subset(20, names(8)))
    await mount(<DataPanel />)
    await open()
    const search = q<HTMLInputElement>('[data-multi-select-search]')!
    await key(search, ' ')
    expect(on()).toEqual(names(8)) // 空格没有切换
    await key(search, 'Enter') // 高亮在 S0（已选）→ 取消
    expect(on()).not.toContain('S0')
  })
})

describe('图下依据行', () => {
  const show = (it: Record<string, unknown>, gl: AiDataGroupLevels | null) => {
    const items = candidatesFromResponse([item('a', { title_code: 'line_band', facts: { rows: 100, drawn: 100, groups: 8, n_min: 12, n_max: 12, x_values: 12 }, ...it })], 'pa')
    return mount(<CandidateStage items={items} thumbs={{ a: 'ready' }} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} groupLevels={gl} />)
  }
  const line = () => q('[data-candidate-basis]')!.textContent!

  it('用了子集的备选：依据后面直接接「共 17 个，显示峰值最高的 8 个。」（中文句号后不留空）；选过的换「显示所选的」', async () => {
    await show({ values: { group_keep: names(8) } }, subset(17, names(8)))
    expect(line()).toMatch(/^依据：.+。共 17 个，显示峰值最高的 8 个。$/)
    await act(async () => root.unmount())
    host.remove()
    await show({ values: { group_keep: ['S1', 'S2'] } }, subset(17, ['S1', 'S2'], 'chosen'))
    expect(line().endsWith('共 17 个，显示所选的 2 个。')).toBe(true)
  })

  it('没用子集的备选（没有 values.group_keep）不写这一句', async () => {
    await show({ values: { group: null } }, subset(17, names(8)))
    expect(line()).not.toContain('共 17 个')
  })

  it('被拒：所有备选都写后端给的那一句；没有别的依据时只有这一句（不带「依据：」前缀）', async () => {
    const rejected: AiDataGroupLevels = { column: 'sample_id', status: 'rejected', reason: 'one_row_per_level', levels: 40, max: 200, basis: { code: 'group_levels_one_row_per_level', params: { column: 'sample_id', levels: 40, max: 200 } } }
    await show({}, rejected)
    expect(line()).toMatch(/。分组列「sample_id」有 40 个取值，平均每个取值不足两行，更像标签或编号，未按它分组。$/)
    await act(async () => root.unmount())
    host.remove()
    await show({ facts: null }, rejected)
    expect(line()).toBe('分组列「sample_id」有 40 个取值，平均每个取值不足两行，更像标签或编号，未按它分组。')
  })

  it('不认得的 basis.code：不写句子，不露键名', async () => {
    await show({ values: { group_keep: names(8) } }, { ...subset(17, names(8)), basis: { code: 'group_subset_future', params: {} } })
    expect(line()).not.toContain('group_subset')
    expect(line()).not.toContain('共 17')
  })
})

describe('没有可画的备选（nothing）', () => {
  it('分组列被拒：原因那一句之后接后端给的这一句；没被拒就没有', async () => {
    const rejected: AiDataGroupLevels = { column: 'sample_id', status: 'rejected', reason: 'too_many_levels', levels: 300, max: 200, basis: { code: 'group_levels_too_many_levels', params: { column: 'sample_id', levels: 300, max: 200 } } }
    useDataFigureStore.setState({ selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'nothing', nothingReasons: ['no_numeric_column'], groupLevels: rejected, bindingCaptured: true })
    await mount(<DataDraft />)
    expect(q('[data-studio-nothing]')!.textContent).toBe('这张表里没有数值列。')
    expect(q('[data-studio-group-levels]')!.textContent).toBe('分组列「sample_id」的取值多于 200 个，不适合按它分组。')
    act(() => useDataFigureStore.setState({ groupLevels: null }))
    expect(q('[data-studio-group-levels]')).toBeNull()
  })
})

describe('多句依据的拼接', () => {
  it('中文句号后直接连、英文空一格；空句跳过；没有句子 = null', () => {
    expect(joinBasisSentences(['依据：甲。', '共 17 个。', null, ''], 'zh-CN')).toBe('依据：甲。共 17 个。')
    expect(joinBasisSentences(['Basis: a.', 'Showing 8 of 17.', 'Third.'], 'en-US')).toBe('Basis: a. Showing 8 of 17. Third.')
    expect(joinBasisSentences([null, undefined, ''], 'zh-CN')).toBeNull()
  })

  it('繁体、日文同中文（「。」后直接连）；韩文与欧洲语言空一格', () => {
    expect(joinBasisSentences(['依據：甲。', '共 17 個。'], 'zh-TW')).toBe('依據：甲。共 17 個。')
    expect(joinBasisSentences(['根拠：甲。', '全 17 件。'], 'ja-JP')).toBe('根拠：甲。全 17 件。')
    expect(joinBasisSentences(['근거: 갑.', '총 17개.'], 'ko-KR')).toBe('근거: 갑. 총 17개.')
    expect(joinBasisSentences(['Grundlage: a.', 'Dritte.'], 'de-DE')).toBe('Grundlage: a. Dritte.')
  })
})
