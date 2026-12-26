/**
 * SVG 局部样式预览的适配器——断言全部打在**真实 matplotlib 输出**上
 * （fixture 由 scripts/dump_svg_fixture.py 生成）。
 *
 * 要看护的是「我们对 matplotlib 输出形状的理解」，而这恰恰是最容易想当然的
 * 地方：颜色不在 gid 根节点上、alpha 是分开的 fill-opacity/stroke-opacity、
 * 线宽等于默认值时 stroke-width 根本不输出、文字默认黑色时连 fill 都没有。
 * 手写 fixture 只能验证想象，所以这里用真产物。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { queryAllOf } from '@/test/requireOne'
import { MATPLOTLIB_SVG } from './__fixtures__/matplotlibSvg'
import {
  adapterFor,
  applyStyleEdit,
  applyStyleEditInto,
  canPreviewStyle,
  canStyleEditApply,
  restoreStyleEdits,
  unitsPerPt,
  type StyleEdit,
} from './svgStyle'

let root: SVGSVGElement

beforeEach(() => {
  document.body.innerHTML = `<div id="host">${MATPLOTLIB_SVG}</div>`
  root = document.querySelector('svg')!
})

const node = (gid: string) => document.querySelector(`[id="${gid}"]`)!
const ctx = { unitsPerPt: 1 }

it('native target归属不扩大proxy适配器语义，普通单gid调用保留原行为', () => {
  expect(adapterFor('errorbar', 'linewidth')).toBe('strokeWidth')
  expect(adapterFor('errorbar', 'linewidth', { mapped: true, semanticGidPresent: true })).toBeNull()
  expect(adapterFor('bar_series', 'facecolor', { mapped: true, semanticGidPresent: false })).toBeNull()
  expect(adapterFor('bar_series', 'facecolor', { mapped: true, semanticGidPresent: true })).toBe('fill')
})

/**
 * CSSOM 会把颜色规范化（`#1f77b4` 读回来是 `rgb(31, 119, 180)`，浏览器与
 * jsdom 一致）。断言两边都过一遍同一台机器，写起来才还是人看得懂的十六进制。
 */
const css = (v: string): string => {
  const probe = document.createElement('span')
  probe.style.setProperty('color', v)
  return probe.style.getPropertyValue('color') || v
}

/** 子树里所有声明了某条样式的叶子，方便断言「改了哪些、没改哪些」 */
const declared = (gid: string, prop: string): string[] => {
  const el = node(gid)
  const out: string[] = []
  for (const n of [el, ...Array.from(el.querySelectorAll('*'))]) {
    const v = (n as SVGElement).style?.getPropertyValue(prop)
    if (v) out.push(v.trim())
  }
  return out
}

/** declared() 的颜色版：期望值写十六进制，比较前两边一起规范化 */
const colors = (gid: string, prop: string): string[] =>
  declared(gid, prop).map((v) => (v === 'none' ? v : css(v)))
const hex = (...v: string[]): string[] => v.map((x) => (x === 'none' ? x : css(x)))

/** 改一条 → 断言 → 还原 → 断言回到原样，一步到位 */
function roundTrip(gid: string, kind: Parameters<typeof applyStyleEdit>[1], value: unknown) {
  const before = node(gid).outerHTML
  const edits = applyStyleEdit(node(gid), kind, value, ctx)
  const after = node(gid).outerHTML
  return {
    edits,
    after,
    restore: () => {
      restoreStyleEdits(edits)
      expect(node(gid).outerHTML).toBe(before)
    },
  }
}

/* ------------------------------ 能力表本身 -------------------------------- */

