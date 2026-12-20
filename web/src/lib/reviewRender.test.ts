import { beforeEach, describe, expect, it } from 'vitest'
import { literal } from '@/i18n'
import { buildExportRequest, originalAvailability } from '@/lib/exportRequest'
import { captureExportSources } from '@/lib/exportSources'
import { buildReviewRender } from '@/lib/reviewRender'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import { seedExactRender } from '@/test/renderFixtures'
import { type CanvasObject, type PanelObject } from '@/types/document'
import { oldProject } from '@/test/oldProject'

const panel: PanelObject = {
  id: 'p1', type: 'panel', fileId: 'runtime:show.py#fig', fileKind: 'runtime', nativeW: 80, nativeH: 60,
  overrides: [], x: 10, y: 5, w: 80, h: 60,
} as PanelObject

async function seed(objects: CanvasObject[]) {
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_rr')
  useDocumentStore.getState().commit(literal('准备'), (d) => {
    d.page = { w: 150, h: 100 }
    d.objects = objects
  })
}
const base = (documentId: string | null, doc: ReturnType<typeof useDocumentStore.getState>['doc']) =>
  ({ formats: ['png'], filename: 'review', ppi: 300, documentId, doc }) as const

describe('buildReviewRender：取自导出请求，不另拼', () => {
  beforeEach(() => useWorkspaceStore.setState({ mode: 'layout', activePanelId: null }))

  it('审阅和导出冻结重建后的 PDF，不能采用另一项目、已过期或停止的渲染', async () => {
    const p: PanelObject = { ...panel, fileId: 'photo.pdf', fileKind: 'pdf', script: 'plot.py', flipH: true }
    await seed([p])
    const { doc, documentId } = useDocumentStore.getState()
    const store = useRenderStore.getState()
    try {
      store.markStale([p.fileId])
      seedExactRender(p, { stem: 'photo', size_mm: [80, 60], elements: [] } as never)
      const frozen = captureExportSources(doc, p)
      const expected = { overrides: [{ gid: 'figure', prop: 'frame', value: 'savefig' }], flip_h: true }
      expect(buildReviewRender()?.canvas?.objects[0]).toMatchObject(expected)
      expect(frozen.panel?.overrides).toEqual(expected.overrides)
      expect(p.overrides).toEqual([])
      store.patch(renderKeyOf(p), { projectId: 'other' })
      expect(captureExportSources(doc, p).panel).toBe(p)
      store.patch(renderKeyOf(p), { projectId: undefined })
      useRenderStore.setState({ stopped: { [p.fileId]: true } })
      expect(captureExportSources(doc, p).doc).toBe(doc)
      store.markStale([p.fileId])
      expect(captureExportSources(doc, p).doc).toBe(doc)
      const { request } = buildExportRequest({ ...base(documentId, doc), ...frozen, scope: 'canvas' })
      expect(request.canvas?.objects[0]).toMatchObject(expected)
    } finally {
      store.clear()
    }
  })

  it('排版：canvas 段与导出给的那一段逐字相等', async () => {
    await seed([panel])
    const { doc, documentId } = useDocumentStore.getState()
    const want = buildExportRequest({ ...base(documentId, doc), scope: 'canvas' }).request.canvas
    expect(want?.objects.length).toBe(1)
    // 与导出给的那一段相比，只多了面板的 object_id（文档对象自己的 id）；导出里的 `id`（项目内路径）原样还在，由引擎不用
    const got = buildReviewRender()!.canvas!
    expect(got.objects).toEqual(want!.objects.map((o) => ({ ...o, object_id: 'p1' })))
    expect({ ...got, objects: [] }).toEqual({ ...want, objects: [] })
  })

  it('排版：隐藏的对象不进载荷，object_id 仍按下标对到各自的面板；不合法的 id 不带；含路径的名字不当 label', async () => {
    const p2 = { ...panel, id: 'p2', name: 'Fig 2' } as PanelObject
    const hidden = { ...panel, id: 'hid', hidden: true } as PanelObject
    const bad = { ...panel, id: 'a/b', name: 'x/y' } as PanelObject
    await seed([hidden, p2, bad])
    const objs = buildReviewRender()!.canvas!.objects as { object_id?: string; label?: string }[]
    expect(objs).toHaveLength(2)
    expect(objs[0]).toMatchObject({ object_id: 'p2', label: 'Fig 2' })
    expect(objs[1].object_id).toBeUndefined()
    expect(objs[1].label).toBeUndefined()
  })

  it('排版：画布标注也带 object_id（引擎据此生成可点选的元素），不带 label', async () => {
    const note = {
      id: 'note1', type: 'text', x: 5, y: 5, w: 20, h: 6, text: 'hi', sizePt: 8, bold: false, color: '#000', align: 'left',
      name: 'my note',
    } as unknown as CanvasObject
    await seed([panel, note])
    const objs = buildReviewRender()!.canvas!.objects as { type: string; object_id?: string; label?: string }[]
    expect(objs.map((o) => o.type)).toEqual(['panel', 'text'])
    expect(objs[1]).toMatchObject({ object_id: 'note1' })
    expect(objs[1].label).toBeUndefined()
  })

  it('单图编辑：original 段与导出给的那一段逐字相等', async () => {
    await seed([panel])
    useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
    const { doc, documentId } = useDocumentStore.getState()
    const av = originalAvailability(panel.fileId, { panel })
    expect(av.ok).toBe(true)
    const want = buildExportRequest({
      ...base(documentId, doc), scope: 'original', figureId: panel.fileId, panel, spec: av.spec,
    }).request.original
    expect(want?.figure_id).toBe(panel.fileId)
    expect(buildReviewRender()).toEqual({ original: want })
  })

  it('单图审阅预览也带上裁这张图的蒙版，坐标原点是裁剪旋转后的图框', async () => {
    const mask: CanvasObject = {
      id: 'mask', type: 'shape', shape: 'rect', groupId: 'clip', clipMask: true, hidden: true,
      x: 15, y: 10, w: 20, h: 15, color: '#000', strokePt: 1, stroke: false, fill: '#000',
    }
    await seed([{ ...panel, groupId: 'clip', rotation: 90, flipV: true, w: 30, h: 20, crop: { x: 0.25, y: 0, w: 0.5, h: 1 } }, mask])
    useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
    const input = buildReviewRender()!.original!
    expect(input).toMatchObject({ rotation: 90, flip_v: true, clip: [{ type: 'path', x_mm: 10, y_mm: 10, w_mm: 40, h_mm: 30 }] })
    expect(input.objects).toBeUndefined()
  })

  it('单图编辑但图不在画布上：取不出，回 null', async () => {
    await seed([])
    useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'gone' })
    expect(buildReviewRender()).toBeNull()
  })
})
