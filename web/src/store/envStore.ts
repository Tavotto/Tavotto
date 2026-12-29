import { create } from 'zustand'
import { t } from '@/i18n'
import {
  addInputRemap,
  ApiError,
  backendErrorText,
  commitScriptEdit,
  previewInputPathEdit,
  type ScriptEditPreview,
  type ScriptEditSkipped,
  type DependencyPreparationOffer,
  type InputRemapRule,
  type MissingInputOffer,
  removeInputRemap,
  adoptEnvironmentCandidate,
  cancelProjectEnvironmentCheck,
  checkProjectEnvironment,
  fetchEngineEnvironment,
  fetchInputRemap,
  installEngineEnvironment,
  setEngineEnvironment,
  setProjectEnvironment,
  setProjectWorkdir,
  type EngineEnvironment,
  type ProjectEnvironment,
  type EnvCandidate,
  type UserEnvironmentSource,
  type WorkdirConfirmation,
  type WorkdirMode,
  restoreScriptBackup as restoreScriptBackupRequest,
  undoManagedInstall as undoManagedInstallRequest,
} from '@/lib/api'
import { createDismissTimer } from '@/lib/dismissTimer'
import { retryArtifactEntry } from '@/lib/artifactValidation'
import { currentProjectId } from '@/lib/session'
import { askConfirm, useUiStore } from '@/store/uiStore'
import { formatMessage, msg } from '@/i18n'

/**
 * 渲染环境状态。⚡ 参数化编辑需要一个能 import 用户脚本依赖的 Python；
 * 找不到时不该把「找不到装有 matplotlib 的 Python」这句话甩给用户，
 * 而是给一个能点的出口：让 Tavotto 自己装一个，或指定已有的解释器。
 *
 * 安装进度由后端经 SSE `engine.bootstrap` 推过来（useServerEvents 转发到这里）。
 */
