import { useContext, useState, type ComponentType, type CSSProperties, type FocusEvent } from 'react'
import { ChevronDown, Image, LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { listRowClass, rowMetaClass } from '@/components/ui/listRow'
import { engineLabel } from '@/components/inspector/roles/registry'
import { t as translate } from '@/i18n'
import { figureOfPanel, figureThumbSrc } from '@/lib/exportFigures'
import { useRetryingSrc } from '@/lib/imgRetry'
import { drillKey, type IssueItem, type PassedFigure, type ProblemDrill } from '@/lib/problemList'
import type { SubplotPart } from '@/lib/subplotParts'
import { cn } from '@/lib/utils'
import { Badge } from '@/components/ui/Badge'
import { ruleDomain, type ValidationIssue } from '@/lib/validation'
import { issueAriaLabel, issueDetailText, issueTitle, issueValues, sharedTarget, subjectName } from '@/lib/validationText'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import type { PanelObject } from '@/types/document'
import { FixButton, useBatchable } from './IssueFixButton'
import { MIN_HIDDEN_ROWS, PREVIEW_ROWS, ProblemTreeContext, useHot, useIssueHover } from './problemTree'
import { FixCountButton, IssueJournalSource, IssueRow, RasterKindConfirm, TechPopover } from './ProblemTreeRows'
import { ROW_DIVIDER } from './ProblemGroups'

/** 本组文案在 errors:problems.* 下 */
const pr = (key: string, values?: Record<string, unknown>) =>
  translate(`problems.${key}`, { ns: 'errors', ...(values ?? {}) })

/*
 * 问题面板的**条目行**（检查面板第 1 期，附录 C §2 / §3 / §4）：一行 = 一条规则在一张图（或一个子图）上的问题组。
 * 左侧是所在图的缩略图（28），右侧两行字：行标题（13 / 18）与「图名 子图 · 当前值 → 要求」（11 / 15）。
 * 悬停 / 聚焦 / 是当前项时右侧出「修复」（静止时不画但留在 Tab 顺序里，只换透明度）。
 * 组内有多个对象时点按 = 就地展开对象层（`IssueRow`，原有的行语法不变）；只有一个对象时点按 = 定位。
 *
 * 机器标识（新手教程与 e2e 认它们）：`li[data-problem-card="item"]`、`data-problem-card-key` = `drillKey()`、
 * `-rules` / `-objects` / `-count`；只有一个对象的条目，行按钮本身就是 `[data-issue-row]`。
 */

/* --------------------------------- 名字 ----------------------------------- */

/** 一张图叫什么：面板名 / 文件名主干（`subject.objectName`）；页面级问题是「整张画布」 */
export const figureName = (f: { objectId: string | null; issues: readonly ValidationIssue[] }, canvasName?: string | null): string =>
  f.objectId
    ? (f.issues[0].subject.objectName ?? pr('subjectPanel'))
    : canvasName
      ? pr('subjectPageOf', { name: canvasName })
      : pr('subjectPage')

/** 子图叫什么：图里写着「(a)」就用它，否则引擎的「子图 N」；整图那份是「整张图」 */
export const partName = (part: SubplotPart | null): string =>
  part ? (part.tag ? pr('partTag', { tag: part.tag }) : engineLabel(part.label)) : pr('partWhole')

/* -------------------------------- 缩略图 ---------------------------------- */

function usePanelObject(objectId: string | null): PanelObject | null {
  return useDocumentStore((s) => {
    if (!objectId) return null
    const hit =
      s.doc.objects.find((o) => o.id === objectId) ??
      s.canvases.flatMap((c) => c.objects).find((o) => o.id === objectId)
    return hit?.type === 'panel' ? hit : null
  })
}

/**
 * 认出是哪张图 / 哪个子图就够：画的是素材的分档缩略图（与导出对话框同一个地址，
 * `figureThumbSrc`），子图按 `SubplotPart.bbox` 裁成方块——不为缩略图新跑渲染。
 * 取不到图就退回图标，不摆一个裂图。尺寸两档：图行 24、子图行 20，圆角 4（缩略图半径族 4 / 6）。
 */
export function ProblemThumb({
  objectId,
  part,
  size = 'md',
  fallback: Fallback = Image,
}: {
  objectId: string | null
  part?: SubplotPart | null
  size?: 'lg' | 'md' | 'sm'
  fallback?: ComponentType<{ size?: number }>
}) {
  const panel = usePanelObject(objectId)
  // 订阅换代：写回原图 / 重新运行之后缩略图跟着换
  useAssetStore((s) => (panel ? s.byId[panel.fileId]?.mtime : undefined))
  useRuntimeAssetStore((s) => (panel ? s.previewNonce[panel.fileId] : undefined))
  const [failed, setFailed] = useState<string | null>(null)
  const figure = panel ? figureOfPanel(panel) : null
  const src = figure ? figureThumbSrc(figure, 160) : null
  // PDF / 浏览器画不了的位图走 `/api/render`：一次 503 可能只是背压，先按共享的退避表
  // 重取（`lib/imgRetry`），真取不到了才退回图标
  const retry = useRetryingSrc(src ?? '', () => setFailed(src))
  const frame = cn(
    'relative flex shrink-0 items-center justify-center overflow-hidden',
    size === 'lg' ? 'size-7 rounded-sm shadow-thumb' : cn('rounded-xs', size === 'md' ? 'size-6' : 'size-5'),
  )
  if (!src || failed === src) {
    return (
      <span aria-hidden className={cn(frame, 'bg-surface-hover text-ink-2')}>
        <Fallback size={ICON_SIZE.sm} />
      </span>
    )
  }
  const crop = part && figure?.sizeMm ? cropStyle(part.bbox, figure.sizeMm) : null
  return (
    // 缩略图里是图本身（纸），底色用纸白；外框一圈 border 把它从行底上切开
    <span aria-hidden data-problem-thumb className={cn(frame, 'bg-paper', size !== 'lg' && 'inset-ring inset-ring-border')}>
      <img
        src={retry.src}
        alt=""
        draggable={false}
        loading="lazy"
        onError={retry.onError}
        className={crop ? 'absolute max-w-none' : 'h-full w-full object-contain'}
        style={crop ?? undefined}
      />
    </span>
  )
}

/**
 * 把图里的一块（figure 分数、y 向下）放进正方形格子：按毫米算，免得非方形的图
 * 被拉扁；四周留 4% 的边，让子图的标签与刻度也在格子里。
 */
function cropStyle(
  [x, y, w, h]: [number, number, number, number],
  [W, H]: [number, number],
): CSSProperties | null {
  if (!(W > 0 && H > 0 && w > 0 && h > 0)) return null
  const pad = 0.04
  const x0 = Math.max(0, x - pad) * W
  const y0 = Math.max(0, y - pad) * H
  const x1 = Math.min(1, x + w + pad) * W
  const y1 = Math.min(1, y + h + pad) * H
  const side = Math.max(x1 - x0, y1 - y0)
  const cx = (x0 + x1) / 2
  const cy = (y0 + y1) / 2
  const pct = (v: number) => `${(v / side) * 100}%`
  return { width: pct(W), height: pct(H), left: pct(side / 2 - cx), top: pct(side / 2 - cy) }
}



/**
 * 「已通过」展开后的清单：检查过、各档都没有问题的图，只读、无动作（附录 C §8）。
 * 缩略图起点 44（与展开后的子问题行同一条基准线），一行 36；多画布时行尾写这张图所在的画布名。
 */
export function PassedRows({ figures, canvasNames }: { figures: readonly PassedFigure[]; canvasNames: ReadonlyMap<string, string> | null }) {
  return (
    <>
      {figures.map((f) => (
        <li
          key={f.objectId}
          data-problem-passed-item={f.objectId}
          className={cn('relative flex h-9 items-center gap-2.5 pl-9 pr-3 text-base text-ink', ROW_DIVIDER, 'before:left-[4.625rem]')}
        >
          <ProblemThumb objectId={f.objectId} size="lg" />
          <span className="min-w-0 flex-1 text-ink-2">
            <MiddleEllipsis text={f.name} />
          </span>
          {canvasNames && (
            <span className="max-w-[40%] shrink-0 truncate text-xs text-ink-3">{canvasNames.get(f.canvasId)}</span>
          )}
        </li>
      ))}
    </>
  )
}

/* -------------------------------- 条目行 ----------------------------------- */

/** 条目行文字起点的两档：需要处理里缩略图在卡片内 12（总 20），建议展开后缩进一级（总 44） */
const PAD = { needs: 'pl-3', suggest: 'pl-9' } as const
const DIVIDER_FROM = { needs: 'before:left-[3.125rem]', suggest: 'before:left-[4.625rem]' } as const

export function IssueItemRow({ item, level }: { item: IssueItem; level: 'needs' | 'suggest' }) {
  const tree = useContext(ProblemTreeContext)
  if (!tree) throw new Error('ProblemTreeContext missing')
  const drill: ProblemDrill = { kind: 'item', key: item.key }
  const single = item.issues.length === 1
  const issue = item.issues[0]
  const open = !single && tree.isOpen(drill, false)
  const currentAt = tree.currentId ? item.issues.findIndex((i) => i.issueId === tree.currentId) : -1
  const selected = single && currentAt === 0
  const fixable = useBatchable(item.issues, tree.activeCanvasId, { includeSuggestions: true })
  const { hot, bind } = useHot()
  // 单条问题的「技术详情」弹层：本行自己的开合；开着时行尾的操作保持可见
  const [techOpen, setTechOpen] = useState(false)
  const hover = useIssueHover()
  const canvasName = useDocumentStore((s) =>
    s.canvases.length > 1 && !item.objectId
      ? item.canvasId === s.activeCanvasId
        ? s.doc.name
        : (s.canvases.find((c) => c.id === item.canvasId)?.name ?? null)
      : null,
  )
  const point = (on: boolean) => {
    if (item.objectId) hover(on ? { objectId: item.objectId, gid: single ? (issue.objectRef.gid ?? null) : null } : null)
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

  // 第二行：「图名 子图 · 当前值 → 要求」；超出宽度末尾省略，完整内容进可达名与 title
  const values = issueValues(issue)
  const shared = sharedTarget(item.issues)
  const kindHint = item.ruleCode === 'raster-dpi-kind-hint'
  const subject = [
    figureName(item, canvasName),
    item.part ? partName(item.part) : null,
    single && issue.subject.kind === 'element' && !item.part ? subjectName(issue) : null,
  ]
    .filter(Boolean)
    .join(' ')
  let detail: string | null
  if (single) {
    detail = values.current
      ? values.expected
        ? kindHint
          ? `${values.current} · ${pr('rasterKindNeeds', { target: values.expected })}`
          : pr('valueArrow', { current: values.current, expected: values.expectedHead ?? values.expected })
        : values.current
      : issueDetailText(issue)
  } else {
    detail = [pr('itemObjects', { count: item.issues.length }), shared ? (kindHint ? pr('rasterKindNeeds', { target: shared }) : shared) : null]
      .filter(Boolean)
      .join(' · ')
  }
  const meta = [subject, detail].filter(Boolean).join(' · ')
  const domain = level === 'suggest' ? ruleDomain(item.ruleCode) : null
  const domainText = domain ? pr(domain === 'science' ? 'domainScience' : 'domainSpec') : null
  // 读屏也要听到行尾的类型标注（aria-label 会盖住按钮里的可见文字）
  const withDomain = (label: string) => (domainText ? `${label} · ${domainText}` : label)
  const title = issueTitle(issue)
  const acts = single || fixable.length > 0
  const showActs = hot || selected || techOpen

  const rowClass = cn(
    listRowClass({ size: 'md', selected }),
    'mx-0 h-12 min-h-12 w-full gap-2.5 rounded-none py-0 pr-2 text-left',
    PAD[level],
  )
  // 按钮出现时，文字在按钮左侧渐隐（按钮压在渐隐的文字上），行首的标题与图名始终读得到
  const wide = single ? issue.fixKind !== 'none' : fixable.length > 0
  const [from, to] = wide ? [6.5, 4.5] : [3.5, 2]
  const fade =
    acts && showActs
      ? { maskImage: `linear-gradient(to right, var(--color-ink) calc(100% - ${from}rem), transparent calc(100% - ${to}rem))` }
      : undefined
  const body = (
    <>
      <ProblemThumb objectId={item.objectId} part={item.part} size="lg" fallback={item.objectId ? Image : LayoutGrid} />
      {/* 带类型徽章的行：悬停按钮下移到第二行右侧（维护者 Desk 定），渐隐只作用于第二行，标题与徽章始终完整；
          文字块贴上沿（pt-1）给第二行右侧的按钮让出高度 */}
      <span className={cn('flex min-w-0 flex-1 flex-col', domainText ? 'justify-start pt-1' : 'justify-center')} style={domainText ? undefined : fade}>
        <span className="flex min-w-0 items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-base leading-[18px]">{title}</span>
          {/* 建议档：第一行右端一枚中性圆角矩形徽章（各行右对齐），标明是「科学表达」还是「图片规范」；不收缩，标题先被省略 */}
          {domainText && (
            <Badge data-problem-domain={domain} tone="neutral" className="rounded-md">
              {domainText}
            </Badge>
          )}
        </span>
        <span data-problem-item-meta className={cn(rowMetaClass(selected), 'truncate leading-[15px]')} style={domainText ? fade : undefined}>
          {meta}
        </span>
      </span>
    </>
  )
  return (
    <li
      data-problem-card="item"
      data-problem-card-key={drillKey(drill)}
      data-problem-card-count={item.issues.length}
      data-issue-group={item.ruleCode}
      data-problem-card-rules={item.ruleCode}
      data-problem-card-objects={item.objectId ?? ''}
      className={cn('relative', ROW_DIVIDER, DIVIDER_FROM[level])}
    >
      {single ? (
        <TechPopover
          issue={issue}
          open={techOpen}
          onOpenChange={setTechOpen}
          trigger={
            <button
              type="button"
              {...rowBind}
              data-issue-row
              // 稳定的机器标识（规则码 + 画布对象 id），新手教程按它找那一行；aria-label 是本地化文案，不能当选择器
              data-issue-rule={issue.ruleCode}
              data-issue-object={item.objectId ?? undefined}
              aria-current={selected ? 'true' : undefined}
              aria-label={withDomain(issueAriaLabel(issue))}
              title={issueDetailText(issue)}
              onClick={() => tree.onLocate(issue)}
              className={rowClass}
            >
              {body}
            </button>
          }
        />
      ) : (
        <button
          type="button"
          {...rowBind}
          onClick={() => tree.toggle(drill, false)}
          aria-expanded={open}
          aria-label={withDomain(pr('itemAria', { title, subject, count: item.issues.length }))}
          title={meta}
          className={rowClass}
        >
          {body}
        </button>
      )}
      {acts && (
        <span
          {...rowBind}
          data-problem-trail
          className={cn(
            'absolute right-2 flex items-center justify-end gap-0.5 transition-opacity duration-fast',
            domainText ? 'bottom-0 h-6 [&_button]:h-6' : 'top-0 h-12',
            showActs ? 'opacity-100' : 'opacity-0',
          )}
        >
          {single ? (
            <>
              <IssueJournalSource issue={issue} />
              <RasterKindConfirm issue={issue} activeCanvasId={tree.activeCanvasId} />
              <FixButton issue={issue} variant="secondary" />
            </>
          ) : (
            <FixCountButton issues={fixable} variant="secondary" />
          )}
        </span>
      )}
      {open && <ItemObjects item={item} level={level} />}
    </li>
  )
}

/** 展开后的对象层：沿用原有的 `IssueRow`，缩进一级；超过 {@link PREVIEW_ROWS} 行收成「显示其余 N 项」 */
function ItemObjects({ item, level }: { item: IssueItem; level: 'needs' | 'suggest' }) {
  const tree = useContext(ProblemTreeContext)!
  const currentAt = tree.currentId ? item.issues.findIndex((i) => i.issueId === tree.currentId) : -1
  const expanded = tree.expandedRest.has(item.key)
  const folded = !expanded && currentAt < PREVIEW_ROWS && item.issues.length >= PREVIEW_ROWS + MIN_HIDDEN_ROWS
  const visible = folded ? item.issues.slice(0, PREVIEW_ROWS) : item.issues
  const shared = sharedTarget(item.issues) != null
  // 版式基准线（附录 C §3）：子问题行文字起点比父行文字再缩 24——需要处理 82、建议 106（卡内 74 / 98）
  const inset = level === 'needs' ? 74 : 98
  return (
    <ul data-problem-item-objects>
      {visible.map((i) => (
        <IssueRow
          key={i.issueId}
          issue={i}
          depth={0}
          inset={inset}
          current={i.issueId === tree.currentId}
          targetShared={shared}
          onLocate={() => tree.onLocate(i)}
          activeCanvasId={tree.activeCanvasId}
        />
      ))}
      {folded && (
        <li>
          <button
            type="button"
            data-issue-show-rest
            onClick={() => tree.expandRest(item.key)}
            className={cn(listRowClass({ size: 'sm', muted: true }), 'w-[calc(100%-0.5rem)] pl-9 text-left')}
          >
            <span className="flex w-4 shrink-0 justify-center text-ink-3" aria-hidden>
              <ChevronDown size={ICON_SIZE.xs} />
            </span>
            {pr('showRest', { count: item.issues.length - PREVIEW_ROWS })}
          </button>
        </li>
      )}
    </ul>
  )
}
