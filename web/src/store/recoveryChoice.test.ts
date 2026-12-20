import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { ProjectDocument } from '@/types/document'
import { be, boot, resetAll, seedSaved, settle, shapeOf, STATUS_B, type Req } from './recovery.harness'

const id = 'd_saved'
const local = 'tavotto.autosave.' + id
const recovery = 'tavotto.recovery.' + id
const get = (r: Req) => r.method === 'GET' && r.docId === id
const disk = () => JSON.parse(be.slots.get(id)!) as ProjectDocument

function moved(distance: number) {
  const pd = disk()
  pd.canvases[0].objects[0].x += distance
  // Keep the name, timestamp, dimensions and object counts identical.
  return JSON.stringify(pd)
}

beforeEach(resetAll)
afterEach(async () => {
  vi.restoreAllMocks()
  be.gates.forEach(g => g.release())
  await settle()
})

async function opened(key?: string) {
  seedSaved()
  if (key) localStorage.setItem(key, moved(1))
  const app = await boot()
  expect(await app.doc.restoreSession()).toBe(true)
  const state = app.doc.useDocumentStore.getState
  const edit = () => state().commit(literal('move panel'), (d) => { d.objects[0].x += 23 })
  const now = () => shapeOf(state().buildProject())
  return { ...app, state, edit, now }
}

it.each([
  [local, 'discard'], [local, 'restore'], [recovery, 'discard'], [recovery, 'restore'],
])('the choice for %s cannot %s a replacement, even with an identical summary', async (key, choice) => {
  const { doc, state, now } = await opened(key)
  const before = now()
  const shown = state().docNotice
  expect(shown?.kind).toBe('recovery')
  const later = moved(12)
  localStorage.setItem(recovery, later)
  if (choice === 'discard') doc.discardLocalCopy()
  else expect(doc.recoverLocalCopy()).toBe(false)
  expect(localStorage.getItem(recovery)).toBe(later)
  expect(now()).toEqual(before)
  expect(state().docNotice).toEqual(shown)
  expect(state().docNotice).not.toBe(shown)
  if (choice === 'discard') {
    doc.discardLocalCopy()
    expect(localStorage.getItem(recovery)).toBeNull()
    expect(now()).toEqual(before)
  } else {
    expect(doc.recoverLocalCopy()).toBe(true)
    expect(now()).toEqual(shapeOf(JSON.parse(later)))
    expect(localStorage.getItem(recovery)).toBe(later)
  }
  expect(state().docNotice).toBeNull()
  expect(shapeOf(disk())).toEqual(before)
})

it.each(['discard', 'restore'])('a stale button cannot %s after reopening the same document', async (choice) => {
  const { doc, state, now } = await opened(recovery)
  const before = now()
  const shown = state().docNotice
  expect(shown?.kind).toBe('recovery')
  const later = moved(4)
  localStorage.setItem(recovery, later)
  const { openRecentDocument } = await import('./actions')
  await openRecentDocument(id)
  const current = state().docNotice
  expect(current?.kind).toBe('recovery')
  expect(current).not.toBe(shown)
  if (choice === 'discard') doc.discardLocalCopy(shown)
  else expect(doc.recoverLocalCopy(shown)).toBe(false)
  expect(state().docNotice).toBe(current)
  expect(localStorage.getItem(recovery)).toBe(later)
  expect(now()).toEqual(before)
})

it.each(['edited', 'A B A', 'cancelled', 'failed', 'wrong revision'] as const)(
  'reloading the primary has no side effects when %s while loading', async (why) => {
    const { doc, state, edit, now, session } = await opened()
    edit()
    const copy = moved(8)
    localStorage.setItem(recovery, copy)
    const other = moved(9)
    localStorage.setItem(local, other)
    if (why === 'failed') be.fail(get, 503)
    const gate = be.hold(get)
    const pending = doc.reloadFromDisk({
      canInstall: () => why !== 'cancelled',
      expectedRevision: why === 'wrong revision' ? 'different' : undefined,
    })
    await gate.reached
    if (why === 'edited') edit()
    if (why === 'A B A') {
      session.setCurrentProjectId('p_b')
      session.setCurrentProjectId('p_a')
    }
    const current = now()
    const { loadSeq } = state()
    gate.release()
    expect(await pending).toBe(false)
    expect(now()).toEqual(current)
    expect(state().loadSeq).toBe(loadSeq)
    expect(localStorage.getItem(local)).toBe(other)
    expect(localStorage.getItem(recovery)).toBe(copy)
  },
)

