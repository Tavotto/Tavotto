import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { emptyProject } from '@/types/document'
import { be, boot, resetAll, savedProject, seedSaved, settle, until, type Req } from './recovery.harness'

beforeEach(resetAll)
afterEach(async () => {
  vi.restoreAllMocks()
  be.gates.forEach(g => g.release())
  await settle()
})

const getOld = (r: Req) => r.method === 'GET' && r.docId === 'd_first'
const writeOld = (r: Req) => r.method === 'PUT' && r.docId === 'd_first'
const copyKey = 'tavotto.autosave.d_first'
const recovery = 'tavotto.recovery.d_first'

async function setup(content = false) {
  const app = await boot()
  const { openRecentEntry, openRecentDocument: open } = await import('./actions')
  const { useUiStore } = await import('./uiStore')
  const state = app.doc.useDocumentStore.getState
  const ui = useUiStore.getState
  await state().switchDocument(content ? savedProject('Starting page') : emptyProject(), 'd_start')
  await settle()
  return { ...app, state, ui, open, openRecentEntry }
}

it.each(['second fails', 'second succeeds', 'same document reloaded', 'A B A'] as const)(
  'an older read cannot install or move local recovery after %s', async (reason) => {
    const { open, session, state } = await setup()
    const copy = JSON.stringify(savedProject('Independent local edits'))
    seedSaved('d_first', 'p_a', { name: 'First on disk' })
    localStorage.setItem(copyKey, copy)
    seedSaved('d_last', 'p_a', { name: 'Last chosen' })
    const held = be.hold(getOld)
    const first = open('d_first')
    await held.reached
    if (reason === 'second fails') {
      be.fail(r => r.docId === 'd_last', 503)
      await open('d_last')
    } else if (reason === 'second succeeds') {
      await open('d_last')
      expect(state().documentId).toBe('d_last')
    } else if (reason === 'same document reloaded') {
      await state().switchDocument(emptyProject(), 'd_start')
    } else {
      session.setCurrentProjectId('p_b')
      session.setCurrentProjectId('p_a')
    }
    const { documentId, loadSeq } = state()
    held.release()
    await first
    await settle()
    expect(state()).toMatchObject({ documentId, loadSeq, docNotice: null })
    expect(localStorage.getItem(copyKey)).toBe(copy)
    expect(localStorage.getItem(recovery)).toBeNull()
    expect(be.count(writeOld)).toBe(0)
  },
)

it('the last selection wins even if the first reply arrives first, before a failed newer read', async () => {
  const { open, state, ui } = await setup()
  const copy = JSON.stringify(savedProject('Local only'))
  localStorage.setItem(copyKey, copy)
  const held = be.hold(getOld)
  const latest = (r: Req) => r.method === 'GET' && r.docId === 'd_last'
  const other = be.hold(latest)
  be.fail(latest, 503)
  const first = open('d_first')
  await held.reached
  const second = open('d_last')
  await other.reached
  held.release()
  await first
  other.release()
  await second
  await settle()
  expect(be.count(writeOld)).toBe(0)
  expect(localStorage.getItem(copyKey)).toBe(copy)
  expect(state().documentId).toBe('d_start')
  expect(ui().status).toMatchObject({ key: 'layout.recoverFailUnavailable' })
})

it('a stale 404 cannot remove a recent row or replace the current status', async () => {
  const { open, state, ui, doc } = await setup()
  const entry = { id: 'd_first', name: 'First', savedAt: 1, objects: 0 }
  localStorage.setItem('tavotto.docIndex', JSON.stringify([entry]))
  doc.useDocumentStore.setState({ recentDocs: [entry] })
  const held = be.hold(getOld)
  const first = open('d_first')
  await held.reached
  seedSaved('d_last')
  await open('d_last')
  const current = ui().status
  held.release()
  await first
  expect(state().recentDocs.some(e => e.id === 'd_first')).toBe(true)
  expect(ui().status).toEqual(current)
})

it('consent for a foreign document cannot cross project changes even after returning', async () => {
  const { openRecentEntry, session, state, ui } = await setup()
  seedSaved('d_first', 'p_other')
  const first = openRecentEntry({ id: 'd_first', projectId: 'p_other' })
  const question = ui().confirm!
  session.setCurrentProjectId('p_b')
  session.setCurrentProjectId('p_a')
  question.resolve(true)
  await first
  expect(be.count(getOld)).toBe(0)
  expect(state().documentId).toBe('d_start')
})

it.each(['cancel', 'late yes', 'yes'] as const)('loss confirmation precedes recovery promotion (%s)', async answer => {
  const { open, state, ui, session } = await setup(true)
  seedSaved('d_first')
  const copy = JSON.stringify(savedProject('Unwritten edits'))
  localStorage.setItem(copyKey, copy)
  const original = Storage.prototype.setItem
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (key === 'tavotto.autosave.d_start') throw new DOMException('full', 'QuotaExceededError')
    original.call(this, key, value)
  })
  const first = open('d_first')
  expect(await until(() => !!ui().confirm)).toBe(true)
  const pending = localStorage.getItem(copyKey)
  if (answer === 'late yes') session.setCurrentProjectId('p_b')
  ui().confirm!.resolve(answer !== 'cancel')
  await first
  expect(pending).toBe(copy)
  if (answer === 'yes') {
    expect(state().documentId).toBe('d_first')
    expect(state().docNotice).toMatchObject({ kind: 'recovery', docId: 'd_first' })
    expect(JSON.parse(localStorage.getItem(recovery)!).project.name).toBe('Unwritten edits')
  } else {
    expect(state().documentId).toBe('d_start')
    expect(localStorage.getItem(copyKey)).toBe(copy)
    expect(localStorage.getItem(recovery)).toBeNull()
    expect(be.count(writeOld)).toBe(0)
  }
})

