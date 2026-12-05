import { useState, type FocusEvent, type ReactNode } from 'react'
import { MIN_HIDDEN_ROWS, PREVIEW_ROWS, TRAIL_PAD, TRAIL_W, useHot, useIssueHover } from './problemTree'
import { ChevronDown, Info } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { listRowClass, rowMetaClass } from '@/components/ui/listRow'
import { TreeChevron, treeIndent } from '@/components/ui/TreeRow'
import { TruncateMiddle } from '@/components/ui/TruncateMiddle'
import { t as translate } from '@/i18n'
import type { IssueGroup } from '@/lib/problemList'
import type { Severity } from '@/lib/profile'
import { cn } from '@/lib/utils'
import type { ValidationIssue } from '@/lib/validation'
import {
  issueAriaLabel,
  issueDetailText,
  issueTitle,
  issueValues,
  severityLabel,
  sharedTarget,
  subjectName,
  technicalDetailLines,
} from '@/lib/validationText'
import { setPanelRasterKind } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { Button, IconButton } from '../ui/Button'
import { Popover } from '../ui/Popover'
import { FixButton, runBatchFix, useBatchable } from './IssueFixButton'
import { SourceButton, SourceCardBody } from '../journal/SourceButton'
import { dpiRulePath, dpiSourceMatches, dpiThresholdHasSource, fieldLabel, sourcesForCheck, valueText } from '@/lib/journalPick'
import { confirmEntries, v2StrengthNote, type V2ConfirmRow } from '@/lib/journalV2'
import { useJournalV2Store } from '@/store/journalV2Store'
import { journalCatalogUi } from '@/lib/journalUi'

/** 组头的 6px 等级记号：要改 / 留意 = 带色实心圆，建议 / 无法核验 = 灰色空心方块——形状也说出等级（与导出检查的计数芯片同一语言） */
const isHollow = (s: Severity) => s === 'suggestion' || s === 'not_verifiable'
const markClass = (s: Severity) =>
  isHollow(s)
    ? 'box-border size-1.5 rounded-xs border-[1.5px] border-ink-3'
    : cn('size-1.5 rounded-full', s === 'error' ? 'bg-danger' : 'bg-warn')

/** 组头的尾随格只放一个数字 / 「修复 N」，比对象行的窄，名字多得 48px */
const GROUP_TRAIL_W = 'w-16'
const GROUP_TRAIL_PAD = 'pr-[4.75rem]'

/** 本组文案在 errors:problems.* 下 */
const pr = (key: string, values?: Record<string, unknown>) =>
  translate(`problems.${key}`, { ns: 'errors', ...(values ?? {}) })

/*
 * 问题树的**行**（2026-10-07 设计审计 §9.4：卡片 → 披露树）。四种行一种语法：
 *
 *   [缩进][chevron][记号] 名字 ………………… [尾随格 112px]
 *
 * 行都建在 `listRowClass` 上（圆角 8、选中 = selected 底 + 600）：图 32 · 子图 / 类别 28 · 规则 28 · 对象 28。
 * **尾随格**宽高永不变：静止时是这一行的值（对象行「6.5 → 8 pt」，其余是项数），指到 / 聚焦 / 是「当前」时
 * **同一格**换成「修复」（对象行再加一颗 ⓘ 技术详情）——不挤名字、不改行高、不跳列。
 * 修复钮一直在 DOM 里、一直在 Tab 顺序里，静止时只是不画（opacity），键盘一样找得到。
 */

/**
 * 尾随格：`rest` 是静止时的值，`action` 是热的时候同一格里的动作。两层叠在一起，只换透明度——
 * 动作层在上（DOM 后写），指针落上去之前它已经因为 hover 变成可见的了。
 */