describe('能力表是白名单', () => {
  it('表里没有的 role/prop 一律不支持（默认不预览）', () => {
    expect(canPreviewStyle('line', 'color')).toBe(true)
    // 会重排 / 改路径 / 改栅格内容的，一个都不给
    expect(canPreviewStyle('text', 'fontsize')).toBe(false)
    expect(canPreviewStyle('text', 'fontfamily')).toBe(false)
    expect(canPreviewStyle('text', 'weight')).toBe(false)
    expect(canPreviewStyle('line', 'marker')).toBe(false)
    expect(canPreviewStyle('line', 'linestyle')).toBe(false)
    expect(canPreviewStyle('scatter', 'size')).toBe(false)
    expect(canPreviewStyle('scatter', 'marker')).toBe(false)
    expect(canPreviewStyle('bar_series', 'bar_width')).toBe(false)
    expect(canPreviewStyle('axes', 'xlim')).toBe(false)
    expect(canPreviewStyle('axes', 'position')).toBe(false)
    expect(canPreviewStyle('colorbar', 'cmap')).toBe(false)
    // patch 的样式在表里，但**「填充」那个开关不在**：空心 patch 的 SVG 是
    // `fill: none`，把它换成颜色是新增语义，通用规则不许，只能回退后端
    expect(canPreviewStyle('patch', 'facecolor')).toBe(true)
    expect(canPreviewStyle('patch', 'fill')).toBe(false)
    expect(canPreviewStyle('patch', 'linestyle')).toBe(false)
    expect(canPreviewStyle('legend', 'ncol')).toBe(false)
    expect(canPreviewStyle('legend', 'fontsize')).toBe(false)
    expect(canPreviewStyle('图上没有的角色', 'color')).toBe(false)
  })

  it('image.alpha 明确不支持：透明度被烤进 PNG 栅格，SVG 上没有旋钮', () => {
    expect(canPreviewStyle('image', 'visible')).toBe(true)
    expect(canPreviewStyle('image', 'alpha')).toBe(false)
    expect(canPreviewStyle('image', 'cmap')).toBe(false)
  })
})

/* -------------------------------- 描边类 ---------------------------------- */

describe('line', () => {
  it('color 只作用于 stroke，不会把 fill: none 填成实心', () => {
    expect(colors('axes_0.lines_0', 'stroke')).toEqual(hex('#1f77b4'))
    const t = roundTrip('axes_0.lines_0', 'stroke', '#ff0000')
    expect(colors('axes_0.lines_0', 'stroke')).toEqual(hex('#ff0000'))
    // fill 本来是 none，绝不能被写成颜色
    expect(colors('axes_0.lines_0', 'fill')).toEqual(['none'])
    t.restore()
  })

  it('linewidth 写 stroke-width，且按 pt→user unit 换算', () => {
    expect(declared('axes_0.lines_0', 'stroke-width')).toEqual(['1.5'])
    const t = roundTrip('axes_0.lines_0', 'strokeWidth', 4)
    expect(declared('axes_0.lines_0', 'stroke-width')).toEqual(['4'])
    t.restore()

    const scaled = applyStyleEdit(node('axes_0.lines_0'), 'strokeWidth', 4, { unitsPerPt: 2 })
    expect(declared('axes_0.lines_0', 'stroke-width')).toEqual(['8'])
    restoreStyleEdits(scaled)
    expect(declared('axes_0.lines_0', 'stroke-width')).toEqual(['1.5'])
  })

  it('alpha 写 stroke-opacity（描边类没有 fill，不该凭空多一条 fill-opacity）', () => {
    const t = roundTrip('axes_0.lines_0', 'opacity', 0.3)
    expect(declared('axes_0.lines_0', 'stroke-opacity')).toEqual(['0.3'])
    expect(declared('axes_0.lines_0', 'fill-opacity')).toEqual([])
    t.restore()
  })

  it('visible 只在 gid 根节点上写 display，还原后属性整条消失', () => {
    const el = node('axes_0.lines_0') as SVGElement
    const edits = applyStyleEdit(el, 'display', false, ctx)
    expect(el.style.display).toBe('none')
    restoreStyleEdits(edits)
    expect(el.getAttribute('style')).toBeNull()
  })
})

/* ------------------------------ 带标记的曲线 ------------------------------ */

