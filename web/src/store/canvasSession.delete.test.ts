/**
 * 删除画布先存「删除前」节点（`before_delete_canvas`）：节点落定才删；存不下来不静默删、也不让人删不掉；
 * 等待期间同一张不重复发起、按 id 删。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/timelineThumb', () => ({ composeTimelineThumb: vi.fn(async () => null) }))

import { emptyProject, type TextObject } from '@/types/document'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { setCurrentProjectId } from '@/lib/session'
import { installMomentSources } from '@/lib/momentCapture'
import { registerGesture } from './gestureCoordinator'
import { deleteCanvasWithSession, createCanvasAndActivate } from './canvasSession'
import { restoreNode } from '@/components/VersionDialog'
import type { LayoutVersionMeta } from '@/lib/api'
import type { ProjectDocument } from '@/types/document'

const text = (id: string): TextObject => ({
  id, type: 'text', text: 'x', sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})

interface Post { body: Record<string, any> }
const posts: Post[] = []
let mode: 'ok' | 'fail' | 'hold' = 'ok'
let release: (() => void) | null = null

beforeEach(async () => {
  posts.length = 0
  mode = 'ok'
  release = null
  installMomentSources(() => new Map())
  localStorage.clear()
  globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
    if (String(url).includes('/api/versions/') && init?.method === 'POST') {
      if (mode === 'fail') return new Response(JSON.stringify({ error: '磁盘写不进' }), { status: 500 })
      posts.push({ body: JSON.parse(String(init.body)) })
      if (mode === 'hold') await new Promise<void>((r) => { release = r })
      return new Response(JSON.stringify({ version: { id: `v${posts.length}` } }), { status: 200 })
    }
    if (String(url).includes('/api/autosave/') && init?.method === 'PUT') {
      return new Response(JSON.stringify({ ok: true, saved_at: 1, revision: null }), { status: 200 })
    }
    return new Response('{}', { status: 404 })
  }) as typeof fetch
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_del')
})

afterEach(() => {
  setCurrentProjectId(null)
  useUiStore.getState().setConfirm(null)
})

const addText = (id: string) =>
  useDocumentStore.getState().commit({ key: 'x', ns: 'workspace' }, (d) => { d.objects.push(text(id)) })

/** 把弹出的确认框答掉 */
function answerNextConfirm(yes: boolean): Promise<{ key: string; values?: Record<string, unknown> }> {
  return vi.waitFor(() => {
    const c = useUiStore.getState().confirm
    if (!c) throw new Error('no confirm yet')
    useUiStore.getState().setConfirm(null)
    c.resolve(yes)
    return c.title as { key: string; values?: Record<string, unknown> }
  })
}

