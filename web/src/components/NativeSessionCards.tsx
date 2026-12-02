import { NativeGgplotDialogHost } from './left/NativeGgplotDialog'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Box, ChevronDown, ChevronUp, CircleAlert, CircleCheck, Pause, Play, Sparkles, TriangleAlert, Unplug, X } from '@/components/ui/icons'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { Spinner } from '@/components/ui/Spinner'
import {
  allowNativeMcpEditing,
  backendCodeMsg,
  isNativeTerminal,
  type NativeSessionInfo,
  type NativeSessionState,
} from '@/lib/api'
import { msg, t as translate, type UiMessage } from '@/i18n'
import { useFormatMessage } from '@/i18n/react'
import { askConfirm } from '@/store/uiStore'
import { missingRPackages, type NativeGgplotSetup, rInstallCommand, sortSessions, useNativeSessionStore } from '@/store/nativeSessionStore'
import { type AiFixEntry, useAiFixStore } from '@/store/aiFixStore'
import { aiFixFlow, type AiFixFlowUi } from './AiFixFlow'
import { usePrepSurface } from '@/hooks/usePrepSurface'
import { useProjectPreparationStore } from '@/store/projectPreparationStore'
import { InlineWarning } from './settings/SettingRow'
import { Button } from './ui/Button'
import { ProgressBar } from './ui/ProgressBar'
import { cn } from '@/lib/utils'

const ns = (key: string, values?: Record<string, unknown>) =>
  translate(`nativeSession.${key}`, { ns: 'workspace', ...(values ?? {}) })

/**
 * R 环境类的失败（ADR 0221 修订 §十二-1）：缺包 / 包库打不开 / Rscript 起不来 / 装包失败——这些给「让 AI 修复」，
 * 开一次 R 修复会话；脚本自己的问题（找不到对象、没画图、R 报错）不给。与后端 `nativeggplot_setup.R_ENVIRONMENT_FAILURES` 严格同源（`tests/test_fix_rtools.py` 对拍）。
 */
const R_ENV_FAILURES = new Set([
  'r_packages_missing',
  'r_package_missing',
  'r_library_unavailable',
  'interpreter_not_executable',
  'r_install_failed',
  'r_install_timeout',
  'r_install_offline',
  'r_package_unavailable',
  'r_setup_timeout',
])

type RFailure = { code: string; message?: string; params?: Record<string, string> }

/** 这张卡上可以交给 AI 的 R 环境失败；没有就是 null。装包失败优先（它比当初缺包的那句更新） */
function rEnvironmentFailure(session: NativeSessionInfo, setup: NativeGgplotSetup | null): RFailure | null {
  if (session.capture_source !== 'ggplot2' || session.owner !== 'desktop' || !isNativeTerminal(session.state)) return null
  const strings = (params?: Record<string, unknown>) =>
    Object.fromEntries(Object.entries(params ?? {}).filter((kv): kv is [string, string] => typeof kv[1] === 'string'))
  if (setup?.phase === 'failed') {
    return R_ENV_FAILURES.has(setup.error.code)
      ? { code: setup.error.code, message: setup.error.message, params: strings(setup.error.params) }
      : null
  }
  if (setup) return null
  const errors: { code?: string; message?: string; params?: Record<string, unknown> }[] = [
    session.script_error ?? {},
    session.terminal_error ?? {},
  ]
  for (const e of errors) {
    if (e.code && R_ENV_FAILURES.has(e.code)) {
      return { code: e.code, message: e.message, params: strings(e.params) }
    }
  }
  return null
}

/** R 修复会话在 aiFixStore 里的键：同一条 R 会话一次修复 */
const rFixKey = (sessionId: string) => `r:${sessionId}`