it('a delayed binding read cannot hide a newer open failure or delay its own recovery notice', async () => {
  const { open, state, ui } = await setup()
  seedSaved('d_first')
  localStorage.setItem(copyKey, JSON.stringify(savedProject('Recovery')))
  const held = be.hold(r => r.path === '/api/layout-session/project-file/d_first')
  const first = open('d_first')
  await held.reached
  const notice = state().docNotice
  be.fail(r => r.docId === 'd_last', 503)
  await open('d_last')
  expect(ui().status).toMatchObject({ key: 'layout.recoverFailUnavailable' })
  held.release()
  await first
  expect(ui().status).toMatchObject({ key: 'layout.recoverFailUnavailable' })
  expect(notice).toMatchObject({ kind: 'recovery', docId: 'd_first' })
})

it('a retry belongs to the original project epoch', async () => {
  const { open, session, ui } = await setup()
  be.fail(getOld, 503)
  await open('d_first')
  const retry = ui().statusAction!
  session.setCurrentProjectId('p_b')
  session.setCurrentProjectId('p_a')
  retry.run()
  await settle()
  expect(be.count(getOld)).toBe(1)
})

it('pruning recent rows does not discard a different document’s only local draft', async () => {
  const { doc, state, open } = await setup()
  const entries = Array.from({ length: 15 }, (_, i) => ({
    id: 'd_history_' + i, name: 'Layout ' + i, savedAt: 50 - i, objects: 1,
  }))
  localStorage.setItem('tavotto.docIndex', JSON.stringify(entries))
  const edited = savedProject('Pending recovery')
  const copy = JSON.stringify(edited)
  localStorage.setItem('tavotto.autosave.d_history_13', copy)
  localStorage.setItem('tavotto.recovery.d_history_14', copy)
  // A missing or stale index cannot tell whether a different window finished saving.
  localStorage.setItem(copyKey, copy)
  doc.dropRecentEntry('d_gone')
  expect(state().recentDocs.map(x => x.id)).toEqual(entries.filter((_, i) => i !== 12).map(x => x.id))
  expect(localStorage.getItem(copyKey)).toBe(copy)
  expect(localStorage.getItem('tavotto.recovery.d_history_14')).toBe(copy)
  expect(localStorage.getItem('tavotto.autosave.d_history_13')).toBe(copy)
  await open('d_history_13')
  await settle()
  expect(state().projectMeta.name).toBe(edited.project.name)
  expect(JSON.parse(be.slots.get('d_history_13')!).project.name).toBe(edited.project.name)
  expect(localStorage.getItem('tavotto.autosave.d_history_13')).toBeNull()
})

it('removing a recent entry changes only the index, deliberate reset removes only its own copies', async () => {
  const { doc } = await setup()
  const draft = JSON.stringify(savedProject('Still needed'))
  localStorage.setItem('tavotto.docIndex', JSON.stringify([{ id: 'd_first', savedAt: 1, objects: 1 }]))
  localStorage.setItem(copyKey, draft)
  localStorage.setItem(recovery, draft)
  localStorage.setItem('tavotto.autosave.d_other', draft)
  doc.dropRecentEntry('d_first')
  expect(localStorage.getItem(copyKey)).toBe(draft)
  expect(localStorage.getItem(recovery)).toBe(draft)
  doc.forgetLocalDocument('d_first')
  expect(localStorage.getItem(copyKey)).toBeNull()
  expect(localStorage.getItem(recovery)).toBeNull()
  expect(localStorage.getItem('tavotto.autosave.d_other')).toBe(draft)
})

const replies = [200, 404, 503] as const
const schedules = replies.flatMap(first => replies.flatMap(last =>
  [false, true].map(reverse => ({ first, last, reverse })),
))

// 与 RecentSelection 的状态转移对照。两次 GET 都已发出才控制返回，第二次失败也不恢复旧请求的权限。
it.each(schedules)('recent reply order $first/$last, reversed=$reverse', async ({ first, last, reverse }) => {
  const { open, state, ui } = await setup()
  const getLast = (r: Req) => r.method === 'GET' && r.docId === 'd_last'
  if (first === 200) seedSaved('d_first')
  else if (first === 503) be.fail(getOld, first)
  if (last === 200) seedSaved('d_last')
  else if (last === 503) be.fail(getLast, last)
  const old = be.hold(getOld)
  const recent = be.hold(getLast)
  const before = state().loadSeq
  const a = open('d_first')
  await old.reached
  const b = open('d_last')
  await recent.reached
  const order = [{ gate: old, task: a }, { gate: recent, task: b }]
  if (reverse) order.reverse()
  for (const { gate, task } of order) {
    gate.release()
    await task
    expect(state().documentId).not.toBe('d_first')
  }
  await settle()
  expect(state().documentId).toBe(last === 200 ? 'd_last' : 'd_start')
  expect(state().loadSeq).toBe(before + (last === 200 ? 1 : 0))
  expect(be.count(writeOld)).toBe(0)
  expect(ui().status).toMatchObject({
    key: { 200: 'status.documentReopened', 404: 'status.recentMissing', 503: 'layout.recoverFailUnavailable' }[last],
  })
})

it('the retry button from an older failure cannot dismiss the current recovery action', async () => {
  const { open, ui } = await setup()
  be.fail(getOld, 503)
  await open('d_first')
  const previous = ui().statusAction!
  be.fail(r => r.docId === 'd_last', 503)
  await open('d_last')
  const current = ui().statusAction!
  expect(current).toBeTruthy()
  expect(current).not.toBe(previous)
  previous.run()
  expect(ui().statusAction).toBe(current)
  expect(be.count(getOld)).toBe(1)
})
