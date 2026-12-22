/**
 * T10：新前端 × 旧引擎的能力协商。旧端点不认识 `argv`，会静默无参数运行——所以带参数之前先问
 * `/api/version` 的 `features`；没有 `script-argv` 就当场拒绝，**一次运行请求都不发**。
 * 「旧引擎」是模拟的：`/api/version` 回一份没有 `features`（或缺这一项）的老形状。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  backendErrorMsg,
  createPreparationSession,
  ENGINE_CAPABILITY_MISSING,
  ENGINE_FEATURE_SCRIPT_ARGV,
  fetchEngineFeatures,
  fetchRuntimeStatus,
  forgetScriptAnswer,
  probeScript,
  resetEngineFeatures,
  updateScriptAnswer,
} from '@/lib/api'
import { formatMessage } from '@/i18n'
import { setCurrentProjectId } from '@/lib/session'

type Version = Record<string, unknown> | 'down' | 404

const fetchMock = vi.fn()
const runCalls = () =>
  fetchMock.mock.calls.filter(([url]) => !String(url).includes('/api/version')).length

function engine(version: Version) {
  fetchMock.mockImplementation(async (url: string) => {
    if (String(url).includes('/api/version')) {
      if (version === 'down') throw new TypeError('Failed to fetch')
      if (version === 404) return { ok: false, status: 404, json: async () => ({}) }
      return { ok: true, status: 200, json: async () => version }
    }
    return { ok: true, status: 200, json: async () => ({ registered: true }) }
  })
}

beforeEach(() => {
  fetchMock.mockReset()
  resetEngineFeatures()
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

describe('重连、失联和项目换代', () => {
  afterEach(() => { vi.useRealTimers(); setCurrentProjectId(null) })

  it('能力响应体一直挂起时一并释放等待者，恢复连接后只重查能力，不补跑用户脚本', async () => {
    vi.useFakeTimers()
    const res = Response.json({})
    res.json = () => new Promise(() => {})
    fetchMock.mockResolvedValueOnce(res)
    const failed = vi.fn()
    void probeScript('plot.py', undefined, { argv: ['x'] }).catch(failed)
    void fetchEngineFeatures().catch(failed)
    await vi.advanceTimersByTimeAsync(30_001)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(failed).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[0][1].signal.aborted).toBe(true)
    engine({ features: [ENGINE_FEATURE_SCRIPT_ARGV] })
    expect((await fetchEngineFeatures()).has(ENGINE_FEATURE_SCRIPT_ARGV)).toBe(true)
    expect(runCalls()).toBe(0)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('重连后旧能力成功不能授权旧请求，旧失败或清理也不能抹掉新一轮的能力', async () => {
    let release!: () => void
    engine({ features: [] })
    fetchMock.mockImplementationOnce(() => new Promise(resolve => {
      release = () => resolve(Response.json({ features: [ENGINE_FEATURE_SCRIPT_ARGV] }))
    }))
    const old = probeScript('plot.py', undefined, { argv: ['x'] })
    const rejected = expect(old).rejects.toMatchObject({ name: 'AbortError' })
    resetEngineFeatures()
    const fresh = fetchEngineFeatures()
    release()
    await rejected
    expect(await fetchEngineFeatures()).toBe(await fresh)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(runCalls()).toBe(0)
  })

  it('等待能力期间 A → B → A 不再发旧素材状态查询，能力仍能供新请求使用', async () => {
    setCurrentProjectId('A')
    engine({ features: [ENGINE_FEATURE_SCRIPT_ARGV] })
    const source = { script: 's.py', stem: 'F', run_config: 'rc_1' }
    const pending = fetchRuntimeStatus('runtime:s.py#F', source)
    setCurrentProjectId('B')
    setCurrentProjectId('A')
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    expect(runCalls()).toBe(0)
    await fetchRuntimeStatus('runtime:s.py#F', source)
    expect(runCalls()).toBe(1)
  })

  it('状态只读查询挂起后补读一次，保持素材来源和项目，迟到响应无法再发布', async () => {
    vi.useFakeTimers()
    setCurrentProjectId('active')
    const source = { script: 's.py', stem: 'F' }
    const id = 'runtime:s.py#F'
    const result = vi.fn()
    fetchMock.mockImplementationOnce(() => new Promise(() => {}))
      .mockResolvedValueOnce(Response.json({ id, cached: true }))
    void fetchRuntimeStatus(id, source).then(result, () => {})
    source.stem = 'wrong'
    await vi.advanceTimersByTimeAsync(30_001)
    expect(result).toHaveBeenCalledExactlyOnceWith({ id, cached: true })
    expect(runCalls()).toBe(2)
    const first = fetchMock.mock.calls[0][1]
    expect(first.signal.aborted).toBe(true)
    expect(JSON.parse(first.body).source.stem).toBe('F')
    expect(fetchMock.mock.calls[1][1].body).toBe(first.body)
    expect(fetchMock.mock.calls[1][0]).toBe(fetchMock.mock.calls[0][0])
  })
})

const OLD_ENGINES: [string, Version][] = [
  ['0.18 之前：没有 features', { build: 'index-a', version: '0.17.0' }],
  ['只有桌面壳那一项', { build: 'index-a', version: '0.18.0', features: ['desktop-remote-window'] }],
  ['更早：连 /api/version 都没有', 404],
]

describe('新前端连旧引擎', () => {
  it.each(OLD_ENGINES)('%s：带参数的试运行被拒绝，运行请求一次都没发', async (_name, version) => {
    engine(version)
    const err = await probeScript('plot.py', undefined, { argv: ['--freq', '2'] }).catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect((err as ApiError).body.code).toBe(ENGINE_CAPABILITY_MISSING)
    expect(runCalls()).toBe(0)
    // 界面说的是「升级」，不是「没带参数」
    expect(formatMessage(backendErrorMsg(err))).toContain('升级')
  })

  it.each(OLD_ENGINES)('%s：不带参数照旧运行（请求体与旧版逐字节相同）', async (_name, version) => {
    engine(version)
    await probeScript('plot.py')
    expect(runCalls()).toBe(1)
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/api/version'))).toBe(false)
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)?.[1]?.body))).toEqual({ script: 'plot.py' })
  })

  it('准备会话带参数也先问；按已知图（id）的会话不带参数，不问', async () => {
    engine({ version: '0.17.0' })
    const err = await createPreparationSession({ script: 's.py', argv: ['x'] }, null).catch((e) => e)
    expect((err as ApiError).body.code).toBe(ENGINE_CAPABILITY_MISSING)
    expect(runCalls()).toBe(0)
    await createPreparationSession({ id: 'runtime:s.py#fig' }, null)
    expect(runCalls()).toBe(1)
  })
})

describe('新前端连旧引擎：任何带运行配置引用的请求（r4221289208）', () => {
  const calls: [string, () => Promise<unknown>][] = [
    ['复跑 probe（run_config）', () => probeScript('plot.py', undefined, { run_config: 'rc_1' })],
    ['素材状态（source.run_config）', () => fetchRuntimeStatus('a', { script: 's.py', stem: 'F', run_config: 'rc_1' })],
    ['更新已记住答案（runConfig）', () => updateScriptAnswer('s.py', 0, 'x', 'rc_1')],
    ['忘记已记住答案（runConfig）', () => forgetScriptAnswer('s.py', 0, 'rc_1')],
  ]
  it.each(OLD_ENGINES.flatMap(([n, v]) => calls.map(([c, f]) => [`${n} / ${c}`, v, f] as const)))(
    '%s：以 engine_capability_missing 停下，一次请求都不发',
    async (_name, version, call) => {
      engine(version)
      const err = await call().catch((e) => e)
      expect(err).toBeInstanceOf(ApiError)
      expect((err as ApiError).body.code).toBe(ENGINE_CAPABILITY_MISSING)
      expect(runCalls()).toBe(0)
    },
  )

  it('run_config: null（明确不带参数）与无引用的请求照旧发出，不问能力', async () => {
    engine({ version: '0.17.0' })
    await probeScript('plot.py', undefined, { run_config: null })
    await fetchRuntimeStatus('a', { script: 's.py', stem: 'F' })
    await updateScriptAnswer('s.py', 0, 'x')
    expect(runCalls()).toBe(3)
  })

  it('新引擎：run_config 原样发出', async () => {
    engine({ features: [ENGINE_FEATURE_SCRIPT_ARGV] })
    await probeScript('plot.py', undefined, { run_config: 'rc_1' })
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)?.[1]?.body))).toEqual({ script: 'plot.py', run_config: 'rc_1' })
  })
})

describe('新前端连新引擎', () => {
  it('宣告了 script-argv：参数原样发出，一个标签页只问一次', async () => {
    engine({ version: '0.19.0', features: ['desktop-remote-window', ENGINE_FEATURE_SCRIPT_ARGV] })
    await probeScript('plot.py', undefined, { argv: ['', '中文'] })
    await probeScript('plot.py', undefined, { argv: ['--n', '3'] })
    const versionCalls = fetchMock.mock.calls.filter(([url]) => String(url).includes('/api/version'))
    expect(versionCalls).toHaveLength(1)
    expect(runCalls()).toBe(2)
    expect(JSON.parse(String(fetchMock.mock.calls.at(-1)?.[1]?.body))).toEqual({
      script: 'plot.py',
      argv: ['--n', '3'],
    })
  })

  it('问能力时网络断了：不缓存「什么都不会」，也不发运行请求', async () => {
    engine('down')
    await expect(probeScript('plot.py', undefined, { argv: ['x'] })).rejects.toThrow()
    expect(runCalls()).toBe(0)
    engine({ features: [ENGINE_FEATURE_SCRIPT_ARGV] })
    expect((await fetchEngineFeatures()).has(ENGINE_FEATURE_SCRIPT_ARGV)).toBe(true)
  })
})

describe('/api/version 暂时失败后允许重试（Codex #818 r4221135447）', () => {
  it('第一次 503、第二次 200：第二次拿到真实特性集，而不是缓存的空集', async () => {
    let calls = 0
    fetchMock.mockImplementation(async () => {
      calls += 1
      if (calls === 1) return { ok: false, status: 503, json: async () => ({}) }
      return { ok: true, status: 200, json: async () => ({ features: [ENGINE_FEATURE_SCRIPT_ARGV] }) }
    })
    await expect(fetchEngineFeatures()).rejects.toThrow()
    const features = await fetchEngineFeatures()
    expect(features.has(ENGINE_FEATURE_SCRIPT_ARGV)).toBe(true)
    expect(calls).toBe(2)
  })
})
