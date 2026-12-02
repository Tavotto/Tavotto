import { describe, expect, it, vi } from 'vitest'
import { createProjectFileCoordinator } from './projectFileCoordinator'
import type { ProjectFileView } from './projectFileSession'

const view = (): ProjectFileView => ({
  version: 1, status: 'ok', intent_sequence: 0, binding: null,
  edit: { known: true, axis: null, autosave_revision: null },
})
const address = { projectId: 'project_A', documentId: 'document_A' }
function setup() {
  const apply = vi.fn()
  const read = vi.fn(async () => view())
  const cancel = vi.fn(async () => ({ state: 'cancelled' }))
  const reserve = vi.fn(async (_address, v: ProjectFileView, name: string) => ({
    state: 'reserved' as const,
    ticket: { sequence: 1, binding_sequence: 0, name, file: `tavottofile/${name}.json`,
      autosave_revision: v.edit.autosave_revision, axis: v.edit.axis },
  }))
  const confirm = vi.fn(async () => ({ ...view(), state: 'bound' as const, intent_sequence: 1 }))
  const active = vi.fn(() => true)
  const coordinator = createProjectFileCoordinator({ read, reserve, confirm, cancel, apply, active })
  const session = coordinator.install(address, 1)
  return { coordinator, session, read, apply, cancel, reserve, confirm, active }
}

