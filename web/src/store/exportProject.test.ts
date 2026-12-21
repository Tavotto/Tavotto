import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DOC_INDEX_KEY } from '@/lib/docOwnership'
import { be, boot, currentShape, resetAll, seedSaved, settle, STATUS_A, type Req } from './recovery.harness'

beforeEach(resetAll)
afterEach(async () => {
  be.gates.forEach(g => g.release())
  await settle()
  vi.restoreAllMocks()
})

const id = 'd_view'
const index = (owner: string) => localStorage.setItem(
  DOC_INDEX_KEY, JSON.stringify([{ id, projectId: owner, savedAt: 1, name: 'A', objects: 2 }]),
)
const read = (r: Req) => r.docId === id && r.method === 'GET' && r.pj === 'p_a'
const started = (r: Req) => r.path === '/api/export/start'

async function setup() {
  const app = await boot({ pj: 'p_b' })
  const api = await import('@/lib/api')
  const { useUiStore } = await import('./uiStore')
  const { reviewExportProject } = await import('./exportProject')
  const state = app.doc.useDocumentStore.getState
  const ui = useUiStore.getState
  const source = seedSaved(id, 'p_a')
  index('p_a')
  await state().switchDocument(source, id)
  await settle()
  const status = vi.spyOn(api, 'fetchLayoutProject').mockResolvedValue({ ...STATUS_A, exists: true })
  const owner = app.doc.captureDocumentPreviewOwner()
  expect(owner.pj).toBe('p_a')
  expect(owner.still()).toBe(true)
  const request = () => {
    ui().setExportOpen(true)
    return reviewExportProject(owner)
  }
  const decide = (ok: boolean) => {
    const prompt = ui().confirm
    expect(prompt).not.toBeNull()
    ui().setConfirm(null)
    prompt!.resolve(ok)
  }
  const probe = vi.spyOn(app.doc, 'probeExplicitOpen')
  return { ...app, probe, state, ui, request, decide, status, source }
}

it('取消前不探测，不预检，不切项目', async () => {
  const app = await setup()
  const run = app.request()
  expect(app.ui().exportOpen).toBe(false)
  app.decide(false)
  await run
  expect(app.status).not.toHaveBeenCalled()
  expect(app.probe).not.toHaveBeenCalled()
  expect(be.count(started)).toBe(0)
  expect(app.session.currentProjectId()).toBe('p_b')
  expect(app.ui().exportOpen).toBe(false)
})

it('回到原项目并装入同一正文，重新打开表单，仍须用户启动导出', async () => {
  const app = await setup()
  const before = currentShape(app)
  const run = app.request()
  app.decide(true)
  await run
  expect(app.status).toHaveBeenCalledExactlyOnceWith('p_a', expect.any(AbortSignal))
  expect(app.probe).toHaveBeenCalledExactlyOnceWith(id, 'p_a', expect.any(AbortSignal))
  expect(be.count(read)).toBeGreaterThan(0)
  expect(app.session.currentProjectId()).toBe('p_a')
  expect(app.doc.captureDocumentPreviewOwner().pj).toBe('p_a')
  expect(currentShape(app)).toEqual(before)
  expect(app.state().restoreGate).toMatchObject({ state: 'ready', pj: 'p_a' })
  expect(app.ui().exportOpen).toBe(true)
  expect(be.count(started)).toBe(0)
})

it.each(['正文变化', '同名其他项目', '项目不存在', '读取失败'])('%s时不能悄悄换正文或转去 B 导出', async reason => {
  const app = await setup()
  const before = currentShape(app)
  if (reason === '正文变化') {
    const changed = structuredClone(app.source)
    changed.canvases[0].objects[0].x += 1
    be.putSlot(id, changed)
  }
  if (reason === '同名其他项目') app.status.mockResolvedValue({ ...STATUS_A, id: 'p_c', exists: true })
  if (reason === '项目不存在') app.status.mockResolvedValue({ ...STATUS_A, exists: false })
  if (reason === '读取失败') app.status.mockRejectedValue(new TypeError('network'))
  const disk = be.slotBytes(id)
  const run = app.request()
  app.decide(true)
  await run
  expect(app.session.currentProjectId()).toBe('p_b')
  expect(currentShape(app)).toEqual(before)
  expect(be.slotBytes(id)).toBe(disk)
  expect(app.ui().statusTone).toBe('error')
  expect(app.ui().exportOpen).toBe(false)
  expect(be.count(started)).toBe(0)
})

it.each(['新编辑', '项目来回切换', '归属变化', '再次请求后取消', '同一排版重新打开'])('等 A 回包期间发生%s，旧答复不能带走用户', async reason => {
  const app = await setup()
  const held = be.hold(read, { once: true })
  const run = app.request()
  app.decide(true)
  await held.reached
  if (reason === '新编辑') app.doc.useDocumentStore.setState({ doc: { ...app.state().doc, name: 'changed' } })
  if (reason === '项目来回切换') {
    app.session.setCurrentProjectId('p_c')
    app.session.setCurrentProjectId('p_b')
  }
  if (reason === '归属变化') index('p_c')
  if (reason === '再次请求后取消') {
    const second = app.request()
    app.decide(false)
    await second
  }
  if (reason === '同一排版重新打开') await app.state().switchDocument(app.source, id)
  const { doc, loadSeq } = app.state()
  held.release()
  await run
  expect(app.session.currentProjectId()).toBe('p_b')
  expect(app.state().doc).toBe(doc)
  expect(app.state().loadSeq).toBe(loadSeq)
  expect(app.ui().exportOpen).toBe(false)
  expect(be.count(started)).toBe(0)
})

