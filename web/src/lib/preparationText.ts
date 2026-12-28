/**
 * 准备引导卡的**标题与主按钮只有这一份**（T09 / T13b，ADR 0116）：报告 → 一句话 + 至多一个主按钮（用户硬性要求「卡片一句话读懂」）。
 *
 * 这里是**翻译**，不是判据：
 *
 * * 按钮只来自报告里后端生成的东西——`actions` 里有 `run` 才有「运行」，有 `prepare_dependencies` 才有
 *   「安装」；要先答的事来自 `requirements`（运行目录 / 指认数据；确认模式下还有选环境），答题走既有端点；
 * * 句子按 phase / outcome / requirement kind 查，不从 checks 的布尔值里拼「可以了」；
 * * 执行结束、捕获到图、首次编辑渲染可用是三件事：`completed` 才说「画好了」，跑完没图说「跑完了，没有出图」，
 *   进入编辑之后看渲染态才说「已进入编辑」；
 * * **必填参数没填齐时任何卡都不说「可以运行」**：参数 schema 是后端报告里的（`script_arguments` 待办），草稿缺几个必填项由
 *   `lib/scriptArgsForm.missingRequired` 读出来（`ctx.missingArgs`），这时换成参数卡、主按钮置灰。
 *
 * 前端自己的事实只有四样，都不是业务判据：网络连得上没有（`connection`）、参数草稿与会话冻结的那份是否不同（`argsChanged`）、
 * 草稿按后端 schema 还差几个必填参数（`missingArgs`）、加进画布的图首次编辑渲染好了没有（`editReady`）。
 */
import {
  JOINT_BLOCK_CODES,
  backendTextKey,
  type ConvertSourceLanguage,
  type EnvCandidate,
  type GuiDialogPayload,
  type LibraryEntryScript,
  type MissingInputCopy,
  type MissingInputCopyState,
  type MissingInputOffer,
  type PreparationActionKind,
  type PreparationAttempt,
  type PreparationReport,
  type PreparationRequirement,
  type WorkdirConfirmation,
  type JointBlockCode,
} from '@/lib/api'
import { listJoin } from '@/i18n/format'
import { msg, type UiMessage } from '@/i18n/message'
import { isRemedy, type Remedy, type RemedyEnv } from '@/lib/fixRemedy'
import { originsToRaise } from '@/lib/importOrigin'
import { ellipsizeName } from '@/lib/middleEllipsis'
import { scriptErrorLine, scriptErrorReason } from '@/lib/scriptErrorText'
import type { PrepEntry } from '@/store/projectPreparationStore'

export type PrepPrimary =
  | { kind: 'action'; action: PreparationActionKind; label: PrepButton }
  | { kind: 'adopt'; candidate: EnvCandidate }
  | { kind: 'workdir'; payload: WorkdirConfirmation }
  | { kind: 'missing_input'; payload: MissingInputOffer }
  /** 缺数据 · 复制提议（ADR 0173）：把用户指认过的那份复制到脚本要的位置再运行 / 授权后复制 / 打开系统设置 / 改脚本里的路径 / 换一份数据 */
  | { kind: 'copy_run'; payload: MissingInputOffer }
  | { kind: 'grant_copy'; payload: MissingInputOffer }
  | { kind: 'open_privacy' }
  /** 直接进经确认改写脚本的逐行预览（ADR 0110）：数据已经指认过，不再弹选择器 */
  | { kind: 'rewrite_path'; payload: MissingInputOffer }
  | { kind: 'other_data'; payload: MissingInputOffer }
  | { kind: 'enter_edit'; count: number }
  | { kind: 'reopen'; label: 'retry' | 'continue' }
  | { kind: 'open_environment' }
  /** 有 import 后端给了预填、要用户确认包名（Import Origin PR6）：打开「确认包名」框（先取一份计划载荷，要到名字） */
  | { kind: 'confirm_origins' }
  /** 装不了 / 标准库缺了：直接打开「渲染环境」弹窗并展开「使用其他 Python 环境」（不是只打开设置） */
  | { kind: 'pick_environment' }
  | { kind: 'open_registry' }
  /** 跑完没出 Matplotlib 图、但脚本自己写了图片：去素材库找（项目里的图片文件素材库本来就列） */
  | { kind: 'open_assets' }
  /**
   * 只定义了画图函数的库模块（TVD-Y5JF）：改为运行 import 了它的入口脚本。在项目里就在当前项目里「打开并运行」；
   * 在项目外就打开它所在的仓库文件夹再运行（与拖进项目外脚本的「打开它所在的项目」同一条路）
   */
  | { kind: 'run_entry'; entry: LibraryEntryScript }
  /** 运行 / 安装期间：缩成角标，后台照跑（不是取消） */
  | { kind: 'background' }
  /** 跑完没图：知道了，收起卡片 */
  | { kind: 'dismiss' }
  /** 位图库画的图：让改图助手另写一份 Matplotlib 版新脚本（ADR 0143）；原脚本不动，用户对照后才采用 */
  | { kind: 'convert'; script: string; library: string | null; path: string | null; language?: ConvertSourceLanguage }
  /** 智能修复（ADR 0148）：「✦ 使用你的 AI 来修复」。remedy 是 `ai_fix` / `connect_ai` 时它就是主按钮；没连 AI 时点它先去连 */
  | { kind: 'ai_fix'; label?: 'handOff' | 'connect' }
  /** 脚本出错卡（UX 3.1）：「复制修复说明」——把一段修复说明写进剪贴板，交给编写这份脚本的 AI 工具 */
  | { kind: 'copy_fix' }
  /**
   * 反馈卡（remedy `feedback`）：「发送」——发送问题反馈（ADR 0118，逐次确认、源码默认不勾）。
   * `label: 'sendUs'` = 失败卡上没有别的出路时的主按钮，说「发给我们看看」（`workspace:prep.btn.sendUs`），句子沿用卡片自己的那一句
   */
  | { kind: 'feedback'; label?: 'sendUs' }
  /** 项目外文件夹读不了（Windows，ADR 0153 修订）：「修复权限」。`token` 是后端一次性的不透明令牌，前端不持有路径 */
  | { kind: 'repair_folder'; token: string }
  /** 脚本自带的私有依赖文件夹是为别的 Python 版本装的（ADR 0154）：「跳过这个文件夹重跑」。`token` 同上是不透明令牌 */
  | { kind: 'skip_folder'; token: string }
  /**
   * 解释器在 {{product}} 的缓存里建不了目录（`interpreter_cache_denied`，TVD-B6MR）：「改用自带的 Python」并重跑一次。
   * `scope` 来自后端 `params.switch`——失败的解释器是在全局设置里指定的就清全局，为这个项目挑的就让项目改用默认链条，两层都选中它（`both`）就两层都清
   */
  | { kind: 'use_builtin_python'; scope: 'global' | 'project' | 'both' }
  /**
   * Python 版本不合、后端已发现一个满足的现成环境（`remedy.change_python.env`，ADR 0148 修订 2026-11-01）：「改用 <环境名>」并重跑一次。
   * 只在用户点击时切；采用走既有的候选采用端点（现场再体检、环境代对不上会拒绝）
   */
  | { kind: 'switch_python'; env: RemedyEnv }
  /** 脚本正是改图助手刚改出来、改前跑通过的那一版（remedy `revert_ai_edit`，TVD-H1M5）：「回滚 AI 的修改」并重跑。`session` = 那次 AI 会话 */
  | { kind: 'revert_ai_edit'; session: string }

/** 主按钮的文案键（`workspace:prep.btn.*`）：按钮说的就是它真正做的那件事 */
export type PrepButton = 'run' | 'openRun' | 'allowRun' | 'runAnyway' | 'runAgain' | 'retry' | 'rerun' | 'stop' | 'cancel' | 'install' | 'installRun' | 'switchScope' | 'recheck'

/** 卡片的视觉语气：标题左边那个小图标（`busy` 转圈、`ok` 勾、`bad` 叹号、`mute` 灰） */
export type PrepTone = 'busy' | 'ok' | 'bad' | 'mute' | null

/** 卡片主区里除标题外要摆出来的那一块（它就是这一步要做的事，不是收起的详情） */
export type PrepSlot =
  | 'workdir'
  | 'args'
  | 'install'
  | 'progress'
  | 'installing'
  | 'python_change'
  | 'input'
  | 'figures'
  | 'ready'
  | null

