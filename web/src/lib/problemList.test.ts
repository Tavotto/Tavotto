/**
 * 问题面板呈现层的看护（审计 T09）：范围、聚合、游标——三件事全是纯函数。
 */
import { describe, expect, it } from 'vitest'
import { msg } from '@/i18n'
import {
  cursorFor,
  cursorView,
  drillIssues,
  drillKey,
  drillKeysOf,
  drillOf,
  effectiveScope,
  flattenGroups,
  groupIssues,
  issuesInScope,
  itemKeyOf,
  itemsOf,
  passedFigures,
  problemContextKey,
  splitByTier,
  tierOf,
  tierOfItemKey,
  WHOLE,
} from './problemList'
import type { SubplotPart } from './subplotParts'
import type { Severity } from './profile'
import type { ValidationIssue } from './validation'

const issue = (
  id: string,
  rule: string,
  severity: Severity,
  objectId: string | null,
  gid: string | null = null,
): ValidationIssue => ({
  issueId: id,
  ruleCode: rule,
  severity,
  context: 'document',
  objectRef: { documentId: 'd', canvasId: 'c1', objectId, gid },
  subject: { kind: gid ? 'element' : objectId ? 'object' : 'page' },
  propertyPath: null,
  message: msg('x'),
  technicalDetails: {},
  fixKind: 'none',
})

const A1 = issue('a1', 'font-too-small', 'warn', 'p1', 'g1')
const A2 = issue('a2', 'font-too-small', 'warn', 'p1', 'g2')
const A3 = issue('a3', 'font-too-small', 'warn', 'p2', 'g1')
const B1 = issue('b1', 'font-below-absolute-floor', 'error', 'p2', 'g3')
const PAGE = issue('pg', 'page-width', 'warn', null)
const SUGG = issue('s1', 'palette-line-markers', 'suggestion', 'p1', 'g9')

describe('范围', () => {
  it('没选过 + 有当前图 = 看当前图；没有当前图 = 整份排版，选过也一样', () => {
    expect(effectiveScope(null, 'p1')).toBe('figure')
    expect(effectiveScope(null, null)).toBe('document')
    expect(effectiveScope('figure', null)).toBe('document')
    expect(effectiveScope('document', 'p1')).toBe('document')
  })

  it('「当前图」= 主语是这个面板的那些；页面级问题不属于任何一张图', () => {
    const all = [A1, A2, A3, B1, PAGE]
    expect(issuesInScope(all, 'figure', 'p1').map((i) => i.issueId)).toEqual(['a1', 'a2'])
    expect(issuesInScope(all, 'figure', 'p2').map((i) => i.issueId)).toEqual(['a3', 'b1'])
    expect(issuesInScope(all, 'document', 'p1')).toHaveLength(5)
    // 「当前画布」：按激活画布裁；没有当前图时也能选（导出整块画布落在这一档）
    expect(effectiveScope('canvas', null)).toBe('canvas')
    expect(effectiveScope('canvas', 'p1')).toBe('canvas')
    const inCanvas = [
      { issueId: 'x1', objectRef: { canvasId: 'cA', objectId: 'p1', gid: null } },
      { issueId: 'x2', objectRef: { canvasId: 'cB', objectId: 'p9', gid: null } },
    ] as unknown as ValidationIssue[]
    expect(issuesInScope(inCanvas, 'canvas', null, 'cA').map((i) => i.issueId)).toEqual(['x1'])
    expect(issuesInScope(inCanvas, 'canvas', 'p1', 'cB').map((i) => i.issueId)).toEqual(['x2'])
    // 现场键随激活画布变：换了画布，卡片与游标就过期
    const k = (canvasId: string) => problemContextKey({ loadSeq: 1, scope: 'canvas', figureId: null, canvasId, view: 'figure' })
    expect(k('cA')).not.toBe(k('cB'))
  })
})

describe('聚合', () => {
  it('同一条规则合成一组，组按最高等级排（阻断在前），受影响对象按（对象, 元素）数', () => {
    const groups = groupIssues([A1, A2, A3, SUGG, B1])
    expect(groups.map((g) => g.ruleCode)).toEqual([
      'font-below-absolute-floor',
      'font-too-small',
      'palette-line-markers',
    ])
    const a = groups[1]
    expect(a.issues.map((i) => i.issueId)).toEqual(['a1', 'a2', 'a3'])
    expect(a.objects).toBe(3)
    expect(a.severity).toBe('warn')
  })

  it('同一个对象同一个元素被同一条规则报两次，只算一个对象', () => {
    const dup = { ...A1, issueId: 'a1-dup' }
    expect(groupIssues([A1, dup])[0].objects).toBe(1)
  })

  it('展开顺序 = 组顺序 × 组内顺序', () => {
    expect(flattenGroups(groupIssues([A1, B1, A2])).map((i) => i.issueId)).toEqual(['b1', 'a1', 'a2'])
  })
})

