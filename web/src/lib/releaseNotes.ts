/**
 * 结构化更新日志（ADR 0232 §四）：把壳取回的 notes.json（一版或几版）变成弹窗与设置页要画的那一份。
 *
 * 只有中英两种语言的日志：界面语言以 `zh` 开头用 `zh-CN`，其余一律用 `en`。某一条缺所选语言时，
 * 这一条用另一种语言显示，不整份退回。组名、小节名也取自 notes.json 的 `labels`（与日志同一种语言），
 * 新增分组不必为此发版；按钮、标题等界面文字仍走界面语言。
 *
 * 跨版本（从 1.0.4 升到 1.0.6）：几版合并成一份——升级前须知与安全修复全部列出，其余按组合并；
 * 多于一版时每条标上它属于哪一版。
 *
 * 判据全在这里、纯函数；取不到 / 形状不对一律回 null，调用方静默退回显示 `latest.json` 的双语摘要。
 */
import { changelogIndexUrl } from './brand'

export type NotesLang = 'en' | 'zh-CN'
export type NotesLevel = 'breaking' | 'feature' | 'improvement' | 'fix'

const LEVELS: readonly NotesLevel[] = ['breaking', 'feature', 'improvement', 'fix']
const KNOWN_LEVELS = new Set<string>([...LEVELS, 'security'])

type Bilingual = Partial<Record<NotesLang, string>>

interface RawItem {
  id: string
  level: string
  area?: string
  title: Bilingual
  body: Bilingual
}

/** notes.json（schema 1）里前端用得到的部分 */
export interface NotesDoc {
  version: string
  intro: Bilingual
  highlights: string[]
  items: RawItem[]
  labels: {
    levels: Record<string, Bilingual>
    areas: Record<string, Bilingual>
  }
  links: Bilingual
}

export interface NotesItem {
  id: string
  /** 多于一版时标上版本号；只有一版时 null */
  version: string | null
  title: string
  body: string
  security: boolean
}

export interface NotesGroup {
  level: NotesLevel
  label: string
  items: NotesItem[]
}

export interface ReleaseNotesView {
  lang: NotesLang
  intro: string | null
  highlights: string[]
  groups: NotesGroup[]
  /** 安全修复前面那个标记的字样（与日志同一种语言） */
  securityLabel: string
  /** 完整日志（目标版本、所选语言） */
  fullUrl: string | null
  /** 合并了几版 */
  versions: string[]
  /** 还有更早的版本没合并进来：界面给完整日志链接 */
  truncated: boolean
}

export function notesLangFor(uiLang: string | null | undefined): NotesLang {
  return (uiLang ?? '').toLowerCase().startsWith('zh') ? 'zh-CN' : 'en'
}

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)

function bilingual(v: unknown): Bilingual {
  const out: Bilingual = {}
  if (!isObj(v)) return out
  for (const lang of ['en', 'zh-CN'] as const) {
    const s = v[lang]
    if (typeof s === 'string' && s.trim()) out[lang] = s.trim()
  }
  return out
}

/** 壳交来的一份 notes.json → NotesDoc；schema 不认识 / 形状不对 → null。 */
export function parseNotesDoc(raw: unknown): NotesDoc | null {
  if (!isObj(raw) || raw.schema !== 1 || typeof raw.version !== 'string' || !Array.isArray(raw.items)) return null
  const items: RawItem[] = []
  for (const it of raw.items) {
    if (!isObj(it) || typeof it.id !== 'string' || typeof it.level !== 'string') continue
    if (!KNOWN_LEVELS.has(it.level)) continue
    const title = bilingual(it.title)
    if (!title.en && !title['zh-CN']) continue
    items.push({
      id: it.id,
      level: it.level,
      area: typeof it.area === 'string' ? it.area : undefined,
      title,
      body: bilingual(it.body),
    })
  }
  const labels = isObj(raw.labels) ? raw.labels : {}
  const table = (v: unknown) =>
    Object.fromEntries(Object.entries(isObj(v) ? v : {}).map(([k, b]) => [k, bilingual(b)])) as Record<
      string,
      Bilingual
    >
  return {
    version: raw.version,
    intro: bilingual(raw.intro),
    highlights: Array.isArray(raw.highlights) ? raw.highlights.filter((h): h is string => typeof h === 'string') : [],
    items,
    labels: { levels: table(labels.levels), areas: table(labels.areas) },
    links: bilingual(raw.links),
  }
}

/** 所选语言优先，缺了用另一种 */
function pick(b: Bilingual, lang: NotesLang): string {
  const other: NotesLang = lang === 'en' ? 'zh-CN' : 'en'
  return b[lang] ?? b[other] ?? ''
}

/**
 * 一版或几版（新的在前）→ 要画的那一份。没有一条能显示的条目 → null（退回摘要）。
 * 组名缺翻译时用英文键名兜底，不让一个标签缺失拖垮整份日志。
 */
export function buildReleaseNotesView(
  rawDocs: unknown[],
  uiLang: string | null | undefined,
  truncated = false,
): ReleaseNotesView | null {
  const docs = rawDocs.map(parseNotesDoc).filter((d): d is NotesDoc => d !== null)
  if (docs.length === 0) return null
  const lang = notesLangFor(uiLang)
  const target = docs[0]
  const multi = docs.length > 1
  const label = (level: string) => pick(target.labels.levels[level] ?? {}, lang) || level

  const groups: NotesGroup[] = LEVELS.map((level) => ({
    level,
    label: label(level),
    items: [] as NotesItem[],
  }))
  const byLevel = new Map(groups.map((g) => [g.level, g]))
  // 安全修复置于修复组最前：先收安全，再收其余
  for (const pass of ['security', 'rest'] as const) {
    for (const doc of docs) {
      for (const it of doc.items) {
        const security = it.level === 'security'
        if ((pass === 'security') !== security) continue
        const group = byLevel.get(security ? 'fix' : (it.level as NotesLevel))
        if (!group) continue
        group.items.push({
          id: `${doc.version}:${it.id}`,
          version: multi ? doc.version : null,
          title: pick(it.title, lang),
          body: pick(it.body, lang),
          security,
        })
      }
    }
  }
  const nonEmpty = groups.filter((g) => g.items.length > 0)
  if (nonEmpty.length === 0) return null

  const titleOf = new Map(target.items.map((it) => [it.id, pick(it.title, lang)]))
  return {
    lang,
    intro: pick(target.intro, lang) || null,
    highlights: target.highlights.map((h) => titleOf.get(h)).filter((t): t is string => !!t),
    groups: nonEmpty,
    securityLabel: label('security'),
    // 不全（中间某版取不到，或跨了五版以上）时，目标版的日志看不到漏掉的那几版：改链官网目录
    fullUrl: truncated ? changelogIndexUrl(lang === 'zh-CN' ? 'zh-CN' : 'en-US') : pick(target.links, lang) || null,
    versions: docs.map((d) => d.version),
    truncated,
  }
}

/** 结构化日志的完整日志链接（所选语言）；没有结构化日志时 null，调用方用自己原来的链接 */
export function releaseNotesUrl(
  docs: unknown[] | null,
  uiLang: string | null | undefined,
  truncated = false,
): string | null {
  return docs ? (buildReleaseNotesView(docs, uiLang, truncated)?.fullUrl ?? null) : null
}
