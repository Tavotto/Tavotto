import { beforeEach, describe, expect, it } from 'vitest'
import { queryAllOf, requireOne } from '@/test/requireOne'
import { svgPreviewTargets } from './svgPreviewTargets'

let svg: SVGSVGElement
const map = (value: unknown) => svg.setAttribute('data-tavotto-svg-targets', JSON.stringify(value))
const ids = (gid: string, kind: 'transform' | 'style' = 'transform') => svgPreviewTargets(svg, gid, kind)?.nodes.map(node => node.id)
beforeEach(() => {
  document.body.innerHTML = `<svg viewBox="50 20 100 100">
    <g id="source"/>
    <g data-tavotto-native-viewport-pt="200 100">
      <g id="a"><path id="nested"/></g><g id="b"/>
    </g>
    <g data-tavotto-native-viewport-pt="400 200"><g id="c"/></g>
  </svg>`
  svg = document.querySelector('svg')!
})

describe('native DOM target镜像只供临时预览', () => {
  it('无镜像保持普通SVG的单gid与缺席行为', () => {
    expect(ids('source')).toEqual(['source'])
    expect(svgPreviewTargets(svg, 'source', 'transform')?.mapped).toBe(false)
    expect(ids('missing')).toEqual([])
    expect(svgPreviewTargets(null, 'a', 'style')).toEqual({ mapped: false, nodes: [] })
  })

  it('一个语义gid映射跨wrapper的paint序antichain，transform/style各按权威数组', () => {
    map({ proxy: { transform: ['a', 'c'], style: ['b'] } })
    expect(ids('proxy')).toEqual(['a', 'c'])
    expect(ids('proxy', 'style')).toEqual(['b'])
    expect(svgPreviewTargets(svg, 'proxy', 'transform')?.mapped).toBe(true)
  })

  it('合法空数组与缺项都不借源场景的同名gid', () => {
    map({ source: { transform: [], style: [] } })
    expect(ids('source')).toEqual([])
    expect(svgPreviewTargets(svg, 'a', 'transform')).toBeNull()
  })

  it.each([null, [], 2, {}, { transform: ['a'] }, { transform: ['a'], style: [], extra: true },
    { transform: ['a', 2], style: [] }, { transform: [''], style: [] }].map(entry => ({ entry })))('坏entry $entry 不降级旧gid', ({ entry }) => {
    map({ source: entry })
    expect(svgPreviewTargets(svg, 'source', 'transform')).toBeNull()
  })

  it.each([
    ['a', 'a'], ['a', 'nested'], ['nested', 'a'], ['c', 'a'], ['a', 'missing'], ['source'],
  ].map(targets => ({ targets })))('重复/重叠/反序/丢失/非native目标 $targets 整次拒绝', ({ targets }) => {
    map({ proxy: { transform: targets, style: [] } })
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
  })

  it('目标ID不唯一、wrapper本身或坏pt标记均不可被当成native绘制目标', () => {
    map({ proxy: { transform: ['a'], style: [] } })
    svg.querySelector('#a')!.parentElement!.insertAdjacentHTML('beforeend', '<g id="a"/>')
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
    svg.querySelectorAll('#a')[1].remove()
    svg.querySelector('#a')!.setAttribute('data-tavotto-native-viewport-pt', '200 100')
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
    svg.querySelector('#a')!.removeAttribute('data-tavotto-native-viewport-pt')
    svg.querySelector('#a')!.parentElement!.setAttribute('data-tavotto-native-viewport-pt', '200 NaN')
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
  })

  it('同entry任一操作目标坏了即拒绝，不先写合法一半', () => {
    map({ proxy: { transform: ['a'], style: ['missing'] } })
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
  })

  it('解析缓存不让新坏镜像或已移除节点保留旧资格', () => {
    map({ proxy: { transform: ['a'], style: [] } })
    expect(ids('proxy')).toEqual(['a'])
    svg.querySelector('#a')!.remove()
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
    svg.setAttribute('data-tavotto-svg-targets', '{')
    expect(svgPreviewTargets(svg, 'proxy', 'transform')).toBeNull()
  })

  it('多面板同 id 严格隔离且保持各自文档序，互不串面板', () => {
    document.body.innerHTML = `
      <div data-element-svg="p1">
        <svg viewBox="0 0 100 100">
          <g data-tavotto-native-viewport-pt="200 100">
            <g id="a" data-panel="1"/><g id="b" data-panel="1"/><g id="c" data-panel="1"/>
          </g>
        </svg>
      </div>
      <div data-element-svg="p2">
        <svg viewBox="0 0 100 100">
          <g data-tavotto-native-viewport-pt="200 100">
            <g id="a" data-panel="2"/><g id="b" data-panel="2"/><g id="c" data-panel="2"/>
          </g>
        </svg>
      </div>
    `
    const [svg1, svg2] = queryAllOf<SVGSVGElement>(document, 'svg')
    // 无镜像单 gid 查找：面板 2 不能命中面板 1 的同 id 节点
    expect(svgPreviewTargets(svg1, 'a', 'style')?.nodes[0].getAttribute('data-panel')).toBe('1')
    expect(svgPreviewTargets(svg2, 'a', 'style')?.nodes[0].getAttribute('data-panel')).toBe('2')

    // 有镜像多目标查找：各自返回自己子树内按文档序排列的节点
    const targets = JSON.stringify({ series: { transform: ['a', 'b', 'c'], style: ['a', 'c'] } })
    svg1.setAttribute('data-tavotto-svg-targets', targets)
    svg2.setAttribute('data-tavotto-svg-targets', targets)

    const r1 = svgPreviewTargets(svg1, 'series', 'transform')
    const r2 = svgPreviewTargets(svg2, 'series', 'transform')
    expect(r1?.nodes.map(n => `${n.id}:${n.getAttribute('data-panel')}`)).toEqual(['a:1', 'b:1', 'c:1'])
    expect(r2?.nodes.map(n => `${n.id}:${n.getAttribute('data-panel')}`)).toEqual(['a:2', 'b:2', 'c:2'])
    expect(svgPreviewTargets(svg2, 'series', 'style')?.nodes.map(n => n.id)).toEqual(['a', 'c'])
  })

  it('多目标 id 索引在同步与异步 DOM 变动后立即失效（重 id / 改名 / outerHTML 替换）', async () => {
    map({ proxy: { transform: ['a', 'b', 'c'], style: ['a', 'b'] } })
    const initial = svgPreviewTargets(svg, 'proxy', 'style')
    expect(initial?.nodes.map(n => n.id)).toEqual(['a', 'b'])

    // 1. 同步插入重复 id → 立刻拒绝
    svg.querySelector('#b')!.parentElement!.insertAdjacentHTML('beforeend', '<g id="b"/>')
    expect(svgPreviewTargets(svg, 'proxy', 'style')).toBeNull()

    // 2. 同步删掉重复节点 → 立刻恢复合法
    svg.querySelectorAll('#b')[1].remove()
    expect(svgPreviewTargets(svg, 'proxy', 'style')?.nodes.map(n => n.id)).toEqual(['a', 'b'])

    // 3. 同步 outerHTML 替换节点 → 立刻返回新 Element 引用而非旧分离节点
    const oldB = initial!.nodes[1]
    oldB.outerHTML = '<g id="b" data-replaced="1"/>'
    const afterReplace = svgPreviewTargets(svg, 'proxy', 'style')
    expect(afterReplace?.nodes[1]).not.toBe(oldB)
    expect(afterReplace?.nodes[1].getAttribute('data-replaced')).toBe('1')

    // 4. 异步 microtask 之后的 id 属性改名 → 同样能感知
    afterReplace!.nodes[1].setAttribute('id', 'b_renamed')
    await Promise.resolve()
    expect(svgPreviewTargets(svg, 'proxy', 'style')).toBeNull()
  })

  it('含点号、冒号、空格或数字开头的特殊 id 正常解析', () => {
    document.body.innerHTML = `<svg viewBox="0 0 100 100">
      <g data-tavotto-native-viewport-pt="200 100">
        <g id="axes_0.lines_0"/><g id="123"/><g id="a:b"/><g id="a b"/>
      </g>
    </svg>`
    svg = requireOne<SVGSVGElement>(document, 'svg')
    expect(ids('axes_0.lines_0')).toEqual(['axes_0.lines_0'])
    expect(ids('123')).toEqual(['123'])
    expect(ids('a:b')).toEqual(['a:b'])
    expect(ids('a b')).toEqual(['a b'])

    map({ special: { transform: ['axes_0.lines_0', '123', 'a:b', 'a b'], style: ['123'] } })
    expect(ids('special', 'transform')).toEqual(['axes_0.lines_0', '123', 'a:b', 'a b'])
    expect(ids('special', 'style')).toEqual(['123'])
  })
})