it.each([true, false])('even without another draft, an edit during reload survives (keepMine=%s)', async (keepMine) => {
  const { doc, now, edit } = await opened()
  const gate = be.hold(get)
  const pending = doc.reloadFromDisk({ keepMine })
  await gate.reached
  edit()
  const current = now()
  gate.release()
  expect(await pending).toBe(false)
  expect(now()).toEqual(current)
  expect(localStorage.getItem(recovery)).toBeNull()
})

it('if backup cannot be made, a reload cannot replace an unsaved edit', async () => {
  const { doc, edit, now } = await opened()
  edit()
  const current = now()
  const set = Storage.prototype.setItem
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (key === recovery || key === local) throw new DOMException('full', 'QuotaExceededError')
    set.call(this, key, value)
  })
  expect(await doc.reloadFromDisk()).toBe(false)
  expect(now()).toEqual(current)
  expect(localStorage.getItem(recovery)).toBeNull()
})

it('an existing unreviewed draft survives a second reload attempt', async () => {
  const { doc, edit, now, state } = await opened(recovery)
  const original = localStorage.getItem(recovery)
  const shown = state().docNotice
  edit()
  const current = now()
  const reloaded = await doc.reloadFromDisk()
  expect(localStorage.getItem(recovery)).toBe(original)
  expect(reloaded).toBe(true)
  expect(state().docNotice).not.toBe(shown)
  expect(now()).toEqual(shapeOf(disk()))
  // Use the new offer, save it, then retrieve the previously pending draft.
  expect(doc.recoverLocalCopy()).toBe(true)
  expect(now()).toEqual(current)
  await doc.saveNow()
  expect(localStorage.getItem(recovery)).toBe(original)
  expect(doc.recoverLocalCopy()).toBe(true)
  expect(now()).toEqual(shapeOf(JSON.parse(original!)))
})

it.each([true, false])('a draft and a different pending recovery both survive the next save (recover first=%s)', async (first) => {
  seedSaved()
  const original = moved(1)
  const other = moved(3)
  localStorage.setItem(recovery, original)
  localStorage.setItem(local, other)
  const { doc } = await boot()
  expect(await doc.restoreSession()).toBe(true)
  const state = doc.useDocumentStore.getState
  expect(state().docNotice?.kind).toBe('recovery')
  if (first) {
    expect(doc.recoverLocalCopy()).toBe(true)
    expect(shapeOf(state().buildProject())).toEqual(shapeOf(JSON.parse(original)))
  } else {
    expect(doc.discardLocalCopy()).toBe(true)
  }
  state().commit(literal('new work'), (d) => { d.objects[0].x += 24 })
  const edited = shapeOf(state().buildProject())
  expect((await doc.saveNowWithResult()).wrote).toBe(true)
  expect(shapeOf(disk())).toEqual(edited)
  const reopened = (await boot()).doc
  expect(await reopened.restoreSession()).toBe(true)
  expect(reopened.useDocumentStore.getState().docNotice?.kind).toBe('recovery')
  expect(reopened.recoverLocalCopy()).toBe(true)
  expect(shapeOf(reopened.useDocumentStore.getState().buildProject())).toEqual(shapeOf(JSON.parse(other)))
  expect(shapeOf(disk())).toEqual(edited)
})

it.each(['blocked', 'promoted', 'replaced'])('a local draft cannot be overwritten if moving to recovery is %s', async (scenario) => {
  seedSaved()
  const original = moved(2)
  localStorage.setItem(local, original)
  const set = Storage.prototype.setItem
  const calls = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (key === recovery && scenario === 'blocked') throw new DOMException('full', 'QuotaExceededError')
    set.call(this, key, value)
  })
  const { doc } = await boot()
  expect(await doc.restoreSession()).toBe(true)
  const state = doc.useDocumentStore.getState
  expect(state().docNotice?.kind).toBe('recovery')
  const newer = moved(5)
  if (scenario === 'replaced') localStorage.setItem(local, newer)
  state().commit(literal('save main'), (d) => { d.objects[0].x += 17 })
  const current = shapeOf(state().buildProject())
  expect((await doc.saveNowWithResult()).wrote).toBe(true)
  calls.mockRestore()
  expect(shapeOf(disk())).toEqual(current)
  const reopened = (await boot()).doc
  expect(await reopened.restoreSession()).toBe(true)
  expect(reopened.recoverLocalCopy()).toBe(true)
  expect(shapeOf(reopened.useDocumentStore.getState().buildProject())).toEqual(shapeOf(JSON.parse(original)))
  if (scenario === 'replaced') {
    await reopened.saveNow()
    const third = (await boot()).doc
    expect(await third.restoreSession()).toBe(true)
    expect(third.recoverLocalCopy()).toBe(true)
    expect(shapeOf(third.useDocumentStore.getState().buildProject())).toEqual(shapeOf(JSON.parse(newer)))
  }
})

