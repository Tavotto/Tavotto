/**
 * 数据页：点名的横轴没被采用（后端 `dropped[]` 的 `x_not_usable`）要让用户看见：有备选时接在备选下面「依据」那一行（`data-candidate-basis`）最后，
 * 没有备选（`nothing`）时接在「没有可画的」那句话后面（同一处文字，不加新块）。列名来自用户自己的表，只显示、不进日志。
 * 数据页：只有一两行的表（后端 `nothing` + `too_few_points`）——先说「该表只有 N 个数据点，不足以绘图。」，行内一个文字按钮「仍然绘图」；
 * 点它带 `answers.few_points = 'draw'`（且不起「读懂数据」）重出候选；候选回来后那句话与按钮不再出现。
 * 主语：界面上那句话里的 N 是后端 `params.n`（不是前端数的）；按钮只在 `too_few_points` 时有；别的 nothing 原因仍是原来的一句话、没有按钮。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { aiDataFigurePropose, aiDataFilesAll, aiDataOverview, type AiDataOverview } from '@/lib/api'
import { i18n } from '@/i18n'
import { setCurrentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useProjectStore } from '@/store/projectStore'
import { DataDrawer } from './DataDrawer'
import { DataDraft } from './DataDraft'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureCommit: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/store/liveSync', () => ({ refreshProjectNow: vi.fn(async () => {}) }))

let root: Root
let host: HTMLDivElement
async function mount(ui: React.ReactNode) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<TooltipProvider>{ui}</TooltipProvider>)
  })
}
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  document.body.innerHTML = ''
})
const q = <T extends Element = HTMLElement>(sel: string) => document.querySelector<T>(sel)
const qa = <T extends Element = HTMLElement>(sel: string) => [...document.querySelectorAll<T>(sel)]
const click = async (el: Element | null) => {
  expect(el).not.toBeNull()
  await act(async () => (el as HTMLElement).click())
}
const flush = async () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })

const ov = (): AiDataOverview => ({
  path: 'two.csv', sheet: null, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 2, columns: 2, layout: null,
  fields: [
    { name: 'dx', kind: 'numeric', numeric: 2, text: 0, empty: 0, nan: 0, id_like: false },
    { name: 'fx', kind: 'numeric', numeric: 2, text: 0, empty: 0, nan: 0, id_like: false },
  ],
  preview_rows: [{ line: 2, cells: ['0', '1'] }, { line: 3, cells: ['1', '2'] }],
  truncated: false, lead_lines: [], raw_lines: [],
})

describe('点名的横轴没被采用：依据那一行带一句说明', () => {
  const files = vi.mocked(aiDataFilesAll)
  const overview = vi.mocked(aiDataOverview)
  const propose = vi.mocked(aiDataFigurePropose)
  const items = [{ id: 'i1', title_code: 'points_mean', why_code: 'points_mean', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/1', thumbnail_status: 'pending' as const }]
  const note = (column: string, why: string) => ({ reason_code: 'x_not_usable', params: { column, why } })
  const cands = (dropped: unknown[]) => ({ kind: 'candidates' as const, session: 'S1', items, dropped, render: 'lazy' as const, header_row: 1, roles: null, defaults: [], mixed_cells: [] }) as never

  beforeEach(() => {
    for (const f of [files, overview, propose]) f.mockReset()
    setCurrentProjectId('pa')
    useDataFigureStore.getState().clear()
    useProjectStore.setState({ project: { open: true, name: 'proj', writable: true } })
    files.mockResolvedValue({ files: [{ path: 'two.csv', size: 1, table: { status: 'ok', code: null, delimiter: 'comma', header_row: 1, columns: 2, rows: 2 } }], truncated: false })
    overview.mockResolvedValue(ov())
  })
  const open = async () => {
    await act(async () => useDataFigureStore.getState().loadFiles())
    await mount(<><DataDrawer /><DataDraft /></>)
    await flush()
    await click(qa('[data-studio-file]')[0]!)
    await flush()
    await flush()
  }

  it('编号列：依据那一行里有这句话（没有别的依据数时这一行只有它）', async () => {
    propose.mockResolvedValueOnce(cands([note('atom_id', 'id_like')]))
    await open()
    expect(q('[data-candidate-basis]')!.textContent).toBe('指定的横轴「atom_id」未采用：编号列不能作为横轴。')
  })

  it('只有一个取值的列', async () => {
    propose.mockResolvedValueOnce(cands([note('timestep', 'single_valued')]))
    await open()
    expect(q('[data-candidate-basis]')!.textContent).toBe('指定的横轴「timestep」未采用：该列只有一个取值。')
  })

  it('没有说明时依据那一行照旧不出现', async () => {
    propose.mockResolvedValueOnce(cands([]))
    await open()
    expect(q('[data-candidate-basis]')).toBeNull()
  })

  it('没有备选（nothing）：接在「没有可画的」原因后面，仍是同一处文字', async () => {
    propose.mockResolvedValueOnce({ kind: 'nothing', reasons: ['no_numeric_column'], dropped: [note('atom_id', 'id_like')], render: 'lazy', header_row: 1, roles: null, defaults: [], mixed_cells: [] } as never)
    await open()
    const line = q('[data-studio-nothing]')!
    expect(line.textContent).toBe('这张表里没有数值列。指定的横轴「atom_id」未采用：编号列不能作为横轴。')
    expect(qa('[data-studio-nothing]')).toHaveLength(1)
  })

  it('英文界面：两句都是正式句子', async () => {
    await i18n.changeLanguage('en-US')
    try {
      propose.mockResolvedValueOnce(cands([note('timestep', 'single_valued')]))
      await open()
      expect(q('[data-candidate-basis]')!.textContent).toBe('The requested x axis "timestep" was not used: the column holds a single value.')
    } finally {
      await i18n.changeLanguage('zh-CN')
    }
  })
})
