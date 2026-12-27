import { createProjectFileCoordinator, type BindingSession, type BindingWrite, type BindingIntent } from '@/lib/projectFileCoordinator'
import type { ProjectFileResult } from '@/lib/projectFileSession'
import { create } from 'zustand'
import { pendingFigureRenders, sameFigureInputs, validFigureSnapshot, type FigureSnapshotSaveContext } from '@/lib/figureSnapshot'
import { figureExecutionOwnerKey } from '@/lib/capturedFigureSources'
import { perfSpan } from '@/perf/core'
import { enablePatches, produceWithPatches, type Patch } from 'immer'
import { centeringOf, syncProjectCentering, type BakedFactsOf, type TextBoxCentering } from '@/lib/textBoxCentering'
import { useAssetStore } from '@/store/assetStore'
import * as history from '@/lib/history'
import { rebaseToCurrentNative, sizeBasisOf, type SizeBasis } from '@/lib/panelNativeSize'
import { ApiError, fetchProjectFile, reserveProjectFile, confirmProjectFile, cancelProjectFile, fetchAutosave, fetchAutosaveSummary, probeAutosave, putAutosave, type AutosaveProbe } from '@/lib/api'
import { DOC_INDEX_KEY, extraDraftKeys, hasLocalBody, isForeignDocument, recordedProjectOf, recoveryKey, slotKey } from '@/lib/docOwnership'
import {
  captureLocalBackup, isCurrentLocalDraft, keepRecovery, readLocalSnapshot, readRecovery, recoverySources, removeMatching, resetLocalWriter, writeLocalDraft,
  type LocalSnapshot, type RecoverySource,
} from '@/lib/autosave/localDrafts'
import { planSavedChartSources, type ChartSourceReceipt } from '@/lib/chartSourceReceipts'
import { containsChartState } from '@/lib/documentFormat'
import { clearChangedChartSources } from '@/lib/chartSource'
import type { RestoreIssue } from '@/store/documentRestore'
import {
  blocksDiskWrite,
  createDiskWriter,
  hasUnsavedWork,
  type SaveIssue,
  type SaveState,
  type WrittenInfo,
} from '@/lib/autosave/diskWriter'
import { emitActivity } from '@/lib/activity'
import {
  LOCAL_MAX_MS,
  PROJECT_MAX_MS,
  PROJECT_QUIET_MS,
  projectWriteEnabled,
  type ProjectLayoutResult,
  type ProjectWriteSpec,
} from '@/lib/autosaveProject'
import { announceDocOpen } from '@/lib/docPresence'
import { currentProjectLabel } from '@/lib/projectLabel'
import {
  bindingForProject,
  sameProjectFileVersion,
  forgetProjectFile,
  readProjectFile,
  writeProjectFile,
  type ProjectFileBinding,
} from '@/lib/projectFile'
import { currentProjectId } from '@/lib/session'
import { sameRules } from '@/lib/specBinding'
import { msg, t, type UiMessage } from '@/i18n'
import { newId } from '@/lib/id'
import { boundedCount, captureTelemetry, classifyEditKind } from '@/lib/telemetry'
import { documentDigest, recordDiagnosticEvent } from '@/diagnostics'
import { patchRefs } from '@/diagnostics/patches'
import { remapGroupPath } from '@/lib/groupTree'
import { defaultCanvasName, type CanvasData, type FigureDocument, type FigureExecutionOwner, type FigureSnapshot, type CanvasObject, type PanelObject, type PanelOverride, type ProjectDocument } from '@/types/document'
import {
  SCHEMA_CURRENT,
  SCHEMA_PROJECT,
  canvasToDoc,
  docToCanvas,
  emptyProject,
  futureSchemaOf,
  migrateToProject,
  projectMetaOf,
  unknownCanvasKeys,
  type ProjectMeta,
} from '@/types/document'
import { anchorFollow, applyFollow, remapAnchors, selfMoved } from '@/lib/anchorFollow'
import { keepPageOnShrink } from '@/lib/figuresOf'
import { remapLineIds } from '@/lib/pathText'
import { pruneLiveCorners } from '@/lib/liveCornerRecord'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import type { PreviewOwner } from '@/lib/previewOwner'

enablePatches()


/** 「最近文档」条目：只存列表要显示的字段 */
export interface RecentDoc {
  id: string
  name: string
  savedAt: number
  objects: number
  /** 画布数；旧条目无此字段 = 1 */
  canvases?: number
  /**
   * 写下这一条时开着的是哪个项目（审计 T04）。索引是**跨项目共用一份**的
   * （localStorage 一个键），不记的话别的项目的文档混在列表里没人认得出。
   *
   * **旧条目没有这两个字段，而缺席就是缺席**：那是「不知道属于哪个项目」，
   * 既不能当成「属于当前项目」，也不能当成「属于别的项目」——补一个默认值
   * 就是替它编一个归属出来。
   */
  projectId?: string
  /** 写下那一刻这个项目叫什么（项目后来改名不追认） */
  projectName?: string
}

/**
 * 一条撤销历史。
 *
 * label 是**描述符**而不是翻译好的字符串：撤销栈活得比一次渲染长，存
 * "删除 3 个对象" 之后用户切到英文，历史面板与撤销 toast 里还是中文，而且
 * 再也换不回来（参数已经被拼死在字符串里）。
 * 这是运行时状态，**不进 .tavotto 文档**——文档 schema 一个字节没动。
 */
export interface HistoryEntry {
  label: UiMessage
  patches: Patch[]
  inverse: Patch[]
  /**
   * 这条改过哪些面板的 w/h、那时按哪个原生图幅量的（`lib/panelNativeSize`）。
   * 原生图幅会在历史之外被渲染同步静默改掉；撤销 / 重做打回来的 w/h 要换算到
   * 此刻的图幅上，否则缩放比错了。没改面板尺寸的条目不带。
   */
  sizeBasis?: SizeBasis[]
  /** This entry replaces the archived Figure together with its certified inputs. */
  pairedFigureSnapshots?: true
}

/** 非激活画布的撤销栈存放处（切换画布时换入换出） */
export interface CanvasSession {
  past: HistoryEntry[]
  future: HistoryEntry[]
}

type Recipe = (draft: FigureDocument) => void

/**
 * 事务收尾前的派生修正：`endTxn` 在压缩成一条历史**之前**依次跑一遍，改动并进这条
 * 事务。给「手势进行中不许写、手势结束时必须和手势一起进历史」的派生值用——
 * 典型是渲染回来的原生图幅（`useEngineSync`）：手势中途写进去，缩放 / 裁剪的下一帧
 * 按按下时抓的旧几何写绝对尺寸，会把它盖掉；手势结束后再 silent 写，又不在这条
 * 历史里，撤销 / 重做就不自洽。丢弃的事务不跑（回滚后由派生方自己 silent 补）。
 */
const txnFinalizers = new Set<Recipe>()

/** 登记一个事务收尾修正，返回注销函数。 */
export function registerTxnFinalizer(fn: Recipe): () => void {
  txnFinalizers.add(fn)
  return () => {
    txnFinalizers.delete(fn)
  }
}

/**
 * 提交后的**override 目标身份**抄写（ADR 0083）：给这一次新写 / 改了值的 override
 * 抄上写它时那一版 manifest 的 `identity`。挂在 commit / txnUpdate 这两个唯一的
 * 文档写入口上，而不是散在二十来个 override 写入点里——新增一个写 override 的动作
 * 不会因为忘了抄而静默退回「按位置匹配」。抄写本身在 `lib/overrideIdentity`（纯函数），
 * 它要读渲染态，所以由渲染同步方登记（`useEngineSync`），这里不 import 渲染态。
 * 抄写的补丁并进同一条历史 / 同一个事务：撤销一次连身份一起打回。
 */
type OverrideStamper = (draft: FigureDocument, base: FigureDocument, next: FigureDocument) => void
let overrideStamper: OverrideStamper | null = null

/** 登记 override 身份抄写，返回注销函数（只注销自己登记的那一个）。 */
export function registerOverrideStamper(fn: OverrideStamper): () => void {
  overrideStamper = fn
  return () => {
    if (overrideStamper === fn) overrideStamper = null
  }
}

/**
 * 一次提交里的 override **从哪来**（ADR 0083）——由调用方显式说，不从数据里推断：
 *
 * - `'edit'`（默认）：用户此刻的编辑，新写 / 改了值的条目抄身份；
 * - `'restored'`：从存储原样读回来的一整份（布局版本、写回历史、写回基线）。这些条目的
 *   身份是**它们写下那一刻**的事实，按此刻的 manifest 重抄等于把旧编辑按位置绑到新对象上
 *   （#602 评审 P1：同一 (gid, prop) 在当前文档与要恢复的版本里记着同一个身份、只是值不同
 *   ——最常见的恢复——看起来和「原地改值」一模一样，推断不出来）。整次提交不抄，
 *   存的是什么就是什么，没带身份的也照旧不带（按位置，与引入身份之前一致）。
 *
 * `anchors`：引线跟随（`lib/anchorFollow`）。缺省 = 目标动了就跟；`'asWritten'` = 这份内容里引线已经放好了
 * （后端算好的方案），原样写。`overrides: 'restored'` 是存储里的一整份，同样原样写。
 */
export type CommitOptions = { overrides?: 'edit' | 'restored'; anchors?: 'follow' | 'asWritten'; undoAlso?: Recipe; pairedFigureSnapshots?: true }

/** 素材的写回基线事实：项目默认居中判「这张图是不是显示原件」要看它（`lib/textBoxCentering.drawnByEngineWithout`） */
const bakedFactsOf: BakedFactsOf = (fileId) => useAssetStore.getState().byId[fileId]

/** 此刻项目的文字居中默认（字段缺失 = layout）。在调用时取，模块求值时 store 还没建好 */
function currentCentering(): TextBoxCentering {
  return centeringOf(useDocumentStore.getState().projectMeta.textBoxCentering)
}

/**
 * 这张图若写下 `overrides`，提交收尾时项目默认居中会让它变成什么（ADR 0241 §二）——与 `produceStamped` 同一个
 * `syncProjectCentering`，不另写一份判据。给「先试画、再提交」的路径用：试画的 patches 要与提交后渲染的一致，
 * 否则提交后多出那一条标记会再画一次（进单图编辑时的自动重画，#3097）。
 */
export function withProjectCentering(panel: PanelObject, overrides: PanelOverride[]): PanelOverride[] {
  const draft = { objects: [{ ...panel, overrides: [...overrides] }] as CanvasObject[] }
  syncProjectCentering(draft, currentCentering(), bakedFactsOf)
  return (draft.objects[0] as PanelObject).overrides
}

interface FollowGesture {
  /** 手势开始时的对象 */
  start: readonly CanvasObject[]
  /** 手势里自己几何被改过的 / 已经跟随过的引线 */
  own: Set<string>
  followed: Set<string>
}

/**
 * 进行中事务的引线跟随状态。拖动的写法是「每一帧按起手快照写绝对位置」，所以跟随也必须每一帧从手势起点算：
 * 按上一帧累加的话，选区里的引线会被下一帧的绝对写入与上一帧的跟随结果各改一半。
 */
let followGesture: FollowGesture | null = null

function followAnchors(d: FigureDocument, base: FigureDocument, next: FigureDocument, gesture?: FollowGesture | null): void {
  if (base.objects === next.objects || !next.objects.some((o) => o.anchor)) return
  const moved = selfMoved(base.objects, next.objects)
  for (const id of moved) gesture?.own.add(id)
  const patches = anchorFollow(gesture?.start ?? base.objects, next.objects, {
    own: gesture?.own ?? new Set(moved),
    restore: gesture?.followed,
  })
  for (const id of patches.keys()) gesture?.followed.add(id)
  applyFollow(d.objects, patches)
}

/** `produceWithPatches` + 身份抄写：两段补丁按时序拼成一份（反向补丁倒序）。 */
function produceStamped(
  base: FigureDocument,
  recipe: Recipe,
  opts?: CommitOptions,
  /** 进行中的手势（只有激活画布的提交传）：引线按手势起点算，不逐帧累加 */
  gesture?: FollowGesture | null,
): [FigureDocument, Patch[], Patch[]] {
  const [next, patches, inverse] = produceWithPatches(base, recipe)
  if (!patches.length) return [next, patches, inverse]
  const stamp = opts?.overrides === 'restored' ? null : overrideStamper
  const centering = currentCentering()
  const [stamped, more, moreInverse] = produceWithPatches(next, (d) => {
    // 项目默认的文字居中（ADR 0241 §二）：先于身份抄写与来源清理，让它们看到的是落定后的 overrides
    syncProjectCentering(d, centering, bakedFactsOf)
    if (opts?.overrides !== 'restored' && opts?.anchors !== 'asWritten') followAnchors(d, base, next, gesture)
    if (opts?.overrides !== 'restored') keepPageOnShrink(d, base, next)
    stamp?.(d, base, next)
    clearChangedDocumentSources(d, base, opts?.pairedFigureSnapshots)
    // 路径实时圆角的记录：几何改过、对不上就删（集中在这一处，ADR 0185 M7 方案 B）
    pruneLiveCorners(d, base, next)
  })
  return [stamped, [...patches, ...more], [...moreInverse, ...inverse]]
}

/** 页面坐标里的一个点（mm）。 */
export type TxnAnchor = { x: number; y: number }

/**
 * 进行中手势登记的**锚点**：收尾修正改对象尺寸时，按它反推 x/y，让手势刻意
 * 固定住的那一点在页面上不动（缩放 = 被拖手柄的对边，裁剪 = 整图锚点）。
 * 由手势在开事务之后登记，只在这一个事务里有效：开新事务、事务结束（含丢弃）都清空。
 * 没登记的对象，收尾修正按默认锚点（包围盒左上角）换算。
 */
const txnAnchors = new Map<string, TxnAnchor>()

export function setTxnAnchor(objectId: string, anchor: TxnAnchor): void {
  if (useDocumentStore.getState().txn) txnAnchors.set(objectId, anchor)
}

/** 收尾修正读：当前事务里这个对象登记的锚点（没有 = undefined）。 */
export function txnAnchorOf(objectId: string): TxnAnchor | undefined {
  return txnAnchors.get(objectId)
}

/* -------------------------------------------------------------------------- */
/*  恢复门（文档恢复可靠性，CONTRACT 2.4）                                       */
/*                                                                            */
/*  「项目 ready」与「文档 ready」是两件事：工作台挂载、项目认领完成时，上次的     */
/*  排版往往还在路上（last / 自动保存 GET、重试、等用户选）。这段时间内存里的     */
/*  是一份**占位文档**——不是用户的文档，它不许写 currentDoc / 最近文档 / 归属 /    */
/*  last / 时间线，也不许排队自动保存；所有能写文档的入口（commit、事务、撤销、    */
/*  画布增删改……）一律看这扇门。                                                */
/*                                                                            */
/*  门是模块级的一个值（再镜像到 store 上一个只读字段给界面用）：                  */
/*    restoring  某次恢复在路上（持当前代次令牌的安装才能写）                      */
/*    needs_user 恢复没成、等用户处理（占位文档仍不许写；出口是重试 / 打开别的 /   */
/*               继续新建）                                                      */
/*    ready      文档已定（恢复成功 / 显式准备 / 确认没有历史 / 用户明确新建）      */
/*                                                                            */
/*  **离开旧文档的冲刷在设门之前做**（`resetForNewProject` 第一步），DiskWriter 已   */
/*  排的队不清；门只管「还没准备好的目标文档」。                                   */
/* -------------------------------------------------------------------------- */

export type RestoreReason =
  | 'restored'
  | 'prepared'
  | 'explicit'
  | 'empty'
  | 'blank_requested'
  | 'continued_new'
  | 'failed'
  | 'superseded'
  | 'initial'

export interface RestoreGate {
  state: 'restoring' | 'ready' | 'needs_user'
  /** 恢复代次：每开始一次恢复 / 每次被显式意图取代都前进 */
  gen: number
  /** 这扇门说的是哪个项目（没开项目 = null） */
  pj: string | null
  /** 落定时开着的文档（恢复中为 null） */
  docId: string | null
  /** 恢复落定所授权的那次载入。门已打开后，普通切换不会再推进 gen。 */
  settledLoadSeq?: number
  reason: RestoreReason
}

/** 提交权：只有持**当前代次**令牌的安装才能在门关着时写 */
export interface RestoreToken {
  gen: number
  pj: string | null
}

export type DocumentReadiness = 'ready' | 'superseded' | 'timeout'

/** 初值 `ready`：playground / 嵌入画布 / 单测不经启动链，不该被一扇没人开的门卡住 */
let gate: RestoreGate = { state: 'ready', gen: 0, pj: null, docId: null, reason: 'initial' }
let gateSeq = 0
/** 正在用令牌安装文档（那一刻订阅方看到的是真文档，不是占位） */
let installingUnderToken = false
/** 令牌发出时占位文档的身份（`persistedIdentity`）：门关着期间它被绕过门改过就让位 */
let tokenIdentity: { gen: number; identity: readonly unknown[] } | null = null

export const getRestoreGate = (): RestoreGate => gate

/** 当前文档是不是还没准备好的占位（门没开，且不是令牌安装的那一刻） */
export const isDocumentPlaceholder = (): boolean => gate.state !== 'ready' && !installingUnderToken

interface ReadyWaiter {
  pj: string | null
  resolve: (r: DocumentReadiness) => void
  timer: ReturnType<typeof setTimeout> | undefined
}
const readyWaiters = new Set<ReadyWaiter>()

function releaseWaiters(): void {
  for (const w of [...readyWaiters]) {
    let verdict: DocumentReadiness | null = null
    if (gate.state === 'ready') {
      // `initial` 的门不属于任何项目：没有恢复在路上，谁来问都是 ready
      verdict = gate.reason === 'initial' || gate.pj === w.pj ? 'ready' : 'superseded'
    } else if (gate.pj !== w.pj) {
      verdict = 'superseded'
    }
    if (!verdict) continue
    readyWaiters.delete(w)
    clearTimeout(w.timer)
    w.resolve(verdict)
  }
}

function setGate(next: RestoreGate): void {
  gate = next
  useDocumentStore.setState({ restoreGate: next })
  releaseWaiters()
}

/**
 * 仅给用例：把门放回「还没有任何恢复发生过」的初始态。一个用例要模拟「又一次全新启动」时调
 * （真实的全新启动是模块重新求值，门天然是初值）。清掉等待者与令牌身份，不碰文档本身。
 */
export function resetRestoreGateForTests(): void {
  for (const w of readyWaiters) clearTimeout(w.timer)
  readyWaiters.clear()
  tokenIdentity = null
  installingUnderToken = false
  useDocumentStore.setState({ restoreIssue: null, restoreMetaIssue: null })
  setGate({ state: 'ready', gen: ++gateSeq, pj: null, docId: null, reason: 'initial' })
}

/** 门等待的上限：`needs_user` 期间一直等用户，最长这么久（交接据此给终局） */
export const DOCUMENT_READY_TIMEOUT_MS = 120_000

/**
 * 预览归属的捕获点：正文身份（项目 / 文档 / 载入代次）与恢复门代次一起冻结，
 * 读回来的预览只有在同一个正文、同一道门下才准落进 store / 缓存。
 *
 * `refresh` 只在「正文没换、恢复门前进了一代」时续期；正文换了就返回原来那个（`still` 已为假），
 * 旧正文不会被重新认领给新项目。
 */
export function captureDocumentPreviewOwner(): PreviewOwner {
  const state = useDocumentStore.getState()
  const pj = projectOfDoc().id
  const project = captureProjectEpoch()
  const sameDocument = () => {
    const now = useDocumentStore.getState()
    return project.still() && projectOfDoc().id === pj && now.documentId === state.documentId
      && now.loadSeq === state.loadSeq
  }
  const atGate = (restoreGen: number): PreviewOwner => {
    const owner: PreviewOwner = {
      pj,
      key: JSON.stringify([pj, project.generation, state.documentId, state.loadSeq, restoreGen]),
      still: () => sameDocument() && gate.gen === restoreGen && !isDocumentPlaceholder(),
      refresh: () => sameDocument() && !isDocumentPlaceholder() && gate.gen !== restoreGen
        ? atGate(gate.gen) : owner,
    }
    return owner
  }
  return atGate(gate.gen)
}

/**
 * 等「`pj` 这个项目的文档」准备好。门 ready 且 pj 相同 → `'ready'`；被取代 / 切了项目 → `'superseded'`；
 * `needs_user` 期间继续等，最长 `timeoutMs` → `'timeout'`。
 */
export function whenDocumentReady(
  pj: string | null,
  opts: { timeoutMs?: number } = {},
): Promise<DocumentReadiness> {
  if (gate.state === 'ready') {
    return Promise.resolve(gate.reason === 'initial' || gate.pj === pj ? 'ready' : 'superseded')
  }
  if (gate.pj !== pj) return Promise.resolve('superseded')
  return new Promise<DocumentReadiness>((resolve) => {
    const w: ReadyWaiter = { pj, resolve, timer: undefined }
    w.timer = setTimeout(() => {
      readyWaiters.delete(w)
      resolve('timeout')
    }, opts.timeoutMs ?? DOCUMENT_READY_TIMEOUT_MS)
    readyWaiters.add(w)
  })
}

/** 令牌还是当前代次、门也还在「恢复中」（别的意图取代了 / 已落定 = 不再有提交权） */
export const isRestoreTokenCurrent = (token: RestoreToken): boolean =>
  gate.state === 'restoring' && gate.gen === token.gen && gate.pj === token.pj

/**
 * 开始一次恢复：门关上，代次前进（旧令牌从此无提交权）。冷启动 / 切项目 / 重试都走这一个入口。
 * 旧文档的冲刷必须在调它**之前**做完（见本节说明）。
 */
export function beginRestore(pj: string | null): RestoreToken {
  const token: RestoreToken = { gen: ++gateSeq, pj }
  tokenIdentity = null
  useDocumentStore.setState({ restoreIssue: null })
  setGate({ state: 'restoring', gen: token.gen, pj, docId: null, reason: 'initial' })
  return token
}

/** 把占位文档此刻的身份记给这个令牌：之后若被绕过门改过（身份变了），这次安装让位 */
export function armRestoreToken(token: RestoreToken): void {
  if (!isRestoreTokenCurrent(token)) return
  tokenIdentity = { gen: token.gen, identity: persistedIdentity(useDocumentStore.getState()) }
}

/** 令牌有提交权，且占位文档没有被绕过门改过 */
export function canCommitRestore(token: RestoreToken): boolean {
  if (!isRestoreTokenCurrent(token)) return false
  if (tokenIdentity?.gen === token.gen && !matchesPersistedIdentity(tokenIdentity.identity)) return false
  return true
}

export type SettleOutcome =
  | { state: 'ready'; reason: Exclude<RestoreReason, 'initial'> }
  | { state: 'needs_user'; issue: RestoreIssue }

/**
 * 恢复落定。令牌过期（被显式意图 / 新一轮恢复取代）返回 false，什么都不改。
 * `ready` 且文档仍是占位（确认没有历史 / 用户要求空白启动）：占位在这一刻转正——此前它没有归属、
 * 没有身份广播，转正才补上（同 `switchDocument` 换进来的那一刻）。
 */
export function settleRestore(token: RestoreToken, outcome: SettleOutcome): boolean {
  if (!isRestoreTokenCurrent(token)) return false
  const { documentId: docId, loadSeq } = useDocumentStore.getState()
  if (outcome.state === 'ready') {
    // 占位转正：确认没有历史 / 开空白 / 让位给绕过门写进来的那份内存文档（后者此前同样没有归属）
    if (outcome.reason === 'empty' || outcome.reason === 'blank_requested' || outcome.reason === 'superseded') {
      adoptDocumentOwner(docId)
      announceDocOpen(docId)
    }
    tokenIdentity = null
    setGate({ state: 'ready', gen: token.gen, pj: token.pj, docId, settledLoadSeq: loadSeq, reason: outcome.reason })
    return true
  }
  useDocumentStore.setState({ restoreIssue: outcome.issue })
  setGate({ state: 'needs_user', gen: token.gen, pj: token.pj, docId: null, reason: 'failed' })
  return true
}

