/**
 * 投稿核对「保存到文件夹」与核对报告的纯函数（ADR 0216 §二.4 / §四 / §八.5）：文件名、格式建议、报告每一格的文字。
 *
 * 报告的每一格都在这里按界面语言写好，对话框里的预览与写进文件夹的 PDF 是**同一份** `SubmitReport`
 * （后端 `engine/submissionreport` 只排版不判断）。表达纪律照 §四：
 * 「核验」只照导出产物的 manifest 写——没有 manifest / 有 unknown 的写「没核到」，不写「已核验」；
 * 保存前还没导出，这一栏只写「保存时量」。
 */
import { t as translate } from '@/i18n'
import { PRODUCT_NAME } from './brand'
import type { ArtifactManifestSummary, ExportOutput, SubmissionCheckRequirement, SubmissionReportDoc } from './api'
import { inspectionState } from './artifactInspection'
import { checkFilename, outputName, stripOutputExtension } from './exportName'
import { journalExportAdvice, applyJournalExport } from './journalExport'
import { sourceHost } from './journalPick'
import type { JournalFieldSource } from './journals'
import { isV2Source, journalFactSnapshotUrl } from './journalV2'
import type { RasterKind } from './rasterKind'
import type { SpecBinding } from './specBinding'
import { isOutOfLimit, rowEntry, rowName, rowResult, rowWant } from './submitRows'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`submissionCheck.${key}`, { ns: 'dialogs', ...(values ?? {}) })

export type SubmitNaming = 'figure' | 'fig' | 'name'
export type SubmitFormat = 'pdf' | 'tiff' | 'png'
export const SUBMIT_FORMATS: readonly SubmitFormat[] = ['pdf', 'tiff', 'png']
export const SUBMIT_PPI_DEFAULT = 600

/**
 * 投稿文件的基名（不带扩展名）：Figure 1 / Fig1 / 画布名。画布名照导出的文件名规则（`exportName`，与后端严格同源）：
 * 先去掉认得的扩展名，不合规就退回 Figure N（不 trim——首尾空白由规则判掉）；去扩展名之后再查重，同名加「 (2)」。
 */
export function submitFileBases(names: readonly string[], naming: SubmitNaming, reserved: readonly string[] = []): string[] {
  // `reserved`：同一文件夹里别的文件占着的基名（核对报告）。画布恰好叫这个名字时让开，不然替换时报告会盖掉这张图
  const taken = new Set<string>(reserved.map((r) => r.toLowerCase()))
  return names.map((name, i) => {
    const n = i + 1
    let base = naming === 'figure' ? `Figure ${n}` : naming === 'fig' ? `Fig${n}` : stripOutputExtension(name, SUBMIT_FORMATS)
    if (naming === 'name' && checkFilename(base) !== null) base = `Figure ${n}`
    let out = base
    for (let k = 2; taken.has(out.toLowerCase()); k++) out = `${base} (${k})`
    taken.add(out.toLowerCase())
    return out
  })
}

/** 期刊建议的格式与 ppi（`journalExport`）：默认 PDF，期刊没列 PDF 时换成它列了的同类格式；ppi 只往上抬 */
export function submitExportDefaults(
  binding: SpecBinding | null | undefined,
  /** 这次要保存的画布里实际包含的图类（`exportImageKinds` 的并集）；缺省 / null = 有未定的 */
  kinds?: ReadonlySet<RasterKind> | null,
): { format: SubmitFormat; ppi: number } {
  const advice = journalExportAdvice(binding ?? null, kinds)
  const out = applyJournalExport({ formats: ['pdf'], dpi: String(SUBMIT_PPI_DEFAULT) }, advice)
  let format: SubmitFormat = (SUBMIT_FORMATS as readonly string[]).includes(out.formats[0]) ? (out.formats[0] as SubmitFormat) : 'pdf'
  // 期刊只列了位图（没有任何矢量格式）：同类替换换不过去，投稿文件按它列的位图出
  if (advice?.listed && !advice.listed.has(format) && !advice.partial.has(format)) {
    const raster = ['tiff', 'png'] as const
    format = raster.find((f) => advice.listed!.has(f)) ?? raster.find((f) => advice.partial.has(f)) ?? format
  }
  const ppi = Number(out.dpi)
  return { format, ppi: Number.isFinite(ppi) && ppi > 0 ? ppi : SUBMIT_PPI_DEFAULT }
}