it('recovery after a new edit preserves that edit even when the earlier draft is saved', async () => {
  const { doc, edit, now } = await opened(recovery)
  const offered = shapeOf(JSON.parse(localStorage.getItem(recovery)!))
  const stop = doc.startAutosave()
  try {
    edit()
  } finally {
    stop()
  }
  const expected = now()
  expect(doc.recoverLocalCopy()).toBe(true)
  expect(now()).toEqual(offered)
  expect((await doc.saveNowWithResult()).wrote).toBe(true)
  const cold = (await boot()).doc
  expect(await cold.restoreSession()).toBe(true)
  expect(cold.recoverLocalCopy()).toBe(true)
  expect(shapeOf(cold.useDocumentStore.getState().buildProject())).toEqual(expected)
  expect(shapeOf(disk())).toEqual(offered)
})

it('refuses to act on a notice if the store entry is gone, corrupt, or inaccessible', async () => {
  const { doc, state, now } = await opened(recovery)
  const current = now()
  const shown = state().docNotice
  const malformed = '{'
  localStorage.setItem(recovery, malformed)
  expect(doc.discardLocalCopy()).toBe(false)
  expect(doc.recoverLocalCopy()).toBe(false)
  expect(localStorage.getItem(recovery)).toBe(malformed)
  expect(state().docNotice).toBe(shown)
  localStorage.removeItem(recovery)
  expect(doc.discardLocalCopy()).toBe(false)
  expect(doc.recoverLocalCopy()).toBe(false)
  expect(now()).toEqual(current)
})

it('the old edit’s timer cannot commit a recovery the user has only opened for review', async () => {
  const { doc, now, edit, state } = await opened(recovery)
  const original = be.slots.get(id)
  const first = localStorage.getItem(recovery)
  const before = be.count(r => r.method === 'PUT' && r.docId === id)
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const stop = doc.startAutosave()
  try {
    edit()
    expect(state().dirty).toBe(true)
    expect(doc.recoverLocalCopy()).toBe(true)
    expect(now()).toEqual(shapeOf(JSON.parse(first!)))
    await vi.advanceTimersByTimeAsync(31_000)
    expect(be.count(r => r.method === 'PUT' && r.docId === id)).toBe(before)
    expect(be.slots.get(id)).toBe(original)
    expect(localStorage.getItem(recovery)).toBe(first)
    expect(state().dirty).toBe(true)
    edit()
    await vi.advanceTimersByTimeAsync(1_100)
    expect(be.count(r => r.method === 'PUT' && r.docId === id)).toBeGreaterThan(before)
  } finally {
    stop()
    vi.useRealTimers()
  }
})

it('an explicit reset only clears all the drafts for the selected document', async () => {
  seedSaved()
  const extra = moved(11)
  const original = moved(4)
  const other = recovery + '.1'
  localStorage.setItem(local, extra)
  localStorage.setItem(recovery, original)
  localStorage.setItem(other, extra)
  const { doc } = await boot()
  const { extraDraftKeys, extraDraftPrefix, hasLocalBody } = await import('@/lib/docOwnership')
  const neighbor = extraDraftPrefix(id + '.1') + 'r_1'
  localStorage.setItem(neighbor, original)
  expect(await doc.restoreSession()).toBe(true)
  expect(extraDraftKeys(id)).toHaveLength(1)
  doc.forgetLocalDocument(id)
  expect(extraDraftKeys(id)).toHaveLength(0)
  expect(hasLocalBody(id)).toBe(false)
  expect(localStorage.getItem(other)).toBe(extra)
  expect(localStorage.getItem(neighbor)).toBe(original)
})

it.each(['measurement', 'metadata', 'refresh', 'quit', 'switch'] as const)(
  'review only, %s cannot approve saving the restored draft', async (cause) => {
    const { doc, now, edit, state } = await opened(recovery)
    const primary = be.slots.get(id)
    const raw = localStorage.getItem(recovery)
    const before = be.count(r => r.method === 'PUT' && r.docId === id)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const stop = doc.startAutosave()
    try {
      expect(doc.recoverLocalCopy()).toBe(true)
      if (cause === 'measurement') {
        const { writeMeasured } = await import('@/canvas/measuredWriteback')
        const object = state().doc.objects[0]
        writeMeasured(object.id, o => { o.h += 2 })
        expect(state().doc.objects[0].h).toBe(object.h + 2)
      }
      if (cause === 'metadata') {
        const next = structuredClone(state().doc)
        next.objects[0].w += 2
        doc.applyDerivedUpdate({ doc: next })
      }
      if (cause === 'switch') {
        await state().switchDocument(disk(), 'd_other')
      } else if (cause === 'refresh') {
        const leaving = new Event('beforeunload', { cancelable: true })
        window.dispatchEvent(leaving)
        expect(leaving.defaultPrevented).toBe(true)
      } else if (cause === 'quit') {
        const flushing = doc.flushAutosaveBeforeQuit()
        await vi.advanceTimersByTimeAsync(100)
        await flushing
      }
      await vi.advanceTimersByTimeAsync(31_000)
      expect(be.count(r => r.method === 'PUT' && r.docId === id)).toBe(before)
      expect(be.slots.get(id)).toBe(primary)
      expect(localStorage.getItem(recovery)).toBe(raw)
      if (cause === 'switch') return
      expect(state().saveState).toBe('dirty')
      if (cause === 'metadata') edit()
      const expected = now()
      const saved = doc.saveNowWithResult()
      await vi.advanceTimersByTimeAsync(100)
      expect((await saved).wrote).toBe(true)
      expect(shapeOf(disk())).toEqual(expected)
      expect(localStorage.getItem(recovery)).toBeNull()
    } finally {
      stop()
      vi.useRealTimers()
    }
  },
)