export interface PrepView {
  /** 稳定的状态名（`data-prep-state`）：e2e / 单测按它断言，不按文案 */
  state: string
  /** 卡片标题：`workspace:prep.line.<key>`（一句话，不带句号） */
  sentence: { key: string; values: Record<string, unknown> }
  primary: PrepPrimary | null
  /** 主按钮旁边保持原样的次按钮（位图提示卡：只当图片用 / 打开素材库）；多数卡没有 */
  secondary: PrepPrimary | null
  /** 主按钮在但还不能按（必填参数没填齐 / 运行目录还没选） */
  primaryDisabled: boolean
  /** 主按钮旁边那颗：`later` = 稍后（缩成角标）、`stop` = 停止运行、`cancel` = 取消（安装中）；后两者都是会话的 cancel，文字按钮 */
  ghost: 'later' | 'stop' | 'cancel' | null
  /** 准备 · 运行 · 编辑 走到哪一步 */
  step: 0 | 1 | 2
  tone: PrepTone
  slot: PrepSlot
  /**
   * 这张失败卡要不要摆一颗显眼的次按钮「✦ 使用你的 AI 来修复」（ADR 0148，维护者裁决：每次失败都出，不管 remedy 是什么；
   * 例外：`switch_native` 是静默回退、正在运行、教程层激活）。主按钮已经是它自己时为 false（不重复摆）
   */
  aiFix: boolean
  /** 本卡对应的 remedy（报告里认得的形状）；没有 = null。只给测试与详情读，按钮已经体现在 `primary` 里 */
  remedy: Remedy | null
  /**
   * 脚本出错卡（UX 3.1：`error.code === 'script_error'` 的通用失败卡，且 remedy 是下面四种之一）。非 null 时卡片换成
   * 「{{script}} 未能生成」+ 一句原因 + 折叠的「技术详情」，底部按钮按 `primary` / `secondary` / `third` 三位排布。
   */
  scriptError: ScriptErrorCard | null
  /** 底部最靠左的那一颗（脚本出错卡：ghost）；其余卡没有 */
  third: PrepPrimary | null
  /** 嵌入正在等的那一问（同一请求只有一个展示面，卡片认领期间原对话框让开） */
  input: boolean
  /** 参数表单要直接摆出来（这一步要填的内容，不是收起的详情） */
  argsOpen: boolean
}

/** 脚本出错卡的事实（只翻译后端的 `error.params`，不另判） */
export interface ScriptErrorCard {
  /** 异常类型名（`NameError`…）；后端没给 = null */
  exception: string | null
  /** 用户脚本里的出错行号；后端没给 = null（原因句走无行号变体） */
  line: number | null
  /** 原因句：`errors` 命名空间的键 + 插值；`revert_ai_edit` 时是「AI 改过之后运行出错了」那一句（`workspace:prep.line.aiEditBroke`） */
  reason: { ns: 'errors' | 'workspace'; key: string; values: Record<string, unknown> }
  /** 这一次尝试里「复制修复说明」已经点过（`useFixPromptStore`） */
  copied: boolean
  /** 主按钮是「交给 AI 修复」（已连 AI）：复制后的提示不再叫用户去点「重新运行」（这一档没有该按钮） */
  primaryIsHandOff: boolean
}

export interface PrepContext {
  /** 草稿里的参数与会话冻结的不同（用户在卡片里改了参数） */
  argsChanged: boolean
  /** 进入编辑的那张图首次编辑渲染已经可用（渲染态观察） */
  editReady: boolean
  /**
   * 按后端给的参数 schema（报告里 `script_arguments` 待办的载荷）读草稿，还差几个必填参数（`lib/scriptArgsForm.missingRequired`）；
   * `null` = 没有可用的表单（没有 argparse 证据 / 表单关闭），不判
   */
  missingArgs: number | null
  /**
   * 壳已确认本机引擎退出了（`exitNoticeStore.engineExit`）：此时「连接断了，正在重连…」是假话——没有谁在重连，
   * 要用户点通知轨上的「重新启动」。其它原因的断线（网络暂断）这一位是 false，提示保持原样。
   */
  engineExited?: boolean
  /** 教程层 / 教程项目激活：任何「连接 AI」相关 UI 都不出现（ADR 0136） */
  tutorial?: boolean
  /** 用户点过「复制过去再运行」之后卡片该落在哪一档（`inputCopyStore`，按「尝试 + 路径」记）；没有 = 照后端载荷 */
  copyOverrides?: Record<string, CopyOverride>
  /**
   * 「发送问题反馈」入口开着（`diagSendStore.capability !== null`，设置页同一判据）。是前端自己的事实、不是业务判据：
   * 失败卡没有别的出路时主按钮才退到「发给我们看看」；入口关着（或没传）时维持原样，不摆一颗不渲染的按钮
   */
  canSendReport?: boolean
  /** 脚本出错卡：这一次尝试里「复制修复说明」已经点过（前端自己的一小段进行中状态，不是业务判据） */
  fixCopied?: boolean
  /** 用户已连接可用的 AI（`hasUsableAi(caps)`，前端自己的事实）：脚本出错卡在 remedy 是 `feedback`（修法走满）时据此决定 AI 入口是「交给 AI 修复」还是「复制修复说明」 */
  aiConnected?: boolean
}

/** 复制没成功时的落点（后端 `input-copy` 的结果）；成功会直接重跑，不留在这里 */
export interface CopyOverride {
  state: Exclude<MissingInputCopyState, 'ask'>
  protected_kind?: MissingInputCopy['protected_kind']
}

/** 复制提议那几张卡的状态存取键：同一次尝试里的同一条路径 */
export const copyOverrideKey = (attemptId: string | null | undefined, requested: string | null | undefined): string =>
  `${attemptId ?? ''}\u0000${requested ?? ''}`

const has = (report: PreparationReport, kind: PreparationActionKind) =>
  report.actions.some((a) => a.kind === kind)

const act = (action: PreparationActionKind, label: PrepButton): PrepPrimary => ({ kind: 'action', action, label })

/**
 * 「运行」这件事的主按钮：报告里有 `run_when_ready`（「打开并运行」，ADR 0124）就认领它——准备、运行、进入编辑一次点完；
 * 老后端 / 已经跑过一次之后只有 `run`，就认领 `run`。按钮来自后端报告里的动作，这里不判「能不能」。
 * `label` 是这张卡想说的字（「仍然运行」「再运行一次」…）；缺省时 `run_when_ready` 说「打开并运行」、`run` 说「运行」
 */
const runPrimary = (report: PreparationReport, label?: PrepButton): PrepPrimary | null => {
  if (has(report, 'run_when_ready')) return act('run_when_ready', label ?? 'openRun')
  if (has(report, 'run')) return act('run', label ?? 'run')
  return null
}

const find = <K extends PreparationRequirement['kind']>(
  report: PreparationReport,
  kind: K,
): Extract<PreparationRequirement, { kind: K }> | undefined =>
  report.requirements.find((r) => r.kind === kind) as Extract<PreparationRequirement, { kind: K }> | undefined

/**
 * 这次要安装的包名（后端授权里的 `impact.installs`，去掉版本限定；没有机器路径）。缺组件卡的标题与安装中那一行都按它说「装什么」，
 * 前端不替后端猜：没有（只装运行组件 / 老后端）= 空数组，卡片退回不带包名的一句。
 */
export function installPackageNames(report: PreparationReport): string[] {
  // 等确认时影响摘要在动作上；安装已经开始后动作只剩「取消」，同一份摘要仍在依赖授权的载荷里
  const payload = find(report, 'dependency_authorization')?.payload as { impact?: { installs?: unknown } } | undefined
  const fromAction = report.actions.find((a) => a.kind === 'prepare_dependencies')?.impact.installs
  const installs = Array.isArray(fromAction) ? fromAction : Array.isArray(payload?.impact?.installs) ? payload.impact.installs : []
  const names: string[] = []
  for (const raw of installs) {
    const name = typeof raw === 'string' ? (/^[A-Za-z0-9][A-Za-z0-9._-]*/.exec(raw.trim())?.[0] ?? '') : ''
    if (name && !names.includes(name)) names.push(name)
  }
  return names
}

/** 缺组件卡 / 安装中那一句的键与插值：一个包点名，多个包「X 等 N 个组件」；没有包名时用 `bare` */
function installSentence(
  names: string[],
  keys: { one: string; many: string; bare: string },
  values: Record<string, unknown>,
): { key: string; values: Record<string, unknown> } {
  if (names.length === 0) return { key: keys.bare, values }
  const v = { ...values, package: names[0], count: names.length }
  return { key: names.length === 1 ? keys.one : keys.many, values: v }
}

/** 账本里的执行尝试（去掉「自动换 Python」那种非执行条目） */
export const runAttempts = (report: PreparationReport | null | undefined): PreparationAttempt[] =>
  (report?.attempt_history ?? []).filter((a): a is PreparationAttempt => a.kind !== 'python_changed')

/** 当前这一次尝试在账本里的那一条（没有就取最后一条）；老后端没有账本 = undefined */
export const currentAttempt = (report: PreparationReport): PreparationAttempt | undefined => {
  const all = runAttempts(report)
  return all.find((a) => a.attempt_id === report.provider.attempt_id) ?? all[all.length - 1]
}

/** 这个会话的账本里有没有 safe → native 的回退（native 尝试的触发原因 = safe 自己的限制） */
export const fellBack = (report: PreparationReport): boolean => {
  const current = currentAttempt(report)
  // 只看**本次运行**（账本按 run 分组，历史里更早一次运行的回退不算）
  return runAttempts(report).some(
    (a) => current !== undefined && a.run === current.run && a.profile === 'native' && a.changed.includes('profile'),
  )
}

type Extra = Partial<Pick<PrepView, 'secondary' | 'input' | 'argsOpen' | 'primaryDisabled' | 'ghost' | 'step' | 'tone' | 'slot'>>

