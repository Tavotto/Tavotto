import { beforeEach, describe, expect, it, vi } from 'vitest'
import { chartSourceStyles } from '@/lib/chartApi'
import { materializeRelink } from '@/lib/clipboard'
import { sourceOverridesOf } from '@/lib/overrideCounts'
import { replacePanelAsset, resetOverrides } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { BACKFILL_RETRY_MS, backfillSourceStyles } from '@/store/sourceStyleBackfill'
import type { PanelInfo } from '@/lib/api'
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
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
    expect(useDocumentStore.getState().past).toHaveLength(1)
    await open(old('one'))
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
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
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
    expect(after.derivedSeq).toBe(before.derivedSeq + 1)
    expect(after.saveState).toBe(saveState)
    expect(after.past).toHaveLength(0)
  })

  it('拿不到就保持现状；非 Origin 面板不请求', async () => {
    vi.mocked(chartSourceStyles).mockResolvedValue(null)
    await open(old('two'))
    expect('sourceStyles' in panel()).toBe(false)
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
    expect('sourceStyles' in panel()).toBe(false)
    now.mockReturnValue(1_000_000 + BACKFILL_RETRY_MS)
    backfillSourceStyles(panel())
    await Promise.resolve()
    expect(chartSourceStyles).toHaveBeenCalledTimes(2)
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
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
    expect('sourceStyles' in panel()).toBe(false)
  })

  const other = {
    id: 'other.svg', name: 'other', kind: 'svg', native_w_mm: 50, native_h_mm: 40, mtime: 1, script: null,
  } as unknown as PanelInfo
  const step = async (run: () => void) => {
    run()
    backfillSourceStyles(panel())
    await Promise.resolve()
    await Promise.resolve()
  }
  const { undo, redo } = useDocumentStore.getState()

  it('替换素材 → 撤销 → 补来源样式 → 重做：旧图的样式不算新图的，「恢复整张图」写不进去；再撤销仍在', async () => {
    await open(old('replaced', { originProject: undefined, overrides: [] }))
    expect(await replacePanelAsset('p1', other)).toBe(true)
    await step(undo)
    // 此刻才认出是 Origin 面板：补写发生在撤销之后，重做的那一步历史里没有它
    useDocumentStore.setState((s) => ({
      doc: { ...s.doc, objects: [{ ...panel(), originProject: { sha256: 'o', page: null } }] },
    }))
    await step(() => {})
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
    redo()
    expect(panel().fileId).toBe('other.svg')
    expect(sourceOverridesOf(panel())).toBeUndefined()
    resetOverrides('p1')
    expect(panel().overrides).not.toContainEqual(SOURCE[0])
    undo()
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
  })

  it('旧版换过素材、字段原样留着：不认；换回同一张图照样认', async () => {
    await open(old('legacy'))
    const kept = panel()
    const swap = (over: Partial<PanelObject>) => sourceOverridesOf({ ...kept, ...over })
    expect(swap({ fileId: 'other.svg' })).toBeUndefined()
    expect(swap({ chart: { model: { scene_digest: 'x' }, binding: {} } as never })).toBeUndefined()
    expect(swap({ id: 'p2', name: '改名' })).toEqual(SOURCE)
  })

  it('「重新找到这张图」是同一张图换了地址：来源样式跟过去，撤销也回得来', async () => {
    await open(old('moved'))
    useAssetStore.setState({ byId: { 'other.svg': other } })
    materializeRelink([{ fileId: 'iris.svg', name: 'iris', count: 1, relinkTo: 'other.svg' }], { keepEdits: true })
    expect(panel().fileId).toBe('other.svg')
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
    undo()
    expect(sourceOverridesOf(panel())).toEqual(SOURCE)
  })
})
