/**
 * 自动保存写进项目的前端侧（ADR 0211 第二期 PR 2）：开关、节奏（本机 1 s / 项目 5 s 停手 / 30 s 最长）、
 * 绑定的建立与推进、冲突不覆盖、只读一行灰字。开关关着时与改造前逐字相同（不带 `project_write`、不起定时器）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { PROJECT_MAX_MS, PROJECT_QUIET_MS, setProjectWriteCapability } from '@/lib/autosaveProject'
import { forgetProjectFilesInSession, readProjectFile, writeProjectFile } from '@/lib/projectFile'
import { setCurrentProjectId } from '@/lib/session'
import type { CanvasData, PanelObject } from '@/types/document'
import { canvasToDoc } from '@/types/document'
import {
  flushAutosave,
  isProjectConflictActive,
  setProjectFile,
  startAutosave,
  useDocumentStore,
} from './documentStore'

const DOC_ID = 'd_project'
const puts: { url: string; spec: { name: string | null; base: string | null } | null }[] = []
let reply: Record<string, unknown> = {}
/** 按 PUT 的先后各自的回复（用完退回 `reply`）；`gateNext` 非空时下一笔 PUT 挂起到它落定 */
let replyQueue: Record<string, unknown>[] = []
let gateNext: Promise<void> | null = null
let renderResponse: Promise<Response> | undefined
globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
  const u = String(url)
  if (renderResponse && u.includes('/api/engine/render')) return renderResponse
  if (!/\/api\/autosave\//.test(u)) return new Response('{}', { status: 404 })
  if (init?.method === 'PUT') {
    const q = new URL(u, 'http://x').searchParams.get('project_write')
    puts.push({ url: u, spec: q ? JSON.parse(q) : null })
    const gate = gateNext
    gateNext = null
    if (gate) await gate
    return new Response(JSON.stringify({ ok: true, saved_at: 1, revision: 'r1', ...(replyQueue.shift() ?? reply) }), { status: 200 })
  }
  return new Response('{}', { status: 404 })
}) as typeof fetch

const panel = (): PanelObject => ({
  id: 'o1',
  type: 'panel',
  fileId: 'Fig1.pdf',
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x: 10,
  y: 20,
  w: 40,
  h: 30,
  script: null,
})

function seed(): void {
  const canvas: CanvasData = { id: 'c1', name: 'Fig 1', page: { w: 150, h: 100 }, objects: [panel()], guides: [] }
  useDocumentStore.setState({
    doc: canvasToDoc(canvas),
    documentId: DOC_ID,
    projectMeta: { id: 'p1', name: '排版一', createdAt: 1 },
    canvases: [canvas],
    activeCanvasId: 'c1',
    openTabs: ['c1'],
    canvasSessions: {},
    past: [],
    future: [],
    txn: null,
    dirty: false,
    saveState: 'clean',
    saveIssue: null,
    projectConflict: null,
    projectFile: null,
    projectReadOnlyDoc: null,
    projectFolderMissingFor: null,
    loadSeq: useDocumentStore.getState().loadSeq + 1,
  })
}

const edit = (x = 99) =>
  useDocumentStore.getState().commit(literal('挪一下'), (d) => {
    d.objects[0].x = x
  })
const settle = () => vi.advanceTimersByTimeAsync(10)
const s = () => useDocumentStore.getState()

let stop: () => void
beforeEach(() => {
  vi.useFakeTimers()
  localStorage.clear()
  forgetProjectFilesInSession()
  puts.length = 0
  reply = {}
  replyQueue = []
  gateNext = null
  renderResponse = undefined
  setCurrentProjectId('pj1')
  seed()
  stop = startAutosave()
})
afterEach(() => {
  stop()
  setProjectWriteCapability(false)
  vi.useRealTimers()
})

describe('开关关着：与改造前一字不差', () => {
  it('不带 project_write；1 s 的自动保存照旧', async () => {
    edit()
    await vi.advanceTimersByTimeAsync(1000)
    expect(puts).toHaveLength(1)
    expect(puts[0].spec).toBeNull()
    // 之后 5 s / 30 s 都没有额外的写盘
    await vi.advanceTimersByTimeAsync(PROJECT_MAX_MS + 1000)
    expect(puts).toHaveLength(1)
  })
})