/** 有主按钮、又不是正在跑的卡，旁边都给一颗「稍后」（缩成角标） */
const view = (
  state: string,
  key: string,
  values: Record<string, unknown>,
  primary: PrepPrimary | null,
  extra?: Extra,
): PrepView => ({
  state,
  sentence: { key, values },
  primary,
  secondary: extra?.secondary ?? null,
  primaryDisabled: extra?.primaryDisabled ?? false,
  ghost: extra && 'ghost' in extra ? (extra.ghost ?? null) : primary ? 'later' : null,
  step: extra?.step ?? 0,
  tone: extra?.tone ?? null,
  slot: extra?.slot ?? null,
  aiFix: false,
  remedy: null,
  scriptError: null,
  third: null,
  input: extra?.input ?? false,
  argsOpen: extra?.argsOpen ?? false,
})

/** 报告里的目标名（脚本相对路径；已知素材用图名） */
/** 弹窗有哪几种：优先读后端按全部调用算的 `kinds`；旧载荷没有就从（可能被截断的）calls 推 */
export function dialogKinds(payload: GuiDialogPayload): { file: boolean; ask: boolean } {
  const kinds = payload.kinds ?? payload.calls.map((c) => c.kind)
  return { file: kinds.includes('file'), ask: kinds.includes('prompt') }
}

export const targetName = (entry: PrepEntry): string => {
  const t = entry.report?.target
  if (t?.script) return t.script
  if (t?.stem) return t.stem
  return 'id' in entry.target ? entry.target.id : entry.target.script
}

/** 位图库的名字（专有名词，两种语言相同；`rasterhint.LIBRARIES` 的显示名）。未知库（新后端、旧前端）原样显示后端给的名字 */
const RASTER_LIBRARY_NAME: Record<string, string> = {
  pillow: 'Pillow',
  opencv: 'OpenCV',
  imageio: 'imageio',
  skimage: 'scikit-image',
  plotly: 'Plotly',
  root: 'ROOT',
  // 手写 SVG（不用画图库、自己拼 SVG 文本）：卡片读作「这张图是用 SVG 画的…」（ADR 0143 修订 2026-11-01）
  svg: 'SVG',
}

const BUSY = new Set(['running', 'awaiting_runtime_input', 'preparing_environment'])
/** 这几种状态下「运行」的前提是参数：必填参数没填齐就换成参数卡（任何卡都不说「可以运行」） */
const ARGS_GATED = new Set([
  'ready',
  'gui_dialog',
  'restarted',
  'needs_args',
  'args_changed',
  'origin_unknown',
  // 库模块卡的「仍然运行」同样要先答必填参数（Codex #1940）
  'library_module',
  'library_module_none',
])

/**
 * 失败卡：下面这些状态都是「跑不了 / 没出图 / 走不通」的结局（`prepView` 的 `state`）。智能修复的次按钮只摆在它们上面；
 * 还没跑（ready）、在跑（running…）、要先答的事（workdir / args / missing_data）、成功的卡都不在内。
 */
const FAILURE_STATES = new Set([
  'failed',
  'deps_failed',
  'deps_runtime',
  'deps_platform',
  'deps_stdlib',
  'deps_unknown',
  'env_blocked',
  'blocked',
  'file_ops_blocked',
  'folder_unreadable',
  'folder_abi',
  'image_format',
  'no_figure',
  'no_figure_raster',
  'not_registered',
])
/** remedy 是 `ai_fix` / `connect_ai` 时，这几张卡的主按钮换成「使用你的 AI 来修复」（其余失败卡的主按钮是它自己的修法，照旧） */
/**
 * 不是失败卡、但也摆 AI 次按钮的状态：找不到要读的数据（`missing_data`）。主按钮仍是确定的「指认数据」，
 * AI 只是次选（它会在可读范围里找文件、经用户确认后接上，不改脚本）。不并进 FAILURE_STATES：那会改掉它的 remedy / 主按钮行为。
 */
const AI_SECONDARY_ONLY_STATES = new Set(['missing_data'])
/** 后端 `texdiag.ERROR_CODES`（errors.json 的 backend.<code> 各有两种语言的说明） */
const TEX_CODES = new Set(['tex_command_missing', 'tex_package_missing', 'tex_compile_failed', 'tex_failed'])
const AI_PRIMARY_STATES = new Set(['failed', 'deps_failed', 'blocked', 'no_figure', 'not_registered'])
/** Python 版本不合时主按钮换成「改用 <环境名>」/「选择运行环境」的卡（其余失败卡的主按钮照旧） */
const PYTHON_FIX_STATES = new Set(['failed', 'blocked'])

/**
 * 智能修复（ADR 0148）：在卡片之上读后端选好的 `report.remedy`，只翻译、不判定。
 * 装包 / 转写 / 选环境三种确定修法的主按钮就是卡片原来的那一颗（后端 remedy 与这些卡的来源是同一份事实）；
 * `ai_fix` / `connect_ai` 把主按钮换成 AI 修复；`feedback` 换成一句话 +「发送」；`switch_native` 不动（静默）。
 */
function withRemedy(view: PrepView, report: PreparationReport | null | undefined, ctx: PrepContext): PrepView {
  const remedy = report && isRemedy(report.remedy) ? report.remedy : null
  // 复制提议的 c1 只有一个要用户答的问题，不摆 AI 入口；复制被拒 / 失败后（c2 起）才摆
  if (!ctx.tutorial && AI_SECONDARY_ONLY_STATES.has(view.state)) return { ...view, remedy, aiFix: view.sentence.key !== 'copyAsk' }
  // 带修复令牌的「文件夹读不了」卡：AI 对权限无能为力（fixsession 3g 也不许它动文件夹）——只留「修复权限」一个主按钮 + 稍后，不摆 AI 入口
  // 解释器写不了 Tavotto 自己的缓存：用户代码一行没跑，改脚本没用——同样只留确定的那一颗主按钮，不摆 AI 入口
  // TeX 命令 / 宏包缺失同理：这是系统里的 TeX 发行版，改脚本没用（QA-WIN-29）
  if (
    view.state === 'folder_unreadable' ||
    view.state === 'folder_abi' ||
    view.state === 'cache_denied' ||
    view.state === 'os_policy' ||
    view.state === 'tex_missing'
  ) {
    return { ...view, remedy, aiFix: false }
  }
  if (ctx.tutorial || !FAILURE_STATES.has(view.state)) return { ...view, remedy }
  const scripted = scriptErrorCard(view, report, remedy, ctx)
  if (scripted) return scripted
  let out: PrepView = { ...view, remedy }
  // 这张卡自己的主按钮就是真能走通的出路（blocked 的原因句配「选择运行环境」/「打开设置」）：remedy 不把它换成 AI
  const ownExit = view.state === 'blocked' && (view.primary?.kind === 'pick_environment' || view.primary?.kind === 'open_environment')
  if (remedy?.kind === 'revert_ai_edit' && view.state === 'failed') {
    // 脚本自己报错、而它正是 AI 刚改出来的那一版：一句话说清是在 AI 改过之后坏的，主按钮把那次修改退回去再跑一次。
    // 「使用你的 AI 来修复」仍是次按钮（用户想保留那次修改、让 AI 接着改时走它）
    out = {
      ...out,
      sentence: { key: 'aiEditBroke', values: view.sentence.values },
      primary: { kind: 'revert_ai_edit', session: remedy.session },
      secondary: null,
      primaryDisabled: false,
      ghost: 'later',
    }
  } else if (remedy?.kind === 'connect_ai' && AI_PRIMARY_STATES.has(view.state) && !ownExit && ctx.canSendReport) {
    // 用户还没连 AI：点「使用你的 AI 来修复」只是被带去设置页，原来想做的事还是没成——主按钮改成「发给我们看看」，
    // AI 降为次按钮（`aiFix` 照常摆）。remedy 仍是 `connect_ai`（后端的事实不动）；这只是同一个 remedy 的按钮排序，
    // 发送入口关着（`canSendReport` 假）时维持原样（ADR 0148 修订 2026-11-10）
    out = { ...out, primary: { kind: 'feedback', label: 'sendUs' }, secondary: null, primaryDisabled: false, ghost: 'later' }
  } else if (remedy && (remedy.kind === 'ai_fix' || remedy.kind === 'connect_ai') && AI_PRIMARY_STATES.has(view.state) && !ownExit) {
    out = { ...out, primary: { kind: 'ai_fix' }, secondary: null, primaryDisabled: false, ghost: 'later' }
  } else if (remedy?.kind === 'choose_environment' && AI_PRIMARY_STATES.has(view.state)) {
    // 缺的包装不了（私有库 / 本地模块 / conda-only）：确定的出路是指向装了它的 Python；AI 只是次入口（`aiFix` 照常摆），
    // 没连 AI 时也不以「连接 AI」为主按钮（ADR 0148 修订 2026-11-01）
    out = { ...out, primary: { kind: 'pick_environment' }, secondary: null, primaryDisabled: false, ghost: 'later' }
  } else if (remedy?.kind === 'change_python' && remedy.to !== null && PYTHON_FIX_STATES.has(view.state)) {
    // 版本不合：后端发现了满足的现成环境就一键「改用它」（用户点了才切），没有才进选择器
    out = {
      ...out,
      primary: remedy.env ? { kind: 'switch_python', env: remedy.env } : { kind: 'pick_environment' },
      secondary: null,
      primaryDisabled: false,
      ghost: 'later',
    }
  } else if (remedy?.kind === 'change_python' && remedy.to === null && PYTHON_FIX_STATES.has(view.state) && ctx.canSendReport) {
    // 版本不合、后端没有可建议的目标版本：「再试一次」必然再失败，没有别的出路就发给我们看看
    out = { ...out, primary: { kind: 'feedback', label: 'sendUs' }, secondary: null, primaryDisabled: false, ghost: 'later' }
  } else if (remedy?.kind === 'feedback' && view.state !== 'not_registered') {
    // `not_registered`（图名归属冲突，remedy 是 `feedback`）保留自己的主按钮「打开接入中心」：errors.json 那句
    // 「请在「项目接入状态」里指定用哪个」才是真能解决的路；发送入口仍在详情里
    out = {
      ...out,
      state: 'feedback',
      sentence: { key: 'feedback', values: view.sentence.values },
      primary: { kind: 'feedback' },
      secondary: null,
      primaryDisabled: false,
      ghost: 'later',
      slot: null,
    }
  }
  // 图名归属冲突（`not_registered` + remedy `feedback`）：冲突不在脚本里，AI 修不了（ADR 0148 修订 2026-11-02），不摆 AI 次按钮。
  // 其余 `feedback`（修法走满、缺的包认不出）照旧摆——「每次失败都出」的裁决不在这里收窄
  const conflict = remedy?.kind === 'feedback' && view.state === 'not_registered'
  return { ...out, aiFix: remedy?.kind !== 'switch_native' && !conflict && out.primary?.kind !== 'ai_fix' }
}

