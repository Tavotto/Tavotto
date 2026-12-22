/** 样式刷（ADR 0250）：真的 WASM 内核跑在 Node 里，编码 → 规则 → 译回一起验。 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import fc from 'fast-check'
import { beforeAll, describe, expect, it } from 'vitest'
import type { Manifest } from '@/lib/api'
import type { PanelObject, PanelOverride } from '@/types/document'
import { loadStyleops, setStyleopsSource, type StyleopsKernel } from './styleops/kernel'
import { PALETTES } from './palette/catalog'
import { brushCatalogue, extractBrush, planBrush, type BrushItem, type BrushPlan } from './styleBrush'

let kernel: StyleopsKernel
beforeAll(async () => {
  setStyleopsSource(async () => new Uint8Array(readFileSync(path.resolve(process.cwd(), 'src/lib/styleops/styleops.wasm'))))
  kernel = (await loadStyleops())!
})

const f = (prop: string, type: string, value: unknown, more = {}) => ({ prop, type, value, ...more })
const el = (gid: string, role: string, label: string, editable: unknown[], more = {}) => ({ gid, role, label, bbox: [0, 0, 1, 1], draggable: false, editable, ...more })
const fig = (...elements: unknown[]) => ({ stem: 'a', size_mm: [80, 60], elements }) as unknown as Manifest
/** scale = 页面大小 / 脚本大小 */
const panel = (overrides: PanelOverride[] = [], scale = 1) =>
  ({ id: 'p', type: 'panel', fileId: 'a.pdf', fileKind: 'pdf', x: 0, y: 0, w: 80 * scale, h: 60 * scale, nativeW: 80, nativeH: 60, overrides }) as PanelObject
const lines = (colors: string[], width = 1) =>
  fig(...colors.map((c, k) => el(`l${k}`, 'line', `曲线 ${k}`, [f('color', 'color', c), f('linewidth', 'number', width, { min: 0.1, max: 10 })])))
const item = (role: string, prop: string, value: unknown, only?: BrushItem['only']): BrushItem => ({ id: `${role}${prop}${only?.index ?? ''}`, role, prop, value, on: true, ...(only ? { only } : {}) })
const plan = (items: BrushItem[], m: Manifest, p = panel()) => planBrush(kernel, items, p, m)!
const applied = (m: Manifest, r: BrushPlan) => ({
  ...m,
  elements: m.elements.map((e) => ({ ...e, editable: e.editable.map((x) => { const hit = r.patches.find((q) => q.gid === e.gid && q.prop === x.prop); return hit ? { ...x, value: hit.value } : x }) })),
}) as Manifest
const colorsOf = (m: Manifest) => m.elements.map((e) => e.editable.find((x) => x.prop === 'color')?.value)