describe('开关开着：节奏', () => {
  beforeEach(() => setProjectWriteCapability(true))

  it.each(['same', 'save as', 'new revision'] as const)('补写快照只能跟随原文件和原修订（%s）', async (change) => {
    const { useRenderStore } = await import('./renderStore')
    const { invalidateFigureExecution } = await import('./figureSnapshotInvalidation')
    useRenderStore.getState().clear()
    const fact = { scope: 'owner' as const, script: 'fig.py', run_config: null,
      source_ids: ['Fig1.pdf'], execution_id: `bound-${change}` }
    let finish!: (response: Response) => void
    renderResponse = new Promise(resolve => { finish = resolve })
    s().commit(literal('edit'), d => {
      (d.objects[0] as PanelObject).overrides.push({ gid: 'g', prop: 'color', value: 'red' })
    })
    const drawing = useRenderStore.getState().render('Fig1.pdf', (s().doc.objects[0] as PanelObject).overrides)
    invalidateFigureExecution(fact, 'pj1')
    const missing = { figure_snapshots: {}, svg_snapshot_warnings: ['Fig1.pdf'] }
    replyQueue = [missing, { ...missing, project_layout: {
      state: 'saved', name: 'draft', file: 'tavottofile/draft.json', revision: 'r1',
    } }]
    await vi.advanceTimersByTimeAsync(PROJECT_QUIET_MS)
    await settle()
    expect(puts).toHaveLength(2)
    const original = s().projectFile!
    expect(original).toMatchObject({ name: 'draft', revision: 'r1' })
    if (change === 'save as') setProjectFile({ ...original, name: 'copy', file: 'tavottofile/copy.json' })
    if (change === 'new revision') setProjectFile({ ...original, revision: 'r2' })
    finish(new Response(JSON.stringify({
      rev: 1, manifest: { stem: 'Fig1', size_mm: [80, 60], elements: [] },
      svg: '<svg xmlns="http://www.w3.org/2000/svg" />', warnings: [],
      figure_snapshot_invalidation: fact,
    }), { headers: { 'Content-Type': 'application/json' } }))
    await drawing
    await vi.advanceTimersByTimeAsync(PROJECT_MAX_MS)
    expect(puts.slice(2).map(p => p.spec)).toEqual(change === 'same' ? [{ name: 'draft', base: 'r1' }] : [])
    useRenderStore.getState().clear()
  })

  it('1 s 的那一笔只写本机；停手满 5 s 才顺带写项目', async () => {
    edit()
    await vi.advanceTimersByTimeAsync(1000)
    expect(puts.map((p) => p.spec)).toEqual([null])
    await vi.advanceTimersByTimeAsync(PROJECT_QUIET_MS - 1000)
    await settle()
    expect(puts).toHaveLength(2)
    expect(puts[1].spec).toEqual({ name: null, base: null })
  })

  it('一直在改停不下来：最长 30 s 强制写一次项目', async () => {
    for (let t = 0; t < PROJECT_MAX_MS; t += 3000) {
      edit(t)
      await vi.advanceTimersByTimeAsync(3000)
    }
    await settle()
    const withProject = puts.filter((p) => p.spec !== null)
    expect(withProject).toHaveLength(1)
  })

  it('手动保存、离开页面的冲刷顺带写项目', async () => {
    edit()
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).not.toBeNull()
  })

  it('打开项目里的排版时先建立本机槽位，首次编辑才写回项目', async () => {
    const opened = s().buildProject()
    expect(await s().switchDocument(opened, 'd_opened', undefined, { fromProjectFile: true })).toBe(true)
    await settle()
    const writes = () => puts.filter(({ url }) => new URL(url, 'http://x').pathname.endsWith('/d_opened'))
    expect(writes().map(({ spec }) => spec)).toEqual([null])
    edit()
    await vi.advanceTimersByTimeAsync(PROJECT_QUIET_MS)
    await settle()
    expect(writes().some(({ spec }) => spec !== null)).toBe(true)
  })

  it('第一次写成：按后端起的名字绑定，基线是它回的修订号；之后的写带着绑定', async () => {
    reply = { project_layout: { state: 'saved', name: '排版一', file: 'tavottofile/排版一.json', revision: 'rev1' } }
    edit()
    flushAutosave()
    await settle()
    expect(readProjectFile(DOC_ID)).toMatchObject({ name: '排版一', file: 'tavottofile/排版一.json', revision: 'rev1', dirty: false })
    edit(5)
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toEqual({ name: '排版一', base: 'rev1' })
  })

  it('写的途中又改过：项目里那份已经落后，绑定仍是 dirty', async () => {
    reply = { project_layout: { state: 'saved', name: '排版一', file: 'tavottofile/排版一.json', revision: 'rev1' } }
    edit()
    flushAutosave()
    edit(7) // 排队的那份已经定了，这一笔不在里面
    await settle()
    expect(readProjectFile(DOC_ID)?.dirty).toBe(true)
  })

  it('写的途中被另存为改绑到了别的文件：这次的回执只属于旧文件，不把新绑定改回去', async () => {
    writeProjectFile(DOC_ID, { projectId: 'pj1', name: 'b', file: 'tavottofile/b.json', revision: 'rb', dirty: false })
    reply = { project_layout: { state: 'saved', name: 'a', file: 'tavottofile/a.json', revision: 'ra' } }
    edit()
    flushAutosave()
    await settle()
    expect(readProjectFile(DOC_ID)).toMatchObject({ name: 'b', revision: 'rb' })
  })

  it('A 在写时排进 B：A 成功后绑定仍是 dirty（回包按这一笔自己的编辑代次判断）；B 没写成时顶栏不再说「已保存」', async () => {
    let release!: () => void
    gateNext = new Promise<void>((r) => (release = r))
    replyQueue = [
      { project_layout: { state: 'saved', name: '排版一', file: 'tavottofile/排版一.json', revision: 'revA' } },
      { project_layout: { state: 'busy' } },
    ]
    edit(1)
    flushAutosave() // A：挂起在途
    await settle()
    edit(2)
    flushAutosave() // B：排队（共用一个代次 Map 的话它的代次会顶掉 A 的）
    await settle()
    release()
    await settle()
    await settle()
    // A 成功：A 之后又有编辑（B 的内容），项目里那份落后
    expect(readProjectFile(DOC_ID)).toMatchObject({ revision: 'revA', dirty: true })
    // B 没写成（busy）：绑定不被改回「最新」，仍是 dirty；落后的绑定不能再被说成「已保存」——不等第二次，直接落到「保存失败」档
    expect(readProjectFile(DOC_ID)?.dirty).toBe(true)
    expect(s().projectWriteFailedDoc).toBe(DOC_ID)
  })

  it('外部修改：不覆盖、进冲突岔口一次；岔口没裁决前不再带着旧基线去撞', async () => {
    writeProjectFile(DOC_ID, { projectId: 'pj1', name: '排版一', file: 'tavottofile/排版一.json', revision: 'old', dirty: false })
    reply = { project_layout: { state: 'external_change', name: '排版一', revision: 'theirs', summary: null } }
    edit()
    flushAutosave()
    await settle()
    // 只记在 store 里让顶栏胶囊亮起，不弹任何对话框打断编辑（见 topBarSaveLabel 用例）
    expect(s().projectConflict).toEqual({ docId: DOC_ID, projectId: 'pj1', file: 'tavottofile/排版一.json', base: 'old' })
    edit(3)
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toBeNull() // 基线没动：不再撞
    // 裁决之后绑定的基线变了：恢复写项目
    writeProjectFile(DOC_ID, { projectId: 'pj1', name: '排版一', file: 'tavottofile/排版一.json', revision: 'theirs', dirty: false })
    reply = {}
    edit(4)
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toEqual({ name: '排版一', base: 'theirs' })
    expect(s().projectConflict).toBeNull()
  })

  it('项目文件还需确认恢复副本时，后续编辑只写本机，不自动重放项目写入', async () => {
    writeProjectFile(DOC_ID, { projectId: 'pj1', name: '排版一', file: 'tavottofile/排版一.json', revision: 'original', dirty: false })
    reply = { project_layout: { state: 'recovery_required', name: '排版一', base: 'original' } }
    edit()
    flushAutosave()
    await settle()
    expect(s().projectConflict).toEqual({ docId: DOC_ID, projectId: 'pj1', file: 'tavottofile/排版一.json', base: 'original', recovery: true })
    edit(3)
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toBeNull()
    expect(s().saveState).toBe('saved')
    writeProjectFile(DOC_ID, { projectId: 'pj1', name: '副本', file: 'tavottofile/副本.json', revision: 'original', dirty: false })
    edit(4)
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toEqual({ name: '副本', base: 'original' })
    expect(s().projectConflict).toBeNull()
  })

  it('切走后才收到项目恢复冲突，只在原文档和原文件恢复保存时重新显示', async () => {
    const binding = { projectId: 'pj1', name: '旧稿', file: 'tavottofile/旧稿.json', revision: 'late', dirty: false }
    setProjectFile(binding)
    let release!: () => void
    gateNext = new Promise<void>((resolve) => { release = resolve })
    replyQueue = [{ project_layout: { state: 'recovery_required', name: binding.name, base: binding.revision } }]
    edit()
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toEqual({ name: binding.name, base: binding.revision })
    useDocumentStore.setState({ documentId: 'other', projectFile: null, loadSeq: s().loadSeq + 1 })
    release()
    await settle()
    expect(isProjectConflictActive(s())).toBe(false)
    seed()
    setProjectFile(binding)
    edit(4)
    flushAutosave()
    await settle()
    expect(puts.at(-1)?.spec).toBeNull()
    expect(isProjectConflictActive(s())).toBe(true)
    expect(s().projectConflict?.recovery).toBe(true)
  })

  it('只读：记下这份、顶栏说一句灰字；下一次写成就清', async () => {
    reply = { project_layout: { state: 'read_only' } }
    edit()
    flushAutosave()
    await settle()
    expect(s().projectReadOnlyDoc).toBe(DOC_ID)
    reply = { project_layout: { state: 'saved', name: 'a', file: 'tavottofile/a.json', revision: 'r' } }
    edit(2)
    flushAutosave()
    await settle()
    expect(s().projectReadOnlyDoc).toBeNull()
  })

  it('项目文件夹不在原位（B4）：记下项目、不进连败计数；写成（改回来了）才清', async () => {
    reply = { project_layout: { state: 'folder_missing' } }
    edit()
    flushAutosave()
    await settle()
    expect(s().projectFolderMissingFor).toBe('pj1')
    // 一次就亮：不是「瞬时失败」，不等第二次；也不记成只读 / 保存失败
    expect(s().projectReadOnlyDoc).toBeNull()
    expect(s().projectWriteFailedDoc).toBeNull()
    // 本机槽位照常写（这一笔 PUT 本身就是本机那份）
    expect(puts.length).toBeGreaterThan(0)
    reply = { project_layout: { state: 'saved', name: 'a', file: 'tavottofile/a.json', revision: 'r' } }
    edit(2)
    flushAutosave()
    await settle()
    expect(s().projectFolderMissingFor).toBeNull()
  })

  it('瞬时失败（busy）：单次不闪红；连着两次才落到「保存失败」档；写成就恢复；skipped 不计', async () => {
    const fail = async (state: string) => {
      reply = { project_layout: { state } }
      edit(Math.random() * 100)
      flushAutosave()
      await settle()
    }
    await fail('busy')
    expect(s().projectWriteFailedDoc).toBeNull()
    await fail('skipped') // 空白 / 归属对不上：不算失败，也不清零
    expect(s().projectWriteFailedDoc).toBeNull()
    await fail('failed')
    expect(s().projectWriteFailedDoc).toBe(DOC_ID)
    expect(s().projectReadOnlyDoc).toBeNull()
    expect(readProjectFile(DOC_ID)).toBeNull()
    reply = { project_layout: { state: 'saved', name: 'a', file: 'tavottofile/a.json', revision: 'r' } }
    edit(1)
    flushAutosave()
    await settle()
    expect(s().projectWriteFailedDoc).toBeNull()
  })

  it('没有归属项目 / 只读窗口：不写项目', async () => {
    setCurrentProjectId(null)
    expect(await s().switchDocument(s().buildProject(), 'd_without_project')).toBe(true)
    edit()
    flushAutosave()
    await settle()
    const writes = puts.filter(({ url }) => new URL(url, 'http://x').pathname.endsWith('/d_without_project'))
    expect(writes.length).toBeGreaterThan(0)
    expect(writes.every(({ spec }) => spec === null)).toBe(true)
  })
})
