import { beforeEach, describe, expect, it } from 'vitest'
import { annotationsInside } from '@/lib/annotationScale'
import { literal } from '@/i18n'
import { duplicateSelected } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { emptyProject } from '@/types/document'
import type { ArrowObject, CanvasObject, FigureDocument, PanelObject, PathObject } from '@/types/document'

const store = () => useDocumentStore.getState()
const get = <T extends CanvasObject>(id: string) => store().doc.objects.find((o) => o.id === id) as T
const box = (id: string, x: number): CanvasObject =>
  ({ id, type: 'shape', shape: 'rect', x, y: 10, w: 10, h: 10, strokePt: 1, color: '#000000' }) as CanvasObject
const lead = (): CanvasObject =>
  ({
    id: 'L', type: 'arrow', x: 20, y: 15, w: 30, h: 0, start: { rx: 0, ry: 0.5 }, end: { rx: 1, ry: 0.5 },
    strokePt: 0.75, color: '#000000', head: 'end',
    anchor: { v: 1, by: 'agent', anchors: [
      { role: 'from', item: { name: 'A', point: 'e', local_id: 'A' } },
      { role: 'to', item: { name: 'B', point: 'w', local_id: 'B' } },
    ] },
  }) as CanvasObject
const move = (id: string, x: number, y = 10) => (d: FigureDocument) => {
  const o = d.objects.find((q) => q.id === id)!
  o.x = x
  o.y = y
}
/** 两端的页面坐标 */
const ends = (id = 'L') => {
  const a = get<ArrowObject>(id)
  return [a.start, a.end].map((p) => [a.x + p.rx * a.w, a.y + p.ry * a.h].map((v) => Math.round(v * 1e4) / 1e4))
}

/** 自动保存会 PUT 到后端；这里只要不抛就行 */
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

beforeEach(async () => {
  localStorage.clear()
  await store().switchDocument(emptyProject(), 'd_test')
  store().commit(literal('摆场景'), (d) => {
    d.objects.push(box('A', 10), box('B', 50), lead())
  })
})

describe('引线跟随：提交与拖动', () => {
  it('一次提交挪了目标：端点跟过去，撤销一步全回来', () => {
    const before = structuredClone(store().doc.objects)
    store().commit(literal('挪'), move('B', 60, 20))
    expect(ends()).toEqual([[20, 15], [60, 25]])
    store().undo()
    expect(store().doc.objects).toEqual(before)
    store().redo()
    expect(ends()).toEqual([[20, 15], [60, 25]])
  })

  it('拖动逐帧跟随，拖回原位就回到原样，整个手势一步撤销', () => {
    const before = structuredClone(get('L'))
    store().beginTxn(literal('拖'))
    store().txnUpdate(move('B', 57, 13))
    store().txnUpdate(move('B', 70, 30))
    expect(ends()).toEqual([[20, 15], [70, 35]])
    store().txnUpdate(move('B', 50, 10))
    expect(get('L')).toEqual(before)
    store().txnUpdate(move('B', 60, 10))
    store().endTxn()
    expect(ends()).toEqual([[20, 15], [60, 15]])
    store().undo()
    expect(get('L')).toEqual(before)
  })

  it('引线和一端一起选中拖（每帧按起手位置写绝对值）：另一端仍连着，不越拖越歪', () => {
    store().beginTxn(literal('拖'))
    for (const dy of [3, 8, 8, 15]) {
      store().txnUpdate((d) => {
        move('A', 10, 10 + dy)(d)
        move('L', 20, 15 + dy)(d)
      })
    }
    store().endTxn()
    expect(ends()).toEqual([[20, 30], [50, 15]])
  })

  it('拖动途中两端恰好重合，拖开之后折线仍是原来的走法（先竖后横）', () => {
    const [from, to] = (lead().anchor!.anchors)
    store().commit(literal('折线'), (d) => {
      d.objects.push({
        id: 'K', type: 'path', x: 20, y: 15, w: 30, h: 20, strokePt: 1, color: '#000000', fill: null,
        subpaths: [{ closed: false, nodes: [{ p: [0, 0] }, { p: [0, 1] }, { p: [1, 1] }] }],
        anchor: { v: 1, by: 'agent', anchors: [{ ...from, role: 'node' }, { ...to, role: 'node' }] },
      } as CanvasObject)
    })
    store().beginTxn(literal('拖'))
    store().txnUpdate(move('B', 20, -10)) // 终点 (50,35) → (20,15)，与起点重合
    store().txnUpdate(move('B', 60, 20))
    store().endTxn()
    expect(get<PathObject>('K')).toMatchObject({ x: 20, y: 15, w: 40, h: 30 })
    expect(get<PathObject>('K').subpaths[0].nodes.map((n) => n.p)).toEqual([[0, 0], [0, 1], [1, 1]])
  })

  it('只拖引线自己：照用户放的来；之后目标再动，偏移保留', () => {
    store().commit(literal('挪引线'), move('L', 20, 18))
    expect(ends()).toEqual([[20, 18], [50, 18]])
    store().commit(literal('挪目标'), move('B', 55))
    expect(ends()).toEqual([[20, 18], [55, 18]])
  })

  it('后端算好的方案原样写，不再跟一次', () => {
    store().commit(literal('方案'), (d) => {
      move('B', 60)(d)
      move('L', 21, 40)(d)
    }, { anchors: 'asWritten' })
    expect(ends()).toEqual([[21, 40], [51, 40]])
  })

  it('复制：副本连着副本；只复制引线就不再跟原件', () => {
    useSelectionStore.getState().set(['A', 'B', 'L'])
    duplicateSelected()
    const copies = store().doc.objects.slice(3)
    const [a2, b2, l2] = copies
    expect(l2.anchor?.anchors.map((e) => e.item?.local_id)).toEqual([a2.id, b2.id])
    const was = ends()
    store().commit(literal('挪副本'), move(b2.id, 90, 40))
    expect(ends()).toEqual(was)
    expect(ends(l2.id)[1]).toEqual([90, 45])

    useSelectionStore.getState().set(['L'])
    duplicateSelected()
    expect(store().doc.objects.at(-1)!.anchor).toBeUndefined()
  })
})

describe('拖子图时带走哪些标注', () => {
  const panel = { id: 'P', type: 'panel', x: 0, y: 0, w: 100, h: 80 } as PanelObject
  const label = (target: string) =>
    ({ id: 'T', type: 'text', x: 30, y: 30, w: 10, h: 4, text: 'T', anchor: { v: 1, by: 'agent', anchors: [{ role: 'at', item: { name: 'x', local_id: target } }] } }) as CanvasObject

  it('锚在图外对象上的说明不被带走；锚在图里对象上的照旧带走', () => {
    expect(annotationsInside([panel, box('far', 200), label('far')], panel).map((o) => o.id)).toEqual([])
    expect(annotationsInside([panel, box('near', 20), label('near')], panel).map((o) => o.id)).toEqual(['near', 'T'])
  })
})
