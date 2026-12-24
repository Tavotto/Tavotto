import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'
import { useTranslation } from 'react-i18next'
import { useEnvStore } from '@/store/envStore'
import { useDepRepairStore } from '@/store/depRepairStore'
import { askConfirm, useUiStore } from '@/store/uiStore'
import { formatMessage, msg, t as translate } from '@/i18n'
import { backendCodeMsg, type EngineSource, type ProjectEnvFailure } from '@/lib/api'
import { PRODUCT_NAME } from '@/lib/brand'
import { currentProjectId } from '@/lib/session'
import { InputRemapRows, ScriptBackupRows, WorkdirRow } from './WorkdirRow'
import { GroupNotice, SettingRow } from './settings/SettingRow'
import { MiddleEllipsis } from './ui/MiddleEllipsis'
import { CircleAlert, Ellipsis, RotateCcw } from './ui/icons'
import { ICON_SIZE, IconSlot } from './ui/Icon'
import { Button, IconButton } from './ui/Button'
import { FieldGroup } from './ui/FormSection'
import { TextInput } from './ui/Input'
import { Card } from './ui/Card'
import { Details, Summary } from './ui/Details'
import { CoverageDetailList } from './OriginDetails'
import { Menu, MenuItem } from './ui/Menu'
import { Notice } from './ui/Notice'

/**
 * 渲染环境的状态与出口。
 *
 * 三种局面，给的东西完全不同：
 *
 *  1. **一切正常**（多数用户，尤其 Windows 桌面版——安装包自带内置环境）。
 *     `compact` 时什么都不显示：正常工作流里不该有一个常驻卡片提醒你「环境没问题」。
 *     设置页 / 「渲染环境」对话框里是一组行（解释器 / 运行目录 / 记住的数据位置 / 脚本备份）。
 *  2. **缺环境**（源码 / pip 安装，机器上没有科学栈）：给「自动安装」按钮。
 *  3. **内置环境缺失或损坏**（桌面版）：这不是用户的环境问题，是我们的安装包
 *     不完整——只能让他重装，绝不假装能现场修（embeddable 里连 pip 都没有）。
 *
 * 「用户脚本要的包内置环境里没有」是第四种，由渲染错误单独引导（见
 * MissingDependencyCard），不在这里处理——那时环境本身是好的。
 */

/** 本卡片的文案在 errors:engine.* 下 */
const en = (key: string, values?: Record<string, unknown>) =>
  translate(`engine.${key}`, { ns: 'errors', ...(values ?? {}) })

/**
 * 失败出在**用户自己选的环境**上（显式指定的解释器用不了、Conda 激活失败）：与安装包是否完整无关，
 * 桌面版也不许说成「安装文件不完整」（后端同一张表：`bootstrap.USER_ENV_FAILURE_CODES`）。
 */
const USER_ENV_FAILURE_CODES = new Set([
  'explicit_python_unusable',
  'project_python_unusable',
  'conda_launcher_unavailable',
])

/** 后端给的是稳定的 source 枚举，人话在这里按当前语言取。
 *  产品名走 `brand.ts`——界面文案里不手写它（根 AGENTS.md）。 */
const sourceLabel = (source: EngineSource): string =>
  en(`sourceLabel.${source || 'unknown'}`, { product: PRODUCT_NAME })

/**
 * 标题：组形态（设置页 / 「渲染环境」对话框）没有「渲染环境」那行正常态小标——组标题由页面给、
 * 对话框标题栏就是它（2026-10-07 设计审计 §10.2：小标与对话框标题重复）。状态句标题
 * （「尚未配置渲染环境」「内置环境不完整」）说的是对话框标题说不出的事，任何宿主里都照画。
 */
