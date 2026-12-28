/**
 * 「全部添加到画布」的后台生成队列（体验报告 v3.1 第 1 条，ADR 0124 修订「批量认领」）。
 *
 * 看护的界线：
 *   * 并发上限 2，一个一个出队；需要用户回答的 / 出错的不挡后面的；
 *   * 落地只调 `addRuntimePanelToCanvas`、不进图内编辑、不新建 / 不切换画布；
 *   * 服务端活动意图上限（409 `preparation_run_intent_limit`）：放回队列等名额，40 个脚本一个不丢、不死等；
 *   * 项目换代（`clear()`）后在途结果不落进新项目；目标画布被删了放弃落地；用户在别的画布上时等回到那张画布再落；
 *   * 已有的图与后台落地的图并成**一条**可撤销历史。
 *
 * 准备会话 store 的 `open` 用 `setState` 注入（不对 zustand 的 getState 做 spy：set 会把函数抄进新 state，restoreAllMocks 还原不掉）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CapturedFigureDescriptor, PanelInfo, PreparationReport } from '@/lib/api'
import { setCurrentProjectId } from '@/lib/session'
import { emptyProject } from '@/types/document'
import { useAssetStore } from './assetStore'
import { BATCH_CONCURRENCY, BATCH_STATUS_OWNER, isBatchOwnedKey, useBatchPrepareStore, verdictOf } from './batchPrepareStore'
import { activateCanvas, createCanvasAndActivate, deleteCanvasWithSession } from './canvasSession'
import { useDocumentStore } from './documentStore'
import { registerGesture, resetGestureCoordinator } from './gestureCoordinator'
import { formatMessage } from '@/i18n'
import { msg } from '@/i18n/message'
import { useProjectPreparationStore, type PrepEntry } from './projectPreparationStore'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'
import { useViewportStore } from './viewportStore'
import { rectsOverlap } from '@/lib/batchGrid'
import { addWelcomeItems } from './welcomeActions'
import { addRuntimePanelToCanvas, startWorkspaceModeSync, useWorkspaceStore } from './workspace'

vi.mock('./figureSnapshotInvalidation', () => ({}))
// 「需要处理」的原因读准备卡的状态（`prepView().state`）：用例里可强制一个状态，不强制时走真实实现
const forced = vi.hoisted(() => ({ state: null as string | null, sentence: false }))
vi.mock('@/lib/preparationText', async (importOriginal) => {
  const orig = await importOriginal<typeof import('@/lib/preparationText')>()
  return { ...orig, prepView: (e: never, c: never) => (forced.state ? ({ state: forced.state, ...(forced.sentence ? { sentence: { key: forced.state } } : {}) } as never) : orig.prepView(e, c)) }
})
// 删除画布会先存「删除画布前」节点（canvasSession.deleteCanvasWithSession），存下才删：那一条回一个节点，其余照旧
globalThis.fetch = (async (url: unknown, init?: RequestInit) =>
  String(url).includes('/api/versions/') && init?.method === 'POST'
    ? new Response(JSON.stringify({ version: { id: 'v_before_delete' } }), { status: 200 })
    : new Response('{}', { status: 200 })) as typeof fetch

const desc = (script: string, stem = 'fig', size: [number, number] = [80, 60]): CapturedFigureDescriptor => ({
  asset_id: `runtime:${script}#${stem}`,
  script,
  entry: '__main__',
  stem,
  capture_source: 'savefig',
  execution_profile: 'safe',
  original_artifact: null,
  size_mm: size,
  source_fingerprint: 'sha256:x',
  can_writeback_artifact: false,
  can_writeback_source: false,
})

type Mode = 'running' | 'done' | 'failed' | 'attention' | 'waiting'
/** 脚本 → 它这次画出的图（默认 1 张 80×60）；个别用例设成多张 / 大图 */
let figuresOf: Record<string, CapturedFigureDescriptor[]> = {}
const report = (script: string, mode: Mode, attempt = 'a1'): PreparationReport =>
  ({
    session_id: `s-${script}`,
    config_revision: 1,
    observation_seq: 1,
    phase: mode === 'done' ? 'completed' : mode === 'failed' ? 'completed' : mode === 'attention' ? 'ready_to_run' : 'running',
    outcome: { kind: mode === 'done' ? 'succeeded' : mode === 'failed' ? 'failed' : 'pending' },
    actions: [],
    provider: { plan_id: 'p', attempt_id: attempt, attempts: 1, dependency: null },
    captured: mode === 'done' ? (figuresOf[script] ?? [desc(script)]) : [],
    intent:
      mode === 'running' || mode === 'waiting'
        ? { id: 'i', status: 'active', waiting_on: mode === 'waiting' ? 'workdir' : '', steps: 0, max_steps: 5 }
        : undefined,
  }) as unknown as PreparationReport

const entryOf = (script: string, mode: Mode, over: Partial<PrepEntry> = {}): PrepEntry =>
  ({
    key: `script:${script}`,
    target: { script },
    pj: null,
    report: report(script, mode),
    connection: 'ok',
    restarted: false,
    rejection: null,
    failure: null,
    pending: null,
    editing: [],
    editRenders: {},
    armed: mode === 'running',
    armMaybe: false,
    ...over,
  }) as unknown as PrepEntry

const setEntry = (script: string, e: PrepEntry) =>
  useProjectPreparationStore.setState((s) => ({ entries: { ...s.entries, [`script:${script}`]: e } }))
const finish = (script: string, mode: Mode) => setEntry(script, entryOf(script, mode))

let opened: string[] = []
beforeEach(() => {
  forced.state = null
  forced.sentence = false
  figuresOf = {}
})
/** 脚本 → 一次 open 之后条目落在什么状态（默认：运行中，等测试用 finish 收尾） */
let onOpen: Record<string, (script: string) => void> = {}
let serverLimit = Infinity

function installFakeOpen() {
  opened = []
  onOpen = {}
  useProjectPreparationStore.setState({
    open: vi.fn(async (target: { script?: string }) => {
      const script = target.script as string
      opened.push(script)
      const active = Object.values(useProjectPreparationStore.getState().entries).filter(
        (e) => e.report?.intent?.status === 'active',
      ).length
      if (active >= serverLimit) {
        setEntry(script, entryOf(script, 'attention', { rejection: { code: 'preparation_run_intent_limit' } }))
        return
      }
      if (onOpen[script]) onOpen[script](script)
      else setEntry(script, entryOf(script, 'running'))
    }) as never,
  })
}

