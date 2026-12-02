/**
 * 故事线引导（ADR 0229 §1）左栏与舞台取景的纯逻辑：站与屏的状态机、精修站的进展判读、每一屏左栏放什么（标题、选项、主按钮、
 * 退路）、右边舞台此刻取哪一刻 / 指示落在哪 / 镜头对准哪。不读 DOM、不碰 store，`StoryOnboarding` 只负责把它画出来；
 * 左栏稳定性（同一屏里标题不来回换、主按钮不换）由 `storyModel.test.ts` 在 CI 里看护。
 *
 * 文案一律返回描述符（`UiMessage`），由组件按当前语言成文；窄窗（< 960，只留左栏）时换成不提右侧的说法。
 */
import { msg, type UiMessage } from '@/i18n/message'
import { STAGE_TEMPLATES, type DemoPhase, type Moment, type StageFocus, type StageProgress, type StageTarget, type StageTemplate } from '@/onboardingStage/protocol'
import type { StageCamera } from './stageCamera'

/** `onboarding.story.<key>` 的描述符 */
const sk = (key: string, values?: Record<string, unknown>): UiMessage => msg(`onboarding.story.${key}`, values, 'dialogs')

// ------------------------------------------------------------------ 站与屏
export type Station = 'data' | 'script' | 'figure' | 'open' | 'refine' | 'assistant' | 'export'
export type Source = 'data' | 'script'
/** 一屏一屏：站名条上的站 + 站里的几屏（脚本站有「选来源」和「打开并运行」两屏） */
export type Step = 'start' | 'run' | 'figure' | 'open' | 'refine' | 'assistant' | 'export' | 'finish'

const DATA_ROUTE: readonly Station[] = ['data', 'figure', 'refine', 'assistant', 'export']
const SCRIPT_ROUTE: readonly Station[] = ['script', 'open', 'refine', 'assistant', 'export']
const DATA_STEPS: readonly Step[] = ['start', 'figure', 'refine', 'assistant', 'export', 'finish']
const SCRIPT_STEPS: readonly Step[] = ['start', 'run', 'open', 'refine', 'assistant', 'export', 'finish']

/** 还没选来源时按数据路排（第一屏两条路相同） */
export const routeFor = (source: Source | null): readonly Station[] => (source === 'script' ? SCRIPT_ROUTE : DATA_ROUTE)
export const stepsFor = (source: Source | null): readonly Step[] => (source === 'script' ? SCRIPT_STEPS : DATA_STEPS)

export function stationOf(step: Step, source: Source | null): Station {
  if (step === 'start' || step === 'run') return source === 'script' ? 'script' : 'data'
  if (step === 'finish') return 'export'
  return step
}

export function stepAfter(step: Step, source: Source | null): Step {
  const steps = stepsFor(source)
  return steps[Math.min(steps.length - 1, steps.indexOf(step) + 1)]!
}

export function stepBefore(step: Step, source: Source | null): Step {
  const steps = stepsFor(source)
  return steps[Math.max(0, steps.indexOf(step) - 1)]!
}

/** 精修之后接着用同一份副本的几屏 */
export const LATER_STEPS: readonly Step[] = ['assistant', 'export', 'finish']

/** 画法 code → 随包示例模板（ADR 0229 §3a 的闭集）；不在闭集里的画法不接引擎，走离线快照 */
export function templateFor(code: string | null, source: Source | null): StageTemplate | null {
  if (source === 'script') return 'script'
  return code != null && (STAGE_TEMPLATES as readonly string[]).includes(code) && code !== 'script' ? (code as StageTemplate) : null
}

// ------------------------------------------------------------------ 精修站的进展
/** 离线退路（数据路）：先选「T」→ 在图上点一下放下文字 → 在右栏「文字」框里输入 */
export type NotePhase = 'tool' | 'place' | 'type' | 'done'
export function notePhaseOf(typed: string | null, textCount: number, tool: string | null | undefined): NotePhase {
  if (typed) return 'done'
  if (textCount > 0) return 'type'
  return tool === 'text' ? 'place' : 'tool'
}

