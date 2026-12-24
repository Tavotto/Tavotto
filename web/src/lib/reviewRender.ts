import type { ExportRequest } from '@/lib/api'
import { buildExportRequest, originalAvailability } from '@/lib/exportRequest'
import { captureExportSources } from '@/lib/exportSources'
import { isKnownObject } from '@/types/document'
import { frameCanvasOf, isZeroPad } from '@/lib/framePad'
import { annotationsBelow, annotationsOf, figureClipOf, singleAnnotatedDocument } from '@/lib/singleExportDoc'
import { useDocumentStore } from '@/store/documentStore'
import { exactPanelManifest, useRenderStore } from '@/store/renderStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import type { PanelObject } from '@/types/document'

/** 此刻 render 输入的签名（djb2 over JSON）：页面尺寸 / 留白 / 对象 / 图内修改任何一项变了它就变；取不出 render = 固定串 */
export function reviewRenderSignature(): string {
  const json = JSON.stringify(buildReviewRender()) ?? 'null'
  let h = 5381
  for (let i = 0; i < json.length; i++) h = ((h << 5) + h + json.charCodeAt(i)) | 0
  return `${json.length}:${h}`
}

const OBJECT_ID = /^[A-Za-z0-9_-]{1,64}$/

/**
 * 「分享审阅」要引擎渲染什么（ADR 0187 / local-api 补充）：就是导出那条路径里的 `original` 段（单图编辑）或 `canvas` 段（排版）
 * ——**原样取自 `buildExportRequest`**，不另拼。单图带标注 / 画布留白的取法与导出对话框同一份。
 * 取不出来（图的源文件不在等）返回 null，调用方按 `render_failed` 说。
 */
export function buildReviewRender(objectId?: string): Pick<ExportRequest, 'original' | 'canvas'> | null {
  const { doc, documentId } = useDocumentStore.getState()
  const ws = useWorkspaceStore.getState()
  const base = { formats: ['png'], filename: 'review', ppi: 300, documentId, doc } as const
  try {
    // `objectId`：指定要这一张图（改图助手的确认卡，与此刻在看排版还是单图无关）
    const single = objectId ?? (ws.mode === 'fast_edit' ? ws.activePanelId : null)
    if (single) {
      const panel = doc.objects.find((o): o is PanelObject => o.id === single && o.type === 'panel') ?? null
      if (!panel) return null
      const av = originalAvailability(panel.fileId, { panel })
      if (!av.ok) return null
      const manifest = exactPanelManifest(useRenderStore.getState(), panel)
      const framePad = !(isZeroPad(doc.framePad) && !doc.framePadTight?.length) ? frameCanvasOf(doc, panel, manifest).pad : null
      const annotated = singleAnnotatedDocument(doc, panel, av.spec, framePad ?? undefined)
      const { request } = buildExportRequest({
        ...base,
        scope: 'original',
        figureId: panel.fileId,
        ...captureExportSources(doc, panel),
        spec: av.spec,
        annotations: annotated ? annotationsOf(annotated) : undefined,
        figureClip: annotated ? figureClipOf(annotated) : undefined,
        annotationsBelow: annotated ? annotationsBelow(annotated) : 0,
        framePad,
      })
      if (!request.original) return null
      // 单图上的标注也带不透明 object_id（与 `toExportObjects` 同一条过滤，按下标对应；对不上就一个都不带）
      const visible = (annotated ? annotationsOf(annotated) : []).filter((o) => !o.hidden && isKnownObject(o))
      const objs = request.original.objects
      if (objs && objs.length === visible.length) {
        const objects = objs.map((e, i) => (OBJECT_ID.test(visible[i].id) ? { ...e, object_id: visible[i].id } : e))
        return { original: { ...request.original, objects } }
      }
      return { original: request.original }
    }
    const { request } = buildExportRequest({ ...base, ...captureExportSources(doc), scope: 'canvas' })
    if (!request.canvas) return null
    // 排版里每个面板带文档对象自己的不透明 id：导出请求里的 `id` 是图的项目内路径，不能出机（引擎只认 object_id）。
    // 与 `toExportObjects` 同一条过滤（隐藏的、不认识的不进载荷），所以按下标对应；面板名不含路径分隔符时一并带作显示名
    const visible = doc.objects.filter((o) => !o.hidden && isKnownObject(o))
    const objects = request.canvas.objects.map((e, i) => {
      const o = visible[i]
      if (!o || !OBJECT_ID.test(o.id)) return e
      // 画布标注（文字 / 箭头 / 形状 / 路径）也带不透明 id，引擎据此生成可点选的元素；显示名只给面板（标注的标签由引擎按类型起）
      if (o.type !== 'panel') return { ...e, object_id: o.id }
      const label = o.name && !/[\\/]/.test(o.name) ? { label: o.name } : {}
      return { ...e, object_id: o.id, ...label }
    })
    return { canvas: { ...request.canvas, objects } }
  } catch {
    return null
  }
}
