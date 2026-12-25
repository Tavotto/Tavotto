/**
 * 期刊选择器与出处卡的**判据层**（ADR 0155 §3b / §4；组件只渲染这里算出来的东西）。
 *
 *   选期刊   `pickJournal`：中性底 `journal-base-v1` + 该期刊折出的覆盖 + `journalRef` + 精简出处，一份绑定；
 *            同时算出画布页宽该跟到哪一栏（只读 `derivePageColumns`，没写栏宽就不动页宽）
 *   搜索     `searchJournals`：名称 / 缩写（aliases）/ ISSN；`groupByPublisher` 按出版社分组
 *   出处卡   `fieldLabel` / `valueText` / `cardSentence` / `highlightQuote`：一句话 + 原文摘录里命中的数加 `<mark>`
 *
 * 快照缺失的项一律说「当前快照未记录」，**不拿任何别的规范补**；`typical` / `recommended` / `range` 的值显示原话，
 * 不显示成一个像判据的数。
 */
import { currentLocale, t as translate } from '@/i18n'
import {
  JOURNAL_BASE_PROFILE_ID,
  SEVERITY_BUMP,
  aliasKey,
  catalogRev,
  journalOverride,
  journalProfile,
  journalSources,
  listJournals,
  type JournalCatalog,
  type JournalFieldSource,
  type JournalSummary,
} from './journals'
import { pickLabel } from './pageColumns'
import { PAGE_MM_MAX, PAGE_MM_MIN } from './pageRange'
import { MAX_HEIGHT_KEYS, PANEL_LABEL_BOLD_KEYS, PANEL_LABEL_CASE_KEYS, derivePageColumns, type PageColumnSpec } from './profile'
import { bindingFor, builtinEntryById, type JournalPrev, type JournalRef, type SpecBinding } from './specBinding'