/** 次按钮「让 AI 修复」：负外边距让 28px 的按钮占一行小字的高，卡片不变高 */
function RFixButton({ session, failure }: { session: NativeSessionInfo; failure: RFailure }) {
  const launch = useNativeSessionStore((s) => s.ggplotLaunches[session.session_id])
  const phase = useAiFixStore((s) => s.entries[rFixKey(session.session_id)]?.phase)
  if (!launch) return null
  const start = () =>
    void useAiFixStore.getState().request(rFixKey(session.session_id), {
      // 与后端 `/api/ai/fix/r` 记的引用同一串（执行记录按它查）
      session_id: `r:${launch.script}`,
      script: launch.script,
      attemptId: null,
      nativeSession: session.session_id,
      r: {
        ...(launch.rscript ? { rscript: launch.rscript } : {}),
        ...(launch.library ? { library: launch.library } : {}),
        error: failure,
      },
    })
  return (
    <Button variant="secondary" size="sm" className="-my-1 shrink-0 whitespace-nowrap" data-native-ai-fix loading={phase === 'starting'} onClick={start}>
      {ns('aiFix')}
    </Button>
  )
}

/** R 修复会话进行中 / 等用户 / 结束：同一张卡换成修复流程的内容（与准备卡的修复同一套 `aiFixFlow`） */
function RFixBody({ fix, ui, onClose }: { fix: AiFixEntry; ui: AiFixFlowUi; onClose: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <div data-ai-fix-phase={fix.phase} data-ai-fix-card={fix.card?.kind ?? ''}>
      <header className="flex items-start gap-2.5">
        {/* 进行中的转圈由下面的任务清单负责，标题这里不再转第二个；没修好 / 修复出错与失败卡同一颗提示图标 */}
        <IconSlot className="text-sm">
          {fix.phase === 'done' || fix.phase === 'busy' || fix.phase === 'unavailable'
            ? <CircleAlert size={ICON_SIZE.sm} className="shrink-0 text-danger" />
            : <Sparkles size={ICON_SIZE.sm} className="shrink-0 text-accent" />}
        </IconSlot>
        <p className="min-w-0 flex-1 break-words text-sm font-medium text-ink" aria-live="polite">{ui.title}</p>
        <Button variant="ghost" size="icon-sm" className="-mr-1.5 -mt-1" aria-label={translate('actions.close')} onClick={onClose}>
          <X size={ICON_SIZE.sm} />
        </Button>
      </header>
      {ui.slot && <div className="mt-2 pl-[26px]">{ui.slot}</div>}
      {ui.details && open && <div className="mt-2 flex flex-col gap-1.5 border-t border-border pt-2 pl-[26px] text-xs text-ink-2">{ui.details}</div>}
      {(ui.details || ui.ghost || ui.primary) && (
        <div className="mt-2 flex items-center gap-2 pl-[26px]">
          {ui.details && (
            // 与准备卡的「详情」同一副：与右侧按钮同字号，带展开箭头
            <button
              type="button"
              className="flex items-center gap-0.5 rounded-sm text-sm text-ink-3 outline-none hover:text-ink-2 focus-visible:focus-ring"
              aria-expanded={open}
              onClick={() => setOpen((v) => !v)}
            >
              {translate('prep.card.details', { ns: 'workspace' })}
              {open ? <ChevronUp size={ICON_SIZE.sm} /> : <ChevronDown size={ICON_SIZE.sm} />}
            </button>
          )}
          <span className="flex-1" />
          {ui.ghost}
          {ui.primary}
        </div>
      )}
    </div>
  )
}

/**
 * `tavotto run` 会话的状态浮层（ADR 0021 §5.1 / §8 / §9）。
 *
 * 一档状态一屏，**十档全覆盖**——不是"六种常见的 + 一个 else"。状态闭集在
 * 后端（`nativesession.STATES`），这边只做展示与三个动作：
 *
 * | 动作 | 它到底做了什么 |
 * |---|---|
 * | 继续运行脚本 | runner **先把 Figure 恢复成脚本原样**再放开屏障（§8.1）；你的编辑会在下一个屏障上重放 |
 * | 放手 | 脚本继续正常跑完，Tavotto 不再控制它。**不杀进程** |
 * | 终止脚本 | 明确的危险操作，退出码固定 5。**只在屏障处可用** |
 *
 * 「终止脚本」为什么只在屏障处：脚本正在跑的时候没有人读控制通道，而那时
 * 真正该做的是用户在自己的终端里按 Ctrl+C——那个进程是他的，信号也是他的。
 * Tavotto 不从 GUI 里去杀一个别的进程的子进程。
 */
