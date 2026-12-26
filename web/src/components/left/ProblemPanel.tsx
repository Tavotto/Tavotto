import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocale } from '@/i18n/react'
import {
  ChevronDown,
  ChevronRight,
  ChevronUp,
  ClipboardList,
  Ellipsis,
  MessageSquare,
  RefreshCw,
  X,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { formatRelativeTime, listJoin } from '@/i18n/format'
import { t as translate } from '@/i18n'
import { focusFailureMessage, focusIssue } from '@/lib/issueFocus'
import { problemContextNow } from '@/lib/problemContext'
import { profileOutputName } from '@/lib/profileText'
import {
  cursorFor,
  cursorView,
  drillIssues,
  drillKey,
  drillOf,
  flattenGroups,
  groupIssues,
  itemsOf,
  tierOfItemKey,
  isNeeds,
  issuesInScope,
  splitByTier,
  passedFigures,
  type IssueItem,
  type ProblemDrill,
  type ProblemScope,
  type ProblemView,
} from '@/lib/problemList'
import { resolveCheckSpec } from '@/lib/specBinding'
import { cn, combo } from '@/lib/utils'
import { subjectName } from '@/lib/validationText'
import type { ValidationIssue } from '@/lib/validation'
import { useDocumentStore } from '@/store/documentStore'
import { yieldsCanvasShortcuts } from '@/store/gestureCoordinator'
import { toCatalog, useProfileStore } from '@/store/profileStore'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useUiStore } from '@/store/uiStore'
import { schedule, useValidationStore } from '@/store/validationStore'
import { Button, IconButton } from '../ui/Button'
import { EmptyState } from '../ui/EmptyState'
import {
  Menu,
  MenuCheckItem,
  MenuItem,
  MenuLabel,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
} from '../ui/Menu'
import { Notice, NoticeReveal } from '../ui/Notice'
import { Tip } from '../ui/Tooltip'
import { DrawerHeaderActions, DrawerTitleMeta } from './DrawerHeader'
import { runBatchFix, useBatchable } from './IssueFixButton'
import { IssueItemRow } from './ProblemCards'
import { BasisGroup, NeedsHeader, SummaryTierRow, TierCard } from './ProblemGroups'
import { PassedRows } from './ProblemCards'
import { PROBLEMS_SUGGEST_FOLD, useInspectorPrefs } from '@/store/inspectorPrefs'
import { ProblemTreeContext, type ProblemTreeCtx } from './problemTree'
import { ConfirmEntry } from './ProblemTreeRows'
import { tipForEditor } from '@/lib/journalTip'
import { journalTipsAvailable, useContactStore } from '@/store/contactStore'
import { useScopedProblems } from './useProblemScope'
import { JperProblemStageNotice } from './JperProblemStageNotice'
import { LeukosProblemScopeNotice } from './LeukosProblemScopeNotice'
import { NanophotonicsProblemNotice } from './NanophotonicsProblemNotice'


/** 本组文案在 errors:problems.* 下（问题的措辞与检查项同一个命名空间） */
const pr = (key: string, values?: Record<string, unknown>) =>
  translate(`problems.${key}`, { ns: 'errors', ...(values ?? {}) })

/**
 * 左侧「问题」抽屉。**打开导出对话框才知道图有没有问题的日子到此为止。**
 *
 * 这一屏只做三件事：说清有什么问题、点一下跳到那个真实对象、能安全修的给
 * 一颗按钮。它**不自己跑检查**（`store/validationStore.ts` 唯一驱动）、
 * **不自己挑规范**（`lib/specBinding.ts` 唯一判据）、**不显示 gid**
 * （精确名词只在每行的技术详情里）。
 *
 * ### 呈现（2026-10-07 设计审计 §9.4：四层头 → 两层，卡片 → 披露树）
 *
 * * **标题行**（`LeftPanel` 的 36px 头）：「问题」+ 范围胶囊「当前图 13 ▾」（两档各带自己的数，
 *   判据 `lib/problemList`，与清单同一份）+ 正在重新检查的 shimmer；「⋯」里是分组方式（按图 / 按类别）、
 *   画布标记开关、重新检查。轨道上不挂数字：有阻断项时一颗红点，数字在可达名里。
 * * **分级**（检查面板第 1 期，附录 C）：「检查依据」一行（点按 = 期刊选择器）→「需要处理 N」（`error`，组外小标题右侧「全部修复」，
 *   `batchable()`，不含建议档）→ 其余一组两行摘要「建议」（`warn` + `suggestion`，默认收起、开合跨会话记在 `inspectorPrefs`）
 *   与「无法自动检查」，各自就地展开。等级筛选芯片已移除（等级由分组表达）；`uiStore.problemFilter` 保留但不再由导出对话框的计数芯片设置：芯片只展开「建议」一段（`openProblems`），阻断项始终在最上面。
 *   轨道红点规则不变（只为 `error` 亮）。「已通过」一行第 1 期没有：求值器只回问题、不回「查了哪些项」，不编数字。
 * * **树**：图（32）→ 子图（28）→ 规则（28）→ 对象（28），全部建在 `listRowClass` 上、**就地展开**；
 *   「按类别」是 类别 → 规则 → 对象。只有一张拆不出子图的图时跳过分桶层，规则直接在顶层。
 *   每行一个 112px 尾随格：静止时是值，指到 / 聚焦 / 当前时同一格换成「修复」（一个动词：修复 / 修复… / 修复 N）。
 *   「无法核验」不进分桶，在树底只占一行。
 * * **定位后清单留在原地**：点一行 = `focusIssue`，正在处理的那一条是选中底（600 + selected，
 *   不只靠颜色）；底部「上一项 / 下一项」，F8 / ⇧F8 同一个动作，走到一支的尽头接着走下一支。
 *   修好一条它会消失，「下一项」指向顶上来的那一条。指着一行时画布上那个对象描一道轮廓（`issueHover`）。
 * * **点开哪一支**：用户的开合在面板里（随现场作废）；直达（`openProblemAt`）与定位写的
 *   `uiStore.problemDrill` 让那一支**强制开着**，游标在它里面走——与卡片层时代同一份状态、同一个现场章。
 *
 * 接入状态（哪张图连没连上脚本）刻意**不混进来**：那是另一类事实，有自己的
 * 中心与自己的下一步；底部只放一条链接把用户送过去。
 */