interface EnvState {
  env: EngineEnvironment | null
  /** 安装过程的滚动日志 */
  log: string
  installing: boolean
  refresh: () => Promise<void>
  install: () => Promise<void>
  setPython: (path: string | null) => Promise<string | null>
  /**
   * 只为**当前项目**指定解释器（ADR 0018）。传 `null` = 回到默认链条。
   * 与 `setPython` 的区别只有作用域，但那个区别很大：`setPython` 写的是
   * 全局设置，会连带改变别的项目的渲染环境。
   */
  setProjectPython: (path: string | null, module?: string) => Promise<string | null>
  /**
   * 环境建议（ADR 0114）：候选 / 推荐 / 是否需要用户先选，都是后端 `project.recommendation` 的投影，这里只保存
   * 与转发，**不自写「能不能跑」的判据**。`checkEnvironment` 是明确的检查动作（后端对被点名范围里的候选运行健康
   * 探测，有预算 / 可取消），检查 ≠ 采用；`adoptCandidate` 是用户在建议上点「使用」——把候选 id 与看到建议那一刻
   * 的环境代交回，后端现场再体检、环境代对不上会拒绝。回 null 或一句失败原文（本地化过的）。
   */
  checkingEnvironment: boolean
  checkEnvironment: (opts?: {
    script?: string
    scope?: 'project' | 'machine' | 'all'
    includeLoginShell?: boolean
  }) => Promise<string | null>
  cancelEnvironmentCheck: () => Promise<void>
  adoptCandidate: (
    candidate: Pick<EnvCandidate, 'id' | 'generation'>,
    script?: string,
    module?: string,
  ) => Promise<string | null>
  /**
   * 切当前项目 safe worker 的工作目录模式（ADR 0047）。开到 `project` 要先
   * 确认一次——文案与机制逐条一致：相对路径读得到、相对路径写的文件落进项目、
   * 守卫与 savefig 捕获不变。用户取消回 `null` 且什么都不改；失败回错误文案。
   * 成功后把「脚本跑完没出图」那些面板重新排上。
   */
  setWorkdirMode: (mode: WorkdirMode, opts?: { confirmed?: boolean }) => Promise<string | null>
  /**
   * 首开的那一次确认（U03，ADR 0057）：后端在起第一个 worker 之前判出「数据只有项目根
   * 找得到」或「两处同名不同值」，渲染以 `workdir_confirmation_required` 回来——这不是
   * 错误块，是一次选择。渲染 store 把载荷交到这里，`WorkdirConfirmDialog` 渲染它；
   * 同一时刻只开一份（同一项目多张图同时撞上时后来的不覆盖先到的）。
   */
  workdirConfirmation: WorkdirConfirmation | null
  /**
   * `projectId` 是**发那次渲染时**的项目：渲染在途中用户切了项目，A 的失败回来时不许把 A 的
   * 问题摆到 B 上（一点「运行」就把真实目录的授权给错项目，Codex #456 P1）——对不上就丢。
   */
  requestWorkdirConfirmation: (payload: WorkdirConfirmation, projectId?: string | null) => void
  dismissWorkdirConfirmation: () => void
  /**
   * 跑前的那一次授权（U04，ADR 0061）：后端在起第一个 worker 之前判出「脚本开跑要的包目标环境
   * 里没有、能一次装全」，渲染以 `dependency_preparation_required` 回来——同样不是错误块，是
   * 一次授权。载荷放这里（与运行目录的确认同一个家），`DependencyPrepareDialog` 渲染它，执行
   * 归 `depRepairStore.prepare`。同一时刻只开一份；换了项目的旧载荷不弹。
   */
  dependencyPreparation: DependencyPreparationOffer | null
  requestDependencyPreparation: (offer: DependencyPreparationOffer, projectId?: string | null) => void
  dismissDependencyPreparation: () => void
  /**
   * 「确认包名」（Import Origin PR6）：计划里有 import 后端给了预填、要用户确认包名才能装。载荷同样住这里（与上面的授权同一个家），
   * `ImportOriginDialog` 渲染它；输入与绑定的计划归 `depRepairStore`（`openOrigin` 一起设）。与授权框互不挤占；换项目 `resetProject` 清掉。
   */
  originConfirmation: DependencyPreparationOffer | null
  requestOriginConfirmation: (offer: DependencyPreparationOffer, projectId?: string | null) => void
  dismissOriginConfirmation: () => void
  /**
   * 数据找不到（ADR 0106）：渲染以 `missing_input`（或带 `missing_input` 载荷的「没出图」）回来时，
   * 请用户指认那个文件或它所在的文件夹。载荷放这里（与运行目录的确认同一个家），
   * `MissingInputDialog` 渲染它；同一时刻只开一份，换了项目的旧载荷不弹。
   */
  missingInput: MissingInputOffer | null
  /** 每记住一条数据位置加一：素材库的试运行状态机订阅它，重跑因「找不到数据」失败的脚本 */
  inputRemapGeneration: number
  /** 由试运行派生的结果作废一次加一（改指表增 / 换 / 删、换环境）：scriptRunStore 订阅它丢掉已捕获的结果 */
  probeResultsGeneration: number
  requestMissingInput: (offer: MissingInputOffer, projectId?: string | null) => void
  dismissMissingInput: () => void
  /**
   * 用户指认了数据位置：后端推规则、按项目记住、关掉会话；这里更新设置里的规则表、关框、把因
   * 「找不到数据」失败的面板重新排上。回 null 或一句失败原文（本地化过的）。
   */
  pointAtData: (requested: string, chosen: string, kind: 'file' | 'dir' | 'auto') => Promise<string | null>
  /**
   * 改指表换代了（ADR 0106 §五）：**唯一**的作废入口，按代次幂等——`generation` ≤ 已见代次就忽略，同一代
   * 不论从哪条路来只作废一次。三条路径都调它：改指 / 删指接口的响应（发起的窗口收到就本地作废，不等事件）、
   * 事件流 `input_remap_changed`（同项目的其它窗口）、重连 / 页面恢复时补拉到的代次（`noteInputRemapGeneration`）。
   * 删掉之外的换代顺带重跑因「找不到数据」失败的脚本。
   */
  onInputRemapChanged: (generation: number, reason: 'added' | 'removed' | 'catch_up' | string) => void
  /**
   * 拉到的此刻代次（环境刷新里带着）：这个窗口还没见过任何一代时只记作起点；比已见的新 = 期间有事件丢了，
   * 补一次作废（`onInputRemapChanged(g, 'catch_up')`）。
   */
  noteInputRemapGeneration: (generation: number) => void
  /** 这个窗口已按哪一代作废过（换项目清空；null = 还没见过） */
  inputRemapSeen: number | null
  /** 最近一次**新增**数据位置的代次：R 会话据此把找不到数据的那次再跑一遍（`nativeSessionStore` 订阅） */
  inputRemapAdded: number | null
  /** 设置里删一条改指规则；回 null 或一句失败原文 */
  forgetInputRemap: (rule: InputRemapRule) => Promise<string | null>
  /**
   * 经确认改写脚本里的数据路径（ADR 0110）：改指救不回的条目（exists / glob / C++ 读取器）。
   * `rewritePreview` 非空时对话框显示确认页（逐行 diff、备份位置、勾选）；`rewriteSkipped` 是
   * 「一处都改不了」时后端逐条说的原因（对话框列出来，回到「请把数据放回原处」）。
   */
  rewritePreview: ScriptEditPreview | null
  rewriteSkipped: ScriptEditSkipped[]
  /** 提交失败的原因（令牌单次，确认页随之作废）：回到选位置那一步时显示 */
  rewriteError: string | null
  /** 用户指认了数据现在的位置：请后端生成改写预览（脚本一个字节都不改）。回 null 或失败原文 */
  previewRewrite: (entry: string, chosen: string, kind: 'file' | 'dir' | 'auto') => Promise<string | null>
  /** 确认页的「返回」：丢掉这份预览（令牌过十分钟自己失效） */
  cancelRewrite: () => void
  /** 用户勾选确认后提交：两处备份 → 替换 → 关框、重跑因「找不到数据」失败的面板与脚本 */
  commitRewrite: () => Promise<string | null>
  /** 设置里的备份列表要重读：每次改写 / 复原加一 */
  scriptBackupGeneration: number
  bumpScriptBackups: () => void
  /**
   * 设置里的「恢复原脚本 / 只撤销那几处路径 / 整份恢复」。回 null 或一句失败原文（本地化过的）；
   * 请求在飞时换了项目：A 的状态、报错、重排与备份列表刷新一个都不落到 B 上（同样回 null）。
   */
  restoreScriptBackup: (
    backup: { id: string; script: string; current_sha256?: string | null },
    mode: 'full' | 'undo_edits',
    options?: {
      pj: string | null
      workingDocId?: string
      onLayoutRestored?: (
        layout: NonNullable<Awaited<ReturnType<typeof restoreScriptBackupRequest>>['layout']>,
      ) => Promise<string | null>
    },
  ) => Promise<string | null>
  /**
   * 跑前的门刚刚**自动改用**了用户自己的环境（ADR 0079，SSE `engine.environment_adopted`）：
   * 通知轨上说一句「改用了哪个」并给「改回」。只是说出口，不是一次授权——改用已经发生了。
   */
  adoptedEnvironment: AdoptedEnvironment | null
  noteEnvironmentAdopted: (env: Omit<AdoptedEnvironment, 'token'>) => void
  dismissAdoptedEnvironment: () => void
  /**
   * 「改回」：本项目明确选回默认链条（后端 `remember_default`，之后不再自动挑），所有面板按原来的
   * 环境重渲——缺的包于是又会走依赖弹窗。回 null 或一句失败原文。
   */
  revertAdoptedEnvironment: () => Promise<string | null>
  /**
   * 受管环境里刚装好了依赖（ADR 0239 D4-3，先装后告知）：通知轨上常驻一条「已为本次运行安装 …」+「撤销」，
   * 用户关闭、撤销、换项目、或后端撤销窗口（30 分钟）过期才消失，不被后续状态顶掉。
   */
  managedInstallNotice: ManagedInstallNotice | null
  noteManagedInstall: (notice: Omit<ManagedInstallNotice, 'token'>) => void
  dismissManagedInstallNotice: () => void
  /** 撤销最近一次受管环境安装（ADR 0239 D4-3）；回 null = 已撤销，字符串 = 失败原因的界面句子 */
  undoManagedInstall: () => Promise<string | null>
  /**
   * 换项目：`env.project`（项目环境 / 工作目录模式）属于旧项目，立刻清掉再按
   * 新项目重取。不清的话在请求回来之前，开关与错误块的建议说的都是上一个
   * 项目的模式（Codex 评审 P1）。
   */
  resetProject: () => void
  /** SSE 推进度时调用 */
  onProgress: (p: { state: string; log: string; error: string | null; boot?: string; attempt?: number }) => void
}

