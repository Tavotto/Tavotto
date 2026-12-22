/**
 * 样式刷（ADR 0250）的纯函数层：从一张图吸取样式；把「样式刷 + 目标图」编成内核认的整数表、再译回要写的 override。
 * **哪一处写成什么由内核决定**（`styleops/src/plan.rs`），这里不写第二份规则，也不写文档。
 */
import type { EditableField, Manifest, ManifestElement } from '@/lib/api'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { barColorGroups, editableLookup, pagePtLens, PALETTE_PROP, STYLE_ROLE_PROPS } from '@/lib/stylePresets'
import { paletteById, PALETTES } from '@/lib/palette/catalog'
import type { ColorKeyTable } from '@/lib/palette/colorKeys'
import type { StyleopsKernel } from '@/lib/styleops/kernel'
import type { PanelObject } from '@/types/document'

export interface BrushItem {
  id: string
  role: string
  prop: string
  /** 页面上的值（pt 类已乘缩放比）；配色属性：数组 = 一串颜色按次序对应，字符串 = 统一成这一种 */
  value: unknown
  /** 从卡片里移除的项留着值、不套用，加回来还是原来的 */
  on: boolean
  /** 只对某一个元素：先按名称，再按同类里的次序；缺席 = 同类全部 */
  only?: { name: string; index: number }
  /** 颜色来自哪个内置色系（目录里的 id）：目标图颜色更多时从这里接着取 */
  scheme?: string
}

export interface BrushPlan {
  patches: { gid: string; prop: string; value: unknown }[]
  /** 目标图上没有对应地方的项 */
  missed: BrushItem[]
  /** 没有同名元素、按次序对应的项数 */
  byOrder: number
  /** 目标图比配色多出来、没有分到新颜色的种数 */
  extra: number
  /** 套上去会让两种颜色变成一种、因此整项没套用的项 */
  clash: BrushItem[]
}

/** 可带走 = 外观。文字内容、位置、坐标范围、隐藏不在内 */
const STYLE_PROP =
  /^(fontsize|title_fontsize|tick_fontsize|color|facecolor|edgecolor|fontfamily|weight|style|linewidth|linestyle|alpha|marker|markersize|markerfacecolor|markeredgecolor|markeredgewidth|size|capsize|cap_thickness|direction|length|width|minor_length|minor_width|frameon|framealpha|frame_linewidth|outline_width|hatch|labelpad|grid_(color|linestyle|linewidth|alpha|x|y)|spine_\w+)$/
const VALUE_TYPES = new Set(['number', 'color', 'bool', 'enum'])
export const isStyleField = (f: EditableField): boolean => STYLE_PROP.test(f.prop) && VALUE_TYPES.has(f.type)

/** 两个数相差不到这么多算同一个值（引擎回报的小数位有限） */
const SAME = 0.006
const NONE = 0xffffffff

/**
 * 样式刷读写页面值的透镜：pt 走 `pagePtLens`；散点面积 `size`（pt²）不在那张表里，这里按缩放比的
 * **平方**换算，否则缩过的图上吸取的点套到别的图上面积会差缩放比平方倍。
 */
function brushLens(panel: PanelObject) {
  const lens = pagePtLens(panel)
  const area = lens.scale ** 2
  const times = (v: unknown, k: number) => (typeof v === 'number' && area !== 1 ? Number((v * k).toFixed(2)) : v)
  return {
    toPage: (prop: string, v: unknown) => (prop === 'size' ? times(v, area) : lens.toPage(prop, v)),
    toScript: (prop: string, v: unknown) => (prop === 'size' ? times(v, 1 / area) : lens.toScript(prop, v)),
    field: (f: EditableField): EditableField =>
      f.prop !== 'size'
        ? lens.field(f)
        : {
            ...f,
            value: times(f.value, area) as EditableField['value'],
            ...(f.min != null ? { min: f.min * area } : {}),
            ...(f.max != null ? { max: f.max * area } : {}),
          },
  }
}