describe('planBrush', () => {
  it('配色按次序对应；多出来的保持原样；撞色的换成腾出来的旧颜色，不合并', () => {
    const palette = [item('line', 'color', ['#111111', '#222222'])]
    const m = lines(['#a00000', '#b00000', '#c00000'])
    const r = plan(palette, m)
    expect(colorsOf(applied(m, r))).toEqual(['#111111', '#222222', '#c00000'])
    expect(r.extra).toBe(1)
    const clash = lines(['#a00000', '#b00000', '#111111'])
    expect(colorsOf(applied(clash, plan(palette, clash)))).toEqual(['#111111', '#222222', '#a00000'])
  })

  const mixed = (line: string[], dots: string[]) =>
    fig(
      ...line.map((c, k) => el(`l${k}`, 'line', `线 ${k}`, [f('color', 'color', c)])),
      ...dots.map((c, k) => el(`s${k}`, 'scatter', `点 ${k}`, [f('facecolor', 'color', c)])),
    )
  const all = (m: Manifest) => m.elements.map((e) => String(e.editable[0].value))

  it('拟合线不会被刷成与没动的散点同一种颜色：换用下一种；没有下一种就不写并报出来', () => {
    const m = mixed(['#e06000'], ['#111111'])
    const r = plan([item('line', 'color', ['#111111', '#222222'])], m)
    expect(all(applied(m, r))).toEqual(['#222222', '#111111'])
    const none = plan([item('line', 'color', ['#111111'])], m)
    expect(none.patches).toEqual([])
    expect(none.clash).toHaveLength(1)
    // 本来就同色、用户明确统一、或散点也由样式刷决定：照做
    expect(plan([item('line', 'color', ['#111111'])], mixed(['#111111'], ['#111111'])).clash).toEqual([])
    expect(plan([item('line', 'color', '#111111')], m).patches).toHaveLength(1)
    expect(all(applied(m, plan([item('line', 'color', ['#333333']), item('scatter', 'facecolor', ['#333333'])], m)))).toEqual(['#333333', '#333333'])
  })

  it('任意配色（可带重复）、单条指定与散点叠在一起：原本不同的颜色都不会变成一种', () => {
    const c = fc.constantFrom('#000001', '#000002', '#000003', '#000004', '#000005')
    fc.assert(
      fc.property(fc.array(c, { minLength: 1, maxLength: 4 }), fc.array(c, { minLength: 1, maxLength: 3 }), fc.array(c, { minLength: 1, maxLength: 4 }), fc.array(fc.tuple(c, fc.nat(3)), { maxLength: 2 }), (line, dots, colors, some) => {
        const m = mixed(line, dots)
        const items = [item('line', 'color', colors), ...some.map(([v, k]) => item('line', 'color', v, { name: `线 ${k}`, index: k }))]
        const next = applied(m, plan(items, m))
        const [a, b] = [all(m), all(next)]
        a.forEach((x, i) => a.forEach((y, j) => { if (x !== y) expect(b[i]).not.toBe(b[j]) }))
      }),
      { numRuns: 1500 },
    )
  })

  it('没有报撞色时，再套一次不变：一串配色，或逐条指定', () => {
    const c = fc.constantFrom('#000001', '#000002', '#000003', '#000004', '#000005')
    const items = fc.oneof(
      fc.uniqueArray(c, { minLength: 1, maxLength: 4 }).map((v) => [item('line', 'color', v)]),
      fc.uniqueArray(fc.tuple(c, fc.nat(3)), { minLength: 1, maxLength: 4, selector: (x) => x[1] }).map((l) => l.map(([v, k]) => item('line', 'color', v, { name: `线 ${k}`, index: k }))),
    )
    fc.assert(
      fc.property(fc.array(c, { minLength: 4, maxLength: 4 }), fc.array(c, { minLength: 1, maxLength: 3 }), items, (line, dots, list) => {
        const m = mixed(line, dots)
        const first = plan(list, m)
        if (!first.clash.length) expect(plan(list, applied(m, first)).patches).toEqual([])
      }),
      { numRuns: 1500 },
    )
  })

  it('避不开撞色就整项不套用，并报出来', () => {
    const r = plan([item('line', 'color', ['#111111', '#222222'])], lines(['#a00000', '#a00000', '#111111', '#222222']))
    expect(r.patches).toEqual([])
    expect(r.clash).toHaveLength(1)
  })

  it('pt 按页面大小换算；目标不收的值不写；没有这类元素的报「没对上」', () => {
    expect(plan([item('line', 'linewidth', 2)], lines(['#a00000']), panel([], 0.5)).patches).toEqual([{ gid: 'l0', prop: 'linewidth', value: 4 }])
    const r = plan([item('line', 'linewidth', 20), item('title', 'fontsize', 8)], lines(['#a00000']))
    expect(r.patches).toEqual([])
    expect(r.missed.map((i) => i.prop)).toEqual(['linewidth', 'fontsize'])
  })

  it('散点面积按缩放比的平方换算：0.5 的图上吸取、套到原大的图是四分之一面积，套回原图不变', () => {
    const dots = fig(el('s0', 'scatter', '点', [f('size', 'number', 100, { min: 1, max: 400 })]))
    const half = panel([{ gid: 's0', prop: 'size', value: 100 }], 0.5)
    const { items } = extractBrush(half, dots)
    expect(items.map((i) => i.value)).toEqual([25])
    expect(plan(items, dots).patches).toMatchObject([{ prop: 'size', value: 25 }])
    expect(plan(items, dots, half).patches).toEqual([])
    expect(brushCatalogue([{ panel: half, manifest: dots }]).get('scatter')).toMatchObject([{ value: 25, min: 0.25, max: 100 }])
  })

  it('只对某一个的优先于全部；没有同名的按次序并计数；移除的项不套用', () => {
    const m = lines(['#a00000', '#b00000'])
    const r = plan([item('line', 'linewidth', 3, { name: '曲线 1', index: 0 }), item('line', 'linewidth', 2)], m)
    expect(r.patches.map((x) => x.value)).toEqual([2, 3])
    expect(plan([item('line', 'linewidth', 3, { name: '别的', index: 1 })], m)).toMatchObject({ byOrder: 1, patches: [{ gid: 'l1' }] })
    expect(plan([{ ...item('line', 'linewidth', 3), on: false }], m).patches).toEqual([])
  })

  it('装饰线不参与配色', () => {
    const m = fig(el('ref', 'line', '参考线', [f('color', 'color', '#000000')], { palette_series: false }), el('l', 'line', '曲线', [f('color', 'color', '#a00000')]))
    expect(plan([item('line', 'color', ['#111111'])], m).patches).toEqual([{ gid: 'l', prop: 'color', value: '#111111' }])
  })

  it('内核没给结果时一处都不写', () => {
    expect(planBrush(() => null, [item('line', 'linewidth', 3)], panel(), lines(['#a00000']))).toBeNull()
  })

  it('任意两张图：吸取再套用，重复套用不变、只写样式刷里有的、不同颜色不合并', () => {
    const color = fc.constantFrom('#111111', '#222222', '#333333', '#444444', '#555555')
    const width = fc.double({ min: 0.2, max: 5, noNaN: true })
    fc.assert(
      fc.property(fc.uniqueArray(color, { minLength: 1, maxLength: 5 }), fc.array(color, { minLength: 1, maxLength: 5 }), width, width, fc.double({ min: 0.3, max: 3, noNaN: true }), fc.boolean(), (src, dst, w1, w2, scale, asPalette) => {
        const from = lines(src, w1)
        const got = extractBrush(panel([], scale), from).items
        const items = asPalette ? [...got.filter((i) => i.prop !== 'color'), item('line', 'color', src)] : got
        const m = lines(dst, w2)
        const r = plan(items, m)
        const next = applied(m, r)
        expect(plan(items, next).patches).toEqual([])
        for (const q of r.patches) expect(items.some((i) => i.prop === q.prop)).toBe(true)
        if (!asPalette) return
        const [a, b] = [colorsOf(m), colorsOf(next)]
        a.forEach((x, i) => a.forEach((y, j) => expect(x === y || b[i] !== b[j]).toBe(true)))
      }),
      { numRuns: 400 },
    )
  })
})

