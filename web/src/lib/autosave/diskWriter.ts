import type { BindingWrite } from '../projectFileCoordinator'
import type { ProjectFileResult } from '../projectFileSession'
/**
 * 磁盘写盘协调器：按文档排队、串行 PUT、乐观并发基线、外部修改基线、写前确认、
 * 队列排空的等待方——「一份文档怎样安全地落到磁盘上」这一整段，从
 * `store/documentStore.ts` 提出来（2026-09-18，审计任务书 PR E 的前端那一半）。
 *
 * **不 import store、不碰 `window` / `localStorage` / 遥测**：它需要向外面要的东西
 * 全部经 `DiskWriterPorts` 递进来（磁盘 API、「这份还是不是当前文档」、状态回写、
 * 本机副本清理、事件与遥测），所以能用假端口 + 手动 gate 逐条量它的时序，不起
 * store。`documentStore` 只负责装配：造一个实例，把 `useDocumentStore` 的读写
 * 包成回调递进来。正文（队列 / 基线 / 写前确认 / 冲突判定）从 store 逐字搬来。
 *
 * 判据的主语（改动前先读）：
 *   * **队列按 documentId**：同一个 id 天然合并成最新一份，不同 id 依次串行 PUT。
 *     单槽变量的话切文档时后来者会顶掉前一个文档排队的那份——那份连本机兜底副本
 *     都还在等写盘成功后才清，顶掉即永久丢失。
 *   * **项目 id 跟着载荷一起排队**：一次写入属于排队那一刻的项目，不属于「socket
 *     打开那一刻碰巧是哪个」。
 *   * **收到 409 基线一个都不推进**：推进等于承认对方那版是我的起点，下一次写就会
 *     把它盖掉。
 */
import { ApiError, REVISION_ABSENT, type PutAutosaveResult, type DiskDocumentSummary } from '@/lib/api'
import type { ProjectLayoutResult, ProjectWriteSpec } from '@/lib/autosaveProject'
import type { ChartSourceReceipt } from '@/lib/chartSourceReceipts'
import type { FigureSnapshotSaveContext } from '@/lib/figureSnapshot'
import type { FigureSnapshot, ProjectDocument } from '@/types/document'

/**
 * 当前文档这一次保存走到了哪一步。
 *
 * ```text
 * clean ──编辑──▶ dirty ──flush──▶ saving ──成功且期间没再编辑──▶ saved ──▶ clean
 *                   ▲                 │                └──期间又编辑了──▶ dirty
 *                   │                 ├──写盘失败──▶ save_error ──重试──▶ saving
 *                   └────编辑─────────┴──409────────▶ conflict ──裁决──▶ dirty/clean
 * ```
 *
 * `saved` 是一个**短暂反馈态**，1.6 秒后自己回到 `clean`；它存在的理由是
 * 「刚刚存好了」和「一直是干净的」对用户是两件事。
 *
 * **「未决的恢复副本」与「那份文档读不了」不在这个枚举里**（Prompt 03 §二
 * 把 `recovery_available` / `read_only` 与它们并列）。理由是它们与保存进度
 * 是**两根互不相干的轴**，塞进同一个枚举两者就会互相顶掉：恢复副本还在本机
 * 躺着，一次成功的自动保存把状态推成 `saved`，横幅就没了，而那份副本一直到
 * 下次启动才再被想起来。它们走 `DocNotice`（在 store 里）。
 */
export type SaveState = 'clean' | 'dirty' | 'saving' | 'saved' | 'save_error' | 'conflict'

/** 保存卡住的原因；`saveState` 说卡在哪一步，它说卡的是什么 */
export interface SaveIssue {
  /**
   * - `io`：写盘本身失败（磁盘满、权限、后端不可达）
   * - `stale`：另一个标签页存了更新的版本（后端 `stale_write`）
   * - `external`：磁盘上那份不是我上次读到/写出的那份（后端 `external_change`）
   * - `recovery`：恢复时还有并发改写，需先另存，再确认保留下来的版本
   */
  kind: 'io' | 'stale' | 'external' | 'recovery'
  docId: string
  /** 磁盘上那份的摘要（`external` / `stale`）；拿不到时为 null */
  disk?: DiskDocumentSummary | null
}