const isPaletteProp = (role: string, prop: string) => PALETTE_PROP[role] === prop
export const isPalette = (i: Pick<BrushItem, 'role' | 'prop' | 'value'>): i is BrushItem & { value: string[] } =>
  Array.isArray(i.value) && isPaletteProp(i.role, i.prop)

const fieldOf = (el: ManifestElement, prop: string) => el.editable.find((f) => f.prop === prop)
const having = (m: Manifest, role: string, prop: string) =>
  m.elements.filter((e) => e.role === role && e.editable.some((f) => f.prop === prop && isStyleField(f)))
const text = (v: unknown) => JSON.stringify(v)?.toLowerCase() ?? ''
const eq = (a: unknown, b: unknown) =>
  typeof a === 'number' && typeof b === 'number' ? Math.abs(a - b) < SAME : text(a) === text(b)

/** 图里「各用一种颜色」的一格 */
interface Slot {
  /** `els` 里的第几个元素 */
  elem: number
  gids: string[]
  value: string
}

/** `<系列>.bar_<k>` → 所属系列；不是单根柱 = null */
const seriesOf = (gid: string): string | null => /^(.+)\.bar_\d+$/.exec(gid)?.[1] ?? null

/**
 * 柱组里各用一种颜色的柱子：脚本逐柱分色的（`palette_groups`），或用户逐根改过颜色的。
 * 同一组里又被改成不同颜色的再分开——一种颜色都不能丢。整组一色 = null。
 */
function barSlots(panel: PanelObject, byGid: ReadonlyMap<string, ManifestElement>, m: Manifest, e: ManifestElement): string[][] | null {
  if (e.role !== 'bar_series') return null
  const bars = m.elements.filter((x) => x.role === 'bar' && seriesOf(x.gid) === e.gid && fieldOf(x, 'facecolor'))
  const recolored = bars.some((x) => effectiveOverride(panel.overrides, x.gid, 'facecolor'))
  if (!recolored && effectiveOverride(panel.overrides, e.gid, 'facecolor')) return null
  const groups = barColorGroups(e, editableLookup(m)) ?? (recolored ? [bars.map((x) => x.gid)] : null)
  return (
    groups?.flatMap((gids) => {
      const by = new Map<string, string[]>()
      for (const gid of gids) {
        const key = text(fieldOf(byGid.get(gid)!, 'facecolor')?.value)
        by.set(key, [...(by.get(key) ?? []), gid])
      }
      return [...by.values()]
    }) ?? null
  )
}

/**
 * 一条曲线一格；多色柱组一种颜色一格。不同的格套用后仍是不同的颜色（内核保证），所以重复套用不会错位。
 * 装饰线（`palette_series === false`）与没有实色的不算。
 */
function colorSlots(panel: PanelObject, m: Manifest, els: ManifestElement[], prop: string): Slot[] {
  const byGid = new Map(m.elements.map((e) => [e.gid, e]))
  return els.flatMap((e, elem) => {
    if (e.palette_series === false) return []
    return (barSlots(panel, byGid, m, e) ?? [[e.gid]]).flatMap((gids) => {
      const host = byGid.get(gids[0])
      const value = host && fieldOf(host, prop)?.value
      return typeof value === 'string' && value !== 'none' ? [{ elem, gids, value }] : []
    })
  })
}

/**
 * 这一类元素的颜色来自哪个内置色系。配色写过这张图的，以记下的色系为准，有一种对得上即可；
 * 否则（如脚本里直接用了某个色系）要有至少两种、且过半对得上，对上最多的那个，一样多时取目录里靠前的。
 */