describe('逐根改过颜色的柱组', () => {
  const bars = (cs: string[], extra = {}) => fig(el('s', 'bar_series', '柱形系列 1', [f('facecolor', 'color', '#000000')], extra), ...cs.map((c, k) => el(`s.bar_${k}`, 'bar', `柱 ${k + 1}`, [f('facecolor', 'color', c)])))
  const by = (cs: string[]) => panel(cs.map((value, k) => ({ gid: `s.bar_${k}`, prop: 'facecolor', value })))
  const colors = (m: Manifest) => m.elements.slice(1).map((e) => e.editable[0].value)

  it('吸取成一张「柱形系列」卡，颜色一种不少，不拆成一根柱一张', () => {
    const cs = ['#111111', '#222222', '#333333']
    expect(extractBrush(by(cs), bars(cs)).items).toMatchObject([{ role: 'bar_series', prop: 'facecolor', value: cs }])
    // 脚本分了两组、其中一组又被改成两种：三种都在
    expect(extractBrush(by(cs), bars(cs, { palette_groups: [0, 0, 1] })).items[0].value).toEqual(cs)
  })

  it('套到逐根改过的柱组上：写在每根柱上，两种颜色仍是两种', () => {
    const cs = ['#a00000', '#b00000', '#a00000']
    const m = bars(cs)
    const r = plan([item('bar_series', 'facecolor', ['#111111', '#222222'])], m, by(cs))
    const next = applied(m, r)
    expect(colors(next)).toEqual(['#111111', '#222222', '#111111'])
    expect(plan([item('bar_series', 'facecolor', ['#111111', '#222222'])], next, by(colors(next) as string[])).patches).toEqual([])
  })
})

