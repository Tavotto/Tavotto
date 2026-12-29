import { create } from 'zustand'
import {
  ApiError,
  approveNativePending,
  buildNativeSession,
  cancelNativePending,
  cancelNativeSession,
  continueNativeSession,
  detachNativeSession,
  fetchNativePending,
  fetchNativeSessions,
  installNativeGgplotPackages,
  isNativeTerminal,
  startNativeGgplot,
  terminateNativeSession,
  type CapturedFigureDescriptor,
  type NativeGgplotLaunch,
  type NativePending,
  type NativeSessionInfo,
  type MissingInputOffer,
} from '@/lib/api'
import { addRuntimePanelToCanvas, focusLayoutPanel } from '@/store/workspace'
import { captureProjectEpoch, type ProjectEpochGuard } from '@/lib/projectEpoch'
import { useEnvStore } from '@/store/envStore'
import { findFigurePanel, getRestoreGate, useDocumentStore, whenDocumentReady } from '@/store/documentStore'
import { hasAcceptedFigureExecution } from '@/store/figureSnapshotInvalidation'
import { observeFigureExecution } from '@/lib/figureExecutionEvents'
import { registerNativeExecutionCapture } from '@/lib/nativeExecutionAdmission'
import { useFigurePickerStore } from '@/store/figurePickerStore'
import { useRenderStore } from '@/store/renderStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useScriptInputStore } from '@/store/scriptInputStore'
import { useSelectionStore } from '@/store/selectionStore'

/**
 * `tavotto run` 的桌面产品面（ADR 0021 §5 / §7 / §9）。
 *
 * 这个 store 端着两件互不相同的东西：
 *
 * 1. **待确认的交接队列**（`pendingQueue`）。CLI 已经起了 relay、写了
 *    descriptor，此刻正阻塞在「Waiting for Tavotto desktop…」上，而**用户的
 *    Python 一行都还没跑**——确认之后 sidecar 才 attach，attach 成功才是 CLI
 *    「可以开跑了」的信号。所以这一屏不是提示，是**闸**。
 *
 *    队列而不是单个：两个终端各跑一条 `tavotto run` 是后端明确支持的形态
 *    （`native_asset_conflict` 的文案就是为它写的）。留一个丢一个的话，被丢
 *    掉的那个终端只会一直挂着，直到 attach 超时，而界面上什么都没发生过。
 *
 * 2. **活着的会话**（`sessions`）。状态闭集十档由后端说了算，前端一档都不
 *    自己推——尤其是 `editable`：它等价于「停在屏障上」，而那是对端报上来的
 *    事实，不是这边按 state 猜出来的。
 *
 * 四条纪律（每条都有用例）：
 *
 * - **迟到的事件按 `sequence` 判**，不按到达顺序。SSE 断线重连之后会补发，
 *   而 EventSource 不保证补发与新事件的相对次序；照单全收的表现是脚本已经
 *   退出了、卡片却又变回「正在运行」。终态不回头是它的推论，另有一条用例。
 * - **项目代际**（`epoch`）：切项目时在途响应一律作废，绝不落进新项目
 *   （与 scriptRunStore / runtimeAssetStore 同一条）。
 * - **每条会话上的动作互斥**（`busy`）：continue / detach / terminate /
 *   build 共用一把闸。连点两次「继续运行脚本」在单 reader 传输上就是两条
 *   排队的请求，第二条的响应没有人等。
 * - **错误存 code + params，不存成品字符串**：这些卡片活得比一次渲染长，
 *   中途切语言时存好的字符串再也换不回来（与 scriptRunStore 同一条）。
 */

/** 后端的结构化错误：稳定 code + params；`message` 只是回退原文。 */
export interface NativeError {
  code: string
  message: string
  params?: Record<string, unknown>
}

const toNativeError = (e: unknown): NativeError => {
  const api = e instanceof ApiError ? e : null
  const body = (api?.body ?? {}) as { code?: string; params?: Record<string, unknown> }
  return {
    code: body.code ?? 'internal_error',
    message: e instanceof Error ? e.message : String(e),
    params: body.params,
  }
}

const baselineExecutions = new Set<string>()
// Pending approvals outlive the current project. Missing authority is explicit,
// so their later HTTP actions cannot assume the card belongs to this document.
const sessionProjects = new Map<string, string | null>()
/** 已知位置接得上时自动再跑的次数，按脚本记；脚本每次都真的执行一遍，不能一直跑下去 */
const autoReruns = new Map<string, number>()
const MAX_AUTO_RERUNS = 5
/** 自动恢复过的会话：事件与启动响应两条路都会走到，一次失败只许接一次 */
const autoRecovered = new Set<string>()
/** 指认弹窗正在替哪次运行问 */
let askedFor: { offer: MissingInputOffer; sessionId: string } | null = null
const nativeExecutionKey = (sessionId: string, executionId: string) => JSON.stringify([sessionId, executionId])
function observeNativeExecution(session: NativeSessionInfo, previous: NativeSessionInfo | undefined, pj: string | null): void {
  const fact = session.figure_snapshot_invalidation
  if (!fact) return
  const key = nativeExecutionKey(session.session_id, fact.execution_id)
  if (!previous) baselineExecutions.add(key)
  if (!baselineExecutions.has(key)) observeFigureExecution(fact, pj, 'user')
}

/**
 * ggplot2 会话缺包时的安装进展（「用 R 运行」，ADR 0224 修订）。按会话存：卡片是同一张，
 * 阶段只描述这张卡此刻在做什么。`failed` 存 code + params，不存成品文案（切语言要换得回来）。
 */
