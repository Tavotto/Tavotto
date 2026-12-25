/**
 * 投稿核对的色彩模式行（ADR 0218 第 4 期 `color_mode`、ADR 0256）。归类在后端 `journalfacts_fold.color_modes` 一处，
 * 这里只拿它和「这次保存出什么文件」对。本应用的画布导出是 RGB；投稿核对保存可以把 PDF / TIFF 转成 CMYK。
 *
 * * 收 RGB → 这一条通过；
 * * 只要 CMYK、这次会转（选了 CMYK 且不是 PNG）→ 仍在「需要你确认」，行尾写明保存时转；保存后按成品下结论
 *   （`judgeSavedColorRows`）：全部成品量出来是 CMYK 才通过，还是 RGB 的按图点名；
 * * 只要 CMYK、这次不转（选了 RGB 或存 PNG）、以及只限印刷版的 → 行尾写明要另行转换。
 *
 * 存成 PDF 且画布里有静态 PDF 素材、又不转时两样都不说：素材保留自身的色彩空间，量不到。存成位图一定是 RGB，不受影响。
 *
 * 投稿核对只按画布导出（不走原件复制），所以这里只需要认静态 PDF 素材。
 */
import type { SubmissionCheckRequirement } from './api'
import { toExportObjects } from './exportPayload'
import type { ExportFormat } from './exportRequest'
import { captureExportSources } from './exportSources'
import type { SubmitSavedFile } from './submitReport'
import type { FigureDocument } from '@/types/document'

/** 导出时这张画布会不会把磁盘上的某份 PDF 原样嵌进页面（不由引擎重画） */
export function embedsStaticPdf(doc: FigureDocument): boolean {
  const exported = captureExportSources(doc).doc.objects
  const pdf = new Set(exported.flatMap((o) => (o.type === 'panel' && o.fileKind === 'pdf' ? [o.fileId] : [])))
  return toExportObjects(exported).some(
    (o) => o.type === 'panel' && !!o.id && pdf.has(o.id) && !o.overrides && !o.figure_snapshot && !o.chart,
  )
}

/** 这次保存要不要转成 CMYK：这本刊只收 CMYK、用户没改回 RGB、格式转得了 */
export function savesAsCmyk(
  reqs: readonly SubmissionCheckRequirement[],
  format: ExportFormat,
  choice: 'cmyk' | 'rgb',
): boolean {
  return choice === 'cmyk' && format !== 'png' && reqs.some((r) => r.color_mode === 'cmyk')
}

/** 按这次保存的格式给色彩模式行下结论（保存之前）。没有变化回同一个数组；保存后已有结论的行不动。 */
export function judgeColorRows(
  reqs: SubmissionCheckRequirement[],
  format: ExportFormat,
  staticPdf: boolean,
  choice: 'cmyk' | 'rgb',
): SubmissionCheckRequirement[] {
  const unknown = staticPdf && format === 'pdf'
  let changed = false
  const out = reqs.map((r) => {
    if (!r.color_mode || r.saved_color) return r
    if (savesAsCmyk([r], format, choice)) {
      if (r.will_convert) return r
      changed = true
      return { ...r, will_convert: true }
    }
    if (unknown) return r
    if (r.color_mode === 'rgb') {
      if (r.source_state === 'preflight') return r
      changed = true
      return { ...r, source_state: 'preflight' as const, state: 'pass' as const }
    }
    if (r.needs_conversion) return r
    changed = true
    return { ...r, needs_conversion: true }
  })
  return changed ? out : reqs
}

/**
 * 保存之后按成品下结论（只看 `color_space` 这个量测值，不看请求）。`files = null` = 撤掉上一次的结论。
 * 有图没导出、或回执没带量测值 → 不下结论；任何一张量出来是 RGB → 按图点名。
 */
export function judgeSavedColorRows(
  reqs: SubmissionCheckRequirement[],
  files: readonly SubmitSavedFile[] | null,
): SubmissionCheckRequirement[] {
  let changed = false
  const out = reqs.map((r) => {
    if (!r.will_convert) return r
    const per = (files ?? []).map((f) => {
      const space = f.status === 'done' ? f.colorSpace : undefined
      const state = space === 'cmyk' ? ('pass' as const) : ('confirm' as const)
      return { canvas: f.canvasId, state, ...(space === 'rgb' ? { rgb: true } : {}) }
    })
    const pass = per.length > 0 && per.every((p) => p.state === 'pass')
    const saved = pass ? ('cmyk' as const) : per.some((p) => p.rgb) ? ('rgb' as const) : undefined
    if (!saved && !r.saved_color) return r
    changed = true
    const { saved_color: _old, ...rest } = r
    return {
      ...rest,
      source_state: pass ? ('preflight' as const) : ('confirm' as const),
      state: pass ? ('pass' as const) : ('confirm' as const),
      per_canvas: saved ? per : [],
      ...(saved ? { saved_color: saved } : {}),
    }
  })
  return changed ? out : reqs
}