describe('内置色系补色', () => {
  const okabe = PALETTES.find((p) => p.id === 'okabe-ito')!.colors
  const greys = (n: number) => Array.from({ length: n }, (_, k) => `#a0a0${(k + 16).toString(16)}`)
  const bars = (cs: string[]) => fig(
    el('s', 'bar_series', '柱形系列 1', [f('facecolor', 'color', cs[0])], { palette_groups: cs.map((_, k) => k) }),
    ...cs.map((c, k) => el(`s.bar_${k}`, 'bar', `柱 ${k + 1}`, [f('facecolor', 'color', c)])),
  )
  const barsOf = (m: Manifest) => m.elements.slice(1).map((e) => e.editable[0].value)
  const color = (m: Manifest, table?: Parameters<typeof extractBrush>[2]) => extractBrush(panel(), m, table).items.filter((i) => i.prop === 'color' || i.prop === 'facecolor')

  it('3 根柱的配色刷到 6 根柱：全部来自同一色系，再套一次不变', () => {
    const items = color(bars(okabe.slice(0, 3)))
    expect(items).toMatchObject([{ value: okabe.slice(0, 3), scheme: 'okabe-ito' }])
    const m = bars(greys(6))
    const next = applied(m, plan(items, m))
    expect(barsOf(next)).toEqual(okabe.slice(0, 6))
    expect(plan(items, m).extra).toBe(0)
    expect(plan(items, next).patches).toEqual([])
  })

  it('3 条曲线刷到 6 条也一样；目标图同名的曲线换了次序，颜色仍不重复', () => {
    const items = color(lines([...okabe.slice(0, 3)]))
    expect(items).toHaveLength(3)
    const m = lines(greys(6))
    expect(colorsOf(applied(m, plan(items, m)))).toEqual(okabe.slice(0, 6))
    expect(plan(items, m).missed).toEqual([])
    const turned = { ...m, elements: m.elements.map((e, k) => ({ ...e, label: `曲线 ${5 - k}` })) } as Manifest
    const got = colorsOf(applied(turned, plan(items, turned)))
    expect(got.slice(3)).toEqual([okabe[2], okabe[1], okabe[0]])
    expect(new Set(got).size).toBe(6)
    expect(got.every((c) => okabe.includes(c as string))).toBe(true)
  })

  it('改过的那一种照用，其余的从色系里补，不重复', () => {
    const mine = [okabe[0], '#123456', okabe[2]]
    const m = bars(greys(6))
    const got = barsOf(applied(m, plan(color(bars(mine)), m)))
    expect(got).toEqual([...mine, okabe[1], okabe[3], okabe[4]])
  })

  it('色系也不够：剩下的保持原样并计数，不循环', () => {
    const m = bars(greys(10))
    const r = plan(color(bars(okabe.slice(0, 3))), m)
    expect(barsOf(applied(m, r))).toEqual([...okabe, ...greys(10).slice(okabe.length)])
    expect(r.extra).toBe(10 - okabe.length)
  })

  it('不是内置色系的不补；统一颜色不补；只改过一条的不替其余的补；移除的那一条不碰', () => {
    const m = lines(greys(4))
    expect(color(bars(['#111111', '#222222', '#333333']))[0].scheme).toBeUndefined()
    expect(plan([{ ...item('line', 'color', okabe[0]), scheme: 'okabe-ito' }], m).patches).toHaveLength(4)
    const one = extractBrush(panel([{ gid: 'l1', prop: 'color', value: okabe[1] }]), lines([...okabe.slice(0, 3)])).items
    expect(one).toHaveLength(1)
    expect(one[0].scheme).toBeUndefined()
    const items = color(lines([...okabe.slice(0, 3)])).map((i, k) => ({ ...i, on: k !== 1 }))
    const got = colorsOf(applied(m, plan(items, m)))
    expect([got[0], got[1], got[2]]).toEqual([okabe[0], greys(4)[1], okabe[2]])
  })

  it('配色记录里写着的色系优先，只有一种颜色也认', () => {
    const table = { version: 1, scheme: 'okabe-ito', keys: [], owned: [{ panel: 'p', gid: 'l0', prop: 'color', value: okabe[0] }] } as unknown as Parameters<typeof extractBrush>[2]
    const items = color(lines([okabe[0]]), table)
    expect(items[0].scheme).toBe('okabe-ito')
    const m = lines(greys(3))
    expect(colorsOf(applied(m, plan(items, m)))).toEqual(okabe.slice(0, 3))
    const same = lines(['#a0a0a0', '#a0a0a0'])
    expect(new Set(colorsOf(applied(same, plan(items, same)))).size).toBe(1)
  })

  it('目标图几条线同色、配色有两种：一次补齐，再套一次不变', () => {
    const items = [{ ...item('line', 'color', okabe.slice(0, 2)), scheme: 'okabe-ito' }]
    const m = lines(['#a0a0a0', '#a0a0a0', '#a0a0a0'])
    const next = applied(m, plan(items, m))
    expect(colorsOf(next)).toEqual(okabe.slice(0, 3))
    expect(plan(items, next).patches).toEqual([])
  })

  it('任意目标与散点：补色不合并颜色，再套一次不变', () => {
    const c = fc.constantFrom(...okabe, '#111111', '#222222')
    fc.assert(
      fc.property(fc.integer({ min: 2, max: 4 }), fc.array(c, { minLength: 1, maxLength: 7 }), fc.array(c, { maxLength: 3 }), fc.boolean(), (n, dst, dots, asBars) => {
        const items = asBars ? [{ ...item('line', 'color', okabe.slice(0, n)), scheme: 'okabe-ito' }] : color(lines([...okabe.slice(0, n)]))
        const m = fig(...lines(dst).elements, ...dots.map((v, k) => el(`s${k}`, 'scatter', `点 ${k}`, [f('facecolor', 'color', v)])))
        const r = plan(items, m)
        const next = applied(m, r)
        const [a, b] = [m, next].map((x) => x.elements.map((e) => String(e.editable[0].value)))
        a.forEach((x, i) => a.forEach((y, j) => { if (x !== y) expect(b[i]).not.toBe(b[j]) }))
        if (!r.clash.length) expect(plan(items, next).patches).toEqual([])
      }),
      { numRuns: 1500 },
    )
  })
})

