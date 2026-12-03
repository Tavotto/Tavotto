/**
 * 分组水平很多时按子集画的 store 侧（ADR 0178 修订 2026-12-03）：`answers.group_keep` 只在分组列就是响应说的那一列时才带、
 * 换分组列清掉、切文件再回来还在、失败回到上一次成功的选择、合画不带。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, aiDataFilesAll, aiDataFigureDiscard, aiDataFigurePropose, aiDataOverview, aiDataUnderstanding, type AiDataGroupLevels, type AiDataOverview, type AiDataProposeResponse } from '@/lib/api'
import { resetCommitQueue } from '@/lib/dataCommitQueue'
import { setCurrentProjectId } from '@/lib/session'
import { configureDataFigureHost, setKeepClock, useDataFigureStore } from './dataFigureStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureCommit: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataUnderstanding: vi.fn(),
}))
const files = vi.mocked(aiDataFilesAll)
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
const entry = (path: string, size: number) => ({ path, size, table: { status: 'ok' as const, code: null, delimiter: 'comma', header_row: 1, columns: 2, rows: 3 } })
const NAMES = Array.from({ length: 17 }, (_, i) => `S${i}`)
const levels = (keep: string[], column = 'species', mode: 'default' | 'chosen' = 'default'): AiDataGroupLevels => ({
  column, status: 'subset', mode, total: 17, shown: keep.length, max_shown: 8, truncated: false, keep,
  levels: NAMES.map((n, i) => ({ name: n, rows: 100, peak: 100 - i * 5, selectable: true })),
  basis: { code: mode === 'chosen' ? 'group_subset_chosen' : 'group_subset_peak', params: { total: 17, shown: keep.length } },
})
const item = (id: string, keep?: string[]) => ({
  id, title_code: 'line_points', why_code: 'line_points', recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const,
  values: { group: 'species', ...(keep ? { group_keep: keep } : {}) },
})
const resp = (session: string, gl: AiDataGroupLevels | null, group: string | null = 'species'): AiDataProposeResponse =>
  ({
    kind: 'candidates', session, dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: [item(`${session}-0`, gl?.status === 'subset' ? gl.keep : undefined)],
    roles: { x: 'step', y: ['v'], group, facet: null, unit: null, options: { x: ['step'], y: ['v'], group: ['species', 'other'] } },
    ...(gl ? { group_levels: gl } : {}),
  }) as AiDataProposeResponse
const D8 = NAMES.slice(0, 8)
const bodyOf = (n: number) => propose.mock.calls[n]![0]

beforeEach(() => {
  resetCommitQueue()
  for (const f of [files, overview, propose, discard, understanding]) f.mockReset()
  // 草稿完整（缩略图都到了、文件大小已知）才会留下：清单里要有这两个文件
  files.mockResolvedValue({ files: [entry('a.csv', 10), entry('b.csv', 20)], truncated: false } as never)
  discard.mockResolvedValue({ ok: true })
  overview.mockResolvedValue(ov())
  setCurrentProjectId('pa')
  setKeepClock(() => 1_000_000)
  useDataFigureStore.getState().clear()
  configureDataFigureHost({ openDrawer: () => {}, openScript: async () => {}, projectWritable: () => true, activeCanvasId: () => null, notify: () => {}, dismissAddedNote: () => {} })
})
afterEach(() => {
  useDataFigureStore.getState().clear()
  setKeepClock(() => Date.now())
})

/** 先出一次（用户在右栏选了分组 species）：此后 groupLevels 是 subset */
const startGrouped = async () => {
  propose.mockResolvedValueOnce(resp('S0', null, null)).mockResolvedValueOnce(resp('S1', levels(D8)))
  await st().loadFiles()
  st().select(ref('a.csv'))
  await flush()
  await flush()
  st().setRole('group', 'species')
  await flush()
}

