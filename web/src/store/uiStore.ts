import { cancelArtifactEntry, clearArtifactEditIntent } from '@/lib/artifactValidation'
import { create } from 'zustand'
import { pushRecent } from '@/lib/commandRanking'
import type { UiMessage } from '@/i18n'
import type { DiskDocumentSummary } from '@/lib/api'
import { emitActivity } from '@/lib/activity'
import { createDismissTimer } from '@/lib/dismissTimer'
import { useDialogLayerStore } from './dialogLayerStore'
import type { Severity } from '@/lib/profile'
import type { ProblemCursor, ProblemDrill, ProblemScope, ProblemView } from '@/lib/problemList'
import { drillKey } from '@/lib/drillKey'
import { applyTheme, isThemePref, type ThemePref } from '@/lib/theme'
import { appliedUiScale, applyUiScale, isUiScale, onUiScaleApplied, type UiScale } from '@/lib/uiScale'

export type LeftTab = 'workspace' | 'assets' | 'data' | 'outline' | 'elements' | 'style' | 'problems'
/** 2026-10 审计 A3：画布 + 图层合成一棵「大纲」（图内元素仍是独立的「图内」页签）；旧版本机偏好里的 canvases / layers 落到它上面 */
const LEGACY_OUTLINE_TABS: readonly string[] = ['canvases', 'layers']
/** 右栏三模式：属性 / 改图助手 / 画布设置 */
export type RightTab = 'properties' | 'assistant' | 'canvas' | 'timeline' | 'review'
export type Tool =
  | 'select'
  | 'text'
  | 'arrow'
  | 'rect'
  | 'ellipse'
  | 'line'
  | 'triangle'
  | 'diamond'
  | 'polygon'
  | 'brace'
  | 'star'
  | 'arc'
  | 'pen'
  /** 铅笔（ADR 0185 M8）：按下拖动画一笔，松手拟合成贝塞尔 */
  | 'pencil'
  /** 吸管（ADR 0185 第二批）：点画布上的东西，把它的填充 / 描边色给选区 */
  | 'eyedropper'
/** 工作区断点：≥1440 可双栏钉住 / 1024–1439 左右互斥 / <1024 覆盖式抽屉 */
export type WorkspaceLayout = 'wide' | 'medium' | 'narrow'

/** 「画布文件」弹窗的三种来路：另存为（⇧⌘S）/ 第一次 ⌘S 存进项目 / 打开 */
export type LayoutIntent = 'save' | 'saveToProject' | 'load'

/** 409 `external_change` 的那份裁决材料（后端 `_external_change` 的形状） */
export interface LayoutConflict {
  name: string
  revision: string
  summary: DiskDocumentSummary | null
}

/**
 * 参与「一次只显示一个主对话框」的三个主对话框（审计 T35）。
 * 导出 → 设置 → 论文样式是一条前进 / 返回的小流程，不是三层叠着的浮层。
 */
/** 问题面板此刻指着的那个对象（`issueHover`）；对象身份即主人，见 `releaseIssueHover` */
export interface IssueHover {
  objectId: string
  gid: string | null
}

export type MainDialog = 'export' | 'settings' | 'styles'
/** 准备引导卡的呈现（T13b）：展开 / 角标 / 收起 */
export type GuideCardMode = 'card' | 'pill' | 'closed'

/**
 * 这个主对话框此刻是不是被栈里更靠上的那个盖着。**判据只看栈**：直接
 * `setState({ settingsOpen: true })` 而没入栈的（旧用例 / 旁路）照常显示。
 */
export function dialogCovered(stack: readonly MainDialog[], id: MainDialog): boolean {
  const at = stack.indexOf(id)
  return at >= 0 && at < stack.length - 1
}

/** 入栈：已经在栈里的挪到栈顶（同一个对话框不会出现两次） */
const pushDialog = (stack: readonly MainDialog[], id: MainDialog): MainDialog[] => [
  ...stack.filter((d) => d !== id),
  id,
]
const popDialog = (stack: readonly MainDialog[], id: MainDialog): MainDialog[] =>
  stack.filter((d) => d !== id)

/** 本机界面偏好的存储键。`index.html` 里那段开机脚本也读它（先挂 `data-theme`），`themeBoot.test` 对拍两边 */
export const UI_PREFS_KEY = 'tavotto.ui'
const LS_KEY = UI_PREFS_KEY

export const LEFT_MIN = 280
export const LEFT_MAX = 360
export const LEFT_DEFAULT = 300
/**
 * 右栏 320–480px（默认 360）。296–320 的旧宽度装不下「可见标签 + 控件」的
 * 检查器排版——字体/字号只能挤成无标签的一行（见 docs/ux/INSPECTOR_REDESIGN.md
 * 的 P2/P3），所以下限抬到 320、上限放到 480，默认 360。
 */
export const RIGHT_MIN = 320
export const RIGHT_MAX = 480
export const RIGHT_DEFAULT = 360
/** 常驻图标轨道宽度 */
// 64（2026-09-30 重设计）：轨钮下面写短名，44 放不下两个汉字 + 两侧留白
export const RAIL_W = 64

/**
 * 工作区断点。画布是主角，窄下来时先让侧栏让路，而不是压缩画布：
 * - ≥1280 左右可同时钉住（1366×768 是最常见的笔记本档位，左树 + 画布 +
 *   属性栏必须共存——否则「左边找对象、右边改属性」变成来回开关侧栏）；
 * - 1024–1279 左右互斥，同时只留一侧：两栏 + 轨道至少 644px，双停靠会把
 *   画布压破 600px；
 * - <1024 侧栏改成盖在画布上的抽屉，画布宽度完全不受影响。
 *
 * 放在 store 里而不是 useWorkspaceLayout：初始 persisted 状态就要按当前窗口
 * 宽度裁一次（见 readPersisted），hook 反过来 import store，搁那边会成环。
 */
export const WIDE = 1280
export const MEDIUM = 1024

export const layoutFor = (w: number): WorkspaceLayout =>
  w >= WIDE ? 'wide' : w >= MEDIUM ? 'medium' : 'narrow'

/**
 * 窗口本身够宽（按 100% 界面大小算 ≥ WIDE），只是放大界面之后落进了 medium。这时属性栏没表过态也按固定算：
 * 调大界面字号不该让原来并排的属性栏变成盖住图的浮层（维护者 2026-12-30 定）。
 */
const roomyFor = (w: number): boolean => appliedUiScale() > 1 && w * appliedUiScale() >= WIDE

/**
 * 左栏此刻算不算「固定」（选中对象 / 加完图后不自动收起素材抽屉）。只在 wide 成立：
 * 用户没表过态（`null`）时 ≥1280 默认固定，< 1280 的窗口放不下两栏并排。
 */
export const isLeftPinned = (s: Pick<Persisted, 'leftPinned'> & { layout: WorkspaceLayout }): boolean =>
  s.layout === 'wide' && (s.leftPinned ?? true)

/**
 * 属性栏算不算「固定」：没表过态时 ≥1280（或只因放大界面才不足 1280，`roomy`）默认固定、更窄默认不固定（见 `isRightOverlay`）；
 * 用户显式选过的值永远优先。
 */
export const isRightPinned = (s: Pick<Persisted, 'rightPinned'> & { layout: WorkspaceLayout; roomy?: boolean }): boolean =>
  s.rightPinned ?? (s.layout === 'wide' || (s.layout === 'medium' && !!s.roomy))

/**
 * 属性栏是不是盖在画布上的覆盖层（不挤占画布）：< 1024 一律是；1024–1279 只在没固定时是
 * （2026-10 UI 审计 G1：1093×614 下 360px 的右栏把画布挤掉一半）。固定了照旧挤占。
 */
export const isRightOverlay = (s: Pick<Persisted, 'rightPinned'> & { layout: WorkspaceLayout; roomy?: boolean }): boolean =>
  s.layout === 'narrow' || (s.layout === 'medium' && !isRightPinned(s))

