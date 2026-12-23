/**
 * 打开一份之前保存过的项目文件时旧槽位的轴还是 `known:false`：`bindOpenedProjectFile` 留下一条
 * 未确认的打开（Codex P1，#2450）。第一次槽位 PUT 用恢复 CAS 修好了轴，但此前没人重试这次打开、
 * 也不删这条，于是之后每次保存都丢掉 `project_write`；同一次 PUT 的回执还把 `restoreMetaIssue` 清了，
 * 「已保存到项目文件夹」其实只有本机槽位变了。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { literal } from '@/i18n'
import { recoveryKey } from '@/lib/docOwnership'
import { setProjectWriteCapability } from '@/lib/autosaveProject'
import { forgetLayoutRevisions } from '@/lib/layoutRevision'
import { bindingForReuse, readProjectFile } from '@/lib/projectFile'
import { setCurrentProjectId } from '@/lib/session'
import { emptyProject, type TextObject } from '@/types/document'
import { flushAutosaveBeforeQuit, loadAutosavedDocument, noteReconciledRevision, recoverLocalCopy, saveNow, saveNowWithResult, setProjectFile, startAutosave, useDocumentStore } from './documentStore'

const text = (id: string): TextObject => ({
  id, type: 'text', text: id, sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})
const revisionOf = (body: string) => `r${body.length}-${[...body].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7)}`

type Axis = { editor_id: string; sequence: number } | null
const server = {
  known: false, axis: null as Axis, revision: 'legacy' as string | null,
  binding: null as null | { sequence: number; name: string; file: string; revision: string | null; dirty: boolean },
  intent: 0, confirms: 0, failConfirm: false, layoutUnavailable: false,
  late: null as null | { gate: Promise<void>; state: 'unavailable' | 'bound' },
  puts: [] as { projectWrite: string | null; recovery: boolean }[],
}
const view = () => ({
  version: 1, status: 'ok', intent_sequence: server.intent, binding: server.binding,
  edit: { autosave_revision: server.revision, axis: server.axis, known: server.known },
})
const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers })

globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
  const u = new URL(String(url), 'http://x')
  const method = init?.method ?? 'GET'
  if (u.pathname.startsWith('/api/autosave/') && method === 'PUT') {
    const body = String(init!.body)
    // 只有被测文档的 PUT 动服务端的元信息（切文档时冲刷的上一份是别的文档）
    const edit = u.pathname.endsWith('/d_open') ? JSON.parse(u.searchParams.get('project_file_edit') ?? 'null') : null
    if (u.pathname.endsWith('/d_open')) server.puts.push({ projectWrite: u.searchParams.get('project_write'), recovery: u.searchParams.has('project_file_recovery') })
    const revision = revisionOf(body)
    if (!edit) return json({ ok: true, saved_at: 1, revision, metadata: 'ok' })
    server.known = true; server.axis = edit.axis; server.revision = revision
    if (server.late && u.searchParams.has('project_write')) {
      const { gate, state } = server.late
      server.late = null
      if (state === 'bound') server.binding = { ...server.binding!, revision: 'L2' }
      const result = json({ ok: true, saved_at: 1, revision, metadata: 'ok',
        project_layout: { state: 'saved', name: '排版一', file: 'tavottofile/排版一.json', revision: 'L2' },
        project_file: state === 'bound' ? { state, ...view() } : { state } })
      await gate
      return result
    }
    if (server.layoutUnavailable && u.searchParams.has('project_write')) {
      // 项目里的工作副本写成了（L2），但 commit_project_layout 的元信息没落下
      return json({ ok: true, saved_at: 1, revision, metadata: 'ok',
        project_layout: { state: 'saved', name: '排版一', file: 'tavottofile/排版一.json', revision: 'L2' },
        project_file: { state: 'unavailable' } })
    }
    return json({ ok: true, saved_at: 1, revision, metadata: 'ok', project_file: { state: 'accepted', ...view() } })
  }
  if (u.pathname.startsWith('/api/autosave/')) return json({}, 404)
  if (u.pathname.endsWith('/reserve') && method === 'POST') {
    server.intent += 1
    const b = JSON.parse(String(init!.body))
    return json({ state: 'reserved', ticket: { sequence: server.intent, binding_sequence: 0, name: b.name,
      file: `tavottofile/${b.name}.json`, autosave_revision: b.autosave_revision, axis: b.axis } })
  }
  if (u.pathname.endsWith('/confirm') && method === 'POST') {
    server.confirms += 1
    if (server.failConfirm) return json({ error: 'down' }, 503)
    const b = JSON.parse(String(init!.body))
    server.binding = { sequence: server.intent, name: b.name, file: `tavottofile/${b.name}.json`, revision: b.revision, dirty: false }
    return json({ state: 'bound', ...view() })
  }
  if (u.pathname.includes('/intent/') && method === 'DELETE') return json({ state: 'cancelled' })
  if (u.pathname.startsWith('/api/layout-session/project-file/')) return json(view())
  return json({}, 404)
}) as typeof fetch

const s = () => useDocumentStore.getState()
const edit = (id: string) => s().commit(literal('加字'), (d) => { d.objects.push(text(id)) })
const settle = async () => { for (let i = 0; i < 40; i++) await new Promise(r => setTimeout(r, 0)) }

let stop: () => void
beforeEach(async () => {
  // 先离开上一条用例的文档（切走时的冲刷会动服务端元信息），再重置，再打开被测的那一份
  await s().switchDocument({ ...emptyProject(), project: { id: 'p0', name: '空白' } }, 'd_blank')
  await settle()
  localStorage.clear()
  Object.assign(server, { known: false, axis: null, revision: 'legacy', binding: null, intent: 0, confirms: 0, failConfirm: false, layoutUnavailable: false, late: null, puts: [] })
  forgetLayoutRevisions()
  setCurrentProjectId('pjA')
  setProjectWriteCapability(true)
  await s().switchDocument({ ...emptyProject(), project: { id: 'p1', name: '排版一' } }, 'd_open', undefined, {
    projectFileOpen: { projectId: 'pjA', name: '排版一', file: 'tavottofile/排版一.json', revision: 'named1', dirty: false },
  })
  stop = startAutosave()
})
afterEach(() => {
  stop()
  setProjectWriteCapability(false)
  setCurrentProjectId(null)
})

describe('未确认的打开：轴被槽位 PUT 修好之后', () => {
  it('打开时轴未知：留着元信息提示、没有确认', async () => {
    expect(server.confirms).toBe(0)
    expect(s().restoreMetaIssue).not.toBeNull()
  })

  it('Ctrl-S（saveNowWithResult）修好轴后重试这次打开，成功才清元信息提示，之后的保存带 project_write', async () => {
    await saveNowWithResult(true) // 打开后没有编辑
    await settle()
    expect(server.known).toBe(true)
    expect(server.confirms).toBe(1) // 打开被重试并确认
    expect(s().restoreMetaIssue).toBeNull()
    server.puts.length = 0
    edit('b')
    await saveNowWithResult()
    expect(server.puts.at(-1)?.projectWrite).not.toBeNull()
  })

  it('重试仍失败：元信息提示留着，下一次 Ctrl-S 再试，成功后才清', async () => {
    server.failConfirm = true
    await saveNowWithResult(true) // 打开后没有编辑
    await settle()
    expect(server.confirms).toBeGreaterThanOrEqual(1)
    expect(s().restoreMetaIssue).not.toBeNull()
    const tried = server.confirms
    server.failConfirm = false
    await saveNowWithResult(true)
    await settle()
    expect(server.confirms).toBeGreaterThan(tried)
    expect(s().restoreMetaIssue).toBeNull()
  })
})

describe('未确认的打开：等待期间的编辑不能被确认成「已写进旧命名文件」', () => {
  const FILE = 'tavottofile/排版一.json'

  it('打开后有编辑：不去确认旧命名修订，绑定保持 dirty、不许重用，改由项目写入带上正文', async () => {
    edit('a')
    await saveNowWithResult()
    await settle()
    expect(server.known).toBe(true) // 槽位 PUT 修好了轴
    // 服务端的 synced_axis 取的是修复后、已含新编辑的轴：确认 named1 就会把含编辑的轴记成它的同步轴
    expect(server.confirms).toBe(0)
    expect(readProjectFile('d_open')?.dirty).toBe(true)
    expect(bindingForReuse('d_open', 'pjA', FILE)).toBeNull()
    // 带编辑的正文走项目写入（基线仍是打开时读到的命名修订）
    const written = server.puts.filter((p) => p.projectWrite !== null)
    expect(written.length).toBeGreaterThan(0)
    expect(JSON.parse(written.at(-1)!.projectWrite!).base).toBe('named1')
  })

  it('打开后没有编辑：照常确认，绑定是干净的、可以重用', async () => {
    await saveNowWithResult(true)
    await settle()
    expect(server.known).toBe(true)
    expect(server.confirms).toBe(1)
    expect(s().restoreMetaIssue).toBeNull()
    expect(readProjectFile('d_open')?.dirty).toBe(false)
    expect(bindingForReuse('d_open', 'pjA', FILE)?.revision).toBe('named1')
  })
})

describe('项目文件写成、元信息没落下', () => {
  /** 轴已知的旧槽位：打开一次就确认成功，绑定基线是 named1 */
  async function reopenWithKnownAxis() {
    await s().switchDocument({ ...emptyProject(), project: { id: 'p0', name: '空白' } }, 'd_blank')
    await settle()
    Object.assign(server, { known: true, axis: { editor_id: 'editor_x', sequence: 1 }, revision: null, binding: null, intent: 0, puts: [] })
    await s().switchDocument({ ...emptyProject(), project: { id: 'p1', name: '排版一' } }, 'd_open', undefined, {
      projectFileOpen: { projectId: 'pjA', name: '排版一', file: 'tavottofile/排版一.json', revision: 'named1', dirty: false },
    })
    await settle()
  }

  it.each(['unavailable', 'bound'] as const)('项目回执 %s 迟于同文件的新修订，不把刚并进来的版本退回去', async (state) => {
    await reopenWithKnownAxis()
    expect(server.binding?.revision).toBe('named1')
    let release!: () => void
    const gate = new Promise<void>((resolve) => { release = resolve })
    server.late = { gate, state }
    edit('before')
    const saving = saveNowWithResult()
    await settle()
    expect(JSON.parse(server.puts.at(-1)!.projectWrite!).base).toBe('named1')
    // 回执仍在路上时，用户采纳了同一文件的外部编辑，走 agentMerge 同一套对账。
    edit('after')
    noteReconciledRevision('d_open', 'named1', 'merged')
    setProjectFile({ ...readProjectFile('d_open')!, revision: 'merged', dirty: true })
    release()
    await saving
    expect(readProjectFile('d_open')).toMatchObject({ revision: 'merged', dirty: true })
    await saveNowWithResult()
    expect(JSON.parse(server.puts.at(-1)!.projectWrite!).base).toBe('merged')
  })

  it('project_layout 回 saved(L2) 而 project_file 是 unavailable：本机基线跟到 L2，下一次写项目不自撞 external_change', async () => {
    await reopenWithKnownAxis()
    expect(server.binding?.revision).toBe('named1')
    server.layoutUnavailable = true
    edit('a')
    await saveNowWithResult()
    await settle()
    expect(JSON.parse(server.puts.at(-1)!.projectWrite!).base).toBe('named1')
    expect(readProjectFile('d_open')?.revision).toBe('L2')
    server.layoutUnavailable = false
    edit('b')
    await saveNowWithResult()
    expect(JSON.parse(server.puts.at(-1)!.projectWrite!).base).toBe('L2')
  })
})