export type NativeGgplotSetup =
  | { phase: 'installing'; packages: string[] }
  | { phase: 'failed'; packages: string[]; error: NativeError }
  /** 装好了：有启动参数就紧接着重新运行（`running`），接不上才落到 `ready` 给「重新运行」 */
  | { phase: 'running'; packages: string[] }
  | { phase: 'ready'; packages: string[] }

/** 缺的包（`r_packages_missing` 一次列全 / `r_package_missing` 单个）；没有就是空数组 */
export function missingRPackages(session: NativeSessionInfo): string[] {
  const error = session.script_error
  if (session.capture_source !== 'ggplot2' || !error) return []
  const raw = error.code === 'r_packages_missing' ? error.params?.packages
    : error.code === 'r_package_missing' ? error.params?.package : undefined
  return typeof raw === 'string' ? raw.split(',').map((name) => name.trim()).filter(Boolean) : []
}

/** 装包落到的那一套 R 环境：Rscript + 包库（都不填 = PATH 上的 Rscript 与它的默认库） */
export type NativeGgplotTarget = Pick<NativeGgplotLaunch, 'rscript' | 'library'>

/** 两次启动 / 装包是不是同一套 R 环境（没填与空串一样，都是「默认」） */
export const sameGgplotTarget = (a: NativeGgplotTarget, b: NativeGgplotTarget): boolean =>
  (a.rscript?.trim() || '') === (b.rscript?.trim() || '') && (a.library?.trim() || '') === (b.library?.trim() || '')

/** 「我自己装」「复制安装命令」给的那一句 R 命令 */
export const rInstallCommand = (packages: string[]): string =>
  `install.packages(${packages.length === 1 ? `"${packages[0]}"` : `c(${packages.map((p) => `"${p}"`).join(', ')})`})`

export interface NativePendingState {
  native_id: string
  info: NativePending | null
  loading: boolean
  /** 已按下「运行并连接」/「取消」，等后端落地 */
  submitting: boolean
  error: NativeError | null
}

interface NativeSessionStore {
  /** 项目代际：`clear()` 递增，在途响应据此作废 */
  epoch: number
  /** 待确认队列；`[0]` 是此刻显示的那一条 */
  pendingQueue: NativePendingState[]
  sessions: Record<string, NativeSessionInfo>
  /** 会话上的动作互斥闸 */
  busy: Record<string, boolean>
  /** 每条会话上最后一次动作/绑定的错误（如实显示，不吞） */
  errors: Record<string, NativeError | null>
  /** 已被另一条活会话占着的 stem（**报出来，不静默抢过来**，ADR 0021 §9.2） */
  conflicts: Record<string, string[]>
  /** 每个 ggplot2 会话的启动参数：缺包装好后用同一组参数重新运行（重启后拿不到就退回「重新运行」） */
  ggplotLaunches: Record<string, NativeGgplotLaunch>
  ggplotSetup: Record<string, NativeGgplotSetup>
  /** 要求脚本库打开某个 R 脚本的「用 R 运行」对话框（卡片上「重新运行」走这里；脚本库消费后清掉） */
  ggplotDialogRequest: string | null
  /** 已经为哪个 `sequence` build 过——同一个屏障不重复 build */
  builtSeq: Record<string, number>
  /** A witnessed execution reached this barrier; initial/replayed barrier snapshots never enter here. */
  executedBarrierSeq: Record<string, number>

  /** 收到一条交接 ID（落地 URL 的 `?native=` / `tavotto:open` 事件） */
  receive: (nativeId: string) => Promise<void>
  /**
   * 批准**指定的那一条**。
   *
   * **`nativeId` 是必填的，这是刻意的。** 上一版按队首批准，而"记住过所以
   * 自动批准"这条判据的主语是**刚取回来的那一条**——两个主语在队列里不止
   * 一条时就分开了：A（没记住、正等用户确认）在队首，B（记住过）后到，
   * 于是**批准的是 A**，而 A 从来没被确认过。那一刻 `tavotto run` 最核心
   * 的那句承诺（"你确认之前一行代码都不会跑"）当场失效。
   */
  approve: (nativeId: string, remember: boolean) => Promise<void>
  /** 取消**指定的那一条**——CLI 当场收摊并退出 3 */
  cancel: (nativeId: string) => Promise<void>
  /**
   * 关掉**指定的那一条**（取不到 / 已过期 / descriptor 作废）。
   *
   * **同样点名。** 上一版是 `slice(1)`——丢队首。今天它是安全的，因为确认屏
   * 渲染的就是 `pendingQueue[0]`；但那个安全性依赖的是**另一个文件里的渲染
   * 约定**，与 P1-A（判据的主语和动作的主语在两个文件里）是同一类跨文件
   * 不变式。多一个参数就不必再依赖它。
   */
  dismissPending: (nativeId: string) => void

