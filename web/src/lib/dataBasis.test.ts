/** 「依据」那一句（`basisOf`）：封闭句式、只拼后端给的数；没有 facts 不显示；没画的行按原因拆开。 */
import { describe, expect, it } from 'vitest'
import { basisOf } from './dataBasis'

type C = Parameters<typeof basisOf>[0]
const facts = (o: Partial<NonNullable<C['facts']>> = {}) => ({ rows: 40, drawn: 36, groups: null, n_min: null, n_max: null, x_values: null, ...o })
const mainKeys = (c: C) => basisOf(c)?.main.map((s) => s.key)

describe('basisOf：主句', () => {
  it('独立的坐标对按系列计数，一行可以给出不止一个点', () => {
    const values = { y: ['y[0]', 'y[1]'], pairs: [['x[0]', 'y[0]'], ['x[1]', 'y[1]']] }
    const base = { values, facts: facts({ rows: 15, drawn: 15, groups: 2, n_min: 6, n_max: 9 }) }
    for (const title_code of ['scatter', 'trend_facets', 'line_points']) {
      expect(basisOf({ title_code, ...base })?.main).toEqual([{ key: 'seriesRange', values: { k: 2, min: 6, max: 9 } }])
    }
    expect(basisOf({ title_code: 'scatter', values, facts: facts({ drawn: 10, groups: 2, n_min: 5, n_max: 5 }) })?.main)
      .toEqual([{ key: 'seriesEqual', values: { k: 2, n: 5 } }])
    expect(mainKeys({ title_code: 'scatter', values, facts: facts() })).toEqual(['plain'])
  })

  it('一个分箱一个点，正负偏差来自同一项的两列', () => {
    const shown = basisOf({
      title_code: 'points_err',
      values: { y: ['Rate'], bin_bounds: ['Energy LOW', 'Energy HIGH'] },
      error_column: 'stat +',
      error_lower_column: 'stat -',
      facts: facts({ rows: 3, drawn: 3 }),
    })!
    expect(shown.main).toEqual([{ key: 'rowsErr', values: { drawn: 3 } }])
    expect(shown.errColumn).toEqual({ key: 'errColumns', values: { columns: ['stat +', 'stat -'] } })
  })

  it('没有 facts：不显示（即使有没画的行）', () => {
    expect(basisOf({ title_code: 'points_mean', unplotted: { count: 3 } })).toBeNull()
    expect(basisOf({ title_code: 'points_mean', facts: null })).toBeNull()
  })

  it('构成图：堆叠柱每行一根柱、并排的柱每行 K 根柱（不按数值个数写）', () => {
    const values = { y: ['anatase_%', 'rutile_%', 'brookite_%'] }
    expect(basisOf({ title_code: 'stacked_bar', values, facts: facts({ rows: 5, drawn: 5 }) })!.main).toEqual([{ key: 'rowsBar', values: { drawn: 5 } }])
    expect(basisOf({ title_code: 'grouped_bar', values, facts: facts({ rows: 5, drawn: 5 }) })!.main).toEqual([{ key: 'rowsBars', values: { n: 5, k: 3 } }])
  })

  it('几个系列各带误差列：每行 K 个点 / K 根柱，误差来源写表里真有的列名；只有一个系列照旧', () => {
    const values = { y: ['A', 'B'] }
    const error_columns = [{ column: 'A_SD' }, { column: 'B_SD' }]
    const pts = basisOf({ title_code: 'points_err', values, error_columns, facts: facts({ rows: 5, drawn: 5 }) })!
    expect(pts.main).toEqual([{ key: 'rowsMulti', values: { n: 5, k: 2 } }])
    expect(pts.errColumn).toEqual({ key: 'errColumns', values: { columns: ['A_SD', 'B_SD'] } })
    expect(basisOf({ title_code: 'bar_err', values, error_columns, facts: facts({ rows: 5, drawn: 5 }) })!.main).toEqual([{ key: 'rowsBars', values: { n: 5, k: 2 } }])
    expect(basisOf({ title_code: 'points_err', values: { y: ['A'] }, error_column: 'A_SD', facts: facts({ rows: 5, drawn: 5 }) })!.main).toEqual([{ key: 'rowsErr', values: { drawn: 5 } }])
  })

  it('重复测量：均值与误差按几个个体算，测量值个数照旧写在主句里', () => {
    const b = basisOf({ title_code: 'line_band', facts: facts({ drawn: 29, x_values: 3, units: 3, unit_column: 'Sample_ID' }) })!
    expect(b.main).toEqual([{ key: 'xOnly', values: { drawn: 29, x: 3 } }])
    expect(b.unitMeans).toEqual({ key: 'unitMeans', values: { n: 3, column: 'Sample_ID' } })
    expect(basisOf({ title_code: 'line_band', facts: facts() })!.unitMeans).toBeNull()
  })

  it('热图：不给依据行', () => {
    expect(basisOf({ title_code: 'heatmap', values: { y: ['s1', 's2', 's3', 's4'] }, facts: facts({ rows: 7, drawn: 7 }) })).toBeNull()
    for (const code of ['heatmap_corr', 'heatmap_square']) expect(basisOf({ title_code: code, values: { y: ['a', 'b', 'c'] }, facts: facts({ rows: 3, drawn: 3 }) })).toBeNull()
  })

  it('占比图：一根 100% 的柱按数值个数写；部分 + 整体仍是每行一根柱', () => {
    const one = { y: ['count'], one_whole: true }
    expect(basisOf({ title_code: 'stacked_bar', values: one, facts: facts({ rows: 5, drawn: 5 }) })!.main).toEqual([{ key: 'plain', values: { drawn: 5 } }])
    const whole = { y: ['positive'], whole: 'total' }
    expect(basisOf({ title_code: 'stacked_bar', values: whole, facts: facts({ rows: 4, drawn: 4 }) })!.main).toEqual([{ key: 'rowsBar', values: { drawn: 4 } }])
  })

  it('有分组：每组一样多 / 不一样多', () => {
    expect(basisOf({ title_code: 'points_mean', facts: facts({ groups: 3, n_min: 8, n_max: 8 }) })!.main).toEqual([{ key: 'groupsEqual', values: { groups: 3, n: 8 } }])
    expect(basisOf({ title_code: 'box_points', facts: facts({ groups: 3, n_min: 8, n_max: 15 }) })!.main).toEqual([{ key: 'groupsRange', values: { groups: 3, min: 8, max: 15 } }])
  })

  it('趋势类：有分组时再接横轴取值；没有分组是一整句', () => {
    for (const code of ['line_points', 'line_band', 'line_units']) {
      expect(mainKeys({ title_code: code, facts: facts({ groups: 2, n_min: 18, n_max: 18, x_values: 6 }) })).toEqual(['groupsEqual', 'xAlso'])
      expect(mainKeys({ title_code: code, facts: facts({ groups: 2, n_min: 5, n_max: 9, x_values: 6 }) })).toEqual(['groupsRange', 'xAlso'])
      expect(basisOf({ title_code: code, facts: facts({ x_values: 6 }) })!.main).toEqual([{ key: 'xOnly', values: { drawn: 36, x: 6 } }])
    }
  })

  it('非趋势画法即使有 x_values 也不写横轴取值', () => {
    expect(mainKeys({ title_code: 'points_mean', facts: facts({ groups: 2, n_min: 18, n_max: 18, x_values: 6 }) })).toEqual(['groupsEqual'])
  })

  it('散点：「按 N 个点绘制，每行一个点」，不写分组', () => {
    for (const code of ['scatter', 'scatter_fit']) {
      expect(basisOf({ title_code: code, facts: facts({ groups: 2, n_min: 18, n_max: 18, x_values: 30 }) })!.main).toEqual([{ key: 'points', values: { drawn: 36 } }])
    }
  })

  it('其它没有分组的（单组分布）：「按 N 个数值绘制」', () => {
    expect(basisOf({ title_code: 'hist', facts: facts() })!.main).toEqual([{ key: 'plain', values: { drawn: 36 } }])
    expect(basisOf({ title_code: 'hist', facts: facts({ x_values: 6 }) })!.main).toEqual([{ key: 'plain', values: { drawn: 36 } }])
  })
})