/** 落定之后给同一代次的门改个更准的理由（教程 prepare：普通切换先取代成 `explicit`，确认后改记 `prepared`） */
export function relabelReadyGate(gen: number, reason: RestoreReason): void {
  if (gate.state !== 'ready' || gate.gen !== gen) return
  setGate({ ...gate, reason })
}

/**
 * 显式意图（新建 / 打开排版 / 打开最近 / 教程 prepare / 继续新建 / 选中候选）取代旧恢复：
 * 代次前进、门置 ready。门本来就开着时什么都不动——已经定了的恢复记录不被后来的普通切换改写。
 */
export function supersedeRestore(docId: string, reason: RestoreReason): void {
  if (gate.state === 'ready') return
  tokenIdentity = null
  useDocumentStore.setState({ restoreIssue: null })
  // switchDocument 即将在本轮同步安装一次。等微任务真正执行时不能把后续的普通切换也当成用户当时的选择。
  const settledLoadSeq = useDocumentStore.getState().loadSeq + 1
  setGate({ state: 'ready', gen: ++gateSeq, pj: currentProjectId(), docId, settledLoadSeq, reason })
}

/**
 * 项目没了 / 回到 Picker 且不再等这次恢复（`dropProject`）：门放成 ready（占位已经没有用户可达的界面），
 * 等待者拿 `superseded`。
 */
export function releaseRestoreGate(): void {
  if (gate.state === 'ready') return
  tokenIdentity = null
  useDocumentStore.setState({ restoreIssue: null })
  setGate({ state: 'ready', gen: ++gateSeq, pj: null, docId: null, reason: 'superseded' })
}

/** 门关着时被拒的写入：`needs_user` 时交给 `documentRestore` 登记的处理（静默开新排版 / 自动再试 / 说一句去哪选） */
let blockedWriteNotifier: (() => void) | null = null
export function onBlockedWrite(fn: (() => void) | null): void {
  blockedWriteNotifier = fn
}

/** 写入口的门：占位文档不许写。`notify` = 用户动作被拒，要说一句；派生写入静默 */
export function writesBlocked(notify = true): boolean {
  if (windowHold) {
    if (notify) windowBlockedNotifier?.()
    return true
  }
  if (!isDocumentPlaceholder()) return false
  if (notify && gate.state === 'needs_user') blockedWriteNotifier?.()
  return true
}

/**
 * 同一份排版在两个窗口开着时，这个窗口的编辑权（ADR 0181）：
 *  - `contested`：后开的窗口，收到「另一个窗口已端着这份」——选「在这里编辑」/「存成副本」之前只读；
 *  - `yielding`：正被另一个窗口接管，在把没存的改动存好——此时已不收新编辑，但还要写盘；
 *  - `yielded`：已被接管——只读，自动保存不写盘（改动留在这个窗口里，可「存成副本」）。
 * 只读靠两样：写入口的门（`writesBlocked`）+ 自动保存挂起（`suspendAutosaveFor`，换文档即解除）。
 * `switchDocument` 换到任何文档都清掉它——权属于「这份排版」，不属于窗口。
 */
export interface WindowHold {
  role: 'contested' | 'yielding' | 'yielded'
  docId: string
  /**
   * 让出时那次存盘没确认成功（`yielded` 才有意义）：此刻内存里的内容不一定在盘上。
   * `dirty` 不能当「已落盘」的证据——`flushAutosaveNow` 排队写盘时就把它清了，写盘失败才在后面把
   * `saveState` 推成 `save_error` / `conflict`；进入只读时记下的内容摘要又已经含着这些改动。
   */
  unsaved?: boolean
}
let windowHold: WindowHold | null = null
/** 挂起是不是这里设的（别把教程等别处设的挂起一并放开） */
let holdSuspended = false
export const getWindowHold = (): WindowHold | null => windowHold
/** 进入只读那一刻内存里文档的摘要：只读期间内存被改了（`endTxn` 收尾不过门，进行中的事务可能落地）要认得出来 */
let holdDigest: string | null = null

/**
 * 只读期间内存里的文档被改过吗（与进入只读那一刻比）。`dirty` 管不到这条：只读窗口的自动保存被挂起，
 * 落进内存的改动不会把 `dirty` 置位——接管时载入最新版前要靠它判「有没有自己的改动要保护」。
 */
export function holdContentChanged(): boolean {
  return holdDigest !== null && documentDigest(useDocumentStore.getState().doc) !== holdDigest
}

/**
 * 这个窗口手里有没有「不确定已经落盘」的内容：让出时存盘没成功、保存状态卡在失败 / 冲突、`dirty`、
 * 或只读期间内存被改过。接管载入最新版之前问它——是就必须把内存里这份保护进恢复槽位。
 */
export function holdHasUnconfirmedContent(): boolean {
  const s = useDocumentStore.getState()
  return (
    windowHold?.unsaved === true ||
    s.dirty ||
    s.saveState === 'save_error' ||
    s.saveState === 'conflict' ||
    holdContentChanged()
  )
}

export function setWindowHold(next: WindowHold | null): void {
  windowHold = next
  if (next && next.role !== 'yielding') {
    holdDigest = documentDigest(useDocumentStore.getState().doc)
    suspendAutosaveFor(next.docId)
    holdSuspended = true
  } else if (!next) {
    holdDigest = null
    if (holdSuspended) {
      holdSuspended = false
      resumeAutosave()
    }
  }
  // 同步订阅可能切文档或再次设置只读。挂起和摘要必须和只读状态一起生效。
  useDocumentStore.setState({ windowHold: next })
}

/** 只读期间用户动手被拒：由 `documentRestore` 登记，说一句先选（与 `onBlockedWrite` 平行） */
let windowBlockedNotifier: (() => void) | null = null
export function onWindowBlockedWrite(fn: (() => void) | null): void {
  windowBlockedNotifier = fn
}

/** 保存元数据（下次自动恢复用的 last / owner）没写成：与 `saveState` 正交 */
export interface RestoreMetaIssue {
  docId: string
  pj: string | null
}

type PersistedListener = (docId: string, pj: string | null, metadata: PersistedMetadata) => void
export type PersistedMetadata = 'ok' | 'failed' | 'owner_unknown' | undefined
const persistedListeners = new Set<PersistedListener>()

/**
 * 某份文档的**正文**真的写盘成功了（不看是不是当前文档，pj 是排队那一刻的）。
 * 给「保存成功后补记 last」这类元数据落账用；返回注销函数。UI 那一半仍按 `isCurrentDoc` 守。
 */
export function onDocumentPersisted(fn: PersistedListener): () => void {
  persistedListeners.add(fn)
  return () => {
    persistedListeners.delete(fn)
  }
}

interface ProjectWriteTarget {
  docId: string
  projectId: string
  file: string | null
  base: string
}

interface ProjectConflict extends ProjectWriteTarget {
  recovery?: true
}

interface DocumentState {
  /** 当前激活画布的活跃编辑态（schema 2 形状；画布编辑代码只认它） */
  doc: FigureDocument
  /** 本次编辑会话的项目文档身份；自动保存槽位、最近文档、版本都按它索引 */
  documentId: string
  /** 项目级元数据（schema 3 顶层）；画布名在 doc.name / canvases[].name */
  projectMeta: ProjectMeta
  /** 全部画布（数组序 = 显示顺序）；激活画布的内容以 doc 为准，此处为最后同步的快照 */
  canvases: CanvasData[]
  activeCanvasId: string
  canvasSessions: Record<string, CanvasSession>
  /**
   * 打开的画布标签（Tab ≠ 画布列表：关标签不删画布）。
   * 按 documentId 持久化在本机，刷新后恢复；激活画布必然在其中。
   */
  openTabs: string[]
  /** 有改动尚未写入本机自动保存 */
  dirty: boolean
  /**
   * 保存生命周期（R-06）。**它是文档的一个字段，不是一次通知**——改造前
   * `saving` / `save_error` / `conflict` 都只是一个 4.5 秒后自动消失的状态条，
   * 刷新即丢，而磁盘上那份可能已经落后半小时。见文件末尾 `SaveState`。
   */
  saveState: SaveState
  /** `saveState` 说卡在哪一步，它说卡的是什么；保存没卡住时为 null */
  saveIssue: SaveIssue | null
  /**
   * 与保存进度**正交**的一件待裁决的事（未决的恢复副本 / 那份文档读不了）。
   * 单独一根轴，不进 `saveState`——见 `DocNotice` 的说明。
   */
  docNotice: DocNotice | null
  /** 恢复门的镜像（只读，给界面用；写入口只在本文件的 `setGate`） */
  restoreGate: RestoreGate
  /** 这个窗口对这份排版的编辑权（同一份排版在两个窗口开着，ADR 0181）；null = 正常 */
  windowHold: WindowHold | null
  /**
   * 上次的排版没能恢复、等用户处理的那件事（一句话 + 一个主按钮，见顶栏芯片）。与 `saveState` 正交：
   * 一次 `saved → clean` 清不掉它；只有恢复成功 / 用户选了出口才清。
   */
  restoreIssue: RestoreIssue | null
  /** 正文存下了、但「下次自动恢复」要用的元数据没更新（与 `saveState` 正交，下次保存成功清掉） */
  restoreMetaIssue: RestoreMetaIssue | null
  /**
   * 这份排版的自动保存写不进项目（文件夹只读，ADR 0211 第二期 PR 2）：存的是 documentId，**等于当前文档时**顶栏保存处
   * 说一句「这个文件夹只读 · 修改存在本机」。与 `saveState` 正交（本机那份照常存好）；下一次写进项目成功就清。
   */
  projectReadOnlyDoc: ProjectWriteTarget | null
  /**
   * 自动保存写进项目时撞上外部修改、还没裁决（ADR 0211 第二期 PR 2，维护者 2026-11-27）：`base` 是当时绑定的修订号（没有 = ''）。
   * **只走顶栏胶囊**（「别处有改动」），不弹对话框打断编辑；用户点胶囊或按 ⌘S 才进 ⌘S 同一个冲突岔口。
   * 绑定的修订号变了（裁决完）它就不再成立，顶栏据此自己熄灭。与 `saveState` 正交：本机槽位照常写。
   */
  projectConflict: ProjectConflict | null
  /**
   * 写进项目连着失败（后端判 `busy` / `failed` / `refused`，两次以上）的文档（PR 3）：本机槽位存着，但项目里那份没写成——
   * 不能再说「已保存」。顶栏落到现有的「保存失败」档（带重试 = 再存一次）；下一次写成就清。单次瞬时失败（Windows 杀毒软件占着
   * 文件，后端已退避重试）不闪红。
   */
  projectWriteFailedDoc: ProjectWriteTarget | null
  /**
   * 项目文件夹被改名 / 挪走了（B4，后端 409 `project_folder_missing` / 自动保存回 `folder_missing`）：存的是**项目 id**，
   * **等于当前项目时**顶栏落到「项目文件夹不在原位」档（说明 + 「重新选择文件夹」）。它说的是项目、不是某份文档，所以不挂 documentId。
   * 本机槽位照常存着最新编辑；下一次写进项目成功（文件夹改回来了）就清，用户重新选了文件夹（换了项目）也清。
   */
  projectFolderMissingFor: string | null
  /**
   * 「整体换文档」的代次，每次载入 +1（磁盘恢复 / 载入布局 / 切项目）。
   *
   * 自动保存的订阅靠它把**载入**与**编辑**区分开。两者都会换掉 `doc` 与
   * `canvases`，光看引用变化分不出来；而把一次载入当成编辑的后果是：刚打开
   * 一个文档，1 秒后它就被原样重写一遍并带上新的 `updatedAt`——另一个标签页
   * 开着同一份时，这一下足以撞出 `stale_write`。
   * 载入路径自己会在同一次 set 里写 `dirty: false`，那正是「这不是一次编辑」
   * 的声明，订阅不该把它翻回来。
   */
  loadSeq: number
  /**
   * 「历史把对象放回原样」的代次：撤销、重做、取消手势各 +1（与那次 doc 变化同一次 set）。
   * 放回来的框是历史定的，渲染不得再按版面收放它（`TextView` 的贴字跟随）。
   */
  restoreSeq: number
  /**
   * 「外部派生元数据同步」的代次，每次 `applyDerivedUpdate()` +1。
   *
   * 与 `loadSeq` 是同一类东西——都是给自动保存的订阅回答「刚才那次 doc 变化
   * 是什么性质」。三种性质各有各的处置：
   *
   * | 性质 | dirty | saveState | 历史 | 落盘 |
   * | --- | --- | --- | --- | --- |
   * | 载入（loadSeq+1） | 由载入方声明 | 由载入方声明 | 清空 | 不排队 |
   * | 用户编辑 | 置位 | 推成 dirty | 进 | 排队 |
   * | 派生同步（derivedSeq+1） | 置位 | **不动** | 不进 | 排队 |
   *
   * 派生同步那一行的两个「不」是有代价地选出来的：`script` 是**存进文档的
   * 字段**，只改内存不落盘的话，用户下次打开这份文档，面板又回到不可编辑
   * ——所以必须排队落盘。但外部编辑器改了一个脚本不是用户在 Tavotto 里的
   * 编辑，把状态推成「未保存」会让关闭保护无端拦人，而那句拦人的话说的是
   * 一件用户没做过的事。写盘本身照常走状态机（`saving` / `save_error` 一个
   * 不吞）——那是"这次写成了没有"，用户必须看得见。
   */
  derivedSeq: number
  /** Already-persisted snapshot receipts merged from a save response; do not autosave them again. */
  snapshotSeq: number
  /** 上次写入本机自动保存的时间戳 */
  lastPersisted: number | null
  /**
   * 这份排版绑定的项目文件（ADR 0096，`lib/projectFile.ts`）：⌘S 写回的目标。
   * 与 `saveState` 是**两根轴**——`saveState` 说本机自动保存走到哪一步，这里的
   * `dirty` 说项目里那份文件是不是落后于工作副本。存的是这份排版的原始绑定，
   * 属于别的项目时由 `activeProjectFile()` 滤掉（不抹掉）。
   */
  projectFile: ProjectFileBinding | null
  /** 本机自动保存过的文档（含当前文档），按最近保存时间倒序 */
  recentDocs: RecentDoc[]
  past: HistoryEntry[]
  future: HistoryEntry[]
  /** 进行中的拖动事务：pointerdown 开启，pointerup 合并成一条历史 */
  txn: { label: UiMessage; patches: Patch[]; inverse: Patch[] } | null

  /**
   * 一次用户操作 = 一条历史记录。`opts.overrides === 'restored'`：这次写进去的 override
   * 是从存储原样读回来的，身份不按此刻重抄（`CommitOptions`）。
   *
   * `opts.undoAlso`：撤销这一条时，除了回到操作之前，**再**落下这几处改动（重做时先把它们撤掉、
   * 再重放操作）——两者都在这一条历史的补丁里，撤销 / 重做 / 再撤销都一致。用于「撤销之后
   * 的状态不等于操作之前」的写入：撤销一次样式修改，画布回到旧值并标成「已脱离样式」
   * （ADR 0081 §十二）。只用于独立的一条历史：事务开着时先收尾
   */
  commit: (label: UiMessage, recipe: Recipe, opts?: CommitOptions) => void
  /**
   * 写**指定画布**并记进那块画布自己的撤销栈（ADR 0216 §三：投稿核对一次改好几块画布）。
   * 激活画布 = `commit`；非激活画布改它的快照、把这一条压进 `canvasSessions[id].past`，
   * 切过去之后 ⌘Z 撤回的就是它。画布不存在 / 补丁为空 / 写入被挡时什么都不做，返回 false。
   */
  commitCanvas: (id: string, label: UiMessage, recipe: Recipe, opts?: CommitOptions) => boolean
  /** 不进历史的即时修改（仅在事务中使用） */
  beginTxn: (label: UiMessage) => void
  txnUpdate: (recipe: Recipe) => void
  endTxn: (opts?: { discard?: boolean }) => void

  undo: () => UiMessage | null
  redo: () => UiMessage | null
  canUndo: () => boolean
  canRedo: () => boolean

  /** 不进历史的写入：用于文字自适应高度这类由渲染反推的派生值 */
  silent: (recipe: Recipe, applied?: (before: FigureDocument, after: FigureDocument) => void) => void

  /**
   * 把一笔改动**补进 `entry` 那条历史**（撤销时两笔一起退）。只在 `entry` 仍是最后
   * 一条、且没有进行中的事务时成立，否则什么都不做、返回 false——用户在那之后又
   * 做了别的（或撤销了它），补进去就会让一次撤销退掉两件不相干的事。
   * 用处：松手后按权威渲染的实测补正一次落点（图例整体缩放钉对角）。
   * `canvasId`：那条历史在哪块画布上（配 `commitCanvas` 用）；不给 = 激活画布。
   */
  amendLast: (entry: HistoryEntry, recipe: Recipe, canvasId?: string) => boolean
  /**
   * 把撤销栈顶上的 `count` 条并成一条（标签换成 `label`）：撤销一次退掉这一整段。只在没有事务开着时做；不够两条什么都不做。
   * 用处：一次「编辑路径文字的路径」里拖了好几下锚点，整次编辑只记一步（ADR 0190）。
   */
  squashTop: (count: number, label: UiMessage) => boolean

  /* ---------------- 画布（Canvas）操作 ---------------- */
  /** 当前完整项目文档快照（激活画布从 doc 同步） */
  buildProject: () => ProjectDocument
  /** 切换激活画布：撤销栈随画布换入换出 */
  switchCanvas: (id: string) => void
  /** 新建空白画布（页面尺寸沿用当前画布）并切换过去；返回新画布 id */
  addCanvas: (name?: string) => string
  /** 重命名画布；激活画布走可撤销 commit，非激活直接写快照 */
  renameCanvas: (id: string, name: string) => void
  /** 复制画布（对象/成组/布局组的 id 全部换新）；返回新画布 id */
  duplicateCanvas: (id: string) => string | null
  /** 删除画布（最后一张不可删）；撤销由 `canvasSession` 的删除入口经 `restoreCanvas` 给 */
  deleteCanvas: (id: string) => boolean
  /**
   * 把被删的画布放回原位置（删除后的「撤销」）：同 id 已在、被占位 / 窗口持有挡写就不放；
   * 不进撤销历史（删除本身也不进）。`session` = 它删之前的撤销 / 重做栈。
   */
  restoreCanvas: (canvas: CanvasData, index: number, session?: CanvasSession) => boolean
  reorderCanvases: (from: number, to: number) => void
  renameProject: (name: string) => void
  /** 打开画布标签（不存在则加入）并切换过去 */
  openCanvasTab: (id: string) => void
  /** 关闭标签（画布保留）；关掉激活标签切到邻居；最后一个标签不可关 */
  closeCanvasTab: (id: string) => boolean
  reorderTabs: (from: number, to: number) => void

  /**
   * 整体替换文档的**唯一入口**（新建 / 载入布局文件 / 切回最近文档都经过它）。
   * 接受 schema 2（自动迁移为单画布项目）或 schema 3。
   * 换文档前先把当前文档冲刷成本机快照，供「最近文档」取回。
   * 快照失败要确认，删除最后一个对象也算编辑。无确认入口时，必须等这一份确实保存。
   * 返回 false = 用户取消或载荷无法识别，文档未切换。
   */
  switchDocument: (
    next: FigureDocument | ProjectDocument,
    nextId: string,
    confirmLoss?: () => Promise<boolean>,
    opts?: SwitchOptions,
  ) => Promise<boolean>
}

/**
 * 换文档的三种性质：
 *  - 普通（默认）：显式意图，**取代**还在路上的恢复（门置 ready，旧恢复回来没有提交权）；
 *  - `placeholder`：切项目时换上的占位空白——不写 currentDoc / 最近文档 / 归属 / 身份广播，
 *    不冲刷（旧文档的冲刷在设门之前已经做了）；门关着，它不是用户的文档；
 *  - `restoreToken`：恢复协调自己的安装（持当前代次令牌才成立，过期回 false）。
 * `reason` 只在「普通」取代一次未落定的恢复时用（默认 `explicit`）。
 */
export interface SwitchOptions {
  projectFileOpen?: ProjectFileBinding
  projectFileDirty?: boolean
  /** 时间线还原是对当前排版的编辑，不能借换文档清掉编辑权。 */
  editCurrent?: boolean
  placeholder?: boolean
  restoreToken?: RestoreToken
  reason?: Exclude<RestoreReason, 'initial'>
  /** 显式找回在取代恢复门、确定新文档归属前核实并纠正本机索引；拒绝时保留旧文档。 */
  beforeInstall?: () => Promise<boolean>
  /** 显式打开的只读探测。通过丢失确认并仍有提交权，才接收这份槽位的版本和恢复副本。 */
  autosaveOpen?: {
    probe: ProbeResult
    pj: string | null
    stillCurrent: () => boolean
    onSourceChanged?: () => void
    confirmOwner?: () => void
  }
  /** The project file already contains the document being installed. */
  fromProjectFile?: boolean
  /**
   * 新文档装进 store 的那一刻**同步**执行：清选区、退出图内编辑、重新取景这类界面收尾放这里，不要放在
   * `await switchDocument()` 之后——返回前还要等服务端的项目文件绑定，用户这段时间里已经能操作新排版，
   * 晚到的收尾会把他刚打开的图踢出编辑（#2934）。占位安装不执行。
   */
  onInstalled?: () => void
}

function pushHistory(state: DocumentState, entry: HistoryEntry): Partial<DocumentState> {
  const stacks = history.push(state.past, entry)
  // 匿名用量统计**唯一**的编辑埋点。挂在这里而不是散落在各个控件上：
  // 一次拖动 = 一条事务 = 一条历史 = **一个事件**，而不是 120 次 pointermove；
  // 而且 commit 与 endTxn 都汇到这一个函数，新增编辑动作自动被覆盖。
  // 发出去的只有「哪一类」和「几条补丁」——分类查的是开发者写死的标签 key
  // （闭表，落不到就是 other），补丁内容一个字节都不参与。
  captureTelemetry('figure_edit_completed', {
    edit_kind: classifyEditKind(entry.label?.key),
    patch_count: boundedCount(entry.patches.length),
  })
  // 本地活动信号（不是遥测）：教程要知道「一条真实的编辑事务落进了历史」。
  // 只带开发者写死的历史 key，不带补丁、不带对象。
  emitActivity({ kind: 'history.pushed', label: entry.label?.key ?? '' })
  return stacks
}

/* -------------------------------------------------------------------------- */
/*  诊断（ADR 0016）：历史平面的三个状态边界都从这里出事件                        */
/*                                                                            */
/*  挂在 store 里而不是各个调用点上，理由与上面那条埋点一致：commit / endTxn /   */
/*  undo / redo 是**唯一**能改历史的四个入口，挂在这里就不存在「新增了一个动作、 */
/*  忘了记诊断」。记的全是结构与计数——补丁的 value、历史标签的插值参数         */
/*  （里面是用户的文件名与属性值）一个字都不进去。                               */
/* -------------------------------------------------------------------------- */

/** 一次 commit 的诊断记录。`next` 是**应用补丁之后**的文档：override 的
 *  gid/prop 要在新文档里才查得到（新增一条时旧文档里那个下标还不存在）。 */
function noteCommit(
  label: UiMessage,
  before: DocumentState,
  next: FigureDocument,
  patches: Patch[],
  intoTxn: boolean,
): void {
  recordDiagnosticEvent({
    type: 'document.commit',
    label_key: label.key,
    patch_count: patches.length,
    past_count: before.past.length,
    future_count: before.future.length,
    txn_open: intoTxn,
    document_hash_before: documentDigest(before.doc),
    document_hash_after: documentDigest(next),
    patches: patchRefs(before.doc, next, patches),
  })
}

/** undo / redo 的收尾。`ok=false` 覆盖两种情况：栈空，以及补丁应用失败被丢弃 */
function noteUndoRedo(
  type: 'undo.complete' | 'redo.complete',
  ok: boolean,
  label: UiMessage | null,
  hashBefore: string,
  after: DocumentState,
): void {
  recordDiagnosticEvent({
    type,
    ok,
    label_key: label?.key ?? '',
    past_count: after.past.length,
    future_count: after.future.length,
    document_hash_before: hashBefore,
    document_hash_after: documentDigest(after.doc),
  })
}

const INITIAL = emptyProject()

