/**
 * 问题面板的**呈现层**：范围、聚合、逐项游标（审计 T09）。
 *
 * 这里只对 `store/validationStore` 已经算好的 `ValidationIssue[]` 做整理——
 * **不跑第二遍求值器**，一条阈值都不在这里（ADR 0030：「这份项目有什么问题」
 * 只有一条链）。三件事：
 *
 * 1. **范围**：「当前图」= 正在快速编辑 / 图内编辑的那张，没有时退化为选中的
 *    面板；都没有就只剩「整份排版」。范围是用户的会话选择（`uiStore.problemScope`），
 *    `null` = 没选过，那就跟着现场走：有正在编辑的图看它，否则看整份排版。
 * 2. **聚合**：同一条规则的多次命中合成一组（组头 = 规则标题 + 受影响对象数），
 *    组内一行一个真实对象。25 行「字号低于绝对下限」重复 25 遍标题，用户扫到
 *    第三行就不看了；组头说一遍，行里只说「谁、现在多少、要多少」。
 * 3. **游标**：「正在处理第几条」与「下一项」。修好一条它会从清单里消失，
 *    这时「下一项」要指向**顶上来的那一条**（同组同位置），而不是跳回开头
 *    ——连续处理五条同类问题不该五次重新找位置。
 *
 * 4. **卡片**（2026-09-28 问题面板卡片化）：先分类、再批量。「按图」一张组图拆成
 *    子图卡片（`subject.part`，判据在 `lib/subplotParts.ts`），「按类别」一类一张
 *    （规则目录的 `category`）；点进一张卡片才是上面第 2 条的逐组清单。
 *
 * 全部是纯函数：不读 store、不碰 DOM，`problemList.test.ts` 直接量。
 */
import { SEVERITIES, type Severity } from './profile'
import { ruleEntry, type ProblemCategory, type ValidationIssue } from './validation'
import type { SubplotPart } from './subplotParts'
import { drillKey } from './drillKey'
import type { CanvasObject } from '@/types/document'

/* --------------------------------- 范围 ----------------------------------- */

/** 当前图 / 当前画布（激活的那一张）/ 整份排版（所有画布） */
export type ProblemScope = 'figure' | 'canvas' | 'document'

/**
 * 用户的选择 + 现场 → 实际生效的范围。
 *
 * 没有当前图时「当前图」这一档根本不存在，选过也回整份排版；有当前图而用户
 * 没选过时默认看它——在快速编辑里打开问题面板，用户要的是**这张图**的问题。
 */
export function effectiveScope(choice: ProblemScope | null, figureId: string | null): ProblemScope {
  // 没有当前图：「当前图」那档不可选，但「当前画布」仍可以（导出整块画布时落在这一档）
  if (!figureId) return choice === 'canvas' ? 'canvas' : 'document'
  return choice ?? 'figure'
}

/**
 * 按范围裁清单。「当前图」= 主语是这个面板对象的那些（图内元素 + 面板本身）；
 * 页面级问题（页宽、比例）的主语是整张画布，不属于任何一张图。
 */
export function issuesInScope(
  issues: readonly ValidationIssue[],
  scope: ProblemScope,
  figureId: string | null,
  /** 「当前画布」那档按它裁（激活画布 id）；不给 = 不裁 */
  canvasId?: string | null,
): ValidationIssue[] {
  if (scope === 'canvas') return canvasId ? issues.filter((i) => i.objectRef.canvasId === canvasId) : [...issues]
  if (scope === 'document' || !figureId) return [...issues]
  return issues.filter((i) => i.objectRef.objectId === figureId)
}

/* --------------------------------- 聚合 ----------------------------------- */

export interface IssueGroup {
  ruleCode: string
  /** 组内最高等级（同一条规则的等级来自规范，组内通常一致） */
  severity: Severity
  /** 组内按等级、再按出现顺序 */
  issues: ValidationIssue[]
  /** 受影响对象数：不同的（对象, 元素）算不同的对象 */
  objects: number
}

const rank = (s: Severity) => SEVERITIES.indexOf(s)

/**
 * 同一条规则合成一组；组按最高等级排（阻断在前），同级按第一次出现的顺序。
 * 组内同样按等级再按原顺序——原顺序来自求值器，是画布 → 对象的遍历序，
 * 相邻的行在图上也相邻。
 */