export function ProblemPanel() {
  useTranslation(['errors', 'workspace'])
  const all = useValidationStore((s) => s.issues)
  const ready = useValidationStore((s) => s.ready)
  const failed = useValidationStore((s) => s.failed)
  const queued = useValidationStore((s) => s.queued)
  const filter = useUiStore((s) => s.problemFilter)
  const view = useUiStore((s) => s.problemView)
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const canvasName = useDocumentStore((s) => s.canvases.find((c) => c.id === s.activeCanvasId)?.name ?? '')
  // 点开的那一支与游标是**派生**的：写下它们的现场（排版 / 范围与当前图 / 切法）不是此刻就是
  // null——换项目、换当前图时没有人需要记得来清（2026-09-29 #690 评审）
  const { figureId, figureName, scope, issues, context, drill, cursor } = useScopedProblems()
  const listRef = useRef<HTMLUListElement>(null)
  /**
   * 用户的开合（展开 / 收起的行、点过「显示其余 N 项」的行）**整份归现场所有**：
   * 现场一换就整份丢掉、从默认重来——不是暂时藏起来，否则换回原来那张图（A → B → A）时
   * 离开过的开合会复活（Codex #832）。在渲染期间对账（不等 effect），换现场的那一帧就不会闪出旧状态
   */
  const [disclosure, setDisclosure] = useState(() => freshDisclosure(context))
  if (disclosure.context !== context) setDisclosure(freshDisclosure(context))
  const live = disclosure.context === context ? disclosure : freshDisclosure(context)
  /** 键 = drillKey */
  const openMap = live.opened
  /** 用户点过「显示其余 N 项」的组 */
  const expanded = live.expanded
  /** 只改此刻这个现场的那份；排进来时现场已经换了（旧现场的回调晚到）就从默认起算 */
  const updateDisclosure = (fn: (d: Disclosure) => Disclosure) =>
    setDisclosure((prev) => fn(prev.context === context ? prev : freshDisclosure(context)))
  const rechecking = useDelayed(ready && queued, 300)
  const basisBlocked = useDocumentStore((s) => s.restoreGate.state !== 'ready' || s.windowHold != null)

  /**
   * 这一轮检查失败了，**但上一轮的结果被留着**（`validationStore` 刻意保留，
   * 见 web/AGENTS.md）。这时候清单要照常列——它们仍然算在计数与导出摘要里，
   * 藏起来等于让用户看得见数字却找不到东西。
   */
  const retained = failed && ready && all.length > 0

  const shown = useMemo(() => {
    const keep = filter?.length ? new Set(filter) : null
    return issues.filter((i) => !keep || keep.has(i.severity))
  }, [issues, filter])

  // 分级（附录 C §2）：error →「需要处理」；warn + suggestion →「建议」；not_verifiable →「无法自动检查」。
  // 每一段排成条目行（一行 = 一条规则在一张图 / 一个子图上的问题组），「按图 / 按类别」只决定条目的次序
  const tiers = useMemo(() => splitByTier(shown), [shown])
  const unverifiable = tiers.unverifiable
  const suggestions = tiers.suggest
  const needs = tiers.needs
  const needsItems = useMemo(() => itemsOf(needs, view), [needs, view])
  const suggestItems = useMemo(() => itemsOf(suggestions, view), [suggestions, view])
  const unverifiableItems = useMemo(() => itemsOf(unverifiable, view), [unverifiable, view])
  const suggestDrill: ProblemDrill = { kind: 'tier', key: 'suggest' }
  const unverifiableDrill: ProblemDrill = { kind: 'tier', key: 'unverifiable' }
  const passedDrill: ProblemDrill = { kind: 'tier', key: 'passed' }
  // 「已通过」：范围内检查过、各档都没有问题的图（只在这一轮结果可信时给：没跑完 / 失败的一轮不数）
  const docObjects = useDocumentStore((s) => s.doc.objects)
  const allCanvases = useDocumentStore((s) => s.canvases)
  const passed = useMemo(
    () =>
      ready && !failed
        ? passedFigures(
            allCanvases.map((c) => (c.id === activeCanvasId ? { id: c.id, objects: docObjects } : c)),
            all,
            scope,
            figureId,
            activeCanvasId,
          )
        : [],
    [ready, failed, allCanvases, docObjects, all, scope, figureId, activeCanvasId],
  )
  const canvasNames = useMemo(
    () => (allCanvases.length > 1 ? new Map(allCanvases.map((c) => [c.id, c.name])) : null),
    [allCanvases],
  )
  const passedRow =
    passed.length > 0 ? (
      <SummaryTierRow drill={passedDrill} tier="passed" title={pr('tierPassed')} count={passed.length}>
        <PassedRows figures={passed} canvasNames={canvasNames} />
      </SummaryTierRow>
    ) : null
  // 「建议」的开合跨会话记住（默认收起，不占首屏）
  const suggestOpen = useInspectorPrefs((s) => s.foldOpen[SUGGEST_FOLD] ?? false)
  /** 游标在哪一行里走：直达 / 定位写下的那一行 */
  const open = drill?.kind === 'item' ? drill : null
  const listed = useMemo(() => (open ? drillIssues(shown, open) : []), [shown, open])
  const groups = useMemo(() => groupIssues(listed), [listed])
  const cursorAt = useMemo(() => cursorView(groups, cursor), [groups, cursor])

  /** F8 的走法：树里各支从上到下（无法核验不在里面——它们要的是人眼确认，不是逐条处理） */
  const walk = useMemo<ProblemDrill[]>(
    () => [...needsItems, ...suggestItems].map((it) => ({ kind: 'item', key: it.key })),
    [needsItems, suggestItems],
  )
  /**
   * 最近一次「点开的那一支还在树上」时的走法（各支的 drillKey）。那一支最后一条修好、整支从树上
   * 消失之后，F8 靠它认出相邻的那一支——否则「下一项」会回到树头 / 树尾（Codex #832）
   */
  const lastWalk = useRef<readonly string[]>([])
  useEffect(() => {
    const keys = walk.map(drillKey)
    if (open && keys.includes(drillKey(open))) lastWalk.current = keys
  }, [open, walk])

  // 与「全部修复」真正执行的是**同一个集合**（`batchable`：本画布、能自动修、
  // 不含建议档）——计数说 5 项、点下去修了 7 项，是这颗按钮最不该有的样子
  const fixableHere = useBatchable(shown, activeCanvasId)
  const fixing = useUiStore((s) => s.fixing)

  // 清单空了，「正在处理第几条」就没有主语了（全修好 / 换了文档）
  useEffect(() => {
    if (cursor && groups.length === 0) useUiStore.getState().setProblemCursor(null)
  }, [cursor, groups.length])

  // 派生已经保证过期的那一支不显示；面板挂着时看到现场换了，再把记着的那份也丢掉——
  // 否则换回原来那张图（A → B → A）时，用户已经离开的那一支会复活
  useEffect(() => {
    const ui = useUiStore.getState()
    if (ui.problemContext !== context && (ui.problemDrill || ui.problemCursor)) ui.setProblemDrill(null)
  }, [context])

  // 游标换了之后把那一行滚进清单的可视区（F8 走进视口外的一支、画布标记指到长树深处）。它可能要等上面那次
  // 「打开被折起的组」再渲染一轮才挂出来，所以记成待办、每轮渲染后看一眼：挂出来就滚一次、销账；只看不抢焦点
  // （点画布标记时焦点留在画布）。普通的重渲染没有待办，不滚（Codex #832）
  const scrollFor = useRef<typeof cursor>(null)
  useEffect(() => {
    scrollFor.current = cursor
  }, [cursor])
  useEffect(() => {
    if (!scrollFor.current || scrollFor.current !== cursor) return
    const row = listRef.current?.querySelector<HTMLElement>('[data-issue-row][aria-current="true"]')
    if (!row) return
    scrollFor.current = null
    row.scrollIntoView?.({ block: 'nearest' })
  })

  // 面板卸载（换抽屉 / 收起）时画布上的悬停轮廓一起撤
  useEffect(() => () => useUiStore.getState().setIssueHover(null), [])

  /** 定位 + 记下「正在处理这一条」与它所在的那一支。失败照旧说原因，游标不动。 */
  const locate = (issue: ValidationIssue) => {
    const outcome = focusIssue(issue)
    if (!outcome.ok) {
      useUiStore.getState().setStatus(focusFailureMessage(outcome.reason), 'error')
      return
    }
    // 现场在定位**之后**现取：定位可能把当前图换成了这一行所在的那张（整份排版下点一行
    // 会进它的快速编辑）。这一支一起盖到新现场上——人还在这一支里
    const ui = useUiStore.getState()
    const now = problemContextNow()
    const target = drillOf(issue)
    ui.setProblemDrill(target, now)
    const next = cursorFor(groupIssues(drillIssues(shown, target)), issue.issueId)
    if (next) ui.setProblemCursor(next, now)
    else ui.setProblemCursor(null)
  }

  /** 上一项 / 下一项（F8 / ⇧F8 与游标条同一个动作）：一支走完接着走下一支，不跳回开头 */
  const step = (dir: 1 | -1) => {
    const near = dir > 0 ? cursorAt.next : cursorAt.prev
    if (cursor && near) return locate(near)
    const at = open ? walk.findIndex((d) => drillKey(d) === drillKey(open)) : -1
    // 还没开始逐项：从此刻点开的那一支起步（没有就是树的头 / 尾）；已经在走：这一支走完换下一支；
    // 点开的那一支已经修完、从树上消失了：沿它原来的位置往前 / 往后找第一支还在的
    const target =
      !cursor && at >= 0
        ? walk[at]
        : at >= 0
          ? walk[at + dir]
          : open && lastWalk.current.includes(drillKey(open))
            ? adjacentBranch(walk, lastWalk.current, drillKey(open), dir)
            : dir > 0
              ? walk[0]
              : walk.at(-1)
    if (!target) return
    const flat = flattenGroups(groupIssues(drillIssues(shown, target)))
    const issue = dir > 0 ? flat[0] : flat.at(-1)
    if (issue) locate(issue)
  }
  const stepRef = useRef(step)
  stepRef.current = step
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'F8' || e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return
      // 面板挂在模态框底下时，对话框（含其中的输入框）里按 F8 不许走后面的清单（Codex #832）
      if (yieldsCanvasShortcuts(e.target)) return
      e.preventDefault()
      stepRef.current(e.shiftKey ? -1 : 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  /** 方向键：↑↓ 在行间漫游，→ 展开 / ← 收起（收着的、或叶子行按 ← 回到上一层的行） */
  const roam = (e: React.KeyboardEvent) => {
    const rows = [...(listRef.current?.querySelectorAll<HTMLElement>(ROAM_TARGETS) ?? [])]
    if (!rows.length) return
    // 只认从行主按钮上发出的：尾随格里的「修复」/ ⓘ 冒上来的 ↑↓ 不归这里管——此前 at = -1，
    // 焦点被甩回第一行（Codex #832）
    const at = rows.findIndex((r) => r === e.target)
    if (at < 0) return
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const next = at + (e.key === 'ArrowDown' ? 1 : -1)
      if (next < 0 || next >= rows.length) return
      e.preventDefault()
      rows[next].focus()
      return
    }
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
    const row = rows[at]
    const state = row.getAttribute('aria-expanded')
    if (e.key === 'ArrowRight' && state === 'false') {
      e.preventDefault()
      row.click()
    } else if (e.key === 'ArrowLeft' && state === 'true') {
      e.preventDefault()
      row.click()
    } else if (e.key === 'ArrowLeft') {
      // 回到上一层：最近的、自己就是一支 / 一组的祖先 li 的那颗展开钮
      const parent = row.closest('li')?.parentElement?.closest('li')
      const head = parent?.querySelector<HTMLElement>(':scope > button, :scope > [data-issue-group-head] > button')
      if (head) {
        e.preventDefault()
        head.focus()
      }
    }
  }

  const tree: ProblemTreeCtx = {
    activeCanvasId,
    currentId: cursorAt.current?.issueId ?? null,
    onLocate: locate,
    expandedRest: expanded,
    expandRest: (key) => updateDisclosure((prev) => ({ ...prev, expanded: new Set(prev.expanded).add(key) })),
    // 「建议」的开合是跨会话的偏好（`inspectorPrefs`），其余各行的开合归现场
    isOpen: (d, dflt) => isDisclosed(d, dflt, drill, openMap, suggestOpen),
    toggle: (d, dflt) => {
      const now = isDisclosed(d, dflt, drill, openMap, suggestOpen)
      if (d.kind === 'tier' && d.key === 'suggest') useInspectorPrefs.getState().setFoldOpen(SUGGEST_FOLD, !now)
      else updateDisclosure((prev) => ({ ...prev, opened: new Map(prev.opened).set(drillKey(d), !now) }))
      const ui = useUiStore.getState()
      if (now) {
        // 收起直达 / 定位撑开的那一块：放下它（连同游标），否则它下一帧又被撑开
        if (forcedOpen(d, drill)) ui.setProblemDrill(null)
      } else if (d.kind === 'item') {
        // 展开一行 = 点名它（与「点进一行」同一份状态）：F8 从这里走、教程认得出人在哪一行
        ui.setProblemDrill(d, problemContextNow())
      }
    },
  }

  // 只看着一张图时，建议行不重复写图名；画布上的文字（子图编号、标注）不算又一张图
  const manyFigures =
    new Set(shown.filter((i) => i.subject.objectType === 'panel').map((i) => i.objectRef.objectId).filter(Boolean)).size > 1
  const itemRows = (items: readonly IssueItem[], level: 'needs' | 'suggest') =>
    items.map((it) => <IssueItemRow key={it.key} item={it} level={level} showFigure={level === 'needs' || manyFigures} />)

  // 范围胶囊的两个数（审计 B55：两个数得同时看得见，用户才知道切过去会多出几条）
  // 数字只计「需要处理」（附录 C §2）；建议与无法自动检查在各自的行里有自己的数
  const needsOf = (list: readonly ValidationIssue[]) => list.filter(isNeeds).length
  const figureCount = figureId ? needsOf(issuesInScope(all, 'figure', figureId)) : 0
  const canvasCount = needsOf(issuesInScope(all, 'canvas', figureId, activeCanvasId))
  const documentCount = needsOf(all)

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <DrawerTitleMeta>
        <ScopePill
          figureId={figureId}
          figureName={figureName}
          scope={scope}
          canvasName={canvasName}
          showCanvas={canvasCount !== documentCount || scope === 'canvas'}
          counts={ready ? { figure: figureCount, canvas: canvasCount, document: documentCount } : null}
        />
        {rechecking && (
          <span data-problem-rechecking role="status" className="type-meta shrink-0 text-shimmer">
            {pr('rechecking')}
          </span>
        )}
      </DrawerTitleMeta>
      <DrawerHeaderActions>
        <PanelMenu view={view} />
      </DrawerHeaderActions>

      <BasisGroup blocked={basisBlocked} />

      {/*
        这一轮查砸了、但上一轮的结果**留着**（`ready && issues.length`）：
        那就把失败说出来，**同时把留下来的问题继续列出来**。整屏换成一张错误
        空态的话，那些问题仍然被计进计数、也仍然进导出摘要，却在**唯一
        一份完整问题清单**里翻不到、点不到、跳不过去（PR #214 第七轮评审）。
      */}
      <NoticeReveal open={!!retained}>
        <div className="shrink-0 px-3 pb-2">
          <Notice
            tone="warn"
            role="status"
            action={
              <Button size="sm" variant="ghost" onClick={() => schedule()}>
                {pr('retry')}
              </Button>
            }
          >
            {pr('failedKeptHint')}
          </Notice>
        </div>
      </NoticeReveal>

      {failed && !retained ? (
        <EmptyState
          art="warn"
          title={pr('failedTitle')}
          /* 「查不了」与「没问题」是两个答案：压成一个的话用户会带着一屏静悄悄的绿去投稿 */
          hint={pr(ready ? 'failedKeptHint' : 'failedHint')}
          action={{ label: pr('retry'), onClick: () => schedule() }}
        />
      ) : !ready ? (
        /* **判据是 `!ready`，不是 `!ready && running`。** 换文档之后
           `resetValidation()` 与那一轮真正开跑之间有 250ms 防抖窗口，
           那段时间里 `ready=false, running=false, issues=[]` —— 挂着
           `running` 的话会**掉进下面那个绿色的"没有问题"**，而这一刻
           根本还没查过（T-54，PR #214 第六轮评审）。首检是静态骨架（加载四种写法之一）。 */
        <TreeSkeleton />
      ) : shown.length === 0 ? (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          <JperProblemStageNotice issues={shown} emptyScope={scope === 'document' ? 'document' : 'active'} />
          <LeukosProblemScopeNotice issues={shown} emptyScope={scope === 'document' ? 'document' : 'active'} />
          <NanophotonicsProblemNotice scope={scope === 'document' ? 'document' : 'active'} />
        {all.length === 0 ? (
          /* 空态给证据：按哪套规范、查了几张图、什么时候——「没问题」得说得出凭什么 */
          <NoneEvidence />
        ) : issues.length === 0 ? (
          /* 范围裁掉了：整份排版里有问题、这张图上没有——是两句不同的话 */
          <EmptyState
            art="ok"
            // 按范围说：当前图 =「这张图上」、当前画布 =「画布「X」上」——范围选了画布、清单是空的，却说「这张图」是自相矛盾
            title={scope === 'canvas' ? pr('noneInCanvas', { name: canvasName }) : pr('noneInScope')}
            hint={pr('noneInScopeHint', { count: all.length })}
            action={{
              label: pr('scopeDocument'),
              onClick: () => useUiStore.getState().setProblemScope('document'),
            }}
          />
        ) : (
          /* 被等级筛选筛空了：不是「修完了」（#690 评审） */
          <EmptyState
            art="ok"
            title={pr('noneInFilter')}
            action={{ label: pr('clearFilter'), onClick: () => useUiStore.getState().setProblemFilter(null) }}
          />
        )}
        {/* 没有问题时「需要你确认」照样要在：带文字条件的要求正是「检查没报、但你得看一眼」的那一类 */}
        {passedRow && (
          <ProblemTreeContext.Provider value={tree}>
            <TierCard className="mt-5">
              <ul>{passedRow}</ul>
            </TierCard>
          </ProblemTreeContext.Provider>
        )}
        <ul>
          <ConfirmEntry />
        </ul>
        </div>
      ) : (
        <ProblemTreeContext.Provider value={tree}>
          <ul
            ref={listRef}
            onKeyDown={roam}
            data-problem-tree={view}
            data-problem-cards={view}
            aria-label={pr('listLabel')}
            className="min-h-0 flex-1 overflow-y-auto pb-2"
          >
            <JperProblemStageNotice issues={shown} />
            <LeukosProblemScopeNotice issues={shown} />
            <NanophotonicsProblemNotice scope={scope === 'document' ? 'document' : 'active'} inTree />
            {needs.length > 0 ? (
              <li data-problem-tier="needs" data-problem-tier-count={needs.length}>
                <NeedsHeader
                  count={needs.length}
                  fixAll={
                    fixableHere.length > 0 ? (
                      <button
                        type="button"
                        data-problem-autofix
                        disabled={fixing}
                        aria-label={pr('fixAll', { count: fixableHere.length })}
                        title={pr('fixAllTip', { count: fixableHere.length })}
                        onClick={() => void runBatchFix(fixableHere)}
                        className="shrink-0 rounded-sm text-xs font-medium text-ink-2 outline-none transition-colors duration-fast hover:text-ink focus-visible:focus-ring disabled:opacity-40"
                      >
                        {fixing ? pr('fixing') : pr('fixAllShort')}
                      </button>
                    ) : null
                  }
                />
                <TierCard>
                  <ul>{itemRows(needsItems, 'needs')}</ul>
                </TierCard>
              </li>
            ) : (
              /* 只有建议时版面不变：线稿和依据照旧，建议是下面那张卡里的一行（2026-12-25 维护者：叠两张卡不简洁） */
              <li data-problem-needs-none>
                <NoneEvidence title={pr('noneNeeds')} />
              </li>
            )}
            {(suggestions.length > 0 || unverifiable.length > 0 || passedRow) && (
              <li className="mt-5">
                <TierCard>
                  <ul>
                    {suggestions.length > 0 && (
                      <SummaryTierRow drill={suggestDrill} tier="suggest" title={pr('tierSuggest')} issues={suggestions}>
                        {itemRows(suggestItems, 'suggest')}
                      </SummaryTierRow>
                    )}
                    {unverifiable.length > 0 && (
                      <SummaryTierRow
                        drill={unverifiableDrill}
                        tier="unverifiable"
                        title={pr('tierUnverifiable')}
                        issues={unverifiable}
                      >
                        {itemRows(unverifiableItems, 'suggest')}
                      </SummaryTierRow>
                    )}
                    {passedRow}
                  </ul>
                </TierCard>
              </li>
            )}
            <ConfirmEntry />
          </ul>
        </ProblemTreeContext.Provider>
      )}

      {open && cursor && groups.length > 0 && <CursorBar view={cursorAt} onStep={step} />}
      <ReadinessLink />
    </div>
  )
}

