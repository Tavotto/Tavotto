import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronRight, Pencil, RefreshCw, Sparkles, Wrench, type IconComponent } from '@/components/ui/icons'
import { ICON_SIZE, IconSlot as RowIconSlot } from '@/components/ui/Icon'
import { ThinkingOrb, type OrbForm } from '@/components/ui/ThinkingOrb'
import { TaskChecklist, type TaskStep } from '@/components/ui/TaskChecklist'
import { SwapText } from '@/components/ui/SwapText'
import { t as translate } from '@/i18n'
import enAi from '@/i18n/locales/en-US/ai.json'
import { formatTime } from '@/i18n/format'
import { connectionAgent, type AiConnection } from '@/lib/api'
import { useConnectionCheck } from '@/hooks/useConnectionCheck'
import { doneSummary } from '@/lib/aiDoneSummary'
import { actionForReason, reasonOfAgentError, type ConnAction } from '@/lib/connectionCheck'
import { splitNoticeText } from '@/lib/noticeText'
import { cn } from '@/lib/utils'
import { DATA_FIGURE_TASK, sessionAgentLabel, useAiStore, type AiSession } from '@/store/aiStore'
import { useAgentConfirmStore } from '@/store/agentConfirmStore'
import { currentConnection, requestCheckConnection, requestConnectAi } from '@/store/connectAiStore'
import { Button, IconButton } from '../ui/Button'
import { Reveal } from '../ui/Field'
import { Notice } from '../ui/Notice'
import { AttachmentBubble } from './AttachCards'
import { ConfirmCardSlot } from './ConfirmCard'
import { CopyAction } from './CopyAction'
import { DiffView } from './DiffView'
import { EditDependencyNotice } from './EditDependencyNotice'
import { ExportedFiles } from './ExportedFiles'
import { LegendLabelNotice } from './LegendLabelNotice'
import { Markdown } from './Markdown'
import { revertSession } from './revertSession'
import { SentButFailed } from './SentButFailed'
import { TraceDetails } from './TraceDetails'
import { manualHow, startCliUpdate, updatableInApp, useCliUpdateError, useCliUpdateRunning } from './cliUpdate'
import { agentErrorKey, AGENT_ERROR_ACTION, fixedByConnection, formatDuration, groupEntries, splitConclusion, spanOf, statusLabel, type Step } from './transcriptModel'

/**
 * 改图助手的转录（2026-10-07 设计审计 §6.1 / §6.2，宪法第十八节「2026-10-07 重做」）：从「一轮一张卡」改成「一段对话」。
 *
 * - **用户消息**：右对齐、自适应宽度的气泡（12px 圆角、surface-hover 底、type-reading），超过 3 行折叠；
 *   目标 · 时刻与「复制 / 重新发送」只在 hover / 键盘聚焦时浮出。
 * - **助手回答**：不装卡，ink 正文直接坐在面板上（`Markdown`）。
 * - **过程**（思考 / 动作）是环境级：默认折成一行「已思考 6s · 4 步」，图标列 hover 时换成 chevron；
 *   进行中那一行就是最新一步的原位替换（text-shimmer）。展开后每步一行（耗时右对齐），动作行可再展开看完整参数。
 * - **改了脚本**是显著级：`DiffView` 那张有边框的卡。
 * - 失败是 danger 的 `Notice`，带「重试」；状态行「Codex · 已完成 · 18s」收尾。
 * 节奏由列表容器管（`--item-gap` 8 / `--turn-gap` 16，见 AiPanel），这里的块都不带外边距。
 */

const ai = (key: string, values?: Record<string, unknown>) => translate(key, { ns: 'ai', ...(values ?? {}) })

/** 这次会话背后那份 CLI 对应的订阅连接（`route = cli:<agent>`）；不是订阅（第三方接口 / 内置）→ undefined */
const useSubscriptionOf = (agent: string): AiConnection | undefined =>
  useAiStore((s) => s.caps?.connections?.find((c) => c.route === `cli:${agent}` && connectionAgent(c) === agent))

/**
 * 「这个型号要新版 Codex」失败卡的唯一主按钮（一句话 + 一个按钮）：能点一下更新就「更新 Codex」（完成后 `cli_update` 消失、
 * 主按钮回到「重试」）；点不了就「换回默认型号」（当前选的已经是默认型号就不给）；两样都没有才是「重试」。
 */
function ModelUnavailableAction({
  session,
  onRetry,
  canRetry,
}: {
  session: AiSession
  onRetry: (s: AiSession) => void
  canRetry: boolean
}) {
  const conn = useSubscriptionOf(session.agent)
  const current = useAiStore((s) => (conn ? s.models[conn.id] : undefined))
  const running = useCliUpdateRunning(session.agent)
  const name = useAiStore((s) => s.caps?.agents.find((a) => a.id === session.agent)?.display_name) ?? session.agentLabel
  if (updatableInApp(conn?.cli_update) || running) {
    return (
      <Button data-ai-cli-update-card size="sm" disabled={running} onClick={() => startCliUpdate(session.agent)}>
        {ai(running ? 'cliUpdate.running' : 'cliUpdate.action', { agent: name })}
      </Button>
    )
  }
  const back = conn?.default_model && conn.default_model !== current ? conn.default_model : null
  if (conn && back) {
    const label = conn.model_details?.find((d) => d.id === back)?.display_name || back
    return (
      <Button
        data-ai-model-switch-back
        size="sm"
        onClick={() => {
          useAiStore.getState().setConnection(conn.id)
          useAiStore.getState().setModel(conn.id, back)
        }}
      >
        {ai('cliUpdate.switchBack', { model: label })}
      </Button>
    )
  }
  return canRetry ? (
    <Button data-ai-retry size="sm" onClick={() => onRetry(session)}>
      {ai('panel.retry')}
    </Button>
  ) : null
}

