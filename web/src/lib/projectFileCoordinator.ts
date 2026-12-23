import {
  bindingFromProjectFile, createProjectFileEditor,
  type ProjectFileAddress, type ProjectFileCapture, type ProjectFileRead,
  type ProjectFileRecovery, type ProjectFileReservation, type ProjectFileResult,
  type ProjectFileTicket, type ProjectFileView,
} from './projectFileSession'
import type { ProjectFileBinding } from './projectFile'

export interface BindingSession {
  address: ProjectFileAddress
  loadSeq: number
}
export interface BindingWrite {
  session: BindingSession
  capture: ProjectFileCapture
}
export interface BindingIntent extends BindingWrite { ticket: ProjectFileTicket }

interface Ports {
  unavailable?: () => Error
  active: (session: BindingSession) => boolean
  read: (address: ProjectFileAddress) => Promise<ProjectFileRead>
  reserve: (address: ProjectFileAddress, view: ProjectFileView, name: string) => Promise<ProjectFileReservation>
  confirm: (address: ProjectFileAddress, ticket: ProjectFileTicket, revision: string) => Promise<ProjectFileResult>
  cancel: (address: ProjectFileAddress, sequence: number) => Promise<unknown>
  apply: (session: BindingSession, binding: ProjectFileBinding | null) => void
  /** 读失败是否只是暂时的（超时 / 断连 / 5xx）：是的话保存前按 `retryDelays` 退避重读，不直接判这次保存失败 */
  retryable?: (error: unknown) => boolean
  retryDelays?: readonly number[]
}

const keyOf = (a: ProjectFileAddress) => JSON.stringify([a.projectId, a.documentId])