/** 树的开合，连同写下它的现场（`problemContextKey`） */
interface Disclosure {
  context: string
  opened: ReadonlyMap<string, boolean>
  expanded: ReadonlySet<string>
}

const freshDisclosure = (context: string): Disclosure => ({
  context,
  opened: new Map(),
  expanded: new Set(),
})

/** `gone` 在旧走法 `before` 里的位置往 `dir` 方向，第一支仍在 `walk` 上的；没有就是 undefined（到头了，不绕回） */
function adjacentBranch(
  walk: readonly ProblemDrill[],
  before: readonly string[],
  gone: string,
  dir: 1 | -1,
): ProblemDrill | undefined {
  for (let i = before.indexOf(gone) + dir; i >= 0 && i < before.length; i += dir) {
    const hit = walk.find((d) => drillKey(d) === before[i])
    if (hit) return hit
  }
  return undefined
}

const SUGGEST_FOLD = PROBLEMS_SUGGEST_FOLD

/** 直达 / 定位写下的那一行强制开着；它若落在「建议」里，「建议」那一段也跟着开 */
function forcedOpen(d: ProblemDrill, drill: ProblemDrill | null): boolean {
  if (!drill || drill.kind !== 'item') return false
  if (d.kind === 'item') return drillKey(d) === drillKey(drill)
  return d.key === 'suggest' && tierOfItemKey(drill.key) === 'suggest'
}