export function NativeSessionCards() {
  useTranslation('workspace')
  const sessions = useNativeSessionStore((s) => s.sessions)
  // 此刻**可见**的那张准备卡 / 角标代表的条目：准备界面只有一个焦点（`focus`），展开或角标才可见（收起 = 没有），教程 / 引导中整个隐藏
  const { surface } = usePrepSurface()
  const surfaceEntry = useProjectPreparationStore((s) => (surface ? s.entries[surface.key] : undefined))
  // 桌面拥有的会话由准备会话管（owner === 'desktop' 只来自准备会话的回退 / 路由，ADR 0125）：用户不感知运行层切换，不出「tavotto run」式卡；
  // 停止走准备卡 / 角标上的「停止运行」。**只在存在对应的准备卡片 / 角标时才让位**（`launch_id` 对得上某个条目当前尝试的计划号，
  // 与 `PreparationCard.useStopRun` 同一把尺子）：刷新 / A→B→A 之后准备 store 是空的、没人重建它的卡，这时仍在跑的桌面会话由这里照常显示并给「停止运行」，
  // 否则用户既看不到进度也没有停止入口。终端拥有的照旧
  // 「存在对应条目」不够：A 在跑时用户打开了 B 的卡，A 的条目还在 `entries` 里但没有可见的面——只有当前可见面代表的那个条目才让位
  const surfaced = (s: NativeSessionInfo) =>
    !!surfaceEntry && !!s.launch_id && surfaceEntry?.report?.provider.attempt_id === s.launch_id
  const list = sortSessions(
    Object.values(sessions).filter((s) => s.capture_source === 'ggplot2' || s.owner !== 'desktop' || (!isNativeTerminal(s.state) && !surfaced(s))),
  )
  // 位置不在这里定：画布右上角的堆叠容器（App 的 `data-canvas-corner="top-right"`，缩放 → 会话卡 → 探针）
  // 给 12px 内距与宽度；此前这里自己 absolute 在 right-2 top-2，与快速编辑的缩放、探针互相压（2026-10-07 设计审计 §10.1）
  // 对话框宿主始终挂在同一个位置、不跟着「有没有卡」换位：卡片请它重开对话框后，重新运行会收掉这张卡，
  // 宿主一换位就重挂、正开着的对话框跟着没了
  return (
    <>
      {list.length > 0 && (
        <div data-native-session-cards className="flex w-full min-h-0 flex-col gap-1.5 overflow-y-auto">
          {list.map((s) => (
            <SessionCard key={s.session_id} session={s} />
          ))}
        </div>
      )}
      <NativeGgplotDialogHost />
    </>
  )
}

/** 每档状态的语气：跑着的是中性，停下来能编辑的是重点，坏了的是错误。 */
const TONE: Record<NativeSessionState, 'busy' | 'ready' | 'done' | 'bad'> = {
  pending_confirmation: 'busy',
  waiting_for_cli: 'busy',
  starting_python: 'busy',
  running_script: 'busy',
  waiting_for_figure: 'busy',
  barrier: 'ready',
  continuing: 'busy',
  ended: 'done',
  detached: 'done',
  failed: 'bad',
}


