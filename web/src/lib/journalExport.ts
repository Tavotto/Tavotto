/**
 * 按期刊检查的项目，导出对话框的**初值**跟着期刊走（用户 2026-11-11 拍板）：
 *
 * - 分辨率取期刊**最高一档**（`info.dpi_by_kind` 各图类、三条按图类的 `min_raster_dpi_<图类>` 与 `min_raster_dpi`
 *   里最大的那个）：软件分不出这张图是线条图还是照片，取最高档哪类都满足；**只升不降**——用户自己的默认值更高就用他的。
 *   导出里实际包含的图类都已定（`exportImageKinds`：用户确认的位图、没有图像元素的脚本图）时，改按这些图类
 *   各自的门槛（按图类的路径，没有就 `min_raster_dpi`）取最高；任何一类拿不到数就整体回到最高一档（ADR 0227 §六）。
 *   期刊另写了更希望的分辨率（`info.preferred_raster_dpi`）且更高时取它。
 * - 格式：期刊列了接受的格式（`info.formats_raw`）时，默认勾着、但期刊没列出的那一种换成期刊列出的同类格式
 *   （位图换位图、矢量换矢量；PDF + PNG → PDF + TIFF）。没列出的格式照样能勾，气泡里说期刊没列出它。
 *   v2 的名单（`journalFormats`，ADR 0218 第 4 期）与 v1 的取**并集**：两边都没有才算没列出；只对部分图列出的单独说。
 *
 * 只读文档绑定里存的精简出处（`DocumentProfile.journalSources`，ADR 0155 §4），不查目录：已定稿的项目离线也一样。
 * 只是初值，判据不在这里——预检照旧只走 `preflight.runSpec` 那一条链。
 */
import type { JournalFieldSource } from './journals'
import { PPI_MAX, RASTER_FORMATS, type ExportFormat } from './exportRequest'
import type { JournalFormats } from './journalFormats'
import { isRasterKind, type RasterKind } from './rasterKind'

export interface JournalExportAdvice {
  /** 期刊名（气泡里说「X 未列出 PNG」） */
  journal: string
  /** 期刊里最高的分辨率要求（已夹到导出上限）；期刊没写 = null */
  dpi: number | null
  /** 分辨率的出处，给气泡：按图类 `[[图类, dpi], …]`；只有一个下限时是 `[['', dpi]]` */
  dpiParts: [string, number][]
  /** 期刊更希望的分辨率（比它的最低要求高才有）；气泡里单列一行，标「建议」 */
  preferred: number | null
  /** 期刊列出的、本应用导得出的格式；期刊没列格式（或列的一种都导不出）= null，格式不跟 */
  listed: ReadonlySet<ExportFormat> | null
  /** 只对部分图列出的（名单带图类等条件），不含 `listed` 里已有的 */
  partial: ReadonlySet<ExportFormat>
  /** 原文写了任何常见格式均可：不说「未列出」 */
  any: boolean
}

/** 期刊原文里的格式名 → 导出格式。JPEG / DOC 之类本应用不导，不进表 */
const FORMAT_NAMES: Record<string, ExportFormat> = {
  PDF: 'pdf',
  EPS: 'eps',
  TIF: 'tiff',
  TIFF: 'tiff',
  PNG: 'png',
  SVG: 'svg',
}

const FORMAT_VALUES = Object.values(FORMAT_NAMES)

function formatOf(name: string): ExportFormat | null {
  // 「eps（可编辑原始矢量图）」「TIFF files」：取开头那个词
  const head = /^[A-Za-z]+/.exec(name.trim())?.[0]?.toUpperCase()
  return head ? (FORMAT_NAMES[head] ?? null) : null
}

const live = (s: JournalFieldSource | undefined) => (s && !s.unset ? s : undefined)

/** 按图类的分辨率下限路径（ADR 0227 §五；`journals.ts` 的规则路径） */
const KIND_PATHS: Record<RasterKind, string> = {
  line_art: 'min_raster_dpi_line_art',
  photo: 'min_raster_dpi_photo',
  combination: 'min_raster_dpi_combination',
}

/**
 * `dpiParts` 的键（图类本身 / `info.dpi_by_kind` 的原始键）→ 图类。认得出的（`photo` / `line_art` / `line art`）
 * 由界面按检查器同一套名称翻译；认不出的（`halftone`、`combination art` 等）返回 null，原样显示、不编新词。
 */
export const dpiKindOf = (key: string): RasterKind | null => {
  const k = key.trim().toLowerCase().replace(/[\s-]+/g, '_')
  return isRasterKind(k) ? k : null
}

const positive = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v) && v > 0

