/**
 * 期刊列出的导出格式（ADR 0218 第 4 期 `file_format`）。归一在后端 `journalfacts_fold.format_lists` 一处，
 * 这里只收它的结果，并给投稿核对的格式行下结论。
 *
 * 三种情况：已列出 / 只对部分图列出 / 未列出。**没有「不符合」**——期刊没列出不等于不收。
 */
import type { SubmissionCheckRequirement } from './api'
import type { ExportFormat } from './exportRequest'

export interface JournalFormats {
  /** 不带条件的名单里有它 */
  listed: ExportFormat[]
  /** 只在带条件（按图类等）的名单里有它 */
  partial: ExportFormat[]
  /** 原文写了任何常见格式均可：不说「未列出」 */
  any: boolean
}

// 只引类型：本文件被 `journalV2` 引用，引 `exportRequest` 的值会绕成 import 环。少写一种格式编译不过
const KNOWN: Record<ExportFormat, true> = { pdf: true, png: true, eps: true, tiff: true, svg: true }

const known = (v: unknown): ExportFormat[] =>
  Array.isArray(v) ? (Object.keys(KNOWN) as ExportFormat[]).filter((f) => v.includes(f)) : []

/** 校验并清洗后端回的那一项；一种格式都没列、也没写「均可」= 没有这一项 */
export function journalFormatsOf(raw: unknown): JournalFormats | null {
  if (typeof raw !== 'object' || raw === null) return null
  const r = raw as Record<string, unknown>
  const out = { listed: known(r.listed), partial: known(r.partial), any: r.any === true }
  return out.listed.length || out.partial.length || out.any ? out : null
}

/** 投稿核对：这次保存的格式在这一条不带条件的名单里 → 这一条通过；其余原样留在「需要你确认」。没有变化回同一个数组。 */
export function judgeFormatRows(
  reqs: SubmissionCheckRequirement[],
  format: ExportFormat,
): SubmissionCheckRequirement[] {
  const hit = (r: SubmissionCheckRequirement) => r.source_state !== 'preflight' && !!r.formats?.includes(format)
  return reqs.some(hit)
    ? reqs.map((r) => (hit(r) ? { ...r, source_state: 'preflight' as const, state: 'pass' as const } : r))
    : reqs
}
