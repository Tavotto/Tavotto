/**
 * 项目文件夹被改名 / 挪走之后「重新选择文件夹」（B4）：选好新位置后，当前内存里这一份接到新项目里继续。
 * 打开项目本身（`projectStore.open`）是别处的事，这里只量接续：内容不丢、归属转给新项目、提示熄灭、写进项目。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { rememberProjectDocument } from '@/lib/projectDocs'
import { setCurrentProjectId } from '@/lib/session'
import { controlledCall } from '@/test/asyncContext'
import type { CanvasData, PanelObject } from '@/types/document'
import { canvasToDoc } from '@/types/document'
import { useDocumentStore, markProjectFolderMissing, resetRestoreGateForTests } from './documentStore'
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

describe('等打开的响应期间继续编辑（走真实的切项目流程，只有后端是桩）', () => {
  /** `/api/projects/open` 卡住，直到 `release()`；其余读接口一律「没有」 */
  const slots = new Map<string, string>()
  function stubBackend() {
    slots.clear()
    let release!: () => void
    const gate = new Promise<void>((r) => { release = r })
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/projects/open')) {
        await gate
        return json({ open: true, id: 'pjNew', name: 'new', path: '/new/place' })
      }
      const slot = url.match(/\/api\/autosave\/([^/?]+)/)?.[1]
      if (slot && slots.has(slot)) {
        return new Response(slots.get(slot), { status: 200, headers: { 'X-Tavotto-Revision': 'r1' } })
      }
      if (url.includes('/api/panels')) return json({ panels: [], figures_dir: '/new/place' })
      return json({}, 404)
    }))
    return release
  }

  const xs = () => {
    const s = useDocumentStore.getState()
    return s.doc.objects.map((o) => o.x)
  }

  beforeEach(() => {
    vi.restoreAllMocks()
    resetRestoreGateForTests()
    useProjectStore.setState({ phase: 'none', project: null })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('选的文件夹里是另一份排版：等待期间改的那一笔也带过去，不被打开之前的样子盖掉', async () => {
    const release = stubBackend()
    // 新文件夹自己有一份开过的排版：恢复协调会换上它，「把这一份装回来」那一支才会走到
    const theirs = useDocumentStore.getState().buildProject()
    theirs.canvases[0].objects[0].x = 5
    slots.set('d_theirs', JSON.stringify(theirs))
    rememberProjectDocument('pjNew', { id: 'd_theirs', name: '对方的排版' })
    useDocumentStore.getState().commit(literal('打开之前'), (d) => { d.objects[0].x = 77 })
    markProjectFolderMissing('pjOld')
    const opened: string[] = []
    const off = useDocumentStore.subscribe((s, prev) => {
      if (s.documentId !== prev.documentId) opened.push(s.documentId)
    })
    const going = relocateProjectTo('/new/place')
    await Promise.resolve()
    useDocumentStore.getState().commit(literal('等待期间'), (d) => { d.objects[0].x = 123 })
    expect(xs()).toEqual([123]) // 前提：画布此刻确实还能编辑
    release()
    expect(await going).toBe(true)
    off()
    expect(opened).toContain('d_theirs') // 前提：新文件夹自己的那份真的被换上过
    expect(useDocumentStore.getState().documentId).toBe('d_moved')
    expect(xs()).toEqual([123])
  })

  it('夹具：打开请求停在栅栏里，期间连改两笔再放行——最终文档带着等待期间的编辑，也没有被旧快照写回（#2765 P1）', async () => {
    const opening = controlledCall<[string], Response>()
    // 新文件夹自己有一份开过的排版：恢复协调会换上它，「把这一份装回来」那一支才会走到
    const theirs = useDocumentStore.getState().buildProject()
    theirs.canvases[0].objects[0].x = 5
    const theirsJson = JSON.stringify(theirs)
    rememberProjectDocument('pjNew', { id: 'd_theirs', name: '对方的排版' })
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/projects/open')) return opening.fn(url)
      if (url.includes('/api/autosave/d_theirs')) return new Response(theirsJson, { status: 200, headers: { 'X-Tavotto-Revision': 'r1' } })
      if (url.includes('/api/panels')) return json({ panels: [], figures_dir: '/new/place' })
      return json({}, 404)
    }))
    useDocumentStore.getState().commit(literal('打开之前'), (d) => { d.objects[0].x = 77 })
    markProjectFolderMissing('pjOld')
    const opened: string[] = []
    const off = useDocumentStore.subscribe((s, prev) => {
      if (s.documentId !== prev.documentId) opened.push(s.documentId)
    })
    const going = relocateProjectTo('/new/place')
    await opening.reached(1) // 请求已发出、后端还没回
    useDocumentStore.getState().commit(literal('等待期间一'), (d) => { d.objects[0].x = 101 })
    useDocumentStore.getState().commit(literal('等待期间二'), (d) => { d.objects[0].x = 202 })
    opening.resolve(1, json({ open: true, id: 'pjNew', name: 'new', path: '/new/place' }))
    expect(await going).toBe(true)
    off()
    // 用户可观察的结果：画布上是他最后改成的样子，没有退回「打开之前」的 77
    expect(xs()).toEqual([202])
    expect(useDocumentStore.getState().documentId).toBe('d_moved')
    expect(opened).toContain('d_theirs') // 前提：新文件夹自己的那份真的被换上过，接过去那一支真的走到了
  })

  it('等待期间另开了一份排版：接过去的是后开的那份，不是占位空白，也不是先前那份', async () => {
    const release = stubBackend()
    markProjectFolderMissing('pjOld')
    const going = relocateProjectTo('/new/place')
    await Promise.resolve()
    const other = useDocumentStore.getState().buildProject()
    other.canvases[0].objects[0].x = 55
    expect(await useDocumentStore.getState().switchDocument(other, 'd_other')).toBe(true)
    release()
    expect(await going).toBe(true)
    expect(useDocumentStore.getState().documentId).toBe('d_other')
    expect(xs()).toEqual([55])
  })
})