describe('游标', () => {
  const groups = groupIssues([A1, A2, A3, B1])
  // 展开顺序：b1 | a1 a2 a3

  it('给一条问题造游标：记同组下标与展开下标；不在清单里回 null', () => {
    expect(cursorFor(groups, 'a2')).toEqual({
      issueId: 'a2',
      ruleCode: 'font-too-small',
      index: 1,
      flatIndex: 2,
    })
    expect(cursorFor(groups, 'nope')).toBeNull()
  })

  it('那条还在：位置是 1-based，上一条 / 下一条是展开顺序里的邻居', () => {
    const v = cursorView(groups, cursorFor(groups, 'a1'))
    expect(v.current?.issueId).toBe('a1')
    expect(v.position).toBe(2)
    expect(v.total).toBe(4)
    expect(v.prev?.issueId).toBe('b1')
    expect(v.next?.issueId).toBe('a2')
  })

  it('末尾那条没有下一项，开头那条没有上一项', () => {
    expect(cursorView(groups, cursorFor(groups, 'a3')).next).toBeNull()
    expect(cursorView(groups, cursorFor(groups, 'b1')).prev).toBeNull()
  })

  it('那条修好消失了：「下一项」= 同组同位置顶上来的那条，不跳回开头', () => {
    const cursor = cursorFor(groups, 'a1')!
    const after = groupIssues([A2, A3, B1]) // a1 修好了
    const v = cursorView(after, cursor)
    expect(v.current).toBeNull()
    expect(v.position).toBe(0)
    expect(v.total).toBe(3)
    expect(v.next?.issueId).toBe('a2')
    expect(v.prev?.issueId).toBe('b1')
  })

  it('那条消失且同组也空了：「下一项」= 展开顺序里原位置上的那条', () => {
    const cursor = cursorFor(groups, 'b1')! // flatIndex 0
    const after = groupIssues([A1, A2, A3])
    const v = cursorView(after, cursor)
    expect(v.next?.issueId).toBe('a1')
    expect(v.prev).toBeNull()
  })

  it('最后一条消失、同组也空了：夹到新清单的末尾，不越界', () => {
    const cursor = cursorFor(groups, 'a3')! // flatIndex 3
    const after = groupIssues([B1])
    const v = cursorView(after, cursor)
    expect(v.next?.issueId).toBe('b1')
    expect(v.prev).toBeNull()
  })

  it('没有游标 / 清单空了：什么都不指', () => {
    expect(cursorView(groups, null)).toMatchObject({ current: null, next: null, prev: null, total: 4 })
    expect(cursorView([], cursorFor(groups, 'a1'))).toMatchObject({ current: null, next: null, total: 0 })
  })
})

/* --------------------------- 卡片（2026-09-28） --------------------------- */

const part = (key: string, order: number, tag: string | null): SubplotPart => ({
  key,
  order,
  tag,
  label: `子图 ${order + 1}`,
  bbox: [0, 0, 1, 1],
})
const inPart = (i: ValidationIssue, p: SubplotPart): ValidationIssue => ({
  ...i,
  subject: { ...i.subject, part: p },
})
const PA = part('axes_0', 0, '(a)')
const PB = part('axes_2', 1, '(b)')
// p1 是一张组图：两条在 (b)、一条在 (a)、一条整图级（位图分辨率这类，不落在任何子图里）
const G1 = inPart(issue('g1', 'font-too-small', 'warn', 'p1', 'axes_2.t0'), PB)
const G3 = inPart(issue('g3', 'line-width-off-preset', 'warn', 'p1', 'axes_0'), PA)
const G4 = issue('g4', 'raster-dpi', 'warn', 'p1')
const NV = issue('nv', 'panel-text-not-verifiable', 'not_verifiable', 'p3')

describe('分级（检查面板第 1 期）', () => {
  it('error → 需要处理；warn + suggestion → 建议；not_verifiable → 无法自动检查', () => {
    expect(tierOf(B1)).toBe('needs')
    expect(tierOf(A1)).toBe('suggest')
    expect(tierOf(SUGG)).toBe('suggest')
    expect(tierOf(NV)).toBe('unverifiable')
    const t = splitByTier([A1, B1, SUGG, NV, PAGE])
    expect(t.needs.map((i) => i.issueId)).toEqual(['b1'])
    expect(t.suggest.map((i) => i.issueId)).toEqual(['a1', 's1', 'pg'])
    expect(t.unverifiable.map((i) => i.issueId)).toEqual(['nv'])
  })

  it('「建议」「无法自动检查」各是一块（tier:*），它的清单就是该档的全部问题', () => {
    const all = [A1, B1, SUGG, NV, G1]
    expect(drillIssues(all, { kind: 'tier', key: 'suggest' }).map((i) => i.issueId)).toEqual(['a1', 's1', 'g1'])
    expect(drillIssues(all, { kind: 'tier', key: 'unverifiable' }).map((i) => i.issueId)).toEqual(['nv'])
    expect(drillKey({ kind: 'tier', key: 'suggest' })).toBe('tier:suggest')
  })
})

