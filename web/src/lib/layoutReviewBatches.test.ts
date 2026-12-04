import { describe, expect, it } from 'vitest'
import { elementRectOnPage } from '@/canvas/elementGeometry'
import type { ReviewComment } from '@/lib/api'
import { renderKeyOf, type RenderState } from '@/store/renderStore'
import type { CanvasObject, PanelObject } from '@/types/document'
import { layoutReviewBatches, pageBoxToFigureBox, type PlacedInput } from './layoutReviewBatches'

const page = { w: 180, h: 120 }
const panel = (id: string, extra: Partial<PanelObject> = {}): PanelObject =>
  ({
    id,
    type: 'panel',
    fileId: `${id}.py`,
    fileKind: 'pdf',
    script: `${id}.py`,
    x: 10,
    y: 10,
    w: 80,
    h: 60,
    nativeW: 80,
    nativeH: 60,
    overrides: [],
    ...extra,
  }) as PanelObject

const comment = (id: string, anchor: ReviewComment['anchor'], resolved = false): ReviewComment => ({
  id,
  v: 1,
  anchor,
  author: '审阅者',
  text: `意见 ${id}`,
  resolved,
  created_at: '2026-12-04T00:00:00Z',
  replies: [],
})

const placedOf = (cs: ReviewComment[], placement: PlacedInput['placement'] = 'region'): PlacedInput[] =>
  cs.map((c, i) => ({ comment: c, n: i + 1, placement: c.anchor.kind === 'overall' ? 'overall' : c.anchor.kind === 'element' ? 'element' : placement }))

const renderWith = (objs: PanelObject[], elements: Record<string, { gid: string; bbox: [number, number, number, number] }[]>): Pick<RenderState, 'byKey' | 'latest'> => ({
  byKey: Object.fromEntries(objs.map((o) => [renderKeyOf(o), { manifest: { elements: (elements[o.id] ?? []).map((e) => ({ ...e, editable: [] })) } }])) as unknown as RenderState['byKey'],
  latest: {},
})

describe('页面比例框 → 图内比例框（裁剪 × 旋转 × 翻转）', () => {
  const crop = { x: 0.1, y: 0.2, w: 0.7, h: 0.6 }
  const cases: Partial<PanelObject>[] = []
  for (const rotation of [0, 90, 180, 270] as const)
    for (const flipH of [false, true])
      for (const flipV of [false, true])
        for (const c of [undefined, crop]) {
          const swap = rotation === 90 || rotation === 270
          cases.push({ rotation, flipH, flipV, crop: c, w: swap ? 60 : 80, h: swap ? 80 : 60 })
        }
  it.each(cases.map((c, i) => [i, c] as const))('第 %i 组：与画布的正向落位互逆', (_, extra) => {
    const p = panel('p1', extra)
    // 一个落在可见区域里的图内框：正向（画布落位）→ 页面比例 → 反算回来应当原样
    const fig: [number, number, number, number] = [0.3, 0.35, 0.2, 0.15]
    const r = elementRectOnPage(p, fig)
    const pageBox: [number, number, number, number] = [r.x / page.w, r.y / page.h, r.w / page.w, r.h / page.h]
    const back = pageBoxToFigureBox(p, pageBox, page)!
    expect(back).not.toBeNull()
    back.forEach((v, i) => expect(v).toBeCloseTo(fig[i], 6))
  })
  it('落在图外的框 = null', () => {
    expect(pageBoxToFigureBox(panel('p1'), [0.9, 0.9, 0.05, 0.05], page)).toBeNull()
  })
})