export function EngineEnvironmentCard({ compact }: { compact?: boolean }) {
  useTranslation('errors')
  const { env, log, installing, refresh } = useEnvStore()

  useEffect(() => {
    if (!env) void refresh()
  }, [env, refresh])

  if (!env) return null
  // 正常工作流里不制造多余提示：环境没问题时，紧凑位置（图内元素面板）什么都不显示
  if (env.ok && compact) return null
  const userEnvFailure = !env.ok && !!env.code && USER_ENV_FAILURE_CODES.has(env.code)
  const userEnvFailureText = () =>
    formatMessage(backendCodeMsg(env.code, undefined, env.error ?? ''))

  // ---- 紧凑位置（图内元素面板 / 脚本区里的错误块）：一张卡 ------------------------
  // 它在那里是插进别的内容之间的一段独立提示，不套框就散了
  if (compact) {
    const title = (key: string) => <h3 className="type-section">{en(key)}</h3>
    if (userEnvFailure) {
      return (
        <Card data-engine-env-card appearance="raised" padding="md" className="flex flex-col gap-2.5">
          <div>
            {title('unusableTitle')}
            <p className="mt-1 text-xs leading-relaxed text-ink-2">{userEnvFailureText()}</p>
            <EnvironmentAdviceRow />
          </div>
        </Card>
      )
    }
    if (env.runtime?.expected) {
      return (
        <Card data-engine-env-card appearance="raised" padding="md" className="flex flex-col gap-2.5">
          <div>
            {title('incompleteTitle')}
            <p className="mt-1 text-xs leading-relaxed text-ink-2">
              {en('incompleteBefore')}
              {en(env.code === 'bundled_runtime_invalid' ? 'incompleteInvalid' : 'incompleteMissing')}
              {en('incompleteAfter')}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-ink-3">{en('incompleteHint')}</p>
            <EnvironmentAdviceRow />
          </div>
        </Card>
      )
    }
    return (
      <Card data-engine-env-card appearance="raised" padding="md" className="flex flex-col gap-2.5">
        <div>
          {title('missingTitle')}
          <p className="mt-1 text-xs leading-relaxed text-ink-2">{en('missingBody')}</p>
          <EnvironmentAdviceRow />
        </div>
        <AutoInstall />
        {log && <InstallLog log={log} />}
      </Card>
    )
  }

  /**
   * 设置页 / 「渲染环境」对话框：**一组行**（2026-10-07 设计审计 §9.1，P0「Python 与运行」组）。
   * 此前是重复标题 + 段落 + 三段 `border-t` 碎片 + 左对齐按钮——读起来是一篇说明，不是设置。
   * 现在：解释器 / 运行目录 / 记住的数据位置 / 脚本备份各一行，缺件是组内一条 danger Notice。
   * 这一组的根就是 `data-engine-env-card`（判「这里只有一份环境界面」认它）。
   */
  return (
    <FieldGroup data-engine-env-card>
      {userEnvFailure && (
        <GroupNotice tone="danger" title={en('unusableTitle')}>
          {userEnvFailureText()}
        </GroupNotice>
      )}
      {!env.ok && !userEnvFailure && env.runtime?.expected && (
        <GroupNotice tone="danger" title={en('incompleteTitle')}>
          {en('incompleteBefore')}
          {en(env.code === 'bundled_runtime_invalid' ? 'incompleteInvalid' : 'incompleteMissing')}
          {en('incompleteAfter')} {en('incompleteHint')}
        </GroupNotice>
      )}
      {!env.ok && !userEnvFailure && !env.runtime?.expected && (
        <div role="alert" data-group-notice data-notice="danger" className="flex min-w-0 items-start gap-2 py-2.5 text-sm leading-5 text-ink">
          <IconSlot>
            <CircleAlert size={ICON_SIZE.sm} aria-hidden data-notice-icon="attention" className="text-danger" />
          </IconSlot>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <p className="font-medium text-ink">{en('missingTitle')}</p>
            <span className="text-ink-2">{en('missingBody')}</span>
            {env.can_install ? (
              <span className="text-ink-3">
                {en('autoInstallHintBefore')}
                <strong className="font-medium text-ink-2">{en('autoInstallHintStrong')}</strong>
                {en('autoInstallHintAfter')}
              </span>
            ) : (
              <span className="text-ink-3">
                <NoPython />
              </span>
            )}
            {env.can_install && (
              <div className="pt-1">
                <AutoInstallButton size="sm" />
              </div>
            )}
          </div>
        </div>
      )}
      {!env.ok && log && (
        <div>
          <InstallLog log={log} />
        </div>
      )}
      <InterpreterRow />
      {/* 项目里有自己的 Python 环境、用户还没决定时的一句话 + 一个主按钮（ADR 0114，T05） */}
      <div className="empty:hidden">
        <EnvironmentAdviceRow grouped />
      </div>
      {env.ok && env.project?.open && env.project.source === 'managed_project_env' && <ManagedEnvironmentRow />}
      {env.ok && <WorkdirRow />}
      {env.ok && <InputRemapRows />}
      <ScriptBackupRows />
      {installing && <span className="sr-only">{en('installing')}</span>}
    </FieldGroup>
  )
}