/**
 * 这个状态下**不许碰磁盘**：磁盘上那份不是我以为的那份，得先由用户裁决，
 * 否则每一次防抖自动保存都是一次静默覆盖的尝试。
 */
export const blocksDiskWrite = (state: SaveState) => state === 'conflict'

/**
 * 有没有「还没安全落盘」的工作？关闭保护、切文档提示都问它。
 *
 * `clean` / `saved` 是安全的：磁盘上就是内存里这份。**未决的恢复副本不在
 * 此列**——那份副本本身就在本机磁盘上，关掉窗口它还在，下次打开照样问。
 */
export const hasUnsavedWork = (state: SaveState): boolean =>
  state === 'dirty' || state === 'saving' || state === 'save_error' || state === 'conflict'

export const isStaleWrite = (err: unknown) =>
  err instanceof ApiError && err.status === 409 && err.body.code === 'stale_write'
export const isExternalChange = (err: unknown) =>
  err instanceof ApiError && err.status === 409 && err.body.code === 'external_change'
export const isRecoveryRequired = (err: unknown) =>
  err instanceof ApiError && err.status === 409 && err.body.code === 'document_recovery_required'

export type SaveTrigger = 'manual' | 'autosave'
export type SaveOutcome = 'ok' | 'conflict' | 'failed'

/**
 * 一次正文落盘成功之后，后端对「下次自动恢复信息」（归属 / 上次开着的）的结局，原样转给 `onWritten`：
 * `ok` 已记；`failed` 正文写成了、元数据没记上；`owner_unknown` 项目身份失效没记；`undefined` = 旧后端没说。
 */
export type WrittenMetadata = 'ok' | 'failed' | 'owner_unknown' | undefined

/** `onWritten` 带出去的、**排队那一刻**捕获的写入上下文——回包时不再现问 store / 当前项目 */
export interface WrittenInfo {
  /** 这份正文是替哪个项目写的（排队时的项目，不是回包时碰巧是哪个） */
  pj: string | null
  metadata: WrittenMetadata
  figureSnapshots?: Record<string, FigureSnapshot>
  missingSnapshots?: { sources: string[]; project?: Extract<ProjectLayoutResult, { state: 'saved' }> }
  chartSources?: ChartSourceReceipt[]
  snapshotContext?: FigureSnapshotSaveContext
  bindingWrite?: BindingWrite
  projectFile?: ProjectFileResult
  revision?: string | null
}

/** 协调器要用到的那几条磁盘 API（形状与 `@/lib/api` 同名函数一致，便于直接递真的进来）。 */
export interface DiskApi {
  put: (
    id: string,
    pd: ProjectDocument,
    baseline: number | undefined,
    revision: string | undefined,
    pj: string | null,
    projectWrite?: ProjectWriteSpec,
    bindingWrite?: BindingWrite,
  ) => Promise<Pick<PutAutosaveResult, 'metadata' | 'figure_snapshots' | 'svg_snapshot_warnings' | 'chart_sources' | 'project_layout' | 'project_file'> & {
    saved_at?: number
    revision?: string | null
  }>
  fetch: (id: string, pj: string | null) => Promise<{ revision: string | null } | null>
  fetchSummary: (id: string, pj: string | null) => Promise<DiskDocumentSummary | null>
}

