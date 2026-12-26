/**
 * 投稿核对结果里一条要求怎么给人看（ADR 0216 §四）：名字、要求、出处卡条目、按钮上的字。纯函数。
 *
 * 名字与要求的说法复用期刊出处卡同一套（`journalPick.fieldLabel` / `valueText`），不另写一份；
 * 出处卡条目：v1 取期刊库的字段出处（与问题面板同一份），v2 由后端回的 `origin` 合成（原文、截图、链接只在本机）。
 */
import { t as translate } from '@/i18n'
import type { SubmissionCheckRequirement, SubmissionCheckTarget } from './api'
import { fieldLabel, strengthLabel, valueText } from './journalPick'
import type { JournalFieldSource } from './journals'
import { V2_SOURCE_PREFIX } from './journalV2'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`submissionCheck.${key}`, { ns: 'dialogs', ...(values ?? {}) })

const fmt = (n: number) => String(Math.round(n * 100) / 100)
const str = (v: unknown): string => (typeof v === 'string' ? v : '')

/** 出处卡的路径：v1 = 规则路径；v2 = 合成的 `v2.<主语>_<单位>`（词表 `journal.field.v2_*`，与「需要你确认」同一套） */
export function rowPath(r: SubmissionCheckRequirement): string {
  const o = r.origin
  if (o.catalog === 'v1') return str(o.path)
  // 本应无单位；带了单位的未知写法也走同一个名字，不露键名
  if (o.subject === 'font_embedding') return 'v2.font_embedding'
  // 来源里 `figure_format` 与 `file_format` 说的是同一件事，名字用同一个词
  const subject = str(o.subject) === 'figure_format' ? 'file_format' : str(o.subject) || 'requirement'
  return r.unit ? `v2.${subject}_${r.unit}` : `v2.${subject}`
}

const QUALIFIER: Record<string, JournalFieldSource['qualifier']> = { gte: 'min', lte: 'max' }

/** 出处卡条目。v1 优先用期刊库的字段出处（带出版社覆盖、截图、语气）；拿不到或是 v2 就按 `origin` 合成。 */
export function rowEntry(
  r: SubmissionCheckRequirement,
  v1Sources: Record<string, JournalFieldSource> | null,
): [string, JournalFieldSource] {
  const path = rowPath(r)
  const o = r.origin
  if (o.catalog === 'v1' && v1Sources?.[path]) return [path, v1Sources[path]]
  const link = str(o.link)
  const source: JournalFieldSource = {
    value: r.value,
    value_alt: null,
    qualifier: r.file_size ? 'max' : (QUALIFIER[r.relation ?? ''] ?? 'exact'),
    ...(r.strength ? { strength: r.strength as JournalFieldSource['strength'] } : {}),
    stage: (['submission', 'production', 'any'].includes(r.stage) ? r.stage : 'any') as JournalFieldSource['stage'],
    mark: str(o.mark),
    derivation: '',
    snapshot: (o.snapshot as JournalFieldSource['snapshot']) ?? null,
    unset: false,
    quote: str(o.quote),
    src: o.catalog === 'v2' ? `${V2_SOURCE_PREFIX}${str(o.fact_id)}` : '',
    ...(o.catalog === 'v2' ? { fact_id: str(o.fact_id) } : {}),
    rule_scope: 'journal',
    source_scope: 'journal',
    coverage: 'journal_specific',
    affects: r.source_state === 'preflight' ? 'preflight' : r.source_state === 'advice' ? 'advice' : 'info',
    url: link,
    link,
    anchor: '',
    kind: 'html',
    page: null,
    retrieved: str(o.retrieved),
    archive_url: '',
    overrides: null,
  }
  return [path, source]
}

const COLUMNS = ['single', 'double', 'one_half'] as const

/** 栏名（单栏 / 双栏 / 1.5 栏）；条件里没写栏 = null */
export function columnName(column: unknown): string | null {
  return typeof column === 'string' && (COLUMNS as readonly string[]).includes(column) ? st(`column.${column}`) : null
}

/** 这一条叫什么：检查项认得的用固定的词，其余用出处卡的字段名 */
export function rowName(r: SubmissionCheckRequirement): string {
  if (r.check === 'font_size_min' || r.check === 'font_size_max') {
    if (r.conditions.text_role === 'panel_label') return st('name.panelLabelSize')
  }
  // 字体嵌入的名字与出处卡同一个词
  if (r.check === 'font_embedding') return fieldLabel(rowPath(r))
  // 原文是一段宽度（80–180 mm）：叫「图宽」，不叫「最小宽度」
  if (r.check === 'width_min' && r.relation === 'interval') return st('name.width_final')
  if (r.check) return st(`name.${r.check}`)
  // 只是展示项、但条件写明了管分图标签的（v2「panel labels 8 pt」）
  if (r.conditions.text_role === 'panel_label' && r.origin.subject === 'font_size') return st('name.panelLabelSize')
  const label = fieldLabel(rowPath(r))
  // 词表里没有的 v2 主语（`figure_guidance_text` 这类）不把标识符露给人看
  return /^[a-z0-9_]+$/.test(label) ? st('name.other') : label
}

