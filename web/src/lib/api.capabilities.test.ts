import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchAiCapabilities } from './api'
import { currentProjectId, setCurrentProjectId } from './session'

const originalProject = currentProjectId()
afterEach(() => {
  vi.unstubAllGlobals()
  setCurrentProjectId(originalProject)
})

function serve() {
  let index = 0
  const request = vi.fn(async (_url: string) => Response.json({ checked_at_ms: ++index }))
  vi.stubGlobal('fetch', request)
  return request
}

describe('concurrent capability reads during mount', () => {
  it('shares only synchronous reads, even if the earlier server probe has not finished', async () => {
    const request = serve()
    const first = fetchAiCapabilities()
    const flag = fetchAiCapabilities(false)
    await Promise.resolve()
    const later = fetchAiCapabilities()
    expect(request).toHaveBeenCalledTimes(2)
    expect((await Promise.all([first, flag, later])).map(c => c.checked_at_ms)).toEqual([1, 1, 2])
  })

  it('never folds an explicit recheck or a read after it into an older request', async () => {
    const request = serve()
    setCurrentProjectId(null)
    const values = await Promise.all([
      fetchAiCapabilities(), fetchAiCapabilities(true), fetchAiCapabilities(true),
      fetchAiCapabilities(), fetchAiCapabilities(),
    ])
    expect(request.mock.calls.map(c => c[0])).toEqual([
      '/api/ai/capabilities', '/api/ai/capabilities?refresh=1',
      '/api/ai/capabilities?refresh=1', '/api/ai/capabilities',
    ])
    expect(values.map(c => c.checked_at_ms)).toEqual([1, 2, 3, 4, 4])
  })

  it('respects project headers and even a synchronous A to B to A switch', async () => {
    const request = serve()
    setCurrentProjectId('a')
    const before = fetchAiCapabilities()
    setCurrentProjectId('b')
    setCurrentProjectId('a')
    const after = fetchAiCapabilities()
    setCurrentProjectId('b')
    const other = fetchAiCapabilities()
    const values = await Promise.all([before, after, other])
    expect(request.mock.calls.map(c => c[0])).toEqual([
      '/api/ai/capabilities?pj=a', '/api/ai/capabilities?pj=a', '/api/ai/capabilities?pj=b',
    ])
    expect(values.map(c => c.checked_at_ms)).toEqual([1, 2, 3])
  })

  it('reports a failed probe to both callers and allows a new attempt', async () => {
    const request = serve()
    request.mockRejectedValueOnce(new Error('offline'))
    const results = await Promise.allSettled([fetchAiCapabilities(), fetchAiCapabilities()])
    expect(results.map(r => r.status)).toEqual(['rejected', 'rejected'])
    expect((await fetchAiCapabilities()).checked_at_ms).toBe(1)
    expect(request).toHaveBeenCalledTimes(2)
  })
})
