import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ChartLine,
  ChevronDown,
  ChevronUp,
  CircleAlert,
  CircleCheck,
  CircleQuestionMark,
  Check,
  Copy,
  Download,
  Ellipsis,
  FileCodeCorner,
  ImageOff,
  KeyRound,
  Minus,
  RotateCcw,
  Sparkles,
  Unplug,
  X,
} from '@/components/ui/icons'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { Spinner } from '@/components/ui/Spinner'
import { WorkdirChooseButton } from '@/components/WorkdirRow'
import { displayTraceback, userScriptFrame } from '@/lib/tracebackText'
import { InputDeclarationControls, type InputDeclarationDraftCheckpoint } from '@/components/InputDeclarationControls'
import {
  backendCodeMsg,
  backendErrorText,
  copyInputData,
  fetchDependencyOffer,
  isNativeTerminal,
  ignoreImportFolder,
  openFullDiskAccessSettings,
  repairImportFolder,
  type MissingInputOffer,
  type GuiDialogPayload,
  type LibraryModulePayload,
  type PreparationAttempt,
  type PreparationReport,
  type ProjectScan,
  type WorkdirConfirmation,
  type WorkdirMode,
} from '@/lib/api'
import { currentLocale, formatMessage, i18n, t as translate } from '@/i18n'
import { listJoin } from '@/i18n/format'
import { envNotUsedSentence, visibleNotUsed } from '@/lib/envRejectionText'
import { markAutoShown, wasAutoShown } from '@/lib/guideCardSeen'
import { preparationPanelEnabled } from '@/lib/preparationFlag'
import { originFactsOf, originViewOfCard } from '@/lib/importOrigin'
import { useOriginNames } from '@/hooks/useOriginNames'
import type { RemedyEnv } from '@/lib/fixRemedy'
import { buildFixPrompt } from '@/lib/fixPrompt'
import { fixCopyKey, useFixPromptStore } from '@/store/fixPromptStore'
import { copyOverrideKey, dialogKinds, finishedWithFigures, nativeFallbackNote, prepRowKey, prepView, runAttempts, targetName, withAiUnavailable, type PrepPrimary, type PrepTone, type PrepView, type ScriptErrorCard } from '@/lib/preparationText'
import { dependenciesLine, issueLine, roleLabel, scanCard, scanLine, type ScanCardKind } from '@/lib/projectScanText'
import { missingRequirements, readTokens, type ScriptArgsSchema } from '@/lib/scriptArgsForm'
import { cn } from '@/lib/utils'
import { useCanvasToolbarVisible } from '@/components/CanvasToolbar'
import { refreshProjectNow } from '@/store/liveSync'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { isDesktop, pickAnyFile } from '@/lib/desktop'
import { aiRevert, type ConvertOutputFile, convertOriginalUrl, convertPreviewUrl, effectiveAgent, hasUsableAi, setConvertUnsandboxedWindows } from '@/lib/api'
import { parseRenames } from '@/lib/overrideIdentity'
import { PRODUCT_NAME } from '@/lib/brand'
import { useDepRepairStore } from '@/store/depRepairStore'
import { useEnvStore } from '@/store/envStore'
import { useInputCopyStore } from '@/store/inputCopyStore'
import { useExitNoticeStore } from '@/store/exitNoticeStore'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useProjectScanStore } from '@/store/projectScanStore'
import { usePrepSurface } from '@/hooks/usePrepSurface'
import { useWelcomeState } from '@/hooks/useWelcome'
import {
  argsSchemaOf,
  draftDiffers,
  reusedArgCount,
  scriptTarget,
  useProjectPreparationStore,
  type EditRender,
  type PrepEntry,
} from '@/store/projectPreparationStore'
import { exactPanelRender, renderKeyOf, useRenderStore } from '@/store/renderStore'
import { enterEdit, noteAddedPanelFor, type EnterEditHost } from '@/store/prepEnterEdit'
import { findFigurePanel } from '@/store/documentStore'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { useAiFixStore } from '@/store/aiFixStore'
import { useAiStore } from '@/store/aiStore'
import { rebindRenamedIdentities } from '@/store/aiRenameRebind'
import { useConvertStore } from '@/store/convertStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useForeignScriptStore } from '@/store/foreignScriptStore'
import { useScriptArgvStore } from '@/store/scriptArgvStore'
import { useScriptInputStore } from '@/store/scriptInputStore'
import { useScriptRunStore } from '@/store/scriptRunStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useUiStore } from '@/store/uiStore'
import { runEntryScript } from '@/store/libraryEntryRun'
import { aiFixFlow } from './AiFixFlow'
import { dependencyDecision } from './DependencyDecision'
import { ProbeResultsDialog } from './left/ScriptLibrary'
import { OriginReasonCounts } from './OriginDetails'
import { ScriptArgsForm } from './ScriptArgsForm'
import { ArgvTokens, PasteCommand } from './ScriptArgvEditor'
import { isSecret, suggestionText, useScriptInputAnswer, type ScriptInputAnswer } from './ScriptInputForm'
import { TaskDiagnostic } from './TaskDiagnostic'
import { SendReportButton } from './SendReportButton'
import { FailureMenu, errorTextOf } from './PreparationFailureMenu'
import { CopyButton } from './settings/CopyButton'
import { Button, IconButton } from './ui/Button'
import { Details, Summary } from './ui/Details'
import { NativeGgplotDialog } from './left/NativeGgplotDialog'
import { TextArea, TextInput } from './ui/Input'
import { Menu, MenuItem } from './ui/Menu'
import { ProgressBar } from './ui/ProgressBar'
import { TaskChecklist } from './ui/TaskChecklist'
import { Radio } from './ui/Radio'