/**
 * 新放下的那段文字被用户改过的内容（改过才算做完）。`first` 记每段文字第一次出现时的内容，调用方持有并在「重来」时清空；
 * 这里只在第一次见到某段时往里写。
 */
export function typedText(texts: readonly { id: string; text: string }[], first: Record<string, string>): string | null {
  for (const x of texts) if (!(x.id in first)) first[x.id] = x.text
  return texts.find((x) => x.text.trim() !== '' && x.text !== first[x.id])?.text.trim() ?? null
}

/** 接真引擎：没改 → 改了在重画 / 检查还没对新图跑完 → 检查仍报 → 做完 */
export type LivePhase = 'pick' | 'type' | 'render' | 'still' | 'done'
export function livePhaseOf(progress: StageProgress | null, script: boolean): LivePhase {
  const issues = progress?.issues ?? []
  const ylabel = progress?.ylabel?.trim() || null
  const edited = script ? (progress?.legendMoved ?? false) : ylabel != null
  if (!edited) return script || !(progress?.selected ?? []).includes('axes_0.ylabel') ? 'pick' : 'type'
  // 「重画中」包括：图还在画，或画好了但真检查还没对这张新图跑完（这时 issues 仍是上一张图的结论）。
  // 只看前者的话，画好到检查跑完之间那一下会按旧结论显示「检查仍提示…」再翻回来，左栏标题来回换
  const render = progress?.render ?? null
  const rendering = render?.status !== 'ready' || issues.some((x) => x.rule === 'unapplied-override') || progress?.checked === false
  if (rendering) return 'render'
  const stillFlagged = script
    ? issues.some((x) => x.rule === 'legend-over-data')
    : issues.some((x) => x.rule === 'axis-label-format' && x.gid === 'axes_0.ylabel')
  return stillFlagged ? 'still' : 'done'
}

/**
 * 精修站是可以随便点的：用户可能按了 Esc / 点了「退出图内编辑」（图内元素点不中了），或切到了别的画图工具。
 * 这时左边那半句改成「怎么回来」，指示落到要点的地方。窄窗下右边不可见，不提。
 */
export type Lost = 'tool' | 'exited' | null
export function lostOf(progress: StageProgress | null, phase: LivePhase, narrow: boolean): Lost {
  if (narrow || !progress || progress.live !== 'ready') return null
  if (phase !== 'pick' && phase !== 'type' && phase !== 'still') return null
  if (progress.tool !== 'select') return 'tool'
  return progress.elementEdit ? null : 'exited'
}

/** 左边只回显开头一小段（用户可能写得很长），全文在右边 */
export const clip = (x: string): string => (Array.from(x).length > 24 ? `${Array.from(x).slice(0, 24).join('')}…` : x)

/** 后端示例建议的待办标签带「示例：」前缀（卡上要标示例）；左栏回显时去掉 */
export const todoText = (todo: string | null | undefined): string | null => todo?.replace(/^示例：/, '') ?? null

// ------------------------------------------------------------------ 一屏的状态
/**
 * 「从数据到图」开着没有（`ai.data_figure.enabled`，进引导那一刻取一次并固定）。关着时数据路整条不出现：
 * 第一站直接讲脚本路（没有两选一）、四件事只列三格、收尾不出现「选择数据文件夹」。来源一开始就定成脚本路。
 */
export const initialSourceOf = (dataFigure: boolean): Source | null => (dataFigure ? null : 'script')

