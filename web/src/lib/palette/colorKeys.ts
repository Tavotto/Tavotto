/**
 * 画布级色键表（ADR 0210 §四）：「哪几条系列是同一组 → 这一组占哪个槽」，换方案只换「槽 → 颜色」。
 *
 * - 键的证据：高 = 显式 label 的身份相同（ADR 0083 的 `identity`，同名跨子图同摘要），自动成组；
 *   中 = 归一化后同名（全半角、大小写、空格）但身份不同，只给「并入」的建议，用户确认后才合；
 *   低 = 没有显式 label（manifest 没有 `identity`），列为未处理，不按位置、不按相邻去猜。
 * - 文档里只存身份摘要，不存 label 原文；组名每次从 manifest 的 `label` 字段现读。
 * - 槽一旦分配就不动：新键取最小的空槽，删键 / 重排图例 / 换图顺序都不换色。
 *
 * 全是纯函数：输入当前表与各面板的 manifest，输出下一张表与给界面看的分组。
 *
 * 严格同源对：引擎侧 `engine/paletteplan.py`（宿主工具 `tavotto_palette` 用）。改判定要两侧一起改并重生成
 * `tests/golden/palette_plan_vectors.json`（`plan.ts` / `rank.ts` / `cvd.ts` 同）。
 */
import type { Manifest, ManifestElement } from '@/lib/api'
import { PALETTE_PROP, barColorGroups, editableLookup } from '@/lib/stylePresets'
import type { ColorKey, ColorKeyTable, ColorSlot, PanelObject } from '@/types/document'

export type { ColorKey, ColorKeyOwned, ColorKeyTable, ColorSlot } from '@/types/document'

/** 一条参与配色的系列（某个面板里的一个元素） */
export interface SeriesRef {
  panelId: string
  gid: string
  role: string
  /** 承接颜色的那条属性（`line.color` / `scatter.facecolor` / `bar_series.facecolor`） */
  prop: string
  /** 缺席 = 脚本没给它起显式名字（低证据） */
  identity?: string
  /** manifest 里 `label` 字段此刻的文字（只拿来显示和比对，不进文档） */
  name: string
  /**
   * 主体（小提琴的面 / 箱线的箱体，ADR 0210 修订 2026-12-10）才有：脚本原来的填充色（小写）。同一张图里原色相同的主体是一类、共用一个槽。
   * 缺席 = 不是主体（系列）。
   */
  bodyClass?: string
  /**
   * 跟着主体一起改的格子（伴随线组、原色相同的装饰线、图例色块）才有：它们的脚本原色（小写）。
   * 不占自己的槽，取同一张图里原色相同的那一类主体的槽。
   */
  followClass?: string
  /**
   * 脚本逐柱分了颜色的柱组里的一种颜色（ADR 0210 修订 2026-12-11）：`gid` 仍是整条系列，颜色写到这几根柱上。
   * 一种颜色一条 `SeriesRef`，都不带 `identity`（图例名说的是整条系列，不是某一种颜色）。
   */
  bars?: readonly string[]
}

/** 给界面看的一组 */
export interface ColorGroup {
  key: string
  slot: ColorSlot
  name: string
  series: SeriesRef[]
  /** 名字像对照组：建议用中性灰（只建议，不自动生效，ADR 0210 §四） */
  suggestNeutral: boolean
}

/** 中等证据：归一化后同名的两组，建议把 `from` 并入 `into` */
export interface MergeSuggestion {
  into: string
  from: string
  name: string
}

export interface Reconciled {
  table: ColorKeyTable
  groups: ColorGroup[]
  merges: MergeSuggestion[]
  /** 没有显式 label 的系列：不参与统一 */
  unlabeled: SeriesRef[]
}

function labelOf(el: ManifestElement): string {
  const v = el.editable.find((f) => f.prop === 'label')?.value
  return typeof v === 'string' ? v : ''
}

/** 主体（`palette_body`）承接颜色的属性 */
const BODY_PROP = 'facecolor'

/**
 * 这个元素在配色里承接颜色的那一格：系列（装饰线除外）看 `PALETTE_PROP`；小提琴 / 箱线的主体
 * （引擎写了 `palette_body: true` 的 `fill` / `patch`）看 `facecolor`；其余没有。
 */
