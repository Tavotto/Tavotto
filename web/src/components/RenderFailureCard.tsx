import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, CircleAlert, Copy } from '@/components/ui/icons'
import { Button } from '@/components/ui/Button'
import { CardClose } from '@/components/ui/CardClose'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { t as translate } from '@/i18n'
import { useFormatMessage } from '@/i18n/react'
import { focusObject } from '@/lib/issueFocus'
import { DURATION, usePresence } from '@/lib/motion'
import { failureName, type FailureGroup } from '@/lib/renderFailureCard'
import { ENVIRONMENT_CODES, WORKDIR_CODES, WORKDIR_CONFIRMATION_CODE } from '@/lib/api'
import { currentProjectId } from '@/lib/session'
import { startFailureAiFix } from '@/store/failureAiFix'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useDocumentStore } from '@/store/documentStore'
import { useEnvStore } from '@/store/envStore'
import { useFeedbackCornerBusy } from '@/store/feedbackCorner'
import { useRenderFailureCardStore, visibleFailureGroups } from '@/store/renderFailureCardStore'
import { requestRender } from '@/store/renderScheduler'
import { useCornerCardRect, useCornerStyle } from './FeedbackCorner'

/**
 * 右下角的图渲染失败卡（用户 2026-12 实测：底部错误胶囊放不下一句完整的原因，修复入口还要先选中图、打开右侧属性栏才出现）。
 *
 * 一句话标题（图名中间省略）+ 一句说清原因的正文（完整显示、能换行）+ 一个主按钮 + 可选一个次按钮 + 复制详情 + ×。
 * 位置、宽度、层级与反馈卡（`FeedbackCorner`）同一套：窗口右下角、不推挤布局、`z-drawer`（在任何对话框之下）。
 * 让位顺序 **反馈卡 > 失败卡 > 动画卡**：反馈卡在场时这张不画（不关、不丢，回来还在）；有模态对话框开着时也不画
 * （关掉对话框后回来）；读屏播报不受影响。
 *
 * 卡是渲染态与文档的投影（`lib/renderFailureCard`）：同一原因的多张图合成一张、写明几张；渲染成功 / 图被删 / 切项目时
 * 自己没了；× 关掉的那次失败不重弹，重新失败才再弹。不同原因同时在时只露最新的一张，旁边写还有几项，关掉它露下一张。
 *
 * 主按钮按失败类型给，**不需要用户先选中图或打开属性栏**：
 *  - 缺一个包、有一键修复：「一键修复」→ 打开「准备环境」对话框（`RepairEnvironmentDialog`，里面就是属性栏那张修复卡，
 *    授权、披露、进度、取消、重试都是它的，这里不碰安装）；
 *  - 跑前依赖准备（缺好几个包）：「一键修复」→ 把那份联合计划交回「准备环境」对话框（`DependencyPrepareDialog`，被「稍后」关过之后用）；
 *  - 脚本自己报错：「让 AI 修复」（`store/failureAiFix`：准备会话里已有失败运行就直接用，没有就按「打开并运行」跑一次再接），次按钮「重试渲染」；
 *  - 先选运行目录 / 找不到数据：属性栏错误块上同一颗按钮（同一份载荷、同一个 envStore 入口）；
 *  - 没有脚本可跑的失败（运行时图等）：「重试渲染」，「查看详情」退为次按钮；
 *  - 要换渲染环境 / 脚本文件不在（出口在属性栏里）：「查看详情」→ 选中那张图并打开右侧（`focusObject`，问题面板同一个定位入口）。
 */
export type FailureAction =
  | { kind: 'repair' }
  | { kind: 'prepare' }
  | { kind: 'ai'; script: string }
  | { kind: 'workdir' }
  | { kind: 'missingInput' }
  | { kind: 'retry' }
  | { kind: 'details' }

