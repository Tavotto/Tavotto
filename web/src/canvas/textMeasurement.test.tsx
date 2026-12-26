/**
 * 实际落纸位置来自文档值和 CSS 像素，不能用屏幕旋转后的外接框判断。
 * 这里用带小数的边框盒模拟版面，和按像素取整的 offset* 刻意不同。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { __resetMathForTests } from '@/lib/mathtext'
import { useDocumentStore } from '@/store/documentStore'
import { useViewportStore } from '@/store/viewportStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type TextObject } from '@/types/document'
import { LayerObjects } from './CanvasStage'
import { TextView } from './TextView'
import { blockPixels, borderPixels, measuredTextRect } from './textMeasurement'
import { fitWidthMm, measureLabel } from './textFit'

const source = (over: Partial<TextObject> = {}): TextObject => ({
  id: 't', type: 'text', x: 40.5, y: 66.1, w: 32, h: 4.63, sizePt: 10.5, text: 'RuO₂',
  bold: false, color: '#354e54', align: 'left', ...over,
})

const state = () => useDocumentStore.getState()
function current() {
  const found = state().doc.objects.find((o) => o.id === 't')
  if (found?.type !== 'text') throw new Error('missing test label')
  return found
}

/** 独立量出第一行起始边上的锚点。竖排列向左长，换算到旋转前框的右边。 */
function pagePoint(o: TextObject) {
  const theta = (o.rotationDeg ?? 0) * Math.PI / 180
  const a = o.align === 'left' ? -0.5 : o.align === 'center' ? 0 : 0.5
  const u = o.w * (o.writingMode === 'vertical' ? 0.5 : a)
  const v = o.h * (o.writingMode === 'vertical' ? a : -0.5)
  return [
    o.x + o.w / 2 + u * Math.cos(theta) - v * Math.sin(theta),
    o.y + o.h / 2 + u * Math.sin(theta) + v * Math.cos(theta),
  ]
}

function stayed(o: TextObject, before: TextObject) {
  const [x, y] = pagePoint(before)
  const [u, v] = pagePoint(o)
  expect(u).toBeCloseTo(x, 7)
  expect(v).toBeCloseTo(y, 7)
}

let root: Root
let container: HTMLDivElement
let block: number
let reported: number
let late: (() => void) | undefined
const nativeStyle = window.getComputedStyle.bind(window)

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  block = 17.5
  reported = 0
  late = undefined
  localStorage.clear()
  useUiStore.setState({ editingTextId: null })
  useViewportStore.setState({ zoom: 2.71, panX: 14, panY: 3 })
  await state().switchDocument(emptyProject(), 'd_measured')
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  vi.spyOn(window, 'getComputedStyle').mockImplementation((node, pseudo) => {
    const style = nativeStyle(node, pseudo)
    if (!node.hasAttribute('data-text-body')) return style
    const key = style.writingMode === 'vertical-rl' ? 'width' : 'height'
    Object.defineProperty(style, key, { configurable: true, value: block + 'px' })
    return style
  })
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(() => Math.round(block))
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(() => Math.round(block))
  vi.stubGlobal('ResizeObserver', class {
    readonly cb: ResizeObserverCallback
    constructor(cb: ResizeObserverCallback) { this.cb = cb }
    observe(target: HTMLElement) {
      if (target.hasAttribute('data-text-body')) {
        late = () => {
          const entry = { target, borderBoxSize: [{ blockSize: reported }] } as unknown as ResizeObserverEntry
          this.cb([entry], this as unknown as ResizeObserver)
        }
      }
    }
    unobserve() {}
    disconnect() { late = undefined }
  })
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function mount(o: TextObject, preview = false) {
  state().silent((doc) => { doc.objects.push(o) })
  await act(async () => root.render(<TextView obj={current()} preview={preview} />))
}

const mm = (pixels: number) => pixels * 25.4 / 96
const px = (millimetres: number) => millimetres * 96 / 25.4

/** 用户改了字（版面输入变了）之后，新版面是 `next` px */
async function editThenMeasure(next: number) {
  await act(async () => {
    state().commit(literal('改字'), (d) => { (d.objects[0] as TextObject).text += '′' })
    root.render(<TextView obj={current()} />)
  })
  block = reported = next
  await act(async () => late!())
}