/** 「已改用你的环境」那条提示多久自己走（指针 / 焦点停在上面不走表，见 `NotificationRail`） */
export const ADOPTED_NOTICE_MS = 12_000
export const adoptedDismissTimer = createDismissTimer()

/** 与后端 `managedenv.UNDO_TTL_S`（30 分钟）同一个窗口：期满胶囊自己收走 */
/** 撤销受管安装被拒、但窗口仍在的两种「忙」（`deprepair.undo_install`：有 worker 在执行 / native 会话在用这个环境）。 */
const UNDO_BUSY_CODES = new Set(['dependency_install_busy', 'environment_in_use_by_native_session'])

/** 在路上的那次撤销：后端会先等应用自己的短暂渲染结束（最多 8 秒），这期间再点不发第二次请求——
 *  否则第一次成功之后，第二次会因为「已经没有可撤销的」报一句失败 */
let undoInFlight: { epoch: number; done: Promise<string | null> } | null = null

export const MANAGED_INSTALL_NOTICE_MS = 30 * 60 * 1000
let managedNoticeTimer: ReturnType<typeof setTimeout> | null = null

export interface ManagedInstallNotice {
  /** 后端 `managed_install.id`：同一次安装恒定 */
  id: string
  names: string[]
  /** 每次新通知自增：同一条重复出现时 key 换掉 */
  token: number
}

export interface AdoptedEnvironment {
  source: UserEnvironmentSource
  label: string
  python_version: string
  /** 每次改用自增：同一条提示重复出现时 key 换掉，走表重新开始 */
  token: number
}

/**
 * 项目代际（issue #605 评审 / #606 第 1 条）：`resetProject()`（换项目）加一。`env.project`、工作目录模式、
 * 项目解释器说的都是**发请求那个项目**；A 的 GET / PATCH 在切到 B 之后才回来的话，写进来就是把 A 的项目
 * 环境摆在 B 上。所以每个 await 之后、写状态之前按代际判一次——判在写的这一侧，调用方（`depRepairStore`
 * 的采用、设置页）不必各自再挡一遍，也挡不住（写在它们看得见结果之前就发生了）。
 */
let projectEpoch = 0
/** 改写预览（只读，后端不改任何文件）的等待上限；后端 git 探测自己有界，这是兜底（QA-WIN-25） */
const REWRITE_PREVIEW_TIMEOUT_MS = 30_000
let previewAbort: AbortController | null = null
function abortRewritePreview() {
  previewAbort?.abort()
  previewAbort = null
}
/**
 * 引擎 bootstrap（自助安装渲染环境）的状态：**只有一份** `{ attempt, state }`，来源三路（SSE `engine.bootstrap` /
 * 环境状态 GET / install POST 响应）都经 `applyBootstrap` 这一个入口，规则两条：
 *   (a) 快照的 `attempt` 更大 → 直接采用（新的一次）；相同 → 按单调序合并（idle < running < done / failed，终态锁定、
 *       同序重复只更新日志）；更小 → 丢弃。服务端给每次安装一个单调的 `attempt`，所以不需要任何「谁先到」的推断。
 *   (b) 本地点安装后到 POST 响应回来之前是**待定**：此时已知的 `attempt` 还是上一次的，待定期间 `installing` 不会因为
 *       上一次的快照翻回 false；一旦采用了 `attempt` 比点击时更大的快照（SSE / 响应 / GET 谁先到都行），待定即解除。
 * 老后端不带 `attempt`（兼容分支，唯一一处）：快照一律按「同一次」合并，待定由「观察到 running / 终态的快照」或 30 s 兜底解除。
 */
export const INSTALL_PENDING_TIMEOUT_MS = 30_000
const BOOTSTRAP_RANK = { idle: 0, running: 1, done: 2, failed: 2 } as const
type BootstrapState = keyof typeof BOOTSTRAP_RANK
let bootstrapKnown: { boot?: string; attempt: number; state: BootstrapState } = { attempt: 0, state: 'idle' }
/** 待定：点击那一刻已知的 attempt；null = 不在待定 */
let pendingFloor: number | null = null
// boot 是随机身份，不能比较大小。记住本页已经换下的进程，避免迟到的消息让它重新成为当前进程。
const retiredBoots = new Set<string>()
let installRequest = 0

// 同一个页面首次得知进程身份时，已有的 GET / POST 可能仍属于另一个进程。
function bootChangedInFlight(sent: string | undefined, reply: string | undefined): boolean {
  return reply !== undefined && sent !== bootstrapKnown.boot && reply !== bootstrapKnown.boot
}

let pendingTimer: ReturnType<typeof setTimeout> | null = null

function clearPending(): void {
  pendingFloor = null
  if (pendingTimer) clearTimeout(pendingTimer)
  pendingTimer = null
}

/** 只给测试用：把模块级的 bootstrap 账本清零 */
export function resetBootstrapForTests(): void {
  bootstrapKnown = { attempt: 0, state: 'idle' }
  retiredBoots.clear()
  installRequest++
  clearPending()
}

/**
 * bootstrap 快照的唯一入口。回 `stale`（不能采用这份环境）与 `terminal`（这次采用让状态进入了终态）。
 * `installing` = 已知状态是 running，或仍在待定。
 */