describe('deleteCanvasWithSession', () => {
  it('新建画布、编辑、立刻删除：节点里是含该画布完整内容的整份项目，之后才删', async () => {
    const firstId = useDocumentStore.getState().activeCanvasId
    const id = createCanvasAndActivate('临时图')
    addText('t_keep')
    addText('t_keep2')
    expect(await deleteCanvasWithSession(id)).toBe(true)
    expect(posts).toHaveLength(1)
    const b = posts[0].body
    expect(b.moment).toBe('before_delete_canvas')
    expect(b.canvasId).toBe(id)
    expect(b.canvasName).toBe('临时图')
    expect(b.named).toBeUndefined()
    const gone = b.doc.canvases.find((c: { id: string }) => c.id === id)
    expect(gone.objects.map((o: { id: string }) => o.id)).toEqual(['t_keep', 't_keep2'])
    expect(b.doc.canvases.some((c: { id: string }) => c.id === firstId)).toBe(true)
    expect(useDocumentStore.getState().canvases.some((c) => c.id === id)).toBe(false)
  })

  it('删的不是激活画布：按 id 删，节点仍含它的内容', async () => {
    const first = useDocumentStore.getState().activeCanvasId
    addText('t_first')
    createCanvasAndActivate('第二张')
    expect(await deleteCanvasWithSession(first)).toBe(true)
    const gone = posts[0].body.doc.canvases.find((c: { id: string }) => c.id === first)
    expect(gone.objects.map((o: { id: string }) => o.id)).toEqual(['t_first'])
    expect(posts[0].body.canvasId).toBe(first)
    expect(useDocumentStore.getState().canvases.map((c) => c.name)).toEqual(['第二张'])
  })

  it('删除不弹确认，给带「撤销」的提示；撤销把画布连内容放回原位置', async () => {
    const first = useDocumentStore.getState().activeCanvasId
    const mid = createCanvasAndActivate('中间')
    addText('t_mid')
    createCanvasAndActivate('末尾')
    expect(await deleteCanvasWithSession(mid)).toBe(true)
    expect(useUiStore.getState().confirm).toBeNull()
    const ui = useUiStore.getState()
    expect(ui.status).toMatchObject({ key: 'canvasList.deleted', values: { name: '中间' } })
    expect(ui.statusAction?.label).toMatchObject({ key: 'canvasList.undo' })
    expect(useDocumentStore.getState().canvases.map((c) => c.name)).toEqual([expect.any(String), '末尾'])
    ui.statusAction!.run()
    const after = useDocumentStore.getState().canvases
    expect(after.map((c) => c.id)[0]).toBe(first)
    expect(after[1].id).toBe(mid)
    expect(after[1].objects.map((o) => o.id)).toEqual(['t_mid'])
  })

  it('删的是激活画布：撤销放回的是删之前的最新内容', async () => {
    const id = createCanvasAndActivate('当前')
    addText('t_live')
    expect(await deleteCanvasWithSession(id)).toBe(true)
    useUiStore.getState().statusAction!.run()
    const back = useDocumentStore.getState().canvases.find((c) => c.id === id)!
    expect(back.objects.map((o) => o.id)).toEqual(['t_live'])
  })

  it('换了项目之后撤销失效：不把画布放进新项目', async () => {
    const id = createCanvasAndActivate('旧项目画布')
    expect(await deleteCanvasWithSession(id)).toBe(true)
    const undo = useUiStore.getState().statusAction!
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_other')
    const before = useDocumentStore.getState().canvases.map((c) => c.id)
    undo.run()
    expect(useDocumentStore.getState().canvases.map((c) => c.id)).toEqual(before)
    expect(before).not.toContain(id)
  })

  it('节点没存下来：不静默删，再问一次；点「删除」才删，点取消保留', async () => {
    const id = createCanvasAndActivate('A')
    mode = 'fail'
    const p = deleteCanvasWithSession(id)
    const title = await answerNextConfirm(false)
    expect(title).toMatchObject({ key: 'canvasList.deleteUnsavedTitle', values: { name: 'A' } })
    expect(await p).toBe(false)
    expect(useDocumentStore.getState().canvases.some((c) => c.id === id)).toBe(true)

    const p2 = deleteCanvasWithSession(id)
    await answerNextConfirm(true)
    expect(await p2).toBe(true)
    expect(useDocumentStore.getState().canvases.some((c) => c.id === id)).toBe(false)
  })

  it('等待节点期间重复发起同一张：第二次直接忽略，只存一个节点', async () => {
    const id = createCanvasAndActivate('B')
    mode = 'hold'
    const p1 = deleteCanvasWithSession(id)
    await vi.waitFor(() => expect(release).not.toBeNull())
    expect(await deleteCanvasWithSession(id)).toBe(false)
    release!()
    expect(await p1).toBe(true)
    expect(posts).toHaveLength(1)
  })

  it('等待期间画布又被改了：重存一个节点，存下的就是被删的内容', async () => {
    const id = createCanvasAndActivate('C')
    mode = 'hold'
    const p = deleteCanvasWithSession(id)
    await vi.waitFor(() => expect(release).not.toBeNull())
    addText('t_late')
    const r1 = release!
    release = null
    mode = 'ok'
    r1()
    expect(await p).toBe(true)
    expect(posts).toHaveLength(2)
    const last = posts[1].body.doc.canvases.find((c: { id: string }) => c.id === id)
    expect(last.objects.map((o: { id: string }) => o.id)).toEqual(['t_late'])
  })

  it('等待期间正在打字、还没落进文档：先收尾再核，重存的节点里有这些字', async () => {
    const id = createCanvasAndActivate('E')
    mode = 'hold'
    const p = deleteCanvasWithSession(id)
    await vi.waitFor(() => expect(release).not.toBeNull())
    // 画布文字编辑的形状：内容先只在本地，收尾回调才提交
    const off = registerGesture(() => { off(); addText('t_typing') })
    const r1 = release!
    release = null
    mode = 'ok'
    r1()
    expect(await p).toBe(true)
    const last = posts.at(-1)!.body.doc.canvases.find((c: { id: string }) => c.id === id)
    expect(last.objects.map((o: { id: string }) => o.id)).toEqual(['t_typing'])
  })

  it('等待期间换了排版：不删', async () => {
    const id = createCanvasAndActivate('D')
    mode = 'hold'
    const p = deleteCanvasWithSession(id)
    await vi.waitFor(() => expect(release).not.toBeNull())
    const hold = release!
    release = null
    mode = 'ok'
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_other')
    hold()
    expect(await p).toBe(false)
  })

  it('最后一张不删，也不存节点', async () => {
    const only = useDocumentStore.getState().activeCanvasId
    expect(await deleteCanvasWithSession(only)).toBe(false)
    expect(posts).toHaveLength(0)
  })

  it('验收：新建 → 编辑 → 立刻删除 → 从删除前节点恢复，整张画布与内容都回来', async () => {
    const id = createCanvasAndActivate('临时图')
    addText('t_a')
    addText('t_b')
    expect(await deleteCanvasWithSession(id)).toBe(true)
    expect(useDocumentStore.getState().canvases.some((c) => c.id === id)).toBe(false)
    const node = posts[0].body
    const meta = {
      id: 'v1', name: '删除画布前', ts: 1, auto: true, named: false, kind: 'moment', moment: 'before_delete_canvas',
      description: '', objects: 2, page: { w: 150, h: 100 }, schema: 3, canvasId: node.canvasId, canvasName: node.canvasName,
    } as unknown as LayoutVersionMeta
    expect(await restoreNode(meta, node.doc as ProjectDocument, { projectConfirmed: true })).toBe(true)
    const back = useDocumentStore.getState().buildProject().canvases.find((c) => c.id === id)
    expect(back?.name).toBe('临时图')
    expect(back?.objects.map((o) => o.id)).toEqual(['t_a', 't_b'])
    // 恢复前又存了一个节点（整份恢复本身可退回），关键时刻是 before_restore
    expect(posts.map((p) => p.body.moment)).toEqual(['before_delete_canvas', 'before_restore'])
  })
})