function SessionCard({ session }: { session: NativeSessionInfo }) {
  const fmt = useFormatMessage()
  const [mcpStatus, setMcpStatus] = useState<'idle' | 'granting' | 'ready' | 'failed'>('idle')
  const allowMcp = async () => {
    setMcpStatus('granting')
    try {
      await allowNativeMcpEditing(session.session_id)
      setMcpStatus('ready')
    } catch {
      setMcpStatus('failed')
    }
  }
  const store = useNativeSessionStore()
  const busy = !!store.busy[session.session_id]
  const error = store.errors[session.session_id] ?? null
  const conflicts = store.conflicts[session.session_id] ?? []
  const terminal = isNativeTerminal(session.state)
  const atBarrier = session.state === 'barrier'
  // 正常结束 / 已放手的会话收成一行（2026-10-07 设计审计 §10.1）：它们只剩「发生过」这一件事，不该与一条
  // 还停在屏障上、等人点「继续」的会话占同样大的地方。失败的照旧整张：那是要读的错误
  // 缺 R 包的 ggplot2 会话（桌面拥有）：卡片上就地「安装这些包」，不收成一行（ADR 0224 修订）
  const missing = terminal && session.owner === 'desktop' ? missingRPackages(session) : []
  const setup = missing.length ? (store.ggplotSetup[session.session_id] ?? null) : null
  // 拿不到启动参数（刷新 / 换项目回来）就给不了「让 AI 修复」：那时照旧收成一行
  const hasLaunch = useNativeSessionStore((s) => !!s.ggplotLaunches[session.session_id])
  const rFailure = hasLaunch ? rEnvironmentFailure(session, setup) : null
  const rFixEntry = useAiFixStore((s) => s.entries[rFixKey(session.session_id)])
  // 修复流程只在它有内容的阶段（进行中 / 等你点 / 结束 / 已有别的修复）接管这张卡；发起中 / 等连接 AI 时原卡照旧
  const rFixUi = rFixEntry ? aiFixFlow(rFixKey(session.session_id), rFixEntry) : null
  const rFix = rFixUi ? rFixEntry : undefined
  // R 环境类失败要给「让 AI 修复」，修复进行中要摆修复流程：都不收成一行
  const collapsed =
    terminal && TONE[session.state] === 'done' && !error && conflicts.length === 0 && !missing.length && !rFailure && !rFix
  const closeRFix = () => {
    const fixes = useAiFixStore.getState()
    if (rFixEntry?.phase === 'running' || rFixEntry?.phase === 'waiting') void fixes.cancel(rFixKey(session.session_id))
    else fixes.clear(rFixKey(session.session_id))
  }

  const act = (fn: (id: string) => Promise<void>) => () => fn(session.session_id)

  const confirmTerminate = async () => {
    const ok = await askConfirm({
      title: msg('nativeSession.terminateConfirm.title', undefined, 'workspace'),
      body: msg(
        'nativeSession.terminateConfirm.body',
        { target: session.target_display },
        'workspace',
      ),
      confirmLabel: msg('nativeSession.terminate', undefined, 'workspace'),
      danger: true,
    })
    if (ok) await store.terminate(session.session_id)
  }

  return (
    <section
      aria-label={ns('cardAria', { target: session.target_display })}
      data-state={session.state}
      data-collapsed={collapsed || undefined}
      // 浮层是**环 + 阴影**，不画 border（2026-09-15 打磨批次 A，T3；全面打磨 D31）：
      // 此前 `shadow-pop` 之外还按状态描一圈实色边，两层描边叠在一起；状态由行首那颗
      // 图标说，那是它本来的活。多行浮动面板 = 圆角 12（浮动外观三档，2026-10-07 设计审计 §10.1）；
      // 收成一行的那种是单行浮动条 = 胶囊
      className={cn(
        'pointer-events-auto bg-surface shadow-pop',
        collapsed ? 'rounded-full py-1 pl-2.5 pr-1' : missing.length ? 'rounded-lg px-3.5 py-2.5' : 'rounded-lg px-3 py-2',
      )}
    >
      {rFix ? (
        <RFixBody fix={rFix} ui={rFixUi!} onClose={closeRFix} />
      ) : missing.length > 0 ? (
        <SetupBody session={session} missing={missing} setup={setup} rFailure={rFailure} onClose={() => store.dismiss(session.session_id)} />
      ) : (
      <header className={cn('flex gap-1.5', collapsed ? 'items-center' : 'items-start')}>
        <StateIcon state={session.state} />
        <div className={cn('min-w-0 flex-1', collapsed && 'flex items-baseline gap-1.5')}>
          {/* 标题 12 / 500（此前 11：卡片标题比正文还小一号） */}
          <p className="min-w-0 truncate text-sm font-medium text-ink" title={session.target_display}>
            {session.target_display}
          </p>
          {rFailure ? (
            <div className="flex items-center gap-3">
              <p className="min-w-0 flex-1 text-xs leading-relaxed text-ink-3">{stateLine(session)}</p>
              <RFixButton session={session} failure={rFailure} />
            </div>
          ) : (
            <p className={cn('text-xs text-ink-3', collapsed ? 'shrink-0 truncate' : 'leading-relaxed')}>
              {stateLine(session)}
            </p>
          )}
        </div>
        {!terminal && session.owner === 'desktop' && (
          <Button variant="ghost" size="sm" data-native-stop-owned disabled={busy} onClick={act(store.cancelOwned)}>
            {translate('prep.btn.stop', { ns: 'workspace' })}
          </Button>
        )}
        {terminal && (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={translate('actions.close')}
            onClick={() => store.dismiss(session.session_id)}
          >
            <X size={ICON_SIZE.sm} />
          </Button>
        )}
      </header>
      )}

      {/* 冲突**如实报**：这些 stem 已经被另一条还活着的会话占着（用户在两个
          终端跑了同一个脚本）。静默抢过来的表现是他看到的图突然换成了另一次
          运行的，而界面什么都没说（ADR 0021 §9.2）。 */}
      {conflicts.length > 0 && (
        /* 警示只有一副（全面打磨 D30）：`InlineWarning` 的 surface-hover 底，不是黄块 */
        <div className="mt-1">
          <InlineWarning>
            {ns('assetConflict', { stems: conflicts.join('、'), count: conflicts.length })}
          </InlineWarning>
        </div>
      )}

      {error && (
        <p
          role="alert"
          className="mt-1 flex items-start gap-1 text-xs leading-relaxed text-danger"
        >
          <IconSlot><TriangleAlert size={ICON_SIZE.xs} className="shrink-0" /></IconSlot>
          <span className="min-w-0 flex-1">
            {fmt(backendCodeMsg(error.code, error.params, error.message) as UiMessage)}
          </span>
        </p>
      )}

      {atBarrier && session.capture_source === 'ggplot2' && !!session.descriptors?.length && (
        <div className="mt-1.5">
          <Button variant="secondary" size="sm" loading={mcpStatus === 'granting'} onClick={allowMcp}>
            {ns('allowMcpEditing')}
          </Button>
          {mcpStatus === 'ready' && (
            <p role="status" className="mt-1 text-xs text-ink-3">{ns('mcpEditingReady')}</p>
          )}
          {mcpStatus === 'failed' && (
            <p role="alert" className="mt-1 text-xs text-danger">{ns('mcpEditingFailed')}</p>
          )}
        </div>
      )}

      {/* **三个动作都只在屏障处**。不是排版偏好——`NativeSession` 的每一条
          命令都走 `_require_barrier()`，别的状态下点下去必然拿到
          `native_session_not_at_barrier`。一个必然失败的按钮和一条"作废之后
          还留着的运行并连接"是同一个形状：看起来能做，点了只会得到一条
          描述正常状态的错误。
          脚本正在跑时用户该做什么，卡片那行状态说了（Ctrl+C 在他自己的
          终端里，那个进程是他的）。 */}
      {!terminal && atBarrier && session.owner !== 'desktop' && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1">
          <Button
            variant="primary"
            size="sm"
            loading={busy}
            onClick={act(store.resume)}
            title={session.capture_source === 'ggplot2' ? undefined : ns('resumeHint')}
          >
            <Play size={ICON_SIZE.sm} />
            {ns(session.capture_source === 'ggplot2' ? 'rConsoleResume' : 'resume')}
          </Button>
          <Button variant="secondary" size="sm" disabled={busy} onClick={act(store.detach)}>
            <Unplug size={ICON_SIZE.sm} />
            {ns('detach')}
          </Button>
          {session.capture_source !== 'ggplot2' && (
            <Button variant="danger" size="sm" disabled={busy} onClick={confirmTerminate}>
              {ns('terminate')}
            </Button>
          )}
        </div>
      )}
    </section>
  )
}

