/** 新画布的默认名取最小的未占用 N（QA 1207 P2-18）：已有「Figure 1」与自起名的画布时，新的叫「Figure 2」。 */
import { describe, expect, it } from 'vitest'
import { defaultCanvasName, emptyProject } from '@/types/document'
import { useDocumentStore } from './documentStore'

describe('addCanvas 默认名', () => {
  it('Figure 1 + 自起名 → 新画布是 Figure 2，不是 Figure 3', async () => {
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_cname_' + Math.random())
    useDocumentStore.getState().renameCanvas(useDocumentStore.getState().canvases[0].id, defaultCanvasName(1))
    useDocumentStore.getState().addCanvas('kinetics_figure')
    const id = useDocumentStore.getState().addCanvas()
    const c = useDocumentStore.getState().canvases.find((x) => x.id === id)!
    expect(c.name).toBe(defaultCanvasName(2))
    const id2 = useDocumentStore.getState().addCanvas()
    expect(useDocumentStore.getState().canvases.find((x) => x.id === id2)!.name).toBe(defaultCanvasName(3))
  })
})