function paletteTarget(el: ManifestElement): { prop: string; body: boolean } | null {
  if ((el.role === 'fill' || el.role === 'patch') && el.palette_body === true) {
    return el.editable.some((f) => f.prop === BODY_PROP) ? { prop: BODY_PROP, body: true } : null
  }
  const prop = PALETTE_PROP[el.role]
  // 装饰线（小提琴 / 箱线的内部零件）不是系列；字段缺席 = 系列（旧后端行为不变）
  if (!prop || el.palette_series === false || !el.editable.some((f) => f.prop === prop)) return null
  return { prop, body: false }
}

/** 一个颜色字段的脚本原色（有 override 时取 `value_original`），小写；不是字符串的不当作颜色 */
function originalColor(el: ManifestElement, prop: string): string | null {
  const f = el.editable.find((x) => x.prop === prop)
  const v = f?.value_original ?? f?.value
  return typeof v === 'string' ? v.toLowerCase() : null
}

const axesOf = (gid: string): string => gid.split('.')[0]

type PanelRef = Omit<SeriesRef, 'panelId'>

/**
 * 一张面板里参与配色的格子，以及这张图有没有因为「图例对不上」而放弃给主体上色（`blocked`）。
 *
 * 主体按脚本原色分类；跟着主体一起改的还有三种（`followClass` = 它们的原色，必须与**同一个 axes** 里某一类主体的原色相同）：
 * 小提琴的伴随线组（`palette_body_part`）、装饰线（`palette_series === false`，原色相同才跟）、图例色块（`handle_color`）。
 * 原色不同的（seaborn 的深灰内箱）保持不动。
 *
 * 安全做法（科研图里图例与图里颜色对不上就是错图）：一个 axes 里有两类以上的主体、也有图例项，却没有任何一个图例色块
 * 与哪一类主体同色（关联不上）时，这个 axes 的主体不改色，面板记 `blocked`。
 */
function panelRefs(manifest: Manifest): { refs: PanelRef[]; blocked: boolean } {
  const byGid = new Map(manifest.elements.map((e) => [e.gid, e]))
  // 图例项的编辑来源是另一条独立系列（线、散点、柱……）时，它跟着那条系列，不当作主体的跟随者
  // 没有来源信息时只能靠颜色兜底，兜底也要排除已被具名系列占用的颜色（同一个 axes 里同色的具名线）
  const namedColors = new Map<string, Set<string>>()
  for (const el of manifest.elements) {
    const t = paletteTarget(el)
    const c = t && !t.body && el.identity ? originalColor(el, t.prop) : null
    if (c !== null) namedColors.set(axesOf(el.gid), (namedColors.get(axesOf(el.gid)) ?? new Set<string>()).add(c))
  }
  const followsBody = (e: ManifestElement): boolean => {
    const src = e.legend_entry?.source_gid
    const srcEl = src ? byGid.get(src) : undefined
    if (srcEl) return paletteTarget(srcEl)?.body === true
    const c = originalColor(e, 'handle_color')
    return c === null || !namedColors.get(axesOf(e.gid))?.has(c)
  }
  const bodiesByAxes = new Map<string, Set<string>>()
  const legendByAxes = new Map<string, ManifestElement[]>()
  for (const el of manifest.elements) {
    if (paletteTarget(el)?.body) {
      const set = bodiesByAxes.get(axesOf(el.gid)) ?? new Set<string>()
      set.add(originalColor(el, BODY_PROP) ?? JSON.stringify(null))
      bodiesByAxes.set(axesOf(el.gid), set)
    } else if (el.role === 'legend_text' && el.legend_entry && followsBody(el)) {
      const list = legendByAxes.get(axesOf(el.gid)) ?? []
      list.push(el)
      legendByAxes.set(axesOf(el.gid), list)
    }
  }
  const blockedAxes = new Set<string>()
  for (const [ax, classes] of bodiesByAxes) {
    const entries = legendByAxes.get(ax) ?? []
    const matched = entries.some((e) => {
      const c = originalColor(e, 'handle_color')
      return c !== null && classes.has(c)
    })
    if (classes.size >= 2 && entries.length > 0 && !matched) blockedAxes.add(ax)
  }
  const classesOf = (ax: string): Set<string> | undefined => (blockedAxes.has(ax) ? undefined : bodiesByAxes.get(ax))

  const has = editableLookup(manifest)
  const refs: PanelRef[] = []
  for (const el of manifest.elements) {
    const target = paletteTarget(el)
    if (!target || (target.body && blockedAxes.has(axesOf(el.gid)))) continue
    const bars = target.body ? null : barColorGroups(el, has)
    if (bars) {
      // 脚本逐柱分了颜色的柱组：一种颜色一条系列，颜色写到那几根柱上（ADR 0210 修订 2026-12-11）
      for (const gids of bars) refs.push({ gid: el.gid, role: el.role, prop: target.prop, name: labelOf(el), bars: gids })
      continue
    }
    refs.push({
      gid: el.gid,
      role: el.role,
      prop: target.prop,
      ...(target.body ? { bodyClass: originalColor(el, BODY_PROP) ?? JSON.stringify(null) } : {}),
      // 主体不进跨图的组、不存名字（ADR 0210 修订 2026-12-10）：即使脚本给它设了 label 也不带身份，仍按原色分类取槽
      ...(el.identity && !target.body ? { identity: el.identity } : {}),
      name: labelOf(el),
    })
  }
  for (const el of manifest.elements) {
    let prop: string | null = null
    if (el.role === 'linecoll' && el.palette_body_part === true) prop = 'color'
    else if (el.role === 'line' && el.palette_series === false) prop = 'color'
    else if (el.role === 'legend_text' && el.legend_entry && followsBody(el)) prop = 'handle_color'
    if (!prop || !el.editable.some((f) => f.prop === prop)) continue
    const color = originalColor(el, prop)
    if (color === null || !classesOf(axesOf(el.gid))?.has(color)) continue
    refs.push({ gid: el.gid, role: el.role, prop, followClass: color, name: '' })
  }
  return { refs, blocked: blockedAxes.size > 0 }
}

