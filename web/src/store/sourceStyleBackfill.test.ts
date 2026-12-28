import { beforeEach, describe, expect, it, vi } from 'vitest'
import { chartSourceStyles } from '@/lib/chartApi'
import { useDocumentStore } from '@/store/documentStore'
import { BACKFILL_RETRY_MS, backfillSourceStyles } from '@/store/sourceStyleBackfill'
import { emptyProject, type PanelObject } from '@/types/document'

vi.mock('@/lib/chartApi', async (original) => ({
  ...(await original<typeof import('@/lib/chartApi')>()),
  chartSourceStyles: vi.fn(),
}))
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const SOURCE = [{ gid: 'a', prop: 'color', value: '#111111' }]
const panel = () => useDocumentStore.getState().doc.objects[0] as PanelObject
const old = (sha: string, over: Partial<PanelObject> = {}) => ({
  id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: 'iris.svg', fileKind: 'svg',
  nativeW: 100, nativeH: 75, overrides: SOURCE, chart: { model: {}, binding: {} },
  chartSource: { bytesSha256: sha }, originProject: { sha256: 'o', page: null }, ...over,
}) as unknown as PanelObject

async function open(p: PanelObject) {
  await useDocumentStore.getState().switchDocument(emptyProject(), `d_${Math.random()}`)
  useDocumentStore.getState().commit({ key: 'test' } as never, (d) => { d.objects.push(p) })
  backfillSourceStyles(panel())
  await Promise.resolve()
  await Promise.resolve()
}

describe('旧 Origin 面板补来源样式', () => {
  beforeEach(() => vi.mocked(chartSourceStyles).mockReset().mockResolvedValue(SOURCE))

  it('补上且不进历史；同一份排版重开不再请求、照样补上', async () => {
    await open(old('one'))
    expect(panel().sourceOverrides).toEqual(SOURCE)
    expect(useDocumentStore.getState().past).toHaveLength(1)
    await open(old('one'))
    expect(panel().sourceOverrides).toEqual(SOURCE)
    expect(chartSourceStyles).toHaveBeenCalledTimes(1)
  })

  it('补来源样式不是用户的编辑：保存状态、历史都不动', async () => {
    await open(old('derived', { originProject: undefined }))
    useDocumentStore.setState((s) => ({
      saveState: 'saved', past: [],
      doc: { ...s.doc, objects: [old('derived')] },
    }))
    const before = useDocumentStore.getState()
    const saveState = before.saveState
    backfillSourceStyles(panel())
    await Promise.resolve()
    await Promise.resolve()
    const after = useDocumentStore.getState()
    expect(panel().sourceOverrides).toEqual(SOURCE)
    expect(after.derivedSeq).toBe(before.derivedSeq + 1)
    expect(after.saveState).toBe(saveState)
    expect(after.past).toHaveLength(0)
  })

  it('拿不到就保持现状；非 Origin 面板不请求', async () => {
    vi.mocked(chartSourceStyles).mockResolvedValue(null)
    await open(old('two'))
    expect('sourceOverrides' in panel()).toBe(false)
    vi.mocked(chartSourceStyles).mockClear()
    await open(old('three', { originProject: undefined }))
    expect(chartSourceStyles).not.toHaveBeenCalled()
  })

  it('请求失败：间隔之内的文档变动不再发，过了间隔再问一次', async () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000_000)
    vi.mocked(chartSourceStyles).mockRejectedValueOnce(new Error('offline'))
    await open(old('six'))
    for (let i = 0; i < 3; i++) backfillSourceStyles(panel())
    expect(chartSourceStyles).toHaveBeenCalledTimes(1)
    expect('sourceOverrides' in panel()).toBe(false)
    now.mockReturnValue(1_000_000 + BACKFILL_RETRY_MS)
    backfillSourceStyles(panel())
    await Promise.resolve()
    expect(chartSourceStyles).toHaveBeenCalledTimes(2)
    expect(panel().sourceOverrides).toEqual(SOURCE)
    now.mockRestore()
  })

  it('回答晚到、面板已换了来源：不写', async () => {
    let answer!: (styles: typeof SOURCE) => void
    vi.mocked(chartSourceStyles).mockReturnValue(new Promise((r) => { answer = r }))
    await open(old('four'))
    useDocumentStore.getState().commit({ key: 'test' } as never, (d) => {
      (d.objects[0] as PanelObject).chartSource!.bytesSha256 = 'five'
    })
    answer(SOURCE)
    await Promise.resolve()
    await Promise.resolve()
    expect('sourceOverrides' in panel()).toBe(false)
  })
})