/** 窗口窄于此值，左轨只留图标（标签文字进气泡 / 可达名） */
export const RAIL_ICON_ONLY = 1180

/**
 * 通知轨上「一条状态」的全部字段。store 里平铺着的那一份是**最新**的一条；`statusBeside` 是被它挤开、
 * 但还得留在屏上的那一条（见 `besideAfter`）。
 */
export interface StatusEntry {
  status: UiMessage
  statusTone: StatusTone
  statusSticky: boolean
  statusPassive: boolean
  statusOwner: string | null
  statusAction: StatusAction | null
  statusSecondaryAction: StatusAction | null
  statusModalEpoch: number
  statusCopyDetail: string | null
  statusSubline: UiMessage | null
  statusSublinePath: string | null
  statusList: string[] | null
}

const NO_STATUS = {
  status: null,
  statusTone: 'info' as StatusTone,
  statusSticky: false,
  statusPassive: false,
  statusOwner: null,
  statusAction: null,
  statusSecondaryAction: null,
  statusModalEpoch: 0,
  statusCopyDetail: null,
  statusSubline: null,
  statusSublinePath: null,
  statusList: null,
}

/** 常驻：错误，或声明了 `sticky` 的提醒——只有用户关掉或它的主人撤掉才走 */
const isHeld = (e: StatusEntry) => e.statusTone === 'error' || e.statusSticky

const entryOf = (s: StatusEntry | (Omit<StatusEntry, 'status'> & { status: null })): StatusEntry | null =>
  s.status
    ? {
        status: s.status,
        statusTone: s.statusTone,
        statusSticky: s.statusSticky,
        statusPassive: s.statusPassive,
        statusOwner: s.statusOwner,
        statusAction: s.statusAction,
        statusSecondaryAction: s.statusSecondaryAction,
        statusModalEpoch: s.statusModalEpoch,
        statusCopyDetail: s.statusCopyDetail,
        statusSubline: s.statusSubline,
        statusSublinePath: s.statusSublinePath,
        statusList: s.statusList,
      }
    : null

/**
 * 新的一条 `next` 到了，旁边该留谁（至多一条）：
 *  - 同一个主人的旧话一律作废（进度 → 结果能换掉自己那条错误）；
 *  - 常驻的（错误 / `sticky`）不被普通提示顶掉，挪到旁边；
 *  - 错误到来时，带按钮（撤销、重试）或 `sticky` 的提示挪到旁边，入口不丢；
 *  - 错误只留最新的一条。
 */
function besideAfter(
  current: StatusEntry | null,
  beside: StatusEntry | null,
  next: StatusEntry,
): StatusEntry | null {
  const sameOwner = (e: StatusEntry) => e.statusOwner !== null && e.statusOwner === next.statusOwner
  const isError = next.statusTone === 'error'
  if (current && !sameOwner(current)) {
    if (!isError && isHeld(current)) return current
    if (isError && current.statusTone !== 'error' && (current.statusSticky || current.statusAction)) return current
  }
  if (!beside || sameOwner(beside)) return null
  return isError && beside.statusTone === 'error' ? null : beside
}

/** 这个动作按钮此刻还在通知轨上（最新那条或旁边留着那条） */
export const statusActionShown = (action: StatusAction): boolean => {
  const s = useUiStore.getState()
  return s.statusAction === action || s.statusBeside?.statusAction === action
}

interface Persisted {
  /**
   * 偏好版本号。默认值改动过一次（右栏由「等选中再弹」改成常驻），老用户
   * 本机存的是旧默认，直接改 DEFAULTS 对他们等于没改——按版本号补一次。
   */
  prefsVersion: number
  leftOpen: boolean
  /** 左抽屉宽度（px），素材卡片列数靠它决定 */
  leftWidth: number
  /** 右栏宽度（px） */
  rightWidth: number
  /**
   * 钉住：宽屏下选中对象时不自动收起该侧。**三态**：`null` = 用户没表过态，按窗口宽度取默认
   * （`isLeftPinned` / `isRightPinned`）；`true` / `false` = 用户在设置或面板头亲手选的，永远优先。
   * 此前默认值直接写成 false / true 并随每次 persist 落进本机，「没设过」与「设为关」分不出来。
   */
  leftPinned: boolean | null
  rightPinned: boolean | null
  /** 网格间距（mm） */
  gridSize: number
  /** 吸附总开关与三类吸附目标 */
  snapEnabled: boolean
  snapToGrid: boolean
  snapToGuides: boolean
  snapToObjects: boolean
  /** 参考线锁定后不可拖动 */
  guidesLocked: boolean
  /** 显示页面安全区域（页边距）参考框 */
  showSafeArea: boolean
  /** 命令面板最近用过的命令 id，最近一次在前（审计 T50）；本机偏好，不进文档 */
  recentCommands: string[]
  /**
   * 拖动子图时带上随行元素：被手动摆过位置的标题 / 轴标签 / 图例，
   * 以及色条轴、twinx 的孪生轴。关掉就只动子图本身。
   */
  dragAxesWithCompanions: boolean
  rightOpen: boolean
  leftTab: LeftTab
  rightTab: RightTab
  showRulers: boolean
  showGrid: boolean
  /**
   * 外观（设置 › 通用 › 外观）：跟随系统 / 浅色 / 深色（2026-10-07 暗色主题，`lib/theme.ts`）。
   * 本机偏好，不进文档；「界面看起来不对？」那颗重置**不**动它——它是用户亲口选的外观，不是排布。
   */
  theme: ThemePref
  /** 界面大小（设置 › 通用，只有桌面版）：整页缩放的百分比（`lib/uiScale.ts`）。与外观同样不算排布，重置不动它 */
  uiScale: UiScale
}

export const PREFS_VERSION = 3

const DEFAULTS: Persisted = {
  prefsVersion: PREFS_VERSION,
  // 素材抽屉 + 右栏都开着：属性栏是编辑过程持续要看的，让它常驻
  leftOpen: true,
  leftWidth: LEFT_DEFAULT,
  rightWidth: RIGHT_DEFAULT,
  leftPinned: null,
  rightPinned: null,
  gridSize: 10,
  snapEnabled: true,
  snapToGrid: false,
  snapToGuides: true,
  snapToObjects: true,
  guidesLocked: false,
  showSafeArea: false,
  recentCommands: [],
  dragAxesWithCompanions: true,
  rightOpen: true,
  leftTab: 'assets',
  rightTab: 'properties',
  showRulers: true,
  showGrid: true,
  theme: 'system',
  uiScale: 100,
}

/**
 * 用户对「左右两侧要不要常驻」的**偏好**，与此刻实际开着没开分开记。
 *
 * 两者会分开正是因为界面必须响应窗口：互斥断点上打开一侧要收起另一侧、
 * 窄屏开机不铺覆盖层。那些都是**这一刻的排布**，不是用户说过的话。
 *
 * 不分开的后果是真的：把窗口拖窄一次（左抽屉自动让位），此后**任何一次**
 * persist（改个网格、拖个宽度）都会把 `leftOpen: false` 当成偏好写进本机，
 * 于是回到大屏、重启之后，常驻的左栏再也回不来了——而用户从没关过它。
 *
 * 写进偏好的只有用户自己的动作与产品规则（素材抽屉挑完让位给属性栏）；
 * 响应式让位一律不写。
 */
let prefOpen = { left: DEFAULTS.leftOpen, right: DEFAULTS.rightOpen }
/** 「留在助手页」窗口的截止时刻（`performance.now()`）：从助手对话里新建图时，新图被选中不把右栏切到属性页（见 `holdAssistant`） */
let assistantHoldUntil = 0

