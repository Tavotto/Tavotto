/** 投稿核对的色彩模式行（ADR 0218 第 4 期 color_mode）：静态 PDF 素材的前提、结论与那一行的写法 */
import { describe, expect, it } from 'vitest'
import type { SubmissionCheckRequirement } from './api'
import { embedsStaticPdf, judgeColorRows } from './journalColors'
import { rowEntry, rowResult, rowWant } from './submitRows'
import type { FigureDocument, PanelObject } from '@/types/document'

const req = (color_mode: SubmissionCheckRequirement['color_mode'], value: string[] = ['RGB']): SubmissionCheckRequirement => ({
  id: 'v2:a',
  aliases: [],
  check: null,
  relation: 'in',
  value,
  unit: null,
  strength: 'required',
  stage: 'any',
  source_state: 'confirm',
  color_mode,
  conditions: {},
  origin: { catalog: 'v2', subject: 'color_mode', fact_id: 'a', quote: 'q', link: 'https://example.invalid' },
  state: 'confirm',
  per_canvas: [],
})

const panel = (p: Partial<PanelObject>): PanelObject => ({
  id: 'o1', type: 'panel', fileId: 'a.pdf', fileKind: 'pdf', nativeW: 80, nativeH: 60, x: 0, y: 0, w: 80, h: 60, overrides: [], ...p,
})
const doc = (...objects: PanelObject[]) => ({ page: { w: 180, h: 120 }, objects }) as unknown as FigureDocument

describe('静态 PDF 素材', () => {
  it('磁盘上的 PDF 原样嵌进页面才算', () => {
    expect(embedsStaticPdf(doc(panel({})))).toBe(true)
    expect(embedsStaticPdf(doc(panel({ script: 'a.py' })))).toBe(true) // 有脚本、没改过：导出的仍是原件
  })
  it('要重画的、隐藏的、别的形态不算', () => {
    expect(embedsStaticPdf(doc(panel({ script: 'a.py', overrides: [{ gid: 'figure', prop: 'frame', value: 'savefig' }] })))).toBe(false)
    expect(embedsStaticPdf(doc(panel({ hidden: true })))).toBe(false)
    expect(embedsStaticPdf(doc(panel({ fileId: 'a.png', fileKind: 'raster' })))).toBe(false)
    expect(embedsStaticPdf(doc(panel({ fileId: 'a.svg', fileKind: 'svg' })))).toBe(false)
    expect(embedsStaticPdf(doc(panel({ fileId: 'runtime:x', fileKind: 'runtime' })))).toBe(false)
  })
})

describe('judgeColorRows', () => {
  it('收 RGB：判为符合', () => {
    const [r] = judgeColorRows([req('rgb')], 'pdf', false)
    expect([r.source_state, r.state, rowResult(r, undefined)]).toEqual(['preflight', 'pass', '符合'])
  })
  it('收 RGB 但存成 PDF 且有静态 PDF：不说符合；存成位图一定是 RGB，照说', () => {
    const reqs = [req('rgb')]
    expect(judgeColorRows(reqs, 'pdf', true)).toBe(reqs)
    for (const format of ['tiff', 'png'] as const) expect(judgeColorRows(reqs, format, true)[0].state).toBe('pass')
  })
  it('只要 CMYK：仍待确认，带上要另行转换', () => {
    const [r] = judgeColorRows([req('cmyk', ['CMYK'])], 'pdf', false)
    expect([r.source_state, r.state, r.needs_conversion]).toEqual(['confirm', 'confirm', true])
  })
  it('存成 PDF 且带静态 PDF 时量不到，不写；存成位图一定是 RGB，照写', () => {
    const reqs = [req('cmyk', ['CMYK'])]
    expect(judgeColorRows(reqs, 'pdf', true)).toBe(reqs)
    expect(judgeColorRows(reqs, 'tiff', true)[0].needs_conversion).toBe(true)
  })
  it('没有归类的行原样', () => {
    const reqs = [req(null, ['grayscale'])]
    expect(judgeColorRows(reqs, 'pdf', false)).toBe(reqs)
  })
  it('只对印刷版要求的：「想要什么」写清印刷版', () => {
    const r = req('print_cmyk', ['CMYK'])
    expect(rowWant(r, rowEntry(r, null))).toBe('印刷版 CMYK')
  })
})