describe('basisOf：没画的行', () => {
  const sk = (o: Partial<NonNullable<C['facts']>>, count = 0) => basisOf({ title_code: 'hist', facts: facts(o), unplotted: { count } })!.skipped

  it('只有缺值 / 只有不是数 / 两种都有', () => {
    expect(sk({ skipped_missing: 2, skipped_other: 0 }, 2)).toEqual({ key: 'skippedMissing', values: { count: 2 } })
    expect(sk({ skipped_missing: 0, skipped_other: 3 }, 3)).toEqual({ key: 'skippedOther', values: { count: 3 } })
    expect(sk({ skipped_missing: 2, skipped_other: 3 }, 5)).toEqual({ key: 'skippedBoth', values: { missing: 2, other: 3 } })
    expect(sk({ skipped_missing: 4 }, 4)).toEqual({ key: 'skippedMissing', values: { count: 4 } }) // 另一个没给 = 0
  })

  it('都是 0：没有这一句', () => {
    expect(sk({ skipped_missing: 0, skipped_other: 0 }, 0)).toBeNull()
    expect(sk({}, 0)).toBeNull()
  })

  it('旧响应没有拆开的两个数：按总数「另有 N 行未计入」', () => {
    expect(sk({}, 4)).toEqual({ key: 'skippedAll', values: { count: 4 } })
  })
})
