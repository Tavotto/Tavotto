/**
 * 准备会话的前端持有者（T09，ADR 0116）：只保存报告投影、参数快照、订阅与网络状态。
 *
 * 看护的几条界线：
 *   * 参数草稿在**打开那一刻**取拷贝（之后改草稿不动这份会话；改了才提示按新参数检查）；
 *   * 同一会话里修订 / 观察序号只许前进，旧会话 id 的迟到回包不把重建过的会话换回去；
 *   * A → B → A：换代之后的迟到回包不落地；
 *   * 动作只交后端生成的 id + 看到的修订（依赖授权回显影响摘要）；被拒（409）只说一句、重读报告，**不重发、不运行**；
 *   * 应用重启（旧会话 404 `unknown_or_restarted`）：只重建**检查**会话，不认领 run；
 *   * 网络看门狗只改连接事实：取报告超时 → `connection: lost`，phase 原样，补拉成功即恢复，绝不标失败、不重提交；
 *   * 关面板不取消；切项目不取消（零请求）；环境 / 数据有了答案只 `recheck`，不运行。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createPreparationSession: vi.fn(),
  fetchPreparationSession: vi.fn(),
  actOnPreparationSession: vi.fn(),
  fetchEngineEnvironment: vi.fn().mockResolvedValue({}),
}))

import {
  actOnPreparationSession,
  ApiError,
  createPreparationSession,
  fetchPreparationSession,
  type FigureSnapshotInvalidation,
  type PreparationAction,
  type PreparationReport,
} from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import {
  __setPreparationTimingForTests,
  draftDiffers,
  scriptTarget,
  useProjectPreparationStore,
} from './projectPreparationStore'
import { useEnvStore } from './envStore'
import { useScriptArgvStore } from './scriptArgvStore'
import { useUiStore } from './uiStore'
import { registerFigureExecutionConsumer } from '@/lib/figureExecutionEvents'
import { prepView } from '@/lib/preparationText'

// These tests cover entry admission; replay deduplication belongs to the snapshot coordinator.
vi.mock('./figureSnapshotInvalidation', () => ({}))
const acceptedExecution = vi.fn()

const mockCreate = vi.mocked(createPreparationSession)
const mockGet = vi.mocked(fetchPreparationSession)
const mockAct = vi.mocked(actOnPreparationSession)

const action = (kind: PreparationAction['kind'], over: Partial<PreparationAction> = {}): PreparationAction => ({
  id: `act-${kind}`,
  kind,
  config_revision: 1,
  impact: { executes_user_script: kind === 'run', installs_packages: false, changes_environment: false, writes_to_project: [] },
  ...over,
})

export const prepReport = (over: Partial<PreparationReport> = {}): PreparationReport => ({
  session_version: 1,
  session_id: 'psess-1',
  project_id: 'pj-a',
  target: { kind: 'script', script: 'plot.py', entry: '__main__', asset_id: null, stem: null },
  config_revision: 1,
  observation_seq: 1,
  phase: 'ready_to_run',
  outcome: { kind: 'pending' },
  facts: { execution_finished: null, figure_captured: null },
  checks: [{ id: 'target', status: 'ok' }],
  requirements: [],
  actions: [action('run'), action('recheck')],
  provider: { plan_id: 'prep-plan', attempt_id: null, attempts: 0, dependency: null },
  runtime_input: null,
  captured: [],
  result: null,
  ...over,
})

const flush = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve()
  await new Promise((r) => setTimeout(r, 0))
}

const KEY = 'script:plot.py'
const entry = () => useProjectPreparationStore.getState().entries[KEY]
const prepViewState = () => prepView(entry(), { argsChanged: false, editReady: false, missingArgs: null }).state

beforeEach(() => {
  vi.useRealTimers()
  mockCreate.mockReset()
  mockGet.mockReset()
  mockAct.mockReset()
  acceptedExecution.mockClear()
  registerFigureExecutionConsumer(acceptedExecution)
  __setPreparationTimingForTests({ requestTimeoutMs: 15_000, pollMs: [10_000] })
  useProjectPreparationStore.getState().clear()
  useScriptArgvStore.getState().clear()
  useUiStore.setState({ guideCard: 'closed' })
  setCurrentProjectId('pj-a')
})

afterEach(() => {
  useProjectPreparationStore.getState().clear()
  setCurrentProjectId(null)
})

const executionFact = (executionId = 'execution-1'): FigureSnapshotInvalidation => ({
  scope: 'owner', script: 'plot.py', run_config: null,
  source_ids: ['runtime:plot.py#previous'], execution_id: executionId,
})

describe('preparation admits actual execution rather than successful descriptors', () => {
  const executed = (executionId = 'execution-1', seq = 2, over: Partial<PreparationReport> = {}): PreparationReport => prepReport({
    phase: 'completed', outcome: { kind: 'succeeded' }, observation_seq: seq,
    facts: { execution_finished: true, figure_captured: true },
    provider: { plan_id: 'prep-plan', attempt_id: 'attempt-1', attempts: 1, dependency: null },
    captured: [{ asset_id: 'runtime:plot.py#a' } as never],
    figure_snapshot_invalidation: executionFact(executionId),
    ...over,
  })

  it('explicit run forwards the actual-start fact before completion or capture', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValueOnce({ claimed: true, report: executed('execution-1', 2, {
      phase: 'running', outcome: { kind: 'pending' },
      facts: { execution_finished: null, figure_captured: null }, captured: [],
    }) })
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(acceptedExecution).toHaveBeenCalledExactlyOnceWith(executionFact(), 'pj-a', 'user')
  })

  it('replayed accepted facts are forwarded for downstream deduplication and later bindings', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValueOnce({ claimed: true, report: executed() })
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(acceptedExecution).toHaveBeenCalledWith(executionFact(), 'pj-a', 'user')
    acceptedExecution.mockClear()
    const enriched = { ...executionFact(), source_ids: ['runtime:plot.py#previous', 'runtime:plot.py#a'] }
    mockGet.mockResolvedValueOnce(executed('execution-1', 3, { figure_snapshot_invalidation: enriched }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(acceptedExecution).toHaveBeenCalledExactlyOnceWith(enriched, 'pj-a', 'user')
  })

  it('the first report token stays a passive baseline even after reports omit and replay it', async () => {
    mockCreate.mockResolvedValueOnce(executed())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(prepReport({ observation_seq: 3 }))
    await useProjectPreparationStore.getState().refresh(KEY)
    mockGet.mockResolvedValueOnce(executed('execution-1', 4))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(acceptedExecution).not.toHaveBeenCalled()
    // A new execution in the same observed session is real even if its result failed.
    mockGet.mockResolvedValueOnce(executed('execution-2', 5, { outcome: { kind: 'failed' }, captured: [] }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(acceptedExecution).toHaveBeenCalledExactlyOnceWith(executionFact('execution-2'), 'pj-a', 'user')
  })

  it.each([
    { outcome: { kind: 'failed' as const }, captured: [] },
    { outcome: { kind: 'cancelled' as const }, captured: [] },
    { facts: { execution_finished: true, figure_captured: false }, captured: [] },
    { facts: { execution_finished: null, figure_captured: null }, captured: [] },
    { provider: { plan_id: 'prep-plan', attempt_id: null, attempts: 0, dependency: null } },
  ])('a new actual-execution token is accepted regardless of capture/outcome/attempt metadata: %j', async (over) => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(executed('execution-1', 2, over))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(acceptedExecution).toHaveBeenCalledExactlyOnceWith(executionFact(), 'pj-a', 'user')
  })

  it.each(['succeeded', 'failed', 'cancelled'] as const)(
    '%s outcome without an actual-execution fact cannot retire snapshots', async (kind) => {
      mockCreate.mockResolvedValueOnce(prepReport())
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      mockGet.mockResolvedValueOnce(executed('execution-1', 2, {
        outcome: { kind }, figure_snapshot_invalidation: undefined,
      }))
      await useProjectPreparationStore.getState().refresh(KEY)
      expect(acceptedExecution).not.toHaveBeenCalled()
    },
  )

  it('a run HTTP failure forwards actual-start evidence, even when the follow-up report has no result', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockRejectedValueOnce(new ApiError('script failed', 500, {
      code: 'script_probe_failed', figure_snapshot_invalidation: executionFact(),
    }))
    mockGet.mockResolvedValueOnce(prepReport({ observation_seq: 2 }))
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(acceptedExecution).toHaveBeenCalledExactlyOnceWith(executionFact(), 'pj-a', 'user')
  })

  it('a before-start action rejection preserves snapshots', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockRejectedValueOnce(new ApiError('environment busy', 409, { code: 'environment_mutating' }))
    mockGet.mockResolvedValueOnce(prepReport({ observation_seq: 2 }))
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(acceptedExecution).not.toHaveBeenCalled()
  })

  it('late actual-execution evidence after a project A → B → A round trip is discarded', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    let resolve!: (r: PreparationReport) => void
    mockGet.mockImplementationOnce(() => new Promise((r) => { resolve = r }))
    const refreshing = useProjectPreparationStore.getState().refresh(KEY)
    setCurrentProjectId('pj-b')
    setCurrentProjectId('pj-a')
    resolve(executed())
    await refreshing
    expect(acceptedExecution).not.toHaveBeenCalled()
  })

  it('a delayed old-session fact cannot replace a newly opened target session', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    let resolve!: (r: PreparationReport) => void
    mockGet.mockImplementationOnce(() => new Promise((r) => { resolve = r }))
    const refreshing = useProjectPreparationStore.getState().refresh(KEY)
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '2'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-2' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    resolve(executed())
    await refreshing
    expect(entry().report?.session_id).toBe('psess-2')
    expect(acceptedExecution).not.toHaveBeenCalled()
  })

  it('an older observation cannot introduce an unseen execution token', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ observation_seq: 5 }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(executed('execution-stale', 4))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().report?.observation_seq).toBe(5)
    expect(acceptedExecution).not.toHaveBeenCalled()
  })
})

describe('打开：参数在这一刻冻结', () => {
  it('草稿里的 token 原样带上（含空串与 --），发请求那一刻的项目随请求走；面板打开', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--tag', '', '--', '-1'])
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(mockCreate).toHaveBeenCalledTimes(1)
    const [target, pj] = mockCreate.mock.calls[0]
    expect(target).toEqual({ script: 'plot.py', argv: ['--tag', '', '--', '-1'], argv_sensitive: false })
    expect(pj).toBe('pj-a')
    expect(entry().report?.session_id).toBe('psess-1')
    expect(useUiStore.getState().guideCard).toBe('card')
    expect(mockAct).not.toHaveBeenCalled() // 打开只检查，不运行
  })

  it('空草稿 = 不带参数（目标里没有 argv）', () => {
    expect(scriptTarget('plot.py')).toEqual({ script: 'plot.py' })
  })

  it('打开之后再改草稿：会话的目标不变；与草稿不同了才提示按新参数检查', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '1'])
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(draftDiffers(entry().target)).toBe(false)
    useScriptArgvStore.getState().setToken('plot.py', 1, '2')
    expect((entry().target as { argv?: string[] }).argv).toEqual(['--n', '1'])
    expect(draftDiffers(entry().target)).toBe(true)
  })
})

describe('报告落地时刻（脚本库据此判结局新旧）', () => {
  it('重连后补拉到同一份快照：不换落地时刻；报告前进了才换（Codex #820 r4234324635）', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      vi.setSystemTime(1_000)
      mockCreate.mockResolvedValueOnce(prepReport({ phase: 'partial', observation_seq: 3 }))
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      expect(entry().reportAt).toBe(1_000)
      // 之后注册表刷新、SSE 重连又取到完全相同的快照
      vi.setSystemTime(5_000)
      mockGet.mockResolvedValueOnce(prepReport({ phase: 'partial', observation_seq: 3 }))
      await useProjectPreparationStore.getState().refresh(KEY)
      expect(entry().reportAt).toBe(1_000)
      // 报告真的前进了（观察序号加一）
      vi.setSystemTime(6_000)
      mockGet.mockResolvedValueOnce(prepReport({ phase: 'partial', observation_seq: 4 }))
      await useProjectPreparationStore.getState().refresh(KEY)
      expect(entry().reportAt).toBe(6_000)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('同一脚本换参数再打开', () => {
  it('旧参数的报告不留：新会话建不出来（超时）时重试的是新目标，不去补拉旧会话', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '1'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-old' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().report?.session_id).toBe('psess-old')

    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '2'])
    mockCreate.mockRejectedValueOnce(new DOMException('timeout', 'AbortError'))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().report).toBeNull() // 旧参数的报告 / 动作不再显示
    expect(entry().connection).toBe('lost')
    expect(draftDiffers(entry().target)).toBe(false)

    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-new' }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(mockGet).not.toHaveBeenCalled() // 没有补拉旧会话
    expect(mockCreate).toHaveBeenCalledTimes(3)
    expect(mockCreate.mock.calls[2][0]).toEqual({ script: 'plot.py', argv: ['--n', '2'], argv_sensitive: false })
    expect(entry().report?.session_id).toBe('psess-new')
  })

  it('换参数之前发出的补拉，回包不能把旧会话的报告落回新目标上', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '1'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-old' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    let late!: (r: PreparationReport) => void
    mockGet.mockReturnValueOnce(new Promise((res) => (late = res)))
    const pending = useProjectPreparationStore.getState().refresh(KEY)

    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '2'])
    mockCreate.mockRejectedValueOnce(new DOMException('timeout', 'AbortError'))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    late(prepReport({ session_id: 'psess-old', observation_seq: 9 }))
    await pending
    await flush()
    expect(entry().report).toBeNull()
  })

  it('同参数再打开仍保留上一份报告（不闪空）', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '1'])
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockCreate.mockRejectedValueOnce(new DOMException('timeout', 'AbortError'))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().report?.session_id).toBe('psess-1')
  })
})

describe('换参数再打开：每目标的状态一并清空', () => {
  it('「进入编辑」的记录不带进新参数的结果（否则新结果一出来就被当成已在编辑）', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '1'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-old' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a')
    expect(entry().editing).toEqual(['runtime:plot.py#a'])

    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '2'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-new' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().editing).toEqual([])
  })

  it('同参数再打开仍保留编辑记录', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a')
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().editing).toEqual(['runtime:plot.py#a'])
  })
})

describe('完成回调的项目归属（动态 import 之后复核）', () => {
  const done = (seq: number) =>
    prepReport({
      phase: 'completed',
      outcome: { kind: 'succeeded' },
      observation_seq: seq,
      captured: [{ asset_id: 'runtime:plot.py#a' } as never],
    })

  it('A 刚完成就切到 B：A 的素材 id 不去动 B 的运行态 / 渲染态 store', async () => {
    const { useRuntimeAssetStore } = await import('./runtimeAssetStore')
    const { useRenderStore } = await import('./renderStore')
    const invalidate = vi.fn()
    const markStale = vi.fn()
    const realInv = useRuntimeAssetStore.getState().invalidate
    const realStale = useRenderStore.getState().markStale
    useRuntimeAssetStore.setState({ invalidate })
    useRenderStore.setState({ markStale })
    try {
      mockCreate.mockResolvedValueOnce(prepReport())
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      mockGet.mockResolvedValueOnce(done(2))
      const p = useProjectPreparationStore.getState().refresh(KEY)
      await p // accept 已触发 onCompleted，动态 import 还没回来
      setCurrentProjectId('pj-b')
      useProjectPreparationStore.getState().clear()
      await flush()
      expect(invalidate).not.toHaveBeenCalled()
      expect(markStale).not.toHaveBeenCalled()
    } finally {
      useRuntimeAssetStore.setState({ invalidate: realInv })
      useRenderStore.setState({ markStale: realStale })
    }
  })

  it('依赖装完的重排同理：切项目之后不重排 B 的渲染', async () => {
    const { useRenderStore } = await import('./renderStore')
    const retry = vi.fn()
    const real = useRenderStore.getState().retryEnvironmentFailures
    useRenderStore.setState({ retryEnvironmentFailures: retry })
    const withDep = (state: string, seq: number) =>
      prepReport({
        observation_seq: seq,
        provider: {
          plan_id: 'prep-plan',
          attempt_id: null,
          attempts: 0,
          dependency: { plan_id: 'dp-1', joined: false, origin: 'joint', state, code: '', committed: state === 'done', impact_digest: 'd' } as never,
        },
      })
    try {
      mockCreate.mockResolvedValueOnce(withDep('running', 1))
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      mockGet.mockResolvedValueOnce(withDep('done', 2))
      await useProjectPreparationStore.getState().refresh(KEY)
      setCurrentProjectId('pj-b')
      useProjectPreparationStore.getState().clear()
      await flush()
      expect(retry).not.toHaveBeenCalled()
    } finally {
      useRenderStore.setState({ retryEnvironmentFailures: real })
    }
  })
})

describe('迟到响应', () => {
  it('同一修订里观察序号不倒退；修订前进的那份即使序号小也赢', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ observation_seq: 5 }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(prepReport({ observation_seq: 3, phase: 'running' }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().report?.observation_seq).toBe(5)
    expect(entry().report?.phase).toBe('ready_to_run')
    mockGet.mockResolvedValueOnce(prepReport({ config_revision: 2, observation_seq: 1, phase: 'action_required' }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().report?.config_revision).toBe(2)
  })

  it('会话重建之后，旧会话的迟到 GET 不把它换回去', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-old' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    let release!: (r: PreparationReport) => void
    mockGet.mockReturnValueOnce(new Promise((res) => (release = res)))
    const late = useProjectPreparationStore.getState().refresh(KEY)
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-new' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    release(prepReport({ session_id: 'psess-old', observation_seq: 99, phase: 'running' }))
    await late
    expect(entry().report?.session_id).toBe('psess-new')
  })

  it('A → B → A：A 第一次打开时发出的检查晚到，不落进回到 A 之后的状态', async () => {
    let release!: (r: PreparationReport) => void
    mockCreate.mockReturnValueOnce(new Promise((res) => (release = res)))
    const old = useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().clear()
    setCurrentProjectId('pj-b')
    useProjectPreparationStore.getState().clear()
    setCurrentProjectId('pj-a')
    release(prepReport({ session_id: 'psess-stale' }))
    await old
    expect(useProjectPreparationStore.getState().entries).toEqual({})
  })
})

describe('动作只交后端生成的 id', () => {
  it('依赖授权回显影响摘要；回包的报告直接落地', async () => {
    const prepare = action('prepare_dependencies', {
      impact: {
        executes_user_script: false,
        installs_packages: true,
        changes_environment: true,
        writes_to_project: [],
        impact_digest: 'imp-123',
      },
    })
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'awaiting_confirmation', actions: [prepare] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValueOnce({ claimed: true, report: prepReport({ phase: 'preparing_environment', observation_seq: 2 }) })
    await useProjectPreparationStore.getState().act(KEY, 'prepare_dependencies')
    expect(mockAct).toHaveBeenCalledWith(
      'psess-1',
      { action_id: 'act-prepare_dependencies', expected_config_revision: 1, impact_digest: 'imp-123' },
      'pj-a',
      expect.any(AbortSignal),
    )
    expect(entry().report?.phase).toBe('preparing_environment')
  })

  it('报告里没有这个动作：什么都不发', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ actions: [action('recheck')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(mockAct).not.toHaveBeenCalled()
  })

  it('409（现在不能运行）：说一句、重读报告，不重发也不运行', async () => {
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockRejectedValueOnce(new ApiError('busy', 409, { code: 'preparation_not_runnable', params: { executed: false } }))
    mockGet.mockResolvedValueOnce(prepReport({ config_revision: 2, observation_seq: 1 }))
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(mockGet).toHaveBeenCalledTimes(1)
    expect(entry().rejection?.code).toBe('preparation_not_runnable')
    expect(entry().report?.config_revision).toBe(2)
  })
})

describe('应用重启：重建检查会话，不重跑', () => {
  it('GET 404 unknown_or_restarted → 再 POST 创建（只读检查），绝不认领 run', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'running', actions: [action('cancel')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockRejectedValueOnce(
      new ApiError('gone', 404, {
        code: 'preparation_session_not_found',
        params: { reason: 'unknown_or_restarted' },
      }),
    )
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-after-restart' }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(mockCreate).toHaveBeenCalledTimes(2)
    expect(mockCreate.mock.calls[1][0]).toEqual({ script: 'plot.py' })
    expect(entry().report?.session_id).toBe('psess-after-restart')
    expect(entry().restarted).toBe(true)
    expect(mockAct).not.toHaveBeenCalled()
  })
})

describe('事件流重连', () => {
  it('refreshAll：每个会话以 GET 补拉一次，不发动作', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'completed', outcome: { kind: 'succeeded' } }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(prepReport({ phase: 'completed', outcome: { kind: 'succeeded' }, observation_seq: 2 }))
    useProjectPreparationStore.getState().refreshAll()
    await flush()
    expect(mockGet).toHaveBeenCalledTimes(1)
    expect(mockAct).not.toHaveBeenCalled()
  })
})

describe('网络看门狗只改连接事实', () => {
  it('取报告超时：connection=lost、phase 原样、不标失败、不重提交；补拉成功即恢复', async () => {
    __setPreparationTimingForTests({ requestTimeoutMs: 20, pollMs: [15] })
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'running', actions: [action('cancel')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    // 第一次 GET 卡住（只认 abort）：后台照样在跑
    mockGet.mockImplementationOnce(
      (_id, _pj, signal) =>
        new Promise((_res, rej) => {
          signal?.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')))
        }),
    )
    mockGet.mockResolvedValue(prepReport({ phase: 'completed', outcome: { kind: 'succeeded' }, observation_seq: 4 }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().connection).toBe('lost')
    expect(entry().report?.phase).toBe('running') // 失联不等于失败
    expect(mockAct).not.toHaveBeenCalled()
    await vi.waitFor(() => expect(entry().connection).toBe('ok'), { timeout: 1000 })
    expect(entry().report?.phase).toBe('completed')
    expect(mockCreate).toHaveBeenCalledTimes(1) // 没有因为失联重新提交任何东西
  })
})

describe('动作 POST 也走网络看门狗', () => {
  it('动作永不返回：超时后 pending 清除、补拉一次报告、不重发动作', async () => {
    __setPreparationTimingForTests({ requestTimeoutMs: 20, pollMs: [10_000] })
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'running', actions: [action('cancel')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockImplementationOnce(
      (_id, _body, _pj, signal) =>
        new Promise((_res, rej) => {
          signal?.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')))
        }),
    )
    mockGet.mockClear()
    mockGet.mockResolvedValue(prepReport({ phase: 'running', actions: [action('cancel')], observation_seq: 3 }))
    vi.useFakeTimers()
    try {
      const done = useProjectPreparationStore.getState().act(KEY, 'cancel')
      expect(entry().pending).toBe('cancel')
      await vi.advanceTimersByTimeAsync(25)
      await done
    } finally {
      vi.useRealTimers()
    }
    expect(entry().pending).toBeNull()
    expect(mockAct).toHaveBeenCalledTimes(1) // 不盲目重发
    expect(mockGet).toHaveBeenCalledTimes(1) // 补拉一次报告
  })
})

describe('同一目标再次打开不抹掉飞行中的动作', () => {
  it('动作在飞时再 open 同一目标：pending 保留、防连点仍然有效，只发出一个 run', async () => {
    mockCreate.mockResolvedValue(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    let finish!: (v: unknown) => void
    mockAct.mockImplementationOnce(() => new Promise((res) => { finish = res }) as never)
    const first = useProjectPreparationStore.getState().act(KEY, 'run')
    expect(entry().pending).toBe('run')
    // 卡片开着时点素材库的 ▶：同一目标再次打开
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().pending).toBe('run')
    await useProjectPreparationStore.getState().act(KEY, 'run') // 防连点
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(mockCreate).toHaveBeenCalledTimes(1)
    expect(acceptedExecution).not.toHaveBeenCalled()
    finish({ report: prepReport({
      phase: 'running', actions: [action('cancel')], observation_seq: 2,
      figure_snapshot_invalidation: executionFact(),
    }) })
    await first
    expect(entry().pending).toBeNull()
    // 同目标重开没有把真实执行降成被动初读，也不靠成功 / 捕获结果来猜是否执行过。
    expect(acceptedExecution).toHaveBeenCalledExactlyOnceWith(executionFact(), 'pj-a', 'user')
  })

  it('首次检查在飞时同一目标又 open(run)：只建一个会话、只认领一次（#1137）', async () => {
    let finish!: (r: PreparationReport) => void
    mockCreate.mockImplementation(() => new Promise((res) => { finish = res as never }) as never)
    const rwr = prepReport({ actions: [action('run_when_ready'), action('recheck')] })
    mockAct.mockResolvedValue({ claimed: true, report: prepReport({ phase: 'running', actions: [action('cancel')], observation_seq: 2 }) })
    const opts = { run: true }
    // 慢机器上同一次点击落成两次 open（相隔不到一次往返）
    const a = useProjectPreparationStore.getState().open(scriptTarget('plot.py', { reuse: true }), opts)
    const b = useProjectPreparationStore.getState().open(scriptTarget('plot.py', { reuse: true }), opts)
    expect(mockCreate).toHaveBeenCalledTimes(1)
    finish(rwr)
    await Promise.all([a, b])
    await flush()
    expect(mockCreate).toHaveBeenCalledTimes(1)
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(entry().pending).toBeNull()
  })

  it('首次检查在飞时先 open(不运行)、再 open(run)：仍只建一个会话，后一个的运行意图照样认领', async () => {
    let finish!: (r: PreparationReport) => void
    mockCreate.mockImplementation(() => new Promise((res) => { finish = res as never }) as never)
    mockAct.mockResolvedValue({ claimed: true, report: prepReport({ phase: 'running', actions: [action('cancel')], observation_seq: 2 }) })
    const a = useProjectPreparationStore.getState().open(scriptTarget('plot.py', { reuse: true }), { run: false })
    const b = useProjectPreparationStore.getState().open(scriptTarget('plot.py', { reuse: true }), { run: true })
    finish(prepReport({ actions: [action('run_when_ready'), action('recheck')] }))
    await Promise.all([a, b])
    await flush()
    expect(mockCreate).toHaveBeenCalledTimes(1)
    expect(mockAct).toHaveBeenCalledTimes(1)
  })

  it('首次检查在飞时 SSE 重连触发 refreshAll：不另发创建请求，认领仍只一次（#1137，Windows 分片 trace：第二个 POST 与重连后的补拉 GET 同一毫秒）', async () => {
    let finish!: (r: PreparationReport) => void
    mockCreate.mockImplementation(() => new Promise((res) => { finish = res as never }) as never)
    mockAct.mockResolvedValue({ claimed: true, report: prepReport({ phase: 'running', actions: [action('cancel')], observation_seq: 2 }) })
    const a = useProjectPreparationStore.getState().open(scriptTarget('plot.py', { reuse: true }), { run: true })
    // 第一趟检查还没回来（条目还没有报告）：事件流刚连上，useServerEvents 的重连回调调 refreshAll
    useProjectPreparationStore.getState().refreshAll()
    await flush()
    expect(mockCreate).toHaveBeenCalledTimes(1)
    finish(prepReport({ actions: [action('run_when_ready'), action('recheck')] }))
    await a
    await flush()
    expect(mockCreate).toHaveBeenCalledTimes(1)
    expect(mockAct).toHaveBeenCalledTimes(1)
  })

  it('对照：换了参数再打开是另一份会话，pending 不带过去', async () => {
    mockCreate.mockResolvedValue(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    let finish!: (v: unknown) => void
    mockAct.mockImplementationOnce(() => new Promise((res) => { finish = res }) as never)
    const first = useProjectPreparationStore.getState().act(KEY, 'run')
    expect(entry().pending).toBe('run')
    await useProjectPreparationStore.getState().open({ script: 'plot.py', argv: ['--n', '3'] })
    expect(entry().pending).toBeNull()
    finish({ report: prepReport({ observation_seq: 2, figure_snapshot_invalidation: executionFact() }) })
    await first
    expect(entry().report?.observation_seq).toBe(1)
    expect(acceptedExecution).not.toHaveBeenCalled()
  })
})

describe('三个不同的动作', () => {
  it('关面板只改呈现：不发取消，订阅照旧', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'running', actions: [action('cancel')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useUiStore.getState().setGuideCard('closed')
    expect(mockAct).not.toHaveBeenCalled()
    expect(entry().report?.phase).toBe('running')
  })

  it('取消 = 认领后端的 cancel 动作（按 owner 退役本会话的工作）', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'running', actions: [action('cancel')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValueOnce({ claimed: true, report: prepReport({ phase: 'cancelled', observation_seq: 2 }) })
    await useProjectPreparationStore.getState().act(KEY, 'cancel')
    expect(mockAct.mock.calls[0][1].action_id).toBe('act-cancel')
  })

  it('切项目：零请求（不取消后端的任何东西），条目与订阅全丢', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'running', actions: [action('cancel')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    const calls = mockAct.mock.calls.length + mockGet.mock.calls.length
    useProjectPreparationStore.getState().clear()
    await flush()
    expect(mockAct.mock.calls.length + mockGet.mock.calls.length).toBe(calls)
    expect(useProjectPreparationStore.getState().entries).toEqual({})
  })

  it('环境 / 数据有了答案：空闲的会话只重新检查，不运行', async () => {
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'action_required', actions: [action('run'), action('recheck')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValue({ claimed: true, report: prepReport({ observation_seq: 2 }) })
    useEnvStore.setState((s) => ({ inputRemapGeneration: s.inputRemapGeneration + 1 }))
    await flush()
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(mockAct.mock.calls[0][1].action_id).toBe('act-recheck')
  })

  it.each([
    ['启动时 env 为空', null],
    ['已有环境后换进项目（resetProject 的占位）', { project: { open: false } }],
  ])('环境快照第一次落地（比会话创建晚到，%s）且没有用户答过的痕迹：不发 recheck；之后真改了目录才发', async (_n, initial) => {
    useEnvStore.setState({ env: initial as never })
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'action_required', actions: [action('run'), action('recheck')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValue({ claimed: true, report: prepReport({ observation_seq: 2 }) })
    const env = (decided: boolean, consent = 'none') =>
      ({ project: { open: true, workdir: { mode: 'project_root', decided }, python: '', consent } }) as never
    useEnvStore.setState({ env: env(false) })
    await flush()
    expect(mockAct).not.toHaveBeenCalled()
    useEnvStore.setState({ env: env(true) })
    await flush()
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(mockAct.mock.calls[0][1].action_id).toBe('act-recheck')
  })

  it.each([
    ['运行目录已答过', { decided: true, consent: 'none' }],
    ['环境已被明确采用', { decided: false, consent: 'confirmed' }],
  ])('环境快照第一次落地但带着用户答过的痕迹（%s）：照旧 recheck，不留陈旧的卡', async (_n, v) => {
    useEnvStore.setState({ env: null })
    mockCreate.mockResolvedValueOnce(prepReport({ phase: 'action_required', actions: [action('run'), action('recheck')] }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct.mockResolvedValue({ claimed: true, report: prepReport({ observation_seq: 2 }) })
    useEnvStore.setState({
      env: { project: { open: true, workdir: { mode: 'project_root', decided: v.decided }, python: '', consent: v.consent } } as never,
    })
    await flush()
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(mockAct.mock.calls[0][1].action_id).toBe('act-recheck')
  })
})

describe('依赖准备装完：画布上停在依赖门上的渲染重排（T09b）', () => {
  const dep = (state: string, plan_id = 'dp-1') => ({
    plan_id,
    joined: false,
    origin: 'joint' as const,
    state,
    code: '',
    committed: state === 'done',
    impact_digest: 'd',
  })
  const withDep = (state: string, seq: number, plan_id?: string) =>
    prepReport({
      phase: state === 'done' ? 'ready_to_run' : 'preparing_environment',
      observation_seq: seq,
      provider: { plan_id: 'prep-plan', attempt_id: null, attempts: 0, dependency: dep(state, plan_id) },
    })

  it('同一会话里的依赖作业从进行中变成 done：重排一次（与原授权框装完同一个出口），不认领 run', async () => {
    const { useRenderStore } = await import('./renderStore')
    const retry = vi.fn()
    const real = useRenderStore.getState().retryEnvironmentFailures
    useRenderStore.setState({ retryEnvironmentFailures: retry })
    try {
      mockCreate.mockResolvedValueOnce(withDep('running', 1))
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      expect(retry).not.toHaveBeenCalled()
      mockGet.mockResolvedValueOnce(withDep('done', 2))
      await useProjectPreparationStore.getState().refresh(KEY)
      await flush()
      expect(retry).toHaveBeenCalledTimes(1)
      // 同一作业再读一次 done：不再重排
      mockGet.mockResolvedValueOnce(withDep('done', 3))
      await useProjectPreparationStore.getState().refresh(KEY)
      await flush()
      expect(retry).toHaveBeenCalledTimes(1)
      expect(mockAct).not.toHaveBeenCalled()
    } finally {
      useRenderStore.setState({ retryEnvironmentFailures: real })
    }
  })

  it('打开时报告里已经是 done（之前装好的）：不重排——只认这一份会话里看到的那次转变', async () => {
    const { useRenderStore } = await import('./renderStore')
    const retry = vi.fn()
    const real = useRenderStore.getState().retryEnvironmentFailures
    useRenderStore.setState({ retryEnvironmentFailures: retry })
    try {
      mockCreate.mockResolvedValueOnce(withDep('done', 1))
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      await flush()
      expect(retry).not.toHaveBeenCalled()
    } finally {
      useRenderStore.setState({ retryEnvironmentFailures: real })
    }
  })
})

describe('换参数 / 修订前进 / 换尝试：上一轮的编辑记录作废', () => {
  it('换参数再打开：「进入编辑」的记录不带进新参数的结果；同参数再打开仍保留', async () => {
    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '1'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-old' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a', { panelId: 'p1', renderKey: 'k1' })
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-old' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().editing).toEqual(['runtime:plot.py#a'])
    expect(entry().editRenders).toEqual({ 'runtime:plot.py#a': { panelId: 'p1', renderKey: 'k1' } })

    useScriptArgvStore.getState().setTokens('plot.py', ['--n', '2'])
    mockCreate.mockResolvedValueOnce(prepReport({ session_id: 'psess-new' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().editing).toEqual([])
    expect(entry().editRenders).toEqual({})
  })

  const done = (over: Partial<PreparationReport> = {}) =>
    prepReport({
      phase: 'completed',
      outcome: { kind: 'succeeded' },
      captured: [{ asset_id: 'runtime:plot.py#a' } as never],
      provider: { plan_id: 'prep-plan', attempt_id: 'att-1', attempts: 1, dependency: null },
      ...over,
    })

  it('重开同一目标、后端已是更高修订的新一轮结果：editing 清空（入口按钮回来）', async () => {
    mockCreate.mockResolvedValueOnce(done())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a', { panelId: 'p1', renderKey: 'k1' })
    expect(entry().editing).toEqual(['runtime:plot.py#a'])
    mockCreate.mockResolvedValueOnce(
      done({
        config_revision: 2,
        provider: { plan_id: 'prep-plan', attempt_id: 'att-2', attempts: 2, dependency: null },
      }),
    )
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().report?.config_revision).toBe(2)
    expect(entry().editing).toEqual([])
    expect(entry().editRenders).toEqual({})
  })

  it('补拉到更高修订（同一会话）清空；同一修订的补拉保留', async () => {
    mockCreate.mockResolvedValueOnce(done())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a', { panelId: 'p1', renderKey: 'k1' })
    mockGet.mockResolvedValueOnce(done({ observation_seq: 2 }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().editing).toEqual(['runtime:plot.py#a'])
    mockGet.mockResolvedValueOnce(done({ config_revision: 2, observation_seq: 1 }))
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().editing).toEqual([])
    expect(entry().editRenders).toEqual({})
  })

  it('同一会话里换了一轮尝试（attempt_id 变了）也清空', async () => {
    mockCreate.mockResolvedValueOnce(done())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a')
    mockGet.mockResolvedValueOnce(
      done({ observation_seq: 2, provider: { plan_id: 'prep-plan', attempt_id: 'att-2', attempts: 2, dependency: null } }),
    )
    await useProjectPreparationStore.getState().refresh(KEY)
    expect(entry().editing).toEqual([])
  })

  it('重开后会话 id 换了（重建检查会话）也清空', async () => {
    mockCreate.mockResolvedValueOnce(done())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    useProjectPreparationStore.getState().noteEditing(KEY, 'runtime:plot.py#a')
    mockCreate.mockResolvedValueOnce(done({ session_id: 'psess-2' }))
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    expect(entry().editing).toEqual([])
  })
})

describe('完成回调的项目归属（动态 import 之后复核）', () => {
  const done = (seq: number) =>
    prepReport({
      phase: 'completed',
      outcome: { kind: 'succeeded' },
      observation_seq: seq,
      captured: [{ asset_id: 'runtime:plot.py#a' } as never],
    })

  it('A 刚完成就切到 B：A 的素材 id 不去动 B 的运行态 / 渲染态 store', async () => {
    const { useRuntimeAssetStore } = await import('./runtimeAssetStore')
    const { useRenderStore } = await import('./renderStore')
    const invalidate = vi.fn()
    const markStale = vi.fn()
    const realInv = useRuntimeAssetStore.getState().invalidate
    const realStale = useRenderStore.getState().markStale
    useRuntimeAssetStore.setState({ invalidate })
    useRenderStore.setState({ markStale })
    try {
      mockCreate.mockResolvedValueOnce(prepReport({ observation_seq: 1 }))
      await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
      mockGet.mockResolvedValueOnce(done(2))
      const refreshing = useProjectPreparationStore.getState().refresh(KEY)
      await refreshing
      setCurrentProjectId('pj-b') // 动态 import 还没回来就切了项目
      await flush()
      expect(invalidate).not.toHaveBeenCalled()
      expect(markStale).not.toHaveBeenCalled()
    } finally {
      useRuntimeAssetStore.setState({ invalidate: realInv })
      useRenderStore.setState({ markStale: realStale })
    }
  })
})

describe('准备会话成功后把 PdfPages 账本交给导出窗口读的那个 store（QA-MAC-02）', () => {
  const ledger = [
    { name: 'all.pdf', pages: 2, captured: 2, stems: ['a', 'b'], path: 'all.pdf', scope: 'project' as const, page_stems: ['a', 'b'], complete: true },
  ]
  const done = (over: Partial<PreparationReport> = {}) =>
    prepReport({
      phase: 'completed', outcome: { kind: 'succeeded' }, observation_seq: 2,
      facts: { execution_finished: true, figure_captured: true },
      target: { kind: 'script', script: 'plot.py', entry: '__main__', asset_id: null, stem: null, run_config: 'cfg-1' },
      captured: [{ asset_id: 'runtime:plot.py#a' } as never],
      ...over,
    })
  const settle = async () => { for (let i = 0; i < 5; i++) await flush() }

  afterEach(async () => {
    const { useScriptRunStore } = await import('@/store/scriptRunStore')
    useScriptRunStore.getState().clear()
  })

  it('完成报告带账本：记到脚本名下，并带这次运行的配置引用；重跑成没有账本则清掉', async () => {
    const { useScriptRunStore } = await import('@/store/scriptRunStore')
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(done({ pdf_pages: ledger }))
    await useProjectPreparationStore.getState().refresh(KEY)
    await settle()
    const rec = useScriptRunStore.getState().byScript['plot.py']
    expect(rec?.pdfPages).toEqual(ledger)
    expect(rec?.pdfPagesRunConfig).toBe('cfg-1')
    mockGet.mockResolvedValueOnce(done({
      observation_seq: 3,
      provider: { plan_id: 'prep-plan', attempt_id: 'attempt-2', attempts: 2, dependency: null },
    }))
    await useProjectPreparationStore.getState().refresh(KEY)
    await settle()
    expect(useScriptRunStore.getState().byScript['plot.py']?.pdfPages).toBeUndefined()
  })

  it('没有捕获到图的完成报告不动账本', async () => {
    const { useScriptRunStore } = await import('@/store/scriptRunStore')
    useScriptRunStore.getState().recordPdfPages('plot.py', ledger, '')
    mockCreate.mockResolvedValueOnce(prepReport())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockGet.mockResolvedValueOnce(done({ captured: [] }))
    await useProjectPreparationStore.getState().refresh(KEY)
    await settle()
    expect(useScriptRunStore.getState().byScript['plot.py']?.pdfPages).toEqual(ledger)
  })
})

describe('报错卡「重新运行」撞上过期报告（改过脚本）：替用户重新检查一次，再走 ▷ 同一条认领路径（UX 3.1）', () => {
  const failed = () =>
    prepReport({
      phase: 'action_required',
      outcome: { kind: 'failed', code: 'script_error' } as never,
      provider: { plan_id: 'prep-plan', attempt_id: 'att-1', attempts: 1, dependency: null },
      actions: [action('run'), action('recheck')],
    })
  const stale = (code = 'preparation_config_revision_changed') => new ApiError('stale', 409, { code, params: { executed: false } })
  const afterEdit = (over: Partial<PreparationReport> = {}) =>
    prepReport({ config_revision: 2, observation_seq: 1, phase: 'action_required', actions: [action('recheck', { config_revision: 2 })], ...over })
  const ready = (over: Partial<PreparationReport> = {}) =>
    prepReport({ config_revision: 3, observation_seq: 1, actions: [action('run_when_ready', { config_revision: 3 }), action('recheck', { config_revision: 3 })], ...over })
  const running = () => prepReport({ config_revision: 3, observation_seq: 2, phase: 'running', actions: [action('cancel', { config_revision: 3 })] })
  const ids = () => mockAct.mock.calls.map((c) => c[1].action_id)
  const open = async () => {
    mockCreate.mockResolvedValueOnce(failed())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
  }
  /** 记下整个过程里出现过的 rejection / pending（不许闪 rejected、进行中要一直占着） */
  const trace = () => {
    const seen = { rejections: [] as unknown[], pendings: [] as unknown[] }
    const off = useProjectPreparationStore.subscribe((st) => {
      const e = st.entries[KEY]
      if (!e) return
      seen.rejections.push(e.rejection)
      seen.pendings.push(e.pending)
    })
    return { seen, off }
  }

  it.each(['preparation_config_revision_changed', 'preparation_plan_stale'])(
    '点「重新运行」→ %s：自动重新检查 → 认领一次 run_when_ready，全程没有 rejected，结束后放开 pending',
    async (code) => {
      await open()
      mockAct
        .mockRejectedValueOnce(stale(code))
        .mockResolvedValueOnce({ claimed: false, report: ready() })
        .mockResolvedValueOnce({ claimed: true, report: running() })
      mockGet.mockResolvedValueOnce(afterEdit())
      const { seen, off } = trace()
      await useProjectPreparationStore.getState().act(KEY, 'run')
      off()
      expect(ids()).toEqual(['act-run', 'act-recheck', 'act-run_when_ready'])
      expect(mockAct.mock.calls[2][1].expected_config_revision).toBe(3)
      expect(seen.rejections.every((r) => r === null)).toBe(true)
      expect(seen.pendings.includes('recheck')).toBe(true)
      // 各步之间的交接都在同一个微任务链里（没有让出给用户点击 / 绘制的空档），所以只核「进行中」确实出现过、最后放开
      expect(entry().report?.phase).toBe('running')
      expect(entry().armed).toBe(true)
      expect(entry().pending).toBeNull()
      expect(entry().rejection).toBeNull()
    },
  )

  it('进行中不能连点：自动重新检查期间再点「重新运行」什么都不发', async () => {
    await open()
    let release!: (r: PreparationReport) => void
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockImplementationOnce(() => new Promise((res) => { release = res as never }) as never)
    const first = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    expect(entry().pending).toBe('recheck')
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(mockAct).toHaveBeenCalledTimes(1)
    mockAct.mockResolvedValueOnce({ claimed: false, report: ready() }).mockResolvedValueOnce({ claimed: true, report: running() })
    release(afterEdit())
    await first
    expect(ids()).toEqual(['act-run', 'act-recheck', 'act-run_when_ready'])
  })

  it('重新检查之后还有要用户先答的事（运行目录）：停在那张卡上，不认领', async () => {
    await open()
    const workdir = ready({
      phase: 'awaiting_configuration',
      requirements: [
        {
          id: 'workdir',
          kind: 'workdir_choice',
          code: 'workdir_confirmation_required',
          payload: {
            kind: 'workdir',
            code: 'workdir_confirmation_required',
            script: 'plot.py',
            reason: 'project_root_evidence',
            recommended: 'project_root',
            options: [
              { mode: 'project_root', cwd_origin: 'project_root', write_mode: 'real', found: ['data/values.csv'], recommended: true },
              { mode: 'sandbox', cwd_origin: 'sandbox', write_mode: 'sandbox', found: [], recommended: false },
            ],
            conflicts: [],
            reads: ['data/values.csv'],
          } as never,
        },
      ],
    })
    mockAct.mockRejectedValueOnce(stale()).mockResolvedValueOnce({ claimed: false, report: workdir })
    mockGet.mockResolvedValueOnce(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run', 'act-recheck'])
    expect(prepViewState()).toBe('workdir')
    expect(entry().pending).toBeNull()
    expect(entry().armed).toBe(false)
  })

  it('重新检查之后要装组件（影响范围变了）：停在「要装组件」那张卡上，不代点', async () => {
    await open()
    const deps = ready({
      phase: 'awaiting_confirmation',
      requirements: [
        { id: 'dependencies', kind: 'dependency_authorization', code: 'dependency_preparation_required', payload: { impact: { installs: ['umap-learn'] } } } as never,
      ],
      actions: [action('prepare_dependencies', { config_revision: 3, impact: { executes_user_script: false, installs_packages: true, changes_environment: true, writes_to_project: [], installs: ['umap-learn'] } as never }), action('recheck', { config_revision: 3 })],
    })
    mockAct.mockRejectedValueOnce(stale()).mockResolvedValueOnce({ claimed: false, report: deps })
    mockGet.mockResolvedValueOnce(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run', 'act-recheck'])
    expect(prepViewState()).toBe('deps')
    expect(entry().armed).toBe(false)
  })

  it('沿用上次成功的参数 / 必填参数没填齐：同样不代认领（armIfReady 的停下条件原样生效）', async () => {
    await open()
    // 重新检查后会话已是「可以运行」，但卡片因必填参数没填齐换成参数卡：armIfReady 不认领
    useScriptArgvStore.getState().clear()
    mockAct.mockRejectedValueOnce(stale()).mockResolvedValueOnce({ claimed: false, report: ready({ phase: 'awaiting_configuration', requirements: [{ id: 'args', kind: 'runtime_input', code: 'runtime_input_required', payload: {} } as never], actions: [action('recheck', { config_revision: 3 })] }) })
    mockGet.mockResolvedValueOnce(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).not.toContain('act-run_when_ready')
  })

  it('其他拒绝码照旧：说一句 rejected，不自动重试', async () => {
    await open()
    mockAct.mockRejectedValueOnce(new ApiError('nope', 409, { code: 'preparation_not_runnable', params: { executed: false } }))
    mockGet.mockResolvedValueOnce(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run'])
    expect(entry().rejection?.code).toBe('preparation_not_runnable')
    expect(entry().pending).toBeNull()
  })

  it('脚本没改（run 直接成功）：行为不变，不重新检查、不多发请求', async () => {
    await open()
    mockAct.mockResolvedValueOnce({ claimed: true, report: prepReport({ phase: 'running', actions: [action('cancel')], observation_seq: 2 }) })
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run'])
    expect(mockGet).not.toHaveBeenCalled()
  })

  it('自动重新检查自己失败（断网）：落进连接丢失的错误态，pending 放开，不卡在进行中', async () => {
    await open()
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(entry().connection).toBe('lost')
    expect(entry().pending).toBeNull()
    expect(ids()).toEqual(['act-run'])
  })

  it('自动重新检查的 recheck 被拒 / 服务重启：落进现有错误态，不循环重试', async () => {
    await open()
    mockAct
      .mockRejectedValueOnce(stale())
      .mockRejectedValueOnce(new ApiError('stale again', 409, { code: 'preparation_plan_stale', params: { executed: false } }))
    mockGet.mockResolvedValue(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run', 'act-recheck'])
    expect(entry().rejection?.code).toBe('preparation_plan_stale')
    expect(entry().pending).toBeNull()
  })

  it('认领那一步又被拒（环境又变了）：只说一句 rejected，不再自动重来（同一次点击最多自动重来一次）', async () => {
    await open()
    mockAct
      .mockRejectedValueOnce(stale())
      .mockResolvedValueOnce({ claimed: false, report: ready() })
      .mockRejectedValueOnce(new ApiError('stale', 409, { code: 'preparation_config_revision_changed', params: { executed: false } }))
    mockGet.mockResolvedValue(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run', 'act-recheck', 'act-run_when_ready'])
    expect(entry().rejection?.code).toBe('preparation_config_revision_changed')
    expect(entry().pending).toBeNull()
  })

  it('重试期间换项目：迟到的回包不落地，不再发任何请求', async () => {
    await open()
    let release!: (r: PreparationReport) => void
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockImplementationOnce(() => new Promise((res) => { release = res as never }) as never)
    const p = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    setCurrentProjectId('pj-b')
    useProjectPreparationStore.getState().clear()
    release(afterEdit())
    await p
    await flush()
    expect(mockAct).toHaveBeenCalledTimes(1)
    expect(useProjectPreparationStore.getState().entries).toEqual({})
  })

  it('重试期间用户又点了 ▷（open run）：同一目标有动作在飞，不再起检查也不再认领，整个过程只认领一次', async () => {
    await open()
    let release!: (r: PreparationReport) => void
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockImplementationOnce(() => new Promise((res) => { release = res as never }) as never)
    const p = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'), { run: true })
    expect(mockCreate).toHaveBeenCalledTimes(1)
    mockAct.mockResolvedValueOnce({ claimed: false, report: ready() }).mockResolvedValueOnce({ claimed: true, report: running() })
    release(afterEdit())
    await p
    await flush()
    expect(ids().filter((i) => i === 'act-run_when_ready')).toHaveLength(1)
    expect(ids()).toEqual(['act-run', 'act-recheck', 'act-run_when_ready'])
  })

  it('重试期间用户关掉卡：这一次点击的意图照样只执行一次（关卡不取消）', async () => {
    await open()
    let release!: (r: PreparationReport) => void
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockImplementationOnce(() => new Promise((res) => { release = res as never }) as never)
    const p = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    useUiStore.setState({ guideCard: 'closed' })
    mockAct.mockResolvedValueOnce({ claimed: false, report: ready() }).mockResolvedValueOnce({ claimed: true, report: running() })
    release(afterEdit())
    await p
    expect(ids().filter((i) => i === 'act-run_when_ready')).toHaveLength(1)
  })

  it('恢复期间换项目：旧恢复的标记不算数，新项目里同名脚本点一次照样能自动恢复；旧恢复晚回来既不认领也不清新标记', async () => {
    await open()
    let releaseOld!: (r: PreparationReport) => void
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockImplementationOnce(() => new Promise((res) => { releaseOld = res as never }) as never)
    const oldClick = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    // 换项目：新项目里同名脚本也是「出错」，用户点一次「重新运行」，同样撞上过期报告
    setCurrentProjectId('pj-b')
    useProjectPreparationStore.getState().clear()
    mockCreate.mockResolvedValueOnce(failed())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py'))
    mockAct
      .mockRejectedValueOnce(stale())
      .mockResolvedValueOnce({ claimed: false, report: ready() })
      .mockResolvedValueOnce({ claimed: true, report: running() })
    let releaseNew!: (r: PreparationReport) => void
    mockGet.mockImplementationOnce(() => new Promise((res) => { releaseNew = res as never }) as never)
    const newClick = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    // 旧恢复晚回来：不认领、不碰新一代的进行中标记（新一代仍占着 pending）
    releaseOld(afterEdit())
    await oldClick
    await flush()
    expect(ids()).toEqual(['act-run', 'act-run'])
    expect(entry().pending).toBe('recheck')
    releaseNew(afterEdit())
    await newClick
    expect(ids()).toEqual(['act-run', 'act-run', 'act-recheck', 'act-run_when_ready'])
    expect(entry().rejection).toBeNull()
    expect(entry().pending).toBeNull()
  })

  it('恢复期间同一脚本换运行配置重开（沿用上次成功的参数，另一份会话）：新一代的点击不受旧标记影响，照样自动恢复', async () => {
    await open()
    let releaseOld!: (r: PreparationReport) => void
    mockAct.mockRejectedValueOnce(stale())
    mockGet.mockImplementationOnce(() => new Promise((res) => { releaseOld = res as never }) as never)
    const oldClick = useProjectPreparationStore.getState().act(KEY, 'run')
    await flush()
    mockCreate.mockResolvedValueOnce(failed())
    await useProjectPreparationStore.getState().open(scriptTarget('plot.py', { reuse: true }))
    mockAct
      .mockRejectedValueOnce(stale())
      .mockResolvedValueOnce({ claimed: false, report: ready() })
      .mockResolvedValueOnce({ claimed: true, report: running() })
    mockGet.mockResolvedValueOnce(afterEdit())
    await useProjectPreparationStore.getState().act(KEY, 'run')
    expect(ids()).toEqual(['act-run', 'act-run', 'act-recheck', 'act-run_when_ready'])
    expect(entry().rejection).toBeNull()
    // 旧恢复现在才回来：既不认领，也不动新一代的状态
    releaseOld(afterEdit())
    await oldClick
    await flush()
    expect(ids()).toEqual(['act-run', 'act-run', 'act-recheck', 'act-run_when_ready'])
    expect(entry().pending).toBeNull()
  })
})