  /** SSE `native.session`：按 sequence 判后落地 */
  applyEvent: (session: NativeSessionInfo) => void
  /** 在屏障处取一次 stems / descriptors，并把图接进画布 */
  build: (sessionId: string) => Promise<void>
  resume: (sessionId: string) => Promise<void>
  detach: (sessionId: string) => Promise<void>
  terminate: (sessionId: string) => Promise<void>
  /** 结束桌面拥有的会话（没有对应的准备卡时，native 卡上的「停止运行」）：与上面三个同一套互斥闸 / 记错 */
  cancelOwned: (sessionId: string) => Promise<void>
  /** 重新拉一次清单（重开界面 / SSE 重连之后的对账） */
  refresh: (projectRoot?: string) => Promise<void>
  /** 收起一条终态会话的卡片 */
  dismiss: (sessionId: string) => void
  /** 任一处装好了这些包：收掉缺的包都已装上的、已结束的 ggplot 卡片（它们的「缺包」已经不成立） */
  /** 包装进了 `target` 这一套 R / 包库：只收掉**同一套环境**里缺的正是这些包的已结束卡片（环境不明的不收） */
  settleInstalledPackages: (installed: string[], target: NativeGgplotTarget, keep?: string) => void
  /** 起一条 ggplot2 会话并记住启动参数；同一脚本之前已结束的 ggplot 卡片自动收掉；失败原样抛给调用方（对话框自己显示） */
  startGgplot: (launch: NativeGgplotLaunch) => Promise<void>
  /** 缺包卡上点「安装这些包」：点击即同意，装完用同一组参数重新运行 */
  installGgplotPackages: (sessionId: string) => Promise<void>
  /** 用记住的参数重新运行；没记住就请脚本库打开对话框 */
  rerunGgplot: (sessionId: string) => Promise<void>
  /** 失败是因为找不到数据：请用户指认；以前指认过的位置就接得上的，直接重跑（ADR 0259） */
  recoverMissingInput: (sessionId: string, auto?: boolean) => Promise<void>
  /** 用户指认了数据位置：因找不到数据而失败的都再跑一次 */
  rerunMissingInput: (offer: MissingInputOffer) => void
  /** R 修复会话记住了另一个 Rscript / 包库：改写这张卡记的启动参数（`null` = 不指定，用 R 默认），之后「重试」「重新运行」都用它 */
  setGgplotRuntime: (sessionId: string, runtime: { rscript: string | null; library: string | null }) => void
  requestGgplotDialog: (script: string | null) => void
  clear: () => void
}

/**
 * 一个面板与 `tavotto run` 会话的关系（ADR 0021 §9）——面板角标的判据。
 *
 * | 情况 | 结果 | **现在能编辑吗** | 为什么 |
 * |---|---|---|---|
 * | 活会话拥有它，且停在屏障上 | `null` | **能** | 一切正常，不打扰 |
 * | 活会话拥有它，脚本正在跑 | `'running'` | **不能** | 点进去 409 `native_session_not_at_barrier`；等屏障 |
 * | 活会话拥有它、停在屏障上，但引擎说图与文档不一致 | `'inconsistent'` | **不能** | 撤掉的改动还原不回去（`unrestored > 0`）；换列表的编辑与导出 409 `native_figure_inconsistent`，同一份列表的重渲染放行（会重试，干净了自动解除）；要重跑原命令 |
 * | 出自 native，但没有活会话 | `'offline'` | **不能** | 点进去 409 `native_session_offline`；要重跑原命令。顺带：你看到的那张是 last-known preview |
 * | 不是 native | `null` | 能 | |
 *
 * **「能不能编辑」这一列是后加的，因为少了它这张表会把人读偏。** 原来
 * `'running'` 那行的理由写的是"会撞 409"（回答"能不能编辑"），`'offline'`
 * 那行写的是"cache 里那张是 last-known preview"（回答"你看到的是什么"）
 * ——**同一张表的两行在回答不同的问题**，于是 `'offline'` 看起来像信息性的。
 * 实际两者在 `app.py` 的 `_NATIVE_STATUS` 里同为 **409**，都是阻塞性的。
 *
 * 一个带着"要复核别人的裁决"心态来读这张表的人照样被它带偏过——所以这不是
 * "读仔细点"能挡住的，是表本身缺了一列。**判据是对的，错的是它说的话；
 * 而判据一旦对，人更会信它那句话。**
 *
 * **按描述符里的 asset id 认领，不按 stem 猜**：同名 stem（`Fig1`）在两个项目
 * 里到处都是，而 asset id 是后端算出来的那一个。
 *
 * `profile` 未知（老后端不给这个字段）时按 `safe` 走——**未知不等于 native**，
 * 把未知当 native 会给一个普通面板挂上「会话已结束」。
 */
export function nativePanelState(
  sessions: Record<string, NativeSessionInfo>,
  fileId: string,
  profile: 'safe' | 'native' | undefined,
  inconsistent = false,
): NativePanelState {
  const live = Object.values(sessions).find(
    (one) =>
      !isNativeTerminal(one.state) && one.descriptors.some((d) => d.asset_id === fileId),
  )
  if (live) {
    if (!live.editable) return 'running'
    // 只对活会话成立：会话结束了就是 offline（重跑同样解决它），不一致那句不再是真话
    return inconsistent ? 'inconsistent' : null
  }
  return profile === 'native' ? 'offline' : null
}

export type NativePanelState = 'running' | 'offline' | 'inconsistent' | null

/** 卡片按开始时间排；活着的排在前面（用户此刻要动的是那些）。 */
export const sortSessions = (all: NativeSessionInfo[]): NativeSessionInfo[] =>
  [...all].sort((a, b) => {
    const at = isNativeTerminal(a.state) ? 1 : 0
    const bt = isNativeTerminal(b.state) ? 1 : 0
    return at !== bt ? at - bt : b.started_at - a.started_at
  })

/**
 * 桌面拥有的脚本停在 `input()` / `getpass()` 等上（P07，ADR 0126）：把后端的 Pending 接进**同一个**答题队列
 * （`scriptInputStore`，同一个对话框 / 准备面板展示面），不另做一套。Pending 的事实在后端——这里只是镜像：
 * 会话状态里有就入队，没有（已答 / 已过 / 会话结束）就收起这条会话留在队里的旧问。
 * 提示是用户脚本的文字，只当纯文本渲染；口令不经过这里（只有「有一个口令问」这个事实）。
 */
