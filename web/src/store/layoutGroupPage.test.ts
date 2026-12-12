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

  it('减列后仍装不进页面：面板按同一系数等比缩小，整张网格落进页内；一条历史', async () => {
    const panel = (id: string, x: number, y: number) =>
      ({ id, type: 'panel', fileId: id + '.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 80, overrides: [], x, y, w: 100, h: 80, script: id + '.py' }) as unknown as CanvasObject
    await seed([panel('a', 0, 0), panel('b', 10, 10), panel('c', 20, 20), panel('d', 30, 30)])
    useDocumentStore.setState({ past: [], future: [] })
    createLayoutGroup('grid')
    expect(useDocumentStore.getState().past).toHaveLength(1)
    const os = objs()
    const k = os[0].w / 100
    expect(k).toBeLessThan(1)
    for (const o of os) {
      expect(o.w / 100).toBeCloseTo(k)
      expect(o.h / 80).toBeCloseTo(k)
      expect(o.x).toBeGreaterThanOrEqual(-1e-6)
      expect(o.y).toBeGreaterThanOrEqual(-1e-6)
      expect(o.x + o.w).toBeLessThanOrEqual(150 + 1e-6)
      expect(o.y + o.h).toBeLessThanOrEqual(100 + 1e-6)
    }
  })

  it('放得下时不缩', async () => {
    const panel = (id: string, x: number) =>
      ({ id, type: 'panel', fileId: id + '.pdf', fileKind: 'pdf', nativeW: 20, nativeH: 20, overrides: [], x, y: 0, w: 20, h: 20, script: id + '.py' }) as unknown as CanvasObject
    await seed([panel('a', 0), panel('b', 30)])
    createLayoutGroup('grid')
    for (const o of objs()) expect(o.w).toBe(20)
  })

  it('非面板成员本身就比页面宽：缩面板也装不下时不缩面板（Codex #2661）', async () => {
    const panel = { id: 'p', type: 'panel', fileId: 'p.pdf', fileKind: 'pdf', nativeW: 80, nativeH: 60, overrides: [], x: 0, y: 0, w: 80, h: 60, script: 'p.py' } as unknown as CanvasObject
    await seed([panel, rect('wide', 0, 70, 160, 10)])
    createLayoutGroup('grid')
    const p = objs().find((o) => o.id === 'p')!
    expect(p.w).toBe(80)
    expect(p.h).toBe(60)
  })
})
