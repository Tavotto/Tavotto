/**
 * 「按期刊调整样式」（用户 2026-11-11 拍板：入口在左栏样式面板，四项都调）：把画布上的字号 / 字体 / 线宽
 * 按项目所选期刊的要求算成一组**样式改动**（`StyleEdit`）。
 *
 * - 规范只检查、永远不改图（ADR 0029）：这里只算，不写；写是样式面板上用户点了那颗按钮，走样式绑定那条
 *   唯一的写路径（`styleBinding`），一次提交、可撤销。
 * - 字号与线宽**只改不合要求的**（维护者 2026-12-22，Desk 卡 c-485b067c20）：逐个元素判页面上的值，不合的改到最近的界限
 *   （低于下限改到下限、高于上限改到上限），合要求的一个不动。画布标注同理（只抬下限）。线宽只抬不压；0 宽 = 有意不画，不动。
 * - 样式只在它**自己写着的值**出界时改那一个值（夹到界限）：不改的话「对齐」与新加的图会把不合的值带回来。样式没写的项不往里加。
 * - 字体：当前拉丁字体不在期刊列的字体里时，换成列表里第一个本机画得出的；一个都画不出就不换（不换成画不出的字）。
 *
 * 只读文档绑定里存的精简出处（ADR 0155 §4）；期刊写的「推荐 / 通常 / 区间」也算（这是用户主动要的调整，
 * 不是判据）。期刊明说「本刊不适用」（`unset`）的项不算。
 */
import type { JournalFieldSource } from './journals'
import { figurePrimaryValue } from './figureFontChoice'
import { sameReading, type pagePtLens, type StyleProfileData } from './stylePresets'

export interface JournalStyleTargets {
  journal: string
  /** 字号下限（pt）；期刊没写 = null */
  minPt: number | null
  /** 字号上限（pt） */
  maxPt: number | null
  /** 期刊接受的拉丁字体；没写 = null */
  latin: string[] | null
  /** 线宽下限（pt） */
  minLinePt: number | null
}

const num = (s: JournalFieldSource | undefined): number | null =>
  s && !s.unset && typeof s.value === 'number' && Number.isFinite(s.value) && s.value > 0 ? s.value : null

export function journalStyleTargets(
  binding: { journalRef?: { label: string }; journalSources?: Record<string, JournalFieldSource> } | null | undefined,
): JournalStyleTargets | null {
  if (!binding?.journalRef || !binding.journalSources) return null
  const src = binding.journalSources
  const latinSrc = src['font_family.latin_accepted']
  const latin =
    latinSrc && !latinSrc.unset && Array.isArray(latinSrc.value) && latinSrc.value.length
      ? latinSrc.value.filter((x): x is string => typeof x === 'string' && !!x.trim())
      : null
  const t: JournalStyleTargets = {
    journal: binding.journalRef.label,
    minPt: num(src.min_effective_font_size_pt),
    maxPt: num(src.max_font_size_pt),
    latin: latin?.length ? latin : null,
    minLinePt: num(src['info.min_line_width_pt']),
  }
  // 上下限写反了（数据错）：不调字号，宁可不动也不把字夹成一个莫名其妙的值
  if (t.minPt !== null && t.maxPt !== null && t.minPt > t.maxPt) {
    t.minPt = null
    t.maxPt = null
  }
  return t.minPt === null && t.maxPt === null && t.latin === null && t.minLinePt === null ? null : t
}

/** 字号类：角色 → 属性 */
export const FONT_SIZE_SLOTS: readonly [string, string][] = [
  ['text', 'fontsize'],
  ['title', 'fontsize'],
  ['axis_label', 'fontsize'],
  ['ticks', 'fontsize'],
  ['legend', 'fontsize'],
  ['colorbar', 'tick_fontsize'],
]
/** 线宽类（柱形描边不在里面：0 = 不描边是常见写法，抬上去等于给每根柱子加边） */
export const LINE_WIDTH_SLOTS: readonly [string, string][] = [
  ['line', 'linewidth'],
  ['errorbar', 'linewidth'],
  ['axes', 'spine_linewidth'],
  ['ticks', 'width'],
]
/** 带字体的角色 */
export const FONT_FAMILY_ROLES: readonly string[] = ['text', 'title', 'axis_label', 'ticks', 'legend_text']

/** 一处改动的摘要（界面数几处、悬停列「从多少到多少」）；同一角色同一界限归成一条 */
export type JournalStyleEdit =
  | { kind: 'element'; role: string; prop: string; value: unknown; from: unknown }
  | { kind: 'annotation'; prop: 'sizePt'; value: number; from: number }

/** 样式本身要改的一个值（画布跟随着样式时改那套样式；没跟随时只有字体，用来新建一套） */
export type JournalStyleWrite =
  | { kind: 'element'; role: string; prop: string; value: unknown }
  | { kind: 'annotation'; prop: 'sizePt'; value: number }

/** 图上一个样式角色的一项 */
export interface JournalElement {
  panel: string
  gid: string
  role: string
  prop: string
  /** manifest 此刻的值（脚本坐标系；字体是原值） */
  value: unknown
  /** 这张子图的页面 pt 透镜（`stylePresets.pagePtLens`） */
  lens: Pick<ReturnType<typeof pagePtLens>, 'toPage' | 'toScript'>
  /** 画布跟随样式时用户手改过的：不动 */
  protected: boolean
}