describe('先在页面毫米下确定不动的锚点，再按实际版面写回', () => {
  it.each([0, 90, -90, -37.2, 179.9])('单行 %s 度，原高度准确就不要产生派生写入', async (rotationDeg) => {
    const sourceText = source({ rotationDeg, h: mm(block) })
    let changes = 0
    const stop = useDocumentStore.subscribe((s, p) => { if (s.doc.objects !== p.doc.objects) changes++ })
    try {
      await mount(sourceText)
    } finally {
      stop()
    }
    expect(current()).toEqual(sourceText)
    expect(changes).toBe(1) // 仅测试准备
    expect(state().past).toHaveLength(0)
  })

  it.each([
    [undefined, 0], [undefined, 90], [undefined, -37.2], ['vertical', 0], ['vertical', 30],
  ] as const)('旧版按整像素存下的尺寸（%s，%s 度），打开与后续读数都不改写', async (writingMode, rotationDeg) => {
    block = 36.375 // offset* = 36
    const o = source({ writingMode, rotationDeg, ...(writingMode ? { w: mm(36), h: 23 } : { h: mm(36) }) })
    await mount(o)
    expect(current()).toEqual(o)
    reported = block
    await act(async () => late!())
    expect(current()).toEqual(o)
    expect(state().past).toHaveLength(0)
  })

  it.each([
    ['字号', (o: TextObject) => { o.sizePt = 12.2 }],
    ['行距', (o: TextObject) => { o.lineHeight = 1.27 }],
    ['行长', (o: TextObject) => { o.w += 3 }],
    ['文字', (o: TextObject) => { o.text = 'RuO₃' }],
  ])('旧尺寸的标注改了%s：整像素读数没变也按小数写回，撤销后不再改写', async (_, edit) => {
    block = 20.333 // 改后的版面；offset* 与改前同为 20
    const o = source({ sizePt: 12, h: mm(20), rotationDeg: 30 })
    block = 20
    await mount(o)
    expect(current()).toEqual(o)
    await act(async () => {
      state().commit(literal('改'), (d) => edit(d.objects[0] as TextObject))
      root.render(<TextView obj={current()} />)
    })
    block = reported = 20.333
    await act(async () => late!())
    expect(current().h).toBeCloseTo(mm(20.333), 7)
    expect(state().past).toHaveLength(1)
    await act(async () => {
      state().undo()
      root.render(<TextView obj={current()} />)
    })
    block = reported = 20
    await act(async () => late!())
    expect(current()).toEqual(o)
  })

  it('图层里同一实例换了文档：按新文档重记版面输入，旧尺寸照样不改写', async () => {
    block = 36.375
    // 与画布一样从 store 取对象：新文档与 loadSeq 在同一次渲染里到达
    const Live = () => <LayerObjects objects={useDocumentStore((s) => s.doc.objects)} isolation={null} />
    const show = () => act(async () => root.render(<Live />))
    state().silent((d) => { d.objects.push(source({ h: mm(36) })) })
    await show()
    const next = source({ text: '另一份', h: mm(36), rotationDeg: 90 })
    await act(async () => {
      const project = emptyProject() // 真实的载入：文档与 loadSeq 同一次落地
      project.canvases[0].objects = [next]
      await state().switchDocument(project, 'd_other')
    })
    reported = block
    expect(late).toBeTypeOf('function')
    await act(async () => late!())
    expect(current()).toEqual(next)
  })

  it.each([
    ['成品更高', 30, 36],
    ['成品与源码同高', 20, 20],
  ])('公式晚到（%s）：旧尺寸不被源码版面顶掉', async (_, finalPx, storedPx) => {
    __resetMathForTests()
    let arrive!: () => void
    const gate = new Promise<void>((r) => (arrive = r))
    vi.stubGlobal('fetch', async () => {
      await gate
      return new Response(JSON.stringify({ ok: true, results: [{ ok: true, width: 1, ascent: 0.8, descent: 0.2, segments: [] }] }))
    })
    block = 20.333 // 源码版面
    const o = source({ text: '$x$', textFormat: 'latex', h: mm(storedPx), rotationDeg: 20 })
    await mount(o)
    expect(container.querySelector('[data-math-state="pending"]')).not.toBeNull()
    expect(current()).toEqual(o)
    block = finalPx === 30 ? 36.375 : 20.333
    await act(async () => {
      arrive()
      await new Promise((r) => setTimeout(r, 0))
    })
    expect(container.querySelector('[data-math-state="ok"]')).not.toBeNull()
    expect(current()).toEqual(o)
  })

  it('新标注的公式晚到且与源码同高：到达后照样量到', async () => {
    __resetMathForTests()
    vi.stubGlobal('fetch', async () =>
      new Response(JSON.stringify({ ok: true, results: [{ ok: true, width: 1, ascent: 0.8, descent: 0.2, segments: [] }] })))
    block = 36.375
    await mount(source({ text: '$y$', textFormat: 'latex', h: 4.65 }))
    await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
    expect(current().h).toBeCloseTo(mm(36), 7) // 挂载后没改过：整像素写法
  })

  it.each([0, 90, -135, 29.2, 180])('分数像素行高，保留 %s 度引线的实际落点', async (rotationDeg) => {
    const o = source({ rotationDeg, h: 4.65, align: 'right' })
    block = px(o.h)
    await mount(o)
    await editThenMeasure(36.375)
    expect(current().h).toBeCloseTo(mm(block), 7)
    expect(current().w).toBe(o.w)
    stayed(current(), o)
    expect(state().past).toHaveLength(1)
  })

  it.each([0, 90, -90, 47.1])('竖排 %s 度按右边缘增长，行长不变', async (rotationDeg) => {
    const o = source({ rotationDeg, writingMode: 'vertical', w: mm(20), h: 23, align: 'center' })
    block = 20 // 宽于单列下限 columnPx（17.5）
    await mount(o)
    await editThenMeasure(51.625)
    expect(current().w).toBeCloseTo(mm(block), 7)
    expect(current().h).toBe(o.h)
    stayed(current(), o)
  })

  it.each([
    [undefined, 90], [undefined, -32], ['vertical', 90],
  ] as const)('没改过的标注框大于文字（%s，%s 度）：照旧版写法只改量出的边，不补对齐点', async (writingMode, rotationDeg) => {
    block = 17.375
    const o = source({ writingMode, rotationDeg, ...(writingMode ? { w: 8, h: 23 } : { h: 8 }) })
    await mount(o)
    const size = mm(writingMode ? 17.5 : 17) // 竖排下限是一列宽
    expect(current()).toEqual(writingMode
      ? { ...o, x: o.x + o.w - size, w: size }
      : { ...o, h: size })
    expect(state().past).toHaveLength(0)
  })

  it('没改过的标注收到晚到的字体：按整像素写一次，位置不动', async () => {
    const o = source({ rotationDeg: 28, h: mm(block) })
    await mount(o)
    const move = { ...current(), x: 51, y: 17 }
    state().commit(literal('平移标签'), (d) => { d.objects[0].x = move.x; d.objects[0].y = move.y })
    block = reported = 31.875
    expect(late).toBeTypeOf('function')
    await act(async () => late!())
    const written = { ...move, h: expect.closeTo(mm(32), 7) }
    expect(current()).toEqual(written)
    expect(state().past).toHaveLength(1)
    await act(async () => late!())
    expect(current()).toEqual(written)
    expect(state().past).toHaveLength(1)
  })

  it('缩略图不测量，也不改原标签', async () => {
    const o = source({ h: 9.4 })
    await mount(o, true)
    expect(late).toBeUndefined()
    expect(current()).toEqual(o)
  })

  it('拖动期间的文字测量与手势一起取消', async () => {
    const o = source({ rotationDeg: -43.8, h: mm(block) })
    await mount(o)
    state().beginTxn(literal('拉动宽度'))
    await act(async () => {
      state().txnUpdate((d) => { d.objects[0].w += 5 })
      root.render(<TextView obj={current()} />)
    })
    const dragged = current()
    block = reported = 43.5
    await act(async () => late!())
    expect(current().h).toBeCloseTo(mm(block), 7)
    stayed(current(), dragged)
    state().endTxn({ discard: true })
    expect(current()).toEqual(o)
    expect(state().past).toHaveLength(0)
  })
})

