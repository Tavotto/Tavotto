/**
 * 统一检查服务的**判据**看护（ADR 0030）。
 *
 * 这一层不重复求值器的用例（那是 `preflight.golden.test.ts` 与
 * `tests/test_preflight.py` 的事）。这里盯的是求值结果**接成可定位问题**
 * 之后必须成立的性质：画布维度在不在、逐条命中说的是不是自己的数字、
 * 指纹稳不稳、导出上下文合不合得起来、检查有没有偷偷改文档。
 */
import { describe, expect, it } from 'vitest'
import goldenVectors from '../../../tests/golden/preflight_vectors.json'
import { loadProfile } from './profile'
import { buildOriginalSpec, buildProofPayload, buildSpec, runSpec, type PreflightSpec } from './preflight'
import {
  appliesToOriginal,
  canvasInput,
  exportContextIssues,
  fingerprintOf,
  filterIssues,
  knownRuleCodes,
  ruleDomain,
  mergeExportIssues,
  ruleEntry,
  summarizeIssues,
  rawIssuesForObject,
  summaryFor,
  validateCanvas,
  validateOriginal,
  validateProject,
} from './validation'
import type { CanvasData, FigureDocument, PanelObject } from '@/types/document'
import { fixRoute } from './issueFix'
import { formatMessage } from '@/i18n'

const profile = loadProfile()

const manifestWith = (fields: { gid: string; role: string; label: string; pt: number }[]) => ({
  stem: 'Fig1',
  size_mm: [80, 60] as [number, number],
  elements: fields.map((f) => ({
    gid: f.gid,
    role: f.role,
    label: f.label,
    bbox: [0.1, 0.1, 0.5, 0.1] as [number, number, number, number],
    draggable: false,
    editable: [{ prop: 'fontsize', type: 'number', value: f.pt }],
  })),
})

const panel = (over: Partial<PanelObject> = {}): PanelObject => ({
  id: 'p1',
  type: 'panel',
  fileId: 'Fig1.pdf',
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x: 0,
  y: 0,
  w: 80,
  h: 60,
  script: 'fig1.py',
  ...over,
})

const docWith = (objects: FigureDocument['objects']): FigureDocument => ({
  schema: 2,
  name: '画布 1',
  page: { w: 80, h: 60 },
  objects,
  guides: [],
})

/** 渲染态：把一份 manifest 直接挂到那个变体上（不经 store，纯计算） */
const renderFor = (p: PanelObject, manifest: unknown) => ({
  byKey: { [`${p.fileId} ${JSON.stringify(p.overrides)}`]: { manifest } as never },
  latest: { [p.fileId]: `${p.fileId} ${JSON.stringify(p.overrides)}` },
})

const assets = { 'Fig1.pdf': { id: 'Fig1.pdf', mtime: 1 } as never }

function runOne(doc: FigureDocument, render: ReturnType<typeof renderFor>, canvasId = 'c1') {
  return validateCanvas(
    { canvasId, canvasName: '画布 1', doc, profile },
    'doc-1',
    assets,
    render,
  )
}

describe('规则目录与求值器不许分叉', () => {
  it('golden vectors 里出现过的每个 rule code 都在目录里登记了', () => {
    const cases = (goldenVectors as { cases: { expected: { id: string }[] }[] }).cases
    const emitted = new Set(cases.flatMap((c) => c.expected.map((e) => e.id)))
    expect(emitted.size).toBeGreaterThan(10)
    const known = new Set(knownRuleCodes())
    const missing = [...emitted].filter((id) => !known.has(id)).sort()
    expect(missing, `这些 code 求值器会发但目录里没有：${missing.join(', ')}`).toEqual([])
  })

  it('目录里每条规则都带「科学表达 / 图片规范」性质，且科学表达恰为约定的 16 条', () => {
    const codes = knownRuleCodes()
    const missing = codes.filter((c) => ruleDomain(c) !== 'science' && ruleDomain(c) !== 'spec')
    expect(missing, `这些规则缺 domain：${missing.join(', ')}`).toEqual([])
    expect(codes.filter((c) => ruleDomain(c) === 'science')).toHaveLength(16)
    expect(codes).toHaveLength(59)
    expect(ruleDomain('zzz-brand-new-rule')).toBeNull()
  })

  it('目录里没登记的 code 按 document / 不可修复 / 「其他」类处理，绝不猜', () => {
    expect(ruleEntry('zzz-brand-new-rule')).toEqual({ category: 'other', context: 'document', fix: 'none' })
    // 名字里带 font 也不许被猜进「文字」类
    expect(ruleEntry('font-zzz-new').category).toBe('other')
  })

  it('聚合投影原样留着——proof report 与 MCP 认的是它', () => {
    const p = panel()
    const doc = docWith([p])
    const render = renderFor(
      p,
      manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 }]),
    )
    const result = runOne(doc, render)
    // **同一份输入，同一个求值器**：这条比的不是判据对不对（那是 golden
    // vectors 的事），而是接管这一层有没有偷偷改写 / 丢弃聚合项
    const direct = runSpec(buildSpec(doc, assets, render) as PreflightSpec, profile)
    expect(result.raw).toEqual(direct)
    expect(result.raw.length).toBeGreaterThan(0)
  })
})

