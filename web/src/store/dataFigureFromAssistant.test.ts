/**
 * `openFromAssistant`（ADR 0236 第 3b 期）：助手面板「在数据页打开」。判据的主语是**发出去的出候选请求**：
 * 表是交来的那张、`answers` 里只有 `x` / `y` / `group`（用户在助手里说的话、由引擎按词选定的列）；确认题（`design` / `error` / `purpose`）
 * 塞进来也一个字都不发；同时打开左栏数据抽屉、开草稿标签。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { aiDataFigureCommit, aiDataFigureDiscard, aiDataFigurePropose, aiDataOverview, aiDataUnderstanding, type AiDataProposeResponse } from '@/lib/api'
import { resetCommitQueue } from '@/lib/dataCommitQueue'
import { setCurrentProjectId } from '@/lib/session'
import { configureDataFigureHost, useDataFigureStore } from './dataFigureStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(async () => ({ entries: [], truncated: false })),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureCommit: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataUnderstanding: vi.fn(),
}))
const propose = vi.mocked(aiDataFigurePropose)
const overview = vi.mocked(aiDataOverview)
const st = () => useDataFigureStore.getState()
const flush = () => new Promise((r) => setTimeout(r, 0))
const cands = { kind: 'candidates', session: 'S1', dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [], items: [],
  roles: { x: null, y: ['value_mV'], group: 'group', facet: null, unit: null, options: {} } } as unknown as AiDataProposeResponse

beforeEach(() => {
  resetCommitQueue()
  propose.mockReset()
  propose.mockResolvedValue(cands)
  overview.mockReset()
  overview.mockResolvedValue({ path: 'data/b.csv', sheet: null, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 3, columns: 2, layout: null, fields: [{ name: 'value_mV', kind: 'numeric', numeric: 3, text: 0, empty: 0, nan: 0, id_like: false }], preview_rows: [], truncated: false, lead_lines: [], raw_lines: [] } as never)
  vi.mocked(aiDataFigureDiscard).mockResolvedValue({ ok: true } as never)
  vi.mocked(aiDataUnderstanding).mockReset()
  setCurrentProjectId('pa')
  st().clear()
})

describe('openFromAssistant', () => {
  it('按交来的表出候选；answers 只有 x / y / group，确认题塞进来也不发；打开数据抽屉与草稿标签', async () => {
    const openDrawer = vi.fn()
    configureDataFigureHost({ openDrawer, openScript: async () => {}, projectWritable: () => true, activeCanvasId: () => null, notify: () => {}, dismissAddedNote: () => {} })
    st().openFromAssistant({ path: 'data/b.csv', sheet: null }, { y: 'value_mV', group: 'group', x: 'none', design: 'paired', error: 'sem', purpose: 'compare' })
    for (let i = 0; i < 4; i++) await flush()
    expect(openDrawer).toHaveBeenCalled()
    expect(st().draftOpen && st().draftActive).toBe(true)
    expect(st().selected).toEqual({ path: 'data/b.csv', sheet: null })
    expect(propose).toHaveBeenCalled()
    const body = propose.mock.calls.at(-1)![0]
    expect(body.table).toBe('data/b.csv')
    expect(body.answers).toEqual({ y: 'value_mV', group: 'group', x: 'none' })
  })
})

describe('previewFromAssistant：对话里的备选卡片（安静的草稿）', () => {
  const host = (over: Record<string, unknown> = {}) => {
    const h = { openDrawer: vi.fn(), openScript: vi.fn(async () => {}), projectWritable: () => true, activeCanvasId: () => null, notify: () => {}, dismissAddedNote: () => {}, ...over }
    configureDataFigureHost(h as never)
    return h
  }
  const settle = async () => {
    for (let i = 0; i < 6; i++) await flush()
  }
  const ref = { path: 'data/b.csv', sheet: null }

  it('不开抽屉、不翻临时标签；不起「读懂数据」；answers 只有 x / y / group', async () => {
    const h = host()
    expect(st().previewFromAssistant(ref, { y: 'value_mV', group: 'group', design: 'repeated', error: 'sem' }, 's1:1')).toBe(true)
    await settle()
    expect(h.openDrawer).not.toHaveBeenCalled()
    expect(st().draftOpen || st().draftActive).toBe(false)
    expect(st().chatKey).toBe('s1:1')
    const body = propose.mock.calls.at(-1)![0]
    expect(body.answers).toEqual({ y: 'value_mV', group: 'group' })
    expect(body.understand).toBe(false)
  })

  it('同一个 key 只出一次；数据页正在出图时什么都不做', async () => {
    host()
    st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')
    await settle()
    const n = propose.mock.calls.length
    expect(st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')).toBe(true)
    await settle()
    expect(propose.mock.calls.length).toBe(n)
    useDataFigureStore.setState({ drawingId: 'c1' })
    expect(st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:3')).toBe(false)
    expect(st().chatKey).toBe('s1:1')
  })

  it('出过的交接不重放：数据页选了别的文件之后（chatKey 已清），助手面板重挂再调一次同一个 key，眼前的草稿不被换回去', async () => {
    host()
    st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')
    await settle()
    const other = { path: 'data/c.csv', sheet: null }
    st().select(other)
    await settle()
    const n = propose.mock.calls.length
    expect(st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')).toBe(true)
    await settle()
    expect(st().selected).toEqual(other)
    expect(st().chatKey).toBeNull()
    expect(propose.mock.calls.length).toBe(n)
    // 换项目（clear）之后同名 key 是新的一次
    st().clear()
    st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')
    expect(st().chatKey).toBe('s1:1')
  })

  it('确认题经 setConfirm 重出：仍不起「读懂数据」，答案是点出来的那一个', async () => {
    host()
    st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')
    await settle()
    useDataFigureStore.setState({ phase: 'ready' })
    st().setConfirm('error', 'sem')
    await settle()
    const body = propose.mock.calls.at(-1)![0]
    expect(body.answers).toMatchObject({ y: 'value_mV', error: 'sem' })
    expect(body.understand).toBe(false)
  })

  it('没新建成：结局留在对话卡片里，不把画布换成草稿页', async () => {
    host()
    st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')
    await settle()
    useDataFigureStore.setState({ phase: 'ready', session: 'S1', candidates: [{ id: 'c1' }] as never, thumbs: { c1: 'ready' } })
    vi.mocked(aiDataFigureCommit).mockResolvedValue({ script: null, stem: null } as never)
    await st().draw('c1')
    await settle()
    expect(st().problem).not.toBeNull()
    expect(st().draftOpen || st().draftActive).toBe(false)
  })

  it('「在数据页调整」翻到数据页（状态不动）；之后按数据页的规矩，选别的文件就不再属于这次交接', async () => {
    const h = host()
    st().previewFromAssistant(ref, { y: 'value_mV' }, 's1:1')
    await settle()
    const calls = propose.mock.calls.length
    st().showChatDraft()
    expect(h.openDrawer).toHaveBeenCalled()
    expect(st().draftOpen && st().draftActive).toBe(true)
    expect(st().chatKey).toBe('s1:1')
    expect(propose.mock.calls.length).toBe(calls)
    st().select({ path: 'data/c.csv', sheet: null })
    expect(st().chatKey).toBeNull()
  })
})