function schemeOf(colors: readonly string[], recorded: string | undefined): string | undefined {
  const used = [...new Set(colors.map(text))]
  const hits = (list: readonly string[]) => { const own = new Set(list.map(text)); return used.filter((c) => own.has(c)).length }
  const known = paletteById(recorded)
  if (known && hits(known.colors)) return known.id
  const best = PALETTES.map((p) => ({ id: p.id, n: hits(p.colors) })).reduce((a, b) => (b.n > a.n ? b : a), { id: '', n: 0 })
  return best.n >= 2 && best.n * 2 > used.length ? best.id : undefined
}

let seq = 0
export const newBrushItemId = (): string => `${Date.now().toString(36)}${(seq++).toString(36)}`

/** 从一张图吸取：有修改取修改；一处都没有就取整张图的当前外观。`table` = 这份文档的配色记录 */
export function extractBrush(panel: PanelObject, m: Manifest, table?: ColorKeyTable): { items: BrushItem[]; from: 'edits' | 'look' } {
  const lens = brushLens(panel)
  const items: BrushItem[] = []
  const seen = new Set<string>()
  const recorded = table?.owned.some((o) => o.panel === panel.id) ? table.scheme : undefined
  const collect = (role: string, prop: string, touched: (gid: string) => boolean) => {
    const key = `${role}\0${prop}`
    if (seen.has(key)) return
    seen.add(key)
    const els = having(m, role, prop)
    if (!els.length) return
    const vals = els.map((e) => fieldOf(e, prop)!.value)
    let scheme: string | undefined
    const push = (value: unknown, only?: BrushItem['only']) => {
      if (value === null || value === undefined || (typeof value === 'object' && !Array.isArray(value))) return
      items.push({ id: newBrushItemId(), role, prop, value: lens.toPage(prop, value), on: true, ...(only ? { only } : {}), ...(scheme ? { scheme } : {}) })
    }
    if (isPaletteProp(role, prop)) {
      const slots = colorSlots(panel, m, els, prop)
      if (!slots.length) return
      // 只改了其中几条颜色的，只带走那几条，不替其余的补
      if (slots.length > els.length || els.every((e) => touched(e.gid))) scheme = schemeOf(slots.map((x) => x.value), recorded)
      // 只有一格、几格同色、或柱组内逐柱分色：记成一串；各系列不同色按名称逐个记。
      // 来源图恰好同色不等于要统一：「统一颜色」只能由用户在卡片里明确选
      const one = slots.every((x) => eq(x.value, slots[0].value))
      if (one) return push([slots[0].value])
      if (slots.length > els.length) return push(slots.map((x) => x.value))
    } else if (vals.every((v) => eq(v, vals[0]))) return push(vals[0])
    els.forEach((e, index) => {
      if (touched(e.gid)) push(vals[index], { name: e.label, index })
    })
  }
  const byGid = new Map(m.elements.map((e) => [e.gid, e]))
  for (const o of panel.overrides) {
    const el = byGid.get(o.gid)
    const f = el && fieldOf(el, o.prop)
    if (!el || !f || !isStyleField(f)) continue
    // 单根柱改了颜色 = 这个系列的配色变了：记在系列上，不拆成一根柱一张卡
    const series = el.role === 'bar' && o.prop === 'facecolor' ? byGid.get(seriesOf(el.gid) ?? '') : undefined
    if (series && fieldOf(series, 'facecolor')) {
      collect(series.role, 'facecolor', (gid) => gid === series.gid)
      continue
    }
    collect(el.role, o.prop, (gid) => !!effectiveOverride(panel.overrides, gid, o.prop))
  }
  if (items.length) return { items, from: 'edits' }
  for (const [role, props] of Object.entries(STYLE_ROLE_PROPS)) for (const p of props) collect(role, p, () => true)
  for (const [role, p] of Object.entries(PALETTE_PROP)) collect(role, p, () => true)
  return { items, from: 'look' }
}