describe('逐条命中：一行一个真实对象，各说自己的数字', () => {
  const p = panel()
  const doc = docWith([p])
  const render = renderFor(
    p,
    manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 },
      { gid: 'axes_0.yticks', role: 'ticks', label: 'Y 刻度文字', pt: 7 },
      { gid: 'axes_0.title', role: 'title', label: '标题 “甲”', pt: 7.5 },
    ]),
  )

  it('三个过小的元素摊成三行，而不是一行说三遍', () => {
    const small = runOne(doc, render).issues.filter((i) => i.ruleCode === 'font-below-absolute-floor')
    expect(small).toHaveLength(3)
    expect(small.map((i) => i.objectRef.gid).sort()).toEqual([
      'axes_0.title',
      'axes_0.xticks',
      'axes_0.yticks',
    ])
  })

  it('每一行带的是**它自己**的当前值，不是最糟那一次的', () => {
    const byGid = new Map(
      runOne(doc, render)
        .issues.filter((i) => i.ruleCode === 'font-below-absolute-floor')
        .map((i) => [i.objectRef.gid, i.technicalDetails.effective_pt]),
    )
    expect(byGid.get('axes_0.xticks')).toBe(6)
    expect(byGid.get('axes_0.yticks')).toBe(7)
    expect(byGid.get('axes_0.title')).toBe(7.5)
  })

  it('主语带着引擎给的可读标签与角色，不带 gid', () => {
    const one = runOne(doc, render).issues.find((i) => i.objectRef.gid === 'axes_0.xticks')!
    expect(one.subject.kind).toBe('element')
    expect(one.subject.elementLabel).toBe('X 刻度文字')
    expect(one.subject.elementRole).toBe('ticks')
    // 文案里的参数不许夹带 gid（技术详情另说）
    expect(JSON.stringify(one.message.values ?? {})).not.toContain('axes_0')
  })

  it('gid 在 manifest 里查不到时**不拿 gid 顶替可读标签**', () => {
    // 真实存在的形状：`tick-label-count` 报的 gid 是**轴前缀**（`axes_0.xaxis`），
    // 它根本不是一个元素。拿它当"人话主语"就等于把内部标识说给用户听
    const many = manifestWith(
      Array.from({ length: 40 }, (_, i) => ({
        gid: `axes_0.xaxis_${i}`,
        role: 'ticklabel',
        label: `刻度 ${i}`,
        pt: 10,
      })),
    )
    const one = runOne(doc, renderFor(p, many)).issues.find(
      (i) => i.ruleCode === 'tick-label-count',
    )!
    expect(one.objectRef.gid).toContain('axes_0.xaxis')
    expect(one.subject.elementLabel).toBeUndefined()
    expect(one.subject.elementRole).toBeUndefined()
  })

  it('命中的属性名进 propertyPath——定位靠它落到字段上', () => {
    const one = runOne(doc, render).issues.find((i) => i.objectRef.gid === 'axes_0.title')!
    expect(one.propertyPath).toBe('fontsize')
  })

  it('聚合项与逐条命中说的是同一批对象（两者不许分叉）', () => {
    const result = runOne(doc, render)
    for (const item of result.raw) {
      const mine = result.issues.filter((i) => i.ruleCode === item.id)
      const gids = new Set(mine.map((i) => i.objectRef.gid).filter(Boolean))
      const objs = new Set(mine.map((i) => i.objectRef.objectId).filter(Boolean))
      expect([...gids].sort()).toEqual([...item.gids].sort())
      if (item.objectIds.length) expect([...objs].sort()).toEqual([...item.objectIds].sort())
    }
  })
})

describe('一次交上来多个对象时逐个入账', () => {
  it('两个对象同时越界 = 两条问题，各指一个对象', () => {
    const a = panel({ id: 'p1', x: -50 })
    const b = panel({ id: 'p2', x: 200 })
    const doc = docWith([a, b])
    const out = runOne(doc, renderFor(a, manifestWith([]))).issues.filter(
      (i) => i.ruleCode === 'out-of-page',
    )
    expect(out).toHaveLength(2)
    expect(out.map((i) => i.objectRef.objectId).sort()).toEqual(['p1', 'p2'])
  })
})

describe('单图编辑没有页面：画布摆放类规则不判', () => {
  const big = () => panel({ id: 'big', nativeW: 177.8, nativeH: 100, w: 177.8, h: 100 })
  const placement = ['out-of-page', 'outside-margin', 'overlap']

  it('一张图比文档页面大：没有 out-of-page / outside-margin（issues 与 raw 都没有）', () => {
    const p = big()
    const doc = { ...docWith([p]), page: { w: 150, h: 100, margin: 5 } }
    const r = runOne(doc, renderFor(p, manifestWith([])))
    for (const code of placement) {
      expect(r.issues.some((i) => i.ruleCode === code)).toBe(false)
      expect(r.raw.some((i) => i.id === code)).toBe(false)
    }
  })

  it('同样的图加上第二张（排版）：越界照常报', () => {
    const p = big()
    const q = panel({ id: 'q', x: 0, y: 0 })
    const doc = { ...docWith([p, q]), page: { w: 150, h: 100 } }
    const r = runOne(doc, renderFor(p, manifestWith([])))
    expect(r.issues.filter((i) => i.ruleCode === 'out-of-page').map((i) => i.objectRef.objectId)).toContain('big')
  })

  it('隐藏的图也计一张：仍是单图编辑，不判摆放', () => {
    const p = { ...big(), hidden: true }
    const doc = { ...docWith([p]), page: { w: 150, h: 100 } }
    expect(runOne(doc, renderFor(p, manifestWith([]))).issues.some((i) => i.ruleCode === 'out-of-page')).toBe(false)
  })
})

describe('画布维度（改造前缺的那一维）', () => {
  it('每条问题都说得出自己在哪张画布上', () => {
    const p = panel()
    const render = renderFor(p, manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 },
    ]))
    const canvases: CanvasData[] = [
      { id: 'c1', name: '画布 1', page: { w: 80, h: 60 }, objects: [p], guides: [] },
      { id: 'c2', name: '画布 2', page: { w: 80, h: 60 }, objects: [p], guides: [] },
    ]
    const results = validateProject({
      documentId: 'doc-1',
      canvases: canvases.map((c) => canvasInput(c, docWith(c.objects), profile)),
      assets,
      render,
    })
    expect(results.map((r) => r.canvasId)).toEqual(['c1', 'c2'])
    for (const r of results) {
      expect(r.issues.length).toBeGreaterThan(0)
      for (const i of r.issues) expect(i.objectRef.canvasId).toBe(r.canvasId)
    }
    // 同一个对象在两张画布上 = 两条不同的问题，指纹不能撞
    const a = results[0].issues[0].issueId
    const b = results[1].issues[0].issueId
    expect(a).not.toBe(b)
  })
})