function readPersisted(): Persisted {
  let saved: Partial<Persisted> | null = null
  try {
    const raw = localStorage.getItem(LS_KEY)
    if (raw) saved = JSON.parse(raw) as Partial<Persisted>
  } catch {
    /* 用默认值 */
  }
  let state: Persisted = saved ? { ...DEFAULTS, ...saved } : DEFAULTS
  // v0 → v1：右栏改成默认常驻。老用户本机躺着 rightPinned:false，不补一次
  // 的话「默认常驻」对他们永远不生效；补完盖上版本号，之后用户自己关了就
  // 一直是关的。
  // 判据取 saved 而不是合并后的 state：DEFAULTS 里的 prefsVersion 会把
  // 「老 blob 没有这个键」这件事补没了，那样迁移永远不触发。
  if (saved && (saved.prefsVersion ?? 0) < PREFS_VERSION) {
    const from = saved.prefsVersion ?? 0
    // v0 → v1 那一档只对真正的 v0 用户跑：v1 用户自己关掉的右栏是主动偏好，
    // v2 迁移不得再把它掰回来。
    if (from < 1) state = { ...state, rightOpen: true, rightPinned: true }
    // v1 → v2：右栏可用范围从 296–320 放宽到 320–480，默认 360。旧 blob 里
    // 的宽度必然 ≤320（老上限），全部迁到新默认——那是旧约束的产物，不是
    // 用户的主动偏好；迁完盖版本号，用户此后拖出的宽度原样保留。
    if (from < 2 && (state.rightWidth ?? 0) <= 320) {
      state = { ...state, rightWidth: RIGHT_DEFAULT }
    }
    // v2 → v3：钉住改三态。右栏旧默认 true 一直随 persist 落盘，与「用户亲手钉住」分不出来，
    // 而它决定 < 1280 时右栏是否挤占画布——等于旧默认的 true 当「没表过态」（null）；
    // 不同于旧默认的值（false）必是亲手选的，原样保留。左栏旧默认 false 同理分不出来，
    // 但把它改成 null 会把宽屏用户亲手关掉的固定翻成开，宁可不动（新装才享受新默认）。
    if (from < 3 && saved.rightPinned === true) state = { ...state, rightPinned: null }
    state = { ...state, prefsVersion: PREFS_VERSION }
  }
  // 时间线页签依赖「打开了哪份排版」，是会话态：刷新后不带着它启动（落回属性页）
  // 审阅页签同理：只在这张图 / 排版真有分享记录时才存在，刷新后不带着它启动
  if (state.rightTab === 'timeline' || state.rightTab === 'review') state = { ...state, rightTab: 'properties' }
  // 版本号相同也要收进合法区间：手工改过 localStorage / 未来回滚都不该让
  // 界面拿到一个画不出来的宽度
  state = {
    ...state,
    // 手改过 / 未来版本写进来的未知外观值当「跟随系统」
    theme: isThemePref(state.theme) ? state.theme : DEFAULTS.theme,
    uiScale: isUiScale(state.uiScale) ? state.uiScale : DEFAULTS.uiScale,
    // 「数据」抽屉是实验功能、依赖项目里的数据清单：重启后不带着它启动（落回素材）
    leftTab: LEGACY_OUTLINE_TABS.includes(state.leftTab as string) ? 'outline' : state.leftTab === 'data' ? 'assets' : state.leftTab,
    leftPinned: typeof state.leftPinned === 'boolean' ? state.leftPinned : null,
    rightPinned: typeof state.rightPinned === 'boolean' ? state.rightPinned : null,
    rightWidth: Math.min(RIGHT_MAX, Math.max(RIGHT_MIN, state.rightWidth)),
    leftWidth: Math.min(LEFT_MAX, Math.max(LEFT_MIN, state.leftWidth)),
  }
  // 偏好在**响应式裁剪之前**定格：下面那一刀是「这台机器此刻的窗口太窄」，
  // 不是用户的意思。
  prefOpen = { left: state.leftOpen, right: state.rightOpen }
  // 窄屏下右栏是盖在画布上的覆盖层，开机就铺满等于把画布藏了；常驻标记留着，
  // 拉宽窗口自然生效。
  // 1024–1279 里没固定的右栏同样是覆盖层（G1），开机同样不铺。
  if (typeof window !== 'undefined' && isRightOverlay({ ...state, layout: layoutFor(window.innerWidth), roomy: roomyFor(window.innerWidth) })) {
    state = { ...state, rightOpen: false }
  }
  return state
}

/**
 * 一次等待用户点头的请求；resolve 由 ConfirmDialog 调用。
 *
 * 文案全部是**描述符**而不是翻译好的字符串：确认框可能挂着等用户很久，
 * 中途切了语言得跟着换。用户自己的内容（文件名、画布名）走 values 插值。
 */
/**
 * toast 的语气，决定图标（2026-10-07 审计 P0）：此前所有非错误状态一律打 ✓，「正在构建…」
 * 也打勾，读起来像已经做完了。
 *   - `info`（缺省）：中性的一句话（提示、没有可撤销的操作、已取消）——Info 图标；
 *   - `progress`：事情还在进行（正在构建 / 正在修复）——转圈；
 *   - `done`：报告一件**做成了**的事（已保存 / 已导出 / 渲染完成）——✓；
 *   - `error`：失败，常驻到用户关掉。
 * 只有 `error` 改变行为（不自动消失、走 assertive 播报）；其余三档只换图标。
 */
export type StatusTone = 'info' | 'progress' | 'done' | 'error'

/** toast 上的一个动作：标签是描述符（跟着语言走），`run` 由挂提示的那一处给 */
export interface StatusAction {
  label: UiMessage
  run: () => void
}

export interface ConfirmRequest {
  title: UiMessage
  body: UiMessage
  confirmLabel?: UiMessage
  cancelLabel?: UiMessage
  danger?: boolean
  /** 正文下面另起一段的次要文字（如后端的英文原因） */
  note?: UiMessage
  resolve: (ok: boolean) => void
}

/** 进裁剪那一刻的取景窗与包围盒；`crop` 缺省 = 那时整图未裁剪 */
export interface CropBaseline {
  id: string
  crop?: { x: number; y: number; w: number; h: number }
  x: number
  y: number
  w: number
  h: number
}