/** 协调器对外面（store / 页面）提的全部要求。 */
export interface DiskWriterPorts {
  captureBinding?: (id: string, pj: string | null, context?: FigureSnapshotSaveContext) => BindingWrite | undefined
  api: DiskApi
  /** 这份还是不是当前文档（冲突挡住排队那份时只挡当前文档的） */
  isCurrent: (id: string) => boolean
  /**
   * 三个回调都按**写的那份文档的 id** 调，不看它是不是当前文档——迟到的结果
   * 不该去改别的文档的状态，这一层判断归端口（store 同时核对文档 id 和载入代次）。
   */
  /** 一次写盘真正开始（当前文档：状态推成 `saving`） */
  onSaving: (id: string, loadSeq?: number) => void
  /**
   * 写盘成功：期间又编辑过就还是 dirty，没编辑过才是"存好了"。`info.pj` 取自**队列项**
   * （排队那一刻的项目），元数据结局取自后端回包；后者是「正文成功但归属 / last 没记上」的唯一信号，
   * 正文 revision 照常推进（不能因元数据失败当正文失败重试）。
   */
  onWritten: (id: string, savedAt: number, info: WrittenInfo) => void
  /** 写盘失败或被 409 挡下；`issue` 为 null = io 失败 */
  onFailed: (id: string, issue: SaveIssue | null, bindingWrite?: BindingWrite, loadSeq?: number) => void
  /** 冲突未决：队列里排着的那份不能继续往磁盘上撞（读的是**此刻**的保存状态） */
  writeBlocked: () => boolean
  /** 写盘成功后仅清掉与落盘快照相同的本机兜底副本（期间可能已换成更新的一版） */
  dropLocalCopy: (id: string, written: ProjectDocument) => void
  /** 遥测：一次写盘的结局 */
  outcome: (trigger: SaveTrigger, outcome: SaveOutcome) => void
  /**
   * 这次 PUT 要不要顺带把工作副本写进项目、写给谁（**真正发请求那一刻**才问：排在前面的那次写成之后绑定的修订号
   * 已经推进）。`null` = 不写。只在排队时标了 `project` 的才问；开关关着时前端从不标，行为与改造前相同。
   */
  projectSpec?: (id: string, pj: string | null) => ProjectWriteSpec | null
  /** 带了 `project_write` 的 PUT 回来后，写进项目的结局（`pj` 是排队那一刻的项目） */
  onProjectLayout?: (
    id: string, pj: string | null, result: ProjectLayoutResult, gen: number | undefined,
    bindingWrite?: BindingWrite, queued?: BindingWrite,
  ) => void
}

/** 「先别写，这是个待裁决的冲突」——走 catch 那条路，不占用 ApiError 的语义 */
export class PendingConflict extends Error {
  issue: SaveIssue
  constructor(issue: SaveIssue) {
    super('pending_conflict')
    this.issue = issue
  }
}

export function conflictIssue(id: string, err: unknown): SaveIssue {
  const body = err instanceof ApiError ? err.body : {}
  const disk = (body.summary as DiskDocumentSummary | undefined) ?? null
  // 后端在 409 体里回了磁盘当下的 hash：显式覆盖拿它当基线，
  // 覆盖前如果又被改了一次，那次仍然会 409。
  const revision = typeof body.revision === 'string' ? body.revision : null
  return {
    kind: isRecoveryRequired(err) ? 'recovery' : isExternalChange(err) ? 'external' : 'stale',
    docId: id,
    disk: disk ?? (revision ? ({ revision } as DiskDocumentSummary) : null),
  }
}

export interface DiskWriter {
  /** 把这一份排进队列（或立刻开始写） */
  schedule: (
    id: string,
    pd: ProjectDocument,
    pj: string | null,
    snapshotContext?: FigureSnapshotSaveContext,
    project?: boolean,
    gen?: number,
  ) => void
  /** 排队和成功写入的代次；旧的在途写入不能替后排快照作证。 */
  writeVersion: (id: string) => { scheduled: number; written: number }
  /** 队列排空（含在途那一次）后 resolve。已经空了就立刻 resolve。 */
  whenIdle: () => Promise<void>
  /** 下一次真正开始的写盘算作手动保存（遥测的 trigger） */
  markManual: () => void
  /** 手动保存没写成任何东西（空文档）时把标志放下 */
  clearManual: () => void
  /** 记下这次读到的磁盘状况；三档的含义见 `diskRevision` 上的表 */
  rememberRevision: (id: string, fetched: { revision: string | null } | null) => void
  /** 本会话确认过这份文档的磁盘状况吗（写前要不要先探一次） */
  knowsRevision: (id: string) => boolean
  setRevision: (id: string, revision: string | null) => void
  forgetRevision: (id: string) => void
  setBaseline: (id: string, updatedAt: number) => void
  forgetBaseline: (id: string) => void
  /** 队列里有没有东西 / 有没有在途的写（只给用例与调试看） */
  readonly busy: boolean
  readonly queued: number
}