export function TrailCell({
  hot,
  bind,
  rest,
  action,
  height = 'h-7',
  width = TRAIL_W,
}: {
  hot: boolean
  bind: ReturnType<typeof useHot>['bind']
  rest: ReactNode
  action?: ReactNode
  height?: 'h-7' | 'h-8'
  width?: string
}) {
  return (
    <span
      {...bind}
      data-problem-trail
      className={cn('absolute right-2 top-0 flex items-center justify-end', width, height)}
    >
      <span
        data-problem-trail-rest
        className={cn(
          'flex min-w-0 items-center justify-end gap-1 transition-opacity duration-fast',
          hot && action ? 'opacity-0' : 'opacity-100',
        )}
      >
        {rest}
      </span>
      {action && (
        <span
          data-problem-trail-action
          className={cn(
            'absolute inset-0 flex items-center justify-end gap-0.5 transition-opacity duration-fast',
            hot ? 'opacity-100' : 'opacity-0',
          )}
        >
          {action}
        </span>
      )}
    </span>
  )
}

/** 「修复 N」：一个动词，三种形态（修复 / 修复… / 修复 N）里的批量那一种 */
export function FixCountButton({ issues }: { issues: ValidationIssue[] }) {
  const fixing = useUiStore((s) => s.fixing)
  return (
    <Button
      size="sm"
      variant="ghost"
      data-problem-fix-count={issues.length}
      className="tabular-nums"
      disabled={fixing}
      title={pr('cardFixTip', { count: issues.length })}
      onClick={() => void runBatchFix(issues, { includeSuggestions: true })}
    >
      {pr('fixCount', { count: issues.length })}
    </Button>
  )
}

/**
 * 一条规则一组。组头把「这是什么问题」说一遍并钉在滚动区顶上（底色读 `--drawer-bg`）；
 * 组内每行只说「谁、现在多少 → 要多少」。
 *
 * 行数达到 {@link PREVIEW_ROWS} + {@link MIN_HIDDEN_ROWS} 时只展开前几行，其余收进「显示其余 N 项」；
 * 「当前」那条落在被折起的部分时整组自动展开——逐项处理的「下一项」不能把用户带到一条看不见的行上。
 */