/** 一块此刻是不是展开着：强制开着 > 「建议」的偏好 > 现场里用户的开合 > 默认 */
function isDisclosed(
  d: ProblemDrill,
  dflt: boolean,
  drill: ProblemDrill | null,
  openMap: ReadonlyMap<string, boolean>,
  suggestOpen: boolean,
): boolean {
  if (forcedOpen(d, drill)) return true
  if (d.kind === 'tier' && d.key === 'suggest') return suggestOpen
  return openMap.get(drillKey(d)) ?? dflt
}

/** 方向键漫游的落点：每一行的主按钮（分桶的展开钮、组头、对象行、「显示其余」） */
const ROAM_TARGETS =
  '[data-problem-card] > button:first-child, [data-issue-row], [data-issue-show-rest]'

/** 指示物晚一点再出：防抖 250ms 的一轮常常一闪就过，那一闪不该变成一道闪烁的 shimmer */
function useDelayed(on: boolean, ms: number): boolean {
  const [shown, setShown] = useState(false)
  useEffect(() => {
    if (!on) {
      setShown(false)
      return
    }
    const id = setTimeout(() => setShown(true), ms)
    return () => clearTimeout(id)
  }, [on, ms])
  return on && shown
}

/* ------------------------------- 标题行 ----------------------------------- */