export function groupIssues(issues: readonly ValidationIssue[]): IssueGroup[] {
  const byRule = new Map<string, IssueGroup>()
  issues.forEach((issue) => {
    let g = byRule.get(issue.ruleCode)
    if (!g) {
      g = { ruleCode: issue.ruleCode, severity: issue.severity, issues: [], objects: 0 }
      byRule.set(issue.ruleCode, g)
    }
    g.issues.push(issue)
    if (rank(issue.severity) < rank(g.severity)) g.severity = issue.severity
  })
  const groups = [...byRule.values()]
  for (const g of groups) {
    g.issues = g.issues
      .map((issue, i) => ({ issue, i }))
      .sort((a, b) => rank(a.issue.severity) - rank(b.issue.severity) || a.i - b.i)
      .map((x) => x.issue)
    g.objects = new Set(g.issues.map((i) => `${i.objectRef.objectId ?? ''}|${i.objectRef.gid ?? ''}`)).size
  }
  return groups
    .map((g, i) => ({ g, i }))
    .sort((a, b) => rank(a.g.severity) - rank(b.g.severity) || a.i - b.i)
    .map((x) => x.g)
}

/** 组展开后的顺序（游标在它上面走） */
export const flattenGroups = (groups: readonly IssueGroup[]): ValidationIssue[] =>
  groups.flatMap((g) => g.issues)

/* --------------------------------- 游标 ----------------------------------- */

/**
 * 「正在处理哪一条」。除了身份（`issueId`）还记下它当时的位置：修好之后它会
 * 从清单里消失，那时靠位置才知道「顶上来的是哪一条」。
 */
export interface ProblemCursor {
  issueId: string
  ruleCode: string
  /** 在同组里的下标 */
  index: number
  /** 在展开顺序里的下标 */
  flatIndex: number
}

/** 给一条问题造游标；它不在当前清单里就回 null。 */
export function cursorFor(groups: readonly IssueGroup[], issueId: string): ProblemCursor | null {
  let flat = 0
  for (const g of groups) {
    for (let i = 0; i < g.issues.length; i++, flat++) {
      if (g.issues[i].issueId === issueId) {
        return { issueId, ruleCode: g.ruleCode, index: i, flatIndex: flat }
      }
    }
  }
  return null
}

export interface CursorView {
  /** 游标指着的那条；已经不在清单里（修好了 / 消失了）就是 null */
  current: ValidationIssue | null
  /** 1-based 位置（current 为 null 时是 0） */
  position: number
  total: number
  next: ValidationIssue | null
  prev: ValidationIssue | null
}

/**
 * 把游标落到**当前**清单上。
 *
 * 那条还在：上一条 / 下一条就是展开顺序里的邻居。
 * 那条已经不在（多半是修好了）：「下一项」= 同组同位置顶上来的那条；同组没有
 * 这个位置了就取展开顺序里原位置上的那条；「上一项」同理往前找。**不跳回开头**。
 */
export function cursorView(groups: readonly IssueGroup[], cursor: ProblemCursor | null): CursorView {
  const flat = flattenGroups(groups)
  const empty: CursorView = { current: null, position: 0, total: flat.length, next: null, prev: null }
  if (!cursor || !flat.length) return empty
  const at = flat.findIndex((i) => i.issueId === cursor.issueId)
  if (at >= 0) {
    return {
      current: flat[at],
      position: at + 1,
      total: flat.length,
      next: flat[at + 1] ?? null,
      prev: at > 0 ? flat[at - 1] : null,
    }
  }
  const group = groups.find((g) => g.ruleCode === cursor.ruleCode)
  const replacement = group?.issues[cursor.index] ?? null
  const clamp = (n: number) => Math.min(Math.max(n, 0), flat.length - 1)
  const next = replacement ?? flat[clamp(cursor.flatIndex)]
  const before = group?.issues[cursor.index - 1] ?? (cursor.flatIndex > 0 ? flat[clamp(cursor.flatIndex - 1)] : null)
  return { ...empty, next, prev: before && before !== next ? before : null }
}

/* --------------------------------- 分级与条目 ------------------------------ */

/** 怎么排：按图（图 → 子图）/ 按类别。UI 会话状态（`uiStore.problemView`） */
export type ProblemView = 'figure' | 'category'

/** 「无法核验」不是要处理的问题：另起一段（审计 B06 同一个理由） */
export const isUnverifiable = (i: ValidationIssue) => i.severity === 'not_verifiable'

/**
 * 问题面板的分级（检查面板第 1 期，附录 C §2）：`error` →「需要处理」；`warn` + `suggestion` →「建议」；
 * `not_verifiable` →「无法自动检查」。只改呈现、不改判据：严重度仍由求值器给，左轨红点仍只看 `error`。
 */
export type ProblemTier = 'needs' | 'suggest' | 'unverifiable'

export const tierOf = (i: Pick<ValidationIssue, 'severity'>): ProblemTier =>
  i.severity === 'error' ? 'needs' : i.severity === 'not_verifiable' ? 'unverifiable' : 'suggest'