export function GroupNode({
  group,
  depth,
  open,
  expanded,
  onToggle,
  onExpand,
  currentId,
  activeCanvasId,
  onLocate,
}: {
  group: IssueGroup
  depth: number
  open: boolean
  expanded: boolean
  onToggle: () => void
  onExpand: () => void
  currentId: string | null
  activeCanvasId: string
  onLocate: (issue: ValidationIssue) => void
}) {
  const title = issueTitle(group.issues[0])
  // 同组要求一致：组头说一次，对象行只剩当前值
  const sharedHead = sharedTarget(group.issues)
  // 「位图可能是线条图」组：副标题写「线条图需 ≥ 600 dpi」（不是「→ ≥ 600 dpi」：这条只是提示，要求只对线条图成立）
  const kindHint = group.ruleCode === 'raster-dpi-kind-hint'
  const target = sharedHead != null && kindHint ? pr('rasterKindNeeds', { target: sharedHead }) : sharedHead
  // 组的「修复 N」是用户点名这一组：建议档的组也照修（顶上的「全部修复」才不带建议档）
  const fixable = useBatchable(group.issues, activeCanvasId, { includeSuggestions: true })
  const { hot, bind } = useHot()
  const currentAt = currentId ? group.issues.findIndex((i) => i.issueId === currentId) : -1
  const folded =
    !expanded && currentAt < PREVIEW_ROWS && group.issues.length >= PREVIEW_ROWS + MIN_HIDDEN_ROWS
  const visible = folded ? group.issues.slice(0, PREVIEW_ROWS) : group.issues
  return (
    <li data-issue-group={group.ruleCode}>
      {/* 吸顶组头的底色必须与抽屉同色：停靠时抽屉坐在灰色桌面（bg）上，覆盖式才是白底（surface）。
          读 `LeftPanel` 按模式设的 `--drawer-bg`，抽屉外（测试 / 别处借用）退回 surface */}
      <div
        data-issue-group-head
        className="sticky top-0 z-sticky relative bg-[var(--drawer-bg,var(--color-surface))]"
      >
        <button
          type="button"
          {...bind}
          data-issue-group-toggle
          onClick={onToggle}
          aria-expanded={open}
          aria-label={pr('groupAria', {
            title,
            severity: severityLabel(group.severity),
            count: group.objects,
          })}
          style={treeIndent(depth)}
          className={cn(
            listRowClass({ size: 'sm' }),
            GROUP_TRAIL_PAD,
            'h-auto min-h-7 w-[calc(100%-0.5rem)] items-start py-1 text-left',
          )}
        >
          <span className="flex h-5 shrink-0 items-center">
            <TreeChevron expanded={open} />
          </span>
          {/* 等级记号：要改 / 留意 = 实心圆（danger / warn），建议 / 无法核验 = 空心方块（灰）；等级字在 title、可达名与下面的 sr-only 里 */}
          <span aria-hidden title={severityLabel(group.severity)} className="flex h-5 w-4 shrink-0 items-center justify-center">
            <span data-issue-group-mark={isHollow(group.severity) ? 'hollow' : 'solid'} className={markClass(group.severity)} />
          </span>
          {/* 标题优先：放得下一行就一行，放不下折成两行，绝不截断；「→ 要求」跟在标题后面，一行里放不下就整段换到下一行 */}
          <span className="min-w-0 flex-1 break-words text-left leading-5">
            <span className="font-medium">{title}</span>
            {target && (
              <>
                {' '}
                <span data-issue-group-target className="inline-block max-w-full whitespace-nowrap align-bottom font-normal tabular-nums text-ink-2">
                  {!kindHint && (
                    <span aria-hidden className="text-ink-faint">
                      {'→ '}
                    </span>
                  )}
                  {target}
                </span>
              </>
            )}
          </span>
        </button>
        <TrailCell
          hot={hot}
          bind={bind}
          width={GROUP_TRAIL_W}
          rest={
            /* 受影响对象数只写数字（「N 个对象」留给读屏）+ 等级字（等级不只靠颜色与形状，problemPanel.test 钉着） */
            <span className={rowMetaClass()}>
              <span aria-hidden>{group.objects}</span>
              <span className="sr-only">{`${pr('groupObjects', { count: group.objects })} · ${severityLabel(group.severity)}`}</span>
            </span>
          }
          action={fixable.length > 0 ? <FixCountButton issues={fixable} /> : undefined}
        />
      </div>
      {open && (
        <ul>
          {visible.map((issue) => (
            <IssueRow
              key={issue.issueId}
              issue={issue}
              depth={depth + 1}
              current={issue.issueId === currentId}
              targetShared={target != null}
              onLocate={() => onLocate(issue)}
              activeCanvasId={activeCanvasId}
            />
          ))}
          {folded && (
            <li>
              <button
                type="button"
                data-issue-show-rest
                onClick={onExpand}
                style={treeIndent(depth + 1)}
                className={cn(listRowClass({ size: 'sm', muted: true }), 'w-[calc(100%-0.5rem)] text-left')}
              >
                <span className="flex w-4 shrink-0 justify-center text-ink-3" aria-hidden>
                  <ChevronDown size={ICON_SIZE.xs} />
                </span>
                {pr('showRest', { count: group.issues.length - PREVIEW_ROWS })}
              </button>
            </li>
          )}
        </ul>
      )}
    </li>
  )
}

/**
 * 一个真实对象的一行：名字在左，尾随格静止时是「当前 → 要求」，热的时候换成「修复」+ ⓘ（技术详情）。
 * 整行点击 = 定位；修复与 ⓘ 是它的兄弟节点（按钮套按钮读不出来）。
 * 指着这一行时画布上那个对象描一道悬停轮廓（`uiStore.issueHover`）。
 */
