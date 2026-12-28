import { create } from 'zustand'
import { blobToBase64, prepareAttachment } from '@/lib/aiAttachments'
import {
  ApiError,
  aiDataFigureCommit,
  aiDataFigureDiscard,
  aiDataThumbnailFacts,
  aiDataProgressCancel,
  aiDataFigureLook,
  aiDataFigurePropose,
  type AiDataLookResult,
  type AiDataDropped,
  type AiDataPreparedInfo,
  aiDataChoiceGet,
  aiDataChoiceSet,
  aiDataFilesAll,
  aiDataLinkDelete,
  aiDataLinkSet,
  DATA_LINK_MOUNT,
  isLinkedDataPath,
  type DataLinkStatus,
  aiDataUnderstanding,
  aiDataOverview,
  backendErrorMsg,
  isDefiniteRunFailure,
  type AiDataCommitResult,
  type AiDataFigureStyle,
  type AiDataPurpose,
  type AiDataFileEntry,
  type AiDataGroupLevels,
  type AiDataOverview,
  type AiDataUnderstanding,
  type AiDataUnderstandingChoice,
  type AiDataWide,
  type AiDataReading,
} from '@/lib/api'
import { setCanvasCovered } from '@/store/canvasCover'
import { runExclusive } from '@/lib/dataCommitQueue'
import { isCommitInProgress, pollCommit } from '@/lib/dataCommitPoll'
import { currentProjectId } from '@/lib/session'
import { candidateIdentity, candidatesFromResponse, sameDrawing, groupLevelsFromResponse, headerRowFromResponse, mixedFromResponse, rolesFromResponse, sourcesFromResponse, unitsRowFromResponse, type Candidate, type GroupSource, type ColumnRoles, type MixedColumn, type ThumbState } from '@/lib/dataFigureAdapter'
import { MERGE_FAILURE_CODES, fileRows, hasNumericColumn, headerKey, headerKeyPath, headerRowsFor, isStaleProposeCode, mergeTablesFor, sameTable, tableKey, type CellMode, type TableRef } from '@/lib/dataFigure'
import { SUGGEST_KEYS, diffSuggestion, patchOf, suggestionFrom, type Suggestion, type SuggestionDiff } from '@/lib/dataUnderstanding'
import { fontRangeOf, sameDraftBinding } from '@/lib/dataFigureSpec'
import { makeOrigin } from '@/lib/dataFigureOrigin'
import { useFigureOriginStore } from '@/store/figureOriginStore'
import type { SignifAnswer } from '@/lib/signif'
import type { DocumentProfile } from '@/types/document'
import { msg, type UiMessage } from '@/i18n'

/**
 * 「从数据到图」的页面状态（ADR 0178，实验开关 `ai.taf.enabled` 后面）。
 *
 * 结构：左栏「数据」抽屉里点一个文件 = 在画布标签栏开一个**临时标签**（`draftOpen`，激活时 `draftActive`）。它不是画布：
 * 不在 `documentStore.openTabs` 里、不进项目文件、不进导出、撤销栈不记——整个状态就在这个 store 里，关掉即没。
 * 点文件那一刻就读表并出候选（没有「开始」按钮）；后端要问的选择题一律先用默认答案（「不确定」/ 推荐列、非数字格不画、猜到的表头行），
 * 不再打断。点一张候选 = 出图，出完临时标签原地变成正式的图（走现有「打开并运行」），再给一枚「换个画法」的胶囊。
 *
 * 规矩同其它会在项目之间存活的 store：
 *
 *  - **项目代际**：`clear()`（换项目，`projectStore.resetForNewProject` 调）把 `epoch` 加一，在飞的请求回来时对不上就丢；
 *  - **发起那一刻的项目**：每个请求都带 `currentProjectId()` 的快照（`pj`），不跟着此刻的项目走；缩略图地址同样带它；
 *  - **请求序号**：清单、每张表的概览、出备选、提交各一个序号，回来时不是最新一次就丢；
 *  - 失败不清空已有内容；事实在后端：这里不编造读取进度 / 步骤，只把后端的话原样放进状态。
 *
 * 键一律是 `tableKey({path, sheet})`（项目相对路径 + 工作表名的结构化键），不用文件名。
 */

export type FilesState =
  | { status: 'idle' }
  | { status: 'loading'; entries: AiDataFileEntry[] | null }
  | { status: 'ready'; entries: AiDataFileEntry[]; truncated: boolean }
  | { status: 'error'; entries: AiDataFileEntry[] | null; error: UiMessage | null }

export type OverviewState =
  | { status: 'loading'; data: AiDataOverview | null }
  | { status: 'ready'; data: AiDataOverview }
  | { status: 'error'; data: AiDataOverview | null; error: UiMessage | null }

export type { Candidate }

/** 提交之后要让用户知道的一件事（不是失败：图已经画出来了）：核对没有「已核对」 */
export interface DrawNotes {
  /** 没有「已核对」：`unverifiable` = 这类图没法逐项核对；`unknown` = 核对没能完成 / 没给结论。只有明确的 verified 才是 null——绝不把缺失写成已核对 */
  check: 'unverifiable' | 'unknown' | null
}

export type ProblemKind =
  /** 提交没成、图没画出来：一句话 + 「再试一次」 */
  | { kind: 'commit'; error: UiMessage | null; retryable: boolean }
  /** 画出来的数据与文件对不上：脚本已经落盘 */
  | { kind: 'mismatch'; script: string }
  /** 画是画了，但项目文件夹写不进（只读等）：说清并给能走的路 */
  | { kind: 'unwritable'; error: UiMessage }

/**
 * 临时标签里这份数据此刻在哪一步：
 *  - `reading` 读表中；`unreadable` 不是表格；`text` 全是文字、没有能画的数字；`pickrow` 表头行没认出来、要用户点一行；`pickblock` 一张工作表里放着几块数据、要用户挑一块；`pickregion` 工作表认不出表头、要用户框选一块
 *  - `loading` 候选还在出；`ready` 候选好了；`nothing` 后端说这张表画不出；`failed` 出候选这一步没成
 *  - `cancelled` 大文件读到一半用户点了「取消」：后端真的停了读表（协作式取消），回到可以重读 / 换文件的状态（见 `cancelRead`）
 */
export type DraftPhase = 'idle' | 'reading' | 'cancelled' | 'unreadable' | 'text' | 'pickrow' | 'pickblock' | 'pickregion' | 'loading' | 'ready' | 'nothing' | 'failed' | 'mergeFailed'

/** 这次画图用到的、数值列里混着文字的列（后端 `mixed_cells`）：默认「不画这几行」，右栏可改成「只用里面的数字」；多列时 `mode` 是它们共用的处理方式 */
export interface MixedInfo {
  columns: MixedColumn[]
  mode: CellMode
}

/** 右栏三个下拉的角色 */
export type RoleKey = 'x' | 'y' | 'group' | 'color'

/** 「需要你确认」两项对应的 `answers` 键：只有用户点击才写；模型的建议（`SUGGEST_KEYS`）不含它们 */
/** 照着画的参考图：只留名字、小缩略图与图里的子图数，图本身用完就丢 */
export interface ReferenceImage {
  name: string
  image: string
  panels: number
}
export type ReferenceState = 'reading' | 'no_connection' | 'no_vision' | 'unreadable' | 'failed'
export type ConfirmKey = 'error' | 'design' | 'purpose'

/** 刚画出来的那张图：画布上的「换个画法」胶囊认它（只在这一次会话里，不持久化） */
export interface FreshFigure {
  file: TableRef
  /** 打开新图那一刻激活的画布（新图还没放上去时它还是旧的那张） */
  from: string | null
  /** 新图所在的画布；新图放上去、激活的画布变了之后才认下（`adoptFresh`），胶囊只在这张画布上出现；还没认下是 null */
  canvasId: string | null
}

/**
 * 这个 store 要借用的「项目 / 编辑器」那一头的几件事。**不在这里 import 它们**：`projectStore` 在换项目时要调本 store 的 `clear()`，
 * 本 store 再反过来 import `liveSync` / `projectStore` 就是一个环（`importArchitecture` 门禁）。由 `lib/dataFigureHost.ts` 在数据页挂上时注册
 * （和 `prepEnterEdit` 的持有者同一个办法）。没注册 = 什么都不做、项目可写性未知。
 */
export interface DataFigureHost {
  /** 打开左栏「数据」抽屉（首页左卡进项目后用） */
  openDrawer: () => void
  /** 把项目刷新到新脚本已经在的状态，然后用「打开并运行」那条现有路径进编辑器（准备会话检查 → 运行 → 放进画布进单图快速编辑） */
  openScript: (script: string, still: () => boolean) => Promise<void>
  /** 项目文件夹可不可写（后端给的 `writable`）；不知道回 undefined */
  projectWritable: () => boolean | undefined
  /** 此刻激活的画布 id（打开新图之后记下来，给「换个画法」胶囊认） */
  activeCanvasId: () => string | null
  /** 浮动通知（胶囊）里说一句话：没有按钮 */
  notify: (message: UiMessage) => void
  /** 「已在新画布里打开 · 撤销」那条说明不再有意义（用户回去换画法了）：清掉 */
  dismissAddedNote: () => void
  /** 此刻激活画布的规范绑定（`doc.profile` 的深拷贝；没绑定 = null）。草稿第一次出候选时取一次，之后草稿自己持有。没注册 = null */
  canvasBinding?: () => DocumentProfile | null
  /** 绑定 → 随请求发给后端的那份已解析规范（`resolveStyleSpec(binding, 清单).profile`）。没注册 = 不带规范 */
  resolveSpec?: (binding: DocumentProfile) => Record<string, unknown> | null
  /** 图画好、要进编辑器那一刻：让新图落的那张画布带上同一份绑定（见 `lib/dataFigureInherit`）；返回收手函数。没注册 = 什么都不做 */
  armInherit?: (binding: DocumentProfile, still: () => boolean) => () => void
}
const defaultHost: DataFigureHost = { openDrawer: () => {}, openScript: async (_script, _still) => {}, projectWritable: () => undefined, activeCanvasId: () => null, notify: () => {}, dismissAddedNote: () => {} }
let host: DataFigureHost = defaultHost
export const configureDataFigureHost = (h: DataFigureHost): void => {
  host = h
}

interface DataFigureStore {
  /** 画布标签栏里有这个临时标签 */
  draftOpen: boolean
  /** 临时标签此刻是激活的（画布内容区显示的是这份数据，不是画布） */
  draftActive: boolean
  /**
   * 这份草稿是助手对话里哪一次交接出的（`previewFromAssistant` 的 `key`）；null = 数据页自己开的。对话里那张备选卡片只在它等于自己的 key、
   * 且表还是同一份时才是活的（数据页换了文件 = 卡片退成静态摘要）。临时标签没打开时（`draftOpen` 假）这份草稿是「安静」的：
   * 不起「读懂数据」（它会发文字样本与数值范围，超出对话里「只看文件名、列名、列类型」那句话）、没成的结局不把画布换成草稿页
   */
  chatKey: string | null
  files: FilesState
  /** 项目关联的外部数据文件夹的状态（随清单一起读到；没读过 / 老后端 = null） */
  link: DataLinkStatus | null
  /** 关联文件夹每换一次（更换 / 断开）换一个新值：别的数据 store 据此丢掉按 `@data/…` 路径记着的东西（同名文件已经是另一份数据） */
  linkGen: number
  /** 更换 / 断开的请求已经发出、还没回来：后端可能已经换了，`linkGen` 还没变。这段时间里旧清单上的 `@data/…` 不能再起新动作 */
  linkChanging: boolean
  /** 关联（或更换）外部数据文件夹，留在当前项目；成功后重读清单。失败抛 `ApiError`（调用方把它说出口） */
  linkFolder: (path: string) => Promise<void>
  /** 断开关联（只删记录）并重读清单 */
  unlinkFolder: () => Promise<void>
  /** 用户点中的那一张表 */
  selected: TableRef | null
  /** 「合画一张」：几份表合进同一张图（`selected` 是其中第一份，数据条 / 概览认它）；单份流程是 null。只由 `selectGroup` 设，`select` / `closeDraft` / `clear` 复位 */
  group: TableRef[] | null
  /** 合画响应里每份文件的显示名与表头行 / 单位行（数据条的文件切换标签用）；单份是 null */
  sources: GroupSource[] | null
  /** 合并标签里的概览失效代数：磁盘事件（`invalidateFiles`）之后加一，数据条据此重读当前显示的文件 */
  overviewGen: number
  /** 每张表（含重读后的）概览；键 = `tableKey` + 表头行 */
  overviews: Record<string, OverviewState>
  /** 用户指了「哪一行是每列的名字」的文件：`headerKey` → 物理行号；出图时带上 `header_rows`（`headerRowsFor`） */
  headerRows: Record<string, number>
  /** 其中**AI 建议**写进 `headerRows` 的那几条（路径 → AI 给的行号）：用户自己点选（`setHeaderRow`）就从这里删掉，那一条算用户的；换 AI 重跑时只回退仍等于这里记的值的（#2232） */
  autoHeaderRows: Record<string, number>
  /** 用户在右栏改过的东西（`y` / `x` / `group` 的列名或 `none`、`cells`），重新出候选时原样带上；后端不再提问，没改的用它自己的默认 */
  answers: Record<string, unknown>
  /** 有非数字格时的处理方式（右栏的下拉），来自响应的 `mixed_cells` */
  mixed: MixedInfo | null
  /** 这次用了哪几列、每个角色可换成哪些列（右栏的下拉），来自响应的 `roles`；重新出候选期间保持上一次的，下拉不卸载 */
  roles: ColumnRoles | null
  /** 响应的 `group_levels`：被点名的分组列水平很多时的子集 / 被拒说明（右栏「显示」那一行与图下的句子读它）；没有 = null。用户选的水平放在 `answers.group_keep`，不在这里 */
  groupLevels: AiDataGroupLevels | null
  /** 这次实际用的表头物理行号（响应的 `header_row`；XLSX / 还没出 = null） */
  headerRowUsed: number | null
  /** 表头后紧跟的是单位行（`headerRowUsed + 1`），数据条里置灰 */
  unitsRow: boolean
  /** 每张候选缩略图各自的就绪状态；`failed` 的静默去掉 */
  thumbs: Record<string, ThumbState>
  /** 画好的缩略图里还有字形画不出的文字（会显示成方框）的候选 id：图下写一句话；没查到 / 没有 = 不在里面 */
  glyphGaps: Record<string, boolean>
  phase: DraftPhase
  /** 候选（同一个会话的一组） */
  session: string | null
  candidates: Candidate[]
  /** 后端说画不出的原因码 */
  nothingReasons: string[]
  /** `too_few_points` 的行数（响应 `params.n`）；别的原因 / 没有 = null */
  nothingN: number | null
  /** `nothing` 响应里 `params.max`（`rank_too_many_labels`：一张图放得下的名字个数上限）；没有 = null */
  nothingMax: number | null
  /** 点名的横轴（`answers.x`，含 AI 建议）没被采用的说明（响应 `dropped[]` 里的 `x_not_usable`）：依据那一行 / 没有可画的那句话接着写 */
  xNotes: { column: string; why: 'id_like' | 'single_valued' }[]
  /** 出候选失败时后端说过的话（没有就只有标题那一句） */
  error: UiMessage | null
  /** `failed` 时后端的稳定码（没有 = 不是 HTTP 错误 / 码没传）：备选区据此区分「数据本身读不成」与别的失败 */
  errorCode: string | null
  /** 正在出图的那一张候选 */
  drawingId: string | null
  /** 出图没成的结局（出图成功就直接进编辑器；没画出来的行 / 没法核对这类话走浮动通知，不留在临时标签里） */
  problem: ProblemKind | null
  fresh: FreshFigure | null
  /** 「读懂数据」后台任务还在跑（右栏标题行一行灰字）；`failed` / `off` / 超时 / 出结果都回到 false，界面与没有这个功能时一样 */
  understanding: boolean
  /**
   * 「读懂数据」刚给出结论（12-07 用户：AI 参与的那几秒没有任何提示）：`applied` = 按 AI 的分析改了画法；`confirmed` = AI 看过、此刻的画法不用改。
   * 主图上方显示一行，约 5 秒后自己回到 null；换文件 / 取消 / 关掉临时标签时清掉。用户动过下拉（出「试试建议」胶囊）时不设
   */
  aiOutcome: 'applied' | 'confirmed' | null
  /**
   * 「读懂数据」判这份文件「写脚本能得到更深结果」（`script.recommended`）时置为那份文件的路径，只在单份流程里置；
   * 没有界面读它——`dataPrepareStore` 订阅它来自动启动整理（ADR 0215 修订 2026-12-07）
   */
  scriptHint: string | null
  /** 这一轮里「读懂数据」真的起过（响应里的 `understanding` 不是 `off`）：数据页右栏据此把隐私说明显示一次；只由 `trackUnderstanding` 置位，换项目 / 清空时回到 false */
  understandingSent: boolean
  /** 模型建议与此刻的映射不同、但用户已经动过下拉（或正在出图）没有自动套用：右栏标题行的胶囊；点一下才套用，不点就是忽略 */
  suggestion: Suggestion | null
  /** 「读懂数据」自动套用写进 `answers` 的那些键（含 `x_measure`）和值：不算用户动过下拉；用户自己改了那一项就从这里去掉 */
  autoPicks: Record<string, unknown>

