/**
 * 全局样式变量（ADR 0223 §五）的前端一侧：缺省表、生效值、改变量时重写引用它的对象。
 *
 * 严格同源：`src/tavotto/engine/styletokens.py`（缺省表是同一份 `profiles/style_tokens.json`；`effective` / `lighten` /
 * `applyTokenChange` 与 Python 逐条对拍，样本 `tests/golden/style_token_vectors.json`）。**写入时解析 + 记引用**：对象上存的是
 * 字面值，`styleRefs` 只记「这个字段从哪个变量来、写入时是什么值」；改变量只重写「当前字面值 == 记录的值」的字段，
 * 不相等 = 被手改过，保留并断开引用。
 */
import table from '@styleTokens'
import type { CanvasObject, StyleRefs, StyleTokens } from '@/types/document'

type TokenValue = number | string
type TokenTable = { color: Record<string, TokenValue>; gray: Record<string, TokenValue> }
const TABLE = table as unknown as TokenTable

export type TokenKind = 'color' | 'stroke' | 'size' | 'length' | 'alpha' | 'family'

/** 变量的值类别（与 `styletokens.kind_of` 同一套）；不是已知路径回 null */
export function kindOf(path: string): TokenKind | null {
  if (!(path in TABLE.color)) return null
  if (path.endsWith('.stroke') || path.startsWith('stroke.')) return 'stroke'
  if (path === 'text.size_pt') return 'size'
  if (path.startsWith('radius.')) return 'length'
  if (path === 'fill.alpha') return 'alpha'
  if (path === 'text.family') return 'family'
  return 'color'
}

const RANGE: Partial<Record<TokenKind, [number, number]>> = { stroke: [0.05, 20], size: [1, 200], length: [0, 50], alpha: [0, 1] }

/** 值合不合这个变量的类别（颜色 `#RRGGBB`、数值在范围内、字体族三选一） */
export function checkValue(path: string, v: unknown): boolean {
  const kind = kindOf(path)
  if (!kind) return false
  if (kind === 'color') return typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v)
  if (kind === 'family') return v === 'sans' || v === 'serif' || v === 'mono'
  const [lo, hi] = RANGE[kind]!
  return typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi
}

/** 读画布上的 `styleTokens`：形状不对 / 值不合的条目一律当没有（文档是用户的，绝不因为一个坏值出错） */
/** `explicitColor`：框级覆盖里的 `preset: 'color'` 是显式选了缺省配色（压过画布上的灰阶），要保留；画布级的 `color` 就是缺省，当没有 */
export function cleanOverrides(raw: unknown, explicitColor = false): StyleTokens {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  const r = raw as { preset?: unknown; values?: unknown }
  const out: StyleTokens = {}
  if (r.preset === 'gray' || (explicitColor && r.preset === 'color')) out.preset = r.preset
  if (r.values && typeof r.values === 'object' && !Array.isArray(r.values)) {
    const good: Record<string, TokenValue> = {}
    for (const [k, v] of Object.entries(r.values)) if (checkValue(k, v)) good[k] = v as TokenValue
    if (Object.keys(good).length) out.values = good
  }
  return out
}

/** 缺省表（含预设）叠上画布上改过的值；后面再给的层（示意图框级覆盖）依次叠上去、后面的赢 */
export function effective(...layers: unknown[]): Record<string, TokenValue> {
  const cleaned = layers.map((l, i) => cleanOverrides(l, i > 0)) // 第一层是画布级，其后的层是框级
  let preset: 'color' | 'gray' = 'color'
  for (const l of cleaned) preset = l.preset ?? preset
  const eff: Record<string, TokenValue> = { ...TABLE.color, ...(preset === 'gray' ? TABLE.gray : {}) }
  for (const l of cleaned) Object.assign(eff, l.values ?? {})
  return eff
}