/** 改动是直接落盘的，措辞不能像「待应用的预览」 */
function statusText(s: AiSession): string {
  if (s.task?.task_type === DATA_FIGURE_TASK) return dataFigureStatusText(s)
  if (s.status === 'running' && s.stalledS != null) return ai('session.stalled', { seconds: s.stalledS })
  if (s.status === 'running') return ai(s.task?.phase === 'correcting' ? 'session.correcting' : (onlySideTools(s) || (s.chat && !s.chatEdited)) && s.stage?.step !== 'edit' ? 'session.answering' : 'session.running')
  // 带任务结局时只翻译 `task.outcome`（检查本身在后端）；其余组合与无 task 一律走原逻辑。
  // completed + 没改动（Agent 判定不必改，后端 `test_unchanged_copy_commits_nothing`）**有意**落到 `doneNoChange`：
  // 「已完成，脚本没有变化」就是这个结局的准确翻译；没写回就没有渲染层核对，说「数据核对一致」反而是假话
  const outcome = s.task?.outcome
  if (outcome === 'needs_input' && s.task?.unmet?.some((item) => item.reason_code === 'dependency_decision')) return ai('dependency.waiting')
  if (s.status === 'done')
    return doneSummary({
      changed: s.changed,
      outcome,
      corrections: s.task?.corrections,
      layout_written: s.task?.layout_written,
      run_settings_written: s.task?.run_settings_written,
      exports: s.task?.exports,
      outward: s.task?.outward,
    })
  // AI 这一侧没跑成的失败不是「没通过写回前检查」：走通用的「失败」
  if (s.status === 'failed' && !s.changed && !s.task?.layout_written && !s.task?.exports?.length && !s.task?.run_settings_written && !s.task?.outward?.length && outcome === 'failed' && !agentErrorKey(s.error)) return ai('session.taskRejected')
  if (s.status === 'reverted') return ai('session.reverted')
  return statusLabel(s.status)
}

/** 从数据出图（TAF Phase 5c）的状态行：只翻译 `task.outcome`；失败走通用的「失败」 */
const EDIT_STEPS = ['read', 'edit', 'verify'] as const

/** 原生工具里读、改、跑脚本的那几个；其余登记了名字的是按需工具与问答 */
const SCRIPT_TOOLS = new Set(['read_file', 'create_file', 'write_file', 'append_file', 'edit_file', 'check', 'run_python'])

function onlySideTools(s: AiSession): boolean {
  const used = (s.entries ?? []).filter((e) => e.kind === 'action').map((e) => parseAction(e.text).raw)
  return used.some((name) => name === 'more_tools' || NAMED_TOOLS.has(name)) && !used.some((name) => SCRIPT_TOOLS.has(name))
}

/** 改图会话的三步（后端 `ai_bridge._EditStage` 的事实）：进行中按 `stage` 勾；改成功收尾 = 全勾（对话里改完后不再画它，见 `Turn` 的 `tidy`）；其余（没改 / 失败 / 历史里的旧会话）不画 */
export function editSteps(s: AiSession): TaskStep[] | null {
  const ok = s.status === 'done' && s.changed && !!s.stage
  if (s.status !== 'running' && !ok) return null
  // 只用过分享 / 回复 / 环境变量 / 查期刊这类按需工具、没碰脚本：不摆「读脚本 / 改脚本 / 出图核对」
  if (!ok && onlySideTools(s) && s.stage?.step !== 'edit') return null
  // 聊天 / 提问落回来的一轮：真动了脚本（走到「改脚本」）才画清单，只是回答就不出一张一闪而过的清单
  if (s.chat && !ok && !s.chatEdited && s.stage?.step !== 'edit') return null
  const at = ok ? EDIT_STEPS.length : EDIT_STEPS.indexOf(s.stage?.step ?? 'read')
  const round = s.stage?.round ?? 1
  return EDIT_STEPS.map((id, i) => ({
    id,
    label: ai(`session.steps.${id}`),
    state: i < at ? 'done' : i === at ? 'active' : 'pending',
    ...(i === at && round > 1 ? { meta: ai('session.round', { n: round }) } : {}),
  }))
}

function dataFigureStatusText(s: AiSession): string {
  if (s.status === 'running') return ai('session.dataFigureRunning')
  if (s.unconfirmed) return ai('session.dataFigureUnconfirmed')
  const script = s.task?.script ?? ''
  switch (s.task?.outcome) {
    case 'completed':
      return ai('session.dataFigureDone', { script })
    case 'partial':
      return ai('session.dataFigurePartial', { script })
    case 'needs_input':
      return ai('session.dataFigureNeedsInput')
    case 'failed':
      // 提交后验证失败但文件已建（`script` 在）：如实说出，别让人以为什么都没发生
      return script ? ai('session.dataFigureFailedWritten', { script }) : statusLabel(s.status)
    default:
      return statusLabel(s.status)
  }
}