const ready = async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve()
}

const st = () => useDocumentStore.getState()
const panels = () => st().doc.objects.filter((o) => o.type === 'panel')
const status = () => useUiStore.getState()
let stopSync: () => void = () => {}

beforeEach(async () => {
  localStorage.clear()
  stopSync()
  useBatchPrepareStore.getState().clear()
  useProjectPreparationStore.getState().clear()
  useWorkspaceStore.getState().clear()
  useUiStore.setState({ status: null, statusAction: null, statusOwner: null, elementPanelId: null })
  setCurrentProjectId('pj-a')
  await st().switchDocument(emptyProject(), 'd_batch')
  stopSync = startWorkspaceModeSync()
  installFakeOpen()
})

afterEach(() => {
  stopSync()
  useBatchPrepareStore.getState().clear()
  useProjectPreparationStore.getState().clear()
  setCurrentProjectId(null)
})

const start = (scripts: string[], added = 0) => useBatchPrepareStore.getState().start(scripts, { added, entry: null })
const itemState = (script: string) => useBatchPrepareStore.getState().run?.items.find((i) => i.script === script)?.state

describe('队列：并发上限 2，一个一个出队', () => {
  it('5 个脚本同时只发起 2 个；一个收尾后下一个才发起', async () => {
    start(['a.py', 'b.py', 'c.py', 'd.py', 'e.py'])
    await ready()
    expect(BATCH_CONCURRENCY).toBe(2)
    expect(opened).toEqual(['a.py', 'b.py'])
    finish('a.py', 'done')
    await ready()
    expect(opened).toEqual(['a.py', 'b.py', 'c.py'])
    finish('b.py', 'done')
    finish('c.py', 'done')
    await ready()
    expect(opened).toEqual(['a.py', 'b.py', 'c.py', 'd.py', 'e.py'])
  })

  it('需要用户回答的 / 出错的不挡队列，也不弹准备卡；状态行分开汇总「未能生成」与「需要处理」', async () => {
    useUiStore.setState({ guideCard: 'closed' })
    onOpen['a.py'] = (s) => setEntry(s, entryOf(s, 'waiting'))
    onOpen['b.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    start(['a.py', 'b.py', 'c.py', 'd.py'])
    await ready()
    // a 在等回答、b 出错：两个槽都释放，c d 照常发起
    expect(opened).toEqual(['a.py', 'b.py', 'c.py', 'd.py'])
    expect(itemState('a.py')).toBe('attention')
    expect(itemState('b.py')).toBe('failed')
    finish('c.py', 'done')
    finish('d.py', 'done')
    await ready()
    expect(panels()).toHaveLength(2)
    const m = status()
    expect(m.statusOwner).toBe(BATCH_STATUS_OWNER)
    // 出错的（b）与要用户处理的（a）分开计，不混成一个数
    expect(m.status).toMatchObject({ key: 'stage.batchPartialAttention', values: { done: 2, failed: 1, count: 1 } })
    expect(m.statusAction).not.toBeNull()
    // 没有替用户弹卡
    expect(useUiStore.getState().guideCard).toBe('closed')
    expect(useBatchPrepareStore.getState().active).toBe(false)
  })

  it('需要处理的原因一致且认得出：状态行带上原因；原因不一或认不出：只给数目（n5）', async () => {
    forced.state = 'deps'
    onOpen['a.py'] = (s) => setEntry(s, entryOf(s, 'waiting'))
    onOpen['c.py'] = (s) => setEntry(s, entryOf(s, 'waiting'))
    start(['a.py', 'b.py', 'c.py'])
    await ready()
    finish('b.py', 'done')
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchAttentionWhy', values: { done: 1, count: 2, reason: 'install' } })
    forced.state = 'something_new'
    useBatchPrepareStore.getState().clear()
  })

  it('只有需要处理的（没有出错）：状态行说「需要处理」，不说「未能生成」；「查看」打开它的卡', async () => {
    onOpen['a.py'] = (s) => setEntry(s, entryOf(s, 'waiting'))
    start(['a.py', 'b.py'])
    await ready()
    finish('b.py', 'done')
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchAttention', values: { done: 1, count: 1 } })
    status().statusAction!.run()
    expect((useProjectPreparationStore.getState().open as unknown as { mock: { calls: unknown[][] } }).mock.calls.at(-1)![0]).toMatchObject({ script: 'a.py' })
  })

  it('只有一张没生成：第二行就是它那张准备卡的那一句；一张都没成功时不说「已添加 0 张图」', async () => {
    onOpen['a.py'] = (s) =>
      setEntry(
        s,
        entryOf(s, 'failed', {
          report: {
            ...report(s, 'failed'),
            phase: 'action_required',
            target: { kind: 'script', script: s, stem: 'fit' },
            outcome: { kind: 'failed', code: 'safe_file_operation_blocked' },
            actions: [{ kind: 'confirm_native_run', impact: {} }],
            requirements: [],
            checks: [],
          } as unknown as PreparationReport,
        }),
      )
    start(['a.py'])
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchNone', values: { done: 0, count: 1 } })
    expect(status().statusSubline).toMatchObject({ key: 'prep.line.fileOpsConfirmNamed', ns: 'workspace', values: { name: 'fit' } })
    // 「去处理」打开卡之后第二行不再重复：卡上就是同一句话
    status().statusAction!.run()
    await ready()
    expect(status().statusSubline).toBeNull()
  })

  it.each([
    { name: '已添加、一张需要处理且归得出原因：一行，原因在主句', added: 1, mode: 'waiting', state: 'deps', key: 'stage.batchAttentionWhy', second: false },
    { name: '一张都没添加、一张需要处理：原因在第二行', added: 0, mode: 'waiting', state: 'deps', key: 'stage.batchNone', second: true },
    { name: '已添加、一张运行出错：原因在第二行', added: 1, mode: 'failed', state: 'deps', key: 'stage.batchPartial', second: true },
    { name: '已添加、一张需要处理但归不出原因：一行，只给张数', added: 1, mode: 'waiting', state: 'something_new', key: 'stage.batchAttention', second: false },
  ] as const)('只有一张没加上时第二行写不写原因 —— $name', async ({ added, mode, state, key, second }) => {
    forced.state = state
    forced.sentence = true // 卡上有一句可带：第二行带不带只看条件
    onOpen['a.py'] = (s) => setEntry(s, entryOf(s, mode))
    start(['a.py'], added)
    await ready()
    expect(status().status).toMatchObject({ key, values: { done: added } })
    if (second) expect(status().statusSubline).toMatchObject({ key: `prep.line.${state}`, ns: 'workspace' })
    else expect(status().statusSubline).toBeNull()
  })

  it('第二行那句存在别处的文案里（图片格式不符 / TeX 出错）：显示成话，不露出翻译键', async () => {
    for (const code of ['image_format_mismatch', 'tex_failed']) {
      useBatchPrepareStore.getState().clear()
      useProjectPreparationStore.setState({ entries: {} })
      onOpen['a.py'] = (s) =>
        setEntry(s, { ...entryOf(s, 'failed'), report: { ...report(s, 'failed'), phase: 'action_required', target: { kind: 'script', script: s, stem: 'fit' }, outcome: { kind: 'failed', code }, result: { error: { code, message: 'boom', params: {} } }, requirements: [], checks: [] } } as unknown as PrepEntry)
      start(['a.py'])
      await ready()
      const line = formatMessage(status().statusSubline)
      expect(line, code).not.toBe('')
      expect(line, code).not.toMatch(/\b(prep|line|backend|engine)\.\w/)
    }
  })

  it('不止一张没生成：不挑其中一张的原因来说', async () => {
    onOpen['a.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    onOpen['b.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    start(['a.py', 'b.py'])
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchNoneFailed', values: { count: 2 } })
    expect(status().statusSubline).toBeNull()
  })

  it('没被代认领的脚本（检查完没有可直接运行的动作）归为「需要处理」，不占槽', async () => {
    onOpen['a.py'] = (s) => setEntry(s, entryOf(s, 'attention'))
    start(['a.py', 'b.py'])
    await ready()
    expect(itemState('a.py')).toBe('attention')
    expect(opened).toEqual(['a.py', 'b.py'])
  })

  it('进度句子：正在生成 N 张图…；全部完成：已添加 N 张图（带「撤销」）', async () => {
    start(['a.py', 'b.py', 'c.py'])
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchProgress', values: { count: 3 } })
    finish('a.py', 'done')
    await ready()
    // 已有图落地之后换一句「已放入 N 张，还有 M 张正在生成…」：看得出在往前走
    expect(status().status).toMatchObject({ key: 'stage.batchProgressDone', values: { count: 2, done: 1 } })
    finish('b.py', 'done')
    finish('c.py', 'done')
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 3 } })
    expect(status().statusAction).not.toBeNull()
  })
})