function applyBootstrap(
  snap: { boot?: string; attempt?: number; state?: string; log?: string; error?: string | null },
  set: (p: Partial<EnvState>) => void,
): { stale: boolean; terminal: boolean } {
  if (snap.boot !== undefined && retiredBoots.has(snap.boot)) return { stale: true, terminal: false }
  const state = snap.state as BootstrapState | undefined
  if (!state || !Object.hasOwn(BOOTSTRAP_RANK, state)) return { stale: false, terminal: false }
  const legacy = typeof snap.attempt !== 'number'
  const attempt = legacy ? bootstrapKnown.attempt : (snap.attempt as number)
  const known = bootstrapKnown
  let adopted = false
  // 后端进程换了（引擎重启 / 端口复用）：attempt 从头计，与上一个进程的不可比——直接采用，待定一并作废
  // （点击发出去的那个进程已经没了）。第一次见到 boot 只是「学会它」，不算换了
  const newBoot = snap.boot !== undefined && known.boot !== undefined && snap.boot !== known.boot
  if (newBoot) {
    retiredBoots.add(known.boot!)
    adopted = true
    clearPending()
  } else if (attempt > known.attempt) adopted = true
  else if (attempt === known.attempt) {
    const r = BOOTSTRAP_RANK[state]
    const k = BOOTSTRAP_RANK[known.state]
    adopted = r > k || (r === k && state === 'running') // 终态锁定；running 的重复只收日志
  }
  if (!adopted) {
    // 第一次见到 idle 也要记住进程。相同终态可以带回更新的环境内容，倒退的快照连同环境一起丢弃。
    const stale = !legacy && (attempt < known.attempt || state !== known.state)
    if (!stale && known.boot === undefined && snap.boot !== undefined) bootstrapKnown = { ...known, boot: snap.boot }
    return { stale, terminal: false }
  }
  const wasTerminal = !newBoot && BOOTSTRAP_RANK[known.state] === 2 && attempt === known.attempt
  bootstrapKnown = { boot: snap.boot ?? known.boot, attempt, state }
  if (pendingFloor !== null) {
    // 采用了比点击时更新的一次（老后端：看到 running / 终态）= 这次尝试已经被观察到
    if (legacy ? state !== 'idle' : attempt > pendingFloor) clearPending()
  }
  const terminal = BOOTSTRAP_RANK[state] === 2 && !wasTerminal
  set({
    installing: state === 'running' || pendingFloor !== null,
    ...(snap.log !== undefined ? { log: snap.log } : {}),
    ...(state === 'failed' && snap.error ? { log: snap.error } : {}),
  })
  return { stale: false, terminal }
}

/**
 * 后端刚关掉本项目的会话、且变的东西说不清影响哪些面板（换环境、改指表增 / 换 / 删）：
 * 每个在用的面板都标 stale 重建——不只是失败的那些，成功画过的可能是按旧条件画的。
 * 由试运行 / 渲染派生、会随之变的前端缓存全在这一处作废（ADR 0106 的清单）：
 *   - renderStore：在途的渲染作废（换代 + abort，晚到的旧回包丢弃），每个面板标 stale（SVG / manifest /
 *     近期档随之换代，预览与挂载层跟着渲染键走）；
 *   - runtimeAssetStore：已查过的判定重查、素材清单重取（后端 stale 阶梯把改指表指纹算在判据里）；
 *   - scriptRunStore：「运行并发现图」已捕获的结果与在飞的那次作废。
 * 回 false = 等 store 加载期间换了项目（B 的面板与素材一个都不动）。
 */
async function restaleProjectRenders(
  epoch: number,
  { retryMissingInput = false, retryEntry = retryMissingInput }: { retryMissingInput?: boolean; retryEntry?: boolean } = {},
): Promise<boolean> {
  const [{ useRenderStore, renderEpoch }, { useRuntimeAssetStore }] = await Promise.all([
    import('@/store/renderStore'),
    import('@/store/runtimeAssetStore'),
  ])
  if (epoch !== projectEpoch) return false
  // 素材库「运行并发现图」的结果：按旧条件捕获的描述符不能再拿去「添加到画布」。scriptRunStore
  // 依赖本 store，这里 import 它会让 import 环变大——它订阅这两个代际，自己作废 / 重跑。
  // **同一次更新里一起推进**：订阅方先记下要重跑的（带「找不到数据」载荷的），再作废，再重跑——
  // 分两次推进的话，作废先删掉「没出图 + 找不到数据」那一行，重跑那一代就找不到它（Codex 评 #716 P2）
  useEnvStore.setState((s) => ({
    probeResultsGeneration: s.probeResultsGeneration + 1,
    ...(retryMissingInput ? { inputRemapGeneration: s.inputRemapGeneration + 1 } : {}),
  }))
  const render = useRenderStore.getState()
  // 在途的那几次是按旧条件画的：先作废（换代 + abort），晚到的回包不会把 stale 清掉、把旧图当权威
  const previousRenderEpoch = renderEpoch()
  render.invalidateInflight()
  const nextRenderEpoch = renderEpoch()
  const ids = [...new Set(Object.values(render.byKey).map((v) => v.fileId))]
  if (ids.length) render.markStale(ids)
  const runtime = useRuntimeAssetStore.getState()
  runtime.invalidate(Object.keys(runtime.byId))
  if (runtime.assets !== null) void runtime.loadAssets()
  // PNG 准入尚未加入 renderStore；回答数据位置 / 运行目录之后重新校验源，只放行本次作废。
  if (retryEntry) retryArtifactEntry({ from: previousRenderEpoch, to: nextRenderEpoch })
  return true
}

type EnvironmentSetting = 'global' | 'project' | 'workdir'
const writing = new Map<EnvironmentSetting, { reconcile: boolean }>()

// 同一设置的被动刷新也会新建对象。它不能吞掉这次针对特定脚本的检查结果。
function sameInterpreter(a: EngineEnvironment | null, b: EngineEnvironment | null): boolean {
  return a?.python === b?.python && a?.source === b?.source &&
    a?.project?.python === b?.project?.python && a?.project?.source === b?.project?.source &&
    a?.project?.consent === b?.project?.consent &&
    a?.project?.recommendation?.decision?.current_id === b?.project?.recommendation?.decision?.current_id
}

/** 全局解释器、项目解释器和运行目录各自按用户操作排序，但回包都包含整份项目快照。
 * 另一项已经写过 / 引擎已换代时只补读，不用晚回的旧快照覆盖新选择。
 * 写入不能撤回：早一次保存成功、后一次失败时也要读回实际设置，重新按它画图。 */