  /** 后端说「读懂数据」此刻有没有可用的连接（`/api/ai/data-files` 的 `understanding_available`，随清单取）；null = 还没取到 / 旧后端没有这个字段（前端退回 `hasUsableAi`） */
  understandingAvailable: boolean | null
  /** 「读懂数据」用哪个 AI：后端给的整个对象（随清单 / 轻量 GET / 用户的选择回来；`understandingAvailable` 由它派生：`state === 'on'`）。null = 还没取到 / 旧后端没有这个对象（界面退回 `understandingAvailable`） */
  understandingChoice: AiDataUnderstandingChoice | null
  /** 用户在图标的列表里选了「自动 / 不用 AI 分析 / 某个连接」：失败（指定的连接此刻用不了等）抛出，调用方回退并说一句；成功后 `off` 停掉在途的读懂数据（已填好的列角色保持原样），换了实际在用的连接就对当前这份重跑一次 */
  setUnderstandingChoice: (body: { mode: 'auto' | 'off' } | { mode: 'connection'; connection: string } | { prepare: boolean }) => Promise<void>
  /** 轻量重取（`GET /api/ai/data-understanding`）：连接状态变化 / 打开列表时；请求序号保证后发先到不会被旧的盖掉 */
  refreshUnderstandingChoice: () => Promise<void>
  /** 观察到过「读懂数据不可用」且连上之后还没因此重跑过：宿主（`useConnectAiWatch`，生命周期覆盖抽屉与草稿）重新挂上时据此补跑；记在 store 里而不是组件 ref */
  sawUnavailable: boolean
  /** 宿主汇报此刻「读懂数据」是否不可用：不可用 → 记下；从不可用变为可用 → 对当前数据重跑一次（`rerunForConnection` 自己拦「动过下拉 / 出图中」） */
  noteUnavailable: (unavailable: boolean) => void
  /**
   * 首页左卡进项目之后：开「数据」抽屉；只有一个可读文件就直接开它的临时标签。`openFirst`（新手引导收尾「选择数据文件夹」，
   * ADR 0229）：有几张表都直接开第一张（清单的顺序，与抽屉里看到的一致），新用户不停在空画布上
   */
  enter: (opts?: { openFirst?: boolean }) => void
  loadFiles: () => Promise<void>
  /** 项目刷新 / 磁盘变化时：清单读过就重读（外部加了数据文件，入口要能出现）；没读过（开关关着）什么都不做 */
  invalidateFiles: () => void
  /** 点一个数据文件：开（或复用）临时标签，读表并出候选 */
  select: (ref: TableRef) => void
  /**
   * 助手面板「在数据页打开」（ADR 0236 第 3b 期）：打开左栏数据抽屉，按助手交来的表开草稿，横轴 / 纵轴 / 分组按用户在助手里说的话
   * （引擎按词选定的列）先填好再出候选——等同用户自己在右栏选了这几列。**只认 `x` / `y` / `group`**：确认题（`ConfirmKey`）不经这里，只由用户在右栏点。
   */
  openFromAssistant: (ref: TableRef, picks: Record<string, unknown>) => void
  /**
   * 助手对话里的交接直接出备选（ADR 0236 §三，用户 2026-12-09「把结果的几个备选直接在对话框内用卡片的形式展示出来」）：与 `openFromAssistant`
   * 同一份状态、同一条出备选 / 确认 / 新建的路，只是**不开抽屉、不翻临时标签**。同一个 `key` 只出一次（轮询重复送达 / 重挂载不重出）；
   * 数据页正在出图时什么都不做（返回 false，卡片退成「在数据页打开」）
   */
  previewFromAssistant: (ref: TableRef, picks: Record<string, unknown>, key: string) => boolean
  /** 对话卡片的「在数据页调整」：这份安静的草稿翻到数据页上（抽屉 + 临时标签），状态原样不动 */
  showChatDraft: () => void
  /** 「合画一张」：开临时标签、把这几份（≥ 2）一起交给后端出候选 */
  selectGroup: (refs: TableRef[]) => void
  /** 合画数据条切到某个文件：这份的概览还没读（或表头行换了、键变了）才读，读过的不重读 */
  ensureOverview: (ref: TableRef) => void
  /** 关临时标签（出图中只是收起，画完照样打开） */
  closeDraft: () => void
  activateDraft: () => void
  /** 切到真画布标签：临时标签留在标签栏里，只是不再激活 */
  deactivateDraft: () => void
  setHeaderRow: (path: string, sheet: string | null, line: number, region?: string) => void
  setMixedMode: (mode: CellMode) => void
  /** 右栏换了某个角色的列（`value` = 列名；`'none'` = 不要横轴 / 不分组）：带着它重新出候选 */
  setRole: (key: RoleKey, value: string) => void
  /** 右栏纵轴多选：按点选顺序的列名（排序点图按第一列排）。只有一列时与单选完全相同（`answers.y` 是字符串）；多列是数组，换横轴 / 去掉横轴等联动与 `setRole('y', …)` 同一处 */
  setY: (names: string[]) => void
  /** 右栏「显示」：换成这几个水平（分组子集 1–8 个、横向排序点图 1–30 个，`answers.group_keep`）重新出候选；`null` = 恢复默认（去掉 `group_keep`）。失败时回到上一次成功的选择 */
  setGroupKeep: (names: string[] | null) => void
  /** 「该表只有 N 个数据点」那句话旁的「仍然绘图」：带 `answers.few_points = 'draw'` 重出候选（后端只放开「少于 3 行」这一条，别的判据照旧） */
  drawAnyway: () => void
  /** 依据行上的「改用线性刻度 / 改用对数刻度」（横轴按倍数取值时才有）：对数是后端的缺省，所以只有 `linear` 写进 `answers.x_scale`。不算动了列角色下拉 */
  setXScale: (scale: 'log' | 'linear') => void
  /** 依据行上纵轴的「改用线性 / 对数刻度」：两个方向都显式写进 `answers.y_scale`（缺省是线性，对数来自 AI 的建议，用户的选择要压过它）。不算动了列角色下拉 */
  setYScale: (scale: 'log' | 'linear') => void
  /** 依据行上的「分别绘制各列 / 合并重复测量」：合并是后端的缺省，所以只有「分别绘制」写进 `answers.replicates`。不算动了列角色下拉 */
  setReplicates: (merged: boolean) => void
  /** 右栏横轴下拉里的「每列是一组」/「每两列是一组 x / y」（`answers.wide`）：选了就清掉横轴 / 纵轴 / 分组与它们绑定的键，照这种排布重出；算动了列角色 */
  setWide: (wide: AiDataWide) => void
  /** 依据行上的「改为手动选列」：去掉「读懂数据」自动套用的排布（ADR 0178 修订 2026-12-13）；同一份建议不再自动套用 */
  revertWide: () => void
  /** 点了备选里按另一种理解画的那一张：换成那种理解重新出图，右栏与依据跟着变；等同用户在右栏自己改选 */
  takeReading: (reading: AiDataReading) => void
  /** 一张缩略图取到了 / 取不到（422）：就绪状态 + 全部都画不出来时走「没画出来」 */
  thumbSettled: (session: string, id: string, ok: boolean) => void
  draw: (id: string) => Promise<void>
  /** 用户刚连上 AI：对当前这份数据重新出一次候选，让「读懂数据」跑起来。用户已动过横轴 / 纵轴 / 分组下拉、正在出图、候选还没出完时什么都不做 */
  rerunForConnection: () => void
  /** 点胶囊：套用模型的建议（等同用户自己改了映射后重新出候选） */
  applySuggestion: () => void
  /** 主图此刻预览的那一张（候选的身份串 `candidateIdentity`，不是 id：换了规范 / 答案重新出候选后 id 全换、画法还在就还是它）；null = 第一张。只是预览，不创建 */
  previewKey: string | null
  /** 响应说用户点选过误差类型（`answers.error` 被后端认了）；没有 = 误差线画的是哪一种还没确认 */
  errorConfirmed: boolean
  /** 这批候选读的数据文件原始字节的 sha256（合画 / 旧后端没有 = null） */
  dataSha256: string | null
  /** 这批候选按什么看图目的排的（响应的 `purpose`）；右栏「目的」一行显示它的 `code`，没有 / `code` 为 null / 选项不足两个 = 不出这一行 */
  purpose: AiDataPurpose | null
  /** 「是不是同一对象重复测量」这个问题出现过（`defaults` 里有 `pick_design` = true；有 `pick_pairing`「两个条件下是不是同一批对象」= `'paired'`）：
   *  确认之后后端不再问，但那一行要留着（可再改），所以只增不减，直到换文件 */
  designAsked: boolean | 'paired'
  /** 用户在这份文件的输入框里亲手打的最后一句话（发出整理要求时记下）：出候选时作 `user_text` 带给后端，只用来判「是不是说了同一批对象」（ADR 0178 修订 2026-12-13）；换文件清空 */
  userText: string | null
  noteUserText: (path: string, text: string) => void
  /** 只换预览，不发请求、不创建 */
  selectPreview: (id: string) => void
  /** 读「让 AI 整理数据」整理好的表：会话号 + 第几轮（同一轮不重复出）；null = 读原始文件 */
  prepared: string | null
  preparedKey: string | null
  /** 响应顶层的 `prepared`（B 档：来源证明的数）；候选来自原始文件时是 null */
  preparedInfo: AiDataPreparedInfo | null
  /** 整理好的那张表不再能用了：已采用（提交落了盘，会话在后端是 `adopted`）/ 丢了（会话过期、表被动过）。`dataPrepareStore` 据此把本地会话收掉 */
  preparedEnded: { sid: string; why: 'adopted' | 'lost' } | null
  /** 用整理好的表出备选（出图中 / 没选文件时什么都不做，回 false） */
  applyPrepared: (sid: string, round: number) => boolean
  /** 放下整理好的表，回到读原始文件 */
  clearPrepared: () => void
  /** 照着画的那张参考图（图本身不留，只留名字与小缩略图）；`answers.look` 是它的画法 */
  reference: ReferenceImage | null
  /** 参考图此刻的状态：在读 / 没读成的原因；没事 = null */
  referenceState: ReferenceState | null
  /** 照参考图做到了什么（响应的 `look`） */
  lookResult: AiDataLookResult | null
  /** 加一张参考图（选文件或粘贴）：读出画法后重出候选 */
  setReference: (file: File) => Promise<void>
  /** 去掉参考图：回到没有它时的首选 */
  clearReference: () => void
  /** 「需要你确认」里用户点了某一项：只由右栏那几行调用（建议 / autoPicks 永远不写这两个键）。带着新答案重新出候选，不算动了列角色下拉，不重起「读懂数据」 */
  setConfirm: (key: ConfirmKey, value: string) => void
  /** 显著性标注（用户自己填的 P 值；null = 不标注）：与 `setConfirm` 同一条路重出候选 */
  setSignif: (value: SignifAnswer | null) => void
  /** 草稿自己的规范绑定（`DocumentProfile` 形状；null = 默认规范）：第一次出候选时取自激活画布，之后只由右栏「期刊」一行改，不写任何画布 */
  specBinding: DocumentProfile | null
  /** `specBinding` 已经取过了（取一次，换项目 / 重新进入才重取） */
  bindingCaptured: boolean
  /** 这批候选实际按的栏宽与字号（响应的 `figure_style`；没带规范 / 规范不合法 / 还没出 = null） */
  figureStyle: AiDataFigureStyle | null
  /** 请求带的规范不合法、后端退回了默认规范（界面不为此多说话，留给诊断与测试） */
  specFallback: boolean
  /** 换草稿的绑定：不算用户动了下拉，按当前这份数据重新出候选；出图中不接受 */
  setSpecBinding: (binding: DocumentProfile | null) => void
  /** 此刻读表 / 出候选那个请求的请求号（进度条轮询、取消都认它）；没有在读 = null */
  readRid: string | null
  /** 大文件读表 / 出候选到一半不想等了：调后端取消端点（真的停），原请求随后回 409 `propose_cancelled`，按它收尾到 `cancelled`（可重读）；
   *  赛跑时以原请求的响应为准（已经读完就照常往下走）；取消端点不可用 / 还没登记上时退回「前端不再等这次请求」（后端会自己跑完、结果丢掉） */
  cancelRead: () => Promise<void>
  /** 出图中 / 出候选失败之后「再试一次」 */
  retry: () => Promise<void>
  /** 出图失败之后回到候选 */
  dismissProblem: () => void
  /** 画布上的「换个画法」：回到这份数据的临时标签 */
  redraw: () => void
  /** 新图放上去、激活的画布换成了新的那张：认下它（给「换个画法」胶囊） */
  adoptFresh: (canvasId: string) => void
  clear: () => void
}

