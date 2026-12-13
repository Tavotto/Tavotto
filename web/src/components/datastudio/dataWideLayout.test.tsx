/**
 * 右栏横轴下拉末尾的「数据排布」一组（外部评审 2026-12-11 P7，ADR 0178 修订 2026-12-13）：只由用户点选，不自动生效、不加新行。
 * ① 后端给了 `wide_options` 才出现这一组，没给逐字照旧；② 选了 → 请求带 `answers.wide`、清掉横轴 / 纵轴 / 分组；下拉显示所选那一项；
 * ③ 之后换回某一列横轴 → `answers.wide` 去掉（回到按列选）。取单例控件一律断言「恰好一个」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, type AiDataProposeResponse } from '@/lib/api'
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
const COLS = ['strain_1', 'stress_1', 'strain_2', 'stress_2']
const rolesOf = (wide: 'groups' | 'xy_pairs' | null = null, wideOptions: ('groups' | 'xy_pairs')[] = ['groups', 'xy_pairs']) => ({
  x: wide ? null : 'strain_1', y: 'stress_1', yAll: ['stress_1'], group: null, stack: wide === 'groups', yExtra: 0, wideOptions, wide, options: { x: COLS, y: COLS, group: [] },
})
const respRoles = (wide: 'groups' | 'xy_pairs' | null) => ({
  x: wide ? null : 'strain_1', y: ['stress_1', 'stress_2'], group: null, facet: null, unit: null, wide_options: ['groups', 'xy_pairs'], ...(wide ? { wide } : {}), options: { x: COLS, y: COLS, group: [] },
})
const seed = (over: Record<string, unknown> = {}) =>
  useDataFigureStore.setState({
    selected: { path: 'a.csv', sheet: null }, draftOpen: true, draftActive: true, phase: 'ready', session: 'S1', roles: rolesOf() as never,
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
const ok = (wide: 'groups' | 'xy_pairs' | null): AiDataProposeResponse =>
  ({
    kind: 'candidates', session: 'S2', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: [item('n0', 'points_mean')], roles: respRoles(wide),
  }) as unknown as AiDataProposeResponse

describe('横轴下拉里的「数据排布」', () => {
  it('后端给了可选的排布：下拉末尾多一组两项；没给就没有', async () => {
    seed()
    await mount(<DataPanel />)
    await openX()
    expect(labels()).toEqual(['不要横轴', ...COLS, '每列是一组', '每两列是一组 x / y'])
    expect(document.body.textContent).toContain('数据排布') // 组标题，不可选
  })

  it('没有可选的排布：选项与从前相同', async () => {
    seed({ roles: rolesOf(null, []) as never })
    await mount(<DataPanel />)
    await openX()
    expect(labels()).toEqual(['不要横轴', ...COLS])
  })

  it('选「每两列是一组 x / y」：请求带 answers.wide、不带横轴 / 纵轴 / 分组；回来下拉显示所选那一项', async () => {
    seed({ answers: { x: 'strain_1', y: 'stress_1', group: 'none', x_scale: 'linear' } })
    propose.mockResolvedValue(ok('xy_pairs'))
    await mount(<DataPanel />)
    await choose('每两列是一组 x / y')
    expect(propose).toHaveBeenCalledTimes(1)
    const a = propose.mock.calls[0]![0].answers as Record<string, unknown>
    expect(a.wide).toBe('xy_pairs')
    expect(['x', 'y', 'group', 'x_scale'].filter((k) => k in a)).toEqual([])
    expect(combo().textContent).toBe('每两列是一组 x / y')
  })

  it('之后换回某一列横轴：answers.wide 去掉、纵轴交回后端重挑', async () => {
    seed({ answers: { wide: 'xy_pairs' }, roles: rolesOf('xy_pairs') as never })
    propose.mockResolvedValue(ok(null))
    await mount(<DataPanel />)
    expect(combo().textContent).toBe('每两列是一组 x / y')
    await choose('strain_2')
    const a = propose.mock.calls[0]![0].answers as Record<string, unknown>
    expect(a).toMatchObject({ x: 'strain_2' })
    expect('wide' in a || 'y' in a).toBe(false)
  })
})

describe('依据行：读懂数据自动套用的排布', () => {
  it('自动套用的排布写明一句，点「改为按列绘制」去掉 answers.wide；用户自己选的不说', async () => {
    seed({ answers: { wide: 'xy_pairs' }, autoPicks: { wide: 'xy_pairs' }, roles: rolesOf('xy_pairs') as never })
    propose.mockResolvedValue(ok(null))
    await mount(<DataDraft />)
    expect(document.body.textContent).toContain('已按 AI 的判断，将每两列作为一组 x / y 绘制。')
    const btn = one<HTMLButtonElement>('[data-candidate-wide-revert]')
    expect(btn.textContent).toBe('改为按列绘制')
    await act(async () => btn.click())
    await flush()
    expect(propose).toHaveBeenCalledTimes(1)
    expect('wide' in ((propose.mock.calls[0]![0].answers ?? {}) as Record<string, unknown>)).toBe(false)
  })

  it('用户自己在下拉里选的排布：不出这一句，也没有改回按钮', async () => {
    seed({ answers: { wide: 'xy_pairs' }, autoPicks: {}, roles: rolesOf('xy_pairs') as never })
    await mount(<DataDraft />)
    expect(document.body.textContent).not.toContain('已按 AI 的判断')
    expect(qa('[data-candidate-wide-revert]')).toHaveLength(0)
  })
})
