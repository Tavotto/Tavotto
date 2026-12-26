/** 投稿核对的色彩模式行（ADR 0218 第 4 期 color_mode）：静态 PDF 素材的前提、结论与那一行的写法 */
import { describe, expect, it } from 'vitest'
import type { SubmissionCheckRequirement } from './api'
import { embedsStaticPdf, judgeColorRows, judgeSavedColorRows, savesAsCmyk } from './journalColors'
import { isOutOfLimit } from './submitRows'
import type { SubmitSavedFile } from './submitReport'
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
    const [r] = judgeColorRows([req('rgb')], 'pdf', false, 'rgb')
    expect([r.source_state, r.state, rowResult(r, undefined)]).toEqual(['preflight', 'pass', '符合'])
  })
  it('收 RGB 但存成 PDF 且有静态 PDF：不说符合；存成位图一定是 RGB，照说', () => {
    const reqs = [req('rgb')]
    expect(judgeColorRows(reqs, 'pdf', true, 'rgb')).toBe(reqs)
    for (const format of ['tiff', 'png'] as const) expect(judgeColorRows(reqs, format, true, 'rgb')[0].state).toBe('pass')
  })
  it('只要 CMYK：仍待确认，带上要另行转换', () => {
    const [r] = judgeColorRows([req('cmyk', ['CMYK'])], 'pdf', false, 'rgb')
    expect([r.source_state, r.state, r.needs_conversion]).toEqual(['confirm', 'confirm', true])
  })
  it('存成 PDF 且带静态 PDF 时量不到，不写；存成位图一定是 RGB，照写', () => {
    const reqs = [req('cmyk', ['CMYK'])]
    expect(judgeColorRows(reqs, 'pdf', true, 'rgb')).toBe(reqs)
    expect(judgeColorRows(reqs, 'tiff', true, 'rgb')[0].needs_conversion).toBe(true)
  })
  it('没有归类的行原样', () => {
    const reqs = [req(null, ['grayscale'])]
    expect(judgeColorRows(reqs, 'pdf', false, 'rgb')).toBe(reqs)
  })
  it('只对印刷版要求的：「想要什么」写清印刷版', () => {
    const r = req('print_cmyk', ['CMYK'])
    expect(rowWant(r, rowEntry(r, null))).toBe('印刷版 CMYK')
  })
})

const file = (canvasId: string, colorSpace?: 'cmyk' | 'rgb', status: SubmitSavedFile['status'] = 'done'): SubmitSavedFile => ({
  canvasId, name: `${canvasId}.pdf`, status, manifest: null, mm: null, colorSpace,
})
const willConvert = () => judgeColorRows([req('cmyk', ['CMYK'])], 'pdf', false, 'cmyk')

describe('保存时转 CMYK（ADR 0256）', () => {
  it('只有「只收 CMYK」、选 CMYK、格式是 PDF / TIFF 才转', () => {
    expect(savesAsCmyk([req('cmyk')], 'pdf', 'cmyk')).toBe(true)
    expect(savesAsCmyk([req('cmyk')], 'tiff', 'cmyk')).toBe(true)
    expect(savesAsCmyk([req('cmyk')], 'png', 'cmyk')).toBe(false)
    expect(savesAsCmyk([req('cmyk')], 'pdf', 'rgb')).toBe(false)
    expect(savesAsCmyk([req('print_cmyk'), req('rgb'), req(null)], 'pdf', 'cmyk')).toBe(false)
  })
  it('保存之前仍待确认；带静态 PDF 也照写（素材一起转、按成品核）', () => {
    for (const staticPdf of [false, true]) {
      const [r] = judgeColorRows([req('cmyk', ['CMYK'])], 'pdf', staticPdf, 'cmyk')
      expect([r.will_convert, r.needs_conversion, r.state]).toEqual([true, undefined, 'confirm'])
    }
    const [png] = judgeColorRows([req('cmyk', ['CMYK'])], 'png', false, 'cmyk')
    expect([png.will_convert, png.needs_conversion]).toEqual([undefined, true])
  })
  it('全部成品量出来是 CMYK 才通过', () => {
    const [r] = judgeSavedColorRows(willConvert(), [file('a', 'cmyk'), file('b', 'cmyk')])
    expect([r.state, r.source_state, r.saved_color, rowResult(r, undefined)]).toEqual(['pass', 'preflight', 'cmyk', '符合'])
  })
  it('有一张还是 RGB：点名那一张，不说符合', () => {
    const [r] = judgeSavedColorRows(willConvert(), [file('a', 'cmyk'), file('b', 'rgb')])
    expect([r.state, r.saved_color, isOutOfLimit(r), rowResult(r, undefined, new Map([['a', 1], ['b', 2]]))]).toEqual([
      'confirm', 'rgb', true, '图 2 未能转为 CMYK',
    ])
  })
  it('回执没带量测值、有图没导出、一张都没有：不下结论（不凭请求说符合）', () => {
    const reqs = willConvert()
    for (const files of [[], [file('a', 'cmyk'), file('b')], [file('a', 'cmyk'), file('b', 'cmyk', 'failed')], null]) {
      expect(judgeSavedColorRows(reqs, files)).toBe(reqs)
    }
  })
  it('撤掉结论后回到保存之前', () => {
    const before = willConvert()
    const saved = judgeSavedColorRows(before, [file('a', 'cmyk')])
    expect(judgeSavedColorRows(saved, null)[0]).toEqual(before[0])
  })
})