export function syncNativePendingInput(session: NativeSessionInfo): void {
  const input = useScriptInputStore.getState()
  const pending = session.pending_input ?? null
  for (const q of input.queue) {
    if (q.native?.session_id === session.session_id && q.native.request_id !== pending?.request_id) {
      input.onClosed(q.id)
    }
  }
  if (!pending) return
  input.onRequested({
    id: `native:${session.session_id}:${pending.request_id}`,
    script: session.target_display,
    index: pending.ordinal,
    input_kind: pending.kind,
    prompt: pending.prompt,
    stdout_tail: '',
    secret: pending.masked,
    suggestion: null,
    recheck: null,
    native: { session_id: session.session_id, request_id: pending.request_id },
  })
}

export const useNativeSessionStore = create<NativeSessionStore>((set, get) => ({
  epoch: 0,
  pendingQueue: [],
  sessions: {},
  busy: {},
  errors: {},
  conflicts: {},
  ggplotLaunches: {},
  ggplotSetup: {},
  ggplotDialogRequest: null,
  builtSeq: {},
  executedBarrierSeq: {},

  receive: async (nativeId) => {
    if (!nativeId) return
    // 同一条 ID 来两次（首启 URL + 单实例事件都送到了）不排两遍队
    if (get().pendingQueue.some((p) => p.native_id === nativeId)) return
    set((s) => ({
      pendingQueue: [
        ...s.pendingQueue,
        { native_id: nativeId, info: null, loading: true, submitting: false, error: null },
      ],
    }))
    // **不按项目代际作废**：待确认的交接不属于任何一个界面项目（见 `clear()`）。
    // 该作废它的只有一件事——它已经不在队列里了（用户关掉 / 取消 / 批准过）。
    const patch = (next: Partial<NativePendingState>) => {
      set((s) => ({
        pendingQueue: s.pendingQueue.map((p) =>
          p.native_id === nativeId ? { ...p, ...next } : p,
        ),
      }))
    }
    try {
      const res = await fetchNativePending(nativeId)
      patch({ info: res.pending, loading: false, error: null })
      // **记住过就不再问**（ADR 0021 §7.1）：许可绑的是项目 × 解释器 ×
      // schema，解释器换了 / 项目搬了 / schema 升了都会让它失效并重新问。
      // 这不是「允许 AI 自动执行」——用户仍然是自己在终端里敲的那条命令。
      if (res.pending.remembered) await get().approve(nativeId, false)
    } catch (e) {
      // 过期 / 已被处理 / ID 不对：如实说，不留一个转圈的对话框
      patch({ loading: false, error: toNativeError(e) })
    }
  },

  approve: async (id, remember) => {
    const one = get().pendingQueue.find((p) => p.native_id === id)
    if (!one || one.submitting || !one.info) return
    const owner = captureProjectEpoch(() => get().epoch)
    set((s) => ({
      pendingQueue: s.pendingQueue.map((p) =>
        p.native_id === id ? { ...p, submitting: true, error: null } : p,
      ),
    }))
    try {
      const res = await approveNativePending(id, remember)
      sessionProjects.set(res.session.session_id, res.pj || null)
      const current = get().sessions[res.session.session_id]
      const currentFact = current?.figure_snapshot_invalidation
      const fact = res.session.figure_snapshot_invalidation
      const fresh = !current || res.session.sequence > current.sequence ||
        (res.session.sequence === current.sequence && (!currentFact || currentFact.execution_id === fact?.execution_id))
      if (fresh && owner.still() && res.pj && res.pj === owner.pj && fact) {
        baselineExecutions.delete(nativeExecutionKey(res.session.session_id, fact.execution_id))
        observeFigureExecution(fact, owner.pj, 'user')
      } else if (fact && !hasAcceptedFigureExecution(res.pj ?? null, fact.execution_id)) {
        // A late/foreign approval can keep its card, but its already-finished
        // execution must not acquire document authority through a later action.
        baselineExecutions.add(nativeExecutionKey(res.session.session_id, fact.execution_id))
      }
      set((s) => ({
        pendingQueue: s.pendingQueue.filter((p) => p.native_id !== id),
        ...(fresh ? { sessions: { ...s.sessions, [res.session.session_id]: res.session } } : {}),
      }))
    } catch (e) {
      // 连不上 / 环境被占 / 已被处理：**留在队列里**并显示原因。
      // 悄悄关掉对话框等于让那个终端继续挂着而用户不知道为什么。
      set((s) => ({
        pendingQueue: s.pendingQueue.map((p) =>
          p.native_id === id ? { ...p, submitting: false, error: toNativeError(e) } : p,
        ),
      }))
    }
  },

  cancel: async (id) => {
    const one = get().pendingQueue.find((p) => p.native_id === id)
    if (!one || one.submitting) return
    set((s) => ({
      pendingQueue: s.pendingQueue.map((p) =>
        p.native_id === id ? { ...p, submitting: true } : p,
      ),
    }))
    // 取消请求本身失败也照样出队：descriptor 有 TTL，CLI 那边最迟在
    // attach 超时时收摊，而把一个点过取消的对话框留在屏幕上更坏。
    try {
      await cancelNativePending(id)
    } catch {
      /* 见上 */
    }
    set((s) => ({ pendingQueue: s.pendingQueue.filter((p) => p.native_id !== id) }))
  },

  dismissPending: (id) =>
    set((s) => ({ pendingQueue: s.pendingQueue.filter((p) => p.native_id !== id) })),

  applyEvent: (session) => {
    const prev = get().sessions[session.session_id]
    // **按 sequence 判，不按到达顺序。** 断线重连时补发的旧事件与新事件之
    // 间没有次序保证；照单全收的表现是脚本已经退出了、卡片又变回"正在
    // 运行"。终态不回头是这条的推论（后端进终态之后 sequence 只会更大）。
    if (prev && session.sequence <= prev.sequence) return
    const pj = captureProjectEpoch().pj
    sessionProjects.set(session.session_id, pj)
    observeNativeExecution(session, prev, pj)
    const witnessedExecution = session.state === 'barrier' && prev &&
      ['starting_python', 'running_script', 'waiting_for_figure', 'continuing'].includes(prev.state)
    set((s) => ({
      sessions: { ...s.sessions, [session.session_id]: session },
      ...(witnessedExecution
        ? { executedBarrierSeq: { ...s.executedBarrierSeq, [session.session_id]: session.sequence } }
        : {}),
    }))
    syncNativePendingInput(session)
    // 亲眼看着它失败的才问；刷新后补拉到的旧会话只在卡片上留按钮
    if (prev && !isNativeTerminal(prev.state)) void get().recoverMissingInput(session.session_id, true)
    // 屏障是"可以编辑了"那一刻，图要在这时候进画布。**由界面显式发 build**
    // ——后端不在 reader 线程里自己发，那是自己等自己（ADR 0021 §5.2）。
    // 桌面拥有的会话由准备会话独占展示面（ADR 0125 / 0126）：它的 runner 自己 build 过，图由卡片上的「进入编辑」放进
    // 画布；这里再 build / 放置就是不点就自动开面板（甚至弹选择器），与准备会话的「进入编辑才开标签页」契约冲突
    if (
      session.state === 'barrier' &&
      (session.owner !== 'desktop' ||
        (session.capture_source === 'ggplot2' && session.descriptors.length === 0)) &&
      get().builtSeq[session.session_id] !== session.sequence
    ) {
      void get().build(session.session_id)
    }
  },

  build: async (sessionId) => {
    const session = get().sessions[sessionId]
    if (!session || get().busy[sessionId]) return
    if (session.owner === 'desktop' && session.capture_source !== 'ggplot2') return
    // **只在屏障处**：别处 build 后端会回 `native_session_not_at_barrier`，
    // 而那是一条会吓到用户的错误——它描述的是正常状态，不是故障。
    if (session.state !== 'barrier') return
    const epoch = get().epoch
    const owner = captureProjectEpoch(() => get().epoch)
    const seq = session.sequence
    const witnessedExecution = get().executedBarrierSeq[sessionId] === seq
    const executionId = session.figure_snapshot_invalidation?.execution_id
    const acceptsExecution = (execution: NativeSessionInfo['figure_snapshot_invalidation']): boolean => {
      if (!execution || baselineExecutions.has(nativeExecutionKey(sessionId, execution.execution_id))) return false
      const currentId = get().sessions[sessionId]?.figure_snapshot_invalidation?.execution_id
      if (currentId && currentId !== execution.execution_id) return false
      return executionId ? execution.execution_id === executionId : witnessedExecution
    }
    set((s) => ({
      busy: { ...s.busy, [sessionId]: true },
      builtSeq: { ...s.builtSeq, [sessionId]: seq },
    }))
    try {
      const res = await buildNativeSession(sessionId)
      if (!owner.still()) return
      const execution = res.figure_snapshot_invalidation ?? res.session.figure_snapshot_invalidation
      const acceptedExecution = acceptsExecution(execution)
      if (acceptedExecution) observeFigureExecution(execution, owner.pj, 'user')
      set((s) => ({
        sessions: { ...s.sessions, [sessionId]: res.session },
        errors: { ...s.errors, [sessionId]: null },
        conflicts: { ...s.conflicts, [sessionId]: res.conflicts?.stems ?? [] },
        ...(acceptedExecution && s.executedBarrierSeq[sessionId] === seq
          ? { executedBarrierSeq: { ...s.executedBarrierSeq, [sessionId]: -1 } }
          : {}),
      }))
      // Placement waits independently; accepted execution evidence already reached the coordinator.
      placeNativeFiguresWhenReady(res.descriptors, owner)
    } catch (e) {
      if (get().epoch !== epoch) return
      if (owner.still() && e instanceof ApiError) {
        const execution = e.body.figure_snapshot_invalidation as NativeSessionInfo['figure_snapshot_invalidation']
        if (acceptsExecution(execution)) observeFigureExecution(execution, owner.pj, 'user')
      }
      // build 失败不改变会话状态——那由 SSE 说了算。这里只记一条原因。
      set((s) => ({
        errors: { ...s.errors, [sessionId]: toNativeError(e) },
        // 这一轮没成，下一次事件还要再试
        builtSeq: { ...s.builtSeq, [sessionId]: -1 },
      }))
    } finally {
      if (get().epoch === epoch) set((s) => ({ busy: { ...s.busy, [sessionId]: false } }))
    }
  },

  resume: (sessionId) => runAction(sessionId, continueNativeSession, set, get),
  detach: (sessionId) => runAction(sessionId, detachNativeSession, set, get),
  terminate: (sessionId) => runAction(sessionId, terminateNativeSession, set, get),
  cancelOwned: (sessionId) => runAction(sessionId, cancelNativeSession, set, get),

  refresh: async (projectRoot) => {
    const epoch = get().epoch
    const owner = captureProjectEpoch()
    try {
      const res = await fetchNativeSessions(projectRoot)
      if (get().epoch !== epoch) return
      const executions: { session: NativeSessionInfo; previous: NativeSessionInfo | undefined }[] = []
      set((s) => {
        const sessions = { ...s.sessions }
        for (const one of res.sessions) {
          const prev = sessions[one.session_id]
          // 对账同样按 sequence：清单是"现在"的快照，但一次慢响应回来时
          // SSE 可能已经把更新的状态送到了
          if (!prev || one.sequence > prev.sequence) {
            executions.push({ session: one, previous: prev })
            sessions[one.session_id] = one
          }
        }
        return { sessions }
      })
      if (owner.still()) for (const execution of executions) {
        const id = execution.session.session_id
        // An unfiltered list includes other projects. It cannot replace an
        // approval's explicit project identity or establish one from the UI.
        if (!sessionProjects.has(id)) sessionProjects.set(id, null)
        if (projectRoot && execution.session.project_root === projectRoot && sessionProjects.get(id) === null) {
          sessionProjects.set(id, owner.pj)
        }
        if (owner.pj && sessionProjects.get(id) === owner.pj) {
          observeNativeExecution(execution.session, execution.previous, owner.pj)
        } else if (!execution.previous && execution.session.figure_snapshot_invalidation) {
          baselineExecutions.add(nativeExecutionKey(id, execution.session.figure_snapshot_invalidation.execution_id))
        }
      }
      // 重连 / 刷新页面时把还在等的问接回来（断线期间发的那条事件收不到）
      // 只同步**合并后**的当前会话：被序号挡掉的旧快照不许复活已答 / 已结束的问
      const current = get().sessions
      for (const one of res.sessions) {
        const cur = current[one.session_id]
        if (!cur) continue
        syncNativePendingInput(cur)
        if (owner.still() && owner.pj && sessionProjects.get(cur.session_id) === owner.pj &&
            cur.capture_source === 'ggplot2' && cur.state === 'barrier' && cur.descriptors.length === 0 &&
            get().builtSeq[cur.session_id] !== cur.sequence) {
          void get().build(cur.session_id)
        }
      }
    } catch {
      /* 清单取不到不清空已知会话：SSE 仍在，下一条事件会补上 */
    }
  },

  dismiss: (sessionId) =>
    set((s) => {
      const one = s.sessions[sessionId]
      // 只收终态的卡片：活着的会话收起来就再也找不回来了
      if (!one || !isNativeTerminal(one.state)) return {}
      const sessions = { ...s.sessions }
      delete sessions[sessionId]
      const errors = { ...s.errors }
      delete errors[sessionId]
      const conflicts = { ...s.conflicts }
      delete conflicts[sessionId]
      const ggplotSetup = { ...s.ggplotSetup }
      delete ggplotSetup[sessionId]
      return { sessions, errors, conflicts, ggplotSetup }
    }),

  startGgplot: async (launch) => {
    autoReruns.delete(launch.script)
    const owner = captureProjectEpoch(() => get().epoch)
    const result = await startNativeGgplot(launch)
    if (!owner.still()) return
    set((s) => ({ ggplotLaunches: { ...s.ggplotLaunches, [result.session.session_id]: launch } }))
    get().applyEvent(result.session)
    // 很短的脚本：失败的事件比这个响应先到，那时还没有启动参数
    void get().recoverMissingInput(result.session.session_id, true)
    // 同一脚本再起一次：之前已结束的那些 ggplot 卡片（缺包 / 失败 / 跑完）不再堆着，只留这一次的
    for (const old of Object.values(get().sessions)) {
      if (
        old.session_id !== result.session.session_id &&
        old.capture_source === 'ggplot2' &&
        old.target_display === result.session.target_display
      ) get().dismiss(old.session_id)
    }
  },

  settleInstalledPackages: (installed, target, keep) => {
    if (!installed.length) return
    for (const one of Object.values(get().sessions)) {
      if (one.session_id === keep) continue
      // 换了 Rscript 或包库的那张卡：这次装包没修到它，留着（重启后不知道它用的哪套环境，也留着）
      const launch = get().ggplotLaunches[one.session_id]
      if (!launch || !sameGgplotTarget(launch, target)) continue
      const needs = missingRPackages(one)
      if (needs.length && needs.every((name) => installed.includes(name))) get().dismiss(one.session_id)
    }
  },

  installGgplotPackages: async (sessionId) => {
    const session = get().sessions[sessionId]
    const packages = session ? missingRPackages(session) : []
    const phase = get().ggplotSetup[sessionId]?.phase
    if (!session || !packages.length || phase === 'installing' || phase === 'running') return
    const launch = get().ggplotLaunches[sessionId]
    // 刷新页面 / 换项目回来后启动参数没了：不知道当初用的哪个 Rscript、哪个包库，不许按 PATH 上的默认环境去装
    // （会改到一套无关的 R，原来那套照旧缺包）。打开「用 R 运行」对话框让用户重选环境，缺包在那里就地装
    if (!launch) return get().requestGgplotDialog(session.target_display ?? null)
    const owner = captureProjectEpoch(() => get().epoch)
    const setup = (next: NativeGgplotSetup) =>
      set((s) => ({ ggplotSetup: { ...s.ggplotSetup, [sessionId]: next } }))
    setup({ phase: 'installing', packages })
    try {
      await installNativeGgplotPackages({
        packages,
        ...(launch.rscript ? { rscript: launch.rscript } : {}),
        ...(launch.library ? { library: launch.library } : {}),
      })
    } catch (e) {
      if (owner.still()) setup({ phase: 'failed', packages, error: toNativeError(e) })
      return
    }
    if (!owner.still()) return
    // 这些包装好了：别的脚本里同样缺它们的已结束卡片一并收掉；本卡留着，接着跑或给「重新运行」
    get().settleInstalledPackages(packages, launch, sessionId)
    setup({ phase: 'running', packages })
    await get().rerunGgplot(sessionId)
  },

  setGgplotRuntime: (sessionId, runtime) => {
    const original = get().ggplotLaunches[sessionId]
    if (!original) return
    const { rscript: _r, library: _l, ...rest } = original
    const launch = {
      ...rest,
      ...(runtime.rscript ? { rscript: runtime.rscript } : {}),
      ...(runtime.library ? { library: runtime.library } : {}),
    }
    set((s) => ({ ggplotLaunches: { ...s.ggplotLaunches, [sessionId]: launch } }))
  },

  rerunGgplot: async (sessionId) => {
    const launch = get().ggplotLaunches[sessionId]
    const packages = get().ggplotSetup[sessionId]?.packages ?? []
    if (!launch) return get().requestGgplotDialog(get().sessions[sessionId]?.target_display ?? null)
    const owner = captureProjectEpoch(() => get().epoch)
    try {
      await get().startGgplot(launch)
    } catch {
      // 装好了但没能接着跑：留在卡上，给「重新运行」由用户自己点（对话框里会如实报原因）
      if (owner.still()) {
        set((s) => ({ ggplotSetup: { ...s.ggplotSetup, [sessionId]: { phase: 'ready', packages } } }))
      }
      return
    }
    if (owner.still()) get().dismiss(sessionId)
  },

  recoverMissingInput: async (sessionId, auto = false) => {
    const session = get().sessions[sessionId]
    const offer = session?.missing_input
    const launch = get().ggplotLaunches[sessionId]
    // 没有启动参数就接不上重跑：等 `startGgplot` 记下它再来
    if (!offer || !launch || !isNativeTerminal(session.state)) return
    if (auto) {
      if (autoRecovered.has(sessionId)) return
      autoRecovered.add(sessionId)
    }
    if (auto && offer.linked) {
      const reruns = autoReruns.get(launch.script) ?? 0
      if (reruns >= MAX_AUTO_RERUNS) return // 停在卡片上，由用户决定要不要再指认
      const run = get().rerunGgplot(sessionId) // `startGgplot` 同步清零，所以在它之后记
      autoReruns.set(launch.script, reruns + 1)
      return run
    }
    const env = useEnvStore.getState()
    env.requestMissingInput(offer, sessionProjects.get(sessionId))
    if (useEnvStore.getState().missingInput === offer) askedFor = { offer, sessionId }
  },

  rerunMissingInput: (offer) => {
    // 只重跑问了这一处的那次：脚本会写文件，别的失败会话不能跟着再跑一遍
    const id = askedFor?.offer === offer ? askedFor.sessionId : null
    askedFor = null
    if (id && get().sessions[id] && get().ggplotLaunches[id]) void get().rerunGgplot(id)
  },

  requestGgplotDialog: (script) => set({ ggplotDialogRequest: script }),

  clear: () => {
    baselineExecutions.clear()
    sessionProjects.clear()
    autoReruns.clear()
    autoRecovered.clear()
    askedFor = null
    set((s) => ({
      epoch: s.epoch + 1,
      // **`pendingQueue` 刻意不清。** 待确认的交接不属于任何一个界面项目：
      // 它自带 project / interpreter / cwd，attach 也不看界面此刻开着哪个
      // 项目（这正是 `applyOpenRequest` 里"每条出口都要排队"的理由）。
      //
      // 跟着清的表现是：终端 1 的确认屏还开着，终端 2 起了另一个项目的
      // `tavotto run` → 换项目 → 第一条**既没批准也没取消**地消失，终端 1
      // 白等满 5 分钟的 attach 超时。
      //
      // live 会话跟着清是对的（它们是这个项目的渲染状态），pending 不是。
      sessions: {},
      busy: {},
      errors: {},
      conflicts: {},
      ggplotLaunches: {},
      ggplotSetup: {},
      ggplotDialogRequest: null,
      builtSeq: {},
      executedBarrierSeq: {},
    }))
  },
}))