export function IssueRow({
  issue,
  depth,
  current,
  targetShared = false,
  onLocate,
  activeCanvasId,
}: {
  issue: ValidationIssue
  depth: number
  current: boolean
  /** 同组要求一致、已在组头说过：这一行只写当前值 */
  targetShared?: boolean
  onLocate: () => void
  activeCanvasId: string
}) {
  const values = issueValues(issue)
  const binding = useDocumentStore((s) =>
    issue.objectRef.canvasId === s.activeCanvasId ? s.doc.profile : s.canvases.find((c) => c.id === issue.objectRef.canvasId)?.profile,
  )
  const dpiSourceUnknown = issue.ruleCode === 'raster-dpi' && !!binding?.journalRef &&
    !dpiThresholdHasSource(binding.journalSources, issue.message.values?.min, dpiRulePath(issue.technicalDetails))
  const attribution = dpiSourceUnknown ? pr('dpiJournalSourceUnverified') : ''
  const canvasName = useDocumentStore(
    (s) => s.canvases.find((c) => c.id === issue.objectRef.canvasId)?.name ?? null,
  )
  const elsewhere = issue.objectRef.canvasId !== activeCanvasId && canvasName
  const [techOpen, setTechOpen] = useState(false)
  const { hot, bind } = useHot()
  const objectId = issue.objectRef.objectId
  const hover = useIssueHover()
  const point = (on: boolean) => {
    if (!objectId) return
    hover(on ? { objectId, gid: issue.objectRef.gid ?? null } : null)
  }
  const rowBind = {
    ...bind,
    onPointerEnter: () => {
      bind.onPointerEnter()
      point(true)
    },
    onPointerLeave: () => {
      bind.onPointerLeave()
      point(false)
    },
    onFocus: () => {
      bind.onFocus()
      point(true)
    },
    onBlur: (e: FocusEvent) => {
      bind.onBlur(e)
      point(false)
    },
  }
  const expected = targetShared ? null : values.expected
  const valueText = values.current
    ? expected
      ? pr('valueArrow', { current: values.current, expected })
      : values.current
    : null
  return (
    <li className="relative">
      <button
        type="button"
        {...rowBind}
        data-issue-row
        // 稳定的机器标识（规则码 + 画布对象 id），新手教程按它找那一行；aria-label 是本地化文案，不能当选择器
        data-issue-rule={issue.ruleCode}
        data-issue-object={objectId ?? undefined}
        aria-current={current ? 'true' : undefined}
        onClick={onLocate}
        aria-label={`${issueAriaLabel(issue)}${attribution ? `；${attribution}` : ''}`}
        title={`${issueDetailText(issue)}${attribution ? `；${attribution}` : ''}`}
        style={treeIndent(depth)}
        className={cn(listRowClass({ size: 'sm', selected: current }), TRAIL_PAD, 'w-[calc(100%-0.5rem)] text-left')}
      >
        <TreeChevron />
        <TruncateMiddle text={subjectName(issue)} className="min-w-0 shrink" />
        {dpiSourceUnknown && <span data-journal-dpi-source-unverified className="min-w-0 flex-1 truncate text-xs text-ink-2">{attribution}</span>}
        {/* 没有「当前 → 要求」的规则（出界、缺字体……）：说明跟在名字后面，一行截断，全文在 title 与 ⓘ 里 */}
        {/* 悬停露出修复按钮时把这句藏起来（同 TrailCell 藏 rest）：不然截断的半句会和按钮文字贴成一句 */}
        {!valueText && (
          <span
            data-issue-inline-detail
            className={cn(
              rowMetaClass(current),
              'min-w-0 flex-1 truncate transition-opacity duration-fast',
              hot && issue.fixKind !== 'none' ? 'opacity-0' : 'opacity-100',
            )}
          >
            {issueDetailText(issue)}
          </span>
        )}
        {elsewhere && (
          <span className={cn(rowMetaClass(current), 'min-w-0 shrink-[2] truncate')}>{pr('onCanvas', { name: canvasName })}</span>
        )}
      </button>
      <TrailCell
        hot={hot || current || techOpen}
        bind={rowBind}
        rest={
          valueText ? (
            <span
              data-issue-values
              className={cn(rowMetaClass(current), 'min-w-0 truncate')}
              title={values.expectedAll ? `${values.current} → ${values.expectedAll}` : valueText}
            >
              {values.current}
              {expected && (
                <>
                  <span aria-hidden className="text-ink-faint">
                    {' → '}
                  </span>
                  {/* 行内只留要求本身（「≥ 8 pt」）；「显示已四舍五入」这类补一句的整句在 title / ⓘ 里 */}
                  <span className={current ? 'text-ink' : 'text-ink-2'}>{values.expectedHead ?? expected}</span>
                </>
              )}
            </span>
          ) : null
        }
        action={
          <>
            <IssueJournalSource issue={issue} />
            <RasterKindConfirm issue={issue} activeCanvasId={activeCanvasId} />
            <FixButton issue={issue} variant="ghost" />
            <TechPopover issue={issue} open={techOpen} onOpenChange={setTechOpen} />
          </>
        }
      />
    </li>
  )
}