const setupText = (key: string, values?: Record<string, unknown>) => ns(`setup.${key}`, values)

/** 「我自己装」「复制安装命令」：复制这句 R 命令（失败静默——命令本来就写在悬停里） */
const copyInstallCommand = (packages: string[]) => {
  void navigator.clipboard?.writeText(rInstallCommand(packages)).catch(() => {})
}

function SetupIcon({ phase }: { phase: NativeGgplotSetup['phase'] | undefined }) {
  if (phase === 'failed') return <IconSlot className="text-sm"><CircleAlert size={ICON_SIZE.sm} className="shrink-0 text-danger" /></IconSlot>
  if (phase === 'running' || phase === 'ready') {
    return <IconSlot className="text-sm"><CircleCheck size={ICON_SIZE.sm} className="shrink-0 text-ink-2" /></IconSlot>
  }
  // 安装中图标保持静态，只有右侧点阵在动
  return <IconSlot className="text-sm"><Box size={ICON_SIZE.sm} className="shrink-0 text-ink-3" /></IconSlot>
}

/** 包名多于 2 个时只说头一个：「ggplot2 等 3 个包」；完整列表放 title */
const shortNames = (missing: string[]) =>
  missing.length > 2 ? setupText('more', { first: missing[0], total: missing.length }) : missing.join('、')

