/**
 * 换 / 断开关联的数据文件夹（ADR 0178 修订 2026-12-10）：`@data/…` 下的同名文件已经是**另一份数据**，按路径记着的东西全部作废——
 * 最要紧的是表头行：旧文件夹里指过「表头在第 2 行」，套到新文件夹的同名文件上会把第一行数据当表头，且没有任何报错（Codex #2733 P1）。
 * 项目自己的数据（不在 `@data/` 下）一样不动。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { aiDataFigureDiscard, aiDataFigurePropose, aiDataFilesAll, aiDataLinkDelete, aiDataLinkSet, aiDataOverview, aiDataPrepareStart, type AiDataOverview, type DataLinkStatus } from '@/lib/api'
import { resetCommitQueue, runExclusive } from '@/lib/dataCommitQueue'
import { setCurrentProjectId } from '@/lib/session'
import { useDataBatchStore } from './dataBatchStore'
import { configureDataFigureHost, useDataFigureStore } from './dataFigureStore'
import { prepareKey, usePrepareStore, type PrepareSess } from './dataPrepareStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  aiDataFilesAll: vi.fn(),
  aiDataOverview: vi.fn(),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
  aiDataLinkSet: vi.fn(),
  aiDataLinkDelete: vi.fn(),
  aiDataPrepareStart: vi.fn(),
}))
const files = vi.mocked(aiDataFilesAll)
const overview = vi.mocked(aiDataOverview)
const propose = vi.mocked(aiDataFigurePropose)
const setLink = vi.mocked(aiDataLinkSet)
const st = () => useDataFigureStore.getState()
const flush = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0))
}
const LINKED = '@data/results.csv'
const OWN = 'mine.csv'
const ref = (path: string) => ({ path, sheet: null })
const at = (path: string): DataLinkStatus => ({ linked: true, valid: true, name: path.split('/').pop()!, path })
const entry = (path: string) => ({ path, size: 1, table: { status: 'ok' as const, code: null, delimiter: 'comma' as const, header_row: 1, columns: 2, rows: 3 } })
const listing = (link: DataLinkStatus) => ({ files: [entry(LINKED), entry(OWN)], truncated: false, link })
const ov = (path: string): AiDataOverview =>
  ({ path, sheet: null, status: 'ok', code: null, delimiter: 'comma', header_row: 1, rows: 3, columns: 2, layout: null, fields: [{ name: 'x', kind: 'numeric', numeric: 3, text: 0, empty: 0, nan: 0, id_like: false }], preview_rows: [{ line: 2, cells: ['1'] }], truncated: false, lead_lines: [], raw_lines: [] }) as AiDataOverview
let n = 0
const cands = () =>
  ({
    kind: 'candidates', session: `S${++n}`, dropped: [], render: 'lazy', header_row: 1, defaults: [], mixed_cells: [],
    items: [{ id: 'c0', title_code: 'line_band', why_code: 'line_band', recommended: false, unplotted: { count: 0, code: null }, thumbnail_url: '/t', thumbnail_status: 'pending' }],
    roles: { x: 'x', y: ['y'], group: null, facet: null, unit: null, options: { x: ['x'], y: ['y'], group: [] } },
  }) as never
const open = async (path: string) => {
  st().select(ref(path))
  await flush()
  st().candidates.forEach((c) => st().thumbSettled(st().session!, c.id, true))
}
const headerSent = () => (propose.mock.calls.at(-1)![0] as { header_rows?: Record<string, number> }).header_rows?.[LINKED]
const sess = (path: string): PrepareSess => ({ sid: `sid-${path}`, path, pj: 'pa', state: 'ready', items: [], rev: 0, serverRev: 0 }) as unknown as PrepareSess

beforeEach(async () => {
  resetCommitQueue()
  vi.clearAllMocks()
  setCurrentProjectId('pa')
  st().clear()
  usePrepareStore.getState().clear()
  useDataBatchStore.getState().clear()
  configureDataFigureHost({ openDrawer: () => {}, openScript: async () => {}, projectWritable: () => true, activeCanvasId: () => null, notify: () => {}, dismissAddedNote: () => {} })
  files.mockResolvedValue(listing(at('/a')))
  overview.mockImplementation(async (b) => ov(b.path))
  propose.mockImplementation(async () => cands())
  setLink.mockImplementation(async (p) => {
    files.mockResolvedValue(listing(at(p)))
    return at(p)
  })
  await st().loadFiles()
})

describe('换关联文件夹', () => {
  it('旧文件夹里指过的表头行不套到新文件夹的同名文件上：读表与出候选都不再带', async () => {
    await open(LINKED)
    st().setHeaderRow(LINKED, null, 2)
    await flush()
    expect(headerSent()).toBe(2) // 前提：换之前确实带着
    await st().linkFolder('/b')
    overview.mockClear()
    propose.mockClear()
    await open(LINKED)
    expect(overview.mock.calls.map((c) => c[0].headerRow)).toEqual([null])
    expect(propose).toHaveBeenCalledTimes(1)
    expect(headerSent()).toBeUndefined()
  })

  it('留存的旧草稿不还原：同名文件重新读表、重新出候选，旧的后端会话放弃', async () => {
    await open(LINKED)
    const old = st().session
    await open(OWN) // 切走：旧的留存
    await st().linkFolder('/b')
    expect(vi.mocked(aiDataFigureDiscard).mock.calls.map((c) => c[0])).toContain(old)
    propose.mockClear()
    await open(LINKED)
    expect(propose).toHaveBeenCalledTimes(1)
    expect(st().session).not.toBe(old)
  })

  it('换之前发出的读表晚到：丢掉，不当成新文件的内容', async () => {
    let late!: (v: AiDataOverview) => void
    overview.mockImplementationOnce(() => new Promise((r) => (late = r)))
    st().select(ref(LINKED))
    await flush()
    await st().linkFolder('/b')
    late(ov(LINKED))
    await flush()
    expect(Object.keys(st().overviews).filter((k) => k.includes('@data/'))).toEqual([])
  })

  it('项目自己的数据不动：选中、表头行、草稿都在', async () => {
    await open(OWN)
    st().setHeaderRow(OWN, null, 2)
    await flush()
    const s = st().session
    await st().linkFolder('/b')
    expect(st().selected).toEqual(ref(OWN))
    expect(st().headerRows).toEqual({ [OWN]: 2 })
    expect(st().session).toBe(s)
  })

  it('别的标签页换的（从清单里才知道）同样作废；文件夹没变的重读不作废', async () => {
    await open(LINKED)
    st().setHeaderRow(LINKED, null, 2)
    await flush()
    await st().loadFiles()
    expect(st().headerRows).toEqual({ [LINKED]: 2 })
    files.mockResolvedValue(listing(at('/b')))
    await st().loadFiles()
    expect(st().headerRows).toEqual({})
    expect(st().selected).toBeNull()
  })

  it('断开也作废；换失败（被拒）什么都不动', async () => {
    await open(LINKED)
    st().setHeaderRow(LINKED, null, 2)
    await flush()
    setLink.mockRejectedValueOnce(new Error('no'))
    await expect(st().linkFolder('/bad')).rejects.toThrow('no')
    expect(st().headerRows).toEqual({ [LINKED]: 2 })
    const none = { linked: false, valid: false, name: null, path: null }
    vi.mocked(aiDataLinkDelete).mockResolvedValue(none)
    files.mockResolvedValue(listing(none))
    await st().unlinkFolder()
    expect(st().headerRows).toEqual({})
  })

  it('整理会话与多选：`@data/` 的作废、项目自己的留着', async () => {
    usePrepareStore.setState({ sessions: { [prepareKey(LINKED)]: sess(LINKED), [prepareKey(OWN)]: sess(OWN) } })
    useDataBatchStore.setState({ selection: [ref(LINKED), ref(OWN)] })
    await st().linkFolder('/b')
    expect(Object.keys(usePrepareStore.getState().sessions)).toEqual([prepareKey(OWN)])
    expect(useDataBatchStore.getState().selection).toEqual([ref(OWN)])
  })

  it('换之前发出的「开始整理」晚到：不登记到同名的新文件上', async () => {
    let late!: (v: never) => void
    vi.mocked(aiDataPrepareStart).mockImplementationOnce(() => new Promise((r) => (late = r)))
    const done = usePrepareStore.getState().submit(LINKED, '')
    await st().linkFolder('/b')
    late({ sid: 'old', state: 'running', round: 1 } as never)
    expect(await done).toBe(false)
    expect(usePrepareStore.getState().sessions).toEqual({})
  })

  it('正在画的那一张先画完再换', async () => {
    let finish!: () => void
    void runExclusive(() => new Promise<void>((r) => (finish = r)))
    const p = st().linkFolder('/b')
    await flush()
    expect(setLink).not.toHaveBeenCalled()
    finish()
    await p
    expect(setLink).toHaveBeenCalledTimes(1)
  })
})
