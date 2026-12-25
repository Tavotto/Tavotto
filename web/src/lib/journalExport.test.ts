/**
 * 导出初值跟期刊（`lib/journalExport`，用户 2026-11-11 拍板）：分辨率取期刊最高一档、只升不降；
 * 期刊列了格式时没列出的那种换成同类里列出的，同类一个都没列就留着。
 */
import { describe, expect, it } from 'vitest'
import { applyJournalExport, dpiKindOf, journalExportAdvice } from './journalExport'
import type { JournalFieldSource } from './journals'
import { submitExportDefaults } from './submitReport'

const src = (value: unknown, extra: Partial<JournalFieldSource> = {}) => ({ value, unset: false, ...extra }) as JournalFieldSource
const binding = (sources: Record<string, JournalFieldSource>) => ({
  journalRef: { label: 'Acta Materialia' },
  journalSources: sources,
})

const ELSEVIER = binding({
  'info.dpi_by_kind': src({ halftone: 300, 'combination art': 500, 'line art': 1000 }),
  'info.formats_raw': src({ preferred: ['EPS', 'PDF', 'TIFF', 'JPEG'], accepted: ['Microsoft Office (Word, Excel, PowerPoint)'] }),
})

describe('journalExportAdvice', () => {
  it('没按期刊选：null', () => {
    expect(journalExportAdvice(null)).toBeNull()
    expect(journalExportAdvice({ journalSources: {} })).toBeNull()
  })

  it('按图类分档取最高的一档；格式名折成导得出的那几种（JPEG / Office 不算）', () => {
    const a = journalExportAdvice(ELSEVIER)!
    expect(a.dpi).toBe(1000)
    expect(a.dpiParts).toEqual([
      ['halftone', 300],
      ['combination art', 500],
      ['line art', 1000],
    ])
    expect([...a.listed!].sort()).toEqual(['eps', 'pdf', 'tiff'])
  })

  it('只有硬性下限：取它；超过导出上限的夹到 1200', () => {
    expect(journalExportAdvice(binding({ min_raster_dpi: src(350) }))!.dpi).toBe(350)
    expect(journalExportAdvice(binding({ 'info.dpi_by_kind': src({ line: 2400 }) }))!.dpi).toBe(1200)
  })

  it('列的格式一种都导不出（只有 JPEG）：格式不跟；带说明的名字取开头那个词', () => {
    expect(journalExportAdvice(binding({ 'info.formats_raw': src({ preferred: ['JPEG'], accepted: [] }) }))).toBeNull()
    const a = journalExportAdvice(binding({ 'info.formats_raw': src({ preferred: [], accepted: ['eps（可编辑原始矢量图）'] }) }))!
    expect([...a.listed!]).toEqual(['eps'])
  })

  it('期刊写明「本刊不适用」（unset）的项不算', () => {
    expect(journalExportAdvice(binding({ min_raster_dpi: src(300, { unset: true }) }))).toBeNull()
  })
})

describe('期刊更希望的分辨率（info.preferred_raster_dpi）', () => {
  const both = binding({ min_raster_dpi: src(300), 'info.preferred_raster_dpi': src(600, { qualifier: 'recommended' }) })

  it('最低 300、更希望 600：初值取 600，最低值照旧单列', () => {
    const a = journalExportAdvice(both)!
    expect(a).toMatchObject({ dpi: 600, preferred: 600, dpiParts: [['', 300]] })
    expect(applyJournalExport({ formats: ['pdf'], dpi: '300' }, a).dpi).toBe('600')
    // 只升不降
    expect(applyJournalExport({ formats: ['pdf'], dpi: '900' }, a).dpi).toBe('900')
  })

  it('图类都已定时也取它；不比最低要求高就不取；只写了更希望的值也给建议', () => {
    const kinds = binding({ min_raster_dpi_photo: src(300), 'info.preferred_raster_dpi': src(600) })
    expect(journalExportAdvice(kinds, new Set(['photo'] as const))!.dpi).toBe(600)
    const lower = binding({ min_raster_dpi_line_art: src(1000), 'info.preferred_raster_dpi': src(600) })
    expect(journalExportAdvice(lower)).toMatchObject({ dpi: 1000, preferred: null })
    const only = journalExportAdvice(binding({ 'info.preferred_raster_dpi': src(600) }))
    expect(only).toMatchObject({ dpi: 600, preferred: 600, dpiParts: [] })
  })
})

describe('applyJournalExport', () => {
  const a = journalExportAdvice(ELSEVIER)

  it('PDF + PNG → PDF + TIFF，600 → 1000', () => {
    expect(applyJournalExport({ formats: ['pdf', 'png'], dpi: '600' }, a)).toEqual({ formats: ['pdf', 'tiff'], dpi: '1000' })
  })

  it('只升不降：用户默认 1200 就用 1200', () => {
    expect(applyJournalExport({ formats: ['pdf'], dpi: '1200' }, a).dpi).toBe('1200')
  })

  it('同类里期刊列出的已经勾着：没列出的那种直接去掉，不重复', () => {
    expect(applyJournalExport({ formats: ['pdf', 'tiff', 'png'], dpi: '600' }, a).formats).toEqual(['pdf', 'tiff'])
  })

  it('同类一个都没列（期刊只列矢量）：位图留着，不把格式清空', () => {
    const vec = journalExportAdvice(binding({ 'info.formats_raw': src({ preferred: ['PDF'], accepted: [] }) }))
    expect(applyJournalExport({ formats: ['png'], dpi: '600' }, vec).formats).toEqual(['png'])
  })

  it('幂等；没有期刊建议时原样返回', () => {
    const once = applyJournalExport({ formats: ['pdf', 'png'], dpi: '600' }, a)
    expect(applyJournalExport(once, a)).toEqual(once)
    expect(applyJournalExport({ formats: ['svg'], dpi: '300' }, null)).toEqual({ formats: ['svg'], dpi: '300' })
  })
})