/** 「自动安装」那颗钮（紧凑卡里是整宽主按钮 + 一句说明；组里是 Notice 的动作） */
function AutoInstallButton({ size }: { size?: 'sm' | 'md' }) {
  const { installing, install } = useEnvStore()
  return (
    <Button variant="primary" size={size} onClick={() => void install()} disabled={installing}>
      {en(installing ? 'installing' : 'autoInstall')}
    </Button>
  )
}

function AutoInstall() {
  const env = useEnvStore((s) => s.env)
  if (!env?.can_install) {
    return (
      <p className="text-xs leading-relaxed text-danger">
        <NoPython />
      </p>
    )
  }
  return (
    <>
      <AutoInstallButton />
      <p className="text-xs leading-relaxed text-ink-3">
        {en('autoInstallHintBefore')}
        <strong className="font-medium text-ink-2">{en('autoInstallHintStrong')}</strong>
        {en('autoInstallHintAfter')}
      </p>
    </>
  )
}

function NoPython() {
  return (
    <>
      {en('noPythonBefore')}{' '}
      <a
        href="https://www.python.org/downloads/"
        target="_blank"
        rel="noreferrer"
        className="underline underline-offset-2 hover:text-ink"
      >
        {en('noPythonLink')}
      </a>
      {en('noPythonAfter')}
    </>
  )
}

function InstallLog({ log }: { log: string }) {
  return (
    <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words rounded-sm bg-surface-2 p-1.5 font-mono text-xs text-ink-3">
      {log}
    </pre>
  )
}

/**
 * 解释器一行：现状是「用的是哪一个」（来源的人话；外部解释器在 fill 行再给路径），控件列「更换…」——点开
 * 才在这一行下面展开路径输入框（fill 行）。此前它是卡片底部一颗 ghost「使用其他 Python 环境…」。
 */
