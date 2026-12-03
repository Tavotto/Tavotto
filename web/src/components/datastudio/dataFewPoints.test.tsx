/**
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
import { KNOWN_NOTHING_REASONS } from '@/lib/dataFigure'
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

describe('只有一两行：先说明，「仍然绘图」才画', () => {
  const files = vi.mocked(aiDataFilesAll)
  const overview = vi.mocked(aiDataOverview)
  const propose = vi.mocked(aiDataFigurePropose)
  const items = [{ id: 'i1', title_code: 'scatter', why_code: 'scatter', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/1', thumbnail_status: 'pending' as const }]
  const drawn = { kind: 'candidates' as const, session: 'S2', items, dropped: [], few_points: { n: 2 }, render: 'lazy' as const, header_row: 1, roles: null, defaults: [], mixed_cells: [] }
  const few = (n: number) => ({ kind: 'nothing' as const, reasons: ['too_few_points'], params: { n }, dropped: [], render: 'lazy' as const, header_row: 1, roles: null, defaults: [], mixed_cells: [] })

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

  it('原因码在界面认得的闭集里', () => {
    expect(KNOWN_NOTHING_REASONS).toContain('too_few_points')
  })

  it('那句话里的 N 是后端给的行数；旁边有「仍然绘图」，没有别的按钮', async () => {
    propose.mockResolvedValueOnce(few(2))
    await open()
    const line = q('[data-studio-few-points]')!
    expect(line.textContent).toContain('该表只有 2 个数据点，不足以绘图。')
    const btn = q('[data-studio-draw-anyway]')!
    expect(btn.textContent).toBe('仍然绘图')
    expect(line.querySelectorAll('button')).toHaveLength(1)
    expect(propose).toHaveBeenCalledTimes(1)
    expect(propose.mock.calls[0]![0].answers).toBeUndefined()
  })

  it('点「仍然绘图」：带 few_points=draw、不起读懂数据重出候选；候选回来后说明与按钮都消失', async () => {
    propose.mockResolvedValueOnce(few(1)).mockResolvedValueOnce(drawn)
    await open()
    expect(q('[data-studio-few-points]')!.textContent).toContain('该表只有 1 个数据点')
    await click(q('[data-studio-draw-anyway]'))
    await flush()
    expect(propose).toHaveBeenCalledTimes(2)
    const body = propose.mock.calls[1]![0]
    expect(body.answers).toMatchObject({ few_points: 'draw' })
    expect(body.understand).toBe(false)
    expect(useDataFigureStore.getState().phase).toBe('ready')
    expect(q('[data-studio-few-points]')).toBeNull()
    expect(q('[data-studio-draw-anyway]')).toBeNull()
  })

  it('别的 nothing 原因：还是原来的一句话，没有按钮', async () => {
    propose.mockResolvedValueOnce({ ...few(0), reasons: ['no_numeric_column'], params: undefined })
    await open()
    expect(q('[data-studio-nothing]')!.textContent).toContain('这张表里没有数值列。')
    expect(q('[data-studio-draw-anyway]')).toBeNull()
  })

  it('英文界面：正式句子与「Draw anyway」', async () => {
    await i18n.changeLanguage('en-US')
    try {
      propose.mockResolvedValueOnce(few(2))
      await open()
      expect(q('[data-studio-few-points]')!.textContent).toContain('This table has too few data points to plot (2 found).')
      expect(q('[data-studio-draw-anyway]')!.textContent).toBe('Draw anyway')
    } finally {
      await i18n.changeLanguage('zh-CN')
    }
  })
})