/** 从**给定的**一份状态拼出项目正文（`buildProject` = 对当前状态调它）；订阅里要取「换下之前那一刻」时用 prevState 调 */
export function projectFromState(
  s: Pick<DocumentState, 'projectMeta' | 'canvases' | 'activeCanvasId' | 'doc'>,
): ProjectDocument {
  // 不认识的键（顶层 / project）先铺、已知字段后写：未知键压不过已知字段；`requires` 原样带回
  const project: ProjectDocument = {
    ...s.projectMeta.extras,
    schema: SCHEMA_PROJECT,
    project: { ...s.projectMeta.infoExtras, id: s.projectMeta.id, name: s.projectMeta.name },
    canvases: s.canvases.map((c) =>
      c.id === s.activeCanvasId ? docToCanvas(s.doc, c.id) : c,
    ),
    activeCanvasId: s.activeCanvasId,
    ...(s.projectMeta.textBoxCentering !== undefined ? { textBoxCentering: s.projectMeta.textBoxCentering } : {}),
    createdAt: s.projectMeta.createdAt,
    updatedAt: Date.now(),
  }
  // schema 按**拼好的正文内容**选：含 chart / chartSource 的文档才是 4。
  return containsChartState(project) ? { ...project, schema: SCHEMA_CURRENT } : project
}

export const useDocumentStore = create<DocumentState>((set, get) => ({
  doc: canvasToDoc(INITIAL.canvases[0]),
  documentId: newId('d'),
  projectMeta: {
    id: INITIAL.project.id,
    name: INITIAL.project.name,
    createdAt: INITIAL.createdAt,
    textBoxCentering: INITIAL.textBoxCentering,
  },
  canvases: INITIAL.canvases,
  activeCanvasId: INITIAL.activeCanvasId,
  canvasSessions: {},
  openTabs: [INITIAL.activeCanvasId],
  dirty: false,
  saveState: 'clean',
  saveIssue: null,
  docNotice: null,
  restoreGate: gate,
  windowHold: null,
  restoreIssue: null,
  restoreMetaIssue: null,
  projectReadOnlyDoc: null,
  projectConflict: null,
  projectWriteFailedDoc: null,
  projectFolderMissingFor: null,
  loadSeq: 0,
  restoreSeq: 0,
  derivedSeq: 0,
  snapshotSeq: 0,
  lastPersisted: null,
  projectFile: null,
  recentDocs: [],
  past: [],
  future: [],
  txn: null,

  commit: (label, recipe, opts) => {
    if (writesBlocked()) return
    if (opts?.undoAlso && get().txn) get().endTxn()
    const state = get()
    const [next, patches, inverse] = produceStamped(state.doc, recipe, opts, state.txn ? followGesture : null)
    if (!patches.length) return
    if (opts?.undoAlso) {
      // 撤销落在「操作之前 + undoAlso」上：inverse 之后接 extra；重做先 extraInverse 回到操作之前
      const [, extra, extraInverse] = produceWithPatches(state.doc, opts.undoAlso)
      const entry = { label, patches: [...extraInverse, ...patches], inverse: [...inverse, ...extra] }
      set({ doc: next, ...pushHistory(state, entry) })
      noteCommit(label, state, next, patches, false)
      return
    }
    if (state.txn) {
      // 事务进行中的结构性操作也并入当前事务
      set({ doc: next, txn: history.accumulate(state.txn, patches, inverse) })
      noteCommit(label, state, next, patches, true)
      return
    }
    const sizeBasis = sizeBasisOf(state.doc, next, patches)
    set({
      doc: next,
      ...pushHistory(state, {
        label, patches, inverse,
        ...(sizeBasis.length ? { sizeBasis } : {}),
        ...(opts?.pairedFigureSnapshots ? { pairedFigureSnapshots: true } : {}),
      }),
    })
    noteCommit(label, state, next, patches, false)
  },

  commitCanvas: (id, label, recipe, opts) => {
    if (writesBlocked()) return false
    const state = get()
    if (id === state.activeCanvasId) {
      const before = state.doc
      get().commit(label, recipe, opts)
      return get().doc !== before
    }
    const canvas = state.canvases.find((c) => c.id === id)
    if (!canvas) return false
    const base = canvasToDoc(canvas)
    const [next, patches, inverse] = produceStamped(base, recipe, opts)
    if (!patches.length) return false
    const session = state.canvasSessions[id] ?? { past: [], future: [] }
    let entry: HistoryEntry
    if (opts?.undoAlso) {
      // 与 commit 同一写法：撤销落在「操作之前 + undoAlso」上，重做先撤掉 extra 再重放
      const [, extra, extraInverse] = produceWithPatches(base, opts.undoAlso)
      entry = { label, patches: [...extraInverse, ...patches], inverse: [...inverse, ...extra] }
    } else {
      const sizeBasis = sizeBasisOf(base, next, patches)
      entry = { label, patches, inverse, ...(sizeBasis.length ? { sizeBasis } : {}) }
    }
    set({
      canvases: state.canvases.map((c) => (c.id === id ? docToCanvas(next, id) : c)),
      // 走 pushHistory：编辑埋点 / 活动信号与激活画布的 commit 一样（栈是那块画布的）
      canvasSessions: { ...state.canvasSessions, [id]: pushHistory({ ...state, past: session.past }, entry) as CanvasSession },
    })
    return true
  },

  amendLast: (entry, recipe, canvasId) => {
    if (writesBlocked(false)) return false
    const state = get()
    const away = canvasId !== undefined && canvasId !== state.activeCanvasId ? canvasId : null
    const canvas = away === null ? null : state.canvases.find((c) => c.id === away)
    if (away !== null && !canvas) return false
    const base = canvas ? canvasToDoc(canvas) : state.doc
    const session = away === null ? state : state.canvasSessions[away]
    // 事务只属于激活画布，不挡别的画布
    if ((away === null && state.txn) || !session || session.past.at(-1) !== entry) return false
    const [next, patches, inverse] = produceStamped(base, recipe)
    if (!patches.length) return true
    // 撤销按 inverse 的顺序打回：后补的那笔先退，再退原来那条
    // 补的这笔若也改了面板 w/h（重排的统一宽高会改到别的成员），它们的原生图幅基准要
    // 一并记进条目，否则撤销 / 重做时这些面板的缩放比没法按条目那一侧换算。
    // 同一面板两边都有：before 取条目原来的，after 与页面包围盒 after 取补的这笔
    const extra = sizeBasisOf(base, next, patches)
    let sizeBasis = entry.sizeBasis
    if (extra.length) {
      const list = [...(entry.sizeBasis ?? [])]
      for (const e of extra) {
        const i = list.findIndex((b) => b.id === e.id)
        if (i < 0) {
          list.push(e)
          continue
        }
        const b = list[i]
        list[i] = {
          id: b.id,
          before: b.before,
          after: e.after,
          box: { before: b.box.before, after: e.box.after },
          dims: { w: b.dims.w || e.dims.w, h: b.dims.h || e.dims.h },
        }
      }
      sizeBasis = list
    }
    const merged: HistoryEntry = {
      ...entry,
      patches: [...entry.patches, ...patches],
      inverse: [...inverse, ...entry.inverse],
      ...(sizeBasis ? { sizeBasis } : {}),
    }
    const past = [...session.past.slice(0, -1), merged]
    if (away !== null) {
      set({
        canvases: state.canvases.map((c) => (c.id === away ? docToCanvas(next, away) : c)),
        canvasSessions: { ...state.canvasSessions, [away]: { past, future: session.future } },
      })
      return true
    }
    set({ doc: next, past })
    noteCommit(entry.label, state, next, patches, false)
    return true
  },

  squashTop: (count, label) => {
    const state = get()
    if (state.txn || count < 2 || count > state.past.length) return false
    const top = state.past.slice(-count)
    const merged: HistoryEntry = {
      label,
      patches: top.flatMap((e) => e.patches),
      // 撤销按倒序退：后来的那条先退
      inverse: [...top].reverse().flatMap((e) => e.inverse),
      ...(top.some((e) => e.sizeBasis?.length) ? { sizeBasis: top.flatMap((e) => e.sizeBasis ?? []) } : {}),
      ...(top.some((e) => e.pairedFigureSnapshots) ? { pairedFigureSnapshots: true } : {}),
    }
    set({ past: [...state.past.slice(0, -count), merged] })
    return true
  },

  beginTxn: (label) => {
    if (writesBlocked()) return
    // 上一个事务还开着 = 手势与离散操作混在了一起。诊断要看得见这件事：
    // 它正是「撤销一次回退了两件事」那一类现象的成因
    const replaced = get().txn != null
    if (replaced) get().endTxn()
    txnAnchors.clear()
    followGesture = { start: get().doc.objects, own: new Set(), followed: new Set() }
    set({ txn: { label, patches: [], inverse: [] } })
    recordDiagnosticEvent({
      type: 'transaction.begin',
      label_key: label.key,
      replaced_open_txn: replaced,
    })
  },

  txnUpdate: (recipe) => {
    if (writesBlocked(false)) return
    const state = get()
    if (!state.txn) {
      // 没有进行中的事务 = 这次更新没人记账。以前这里会直接 set(doc)：
      // 拖动途中事务被外部 endTxn/undo 结束后（桌面菜单的 ⌘Z 加速键就能做到），
      // 后续 pointermove 全部变成**不进历史的静默位移**——用户撤销旧条目时
      // 只有部分对象回退、且那段位移永远撤不回来（真实用户撞见过：成组的
      // 文字回到原位、图片留在新位，历史里找不到任何痕迹）。
      // 丢掉一帧拖动画面是无害的；绕过历史改文档是数据损坏。
      return
    }
    const txn = state.txn
    // 性能探针（ADR 0075）：拖动中每个 pointermove 一次，是热路径上最可疑的一段
    perfSpan('doc.txn_update', () => {
      const [next, patches, inverse] = produceStamped(state.doc, recipe, undefined, followGesture)
      if (!patches.length) return
      set({ doc: next, txn: history.accumulate(txn, patches, inverse) })
    })
  },

  endTxn: (opts) => {
    const state = get()
    let txn = state.txn
    if (!txn) return
    // 收尾修正算在本地，与「事务结束」**同一次** set 落地：订阅者看到的是一次
    // 「事务已关、文档变了」的更新（事务之后的变化）。若先在事务还开着时 set 文档、
    // 再单独 set `txn: null`，只在事务外看文档的订阅者（布局组自动重排）会在前一次
    // 因事务开着跳过、后一次因文档引用没变跳过，这次尺寸变化就永远漏掉
    let doc = state.doc
    if (!opts?.discard && txn.patches.length && txnFinalizers.size) {
      for (const fn of txnFinalizers) {
        const [next, patches, inverse] = produceWithPatches(doc, fn)
        if (!patches.length) continue
        txn = history.accumulate(txn, patches, inverse)
        doc = next
      }
    }
    txnAnchors.clear()
    followGesture = null
    if (opts?.discard || !txn.patches.length) {
      // 丢弃：把反向补丁打回去，恢复到事务开始前
      const rolledBack = history.rollback(doc, txn)
      const [clean] = produceWithPatches(rolledBack, (d) => clearChangedDocumentSources(d, doc))
      set({ doc: clean, txn: null, ...(txn.patches.length ? { restoreSeq: state.restoreSeq + 1 } : {}) })
      recordDiagnosticEvent({
        type: 'transaction.cancel',
        label_key: txn.label.key,
        patch_count: txn.patches.length,
      })
      return
    }
    const [patches, inverse] = history.compress(txn.patches, txn.inverse)
    // 原生图幅基准的两侧：before = 事务开始前，after = **收尾修正跑完之后**的文档——
    // 条目记下的就是它真正打回的那个状态（包围盒值、原生图幅、维度集合同一时刻）。
    // 注：在收尾之前取 after 目前是等价的（收尾修正本身就是一次保持比例的换基，
    // 条目又连图幅一起打回，同步器随后补齐），变异反证里它不红；按「同一时刻」取
    // 是为了不依赖这个巧合。事务开始前的文档只在这里现算一次（松手时一次，
    // 不在 pointermove 的热路径上）
    const before = history.rollback(doc, { label: txn.label, patches, inverse })
    const sizeBasis = sizeBasisOf(before, doc, patches)
    // 基准与收尾修正、事务结束、压入历史同一次 set 落地
    set({
      doc,
      txn: null,
      ...pushHistory(state, {
        label: txn.label,
        patches,
        inverse,
        ...(sizeBasis.length ? { sizeBasis } : {}),
      }),
    })
    recordDiagnosticEvent({
      type: 'transaction.end',
      label_key: txn.label.key,
      patch_count: patches.length,
      past_count: get().past.length,
      document_hash_after: documentDigest(get().doc),
    })
  },

  undo: () => {
    if (writesBlocked()) return null
    const state = get()
    recordDiagnosticEvent({
      type: 'undo.request',
      past_count: state.past.length,
      future_count: state.future.length,
      txn_open: state.txn != null,
    })
    if (state.txn) state.endTxn()
    const before = documentDigest(get().doc)
    // 补丁按路径应用：万一与当前文档对不上（历史损坏），扔掉这一条并保持
    // 文档不动，绝不能让栈和文档进入半应用的错位状态（算法在 lib/history）
    const step = history.undoStep(get().doc, get().past, get().future)
    if (!step.ok && step.entry) console.error('撤销补丁应用失败，该条历史已丢弃')
    // 栈空时什么都不写：空撤销不该换掉 past / future 的引用去惊动订阅者
    // 打回来的 w/h 按条目之前的原生图幅量；图幅在历史之外变过的话换算到此刻的图幅
    const candidate = step.ok ? rebaseToCurrentNative(step.doc, step.entry?.sizeBasis, 'before') : step.doc
    const [doc] = produceWithPatches(candidate, (d) =>
      clearChangedDocumentSources(d, get().doc, step.ok && step.entry?.pairedFigureSnapshots))
    if (step.ok || step.entry) set({ doc, past: step.past, future: step.future, restoreSeq: get().restoreSeq + 1 })
    noteUndoRedo('undo.complete', step.ok, step.entry?.label ?? null, before, get())
    return step.ok && step.entry ? step.entry.label : null
  },

  redo: () => {
    if (writesBlocked()) return null
    const state = get()
    recordDiagnosticEvent({
      type: 'redo.request',
      past_count: state.past.length,
      future_count: state.future.length,
      txn_open: state.txn != null,
    })
    const before = documentDigest(state.doc)
    const step = history.redoStep(state.doc, state.past, state.future)
    if (!step.ok && step.entry) console.error('重做补丁应用失败，该条历史已丢弃')
    const candidate = step.ok ? rebaseToCurrentNative(step.doc, step.entry?.sizeBasis, 'after') : step.doc
    const [doc] = produceWithPatches(candidate, (d) =>
      clearChangedDocumentSources(d, state.doc, step.ok && step.entry?.pairedFigureSnapshots))
    if (step.ok || step.entry) set({ doc, past: step.past, future: step.future, restoreSeq: get().restoreSeq + 1 })
    noteUndoRedo('redo.complete', step.ok, step.entry?.label ?? null, before, get())
    return step.ok && step.entry ? step.entry.label : null
  },

  canUndo: () => get().past.length > 0,
  canRedo: () => get().future.length > 0,

  silent: (recipe, applied) => {
    if (writesBlocked(false)) return
    const base = get().doc
    const [next, patches] = produceWithPatches(base, recipe)
    const centering = currentCentering()
    const [clean] = produceWithPatches(next, (d) => {
      syncProjectCentering(d, centering, bakedFactsOf)
      clearChangedDocumentSources(d, base)
    })
    if (patches.length) set(carryReview(get(), { doc: clean }))
    // 给请求回执的调用方这一笔实际产生的两个版本。订阅者若又有写入，
    // 新的 get().doc 不属于这一笔。空操作不发回执。
    if (applied && patches.length) applied(base, clean)
  },

  /* ---------------- 画布（Canvas）操作 ---------------- */

  buildProject: () => projectFromState(get()),

  switchCanvas: (id) => {
    if (writesBlocked()) return
    const s0 = get()
    if (id === s0.activeCanvasId || !s0.canvases.some((c) => c.id === id)) return
    if (s0.txn) s0.endTxn()
    const s = get()
    const target = s.canvases.find((c) => c.id === id)!
    set({
      canvases: s.canvases.map((c) =>
        c.id === s.activeCanvasId ? docToCanvas(s.doc, c.id) : c,
      ),
      canvasSessions: {
        ...s.canvasSessions,
        [s.activeCanvasId]: { past: s.past, future: s.future },
      },
      doc: canvasToDoc(target),
      activeCanvasId: id,
      openTabs: s.openTabs.includes(id) ? s.openTabs : [...s.openTabs, id],
      past: s.canvasSessions[id]?.past ?? [],
      future: s.canvasSessions[id]?.future ?? [],
      txn: null,
    })
    persistTabs()
  },

  openCanvasTab: (id) => {
    if (writesBlocked()) return
    const s = get()
    if (!s.canvases.some((c) => c.id === id)) return
    if (!s.openTabs.includes(id)) {
      set({ openTabs: [...s.openTabs, id] })
    }
    get().switchCanvas(id)
    persistTabs()
  },

  closeCanvasTab: (id) => {
    if (writesBlocked()) return false
    const s = get()
    const idx = s.openTabs.indexOf(id)
    if (idx < 0 || s.openTabs.length <= 1) return false
    if (id === s.activeCanvasId) {
      const neighbor = s.openTabs[idx + 1] ?? s.openTabs[idx - 1]
      get().switchCanvas(neighbor)
    }
    set((st) => ({ openTabs: st.openTabs.filter((t) => t !== id) }))
    persistTabs()
    return true
  },

  reorderTabs: (from, to) => {
    if (writesBlocked()) return
    const s = get()
    if (from === to || from < 0 || from >= s.openTabs.length) return
    const openTabs = [...s.openTabs]
    const [moved] = openTabs.splice(from, 1)
    openTabs.splice(Math.max(0, Math.min(to, openTabs.length)), 0, moved)
    set({ openTabs })
    persistTabs()
  },

  addCanvas: (name) => {
    // 占位文档不许加画布；回当前激活画布 id，调用方（切换 / 取景）落在原地，不会拿到一个不存在的 id
    if (writesBlocked()) return get().activeCanvasId
    const s = get()
    const id = newId('c')
    const canvas: CanvasData = {
      id,
      name: name?.trim() || nextCanvasName(s.canvases),
      page: { ...s.doc.page },
      objects: [],
      guides: [],
    }
    set({ canvases: [...s.canvases, canvas] })
    get().switchCanvas(id)
    captureTelemetry('canvas_created', { creation_kind: 'blank' })
    return id
  },

  renameCanvas: (id, name) => {
    if (writesBlocked()) return
    const clean = name.trim()
    if (!clean) return
    const s = get()
    if (id === s.activeCanvasId) {
      get().commit(msg('history.renameCanvas', undefined, 'workspace'), (d) => {
        d.name = clean
      })
      return
    }
    set({
      canvases: s.canvases.map((c) => (c.id === id ? { ...c, name: clean } : c)),
    })
  },

  duplicateCanvas: (id) => {
    if (writesBlocked()) return null
    const s = get()
    const src = s.canvases.find((c) => c.id === id)
    if (!src) return null
    const synced = id === s.activeCanvasId ? docToCanvas(s.doc, id) : src
    const nid = newId('c')
    // 对象 / 成组 / 布局组的 id 全部换新：id 在项目内必须唯一
    const idMap = new Map<string, string>()
    const groupMap = new Map<string, string>()
    const objects = synced.objects.map((o) => {
      const copy = structuredClone(o)
      copy.id = newId(o.type[0])
      idMap.set(o.id, copy.id)
      remapGroupPath(copy, (g) => {
        if (!groupMap.has(g)) groupMap.set(g, newId('g'))
        return groupMap.get(g)!
      })
      return copy
    })
    remapLineIds(objects, idMap)
    remapAnchors(objects, idMap, groupMap)
    const layoutGroups = synced.layoutGroups
      ?.filter((g) => groupMap.has(g.id))
      .map((g) => ({
        ...structuredClone(g),
        id: groupMap.get(g.id)!,
        order: g.order.map((x) => idMap.get(x)).filter((x): x is string => !!x),
      }))
    const copy: CanvasData = {
      // 不认识的键跟着复制（深拷贝：两张画布不共享引用）；已知字段后写、压得过它
      ...structuredClone(unknownCanvasKeys(synced)),
      id: nid,
      name: t('history.duplicateCanvasSuffix', { ns: 'workspace', name: synced.name }),
      page: { ...synced.page },
      objects,
      guides: structuredClone(synced.guides),
      ...(layoutGroups?.length ? { layoutGroups } : {}),
      ...(synced.pageView ? { pageView: true as const } : {}),
      // 插件配色的登记跟着图走（面板 id 换新，这里一起换）
      ...(synced.paletteOwned?.length
        ? {
            paletteOwned: synced.paletteOwned.flatMap((o) =>
              idMap.has(o.panel) ? [{ ...o, panel: idMap.get(o.panel)! }] : [],
            ),
          }
        : {}),
    }
    const idx = s.canvases.findIndex((c) => c.id === id)
    const canvases = [...s.canvases]
    canvases.splice(idx + 1, 0, copy)
    set({ canvases })
    captureTelemetry('canvas_created', { creation_kind: 'duplicate' })
    return nid
  },

  deleteCanvas: (id) => {
    if (writesBlocked()) return false
    const s = get()
    if (s.canvases.length <= 1 || !s.canvases.some((c) => c.id === id)) return false
    if (id === s.activeCanvasId) {
      const idx = s.canvases.findIndex((c) => c.id === id)
      const neighbor = s.canvases[idx + 1] ?? s.canvases[idx - 1]
      get().switchCanvas(neighbor.id)
    }
    const st = get()
    const sessions = { ...st.canvasSessions }
    delete sessions[id]
    set({
      canvases: st.canvases.filter((c) => c.id !== id),
      canvasSessions: sessions,
      openTabs: st.openTabs.filter((t) => t !== id),
    })
    persistTabs()
    return true
  },

  restoreCanvas: (canvas, index, session) => {
    if (writesBlocked()) return false
    const s = get()
    if (s.canvases.some((c) => c.id === canvas.id)) return false
    const canvases = [...s.canvases]
    canvases.splice(Math.max(0, Math.min(index, canvases.length)), 0, canvas)
    set({
      canvases,
      canvasSessions: session ? { ...s.canvasSessions, [canvas.id]: session } : s.canvasSessions,
    })
    return true
  },

  reorderCanvases: (from, to) => {
    if (writesBlocked()) return
    const s = get()
    if (from === to || from < 0 || from >= s.canvases.length) return
    const canvases = [...s.canvases]
    const [moved] = canvases.splice(from, 1)
    canvases.splice(Math.max(0, Math.min(to, canvases.length)), 0, moved)
    set({ canvases })
  },

  renameProject: (name) => {
    if (writesBlocked()) return
    const clean = name.trim()
    if (!clean) return
    const changed = clean !== get().projectMeta.name
    set((s) => ({ projectMeta: { ...s.projectMeta, name: clean } }))
    // 排版名写在项目文件里：改名之后项目里那份就旧了
    if (changed) markProjectFileDirty()
    // 改名是用户的编辑：显式打开的别的项目的排版，改了名就归到这个项目（#773 Codex 复核 P2）
    if (changed) claimDocumentOnEdit()
    // 项目名不进撤销历史，但要立即落快照（最近文档列表显示它）
    flushAutosave()
  },

  switchDocument: async (next, nextId, confirmLoss, opts) => {
    const { loadSeq } = get()
    const opening = opts?.autosaveOpen
    if (opening && (opening.probe.id !== nextId || opening.probe.doc !== next || !opening.stillCurrent())) return false
    const editBlocked = () => opts?.editCurrent && (writesBlocked() || get().documentId !== nextId || get().loadSeq !== loadSeq)
    if (editBlocked()) return false
    const placeholder = opts?.placeholder === true
    const token = opts?.restoreToken
    const { current: leaving, diskOnly, verifyBackup } = placeholder
      ? { current: captureOutgoingContent(), diskOnly: null, verifyBackup: null }
      : flushForReplacement()
    if (!placeholder) {
      if (diskOnly && (!leaving() || !(await (confirmLoss ?? diskOnly)()) || !leaving())) return false
      // Reopening the same named file must finish its outgoing write before confirming
      // the read revision. Other installations supersede old captures without waiting.
      if (nextId === get().documentId && opts?.projectFileOpen) {
        await disk.whenIdle()
        if (!leaving()) return false
      }
    }
    const pd = migrateToProject(next)
    if (!pd) return false
    if (token) {
      // 恢复协调自己的安装：令牌过期（被显式意图 / 新一轮恢复取代）就不装——旧恢复回来没有提交权。
      // 确认框（上面）是 await：它期间门可能已经换代，所以提交权在这里、同步地判
      if (!isRestoreTokenCurrent(token)) return false
    } else if (!placeholder) {
      if (opts?.beforeInstall && !(await opts.beforeInstall())) return false
    }
    if (!leaving() || editBlocked() || (opening && !opening.stillCurrent())) return false
    // 先核对离开的那份。接收同文档的打开可能会消费兜底键，不能把检查挪到接收之后。
    if (verifyBackup && !verifyBackup()) return false
    // 先冲刷旧文档，再同步接收新基线和恢复副本。只有被接受的打开才能取代未落定的恢复。
    const notice = opening ? acceptProbe(opening.probe, opening.pj, token, opening.confirmOwner) : null
    if (notice === undefined) {
      if (opening?.stillCurrent()) opening.onSourceChanged?.()
      return false
    }
    if (!token && !placeholder) supersedeRestore(nextId, opts?.reason ?? 'explicit')
    if (!leaving() || editBlocked()) return false
    // 换文档 = 挂起结束（上面那次 flush 已经按挂起跳过了，旧文档的编辑随它一起放弃）
    const leavingBinding = currentBindingSession()
    if (leavingBinding) {
      void bindingCoordinator.cancel(leavingBinding)
      unconfirmedOpens.delete(leavingBinding)
    }
    autosaveSuspendedFor = null
    // 编辑权属于「那份排版」：换到哪份都清（只读状态不跟着带过去）
    windowHold = null
    holdDigest = null
    holdSuspended = false
    // 归属在**换进来那一刻**定，不在落盘那一刻现问（见 `docProject`）。
    // 必须排在上面那次 flush 之后：那一次写的是**旧**文档，它属于旧项目。
    // 占位文档没有归属：转正（`settleRestore`）或被真文档取代时才定
    if (!placeholder) adoptDocumentOwner(nextId)
    const bindingOwner = projectOfDoc().id ?? currentProjectId()
    if (!placeholder && bindingOwner) bindingCoordinator.install({ projectId: bindingOwner, documentId: nextId }, get().loadSeq + 1)
    const active = pd.canvases.find((c) => c.id === pd.activeCanvasId) ?? pd.canvases[0]
    if (token) installingUnderToken = true
    try {
      beginDocumentLoad(pd, get().loadSeq + 1)
      set({
        doc: canvasToDoc(active),
        documentId: nextId,
        projectMeta: projectMetaOf(pd),
        canvases: pd.canvases,
        activeCanvasId: active.id,
        canvasSessions: {},
        openTabs: restoreTabs(nextId, pd.canvases, active.id),
        dirty: false,
        // 换了文档，上一份的待裁决事项跟着走：冲突是**那一份**的冲突，
        // 挂在新文档头上会让用户对着一份根本没冲突的文档点「重新加载」。
        saveState: 'clean',
        saveIssue: null,
        docNotice: notice,
        restoreMetaIssue: null,
        windowHold: null,
        loadSeq: get().loadSeq + 1,
        lastPersisted: null,
        projectFile: opts?.projectFileOpen ?? readProjectFile(nextId),
        past: [],
        future: [],
        txn: null,
      })
      if (placeholder) return true
      writeCurrentId(nextId)
      // 广播「我端着这份了」：别的标签页也开着同一个 documentId 时会回音报警
      announceDocOpen(nextId)
      // Token installation is synchronous; network reads must not keep this global gate open.
      installingUnderToken = false
      const installedSeq = get().loadSeq
      opts?.onInstalled?.()
      if (opts?.projectFileOpen) await bindOpenedProjectFile(opts.projectFileOpen)
      else await hydrateProjectFile().catch(() => {
        if (get().loadSeq === installedSeq) set({ restoreMetaIssue: { docId: nextId, pj: bindingOwner } })
      })
      if (get().loadSeq !== installedSeq) return false
      const installedBinding = currentBindingSession()
      if (installedBinding && bindingCoordinator.hasPending(installedBinding)) {
        set({ restoreMetaIssue: { docId: nextId, pj: bindingOwner } })
      }
      if (opts?.projectFileDirty) markProjectFileDirty()
      // 绑定期间完成的测量已包含在这次快照里，不再补发相同内容的一次防抖保存。
      cancelPendingAutosave()
      flushAutosave(false, !opts?.fromProjectFile)
    } finally {
      installingUnderToken = false
    }
    return true
  },
}))