// matplotlib 的真实产物（`plot(x, y, "-o", color="#112233", mfc=...)`）：连线、标记模板、逐颗 `<use>`
function markedLine(face: string | null, edge: string | null): Element {
  const host = document.createElement('div')
  const useStyle = [face && `fill: ${face}`, edge && `stroke: ${edge}`].filter(Boolean).join('; ')
  host.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg"><g id="l">
    <path d="M 0 0 L 9 9" style="fill: none; stroke: #112233; stroke-width: 1.5"/>
    <defs><path id="m" d="M 0 3 L 3 0 z"${edge ? ` style="stroke: ${edge}"` : ''}/></defs>
    <g><use href="#m" style="${useStyle}"/></g></g></svg>`
  return host.querySelector('g')!
}

const paintOf = (root: Element) => {
  const use = root.querySelector('use') as SVGElement
  return {
    line: (root.querySelector(':scope > path') as SVGElement).style.stroke,
    face: use.style.fill,
    edge: use.style.stroke,
  }
}

const templateStroke = (root: Element) => (root.querySelector('defs path') as SVGElement).style.stroke

describe('曲线改色时的标记', () => {
  const recolor = (root: Element, markers: { face: boolean; edge: boolean }) =>
    applyStyleEdit(root, 'stroke', '#ff0000', { ...ctx, markers })
  const rgb = (hex: string) => {
    const probe = document.createElement('div')
    probe.style.color = hex
    return probe.style.color
  }
  const red = rgb('#ff0000')
  const own = rgb('#112233')
  const orange = rgb('#ff8800')

  it('跟着曲线色的面色与描边一起变，还原后逐字节回到原样', () => {
    const root = markedLine('#112233', '#112233')
    const before = root.outerHTML
    const edits = recolor(root, { face: true, edge: true })
    expect(paintOf(root)).toEqual({ line: red, face: red, edge: red })
    restoreStyleEdits(edits)
    expect(root.outerHTML).toBe(before)
  })

  it('只有面色（描边宽为 0）也跟着变', () => {
    const root = markedLine('#112233', null)
    recolor(root, { face: true, edge: false })
    expect(paintOf(root)).toEqual({ line: red, face: red, edge: '' })
  })

  it('另设了面色的标记保持原样', () => {
    const root = markedLine('#ff8800', '#112233')
    recolor(root, { face: false, edge: true })
    expect(paintOf(root)).toEqual({ line: red, face: orange, edge: red })
  })

  it('另设了描边色的标记保持原样', () => {
    const root = markedLine('#112233', '#ff8800')
    recolor(root, { face: true, edge: false })
    expect(paintOf(root)).toEqual({ line: red, face: red, edge: orange })
    expect(templateStroke(root)).toBe(orange)
  })

  it('只有标记、没有连线的曲线也能预览', () => {
    const root = markedLine('#112233', '#112233')
    root.querySelector(':scope > path')!.remove()
    expect(canStyleEditApply(root, 'stroke', '#ff0000', { ...ctx, markers: { face: true, edge: true } })).toBe(true)
    recolor(root, { face: true, edge: true })
    expect((root.querySelector('use') as SVGElement).style.fill).toBe(red)
  })

  it('模板与图例、别的曲线合用时，只有这条曲线的标记变色', () => {
    const root = markedLine('#112233', '#112233')
    const svg = root.closest('svg')!
    svg.insertAdjacentHTML('beforeend', '<g><use href="#m" style="fill: #112233; stroke: #112233"/></g>')
    const before = svg.outerHTML
    const edits = recolor(root, { face: true, edge: true })
    // 模板让出描边色，颜色由各自的 <use> 决定
    expect(templateStroke(root)).toBe('inherit')
    const other = svg.lastElementChild!.firstElementChild as SVGElement
    expect([other.style.fill, other.style.stroke]).toEqual([own, own])
    expect(paintOf(root)).toEqual({ line: red, face: red, edge: red })
    restoreStyleEdits(edits)
    expect(svg.outerHTML).toBe(before)
  })

  it('模板在别的曲线那一组里时，这条曲线的描边照样能预览', () => {
    const root = markedLine('#112233', '#112233')
    const svg = root.closest('svg')!
    svg.insertAdjacentHTML('beforeend', '<g id="second"><use href="#m" style="stroke: #112233"/></g>')
    const second = svg.querySelector('#second')!
    applyStyleEdit(second, 'stroke', '#ff0000', { ...ctx, markers: { face: true, edge: true } })
    expect(templateStroke(root)).toBe('inherit')
    expect((second.firstElementChild as SVGElement).style.stroke).toBe(red)
    expect(paintOf(root).edge).toBe(own)
  })

  it('拿不到跟随事实时照旧只改描边', () => {
    const root = markedLine('#112233', '#112233')
    applyStyleEdit(root, 'stroke', '#ff0000', ctx)
    expect(paintOf(root)).toEqual({ line: red, face: own, edge: red })
  })
})

/* --------------------------------- 柱形 ----------------------------------- */

describe('bar', () => {
  it('facecolor 改 fill、edgecolor 改 stroke，互不串味', () => {
    expect(colors('axes_0.barseries_0.bar_0', 'fill')).toEqual(hex('#ff7f0e'))
    expect(colors('axes_0.barseries_0.bar_0', 'stroke')).toEqual(hex('#333333'))

    const f = roundTrip('axes_0.barseries_0.bar_0', 'fill', '#00ff00')
    expect(colors('axes_0.barseries_0.bar_0', 'fill')).toEqual(hex('#00ff00'))
    expect(colors('axes_0.barseries_0.bar_0', 'stroke')).toEqual(hex('#333333'))
    f.restore()

    const s = roundTrip('axes_0.barseries_0.bar_0', 'stroke', '#0000ff')
    expect(colors('axes_0.barseries_0.bar_0', 'stroke')).toEqual(hex('#0000ff'))
    expect(colors('axes_0.barseries_0.bar_0', 'fill')).toEqual(hex('#ff7f0e'))
    s.restore()
  })

  it('线宽等于默认值时 matplotlib 不输出 stroke-width——照样要能改', () => {
    // 这条是真实踩过的形状：判据若写成「已声明 stroke-width」，柱形边框就拖不动
    expect(declared('axes_0.barseries_0.bar_0', 'stroke-width')).toEqual([])
    const t = roundTrip('axes_0.barseries_0.bar_0', 'strokeWidth', 2.5)
    expect(declared('axes_0.barseries_0.bar_0', 'stroke-width')).toEqual(['2.5'])
    t.restore()
  })

  it('alpha 同时写 fill-opacity 与 stroke-opacity（两条都画着）', () => {
    const t = roundTrip('axes_0.barseries_0.bar_0', 'opacity', 0.5)
    expect(declared('axes_0.barseries_0.bar_0', 'fill-opacity')).toEqual(['0.5'])
    expect(declared('axes_0.barseries_0.bar_0', 'stroke-opacity')).toEqual(['0.5'])
    t.restore()
  })
})

/* --------------------------------- 散点 ----------------------------------- */

describe('scatter：样式分散在 <defs> 模板与每个 <use> 上', () => {
  it('facecolor 只命中声明了 fill 的 <use>，不碰只有 stroke 的模板 path', () => {
    const fills = declared('axes_0.scatter_0', 'fill')
    expect(fills.length).toBeGreaterThan(0)
    expect(colors('axes_0.scatter_0', 'fill').every((v) => v === css('#2ca02c'))).toBe(true)
    const defPath = node('axes_0.scatter_0').querySelector('defs path') as SVGElement
    expect(defPath.style.getPropertyValue('fill')).toBe('')

    const t = roundTrip('axes_0.scatter_0', 'fill', '#123456')
    expect(colors('axes_0.scatter_0', 'fill').every((v) => v === css('#123456'))).toBe(true)
    // 模板 path 本来没有 fill，不能被凭空加上一条
    expect(defPath.style.getPropertyValue('fill')).toBe('')
    t.restore()
  })

  it('edgecolor / linewidth 必须连 <defs> 模板一起改（影子树里它的样式优先）', () => {
    const defPath = node('axes_0.scatter_0').querySelector('defs path') as SVGElement
    expect(css(defPath.style.getPropertyValue('stroke'))).toBe(css('#000000'))

    const t = roundTrip('axes_0.scatter_0', 'stroke', '#abcdef')
    expect(css(defPath.style.getPropertyValue('stroke'))).toBe(css('#abcdef'))
    expect(colors('axes_0.scatter_0', 'stroke').every((v) => v === css('#abcdef'))).toBe(true)
    t.restore()

    const w = roundTrip('axes_0.scatter_0', 'strokeWidth', 3)
    expect(defPath.style.getPropertyValue('stroke-width')).toBe('3')
    w.restore()
  })
})

/* --------------------------------- 填充 ----------------------------------- */

describe('fill_between：matplotlib 自己就是分开写两条 opacity 的', () => {
  it('原始输出确实是 fill-opacity + stroke-opacity，不是一个 opacity', () => {
    expect(declared('axes_0.fill_2', 'fill-opacity')).toEqual(['0.5'])
    expect(declared('axes_0.fill_2', 'stroke-opacity')).toEqual(['0.5'])
    expect(declared('axes_0.fill_2', 'opacity')).toEqual([])
  })

  it('改 alpha 覆盖的是那两条，还原后一字不差', () => {
    const t = roundTrip('axes_0.fill_2', 'opacity', 0.9)
    expect(declared('axes_0.fill_2', 'fill-opacity')).toEqual(['0.9'])
    expect(declared('axes_0.fill_2', 'stroke-opacity')).toEqual(['0.9'])
    // 不能顺手多写一条 opacity：那会与原有语义叠乘，也还原不回去
    expect(declared('axes_0.fill_2', 'opacity')).toEqual([])
    t.restore()
  })
})

/* --------------------------------- 箭头 ----------------------------------- */

describe('arrow_patch：杆 fill:none、帽 fill:<色>', () => {
  it('颜色同时作用于 stroke 与 fill，但绝不把杆的 fill: none 填上', () => {
    expect(colors('axes_0.arrows_3', 'fill').sort()).toEqual(hex('#e377c2', 'none').sort())

    const t = roundTrip('axes_0.arrows_3', 'strokeFill', '#00aa00')
    expect(colors('axes_0.arrows_3', 'stroke').every((v) => v === css('#00aa00'))).toBe(true)
    // 帽跟着变色，杆仍然是 none
    expect(colors('axes_0.arrows_3', 'fill').sort()).toEqual(hex('#00aa00', 'none').sort())
    t.restore()
  })
})

/* --------------------------- 「改得到吗」的判据 ----------------------------- */

describe('canStyleEditApply：能力表说「支持」不等于这个 artist 上改得到', () => {
  it('与 applyStyleEdit 逐一对齐（同一份 styleTargets，不许分叉）', () => {
    const cases: [string, Parameters<typeof applyStyleEdit>[1], unknown][] = [
      ['axes_0.lines_0', 'stroke', '#00aa00'],
      ['axes_0.lines_0', 'fill', '#00aa00'],          // 线是 fill: none → 改不到
      ['axes_0.patches_4', 'fill', '#00aa00'],
      ['axes_0.patches_5', 'fill', '#00aa00'],        // 空心 → 改不到
      ['axes_0.patches_5', 'stroke', '#00aa00'],
      ['axes_0.lines_0', 'strokeWidth', 2],
      ['axes_0.lines_0', 'opacity', 0.5],
      ['axes_0.title', 'textFill', '#ff0000'],
      ['axes_0.lines_0', 'display', false],
    ]
    for (const [gid, kind, value] of cases) {
      const el = node(gid)
      const predicted = canStyleEditApply(el, kind, value, ctx)
      const edits = applyStyleEdit(el, kind, value, ctx)
      expect(predicted, `${gid} / ${kind}`).toBe(edits.length > 0)
      restoreStyleEdits(edits)
    }
  })

  it('值本身不合法（颜色框里是空串）时同样回 false', () => {
    expect(canStyleEditApply(node('axes_0.lines_0'), 'stroke', '', ctx)).toBe(false)
    expect(canStyleEditApply(node('axes_0.lines_0'), 'strokeWidth', 'abc', ctx)).toBe(false)
  })

  it('判据本身不碰 DOM', () => {
    const before = node('axes_0.patches_4').outerHTML
    canStyleEditApply(node('axes_0.patches_4'), 'fill', '#00aa00', ctx)
    expect(node('axes_0.patches_4').outerHTML).toBe(before)
  })
})

/* ------------------------------- 独立形状 --------------------------------- */

describe('patch：`ax.fill()` 的 Polygon（fill 与 stroke 各一条）', () => {
  const FILLED = 'axes_0.patches_4'

  it('原始输出就是 fill + stroke 两条，互不串味', () => {
    expect(colors(FILLED, 'fill')).toEqual(hex('#17becf'))
    expect(colors(FILLED, 'stroke')).toEqual(hex('#5a3286'))
  })

  it('facecolor 只改 fill，描边分毫不动', () => {
    const t = roundTrip(FILLED, 'fill', '#00aa00')
    expect(colors(FILLED, 'fill')).toEqual(hex('#00aa00'))
    expect(colors(FILLED, 'stroke')).toEqual(hex('#5a3286'))
    t.restore()
  })

  it('edgecolor 只改 stroke，填充分毫不动', () => {
    const t = roundTrip(FILLED, 'stroke', '#aa0000')
    expect(colors(FILLED, 'stroke')).toEqual(hex('#aa0000'))
    expect(colors(FILLED, 'fill')).toEqual(hex('#17becf'))
    t.restore()
  })

  it('linewidth 写 stroke-width，并按 pt→user unit 换算', () => {
    expect(declared(FILLED, 'stroke-width')).toEqual(['1.2'])
    const t = roundTrip(FILLED, 'strokeWidth', 3)
    expect(declared(FILLED, 'stroke-width')).toEqual(['3'])
    t.restore()

    const scaled = applyStyleEdit(node(FILLED), 'strokeWidth', 3, { unitsPerPt: 2 })
    expect(declared(FILLED, 'stroke-width')).toEqual(['6'])
    restoreStyleEdits(scaled)
  })

  it('alpha 同时写 fill-opacity 与 stroke-opacity（两条都画着）', () => {
    const t = roundTrip(FILLED, 'opacity', 0.35)
    expect(declared(FILLED, 'fill-opacity')).toEqual(['0.35'])
    expect(declared(FILLED, 'stroke-opacity')).toEqual(['0.35'])
    // 不能顺手多写一条 opacity：那会与已有语义叠乘，也还原不回去
    expect(declared(FILLED, 'opacity')).toEqual([])
    t.restore()
  })

  it('visible 只在 gid 根节点上写 display，还原后属性整条消失', () => {
    const el = node(FILLED)
    const edits = applyStyleEdit(el, 'display', false, ctx)
    expect((el as unknown as SVGElement).style.display).toBe('none')
    restoreStyleEdits(edits)
    expect((el as unknown as SVGElement).style.getPropertyValue('display')).toBe('')
  })
})

describe('patch：`fill=False` 的 PathPatch —— facecolor 绝不把它填实', () => {
  const HOLLOW = 'axes_0.patches_5'

  it('原始输出是 fill: none', () => {
    expect(colors(HOLLOW, 'fill')).toEqual(['none'])
    expect(colors(HOLLOW, 'stroke')).toEqual(hex('#7f7f0f'))
  })

  it('改 facecolor：一个字节都不动，且如实报告「预览没生效」', () => {
    const before = node(HOLLOW).outerHTML
    const edits = applyStyleEdit(node(HOLLOW), 'fill', '#00aa00', ctx)
    expect(edits).toEqual([])          // 空数组 = 调用方据此回退后端
    expect(node(HOLLOW).outerHTML).toBe(before)
    expect(colors(HOLLOW, 'fill')).toEqual(['none'])
  })

  it('空心的描边照样能改（颜色 / 线宽 / alpha）', () => {
    const c = roundTrip(HOLLOW, 'stroke', '#0000aa')
    expect(colors(HOLLOW, 'stroke')).toEqual(hex('#0000aa'))
    c.restore()

    const w = roundTrip(HOLLOW, 'strokeWidth', 4)
    expect(declared(HOLLOW, 'stroke-width')).toEqual(['4'])
    w.restore()

    const a = roundTrip(HOLLOW, 'opacity', 0.5)
    expect(declared(HOLLOW, 'stroke-opacity')).toEqual(['0.5'])
    // 没有 fill 就不该凭空多一条 fill-opacity
    expect(declared(HOLLOW, 'fill-opacity')).toEqual([])
    a.restore()
  })
})

/* --------------------------------- 文字 ----------------------------------- */

describe('文字：颜色写在字形组上，而且可能本来就没有这条属性', () => {
  it('有颜色的文字：替换字形组的 fill', () => {
    expect(colors('axes_0.texts_0', 'fill')).toEqual(hex('#123456'))
    const t = roundTrip('axes_0.texts_0', 'textFill', '#ff00ff')
    expect(colors('axes_0.texts_0', 'fill')).toEqual(hex('#ff00ff'))
    t.restore()
  })

  it('默认黑色的标题**根本没有 fill**：适配器要能新增，还原时要能删干净', () => {
    expect(declared('axes_0.title', 'fill')).toEqual([])
    const before = node('axes_0.title').outerHTML
    const edits = applyStyleEdit(node('axes_0.title'), 'textFill', '#ff0000', ctx)
    expect(colors('axes_0.title', 'fill')).toEqual(hex('#ff0000'))
    restoreStyleEdits(edits)
    expect(node('axes_0.title').outerHTML).toBe(before)
  })

  it('alpha 走字形组的 opacity（matplotlib 输出的就是这个）', () => {
    expect(declared('axes_0.texts_1', 'opacity')).toEqual(['0.4'])
    const t = roundTrip('axes_0.texts_1', 'textOpacity', 0.8)
    expect(declared('axes_0.texts_1', 'opacity')).toEqual(['0.8'])
    t.restore()
  })
})

/* --------------------------------- 位图 ----------------------------------- */

describe('image', () => {
  it('gid 落在 <image> 自身而不是 <g>；隐藏只写 display，transform 分毫不动', () => {
    const el = node('axes_0.images_0') as unknown as SVGElement
    expect(el.tagName.toLowerCase()).toBe('image')
    const tf = el.getAttribute('transform')
    expect(tf).toBeTruthy()
    const edits = applyStyleEdit(el, 'display', false, ctx)
    expect(el.style.display).toBe('none')
    expect(el.getAttribute('transform')).toBe(tf)
    restoreStyleEdits(edits)
    expect(el.style.getPropertyValue('display')).toBe('')
  })
})

/* ------------------------------ 反复改与还原 ------------------------------- */

describe('连续改十次（拖滑块）', () => {
  it('base 只记第一次：还原回到最初，而不是某个中间值', () => {
    const el = node('axes_0.lines_0')
    const edits: StyleEdit[] = []
    const seen = new Set<Element>()
    for (let i = 0; i < 10; i++) {
      expect(applyStyleEditInto(el, 'stroke', `#00000${i}`, ctx, edits, seen)).toBe(true)
    }
    expect(colors('axes_0.lines_0', 'stroke')).toEqual(hex('#000009'))
    expect(edits.length).toBe(seen.size)
    restoreStyleEdits(edits)
    expect(colors('axes_0.lines_0', 'stroke')).toEqual(hex('#1f77b4'))
  })

  it('高密度 5,000 叶子散点组：多轮 scrub 与多属性叠加保持首触基线且账本无重复元素', () => {
    const leafCount = 5000
    const parts = [
      '<svg viewBox="0 0 288 216" xmlns="http://www.w3.org/2000/svg">',
      '<g id="dense_scatter">',
      '<defs><path id="m0" d="M 0 0 L 1 1" style="stroke: #000000; stroke-width: 1"/></defs>',
    ]
    for (let i = 0; i < leafCount; i++) {
      parts.push(`<use href="#m0" x="${i}" y="0" style="fill: #2ca02c; stroke: #000000"/>`)
    }
    parts.push('</g></svg>')
    document.body.innerHTML = parts.join('')
    const group = document.getElementById('dense_scatter')!
    const before = group.outerHTML

    expect(canStyleEditApply(group, 'fill', '#ff0000', ctx)).toBe(true)

    const edits: StyleEdit[] = []
    const seen = new Set<Element>()
    // 连续多次 scrub 不同颜色并叠加 opacity（同一叶子触发 fill + fill-opacity + stroke-opacity）
    expect(applyStyleEditInto(group, 'fill', '#112233', ctx, edits, seen)).toBe(true)
    expect(applyStyleEditInto(group, 'fill', '#445566', ctx, edits, seen)).toBe(true)
    expect(applyStyleEditInto(group, 'opacity', 0.4, ctx, edits, seen)).toBe(true)
    expect(applyStyleEditInto(group, 'fill', '#778899', ctx, edits, seen)).toBe(true)

    // defs path (1) + 5000 个 use = 5001 个唯一元素，每个只记一次原始 style
    expect(edits).toHaveLength(leafCount + 1)
    expect(seen.size).toBe(leafCount + 1)
    const uses = queryAllOf<SVGElement>(group, 'use')
    expect(uses).toHaveLength(leafCount)
    expect(css(uses[0].style.getPropertyValue('fill'))).toBe(css('#778899'))
    expect(css(uses[leafCount - 1].style.getPropertyValue('fill'))).toBe(css('#778899'))
    expect(uses[0].style.getPropertyValue('fill-opacity')).toBe('0.4')
    expect(uses[leafCount - 1].style.getPropertyValue('stroke-opacity')).toBe('0.4')

    restoreStyleEdits(edits)
    expect(group.outerHTML).toBe(before)
  })
})

