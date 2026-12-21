import { create } from 'zustand'
import {
  fetchPanels,
  fetchPanelSourceFacts,
  fetchFigureSnapshotPreview,
  type PanelSourceFacts,
  type PanelInfo,
  type PanelsResponse,
  type UnsupportedAsset,
  type ViewScope,
} from '@/lib/api'
import { currentProjectId } from '@/lib/session'
import { engineTransport } from '@/lib/engineTransport'
import { figureArchiveSourceInput, figureSnapshotSourceKey, type PanelSourceEvidence } from '@/lib/panelSourceEvidence'
import type { PanelObject } from '@/types/document'
import { t } from '@/i18n'

const USED_KEY = 'tavotto.assetUsed'

function readUsed(): Record<string, number> {
  try {
    const raw = localStorage.getItem(USED_KEY)
    const v = raw ? JSON.parse(raw) : null
    return v && typeof v === 'object' ? (v as Record<string, number>) : {}
  } catch {
    return {}
  }
}

/* -------------------------------------------------------------------------- */
/*  并发治理                                                                    */
/*                                                                            */
/*  `load()` 的触发点今天有七个：项目打开、panel.file_changed、               */
/*  registry.changed、assets.changed、手动刷新、RegistryDialog 的操作、        */
/*  SSE 重连恢复。一次统一刷新会连着发 registry.changed + assets.changed 两条  */
/*  事件，所以「同一批事件里被调好几次」是常态而不是异常。                     */
/*                                                                            */
/*  三件事必须挡住：                                                          */
/*                                                                            */
/*   1. **较慢的旧响应覆盖较新的**。判据是请求序号，不是「谁最后返回」——      */
/*      后者恰恰是缺陷本身。序号比 AbortController 稳：被 abort 的请求在       */
/*      jsdom 与真实浏览器里抛的东西不一样，而我们要挡的行为（旧值落地）在     */
/*      两边一模一样。                                                        */
/*   2. **落进另一个项目**。判据是「发请求那一刻这个标签页认领的是哪个项目」，  */
/*      与 documentStore 排队落盘带走 pj 是同一条纪律。`null`（跟随后端默认    */
/*      项目）与某个具体 id 是**两个不同的取值**，不合并：合并的话切项目之后   */
/*      旧项目的素材会落进新项目。                                            */
/*   3. **在途期间发生的改动被合并吞掉**。合并的是「请求」不是「问题」：后来    */
/*      者复用在途那一份，而那一份可能在它的事件发生之前就读完了目录。所以在    */
/*      途期间来的非 force 调用共用一次**补问**（`trailing`），在本次落地之后   */
/*      再发一次。补一次就够——同一批里来多少次都只补这一次。                   */
/*                                                                            */
/*  合并：同项目的在途请求会被后来者复用（`inflight`），一批事件最多两次        */
/*  /api/panels（在途那次 + 一次补问）。但 `force` 永远另起一次——手动刷新按钮   */
/*  要是被一次早就发出的在途请求吞掉，用户按了没反应，而"没反应"正是他按它的     */
/*  原因。                                                                     */
/* -------------------------------------------------------------------------- */

/** 已经发出的请求数；每次请求取一个递增号 */
let seq = 0
/** 已经落地的那次请求的号；比它小的响应一律丢弃 */
let applied = 0
/**
 * 项目代际：`clear()`（切项目）时 +1。发请求那一刻记下，落地时不等就丢——与 `pj` 那道判据
 * 各管一半：`pj` 挡「响应属于别的项目」，代际挡「A → B → A 切回来时，第一次进 A 时发出、
 * 这会儿才到的那份」（它属于 A，却早于这次进入 A 的清空）。
 */
let epoch = 0
/** 最新清单请求与统一刷新各持有自己的忙碌态，旧请求不能替刷新收尾。 */
let loadingRequest: number | null = null
// 交接决定「放哪张图」之前，只等已发起的读取（包括补问 / 手动强制刷新）。
// 不能再调 load() 等待，那会凭空排入下一次补问。
let pending: Promise<PanelsResponse | null> | null = null
export function pendingPanelLoad(): Promise<PanelsResponse | null> | null {
  return pending
}
function trackPanelLoad(request: Promise<PanelsResponse | null>) {
  pending = request
  const release = () => { if (pending === request) pending = null }
  void request.then(release, release)
  return request
}

