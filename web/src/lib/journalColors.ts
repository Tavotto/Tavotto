/**
 * 投稿核对的色彩模式行（ADR 0218 第 4 期 `color_mode`）。归类在后端 `journalfacts_fold.color_modes` 一处，
 * 这里只拿它和「这次保存出什么文件」对。本应用的画布导出是 RGB：
 *
 * * 收 RGB → 这一条通过；
 * * 只要 CMYK → 仍在「需要你确认」，行尾写明要另行转换。
 *
 * 存成 PDF 且画布里有静态 PDF 素材时两样都不说：素材保留自身的色彩空间，量不到。存成位图一定是 RGB，不受影响。
 *
 * 投稿核对只按画布导出（不走原件复制），所以这里只需要认静态 PDF 素材。
 */
import type { SubmissionCheckRequirement } from './api'
import { toExportObjects } from './exportPayload'
import type { ExportFormat } from './exportRequest'
import { captureExportSources } from './exportSources'
import type { FigureDocument } from '@/types/document'

/** 导出时这张画布会不会把磁盘上的某份 PDF 原样嵌进页面（不由引擎重画） */
export function embedsStaticPdf(doc: FigureDocument): boolean {
  const exported = captureExportSources(doc).doc.objects
  const pdf = new Set(exported.flatMap((o) => (o.type === 'panel' && o.fileKind === 'pdf' ? [o.fileId] : [])))
  return toExportObjects(exported).some(
    (o) => o.type === 'panel' && !!o.id && pdf.has(o.id) && !o.overrides && !o.figure_snapshot && !o.chart,
  )
}

/** 按这次保存的格式给色彩模式行下结论。没有变化回同一个数组。 */
export function judgeColorRows(
  reqs: SubmissionCheckRequirement[],
  format: ExportFormat,
  staticPdf: boolean,
): SubmissionCheckRequirement[] {
  if (staticPdf && format === 'pdf') return reqs
  let changed = false
  const out = reqs.map((r) => {
    if (!r.color_mode) return r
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
