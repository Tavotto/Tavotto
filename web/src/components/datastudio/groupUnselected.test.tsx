/**
 * 「画不出」状态下右栏仍能走出去（ADR 0178 修订 2026-12-04）：
 * ① `nothing` + `group_units_differ` + `group_levels.mode === "unselected"`（`keep` 为空）：右栏「显示」多选行照常出现、触发器「已选 0 / 共 N」，
 *    用户选定后的请求带同一分组列（`answers.group`）与 `group_keep`；
 * ② `nothing` + `x_not_categorical`：右栏「横轴」下拉仍在（值是用户点的那一列），改选后的请求带 `answers.x`；`nothing` 那一句话是 `reason.x_not_categorical`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataGroupLevels, type AiDataProposeResponse } from '@/lib/api'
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
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)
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

const names = Array.from({ length: 20 }, (_, i) => `param_${String(i).padStart(2, '0')}`)
const unselected = (): AiDataGroupLevels => ({
  column: 'param', status: 'subset', mode: 'unselected', total: 20, shown: 0, max_shown: 8, truncated: false, keep: [],
  levels: names.map((name, i) => ({ name, rows: 6, peak: 200 - i * 5, selectable: true })),
  basis: { code: 'group_subset_unselected', params: { total: 20, shown: 0 } },
})
const roles = { x: 'idx', y: 'value', yAll: ['value'], group: 'param', stack: false, yExtra: 0, options: { x: ['idx'], y: ['value'], group: ['param'] } }
const seed = (over: Record<string, unknown>) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'nothing', session: null, candidates: [], thumbs: {},
    bindingCaptured: true, ...over,
  })
const trigger = () => q<HTMLButtonElement>('[data-data-role="group-keep"] [data-multi-select-trigger]')
const click = async (name: string) => { await act(async () => q(`[data-multi-option="${name}"]`)!.click()) }
const esc = () => act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })

describe('nothing + group_units_differ（先请用户选取值）', () => {
  it('右栏「显示」行照常出现，触发器「已选 0 / 共 20」；选定后请求带同一分组列与 group_keep', async () => {
    seed({ nothingReasons: ['group_units_differ'], roles: roles as never, groupLevels: unselected(), answers: { group: 'param' } })
    propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [] } as unknown as AiDataProposeResponse)
    await mount(<DataPanel />)
    expect(q('[data-data-role="group-keep"]')).not.toBeNull()
    expect(trigger()!.textContent).toBe('已选 0 / 共 20')
    await act(async () => trigger()!.click())
    await click('param_01')
    await click('param_04')
    await esc()
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toEqual({ group: 'param', group_keep: ['param_01', 'param_04'] })
  })

  it('分组列是后端建议的（answers 没有 group）：请求里把它钉上', async () => {
    seed({ nothingReasons: ['group_units_differ'], roles: roles as never, groupLevels: unselected(), answers: {} })
    propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [] } as unknown as AiDataProposeResponse)
    await mount(<DataPanel />)
    await act(async () => trigger()!.click())
    await click('param_02')
    await esc()
    await flush()
    expect(propose.mock.calls[0]![0].answers).toEqual({ group: 'param', group_keep: ['param_02'] })
  })

  it('文字类别横轴 + 水平很多的分组（建议带来、answers 为空）：后端 roles.group 与 group_levels.column 同为分组列，「显示」行出现；口径不一致时才会被藏起来', async () => {
    const textXRoles = { ...roles, x: null, group: 'param', options: { x: [], y: ['value'], group: ['kind', 'param'] } }
    seed({ nothingReasons: ['group_units_differ'], roles: textXRoles as never, groupLevels: unselected(), answers: {} })
    await mount(<DataPanel />)
    expect(trigger()).not.toBeNull()
    await act(async () => root.unmount())
    host.remove()
    // 对照：roles.group 指向横轴那一列（修复前后端的口径）时行被藏起来——所以口径由后端保证一致
    seed({ nothingReasons: ['group_units_differ'], roles: { ...textXRoles, group: 'kind' } as never, groupLevels: unselected(), answers: {} })
    await mount(<DataPanel />)
    expect(trigger()).toBeNull()
  })

  it('「没有可画的」那一句是 reason.group_units_differ', async () => {
    seed({ nothingReasons: ['group_units_differ'], roles: roles as never, groupLevels: unselected(), answers: { group: 'param' } })
    await mount(<DataDraft />)
    expect(q('[data-studio-nothing]')!.textContent).toBe('各取值的单位不一致，不宜画在同一张图里，请先在右侧选择要显示的取值。')
  })
})

describe('nothing + x_not_categorical（所选横轴当不了类别轴）', () => {
  // 后端如实报用户点的那一列（2026-12-05 起，`roles.x` = 所选文字列），数值列与文字列都在下拉里
  const noX = { ...roles, x: 'pair', options: { x: ['slot', 'pair'], y: ['value'], group: ['param'] } }

  it('右栏「横轴」下拉仍在、值是所选的那一列；那一句是 reason.x_not_categorical', async () => {
    seed({ nothingReasons: ['x_not_categorical'], roles: noX as never, groupLevels: null, answers: { y: 'value', x: 'pair' } })
    await mount(
      <>
        <DataDraft />
        <DataPanel />
      </>,
    )
    expect(q('[data-data-role="x"]')).not.toBeNull()
    expect(q('[data-data-role="x"] [role=combobox]')!.textContent).toBe('pair')
    expect(q('[data-studio-nothing]')!.textContent).toContain('所选横轴不能作为类别横轴，未能出图。')
  })

  it('改选横轴：请求带 answers.x（用户显式给的优先于建议）', async () => {
    seed({ nothingReasons: ['x_not_categorical'], roles: noX as never, groupLevels: null, answers: { y: 'value', x: 'pair' } })
    propose.mockResolvedValue({ kind: 'nothing', reasons: [], dropped: [] } as unknown as AiDataProposeResponse)
    await mount(<DataPanel />)
    await act(async () => useDataFigureStore.getState().setRole('x', 'slot'))
    await flush()
    expect(propose.mock.calls[0]![0].answers).toMatchObject({ x: 'slot' })
  })
})
