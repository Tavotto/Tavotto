/** 用户自建的配色（`/api/profiles/palette`）→ 两处选择器用的形状（ADR 0210 修订 2026-12-24） */
import type { ProfileRecord } from '@/lib/api'
import type { ColorKeyTable } from '@/types/document'
import { paletteById, type CatalogPalette } from './catalog'
import type { CmapDefinition } from './colormapValue'

export type PaletteUse = 'categorical' | 'colormap'

/** 没有现成颜色可起步时的起点 */
export const STARTER_COLORS: Record<PaletteUse, readonly string[]> = {
  categorical: ['#33658a', '#e07a5f', '#81b29a', '#f2cc8f', '#6d597a'],
  colormap: ['#1d3557', '#5b8fb9', '#f4f1ea', '#e39b7b', '#9d2f3f'],
}

export interface UserPaletteData extends Record<string, unknown> {
  use: PaletteUse
  colors: string[]
  discrete: boolean
}

export const paletteData = (r: ProfileRecord): UserPaletteData => r.data as UserPaletteData

export const userPalettesOf = (records: readonly ProfileRecord[], use: PaletteUse): ProfileRecord[] =>
  records.filter((r) => paletteData(r).use === use && Array.isArray(paletteData(r).colors))

export const userDefinition = (r: ProfileRecord): CmapDefinition => {
  const { colors, discrete } = paletteData(r)
  return { name: r.display_name, stops: colors, discrete }
}

/** `custom` 之外的许可字段对自建配色没有意义，留空 */
const asCatalog = (id: string, name: string, colors: readonly string[]): CatalogPalette => ({
  id, name, colors, source: '', kind: 'categorical', license: '', copyleft: false,
})

/** 改过颜色的配色是新的 id：用着旧颜色的画布不会被说成「已经是这一套」 */
export const userScheme = (r: ProfileRecord): CatalogPalette =>
  asCatalog(`user.${r.id}.${r.revision}`, r.display_name, paletteData(r).colors)

/** 这份色键表此刻用的方案：目录里的，或自己带着快照的自建配色 */
export function schemeOfTable(table: Pick<ColorKeyTable, 'scheme' | 'custom'>): CatalogPalette | null {
  return paletteById(table.scheme) ?? (table.custom ? asCatalog(table.scheme, table.custom.name, table.custom.colors) : null)
}