const failedStatus = (s: AiSession) => s.status === 'failed' || s.status === 'timeout'


/** 连接类失败的一句话（带连接名、不带句号）；认得的原因各一句，其余「连不上这个地址」 */
function connReasonText(reason: string | null, name: string): string {
  switch (reason) {
    case 'unauthorized':
      return ai('notice.conn.unauthorized', { name })
    case 'quota':
      return ai('notice.conn.quota', { name })
    case 'no_model':
      return ai('notice.conn.no_model', { name })
    case 'hosted':
      return ai('notice.conn.hosted', { name })
    default:
      return ai('notice.conn.unreachable', { name })
  }
}

/** 按钮上的字 */
function connActionText(a: ConnAction): string {
  switch (a) {
    case 'refill_key':
      return ai('notice.refillKey')
    case 'switch_ai':
      return ai('notice.switchAi')
    case 'edit_model':
      return ai('notice.editModel')
    case 'edit_address':
      return ai('notice.editAddress')
    case 'check':
      return ai('notice.checkConnection')
  }
}

/* ------------------------------------------------------------------ 一轮 */

export function Turn({
  session,
  onResend,
  onRetry,
  canResend,
  canRetry,
  onCancel,
  onRetryStalled,
}: {
  session: AiSession
  /** 把这条提示词按当前的作用范围再发一次（气泡上的「重新发送」：用户此刻的选择就是新的目标） */
  onResend: (prompt: string) => void
  /** 失败的这一轮原样重试：**钉在这一轮自己的目标上**，不跟着此刻的选择走（Codex #827 P1） */
  onRetry: (session: AiSession) => void
  canResend: boolean
  /** 只在发起这一轮的那张图上给「重试」：同一脚本的兄弟面板也看得到这一轮，但重试不能改到别的面板上（Codex #827 P1） */
  canRetry: boolean
  /** 「AI 没有动静」时的两个动作（只在运行中且收到 `ai.stalled` 时出现）：取消这一轮 / 取消后原样重来；不给 = 不出按钮 */
  onCancel?: (session: AiSession) => void
  onRetryStalled?: (session: AiSession) => void
}) {
  useTranslation('ai')
  const caps = useAiStore((s) => s.caps)
  const running = session.status === 'running'
  // 正停在确认卡上：清单收起、状态行说「等待你确认」且不扫光（没有东西在跑）
  const waiting = useAgentConfirmStore((s) => running && !!s.cards[session.id])
  // 「取工具」那一步是内部动作，不给看
  // 已归类的失败由失败卡用一句话说明：Codex 自拼的那句原始报错（`unexpected status 404…`，后端按同一个前缀归类）不在正文里重复，收进「详情」
  const agentError = agentErrorKey(session.error)
  const rawFailure = agentError ? session.entries.findLast((e) => e.kind === 'message' && /^unexpected status \d{3}\b/.test(e.text)) : undefined
  const groups = groupEntries(
    session.entries.filter((e) => e !== rawFailure && !(e.kind === 'action' && parseAction(e.text).raw === 'more_tools')),
    session.finishedAt,
  )
  const failed = failedStatus(session)
  const total = session.finishedAt != null ? session.finishedAt - session.startedAt : null
  let lastProcess = -1
  groups.forEach((g, i) => {
    if (g.type === 'process') lastProcess = i
  })

  // 任务结局卡（TAF）：只翻译 `task.outcome`。done+partial 是 warn，done+failed+changed 是 danger（回滚用 DiffView 上的按钮）
  const outcome = session.task?.outcome
  const dependencyCard = session.task?.task_type === 'figure_edit' && outcome === 'needs_input'
    ? session.task.unmet?.find((item) => item.reason_code === 'dependency_decision')?.data
    : undefined
  const dataFigureTurn = session.task?.task_type === DATA_FIGURE_TASK
  const outcomeCard: 'partial' | 'failed' | null = dataFigureTurn
    ? null
    : session.status === 'done' && outcome === 'partial'
      ? 'partial'
      : session.status === 'done' && outcome === 'failed' && session.changed
        ? 'failed'
        : null
  // AI 这一侧没跑成（模型 / 连接 / Agent 进程 / 超时）：说具体原因，不落到「没通过写回前检查」——候选根本没写出来；原始码只进「详情」（`agentError` 在上面）
  const connCheck = useConnectionCheck()
  // 连接类失败：还没检查前按错误码说原因，检查过一次就按检查的结论说
  const connName = currentConnection()?.label ?? session.agentLabel
  const checkedOnce = connCheck.phase === 'failed'
  // 「Tavotto Agent」（内置 AI）：没有 Key 可重填、地址可改、也没有「检查连接」——不论哪种连接类失败，一句话 + 「换个 AI」（改用自己的 Key）
  const hostedConn = currentConnection()?.hosted === true
  const connReason = hostedConn ? 'hosted' : checkedOnce ? connCheck.reason : reasonOfAgentError(agentError)
  const connAction = hostedConn ? 'switch_ai' : actionForReason(connReason, checkedOnce)
  const runConnAction = (a: ConnAction) => {
    if (a === 'check') void connCheck.check()
    else if (a === 'switch_ai') requestConnectAi()
    else requestCheckConnection(a === 'refill_key' ? 'key' : a === 'edit_model' ? 'model' : 'url')
  }
  // 「型号要新版」且只能自己更新：怎么更新放进「详情」（正文只留一句）
  const cliUpdate = useSubscriptionOf(session.agent)?.cli_update
  const updateFailed = useCliUpdateError(session.agent)
  const manualDetail =
    agentError === 'agent_model_unavailable'
      ? (updateFailed ?? (cliUpdate?.action === 'manual' ? manualHow(cliUpdate) : null))
      : null
  const rejected =
    !agentError && session.status === 'failed' && outcome === 'failed' && !session.changed && !dataFigureTurn
  const unmetIds = (session.task?.unmet ?? []).map((u) => u.constraint_id)
  const unmetDetail = unmetIds.length ? [ai('notice.unmetHeading'), ...unmetIds].join('\n') : null
  // 从数据出图：没有 diff、没有回滚；partial / needs_input 各一张 warn 卡，failed 走下面通用的失败卡（正文 = error）
  const dataCard: 'partial' | 'needs_input' | null =
    dataFigureTurn && session.status === 'done' && (outcome === 'partial' || outcome === 'needs_input') ? outcome : null
  // 提交后验证失败、文件已经写进项目：danger 卡（不出重试——再来一次会建出 `_2`）；详情列 unmet id
  const failedWritten =
    dataFigureTurn && outcome === 'failed' && !!session.task?.script && !session.unconfirmed
  // 结果不确定（没收到答复，可能已经生成）：warn 卡 + 「查询结果」；不是失败卡
  const unconfirmedCard = dataFigureTurn && session.unconfirmed === true && session.status !== 'running'
  const preview = session.task?.preview
  const previewY = preview?.y?.[0]
  // 任务清单（用户 2026-11-26）：改脚本那条路进行中画三步；改成功了留着「全部做完」（卡不缩短），没改 / 失败就不画
  // 改完的一轮只留「一句结论 + 改动卡 + 一行状态」：清单、中间的话、思考与动作、执行记录都收进那一行（2026-12-22 用户）
  const tidy = !dataFigureTurn && ((session.status === 'done' && session.changed) || session.status === 'reverted')
  const steps = dataFigureTurn || waiting || tidy ? null : editSteps(session)
  const status = waiting ? ai('confirm.waiting') : statusText(session)
  const shimmer = running && !waiting
  const lastMessage = tidy ? groups.findLastIndex((g) => g.type === 'message') : -1
  const finalText = groups[lastMessage]
  const conclusion = finalText?.type === 'message' ? splitConclusion(finalText.text) : null

  const trace = (
    <TraceDetails
      taskRef={session.id}
      pj={session.project}
      running={running}
      settledKey={session.finalized}
      hidden={session.provisional}
    />
  )

  const errorNotice = !outcomeCard && !failedWritten && !unconfirmedCard && (failed || !!session.error)
  // 提示卡的标题已经写了「失败」：下面的状态行只画 agent 与耗时，不把同一个词再说一遍
  const statusInNotice = errorNotice && !rejected && !fixedByConnection(agentError)
  return (
    // 新的一轮落位：淡入 + 4px 上浮 + 0.985 缩放，弹簧收尾（settle-in，宪法第十八节）
    <div data-ai-session={session.status} data-ai-session-id={session.id} className="flex animate-settle-in flex-col gap-(--item-gap)">
      <UserBubble session={session} onResend={onResend} canResend={canResend} />

      {steps && (
        <TaskChecklist
          data-ai-edit-steps
          title={<SwapText text={statusText(session)} textClassName={running ? 'text-shimmer' : undefined} data-ai-status={session.status} />}
          steps={steps}
          // 过程行自己有思考小球、当前步有转圈：标题行留空位，不再多一样在动的（agy 审 2026-11-26）
          busyIcon={null}
        />
      )}

      {/* 接回来的运行中会话（刷新 / 重连 / 回切）：说清为什么没有过程输出，别让人以为卡住了 */}
      {session.restored && running && session.entries.length === 0 && (
        <p data-ai-restored className="text-sm text-ink-3">
          {ai('session.restoredNote')}
        </p>
      )}

      {tidy
        ? conclusion && <Markdown text={conclusion.lead} />
        : groups.map((g, i) => <GroupView key={i} group={g} live={shimmer && i === groups.length - 1} defaultOpen={failed && i === lastProcess} />)}

      {/* 技术详情：完整执行追踪（ADR 0151），默认收起、展开才去取 */}
      {!tidy && trace}

      {!!session.task?.exports?.length && <ExportedFiles sessionId={session.id} exports={session.task.exports} />}

      {session.changed && session.diff && (
        <div className="animate-settle-in">
          <DiffView diff={session.diff} script={session.script} onRevert={() => revertSession(session)} />
        </div>
      )}

      {/* 跟进建议（后端闭集 `task.suggestions`）：图例里也写着刚才没动的那段文字，问一句要不要一起改；点了走画布 override、不经 AI */}
      {session.changed &&
        session.status === 'done' &&
        (session.task?.suggestions ?? []).map((sg) =>
          sg.kind === 'legend_label' ? (
            <LegendLabelNotice key={`${sg.stem}/${sg.gid}`} session={session} suggestion={sg} />
          ) : null,
        )}

      {dataCard && (
        <Notice
          tone="warn"
          data-ai-task-outcome={outcome}
          detail={dataCard === 'partial' ? unmetDetail : null}
        >
          {dataCard === 'partial'
            ? ai('notice.dataFigurePartial')
            : preview?.x && previewY
              ? ai('notice.dataFigureNeedsInputExample', { x: preview.x, y: previewY })
              : ai('notice.dataFigureNeedsInput')}
        </Notice>
      )}

      {dependencyCard && <EditDependencyNotice session={session} card={dependencyCard} />}

      {outcomeCard && (
        <Notice
          tone={outcomeCard === 'partial' ? 'warn' : 'danger'}
          data-ai-task-outcome={session.task?.outcome}
          detail={unmetDetail}
        >
          {ai(outcomeCard === 'partial' ? 'notice.taskPartial' : 'notice.taskFailedChanged')}
        </Notice>
      )}

      {failedWritten && (
        <Notice tone="danger" data-ai-task-outcome="failed" detail={unmetDetail}>
          {ai('notice.dataFigureFailedWritten')}
        </Notice>
      )}

      {unconfirmedCard && (
        <Notice
          tone="warn"
          data-ai-data-figure-unconfirmed
          action={
            <Button
              data-ai-data-figure-reconcile
              size="sm"
              onClick={() => void useAiStore.getState().reconcileDataFigure(session.id)}
            >
              {ai('notice.dataFigureReconcile')}
            </Button>
          }
        >
          {ai('notice.dataFigureUnconfirmed')}
        </Notice>
      )}

      {errorNotice && (
        <Notice
          tone="danger"
          data-ai-error="session"
          // 这一类自带「换回某型号 / 更新」的长按钮，右侧放不下：落到下面一行
          stacked={!!agentError && AGENT_ERROR_ACTION[agentError] === 'update_cli'}
          {...(rejected ? { 'data-ai-task-outcome': 'failed' } : {})}
          // 连接类失败的一句话自带「谁 + 什么事」，不再前缀「失败 ·」（下面的状态行已写失败），好让它单行放得下
          title={statusInNotice ? statusLabel(session.status) : undefined}
          // 一句话留在正文；长的 / 多行的整段进「详情」（带复制）
          detail={
            manualDetail
              ? [manualDetail, rawFailure?.text].filter(Boolean).join('\n\n')
              : agentError
              ? [session.error, rawFailure?.text].filter(Boolean).join('\n\n')
              : rejected
                ? [unmetDetail, splitNoticeText(session.error).detail ?? splitNoticeText(session.error).inline]
                    .filter(Boolean)
                    .join('\n\n') || null
                : splitNoticeText(session.error).detail
          }
          action={
            agentError && AGENT_ERROR_ACTION[agentError] === 'update_cli' ? (
              <ModelUnavailableAction session={session} onRetry={onRetry} canRetry={canRetry} />
            ) : fixedByConnection(agentError) && connCheck.phase === 'ok' ? (
              // 检查通了：主按钮换回「重试」
              canRetry ? (
                <Button data-ai-retry size="sm" onClick={() => onRetry(session)}>
                  {ai('panel.retry')}
                </Button>
              ) : undefined
            ) : fixedByConnection(agentError) ? (
              // 按原因给下一步，各只有一个按钮：密钥不对 → 重填密钥；额度用完 → 换个 AI；连不上 → 检查连接（调 /check，
              // 检查后仍不通换成改地址 / 对应原因的按钮），一定有下一步
              <Button
                data-ai-conn-action={connAction}
                {...(connAction === 'check' ? { 'data-ai-check-connection': true } : {})}
                variant="secondary"
                size="sm"
                loading={connCheck.phase === 'checking'}
                loadingLabel={connAction === 'check' ? ai('notice.checking') : undefined}
                onClick={() => runConnAction(connAction)}
              >
                {connActionText(connAction)}
              </Button>
            ) : canRetry ? (
              <Button data-ai-retry size="sm" onClick={() => onRetry(session)}>
                {ai('panel.retry')}
              </Button>
            ) : undefined
          }
        >
          {fixedByConnection(agentError) && connCheck.phase === 'ok'
            ? ai('notice.connectionOk')
            : fixedByConnection(agentError)
              ? connReasonText(connReason, connName)
              : agentError
            ? ai(`sessionError.${agentError}`)
            : rejected
              ? ai('notice.taskRejected')
              : splitNoticeText(session.error).inline}
        </Notice>
      )}

      <SentButFailed status={session.status} outward={session.task?.outward} className="m-0 break-words text-sm text-ink-2" />

      {/* 不按 agent 名挑：走内置循环的任务在会话里记的是接口名（claude 等），不是 builtin */}
      <ConfirmCardSlot session={session} />

      {tidy ? (
        <FinishedRow session={session} total={total} agentLabel={sessionAgentLabel(caps, session)}>
          {groups.map((g, i) =>
            i === lastMessage ? (
              conclusion?.rest ? <Markdown key={i} text={conclusion.rest} /> : null
            ) : (
              <GroupView key={i} group={g} live={false} defaultOpen={false} />
            ),
          )}
          {trace}
        </FinishedRow>
      ) : (
        /* 状态行是唯一的「还活着」信号：进行中一道亮带扫过文字，完成即停（宪法第十八节）。
          换字原位换（第二十三节）：`data-ai-status` 跟着字走——用例与诊断认它。
          执行器与总耗时是这一行的前后缀，不进 SwapText */
      <p data-ai-turn-meta className="flex min-w-0 items-baseline gap-1 text-sm text-ink-3">
        {/* 发出后到第一个字之间：状态行前面一颗 16px 的 connecting 小球（ADR 0165）；一有过程输出，小球交给过程行 */}
        {running && groups.length === 0 && (
          <RowIconSlot className="mr-1 self-start" data-ai-awaiting-first>
            <ThinkingOrb form="connecting" />
          </RowIconSlot>
        )}
        {/* 有任务清单时那句话在清单标题上（不说两遍）；这一行只留执行器与耗时 */}
        <span className="shrink-0">
          {sessionAgentLabel(caps, session)}
          {!steps && !statusInNotice && ' ·'}
        </span>
        {!steps && (
          <SwapText
            text={status}
            // 提示卡标题已经写了「失败」：画面上不重复，读屏与 `data-ai-status` 照旧
            className={statusInNotice ? 'sr-only' : undefined}
            textClassName={shimmer ? 'text-shimmer' : 'text-ink-3'}
            data-ai-status={session.status}
          />
        )}
        {total != null && !running && <span className="type-number shrink-0 text-ink-3">· {formatDuration(total)}</span>}
        {shimmer && session.stalledS != null && (
          <span data-ai-stalled-actions className="ml-auto flex shrink-0 items-center gap-1">
            {onCancel && (
              <Button data-ai-stalled-cancel size="sm" onClick={() => onCancel(session)}>
                {translate('actions.cancel')}
              </Button>
            )}
            {onRetryStalled && (
              <Button data-ai-stalled-retry size="sm" onClick={() => onRetryStalled(session)}>
                {ai('panel.retry')}
              </Button>
            )}
          </span>
        )}
      </p>
      )}
    </div>
  )
}