/** 装包失败码 → 卡片里那一句短话的键（`nativeSession.setup.failed.*`）；完整原因在 title */
const SHORT_FAILURE: Record<string, string> = {
  r_package_unavailable: 'unavailable',
  r_install_offline: 'offline',
  r_install_timeout: 'timeout',
  r_install_failed: 'failed',
}

/**
 * 缺包卡（原型 ④–⑦，2026-12-01 用户嫌挤后改两行各管各的）：
 * 第一行 图标 · 文件名 ……… 小字入口 · ×；第二行 一句话 ……… 主按钮 / 点阵进度。
 * 文件名不再和入口、按钮抢同一行；两行行高固定，四态同高、不随状态跳。
 */
function SetupBody({ session, missing, setup, rFailure, onClose }: {
  session: NativeSessionInfo; missing: string[]; setup: NativeGgplotSetup | null; rFailure: RFailure | null; onClose: () => void
}) {
  const fmt = useFormatMessage()
  const names = shortNames(missing)
  const command = rInstallCommand(missing)
  const target = session.target_display
  const link = (label: string, title: string) => (
    <button
      type="button"
      data-native-setup-copy
      title={title}
      className="shrink-0 whitespace-nowrap text-xs text-ink-3 underline-offset-2 hover:text-ink hover:underline focus-visible:text-ink"
      onClick={() => copyInstallCommand(missing)}
    >
      {label}
    </button>
  )
  let line: string
  let full: string | null = null
  let tail: React.ReactNode = null
  if (!setup) {
    line = setupText('missing', { packages: names })
    tail = link(setupText('self'), setupText('selfHint', { command }))
  } else if (setup.phase === 'installing') {
    line = setupText('installing', { packages: names })
  } else if (setup.phase === 'failed') {
    const { code, params, message } = setup.error
    // 一句话只有一行：已知失败用卡片专用的短句（完整原因放 title），不认识的码退回完整文案
    const short = SHORT_FAILURE[code ?? '']
    full = fmt(backendCodeMsg(code, params, message) as UiMessage)
    line = short ? setupText(`failed.${short}`, { packages: names }) : full
    tail = link(setupText('copy'), command)
  } else if (setup.phase === 'running') {
    line = setupText('running')
  } else {
    line = setupText('ready', { packages: names })
  }
  return (
    <>
      <header className="flex h-6 items-center gap-2.5">
        <SetupIcon phase={setup?.phase} />
        <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink" title={target}>{target}</span>
        {tail}
        {/* 关闭 × 只有一个（缺包卡一定是终态） */}
        {/* 热区不变，× 的图形右缘与下一行主按钮右缘对齐 */}
        <Button variant="ghost" size="icon-sm" className="-mr-1.5" aria-label={translate('actions.close')} onClick={onClose}>
          <X size={ICON_SIZE.sm} />
        </Button>
      </header>
      {/* 第二行与文件名左对齐（图标 16 + 间距 10） */}
      <div className="mt-1 flex h-7 items-center gap-3 pl-[26px]">
        <p
          className="min-w-0 flex-1 truncate text-xs text-ink-2"
          data-native-setup={setup?.phase ?? 'missing'}
          title={full ?? (missing.length > 2 ? missing.join('、') : line)}
          aria-live="polite"
        >
          {line}
        </p>
        {/* 装包失败：「让 AI 修复」作次按钮放在「重试」左边（用户 2026-12-02 选第二行次按钮） */}
        {setup?.phase === 'failed' && rFailure && <RFixButton session={session} failure={rFailure} />}
        <SetupAction session={session} setup={setup} />
      </div>
    </>
  )
}