it('a confirmed missing primary does not create a false recovery for the very copy just loaded', async () => {
  seedSaved()
  const source = moved(6)
  be.slots.delete(id)
  localStorage.setItem(local, source)
  const { doc } = await boot()
  const { openRecentDocument } = await import('./actions')
  const block = be.hold(r => r.method === 'PUT' && r.docId === id)
  const opened = openRecentDocument(id)
  await block.reached
  await opened
  expect(shapeOf(doc.useDocumentStore.getState().buildProject())).toEqual(shapeOf(JSON.parse(source)))
  block.release()
  expect((await doc.saveNowWithResult()).wrote).toBe(true)
  expect(shapeOf(disk())).toEqual(shapeOf(JSON.parse(source)))
  const restarted = (await boot()).doc
  expect(await restarted.restoreSession()).toBe(true)
  expect(restarted.useDocumentStore.getState().docNotice).toBeNull()
  expect(localStorage.getItem(recovery)).toBeNull()
})

// A disk conflict blocks a second PUT. A failed crash snapshot then leaves only the live document.
function failLocalWrites() {
  const set = Storage.prototype.setItem
  return vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
    if (key === local || key === recovery || key.startsWith('tavotto.recoveryExtra.' + id.length + '.' + id + '.')) {
      throw new DOMException('full', 'QuotaExceededError')
    }
    set.call(this, key, value)
  })
}

it.each(['cancel', 'confirm', 'edit', 'return', 'picker', 'dropped'] as const)(
  'project replacement cannot silently discard the old document on quota plus conflict (%s)',
  async mode => {
    const { doc, state, session, proj, edit, now } = await opened()
    const { useUiStore } = await import('./uiStore')
    const project = proj.useProjectStore.getState
    const stop = doc.startAutosave()
    try {
      doc.useDocumentStore.setState({ saveState: 'conflict', saveIssue: { kind: 'external', docId: id } })
      edit()
      failLocalWrites()
      const original = be.slotBytes(id)
      if (mode === 'picker') project().showPicker()
      if (mode === 'dropped') project().dropProject()
      const from = session.currentProjectId()
      const load = state().loadSeq
      const phase = project().phase
      const before = now()
      let done = false
      const switching = project().adoptOpenedProject(STATUS_B).then(() => true, () => false).finally(() => { done = true })
      await vi.waitFor(() => expect(done || !!useUiStore.getState().confirm).toBe(true))
      const choice = useUiStore.getState().confirm
      expect.soft(done).toBe(false)
      expect.soft(session.currentProjectId()).toBe(from)
      expect.soft(state().documentId).toBe(id)
      expect.soft(now()).toEqual(before)
      expect(choice?.danger).toBe(true)
      if (mode === 'edit') edit()
      if (mode === 'return') {
        session.setCurrentProjectId('other')
        session.setCurrentProjectId(from)
      }
      const latest = now()
      useUiStore.getState().setConfirm(null)
      choice!.resolve(['edit', 'return', 'confirm'].includes(mode))
      expect(await switching).toBe(mode === 'confirm')
      expect(project().switching).toBe(false)
      expect(be.slotBytes(id)).toBe(original)
      if (mode === 'confirm') {
        expect(session.currentProjectId()).toBe('p_b')
        expect(state().documentId).not.toBe(id)
      } else {
        expect(project().phase).toBe(phase)
        expect(session.currentProjectId()).toBe(from)
        expect(state().documentId).toBe(id)
        expect(state().loadSeq).toBe(load)
        expect(state().saveState).toBe('conflict')
        expect(now()).toEqual(latest)
      }
    } finally {
      stop()
    }
  },
)