export interface StoryState {
  step: Step
  source: Source | null
  /** 「从数据到图」开着（进引导时固定）；关着 = 只有脚本路 */
  dataFigure: boolean
  /** 窗口宽 < 960：只留左栏 */
  narrow: boolean
  /** 正在按的那颗主按钮（指示落在右边对应的真按钮上） */
  pressing: Step | null
  preview: string | null
  /** 精修接真引擎中（没退回离线版） */
  liveOn: boolean
  livePhase: LivePhase
  lost: Lost
  /** 用户写的纵轴标题（数据路、接引擎） */
  ylabel: string | null
  notePhase: NotePhase
  typed: string | null
  /** 离线脚本路挑的图例位置 */
  label: number | null
  selecting: boolean
  demoPhase: DemoPhase
  exportAt: 'button' | 'dialog'
  exported: boolean
  exportPhase: 'ready' | 'running' | 'done'
  /** 精修之后几站接着用同一份副本 */
  liveLater: boolean
  /** 进引导前已开着的项目（老用户再看一次）：收尾的主按钮回到它 */
  returnTo: string | null
  /** 此刻真有一条可用的 AI 连接（`readyConnections(caps)` 非空）：助手站主按钮在「继续」与「稍后」之间换 */
  connected: boolean
  /** 助手站连接区停在某一家的第三层（Key 表单 / 连接方式）：那里的「连接」是唯一实心按钮，主按钮让位为文字样式 */
  connectForm?: boolean
}

export type PrimaryAction = 'leaveStart' | 'run' | 'useFigure' | 'next' | 'export' | 'finish' | 'return'
/** 选项区：第一屏的两种来源、出图站的四张备选、离线脚本路的两个图例位置、收尾的回顾 */
export type OptionBlock = 'source' | 'figure' | 'legend' | 'recap' | null
export type StoryLink = 'redo' | 'skipStep'

export interface Screen {
  lead: UiMessage
  rest: UiMessage | null
  options: OptionBlock
  /** 数据路精修：给出可直接粘贴的写法 */
  answer: boolean
  /** `quiet`：降为文字样式（助手站还没连 AI 时的「稍后」：连接区里的按钮才是这一屏要点的） */
  primary: { label: UiMessage; disabled: boolean; pressed: boolean; action: PrimaryAction; quiet?: boolean }
  back: boolean
  links: readonly StoryLink[]
  /** 助手站：示例播放中 / 重播示例（窄窗下都不显示） */
  demoLine: 'playing' | 'replay' | null
  /** 助手站的「四件事」：出不出、哪一格点亮（与右侧正在播的示例对应；窄窗与播完后都不点亮） */
  tasks: { active: AssistantTaskId | null } | null
}

const CONTINUE = sk('continue')

function refineScreen(s: StoryState): Pick<Screen, 'lead' | 'rest' | 'options' | 'answer' | 'primary' | 'links'> {
  const script = s.source === 'script'
  const next = (disabled: boolean) => ({ label: CONTINUE, disabled, pressed: false, action: 'next' as const })
  if (s.liveOn) {
    const p = s.livePhase
    const done = p === 'done'
    let rest: UiMessage | null
    if (done) rest = script ? null : sk('live.dataDone', { text: clip(s.ylabel ?? '') })
    else if (s.lost) rest = sk(s.lost === 'tool' ? 'live.lostTool' : 'live.lostExited')
    else if (script) rest = p === 'render' ? sk('live.scriptRender') : p === 'still' ? sk('live.scriptStill') : sk(s.narrow ? 'live.scriptMoveNarrow' : 'live.scriptMove')
    else if (p === 'render') rest = sk('live.dataRender')
    else if (p === 'still') rest = sk('live.dataStill')
    // 窄窗：「选中纵轴标题」与「粘贴进内容框」并成一句
    else if (s.narrow) rest = sk('live.dataPickNarrow')
    else rest = sk(p === 'type' ? 'live.dataType' : 'live.dataPick')
    return {
      lead: done ? sk(script ? 'live.scriptDoneLead' : 'live.dataDoneLead') : sk(script ? 'live.scriptLead' : 'live.dataLead'),
      rest,
      options: null,
      answer: !script && !done,
      // 窄窗下右边不可见，这一站不要求动手
      primary: next(!s.narrow && !done),
      // 只在真检查仍报、或用户点「丢了」的时候给退路（照着写法改一般一次就过）
      links: p === 'still' || s.lost ? ['redo', 'skipStep'] : [],
    }
  }
  if (!script) {
    const n = s.notePhase
    // 窄窗：放文字、输入两步不出现，只说正式使用时怎么加
    const rest =
      n === 'done'
        ? sk('note.phaseDone', { text: clip(s.typed ?? '') })
        : s.narrow
          ? sk('note.phaseToolNarrow')
          : sk(n === 'tool' ? 'note.phaseTool' : n === 'place' ? 'note.phasePlace' : 'note.phaseType')
    return {
      lead: sk('note.lead'),
      rest,
      options: null,
      answer: false,
      primary: next(!s.narrow && n !== 'done'),
      links: n === 'tool' ? ['skipStep'] : ['redo', 'skipStep'],
    }
  }
  return { lead: sk('legend.lead'), rest: sk('legend.rest'), options: 'legend', answer: false, primary: next(s.label == null || s.selecting), links: [] }
}