let canvasSeq = 0

/** 默认画布名：`defaultCanvasName(N)`（与空文档的第一张同一个格式），取最小的未占用 N */
function nextCanvasName(canvases: CanvasData[]): string {
  const used = new Set(canvases.map((c) => c.name))
  for (let n = 1; ; n++) {
    const name = defaultCanvasName(n)
    if (!used.has(name)) return name
    if (n > canvases.length + 1000) return defaultCanvasName(++canvasSeq)
  }
}

/* --------------------------- 本机自动保存 --------------------------------- */

/**
 * 自动保存按文档隔离：一个文档一个槽位 `tavotto.autosave.<documentId>`，
 * 另有一份轻量索引 `tavotto.docIndex` 供「最近文档」列表使用（列菜单时不必反序列化
 * 每个完整文档）。`tavotto.currentDoc` 记住刷新后该恢复哪一个。
 *
 * 注意：本机自动保存与「布局文件」是两件事——前者是浏览器里的工作副本，
 * 后者是写到服务器 layouts 的命名文件。保存布局文件不会改变文档身份。
 */
const INDEX_KEY = DOC_INDEX_KEY
const CURRENT_KEY = 'tavotto.currentDoc'
const MAX_SLOTS = 12
const DEBOUNCE_MS = 1000

export type FlushResult = 'saved' | 'empty' | 'error' | 'skipped'

/** 本机兜底失败时只认这一次快照的写盘回执。被合并或失败的快照随队列一起释放。 */
const diskOnlyWrites = new WeakMap<ProjectDocument, () => boolean>()

// Only a save receipt can attach already-persisted sources to the exact
// references it replaces. Two receipts may arrive in a row. Keep a token,
// never a chain of documents or a property in the undo/export data.
const savedInputs = new WeakMap<object, symbol>()

function applySavedSources(state: DocumentState, doc: FigureDocument, canvases: CanvasData[]) {
  const carry = (before: object, after: object) => {
    if (before === after) return
    const token = savedInputs.get(before) ?? Symbol()
    savedInputs.set(before, token)
    savedInputs.set(after, token)
  }
  carry(state.doc, doc)
  carry(state.canvases, canvases)
  useDocumentStore.setState(carryReview(state, { doc, canvases, snapshotSeq: state.snapshotSeq + 1 }))
}

// Compare both sides at decision time. A captured reference may not have
// received its first snapshot yet. All other changes keep strict identity.
function matchesSavedInputs(start: ReturnType<typeof persistedIdentity>, now: DocumentState) {
  const input = (part: unknown) => part && typeof part === 'object' ? savedInputs.get(part) ?? part : part
  return persistedIdentity(now).every((part, i) => input(part) === input(start[i]))
}

/** 与自动保存判断回执时比较同一组字段，包含非激活画布及项目元信息。 */
export function samePersistedContent(start: DocumentState, now: DocumentState): boolean {
  return matchesSavedInputs(persistedIdentity(start), now)
}

function captureOutgoingContent(state = useDocumentStore.getState()) {
  const project = captureProjectEpoch()
  const identity = persistedIdentity(state)
  return () => project.still() && matchesSavedInputs(identity, useDocumentStore.getState())
}

/**
 * **这份文档**属于哪个项目（审计 T04）——在它被换进来那一刻定下，不是落盘
 * 那一刻现问 `currentProjectId()`。
 *
 * 切项目的顺序是「先认领新项目 → 再换空白文档」，而换文档第一句就是把旧文档
 * 冲刷落盘。落盘那一刻现问的话，旧项目最后一份文档会被记成新项目的
 * （与 `lib/session.ts` 里那两个 `*For` 变体同一条纪律：一次写入属于**排队
 * 那一刻**的那个项目）。
 *
 * 名字记的是当时那个名字，项目后来改名不追认。
 */
let docProject: { id: string | null; name: string | null } | null = null

/**
 * `null` = 这份文档还没被 `switchDocument` 换进来过（应用刚起、还停在初始的
 * 空白文档上）。那一档回落到「现在开着哪个项目」——此刻还没发生过任何项目
 * 切换，所以现问是对的。
 *
 * **不在模块初始化时求值**：`currentProjectId()` 在 import 阶段就被调用的话，
 * 谁 mock 了 `@/lib/session` 谁就会撞上自己的 TDZ（模块图里 documentStore 先
 * 于测试文件的 `let` 求值）。实测过：`useServerEvents.test.ts` 会以
 * 「Cannot access 'project' before initialization」整文件失败。
 */
const projectOfDoc = () => docProject ?? { id: currentProjectId(), name: currentProjectLabel() }

/**
 * 从「最近文档」显式打开的**别的项目**的排版：打开时归属**不变**，用户在这个项目里真改了一笔
 * 才转到这里（#715 验收 P1 / #773 Codex P2）。`null` = 没有待转的归属。
 *
 * 打开那一下 `switchDocument` 会立刻冲刷一次（为了进「最近文档」）；那次冲刷若按当前项目记
 * 归属，只是看一眼就把排版从原项目拿走了——原项目的「上次开着的」随之被后端判成别人的、
 * 这个项目又没记它，两边都恢复不出来。转去的项目是**打开时**所在的那个，不是改的那一刻
 * 现问：切项目的窗口里（先认领新项目、再冲刷旧文档）改的一笔不该把它送进下一个项目。
 */
let pendingClaim: { id: string | null; name: string | null } | null = null

/** 换进一份排版时定它的归属：确知属于别的项目就保留那个项目，等真改了才转（见 `pendingClaim`） */
function adoptDocumentOwner(docId: string): void {
  const here = { id: currentProjectId(), name: currentProjectLabel() }
  const entry = isForeignDocument(docId, here.id) ? readIndex().find((e) => e.id === docId) : undefined
  docProject = entry?.projectId ? { id: entry.projectId, name: entry.projectName ?? null } : here
  pendingClaim = entry?.projectId ? here : null
}

/** 还没换进来的排版（读盘那一刻）该记在哪个项目名下：确知属于别的项目就是那个项目，否则是当前项目 */
function ownerProjectForWrite(docId: string): string | null {
  const owner = recordedProjectOf(docId)
  return typeof owner === 'string' ? owner : currentProjectId()
}

/** 用户真改了一笔：显式打开的别的项目的排版，从这一刻起属于打开它的那个项目 */
export function claimDocumentOnEdit(): void {
  const claim = pendingClaim
  if (!claim) return
  docProject = claim
  pendingClaim = null
  // 本机索引当场改记（不等下一次冲刷）：「记上次开着哪份」的判据读的就是它。只改了一笔就离开的话
  // 后面不会再有变化去触发记录（#773 Codex 复核 P2）
  const id = useDocumentStore.getState().documentId
  const index = readIndex()
  if (claim.id && index.some((e) => e.id === id)) {
    const owner = claim.id
    const kept = writeIndex(
      index.map((e): RecentDoc => {
        if (e.id !== id) return e
        const { projectName: _previous, ...rest } = e
        return { ...rest, projectId: owner, ...(claim.name ? { projectName: claim.name } : {}) }
      }),
    )
    useDocumentStore.setState({ recentDocs: kept })
  }
  claimListener?.()
}

/** 归属刚转到当前项目时要做的事（`projectStore` 登记：把它记成这个项目「上次开着的」） */
let claimListener: (() => void) | null = null

export function onDocumentClaimed(fn: (() => void) | null): void {
  claimListener = fn
}

/**
 * 切项目**认领新项目之前**调：把内存里这份排版的归属钉在此刻的项目上。
 *
 * 应用刚起、从没换过文档时归属是 `null`（= 现问 `currentProjectId()`）；切项目先认领新项目、
 * 再冲刷旧文档，那次冲刷现问的话会把旧项目的排版按新项目写进后端的槽位归属——#715 验收 P1
 * 之后后端按归属拒认别的项目的排版，回到旧项目时它上次开着的那份就被判成别人的了。
 */
export function pinDocumentOwner(): void {
  docProject ??= { id: currentProjectId(), name: currentProjectLabel() }
}

const TABS_PREFIX = 'tavotto.tabs.'

/** 打开标签的本机持久化：{ open: canvasId[], active }，按 documentId 一档 */
function persistTabs(): void {
  const s = useDocumentStore.getState()
  try {
    localStorage.setItem(
      TABS_PREFIX + s.documentId,
      JSON.stringify({ open: s.openTabs, active: s.activeCanvasId }),
    )
  } catch {
    /* 存不下只影响「恢复上次打开的标签」 */
  }
}

/** 恢复打开标签：过滤掉已不存在的画布；空则回退激活画布 */
function restoreTabs(
  documentId: string,
  canvases: CanvasData[],
  activeId: string,
): string[] {
  try {
    const raw = localStorage.getItem(TABS_PREFIX + documentId)
    if (raw) {
      const parsed = JSON.parse(raw) as { open?: string[] }
      const ids = new Set(canvases.map((c) => c.id))
      const open = (parsed.open ?? []).filter((t) => ids.has(t))
      if (open.length) return open.includes(activeId) ? open : [...open, activeId]
    }
  } catch {
    /* 损坏当作没有 */
  }
  return [activeId]
}

const hasContent = (pd: ProjectDocument) =>
  pd.canvases.some((c) => c.objects.length > 0 || c.guides.length > 0) ||
  pd.canvases.length > 1

const countObjects = (pd: ProjectDocument) =>
  pd.canvases.reduce((n, c) => n + c.objects.length, 0)

function readCurrentId(): string | null {
  try {
    return localStorage.getItem(CURRENT_KEY)
  } catch {
    return null
  }
}

function writeCurrentId(id: string): void {
  try {
    localStorage.setItem(CURRENT_KEY, id)
  } catch {
    /* 存储不可用时只影响「刷新后恢复」，不影响正常编辑 */
  }
}

function readIndex(): RecentDoc[] {
  try {
    const raw = localStorage.getItem(INDEX_KEY)
    const arr = raw ? JSON.parse(raw) : null
    if (!Array.isArray(arr)) return []
    return arr.filter(
      (e): e is RecentDoc =>
        !!e && typeof e.id === 'string' && typeof e.savedAt === 'number',
    )
  } catch {
    return []
  }
}

/** 限制普通历史条数。未收到匹配回执的本机稿和未决恢复稿仍要能从菜单找到。 */
function writeIndex(next: RecentDoc[]): RecentDoc[] {
  const kept = next.filter((entry, i) => i < MAX_SLOTS || hasLocalBody(entry.id))
  try {
    // 索引没有写入凭据。另一标签页可能刚存好唯一副本，甚至还没来得及登记条目。
    // 清理交给相同内容的成功回执、读回核对以及用户明确的处置。
    localStorage.setItem(INDEX_KEY, JSON.stringify(kept))
  } catch {
    /* 索引写不进去时列表会退化，但不影响已存的槽位 */
  }
  return kept
}

/* -------------------------------------------------------------------------- */
/*  保存状态机（R-06）                                                          */
/*                                                                            */
/*  改造前，"保存"这件事在本仓库是没有状态的：只有一个 `dirty` 布尔和一个       */
/*  `window` 事件。写盘失败 → 派一个 CustomEvent → App.tsx 弹一句 4.5 秒后      */
/*  自动消失的状态条 → 刷新即丢。用户回到界面时看到的是"已自动保存 14:03"，      */
/*  而磁盘上那份还停在 13:58。                                                 */
/*                                                                            */
/*  所以状态必须是**文档的一个字段**，而不是一次通知。下面这八个状态是           */
/*  唯一的真相，TopBar / 横幅 / 关闭保护全都从它读。                            */
/* -------------------------------------------------------------------------- */

export type { SaveIssue, SaveState } from '@/lib/autosave/diskWriter'
export { hasUnsavedWork } from '@/lib/autosave/diskWriter'

/**
 * 与保存进度**正交**的一件待裁决的事，同一时刻至多一件。
 *
 * - `recovery`：本机还留着一份没人裁决的副本（上次写盘没成）。当前文档照常
 *   编辑照常保存，这份副本在旁边等着。
 * - `schema_too_new`：那份文档来自更新的 Tavotto，**根本没有打开**。所以它
 *   不是「当前文档只读」——当前文档是一份崭新的空白文档，能存能改；读不了的
 *   是磁盘上的**另一份**，而它一个字节都没被动过。
 */
export type DocNotice =
  | { kind: 'recovery'; docId: string; summary: RecoverySummary }
  | { kind: 'schema_too_new'; docId: string; schema: number }

/** 待恢复的本机副本长什么样：够用户判断「这份值不值得要」，不多不少 */
export interface RecoverySummary {
  savedAt: number
  objects: number
  canvases: number
  name: string
}

/** `saved` 反馈停留多久后回到 `clean` */
const SAVED_FEEDBACK_MS = 1600
let savedTimer: number | undefined

/**
 * 保存状态的**唯一**写入口。散在各处 `setState({ saveState })` 的话，
 * `saved → clean` 的定时器就会有好几个，互相把对方的状态拽回去。
 */
function setSaveState(next: SaveState, issue: SaveIssue | null = null): void {
  window.clearTimeout(savedTimer)
  useDocumentStore.setState({ saveState: next, saveIssue: issue })
  if (next !== 'saved') return
  savedTimer = window.setTimeout(() => {
    // 反馈期内又开始编辑或又存了一次，状态已经不是 saved 了：别拽回 clean
    if (useDocumentStore.getState().saveState === 'saved') {
      useDocumentStore.setState({ saveState: 'clean' })
    }
  }, SAVED_FEEDBACK_MS)
}

/** 待裁决事项的唯一写入口（与 `setSaveState` 分开，两根轴互不覆盖） */
function setDocNotice(notice: DocNotice | null): void {
  useDocumentStore.setState({ docNotice: notice })
}

/* 磁盘为主、localStorage 为崩溃兜底：
 * flush 时同步写一份本机副本（快、抗崩溃），随即异步 PUT 到后端原子落盘，
 * 成功后删掉本机副本——稳态下 localStorage 不保存文档主体。
 *
 * 排队 / 串行 PUT / 两个基线 / 写前确认 / 冲突判定都在 `lib/autosave/diskWriter`
 * 里（它不认识 store），这里只把 store 的读写包成回调递进去。 */

/** 迟到的写入结果不该去改**别的文档**的状态（切文档、恢复都会换 id） */
function isCurrentDoc(id: string, loadSeq?: number): boolean {
  const state = useDocumentStore.getState()
  return state.documentId === id && (loadSeq === undefined || state.loadSeq === loadSeq)
}

/**
 * 写盘成功后：期间又编辑过就还是 dirty，没编辑过才是"存好了"。
 *
 * 两半，**判据不同**：
 *  - 元数据那一半（`onDocumentPersisted`：补记 last 等）属于**这份保存自己**，不看现在开着哪份——
 *    A 的排队保存晚于 B 的打开才完成，A 的槽位照样该被登记；`pj` 是排队那一刻的，不现问；
 *  - UI 那一半（`lastPersisted` / 保存状态 / `restoreMetaIssue`）只在这份仍是当前文档时才动。
 */
function afterWriteOk(
  id: string,
  savedAt: number,
  meta?: WrittenInfo,
): void {
  if (meta?.bindingWrite) acceptBindingReceipt(meta.bindingWrite, meta.projectFile)
  // 打开时轴还是 `known:false` 的那次打开一直没确认：这一笔槽位 PUT 用恢复 CAS 把轴修好了（回执 accepted /
  // bound），现在补完那次打开；没补完之前 `restoreMetaIssue` 不能被这次回执清掉（下面）
  const openSession = meta?.bindingWrite?.session
  const openUnconfirmed = !!openSession && unconfirmedOpens.has(openSession)
  if (openSession && openUnconfirmed && (meta?.projectFile?.state === 'accepted' || meta?.projectFile?.state === 'bound')) {
    void retryUnconfirmedOpen(openSession).then((ok) => {
      // 补完之后项目里那份才有机会收到工作副本：这一笔当时因打开未确认没带 project_write
      if (ok && bindingCoordinator.current(openSession) && useDocumentStore.getState().loadSeq === openSession.loadSeq) {
        flushAutosave(true, true)
      }
    })
  }
  if (meta?.snapshotContext) mergeSavedDocumentSources(meta.snapshotContext, {
    figure_snapshots: meta.figureSnapshots, chart_sources: meta.chartSources,
  })
  if (meta?.snapshotContext && meta.missingSnapshots && meta.figureSnapshots) {
    retryMissingSnapshots(meta.snapshotContext, meta.missingSnapshots, meta.figureSnapshots)
  }
  const pj = meta?.pj ?? null
  for (const fn of [...persistedListeners]) {
    try {
      fn(id, pj, meta?.metadata)
    } catch {
      /* 监听方的失败不能让保存的收尾半途而废 */
    }
  }
  if (!isCurrentDoc(id, meta?.snapshotContext?.loadSeq)) return
  if (meta?.bindingWrite && (!bindingCoordinator.current(meta.bindingWrite.session)
    || useDocumentStore.getState().loadSeq !== meta.bindingWrite.session.loadSeq)) return
  // 元数据没落成 ≠ 正文没存下：另开一根轴，不碰 saveState；下次这份保存成功时清掉
  // 回包的 pj 是排队那一刻的：A 项目的排队保存在界面切到 B（恰好同一个 documentId）之后才完成时，
  // 它的元数据结局不属于现在开着的这份——只按 id 判会把 A 的失败挂到 B 头上。比的是这份排版**现在**的归属项目
  // （与排队时取 pj 的是同一个表达式）；不一致就既不挂也不清
  if (pj === (projectOfDoc().id ?? currentProjectId())) {
    const prevMeta = useDocumentStore.getState().restoreMetaIssue
    // `owner_unknown`（正文写下了、归属 / 晋升没记：项目在后端已经没了）与 `failed` 一样是「下次自动恢复信息没更新」
    if (meta?.metadata === 'failed' || meta?.metadata === 'owner_unknown'
      || (meta?.bindingWrite && !bindingCoordinator.unsupported(meta.bindingWrite.session)
        && meta.projectFile?.state !== 'accepted' && meta.projectFile?.state !== 'bound')) {
      useDocumentStore.setState({ restoreMetaIssue: { docId: id, pj } })
    } else if (prevMeta && prevMeta.docId === id && meta?.metadata !== undefined && !openUnconfirmed) {
      useDocumentStore.setState({ restoreMetaIssue: null })
    }
  }
  const exact = meta?.snapshotContext && diskOnlyWrites.get(meta.snapshotContext.document)
  useDocumentStore.setState({ lastPersisted: savedAt, ...(exact?.() ? { dirty: false } : {}) })
  setSaveState(useDocumentStore.getState().dirty ? 'dirty' : 'saved')
  emitActivity({ kind: 'document.saved' })
}

/** 和工作副本一起排队的目标版本。只能由同次载入的前一笔成功写入推进。 */
const bindingReceipts = new WeakMap<BindingWrite, {
  target: ProjectFileBinding | null
  result?: ProjectFileResult
  superseded?: boolean
}>()

