/**
 * 「按期刊调整」只读此刻可编辑的图：已结束会话的 native 图还留着旧预览，但不能拿它写新编辑（M-03，
 * 与样式绑定的 `manifestOf` 同一口径）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject } from '@/types/document'

const seen: { panel: string }[][] = []
vi.mock('@/lib/journalUi', async (orig) => ({ ...(await orig<object>()), journalCatalogUi: () => true }))
vi.mock('@/lib/journalStyle', async (orig) => ({
  ...(await orig<object>()),
  journalStyleTargets: () => ({ journal: 'Fixture', minPt: 7, maxPt: null, latin: null, minLinePt: null }),
  journalStyleEdits: (input: { elements: { panel: string }[] }) => {
    seen.push(input.elements)
    return { edits: [], styleWrites: [], patches: [], texts: [], kept: [] }
  },
}))

const { journalStylePlan } = await import('./journalStyle')
const { useDocumentStore } = await import('./documentStore')
const { useRenderStore } = await import('./renderStore')

const panel = (id: string, fileKind: 'pdf' | 'runtime'): PanelObject =>
  ({
    id,
    type: 'panel',
    fileId: `F${id}`,
    fileKind,
    script: `${id}.py`,
    name: id,
    nativeW: 80,
    nativeH: 60,
    x: 0,
    y: 0,
    w: 80,
    h: 60,
    overrides: [],
    figureFrame: 1,
    ...(fileKind === 'runtime' ? { source: { captureSource: 'ggplot2' } } : {}),
  }) as unknown as PanelObject

const manifest = (stem: string) => ({
  stem,
  size_mm: [80, 60],
  elements: [{ gid: 'axes_0.xlabel', role: 'axis_label', label: 'x', bbox: [0, 0, 1, 1], draggable: false, editable: [{ prop: 'fontsize', type: 'number', value: 6 }] }],
})

beforeEach(() => {
  useRenderStore.getState().clear()
  seen.length = 0
})

describe('journalStylePlan 取数', () => {
  it('会话已结束的 native 图不进判据；普通图照常', async () => {
    const project = emptyProject()
    project.canvases[0].objects = [panel('a', 'pdf'), panel('n', 'runtime')]
    await useDocumentStore.getState().switchDocument(project, 'd_native_offline')
    for (const p of project.canvases[0].objects) seedExactRender(p as PanelObject, manifest((p as PanelObject).fileId) as never)
    journalStylePlan([])
    expect(seen.at(-1)?.map((e) => e.panel)).toEqual(['a'])
  })
})