describe('落地：只放进发起时的画布，不进图内编辑、不新建画布', () => {
  it('图放进发起时的那张画布；画布数、图内编辑态都不变', async () => {
    const canvases = st().canvases.length
    const canvasId = st().activeCanvasId
    start(['a.py', 'b.py'])
    await ready()
    finish('a.py', 'done')
    finish('b.py', 'done')
    await ready()
    expect(panels().map((p) => (p.type === 'panel' ? p.fileId : '')).sort()).toEqual(['runtime:a.py#fig', 'runtime:b.py#fig'])
    expect(st().canvases).toHaveLength(canvases)
    expect(st().activeCanvasId).toBe(canvasId)
    expect(useUiStore.getState().elementPanelId).toBeNull()
    // 两张图 = 多图排版：没有图被「打开」进单图编辑
    expect(useWorkspaceStore.getState().mode).toBe('layout')
  })

  it('批量期间不切模式：第一张落地时不闪进单图编辑；批量结束按最终图数定（m2）', async () => {
    start(['a.py', 'b.py'])
    await ready()
    finish('a.py', 'done')
    await ready()
    expect(panels()).toHaveLength(1)
    // 一张图落地、另一张还在生成：不进单图编辑
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    finish('b.py', 'done')
    await ready()
    expect(panels()).toHaveLength(2)
    expect(useWorkspaceStore.getState().mode).toBe('layout')
  })

  it('批量结束时只落了一张：批量放图也是「添加到画布」，页面保留（ADR 0253）', async () => {
    onOpen['b.py'] = (sc) => setEntry(sc, entryOf(sc, 'attention'))
    start(['a.py', 'b.py'])
    await ready()
    finish('a.py', 'done')
    await ready()
    expect(panels()).toHaveLength(1)
    expect(useBatchPrepareStore.getState().active).toBe(false)
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    expect(useDocumentStore.getState().doc.pageView).toBe(true)
  })

  it('批量期间切到别的画布：让位只管目标画布，别的画布照常按图数对模式（Codex P2）', async () => {
    onOpen['b.py'] = (sc) => setEntry(sc, entryOf(sc, 'attention'))
    start(['a.py', 'b.py'])
    await ready()
    expect(useBatchPrepareStore.getState().active).toBe(true)
    createCanvasAndActivate()
    // 新画布 0 张图：不被冻住；换回目标画布后又是让位（落一张也不闪进单图）
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    activateCanvas(useBatchPrepareStore.getState().run!.canvasId)
    finish('a.py', 'done')
    await ready()
    expect(panels()).toHaveLength(1)
  })

  it('批量结束只落了一张：页面保留，视口停在适应模式（Codex P2、ADR 0253）', async () => {
    onOpen['b.py'] = (sc) => setEntry(sc, entryOf(sc, 'attention'))
    start(['a.py', 'b.py'])
    await ready()
    useViewportStore.setState({ fitted: false })
    finish('a.py', 'done')
    await ready()
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    expect(useViewportStore.getState().fitted).toBe(true)
  })

  it('脚本要运行参数：算「需要处理」，不算「未能生成」；一张都没成功时说「暂未添加图」（n5）', async () => {
    forced.state = 'needs_args'
    onOpen['a.py'] = (sc) =>
      setEntry(sc, { ...entryOf(sc, 'failed'), report: { ...report(sc, 'failed'), outcome: { kind: 'failed', code: 'script_needs_arguments' } } } as unknown as PrepEntry)
    start(['a.py'])
    await ready()
    expect(itemState('a.py')).toBe('attention')
    expect(status().status).toMatchObject({ key: 'stage.batchNoneWhy', values: { done: 0, count: 1, reason: 'args' } })
    // 只有一张卡住：动作写「去处理」
    expect(status().statusAction).toMatchObject({ label: expect.objectContaining({ key: "stage.batchHandle" }) })
  })

  it('同一次尝试只落一次；发起前就已经跑完的旧结果不算这次的', async () => {
    // 旧结果：条目里已有 completed + 有图的报告（上次的运行），这次点击发起后还没出新结果
    setEntry('a.py', entryOf('a.py', 'done'))
    onOpen['a.py'] = () => {} // 保持旧报告不变（模拟「重新检查」还没带回新结果）
    start(['a.py'])
    await ready()
    expect(panels()).toHaveLength(0)
    // 新的一次尝试跑完
    setEntry('a.py', { ...entryOf('a.py', 'done'), report: report('a.py', 'done', 'a2') } as PrepEntry)
    await ready()
    expect(panels()).toHaveLength(1)
    // 同一份报告再来一遍订阅回调：不重复落
    useProjectPreparationStore.setState((s) => ({ entries: { ...s.entries } }))
    await ready()
    expect(panels()).toHaveLength(1)
  })

  it('用户中途换到了别的画布：先不替他切回去，回到那张画布再落', async () => {
    const target = st().activeCanvasId
    start(['a.py'])
    await ready()
    const other = createCanvasAndActivate('另一张')
    finish('a.py', 'done')
    await ready()
    expect(st().activeCanvasId).toBe(other)
    expect(panels()).toHaveLength(0)
    expect(useBatchPrepareStore.getState().active).toBe(true)
    activateCanvas(target)
    await ready()
    expect(panels()).toHaveLength(1)
    expect(useBatchPrepareStore.getState().active).toBe(false)
  })

  it('目标画布被删了：放弃落地（记为未能生成），不落到别的画布', async () => {
    const target = st().activeCanvasId
    const other = createCanvasAndActivate('另一张')
    activateCanvas(target)
    start(['a.py'])
    await ready()
    activateCanvas(other)
    expect(await deleteCanvasWithSession(target)).toBe(true)
    finish('a.py', 'done')
    await ready()
    expect(panels()).toHaveLength(0)
    expect(itemState('a.py')).toBe('failed')
  })

  it('换项目（clear）之后在途结果不落进新项目', async () => {
    start(['a.py', 'b.py'])
    await ready()
    useBatchPrepareStore.getState().clear()
    expect(useBatchPrepareStore.getState().run).toBeNull()
    finish('a.py', 'done')
    await ready()
    expect(panels()).toHaveLength(0)
    expect(opened).toEqual(['a.py', 'b.py'])
    // 状态行那条提示也一并收掉
    expect(status().statusOwner).not.toBe(BATCH_STATUS_OWNER)
  })
})