interface UiState extends Persisted {
  /** 当前 toast 的描述符；null = 没有 toast。切语言时 toast 跟着换 */
  status: UiMessage | null
  statusTone: StatusTone
  /**
   * 这条 toast 是不是**被动通知**（后台渲染完成 / 正在构建）。被动通知不许顶掉一条
   * 还挂着的非被动 toast：「已修复 8 项，可撤销」是用户点完按钮要读的那句，而修复
   * 一提交就触发重渲染，几十毫秒后回来的「渲染完成」会把它盖掉——用户什么都没看到。
   */
  statusPassive: boolean
  /**
   * 这条 toast 的主人（可选，`setStatus` 的 `owner`）。**错误 toast 不会自己消失**（要等用户点 ×），
   * 而它说的事情可能随后就不成立了——「无法渲染 Fig_labels」挂着，修好依赖后同一张图重新渲染成功，
   * toast 还在（2026-09-28 Windows 实测）。有主人的 toast 才能被同一个主人后来的结论撤掉
   * （`clearStatusOwnedBy`），别的图、别的类别的提示碰不到它。
   */
  statusOwner: string | null
  statusAction: StatusAction | null
  /** 第二个动作（`setStatus` 的 `secondaryAction`，如导出回执的「再次导出」）；null = 没有 */
  statusSecondaryAction: StatusAction | null
  /** 发出这条状态时的模态层代际（`dialogLayerStore.epoch`）：代际落后于当前打开的模态 = 弹窗前画布遗留提示 */
  statusModalEpoch: number
  /** 「复制详情」额外附在界面句子后面的一行（`setStatus` 的 `copyDetail`，如后端原话）；不显示，只进剪贴板 */
  statusCopyDetail: string | null
  /** 胶囊里主句下面的一行灰字（`setStatus` 的 `subline`，如一键排版的补充说明）；null = 没有 */
  statusSubline: UiMessage | null
  /** 第二行里的路径（`setStatus` 的 `sublinePath`）：显示串，嵌进 `subline` 句子的 `{{dir}}` 位置并做中间省略；null = 没有 */
  statusSublinePath: string | null
  statusList: string[] | null
  /** 这条是常驻提醒（`setStatus` 的 `sticky`）：不是错误也不自己走 */
  statusSticky: boolean
  /** 被最新一条挤开、仍留在轨上的那一条（见 `besideAfter`）；null = 没有 */
  statusBeside: StatusEntry | null
  /** 正在双击编辑的文字对象 */
  editingTextId: string | null
  /** 进入裁剪模式的面板 */
  cropTargetId: string | null
  /**
   * 进裁剪那一刻的取景窗与包围盒——「取消」要还原到**这里**，不是还原到
   * 「没有裁剪过」（审计 T26）。快照由 `actions.beginCrop` 拍，本 store 只存；
   * 任何**不**经 `beginCrop` 的进入 / 退出都会把它清成 null，那时取消降级为
   * 单纯退出裁剪态，不会拿一份过期快照去改文档。
   */
  cropBaseline: CropBaseline | null
  /** 进入图内元素编辑的面板（画布对象 id） */
  elementPanelId: string | null
  /** 图内选中的元素 gid（末位为主选；axes 可 shift 多选做对齐） */
  selectedGids: string[]
  /**
   * 定位之后那一下**短暂高亮**（`lib/issueFocus.ts` 写，`OverlaySvg` 画）。
   *
   * 与选中态分开：选中是用户的状态，高亮只是"我把你带到这儿了"的一次提示，
   * 到时自己消失。`token` 让连着定位同一个对象两次也能重新播一遍。
   * 高亮同时用**加粗虚线轮廓**表达，不只靠颜色（`reduced motion` 下不闪，
   * 静静地显示同样长的时间）。
   */
  issueHighlight: { objectId: string | null; gid: string | null; token: number } | null
  /**
   * 定位还**欠着**的那个属性字段（`lib/issueFocus.focusField` 写、找到落点或放弃时清）。
   *
   * 属性页据此把字段所在的「更多」/ 摘要行打开（`inspector/useLocateReveal`）：收起的折里不挂控件，
   * 落点根本不在 DOM 里。`gid` 为 null = 画布对象的属性页。
   */
  fieldLocate: { gid: string | null; prop: string; token: number } | null
  /**
   * 问题面板里**指着**哪一条（2026-10-07 设计审计 §9.4）：画布上给那个对象画一道悬停轮廓
   * （`canvas/IssueOverlay`），与画布自己的 hover 预示同一种画法。只是「我在看它」，不选中、
   * 不定位、不进文档；指针离开 / 焦点离开 / 那一行卸载 / 面板卸载就清。
   * **对象身份就是主人**：每次指上都是一个新对象，行撤销时用 `releaseIssueHover(它写下的那个)`
   * 比对后再清——行被修好 / 筛掉 / 换文档卸载时不触发 pointerleave / blur，靠这个撤；
   * 已经被别的行顶掉的就不动（Codex #832）。
   */
  issueHover: IssueHover | null
  /**
   * 画布上的问题标记（每张有问题的图右上角一枚等级记号，点它 = `openProblemAt`）。
   * 默认关：问题面板「⋯」里打开。会话状态，同 `problemFilter`。
   */
  problemPins: boolean
  /**
   * 问题面板的等级筛选（null = 不筛）。**UI 会话状态**：不进文档、不进
   * 撤销、不跨会话记——它是"我现在想看哪几类"，不是用户的长期偏好。
   */
  problemFilter: Severity[] | null
  /**
   * 问题面板的范围（`lib/problemList.ts`）：`null` = 没选过，跟着现场走——
   * 有正在编辑的图就看它，否则看整份排版。同 `problemFilter`，UI 会话状态。
   */
  problemScope: ProblemScope | null
  /**
   * 问题面板里「正在处理的那一条」。定位之后清单**留在原地**，这条带「当前」
   * 标记，底部给「下一项」——连续处理五条同类问题不必五次重开清单。会话状态。
   */
  problemCursor: ProblemCursor | null
  /**
   * 问题面板的卡片怎么分（按图 / 按类别）与点进了哪一张（null = 卡片总览）。
   * 会话状态，同 `problemFilter`。换范围时退回总览：那张卡片在新范围里未必还在。
   */
  problemView: ProblemView
  problemDrill: ProblemDrill | null
  /**
   * `problemDrill` / `problemCursor` 写下时的现场（`problemList.problemContextKey`）。
   * **读的一方**拿此刻的现场比：对不上 = 回到总览、没有游标——换项目、换当前图不需要
   * 谁记得来清（面板被卸载时也照样成立）。写的一方必须带上现场。
   */
  problemContext: string | null
  /**
   * 修复正在跑（后端事务要真实渲染，几秒钟）。问题面板据此把「全部处理」与每行的
   * 「修复」都置灰，免得第二轮拿着第一轮还没提交的旧文档当基准。会话状态。
   */
  fixing: boolean
  /** 当前绘制工具，画完自动回到 select */
  tool: Tool
  exportOpen: boolean
  layoutOpen: boolean
  /** 论文样式弹窗 */
  stylesOpen: boolean
  /**
   * 打开论文样式时预选哪一条已存样式（设置「应用到当前图」带过来的那一条）；
   * null = 不预选。**它是打开那一刻的意图，不是偏好**——关掉就清。
   */
  stylesPresetId: string | null
  /**
   * 主对话框栈。栈顶那个显示；下面的**隐藏不销毁**——`exportOpen` /
   * `settingsOpen` / `stylesOpen` 仍为 true、Radix 那层仍挂着、表单状态照旧，
   * 只是看不见（`Dialog` 的 `covered`）。栈顶关掉后下一层原样回来，焦点由
   * Radix 还给打开子步骤的那颗按钮（它一直挂着，不需要找孪生节点）。
   * Esc 与 Tab 只归栈顶：Radix 的 DismissableLayer / FocusScope 各自维护一个栈。
   */
  dialogStack: MainDialog[]
  /**
   * 「项目接入状态」对话框（Prompt 08 的 readiness center）。
   *
   * 名字留着没改：它是这个对话框**唯一**的开关，项目菜单、设置页、素材说明条
   * 与画布上的「为什么不能编辑？」都在用它。再造一个同义标志等于给同一件事两个
   * 出处；聚焦哪一张图由 `projectReadinessStore.focusId` 管，那是另一件事。
   */
  registryOpen: boolean
  /**
   * 准备引导卡（T13b，画布右下的浮动卡）此刻怎么呈现：`card` 展开、`pill` 缩成角标、`closed` 收起。**只是呈现**：
   * 扫描事实在 `projectScanStore`，会话、订阅与报告在 `projectPreparationStore`；缩成角标 / 收起都不取消任何后台工作
   * （取消是会话的 `cancel` 动作）。收起时等作答的 input 由原对话框接着展示；缩成角标时脚本一发问卡就自动展开。
   * 「每个项目自动弹一次」的标记在 `lib/guideCardSeen.ts`（本机，按项目）。这是它**唯一**的开关；不进持久化。
   */
  guideCard: GuideCardMode
  /**
   * 「渲染环境」对话框：`EngineEnvironmentCard` 的独立出口。脚本区「可能需要原环境」
   * 那一组的「选择渲染环境」直接开它，不把用户扔进设置页去找那张卡（卡在设置里
   * 住在「诊断」页、环境正常时还折叠在技术详情里）。这是它**唯一**的开关。
   */
  engineEnvOpen: boolean
  /** 打开「渲染环境」弹窗时直接展开「使用其他 Python 环境」（缺依赖装不了时的主按钮）；弹窗关上即清 */
  engineEnvPick: boolean
  /** 快捷键帮助 */
  shortcutHelpOpen: boolean
  /** 设置面板 */
  settingsOpen: boolean
  /** 高级版页（ADR 0193 §八）：独立对话框，不入 `dialogStack`（不叠在导出 / 设置之上） */
  proOpen: boolean
  /** 打开设置时直接跳到哪一节（如顶栏「有新版本」→ 检查更新）；null = 沿用上次 */
  settingsSection: string | null
  /**
   * 打开「画布文件」弹窗时用户想做的是哪件事，决定焦点落在保存还是载入。
   * `saveToProject` = ⌘S 时这份排版还没有项目文件（ADR 0096）：同一个命名表单，
   * 存进项目之后绑定，之后的 ⌘S 直接写回。
   */
  layoutIntent: LayoutIntent
  /**
   * ⌘S 写回绑定的项目文件时撞上外部修改（409 `external_change`）：弹窗带着这个
   * 岔口打开，出口与另存为那一屏同一个（「仍然覆盖」拿 409 里回的 hash 当基线）。
   */
  layoutConflict: LayoutConflict | null
  /** 全局确认框；由 askConfirm() 写入，ConfirmDialog 渲染 */
  confirm: ConfirmRequest | null
  /** 当前断点，由 useWorkspaceLayout 上报；侧栏互斥规则依赖它 */
  layout: WorkspaceLayout
  /** 只因放大了界面才不够宽（见 `roomyFor`）；不持久化 */
  roomy: boolean

