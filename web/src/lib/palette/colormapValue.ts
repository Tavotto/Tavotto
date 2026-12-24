/**
 * `cmap` override 的两种取值（ADR 0210 修订 2026-12-24）：注册名，或自带色标的定义。
 * 定义的唯一判据在引擎（`engine/colorscale.cmap_definition`）；这里只构造与识别。
 */
import type { ColormapFacts } from '@/lib/api'
import type { CatalogColormap } from './catalog'

export interface CmapDefinition {
  name: string
  stops: string[]
  discrete: boolean
}

export type CmapValue = string | CmapDefinition

/** 与引擎 `MIN_CMAP_STOPS` / `MAX_CMAP_STOPS` / `MAX_CMAP_NAME` 同值 */
export const MIN_COLORS = 2
export const MAX_COLORS = 256
export const MAX_PALETTE_NAME = 80

export function isCmapDefinition(v: unknown): v is CmapDefinition {
  if (!v || typeof v !== 'object') return false
  const d = v as Partial<CmapDefinition>
  return typeof d.name === 'string' && Array.isArray(d.stops) && d.stops.every((c) => typeof c === 'string')
}

/** 界面上叫什么、写进引擎的名字 */
export const cmapName = (v: unknown): string => (isCmapDefinition(v) ? v.name : String(v ?? ''))

/** 定义自己就说得出长什么样：不必等渲染回来 */
export function cmapFactsOf(v: unknown, facts?: ColormapFacts | null): ColormapFacts | null | undefined {
  if (!isCmapDefinition(v)) return facts
  return { name: v.name, custom: false, stops: v.stops, discrete: v.discrete, definition: v }
}

export const sameCmap = (a: unknown, b: unknown): boolean =>
  isCmapDefinition(a) && isCmapDefinition(b)
    ? a.name === b.name && a.discrete === b.discrete && a.stops.join().toLowerCase() === b.stops.join().toLowerCase()
    : a === b

export const definitionOf = (c: CatalogColormap): CmapDefinition => ({
  name: c.name,
  stops: c.stops.map((x) => x.toLowerCase()),
  discrete: false,
})

/** matplotlib 的惯例：反过来的那张名字带 `_r`，再反一次去掉 */
const flipName = (n: string) => (n.endsWith('_r') ? n.slice(0, -2) : `${n.slice(0, MAX_PALETTE_NAME - 2)}_r`)

/** 首尾调换。注册名写 matplotlib 自带的 `<名字>_r`；定义直接把色标倒过来 */
export function reverseCmap(v: CmapValue): CmapValue {
  return isCmapDefinition(v) ? { ...v, name: flipName(v.name), stops: [...v.stops].reverse() } : flipName(v)
}