function acceptBindingReceipt(write: BindingWrite, result?: ProjectFileResult): boolean {
  const id = write.session.address.documentId
  const receipt = bindingReceipts.get(write)
  const current = readProjectFile(id)
  const superseded = !bindingCoordinator.current(write.session)
    || (!!receipt && !sameProjectFileVersion(receipt.target, current))
  if (receipt) {
    receipt.result = result
    receipt.superseded = superseded
  }
  // 槽位的编辑轴照常推进。更新文件绑定的权限只属于出发时的那个版本。
  const accepted = bindingCoordinator.accepted(write, result, !superseded)
  if (accepted && superseded && current && result?.state === 'bound' && result.binding
    && current.projectId === write.session.address.projectId && current.file === result.binding.file) {
    // 这次服务端绑定也向前走了一步。已经并入的本地版本要和新服务端基线对账，
    // 否则下一次 prepare 重新读绑定时还会把它退回去。
    const held = reconciledRevisions.get(id)
    if (held && sameProjectFileVersion(held.local, current)) held.server = result.binding.revision
  }
  return accepted
}
const forkBindingOwners = new Map<string, { documentId: string; loadSeq: number; pj: string }>()
const unconfirmedOpens = new Map<BindingSession, ProjectFileBinding>()
const bindingCoordinator = createProjectFileCoordinator({
  unavailable: () => new ApiError(t('save.projectBindingUnavailable', { ns: 'workspace' }), 503, { code: 'session_unavailable' }),
  active: (session) => {
    const state = useDocumentStore.getState()
    const owner = forkBindingOwners.get(session.address.documentId)
    return (state.documentId === session.address.documentId && state.loadSeq === session.loadSeq
      || owner?.documentId === state.documentId && owner.loadSeq === state.loadSeq && owner.pj === session.address.projectId)
      && currentProjectId() === session.address.projectId
  },
  read: (a) => fetchProjectFile(a.documentId, a.projectId),
  // 自己判的「会话已失效」不重试；超时 / 断连（TypeError）/ 服务端 5xx 是暂时的
  retryable: (error) => error instanceof ApiError
    ? error.status >= 500 && error.body?.code !== 'session_unavailable'
    : error instanceof TypeError || (error instanceof Error && error.message === 'project_file_timeout'),
  reserve: (a, view, name) => reserveProjectFile(a.documentId, a.projectId, {
    name, autosave_revision: view.edit.autosave_revision, axis: view.edit.axis,
    expected_binding_sequence: view.binding?.sequence ?? null,
  }),
  confirm: (a, ticket, revision) => confirmProjectFile(a.documentId, a.projectId, {
    name: ticket.name, intent_sequence: ticket.sequence, revision,
  }),
  cancel: (a, sequence) => cancelProjectFile(a.documentId, a.projectId, sequence),
  apply: (session, binding) => {
    const state = useDocumentStore.getState()
    if (state.documentId !== session.address.documentId || state.loadSeq !== session.loadSeq
      || (projectOfDoc().id ?? currentProjectId()) !== session.address.projectId) return
    setProjectFile(keepReconciledRevision(session.address.documentId, binding), session.address.documentId)
  },
})

/**
 * Agent 经插件写进项目文件、桌面并进来之后，本机的绑定基线已对账到那一版；服务端的绑定
 * 不认识这一笔（不经我们写）。此后回执里的服务端绑定还停在并入前的修订号，照单覆盖就把
 * 基线退回去：下一次保存拿旧基线撞盘，再按旧基线算「Agent 加了什么」，把已并进来的又当新增、
 * 合并判据放弃，弹冲突框（agent-merge e2e 196 / 238）。服务端绑定一旦走到别的修订号（我们自己
 * 写成了）就以它为准、不再保留。
 */
const reconciledRevisions = new Map<string, { server: string | null; local: ProjectFileBinding }>()

export function noteReconciledRevision(documentId: string, from: string | null, to: string): void {
  const current = readProjectFile(documentId)
  if (!current || current.revision !== from) return
  const held = reconciledRevisions.get(documentId)
  const server = held && sameProjectFileVersion(held.local, current) ? held.server : from
  reconciledRevisions.set(documentId, { server, local: { ...current, revision: to } })
}

export function keepReconciledRevision(documentId: string, binding: ProjectFileBinding | null): ProjectFileBinding | null {
  const held = reconciledRevisions.get(documentId)
  if (!held) return binding
  const local = readProjectFile(documentId)
  if (binding && local && sameProjectFileVersion(held.local, local)
    && sameProjectFileVersion({ ...local, revision: held.server }, binding)) {
    return { ...binding, revision: local.revision, dirty: binding.dirty || local.dirty }
  }
  reconciledRevisions.delete(documentId)
  return binding
}

function currentBindingSession(): BindingSession | null {
  const state = useDocumentStore.getState()
  const pj = projectOfDoc().id ?? currentProjectId()
  return pj && !isDocumentPlaceholder()
    ? bindingCoordinator.install({ projectId: pj, documentId: state.documentId }, state.loadSeq) : null
}

/** Read server ownership without substituting the named file's current hash for its saved base. */
export async function hydrateProjectFile(): Promise<void> {
  const session = currentBindingSession()
  if (session) await bindingCoordinator.read(session)
}

/** Explicit open and successful copy installation share the same verified binding intent. */
export async function bindOpenedProjectFile(binding: ProjectFileBinding): Promise<void> {
  setProjectFile(binding)
  const session = currentBindingSession()
  if (!session || session.address.projectId !== binding.projectId) return
  unconfirmedOpens.set(session, binding)
  // 只记第一次（重试不重置）：这份排版从「打开」那一刻起有没有被用户编辑过，重试时要问
  if (!openEditGenerations.has(session)) openEditGenerations.set(session, editGenerationOf(session.address.documentId))
  try {
    if (bindingCoordinator.hasPending(session)) {
      if (!(await bindingCoordinator.retry(session))) throw new Error('project_file_unconfirmed')
    } else {
      const intent = await bindingCoordinator.reserve(session, binding.name)
      if (intent && (!binding.revision || !(await bindingCoordinator.confirm(intent, binding.revision)))) {
        throw new Error('project_file_unconfirmed')
      }
    }
    unconfirmedOpens.delete(session)
  } catch {
    if (bindingCoordinator.current(session) && useDocumentStore.getState().loadSeq === session.loadSeq) {
      useDocumentStore.setState({ restoreMetaIssue: { docId: session.address.documentId, pj: binding.projectId } })
    }
  }
}

const openRetries = new Map<BindingSession, Promise<boolean>>()
const openEditGenerations = new WeakMap<BindingSession, number>()

/**
 * 补完一次未确认的打开（轴恢复之后）：成功才删条目、才清这份的 `restoreMetaIssue`；失败时
 * `bindOpenedProjectFile` 已把提示立回去，条目留着等下一次。同一会话同时只跑一次。
 */
function retryUnconfirmedOpen(session: BindingSession): Promise<boolean> {
  const running = openRetries.get(session)
  if (running) return running
  const opened = unconfirmedOpens.get(session)
  if (!opened) return Promise.resolve(true)
  // 打开之后用户又编辑过：此刻的轴已含那些编辑，而命名文件里仍是打开时读到的那一版。照常确认会让
  // 服务端把含编辑的轴记成该修订的 synced_axis（绑定 dirty:false），之后补写项目失败（只读 / 忙 /
  // 写进项目关了）时这份错误的「干净」就留下，`bindingForReuse` 会让重开命名文件把含新编辑的本机
  // 槽位盖掉。所以不确认：放弃这次打开的确认，本机绑定保持 dirty（基线仍是打开时的命名修订），
  // 由下一次项目写入把含编辑的正文写进去——写成才由 `commit_project_layout` 以那一刻的轴建立绑定。
  if (editGenerationOf(session.address.documentId) !== openEditGenerations.get(session)) {
    unconfirmedOpens.delete(session)
    markProjectFileDirtyFor(session.address.documentId)
    return Promise.resolve(true)
  }
  const generation = editGenerationOf(session.address.documentId)
  const run = bindOpenedProjectFile(opened).then(() => {
    // 确认的网络往返期间又编辑了：本机绑定不能留在「干净」（`bindOpenedProjectFile` 起手把它设成打开时的样子）
    if (!bindingCoordinator.current(session) || !isCurrentDoc(session.address.documentId, session.loadSeq)) return false
    if (editGenerationOf(session.address.documentId) !== generation) markProjectFileDirtyFor(session.address.documentId)
    const ok = !unconfirmedOpens.has(session)
    if (ok && useDocumentStore.getState().restoreMetaIssue?.docId === session.address.documentId) {
      useDocumentStore.setState({ restoreMetaIssue: null })
    }
    return ok
  }).finally(() => { if (openRetries.get(session) === run) openRetries.delete(session) })
  openRetries.set(session, run)
  return run
}

/** Flush the working slot before reserving the named write; never refresh its external-file base. */
export async function prepareProjectFileSave(name: string): Promise<BindingIntent | null> {
  const session = currentBindingSession()
  if (!session) return null
  const view = await bindingCoordinator.read(session)
  if (view.status === 'unsupported') return null
  const state = useDocumentStore.getState()
  if (state.documentId !== session.address.documentId || state.loadSeq !== session.loadSeq || currentProjectId() !== session.address.projectId) {
    throw new ApiError(t('save.projectBindingUnavailable', { ns: 'workspace' }), 503, { code: 'session_unavailable' })
  }
  flushAutosave(true, false)
  await disk.whenIdle()
  if (blocksDiskWrite(useDocumentStore.getState().saveState) || useDocumentStore.getState().saveState === 'save_error') {
    throw new ApiError(t('save.projectBindingUnavailable', { ns: 'workspace' }), 503, { code: 'session_unavailable' })
  }
  const intent = await bindingCoordinator.reserve(session, name)
  if (intent) bindingReceipts.set(intent, { target: readProjectFile(session.address.documentId) })
  return intent
}

/** Reserve a fresh identity while the original document stays suspended and unchanged. */
export async function prepareProjectFileFork(name: string, documentId: string): Promise<BindingIntent | null> {
  const state = useDocumentStore.getState()
  const pj = currentProjectId()
  if (!pj) return null
  forkBindingOwners.set(documentId, { documentId: state.documentId, loadSeq: state.loadSeq, pj })
  const session = bindingCoordinator.install({ projectId: pj, documentId }, state.loadSeq + 1)
  try { return await bindingCoordinator.reserve(session, name) }
  catch (error) { forkBindingOwners.delete(documentId); throw error }
}

export function finishProjectFileFork(documentId: string): void {
  forkBindingOwners.delete(documentId)
}

export function projectFileSaveOptions(intent: BindingIntent | null) {
  return intent ? { pj: intent.session.address.projectId, workingDocId: intent.session.address.documentId, bindingIntent: intent.ticket.sequence } : {}
}

export function acceptProjectFileSave(intent: BindingIntent | null, result?: ProjectFileResult, revision?: string | null): boolean {
  if (!intent) return false
  const accepted = acceptBindingReceipt(intent, result)
  if (!accepted && revision) {
    bindingCoordinator.rememberConfirmation(intent, revision)
    if (bindingCoordinator.current(intent.session) && useDocumentStore.getState().documentId === intent.session.address.documentId) {
      useDocumentStore.setState({ restoreMetaIssue: { docId: intent.session.address.documentId, pj: intent.session.address.projectId } })
    }
  }
  return accepted
}

export async function cancelProjectFileSave(intent: BindingIntent | null): Promise<void> {
  if (intent) await bindingCoordinator.cancel(intent.session)
}

const disk = createDiskWriter({
  captureBinding: (id, pj, context) => {
    if (!pj || !context) return
    const write = bindingCoordinator.capture(bindingCoordinator.install({ projectId: pj, documentId: id }, context.loadSeq))
    bindingReceipts.set(write, { target: readProjectFile(id) })
    return write
  },
  // 经箭头函数转发而不是直接递函数值：几份用例对 `@/lib/api` 做的是**部分** mock
  // （没有 putAutosave），模块加载那一刻去取它就会撞上 vitest 的「export 未定义」——
  // 搬出去之前这些名字只在调用那一刻才被读到，这里保持同样的懒。
  api: {
    // 没有 `projectWrite` 时调用形状逐字不变（几份用例钉着 putAutosave 的精确参数）
    put: async (id, pd, baseline, revision, pj, projectWrite, bindingWrite) => {
      const opts = bindingWrite ? await bindingCoordinator.prepare(bindingWrite, revision === 'absent' ? null : revision ?? null) : undefined
      if (projectWrite && opts) projectWrite = projectWriteSpecFor(id, pj) ?? undefined
      if (bindingWrite && (bindingCoordinator.hasPending(bindingWrite.session) || unconfirmedOpens.has(bindingWrite.session))) projectWrite = undefined
      // 另存为或采纳外部编辑后，之前排队的正文不能借新文件的修订号写项目。本机槽位仍要保存。
      const receipt = bindingWrite && bindingReceipts.get(bindingWrite)
      if (receipt && !sameProjectFileVersion(receipt.target, readProjectFile(id))) projectWrite = undefined
      if (!opts && !projectWrite) return putAutosave(id, pd, baseline, revision, pj)
      return putAutosave(id, pd, baseline, revision, pj, opts, projectWrite)
    },
    fetch: (id, pj) => fetchAutosave(id, pj),
    fetchSummary: (id, pj) => fetchAutosaveSummary(id, pj),
  },
  isCurrent: isCurrentDoc,
  onSaving: (id, loadSeq) => {
    if (isCurrentDoc(id, loadSeq)) setSaveState('saving')
  },
  onWritten: afterWriteOk,
  onFailed: (id, conflict, bindingWrite, loadSeq) => {
    if (bindingWrite && (!bindingCoordinator.current(bindingWrite.session)
      || useDocumentStore.getState().loadSeq !== bindingWrite.session.loadSeq)) return
    if (isCurrentDoc(id, loadSeq)) {
      setSaveState(conflict ? 'conflict' : 'save_error', conflict ?? { kind: 'io', docId: id })
    }
    // 事件保留：老的监听方（App.tsx 的状态条）与用例都还在用它。
    // 它是**通知**，不是状态——状态在 store 里。
    window.dispatchEvent(
      new CustomEvent('tavotto:autosave-error', {
        detail: { id, reason: conflict ? conflict.kind : 'io' },
      }),
    )
  },
  writeBlocked: () => blocksDiskWrite(useDocumentStore.getState().saveState),
  dropLocalCopy: (id, written) => {
    // 本机槽位写不下时，只有这份快照自己的成功回执能接替恢复副本。
    releaseRecoverySource(id, recoverySources.get(written))
    try {
      const key = slotKey(id)
      // 比的是刚落盘的整份快照，不只比 Date.now()：同毫秒编辑或时钟回拨
      // 仍可能产生内容更新、updatedAt 却相同或更小的恢复副本（#646）。
      removeMatching(key, JSON.stringify(written))
    } catch {
      /* 读取时会再核对正文，不能按 updatedAt 猜新旧 */
    }
  },
  /* 遥测：一次写盘的结局。只有 manual / autosave 两档与 ok / conflict / failed
   * 三种结局，没有文档名、路径、修订号。 */
  outcome: (trigger, outcome) => captureTelemetry('document_saved', { trigger, outcome }),
  projectSpec: projectWriteSpecFor,
  onProjectLayout: (id, pj, result, gen, write, queued) => {
    afterProjectLayout(id, pj, result, gen, write)
    if (result.state !== 'saved' || !write || !queued || queued.session !== write.session) return
    const previous = bindingReceipts.get(write)
    const next = bindingReceipts.get(queued)
    if (!previous || previous.superseded || !next || !sameProjectFileVersion(previous.target, next.target)) return
    const adopted = readProjectFile(id)
    if (adopted && adopted.projectId === pj && adopted.file === result.file && adopted.revision === result.revision) {
      next.target = adopted
    }
  },
})

/* -------------------------------------------------------------------------- */
/*  自动保存写进项目（ADR 0211 第二期 PR 2）                                    */
/*                                                                            */
/*  本机槽位照旧每 1 s 写，是崩溃缓冲；项目里的 `layout.json` 走更稳的节奏       */
/*  （停手 5 s / 最长 30 s，见 `lib/autosaveProject.ts`）。开关关着时这一整段    */
/*  一行都不执行：不带 `project_write`、不起定时器。                            */
/* -------------------------------------------------------------------------- */

/** 冲突裁决悬而未决的文档 → 当时的基线（绑定的修订号，没有 = ''）：基线没变就不再带着它去撞 */
const projectConflictBase = new Map<string, ProjectConflict>()
const projectConflictKey = (id: string, pj: string) => JSON.stringify([pj, id])

function showProjectConflict(conflict: ProjectConflict): void {
  const state = useDocumentStore.getState()
  if (state.documentId === conflict.docId && currentProjectId() === conflict.projectId && state.projectConflict !== conflict) {
    useDocumentStore.setState({ projectConflict: conflict })
  }
}

function clearProjectConflict(id: string, pj: string): void {
  projectConflictBase.delete(projectConflictKey(id, pj))
  const shown = useDocumentStore.getState().projectConflict
  if (shown?.docId === id && shown.projectId === pj) useDocumentStore.setState({ projectConflict: null })
}

/** 每份文档写进项目连着失败了几次（成功 / 只读 / 冲突清零；`skipped` 不算） */
const projectWriteFailures = new Map<string, { target: ProjectWriteTarget; count: number }>()
const PROJECT_FAILURES_BEFORE_ERROR = 2
let projectQuietTimer: number | undefined
let projectMaxTimer: number | undefined

function markProjectWriteScheduled(): void {
  window.clearTimeout(projectQuietTimer)
  window.clearTimeout(projectMaxTimer)
  projectQuietTimer = undefined
  projectMaxTimer = undefined
}

/** 编辑之后：停手 5 s 写一次；一直在改时第一次未写的编辑起算最长 30 s 写一次 */
function noteProjectEdit(): void {
  if (!projectWriteEnabled()) return
  window.clearTimeout(projectQuietTimer)
  // 到点先清句柄：句柄只代表「还挂着没触发」，退出冲刷（`flushAutosaveBeforeQuit`）按它判有没有待写
  projectQuietTimer = window.setTimeout(() => {
    projectQuietTimer = undefined
    flushAutosave()
  }, PROJECT_QUIET_MS)
  if (projectMaxTimer === undefined) {
    projectMaxTimer = window.setTimeout(() => {
      projectMaxTimer = undefined
      flushAutosave()
    }, PROJECT_MAX_MS)
  }
}

function cancelProjectTimers(): void {
  window.clearTimeout(projectQuietTimer)
  window.clearTimeout(projectMaxTimer)
  projectQuietTimer = undefined
  projectMaxTimer = undefined
}

/** 真正发 PUT 那一刻问：这一笔写给哪个项目文件、基线是什么。`null` = 这次不写项目 */
function projectWriteSpecFor(id: string, pj: string | null): ProjectWriteSpec | null {
  if (!projectWriteEnabled() || pj === null || getWindowHold()) return null
  const binding = bindingForProject(readProjectFile(id), pj)
  const stuck = projectConflictBase.get(projectConflictKey(id, pj))
  // 冲突岔口还没裁决（绑定的基线没动）：不再带着旧基线去撞，编辑照常进本机槽位
  if (stuck && sameProjectVersion(stuck, pj, binding)) {
    // 回执可能在文档切走后才到达。重新打开时，拦写和提示必须一起恢复。
    showProjectConflict(stuck)
    return null
  }
  if (stuck) clearProjectConflict(id, pj)
  return binding ? { name: binding.name, ...(binding.revision ? { base: binding.revision } : {}) } : {}
}

/** 内容相同的两个文件可以有同一修订号。冲突只属于原项目、原文件和原基线。 */
function projectWriteTarget(docId: string, projectId: string, binding: ProjectFileBinding | null): ProjectWriteTarget {
  return { docId, projectId, file: binding?.file ?? null, base: binding?.revision ?? '' }
}

function sameProjectVersion(target: ProjectWriteTarget, pj: string | null, binding: ProjectFileBinding | null): boolean {
  return target.projectId === pj && target.file === (binding?.file ?? null) && target.base === (binding?.revision ?? '')
}

export function isProjectNoticeActive(s: Pick<DocumentState, 'documentId' | 'projectFile'>, target: ProjectWriteTarget | null): boolean {
  const pj = currentProjectId()
  return target?.docId === s.documentId && sameProjectVersion(target, pj, bindingForProject(s.projectFile, pj))
}

export function isProjectConflictActive(s: Pick<DocumentState, 'projectConflict' | 'documentId' | 'projectFile'>): boolean {
  return isProjectNoticeActive(s, s.projectConflict)
}

let externalChangeResolver: (() => Promise<boolean>) | null = null
/** 自动写进项目撞上外部改动时，亮胶囊之前先让它试着自动并入（`lib/agentMerge`；本模块 import 不了它，由它交进来） */
export function setProjectExternalChangeResolver(resolve: (() => Promise<boolean>) | null): void {
  externalChangeResolver = resolve
}

/** 最近一次「先试着并入」：序号 + 结果（true = 并进来了）。那一步是异步的，用户主动保存要等它有结论 */
let externalChange: { seq: number; settled: boolean; handled: Promise<boolean> } = {
  seq: 0,
  settled: true,
  handled: Promise.resolve(false),
}

/** 保存之前记一笔：此后（含此刻还在路上的）发生的「先试着并入」才算这次保存撞上的 */
export function externalChangeMark(): number {
  return externalChange.settled ? externalChange.seq : externalChange.seq - 1
}

/** `mark` 之后有没有撞上外部改动并被自动并进来（并不进的，回来时胶囊已经亮了） */
export function externalChangeMergedSince(mark: number): Promise<boolean> {
  return externalChange.seq > mark ? externalChange.handled : Promise.resolve(false)
}

export function markProjectConflict(id: string, pj: string, binding: ProjectFileBinding | null, recovery: boolean): void {
  const conflict: ProjectConflict = {
    ...projectWriteTarget(id, pj, binding), ...(recovery ? { recovery: true } : {}),
  }
  projectConflictBase.set(projectConflictKey(id, pj), conflict)
  showProjectConflict(conflict)
}

/** 记下「这个项目的文件夹不在原位了」（保存 / 自动保存撞上 `project_folder_missing`）：顶栏据此给出口 */
export function markProjectFolderMissing(pj: string | null): void {
  if (pj !== null && useDocumentStore.getState().projectFolderMissingFor !== pj) {
    useDocumentStore.setState({ projectFolderMissingFor: pj })
  }
}

export function clearProjectFolderMissing(): void {
  if (useDocumentStore.getState().projectFolderMissingFor !== null) {
    useDocumentStore.setState({ projectFolderMissingFor: null })
  }
}