describe('打开绑定的确认仍在途时，保存只属于入口那次载入', () => {
  it.each(['saveNowWithResult', 'saveNow'] as const)('%s 不能替换另一份排版的主稿或消耗它的恢复副本', async (entry) => {
    // 初次打开尚未确认。服务恢复后，故意将 A 的补确认阻塞到 B 的恢复稿已在屏幕上。
    expect(s().restoreMetaIssue?.docId).toBe('d_open')
    Object.assign(server, { known: true, axis: { editor_id: 'editor_x', sequence: 1 }, revision: null })
    const id = 'd_review'
    const original = emptyProject()
    original.canvases[0].objects.push(text('disk'))
    const edited = structuredClone(original)
    edited.canvases[0].objects = [text('recovered')]
    const key = recoveryKey(id)
    const backup = JSON.stringify(edited)
    localStorage.setItem(key, backup)
    let arrived!: () => void
    const confirming = new Promise<void>((resolve) => { arrived = resolve })
    let release!: () => void
    const response = new Promise<void>((resolve) => { release = resolve })
    const originalFetch = globalThis.fetch
    const writes: string[] = []
    globalThis.fetch = async (url, init) => {
      const path = new URL(String(url), 'http://x').pathname
      if (path.endsWith('/confirm') && init?.method === 'POST') {
        arrived()
        await response
      }
      if (path === '/api/autosave/' + id) {
        if (init?.method === 'PUT') writes.push(String(init.body))
        else return json(original, 200, { 'X-Tavotto-Revision': 'review-base' })
      }
      return originalFetch(url, init)
    }
    try {
      const saving = entry === 'saveNow' ? saveNow() : saveNowWithResult(true)
      await confirming
      expect((await loadAutosavedDocument(id)).loaded).toBe(true)
      expect(s().doc.objects[0].id).toBe('disk')
      expect(recoverLocalCopy()).toBe(true)
      expect(s().doc.objects[0].id).toBe('recovered')
      const seq = s().loadSeq
      // 打开 B 本来就有一次主稿快照。只数它完成之后的写入。
      await flushAutosaveBeforeQuit()
      expect(writes.map((raw) => JSON.parse(raw).canvases[0].objects[0].id)).toEqual(['disk'])
      writes.length = 0
      expect(localStorage.getItem(key)).toBe(backup)
      release()
      const result = await saving
      expect(s().loadSeq).toBe(seq)
      expect(writes.map((raw) => JSON.parse(raw).canvases[0].objects[0].id)).toEqual([])
      expect(localStorage.getItem(key)).toBe(backup)
      expect(s().saveState).toBe('dirty')
      if (entry === 'saveNowWithResult') expect(result).toMatchObject({ wrote: false })
      // 正对照：这次操作明确属于 B，才可以接替恢复副本。
      expect(await saveNowWithResult()).toMatchObject({ wrote: true })
      expect(writes).toHaveLength(1)
      expect(JSON.parse(writes[0]).canvases[0].objects[0].id).toBe('recovered')
      expect(localStorage.getItem(key)).toBeNull()
    } finally {
      release()
      globalThis.fetch = originalFetch
    }
  })
})
