/**
 * /2 面板的几何读出与写入必须是同一坐标系：文档存 S，手势与 bbox 在 F。
 * 量框（`elementBoxOf` / `alignEntries`）走 `displayAnchorOf`，写入侧
 * `setOverrides` 再换回 S 一次——零位移写回原值，竖直拖不横向漂。
 */
import { beforeEach, expect, it, vi } from 'vitest'
import { alignEntries } from '@/lib/elementGeom'
import { setOverrides } from '@/store/actions'
import type { Manifest } from '@/lib/api'
import { type PanelObject } from '@/types/document'
import { useDocumentStore } from '@/store/documentStore'
import { literal } from '@/i18n'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { seedExactRender } from '@/test/renderFixtures'
import { oldProject } from '@/test/oldProject'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: vi.fn(async () => ({ rev: 2, manifest: null, svg: null })),
}))

const PT_MM = 25.4 / 72
const FRAME = {
  version: 1 as const,
  source: 'computed-svg' as const,
  source_viewport_pt: [100, 100] as [number, number],
  rect_pt: [-21, -1, 122, 109] as [number, number, number, number],
  edit_basis: 'source-viewport-pt' as const,
}

const panel = (): PanelObject => ({
  id: 'p', type: 'panel', x: 0, y: 0, w: 122 * PT_MM, h: 109 * PT_MM,
  fileId: 'fig1.svg', fileKind: 'svg', nativeW: 122 * PT_MM, nativeH: 109 * PT_MM,
  overrides: [{ gid: 'legend', prop: 'loc_frac', value: [0.25, 0.4] }],
  chartFrame: { version: 1, renderProfile: 'native-manifest/2', originPt: [-21, -1] },
}) as unknown as PanelObject

const manifest = (): Manifest => ({
  stem: 'Fig1', size_mm: [122 * PT_MM, 109 * PT_MM],
  elements: [{
    gid: 'legend', role: 'legend', label: 'legend', draggable: true,
    bbox: [0.2, 0.2, 0.1, 0.1], anchor: [0.25, 0.4], drag_prop: 'loc_frac', editable: [],
  }],
} as unknown as Manifest)

beforeEach(async () => {
  useRenderStore.getState().clear()
  await useDocumentStore.getState().switchDocument(oldProject(), 'chart-frame-geometry')
  const p = panel()
  useDocumentStore.getState().commit(literal('准备'), (d) => { d.objects = [p] })
  seedExactRender(p, manifest(), { chartRevision: 'rev-1', renderFrame: FRAME })
})

it('组拖动零位移写回原 S 锚点；竖直位移不动水平分量', () => {
  const p = useDocumentStore.getState().doc.objects[0] as PanelObject
  expect(renderKeyOf(p)).toBe(renderKeyOf(panel()))
  const entries = alignEntries(p, manifest(), ['legend'])
  expect(entries).toHaveLength(1)
  const entry = entries[0]!

  // 零位移：量出来的框喂回去，落盘值必须还是原来的 S（不是 S 被当成 F 再换一次）
  expect(setOverrides(p.id, literal('移动'), [entry.write(entry.box)])).toBe(true)
  let stored = (useDocumentStore.getState().doc.objects[0] as PanelObject).overrides[0]!.value as number[]
  // 写入侧按 4 位小数取整（round4）：这里只要求「没被换基改掉」
  expect(stored[0]).toBeCloseTo(0.25, 3)
  expect(stored[1]).toBeCloseTo(0.4, 3)

  // 新变体画回来之后（精确帧同一版）再只往下拖：水平分量必须原样
  const p2 = useDocumentStore.getState().doc.objects[0] as PanelObject
  seedExactRender(p2, manifest(), { chartRevision: 'rev-2', renderFrame: FRAME })
  const entry2 = alignEntries(p2, manifest(), ['legend'])[0]!
  const moved: [number, number, number, number] = [entry2.box[0], entry2.box[1] + 0.1, entry2.box[2], entry2.box[3]]
  expect(setOverrides(p2.id, literal('移动'), [entry2.write(moved)])).toBe(true)
  stored = (useDocumentStore.getState().doc.objects[0] as PanelObject).overrides[0]!.value as number[]
  expect(stored[0]).toBeCloseTo(0.25, 3)
  expect(stored[1]).toBeGreaterThan(0.4)
})

it('replaces a page pin with an editable data point in a single move', () => {
  const p = useDocumentStore.getState().doc.objects[0] as PanelObject
  const note = {
    ...manifest().elements[0]!, gid: 'note', role: 'text', drag_prop: 'pos_data',
    anchor: [0.4, 0.6] as [number, number],
    data_coordinates: {
      x: [0, 10, 0.1, 0.9], y: [-4, 4, 0.9, 0.1], xscale: 'linear', yscale: 'linear',
    },
  } as Manifest['elements'][number]
  const old = {...p, overrides: [{ gid: 'note', prop: 'pos_frac', value: [0.4, 0.6] }]}
  useDocumentStore.getState().commit(literal('准备'), (d) => { d.objects = [old] })
  seedExactRender(old, {...manifest(), elements: [note]}, {chartRevision: 'data-note', renderFrame: FRAME})
  expect(setOverrides(old.id, literal('移动'), [{gid: 'note', prop: 'pos_data', value: [0.42, 0.5]}])).toBe(true)
  const edited = useDocumentStore.getState().doc.objects[0] as PanelObject
  expect(edited.overrides.map(o => o.prop)).toEqual(['pos_data'])
  const point = edited.overrides[0]!.value as number[]
  expect(point[0]).toBeCloseTo(4, 10)
  expect(point[1]).toBeCloseTo(0, 10)
})