/**
 * 范围胶囊：「当前图 13 ▾」。两档各带自己的数；没有当前图时那一档留在原位灰掉、
 * 说明为什么——消失的选项解释不了自己。
 */
function ScopePill({
  figureId,
  figureName,
  scope,
  canvasName,
  showCanvas,
  counts,
}: {
  figureId: string | null
  figureName: string | null
  scope: ProblemScope
  /** 激活画布的名字：「当前画布」那档的胶囊上写它，看得出是哪一块 */
  canvasName: string
  /** 只有一张画布（或别的画布没有问题）时「当前画布」与「整份排版」是同一份清单，不单列这一档 */
  showCanvas: boolean
  /** 三档各自的问题数；这一轮还没查完时是 null（挂着旧数字与骨架是两句打架的话） */
  counts: { figure: number; canvas: number; document: number } | null
}) {
  const label =
    scope === 'figure'
      ? pr('scopeFigure')
      : scope === 'canvas'
        ? pr('scopeCanvasNamed', { name: canvasName })
        : pr('scopeDocument')
  const n = counts ? counts[scope === 'figure' ? 'figure' : scope === 'canvas' ? 'canvas' : 'document'] : null
  return (
    <Menu
      width={220}
      trigger={
        <button
          type="button"
          data-problem-scope-trigger={scope}
          aria-label={
            n != null ? pr('scopeCountAria', { label, count: n }) : label
          }
          title={
            scope === 'figure' && figureName
              ? pr('scopeFigureTip', { name: figureName })
              : scope === 'canvas'
                ? pr('scopeCanvasTip', { name: canvasName })
                : undefined
          }
          className={cn(
            'flex h-6 min-w-0 items-center gap-1 rounded-full bg-surface-hover pl-2 pr-1.5 text-xs text-ink-2 outline-none',
            'transition-colors duration-fast hover:bg-surface-active hover:text-ink focus-visible:focus-ring data-[state=open]:bg-surface-active',
          )}
        >
          <span className="truncate">{label}</span>
          {n != null && n > 0 && (
            // 计数坐在 hover 胶囊底上（ink 4% 叠在桌面上；2026-10-15 前是 5%、合成 ≈ #e4e4e2 时 ink-3 只有 4.14:1）：跟胶囊的字走 ink-2
            // （e2e/a11y 的自算对比度尺子量到的；数字是要读的字）
            <span aria-hidden className="text-xs tabular-nums">
              {n}
            </span>
          )}
          <ChevronDown size={ICON_SIZE.xs} aria-hidden className="shrink-0 text-ink-3" />
        </button>
      }
    >
      <MenuLabel>{pr('scopeLabel')}</MenuLabel>
      <MenuRadioGroup value={scope} onValueChange={(v) => useUiStore.getState().setProblemScope(v as ProblemScope)}>
        <MenuRadioItem
          value="figure"
          data-problem-scope="figure"
          disabled={!figureId}
          reason={figureId ? (figureName ?? undefined) : pr('scopeFigureUnavailable')}
          shortcut={figureId && counts ? String(counts.figure) : undefined}
        >
          {pr('scopeFigure')}
        </MenuRadioItem>
        {showCanvas && (
          <MenuRadioItem
            value="canvas"
            data-problem-scope="canvas"
            reason={canvasName}
            shortcut={counts ? String(counts.canvas) : undefined}
          >
            {pr('scopeCanvas')}
          </MenuRadioItem>
        )}
        <MenuRadioItem
          value="document"
          data-problem-scope="document"
          shortcut={counts ? String(counts.document) : undefined}
        >
          {pr('scopeDocument')}
        </MenuRadioItem>
      </MenuRadioGroup>
    </Menu>
  )
}