/**
 * 「位图可能是线条图」那一行的就地确认（ADR 0227）：两颗小按钮直接把面板的图的种类设成线条图 / 照片
 * （用户确认，一次一步撤销，与属性页「诊断」里的下拉同一个动作 `setPanelRasterKind`）。
 * 提示是自动识别的结论，确认后它自己重算：线条图 → 变成位图分辨率偏低的警告；照片 → 提示消失。
 * 只在这条问题所在的就是当前活动画布时出现（动作作用于活动画布的面板）。
 */
function RasterKindConfirm({ issue, activeCanvasId }: { issue: ValidationIssue; activeCanvasId: string }) {
  const id = issue.objectRef.objectId
  if (issue.ruleCode !== 'raster-dpi-kind-hint' || !id || issue.objectRef.canvasId !== activeCanvasId) return null
  return (
    <>
      <Button size="sm" variant="ghost" data-raster-kind-confirm="line_art" className="shrink-0 px-1.5" onClick={() => setPanelRasterKind(id, 'line_art')}>
        {pr('rasterKindIsLineArt')}
      </Button>
      <Button size="sm" variant="ghost" data-raster-kind-confirm="photo" className="shrink-0 px-1.5" onClick={() => setPanelRasterKind(id, 'photo')}>
        {pr('rasterKindIsPhoto')}
      </Button>
    </>
  )
}

/**
 * 这一条检查若来自所选期刊的某条规则（页宽 / 字号 / 分辨率……），尾随格里多一枚「出处」图标，点开就是出处卡。
 * 项目没按期刊选过、或这个检查在该期刊里没有出处时什么都不画。
 */
export function IssueJournalSource({ issue }: { issue: ValidationIssue }) {
  // 出处按**这条问题所在画布**的绑定读：问题面板可能列着几张画布的问题；活动画布读实时文档（`canvases[]` 那份要等切画布才回写）
  const owner = issue.objectRef.canvasId
  const binding = useDocumentStore((s) =>
    owner === s.activeCanvasId ? s.doc.profile : s.canvases.find((c) => c.id === owner)?.profile,
  )
  const ref = binding?.journalRef
  const sources = binding?.journalSources
  const matching = sourcesForCheck(issue.ruleCode, sources)
  const entries = issue.ruleCode === 'raster-dpi'
    ? matching.filter(([path, source]) => path === dpiRulePath(issue.technicalDetails) && dpiSourceMatches(source, issue.message.values?.min))
    : matching
  if (!journalCatalogUi() || !ref || !entries.length) return null
  return <SourceButton compact journal={ref.label} journalId={ref.id} entries={entries} name={issueTitle(issue)} />
}

/**
 * 技术详情（gid、属性、检查项码）：普通用户一辈子不用打开它，排障的人一定找得到——尾随格里的 ⓘ，
 * 一个 popover（2026-10-07 设计审计 §9.4：此前在行下展开，逐行扫视时每行涨约 20px）。
 */