function InterpreterRow() {
  useTranslation('errors')
  const { env, setPython } = useEnvStore()
  // 缺依赖装不了时从引导卡直达（`openEngineEnvPicker`）：弹窗一开就把「更换…」的路径输入展开，不让用户再找一遍
  const [editing, setEditing] = useState(() => useUiStore.getState().engineEnvPick)
  const [manual, setManual] = useState('')
  const [error, setError] = useState<string | null>(null)
  if (!env) return null
  const apply = async () => {
    const failure = await setPython(manual.trim() || null)
    setError(failure)
    if (!failure) {
      setManual('')
      setEditing(false)
    }
  }
  const editorId = 'engine-interpreter-editor'
  // 「项目环境」一行并进来之后（S2），这一行显示**这个项目实际在用的**解释器：项目采用了自带的 `.venv`
  // 或为它选的外部 Python 时，`env.source / env.python` 是全局那份，项目那份在 `env.project`（Codex #3027 P2）
  const proj = env.project
  const projActive = !!proj?.open && (proj.source === 'project_venv' || proj.source === 'system')
  const shownSource = projActive ? (proj!.source as EngineSource) : env.source
  const shownPython = projActive ? proj!.python || '.venv' : env.python
  // 内置环境不再重复说明自带科学栈；只有外部解释器才需要露出具体路径
  const showPath = env.ok && (projActive || !env.bundled)
  return (
    <SettingRow
      label={en('interpreterLabel')}
      control="auto"
      status={
        env.ok ? (
          <span className="flex min-w-0 flex-col gap-0.5">
            {/* 有路径时只写路径，来源（「系统 Python / Conda」等）放进悬停（2026-12-17 维护者：去掉多余的说明行）；
                没有路径（内置环境）时来源就是这一行唯一的话 */}
            {showPath && shownPython ? (
              <span data-path-tail className="min-w-0 font-mono" title={`${sourceLabel(shownSource)} · ${shownPython}`}>
                <MiddleEllipsis text={shownPython} kind="path" title={false} />
              </span>
            ) : (
              <span>{sourceLabel(shownSource)}</span>
            )}
          </span>
        ) : undefined
      }
      data-settings-anchor="project.python"
      data-engine-interpreter
      below={
        editing ? (
          <div className="flex min-w-0 flex-col gap-2">
            {editing && (
              <div id={editorId} className="flex min-w-0 flex-col gap-1.5">
                <div className="flex items-center gap-1.5">
                  <TextInput
                    value={manual}
                    autoFocus
                    onChange={(e) => setManual(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') void apply()
                    }}
                    placeholder={en('pathPlaceholder')}
                    aria-label={en('pathAria')}
                    className="min-w-0 flex-1"
                  />
                  <Button variant="secondary" size="sm" onClick={() => void apply()}>
                    {en('apply')}
                  </Button>
                </div>
                <p className="type-caption">
                  {en('useOtherHintBefore', { product: PRODUCT_NAME })}
                  <strong className="font-medium text-ink-2">{en('useOtherHintStrong')}</strong>
                  {en('useOtherHintAfter')}
                </p>
                {error && <Notice tone="danger">{error}</Notice>}
              </div>
            )}
          </div>
        ) : undefined
      }
    >
      <ProjectEnvironmentRevert />
      <Button
        variant="secondary"
        size="sm"
        aria-expanded={editing}
        aria-controls={editing ? editorId : undefined}
        onClick={() => setEditing((v) => !v)}
      >
        {en('changeInterpreter')}
      </Button>
    </SettingRow>
  )
}

/**
 * 项目里有自己的 Python 环境、而用户还没决定用哪个时的一句话 + 一个主按钮（ADR 0114）。
 *
 * 一切都是后端 `project.recommendation` 的投影：要不要问（`decision.needs_decision`）、问哪一个
 * （`recommended_id`）、谁锁着（`decision.locked_by`）。这里**不自写「能不能跑」的判据**——点「使用它」时后端
 * 现场检查所选的环境，环境起不来 / 在这期间被重建会带着稳定 code 回来，原样翻成一句话。
 */