export function journalExportAdvice(
  binding: { journalRef?: { label: string }; journalSources?: Record<string, JournalFieldSource>; journalFormats?: JournalFormats } | null | undefined,
  /** 导出里实际包含的图类（`exportImageKinds`）；缺省 / null = 有未定的，走期刊最高一档 */
  kinds?: ReadonlySet<RasterKind> | null,
): JournalExportAdvice | null {
  if (!binding?.journalRef || !binding.journalSources) return null
  const src = binding.journalSources

  const dpiParts: [string, number][] = []
  const byKind = live(src['info.dpi_by_kind'])?.value
  if (byKind && typeof byKind === 'object' && !Array.isArray(byKind)) {
    for (const [kind, v] of Object.entries(byKind as Record<string, unknown>)) {
      if (positive(v)) dpiParts.push([kind, v])
    }
  }
  const floor = live(src.min_raster_dpi)?.value
  const kindFloor = (k: RasterKind): number | null => {
    const v = live(src[KIND_PATHS[k]])?.value
    return positive(v) ? v : null
  }
  // 按图类的路径也是期刊的一档（v2 事实折出来的，没有 `info.dpi_by_kind`），一并进「最高一档」
  for (const k of Object.keys(KIND_PATHS) as RasterKind[]) {
    const v = kindFloor(k)
    if (v !== null) dpiParts.push([k, v])
  }
  if (!dpiParts.length && positive(floor)) dpiParts.push(['', floor])
  let top = Math.max(0, ...dpiParts.map(([, v]) => v), typeof floor === 'number' ? floor : 0)
  // 实际包含的图类都已定、且每一类都有门槛（按图类的路径，没有就通用下限）：只取这些类里最高的
  if (kinds && kinds.size) {
    const need = [...kinds].map((k) => kindFloor(k) ?? (positive(floor) ? floor : null))
    if (need.every((v): v is number => v !== null)) {
      top = Math.max(...need)
      dpiParts.length = 0
      for (const k of kinds) dpiParts.push([k, kindFloor(k) ?? (floor as number)])
    }
  }
  // 期刊另写了更希望的分辨率（「最低 300，更希望 600」）：比上面都高才取它；预检照旧只按最低值判
  const wanted = live(src['info.preferred_raster_dpi'])?.value
  const preferred = positive(wanted) && wanted > top ? wanted : null
  if (preferred !== null) top = preferred
  const dpi = top > 0 ? Math.min(top, PPI_MAX) : null

  const v2 = binding.journalFormats
  const all = new Set<ExportFormat>(v2?.listed ?? [])
  const raw = live(src['info.formats_raw'])?.value as { preferred?: unknown; accepted?: unknown } | undefined
  if (raw && typeof raw === 'object') {
    const names = [raw.preferred, raw.accepted].flatMap((x) => (Array.isArray(x) ? x.map(String) : []))
    for (const name of names) {
      const f = formatOf(name)
      if (f) all.add(f)
    }
  }
  const partial = new Set((v2?.partial ?? []).filter((f) => !all.has(f)))
  const listed = all.size || partial.size ? all : null

  if (dpi === null && listed === null) return null
  return { journal: binding.journalRef.label, dpi, dpiParts, preferred, listed, partial, any: v2?.any ?? false }
}

/** 这种格式在期刊名单里的情况；null = 列出了，或没有名单可比 */
export function formatNote(advice: JournalExportAdvice | null, f: ExportFormat): 'partial' | 'unlisted' | null {
  if (!advice?.listed || advice.any || advice.listed.has(f)) return null
  return advice.partial.has(f) ? 'partial' : 'unlisted'
}

/** 替换候选：同类里期刊列出的，按这个顺序挑；EPS 不当候选（它能不能导要看这张图有没有脚本） */
const RASTER_ORDER: ExportFormat[] = ['tiff', 'png']
const VECTOR_ORDER: ExportFormat[] = ['pdf', 'svg']

/**
 * 把一组初值按期刊调一遍（纯函数、幂等）。格式只换不删：同类里期刊一个都没列（或只列了 EPS）就原样留着，
 * 由气泡说明——不让一次「跟期刊」把格式清空。
 */
export function applyJournalExport(
  base: { formats: readonly string[]; dpi: string },
  advice: JournalExportAdvice | null,
): { formats: string[]; dpi: string } {
  if (!advice) return { formats: [...base.formats], dpi: base.dpi }
  const cur = Number(base.dpi)
  const dpi = advice.dpi !== null && (!Number.isFinite(cur) || advice.dpi > cur) ? String(advice.dpi) : base.dpi
  const { listed, partial } = advice
  if (!listed) return { formats: [...base.formats], dpi }
  const out: string[] = []
  for (const f of base.formats) {
    if (listed.has(f as ExportFormat) || !(FORMAT_VALUES as readonly string[]).includes(f)) {
      if (!out.includes(f)) out.push(f)
      continue
    }
    const order = RASTER_FORMATS.includes(f as ExportFormat) ? RASTER_ORDER : VECTOR_ORDER
    // 同类里期刊列出的那一种（已经勾着也算：PDF + TIFF + PNG → PDF + TIFF）；同类一个都没列就留着原来的
    // 自己或同类只对部分图列出时：先换成全都列出的，没有才留 / 换部分列出的
    const pick = order.find((g) => listed.has(g)) ?? (partial.has(f as ExportFormat) ? f : order.find((g) => partial.has(g))) ?? f
    if (!out.includes(pick)) out.push(pick)
  }
  return { formats: out, dpi }
}