describe('指纹', () => {
  it('值变了指纹不变——UI 拿它当 key，不该重建整行', () => {
    const p = panel()
    const doc = docWith([p])
    const before = runOne(doc, renderFor(p, manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 },
    ])))
    const after = runOne(doc, renderFor(p, manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7 },
    ])))
    const pick = (r: typeof before) =>
      r.issues.find((i) => i.ruleCode === 'font-below-absolute-floor')!
    expect(pick(after).issueId).toBe(pick(before).issueId)
    expect(pick(after).technicalDetails.effective_pt).not.toBe(
      pick(before).technicalDetails.effective_pt,
    )
  })

  it('规则 / 画布 / 对象 / 元素 / 属性五维各自参与', () => {
    const base = { documentId: 'd', canvasId: 'c', objectId: 'o', gid: 'g' }
    const f = fingerprintOf('rule-a', base, 'p')
    expect(f).not.toBe(fingerprintOf('rule-b', base, 'p'))
    expect(f).not.toBe(fingerprintOf('rule-a', { ...base, canvasId: 'c2' }, 'p'))
    expect(f).not.toBe(fingerprintOf('rule-a', { ...base, objectId: 'o2' }, 'p'))
    expect(f).not.toBe(fingerprintOf('rule-a', { ...base, gid: 'g2' }, 'p'))
    expect(f).not.toBe(fingerprintOf('rule-a', base, 'p2'))
  })
})

describe('检查不修改文档', () => {
  it('冻起来的文档照样查得动（一个字节都没写）', () => {
    const p = Object.freeze(panel()) as PanelObject
    const doc = Object.freeze(docWith(Object.freeze([p]) as never)) as FigureDocument
    Object.freeze(doc.page)
    const result = runOne(doc, renderFor(p, manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 },
    ])))
    expect(result.issues.length).toBeGreaterThan(0)
  })
})

describe('导出上下文', () => {
  const ref = { documentId: 'd', canvasId: 'c1' }

  it('PPI 够就一条都不发', () => {
    expect(
      exportContextIssues({ formats: ['png'], dpi: profile.min_raster_dpi }, profile, ref),
    ).toEqual([])
  })

  it('PPI 不够时发一条，主语是这次导出请求（没有对象）', () => {
    const [issue] = exportContextIssues(
      { formats: ['png'], dpi: profile.min_raster_dpi - 1 },
      profile,
      ref,
    )
    expect(issue.ruleCode).toBe('raster-dpi')
    expect(issue.context).toBe('export')
    expect(issue.objectRef.objectId).toBeNull()
    expect(issue.message.key).toBe('preflight.exportRasterDpi')
    // 与 MCP 那条同源：同一个 rule code 才能共用规范里的 severity 表
    expect(issue.severity).toBe(profile.severity['raster-dpi'] ?? 'warn')
  })

  it('只有位图格式才判——纯 PDF 导出不该被 PPI 拦住', () => {
    expect(exportContextIssues({ formats: ['pdf'], dpi: 1 }, profile, ref)).toEqual([])
  })

  it('与文档问题按指纹去重，且文档那条说了算', () => {
    const docIssue = exportContextIssues({ formats: ['png'], dpi: 1 }, profile, ref)
    const merged = mergeExportIssues(docIssue, docIssue)
    expect(merged).toHaveLength(1)
    expect(merged[0]).toBe(docIssue[0])
  })
})

describe('汇总与筛选', () => {
  it('「还没查」不许当成「没问题」', () => {
    const notYet = summarizeIssues([], { ready: false, failed: false })
    expect(notYet.total).toBe(0)
    expect(notYet.ready).toBe(false)
    const passed = summarizeIssues([], { ready: true, failed: false })
    expect(passed.ready).toBe(true)
  })

  it('组装摘要时 ready / failed 原样透传，不许在路上被写死', () => {
    // 导出对话框读的就是这两位：写死成 true 的话，防抖那 250ms 里它会先说
    // 一句「检查通过」——那是这套服务能犯的最坏的错
    expect(summaryFor([], { ready: false, failed: false }).ready).toBe(false)
    expect(summaryFor([], { ready: true, failed: true }).failed).toBe(true)
    expect(summaryFor([], { ready: true, failed: false }).ready).toBe(true)
  })

  it('筛选按等级 / 画布 / 规则各自生效', () => {
    const p = panel()
    const doc = docWith([p])
    const all = runOne(doc, renderFor(p, manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 },
    ]))).issues
    expect(filterIssues(all, { canvasId: 'nope' })).toEqual([])
    expect(filterIssues(all, { canvasId: 'c1' })).toEqual(all)
    expect(filterIssues(all, { ruleCode: 'font-below-absolute-floor' }).length).toBeGreaterThan(0)
    expect(filterIssues(all, { severities: [] })).toEqual(all)
  })
})