function afterProjectLayout(id: string, pj: string | null, result: ProjectLayoutResult, gen?: number, bindingWrite?: BindingWrite): void {
  const receipt = bindingWrite ? bindingReceipts.get(bindingWrite) : undefined
  if (receipt?.superseded || pj === null) return
  if (result.state === 'folder_missing') {
    // 不是只读、也不是瞬时失败：什么都没写进项目，不进「连败计数」，直接给「重新选择文件夹」的出口
    markProjectFolderMissing(pj)
    return
  }
  // 能写进项目 = 文件夹还在（改回来了）：出口自己熄灭
  if (result.state === 'saved' && useDocumentStore.getState().projectFolderMissingFor === pj) clearProjectFolderMissing()
  if (result.state === 'busy' || result.state === 'failed' || result.state === 'refused') {
    const binding = bindingForProject(readProjectFile(id), pj)
    const previous = projectWriteFailures.get(id)
    const count = previous && sameProjectVersion(previous.target, pj, binding) ? previous.count + 1 : 1
    const target = projectWriteTarget(id, pj, binding)
    projectWriteFailures.set(id, { target, count })
    // 项目里那份已经落后（绑定还在、且有没写进去的编辑）：不能再说「已保存」，不等第二次；
    // 还没有绑定（从没写成过）时才容忍单次瞬时失败（顶栏本来就说「已存在本机」，没有谎）
    if (count >= PROJECT_FAILURES_BEFORE_ERROR || binding?.dirty) {
      useDocumentStore.setState({ projectWriteFailedDoc: target })
    }
    return
  }
  if (result.state !== 'skipped') {
    if (projectWriteFailures.get(id)?.target.projectId === pj) projectWriteFailures.delete(id)
    const failed = useDocumentStore.getState().projectWriteFailedDoc
    if (failed?.docId === id && failed.projectId === pj) useDocumentStore.setState({ projectWriteFailedDoc: null })
  }
  if (result.state === 'saved') {
    const readOnly = useDocumentStore.getState().projectReadOnlyDoc
    if (readOnly?.docId === id && readOnly.projectId === pj) useDocumentStore.setState({ projectReadOnlyDoc: null })
    // 有绑定回执的保存：服务端绑定（bound）已由 `afterWriteOk` 推进本机基线，这里不重复。
    // 例外：正文已经写成（saved，带修订 L2）而元信息没落下（unavailable / unconfirmed）——
    // 本机基线若停在旧修订，下一次写项目带着旧基线撞自己刚写下的 L2，报 external_change 并把
    // 之后的项目写入压在冲突状态下。此时基线跟到 L2；服务端绑定还停在旧修订，登记「对账」让
    // 之后读回来的旧绑定不把它退回去（与 Agent 并入同一机制），服务端下次写成后自然赶上。
    const metaMissed = receipt?.result?.state === 'unavailable' || receipt?.result?.state === 'unconfirmed'
    if (bindingWrite && !bindingCoordinator.unsupported(bindingWrite.session) && !metaMissed) return
    const current = readProjectFile(id)
    // 写的途中被另存为改绑到了别的文件：新绑定是用户更晚的决定，这次的回执只属于旧文件
    if (current && (current.projectId !== pj || current.file !== result.file)) return
    const behind = gen !== undefined && editGenerationOf(id) !== gen
    if (metaMissed && current?.revision) noteReconciledRevision(id, current.revision, result.revision)
    setProjectFile(
      { projectId: pj, name: result.name, file: result.file, revision: result.revision, dirty: behind },
      id,
    )
    clearProjectConflict(id, pj)
    return
  }
  if (result.state === 'read_only') {
    useDocumentStore.setState({ projectReadOnlyDoc: projectWriteTarget(id, pj, bindingForProject(readProjectFile(id), pj)) })
    return
  }
  const recovery = result.state === 'recovery_required'
  if (recovery || result.state === 'external_change') {
    const binding = bindingForProject(readProjectFile(id), pj)
    // 从判冲突到收回执之间可能已经另存或改绑。旧回执不能把新文件的保存堵住。
    if (binding && binding.name !== result.name) return
    if (result.base !== undefined && result.base !== (binding?.revision ?? null)) return
    // 只亮顶栏胶囊，不弹对话框（用户可能正在编辑）；裁决在用户点胶囊 / ⌘S 时进 `writeOnce` 的冲突岔口
    if (recovery || !externalChangeResolver) {
      markProjectConflict(id, pj, binding, recovery)
      return
    }
    const entry = { seq: externalChange.seq + 1, settled: false, handled: Promise.resolve(false) }
    externalChange = entry
    entry.handled = externalChangeResolver().then((handled) => {
      entry.settled = true
      // 问的途中绑定变了（并进来了 / 另存了）：这份冲突已经不作数
      const now = bindingForProject(readProjectFile(id), pj)
      if (!handled && (now?.revision ?? null) === (binding?.revision ?? null)) markProjectConflict(id, pj, binding, false)
      return handled
    })
  }
  // busy / skipped / refused / failed：本机那份已经存好，下次自动保存再试，不打扰
}

/**
 * 立刻把当前项目文档写入自动保存（本机副本同步 + 磁盘异步）。
 *
 * `withProject`：这一笔要不要**顺带写进项目**（开关开着才有意义，ADR 0211 第二期 PR 2）。缺省 `true`——手动保存、
 * 离开页面、切文档的冲刷都是用户在乎的时刻；只有 1 s 防抖那一笔传 `false`（本机槽位快写、项目里那份走它自己的 5 s / 30 s 节奏）。
 */
export function flushAutosave(allowEmpty = false, withProject = true): FlushResult {
  cancelLocalMaxWait()
  // 性能探针（ADR 0075）：同步那一段在主线程上，落在拖动途中就是一次卡顿
  return perfSpan('autosave.flush', () => flushAutosaveNow(allowEmpty, withProject))
}

/**
 * 离开画布前只冲刷一次。写入本机副本时不等后端；写不进时，已排队的
 * **这一笔**落盘才算有兜底。磁盘冲突可能一笔都没有排，旧的回执不算。
 * 调用方在最后一次等待之后、接收新文档之前同步核对 current() 和本机写入的 verifyBackup()。
 */
export function flushForReplacement() {
  const state = useDocumentStore.getState()
  const current = captureOutgoingContent(state)
  const id = state.documentId
  const before = disk.writeVersion(id).scheduled
  const result = flushAutosave()
  const target = disk.writeVersion(id).scheduled
  if (result === 'saved') {
    const local = captureLocalBackup(id, state.loadSeq)
    const verifyBackup = () => {
      if ((target !== before && disk.writeVersion(id).written === target) || local()) return true
      // 冲刷时清掉了 dirty，核验期间唯一副本却被替换。让原稿仍可编辑、重试和撤销。
      if (current()) useDocumentStore.setState({ dirty: true })
      return false
    }
    return { current, diskOnly: null, verifyBackup }
  }
  if (result !== 'error') return { current, diskOnly: null, verifyBackup: null }
  const diskOnly = async () => {
    if (target === before) return false
    await disk.whenIdle()
    return disk.writeVersion(id).written === target
  }
  return { current, diskOnly, verifyBackup: null }
}

function flushAutosaveNow(allowEmpty: boolean, withProject: boolean): FlushResult {
  // 占位文档（恢复还没落定）一个字节都不写：它不是用户的文档，写了 last / 最近文档 / 本机副本就是假的
  if (isDocumentPlaceholder()) return 'skipped'
  const state = useDocumentStore.getState()
  // 恢复后的测高、项目切换、刷新和退出都不能替用户同意覆盖主稿。
  if (reviewingDraft(state)) return 'skipped'
  // 挂起中的文档一个字节都不写（见 `suspendAutosaveFor`）：内存里的编辑还在，
  // 换文档时它们随旧文档一起被放弃——这正是「重新开始」要的
  if (autosaveSuspendedFor !== null && autosaveSuspendedFor === state.documentId) return 'skipped'
  const pd = state.buildProject()
  // 只有尚未产生持久内容的新空白才免写；删除最后一个对象和失败的空正文重试仍须落盘。
  if (!allowEmpty && !hasContent(pd) && !state.dirty && state.saveState === 'clean' && state.lastPersisted === null) {
    useDocumentStore.setState({ dirty: false, lastPersisted: null })
    return 'empty'
  }
  const savedAt = Date.now()
  const restored = installedRecovery
  const source = restored?.loadSeq === state.loadSeq && restored.source.id === state.documentId
    ? restored.source : undefined
  const localOk = writeLocalDraft(state.documentId, state.loadSeq, pd, source)
  if (source) {
    // 原稿就在兜底键（临时挪不动）时，写成的新稿归成功回执清理。
    if (localOk && source.key !== slotKey(state.documentId)) releaseRecoverySource(state.documentId, source)
    else recoverySources.set(pd, source)
  }
  // 冲突未决时**只写本机副本**：再往磁盘上撞只会继续 409，而每撞一次就把
  // 用户的编辑又晾在一次失败上。本机也写不进时，保留未保存标记和冲突。
  if (blocksDiskWrite(state.saveState)) {
    if (localOk) useDocumentStore.setState({ dirty: false })
    return localOk ? 'saved' : 'error'
  }
  // 写盘记在**这份排版所属的项目**名下（后端按它记槽位归属）：切项目时离开那一下的冲刷发生在认领
  // 新项目之后，现问 `currentProjectId()` 会把旧项目的排版记成新项目的（#715 验收 P1）
  const owner = projectOfDoc().id ?? currentProjectId()
  // 写进项目：开关开着、这份有归属项目、不是只读窗口才标；标了就把「项目里那份」的节奏计时清零（刚写）
  const project = withProject && projectWriteEnabled() && owner !== null && !getWindowHold()
  if (project) markProjectWriteScheduled()
  // 编辑代次随**这一笔的快照**一起排队（回包按它自己的代次判断项目里那份是否落后）：共用一个 Map 的话，A 在写时排进 B，
  // B 的代次会顶掉 A 的，A 成功后拿 B 的代次比，错把还落后的绑定判成最新
  if (!localOk) diskOnlyWrites.set(pd, captureOutgoingContent(state))
  disk.schedule(state.documentId, pd, owner, captureFigureSnapshotSave(pd, owner), project, editGenerationOf(state.documentId))
  if (!localOk) return 'error'
  const pj = projectOfDoc()
  const entry: RecentDoc = {
    id: state.documentId,
    name: pd.project.name,
    savedAt,
    objects: countObjects(pd),
    canvases: pd.canvases.length,
    // 没打开项目时（纯排版）两个字段都不写：那是「不知道」，不是空字符串
    ...(pj.id ? { projectId: pj.id } : {}),
    ...(pj.id && pj.name ? { projectName: pj.name } : {}),
  }
  const before = readIndex()
  const kept = writeIndex([entry, ...before.filter((e) => e.id !== state.documentId)])
  // 被本机索引挤掉的文档**不再**发 DELETE 删它的磁盘槽位（#715 PR-B）：索引只是本机
  // 「最近文档」列表放不下了，不是用户不要了；换了 origin 的索引还是空的，按它删会删错。
  // 磁盘槽位的清理只由后端做（`app._prune_autosave_slots`，按槽位归属）。
  // 项目文件绑定（`projectFile`）因此也留着：槽位还在，它仍有工作副本可指。
  writeCurrentId(state.documentId)
  useDocumentStore.setState({ dirty: false, recentDocs: kept })
  return 'saved'
}

/**
 * 真实的手动保存（⌘S / Ctrl+S）—— 立刻冲刷并**等到磁盘真的写完**。
 *
 * 与 `flushAutosave()` 的区别就是这个"等"：flush 只把这一份排进队列，队列
 * 什么时候写完、写没写成，调用方无从知道。手动保存必须能回答"存好了吗"，
 * 否则 ⌘S 就只是一个"提醒保存"的手势。
 *
 * 同时按下多次自然合并：同一个 documentId 在队列里只留最新一份，几次调用
 * 都在同一个"队列排空"上醒来，不会并发覆盖。
 */
export async function saveNow(): Promise<SaveState> {
  return (await saveNowWithResult(false, { requireConfirmation: true })).state
}

/**
 * 手动保存的两个答案：`state` 是写完之后**此刻**的保存状态（照实算：途中又改过就是
 * dirty）；`wrote` 是**按下那一刻的内容**写没写成——这次排队的代次是否成功落盘
 * （排队合并成更新的一份也算：盘上的内容只会比按下时更新），或者根本没有要写的（空文档）。
 * 「排版写成了」（时间线的「保存」点）跟 `wrote` 走，不跟 `state` 走（Codex #679）。
 */
export function saveNowWithResult(
  allowEmpty = false,
  { withProject = true, requireConfirmation = false }: { withProject?: boolean; requireConfirmation?: boolean } = {},
): Promise<{ state: SaveState; wrote: boolean }> {
  return saveWorkingCopy(allowEmpty, withProject, requireConfirmation ? 'required' : 'best-effort')
}

/** 只授权给这次载入。项目 A → B → A 或同名排版重开都不能借用旧操作。 */
export function captureDocumentLoad() {
  const { documentId, loadSeq } = useDocumentStore.getState()
  const project = captureProjectEpoch()
  return {
    documentId, loadSeq, pj: project.pj, generation: project.generation,
    still: () => project.still() && isCurrentDoc(documentId, loadSeq),
  } as const
}

async function saveWorkingCopy(
  allowEmpty: boolean,
  withProject: boolean,
  confirmation: 'required' | 'best-effort',
): Promise<{ state: SaveState; wrote: boolean }> {
  const skipped = () => ({ state: useDocumentStore.getState().saveState, wrote: false })
  if (isDocumentPlaceholder()) return skipped()
  const owner = captureDocumentLoad()
  const session = currentBindingSession()
  // 绑定确认可能等待网络。在认领排版、取消防抖、接替恢复副本之前重验。
  // 普通 ⌘S 尽力补确认，槽位 PUT 本身还要负责修复旧编辑轴。
  if (session && unconfirmedOpens.has(session)) {
    await retryUnconfirmedOpen(session)
    if (!owner.still() || (confirmation === 'required' && unconfirmedOpens.has(session))) return skipped()
  }
  if (confirmation === 'required' && session && bindingCoordinator.hasPending(session)) {
    try {
      if (!(await bindingCoordinator.retry(session)) || !owner.still()) return skipped()
      if (bindingCoordinator.current(session)) useDocumentStore.setState({ restoreMetaIssue: null })
    } catch { return skipped() }
  }
  if (!owner.still() || isDocumentPlaceholder()) return skipped()
  // 手动保存是用户的动作：显式打开的别的项目的排版，存一下就归到这个项目（与真改一笔同一档）
  claimDocumentOnEdit()
  if (!owner.still()) return skipped()
  const id = owner.documentId
  const before = disk.writeVersion(id).scheduled
  cancelPendingAutosave()
  if (installedRecovery) installedRecovery.review = undefined
  disk.markManual()
  const result = flushAutosave(allowEmpty, withProject)
  const target = disk.writeVersion(id).scheduled
  if (result === 'empty') {
    disk.clearManual()
    setSaveState('clean')
    return { state: 'clean', wrote: true }
  }
  await disk.whenIdle()
  return {
    state: useDocumentStore.getState().saveState,
    wrote: target > before && disk.writeVersion(id).written >= target,
  }
}

/* -------------------------------------------------------------------------- */
/*  崩溃恢复（本机副本）                                                        */
/*                                                                            */
/*  稳态下 localStorage 里没有文档主体：写盘成功就删。所以启动时还留着一份     */
/*  副本，含义只有一个——上次写盘没成（崩溃、掉电、后端挂了）。                 */
/*                                                                            */
/*  改造前这里是**静默**的：`readAutosaveDoc` 按 updatedAt 挑一个赢家，赢的    */
/*  那份立刻推回磁盘。用户从没被问过，而被推上去的可能正是他不想要的那份。      */
/*  现在的规则是：主文档照常打开，本机那份挪进一个专用槽位等用户裁决。          */
/* -------------------------------------------------------------------------- */

function summarizeRecovery(pd: ProjectDocument): RecoverySummary {
  return {
    savedAt: pd.updatedAt,
    objects: countObjects(pd),
    canvases: pd.canvases.length,
    name: pd.project.name,
  }
}

// 恢复进内存不等于已经保存。用读到的原始字节（迁移前）标识那份副本，
// 只跟随本次载入和它交给写盘队列的快照，不进入文档、历史或导出。
let installedRecovery: {
  source: RecoverySource
  loadSeq: number
  review?: ReturnType<typeof persistedIdentity>
} | undefined

function reviewingDraft(state: DocumentState): boolean {
  const review = installedRecovery?.review
  return !!review && persistedIdentity(state).every((v, i) => v === review[i])
}

// 只有本来还在审阅、且本次属于自动校正时才沿用原资格。若中间有过用户编辑，
// 不能借后到的测量把那笔编辑也排除在保存之外。
function carryReview<T extends Partial<DocumentState>>(state: DocumentState, change: T): T {
  if (installedRecovery && reviewingDraft(state)) {
    installedRecovery.review = persistedIdentity({ ...state, ...change })
  }
  return change
}

function beginDocumentLoad(pd: ProjectDocument, loadSeq: number): void {
  // 旧编辑安排的写盘不能把新打开的恢复稿当成用户已确认保存的版本。
  cancelPendingAutosave()
  cancelLocalMaxWait()
  cancelProjectTimers()
  resetLocalWriter()
  const source = recoverySources.get(pd)
  installedRecovery = source ? { source, loadSeq } : undefined
}

function releaseRecoverySource(id: string, source: RecoverySource | undefined): void {
  if (!source || source.id !== id || installedRecovery?.source !== source) return
  try {
    if (localStorage.getItem(source.key) === source.raw) localStorage.removeItem(source.key)
    installedRecovery = undefined
    const state = useDocumentStore.getState()
    if (state.documentId === id && !state.docNotice) offerNextRecovery(id)
  } catch {
    /* 保留副本，下次成功保存时再试 */
  }
}

// 两份稿子可以有完全相同的时间、名称和元素数。确认跟随这次展示和迁移前的原文。
// 不把原文放进可序列化的提示或遥测。
const shownRecoveries = new WeakMap<DocNotice, RecoverySource>()

function recoveryNotice(id: string, doc: ProjectDocument): DocNotice {
  const notice: DocNotice = { kind: 'recovery', docId: id, summary: summarizeRecovery(doc) }
  const source = recoverySources.get(doc)
  if (source) shownRecoveries.set(notice, source)
  return notice
}

function reviewedRecovery(shown: DocNotice | null) {
  const { documentId, docNotice } = useDocumentStore.getState()
  if (shown?.kind !== 'recovery' || shown !== docNotice || shown.docId !== documentId) return null
  const source = shownRecoveries.get(shown)
  const pd = readRecovery(documentId, source?.key)
  if (!pd) return null
  if (!source || source.id !== documentId || recoverySources.get(pd)?.raw !== source.raw) {
    setDocNotice(recoveryNotice(documentId, pd))
    return null
  }
  return { pd, source }
}

function offerNextRecovery(id: string): void {
  const next = readRecovery(id)
  setDocNotice(next ? recoveryNotice(id, next) : null)
}

/** 恢复只发生在内存里，原副本留到这次载入有了新的存档。 */
export function recoverLocalCopy(shown = useDocumentStore.getState().docNotice): boolean {
  const reviewed = reviewedRecovery(shown)
  if (!reviewed) return false
  const state = useDocumentStore.getState()
  if ((state.dirty || hasUnsavedWork(state.saveState)) && !keepRecovery(state.documentId, state.buildProject())) return false
  applyProject(reviewed.pd, reviewed.source.id, { dirty: true, notice: null })
  captureTelemetry('recovery_action', { action: 'restore' })
  return true
}

/** 保留主版本，只能删掉用户刚审阅的那份。 */
export function discardLocalCopy(shown = useDocumentStore.getState().docNotice): boolean {
  const reviewed = reviewedRecovery(shown)
  if (!reviewed || !removeMatching(reviewed.source.key, reviewed.source.raw)) return false
  offerNextRecovery(reviewed.source.id)
  captureTelemetry('recovery_action', { action: 'keep_main' })
  return true
}

/** 「这份读不了」的裁决：知道了。磁盘上那份文件一个字节没动。 */
export function dismissDocNotice(): void {
  setDocNotice(null)
}

/**
 * 只把「最近的排版」列表里的这一条去掉（读不到它了）：不碰自动保存槽位 / 恢复副本——
 * 那些是用户数据，「读不到」可能只是暂时的，删不删不归列表管。
 */
export function dropRecentEntry(id: string): void {
  const kept = writeIndex(readIndex().filter((e) => e.id !== id))
  useDocumentStore.setState({ recentDocs: kept })
}

/**
 * 忘掉本机关于某个 documentId 的一切：自动保存槽位、待恢复副本、最近文档
 * 条目。**只动本机、只动这一个 id**——磁盘上的文档不归这里管。
 *
 * 给「重新开始教程」用：后端把教程画布的磁盘槽位清了，本机这一份不跟着清的话
 * `readAutosaveDoc` 会把它当成"磁盘上没有、本机这份就是文档本身"推回磁盘，
 * 刚重置的教程当场被旧进度盖回去。
 */
export function forgetLocalDocument(id: string): void {
  try {
    localStorage.removeItem(slotKey(id))
    localStorage.removeItem(recoveryKey(id))
    for (const key of extraDraftKeys(id)) localStorage.removeItem(key)
    localStorage.removeItem(TABS_PREFIX + id)
  } catch {
    /* 删不掉只是留几个垃圾键 */
  }
  forgetProjectFile(id)
  const kept = writeIndex(readIndex().filter((e) => e.id !== id))
  useDocumentStore.setState({ recentDocs: kept })
}

/* -------------------------------------------------------------------------- */
/*  冲突裁决                                                                    */
/* -------------------------------------------------------------------------- */

/**
 * 重新加载成功前不移动任何草稿。读盘期间用户可能切走再切回、处理另一场冲突，
 * 或继续在这张画布上编辑。只有原来的上下文才能安装，安装前必须确实保存本窗口的编辑。
 */
export async function reloadFromDisk(opts: {
  keepMine?: boolean
  expectedRevision?: string
  canInstall?: () => boolean
} = {}): Promise<boolean> {
  const owner = captureProjectEpoch()
  const initial = useDocumentStore.getState()
  const id = initial.documentId
  const identity = persistedIdentity(initial)
  let fetched: Awaited<ReturnType<typeof fetchAutosave>>
  try {
    fetched = await fetchAutosave(id, owner.pj)
  } catch {
    return false
  }
  const current = useDocumentStore.getState()
  if (!owner.still() || persistedIdentity(current).some((part, i) => part !== identity[i])) return false
  if (current.saveIssue !== initial.saveIssue || current.docNotice !== initial.docNotice) return false
  if (opts.expectedRevision !== undefined && fetched?.revision !== opts.expectedRevision) return false
  if (opts.canInstall && !opts.canInstall()) return false
  const pd = fetched ? migrateToProject(fetched.doc) : null
  if (!pd) return false
  // 没有自己的改动（例如只读窗口接管）时不把旧内容伪装成一份新编辑。
  let backup: ProjectDocument | null = null
  if (opts.keepMine !== false) {
    const mine = current.buildProject()
    const local = readLocalSnapshot(id)
    const original = local && !localRecoveryKind(local, mine, mine) ? local.bytes : undefined
    backup = keepRecovery(id, mine, original)
    if (!backup) return false
  }
  disk.rememberRevision(id, fetched)
  disk.setBaseline(id, pd.updatedAt)
  applyProject(pd, id, { dirty: false, notice: backup ? recoveryNotice(id, backup) : initial.docNotice })
  return true
}

/** 覆盖、重新加载、存成副本都只授权给用户看到的那一次冲突。 */
export function captureConflictTarget() {
  const { saveIssue, saveState } = useDocumentStore.getState()
  const owner = captureDocumentLoad()
  if (saveState !== 'conflict' || !saveIssue || saveIssue.docId !== owner.documentId) return null
  const current = () => {
    const now = useDocumentStore.getState()
    return owner.still() && now.saveState === 'conflict' && now.saveIssue === saveIssue
  }
  return { documentId: owner.documentId, pj: owner.pj, saveIssue, current }
}

/**
 * 明确覆盖磁盘上那份。
 *
 * 基线换成后端在 409 里回的那个 hash —— 也就是"我现在知道磁盘上是什么了，
 * 我要盖掉它"。**不是**清空基线：清空等于此后每一次写都不再校验，用户按一次
 * 「覆盖」就把这份文档的外部修改检测永久关掉了。
 *
 * 拿不到 hash 时**去补一次**（`stale_write` 那条 409 比的是 updatedAt，body
 * 里没有磁盘修订号；旧后端 / 剥掉响应头的代理也会走到这里）。不补的话这一下
 * 只是把 `diskRevision` 删掉，而下一次写之前的 `ensureDiskKnown` 会探到磁盘上
 * 那份「我从没读过的文档」→ 又是一次冲突：按钮写着「覆盖」，实际效果是**再
 * 弹一次同样的框**。补不到才退回删除——那时至少下一轮会重新确认，而不是拿
 * 一个猜出来的基线去盖。
 */
export async function overwriteDisk(): Promise<SaveState> {
  const target = captureConflictTarget()
  if (!target) return useDocumentStore.getState().saveState
  const { documentId, pj, saveIssue } = target
  let revision = saveIssue.disk?.revision
  if (!revision) {
    // `fetchAutosaveSummary` 自己把失败吞成 null（摘要读不出来 = 磁盘上没有
    // 可比较的东西），所以这里不用再包一层 catch。
    revision = (await fetchAutosaveSummary(documentId, pj))?.revision ?? undefined
    if (!target.current()) return useDocumentStore.getState().saveState
  }
  if (revision) disk.setRevision(documentId, revision)
  else disk.forgetRevision(documentId)
  disk.forgetBaseline(documentId)
  setSaveState('dirty')
  return saveNow()
}

type LocalRecoveryKind = 'local_newer' | 'local_distinct'

