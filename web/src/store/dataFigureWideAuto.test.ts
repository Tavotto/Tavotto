/**
 * 「读懂数据」判的数据排布自动套用（维护者 2026-12-13 裁决，ADR 0178 修订）：后端两边都同意才在建议里给 `answers.wide`；
 * 前端与别的建议一样，用户没动过列角色 / 排布就直接套用（请求带 `answers.wide`、记进 `autoPicks`）；依据行「改为按列绘制」去掉它，
 * 同一份建议不再自动套第二次；用户自己动过就只留给胶囊。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  aiDataFigureDiscard,
  aiDataFigurePropose,
  aiDataOverview,
  aiDataUnderstanding,
  type AiDataOverview,
  type AiDataProposeResponse,
} from '@/lib/api'
import { resetCommitQueue } from '@/lib/dataCommitQueue'
import { setCurrentProjectId } from '@/lib/session'
import { configureDataFigureHost, useDataFigureStore } from './dataFigureStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureCommit: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataUnderstanding: vi.fn(),
}))
const overview = vi.mocked(aiDataOverview)
const propose = vi.mocked(aiDataFigurePropose)
const discard = vi.mocked(aiDataFigureDiscard)
const understanding = vi.mocked(aiDataUnderstanding)
const st = () => useDataFigureStore.getState()
const ref = (path: string) => ({ path, sheet: null })
const flush = () => new Promise((r) => setTimeout(r, 0))
const ov = (): AiDataOverview => ({
  path: 'a.csv', sheet: null, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 3, columns: 2, layout: null,
  fields: [{ name: 'x', kind: 'numeric', numeric: 3, text: 0, empty: 0, nan: 0, id_like: false }],
  preview_rows: [{ line: 2, cells: ['1'] }], truncated: false, lead_lines: [], raw_lines: [],
})
const item = (id: string, code: string, extra: Record<string, unknown> = {}) => ({
  id, title_code: code, why_code: code, recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const, ...extra,
})
const cands = (session: string, codes = ['line_band', 'scatter'], extra: Record<string, unknown> = {}): AiDataProposeResponse =>
  ({
    kind: 'candidates', session, dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: codes.map((c, i) => item(`${session}-${i}`, c, c === 'line_band' ? { error: 'sd' } : {})),
    roles: { x: 'x', y: ['y'], group: null, facet: null, unit: null, wide_options: ['groups', 'xy_pairs'], options: { x: ['x', 'z'], y: ['y', 'z'], group: [] } },
    ...extra,
  }) as AiDataProposeResponse

const bodyOf = (n: number) => propose.mock.calls[n]![0]
const run = async () => {
  st().select(ref('a.csv'))
  await flush()
  await flush()
}

beforeEach(() => {
  resetCommitQueue()
  for (const f of [overview, propose, discard, understanding]) f.mockReset()
  discard.mockResolvedValue({ ok: true })
  overview.mockResolvedValue(ov())
  setCurrentProjectId('pa')
  useDataFigureStore.getState().clear()
  configureDataFigureHost({ openDrawer: () => {}, openScript: async () => {}, projectWritable: () => true, activeCanvasId: () => null, notify: () => {}, dismissAddedNote: () => {} })
})
afterEach(() => {
  useDataFigureStore.getState().clear()
  vi.useRealTimers()
})

const wideRoles = (wide: 'groups' | 'xy_pairs' | null) => ({
  roles: { x: wide ? null : 'x', y: ['y'], group: null, facet: null, unit: null, wide_options: ['groups', 'xy_pairs'], ...(wide ? { wide } : {}), options: { x: ['x', 'z'], y: ['y', 'z'], group: [] } },
})
const suggests = (wide: 'groups' | 'xy_pairs') => ({ understanding: { id: 'U1', state: 'ready', answers: { wide }, header_rows: {} } })

describe('数据排布：读懂数据判出来就自动套用', () => {
  it('没动过列角色：直接套用，请求带 answers.wide；依据行可改回，改回后同一份建议不再套', async () => {
    propose
      .mockResolvedValueOnce(cands('S1', undefined, suggests('xy_pairs')))
      .mockResolvedValueOnce(cands('S2', undefined, wideRoles('xy_pairs')))
      .mockResolvedValueOnce(cands('S3', undefined, { ...wideRoles(null), ...suggests('xy_pairs') }))
    await run()
    await flush()
    expect(propose).toHaveBeenCalledTimes(2)
    expect(bodyOf(1).answers).toMatchObject({ wide: 'xy_pairs' })
    expect(st().autoPicks).toMatchObject({ wide: 'xy_pairs' })
    st().revertWide()
    await flush()
    await flush()
    expect(propose).toHaveBeenCalledTimes(3)
    expect('wide' in (bodyOf(2).answers ?? {})).toBe(false)
    expect(propose).toHaveBeenCalledTimes(3) // 同一份建议又回来了：不再自动套
    expect(st().suggestion).toBeNull()
  })

  it('用户自己选过横轴：不自动套用，只留给胶囊', async () => {
    propose
      .mockResolvedValueOnce(cands('S1'))
      .mockResolvedValueOnce(cands('S2', undefined, suggests('groups')))
    await run()
    st().setRole('x', 'z')
    await flush()
    await flush()
    expect(propose).toHaveBeenCalledTimes(2)
    expect(st().suggestion?.wide).toBe('groups')
  })
})