  toggleLeft: () => void
  toggleRight: () => void
  setLeftTab: (tab: LeftTab) => void
  setRightTab: (tab: RightTab) => void
  setLeftWidth: (px: number) => void
  setRightWidth: (px: number) => void
  setLeftPinned: (v: boolean) => void
  setRightPinned: (v: boolean) => void
  /** 点图标轨道：同一项再点一次关抽屉，否则换页并打开 */
  railClick: (tab: LeftTab) => void
  /** 选中对象时的自动路由：素材抽屉让位、右栏进属性；正在看时间线时页签不动 */
  autoShowProperties: (opts?: { holdAssets?: boolean }) => void
  /**
   * 助手对话里点了「创建可编辑图」（ADR 0236 §三，用户 2026-12-09「从对话里新建图之后，右边面板留在助手页」）：
   * 这段时间里新图被选中不触发「回到属性页」，用户接着在对话里说改图的话。`ms` = 从现在起多久；0 = 立刻结束。只在此刻停在助手页时生效
   */
  holdAssistant: (ms: number) => void
  /** 助手输入框里有没有还没发出的话（只在内存里，助手面板写、卸载即清）：有的话选中对象不把它切走 */
  assistantDraft: boolean
  setAssistantDraft: (on: boolean) => void
  /** 选择清空：未钉住的属性栏不再占位 */
  autoHideProperties: () => void
  setCanvasPref: (patch: Partial<Persisted>) => void
  setShowRulers: (v: boolean) => void
  /** 设置 › 通用 › 外观：写偏好并当场把 `data-theme` 落到 `<html>` 上（`lib/theme.applyTheme`） */
  setTheme: (theme: ThemePref) => void
  /** 设置 › 通用 › 界面大小：请壳缩放并写偏好；壳没答应就回到原来那一档，控件不说假话 */
  setUiScale: (uiScale: UiScale) => void
  setShowGrid: (v: boolean) => void
  /**
   * 设置 › 通用「界面看起来不对？」：本机的界面偏好（侧栏开合 / 宽度 / 固定、标尺网格、吸附、
   * 命令面板最近项……`Persisted` 那一整份，外观 `theme` 与界面大小 `uiScale` 除外）**当场**回到默认并写回本机——此前只删掉存储里的那一份，
   * 要用户自己刷新才生效，而在刷新之前的任何一次 persist 又会把旧值写回去（2026-10-07 设计审计 §9.1）。
   */
  resetLayoutPrefs: () => void
  setStatus: (
    msg: UiMessage | null,
    tone?: StatusTone,
    opts?: {
      passive?: boolean
      owner?: string
      action?: StatusAction
      /** 排在 `action` 后面的第二个动作；没有 `action` 时不画 */
      secondaryAction?: StatusAction
      /** 错误胶囊上「复制」要多带的一行（后端原话）：复制出来是「界面句子 + 换行 + 它」；界面不显示 */
      copyDetail?: string
      /** 主句下面一行灰字（描述符，显示时才翻）；错误语气不画 */
      subline?: UiMessage
      /** 给了它，`subline` 句子里的 `{{dir}}` 由这条路径占位，宽度不够时中间省略（头尾都在） */
      sublinePath?: string
      /** 第二行只点得下前几项时的整张清单（已翻好的名字）：通知上多一个「详情」，点开后同一张卡里一项一行 */
      list?: string[]
      /**
       * 带动作却仍自己走的那种（导出成功的「已导出 … · 在文件夹中显示」）：给了它就按这个毫秒数收起，
       * 指针停在上面 / 焦点在它的按钮上照样不走表（`statusDismissTimer`）。错误语气不受它影响，仍常驻。
       */
      dismissMs?: number
      /**
       * 常驻提醒（语气不是错误）：「本次未写入」「没能确认已写入磁盘」这类，不能几秒后自己消失。
       * 用户点 × 或它的主人撤掉（`clearStatusOwnedBy`）才走。
       */
      sticky?: boolean
      /** 画布后台自己发生的事（自动重画）：弹窗开着时留在遮罩下的画布轨，不升到弹窗上面压住它的按钮；关掉弹窗照样看得到 */
      background?: boolean
    },
  ) => void
  /** 通知上的 ×：只收掉点的那一条（`setStatus(null)` 是两条一起清，只在复位时用）（`main` = 最新那条，`beside` = 挤开留着的那条） */
  dismissStatus: (slot: 'main' | 'beside') => void
  /**
   * 撤掉**这个主人**挂上的 toast；此刻挂着的不是它的（换成了别的图 / 别的类别的提示、或已被关掉）
   * 就什么都不做。主人是 `setStatus` 的 `owner`，由挂提示的那一处自己定（如 `renderFailureOwner`）。
   */
  clearStatusOwnedBy: (owner: string) => void
  /**
   * 撤掉主人以 `prefix` 开头的 toast（换项目时：`render.failed:` / `project.error:` 这些说的都是**旧项目**的事，
   * 没人会再撤它们——事件按 pj 过滤，新项目收不到旧项目的 `render.done`）。
   */
  clearStatusOwnedByPrefix: (prefix: string) => void
  setEditingText: (id: string | null) => void
  setIssueHighlight: (v: { objectId: string | null; gid: string | null } | null) => void
  setFieldLocate: (v: { gid: string | null; prop: string } | null) => void
  setIssueHover: (v: IssueHover | null) => void
  /** 比对后再清：此刻的 `issueHover` 还是 `v` 这个对象（同一身份）才撤，别的行写下的不动 */
  releaseIssueHover: (v: IssueHover) => void
  setProblemPins: (v: boolean) => void
  setProblemFilter: (v: Severity[] | null) => void
  setProblemScope: (v: ProblemScope | null) => void
  /** 命令面板跑完一条命令就记一笔（去重、最近在前、封顶） */
  pushRecentCommand: (id: string) => void
  /** 落游标要说明现场；现场换了，旧现场里点进的卡片一并作废 */
  setProblemCursor: { (v: null): void; (v: ProblemCursor, context: string): void }
  setProblemView: (v: ProblemView) => void
  /** 点进卡片要说明现场；现场换了、或同一现场换到另一支，旧游标一并作废。null = 回总览（连游标） */
  setProblemDrill: { (v: null): void; (v: ProblemDrill, context: string): void }
  /** 关掉设置、打开左栏「样式」面板（设置 › 样式页「用于当前画布」绑完之后去看结果） */
  openStylePanel: () => void
  setFixing: (v: boolean) => void
  setCropTarget: (id: string | null, baseline?: CropBaseline | null) => void
  setElementPanel: (id: string | null) => void
  setSelectedGid: (gid: string | null) => void
  /** 整组替换（图内元素框选用）；顺序即选择顺序，末位是主选 */
  setSelectedGids: (gids: string[]) => void
  toggleSelectedGid: (gid: string) => void
  setTool: (tool: Tool) => void
  setExportOpen: (v: boolean) => void
  setLayoutOpen: (
    v: boolean,
    intent?: LayoutIntent,
    opts?: { name?: string; conflict?: LayoutConflict | null },
  ) => void
  /** 弹窗预填的名字（⌘S 写回撞上冲突时是绑定的那个文件名）；null = 用排版名 */
  layoutName: string | null
  /** `presetId`：打开时预选哪一条已存样式（设置页「应用到当前图」带过来的） */
  setStylesOpen: (v: boolean, opts?: { presetId?: string | null }) => void
  setRegistryOpen: (v: boolean) => void
  setGuideCard: (v: GuideCardMode) => void
  setEngineEnvOpen: (v: boolean) => void
  openEngineEnvPicker: () => void
  setShortcutHelpOpen: (v: boolean) => void
  /**
   * 从导出面板深链进来时**不要先关导出面板**：设置压在它上面（`dialogStack`），
   * 关掉设置它自己就回来，用户填过的东西一个不丢。
   */
  setSettingsOpen: (v: boolean, section?: string) => void
  setProOpen: (v: boolean) => void
  setConfirm: (req: ConfirmRequest | null) => void
  setLayout: (layout: WorkspaceLayout) => void
}