describe('摘要按导出目标取范围（审计 T33）', () => {
  it('给了 objectId 就只算那个对象的；页面级问题（没有对象）不算', () => {
    const p1 = panel()
    const p2 = panel({ id: 'p2', fileId: 'Fig2.pdf' })
    const doc = docWith([p1, p2])
    doc.page = { w: 80, h: 40 } // 页面比例一条 warn（页面级，objectId 为 null）
    const render = {
      byKey: {
        ...renderFor(p1, manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7.5 }])).byKey,
        ...renderFor(p2, manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7.5 }])).byKey,
      },
      latest: { 'Fig1.pdf': `Fig1.pdf []`, 'Fig2.pdf': `Fig2.pdf []` },
    }
    const all = validateCanvas(
      { canvasId: 'c1', canvasName: '画布 1', doc, profile },
      'doc-1',
      { ...assets, 'Fig2.pdf': { id: 'Fig2.pdf', mtime: 1 } as never },
      render,
    ).issues
    expect(all.some((i) => i.objectRef.objectId === null), '夹具里得有一条页面级问题').toBe(true)
    // 7.5pt 低于绝对下限（默认规范两档同值时只报下面那条，ADR 0029）：每张图各 n 条阻断
    const perPanel = all.filter((i) => i.severity === 'error' && i.objectRef.objectId === 'p1').length
    expect(perPanel).toBeGreaterThan(0)

    const whole = summaryFor(all, { canvasId: 'c1', ready: true, failed: false })
    const mine = summaryFor(all, { canvasId: 'c1', objectId: 'p1', ready: true, failed: false })
    expect(whole.counts.error).toBe(perPanel * 2)
    // 夹具两张图都探出 80 × 40 的页面（out-of-page）：那是画布摆放类，按原图不算（FLAG-B1）
    const perPanelOriginal = all.filter(
      (i) => i.severity === 'error' && i.objectRef.objectId === 'p1' && appliesToOriginal(i.ruleCode),
    ).length
    expect(perPanelOriginal).toBeGreaterThan(0)
    expect(mine.counts.error, '别的图的阻断项、画布摆放类阻断项都不算').toBe(perPanelOriginal)
    expect(mine.issues.every((i) => i.objectRef.objectId === 'p1')).toBe(true)
    expect(
      mine.issues.some((i) => i.objectRef.objectId === null),
      '页面级问题不算进按原图导出',
    ).toBe(false)
    expect(whole.issues.some((i) => i.objectRef.objectId === null)).toBe(true)
    // 导出上下文那条（没有对象）仍然算：它说的是这次请求本身
    const withExtra = summaryFor(all, {
      canvasId: 'c1',
      objectId: 'p1',
      extra: whole.issues.slice(0, 1).map((i) => ({ ...i, issueId: 'extra-1', context: 'export' as const })),
      ready: true,
      failed: false,
    })
    expect(withExtra.total).toBe(mine.total + 1)
  })

  it('聚合投影按对象裁同一刀：命中了它的条目留下，页面级不算', () => {
    const p1 = panel()
    const p2 = panel({ id: 'p2', fileId: 'Fig2.pdf' })
    const doc = docWith([p1, p2])
    doc.page = { w: 80, h: 40 }
    const render = {
      byKey: {
        ...renderFor(p1, manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7.5 }])).byKey,
        ...renderFor(p2, manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7.5 }])).byKey,
      },
      latest: { 'Fig1.pdf': `Fig1.pdf []`, 'Fig2.pdf': `Fig2.pdf []` },
    }
    const raw = validateCanvas(
      { canvasId: 'c1', canvasName: '画布 1', doc, profile },
      'doc-1',
      { ...assets, 'Fig2.pdf': { id: 'Fig2.pdf', mtime: 1 } as never },
      render,
    ).raw
    expect(raw.some((i) => i.objectIds.length === 0)).toBe(true)
    const shared = raw.find((i) => i.objectIds.includes('p1') && i.objectIds.includes('p2'))
    expect(shared, '夹具里得有一条两张图都命中的聚合项').toBeTruthy()
    const mine = rawIssuesForObject(raw, 'p1')
    expect(mine.length).toBeGreaterThan(0)
    // 投影到这一个对象身上：别的图的对象 / gid / 命中都不带
    expect(mine.every((i) => i.objectIds.length === 1 && i.objectIds[0] === 'p1')).toBe(true)
    expect(mine.every((i) => i.occurrences.every((o) => o.objectId === 'p1'))).toBe(true)
    expect(mine.every((i) => i.gids.every((g) => g === 'axes_0.xticks'))).toBe(true)
    expect(rawIssuesForObject(raw, 'nope')).toEqual([])
  })

  /**
   * **裁完的报告里，数必须是这张图的数**（评审 P1）。
   *
   * 聚合项的 `message` / `detail` 属于**全画布最糟那一次**，而
   * `buildProofPayload()` 序列化的正是这两个字段（不是 occurrences）。同一条规则
   * 命中两个面板、别的面板更糟时，按原图导出的样式检查报告会把别人的测量值记到
   * 选中的那张图头上——目标自己 7 pt，报告里写成 4 pt。
   */
  /*
   * 夹具里**三个数各司其职**：p1 自己有两条命中（7 pt 与 5 pt），p2 一条（4 pt）。
   *   4 = 全画布最糟 → 聚合项那份（缺陷把它记到了 p1 头上）
   *   7 = p1 的第一条命中 → 只挑「第一条」的写法会停在这儿
   *   5 = p1 自己最糟的那条 → 唯一正确的答案
   * 少了任何一个数，实现写错都还能有一半用例是绿的。
   */
  const twoPanelsWithDifferentSizes = () => {
    const p1 = panel()
    const p2 = panel({ id: 'p2', fileId: 'Fig2.pdf' })
    const doc = docWith([p1, p2])
    doc.page = { w: 80, h: 40 }
    const render = {
      byKey: {
        ...renderFor(
          p1,
          manifestWith([
            { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7 },
            { gid: 'axes_0.yticks', role: 'ticks', label: 'Y 刻度文字', pt: 5 },
          ]),
        ).byKey,
        ...renderFor(p2, manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 4 }])).byKey,
      },
      latest: { 'Fig1.pdf': `Fig1.pdf []`, 'Fig2.pdf': `Fig2.pdf []` },
    }
    return validateCanvas(
      { canvasId: 'c1', canvasName: '画布 1', doc, profile },
      'doc-1',
      { ...assets, 'Fig2.pdf': { id: 'Fig2.pdf', mtime: 1 } as never },
      render,
    ).raw
  }

  it('裁完之后 message / detail 重算成这张图自己最糟的那条，不再挂别人的测量值', () => {
    const raw = twoPanelsWithDifferentSizes()
    const agg = raw.find((i) => i.id === 'font-below-absolute-floor')!
    // 前提：聚合项属于**全画布最糟的那次**（p2 的 4 pt）。这一条不成立的话，
    // 下面的断言即使实现写错也会绿
    expect(agg.objectIds).toEqual(['p1', 'p2'])
    expect(agg.detail).toMatchObject({ effective_pt: 4 })
    expect(agg.message.values).toMatchObject({ effective: '4.00' })

    const mine = rawIssuesForObject(raw, 'p1').find((i) => i.id === 'font-below-absolute-floor')!
    expect(mine.occurrences.map((o) => o.detail.effective_pt)).toEqual([7, 5])
    expect(mine.detail).toMatchObject({ effective_pt: 5 })
    expect(mine.message.values).toMatchObject({ effective: '5.00' })
    const theirs = rawIssuesForObject(raw, 'p2').find((i) => i.id === 'font-below-absolute-floor')!
    expect(theirs.detail).toMatchObject({ effective_pt: 4 })
    expect(theirs.message.values).toMatchObject({ effective: '4.00' })
  })

  it('被顶掉过的那条命中也带着自己的排名（同一个 gid 命中两次）', () => {
    /*
     * `Sink` 对「同一个规则 + 对象 + 元素 + 字段」只留一条，带排名时最糟的那次
     * 顶掉先来的。顶掉之后**新造的那条也得带着 worse**——否则裁完重挑时它成了
     * 「没有排名」的一条，会被同一张图上更轻的那条顶走（这里就是 5 pt 让位给
     * 6 pt）。manifest 的 gid 来自另一个进程，求值器不该假设它一定唯一。
     */
    const p1 = panel()
    const doc = docWith([p1])
    const m = manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 7 },
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 5 },
      { gid: 'axes_0.yticks', role: 'ticks', label: 'Y 刻度文字', pt: 6 },
    ])
    const raw = runOne(doc, renderFor(p1, m)).raw
    const agg = raw.find((i) => i.id === 'font-below-absolute-floor')!
    // 前提：重复 gid 真的被并成了一条，且留下的是更糟的 5 pt
    expect(agg.occurrences.map((o) => o.detail.effective_pt)).toEqual([5, 6])
    const mine = rawIssuesForObject(raw, 'p1').find((i) => i.id === 'font-below-absolute-floor')!
    expect(mine.detail).toMatchObject({ effective_pt: 5 })
  })

  it('proof report 落盘的那两个字段就是裁完的值（报告认 message/detail，不认 occurrences）', () => {
    const raw = twoPanelsWithDifferentSizes()
    const doc = docWith([panel()])
    const report = buildProofPayload(
      doc,
      assets,
      rawIssuesForObject(raw, 'p1'),
      { dpi: 300, formats: ['pdf'], stem: 'Fig1' },
      profile,
    ) as { checks: { id: string; text: string; detail: Record<string, unknown> }[] }
    const check = report.checks.find((c) => c.id === 'font-below-absolute-floor')!
    expect(check.detail).toMatchObject({ effective_pt: 5 })
    expect(check.text).toContain('5.00')
    expect(check.text).not.toContain('4.00')
    expect(check.text).not.toContain('7.00')
  })
})