/** 缺省表里的值（预设之后、没有任何改动） */
export const defaultOf = (path: string, preset: 'color' | 'gray' = 'color'): TokenValue | undefined => effective(preset === 'gray' ? { preset } : null)[path]

/** 往白里混 40 %（疏水核心底带色）；不是 `#rrggbb` 用 fallback。与 `styletokens.lighten` 同一个算法 */
export function lighten(hex: unknown, fallback = '#f8eddf'): string {
  if (typeof hex !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(hex)) return fallback
  const rgb = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
  return '#' + rgb.map((c) => Math.round(c + (255 - c) * 0.4).toString(16).padStart(2, '0')).join('')
}

function derived(rec: { derive?: unknown }, v: unknown): unknown {
  return rec.derive === 'lighten' ? lighten(v) : v
}

export interface TokenChangeReport {
  /** 被重写的字段数 */
  rewritten: number
  /** 被手改过而保留（并断开引用）的字段 */
  kept: { id: string; field: string }[]
}

type Writable = Record<string, unknown> & { id?: string; styleRefs?: StyleRefs & Record<string, { derive?: unknown }> }

/**
 * 变量变了：重写引用它的对象（**原地改 `objects`**，调用方在一次 commit 里调）。只动「引用的变量值真的变了」的字段：
 * 当前字面值 == 记录的 `v` → 写新值并更新记录；不相等 = 被手改过 → 保留字面值、断开这个字段的引用。
 */
export function applyTokenChange(objects: CanvasObject[], oldEff: Record<string, TokenValue>, newEff: Record<string, TokenValue>): TokenChangeReport {
  const report: TokenChangeReport = { rewritten: 0, kept: [] }
  for (const o of objects as unknown as Writable[]) {
    const refs = o.styleRefs
    if (!refs || typeof refs !== 'object') continue
    for (const [field, rec] of Object.entries(refs)) {
      if (!rec || typeof rec !== 'object' || !(rec.ref in newEff)) continue
      const next = derived(rec, newEff[rec.ref])
      if (next === derived(rec, oldEff[rec.ref])) continue // 这个变量没变（派生色按派生后的值比）
      if (o[field] !== rec.v) {
        delete refs[field] // 被手改过：不冲掉，断开
        report.kept.push({ id: String(o.id), field })
        continue
      }
      o[field] = next
      rec.v = next
      report.rewritten++
    }
    if (!Object.keys(refs).length) delete o.styleRefs
  }
  return report
}

/** 有多少个对象的字段在用这个变量（面板上的「N 个对象在用」） */
export function usageCount(objects: readonly CanvasObject[], path: string): number {
  let n = 0
  for (const o of objects as unknown as Writable[]) {
    const refs = o.styleRefs
    if (refs && Object.values(refs).some((r) => r && r.ref === path)) n++
  }
  return n
}

/* ------------------------------ 示意图框级覆盖 ------------------------------ */

const gidPath = (o: Record<string, unknown>): string[] => {
  const p = o.groupPath
  if (Array.isArray(p) && p.length) return p.filter((g): g is string => typeof g === 'string')
  return typeof o.groupId === 'string' ? [o.groupId] : []
}

/** 对象所在的示意图框（带 `styleTokens` 的外框线所在的组）；不在任何带覆盖的框里 = null。外框线自己也算在框里 */
export function frameOutlineOf(o: CanvasObject, outlines: readonly CanvasObject[]): CanvasObject | null {
  const path = gidPath(o as unknown as Record<string, unknown>)
  for (const f of outlines) {
    const own = frameGid(f)
    if (own && path.includes(own)) return f
  }
  return null
}

/** 框自己的组：外框线所在的**最内层**组（框被编组进更大的组后路径是 [外层…, 框]，不能取最外层） */
const frameGid = (f: CanvasObject): string | undefined => gidPath(f as unknown as Record<string, unknown>).at(-1)