/** 脚本出错卡（UX 3.1）覆盖的 remedy：只有这四种按「复制修复说明」重排按钮；其余（装包 / 改 Python / 选环境 / 转写 / 静默回退）保持原样 */
const SCRIPT_ERROR_REMEDIES = new Set(['ai_fix', 'connect_ai', 'revert_ai_edit', 'feedback'])

/**
 * 脚本自己报错（`error.code === 'script_error'`）的通用失败卡：多数脚本由用户自己的 AI 工具写成，把修复说明交回那个工具是新手一定
 * 走得通的下一步，所以「复制修复说明」在没有可用 AI 的两种 remedy 里是主按钮。**只翻译后端的 `remedy`**（`fixrouter` 闭集与
 * 严格同源对不动）；`data-prep-state` 沿用原值（`failed`，`feedback` remedy 仍是 `feedback`）。
 *
 * | remedy | 主按钮 | 次按钮 | 第三项 |
 * | --- | --- | --- | --- |
 * | ai_fix | 交给 AI 修复 | 复制修复说明 | — |
 * | connect_ai | 复制修复说明 | 连接 AI… | 重新运行 |
 * | revert_ai_edit | 回滚 AI 的修改 | 交给 AI 修复 | 复制修复说明 |
 * | feedback | 复制修复说明 | 发送问题报告 | 重新运行 |
 *
 * 复制之后（`ctx.fixCopied`），主位是「复制修复说明」的两种换成「重新运行」，原次按钮退到第三项、次位空出。
 */
function scriptErrorCard(view: PrepView, report: PreparationReport | null | undefined, remedy: Remedy | null, ctx: PrepContext): PrepView | null {
  if (!report || !remedy || !SCRIPT_ERROR_REMEDIES.has(remedy.kind)) return null
  if (view.state !== 'failed' || (view.sentence.key !== 'failed' && view.sentence.key !== 'failedAfterFallback')) return null
  const error = report.result?.error
  // 与通用失败卡的分支同一个码源（`report.outcome.code`，失败卡其余各支都按它路由）；老后端 / 夹具没给时才看 `result.error.code`
  if ((report.outcome.code ?? error?.code) !== 'script_error') return null
  const exception = typeof error?.params?.exception === 'string' && error.params.exception ? error.params.exception : null
  const line = scriptErrorLine(error?.params?.line)
  const copied = ctx.fixCopied === true
  const rerun = runPrimary(report, 'rerun')
  const copy: PrepPrimary = { kind: 'copy_fix' }
  const handOff: PrepPrimary = { kind: 'ai_fix', label: 'handOff' }
  const connect: PrepPrimary = { kind: 'ai_fix', label: 'connect' }
  let primary: PrepPrimary | null
  let secondary: PrepPrimary | null
  let third: PrepPrimary | null
  let state = view.state
  let reason: ScriptErrorCard['reason'] = { ns: 'errors', ...scriptErrorReason(exception, line) }
  switch (remedy.kind) {
    case 'ai_fix':
      ;[primary, secondary, third] = [handOff, copy, null]
      break
    case 'connect_ai':
      ;[primary, secondary, third] = copied && rerun ? [rerun, null, connect] : [copy, connect, rerun]
      break
    case 'revert_ai_edit':
      ;[primary, secondary, third] = [{ kind: 'revert_ai_edit', session: remedy.session }, handOff, copy]
      // 脚本正是 AI 刚改出来的那一版：原因句说清是在 AI 改过之后坏的
      reason = { ns: 'workspace', key: 'prep.line.aiEditBroke', values: {} }
      break
    default: {
      // feedback（修法走满）：「每次失败都出 AI 入口」的裁决照旧（ADR 0148）——按用户有没有连 AI 排，与 ai_fix / connect_ai 两支一致；
      // 发送入口留在技术详情（卡上不再摆），所以状态仍是 feedback，但不抢主位
      const slots: [PrepPrimary | null, PrepPrimary | null, PrepPrimary | null] = ctx.aiConnected
        ? [handOff, copy, rerun]
        : copied && rerun
          ? [rerun, null, connect]
          : [copy, connect, rerun]
      ;[primary, secondary, third] = slots
      state = 'feedback'
    }
  }
  return {
    ...view,
    state,
    remedy,
    primary,
    secondary,
    third,
    primaryDisabled: false,
    ghost: null,
    slot: null,
    aiFix: false,
    scriptError: { exception, line, reason, copied, primaryIsHandOff: primary?.kind === 'ai_fix' && primary.label === 'handOff' },
  }
}

/**
 * AI 环境修复暂时做不了（`ai_fix_unavailable`，点过「使用你的 AI 来修复」之后）：同一张卡落成一句话
 * 「这个问题 AI 暂时还不会修」+ 主按钮「发送」。次按钮不再摆（刚说完不会修）；下一次运行出新尝试后卡片自然换回。
 */
export function withAiUnavailable(view: PrepView): PrepView {
  return {
    ...view,
    state: 'ai_unavailable',
    sentence: { key: 'aiUnavailable', values: view.sentence.values },
    primary: { kind: 'feedback' },
    secondary: null,
    primaryDisabled: false,
    ghost: 'later',
    slot: null,
    aiFix: false,
    scriptError: null,
    third: null,
    tone: 'bad',
  }
}

export function prepView(entry: PrepEntry, ctx: PrepContext): PrepView {
  return withRemedy(prepViewBase(entry, ctx), entry.report, ctx)
}

function prepViewBase(entry: PrepEntry, ctx: PrepContext): PrepView {
  const script = targetName(entry)
  const v = { script }
  if (entry.failure) return view('check_failed', 'checkFailed', v, { kind: 'reopen', label: 'retry' }, { tone: 'bad' })
  const report = entry.report
  if (!report) {
    if (entry.connection === 'lost') return offline(v, ctx.engineExited)
    return view('checking', 'checking', v, null, { tone: 'busy', slot: 'progress' })
  }
  if (entry.connection === 'lost') return offline(v, ctx.engineExited)
  let base = fromReport(report, entry, ctx, script)
  if (entry.rejection) base = { ...base, state: 'rejected', sentence: { key: 'rejected', values: v } }
  else if (entry.restarted && report.phase === 'ready_to_run') {
    base = { ...base, state: 'restarted', sentence: { key: 'restarted', values: v }, tone: 'mute' }
  }
  if (report.target.kind === 'script' && !BUSY.has(report.phase)) {
    const missing = ctx.missingArgs ?? 0
    if (missing > 0 && (ARGS_GATED.has(base.state) || ctx.argsChanged)) {
      return view('args', 'argsMissing', { script, count: missing }, { kind: 'reopen', label: 'continue' }, {
        primaryDisabled: true,
        slot: 'args',
        argsOpen: true,
      })
    }
    if (ctx.argsChanged) {
      return view('args_changed', 'argsReady', v, { kind: 'reopen', label: 'continue' }, { slot: 'args', argsOpen: true })
    }
  }
  return base
}

/** 项目自带的环境还没体检（后端 `dependencies` 检查项的 `deferred`）：运行时才检查，跑不了会回到安装。 */
const projectEnvDeferred = (report: PreparationReport): boolean =>
  report.checks.some((c) => c.id === 'dependencies' && c.detail?.deferred === 'project_environment')

const offline = (v: Record<string, unknown>, engineExited?: boolean) =>
  // 不画活动条：断线 / 引擎已停时没有任何东西在推进，一条在扫的条是假的「还在动」
  view('offline', engineExited ? 'engineStopped' : 'offline', v, null, { tone: 'mute', step: 1 })