/** 这一屏左栏放什么 */
export function screenOf(s: StoryState): Screen {
  const script = s.source === 'script'
  const base = { options: null, answer: false, back: true, links: [], demoLine: null, tasks: null } as const
  const next = { label: CONTINUE, disabled: false, pressed: false, action: 'next' as const }
  switch (s.step) {
    case 'start':
      // 只有一条路时不让用户做单选：第一站直接讲脚本路
      if (!s.dataFigure)
        return {
          ...base,
          lead: sk('start.scriptOnlyLead'),
          rest: sk('start.scriptOnlyRest'),
          back: false,
          primary: { label: CONTINUE, disabled: false, pressed: false, action: 'leaveStart' },
        }
      return {
        ...base,
        lead: sk('data.lead'),
        rest: sk('data.rest'),
        options: 'source',
        back: false,
        primary: { label: CONTINUE, disabled: s.source == null, pressed: false, action: 'leaveStart' },
      }
    case 'run':
      return {
        ...base,
        lead: sk('script.lead'),
        rest: sk(s.narrow ? 'script.restNarrow' : 'script.rest'),
        primary: { label: sk('script.run'), disabled: false, pressed: s.pressing === 'run', action: 'run' },
      }
    case 'figure':
      return {
        ...base,
        lead: sk('figure.lead'),
        rest: sk('figure.rest'),
        options: 'figure',
        primary: { label: sk('figure.use'), disabled: s.preview == null, pressed: s.pressing === 'figure', action: 'useFigure' },
      }
    case 'open':
      return { ...base, lead: sk(s.narrow ? 'open.leadNarrow' : 'open.lead'), rest: sk('open.rest'), primary: next }
    case 'refine':
      return { ...base, ...refineScreen(s) }
    case 'assistant': {
      const demoLine = s.narrow ? null : s.demoPhase === 'done' ? 'replay' : 'playing'
      return {
        ...base,
        lead: sk('assistant.lead'),
        rest: sk(s.narrow ? 'assistant.restNarrow' : 'assistant.rest'),
        // 已连接：「继续」；没连：「稍后」降为文字样式（连接区里的那几行才是这一屏要点的）。
        // 已连接后点「更换」走到某一家的第三层：那里表单的「连接」是唯一实心按钮，「继续」也让位为文字样式
        primary: s.connected
          ? s.connectForm
            ? { ...next, quiet: true }
            : next
          : { label: sk('connect.later'), disabled: false, pressed: false, action: 'next', quiet: true },
        demoLine,
        tasks: { active: demoLine === 'playing' ? DEMO_TASK : null },
      }
    }
    case 'export': {
      const rest =
        s.exportAt === 'button'
          ? sk(s.narrow ? 'export.whereNarrow' : 'export.where')
          : s.exportPhase === 'running'
            ? sk('live.exportRunning')
            : s.exportPhase === 'done' && s.liveLater
              ? sk('live.exportDone')
              : null
      return {
        ...base,
        lead: sk('export.lead'),
        rest,
        primary: s.exported
          ? { label: CONTINUE, disabled: s.exportPhase !== 'done', pressed: false, action: 'next' }
          : { label: sk('export.run'), disabled: s.exportAt === 'button', pressed: s.pressing === 'export', action: 'export' },
      }
    }
    case 'finish':
      return {
        ...base,
        lead: sk('finish.lead'),
        rest: s.returnTo != null ? null : sk(script ? 'finish.restScript' : 'finish.restData'),
        options: 'recap',
        primary:
          s.returnTo != null
            ? { label: sk('finish.primaryReturn', { name: s.returnTo }), disabled: false, pressed: false, action: 'return' }
            : { label: sk(script ? 'finish.primaryScript' : 'finish.primaryData'), disabled: false, pressed: false, action: 'finish' },
      }
  }
}