type SetFn = (fn: (s: NativeSessionStore) => Partial<NativeSessionStore>) => void
type GetFn = () => NativeSessionStore

/** Capture before a known-session HTTP request; every action shares the same evidence boundary. */
function captureNativeExecutionResponse(sessionId: string) {
  const get = useNativeSessionStore.getState
  const request = get().sessions[sessionId]
  const owner = captureProjectEpoch(() => get().epoch)
  const requestExecutionId = request?.figure_snapshot_invalidation?.execution_id
  const ownsSession = () => !!request && !!get().sessions[sessionId] && owner.still() &&
    (!sessionProjects.has(sessionId) || sessionProjects.get(sessionId) === owner.pj)
  const acceptsExecution = (execution: NativeSessionInfo['figure_snapshot_invalidation']): boolean => {
    if (!execution || !ownsSession() || baselineExecutions.has(nativeExecutionKey(sessionId, execution.execution_id))) return false
    const currentId = get().sessions[sessionId]?.figure_snapshot_invalidation?.execution_id
    // An action may advance the request's execution token. Once another token has
    // been observed meanwhile, only that current execution may add evidence.
    return !currentId || currentId === requestExecutionId || currentId === execution.execution_id
  }
  return {
    acceptSession: (session: NativeSessionInfo) => {
      if (!request || !owner.still() || session.session_id !== sessionId) return
      const current = get().sessions[sessionId]
      if (!current) return
      if (current && session.sequence < current.sequence) return
      const fact = session.figure_snapshot_invalidation
      const currentFact = current?.figure_snapshot_invalidation
      if (current && session.sequence === current.sequence && currentFact && currentFact.execution_id !== fact?.execution_id) return
      if (fact && ownsSession() && !baselineExecutions.has(nativeExecutionKey(sessionId, fact.execution_id))) observeFigureExecution(fact, owner.pj, 'user')
      useNativeSessionStore.setState(s => ({ sessions: { ...s.sessions, [sessionId]: session } }))
    },
    acceptError: (error: unknown) => {
      if (!(error instanceof ApiError)) return
      const execution = error.body.figure_snapshot_invalidation as NativeSessionInfo['figure_snapshot_invalidation']
      if (acceptsExecution(execution)) observeFigureExecution(execution, owner.pj, 'user')
    },
  }
}

