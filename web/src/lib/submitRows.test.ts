import { describe, expect, it } from 'vitest'
import type { SubmissionCheckRequirement } from './api'
import { fixLabel, rowEntry, rowName, rowPath, rowResult, rowWant } from './submitRows'

const req = (partial: Partial<SubmissionCheckRequirement>): SubmissionCheckRequirement => ({
  id: 'v1:page_columns#single',
  aliases: [],
  check: 'width_final',
  relation: 'eq',
  value: 89,
  unit: 'mm',
  strength: 'unspecified',
  stage: 'any',
  source_state: 'preflight',
  conditions: { column: 'single' },
  origin: { catalog: 'v1', path: 'page_columns', quote: 'q', link: 'https://example.invalid', retrieved: '2026-10-31' },
  state: 'choose',
  per_canvas: [],
  ...partial,
})

const figs = new Map([
  ['c1', 1],
  ['c2', 2],
  ['c3', 3],
  ['c4', 4],
])

describe('投稿核对的一行', () => {
  it('原文是一段宽度的：叫「图宽」、写成一段，不叫「最小宽度」', () => {
    const r = req({
      check: 'width_min', relation: 'interval', value: { lower: 80, upper: 180 }, conditions: {},
      origin: { catalog: 'v2', subject: 'width', quote: 'q', link: 'https://example.invalid', retrieved: '2026-12-25' },
    })
    expect([rowName(r), rowWant(r, rowEntry(r, null))]).toEqual(['图宽', '80–180 mm'])
  })

  it('几张图结果不一样时逐类点名，一样时只说状态', () => {
    const r = req({
      per_canvas: [
        { canvas: 'c1', state: 'fixed' },
        { canvas: 'c2', state: 'fixed' },
        { canvas: 'c3', state: 'choose' },
        { canvas: 'c4', state: 'fixed' },
      ],
    })
    expect(rowResult(r, undefined, figs)).toBe('图 1、2、4 已改，图 3 等你选')
    const same = req({ state: 'pass', per_canvas: [{ canvas: 'c1', state: 'pass' }, { canvas: 'c2', state: 'pass' }] })
    expect(rowResult(same, undefined, figs)).toBe('符合')
    expect(rowResult(r, 'acked', figs)).toBe('看过了')
    const over = req({ state: 'confirm', per_canvas: [{ canvas: 'c1', state: 'pass' }, { canvas: 'c2', state: 'confirm', over: true }] })
    expect(rowResult(over, undefined, figs)).toBe('图 2 超过上限')
    expect(rowResult(over, undefined, new Map([['c2', 1]]))).toBe('超过上限')
    const under = req({ state: 'confirm', per_canvas: [{ canvas: 'c1', state: 'pass' }, { canvas: 'c2', state: 'confirm', under: true }] })
    expect(rowResult(under, undefined, figs)).toBe('图 2 小于下限')
    expect(rowResult(under, undefined, new Map([['c2', 1]]))).toBe('小于下限')
  })

  it('栏宽带栏名；上限 / 下限 / 名单各有说法', () => {
    const entry = rowEntry(req({}), null)
    expect(rowWant(req({}), entry)).toBe('单栏 89 mm')
    const max = req({ check: 'font_size_max', relation: 'lte', value: 7, unit: 'pt', conditions: {} })
    expect(rowWant(max, rowEntry(max, null))).toBe('不大于 7 pt')
    const fam = req({ check: 'font_family', relation: 'in', value: ['Helvetica', 'Arial'], unit: null, conditions: {} })
    expect(rowWant(fam, rowEntry(fam, null))).toBe('Helvetica、Arial')
  })

  it('分图标签那条的名字；v2 的出处路径照「需要你确认」的合成写法', () => {
    const label = req({
      check: null,
      relation: 'eq',
      value: 8,
      unit: 'pt',
      conditions: { text_role: 'panel_label' },
      origin: { catalog: 'v2', fact_id: 'nat-1', subject: 'font_size', quote: 'q', link: '', retrieved: '' },
    })
    expect(rowName(label)).toBe('子图标签字号')
    expect(rowPath(label)).toBe('v2.font_size_pt')
    expect(rowName({ ...label, conditions: {}, origin: { catalog: 'v2', subject: 'figure_guidance_text' } })).toBe('原文要求')
    expect(rowEntry(label, null)[1]).toMatchObject({ src: 'v2:nat-1', fact_id: 'nat-1', affects: 'preflight' })
  })

  it('按钮上的字', () => {
    expect(fixLabel({ op: 'canvas.width', width_mm: 89 })).toBe('改到 89 mm')
    expect(fixLabel({ op: 'text.size', size_pt: 7 })).toBe('改成 7 pt')
    expect(fixLabel({ op: 'text.family', family: 'Arial' })).toBe('换成 Arial')
    expect(fixLabel({ op: 'line.width', width_pt: 0.5 })).toBe('加粗到 0.5 pt')
  })
})