/** 目标图这个字段收不收这个值 */
const accepts = (f: EditableField, v: unknown): boolean => {
  if (f.type === 'number')
    return typeof v === 'number' && Number.isFinite(v) && (f.min === undefined || v >= f.min) && (f.max === undefined || v <= f.max)
  if (f.type === 'bool') return typeof v === 'boolean'
  if (f.type === 'enum' && f.strict_options) return typeof v === 'string' && !!f.options?.includes(v)
  if (f.type === 'color') return typeof v === 'string'
  return true
}

/** 值 ↔ 整数号：同值同号。刷子的值先登记，图上相差不到 `SAME` 的数归到它名下 */
class Values {
  readonly list: unknown[] = []
  private numbers: number[] = []
  private index = new Map<string, number>()
  id(v: unknown): number {
    if (typeof v === 'number') {
      const hit = this.numbers.find((k) => Math.abs((this.list[k] as number) - v) < SAME)
      if (hit !== undefined) return hit
      this.numbers.push(this.list.length)
    } else {
      const hit = this.index.get(text(v))
      if (hit !== undefined) return hit
      this.index.set(text(v), this.list.length)
    }
    return this.list.push(v) - 1
  }
}

/**
 * 目标图的颜色比样式刷多时，从来源的内置色系里接着取还没用过的（`avoid` = 与图上别处撞了的，也不取）。
 * 一串配色直接接长；逐条指定的，补一项「其余的」，已有着落的格只占位。用户在卡片里移除的那一条不去碰。
 * 谁对应哪一格仍由内核答：拿标记当颜色问一遍，不在这里重写对应规则。色系也不够 = 剩下的保持原样。
 */
function fillFromScheme(kernel: StyleopsKernel, all: readonly BrushItem[], items: BrushItem[], panel: PanelObject, m: Manifest, avoid: ReadonlySet<string>): BrushItem[] {
  const colored = items.filter((i) => isPaletteProp(i.role, i.prop))
  const used = new Set([...colored.flatMap((i) => [i.value].flat().map(text)), ...avoid])
  let out = items
  for (const src of colored) {
    const { role, prop, scheme } = src
    if (!scheme || colored.find((i) => i.role === role && i.scheme) !== src) continue
    const mine = colored.filter((i) => i.role === role)
    // 统一颜色：用户要的就是一种
    if (mine.some((i) => !i.only && !isPalette(i))) continue
    const slots = colorSlots(panel, m, having(m, role, prop), prop)
    const spare = (paletteById(scheme)?.colors ?? []).filter((c) => !used.has(text(c)))
    const list = mine.find((i) => !i.only && isPalette(i))
    if (list) {
      // 配色只有一种、目标图也只有一种时整体换，不拆成几种。配色有几种时本来就按格分开写，
      // 这时也得补齐：否则第一次套完图上才有几种颜色，再套一次又补出新的
      if ((list.value as string[]).length === 1 && new Set(slots.map((s) => text(s.value))).size < 2) continue
      out = out.map((i) => (i === list ? { ...i, value: [...(list.value as string[]), ...spare] } : i))
      continue
    }
    const ask = all.filter((i) => i.role === role && i.prop === prop && i.only).map((i, k) => ({ ...i, on: true, value: `?${k}`, back: i }))
    const said = new Map(planOnce(kernel, ask, panel, m)?.patches.map((p) => [p.gid, ask.find((i) => i.value === p.value)!.back]))
    const owner = new Map(slots.flatMap((s) => { const hit = s.gids.map((g) => said.get(g)).find(Boolean); return hit ? [[s.elem, hit] as const] : [] }))
    const next = [...spare]
    const value: string[] = []
    let open = 0
    for (const s of slots) {
      const by = owner.get(s.elem)
      const c = by ? (items.includes(by) ? String(by.value) : s.value) : next.shift()
      if (!c) break
      if (!by) open++
      value.push(c)
    }
    if (open) out = [...out, { id: `${FILL}${role}`, role, prop, value, on: true }]
  }
  return out
}
const FILL = 'fill:'

