/** 投稿核对的单个图文件大小行（ADR 0218 第 4 期 file_size_max）：按真实字节判、何时不下结论、报告那一格 */
import { describe, expect, it } from 'vitest'
import type { SubmissionCheckRequirement } from './api'
import { judgeFileSizeRows } from './journalFileSize'
import { buildSubmitReport, savedFileOf, type SubmitSavedFile } from './submitReport'
import { rowEntry, rowName, rowResult, rowWant } from './submitRows'

/** 10 MB、lte：后端给的两条线 */
const req = (): SubmissionCheckRequirement => ({
  id: 'v2:a',
  aliases: [],
  check: 'file_size_max',
  relation: 'lte',
  value: 10,
  unit: 'MB',
  strength: 'required',
  stage: 'any',
  source_state: 'confirm',
  file_size: { pass_max: 10_000_000, over_above: 10_485_760 },
  conditions: {},
  origin: { catalog: 'v2', subject: 'figure_file_size', fact_id: 'a', quote: 'q', link: 'https://example.invalid' },
  state: 'confirm',
  per_canvas: [],
})

const file = (canvasId: string, bytes?: number, status: 'done' | 'failed' = 'done'): SubmitSavedFile => ({
  canvasId,
  name: `${canvasId}.tiff`,
  status,
  manifest: null,
  mm: null,
  ...(bytes === undefined ? {} : { bytes }),
})

const judge = (...files: SubmitSavedFile[]) => judgeFileSizeRows([req()], files)[0]

describe('judgeFileSizeRows', () => {
  it('两条线：≤ 十进制才符合，> 二进制才超过，之间不下结论', () => {
    const at = (bytes: number) => {
      const r = judge(file('c1', bytes))
      return [r.state, r.per_canvas[0].over === true]
    }
    expect(at(10_000_000)).toEqual(['pass', false])
    expect(at(10_000_001)).toEqual(['confirm', false])
    expect(at(10_485_760)).toEqual(['confirm', false])
    expect(at(10_485_761)).toEqual(['confirm', true])
  })
  it('全部在上限内才符合；通过的行进判过的那一组', () => {
    expect([judge(file('c1', 1), file('c2', 2)).source_state, judge(file('c1', 1), file('c2', 2)).state]).toEqual(['preflight', 'pass'])
    for (const second of [file('c2'), file('c2', undefined, 'failed'), file('c2', 20_000_000)]) {
      expect(judge(file('c1', 1), second).state).toBe('confirm')
    }
    expect(judge().state).toBe('confirm')
  })
  it('超过的按图点名', () => {
    const r = judge(file('c1', 1), file('c2', 20_000_000))
    expect(rowResult(r, undefined, new Map([['c1', 1], ['c2', 2]]))).toBe('图 2 超过上限')
  })
  it('撤掉结论回到原样；别的行与没变化时回同一个数组', () => {
    const [back] = judgeFileSizeRows([judge(file('c1', 1))], null)
    expect(back).toMatchObject({ source_state: 'confirm', state: 'confirm', per_canvas: [] })
    const plain = [req()]
    expect(judgeFileSizeRows(plain, null)).toBe(plain)
    const other = [{ ...req(), file_size: null }]
    expect(judgeFileSizeRows(other, [file('c1', 99_000_000)])).toBe(other)
  })
  it('名字、要求与出处卡条目', () => {
    const r = req()
    expect([rowName(r), rowWant(r, rowEntry(r, null))]).toEqual(['单个文件大小', '不大于 10 MB'])
    expect(rowWant({ ...r, relation: 'lt' }, rowEntry(r, null))).toBe('不大于 10 MB')
  })
  it('回执的字节数带到保存结果里', () => {
    const out = { format: 'tiff', name: 'a.tiff', status: 'done' as const, bytes: 123, dimensions: { px: null, mm: null }, url: null, vector: false, replaced: false, error: null }
    expect(savedFileOf('c1', out, 'a').bytes).toBe(123)
    expect(savedFileOf('c1', { ...out, bytes: null }, 'a').bytes).toBeUndefined()
  })
})

describe('核对报告那一格', () => {
  const result = (r: SubmissionCheckRequirement) =>
    buildSubmitReport({
      journal: { id: 'j', label: 'J' },
      date: '2026-12-25',
      canvases: [
        { id: 'c1', name: 'A', pageMm: [89, 60] },
        { id: 'c2', name: 'B', pageMm: [89, 60] },
      ],
      bases: ['Figure 1', 'Figure 2'],
      format: 'tiff',
      requirements: [r],
      done: { 'v2:a': 'acked' },
      isJudged: (x) => x.source_state === 'preflight',
      v1Sources: null,
      assetBase: '',
    }).items[0].result
  it('量出来的结论盖过保存前的「看过了」；不下结论时照旧', () => {
    expect(result(judge(file('c1', 1), file('c2', 20_000_000)))).toBe('图 2 超过上限')
    expect(result(judge(file('c1', 1), file('c2', 2)))).toBe('符合')
    expect(result(judge(file('c1', 10_100_000), file('c2', 2)))).toBe('作者看过了')
    expect(result(req())).toBe('作者看过了')
  })
})