it.each(['replaced', 'cancelled', 'loading'] as const)(
  'a project switch that cannot finish releases its queue and keeps the next startup choice (%s)',
  async mode => {
    const { doc, state, proj, edit, session, now } = await opened()
    const { useUiStore, askConfirm } = await import('./uiStore')
    const project = proj.useProjectStore.getState
    const stop = doc.startAutosave()
    try {
      doc.useDocumentStore.setState({ saveState: 'conflict', saveIssue: { kind: 'external', docId: id } })
      edit()
      failLocalWrites()
      const before = now()
      doc.requestBlankStart()
      if (mode === 'loading') proj.useProjectStore.setState({ phase: 'loading' })
      let done = false
      const switching = project().adoptOpenedProject(STATUS_B).then(() => true, () => false).finally(() => { done = true })
      await vi.waitFor(() => expect(done || !!useUiStore.getState().confirm).toBe(true))
      const first = useUiStore.getState().confirm
      try {
        if (mode === 'loading') {
          expect(first).toBeNull()
        } else {
          expect(first?.danger).toBe(true)
          if (mode === 'replaced') {
            const second = askConfirm({ title: literal('Other choice'), body: literal('Unrelated') })
            const fresh = useUiStore.getState().confirm
            expect(fresh).not.toBe(first)
            useUiStore.getState().setConfirm(null)
            fresh!.resolve(true)
            expect(await second).toBe(true)
          } else {
            useUiStore.getState().setConfirm(null)
            first!.resolve(false)
          }
        }
        await settle()
        expect(done).toBe(true)
        expect(project().switching).toBe(false)
        expect(doc.consumeSkipRestoreOnce()).toBe(true)
        expect(state().documentId).toBe(id)
        expect(session.currentProjectId()).toBe('p_a')
        expect(now()).toEqual(before)
      } finally {
        useUiStore.getState().setConfirm(null)
        first?.resolve(false)
        expect(await switching).toBe(false)
      }
    } finally {
      stop()
    }
  },
)

it.each(['disk', 'failed', 'late edit', 'superseded'] as const)(
  'a project switch with no local space waits for this outgoing snapshot (%s)',
  async mode => {
    const { doc, state, session, proj, edit, now } = await opened()
    const { useUiStore } = await import('./uiStore')
    const project = proj.useProjectStore.getState
    const stop = doc.startAutosave()
    const put = (r: Req) => r.method === 'PUT' && r.docId === id
    const gate = be.hold(put)
    try {
      const original = now()
      if (mode === 'failed') be.fail(put, 500)
      failLocalWrites()
      edit()
      const source = now()
      let done = false
      const switching = project().adoptOpenedProject(STATUS_B).then(() => true, () => false).finally(() => { done = true })
      await gate.reached
      expect.soft(session.currentProjectId()).toBe('p_a')
      expect.soft(state().documentId).toBe(id)
      expect.soft(useUiStore.getState().confirm).toBeNull()
      if (state().documentId === id && (mode === 'late edit' || mode === 'superseded')) {
        edit()
        if (mode === 'superseded') doc.flushAutosave()
      }
      const latest = now()
      gate.release()
      await vi.waitFor(() => expect(done || !!useUiStore.getState().confirm).toBe(true))
      const choice = useUiStore.getState().confirm
      if (choice) {
        useUiStore.getState().setConfirm(null)
        choice.resolve(false)
      }
      expect(!!choice).toBe(mode === 'failed')
      expect(await switching).toBe(mode === 'disk')
      expect(project().switching).toBe(false)
      expect(shapeOf(disk())).toEqual(mode === 'failed' ? original : mode === 'superseded' ? latest : source)
      if (mode === 'disk') {
        expect(session.currentProjectId()).toBe('p_b')
        expect(state().documentId).not.toBe(id)
      } else {
        expect(session.currentProjectId()).toBe('p_a')
        expect(state().documentId).toBe(id)
        expect(now()).toEqual(latest)
      }
    } finally {
      gate.release()
      stop()
    }
  },
)