function TechPopover({
  issue,
  open,
  onOpenChange,
}: {
  issue: ValidationIssue
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Popover
      open={open}
      onOpenChange={onOpenChange}
      width={260}
      ariaLabel={pr('techTitle')}
      trigger={
        <IconButton iconSize="xs" label={pr('techTitle')} data-issue-tech-toggle className="text-ink-3 hover:text-ink-2">
          <Info size={ICON_SIZE.sm} />
        </IconButton>
      }
    >
      <p className="type-caption mb-1 px-1">{issueDetailText(issue)}</p>
      <ul data-issue-tech aria-label={pr('techTitle')} className="flex flex-col gap-0.5 px-1 pb-0.5">
        {technicalDetailLines(issue).map((line) => (
          <li key={line} className="break-all font-mono text-xs leading-4 text-ink-3">
            {line}
          </li>
        ))}
      </ul>
    </Popover>
  )
}

/**
 * 「需要你确认」：该刊 v2 事实里带文字条件（或程序判不出）的数值要求，树的末尾一个折叠组。
 * 不计入问题数、不标红 / 黄、没有等级记号、没有底色；每行 = 要求 + 灰字原文条件（逐字），点开是出处卡。
 * 只读本次会话取到的 v2 结果（`journalV2Store`）：取不到（离线 / 被拒 / 开关关）= 不出现，不报错。
 */
export function ConfirmEntry() {
  const ref = useDocumentStore((s) => s.doc.profile?.journalRef)
  const patch = useJournalV2Store((s) => (ref ? s.byJournal[ref.id] : null))
  if (!journalCatalogUi() || !ref || !patch || patch.confirm.length === 0) return null
  return <ConfirmGroup rows={patch.confirm} depth={0} journalId={ref.id} journal={ref.label} />
}

export function ConfirmGroup({
  rows,
  depth,
  journalId,
  journal,
}: {
  rows: V2ConfirmRow[]
  depth: number
  journalId: string
  journal: string
}) {
  const [open, setOpen] = useState(false)
  return (
    <li data-confirm-group>
      <button
        type="button"
        data-confirm-group-toggle
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        style={treeIndent(depth)}
        className={cn(listRowClass({ size: 'sm', muted: true }), 'w-[calc(100%-0.5rem)] text-left')}
      >
        <TreeChevron expanded={open} />
        <span className="min-w-0 flex-1 truncate">{translate('journal.confirm.title', { ns: 'dialogs', count: rows.length })}</span>
      </button>
      {open && (
        <ul aria-label={translate('journal.confirm.aria', { ns: 'dialogs' })}>
          {rows.map((row) => {
            const entry = confirmEntries(row)
            const requirement = `${fieldLabel(entry[0])} ${valueText(entry[0], entry[1])}`
            const condition = translate('journal.confirm.condition', { ns: 'dialogs', text: row.condition })
            // 只举例 / 约数的，语气写在行里（举例 / 约），免得被当成硬要求
            const note = v2StrengthNote(row.strength)
            return (
              <li key={row.id}>
                <Popover
                  width={360}
                  flush
                  align="start"
                  ariaLabel={translate('journal.card.aria', { ns: 'dialogs' })}
                  trigger={
                    <button
                      type="button"
                      data-confirm-row
                      style={treeIndent(depth + 1)}
                      className={cn(listRowClass({ size: 'sm' }), 'w-[calc(100%-0.5rem)] text-left')}
                    >
                      <TreeChevron />
                      <span className="min-w-0 flex-1 truncate" title={row.condition ? `${requirement} · ${condition}` : requirement}>
                        {requirement}
                        {note && <span className="text-ink-3">{` · ${note}`}</span>}
                        {row.condition && <span className="text-ink-3">{` · ${condition}`}</span>}
                      </span>
                    </button>
                  }
                >
                  <SourceCardBody journal={journal} journalId={journalId} entries={[entry]} />
                </Popover>
              </li>
            )
          })}
        </ul>
      )}
    </li>
  )
}