/** 标题行的「⋯」：分组方式（取值，单选）、画布上的问题标记（开关）、重新检查 */
function PanelMenu({ view }: { view: ProblemView }) {
  const pins = useUiStore((s) => s.problemPins)
  const editorTip = useEditorTip()
  return (
    <Menu
      width={220}
      align="end"
      trigger={
        <IconButton label={pr('menuLabel')} data-problem-menu>
          <Ellipsis size={ICON_SIZE.md} className="text-ink-3" />
        </IconButton>
      }
    >
      <MenuLabel>{pr('view.label')}</MenuLabel>
      <MenuRadioGroup value={view} onValueChange={(v) => useUiStore.getState().setProblemView(v as ProblemView)}>
        <MenuRadioItem value="figure" data-problem-view="figure">
          {pr('view.figure')}
        </MenuRadioItem>
        <MenuRadioItem value="category" data-problem-view="category">
          {pr('view.category')}
        </MenuRadioItem>
      </MenuRadioGroup>
      <MenuSeparator />
      <MenuCheckItem data-problem-pins checked={pins} onSelect={() => useUiStore.getState().setProblemPins(!pins)}>
        {pr('pins')}
      </MenuCheckItem>
      <MenuItem icon={RefreshCw} data-problem-recheck onSelect={() => schedule()}>
        {pr('retry')}
      </MenuItem>
      {editorTip && (
        <MenuItem icon={MessageSquare} data-editor-tip onSelect={editorTip}>
          {translate('journal.confirm.editorTip', { ns: 'dialogs' })}
        </MenuItem>
      )}
    </Menu>
  )
}