function GroupView({ group, live, defaultOpen }: { group: ReturnType<typeof groupEntries>[number]; live: boolean; defaultOpen: boolean }) {
  // 失败的那一轮，最后一组过程自动展开：出错的多半就在那几步里
  return group.type === 'message' ? (
    <Markdown text={group.text} streaming={!!group.streaming} />
  ) : (
    <ProcessGroup items={group.items} live={live} defaultOpen={defaultOpen} />
  )
}

/** 改完后的唯一一行：「已改，数据核对一致 · 18s ›」；点开是这一轮的过程与执行记录，执行器写在悬停里 */
function FinishedRow({ session, total, agentLabel, children }: { session: AiSession; total: number | null; agentLabel: string; children: ReactNode }) {
  useTranslation('ai')
  const [open, setOpen] = useState(false)
  const status = statusText(session)
  return (
    <div data-ai-finished>
      <button
        type="button"
        data-ai-finished-toggle
        aria-expanded={open}
        title={`${status} · ${agentLabel}`} // 窄面板里状态词会截断，悬停看全
        onClick={() => setOpen((v) => !v)}
        className={cn(ROW_BUTTON, 'h-7 text-sm text-ink-3 hover:text-ink-2')}
      >
        <span data-ai-turn-meta className="flex min-w-0 items-baseline gap-1">
          <SwapText text={status} textClassName="truncate" data-ai-status={session.status} />
          {total != null && <span className="type-number shrink-0">· {formatDuration(total)}</span>}
        </span>
        <ChevronRight size={ICON_SIZE.sm} aria-hidden className={cn('shrink-0 transition-transform duration-fast', open && 'rotate-90')} />
      </button>
      <Reveal open={open}>
        <div className="flex flex-col gap-(--item-gap) pt-1 text-ink-2">{children}</div>
      </Reveal>
    </div>
  )
}

