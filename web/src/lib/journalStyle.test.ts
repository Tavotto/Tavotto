/**
 * 「按期刊调整样式」的判据（`lib/journalStyle`，用户 2026-11-11 拍板：字号抬下限、压上限、字体换期刊接受的、线宽抬下限）。
 */
import { describe, expect, it } from 'vitest'
import { journalStyleEdits, journalStyleTargets, type JournalStyleInput, type JournalStyleTargets } from './journalStyle'
import type { JournalFieldSource } from './journals'
import { pagePtLens } from './stylePresets'
import type { PanelObject } from '@/types/document'

const src = (value: unknown, extra: Partial<JournalFieldSource> = {}) => ({ value, unset: false, ...extra }) as JournalFieldSource
const T = (over: Partial<JournalStyleTargets> = {}): JournalStyleTargets => ({
  journal: 'J',
  minPt: null,
  maxPt: null,
  latin: null,
  minLinePt: null,
  ...over,
})
const lensAt = (k: number) => pagePtLens({ nativeW: 80, nativeH: 60, w: 80 * k, h: 60 * k } as PanelObject)

/** `observed`：role → prop → 各元素的值（缩放比 1），展开成逐元素的输入 */
type Seen = Record<string, Record<string, unknown[]>>
const elements = (observed: Seen, scale = 1) =>
  Object.entries(observed).flatMap(([role, props]) =>
    Object.entries(props).flatMap(([prop, values]) =>
      values.map((value, i) => ({ panel: 'a', gid: `${role}_${i}`, role, prop, value, lens: lensAt(scale), protected: false })),
    ),
  )
const input = (
  over: Partial<JournalStyleInput> & { observed?: Seen; annotationSizes?: number[] } = {},
): JournalStyleInput => ({
  style: over.style ?? null,
  elements: over.elements ?? elements(over.observed ?? {}),
  texts: (over.annotationSizes ?? []).map((sizePt, i) => ({ id: `t${i}`, sizePt })),
  renderable: over.renderable ?? ['DejaVu Sans', 'Arial', 'Times New Roman'],
})
const edits = (i: JournalStyleInput, t: JournalStyleTargets | null) => journalStyleEdits(i, t).edits
const written = (i: JournalStyleInput, t: JournalStyleTargets) =>
  journalStyleEdits(i, t).patches.map((p) => `${p.gid}=${p.value}`)

describe('journalStyleTargets', () => {
  it('从绑定里的出处取数：推荐 / 区间也算，unset 不算；没有可调的 = null', () => {
    const t = journalStyleTargets({
      journalRef: { label: 'Acta Materialia' },
      journalSources: {
        min_effective_font_size_pt: src(7, { affects: 'advice', qualifier: 'typical' }),
        'font_family.latin_accepted': src(['Arial', 'Helvetica']),
        'info.min_line_width_pt': src(0.5, { unset: true }),
      },
    })!
    expect(t).toEqual({ journal: 'Acta Materialia', minPt: 7, maxPt: null, latin: ['Arial', 'Helvetica'], minLinePt: null })
    expect(journalStyleTargets({ journalRef: { label: 'x' }, journalSources: {} })).toBeNull()
    expect(journalStyleTargets(null)).toBeNull()
  })

  it('上下限写反了：字号不调', () => {
    const t = journalStyleTargets({
      journalRef: { label: 'x' },
      journalSources: { min_effective_font_size_pt: src(9), max_font_size_pt: src(7), 'info.min_line_width_pt': src(0.5) },
    })!
    expect(t.minPt).toBeNull()
    expect(t.maxPt).toBeNull()
  })
})