const refreshHolds = new Set<symbol>()
/** 同项目可复用的在途请求；`force` 不看它，也不写它 */
let inflight: {
  pj: string | null
  promise: Promise<PanelsResponse | null>
  /**
   * 在途期间又来了一次非 force 的 `load()` 时创建：本次落地之后**补跑一次**。
   *
   * 合并仍然成立——在途期间来多少次都只补**这一次**。但补这一次是必须的：
   * 服务端读完目录到响应落地之间还有一段时间，那段时间里发生的改动不在这份
   * 响应里，而 `inflight` 一清就再没有人去问第二遍——那个改动要一直等到下一
   * 条事件、重连或者用户手动刷新才看得见。
   */
  trailing: Promise<PanelsResponse | null> | null
} | null = null

let sourceGeneration = 0
const sourceRequests = new Map<string, { promise: Promise<PanelSourceFacts | null>; controller: AbortController }>()
const archiveRequests = new Map<string, { promise: Promise<boolean>; controller: AbortController }>()
// 归档读取核完整附件，但只保留可用性；串行检查避免同时常驻多份大 SVG。
let archiveTail: Promise<unknown> = Promise.resolve()
function clearSourceRequests(): void {
  sourceGeneration += 1
  for (const request of sourceRequests.values()) request.controller.abort()
  sourceRequests.clear()
  for (const request of archiveRequests.values()) request.controller.abort()
  archiveRequests.clear()
  archiveTail = Promise.resolve()
}

interface AssetState {
  panels: PanelInfo[]
  /** 精确查询的只读事实；与素材清单分开，绝不把让位隐藏的文件加回素材库。 */
  originalSources: Record<string, PanelSourceFacts | null>
  ensureOriginalSource: (id: string) => Promise<PanelSourceFacts | null>
  figureSnapshots: Record<string, boolean>
  ensureFigureSnapshotSource: (panel: PanelObject) => Promise<boolean>
  byId: Record<string, PanelInfo>
  /** 是素材、但用不了的文件（范围之外的 TIFF）：不进 `panels`，素材库如实列出 */
  unsupported: UnsupportedAsset[]
  figuresDir: string
  loading: boolean
  /** 至少成功加载过一次；用来区分「首次加载」与「刷新」两种 loading */
  loaded: boolean
  error: string | null
  /** fileId → 最近一次加入画布的时间戳；「最近使用」排序用，与文件 mtime 是两回事 */
  recentlyUsed: Record<string, number>
  /** 素材区的显示范围（ADR 0184 §三）：只影响显示与计数，`panels` 本身不按它裁 */
  viewScope: ViewScope
  /** 运行了一个脚本：后端加进范围后回的那份（只在同一项目里落地） */
  setViewScope: (scope: ViewScope) => void
  /**
   * 重取素材清单。返回**本次真正生效的**那份响应；被丢弃（旧响应 / 换了项目）
   * 或失败时返回 `null`——调用方据此决定要不要拿它去同步文档里的派生元数据。
   *
   * `force: true` = 绕过合并另起一次（手动刷新）。
   */
  load: (opts?: { force?: boolean }) => Promise<PanelsResponse | null>
  /** 事件驱动的刷新入口：与同一批里的其它调用合并成一次请求 */
  refresh: () => Promise<PanelsResponse | null>
  /** 统一刷新在扫描之前认领忙碌态；返回的释放函数只属于这一项目代际，且可重复调用。 */
  beginRefresh: () => () => void
  markUsed: (id: string) => void
  /**
   * 切项目：清掉属于上一个项目的**全部**清单派生（面板、`unsupported`、目录），并换代——
   * 否则新项目的 `/api/panels` 挂起或失败时，素材库会在 B 下面显示 A 的卡片与「无法使用」
   * 清单（#577）。同一项目内的刷新失败不走这里，照旧保留上一份（#561）。
   * `recentlyUsed` 不清：那是按文件 id 记的本机使用偏好，不是清单数据。
   */
  clear: () => void
}

/** 老后端 / 还没加载：整个文件夹（宁可多显示，不凭空藏图） */
const FOLDER_SCOPE: ViewScope = { mode: 'folder', scripts: [] }

