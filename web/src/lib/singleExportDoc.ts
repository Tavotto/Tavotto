import type { CanvasObject, FigureDocument, PanelObject } from '@/types/document'
import { originalExportBox, originalExportCrop } from '@/types/document'
import type { OriginalOutputSpec } from './originalSpec'
import { singleFigureOf } from './figuresOf'
import { frameCanvasOf, isZeroPad, roundedFramePad, ZERO_PAD } from './framePad'
import type { FramePad } from '@/types/document'
import type { ExportClipPath, Manifest } from './api'
import { toExportClip } from './exportPayload'
import { clipChainOf, groupMasks, isActiveMask } from './groupTree'
import { DEFAULT_TEXT_BORDER_PT } from './typography'

/**
 * 单图编辑（原图口径）带入画布上的标注（QA-WIN-20）。
 *
 * 单图编辑的舞台画这张画布上的全部对象（图 + 标注 / 文字 / 形状，`workflows-and-original-spec.md`），而
 * `scope=original` 的请求只有一张图自己——标注因此在预览与导出文件里一起丢了。这里**不写第二套标注绘制**：
 * 有可见标注时，把「图 + 标注」合成一份**以原图图幅为页面**的文档：预览画它，请求的 `original.objects`
 * 取其中的标注部分（`annotationsOf`）；请求仍是 `scope=original`，后端用整版导出那条 RenderCore 合成路径
 * 把标注画在原图上（`app._export_produce_original_annotated`），没有第二套标注绘制。
 *
 * 合成口径（与 ADR 0028 §2.3「原图导出」一致）：
 * * 页面 = 这张图在导出页面上的框（`originalExportBox`：原图图幅 × 画布裁剪，转 90° 对调；没有规格不合成），面板落在 (0, 0)，
 *   **套用**画布上的裁剪 / 旋转 / 翻转 / 透明度（所见即所得，ADR 0028 §6），**不套用**缩放——与不带标注的原图导出是同一张图；
 * * 标注位置从画布映射到导出页面：以画布上的面板框左上角为原点、按 导出框 / 画布面板框 的比例缩放 x / y / w / h；
 *   字号、线宽、内边距、圆角这些长度量**同比缩放**（两轴不等比时取均值，与 `lib/writeBackAnnotations.toFigureMm`
 *   同一口径）：标注是用户对着画布上那张图摆的，导出后它与图的相对大小必须和画布上一样。图被缩小显示时
 *   （例如 figsize=(12,8) 的大图缩进页面），对齐图内文字设的 8 pt 文字框在原图里就是 16 pt——不缩的话导出后
 *   只剩图内文字的一半大，框里空出一大片。ADR 0028 / 共享规则 §8「不因面板缩小而缩字号」管的是**图自己的**
 *   字号，原图导出照旧不碰；比例恰为 1 时（单图编辑里图幅多被静默校正为真实图幅）只是平移；
 * * 图幅之外的标注被页面裁掉（页面就是图幅），不扩大页面。
 * * **画布留白**（ADR 0161，`pad`，导出 mm）：页面 = 图幅四周各加留白，面板落在 `(pad.l, pad.t)`，标注同量平移；
 *   负值由页面裁掉。请求里同一份留白进 `original.pad_mm`，后端按同一规则合成。
 *
 * 没有可见标注、也没有留白（或不是恰好一张可见的图）返回 `null`：调用方照旧发纯原图请求，载荷与从前逐字节一致。
 */
export function singleAnnotatedDocument(
  doc: FigureDocument,
  panel: PanelObject | null,
  spec: OriginalOutputSpec | null,
  framePad: FramePad = ZERO_PAD,
): FigureDocument | null {
  if (!panel || panel.hidden) return null
  const pad = roundedFramePad(framePad)
  const visible = doc.objects.filter((o) => !o.hidden)
  if (visible.filter((o) => o.type === 'panel').length !== 1) return null
  // 图被剪切蒙版裁着（ADR 0191）：蒙版本身是隐藏的，但这一张图要裁，同样走合成路径
  const clipped = clipChainOf(panel, groupMasks(doc.objects)).length > 0
  // 只有画布上的裁剪 / 旋转 / 翻转 / 透明度（没有标注、留白、蒙版）不合成：预览由单图预览按画布几何画
  // （`LookFrame`，与每张图的缩略图同一套），请求里照样带这些字段（ADR 0028 §6）；合成时下面保留它们
  if (!visible.some((o) => o.type !== 'panel') && isZeroPad(pad) && !clipped) return null
  if (!visible.some((o) => o.id === panel.id)) return null

  // 页面 = 请求里 `original.w_mm / h_mm` 的那个图幅（同一份 spec，含占位规格）：没有规格就没有图幅，不合成
  if (!spec || !(spec.widthMm > 0) || !(spec.heightMm > 0)) return null
  // 图在导出页面上的框：图幅 × 裁剪（转 90° 对调）——与请求、后端 `box_mm` 同一个框（`originalExportBox`）
  return figurePageDocument(doc, { ...panel, crop: originalExportCrop(panel, spec) }, originalExportBox(panel, spec), pad)
}