/* ---------------- ADR 0227 §六：按实际包含的图类取初值 ---------------- */
describe('journalExportAdvice：按图类的路径与实际图类（ADR 0227 §六）', () => {
  const WILEY = binding({
    min_raster_dpi_line_art: src(600),
    min_raster_dpi_photo: src(300),
    min_raster_dpi_combination: src(600),
  })

  it('最高一档（没传图类 / 有未定）：按图类的三条路径也进最高档——只有按图类路径的 v2 期刊之前没有建议', () => {
    expect(journalExportAdvice(WILEY)!.dpi).toBe(600)
    expect(journalExportAdvice(WILEY, null)!.dpi).toBe(600)
    expect(journalExportAdvice(WILEY, new Set())!.dpi).toBe(600)
    // 之前只认 info.dpi_by_kind 与 min_raster_dpi：按图类路径一律不看
    expect(journalExportAdvice(binding({ min_raster_dpi_photo: src(450) }))!.dpi).toBe(450)
    // 有 info.dpi_by_kind 的 v1 期刊照旧
    expect(journalExportAdvice(ELSEVIER, null)!.dpi).toBe(1000)
  })

  it('图类都已定：只取这些类里最高的门槛', () => {
    expect(journalExportAdvice(WILEY, new Set(['photo']))!.dpi).toBe(300)
    expect(journalExportAdvice(WILEY, new Set(['line_art']))!.dpi).toBe(600)
    expect(journalExportAdvice(WILEY, new Set(['photo', 'line_art']))!.dpi).toBe(600)
    expect(journalExportAdvice(WILEY, new Set(['photo']))!.dpiParts).toEqual([['photo', 300]])
  })

  it('dpiKindOf：认得出的图类键归到图类，认不出的不编新词', () => {
    expect(dpiKindOf('photo')).toBe('photo')
    expect(dpiKindOf('line_art')).toBe('line_art')
    expect(dpiKindOf('line art')).toBe('line_art')
    expect(dpiKindOf('halftone')).toBeNull()
    expect(dpiKindOf('combination art')).toBeNull()
    expect(dpiKindOf('')).toBeNull()
  })

  it('某类没有按图类的路径：用 min_raster_dpi；两个都没有就整体回到最高一档', () => {
    const withFloor = binding({ min_raster_dpi_line_art: src(600), min_raster_dpi: src(300) })
    expect(journalExportAdvice(withFloor, new Set(['photo']))!.dpi).toBe(300)
    expect(journalExportAdvice(withFloor, new Set(['photo', 'line_art']))!.dpi).toBe(600)
    const lineOnly = binding({ min_raster_dpi_line_art: src(600) })
    expect(journalExportAdvice(lineOnly, new Set(['photo']))!.dpi).toBe(600) // 照片没有门槛：回到最高一档
    expect(journalExportAdvice(lineOnly, new Set(['line_art']))!.dpi).toBe(600)
  })

  it('撤销（unset）的按图类路径不算；夹到导出上限', () => {
    expect(journalExportAdvice(binding({ min_raster_dpi_line_art: src(600, { unset: true }) }))).toBeNull()
    expect(journalExportAdvice(binding({ min_raster_dpi_line_art: src(5000) }), new Set(['line_art']))!.dpi).toBe(1200)
  })

  it('只升不降：全是照片（300）时用户默认 600 照旧是 600；默认 150 才抬到 300', () => {
    const a = journalExportAdvice(WILEY, new Set(['photo']))
    expect(applyJournalExport({ formats: ['png'], dpi: '600' }, a).dpi).toBe('600')
    expect(applyJournalExport({ formats: ['png'], dpi: '150' }, a).dpi).toBe('300')
  })

  it('没有按图类的路径、也没传图类：与之前逐字相同（v1 期刊零差异）', () => {
    expect(journalExportAdvice(ELSEVIER)).toEqual(journalExportAdvice(ELSEVIER, new Set(['photo'])))
    expect(journalExportAdvice(binding({ min_raster_dpi: src(350) }), new Set(['photo']))!.dpi).toBe(350)
  })
})

describe('submitExportDefaults：投稿保存的 ppi 初值跟实际图类（ADR 0227 §六）', () => {
  const b = binding({ min_raster_dpi_line_art: src(600), min_raster_dpi_photo: src(300) }) as never
  it('没传图类：最高一档 600；全是照片：不高于用户默认，仍不低于期刊最低；全是线条图 600', () => {
    expect(submitExportDefaults(b).ppi).toBe(600)
    expect(submitExportDefaults(b, new Set(['line_art'])).ppi).toBe(600)
    // 投稿默认 ppi 本身是 SUBMIT_PPI_DEFAULT：照片只要 300，只升不降，结果不会低于那个默认
    expect(submitExportDefaults(b, new Set(['photo'])).ppi).toBeGreaterThanOrEqual(300)
    expect(submitExportDefaults(b, new Set(['photo'])).ppi).toBeLessThanOrEqual(submitExportDefaults(b).ppi)
  })
})