async function writeEnvironment(
  setting: EnvironmentSetting,
  save: () => Promise<{ global: EngineEnvironment } | { project: ProjectEnvironment }>,
  redraw = true,
): Promise<boolean> {
  const epoch = projectEpoch
  const seen = useEnvStore.getState().env
  const progress = bootstrapKnown
  const mine = { reconcile: writing.get(setting)?.reconcile ?? false }
  writing.set(setting, mine)
  const reconcile = async () => {
    if (await restaleProjectRenders(epoch, { retryEntry: true })) await useEnvStore.getState().refresh()
  }
  try {
    const result = await save()
    if (epoch !== projectEpoch) {
      // 全局设置也影响新项目。只取当前项目的快照，不能采用响应里的旧项目。
      if (setting === 'global') await useEnvStore.getState().refresh()
      return false
    }
    const latest = writing.get(setting)
    if (latest !== mine) {
      if (latest) {
        // A 已写入、B 仍在体检。不能展示 A 的回包，也不能让切换前的图在等待时重新生效。
        latest.reconcile = true
        if (redraw) await restaleProjectRenders(epoch, { retryEntry: true })
      } else await reconcile()
      return false
    }
    let patch: Partial<EnvState> = {}
    if (seen === useEnvStore.getState().env) {
      if ('global' in result) {
        const env = result.global
        if (!bootChangedInFlight(progress.boot, env.boot) && !applyBootstrap(env, (p) => { patch = p }).stale)
          patch.env = env
      } else if (seen && progress === bootstrapKnown) {
        patch.env = { ...seen, project: result.project }
      }
    }
    if (patch.env) useEnvStore.setState(patch)
    // 切换已提交：先撤掉旧画面的权威性，不让慢速补读给旧渲染留下回写窗口。
    if ((redraw || mine.reconcile) && !(await restaleProjectRenders(epoch, { retryEntry: true }))) return false
    if (!patch.env?.project && writing.get(setting) === mine) await useEnvStore.getState().refresh()
    return epoch === projectEpoch && writing.get(setting) === mine
  } catch (error) {
    if (epoch !== projectEpoch || writing.get(setting) !== mine) return false
    const code = error instanceof ApiError ? error.body?.code : undefined
    if (mine.reconcile || code === 'environment_selection_changed' || code === 'environment_locked') await reconcile()
    if (epoch !== projectEpoch || writing.get(setting) !== mine) return false
    throw error
  } finally {
    if (writing.get(setting) === mine) writing.delete(setting)
  }
}