/**
 * **按原图导出时，画布摆放类规则不算**（QA 2026-09-24 FLAG-B1）。
 *
 * 主语：`out-of-page` / `outside-margin` / `overlap` 判的是**这个对象在画布页面上
 * 怎么摆**（`preflight._check_geometry` 只读 rect_mm 与页面），
 * 而原图范围导出的是那张图本身——页面盒 = 图幅，画布的 x/y/w/h 不进产物（SCI-06）。
 * 真机现场：177.8 mm 的图摆在 150 × 100 mm 画布上（x = −13.9），对话框写着「仅此图」
 * 却列出一条阻断「超出页面范围」，不勾知情确认就不能导出。
 *
 * 每个夹具先断言**画布范围下这条规则确实命中了 p1**——前提不成立的话，
 * 「原图范围下没有它」恒真。
 */
describe('原图范围不算画布摆放类规则（FLAG-B1）', () => {
  const clean = () => manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 6 }])
  const fixtures: { rule: string; build: () => FigureDocument }[] = [
    {
      rule: 'out-of-page',
      build: () => {
        const d = docWith([panel({ x: -13.9, y: 9.36, w: 177.8, h: 81.28, nativeW: 177.8, nativeH: 81.28 })])
        d.page = { w: 150, h: 100 }
        return d
      },
    },
    {
      rule: 'outside-margin',
      build: () => {
        const d = docWith([panel({ x: 2, y: 20, w: 60, h: 40 })])
        d.page = { w: 150, h: 100, margin: 5 }
        return d
      },
    },
    {
      rule: 'overlap',
      build: () => {
        const d = docWith([
          panel({ x: 10, y: 10, w: 60, h: 40 }),
          { ...panel({ id: 'p2', x: 30, y: 20, w: 60, h: 40 }) },
        ])
        d.page = { w: 150, h: 100 }
        return d
      },
    },
  ]

  // 单图编辑（画布上恰好一张图）不判摆放类规则：夹具再放一张隐藏的图，让它是排版、几何上不占位
  const inLayout = (d: FigureDocument): FigureDocument => {
    d.objects.push(panel({ id: 'pad', hidden: true }))
    return d
  }

  for (const { rule, build } of fixtures) {
    it(`${rule}：画布范围照报，原图范围（摘要与报告那份投影）都不算`, () => {
      const p1 = panel()
      const result = runOne(inLayout(build()), renderFor(p1, clean()))
      // 前提：画布范围下这条规则确实落在 p1 头上
      const canvasSummary = summaryFor(result.issues, { canvasId: 'c1', ready: true, failed: false })
      expect(
        canvasSummary.issues.some((i) => i.ruleCode === rule && i.objectRef.objectId === 'p1'),
        `夹具得让 ${rule} 命中 p1`,
      ).toBe(true)

      const original = summaryFor(result.issues, {
        canvasId: 'c1',
        objectId: 'p1',
        ready: true,
        failed: false,
      })
      expect(original.issues.map((i) => i.ruleCode)).not.toContain(rule)
      // 裁的只是摆放那一维：这张图自己的字号阻断仍然在（否则「全删光」也会绿）
      expect(original.issues.some((i) => i.ruleCode === 'font-below-absolute-floor')).toBe(true)

      const raw = rawIssuesForObject(result.raw, 'p1')
      expect(raw.map((i) => i.id)).not.toContain(rule)
      expect(raw.some((i) => i.id === 'font-below-absolute-floor')).toBe(true)
    })
  }

  it('hidden 刻意不裁：隐藏的图不做图内检查，那条 warn 是原图范围下唯一的提示', () => {
    const p1 = panel({ x: 10, y: 10, w: 60, h: 40, hidden: true })
    const d = docWith([p1])
    d.page = { w: 150, h: 100 }
    const result = runOne(d, renderFor(p1, clean()))
    const original = summaryFor(result.issues, { canvasId: 'c1', objectId: 'p1', ready: true, failed: false })
    expect(original.issues.map((i) => i.ruleCode)).toEqual(['hidden'])
  })

  it('out-of-page 在原图范围下不再是阻断：摘要里没有它带来的 error', () => {
    const p1 = panel()
    const d = inLayout(fixtures[0].build())
    const result = runOne(d, renderFor(p1, manifestWith([
      { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt: 9 },
    ])))
    const canvas = summaryFor(result.issues, { canvasId: 'c1', ready: true, failed: false })
    expect(canvas.issues.filter((i) => i.severity === 'error').map((i) => i.ruleCode)).toEqual([
      'out-of-page',
    ])
    const original = summaryFor(result.issues, { canvasId: 'c1', objectId: 'p1', ready: true, failed: false })
    expect(original.blocking).toBe(false)
  })

  it('原图范围的样式检查报告：page_mm 是图幅，objects 只有这张图、铺满那一页', () => {
    const p1 = panel({ x: -13.9, y: 9.36, w: 177.8, h: 81.28 })
    const p2 = panel({ id: 'p2', fileId: 'Fig2.pdf', x: 100, y: 0, w: 40, h: 30 })
    const d = docWith([p1, p2])
    d.page = { w: 150, h: 100, margin: 3 }
    const original = buildProofPayload(
      d,
      assets,
      [],
      {
        dpi: 300,
        formats: ['pdf'],
        stem: 'Fig1',
        original: { panel: p1, widthMm: 177.8, heightMm: 81.28 },
      },
      profile,
    ) as { page_mm: unknown; objects: { name: string; rect_mm: number[] }[] }
    expect(original.page_mm).toEqual({ w: 177.8, h: 81.28, margin: 0 })
    expect(original.objects).toHaveLength(1)
    expect(original.objects[0]).toMatchObject({ name: 'Fig1.pdf', rect_mm: [0, 0, 177.8, 81.28] })

    // 画布范围照旧：画布页面 + 画布上的摆放
    const canvas = buildProofPayload(d, assets, [], { dpi: 300, formats: ['pdf'], stem: 'c' }, profile) as {
      page_mm: unknown
      objects: unknown[]
    }
    expect(canvas.page_mm).toEqual({ w: 150, h: 100, margin: 3 })
    expect(canvas.objects).toHaveLength(2)
  })
})