describe('production binding coordination', () => {
  it('preserves edits made after the submitted snapshot', async () => {
    const { coordinator: c, session: s, apply } = setup()
    await c.read(s)
    c.markEdited(s)
    const write = c.capture(s)
    const opts = await c.prepare(write, null)
    c.markEdited(s)
    expect(c.accepted(write, {
      ...view(), state: 'bound', intent_sequence: 1,
      edit: { known: true, axis: opts!.projectFileEdit.axis, autosave_revision: 'saved' },
      binding: { sequence: 1, name: 'A', file: 'tavottofile/A.json', revision: 'named', dirty: false },
    })).toBe(true)
    expect(apply.mock.lastCall![1].dirty).toBe(true)
    expect(c.capture(s).capture.axis).not.toEqual(opts!.projectFileEdit.axis)
  })

  it('rejects a late confirmation after reloading the same document', async () => {
    const { coordinator: c, session: s, confirm, apply } = setup()
    let release!: (value: Awaited<ReturnType<typeof confirm>>) => void
    confirm.mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
    const intent = await c.reserve(s, 'A')
    const confirmation = c.confirm(intent!, 'named')
    c.install(address, 2)
    release({ ...view(), state: 'bound', intent_sequence: 1,
      binding: { sequence: 1, name: 'A', file: 'A', revision: 'named', dirty: false } })
    expect(await confirmation).toBe(false)
    expect(apply).not.toHaveBeenCalled()
  })

  it('cancels a reservation that completes after switching projects', async () => {
    const { coordinator: c, session: s, reserve, cancel, active } = setup()
    const original = reserve.getMockImplementation()!
    reserve.mockImplementationOnce(async (...args) => {
      active.mockReturnValue(false)
      return original(...args)
    })
    await expect(c.reserve(s, 'A')).rejects.toThrow()
    expect(cancel).toHaveBeenCalledWith(address, 1)
  })

  it('does not replace the writer base with an external slot revision', async () => {
    const { coordinator: c, session: s, read } = setup()
    read.mockResolvedValue({ ...view(), edit: { known: true, axis: null, autosave_revision: 'external' } })
    await expect(c.prepare(c.capture(s), 'original')).rejects.toThrow()
  })

  // Codex P1（#2450）：槽位 PUT 写成 R2 但 `commit_slot` 没把元信息落下，写盘方已前进到 R2，
  // 元信息 GET 却一直是 R1 且 known:false。此前守卫在构造恢复 CAS 之前就抛，之后每次自动保存与
  // 手动重试都失败，即使底层 I/O 已恢复。元信息本来就不可信（known:false）时，让写盘方核验过的
  // 修订走恢复 CAS：后端用槽位实际字节的 revision 核 base_revision 与 expected（app.py PUT +
  // layoutsession._prepare_project_file_edit），对不上一律 409，不会静默覆盖。
  it('stale unknown metadata is repaired through the recovery CAS, with the writer base kept', async () => {
    const { coordinator: c, session: s, read } = setup()
    const stale = { ...view(), edit: { known: false, axis: null, autosave_revision: 'R1' } }
    read.mockResolvedValue(stale)
    const prepared = await c.prepare(c.capture(s), 'R2')
    expect(prepared).toBeDefined()
    expect(prepared!.projectFileEdit.base_revision).toBe('R2')
    expect(prepared!.projectFileRecovery).toEqual({ revision: 'R2', expected: stale })
  })

  it('retains an unsuccessful confirmation for a metadata-only retry', async () => {
    const { coordinator: c, session: s, confirm, reserve } = setup()
    const intent = await c.reserve(s, 'A')
    confirm.mockRejectedValueOnce(new Error('offline'))
    await expect(c.confirm(intent!, 'named')).rejects.toThrow('offline')
    expect(await c.confirm(intent!, 'named')).toBe(true)
    expect(reserve).toHaveBeenCalledTimes(1)
    expect(confirm).toHaveBeenCalledTimes(2)
  })

  it('does not turn a legacy backend into a metadata failure when its PUT has no binding receipt', async () => {
    const { coordinator: c, session: s, read } = setup()
    read.mockResolvedValue({ status: 'unsupported' } as never)
    const write = c.capture(s)
    expect(await c.prepare(write, null)).toBeUndefined()
    c.accepted(write)
    expect(c.unsupported(s)).toBe(true)
    expect(await c.prepare(c.capture(s), 'saved')).toBeUndefined()
  })

  it('rejects an old write resumed after the same address was reinstalled', async () => {
    const { coordinator: c, session: s } = setup()
    await c.read(s)
    const preparing = c.prepare(c.capture(s), null)
    c.install(address, 2)
    await expect(preparing).rejects.toThrow('project_file_unavailable')
  })

  it('uses the verified body and actual server view to recover legacy metadata', async () => {
    const { coordinator: c, session: s, read } = setup()
    const legacy = { ...view(), edit: { known: false, axis: null, autosave_revision: 'legacy' } }
    read.mockResolvedValue(legacy)
    const prepared = await c.prepare(c.capture(s), 'legacy')
    expect(prepared?.projectFileEdit.axis).not.toBeNull()
    expect(prepared?.projectFileRecovery).toEqual({ revision: 'legacy', expected: legacy })
  })

  // Codex P1（#2450 复核）：会话已产生并保存过用户编辑，之后一次没有新编辑的 PUT（再次 ⌘S / 派生同步）
  // 写成 R2 但 commit_slot 失败。本机轴仍等于服务端 R1 留下的非空轴；后端 `_prepare_project_file_edit`
  // 对 `incoming == row["axis"]` 回 superseded（409 stale_write），writer 进 conflict、之后的新编辑也不再写盘。
  // 恢复 CAS 必须带一根与旧轴不同的新恢复轴，不能只在轴为空时才新建。
  it('known:false recovery never reuses the axis the server already holds', async () => {
    const { coordinator: c, session: s, read } = setup()
    c.markEdited(s)
    const held = c.capture(s).capture.axis
    expect(held).not.toBeNull()
    const stale = { ...view(), edit: { known: false, axis: held, autosave_revision: 'R1' } }
    read.mockResolvedValue(stale)
    const prepared = await c.prepare(c.capture(s), 'R2')
    expect(prepared!.projectFileRecovery).toEqual({ revision: 'R2', expected: stale })
    expect(prepared!.projectFileEdit.axis).not.toBeNull()
    expect(prepared!.projectFileEdit.axis).not.toEqual(held)
  })

  // 2026-12-01 CI：`savefig-frame-migration` 把槽位直接写进数据目录（不经 API），会话里
  // 从没记过这个槽位，于是服务端回 `autosave_revision: null`，客户端手上却有真实 hash。
  // 把「没记过」当成「记着别的修订号」会在这里抛错，PUT 一条都发不出去 → ⌘S 停在 saving。
  // 服务端没记过就没有可对不上的基线；真正的证明是写入时 `base_revision` 对槽位字节的核对。
  it('a slot the server has never recorded is not a mismatched base', async () => {
    const { coordinator: c, session: s, read } = setup()
    const unrecorded = { ...view(), edit: { known: false, axis: null, autosave_revision: null } }
    read.mockResolvedValue(unrecorded)
    const prepared = await c.prepare(c.capture(s), 'r-from-writer')
    expect(prepared).toBeDefined()
    expect(prepared!.projectFileEdit.base_revision).toBe('r-from-writer')
    // 仍走恢复 CAS：补元数据要靠它，不是当成干净基线静默通过
    expect(prepared!.projectFileRecovery).toEqual({ revision: 'r-from-writer', expected: unrecorded })
  })

  it('does not publish the previous target while reserving an explicit open', async () => {
    const { coordinator: c, session: s, read, apply } = setup()
    read.mockResolvedValue({ ...view(), binding: { sequence: 1, name: 'previous', file: 'previous.json', revision: 'old', dirty: false } })
    await c.reserve(s, 'opened')
    expect(apply).not.toHaveBeenCalled()
  })

  it('cancels an older reservation returned after a newer save-as intent', async () => {
    const { coordinator: c, session: s, reserve, cancel } = setup()
    const implementation = reserve.getMockImplementation()!
    let entered!: () => void
    const started = new Promise<void>(resolve => { entered = resolve })
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    reserve.mockImplementationOnce(async (...args) => {
      entered()
      await gate
      return implementation(...args)
    })
    const older = c.reserve(s, 'A')
    const rejected = expect(older).rejects.toThrow()
    await started
    reserve.mockImplementationOnce(async (...args) => {
      const result = await implementation(...args)
      return { ...result, ticket: { ...result.ticket, sequence: 2 } }
    })
    const newer = await c.reserve(s, 'B')
    release()
    await rejected
    expect(newer?.ticket.sequence).toBe(2)
    expect(cancel).toHaveBeenCalledWith(address, 1)
    expect(c.hasPending(s)).toBe(true)
  })
})