it('核对失败可以重试一次，必须重新确认，不能自动导出', async () => {
  const app = await setup()
  app.status.mockRejectedValueOnce(new TypeError('network'))
  const run = app.request()
  app.decide(true)
  await run
  const retry = app.ui().statusAction
  expect(retry).not.toBeNull()
  retry!.run()
  expect(app.status).toHaveBeenCalledTimes(1)
  app.decide(true)
  await vi.waitFor(() => expect(app.ui().exportOpen).toBe(true))
  expect(app.status).toHaveBeenCalledTimes(2)
  expect(app.session.currentProjectId()).toBe('p_a')
  expect(be.count(started)).toBe(0)
})

it('重试核对仍失败，不再提供循环重试', async () => {
  const app = await setup()
  app.status.mockRejectedValue(new TypeError('network'))
  const run = app.request()
  app.decide(true)
  await run
  const retry = app.ui().statusAction
  expect(retry).not.toBeNull()
  retry!.run()
  app.decide(true)
  await vi.waitFor(() => expect(app.ui().statusTone).toBe('error'))
  expect(app.ui().statusAction?.label).not.toEqual(retry!.label)
  // 原按钮的迟到点击也不能启动第三次核对。
  retry!.run()
  expect(app.ui().confirm).toBeNull()
  expect(app.status).toHaveBeenCalledTimes(2)
  expect(app.session.currentProjectId()).toBe('p_b')
  expect(be.count(started)).toBe(0)
})

it('失败后用户已换排版，旧提示的重试不带走新排版', async () => {
  const app = await setup()
  app.status.mockRejectedValueOnce(new TypeError('network'))
  const run = app.request()
  app.decide(true)
  await run
  const retry = app.ui().statusAction
  expect(retry).not.toBeNull()
  await app.state().switchDocument(app.source, id)
  retry!.run()
  expect(app.ui().confirm).toBeNull()
  expect(app.status).toHaveBeenCalledTimes(1)
  expect(be.count(started)).toBe(0)
})

it('读取已完成，等待切换时归属发生变化，给出失败提示并留在 B', async () => {
  const app = await setup()
  const before = currentShape(app)
  const project = app.proj.useProjectStore
  let release!: () => void
  const lock = new Promise<void>(resolve => { release = resolve })
  const busy = project.getState().switchTransaction(() => lock)
  const queued = vi.spyOn(project.getState(), 'switchTransaction')
  const run = app.request()
  app.decide(true)
  try {
    await vi.waitFor(() => expect(queued).toHaveBeenCalledOnce())
    index('p_c')
  } finally {
    release()
    await Promise.all([busy, run])
  }
  expect(app.session.currentProjectId()).toBe('p_b')
  expect(currentShape(app)).toEqual(before)
  expect(app.ui().statusTone).toBe('error')
  expect(app.ui().exportOpen).toBe(false)
  expect(be.count(started)).toBe(0)
})

it.each(['新编辑', '换项目', '另一次导出', '点击取消'])('等候期间发生%s，立即释放两次读取，不靠网络回包', async reason => {
  const app = await setup()
  app.status.mockRestore()
  const fetch = globalThis.fetch
  const signals: AbortSignal[] = []
  vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
    const path = new URL(String(url), 'http://localhost').pathname
    if ((path === '/api/project' || path === '/api/autosave/' + id) && init?.signal) signals.push(init.signal)
    return fetch(url, init)
  })
  const status = be.hold(r => r.path === '/api/project')
  const body = be.hold(read)
  const run = app.request()
  app.decide(true)
  await Promise.all([status.reached, body.reached])
  expect(signals.map(s => s.aborted)).toEqual([false, false])
  expect(app.ui().statusTone).toBe('progress')
  const cancel = app.ui().statusAction
  expect(cancel).toBeTruthy()
  if (reason === '点击取消') cancel!.run()
  if (reason === '新编辑') app.doc.useDocumentStore.setState({ doc: { ...app.state().doc, name: 'changed' } })
  if (reason === '换项目') app.session.setCurrentProjectId('p_c')
  if (reason === '另一次导出') {
    const next = app.request()
    app.decide(false)
    await next
  }
  const aborted = signals.map(s => s.aborted)
  status.release()
  body.release()
  await run
  expect(aborted).toEqual([true, true])
  expect(app.ui().statusTone).not.toBe('error')
  expect(app.ui().statusAction).not.toBe(cancel)
  expect(app.ui().exportOpen).toBe(false)
  expect(be.count(started)).toBe(0)
})