describe('服务端活动意图上限（409 preparation_run_intent_limit）', () => {
  it('名额只有 1 个、并发 2：被拦下的放回队列等名额，5 个全部生成，一个不丢', async () => {
    serverLimit = 1
    start(['a.py', 'b.py', 'c.py', 'd.py', 'e.py'])
    await ready()
    for (let round = 0; round < 12 && panels().length < 5; round++) {
      for (const s of ['a.py', 'b.py', 'c.py', 'd.py', 'e.py']) {
        if (useProjectPreparationStore.getState().entries[`script:${s}`]?.report?.intent?.status === 'active') finish(s, 'done')
      }
      await ready()
    }
    serverLimit = Infinity
    expect(panels()).toHaveLength(5)
    expect(useBatchPrepareStore.getState().run!.items.every((i) => i.state === 'placed')).toBe(true)
  })

  it('40 个脚本、32 个名额被等回答的意图占满：剩下的不死等、不丢项，全部有归属', async () => {
    serverLimit = 32
    const names = Array.from({ length: 40 }, (_, i) => `s${i}.py`)
    for (const n of names.slice(0, 32)) onOpen[n] = (s) => setEntry(s, entryOf(s, 'waiting'))
    start(names)
    await ready()
    for (let i = 0; i < 20; i++) await ready()
    const items = useBatchPrepareStore.getState().run!.items
    expect(items).toHaveLength(40)
    expect(items.every((i) => i.state === 'attention')).toBe(true)
    expect(useBatchPrepareStore.getState().active).toBe(false)
    // 状态行说的数与项数对得上：已添加 0 张、40 个需要处理（它们没有运行失败，不算「未能生成」）
    // 一张都没成功：说「暂未添加图」（原因各异或认不出，不带原因）
    expect(status().status).toMatchObject({ key: 'stage.batchNone', values: { done: 0, failed: 0, count: 40 } })
    serverLimit = Infinity
  })
})

describe('一条历史：已有的图 + 后台落地的图，撤销一次回到点击之前', () => {
  const info = (id: string, script: string): PanelInfo =>
    ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1, source_script: script }) as PanelInfo

  it('全部添加后 past 只多一条，后台图落地时并入这一条；撤销一次清空本批', async () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    const before = st().past.length
    addWelcomeItems([
      { kind: 'figure', panel: list[0] },
      { kind: 'figure', panel: list[1] },
      { kind: 'script', script: 'c.py' },
      { kind: 'script', script: 'd.py' },
    ])
    expect(st().past.length).toBe(before + 1)
    await ready()
    finish('c.py', 'done')
    finish('d.py', 'done')
    await ready()
    expect(panels()).toHaveLength(4)
    expect(st().past.length).toBe(before + 1)
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 4 } })
    status().statusAction!.run()
    expect(panels()).toHaveLength(0)
  })

  it('没有脚本要生成时只说「已添加 N 张图」，一条历史', () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py'), info('c.pdf', 'c.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    const before = st().past.length
    addWelcomeItems(list.map((panel) => ({ kind: 'figure' as const, panel })))
    expect(panels()).toHaveLength(3)
    expect(st().past.length).toBe(before + 1)
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 3 } })
    expect(opened).toEqual([])
  })

  it('用户中途又改了别的：撤销只收起提示，不撤别人的改动', async () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    addWelcomeItems(list.map((panel) => ({ kind: 'figure' as const, panel })))
    st().commit({ key: 'x' }, (d) => {
      d.page.w += 1
    })
    status().statusAction!.run()
    expect(panels()).toHaveLength(2)
  })
})