function EnvironmentAdviceRow({ grouped = false }: { grouped?: boolean }) {
  useTranslation('errors')
  const { env, adoptCandidate, setProjectPython } = useEnvStore()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const rec = env?.project?.recommendation
  if (!rec) return null
  // 在设置组里：分隔线与内边距由组给，问句与按钮同一行；在卡片里仍是正文下面、用一条线隔开的一段
  const box = grouped ? 'flex min-h-7 flex-wrap items-center gap-x-6 gap-y-1.5' : 'mt-1.5 flex flex-col gap-1.5 border-t border-border pt-1.5'
  const question = grouped ? 'min-w-48 flex-1 text-base leading-5 text-ink' : 'text-xs text-ink-2'
  const hasProjectEnv = rec.candidates.some((c) => c.scope === 'project')
  if (rec.decision.locked_by && hasProjectEnv) {
    return (
      <p className={cn('text-xs leading-relaxed text-ink-3', !grouped && 'mt-1.5 border-t border-border pt-1.5')} data-env-advice-locked>
        {en('envAdviceLocked')}
      </p>
    )
  }
  const run = async (task: () => Promise<string | null>) => {
    setBusy(true)
    setError(await task())
    setBusy(false)
  }
  if (!rec.decision.needs_decision) {
    // ADR 0114 之前无提示自动采用的记录（`legacy_auto`）照常生效；确认模式下给一次一键确认（T09）：对此刻在用的那个
    // 候选走同一个采用端点，记录升级为 confirmed——一句话 + 一个主按钮，不确认也照旧能用。检测模式（默认，ADR 0114 §六）
    // 不让用户确认环境：自动定下的就是定下了，这一行不出现（老后端没有 `mode`，它们是确认模式）
    const confirming = (rec.decision.mode ?? 'confirm') === 'confirm'
    const current =
      confirming && rec.decision.consent === 'legacy_auto' ? rec.candidates.find((c) => c.current) : undefined
    if (!current) return null
    return (
      <div className={box} data-env-advice-legacy>
        <span className={question}>
          {en('envAdviceLegacy', { name: current.python_relative || current.name || current.id })}
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant="primary" size="sm" disabled={busy} onClick={() => void run(() => adoptCandidate(current))}>
            {en('envAdviceConfirm')}
          </Button>
        </div>
        {error && <p className="basis-full text-xs text-danger">{error}</p>}
      </div>
    )
  }
  const pick = rec.candidates.find((c) => c.id === rec.recommended_id)
  if (!pick) return null
  return (
    <div className={box} data-env-advice>
      <span className={question}>
        {/* 项目内的环境给项目相对路径；没有就用线索里的名字 */}
        {en('envAdviceAsk', { name: pick.python_relative || pick.name || pick.id })}
      </span>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button variant="primary" size="sm" disabled={busy} onClick={() => void run(() => adoptCandidate(pick))}>
          {en('envAdviceUse')}
        </Button>
        <Button variant="ghost" size="sm" disabled={busy} onClick={() => void run(() => setProjectPython(null))}>
          {en('envAdviceBuiltIn', { product: PRODUCT_NAME })}
        </Button>
      </div>
      {/* 这个环境对脚本要的库的覆盖度（后端 `candidate.coverage.detail`，只有检查过才有）：每个 detail 码一句人话，默认收起 */}
      {(pick.coverage?.detail?.length ?? 0) > 0 && (
        <Details className="basis-full text-xs text-ink-3" data-env-advice-coverage>
          <Summary className="text-ink-2">{en('repairDetails')}</Summary>
          <div className="mt-1">
            <CoverageDetailList detail={pick.coverage?.detail} />
          </div>
        </Details>
      )}
      {error && <p className="basis-full text-xs text-danger">{error}</p>}
    </div>
  )
}

/**
 * 项目改用了自己的 / 项目之外的解释器时，「改回内置环境」那颗钮（ADR 0018）。
 *
 * 它不再自成一行（路径与解释器行重复）：并进 `InterpreterRow` 的控件列，条件不变——
 * 项目打开、不是 Tavotto 替项目建的环境、来源是项目 `.venv` 或项目之外的系统解释器。
 * 缘由（缺包时自动采用 / 用户挑的，ADR 0044 / 0107）放进按钮的 title。
 */
function ProjectEnvironmentRevert() {
  const { env, setProjectPython } = useEnvStore()
  const project = env?.project
  if (!env?.ok || !project?.open) return null
  if (project.source === 'managed_project_env') return null
  const system = project.source === 'system'
  if (project.source !== 'project_venv' && !system) return null
  const why =
    project.module && (project.automatic || system)
      ? system
        ? project.automatic
          ? en('projectEnvWhySystemAuto', { module: project.module })
          : en('projectEnvWhySystem', { module: project.module })
        : en('projectEnvWhy', { module: project.module })
      : undefined
  return (
    <Button variant="secondary" size="sm" title={why} data-env-use-builtin onClick={() => void setProjectPython(null)}>
      {en('projectEnvUseBuiltIn', { product: PRODUCT_NAME })}
    </Button>
  )
}