it.each(['no confirmation', 'clear last object', 'cancel', 'new edit', 'new project', 'confirmed'] as const)(
  'a full local store during conflict cannot silently drop pending work (%s)',
  async scenario => {
    const { doc, state, now, edit, session } = await opened()
    const stop = doc.startAutosave()
    try {
      const original = be.slotBytes(id)
      if (scenario === 'clear last object') {
        const pd = disk()
        pd.canvases.length = 1
        await state().switchDocument(pd, id)
        await doc.saveNow()
      }
      const baseline = be.slotBytes(id)
      const puts = () => be.count(r => r.method === 'PUT' && r.docId === id)
      const count = puts()
      doc.useDocumentStore.setState({ saveState: 'conflict', saveIssue: { kind: 'external', docId: id } })
      if (scenario === 'clear last object') {
        state().commit(literal('clear'), d => { d.objects = []; d.guides = [] })
        expect(state().buildProject().canvases[0].objects).toEqual([])
      } else edit()
      expect(state().dirty).toBe(true)
      const quota = failLocalWrites()
      let current = now()
      const choice = vi.fn(async () => {
        if (scenario === 'new edit') {
          edit()
          current = now()
        }
        if (scenario === 'new project') {
          session.setCurrentProjectId('elsewhere')
          session.setCurrentProjectId('p_a')
        }
        return scenario !== 'cancel' && scenario !== 'clear last object'
      })
      const changed = await state().switchDocument(disk(), 'd_other', scenario === 'no confirmation' ? undefined : choice)
      expect(changed).toBe(scenario === 'confirmed')
      expect(choice).toHaveBeenCalledTimes(scenario === 'no confirmation' ? 0 : 1)
      expect(puts()).toBe(count)
      expect(be.slotBytes(id)).toBe(baseline)
      if (scenario === 'confirmed') return
      expect(state().documentId).toBe(id)
      expect(now()).toEqual(current)
      expect(state().saveState).toBe('conflict')
      expect(state().dirty).toBe(true)
      quota.mockRestore()
      expect(doc.flushAutosave()).toBe('saved')
      expect(state().dirty).toBe(false)
      expect(shapeOf(JSON.parse(localStorage.getItem(local)!))).toEqual(current)
      expect(puts()).toBe(count)
      if (scenario !== 'clear last object') expect(be.slotBytes(id)).toBe(original)
    } finally {
      stop()
    }
  },
)

it.each(['removed', 'replaced', 'promoted', 'extra', 'same content', 'silent', 'write race'] as const)(
  'leaving a conflict depends on a recoverable copy at installation (%s)',
  async cause => {
    const { doc, state, edit, now } = await opened()
    const stop = doc.startAutosave()
    try {
      const before = be.slotBytes(id)
      const other = moved(8)
      doc.useDocumentStore.setState({ saveState: 'conflict', saveIssue: { kind: 'external', docId: id } })
      edit()
      const mine = now()
      const set = Storage.prototype.setItem
      if (cause === 'silent' || cause === 'write race') {
        vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
          if (key !== local) return set.call(this, key, value)
          if (cause === 'write race') set.call(this, key, other)
        })
      }
      const changed = await state().switchDocument(disk(), 'd_target', undefined, {
        beforeInstall: async () => {
          if (cause === 'silent' || cause === 'write race') return true
          const raw = localStorage.getItem(local)!
          expect(shapeOf(JSON.parse(raw))).toEqual(mine)
          if (cause === 'promoted') {
            const { keepRecovery, readLocalSnapshot } = await import('@/lib/autosave/localDrafts')
            expect(keepRecovery(id, readLocalSnapshot(id)!.doc, raw)).not.toBeNull()
            expect(localStorage.getItem(local)).toBeNull()
            expect(shapeOf(JSON.parse(localStorage.getItem(recovery)!))).toEqual(mine)
            return true
          }
          if (cause === 'extra') {
            localStorage.setItem(recovery, other)
            localStorage.setItem('tavotto.recoveryExtra.' + id.length + '.' + id + '.sibling', raw)
          }
          if (cause === 'same content') {
            const clock = vi.spyOn(Date, 'now').mockReturnValue(JSON.parse(raw).updatedAt + 1000)
            try {
              expect(doc.flushAutosave()).toBe('saved')
              expect(localStorage.getItem(local)).not.toBe(raw)
            } finally {
              clock.mockRestore()
            }
          } else if (cause === 'replaced') localStorage.setItem(local, other)
          else localStorage.removeItem(local)
          return true
        },
      })
      expect(be.slotBytes(id)).toBe(before)
      if (cause === 'promoted' || cause === 'extra' || cause === 'same content') {
        expect(changed).toBe(true)
      } else {
        expect(changed).toBe(false)
        expect(state().documentId).toBe(id)
        expect(now()).toEqual(mine)
        expect(state().saveState).toBe('conflict')
        expect(state().dirty).toBe(true)
      }
      if (cause === 'write race' || cause === 'replaced') expect(localStorage.getItem(local)).toBe(other)
    } finally {
      stop()
    }
  },
)