let epoch = 0
/** 项目代际（`clear()` 加一）：右栏「期刊」选择器等下载回来时，它变了就丢掉这次结果 */
export const dataFigureEpoch = (): number => epoch
let filesSeq = 0
/** 清单在途时又来了磁盘变化：只记一个标记，在途那次结束后恰好补一次尾随重读（保证最后一个事件之后的磁盘状态一定被读到） */
let filesDirty = false
/** `linkGen` 的发号器（只增；`clear()` 把状态里的值归 0，但不重用旧号） */
let linkGenSeq = 0
let proposeSeq = 0
let runSeq = 0
/**
 * 右栏「显示」改选水平的那一次请求：失败了要回到上一次成功的选择（`prev` = 改选前的 `answers.group_keep`，没有 = undefined），
 * 否则「再试一次」会反复撞同一个失败的选择。只在 `setGroupKeep` 之后、那一次请求落定之前有值；别的重出（`reask` / `run`）一律作废它。
 */
let keepRollback: { prev: unknown } | null = null
let commitSeq = 0
const overviewSeq = new Map<string, number>()
/** 此刻这一轮「读表 + 出候选」的请求共用一个中止信号：`cancelRead` 用它让浏览器不再等（`run` / `reask` 各开新的一个，不中止上一轮） */
let readCtl: AbortController | null = null
/** 当前合并标签里「本标签内已读过 / 在读」的概览键：新开标签清空，磁盘事件清空；`ensureOverview` 不重复读 */
const groupFresh = new Set<string>()
/** 已经出过备选的助手交接（`previewFromAssistant` 的 key）：与眼下哪份草稿属于对话无关，只增；换项目（`clear()`）时清空——对话也随项目清空 */
const chatsSeeded = new Set<string>()
/** 同一个 (会话, 备选) 的提交请求号：一次点击一个，不确定的重试复用它（换号 = 后端当成新的一次、会建 `_2`） */
let commitRid: { for: string; rid: string } | null = null
let ridCounter = 0
const newRid = (): string => `df2-${Date.now().toString(36)}-${(ridCounter++).toString(36)}-${Math.random().toString(36).slice(2, 8)}`

const overviewKey = (ref: TableRef, headerRow: number | null): string => `${tableKey(ref)}#${headerRow ?? ''}`

/** 这张表此刻（按用户指过的表头行）的概览在 `overviews` 里的键 */
export const overviewKeyOf = (ref: TableRef, headerRows: Record<string, number>): string => overviewKey(ref, headerRows[headerKey(ref)] ?? null)

/**
 * 失败的原因只说后端明确说过的（`ApiError` 带稳定码 / 后端那句话）；网络断了、浏览器自己的 `Failed to fetch` 之类的原文不显示——
 * 不猜原因、也不把英文报错摆给用户（错题本 L-143）：没有原因就只有标题那一句。
 */
/** 出备选读整理好的表时，这些码 = 那张表已经没了 / 被动过（后端 `prepare_*` / `data_changed`） */
// 注意不含 `prepare_not_ready`：整理新一轮进行中时会话回它，只是「此刻还没好」，不是表没了——保留 `prepared`，这一轮结束后 `PrepareThread` 的 `applyPrepared(sid, round)` 按新结果重新出备选
const PREPARED_LOST_CODES = ['prepare_not_found', 'prepare_candidate_changed', 'data_changed']

const reasonOf = (e: unknown): UiMessage | null => (e instanceof ApiError ? backendErrorMsg(e) : null)

/** 响应 `dropped[]` 里「点名的横轴没被采用」（`x_not_usable`）的几项：列名 + 原因（编号列 / 只有一个取值）；形状不对的丢掉 */
function xNotesOf(dropped: AiDataDropped[] | undefined): { column: string; why: 'id_like' | 'single_valued' }[] {
  return (dropped ?? []).flatMap((d) =>
    d.reason_code === 'x_not_usable' && typeof d.params?.column === 'string' && (d.params.why === 'id_like' || d.params.why === 'single_valued') ? [{ column: d.params.column, why: d.params.why }] : [],
  )
}

function codeOf(e: unknown): string {
  return e instanceof ApiError && typeof e.body?.code === 'string' ? e.body.code : ''
}


const initial = {
  draftOpen: false,
  draftActive: false,
  chatKey: null as string | null,
  files: { status: 'idle' } as FilesState,
  link: null as DataLinkStatus | null,
  linkGen: 0,
  linkChanging: false,
  selected: null as TableRef | null,
  group: null as TableRef[] | null,
  overviewGen: 0,
  sources: null as GroupSource[] | null,
  overviews: {} as Record<string, OverviewState>,
  headerRows: {} as Record<string, number>,
  autoHeaderRows: {} as Record<string, number>,
  answers: {} as Record<string, unknown>,
  mixed: null as MixedInfo | null,
  roles: null as ColumnRoles | null,
  groupLevels: null as AiDataGroupLevels | null,
  headerRowUsed: null as number | null,
  unitsRow: false,
  thumbs: {} as Record<string, ThumbState>,
  glyphGaps: {} as Record<string, boolean>,
  phase: 'idle' as DraftPhase,
  session: null as string | null,
  candidates: [] as Candidate[],
  nothingReasons: [] as string[],
  nothingN: null as number | null,
  nothingMax: null as number | null,
  xNotes: [] as { column: string; why: 'id_like' | 'single_valued' }[],
  error: null as UiMessage | null,
  errorCode: null as string | null,
  drawingId: null as string | null,
  problem: null as ProblemKind | null,
  fresh: null as FreshFigure | null,
  understanding: false,
  aiOutcome: null,
  scriptHint: null as string | null,
  understandingSent: false,
  suggestion: null as Suggestion | null,
  autoPicks: {} as Record<string, unknown>,
  understandingAvailable: null as boolean | null,
  understandingChoice: null as AiDataUnderstandingChoice | null,
  sawUnavailable: false,
  readRid: null as string | null,
  previewKey: null as string | null,
  errorConfirmed: false,
  /** 这批候选读的数据文件原始字节的 sha256（响应的 `data_sha256`；合画 / 旧后端没有 = null）：画成后记进图的来历 */
  dataSha256: null as string | null,
  purpose: null as AiDataPurpose | null,
  reference: null as ReferenceImage | null,
  referenceState: null as ReferenceState | null,
  lookResult: null as AiDataLookResult | null,
  designAsked: false as boolean | 'paired',
  userText: null as string | null,
  // 草稿自己的规范绑定只在 `initial`：换文件 / 关标签（`idleDraft`）不清它，项目代际（`clear()`）与重新进入（`enter()`）才清
  specBinding: null as DocumentProfile | null,
  bindingCaptured: false,
  figureStyle: null as AiDataFigureStyle | null,
  specFallback: false,
  prepared: null as string | null,
  preparedKey: null as string | null,
  preparedInfo: null as AiDataPreparedInfo | null,
  preparedEnded: null as { sid: string; why: 'adopted' | 'lost' } | null,
}
/** 换一份数据 / 回到起点时清掉的那些（文件清单、概览、表头行、画好的那张不在内） */
const idleDraft = {
  answers: {} as Record<string, unknown>,
  mixed: null as MixedInfo | null,
  roles: null as ColumnRoles | null,
  headerRowUsed: null as number | null,
  unitsRow: false,
  thumbs: {} as Record<string, ThumbState>,
  glyphGaps: {} as Record<string, boolean>,
  phase: 'idle' as DraftPhase,
  session: null as string | null,
  candidates: [] as Candidate[],
  nothingReasons: [] as string[],
  nothingN: null as number | null,
  nothingMax: null as number | null,
  xNotes: [] as { column: string; why: 'id_like' | 'single_valued' }[],
  error: null as UiMessage | null,
  errorCode: null as string | null,
  drawingId: null as string | null,
  problem: null as ProblemKind | null,
  understanding: false,
  aiOutcome: null,
  understandingSent: false,
  suggestion: null as Suggestion | null,
  autoPicks: {} as Record<string, unknown>,
  readRid: null as string | null,
  previewKey: null as string | null,
  errorConfirmed: false,
  dataSha256: null as string | null,
  purpose: null as AiDataPurpose | null,
  reference: null as ReferenceImage | null,
  referenceState: null as ReferenceState | null,
  lookResult: null as AiDataLookResult | null,
  designAsked: false as boolean | 'paired',
  userText: null as string | null,
  figureStyle: null as AiDataFigureStyle | null,
  specFallback: false,
  prepared: null as string | null,
  preparedKey: null as string | null,
  preparedInfo: null as AiDataPreparedInfo | null,
}

/**
 * ## 按表记住（切走再切回来直接还原）
 *
 * 同一时刻只有一份草稿；切到别的表时，把这份**已完整**的草稿（候选出齐、缩略图都定了、没在出图）连同后端候选会话一起留在 `kept` 里，
 * 切回同一张表（同一组表、同一表头行、同一份期刊绑定）就原样放回来：不读表、不出候选、缩略图不重画。留的东西以「切回来看到的和切走前一模一样」为准。
 * 在读 / 在出候选 / 缩略图还在画的半成品**不存**（和从前一样直接丢，切回来重跑）。
 *
 * 什么时候不能用旧的（`pruneKept` / `takeKept`）：
 *  1. 清单里该文件的 `size` 变了（清单重读后比；还原那一刻也比）；**同大小但内容变了的文件比不出来**——这个缺口已知、先接受：
 *     还原出来的是旧图，直到提交时后端回 `propose_data_changed`（`isStaleProposeCode`）才静默重出；
 *  2. 会话没了：还原后缩略图取不到（`restoredSession` 标记）→ 静默带着现有答案重出；提交回 stale 码走原来的静默重出。浏览器图片缓存可能直接给出旧缩略图，那种情况只能靠提交时的 stale 码兜底；
 *  3. 超过会话 TTL（`KEEP_TTL_MS`，从出候选响应到达算，比后端「最后一次读」起算保守）；
 *  4. 换项目（`clear()` / 发起时的项目对不上）全丢；
 *  5. 条数上限 `KEEP_MAX`。
 * 丢的条目一律放弃它的后端会话（best-effort）。关临时标签（`closeDraft`）= 这份草稿不要了，照旧丢并放弃会话；别的表的条目留着。
 */
/** 后端 `ai_data_propose.SESSION_TTL_S`（30 分钟） */
export const KEEP_TTL_MS = 30 * 60 * 1000
/** 后端 `ai_data_propose.MAX_SESSIONS`（6）：所有候选会话共用；当前草稿占一个，所以留着的最多 6 − 1 */
export const KEEP_MAX = 6 - 1
let keepClock: () => number = () => Date.now()
/** 测试用：换时钟（TTL 不用真等） */
export const setKeepClock = (f: () => number): void => {
  keepClock = f
}

/**
 * 此刻实际生效的分组列：用户（或自动套用）写进 `answers.group` 的那一列；没写过（如 AI 整理出的表、建议的分组列只由后端 `suggested_answers` 给，
 * `applyPrepared` 又清空了 `answers`）就是响应里 `roles.group`；`none` / `unsure` / 都没有 = null。「显示」多选与 `group_keep` 的核对都按它，不按 `answers.group` 本身。
 */
export function effectiveGroupOf(answers: Record<string, unknown>, roles: { group: string | null } | null): string | null {
  const g = answers.group
  if (g === undefined) return roles?.group ?? null
  return typeof g === 'string' && g !== 'none' && g !== 'unsure' ? g : null
}

const KEEP_FIELDS = ['answers', 'mixed', 'roles', 'groupLevels', 'headerRowUsed', 'unitsRow', 'thumbs', 'glyphGaps', 'phase', 'session', 'candidates', 'nothingReasons', 'nothingN', 'nothingMax', 'xNotes', 'previewKey', 'errorConfirmed', 'dataSha256', 'purpose', 'reference', 'lookResult', 'designAsked', 'userText', 'figureStyle', 'specFallback', 'suggestion', 'autoPicks', 'sources', 'prepared', 'preparedKey', 'preparedInfo'] as const
type KeepSnap = Pick<typeof initial, (typeof KEEP_FIELDS)[number]>
interface Kept {
  key: string
  refs: TableRef[]
  group: TableRef[] | null
  snap: KeepSnap
  binding: DocumentProfile | null
  sizes: Record<string, number | undefined>
  /** 出候选响应到达的时刻（会话大约是那时起算的） */
  liveAt: number
  pj: string | null
  /** 切走时「读懂数据」还在跑的任务 id：还原后接着轮询 */
  job: string | null
  /** 出这批候选时分析用的 AI 选择（mode + 指定的连接 + 实际在用的）：不同 = 不命中（建议是按那个 AI 的判断填的） */
  ai: string
}
let kept: Kept[] = []
/**
 * 「读懂数据」用哪个 AI 的代际与读写顺序：
 *  - `choiceGen`：**实际在用的 AI**（`state` + 连接）变了就加一；出候选的请求带着发起时的代际，回来时代际变了，响应里的 `understanding` 一律不应用
 *    （关了绝不能还自动套 AI 的结果；换了 AI 也不能套旧 AI 的）；
 *  - 写（用户的选择）与读（轻量 GET / 清单里带的，共用 `readSeq`：谁发得晚谁算数）各自计序：`writeSeq` 只认最新一次写；`choiceStamp` 在每次写开始和结束各加一，读发出时记下、
 *    回来时对不上（中途有写开始 / 结束）或还有写在途就丢；读排在未完成的写之后（`writeChain`），一次读吞不掉写的结果和它该触发的副作用；
 *  - `pendingChoiceRerun`：换 AI 时当前正有候选请求在途，等它落定后补跑一次。
 */
let choiceGen = 0
/** 加参考图的先后：途中又加一张 / 去掉 / 换了文件，先发的那次回来就丢 */
let referenceSeq = 0
/** 正在读一张新的参考图时，此刻的 `answers.look` 出自哪一张（没有 = null）：没读成、草稿被留存时退回它，界面与画法不会对不上 */
let settledReference: ReferenceImage | null = null
let writeSeq = 0
let readSeq = 0
let choiceStamp = 0
let writesInFlight = 0
let writeChain: Promise<unknown> = Promise.resolve()
let pendingChoiceRerun = false
/** 换了 AI（实际在用的变成另一个 `on`）而 AI 写的表头行还没回退：下一次重新读表（`run` 非重试）或换 AI 的重跑之前回退（正在出图 / 用户动过下拉时那一次重跑不发，这个标记留着） */
let autoHeaderStale = false
/** 实际在用的 AI 的键（`state` + 连接）；没取到 = '' */
const effKeyOf = (c: AiDataUnderstandingChoice | null): string => (c ? `${c.state}|${c.connection ?? ''}` : '')
/** 当前会话出候选**那一刻**（请求发出时）涉及文件的大小，跟着候选走：留存时用它，不用切走时才读的清单（那时清单可能已经是新的，候选却是按旧内容出的）。有一个读不到 = 没法验证，这份不留 */
let sessionSizes: Record<string, number | undefined> = {}
/** 这份草稿是还原出来的、会话没确认过还活着：它的缩略图取不到就静默重出（只一次） */
let restoredSession: string | null = null
/** 当前会话的出候选时刻（还原的沿用原来的，再切走时存回去） */
let sessionLiveAt = 0
/** 「读懂数据」此刻在轮询的任务 id（只有 pending 时才有） */
/** 「AI 已调整 / 已核对」那一行停留多久 */
export const AI_OUTCOME_MS = 5000
let understandingJob: string | null = null

