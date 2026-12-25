/** 投稿核对的字体嵌入行（ADR 0218 第 4 期 font_embedding）：按成品核验结果判、位图不适用、同一件事只说一次 */
import { describe, expect, it } from 'vitest'
import type { ArtifactCheckVerdict, SubmissionCheckRequirement } from './api'
import { judgeFontRows } from './journalFontEmbedding'
import { buildSubmitReport, type SubmitSavedFile } from './submitReport'
import { rowEntry, rowName, rowResult, rowWant } from './submitRows'

const req = (over: Partial<SubmissionCheckRequirement> = {}): SubmissionCheckRequirement => ({
  id: 'v2:f',
  aliases: [],
  check: 'font_embedding',
  relation: 'in',
  value: ['embedded'],
  unit: null,
  strength: 'required',
  stage: 'any',
  source_state: 'confirm',
  conditions: {},
  origin: { catalog: 'v2', subject: 'font_embedding', fact_id: 'f', quote: 'q', link: 'https://example.invalid' },
  state: 'confirm',
  per_canvas: [],
  ...over,
})

const file = (canvasId: string, embedded?: ArtifactCheckVerdict, checks: Record<string, string> = {}, status: 'done' | 'failed' = 'done') =>
  ({
    canvasId,
    name: `${canvasId}.pdf`,
    status,
    manifest: embedded ? { checks: { size: 'verified', ...checks, fonts_embedded: embedded } } : null,
    mm: null,
  }) as unknown as SubmitSavedFile

const figNo = new Map([['c1', 1], ['c2', 2]])
const judge = (...files: SubmitSavedFile[]) => judgeFontRows([req()], 'pdf', files)[0]

describe('judgeFontRows', () => {
  it('全部 verified / not_applicable 才通过', () => {
    const r = judge(file('c1', 'verified'), file('c2', 'not_applicable'))
    expect([r.source_state, r.state, rowResult(r, undefined, figNo)]).toEqual(['preflight', 'pass', '符合'])
  })

  it('有 failed 的按图点名', () => {
    const r = judge(file('c1', 'verified'), file('c2', 'failed'))
    expect([r.source_state, r.state, rowResult(r, undefined, figNo)]).toEqual(['confirm', 'confirm', '图 2 字体未嵌入'])
  })

  it.each([
    ['unknown（含 Type 3）', file('c2', 'unknown')],
    ['没有 manifest', file('c2')],
    ['没导出', file('c2', 'verified', {}, 'failed')],
  ])('%s：不下结论', (_, second) => {
    const r = judge(file('c1', 'verified'), second)
    expect([r.state, r.per_canvas.some((p) => p.unembedded)]).toEqual(['confirm', false])
  })

  it('一个文件都没有：不下结论', () => {
    expect(judge().state).toBe('confirm')
  })

  it.each(['png', 'tiff'] as const)('%s：这一条不适用，不说符合', (format) => {
    const [r] = judgeFontRows([req()], format, [file('c1', 'not_applicable')])
    expect([r.state, r.source_state, r.per_canvas]).toEqual(['not_applicable', 'confirm', []])
    const again = [r]
    expect(judgeFontRows(again, format, null)).toBe(again)
  })

  it('只作建议：从不说符合，没嵌入照样点名', () => {
    const advice = req({ source_state: 'advice' })
    const [ok] = judgeFontRows([advice], 'pdf', [file('c1', 'verified')])
    expect([ok.source_state, ok.state]).toEqual(['advice', 'confirm'])
    const [bad] = judgeFontRows([advice], 'pdf', [file('c1', 'failed')])
    expect([bad.source_state, rowResult(bad)]).toEqual(['advice', '字体未嵌入'])
  })

  it('撤掉结论回到原样；别的行与没变化时回同一个数组', () => {
    const [back] = judgeFontRows([judge(file('c1', 'verified'))], 'pdf', null)
    expect([back.source_state, back.state, back.per_canvas]).toEqual(['confirm', 'confirm', []])
    const untouched = [req(), req({ check: null })]
    expect(judgeFontRows(untouched, 'pdf', null)).toBe(untouched)
  })
})

describe('名字与要求', () => {
  const text = (r: SubmissionCheckRequirement) => [rowName(r), rowWant(r, rowEntry(r, null))]

  it('两种取值各一句', () => {
    expect(text(req())).toEqual(['字体嵌入', '需嵌入'])
    expect(text(req({ value: ['embedded', 'outlined'] }))).toEqual(['字体嵌入', '嵌入或转曲均可'])
  })

  it.each([
    { check: null, relation: 'eq', value: 'embedded' },
    { check: null, value: ['outlined'] },
    { check: null, unit: 'none', value: ['something_new'] },
  ])('认不出的写法不露键名：%o', (over) => {
    const r = req(over)
    expect(text(r)).toEqual(['字体嵌入', '有要求'])
    expect(JSON.stringify([text(r), rowEntry(r, null)[0]])).not.toMatch(/something_new|outlined"|font_embedding_/)
  })
})

describe('核对报告：同一件事只说一次', () => {
  const report = (files: SubmitSavedFile[]) =>
    buildSubmitReport({
      journal: { id: 'j', label: 'J' },
      date: '2026-12-25',
      canvases: files.map((f) => ({ id: f.canvasId, name: f.canvasId, pageMm: [89, 60] as [number, number] })),
      bases: files.map((f) => f.canvasId),
      format: 'pdf',
      requirements: judgeFontRows([req()], 'pdf', files),
      done: { 'v2:f': 'acked' },
      isJudged: () => false,
      v1Sources: null,
      assetBase: '',
      saved: new Map(files.map((f) => [f.canvasId, f])),
    })

  it('要求行点名，文件表不再重复；量出来的结论盖过「看过了」', () => {
    const r = report([file('c1', 'verified'), file('c2', 'failed')])
    expect(r.items[0].result).toBe('图 2 字体未嵌入')
    expect(r.files.rows.map((row) => row[2])).toEqual(['尺寸已核验', '尺寸已核验'])
  })

  it('同一个文件别的没通过项照写', () => {
    const r = report([file('c1', 'failed', { glyphs: 'failed' })])
    expect(r.files.rows[0][2]).toBe('没通过：缺字（显示成方块）')
  })

  it('没有别的可说时，文件表保留原话（不写成「已核验」）', () => {
    const r = report([file('c1', 'failed', { size: 'unknown' })])
    expect(r.files.rows[0][2]).toBe('没通过：字体嵌入')
  })

  it('没有这一条要求（或认不出）时，文件表照旧', () => {
    const f = file('c1', 'failed')
    const r = buildSubmitReport({
      journal: { id: 'j', label: 'J' },
      date: 'd',
      canvases: [{ id: 'c1', name: 'c1', pageMm: [89, 60] }],
      bases: ['c1'],
      format: 'pdf',
      requirements: [],
      done: {},
      isJudged: () => false,
      v1Sources: null,
      assetBase: '',
      saved: new Map([['c1', f]]),
    })
    expect(r.files.rows[0][2]).toBe('没通过：字体嵌入')
  })
})