export interface JournalStyleInput {
  /** 画布此刻跟随的样式内容（没跟随 = null） */
  style: StyleProfileData | null
  elements: JournalElement[]
  /** 画布标注（不含子图序号） */
  texts: { id: string; sizePt: number }[]
  /** 本机画得出的字体（`figureFamilyOptions` 的 options 减 unavailable） */
  renderable: readonly string[]
}

export interface JournalStyleResult {
  edits: JournalStyleEdit[]
  styleWrites: JournalStyleWrite[]
  /** 逐个元素要写的字号 / 线宽（脚本坐标系） */
  patches: { panel: string; gid: string; prop: string; value: number }[]
  /** 要改字号的画布标注 */
  texts: { id: string; sizePt: number }[]
  /** 不合要求、但用户手改过所以保留的 */
  kept: { panel: string; gid: string; prop: string }[]
}

const round2 = (v: number) => Math.round(v * 100) / 100

const finite = (x: unknown): number | null => (typeof x === 'number' && Number.isFinite(x) ? x : null)

/** 出界的值该改到哪个界限；在界内 = null */
function boundOf(v: number, lo: number | null, hi: number | null): number | null {
  if (lo !== null && v < lo - 1e-6) return round2(lo)
  if (hi !== null && v > hi + 1e-6) return round2(hi)
  return null
}

const familyName = (v: unknown): string | null => {
  const p = figurePrimaryValue(v, null)
  const first = Array.isArray(p) ? p[0] : p
  return typeof first === 'string' && first.trim() ? first.trim() : null
}

export function journalStyleEdits(input: JournalStyleInput, t: JournalStyleTargets | null): JournalStyleResult {
  const out: JournalStyleResult = { edits: [], styleWrites: [], patches: [], texts: [], kept: [] }
  if (!t) return out
  const el = input.style?.element ?? {}

  const sizes = (role: string, prop: string, lo: number | null, hi: number | null, positiveOnly: boolean) => {
    const entries = new Map<number, JournalStyleEdit>()
    const note = (to: number, from: number) => {
      if (!entries.has(to)) entries.set(to, { kind: 'element', role, prop, value: to, from: round2(from) })
    }
    for (const e of input.elements) {
      if (e.role !== role || e.prop !== prop) continue
      const value = finite(e.value)
      if (value === null || (positiveOnly && value <= 0)) continue
      const page = e.lens.toPage(prop, value) as number
      const to = boundOf(page, lo, hi)
      if (to === null) continue
      const script = e.lens.toScript(prop, to) as number
      // 两位小数的换算回来已经是此刻的值：再写一次什么都不变
      if (sameReading(value, script)) continue
      if (e.protected) {
        out.kept.push({ panel: e.panel, gid: e.gid, prop })
        continue
      }
      out.patches.push({ panel: e.panel, gid: e.gid, prop, value: script })
      note(to, page)
    }
    const own = finite(el[role]?.[prop])
    if (own !== null && !(positiveOnly && own <= 0)) {
      const to = boundOf(own, lo, hi)
      if (to !== null) {
        out.styleWrites.push({ kind: 'element', role, prop, value: to })
        note(to, own)
      }
    }
    out.edits.push(...entries.values())
  }

  if (t.minPt !== null || t.maxPt !== null) {
    for (const [role, prop] of FONT_SIZE_SLOTS) sizes(role, prop, t.minPt, t.maxPt, false)
    // 画布标注只抬下限：上限是给图内文字的，子图序号 / 大标题按期刊惯例常比它大
    if (t.minPt !== null) {
      let from: number | null = null
      for (const text of input.texts) {
        if (boundOf(text.sizePt, t.minPt, null) === null) continue
        out.texts.push({ id: text.id, sizePt: round2(t.minPt) })
        from ??= text.sizePt
      }
      const own = finite(input.style?.annotation?.sizePt)
      if (own !== null && boundOf(own, t.minPt, null) !== null) {
        out.styleWrites.push({ kind: 'annotation', prop: 'sizePt', value: round2(t.minPt) })
        from ??= own
      }
      if (from !== null) out.edits.push({ kind: 'annotation', prop: 'sizePt', value: round2(t.minPt), from: round2(from) })
    }
  }

  if (t.minLinePt !== null) {
    for (const [role, prop] of LINE_WIDTH_SLOTS) sizes(role, prop, t.minLinePt, null, true)
  }

  if (t.latin) {
    const accepted = new Set(t.latin.map((x) => x.toLowerCase()))
    const renderable = new Map(input.renderable.map((x) => [x.toLowerCase(), x]))
    const pick = t.latin.map((x) => renderable.get(x.toLowerCase())).find((x): x is string => !!x)
    if (pick) {
      for (const role of FONT_FAMILY_ROLES) {
        const own = el[role]?.fontfamily
        const names =
          own !== undefined
            ? [familyName(own)]
            : input.elements.filter((e) => e.role === role && e.prop === 'fontfamily').map((e) => familyName(e.value))
        const known = names.filter((n): n is string => !!n)
        if (!known.length || known.every((n) => accepted.has(n.toLowerCase()))) continue
        out.styleWrites.push({ kind: 'element', role, prop: 'fontfamily', value: pick })
        out.edits.push({ kind: 'element', role, prop: 'fontfamily', value: pick, from: known.find((n) => !accepted.has(n.toLowerCase())) })
      }
    }
  }
  return out
}