export const useAssetStore = create<AssetState>((set, get) => ({
  panels: [],
  originalSources: {},
  figureSnapshots: {},
  byId: {},
  unsupported: [],
  figuresDir: '',
  loading: false,
  loaded: false,
  error: null,
  recentlyUsed: readUsed(),
  viewScope: FOLDER_SCOPE,
  setViewScope: (viewScope) => set({ viewScope }),

  ensureOriginalSource: (id) => {
    if (get().byId[id] || id.startsWith('runtime:') || engineTransport()) return Promise.resolve(null)
    if (Object.hasOwn(get().originalSources, id)) return Promise.resolve(get().originalSources[id])
    const pending = sourceRequests.get(id)
    if (pending) return pending.promise
    const born = epoch
    const generation = sourceGeneration
    const pj = currentProjectId()
    const controller = new AbortController()
    const current = () => !controller.signal.aborted && born === epoch && generation === sourceGeneration && pj === currentProjectId()
    const promise = fetchPanelSourceFacts(id, pj, controller.signal)
      .then((data) => {
        if (!current()) return null
        if (data.id !== id || !data.original_spec ||
          !['pdf', 'raster', 'svg'].includes(data.kind) ||
          !(data.original_spec.logical_w_mm > 0 && data.original_spec.logical_h_mm > 0)) {
          throw new Error('Invalid exact source facts')
        }
        set((state) => ({ originalSources: { ...state.originalSources, [id]: data } }))
        return data
      })
      .catch(() => {
        if (current()) set((state) => ({ originalSources: { ...state.originalSources, [id]: null } }))
        return null
      })
      .finally(() => { if (sourceRequests.get(id)?.promise === promise) sourceRequests.delete(id) })
    sourceRequests.set(id, { promise, controller })
    return promise
  },

  ensureFigureSnapshotSource: (panel) => {
    const key = figureSnapshotSourceKey(panel)
    const source = figureArchiveSourceInput(panel)
    if (!source || key === null || engineTransport()) return Promise.resolve(false)
    if (Object.hasOwn(get().figureSnapshots, key)) return Promise.resolve(get().figureSnapshots[key])
    const pending = archiveRequests.get(key)
    if (pending) return pending.promise
    const born = epoch
    const generation = sourceGeneration
    const pj = currentProjectId()
    const controller = new AbortController()
    const current = () => born === epoch && generation === sourceGeneration && pj === currentProjectId()
      && !engineTransport() && !controller.signal.aborted
    const input = structuredClone({ id: panel.fileId, ...source })
    const promise = archiveTail.then(async () => {
      if (!current()) return false
      // API 校验完整回显 ref、非空 SVG 和物理尺寸；不从字段存在推断归档有效。
      await fetchFigureSnapshotPreview(input.id, input.patches, input.reference, controller.signal, pj)
      if (!current()) return false
      set(state => ({ figureSnapshots: { ...state.figureSnapshots, [key]: true } }))
      return true
    }).catch(() => {
      if (current()) set(state => ({ figureSnapshots: { ...state.figureSnapshots, [key]: false } }))
      return false
    }).finally(() => { if (archiveRequests.get(key)?.promise === promise) archiveRequests.delete(key) })
    archiveRequests.set(key, { promise, controller })
    archiveTail = promise
    return promise
  },

  load: (opts) => {
    if (!opts?.force && inflight && inflight.pj === currentProjectId()) {
      const cur = inflight
      // **不能直接把在途那份还给调用方**：它可能是在本次事件发生之前就读完
      // 目录的，那份数据里没有刚刚这一下改动。合并的是「请求」，不是「问题」
      // ——本次落地之后补问一遍，同一批里的多个调用共用这同一次补问。
      const started = epoch
      cur.trailing ??= trackPanelLoad(cur.promise.then(() =>
        // 补问期间换了项目：那份清单属于别人的图库，一个字节都不许落地
        epoch === started && currentProjectId() === cur.pj ? get().load() : null,
      ))
      return cur.trailing
    }

    clearSourceRequests()
    set({ originalSources: {}, figureSnapshots: {} })
    const mine = ++seq
    const pj = currentProjectId()
    const born = epoch
    loadingRequest = mine
    set({ loading: true })
    const promise = fetchPanels()
      .then((data) => {
        // 换过项目 = 这份清单属于别人的图库，一个字节都不许落地
        if (pj !== currentProjectId() || born !== epoch) return null
        // 更新的那次已经落地了：旧响应到得再晚也只是历史
        if (mine < applied) return null
        applied = mine
        set({
          panels: data.panels,
          byId: Object.fromEntries(data.panels.map((p) => [p.id, p])),
          unsupported: data.unsupported ?? [],
          figuresDir: data.figures_dir,
          viewScope: data.view_scope ?? FOLDER_SCOPE,
          loaded: true,
          error: null,
        })
        return data
      })
      .catch((err: unknown) => {
        if (pj !== currentProjectId() || born !== epoch || mine < applied) return null
        // 失败也算这一轮的结论。失败前就开始的后台读取无权替用户的刷新报成功，
        // 否则交接会把刷新前的同名旧图当成本次确认的图。
        applied = mine
        // **panels / byId 一个都不清**：后台刷新失败时清空等于让画布上的
        // 面板集体变成「缺失素材」，而磁盘上它们好好的。首次加载失败时
        // `loaded` 仍是 false，界面照旧显示 EmptyState。
        set({ error: err instanceof Error ? err.message : String(err) })
        return null
      })
      .finally(() => {
        if (inflight?.promise === promise) inflight = null
        // 清单请求只释放自己的忙碌态，扫描与后续强制清单仍由统一刷新持有。
        if (loadingRequest === mine) {
          loadingRequest = null
          set({ loading: refreshHolds.size > 0 })
        }
      })

    if (!opts?.force) inflight = { pj, promise, trailing: null }
    return trackPanelLoad(promise)
  },

  refresh: () => get().load(),

  beginRefresh: () => {
    const token = Symbol()
    refreshHolds.add(token)
    set({ loading: true })
    return () => {
      // clear() 丢弃这一代全部 token；旧释放函数在新项目里没有所有权。
      if (!refreshHolds.delete(token)) return
      set({ loading: refreshHolds.size > 0 || loadingRequest !== null })
    }
  },

  clear: () => {
    epoch += 1
    clearSourceRequests()
    inflight = null
    pending = null
    loadingRequest = null
    refreshHolds.clear()
    set({
      panels: [],
      originalSources: {},
      figureSnapshots: {},
      byId: {},
      unsupported: [],
      figuresDir: '',
      viewScope: FOLDER_SCOPE,
      loading: false,
      loaded: false,
      error: null,
    })
  },

  markUsed: (id) =>
    set((s) => {
      const recentlyUsed = { ...s.recentlyUsed, [id]: Date.now() }
      try {
        localStorage.setItem(USED_KEY, JSON.stringify(recentlyUsed))
      } catch {
        /* 存不下就只在本次会话里有效 */
      }
      return { recentlyUsed }
    }),
}))