/** One coordinator per window. A response may advance only the installation that issued it. */
export function createProjectFileCoordinator(ports: Ports) {
  const unavailable = ports.unavailable ?? (() => new Error('project_file_unavailable'))
  const editor = createProjectFileEditor()
  const sessions = new Map<string, BindingSession>()
  const reads = new Map<BindingSession, Promise<ProjectFileRead>>()
  const pending = new Map<BindingSession, BindingIntent>()
  const confirmations = new Map<BindingSession, string>()
  const operations = new Map<BindingSession, number>()
  const failures = new Map<BindingSession, unknown>()
  const current = (s: BindingSession) => sessions.get(keyOf(s.address)) === s
  const retryDelays = ports.retryDelays ?? [2000]

  function install(address: ProjectFileAddress, loadSeq: number): BindingSession {
    const key = keyOf(address)
    const previous = sessions.get(key)
    if (previous?.loadSeq === loadSeq) return previous
    if (previous) void cancel(previous)
    const session = { address: { ...address }, loadSeq }
    sessions.set(key, session)
    editor.beginInstall(address)
    return session
  }

  function apply(s: BindingSession, view: ProjectFileView): void {
    if (!current(s)) return
    const binding = bindingFromProjectFile(s.address, view)
    if (binding && JSON.stringify(editor.capture(s.address).axis) !== JSON.stringify(view.edit.axis)) binding.dirty = true
    // An empty server on first upgrade does not erase the local migration evidence.
    if (binding || view.intent_sequence > 0) ports.apply(s, binding)
  }

  async function read(s: BindingSession, force = false, publish = true): Promise<ProjectFileRead> {
    if (!current(s)) throw unavailable()
    const inflight = reads.get(s)
    if (inflight) return inflight
    const support = editor.support(s.address)
    if (!force && support === 'unsupported') return { status: 'unsupported' }
    const known = editor.view(s.address)
    if (!force && support === 'supported' && known) { if (publish) apply(s, known); return known }
    const request = ports.read(s.address).then(view => {
      if (!current(s)) throw unavailable()
      editor.observe(s.address, view)
      if (view.status === 'ok' && publish) apply(s, view)
      failures.delete(s)
      return view
    }).catch(error => {
      if (current(s)) {
        editor.observe(s.address, { version: 1, status: 'unavailable' })
        failures.set(s, error)
      }
      throw error
    }).finally(() => { if (reads.get(s) === request) reads.delete(s) })
    reads.set(s, request)
    return request
  }

  /**
   * 保存前的元信息读：一次暂时失败（超时 / 断连 / 5xx）不是结论，退避后再读一次；不重读的话这次保存
   * 直接判失败、之后再没人重试（#2450：采纳后零次自动保存）。只在同一安装代次内重试。
   */
  async function readForSave(s: BindingSession, force = false): Promise<ProjectFileRead> {
    for (let attempt = 0; ; attempt++) {
      try {
        return await read(s, force)
      } catch (error) {
        if (attempt >= retryDelays.length || !current(s) || !ports.retryable?.(error)) throw error
        await new Promise(resolve => setTimeout(resolve, retryDelays[attempt]))
        if (!current(s)) throw unavailable()
      }
    }
  }

  function capture(s: BindingSession): BindingWrite {
    return { session: s, capture: editor.capture(s.address) }
  }

  async function prepare(write: BindingWrite, revision: string | null, recovery?: ProjectFileRecovery) {
    const s = write.session
    let view = await readForSave(s)
    // A stale cached view is worth one forced re-read only when the server does claim a
    // different revision. `null` means "never recorded", which a re-read cannot change.
    if (view.status === 'ok' && view.edit.autosave_revision !== null && view.edit.autosave_revision !== revision) {
      view = await readForSave(s, true)
    }
    if (!current(s)) throw unavailable()
    if (view.status === 'unsupported') return undefined
    if (view.status !== 'ok') throw failures.get(s) ?? unavailable()
    // The disk writer supplies its actual base, never a freshly read replacement base.
    // `null` is **not** a mismatched base: the server has never recorded a body revision for
    // this slot (session state lost, slot written outside the API, first save after an
    // upgrade), so there is nothing for it to disagree with. The real proof is the writer's
    // `base_revision` against the slot bytes, enforced by the backend at PUT time; falling
    // through to the recovery CAS below is what makes that proof possible.
    // `known: false` is the exception: that metadata is already untrusted (a PUT that wrote R2 but
    // whose `commit_slot` failed leaves R1 + unknown forever), and refusing here would fail every
    // later autosave and manual retry even after I/O recovers. The recovery CAS below is safe: the
    // backend checks `base_revision` against the slot bytes' real revision (409 `external_change`
    // on mismatch) and `recovery.expected` against the view recomputed from those same bytes.
    if (view.edit.known && view.edit.autosave_revision !== null && view.edit.autosave_revision !== revision) throw unavailable()
    const base = editor.capture(s.address)
    // A read can establish the inherited axis after the snapshot was queued.
    let axis = write.capture.generation === 0 ? base.axis : write.capture.axis
    if (!view.edit.known && !recovery) {
      // The writer has verified this exact body revision. Upgrade legacy/failed metadata
      // with the existing recovery CAS rather than treating an unknown axis as clean.
      // Always start a fresh recovery branch, not only for a null axis: the backend answers
      // `superseded` (409 stale_write) when the incoming axis equals the row's axis or the named
      // file's synced axis, and a save without new edits after a failed `commit_slot` carries
      // exactly the axis the server already holds. The client cannot see `synced_axis`, so a
      // fresh axis is the only way to guarantee a distinct one; the cost is a conservative
      // `dirty` (never a false clean).
      editor.newRecoveryBranch(s.address)
      editor.markUserEdit(s.address)
      axis = editor.capture(s.address).axis
      recovery = { revision, expected: view }
    }
    write.capture = { ...write.capture, axis, base_axis: base.base_axis }
    return {
      projectFileEdit: { axis, base_axis: base.base_axis, base_revision: revision },
      ...(recovery ? { projectFileRecovery: recovery } : {}),
    }
  }

  function accepted(write: BindingWrite, result?: ProjectFileResult, publish = true): boolean {
    if (!current(write.session)) return false
    if (editor.support(write.session.address) === 'unsupported') return false
    if (!result || result.state === 'unavailable' || result.state === 'unconfirmed') {
      editor.observe(write.session.address, { version: 1, status: 'unavailable' })
      return false
    }
    if (!editor.accepted(write.capture, result)) return false
    if (publish && (result.state === 'accepted' || result.state === 'bound')) apply(write.session, result)
    if (result.state === 'bound' && pending.get(write.session)?.ticket.sequence === result.binding?.sequence) {
      pending.delete(write.session)
      confirmations.delete(write.session)
    }
    return true
  }

  async function reserve(s: BindingSession, name: string): Promise<BindingIntent | null> {
    const operation = (operations.get(s) ?? 0) + 1
    operations.set(s, operation)
    await cancelPending(s)
    if (operations.get(s) !== operation || !current(s) || !ports.active(s)) throw unavailable()
    const view = await read(s, true, false)
    if (!ports.active(s) || operations.get(s) !== operation) throw unavailable()
    if (view.status === 'unsupported') return null
    if (view.status !== 'ok' || !view.edit.known) throw unavailable()
    const write = capture(s)
    const result = await ports.reserve(s.address, view, name)
    if (result.state !== 'reserved') throw unavailable()
    const intent = { ...write, ticket: result.ticket }
    if (!current(s) || !ports.active(s) || operations.get(s) !== operation) {
      await ports.cancel(s.address, result.ticket.sequence)
      throw unavailable()
    }
    editor.reserved(s.address, result.ticket)
    pending.set(s, intent)
    return intent
  }

  async function confirm(intent: BindingIntent, revision: string): Promise<boolean> {
    const s = intent.session
    if (!current(s) || !ports.active(s) || pending.get(s) !== intent) return false
    confirmations.set(s, revision)
    const result = await ports.confirm(s.address, intent.ticket, revision)
    if (!current(s) || !ports.active(s) || pending.get(s) !== intent) return false
    const ok = accepted(intent, result)
    if (ok || result.state === 'superseded') {
      pending.delete(s)
      confirmations.delete(s)
    }
    return ok
  }

  async function cancelPending(s: BindingSession): Promise<void> {
    const intent = pending.get(s)
    if (!intent) return
    pending.delete(s)
    confirmations.delete(s)
    try { await ports.cancel(s.address, intent.ticket.sequence) }
    catch { /* A newer reservation supersedes this sequence on the server as well. */ }
  }

  async function cancel(s: BindingSession): Promise<void> {
    operations.set(s, (operations.get(s) ?? 0) + 1)
    await cancelPending(s)
  }

  return {
    install, read, capture, prepare, accepted, reserve, confirm, cancel,
    hasPending(s: BindingSession) { return pending.has(s) },
    async retry(s: BindingSession): Promise<boolean> {
      const intent = pending.get(s)
      const revision = confirmations.get(s)
      return intent && revision ? confirm(intent, revision) : !intent
    },
    rememberConfirmation(intent: BindingIntent, revision: string) {
      if (current(intent.session) && pending.get(intent.session) === intent) confirmations.set(intent.session, revision)
    },
    markEdited(s: BindingSession) { if (current(s)) editor.markUserEdit(s.address) },
    current,
    unsupported(s: BindingSession) { return editor.support(s.address) === 'unsupported' },
  }
}