function persist(state: UiState) {
  // 两侧开合写**偏好**那一份，其余照抄当前状态（宽度、吸附、网格……那些没有
  // 响应式覆盖，当前值就是用户设的值）
  const snapshot = { ...state, leftOpen: prefOpen.left, rightOpen: prefOpen.right }
  const keys: (keyof Persisted)[] = [
    'prefsVersion',
    'leftOpen', 'rightOpen', 'leftTab', 'rightTab', 'showRulers', 'showGrid',
    'leftWidth', 'rightWidth', 'leftPinned', 'rightPinned', 'gridSize',
    'snapEnabled', 'snapToGrid', 'snapToGuides', 'snapToObjects',
    'guidesLocked', 'showSafeArea', 'dragAxesWithCompanions', 'recentCommands', 'theme', 'uiScale',
  ]
  try {
    localStorage.setItem(
      LS_KEY,
      JSON.stringify(Object.fromEntries(keys.map((k) => [k, snapshot[k]]))),
    )
  } catch {
    /* 忽略存储失败 */
  }
}

/** 普通状态自己走的时长；错误保留到用户关闭 */
export const STATUS_AUTO_DISMISS_MS = 4000

/** 导出成功胶囊（带「在文件夹中显示」）的停留时长：比普通状态长，给用户伸手点的时间；悬停 / 聚焦时暂停 */
export const EXPORT_DONE_DISMISS_MS = 6000

/**
 * 状态的自动收起计时器：指针停在 toast 上、焦点在它的按钮上、页面不可见时都不走表
 * （`lib/dismissTimer`）。通知轨的 `Toast` 拿着它报 hold / release；此前是一只裸 setTimeout，
 * 用户正伸手去点它、或切去别的 app 再回来，它已经不在了。
 */
export const statusDismissTimer = createDismissTimer()

/** 非宽屏两侧互斥：打开一侧就得收起另一侧，避免把画布挤没 */
const exclusive = (s: UiState) => s.layout !== 'wide'

const sameList = (a: string[], b: string[]) =>
  a.length === b.length && a.every((v, i) => v === b[i])

/** 图内元素选区真的变了才发一声（只带数量） */
const announceGids = (before: string[], after: string[]) => {
  if (!sameList(before, after)) emitActivity({ kind: 'element.selection_changed', count: after.length })
}

/** 左侧「问题」抽屉从关到开（或从别的页切过来）才算「打开了问题面板」 */
const announceProblems = (before: UiState, after: UiState) => {
  const wasOpen = before.leftOpen && before.leftTab === 'problems'
  const isOpen = after.leftOpen && after.leftTab === 'problems'
  if (!wasOpen && isOpen) emitActivity({ kind: 'problems.opened' })
}