/**
 * 只给测试用：把模块级的并发账本清零。
 *
 * 它们活得比一次 `useAssetStore.setState()` 长——不清的话，上一个用例留下的
 * `applied` 会让下一个用例的第一次响应被当成「旧响应」丢掉，而那个用例看到的
 * 现象是「明明 resolve 了，store 里什么都没有」。
 */
export function resetAssetLoadBookkeeping(): void {
  clearSourceRequests()
  useAssetStore.setState({ originalSources: {}, figureSnapshots: {} })
  seq = 0
  applied = 0
  pending = null
  inflight = null
  loadingRequest = null
  refreshHolds.clear()
}

/** 默认 HTTP 的只读正证不能成为替代宿主的素材事实。 */
export function originalSourceFacts(id: string): PanelSourceFacts | null {
  return engineTransport() ? null : useAssetStore.getState().originalSources[id] ?? null
}

/** 默认 HTTP 事实不得替另一个宿主回答来源是否存在。 */
export function panelSourceEvidence(): PanelSourceEvidence | undefined {
  if (engineTransport()) return undefined
  const { originalSources, figureSnapshots } = useAssetStore.getState()
  return { originalSources, figureSnapshots }
}

/** 报告准备与资产刷新使用同一代事实；一次旧请求完成不代表新一代已检查。 */
export function captureSourceEvidenceScope(): () => boolean {
  const born = epoch, generation = sourceGeneration, pj = currentProjectId(), host = engineTransport()
  return () => born === epoch && generation === sourceGeneration && pj === currentProjectId() && host === engineTransport()
}

/**
 * 素材库「来源」筛选的选项：素材卡的目录 **加上**「用不了的文件」所在的目录（去重、排序）。
 * 一个子目录里只有范围之外的 TIFF 时它也得选得中——那张清单跟着同一组来源筛选走（Codex #561）。
 */
export const assetFolders = (
  panels: readonly { folder: string }[],
  unsupported: readonly { folder: string }[],
): string[] => [...new Set([...panels, ...unsupported].map((p) => p.folder))].sort()

/**
 * 约定俗成的几个目录有专属显示名；**其余目录一律原样显示**——那是用户自己
 * 起的文件夹名，翻译它只会让人对不上磁盘。
 */
const FOLDER_KEYS: Record<string, string> = {
  '.': 'folderRoot',
  main_text_panels: 'folderMainText',
  supplementary_panels: 'folderSupplementary',
  base: 'folderBase',
}

export const folderLabel = (folder: string): string => {
  const key = FOLDER_KEYS[folder]
  return key ? t(`assets.${key}`, { ns: 'workspace' }) : folder
}