const pt = (key: string, values?: Record<string, unknown>) =>
  translate(`prep.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 展示面的名字（`scriptInputStore.claimPresentation`）：卡片展开且正展示那一问时，原对话框让开 */
const SURFACE = 'prep-card'

/** 把这个条目的会话持有者递给 `prepEnterEdit`（项目代际 + 记入编辑记录） */
const editHost = (entryKey: string): EnterEditHost => ({
  epoch: () => useProjectPreparationStore.getState().epoch,
  note: (assetId, render) => useProjectPreparationStore.getState().noteEditing(entryKey, assetId, render),
})

/**
 * 加进画布的图首次编辑渲染好了没有（这是前端自己观察到的事实，不是后端判据）：只认入口动作记下的那个面板、
 * 那把渲染键上的**非 stale 精确 manifest**（`exactPanelRender`）。按文件 id 扫会把 `markStale()` 留下的旧渲染、
 * 或同一文件别的 override 变体当成这一次。
 */
function useEditReady(renders: Record<string, EditRender>): boolean {
  return useRenderStore((s) =>
    Object.entries(renders).some(([assetId, r]) => {
      const found = findFigurePanel(assetId, r.panelId)
      return !!found && renderKeyOf(found.panel) === r.renderKey && exactPanelRender(s, found.panel) !== null
    }),
  )
}

/**
 * 准备引导卡（T13b，取代 T02 的顶部检查条与 T09 的准备面板；设计稿 v2）：画布工作面板右下的**一张**浮动卡，
 * 不占布局（页面不下移）。所有「准备并打开」的入口——导入即扫描发现了绘图脚本、素材库脚本行 ▶、接入中心逐行
 * 「试运行并连接」——都落在这张卡上。
 *
 * ```text
 * 准备 ▬▭▭                                  —  ×
 * 找到绘图脚本 spectrum.py
 * 详情 ▾                       稍后  [打开并运行]
 * ```
 *
 * * **一句话 + 一个黑色主按钮**（用户硬性要求「卡片一句话读懂」）：标题与主按钮只在 `lib/preparationText.ts`（会话）/
 *   `lib/projectScanText.ts`（扫描）；路径、用的是哪一套、运行目录、参数、错误原文、诊断都在「详情」里。
 * * **三种呈现**（`uiStore.guideCard`）：展开 / 角标 / 收起。「稍后」「—」「放到后台」缩成角标；角标或卡上的 × 才收起。
 *   缩成角标时只有脚本发问才自动展开（跑完、出错只改角标）；收起时等作答的 input 由原对话框接着问。
 * * **每个项目只自动弹一次**（`lib/guideCardSeen.ts`，本机按项目记）：扫描发现待准备的绘图脚本时弹；扫描中、没看全只出角标。
 *   **弹出时不建会话**——建会话就是检查（会起候选解释器），扫描阶段零执行；用户点「打开并运行」才建（检查完接着认领后端的 run_when_ready）。
 * * **按钮就是真实动作**：会话的动作来自报告（运行 / 安装 / 重新检查 / 停止），运行目录在卡里直接选（推荐项预选，确认后只
 *   重新检查、不运行），进入编辑用这次捕获的图；卡片不复制任何一个动作的实现。
 * * **进入编辑之后卡片自动收起**，工作区自己的「渲染完成」说结果。
 * * 本地开关关掉（`lib/preparationFlag`）时，「打开并运行」回到旧的同步试运行（`scriptRunStore.run`），其余照旧。
 */
export function PreparationCard() {
  useTranslation('workspace')
  const mode = useUiStore((s) => s.guideCard)
  const focus = useProjectPreparationStore((s) => s.focus)
  const entry = useProjectPreparationStore((s) => (s.focus ? s.entries[s.focus] : undefined))
  const scan = useProjectScanStore((s) => s.scan)
  const slow = useProjectScanStore((s) => s.slow)
  const forced = useProjectScanStore((s) => s.forced)
  const { hidden } = usePrepSurface()
  // 「确认包名」框开着时，底下的准备卡先藏起来（保留状态，框关了就回来），不露半截
  const originOpen = useEnvStore((st) => st.originConfirmation !== null)
  const { visible: welcomeVisible, decided: welcomeDecided } = useWelcomeState()
  const lost = useProjectScanStore((s) => s.pollLost)
  const foreign = useForeignScriptStore((s) => s.offer !== null)
  const toolbarUp = useCanvasToolbarVisible()
  // 草稿变了要重新渲染（参数改了 → 「继续」）
  const drafts = useScriptArgvStore((s) => s.drafts)
  const editReady = useEditReady(entry?.editRenders ?? {})
  // 壳确认引擎退出了：断线那一句不再说「正在重连」（没人在重连），见 PrepContext.engineExited
  const engineExited = useExitNoticeStore((s) => s.engineExit !== null)
  const copyOverrides = useInputCopyStore((s) => s.overrides)
  const canSendReport = useDiagSendStore((s) => s.capability !== null)
  const aiConnected = useAiStore((s) => hasUsableAi(s.caps))
  const fixCopied = useFixPromptStore((s) => { const k = fixCopyKey(entry?.report); return k !== null && !!s.copied[k] })
  const scanned = !entry && !hidden ? scanCard(scan, { slow, forced, lost }) : null

  let view: PrepView | null = null
  if (entry && !hidden) {
    const script = 'id' in entry.target ? null : entry.target.script
    const schema = argsSchemaOf(entry.report)
    const tokens = script ? (drafts[script]?.tokens ?? []) : []
    // 单一入口：表单关着时 missingRequirements 自己只认读得准的必填项，并照旧拦必选子命令
    const missingArgs = !schema
      ? null
      : tokens.length === 0 && reusedArgCount(entry) > 0
        ? 0
        : missingRequirements(schema, readTokens(schema, tokens), tokens).count
    view = prepView(entry, {
      argsChanged: draftDiffers(entry.target),
      editReady,
      missingArgs,
      engineExited,
      copyOverrides,
      canSendReport,
      fixCopied,
      aiConnected,
    })
  }

  // 每个项目自动弹一次：只看扫描（不建会话）；扫描中 / 没看全只出角标；什么都没有就收起
  const scanKind = scanned?.kind ?? null
  useEffect(() => {
    if (hidden || focus || !scan) return
    // 空画布中央的欢迎状态已经在说「此文件夹包含 N 张图」：那一屏就是首次打开的入口，右下角这张卡不再叠上去。
    // 判不出（素材清单还没回来 / 上次排版还在恢复）就先等，别替恢复出来的画布吞掉这一次自动弹出
    if (!welcomeDecided) return
    const ui = useUiStore.getState()
    if (!scanKind) {
      if (ui.guideCard !== 'closed' && !forced) ui.setGuideCard('closed')
      return
    }
    if (wasAutoShown(scan.project_id)) return
    if (scanKind === 'discover' || scanKind === 'choose') {
      // 欢迎状态可见时不弹，但照记「已弹过」，之后也不再自动弹；扫描结果仍可从命令面板的「显示项目检查结果」进入
      if (!welcomeVisible) ui.setGuideCard('card')
      markAutoShown(scan.project_id)
    } else if ((scanKind === 'scanning' || scanKind === 'stuck') && ui.guideCard === 'closed') {
      ui.setGuideCard('pill')
    }
  }, [hidden, focus, scan, scanKind, forced, welcomeDecided, welcomeVisible])

  // 角标状态下脚本发问：卡片自动展开（收起时不动——原对话框接着问）
  const asking = view?.input === true
  useEffect(() => {
    if (asking && useUiStore.getState().guideCard === 'pill') useUiStore.getState().setGuideCard('card')
  }, [asking])

  // R / MATLAB 入口卡出现时让开别的引导卡：一次只有一张一句话卡片
  if (foreign || hidden || mode === 'closed' || (!view && !scanned)) return null
  return (
    <div
      data-guide-anchor
      className={cn(
        'pointer-events-none absolute right-3 z-drawer flex max-h-[calc(100%-1.5rem)] w-[400px] max-w-[calc(100%-1.5rem)] flex-col items-end',
        toolbarUp ? 'bottom-16' : 'bottom-3',
        originOpen && 'invisible',
      )}
    >
      {entry && view ? (
        mode === 'pill' ? (
          <SessionPill entry={entry} view={view} />
        ) : (
          // 以条目为 key：切换聚焦条目时整张卡体卸载重建，条目局部状态（本地失败、结果对话框、运行目录选择…）不带到另一个脚本
          <SessionCard key={entry.key} entry={entry} view={view} />
        )
      ) : scan && scanned ? (
        mode === 'pill' ? (
          <ScanPill scan={scan} card={scanned} />
        ) : (
          <ScanCard key={scan.scan_id} scan={scan} card={scanned} />
        )
      ) : null}
    </div>
  )
}

/* ------------------------------------------------------------------ 外壳 */

const STEPS = ['prepare', 'run', 'edit'] as const

const TONE_ICON: Record<Exclude<PrepTone, null>, ReactNode> = {
  // 状态图标：颜色 + 实心孪生双重提示（空心环 + 细线记号四种长得太像）；busy 是全产品唯一的 Spinner
  busy: <Spinner size={ICON_SIZE.md} className="text-accent" />,
  ok: <CircleCheck playIn size={ICON_SIZE.md} className="shrink-0 text-ok" />,
  bad: <CircleAlert playIn size={ICON_SIZE.md} className="shrink-0 text-danger" />,
  mute: <CircleQuestionMark filled size={ICON_SIZE.md} className="shrink-0 text-ink-3" />,
}

function toneIcon(tone: PrepTone, state: string): ReactNode {
  // 缺少组件：标题左边一个「下载」记号（UX 4 设计稿）；这张卡本身没有语气色
  if (state === 'deps') return <Download size={ICON_SIZE.md} className="shrink-0 text-ink-3" />
  if (!tone) return null
  // 图片扩展名与内容不符：一句话说清就够，不加警告图标（维护者 11-16）
  if (state === 'image_format') return null
  // 几个状态有自己更具体的记号（设计稿 v2）
  if (state === 'no_figure' || state === 'no_figure_raster' || state === 'no_figure_copied') return <ImageOff size={ICON_SIZE.md} className="shrink-0 text-ink-3" />
  if (state === 'offline') return <Unplug playIn size={ICON_SIZE.md} className="shrink-0 text-ink-3" />
  if (state === 'restarted') return <RotateCcw size={ICON_SIZE.md} className="shrink-0 text-ink-3" />
  if (state === 'input_secret') return <KeyRound size={ICON_SIZE.md} className="shrink-0 text-ink-3" />
  return TONE_ICON[tone]
}

interface ShellProps {
  label: string
  step: 0 | 1 | 2
  icon?: ReactNode
  title: string
  attrs: Record<string, string>
  /** 标题下面这一步要做的事（运行目录 / 参数 / 回答框…），不是收起的详情 */
  slot?: ReactNode
  details?: ReactNode
  /** 「详情」那颗换个名字（回答问题时是「全部输出」） */
  detailsLabel?: string
  more?: ReactNode
  ghost?: ReactNode
  primary?: ReactNode
  /** 按钮下面的一行灰字 */
  note?: ReactNode
  /** 标题与这一步下面那颗显眼的次按钮「✦ 使用你的 AI 来修复」（失败卡；不是横条，不占整行以外的位置） */
  aiFix?: ReactNode
  /** 覆盖「×」的去向（默认收起整张引导卡）；R / MATLAB 入口卡的 × 是“不提议了”，并且没有“缩成角标” */
  onClose?: () => void
}

/** 卡片外壳：步骤 · 工具（— ⋯ ×）/ 图标 + 标题 / 这一步 / 详情 / 详情 · 稍后 · 主按钮 */
function Shell({ label, step, icon, title, attrs, slot, details, detailsLabel, more, ghost, primary, note, aiFix, onClose }: ShellProps) {
  const [open, setOpen] = useState(false)
  const ui = useUiStore.getState()
  return (
    <section
      {...attrs}
      data-prep-card
      aria-label={label}
      className="pointer-events-auto flex min-h-0 w-full animate-pop-in flex-col gap-3 rounded-panel bg-surface px-5 pb-4 pt-3.5 text-base text-ink shadow-dialog"
    >
      <div className="flex h-6 shrink-0 items-center gap-2">
        {/* 只写当前阶段 + 三小段进度（2026-10-28 精致感审计第二批 #1，方案 B）：此前「准备 • 运行 • 编辑」的 3px 点与待办步骤同为
            ink-faint（对白 2.5:1），读起来像项目符号。三段：已过 ink-3、当前 ink、待办 border；步骤名与第几步由 sr-only 文字 + aria-current 传达 */}
        <div className="flex h-6 min-w-0 items-center gap-2 text-sm" data-prep-steps data-prep-step={STEPS[step]}>
          <span aria-hidden className="font-medium leading-none text-ink" data-prep-stage>
            {pt(`card.step.${STEPS[step]}`)}
          </span>
          <ol className="flex items-center gap-[3px]" aria-label={pt('card.stepOf', { n: step + 1, total: STEPS.length, name: pt(`card.step.${STEPS[step]}`) })}>
            {STEPS.map((s, i) => (
              <li
                key={s}
                aria-current={i === step ? 'step' : undefined}
                data-prep-seg={i === step ? 'current' : i < step ? 'done' : 'todo'}
                className={cn('h-[3px] w-3.5 rounded-xs', i === step ? 'bg-ink' : i < step ? 'bg-ink-3' : 'bg-border')}
              >
                <span className="sr-only">{pt(`card.step.${s}`)}</span>
              </li>
            ))}
          </ol>
        </div>
        <div className="-mr-2 ml-auto flex items-center">
          {!onClose && (
            <IconButton
              iconSize="sm"
              label={pt('card.minimize')}
              data-prep-minimize
              className="text-ink-3"
              onClick={() => ui.setGuideCard('pill')}
            >
              <Minus size={ICON_SIZE.sm} />
            </IconButton>
          )}
          {more}
          <IconButton
            iconSize="sm"
            label={pt('card.close')}
            data-prep-close
            className="text-ink-3"
            onClick={() => (onClose ? onClose() : ui.setGuideCard('closed'))}
          >
            <X size={ICON_SIZE.sm} />
          </IconButton>
        </div>
      </div>
      <div className="flex min-h-0 flex-col gap-3 overflow-y-auto" data-prep-body>
        <div className="flex items-start gap-2.5">
          {icon && <IconSlot className="h-5">{icon}</IconSlot>}
          <p className="type-title min-w-0 flex-1 break-words font-medium text-ink" data-prep-line aria-live="polite">
            {title}
          </p>
        </div>
        {slot}
        {aiFix}
        {details && open && (
          <div
            data-prep-details
            className="flex flex-col gap-1.5 border-t border-border pt-2.5 text-sm text-ink-2"
          >
            {details}
          </div>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {details && (
          <button
            type="button"
            data-prep-details-toggle
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
            className="flex shrink-0 items-center gap-0.5 whitespace-nowrap rounded-sm text-base text-ink-3 outline-none hover:text-ink-2 focus-visible:focus-ring"
          >
            {detailsLabel ?? pt('card.details')}
            {open ? <ChevronUp size={ICON_SIZE.sm} /> : <ChevronDown size={ICON_SIZE.sm} />}
          </button>
        )}
        <span className="flex-1" />
        {ghost}
        {primary}
      </div>
      {note}
    </section>
  )
}

/** 角标：一行，点开回到卡片；× 才彻底收起 */
function Pill({
  icon,
  children,
  action,
  attrs,
  label,
}: {
  icon: ReactNode
  children: ReactNode
  action?: ReactNode
  attrs: Record<string, string>
  label: string
}) {
  const ui = useUiStore.getState()
  return (
    <div
      {...attrs}
      data-prep-pill
      data-capsule
      className="pointer-events-auto flex h-9 max-w-full animate-pop-in items-center gap-2 rounded-full bg-surface pl-1.5 pr-1.5 text-base text-ink shadow-dialog"
    >
      <button
        type="button"
        data-prep-pill-open
        aria-label={label}
        onClick={() => ui.setGuideCard('card')}
        className="flex min-w-0 items-center gap-2 rounded-full py-1 pl-2 pr-1 outline-none hover:text-ink-2 focus-visible:focus-ring"
      >
        {icon}
        <span className="min-w-0 truncate">{children}</span>
      </button>
      {action}
      <IconButton
        iconSize="sm"
        label={pt('card.close')}
        data-prep-pill-close
        className="rounded-full text-ink-3"
        onClick={() => ui.setGuideCard('closed')}
      >
        <X size={ICON_SIZE.sm} />
      </IconButton>
    </div>
  )
}

/** 不定态进度：唯一实现是 `ui/ProgressBar`（pct=null）；没有真数字就不画百分比 */
const Progress = () => <ProgressBar pct={null} label={pt('progress')} data-prep-progress />

const Later = ({ onClick }: { onClick?: () => void }) => (
  <Button
    variant="ghost"
    size="md"
    data-prep-later
    className="text-ink-2"
    onClick={onClick ?? (() => useUiStore.getState().setGuideCard('pill'))}
  >
    {pt('btn.later')}
  </Button>
)

/** 详情里的一行：左边是名字，右边是值 */
const Row = ({ k, v, attr }: { k: string; v: ReactNode; attr?: string }) => (
  <div className="flex items-baseline justify-between gap-3" data-prep-row={attr}>
    <span className="shrink-0 text-ink-3">{k}</span>
    <span className="min-w-0 truncate text-right text-ink-2">{v}</span>
  </div>
)

/* ------------------------------------------------------------------ 扫描（还没有会话） */

/** 选中的那一行滚进它所在的列表（只动列表自己的滚动，不拖页面）；推荐项在第十行也一打开就看得见 */
function scrollPickedIntoView(el: HTMLElement | null): void {
  el?.scrollIntoView?.({ block: 'nearest' })
}

function ScanCard({ scan, card }: { scan: ProjectScan; card: { kind: ScanCardKind; key: string; values: Record<string, unknown> } }) {
  useTranslation('workspace')
  const plots = (scan.targets ?? []).filter((x) => x.role !== 'auxiliary')
  const [picked, setPick] = useState<string | null>(null)
  // 重新检查之后目标清单可能变了：用户点过的那个仍在清单里才算数，否则回到推荐 / 第一个（不拿旧文件名去开始准备）
  const pick =
    picked !== null && plots.some((x) => x.script === picked)
      ? picked
      : (scan.default_target ?? plots[0]?.script ?? null)
  const store = useProjectScanStore.getState()
  const title = scanLine(card)
  const attrs = { 'data-prep-state': card.kind, 'data-scan-state': scan.state, 'data-scan-phase': scan.phase }
  const start = (script: string) => {
    if (!preparationPanelEnabled()) {
      // 本地开关关闭：回到旧的同步试运行（素材库那台状态机），卡片让开
      useUiStore.getState().setGuideCard('closed')
      void useScriptRunStore.getState().run(script)
      return
    }
    // 「开始准备」就是明确的「打开并运行」：检查完、后端报告里有 run_when_ready 就接着认领（授权合同由 act 回显）
    void useProjectPreparationStore.getState().open(scriptTarget(script, { reuse: true }), { run: true })
  }
  const deps = dependenciesLine(scan)
  const details = (
    <>
      {/* 标题说几个就列几个：全部渲染，多了在这块区域里滚动（不再只截前 6 个） */}
      <div data-scan-targets data-scan-details-list className="flex max-h-36 flex-col gap-1.5 overflow-y-auto">
        {plots.map((x) => (
          <Row key={x.script} k={roleLabel(x.role)} v={<MiddleEllipsis text={x.script} kind="path" className="font-mono" />} attr={`target:${x.script}`} />
        ))}
      </div>
      {deps && <p data-scan-deps>{deps}</p>}
      {scan.issues.map((i) => (
        <p key={`${i.code}:${i.path ?? ''}`} data-scan-issue={i.code}>
          {issueLine(i)}
        </p>
      ))}
      <div className="flex gap-3.5 text-ink-3">
        <button
          type="button"
          data-scan-rescan
          className="rounded-xs outline-none hover:text-ink-2 focus-visible:focus-ring"
          onClick={() => void store.start({ force: true, reason: 'manual' })}
        >
          {pt('btn.recheck')}
        </button>
        <button
          type="button"
          data-scan-open-assets
          className="rounded-xs outline-none hover:text-ink-2 focus-visible:focus-ring"
          onClick={() => useUiStore.getState().setLeftTab('assets')}
        >
          {pt('btn.openAssets')}
        </button>
      </div>
    </>
  )
  if (card.kind === 'discover' || card.kind === 'choose') {
    const target = card.kind === 'discover' ? (scan.default_target ?? null) : pick
    return (
      <Shell
        label={pt('aria', { script: target ?? '' })}
        step={0}
        title={title}
        attrs={attrs}
        slot={
          card.kind === 'choose' ? (
            <fieldset className="flex max-h-60 flex-col gap-1.5 overflow-y-auto" data-scan-choose>
              <legend className="sr-only">{title}</legend>
              {plots.map((x) => (
                <label
                  key={x.script}
                  data-scan-target={x.script}
                  ref={pick === x.script ? scrollPickedIntoView : undefined}
                  className={cn(
                    'flex items-center gap-2.5 rounded-md px-3 py-2',
                    pick === x.script ? 'bg-selected' : 'hover:bg-surface-hover',
                  )}
                >
                  <Radio name="scan-target" checked={pick === x.script} onChange={() => setPick(x.script)} />
                  <MiddleEllipsis text={x.script} kind="path" className="flex-1 font-mono text-sm" />
                </label>
              ))}
            </fieldset>
          ) : undefined
        }
        details={details}
        ghost={<Later />}
        primary={
          <Button
            variant="primary"
            size="md"
            data-prep-primary="start"
            disabled={!target}
            onClick={() => {
              if (target) start(target)
            }}
          >
            {pt('btn.openRun')}
          </Button>
        }
      />
    )
  }
  return (
    <Shell
      label={title}
      step={0}
      icon={card.kind === 'scanning' ? TONE_ICON.busy : card.kind === 'stuck' ? TONE_ICON.mute : undefined}
      title={title}
      attrs={attrs}
      slot={card.kind === 'scanning' ? <Progress /> : undefined}
      details={card.kind === 'scanning' ? undefined : details}
      ghost={
        card.kind === 'scanning' ? (
          <Button variant="ghost" size="md" data-scan-cancel className="text-ink-2" onClick={() => void store.cancel()}>
            {pt('btn.cancelScan')}
          </Button>
        ) : undefined
      }
      primary={
        card.kind === 'stuck' ? (
          <Button
            variant="primary"
            size="md"
            data-prep-primary="rescan"
            onClick={() => void store.start({ force: true, reason: 'manual' })}
          >
            {pt('btn.recheck')}
          </Button>
        ) : undefined
      }
    />
  )
}

function ScanPill({ scan, card }: { scan: ProjectScan; card: { kind: ScanCardKind; key: string; values: Record<string, unknown> } }) {
  useTranslation('workspace')
  const attrs = { 'data-prep-state': card.kind, 'data-scan-state': scan.state }
  const label = scanLine(card)
  if (card.kind === 'discover' || card.kind === 'choose') {
    return (
      <Pill attrs={attrs} label={label} icon={<FileCodeCorner size={ICON_SIZE.sm} className="shrink-0 text-ink-3" />}>
        {card.kind === 'discover' ? (
          <>
            <b className="font-medium">{scan.default_target}</b> {pt('pill.pending')}
          </>
        ) : (
          pt('pill.pendingMany', { count: card.values.count })
        )}
      </Pill>
    )
  }
  return (
    <Pill
      attrs={attrs}
      label={label}
      icon={card.kind === 'scanning' ? <Spinner size={ICON_SIZE.sm} className="text-accent" /> : <CircleQuestionMark size={ICON_SIZE.sm} className="shrink-0 text-ink-3" />}
    >
      {label}
    </Pill>
  )
}

/* ------------------------------------------------------------------ 会话 */

/**
 * 这些卡上参数以折叠摆着（「其他 N 个参数」「原样参数 / 粘贴命令」）：可以运行之前改参数、出错 / 没出图 / 画好之后换参数再跑。
 * 改了就是参数卡（「继续」= 按新参数重新检查）——参数块按同一个 key 留在原位，输入框不重建、焦点不丢
 */
const ARGS_FOLDED = new Set([
  'ready',
  'origin_confirm',
  'origin_unknown',
  'gui_dialog',
  'restarted',
  'rejected',
  'failed',
  'no_figure',
  'no_figure_raster',
  'no_figure_copied',
  'library_module',
  'library_module_none',
  'completed',
  'completed_unlinked',
  'completed_partial',
  'cancelled',
])

/**
 * 「停止运行」：用户不感知运行层。这次运行此刻有桌面拥有的进程（`launch_id` = 报告里当前尝试的计划号、会话没结束）就结束它——
 * 后端同一个端点会连准备计划一起取消；否则（safe 阶段 / 还没起进程）认领准备会话的 `cancel` 动作。
 */
function useStopRun(entry: PrepEntry): () => void {
  const sessions = useNativeSessionStore((s) => s.sessions)
  return () => {
    const plan = entry.report?.provider.attempt_id
    const owned = plan
      ? Object.values(sessions).find((s) => s.owner === 'desktop' && s.launch_id === plan && !isNativeTerminal(s.state))
      : undefined
    if (owned) void useProjectPreparationStore.getState().stopOwned(entry.key, owned.session_id)
    else void useProjectPreparationStore.getState().act(entry.key, 'cancel')
  }
}

/** 脚本文件名（不是路径）：卡片标题不带扩展名（与素材卡一致），「复制修复说明」里带 */
const scriptBaseName = (entry: PrepEntry, keepExtension: boolean): string => {
  const base = targetName(entry).split(/[\\/]/).pop() ?? ''
  return keepExtension ? base : base.replace(/\.[^.]+$/, '')
}

const primaryId = (p: PrepPrimary): string => (p.kind === 'action' ? p.action : p.kind)

function primaryLabel(p: PrepPrimary, workdir: WorkdirMode | null): string {
  switch (p.kind) {
    case 'action':
      return pt(`btn.${p.label}`)
    case 'adopt':
      return pt('btn.useIt')
    case 'workdir':
      return workdir ? pt(`btn.workdir.${workdir}`) : pt('btn.workdir.none')
    case 'missing_input':
      return pt('btn.pointAtData')
    case 'copy_run':
      return pt('btn.copyRun')
    case 'grant_copy':
      return pt('btn.grantCopy')
    case 'open_privacy':
      return pt('btn.openPrivacy')
    case 'rewrite_path':
      return pt('btn.rewritePath')
    case 'other_data':
      return pt('btn.otherData')
    case 'enter_edit':
      return p.count > 1 ? pt('btn.viewFigures', { count: p.count }) : pt('btn.enterEdit')
    case 'reopen':
      return pt(p.label === 'continue' ? 'btn.continue' : 'btn.retry')
    case 'confirm_origins':
      return pt('btn.confirmOrigins')
    case 'open_environment':
      return pt('btn.openSettings')
    case 'pick_environment':
      return pt('btn.pickPython')
    case 'open_registry':
      return pt('btn.openRegistry')
    case 'open_assets':
      return pt('btn.openAssets')
    case 'run_entry':
      return pt(p.entry.in_project ? 'btn.runEntry' : 'btn.openRunEntry')
    case 'background':
      return pt('btn.background')
    case 'dismiss':
      return pt('btn.dismiss')
    case 'convert':
      return pt('convert.btn.start')
    case 'ai_fix':
      return p.label === 'handOff' ? pt('scriptError.handOff') : p.label === 'connect' ? pt('scriptError.connectAi') : pt('btn.aiFix')
    case 'copy_fix':
      return pt('scriptError.copyFix')
    case 'feedback':
      return p.label === 'sendUs' ? pt('btn.sendUs') : pt('btn.send')
    case 'repair_folder':
      return pt('btn.repairFolder')
    case 'skip_folder':
      return pt('btn.skipFolder')
    case 'use_builtin_python':
      return pt('btn.useBuiltinPython', { product: PRODUCT_NAME })
    case 'switch_python':
      return pt('btn.switchPython', { name: p.env.name })
    case 'revert_ai_edit':
      return pt('btn.revertAiEdit')
  }
}

/**
 * 修复项目外文件夹的权限（Windows，ADR 0153 修订）并在成功后重跑一次——准备卡的主按钮与 AI 修复结果卡的按钮共用这一处。
 * 只把令牌交给后端（弹一次 UAC）；取消 / 没拿到管理员权限 / 没修好都回后端那一句话（调用方放在卡片上），不重试、不再弹。
 * 重跑沿用卡上「再试一次」同一个动作；挂起期间换了项目就什么都不做。
 */
async function repairFolderAndRerun(entry: PrepEntry, token: string): Promise<string | null> {
  return folderDecisionAndRerun(entry, () => repairImportFolder(token))
}

/** 「跳过这个文件夹」（ADR 0154）并重跑一次：只把令牌交给后端，之后与「修复权限」同一个重跑动作 */
async function skipFolderAndRerun(entry: PrepEntry, token: string): Promise<string | null> {
  return folderDecisionAndRerun(entry, () => ignoreImportFolder(token))
}

/**
 * 「改用自带的 Python」（`interpreter_cache_denied`，TVD-B6MR）并重跑一次：清掉还会选中失败解释器的那几层选择——
 * `global` 清全局（`setPython(null)`）；`project` 让项目改用默认链条（`setProjectPython(null)`，后端 `remember_default`）；
 * `both`（全局指定的同时也是项目记住的那条，只清全局下一档还是它）两层都清。清不掉回那一句话、不重跑。
 *
 * 重跑走「打开并运行」，但要**等环境变化触发的那次重新检查落定**：envStore 一变，订阅就让空闲会话 `recheck`（`pending`
 * 置上），此刻立刻 `open(run)` 会被「同目标有动作在飞」挡回、不认领（Codex #1595）。等它落定后 `open` 按新报告认领。
 */
async function switchToBuiltinPythonAndRerun(entry: PrepEntry, scope: 'global' | 'project' | 'both'): Promise<string | null> {
  const guard = captureProjectEpoch()
  const env = useEnvStore.getState()
  if (scope !== 'project') {
    const err = await env.setPython(null)
    if (!guard.still()) return null
    if (err) return err
  }
  if (scope !== 'global') {
    const err = await env.setProjectPython(null)
    if (!guard.still()) return null
    if (err) return err
  }
  await actionSettled(entry.key)
  if (!guard.still()) return null
  await useProjectPreparationStore.getState().open(entry.target, { run: true, placeIn: entry.placeIn })
  return null
}

/** 等这条目上在飞的动作（环境变化触发的 `recheck` 之类）落定；条目没了 / 超时也放行（`open` 自己会再检查一次） */
function actionSettled(key: string, timeoutMs = 30_000): Promise<void> {
  const busy = () => !!useProjectPreparationStore.getState().entries[key]?.pending
  if (!busy()) return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer)
      unsub()
      resolve()
    }
    const timer = setTimeout(done, timeoutMs)
    const unsub = useProjectPreparationStore.subscribe(() => {
      if (!busy()) done()
    })
  })
}

/**
 * 「改用 <环境名>」（Python 版本不合，后端挑的现成环境）并重跑一次：走既有的候选采用（`adoptCandidate`：后端现场再体检，
 * 环境代对不上 / 被全局解释器压着就拒绝，原文如实回到卡上、不重跑），采用成功再「打开并运行」——与上面清选择那条同一个重跑模式。
 * 只在用户点击时发生；用户之前显式挑的环境因此只会被用户自己的这一下换掉。
 */
async function switchToEnvAndRerun(entry: PrepEntry, env: RemedyEnv): Promise<string | null> {
  const guard = captureProjectEpoch()
  const err = await useEnvStore.getState().adoptCandidate({ id: env.id, generation: env.generation }, targetName(entry))
  if (!guard.still()) return null
  if (err) return err
  // 采用会改 envStore，触发空闲会话的 recheck；先等它落定再 open（Codex #1595，同上面清选择那条）
  await actionSettled(entry.key)
  if (!guard.still()) return null
  await useProjectPreparationStore.getState().open(entry.target, { run: true, placeIn: entry.placeIn })
  return null
}

/**
 * 「回滚 AI 的修改」（remedy `revert_ai_edit`，TVD-H1M5）并重跑一次：与助手历史里「回滚此次修改」同一个后端动作（`ai_bridge.revert`，
 * 带版本：脚本之后又变过就 `ai_revert_conflict`，一个字节不动，那句话落在卡上）。助手面板这会儿列着那次会话就经 `aiStore.revert`
 * （同步它的状态与改名映射）；没列着（换过项目再回来 / 面板没打开过）直接调同一个端点，改名映射照样经 `rebindRenamedIdentities`
 * 改回旧名字——与助手历史的直接回滚同一处理（ADR 0083 §五），否则画布编辑的身份停在 AI 起的新名字上、被渲染拒掉。
 *
 * 重跑**不**认领失败报告里的旧 `run`：那份计划冻结的是 AI 改过的脚本版本（`script_revision`），回滚之后认领会被
 * `preparation_plan_stale` 拒掉、什么都不跑。先认领 `recheck`（后端按回滚后的源码换新计划），再认领新修订的运行动作。
 */
async function revertAiEditAndRerun(entry: PrepEntry, session: string): Promise<string | null> {
  const guard = captureProjectEpoch()
  try {
    const ai = useAiStore.getState()
    if (ai.sessions.some((x) => x.id === session)) await ai.revert(session)
    else {
      const res = await aiRevert(session)
      if (guard.still()) rebindRenamedIdentities(parseRenames(res?.renamed), 'back')
    }
  } catch (e) {
    return guard.still() ? backendErrorText(e) : null
  }
  if (!guard.still()) return null
  const store = useProjectPreparationStore.getState()
  await store.act(entry.key, 'recheck')
  const fresh = useProjectPreparationStore.getState().entries[entry.key]?.report
  if (!guard.still() || !fresh) return null
  const can = (kind: 'run_when_ready' | 'run') => fresh.actions.some((a) => a.kind === kind)
  const rerun = can('run_when_ready') ? 'run_when_ready' : can('run') ? 'run' : null
  if (rerun) await store.act(entry.key, rerun)
  return null
}

async function folderDecisionAndRerun(entry: PrepEntry, decide: () => Promise<unknown>): Promise<string | null> {
  const guard = captureProjectEpoch()
  try {
    await decide()
  } catch (e) {
    return guard.still() ? backendErrorText(e) : null
  }
  if (!guard.still()) return null
  await rerunEntry(entry)
  return null
}

/** 重跑这张卡对应的脚本：报告里有「运行」类动作就认领它，没有就按目标重新打开并运行 */
async function rerunEntry(entry: PrepEntry): Promise<void> {
  const report = entry.report
  if (!report) return
  const store = useProjectPreparationStore.getState()
  const can = (kind: 'run_when_ready' | 'run') => report.actions.some((a) => a.kind === kind)
  const rerun = can('run_when_ready') ? 'run_when_ready' : can('run') ? 'run' : null
  if (rerun) await store.act(entry.key, rerun)
  else await store.open(entry.target, { run: true, placeIn: entry.placeIn })
}

/**
 * 「复制过去再运行」/「授权后复制」（ADR 0173）：后端按改指表现场推出源、复制、回终态。
 * 成功（含目标已经在）就重跑；被拒落到 c2 / c3 / c4（只换这张卡的档，报告不动）。绝不停在报错上：每种结果都有一张卡。
 */
async function copyDataAndRerun(entry: PrepEntry, payload: MissingInputOffer, elevate: boolean): Promise<string | null> {
  const guard = captureProjectEpoch()
  const requested = payload.requested
  const token = payload.copy?.token
  if (!requested || !token) return null
  let result: Awaited<ReturnType<typeof copyInputData>>
  try {
    result = await copyInputData(token, elevate)
  } catch (e) {
    return guard.still() ? backendErrorText(e) : null
  }
  if (!guard.still()) return null
  if (result.state === 'done' || result.state === 'exists') {
    await rerunEntry(entry)
    return null
  }
  useInputCopyStore.getState().set(copyOverrideKey(entry.report?.provider.attempt_id, requested), {
    state: result.state as 'denied' | 'macos_protected' | 'auth_failed',
    protected_kind: result.protected_kind,
  })
  return null
}

/** 「改脚本里的路径」：数据已经指认过，直接请后端出逐行预览（ADR 0110），不再弹选择器；预览失败就落回指认框并说原因 */
async function rewritePathDirect(entry: PrepEntry, payload: MissingInputOffer): Promise<string | null> {
  const env = useEnvStore.getState()
  env.requestMissingInput(payload, entry.pj)
  if (!payload.requested || !payload.copy?.source) return null
  const err = await useEnvStore.getState().previewRewrite(payload.requested, payload.copy.source, 'file')
  if (err) useEnvStore.setState({ rewriteError: err })
  return null
}

/** 悬停说明：解释放 title，不堆在卡面上 */
function primaryTitle(p: PrepPrimary): string | undefined {
  switch (p.kind) {
    case 'copy_run':
      return p.payload.copy ? pt('hint.copyRun', { source: p.payload.copy.source, target: p.payload.copy.target }) : undefined
    case 'grant_copy':
      return pt('hint.grantCopy')
    case 'open_privacy':
      return pt('hint.openPrivacy', { product: PRODUCT_NAME })
    default:
      return undefined
  }
}

/** 主按钮做的事（与 T09 面板同一组真实动作；卡片只换了呈现） */
function useRunPrimary(entry: PrepEntry, onMany: () => void) {
  return async (p: PrepPrimary, workdir: WorkdirMode | null): Promise<string | null> => {
    const store = useProjectPreparationStore.getState()
    const ui = useUiStore.getState()
    const report = entry.report
    switch (p.kind) {
      case 'action':
        await store.act(entry.key, p.action)
        return null
      case 'adopt': {
        // 成功：envStore 的环境变了 → 会话只读地重新检查（store 订阅），下一步仍由报告给出
        // 挂起期间可能切了项目：A 的采用失败文案不许落到 B 的卡片上
        const guard = captureProjectEpoch()
        const err = await useEnvStore.getState().adoptCandidate(p.candidate, targetName(entry))
        return guard.still() ? err : null
      }
      case 'workdir':
        // 卡里选的就是答案：同一次 PATCH（项目级、记住），答完会话只读地重新检查（store 订阅 envStore），**不运行**
        if (!workdir) return null
        return useEnvStore.getState().setWorkdirMode(workdir, { confirmed: true })
      case 'missing_input':
      case 'other_data':
        useEnvStore.getState().requestMissingInput(p.payload, entry.pj)
        return null
      case 'copy_run':
        return copyDataAndRerun(entry, p.payload, false)
      case 'grant_copy':
        return copyDataAndRerun(entry, p.payload, true)
      case 'rewrite_path':
        return rewritePathDirect(entry, p.payload)
      case 'open_privacy': {
        const res = await openFullDiskAccessSettings().catch(() => null)
        // 没能自己打开：把该去哪儿勾说出来（同一句悬停说明）
        return res?.opened ? null : pt('hint.openPrivacy', { product: PRODUCT_NAME })
      }
      case 'enter_edit': {
        const figures = report?.captured ?? []
        if (figures.length !== 1) {
          onMany() // 多张图：每一张都列出来、各自加进画布（绝不只取第一张）
          return null
        }
        // 进入编辑的实现只有一份（`store/prepEnterEdit`）：与「打开并运行」完成后的自动进入共用
        await enterEdit({ ...editHost(entry.key), placeIn: entry.placeIn ?? undefined }, figures[0])
        return null
      }
      case 'reopen':
        // 沿用上次成功参数的条目重新打开时仍沿用（目标构造点只有 scriptTarget，别在这里另拼）；草稿里有参数时用户给的赢
        await store.open(
          'id' in entry.target
            ? entry.target
            : scriptTarget(entry.target.script, { reuse: entry.target.reuse_last_success === true }),
          // 「继续」不是新的一次「打开并运行」：回到已跑完的同配置会话时复用结果，不重跑（registry-center-preparation e2e）
          { run: entry.wantsRun, rerun: false, placeIn: entry.placeIn },
        )
        return null
      case 'confirm_origins': {
        // 名字不在会话报告里（只有计数与原因码）：点的时候取一份联合计划载荷，框里读 `origins[]`。取回来时已换了项目就整个丢弃
        const guard = captureProjectEpoch()
        try {
          const { offer } = await fetchDependencyOffer(report?.target.script ?? targetName(entry))
          if (!guard.still()) return null
          if (!offer) return pt('origin.unavailable')
          useDepRepairStore.getState().openOrigin(offer)
          return null
        } catch (e) {
          if (!guard.still()) return null
          return e instanceof Error && e.message ? e.message : pt('origin.unavailable')
        }
      }
      case 'open_environment':
        ui.setEngineEnvOpen(true)
        return null
      case 'pick_environment':
        ui.openEngineEnvPicker()
        return null
      case 'open_registry':
        useProjectReadinessStore.getState().openCenter({ source: 'panel' })
        return null
      case 'open_assets':
        // 脚本自己写出的图片文件，素材库本来就列（不新造导入入口）；卡片收起让位给素材库
        // 素材库挂载时不重载 `/api/panels`、项目 watcher 又要等轮询+防抖：刚写出的图不主动刷新就要等几秒才出现，
        // 按钮看起来像坏了。走素材库工具栏刷新按钮用的同一条统一刷新（不 await：切标签不等它，失败也不挡路）
        // 统一刷新自己持有扫描到强制清单结束的忙碌态，旧清单的 finally 不能提前撤下它。
        void refreshProjectNow()
          .catch(() => {})
          .finally(() => {
            void useRuntimeAssetStore.getState().loadAssets()
          })
        ui.setLeftTab('assets')
        ui.setGuideCard('closed')
        return null
      case 'run_entry':
        return (await runEntryScript(p.entry)) ? null : pt('library.openFailed')
      case 'background':
        ui.setGuideCard('pill')
        return null
      case 'dismiss':
        ui.setGuideCard('closed')
        return null
      case 'convert':
        // 不 await：生成要几十秒，进度与结果由卡片读 convertStore；失败也落在 store 里
        void useConvertStore.getState().start(p.script, p.library, p.path, p.language)
        return null
      case 'ai_fix':
        // 没连 AI：去设置的 AI 页连，连好回来自动接着修；已连：开始修复（aiFixStore 管，ADR 0148）。不 await：修复是后台任务
        if (report) {
          void useAiFixStore.getState().request(entry.key, {
            session_id: report.session_id,
            script: report.target.script ?? '',
            attemptId: report.provider.attempt_id,
          })
        }
        return null
      case 'copy_fix': {
        // 修复说明只写进本机剪贴板（用户点了才写）；写不进（无权限 / 非安全上下文）就如实说，不装作成功
        const attempt = fixCopyKey(report)
        if (!report || !attempt) return null
        try {
          await navigator.clipboard.writeText(buildFixPrompt(report, scriptBaseName(entry, true), currentLocale()))
        } catch {
          return pt('scriptError.copyFailed')
        }
        useFixPromptStore.getState().markCopied(attempt)
        return null
      }
      case 'feedback':
        // 打开发送问题反馈对话框（本机备包，逐次确认；源码复选框默认不勾——ADR 0118）
        useDiagSendStore.getState().setOpen(true)
        return null
      case 'repair_folder':
        return repairFolderAndRerun(entry, p.token)
      case 'skip_folder':
        return skipFolderAndRerun(entry, p.token)
      case 'use_builtin_python':
        return switchToBuiltinPythonAndRerun(entry, p.scope)
      case 'switch_python':
        return switchToEnvAndRerun(entry, p.env)
      case 'revert_ai_edit':
        return revertAiEditAndRerun(entry, p.session)
    }
  }
}

/** 清单上「没写出」的那几行用户选了什么（本地状态；采用前先问也读它）。`specify` 带着选中的文件名（只登记，文件不动） */
type FileChoice = { kind: 'specify'; file: string } | { kind: 'skip' }
interface FileChoices {
  choices: Record<string, FileChoice>
  choose: (name: string, v: FileChoice) => void
  /** 点过「采用」而还有没处理的行：卡片那一句换成问句、主按钮换成「仍然采用」 */
  asked: boolean
  ask: () => void
}

/** 「指定」：桌面版走系统文件选择框；没有桌面壳的浏览器模式退回输入一个文件名。取消 = null */
async function chooseSpecifiedFile(name: string): Promise<string | null> {
  const picked = isDesktop() ? await pickAnyFile(name) : window.prompt(name)
  const base = picked?.replace(/\\/g, '/').split('/').pop()?.trim()
  return base ? base : null
}

/** 清单：来源脚本里能确定的写出逐个一行；状态词与缺的文件的两个小按钮都在这一行里，不新开块 */
function ConvertFiles({ files, ui }: { files: ConvertOutputFile[]; ui: FileChoices | undefined }) {
  return (
    <ul data-convert-files className="m-0 flex list-none flex-col divide-y divide-border overflow-hidden rounded-xs border border-border p-0 text-sm">
      {files.map((f) => {
        const choice = ui?.choices[f.name]
        return (
          <li key={f.name} data-convert-file={f.name} className="flex h-8 items-center gap-2 px-2.5">
            <MiddleEllipsis text={f.name} className="flex-1 text-ink" />
            {f.state !== 'missing' ? (
              <span
                data-convert-file-state={f.state}
                title={f.state === 'incomparable' ? pt(`convert.files.why.${f.reason ?? 'compare_failed'}`) : undefined}
                className={cn(
                  'shrink-0',
                  f.state === 'differs' ? 'font-medium text-ink' : 'text-ink-3',
                  f.state === 'incomparable' && 'cursor-help underline decoration-dotted underline-offset-2',
                )}
              >
                {pt(`convert.files.state.${f.state}`)}
              </span>
            ) : choice ? (
              <span data-convert-file-state={choice.kind} title={choice.kind === 'specify' ? choice.file : undefined} className="shrink-0 text-ink-3">
                {pt(`convert.files.chosen.${choice.kind}`)}
              </span>
            ) : (
              <span className="-mr-1.5 flex shrink-0 items-center gap-0.5">
                <span className="mr-1 text-ink-3">{pt('convert.files.state.missing')}</span>
                <Button
                  variant="ghost"
                  size="sm"
                  data-convert-file-specify
                  className="text-accent"
                  onClick={async () => {
                    const file = await chooseSpecifiedFile(f.name)
                    if (file) ui?.choose(f.name, { kind: 'specify', file })
                  }}
                >
                  {pt('convert.files.btn.specify')}
                </Button>
                <Button variant="ghost" size="sm" data-convert-file-skip className="text-ink-2" onClick={() => ui?.choose(f.name, { kind: 'skip' })}>
                  {pt('convert.files.btn.skip')}
                </Button>
              </span>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** 对照视图：左原图、右新版（SVG 预览）；版式数据（宽高比差）只当提示，不替用户判 */
function ConvertCompare({ entry, files }: { entry: NonNullable<ReturnType<typeof useConvertStore.getState>['entries'][string]>; files?: FileChoices }) {
  const st = entry.status
  const cmp = st?.comparison
  const orig = cmp?.original?.path
  const outputEvidence = cmp?.output_evidence
  const outputFiles = outputEvidence?.files?.length ? outputEvidence.files : null
  return (
    <div data-convert-compare className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-2">
        <figure className="m-0 flex min-w-0 flex-col gap-1">
          <div className="flex h-32 items-center justify-center overflow-hidden rounded-md bg-canvas p-2">
            {orig ? <img data-convert-original src={convertOriginalUrl(orig)} alt={pt('convert.original')} className="max-h-full max-w-full bg-paper object-contain shadow-page" /> : null}
          </div>
          <figcaption className="text-center text-sm text-ink-3">{pt('convert.original')}</figcaption>
        </figure>
        <figure className="m-0 flex min-w-0 flex-col gap-1">
          <div className="flex h-32 items-center justify-center overflow-hidden rounded-md bg-canvas p-2">
            {st?.has_preview && entry.session ? (
              <img data-convert-new src={convertPreviewUrl(entry.session)} alt={pt('convert.redrawn')} className="max-h-full max-w-full bg-paper object-contain shadow-page" />
            ) : (
              <span className="px-2 text-center text-sm text-ink-3">{pt('convert.noPreview')}</span>
            )}
          </div>
          <figcaption className="text-center text-sm text-ink-3">{pt('convert.redrawn')}</figcaption>
        </figure>
      </div>
      {cmp?.aspect_delta != null && cmp.aspect_delta > 0.02 ? (
        <p data-convert-aspect className="text-sm text-ink-3">
          {pt('convert.aspectDiffers', { pct: Math.round(cmp.aspect_delta * 100) })}
        </p>
      ) : null}
      {/* 图下只留一句：R / MATLAB 来源从不被运行，就如实说「未运行」；其余情况请用户核对别的输出。
          线索、会新增什么、装了什么都在「详情」里（`ConvertDetails`） */}
      {st?.source_language && st.source_language !== 'python' && cmp?.verification === 'unknown' ? (
        <p data-convert-unverified className="text-sm text-ink-2">
          {pt('convert.unverified')}
        </p>
      ) : (outputEvidence || (st?.source_language && st.source_language !== 'python')) && !outputFiles ? (
        <p data-convert-output-evidence className="text-sm text-ink-2">{pt('convert.outputEvidence')}</p>
      ) : null}
      {outputFiles ? (
        <div data-convert-output-files title={pt('convert.outputEvidence')}>
          <ConvertFiles files={outputFiles} ui={files} />
        </div>
      ) : null}
    </div>
  )
}

/** 对照卡的「详情」：标签 + 值各一行；一条也没有就不给「详情」这颗钮 */
function convertDetails(st: ReturnType<typeof useConvertStore.getState>['entries'][string]['status']): ReactNode {
  const ev = st?.comparison?.output_evidence
  // 有清单时文件逐个列在卡上，不再重复线索
  const clues = ev && !ev.files?.length ? ev : null
  const rows: [string, readonly string[] | null | undefined][] = [
    ['adds', st?.adopt_adds],
    ['installed', st?.installed],
    ['mentioned', clues?.source_references],
    ['written', clues?.write_attempts],
  ]
  const shown = rows.filter((r): r is [string, readonly string[]] => !!r[1]?.length)
  if (!shown.length) return undefined
  return (
    <>
      <dl data-convert-details className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5">
        {shown.map(([k, v]) => (
          <Fragment key={k}>
            <dt className="text-ink-3">{pt(`convert.info.${k}`)}</dt>
            <dd data-convert-info={k} className="m-0 break-words text-ink">{listJoin([...v])}</dd>
          </Fragment>
        ))}
      </dl>
      {clues && (clues.source_references.length > 0 || !!clues.write_attempts?.length) ? (
        <p className="text-ink-3">{pt('convert.info.partial')}</p>
      ) : null}
    </>
  )
}

/** 转换在跑时每 30 秒让卡片重绘一次，「已用 X 分钟」才会走 */
function useConvertTick(active: boolean): void {
  const [, setN] = useState(0)
  useEffect(() => {
    if (!active) return
    const id = window.setInterval(() => setN((n) => n + 1), 30_000)
    return () => window.clearInterval(id)
  }, [active])
}

/**
 * 方案 B 一键入口：先打开「转换时允许 AI 不受沙盒限制」，成功后用与「重试」相同的方式重新发起转换。
 * PUT 失败 = 卡片不变、按钮恢复可点（不重试、不加横条）。
 */
function AllowUnsandboxedRetryButton({ script, onRetry }: { script: string; onRetry: () => void }) {
  const [busy, setBusy] = useState(false)
  const alive = useRef(true)
  // 开关打开后能力刷新会让本按钮被普通「重试」换掉（卸载），所以「还该不该重试」不能看挂载，只看项目 + 这次失败是否还是当前那一次
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  return (
    <Button
      variant="primary"
      size="md"
      data-convert-allow-unsandboxed
      data-prep-primary="convert_allow_unsandboxed"
      loading={busy}
      disabled={busy}
      onClick={async () => {
        const sessionOf = () => {
          const e = useConvertStore.getState().entries[script]
          return e?.phase === 'failed' ? e.session : undefined
        }
        const guard = captureProjectEpoch(sessionOf) // 发起时的项目：重试按 start() 调用时的当前项目提交，切走后绝不能再发
        setBusy(true)
        try {
          await setConvertUnsandboxedWindows(true)
        } catch {
          if (alive.current) setBusy(false)
          return
        }
        if (alive.current) setBusy(false)
        if (!guard.still()) return
        await useAiStore.getState().loadCaps(false).catch(() => undefined) // 设置页里的开关随能力刷新显示为开
        if (!guard.still()) return
        onRetry()
      }}
    >
      {pt('convert.btn.allowUnsandboxedRetry')}
    </Button>
  )
}

/** 生成可编辑版本进行中 / 有结果时卡片的样子：一句话 + 一个主按钮（+ 一颗次按钮）。采用 = 后端新建兄弟脚本，再走「打开并运行」 */
/**
 * 生成可编辑版本的任务清单（2026-11-25 用户拍板）：「读懂原脚本 → 写 Python 版本 → 运行校验」，走到哪一步、第几轮全听后端的
 * `task.stage`（界面不判断）；还没有 = 读懂原脚本。「和原图对照」是生成好之后用户自己做的事，不进清单（由 ready 那张卡承担）。
 */
const CONVERT_STEPS = ['read', 'write', 'verify'] as const
//: 文案键写成字面量：死键门禁按「源码里出现过这个串」判活
const CONVERT_STEP_LABEL: Record<(typeof CONVERT_STEPS)[number], string> = {
  read: 'convert.steps.read',
  write: 'convert.steps.write',
  verify: 'convert.steps.verify',
}

function ConvertSteps({ stage }: { stage: NonNullable<ConvertEntryStage> | null | undefined }) {
  useTranslation('workspace')
  const cur = Math.max(0, stage ? CONVERT_STEPS.indexOf(stage.step) : 0)
  const round = stage?.round ?? 1
  return (
    <TaskChecklist
      // 卡片标题已经说了「正在生成可编辑版本…」，清单不再重复一遍标题行
      bare
      data-convert-steps
      steps={CONVERT_STEPS.map((id, i) => ({
        id,
        label: pt(CONVERT_STEP_LABEL[id]),
        state: i < cur ? 'done' : i === cur ? 'active' : 'pending',
        meta: i === cur && round > 1 ? pt('convert.round', { n: round }) : undefined,
      }))}
    />
  )
}

type ConvertEntryStage = NonNullable<ReturnType<typeof useConvertStore.getState>['entries'][string]>['stage']

function convertFlow(
  c: NonNullable<ReturnType<typeof useConvertStore.getState>['entries'][string]>,
  p: Extract<PrepPrimary, { kind: 'convert' }>,
  entry: PrepEntry | undefined,
  /** 失败码 agent_write_denied + Windows 能力键在且为 false + 这次助手是 Codex：主按钮换成「允许不受沙盒限制并重试」 */
  offerUnsandboxed = false,
  files?: FileChoices,
): { title: string; slot?: ReactNode; details?: ReactNode; primary?: ReactNode; ghost?: ReactNode } {
  const store = useConvertStore.getState()
  const retry = () => void store.start(p.script, p.library, p.path, p.language)
  switch (c.phase) {
    case 'running':
      if (c.stopping) {
        // 停止被拒 / 只转交给别的进程：结局未定，等对账——只有一句话、没有按钮（候选可能马上 ready）
        return { title: pt('convert.deps.stopping'), slot: <Progress /> }
      }
      // 转换要几分钟：满一分钟起说「已用 X 分钟」（卡片每 30 秒重绘一次，见 `useConvertTick`）
      const minutes = c.startedAt ? Math.floor((Date.now() - c.startedAt) / 60_000) : 0
      const long = c.activity === 'writing_long'
      return {
        title: long
          ? minutes >= 1
            ? pt('convert.writingLongElapsed', { minutes })
            : pt('convert.writingLong')
          : minutes >= 1
            ? pt('convert.runningElapsed', { minutes })
            : pt('convert.running'),
        slot: <ConvertSteps stage={c.stage} />,
        ghost: (
          <Button variant="ghost" size="md" data-convert-stop className="text-ink-2" onClick={() => void store.stop(p.script)}>
            {pt('btn.stop')}
          </Button>
        ),
      }
    case 'deps': {
      if (!c.card) return { title: pt('convert.fail.unknown') }
      return dependencyDecision(c.card, {
        install: () => void store.resolveDeps(p.script),
        decline: () => void store.discard(p.script),
        chooseEnv: () => store.chooseEnv(p.script),
      })
    }
    case 'resuming':
      if (c.stopping) {
        // 停止可能来得太晚：等后端回话再决定清卡还是显示「依赖已装好」，期间只有一句话、没有可点的按钮
        return { title: pt('convert.deps.stopping'), slot: <Progress /> }
      }
      return {
        title: c.replanning
          ? pt('convert.deps.replanning')
          : c.card?.packages.length
            ? pt('convert.deps.resuming', { names: listJoin(c.card.packages) })
            : pt('convert.deps.continuing'),
        // 装好依赖、接着校验：前两步已经做完
        slot: <ConvertSteps stage={{ step: 'verify', round: c.stage?.round ?? 1 }} />,
        ghost: (
          <Button variant="ghost" size="md" data-convert-stop className="text-ink-2" onClick={() => void store.stop(p.script)}>
            {pt('btn.stop')}
          </Button>
        ),
      }
    case 'installed':
      // 停止来得太晚：依赖已经装好（撤不回），候选保留；不自动往下跑，由用户点「继续」
      return {
        title: pt('convert.deps.installedLate'),
        primary: (
          <Button
            variant="primary"
            size="md"
            data-convert-continue
            data-prep-primary="convert_continue"
            onClick={() => void store.continueAfterInstall(p.script)}
          >
            {pt('convert.deps.btn.continue')}
          </Button>
        ),
        ghost: (
          <Button variant="ghost" size="md" data-convert-discard className="text-ink-2" onClick={() => void store.discard(p.script)}>
            {pt('convert.btn.discard')}
          </Button>
        ),
      }
    case 'ready':
    case 'adopting': {
      const rows = c.status?.comparison?.output_evidence?.files ?? []
      const undecided = rows.filter((f) => f.state === 'missing' && !files?.choices[f.name]).length
      const differs = rows.some((f) => f.state === 'differs')
      const asking = !!files?.asked && undecided > 0
      const busy = c.phase === 'adopting' || !!c.realigning
      return {
        title: asking ? pt('convert.files.askAdopt', { count: undecided }) : pt(c.stoppedLate ? 'convert.stoppedLate' : 'convert.ready'),
        slot: <ConvertCompare entry={c} files={files} />,
        details: convertDetails(c.status),
        primary: (
          <Button
            variant="primary"
            size="md"
            data-convert-adopt
            data-prep-primary="convert_adopt"
            loading={c.phase === 'adopting'}
            disabled={busy}
            onClick={async () => {
              // 还有缺的文件没处理：第一次点只问一句（可点，不灰），第二次才真采用
              if (undecided > 0 && !asking) return files?.ask()
              const specified = Object.entries(files?.choices ?? {}).flatMap(([name, v]) => (v.kind === 'specify' ? [{ name, file: v.file }] : []))
              const made = await store.adopt(p.script, specified)
              if (!made) return
              // 采用规则（ADR 0139 PR1 同款）：新脚本另起面板，原位图面板不动——用既有的「打开并运行」接进画布
              void useProjectPreparationStore.getState().open(scriptTarget(made), { run: true, rerun: false })
              store.clear(p.script)
            }}
          >
            {pt(asking ? 'convert.files.adoptAnyway' : differs ? 'convert.files.adoptAsIs' : 'convert.btn.adopt')}
          </Button>
        ),
        ghost: (
          <>
            {differs ? (
              <Button variant="ghost" size="md" data-convert-realign className="text-accent" loading={!!c.realigning} disabled={busy} onClick={() => void store.realign(p.script)}>
                {pt('convert.files.btn.realign')}
              </Button>
            ) : null}
            <Button variant="ghost" size="md" data-convert-discard className="text-ink-2" disabled={busy} onClick={() => void store.discard(p.script)}>
              {pt('convert.btn.discard')}
            </Button>
          </>
        ),
      }
    }
    case 'failed': {
      // Missing evidence needs an explicit reference selection before another attempt.
      const needsInput = c.reason === 'needs_input' || c.reason === 'convert_reference_invalid'
      const multiline = needsInput && c.detail?.includes('\n')
      // 路径太长：重试不会变好，主按钮只给「关闭」（一句话 + 一个按钮）
      const dismissOnly = needsInput || c.reason === 'workspace_path_too_long'
      return {
        title:
          c.error ??
          (needsInput && c.detail && !multiline
            ? pt('convert.fail.needs_input_reason', { reason: c.detail })
            : pt(`convert.fail.${c.reason}`, { defaultValue: pt('convert.fail.unknown') })),
        slot: multiline ? (
          <p data-convert-input-reason className="whitespace-pre-wrap break-words text-sm text-ink-2">
            {c.detail}
          </p>
        ) : undefined,
        primary: offerUnsandboxed && c.reason === 'agent_write_denied' ? (
          <AllowUnsandboxedRetryButton script={p.script} onRetry={retry} />
        ) : dismissOnly ? (
          <Button
            variant="primary"
            size="md"
            data-convert-dismiss
            data-prep-primary="convert_dismiss"
            onClick={() => {
              store.clear(p.script)
              useForeignScriptStore.getState().clear()
            }}
          >
            {pt('btn.dismiss')}
          </Button>
        ) : (
          <Button variant="primary" size="md" data-convert-retry data-prep-primary="convert_retry" onClick={retry}>
            {pt('convert.btn.retry')}
          </Button>
        ),
        ghost: dismissOnly ? undefined : offerUnsandboxed && c.reason === 'agent_write_denied' ? (
          <>
            <Button variant="ghost" size="md" data-convert-retry className="text-ink-2" onClick={retry}>
              {pt('convert.btn.retry')}
            </Button>
            <SendReportButton variant="ghost" size="md" />
          </>
        ) : (
          <SendReportButton variant="ghost" size="md" />
        ),
      }
    }
    case 'adopted':
      return { title: pt('convert.adopted') }
  }
  void entry
}

/** Reference input is shared by Python and foreign conversions, and stays local until retry. */
function useConvertFlow(
  c: Parameters<typeof convertFlow>[0] | undefined,
  p: Parameters<typeof convertFlow>[1] | null,
  entry: PrepEntry | undefined,
  identity: unknown,
): ReturnType<typeof convertFlow> | null {
  const [draft, setDraft] = useState<{ identity: unknown; text: string } | null>(null)
  // 清单上的选择跟着这一次转换会话走：换了会话（重试 / 放弃）就清空
  const [picked, setPicked] = useState<{ session: string | null; choices: Record<string, FileChoice>; asked: boolean }>({ session: null, choices: {}, asked: false })
  const own = picked.session === (c?.session ?? null) ? picked : { session: c?.session ?? null, choices: {}, asked: false }
  const fileUi: FileChoices = {
    choices: own.choices,
    choose: (n, v) => setPicked({ ...own, choices: { ...own.choices, [n]: v } }),
    asked: own.asked,
    ask: () => setPicked({ ...own, asked: true }),
  }
  useConvertTick(c?.phase === 'running')
  const sandboxOff = useAiStore((s) => s.caps?.convert_unsandboxed_windows === false)
  const isCodex = useAiStore((s) => effectiveAgent(s.agent, s.caps) === 'codex')
  const flow = c && p ? convertFlow(c, p, entry, sandboxOff && isCodex, fileUi) : null
  if (!flow || !p || c?.phase !== 'failed' || !['needs_input', 'convert_reference_invalid'].includes(c.reason ?? '')) return flow
  const text = draft && draft.identity === identity ? draft.text : ''
  const files = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
  return {
    ...flow,
    slot: (
      <div className="flex flex-col gap-2">
        {flow.slot}
        <label className="type-caption text-ink-2">
          {pt('convert.references.label')}
          <TextArea
            aria-label={pt('convert.references.label')}
            data-convert-references
            rows={2}
            value={text}
            onChange={(e) => setDraft({ identity, text: e.target.value })}
            placeholder={pt('convert.references.placeholder')}
          />
        </label>
        <p className="type-caption text-ink-3">{pt('convert.references.disclosure')}</p>
      </div>
    ),
    primary: files.length ? (
      <Button
        variant="primary"
        size="md"
        data-convert-references-retry
        onClick={() => void useConvertStore.getState().start(p.script, p.library, p.path, p.language, files)}
      >
        {pt('convert.references.retry')}
      </Button>
    ) : flow.primary,
  }
}

/**
 * R / MATLAB 脚本的入口卡（ADR 0143 修订）：项目里 / 拖入 / 打开的是 `.R` / `.r` / `.m` 时，一句话 + 一个主按钮。
 * 桌面版的 R 脚本能直接「用 R 运行」（ADR 0224，与脚本库那一行同一个对话框），主按钮就是它，次按钮「改写为 Matplotlib」走原来的转换；
 * MATLAB 与非桌面环境只有「生成可编辑版本」。
 * 点「生成可编辑版本」后同一张卡接着走既有的生成 / 对照 / 采用流水（`convertFlow`）；原脚本不动。
 * 它不是准备会话的一部分（没有准备报告可读），所以单独摆在画布右下，并在它出现时让开别的引导卡。
 */
export function ForeignScriptCard() {
  useTranslation('workspace')
  const offer = useForeignScriptStore((s) => s.offer)
  const convert = useConvertStore((s) => (offer ? s.entries[offer.script] : undefined))
  const toolbarUp = useCanvasToolbarVisible()
  const { hidden } = usePrepSurface()
  // 采用完成：提议到此为止（否则卡片会退回“生成可编辑版本”再提议一遍）
  useEffect(() => {
    if (convert?.phase === 'adopted') useForeignScriptStore.getState().clear()
  }, [convert?.phase])
  /**
   * 续跑中点 ×：提议不能先清（卡片是 store 条目唯一的展示处，先卸载了，后端回 `deps_installed` 时「继续」无处可显）。
   * 只记一个「用户要关」，等 store 条目因对账而消失（候选已删）这一处才清提议；回到「继续」等卡则撤销这个意图。
   */
  const [closing, setClosing] = useState(false)
  // 「用 R 运行」对话框绑定点开它的那个脚本：提议换了，旧对话框不跟着换目标
  const [runScript, setRunScript] = useState<string | null>(null)
  useEffect(() => {
    if (!closing) return
    if (!convert) {
      useForeignScriptStore.getState().clear()
      setClosing(false)
    } else if (!convert.stopping) setClosing(false)
  }, [closing, convert])
  const p: Extract<PrepPrimary, { kind: 'convert' }> | null = offer ? { kind: 'convert', script: offer.script, library: null, path: null, language: offer.language } : null
  const flow = useConvertFlow(convert, p, undefined, offer)
  if (!offer || hidden) return null
  const language = offer.language
  const canRunR = language === 'r' && isDesktop()
  const title = flow?.title ?? pt(canRunR ? 'convert.foreign.rRun' : `convert.foreign.${language}`, { product: PRODUCT_NAME })
  const startButton = (variant: 'primary' | 'ghost') => (
    <Button
      variant={variant}
      size="md"
      data-foreign-start
      className={variant === 'ghost' ? 'text-ink-2' : undefined}
      {...(variant === 'primary' ? { 'data-prep-primary': 'convert' } : {})}
      onClick={() => void useConvertStore.getState().start(offer.script, null, null, language)}
    >
      {/* 旁边已有「用 R 运行」也能编辑：次按钮写明它做的是改写，不再叫「可编辑版本」 */}
      {pt(variant === 'ghost' ? 'convert.btn.rewrite' : 'convert.btn.start')}
    </Button>
  )
  return (
    <div
      data-guide-anchor
      className={cn(
        'pointer-events-none absolute right-3 z-drawer flex max-h-[calc(100%-1.5rem)] w-[400px] max-w-[calc(100%-1.5rem)] flex-col items-end',
        toolbarUp ? 'bottom-16' : 'bottom-3',
      )}
    >
      <Shell
        label={pt('aria', { script: offer.script })}
        step={1}
        icon={flow ? undefined : <FileCodeCorner size={ICON_SIZE.md} className="shrink-0 text-ink-3" />}
        title={title}
        attrs={{ 'data-foreign-card': language, 'data-convert-phase': convert?.phase ?? 'offer' }}
        slot={flow?.slot}
        details={flow?.details}
        ghost={flow ? flow.ghost : canRunR ? startButton('ghost') : undefined}
        // 流水已经开始就只听它的：没有主按钮的相位（生成中 / 停止中）不许退回「生成可编辑版本」
        primary={
          flow ? flow.primary : canRunR ? (
            <Button variant="primary" size="md" data-foreign-run data-prep-primary="run-r" onClick={() => setRunScript(offer.script)}>
              {translate('scripts.nativeGgplot.open', { ns: 'workspace' })}
            </Button>
          ) : (
            startButton('primary')
          )
        }
        onClose={() => {
          // 「暂时连不上」（failed + lost）后端可能仍在装 / 校验：和续跑中同一条停止 + 对账路径，不只清提议
          if (
            convert?.phase === 'resuming' ||
            (convert?.phase === 'running' && convert.session) ||
            (convert?.phase === 'failed' && convert.lost && convert.session)
          ) {
            // 对账期间不清提议：由上面的 effect 在条目消失时清（见 closing）
            if (!convert.stopping) {
              setClosing(true)
              void useConvertStore.getState().stop(offer.script)
            }
            return
          }
          if (convert?.phase === 'running' || convert?.phase === 'deps' || convert?.phase === 'installed')
            void useConvertStore.getState().stop(offer.script)
          useForeignScriptStore.getState().clear()
        }}
      />
      {runScript === offer.script && (
        <NativeGgplotDialog
          script={runScript}
          onClose={() => setRunScript(null)}
          onStarted={() => useForeignScriptStore.getState().clear()}
        />
      )}
    </div>
  )
}

function SessionCard({ entry, view: baseView }: { entry: PrepEntry; view: PrepView }) {
  useTranslation(['workspace', 'errors'])
  // The current report may be absent while checking changed arguments. Keep only
  // the local input draft across that subtree's unmount, never a stale report.
  const inputDraft = useRef<InputDeclarationDraftCheckpoint | null>(null)
  const report = entry.report
  // 点过「✦ 使用你的 AI 来修复」：AI 暂时修不了（`ai_unavailable`）就落成反馈卡；只对点的那一次尝试有效，重新运行后换回原卡
  const fix = useAiFixStore((s) => s.entries[entry.key])
  const aiView =
    fix?.phase === 'unavailable' && fix.ref.attemptId === (report?.provider.attempt_id ?? null)
      ? withAiUnavailable(baseView)
      : baseView
  // 「运行前要确认包名」：标题直接写出库名（会话报告只有计数，名字向本机后端取一次；取不到就还是只带计数的那句）
  const originNames = useOriginNames(report?.target.script ?? null, report?.config_revision ?? null, aiView.state === 'origin_confirm')
  const view: PrepView =
    aiView.state === 'origin_confirm' && originNames.length > 0
      ? {
          ...aiView,
          sentence: {
            key: 'originConfirmNamed',
            values: { count: originNames.length, names: originNames.slice(0, 2).join(translate('prep.originNamesSep', { ns: 'workspace' })) + (originNames.length > 2 ? '…' : '') },
          },
        }
      : aiView
  const script = targetName(entry)
  const [localError, setLocalError] = useState<string | null>(null)
  const [resultsOpen, setResultsOpen] = useState(false)
  // 失败卡（主按钮是「使用你的 AI 来修复」）里「⋯」菜单原位展开的那一块：原样参数 / 全部详情；同一时刻只开一个
  const [panel, setPanel] = useState<'args' | 'details' | null>(null)
  const argvDraft = useScriptArgvStore((s) => ('id' in entry.target ? undefined : s.drafts[entry.target.script]))
  const workdirReq = report?.requirements.find((r) => r.kind === 'workdir_choice')
  const workdirPayload = workdirReq?.kind === 'workdir_choice' ? workdirReq.payload : null
  const [workdir, setWorkdir] = useState<WorkdirMode | null>(workdirPayload?.recommended ?? null)
  // 每一份新载荷从它自己的推荐项起步：歧义时 null（不预选）
  useEffect(() => setWorkdir(workdirPayload?.recommended ?? null), [workdirPayload])
  // 报告换了（新修订 / 新观察）就把上一次本地动作的失败收起
  useEffect(() => setLocalError(null), [report?.config_revision, report?.observation_seq])
  const runPrimary = useRunPrimary(entry, () => setResultsOpen(true))
  const stopRun = useStopRun(entry)
  const pending = entry.pending !== null
  // 回答框、「回答」、⋯ 共用同一份作答状态（框里的字只在这里，不进 store）
  const answer = useScriptInputAnswer()

  const p = view.primary
  const disabled = view.primaryDisabled && !(p?.kind === 'workdir' && workdir !== null)
  const scriptError = view.scriptError
  const title =
    localError ??
    // 脚本出错卡（UX 3.1）：标题是「{{script}} 未能生成」，原因句在标题下面（slot 里）
    (scriptError
      ? pt('scriptError.title', { script: scriptBaseName(entry, false) })
      : // 跑完没出 Matplotlib 图、但脚本自己用位图库写了图片：这句话独立成一组键（`prep.rasterHint.*`）
    (view.state === 'no_figure_raster'
      ? // 没有落盘文件（动态路径 / 只 show / 文件还没出现）：不说「画成图片」，说「画的、不能直接编辑」（ADR 0143 修订 2026-10-23）
        pt(report?.no_figure_hint?.path ? 'rasterHint.line' : 'rasterHint.lineNoFile', view.sentence.values)
      : view.sentence.key === 'errorText'
        ? // 失败码 / 阻塞原因自己在 errors.json 里那一句人话（原始报错留在下面的详情里）
          translate(String(view.sentence.values.textKey), { ns: 'errors', ...view.sentence.values })
        : view.sentence.key === 'tex'
        ? // TeX 编译错误 / 原因不明：说 errors:backend.<code> 那句针对性说明（缺命令 / 缺宏包用 prep.line.texCommand / texPackage 短句）
          translate(`backend.${String(view.sentence.values.code)}`, { ns: 'errors', ...view.sentence.values })
        : view.sentence.key === 'copyProtected' && typeof view.sentence.values.folderKind === 'string'
          ? pt('line.copyProtected', { ...view.sentence.values, dir: pt(`folder.${view.sentence.values.folderKind}`) })
          : pt(`line.${view.sentence.key}`, view.sentence.values)))
  const originView = localError ? null : originViewOfCard(view.state)
  const attrs = {
    'data-prep-state': localError ? 'action_failed' : view.state,
    ...(originView ? { 'data-origin-view': originView } : {}),
    'data-prep-phase': report?.phase ?? '',
    'data-prep-session': report?.session_id ?? '',
    'data-prep-connection': entry.connection,
  }
  const scriptTargetName = 'id' in entry.target ? null : entry.target.script

  // 反馈卡的主按钮：复用设置页同一个入口（开关关着时不渲染）；其余主按钮是下面那颗普通 Button
  const feedbackPrimary = p?.kind === 'feedback' ? <SendReportButton variant="primary" size="md" label={primaryLabel(p, null)} /> : null
  const fixBusy = fix?.phase === 'starting'
  const fixAction = async () => {
    setLocalError(null)
    const err = await runPrimary({ kind: 'ai_fix' }, workdir)
    if (err) setLocalError(err)
  }
  const primary = p && p.kind !== 'feedback' && (
    <Button
      variant="primary"
      size="md"
      data-prep-primary={primaryId(p)}
      title={primaryTitle(p)}
      loading={pending || (p.kind === 'ai_fix' && fixBusy)}
      disabled={pending || disabled}
      onClick={async () => {
        setLocalError(null)
        const err = await runPrimary(p, workdir)
        if (err) setLocalError(err)
      }}
    >
      {p.kind === 'ai_fix' && <Sparkles size={ICON_SIZE.sm} />}
      {scriptError && p.kind === 'copy_fix' && <Copy size={ICON_SIZE.sm} aria-hidden />}
      {scriptError && p.kind === 'action' && <RotateCcw size={ICON_SIZE.sm} aria-hidden />}
      {primaryLabel(p, workdir)}
    </Button>
  )
  // 失败了、而且没有任何可执行的修复动作（未知 / 无法自动处理）：发送问题反馈就是这张卡的主按钮
  // （开关关着时 SendReportButton 不渲染）。有主按钮的失败卡把它放进折叠详情（TaskDiagnostic 里那一枚）。
  const failedNoAction =
    !p && report?.outcome.kind === 'failed' && report.outcome.reason !== 'dependency_preparation'
  const fallbackPrimary = failedNoAction ? <SendReportButton variant="primary" size="md" /> : null
  // 显眼的次按钮（维护者裁决：每次失败都出）：蓝色描边 + 图标集的 Sparkles（不拿 ✦ 字符当图标，iconography 门禁），颜色全走语义 token；主按钮仍只有一个
  const aiFix = view.aiFix ? (
    <Button
      variant="ghost"
      size="md"
      data-prep-ai-fix
      className="self-start text-accent inset-ring inset-ring-accent hover:bg-accent-subtle"
      loading={fixBusy}
      disabled={pending}
      onClick={fixAction}
    >
      <Sparkles size={ICON_SIZE.sm} />
      {pt('btn.aiFix')}
    </Button>
  ) : null
  const ghost =
    view.ghost === 'later' ? (
      <Later />
    ) : view.ghost === 'stop' || view.ghost === 'cancel' ? (
      <Button
        variant="ghost"
        size="md"
        data-prep-stop
        className="text-ink-2"
        disabled={pending}
        onClick={stopRun}
      >
        {pt(view.ghost === 'cancel' ? 'btn.cancel' : 'btn.stop')}
      </Button>
    ) : null

  // 「这一步」：参数块按 key 摆在固定位置——在 ready 与参数卡之间切换时输入框不重建、焦点不丢
  const slot: ReactNode[] = []
  if (scriptError) {
    slot.push(
      <p key="script-error-reason" data-prep-script-error-reason className="text-base text-ink-2">
        {translate(scriptError.reason.key, { ns: scriptError.reason.ns, ...scriptError.reason.values })}
      </p>,
    )
    if (scriptError.copied) {
      slot.push(
        // 无底色的一行灰字：维护者「不要带底色的状态文字块」的规则优先，此处有意偏离附录 B 3.2 的 Notice 原语（ADR 0148 修订记了一笔）
        <p key="fix-copied" data-prep-fix-copied className="text-sm text-ink-3">
          {pt(scriptError.primaryIsHandOff ? 'scriptError.copiedNoticeAi' : 'scriptError.copiedNotice')}
        </p>,
      )
    }
  }
  if (view.slot === 'progress') slot.push(<Progress key="progress" />)
  if (view.slot === 'installing') slot.push(<InstallingLine key="installing" report={report} script={script} />)
  if (view.slot === 'python_change') slot.push(<PythonChangeLine key="python-change" report={report} />)
  if (view.slot === 'workdir' && workdirPayload) {
    slot.push(<WorkdirChoice key="workdir" payload={workdirPayload} choice={workdir} onChoose={setWorkdir} />)
  }
  // 上一次尝试在沙盒里落空、脚本目录里找得到（#1254）：不论卡片是哪种失败 / 没出图的状态，都多一个「选择运行目录…」入口
  // （同一个确认框；提示句按 decided / source 选，逻辑在 WorkdirChooseButton 一处）
  const hintReq = report?.requirements.find((r) => r.kind === 'workdir_hint')
  if (hintReq?.kind === 'workdir_hint' && report?.outcome.kind !== 'pending') {
    slot.push(<WorkdirChooseButton key="workdir-hint" confirmation={hintReq.payload} />)
  }
  if (view.slot === 'install') slot.push(<InstallLine key="install" report={report} />)
  if (view.slot === 'ready') slot.push(<ReadyLine key="ready" entry={entry} />)
  if (view.slot === 'figures') slot.push(<Figures key="figures" report={report} />)
  // 回答控件只属于「队首就是本报告那一问」的卡片：别的脚本的问由原对话框展示，这里的按钮绝不能答到它头上
  const ownsInput = view.input && report?.runtime_input != null && answer.head?.id === report.runtime_input.id
  if (view.input && report?.runtime_input) {
    slot.push(<EmbeddedInput key="input" requestId={report.runtime_input.id} answer={answer} />)
  }
  // 失败卡（版式 1）：一句话 + 一个主按钮，参数 / 详情 / 稍后全进页眉的「⋯」，点开才在卡体里原位展开
  const compactFail = p?.kind === 'ai_fix' && !ownsInput && !scriptError
  const argsHere = scriptTargetName !== null && (view.argsOpen || (!compactFail && ARGS_FOLDED.has(view.state)) || (compactFail && panel === 'args'))
  if (argsHere) {
    slot.push(
      <ArgsBlock key="args" script={scriptTargetName} schema={argsSchemaOf(report)} expanded={view.argsOpen} rawOpen={compactFail && panel === 'args'} />,
    )
  }
  if (compactFail && panel === 'details') {
    slot.push(
      <div key="details" data-prep-details className="flex flex-col gap-1.5 border-t border-border pt-2.5 text-sm text-ink-2">
        <SessionDetails entry={entry} view={view} draftRef={inputDraft} />
      </div>,
    )
  }
  const failMenu = compactFail && (
    <FailureMenu
      argsPreview={
        scriptTargetName === null
          ? null
          : argvDraft?.sensitive || ('argv_sensitive' in entry.target && entry.target.argv_sensitive)
            ? pt('detail.argsHidden', { count: (argvDraft?.tokens ?? ('id' in entry.target ? [] : (entry.target.argv ?? []))).length })
            : (argvDraft?.tokens ?? ('id' in entry.target ? [] : (entry.target.argv ?? [])))
                .map((t) => (/[\s"']/.test(t) || t === '' ? JSON.stringify(t) : t))
                .join(' ')
      }
      error={errorTextOf(report)}
      onOpenArgs={() => setPanel((v) => (v === 'args' ? null : 'args'))}
      onOpenDetails={() => setPanel((v) => (v === 'details' ? null : 'details'))}
      onLater={() => useUiStore.getState().setGuideCard('pill')}
    />
  )

  const details = ownsInput ? <InputOutput /> : <SessionDetails entry={entry} view={view} draftRef={inputDraft} />
  // 脚本能跑、只是用位图库画的图：AI 修复会话交接给「生成可编辑版本」（ADR 0149 §七）——同一张卡接上既有的进度 / 对照 / 采用
  const handoff = useAiFixStore((s) => s.handoffs[entry.key])
  // 交接优先于卡片原有的 convert 目标：AI 交接的可能是另一个脚本，用户要看的是刚发起的那条转换
  const convertPrimary: Extract<PrepPrimary, { kind: 'convert' }> | null = handoff
    ? { kind: 'convert', script: handoff.script, library: handoff.library, path: handoff.path ?? null, language: 'python' }
    : p?.kind === 'convert'
      ? p
      : null
  const convertScript = convertPrimary?.script ?? null
  const convert = useConvertStore((s) => (convertScript ? s.entries[convertScript] : undefined))
  const convertUi = useConvertFlow(convert, convertPrimary, entry, entry)
  if (convertUi) {
    return (
      <Shell
        label={pt('aria', { script })}
        step={view.step}
        icon={toneIcon(view.tone, view.state)}
        title={convertUi.title}
        attrs={{ ...attrs, 'data-convert-phase': convert!.phase }}
        slot={convertUi.slot}
        details={convertUi.details ? <>{convertUi.details}{details}</> : details}
        ghost={convertUi.ghost}
        primary={convertUi.primary}
      />
    )
  }
  // AI 修复会话在跑 / 在等用户点 / 刚结束（ADR 0149）：同一张卡换内容——一句话 + 一个主按钮，其余折叠
  const fixUi = fix ? aiFixFlow(entry.key, fix, (token) => repairFolderAndRerun(entry, token)) : null
  if (fix && fixUi) {
    return (
      <Shell
        label={pt('aria', { script })}
        step={view.step}
        icon={
          fix.phase === 'running'
            ? toneIcon('busy', 'ai_fix')
            : fix.phase === 'done' || fix.phase === 'busy'
              ? toneIcon('bad', 'ai_fix')
              : <Sparkles size={ICON_SIZE.md} className="shrink-0 text-accent" />
        }
        title={fixUi.title}
        attrs={{ ...attrs, 'data-ai-fix-phase': fix.phase, 'data-ai-fix-card': fix.card?.kind ?? '' }}
        slot={fixUi.slot}
        details={fixUi.details}
        ghost={fixUi.ghost}
        primary={fixUi.primary}
        note={fixUi.note}
      />
    )
  }
  // 脚本出错卡底部的次按钮 / 第三项（主按钮走上面那颗通用的）。「复制修复说明」复制过就就地变成「已复制」
  function scriptErrorButton(slot: PrepPrimary, variant: 'secondary' | 'ghost'): ReactNode {
    if (slot.kind === 'feedback') {
      return <SendReportButton variant={variant} size="md" label={pt('scriptError.sendReport')} />
    }
    const copiedHere = slot.kind === 'copy_fix' && scriptError?.copied
    // 底栏一行放不下四项（技术详情 + 重新运行 + 次按钮 + 主按钮）：次按钮在场时「重新运行」只留图标（文字给读屏，悬停有提示），不换行也不撑宽卡片
    const iconOnly = slot.kind === 'action' && variant === 'ghost' && view.secondary !== null
    const label = copiedHere ? pt('scriptError.copiedFix') : primaryLabel(slot, workdir)
    return (
      <Button
        variant={variant}
        size="md"
        data-prep-alt={primaryId(slot)}
        title={iconOnly ? label : undefined}
        className={cn(variant === 'ghost' && 'text-ink-2')}
        loading={slot.kind === 'ai_fix' && fixBusy}
        disabled={pending}
        onClick={() => void runSlot(slot)}
      >
        {slot.kind === 'copy_fix' &&
          (copiedHere ? <Check size={ICON_SIZE.sm} aria-hidden /> : <Copy size={ICON_SIZE.sm} aria-hidden />)}
        {slot.kind === 'ai_fix' && <Sparkles size={ICON_SIZE.sm} />}
        {slot.kind === 'action' && <RotateCcw size={ICON_SIZE.sm} aria-hidden />}
        {iconOnly ? <span className="sr-only">{label}</span> : label}
      </Button>
    )
  }
  const runSlot = async (slot: PrepPrimary) => {
    setLocalError(null)
    const err = await runPrimary(slot, workdir)
    if (err) setLocalError(err)
  }
  const secondary = view.secondary && (scriptError ? scriptErrorButton(view.secondary, 'secondary') : (
    <Button
      variant="ghost"
      size="md"
      data-prep-alt={primaryId(view.secondary)}
      title={primaryTitle(view.secondary)}
      className="text-ink-2"
      onClick={async () => {
        const err = await runPrimary(view.secondary!, workdir)
        if (err) setLocalError(err)
      }}
    >
      {primaryLabel(view.secondary, workdir)}
    </Button>
  ))
  const third = view.third && scriptErrorButton(view.third, 'ghost')
  return (
    <>
      <Shell
        label={pt('aria', { script })}
        step={view.step}
        icon={toneIcon(view.tone, view.sentence.key === 'inputSecret' ? 'input_secret' : view.state)}
        title={title}
        attrs={attrs}
        slot={slot.length ? slot : undefined}
        details={compactFail ? undefined : details}
        detailsLabel={ownsInput ? pt('card.allOutput') : scriptError ? pt('scriptError.details') : undefined}
        more={ownsInput ? <InputMore answer={answer} /> : failMenu || undefined}
        ghost={compactFail ? undefined : scriptError ? <>{third}{secondary}</> : secondary || ghost}
        aiFix={aiFix}
        primary={ownsInput ? <AnswerButton answer={answer} /> : (feedbackPrimary ?? primary ?? fallbackPrimary)}
      />
      {report && (report.captured ?? []).length > 1 && (
        <ProbeResultsDialog
          script={script}
          descriptors={report.captured ?? []}
          dropped={0}
          open={resultsOpen}
          canvasId={entry.placeIn?.canvasId}
          onAdded={(d, added) => noteAddedPanelFor(editHost(entry.key), d.asset_id, added)}
          onOpenChange={(v) => {
            setResultsOpen(v)
            if (!v) useUiStore.getState().setGuideCard('closed')
          }}
        />
      )}
    </>
  )
}

function SessionPill({ entry, view }: { entry: PrepEntry; view: PrepView }) {
  useTranslation('workspace')
  const row = prepRowKey(entry)
  const script = targetName(entry)
  const runPrimary = useRunPrimary(entry, () => useUiStore.getState().setGuideCard('card'))
  const attrs = { 'data-prep-state': view.state, 'data-prep-connection': entry.connection }
  const text = row ? translate(`prep.row.${row.key}`, { ns: 'workspace', ...row.values }) : ''
  const icon = (() => {
    switch (view.tone) {
      case 'busy':
        return <Spinner size={ICON_SIZE.sm} className="text-accent" />
      case 'ok':
        return <CircleCheck playIn size={ICON_SIZE.sm} className="shrink-0 text-ok" />
      case 'bad':
        return <CircleAlert playIn size={ICON_SIZE.sm} className="shrink-0 text-danger" />
      default:
        return <FileCodeCorner size={ICON_SIZE.sm} className="shrink-0 text-ink-3" />
    }
  })()
  const enter = view.primary?.kind === 'enter_edit' ? view.primary : null
  const stopRun = useStopRun(entry)
  const stop =
    view.ghost === 'stop' || view.ghost === 'cancel' ? (
      <button
        type="button"
        data-prep-pill-stop
        className="shrink-0 rounded-full px-1.5 text-ink-2 outline-none hover:text-ink focus-visible:focus-ring"
        onClick={stopRun}
      >
        {pt(view.ghost === 'cancel' ? 'btn.cancel' : 'btn.stop')}
      </button>
    ) : undefined
  return (
    <Pill
      attrs={attrs}
      label={pt('aria', { script })}
      icon={icon}
      action={
        enter ? (
          <button
            type="button"
            data-prep-pill-action
            className="shrink-0 rounded-full px-1.5 text-ink-2 outline-none hover:text-ink focus-visible:focus-ring"
            onClick={() => void runPrimary(enter, null)}
          >
            {primaryLabel(enter, null)}
          </button>
        ) : (
          stop
        )
      }
    >
      <b className="font-medium">{script}</b> {text}
    </Pill>
  )
}

/* ------------------------------------------------------------------ 各步的内容 */

const WORKDIR_LABEL: Record<WorkdirMode, string> = {
  project_root: 'workdir.project_root',
  project: 'workdir.project',
  sandbox: 'workdir.sandbox',
}

/** 运行目录在卡里直接选：推荐项预选；「换一个」才展开其余；歧义时全部摆出来、不预选 */
function WorkdirChoice({
  payload,
  choice,
  onChoose,
}: {
  payload: WorkdirConfirmation
  choice: WorkdirMode | null
  onChoose: (m: WorkdirMode) => void
}) {
  useTranslation('workspace')
  const [all, setAll] = useState(payload.recommended === null)
  const options = payload.options ?? []
  const shown = all ? options : options.filter((o) => o.mode === payload.recommended)
  return (
    <fieldset className="flex flex-col gap-1.5" data-workdir-choice>
      <legend className="sr-only">{pt('line.workdir')}</legend>
      {shown.map((opt) => {
        const selected = choice === opt.mode
        return (
          <label
            key={opt.mode}
            data-workdir-option={opt.mode}
            className={cn(
              'flex items-start gap-2.5 rounded-md px-3 py-2 shadow-[inset_0_0_0_1px_var(--color-border)]',
              selected && 'shadow-[inset_0_0_0_1.5px_var(--color-sel)]',
            )}
          >
            <IconSlot>
              <Radio name="prep-workdir" checked={selected} onChange={() => onChoose(opt.mode)} />
            </IconSlot>
            <span className="min-w-0 flex-1">
              <span className="block font-medium text-ink">
                {pt(WORKDIR_LABEL[opt.mode])}
                {opt.recommended && (
                  <span className="ml-1.5 rounded-full bg-surface-active px-1.5 text-sm font-normal text-ink-2">
                    {pt('workdir.recommended')}
                  </span>
                )}
              </span>
              {/* 找得到的文件是用户自己的数据名，不翻译 */}
              <span className="block text-sm text-ink-3">
                {opt.found.length ? pt('workdir.found', { files: opt.found.join(', ') }) : pt('workdir.foundNone')}
              </span>
            </span>
          </label>
        )
      })}
      {!all && options.length > 1 && (
        <button
          type="button"
          data-workdir-more
          className="flex items-center gap-1 self-start rounded-xs text-sm text-ink-2 outline-none hover:text-ink focus-visible:focus-ring"
          onClick={() => setAll(true)}
        >
          {pt('workdir.other')}
          <ChevronDown size={ICON_SIZE.sm} />
        </button>
      )}
    </fieldset>
  )
}

/**
 * 自动换 Python 版本时卡片里的进度（ADR 0114 修订 2026-10-23；2026-11-25 起是任务清单，与修复卡同一个 `ui/TaskChecklist`）：
 * 标题行是这一刻那句话（下载那一段说字节数），下面列全这次要走的几步——要自备 Python 时「准备 Python → 创建运行环境 →
 * 安装所需的包」，用机器上已有的 Python 时只有后两步；下载那步带「5 / 24 MB」胶囊。完成后不留（主句已经换成出图的句子），
 * 「换成了 Python x」在详情里。
 */
const PYTHON_CHANGE_STAGES = new Set([
  'downloading',
  'verifying',
  'extracting',
  'launching',
  'preparing',
  'creating',
  'installing',
  // 等这个项目上另一个依赖安装结束（pyversionfix.STAGE_WAITING，TVD-22EY）
  'waiting',
])

type PyChangeStep = 'python' | 'env' | 'packages'
//: 文案键写成字面量：errors.json 的死键门禁按「源码里出现过这个串」判活
const PY_CHANGE_STEP_LABEL: Record<PyChangeStep, string> = {
  python: 'engine.repairStage_python',
  env: 'engine.repairStage_env',
  packages: 'engine.repairStage_packages',
}

/**
 * 阶段 → 第几步。`verifying` 两边都有（私有 Python 的校验在建环境之前、受管环境的校验在装包之后），单看这一条分不出来：
 * 用这张卡已经走到过的最远一步消歧——走到过「创建运行环境」之后的校验属于装包，之前的属于准备 Python（卡片重挂时
 * 记录丢了就按准备 Python 算：少说一步，不多勾一步）。`waiting` / `preparing` 不前进，停在已到的那步。
 */
function pyChangeStepIndex(stage: string, steps: PyChangeStep[], reached: number): number {
  const at = (s: PyChangeStep) => steps.indexOf(s)
  switch (stage) {
    case 'downloading':
    case 'extracting':
    case 'launching':
      return Math.max(0, at('python'))
    case 'verifying':
      // 没有「准备 Python」这一步（用已有的 Python）时只可能是装包后的校验
      if (!steps.includes('python')) return at('packages')
      return reached >= at('env') ? at('packages') : at('python')
    case 'creating':
      return at('env')
    case 'installing':
      return at('packages')
    default:
      return reached
  }
}

function PythonChangeLine({ report }: { report: PreparationReport | null }) {
  useTranslation(['workspace', 'errors'])
  // 走到过的最远一步只对**这一次**换版本有效：换了目标 / 基础（下一次换版本、或同一张卡上另一件事）就从头算
  const reached = useRef<{ key: string; at: number }>({ key: '', at: 0 })
  const pc = report?.python_change
  if (!pc || pc.state !== 'running') return null
  const MB = 1048576
  const downloading = pc.stage === 'downloading' && pc.total > 0
  // 字节数只进胶囊，标题行说这一刻在干什么（不说两遍）
  const text = pt(`pythonChange.stage.${PYTHON_CHANGE_STAGES.has(pc.stage) ? pc.stage : 'preparing'}`)
  const steps: PyChangeStep[] = pc.base === 'private' ? ['python', 'env', 'packages'] : ['env', 'packages']
  const key = `${pc.from}>${pc.to}:${pc.base}`
  if (reached.current.key !== key) reached.current = { key, at: 0 }
  const was = reached.current.at
  const cur = Math.min(steps.length - 1, Math.max(was, pyChangeStepIndex(pc.stage, steps, was)))
  reached.current = { key, at: cur }
  const meta = downloading
    ? translate('engine.repairDownloadBytes', { ns: 'errors', done: Math.round(pc.done / MB), total: Math.round(pc.total / MB) })
    : undefined
  return (
    <TaskChecklist
      title={text}
      data-prep-python-change
      data-python-change-stage={pc.stage}
      steps={steps.map((id, i) => ({
        id,
        label: translate(PY_CHANGE_STEP_LABEL[id], { ns: 'errors' }),
        state: i < cur ? 'done' : i === cur ? 'active' : 'pending',
        meta: id === 'python' ? meta : undefined,
      }))}
    />
  )
}

/**
 * 缺组件卡的一行事实（装到哪、多大、要不要联网；标题已经点了名）。位置与联网取自报告里的影响摘要（ADR 0115：后端现算，前端不伪造）；
 * 大小只有影响摘要里要先下载的私有 Python 才有，没有就省略这一分句，绝不凭空估一个。
 */
function InstallLine({ report }: { report: PreparationReport | null }) {
  useTranslation('workspace')
  const impact = report?.actions.find((a) => a.kind === 'prepare_dependencies')?.impact
  if (!impact) return null
  const installs = impact.installs ?? []
  const what = installs.length
    ? installs.length > 3
      ? pt('install.many', { list: installs.slice(0, 3).join(', '), count: installs.length })
      : installs.join(', ')
    : pt('install.runtime')
  // 装进「你为这个项目选的 Python」：整句话说清装什么、装到哪
  if (impact.target_kind === 'configured_interpreter') {
    return (
      <p className="text-sm text-ink-2" data-prep-install data-prep-install-target="configured_interpreter">
        {pt('install.toConfigured', { module: what })}
      </p>
    )
  }
  if (impact.modifies_user_environment) {
    return (
      <p className="text-sm text-ink-2" data-prep-install>
        {pt('install.toUser')}
      </p>
    )
  }
  const py = impact.private_python
  const mb = py && py.origin === 'download' && py.download_bytes > 0 ? Math.max(1, Math.round(py.download_bytes / 1048576)) : 0
  const key = impact.network_required === false ? 'install.factLocal' : mb > 0 ? 'install.factSizeNet' : 'install.factNet'
  return (
    <p className="text-sm text-ink-2" data-prep-install>
      {pt(key, { product: PRODUCT_NAME, mb })}
    </p>
  )
}

/** 安装中：进度条 + 装完会自动做什么。「自动运行」只在运行意图还在时才说（后端报告里的 `intent.status`），否则装完就停在这里 */
function InstallingLine({ report, script }: { report: PreparationReport | null; script: string }) {
  useTranslation('workspace')
  const auto = report?.intent?.status === 'active'
  return (
    <>
      <Progress />
      {auto && (
        <p className="text-sm text-ink-2" data-prep-install-after>
          {pt('install.autoRun', { script })}
        </p>
      )}
    </>
  )
}

/** 可以运行时：在哪个目录、带什么参数（参数值只在本机草稿里，敏感的不显示） */
function ReadyLine({ entry }: { entry: PrepEntry }) {
  useTranslation(['workspace', 'errors'])
  const mode = useEnvStore((s) => s.env?.project?.workdir?.mode ?? null)
  const target = entry.target
  const argv = 'id' in target ? [] : (target.argv ?? [])
  // 沿用上次成功的参数（#982）：只说个数（值不回前端），旁边一个文字钮「不沿用」——重新按无参数检查，不替用户运行
  const reused = reusedArgCount(entry)
  const args =
    reused > 0
      ? pt('detail.argsReused', { count: reused })
      : argv.length === 0
        ? pt('detail.argsNone')
        : 'argv_sensitive' in target && target.argv_sensitive
          ? pt('detail.argsHidden', { count: argv.length })
          : argv.map((t) => (/[\s"']/.test(t) || t === '' ? JSON.stringify(t) : t)).join(' ')
  return (
    <div className="flex items-baseline gap-3" data-prep-ready-line>
      <p className="min-w-0 flex-1 truncate text-sm text-ink-2">
        {mode && (
          <>
            {pt(WORKDIR_LABEL[mode as WorkdirMode] ?? 'workdir.project_root')}
            {' · '}
          </>
        )}
        <span className={reused > 0 ? undefined : 'font-mono'} data-prep-args-summary>
          {args}
        </span>
      </p>
      {reused > 0 && !('id' in target) && (
        <button
          type="button"
          data-prep-reuse-clear
          disabled={entry.pending !== null}
          className="shrink-0 rounded-xs text-sm text-ink-3 outline-none hover:text-ink-2 focus-visible:focus-ring disabled:opacity-40"
          onClick={() => void useProjectPreparationStore.getState().open(scriptTarget(target.script), { run: false })}
        >
          {pt('btn.clearReuse')}
        </button>
      )}
    </div>
  )
}

function Figures({ report }: { report: PreparationReport | null }) {
  const figures = report?.captured ?? []
  if (!figures.length) return null
  return (
    <div className="flex flex-wrap gap-1.5" data-prep-figures>
      {figures.slice(0, 3).map((d) => (
        <span
          key={d.asset_id}
          className="inline-flex h-7 items-center gap-1.5 rounded-md bg-surface-2 px-2.5 font-mono text-sm text-ink"
        >
          <ChartLine size={ICON_SIZE.sm} className="text-ink-3" />
          {d.stem}
        </span>
      ))}
      {figures.length > 3 && <span className="self-center text-sm text-ink-3">+{figures.length - 3}</span>}
    </div>
  )
}

/**
 * 参数：必填项直接摆出来（脚本写了 help 就随字段显示）；其余参数、原样 token 列表与粘贴命令收在折叠里。
 * 参数 schema 是后端报告给的；没有 schema 时只有「原样参数 / 粘贴命令」（需要参数时默认展开）。
 */
function ArgsBlock({
  script,
  schema,
  expanded,
  rawOpen,
}: {
  script: string
  schema: ScriptArgsSchema | null
  expanded: boolean
  /** 从失败卡的「⋯ → 原样参数」进来：原样参数 / 粘贴命令那一块直接展开 */
  rawOpen?: boolean
}) {
  useTranslation('workspace')
  const visible = schema?.arguments.filter((a) => !a.hidden) ?? []
  const required = visible.filter((a) => a.required === true)
  const optional = visible.length - required.length
  return (
    <div className="flex flex-col gap-1.5" data-prep-args>
      {schema && expanded && required.length > 0 && <ScriptArgsForm script={script} schema={schema} fields="required" />}
      {schema && optional > 0 && (
        <Details data-testid={`argv-optional-${script}`}>
          <Summary className="type-body h-6 gap-1 text-ink-2">
            {pt('card.otherArgs', { count: optional })}
          </Summary>
          <div className="pt-1.5">
            <ScriptArgsForm script={script} schema={schema} fields="optional" />
          </div>
        </Details>
      )}
      <Details data-testid={`argv-raw-${script}`} open={(expanded && !schema) || rawOpen ? true : undefined}>
        <Summary className="type-body h-6 gap-1 text-ink-2">
          {pt('card.rawArgs')}
        </Summary>
        <div className="flex flex-col gap-1 pt-1.5">
          <ArgvTokens script={script} />
          <PasteCommand script={script} />
        </div>
      </Details>
    </div>
  )
}

/** 默认收起的「详情」：脚本、用的是哪一套、运行目录、参数；要装什么；结果的三件事；错误原文与那一次的诊断 */
/** 详情里的弹窗提示：怎么改（把路径 / 答案写进脚本）+ 在哪几行、是哪个调用。标题那一句话已经说了结论，这里只放细节 */
function GuiDialogHint({ payload }: { payload: GuiDialogPayload }) {
  const { file, ask } = dialogKinds(payload)
  return (
    <div className="flex flex-col gap-1.5" data-prep-dialog>
      {file && <p data-prep-dialog-how="file">{pt('dialog.howFile')}</p>}
      {ask && <p data-prep-dialog-how="prompt">{pt('dialog.howAsk')}</p>}
      {payload.calls.map((c, i) => (
        <Row
          key={`${i}:${c.line}:${c.api}`}
          k={pt('dialog.where', { line: c.line })}
          v={<span className="font-mono">{c.api}</span>}
          attr="dialog-call"
        />
      ))}
      {payload.truncated && <p data-prep-dialog-more>{pt('dialog.more')}</p>}
    </div>
  )
}

/**
 * 库模块卡的详情（TVD-Y5JF）：import 了它的脚本一行一个（名字 + 在哪），主按钮之外的那几个各带「运行」。
 * 没找全（预算用完 / 有读不动的）时多一句，说「没找到」不代表没有。
 */
function LibraryEntriesHint({ payload }: { payload: LibraryModulePayload }) {
  const [error, setError] = useState<string | null>(null)
  return (
    <div className="flex flex-col gap-1.5" data-prep-library>
      {payload.entries.map((e, i) => (
        <div key={e.path} className="flex items-baseline justify-between gap-3" data-prep-row="library-entry">
          <span className="min-w-0 flex-1 font-mono text-ink-2" title={e.path}>
            <MiddleEllipsis text={e.open_script} kind="path" title={false} />
          </span>
          {i > 0 && (
            <Button
              variant="ghost"
              size="md"
              className="shrink-0 text-accent"
              data-prep-library-run
              onClick={() => void runEntryScript(e).then((ok) => setError(ok ? null : pt('library.openFailed')))}
            >
              {pt(e.in_project ? 'btn.runEntry' : 'btn.openRunEntry')}
            </Button>
          )}
        </div>
      ))}
      {!payload.complete && <p data-prep-library-partial>{pt('library.partial')}</p>}
      {error && <p>{error}</p>}
    </div>
  )
}

const HISTORY_PROFILES = ['safe', 'native']
const HISTORY_OUTCOMES = ['pending', 'succeeded', 'failed', 'blocked', 'cancelled']
const HISTORY_DECLINED = [
  'project_reopened',
  'superseded',
  'not_desktop_initiated',
  'fallback_disabled',
  'policy_safe_only',
  'not_blocked',
  'cancelled',
  'plan_stale',
  'already_fell_back',
  'native_to_safe',
  'no_new_root_cause',
  'not_runnable',
  'interpreter_changed',
  'plan_unavailable',
  'launch_failed',
  'attempt_cap',
]

/**
 * 「没换」的理由里，纯属内部来源区分、对用户没有可做之事的不进界面：`not_desktop_initiated` 只是说这次不是桌面窗口发起的
 * （浏览器里恒如此），用户能做的在失败卡的主按钮里，不在这一行（新手夜跑 12-20/21：「看不懂这句话，也不知道怎样才算从桌面窗口发起」）。
 */
const QUIET_DECLINED = new Set(['not_desktop_initiated'])
const shownDeclined = (a: PreparationAttempt): string | null => (a.declined && !QUIET_DECLINED.has(a.declined) ? a.declined : null)

/** 闭集码翻成人话；后端以后新增的码（旧前端不认识）原样显示，不丢也不猜 */
const closedText = (set: string[], group: string, code: string): string =>
  set.includes(code) ? pt(`detail.history.${group}.${code}`) : code

/**
 * 运行记录（ADR 0127）：这个会话里每次真实执行尝试——用的是安全运行还是原样运行、怎么收场、本可换却没换的理由。
 * 只在详情里（折叠）；全是后端的闭集码，没有路径 / 参数。只有一次且没有「没换」的理由时不显示（没有可说的）。
 */
/** 两处 glob 命中不同文件、默认用了脚本目录（ADR 0084 修订，2026-12-21）：一行灰字，说明数据从哪读、怎么换；别的情形不出 */
function ProbeTiebreakNote({ report }: { report: PreparationReport | null | undefined }) {
  if (report?.plan?.grant?.implied_by !== 'probe_tiebreak') return null
  return <p data-prep-probe-tiebreak>{pt('detail.probeTiebreak')}</p>
}

function RunHistory({ history }: { history: PreparationAttempt[] }) {
  useTranslation('workspace')
  if (history.length < 2 && !history.some((a) => shownDeclined(a))) return null
  return (
    <div className="flex flex-col gap-1" data-prep-history>
      <span className="text-ink-3">{pt('detail.history.title')}</span>
      {history.map((a, i) => (
        <Row
          key={a.attempt_id}
          k={`${pt('detail.history.attempt', { n: i + 1 })} · ${closedText(HISTORY_PROFILES, 'profile', a.profile)}`}
          v={shownDeclined(a) ? closedText(HISTORY_DECLINED, 'declined', a.declined ?? '') : closedText(HISTORY_OUTCOMES, 'outcome', a.outcome)}
          attr="history"
        />
      ))}
    </div>
  )
}

/**
 * 脚本出错卡「技术详情」里的出错现场：出错行前后各 2 行代码（出错行用 ink 加重、其余 ink-3，不加底色）+ 错误类型 + 位置。
 * 代码片段是用户源码，只在本机界面出现（后端 `error.params.excerpt`；遥测与诊断包不读它）。
 */
function ScriptSite({ entry, card, excerpt, compact = false }: { entry: PrepEntry; card: ScriptErrorCard; excerpt: { n: number; text: string }[] | undefined; compact?: boolean }) {
  const rows = Array.isArray(excerpt) ? excerpt : []
  const width = rows.length ? String(Math.max(...rows.map((r) => r.n))).length : 0
  return (
    <>
      {rows.length > 0 && card.line !== null && (
        <pre
          data-prep-excerpt
          aria-label={pt('scriptError.codeAria')}
          className="max-h-40 overflow-auto rounded-md bg-surface-2 px-2.5 py-2 font-mono text-xs"
        >
          {rows.map((r) => (
            <span key={r.n} data-prep-excerpt-line={r.n === card.line ? 'error' : undefined} className={cn('block whitespace-pre', r.n === card.line ? 'font-medium text-ink' : 'text-ink-3')}>
              {`${String(r.n).padStart(width)} | ${r.text}`}
            </span>
          ))}
        </pre>
      )}
      {!compact && card.exception && <Row k={pt('scriptError.errorType')} v={<span className="font-mono">{card.exception}</span>} attr="exception" />}
      {card.line !== null && (
        <Row k={pt('scriptError.location')} v={pt('scriptError.locationValue', { script: scriptBaseName(entry, true), line: card.line })} attr="location" />
      )}
    </>
  )
}

function SessionDetails({ entry, view, draftRef }: {
  entry: PrepEntry
  view: PrepView
  draftRef: { current: InputDeclarationDraftCheckpoint | null }
}) {
  useTranslation(['workspace', 'errors'])
  const report = entry.report
  const store = useProjectPreparationStore.getState()
  const mode = useEnvStore((s) => s.env?.project?.workdir?.mode ?? null)
  const wdReq = report?.requirements.find((r) => r.kind === 'workdir_choice')
  const dialogReq = report?.requirements.find((r) => r.kind === 'gui_dialog')
  const dialog = dialogReq?.kind === 'gui_dialog' ? dialogReq.payload : null
  const libReq = report?.requirements.find((r) => r.kind === 'library_module')
  const library = libReq?.kind === 'library_module' ? libReq.payload : null
  const prepare = report?.actions.find((a) => a.kind === 'prepare_dependencies')
  const error = report?.result?.error
  // 拒绝码没有文案时不渲染那一行（backendCodeMsg 兜底给空串，原来会摆出一行空白）
  const rejectionText = entry.rejection
    ? formatMessage(backendCodeMsg(entry.rejection.code, entry.rejection.params, ''))
    : ''
  // 没画出来的图为什么：码有 errors:backend.<code> 的人话就说人话，没有就不说（不摆原始码）
  const failedFiguresWhy = [...new Set((report?.failed_figures ?? []).map((f) => f.code).filter((c): c is string => !!c))]
    .filter((c) => i18n.exists(`backend.${c}`, { ns: 'errors' }))
    .map((c) => translate(`backend.${c}`, { ns: 'errors' }))
    .join('')
  const attempt = report?.provider.attempt_id
  const dep = report?.provider.dependency
  const originFacts = originFactsOf(report)
  const fallbackNote = nativeFallbackNote(report ?? null)
  const env = report?.environment
  const overlayLabel = env?.overlay?.label ?? ''
  // 正等用户确认包名时，「没被采用的环境」（含 Python 版本不在支持范围）与「选择渲染环境」是另一件事：先不摆，免得一屏同时有几件要处理
  const notUsed = view.state === 'origin_confirm' ? [] : visibleNotUsed(env?.not_used)
  const primaryAction = view.primary?.kind === 'action' ? view.primary.action : null
  const recheck = primaryAction !== 'recheck' && report?.actions.some((a) => a.kind === 'recheck')
  const target = entry.target
  const argc = 'id' in target ? 0 : (target.argv?.length ?? 0)
  const failed = report?.outcome.kind === 'failed' && report.outcome.reason !== 'dependency_preparation'
  // 错误原文：traceback 的最后一行（脚本自己的异常那一句）优先，没有 traceback（敏感运行 / 老后端）用后端的主文案；
  // 默认只露这一句加最后一帧，完整 traceback 在下面的折叠里可展开 / 复制（P05a）
  const traceback = error?.traceback ?? ''
  const tbLines = traceback.split('\n').map((l) => l.trim()).filter(Boolean)
  const original = error ? String(tbLines[tbLines.length - 1] ?? error.message ?? '') : ''
  // 位置只给用户脚本里的那一帧（按路径判）；Tavotto 内部帧不露出。脚本错误卡已有「位置」行时不重复
  const scriptRel = 'script' in target ? target.script : ''
  const userFrame = scriptRel ? userScriptFrame(traceback, scriptRel) : null
  const errParams = error?.params
  const parseKind = failed && error?.code === 'script_needs_arguments' ? errParams?.parse_kind : undefined
  const prompt = failed && (error?.code === 'script_needs_input' || error?.code === 'script_input_timeout') ? errParams?.prompt : undefined
  return (
    <>
      {dialog && <GuiDialogHint payload={dialog} />}
      {/* 只有一个入口时卡片那句话已经说了它，详情里不重复；多个入口 / 没查全才列（2026-11-15 用户：别堆不必要的信息） */}
      {library && (library.entries.length > 1 || !library.complete) && <LibraryEntriesHint payload={library} />}
      {failed && view.scriptError && (
        <ScriptSite entry={entry} card={view.scriptError} excerpt={undefined} compact />
      )}
      {failed && original && (
        <div data-prep-error={error?.code ?? ''} className="flex flex-col font-mono text-xs text-ink-2">
          {/* 异常句单行显示：太长时保头保尾、中间省略（含句中的长路径），完整原文在 title / 读屏里 */}
          <MiddleEllipsis text={original} tail={24} />
          {userFrame && !view.scriptError && (
            <span>{pt('scriptError.locationValue', { script: userFrame.file.split('/').pop() ?? '', line: userFrame.line })}</span>
          )}
        </div>
      )}
      {parseKind && (
        <Row
          k={pt('detail.parseKind')}
          v={
            ['missing_required', 'invalid_value', 'unknown'].includes(parseKind)
              ? pt(`detail.parseKinds.${parseKind}`)
              : parseKind
          }
          attr="parse-kind"
        />
      )}
      {view.state === 'tex_missing' && error?.code && (
        <p data-prep-tex-why>{translate(`backend.${error.code}`, { ns: 'errors', ...errParams })}</p>
      )}
      {prompt && <Row k={pt('detail.prompt')} v={<span className="font-mono">{prompt}</span>} attr="input-prompt" />}
      {/* 那一次的诊断（T04）：失败尝试的冻结快照，不含路径和参数 */}
      {dep && report?.outcome.reason === 'dependency_preparation' && (
        <TaskDiagnostic key={dep.plan_id} kind="dependency" refId={dep.plan_id} folded={false} />
      )}
      {view.state === 'no_figure' && <p data-prep-nofigure-why>{pt('detail.noFigureWhy')}</p>}
      {view.state === 'no_figure_raster' && (
        <p data-prep-nofigure-raster-why>
          {pt(report?.no_figure_hint?.path ? 'rasterHint.why' : 'rasterHint.whyNoFile')}
        </p>
      )}
      {(report?.failed_figures ?? []).length > 0 && report?.phase === 'partial' && (
        <p data-prep-failed-figures>
          {failedFiguresWhy
            ? pt('detail.failedFiguresWhy', {
                names: listJoin((report?.failed_figures ?? []).map((f) => f.stem)),
                why: failedFiguresWhy,
              })
            : pt('detail.failedFigures', { names: listJoin((report?.failed_figures ?? []).map((f) => f.stem)) })}
        </p>
      )}
      {(report?.unlinked_stems ?? []).length > 0 && finishedWithFigures(report) && (
        <p data-prep-unlinked>{pt('detail.unlinked', { names: listJoin(report.unlinked_stems ?? []) })}</p>
      )}
      {report?.python_change && report.python_change.state === 'done' && (
        <Row
          k={pt('detail.pythonChanged')}
          v={pt('detail.pythonChangedTo', { version: report.python_change.to })}
          attr="python-changed"
        />
      )}
      {!failed && <ProbeTiebreakNote report={report} />}
      {!failed && runAttempts(report).length > 0 && <RunHistory history={runAttempts(report)} />}
      {!failed && report?.target.script && <Row k={pt('detail.script')} v={<MiddleEllipsis text={report.target.script} kind="path" className="font-mono" />} attr="script" />}
      {!failed && env?.kind && (
        <Row
          k={pt('detail.usedBy')}
          v={
            pt(`env.${env.kind}`) +
            (overlayLabel ? ` + ${overlayLabel}` : '') +
            (env.switched && env.replaced ? ` ${pt('env.switched')}` : '')
          }
          attr="environment"
        />
      )}
      {!failed && notUsed.length > 0 && (
        <div className="flex flex-col gap-1" data-prep-env-not-used>
          <span className="text-ink-3">{pt('detail.notUsedTitle')}</span>
          {notUsed.map((r) => (
            <p key={`${r.reason}|${r.label}|${r.root_version ?? ''}`} data-prep-env-not-used-reason={r.reason}>
              {envNotUsedSentence(r)}
            </p>
          ))}
          <Button
            variant="secondary"
            size="sm"
            className="self-start"
            data-prep-open-environment
            onClick={() => useUiStore.getState().setEngineEnvOpen(true)}
          >
            {translate('scripts.openEnvSettings', { ns: 'workspace' })}
          </Button>
        </div>
      )}
      {/* 默认的临时目录（沙盒）不单列一行：是内部落点，不是用户的选择；用户自己选过的目录才显示 */}
      {!failed && mode && mode !== 'sandbox' && !wdReq && <Row k={pt('detail.workdir')} v={pt(WORKDIR_LABEL[mode as WorkdirMode] ?? 'workdir.project_root')} attr="workdir" />}
      {/* 参数已经在上面折叠的「运行参数」里改与看，这一行不再重复（沿用上次的个数是额外信息，照旧说） */}
      {!failed && report?.target.kind === 'script' && (!ARGS_FOLDED.has(view.state) || reusedArgCount(entry) > 0) && (
        <Row
          k={pt('detail.args')}
          v={reusedArgCount(entry) > 0 ? pt('detail.argsReused', { count: reusedArgCount(entry) }) : argc ? pt('detail.argsCount', { count: argc }) : pt('detail.argsNone')}
          attr="args"
        />
      )}
      {/* 「重新检查」与「捕获输入」同一行、贴右缘：展开时内容仍占整宽，按钮留在标题那一行 */}
      {report && (
        <div className={cn('relative', recheck && 'min-h-7 pt-1.5')}>
          <InputDeclarationControls
            pj={entry.pj ?? report.project_id}
            sessionId={report.session_id}
            configRevision={report.config_revision}
            draftRef={draftRef}
            disabled={entry.pending !== null || !report.actions.some((a) => a.kind === 'recheck')}
            draftChanged={draftDiffers(entry.target)}
            onSaved={async () => {
              const current = useProjectPreparationStore.getState().entries[entry.key]
              if (
                !current || current.pj !== entry.pj || current.report?.session_id !== report.session_id ||
                current.pending || !current.report.actions.some((a) => a.kind === 'recheck')
              ) throw new Error('Input declaration recheck is no longer available')
              await useProjectPreparationStore.getState().act(entry.key, 'recheck')
              const next = useProjectPreparationStore.getState().entries[entry.key]
              if (!next || next.pj !== entry.pj || next.connection !== 'ok' || next.rejection) {
                throw new Error('Input declaration recheck did not complete')
              }
            }}
          />
          {recheck && (
            <Button
              variant="secondary"
              size="sm"
              data-prep-secondary="recheck"
              disabled={entry.pending !== null}
              className="absolute right-0 top-0"
              onClick={() => void store.act(entry.key, 'recheck')}
            >
              {pt('btn.recheck')}
            </Button>
          )}
        </div>
      )}
      {wdReq && <p>{pt('workdir.writes')}</p>}
      {wdReq?.kind === 'workdir_choice' && (wdReq.payload?.conflicts.length ?? 0) > 0 && (
        <p>{pt('workdir.conflicts', { files: (wdReq.payload?.conflicts ?? []).join(', ') })}</p>
      )}
      {/* 标题已经点名库、主按钮就是去确认包名时，不再摆「来源暂时无法确定，Tavotto 不会替你安装」那段（与「确认后安装」互相打架；每个库的原因在确认框的详情里） */}
      {originFacts && view.sentence.key !== 'originConfirmNamed' && <OriginReasonCounts facts={originFacts} />}
      {prepare && (prepare.impact.installs?.length ?? 0) > 0 && (
        <Row k={pt('detail.installs')} v={(prepare.impact.installs ?? []).join(', ')} attr="installs" />
      )}
      {prepare && (
        <Row
          k={pt('detail.installTo')}
          v={pt(prepare.impact.modifies_user_environment ? 'install.toUserLong' : 'install.managedPlace', { product: PRODUCT_NAME })}
          attr="install-to"
        />
      )}
      {prepare?.impact.private_python?.origin === 'download' && (
        <p>{pt('install.download', { mb: Math.max(1, Math.round(prepare.impact.private_python.download_bytes / 1048576)) })}</p>
      )}
      {fallbackNote && (
        <p data-prep-native-fallback>
          {pt(fallbackNote.noWriteback ? 'detail.nativeFallbackNoWriteback' : 'detail.nativeFallback')}
        </p>
      )}
      {!failed && report?.facts && <Facts report={report} />}
      {rejectionText && <p data-prep-rejection={entry.rejection?.code}>{rejectionText}</p>}
      {entry.failure && (
        <p className="text-danger">
          {formatMessage(backendCodeMsg(entry.failure.code, entry.failure.params, entry.failure.message))}
        </p>
      )}
      {failed && (traceback && tbLines.length > 1 || attempt) && (
        <Details data-prep-traceback>
          <Summary className="type-meta">{pt('detail.errorFull')}</Summary>
          <div className="mt-1.5 flex flex-col gap-1.5">
            {traceback && tbLines.length > 1 && (
              <>
                {/* 「复制」住在原文块的右上角：它只管这一块，不再与下面的按钮竖着排成一列 */}
                <div className="relative">
                  <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-md bg-surface-2 py-2 pl-2.5 pr-9 font-mono text-xs text-ink-2">
                    {displayTraceback(traceback)}
                  </pre>
                  <CopyButton text={traceback} appearance="icon" className="absolute right-1 top-1" />
                </div>
                {error?.traceback_truncated && <p className="type-caption">{pt('detail.errorTruncated')}</p>}
              </>
            )}
            {/* 那一次的诊断（T04）与发送问题反馈：给排查用的，收在「技术信息」末尾；快照内容不变 */}
            {attempt && <TaskDiagnostic key={attempt} kind="preparation" refId={attempt} folded={false} />}
          </div>
        </Details>
      )}
    </>
  )
}

/** 执行结束 / 捕获到图：两件事分开说（`null` = 不适用，不说） */
function Facts({ report }: { report: PreparationReport }) {
  const { execution_finished: finished, figure_captured: captured } = report.facts
  if (finished === null && captured === null) return null
  return (
    <ul className="flex flex-col gap-0.5" data-prep-facts>
      {finished !== null && (
        <li data-fact="execution_finished" data-value={String(finished)}>
          {pt(finished ? 'fact.finished' : 'fact.notFinished')}
        </li>
      )}
      {captured !== null && (
        <li data-fact="figure_captured" data-value={String(captured)}>
          {pt(captured ? 'fact.captured' : 'fact.notCaptured')}
        </li>
      )}
    </ul>
  )
}

/* ------------------------------------------------------------------ 运行中回答问题 */

/** 只留最近几行输出：提示所在的那一行加粗（菜单通常就在最后几行） */
const TAIL_LINES = 4

/**
 * 正在等的那一问：卡片展示期间认领展示面，原对话框让开；卸载（缩成角标 / 收起 / 问题答完 / 换了一问）就放手。
 * 只在队首就是报告里的那一问时才认领——同一请求只有一个展示面，别的脚本的问照旧由原对话框展示。
 */
function EmbeddedInput({ requestId, answer }: { requestId: string; answer: ScriptInputAnswer }) {
  useTranslation('dialogs')
  const { head, value, setValue, busy, error } = answer
  const mine = head?.id === requestId
  useEffect(() => {
    if (!mine) return
    useScriptInputStore.getState().claimPresentation(SURFACE)
    return () => useScriptInputStore.getState().releasePresentation(SURFACE)
  }, [mine])
  if (!mine || !head) return null
  const secret = isSecret(head)
  // 输出片段常以提示本身结尾（input() 把提示写进 stdout）：去掉那一截，提示只在下面加粗说一次
  let out = (head.stdout_tail ?? '').replace(/\s+$/, '')
  const prompt = (head.prompt ?? '').trim()
  if (prompt && out.endsWith(prompt)) out = out.slice(0, -prompt.length).replace(/\s+$/, '')
  const lines = out ? out.split('\n') : []
  const tail = lines.slice(-TAIL_LINES).join('\n')
  const suggestion = !secret && head.suggestion ? head.suggestion : null
  const si = (key: string, v?: Record<string, unknown>) => translate(`scriptInput.${key}`, { ns: 'dialogs', ...v })
  return (
    <form
      className="flex flex-col gap-2"
      data-prep-input
      onSubmit={(e) => {
        e.preventDefault()
        answer.submit()
      }}
    >
      {/* 读取没有新提示（readline / read）：上面那段是脚本已有的输出，标出来，别让它看着像又问了一遍 */}
      {!secret && !head.prompt && tail && (
        <h3 className="type-section" data-script-input-output-label="">
          {si('outputLabel')}
        </h3>
      )}
      {!secret && (head.stdout_tail || head.prompt) && (
        <pre
          data-script-input-output=""
          className="whitespace-pre-wrap break-words rounded-md bg-surface-2 px-3 py-2.5 font-mono text-sm text-ink-2"
        >
          {tail || null}
          {head.prompt && (
            <>
              {tail ? '\n' : null}
              <b className="font-medium text-ink" data-script-input-prompt="">
                {head.prompt}
              </b>
            </>
          )}
        </pre>
      )}
      <TextInput
        autoFocus
        align="left"
        aria-label={secret ? pt('card.secretAria') : head.prompt || pt('card.answerAria')}
        type={secret ? 'password' : 'text'}
        autoComplete={secret ? 'off' : undefined}
        spellCheck={secret ? false : undefined}
        value={value}
        disabled={busy}
        data-script-input-answer=""
        onChange={(e) => setValue(e.target.value)}
      />
      <p className="text-sm text-ink-3" data-script-input-note>
        {suggestion !== null ? (
          <span data-script-input-suggestion="">{suggestionText(head, suggestion)}</span>
        ) : secret ? (
          pt('card.secretNote')
        ) : head.native ? null : (
          pt('card.rememberNote')
        )}
      </p>
      {error && (
        <p role="alert" className="text-sm text-danger">
          {si('failed', { error })}
        </p>
      )}
    </form>
  )
}

/** 「全部输出」：脚本到目前为止的输出（卡片主区只留最后几行） */
function InputOutput() {
  const head = useScriptInputStore((s) => s.queue[0] ?? null)
  if (!head?.stdout_tail || isSecret(head)) return <p className="text-ink-3">{pt('card.noOutput')}</p>
  return (
    <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-sm text-ink-2" data-prep-full-output>
      {head.stdout_tail}
    </pre>
  )
}

/** ⋯：结束输入（EOF）/ 停止脚本——不常用的两个出口 */
function InputMore({ answer }: { answer: ScriptInputAnswer }) {
  return (
    <Menu
      align="end"
      trigger={
        <IconButton iconSize="sm" label={pt('card.more')} data-prep-more className="text-ink-3">
          <Ellipsis size={ICON_SIZE.sm} />
        </IconButton>
      }
    >
      <MenuItem onSelect={answer.eof} disabled={answer.busy} data-prep-eof>
        {pt('card.endInput')}
      </MenuItem>
      <MenuItem onSelect={answer.stop} disabled={answer.busy} danger data-prep-stop-script>
        {pt('card.stopScript')}
      </MenuItem>
    </Menu>
  )
}

function AnswerButton({ answer }: { answer: ScriptInputAnswer }) {
  if (!answer.head) return null
  return (
    <Button
      variant="primary"
      size="md"
      loading={answer.busy}
      data-prep-primary="answer"
      data-script-input-submit=""
      onClick={answer.submit}
    >
      {pt('btn.answer')}
    </Button>
  )
}

