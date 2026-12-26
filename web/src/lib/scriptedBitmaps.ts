import type { PanelFontFacts, PanelInfo } from './api'
import { artifactValidationIssue, isAdoptedPanel, isSourceBackedZeroEdit, isUnadoptedPngSource } from './artifactValidation'
import { engineTransport } from './engineTransport'
import { embedsDiskBitmap, type ExportRoute } from './exportRoute'
import { figureOriginFor, figureSnapshotFor } from './figureSnapshot'
import type { CanvasObject, PanelObject, PanelOverride } from '@/types/document'

/** 磁盘 PNG 仍是原件。脚本变动或同文件的其他副本出过图，都没有核对过这张图。 */
export function needsPngAdmission(o: PanelObject): boolean {
  return isUnadoptedPngSource(o) && !isAdoptedPanel(o) && !engineTransport() &&
    figureOriginFor(o) === undefined && o.figureSnapshot === undefined && !o.chart && o.chartSource === undefined
}

/**
 * 画布导出里，哪些面板会把磁盘上的整张位图嵌进去、却其实有脚本能把它重画成矢量（T-005）。
 *
 * 只认「没动过、还没采用的 PNG + 素材清单里有脚本」——`prepareScriptedBitmapsForRedraw` 能处理的正好是这些。
 * 已采用的面板画布导出本来就由脚本重画；带编辑的面板不会嵌原件位图；没脚本的只能照原样。
 * 来源判据只读 `embedsDiskBitmap`（route 在手读 route，否则走它的退路），不在这里另推一遍。
 * 有无脚本看 `assets[fileId].script`，与 `embedsDiskBitmap` 的退路同源。
 */
export function scriptedBitmapPanels(
  objects: readonly CanvasObject[],
  assets: Record<string, PanelInfo>,
  formats: readonly string[],
  route?: ExportRoute | null,
): PanelObject[] {
  return objects.filter((o): o is PanelObject =>
    o.type === 'panel' &&
    !o.hidden &&
    figureOriginFor(o) === undefined &&
    !isAdoptedPanel(o) &&
    isUnadoptedPngSource(o) &&
    !!assets[o.fileId]?.script &&
    embedsDiskBitmap(o, assets, 'canvas', formats, route),
  )
}

/**
 * 画布上给不给「用脚本重画」角标（T-005）：画布此刻显示的是磁盘上的**位图原件**，而它有脚本能重画。
 *
 * 两种：还没采用、没动过的 PNG 源图；来源驱动采用过、零编辑、仍显示原像素的（`showsRedraw` 没开）。
 * 另有 PDF 原件：零编辑、且原件的字体事实（`facts`，后端只读文件得出）说它用了 Type 3、有缺字或字体没嵌入。
 * 精确采用 / 换成矢量主文件 / 带编辑的面板显示的已是引擎图，不给。只读文档，不读文件、不执行任何东西
 * （打开项目零执行，ADR 0013 §6）。历史版本（`figureOrigin`）按它自己的执行重画，不给。
 */
export function redrawOffered(o: PanelObject, facts?: PanelFontFacts): boolean {
  if (o.hidden || !o.script || figureOriginFor(o) !== undefined) return false
  if (o.fileKind === 'pdf') return pdfRedrawCandidate(o) && pdfFontProblem(facts) !== null
  if (o.fileKind !== 'raster') return false
  return isUnadoptedPngSource(o) || isSourceBackedZeroEdit(o)
}

/**
 * PDF 原件改由脚本重画的那一条 override：`figure.frame = "savefig"`——按脚本自己存盘的图幅出图（ADR 0098），
 * 与磁盘上那份 PDF 同一个框，所以版面不动；它本身什么都不改，只让面板「有图内修改」→ 画布与导出都走引擎重画
 * （`figureFrameMigration.renderedByEngine`、引擎 `exportroute.wants_execution` 同一条判据）。撤销 / 重置即回原件。
 */
export const REDRAW_FRAME_OVERRIDE: Readonly<PanelOverride> = Object.freeze({ gid: 'figure', prop: 'frame', value: 'savefig' })