/**
 * 只定义了画图函数、没有调用的库模块（后端 `libmodule`，TVD-Y5JF）：跑它不会出图。找到了 import 它的入口脚本就把主按钮换成
 * 「运行它」（排第一的那个；其余在详情里），「仍然运行」作次按钮；一个都没找到就只说这一句，主按钮仍是运行。
 * 不是 `ready`：「打开并运行」入口不会代用户认领，也不会先为它装依赖。
 * 不带状态图标：这是一句说明、不是要用户回答的问题（灰色问号既不对意思，两行标题时也显得没对齐，2026-11-15 用户）。
 */
function libraryView(report: PreparationReport, v: { script: string }): PrepView | null {
  const lib = find(report, 'library_module')
  if (!lib) return null
  const [top] = lib.payload.entries
  if (top) {
    return view('library_module', top.in_project ? 'libraryEntry' : 'libraryEntryOutside', { ...v, entry: baseNameOf(top.open_script) }, { kind: 'run_entry', entry: top }, {
      secondary: runPrimary(report, 'runAnyway'),
      ghost: null,
    })
  }
  // 此刻没有可运行的动作（解释器被固定 / 作用域冲突…）：主按钮也不能空着，退到「知道了」
  return view('library_module_none', 'libraryNone', v, runPrimary(report, 'runAnyway') ?? { kind: 'dismiss' }, {
    ghost: null,
  })
}

/**
 * 用户已经选过「仍然运行」（这个会话里认领过运行意图——不论它此刻还在等、已执行，还是因为要改他自己的环境被撤回到逐次确认；
 * 或已经跑过一次），或此刻有一件上一次尝试留下的事要他回答：库模块卡让位给原来那张卡——否则要他确认的安装 / 运行目录 / 缺包
 * 被盖住，「仍然运行」就走进死胡同（Codex #1940 P1：意图被撤回成 `revoked` 时也要让位）。用户自己取消的意图不算选过。
 */
const userAwaitsAnswer = (report: PreparationReport): boolean =>
  (!!report.intent && report.intent.status !== 'cancelled') ||
  (report.provider?.attempts ?? 0) > 0 ||
  report.outcome.kind === 'needs_dependencies' ||
  report.requirements.some((r) => 'origin' in r && (r.origin === 'runtime_missing' || r.origin === 'last_attempt'))

/** 脚本名去掉目录与扩展名（`tools/fig6_umap.py` → `fig6_umap`），与素材卡、脚本出错卡的标题同一写法 */
const scriptStem = (name: string): string => name.slice(name.lastIndexOf('/') + 1).replace(/\.[^./\\]+$/, '')

const baseNameOf = (rel: string): string => rel.slice(rel.lastIndexOf('/') + 1)

function fromReport(report: PreparationReport, entry: PrepEntry, ctx: PrepContext, script: string): PrepView {
  const v = { script }
  switch (report.phase) {
    case 'running':
      if (report.outcome.reason === 'cancel_requested') {
        return view('stopping', 'stopping', v, null, { tone: 'busy', slot: 'progress', step: 1 })
      }
      return view('running', 'running', v, { kind: 'background' }, {
        ghost: has(report, 'cancel') ? 'stop' : null,
        tone: 'busy',
        slot: 'progress',
        step: 1,
      })
    case 'awaiting_runtime_input':
      return view('input', report.runtime_input?.secret ? 'inputSecret' : 'input', v, null, {
        input: true,
        slot: 'input',
        step: 1,
        tone: 'mute',
      })
    case 'preparing_environment': {
      // 版本不合、正在自动另建合适版本的环境（ADR 0114 修订 2026-10-23）：一句话 + 进度 + 停止，不问用户
      const pc = report.python_change
      if (pc && pc.state === 'running') {
        const download = pc.base === 'private' && pc.download_bytes > 0
        return view(
          'python_change',
          download ? 'pythonChangeDownload' : 'pythonChange',
          { ...v, version: pc.to, size: Math.max(1, Math.round(pc.download_bytes / 1048576)) },
          { kind: 'background' },
          { ghost: has(report, 'cancel') ? 'stop' : null, tone: 'busy', slot: 'python_change' },
        )
      }
      // 正在装缺的组件（授权里有包名）：「正在安装 umap-learn…」+ 进度条 + 装完自动运行的一句 + 「取消」（UX 4）
      const installing = installPackageNames(report)
      if (installing.length > 0) {
        const named = installSentence(installing, { one: 'installingOne', many: 'installingMany', bare: 'preparing' }, v)
        // 只留「取消」：收起由右上角的「—」承担，等待态不再摆一颗显眼的「放到后台」（UX 4 设计稿）
        return view('preparing', named.key, named.values, null, {
          ghost: has(report, 'cancel') ? 'cancel' : null,
          tone: 'busy',
          slot: 'installing',
        })
      }
      return view('preparing', 'preparing', v, { kind: 'background' }, {
        ghost: has(report, 'cancel') ? 'stop' : null,
        tone: 'busy',
        slot: 'progress',
      })
    }
    case 'ready_to_run': {
      // 来源事实（Import Origin PR4/PR6，只有计数与闭集原因码）：有 import 没有可信的安装名时不说「可以运行了」——
      // 带预填的（后端数在 `confirmable` 里）让用户确认包名；其余只说来源还没法确定，主按钮仍是报告里的运行（改口成「仍然运行」）
      const origins = originsToRaise(report)
      // 可确认的来源优先于弹窗提示：弹窗提示每次检查都在，排在前面这类脚本就永远进不了确认包名；提示仍在详情里（SessionDetails 读 requirements）
      // 也优先于库模块卡：确认包名的对话框只有这张卡的主按钮打得开（Codex #1940）
      if (origins && origins.confirmable) {
        return view('origin_confirm', 'originConfirm', { ...v, count: origins.confirmable }, { kind: 'confirm_origins' }, {
          tone: 'mute',
        })
      }
      // 库模块排在其余「可以运行」的分支前面：跑它不会出图（TVD-Y5JF）；用户已经选过「仍然运行」就让位
      const lib = userAwaitsAnswer(report) ? null : libraryView(report, v)
      if (lib) return lib
      // 脚本会弹窗选文件 / 询问（后端静态识别，不阻塞）：先说这件事，主按钮仍是报告里的 run，只是改口成「仍然运行」。
      // 不另造「让助手改脚本」的入口——叠栈里没有现成的
      const dialog = find(report, 'gui_dialog')
      if (dialog) {
        const { file, ask } = dialogKinds(dialog.payload)
        // 选文件与询问都有：一句话涵盖两者，不塌成只讲文件
        const key = file && ask ? 'dialogBoth' : file ? 'dialogFile' : 'dialogAsk'
        return view('gui_dialog', key, v, runPrimary(report, 'runAnyway'), {
          slot: 'ready',
          tone: 'bad',
        })
      }
      if (origins) {
        return view('origin_unknown', 'originUnknown', { ...v, count: origins.count }, runPrimary(report, 'runAnyway'), {
          tone: 'mute',
        })
      }
      return view('ready', projectEnvDeferred(report) ? 'readyProject' : 'ready', v, runPrimary(report), {
        slot: 'ready',
      })
    }
    case 'completed':
      return completed(report, entry, ctx, script)
    case 'partial':
      // 部分捕获（#1134）：成功那几张照常可进入编辑，失败的图在标题里点名；不是 completed，也不是没出图
      if (report.outcome.kind === 'succeeded') return completed(report, entry, ctx, script)
      if (report.outcome.kind === 'execution_finished_no_figure') {
        const raster = report.no_figure_hint?.kind === 'raster_script' ? report.no_figure_hint : null
        if (raster) {
          // 脚本自己用位图库画成了图片：说出原因；后端确认那张图落在素材库盘点范围内（in_project）才给「打开素材库」，
          // 否则（绝对路径 / 沙盒 / 盘点不认的格式 / 判不出）素材库里找不到它，只给「知道了」。其余折叠进详情
          return view('no_figure_raster', 'noFigureRaster', { ...v, library: RASTER_LIBRARY_NAME[raster.library] ?? raster.library }, { kind: 'convert', script: report.target.script ?? '', library: raster.library, path: raster.path ?? null }, {
            // 次按钮保持现有：素材库里找得到就「打开素材库」，否则「只当图片用」（收起卡片）
            secondary: raster.in_project === true ? { kind: 'open_assets' } : { kind: 'dismiss' },
            ghost: null,
            tone: 'mute',
            step: 1,
          })
        }
        // 只定义了画图函数的库模块：跑完没图是它本来的样子，指向调用它的入口脚本（不摆 AI 修复，TVD-Y5JF）
        const lib = libraryView(report, v)
        if (lib) return lib
        if (report.no_figure_hint?.kind === 'copied_images') {
          // 只复制现成图片的脚本（不画图）：说清楚它本来就没画图，直接打开输出的图片；不是失败卡，不摆 AI 修复（TVD-537W）
          return view('no_figure_copied', 'noFigureCopied', v, { kind: 'open_assets' }, {
            secondary: { kind: 'dismiss' },
            ghost: null,
            tone: 'mute',
            step: 1,
          })
        }
        // 脚本先判空、数据不在就什么也不画：后端把静态指认载荷（`input_location`）一并给了——与 `missing_data` 同一个出口，
        // 不只剩一句「没有出图」（在上面的两种提示之后看，别回退 #1823 的「只复制现成图片」判断）
        const lost = find(report, 'input_location')
        if (lost) return missingDataView(lost, v, report, ctx)
        return view('no_figure', 'noFigure', v, { kind: 'dismiss' }, { ghost: null, tone: 'mute', step: 1 })
      }
      return view('not_registered', 'notRegistered', v, { kind: 'open_registry' }, { tone: 'bad', step: 1 })
    case 'cancelled':
      return view('cancelled', 'cancelled', v, runPrimary(report, 'runAgain'), { tone: 'mute', step: 1 })
    default:
      return needsSomething(report, script, ctx)
  }
}

