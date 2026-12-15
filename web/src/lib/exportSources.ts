import { isAdoptedPanel } from './artifactValidation'
import { pdfRedrawCandidate, REDRAW_FRAME_OVERRIDE } from './scriptedBitmaps'
import { captureDocumentPreviewOwner } from '@/store/documentStore'
import { exactPanelRender, previewRenderForProject, useRenderStore, type RenderState } from '@/store/renderStore'
import type { FigureDocument, PanelObject } from '@/types/document'

type Renders = Pick<RenderState, 'tracked' | 'byKey' | 'stopped'>

/**
 * 脚本变更 / 重新构建后，tracked 的 PDF 即使没有图内修改，画布也显示新脚本画的图。
 * 只认本项目、本变体已经画出的版本。进过编辑、邻居补画等原因拿到清单并不代表要换掉原件。
 * 归档、图表和受保护的源各走自己的协议，不替它们添补丁。
 */
export function livePdfFrame(panel: PanelObject, renders: Renders, pj: string | null) {
  if (!renders.tracked[panel.fileId] || renders.stopped[panel.fileId] || !pdfRedrawCandidate(panel)) return null
  if (panel.figureOrigin !== undefined || panel.figureSnapshot !== undefined ||
      panel.chart || panel.chartSource !== undefined || isAdoptedPanel(panel)) return null
  return previewRenderForProject(exactPanelRender(renders, panel), pj) ? REDRAW_FRAME_OVERRIDE : null
}

/**
 * 在冻结请求输入时沿用现有的 savefig 重画记号。预检路由、实际请求和重试拿同一份，
 * 不改文档、撤销栈或用于查 manifest 的变体键，buildExportRequest 也不回读活动窗口。
 */
export function captureExportSources(
  doc: FigureDocument,
  panel: PanelObject | null = null,
  renders: Renders = useRenderStore.getState(),
) {
  if (!Object.keys(renders.tracked).length) return { doc, panel }
  const owner = captureDocumentPreviewOwner()
  if (!owner.still()) return { doc, panel }
  const source = (p: PanelObject) => {
    const frame = livePdfFrame(p, renders, owner.pj)
    return frame ? { ...p, overrides: [frame] } : p
  }
  let changed = false
  const objects = doc.objects.map(o => {
    if (o.type !== 'panel') return o
    const projected = source(o)
    if (projected !== o) changed = true
    return projected
  })
  return { doc: changed ? { ...doc, objects } : doc, panel: panel && source(panel) }
}