// ------------------------------------------------------------------ 助手站的「四件事」
export type AssistantTaskId = 'data' | 'env' | 'review' | 'edit'
/** 只在某项能力开着时才列出的格：`data_figure` = 「从数据到图」（后端能力表 `data_figure_enabled`，缺省 = 关） */
export type AssistantTaskRequires = 'data_figure'
export interface AssistantTask {
  id: AssistantTaskId
  requires?: AssistantTaskRequires
}
/**
 * 四件事，按显示顺序。第一格「分析数据并出图」这项能力在 main 上默认仍关（等负责人确认是否随 1.0 打开），
 * 由 `requires: 'data_figure'` 按能力表决定是否列出；其余三格总在。文案在 `onboarding.story.assistant.task.<id>.{name,hint}`。
 */
export const ASSISTANT_TASKS: readonly AssistantTask[] = [{ id: 'data', requires: 'data_figure' }, { id: 'env' }, { id: 'review' }, { id: 'edit' }]
/** 右侧示例演示的是哪一件（演示播放时这一格点亮） */
export const DEMO_TASK: AssistantTaskId = 'edit'

/** 按能力开关筛出这一刻要列出的几格（顺序不变） */
export function assistantTasksOf(enabled: Readonly<Record<AssistantTaskRequires, boolean>>): AssistantTask[] {
  return ASSISTANT_TASKS.filter((x) => x.requires == null || enabled[x.requires])
}

/**
 * 四件事随窗口高度降级（左栏不出滚动）：先藏每格的说明行只留名称，再把各格收成一行。
 * `full` = 图标 + 名称 + 说明；`names` = 图标 + 名称；`row` = 一行排开（图标在上、名称在下）。
 * 阈值按 1024 × 680（桌面窗口的最小尺寸）下左栏的排版算：标题三行、连接区四行（高级版开着时）、主按钮与重播一行。
 */
export type TaskTier = 'full' | 'names' | 'row'
/**
 * 四件事的高度档（第一层的外发说明可见优先，四件事让位）：窗口高度 ≤ `names` 时藏说明只留名称，≤ `row` 时收成一行。
 * 连接区第一层多出高级版那一行（收款入口打开时）要多让一行的高度：`namesPro` 代替 `names`。
 * 阈值由 `web/scripts/story-left-fit.mjs` 实测定：默认窗口 1280×860 与 1280×800（没有高级版行）都带说明。
 */