function completed(report: PreparationReport, entry: PrepEntry, ctx: PrepContext, script: string): PrepView {
  const v = { script }
  if (report.outcome.kind === 'static_source') return view('static', 'static', v, null, { tone: 'ok', step: 2 })
  if (entry.editing.length > 0) {
    return ctx.editReady
      ? view('edit_ready', 'editReady', v, null, { tone: 'ok', step: 2 })
      : view('edit_opening', 'editOpening', v, null, { tone: 'busy', step: 2 })
  }
  const count = (report.captured ?? []).length
  // 老后端没有 `captured`：不猜图名
  if (count === 0) return view('completed', 'completedNoList', v, null, { tone: 'ok', step: 2 })
  // 无参数运行整条替换了这个脚本的图名（T03 已知缺口，T09b）：标题照旧，详情里说清哪些旧图不再关联、怎么恢复。
  // 名字来自后端报告（`unlinked_stems`），这里不比对任何清单
  const failed = (report.failed_figures ?? []).map((f) => f.stem)
  if (failed.length > 0) {
    return view(
      'completed_partial',
      'completedPartial',
      { script, done: count, total: count + failed.length, names: listJoin(failed) },
      { kind: 'enter_edit', count },
      { tone: 'bad', slot: 'figures', step: 2 },
    )
  }
  const unlinked = (report.unlinked_stems ?? []).length > 0
  return view(unlinked ? 'completed_unlinked' : 'completed', 'completed', { script, count }, { kind: 'enter_edit', count }, {
    tone: 'ok',
    slot: 'figures',
    step: 2,
  })
}

/** 过长的路径中间换成 `…`，保留开头的盘符 / 根与尾巴（`/Users/…/data/values.csv`）；够短原样 */
export function tailOfPath(path: string, max = 44): string {
  if (path.length <= max) return path
  const sep = path.includes('\\') && !path.includes('/') ? '\\' : '/'
  const parts = path.split(sep)
  const head = parts.length > 1 && parts[0] === '' ? sep + (parts[1] ?? '') : (parts[0] ?? '')
  let tail = parts[parts.length - 1] ?? ''
  for (let i = parts.length - 2; i > 1; i--) {
    const next = `${parts[i]}${sep}${tail}`
    if (head.length + 2 + next.length > max) break
    tail = next
  }
  return `${head}${sep}…${sep}${tail}`
}

/**
 * 缺数据 · 用户之前指认过这份数据（ADR 0173）：一句话 + 一个主按钮 + 至多两个次按钮，没有「稍后」（卡片只能缩小）。
 * 每个终态至少有两条出路：c1 复制 / 换一份；c2 授权后复制；c3 打开系统设置；c4 改脚本里的路径——c2 以后都带「改脚本里的路径」与「让 AI 修复」
 */
function copyCard(
  payload: MissingInputOffer,
  copy: MissingInputCopy,
  v: { script: string },
  override: CopyOverride | undefined,
): PrepView {
  const state = override?.state ?? copy.state
  const kind = override?.protected_kind ?? copy.protected_kind
  const rewrite: PrepPrimary = { kind: 'rewrite_path', payload }
  const opts = { step: 1 as const, ghost: null }
  // 一句话不许把卡片撑高：路径只留尾巴（文件名与上一两级），完整路径在悬停说明里
  const vals = { ...v, path: tailOfPath(copy.target), dir: copy.dir_name || copy.dir, source: copy.source, target: copy.target }
  if (state === 'denied') return view('missing_data', 'copyDenied', vals, { kind: 'grant_copy', payload }, { ...opts, secondary: rewrite })
  if (state === 'macos_protected') {
    // 受保护的是哪个文件夹：桌面 / 文稿 / 下载 / iCloud 云盘由卡片按语言说名字（`folderKind`），外置卷说它自己的名字
    const values = { ...vals, dir: copy.protected_name ?? vals.dir, folderKind: kind && kind !== 'volume' ? kind : null }
    return view('missing_data', 'copyProtected', values, { kind: 'open_privacy' }, { ...opts, secondary: rewrite })
  }
  if (state === 'auth_failed') return view('missing_data', 'copyFailed', vals, rewrite, opts)
  return view('missing_data', 'copyAsk', vals, { kind: 'copy_run', payload }, { ...opts, secondary: { kind: 'other_data', payload } })
}

/** 缺数据的卡（指认 / 复制提议）：失败的 `missing_input` 与「没出图但判出缺数据」共用这一处 */
function missingDataView(
  missing: Extract<PreparationRequirement, { kind: 'input_location' }>,
  v: { script: string },
  report: PreparationReport,
  ctx: PrepContext,
): PrepView {
  const copy = missing.payload.copy
  if (copy) return copyCard(missing.payload, copy, v, ctx.copyOverrides?.[copyOverrideKey(report.provider.attempt_id, missing.payload.requested)])
  return view('missing_data', 'missingData', v, { kind: 'missing_input', payload: missing.payload }, { step: 1 })
}

/** 「发给我们看看」：发送入口开着才有；关着返回 null，调用方退回原来的按钮 */
const sendUs = (ctx: PrepContext): PrepPrimary | null => (ctx.canSendReport ? { kind: 'feedback', label: 'sendUs' } : null)

/**
 * 失败码本身在 `errors:backend.<code>` 里就有一句人话、而准备卡原来只显示「运行出错了」+ 原始异常的那几个码
 * （输出文件夹没写权限 / 脚本自己 `sys.exit` / 项目外文件夹读不了而没有一键修复令牌）：卡片的那一句话用它，原始报错仍在详情里
 */
const ERROR_TEXT_CODES = new Set(['output_folder_read_only', 'script_exited', 'import_folder_unreadable'])
/** 其中没有任何动作能让「再试一次」成功的：没有别的出路就发给我们看看 */
const ERROR_TEXT_RETRY_FUTILE = new Set(['output_folder_read_only', 'import_folder_unreadable'])
/** 联合计划 `blocked` 的原因里，有一条用户能走通的出路的（其余是改依赖声明 / 后端判定，没有一键的修法） */
const BLOCKED_OWN_EXIT: Record<string, PrepPrimary> = {
  dependency_declaration_unsupported: { kind: 'pick_environment' },
  dependency_target_unavailable: { kind: 'open_environment' },
}

