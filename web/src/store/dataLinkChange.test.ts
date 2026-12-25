/**
 * 换 / 断开关联的数据文件夹（ADR 0178 修订 2026-12-10）：`@data/…` 下的同名文件已经是**另一份数据**，按路径记着的东西全部作废——
 * 最要紧的是表头行：旧文件夹里指过「表头在第 2 行」，套到新文件夹的同名文件上会把第一行数据当表头，且没有任何报错（Codex #2733 P1）。
 * 项目自己的数据（不在 `@data/` 下）一样不动。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, aiDataFigureCommit, aiDataFigureDigest, aiDataFigureDiscard, aiDataFigurePropose, aiDataFilesAll, aiDataLinkDelete, aiDataLinkSet, aiDataOverview, aiDataPrepareCancel, aiDataPrepareContinue, aiDataPrepareStart, type AiDataOverview, type DataLinkStatus } from '@/lib/api'
import { headerKey } from '@/lib/dataFigure'
import { resetCommitQueue, runExclusive } from '@/lib/dataCommitQueue'
import { setCurrentProjectId } from '@/lib/session'
import { useDataBatchStore } from './dataBatchStore'
import { configureDataFigureHost, useDataFigureStore } from './dataFigureStore'
import { useFigureOriginStore } from './figureOriginStore'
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
  aiDataPrepareContinue: vi.fn(),
  aiDataPrepareCancel: vi.fn(async () => ({})),
  aiDataFigureCommit: vi.fn(),
  aiDataFigureDigest: vi.fn(),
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

  it('工作表与其中一块指过的行号同样作废；项目里工作簿的不动', async () => {
    const mine = headerKey({ path: 'own.xlsx', sheet: 'A' })
    useDataFigureStore.setState({
      headerRows: {
        [headerKey({ path: '@data/b.xlsx', sheet: 'A' })]: 2,
        [headerKey({ path: '@data/b.xlsx', sheet: 'A', region: 'A1:B5' })]: 3,
        [mine]: 4,
      },
    })
    await st().linkFolder('/b')
    expect(st().headerRows).toEqual({ [mine]: 4 })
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

  /** 更换的请求已发出、后端还没回：返回「让它回来」 */
  const changing = async () => {
    let answer!: () => void
    setLink.mockImplementationOnce((p) => new Promise((r) => (answer = () => {
      files.mockResolvedValue(listing(at(p)))
      r(at(p))
    })))
    const done = st().linkFolder('/b')
    await flush()
    expect(st().linkChanging).toBe(true)
    return async () => {
      answer()
      await done
      await flush()
    }
  }

  it('更换途中点的批量：关联的那份轮到时不画、不留标记；项目自己的照画', async () => {
    vi.mocked(aiDataFigureCommit).mockRejectedValue(new ApiError('x', 400, { code: 'nope' }))
    const finish = await changing()
    useDataBatchStore.setState({ selection: [ref(LINKED), ref(OWN)] })
    const run = useDataBatchStore.getState().run()
    await finish()
    await run
    expect(propose.mock.calls.map((c) => (c[0] as { table?: string }).table)).toEqual([OWN])
    expect(Object.keys(useDataBatchStore.getState().rows)).toEqual([JSON.stringify([OWN, null])])
    expect(useDataBatchStore.getState().running).toBe(false)
  })

  it('更换途中点的「画这一张」：轮到时不提交，草稿收掉、不卡在「正在画」', async () => {
    await open(LINKED)
    const finish = await changing()
    const drawing = st().draw('c0')
    await finish()
    await drawing
    expect(aiDataFigureCommit).not.toHaveBeenCalled()
    expect(st().drawingId).toBeNull()
    expect(st().selected).toBeNull()
  })

  it.each(['回来之前', '回来之后'])('接着整理时后端说会话没了（更换%s）：不在同名的新文件上重新起', async (when) => {
    usePrepareStore.setState({ sessions: { [prepareKey(LINKED)]: sess(LINKED) } })
    let gone!: (e: unknown) => void
    vi.mocked(aiDataPrepareContinue).mockImplementationOnce(() => new Promise((_, no) => (gone = no)))
    const done = usePrepareStore.getState().submit(LINKED, 'again')
    const finish = await changing()
    const reject = () => gone(new ApiError('x', 404, { code: 'prepare_not_found' }))
    if (when === '回来之前') {
      reject()
      await flush()
      await finish()
    } else {
      await finish()
      usePrepareStore.setState({ sessions: { [prepareKey(LINKED)]: { ...sess(LINKED), sid: 'new' } } })
      reject()
    }
    expect(await done).toBe(false)
    expect(aiDataPrepareStart).not.toHaveBeenCalled()
    if (when === '回来之后') expect(usePrepareStore.getState().sessions[prepareKey(LINKED)]?.sid).toBe('new')
  })

  it('更换途中不为旧清单上的文件起整理；晚到的新会话取消掉', async () => {
    let late!: (v: never) => void
    vi.mocked(aiDataPrepareStart).mockImplementationOnce(() => new Promise((r) => (late = r)))
    const early = usePrepareStore.getState().submit(LINKED, '')
    const finish = await changing()
    expect(await usePrepareStore.getState().submit(LINKED, '')).toBe(false)
    expect(aiDataPrepareStart).toHaveBeenCalledTimes(1)
    await finish()
    late({ sid: 'orphan', state: 'running', round: 1 } as never)
    expect(await early).toBe(false)
    expect(vi.mocked(aiDataPrepareCancel).mock.calls.map((c) => c[0])).toEqual(['orphan'])
  })

  it('换之前发出的来历核对晚到：不写回；项目自己的照写', async () => {
    const late: Record<string, () => void> = {}
    vi.mocked(aiDataFigureDigest).mockImplementation((p) => new Promise((r) => (late[p] = () => r({ sha256: 'old' } as never))))
    const origin = useFigureOriginStore.getState()
    const all = [origin.checkData(LINKED), origin.checkData(OWN)]
    await st().linkFolder('/b')
    late[LINKED]!()
    late[OWN]!()
    await Promise.all(all)
    expect(useFigureOriginStore.getState().digests).toEqual({ [OWN]: 'old' })
  })
})
