import { useState, type ReactNode } from 'react'
import { formatMessage, t as translate } from '@/i18n'
import { PRODUCT_NAME } from '@/lib/brand'
import { hostedFallbackMessage } from '@/lib/hostedAi'
import { isDesktop, pickAnyFile, pickDirectory } from '@/lib/desktop'
import { useAiFixStore, type AiFixEntry } from '@/store/aiFixStore'
import { cn } from '@/lib/utils'
import type { AiFixCard } from '@/lib/api'
import { TraceDetails } from './ai/TraceDetails'
import { Button } from './ui/Button'
import { TextInput } from './ui/Input'
import { TaskChecklist, type TaskStep } from './ui/TaskChecklist'

const ft = (key: string, values?: Record<string, unknown>) =>
  translate(`prep.aiFix.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 修复会话在卡片上的样子（ADR 0149「问与报」）：一句话 + 一个主按钮，其余折叠；不是横条、不占整行以外的位置。 */
export interface AiFixFlowUi {
  title: string
  slot?: ReactNode
  /** 折叠的详情（「详情」那颗展开） */
  details?: ReactNode
  primary?: ReactNode
  ghost?: ReactNode
  /** 按钮下面的一行灰字（这张卡要在别的浏览器里确认） */
  note?: ReactNode
}

/** 卡片详情：AI 查看过哪些项目外的位置（没看过就整块不显示） */
function Reads({ reads }: { reads: string[] }) {
  if (!reads.length) return null
  return (
    <div data-ai-fix-reads className="flex flex-col gap-1.5">
      <p className="m-0 font-medium text-ink">{ft('readTitle')}</p>
      <ul className="m-0 flex list-none flex-col gap-0.5 p-0">
        {reads.map((r) => (
          <li key={r} className="font-mono text-sm [overflow-wrap:anywhere]">
            {r}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** `run_command` 卡上的完整命令（等宽、中性底色；长行在词边界外才断，不把文件名从中间劈开） */
function CommandBlock({ card }: { card: AiFixCard }) {
  return (
    <pre
      data-ai-fix-command
      data-danger={card.danger ? 'true' : undefined}
      aria-label={ft('commandAria')}
      className={cn(
        'm-0 max-h-40 overflow-auto whitespace-pre-wrap rounded-md bg-surface-2 px-2.5 py-2 font-mono text-sm text-ink [overflow-wrap:anywhere]',
      )}
    >
      {card.command}
    </pre>
  )
}

/** 系统组件卡上的「来源 / 官方链接 / 命令」：等宽、中性底色，和 `CommandBlock` 同一个样子 */
function ComponentBlock({ card }: { card: AiFixCard }) {
  const src = card.manual ? '' : card.source
  const link = card.manual ? card.link : ''
  return (
    <div
      data-ai-fix-component={card.component}
      className="flex flex-col gap-1 rounded-md bg-surface-2 px-2.5 py-2 font-mono text-sm text-ink [overflow-wrap:anywhere]"
    >
      {src ? <span data-ai-fix-source>{src}</span> : null}
      {link ? (
        <a data-ai-fix-link href={link} target="_blank" rel="noreferrer noopener" className="text-accent underline">
          {link}
        </a>
      ) : null}
      {card.manual && card.how ? <span data-ai-fix-how>{card.how}</span> : null}
    </div>
  )
}

/** 选择题：每个选项是一颗按钮，点了就答（少一步确认）；`allow_other` 时多一行自己填 */
function Choices({ fixKey, entry }: { fixKey: string; entry: AiFixEntry }) {
  const [typed, setTyped] = useState('')
  const card = entry.card!
  const answer = useAiFixStore.getState().answer
  return (
    <div data-ai-fix-choices className="flex flex-col gap-1.5">
      {(card.options ?? []).map((o) => (
        <Button
          key={o.id}
          variant="secondary"
          size="md"
          data-ai-fix-option={o.id}
          className="justify-start text-left"
          disabled={entry.answering}
          onClick={() => void answer(fixKey, o.id)}
        >
          {o.label}
        </Button>
      ))}
      {card.allow_other ? (
        <span className="flex items-center gap-1.5">
          <TextInput
            aria-label={ft('other')}
            placeholder={ft('other')}
            value={typed}
            className="min-w-0 flex-1"
            onChange={(e) => setTyped(e.target.value)}
          />
          <Button
            variant="secondary"
            size="md"
            data-ai-fix-other
            disabled={entry.answering || !typed.trim()}
            onClick={() => void answer(fixKey, 'other', typed.trim())}
          >
            {ft('useIt')}
          </Button>
        </span>
      ) : null}
    </div>
  )
}

/** 浏览器模式没有原生选择器：让用户粘贴路径（后端仍会过敏感目录硬拦） */
function PastePath({ fixKey, entry }: { fixKey: string; entry: AiFixEntry }) {
  const [path, setPath] = useState('')
  return (
    <span className="flex items-center gap-1.5">
      <TextInput
        aria-label={ft('pathAria')}
        placeholder={ft('pathPlaceholder')}
        value={path}
        className="min-w-0 flex-1"
        onChange={(e) => setPath(e.target.value)}
      />
      <Button
        variant="primary"
        size="md"
        data-ai-fix-path
        disabled={entry.answering || !path.trim()}
        onClick={() => void useAiFixStore.getState().answer(fixKey, path.trim())}
      >
        {ft('useIt')}
      </Button>
    </span>
  )
}

/** 进度那一句话：按工具名映射；没有映射的工具用通用一句。`install_packages` 带包名。 */
const activityLine = (a: NonNullable<AiFixEntry['activity']>) => {
  if (a.phase === 'denied') return ft('activity.denied')
  // 另一处（桌面里的别的修复 / 另一个进程）正在装同一个环境：排队等（后端 `envfilelock`）；等满时限给一句下一步
  if (a.phase === 'waiting') return ft('activity.waiting')
  if (a.phase === 'wait_timeout') return ft('activity.waitTimeout')
  const known = ft(`activity.${a.tool}`, { detail: a.detail || ft('activity.thePackages'), defaultValue: '' })
  return known || ft('activity.generic')
}

/**
 * 修复的任务清单（2026-11-25 用户拍板「照视频的设计」）：固定四步「找原因 → 动手修 → 运行验证 → 收尾」，走到哪一步、第几轮
 * 全听后端的 `stage`（按工具组归步，界面不判断）；还没有 `stage`（刚起 / 老后端）= 正在找原因。轮次只在进行中那一步的胶囊里说。
 */
const FIX_STEPS = ['diagnose', 'fix', 'verify', 'finish'] as const
//: 文案键写成字面量：死键门禁按「源码里出现过这个串」判活
const FIX_STEP_LABEL: Record<(typeof FIX_STEPS)[number], string> = {
  diagnose: 'prep.aiFix.steps.diagnose',
  fix: 'prep.aiFix.steps.fix',
  verify: 'prep.aiFix.steps.verify',
  finish: 'prep.aiFix.steps.finish',
}

const fixSteps = (stage: AiFixEntry['stage']): TaskStep[] => {
  const cur = Math.max(0, stage ? FIX_STEPS.indexOf(stage.step) : 0)
  const round = stage?.round ?? 1
  return FIX_STEPS.map((id, i) => ({
    id,
    label: translate(FIX_STEP_LABEL[id], { ns: 'workspace' }),
    state: i < cur ? 'done' : i === cur ? 'active' : 'pending',
    meta: i === cur && round > 1 ? translate('prep.aiFix.round', { ns: 'workspace', n: round }) : undefined,
  }))
}

/** 卡住的原因：一句话 + 折叠详情里多说一点 */
const stalledLine = (st: NonNullable<AiFixEntry['stalled']>) =>
  ft(`stalled.${st.reason}`, { defaultValue: ft('stalled.stalled') })

const failureLine = (reason: string | undefined) => {
  switch (reason) {
    case 'cli_waiting_approval':
    case 'cli_tool_not_delivered':
    case 'cli_no_tools':
    case 'stalled':
      return ft(`failed.${reason}`)
    case 'budget':
    case 'max_turns':
    case 'tool_error_loop':
      return ft('failed.budget')
    case 'auth':
      return ft('failed.auth')
    case 'quota':
      return ft('failed.quota')
    case 'network':
      return ft('failed.network')
    case 'refused':
      return ft('failed.refused')
    default:
      return ft('failed.other')
  }
}

/**
 * 修复会话进行中 / 等用户 / 结束时的卡片内容；条目不在这几个阶段就返回 null（走原来的卡）。
 * 会话起来之后（有 `fixId`）折叠的详情里多一行「执行记录」（ADR 0151）：修复的 Trace 以准备会话 id 为引用，
 * 跑着、等着、没修好（`done`）都读得到；修好（`fixed`）/ 取消 / 交接时条目会被清掉，那一行也随卡片消失。
 */
export function aiFixFlow(
  fixKey: string,
  entry: AiFixEntry,
  onRepair?: (token: string) => Promise<string | null>,
): AiFixFlowUi | null {
  const ui = buildAiFixFlow(fixKey, entry, onRepair)
  if (!ui || !entry.fixId || (entry.phase !== 'running' && entry.phase !== 'waiting' && entry.phase !== 'done')) return ui
  return {
    ...ui,
    note:
      entry.card && entry.otherPageCard === entry.card.id ? (
        <p role="status" data-ai-fix-other-page className="m-0 break-words text-sm text-ink-3">
          {ft('otherPage')}
        </p>
      ) : undefined,
    details: (
      <>
        {ui.details}
        <TraceDetails
          kind="fix_session"
          taskRef={entry.ref.session_id}
          pj={entry.pj ?? null}
          running={entry.phase !== 'done'}
          settledKey={entry.phase}
        />
      </>
    ),
  }
}

function buildAiFixFlow(
  fixKey: string,
  entry: AiFixEntry,
  onRepair?: (token: string) => Promise<string | null>,
): AiFixFlowUi | null {
  const store = useAiFixStore.getState()
  const busy = entry.answering === true
  const skip = (label: string, answer = 'skip') => (
    <Button variant="ghost" size="md" className="text-ink-2" data-ai-fix-skip disabled={busy} onClick={() => void store.answer(fixKey, answer)}>
      {label}
    </Button>
  )
  if (entry.phase === 'busy') {
    return { title: ft('busy'), primary: dismissButton(fixKey) }
  }
  if (entry.phase === 'running' && entry.stalled) {
    // 卡住：说原因 + 一个主按钮；不静默挂着（后端过一阵会自动取消，这里让用户先知道、能自己处理）
    return {
      title: stalledLine(entry.stalled),
      details: (
        <p className="m-0 whitespace-pre-wrap break-words">
          {ft(`stalledWhy.${entry.stalled.reason}`, { defaultValue: ft('stalledWhy.stalled') })}
        </p>
      ),
      primary: (
        <Button variant="primary" size="md" data-ai-fix-stop onClick={() => void store.cancel(fixKey)}>
          {ft('stop')}
        </Button>
      ),
    }
  }
  if (entry.phase === 'running') {
    return {
      title: entry.activity ? activityLine(entry.activity) : ft('running'),
      slot: (
        <>
          <TaskChecklist title={ft('taskTitle')} steps={fixSteps(entry.stage)} data-ai-fix-steps />
          {entry.hostedFallback && (
            <p data-ai-fix-hosted-fallback className="m-0 mt-1.5 text-xs text-ink-3">
              {formatMessage(hostedFallbackMessage(entry.hostedFallback))}
            </p>
          )}
        </>
      ),
      ghost: (
        <Button variant="ghost" size="md" className="text-ink-2" data-ai-fix-cancel onClick={() => void store.cancel(fixKey)}>
          {ft('cancel')}
        </Button>
      ),
    }
  }
  if (entry.phase === 'done') {
    // 没修好、而原因是项目外文件夹读不了（Windows）：AI 对权限无能为力，结果卡的主按钮就是「修复权限」，不是只有「知道了」
    if (entry.repairToken && onRepair) {
      return { title: ft('repairFolder'), primary: <RepairFolderButton fixKey={fixKey} token={entry.repairToken} onRepair={onRepair} /> }
    }
    return {
      title: entry.outcome === 'not_fixed' ? entry.summary || ft('notFixed') : failureLine(entry.reason),
      primary: dismissButton(fixKey),
    }
  }
  if (entry.phase !== 'waiting' || !entry.card) return null
  const card = entry.card
  switch (card.kind) {
    case 'approve': {
      if (card.tool === 'install_system_component' && card.component) {
        // 提权安装清单内的系统组件：醒目的 danger 卡，每次都问；授权由系统弹窗完成（可见区一句话 + 来源块，理由折叠）
        return {
          title: ft('sysInstallTitle', { title: card.title ?? card.component }),
          slot: <ComponentBlock card={card} />,
          details: card.why ? <p data-ai-fix-why className="m-0 break-words">{card.why}</p> : undefined,
          primary: (
            <Button
              variant="danger-tinted"
              size="md"
              data-ai-fix-confirm
              data-ai-fix-danger="true"
              loading={busy}
              disabled={busy}
              onClick={() => void store.answer(fixKey, 'yes')}
            >
              {ft('sysInstallConfirm')}
            </Button>
          ),
          ghost: skip(ft('decline'), 'no'),
        }
      }
      if (card.tool === 'ask_user_to_install' && card.component) {
        // 「请你来装」：一句为什么 + 官方链接或一条命令 + 两个按钮；「装好了」之后后端自己复验
        return {
          title: card.why ?? card.title ?? card.component,
          slot: <ComponentBlock card={card} />,
          primary: (
            <Button variant="primary" size="md" data-ai-fix-installed loading={busy} disabled={busy} onClick={() => void store.answer(fixKey, 'yes')}>
              {ft('sysManualDone')}
            </Button>
          ),
          ghost: skip(ft('sysManualSkip'), 'no'),
        }
      }
      if (card.template === 'r_plan' && card.plan) {
        // R 修复会话的「修复计划」卡（ADR 0239 D4-2）：装包 / 改运行时 / 删锁合成一次确认，三项分行列在可见区；
        // 各项的原有说明（CRAN 镜像只发包名、删锁不可撤销、撤销边界）原文不改，折进「详情」。文案待维护者批准
        const { install, runtime, lock } = card.plan
        // 标签用次级字色，对象（包名 / 路径 / 锁名）用正文墨色，路径与锁名用等宽字
        const row = (key: string, label: string, value: string, mono = false, note?: string) => (
          <p data-ai-fix-plan-row={key} className="m-0 break-words text-pretty">
            <span className="text-ink-3">{label}</span>
            <span className="text-ink-3">{ft('labelSep')}</span>
            <span className={cn('text-ink', mono && 'font-mono text-sm [overflow-wrap:anywhere]')}>{value}</span>
            {note ? <span className="ml-1.5 text-xs text-ink-3">{note}</span> : null}
          </p>
        )
        const line = (key: string, text: string, fact = false) => (
          <p data-ai-fix-r-line={key} className={cn('m-0 break-words text-pretty', fact && 'text-ink')}>
            {text}
          </p>
        )
        return {
          title: ft('rPlanTitle'),
          slot: (
            <div className="flex flex-col gap-1">
              {install ? row('install', ft('rPlanInstallLabel'), install.packages.join(ft('listSep'))) : null}
              {runtime ? row('runtime', ft('rPlanRuntimeLabel'), runtime.rscript, true) : null}
              {lock ? row('lock', ft('rPlanLockLabel'), lock.locks.join(ft('listSep')), true, ft('rPlanLockIrreversible')) : null}
            </div>
          ),
          details: (
            <>
              {install ? line('install-library', ft('rInstallLibrary', { library: install.library }), true) : null}
              {install ? line('install-mirror', ft('rInstallMirror')) : null}
              {install ? line('install-undo', ft('rInstallUndo')) : null}
              {runtime?.library ? line('runtime-library', ft('rRuntimeLibrary', { library: runtime.library }), true) : null}
              {runtime ? line('runtime-note', ft('rRuntimeNote', { product: PRODUCT_NAME })) : null}
              {lock ? line('lock-library', ft('rLockLibrary', { library: lock.library }), true) : null}
              {lock ? line('lock-note', ft('rLockNote', { product: PRODUCT_NAME })) : null}
            </>
          ),
          primary: (
            <Button variant="primary" size="md" data-ai-fix-confirm loading={busy} disabled={busy} onClick={() => void store.answer(fixKey, 'yes')}>
              {ft('rRuntimeConfirm')}
            </Button>
          ),
          ghost: skip(ft('decline'), 'no'),
        }
      }
      if (card.template === 'r_lock') {
        // 清除 Tavotto 自己中断的安装留下的锁（ADR 0221 修订 §十二-2，第 15 期）：可见区一句问话，包库与锁名折进「详情」
        return {
          title: ft('rLockTitle'),
          details: (
            <>
              {card.library ? (
                <p data-ai-fix-r-line="library" className="m-0 break-words text-pretty text-ink">
                  {ft('rLockLibrary', { library: card.library })}
                </p>
              ) : null}
              {card.locks?.length ? (
                <p data-ai-fix-r-line="locks" className="m-0 break-words text-pretty text-ink">
                  {ft('rLockNames', { locks: card.locks.join(ft('listSep')) })}
                </p>
              ) : null}
              <p data-ai-fix-r-line="note" className="m-0 break-words text-pretty">
                {ft('rLockNote', { product: PRODUCT_NAME })}
              </p>
            </>
          ),
          primary: (
            <Button variant="primary" size="md" data-ai-fix-confirm loading={busy} disabled={busy} onClick={() => void store.answer(fixKey, 'yes')}>
              {ft('rLockConfirm')}
            </Button>
          ),
          ghost: skip(ft('decline'), 'no'),
        }
      }
      if (card.template === 'r_install' || card.template === 'r_runtime') {
        // R 修复会话的两张卡（ADR 0221 修订 §十二-2）：原文经维护者确认；可见区只有一句问话，其余折进「详情」
        const install = card.template === 'r_install'
        // 事实行（安装位置 / Rscript / 包库）用正文墨色，说明句退半步；中文段落避免孤字换行（agy 评审）
        const line = (key: string, text: string, fact = false) => (
          <p data-ai-fix-r-line={key} className={cn('m-0 break-words text-pretty', fact && 'text-ink')}>
            {text}
          </p>
        )
        return {
          title: install ? ft('rInstallTitle') : ft('rRuntimeTitle'),
          details: install ? (
            <>
              {card.packages?.length ? (
                <p data-ai-fix-packages className="m-0 break-words text-pretty font-medium text-ink">
                  {ft('rInstallPackages', { packages: card.packages.join(ft('listSep')) })}
                </p>
              ) : null}
              {card.library ? line('library', ft('rInstallLibrary', { library: card.library }), true) : null}
              {line('mirror', ft('rInstallMirror'))}
              {line('undo', ft('rInstallUndo'))}
              {line('once', ft('rInstallOnce'))}
            </>
          ) : (
            <>
              {card.rscript ? line('rscript', ft('rRuntimeRscript', { rscript: card.rscript }), true) : null}
              {card.library ? line('library', ft('rRuntimeLibrary', { library: card.library }), true) : null}
              {line('note', ft('rRuntimeNote', { product: PRODUCT_NAME }))}
            </>
          ),
          primary: (
            <Button variant="primary" size="md" data-ai-fix-confirm loading={busy} disabled={busy} onClick={() => void store.answer(fixKey, 'yes')}>
              {install ? ft('sysInstallConfirm') : ft('rRuntimeConfirm')}
            </Button>
          ),
          ghost: skip(ft('decline'), 'no'),
        }
      }
      const isCommand = card.tool === 'run_command' && !!card.command
      // 模型自带的联网搜索：整张卡只有一句话（文案走 i18n，不用后端的英文兜底句）
      const isSearch = card.tool === 'server_web_search'
      return {
        title: isSearch
          ? ft('searchTitle')
          // 环境变量卡：固定一句（后端那句是英文兜底），逐条的名与值在「详情」里
          : card.tool === 'set_run_environment'
            ? ft(card.template === 'env_clear' ? 'envClearTitle' : 'envTitle')
          : isCommand
            ? card.danger
              ? ft('outsideTitle')
              : ft('commandTitle')
            : card.template === 'adopt_candidate'
              ? ft('adoptCandidate')
              : card.source_build
                ? ft('sourceBuildTitle')
                : card.summary,
        slot: isCommand ? <CommandBlock card={card} /> : undefined,
        details: (
          <>
            {isCommand && card.reason ? (
              <p data-ai-fix-reason className="m-0 break-words font-medium text-ink">
                {ft('reasonLabel', { reason: card.reason })}
              </p>
            ) : isCommand && card.danger ? (
              <p data-ai-fix-no-sandbox className="m-0 break-words font-medium text-ink">
                {ft('outsideNoSandbox')}
              </p>
            ) : null}
            {isCommand && card.danger ? (
              <p data-ai-fix-outside-note className="m-0 break-words">
                {ft('outsideBackup')}
              </p>
            ) : null}
            {card.packages?.length ? (
              <p data-ai-fix-packages className="m-0 break-words font-medium text-ink">
                {ft('willInstall', { packages: card.packages.join(', ') })}
              </p>
            ) : null}
            {card.details && !isCommand ? <p className="m-0 whitespace-pre-wrap break-words">{card.details}</p> : null}
            <Reads reads={card.reads ?? []} />
          </>
        ),
        primary: (
          <Button
            variant={card.danger ? 'danger-tinted' : 'primary'}
            size="md"
            data-ai-fix-confirm
            data-ai-fix-danger={card.danger ? 'true' : undefined}
            loading={busy}
            disabled={busy}
            onClick={() => void store.answer(fixKey, 'yes')}
          >
            {isSearch ? ft('searchConfirm') : card.danger ? ft('confirmOutside') : card.template === 'adopt_candidate' ? ft('useIt') : ft('confirm')}
          </Button>
        ),
        ghost: skip(ft('decline'), 'no'),
      }
    }
    case 'choice':
      return { title: card.summary, slot: <Choices fixKey={fixKey} entry={entry} />, ghost: skip(ft('skip')) }
    case 'pick': {
      const kind = card.pick === 'dir' ? 'dir' : 'file'
      const choose = async () => {
        const picked = kind === 'dir' ? await pickDirectory(card.summary) : await pickAnyFile(card.summary)
        if (picked) void store.answer(fixKey, picked) // 取消选择器不是答案：卡片留着
      }
      return isDesktop()
        ? {
            title: card.summary,
            primary: (
              <Button variant="primary" size="md" data-ai-fix-pick disabled={busy} onClick={() => void choose()}>
                {kind === 'dir' ? ft('pickDir') : ft('pickFile')}
              </Button>
            ),
            ghost: skip(ft('skip')),
          }
        : { title: card.summary, slot: <PastePath fixKey={fixKey} entry={entry} />, ghost: skip(ft('skip')) }
    }
    case 'send':
      return {
        title: ft('sendTitle'),
        details: (
          <>
            <p className="m-0 font-medium text-ink">{ft('sendNote')}</p>
            <p className="m-0 whitespace-pre-wrap break-words">{card.summary}</p>
            {card.wants_source ? <p className="m-0 text-ink-3">{ft('sendSource')}</p> : null}
          </>
        ),
        primary: (
          <Button variant="primary" size="md" data-ai-fix-send disabled={busy} onClick={() => store.openSend(fixKey)}>
            {ft('sendReview')}
          </Button>
        ),
        ghost: skip(ft('sendNo'), 'no'),
      }
  }
}

/** 「修复权限」：成功后重跑由 `onRepair` 负责，这里收起结果卡；失败把后端那一句话放在按钮下面（不自动重试） */
function RepairFolderButton({
  fixKey,
  token,
  onRepair,
}: {
  fixKey: string
  token: string
  onRepair: (token: string) => Promise<string | null>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  return (
    <>
      <Button
        variant="primary"
        size="md"
        data-ai-fix-repair-folder
        loading={busy}
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          setError(null)
          const err = await onRepair(token)
          setBusy(false)
          if (err) setError(err)
          else useAiFixStore.getState().clear(fixKey)
        }}
      >
        {translate('prep.btn.repairFolder', { ns: 'workspace' })}
      </Button>
      {error ? (
        <span role="alert" data-ai-fix-repair-error className="text-sm text-danger">
          {error}
        </span>
      ) : null}
    </>
  )
}

const dismissButton = (fixKey: string) => (
  <Button variant="primary" size="md" data-ai-fix-dismiss onClick={() => useAiFixStore.getState().clear(fixKey)}>
    {ft('gotIt')}
  </Button>
)