/** 画布上带框级覆盖的外框线（`styleTokens` 存在它上面） */
export function frameOutlines(objects: readonly CanvasObject[]): CanvasObject[] {
  return objects.filter((o) => o.type === 'shape' && !!(o as unknown as { styleTokens?: unknown }).styleTokens && gidPath(o as unknown as Record<string, unknown>).length > 0)
}

/**
 * 画布级变量改动：按分区（画布 / 各个带覆盖的框）分别用各自的「画布级 + 框级」生效表重写，框里盖掉的变量不跟画布级走。
 * 与 `vectoredit._op_set_tokens` 同一个划分。原地改 `objects`。
 */
export function applyCanvasTokenChange(objects: CanvasObject[], oldOver: unknown, newOver: unknown): TokenChangeReport {
  const outlines = frameOutlines(objects)
  const groups = new Map<string | null, CanvasObject[]>()
  for (const o of objects) {
    const f = frameOutlineOf(o, outlines)
    const key = f ? f.id : null
    const list = groups.get(key) ?? []
    list.push(o)
    groups.set(key, list)
  }
  const total: TokenChangeReport = { rewritten: 0, kept: [] }
  for (const [key, objs] of groups) {
    const frame = key ? (outlines.find((f) => f.id === key) as unknown as { styleTokens?: unknown }) : undefined
    const r = applyTokenChange(objs, effective(oldOver, frame?.styleTokens), effective(newOver, frame?.styleTokens))
    total.rewritten += r.rewritten
    total.kept.push(...r.kept)
  }
  return total
}

/* ------------------------------ 改动的写法 ------------------------------ */

/** 一次改动：`tokens` 逐条设值、`preset` 切预设、`reset` 回缺省（与 `set_tokens` 补丁同一套） */
export interface TokenChange {
  tokens?: Record<string, TokenValue>
  /** 画布级：`color` = 去掉预设；框级：`color` / `gray` 显式选择，`inherit` = 回到跟画布走 */
  preset?: 'color' | 'gray' | 'inherit'
  reset?: string[]
}

/** 在已有覆盖上落一次改动；空覆盖返回 null（= 去掉这个字段，旧文档逐字不变）。不合规矩的值静默跳过（面板只会给合规的） */
export function nextOverrides(base: unknown, change: TokenChange, frame = false): StyleTokens | null {
  const over = cleanOverrides(base, frame)
  const values = { ...(over.values ?? {}) }
  if (change.preset === 'gray') over.preset = 'gray'
  else if (change.preset === 'color') {
    if (frame) over.preset = 'color'
    else delete over.preset
  } else if (change.preset === 'inherit' && frame) delete over.preset
  for (const [k, v] of Object.entries(change.tokens ?? {})) if (checkValue(k, v)) values[k] = v
  for (const k of change.reset ?? []) delete values[k]
  if (Object.keys(values).length) over.values = values
  else delete over.values
  return over.preset || over.values ? over : null
}

/** 示意图框外框线所在的组里的全部对象（含外框线自己） */
export function frameMembers(objects: readonly CanvasObject[], outline: CanvasObject): CanvasObject[] {
  const head = frameGid(outline)
  return head ? objects.filter((o) => gidPath(o as unknown as Record<string, unknown>).includes(head)) : [outline]
}

/** 改一个示意图框的框级覆盖：写在外框线上，并重写框里引用到的对象（原地改 `objects`）；`newOver` 为 null = 去掉框级覆盖 */
export function applyFrameTokenChange(objects: CanvasObject[], outlineId: string, canvasOver: unknown, newOver: StyleTokens | null): TokenChangeReport {
  const outline = objects.find((o) => o.id === outlineId) as unknown as Record<string, unknown> | undefined
  if (!outline) return { rewritten: 0, kept: [] }
  const oldOver = outline.styleTokens
  if (newOver) outline.styleTokens = newOver
  else delete outline.styleTokens
  return applyTokenChange(frameMembers(objects, outline as unknown as CanvasObject), effective(canvasOver, oldOver), effective(canvasOver, newOver))
}