describe('转过的贴字标注也使用未旋转的自然宽度', () => {
  it.each([2.01, 0.37, 6])('缩放 %s 时不按整数像素或外接框换算', (zoom) => {
    useViewportStore.setState({ zoom })
    const el = document.createElement('div')
    container.appendChild(el)
    el.style.cssText = 'box-sizing: border-box; width: 52.125px; min-width: 100%; max-width: 90px; white-space: pre-wrap'
    const values = () => [el.style.width, el.style.minWidth, el.style.maxWidth, el.style.whiteSpace]
    const before = values()
    const o = source({ rotationDeg: -48.2, w: mm(52.125), align: 'right' })
    vi.spyOn(window, 'getComputedStyle').mockImplementation((node) => {
      const s = nativeStyle(node)
      Object.defineProperty(s, 'width', { value: el.style.width === 'max-content' ? '49.625px' : '52.125px' })
      return s
    })
    vi.spyOn(el, 'getBoundingClientRect').mockReturnValue(new DOMRect(4, 12, 68 * zoom, 77 * zoom))
    const measured = measureLabel(o, el, 180)
    expect(measured.snug).toBe(true)
    expect(measured.width).toBeCloseTo(fitWidthMm(mm(49.625), o.sizePt), 7)
    stayed({ ...o, ...measuredTextRect(o, measured.width, o.h) }, o)
    expect(values()).toEqual(before)
  })
})