/** 卡片右侧的那一个主按钮 / 进度（卡片不变高） */
function SetupAction({ session, setup }: { session: NativeSessionInfo; setup: NativeGgplotSetup | null }) {
  const store = useNativeSessionStore()
  const id = session.session_id
  if (setup?.phase === 'installing' || setup?.phase === 'running') {
    return <ProgressBar pct={null} label={setupText(setup.phase)} className="w-16 shrink-0 self-center" data-native-setup-progress />
  }
  const primary =
    setup?.phase === 'ready'
      ? <Button variant="primary" size="sm" className="shrink-0 whitespace-nowrap" data-native-setup-rerun onClick={() => void store.rerunGgplot(id)}>{setupText('rerun')}</Button>
      : (
        <Button variant="primary" size="sm" className="shrink-0 whitespace-nowrap" data-native-setup-install onClick={() => void store.installGgplotPackages(id)}>
          {setupText(setup?.phase === 'failed' ? 'retry' : 'install')}
        </Button>
      )
  // 关闭 × 只有一个：由卡片头部的终态那一颗负责（缺包卡一定是终态）
  return primary
}

function StateIcon({ state }: { state: NativeSessionState }) {
  const tone = TONE[state]
  return <IconSlot className="text-sm">{stateGlyph(tone)}</IconSlot>
}

function stateGlyph(tone: (typeof TONE)[NativeSessionState]) {
  if (tone === 'busy') {
    return <Spinner size={ICON_SIZE.sm} className="text-ink-3" />
  }
  if (tone === 'ready') return <Pause size={ICON_SIZE.sm} className="shrink-0 text-ink-2" />
  if (tone === 'bad') return <TriangleAlert size={ICON_SIZE.sm} className="shrink-0 text-danger" />
  return <span className="h-2 w-2 shrink-0 rounded-full bg-border-strong" />
}

/**
 * 这一行说的是「现在是什么情况」，不是状态名。
 *
 * 三档终态各带上它自己的事实：`ended` 报退出码与捕获张数（脚本的退出码是
 * **原样透传**的，不是 Tavotto 的判断）、`failed` 报后端给的稳定 code、
 * `detached` 说清楚脚本还在自己跑。
 */
function stateLine(s: NativeSessionInfo): string {
  if (s.capture_source === 'ggplot2' && s.script_error?.message) {
    // 已知失败（缺包、找不到对象……）按码说人话；不认识的码与 R 自己的报错退回原文
    const { code, params, message } = s.script_error
    return code
      ? translate(`backend.${code}`, { ns: 'errors', ...params, defaultValue: message })
      : message
  }
  switch (s.state) {
    case 'barrier':
      if (s.capture_source === 'ggplot2' && s.owner === 'terminal') return ns('rConsoleReady')
      return s.script_error
        ? ns('state.barrierAfterError')
        : ns('state.barrier', { count: s.stems.length })
    case 'ended':
      return ns(s.exit_code ? 'state.endedWithCode' : 'state.ended', {
        code: s.exit_code ?? 0,
        figures: s.figures_captured,
      })
    case 'failed':
      return translate(
        `backend.${s.terminal_error?.code ?? ''}`,
        // 没有对应文案时退回后端原文；再没有就一句通用的
        {
          ns: 'errors',
          defaultValue: s.terminal_error?.message || ns('state.failed'),
        },
      )
    default:
      return ns(`state.${s.state}`)
  }
}