/** 把画布换算成「页面 = 图幅 + 留白」：图落在 `(pad.l, pad.t)`、按图幅大小，标注相对这张图不动。口径见文件头 */
function figurePageDocument<T extends Pick<FigureDocument, 'page' | 'objects'>>(
  doc: T,
  panel: PanelObject,
  box: { w: number; h: number },
  pad: FramePad,
): T {
  // 画布上的面板框（裁后、转后的包围盒）↔ 导出页面上的框：按比例映射，标注相对这张图的位置不变
  const sx = panel.w > 0 ? box.w / panel.w : 1
  const sy = panel.h > 0 ? box.h / panel.h : 1

  const mapped: CanvasObject[] = doc.objects.map((o) => {
    // 图保留它在画布上的裁剪 / 旋转 / 翻转 / 透明度，只换落位（与请求里同一组字段）
    if (o.id === panel.id) return { ...panel, x: pad.l, y: pad.t, w: box.w, h: box.h }
    return scaleLengths(
      { ...o, x: (o.x - panel.x) * sx + pad.l, y: (o.y - panel.y) * sy + pad.t, w: o.w * sx, h: o.h * sy },
      (sx + sy) / 2,
    )
  })
  const page = { w: box.w + pad.l + pad.r, h: box.h + pad.t + pad.b }
  return { ...doc, page: { ...doc.page, ...page }, objects: mapped }
}

/**
 * 单图编辑的画布按图本身的尺寸看（投稿核对，ADR 0216 修订 2026-12-26）：没有页面，文档里留着的页面尺寸只是默认值，
 * 普通导出也不看它。多图排版、标记了「按页面显示」的、图被隐藏的原样返回；已经是图幅大小的也原样返回（同一个引用）。
 */
export function singleFigureAsPage<T extends Pick<FigureDocument, 'page' | 'objects' | 'pageView' | 'framePad' | 'framePadTight'>>(
  doc: T,
  manifest: Manifest | null,
): T {
  const panel = singleFigureOf(doc)
  if (!panel || panel.hidden) return doc
  const { sizeMm, pad } = frameCanvasOf(doc, panel, manifest)
  if (!(sizeMm[0] > 0) || !(sizeMm[1] > 0)) return doc
  const out = figurePageDocument(doc, panel, { w: sizeMm[0], h: sizeMm[1] }, pad)
  const placed = out.objects.find((o) => o.id === panel.id)!
  const near = (a: number, b: number) => Math.abs(a - b) < 1e-3
  const unchanged =
    near(out.page.w, doc.page.w) && near(out.page.h, doc.page.h) &&
    near(placed.x, panel.x) && near(placed.y, panel.y) && near(placed.w, panel.w) && near(placed.h, panel.h)
  return unchanged ? doc : out
}

/** 每张图单独导出时只取这张图和裁它的蒙版。仍按单图那份映射换算，页面上的其它标注不跟走。 */
export function clippedFigureDocument(
  doc: FigureDocument,
  panel: PanelObject | null,
  spec: OriginalOutputSpec | null,
  masks = groupMasks(doc.objects),
): FigureDocument | null {
  if (!panel || !spec) return null
  const chain = clipChainOf(panel, masks)
  if (!chain.length) return null
  // 每张图单独导出也包括画布上隐藏的面板。
  const visible = panel.hidden ? { ...panel, hidden: false } : panel
  return singleAnnotatedDocument({ ...doc, objects: [visible, ...chain] }, visible, spec)
}

/** 标注里与框一起缩放的各向同性长度量（pt / mm）：字号、线宽、内边距、描边、圆角 */
function scaleLengths(o: CanvasObject, k: number): CanvasObject {
  if (k === 1) return o
  switch (o.type) {
    case 'text':
      return {
        ...o,
        sizePt: o.sizePt * k,
        ...(o.padding != null ? { padding: o.padding * k } : {}),
        // 有描边却没写 borderPt = 缺省 0.75 pt（`exportPayload` / `TextView` 同一缺省）：缺省值也要跟着缩
        ...(o.borderColor ? { borderPt: (o.borderPt ?? DEFAULT_TEXT_BORDER_PT) * k } : o.borderPt != null ? { borderPt: o.borderPt * k } : {}),
      }
    case 'arrow':
    case 'path':
    case 'shape':
      return {
        ...o,
        strokePt: o.strokePt * k,
        ...(o.dashPattern ? { dashPattern: o.dashPattern.map((v) => v * k) } : {}),
        ...(o.type === 'shape' && o.cornerRadius != null ? { cornerRadius: o.cornerRadius * k } : {}),
      }
    case 'pathText':
      return {
        ...o,
        sizePt: o.sizePt * k,
        ...(o.baselineOffsetPt != null ? { baselineOffsetPt: o.baselineOffsetPt * k } : {}),
      }
    default:
      return o
  }
}

/** 合成文档里的标注部分（非面板、可见）——就是请求里 `original.objects` 要带的那些，坐标已在原图图幅里 */
export function annotationsOf(annotated: FigureDocument): CanvasObject[] {
  // 剪切组里生效的蒙版（隐藏的）也带上：`toExportObjects` 要靠它给被裁的标注算 `clip`，它自己不进载荷（ADR 0191）
  const masks = groupMasks(annotated.objects)
  return annotated.objects.filter((o) => o.type !== 'panel' && (!o.hidden || isActiveMask(o, masks)))
}

/** 裁这张图的蒙版轮廓（外 → 内，坐标已在原图图幅里）：请求的 `original.clip`；没被裁 = 空 */
export function figureClipOf(annotated: FigureDocument): ExportClipPath[] {
  const panel = annotated.objects.find((o) => o.type === 'panel' && !o.hidden)
  if (!panel) return []
  return clipChainOf(panel, groupMasks(annotated.objects)).map(toExportClip)
}

/** `annotationsOf` 里有几个在图的**下面**（z 序里排在面板前面）：请求的 `original.objects_below` */
export function annotationsBelow(annotated: FigureDocument): number {
  const masks = groupMasks(annotated.objects)
  let below = 0
  for (const o of annotated.objects) {
    if (o.hidden || isActiveMask(o, masks)) continue
    if (o.type === 'panel') break
    below += 1
  }
  return below
}