/* ------------------------------------------------------------------ 用户消息 */

const FOLD_LINES = 3

function UserBubble({
  session,
  onResend,
  canResend,
}: {
  session: AiSession
  onResend: (prompt: string) => void
  canResend: boolean
}) {
  useTranslation('ai')
  const textRef = useRef<HTMLParagraphElement>(null)
  const [expanded, setExpanded] = useState(false)
  // 超过 3 行才折：换行数是确定的（jsdom 也量得到）；软换行靠真布局量 scrollHeight
  const [overflows, setOverflows] = useState(false)
  const hardLines = session.prompt.split('\n').length
  useLayoutEffect(() => {
    const el = textRef.current
    if (!el || expanded) return
    const measure = () => setOverflows(el.scrollHeight > el.clientHeight + 1)
    measure()
    // 右栏可拖宽窄：变窄后软换行能超出 3 行，不重量就会被 line-clamp 吞掉又没有「展开」（Codex #827 P2）
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [session.prompt, expanded])
  const foldable = hardLines > FOLD_LINES || overflows

  return (
    <div data-ai-user className="group flex flex-col items-end gap-1">
      <div className="flex max-w-[85%] flex-col items-end rounded-lg bg-surface-hover px-3 py-2">
        <p
          ref={textRef}
          className={cn(
            'type-reading self-stretch whitespace-pre-wrap break-words select-text',
            !expanded && 'line-clamp-3',
          )}
        >
          {session.prompt}
        </p>
        {foldable && (
          <button
            type="button"
            data-ai-user-fold
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="mt-0.5 rounded-sm text-sm text-ink-3 outline-none hover:text-ink focus-visible:focus-ring"
          >
            {ai(expanded ? 'message.collapse' : 'message.expand')}
          </button>
        )}
      </div>
      {/* 附件是第二个气泡（ADR 0175）：本页发起的是一叠卡牌，刷新 / 历史里只有个数；没附文件就什么都不画 */}
      {session.attachments?.length || session.attachmentCount ? (
        <AttachmentBubble views={session.attachments} count={session.attachmentCount} />
      ) : null}
      {/* 目标 · 时刻与操作只在 hover / 键盘进入时出现（不占注意力，占位不跳） */}
      <div
        data-ai-user-actions
        className="flex items-center gap-0.5 opacity-0 transition-opacity duration-fast group-hover:opacity-100 focus-within:opacity-100"
      >
        <span className="type-meta mr-1 truncate">
          {session.target} · {formatTime(session.startedAt)}
        </span>
        <CopyAction
          data-ai-user-copy
          text={session.prompt}
          label={ai('message.copy')}
          copiedLabel={ai('code.copied')}
        />
        <IconButton
          data-ai-resend
          label={ai('message.resend')}
          iconSize="xs"
          side="top"
          disabled={!canResend}
          className="text-ink-3 hover:text-ink"
          onClick={() => onResend(session.prompt)}
        >
          <RefreshCw size={ICON_SIZE.sm} />
        </IconButton>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ 过程 */

/**
 * 后端（`engine/ai_agents.py`）给 action 文本开头放一个**标记符 + 空格**：`$` = 跑了一条命令，
 * 其它符号（一支笔）= 改了文件 / 调了工具。这里只拆标记、不画它；「一个非字母数字的符号 + 空格」
 * 统一当标记解析，不把那个字形写死在前端。
 */
const ACTION_MARK = /^([^\p{L}\p{N}\s])\s+(.*)$/su

/** 按需取工具在过程行里的名字（`ai.toolName.*`）；没登记的工具照原样显示 */
const NAMED_TOOLS = new Set(Object.keys(enAi.toolName))

function parseAction(text: string): { Icon: IconComponent; verb: string; raw: string; arg: string } {
  const m = ACTION_MARK.exec(text)
  if (m && m[1] === '$') return { Icon: Wrench, verb: ai('panel.stepRan'), raw: '', arg: m[2] }
  if (m) {
    // 「<标记> 名字 目标」：名字是动词位，目标是参数；只有名字时参数为空
    const rest = m[2].trim()
    const sp = rest.indexOf(' ')
    const raw = sp === -1 ? rest : rest.slice(0, sp)
    const verb = NAMED_TOOLS.has(raw) ? ai(`toolName.${raw}`) : raw
    const arg = sp === -1 ? '' : rest.slice(sp + 1)
    // 失败只说「未完成」：后端那截是内部原因码，不给用户看
    if (/^error(: [a-z0-9_]+)?$/.test(arg)) return { Icon: Pencil, verb: `${verb} · ${ai('process.notCompleted')}`, raw, arg: '' }
    return { Icon: Pencil, verb, raw, arg }
  }
  return { Icon: Pencil, verb: '', raw: '', arg: text }
}

/** 一行字的摘要（进行中那一行原位替换用） */
function stepSummary(step: Step): string {
  if (step.kind !== 'action') return step.text.replace(/\s+/g, ' ').trim()
  const { verb, arg } = parseAction(step.text)
  return [verb, arg].filter(Boolean).join(' ')
}

/** 进行中那一步的小球形态：思考 → breathing，运行脚本（`$`）→ solving，其余动作（读 / 改）→ composing */
function liveForm(step: Step): OrbForm {
  if (step.kind !== 'action') return 'breathing'
  return ACTION_MARK.exec(step.text)?.[1] === '$' ? 'solving' : 'composing'
}

/** 14px 图标列：常态是种类图标，hover 时换成 chevron（不 hover 不显示展开提示，§6.2） */
function IconSlot({
  Icon,
  glyph,
  open,
  expandable,
}: {
  Icon?: IconComponent
  /** 代替 `Icon` 画在同一格里（过程组的思考小球） */
  glyph?: ReactNode
  open: boolean
  expandable: boolean
}) {
  const fade = cn('col-start-1 row-start-1 transition-opacity duration-fast', expandable && 'group-hover/row:opacity-0')
  return (
    <span aria-hidden className="grid size-3.5 shrink-0 place-items-center text-ink-3">
      {glyph ? <span className={cn('grid place-items-center', fade)}>{glyph}</span> : Icon && <Icon size={ICON_SIZE.sm} className={fade} />}
      {expandable && (
        <ChevronRight
          size={ICON_SIZE.sm}
          className={cn(
            'col-start-1 row-start-1 opacity-0 transition-[opacity,transform] duration-fast group-hover/row:opacity-100',
            open && 'rotate-90',
          )}
        />
      )}
    </span>
  )
}

const ROW_BUTTON =
  'group/row flex w-full min-w-0 items-center gap-2 rounded-md text-left outline-none focus-visible:focus-ring'

function ProcessGroup({ items, live, defaultOpen }: { items: Step[]; live: boolean; defaultOpen: boolean }) {
  useTranslation('ai')
  const [open, setOpen] = useState(defaultOpen)
  // 跑着的一轮失败时同一个组件不重挂，初值不会重算：defaultOpen 变真那一刻把它展开（Codex #827 P2）
  const [prevDefaultOpen, setPrevDefaultOpen] = useState(defaultOpen)
  if (defaultOpen !== prevDefaultOpen) {
    setPrevDefaultOpen(defaultOpen)
    if (defaultOpen) setOpen(true)
  }
  const thinking = items.filter((s) => s.kind !== 'action')
  const actions = items.length - thinking.length
  const spans = thinking.map(spanOf)
  const thoughtMs = spans.length && spans.every((x) => x != null) ? spans.reduce<number>((a, b) => a + (b ?? 0), 0) : null

  let summary: string
  if (live) {
    summary = stepSummary(items.at(-1)!)
  } else {
    const parts: string[] = []
    if (thinking.length) {
      parts.push(thoughtMs != null ? ai('process.thought', { duration: formatDuration(thoughtMs) }) : ai('process.thoughtNoTime'))
    }
    if (actions) parts.push(ai('panel.processSteps', { count: actions }))
    summary = parts.join(' · ')
  }
  // 组首是思考小球（ADR 0165）：进行中按最新一步换形态；结束后 ink-3、半速，仍在动——纯思考是呼吸的环，动过手是 listening
  const lead = live ? (
    <ThinkingOrb form={liveForm(items.at(-1)!)} />
  ) : (
    <ThinkingOrb form={actions ? 'listening' : 'breathing'} tone="settled" />
  )

  return (
    <div data-ai-process>
      <button
        type="button"
        data-ai-process-toggle
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className={cn(ROW_BUTTON, 'h-7 text-base text-ink-3 hover:text-ink-2')}
      >
        <IconSlot glyph={lead} open={open} expandable />
        <span className={cn('min-w-0 truncate', live && 'text-shimmer')}>{summary}</span>
      </button>
      {/* 展开是跟着内容长高（Reveal），不是一整块瞬间跳出来 */}
      <Reveal open={open}>
        <ul className="flex flex-col gap-0.5 pb-1">
          {items.map((it, i) => (
            <StepRow key={i} step={it} />
          ))}
        </ul>
      </Reveal>
    </div>
  )
}

function Duration({ step }: { step: Step }) {
  const ms = spanOf(step)
  return ms == null ? null : <span className="type-meta shrink-0 tabular-nums">{formatDuration(ms)}</span>
}

/**
 * 过程里的一步（环境行）：无框、一行高；14px 图标列 · 动词 · 参数片（等宽、surface-hover 底）· 右侧耗时。
 * 动作行可展开，surface-2 圆角面板里是完整参数（参数片在行里会被截断）。思考是一段话：ink-3、可换行、不展开。
 */
function StepRow({ step }: { step: Step }) {
  useTranslation('ai')
  const [open, setOpen] = useState(false)
  if (step.kind !== 'action') {
    return (
      <li data-ai-step="thinking" className="flex min-w-0 items-start gap-2 py-1 text-sm leading-relaxed text-ink-3">
        <span className="flex h-5 shrink-0 items-center">
          <Sparkles size={ICON_SIZE.sm} aria-hidden />
        </span>
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{step.text}</span>
        <span className="flex h-5 items-center">
          <Duration step={step} />
        </span>
      </li>
    )
  }
  const { Icon, verb, arg } = parseAction(step.text)
  const content = (
    <>
      <IconSlot Icon={Icon} open={open} expandable={!!arg} />
      {verb && <span className="shrink-0 text-ink">{verb}</span>}
      {arg && (
        <code className="min-w-0 truncate rounded-sm bg-surface-hover px-1.5 py-0.5 font-mono text-sm text-ink-2">
          {arg}
        </code>
      )}
      <span className="flex-1" />
      <Duration step={step} />
    </>
  )
  return (
    <li data-ai-step="action" className="min-w-0">
      {arg ? (
        <button
          type="button"
          data-ai-step-toggle
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={cn(ROW_BUTTON, 'h-7 text-base text-ink-2')}
        >
          {content}
        </button>
      ) : (
        <div className="flex h-7 min-w-0 items-center gap-2 text-base text-ink-2">{content}</div>
      )}
      <Reveal open={open}>
        <pre className="mb-1 ml-5.5 whitespace-pre-wrap break-all rounded-md bg-surface-2 px-2.5 py-2 font-mono text-xs leading-relaxed text-ink-2 select-text">
          {arg}
        </pre>
      </Reveal>
    </li>
  )
}