/* ------------------------------- 摘要条 ----------------------------------- */


/* --------------------------------- 状态 ----------------------------------- */

/** 首检：静态骨架（加载四种写法之一：sweep / 静态骨架 / shimmer / 转圈），读屏念一句「正在检查」 */
function TreeSkeleton() {
  return (
    <div data-problem-loading className="flex flex-col gap-1 px-1 pt-1" aria-busy="true">
      <span role="status" className="sr-only">
        {pr('running')}
      </span>
      {[72, 56, 64, 48].map((w, i) => (
        <span key={i} aria-hidden className="mx-1 flex h-8 items-center gap-2 px-2">
          <span className="size-6 shrink-0 rounded-xs bg-surface-hover opacity-65" />
          <span className="h-2.5 rounded-xs bg-surface-hover opacity-65" style={{ width: `${w}%` }} />
        </span>
      ))}
    </div>
  )
}

/**
 * 证据里「什么时候」的那个「现在」：从 `since` 起按整分钟走一格（下一次文字可能变的时刻），
 * 只在证据挂着时走、卸载即停。不靠别的重渲染顺带刷新——抽屉一直开着、清单不变时没人重渲染，
 * 「刚刚」会一直挂到几小时后（Codex #832）。`since` 一换（重新检查）按新的起点重新对齐。
 */
function useMinuteClock(since: number | null): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (since == null) return
    let timer: ReturnType<typeof setTimeout>
    const arm = () => {
      const elapsed = Math.max(0, Date.now() - since)
      // 多等 50ms：落在边界之后，`formatRelativeTime` 的取整已经跨过去
      timer = setTimeout(() => {
        setNow(Date.now())
        arm()
      }, 60_000 - (elapsed % 60_000) + 50)
    }
    arm()
    return () => clearTimeout(timer)
  }, [since])
  return now
}

/**
 * 「未发现问题」+ 证据：按哪套规范、查了几张图、什么时候（2026-10-07 设计审计 §9.4）。
 *
 * 规范按**每张画布各自的绑定**说，与 `collectCanvases()` 给每张画布跑检查时的输入同一份
 * 判据（激活画布读现值 `doc.profile`，别的画布读 `canvases[].profile`）：几张画布绑了不同的
 * 规范时，只报当前画布那一套等于把它盖到别的画布的图上（Codex #832）。只算装着图的画布——
 * 证据说的是「这些图按什么查的」；一张图都没有时退回当前画布那一套。
 */