/** 夹具里 warn 的那些按 error 用 */
const asError = (i: ValidationIssue): ValidationIssue => ({ ...i, severity: 'error' })

describe('条目行（一行 = 一条规则在一张图 / 一个子图上的问题组）', () => {
  it('按图：图按首次出现，图内整图级在前、子图按阅读顺序；页面级问题单独一行', () => {
    const items = itemsOf([G1, G3, A3, G4, PAGE], 'figure')
    expect(items.map((it) => [it.ruleCode, it.objectId, it.part?.key ?? WHOLE])).toEqual([
      ['raster-dpi', 'p1', WHOLE],
      ['line-width-off-preset', 'p1', 'axes_0'],
      ['font-too-small', 'p1', 'axes_2'],
      ['font-too-small', 'p2', WHOLE],
      ['page-width', null, WHOLE],
    ])
  })

  it('同一规则同一张图同一子图的多条问题合成一行，行里保持原顺序', () => {
    const [it, ...rest] = itemsOf([G1, { ...G1, issueId: 'g1b' }], 'figure')
    expect(rest).toEqual([])
    expect(it.issues.map((i) => i.issueId)).toEqual(['g1', 'g1b'])
    expect(it.key).toBe('suggest|font-too-small|p1|axes_2')
  })

  it('不同分级不会并进同一行（键以分级打头）', () => {
    const items = itemsOf([G1, asError(G1)], 'figure')
    expect(items.map((it) => it.tier).sort()).toEqual(['needs', 'suggest'])
    for (const it of items) expect(tierOfItemKey(it.key)).toBe(it.tier)
  })

  it('按类别：阻断在前、同级项数多的在前；目录里没有的规则落「其他」', () => {
    const odd = issue('z', 'font-something-new', 'warn', 'p1')
    const items = itemsOf([odd, G3, G1, A1, A2], 'category')
    expect(items.map((it) => it.category)).toEqual(['text', 'text', 'lines', 'other'])
    // 文字类里整图级的（a1 a2）一行、axes_2 子图的（g1）一行，次序照首次出现
    expect(items.slice(0, 2).map((it) => it.issues.map((i) => i.issueId))).toEqual([['g1'], ['a1', 'a2']])
  })

  it('定位 / 游标走到一条问题时点名它所在的那一行：drillOf = item:<键>', () => {
    expect(drillOf(G1)).toEqual({ kind: 'item', key: itemKeyOf(G1) })
    expect(drillKeysOf(G1)).toEqual([`item:${itemKeyOf(G1)}`])
    expect(drillIssues([G1, G3], drillOf(G1)).map((i) => i.issueId)).toEqual(['g1'])
  })
})

describe('已通过（检查面板第 2 期）', () => {
  const panel = (id: string, extra: object = {}) => ({ id, type: 'panel', fileId: `${id}.pdf`, ...extra }) as never
  const canvases = [
    { id: 'c1', objects: [panel('a'), panel('b', { name: '图 B' }), panel('h', { hidden: true }), { id: 't', type: 'text' } as never] },
    { id: 'c2', objects: [panel('c')] },
  ]
  const issues = [issue('1', 'font-below-absolute-floor', 'error', 'a'), issue('2', 'page-aspect', 'warn', null)]

  it('各档都没有问题的图才算：有建议 / 无法核验的也不算；隐藏的面板与非面板对象不数；名字取面板名，没有就取文件名', () => {
    expect(passedFigures(canvases, issues, 'document', null, 'c1')).toEqual([
      { objectId: 'b', canvasId: 'c1', name: '图 B' },
      { objectId: 'c', canvasId: 'c2', name: 'c.pdf' },
    ])
    const soft = [...issues, issue('3', 'x', 'suggestion', 'b'), issue('4', 'y', 'not_verifiable', 'c')]
    expect(passedFigures(canvases, soft, 'document', null, 'c1')).toEqual([])
  })

  it('按范围裁：当前画布只数激活的那张，当前图只数那一张；页面级问题不让任何图落选', () => {
    expect(passedFigures(canvases, issues, 'canvas', null, 'c1').map((f) => f.objectId)).toEqual(['b'])
    expect(passedFigures(canvases, issues, 'canvas', null, 'c2').map((f) => f.objectId)).toEqual(['c'])
    expect(passedFigures(canvases, issues, 'figure', 'c', 'c1').map((f) => f.objectId)).toEqual(['c'])
    expect(passedFigures(canvases, issues, 'figure', 'a', 'c1')).toEqual([])
  })
})