/** 键：这张表（合画 = 有序的一组）+ 各自当前的表头行；期刊绑定在命中判断里比（取得晚，不进字符串） */
/** 分析用的 AI 选择的键（mode + 指定的连接 id）；没取到 = '' */
const aiKeyOf = (c: AiDataUnderstandingChoice | null): string => (c ? `${c.mode}|${c.chosen ?? ''}|${effKeyOf(c)}` : '')

const keepKeyOf = (refs: TableRef[], group: boolean, headerRows: Record<string, number>): string =>
  `${group ? 'g' : 't'}:${refs.map((r) => `${tableKey(r)}#${headerRows[headerKey(r)] ?? ''}`).join('|')}`

/** 两个 answers 取值是否相同（列名或列名数组，数组按顺序比） */
const sameValue = (a: unknown, b: unknown): boolean =>
  Array.isArray(a) || Array.isArray(b) ? Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => v === b[i]) : a === b

/**
 * 「读懂数据」轮询：直到终态为止，按时间封顶——后端总时限订阅登录（CLI）60 s、Key 25 s，再留余量；1 s 一次，单次失败不算结局，
 * 到点静默放弃。（不按次数：请求本身慢的时候次数会比时间少得多。）
 */
const UNDERSTANDING_POLL_MS = 1000
const UNDERSTANDING_POLL_MAX_MS = 75_000
let understandingSeq = 0
let understandingTimer: ReturnType<typeof setTimeout> | null = null
/** 这一轮（同一份数据）已经起过「读懂数据」跟踪：换规范重新出候选时不再为它再起一轮（模型读的是数据，不是规范）；任何 `stopUnderstanding` 都清掉 */
let understandingTracked = false
/** 停掉在跑的轮询（换文件 / 重新读表 / 关标签 / 换项目 / 出图进编辑器）：旧结果回来对不上序号就丢，绝不套到别的文件上 */
const stopUnderstanding = (): void => {
  understandingSeq += 1
  understandingTracked = false
  understandingJob = null
  if (understandingTimer) clearTimeout(understandingTimer)
  understandingTimer = null
}
/** 草稿图画好、新画布还没出现之前的「带绑定过去」收手函数（`lib/dataFigureInherit`）：下一次画图 / 换项目时收掉 */
let inheritOff: (() => void) | null = null

