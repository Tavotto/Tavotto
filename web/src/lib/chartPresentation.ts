import type { FigureDocument, PanelObject, PanelRotation } from '@/types/document'
import { originalExportBox } from '@/types/document'
import type { ComputedRenderFrame } from '@/lib/chartFrame'

/**
 * 计算图表包里随原图导出带出的画布呈现（ADR 0240）：重新打开、确认绑定时还给面板，
 * 让面板与导出时看起来一样。字段名与导出请求 `original` 的同名字段相同；后端已验证闭集与取值。
 */
export interface ChartPresentation {
  /** 导出时这张计算图的显示框（未裁剪、未旋转），mm */
  frame_mm: [number, number]
  crop?: { x: number, y: number, w: number, h: number }
  rotation?: number
  flip_h?: boolean
  flip_v?: boolean
  opacity?: number
  /** 单图留白（ADR 0161）：文件比图多出的边，只用来把面板摆回留白里面 */
  pad_mm?: [number, number, number, number]
}

type FrameDocument = Pick<FigureDocument, 'objects' | 'framePad' | 'framePadTight'>

/**
 * 把呈现写进面板草稿（同一事务里在 `applyComputedFrameDraft` 之前调用）：
 * - 面板此刻显示的是导出的整个文件（图在页面上的框 + 留白）；按它现在的缩放把面板收回到图的框；
 * - 原生尺寸换成计算图的显示框，裁剪 / 旋转 / 翻转 / 透明度原样；
 * - `chartFrame.originPt` 先对齐这次计算框的原点：随后的帧适配看到零位移，不再挪动裁剪。
 */
export function applyRestoredPresentation(
  doc: FrameDocument, panel: PanelObject, p?: ChartPresentation, frame?: ComputedRenderFrame,
): void {
  // 完整显示框与画布呈现相互独立。没有裁剪等呈现的 /2 包也要恢复原点。
  if (frame) panel.chartFrame = { version: 1, renderProfile: 'native-manifest/2', originPt: [frame.rect_pt[0], frame.rect_pt[1]] }
  if (!p) return
  const [fw, fh] = p.frame_mm
  const look = { crop: p.crop, rotation: (p.rotation ?? 0) as PanelRotation }
  const box = originalExportBox(look, { widthMm: fw, heightMm: fh })
  const [l, t, r] = p.pad_mm ?? [0, 0, 0, 0]
  const fileW = box.w + l + r
  if (!(fileW > 0) || !(panel.w > 0)) return
  const s = panel.w / fileW
  panel.x += l * s
  panel.y += t * s
  panel.w = box.w * s
  panel.h = box.h * s
  panel.nativeW = fw
  panel.nativeH = fh
  if (p.crop) panel.crop = { ...p.crop }
  else delete panel.crop
  if (p.rotation) panel.rotation = p.rotation as PanelRotation
  else delete panel.rotation
  if (p.flip_h) panel.flipH = true
  else delete panel.flipH
  if (p.flip_v) panel.flipV = true
  else delete panel.flipV
  if (p.opacity != null && p.opacity < 1) panel.opacity = p.opacity
  else delete panel.opacity
  restoreFramePad(doc, p)
}

/**
 * 留白还给单图画布（ADR 0161 / 0240）：画布与导出都只从 `doc.framePad` 取留白，面板收回到图的框之后不写回
 * 就会在下次导出时丢掉正留白、露出负留白原本裁掉的部分。只在这张图是画布上唯一的图时写——多图排版不用单图留白。
 * 写的是导出时的生效值，所以「紧凑」停靠记号一并清掉（不再按内容边缘重算）。
 */
export function restoreFramePad(doc: FrameDocument, p: ChartPresentation): void {
  if (!p.pad_mm) return
  if (doc.objects.filter((o) => o.type === 'panel').length !== 1) return
  const [l, t, r, b] = p.pad_mm
  doc.framePad = { l, t, r, b }
  delete doc.framePadTight
}