/** 内容不同才有恢复价值；时间戳不能证明另一个快照已经安全落盘（#646）。 */
function localRecoveryKind(local: LocalSnapshot | null, diskDoc: ProjectDocument, diskRaw: unknown): LocalRecoveryKind | null {
  if (!local) return null
  const localRaw = local.raw as Record<string, unknown>
  const rawDisk = diskRaw as Record<string, unknown> | null
  if (localRaw.schema === 2 && rawDisk?.schema === 2) {
    // schema 2 两次迁移会生成不同 project/canvas ID 与时间；比较完整原稿，保留所有用户字段。
    return sameRules({ ...localRaw, updatedAt: 0 }, { ...rawDisk, updatedAt: 0 }) ? null : 'local_distinct'
  }
  if (sameRules({ ...local.doc, updatedAt: 0 }, { ...diskDoc, updatedAt: 0 })) return null
  return local.doc.updatedAt > diskDoc.updatedAt ? 'local_newer' : 'local_distinct'
}

/** 载入一份文档的结果；`notice` 是需要用户裁决的那件事（没有则 null） */
export interface LoadedDoc {
  doc: ProjectDocument | null
  notice: DocNotice | null
  /** 没有 doc 时为什么：`missing`（确认过不在了）/ `unavailable`（暂时读不到，文件多半还在）/ `invalid`（读到了但坏）/ `too_new` */
  kind: ProbeResult['kind']
}

/**
 * 一次只读探测的结果（零副作用：不记 revision / 基线，不挪恢复副本，不 `dropRecovery`，不排队写盘）。
 * 选中并且仍有提交权的那一份再交给 `acceptProbe` 落账。
 */
export interface ProbeResult {
  id: string
  kind: 'found' | 'missing' | 'unavailable' | 'invalid' | 'too_new'
  /** 磁盘那一侧的探测原样 */
  disk: AutosaveProbe
  /** 可以打开的那份：磁盘优先；磁盘 missing / unavailable / invalid 时是本机副本 */
  doc: ProjectDocument | null
  from: 'disk' | 'local' | null
  /** 待裁决（不在探测里挪键）：不同内容的本机副本 / 上一轮没裁决完的恢复副本 */
  pendingRecovery: LocalRecoveryKind | 'recovery_slot' | null
  schema?: number
  /**
   * 本机副本（崩溃兜底 / 恢复槽位），**与磁盘探测的结局分开放**：磁盘 `unavailable` / `invalid` 时 `kind` 照实是那个，
   * `doc` 为 null——不能因为手边有副本就把读失败说成「读到了」（那份副本可能比磁盘旧）。只有确认过 404（`missing`）
   * 才自动把它当文档本身。恢复协调把它作为用户明确选择的备选（「打开本机副本」）提供；显式打开最近文档
   * （`probeExplicitOpen`）保持老行为，直接用它。
   */
  local: ProjectDocument | null
}

/**
 * 读文档快照（**只读**）：磁盘是主文档，本机副本是**待裁决的恢复候选**，不再静默取胜。
 *
 * 三条规则（`acceptProbe` 落账时执行）：
 * 1. 磁盘上有 → 打开磁盘那份。本机副本内容不同则挪进恢复槽位交给用户，
 *    不用时间戳猜新旧；内容相同（忽略 updatedAt、JSON 键序）才清冗余副本。
 * 2. 磁盘上没有（404）→ 本机那份就是这个文档本身，直接用，没什么可裁决的。
 * 3. 磁盘 schema 比本构建新 → **不打开**，也不许写。旧构建对新字段的语义一无
 *    所知，"尽力打开"等于用旧规则重写用户的新数据。
 *
 * 探测不碰任何东西，所以恢复协调可以逐个候选地探：没被选中的候选不会产生写入、不会迁移恢复副本。
 */
export async function probeDocument(id: string, pj: string | null, signal?: AbortSignal): Promise<ProbeResult> {
  const disk = await probeAutosave(id, pj, signal)
  // 调用方撤销的是整次打开。不能把取消误当成磁盘不可用又去解析本机兜底副本。
  if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError')
  const localSnapshot = readLocalSnapshot(id)
  const local = localSnapshot?.doc ?? null
  const pending = readRecovery(id)
  if (disk.kind === 'found') {
    const future = futureSchemaOf(disk.doc)
    if (future !== null) {
      return { id, kind: 'too_new', disk, doc: null, from: null, pendingRecovery: null, schema: future, local: null }
    }
    let diskDoc: ProjectDocument | null = null
    try {
      diskDoc = migrateToProject(disk.doc)
    } catch {
      diskDoc = null // 坏正文：当成读不了（下面退本机副本或回 invalid）
    }
    if (diskDoc) {
      // 上一轮没裁决完的恢复副本优先：它一直有效，直到用户处置它
      const pendingRecovery = pending
        ? 'recovery_slot'
        : localRecoveryKind(localSnapshot, diskDoc, disk.doc)
      return { id, kind: 'found', disk, doc: diskDoc, from: 'disk', pendingRecovery, local: local ?? pending }
    }
    // 磁盘上有字节但本构建认不出：当成读不了，有本机副本就用它（与旧 `fetchAutosave` 抛错同一条路）
  }
  // 磁盘 missing / unavailable / invalid（或认不出）：本机那份就是文档本身，没有就是没有
  const fallback = local ?? pending
  // 本机稿本身成了工作副本时，只有这次读到的原文可以由它自己的后续保存接替。
  if (localSnapshot) recoverySources.set(localSnapshot.doc, { id, key: slotKey(id), raw: localSnapshot.bytes })
  // 只有确认过 404 才自动把本机副本当文档本身；读失败（不可用 / 坏）保持磁盘的结局，副本另放
  if (fallback && disk.kind === 'missing') {
    return { id, kind: 'found', disk, doc: fallback, from: 'local', pendingRecovery: null, local: fallback }
  }
  const kind = disk.kind === 'found' ? 'invalid' : disk.kind
  return { id, kind, disk, doc: null, from: null, pendingRecovery: null, local: fallback }
}

/**
 * 接受探测结果：**只在选中且仍有提交权时调**。revision / 基线 / 恢复副本挪动 /
 * 本机副本推回磁盘都在这里。undefined 表示拒绝安装，null 表示已接受且没有待裁决事项。
 * 纠正归属要在最终复核通过之后、按归属安排首次写回之前，同步完成。
 */
export function acceptProbe(
  p: ProbeResult, _pj: string | null, token?: RestoreToken | null, confirmOwner?: () => void,
): DocNotice | null | undefined {
  if (token && !isRestoreTokenCurrent(token)) return undefined
  if (p.from === 'local' && (!p.doc || !isCurrentLocalDraft(p.id, p.doc))) return undefined
  const id = p.id
  if (p.kind === 'too_new') {
    return { kind: 'schema_too_new', docId: id, schema: p.schema ?? 0 }
  }
  if (p.kind !== 'found' || !p.doc) return null
  confirmOwner?.()
  if (p.from === 'disk' && p.disk.kind === 'found') {
    const localSnapshot = readLocalSnapshot(id)
    const pending = readRecovery(id)
    const diskDoc = p.doc
    disk.rememberRevision(id, { revision: p.disk.revision })
    // 读到什么就以什么为基线：之后本标签页的写盘都从这一版往前推进
    if (typeof diskDoc.updatedAt === 'number') disk.setBaseline(id, diskDoc.updatedAt)
    const localKind = localRecoveryKind(localSnapshot, diskDoc, p.disk.doc)
    if (localSnapshot && !localKind) removeMatching(slotKey(id), localSnapshot.bytes)
    let kept = pending
    if (localSnapshot && localKind) {
      const moved = keepRecovery(id, localSnapshot.doc, localSnapshot.bytes)
      if (!moved) {
        // 本机放不下两份。就地审阅，下一笔自动保存仍须先保护它。
        recoverySources.set(localSnapshot.doc, { id, key: slotKey(id), raw: localSnapshot.bytes })
      }
      kept ??= moved ?? localSnapshot.doc
    }
    return kept ? recoveryNotice(id, kept) : null
  }
  // 磁盘上没有 / 读不到：本机那份就是文档本身
  // 只有恢复槽位时也保留它，首次 PUT 失败不能连最后一份一起丢。
  if (p.disk.kind === 'missing') {
    // 确认过磁盘上真的没有（404）：记成「缺席」档，并把本机那份推上去。记在这份排版**原本**属于的项目名下：
    // 只是打开（显式从「最近文档」打开别的项目的）不算带进当前项目
    disk.rememberRevision(id, null)
    const owner = ownerProjectForWrite(id)
    disk.schedule(id, p.doc, owner, { ...captureFigureSnapshotSave(p.doc, owner), documentId: id, loadSeq: useDocumentStore.getState().loadSeq + 1 })
  } else {
    // 读盘失败（不可达 / 5xx / 磁盘上的字节坏了）：**不推**，也不伪造「缺席」——那时我们不知道磁盘上有什么，
    // 一次整份 PUT 就可能盖掉一份从没读过的文档。删掉条目 = 这份文档的磁盘状况我还没确认过，
    // 写之前 ensureDiskKnown 会去确认一次
    disk.forgetRevision(id)
  }
  return null
}

/**
 * 沿用一份已有槽位的身份去装另一份内容之前：把槽位在磁盘上的现状记成基线，
 * 否则第一次自动保存会把「从没读过的磁盘文档」当成外部修改弹冲突。
 * 只记基线，不接收恢复副本（调用方保证这份槽位没有未保存的编辑）。
 */
export async function adoptSlotBaseline(id: string): Promise<void> {
  const p = await probeAutosave(id, currentProjectId())
  if (p.kind === 'found') {
    disk.rememberRevision(id, { revision: p.revision })
    if (typeof (p.doc as { updatedAt?: unknown })?.updatedAt === 'number') {
      disk.setBaseline(id, (p.doc as { updatedAt: number }).updatedAt)
    }
  } else if (p.kind === 'missing') {
    disk.rememberRevision(id, null)
  } else {
    disk.forgetRevision(id)
  }
}

/** 显式打开允许读不到磁盘时使用本机副本。探测本身不改动任一份文档。 */
export async function probeExplicitOpen(id: string, pj: string | null, signal?: AbortSignal): Promise<ProbeResult> {
  const probe = await probeDocument(id, pj, signal)
  // 显式打开最近文档：读盘失败时本机副本就是能给用户的那份（老行为）；恢复协调不走这里
  if (!probe.doc && probe.local && (probe.kind === 'unavailable' || probe.kind === 'invalid')) {
    return { ...probe, kind: 'found', doc: probe.local, from: 'local' }
  }
  return probe
}

/** 已选定槽位的读取。可被另一项选择取代的入口须延至 switchDocument 才落账。 */
export async function readAutosaveDoc(id: string): Promise<LoadedDoc> {
  const pj = currentProjectId()
  const probe = await probeExplicitOpen(id, pj)
  const notice = acceptProbe(probe, pj)
  if (notice === undefined) return { doc: null, notice: null, kind: 'unavailable' }
  return { doc: probe.doc, notice, kind: probe.kind }
}

/**
 * 「这份文档此刻要落盘的是什么」的身份：`buildProject()` 读的每一片（`doc` / `canvases` /
 * `activeCanvasId` / `projectMeta`）加上文档身份（`documentId`）与载入代次（`loadSeq`）。
 * store 的更新都是不可变的，任何一次改动都会换掉其中至少一个引用——比较引用就知道有没有被改过。
 * **`buildProject` 多读一片，这里就要多加一片**（看护：documentStore.test 里重命名项目 / 挪非激活画布那两条）。
 */
const persistedIdentity = (s: DocumentState) =>
  [s.documentId, s.loadSeq, s.doc, s.canvases, s.activeCanvasId, s.projectMeta] as const

function matchesPersistedIdentity(identity: readonly unknown[]): boolean {
  return persistedIdentity(useDocumentStore.getState()).every((v, i) => v === identity[i])
}

/** 跨过整份项目备份后，只有同一次载入、同一份正文才可以继续升级。 */
export function captureDocumentRevision() {
  const owner = captureProjectEpoch(() => gate.gen)
  const identity = persistedIdentity(useDocumentStore.getState())
  return () => owner.still() && !writesBlocked(false) && matchesPersistedIdentity(identity)
}

/* -------------------------------------------------------------------------- */
/*  项目文件绑定（ADR 0096）                                                     */
/* -------------------------------------------------------------------------- */

/** 此刻这个标签页能写回的项目文件；属于别的项目 / 没有绑定 = null */
export function activeProjectFile(): ProjectFileBinding | null {
  return bindingForProject(useDocumentStore.getState().projectFile, currentProjectId())
}

/**
 * 绑定的写入口（state 与本机记录一起改）；`null` = 解绑。`documentId` 给的是
 * **发起保存那一刻**的排版：写盘途中切走了的话，只改那一份的本机记录，不去碰
 * 此刻开着的另一份的 state。
 */
export function setProjectFile(
  binding: ProjectFileBinding | null,
  documentId = useDocumentStore.getState().documentId,
): void {
  const stored = binding ? writeProjectFile(documentId, binding) : null
  if (!binding) forgetProjectFile(documentId)
  if (useDocumentStore.getState().documentId === documentId) {
    useDocumentStore.setState({ projectFile: stored })
  }
}

/**
 * 每份文档在本会话里被**用户**编辑过几次（编辑代次）。与绑定里的 `dirty` 同源：只在
 * `markProjectFileDirty()` 里前进——也就是 `saveState` 推 `dirty` 的那一处（派生同步
 * `applyDerivedUpdate` 不算）外加改排版名。载入 / 换文档 / 重新载入都不是编辑。
 *
 * 项目文件写成之后判「途中改没改过」要比的是**被提交那份文档自己的**代次，不是此刻开着
 * 哪一份（#674 评审第 4 轮），也不能是「要落盘的内容变没变」——派生同步也会改内容，按那个
 * 算的话写的途中来一次元数据同步，圆点就亮了、要求一次多余的保存（评审第 6 轮）。
 */
const editGeneration = new Map<string, number>()
const editGenerationOf = (documentId: string) => editGeneration.get(documentId) ?? 0

/**
 * 用户编辑之后：项目里那份落后了。编辑代次一律前进；绑定没有 / 已经是 dirty 就不再写。
 * **项目文件那根轴的唯一入口**——判「是不是用户编辑」的只有调用它的那两处，这里不再判第二遍。
 *
 * 恢复（`restoreLayoutVersion` 换整份项目）也是一次用户编辑：绑定标脏必须走这里。
 * 只 `setProjectFile({...binding, dirty:true})` 不推进代次的话，写盘途中
 * `projectFileSnapshot()` 看不见这次变化，回来的回执会把 dirty 重置成 false——
 * 磁盘还是恢复前的内容，界面却说「已保存」。
 */
export function markProjectFileDirty(): void {
  if (installedRecovery) installedRecovery.review = undefined
  const s = useDocumentStore.getState()
  editGeneration.set(s.documentId, editGenerationOf(s.documentId) + 1)
  const bindingSession = currentBindingSession()
  if (bindingSession) bindingCoordinator.markEdited(bindingSession)
  // 分叉期间仍计用户编辑，供新副本与已写命名文件比较；原排版的持久绑定留在原状。
  if (isAutosaveSuspendedFor(s.documentId)) return
  const b = s.projectFile
  if (b && !b.dirty) setProjectFile({ ...b, dirty: true })
}

/**
 * 分叉没成、原排版接回自动保存时用：挂起期间用户确实改过（编辑代次已前进），项目文件里那份
 * 就落后了，把**发起分叉那份**的绑定补标为待保存。按 documentId 取绑定——此刻可能已经切到
 * 别的项目 / 排版，`markProjectFileDirty()` 只作用于当前文档；代次在编辑时已经推过，这里不再推。
 */
export function markProjectFileDirtyFor(documentId: string): void {
  const binding = readProjectFile(documentId)
  if (binding && !binding.dirty) setProjectFile({ ...binding, dirty: true }, documentId)
}

/**
 * 「这份排版此刻的样子」的快照令牌：写项目文件前取一个（与 `buildProject()` 同步，同一份），
 * 写成之后问一下——**这份**排版在写的途中又改过的话，项目里那份仍然落后，圆点不能灭；
 * 途中切到别的排版不算改过。
 */
export function projectFileSnapshot(): () => boolean {
  const documentId = useDocumentStore.getState().documentId
  const before = editGenerationOf(documentId)
  return () => editGenerationOf(documentId) !== before
}

/** 打开已有自动保存。仅在确认槽位缺席时返回 missing，调用方才可以用初始模板。 */
export async function loadAutosavedDocument(
  id: string,
): Promise<{ loaded: boolean; kind: ProbeResult['kind']; notice: DocNotice | null }> {
  const owner = captureDocumentLoad()
  const probe = await probeExplicitOpen(id, owner.pj)
  if (!owner.still()) return { loaded: false, kind: 'unavailable', notice: null }
  if (!probe.doc) {
    const kind = probe.kind === 'missing' && hasLocalBody(id) ? 'unavailable' : probe.kind
    return { loaded: false, kind, notice: acceptProbe(probe, owner.pj) ?? null }
  }
  const loaded = await useDocumentStore.getState().switchDocument(probe.doc, id, undefined, {
    autosaveOpen: { probe, pj: owner.pj, stillCurrent: owner.still },
  })
  return loaded
    ? { loaded, kind: 'found', notice: useDocumentStore.getState().docNotice }
    : { loaded, kind: 'unavailable', notice: null }
}

/**
 * 把一份项目文档装进 store —— **不 flush、不写本机副本**。
 *
 * 与 `switchDocument` 的分工：那条是用户动作的入口（会先冲刷旧文档、会立刻
 * 落一次快照进「最近文档」）；这条是"内容换了但会话没换"的装载，恢复、重新
 * 加载、启动恢复都走它。恢复路径**必须**不写本机副本：那个槽位正是待恢复的
 * 那份，写一次就没了。
 */
function applyProject(pd: ProjectDocument, id: string, opts: { dirty: boolean; notice: DocNotice | null }): void {
  const active = pd.canvases.find((c) => c.id === pd.activeCanvasId) ?? pd.canvases[0]
  const state = useDocumentStore.getState()
  beginDocumentLoad(pd, state.loadSeq + 1)
  // 和 switchDocument 一样，一次发布这次载入的内容与保存状态。订阅者可以同步切走或开始下一次编辑。
  window.clearTimeout(savedTimer)
  const change = {
    doc: canvasToDoc(active),
    documentId: id,
    projectMeta: projectMetaOf(pd),
    canvases: pd.canvases,
    activeCanvasId: active.id,
    canvasSessions: {},
    openTabs: restoreTabs(id, pd.canvases, active.id),
    dirty: opts.dirty,
    saveState: opts.dirty ? 'dirty' as const : 'clean' as const,
    saveIssue: null,
    docNotice: opts.notice,
    projectFile: readProjectFile(id),
    loadSeq: state.loadSeq + 1,
    past: [],
    future: [],
    txn: null,
  }
  if (opts.dirty && installedRecovery) installedRecovery.review = persistedIdentity({ ...state, ...change })
  useDocumentStore.setState(change)
}

/** Source-run generations are runtime facts, scoped by project; never inferred from a render refresh. */
const figureRunGenerations = new Map<string, number>()
const figureOwnerGenerations = new Map<string, number>()
const figureOwnerRunKey = (pj: string | null, owner: FigureExecutionOwner) => JSON.stringify([pj, figureExecutionOwnerKey(owner)])
const figureRunKey = (pj: string | null, sourceId: string) => JSON.stringify([pj, sourceId])
const figureRunGeneration = (pj: string | null, sourceId: string) => figureRunGenerations.get(figureRunKey(pj, sourceId)) ?? 0
const invalidatedSnapshotReceipts = new Set<string>()
const invalidatedExecutionReceipts = new Set<string>()
let figureReceiptGeneration = 0
let snapshotLoadSeq = -1
const ensureSnapshotReceiptScope = () => {
  const loadSeq = useDocumentStore.getState().loadSeq
  if (snapshotLoadSeq !== loadSeq) {
    invalidatedSnapshotReceipts.clear()
    invalidatedExecutionReceipts.clear()
    figureReceiptGeneration = 0
    snapshotLoadSeq = loadSeq
  }
}
const invalidatedSnapshotKey = (sourceId: string, receiptId: string) => {
  ensureSnapshotReceiptScope()
  return JSON.stringify([currentProjectId(), sourceId, receiptId])
}
const snapshotReceiptInvalidated = (ref: FigureSnapshot) => {
  ensureSnapshotReceiptScope()
  return invalidatedExecutionReceipts.has(ref.receiptId) ||
    invalidatedSnapshotReceipts.has(invalidatedSnapshotKey(ref.sourceId, ref.receiptId))
}

/** Clear archive references when an edit changes the input they certify. */
function clearChangedDocumentSources(next: FigureDocument, before: FigureDocument, paired = false): void {
  clearChangedChartSources(next, before)
  if (!next.objects.some((o) => o.type === 'panel' && o.figureSnapshot)) return
  const previous = new Map(before.objects.filter((o) => o.type === 'panel').map((o) => [o.id, o]))
  for (const panel of next.objects) {
    if (panel.type !== 'panel' || !panel.figureSnapshot) continue
    const old = previous.get(panel.id)
    const pairedReplacement = paired && panel.figureSnapshot.snapshotId !== old?.figureSnapshot?.snapshotId
    if (!validFigureSnapshot(panel.figureSnapshot, panel.fileId) ||
        (old && !sameFigureInputs(old, panel) && !pairedReplacement) ||
        snapshotReceiptInvalidated(panel.figureSnapshot)) {
      delete panel.figureSnapshot
    }
  }
}

export function captureFigureSnapshotSave(
  document: ProjectDocument,
  pj: string | null = currentProjectId(),
): FigureSnapshotSaveContext {
  const state = useDocumentStore.getState()
  ensureSnapshotReceiptScope()
  const panels = document.canvases.flatMap((c) => c.objects).filter((o) => o.type === 'panel')
  return {
    documentId: state.documentId, loadSeq: state.loadSeq, pj, document,
    pendingRenders: pendingFigureRenders(panels),
    sourceGenerations: new Map(panels.map((p) => [p.fileId, figureRunGeneration(pj, p.fileId)])),
    ownerGenerations: new Map(figureOwnerGenerations),
    receiptGeneration: figureReceiptGeneration,
  }
}

function currentFigureSave({ documentId, loadSeq, pj }: Pick<FigureSnapshotSaveContext, 'documentId' | 'loadSeq' | 'pj'>): boolean {
  const state = useDocumentStore.getState()
  return !writesBlocked(false) && state.documentId === documentId && state.loadSeq === loadSeq &&
    currentProjectId() === pj && (projectOfDoc().id ?? currentProjectId()) === pj
}

// A cold render can outlast both the local and the project debounce. Join
// only the attempt that was running when this edit was queued. Never wait to
// persist edits, replay a script, or keep retrying a storage/validation error.
type MissingSnapshots = NonNullable<WrittenInfo['missingSnapshots']>
interface PairRetry {
  panels: Map<string, PanelObject>
  project: MissingSnapshots['project']
}
const pairRetries = new WeakMap<Promise<boolean>, PairRetry>()

function retryMissingSnapshots(
  context: FigureSnapshotSaveContext,
  missing: MissingSnapshots,
  refs: Record<string, FigureSnapshot>,
): void {
  if (!context.pendingRenders?.size || !currentFigureSave(context)) return
  const { documentId, loadSeq, pj } = context
  const sources = new Set(missing.sources)
  for (const canvas of context.document.canvases) for (const panel of canvas.objects) {
    if (panel.type !== 'panel' || !sources.has(panel.fileId) || refs[panel.id]) continue
    const render = context.pendingRenders.get(panel.id)
    if (!render) continue
    const pending = pairRetries.get(render)
    if (pending) {
      pending.panels.set(panel.id, panel)
      if (missing.project) pending.project = missing.project
      continue
    }
    const fileId = panel.fileId
    const generation = context.sourceGenerations.get(fileId)
    const retry: PairRetry = { panels: new Map([[panel.id, panel]]), project: missing.project }
    pairRetries.set(render, retry)
    void render.then(async (ready) => {
      if (!ready) return
      // A later project write may still be in flight behind the local slot.
      // Observe its outcome before choosing whether the project needs repair.
      await disk.whenIdle()
      if (!currentFigureSave({ documentId, loadSeq, pj }) ||
          figureRunGeneration(pj, fileId) !== generation) return
      const state = useDocumentStore.getState()
      if (state.txn || state.dirty || blocksDiskWrite(state.saveState)) return
      const stillMissing = state.buildProject().canvases.some(c => c.objects.some((object) => {
        const sent = retry.panels.get(object.id)
        return sent && object.type === 'panel' && !object.figureSnapshot && sameFigureInputs(object, sent)
      }))
      if (!stillMissing) return
      if (retry.project) {
        // Saving as a copy or advancing a named file changes its write target.
        // The old attempt has no authority over the replacement.
        const target = activeProjectFile()
        if (!target || target.file !== retry.project.file || target.revision !== retry.project.revision) return
      }
      flushAutosave(false, !!retry.project)
    })
  }
}