export const useDataFigureStore = create<DataFigureStore>((set, get) => {
  /** 发起时的快照；`still()` 为假 = 换过项目 / 被更新的同类请求取代，回来的结果作废 */
  const capture = (seq: { current: () => number }) => {
    const ep = epoch
    const mine = seq.current()
    const pj = currentProjectId()
    return { pj, still: () => ep === epoch && mine === seq.current() }
  }

  const discardSession = () => {
    const sid = get().session
    if (sid) void aiDataFigureDiscard(sid, currentProjectId()).catch(() => undefined)
  }

  /** 采用后端给的「用哪个 AI」：实际在用的变了就换代际，并做该做的事（读 / 写 / 清单带回的都走这里，副作用不会因为是哪条路先看到而丢） */
  function applyChoice(next: AiDataUnderstandingChoice): void {
    const prev = get().understandingChoice
    set({ understandingChoice: next, understandingAvailable: next.state === 'on' })
    if (!prev || effKeyOf(prev) === effKeyOf(next)) return
    choiceGen += 1
    if (next.state === 'on') autoHeaderStale = true
    if (next.state !== 'on') pendingChoiceRerun = false
    if (next.state === 'off') {
      // 关了：在途的读懂数据不再等；已经按建议填好的列角色保持原样（不回退）
      stopUnderstanding()
      set({ understanding: false })
    } else if (next.state === 'on' && prev.state === 'on') {
      // 换了一个在用的 AI：对当前这份重跑一次（关 / 用不了 → 开由宿主的 `noteUnavailable` 接，同一个 `rerunForConnection`）
      get().rerunForConnection()
    }
  }

  /**
   * 回退 AI 写的表头行（换 AI 时）：对 `autoHeaderRows` 的每一条，`headerRows[path]` 仍是 AI 写的那个值才删（用户后来改过的、或别处写的不动），
   * 记录一并清空。返回这次有没有动到当前这份草稿涉及的表（动到了表头行就变了，概览与候选都得重读）。
   */
  function rollbackAutoHeaders(): boolean {
    const { headerRows, autoHeaderRows, selected, group } = get()
    autoHeaderStale = false
    if (Object.keys(autoHeaderRows).length === 0) return false
    const next = { ...headerRows }
    const gone: string[] = []
    for (const [path, v] of Object.entries(autoHeaderRows)) {
      if (next[path] === v) {
        delete next[path]
        gone.push(path)
      }
    }
    set({ headerRows: next, autoHeaderRows: {} })
    const mine = new Set((group ?? (selected ? [selected] : [])).map(headerKey))
    return gone.some((p) => mine.has(p))
  }

  /* ---- 按表记住（说明见模块级 `kept`） ---- */
  const discardKept = (e: Kept) => void aiDataFigureDiscard(e.snap.session!, e.pj).catch(() => undefined)
  const dropKept = (e: Kept) => {
    kept = kept.filter((x) => x !== e)
    discardKept(e)
  }
  const dropAllKept = () => {
    for (const e of kept) discardKept(e)
    kept = []
    restoredSession = null
  }
  /** 清单里这个文件此刻的大小；清单还没读过 / 没有这个文件 = undefined（比不出来就当没变） */
  const sizeOf = (path: string): number | undefined => {
    const f = get().files
    return f.status === 'idle' ? undefined : f.entries?.find((e) => e.path === path)?.size
  }
  const pruneKept = () => {
    const now = keepClock()
    const pj = currentProjectId()
    for (const e of [...kept]) {
      const changed = Object.entries(e.sizes).some(([path, was]) => {
        const cur = sizeOf(path)
        return was !== undefined && cur !== undefined && was !== cur
      })
      if (now - e.liveAt > KEEP_TTL_MS || e.pj !== pj || changed) dropKept(e)
    }
  }
  /** 把此刻这份已完整的草稿留下（会话不放弃）；半成品 / 出过错 / 正在出图的不存，返回 false（调用方照旧放弃会话） */
  const stashCurrent = (): boolean => {
    const s = get()
    // 出候选时就没读到大小：之后清单怎么变都没法判，这份不留（退回从前：丢并放弃会话）
    if (Object.values(sessionSizes).some((n) => n === undefined) || Object.keys(sessionSizes).length === 0) return false
    // 出候选之后清单刷新、发现这份草稿用的文件变了：候选是按旧内容出的，不能留
    if (Object.entries(sessionSizes).some(([path, was]) => sizeOf(path) !== undefined && sizeOf(path) !== was)) return false
    if (!s.selected || s.phase !== 'ready' || !s.session || s.drawingId || s.problem || s.candidates.length === 0) return false
    if (!s.candidates.every((c) => s.thumbs[c.id] === 'ready' || s.thumbs[c.id] === 'failed')) return false
    const refs = s.group ?? [s.selected]
    const key = keepKeyOf(refs, !!s.group, s.headerRows)
    const old = kept.find((e) => e.key === key && sameDraftBinding(e.binding, s.specBinding))
    if (old) dropKept(old)
    pruneKept()
    kept.push({
      key,
      refs: [...refs],
      group: s.group ? [...s.group] : null,
      // 参考图还没读完就切走：那次结果不会再套用，留原来那一张
      snap: { ...(Object.fromEntries(KEEP_FIELDS.map((k) => [k, s[k]])) as KeepSnap), ...(s.referenceState === 'reading' ? { reference: settledReference } : {}) },
      binding: s.specBinding ? structuredClone(s.specBinding) : null,
      sizes: { ...sessionSizes },
      liveAt: sessionLiveAt,
      pj: currentProjectId(),
      job: understandingJob,
      ai: aiKeyOf(s.understandingChoice),
    })
    while (kept.length > KEEP_MAX) dropKept(kept[0]!)
    return true
  }
  /** 取出（并移出）这张表 / 这组表的留存；键、期刊绑定都对得上、没过期、文件没变才算 */
  const takeKept = (refs: TableRef[], group: boolean): Kept | null => {
    ensureBinding()
    pruneKept()
    const key = keepKeyOf(refs, group, get().headerRows)
    const hit = kept.find((e) => e.key === key && sameDraftBinding(e.binding, get().specBinding) && e.ai === aiKeyOf(get().understandingChoice))
    if (!hit) return null
    kept = kept.filter((e) => e !== hit)
    return hit
  }
  /** 放回去：不读表、不出候选；旧的在飞响应靠序号作废 */
  const restoreKept = (e: Kept) => {
    referenceSeq += 1
    runSeq += 1
    proposeSeq += 1
    stopUnderstanding()
    commitRid = null
    set({ selected: e.refs[0]!, group: e.group, draftOpen: true, draftActive: true, fresh: null, chatKey: null, ...e.snap, referenceState: null, drawingId: null, problem: null, error: null, understanding: false, aiOutcome: null, readRid: null })
    restoredSession = e.snap.session
    sessionLiveAt = e.liveAt
    sessionSizes = { ...e.sizes }
    if (e.group) for (const r of e.group) if (get().overviews[overviewKeyOf(r, get().headerRows)]) groupFresh.add(overviewKeyOf(r, get().headerRows))
    if (e.job) trackUnderstanding({ id: e.job, state: 'pending' }, currentProjectId())
  }

  /**
   * 关联文件夹换了：`@data/…` 下的同名文件已经是**另一份数据**，按路径记着的表头行、概览、留存草稿、在飞的读表都不能再用
   * （旧的表头行套到新文件上会把第一行数据当表头，且没有任何报错）。项目自己的数据不动。
   */
  function forgetLinkedFolder(queued = false): void {
    const touches = (refs: readonly TableRef[]) => refs.some((r) => isLinkedDataPath(r.path))
    const own = (m: Record<string, number>) => Object.fromEntries(Object.entries(m).filter(([k]) => !isLinkedDataPath(headerKeyPath(k))))
    /** `overviewKey` = `[path, sheet]` 的 JSON + 表头行：按 JSON 里的路径前缀认 */
    const linkedKey = (k: string) => k.startsWith(`["${DATA_LINK_MOUNT}/`)
    for (const e of [...kept]) if (touches(e.refs)) dropKept(e)
    for (const [k, n] of [...overviewSeq]) if (linkedKey(k)) overviewSeq.set(k, n + 1)
    for (const k of [...groupFresh]) if (linkedKey(k)) groupFresh.delete(k)
    const { selected, group, scriptHint } = get()
    if (touches(group ?? (selected ? [selected] : []))) {
      // 在共用队列里换的：此刻没有图真的在画，`drawingId` 只可能是排在后面、轮到时会作废的那一张——不清掉，`closeDraft` 只会收起标签
      if (queued) set({ drawingId: null })
      get().closeDraft()
    }
    // 先作废来历核对、再换 `linkGen`：属性栏凭 `linkGen` 变化重新核，反过来那次新核对会被一并作废
    useFigureOriginStore.getState().forgetLinked()
    set((s) => ({
      headerRows: own(s.headerRows),
      autoHeaderRows: own(s.autoHeaderRows),
      overviews: Object.fromEntries(Object.entries(s.overviews).filter(([k]) => !linkedKey(k))),
      scriptHint: scriptHint && isLinkedDataPath(scriptHint) ? null : scriptHint,
      linkGen: ++linkGenSeq,
    }))
  }

  /** 更换 / 断开关联文件夹。和提交排同一条队：正在画的那一张先画完，不会画到一半文件夹换掉 */
  function changeLink(send: (pj: string | null) => Promise<DataLinkStatus>): Promise<void> {
    const pj = currentProjectId()
    const ep = epoch
    return runExclusive(async () => {
      if (ep !== epoch) return
      set({ linkChanging: true })
      try {
        const status = await send(pj)
        if (ep !== epoch) return
        forgetLinkedFolder(true)
        set({ link: status })
      } finally {
        if (ep === epoch) set({ linkChanging: false })
      }
    }).then(async () => {
      if (ep === epoch) await get().loadFiles()
    })
  }

  const headerFixed = (): boolean => {
    const sel = get().selected
    return sel ? get().headerRows[headerKey(sel)] != null : false
  }

  /** 用户自己动过列角色（横轴 / 纵轴 / 分组）或数据排布：自动套用写进 `answers` 的键（值还是套用时的那个）不算 */
  function userTouched(answers: Record<string, unknown>, autoPicks: Record<string, unknown>): boolean {
    return [...SUGGEST_KEYS, 'wide'].some((k) => k in answers && !(k in autoPicks && sameValue(answers[k], autoPicks[k])))
  }

  /** 套用一份（已核过与此刻不同的）建议：等同用户自己改了映射 / 指了表头行，再出候选 */
  function applyDiff(d: SuggestionDiff): void {
    stopUnderstanding()
    set({ understanding: false, suggestion: null })
    const sel = get().selected
    // 套进 `answers` 的补丁（含 `x_measure`，它不对应任何下拉）；记下来：这些键不算用户动过，也不会因同一份建议再套一次
    const patch = patchOf(d)
    set((s) => ({ autoPicks: { ...s.autoPicks, ...patch } }))
    if (d.headerRow !== null && sel && !get().group) {
      // 换了表头行：列也跟着变，列名建议是按重读后的表给的——和 `setHeaderRow` 同一条路，但把建议的列一起带上
      discardSession()
      commitRid = null
      set((s) => ({ headerRows: { ...s.headerRows, [headerKey(sel)]: d.headerRow! }, autoHeaderRows: { ...s.autoHeaderRows, [headerKey(sel)]: d.headerRow! }, answers: { ...s.answers, ...patch } }))
      void run({ keepChoices: true })
      return
    }
    if (Object.keys(patch).length > 0) reask((a) => ({ ...a, ...patch }))
  }

  /** 「读懂数据」出结果了：用户还没动过横轴 / 纵轴 / 分组就直接套用，动过了（或正在出图）留给胶囊，没差别什么都不做 */
  /** 结论那一行显示一会儿就收起（换文件等已经清掉、或又有了新结论时不动） */
  let outcomeTimer: ReturnType<typeof setTimeout> | null = null
  function noteOutcome(kind: 'applied' | 'confirmed'): void {
    if (outcomeTimer) clearTimeout(outcomeTimer)
    set({ aiOutcome: kind })
    const ep = epoch
    outcomeTimer = setTimeout(() => {
      outcomeTimer = null
      if (ep === epoch && get().aiOutcome === kind) set({ aiOutcome: null })
    }, AI_OUTCOME_MS)
  }

  /** `waited`：这次结论是等出来的（任务起过 `pending`）——只有那时才出「已调整 / 已核对」一行；缓存里直接带回来的结论不打扰 */
  function onUnderstood(sug: Suggestion, waited = false): void {
    const d = diffSuggestion(sug, get().roles, get().headerRowUsed, headerFixed(), get().answers)
    if (!d) {
      if (waited) noteOutcome('confirmed')
      return
    }
    const { answers, autoPicks } = get()
    // 自动套用写进去的键不算「动过」（值还是套用时的那个）；用户自己改过的才算
    const touched = userTouched(answers, autoPicks)
    // 同一份补丁已经自动套用过一次、这里仍不同（后端没采纳 / 用户点了改回）：不再套第二遍，也不弹胶囊——点了也是同一个结果
    const patch = patchOf(d)
    const again = d.headerRow === null && Object.keys(patch).length > 0 && Object.entries(patch).every(([k, v]) => k in autoPicks && sameValue(autoPicks[k], v))
    if (again) return
    if (!touched && !get().drawingId) {
      applyDiff(d)
      if (waited) noteOutcome('applied')
    } else set({ suggestion: sug })
  }

  /** 起轮询（响应里 `understanding` 是 `pending`）或直接用内嵌的结果（`ready`）；`failed` / `off` / 超时全部静默 */
  function trackUnderstanding(u: AiDataUnderstanding, pj: string | null): void {
    stopUnderstanding()
    understandingTracked = true
    understandingJob = u.state === 'pending' ? u.id : null
    set({ understanding: false, suggestion: null, ...(u.state !== 'off' ? { understandingSent: true } : {}) })
    const mine = understandingSeq
    const ep = epoch
    const alive = () => ep === epoch && mine === understandingSeq
    const waited = u.state === 'pending'
    /** 终态返回 true；`pending` 返回 false */
    const settle = (v: AiDataUnderstanding): boolean => {
      if (v.state === 'pending') return false
      understandingJob = null
      set({ understanding: false })
      if (v.state === 'ready') {
        const hinted = get().selected?.path
        if (v.script?.recommended === true && hinted && !get().group) set({ scriptHint: hinted })
        const sug = suggestionFrom(v, get().selected?.path ?? null, !get().group)
        if (sug) onUnderstood(sug, waited)
      }
      return true
    }
    if (u.state === 'pending') set({ understanding: true })
    else {
      settle(u)
      return
    }
    const t0 = Date.now()
    const tick = (): void => {
      understandingTimer = setTimeout(async () => {
        understandingTimer = null
        if (!alive()) return
        let v: AiDataUnderstanding | null = null
        try {
          v = await aiDataUnderstanding(u.id, pj)
        } catch {
          v = null // 偶发失败不当结局：下一次再问，到次数为止
        }
        if (!alive()) return
        if (v && settle(v)) return
        if (Date.now() - t0 >= UNDERSTANDING_POLL_MAX_MS) {
          understandingJob = null
          set({ understanding: false })
          return
        }
        tick()
      }, UNDERSTANDING_POLL_MS)
    }
    tick()
  }

  /**
   * 出候选（懒模式）：文字先到——名字 / 说明 / 推荐 / 列角色 / 表头行 / 非数字格一次回来，缩略图由 `<img>` 各自取（后端当场画）。
   * 不再有选择题：后端自己用默认答案，说清用了什么；用户在右栏改了就把改动放进 `answers` 重来。
   */
  /** 草稿的规范绑定第一次取自此刻激活的画布（取一次；之后草稿自己持有，换画布 / 换期刊都不再跟） */
  function ensureBinding(): void {
    if (get().bindingCaptured) return
    set({ specBinding: host.canvasBinding?.() ?? null, bindingCaptured: true })
  }

  /**
   * `fromSpec`：因为换了规范重新出候选——「读懂数据」读的是数据不是规范，这一轮已经起过跟踪（在跑 / 已出结论）就不再为这份响应再起一轮、
   * 也不清掉已有的建议；这一轮还没起过（第一次响应被这次取代了）才照常起。
   */
  async function propose(still: () => boolean, pj: string | null, signal?: AbortSignal, fromSpec = false): Promise<void> {
    const gen = choiceGen
    try {
      await proposeInner(still, pj, signal, fromSpec, gen)
    } finally {
      // 换 AI 时这次请求正在途：落定后（它仍是当前这一次）补跑，让新的 AI 被问到
      if (pendingChoiceRerun && still()) {
        pendingChoiceRerun = false
        get().rerunForConnection()
      }
    }
  }

  async function proposeInner(still: () => boolean, pj: string | null, signal: AbortSignal | undefined, fromSpec: boolean, gen: number): Promise<void> {
    const sel = get().selected
    if (!sel) return
    ensureBinding()
    // 这次出候选读的是什么样的文件：发请求这一刻的大小（响应到达时清单可能已经变了），成功落地时跟着候选记下
    const sizesAtAsk = Object.fromEntries((get().group ?? [sel]).map((r) => [r.path, sizeOf(r.path)]))
    const binding = get().specBinding
    const spec = binding ? (host.resolveSpec?.(binding) ?? null) : null
    const fontRange = fontRangeOf(binding)
    const group = get().group
    const prepared = group ? null : get().prepared
    set({ phase: 'loading', error: null, candidates: [], session: null, thumbs: {}, glyphGaps: {} })
    // `answers.group_keep` 只在「分组列就是上一次响应里水平很多的那一列」时才带：换了分组列 / 不分组 / 合画都不带（后端对不成立的 `group_keep` 回 400）
    if ('group_keep' in get().answers) {
      const gl = get().groupLevels
      // 横向排序点图（`gl.rank`）选的是类别横轴上的名字，不看分组列
      const ok = !group && gl?.status === 'subset' && (gl.rank || effectiveGroupOf(get().answers, get().roles) === gl.column)
      if (!ok) set((st) => ({ answers: Object.fromEntries(Object.entries(st.answers).filter(([k]) => k !== 'group_keep')) }))
    }
    const answers = get().answers
    const headers = headerRowsFor(group ? [] : [sel], get().headerRows)
    let res
    const rid = newRid()
    set({ readRid: rid })
    try {
      res = await aiDataFigurePropose(
        {
          // 读整理好的表：`prepared` 与 table / tables / sheet / header_rows 互斥（后端回 400），其余字段照旧
          ...(prepared
            ? { prepared }
            : group
              ? { tables: mergeTablesFor(group, get().headerRows) }
              : { table: sel.path, ...(sel.sheet == null ? {} : { sheet: sel.sheet }), ...(sel.region ? { region: sel.region } : {}) }),
          render: 'lazy',
          ...(get().userText ? { user_text: get().userText! } : {}),
          ...(group ? {} : { client_request_id: rid }), // 合画永远是小表：不跟踪
          ...(Object.keys(answers).length ? { answers } : {}),
          // 只有一两行的表：用户点「仍然绘图」重出时不起「读懂数据」（为这样的表多发一次模型出站没有意义）
          ...(answers.few_points === 'draw' || quiet() ? { understand: false } : {}),
          ...(headers && !prepared ? { header_rows: headers } : {}),
          ...(spec ? { spec } : {}),
          ...(fontRange ? { font_range: fontRange } : {}),
        },
        pj,
        signal,
      )
    } catch (e) {
      if (!still()) return
      if (get().readRid === rid) set({ readRid: null })
      // 后端按「取消」中止了这次出候选：回到可重读的状态（不是失败）
      if (codeOf(e) === 'propose_cancelled') {
        settleKeep(false)
        markCancelled()
        return
      }
      settleKeep(false)
      // 合画失败的稳定码（`MERGE_FAILURE_CODES`）各有出路：临时标签里显示后端那一句 + 「分别作图」，不当成「再试一次就行」的失败
      const code = e instanceof ApiError && typeof e.body?.code === 'string' ? e.body.code : ''
      // 整理好的表已经读不了（会话过期 / 被改动）：放下它，「再试一次」回到读原文件，不会反复撞同一个错
      if (prepared && PREPARED_LOST_CODES.includes(code)) set({ prepared: null, preparedKey: null, preparedInfo: null, preparedEnded: { sid: prepared, why: 'lost' } })
      if (group && MERGE_FAILURE_CODES.includes(code)) set({ phase: 'mergeFailed', error: reasonOf(e) })
      else set({ phase: 'failed', error: reasonOf(e), errorCode: code || null })
      return
    }
    if (!still()) return
    if (get().readRid === rid) set({ readRid: null })
    if (res.kind === 'ask') {
      // 懒模式不会问；万一问了按失败处理（不替用户答）
      settleKeep(false)
      set({ phase: 'failed', error: null })
      return
    }
    settleKeep(true)
    // 后端按用户那句话认了配对（`defaults` 里 `pick_pairing` 答成 paired）：右栏那一行显示「是」，之后照这个答案发、用户可改回
    if ((res.defaults ?? []).some((d) => d.question_code === 'pick_pairing' && d.answer?.design === 'paired') && get().answers.design === undefined) {
      set((st) => ({ answers: { ...st.answers, design: 'paired' } }))
    }
    const mixedCols = mixedFromResponse(res)
    const common = {
      xNotes: xNotesOf(res.dropped),
      roles: rolesFromResponse(res) ?? get().roles,
      groupLevels: groupLevelsFromResponse(res),
      headerRowUsed: headerRowFromResponse(res),
      unitsRow: unitsRowFromResponse(res),
      sources: group ? sourcesFromResponse(res) : null,
      // 用户给过 `cells` 规则之后，后端不再把这些列列进 `mixed_cells`（已经不是「替用户做的默认决定」）：右栏那一行要留着，不然切过去就切不回来
      mixed: mixedCols.length > 0 ? { columns: mixedCols, mode: mixedCols[0]!.mode } : answers.cells !== undefined ? get().mixed : null,
      figureStyle: res.figure_style ?? null,
      specFallback: res.spec_fallback === true,
      errorConfirmed: res.error_confirmed === true,
      dataSha256: res.data_sha256 ?? null,
      preparedInfo: prepared && 'prepared' in res ? (res.prepared ?? null) : null,
      purpose: res.purpose && res.purpose.code ? res.purpose : null,
      lookResult: res.look ?? null,
      designAsked:
        ((res.defaults ?? []).some((d) => d.question_code === 'pick_pairing') ? 'paired' : (res.defaults ?? []).some((d) => d.question_code === 'pick_design')) ||
        get().designAsked,
    }
    if (res.kind === 'candidates' && Array.isArray(res.items) && res.items.length > 0) {
      restoredSession = null
      sessionLiveAt = keepClock()
      sessionSizes = sizesAtAsk
      set({
        ...common,
        phase: 'ready',
        session: res.session,
        candidates: candidatesFromResponse(res.items, pj),
        thumbs: Object.fromEntries(res.items.map((i) => [i.id, 'pending' as ThumbState])),
        glyphGaps: {},
        nothingReasons: [],
        nothingN: null,
        nothingMax: null,
      })
      if (res.understanding && gen === choiceGen && !(fromSpec && understandingTracked)) trackUnderstanding(res.understanding, pj)
    } else if (res.kind === 'nothing') {
      set({ ...common, phase: 'nothing', nothingReasons: [...(res.reasons ?? [])], nothingN: typeof res.params?.n === 'number' ? res.params.n : null, nothingMax: typeof res.params?.max === 'number' ? res.params.max : null, candidates: [], session: null })
      if (res.understanding && gen === choiceGen && !(fromSpec && understandingTracked)) trackUnderstanding(res.understanding, pj)
    } else {
      // 形状不对按失败处理（不当成拿到了空的）
      set({ phase: 'failed', error: null })
    }
  }

  /** 改选水平那一次请求落定：成功 = 作废回退点；失败 = `answers.group_keep` 回到改选前（没有就去掉），「再试一次」不会反复撞同一个失败 */
  function settleKeep(ok: boolean): void {
    const rb = keepRollback
    keepRollback = null
    if (ok || !rb) return
    set((st) => {
      const a = { ...st.answers }
      if (rb.prev === undefined) delete a.group_keep
      else a.group_keep = rb.prev
      return { answers: a }
    })
  }

  /** 读表 / 出候选被取消之后的收尾：概览回到取消前的样子（有旧内容还它，没有就当没读过），临时标签回到可重读的 `cancelled` */
  function markCancelled(): void {
    stopUnderstanding() // 取消读取：读懂数据的轮询一并停，旧结果不再套用
    const { selected } = get()
    if (selected) {
      const key = overviewKeyOf(selected, get().headerRows)
      const prev = get().overviews[key]
      set((s) => {
        const next = { ...s.overviews }
        if (prev?.data) next[key] = { status: 'ready', data: prev.data }
        else delete next[key]
        return { overviews: next }
      })
    }
    set({ phase: 'cancelled', candidates: [], session: null, thumbs: {}, glyphGaps: {}, error: null, readRid: null, understanding: false, aiOutcome: null, suggestion: null })
  }

  async function loadOverview(ref: TableRef, signal?: AbortSignal, rid?: string): Promise<AiDataOverview | null | 'cancelled'> {
    const header = get().headerRows[headerKey(ref)] ?? null
    const key = overviewKey(ref, header)
    const prev = get().overviews[key]
    // 每次（重新）打开都重新请求：键里没有文件版本，外部改了文件之后缓存会是旧的（数据条旧内容、全是文字的文件一直「画不了」）。
    // 先显示缓存（下面 `loading` 带着 `prev.data`，不闪），新结果回来替换；序号保证只认最新一次
    const mine = (overviewSeq.get(key) ?? 0) + 1
    overviewSeq.set(key, mine)
    const ep = epoch
    const pj = currentProjectId()
    set((s) => ({ overviews: { ...s.overviews, [key]: { status: 'loading', data: prev?.data ?? null } } }))
    try {
      const data = await aiDataOverview({ path: ref.path, sheet: ref.sheet, headerRow: header, region: ref.region }, pj, signal, rid)
      if (ep !== epoch || overviewSeq.get(key) !== mine) return null
      set((s) => ({ overviews: { ...s.overviews, [key]: { status: 'ready', data } } }))
      return data
    } catch (e) {
      if (ep !== epoch || overviewSeq.get(key) !== mine) return null
      if (codeOf(e) === 'propose_cancelled') return 'cancelled'
      set((s) => ({ overviews: { ...s.overviews, [key]: { status: 'error', data: prev?.data ?? null, error: reasonOf(e) } } }))
      return null
    }
  }

  /** 点文件 / 改表头行之后：读表 → 判断（读不了 / 全是文字 / 要点表头行）→ 出候选 */
  /**
   * 读表 → 判断 → 出候选。`keepChoices`：重试当前临时标签（出候选失败 / 全部缩略图画不出之后）——保留用户在右栏改过的东西
   * （`answers` / 列角色 / 非数字格的处理），别回到后端默认；新选一张表 / 改表头行才清。
   */
  async function run(opts: { keepChoices?: boolean } = {}): Promise<void> {
    keepRollback = null
    const sel = get().selected
    if (!sel) return
    restoredSession = null
    pendingChoiceRerun = false // 新的一轮请求本来就是在新的选择之后发的
    if (!opts.keepChoices && autoHeaderStale) rollbackAutoHeaders() // 重新读表之前，上一个 AI 写的表头行先退掉
    ensureBinding() // 读表 / 判断阶段（全是文字、要点表头行）也要让右栏「期刊」一行显示的是真绑定，不等到出候选
    const seq = { current: () => runSeq }
    runSeq += 1
    proposeSeq += 1
    stopUnderstanding()
    const { pj, still } = capture(seq)
    const kept = opts.keepChoices ? { answers: get().answers, autoPicks: get().autoPicks, mixed: get().mixed, roles: get().roles, reference: get().reference, referenceState: get().referenceState } : { answers: {} as Record<string, unknown> }
    if (!opts.keepChoices) referenceSeq += 1 // 换了表：还在读的参考图不套到这一份上
    const ctl = new AbortController()
    readCtl = ctl
    set({ ...idleDraft, ...kept, phase: 'reading' })
    // 合画：几份表一起交给后端判断（第一份的「全是文字 / 要点表头行」不代表整组），只读第一份的概览给数据条
    if (get().group) {
      groupFresh.add(overviewKeyOf(sel, get().headerRows))
      void loadOverview(sel)
      await propose(still, pj, ctl.signal)
      return
    }
    // 清单里已经说「读不了」（没有可看的原文）：不发请求
    const entries = get().files.status === 'idle' ? null : (get().files as { entries: AiDataFileEntry[] | null }).entries
    const row = entries ? fileRows(entries).flatMap((r) => r.rows).find((r) => sameTable(r.ref, sel)) : undefined
    if (row?.status.kind === 'unreadable' && get().headerRows[headerKey(sel)] == null) {
      set({ phase: 'unreadable' })
      return
    }
    const ovRid = newRid()
    set({ readRid: ovRid })
    const ov = await loadOverview(sel, ctl.signal, ovRid)
    if (!still()) return
    if (ov === 'cancelled') {
      markCancelled()
      return
    }
    if (get().readRid === ovRid) set({ readRid: null })
    if (!ov) {
      set({ phase: 'failed', error: null })
      return
    }
    // 几块数据：整张读不成，或读得成、其实并排几张表（各有各的横轴）
    if (ov.blocks?.length) {
      set({ phase: 'pickblock' })
      return
    }
    // 认不出表头、也没有可挑的块：由用户框选（框选的一块读不成时也回到这里重选）
    if (ov.grid?.length) {
      set({ phase: 'pickregion' })
      return
    }
    if (ov.status === 'unreadable') {
      set({ phase: (ov.raw_lines?.length ?? 0) > 0 ? 'pickrow' : 'unreadable' })
      return
    }
    if (ov.status === 'ok' && !hasNumericColumn(ov)) {
      set({ phase: 'text' })
      return
    }
    await propose(still, pj, ctl.signal)
  }

  const notesOf = (res: AiDataCommitResult): DrawNotes => {
    const check = res.data_check
    // 只有明确说「核对过」才不提；缺失 / unknown / unverifiable 都不能写成已核对
    return { check: check === 'verified' ? null : check === 'unverifiable' ? 'unverifiable' : 'unknown' }
  }

  /** 进编辑器（宿主那一头做刷新与「打开并运行」）：临时标签先收掉，新图在真画布里打开，再记下这张图好给「换个画法」认 */
  async function goEditor(script: string): Promise<void> {
    const ep = epoch
    const file = get().selected
    stopUnderstanding()
    // 变成正式的图了：这份草稿不再存（它自己的留存条目若有也删掉）
    restoredSession = null
    if (file) {
      const key = keepKeyOf(get().group ?? [file], !!get().group, get().headerRows)
      for (const e of kept.filter((x) => x.key === key)) dropKept(e)
    }
    set({ understanding: false, aiOutcome: null, suggestion: null, draftOpen: false, draftActive: false, drawingId: null, problem: null, phase: 'idle', session: null, candidates: [], fresh: file && !get().group ? { file, from: host.activeCanvasId(), canvasId: null } : null })
    if (ep !== epoch) return
    // 新图落的那张画布要带上同一份绑定（编辑器据此检查；不进撤销栈，见 `lib/dataFigureInherit`）
    inheritOff?.()
    const binding = get().specBinding
    inheritOff = binding && host.armInherit ? host.armInherit(structuredClone(binding), () => ep === epoch) : null
    // `still`：换过项目 / 清过状态就不许再打开（A 项目的相对路径不能拿到 B 项目里去跑）
    await host.openScript(script, () => ep === epoch).catch(() => undefined)
    if (ep !== epoch) return
    // 一直没认下新图所在的画布（打开失败 / 画布没换）：不留着，免得之后不相干的画布切换被当成它
    const pending = get().fresh
    window.setTimeout(() => {
      const f = get().fresh
      if (f && f === pending && f.canvasId == null) set({ fresh: null })
    }, 20000)
  }

  /**
   * 画成了：把「这张图是怎么画出来的」交给 `figureOriginStore`（点选误差线时换 SD / SEM / 95% CI 用）。要在 `goEditor` 清掉会话与候选**之前**取：
   * 候选在 `get().candidates` 里按 id 找（重试那条路传进来的 `items` 是空的）；单文件、误差线是算出来的才登记（`makeOrigin` 判）。
   */
  function noteOrigin(script: string, sessionId: string, itemId: string): void {
    const sel = get().selected
    if (!sel || get().session !== sessionId) return
    const item = get().candidates.find((c) => c.id === itemId)
    if (!item) return
    const binding = get().specBinding
    const origin = makeOrigin({
      script,
      item,
      file: sel,
      grouped: !!get().group,
      headerRow: get().headerRows[headerKey(sel)] ?? null,
      answers: get().answers,
      spec: binding ? (host.resolveSpec?.(binding) ?? null) : null,
      fontRange: fontRangeOf(binding),
      dataSha256: get().dataSha256,
      pj: currentProjectId(),
    })
    if (origin) useFigureOriginStore.getState().register(origin)
  }

  /** 点「画这一张」那一刻的归属：项目、代际，以及读的是不是关联文件夹里的表（是的话连同那一刻的 `linkGen`） */
  interface DrawOwner {
    ep: number
    pj: string | null
    linkGen: number | null
  }
  const drawOwner = (): DrawOwner => {
    const { group, selected, linkGen } = get()
    const linked = (group ?? (selected ? [selected] : [])).some((r) => isLinkedDataPath(r.path))
    return { ep: epoch, pj: currentProjectId(), linkGen: linked ? linkGen : null }
  }

  /** 草稿是对话里出的、临时标签没打开（见 `chatKey`） */
  const quiet = () => get().chatKey != null && !get().draftOpen

  /** 没成 / 要说话的结局：把临时标签翻出来（出图期间用户可能已经把它收起了）；安静的草稿不翻，结局留在对话卡片里 */
  const showOutcome = (patch: Partial<typeof initial>) => set({ ...(quiet() ? {} : { draftOpen: true, draftActive: true }), drawingId: null, ...patch })

  /** 助手交接的那份表与列：`answers` 只写 `x` / `y` / `group`（等同用户在右栏选了这几列），确认键不经这里 */
  function seedFromAssistant(ref: TableRef, picks: Record<string, unknown>, extra: Partial<typeof initial>): void {
    const seeded: Record<string, unknown> = {}
    for (const k of SUGGEST_KEYS) if (k in picks) seeded[k] = picks[k]
    ensureBinding()
    const stashed = stashCurrent()
    if (!stashed) discardSession()
    commitRid = null
    set({ selected: ref, group: null, sources: null, fresh: null, answers: seeded, autoPicks: {}, mixed: null, roles: null, reference: null, referenceState: null, ...extra })
    referenceSeq += 1 // 换了表：还在读的参考图不套到这一份上
    void run({ keepChoices: true })
  }

  /**
   * `owner`：点「画这一张」/「再试一次」那一刻的项目与代际。提交排在共用串行队列里，轮到时可能已换了项目：
   * 此时 `capture` 抓到的是**现在**的项目（B），拿 A 的会话去发等于串了项目——所以快照必须在排队之前取，轮到时先核，对不上就什么都不发。
   */
  async function commit(sessionId: string, items: Candidate[], itemId: string, retried: boolean, owner?: DrawOwner): Promise<void> {
    if (owner && (owner.ep !== epoch || owner.pj !== currentProjectId())) return
    // 排队期间换过关联文件夹：点的是旧文件夹里的那份，不拿同名的新文件去画
    if (owner && owner.linkGen !== null && owner.linkGen !== get().linkGen) return
    const seq = { current: () => commitSeq }
    commitSeq += 1
    const cap = capture(seq)
    const pj = owner ? owner.pj : cap.pj
    const still = cap.still
    const forKey = `${sessionId}/${itemId}`
    if (!commitRid || commitRid.for !== forKey) commitRid = { for: forKey, rid: newRid() }
    const rid = commitRid.rid
    set({ drawingId: itemId, problem: null })
    try {
      const body = { session: sessionId, id: itemId, client_request_id: rid }
      let res = await aiDataFigureCommit(body, pj)
      if (!still()) return
      // 同一个请求号重发时原任务还在处理中：不是失败也不是画成，请求号留着，有界地重问同一个直到 final；超时仍未完成 = 这次没成，但请求号还在，「再试一次」继续问它
      if (isCommitInProgress(res)) {
        const waited = await pollCommit(() => aiDataFigureCommit(body, pj), still)
        if (!still()) return
        if (!waited) {
          showOutcome({ problem: { kind: 'commit', error: null, retryable: true } })
          return
        }
        res = waited
      }
      commitRid = null
      const outcome = res.task?.outcome
      if (!res.script || !res.stem) {
        // 没落盘：任务没成（渲染没过 / 核对不过 / 写不进）。写不进是后端早就告诉过的事实（项目 `writable` 为假、或 `figures_dir_unusable`）：
        // 这时「再试一次」没有用，给的是换个文件夹；其余一句话 + 再试一次
        const unwritable = res.reason_code === 'figures_dir_unusable' || host.projectWritable() === false
        showOutcome({
          problem: unwritable ? { kind: 'unwritable', error: { key: 'dataFigureV2.problem.unwritable', ns: 'ai' } } : { kind: 'commit', error: null, retryable: true },
        })
        return
      }
      if (res.data_check === 'mismatch' || outcome === 'failed') {
        showOutcome({ problem: { kind: 'mismatch', script: res.script } })
        return
      }
      // 这类图没法逐项核对：照样打开图，说明走浮动通知（一句话，没有按钮）；缺 data_check 不写成已核对。
      // 「有 N 行没画出来」不再通知（用户拍板 11-17）
      const notes = notesOf(res)
      if (notes.check === 'unverifiable') host.notify(msg('dataFigureV2.result.unverifiable', undefined, 'ai'))
      else if (notes.check) host.notify(msg('dataFigureV2.result.unknown', undefined, 'ai'))
      noteOrigin(res.script, sessionId, itemId)
      // 读的是 AI 整理好的表：准备脚本、整理好的表、画图脚本这一刻一起落了盘（后端会话进 `adopted`），本地会话不再能「接着说」
      const used = get().prepared
      if (used) set({ preparedEnded: { sid: used, why: 'adopted' } })
      await goEditor(res.script)
    } catch (e) {
      if (!still()) return
      const code = codeOf(e)
      if (code === 'propose_candidate_unknown' && get().session === sessionId && get().thumbs[itemId] !== undefined) {
        // 懒渲染：这一张提交时后端当场渲染 + 核对没过（取图本来就 422 的也一样）→ 这张不许落盘。
        // 把这张磁贴去掉、回到候选；一张都不剩就是「这次没画出来」。不重新出候选（同一张还是画不出）
        commitRid = null
        const thumbs = { ...get().thumbs, [itemId]: 'failed' as ThumbState }
        const allFailed = get().candidates.every((c) => thumbs[c.id] === 'failed')
        set(allFailed ? { thumbs, drawingId: null, phase: 'failed', error: null } : { thumbs, drawingId: null })
        return
      }
      if (isStaleProposeCode(code) && !retried) {
        // 备选过期 / 数据变了：不是用户的错，静默重新出备选；原来选的画法还在就接着画，没有就让用户看新的
        const wanted = items.find((i) => i.id === itemId)
        commitRid = null
        set({ drawingId: null })
        const rs = { current: () => runSeq }
        runSeq += 1
        const cap = capture(rs)
        await propose(cap.still, cap.pj)
        if (!cap.still()) return
        const sid = get().session
        // 画的是同一张图（画法身份 + 配方 + 误差线逐项相同，`sameDrawing`）才接着画；身份对得上但列 / 分组 / 误差换了，
        // 或者找不到，都不自动提交——主图仍停在这个画法上（`previewKey` 没动），让用户看过新的再点
        const same = wanted ? get().candidates.find((i) => sameDrawing(i, wanted)) : undefined
        if (sid && same) await commit(sid, get().candidates, same.id, true)
        return
      }
      if (e instanceof ApiError && (code === 'figures_dir_unusable' || code === 'common_module_conflict')) {
        commitRid = null
        showOutcome({ problem: { kind: 'unwritable', error: reasonOf(e) ?? { key: 'dataFigureV2.problem.unwritable', ns: 'ai' } } })
        return
      }
      // 后端明确拒绝了：这次请求号作废；没收到结果（断网 / 网关）：保留请求号，「再试一次」复用，不会画出第二份
      if (isDefiniteRunFailure(e)) commitRid = null
      // 同名的图占满了：后端的结论是确定的，再试一次永远一样，只留后端那句话
      showOutcome({ problem: { kind: 'commit', error: reasonOf(e), retryable: code !== 'figure_name_exhausted' } })
    }
  }

  /** 右栏改了东西：改 `answers`（可同时改别的字段），放弃上一份候选，带着重新出；右栏的下拉保持挂着（`roles` / `mixed` 不清） */
  function reask(fn: (a: Record<string, unknown>) => Record<string, unknown>, extra: Partial<typeof initial> = {}, fromSpec = false): void {
    keepRollback = null
    discardSession()
    commitRid = null
    const seq = { current: () => runSeq }
    runSeq += 1
    const { pj, still } = capture(seq)
    set({ answers: fn(get().answers), ...extra })
    const ctl = new AbortController()
    readCtl = ctl
    void propose(still, pj, ctl.signal, fromSpec)
  }

  return {
    ...initial,

    enter: (opts) => {
      dropAllKept()
      filesDirty = false
      set({ ...initial })
      host.openDrawer()
      void get()
        .loadFiles()
        .then(() => {
          const f = get().files
          if (f.status !== 'ready') return
          const tables = fileRows(f.entries).flatMap((r) => r.rows).filter((r) => r.status.kind === 'table')
          if (tables.length === 1 || (opts?.openFirst && tables.length > 0)) get().select(tables[0]!.ref)
        })
    },

    loadFiles: async () => {
      const mine = ++filesSeq
      const ep = epoch
      const pj = currentProjectId()
      const askedStamp = choiceStamp
      const writeBusy = writesInFlight > 0
      const askedRead = ++readSeq // 清单里带的对象与轻量 GET 共用读代际：谁发得晚谁算数，发得早的回来得晚就丢
      const prev = get().files
      const keep = prev.status === 'ready' || prev.status === 'error' || prev.status === 'loading' ? prev.entries : null
      set({ files: { status: 'loading', entries: keep } })
      try {
        const r = await aiDataFilesAll(pj)
        if (ep !== epoch || mine !== filesSeq) return
        if (!r || !Array.isArray(r.files)) throw new Error('bad shape')
        // 「读懂数据」用哪个 AI：清单里带着的对象；发出时有写在途、或这期间有写开始 / 结束（`choiceStamp` 变了）、或现在还有写在途、或这期间又发出了更晚的读（轻量 GET / 另一次清单，`readSeq` 变了），这份就可能是旧的，不拿它盖掉
        const fresh = !writeBusy && askedStamp === choiceStamp && writesInFlight === 0 && askedRead === readSeq
        const choice = r.understanding && typeof r.understanding === 'object' ? r.understanding : undefined
        const link = r.link && typeof r.link === 'object' ? r.link : null
        const was = get().link
        // 别的标签页换过文件夹：这里是从清单里才知道的，同样先作废旧文件夹留下的东西
        if (was && link && was.path !== link.path) forgetLinkedFolder()
        set({ files: { status: 'ready', entries: r.files, truncated: r.truncated === true }, link })
        if (fresh) {
          if (choice) applyChoice(choice)
          else set({ understandingChoice: null, understandingAvailable: typeof r.understanding_available === 'boolean' ? r.understanding_available : null })
        }
        pruneKept() // 文件的大小变了：对应的留存作废
      } catch (e) {
        if (ep !== epoch || mine !== filesSeq) return
        set({ files: { status: 'error', entries: keep, error: reasonOf(e) } })
      }
      // 只有最新的那次在途读完才补尾随（旧的被取代时，取代它的那次读完会补）
      if (filesDirty) {
        filesDirty = false
        void get().loadFiles()
      }
    },

    linkFolder: (path) => changeLink((pj) => aiDataLinkSet(path, pj)),
    unlinkFolder: () => changeLink((pj) => aiDataLinkDelete(pj)),

    invalidateFiles: () => {
      const st = get().files.status
      if (st === 'idle') return
      // 磁盘变了：合并标签里读过的概览都作废，当前显示的那个文件由数据条的 effect 随 `overviewGen` 重读
      if (get().group) {
        groupFresh.clear()
        set((s) => ({ overviewGen: s.overviewGen + 1 }))
      }
      if (st === 'loading') {
        filesDirty = true
        return
      }
      void get().loadFiles()
    },

    select: (ref) => {
      // 出图中：画完再换，别让在飞的提交没人认领；标签被收起了就翻出来给他看进度
      if (get().drawingId) {
        set({ draftOpen: true, draftActive: true })
        return
      }
      if (!get().group && sameTable(get().selected, ref) && get().draftOpen && get().phase !== 'cancelled') {
        set({ draftActive: true })
        return
      }
      // 切走：已完整的草稿留下（会话不放弃）；切回留过的就原样放回，不读表不出候选
      ensureBinding()
      // 先取目标再存当前：存当前可能挤掉最旧的一条，不能挤掉要还原的那条
      const hit = takeKept([ref], false)
      const stashed = stashCurrent()
      // 存不了的当前草稿（半成品 / 没法验证大小等）：无论目标命不命中，会话都要放弃，不能既不留也不放弃
      if (!stashed) discardSession()
      if (hit) {
        restoreKept(hit)
        return
      }
      commitRid = null
      set({ selected: ref, group: null, sources: null, draftOpen: true, draftActive: true, fresh: null, chatKey: null })
      void run()
    },

    openFromAssistant: (ref, picks) => {
      host.openDrawer()
      if (get().files.status === 'idle') void get().loadFiles()
      if (get().drawingId) {
        set({ draftOpen: true, draftActive: true })
        return
      }
      seedFromAssistant(ref, picks, { draftOpen: true, draftActive: true, chatKey: null })
    },

    previewFromAssistant: (ref, picks, key) => {
      // 出过的交接不再出：哪怕之后数据页选了别的（`chatKey` 已清），助手面板重挂也不能把旧交接重放一遍、盖掉眼前的草稿（Codex #2696）
      if (get().chatKey === key || chatsSeeded.has(key)) return true
      if (get().drawingId) return false
      chatsSeeded.add(key)
      if (get().files.status === 'idle') void get().loadFiles()
      // 数据页此刻开着别的草稿：照常存起来（切回去原样放回），标签开不开保持原样——用户正看着数据页时，看到的就是这一份
      seedFromAssistant(ref, picks, { chatKey: key })
      return true
    },

    showChatDraft: () => {
      if (get().chatKey == null || !get().selected) return
      host.openDrawer()
      set({ draftOpen: true, draftActive: true })
    },

    ensureOverview: (ref) => {
      const key = overviewKeyOf(ref, get().headerRows)
      // 这个标签里读过 / 在读的不重读（来回切不重复请求）；新开的合并标签里还没读过的，哪怕缓存里有也重读一次（先显示缓存）——外部改过文件，旧预览不能一直挂着
      if (groupFresh.has(key)) return
      groupFresh.add(key)
      void loadOverview(ref)
    },

    selectGroup: (refs) => {
      if (refs.length < 2) return
      groupFresh.clear() // 新开的合并标签：每个文件的概览至少重读一次
      if (get().drawingId) {
        set({ draftOpen: true, draftActive: true })
        return
      }
      ensureBinding()
      const hit = takeKept(refs, true)
      // 重新合同一组 = 本来就要重出，不把当前这份当成「切走」存起来
      const stashed = keepKeyOf(refs, true, get().headerRows) === keepKeyOf(get().group ?? [], true, get().headerRows) ? false : stashCurrent()
      if (!stashed) discardSession()
      if (hit) {
        restoreKept(hit)
        return
      }
      commitRid = null
      set({ selected: refs[0]!, group: refs, sources: null, draftOpen: true, draftActive: true, fresh: null, chatKey: null })
      void run()
    },

    closeDraft: () => {
      // 正在画：只收起标签，不取消；画完照样打开（成功进编辑器，要说话的结局把标签再翻出来）
      if (get().drawingId) {
        set({ draftOpen: false, draftActive: false })
        return
      }
      discardSession()
      restoredSession = null
      proposeSeq += 1
      runSeq += 1
      stopUnderstanding()
      commitRid = null
      set({ draftOpen: false, draftActive: false, selected: null, group: null, sources: null, chatKey: null, ...idleDraft })
    },

    activateDraft: () => {
      if (get().draftOpen) set({ draftActive: true })
    },
    deactivateDraft: () => {
      if (get().draftActive) set({ draftActive: false })
    },

    setHeaderRow: (path, sheet, line, region) => {
      const key = headerKey({ path, sheet, region })
      if (get().drawingId) return
      discardSession()
      commitRid = null
      // 用户自己点选的行：不再算 AI 的（换 AI 时保留）
      set((s) => ({ headerRows: { ...s.headerRows, [key]: line }, autoHeaderRows: Object.fromEntries(Object.entries(s.autoHeaderRows).filter(([p]) => p !== key)) }))
      void run()
    },

    setMixedMode: (mode) => {
      const m = get().mixed
      if (!m || m.mode === mode || get().drawingId) return
      // 每一列都带上同一个 mode
      reask((a) => ({ ...a, cells: Object.fromEntries(m.columns.map((c) => [c.column, { mode }])) }), { mixed: { ...m, mode } })
    },

    drawAnyway: () => {
      if (get().drawingId || get().phase !== 'nothing') return
      reask((a) => ({ ...a, few_points: 'draw' }))
    },

    setReplicates: (merged) => {
      if (get().drawingId) return
      reask((a) => {
        const { replicates: _was, ...rest } = a
        return merged ? rest : { ...rest, replicates: 'off' }
      })
    },

    setWide: (wide) => {
      if (get().drawingId) return
      const auto = { ...get().autoPicks }
      for (const k of ['x', 'y', 'group', 'x_measure']) delete auto[k]
      reask((a) => {
        const { x: _x, y: _y, group: _g, group_keep: _k, x_measure: _m, x_scale: _s, axes: _a, ...rest } = a
        return { ...rest, wide }
      }, { autoPicks: auto })
    },

    revertWide: () => {
      if (get().drawingId) return
      // 依据行上的「改为手动选列」：去掉自动套用的排布；`autoPicks.wide` 留着，同一份建议不会再自动套一次
      reask((a) => {
        const { wide: _w, ...rest } = a
        return rest
      })
    },

    takeReading: (reading) => {
      if (reading.code === 'groups') return get().setWide('groups')
      if (reading.code === 'first_result') return get().setRole('y', reading.answers.y)
      if (get().drawingId) return
      if (reading.code === 'sem_error') {
        // 说明 SEM 是标准误：横轴与分组照旧，纵轴重新认（那一列不再是测量值）
        reask((a) => {
          const { wide: _w, y: _y, axes: _a, color: _c, ...rest } = a
          return { ...rest, sem: 'error' }
        })
        return
      }
      reask((a) => {
        const { wide: _w, x: _x, y: _y, group: _g, axes: _a, sem: _s, ...rest } = a
        return { ...rest, ...reading.answers }
      })
    },

    setXScale: (scale) => {
      if (get().drawingId) return
      reask((a) => {
        const { x_scale: _was, ...rest } = a
        return scale === 'linear' ? { ...rest, x_scale: 'linear' } : rest
      })
    },

    setYScale: (scale) => {
      if (get().drawingId) return
      reask((a) => ({ ...a, y_scale: scale }))
    },

    setRole: (key, value) => {
      if (get().drawingId) return
      // 用户改了哪一项，就清掉与那一项绑定的自动键：改横轴 → 清 `x_measure`（它说的就是「原来那个横轴」）；原来是「不要横轴 + 多列纵轴」
      // （把列当分组）而用户选了真横轴 → 纵轴收回第一列（数组只在没有横轴时才是分组）；用户选单列纵轴 → 放掉那个「不要横轴」的绑定。
      const a: Record<string, unknown> = { ...get().answers, [key]: value }
      // 换了任何一个列角色 = 回到按列选（「数据排布」只在用户没点名列时生效）
      const wasWide = a.wide !== undefined
      delete a.wide
      // 用户亲手选了横轴 / 纵轴：后端不再把「空间坐标对一个量」自动改写成平面分布图（模型建议和自动套用的不带这个键）
      if (key === 'x' || key === 'y') a.axes = 'user'
      // 换了分组列（或不分组）：原来选的水平属于另一列，一并清掉
      // 横向排序点图的名字属于类别横轴那一列：换了横轴也清掉（后端对不属于名字列的 `group_keep` 回 400）
      const gl0 = get().groupLevels
      if (key === 'group' || (key === 'x' && gl0?.status === 'subset' && gl0.rank)) delete a.group_keep
      const auto = { ...get().autoPicks }
      delete auto[key]
      const was = get().answers
      if (key === 'x') {
        delete a.x_measure
        delete auto.x_measure
        delete a.x_scale // 刻度是为原来那根横轴选的
        if (wasWide) delete a.y // 纵轴是那种排布替他定的：换横轴后由后端按新横轴重挑
        else if (was.x === 'none' && Array.isArray(was.y) && value !== 'none') {
          a.y = was.y[0]
          delete auto.y
        }
      }
      if (key === 'y' && was.x === 'none' && Array.isArray(was.y)) {
        delete a.x
        delete auto.x
      }
      reask(() => a, { autoPicks: auto })
    },

    setY: (names) => {
      if (names.length === 0) return
      if (names.length === 1) return get().setRole('y', names[0]!)
      if (get().drawingId) return
      const a: Record<string, unknown> = { ...get().answers, y: [...names] }
      delete a.wide
      const auto = { ...get().autoPicks }
      delete auto.y
      // 多列 → 多列：横轴（含用户明确选的「不要横轴」、点名的文字横轴）原样保留——「不要横轴 + 几列」是几列当分组，再加一列不该让它变成以别的列为横轴的折线图。
      // 只有回到单列（上面 `setRole('y', 名字)`，放掉「不要横轴」的绑定）才清它，那一条是原有的、与单选逐字相同
      reask(() => a, { autoPicks: auto })
    },

    setGroupKeep: (names) => {
      const gl = get().groupLevels
      if (get().drawingId || !gl || gl.status !== 'subset') return
      const prev = get().answers.group_keep
      // 分组列是后端建议的（`answers.group` 没有、响应的 `roles.group` 有）：把它钉进 `answers`（同时记进 `autoPicks`，仍算自动套用、不算用户动了下拉），
      // 后续请求才继续作用在同一列上；建议的纵轴 / 横轴仍由后端 `suggested_answers` 给，不丢
      const pin = !gl.rank && get().answers.group === undefined && effectiveGroupOf(get().answers, get().roles) === gl.column ? gl.column : null
      // 与「目的」「误差类型」同一条路：不是用户在看数据的重出（`fromSpec`），不再为这份响应多起一轮「读懂数据」
      reask(
        (a) => {
          const o = { ...a }
          if (pin) o.group = pin
          if (names && names.length > 0) o.group_keep = [...names]
          else delete o.group_keep
          return o
        },
        pin ? { autoPicks: { ...get().autoPicks, group: pin } } : {},
        true,
      )
      keepRollback = { prev }
    },

    thumbSettled: (session, id, ok) => {
      // 还原出来的草稿：原来到了的缩略图现在取不到（会话已没 / 文件变了）= 旧会话不能用，静默带着现有答案重新出候选（只一次）
      if (!ok && session === restoredSession && get().session === session && get().thumbs[id] === 'ready') {
        restoredSession = null
        if (!get().drawingId) reask((a) => a, {}, true)
        return
      }
      if (get().session !== session || get().thumbs[id] !== 'pending') return
      const thumbs = { ...get().thumbs, [id]: ok ? ('ready' as ThumbState) : ('failed' as ThumbState) }
      // 一张都没画出来：走「这次没画出来」那一屏
      const allFailed = get().candidates.length > 0 && get().candidates.every((c) => thumbs[c.id] === 'failed')
      set(allFailed ? { thumbs, phase: 'failed', error: null } : { thumbs })
      // 图到了才问：这张图上还有没有画不出的字（只读已登记的候选，失败 = 当作没有，不打扰）
      const cand = ok ? get().candidates.find((c) => c.id === id) : undefined
      if (cand) {
        void aiDataThumbnailFacts(cand.thumbnail_url, currentProjectId())
          .then((f) => {
            if (f.glyphs_missing && get().session === session) set({ glyphGaps: { ...get().glyphGaps, [id]: true } })
          })
          .catch(() => undefined)
      }
    },

    draw: async (id) => {
      const sid = get().session
      if (!sid || get().drawingId || get().phase !== 'ready') return // 没有候选 / 正在画：不重复提交
      // 先把「正在画」摆出来（可能要排在批量出图的一份后面）；真正的提交在串行锁里做
      set({ drawingId: id, problem: null })
      const owner = drawOwner()
      await runExclusive(() => commit(sid, get().candidates, id, false, owner))
    },

    retry: async () => {
      const p = get().problem
      if (p?.kind === 'commit') {
        // 同一次点击的重试：请求号还在就复用；没有候选可提交（会话没了）就重新出候选
        const last = commitRid
        if (last) {
          const [session, id] = last.for.split('/')
          set({ drawingId: id!, problem: null })
          const owner = drawOwner()
          await runExclusive(() => commit(session!, [], id!, false, owner))
          return
        }
      }
      set({ problem: null })
      discardSession() // `run` 会把会话 id 清掉：旧会话不放弃就成了没人认领的
      await run({ keepChoices: true })
    },

    refreshUnderstandingChoice: async () => {
      const ep = epoch
      const mine = ++readSeq
      // 排在未完成的写之后（等的时候又有新的写开始就接着等）：读不会先于写到达后端、也吞不掉写的结果
      let seen: number
      do {
        seen = choiceStamp
        await writeChain
      } while (seen !== choiceStamp)
      if (ep !== epoch || mine !== readSeq) return
      try {
        const r = await aiDataChoiceGet(currentProjectId())
        if (ep !== epoch || mine !== readSeq || seen !== choiceStamp || writesInFlight > 0 || !r?.understanding) return
        applyChoice(r.understanding)
      } catch {
        /* 取不到就保持现状：下一次连接状态变化再问 */
      }
    },

    setUnderstandingChoice: async (body) => {
      const ep = epoch
      const mine = ++writeSeq
      choiceStamp += 1
      writesInFlight += 1
      const req = aiDataChoiceSet(body, currentProjectId())
      writeChain = writeChain.then(() => req.then(() => undefined, () => undefined))
      let r: Awaited<typeof req>
      try {
        r = await req
      } finally {
        writesInFlight -= 1
        choiceStamp += 1
      }
      // 后来又有一次写：以它为准（两次写在后端是按顺序落的）
      if (ep !== epoch || mine !== writeSeq || !r?.understanding) return
      applyChoice(r.understanding)
    },

    noteUnavailable: (unavailable) => {
      if (unavailable) {
        if (!get().sawUnavailable) set({ sawUnavailable: true })
        return
      }
      if (!get().sawUnavailable) return
      set({ sawUnavailable: false })
      get().rerunForConnection()
    },

    rerunForConnection: () => {
      const { selected, phase, drawingId, answers, autoPicks } = get()
      if (!selected || drawingId || quiet()) return
      // 候选请求还在途：它是按换 AI 之前的选择发的，回来的读懂数据结果不会被应用（`choiceGen`）；落定之后补跑一次（`propose` 收尾处）
      if (phase === 'loading') {
        pendingChoiceRerun = true
        return
      }
      if (phase !== 'ready' && phase !== 'nothing') return
      // 「用户动过下拉」与 `onUnderstood` 同一口径：自动套用写进 `answers` 的键（`autoPicks`）不算
      if (userTouched(answers, autoPicks)) return
      // 上一个 AI 自动填的答案要拿掉再发：后端见到 x / y / group / x_measure 就认为用户定了、不再问模型，新的 AI 就永远问不到；用户自己定的（上面已经拦下）才保留
      const strip = (a: Record<string, unknown>) => {
        const o = { ...a }
        for (const k of Object.keys(autoPicks)) if (k in o && sameValue(o[k], autoPicks[k])) delete o[k]
        return o
      }
      // 上一个 AI 改的表头行也退掉（用户点选的保留）。当前这份用的表头行变了：列也跟着变，要重新读表（顺序：先清完自动答案再 `run`，保留下来的 answers 已是清完的那份）
      if (rollbackAutoHeaders()) {
        discardSession()
        commitRid = null
        set((st) => ({ answers: strip(st.answers), autoPicks: {} }))
        void run({ keepChoices: true })
        return
      }
      reask(strip, { autoPicks: {} })
    },

    applySuggestion: () => {
      const sug = get().suggestion
      if (!sug || get().drawingId) return
      const d = diffSuggestion(sug, get().roles, get().headerRowUsed, headerFixed(), get().answers)
      if (!d) {
        set({ suggestion: null })
        return
      }
      applyDiff(d)
    },

    selectPreview: (id) => {
      const c = get().candidates.find((x) => x.id === id)
      if (c && get().thumbs[id] === 'ready') set({ previewKey: candidateIdentity(c) })
    },

    applyPrepared: (sid, round) => {
      const key = `${sid}#${round}`
      if (!get().selected || get().group || get().drawingId) return false
      if (get().preparedKey === key) return true
      stopUnderstanding() // 整理好的表不起「读懂数据」；原始文件上还没回来的结果不再套用
      // 换了一张表：旧的列选择 / 建议都不再适用（建议的画法由后端按这张表给）
      reask((a) => (a.look ? { look: a.look } : {}), { prepared: sid, preparedKey: key, preparedInfo: null, autoPicks: {}, suggestion: null, understanding: false, previewKey: null, mixed: null, errorConfirmed: false }, true)
      return true
    },

    clearPrepared: () => {
      if (get().prepared == null) return
      void run()
    },

    noteUserText: (path, text) => {
      const said = text.trim().slice(0, 400)
      if (!said || get().selected?.path !== path || said === get().userText) return
      set({ userText: said })
      // 这份表正挂着「配对测量 · 还不确定」（后端替用户答了不确定）：那句话可能就是答案，立刻带着它重出一次（不起「读懂数据」）；别的情况什么都不动
      if (get().phase === 'ready' && get().designAsked === 'paired' && get().answers.design === undefined && !get().drawingId) reask((a) => a, {}, true)
    },

    setReference: async (file) => {
      if (!get().selected || get().drawingId) return
      referenceSeq += 1
      const seq = { current: () => referenceSeq }
      const { pj, still: current } = capture(seq)
      const { selected, group } = get()
      // 读图途中换了文件：迟到的画法不套到另一份数据上
      const still = () => current() && get().selected === selected && get().group === group
      if (get().referenceState !== 'reading') settledReference = 'look' in get().answers ? get().reference : null
      set({ reference: null, referenceState: 'reading' })
      /** 读图期间点了出图（或已经画完、草稿收起了）：那一份会话不动，这张参考图不套用 */
      const drawn = () => {
        const { drawingId, draftOpen } = get()
        if (!drawingId && draftOpen) return false
        set({ reference: settledReference, referenceState: drawingId ? 'failed' : null })
        return true
      }
      try {
        const got = await prepareAttachment(file)
        if (!got.ok || got.item.kind !== 'image') throw new Error('reference_unreadable')
        const { name, blob } = got.item
        const b64 = await blobToBase64(blob)
        const image = `data:${blob.type};base64,${b64}` // 框里要看得清，不用附件那种小缩略图
        if (!still() || drawn()) return
        set({ reference: { name, image, panels: 1 } })
        const { look } = await aiDataFigureLook(b64, pj)
        if (!still() || drawn()) return
        // 参考图比之前点的「目的」晚：以它为准；预览放回新的第一名
        reask(({ purpose: _was, ...a }) => ({ ...a, look }), { previewKey: null, referenceState: null, reference: { name, image, panels: look.panels ?? 1 } }, true)
      } catch (e) {
        if (!still() || drawn()) return
        const code = e instanceof ApiError ? codeOf(e) : 'reference_unreadable'
        const state = code === 'no_connection' || code === 'no_vision' ? code : code?.startsWith('reference_') ? 'unreadable' : 'failed'
        set({ reference: null, referenceState: state })
        // 原来有一张、换的这张没读成：旧画法也去掉，界面上没有参考图就不照它画
        if ('look' in get().answers) get().clearReference()
        set({ referenceState: state })
      }
    },

    clearReference: () => {
      if (get().drawingId) return
      referenceSeq += 1
      const had = 'look' in get().answers
      set({ reference: null, referenceState: null, lookResult: null })
      if (had) reask(({ look: _look, ...a }) => a, { previewKey: null }, true)
    },

    setConfirm: (key, value) => {
      if (get().drawingId) return
      const was = get().answers[key]
      // 「目的」是用户点的，和 `error` / `design` 一样只由右栏这一行写、不进 `autoPicks`（换 AI 重跑清的是自动答案，它保留）；
      // 用户点过的值一直带着发，生不生效由后端定（这批候选里没有它的族就当没点，`purpose.code` 回到假设），界面显示以响应的 `purpose.code` 为准
      // 「不确定」是没人答过时的默认：从没答过又选「不确定」= 什么都没变
      if (key === 'design' && value === 'unsure' && was === undefined) return
      if (was === value && key !== 'error') return
      // 与换规范同一条路：重出候选、不动 `autoPicks`、这一轮「读懂数据」已起过就不再起（模型读的是数据，不是这两个答案）
      // 只有换「目的」才把预览放回新的第一名（用户就是想看「按这个目的该先看哪张」）；换误差类型等别的确认项，预览仍跟着同一张候选走
      reask((a) => ({ ...a, [key]: value }), key === 'purpose' ? { previewKey: null } : {}, true)
    },

    setSignif: (value) => {
      if (get().drawingId || JSON.stringify(get().answers.signif ?? null) === JSON.stringify(value)) return
      // 与误差类型同一条路：只重画，预览仍跟着同一张候选，不再起「读懂数据」
      reask((a) => {
        const { signif: _old, ...rest } = a
        return value ? { ...rest, signif: value } : rest
      }, {}, true)
    },

    setSpecBinding: (binding) => {
      // 出图中：提交用的是已经出好的那一批（同一份规范），这时换了会让「画出来的」与「选的」对不上——不接受（界面也是禁用的）
      if (get().drawingId) return
      const was = get().specBinding
      if (get().bindingCaptured && sameDraftBinding(was, binding)) return
      // 新的一份：旧期刊的栏宽 / 字号不能挂在新名字下面，先清；不碰 `answers` / `autoPicks`——这不是用户动了下拉
      set({ specBinding: binding ? structuredClone(binding) : null, bindingCaptured: true, figureStyle: null, specFallback: false })
      if (!get().selected) return
      const ph = get().phase
      // 有候选（或正在出 / 刚失败 / 没画出来）才有东西可重出；读表中的那一轮出候选时自己会读到新的绑定，其余阶段只存着
      if (ph === 'ready' || ph === 'loading' || ph === 'nothing' || ph === 'failed') reask((a) => a, {}, true)
    },

    cancelRead: async () => {
      const { phase, selected, readRid } = get()
      if (phase !== 'reading' && phase !== 'loading') return
      const ep = epoch
      const mine = runSeq
      /** 退路：取消端点不可用 / 请求还没登记上——前端不再等这次请求（后端会自己跑完，结果被丢掉） */
      const walkAway = () => {
        if (ep !== epoch || mine !== runSeq) return
        readCtl?.abort()
        readCtl = null
        runSeq += 1
        proposeSeq += 1
        commitRid = null
        discardSession()
        if (selected) overviewSeq.set(overviewKeyOf(selected, get().headerRows), (overviewSeq.get(overviewKeyOf(selected, get().headerRows)) ?? 0) + 1)
        markCancelled()
      }
      /** 取消请求回来得晚（或失败）时原请求可能已经读完、候选都出来了：那就以原请求为准，不能再把好结果换成「已取消」 */
      const stillWaiting = () => get().phase === 'reading' || get().phase === 'loading'
      if (!readRid) return walkAway()
      try {
        const r = await aiDataProgressCancel(readRid, currentProjectId())
        // 真的标成取消了：原请求随后回 409，由它收尾（见 `propose` / `run`）；已经读完（赛跑）就让原请求照常往下走
        if (r.cancelled) return
        if (r.state === 'none' && stillWaiting()) walkAway()
      } catch {
        if (stillWaiting()) walkAway()
      }
    },

    dismissProblem: () => set({ problem: null }),

    redraw: () => {
      const f = get().fresh
      set({ fresh: null })
      host.dismissAddedNote()
      if (f) get().select(f.file)
    },

    adoptFresh: (canvasId) => {
      const f = get().fresh
      if (f && f.canvasId == null && canvasId !== f.from) set({ fresh: { ...f, canvasId } })
    },

    clear: () => {
      epoch += 1
      autoHeaderStale = false
      dropAllKept()
      stopUnderstanding()
      inheritOff?.()
      inheritOff = null
      groupFresh.clear()
      chatsSeeded.clear()
      filesDirty = false
      commitRid = null
      overviewSeq.clear()
      useFigureOriginStore.getState().clear()
      set({ ...initial })
    },
  }
})

/**
 * 「点选误差线换类型」（`figureOriginStore`）与挑数据块的小图（`BlockPicker`）要多开一个后端候选会话：当前草稿 1 个 + 留存最多 `KEEP_MAX` 个 + 它这个 = 7，
 * 超过后端的 `MAX_SESSIONS`（6）就会悄悄删最老的——可能正是用户开着的草稿。所以先把留存的丢到只剩 `KEEP_MAX - 1` 个（最旧的先丢、同时放弃它的后端会话；
 * 留存本来就只是「切回来不用重读」的缓存，丢了之后切回去静默重出）。当前草稿的状态一个字不动。
 */
export function reserveBackendSession(): void {
  while (kept.length > KEEP_MAX - 1) {
    const e = kept[0]!
    kept = kept.slice(1)
    if (e.snap.session) void aiDataFigureDiscard(e.snap.session, e.pj).catch(() => undefined)
  }
}

// 「数据」临时标签激活 = 画布被盖住：同步给画布动作的让位判据（`store/canvasCover`），键盘 / 系统菜单 / 剪贴板 / 顶栏撤销都读它
useDataFigureStore.subscribe((s, prev) => {
  if (s.draftActive !== prev.draftActive) setCanvasCovered(s.draftActive)
})
