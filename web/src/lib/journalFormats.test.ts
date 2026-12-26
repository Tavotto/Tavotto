/** 期刊列出的导出格式（ADR 0218 第 4 期）：清洗、并进导出建议、投稿核对的格式行 */
import { describe, expect, it } from 'vitest'
import type { SubmissionCheckRequirement } from './api'
import { applyJournalExport, formatNote, journalExportAdvice } from './journalExport'
import { journalFormatsOf, judgeFormatRows, type JournalFormats } from './journalFormats'
import type { JournalFieldSource } from './journals'
import { bindingFor, journalCarry } from './specBinding'
import { submitExportDefaults } from './submitReport'
import { rowEntry, rowWant } from './submitRows'

const v1 = (accepted: string[]) => ({ 'info.formats_raw': { value: { preferred: [], accepted }, unset: false } as unknown as JournalFieldSource })
const advice = (f: Partial<JournalFormats>, accepted?: string[]) =>
  journalExportAdvice({
    journalRef: { label: 'J' },
    journalSources: accepted ? v1(accepted) : {},
    journalFormats: { listed: [], partial: [], any: false, ...f },
  })

describe('journalFormatsOf', () => {
  it('只留认得的格式；什么都没有就是没有这一项', () => {
    expect(journalFormatsOf({ listed: ['tiff', 'jpeg', 3], partial: 'x', any: 1 })).toEqual({ listed: ['tiff'], partial: [], any: false })
    expect(journalFormatsOf({ listed: [], partial: [], any: false })).toBeNull()
    expect(journalFormatsOf(undefined)).toBeNull()
  })
})

describe('两份名单取并集', () => {
  it('任一边列出就不说「未列出」；只对部分图列出的单独说', () => {
    const a = advice({ listed: ['eps'], partial: ['png', 'tiff'] }, ['TIFF'])
    expect(formatNote(a, 'tiff')).toBeNull() // v1 不带条件列出，压过 v2 的「部分」
    expect(formatNote(a, 'eps')).toBeNull()
    expect(formatNote(a, 'png')).toBe('partial')
    expect(formatNote(a, 'pdf')).toBe('unlisted')
  })
  it('写了任何常见格式均可：一律不提示，默认勾选仍照点名的走', () => {
    const a = advice({ listed: ['tiff'], any: true })
    expect(formatNote(a, 'png')).toBeNull()
    expect(applyJournalExport({ formats: ['png'], dpi: '300' }, a).formats).toEqual(['tiff'])
    expect(formatNote(advice({ any: true }), 'svg')).toBeNull()
  })
  it('没有 v2 名单时与从前一样', () => {
    const a = journalExportAdvice({ journalRef: { label: 'J' }, journalSources: v1(['TIFF']) })
    expect([formatNote(a, 'tiff'), formatNote(a, 'pdf')]).toEqual([null, 'unlisted'])
  })
})

describe('默认勾选', () => {
  const pick = (f: Partial<JournalFormats>) => applyJournalExport({ formats: ['pdf', 'png'], dpi: '300' }, advice(f)).formats
  it('同类里先换成全都列出的，没有才留部分列出的', () => {
    expect(pick({ listed: ['pdf', 'tiff'], partial: ['png'] })).toEqual(['pdf', 'tiff'])
    expect(pick({ listed: ['pdf'], partial: ['png', 'tiff'] })).toEqual(['pdf', 'png'])
    expect(pick({ partial: ['tiff'] })).toEqual(['pdf', 'tiff'])
  })
  it('只列了 EPS 也仍默认 PDF（维护者 2026-12-25）', () => {
    expect(pick({ listed: ['eps', 'tiff'] })).toEqual(['pdf', 'tiff'])
  })
  it('投稿核对：PDF 没列出时换成列出的位图', () => {
    const b = (f: JournalFormats) => ({ id: 'x', journalRef: { id: 'j', catalogRev: 1, retrieved: '', label: 'J' }, journalSources: {}, journalFormats: f })
    expect(submitExportDefaults(b({ listed: ['eps'], partial: ['png'], any: false })).format).toBe('png')
    expect(submitExportDefaults(b({ listed: ['tiff'], partial: ['pdf'], any: false })).format).toBe('pdf')
  })
})

describe('投稿核对的格式行', () => {
  const row = (id: string, formats?: string[]) =>
    ({ id, source_state: 'confirm', state: 'confirm', formats }) as unknown as SubmissionCheckRequirement
  it('所选格式在这一条名单里才通过，其余原样；没有命中回同一个数组', () => {
    const rows = [row('a', ['pdf', 'tiff']), row('b', ['eps']), row('c')]
    const out = judgeFormatRows(rows, 'pdf')
    expect(out.map((r) => [r.source_state, r.state])).toEqual([['preflight', 'pass'], ['confirm', 'confirm'], ['confirm', 'confirm']])
    expect(judgeFormatRows(rows, 'png')).toBe(rows)
    expect(judgeFormatRows(out, 'pdf')).toBe(out)
  })
})

describe('旧目录的格式行', () => {
  it('写出名单，不只说「有要求」', () => {
    const r = {
      id: 'v1:info.formats_raw', check: null, relation: null, unit: null, conditions: {}, stage: 'any', source_state: 'confirm',
      value: { preferred: ['TIFF'], accepted: ['PDF'] }, origin: { catalog: 'v1', path: 'info.formats_raw' },
    } as unknown as SubmissionCheckRequirement
    const [path, src] = rowEntry(r, null)
    const text = rowWant(r, [path, { ...src, qualifier: 'recommended' }])
    expect(text).toContain('TIFF')
    expect(text).toContain('PDF')
  })
})

describe('绑定', () => {
  it('换规范时：离开期刊就放下，留在期刊底上就带着', () => {
    const f: JournalFormats = { listed: ['pdf'], partial: [], any: false }
    const p = { id: 'journal-base-v1', journalRef: { id: 'j', catalogRev: 1, retrieved: '', label: 'J' }, journalSources: {}, journalFormats: f }
    const entry = { id: 'journal-base-v1', data: {}, version: '1' } as unknown as Parameters<typeof bindingFor>[0]
    expect(bindingFor(entry, journalCarry(p, 'journal-base-v1')).journalFormats).toEqual(f)
    expect(bindingFor(entry, journalCarry(p, 'other')).journalFormats).toBeUndefined()
  })
})
