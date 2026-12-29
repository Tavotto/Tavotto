/** 一键排版响应的形状核对：规范改动码是封闭集合，没见过的码 = 整份响应形状不对（与备注码同一风格） */
import { afterEach, describe, expect, it } from 'vitest'
import { quickLayoutPlan, type QuickLayoutRequest } from './api'

const realFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = realFetch
})

const req: QuickLayoutRequest = {
  panels: [],
  fixed: [],
  page: { w: 100, h: 100, margin: 0 },
  target: 'double',
  gap_mm: 3,
  profile: {},
  label_pt: 8,
  fix_spec: true,
  columns: null,
  canvas: 'fit',
}
const okBody = (extra: Record<string, unknown> = {}) => ({
  ok: true,
  panels: [],
  labels: [],
  notes: [],
  spec_changes: [],
  page: { w: 100, h: 50 },
  replay_required: false,
  ...extra,
})
const serve = (body: unknown) => {
  globalThis.fetch = (async () => new Response(JSON.stringify(body), { status: 200 })) as typeof fetch
}

describe('quickLayoutPlan 形状核对', () => {
  it('协调字号由本次请求选择，旧调用不带字段', async () => {
    const calls: QuickLayoutRequest[] = []
    globalThis.fetch = async (_url, init) => {
      calls.push(JSON.parse(String(init?.body)) as QuickLayoutRequest)
      return new Response(JSON.stringify(okBody()), { status: 200 })
    }
    await quickLayoutPlan(req)
    await quickLayoutPlan({ ...req, match_axis_text: true })
    expect(calls[0]).not.toHaveProperty('match_axis_text')
    expect(calls[1]).toEqual({ ...calls[0], match_axis_text: true })
  })

  it('最小绘图区短边可缺省，只接受正毫米值', async () => {
    serve(okBody({ small_plot_mm: 5.5 }))
    const out = await quickLayoutPlan(req)
    expect(out.ok && out.small_plot_mm).toBe(5.5)
    for (const small_plot_mm of [0, -2, true, '5mm']) {
      serve(okBody({ small_plot_mm }))
      await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
    }
  })

  it.each(['legend_overlap', 'no_axes', 'unreadable'])('失败体的 why=%s 认得，不当坏响应', async (why) => {
    serve({ ok: false, code: 'not_converged', why })
    await expect(quickLayoutPlan(req)).resolves.toMatchObject({ ok: false, why })
  })

  it('页高建议只能是正的毫米数，旧响应可以不带', async () => {
    serve(okBody({ height_advice_mm: 210 }))
    const out = await quickLayoutPlan(req)
    expect(out.ok && out.height_advice_mm).toBe(210)
    for (const height_advice_mm of [0, -2, true, '210mm']) {
      serve(okBody({ height_advice_mm }))
      await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
    }
  })

  it('合法的规范改动码通过', async () => {
    serve(okBody({ spec_changes: ['font_family', 'font_size', 'line_width', 'tick_direction', 'legend_frame', 'text_weight', 'other'] }))
    const res = await quickLayoutPlan(req)
    expect(res.ok && res.spec_changes.length).toBe(7)
  })

  it('没见过的规范改动码：整份当形状不对', async () => {
    serve(okBody({ spec_changes: ['font_size', 'colour'] }))
    await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
  })

  it('整页编号 index：缺席或 0–25 的整数通过，其余整份当形状不对', async () => {
    const body = (index?: unknown) =>
      okBody({
        panels: [{ key: 'p', patches: [], box: [0, 0, 10, 10], index }],
        labels: [{ key: 'p', x: 1, y: 1, index }],
      })
    for (const good of [undefined, 0, 25]) {
      serve(body(good))
      expect((await quickLayoutPlan(req)).ok).toBe(true)
    }
    for (const bad of [-1, 26, 1.5, 'a']) {
      serve(body(bad))
      await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
    }
  })

  it('缺 spec_changes / 不是数组：形状不对', async () => {
    const { spec_changes: _drop, ...rest } = okBody()
    serve(rest)
    await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
    serve(okBody({ spec_changes: 'font_size' }))
    await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
  })

  it('grid：缺席 / null 都通过（缺席归一成 null）；自洽的网格通过', async () => {
    serve(okBody())
    const a = await quickLayoutPlan(req)
    expect(a.ok && a.grid).toBeNull()
    serve(okBody({ grid: null }))
    expect((await quickLayoutPlan(req)) as { grid: unknown }).toMatchObject({ grid: null })
    const grid = { rows: 1, cols: 2, cells: { a: [0, 0], b: [0, 1] }, col_ratios: [1, 1], row_ratios: [1] }
    serve(okBody({ grid }))
    expect((await quickLayoutPlan(req)) as { grid: unknown }).toMatchObject({ grid })
  })

  it('grid 形状不对（比例数与行列数不符 / 格子越界 / 非正权重）：整份当形状不对', async () => {
    const bad = [
      { rows: 1, cols: 2, cells: { a: [0, 0] }, col_ratios: [1], row_ratios: [1] },
      { rows: 1, cols: 2, cells: { a: [0, 2] }, col_ratios: [1, 1], row_ratios: [1] },
      { rows: 1, cols: 2, cells: { a: [0, 0] }, col_ratios: [1, 0], row_ratios: [1] },
      { rows: 1, cols: 2, cells: 'x', col_ratios: [1, 1], row_ratios: [1] },
    ]
    for (const grid of bad) {
      serve(okBody({ grid }))
      await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
    }
  })

  it('失败码 page_too_small 在闭集里；没见过的码不在', async () => {
    serve({ ok: false, code: 'page_too_small' })
    expect(await quickLayoutPlan(req)).toEqual({ ok: false, code: 'page_too_small' })
    serve({ ok: false, code: 'nope' })
    await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
  })

  it('失败体的 why：只认 legend_overlap，其余整份当形状不对', async () => {
    serve({ ok: false, code: 'not_converged', refs: ['p1'], why: 'legend_overlap' })
    expect(await quickLayoutPlan(req)).toEqual({ ok: false, code: 'not_converged', refs: ['p1'], why: 'legend_overlap' })
    serve({ ok: false, code: 'not_converged', refs: ['p1'], why: 'something_else' })
    await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
  })
})

describe('quickLayoutPlan grid.per_row', () => {
  const grid = (extra: Record<string, unknown>) => ({
    rows: 2,
    cols: 6,
    cells: { a: [0, 0], b: [0, 2], c: [0, 4], d: [1, 0], e: [1, 3] },
    col_ratios: [1, 1, 1, 1, 1, 1],
    row_ratios: [1, 1],
    ...extra,
  })
  it('每行几张：与行数对得上才通过', async () => {
    serve(okBody({ grid: grid({ per_row: [3, 2] }) }))
    expect(await quickLayoutPlan(req)).toMatchObject({ ok: true, grid: { per_row: [3, 2] } })
    serve(okBody({ grid: grid({ per_row: [3] }) }))
    await expect(quickLayoutPlan(req)).rejects.toMatchObject({ code: 'bad_shape' })
  })
})