describe('按图拆开', () => {
  const a = panel('a', { x: 0, y: 0, w: 90, h: 60 })
  const b = panel('b', { x: 90, y: 0, w: 90, h: 60 })
  const raster = panel('r', { x: 0, y: 60, w: 90, h: 60, fileKind: 'raster', script: null })
  const objects: CanvasObject[] = [a, b, raster]
  const render = renderWith([a, b, raster], { a: [{ gid: 'legend', bbox: [0.6, -0.1, 0.3, 0.3] }], b: [{ gid: 'axes_0', bbox: [0.1, 0.1, 0.8, 0.8] }] })

  it('元素意见去它那张图、gid 换成图内的、框取当前元素表并裁进画面；面板框本身 = 那张图的整体意见', () => {
    const out = layoutReviewBatches(
      placedOf([comment('c1', { kind: 'element', gid: 'a::legend', box: [0, 0, 0.1, 0.1] }), comment('c2', { kind: 'element', gid: 'b', box: [0.5, 0, 0.5, 0.5] })]),
      objects,
      render,
      page,
      1,
    )
    expect(out.map((x) => x.panelId)).toEqual(['a', 'b'])
    expect(out[0].comments[0].anchor).toEqual({ kind: 'element', gid: 'legend', box: [0.6, 0, expect.closeTo(0.3, 9), expect.closeTo(0.2, 9)] })
    expect(out[0].numbers).toEqual({ c1: 1 })
    expect(out[1].comments[0].anchor).toEqual({ kind: 'overall' })
    expect(out[1].numbers).toEqual({ c2: 2 })
  })

  it('区域意见按中心落在哪张图；落在交不出去的图（位图）或图外的不分派', () => {
    const out = layoutReviewBatches(
      placedOf([
        comment('r1', { kind: 'region', box: [0.6, 0.1, 0.1, 0.1] }), // 中心在 b
        comment('r2', { kind: 'region', box: [0.1, 0.7, 0.1, 0.1] }), // 中心在位图上
      ]),
      [a, b, raster, panel('off', { x: 500, y: 500 })],
      render,
      page,
      1,
    )
    expect(out.map((x) => x.panelId)).toEqual(['b'])
    expect(out[0].comments.map((c) => c.id)).toEqual(['r1'])
    expect(out[0].comments[0].anchor.kind).toBe('region')
  })

  it('整页整体意见随每张能交出去的图都发一份、记进 shared；已处理 / 原位置已变化的不发', () => {
    const placed: PlacedInput[] = [
      { comment: comment('o1', { kind: 'overall' }), n: 1, placement: 'overall' },
      { comment: comment('o2', { kind: 'overall' }, true), n: 2, placement: 'overall' },
      { comment: comment('m1', { kind: 'region', box: [0.1, 0.1, 0.1, 0.1] }), n: 3, placement: 'moved' },
      { comment: comment('e1', { kind: 'element', gid: 'b::axes_0', box: [0, 0, 1, 1] }), n: 4, placement: 'element' },
    ]
    const out = layoutReviewBatches(placed, objects, render, page, 1)
    expect(out.map((x) => [x.panelId, x.comments.map((c) => c.id), x.shared])).toEqual([
      ['a', ['o1'], ['o1']],
      ['b', ['o1', 'e1'], ['o1']],
    ])
  })

  it('旧版本上留的意见不交（与单图按 share_id 取最新版本同一口径）', () => {
    const old = { ...comment('v1', { kind: 'overall' }), v: 1 }
    const now = { ...comment('v2', { kind: 'overall' }), v: 2 }
    const out = layoutReviewBatches(placedOf([old, now]), objects, render, page, 2)
    expect(out.map((x) => x.comments.map((c) => c.id))).toEqual([['v2'], ['v2']])
  })

  it('那张图的元素表还没到：按 gid 的面板前缀认图、框按页面框反算，意见不丢', () => {
    const out = layoutReviewBatches(
      placedOf([comment('e9', { kind: 'element', gid: 'a::axes_0.legend', box: [0.3, 0.1, 0.1, 0.1] })]),
      objects,
      { byKey: {}, latest: {} },
      page,
      1,
    )
    expect(out.map((x) => x.panelId)).toEqual(['a'])
    expect(out[0].comments[0].anchor).toMatchObject({ kind: 'element', gid: 'axes_0.legend' })
  })

  it('没有一条能分派 = 空（胶囊不出现）', () => {
    expect(layoutReviewBatches(placedOf([comment('x', { kind: 'element', gid: 'r', box: [0, 0, 1, 1] })]), objects, render, page, 1)).toEqual([])
  })
})
