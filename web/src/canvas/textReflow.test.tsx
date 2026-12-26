/** 同一批文字的字体晚到，观察实际文档变更和历史，不用墙钟作性能判据。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { currentProjectId, setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { useSelectionStore } from '@/store/selectionStore'
import { emptyProject, type TextObject } from '@/types/document'
import { LayerObjects } from './CanvasStage'
import { TextView } from './TextView'
import { FRESH_MS } from './measuredWriteback'
import { fitBeforeRotate, fitWidthMm } from './textFit'

const store = () => useDocumentStore.getState()
const mm = (px: number) => px * 25.4 / 96
let root: Root
let container: HTMLDivElement
let clock: number

function label(i: number): TextObject {
  return {
    type: 'text', id: 'word' + i, x: 5 + (i % 10) * 15, y: 3 + Math.floor(i / 10) * 10,
    w: 12, h: mm(16), text: 'Q' + i, align: 'left', sizePt: 9.6, color: '#405c5d', bold: false,
    rotationDeg: i % 3 === 0 ? 90 : -25,
  }
}

const observers = new Set<Observer>()
class Observer {
  targets = new Set<HTMLElement>()
  callback: ResizeObserverCallback
  constructor(cb: ResizeObserverCallback) {
    this.callback = cb
    observers.add(this)
  }

  observe(node: HTMLElement) { this.targets.add(node) }
  unobserve(node: HTMLElement) { this.targets.delete(node) }
  disconnect() {
    this.targets.clear()
    observers.delete(this)
  }

  entries(blocks: number[]) {
    const entries: ResizeObserverEntry[] = []
    for (const target of this.targets) {
      const i = Number(target.getAttribute('data-spec-index'))
      const px = blocks[i]
      if (!px) continue
      entries.push({ target, borderBoxSize: [{ blockSize: px }] } as unknown as ResizeObserverEntry)
    }
    return entries
  }
}

async function show(items: TextObject[]) {
  store().silent((doc) => { doc.objects = items })
  await act(async () => {
    root.render(items.map((obj) => <TextView key={obj.id} obj={obj} />))
  })
  const bodies = container.querySelectorAll<HTMLElement>('[data-text-body]')
  expect(bodies).toHaveLength(items.length)
  bodies.forEach((node, i) => node.setAttribute('data-spec-index', String(i)))
}

function draw(blocks: number[]) {
  // 捕获一轮布局的条目。交付前元素可能已经卸载或换了项目。
  const frames = [...observers].map((o) => ({ observer: o, entries: o.entries(blocks) }))
  return () => {
    for (const { observer, entries } of frames) {
      if (entries.length) observer.callback(entries, observer as unknown as ResizeObserver)
    }
  }
}

async function changed(blocks: number[]) {
  let writes = 0
  const stop = useDocumentStore.subscribe((s, p) => { if (s.doc !== p.doc) writes++ })
  try {
    await act(async () => { draw(blocks)() })
  } finally {
    stop()
  }
  return writes
}

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  localStorage.clear()
  useUiStore.setState({ editingTextId: null })
  useSelectionStore.getState().clear()
  await store().switchDocument(emptyProject(), 'd_signal_type')
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  vi.stubGlobal('ResizeObserver', Observer)
  clock = performance.now()
  vi.spyOn(performance, 'now').mockImplementation(() => clock)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  observers.clear()
})

describe('同一布局轮次的标注测量', () => {
  it('96 个标签分布于不同图组，一次布局只写一份文档，无变动时零写入', async () => {
    const original = Array.from({ length: 96 }, (_, i) => ({ ...label(i), groupId: 'unit' + Math.floor(i / 6) }))
    await show(original)
    const blocks = original.map((_, i) => i % 5 ? 17.125 + (i % 7) * 3.25 : 16)
    expect(await changed(blocks)).toBe(1)
    expect(observers.size).toBe(1)
    const after = store().doc
    expect(after.objects).toHaveLength(original.length)
    for (const [i, item] of after.objects.entries()) {
      expect(item.id).toBe(original[i].id)
      expect(item.groupId).toBe(original[i].groupId)
      expect(item.h).toBeCloseTo(mm(blocks[i]), 8)
      if (i % 5 === 0) expect(item).toBe(original[i])
    }
    expect(await changed(blocks)).toBe(0)
    expect(store().doc).toBe(after)
    expect(store().past).toHaveLength(0)
  })

  it('同一回调里，只有刚刚改过的标签并入撤销，旁边晚到的字保留量出的高度', async () => {
    const items = Array.from({ length: 6 }, (_, i) => label(i))
    await show(items)
    store().commit(literal('改图注颜色'), (doc) => {
      for (const i of [1, 3, 5]) {
        const o = doc.objects[i]
        if (o.type === 'text') o.color = '#534940'
      }
    })
    expect(await changed([23, 21, 26, 25, 20, 22])).toBe(2)
    const after = store().doc.objects
    expect(store().past).toHaveLength(1)
    store().undo()
    for (const [i, obj] of store().doc.objects.entries()) {
      expect(obj).toEqual(i % 2 ? items[i] : after[i])
    }
    store().redo()
    expect(store().doc.objects).toEqual(after)
  })

  it('已经过期的整批测量不能借别的操作进入旧历史', async () => {
    await show([label(0), label(1), label(2)])
    store().commit(literal('整体移动'), (d) => { for (const o of d.objects) o.x += 2 })
    const entry = store().past.at(-1)
    clock += FRESH_MS + 1
    expect(await changed([20, 21, 22])).toBe(1)
    expect(store().past.at(-1)).toBe(entry)
    store().doc.objects.forEach((o, i) => expect(o.h).toBeCloseTo(mm(20 + i), 9))
  })

  it('手势中途撤销这一批，三个图组的位置和尺寸都能回来', async () => {
    const items = [label(0), label(1), label(2)]
    await show(items)
    store().beginTxn(literal('同时调整'))
    store().txnUpdate((d) => { for (const o of d.objects) o.x -= 2 })
    expect(await changed([20, 21, 22])).toBe(1)
    store().endTxn({ discard: true })
    expect(store().doc.objects).toEqual(items)
    expect(store().past).toHaveLength(0)
  })

  it('旧文档回调不能修改新文档同名标签，即使 React 尚未卸载旧节点', async () => {
    const items = [label(0), label(1), label(2)]
    await show(items)
    const deliver = draw([24, 26, 29])
    await store().switchDocument(emptyProject(), 'different_diagram')
    const replacement = items.map((o) => ({ ...o, text: 'other', y: 11 }))
    store().silent((d) => { d.objects = replacement })
    const before = store().doc
    await act(async () => deliver())
    expect(store().doc).toBe(before)
    expect(store().doc.objects).toEqual(replacement)
  })

  it('往返同一个项目后，即使画布 ID 和元素都未更换也拒绝旧读数', async () => {
    await show([label(0), label(1)])
    const delivery = draw([25, 30])
    const original = store().doc
    const project = currentProjectId()
    try {
      setCurrentProjectId('p_second_diagram')
    } finally {
      setCurrentProjectId(project)
    }
    await act(async () => delivery())
    expect(store().doc).toBe(original)
    // 真正的新图层仍会接受新读数。
    await act(async () => root.render(null))
    await show([label(0), label(1)])
    expect(await changed([25, 30])).toBe(1)
  })

  it.each(['项目换代', '同名对象被替换'])('补写历史时发生%s，晚到的读数不能覆盖另一处', async (event) => {
    await show([label(0), label(1), label(2)])
    store().commit(literal('移动一处'), (doc) => { doc.objects[0].x += 1 })
    const project = currentProjectId()
    const initial = store().doc.objects
    let switched = false
    const stop = useDocumentStore.subscribe((s, p) => {
      if (switched || s.past === p.past) return
      switched = true
      if (event === '项目换代') {
        setCurrentProjectId('p_other')
        setCurrentProjectId(project)
      } else {
        s.silent((doc) => { doc.objects[1] = { ...label(1), text: 'new', h: 9 } })
      }
    })
    try {
      await changed([20, 30, 40])
    } finally {
      stop()
      setCurrentProjectId(project)
    }
    expect(switched).toBe(true)
    const objects = store().doc.objects
    expect(objects[0].h).toBeCloseTo(mm(20), 8)
    if (event === '项目换代') {
      expect(objects[1]).toBe(initial[1])
      expect(objects[2]).toBe(initial[2])
    } else {
      expect(objects[1]).toEqual({ ...label(1), text: 'new', h: 9 })
      expect(objects[2].h).toBeCloseTo(mm(40), 8)
    }
  })

  it('拆除所有文字后断开观察，排队中的交付无副作用', async () => {
    await show([label(0), label(1)])
    const deliver = draw([30, 40])
    const before = store().doc
    await act(async () => root.render(null))
    expect(observers.size).toBe(0)
    await act(async () => deliver())
    expect(store().doc).toBe(before)
  })
})

describe('复杂画布的初次排版与常驻图层', () => {
  function mockHeight(px: number) {
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(() => px)
  }

  it('打开图稿和追加图组时，每批需修正的文字在首次绘制前只写一次', async () => {
    mockHeight(23)
    async function place(items: TextObject[]) {
      store().silent((d) => { d.objects = items })
      let writes = 0
      const stop = useDocumentStore.subscribe((s, p) => { if (s.doc !== p.doc) writes++ })
      try {
        await act(async () => root.render(<LayerObjects objects={items} isolation={null} />))
      } finally {
        stop()
      }
      expect(writes).toBe(1)
      expect(store().past).toHaveLength(0)
      for (const obj of store().doc.objects) expect(obj.h).toBeCloseTo(mm(23), 8)
    }
    await place(Array.from({ length: 48 }, (_, i) => label(i)))
    const saved = store().doc.objects as TextObject[]
    await place([...saved, ...Array.from({ length: 32 }, (_, i) => label(i + saved.length))])
    for (const [i, o] of saved.entries()) expect(store().doc.objects[i]).toBe(o)
  })

  it('整组改字号时，宽高一起变的标注保留两笔读数，只补写一次历史', async () => {
    const items = Array.from({ length: 32 }, (_, i) => ({
      ...label(i), w: mm(44), align: ['left', 'center', 'right'][i % 3] as TextObject['align'],
    }))
    store().silent((d) => { d.objects = items })
    useSelectionStore.getState().set(items.map((o) => o.id))
    const computed = window.getComputedStyle.bind(window)
    let factor = 1
    vi.spyOn(window, 'getComputedStyle').mockImplementation((el, pseudo) => {
      const css = computed(el, pseudo)
      if (el instanceof HTMLElement && el.hasAttribute('data-text-body')) {
        Object.defineProperty(css, 'height', { value: 16 * factor + 'px', configurable: true })
        Object.defineProperty(css, 'width', {
          value: el.style.width === 'max-content' ? 40 * factor + 'px' : '44px', configurable: true,
        })
      }
      return css
    })
    const paint = () => act(async () => {
      root.render(<LayerObjects objects={store().doc.objects} isolation={null} />)
    })
    await paint()
    expect(store().doc.objects).toEqual(items)
    factor = 1.5
    store().commit(literal('一组标注改字号'), (doc) => {
      for (const o of doc.objects) if (o.type === 'text') o.sizePt *= factor
    })
    let count = 0
    const stop = useDocumentStore.subscribe((s, p) => { if (s.doc !== p.doc) count++ })
    try {
      await paint()
    } finally {
      stop()
    }
    expect(count).toBe(1)
    const after = store().doc.objects
    for (const o of after) {
      expect(o.w).toBeCloseTo(fitWidthMm(mm(60), 9.6 * factor), 7)
      expect(o.h).toBeCloseTo(mm(24), 7)
    }
    expect(store().past).toHaveLength(1)
    store().undo()
    expect(store().doc.objects).toEqual(items)
    store().redo()
    expect(store().doc.objects).toEqual(after)
  })

  it('隐藏页仍留在 DOM 中，但不能量它，也不能把零宽的竖排回写到当前页', async () => {
    mockHeight(26)
    const labels = [label(0), { ...label(1), writingMode: 'vertical' as const }]
    store().silent((d) => { d.objects = labels })
    const before = store().doc
    const showLayer = (active: boolean) => act(async () => {
      root.render(<LayerObjects objects={labels} isolation={null} active={active} />)
    })
    await showLayer(false)
    const bodies = container.querySelectorAll('[data-text-body]')
    expect(bodies).toHaveLength(2)
    expect(store().doc).toBe(before)
    expect(observers.size).toBe(0)
    await showLayer(true)
    expect(store().doc.objects[0].h).toBeCloseTo(mm(26), 8)
    expect(observers.size).toBe(1)
    const delayed = draw([32, 30])
    const latest = store().doc
    await showLayer(false)
    expect(container.querySelector('[data-text-body]')).toBe(bodies[0])
    expect(observers.size).toBe(0)
    await act(async () => delayed())
    expect(store().doc).toBe(latest)
  })

  it('主动收框也只能取当前页上的同名标签，不能取预设缩略图或隐藏页', async () => {
    const sample = { ...label(0), rotationDeg: 0, w: 35 }
    const items = [sample]
    store().silent((d) => { d.objects = items })
    const render = (active: boolean) => act(async () => {
      root.render(<>
        <div data-object-id={sample.id}><TextView obj={sample} preview /></div>
        <LayerObjects objects={items} isolation={null} active={false} />
        {active && <LayerObjects objects={items} isolation={null} />}
      </>)
    })
    await render(false)
    const install = (el: HTMLElement, width: number) => {
      el.getBoundingClientRect = () => new DOMRect(0, 0, el.style.width === 'max-content' ? width : 110, 18)
    }
    for (const body of container.querySelectorAll<HTMLElement>('[data-text-body]')) install(body, 12)
    expect(fitBeforeRotate(sample)).toBeNull()
    await render(true)
    const bodies = container.querySelectorAll<HTMLElement>('[data-text-body]')
    expect(bodies).toHaveLength(3)
    install(bodies[2], 64)
    const fitted = fitBeforeRotate(sample)
    expect(fitted && 'w' in fitted && fitted.w).toBeCloseTo(fitWidthMm(mm(64), sample.sizePt), 7)
  })

  it('一条文字被移走时，保留的同组文字继续收得到新读数', async () => {
    await show([label(0), label(1), label(2)])
    const old = draw([16, 60, 16])
    await show([label(0), label(2)])
    const active = store().doc
    await act(async () => old())
    expect(store().doc).toBe(active)
    expect(await changed([16, 27])).toBe(1)
    expect(store().doc.objects[1].id).toBe('word2')
    expect(store().doc.objects[1].h).toBeCloseTo(mm(27), 7)
  })
})
