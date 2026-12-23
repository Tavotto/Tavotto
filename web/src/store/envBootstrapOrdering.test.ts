import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { resetBootstrapForTests, useEnvStore } from './envStore'

const store = useEnvStore.getState
const snapshot = (boot: string, attempt: number, state: string) => ({
  boot, attempt, state, error: null, log: `${boot}/${attempt}/${state}`,
})
const respond = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const posts: ((r: Response) => void)[] = []
const reads: ((r: Response) => void)[] = []

beforeEach(() => {
  resetBootstrapForTests()
  useEnvStore.setState({ env: null, installing: false, log: '' })
  reads.length = posts.length = 0
  vi.stubGlobal('fetch', (url: string) => {
    if (!String(url).includes('/api/engine/environment')) return Promise.resolve(respond({}))
    const queue = String(url).includes('/install') ? posts : reads
    return new Promise<Response>((resolve) => queue.push(resolve))
  })
})

afterEach(() => {
  for (const resolve of [...reads, ...posts]) resolve(respond({}, 503))
  resetBootstrapForTests()
  vi.unstubAllGlobals()
})

it('第一次状态是 idle 也能认出进程，重启后拒绝已退出进程的事件', async () => {
  const initial = store().refresh()
  reads.shift()!(respond({ ok: false, ...snapshot('old', 0, 'idle') }))
  await initial
  store().onProgress(snapshot('new', 1, 'running'))
  store().onProgress(snapshot('old', 9, 'failed'))
  expect(store().installing).toBe(true)
  expect(store().log).toBe('new/1/running')
  expect(reads).toHaveLength(0)
})

it('旧进程的 GET 晚到，不能改掉新进程的进度或把旧 Python 画回去', async () => {
  store().onProgress(snapshot('old', 1, 'running'))
  const delayed = store().refresh()
  store().onProgress(snapshot('new', 1, 'running'))
  reads.shift()!(respond({ ok: true, python: 'old-only', ...snapshot('old', 1, 'done') }))
  await delayed
  expect(store().env?.python).not.toBe('old-only')
  expect(store().installing).toBe(true)
  expect(store().log).toBe('new/1/running')
})

it('同一进程的旧 GET 不能把已经完成的安装显示成缺环境', async () => {
  const first = store().refresh()
  reads.shift()!(respond({ ok: true, python: 'right', ...snapshot('same', 2, 'done') }))
  await first
  const stale = store().refresh()
  reads.shift()!(respond({ ok: false, python: null, ...snapshot('same', 2, 'running') }))
  await stale
  expect(store().env?.python).toBe('right')
  expect(store().installing).toBe(false)
})

it.each([200, 400])('第一轮安装的 POST 迟到（%i）不会结算第二次点击', async (status) => {
  const first = store().install()
  const old = posts.shift()!
  store().onProgress(snapshot('process', 1, 'failed'))
  const second = store().install()
  expect(posts).toHaveLength(1)
  old(respond({ ...snapshot('process', 1, 'running'), error: 'stale' }, status))
  await first
  expect(store().installing).toBe(true)
  expect(store().log).toBe('')
  posts.shift()!(respond(snapshot('process', 2, 'running')))
  await second
  expect(store().installing).toBe(true)
  expect(store().log).toBe('process/2/running')
})

it('POST 响应丢失，已收到的运行进度不能被请求错误抹去', async () => {
  const pending = store().install()
  store().onProgress(snapshot('process', 1, 'running'))
  posts.shift()!(respond({ error: 'late failure' }, 503))
  await pending
  expect(store().installing).toBe(true)
  expect(store().log).toBe('process/1/running')
})

it('POST 先报完成也刷新一次环境，之后同一终态事件不重复读取', async () => {
  const pending = store().install()
  const done = snapshot('process', 1, 'done')
  posts.shift()!(respond({ started: true, ...done }))
  await pending
  store().onProgress(done)
  expect(store().installing).toBe(false)
  expect(reads).toHaveLength(1)
  reads.shift()!(respond({ ...done, ok: true, python: 'working' }))
  await vi.waitFor(() => expect(store().env?.python).toBe('working'))
  expect(reads).toHaveLength(0)
})

it('刚好已经可用的安装回复仍要更新环境，不继续显示缺少 Python', async () => {
  const pending = store().install()
  posts.shift()!(respond({ ok: true, python: 'working', ...snapshot('process', 0, 'idle') }))
  await pending
  expect(store().installing).toBe(false)
  expect(reads).toHaveLength(1)
  reads.shift()!(respond({ ok: true, python: 'working', ...snapshot('process', 0, 'idle') }))
  await vi.waitFor(() => expect(store().env?.python).toBe('working'))
})

it('服务端回了较早的安装身份，当前点击不能永久处于待定', async () => {
  const failed = store().refresh()
  reads.shift()!(respond({ ok: false, ...snapshot('same', 3, 'failed') }))
  await failed
  const current = store().install()
  posts.shift()!(respond(snapshot('same', 2, 'running')))
  await current
  expect(store().installing).toBe(false)
  expect(reads).toHaveLength(1)
})

it('初始查询还在飞时收到第一个新进程事件，旧安装回包不能重新认领进度', async () => {
  const pending = store().install()
  store().onProgress(snapshot('new', 1, 'running'))
  posts.shift()!(respond(snapshot('old', 9, 'failed')))
  await pending
  expect(store().installing).toBe(true)
  expect(store().log).toBe('new/1/running')
})

it('第一次查询还没有认领进程时也拒绝晚到的旧身份', async () => {
  const delayed = store().refresh()
  store().onProgress(snapshot('new', 1, 'running'))
  reads.shift()!(respond({ ok: true, python: 'old-only', ...snapshot('old', 9, 'done') }))
  await delayed
  expect(store().installing).toBe(true)
  expect(store().env?.python).not.toBe('old-only')
})

it('当次启动的终态已经通过事件到达，迟到的响应只触发一次完整查询', async () => {
  const pending = store().install()
  const done = snapshot('same', 1, 'done')
  store().onProgress(done)
  posts.shift()!(respond({ started: true, ...done }))
  await pending
  expect(reads).toHaveLength(1)
  reads.shift()!(respond({ ok: true, python: 'done', ...done }))
  await vi.waitFor(() => expect(store().env?.python).toBe('done'))
  expect(reads).toHaveLength(0)
})
