import type { GlyphFact, Manifest, ManifestElement, MarkerShape } from '@/lib/api'
import { effectiveOverride } from '@/lib/effectiveOverride'
import type { PanelObject } from '@/types/document'
import { hasStroke } from './GlyphMark'
import { currentOf } from './textStyleModel'

/** 刚换成的标记：半填充是曲线自己的填充方式，换形状不会改掉它（`x` / `+` 没有面，谈不上填一半） */
export function freshMarkerShape(name: string, was: MarkerShape | undefined): MarkerShape {
  const half = was && 'half' in was ? was.half : undefined
  return half && hasStroke(name) && name !== 'x' && name !== '+' ? { kind: 'named', name, half } : { kind: 'named', name }
}

/** 引擎没给颜色时的缺省 */
const NO_COLOR_SAID = '#000000'

/**
 * 小图示「此刻的样子」：引擎说的图上事实（`element.glyph`），再叠上刚改、画面还没回来的取值。
 * 画面回来后字段值就是那条 override，叠加自然不再起作用。
 */
/** 引擎没说图上样子时（原生 R 图、老引擎、复合示意）按 `handle_*` 字段值拼一份 */
function glyphOfFields(el: ManifestElement): GlyphFact {
  const field = (prop: string) => el.editable.find((f) => f.prop === prop)
  const color = String(field('handle_color')?.value ?? NO_COLOR_SAID)
  const style = field('handle_linestyle')
  const marker = field('handle_marker')
  const line = style && hasStroke(style.value)
    ? { color, style: String(style.value), width: Number(field('handle_linewidth')?.value ?? 1.5) }
    : undefined
  const named = marker && String(marker.value) !== '' && hasStroke(marker.value)
  return {
    line,
    marker: named
      ? { shape: marker.marker_current ?? { kind: 'named', name: String(marker.value) }, paints: [[color, color]] }
      : undefined,
    patch: style || named ? undefined : { face: color, edge: 'none' },
  }
}

/**
 * 图例项此刻的样子：引擎说的图上事实，再叠上刚改、还没渲染回来的 `handle_*`。
 * 渲染回来后字段值就是那个 override，叠加自然变成空操作。
 */
export function pendingLegendGlyph(panel: PanelObject, el: ManifestElement): GlyphFact {
  const g: GlyphFact = el.glyph ? structuredClone(el.glyph) : glyphOfFields(el)
  /** 这条属性刚被写成了别的值才返回它 */
  const fresh = (prop: string): unknown => {
    const ov = effectiveOverride(panel.overrides, el.gid, prop)
    return ov && ov.value !== el.editable.find((f) => f.prop === prop)?.value ? ov.value : undefined
  }
  const was = el.editable.find((f) => f.prop === 'handle_color')?.value
  const color = fresh('handle_color')
  if (typeof color === 'string') {
    if (g.line) g.line.color = color
    // 不填充的色块（阶梯直方图）颜色在描边上
    if (g.patch) g.patch[g.patch.face === 'none' && g.patch.edge === was ? 'edge' : 'face'] = color
    // 与示意线同色的那几笔跟着换（引擎 `_line_set_color` 同一条规则）；空心、另设了颜色的不动
    if (g.marker) {
      // 散点的示意一律换填充；曲线的示意没有连线时也只换与它同色的
      const always = !el.editable.some((f) => f.prop === 'handle_linestyle')
      g.marker.paints = g.marker.paints.map(([face, edge]) => [always || face === was ? color : face, edge === was ? color : edge])
    }
  }
  const now = String(color ?? was ?? NO_COLOR_SAID)
  const style = fresh('handle_linestyle')
  const width = fresh('handle_linewidth')
  if (style !== undefined) g.line = hasStroke(style) ? { color: now, width: 1.5, ...g.line, style: String(style) } : undefined
  if (width !== undefined && g.line) g.line.width = Number(width)
  const name = fresh('handle_marker')
  if (name !== undefined) {
    g.marker = hasStroke(name) && name !== ''
      ? { paints: [[now, now]], ...g.marker, shape: freshMarkerShape(String(name), g.marker?.shape) }
      : undefined
  }
  return g
}

/** 曲线 / 散点此刻的样子；没有 `glyph` 的角色返回 undefined，由调用方按取值画 */
export function pendingElementGlyph(panel: PanelObject, el: ManifestElement | undefined): GlyphFact | undefined {
  if (!el?.glyph) return undefined
  const g: GlyphFact = structuredClone(el.glyph)
  const field = (prop: string) => el.editable.find((f) => f.prop === prop)
  /** 这条属性（或它跟随的那一条）刚被写成了别的值才返回它 */
  const fresh = (prop: string): unknown => {
    const now = currentOf(panel, el, prop)
    return field(prop) && (now !== field(prop)?.value || (field(prop)?.mixed && effectiveOverride(panel.overrides, el.gid, prop))) ? now : undefined
  }
  const text = (v: unknown) => (typeof v === 'string' ? v : undefined)
  const [faceProp, edgeProp] = field('markerfacecolor') ? ['markerfacecolor', 'markeredgecolor'] : ['facecolor', 'edgecolor']
  const color = text(fresh('color'))
  const style = fresh('linestyle')
  const width = fresh('linewidth')
  if (el.role === 'line') {
    if (style !== undefined)
      g.line = hasStroke(style) ? { color: String(field('color')?.value ?? NO_COLOR_SAID), width: Number(field('linewidth')?.value ?? 1.5), ...g.line, style: String(style) } : undefined
    if (g.line && color) g.line.color = color
    if (g.line && width !== undefined) g.line.width = Number(width)
  }
  const name = fresh('marker')
  if (name !== undefined) {
    const shape = name === 'original' ? field('marker')?.marker_original : freshMarkerShape(String(name), g.marker?.shape)
    g.marker = hasStroke(name) && name !== '' && shape
      ? { paints: [[String(field(faceProp)?.value ?? 'none'), String(field(edgeProp)?.value ?? 'none')]], ...g.marker, shape }
      : undefined
  }
  if (g.marker) {
    const face = text(fresh(faceProp))
    const edge = text(fresh(edgeProp))
    if (face !== undefined || edge !== undefined) g.marker.paints = g.marker.paints.map(([f, e]) => [face ?? f, edge ?? e])
  }
  const alpha = fresh('alpha')
  if (alpha !== undefined) g.alpha = Number(alpha)
  return g
}

/** 小样张取值：元素此刻的值；柱形系列的填充色取每根柱子自己的颜色（没有单独改过的跟整组走） */
export function sampleValues(gid: string, manifest: Manifest | null, panel?: PanelObject): (prop: string) => unknown {
  const byGid = (g: string) => manifest?.elements.find((e) => e.gid === g)
  const value = (g: string, prop: string) => {
    const el = byGid(g)
    return el && panel ? currentOf(panel, el, prop) : el?.editable.find((f) => f.prop === prop)?.value
  }
  return (prop) => {
    if (prop !== 'facecolor') return value(gid, prop)
    const group = panel && effectiveOverride(panel.overrides, gid, prop)
    const bars = (manifest?.elements ?? [])
      .filter((e) => e.gid.startsWith(`${gid}.bar_`))
      .map((e) => (group && !effectiveOverride(panel.overrides, e.gid, prop) ? group.value : value(e.gid, prop)))
    return bars.length ? bars : value(gid, prop)
  }
}