describe('盒模型读数与退路', () => {
  function reading(target: HTMLElement, blockSize: number) {
    return { target, borderBoxSize: [{ blockSize }] } as unknown as ResizeObserverEntry
  }

  it('优先用本元素的 borderBoxSize，横排竖排都已是块方向，零尺寸不能借旧值', () => {
    const el = document.createElement('div')
    el.style.cssText = 'box-sizing:border-box;width:21.875px;height:24.25px'
    container.appendChild(el)
    const entry = reading(el, 14.9375)
    const css = vi.mocked(window.getComputedStyle)
    css.mockClear()
    expect(blockPixels(el, false, entry)).toBe(14.9375)
    expect(blockPixels(el, true, entry)).toBe(14.9375)
    expect(blockPixels(el, true, reading(el, 0))).toBe(0)
    expect(css).not.toHaveBeenCalled()
    // 其它对象的读数、无效数值、旧版没有 borderBoxSize 都退回自身的布局。
    expect(blockPixels(el, true, reading(container, 60))).toBe(21.875)
    expect(blockPixels(el, false, reading(el, -1))).toBe(24.25)
    expect(blockPixels(el, false, reading(el, Number.NaN))).toBe(24.25)
    expect(blockPixels(el, true, { target: el } as unknown as ResizeObserverEntry)).toBe(21.875)
  })

  it('没有 border-box 时不用内容宽代替外框，也不把百分比当像素', () => {
    const el = document.createElement('div')
    container.appendChild(el)
    el.style.cssText = 'box-sizing:content-box;width:16.25px;height:14px;padding:3px'
    expect(borderPixels(el, 'width')).toBeNull()
    expect(blockPixels(el, false)).toBe(Math.round(block))
    el.style.boxSizing = 'border-box'
    for (const value of ['auto', '80%', '0px', 'max-content', '']) {
      el.style.width = value
      expect(borderPixels(el, 'width')).toBeNull()
    }
    expect(blockPixels(el, true)).toBe(Math.round(block))
  })

  it('不可测时不能把贴字框收成只有余量的窄条', () => {
    const el = document.createElement('div')
    container.appendChild(el)
    const original = source({ w: 37 })
    expect(measureLabel(original, el, 180)).toEqual({ snug: false, width: original.w })
  })

  it('临时读自然长度时发生异常，也要还原编辑时的行长、上下限和折行', () => {
    const el = document.createElement('div')
    container.appendChild(el)
    el.style.cssText = 'box-sizing:border-box; width:43px; min-width:28px; max-width:100px; white-space:pre-wrap'
    const style = () => [el.style.width, el.style.minWidth, el.style.maxWidth, el.style.whiteSpace]
    const before = style()
    vi.mocked(window.getComputedStyle).mockImplementation((node) => {
      if (el.style.width === 'max-content') throw new Error('interrupted')
      return nativeStyle(node)
    })
    expect(() => measureLabel(source(), el, 180)).toThrow('interrupted')
    expect(style()).toEqual(before)
  })
})

describe('轴向变化与排版先后无关', () => {
  it.each(['left', 'center', 'right'] as const)('%s 对齐，改宽再改高与改高再改宽的结果相同', (align) => {
    for (const writingMode of [undefined, 'vertical'] as const) {
      for (const rotationDeg of [-179.9, -90, -11.5, 0, 25, 90, 135, 180]) {
        const o = source({ align, writingMode, rotationDeg })
        const resize = (item: TextObject, w: number, h: number) => ({
          ...item, ...measuredTextRect(item, w, h),
        })
        const w = 17.381
        const h = 23.7945
        const widthFirst = resize(resize(o, w, o.h), w, h)
        const heightFirst = resize(resize(o, o.w, h), w, h)
        const once = resize(o, w, h)
        for (const next of [widthFirst, heightFirst, once]) {
          stayed(next, o)
          expect(next.w).toBe(w)
          expect(next.h).toBe(h)
          expect(next.x).toBeCloseTo(once.x, 8)
          expect(next.y).toBeCloseTo(once.y, 8)
          const back = resize(next, o.w, o.h)
          expect(back.x).toBeCloseTo(o.x, 8)
          expect(back.y).toBeCloseTo(o.y, 8)
        }
      }
    }
  })
})
