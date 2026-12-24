import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowDown,
  ArrowUp,
  CaseSensitive,
  ChartLine,
  ChevronDown,
  FileCodeCorner,
  Image as ImageIcon,
  LayoutGrid,
  LayoutList,
  Minus,
  MoveHorizontal,
  Paperclip,
  Shapes,
  Square,
  Type,
  type IconComponent,
} from '@/components/ui/icons'
import { describeRequestFailure } from '@/lib/noticeText'
import { ICON_SIZE } from '@/components/ui/Icon'
import {
  agentById,
  effectiveAgent,
  effectiveConnection,
  hasConnectionView,
  hasUsableAi,
  readyConnections,
  usableAgents,
  type AiAgentCaps,
  type AiAgentId,
  type ManifestElement,
} from '@/lib/api'
import { PRO_NAME } from '@/lib/brand'
import { cn } from '@/lib/utils'
import { formatMessage, msg, t as translate } from '@/i18n'
import { DURATION, usePresence } from '@/lib/motion'
import { engineLabel } from '@/components/inspector/roles/registry'
import { ApiError, type AiVendor, type ChangePlanOptionRef } from '@/lib/api'
import { useSiwcLogin } from '@/components/settings/connectAi/useSiwcLogin'
import { hostedAiName, hostedFailureMessage, hostedFailureOfError, hostedOwnKeyLabel, isWaitReason, type HostedFailure } from '@/lib/hostedAi'
import { refreshProjectNow } from '@/store/liveSync'
import { useAgentConfirmStore } from '@/store/agentConfirmStore'
import { AiLedgerError, connectionInfo, effortsForModel, isDataFigureSession, isOpenSession, isSessionOf, modelDetail, resolveEffort, ProjectChangedError, submissionBlocks, useAiStore, type AiScope, type AiSession } from '@/store/aiStore'
import { deferWhileWindowHeld } from '@/store/documentRestore'
import { useDocumentStore } from '@/store/documentStore'
import { attachTargetKey, useAiAttachStore, type AddSummary, type AttachItem } from '@/store/aiAttachStore'
import { AttachPreviewCard } from './AttachCards'
import { findSightedChoice, modelSeesNothing } from '@/lib/aiVision'
import { ATTACH_MAX, prepareAttachment, sniffImageMime } from '@/lib/aiAttachments'
import { cp, effectiveStatus } from '@/components/changePlan/changePlanModel'
import { dropZoneClass } from '../ui/dropZone'
import { usePanelDisplayManifest } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { askConfirm, useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'
import { Button, IconButton } from '../ui/Button'
import { EmptyState } from '../ui/EmptyState'
import { ThinkingOrb } from '../ui/ThinkingOrb'
import { Reveal } from '../ui/Field'
import { fitTextAreaHeight } from '../ui/Input'
import { Menu, MenuRadioGroup, MenuRadioItem } from '../ui/Menu'
import { Notice } from '../ui/Notice'
import { Popover } from '../ui/Popover'
import { Segmented } from '../ui/Segmented'
import { MiddleEllipsis } from '../ui/MiddleEllipsis'
import { Tip } from '../ui/Tooltip'
import { TaskHistory, TaskHistoryPopover } from './TaskHistory'
import { BrandLogo } from '@/components/settings/BrandLogo'
import { requestConnectAi } from '@/store/connectAiStore'
import { openMechanismDraw, useMechanismAccess, useMechanismDrawStore } from '@/store/mechanismDrawStore'
import { ConnectionModelList, FamilyIcon, ModelPicker, modelLabel } from './ModelPicker'
import { INSTRUCTION_MAX_BYTES } from '@/lib/aiDraft'
import { aiDataChatRoute, deleteAiDraftIf, importDataFile } from '@/lib/api'
import { currentProjectId } from '@/lib/session'
import { appendMentions, insertMention, matchFiles, mentionAt, namedDataFiles } from '@/lib/dataMention'
import { useDataChatStore } from '@/store/dataChatStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { holdAssistantTabForNextSelection } from '@/hooks/useSelectionRouting'
import { useAiDraft } from './useAiDraft'
import { Turn } from './Transcript'
import { ChangePlanDialog } from '../changePlan/ChangePlanDialog'
import { ChangePlanTurn, useLatestReadyKey, usePanelPlanEntries } from '../changePlan/ChangePlanTranscript'
import { useHasChangePlans } from '../changePlan/usePlanFigure'
import { assistantUsesPlan, MAX_ASSISTANT_INSTRUCTION } from '@/lib/assistantPlanRoute'
import { vectorSelectionOf } from '@/lib/vectorEdit'
import { canvasTargetOf } from '@/lib/layoutArrange'
import { useLayoutArrangeStore } from '@/store/layoutArrangeStore'
import { LayoutArrangeTurn } from '../changePlan/LayoutArrangeTurn'
import { runVectorEdit, setVectorAssistantHold } from '@/store/vectorPlanActions'
import { changePlanEnabled } from '@/lib/changePlanSwitch'
import { previousTurnOf } from '@/lib/previousTurn'
import { useAssetStore } from '@/store/assetStore'
import { engineTransport } from '@/lib/engineTransport'
import { canSupplement, isFallthrough, relayOpenNow, sourceOf, useChangePlanStore } from '@/store/changePlanStore'
import { DataChatThread, useHasDataChat } from './DataChatThread'
import { useElasticComposerEdge } from './ElasticComposerEdge'

export { TaskHistory }

/** 右栏标签名与图标：tab bar 引用这里，改名只改这一处 */
export const assistantTabLabel = () => translate('tabLabel', { ns: 'ai' })
export const ASSISTANT_TAB_ICON = FileCodeCorner

/** 本面板的文案都在 ai 命名空间下 */
const ai = (key: string, values?: Record<string, unknown>) =>
  translate(key, { ns: 'ai', ...(values ?? {}) })

/** 发送失败 → 「一句原因」+「详情」（HTTP 状态 / 后端 detail / 诊断引用折叠在说明条的详情里） */
const sendFailure = (e: unknown) => {
  const { reason, detail } = describeRequestFailure(e, ai('panel.sendFailedReason'))
  const code = e instanceof ApiError && typeof e.body?.code === 'string' ? e.body.code : null
  // 「Tavotto Agent」（内置 AI）没能开任务：不是红色的失败，是一句安静的话 + 两条路（见下面的 Notice）
  const hosted = hostedFailureOfError(e)
  return { text: hosted ? formatMessage(hostedFailureMessage(hosted)) : reason, detail: hosted ? null : detail, code, hosted }
}

/**
 * 贴底跟随的松弛量：离底部这么近仍算「看着最新内容」。滚轮一格通常 ≥ 40px，
 * 用户真往上翻时一步就超过它；小于它的偏差只是子像素 / 滚动条尾巴。
 */
const STICK_SLACK = 24

/**
 * 一次发送的来源：`composer` = 输入框里的草稿（发之前要先把草稿写成功、记戳；被接受后草稿才清得掉）；
 * `history` = 历史会话里的原话（气泡「重新发送」/ 失败会话的「重试」），**不碰草稿**。
 */
type SendSource = 'composer' | 'history'
type SendRequest =
  // `decided`：去处已经定了是改当前的（模型判过的），不再按规则分流
  | { source: 'composer'; pinned?: SendTarget; decided?: 'edit' }
  // `fromOption`：点了回答里带缩略图的方案（ADR 0245）——后端照那个方案存档的改动出方案卡，不再问模型
  | { source: 'history'; text: string; pinned?: SendTarget; fromOption?: ChangePlanOptionRef }

/** 一次发送钉住的目标：作用范围 + 元素上下文（整张图时 gid / label 为空） */
type SendTarget = { scope: AiScope; gid: string | null; label: string | null; target: string }

/** 一轮会话发起时的目标：会话里存着 scope / gid / target，元素名就是 target（整张图时没有元素） */
const targetOf = (s: AiSession): SendTarget => ({
  scope: s.scope,
  gid: s.gid,
  label: s.gid ? s.target : null,
  target: s.target,
})
/** 输入框最多长到几行，再多在框内滚动 */
const COMPOSER_MAX_ROWS = 8
/** 空态里最多摆几条可点的示例提示（2026-10-07 设计审计 §6.7） */
const EXAMPLE_COUNT = 3

const SCOPE_VALUES: AiScope[] = ['element', 'axes', 'figure']

const scopeItems = () =>
  SCOPE_VALUES.map((value) => ({ value, label: ai(`scope.${value}`) }))

const scopeLabel = (scope: AiScope) => ai(`scope.${scope}`)

/**
 * 按目标类型给的起手式：点一下填进输入框，改完再发。
 *
 * **分组留在代码里（那是逻辑），文案在 `ai:chip.<id>`（那是文案）**。
 * 以前整组存成 JSON 数组，提取器每次都要把数组原样重写一遍，`--ci` 永远红；
 * 拆成一条一个 key 之后，漏翻某一条也能被 key 集合对比抓到。
 */
const CHIP_IDS: Record<string, string[]> = {
  figure: ['unifyFont', 'unifyLineWidth', 'checkMinFontSize', 'improveSpacing'],
  axes: ['unifyAxisFont', 'adjustPadding', 'fixLegendOverlap', 'unifyTickFormat'],
  image: ['changeColormap', 'increaseContrast', 'unifyColorScale'],
  text: ['adjustFontSize', 'switchToTimes', 'avoidOverlap'],
  legend: ['moveLegend', 'shrinkLegendFont', 'legendTwoColumns'],
  series: ['thickenLines', 'distinguishablePalette', 'adjustMarkerSize'],
}

/** 起手式的前置小图标（§6.5）：只是「这条改哪类东西」的视觉提示，按改动对象分 */
const CHIP_ICON: Record<string, IconComponent> = {
  unifyFont: Type,
  unifyAxisFont: Type,
  adjustFontSize: Type,
  switchToTimes: Type,
  shrinkLegendFont: Type,
  checkMinFontSize: CaseSensitive,
  unifyTickFormat: CaseSensitive,
  unifyLineWidth: Minus,
  thickenLines: Minus,
  improveSpacing: MoveHorizontal,
  adjustPadding: MoveHorizontal,
  avoidOverlap: MoveHorizontal,
  fixLegendOverlap: LayoutList,
  moveLegend: LayoutList,
  legendTwoColumns: LayoutList,
  changeColormap: ImageIcon,
  increaseContrast: ImageIcon,
  unifyColorScale: ImageIcon,
  distinguishablePalette: ChartLine,
  adjustMarkerSize: ChartLine,
}

interface Chip {
  id: string
  label: string
  Icon: IconComponent
}

const chips = (kind: string): Chip[] =>
  (CHIP_IDS[kind] ?? []).map((id) => ({
    id,
    label: translate(`chip.${id}`, { ns: 'ai' }),
    Icon: CHIP_ICON[id] ?? LayoutGrid,
  }))

function chipsFor(scope: AiScope, element: ManifestElement | null, hasAxes: boolean): Chip[] {
  if (scope === 'figure') return chips('figure')
  if (scope === 'axes') return chips('axes')
  switch (element?.role) {
    case 'image':
    case 'colorbar':
      return chips('image')
    case 'text':
    case 'title':
    case 'axis_label':
    case 'ticklabel':
      return chips('text')
    case 'legend':
      return chips('legend')
    case 'line':
    case 'scatter':
    case 'bar':
    case 'bar_series':
    case 'errorbar':
    case 'fill':
      return chips('series')
    default:
      return hasAxes ? chips('axes') : chips('figure')
  }
}

/** 画布上可交给助手改的图（有脚本来源的面板） */
function useEditablePanels(): PanelObject[] {
  const objects = useDocumentStore((s) => s.doc.objects)
  return useMemo(
    () => objects.filter((o): o is PanelObject => o.type === 'panel' && !!(o as PanelObject).script),
    [objects],
  )
}

/**
 * 当前作用的目标面板：优先图内编辑中的，其次单选的 script 面板；
 * 什么都没选、画布上又恰好只有一张可编辑的图（单图编辑）时，它就是目标（只定助手的目标，不动画布选区）。
 */
function useTargetPanel(): PanelObject | null {
  const objects = useDocumentStore((s) => s.doc.objects)
  const editable = useEditablePanels()
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  const ids = useSelectionStore((s) => s.ids)
  const byId = (id: string | null) =>
    objects.find((o) => o.id === id && o.type === 'panel') as PanelObject | undefined
  const target = byId(elementPanelId) ?? (ids.length === 1 ? byId(ids[0]) : undefined)
  if (target) return target.script ? target : null
  return ids.length === 0 && elementPanelId == null && editable.length === 1 ? editable[0] : null
}

/**
 * 目标三段式：面板 / 子图 / 元素。
 * gid 约定见 engine/manifest.py：`axes_<i>` 是子图本体，`axes_<i>.xxx` 是它的
 * 子元素，`fig.xxx` 与 `figure` 属于整图。
 */
function useAssistantTarget() {
  const panel = useTargetPanel()
  const selectedGid = useUiStore((s) => s.selectedGids.at(-1) ?? null)
  const elements = usePanelDisplayManifest(panel)?.elements ?? null

  return useMemo(() => {
    const find = (gid: string | null) =>
      gid ? (elements?.find((e) => e.gid === gid) ?? null) : null
    const picked = find(selectedGid)
    const axesGid = selectedGid?.startsWith('axes_') ? selectedGid.split('.')[0] : null
    const axes = find(axesGid)
    // 选中的就是子图本体（或整图）时，不算「当前元素」
    const element = picked && picked.gid !== 'figure' && picked.gid !== axesGid ? picked : null
    return { panel, element, axes }
  }, [panel, selectedGid, elements])
}

/**
 * 「这一刻真的会派给谁、用哪个模型、哪档推理强度」——弹层（详情）与输入框工具行的两颗胶囊（摘要）
 * 读同一份，不各算一遍。首选那个暂时不可用时用第一个可用的，**但不改用户存着的首选值**；
 * 模型 / 强度选项完全由该 Agent 自己声明的能力决定，不在前端列第二份名单。
 */
function useAgentChoice() {
  const agent = useAiStore((s) => s.agent)
  const caps = useAiStore((s) => s.caps)
  const models = useAiStore((s) => s.models)
  const efforts = useAiStore((s) => s.efforts)
  const connection = useAiStore((s) => s.connection)
  // 「连接 AI」视图（后端给了 connections）：按连接选；老后端退回按执行器选
  const view = hasConnectionView(caps)
  const conns = view ? readyConnections(caps) : []
  const activeConn = view ? effectiveConnection(connection, caps) : null
  const usable = view ? [] : usableAgents(caps)
  const active = activeConn ? activeConn.id : view ? null : effectiveAgent(agent, caps)
  const cur = activeConn ? connectionInfo(activeConn) : agentById(caps, active)
  const model = (active && models[active]) ?? cur?.default_model ?? ''
  // 档位清单、当前档都跟着**型号**走：型号自己声明了就用它的，切型号时记着的档位不被
  // 新型号支持就回落到新型号的默认档；永远不产出清单外的值
  const effortList: string[] = effortsForModel(cur, model)
  const effort = resolveEffort(cur, model, active ? efforts[active] : undefined)
  const effortIndex = Math.max(0, effortList.indexOf(effort))
  return { caps, usable, conns, activeConn, active, cur, model, effortList, effortIndex }
}

// 矢量编辑方案应用后选区会变（删了的对象退出选区）：让右栏停在助手页签，卡片上的「已应用」看得见
setVectorAssistantHold(holdAssistantTabForNextSelection)

/**
 * 以 aiStore 的项目代际为 key 重挂：切项目时草稿、错误提示、打开着的历史视图这些组件内状态
 * 跟着换代，不把 A 的东西留在 B 的面板里（#589）。
 */
export function AssistantPanel() {
  const generation = useAiStore((s) => s.generation)
  return <AssistantPanelBody key={generation} />
}

/** 没有目标时的空态；画布上有多张可编辑的图就列出名字，点一下选中那张 */
function NoPanelState({ canvas = false }: { canvas?: boolean }) {
  useTranslation('ai')
  const editable = useEditablePanels()
  // 能从数据出图时（输入框此刻就收这句话）：空态顺带说一句「或者直接说想从数据里看什么」
  if (editable.length < 2) return <EmptyState art="select" title={ai('panel.noPanelTitle')} />
  return (
    <div data-ai-no-panel className="flex min-h-full flex-col items-center justify-center pb-4">
      <div className="w-full">
        {/* 目标是整张画布时（输入框已可用）：同一个空态，标题多说一句整张画布也可以直接说；按名字点选单张图照旧 */}
        <EmptyState art="select" title={ai(canvas ? 'panel.canvasTitle' : 'panel.noPanelTitle')} />
      </div>
      <div className="-mt-4 flex w-full max-w-[17rem] flex-col gap-1.5">
        {editable.map((p) => (
          <button
            key={p.id}
            type="button"
            data-ai-pick-panel={p.id}
            onClick={() => {
              holdAssistantTabForNextSelection()
              useSelectionStore.getState().set([p.id])
            }}
            className={cn(
              'flex min-h-8 items-center rounded-md bg-surface px-3 py-1.5 text-left text-base text-ink-2',
              'inset-ring inset-ring-border outline-none transition-colors duration-fast',
              'hover:bg-surface-hover hover:text-ink focus-visible:focus-ring',
            )}
          >
            <MiddleEllipsis text={p.name ?? p.fileId} className="min-w-0" />
          </button>
        ))}
      </div>
    </div>
  )
}

const NO_TARGET: ReturnType<typeof useAssistantTarget> = { panel: null, element: null, axes: null }

/** 输入框工具行里的「绘制机理图」：唯一的入口，只有能用的人看得到。点一下开始，再点一下退出 */
function DrawButton({ drawing, access }: { drawing: boolean; access: ReturnType<typeof useMechanismAccess> }) {
  useTranslation('ai')
  if (access === 'hidden') return null
  const label = access === 'early' ? ai('draw.entryEarly', { pro: PRO_NAME }) : ai('draw.entry')
  return (
    <Tip label={label}>
      <button
        type="button"
        data-ai-draw-entry={access}
        aria-label={label}
        aria-pressed={drawing}
        onClick={() => (drawing ? useMechanismDrawStore.getState().set(false) : openMechanismDraw())}
        className={cn(
          'grid size-[26px] shrink-0 place-items-center rounded-sm border-0 outline-none transition-colors duration-fast focus-visible:focus-ring',
          drawing ? 'bg-accent-subtle text-accent' : 'bg-transparent text-ink-2 hover:bg-surface-hover hover:text-ink',
        )}
      >
        <Shapes size={ICON_SIZE.sm} aria-hidden />
      </button>
    </Tip>
  )
}

/** 画布上的矢量对象到这么多 = 一张画好的图；与后端 `changeplan.REVISE_FROM` 同源 */
const REVISE_FROM = 40
/** 正开着「绘制机理图」时到这么多就是改这张图；同 `changeplan.REVISE_FROM_DRAWN` */
const REVISE_FROM_DRAWN = 5

function AssistantPanelBody() {
  useTranslation('ai')
  const sessions = useAiStore((s) => s.sessions)
  const storedScope = useAiStore((s) => s.scope)
  const target = useAssistantTarget()
  // 正在绘制机理图：不对着任何一张图（画布上只有一张图时平常会自动对准它）；选中了别的东西 = 用户转去改它了，退出
  const drawAccess = useMechanismAccess()
  const drawing = useMechanismDrawStore((s) => s.active) && drawAccess !== 'hidden'
  const { panel, element, axes } = drawing ? NO_TARGET : target
  const caps = useAiStore((s) => s.caps)
  // 草稿绑定「项目 × 面板文件」，右栏切页签 / 刷新之后还在（ADR 0132；落盘只是缓存）
  const {
    prompt,
    setPrompt,
    restored,
    tooLarge,
    clearIfUnchanged,
    draftSnapshot,
    draftSeq,
    project: claimedProject,
    ledgerState,
    retryLedger,
    reconcileNow,
    restoreBlockers,
    draftLoading,
    draftStalled,
    draftReplaced,
  } = useAiDraft(panel)
  // 发送从「取草稿快照」到 start 返回是异步的：这一段里再点 / ⌘↵ 不许开第二次发送
  const sendInFlight = useRef(false)
  // 参考图（ADR 0175）：与草稿同一把键，只活在页面内存里；图一加进来就传后端暂存，发送时只带暂存 id
  const refKey = attachTargetKey(claimedProject, panel?.fileId ?? null)
  const refItems = useAiAttachStore((s) => s.byTarget[refKey]) ?? NO_REFS
  const [dropping, setDropping] = useState(false)
  const addRefFiles = (files: File[]) => {
    if (!panel || files.length === 0) return
    void useAiAttachStore
      .getState()
      .add(refKey, claimedProject, files)
      .then((r) => noteRefAdd(r))
  }
  const vrefSeq = useRef(0)
  /** 矢量助手收参考图：只取第一张图片（其余的、非图片的一律不收）；已有一张就换成新的并说一句。读不了的说一句、不改现有的 */
  const addVectorRef = (files: File[]) => {
    if (!vectorAssistantOn || files.length === 0) return
    const ticket = ++vrefSeq.current
    void (async () => {
      // 按**文件头**认位图（PNG / JPEG / WebP），不信 `File.type`（拖入 / 粘贴的 MIME 可能是空的）；GIF / SVG / PDF / 其它文件不收
      const rasters: File[] = []
      for (const f of files) if (await isReferenceRaster(f)) rasters.push(f)
      const image = rasters[0]
      if (!image) return
      let got: { b64: string; item: AttachItem } | null = null
      try {
        const prepared = await prepareAttachment(image)
        if (prepared.ok && prepared.item.kind === 'image') {
          const p = prepared.item
          got = { b64: await blobToBase64(p.blob), item: { key: `vref${ticket}`, kind: 'image', name: p.name, ext: p.ext, size: p.size, thumb: p.thumb, status: 'ready' } }
        }
      } catch {
        got = null
      }
      if (ticket !== vrefSeq.current) return // 途中又加了一张：以后加的那张为准
      if (!got) {
        setVrefNote('unreadable')
        return
      }
      // 换图（原来就有一张），或这次拖进来不止一张：只参照一张，说一句
      setVrefNote(vref || rasters.length > 1 ? 'replaced' : null)
      setVref(got)
    })()
  }
  const sendRef = useRef<(req?: SendRequest) => Promise<void>>(async () => {})
  const retrySessionRef = useRef<(t: AiSession) => Promise<void>>(async () => {})
  const [error, setError] = useState<{
    text: string
    /** 读得懂的原因之外的技术细节（进「详情」折叠，`describeRequestFailure`） */
    detail: string | null
    /** 后端的稳定 code：`ai_panel_file_missing` 时主按钮换成「刷新项目」（重发只会再 404 一次） */
    code?: string | null
    /** `ai_hosted_unavailable`：内置 AI 没能开任务的闭集原因（有它时这条通知是中性的、给「改用我自己的 Key」） */
    hosted?: HostedFailure | null
    prompt: string
    target: SendTarget
    panelId: string
    /** 失败的那次发送的**来源**（重试要知道原始来源，不能靠「有没有 override」猜） */
    source: SendSource
    /** 失败时输入框的本地版本号：重试时没变 = 输入框自那以后没改过 */
    draftSeq: number
  } | null>(null)
  // 已点发送、后端还没给会话 id 的提交活在 store 里：面板卸载重挂（切页签）它还在，
  // 「在路上 / 已发出未确认 / 后端没收到」三态都从它派生
  const submissions = useAiStore((s) => s.submissions)
  const submission = panel
    ? Object.values(submissions).find(
        (x) => x.project === claimedProject && submissionBlocks(x, panel.fileId, panel.script),
      )
    : undefined
  const docObjects = useDocumentStore((s) => s.doc.objects)
  // 画布矢量对象（文字 / 箭头 / 形状 / 路径）：没有目标图、选区里有它们时，助手改的就是它们（ADR 0212 第 6 期）。
  // 有目标图（含图内编辑中）的指令照旧；开关关着 / 内嵌画布没有后端事务，这条路不开
  const selectedIds = useSelectionStore((s) => s.ids)
  const vectorSel = useMemo(() => (panel || drawing ? [] : vectorSelectionOf(docObjects, selectedIds)), [panel, drawing, docObjects, selectedIds])
  const connectionId = useAiStore((s) => s.connection)
  const vectorCount = useMemo(() => vectorSelectionOf(docObjects, docObjects.map((o) => o.id)).length, [docObjects])
  useEffect(() => {
    if (selectedIds.length > 0) useMechanismDrawStore.getState().set(false)
  }, [selectedIds])
  // 矢量助手可用（开关开着、不是内嵌画布）：空选区时也认「拖入 / 选一张图」——附上图就进矢量助手（参考图复刻，ADR 0223 §四）
  const vectorAssistantOn = !panel && changePlanEnabled(caps) && !engineTransport()
  const [vprompt, setVprompt] = useState('')
  // 矢量助手的参考图：**只认一张**，只活在页面内存里（不走 ADR 0175 的暂存端点——那条会落盘）；发送时随这一次请求带过去，发完就丢
  const [vref, setVref] = useState<{ b64: string; item: AttachItem } | null>(null)
  const [vrefNote, setVrefNote] = useState<'replaced' | 'unreadable' | null>(null)
  // 有目标图（含回落到画布上唯一的可编辑面板）时就是脚本改图：留着的参考图不让 `vmode` 为真——输入框显示的与 `send()` 走的必须是同一个分支
  // 整张画布（ADR 0235）：没有目标图、没选矢量对象、没附参考图，选中 ≥ 2 张可编辑的图（或没选而画布上有 ≥ 2 张）——判据在 `lib/layoutArrange.canvasTargetOf`
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  const canvasTarget = useMemo(
    () =>
      canvasTargetOf({
        objects: docObjects,
        selectedIds,
        elementPanelId,
        vectorSelCount: vectorSel.length,
        panelResolved: !!panel,
        embedded: !!engineTransport(),
        enabled: changePlanEnabled(caps),
        hasRef: !!vref || drawing,
      }),
    [docObjects, selectedIds, elementPanelId, vectorSel.length, panel, caps, vref, drawing],
  )
  const cmode = !panel && !!canvasTarget
  // 画布上就是一张画好的机理图、什么都没选：直接说就是改这张图（ADR 0223 修订 2026-12-24；后端 `changeplan.REVISE_FROM` 同一个数）
  const figureMode =
    !panel && !drawing && !cmode && drawAccess !== 'hidden' && selectedIds.length === 0 && effectiveConnection(connectionId, caps)?.hosted !== true && vectorCount >= REVISE_FROM
  const vmode = (vectorSel.length > 0 || drawing || figureMode || (!panel && !!vref)) && changePlanEnabled(caps) && !engineTransport()
  const [cprompt, setCprompt] = useState('')
  const arrangeTurns = useLayoutArrangeStore((s) => s.turns)
  const arrangeOrder = useLayoutArrangeStore((s) => s.order)
  const arrangeDocId = useDocumentStore((s) => s.documentId)
  const arrangeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const canvasTurns = useMemo(
    () => (panel ? [] : arrangeOrder.map((k) => arrangeTurns[k]).filter((t) => t && t.documentId === arrangeDocId && t.canvasId === arrangeCanvasId)),
    [panel, arrangeOrder, arrangeTurns, arrangeDocId, arrangeCanvasId],
  )
  const arrangeBusy = canvasTurns.some((t) => t.status === 'generating')
  // 发起这条请求的图已不在画布上（删了 / 换了图）：仍要显示、仍能查询结果，只是说明一句来源不在了
  const sourceGone =
    !!submission && !docObjects.some((o) => o.type === 'panel' && (o as PanelObject).fileId === submission.fileId)
  const sending = submission?.phase === 'sending'
  // 面板挂载（刷新、切页签回来、A→B→A 回切时按代际重挂）：把后端仍在跑的会话接回来
  useEffect(() => {
    void useAiStore.getState().restoreRunning()
  }, [])
  const [checkNote, setCheckNote] = useState<'unreachable' | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  // 附上参考图（拖入 / 回形针 / 替换）后把焦点放进输入框：接着就是写要求
  useEffect(() => {
    if (vref) inputRef.current?.focus()
  }, [vref?.item.key]) // eslint-disable-line react-hooks/exhaustive-deps
  // 点了「绘制机理图」：光标直接进输入框，接着写主题
  useEffect(() => {
    if (drawing) inputRef.current?.focus()
  }, [drawing])
  // 贴底跟随（ChatGPT / Claude 的约定）：只在用户本来就看着底部时才跟着新内容滚（判据在下面的
  // syncStick）。pin 是唯一的「滚到底」出口——**盯的是内容尺寸，不只是 store**（2026-09-16，学 beUI
  // MessageScroller）：底边会长的来源有三个——新 delta（store）、过程 Reveal 展开（内容长高 180 ms）、
  // 玻璃输入框长高（写 --composer-h → 底边距长）。此前只在 store 变化时重滚，后两个来源发生时
  // scrollHeight 长了而 scrollTop 没动：上一条回答的末几行滑到玻璃底下，而 syncStick 只在 scroll
  // 事件里算，「回到底部」那颗钮也不出现。
  const stick = useRef(true)
  const pin = () => {
    const el = scrollRef.current
    if (el && stick.current) el.scrollTop = el.scrollHeight
  }
  // 对话流的内容容器：尺寸一变就 pin（jsdom 没有 ResizeObserver，那里只剩 store 那条路）
  const contentRef = useCallback((node: HTMLDivElement | null) => {
    if (!node || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(pin)
    ro.observe(node)
    return () => ro.disconnect()
    // pin 只读 ref，身份无所谓
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  // 输入框浮在对话流上（玻璃，参考 Codex）：它的高度会变（起手式收起、输入框长高 / 两态切换、报错一行），
  // 量出来写成 --composer-h，滚动区用它做底部内边距，最后一条回答不会被压在玻璃底下——
  // 底边距长了要紧跟着 pin，不然贴着底的末几行正好被长高的那截玻璃盖住
  const stageRef = useRef<HTMLDivElement>(null)
  const composerRef = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = composerRef.current
    const stage = stageRef.current
    if (!el || !stage) return
    const write = () => {
      stage.style.setProperty('--composer-h', `${el.offsetHeight}px`)
      pin()
    }
    write()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(write)
    ro.observe(el)
    return () => ro.disconnect()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 目标不支持某个范围时只是降级显示，不去改用户存下的偏好
  const scopes: AiScope[] = [
    ...(element ? (['element'] as const) : []),
    ...(axes ? (['axes'] as const) : []),
    'figure',
  ]
  const scope = scopes.includes(storedScope) ? storedScope : scopes[0]

  // 「从数据出图」的轮次不属于任何面板（它新建脚本）：无论选没选图都在对话里，按发起时间与本面板的轮次合排
  const dataTurns = sessions.filter(isDataFigureSession)
  const hasPlans = useHasChangePlans(panel?.id)
  const planEntries = usePanelPlanEntries(panel?.id)
  const latestPlanKey = useLatestReadyKey(planEntries, panel?.id ?? '')
  // 这张图上有方案在生成：与「脚本正在被改」一样锁住发送（后端对同一张图也是一次一份）；
  // 生成中的**脚本方案**例外——输入框照常可发，话并入当前修改（ADR 0243 §六 24，`requestFromAssistant` → supersede）
  const planBusy = planEntries.some((e) => e.status === 'generating' && !canSupplement(e))
  const mine = panel ? sessions.filter((s) => isSessionOf(s, panel)) : []
  // 停在确认卡上的任务：没选中它那张图（点了空白处、换了画布）也留在对话里，否则卡看不见、等满时限就作废
  const cards = useAgentConfirmStore((s) => s.cards)
  const waitingTurns = sessions.filter((s) => s.status === 'running' && !!cards[s.id] && !mine.includes(s))
  const turns = dataTurns.length || waitingTurns.length
    ? [...mine, ...dataTurns, ...waitingTurns].sort((a, b) => a.startedAt - b.startedAt)
    : mine
  // 刷新后接回来的任务可能正等着确认，而此时没有挂出它的那一轮：这里读一次
  const runningKey = sessions.filter((s) => s.status === 'running' && !isDataFigureSession(s)).map((s) => s.id).join(' ')
  useEffect(() => {
    for (const s of useAiStore.getState().sessions) {
      if (runningKey.split(' ').includes(s.id)) void useAgentConfirmStore.getState().refresh(s.id, s.project)
    }
  }, [runningKey])
  // 方案卡与改脚本的会话按发起时间穿插（先出卡再续走改脚本时，次序就是用户看到的次序）
  type Item = { at: number; turn: AiSession } | { at: number; plan: (typeof planEntries)[number] } | { at: number; canvas: (typeof canvasTurns)[number] }
  const items: Item[] = [
    ...turns.map((turn): Item => ({ at: turn.startedAt, turn })),
    ...planEntries.map((plan): Item => ({ at: plan.createdAt, plan })),
    ...canvasTurns.map((canvas): Item => ({ at: canvas.createdAt, canvas })),
  ].sort((a, b) => a.at - b.at)
  const lastItem = items.at(-1)
  const lastPlanKey = lastItem && 'plan' in lastItem ? lastItem.plan.key : undefined
  // 「从数据出图」（ADR 0236 第 3b 期）：跟随 `ai.data_figure.enabled`，且此刻有能用的 AI（数据页选了「不用 AI」/ 没连 AI = 不出现）
  const dataChatAvailable = useDataChatStore((s) => s.availability?.available === true && s.availability.pj === currentProjectId())
  const dataEntry = !!caps?.data_figure_enabled && dataChatAvailable
  const aiGeneration = useAiStore((s) => s.generation)
  // 换项目（generation）与能力 / 连接变化（caps 整个对象换新）都重新探测：设置里刚连上 AI，入口就出现
  useEffect(() => {
    if (caps?.data_figure_enabled) void useDataChatStore.getState().probe()
  }, [caps, aiGeneration])
  // 没有目标（没选图、没选矢量对象、不是整张画布）而「从数据出图」可用：输入框不再空着灰掉，说的话直接进从数据出图
  const dmode = !panel && !vmode && !cmode && dataEntry
  const [dprompt, setDprompt] = useState('')
  const hasDataChat = useHasDataChat()
  const dataBusy = useDataChatStore((s) => s.pj === currentProjectId() && (s.sending || s.session?.state === 'running'))
  // AI 在问（问题可能不带选项）：输入框里打的回答回到这一段，不当成改图指令；点「结束」回到改图
  const dataAsking = useDataChatStore((s) => s.pj === currentProjectId() && s.session?.state === 'asking')
  // AI 在问的那一句（判去处时给模型看：这句话是不是在回答它）
  const dataQuestion = useDataChatStore((s) => {
    const items = s.session?.items ?? []
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i]!
      if (it.kind === 'ai') return it.text
    }
    return null
  })
  // 项目里的数据文件（数据页同一份清单）：`@` 列表与「这句话点名了数据文件」都按它
  const dataFiles = useDataFigureStore((s) => s.files)
  const dataPaths = useMemo(() => ('entries' in dataFiles && dataFiles.entries ? dataFiles.entries.map((e) => e.path) : []), [dataFiles])
  const loadDataFiles = () => {
    if (dataEntry && useDataFigureStore.getState().files.status === 'idle') void useDataFigureStore.getState().loadFiles()
  }
  // 正在打的 `@`：光标所在的提及与列表里高亮的那一项
  const [mention, setMention] = useState<{ start: number; query: string } | null>(null)
  const [mentionIdx, setMentionIdx] = useState(0)
  // Esc 收起的那个 `@`（按它在字里的位置记）：光标再动也不重新弹，直到打了另一个 `@` 或删掉它
  const mentionDismissed = useRef<number | null>(null)
  const mentionList = useMemo(() => (mention ? matchFiles(dataPaths, mention.query) : []), [mention, dataPaths])
  // 输入框此刻显示 / 发送的是哪一份字（四种目标各有一份）
  const composerText = cmode ? cprompt : vmode ? vprompt : panel ? prompt : dprompt
  const setComposerText = (v: string) => {
    if (cmode) setCprompt(v)
    else if (vmode) setVprompt(v)
    else if (panel) {
      if (!draftLoading) setPrompt(v) // 草稿还没载入：输入框只读，程序化的变更也不收（两层）
    } else setDprompt(v)
  }
  const syncMention = (el: HTMLTextAreaElement) => {
    if (!dataEntry) return
    const m = mentionAt(el.value, el.selectionStart ?? el.value.length)
    if (!m || m.start !== mentionDismissed.current) mentionDismissed.current = null
    const shown = m && m.start !== mentionDismissed.current ? m : null
    setMention((prev) => (prev?.start === shown?.start && prev?.query === shown?.query ? prev : shown))
    if (shown) loadDataFiles()
    if (shown?.query !== mention?.query || shown?.start !== mention?.start) setMentionIdx(0)
  }
  const chooseMention = (path: string) => {
    const el = inputRef.current
    if (!el || !mention) return
    const out = insertMention(composerText, mention.start, el.selectionStart ?? composerText.length, path)
    setComposerText(out.text)
    setMention(null)
    requestAnimationFrame(() => {
      el.focus()
      el.setSelectionRange(out.caret, out.caret)
    })
  }
  const mentionOpen = !!mention && dataEntry
  // 只有「同一个脚本正在被改」才该挡住发送——别的面板在跑与这里无关
  const runningHere = mine.some((s) => s.status === 'running')
  // 已取消、但后端还没给出最终结果（`cancelled` 且未 finalize，含刷新后恢复出来的）：任务还没真正结束、脚本仍被占着——
  // 发送继续锁（共用 `isOpenSession` 谓词，直到 final 才释放），否则再记一条提交就会撞上 ai_script_busy。
  // 已经取消了，不再显示「中止」，而是禁用的发送 + 一句「正在结束上一次修改」
  const finishingHere = !runningHere && mine.some(isOpenSession)
  // 一个可用的编码 Agent 都没有：**探测出结果之后**才这么说
  // （caps 还是 null 时是「正在检测」，那时不该把输入区锁上）
  const noAgent = caps !== null && !hasUsableAi(caps)
  // 从零画整张图用用户自己连的模型；当前选的是 Tavotto Agent 就先说清楚（后端也不收）
  const drawNeedsOwnAi = hasConnectionView(caps) && effectiveConnection(connectionId, caps)?.hosted === true
  const drawOther = drawNeedsOwnAi ? readyConnections(caps).find((c) => !c.hosted) : undefined
  // 输入框收不收拖入 / 粘贴的文件：有目标图收参考附件；没有目标图时，矢量助手收参考图、「从数据出图」收数据文件（整张画布的输入框不收）
  const dropBlocked = noAgent || (!panel && (cmode || !(vectorAssistantOn || dataEntry)))
  const attachOff = dropBlocked || (!!panel && refItems.length >= ATTACH_MAX)
  // 没有目标图时拖入 / 粘贴的文件：位图进矢量助手的参考图；其余复制进项目的 data/ 后 `@` 它；收不下的说一句——不静默丢弃（#2918）
  const [dropNote, setDropNote] = useState<'notProjectData' | 'notImage' | 'imageNeedsFigure' | 'copied' | null>(null)
  const dropSeq = useRef(0)
  const composerTextRef = useRef('')
  composerTextRef.current = composerText
  const setComposerTextRef = useRef(setComposerText)
  setComposerTextRef.current = setComposerText
  const addLooseFiles = (files: File[]) => {
    if (files.length === 0) return
    const ticket = ++dropSeq.current
    const pj = currentProjectId() // 在任何异步之前定下这次拖入属于哪个项目：中途切项目，这批文件不会写进别的项目
    setDropNote(null)
    void (async () => {
      const rasters: File[] = []
      const others: File[] = []
      for (const f of files) (await isReferenceRaster(f) ? rasters : others).push(f)
      if (ticket !== dropSeq.current || currentProjectId() !== pj) return
      let note: 'notProjectData' | 'notImage' | 'imageNeedsFigure' | 'copied' | null = null
      if (rasters.length > 0) {
        if (vectorAssistantOn) addVectorRef(rasters)
        else note = 'imageNeedsFigure'
      }
      if (others.length > 0) {
        if (!dataEntry) note = 'notImage'
        else {
          // 拖入的 `File` 没有路径，没法断定项目里哪一份「就是它」（同名同大小也可能内容不同）：一律交给后端按内容判、复制进项目的
          // data/（内容相同的复用已有那份、不同的改名不覆盖），再 `@` 复制后的路径。只在本机，不经过 AI。复制不成的说一句
          const copied: string[] = []
          let failed = false
          for (const file of others) {
            try {
              copied.push((await importDataFile(file, file.name, pj)).path)
            } catch {
              failed = true
            }
            if (ticket !== dropSeq.current || currentProjectId() !== pj) return // 换了项目 / 又拖了新的：这批结果不属于现在的输入框
          }
          if (copied.length > 0) await useDataFigureStore.getState().loadFiles()
          if (ticket !== dropSeq.current || currentProjectId() !== pj) return
          if (copied.length > 0) {
            setComposerTextRef.current(appendMentions(composerTextRef.current, copied))
            inputRef.current?.focus()
          }
          if (failed) note = 'notProjectData'
          else if (copied.length > 0) note = 'copied'
        }
      }
      setDropNote(note)
    })()
  }
  // 拖文件靠近输入框时的弹性边（ADR 0175 修订）：收不收文件的条件与下面 onDragOver 同一个
  const inputBoxRef = useRef<HTMLDivElement>(null)
  const elastic = useElasticComposerEdge({ hostRef: inputBoxRef, enabled: !dropBlocked, accepting: dropping })
  // 老用户升级（维护者 2026-11-26 选 a）：本机装了 Codex、ChatGPT 登录默认开、还没用它登录 → 这一行的按钮直接是「Continue with ChatGPT」
  const siwcUpgradeVendor = noAgent ? siwcUpgradeVendorOf(caps) : undefined
  // 有一条提交还没落定（在路上 / 未确认 / 没收到待重发）= 不许再发新的：未确认时后端可能已经在执行它
  // 账本恢复没成功之前（读着 / 读失败）不许发：原任务可能已结束，放行会用新 id 把同一条修改再执行一遍
  const canSend = !!panel && !noAgent && !submission && !runningHere && !finishingHere && !planBusy && ledgerState === 'ok'

  // 这句话去哪（ADR 0236 §三；用户 2026-12-09「方案一不明确的时候就用方案二」「就跟用户在使用 codex 一样无感」）：规则说得清的直接定——
  // 没有目标 = 从数据出图、`@` 选了数据文件 = 从数据出图、没点名数据文件 = 改当前的；说不清的（选着目标而只写出了文件名 / AI 在等回答时打的话）
  // 发出时问一次模型（`engine/ai_data_route.py`，判不成按规则 = 从数据出图）。界面上没有任何去处控件：判的时候这句话已经像平常一样出现在对话里，
  // 判完落到哪边，那边结果旁边一句很淡的「想改当前这张图？/ 想从数据出新图？」（只留最近一次，`dataChatStore.hint`），点了就转过去
  const [judgingText, setJudgingText] = useState<string | null>(null)
  const judgeAbort = useRef<AbortController | null>(null)
  const latestSend = useRef<{ send: (req: SendRequest) => Promise<void>; sendData: (said?: string) => void }>({ send: async () => {}, sendData: () => {} })
  const named = useMemo(() => (dataEntry && !dmode ? namedDataFiles(composerText, dataPaths) : []), [dataEntry, dmode, composerText, dataPaths])
  const hasText = !!composerText.trim()
  const setAssistantDraft = useUiStore((s) => s.setAssistantDraft)
  useEffect(() => {
    setAssistantDraft(hasText)
    return () => setAssistantDraft(false)
  }, [hasText, setAssistantDraft])
  // 改当前的此刻发得出去：发不出去时说不清的也不必问模型（只剩从数据出图一处能去）；从数据出图忙着时反过来
  const editReady = cmode ? !noAgent && !arrangeBusy && !!canvasTarget : vmode ? !noAgent && !planBusy : canSend && !tooLarge
  // 附了参考图 / 文件：那是给改图的，说不清时按改当前的
  const attached = (!!panel && refItems.length > 0) || (!panel && !!vref)
  const unclear = named.length > 0 || (dataAsking && hasText)
  const route: 'edit' | 'data' | 'judge' = !dataEntry || (drawing && !dataAsking)
    ? 'edit'
    : dmode || named.some((f) => f.at)
      ? 'data'
      : !unclear || attached
        ? 'edit'
        : editReady && !dataBusy
          ? 'judge'
          : editReady
            ? 'edit'
            : 'data'
  const routesToData = route === 'data'
  useEffect(() => () => judgeAbort.current?.abort(), [])
  // 此刻输入框对着的目标（判去处的那段等待里换了目标 = 作废；结果后面那一句只在同一个目标下出现）。
  // 改图的目标是整份 `SendTarget`：同一张图里换了选中的元素 / 子图、或换了范围（整张图 / 子图 / 元素），也算换了目标——判成改图时 `send` 按**此刻**的选择取目标，不作废就会改到另一个元素上
  const targetKey = panel
    ? `p:${panel.id}|${scope}|${scope === 'element' ? (element?.gid ?? '') : ''}|${scope === 'axes' ? (axes?.gid ?? '') : ''}`
    : vmode
      ? `v:${vectorSel.join(',')}`
      : cmode
        ? `c:${(canvasTarget?.scope ?? []).map((o) => o.id).join(',')}`
        : '-'
  const targetRef = useRef(targetKey)
  targetRef.current = targetKey
  // 最近一次由 AI 判的去处（结果旁边那一句）
  const hint = useDataChatStore((s) => (s.hint && s.hint.pj === currentProjectId() && s.hint.target === targetKey ? s.hint : null))
  // 发送钮显示「中止」：这张图的任务在跑，且这句话是发给它的
  const stopShown = (runningHere && route === 'edit') || !!judgingText

  // 原先每个 delta 都把视口拽回底部——往上翻看旧回答时等于不让人看。
  // 换了目标面板视作重新贴底。jsdom 里 scrollHeight 恒 0，gap 恒 0，一律贴底。
  const [detached, setDetached] = useState(false)
  const syncStick = () => {
    const el = scrollRef.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight <= STICK_SLACK
    stick.current = near
    setDetached(!near)
  }
  // 「回到底部」只有进场没有退场会在到底的那一帧硬消失：走 usePresence，退场播完再卸载
  const scrollBtn = usePresence(detached && runningHere, DURATION.exit)
  const jumpToBottom = () => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
    stick.current = true
    setDetached(false)
  }
  useEffect(() => {
    stick.current = true
    setDetached(false)
  }, [panel?.id])
  useEffect(() => {
    pin()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessions, panel?.id])

  // 输入框高度跟着内容走（宪法第五节：调用点不自己算 rows）；jsdom 量不到行高时什么都不动
  useLayoutEffect(() => {
    if (inputRef.current) fitTextAreaHeight(inputRef.current, COMPOSER_MAX_ROWS)
  }, [prompt])

  const fillPrompt = (text: string) => {
    setPrompt((p) => (p.trim() ? `${p.replace(/[；;，,\s]+$/, '')}；${text}` : text))
    inputRef.current?.focus()
  }

  /** 矢量编辑入口（没有目标图、选区里有矢量对象）的发送：不进脚本提交账本与草稿，卡片自己管失败与重来 */
  const sendVector = () => {
    const text = vprompt.trim()
    if (!text || noAgent || (drawing && drawNeedsOwnAi) || planBusy || text.length > MAX_ASSISTANT_INSTRUCTION) return
    jumpToBottom()
    // 卡片立刻出现在对话里（生成中），输入框随即清空；失败有失败卡与下一步，不丢这句话
    // 附了参考图而空选区：直接从空白画布照图画（`allowEmpty`）；图随这一次请求带过去
    if (runVectorEdit(text, vectorSel, { allowEmpty: drawing || figureMode || (!!vref && vectorSel.length === 0), reference: vref?.b64, draw: drawing })) {
      setVprompt('')
      setVref(null) // 参考图用完即丢：只活在这一次请求里
      setVrefNote(null)
    }
  }

  /** 从数据出图（ADR 0236 第 3b 期）：这句话进对话流末尾的「从数据出图」一段；不进脚本提交账本与草稿 */
  const sendData = (said?: string) => {
    const text = (said ?? composerText).trim()
    if (!text || dataBusy || text.length > MAX_ASSISTANT_INSTRUCTION) return
    jumpToBottom()
    setComposerText('')
    setMention(null)
    // 像平常的发送一样先清掉输入框；后端没收下（网络 / 被拒）就把这句话放回去——只在输入框还空着时放，不盖掉用户接着打的字（Codex #2676 P2）
    // 放回发出时那一份输入框（换了项目 / 目标就不放：那份字属于别处）
    const pj = currentProjectId()
    const target = targetRef.current
    const onPanel = !!panel
    void useDataChatStore.getState().send(text).then((ok) => {
      if (ok || currentProjectId() !== pj || targetRef.current !== target) return
      const put = (now: string) => (now.trim() ? now : text)
      if (onPanel) setPrompt(put)
      else setDprompt(put)
    })
  }

  /** 整张画布的发送（ADR 0235）：不进脚本提交账本与草稿；回合自己管失败与重来 */
  const sendCanvas = () => {
    const text = cprompt.trim()
    if (!text || noAgent || arrangeBusy || !canvasTarget || text.length > MAX_ASSISTANT_INSTRUCTION) return
    jumpToBottom()
    if (useLayoutArrangeStore.getState().run(text, canvasTarget.scope)) setCprompt('')
  }

  /**
   * 发一条：默认发输入框里的；「重新发送」传入那一轮的原话（不动输入框里正在写的草稿）。
   * 「重试」再带上**那一次的目标**（`pinned`）：失败之后用户可能已经选了别的元素 / 换了范围，
   * 重试必须改原来那处，不能悄悄改到此刻选中的东西上（Codex #827 P1）
   */
  /**
   * 说不清去处的一句：问一次模型，判完按结果发；判不成按规则（从数据出图）。判的时候这句话已经作为一个气泡出现在对话末尾（带平常的思考小球），
   * 输入框看上去是空的（字仍在输入框的状态里，草稿与账本不动）；发送钮是平常的「中止」，点了 = 这句不发、字回到输入框
   */
  const judgeThenSend = async () => {
    const text = composerText.trim()
    if (!text || judgeAbort.current || text.length > MAX_ASSISTANT_INSTRUCTION) return
    const ctl = new AbortController()
    judgeAbort.current = ctl
    setJudgingText(text)
    jumpToBottom()
    // 判的途中换了项目 / 换了选中的目标：结果作废，这句话留在原来那份输入框里（判断最长要十几秒，期间画布照样能点）
    const target = targetKey
    const pj = currentProjectId()
    const gen = useAiStore.getState().generation
    let out: 'edit' | 'data' = 'data'
    try {
      const r = await aiDataChatRoute(
        {
          text,
          files: named.map((f) => f.path),
          script: panel ? (panel.script ?? null) : null,
          question: dataAsking ? dataQuestion : null,
          target: panel ? 'figure' : 'selection',
          fallback: 'data',
        },
        pj,
        ctl.signal,
      )
      out = r.route
    } catch {
      /* 判不成：按规则 */
    }
    try {
      if (ctl.signal.aborted || currentProjectId() !== pj || useAiStore.getState().generation !== gen || targetRef.current !== target) return
      const fns = latestSend.current
      useDataChatStore.getState().setHint({ to: out, text, target })
      // 发给从数据出图的是点发送那一刻的原话（不重读输入框）
      if (out === 'data') fns.sendData(text)
      else await fns.send({ source: 'composer', decided: 'edit' })
    } finally {
      // 派发完才放开：派发途中再按 ⌘↵ 不会再判一次、也不会清掉刚记下的那一句
      judgeAbort.current = null
      setJudgingText(null)
    }
  }

  /** 把一句话转去改当前的（结果旁边「想改当前这张图？」）：不碰输入框与草稿，按「重新发送」那条路发 */
  const editWith = (text: string) => {
    if (panel) return void send({ source: 'history', text })
    if (vmode) return void runVectorEdit(text, vectorSel, { allowEmpty: figureMode })
    if (cmode && canvasTarget) void useLayoutArrangeStore.getState().run(text, canvasTarget.scope)
  }

  /** 结果旁边那一句被点了：这句话转去另一边；原来那边还在跑就停掉 */
  const reroute = () => {
    if (!hint) return
    const st = useDataChatStore.getState()
    st.setHint(null)
    if (hint.to === 'data') {
      if (st.session?.state === 'running') void st.cancel()
      editWith(hint.text)
    } else {
      const running = mine.find((x) => x.status === 'running' && x.prompt === hint.text)
      if (running) void useAiStore.getState().cancel(running.id)
      jumpToBottom()
      void st.send(hint.text)
    }
  }
  // 「想改当前这张图？」只在此刻真改得了时出现
  const hintShown = !!hint && !judgingText && (hint.to === 'edit' ? dataEntry : editReady)

  const send = async (req: SendRequest = { source: 'composer' }): Promise<void> => {
    // 去处（见上面 `route`）：从数据出图的直接发过去；说不清的先问模型；模型判过 / 转过来的（`decided`）就照常往下
    if (req.source === 'composer' && !req.decided) {
      if (judgeAbort.current) return
      if (hint) useDataChatStore.getState().setHint(null)
      if (route === 'data') return sendData()
      if (route === 'judge') return judgeThenSend()
    }
    if (!panel && vmode) return sendVector()
    if (!panel && cmode) return sendCanvas()
    const source = req.source
    const pinned = req.pinned
    const text = (req.source === 'history' ? req.text : prompt).trim()
    const fromOption = req.source === 'history' ? req.fromOption : undefined
    if (!text || !canSend || !panel) return
    // 只读窗口里的内容可能是旧的：发出去的 override 会成为改图助手的上下文。记住、先选，选完再发（ADR 0181）
    if (deferWhileWindowHeld(() => void send(req))) return
    setError(null)
    setCheckNote(null)
    // 自己发的消息一定要看见：不管刚才翻到哪，发出去就回到底部
    jumpToBottom()
    // 作用范围直接决定发给后端的元素上下文：整张图不带 gid，
    // 后端 _build_prompt 就不会写「用户选中的元素」那一行
    const ctx: SendTarget =
      pinned ??
      (scope === 'element' && element
        ? { scope, gid: element.gid, label: element.label, target: element.label }
        : scope === 'axes' && axes
          ? { scope, gid: axes.gid, label: axes.label, target: axes.label }
          : { scope, gid: null, label: null, target: ai('scope.figure') })
    // 输入框里的指令超过上限：直接不发（界面也已禁用 + 提示），不等发送时才失败
    if (source === 'composer' && tooLarge) return
    if (sendInFlight.current) return
    sendInFlight.current = true
    // **在第一个 await 之前固定发送所属的 (项目 id, 项目代次)**，一路传给 `start`：`await draftSnapshot()` 期间切了项目，
    // 同名文件的指令就会被发到别的项目里。每个 await 之后核对，变了就中止（不发送、不写账本）
    const pinnedProject = claimedProject
    const pinnedGeneration = useAiStore.getState().generation
    const projectMoved = () => useAiStore.getState().generation !== pinnedGeneration || currentProjectId() !== pinnedProject
    try {
      // 发的是输入框里的草稿（不是气泡 / 重试带来的原话）：先把草稿写成功、拿到服务器的写入戳，记进账本——
      // 确认之后后端按「草稿戳没变」清草稿，不比文本（提交文本是 trim 过的，草稿是原样）
      // **来源是显式标明的，不靠「有没有 override」猜**：输入框来的（含失败后的重试）一律先把草稿写成功、拿戳记进账本；
      // 只有从历史会话重发（气泡「重新发送」/ 失败会话的「重试」）才跳过快照——那条路的文本不是输入框里的草稿
      // 发的文本、草稿的版本号与写入戳必须指同一份草稿：文本是点发送那一刻取的，版本号也在 await 之前记下
      const seqAtClick = draftSeq()
      const snap = source === 'composer' ? await draftSnapshot() : { seq: 0, stamp: null }
      if (projectMoved()) return // 草稿快照期间切了项目：作废
      if (source === 'composer' && snap.seq !== seqAtClick) {
        // 等草稿写成功的途中用户又改了输入框：快照拿到的版本号 / 戳属于**新**稿，发出去的却是旧文本——被接受后后端按戳删掉新稿、
        // 本地按版本号清空输入框，途中打的字就悄悄没了。不发；一句话，输入框原样留着，用户确认后再发
        setError({
          text: ai('panel.draftChangedWhileSending'),
          detail: null,
          prompt: text,
          target: ctx,
          panelId: panel.id,
          source,
          draftSeq: draftSeq(),
        })
        return
      }
      if (source === 'composer' && snap.stamp === null) {
        // 草稿没写成（PUT 暂时失败 / 后端不可用）：没有草稿戳，被接受后草稿清不掉、同一条指令还能再发——**不发**：
        // 不发 run、不写账本，一句话 + 重试，输入框保持原样（与「账本写不成就不发」同一种处理）
        setError({
          text: ai('panel.draftNotSaved'),
          detail: null,
          prompt: text,
          target: ctx,
          panelId: panel.id,
          source,
          draftSeq: draftSeq(),
        })
        return
      }
      // 只有输入框里发的才带参考图（历史里「重新发送 / 重试」的是那一轮的原话）；还在上传的图等它们落定
      // 先出修改方案卡（ADR 0206 PR 4）：判据在 `assistantUsesPlan`；后端同步说「这条路不适用」时落回下面照旧的改脚本路径
      const hasRefs = source === 'composer' && refItems.length > 0
      const route = {
        enabled: changePlanEnabled(caps),
        source,
        pinned: !!pinned,
        hasRefs,
        length: text.length,
        panel,
        embedded: !!engineTransport(),
        planBusy,
      }
      // 失败后的重试 / 超过 2000 字：自动接力没打开时照旧直接改脚本；打开了（服务器预算 > 0 且是内置 AI）也先出方案卡（ADR 0243 §七 28）
      const viaPlan = assistantUsesPlan(route) || (assistantUsesPlan(route, { relay: true }) && (await relayOpenNow()))
      if (projectMoved()) return // 问接力状态的途中切了项目：作废
      if (viaPlan) {
        // 带参考图（只有接力打开时才走到这里）：等上传落定，图随请求发给脚本方案；被拒落回直写时下面照旧再取一次（settle 不动槽里的东西）
        const planTaken = hasRefs ? await useAiAttachStore.getState().settle(refKey) : []
        if (projectMoved()) return
        const planned = await useChangePlanStore.getState().requestFromAssistant(
          panel.id,
          {
            instruction: text,
            ...(planTaken.length
              ? {
                  attachments: planTaken.map((x) => x.serverId as string),
                  refViews: planTaken.map((x) => ({ kind: x.kind, name: x.name, ext: x.ext, thumb: x.thumb })),
                }
              : {}),
            ...(ctx.gid ? { target: ctx.gid } : {}),
            ...(fromOption ? { fromOption } : {}),
            // 本图对话的上一轮（用户原话 + 助手回答 / 上一张建议卡的待办）：「按你的建议改」靠它落成具体待办（ADR 0214 §二）
            ...(() => {
              // 核对行按卡片同一个有效状态写（还没应用 / 撤销过的不说成「已改好」）
              const source = sourceOf(panel, useAssetStore.getState().byId[panel.fileId]?.mtime)
              const previousTurn = previousTurnOf(panel.id, useAiStore.getState().sessions, Object.values(useChangePlanStore.getState().entries), (e) => effectiveStatus(e, panel.overrides ?? null, source))
              return previousTurn ? { previousTurn } : {}
            })(),
          },
          {
            project: pinnedProject,
            generation: pinnedGeneration,
            prompt: text,
            fileId: panel.fileId,
            panelId: panel.id,
            gid: ctx.gid,
            label: ctx.label,
            scope: ctx.scope,
            target: ctx.target,
            canvas: useDocumentStore.getState().activeCanvasId,
            script: panel.script ?? null,
          },
        )
        if (projectMoved()) return
        if (!isFallthrough(planned)) {
          // 方案任务已受理（字符串 = 请求 key）：发送即放掉输入框里的指令与后端草稿。原话已存在 fallback.prompt 与方案卡上，
          // 之后落回普通对话 / 重试都用那份，不靠输入框。`null` = 这一发没发出去（同图已有一份在途 / 面板没了），输入框原样留着
          if (typeof planned === 'string' && source === 'composer' && snap.stamp !== null) {
            void deleteAiDraftIf(panel.fileId, prompt, pinnedProject).catch(() => undefined)
            clearIfUnchanged(snap.seq, { project: pinnedProject, fileId: panel.fileId })
          }
          // 参考图已经交给方案（后端把文件移进了方案的私有目录）：只拿掉这几个，途中新加的留着
          if (typeof planned === 'string' && planTaken.length) useAiAttachStore.getState().release(refKey, planTaken.map((x) => x.key))
          return
        }
      }
      const taken = source === 'composer' ? await useAiAttachStore.getState().settle(refKey) : []
      const refs = taken.map((x) => ({ id: x.serverId as string, kind: x.kind, name: x.name, ext: x.ext, thumb: x.thumb }))
      if (projectMoved()) return
      const outcome = await useAiStore.getState().start({
        project: pinnedProject,
        generation: pinnedGeneration,
        prompt: text,
        fileId: panel.fileId,
        panelId: panel.id,
        gid: ctx.gid,
        label: ctx.label,
        scope: ctx.scope,
        target: ctx.target,
        overrides: panel.overrides,
        canvas: useDocumentStore.getState().activeCanvasId,
        script: panel.script ?? null,
        draftStamp: snap.stamp,
        ...(refs.length ? { attachments: refs } : {}),
      })
      // 提交（后端的任务或本页的未确认提交）已经接管了这些文件：只拿掉这几个，提交途中新加的留着
      if (taken.length) useAiAttachStore.getState().release(refKey, taken.map((x) => x.key))
      // 只有后端给出会话 id 才算送达；本地没再动过（`seq` 不变）才清输入框，**不比文本**。
      // 没拿到草稿戳（后端不可用）时后端不会动草稿，这里也不清；`unconfirmed` 时原样留着（面板进「已发出未确认」）
      if (outcome === 'accepted' && source === 'composer' && snap.stamp !== null) clearIfUnchanged(snap.seq)
    } catch (e) {
      if (e instanceof ProjectChangedError) return // 发送中途切了项目：作废，不报错
      // 失败的响应回来时已经切了项目：它说的是 A 的事——不还原、不查询、不报错（还原进 B 的 store，A 的会话就会挂到 B 上、锁住 B）
      if (projectMoved()) return
      if (e instanceof ApiError && e.body?.code === 'ai_pending_unresolved') {
        // 后端（写账本的事务里）说这个面板 / 这份脚本上还有没落定的提交——本页的视图过期了（别的标签页刚留下、对账还在读、
        // 旧请求迟到登记……）。不发；把它们还原出来（照旧锁住发送），再按 rid 逐条查询：执行过的接回会话，没收到的交给用户
        // 「重发」或「改写后再发」显式取代
        // 照着 409 带回的行还原（不等另读一次列表：那之前别的标签页可能已确认并删了它），再逐条查询；之后对账一次补齐其余状态
        const blockers = Array.isArray(e.body?.pendings) ? (e.body.pendings as Parameters<typeof restoreBlockers>[1]) : []
        restoreBlockers(pinnedProject, blockers)
        for (const b of blockers) void useAiStore.getState().queryRequest(b.rid)
        void reconcileNow()
      }
      // 发送记录没写进后端 = 没有发：一句话 + 重试（不是「尽力写、照样发」）
      setError({
        ...(e instanceof AiLedgerError ? { text: ai('panel.ledgerFailed'), detail: null } : sendFailure(e)),
        prompt: text,
        target: ctx,
        panelId: panel.id,
        source,
        draftSeq: draftSeq(),
      })
    } finally {
      sendInFlight.current = false
    }
  }

  /** 「已发出，尚未收到确认」时唯一的动作：问后端。只读，不会让任何东西被执行 */
  const checkResult = async () => {
    if (!submission) return
    setCheckNote(null)
    const out = await useAiStore.getState().queryRequest(submission.rid)
    // 接受之后输入框怎么变，由后端清草稿的结果经 `mm:ai-draft-changed` 的对账带回（不在这里比文本清）
    if (out === 'already_run') {
      // 后端登记过、任务记录被删：已执行过，不再发，说一句
      useUiStore.getState().setStatus(msg('status.aiAlreadyRan', undefined, 'ai'), 'info')
    } else if (out === 'superseded') {
      useUiStore.getState().setStatus(msg('status.aiSuperseded', undefined, 'ai'), 'info')
    } else if (out === 'unreachable') setCheckNote('unreachable')
  }
  /** 后端明确说没收到之后，用**同一个**请求 id 重发（后端按 id 去重，与迟到的原请求赛跑也不会双跑） */
  const resendSame = async () => {
    if (!submission) return
    const text = submission.prompt
    try {
      await useAiStore.getState().resend(submission.rid)
    } catch (e) {
      setError({
        ...sendFailure(e),
        prompt: text,
        target: submission.target,
        panelId: submission.panelId,
        source: 'history', // 同 rid 重发用的是账本里那一份原文，与输入框草稿无关
        draftSeq: draftSeq(),
      })
    }
  }
  /** 失败会话的「重试」：原任务已经改过脚本（`changed`）时先让用户点头——静默重跑会在改过的脚本上再改一遍 */
  const retrySession = async (t: AiSession) => {
    if (t.changed) {
      const ok = await askConfirm({
        title: msg('panel.retryChangedTitle', undefined, 'ai'),
        body: msg('panel.retryChangedBody', undefined, 'ai'),
        confirmLabel: msg('panel.retryChangedConfirm', undefined, 'ai'),
        danger: true,
      })
      if (!ok) return
    }
    // 经 ref 取**当前**的 send：重试编排（stalled → 取消 → 等收尾）会在会话仍在运行的那一帧保留闭包，
    // 那一帧 `canSend` 为 false，旧 send 会在守卫处直接返回、只取消不重发
    void sendRef.current({ source: 'history', text: t.prompt, pinned: targetOf(t) })
  }

  sendRef.current = send
  retrySessionRef.current = retrySession

  // 「AI 没有动静」的两个动作：取消 = 中止这一轮；重试 = 中止后等它真正收尾（脚本释放）再原样重发
  const retryStalled = async (t: AiSession) => {
    await useAiStore.getState().cancel(t.id)
    const settled = () => useAiStore.getState().sessions.find((x) => x.id === t.id)?.finalized
    for (let i = 0; i < 100 && !settled(); i++) await new Promise((r) => setTimeout(r, 100))
    if (!settled()) return // 没等到收尾：不抢发（会撞 ai_script_busy），留在已取消，用户可手动再发
    // 让出一拍：收尾事件触发的重渲染提交之后，sendRef / retrySessionRef 才指向「会话已收尾」那一帧
    await new Promise((r) => setTimeout(r, 0))
    // 原会话的项目 / 目标（targetOf）不变：取的是同一条会话，不是此刻选中的东西
    void retrySessionRef.current(useAiStore.getState().sessions.find((x) => x.id === t.id) ?? t)
  }

  /**
   * 失败后的「重试」按失败时的**来源**走：来自输入框、且输入框自那以后没改过 → 仍按输入框发（重新取草稿快照、记戳，
   * 被接受后草稿才清得掉）；输入框已被改过 / 原本就来自历史会话 → 按失败的那段原文走 history 来源（不碰草稿，
   * 免得把用户新写的草稿当成「已发送」清掉）。
   */
  // 文件找不到：刷新项目让画布与磁盘对齐，卡随之收起；文件真没了，画布上这张图自己会显示缺失
  const refreshMissingFile = () => {
    setError(null)
    void refreshProjectNow()
  }

  const retryFailed = () => {
    if (!error) return
    if (error.source === 'composer' && draftSeq() === error.draftSeq) void send({ source: 'composer', pinned: error.target, decided: 'edit' }) // 重试的是一次改图：不再分流
    else void send({ source: 'history', text: error.prompt, pinned: error.target })
  }

  // 发送 ↔ 中止同一颗按钮、同一个位置（ChatGPT / Claude 的约定）：正在跑的时候它就是「中止」
  const stopRunning = () => {
    const running = mine.find((s) => s.status === 'running')
    if (running) void useAiStore.getState().cancel(running.id)
  }

  const suggestions = panel ? chipsFor(scope, element, !!axes) : []
  // 判完去处再发时用此刻的 `send` / `sendData`（判的那一下拿到的是旧闭包）
  latestSend.current = { send, sendData }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <ChangePlanDialog />
      {/* 面板顶部只剩历史：作用目标挪到了输入框上方的上下文带（§6.5） */}
      <div className="flex shrink-0 items-center justify-end px-3 pb-1">
        <TaskHistoryPopover />
      </div>

      <div ref={stageRef} className="relative min-h-0 flex-1">
        <div
          ref={scrollRef}
          data-ai-scroller
          onScroll={syncStick}
          className="h-full overflow-y-auto px-3 pt-2"
          style={{ paddingBottom: 'calc(var(--composer-h, 0px) + 8px)' }}
        >
          {drawing && !vref && !hasPlans && !hasDataChat ? (
            <div data-ai-empty="draw" className="flex min-h-full flex-col items-center justify-center pb-4">
              <div className="w-full">
                <EmptyState
                  art="pencil"
                  figure={<ThinkingOrb form="searching" size="hero" tone="settled" />}
                  title={ai('draw.title')}
                  hint={ai('draw.hint')}
                />
              </div>
            </div>
          ) : vmode && vectorSel.length > 0 && turns.length === 0 && !hasPlans && !hasDataChat && !judgingText && !hintShown ? (
            <div data-ai-empty="vector" className="flex min-h-full flex-col items-center justify-center pb-4">
              <div className="w-full">
                <EmptyState
                  art="pencil"
                  figure={<ThinkingOrb form="searching" size="hero" tone="settled" />}
                  title={ai('panel.vectorEmptyTitle', { count: vectorSel.length })}
                  hint={ai('panel.vectorEmptyHint')}
                />
              </div>
            </div>
          ) : !panel && !!vref && waitingTurns.length === 0 && dataTurns.length === 0 && !hasPlans && !hasDataChat && !judgingText && !hintShown ? (
            // 已附参考图、还没发：上方什么都不画（不再说「选中一张可编辑的图」）；去掉附件后又没选对象才回到那个空态
            <div data-ai-vector-ref-blank className="min-h-full" />
          ) : !panel && waitingTurns.length === 0 && dataTurns.length === 0 && !hasPlans && canvasTurns.length === 0 && !hasDataChat && !judgingText && !hintShown ? (
            /* 「这里没有可干的活」是真正的空状态，留在中间；能从数据出图时多一句：直接在下面说 */
            <NoPanelState canvas={cmode} />
          ) : turns.length > 0 || hasPlans || canvasTurns.length > 0 || hasDataChat || !!judgingText || hintShown ? (
            // 节奏由列表容器统一管（§6.1）：轮与轮 16、轮内各块 8；子组件不带外边距
            <div
              ref={contentRef}
              data-ai-transcript
              className="flex flex-col gap-(--turn-gap) [--item-gap:8px] [--turn-gap:16px]"
            >
              {items.map((it) =>
                'canvas' in it ? (
                  <LayoutArrangeTurn key={it.canvas.key} turn={it.canvas} />
                ) : 'turn' in it ? (
                  <Turn
                    key={it.turn.id}
                    session={it.turn}
                    onResend={(text) => void send({ source: 'history', text })}
                    onRetry={(t) => void retrySession(t)}
                    canResend={canSend && !isDataFigureSession(it.turn)}
                    canRetry={canSend && !isDataFigureSession(it.turn) && it.turn.panelId === panel?.id}
                    onCancel={(t) => void useAiStore.getState().cancel(t.id)}
                    onRetryStalled={isDataFigureSession(it.turn) || it.turn.panelId !== panel?.id ? undefined : (t) => void retryStalled(t)}
                  />
                ) : (
                  <ChangePlanTurn
                    key={it.plan.key}
                    entry={it.plan}
                    latest={it.plan.key === latestPlanKey}
                    live={it.plan.key === lastPlanKey}
                    panelId={panel?.id}
                    // 结构块（ADR 0245）只在对话的最后一项、且现在能发送时可点——与「最新一张可应用的方案卡」无关（回答没有可应用的状态）
                    onSay={canSend && it.plan.key === lastPlanKey ? (text, fromOption) => void send({ source: 'history', text, ...(fromOption ? { fromOption } : {}) }) : undefined}
                  />
                ),
              )}
              {hintShown && hint!.to === 'edit' && <RerouteHint to="data" onClick={reroute} />}
              {/* 从数据出图那一段（项目级，不跟着选中的图走）：在对话流的最后 */}
              {hasDataChat && (
                <DataChatThread
                  after={hintShown && hint!.to === 'data' ? <RerouteHint to="edit" onClick={reroute} label={panel ? undefined : ai('dataChat.reroute.toEditSelection')} /> : undefined}
                />
              )}
              {/* 正在判去处的那一句：像平常发出去一样先出现在对话里 */}
              {judgingText && (
                <div data-ai-pending className="flex flex-col items-end gap-(--item-gap)">
                  <div className="flex max-w-[85%] flex-col items-end rounded-lg bg-surface-hover px-3 py-2">
                    <p className="type-reading self-stretch whitespace-pre-wrap break-words">{judgingText}</p>
                  </div>
                  <div className="self-start">
                    <ThinkingOrb form="connecting" />
                  </div>
                </div>
              )}
            </div>
          ) : (
            /* 还没发过任务：中间是空态 + 至多三条可点的示例提示（§6.7）——点一下填进输入框，改完再发 */
            <div data-ai-empty className="flex min-h-full flex-col items-center justify-center pb-4">
              <div className="w-full">
                <EmptyState
                  art="pencil"
                  figure={<ThinkingOrb form="searching" size="hero" tone="settled" />}
                  title={ai('panel.emptyTitle')}
                />
              </div>
              <div className="-mt-4 flex w-full max-w-[17rem] flex-col gap-1.5">
                {suggestions.slice(0, EXAMPLE_COUNT).map((c) => (
                  <button
                    key={c.id}
                    type="button"
                    data-ai-example={c.id}
                    onClick={() => fillPrompt(c.label)}
                    className={cn(
                      'flex min-h-8 items-center gap-2 rounded-md bg-surface px-3 py-1.5 text-left text-base text-ink-2',
                      'inset-ring inset-ring-border outline-none transition-colors duration-fast',
                      'hover:bg-surface-hover hover:text-ink focus-visible:focus-ring',
                    )}
                  >
                    <c.Icon size={ICON_SIZE.sm} aria-hidden className="shrink-0 text-ink-3" />
                    <span className="min-w-0 break-words">{c.label}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
        {/* 往上翻着看、而新内容还在来：给一颗回到底部的钮（34px 毛玻璃圆）；到底了它自己消失 */}
        {scrollBtn.mounted && (
          <div
            className="pointer-events-none absolute inset-x-0 flex justify-center"
            style={{ bottom: 'calc(var(--composer-h, 0px) + 8px)' }}
          >
            <IconButton
              data-ai-scroll-bottom
              data-state={scrollBtn.state}
              label={ai('panel.scrollToBottom')}
              iconSize="sm"
              side="top"
              className="pointer-events-auto h-[34px] w-[34px] bg-glass text-ink-2 shadow-pop backdrop-blur-lg hover:bg-glass hover:text-ink data-[state=closed]:animate-pop-out data-[state=open]:animate-pop-in"
              onClick={jumpToBottom}
            >
              <ArrowDown size={ICON_SIZE.md} />
            </IconButton>
          </div>
        )}

        {/* 输入区浮在对话流的底部（absolute），内容从它底下滚过；玻璃在下面那个框上 */}
        <div ref={composerRef} data-ai-composer-dock className="absolute inset-x-0 bottom-0 z-drawer px-3 pb-3 pt-1">
          {/* 起手式（有对话之后的快捷追问）：一开始打字 / 正在跑就收起——收起是跟着内容合上（Reveal）。
              空态时它们以「示例提示」的形态在正中，这里不重复摆 */}
          <Reveal open={!!panel && mine.length > 0 && !prompt.trim() && !runningHere}>
            <div
              data-ai-chips
              className="flex gap-1.5 overflow-x-auto pb-2 scrollbar-none [mask-image:linear-gradient(to_right,black_calc(100%-24px),transparent)]"
            >
              {suggestions.map((c) => (
                <Button
                  key={c.id}
                  data-ai-chip={c.id}
                  size="sm"
                  className="h-[26px] shrink-0 bg-surface px-2.5 text-ink-2 inset-ring inset-ring-border hover:bg-surface-hover hover:text-ink"
                  onClick={() => fillPrompt(c.label)}
                >
                  <c.Icon size={ICON_SIZE.sm} aria-hidden className="text-ink-3" />
                  {c.label}
                </Button>
              ))}
            </div>
          </Reveal>
          {/* 发送失败只属于那一张图：换到别的面板就不再摆着它的「重试」（Codex #827 P1） */}
          {error && error.panelId === panel?.id && !error.hosted && (
            <Notice
              tone="danger"
              data-ai-error="send"
              className="mb-2"
              // 一句话「没有发出去 · 原因」+ 「重试」；HTTP 状态 / 后端 detail / 诊断引用在「详情」里。
              // 内置 AI 没能开任务：只有一句话（额度 / 恢复日期 / 授权 / 暂时连不上），不套「没有发出去」的红色标题
              title={ai('panel.sendFailed')}
              detail={error.detail}
              action={
                error.code === 'ai_panel_file_missing' ? (
                  <Button data-ai-refresh-project size="sm" onClick={refreshMissingFile}>
                    {translate('topbar.refreshProject', { ns: 'workspace' })}
                  </Button>
                ) : (
                  <Button data-ai-retry size="sm" disabled={!canSend || (error.source === 'composer' && tooLarge)} onClick={retryFailed}>
                    {ai('panel.retry')}
                  </Button>
                )
              }
            >
              {error.text}
            </Notice>
          )}
          {/* 已发出、后端还没确认：这条指令可能已经在改脚本。普通发送 / 重试一律禁用，只给「查询结果」 */}
          {submission?.phase === 'unconfirmed' && (
            <Notice
              tone="warn"
              data-ai-submission="unconfirmed"
              className="mb-2"
              title={ai('panel.unconfirmedTitle')}
              action={
                <Button data-ai-check variant="secondary" size="sm" onClick={() => void checkResult()}>
                  {ai('panel.checkResult')}
                </Button>
              }
            >
              {checkNote === 'unreachable'
                ? ai('panel.checkUnreachable')
                : sourceGone
                  ? ai('panel.unconfirmedGoneBody')
                  : ai('panel.unconfirmedBody')}
              {/* 待确认的那条原文在这一行里展示（不进输入框——输入框永远是草稿）：重发 / 查询用的就是它 */}
              <span data-ai-submission-text className="mt-0.5 line-clamp-2 block break-words text-ink-3">
                {submission.prompt}
              </span>
            </Notice>
          )}
          {/* 查过了，后端明确说没收到：这时才允许重发，而且用同一个请求 id */}
          {submission?.phase === 'not_received' && (
            <Notice
              tone="neutral"
              data-ai-submission="not_received"
              className="mb-2"
              title={ai('panel.notReceivedTitle')}
              action={
                <Button data-ai-resend-same variant="secondary" size="sm" onClick={() => void resendSame()}>
                  {ai('panel.resendSame')}
                </Button>
              }
            >
              <span>{ai('panel.notReceivedBody')}</span>{' '}
              <button
                type="button"
                data-ai-edit-resend
                className="text-ink-2 underline underline-offset-2 outline-none hover:text-ink focus-visible:focus-ring"
                onClick={() => useAiStore.getState().dismissSubmission(submission.rid)}
              >
                {ai('panel.editAndResend')}
              </button>
            </Notice>
          )}
          {/* 读不到这张图有没有未结的发送记录：按「不知道」处理、继续锁住发送，一句话 + 重试（不当成空账本） */}
          {panel && ledgerState === 'failed' && (
            <Notice
              tone="warn"
              data-ai-ledger="failed"
              className="mb-2"
              action={
                <Button data-ai-ledger-retry variant="secondary" size="sm" onClick={retryLedger}>
                  {ai('panel.retry')}
                </Button>
              }
            >
              {ai('panel.ledgerUnreadable')}
            </Notice>
          )}
          {noAgent && siwcUpgradeVendor && <SiwcUpgradeNotice vendor={siwcUpgradeVendor} />}
          {noAgent && !siwcUpgradeVendor && (
            // 「没装 CLI」不是错误，用中性语气 + 一个可执行的下一步
            <Notice
              tone="neutral"
              stacked
              data-ai-no-agent
              className="mb-2"
              action={
                <Button size="sm" onClick={() => requestConnectAi()}>
                  {hasConnectionView(caps) ? ai('panel.connectAi') : ai('panel.openAiSettings')}
                </Button>
              }
            >
              {hasConnectionView(caps) ? ai('panel.noAi') : ai('panel.noCli')}
            </Notice>
          )}
          {/* 草稿提示：安静的一行字，不是横条——不挤页面，打字或发送即消失 */}
          {panel && (tooLarge || draftStalled || draftReplaced || (restored && prompt !== '')) && (
            <p
              data-ai-draft-note={
                tooLarge ? 'too-large' : draftStalled ? 'stalled' : draftReplaced ? 'replaced' : 'restored'
              }
              className="mb-1.5 px-1 text-xs text-ink-3"
            >
              {tooLarge
                ? ai('panel.draftTooLong', { limit: INSTRUCTION_MAX_BYTES / 1024 })
                : draftStalled
                  ? ai('panel.draftStalled')
                  : draftReplaced
                    ? ai('panel.draftReplaced')
                    : ai('panel.draftRestored')}
            </p>
          )}
          {/* 内置 AI 没能开任务：一行灰字（与上面的草稿提示同一种安静的说法，不是色块、不挤页面）+ 一个文字按钮「改用我自己的 Key」；
              暂停服务 / 额度类 / 未授权都不给「重试」——原样重发得到的还是同一句 */}
          {error && error.panelId === panel?.id && error.hosted && (
            <p data-ai-error="hosted" className="mb-1.5 px-1 text-center text-xs text-ink-3">
              {error.text}{' '}
              <button
                type="button"
                data-ai-hosted-own-key
                onClick={() => requestConnectAi()}
                className="rounded-sm text-accent outline-none hover:underline focus-visible:focus-ring"
              >
                {formatMessage(hostedOwnKeyLabel())}
              </button>
              {!isWaitReason(error.hosted) && error.hosted.reason !== 'not_entitled' && error.hosted.reason !== 'paused' && (
                <>
                  {' · '}
                  <button
                    type="button"
                    data-ai-retry
                    disabled={!canSend || (error.source === 'composer' && tooLarge)}
                    onClick={retryFailed}
                    className="rounded-sm text-accent outline-none hover:underline focus-visible:focus-ring disabled:opacity-40"
                  >
                    {ai('panel.retry')}
                  </button>
                </>
              )}
            </p>
          )}
          {drawing && drawNeedsOwnAi && (
            <p data-ai-draw-own-ai className="mb-1.5 px-1 text-center text-xs text-ink-3">
              {ai('draw.ownAi', { agent: hostedAiName() })}{' '}
              <button
                type="button"
                data-ai-draw-switch={drawOther?.id ?? 'connect'}
                // 已经连着别的就一键换过去，没有才去连
                onClick={() => (drawOther ? useAiStore.getState().setConnection(drawOther.id) : requestConnectAi())}
                className="rounded-sm text-accent outline-none hover:underline focus-visible:focus-ring"
              >
                {drawOther ? ai('draw.useOther', { name: drawOther.label }) : ai('panel.connectAi')}
              </button>
            </p>
          )}
          {panel && refItems.some((x) => x.kind === 'image') && <NoVisionNote />}
          {!panel && vref && (
            <>
              {vrefNote && (
                <p data-ai-vector-ref-note={vrefNote} className="mb-0.5 ml-[15px] text-xs text-ink-3">
                  {cp(vrefNote === 'replaced' ? 'vector.referenceReplaced' : 'vector.referenceUnreadable')}
                </p>
              )}
              <div data-ai-attach-row data-ai-vector-ref className="mb-1.5 ml-[15px] flex flex-wrap items-end gap-y-3 pt-1">
                <AttachPreviewCard pinned view={vref.item} index={0} onRemove={() => { vrefSeq.current += 1; setVref(null); setVrefNote(null) }} />
              </div>
            </>
          )}
          {!panel && !vref && vrefNote === 'unreadable' && (
            <p data-ai-vector-ref-note="unreadable" className="mb-1.5 ml-[15px] text-xs text-ink-3">
              {cp('vector.referenceUnreadable')}
            </p>
          )}
          {!panel && dropNote && (
            <p data-ai-drop-note={dropNote} className={cn('mx-[15px] mb-1.5 text-xs', dropNote === 'copied' ? 'text-ink-3' : 'text-ink-2')}>
              {ai(DROP_NOTE_KEY[dropNote])}
            </p>
          )}
          {panel && refItems.length > 0 && (
            <div data-ai-attach-row className="mx-3 mb-1 flex flex-wrap items-end gap-y-3 px-2 pb-1.5 pt-2">
              {refItems.map((it, i) => (
                <AttachPreviewCard
                  key={it.key}
                  view={it}
                  index={i}
                  uploading={it.status === 'uploading'}
                  onRemove={() => useAiAttachStore.getState().remove(refKey, claimedProject, it.key)}
                />
              ))}
            </div>
          )}
          {panel && (
            <ContextBand panel={panel} element={element} axes={axes} scope={scope} scopes={scopes} />
          )}
          {/* 玻璃（2026-09-15 参考 Codex，用户拍板）：field 90% 的底 + 16px 背景模糊 + --shadow-composer。
              聚焦只把边框加深到 border-strong（§6.5：只变色无环，更安静；插入点是框里唯一的一点 accent）。
              只有一态（2026-10-16）：16px 圆角 [内容 / 工具行 + 发送]，空着就是这个高度，控件行常驻——
              此前空态是 42px 胶囊、首字才长到 96px，整块跳一下，模型 / 推理强度平时也看不见。
              禁用只有 opacity-40 一档 */}
          <div
            ref={inputBoxRef}
            data-ai-composer
            data-elastic={elastic.active || undefined}
            onDragOver={(e) => {
              if (dropBlocked || !Array.from(e.dataTransfer?.types ?? []).includes('Files')) return
              e.preventDefault()
              e.stopPropagation() // 拖进输入框的图只归输入框，不让外层的拖放处理接走
              setDropping(true)
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropping(false)
            }}
            onDrop={(e) => {
              if (dropBlocked) return
              const files = Array.from(e.dataTransfer?.files ?? [])
              if (files.length === 0) return
              e.preventDefault()
              e.stopPropagation()
              setDropping(false)
              if (panel) addRefFiles(files)
              else addLooseFiles(files)
            }}
            className={cn(
              dropZoneClass(dropping && !elastic.active),
              'relative grid grid-cols-[minmax(0,1fr)_auto] border border-transparent bg-glass text-ink shadow-composer backdrop-blur-lg',
              'transition-[border-color] duration-fast focus-within:border-border-strong',
              "min-h-24 gap-y-2 rounded-panel pb-2 pl-3.5 pr-2 pt-2.5 [grid-template-areas:'content_content'_'start_end']",
              // 弹性边挂着时（只在拖拽 / 回弹那一两秒）：底、投影、模糊与接收态都让给那层 SVG 画；停下就回到上面这套
              elastic.active && 'bg-transparent shadow-none backdrop-blur-none',
              // 能从数据出图时输入框总是可用（没有改图用的 AI 也能 `@` 数据文件来出新图；改图的话发不出去，发送钮照旧禁用）
              // 有「绘制机理图」图标时也不整块变淡：没选图时它就是能点的那一样
              !dataEntry && ((!panel && !vmode && !cmode && drawAccess === 'hidden') || noAgent) && 'opacity-40',
            )}
          >
            {elastic.layer}
            {/* `@` 数据文件：浮在输入框上方的列表；焦点一直在输入框里，上下键移动、回车 / Tab 选中、Esc 收起 */}
            {mentionOpen && (
              <div
                data-ai-data-mention
                data-side="top"
                className="absolute inset-x-0 bottom-full z-popover mb-1.5 origin-bottom animate-pop-in overflow-hidden rounded-lg border border-border bg-surface py-1 shadow-pop"
              >
                {mentionList.length > 0 ? (
                  <ul id="ai-data-mention-list" role="listbox" aria-label={ai('dataChat.mentionLabel')} className="max-h-56 overflow-y-auto">
                    {mentionList.map((p, i) => (
                      <li
                        key={p}
                        id={`ai-data-mention-${i}`}
                        role="option"
                        aria-selected={i === mentionIdx}
                        data-ai-data-mention-option={p}
                        onMouseDown={(e) => {
                          e.preventDefault() // 焦点留在输入框
                          chooseMention(p)
                        }}
                        onMouseEnter={() => setMentionIdx(i)}
                        className={cn('cursor-default truncate px-3 py-1.5 text-base text-ink', i === mentionIdx && 'bg-surface-hover')}
                      >
                        {p}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p data-ai-data-mention-empty className="px-3 py-1.5 text-base text-ink-3">
                    {ai(dataFiles.status === 'loading' || dataFiles.status === 'idle' ? 'dataChat.mentionLoading' : 'dataChat.mentionEmpty')}
                  </p>
                )}
              </div>
            )}
            <textarea
              ref={inputRef}
              data-ai-input
              value={judgingText ? '' : composerText}
              rows={1}
              disabled={dataEntry ? false : (!panel && !vmode && !cmode) || noAgent}
              readOnly={!!judgingText || (!!panel && !vmode && !cmode && draftLoading)}
              placeholder={dataEntry && dataAsking ? ai('dataChat.answerPlaceholder') : cmode ? ai('panel.canvasPlaceholder', { count: canvasTarget?.scope.length ?? 0 }) : drawing ? ai(vectorCount >= REVISE_FROM_DRAWN ? 'panel.placeholder' : 'draw.placeholder') : vmode ? (vectorSel.length > 0 ? ai('panel.vectorPlaceholder', { count: vectorSel.length }) : figureMode ? ai('panel.placeholder') : undefined) : panel ? (draftLoading ? ai('panel.draftLoading') : ai('panel.placeholder')) : dmode ? ai('dataChat.placeholder') : undefined}
              aria-label={dmode ? ai('dataChat.inputLabel') : ai('panel.inputAria')}
              {...(dataEntry
                ? {
                    // textarea 不许带 combobox 角色（axe aria-allowed-role）：用文本框自己的 autocomplete / activedescendant 指向列表
                    'aria-autocomplete': 'list' as const,
                    'aria-controls': mentionOpen && mentionList.length > 0 ? 'ai-data-mention-list' : undefined,
                    'aria-activedescendant': mentionOpen && mentionList.length > 0 ? `ai-data-mention-${mentionIdx}` : undefined,
                  }
                : {})}
              onFocus={loadDataFiles}
              onSelect={(e) => syncMention(e.currentTarget)}
              onBlur={() => setMention(null)}
              onChange={(e) => {
                setDropNote(null)
                setComposerText(e.target.value)
                syncMention(e.target)
              }}
              onPaste={(e) => {
                if (cmode) return // 整张画布的输入框不收附件
                // 粘贴截图 / 复制的文件：当附件收；粘的是文字就照常（不拦）
                const files = Array.from(e.clipboardData?.files ?? [])
                if (files.length === 0) return
                // 从表格 / 网页复制来的内容常常同时带一张渲染图和文字：有文字又只有图片时当文字粘贴，不拦
                const hasText = !!e.clipboardData?.getData?.('text/plain')
                if (hasText && files.every((f) => f.type.startsWith('image/'))) return
                e.preventDefault()
                e.stopPropagation()
                if (panel) addRefFiles(files)
                else addLooseFiles(files)
              }}
              onKeyDown={(e) => {
                e.stopPropagation()
                // 输入法组字中的按键归输入法。WebKit 先发 compositionend 再发那一下回车的 keydown，
                // 此时 isComposing 已经是 false，只剩 keyCode 229 认得出
                if (e.nativeEvent.isComposing || e.keyCode === 229) return
                if (mentionOpen) {
                  const n = mentionList.length
                  if (e.key === 'Escape') {
                    e.preventDefault()
                    mentionDismissed.current = mention!.start
                    setMention(null)
                    return
                  }
                  if (n > 0 && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
                    e.preventDefault()
                    setMentionIdx((i) => (i + (e.key === 'ArrowDown' ? 1 : n - 1)) % n)
                    return
                  }
                  if (n > 0 && (e.key === 'Enter' || e.key === 'Tab') && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
                    e.preventDefault()
                    chooseMention(mentionList[Math.min(mentionIdx, n - 1)]!)
                    return
                  }
                }
                // 回车发送（⌘ / Ctrl+回车照旧可发）；Shift / Alt+回车换行
                if (e.key === 'Enter' && !e.shiftKey && !e.altKey) {
                  e.preventDefault()
                  void send({ source: 'composer' })
                }
              }}
              className={cn(
                'relative block w-full resize-none bg-transparent text-base leading-5 [grid-area:content]',
                // 占位是要读的字：ink-3，与其它输入框同一档（faint 只给装饰 / 禁用）
                'min-h-10 self-start text-ink outline-none placeholder:text-ink-3',
              )}
            />
            <div className="relative flex h-[26px] min-w-0 items-center gap-0.5 [grid-area:start]">
              <AttachButton
                disabled={attachOff}
                title={attachOff ? (noAgent ? ai('panel.attachOffNoAgent') : panel ? ai('panel.attachOffFull', { max: ATTACH_MAX }) : ai('panel.attachOffNoTarget')) : undefined}
                onFiles={panel ? addRefFiles : addLooseFiles}
              />
              <DrawButton drawing={drawing} access={drawAccess} />
              <AgentPills panel={panel} modelOnly={cmode || vmode} element={element} axes={axes} scope={scope} scopes={scopes} />
            </div>
            <div className="relative flex items-center self-end [grid-area:end]">
              {/* 快捷键只说一次：发送钮的气泡里已经有「↵」，输入框上不再常驻一枚键帽（打磨 A5） */}
              <Tip label={stopShown ? ai('panel.abort') : finishingHere ? ai('panel.finishing') : ai('panel.send', { key: '↵' })}>
                <Button
                  variant="primary"
                  size="icon-sm"
                  data-ai-send={stopShown ? 'stop' : 'send'}
                  className="relative h-[26px] w-[26px]"
                  // 运行中时按钮是「中止」：未确认的提交 / 账本恢复状态 / 指令超限都不该把中止也禁掉（任务就在跑，用户要能停它）
                  // `noAgent`（最后一个可用 agent 被停用 / 可执行文件消失）只影响「发送」：任务还在跑时「中止」是唯一的停止入口，不能被它禁掉
                  disabled={
                    judgingText
                      ? false
                      : routesToData
                      ? dataBusy || !composerText.trim() || composerText.length > MAX_ASSISTANT_INSTRUCTION
                      : route === 'judge'
                      ? !hasText || composerText.length > MAX_ASSISTANT_INSTRUCTION
                      : cmode
                      ? noAgent || arrangeBusy || !cprompt.trim() || cprompt.length > MAX_ASSISTANT_INSTRUCTION
                      : vmode
                      ? noAgent || (drawing && drawNeedsOwnAi) || planBusy || !vprompt.trim() || vprompt.length > MAX_ASSISTANT_INSTRUCTION
                      : !panel ||
                    (runningHere
                      ? false
                      : noAgent || !!submission || finishingHere || planBusy || !prompt.trim() || ledgerState !== 'ok' || tooLarge)
                  }
                  aria-busy={sending || stopShown || undefined}
                  onClick={judgingText ? () => judgeAbort.current?.abort() : stopShown ? stopRunning : () => send({ source: 'composer' })}
                  aria-label={stopShown ? ai('panel.abort') : finishingHere ? ai('panel.finishing') : ai('panel.sendAria')}
                >
                  <SendStopGlyph stop={stopShown} busy={sending || stopShown} />
                </Button>
              </Tip>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

/**
 * 发送 ↔ 中止的图标（§6.5）：26px 黑圆里，↑ 与 9px 圆角方块（图标集的 Square 填实）叠在同一格交叉淡化——**不缩放**
 * （此前 scale-50 换形，小钮上像一跳）。进行中多一圈 1px 的弧线绕着转：它是「中止」这个状态的一部分
 * （说明此刻点下去是停），不是第二个「还活着」信号——那仍只有转录里的状态行（宪法第十八节）。
 */
function SendStopGlyph({ stop, busy }: { stop: boolean; busy: boolean }) {
  const cls = (shown: boolean) =>
    cn('col-start-1 row-start-1 transition-opacity duration-base', shown ? 'opacity-100' : 'opacity-0')
  return (
    <>
      <span className="grid place-items-center" aria-hidden>
        <ArrowUp size={ICON_SIZE.sm} className={cls(!stop)} />
        {/* 图标集里的 Square 填实：12px 的格里画出来约 9px 见方、圆角约 2px */}
        <Square size={ICON_SIZE.sm} className={cn('fill-current', cls(stop))} />
      </span>
      {busy && (
        <span
          aria-hidden
          data-ai-orbit
          className="pointer-events-none absolute inset-[3px] animate-spin rounded-full border border-surface/25 border-t-surface"
        />
      )}
    </>
  )
}

const NO_REFS: readonly AttachItem[] = []

/** 拖入文件之后输入框上方那一句说明的文案键（`dropNote` 的闭集） */
const DROP_NOTE_KEY = {
  notProjectData: 'dataChat.dropNotProjectData',
  notImage: 'dataChat.dropNotImage',
  imageNeedsFigure: 'dataChat.dropImageNeedsFigure',
  copied: 'dataChat.dropCopied',
} as const

/** 一次加文件的结局 → 至多一句话（没有任何一种结局会卡住发送）；非图片的文件静默忽略 */
/** 参考图只收位图（后端 `referenceimage` 认 PNG / JPEG / WebP 位图）：按文件头判，不看 `File.type` / 后缀 */
async function isReferenceRaster(file: File): Promise<boolean> {
  try {
    const mime = sniffImageMime(new Uint8Array(await file.slice(0, 16).arrayBuffer()))
    return mime === 'image/png' || mime === 'image/jpeg' || mime === 'image/webp'
  } catch {
    return false
  }
}

/** Blob → base64 文字（不带 `data:` 头）；读不了就抛 */
function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).split(',')[1] ?? '')
    r.onerror = () => reject(r.error)
    r.readAsDataURL(blob)
  })
}

function noteRefAdd(r: AddSummary): void {
  const key = r.tooLarge ? 'attachTooLarge' : r.uploadFailed ? 'attachUploadFailed' : r.overflow ? 'attachOverflow' : null
  if (key) useUiStore.getState().setStatus(msg(`status.${key}`, undefined, 'ai'), 'info')
}

/** 输入框工具行里的回形针：点开选文件（任意格式）。粘贴 / 拖入由输入框自己接，走同一个 `onFiles`；已附的文件在输入框上方的预览行里 */
function AttachButton({ disabled, title, onFiles }: { disabled: boolean; title?: string; onFiles: (files: File[]) => void }) {
  useTranslation('ai')
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        data-ai-attach-input
        onChange={(e) => {
          onFiles(Array.from(e.target.files ?? []))
          e.target.value = '' // 同一个文件删了再选也要触发
        }}
      />
      <Tip label={ai('panel.attachTip')}>
        <button
          type="button"
          data-ai-attach-btn
          disabled={disabled}
          title={title}
          aria-label={ai('panel.attachAria')}
          onClick={() => input.current?.click()}
          className={cn(
            'grid size-[26px] shrink-0 place-items-center rounded-sm border-0 bg-transparent text-ink-2',
            'outline-none transition-colors duration-fast hover:bg-surface-hover hover:text-ink focus-visible:focus-ring',
            'disabled:cursor-not-allowed disabled:opacity-40',
          )}
        >
          <Paperclip size={ICON_SIZE.sm} aria-hidden />
        </button>
      </Tip>
    </>
  )
}

/** 附了图、当前模型确定看不了图：一句话 + 一个直接换过去的按钮；找不到能换的就只说一句。判不出的模型不出现这一行 */
function NoVisionNote() {
  useTranslation('ai')
  const { caps, cur, model, active } = useAgentChoice()
  if (!modelSeesNothing(cur, model)) return null
  const choice = findSightedChoice(caps, active)
  const switchTo = () => {
    if (!choice) return
    const st = useAiStore.getState()
    if (choice.kind === 'connection') st.setConnection(choice.id)
    else st.setAgent(choice.id as AiAgentId)
    st.setModel(choice.id as AiAgentId, choice.model)
  }
  return (
    <p data-ai-draft-note="no-vision" className="mb-1.5 px-1 text-center text-xs text-ink-3">
      {choice ? ai('panel.attachNoVision') : ai('panel.attachNoVisionOnly')}
      {choice && (
        <button
          type="button"
          data-ai-attach-switch
          onClick={switchTo}
          className="rounded-sm text-accent outline-none hover:underline focus-visible:focus-ring"
        >
          {ai('panel.attachSwitch', { model: choice.model })}
        </button>
      )}
    </p>
  )
}

type TargetProps = {
  panel: PanelObject
  element: ManifestElement | null
  axes: ManifestElement | null
  scope: AiScope
  scopes: AiScope[]
}

/**
 * 上下文带（§6.5）：输入框**上方**一条 30px 的玻璃带，里面一枚「● 目标 · 作用范围」chip——发送前这一行
 * 独立回答「按下去会改什么」。点开是作用范围与执行器的详情弹层。作用范围只在这里说一次（打磨 L6）。
 * 带的下沿压在输入框后面 10px，看上去像从输入框里长出来的一截。
 */
function ContextBand(props: TargetProps) {
  useTranslation('ai')
  const { panel, element, axes, scope } = props
  // 元素名是引擎发来的散文，过 engineLabel 换成当前语言；面板名是用户内容
  const targetText =
    scope === 'element' && element
      ? engineLabel(element.label)
      : scope === 'axes' && axes
        ? engineLabel(axes.label)
        : (panel.name ?? panel.fileId)
  return (
    <div
      data-ai-context
      className="mx-3 -mb-2.5 flex h-10 items-start rounded-t-lg bg-glass px-1.5 pt-[3px] backdrop-blur-lg"
    >
      <Popover
        width={288}
        align="start"
        side="top"
        returnFocusTo={composerInput}
        trigger={
          <button
            type="button"
            data-ai-target
            aria-label={ai('panel.targetAria', { target: targetText })}
            className={cn(
              'flex h-6 min-w-0 max-w-full items-center gap-1.5 rounded-full px-2 text-left text-sm',
              'outline-none transition-colors duration-fast hover:bg-surface-hover focus-visible:focus-ring data-[state=open]:bg-surface-active',
            )}
          >
            <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-accent" />
            <span className="min-w-0 truncate text-ink">{targetText}</span>
            <span className="shrink-0 text-ink-3">· {scopeLabel(scope)}</span>
          </button>
        }
      >
        <ScopeAgentContent {...props} />
      </Popover>
    </div>
  )
}

/**
 * 工具行的两颗文字胶囊（§6.5，2026-10-16 推理强度改版）：「执行器 · 模型」与「推理 强度」常驻在输入框底栏，
 * 一个点开作用范围 / 模型详情，一个点开推理强度菜单。同一套胶囊语言：26 高、12px、无底，hover / 打开时
 * ink 4% 底，不带彩色点，尾部一枚 12px 向下的小箭头。
 * 写的是**这一刻真的会派给谁**，不是用户存着的首选值。探测中 / 没有可用 Agent 时不摆（上下文带与说明条说）。
 */
/**
 * 最近一次去处由 AI 判断时，结果旁边很淡的一句（ADR 0236 §三）：「想改当前这张图？」/「想从数据出新图？」。点了就把那句话转过去；
 * 下一次发送就消失。不是按钮样式：一行小字链接，右对齐在用户那句话的一侧。
 */
function RerouteHint({ to, onClick, label }: { to: 'edit' | 'data'; onClick: () => void; label?: string }) {
  return (
    <button
      type="button"
      data-ai-reroute={to}
      onClick={onClick}
      className="-mt-2 self-end rounded-sm text-sm text-ink-3 underline-offset-2 outline-none transition-colors duration-fast hover:text-ink-2 hover:underline focus-visible:focus-ring"
    >
      {label ?? ai(to === 'edit' ? 'dataChat.reroute.toEdit' : 'dataChat.reroute.toData')}
    </button>
  )
}

const COMPOSER_PILL_CLASS = cn(
  'inline-flex h-[26px] min-w-0 items-center gap-1 rounded-sm border-0 bg-transparent px-2 text-sm text-ink-2',
  'outline-none transition-colors duration-fast hover:bg-surface-hover hover:text-ink',
  'focus-visible:focus-ring data-[state=open]:bg-surface-hover data-[state=open]:text-ink',
)

/** 输入框（模型菜单收起后焦点回到这里）；稳定锚点 `data-ai-input` */
const composerInput = (): HTMLElement | null => document.querySelector<HTMLElement>('textarea[data-ai-input]')

function AgentPills({ panel, modelOnly, ...rest }: Omit<TargetProps, 'panel'> & { panel: PanelObject | null; modelOnly: boolean }) {
  useTranslation('ai')
  const { active, cur, model, activeConn } = useAgentChoice()
  // 整张画布（ADR 0235）与矢量选区的回合也用输入框里选的 AI 与模型：弹层里只有「AI 与模型」，没有作用范围
  if ((!panel && !modelOnly) || !active || !cur) return null
  return (
    <>
      <Popover
        width={288}
        align="start"
        side="top"
        returnFocusTo={composerInput}
        trigger={
          <button
            type="button"
            data-ai-pill="model"
            aria-label={ai('panel.agentModel')}
            title={modelText(cur, model)}
            className={COMPOSER_PILL_CLASS}
          >
            {/* 提供方用 logo 表示、不再写「ChatGPT ·」这样的字；全名在 title 里 */}
            <BrandLogo logo={activeConn?.logo ?? cur.icon_key} size={14} />
            <span className="min-w-0 truncate">{model ? modelLabel(cur, model) : cur.display_name}</span>
            <ChevronDown size={ICON_SIZE.xs} aria-hidden className="shrink-0 opacity-70" />
          </button>
        }
      >
        {panel ? <ScopeAgentContent panel={panel} {...rest} /> : <AgentModelSection />}
      </Popover>
      <EffortPill />
    </>
  )
}

/**
 * 推理强度菜单：每档一行「名称 + 一句说明」，当前档左侧一枚蓝色 ✓，默认档挂灰色「默认」小标。
 * 档位来自 caps 的真实数组，一格一个值——选中写的就是 `efforts[i]`，绝不生成数组里没有的值。
 * 只有一档时菜单照开（一行，已选中），不装成能选的样子；一档都没有时胶囊整颗不出现。
 */
export function EffortPill() {
  useTranslation('ai')
  const { active, cur, model, effortList, effortIndex } = useAgentChoice()
  if (!active || !cur || effortList.length === 0) return null
  const current = effortList[effortIndex]
  // 「默认」小标跟着型号走：该型号自己的默认档，没声明才用 Agent 级默认
  const defaultEffort = modelDetail(cur, model)?.default_effort ?? cur.default_effort
  return (
    <Menu
      align="start"
      side="top"
      width={248}
      fixedWidth
      trigger={
        <button type="button" data-ai-pill="effort" aria-label={ai('panel.effort')} className={COMPOSER_PILL_CLASS}>
          <span className="min-w-0 truncate">{ai('panel.effortPill', { effort: effortLabel(current) })}</span>
          <ChevronDown size={ICON_SIZE.xs} aria-hidden className="shrink-0 opacity-70" />
        </button>
      }
    >
      <MenuRadioGroup
        data-ai-effort="menu"
        value={current}
        onValueChange={(v) => useAiStore.getState().setEffort(active, v)}
      >
        {effortList.map((e) => (
          <MenuRadioItem
            key={e}
            value={e}
            data-ai-effort-item={e}
            description={effortDescription(e)}
            tag={e === defaultEffort ? ai('panel.effortDefault') : undefined}
          >
            {effortLabel(e)}
          </MenuRadioItem>
        ))}
      </MenuRadioGroup>
    </Menu>
  )
}

const modelText = (info: AiAgentCaps, model: string) =>
  model ? `${info.display_name} · ${modelLabel(info, model)}` : info.display_name

export function ScopeAgentContent({ panel, element, axes, scope, scopes }: TargetProps) {
  useTranslation('ai')

  return (
    <div className="flex flex-col gap-2">
      <div>
        {/* 标题与路径同一行：左边说「这是什么」，右边说「现在指向谁」，
            视线不用在分段控件上下来回跳 */}
        <div className="mb-1 flex min-w-0 items-center gap-2">
          <p className="shrink-0 text-xs font-medium text-ink-2">{ai('panel.scopeTitle')}</p>
          <div className="min-w-0 flex-1 text-right">
            <Breadcrumb panel={panel} element={element} axes={axes} scope={scope} />
          </div>
        </div>
        <Segmented
          className="w-full"
          ariaLabel={ai('panel.scopeTitle')}
          value={scope}
          onChange={(v) => useAiStore.getState().setScope(v)}
          items={scopeItems().filter((i) => scopes.includes(i.value))}
        />
      </div>
      <AgentModelSection />
    </div>
  )
}

/** 「AI 与模型」选择（候选列表 / 静态一行 / 缺件的恢复路径）：作用范围弹层与整张画布回合的弹层共用 */
function AgentModelSection() {
  useTranslation('ai')
  const { caps, usable, conns, activeConn, active, cur, model } = useAgentChoice()
  const view = hasConnectionView(caps)

  // 候选总数：每个执行器的型号数（清单为空 = 跟随 CLI 默认，算一项），记忆里已下架的当前值再算一项。
  // 只有一项可选时不摆一个选不动的选择器（见下）。
  const optionCount = (view ? conns : usable).reduce((n, a) => {
    const stale = a.id === active && model && !a.models.includes(model) ? 1 : 0
    return n + Math.max(1, a.models.length) + stale
  }, 0)

  return (
    <>
      {caps == null ? (
        <p className="text-xs text-ink-3">{ai('panel.probing')}</p>
      ) : (view ? conns.length === 0 : usable.length === 0) ? (
        /* 缺件是**错误恢复路径**，不能因为「减负」被折叠掉 */
        <div className="flex flex-col gap-1">
          <p className="text-xs leading-relaxed text-ink-3">{view ? ai('panel.noAi') : ai('panel.noCli')}</p>
          <div>
            <Button
              data-ai-open-settings
              data-ai-connect-open={view ? '' : undefined}
              variant="secondary"
              size="sm"
              onClick={() => requestConnectAi()}
            >
              {view ? ai('panel.connectAi') : ai('panel.openAiSettings')}
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {/* 执行器与模型：两级选择器（第一级执行器家族，第二级型号；`ModelPicker`）。
              **只是呈现**：底下仍是 aiStore 的两个字段（agent / models[agent]），选中一项时
              各写各的，切回另一个 Agent 时它自己的模型记忆还在。
              只有一项可选时不摆一个选不动的选择器（旧执行器视图；连接视图的选择器底部有「连接更多 AI…」，要常驻）：**但那一项写的是什么仍要看得见**，
              退成一行静态文字。连模型名都没有（跟随 CLI 默认）时整块不出现——执行器是谁，
              工具行的胶囊上已经写着了 */}
          {view ? (
            // 连接视图：「AI 与模型」是一个列表（与设置里的连接列表同一种样子），不再「下拉里套二级菜单」
            <div data-ai-agent-model="select" className="flex min-w-0 flex-col gap-1">
              <span className="text-xs text-ink-2">{ai('panel.aiModel')}</span>
              <ConnectionModelList connections={conns} active={active ?? ''} model={model} />
            </div>
          ) : optionCount > 1 ? (
            <div data-ai-agent-model="select" className="flex min-w-0 items-center gap-2">
              <span className="shrink-0 text-xs text-ink-2">{ai('panel.agentModel')}</span>
              <ModelPicker usable={usable} active={active ?? ''} model={model} />
            </div>
          ) : (
            cur &&
            model && (
              <div data-ai-agent-model="static" className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 text-xs text-ink-2">{view ? ai('panel.aiModel') : ai('panel.agentModel')}</span>
                <span className="flex min-w-0 flex-1 items-center gap-1.5 text-xs text-ink" title={model}>
                  {activeConn ? (
                    <BrandLogo logo={activeConn.logo} size={16} />
                  ) : (
                    <FamilyIcon iconKey={cur.icon_key} />
                  )}
                  <span className="truncate">{`${cur.display_name} · ${modelLabel(cur, model)}`}</span>
                </span>
              </div>
            )
          )}
        </div>
      )}
    </>
  )
}

/**
 * 推理强度的显示名。**这是开集**——档位由本机 CLI 声明，后端会把用户配置里
 * 的自定义档位原样带上来（实测 codex 的 xhigh 就是这么来的）。查不到就回退
 * 原文，绝不因为「表里没有」而把一个真实存在的档位显示成空白。
 */
function effortLabel(value: string | undefined): string {
  if (!value) return ''
  return translate(`effortLabel.${value}`, { ns: 'ai', defaultValue: value })
}

/** 档位的一句说明；开集，表里没有的档位不编说明（菜单里只显示名称） */
function effortDescription(value: string): string | undefined {
  const text = translate(`effortDesc.${value}`, { ns: 'ai', defaultValue: '' })
  return text || undefined
}

/** 旧名保留：右栏 tab 仍按 AiPanel 引用这个面板 */
export const AiPanel = AssistantPanel

/** 面板 / 子图 / 元素——当前作用范围那一段加重，其余留灰 */
function Breadcrumb({
  panel,
  element,
  axes,
  scope,
}: {
  panel: PanelObject
  element: ManifestElement | null
  axes: ManifestElement | null
  scope: AiScope
}) {
  const crumbs: { level: AiScope; text: string }[] = [
    { level: 'figure', text: panel.name ?? panel.fileId },
    ...(axes ? [{ level: 'axes' as const, text: engineLabel(axes.label) }] : []),
    ...(element ? [{ level: 'element' as const, text: engineLabel(element.label) }] : []),
  ]
  return (
    <p className="truncate text-xs">
      {crumbs.map((c, i) => (
        <span key={c.level}>
          {i > 0 && <span className="mx-1 text-ink-3">/</span>}
          <span className={c.level === scope ? 'text-ink' : 'text-ink-3'}>{c.text}</span>
        </span>
      ))}
    </p>
  )
}


/**
 * 「还没有连接 AI」这一行在老用户升级时的样子（ADR 0209 §六，维护者 2026-11-26 选 a）：本机装着 Codex（原来多半靠它的
 * ChatGPT 登录）、ChatGPT 登录默认开（Codex 登录随之不再列出）、还没用 ChatGPT 登录过 → 同一句话，按钮直接是
 * 「Continue with ChatGPT」，登录的等待提示 / 失败选择题（含「改用 Codex 登录」）就在这一行里，与「连接 AI」里同一个 `useSiwcLogin`。
 * 不加说明文字。
 */
function siwcUpgradeVendorOf(caps: ReturnType<typeof useAiStore.getState>['caps']): AiVendor | undefined {
  if (!caps || !hasConnectionView(caps)) return undefined
  if (!caps.agents.find((a) => a.id === 'codex')?.installed) return undefined
  return (caps.vendors ?? []).find((v) => (v.methods ?? []).some((m) => m.kind === 'siwc' && m.available !== false))
}

function SiwcUpgradeNotice({ vendor }: { vendor: AiVendor }) {
  const method = (vendor.methods ?? []).find((m) => m.kind === 'siwc')!
  const flow = useSiwcLogin(vendor, method, () => undefined, { quiet: true })
  // 每个状态只突出一件事：没登录 = 一颗按钮；等浏览器 = 「取消」+ 一行灰字；失败 = 按钮 + 一行灰字（原因 · 改用 Codex 登录）。
  // 不套说明条、不画图标、不加字（维护者 11-26：之前那版「杂乱、不简洁」）
  return (
    <div data-ai-no-agent data-ai-siwc-upgrade className="mb-3 flex flex-col items-center gap-1.5 px-2 pt-1 text-center">
      {flow.button}
      {flow.hint}
    </div>
  )
}
