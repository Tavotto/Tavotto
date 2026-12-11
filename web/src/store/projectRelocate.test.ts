/**
 * 项目文件夹被改名 / 挪走之后「重新选择文件夹」（B4）：选好新位置后，当前内存里这一份接到新项目里继续。
 * 打开项目本身（`projectStore.open`）是别处的事，这里只量接续：内容不丢、归属转给新项目、提示熄灭、写进项目。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { setCurrentProjectId } from '@/lib/session'
import type { CanvasData, PanelObject } from '@/types/document'
import { canvasToDoc } from '@/types/document'
import { useDocumentStore, markProjectFolderMissing } from './documentStore'
import { useProjectStore } from './projectStore'
import { useUiStore } from './uiStore'
import { relocateProjectTo, useRelocateStore } from './projectRelocate'

globalThis.fetch = (async () => new Response('{}', { status: 404 })) as typeof fetch

const panel = (): PanelObject => ({
  id: 'o1', type: 'panel', fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 80, nativeH: 60,
  overrides: [], x: 10, y: 20, w: 40, h: 30, script: null,
})

function seed(): void {
  const canvas: CanvasData = { id: 'c1', name: 'Fig 1', page: { w: 150, h: 100 }, objects: [panel()], guides: [] }
  useDocumentStore.setState({
    doc: canvasToDoc(canvas), documentId: 'd_moved',
    projectMeta: { id: 'p1', name: '排版一', createdAt: 1 },
    canvases: [canvas], activeCanvasId: 'c1', openTabs: ['c1'], canvasSessions: {},
    past: [], future: [], txn: null, dirty: false, saveState: 'clean', saveIssue: null,
    projectFile: null, projectFolderMissingFor: null,
    loadSeq: useDocumentStore.getState().loadSeq + 1,
  })
}

beforeEach(() => {
  localStorage.clear()
  setCurrentProjectId('pjOld')
  seed()
  useRelocateStore.setState({ busy: false, browsing: false })
})

describe('重新选择文件夹', () => {
  it('新项目里没有这份排版：把内存里这一份（含刚改的一笔）装进去，提示熄灭', async () => {
    useDocumentStore.getState().commit(literal('挪一下'), (d) => { d.objects[0].x = 77 })
    markProjectFolderMissing('pjOld')
    const open = vi.spyOn(useProjectStore.getState(), 'open').mockImplementation(async () => {
      setCurrentProjectId('pjNew')
      // 新项目的恢复落在一份空白文档上
      useDocumentStore.setState({ documentId: 'd_blank', canvases: [], doc: canvasToDoc({ id: 'x', name: 'x', page: { w: 1, h: 1 }, objects: [], guides: [] }) })
      return {} as never
    })
    expect(await relocateProjectTo('/new/place')).toBe(true)
    expect(open).toHaveBeenCalledWith('/new/place')
    const s = useDocumentStore.getState()
    expect(s.documentId).toBe('d_moved')
    expect((s.canvases.find((c) => c.id === s.activeCanvasId)?.objects ?? s.doc.objects)[0]).toMatchObject({ x: 77 })
    expect(s.projectFolderMissingFor).toBeNull()
  })

  it('新项目里恢复出的就是同一份：不替用户换文档，提示熄灭', async () => {
    markProjectFolderMissing('pjOld')
    vi.spyOn(useProjectStore.getState(), 'open').mockImplementation(async () => {
      setCurrentProjectId('pjNew')
      return {} as never
    })
    const loadSeq = useDocumentStore.getState().loadSeq
    expect(await relocateProjectTo('/renamed')).toBe(true)
    expect(useDocumentStore.getState().loadSeq).toBe(loadSeq)
    expect(useDocumentStore.getState().projectFolderMissingFor).toBeNull()
  })

  it('打开新位置失败：提示仍在、内存里的内容原样、可以再选一次', async () => {
    markProjectFolderMissing('pjOld')
    vi.spyOn(useProjectStore.getState(), 'open').mockRejectedValue(new Error('boom'))
    expect(await relocateProjectTo('/nope')).toBe(false)
    expect(useDocumentStore.getState().projectFolderMissingFor).toBe('pjOld')
    expect(useDocumentStore.getState().documentId).toBe('d_moved')
    expect(useRelocateStore.getState().busy).toBe(false)
    // 报错自带出路：按钮重新打开选择器
    expect(useUiStore.getState().statusTone).toBe('error')
    useUiStore.getState().statusAction?.run()
    expect(useRelocateStore.getState().browsing).toBe(true)
  })
})
