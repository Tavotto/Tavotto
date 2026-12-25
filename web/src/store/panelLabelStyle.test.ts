/**
 * 子图编号写法（ADR 0218 第 4 期）：选了期刊后新编号直接用期刊写法；已有的只提示，一次改完、一步撤销；
 * 改成 `(A)` 后清理、识别、排序照旧。两侧求值器由 golden `journal-panel-label-*` 对拍。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/journal_vectors.json'
import { formatMessage, literal, msg } from '@/i18n'
import { figuresInOrder } from '@/components/left/FigureStrip'
import { applyV2 } from '@/lib/journalV2'
import { pickJournal, sourcesForCheck, valueText } from '@/lib/journalPick'
import { loadCatalog } from '@/lib/journals'
import { rowResult } from '@/lib/submitRows'
import { isSubLabel } from '@/lib/stylePresets'
import { validateCanvas } from '@/lib/validation'
import { issueValues } from '@/lib/validationText'
import { resolveCheckSpec } from '@/lib/specBinding'
import { emptyProject, type PanelObject, type TextObject } from '@/types/document'
import { addSubLabels, makeSubLabel } from './actions'
import { useDocumentStore } from './documentStore'
import { applyIssueFix } from './issueFixActions'
import { toCatalog, useProfileStore } from './profileStore'
import { isOutOfLimit } from './submissionCheckActions'

const catalog = loadCatalog(vectors.catalog)
const rule = (value: unknown) => ({
  value,
  src: 'v2:s1:journal',
  quote: 'Label each panel with capital letters.',
  qualifier: 'exact',
  strength: 'required',
  stage: 'any',
})
const bound = (rules: Record<string, unknown>) =>
  applyV2(pickJournal('fx-beta', catalog, { pageW: 85 }).binding, {
    catalog_rev: 2,
    rules,
    sources: { 'v2:s1:journal': { url: 'https://example.invalid/g', kind: 'html', retrieved: '2026-12-25', coverage: 'journal_specific' } },
    confirm: [],
  } as never)

const s = () => useDocumentStore.getState()
const panel = (id: string, x: number): PanelObject =>
  ({
    id, type: 'panel', x, y: 40, w: 80, h: 60, fileId: `f_${id}`, fileKind: 'pdf',
    nativeW: 80, nativeH: 60, script: 'fig.py', overrides: [],
  }) as PanelObject
const texts = () => s().doc.objects.filter((o): o is TextObject => o.type === 'text')
const writing = () => texts().map((t) => [t.text, t.bold])
const issues = () =>
  validateCanvas(
    {
      canvasId: s().activeCanvasId,
      canvasName: s().doc.name,
      doc: s().doc,
      profile: resolveCheckSpec(s().doc.profile, toCatalog(useProfileStore.getState().specs)).profile,
    },
    s().documentId,
    {},
    { byKey: {}, latest: {} },
  ).issues.filter((i) => i.ruleCode === 'panel-label-style')

beforeEach(async () => {
  localStorage.clear()
  await s().switchDocument(emptyProject(), 'd_panel_labels')
  s().commit(literal('页面'), (d) => {
    d.page.w = 220
    d.page.h = 170
    d.objects.push(panel('p1', 10), panel('p2', 110))
  })
})

const bind = (rules: Record<string, unknown>) =>
  s().commit(literal('期刊'), (d) => {
    d.profile = bound(rules)
  })

describe('新加的编号', () => {
  it('没选期刊、或期刊没写：与从前逐字相同', () => {
    expect([0, 1].map((i) => makeSubLabel(i, 0, 0).text)).toEqual(['(a)', '(b)'])
    expect(makeSubLabel(0, 0, 0).bold).toBe(true)
    expect(makeSubLabel(0, 0, 0, bound({}))).toMatchObject({ text: '(a)', bold: true })
  })

  it('期刊写大写、不加粗：按期刊写法，下一个是 B', () => {
    const binding = bound({ panel_label_case: rule('upper'), panel_label_bold_advised: { ...rule(false), strength: 'recommended' } })
    expect([0, 1].map((i) => makeSubLabel(i, 0, 0, binding).text)).toEqual(['(A)', '(B)'])
    expect(makeSubLabel(0, 0, 0, binding).bold).toBe(false)
  })

  it('换刊不改已有编号；再点「序号」时大写旧编号照样被认出、清掉，排序仍按字母', () => {
    addSubLabels()
    expect(writing()).toEqual([['(a)', true], ['(b)', true]])
    bind({ panel_label_case: rule('upper') })
    expect(writing()).toEqual([['(a)', true], ['(b)', true]])
    addSubLabels()
    addSubLabels()
    expect(writing()).toEqual([['(A)', true], ['(B)', true]])
    expect(texts().every(isSubLabel)).toBe(true)
    // 图上排序只看压在面板上的编号：挪进面板里再量
    const onPanel = structuredClone(s().doc.objects)
    for (const [i, t] of onPanel.filter((o) => o.type === 'text').entries()) Object.assign(t, { x: i ? 112 : 12, y: 42 })
    expect(figuresInOrder(onPanel).map((f) => [f.panel.id, f.letter])).toEqual([['p1', 'a'], ['p2', 'b']])
  })
})

describe('问题面板与一键改', () => {
  it('整张画布只出一条，一次改完、一步撤销', async () => {
    addSubLabels()
    bind({ panel_label_case: rule('upper') })
    const [issue, ...rest] = issues()
    expect(rest).toEqual([])
    expect(issue.severity).toBe('warn')
    expect(issue.fixKind).toBe('safe_auto')
    expect(formatMessage(issue.message)).toBe('期刊要求子图编号使用大写字母')
    expect(issueValues(issue)).toMatchObject({ current: '(a)', expected: '(A)' })
    await applyIssueFix(issue)
    expect(writing()).toEqual([['(A)', true], ['(B)', true]])
    expect(issues()).toEqual([])
    s().undo()
    expect(writing()).toEqual([['(a)', true], ['(b)', true]])
  })

  it('只是建议、只差粗细：按建议说，只改粗细', async () => {
    addSubLabels()
    bind({ panel_label_bold_advised: { ...rule(false), strength: 'recommended' } })
    const [issue] = issues()
    expect(issue.severity).toBe('suggestion')
    expect(formatMessage(issue.message)).toBe('期刊建议子图编号不加粗')
    expect(issueValues(issue)).toMatchObject({ current: null, expected: null })
    await applyIssueFix(issue)
    expect(writing()).toEqual([['(a)', false], ['(b)', false]])
  })

  it('出处只挂不一致的那一样；值说成「大写」', () => {
    const sources = bound({ panel_label_case: rule('upper') }).journalSources!
    const [[path, source]] = sourcesForCheck('panel-label-style', sources)
    expect(path).toBe('panel_label_case')
    expect(valueText(path, source)).toBe('大写')
  })
})

describe('投稿核对那一行', () => {
  const row = (per_canvas: unknown[]) => ({ state: 'confirm', per_canvas }) as never

  it('只在不一致时加一句', () => {
    const off = row([{ canvas: 'L1', state: 'confirm', mismatch: true }])
    expect(isOutOfLimit(off)).toBe(true)
    expect(rowResult(off, undefined)).toBe(formatMessage(msg('submissionCheck.result.labelMismatch', undefined, 'dialogs')))
    expect(isOutOfLimit(row([]))).toBe(false)
  })
})
