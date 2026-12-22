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

it('首开的清单换一次连接，晚到的旧错误无效，后续刷新不复用这次机会', async () => {
  vi.useFakeTimers()
  setCurrentProjectId('A')
  const recover = vi.fn()
  setNoProjectHandler(recover)
  armNoProjectRecovery({ startup: true })
  let giveError!: (value: unknown) => void
  const old = new Promise(resolve => { giveError = resolve })
  const first = Response.json({}, { status: 409 })
  first.json = () => old
  const request = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(first)
    .mockResolvedValueOnce(Response.json({ panels: [], figures_dir: 'A' }))
    .mockImplementationOnce(() => new Promise(() => {}))
  vi.stubGlobal('fetch', request)
  const pending = fetchPanels()
  await vi.advanceTimersByTimeAsync(1_999)
  expect(request).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(request).toHaveBeenCalledTimes(2)
  expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true)
  expect(request.mock.calls[1][0]).toBe(request.mock.calls[0][0])
  await expect(pending).resolves.toMatchObject({ figures_dir: 'A' })
  giveError({ code: 'no_project' })
  await vi.advanceTimersByTimeAsync(0)
  expect(recover).not.toHaveBeenCalled()
  const normal = expect(fetchPanels()).rejects.toThrow('project_file_timeout')
  await vi.advanceTimersByTimeAsync(29_999)
  expect(request.mock.calls[2][1]?.signal?.aborted).toBe(false)
  await vi.advanceTimersByTimeAsync(1)
  await normal
  expect(request).toHaveBeenCalledTimes(3)
  expect(vi.getTimerCount()).toBe(0)
})

it('两次都没回音时共享原来的时限，不反复排到队尾', async () => {
  vi.useFakeTimers()
  setCurrentProjectId('A')
  armNoProjectRecovery({ startup: true })
  const request = vi.fn<typeof fetch>(() => new Promise(() => {}))
  vi.stubGlobal('fetch', request)
  const results: unknown[] = []
  const pending = fetchLayoutSessionResult('A').then(result => results.push(result))
  await vi.advanceTimersByTimeAsync(29_999)
  expect(request).toHaveBeenCalledTimes(2)
  expect(results).toEqual([])
  await vi.advanceTimersByTimeAsync(1)
  expect(results).toEqual([unavailable])
  await pending
  expect(request.mock.calls.every(([, init]) => init?.signal?.aborted)).toBe(true)
  expect(vi.getTimerCount()).toBe(0)
})

it.each(['A-B-A', 'reopen', 'no_project', 'expired'])('首次清单 %s 后不再发下一次', async kind => {
  vi.useFakeTimers()
  setCurrentProjectId('A')
  setNoProjectHandler(vi.fn())
  armNoProjectRecovery({ startup: true })
  const request = vi.fn<typeof fetch>(() => new Promise(() => {}))
  vi.stubGlobal('fetch', request)
  if (kind === 'expired') await vi.advanceTimersByTimeAsync(15_001)
  const outcome = expect(fetchPanels()).rejects.toThrow()
  if (kind === 'A-B-A') {
    setCurrentProjectId('B')
    setCurrentProjectId('A')
  }
  if (kind === 'reopen') armNoProjectRecovery({ startup: true })
  if (kind === 'no_project') {
    request.mockResolvedValueOnce(Response.json({ code: 'no_project' }, { status: 409 }))
    expect(await fetchLayoutSessionResult('A')).toEqual({ kind: 'unavailable', status: 409 })
  }
  await vi.advanceTimersByTimeAsync(kind === 'expired' ? 30_000 : 2_000)
  expect(request).toHaveBeenCalledTimes(kind === 'no_project' ? 2 : 1)
  await outcome
  expect(vi.getTimerCount()).toBe(0)
})

it.each([401, 403, 409, 503])('首读 HTTP %i 仍交由调用方判断，不算连接无响应', async status => {
  vi.useFakeTimers()
  setCurrentProjectId('A')
  armNoProjectRecovery({ startup: true })
  const get = vi.fn(async () => Response.json({}, { status }))
  vi.stubGlobal('fetch', get)
  expect(await fetchLayoutSessionResult()).toEqual({ kind: 'unavailable', status })
  await vi.advanceTimersByTimeAsync(30_000)
  expect(get).toHaveBeenCalledTimes(1)
  expect(vi.getTimerCount()).toBe(0)
})