describe('保存前的元信息读：暂时失败退避重读', () => {
  const ports = (read: () => Promise<ProjectFileView>, retryable: (e: unknown) => boolean) => createProjectFileCoordinator({
    read, retryable, retryDelays: [1, 1, 1],
    reserve: vi.fn(), confirm: vi.fn(), cancel: vi.fn(async () => ({})), apply: vi.fn(), active: () => true,
  })

  it('读超时一次后重读成功，这次保存照常带上元信息（不直接判失败）', async () => {
    const read = vi.fn<() => Promise<ProjectFileView>>()
      .mockRejectedValueOnce(new Error('project_file_timeout'))
      .mockResolvedValue(view())
    const c = ports(read, e => e instanceof Error && e.message === 'project_file_timeout')
    const s = c.install(address, 1)
    const opts = await c.prepare(c.capture(s), null)
    expect(read).toHaveBeenCalledTimes(2)
    expect(opts?.projectFileEdit).toBeDefined()
  })

  it('不是暂时的失败不重试；重试用尽仍失败就照旧抛出', async () => {
    const fatal = vi.fn<() => Promise<ProjectFileView>>().mockRejectedValue(new Error('bad_request'))
    const c1 = ports(fatal, () => false)
    await expect(c1.prepare(c1.capture(c1.install(address, 1)), null)).rejects.toThrow('bad_request')
    expect(fatal).toHaveBeenCalledTimes(1)

    const slow = vi.fn<() => Promise<ProjectFileView>>().mockRejectedValue(new Error('project_file_timeout'))
    const c2 = ports(slow, () => true)
    await expect(c2.prepare(c2.capture(c2.install(address, 1)), null)).rejects.toThrow('project_file_timeout')
    expect(slow).toHaveBeenCalledTimes(4)
  })

  it('等待期间文档换了一代就不再重读', async () => {
    let c!: ReturnType<typeof ports>
    const read = vi.fn<() => Promise<ProjectFileView>>().mockImplementation(async () => {
      c.install(address, 2)
      throw new Error('project_file_timeout')
    })
    c = ports(read, () => true)
    const s = c.install(address, 1)
    await expect(c.prepare(c.capture(s), null)).rejects.toThrow()
    expect(read).toHaveBeenCalledTimes(1)
  })
})