describe('extractBrush', () => {
  it('有修改只取改过的，没有修改取当前外观；不带走文字与位置', () => {
    const m = fig(el('t', 'title', '标题', [f('fontsize', 'number', 10), f('weight', 'enum', 'bold'), f('text', 'text', 'x')]))
    const edited = extractBrush(panel([{ gid: 't', prop: 'fontsize', value: 10 }, { gid: 't', prop: 'text', value: 'x' }], 0.5), m)
    expect(edited).toMatchObject({ from: 'edits', items: [{ prop: 'fontsize', value: 5 }] })
    const look = extractBrush(panel(), m)
    expect(look.from).toBe('look')
    expect(look.items.map((i) => i.prop).sort()).toEqual(['fontsize', 'weight'])
  })

  it('逐柱分色的柱组记成一串颜色，一种都不少', () => {
    const cs = ['#1b3a6b', '#c0562a', '#4a7c59', '#8c6d31']
    const m = fig(
      el('s', 'bar_series', '柱形系列 1', [f('facecolor', 'color', cs[0])], { palette_groups: cs.map((_, k) => k) }),
      ...cs.map((c, k) => el(`s.bar_${k}`, 'bar', `柱 ${k + 1}`, [f('facecolor', 'color', c)])),
    )
    const got = extractBrush(panel(), m).items.find((i) => i.role === 'bar_series')
    expect(got?.value).toEqual(cs)
  })
})