describe('journalStyleEdits', () => {
  it('字号：只改低于下限的那几个；合要求的一个不动', () => {
    const i = input({ observed: { ticks: { fontsize: [8, 8, 6] }, axis_label: { fontsize: [9, 9] } } })
    expect(edits(i, T({ minPt: 7 }))).toEqual([{ kind: 'element', role: 'ticks', prop: 'fontsize', value: 7, from: 6 }])
    expect(written(i, T({ minPt: 7 }))).toEqual(['ticks_2=7'])
  })

  it('低于下限改到下限，高于上限改到上限；同一角色两边都出界归成两条', () => {
    const i = input({ observed: { title: { fontsize: [12, 6, 8] } } })
    expect(written(i, T({ minPt: 7, maxPt: 9 }))).toEqual(['title_0=9', 'title_1=7'])
    expect(edits(i, T({ minPt: 7, maxPt: 9 })).map((e) => [e.from, e.value])).toEqual([[12, 9], [6, 7]])
  })

  it('样式只改它自己写着且出界的值；没写的不往里加', () => {
    const i = input({
      style: { element: { title: { fontsize: 12 }, legend: { fontsize: 7 } }, annotation: { sizePt: 4 } },
      observed: { title: { fontsize: [12] }, legend: { fontsize: [5] }, ticks: { fontsize: [4] } },
    })
    expect(journalStyleEdits(i, T({ minPt: 5, maxPt: 7 })).styleWrites).toEqual([
      { kind: 'element', role: 'title', prop: 'fontsize', value: 7 },
      { kind: 'annotation', prop: 'sizePt', value: 5 },
    ])
  })

  it('画布标注逐条抬下限，不压上限', () => {
    const r = journalStyleEdits(input({ annotationSizes: [5, 5, 14] }), T({ minPt: 7, maxPt: 8 }))
    expect(r.texts).toEqual([{ id: 't0', sizePt: 7 }, { id: 't1', sizePt: 7 }])
    expect(r.edits).toEqual([{ kind: 'annotation', prop: 'sizePt', value: 7, from: 5 }])
  })

  it('线宽：只抬不压；0 宽的那一条不动，同角色别的照样抬', () => {
    const i = input({ observed: { line: { linewidth: [0, 0.3, 1.2] }, axes: { spine_linewidth: [0] } } })
    expect(written(i, T({ minLinePt: 0.5 }))).toEqual(['line_1=0.5'])
  })

  it('缩放过的子图按页面上的值判，写回脚本值；用户手改过的保留', () => {
    const i = input({ elements: elements({ ticks: { fontsize: [10, 20] } }, 0.5) })
    expect(written(i, T({ minPt: 7 }))).toEqual(['ticks_0=14'])
    i.elements[0].protected = true
    const r = journalStyleEdits(i, T({ minPt: 7 }))
    expect(r.edits).toEqual([])
    expect(r.kept).toEqual([{ panel: 'a', gid: 'ticks_0', prop: 'fontsize' }])
  })

  it('换算舍入后已经是此刻的值：算改好了，不再报', () => {
    // 缩放 2.5 下限 7：脚本值 2.8 → 页面 7
    expect(edits(input({ elements: elements({ ticks: { fontsize: [2.8] } }, 2.5) }), T({ minPt: 7 }))).toEqual([])
  })

  it('字体：不在期刊列表里的换成列表里第一个本机画得出的；大小写不敏感', () => {
    const i = input({ observed: { ticks: { fontfamily: ['DejaVu Sans'] }, title: { fontfamily: [['arial', 'sans-serif']] } } })
    expect(edits(i, T({ latin: ['Helvetica', 'Arial'] }))).toEqual([
      { kind: 'element', role: 'ticks', prop: 'fontfamily', value: 'Arial', from: 'DejaVu Sans' },
    ])
  })

  it('字体：期刊列的一个都画不出 → 不换', () => {
    const i = input({ observed: { ticks: { fontfamily: ['DejaVu Sans'] } }, renderable: ['DejaVu Sans'] })
    expect(edits(i, T({ latin: ['Helvetica'] }))).toEqual([])
  })

  it('没有期刊目标 = 空', () => {
    expect(edits(input({ observed: { ticks: { fontsize: [4] } } }), null)).toEqual([])
  })
})