export const useUiStore = create<UiState>((set, get) => ({
  ...readPersisted(),
  status: null,
  statusTone: 'info',
  statusSticky: false,
  statusBeside: null,
  statusPassive: false,
  statusOwner: null,
  statusAction: null,
  statusModalEpoch: 0,
  statusCopyDetail: null,
  statusSubline: null,
  statusSublinePath: null,
  statusList: null,
  statusSecondaryAction: null,
  editingTextId: null,
  cropTargetId: null,
  cropBaseline: null,
  elementPanelId: null,
  selectedGids: [],
  issueHighlight: null,
  fieldLocate: null,
  issueHover: null,
  problemPins: false,
  problemFilter: null,
  problemScope: null,
  problemCursor: null,
  problemView: 'figure',
  problemDrill: null,
  problemContext: null,
  fixing: false,
  tool: 'select',
  exportOpen: false,
  layoutOpen: false,
  stylesOpen: false,
  stylesPresetId: null,
  dialogStack: [],
  registryOpen: false,
  guideCard: 'closed',
  engineEnvOpen: false,
  engineEnvPick: false,
  shortcutHelpOpen: false,
  settingsOpen: false,
  proOpen: false,
  settingsSection: null,
  layoutIntent: 'save',
  layoutConflict: null,
  layoutName: null,
  confirm: null,
  layout: typeof window === 'undefined' ? 'wide' : layoutFor(window.innerWidth),
  roomy: typeof window !== 'undefined' && roomyFor(window.innerWidth),

  // 下面五个都是**用户自己按出来的**：他动的那一侧写进偏好，被互斥顺手收起的
  // 另一侧不写（那是窗口宽度的结果，不是他说的话）。
  toggleLeft: () => {
    set((s) => {
      const leftOpen = !s.leftOpen
      return leftOpen && exclusive(s) ? { leftOpen, rightOpen: false } : { leftOpen }
    })
    prefOpen.left = get().leftOpen
    persist(get())
  },
  toggleRight: () => {
    set((s) => {
      const rightOpen = !s.rightOpen
      return rightOpen && exclusive(s) ? { rightOpen, leftOpen: false } : { rightOpen }
    })
    prefOpen.right = get().rightOpen
    persist(get())
  },
  railClick: (tab) => {
    const before = get()
    set((s) => {
      if (s.leftOpen && s.leftTab === tab) return { leftOpen: false }
      return exclusive(s)
        ? { leftTab: tab, leftOpen: true, rightOpen: false }
        : { leftTab: tab, leftOpen: true }
    })
    prefOpen.left = get().leftOpen
    persist(get())
    announceProblems(before, get())
  },
  setLeftTab: (leftTab) => {
    const before = get()
    set((s) =>
      exclusive(s)
        ? { leftTab, leftOpen: true, rightOpen: false }
        : { leftTab, leftOpen: true },
    )
    prefOpen.left = get().leftOpen
    persist(get())
    announceProblems(before, get())
  },
  setRightTab: (rightTab) => {
    set((s) =>
      exclusive(s)
        ? { rightTab, rightOpen: true, leftOpen: false }
        : { rightTab, rightOpen: true },
    )
    prefOpen.right = get().rightOpen
    persist(get())
  },
  assistantDraft: false,
  setAssistantDraft: (assistantDraft) => set({ assistantDraft }),
  holdAssistant: (ms) => {
    assistantHoldUntil = ms > 0 ? performance.now() + ms : 0
  },
  autoShowProperties: (opts) => {
    const s = get()
    if (s.rightOpen && s.rightTab === 'assistant' && performance.now() < assistantHoldUntil) return
    // 两种情形选中对象不切走页签，其余一律回属性页（右栏收着时也照旧开属性页）：
    // - 正在看时间线：它是整份排版的东西，不随选中对象变（2026-12-22 用户：在几张图之间切换时总被带回属性页）；
    // - 助手输入框里有没发出的话：去点图多半是为了看清要改哪个。抽屉让位照旧
    const stay = s.rightOpen && (s.rightTab === 'timeline' || (s.rightTab === 'assistant' && s.assistantDraft))
    const rightTab: RightTab = stay ? s.rightTab : 'properties'
    // 指针还在素材抽屉里（正从里面连着加图 / 拖图）：抽屉不收。互斥断点上开右栏本身就会收左栏，
    // 所以那里整个推迟；宽屏只是不让位。指针离开抽屉后调用方再不带 holdAssets 调一次
    if (opts?.holdAssets && s.leftOpen && s.leftTab === 'assets') {
      if (exclusive(s)) return
      set({ rightOpen: true, rightTab })
      prefOpen.right = true
      persist(get())
      return
    }
    // 除上面两种情形外，选中对象时一律回到属性页：属性属于「当前选中的对象」，助手属于独立
    // 工作流——用户点了一个对象却对着助手页，是上下文错位（重构前的
    // 「停在助手时不抢」正是这么表现的）。助手会话状态在 aiStore 里，
    // 切走不丢，运行中在助手入口上有状态点。
    const patch: Partial<UiState> = { rightOpen: true, rightTab }
    // 素材抽屉是「进去挑一次」的模式；未钉住就让位给属性。判据只求值一次，
    // 下面写偏好时直接复用——写两遍的话两份迟早分叉，而分叉的表现是
    // 「关掉的抽屉过一会儿自己回来了」。
    const assetsYield =
      s.leftOpen && s.leftTab === 'assets' && !isLeftPinned(s)
    if (assetsYield || exclusive(s)) patch.leftOpen = false
    set(patch)
    prefOpen.right = true
    // 素材抽屉让位是**产品规则**（宽屏一样生效），属于用户这次流程的一部分；
    // 互斥收起是**响应式**，不进偏好。
    if (assetsYield) prefOpen.left = false
    persist(get())
  },
  autoHideProperties: () => {
    const s = get()
    if (!s.rightOpen || s.rightTab !== 'properties') return
    // 常驻在 wide 与 medium 都生效（medium 靠互斥保证画布空间）；
    // narrow 是覆盖层，物理上无法常驻
    if (isRightPinned(s) && s.layout !== 'narrow') {
      // 常驻的右栏在没有选中对象时**给画布**，不留一整栏「没有选中对象」的占位
      // （2026-09-13 审计 B02 / B57：无选中 → 画布设置，选中 → 对象属性；Figma
      // 的右栏也是这么分工的）。选中一出现 `autoShowProperties` 就切回属性页。
      // 只改页签不写偏好：这是选择驱动的路由，不是用户挑的页。
      set({ rightTab: 'canvas' })
      return
    }
    set({ rightOpen: false })
    prefOpen.right = false
    persist(get())
  },
  setLeftWidth: (px) => {
    set({ leftWidth: Math.min(LEFT_MAX, Math.max(LEFT_MIN, Math.round(px))) })
    persist(get())
  },
  setRightWidth: (px) => {
    set({ rightWidth: Math.min(RIGHT_MAX, Math.max(RIGHT_MIN, Math.round(px))) })
    persist(get())
  },
  setLeftPinned: (leftPinned) => {
    set({ leftPinned })
    persist(get())
  },
  setRightPinned: (rightPinned) => {
    set({ rightPinned })
    persist(get())
  },
  setCanvasPref: (patch) => {
    set(patch as Partial<UiState>)
    persist(get())
  },
  setShowRulers: (showRulers) => {
    set({ showRulers })
    persist(get())
  },
  setTheme: (theme) => {
    set({ theme })
    applyTheme(theme)
    persist(get())
  },
  setUiScale: (uiScale) => {
    const before = get().uiScale
    if (uiScale === before) return
    set({ uiScale })
    persist(get())
    void applyUiScale(uiScale).then((ok) => {
      if (ok || get().uiScale !== uiScale) return
      set({ uiScale: before })
      persist(get())
    })
  },
  resetLayoutPrefs: () => {
    prefOpen = { left: DEFAULTS.leftOpen, right: DEFAULTS.rightOpen }
    const s = get()
    // 两侧开合按此刻的窗口裁一次（与开机读偏好同一条规矩：偏好是默认值，排布跟着窗口走）
    const layout = s.layout
    const open = isRightOverlay({ rightPinned: DEFAULTS.rightPinned, layout, roomy: s.roomy })
      ? { leftOpen: DEFAULTS.leftOpen, rightOpen: false }
      : layout === 'medium' && DEFAULTS.leftOpen && DEFAULTS.rightOpen
        ? { leftOpen: false, rightOpen: true }
        : { leftOpen: DEFAULTS.leftOpen, rightOpen: DEFAULTS.rightOpen }
    // 外观不算排布：保留用户选的那一套（否则「重置布局」顺手把深色切回跟随系统）
    set({ ...DEFAULTS, ...open, theme: s.theme, uiScale: s.uiScale })
    persist(get())
  },
  setShowGrid: (showGrid) => {
    set({ showGrid })
    persist(get())
  },

  setStatus: (status, statusTone = 'info', opts) => {
    const s = get()
    const passive = !!opts?.passive
    if (passive && s.status && !s.statusPassive) return
    statusDismissTimer.cancel()
    if (!status) {
      set({ ...NO_STATUS, statusBeside: null })
      return
    }
    const next: StatusEntry = {
      status,
      statusTone,
      statusSticky: !!opts?.sticky,
      statusPassive: passive,
      statusOwner: opts?.owner ?? null,
      statusAction: opts?.action ?? null,
      statusSecondaryAction: opts?.secondaryAction ?? null,
      statusModalEpoch: opts?.background ? -1 : useDialogLayerStore.getState().epoch,
      statusCopyDetail: opts?.copyDetail ?? null,
      statusSubline: opts?.subline ?? null,
      statusSublinePath: opts?.sublinePath ?? null,
      statusList: opts?.list ?? null,
    }
    set({ ...next, statusBeside: besideAfter(entryOf(s), s.statusBeside, next) })
    // 普通状态短暂即逝；错误、`sticky` 与带动作的保留到用户处理（toast 上有关闭键）——带动作但声明了 `dismissMs` 的例外
    if (!isHeld(next) && (!opts?.action || opts.dismissMs)) {
      statusDismissTimer.start(opts?.dismissMs ?? STATUS_AUTO_DISMISS_MS, () => set(NO_STATUS))
    }
  },

  dismissStatus: (slot) => {
    if (slot === 'beside') {
      set({ statusBeside: null })
      return
    }
    statusDismissTimer.cancel()
    set(NO_STATUS)
  },

  clearStatusOwnedBy: (owner) => {
    const s = get()
    if (s.statusBeside?.statusOwner === owner) set({ statusBeside: null })
    if (!s.status || s.statusOwner !== owner) return
    statusDismissTimer.cancel()
    set(NO_STATUS)
  },

  clearStatusOwnedByPrefix: (prefix) => {
    const s = get()
    if (s.statusBeside?.statusOwner?.startsWith(prefix)) set({ statusBeside: null })
    if (!s.status || !s.statusOwner?.startsWith(prefix)) return
    statusDismissTimer.cancel()
    set(NO_STATUS)
  },

  // 不按值短路：值相同的新对象也要换上，否则后来者拿不到主人身份，`releaseIssueHover` 会认错人
  setIssueHover: (v) => set((s) => (v === s.issueHover ? s : { issueHover: v })),
  releaseIssueHover: (v) => set((s) => (s.issueHover === v ? { issueHover: null } : s)),
  setProblemPins: (problemPins) => set({ problemPins }),
  setIssueHighlight: (v) =>
    set((s) => ({
      issueHighlight: v
        ? { ...v, token: (s.issueHighlight?.token ?? 0) + 1 }
        : null,
    })),
  setFieldLocate: (v) =>
    set((s) => ({ fieldLocate: v ? { ...v, token: (s.fieldLocate?.token ?? 0) + 1 } : null })),
  setProblemFilter: (problemFilter) => set({ problemFilter }),
  // 用户显式换范围 / 换切法：退回总览、放下游标。现场键里本来就有这两项，这里再清一次
  // 是为了**换回来时**不复活上一次点进的那张卡片（那是用户已经离开的地方）
  setProblemScope: (problemScope) => set({ problemScope, problemDrill: null, problemCursor: null }),
  openStylePanel: () => {
    get().setSettingsOpen(false)
    get().setLeftTab('style')
  },
  pushRecentCommand: (id) => {
    set({ recentCommands: pushRecent(get().recentCommands, id) })
    persist(get())
  },
  setProblemCursor: (problemCursor: ProblemCursor | null, context?: string) =>
    set((s) =>
      !problemCursor
        ? { problemCursor: null }
        : context === s.problemContext
          ? { problemCursor }
          : { problemCursor, problemContext: context ?? null, problemDrill: null },
    ),
  setProblemView: (problemView) => set({ problemView, problemDrill: null, problemCursor: null }),
  // 游标只在点开的那一支里走（细则：「那一支强制开着、游标在它里面走」）：同一现场里换到**另一支**，
  // 旧游标就没有主语了——留着它，页脚会拿 A 的规则 / 下标在 B 里说「已处理」、F8 跳过 B 的头几条（Codex #832）。
  // 同一支再写一次（定位 / F8 在这一支里走）照旧留着；跨支的 F8 / 直达 / 定位都是先写支、再落游标
  setProblemDrill: (problemDrill: ProblemDrill | null, context?: string) =>
    set((s) =>
      !problemDrill
        ? { problemDrill: null, problemCursor: null }
        : context !== s.problemContext
          ? { problemDrill, problemContext: context ?? null, problemCursor: null }
          : s.problemDrill && drillKey(s.problemDrill) === drillKey(problemDrill)
            ? { problemDrill }
            : { problemDrill, problemCursor: null },
    ),
  setFixing: (fixing) => set({ fixing }),
  setEditingText: (editingTextId) => set({ editingTextId }),
  setCropTarget: (cropTargetId, cropBaseline = null) => set({ cropTargetId, cropBaseline }),
  setElementPanel: (elementPanelId) => {
    cancelArtifactEntry()
    clearArtifactEditIntent()
    set({ elementPanelId, selectedGids: [], cropTargetId: null, cropBaseline: null })
  },
  setSelectedGid: (gid) => {
    const before = get().selectedGids
    set({ selectedGids: gid ? [gid] : [] })
    announceGids(before, get().selectedGids)
  },
  setSelectedGids: (gids) => {
    const before = get().selectedGids
    set((s) => (sameList(s.selectedGids, gids) ? s : { selectedGids: gids }))
    announceGids(before, get().selectedGids)
  },
  toggleSelectedGid: (gid) => {
    const before = get().selectedGids
    set((s) => ({
      selectedGids: s.selectedGids.includes(gid)
        ? s.selectedGids.filter((g) => g !== gid)
        : [...s.selectedGids, gid],
    }))
    announceGids(before, get().selectedGids)
  },
  setTool: (tool) => set({ tool }),
  setExportOpen: (exportOpen) => {
    const was = get().exportOpen
    set((s) => ({
      exportOpen,
      dialogStack: exportOpen
        ? pushDialog(s.dialogStack, 'export')
        : popDialog(s.dialogStack, 'export'),
    }))
    if (exportOpen && !was) emitActivity({ kind: 'export.dialog_opened' })
  },
  setLayoutOpen: (layoutOpen, intent, opts) =>
    set({
      layoutOpen,
      ...(intent ? { layoutIntent: intent } : {}),
      // 每次打开都重新给：上一次的冲突 / 预填名是上一次的事
      layoutConflict: layoutOpen ? (opts?.conflict ?? null) : null,
      layoutName: layoutOpen ? (opts?.name ?? null) : null,
    }),
  setStylesOpen: (stylesOpen, opts = undefined) =>
    set((s) => ({
      stylesOpen,
      stylesPresetId: stylesOpen ? (opts?.presetId ?? null) : null,
      dialogStack: stylesOpen
        ? pushDialog(s.dialogStack, 'styles')
        : popDialog(s.dialogStack, 'styles'),
    })),
  setRegistryOpen: (registryOpen) => set({ registryOpen }),
  setGuideCard: (guideCard) => set({ guideCard }),
  setEngineEnvOpen: (engineEnvOpen) => set(engineEnvOpen ? { engineEnvOpen } : { engineEnvOpen, engineEnvPick: false }),
  openEngineEnvPicker: () => set({ engineEnvOpen: true, engineEnvPick: true }),
  setShortcutHelpOpen: (shortcutHelpOpen) => set({ shortcutHelpOpen }),
  setSettingsOpen: (settingsOpen, settingsSection = undefined) =>
    set((s) => ({
      settingsOpen,
      ...(settingsOpen && settingsSection ? { settingsSection } : {}),
      // 从导出面板深链进来的：导出面板**没关**，只是被盖住；关掉设置它自己回来
      dialogStack: settingsOpen
        ? pushDialog(s.dialogStack, 'settings')
        : popDialog(s.dialogStack, 'settings'),
    })),
  setProOpen: (proOpen) => set({ proOpen }),
  setConfirm: (confirm) => set({ confirm }),
  // **不 persist、不动 prefOpen**：这里改的是「窗口现在多宽」，
  // 而窗口宽度不是用户对常驻侧栏的偏好。
  setLayout: (layout) =>
    set((s) => {
      const roomy = typeof window !== 'undefined' && roomyFor(window.innerWidth)
      if (s.layout === layout) return s.roomy === roomy ? s : { roomy }
      // 缩进互斥断点时两侧都开着就收左侧：检查器是编辑过程持续要看的
      const squeeze = layout !== 'wide' && s.leftOpen && s.rightOpen
      return squeeze ? { layout, roomy, leftOpen: false } : { layout, roomy }
    }),
}))

// 生效倍率与 `resize` 谁先到不一定：两边都重算一次排布
onUiScaleApplied(() => {
  if (typeof window !== 'undefined') useUiStore.getState().setLayout(layoutFor(window.innerWidth))
})

/** 弹出全局确认框，等用户回答；替代 window.confirm。 */
export function askConfirm(
  req: Omit<ConfirmRequest, 'resolve'>,
): Promise<boolean> {
  return new Promise((resolve) => {
    // 界面同时只能呈现一个选择。被取代的请求按取消收尾，不能留下
    // 永远等不到答复的切换队列，也不能借用后一个确认框的同意。
    const ui = useUiStore.getState()
    ui.setConfirm({ ...req, resolve })
    ui.confirm?.resolve(false)
  })
}

/** 排版时间线此刻是否在右栏里亮着（ADR 0101 2026-10-21 修订：它是右栏的一个页签，不再是浮卡） */
export const isTimelineOpen = (s: Pick<UiState, 'rightOpen' | 'rightTab'>): boolean =>
  s.rightOpen && s.rightTab === 'timeline'
