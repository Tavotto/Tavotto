import { afterEach, expect, it, vi } from 'vitest'
import {
  armNoProjectRecovery, fetchLayoutOwnerEvidence, fetchLayoutSessionResult, fetchPanels,
  fetchProjectHistory, fetchRecoveryCandidates, fetchRuntimeAssets, probeAutosave, setNoProjectHandler,
} from './api'
import { setCurrentProjectId } from './session'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  setNoProjectHandler(null)
  setCurrentProjectId(null)
})

// GET 可以根本不回，也可能已经有 HTTP 状态、一直不回内容。后者还要检查迟到的 409
// 不能把已重试成功的同一个项目送回选择页。替身故意不响应 abort。
const unavailable = { kind: 'unavailable', status: null }
const cases = [
  ['素材', () => fetchPanels(), 'rejected'],
  ['运行时图', () => fetchRuntimeAssets(), 'rejected'],
  ['上次文档', () => fetchLayoutSessionResult('A'), unavailable],
  ['归属', () => fetchLayoutOwnerEvidence('doc', 'A'), 'unavailable'],
  ['槽位发现', () => fetchRecoveryCandidates('project', 'A'), 'unavailable'],
  ['项目历史', () => fetchProjectHistory('A'), 'unavailable'],
  ['自动保存槽位探测', () => probeAutosave('doc', 'A'), unavailable],
] as const

for (const [name, read, expected] of cases) {
  it.each(['connection', 'body', 'no_project'] as const)(`${name} %s 迟到时结束等待，只把真正的 409 交给项目恢复`, async stage => {
    vi.useFakeTimers()
    const recover = vi.fn()
    setCurrentProjectId('A')
    setNoProjectHandler(recover)
    armNoProjectRecovery()
    let finish!: () => void
    const blocked = new Promise<void>(done => { finish = done })
    const fromServer = vi.fn(async (_url: unknown, _init: RequestInit) => {
      if (stage === 'connection') await blocked
      const response = Response.json({ code: 'no_project' }, { status: stage === 'body' ? 200 : 409 })
      const json = response.json.bind(response)
      response.json = async () => {
        if (stage !== 'connection') await blocked
        return json()
      }
      return response
    })
    vi.stubGlobal('fetch', fromServer)
    const results: unknown[] = []
    const settled = read().then(value => results.push(value), () => results.push('rejected'))
    await vi.advanceTimersByTimeAsync(29_999)
    expect(results).toEqual([])
    await vi.advanceTimersByTimeAsync(1)
    expect(results).toEqual([expected])
    expect(fromServer).toHaveBeenCalledTimes(1)
    const [, init] = fromServer.mock.calls[0]
    expect(init?.method ?? 'GET').toBe('GET')
    expect(init.signal?.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
    finish()
    await settled
    await vi.advanceTimersByTimeAsync(0)
    expect(recover).not.toHaveBeenCalled()
    await read().catch(() => {})
    expect(recover).toHaveBeenCalledTimes(stage === 'body' ? 0 : 1)
    expect(vi.getTimerCount()).toBe(0)
  })
}