/** 等用户 / 走不通：先看要先答的事，再看结局 */
function needsSomething(report: PreparationReport, script: string, ctx: PrepContext): PrepView {
  const v = { script }
  // 库模块先于运行目录 / 装依赖：跑它不会出图，不该先让用户为它选目录、装几分钟依赖（TVD-Y5JF）。
  // 用户已经选了「仍然运行」、正等他回答一件事时让位
  const lib = userAwaitsAnswer(report) ? null : libraryView(report, v)
  if (lib) return lib
  const env = find(report, 'environment_choice')
  if (env) {
    // 只在确认模式（`TAVOTTO_ENV_ADOPTION=confirm`）出现：默认检测模式下用哪一套由程序决定，不问（ADR 0114 §六）
    const rec = env.payload
    if (rec?.decision?.locked_by) return view('env_locked', 'envLocked', v, { kind: 'open_environment' })
    const pick = rec?.candidates?.find((c) => c.id === rec.recommended_id)
    if (pick) return view('env_choice', 'envChoice', v, { kind: 'adopt', candidate: pick })
    return view('env_choice', 'envChoiceOpen', v, { kind: 'open_environment' })
  }
  const workdir = find(report, 'workdir_choice')
  if (workdir?.payload) {
    return view('workdir', 'workdir', v, { kind: 'workdir', payload: workdir.payload }, {
      // 推荐项来自后端；歧义时不预选，选中之前按钮置灰（卡片按选择定）
      primaryDisabled: !workdir.payload.recommended,
      slot: 'workdir',
    })
  }
  const pinned = find(report, 'dependency_pinned')
  if (pinned) {
    // 后端量到被固定的解释器里缺哪些 import 就一并列出来（一行，QA-WIN-12）；没量到保持原来的笼统一句
    const missing = (pinned.payload?.missing ?? []).filter((n): n is string => typeof n === 'string' && n !== '')
    return missing.length > 0
      ? view('deps_pinned', 'envLockedMissing', { ...v, names: listJoin(missing) }, { kind: 'open_environment' })
      : view('deps_pinned', 'envLocked', v, { kind: 'open_environment' })
  }
  const scope = find(report, 'dependency_scope_choice')
  if (scope) {
    return view('deps_scope', 'depsScope', v, has(report, 'prepare_dependencies') ? act('prepare_dependencies', 'switchScope') : null)
  }
  const deps = find(report, 'dependency_authorization')
  if (deps) {
    // 报告里有「打开并运行」、而这次安装只进 Tavotto 自己的环境（授权合同的范围）：主按钮就是它，装完自动接着运行；
    // 要改用户自己环境的安装不在合同里，仍是逐次确认的「安装」
    const installAction = report.actions.find((a) => a.kind === 'prepare_dependencies')
    const prepare =
      installAction === undefined
        ? null
        : has(report, 'run_when_ready') && deps.origin !== 'runtime_missing' && !installAction.impact.modifies_user_environment
          ? act('run_when_ready', 'installRun')
          : act('prepare_dependencies', 'install')
    if (deps.origin === 'runtime_missing') {
      const p = (deps.payload ?? {}) as { module?: string; installable?: boolean; route?: string }
      if (!p.installable) {
        // 按后端去向翻译，不根据模块名再判平台；平台限制无法通过换 Python 补齐。
        const values = { script, module: p.module ?? '' }
        if (p.route === 'unsupported_platform') {
          return view('deps_platform', 'depsPlatform', values, null, { tone: 'bad' })
        }
        const pick: PrepPrimary = { kind: 'pick_environment' }
        if (p.route === 'stdlib_missing') {
          const builtin = report.environment?.kind === 'builtin'
          return view('deps_stdlib', builtin ? 'depsStdlib' : 'depsStdlibOther', values, pick)
        }
        return view('deps_unknown', 'depsUnknown', values, pick)
      }
      return view('deps_runtime', 'depsRuntime', { script, module: p.module ?? '' }, prepare, { slot: 'install' })
    }
    // 缺组件（UX 4）：与环境自动换用之后的那张卡是同一张——标题点名「哪个脚本需要装什么」，主按钮「安装并运行」
    const named = installSentence(installPackageNames(report), { one: 'installOne', many: 'installMany', bare: 'install' }, { ...v, name: scriptStem(script) })
    const card = view('deps', named.key, named.values, prepare, { slot: 'install' })
    return card
  }
  const missing = find(report, 'input_location')
  const code = report.outcome.code ?? ''
  if (report.outcome.kind === 'failed' && code === 'script_needs_arguments') {
    // 用户已经给了参数、脚本仍因参数停下（`params.argv_count` 来自后端本地错误详情）：别再说"没有传入"
    const given = Number(report.result?.error?.params?.argv_count)
    return given > 0
      ? view('needs_args', 'argsRejected', { count: given }, { kind: 'reopen', label: 'continue' }, { slot: 'args', argsOpen: true })
      : view('needs_args', 'needsArgs', v, { kind: 'reopen', label: 'continue' }, { slot: 'args', argsOpen: true })
  }
  // safe 守卫拦下了脚本的文件操作、脚本随后又读了它（P01a）：重试得到同样的结果，没有「再试一次」。
  // 桌面用户发起的运行里后端会在同一会话里自动换成保留文件语义的执行再跑一次（ADR 0127），所以走到这里只有一种情况：
  // 后端没有回退（项目设成只用安全运行 / 运维关了回退 / 老后端）——如实说为什么，不替用户换环境重跑，没有主按钮。
  // 原因来自账本里的闭集理由码（`declined`），前端不另判
  if (report.outcome.kind === 'failed' && code === 'safe_file_operation_blocked') {
    // 浏览器模式（ADR 0127 修订 2026-10-30）：后端没静默回退，但给了一张「用户点一次才换」的确认——一句话 + 一个主按钮，
    // 不进 AI 修复（`withRemedy` 看到 remedy 是 `switch_native` 就不摆 AI 次按钮）。按钮来自报告里的动作，前端不判
    if (has(report, 'confirm_native_run')) {
      // 主句点名这张图（长名字中间省略）；拿不到名字（目标不是脚本）才退回不点名的那句
      const shown = report.target.stem || scriptStem(script)
      const name = shown ? ellipsizeName(shown, (t) => [...t].length, 24, 6) : ''
      return view(
        'file_ops_confirm',
        name ? 'fileOpsConfirmNamed' : 'fileOpsConfirm',
        name ? { ...v, name } : v,
        act('confirm_native_run', 'allowRun'),
        { tone: 'bad', step: 1 },
      )
    }
    const declined = currentAttempt(report)?.declined
    const key =
      declined === 'policy_safe_only'
        ? 'fileOpsBlockedSafeOnly'
        : declined === 'fallback_disabled'
          ? 'fileOpsBlockedOff'
          : 'fileOpsBlocked'
    return view('file_ops_blocked', key, v, null, { tone: 'bad', step: 1 })
  }
  if (missing) return missingDataView(missing, v, report, ctx)
  const fallback = has(report, 'recheck') ? act('recheck', 'recheck') : null
  switch (report.outcome.kind) {
    case 'stale':
      return view('stale', 'stale', v, fallback)
    case 'unknown':
      return view(code === 'attempt_expired' ? 'expired' : 'unknown', code === 'attempt_expired' ? 'expired' : 'unknown', v, fallback)
    case 'blocked':
      if (report.checks.some((c) => c.id === 'environment' && c.status === 'blocked')) {
        // 找不到能跑它的那一套：与缺组件同一张卡（检测模式下后端通常直接给安装待办；没有安装动作时到设置里看）
        return view('env_blocked', 'install', v, has(report, 'prepare_dependencies') ? act('prepare_dependencies', 'install') : { kind: 'open_environment' }, { slot: 'install' })
      }
      return blockedView(report, v, fallback, ctx)
    case 'failed':
      if (report.outcome.reason === 'dependency_preparation') return view('deps_failed', 'depsFailed', v, fallback, { tone: 'bad' })
      if (code === 'script_needs_input' || code === 'script_input_timeout') {
        // 脚本中途要输入而这一次没有人能答：再运行一次，提问会出现在卡片里（口令类说清不会被记住）
        // 口令：理由是 secret_required，或读取方式本身是 getpass（首问无人应答 / 超时时理由是别的）
        const params = report.result?.error?.params
        const secret = params?.reason === 'secret_required' || params?.input_kind === 'getpass'
        return view('input_unanswered', secret ? 'inputUnansweredSecret' : 'inputUnanswered', v, runPrimary(report, 'retry') ?? fallback, {
          tone: 'bad',
          step: 1,
        })
      }
      if (code === 'interpreter_cache_denied') {
        // 这个 Python 在 Tavotto 的缓存里建不了目录（脚本还没开始跑）：后端说得出该清哪一层选择就给「改用自带的 Python」，
        // 说不出（失败的本来就是 Tavotto 自己的解释器）就只说这句事实 + 再试一次
        // 说不出（失败的本来就是 Tavotto 自己的解释器）：「再试一次」必然再失败，改成发给我们看看（发送入口关着才维持原样）
        const sw = report.result?.error?.params?.switch
        const primary: PrepPrimary | null =
          sw === 'global' || sw === 'project' || sw === 'both'
            ? { kind: 'use_builtin_python', scope: sw }
            : (sendUs(ctx) ?? runPrimary(report, 'retry') ?? fallback)
        return view('cache_denied', 'cacheDenied', v, primary, { tone: 'bad', step: 1 })
      }
      if (code === 'module_blocked_by_os_policy') {
        // Windows 的系统安全策略拒绝装载编译扩展（TVD-4H2M）：如实说这一句，不引向装包 / AI。出口与 interpreter_cache_denied 同一条：
        // 后端说得出该清哪一层选择就给「改用自带的 Python」；失败的本来就是 Tavotto 自己的解释器时「再试一次」必败，改成发给我们看看
        const params = report.result?.error?.params
        const sw = params?.switch
        const primary: PrepPrimary | null =
          sw === 'global' || sw === 'project' || sw === 'both'
            ? { kind: 'use_builtin_python', scope: sw }
            : (sendUs(ctx) ?? runPrimary(report, 'retry') ?? fallback)
        return view('os_policy', 'errorText', { ...v, ...params, textKey: backendTextKey(code, params) }, primary, { tone: 'bad', step: 1 })
      }
      if (code === 'import_folder_unreadable') {
        // 有令牌 = 后端认定这台机器上能一键修（只有 Windows 才发）：主按钮「修复权限」；没有令牌保持原来的通用失败卡
        const token = report.result?.error?.params?.repair_token
        if (typeof token === 'string' && token) {
          const folder = String(report.result?.error?.params?.folder ?? '')
          return view('folder_unreadable', 'folderUnreadable', { script, folder }, { kind: 'repair_folder', token }, { tone: 'bad', step: 1 })
        }
      }
      if (code === 'import_folder_abi_mismatch') {
        // 有令牌 = 后端登记了这个文件夹：主按钮「跳过这个文件夹重跑」；没有令牌（没打开项目 / 老后端）保持通用失败卡
        const params = report.result?.error?.params
        const token = params?.ignore_token
        if (typeof token === 'string' && token) {
          const values = { script, folder: String(params?.folder ?? ''), abi: String(params?.abi ?? ''), current: String(params?.current ?? '') }
          return view('folder_abi', 'folderAbi', values, { kind: 'skip_folder', token }, { tone: 'bad', step: 1 })
        }
      }
      if (code === 'image_format_mismatch') {
        // 图片内容与扩展名不符（TVD-3MWS）：直接用 Python 跑同样失败，与运行方式 / 环境无关。一句话点名文件（没有文件名就说「这张图片」），
        // 主按钮沿用「再试一次」（用户换好文件后重跑）；不新增入口，AI 修复保持在详情菜单里
        const params = report.result?.error?.params
        const textKey = params?.file ? 'backend.image_format_mismatch_file' : 'backend.image_format_mismatch'
        // 独立的状态：remedy 的「AI 修复」不顶掉主按钮（换个文件才是出路），只留作次入口
        return view('image_format', 'errorText', { ...v, ...params, textKey }, runPrimary(report, 'retry') ?? fallback, { tone: 'bad', step: 1 })
      }
      if (TEX_CODES.has(code)) {
        // TeX 工具链失败（缺命令 / 缺宏包或字体 / 编译错误 / 原因不明）：说 errors:backend.<code> 那句针对性说明，
        // 不再落成笼统的「运行出错了」。参数来自后端 `pool.recovery_params`（command / file / line）；
        // `tex_failed` 的 {{error}} 取 traceback 末行，与失败卡详情同一读法
        const params = report.result?.error?.params
        const tb = (report.result?.error?.traceback ?? '').split('\n').map((l) => l.trim()).filter(Boolean)
        const values = { ...v, ...params, code, error: String(tb[tb.length - 1] ?? report.result?.error?.message ?? '') }
        const missing = code === 'tex_command_missing' || code === 'tex_package_missing'
        const key = code === 'tex_command_missing' ? 'texCommand' : code === 'tex_package_missing' ? 'texPackage' : 'tex'
        return view(missing ? 'tex_missing' : 'failed', key, values, runPrimary(report, 'retry') ?? fallback, { tone: 'bad', step: 1 })
      }
      if (ERROR_TEXT_CODES.has(code)) {
        const params = report.result?.error?.params
        const tb = (report.result?.error?.traceback ?? '').split('\n').map((l) => l.trim()).filter(Boolean)
        const values = { ...v, ...params, textKey: `backend.${code}`, error: String(tb[tb.length - 1] ?? report.result?.error?.message ?? '') }
        const retry = runPrimary(report, 'retry') ?? fallback
        return view('failed', 'errorText', values, (ERROR_TEXT_RETRY_FUTILE.has(code) ? sendUs(ctx) : null) ?? retry, { tone: 'bad', step: 1 })
      }
      // 换成原样运行之后又出错了：一句话说明已经换过（脚本自己的错误原文与运行记录在详情里），主按钮仍是再试一次
      return view('failed', fellBack(report) ? 'failedAfterFallback' : 'failed', v, runPrimary(report, 'retry') ?? fallback, {
        tone: 'bad',
        step: 1,
      })
    case 'cancelled':
      return view('cancelled', 'depsCancelled', v, fallback, { tone: 'mute' })
    default:
      return view('attention', 'attention', v, runPrimary(report) ?? fallback)
  }
}