/**
 * 同一次载入的连续写共享基线。重新读档、明确覆盖和遗忘版本会另建基线，
 * 让旧队列与迟到的回执只能使用自己那一份。探测到的陌生正文只作冲突证据。
 */
interface WriteBase {
  revision?: string | null
  updatedAt?: number
  unread?: SaveIssue
}

interface PendingWrite {
  pd: ProjectDocument
  pj: string | null
  base: WriteBase
  snapshotContext?: FigureSnapshotSaveContext
  version: number
  project: boolean
  gen?: number
  bindingWrite?: BindingWrite
}

export function createDiskWriter(ports: DiskWriterPorts): DiskWriter {
  let diskBusy = false
  /** 按 documentId 排队：同一个 id 天然合并成最新一份，不同 id 依次串行 PUT。 */
  const diskQueue = new Map<string, PendingWrite>()
  let nextVersion = 0
  const scheduledVersions = new Map<string, number>()
  const writtenVersions = new Map<string, number>()

  /**
   * 乐观并发基线：本标签页最后一次**成功落盘**时那份文档的 updatedAt。
   * 读档时按磁盘上的值初始化，每次 PUT 成功后推进。PUT 带上它，后端发现磁盘
   * 更新（另一个标签页存过）就回 409 stale_write，不整份覆盖。
   *
   * 没有基线（首次写、从没读过盘）时不带，后端也就不校验——那时磁盘上本来就
   * 没有别人的东西可覆盖。收到 409 后基线**故意不推进**：本窗口后续的写盘会
   * 继续 409，而不是转头把对方的版本盖掉。
   *
   * 外部修改基线（R-08）。三种取值**含义各不相同，不许合并**：
   *
   * | 值 | 含义 | 写入时带什么 |
   * | --- | --- | --- |
   * | 内容 hash | 我最后读到/写出的就是这一份 | 那个 hash |
   * | `REVISION_ABSENT` | 我读过，磁盘上没有这份文件 | `absent` 哨兵 |
   * | `null` | 我读过，但**拿不到**内容 hash（旧后端、代理吃了响应头） | 什么都不带 |
   *
   * **条目缺席**是第四种，与上面三种都不同：本会话从没确认过这份文档的磁盘
   * 状况，写之前得先去问一次（`ensureDiskKnown`）。
   *
   * `null` 这一档不是多余的：把它并进「缺席」，`ensureDiskKnown` 每次都会去探，
   * 探到一份「我从没读过的文档」（其实读过，只是没 hash）→ 判成冲突 → 这份文档
   * **永远存不上**；把它并进 `REVISION_ABSENT`，一个明明存在的文件被说成不存在
   * → 后端 409 → 同样永远存不上。两条捷径都通向同一个死结。
   *
   * 与 `diskBaseline` 是**两个维度**而不是同一件事的两种精度：updatedAt 由
   * 文档自己声明，编辑器外的工具改完 `tavottofile/*.json` 往往一动不动；
   * 内容 hash 由字节决定，谁改都瞒不过。所以带得了 hash 就以 hash 为准，
   * 带不了就退回 updatedAt 那条判据——弱一档，但不会把用户锁死。
   */
  const bases = new Map<string, WriteBase>()

  function baseFor(id: string): WriteBase {
    let base = bases.get(id)
    if (!base) {
      base = {}
      bases.set(id, base)
    }
    return base
  }

  function replaceRevision(id: string, revision?: string | null): void {
    bases.set(id, { updatedAt: bases.get(id)?.updatedAt, revision })
  }

  /** 落盘队列空了就通知等待方（saveNow 靠它知道"这次真的写完了"） */
  const idleWaiters: (() => void)[] = []

  /*  「这次写是手动还是自动」在 `saveNow()` 里知道、在 `schedule()` 里用：手动保存
   *  先把标志举起来，下一次真正开始的写盘把它消费掉。写盘排队时标志会落到排队后
   *  开始的那一次上——粗，但它就是那次手动保存推出去的内容。 */
  let manualSavePending = false

  function settleIdle(): void {
    if (diskBusy || diskQueue.size) return
    for (const w of idleWaiters.splice(0)) w()
  }

  function whenIdle(): Promise<void> {
    if (!diskBusy && !diskQueue.size) return Promise.resolve()
    return new Promise<void>((resolve) => idleWaiters.push(resolve))
  }

  function rememberRevision(id: string, fetched: { revision: string | null } | null): void {
    replaceRevision(id, fetched ? fetched.revision || null : REVISION_ABSENT)
  }

  /**
   * 写之前确认磁盘状况**确实是我以为的那样**。
   *
   * 触发条件是「排队时的基线没有 revision 或冲突证据」——也就是本会话从没
   * 确认过它的磁盘状况。这**没有例外**：新建文档、载入画布文件、读盘那次
   * 抛了异常、以及应用启动时那份还没被切换过的初始文档，全都落在这条上。
   * 写一条「只有读盘失败时才确认」的规则更省一次 GET，但那三种情况一样是
   * 手里两个基线都没有，而不带基线的 PUT 后端一律放行——磁盘上要是有一份
   * 我从没读过的文档，这一次 PUT 就把它整份盖掉了。判据留了例外就会从例外
   * 那一侧漏。
   *
   * 代价是每份文档第一次落盘前多一个 GET，之后一次都不多。
   */
  async function ensureDiskKnown(id: string, pj: string | null, base: WriteBase): Promise<SaveIssue | null> {
    if (base.unread) return base.unread
    if (base.revision !== undefined) return null
    // 读失败保持未知并走保存失败；不能用无基线 PUT 代替未读到的正文。
    const probe = await ports.api.fetch(id, pj)
    if (!probe) {
      base.revision = REVISION_ABSENT
      return null
    }
    // 用户尚未采纳这一版。退到后台后，排队的下一笔也不能拿它做 PUT 的基线。
    base.unread = { kind: 'external', docId: id, disk: await ports.api.fetchSummary(id, pj) }
    return base.unread
  }

  function schedule(id: string, pd: ProjectDocument, pj: string | null, snapshotContext?: FigureSnapshotSaveContext, project = false, gen?: number): void {
    const version = ++nextVersion
    scheduledVersions.set(id, version)
    // 同一个 id 合并成最新一份时，「要写进项目」的标记取并集：排在前面那份要写项目、后来的只是本机 1 s 的一笔，
    // 合并后不能把前者想写的那一笔吞掉
    const base = baseFor(id)
    const prior = diskQueue.get(id)
    enqueue(id, {
      pd, pj, base, snapshotContext, version, gen,
      project: project || (prior?.base === base && prior.pj === pj && prior.project),
      bindingWrite: ports.captureBinding?.(id, pj, snapshotContext),
    })
  }

  function enqueue(id: string, write: PendingWrite): void {
    const { pd, pj, base, snapshotContext, version, project, gen, bindingWrite } = write
    if (diskBusy) {
      diskQueue.set(id, write)
      return
    }
    diskBusy = true
    const trigger: SaveTrigger = manualSavePending ? 'manual' : 'autosave'
    manualSavePending = false
    ports.onSaving(id, snapshotContext?.loadSeq)
    void ensureDiskKnown(id, pj, base)
      .then((issue) => {
        if (issue) throw new PendingConflict(issue)
        const spec = project ? (ports.projectSpec?.(id, pj) ?? undefined) : undefined
        const revision = base.revision ?? undefined
        if (bindingWrite) return ports.api.put(id, pd, base.updatedAt, revision, pj, spec, bindingWrite)
        return ports.api.put(id, pd, base.updatedAt, revision, pj, ...(spec ? [spec] : []))
      })
      .then((res) => {
        writtenVersions.set(id, version)
        base.updatedAt = pd.updatedAt
        if (res.revision) base.revision = res.revision
        ports.dropLocalCopy(id, pd)
        ports.onWritten(id, res.saved_at ?? Date.now(), {
          pj,
          metadata: res.metadata,
          ...(bindingWrite ? { bindingWrite, projectFile: res.project_file, revision: res.revision } : {}),
          ...(snapshotContext ? { snapshotContext } : {}),
          ...(res.figure_snapshots !== undefined ? { figureSnapshots: res.figure_snapshots } : {}),
          ...(Array.isArray(res.svg_snapshot_warnings) && res.svg_snapshot_warnings.length ? {
            missingSnapshots: {
              sources: res.svg_snapshot_warnings,
              ...(res.project_layout?.state === 'saved' ? { project: res.project_layout } : {}),
            },
          } : {}),
          ...(res.chart_sources !== undefined ? { chartSources: res.chart_sources } : {}),
        })
        ports.outcome(trigger, 'ok')
        if (res.project_layout) {
          if (bindingWrite) ports.onProjectLayout?.(id, pj, res.project_layout, gen, bindingWrite, diskQueue.get(id)?.bindingWrite)
          else ports.onProjectLayout?.(id, pj, res.project_layout, gen)
        }
      })
      .catch((err: unknown) => {
        // 磁盘写失败（含被 409 挡下的过期写）：本机副本仍在（flush 时已写，
        // 这里绝不清）。**基线一个都不推进**——推进等于承认对方那版是我的起点，
        // 下一次写就会把它盖掉。
        const conflict =
          err instanceof PendingConflict
            ? err.issue
            : isStaleWrite(err) || isExternalChange(err) || isRecoveryRequired(err)
              ? conflictIssue(id, err)
              : null
        // 旧文档在请求期间可能已切走，此时前台不再显示它的冲突。
        // 本机副本还在，丢弃同一基线上待发的写。新载入的排版和其它文档照常排空。
        if (conflict && diskQueue.get(id)?.base === base) diskQueue.delete(id)
        ports.outcome(trigger, conflict ? 'conflict' : 'failed')
        ports.onFailed(id, conflict, bindingWrite, snapshotContext?.loadSeq)
      })
      .finally(() => {
        diskBusy = false
        // 先出队再递归，队列里不会留下已经在写的那一份（不然同一 id 自己排自己）
        for (const [qid, queued] of diskQueue) {
          diskQueue.delete(qid)
          // 冲突挡住之后，队列里排着的**当前文档**那份不能继续往磁盘上撞：它的
          // 内容已经在本机副本里，等用户裁决完再写。只跳过它——排在后面的别的
          // 文档照写，否则它们没人处理、等待方也一直醒不来（#411）。
          if (ports.writeBlocked() && ports.isCurrent(qid)) continue
          enqueue(qid, queued)
          return
        }
        settleIdle()
      })
  }

  return {
    schedule,
    writeVersion: (id) => ({ scheduled: scheduledVersions.get(id) ?? 0, written: writtenVersions.get(id) ?? 0 }),
    whenIdle,
    markManual: () => {
      manualSavePending = true
    },
    clearManual: () => {
      manualSavePending = false
    },
    rememberRevision,
    knowsRevision: (id) => bases.get(id)?.revision !== undefined,
    setRevision: replaceRevision,
    forgetRevision: (id) => replaceRevision(id),
    setBaseline: (id, updatedAt) => {
      baseFor(id).updatedAt = updatedAt
    },
    forgetBaseline: (id) => {
      delete baseFor(id).updatedAt
    },
    get busy() {
      return diskBusy
    },
    get queued() {
      return diskQueue.size
    },
  }
}