/** 按面板顺序、面板内按 manifest 顺序，列出所有参与配色的系列 */
export function collectSeries(
  panels: readonly PanelObject[],
  manifestOf: (panel: PanelObject) => Manifest | null | undefined,
): SeriesRef[] {
  const out: SeriesRef[] = []
  for (const panel of panels) {
    const manifest = manifestOf(panel)
    if (!manifest) continue
    for (const r of panelRefs(manifest).refs) out.push({ panelId: panel.id, ...r })
  }
  return out
}

/**
 * 「认不出数据系列」的面板：剔掉装饰线之后一条系列 / 主体也不剩，而这张图有数据型的面没人认领
 * （`palette_unclaimed > 0`：半小提琴、面积图、`fill_between` 的带），或主体因为图例对不上而放弃上色（`blocked`）——
 * 这些面板整张不上色（`collectSeries` 本来就没有给它们任何一格），界面据此说明。
 */
export function unidentifiedPanelIds(
  panels: readonly PanelObject[],
  manifestOf: (panel: PanelObject) => Manifest | null | undefined,
): string[] {
  const out: string[] = []
  for (const panel of panels) {
    const manifest = manifestOf(panel)
    if (!manifest) continue
    const { refs, blocked } = panelRefs(manifest)
    const unclaimed = !!manifest.palette_unclaimed && manifest.palette_unclaimed > 0
    if ((unclaimed || blocked) && !refs.some((r) => r.followClass === undefined)) out.push(panel.id)
  }
  return out
}

/** 归一化组名：全半角（NFKC）、大小写、连续空白 */
export function normalizeName(name: string): string {
  return name.normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').trim()
}

const NEUTRAL_NAME =
  /^(control|ctrl|ctl|vehicle|veh|wt|wild[ -]?type|sham|mock|untreated|placebo|dmso|pbs|saline|blank|对照|空白|空白对照|阴性对照|溶剂对照|野生型|假手术)( ?(group|组))?$/

/** 名字像对照组吗（只用来**建议**中性灰） */
export function looksNeutral(name: string): boolean {
  return NEUTRAL_NAME.test(normalizeName(name))
}

function usedSlots(keys: readonly ColorKey[], except?: string): Set<number> {
  const s = new Set<number>()
  for (const k of keys) if (k.key !== except && typeof k.slot === 'number') s.add(k.slot)
  return s
}

function freeSlot(keys: readonly ColorKey[], except?: string): number {
  const used = usedSlots(keys, except)
  let i = 0
  while (used.has(i)) i += 1
  return i
}

function nextKeyId(keys: readonly ColorKey[]): string {
  let n = 0
  for (const k of keys) {
    const m = /^k(\d+)$/.exec(k.key)
    if (m) n = Math.max(n, Number(m[1]))
  }
  return `k${n + 1}`
}