/**
 * Tavotto 替这个项目建的环境（ADR 0019）：现状 = 版本，说明 = 装了什么；「重建」是会真动环境的高影响动作，
 * 收进行尾 ⋯ 并先确认（与包管理页同一句确认、同一个 `rebuildManaged`）。此前它是 `DependencyRepairCard`
 * 里的 `ManagedEnvironmentRow`（一段 `border-t` 碎片 + 左对齐的 secondary，点了就重建、不问）。
 * 只对**我们自己建的**环境出现：用户的 `.venv` 不归我们重建，那是他的东西。
 */
function ManagedEnvironmentRow() {
  useTranslation('errors')
  const env = useEnvStore((s) => s.env)
  const repairBusy = useDepRepairStore((s) => s.busy)
  const rebuildRunningFor = useDepRepairStore((s) => s.rebuildRunningFor)
  const rebuildManaged = useDepRepairStore((s) => s.rebuildManaged)
  // 本项目的重建还没结束时起不了第二次（别的项目的重建不挡这里，#606）
  const busy = repairBusy || rebuildRunningFor(currentProjectId())
  const managed = env?.project?.managed
  if (!env?.project?.open || !managed?.exists) return null
  const rebuild = async () => {
    const ok = await askConfirm({
      title: msg('settings.packages.confirm.rebuildTitle', undefined, 'dialogs'),
      body: msg('settings.packages.confirm.rebuildBody', undefined, 'dialogs'),
      confirmLabel: msg('settings.packages.confirm.rebuildAction', undefined, 'dialogs'),
      danger: true,
    })
    if (ok) await rebuildManaged()
  }
  return (
    <SettingRow
      label={en('projectEnvLabel')}
      status={en('managedEnvUsing', { version: managed.python_version || '?', product: PRODUCT_NAME })}
      description={
        managed.installed.length > 0
          ? en('managedEnvInstalled', {
              packages: managed.installed.map((p) => `${p.distribution} ${p.resolved_version}`).join('、'),
            })
          : undefined
      }
      data-managed-env
    >
      <Menu
        align="end"
        width={220}
        trigger={
          <IconButton label={en('envActions')} iconSize="sm">
            <Ellipsis size={ICON_SIZE.sm} aria-hidden />
          </IconButton>
        }
      >
        <MenuItem icon={RotateCcw} danger disabled={busy} onSelect={() => void rebuild()}>
          {en('managedEnvRebuild', { product: PRODUCT_NAME })}
        </MenuItem>
      </Menu>
    </SettingRow>
  )
}

/**
 * 用户脚本 import 了当前渲染环境里没有的包。
 *
 * 顺序是有讲究的：**先给项目自己的环境，再给手填路径**。绝大多数科研项目
 * 旁边就有一个能跑通的 `.venv`，一键切过去比让用户去翻自己 conda 环境的
 * 解释器路径低太多门槛（这正是 Session 7 的起点）。
 *
 * 这一档**始终不提供「帮你装上」**：往内置环境里随便 pip install 会让它不再
 * 可复现，也让「重装就能修」这条退路失效。
 *
 * `projectEnv` 是后端说明「自动接手为什么没成」的结构化原因——四种情况用户
 * 要做的事完全不同，混成一句话等于把可执行的出路藏起来。
 */