/**
 * 「现在还不能运行」（`blocked`，检查就判定走不通且不是缺环境）：把后端给的原因那一句当卡片的话（与依赖弹窗同一张 `engine.dependencyBlocked_*` 表，
 * 码闭集 = `JOINT_BLOCK_CODES`）。主按钮按原因给能走通的出路；确定性原因下「重新检查」必败，退到发给我们看看（发送入口关着才留「重新检查」）。
 */
function blockedView(report: PreparationReport, v: { script: string }, fallback: PrepPrimary | null, ctx: PrepContext): PrepView {
  const check = report.checks.find((c) => c.id === 'dependencies' && c.status === 'blocked')
  const reasons = Array.isArray(check?.detail?.reasons) ? (check.detail.reasons as unknown[]) : []
  const code = [check?.code, ...reasons].find((c): c is JointBlockCode => (JOINT_BLOCK_CODES as readonly unknown[]).includes(c))
  if (!code) return view('blocked', 'blocked', v, fallback)
  return view('blocked', 'errorText', { ...v, textKey: `engine.dependencyBlocked_${code}` }, BLOCKED_OWN_EXIT[code] ?? sendUs(ctx) ?? fallback, {
    tone: 'bad',
  })
}

/**
 * 素材库脚本行上的那几个字（元数据档，不是句子；`workspace:prep.row.<key>`）：只翻译 phase / outcome，不另判。
 * 回 null = 这一行没有准备会话，行照旧显示自己的清单状态。
 */
export function prepRowKey(entry: PrepEntry | undefined): { key: string; values: Record<string, unknown> } | null {
  if (!entry) return null
  if (entry.failure) return { key: 'attention', values: {} }
  const report = entry.report
  if (!report) return { key: entry.connection === 'lost' ? 'offline' : 'checking', values: {} }
  if (entry.connection === 'lost') return { key: 'offline', values: {} }
  switch (report.phase) {
    case 'running':
      return { key: 'running', values: {} }
    case 'awaiting_runtime_input':
      return { key: 'input', values: {} }
    case 'preparing_environment':
      return { key: 'preparing', values: {} }
    case 'ready_to_run': {
      const origins = originsToRaise(report)
      if (origins) return { key: origins.confirmable ? 'originConfirm' : 'originUnknown', values: {} }
      return { key: projectEnvDeferred(report) ? 'readyProject' : 'ready', values: {} }
    }
    case 'completed':
      return report.outcome.kind === 'succeeded'
        ? { key: 'captured', values: { count: (report.captured ?? []).length } }
        : { key: 'static', values: {} }
    case 'partial':
      if (report.outcome.kind === 'succeeded') {
        const done = (report.captured ?? []).length
        return { key: 'capturedPartial', values: { done, total: done + (report.failed_figures ?? []).length } }
      }
      return { key: report.outcome.kind === 'execution_finished_no_figure' ? 'noFigure' : 'attention', values: {} }
    case 'cancelled':
      return { key: 'cancelled', values: {} }
    default:
      return { key: 'attention', values: {} }
  }
}

/**
 * 这次运行跑完并捕获到了图：`completed`（全部拿到），或 `partial` + `succeeded`（部分捕获：成功那几张照常可用，失败的在
 * `failed_figures` 里——后端 #1134 起不再把它投影成 completed）。其余 partial（没出图 / 登记被拒）不算
 */
export const finishedWithFigures = (report: PreparationReport | null | undefined): report is PreparationReport =>
  !!report && (report.phase === 'completed' || report.phase === 'partial') && report.outcome.kind === 'succeeded'

/**
 * safe → native 静默回退**成功**之后，详情里补的那一行（默认句子与主按钮不变，ADR 0127 裁决静默）。
 * 事实全在后端：账本（`attempt_history`）里本次 run 最后一次尝试是 native 且相对上一次换了执行语义，且这次捕获到的图确实是
 * native 的；`noWriteback` 读描述符自己的 `can_writeback_source`，不在前端推。老后端没有账本 = 不说。
 */
export function nativeFallbackNote(report: PreparationReport | null): { noWriteback: boolean } | null {
  if (!finishedWithFigures(report)) return null
  const history = runAttempts(report)
  if (history.length === 0) return null
  const run = Math.max(...history.map((a) => a.run))
  const last = history.filter((a) => a.run === run).at(-1)
  if (!last || last.profile !== 'native' || !last.changed.includes('profile')) return null
  const native = (report.captured ?? []).filter((c) => c.execution_profile === 'native')
  if (native.length === 0) return null
  return { noWriteback: native.some((c) => !c.can_writeback_source) }
}

/**
 * 句子描述符 → 显示它的那条文案（准备卡标题与状态行第二行共用，只此一份）：句子键不一定在 `prep.line.*` 里。
 * 回描述符而不是翻好的字符串：状态行活得比一次渲染长，切语言要跟着变。
 */
export function prepSentenceMessage(view: PrepView, report: PreparationReport | null | undefined): UiMessage {
  const { key, values } = view.sentence
  // 跑完没出 Matplotlib 图、但脚本自己用位图库写了图片：这句话独立成一组键（`prep.rasterHint.*`）。
  // 没有落盘文件（动态路径 / 只 show / 文件还没出现）：不说「画成图片」，说「画的、不能直接编辑」（ADR 0143 修订 2026-10-23）
  if (view.state === 'no_figure_raster') return msg(report?.no_figure_hint?.path ? 'prep.rasterHint.line' : 'prep.rasterHint.lineNoFile', values, 'workspace')
  // 失败码 / 阻塞原因自己在 errors.json 里那一句人话（原始报错留在卡的详情里）
  if (key === 'errorText') return msg(String(values.textKey), values, 'errors')
  // TeX 编译错误 / 原因不明：说 errors:backend.<code> 那句针对性说明（缺命令 / 缺宏包用 prep.line.texCommand / texPackage 短句）
  if (key === 'tex') return msg(`backend.${String(values.code)}`, values, 'errors')
  if (key === 'copyProtected' && typeof values.folderKind === 'string') {
    return msg('prep.line.copyProtected', { ...values, dir: msg(`prep.folder.${values.folderKind}`, undefined, 'workspace') }, 'workspace')
  }
  return msg(`prep.line.${key}`, values, 'workspace')
}