/** 缺一个包时「一键修复」是不是真的有得点：能解析出包名、轮次没用完（其余情形修复卡里是别的出路，主按钮不说「一键」） */
function repairable(group: FailureGroup): boolean {
  const offer = group.lead.render.dependencyRepair
  return !!offer && !!offer.requirement && offer.code !== 'dependency_repair_rounds_exhausted'
}

/** 不是「脚本自己报错」的失败：环境类、脚本文件不在、要先选运行目录 */
function isNonScriptFailure(code: string | undefined): boolean {
  return (ENVIRONMENT_CODES as readonly string[]).includes(code ?? '') || code === 'script_source_missing' || code === WORKDIR_CONFIRMATION_CODE
}

function actionOf(group: FailureGroup): FailureAction {
  const r = group.lead.render
  if (r.code === 'missing_dependency' && repairable(group)) return { kind: 'repair' }
  if (r.dependencyPreparation) return { kind: 'prepare' }
  // 属性栏错误块给的出口（`ErrorBlock`）：同一份载荷、同一个入口，不另造
  if (r.code === WORKDIR_CONFIRMATION_CODE && r.confirmation) return { kind: 'workdir' }
  if (r.missingInput) return { kind: 'missingInput' }
  const script = group.lead.panel.script
  // 脚本自己报错：「让 AI 修复」（准备会话已有失败运行就直接用，没有就先按现有的「打开并运行」跑一次，见 `store/failureAiFix`）
  if (script && !isNonScriptFailure(r.code) && !r.dependencyRepair) return { kind: 'ai', script }
  // 环境类（要换渲染环境）与脚本文件不在（要接回脚本）的出口在属性栏里，重试只会再报同一句：落到「查看详情」
  if (isNonScriptFailure(r.code)) return { kind: 'details' }
  // 其余（脚本报错等）：没有别的出路时主按钮就是重试渲染，与属性栏错误块同一个动作
  return { kind: 'retry' }
}

/** 选中那张图并打开右侧（与问题面板同一个定位入口） */
function showDetails(group: FailureGroup): void {
  const { documentId } = useDocumentStore.getState()
  focusObject({ documentId, canvasId: group.lead.canvasId, objectId: group.lead.panel.id, gid: null })
}

/** 同一原因的每一张图都重来（属性栏的「重试渲染」只管选中的那一张） */
function retryAll(group: FailureGroup): void {
  for (const p of group.panels) requestRender(p.panel, true)
}

function runAction(group: FailureGroup, action: FailureAction): void {
  switch (action.kind) {
    case 'repair':
      useRenderFailureCardStore.getState().openDialog(group.key)
      return
    case 'prepare': {
      const offer = group.lead.render.dependencyPreparation
      if (offer) useEnvStore.getState().requestDependencyPreparation(offer, currentProjectId())
      return
    }
    case 'ai':
      startFailureAiFix(action.script, group.panels.map((p) => p.panel))
      return
    case 'workdir': {
      const c = group.lead.render.confirmation
      if (c) useEnvStore.getState().requestWorkdirConfirmation(c, currentProjectId())
      return
    }
    case 'missingInput': {
      const o = group.lead.render.missingInput
      if (o) useEnvStore.getState().requestMissingInput(o, currentProjectId())
      return
    }
    case 'retry':
      retryAll(group)
      return
    case 'details':
      showDetails(group)
  }
}

/** 主按钮的文案 */
function primaryLabel(action: FailureAction): string {
  switch (action.kind) {
    case 'repair':
    case 'prepare':
      return translate('engine.oneClickRepair', { ns: 'errors' })
    case 'ai':
      return translate('prep.btn.aiFix', { ns: 'workspace' })
    case 'workdir':
      return translate('engine.workdirChooseButton', { ns: 'errors' })
    case 'missingInput':
      return translate('engine.missingInputOpen', { ns: 'errors' })
    case 'retry':
      return translate('element.retryRender', { ns: 'inspector' })
    case 'details':
      return translate('renderFailure.viewDetails', { ns: 'workspace' })
  }
}

