import { beforeEach, describe, expect, it, vi } from 'vitest'
import { chartSourceStyles } from '@/lib/chartApi'
import { useDocumentStore } from '@/store/documentStore'
import { backfillSourceStyles } from '@/store/sourceStyleBackfill'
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

  it('拿不到就保持现状；非 Origin 面板不请求', async () => {
    vi.mocked(chartSourceStyles).mockResolvedValue(null)
    await open(old('two'))
    expect('sourceOverrides' in panel()).toBe(false)
    vi.mocked(chartSourceStyles).mockClear()
    await open(old('three', { originProject: undefined }))
    expect(chartSourceStyles).not.toHaveBeenCalled()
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
