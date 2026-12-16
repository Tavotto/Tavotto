/**
 * 线段路径的端点手柄（issue #2978）。判据的主语：渲染出来的 OverlaySvg DOM（有哪些手柄 / 命中带）、
 * 文档里路径锚点的页面坐标、`past` 历史条数。
 * - 单选一条「单个开放子路径、恰好两个锚点」的路径：只出两个端点手柄，没有 8 个缩放手柄与边带；
 * - 拖端点 = 只移动这一个锚点（另一端在页面上不动），一次拖动一条历史，撤销一步回到原样；
 * - 三个锚点的路径、闭合形状、多选：仍是选框（8 个手柄）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { literal } from '@/i18n'
import { dirsFor } from '@/lib/geometry'
import { pathToMm, rotatePoint, type XY } from '@/lib/pathEdit'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, useViewportStore } from '@/store/viewportStore'
import { emptyProject, isSegmentPath, type PathObject, type ShapeObject } from '@/types/document'
import { OverlaySvg } from './OverlaySvg'
import { startSegmentEndpointDrag } from './pathEditDrag'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const px = (mm: number) => mmToWorld(mm)
const down = (xMm: number, yMm: number) =>
  ({ clientX: px(xMm), clientY: px(yMm), button: 0, shiftKey: false, altKey: false, preventDefault() {}, stopPropagation() {} }) as unknown as React.PointerEvent
const fire = (type: 'pointermove' | 'pointerup', xMm: number, yMm: number) =>
  window.dispatchEvent(new MouseEvent(type, { clientX: px(xMm), clientY: px(yMm), bubbles: true }))

const seg = (over: Partial<PathObject> = {}): PathObject => ({
  id: 'p1',
  type: 'path',
  x: 10,
  y: 20,
  w: 40,
  h: 30,
  strokePt: 1,
  color: '#000',
  fill: null,
  subpaths: [{ closed: false, nodes: [{ p: [0, 1] }, { p: [1, 0] }] }],
  ...over,
})
const threeAnchors = (): PathObject =>
  seg({ subpaths: [{ closed: false, nodes: [{ p: [0, 1] }, { p: [0.5, 0], in: [0.25, 0], out: [0.75, 0], smooth: true }, { p: [1, 1] }] }] })
const closedTri = (): PathObject =>
  seg({ subpaths: [{ closed: true, nodes: [{ p: [0, 1] }, { p: [0.5, 0] }, { p: [1, 1] }] }] })
const closedTwo = (): PathObject => seg({ subpaths: [{ closed: true, nodes: [{ p: [0, 1] }, { p: [1, 0] }] }] })
const rect: ShapeObject = { id: 'r1', type: 'shape', shape: 'rect', x: 60, y: 20, w: 30, h: 20, strokePt: 1, color: '#111', fill: null }

let container: HTMLDivElement
let root: Root
const objects = () => useDocumentStore.getState().doc.objects
const past = () => useDocumentStore.getState().past.length
const onlyPath = () => objects().find((o) => o.type === 'path') as PathObject
const pagePoints = (o: PathObject): XY[] => pathToMm(o).flatMap((sp) => sp.nodes.map((n) => rotatePoint(o, n.p)))

async function select(objs: (PathObject | ShapeObject)[], ids: string[]) {
  useDocumentStore.getState().commit(literal('放对象'), (d) => {
    d.objects.push(...objs)
  })
  useDocumentStore.setState({ past: [], future: [] })
  useSelectionStore.getState().set(ids)
  await act(async () => root.render(<OverlaySvg />))
}
const q = (sel: string) => container.querySelectorAll(sel)

beforeEach(async () => {
  localStorage.clear()
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, originX: 0, originY: 0, viewW: 900, viewH: 700 })
  useUiStore.setState({ tool: 'select', snapEnabled: false, elementPanelId: null, cropTargetId: null, editingTextId: null, selectedGids: [] })
  useInteractionStore.getState().end()
  useSelectionStore.getState().clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_seg_' + Math.random())
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})
afterEach(async () => {
  await act(async () => root.unmount())
  container.remove()
  useInteractionStore.getState().end()
})

describe('线段路径选中：只有两个端点手柄', () => {
  it('判据 isSegmentPath / dirsFor：两锚点开放单子路径才算；其余仍给 8 个缩放柄', () => {
    expect(isSegmentPath(seg())).toBe(true)
    expect(dirsFor(seg())).toEqual([])
    for (const o of [threeAnchors(), closedTri(), closedTwo(), seg({ subpaths: [{ closed: false, nodes: [{ p: [0, 0] }, { p: [1, 1] }] }, { closed: false, nodes: [{ p: [0, 1] }, { p: [1, 0] }] }] })]) {
      expect(isSegmentPath(o)).toBe(false)
      expect(dirsFor(o)).toHaveLength(8)
    }
  })

  it('选中线段：两个端点手柄、没有 8 点缩放手柄与边带', async () => {
    await select([seg()], ['p1'])
    expect(q('[data-segment-endpoint]')).toHaveLength(2)
    expect(q('[data-handle]')).toHaveLength(0)
    expect(q('[data-edge-strip]')).toHaveLength(0)
    // 画法同直线 / 箭头的端点：圆形、填 --handle-fill、选区色描边（方块留给锚点编辑）
    const mark = q('[data-segment-endpoint]')[0] as SVGCircleElement
    expect(mark.tagName.toLowerCase()).toBe('circle')
    expect(mark.style.fill).toBe('var(--handle-fill)')
    expect(mark.getAttribute('stroke')).toBe('var(--color-sel)')
  })

  it('三锚点路径、闭合形状、多选：仍是选框（8 个手柄），没有端点手柄', async () => {
    await select([threeAnchors()], ['p1'])
    expect(q('[data-handle]')).toHaveLength(8)
    expect(q('[data-segment-endpoint]')).toHaveLength(0)
    await act(async () => root.unmount())
    root = createRoot(container)
    useDocumentStore.getState().commit(literal('换'), (d) => {
      d.objects.splice(0, 1, closedTwo())
    })
    await act(async () => root.render(<OverlaySvg />))
    expect(q('[data-handle]')).toHaveLength(8)
    expect(q('[data-segment-endpoint]')).toHaveLength(0)
  })

  it('线段 + 别的对象多选：不出端点手柄', async () => {
    await select([seg(), rect], ['p1', 'r1'])
    expect(q('[data-segment-endpoint]')).toHaveLength(0)
  })
})

describe('拖端点', () => {
  it.each([0, 40])('旋转 %s°：只动被拖的锚点，另一端在页面上不动；一次拖动一条历史，撤销一步', async (deg) => {
    const base = seg({ rotationDeg: deg || undefined })
    await select([base], ['p1'])
    const before = pagePoints(base)
    await act(() => {
      startSegmentEndpointDrag(down(before[1][0], before[1][1]), base, 1)
      fire('pointermove', before[1][0] + 5, before[1][1] - 3)
      fire('pointermove', before[1][0] + 10, before[1][1] - 6)
      fire('pointerup', before[1][0] + 10, before[1][1] - 6)
    })
    expect(past()).toBe(1)
    const after = pagePoints(onlyPath())
    expect(after[0][0]).toBeCloseTo(before[0][0], 9)
    expect(after[0][1]).toBeCloseTo(before[0][1], 9)
    expect(after[1][0]).toBeCloseTo(before[1][0] + 10, 9)
    expect(after[1][1]).toBeCloseTo(before[1][1] - 6, 9)
    useDocumentStore.getState().undo()
    expect(onlyPath()).toEqual(base)
  })

  it('按下不动松手：不进历史', async () => {
    const base = seg()
    await select([base], ['p1'])
    await act(() => {
      startSegmentEndpointDrag(down(10, 50), base, 0)
      fire('pointerup', 10, 50)
    })
    expect(past()).toBe(0)
    expect(onlyPath()).toEqual(base)
  })
})