/** 图上每个系列此刻的颜色（曲线、散点、柱……），键是「元素 + 属性」 */
function seriesColors(panel: PanelObject, m: Manifest): Map<string, { role: string; now: string }> {
  const byGid = new Map(m.elements.map((e) => [e.gid, e]))
  const out = new Map<string, { role: string; now: string }>()
  for (const [role, prop] of Object.entries(PALETTE_PROP))
    for (const slot of colorSlots(panel, m, having(m, role, prop), prop))
      for (const gid of slot.gids) out.set(`${gid}|${prop}`, { role, now: text(fieldOf(byGid.get(gid)!, prop)?.value) })
  return out
}

/**
 * 算出要写哪些 override；不写文档。`null` = 内核没给结果，调用方一处都不写。
 *
 * 内核保证一项配色之内不合并颜色；这里再看整张图：几项叠加、配色自带重复、或跨类（拟合线与没动的散点）
 * 都不许让原本不同的两种颜色变成一种。撞上的颜色从那一项里去掉再算一遍，去空了就整项不写、报出来。
 * 每轮至少少一种颜色，必然结束。两类元素都由样式刷写、或用户明确选了「统一颜色」的，照做。
 */
export function planBrush(kernel: StyleopsKernel, all: readonly BrushItem[], panel: PanelObject, m: Manifest): BrushPlan | null {
  let items = all.filter((i) => i.on)
  const clash: BrushItem[] = []
  const series = [...seriesColors(panel, m)]
  const colored = (i: BrushItem) => isPaletteProp(i.role, i.prop)
  const uniform = new Set(items.filter((i) => colored(i) && !isPalette(i) && !i.only).map((i) => i.role))
  const avoid = new Set<string>()
  for (;;) {
    const plan = planOnce(kernel, fillFromScheme(kernel, all, items, panel, m, avoid), panel, m)
    if (!plan) return null
    const next = new Map(plan.patches.map((p) => [`${p.gid}|${p.prop}`, text(p.value)]))
    const cells = series.map(([key, c]) => ({ ...c, wrote: next.has(key), then: next.get(key) ?? c.now }))
    const merged = (a: (typeof cells)[number]) =>
      cells.find((b) => a.then === b.then && a.now !== b.now && (a.role === b.role || !b.wrote))
    const hit = cells.find((a) => a.wrote && !uniform.has(a.role) && merged(a))
    if (!hit) return { ...plan, clash: [...clash, ...plan.clash] }

    const mine = items.filter((i) => i.role === hit.role && colored(i))
    // 撞上的是补进来的颜色：换色系里的下一种
    if (!avoid.has(hit.then) && !mine.some((i) => [i.value].flat().some((v) => text(v) === hit.then)) && mine.some((i) => i.scheme)) {
      avoid.add(hit.then)
      continue
    }
    const holds = mine.filter((i) => [i.value].flat().some((v) => text(v) === hit.then))
    const lists = holds.filter(isPalette)
    const repeats = lists.find((i) => new Set(i.value.map(text)).size < i.value.length)
    const swap = (from: BrushItem, value: string[]) => {
      if (!value.length) clash.push(all.find((x) => x.id === from.id) ?? from)
      items = items.flatMap((i) => (i !== from ? [i] : value.length ? [{ ...i, value }] : []))
    }
    if (repeats) swap(repeats, repeats.value.filter((v, k, l) => l.findIndex((x) => text(x) === text(v)) === k))
    else if (lists.length) swap(lists[0], lists[0].value.filter((v) => text(v) !== hit.then))
    else swap((holds.length ? holds : mine).at(-1)!, [])
  }
}