registerNativeExecutionCapture(captureNativeExecutionResponse)

/** continue / detach / terminate 三个动作同一个形状：互斥闸 + 代际 + 如实记错。 */
function runAction(
  sessionId: string,
  call: (id: string) => Promise<{ session: NativeSessionInfo }>,
  set: SetFn,
  get: GetFn,
): Promise<void> {
  const session = get().sessions[sessionId]
  if (!session || get().busy[sessionId] || isNativeTerminal(session.state)) {
    return Promise.resolve()
  }
  const epoch = get().epoch
  const execution = captureNativeExecutionResponse(sessionId)
  set((s) => ({ busy: { ...s.busy, [sessionId]: true }, errors: { ...s.errors, [sessionId]: null } }))
  return call(sessionId)
    .then((res) => {
      execution.acceptSession(res.session)
    })
    .catch((e) => {
      if (get().epoch !== epoch) return
      execution.acceptError(e)
      set((s) => ({ errors: { ...s.errors, [sessionId]: toNativeError(e) } }))
    })
    .finally(() => {
      if (get().epoch === epoch) set((s) => ({ busy: { ...s.busy, [sessionId]: false } }))
    })
}

/**
 * 屏障处拿到的图接进画布。
 *
 * - 一张：直接放进画布并选中——用户敲那条命令就是为了看它；
 * - 多张：**打开 Figure 选择器**，绝不静默选第一张（Session 6 的契约，
 *   native 只是换了个数据源）；
 * - 画布上已经有同一个 asset：只选中，不叠第二份（同一条会话的下一个屏障
 *   会再来一次，每次新增会堆出一摞同名面板）。
 *
 * 清单与预览一并换代：这批图刚刚才被物化进 runtime cache。
 */