/** 这一条要什么（一短句）。栏宽带栏名；区间写成「120–136 mm」；名单用顿号连起来 */
export function rowWant(r: SubmissionCheckRequirement, entry: [string, JournalFieldSource]): string {
  const v = r.value
  const unit = r.unit ?? ''
  if (r.check === 'width_final' || (r.check === 'width_min' && r.relation === 'interval')) {
    const column = columnName(r.conditions.column)
    const width =
      typeof v === 'number'
        ? `${fmt(v)} mm`
        : v && typeof v === 'object' && typeof (v as Record<string, unknown>).lower === 'number'
          ? `${fmt((v as { lower: number }).lower)}–${fmt((v as { upper: number }).upper)} mm`
          : ''
    if (r.relation === 'lte') return st('want.atMost', { value: width })
    return column ? `${column} ${width}` : width
  }
  // 单个文件大小：「小于」与「不大于」同一个说法
  if (r.file_size) return st('want.atMost', { value: `${fmt(v as number)} ${unit}` })
  if (typeof v === 'number' && unit) {
    if (r.relation === 'lte') return st('want.atMost', { value: `${fmt(v)} ${unit}` })
    if (r.relation === 'gte') return st('want.atLeast', { value: `${fmt(v)} ${unit}` })
  }
  if (r.check === 'font_family' && Array.isArray(v)) return v.map(String).join(st('want.listSep'))
  // 只对印刷版要求的 CMYK，写清是哪个版本要
  if (r.color_mode === 'print_cmyk') return st('want.printCmyk')
  // 文件格式的名单直接写出来，不只说「有要求」
  if (entry[0] === 'info.formats_raw') return valueText(entry[0], { ...entry[1], qualifier: 'exact' })
  return valueText(entry[0], entry[1])
}

/** 原文语气的小标签：只有 must →「必须」、should →「建议」（ADR 0216 §四） */
export function rowStrength(r: SubmissionCheckRequirement): string | null {
  return strengthLabel({ strength: r.strength as JournalFieldSource['strength'] })
}

/** 一键改按钮上的字 */
export function fixLabel(target: SubmissionCheckTarget): string {
  if (target.op === 'canvas.width') return st('fix.width', { value: fmt(target.width_mm) })
  if (target.op === 'text.size') return st('fix.size', { value: fmt(target.size_pt) })
  if (target.op === 'line.width') return st('fix.line', { value: fmt(target.width_pt) })
  return st('fix.family', { family: target.family })
}

const outOf = (pc: SubmissionCheckRequirement['per_canvas'][number]): boolean =>
  !!(pc.over || pc.under || pc.unembedded || pc.mismatch || pc.rgb)

/** 量出来超过上限（最大高度、单个文件大小）、小于下限（最小宽度）、字体没嵌入、成品仍为 RGB 或子图编号写法不一致：留在「需要你确认」里，行尾写明 */
export const isOutOfLimit = (r: SubmissionCheckRequirement): boolean => r.per_canvas.some(outOf)

const RESULT_ORDER = ['fixed', 'pass', 'choose', 'fixable', 'confirm'] as const

/**
 * 这一条此刻的结果（灰色小字一句）。几张图结果不一样时逐类点名：「图 1、2、4 已改，图 3 等你选」；
 * 都一样（或只有一张图）就只说状态。`figNo`：画布 id → 图号。
 */
export function rowResult(
  r: SubmissionCheckRequirement,
  done: 'fixed' | 'acked' | undefined,
  figNo?: ReadonlyMap<string, number>,
): string {
  if (done === 'acked') return st('result.acked')
  const per = r.per_canvas.filter((pc) => pc.state !== 'not_applicable')
  const kinds = new Set(per.map((pc) => pc.state))
  const out = per.filter(outOf)
  if (out.length) {
    const word = st(
      out[0].mismatch
        ? 'result.labelMismatch'
        : out[0].unembedded
          ? 'result.notEmbedded'
          : out[0].rgb
            ? 'result.stillRgb'
            : out[0].under
              ? 'result.under'
              : 'result.over',
    )
    const figs = out.map((pc) => figNo?.get(pc.canvas)).filter((n): n is number => n !== undefined)
    return figNo && figNo.size > 1 && figs.length
      ? st('result.figs', { figs: figs.sort((a, b) => a - b).join(st('figSep')), state: word })
      : word
  }
  if (done === 'fixed' && !kinds.has('choose') && !kinds.has('fixable')) return st('result.fixed')
  if (!figNo || kinds.size <= 1 || figNo.size <= 1) {
    if (done === 'fixed' || r.state === 'fixed') return st('result.fixed')
    return st(`result.${r.state}`)
  }
  const sep = st('figSep')
  const parts: string[] = []
  // 有图能改 / 要选时，「看原文」那几张多半只是已经满足、没东西可改（没判过的行组件不说「符合」）：不点名它们，免得读成「有问题」
  const actionable = kinds.has('fixable') || kinds.has('choose') || kinds.has('fixed')
  for (const kind of RESULT_ORDER) {
    if (kind === 'confirm' && actionable) continue
    const nums = per
      .filter((pc) => pc.state === kind)
      .map((pc) => figNo.get(pc.canvas))
      .filter((n): n is number => n !== undefined)
      .sort((a, b) => a - b)
    if (nums.length) parts.push(st('result.figs', { figs: nums.join(sep), state: st(`result.${kind}`) }))
  }
  return parts.join(st('result.partSep'))
}