describe('answers.group_keep', () => {
  it('响应的 group_levels 落进 groupLevels；第一次请求没有 group_keep', async () => {
    await startGrouped()
    expect(st().groupLevels?.status).toBe('subset')
    expect(bodyOf(0).answers).toBeUndefined()
    expect(bodyOf(1).answers).toEqual({ group: 'species' })
  })

  it('setGroupKeep：带 group_keep 重新出候选（id 全换），响应变成 chosen', async () => {
    await startGrouped()
    const pick = ['S3', 'S9', 'S12']
    propose.mockResolvedValueOnce(resp('S2', levels(pick, 'species', 'chosen')))
    st().setGroupKeep(pick)
    await flush()
    expect(bodyOf(2).answers).toEqual({ group: 'species', group_keep: pick })
    expect(st().groupLevels).toMatchObject({ mode: 'chosen', shown: 3 })
    expect(st().answers.group_keep).toEqual(pick)
  })

  it('恢复默认：去掉 group_keep 重新出', async () => {
    await startGrouped()
    propose.mockResolvedValueOnce(resp('S2', levels(['S3'], 'species', 'chosen'))).mockResolvedValueOnce(resp('S3', levels(D8)))
    st().setGroupKeep(['S3'])
    await flush()
    st().setGroupKeep(null)
    await flush()
    expect(bodyOf(3).answers).toEqual({ group: 'species' })
    expect(st().groupLevels).toMatchObject({ mode: 'default' })
  })

  it('换分组列：清掉 group_keep，请求里不带', async () => {
    await startGrouped()
    propose.mockResolvedValueOnce(resp('S2', levels(['S3'], 'species', 'chosen'))).mockResolvedValueOnce(resp('S3', null, 'other'))
    st().setGroupKeep(['S3'])
    await flush()
    st().setRole('group', 'other')
    await flush()
    expect(bodyOf(3).answers).toEqual({ group: 'other' })
    expect('group_keep' in st().answers).toBe(false)
    expect(st().groupLevels).toBeNull()
  })

  it('分组列已不是 group_levels 说的那一列（比如建议直接把 group 改了）：请求里不带 group_keep，后端不会回 400', async () => {
    await startGrouped()
    propose.mockResolvedValueOnce(resp('S2', levels(['S3'], 'species', 'chosen'))).mockResolvedValueOnce(resp('S3', null, 'other'))
    st().setGroupKeep(['S3'])
    await flush()
    // 不经 setRole 把 group 在 answers 里换掉，再随便出一次（这里用「非数字格」那条路）
    useDataFigureStore.setState({ answers: { ...st().answers, group: 'other' }, mixed: { columns: [{ column: 'v', nonNumeric: 1, mode: 'skip' }], mode: 'skip' } })
    st().setMixedMode('extract')
    await flush()
    const last = propose.mock.calls.at(-1)![0].answers!
    expect(last.group).toBe('other')
    expect('group_keep' in last).toBe(false)
  })

  it('分组列是后端建议的（answers 里没有 group、响应 roles.group 有）：改选水平的请求把同一分组列钉进 answers，不丢 group_keep', async () => {
    // 与 applyPrepared 之后的状态相同：answers 被清空，分组列只在响应里
    propose.mockResolvedValueOnce(resp('S0', levels(D8)))
    await st().loadFiles()
    st().select(ref('a.csv'))
    await flush()
    await flush()
    expect(st().answers.group).toBeUndefined()
    expect(st().groupLevels?.status).toBe('subset')
    const pick = ['S3', 'S9']
    propose.mockResolvedValueOnce(resp('S1', levels(pick, 'species', 'chosen')))
    st().setGroupKeep(pick)
    await flush()
    expect(bodyOf(1).answers).toEqual({ group: 'species', group_keep: pick })
    expect(st().groupLevels).toMatchObject({ mode: 'chosen', shown: 2 })
    // 钉进去的分组仍算自动套用：不当成用户动过下拉
    expect(st().autoPicks.group).toBe('species')
  })

  it('切到别的文件再回来：所选的水平还在', async () => {
    await startGrouped()
    propose.mockResolvedValueOnce(resp('S2', levels(['S3', 'S9'], 'species', 'chosen')))
    st().setGroupKeep(['S3', 'S9'])
    await flush()
    st().candidates.forEach((c) => st().thumbSettled(st().session!, c.id, true))
    propose.mockResolvedValueOnce(resp('B1', null, null))
    st().select(ref('b.csv'))
    await flush()
    await flush()
    expect(st().answers.group_keep).toBeUndefined()
    expect(st().groupLevels).toBeNull()
    propose.mockClear()
    st().select(ref('a.csv'))
    await flush()
    await flush()
    expect(st().answers.group_keep).toEqual(['S3', 'S9'])
    expect(st().groupLevels).toMatchObject({ mode: 'chosen', keep: ['S3', 'S9'] })
    expect(propose).not.toHaveBeenCalled() // 放回去的，不重新出候选
  })

  it('改选失败：回到上一次成功的选择，「再试一次」不会反复撞同一个选择', async () => {
    await startGrouped()
    propose.mockRejectedValueOnce(new ApiError('bad', 400, { code: 'propose_input_invalid' }))
    st().setGroupKeep(['S3'])
    await flush()
    expect(st().phase).toBe('failed')
    expect('group_keep' in st().answers).toBe(false)
    expect(st().groupLevels).toMatchObject({ mode: 'default' }) // 仍是上一次成功的响应
    propose.mockResolvedValueOnce(resp('S5', levels(D8)))
    await st().retry()
    await flush()
    expect(propose.mock.calls.at(-1)![0].answers).toEqual({ group: 'species' })
  })

  it('改选失败时上一次是用户选的：回到那一次', async () => {
    await startGrouped()
    propose.mockResolvedValueOnce(resp('S2', levels(['S3', 'S9'], 'species', 'chosen')))
    st().setGroupKeep(['S3', 'S9'])
    await flush()
    propose.mockRejectedValueOnce(new ApiError('x', 500, {}))
    st().setGroupKeep(['S4'])
    await flush()
    expect(st().answers.group_keep).toEqual(['S3', 'S9'])
  })

  it('没有子集（没有 group_levels / 被拒）时 setGroupKeep 什么都不发', async () => {
    propose.mockResolvedValueOnce(resp('S0', null, null))
    st().select(ref('a.csv'))
    await flush()
    await flush()
    st().setGroupKeep(['S3'])
    expect(propose).toHaveBeenCalledTimes(1)
  })
})