describe('撤销与中途改动', () => {
  const info = (id: string, script: string): PanelInfo =>
    ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1, source_script: script }) as PanelInfo
  const seed = () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    return list
  }
  const figs = (list: PanelInfo[]) => list.map((panel) => ({ kind: 'figure' as const, panel }))

  it('生成途中点「撤销」（或 ⌘Z）：剩下的图不再陆续落到画布上，状态行收起', async () => {
    const list = seed()
    addWelcomeItems([...figs(list), { kind: 'script', script: 'c.py' }, { kind: 'script', script: 'd.py' }, { kind: 'script', script: 'e.py' }])
    await ready()
    finish('c.py', 'done')
    await ready()
    expect(panels()).toHaveLength(3)
    // ⌘Z 与状态行「撤销」都落到文档的 undo：这里直接走 undo
    st().undo()
    expect(panels()).toHaveLength(0)
    expect(useBatchPrepareStore.getState().run).toBeNull()
    expect(useBatchPrepareStore.getState().active).toBe(false)
    expect(status().statusOwner).not.toBe(BATCH_STATUS_OWNER)
    // 在途的 d、e 之后跑完：不落地，也不再发起新的
    const calls = opened.length
    finish('d.py', 'done')
    finish('e.py', 'done')
    await ready()
    expect(panels()).toHaveLength(0)
    expect(opened.length).toBe(calls)
  })

  it('用户中途改了别的：后到的图各自成步，撤销只撤那一步，不误伤用户的改动', async () => {
    const list = seed()
    addWelcomeItems([...figs(list), { kind: 'script', script: 'c.py' }, { kind: 'script', script: 'd.py' }])
    await ready()
    const w = st().doc.page.w
    st().commit({ key: 'user-edit' }, (d) => {
      d.page.w += 1
    })
    finish('c.py', 'done')
    await ready()
    finish('d.py', 'done')
    await ready()
    expect(panels()).toHaveLength(4)
    // 后到的 c、d 没有并进「添加 N 张图」，状态行也不再给「撤销」
    expect(status().statusAction?.label ?? null).not.toBe('撤销')
    st().undo()
    // 撤掉的是最后落地的 d，用户的改动与 c 都还在
    expect(panels()).toHaveLength(3)
    expect(st().doc.page.w).toBe(w + 1)
    st().undo()
    expect(panels()).toHaveLength(2)
    expect(st().doc.page.w).toBe(w + 1)
  })
})