describe('原图范围检查的是原图那份产物，不是图在画布上的摆法（ADR 0028）', () => {
  /** 一张按原图口径导出的图：图幅即 manifest 的 size_mm（与 originalSpec 第 ① 档同源） */
  const sized = (wMm: number, hMm: number, pt: number) => ({
    ...manifestWith([{ gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', pt }]),
    size_mm: [wMm, hMm] as [number, number],
  })
  const input = (doc: FigureDocument) => ({ canvasId: 'c1', canvasName: '画布 1', doc, profile })
  const original = (doc: FigureDocument, render: ReturnType<typeof renderFor>, w: number, h: number) =>
    validateOriginal(input(doc), 'doc-1', assets, render, { objectId: 'p1', widthMm: w, heightMm: h, formats: ['pdf'] })
  const fontRules = (codes: string[]) => codes.filter((c) => c.startsWith('font-'))

  it('160 mm 的图缩到 80 mm 摆着：画布范围照报小字，原图范围不报（导出的文件里字号没变）', () => {
    // 9 pt 而不是 8 pt：绝对下限不含等号（`eff <= floor`），8 pt 在两种口径下都会被报
    const p1 = panel({ nativeW: 160, nativeH: 120, w: 80, h: 60 })
    const doc = docWith([p1])
    const render = renderFor(p1, sized(160, 120, 9))
    const canvas = summaryFor(runOne(doc, render).issues, { canvasId: 'c1', ready: true, failed: false })
    // 前提：画布上读者量到的是 4.5 pt，这一条必须真的命中，否则下面的「不报」恒成立
    expect(canvas.issues.map((i) => i.ruleCode)).toContain('font-below-absolute-floor')

    const result = original(doc, render, 160, 120)!
    const summary = summaryFor(result.issues, { canvasId: 'c1', objectId: 'p1', ready: true, failed: false })
    expect(fontRules(summary.issues.map((i) => i.ruleCode))).toEqual([])
    expect(fontRules(rawIssuesForObject(result.raw, 'p1').map((i) => i.id))).toEqual([])
  })

  it('反过来：6 pt 的图放大两倍摆着，画布范围放行，原图范围仍报 6 pt（不许假放行）', () => {
    const p1 = panel({ nativeW: 80, nativeH: 60, w: 160, h: 120 })
    const doc = docWith([p1])
    doc.page = { w: 170, h: 130 }
    const render = renderFor(p1, sized(80, 60, 6))
    const canvas = summaryFor(runOne(doc, render).issues, { canvasId: 'c1', ready: true, failed: false })
    expect(fontRules(canvas.issues.map((i) => i.ruleCode))).not.toContain('font-below-absolute-floor')

    const result = original(doc, render, 80, 60)!
    const raw = rawIssuesForObject(result.raw, 'p1')
    const floor = raw.find((i) => i.id === 'font-below-absolute-floor')
    expect(floor, '原图里 6 pt 低于下限').toBeDefined()
    // 报告里记的是原图那份的数字，不是乘过画布缩放的 12 pt
    expect(floor!.detail.effective_pt).toBe(6)
  })

  it('位图 PPI 按图幅算：画布上放大摆着报 PPI 不足，原图范围不报', () => {
    // 945 px / 80 mm ≈ 300 ppi；摆成 160 mm 只剩 150 ppi
    const p1 = panel({ fileKind: 'raster', pxW: 945, nativeW: 80, nativeH: 60, w: 160, h: 120 })
    const doc = docWith([p1])
    doc.page = { w: 170, h: 130 }
    const render = renderFor(p1, null)
    const canvas = runOne(doc, render)
    expect(canvas.raw.map((i) => i.id)).toContain('raster-dpi')

    const result = original(doc, render, 80, 60)!
    expect(rawIssuesForObject(result.raw, 'p1').map((i) => i.id)).not.toContain('raster-dpi')
    // 位图里的文字仍是「无法核验」，不因换了口径就变成通过
    expect(rawIssuesForObject(result.raw, 'p1').map((i) => i.id)).toContain('raster-text-not-verifiable')
  })

  it('页面级问题照旧不算：原图口径的页面就是图幅，图幅宽与规范宽的比较不在这一版', () => {
    const p1 = panel({ nativeW: 160, nativeH: 120, w: 80, h: 60 })
    const doc = docWith([p1])
    const result = original(doc, renderFor(p1, sized(160, 120, 9)), 160, 120)!
    // 前提：原图口径的页面 160 mm 不是规范宽，求值器确实报了 page-width
    expect(result.raw.map((i) => i.id)).toContain('page-width')
    const summary = summaryFor(result.issues, { canvasId: 'c1', objectId: 'p1', ready: true, failed: false })
    expect(summary.issues.map((i) => i.ruleCode)).not.toContain('page-width')
    expect(rawIssuesForObject(result.raw, 'p1').map((i) => i.id)).not.toContain('page-width')
  })

  it('最大图高例外：单图画布与原图导出按图本身的导出高度判、挂在图上，不看文档里留着的页面高', () => {
    const p1 = panel({ nativeW: 174, nativeH: 240, w: 72, h: 100 })
    const doc = docWith([p1])
    doc.page = { w: 150, h: 100 }
    const profile = loadProfile('journal-base-v1', { max_height_mm: 225 })
    const render = renderFor(p1, sized(174, 240, 9))
    const input = { canvasId: 'c1', canvasName: 'C', doc, profile }
    const inCanvas = validateCanvas(input, 'd1', {}, render).raw.find((i) => i.id === 'page-height')
    expect(inCanvas?.objectIds).toEqual(['p1'])
    expect(inCanvas?.message.values).toEqual({ actual: '240', max: '225' })
    const alone = validateOriginal(input, 'd1', {}, render, { objectId: 'p1', widthMm: 174, heightMm: 240, formats: ['pdf'] })!
    expect(rawIssuesForObject(alone.raw, 'p1').map((i) => i.id)).toContain('page-height')
    // 标记按页面显示：导出的是页面，100 mm 高没超
    const paged = { ...input, doc: { ...doc, pageView: true as const } }
    expect(validateCanvas(paged, 'd1', {}, render).raw.map((i) => i.id)).not.toContain('page-height')
  })

  it('同一个求值器、只换输入：结果与 runSpec(buildOriginalSpec(...)) 逐字相等', () => {
    const p1 = panel({ nativeW: 160, nativeH: 120, w: 80, h: 60 })
    const doc = docWith([p1])
    const render = renderFor(p1, sized(160, 120, 6))
    const spec = buildOriginalSpec(p1, assets, render, { widthMm: 160, heightMm: 120 }, ['pdf'])
    expect(spec.page).toEqual({ w_mm: 160, h_mm: 120, margin_mm: 0, figure: { id: 'p1', w_mm: 160, h_mm: 120 } })
    expect(spec.panels).toHaveLength(1)
    expect(spec.panels[0].scale).toBe(1)
    expect(spec.panels[0].rect_mm).toEqual([0, 0, 160, 120])
    expect(original(doc, render, 160, 120)!.raw).toEqual(runSpec(spec, profile))
  })

  it('目标不在这张画布上回 null，不发明一张图', () => {
    const doc = docWith([panel()])
    expect(
      validateOriginal(input(doc), 'doc-1', assets, renderFor(panel(), null), {
        objectId: 'nope',
        widthMm: 80,
        heightMm: 60,
        formats: ['pdf'],
      }),
    ).toBeNull()
  })
})

describe('元素超出图幅（审计 T14）：接成可定位的阻断问题', () => {
  // 数字取自教程 Fig1_kinetics 的真实 manifest：figsize 80 × 57.6，x 轴标题底边 1.0425
  const clipped = () => {
    const m = manifestWith([
      { gid: 'axes_0.xlabel', role: 'axis_label', label: 'X 轴 “Reaction time (min)”', pt: 9 },
    ])
    m.size_mm = [80, 57.6]
    m.elements[0].bbox = [0.3152, 0.9874, 0.3946, 0.0551]
    return m
  }
  const p = panel()
  const doc = docWith([p])

  it('阻断级、定位到那个元素（主语是引擎标签）、走后端的外边距重排修、带探出的毫米数', () => {
    const issue = runOne(doc, renderFor(p, clipped())).issues.find(
      (i) => i.ruleCode === 'element-outside-figure',
    )!
    expect(issue).toBeDefined()
    expect(issue.severity).toBe('error')
    expect(issue.objectRef).toMatchObject({ canvasId: 'c1', objectId: 'p1', gid: 'axes_0.xlabel' })
    expect(issue.subject.kind).toBe('element')
    expect(issue.subject.elementLabel).toBe('X 轴 “Reaction time (min)”')
    // ADR 0080：出界由后端的外边距重排修（挪子图、不挪文字；放不下如实报 no_fit），
    // 所以连着脚本的面板上它是 safe_auto、路由是 engine
    expect(issue.fixKind).toBe('safe_auto')
    expect(fixRoute(issue, doc)).toBe('engine')
    expect(issue.message.values).toEqual({ mm: '2.45' })
    expect(issue.technicalDetails).toEqual({ overflow_mm: 2.45, side: 'bottom' })
  })

  it('标题框收回图内就不报', () => {
    const m = clipped()
    m.elements[0].bbox = [0.3152, 0.93, 0.3946, 0.0551]
    expect(
      runOne(doc, renderFor(p, m)).issues.some((i) => i.ruleCode === 'element-outside-figure'),
    ).toBe(false)
  })

  /**
   * **判据的主语是「真画出来的那部分」，不是「数据到哪儿」**（评审 P1）。
   * 曲线 / 散点的 manifest bbox 是**未裁剪的整个数据范围**：`xlim=(0, 1)` 配一个
   * x=1e3 的离群点，包围盒会被撑到图幅的几百倍宽，而 matplotlib 在 axes patch
   * 处就切掉了它。数字取自 matplotlib 3.10.8 的真实 manifest（4×3 in / 100 dpi）。
   */
  const AXES_CLIP: [number, number, number, number] = [0.125, 0.12, 0.775, 0.77]
  const withOutlier = (clip?: [number, number, number, number]) => {
    const m = manifestWith([{ gid: 'axes_0.scatter_0', role: 'scatter', label: '散点', pt: 9 }])
    m.size_mm = [101.6, 76.2]
    m.elements[0].bbox = [0.203, 0.505, 774.923, 0.308]
    if (clip) (m.elements[0] as { clip_bbox?: number[] }).clip_bbox = clip
    return m
  }
  const fires = (m: ReturnType<typeof withOutlier>) =>
    runOne(doc, renderFor(p, m)).issues.some((i) => i.ruleCode === 'element-outside-figure')

  it('裁到子图里的离群数据不算超出图幅，同一个框没有 clip_bbox 时照旧报', () => {
    expect(fires(withOutlier(AXES_CLIP)), '被 axes 裁住了，图幅边界处什么都没丢').toBe(false)
    // 只差 `clip_bbox` 一个键——没有这一条，上面那个 false 也可能是规则整个不响了
    expect(fires(withOutlier()), 'clip_on=False 的元素真会画到图幅外').toBe(true)
  })

  it('裁剪框自己探到图幅外时，折进去的那部分照旧要报', () => {
    const m = withOutlier([0.9, 0.12, 0.16, 0.77])
    m.elements[0].bbox = [0.9, 0.3, 774.9, 0.2]
    const issue = runOne(doc, renderFor(p, m)).issues.find(
      (i) => i.ruleCode === 'element-outside-figure',
    )!
    expect(issue).toBeDefined()
    expect(issue.technicalDetails).toEqual({ overflow_mm: 6.1, side: 'right' })
  })

  it('四边都探出图幅、但整个被子图裁住：一边都不报', () => {
    // 只造「右边探出」的话，另外三条边的 max/min 写反了都不会有任何用例变红
    const m = withOutlier(AXES_CLIP)
    m.elements[0].bbox = [-2.0, -2.0, 4.0, 4.0]
    expect(fires(m)).toBe(false)
  })

  it('整个被裁掉的元素一笔墨都没画出来，不报', () => {
    // 裁剪框与元素**都在图幅左侧之外**且不相交——不跳过空交集的话，折出来的框
    // 左边是 -0.2，会报出 20.32 mm 的「探出左边」
    const m = withOutlier([-0.2, 0.12, 0.1, 0.77])
    m.elements[0].bbox = [-0.5, 0.3, 0.2, 0.2]
    expect(fires(m)).toBe(false)
  })

  it('读不懂的 clip_bbox 当作「不裁」——盲区宁可多报，绝不静默放行', () => {
    const m = withOutlier()
    ;(m.elements[0] as { clip_bbox?: unknown }).clip_bbox = ['x', null, 1, 1]
    expect(fires(m)).toBe(true)
  })
})


it('new proof uses a neutral journal base stamp without changing the saved profile', () => {
  const journal = loadProfile('journal-base-v1')
  const oldLabel = journal.label
  const report = buildProofPayload(docWith([panel()]), assets, [], { dpi: 300, formats: ['png'], stem: 'Fig1' }, journal)
  expect(oldLabel).toContain('期刊未规定的项一律不判')
  expect(report.profile.label).toBe('期刊检查基础')
  expect(journal.label).toBe(oldLabel)
})

describe('干涉检测接进常规检查（V-011）', () => {
  /** 一张图：标题与一段标注叠在一起、图例压住一条真画出来的折线（几何是 figure 分数、y 向下） */
  const crowded = {
    stem: 'Fig1',
    size_mm: [80, 60] as [number, number],
    elements: [
      { gid: 'axes_0', role: 'axes', label: '子图 1', draggable: false, bbox: [0.125, 0.125, 0.75, 0.75] },
      { gid: 'axes_0.title', role: 'title', label: '标题', draggable: false, bbox: [0.25, 0.25, 0.125, 0.0625] },
      { gid: 'axes_0.texts_0', role: 'text', label: '标注', draggable: false, bbox: [0.34375, 0.25, 0.125, 0.0625] },
      { gid: 'axes_0.legend', role: 'legend', label: '图例', draggable: false, bbox: [0.5, 0.5, 0.25, 0.25] },
      {
        gid: 'axes_0.lines_0',
        role: 'line',
        label: '曲线 1',
        draggable: false,
        bbox: [0.125, 0.125, 0.75, 0.75],
        geometry: { kind: 'polyline', paths: [{ points: [[0.125, 0.875], [0.875, 0.125]], closed: false }], fill: false, stroke: true },
      },
    ],
  }

  it('三条都登记在「版面」类、不给自动修复', () => {
    for (const code of ['text-overlap', 'text-over-axes', 'legend-over-data']) {
      expect(ruleEntry(code)).toEqual({ category: 'layout', domain: 'spec', context: 'document', fix: 'none' })
    }
  })

  it('问题面板列出来，主语是撞上的那个元素；成文里不出现内部标识', () => {
    const p = panel()
    const issues = runOne(docWith([p]), renderFor(p, crowded)).issues
    const overlap = issues.filter((i) => i.ruleCode === 'text-overlap').map((i) => i.objectRef.gid).sort()
    expect(overlap).toEqual(['axes_0.texts_0', 'axes_0.title'])
    const legend = issues.filter((i) => i.ruleCode === 'legend-over-data')
    expect(legend.map((i) => i.objectRef.gid)).toEqual(['axes_0.legend'])
    expect(legend[0].technicalDetails.certain).toBe(true)
    for (const i of issues.filter((x) => ['text-overlap', 'legend-over-data'].includes(x.ruleCode))) {
      expect(i.fixKind).toBe('none')
      expect(formatMessage(i.message)).not.toMatch(/axes_|lines_|texts_/)
    }
  })
})