/** 一张图这次保存的结果（保存之前没有） */
export interface SubmitSavedFile {
  canvasId: string
  name: string
  status: 'done' | 'failed'
  manifest: ArtifactManifestSummary | null
  /** 量到的尺寸（mm）：manifest 的 `size_pt` 优先，其次导出回执的 `dimensions.mm` */
  mm: [number, number] | null
  /** 写出文件的真实字节数；导出回执没给 = 缺省 */
  bytes?: number
  /** 成品量出来的色彩模式；回执没给 = 缺省 */
  colorSpace?: 'cmyk' | 'rgb'
  errorCode?: string
}

export function savedFileOf(canvasId: string, output: ExportOutput | undefined, fallbackName: string): SubmitSavedFile {
  if (!output || output.status !== 'done') {
    return { canvasId, name: output?.name || fallbackName, status: 'failed', manifest: output?.manifest ?? null, mm: null, errorCode: output?.error?.code }
  }
  const pt = output.manifest?.size_pt
  const mm: [number, number] | null = pt
    ? [(pt[0] * 25.4) / 72, (pt[1] * 25.4) / 72]
    : output.dimensions?.mm
      ? [output.dimensions.mm[0], output.dimensions.mm[1]]
      : null
  return {
    canvasId,
    name: output.name || fallbackName,
    status: 'done',
    manifest: output.manifest ?? null,
    mm,
    ...(typeof output.bytes === 'number' ? { bytes: output.bytes } : {}),
    ...(output.color_space ? { colorSpace: output.color_space } : {}),
  }
}

const fmtMm = (v: number) => String(Math.round(v * 10) / 10)
export const sizeText = (mm: readonly [number, number]) => `${fmtMm(mm[0])} × ${fmtMm(mm[1])} mm`

/**
 * 「核验」那一格：只照 manifest 说（§四）。尺寸核过就点名尺寸，其余没核到的照实说。
 * `fontsSaid`：这张图的字体未嵌入已经写在期刊要求那一行里，这里不再说第二遍——只在尺寸核过时略去，
 * 好让这一格仍有一句具体的话可说（否则会读成整份「已核验」）。
 */
export function verifyText(file: SubmitSavedFile, fontsSaid = false): string {
  if (file.status !== 'done') return st('report.notExported', { reason: st('report.exportFailed') })
  const s = inspectionState(file.manifest)
  const failed = fontsSaid && s.verified.includes('size') ? s.failed.filter((c) => c !== 'fonts_embedded') : s.failed
  if (failed.length) {
    const items = failed.map((c) => translate(`export.inspection.check.${c}`, { ns: 'dialogs', defaultValue: c })).join(st('figSep'))
    return st('report.verifyFailed', { items })
  }
  if (!s.verified.length) return st('report.notVerified')
  const head = s.verified.includes('size') ? st('report.sizeVerified') : st('report.verified')
  return s.unknown.length ? st('report.partlyVerified', { head }) : head
}

/** 报告里的一条要求 + 预览用的截图地址（PDF 里由对话框转成 PNG 再送） */
export interface SubmitReportItem {
  id: string
  name: string
  want: string
  result: string
  quote: string
  source: string
  snapshotSrc: string | null
}

export interface SubmitReport extends Omit<SubmissionReportDoc, 'items'> {
  items: SubmitReportItem[]
}

export interface SubmitReportInput {
  journal: { id: string; label: string }
  date: string
  canvases: readonly { id: string; name: string; skipped?: string; pageMm: [number, number] }[]
  /** 文件基名，按 `canvases` 的顺序 */
  bases: readonly string[]
  format: SubmitFormat
  requirements: readonly SubmissionCheckRequirement[]
  done: Readonly<Record<string, 'fixed' | 'acked'>>
  isJudged: (r: SubmissionCheckRequirement) => boolean
  v1Sources: Record<string, JournalFieldSource> | null
  /** v1 期刊库截图的资产根（`journalCatalogStore.assetBase`） */
  assetBase: string
  /** 保存之后才有：画布 id → 这次写出的文件 */
  saved?: ReadonlyMap<string, SubmitSavedFile>
}