function placeNativeFiguresWhenReady(
  descriptors: CapturedFigureDescriptor[],
  owner: ProjectEpochGuard,
): void {
  if (!descriptors.length || !owner.still()) return
  const pj = owner.pj
  const place = () => placeNativeFigures(descriptors)
  const gate = getRestoreGate()
  if (gate.state === 'ready') {
    if (gate.reason === 'initial' || gate.pj === pj) place()
    return
  }
  // build 已消费屏障序号；恢复待用户处理时，保留这批 descriptor，等文档真的可写后再放置。
  // 超时只结束这一段等待，仍留在同项目时继续等；换项目 / 清掉原生会话则作废。
  void (async () => {
    while (owner.still()) {
      const verdict = await whenDocumentReady(pj)
      if (verdict === 'superseded') return
      if (verdict === 'ready') {
        if (owner.still()) place()
        return
      }
    }
  })()
}

function placeNativeFigures(descriptors: CapturedFigureDescriptor[]): void {
  if (!descriptors.length) return
  const ids = descriptors.map((d) => d.asset_id)
  try {
    // 清单/预览刷新是**尽力而为**：它失败不该把"图没进画布"一起带走。
    // 这个 try 刻意只包住这四行——把整个放置逻辑一起包进来的话，真正的
    // 缺陷（面板加错了、选择器没开）会变成一条静默的 no-op。
    const runtime = useRuntimeAssetStore.getState()
    runtime.invalidate(ids)
    runtime.bumpPreview(ids)
    void runtime.loadAssets()
    useRenderStore.getState().markStale(ids)
  } catch {
    /* 下一次 SSE / 手动刷新会补上 */
  }

  const objects = useDocumentStore.getState().doc.objects
  const existing = (id: string) =>
    objects.find((o) => o.type === 'panel' && (o as { fileId: string }).fileId === id)

  if (descriptors.length > 1) {
    useFigurePickerStore.getState().open(descriptors[0].script)
    return
  }
  const only = descriptors[0]
  const already = existing(only.asset_id)
  if (already) {
    useSelectionStore.getState().set([already.id])
    return
  }
  if (only.capture_source === 'ggplot2') {
    const saved = findFigurePanel(only.asset_id)
    if (saved && focusLayoutPanel(saved.panel.id)) return
  }
  addRuntimePanelToCanvas(only, undefined, undefined, { page: false }) // 交接过来的图是「打开」，不是往页面上摆
}

// 方向只能是这边订阅那边：envStore 引入本 store 会绕成循环依赖
useEnvStore.subscribe((s, prev) => {
  if (s.missingInputLinked && s.missingInputLinked !== prev.missingInputLinked) {
    useNativeSessionStore.getState().rerunMissingInput(s.missingInputLinked)
  }
})