export function MissingDependencyCard({
  module,
  projectEnv,
  installRoute,
}: {
  module: string
  projectEnv?: ProjectEnvFailure
  installRoute?: string
}) {
  useTranslation('errors')
  const { env, setPython, setProjectPython, adoptCandidate } = useEnvStore()
  const [manual, setManual] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const pkg = module || en('missingModulePackage')
  // 后端发现到但还没在用的候选。`projectEnv.candidates` 是这次失败时算出来的，
  // 没有它就退回环境状态里那份（用户是从设置页看到这张卡的场合）。
  const confirmation = projectEnv?.code === 'environment_confirmation_required'
  const recommendation = projectEnv?.recommended
  const boundCandidate = recommendation?.id && recommendation.generation
    ? { id: recommendation.id, generation: recommendation.generation }
    : null
  // 确认路径只呈现这次错误里绑定了身份/代次的候选；旧响应缺少绑定时不能退回无代次采用。
  const candidates = confirmation
    ? (boundCandidate && recommendation ? [recommendation.venv] : [])
    : projectEnv?.candidates?.length
      ? projectEnv.candidates
      : (env?.project?.can_use_project_venv ?? [])

  /** 四种「没接手成」各有各的下一步，绝不合并成一句 */
  const reason = (() => {
    switch (projectEnv?.code) {
      case 'project_env_module_missing':
        return en('projectEnvAlsoMissing', { venv: projectEnv.venv || '.venv', module: pkg })
      case 'project_env_no_matplotlib':
        return en('projectEnvNoMatplotlib', { venv: projectEnv.venv || '.venv' })
      case 'project_env_unsupported_python':
        return en('projectEnvUnsupported', {
          venv: projectEnv.venv || '.venv',
          version: projectEnv.python_version || '?',
        })
      case 'project_env_unusable':
        return en('projectEnvUnusable', { venv: projectEnv.venv || '.venv' })
      case 'project_env_worker_import_failed':
        return en('projectEnvWorkerImport', { venv: projectEnv.venv || '.venv' })
      case 'project_env_not_found':
        return en('projectEnvNotFound', { module: pkg })
      case 'environment_confirmation_required':
        // 项目环境体检通过、缺的包也在里面：这是建议，下面的候选按钮就是「使用」（ADR 0114）
        return en('projectEnvRecommended', { venv: projectEnv.recommended?.venv || '.venv', module: pkg })
      default:
        return null
    }
  })()

  const applyVenv = async (rel: string) => {
    setBusy(true)
    setError(await (confirmation && boundCandidate
      // 带上发现这个建议时的脚本与缺的包：后端照同一个脚本枚举候选（脚本在子目录、venv 也在子目录时才找得到），
      // 并连缺的包一起重新体检
      ? adoptCandidate(boundCandidate, recommendation?.script || undefined, module || undefined)
      : setProjectPython(rel)))
    setBusy(false)
  }

  if (installRoute === 'unsupported_platform') {
    return (
      <Card>
        <p className="type-caption">{translate('prep.line.depsPlatform', { ns: 'workspace', module })}</p>
      </Card>
    )
  }

  return (
    <Card className="flex flex-col gap-2.5">
      <div>
        <h3 className="type-section">
          {/* 包名是脚本里的标识符，原样显示 */}
          {en('missingModuleTitle', { module: pkg })}
        </h3>
        <p className="mt-1 text-xs leading-relaxed text-ink-2">
          {reason ?? en('missingModuleBody')}
        </p>
      </div>

      {/* 1. 项目自己就有能用的环境——一键切过去，门槛最低的那条路 */}
      {candidates.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <span className="text-xs text-ink-2">{en('projectEnvPick')}</span>
          <div className="flex flex-wrap gap-1.5">
            {candidates.map((rel) => (
              <Button key={rel} data-env-candidate={boundCandidate?.id ?? rel} disabled={busy} onClick={() => void applyVenv(rel)}>
                {rel}
              </Button>
            ))}
          </div>
        </div>
      )}

      {/* 2. 都不行时才轮到手填路径（Conda / pyenv / 项目外的环境） */}
      <div className="flex flex-col gap-1.5">
        <span className="text-xs text-ink-2">{en('useOther')}</span>
        <div className="flex items-center gap-1.5">
          <TextInput
            value={manual}
            onChange={(e) => setManual(e.target.value)}
            placeholder={en('pathPlaceholder')}
            aria-label={en('pathAria')}
          />
          <Button onClick={() => void setPython(manual.trim() || null).then(setError)}>
            {en('apply')}
          </Button>
        </div>
      </div>

      {error && <p className="text-xs text-danger">{error}</p>}
    </Card>
  )
}
