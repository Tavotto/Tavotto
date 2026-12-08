/** 网格排布按页面选列数、起点钳进页面（QA 1207 P1-3b）；只在创建时，已有组重排不变。 */
import { beforeEach, describe, expect, it } from 'vitest'
import { literal } from '@/i18n'
import { emptyProject, type CanvasObject } from '@/types/document'
import { createLayoutGroup } from './actions'
import { useDocumentStore } from './documentStore'
import { useSelectionStore } from './selectionStore'

const rect = (id: string, x: number, y: number, w = 50, h = 40): CanvasObject =>
  ({ id, type: 'shape', shape: 'rect', x, y, w, h, strokePt: 1, color: '#000000', fill: '#ff0000' }) as CanvasObject

async function seed(items: CanvasObject[]) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_lgp_' + Math.random())
  useDocumentStore.getState().commit(literal('放对象'), (d) => {
    d.page = { w: 150, h: 100 }
    d.objects.push(...items)
  })
  useSelectionStore.getState().set(items.map((o) => o.id))
}
const objs = () => useDocumentStore.getState().doc.objects

describe('createLayoutGroup(grid) 感知页面', () => {
  beforeEach(() => useSelectionStore.getState().set([]))

  it('4 张 50 宽图：2 列放不进 150 宽页面则减到能放下，且都在页面内', async () => {
    await seed([rect('a', 0, 0, 80), rect('b', 90, 0, 80), rect('c', 0, 50, 80), rect('d', 90, 50, 80)])
    createLayoutGroup('grid')
    const g = useDocumentStore.getState().doc.layoutGroups![0]
    expect(g.cols).toBe(1)
    for (const o of objs()) expect(o.x + o.w).toBeLessThanOrEqual(150 + 1e-6)
    for (const o of objs()) expect(o.x).toBeGreaterThanOrEqual(0)
  })

  it('原图散在页面外：起点钳回页面内', async () => {
    await seed([rect('a', 300, 200), rect('b', 360, 200)])
    createLayoutGroup('grid')
    for (const o of objs()) {
      expect(o.x).toBeGreaterThanOrEqual(0)
      expect(o.y).toBeGreaterThanOrEqual(0)
    }
  })

  it('页面放得下时保持 ceil(√n) 列', async () => {
    await seed([rect('a', 0, 0, 20, 20), rect('b', 30, 0, 20, 20), rect('c', 0, 30, 20, 20), rect('d', 30, 30, 20, 20)])
    createLayoutGroup('grid')
    expect(useDocumentStore.getState().doc.layoutGroups![0].cols).toBe(2)
  })
})