export const isNeeds = (i: ValidationIssue) => tierOf(i) === 'needs'
export const isSuggest = (i: ValidationIssue) => tierOf(i) === 'suggest'

/** 按分级分三堆，各堆内保持原顺序 */
export function splitByTier(issues: readonly ValidationIssue[]): Record<ProblemTier, ValidationIssue[]> {
  const out: Record<ProblemTier, ValidationIssue[]> = { needs: [], suggest: [], unverifiable: [] }
  for (const i of issues) out[tierOf(i)].push(i)
  return out
}

/**
 * 面板上「点开 / 点名」的是哪一块（`uiStore.problemDrill`）。键全是呈现层的分组键——
 * 对象 id、axes gid **绝不进文案**。
 */
export type ProblemDrill =
  /** 一行条目：一条规则在一张图（或一个子图）上的问题组（附录 C §8「一行对应一条规则在一张图上的问题组」） */
  | { kind: 'item'; key: string }
  /** 摘要行（「建议」「无法自动检查」「已通过」）里装的全部条目 */
  | { kind: 'tier'; key: 'suggest' | 'unverifiable' | 'passed' }

/** 子图分组里「不属于任何一个子图」的那份（渲染失败、位图分辨率、suptitle…） */
export const WHOLE = ''

export const figureKeyOf = (i: ValidationIssue): string =>
  i.objectRef.objectId ?? `page:${i.objectRef.canvasId}`

export const partKeyOf = (i: ValidationIssue): string => i.subject.part?.key ?? WHOLE

export const categoryOf = (i: ValidationIssue): ProblemCategory => ruleEntry(i.ruleCode).category

/** 条目的稳定键：分级 | 规则 | 图 | 子图。分级在前，面板据此知道这一条落在哪一段里 */
export const itemKeyOf = (i: ValidationIssue): string =>
  [tierOf(i), i.ruleCode, figureKeyOf(i), partKeyOf(i)].join('|')

/** 条目键所属的分级 */
export const tierOfItemKey = (key: string): ProblemTier => key.split('|', 1)[0] as ProblemTier

/** 一行条目：一条规则在一张图（或一个子图）上的所有命中 */
export interface IssueItem {
  key: string
  tier: ProblemTier
  ruleCode: string
  /** 面板对象 id；页面级问题为 null */
  objectId: string | null
  canvasId: string
  /** 命中所在的子图簇；图里拆不出子图 / 整图级问题为 null */
  part: SubplotPart | null
  category: ProblemCategory
  /** 组内最高等级 */
  severity: Severity
  issues: ValidationIssue[]
}

const worst = (issues: readonly ValidationIssue[]): Severity =>
  issues.reduce<Severity>((w, i) => (rank(i.severity) < rank(w) ? i.severity : w), SEVERITIES[SEVERITIES.length - 1])

const CATEGORY_ORDER: ProblemCategory[] = ['text', 'lines', 'layout', 'color', 'file', 'other']

/**
 * 把一堆问题（调用方已按分级裁过）排成条目。保持求值器的遍历序（画布 → 对象，图上相邻的在清单里也相邻）：
 * 「按图」= 图按首次出现，图内整图级在前、子图按阅读顺序，再按规则首次出现；
 * 「按类别」= 阻断在前、同级项数多的在前、再按固定次序，类别内同上。
 */
export function itemsOf(issues: readonly ValidationIssue[], view: ProblemView): IssueItem[] {
  const byKey = new Map<string, IssueItem>()
  for (const i of issues) {
    const key = itemKeyOf(i)
    let item = byKey.get(key)
    if (!item) {
      item = {
        key,
        tier: tierOf(i),
        ruleCode: i.ruleCode,
        objectId: i.objectRef.objectId,
        canvasId: i.objectRef.canvasId,
        part: i.subject.part ?? null,
        category: categoryOf(i),
        severity: i.severity,
        issues: [],
      }
      byKey.set(key, item)
    }
    item.issues.push(i)
  }
  const items = [...byKey.values()]
  for (const it of items) it.severity = worst(it.issues)
  const order = new Map(items.map((it, n) => [it.key, n]))
  if (view === 'category') {
    const catRank = new Map<ProblemCategory, number[]>()
    for (const it of items) {
      const r = catRank.get(it.category) ?? [rank('not_verifiable'), 0]
      r[0] = Math.min(r[0], rank(it.severity))
      r[1] += it.issues.length
      catRank.set(it.category, r)
    }
    return items.sort((a, b) => {
      if (a.category !== b.category) {
        const [ra, rb] = [catRank.get(a.category)!, catRank.get(b.category)!]
        return ra[0] - rb[0] || rb[1] - ra[1] || CATEGORY_ORDER.indexOf(a.category) - CATEGORY_ORDER.indexOf(b.category)
      }
      return order.get(a.key)! - order.get(b.key)!
    })
  }
  const figureOrder = new Map<string, number>()
  for (const it of items) {
    const f = it.objectId ?? `page:${it.canvasId}`
    if (!figureOrder.has(f)) figureOrder.set(f, figureOrder.size)
  }
  return items.sort(
    (a, b) =>
      figureOrder.get(a.objectId ?? `page:${a.canvasId}`)! - figureOrder.get(b.objectId ?? `page:${b.canvasId}`)! ||
      (a.part?.order ?? -1) - (b.part?.order ?? -1) ||
      order.get(a.key)! - order.get(b.key)!,
  )
}