/** Merge only the exact sent panel version; a late reply cannot reattach an old execution. */
export function mergeSavedFigureSnapshots(
  context: FigureSnapshotSaveContext,
  refs: Record<string, FigureSnapshot> | undefined,
): void {
  if (refs === undefined || !currentFigureSave(context)) return
  const state = useDocumentStore.getState()
  const sent = new Map(context.document.canvases.flatMap((c) => c.objects)
    .filter((o) => o.type === 'panel').map((p) => [p.id, p]))
  const corrective = new Set<string>()
  const merge = (objects: FigureDocument['objects']) => {
    for (const panel of objects) {
      if (panel.type !== 'panel') continue
      const previous = sent.get(panel.id)
      if (!previous || !sameFigureInputs(panel, previous) ||
          figureRunGeneration(context.pj, panel.fileId) !== context.sourceGenerations.get(panel.fileId)) continue
      const ref = refs[panel.id]
      if (validFigureSnapshot(ref, panel.fileId)) {
        if (ref.executionOwner) {
          const key = figureOwnerRunKey(context.pj, ref.executionOwner)
          if ((figureOwnerGenerations.get(key) ?? 0) !== (context.ownerGenerations?.get(key) ?? 0)) {
            corrective.add(panel.id)
            continue
          }
        }
        if (snapshotReceiptInvalidated(ref)) {
          if ((context.receiptGeneration ?? 0) !== figureReceiptGeneration) corrective.add(panel.id)
          continue
        }
        if (JSON.stringify(panel.figureSnapshot) !== JSON.stringify(ref)) panel.figureSnapshot = { ...ref }
      } else if (panel.figureSnapshot) delete panel.figureSnapshot
    }
  }
  const [doc, docPatches] = produceWithPatches(state.doc, (d) => merge(d.objects))
  const [canvases, canvasPatches] = produceWithPatches(state.canvases, (cs) => {
    for (const canvas of cs) merge(canvas.objects)
  })
  if (docPatches.length || canvasPatches.length) {
    applySavedSources(state, doc, canvases)
  }
  if (corrective.size) {
    // This reply just persisted an execution that was retired while the write was in flight.
    // Keep any newer live ref, but schedule a corrective write through the normal dirty path.
    // The next context carries the current generations, so rejection alone cannot form a loop.
    const current = useDocumentStore.getState()
    const touch = (objects: FigureDocument['objects']) => {
      for (let i = 0; i < objects.length; i++) if (corrective.has(objects[i].id)) objects[i] = { ...objects[i] }
    }
    useDocumentStore.setState({
      doc: produceWithPatches(current.doc, (d) => touch(d.objects))[0],
      canvases: produceWithPatches(current.canvases, (cs) => { for (const c of cs) touch(c.objects) })[0],
    })
  }
}

export function mergeSavedDocumentSources(
  context: FigureSnapshotSaveContext,
  result: { figure_snapshots?: Record<string, FigureSnapshot>; chart_sources?: ChartSourceReceipt[] },
): void {
  mergeSavedFigureSnapshots(context, result.figure_snapshots)
  if (result.chart_sources === undefined || writesBlocked(false) || context.pj !== currentProjectId()) return
  const state = useDocumentStore.getState()
  const { updates } = planSavedChartSources(context, state.buildProject(), {
    pj: projectOfDoc().id ?? currentProjectId(), documentId: state.documentId, loadSeq: state.loadSeq,
  }, result.chart_sources)
  if (!updates.length) return
  const [doc] = produceWithPatches(state.doc, draft => {
    for (const { canvasIndex, objectIndex, source } of updates) {
      if (state.canvases[canvasIndex].id !== state.activeCanvasId) continue
      const panel = draft.objects[objectIndex]
      if (panel.type === 'panel') panel.chartSource = source
    }
  })
  const [canvases] = produceWithPatches(state.canvases, draft => {
    for (const { canvasIndex, objectIndex, source } of updates) {
      if (state.canvases[canvasIndex].id === state.activeCanvasId) continue
      const panel = draft[canvasIndex].objects[objectIndex]
      if (panel.type === 'panel') panel.chartSource = source
    }
  })
  applySavedSources(state, doc, canvases)
}

/** Witnessed execution changes the live document; separately saved disk documents retain their references. */
export function invalidateFigureSnapshots(
  sourceIds: readonly string[],
  pj: string | null = currentProjectId(),
  receiptIds: readonly string[] = [],
  owners: readonly FigureExecutionOwner[] = [],
): void {
  if (pj !== currentProjectId() || writesBlocked(false)) return
  const ids = new Set(sourceIds)
  const receipts = new Set(receiptIds)
  if (!ids.size && !receipts.size && !owners.length) return
  const ownerKeys = new Set(owners.map(figureExecutionOwnerKey))
  for (const owner of owners) {
    const key = figureOwnerRunKey(pj, owner)
    figureOwnerGenerations.set(key, (figureOwnerGenerations.get(key) ?? 0) + 1)
  }
  ensureSnapshotReceiptScope()
  figureReceiptGeneration += 1
  for (const id of ids) figureRunGenerations.set(figureRunKey(pj, id), figureRunGeneration(pj, id) + 1)
  const state = useDocumentStore.getState()
  const matchesSource = (sourceId: string, ref?: FigureSnapshot): boolean => ids.has(sourceId) &&
    (!ref?.executionOwner || !owners.length || ownerKeys.has(figureExecutionOwnerKey(ref.executionOwner)))
  // Undo may later restore a removed object carrying a reference: remember those receipt IDs too.
  const remember = (value: unknown): void => {
    if (!value || typeof value !== 'object') return
    const object = value as Record<string, unknown>
    const ref = (object.figureSnapshot ?? (typeof object.sourceId === 'string' ? object : undefined)) as FigureSnapshot | undefined
    if (ref && validFigureSnapshot(ref, ref.sourceId)) {
      if (matchesSource(ref.sourceId, ref)) invalidatedSnapshotReceipts.add(invalidatedSnapshotKey(ref.sourceId, ref.receiptId))
      if (ref.executionOwner && ownerKeys.has(figureExecutionOwnerKey(ref.executionOwner))) receipts.add(ref.receiptId)
    }
    for (const child of Object.values(object)) remember(child)
  }
  remember([state.doc, state.canvases, state.past, state.future, state.canvasSessions, state.txn])
  for (const receipt of receipts) invalidatedExecutionReceipts.add(receipt)
  const clear = (objects: FigureDocument['objects']) => {
    for (let i = 0; i < objects.length; i++) {
      const panel = objects[i]
      if (panel.type !== 'panel' || (!matchesSource(panel.fileId, panel.figureSnapshot) &&
          !(panel.figureSnapshot && receipts.has(panel.figureSnapshot.receiptId)))) continue
      // Even without a live ref, an in-flight save may have captured the preceding run.
      // Publish a persistent change so a corrective save follows that stale write.
      objects[i] = { ...panel }
      delete (objects[i] as PanelObject).figureSnapshot
    }
  }
  const [doc, docPatches] = produceWithPatches(state.doc, (d) => clear(d.objects))
  const [canvases, canvasPatches] = produceWithPatches(state.canvases, (cs) => {
    for (const canvas of cs) clear(canvas.objects)
  })
  if (docPatches.length || canvasPatches.length) {
    // A rerun affects what this document exports: normal dirty/save scheduling applies,
    // including the bound project file, but execution itself adds no undo entry.
    // Only already-persisted save responses may bypass this via snapshotSeq.
    useDocumentStore.setState({ doc, canvases })
  }
}

/**
 * 外部派生元数据的写入口（Prompt 06）。
 *
 * 「外部」= 磁盘 / registry 说了算的那几个字段（`script` / `cost` /
 * `fileKind` / `pxW`），不是用户在 Tavotto 里做的编辑。调用方（
 * `store/panelSourceSync.ts`）自己算好新的 `doc` 与 `canvases`——**没有算出
 * 差异就不该调这里**：无差异还调一次会白白置 dirty、白白排一次落盘，而那
 * 一次落盘会带上一个新的 `updatedAt` 去和别的标签页抢乐观并发的基线。
 *
 * 三个「不」：不进 `past` / `future`（外部事实不该占用户的撤销步数）、
 * 不清空历史（撤销栈对这个面板的几何仍然有效）、不推 `saveState`。
 * 一个「要」：`derivedSeq` 一定要 +1，自动保存的订阅靠它认出这次变化的性质。
 */
export function applyDerivedUpdate(next: {
  doc?: FigureDocument
  canvases?: CanvasData[]
}): void {
  if (!next.doc && !next.canvases) return
  // 派生同步也要看门：占位文档上落一次派生更新会排队写盘（照样把占位写成了「用户的文档」）
  if (writesBlocked(false)) return
  useDocumentStore.setState((s) => {
    // 派生同步会改 fileKind（runtime ↔ 磁盘原件），项目默认的文字居中跟着重算（ADR 0241 §二）
    const centering = centeringOf(s.projectMeta.textBoxCentering)
    const [doc] = produceWithPatches(next.doc ?? s.doc, (d) => {
      syncProjectCentering(d, centering, bakedFactsOf)
      clearChangedDocumentSources(d, s.doc)
    })
    const [canvases] = produceWithPatches(next.canvases ?? s.canvases, (cs) => {
      for (const canvas of cs) {
        syncProjectCentering(canvas, centering, bakedFactsOf)
        const before = s.canvases.find((c) => c.id === canvas.id)
        if (before) clearChangedDocumentSources(canvasToDoc(canvas), canvasToDoc(before))
      }
    })
    return carryReview(s, { doc, canvases, derivedSeq: s.derivedSeq + 1 })
  })
}

/**
 * 崩溃逃生开关：界面因某个文档反复崩溃时，「刷新」只会把同一份文档再读回来，
 * 用户就此卡死。ErrorBoundary 置上这个一次性标记后刷新 = 这次开空白文档；
 * 磁盘/localStorage 上的文档一个都不删，仍可从「最近文档」取回。
 */
const SKIP_RESTORE_KEY = 'tavotto:skip-restore'

export function requestBlankStart(): void {
  try {
    window.sessionStorage.setItem(SKIP_RESTORE_KEY, '1')
  } catch {
    /* 隐私模式下 sessionStorage 不可用：拿不到逃生标记也不该拦住刷新 */
  }
}

/**
 * 启动恢复（工作台挂载时调）。逻辑在 `documentRestore`（冷启动 / Picker / 重试同一条 `resolveProjectDocument`）；
 * 这里只转发，让现有调用方与用例的入口（`documentStore.restoreSession`）不变。
 *
 * **不静态 / 动态 import `documentRestore`**：它依赖本模块，反过来会把它拉进本模块所在的那个 import 环
 * （`importArchitecture.test`：旧环不扩大）。改成它加载时把自己的实现登记进来——`projectStore` 在应用里
 * 总会加载它；只 import 本模块的用例要自己 `import '@/store/documentRestore'`。
 */
let restoreSessionImpl: (() => Promise<boolean>) | null = null

export function registerRestoreSession(fn: () => Promise<boolean>): void {
  restoreSessionImpl = fn
}

export function restoreSession(): Promise<boolean> {
  if (!restoreSessionImpl) {
    return Promise.reject(new Error('restoreSession: `@/store/documentRestore` 没有加载（它加载时登记实现）'))
  }
  return restoreSessionImpl()
}

/** 一次性的「这次启动开空白」标记：读到就消费掉（StrictMode 第二轮拿到的是同一次启动的共享决定，见 `documentRestore`） */
export function consumeSkipRestoreOnce(): boolean {
  try {
    const skip = window.sessionStorage.getItem(SKIP_RESTORE_KEY) === '1'
    if (skip) window.sessionStorage.removeItem(SKIP_RESTORE_KEY)
    return skip
  } catch {
    return false
  }
}

/** 本机 `currentDoc` 记着的文档 id（恢复前捕获线索用——重置会改写它） */
export const readCurrentDocId = readCurrentId

/** 本机「最近文档」索引刷进 store（启动恢复一开始就做，列表不等文档恢复） */
export function refreshRecentDocsFromIndex(): void {
  useDocumentStore.setState({ recentDocs: readIndex() })
}

/**
 * 恢复协调的安装：把探测选中的那份换进来（`applyProject`，不冲刷、不写本机副本——那个槽位正是待恢复的那份）。
 * 令牌过期 / 占位文档被绕过门改过 → 不装、回 false。装的当下订阅方看到的是真文档（`installingUnderToken`），
 * 落定（`settleRestore`）由调用方紧接着同步做。
 */
export function installRestoredDocument(
  token: RestoreToken,
  pd: ProjectDocument,
  id: string,
  notice: DocNotice | null,
): boolean {
  if (!canCommitRestore(token)) return false
  installingUnderToken = true
  try {
    applyProject(pd, id, { dirty: false, notice })
    // 恢复出来的只会是这个项目自己的排版（候选已按归属验过）：归属钉在这个项目上，本机索引里不知道归属的
    // 那条（升级前的）当场补上（#773）
    docProject = { id: token.pj, name: currentProjectLabel() }
    pendingClaim = null
    if (token.pj) backfillIndexOwner(id, pd, token.pj)
    writeCurrentId(id)
    useDocumentStore.setState({
      recentDocs: readIndex(),
      lastPersisted: readIndex().find((e) => e.id === id)?.savedAt ?? null,
      restoreMetaIssue: null,
    })
    announceDocOpen(id)
  } finally {
    installingUnderToken = false
  }
  const session = currentBindingSession()
  if (session) void bindingCoordinator.read(session).catch(() => {
    if (bindingCoordinator.current(session) && useDocumentStore.getState().documentId === id) {
      useDocumentStore.setState({ restoreMetaIssue: { docId: id, pj: token.pj } })
    }
  })
  return true
}

/** 本机索引里这份排版的归属补成 `pj`（没有这条就补一条）；记着别的项目的不动 */
function backfillIndexOwner(docId: string, pd: ProjectDocument, pj: string): void {
  const index = readIndex()
  const hit = index.find((e) => e.id === docId)
  if (hit && typeof hit.projectId === 'string') return
  const name = currentProjectLabel()
  const entry: RecentDoc = {
    ...(hit ?? { id: docId, name: pd.project.name, savedAt: Date.now() }),
    objects: hit?.objects ?? countObjects(pd),
    canvases: hit?.canvases ?? pd.canvases.length,
    projectId: pj,
    ...(name ? { projectName: name } : {}),
  }
  const kept = writeIndex(hit ? index.map((e) => (e.id === docId ? entry : e)) : [entry, ...index])
  useDocumentStore.setState({ recentDocs: kept })
}

/** 防抖中的那次自动保存（手动保存要先把它取消，否则会多写一遍） */
let autosaveTimer: number | undefined

/**
 * 本机稿的最长等待（`LOCAL_MAX_MS`）：从最早一笔还没写进本机的编辑起算，**不随新编辑顺延**。
 * 任何一次冲刷、载入文档都把它清掉。
 * `localOverdue` = 到点时手势事务还开着：中途坐标不是稿件，等事务结束再写。
 */
let localMaxTimer: number | undefined
let localOverdue = false

function cancelLocalMaxWait(): void {
  window.clearTimeout(localMaxTimer)
  localMaxTimer = undefined
  localOverdue = false
}

function armLocalMaxWait(ms: number): void {
  localMaxTimer = window.setTimeout(() => {
    localMaxTimer = undefined
    const state = useDocumentStore.getState()
    if (state.txn) {
      localOverdue = true
      return
    }
    cancelPendingAutosave()
    flushAutosave(false, false)
  }, ms)
}

function cancelPendingAutosave(): void {
  window.clearTimeout(autosaveTimer)
  autosaveTimer = undefined
}

/**
 * 自动保存被**挂起**的那份文档 id；`null` = 没有。
 *
 * 调用方只有教程（`lib/onboarding/tutorial.ts` 的重置与打开）：后端在重置里清掉磁盘
 * 槽位、换掉项目目录（打开也可能因资源升级换副本），而前端此刻手里还是旧文档——
 * 这个窗口里的任何一次防抖写盘 / 派生同步 / 认领新项目时的那次冲刷
 * （项目重开会推 `registry.changed` / `assets.changed`，它们照样进 `applyDerivedUpdate`）
 * 都会把**拖过 / 改过的旧文档**写回刚清掉的那一格，随后装回来的就是旧的
 * （Windows 桌面腿的 e2e 第一次跑就抓到，mac 上只是时序没撞上）。
 * 挂起期间：防抖不排、`flushAutosave` 不写；`switchDocument` 换到任何文档即恢复。
 */
let autosaveSuspendedFor: string | null = null

/** 把这份文档从自动保存链路上摘下来，直到下一次 `switchDocument`。 */
export function suspendAutosaveFor(id: string): void {
  autosaveSuspendedFor = id
  cancelPendingAutosave()
}

export const isAutosaveSuspendedFor = (id: string): boolean => autosaveSuspendedFor === id

/** 重置 / 打开没做成（锁住 / 失败）、或落地后没换文档时，把文档接回自动保存链路。 */
export function resumeAutosave(): void {
  autosaveSuspendedFor = null
}

/**
 * 应用退出前的冲刷（桌面壳 ⌘Q / 「退出」菜单，`lib/quitGuard.ts`）：与 `beforeunload` 同一笔——
 * 取消防抖、立刻冲刷。返回时本机副本**已经同步写好**（`flushAutosave` 的第一步），磁盘那笔排进了队列；
 * 返回的 promise 在写盘队列排空时落定（写成写不成都落定，结局看 `saveState`）。
 *
 * **没有待写的东西就一个字节都不写**（直接返回）：干净文档退出时多写一笔，会顺带改写项目里那份
 * 和它的 `updatedAt`；引擎已挂时还会留下一份本机副本，下次启动凭空弹恢复。「待写」三样：
 * 防抖计时器在走、项目写入计时器在走（5 s / 30 s）、状态是 dirty / 未落盘（`hasUnsavedWork`）。
 */
export function flushAutosaveBeforeQuit(): Promise<void> {
  const state = useDocumentStore.getState()
  const pending =
    autosaveTimer !== undefined ||
    projectQuietTimer !== undefined ||
    projectMaxTimer !== undefined ||
    state.dirty ||
    hasUnsavedWork(state.saveState)
  if (!pending) return disk.whenIdle()
  cancelPendingAutosave()
  flushAutosave()
  return disk.whenIdle()
}

export function startAutosave(): () => void {
  const onLeave = (e: BeforeUnloadEvent) => {
    // **先读状态再冲刷。** 反过来的话 `flushAutosave()` 会把状态推成
    // `saving`，而 `saving` 属于"有未落盘的工作"——于是一份干干净净的文档
    // 每次刷新都弹一次「确定离开吗」，用户学会的是无脑点确定，那时候真该
    // 拦的那一次也拦不住了。
    const unsaved = hasUnsavedWork(useDocumentStore.getState().saveState)
    // 拦不拦都要冲刷：防抖窗口内的最后一次改动不能丢
    cancelPendingAutosave()
    flushAutosave()
    // 文案由浏览器决定（自定义文案早已被各家忽略），这里只表态要不要拦。
    if (unsaved) {
      e.preventDefault()
      e.returnValue = ''
    }
  }
  const unsubscribe = useDocumentStore.subscribe((state, prev) => {
    // 到点时在等的手势结束了（文档引用可能没变，所以放在下面的早退之前）：下一拍补写，不压在松手的同步路径上
    if (localOverdue && !state.txn) {
      cancelLocalMaxWait()
      armLocalMaxWait(0)
    }
    // `doc` 只是**激活画布**的编辑态。画布列表本身的结构性改动——重命名
    // 非激活画布、删除非激活画布、复制画布、调整画布顺序——只动 `canvases`，
    // 一个字节都不碰 `doc`。只盯 doc 的话这几类改动既不置 dirty 也不排队
    // 落盘，用户做完不再编辑激活画布就关掉应用（非优雅退出时连 beforeunload
    // 的兜底也没有），改动直接没了。
    // `openTabs` 不在此列：它按机器存 localStorage，走 persistTabs()。
    // 整体换文档不是编辑：磁盘恢复根本不该回写（内容就是从那儿读的），
    // 载入 / 切项目那条自己已经显式 flush 过一次了（为了立刻进「最近文档」），
    // 再排一次防抖写只会多一个新的 updatedAt 去和别的标签页抢。
    if (state.loadSeq !== prev.loadSeq || state.snapshotSeq !== prev.snapshotSeq || reviewingDraft(state)) return
    if (state.doc === prev.doc && state.canvases === prev.canvases) return
    // 占位文档的变化不是编辑：写入口都看门，这里再守一道（绕过门的写入也不排队落盘）
    if (isDocumentPlaceholder()) return
    // 外部派生元数据同步（`applyDerivedUpdate`）：内容确实变了、必须落盘，
    // 但它不是用户的编辑。**只有 `saveState` 这一档不推**——`dirty` 照置
    // （字面含义就是"有改动还没写进自动保存"），落盘照排队，写盘失败照报。
    const derived = state.derivedSeq !== prev.derivedSeq
    if (!derived) markProjectFileDirty()
    if (isAutosaveSuspendedFor(state.documentId)) return
    if (!state.dirty) useDocumentStore.setState({ dirty: true })
    // 冲突未决时不覆盖状态：它要用户裁决，被一次编辑顶掉就等于替用户按了
    // 「算了」，而下一次防抖写盘又会去撞同一堵墙。编辑照常进本机副本。
    if (!derived && !blocksDiskWrite(state.saveState)) setSaveState('dirty')
    // 项目文件那根轴只跟用户编辑：派生同步不是用户做的事，圆点不该因它亮起
    // 显式打开的别的项目的排版：真改了一笔才归到这个项目（派生同步不算）
    if (!derived) claimDocumentOnEdit()
    cancelPendingAutosave()
    // 1 s 的这一笔只写本机槽位（`withProject=false`）；项目里那份走自己的 5 s / 30 s 节奏
    // 到点先清句柄：句柄只代表「还挂着没触发」，退出冲刷按它判有没有待写（不清的话存完了仍算待写）
    autosaveTimer = window.setTimeout(() => {
      autosaveTimer = undefined
      flushAutosave(false, false)
    }, DEBOUNCE_MS)
    if (localMaxTimer === undefined && !localOverdue) armLocalMaxWait(LOCAL_MAX_MS)
    noteProjectEdit()
  })
  // 防抖窗口内刷新/关页也不丢最后一次改动
  window.addEventListener('beforeunload', onLeave)
  return () => {
    cancelPendingAutosave()
    cancelLocalMaxWait()
    cancelProjectTimers()
    window.removeEventListener('beforeunload', onLeave)
    unsubscribe()
  }
}

/**
 * 文档里的素材实例：激活画布优先，其次别的画布，只有这一份查找规则。
 * 给定 panelId 时必须仍是同一素材的那个实例；删除 / 换素材后绝不退到另一个副本。
 */
export function findFigurePanel(
  figureId: string,
  panelId?: string,
  origin?: PanelObject['originProject'],
): { panel: PanelObject; canvasId: string } | null {
  const state = useDocumentStore.getState()
  const matches = (o: FigureDocument['objects'][number]): o is PanelObject =>
    o.type === 'panel' && o.fileId === figureId && (panelId === undefined || o.id === panelId) &&
    (!origin || (o.originProject?.sha256 === origin.sha256 &&
      o.originProject.page === origin.page && o.originProject.layer === origin.layer))
  const here = state.doc.objects.find(matches)
  if (here) return { panel: here, canvasId: state.activeCanvasId }
  for (const canvas of state.canvases) {
    if (canvas.id === state.activeCanvasId) continue
    const panel = canvas.objects.find(matches)
    if (panel) return { panel, canvasId: canvas.id }
  }
  return null
}