export const useEnvStore = create<EnvState>((set, get) => ({
  env: null,
  checkingEnvironment: false,
  adoptedEnvironment: null,
  managedInstallNotice: null,
  log: '',
  installing: false,
  workdirConfirmation: null,
  dependencyPreparation: null,
  originConfirmation: null,
  missingInput: null,
  inputRemapGeneration: 0,
  probeResultsGeneration: 0,
  inputRemapSeen: null, inputRemapAdded: null,
  rewritePreview: null,
  rewriteSkipped: [],
  rewriteError: null,
  scriptBackupGeneration: 0,

  requestWorkdirConfirmation: (payload, projectId) => {
    if (projectId !== undefined && projectId !== currentProjectId()) return
    if (get().workdirConfirmation) return
    set({ workdirConfirmation: payload })
  },
  dismissWorkdirConfirmation: () => set({ workdirConfirmation: null }),
  requestMissingInput: (offer, projectId) => {
    if (projectId !== undefined && projectId !== currentProjectId()) return
    if (get().missingInput) return
    set({ missingInput: offer })
  },
  dismissMissingInput: () => {
    abortRewritePreview() // 预览还在等：连请求一起放弃（预览不改任何文件，放弃是安全的）
    set({ missingInput: null, rewritePreview: null, rewriteSkipped: [], rewriteError: null })
  },
  previewRewrite: async (entry, chosen, kind) => {
    const epoch = projectEpoch
    const offer = get().missingInput
    if (!offer) return null
    set({ rewriteSkipped: [], rewriteError: null })
    abortRewritePreview()
    const ctl = new AbortController()
    previewAbort = ctl
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      ctl.abort()
    }, REWRITE_PREVIEW_TIMEOUT_MS)
    try {
      const preview = await previewInputPathEdit(offer.script, entry, chosen, kind, ctl.signal)
      if (epoch !== projectEpoch || get().missingInput !== offer) return null
      set({ rewritePreview: preview })
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      if (ctl.signal.aborted) {
        // 用户放弃（「稍后」/ Esc）：什么都不说；超时：说一句，脚本没动
        if (!timedOut || get().missingInput !== offer) return null
        return formatMessage(msg('engine.rewritePreviewTimeout', undefined, 'errors'))
      }
      // 一处都改不了：后端逐条说了为什么（f-string 拼的、在字典键里……），对话框列出来
      const skipped = e instanceof ApiError ? (e.body?.params as { skipped?: unknown })?.skipped : null
      if (Array.isArray(skipped)) set({ rewriteSkipped: skipped as ScriptEditSkipped[] })
      return backendErrorText(e)
    } finally {
      clearTimeout(timer)
      if (previewAbort === ctl) previewAbort = null
    }
  },
  cancelRewrite: () => {
    abortRewritePreview()
    set({ rewritePreview: null })
  },
  commitRewrite: async () => {
    const epoch = projectEpoch
    const preview = get().rewritePreview
    if (!preview) return null
    try {
      const res = await commitScriptEdit(preview.token)
      if (epoch !== projectEpoch) return null
      set((s) => ({
        missingInput: null,
        rewritePreview: null,
        rewriteSkipped: [],
        rewriteError: null,
        scriptBackupGeneration: s.scriptBackupGeneration + 1,
      }))
      // 后端已经关掉会话、发了 panel.file_changed；因「找不到数据」失败的面板与素材库脚本也各自重排
      const { useRenderStore } = await import('@/store/renderStore')
      if (epoch !== projectEpoch) return null
      useRenderStore.getState().retryEnvironmentFailures()
      set((s) => ({ inputRemapGeneration: s.inputRemapGeneration + 1 }))
      useUiStore
        .getState()
        .setStatus(
          res.durable === false
            ? msg('engine.scriptEditNotDurable', { script: res.script }, 'errors')
            : msg('engine.rewriteDone', { script: res.script }, 'errors'),
          // 改写做成了打 ✓；没确认落盘的那句是提醒，留 ⓘ
          res.durable === false ? 'info' : 'done',
          // 「没确认落盘」不许几秒后自己消失
          res.durable === false ? { sticky: true } : { subline: msg('engine.rewriteDoneHint', undefined, 'errors') },
        )
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      // 令牌失效 / 预览之后脚本或数据又变了：确认页作废（令牌单次），回到选位置那一步说原因
      const text = backendErrorText(e)
      set({ rewritePreview: null, rewriteError: text })
      return text
    }
  },
  bumpScriptBackups: () => set((s) => ({ scriptBackupGeneration: s.scriptBackupGeneration + 1 })),
  restoreScriptBackup: async (backup, mode, options) => {
    const epoch = projectEpoch
    let error: string | null = null
    try {
      const res = options
        ? await restoreScriptBackupRequest(backup.id, mode, backup.current_sha256, options.pj, options.workingDocId)
        : await restoreScriptBackupRequest(backup.id, mode, backup.current_sha256)
      if (epoch !== projectEpoch) return null
      if (res.layout && options?.onLayoutRestored) {
        error = await options.onLayoutRestored(res.layout)
      }
      if (epoch !== projectEpoch) return null
      // 已换好、只是没确认落盘（`durable: false`）：照常刷新，但换一句提醒，不说「已恢复」就完事
      useUiStore
        .getState()
        .setStatus(
          res.durable === false
            ? msg('engine.scriptEditNotDurable', { script: backup.script }, 'errors')
            : msg('engine.scriptBackupRestored', { script: backup.script }, 'errors'),
          res.durable === false ? 'info' : 'done',
          // 「没确认落盘」不许几秒后自己消失
          { sticky: res.durable === false },
        )
      const { useRenderStore } = await import('@/store/renderStore')
      if (epoch !== projectEpoch) return null
      useRenderStore.getState().retryEnvironmentFailures()
    } catch (e) {
      if (epoch !== projectEpoch) return null
      error = backendErrorText(e)
    }
    get().bumpScriptBackups()
    return error
  },
  pointAtData: async (requested, chosen, kind) => {
    const epoch = projectEpoch
    const offer = get().missingInput
    try {
      const res = await addInputRemap(requested, chosen, kind)
      // 规则记在 A 上；B 的设置、确认框、渲染重排一个都不动
      if (epoch !== projectEpoch) return null
      const env = get().env
      if (env?.project) set({ env: { ...env, project: { ...env.project, input_remap: res.input_remap } } })
      // SSE may already have resumed PNG validation and opened the next missing-data gate.
      if (get().missingInput === offer) set({ missingInput: null })
      // 响应带回新代次：本地就作废，不等事件（事件丢了也不漏）；事件随后到时按代次去重，不再作废第二次
      get().onInputRemapChanged(res.input_remap.generation, 'added')
      useUiStore.getState().setStatus(msg('engine.missingInputRemembered', undefined, 'errors'), 'done')
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      return backendErrorText(e)
    }
  },
  forgetInputRemap: async (rule) => {
    const epoch = projectEpoch
    try {
      const res = await removeInputRemap(rule.kind, rule.from)
      if (epoch !== projectEpoch) return null
      const env = get().env
      if (env?.project) set({ env: { ...env, project: { ...env.project, input_remap: res.input_remap } } })
      // 重画按「找不到就报错」：同样本地按响应的代次作废，事件按代次去重
      get().onInputRemapChanged(res.input_remap.generation, 'removed')
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      return backendErrorText(e)
    }
  },
  onInputRemapChanged: (generation, reason) => {
    // 事件已按 pj 过滤到本项目（`handleServerEvent`）；换项目期间由 `restaleProjectRenders` 自己按代际丢弃
    const seen = get().inputRemapSeen
    if (seen !== null && generation <= seen) return
    set({ inputRemapSeen: generation, ...(reason === 'added' ? { inputRemapAdded: generation } : {}) })
    const epoch = projectEpoch
    // 删掉：只作废，回到「找不到就报错」；其余（新增 / 换了一处 / 补拉到的不知道是哪种）：因「找不到数据」
    // 失败的脚本也重跑——没有规则救它就再失败一次，不会多错
    void restaleProjectRenders(epoch, { retryMissingInput: reason !== 'removed' })
    // 设置里的「数据位置」列表：别的窗口改的也要看得见（回来的代次 ≤ 已见，不会再作废一次）
    void get().refresh()
  },
  noteInputRemapGeneration: (generation) => {
    const seen = get().inputRemapSeen
    if (seen === null) set({ inputRemapSeen: generation })
    else if (generation > seen) get().onInputRemapChanged(generation, 'catch_up')
  },
  requestDependencyPreparation: (offer, projectId) => {
    if (projectId !== undefined && projectId !== currentProjectId()) return
    if (get().dependencyPreparation) return
    set({ dependencyPreparation: offer })
  },
  dismissDependencyPreparation: () => set({ dependencyPreparation: null }),
  requestOriginConfirmation: (offer, projectId) => {
    if (projectId !== undefined && projectId !== currentProjectId()) return
    if (get().originConfirmation) return
    set({ originConfirmation: offer })
  },
  dismissOriginConfirmation: () => set({ originConfirmation: null }),
  noteEnvironmentAdopted: (env) => {
    set((s) => ({ adoptedEnvironment: { ...env, token: (s.adoptedEnvironment?.token ?? 0) + 1 } }))
    adoptedDismissTimer.start(ADOPTED_NOTICE_MS, () => get().dismissAdoptedEnvironment())
  },
  dismissAdoptedEnvironment: () => {
    adoptedDismissTimer.cancel()
    set({ adoptedEnvironment: null })
  },
  noteManagedInstall: (notice) => {
    if (managedNoticeTimer) clearTimeout(managedNoticeTimer)
    set((s) => ({ managedInstallNotice: { ...notice, token: (s.managedInstallNotice?.token ?? 0) + 1 } }))
    // 后端撤销窗口（`managedenv.UNDO_TTL_S`）过了，「撤销」已无处可去：胶囊随之收走
    managedNoticeTimer = setTimeout(() => get().dismissManagedInstallNotice(), MANAGED_INSTALL_NOTICE_MS)
  },
  dismissManagedInstallNotice: () => {
    if (managedNoticeTimer) clearTimeout(managedNoticeTimer)
    managedNoticeTimer = null
    set({ managedInstallNotice: null })
  },
  revertAdoptedEnvironment: async () => {
    const epoch = projectEpoch
    const notice = get().adoptedEnvironment
    const error = await get().setProjectPython(null)
    // 「改回」记在 A 上；切到 B 之后才回来的话，B 的提示与面板一个都不动
    if (epoch !== projectEpoch) return null
    if (error) return error
    if (get().adoptedEnvironment === notice) get().dismissAdoptedEnvironment()
    return null
  },

  undoManagedInstall: () => {
    if (undoInFlight?.epoch === projectEpoch) return undoInFlight.done
    const undoOnce = async (epoch: number): Promise<string | null> => {
      try {
        await undoManagedInstallRequest()
      } catch (e) {
        if (epoch !== projectEpoch) return null
        // 有脚本正在这个环境上运行：后端零副作用拒绝，撤销窗口仍在——通知**留着**，运行结束后再点即可
        const code = e instanceof ApiError ? e.body?.code : undefined
        if (typeof code === 'string' && UNDO_BUSY_CODES.has(code)) {
          return formatMessage(msg('engine.managedInstallUndoBusy', undefined, 'errors'))
        }
        // 窗口过期 / 登记已失效：撤销入口没有下文了，收走并说一句失败
        get().dismissManagedInstallNotice()
        return formatMessage(msg('engine.managedInstallUndoFailed', undefined, 'errors'))
      }
      if (epoch !== projectEpoch) return null
      get().dismissManagedInstallNotice()
      // 与「改回」同：后端已关掉本项目的会话；每个在用的面板都要按撤销后的环境重建
      await restaleProjectRenders(epoch)
      return null
    }
    const mine = { epoch: projectEpoch, done: undoOnce(projectEpoch) }
    undoInFlight = mine
    const clear = () => {
      if (undoInFlight === mine) undoInFlight = null
    }
    void mine.done.then(clear, clear)
    return mine.done
  },

  refresh: async () => {
    const epoch = projectEpoch
    // 读取在路上时 env 被别的回包写过（确认运行目录 / 采用环境 / 另一次读取）：这份快照可能是那次写**之前**的，
    // 整份写进来就把刚确认的事实盖回去（T12：装载期那次读取比紧接着的确认晚回来）。不盖，按此刻再读一次；
    // 再读的那份在路上又被写过就不落地——store 里已经是更晚到的事实
    for (let attempt = 0; attempt < 2; attempt++) {
      const seen = get().env
      const boot = bootstrapKnown.boot
      try {
        const env = await fetchEngineEnvironment()
        if (bootChangedInFlight(boot, env.boot)) return
        if (epoch !== projectEpoch) return // 响应里的 project 是发请求那个项目的
        if (get().env !== seen) {
          if (attempt === 0) continue
          return
        }
        // 进度和环境来自同一快照。先判时序，一起发布，防止进度没倒退但解释器被旧 GET 换回去。
        let progress: Partial<EnvState> = {}
        if (applyBootstrap(env, (p) => { progress = p }).stale) return
        set({ env, ...progress })
        if (epoch !== projectEpoch) return
        // 改指表的代次（ADR 0106 §五）：重连 / 页面恢复的补拉就是这一次刷新
        const g = env.project?.input_remap?.generation
        if (typeof g === 'number') get().noteInputRemapGeneration(g)
        return
      } catch {
        // 探测失败不该打扰用户：真要渲染时自然会报错
        return
      }
    }
  },

  install: async () => {
    if (get().installing) return
    const request = ++installRequest
    const boot = bootstrapKnown.boot
    pendingFloor = bootstrapKnown.attempt
    set({ installing: true, log: '' })
    try {
      const res = await installEngineEnvironment()
      if (request !== installRequest) return
      const { stale, terminal } = bootChangedInFlight(boot, res.boot)
        ? { stale: true, terminal: false }
        : applyBootstrap(res, (p) => set(p))
      if (stale) {
        // 这次点击只收到旧快照。若没有更新的事件接手，结束待定并核对当前状态。
        if (pendingFloor !== null) {
          clearPending()
          set({ installing: bootstrapKnown.state === 'running' })
          void get().refresh()
        }
        return
      }
      // POST 先于事件报终态，或安装前已经可用。与事件共用同一个终态判定，只补一次完整项目状态。
      if (terminal || ('ok' in res && res.ok === true)) void get().refresh()
      if (pendingFloor !== null && typeof res.attempt === 'number') {
        // 响应带着 (boot, attempt)：它就是这次点击的结算。attempt 比点击时更大 = 开出了新的一次（上面已采用并解除）；
        // 没变 = 这次点击没开出新尝试（已经在跑 / 装不了）——按响应里的状态说话，待定到此为止，不再等一个永远不来的新 attempt
        clearPending()
        set({ installing: bootstrapKnown.state === 'running' })
      }
      if (pendingFloor !== null && typeof res.attempt !== 'number') {
        pendingTimer = setTimeout(() => {
          pendingTimer = null
          if (pendingFloor === null) return
          if (import.meta.env.DEV) console.warn('[envStore] 安装已提交但 30s 内没观察到 running / 终态（老后端），用一次读取收尾')
          clearPending()
          set({ installing: bootstrapKnown.state === 'running' })
          void get().refresh()
        }, INSTALL_PENDING_TIMEOUT_MS)
      }
    } catch (e) {
      // 另一轮点击，或事件 / GET 已经确认这轮的进度。传输失败不能把正在进行的安装改成失败。
      if (request !== installRequest || pendingFloor === null) return
      clearPending()
      set({
        installing: false,
        log: e instanceof Error ? e.message : t('engine.installFailed', { ns: 'errors' }),
      })
    }
  },

  setPython: async (path) => {
    const epoch = projectEpoch
    try {
      await writeEnvironment('global', async () => ({ global: await setEngineEnvironment(path) }))
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      // 按 code 翻（`environment_mutating` = 安装进行中，暂时不能改），查不到才原文
      return e instanceof Error ? backendErrorText(e) : t('engine.setPythonFailed', { ns: 'errors' })
    }
  },

  setProjectPython: async (path, module) => {
    const epoch = projectEpoch
    try {
      await writeEnvironment('project', () => setProjectEnvironment(path, module))
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      return e instanceof Error ? backendErrorText(e) : t('engine.setPythonFailed', { ns: 'errors' })
    }
  },

  checkEnvironment: async (opts) => {
    if (get().checkingEnvironment) return null
    const epoch = projectEpoch
    const seen = get().env
    const boot = bootstrapKnown.boot
    const generation = get().probeResultsGeneration
    const current = () =>
      epoch === projectEpoch && boot === bootstrapKnown.boot &&
      generation === get().probeResultsGeneration && sameInterpreter(seen, get().env)
    set({ checkingEnvironment: true })
    try {
      const res = await checkProjectEnvironment(opts)
      // 结论只属于原来的项目和解释器，不能把旧建议装到用户刚选好的环境上。
      if (!current()) return null
      const env = get().env
      if (env?.project) set({ env: { ...env, project: { ...env.project, recommendation: res.recommendation } } })
      else await get().refresh()
      return null
    } catch (e) {
      return current() ? backendErrorText(e) : null
    } finally {
      // 换了项目时清空已由 `resetProject` 做过；这里只收自己这一次
      if (epoch === projectEpoch) set({ checkingEnvironment: false })
    }
  },

  cancelEnvironmentCheck: async () => {
    try {
      await cancelProjectEnvironmentCheck()
    } catch {
      // 取消失败不打扰：检查自己有总时限
    }
  },

  adoptCandidate: async (candidate, script, module) => {
    const epoch = projectEpoch
    try {
      await writeEnvironment('project', () => adoptEnvironmentCandidate(candidate, script, module))
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      // 环境在看到建议之后被重建 / 候选没了：建议已经过期，重新拿一份再让用户看
      if (e instanceof ApiError && (e.body?.code === 'environment_changed' || e.body?.code === 'environment_candidate_gone'))
        await get().refresh()
      return backendErrorText(e)
    }
  },

  setWorkdirMode: async (mode, opts) => {
    const epoch = projectEpoch
    const current = get().env?.project?.workdir?.mode ?? 'sandbox'
    // 「决定过」与「模式相同」是两件事：首开确认框里选「继续沙盒」时模式没变，但要把
    // 这个决定记下来（否则下一张图又问一遍）——那时 `confirmed` 为真，照样发 PATCH
    if (mode === current && !opts?.confirmed) return null
    // 两个真实 cwd 模式都要点头一次（ADR 0047 / 0057）：文案与机制逐条一致。首开确认框
    // 自己就是那一次点头（`confirmed`），不再弹第二层
    if (mode !== 'sandbox' && !opts?.confirmed) {
      const ok = await askConfirm(
        mode === 'project_root'
          ? {
              title: msg('engine.workdirRootConfirmTitle', undefined, 'errors'),
              body: msg('engine.workdirRootConfirmBody', undefined, 'errors'),
              confirmLabel: msg('engine.workdirRootConfirmOk', undefined, 'errors'),
            }
          : {
              title: msg('engine.workdirConfirmTitle', undefined, 'errors'),
              body: msg('engine.workdirConfirmBody', undefined, 'errors'),
              confirmLabel: msg('engine.workdirConfirmOk', undefined, 'errors'),
            },
      )
      if (!ok || epoch !== projectEpoch) return null
    }
    try {
      if (!(await writeEnvironment('workdir', () => setProjectWorkdir(mode), mode !== current))) return null
      set({ workdirConfirmation: null })
      // 只确认当前目录也要恢复被门禁挡住的渲染。
      const { useRenderStore } = await import('@/store/renderStore')
      if (epoch !== projectEpoch) return null
      useRenderStore.getState().retryEnvironmentFailures()
      const now =
        mode === 'project_root'
          ? 'engine.workdirNowProjectRoot'
          : mode === 'project'
            ? 'engine.workdirNowProject'
            : 'engine.workdirNowSandbox'
      useUiStore.getState().setStatus(msg(now, undefined, 'errors'), 'done')
      return null
    } catch (e) {
      if (epoch !== projectEpoch) return null
      return e instanceof Error ? e.message : t('engine.setPythonFailed', { ns: 'errors' })
    }
  },

  resetProject: () => {
    // 换代**排在清空与重取之前**：之前发出的请求作废，下面这次 refresh 属于新项目
    projectEpoch += 1
    writing.clear()
    startupRead = null
    const env = get().env
    // 首开确认框属于旧项目：A 项目问的问题不能由 B 项目回答；已见的改指表代次也是旧项目的——
    // 新项目的第一次刷新重新记起点
    if (env)
      set({
        env: { ...env, project: { open: false } },
        inputRemapSeen: null, inputRemapAdded: null,
        workdirConfirmation: null,
        dependencyPreparation: null,
        originConfirmation: null,
        missingInput: null,
        rewritePreview: null,
        rewriteSkipped: [],
        rewriteError: null,
        adoptedEnvironment: null,
        managedInstallNotice: null,
        checkingEnvironment: false,
      })
    else
      set({
        inputRemapSeen: null, inputRemapAdded: null,
        workdirConfirmation: null,
        dependencyPreparation: null,
        originConfirmation: null,
        missingInput: null,
        rewritePreview: null,
        rewriteSkipped: [],
        rewriteError: null,
        adoptedEnvironment: null,
        managedInstallNotice: null,
        checkingEnvironment: false,
      })
    void get().refresh()
  },

  onProgress: (p) => {
    const { terminal } = applyBootstrap(p, (patch) => set(patch))
    // 终态：环境那半边变了（建好了 / 失败了），读一次
    if (terminal) void get().refresh()
  },
}))