export function emptyTable(scheme: string): ColorKeyTable {
  return { version: 1, scheme, keys: [], owned: [] }
}

/**
 * 拿此刻的系列对一遍表：新出现的身份各成一个新键（取最小空槽），已有的键原样不动。
 * 不在任何面板里出现的键也留着（槽不让出去：脚本暂时删掉一组、回头又加回来，颜色还是原来那个）。
 */
export function reconcile(table: ColorKeyTable, series: readonly SeriesRef[]): Reconciled {
  const keys = table.keys.map((k) => ({ ...k, identities: [...k.identities] }))
  const keyOf = new Map<string, ColorKey>()
  for (const k of keys) for (const id of k.identities) keyOf.set(id, k)
  const unlabeled: SeriesRef[] = []
  const members = new Map<string, SeriesRef[]>()
  for (const s of series) {
    if (!s.identity) {
      unlabeled.push(s)
      continue
    }
    let k = keyOf.get(s.identity)
    if (!k) {
      k = { key: nextKeyId(keys), slot: freeSlot(keys), identities: [s.identity] }
      keys.push(k)
      keyOf.set(s.identity, k)
    }
    const list = members.get(k.key) ?? []
    list.push(s)
    members.set(k.key, list)
  }
  const groups: ColorGroup[] = []
  for (const k of keys) {
    const list = members.get(k.key)
    if (!list) continue
    const name = list.find((s) => s.name.trim())?.name ?? ''
    groups.push({
      key: k.key,
      slot: k.slot,
      name,
      series: list,
      suggestNeutral: k.slot !== 'neutral' && looksNeutral(name),
    })
  }
  const merges: MergeSuggestion[] = []
  const firstByName = new Map<string, ColorGroup>()
  for (const g of groups) {
    const n = normalizeName(g.name)
    if (!n) continue
    const first = firstByName.get(n)
    if (first) merges.push({ into: first.key, from: g.key, name: first.name })
    else firstByName.set(n, g)
  }
  return { table: { ...table, keys }, groups, merges, unlabeled }
}

/** 没有图例名的系列和它在本张图里分到的槽 */
export interface UnlabeledSlot {
  series: SeriesRef
  slot: number
}

/**
 * 没有显式 label 的系列（ADR 0210 §四 2026-12-07 修订）：不进跨图的组，各图各自按 manifest 里的先后顺序取槽，
 * 从第 0 个颜色起；这张图里有名字的组已经占了的槽跳过，免得同一张图里两条线同色。槽不进色键表（不存档），
 * 每次从此刻的 manifest 现算——图里的系列增减，颜色顺势重排，但手改过的那一格照旧不动（`planPalette` 的 owned 判断）。
 */
export function assignUnlabeledSlots(groups: readonly ColorGroup[], unlabeled: readonly SeriesRef[]): UnlabeledSlot[] {
  const used = new Map<string, Set<number>>()
  for (const g of groups) {
    if (typeof g.slot !== 'number') continue
    for (const s of g.series) {
      const set = used.get(s.panelId) ?? new Set<number>()
      set.add(g.slot)
      used.set(s.panelId, set)
    }
  }
  const next = new Map<string, number>()
  // 主体：同一张图里原色相同的是一类，共用一个槽（ADR 0210 修订 2026-12-10）
  const bodySlot = new Map<string, number>()
  const classKey = (panelId: string, cls: string) => `${panelId}\u0000${cls}`
  const own: UnlabeledSlot[] = []
  for (const series of unlabeled) {
    if (series.followClass !== undefined) continue
    const bodyKey = series.bodyClass !== undefined ? classKey(series.panelId, series.bodyClass) : null
    const known = bodyKey !== null ? bodySlot.get(bodyKey) : undefined
    if (known !== undefined) {
      own.push({ series, slot: known })
      continue
    }
    const taken = used.get(series.panelId)
    let n = next.get(series.panelId) ?? 0
    while (taken?.has(n)) n += 1
    next.set(series.panelId, n + 1)
    if (bodyKey !== null) bodySlot.set(bodyKey, n)
    own.push({ series, slot: n })
  }
  // 跟随的格子取它那一类主体的槽（找不到那一类就不写：`collectSeries` 已保证同一个 axes 里有）
  const followers: UnlabeledSlot[] = []
  for (const series of unlabeled) {
    if (series.followClass === undefined) continue
    const slot = bodySlot.get(classKey(series.panelId, series.followClass))
    if (slot !== undefined) followers.push({ series, slot })
  }
  return [...own, ...followers]
}

