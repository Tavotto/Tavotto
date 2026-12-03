import { afterEach, expect, it, vi } from 'vitest'
import { ApiError, armNoProjectRecovery, cancelProjectFile, confirmProjectFile, fetchProjectFile, reserveProjectFile, setNoProjectHandler } from './api'
import { setCurrentProjectId } from './session'

afterEach(() => {
  vi.unstubAllGlobals()
  setNoProjectHandler(null)
  setCurrentProjectId(null)
})

it.each(['read', 'reserve', 'confirm', 'cancel'] as const)('%s 的旧元信息错误不能把 A→B→A 的窗口踢回选择器', async (operation) => {
  setCurrentProjectId('A')
  const recover = vi.fn()
  setNoProjectHandler(recover)
  armNoProjectRecovery()
  let finish!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(resolve => { finish = resolve })))
  const pending = operation === 'read' ? fetchProjectFile('old-document', 'A')
    : operation === 'reserve' ? reserveProjectFile('old-document', 'A', { name: 'old', autosave_revision: null, axis: null, expected_binding_sequence: null })
    : operation === 'confirm' ? confirmProjectFile('old-document', 'A', { name: 'old', intent_sequence: 1, revision: 'r1' })
    : cancelProjectFile('old-document', 'A', 1)
  const rejected = expect(pending).rejects.toBeInstanceOf(ApiError)
  setCurrentProjectId('B')
  setCurrentProjectId('A')
  finish(new Response(JSON.stringify({ code: 'no_project' }), { status: 409 }))
  await rejected
  expect(recover).not.toHaveBeenCalled()
})