// 启动时项目已认领，环境探测与第一条事件流可能重叠。只让这一次开流
// 复用尚在途的读取。后续重连、恢复可见、安装与用户操作仍按原路径完整重读。
let startupRead: {
  epoch: number
  pj: string | null
  previous: EngineEnvironment | null
  ready: Promise<void>
} | null = null

export async function refreshStartupEnvironment() {
  const { env, refresh } = useEnvStore.getState()
  const read = { epoch: projectEpoch, pj: currentProjectId(), previous: env, ready: refresh() }
  startupRead = read
  try {
    await read.ready
  } finally {
    if (startupRead === read) startupRead = null
  }
}

export async function refreshOnStreamOpen() {
  const read = startupRead
  startupRead = null
  const current = () => read && read.epoch === projectEpoch && read.pj === currentProjectId()
  if (!read?.pj || !current()) return useEnvStore.getState().refresh()

  // 事件流建立前可能漏过改指。独立补拉代次，等较早的环境快照建立起点后
  // 再比较，不能让抢先回来的新代次成了起点，漏掉作废旧图的那一步。
  const remap = await fetchInputRemap(read.pj).catch(() => null)
  await read.ready
  if (!current()) return
  const state = useEnvStore.getState()
  if (
    state.env === read.previous ||
    !state.env?.project?.open ||
    state.inputRemapSeen === null ||
    typeof remap?.generation !== 'number'
  ) {
    return state.refresh()
  }
  state.noteInputRemapGeneration(remap.generation)
}