it('project adoption rechecks the outgoing draft before changing the project id', async () => {
  const { doc, state, edit, now, proj, session } = await opened()
  const stop = doc.startAutosave()
  const project = proj.useProjectStore.getState
  const from = session.currentProjectId()
  const other = moved(9)
  const unsubscribe = doc.useDocumentStore.subscribe((next, before) => {
    if (before.dirty && !next.dirty && next.documentId === id && localStorage.getItem(local)) {
      localStorage.setItem(local, other)
    }
  })
  try {
    doc.useDocumentStore.setState({ saveState: 'conflict', saveIssue: { kind: 'external', docId: id } })
    edit()
    const mine = now()
    const original = be.slotBytes(id)
    const adopted = await project().adoptOpenedProject(STATUS_B).then(() => true, () => false)
    expect(localStorage.getItem(local)).toBe(other)
    expect(adopted).toBe(false)
    expect(session.currentProjectId()).toBe(from)
    expect(state().documentId).toBe(id)
    expect(now()).toEqual(mine)
    expect(state().dirty).toBe(true)
    expect(be.slotBytes(id)).toBe(original)
  } finally {
    unsubscribe()
    stop()
  }
})

it.each([true, false])('only the matching disk write can replace a vanished local copy (saved=%s)', async saved => {
  const { doc, state, edit, now } = await opened()
  const stop = doc.startAutosave()
  try {
    const original = now()
    edit()
    const mine = now()
    const put = (r: Req) => r.method === 'PUT' && r.docId === id
    const gate = be.hold(put)
    if (!saved) be.fail(put, 500)
    const changed = await state().switchDocument(disk(), 'd_target', undefined, {
      beforeInstall: async () => {
        await gate.reached
        expect(shapeOf(JSON.parse(localStorage.getItem(local)!))).toEqual(mine)
        localStorage.removeItem(local)
        gate.release()
        await settle()
        return true
      },
    })
    expect(changed).toBe(saved)
    expect(shapeOf(disk())).toEqual(saved ? mine : original)
    if (!saved) {
      expect(state().documentId).toBe(id)
      expect(now()).toEqual(mine)
      expect(state().dirty).toBe(true)
    }
  } finally {
    stop()
  }
})

it.each(['late edit', 'switched', 'same id', 'project return'] as const)(
  'an installation that waits for an ownership check cannot discard changes during the wait (%s)',
  async scenario => {
    const { doc, state, edit, session, now } = await opened()
    const stop = doc.startAutosave()
    try {
      let ready!: () => void
      const gate = new Promise<void>(resolve => { ready = resolve })
      let arrived!: () => void
      const checking = new Promise<void>(resolve => { arrived = resolve })
      const installing = state().switchDocument(disk(), 'd_target', undefined, {
        beforeInstall: async () => { arrived(); await gate; return true },
      })
      await checking
      if (scenario === 'switched' || scenario === 'same id') {
        await state().switchDocument(disk(), scenario === 'switched' ? 'd_new' : id)
      } else if (scenario === 'project return') {
        session.setCurrentProjectId('p_b')
        session.setCurrentProjectId('p_a')
      } else edit()
      const expected = now()
      const origin = state().documentId
      ready()
      expect(await installing).toBe(false)
      expect(state().documentId).toBe(origin)
      expect(now()).toEqual(expected)
      expect(be.slotBytes('d_target')).toBeUndefined()
    } finally {
      stop()
    }
  },
)

it.each(['ok', 'failed', 'edit'] as const)('when only disk is writable, only that exact save can authorize a switch (%s)', async scenario => {
  const { doc, state, now, edit } = await opened()
  const stop = doc.startAutosave()
  try {
    const initial = now()
    failLocalWrites()
    edit()
    const source = now()
    const put = (r: Req) => r.method === 'PUT' && r.docId === id
    const gate = be.hold(put)
    if (scenario === 'failed') be.fail(put, 500)
    const switching = state().switchDocument(disk(), 'd_other')
    await gate.reached
    expect(state().documentId).toBe(id)
    if (scenario === 'edit') edit()
    const latest = now()
    gate.release()
    expect(await switching).toBe(scenario === 'ok')
    expect(shapeOf(disk())).toEqual(scenario === 'failed' ? initial : source)
    if (scenario === 'ok') {
      expect(state().documentId).toBe('d_other')
    } else {
      expect(state().documentId).toBe(id)
      expect(now()).toEqual(latest)
      expect(state().dirty).toBe(true)
    }
  } finally {
    stop()
  }
})

it.each(['same', 'edit'] as const)('with local quota exhausted, an exact disk receipt alone settles dirty (%s)', async scenario => {
  const { doc, state, now, edit } = await opened()
  const stop = doc.startAutosave()
  try {
    failLocalWrites()
    edit()
    const source = now()
    const gate = be.hold(r => r.method === 'PUT' && r.docId === id)
    const saving = doc.saveNowWithResult()
    await gate.reached
    expect(state().dirty).toBe(true)
    if (scenario === 'edit') edit()
    gate.release()
    expect((await saving).wrote).toBe(true)
    expect(shapeOf(disk())).toEqual(source)
    expect(state().dirty).toBe(scenario === 'edit')
    expect(state().saveState).toBe(scenario === 'edit' ? 'dirty' : 'saved')
  } finally {
    stop()
  }
})