/**
 * 正文那一句原因。缺包：渲染响应只带 `module`、不带 `params`，通用的 `backend.missing_dependency`（「缺少依赖包：{{module}}」）
 * 会留着没填的占位符——按包名用修复卡标题那句现成文案（「渲染环境里没有 {{module}}」）；其余按渲染态里存的描述符现翻。
 */
function reasonText(fmt: (m: FailureGroup['error']) => string, g: FailureGroup): string {
  return g.code === 'missing_dependency' && g.module
    ? translate('engine.missingModuleTitle', { ns: 'errors', module: g.module })
    : fmt(g.error)
}

/**
 * 这张图的失败此刻是不是已经由右下角的卡说全了：卡在场、说的就是它，而且卡上的按钮（交给 AI 修复 / 重试渲染）与复制详情
 * 覆盖了属性栏错误块的全部出口。是的话属性栏不再把同一句原因写第二遍；卡被关掉、被反馈卡顶掉，或错误块另有出口
 * （换运行目录、接回脚本、补数据……）时属性栏照旧显示。
 */
export function useFailureCardCovers(panelId: string): boolean {
  const cornerBusy = useFeedbackCornerBusy()
  const covers = useRenderFailureCardStore((s) => {
    // 没装这张卡的应用（试用版、MCP 内嵌画布）：属性栏是唯一说得出失败的地方
    if (!s.mounted) return false
    const top = visibleFailureGroups(s.groups, s.dismissed)[0]
    const own = top?.panels.find((p) => p.panel.id === panelId)
    if (!top || !own) return false
    const r = top.lead.render
    // 同组只看错误码与原因：脚本或调用栈不同的那张，卡上的「复制详情」与 AI 修复都不是它的
    if (own.panel.script !== top.lead.panel.script || own.render.traceback !== r.traceback) return false
    if (r.workdirHint || (WORKDIR_CODES as readonly string[]).includes(r.code ?? '')) return false
    const { kind } = actionOf(top)
    return kind === 'ai' || kind === 'retry'
  })
  return covers && !cornerBusy
}