function NoneEvidence({ title = pr('none') }: { title?: string }) {
  const checkedAt = useValidationStore((s) => s.checkedAt)
  const specs = useProfileStore((s) => s.specs)
  const canvases = useDocumentStore((s) => s.canvases)
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const activeObjects = useDocumentStore((s) => s.doc.objects)
  const activeBinding = useDocumentStore((s) => s.doc.profile)
  const locale = useLocale()
  const { figures, names } = useMemo(() => {
    const catalog = toCatalog(specs)
    const nameOf = (binding: typeof activeBinding) => {
      const resolved = resolveCheckSpec(binding, catalog)
      const record = resolved.profileId ? specs.find((r) => r.id === resolved.profileId) : undefined
      return profileOutputName(resolved.profile, record)
    }
    let figures = 0
    const used: string[] = []
    for (const c of canvases) {
      const active = c.id === activeCanvasId
      const n = (active ? activeObjects : c.objects).filter((o) => o.type === 'panel').length
      if (n === 0) continue
      figures += n
      const name = nameOf(active ? activeBinding : c.profile)
      if (!used.includes(name)) used.push(name)
    }
    return { figures, names: used.length ? used : [nameOf(activeBinding)] }
    // 内置规范的名字（`profileName`）在调用时按当前语言成文：换语言要重算，否则证据句换了语言、规范名还是旧的（Codex #832）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specs, canvases, activeCanvasId, activeObjects, activeBinding, locale])
  const now = useMinuteClock(checkedAt)
  // 挂上之后才检查完的：`now` 还是挂上那一刻（早于 checkedAt），差是负的，照样是「刚刚」
  const when = checkedAt == null ? null : now - checkedAt < 60_000 ? pr('justNow') : formatRelativeTime(checkedAt, now)
  const hint = !when
    ? undefined
    : names.length === 1
      ? pr('noneEvidence', { spec: names[0], count: figures, when })
      : pr('noneEvidenceMulti', { specs: listJoin(names), specCount: names.length, count: figures, when })
  // 一张图都没有时「未发现问题 · 检查了 0 张图」读起来像查过了（「没查过」≠「没问题」）：只说还没有可检查的图
  if (figures === 0) return <EmptyState art="canvas" title={pr('noneNoFigures')} data-problem-no-figures />
  return <EmptyState art="ok" title={title} hint={hint} data-problem-evidence />
}

/* ------------------------------- 游标 ------------------------------------- */

/**
 * 「正在处理第几条」+ 上一项 / 下一项（F8 / ⇧F8）。那条修好消失之后这里说「已处理」，
 * 「下一项」指向顶上来的那条——清单不必重开、位置不必重找。
 */
function CursorBar({ view, onStep }: { view: ReturnType<typeof cursorView>; onStep: (dir: 1 | -1) => void }) {
  return (
    <div
      data-problem-cursor
      aria-label={pr('cursorLabel')}
      // 左栏页脚只有一种行语法：`border-t px-1.5 py-1` + 28px 控件，底色是抽屉底
      className="flex shrink-0 items-center gap-1 border-t border-border bg-[var(--drawer-bg,var(--color-surface))] px-1.5 py-1"
    >
      <span className="min-w-0 flex-1 truncate pl-1.5 text-xs text-ink-2">
        {view.current
          ? `${pr('cursorAt', { pos: view.position, total: view.total })} · ${subjectName(view.current)}`
          : pr('cursorDone', { count: view.total })}
      </span>
      {/* 「上一项 / 下一项」是一对方向相反的同一个动作，两颗同形（左栏审计 L26） */}
      <IconButton iconSize="sm" side="top" label={pr('prev')} shortcut={combo('⇧', 'F8')} onClick={() => onStep(-1)}>
        <ChevronUp size={ICON_SIZE.sm} />
      </IconButton>
      <IconButton iconSize="sm" side="top" label={pr('next')} shortcut="F8" onClick={() => onStep(1)}>
        <ChevronDown size={ICON_SIZE.sm} />
      </IconButton>
      <IconButton
        iconSize="sm"
        side="top"
        label={pr('cursorClose')}
        onClick={() => useUiStore.getState().setProblemCursor(null)}
      >
        <X size={ICON_SIZE.sm} />
      </IconButton>
    </div>
  )
}

/**
 * 「反馈期刊规范问题」（打开通用的期刊线索表单：问题描述或编辑部原话）：放在标题行的 ⋯ 菜单里
 * （原来是问题页最底下一行带下划线的小字，2026-12-17 维护者：角落的小字又脏又不协调）。
 * 门槛：当前排版绑了期刊，且期刊线索入口可用（期刊入口常量 + 联系作者 + 引擎没关期刊联网）；不满足时返回 null，菜单里没有这一项。
 */
function useEditorTip(): (() => void) | null {
  const ref = useDocumentStore((s) => s.doc.profile?.journalRef)
  const canTip = useContactStore((s) => journalTipsAvailable(s.capability))
  if (!ref || !canTip) return null
  return () => useContactStore.getState().openJournalTip(tipForEditor(ref.id, ref.label))
}

/**
 * 接入状态的出口。**不把就绪度问题混进上面的清单**——「这张图还没连上脚本」
 * 与「这张图字号偏小」的下一步完全不同，混在一起用户两件事都做不了。
 */
function ReadinessLink(): ReactNode {
  const report = useProjectReadinessStore((s) => s.report)
  if (!report || report.summary.total <= 0 || report.summary.editable >= report.summary.total) {
    return null
  }
  const pending = report.summary.total - report.summary.editable
  return (
    <div className="shrink-0 border-t border-border bg-[var(--drawer-bg,var(--color-surface))] px-1.5 py-1">
      <Tip label={pr('readinessTip')} side="top">
        <button
          type="button"
          onClick={() => useProjectReadinessStore.getState().openCenter({ source: 'panel' })}
          className={cn(
            'flex h-7 w-full items-center gap-1.5 rounded-md px-1.5 text-left text-xs text-ink-2 outline-none',
            'transition-colors duration-fast hover:bg-surface-hover hover:text-ink focus-visible:focus-ring',
          )}
        >
          <ClipboardList size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />
          <span className="min-w-0 flex-1 truncate">{pr('readiness', { count: pending })}</span>
          <ChevronRight size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
        </button>
      </Tip>
    </div>
  )
}