it.each([
  [local, 'replaced'], [recovery, 'replaced'], [local, 'discarded'], [recovery, 'discarded'],
  [recovery, 'new primary'], [local, 'moved'], [local, 'unchanged'], [recovery, 'unchanged'],
])('a local-only open must still own its source at installation (%s, %s)', async (key, change) => {
  seedSaved()
  const original = moved(6)
  const later = moved(13)
  be.slots.delete(id)
  localStorage.setItem(key, original)
  const { doc } = await boot()
  const state = doc.useDocumentStore.getState
  const initial = state()
  const probe = await doc.probeExplicitOpen(id, 'p_a')
  expect(probe.from).toBe('local')
  expect(shapeOf(probe.doc!)).toEqual(shapeOf(JSON.parse(original)))
  const check = vi.fn(async () => {
    if (change === 'replaced') localStorage.setItem(key, later)
    if (change === 'new primary') localStorage.setItem(local, later)
    if (change === 'discarded' || change === 'moved') localStorage.removeItem(key)
    if (change === 'moved') localStorage.setItem(recovery, original)
    return true
  })
  const changed = await state().switchDocument(probe.doc!, id, undefined, {
    autosaveOpen: { probe, pj: 'p_a', stillCurrent: () => true },
    beforeInstall: check,
  })
  await settle()
  expect(check).toHaveBeenCalledOnce()
  if (change === 'unchanged') {
    expect(changed).toBe(true)
    expect(shapeOf(state().buildProject())).toEqual(shapeOf(JSON.parse(original)))
    expect(shapeOf(disk())).toEqual(shapeOf(JSON.parse(original)))
    return
  }
  expect.soft(changed).toBe(false)
  expect.soft(state().loadSeq).toBe(initial.loadSeq)
  expect.soft(state().documentId).toBe(initial.documentId)
  expect.soft(be.count(r => r.method === 'PUT' && r.docId === id)).toBe(0)
  expect.soft(be.slots.has(id)).toBe(false)
  if (change === 'replaced') expect.soft(localStorage.getItem(key)).toBe(later)
  if (change === 'new primary') expect.soft(localStorage.getItem(local)).toBe(later)
  if (change === 'discarded') expect.soft(localStorage.getItem(key)).toBeNull()
  if (change === 'moved') expect.soft(localStorage.getItem(recovery)).toBe(original)
})

it.each([local, recovery])('a discarded %s cannot be re-published by a delayed acceptance', async key => {
  seedSaved()
  const original = moved(6)
  be.slots.delete(id)
  localStorage.setItem(key, original)
  const { doc } = await boot()
  const probe = await doc.probeDocument(id, 'p_a')
  expect(probe.from).toBe('local')
  localStorage.removeItem(key)
  doc.acceptProbe(probe, 'p_a')
  await settle()
  expect(be.count(r => r.method === 'PUT' && r.docId === id)).toBe(0)
  expect(be.slots.has(id)).toBe(false)
})

it.each(['startup', 'recent', 'read', 'install'] as const)(
  'a local replacement after the probe prevents stale installation and writeback (%s)', async entry => {
    seedSaved()
    const original = moved(1)
    const later = moved(2)
    be.slots.delete(id)
    localStorage.setItem(local, original)
    const { doc } = await boot()
    const { openRecentDocument } = await import('./actions')
    const state = doc.useDocumentStore.getState
    const initial = state()
    const read = Storage.prototype.getItem
    let changed = false
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function (this: Storage, key) {
      const value = read.call(this, key)
      if (!changed && key === local && value === original) {
        changed = true
        queueMicrotask(() => localStorage.setItem(local, later))
      }
      return value
    })
    if (entry === 'startup') {
      expect.soft(await doc.restoreSession()).toBe(false)
      expect.soft(doc.getRestoreGate().state).toBe('needs_user')
      expect.soft(state().restoreIssue?.kind).toBe('unavailable')
    } else if (entry === 'read') {
      expect.soft(await doc.readAutosaveDoc(id)).toMatchObject({ kind: 'unavailable', doc: null })
    } else if (entry === 'install') {
      expect.soft((await doc.loadAutosavedDocument(id)).loaded).toBe(false)
    } else {
      await openRecentDocument(id)
    }
    await settle()
    expect(changed).toBe(true)
    expect.soft(state().loadSeq).toBe(initial.loadSeq)
    expect.soft(state().documentId).toBe(initial.documentId)
    expect.soft(be.count(r => r.method === 'PUT' && r.docId === id)).toBe(0)
    expect.soft(be.slots.has(id)).toBe(false)
    expect.soft(localStorage.getItem(local)).toBe(later)
  },
)