/** 一块里装的那些问题（点进去之后的清单、行上「修复 N」的集合，同一份） */
export function drillIssues(issues: readonly ValidationIssue[], drill: ProblemDrill): ValidationIssue[] {
  return drill.kind === 'tier'
    ? issues.filter(drill.key === 'suggest' ? isSuggest : isUnverifiable)
    : issues.filter((i) => itemKeyOf(i) === drill.key)
}

/** 这条问题落在哪一行条目上。定位 / 游标走到一条问题时，面板跟着点名它所在的那一行。 */
export const drillOf = (issue: ValidationIssue): ProblemDrill => ({ kind: 'item', key: itemKeyOf(issue) })

// 条目 / 摘要行的稳定机器标识住在叶子模块里（`uiStore` 要在运行时用它判「换没换支」，不能拖进本模块的依赖）
export { drillKey } from './drillKey'

/** 这条问题所在的那一行的机器标识列表（目前只有一个；留着数组是给调用方拼选择器） */
export const drillKeysOf = (issue: ValidationIssue): string[] => [drillKey(drillOf(issue))]

/**
 * 点进的卡片与「正在处理」的游标**属于哪个现场**：哪份排版（`loadSeq`）、哪个范围与
 * 哪张当前图、哪种切法。`uiStore` 把 `problemDrill` / `problemCursor` 与写下它们那一刻的
 * 现场一起存；读的时候现场对不上就是回到总览、没有游标（2026-09-29 #690 评审：换项目时
 * 面板没挂着、抽屉开着换了当前图——都是「有人忘了清」，换成派生之后没有人需要记得去清）。
 *
 * **等级筛选不在里面**：点进卡片之后筛选条还在，在卡片里筛是正常用法，不该把人踢回总览；
 * 筛空了是「当前筛选下没有」，与「修完了」分开说（面板里判）。
 */
export function problemContextKey(c: {
  loadSeq: number
  scope: ProblemScope
  figureId: string | null
  /** 「当前画布」那档的现场含激活画布：换了画布，卡片与游标就是过期的 */
  canvasId?: string | null
  view: ProblemView
}): string {
  return [
    c.loadSeq,
    c.scope,
    c.scope === 'figure' ? (c.figureId ?? '') : c.scope === 'canvas' ? (c.canvasId ?? '') : '',
    c.view,
  ].join('|')
}

/* ------------------------------- 已通过 ----------------------------------- */

/** 一张「检查过、没有任何问题」的图 */
export interface PassedFigure {
  /** 面板对象 id */
  objectId: string
  canvasId: string
  /** 图名：面板名，没有就是素材文件名（与问题行的主语同一写法） */
  name: string
}

/**
 * 「已通过」= 范围内、被检查过、**各档都没有问题**的图。求值器只回问题、不回「查了哪些项」，
 * 所以这里说的是「查过哪几张图」，不编检查项的名字与数字（`preflight.runSpec` 跳过隐藏的面板，这里同样不数）。
 * `canvases` 的 objects 须是现值（激活画布取 `doc.objects`，不取 `canvases[]` 里的旧快照）。
 */
export function passedFigures(
  canvases: ReadonlyArray<{ id: string; objects: readonly CanvasObject[] }>,
  issues: readonly ValidationIssue[],
  scope: ProblemScope,
  figureId: string | null,
  activeCanvasId: string | null,
): PassedFigure[] {
  const withIssues = new Set<string>()
  for (const i of issues) if (i.objectRef.objectId) withIssues.add(i.objectRef.objectId)
  const out: PassedFigure[] = []
  for (const c of canvases) {
    if (scope === 'canvas' && c.id !== activeCanvasId) continue
    for (const o of c.objects) {
      if (o.type !== 'panel' || o.hidden || withIssues.has(o.id)) continue
      if (scope === 'figure' && figureId && o.id !== figureId) continue
      out.push({ objectId: o.id, canvasId: c.id, name: o.name ?? o.fileId })
    }
  }
  return out
}