export const TASK_TIER_QUERY = { names: '(max-height: 799px)', namesPro: '(max-height: 859px)', row: '(max-height: 719px)' } as const
export function taskTierOf(matches: (query: string) => boolean, proRow = false): TaskTier {
  if (matches(TASK_TIER_QUERY.row)) return 'row'
  if (matches(proRow ? TASK_TIER_QUERY.namesPro : TASK_TIER_QUERY.names)) return 'names'
  return 'full'
}
/** 这一档怎么排：几列、带不带说明。四格两两成行；三格（第一格不列时）也是两列（2 + 1，不排成与连接区同构的一列）；`row` 档排成一行 */
/** 左栏窄到「一行四个」名称放不下的窗口宽度（左栏 36%、最小 380px 时）：这时最矮一档改成 2×2 的纯名称，不折成 3 + 1 */
export const TASK_ROW_NARROW_QUERY = '(max-width: 1100px)'
export function taskLayoutOf(tier: TaskTier, count: number, narrowRow = false): { cols: number; hint: boolean } {
  if (tier === 'row') return { cols: narrowRow && count === 4 ? 2 : count, hint: false }
  return { cols: Math.min(2, count), hint: tier === 'full' }
}

// ------------------------------------------------------------------ 舞台取景
export interface StageShape {
  moment: Moment
  focus: StageFocus
  target: StageTarget
  camera: StageCamera
}

/** 右边那扇真工作台此刻的样子：哪个时刻、压淡哪里、指示落在哪、镜头对准哪 */
export function stageShapeOf(s: StoryState): StageShape {
  const script = s.source === 'script'
  switch (s.step) {
    case 'start':
      if (s.source === 'data') return { moment: 'A', focus: 'rail-data', target: 'rail-data', camera: 'data' }
      return { moment: script ? 'S0' : '0', focus: 'none', target: null, camera: 'overview' }
    case 'run':
      return { moment: 'S0', focus: 'main', target: 'prep-run', camera: 'overview' }
    case 'figure': {
      const pressed = s.pressing === 'figure'
      return { moment: 'B', focus: 'main', target: pressed ? 'create' : 'candidate', camera: pressed ? 'press' : 'figure' }
    }
    case 'open':
      return { moment: 'S1', focus: 'canvas', target: null, camera: 'refine' }
    case 'refine': {
      if (s.liveOn) {
        // 真引擎：用户亲手改；指示只指「点这里」
        const p = s.livePhase
        const target: StageTarget =
          s.lost === 'tool'
            ? 'tool-select'
            : s.lost === 'exited'
              ? 'figure'
              : p === 'pick'
                ? script
                  ? 'legend'
                  : 'ylabel'
                : p === 'type' || p === 'still'
                  ? script
                    ? 'legend'
                    : 'content'
                  : null
        return { moment: script ? 'S1' : 'C', focus: 'canvas', target, camera: 'refine' }
      }
      if (!script) {
        // 离线退路（数据路）：用户亲手在右边加文字说明；指示只指「点这里」，不替用户点
        const n = s.notePhase
        const target: StageTarget = n === 'tool' ? 'tool-text' : n === 'place' ? 'figure' : n === 'type' ? 'text-field' : null
        return { moment: 'C', focus: 'canvas', target, camera: 'refine' }
      }
      const target: StageTarget = s.label == null ? null : s.label === 0 ? 'legend-0' : 'legend-1'
      return { moment: s.selecting ? 'S2' : s.label == null ? 'S1' : 'S3', focus: 'canvas', target: s.selecting ? null : target, camera: 'refine' }
    }
    case 'assistant':
      // 右边自己播「你说一句，它来改」的示例
      return { moment: 'F', focus: 'canvas', target: null, camera: 'refine' }
    case 'export':
      // 第一拍：镜头平移到顶栏右上角那颗真「导出」按钮；然后真的点它，对话框按自己的动效打开、镜头跟过去
      if (s.exportAt === 'button') return { moment: 'G', focus: 'none', target: 'export-button', camera: 'topbar' }
      return s.exported ? { moment: 'J', focus: 'dialog', target: null, camera: 'export' } : { moment: 'I', focus: 'dialog', target: 'export-run', camera: 'export' }
    case 'finish':
      // 导出完成那一拍已经切到「版面预览」：收尾不再换页签、不再动镜头，只换左边的话
      return { moment: 'J', focus: 'dialog', target: null, camera: 'export' }
  }
}