export function RenderFailureCard() {
  const { t } = useTranslation('workspace')
  const fmt = useFormatMessage()
  const groups = useRenderFailureCardStore((s) => s.groups)
  const dismissed = useRenderFailureCardStore((s) => s.dismissed)
  const dismiss = useRenderFailureCardStore((s) => s.dismiss)
  const visible = visibleFailureGroups(groups, dismissed)
  const top = visible[0] ?? null
  const overModal = useDialogLayerStore((s) => s.open > 0)
  const cornerBusy = useFeedbackCornerBusy()
  const cardRef = useRef<HTMLElement | null>(null)
  useEffect(() => {
    useRenderFailureCardStore.setState({ mounted: true })
    return () => useRenderFailureCardStore.setState({ mounted: false })
  }, [])
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const id = setTimeout(() => setCopied(false), 1500)
    return () => clearTimeout(id)
  }, [copied])

  // 退场那一小段 store 已经没有这一组了：留最后一张播完，不出现空壳
  const last = useRef<FailureGroup | null>(null)
  if (top) last.current = top
  const presence = usePresence(!!top && !overModal && !cornerBusy, DURATION.fast)
  const shown = top ?? last.current
  const cornerStyle = useCornerStyle(presence.mounted, cardRef)
  useCornerCardRect(presence.mounted, cardRef, JSON.stringify(cornerStyle))

  const announce = top ? `${titleText(t, top)}。${reasonText(fmt, top)}` : ''
  const action = shown ? actionOf(shown) : null
  const body = shown ? reasonText(fmt, shown) : ''
  const detail = shown ? [titleText(t, shown), body, shown.lead.render.traceback].filter(Boolean).join('\n') : ''
  const more = Math.max(0, visible.length - 1)

  return (
    <div
      data-render-failure-corner
      style={cornerStyle}
      className="pointer-events-none fixed bottom-4 right-4 z-drawer flex w-80 max-w-[calc(100vw-2rem)] flex-col items-end"
    >
      {/* 错误播报沿用 assertive：每一次新的失败（组 + 发生序号变了）播一遍，卡让位 / 重绘不重播 */}
      <div role="alert" aria-live="assertive" aria-atomic className="sr-only" data-render-failure-live>
        {announce}
      </div>
      {presence.mounted && shown && action && (
        <section
          ref={cardRef}
          key={shown.key}
          aria-label={titleText(t, shown)}
          data-render-failure-card=""
          data-failure-group={shown.key}
          data-failure-action={action.kind}
          data-failure-count={shown.count}
          data-state={presence.state}
          inert={presence.state === 'closed'}
          className="pointer-events-auto flex w-full gap-3 rounded-lg bg-surface p-3.5 shadow-pop data-[state=open]:animate-rise-in data-[state=closed]:animate-rise-out"
        >
          {/* 不画彩盘：语义色只留在图形上（与反馈卡同） */}
          <IconSlot aria-hidden className="text-sm text-danger">
            <CircleAlert size={ICON_SIZE.md} />
          </IconSlot>
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            {shown.count === 1 ? (
              <p className="flex min-w-0 items-baseline gap-1 text-sm font-medium text-ink" data-render-failure-title>
                <span className="shrink-0">{t('renderFailure.titleOne')}</span>
                <MiddleEllipsis text={failureName(shown.lead.panel)} className="min-w-0 flex-1" />
              </p>
            ) : (
              <p className="text-sm font-medium text-ink" data-render-failure-title>
                {t('renderFailure.titleMany', { count: shown.count })}
              </p>
            )}
            {/* 原因整句显示、能换行；异常长的（带路径的后端原句）卡内滚动，不截断 */}
            <p
              data-render-failure-body
              className="max-h-36 overflow-y-auto text-sm leading-5 text-ink-2 [overflow-wrap:anywhere]"
            >
              {body}
            </p>
            <div className="mt-2 flex items-center gap-1.5">
              <Button variant="primary" size="sm" data-render-failure-primary onClick={() => runAction(shown, action)}>
                {primaryLabel(action)}
              </Button>
              {/* 让 AI 修复的次按钮是「重试渲染」（选中图就能看到详情，卡不再长一颗）；其余类型次按钮是「查看详情」 */}
              {action.kind === 'ai' ? (
                <Button variant="ghost" size="sm" data-render-failure-secondary className="text-ink" onClick={() => retryAll(shown)}>
                  {translate('element.retryRender', { ns: 'inspector' })}
                </Button>
              ) : (
                action.kind !== 'details' && (
                  <Button variant="ghost" size="sm" data-render-failure-secondary className="text-ink" onClick={() => showDetails(shown)}>
                    {t('renderFailure.viewDetails')}
                  </Button>
                )
              )}
              <Button
                size="icon-xs"
                data-copy-details
                aria-label={t(copied ? 'status.copiedDetails' : 'status.copyDetails')}
                title={t(copied ? 'status.copiedDetails' : 'status.copyDetails')}
                className="shrink-0 text-ink-3 hover:text-ink"
                onClick={() => {
                  void navigator.clipboard?.writeText(detail).then(
                    () => setCopied(true),
                    () => {},
                  )
                }}
              >
                {copied ? <Check size={ICON_SIZE.sm} aria-hidden /> : <Copy size={ICON_SIZE.sm} aria-hidden />}
              </Button>
              {more > 0 && (
                <span data-render-failure-more className="ml-auto shrink-0 text-xs text-ink-2">
                  {t('renderFailure.more', { count: more })}
                </span>
              )}
            </div>
          </div>
          <CardClose onClick={() => dismiss(shown)} data-render-failure-close className="-ml-0.5" />
        </section>
      )}
    </div>
  )
}

function titleText(t: (key: string, values?: Record<string, unknown>) => string, g: FailureGroup): string {
  return g.count === 1
    ? `${t('renderFailure.titleOne')} ${failureName(g.lead.panel)}`
    : t('renderFailure.titleMany', { count: g.count })
}