const jt = (key: string, values?: Record<string, unknown>) =>
  translate(`journal.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/* ------------------------------ 旧 id 别名换绑 ----------------------------- */

/**
 * 项目里存的期刊 id 在目录里找不到时，按别名找它现在叫什么：`id` **精确等于**（逐字、不做 NFKC / 大小写折叠）
 * 某本刊 `aliases` 里的一项，且只匹配到唯一一本，才返回那本刊的新 id；id 本身在目录里、没匹配到、匹配到多本，一律 `null`。
 * 目录加载校验保证别名不会与任何现行 id 撞名，所以「id 在目录里」与「按别名换绑」互斥；这里仍先判前者，不依赖那条保证。
 */
export function resolveJournalAlias(id: string, catalog: JournalCatalog): string | null {
  if (Object.prototype.hasOwnProperty.call(catalog.journals, id)) return null
  const hits = Object.entries(catalog.journals).filter(([, j]) => (j.aliases ?? []).includes(id))
  return hits.length === 1 ? hits[0][0] : null
}

/* ------------------------------- 搜索与分组 ------------------------------- */

const issnKey = (s: string) => aliasKey(s).replace(/[-\s]/g, '')

/** 名称 / 缩写 / ISSN 命中（NFKC 后小写、子串）；空查询 = 全部。ISSN 带不带连字符都认。 */
export function searchJournals(list: JournalSummary[], query: string): JournalSummary[] {
  const q = aliasKey(query.trim())
  if (!q) return list
  const qIssn = issnKey(q)
  return list.filter(
    (j) =>
      aliasKey(j.label).includes(q) ||
      j.aliases.some((a) => aliasKey(a).includes(q)) ||
      (qIssn !== '' && j.issn !== '' && issnKey(j.issn).includes(qIssn)),
  )
}

export interface PublisherGroup {
  publisher: string
  label: string
  journals: JournalSummary[]
}

/** 按出版社分组，组与组内都按名字排（localeCompare，不随库里 id 的字典序）。 */
export function groupByPublisher(list: JournalSummary[]): PublisherGroup[] {
  const by = new Map<string, PublisherGroup>()
  for (const j of list) {
    const g = by.get(j.publisher) ?? { publisher: j.publisher, label: j.publisher_label, journals: [] }
    g.journals.push(j)
    by.set(j.publisher, g)
  }
  const cmp = (a: string, b: string) => a.localeCompare(b, currentLocale())
  return [...by.values()]
    .sort((a, b) => cmp(a.label, b.label))
    .map((g) => ({ ...g, journals: [...g.journals].sort((a, b) => cmp(a.label, b.label)) }))
}

/* --------------------------------- 选期刊 --------------------------------- */

const inRange = (w: unknown): w is number =>
  typeof w === 'number' && Number.isFinite(w) && w >= PAGE_MM_MIN && w <= PAGE_MM_MAX

/**
 * 页宽跟到哪一栏：该期刊自己的栏位里**离当前页宽最近**的那一档（同距取窄的）。
 * 一档都没有（期刊没规定栏宽）= null，页宽不动。判据只有「栏位」这一种形状（`derivePageColumns`）。
 */
export function nearestColumnWidth(columns: PageColumnSpec[], currentW: number): number | null {
  let best: number | null = null
  for (const c of columns) {
    if (!inRange(c.width_mm)) continue
    if (
      best === null ||
      Math.abs(c.width_mm - currentW) < Math.abs(best - currentW) ||
      (Math.abs(c.width_mm - currentW) === Math.abs(best - currentW) && c.width_mm < best)
    ) {
      best = c.width_mm
    }
  }
  return best
}

export interface JournalPick {
  binding: SpecBinding
  /** 画布页宽该改成多少（mm）；null = 期刊没规定栏宽，页宽不动 */
  pageW: number | null
  label: string
}

/** 精简出处里不需要的 `overrides` 去掉（出版社原条目只在期刊改写时有，卡片不展示），体积留在几 KB */
function slimSources(src: Record<string, JournalFieldSource>): Record<string, JournalFieldSource> {
  return Object.fromEntries(Object.entries(src).map(([k, v]) => [k, { ...v, overrides: null }]))
}

/**
 * 选一本期刊 → 要写进文档的绑定（存**覆盖**，不只存 id：库更新不会悄悄改掉已定稿项目的结论）+ 页宽联动。
 * `follow` 是项目级表态，跟着项目走。
 */
export function pickJournal(
  journalId: string,
  catalog: JournalCatalog,
  ctx: { pageW: number; follow?: boolean; prev?: JournalPrev },
): JournalPick {
  const summary = listJournals(catalog).find((j) => j.journal_id === journalId)
  const sources = journalSources(journalId, catalog)
  const retrieved = Object.values(sources)
    .map((s) => s.retrieved)
    .sort()
    .at(-1) ?? ''
  const base = builtinEntryById(JOURNAL_BASE_PROFILE_ID)
  if (!summary || !base) throw new Error(`journal: ${journalId}`)
  const ref: JournalRef = { id: journalId, catalogRev: catalogRev(catalog), retrieved, label: summary.label }
  const binding = bindingFor(base, {
    journal: journalOverride(journalId, catalog) as Record<string, unknown>,
    journalRef: ref,
    journalSources: slimSources(sources),
    journalPrev: ctx.prev,
    follow: ctx.follow,
  })
  const pageW = nearestColumnWidth(derivePageColumns(journalProfile(journalId, catalog)), ctx.pageW)
  return { binding, pageW, label: summary.label }
}

/* -------------------------------- 出处卡文字 ------------------------------- */

/** 单位认路径：`widths_mm.*` 全是 mm，其余看末段（`*_mm` / `*_cm` / `*_pt` / `*_in` / 含 `dpi`）。 */
function unitOf(path: string): string {
  if (path.startsWith('widths_mm.')) return 'mm'
  const last = path.split('.').at(-1) ?? ''
  if (/_mm$/.test(last)) return 'mm'
  if (/_cm$/.test(last)) return 'cm'
  if (/_pt$/.test(last)) return 'pt'
  if (/_in$/.test(last)) return 'in'
  if (/dpi/.test(last)) return 'dpi'
  const size = /_(KB|MB|GB)$/.exec(last)
  if (size) return size[1]
  return ''
}

/** 规则路径 → 字段名（界面词表 `journal.field.*`）；词表里没有的用路径末段原样（开集兜底，不抛）。 */
export function fieldLabel(path: string): string {
  const key = `field.${path.replace(/\./g, '_')}`
  const text = jt(key)
  return text === `journal.${key}` || text === key ? (path.split('.').at(-1) ?? path) : text
}

const labelOf = (c: PageColumnSpec) => pickLabel(c.label)

const fmt = (n: number) => String(Math.round(n * 100) / 100)

const QUOTED_QUALIFIERS = ['typical', 'recommended', 'range']

/**
 * 一个值给人看的样子。`typical` / `recommended` / `range` 显示**原话里的数**（`mark`；没有 mark 就写「有要求」，整句留给出处卡）——
 * 不显示成一个像硬判据的数；`min` / `max` 前面带 ≥ / ≤；栏位 `page_columns` 列出全部「名字 + 宽度」。
 */
export function valueText(path: string, s: JournalFieldSource): string {
  if (s.unset) return jt('unset')
  // 字体嵌入的取值是一组固定的词（ADR 0218 第 4 期），认不出的写法只说「有要求」
  if (path === 'v2.font_embedding') {
    const words = Array.isArray(s.value) ? s.value.join(' ') : ''
    if (words === 'embedded') return jt('fontEmbed')
    return jt(words === 'embedded outlined' ? 'fontEmbedOrOutline' : 'hasRequirement')
  }
  // 只有原句、没有可标的数（色彩模式、字体名、1.5 栏这类）：值这一栏只说「有要求」，原话留给「出处」卡
  // 「建议」的单个数（如 v2 字号区间折出的「建议 9 pt」）：直接写数，语气由旁边的「建议」标签说（维护者 2026-12-16：
  // 有规定就别只写「有要求」）。「通常 / 约」（typical）与区间照旧只写「有要求」，原话在出处卡
  if (s.qualifier === 'recommended' && typeof s.value === 'number') {
    const unit = unitOf(path)
    return `${fmt(s.value)}${unit ? ` ${unit}` : ''}`
  }
  if (QUOTED_QUALIFIERS.includes(s.qualifier)) return s.mark || jt('hasRequirement')
  const v = s.value
  if ((PANEL_LABEL_CASE_KEYS as readonly string[]).includes(path) && (v === 'upper' || v === 'lower')) {
    return jt(v === 'upper' ? 'labelUpper' : 'labelLower')
  }
  if (path === 'page_columns' && Array.isArray(v)) {
    return (v as PageColumnSpec[]).map((c) => `${labelOf(c)} ${fmt(c.width_mm)} mm`).join(' / ')
  }
  const unit = unitOf(path)
  const bound = s.qualifier === 'min' ? '≥ ' : s.qualifier === 'max' ? '≤ ' : ''
  if (typeof v === 'number') return `${bound}${fmt(v)}${unit ? ` ${unit}` : ''}`
  if (typeof v === 'boolean') return jt(v ? 'yes' : 'no')
  if (Array.isArray(v)) {
    if (v.length === 0) return jt('noLimit')
    const list = v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : String(x))).join(' / ')
    return unit && v.every((x) => typeof x === 'number') ? `${list} ${unit}` : list
  }
  if (v && typeof v === 'object') return objectText(v as Record<string, unknown>, unit)
  return v == null ? '' : String(v)
}

/** 展示项里的对象值：文件格式 `{preferred, accepted}` 说成「推荐 … ；可接受 …」，其余「名 值」一项一项列（不给人看 JSON）。 */
function objectText(o: Record<string, unknown>, unit: string): string {
  const list = (x: unknown) => (Array.isArray(x) ? x.map(String).join(' / ') : String(x))
  if ('preferred' in o || 'accepted' in o) {
    const parts: string[] = []
    if (Array.isArray(o.preferred) && o.preferred.length) parts.push(jt('formatsPreferred', { list: list(o.preferred) }))
    if (Array.isArray(o.accepted) && o.accepted.length) parts.push(jt('formatsAccepted', { list: list(o.accepted) }))
    return parts.join('；')
  }
  // 一段范围（v2 区间）：写成「300–600 dpi」
  if (typeof o.lower === 'number' && typeof o.upper === 'number') return `${fmt(o.lower)}–${fmt(o.upper)}${unit ? ` ${unit}` : ''}`
  return Object.entries(o)
    .map(([k, x]) => `${k} ${list(x)}${unit && (typeof x === 'number' || (Array.isArray(x) && x.every((y) => typeof y === 'number'))) ? ` ${unit}` : ''}`)
    .join(' / ')
}

/**
 * 原文语气的小标签文字：只给 required →「必须」、recommended →「建议」，其余取值（preferred / permitted /
 * typical / example / unspecified）与缺省都不显示（null）。只是标签，不参与任何判定。
 */
export function strengthLabel(s: Pick<JournalFieldSource, 'strength'> | null | undefined): string | null {
  if (s?.strength === 'required') return jt('strengthRequired')
  if (s?.strength === 'recommended') return jt('strengthRecommended')
  return null
}

/** 出处卡的结论（底栏第一行）：「字段 值」，如「位图分辨率 ≥ 300 dpi」。栏位的值自带名字，不再加字段名。 */
export function cardConclusion(path: string, s: JournalFieldSource): string {
  const field = path === 'page_columns' ? '' : fieldLabel(path)
  return [field, valueText(path, s)].filter(Boolean).join(' ')
}

/** Elsevier 一类的建议性字号：说明仅供参考，不推断原文语气或把来源归因给所选期刊。 */
export function adviceSentence(_journal: string, entries: Record<string, JournalFieldSource>): string | null {
  const num = (s?: JournalFieldSource) => (typeof s?.value === 'number' ? fmt(s.value) : '')
  const body = entries.min_effective_font_size_pt
  const script = entries.min_script_font_size_pt
  const b = body?.affects === 'advice' ? num(body) : ''
  const sc = script?.affects === 'advice' ? num(script) : ''
  if (b && sc) return jt('card.adviceBoth')
  if (b) return jt('card.adviceBody')
  if (sc) return jt('card.adviceScript')
  return null
}

export interface QuoteSegment {
  text: string
  hit: boolean
}

/** 数字边界：`7` 不命中 `17` / `7.5` */
function numberRange(quote: string, n: unknown): [number, number] | null {
  if (typeof n !== 'number' || !Number.isFinite(n)) return null
  const re = new RegExp(`(?<![\\d.])${String(n).replace('.', '\\.')}(?![\\d]|\\.\\d)`)
  const m = re.exec(quote)
  return m ? [m.index, m.index + m[0].length] : null
}

/**
 * 摘录里要标 `<mark>` 的那一段：数据里给了 `mark`（必为 quote 的子串）就用它，不猜；
 * 没给才按 `value`（再 `value_alt`）在原文里找那个数；栏位一类对象值不猜。找不到 = 整段不标。
 */
export function highlightQuote(quote: string, s: Pick<JournalFieldSource, 'mark' | 'value' | 'value_alt'>): QuoteSegment[] {
  let range: [number, number] | null = null
  if (s.mark) {
    const i = quote.indexOf(s.mark)
    if (i >= 0) range = [i, i + s.mark.length]
  }
  range ??= numberRange(quote, s.value) ?? numberRange(quote, s.value_alt)
  if (!range) return [{ text: quote, hit: false }]
  return [
    { text: quote.slice(0, range[0]), hit: false },
    { text: quote.slice(range[0], range[1]), hit: true },
    { text: quote.slice(range[1]), hit: false },
  ].filter((x) => x.text !== '')
}

/** 来源域名（出处卡第二行）；URL 非法（库里不会有）退回原串。 */
export function sourceHost(url: string): string {
  try {
    return new URL(url).hostname
  } catch {
    return url
  }
}

/* ---------------------------- 检查项 ↔ 期刊规则 ---------------------------- */

/** 预检的检查 id → 它背后的期刊规则路径（`SEVERITY_BUMP` 反查；建议性字号提示单列）。 */
export function pathsForCheck(checkId: string): string[] {
  if (checkId === 'font-size-recommended') return ['min_effective_font_size_pt', 'min_script_font_size_pt']
  if (checkId === 'font-family-serif') return ['font_family.latin_accepted', 'info.font_names_raw']
  // 只是建议的走 `_advised` 键、不抬级，不在 `SEVERITY_BUMP` 里
  if (checkId === 'panel-label-style') return [...PANEL_LABEL_CASE_KEYS, ...PANEL_LABEL_BOLD_KEYS]
  return Object.entries(SEVERITY_BUMP)
    .filter(([, check]) => check === checkId)
    .map(([path]) => path)
}

/** DPI 问题只引用快照中标为参与预检且数值匹配的来源；这不证明其语义或适用条件正确。 */
export function dpiSourceMatches(source: JournalFieldSource | undefined, threshold: unknown): boolean {
  if (!source || source.unset || source.affects !== 'preflight' || typeof source.value !== 'number') return false
  if (typeof threshold !== 'number' && typeof threshold !== 'string') return false
  const actual = Number(threshold)
  return Number.isFinite(actual) && Number.isFinite(source.value) && source.value === actual
}

/** `raster-dpi` 的阈值可能来自的规则路径（`min_raster_dpi` 与按图类的三条）。同源：`preflight` 求值器写进 `detail.rule_path` 的值。 */
const DPI_RULE_PATHS = ['min_raster_dpi', 'min_raster_dpi_line_art', 'min_raster_dpi_photo', 'min_raster_dpi_combination']

/**
 * 这条 `raster-dpi` 问题的阈值是哪条规则路径定的：求值器只在用了按图类下限时写 `detail.rule_path`，
 * 缺席 / 不认识的都是 `min_raster_dpi`。出处只认这一条，不按数值去撞别的路径（两个图类下限相同也不会串）。
 */
export function dpiRulePath(detail: Record<string, unknown> | undefined): string {
  const p = detail?.rule_path
  return typeof p === 'string' && DPI_RULE_PATHS.includes(p) ? p : 'min_raster_dpi'
}

/** 这个 DPI 阈值有没有出处：只看定它的那条规则路径的来源（参与预检、未撤销、数值相同）。 */
export function dpiThresholdHasSource(
  sources: Record<string, JournalFieldSource> | undefined,
  threshold: unknown,
  rulePath = 'min_raster_dpi',
): boolean {
  return dpiSourceMatches(sources?.[rulePath], threshold)
}

/** 某检查在这本期刊上有出处的那几条（advice 只收 affects=advice 的）。 */
export function sourcesForCheck(
  checkId: string,
  sources: Record<string, JournalFieldSource> | undefined,
): [string, JournalFieldSource][] {
  if (!sources) return []
  const advice = checkId === 'font-size-recommended'
  return pathsForCheck(checkId)
    .filter((p) => p in sources && (advice ? sources[p].affects === 'advice' : true))
    .map((p) => [p, sources[p]])
}

/* --------------------------- 「期刊要求」清单的行 --------------------------- */

/** 期刊「要紧的几项」：没有出处就明说「当前快照未记录」，不补。 */
/** 按图类的分辨率下限路径（ADR 0227）；要紧几项里的通用「位图分辨率」行靠它判断要不要补「未记录」 */
const DPI_KIND_PATHS = ['min_raster_dpi_line_art', 'min_raster_dpi_photo', 'min_raster_dpi_combination']

export const KEY_PATH_GROUPS: string[][] = [
  ['page_columns', 'widths_mm.single', 'widths_mm.double'],
  ['min_effective_font_size_pt', 'min_script_font_size_pt'],
  ['min_raster_dpi', 'info.preferred_raster_dpi'],
  ['line_widths_pt'],
]

export interface RequirementRow {
  path: string
  label: string
  /** null = 期刊没规定（没有出处，不补） */
  source: JournalFieldSource | null
}

const rank = (path: string) => {
  const gi = KEY_PATH_GROUPS.findIndex((g) => g.includes(path))
  if (gi >= 0) return gi * 10 + KEY_PATH_GROUPS[gi].indexOf(path)
  return path.startsWith('info.') ? 1000 : 500
}

/**
 * 清单：要紧的几项先（缺的补一行「未规定」），再是期刊写了的其余项，展示项（info.*）垫底。
 * `severity.*` 是判据严重度的调节，不是期刊的要求，不进清单。
 */
export function requirementRows(sources: Record<string, JournalFieldSource>): RequirementRow[] {
  const rows: RequirementRow[] = Object.keys(sources)
    .filter((path) => !path.startsWith('severity.'))
    // 来源事实已给出会参与检查的最大高度：旧目录那条只供展示的同一项不再重复列
    .filter((path) => path !== 'info.max_height_mm' || !MAX_HEIGHT_KEYS.some((k) => k in sources))
    .map((path) => ({ path, label: fieldLabel(path), source: sources[path] }))
  for (const group of KEY_PATH_GROUPS) {
    if (group.some((p) => p in sources)) continue
    // 通用的「位图分辨率」没记录、但按图类的下限已经列出来了：不再补「未记录」一行（有通用值时照旧）
    if (group[0] === 'min_raster_dpi' && DPI_KIND_PATHS.some((p) => p in sources)) continue
    rows.push({ path: group[0], label: fieldLabel(group[0]), source: null })
  }
  return rows.sort((a, b) => rank(a.path) - rank(b.path) || (a.path < b.path ? -1 : 1))
}