function planOnce(kernel: StyleopsKernel, items: readonly BrushItem[], panel: PanelObject, m: Manifest): BrushPlan | null {
  if (!items.length) return { patches: [], missed: [], byOrder: 0, extra: 0, clash: [] }
  const lens = brushLens(panel)
  const values = new Values()
  const names = new Values()
  const keys: { role: string; prop: string }[] = []
  const colors: number[] = []
  const head: number[] = []
  const wants = items.map((it) => {
    let key = keys.findIndex((k) => k.role === it.role && k.prop === it.prop)
    if (key < 0) key = keys.push({ role: it.role, prop: it.prop }) - 1
    // 「只对某一个」的颜色也走一一对应：那个元素里有几种颜色时只换第一种，不把它们刷成一种
    const palette = isPalette(it) || (!!it.only && isPaletteProp(it.role, it.prop))
    const list = (isPalette(it) ? it.value : [it.value]).map((v) => lens.toScript(it.prop, v))
    head.push(key, it.only ? names.id(it.only.name) : NONE, it.only?.index ?? 0, colors.length, list.length, +palette | (+!!it.only << 1))
    colors.push(...list.map((v) => values.id(v)))
    return { key, list }
  })
  const cells: number[] = []
  const at: { gid: string; prop: string; field: EditableField }[] = []
  const deny: number[] = []
  const byGid = new Map(m.elements.map((e) => [e.gid, e]))
  keys.forEach(({ role, prop }, key) => {
    const els = having(m, role, prop)
    const put = (gid: string, elem: number, slot: number) => {
      const el = byGid.get(gid)
      const field = el && fieldOf(el, prop)
      if (!field) return
      const cell = at.push({ gid, prop, field }) - 1
      cells.push(key, elem, names.id(els[elem].label), slot, values.id(field.value))
      wants.forEach((w, i) => {
        if (w.key === key && !w.list.every((v) => accepts(field, v))) deny.push(i, cell)
      })
    }
    if (isPaletteProp(role, prop))
      colorSlots(panel, m, els, prop).forEach((s, slot) => s.gids.forEach((gid) => put(gid, s.elem, slot)))
    else els.forEach((e, elem) => put(e.gid, elem, NONE))
  })
  const out = kernel([items.length, colors.length, at.length, deny.length / 2, ...head, ...colors, ...cells, ...deny])
  if (!out || out.length !== at.length + items.length * 2) return null
  const report = items.map((it, i) => ({ it, status: out[at.length + i * 2], extra: out[at.length + i * 2 + 1] }))
  // 补色的那一项不是用户的设置，没用上不必说
  const own = report.filter((r) => !r.it.id.startsWith(FILL))
  return {
    patches: at.flatMap(({ gid, prop }, i) => (out[i] === NONE ? [] : [{ gid, prop, value: values.list[out[i]] }])),
    missed: own.filter((r) => r.status === 0).map((r) => r.it),
    byOrder: own.filter((r) => r.status === 2).length,
    extra: report.reduce((n, r) => n + r.extra, 0),
    clash: own.filter((r) => r.status === 3).map((r) => r.it),
  }
}

/** 手动添加时可选的设置：画布上各图真正支持的那些，值取第一张图此刻的（pt 已换算到页面） */
export function brushCatalogue(figures: readonly { panel: PanelObject; manifest: Manifest }[]): Map<string, EditableField[]> {
  const out = new Map<string, Map<string, EditableField>>()
  for (const { panel, manifest } of figures) {
    const lens = brushLens(panel)
    for (const e of manifest.elements)
      for (const f of e.editable) {
        if (!isStyleField(f) || f.value === null || f.value === undefined) continue
        const fields = out.get(e.role) ?? new Map<string, EditableField>()
        if (!fields.has(f.prop)) fields.set(f.prop, lens.field(f))
        out.set(e.role, fields)
      }
  }
  return new Map([...out].map(([role, fields]) => [role, [...fields.values()]]))
}

/** 加一种颜色：给一种配色里还没有的，不与已有的相同 */
export function nextColor(colors: readonly string[], pool: readonly string[]): string {
  const used = new Set(colors.map(text))
  return pool.find((c) => !used.has(text(c))) ?? colors[colors.length - 1]
}