/**
 * 这一条是不是「用脚本重画」那条记号（`REDRAW_FRAME_OVERRIDE`）。它不是用户改的东西：属性页「N 项已修改」、
 * 恢复菜单的数字都不数它——进单图编辑后后台自动重画也会写它，用户没动过任何属性时页面上不该冒出「1 项已修改」
 * 并把旁边的控件挤窄。撤销 / 导出走重画的判据仍看 `overrides.length`，不受影响。
 */
export const isRedrawFrameOverride = (o: Pick<PanelOverride, 'gid' | 'prop' | 'value'>): boolean =>
  o.gid === REDRAW_FRAME_OVERRIDE.gid && o.prop === REDRAW_FRAME_OVERRIDE.prop && o.value === REDRAW_FRAME_OVERRIDE.value

/**
 * 有脚本、零编辑的 PDF 原件（T-005 补充）：画布显示的是磁盘上那份 PDF 本身。
 * 只看文档；给不给角标还要看原件的字体事实（`pdfFontProblem`）——好好的 PDF 原件不打扰。
 */
export function pdfRedrawCandidate(o: PanelObject): boolean {
  return o.fileKind === 'pdf' && !o.hidden && !!o.script && figureOriginFor(o) === undefined && o.overrides.length === 0
}

/** 一组对象里的 PDF 原件候选（`pdfRedrawCandidate`）：导出结果「重画并导出」先问它们的字体事实 */
export function pdfRedrawPanels(objects: readonly CanvasObject[]): PanelObject[] {
  return objects.filter((o): o is PanelObject => o.type === 'panel' && pdfRedrawCandidate(o))
}

/** 原件的字体问题：缺字、没嵌入压过 Type 3（前两样是看得见的错，Type 3 只是不好改） */
export function pdfFontProblem(facts?: PanelFontFacts): 'pdfMissingGlyphs' | 'pdfNotEmbedded' | 'pdfType3' | null {
  if (!facts?.readable) return null
  if (facts.missing_glyphs) return 'pdfMissingGlyphs'
  if (facts.not_embedded) return 'pdfNotEmbedded'
  if (facts.type3) return 'pdfType3'
  return null
}

/**
 * 透明背景（QA 1207 P1-5）：这张图的底色能不能一并去掉——后端 `_transparent_panel_ids` 的镜像：
 * 有可运行脚本（runtime 素材天生有；磁盘图看素材清单里的 `script`，与 `embedsDiskBitmap` 同源）、
 * 不是计算图表 / 静态 SVG 素材、没有历史版本 / 保存快照引用（那些走各自固定的来源）。
 * 满足的由脚本带着透明的 figure / axes 重画；不满足的（含没动过的位图原件）只去掉画布背景。
 */
export function transparentFillRedrawable(o: PanelObject, assets: Record<string, PanelInfo>): boolean {
  if (o.hidden || o.chart || o.fileKind === 'svg') return false
  if (figureOriginFor(o) !== undefined || figureSnapshotFor(o) !== undefined) return false
  // 零编辑的位图原件不算：它换不换成脚本重画归 ADR 0139 的采用闸管，导出不绕过；采用过的位图带着编辑，由脚本现画
  if (o.fileKind === 'raster' && (o.overrides.length === 0 || isSourceBackedZeroEdit(o))) return false
  return o.fileKind === 'runtime' || !!assets[o.fileId]?.script
}

/** 大预览向导出管线要一张去底色的图。显式快照只可携原引用交给导出器，禁止改用当前脚本。 */
export function needsTransparentPreview(o: PanelObject, assets: Record<string, PanelInfo>): boolean {
  if (engineTransport() || o.hidden || o.chart || o.chartSource !== undefined || o.figureOrigin !== undefined ||
      artifactValidationIssue(o)) return false
  if (o.figureSnapshot !== undefined) return !!figureSnapshotFor(o) && (o.fileKind === 'runtime' || !!assets[o.fileId]?.script)
  return transparentFillRedrawable(o, assets)
}

/**
 * 引擎这一次画出来的图里有没有「当前字体画不出」的字（会显示成方框）。字段只有后端 `manifest._glyph_scan()` 一处产生，
 * 预检的 `glyph-missing` 读的也是它（`lib/preflight.ts`）——这里不另造判据。
 */
export function manifestLosesGlyphs(manifest: { elements?: ReadonlyArray<{ glyphs_missing?: string[] }> } | null | undefined): boolean {
  return !!manifest?.elements?.some((e) => (e.glyphs_missing?.length ?? 0) > 0)
}