/** 色觉判定与方案排序要看的槽：各组的槽，加上没有图例名的系列用到而组里没有的数字槽 */
export function canvasSlots(groups: readonly ColorGroup[], unlabeled: readonly SeriesRef[]): ColorSlot[] {
  const slots: ColorSlot[] = groups.map((g) => g.slot)
  for (const u of assignUnlabeledSlots(groups, unlabeled)) if (!slots.includes(u.slot)) slots.push(u.slot)
  return slots
}

/** 并入：`from` 的身份归到 `into`，`from` 这个键（和它的槽）不再存在 */
export function mergeKeys(table: ColorKeyTable, into: string, from: string): ColorKeyTable {
  const src = table.keys.find((k) => k.key === from)
  if (!src || into === from || !table.keys.some((k) => k.key === into)) return table
  return {
    ...table,
    keys: table.keys
      .filter((k) => k.key !== from)
      .map((k) =>
        k.key === into ? { ...k, identities: [...new Set([...k.identities, ...src.identities])] } : k,
      ),
  }
}

/** 设成 / 取消中性灰；取消时取最小空槽（原来那个槽可能已经给了别的组） */
export function setNeutral(table: ColorKeyTable, key: string, on: boolean): ColorKeyTable {
  return {
    ...table,
    keys: table.keys.map((k) => {
      if (k.key !== key) return k
      if (on) return { ...k, slot: 'neutral' }
      return k.slot === 'neutral' ? { ...k, slot: freeSlot(table.keys, key) } : k
    }),
  }
}

/** 换方案。`custom` = 自建配色的快照；目录方案不带，换走时旧快照一起去掉 */
export function setScheme(table: ColorKeyTable, scheme: string, custom?: ColorKeyTable['custom']): ColorKeyTable {
  if (table.scheme === scheme) return table
  const { custom: _old, ...rest } = table
  return { ...rest, scheme, ...(custom ? { custom } : {}) }
}

const HEX6 = /^#[0-9a-f]{6}$/i

function readCustom(raw: unknown): ColorKeyTable['custom'] {
  const c = raw as { name?: unknown; colors?: unknown } | null | undefined
  if (!c || typeof c !== 'object' || typeof c.name !== 'string' || !Array.isArray(c.colors)) return undefined
  return c.colors.length && c.colors.every((x): x is string => typeof x === 'string' && HEX6.test(x))
    ? { name: c.name, colors: [...c.colors] }
    : undefined
}

/**
 * 从文档里读色键表：形状不对的整份当作没有（旧构建 / 手改过的文件），不认的条目逐条丢掉。
 * 只在读的一侧把关；写的一侧永远是本模块产出的表。
 */
export function readColorKeys(raw: unknown): ColorKeyTable | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  if (r.version !== 1 || typeof r.scheme !== 'string' || !Array.isArray(r.keys)) return null
  const seenKey = new Set<string>()
  const seenId = new Set<string>()
  const seenSlot = new Set<number>()
  const keys: ColorKey[] = []
  for (const k of r.keys as unknown[]) {
    if (!k || typeof k !== 'object') continue
    const { key, slot, identities } = k as Record<string, unknown>
    if (typeof key !== 'string' || seenKey.has(key) || !Array.isArray(identities)) continue
    const okSlot = slot === 'neutral' || (typeof slot === 'number' && Number.isInteger(slot) && slot >= 0 && !seenSlot.has(slot))
    if (!okSlot) continue
    const ids = identities.filter((x): x is string => typeof x === 'string' && !seenId.has(x))
    if (!ids.length) continue
    ids.forEach((x) => seenId.add(x))
    if (typeof slot === 'number') seenSlot.add(slot)
    seenKey.add(key)
    keys.push({ key, slot: slot as ColorSlot, identities: ids })
  }
  const owned = (Array.isArray(r.owned) ? r.owned : []).filter(
    (o): o is ColorKeyTable['owned'][number] =>
      !!o &&
      typeof o === 'object' &&
      ['panel', 'gid', 'prop', 'value'].every((f) => typeof (o as Record<string, unknown>)[f] === 'string'),
  )
  const custom = readCustom(r.custom)
  return { version: 1, scheme: r.scheme, ...(custom ? { custom } : {}), keys, owned }
}