/** 这一条在报告里的结果一句：判过的照判的说；没判过又没处理的一律「需要你确认」（§二.3） */
function itemResult(r: SubmissionCheckRequirement, input: SubmitReportInput, figNo: ReadonlyMap<string, number>): string {
  // 保存后按成品量出来的结论（文件字节、字体嵌入），盖过保存前点的「看过了」
  if ((r.file_size || r.check === 'font_embedding') && (r.state === 'pass' || isOutOfLimit(r))) return rowResult(r, undefined, figNo)
  // 同理：色彩模式按成品量出来的结论；转过的仍带一句颜色会变
  if (r.saved_color === 'rgb') return rowResult(r, undefined, figNo)
  if (r.saved_color === 'cmyk') return [rowResult(r, undefined, figNo), st('result.colorShift')].join(' · ')
  const done = input.done[r.id]
  if (done === 'acked') return st('report.acked')
  if (done === 'fixed' || r.state === 'fixed' || r.state === 'pass') return rowResult(r, done, figNo)
  if (input.isJudged(r) && r.state === 'choose') return rowResult(r, done, figNo)
  return st('report.needsConfirm')
}

export function buildSubmitReport(input: SubmitReportInput): SubmitReport {
  const figNo = new Map(input.canvases.map((c, i) => [c.id, i + 1]))
  const rows: [string, string, string][] = input.canvases.map((c, i) => {
    const file = outputName(input.bases[i], input.format)
    if (c.skipped) return [file, '—', st('report.notExported', { reason: st(`skipped.${c.skipped}`) })]
    const saved = input.saved?.get(c.id)
    if (!input.saved) return [file, sizeText(c.pageMm), st('report.measureOnSave')]
    if (!saved) return [file, '—', st('report.notExported', { reason: st('report.exportFailed') })]
    const fontsSaid = input.requirements.some(
      (r) => r.check === 'font_embedding' && r.per_canvas.some((pc) => pc.canvas === c.id && pc.unembedded),
    )
    return [saved.name || file, saved.mm ? sizeText(saved.mm) : '—', verifyText(saved, fontsSaid)]
  })
  // 顺序与结果页一致：判过的在前，其余按期刊库的顺序；用不上的不列
  const reqs = [...input.requirements.filter(input.isJudged), ...input.requirements.filter((r) => !input.isJudged(r))].filter(
    (r) => r.state !== 'not_applicable',
  )
  const items = reqs.map((r): SubmitReportItem => {
    const entry = rowEntry(r, input.v1Sources)
    const src = entry[1]
    const host = src.link || src.url ? sourceHost(src.link || src.url) : ''
    const file = src.snapshot?.file
    const snapshotSrc = file
      ? isV2Source(src)
        ? journalFactSnapshotUrl(input.journal.id, file)
        : input.assetBase + file
      : null
    return {
      id: r.id,
      name: rowName(r),
      want: rowWant(r, entry),
      result: itemResult(r, input, figNo),
      quote: src.quote ?? '',
      source: [host, src.retrieved].filter(Boolean).join(' · '),
      snapshotSrc,
    }
  })
  return {
    kicker: st('report.kicker'),
    title: input.journal.label,
    meta: st('report.meta', { date: input.date, count: input.canvases.length }),
    files: { head: [st('report.colFile'), st('report.colSize'), st('report.colVerify')], rows },
    items,
    footer: st('report.footer', { product: PRODUCT_NAME }),
    folio: st('report.folio'),
  }
}

/** 本地日期 YYYY-MM-DD（报告抬头） */
export function reportDate(d = new Date()): string {
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** 这次会写进文件夹的全部文件名（跳过的画布不算），外加核对报告：撞名要一次问全 */
export function submitTargetNames(
  canvases: readonly { skipped?: string }[],
  bases: readonly string[],
  format: SubmitFormat,
  reportBase: string,
): string[] {
  const out = canvases.flatMap((c, i) => (c.skipped ? [] : [outputName(bases[i], format)]))
  return [...out, outputName(reportBase, 'pdf')]
}