/* --------------------------------- 取值 ----------------------------------- */

describe('值不合法就什么都不改（据实回退，绝不假装预览成功）', () => {
  it('颜色只认 #rgb / #rrggbb', () => {
    expect(applyStyleEdit(node('axes_0.lines_0'), 'stroke', 'red', ctx)).toEqual([])
    expect(applyStyleEdit(node('axes_0.lines_0'), 'stroke', 42, ctx)).toEqual([])
    expect(colors('axes_0.lines_0', 'stroke')).toEqual(hex('#1f77b4'))
    expect(applyStyleEdit(node('axes_0.lines_0'), 'stroke', '#abc', ctx).length).toBeGreaterThan(0)
  })

  it('数值不是有限数就不改', () => {
    expect(applyStyleEdit(node('axes_0.lines_0'), 'strokeWidth', 'x', ctx)).toEqual([])
    expect(applyStyleEdit(node('axes_0.lines_0'), 'opacity', NaN, ctx)).toEqual([])
    expect(declared('axes_0.lines_0', 'stroke-width')).toEqual(['1.5'])
  })
})

/* --------------------------------- 单位 ----------------------------------- */

describe('unitsPerPt：viewBox 与 matplotlib pt 的关系是算出来的，不是写死的', () => {
  it('native wrapper只作用于具体target：pt线宽为1，普通root仍按旧比值', () => {
    root.setAttribute('viewBox', '50 20 100 100')
    const native = node('axes_0.lines_0')
    native.parentElement!.setAttribute('data-tavotto-native-viewport-pt', '200 100')
    const sizeMm = [200 * 25.4 / 72, 100 * 25.4 / 72]
    expect(unitsPerPt(root, sizeMm, native)).toBe(1)
    expect(unitsPerPt(root, sizeMm)).toBeCloseTo(0.5, 12)
    const edits = applyStyleEdit(native, 'strokeWidth', 4, { unitsPerPt: unitsPerPt(root, sizeMm, native) })
    expect(edits.length).toBeGreaterThan(0)
    for (const edit of edits) expect(edit.el.style.strokeWidth).toBe('4')
    restoreStyleEdits(edits)
  })

  it('坏marker不退回合法pt比值，strokeWidth不会写NaN或声称能预览', () => {
    const native = node('axes_0.lines_0')
    native.setAttribute('data-tavotto-native-viewport-pt', '200 NaN')
    const ctx = { unitsPerPt: unitsPerPt(root, [101.6, 76.2], native) }
    expect(ctx.unitsPerPt).toBeNaN()
    expect(canStyleEditApply(native, 'strokeWidth', 4, ctx)).toBe(false)
    expect(applyStyleEdit(native, 'strokeWidth', 4, ctx)).toEqual([])
  })

  it('matplotlib 的 SVG viewBox 就是 pt，实测比值为 1', () => {
    // fixture 是 figsize=(4,3) 英寸 → 101.6×76.2 mm → viewBox 288×216
    expect(root.getAttribute('viewBox')).toBe('0 0 288 216')
    expect(unitsPerPt(root, [101.6, 76.2])).toBeCloseTo(1, 9)
  })

  it('图幅被 size_mm 改掉后比值跟着变，线宽不会跟着图一起缩', () => {
    expect(unitsPerPt(root, [50.8, 38.1])).toBeCloseTo(2, 9)
  })

  it('算不出来时退回 1，绝不让预览整个失效', () => {
    expect(unitsPerPt(null, [100, 80])).toBe(1)
    expect(unitsPerPt(root, undefined)).toBe(1)
    expect(unitsPerPt(root, [0, 0])).toBe(1)
  })
})

describe('adapterFor', () => {
  it('role 与 prop 都要对上', () => {
    expect(adapterFor('line', 'color')).toBe('stroke')
    expect(adapterFor('arrow_patch', 'color')).toBe('strokeFill')
    expect(adapterFor('bar', 'facecolor')).toBe('fill')
    expect(adapterFor('title', 'color')).toBe('textFill')
    expect(adapterFor('line', 'fontsize')).toBeNull()
  })
})