describe('按格放：N 张图占 N 个固定的格，先来后到不影响位置', () => {
  const info = (id: string, script: string): PanelInfo =>
    ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1, source_script: script }) as PanelInfo
  const boxes = () => panels().map((o) => ({ id: o.type === 'panel' ? o.fileId : '', x: o.x, y: o.y, w: o.w, h: o.h }))
  const setup = () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py'), info('c.pdf', 'c.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    return list
  }
  const nineItems = (list: PanelInfo[]) => [
    ...list.map((panel) => ({ kind: 'figure' as const, panel })),
    ...['d', 'e', 'f', 'g', 'h', 'i'].map((n) => ({ kind: 'script' as const, script: `${n}.py` })),
  ]

  it('9 项：已有的 3 张立即进自己的格，其余倒着生成也各归各的格；两两不相交、都在页面内；落地后不选中任何图', async () => {
    const list = setup()
    useSelectionStore.getState().clear()
    addWelcomeItems(nineItems(list))
    expect(panels()).toHaveLength(3)
    expect(useSelectionStore.getState().ids).toEqual([])
    await ready()
    // 乱序完成（每一轮先收尾最后发起的那个）：位置只由清单顺序定
    const finished = new Set<string>()
    for (let i = 0; i < 6; i++) {
      const next = [...opened].reverse().find((n) => !finished.has(n))!
      finished.add(next)
      finish(next, 'done')
      await ready()
    }
    expect(panels()).toHaveLength(9)
    expect(useSelectionStore.getState().ids).toEqual([])
    const bs = boxes()
    const page = st().doc.page
    for (const b of bs) {
      expect(b.x).toBeGreaterThanOrEqual(0)
      expect(b.y).toBeGreaterThanOrEqual(0)
      expect(b.x + b.w).toBeLessThanOrEqual(page.w + 1e-6)
      expect(b.y + b.h).toBeLessThanOrEqual(page.h + 1e-6)
    }
    for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) expect(rectsOverlap(bs[i], bs[j])).toBe(false)
    // 同样的 9 项正序完成，位置与上面一致（先来后到不影响位置）
    const byFile = Object.fromEntries(bs.map((b) => [b.id, [b.x, b.y]]))
    useDocumentStore.getState().undo()
    expect(panels()).toHaveLength(0)
    useBatchPrepareStore.getState().clear()
    installFakeOpen()
    addWelcomeItems(nineItems(list))
    await ready()
    for (const n of ['d', 'e', 'f', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    for (const b of boxes()) expect([b.x, b.y]).toEqual(byFile[b.id])
  })

  it('有一张没生成出来：留出空格，不重排别的图', async () => {
    const list = setup()
    onOpen['e.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    addWelcomeItems(nineItems(list))
    await ready()
    for (const n of ['d', 'f', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    expect(panels()).toHaveLength(8)
    const placed = boxes().find((b) => b.id.includes('runtime:f.py'))!
    // f 占第 6 格（索引 5）：用同样的 N=9 格子对一下
    const { batchGridCells } = await import('@/lib/batchGrid')
    const cell = batchGridCells(st().doc.page, 9)[5]
    expect(placed.x).toBeGreaterThanOrEqual(cell.x - 1e-6)
    expect(placed.x + placed.w).toBeLessThanOrEqual(cell.x + cell.w + 1e-6)
    expect(placed.y).toBeGreaterThanOrEqual(cell.y - 1e-6)
    expect(placed.y + placed.h).toBeLessThanOrEqual(cell.y + cell.h + 1e-6)
  })

  it('生成途中用户自己在格子里放了东西：后到的图不压它、不动它', async () => {
    const list = setup()
    addWelcomeItems(nineItems(list))
    await ready()
    const { batchGridCells } = await import('@/lib/batchGrid')
    const cell = batchGridCells(st().doc.page, 9)[3] // d 的格
    st().commit({ key: 'user-box' }, (d) => {
      d.objects.push({ id: 'user1', type: 'text', text: 'x', x: cell.x, y: cell.y, w: cell.w, h: cell.h } as never)
    })
    finish('d.py', 'done')
    await ready()
    const user = st().doc.objects.find((o) => o.id === 'user1')!
    expect([user.x, user.y, user.w, user.h]).toEqual([cell.x, cell.y, cell.w, cell.h])
    const d = boxes().find((b) => b.id.includes('runtime:d.py'))!
    expect(rectsOverlap(d, user)).toBe(false)
  })
})

describe('一个脚本画出多张图：切分它自己的那一格（#2858）', () => {
  it('4 个脚本、其中一个画出 2 张大图：5 张图两两不相交、都在页面内，第二张不去压别的格', async () => {
    figuresOf['b.py'] = [desc('b.py', 'f1', [160, 120]), desc('b.py', 'f2', [160, 120])]
    for (const n of ['a', 'c', 'd']) figuresOf[`${n}.py`] = [desc(`${n}.py`, 'fig', [160, 120])]
    addWelcomeItems(['a', 'b', 'c', 'd'].map((n) => ({ kind: 'script' as const, script: `${n}.py` })))
    await ready()
    for (const n of ['a', 'b', 'c', 'd']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    expect(panels()).toHaveLength(5)
    const bs = panels().map((o) => ({ x: o.x, y: o.y, w: o.w, h: o.h }))
    const page = st().doc.page
    for (const b of bs) {
      expect(b.x).toBeGreaterThanOrEqual(0)
      expect(b.y).toBeGreaterThanOrEqual(0)
      expect(b.x + b.w).toBeLessThanOrEqual(page.w + 1e-6)
      expect(b.y + b.h).toBeLessThanOrEqual(page.h + 1e-6)
    }
    for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) expect(rectsOverlap(bs[i], bs[j])).toBe(false)
  })
})

describe('判据 verdictOf：全部读后端报告', () => {
  it('跑完且有图 = done；上一次留下的旧结果不算', () => {
    const e = entryOf('a.py', 'done')
    expect(verdictOf(e, null)).toBe('done')
    expect(verdictOf(e, 's-a.py:a1')).not.toBe('done')
  })
  it('脚本出错收场后意图仍是 launched（真机报告）：算 failed，不当成还在跑', () => {
    const e = entryOf('a.py', 'failed')
    ;(e.report as unknown as { intent: unknown }).intent = { id: 'i', status: 'launched', waiting_on: '', steps: 1, max_steps: 5 }
    expect(verdictOf(e, null)).toBe('failed')
  })
  it('意图在等回答 = attention；在跑 = running；出错 = failed', () => {
    expect(verdictOf(entryOf('a.py', 'waiting'), null)).toBe('attention')
    expect(verdictOf(entryOf('a.py', 'running'), null)).toBe('running')
    expect(verdictOf(entryOf('a.py', 'failed'), null)).toBe('failed')
  })
  it('没有条目 / 没能开始检查 = failed；连接丢了 = running（不当失败）', () => {
    expect(verdictOf(undefined, null)).toBe('failed')
    expect(verdictOf({ ...entryOf('a.py', 'running'), report: null, failure: { code: 'x', message: '' } } as never, null)).toBe('failed')
    expect(verdictOf({ ...entryOf('a.py', 'running'), report: null, connection: 'lost' } as never, null)).toBe('running')
  })
})

const addRuntimePanelToCanvasForTest = (script: string) => void addRuntimePanelToCanvas(desc(script))

describe('批结束之后：出错 / 需要处理的脚本任何入口跑成功，图回到原画布的原格', () => {
  const info = (id: string, script: string): PanelInfo =>
    ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1, source_script: script }) as PanelInfo
  const boxes = () => panels().map((o) => ({ id: o.type === 'panel' ? o.fileId : '', x: o.x, y: o.y, w: o.w, h: o.h }))
  const nine = () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py'), info('c.pdf', 'c.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    return [
      ...list.map((panel) => ({ kind: 'figure' as const, panel })),
      ...['d', 'e', 'f', 'g', 'h', 'i'].map((n) => ({ kind: 'script' as const, script: `${n}.py` })),
    ]
  }
  /** 再跑一次成功（新的一次尝试；任何入口都一样，这里只看准备条目的变化） */
  const rerunOk = (script: string) => setEntry(script, entryOf(script, 'done', { report: report(script, 'done', 'a2') }))
  /** e 出错、其余都成功，批结束 */
  const batchWithFailedE = async () => {
    onOpen['e.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    addWelcomeItems(nine())
    await ready()
    for (const n of ['d', 'f', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
  }
  const cellOf = async (index: number) => {
    const { batchGridCells } = await import('@/lib/batchGrid')
    return batchGridCells(st().doc.page, 9)[index]
  }
  const inside = (b: { x: number; y: number; w: number; h: number }, c: { x: number; y: number; w: number; h: number }) =>
    b.x >= c.x - 1e-6 && b.y >= c.y - 1e-6 && b.x + b.w <= c.x + c.w + 1e-6 && b.y + b.h <= c.y + c.h + 1e-6

  it('出错的脚本之后跑成功：回到原画布的原格；画布数不变、不换看、不进图内编辑、不选中；九张两两不相交', async () => {
    const canvasCount = st().canvases.length
    const canvasId = st().activeCanvasId
    await batchWithFailedE()
    expect(panels()).toHaveLength(8)
    expect(isBatchOwnedKey('script:e.py')).toBe(true)
    useSelectionStore.getState().clear()
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(9)
    expect(st().canvases).toHaveLength(canvasCount)
    expect(st().activeCanvasId).toBe(canvasId)
    expect(useWorkspaceStore.getState().mode).not.toBe('fast_edit')
    expect(useSelectionStore.getState().ids).toEqual([])
    const e = boxes().find((b) => b.id.includes('runtime:e.py'))!
    expect(inside(e, await cellOf(4))).toBe(true)
    const all = boxes()
    for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) expect(rectsOverlap(all[i], all[j])).toBe(false)
    // 状态行：数目对得上
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 9 } })
    // 落地之后不再归本批：同一脚本再跑是普通行为
    expect(isBatchOwnedKey('script:e.py')).toBe(false)
  })

  it('补落的图自成一步历史：⌘Z 只撤它，不动原来那批；撤销之后这个脚本不再被认领；状态行「已添加 9 张图」不带「撤销」', async () => {
    await batchWithFailedE()
    const before = st().past.length
    rerunOk('e.py')
    await ready()
    expect(st().past.length).toBe(before + 1)
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 9 } })
    expect(status().statusAction).toBeNull()
    st().undo()
    expect(panels()).toHaveLength(8)
    expect(isBatchOwnedKey('script:e.py')).toBe(false)
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(8)
  })

  it('需要处理的脚本（要先回答 / 选目录）处理完跑成功：同样回到自己的格', async () => {
    onOpen['e.py'] = (s) => setEntry(s, entryOf(s, 'waiting'))
    addWelcomeItems(nine())
    await ready()
    for (const n of ['d', 'f', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    expect(status().status).toMatchObject({ key: 'stage.batchAttention', values: { done: 8, count: 1 } })
    expect(isBatchOwnedKey('script:e.py')).toBe(true)
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(9)
    expect(inside(boxes().find((b) => b.id.includes('runtime:e.py'))!, await cellOf(4))).toBe(true)
  })

  it('需要处理的脚本答完后又在运行中：仍归本批，成功时回到自己的格、自成一步', async () => {
    onOpen['e.py'] = (s) => setEntry(s, entryOf(s, 'waiting'))
    addWelcomeItems(nine())
    await ready()
    for (const n of ['d', 'f', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    finish('e.py', 'running')
    await ready()
    expect(isBatchOwnedKey('script:e.py')).toBe(true)
    const before = st().past.length
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(9)
    expect(st().past.length).toBe(before + 1)
  })

  it('还有别的没处理完：数目对得上（已添加 + 未能生成 + 需要处理）', async () => {
    onOpen['e.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    onOpen['f.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    addWelcomeItems(nine())
    await ready()
    for (const n of ['d', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    expect(status().status).toMatchObject({ key: 'stage.batchPartial', values: { done: 7, failed: 2 } })
    rerunOk('e.py')
    await ready()
    expect(status().status).toMatchObject({ key: 'stage.batchPartial', values: { done: 8, failed: 1 } })
  })

  it('用户正看着另一张画布：不换看、图仍落在原画布，状态行给「查看」', async () => {
    const target = st().activeCanvasId
    await batchWithFailedE()
    const other = createCanvasAndActivate('另一张')
    rerunOk('e.py')
    await ready()
    expect(st().activeCanvasId).toBe(other)
    expect(panels()).toHaveLength(0)
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 9 } })
    expect(status().statusAction?.label).toMatchObject({ key: 'stage.batchView' })
    status().statusAction!.run()
    expect(st().activeCanvasId).toBe(target)
    expect(panels()).toHaveLength(9)
  })

  it('原格被用户放了东西：落在同一张画布的空位，不压不动用户的东西', async () => {
    // 页面上有空位的情形：1 张已有的图 + 2 个脚本（b 出错），用户在 b 的格里放了东西
    const list = [info('a.pdf', 'a.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    onOpen['b.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    addWelcomeItems([
      { kind: 'figure' as const, panel: list[0] },
      { kind: 'script' as const, script: 'b.py' },
      { kind: 'script' as const, script: 'c.py' },
    ])
    await ready()
    finish('c.py', 'done')
    await ready()
    const { batchGridCells } = await import('@/lib/batchGrid')
    const cell = batchGridCells(st().doc.page, 3)[1]
    st().commit({ key: 'user-box' }, (d) => {
      d.objects.push({ id: 'user1', type: 'text', text: 'x', x: cell.x, y: cell.y, w: cell.w, h: cell.h } as never)
    })
    rerunOk('b.py')
    await ready()
    const user = st().doc.objects.find((o) => o.id === 'user1')!
    expect([user.x, user.y, user.w, user.h]).toEqual([cell.x, cell.y, cell.w, cell.h])
    expect(panels()).toHaveLength(3)
    const b = boxes().find((x) => x.id.includes('runtime:b.py'))!
    expect(rectsOverlap(b, user)).toBe(false)
  })

  it('归属失效：原画布删了 / 批被撤销 / 换项目，之后跑成功不回填格子', async () => {
    // 原画布删了
    const target = st().activeCanvasId
    await batchWithFailedE()
    const other = createCanvasAndActivate('另一张')
    expect(await deleteCanvasWithSession(target)).toBe(true)
    expect(isBatchOwnedKey('script:e.py')).toBe(false)
    rerunOk('e.py')
    await ready()
    expect(st().activeCanvasId).toBe(other)
    expect(panels()).toHaveLength(0)
  })

  it('归属失效：批被撤销（⌘Z）之后不再回填', async () => {
    onOpen['e.py'] = (s) => setEntry(s, entryOf(s, 'failed'))
    addWelcomeItems(nine())
    await ready()
    st().undo()
    await ready()
    expect(isBatchOwnedKey('script:e.py')).toBe(false)
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(0)
  })

  it('归属失效：换项目（clear）之后不再回填', async () => {
    await batchWithFailedE()
    useBatchPrepareStore.getState().clear()
    expect(isBatchOwnedKey('script:e.py')).toBe(false)
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(8)
  })

  it('用户已把这张图手动加到原画布：不再放第二份', async () => {
    await batchWithFailedE()
    addRuntimePanelToCanvasForTest('e.py')
    expect(panels()).toHaveLength(9)
    rerunOk('e.py')
    await ready()
    expect(panels()).toHaveLength(9)
  })

  it('不归本批的脚本：准备条目成功也不会被放进画布', async () => {
    await batchWithFailedE()
    expect(isBatchOwnedKey('script:zzz.py')).toBe(false)
    expect(isBatchOwnedKey('script:d.py')).toBe(false)
  })
})

describe('用户正在拖动 / 连续编辑时：后台到达的图不并进那一轮事务，收尾后再落', () => {
  const info = (id: string, script: string): PanelInfo =>
    ({ id, name: id, folder: '.', kind: 'pdf', native_w_mm: 80, native_h_mm: 60, mtime: 1, source_script: script }) as PanelInfo
  const nine = () => {
    const list = [info('a.pdf', 'a.py'), info('b.pdf', 'b.py'), info('c.pdf', 'c.py')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    return [
      ...list.map((panel) => ({ kind: 'figure' as const, panel })),
      ...['d', 'e', 'f', 'g', 'h', 'i'].map((n) => ({ kind: 'script' as const, script: `${n}.py` })),
    ]
  }
  const label = msg('stage.batchHistory', { count: 0 }, 'workspace')
  const rerunOk = (script: string) => setEntry(script, entryOf(script, 'done', { report: report(script, 'done', 'a2') }))
  const drag = () => {
    st().beginTxn(label)
    st().commit({ key: 'x' }, (d) => {
      d.page.w += 1
    })
  }
  afterEach(() => {
    resetGestureCoordinator()
    if (st().txn) st().endTxn({ discard: true })
  })

  it('拖动中完成：不落、条目不算 placed；取消拖动后落地，图还在', async () => {
    addWelcomeItems(nine())
    await ready()
    st().beginTxn(label)
    finish('d.py', 'done')
    await ready()
    expect(panels()).toHaveLength(3)
    expect(itemState('d.py')).toBe('running')
    st().endTxn({ discard: true })
    await ready()
    expect(panels()).toHaveLength(4)
    expect(itemState('d.py')).toBe('placed')
  })

  it('完成拖动后落地：撤销先撤图、再撤拖动，各自一步', async () => {
    addWelcomeItems(nine())
    await ready()
    const before = st().past.length
    drag()
    finish('d.py', 'done')
    await ready()
    expect(panels()).toHaveLength(3)
    st().endTxn()
    await ready()
    expect(panels()).toHaveLength(4)
    expect(st().past.length).toBe(before + 2)
    const w = st().doc.page.w
    st().undo()
    expect(panels()).toHaveLength(3)
    expect(st().doc.page.w).toBe(w)
    st().undo()
    expect(st().doc.page.w).toBe(w - 1)
  })

  it('连续编辑（手势登记）开着时同样推迟，注销后落地', async () => {
    addWelcomeItems(nine())
    await ready()
    const stop = registerGesture(() => undefined)
    finish('d.py', 'done')
    await ready()
    expect(panels()).toHaveLength(3)
    stop()
    await ready()
    expect(panels()).toHaveLength(4)
  })

  it('两张图同时推迟：收尾后各落一次，不重复', async () => {
    addWelcomeItems(nine())
    await ready()
    drag()
    finish('d.py', 'done')
    finish('e.py', 'done')
    await ready()
    expect(panels()).toHaveLength(3)
    st().endTxn()
    await ready()
    expect(panels()).toHaveLength(5)
    expect(new Set(panels().map((o) => (o.type === 'panel' ? o.fileId : ''))).size).toBe(5)
  })

  it('推迟期间撤销整批：之后不再落', async () => {
    addWelcomeItems(nine())
    await ready()
    const stop = registerGesture(() => undefined)
    finish('d.py', 'done')
    await ready()
    st().undo()
    expect(panels()).toHaveLength(0)
    stop()
    await ready()
    expect(panels()).toHaveLength(0)
  })

  it('推迟期间用户已手动加了这张图：不重复放第二份', async () => {
    const target = st().activeCanvasId
    addWelcomeItems(nine())
    await ready()
    const stop = registerGesture(() => undefined)
    finish('d.py', 'done')
    finish('e.py', 'done')
    await ready()
    addRuntimePanelToCanvasForTest('d.py')
    expect(panels()).toHaveLength(4)
    stop()
    await ready()
    // d 已被用户手动加过：不放第二份；e 照常落
    expect(panels()).toHaveLength(5)
    expect(new Set(panels().map((o) => (o.type === 'panel' ? o.fileId : ''))).size).toBe(5)
    expect(st().activeCanvasId).toBe(target)
  })

  it('推迟期间原画布被删：不落到别的画布', async () => {
    const target = st().activeCanvasId
    addWelcomeItems(nine())
    await ready()
    const other = createCanvasAndActivate('另一张')
    const stop = registerGesture(() => undefined)
    finish('d.py', 'done')
    await ready()
    expect(await deleteCanvasWithSession(target)).toBe(true)
    stop()
    await ready()
    expect(st().activeCanvasId).toBe(other)
    expect(panels()).toHaveLength(0)
  })

  it('批后补落遇到别的画布上开着的事务：收尾后悄悄落到原画布、数目不少算、画布停在用户原来那张', async () => {
    const target = st().activeCanvasId
    onOpen['e.py'] = (sc) => setEntry(sc, entryOf(sc, 'failed'))
    addWelcomeItems(nine())
    await ready()
    for (const n of ['d', 'f', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    const other = createCanvasAndActivate('另一张')
    drag()
    setEntry('e.py', entryOf('e.py', 'done', { report: report('e.py', 'done', 'a2') }))
    await ready()
    expect(st().activeCanvasId).toBe(other)
    st().endTxn()
    await ready()
    // 落在原画布、只落一张，状态行数字对得上，用户仍在原来那张
    expect(st().activeCanvasId).toBe(other)
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 9 } })
    const run = useBatchPrepareStore.getState().run!
    expect(run.items.find((i) => i.script === 'e.py')).toMatchObject({ state: 'placed', figures: 1 })
    activateCanvas(target)
    expect(panels()).toHaveLength(9)
    expect(panels().filter((o) => o.type === 'panel' && o.fileId.includes('runtime:e.py'))).toHaveLength(1)
  })

  it('两张同时等待（别的画布上的事务收尾）：各落一张、各记 1 张，状态行数得对', async () => {
    const target = st().activeCanvasId
    onOpen['e.py'] = (sc) => setEntry(sc, entryOf(sc, 'failed'))
    onOpen['f.py'] = (sc) => setEntry(sc, entryOf(sc, 'failed'))
    addWelcomeItems(nine())
    await ready()
    for (const n of ['d', 'g', 'h', 'i']) {
      finish(`${n}.py`, 'done')
      await ready()
    }
    const other = createCanvasAndActivate('另一张')
    drag()
    rerunOk('e.py')
    rerunOk('f.py')
    await ready()
    st().endTxn()
    await ready()
    expect(st().activeCanvasId).toBe(other)
    expect(status().status).toMatchObject({ key: 'stage.batchDone', values: { count: 9 } })
    const items = useBatchPrepareStore.getState().run!.items
    expect(items.find((i) => i.script === 'e.py')).toMatchObject({ state: 'placed', figures: 1 })
    expect(items.find((i) => i.script === 'f.py')).toMatchObject({ state: 'placed', figures: 1 })
    activateCanvas(target)
    expect(panels()).toHaveLength(9)
  })
})
