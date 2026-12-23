/**
 * 把色键表落成 override（ADR 0210 §七）：与手动改色同一条链路，plan → overrides → `documentStore.commit`，
 * 一次撤销。这里只出计划，不写文档。
 *
 * 用户手改过的颜色不覆盖：此刻有 override、而它不是 `owned` 里配色上次写下的那个值，就跳过并计数。
 * 画布样式（ADR 0081 §十三）写下、仍归样式的那一格不算手改：调用方经 `yields` 告诉这里（`lib/styleOwned.ownedLive`），
 * 配色照写；写完那一格的值变了，样式的登记自然失效、从此归配色。
 *
 * 系列那一格之外还要看它**盖着的窄端**（调用方经 `covers` 给出，`lib/aliasOverrides.aliasCovered`）：柱形系列的
 * 填充色盖着每一根柱的填充色，写系列那一格时同一次 commit 会把各根柱上的 override 清掉（一个量只留一个地址）。
 * 用户单独改过某根柱的颜色，整条系列按手改跳过——否则那根柱的颜色会被悄悄删掉，结果里还说「没有跳过」。
 */
import { effectiveOverride } from '@/lib/effectiveOverride'
import type { PanelObject, PanelOverride } from '@/types/document'
import type { CatalogPalette } from './catalog'
import { assignUnlabeledSlots, type ColorGroup, type ColorKeyOwned, type ColorKeyTable, type ColorSlot, type SeriesRef } from './colorKeys'
import { colorForSlot } from './rank'

export interface PalettePanelPlan {
  panel: PanelObject
  patches: PanelOverride[]
  /** 同一次 commit 里要删掉的 override：配色 / 样式以前把整组柱涂成一个颜色的那一格，现在改成逐柱上色 */
  removals: { gid: string; prop: string }[]
}

export interface PalettePlan {
  panels: PalettePanelPlan[]
  /** 写完之后的 `colorKeys.owned` */
  owned: ColorKeyOwned[]
  /** 用户手改过、这次没动的系列 */
  skipped: SeriesRef[]
  /** 方案色数不够、拿不到颜色的组（不循环复用颜色） */
  uncolored: string[]
}

const same = (a: unknown, b: unknown): boolean =>
  typeof a === 'string' && typeof b === 'string' ? a.toLowerCase() === b.toLowerCase() : a === b

const ownedKey = (o: { panel: string; gid: string; prop: string }) => `${o.panel}\u0000${o.gid}\u0000${o.prop}`

/**
 * 色键表的登记并上画布的 `paletteOwned`（插件在没建表的画布上写的那几格）。同一格以表里的为准；值对不上的
 * 不在这里筛——`planPalette` 只认当前值仍等于登记值的。
 */
export function mergeOwned(
  tableOwned: readonly ColorKeyOwned[],
  canvasOwned: readonly ColorKeyOwned[] | undefined,
): ColorKeyOwned[] {
  return [...new Map([...(canvasOwned ?? []), ...tableOwned].map((o) => [ownedKey(o), o])).values()]
}

export function planPalette(
  table: ColorKeyTable,
  palette: CatalogPalette,
  groups: readonly ColorGroup[],
  panels: readonly PanelObject[],
  /** 这一格的 override 不是用户的（画布样式写的、仍归样式），配色可以接手 */
  yields: (panel: PanelObject, gid: string, prop: string) => boolean = () => false,
  /** 写这一格时会被一并清掉的窄端地址（柱形系列 → 每一根柱） */
  covers: (panel: PanelObject, gid: string, prop: string) => readonly { gid: string; prop: string }[] = () => [],
  /** 没有图例名的系列：不进组，各图按先后顺序取槽（`assignUnlabeledSlots`） */
  unlabeled: readonly SeriesRef[] = [],
): PalettePlan {
  const byId = new Map(panels.map((p) => [p.id, p]))
  const prevOwned = new Map(table.owned.map((o) => [ownedKey(o), o]))
  const patchesOf = new Map<string, PanelOverride[]>()
  const written = new Map<string, ColorKeyOwned>()
  const removed = new Map<string, { panel: string; gid: string; prop: string }>()
  const skipped: SeriesRef[] = []
  const uncolored: string[] = []

  const entries: { key: string; slot: ColorSlot; series: SeriesRef[] }[] = [
    ...groups.map((g) => ({ key: g.key, slot: g.slot, series: g.series })),
    ...assignUnlabeledSlots(groups, unlabeled).map((u) => ({
      key: `unlabeled:${u.series.panelId}:${u.series.gid}${u.series.bars ? `:${u.series.bars[0]}` : ''}`,
      slot: u.slot as ColorSlot,
      series: [u.series],
    })),
  ]
  for (const g of entries) {
    const color = colorForSlot(g.slot, palette)
    if (color === null) {
      uncolored.push(g.key)
      continue
    }
    for (const s of g.series) {
      const panel = byId.get(s.panelId)
      if (!panel) continue
      const k = ownedKey({ panel: s.panelId, gid: s.gid, prop: s.prop })
      const cur = effectiveOverride(panel.overrides, s.gid, s.prop)
      const mine = prevOwned.get(k)
      if (cur !== undefined && !(mine && same(cur.value, mine.value)) && !yields(panel, s.gid, s.prop)) {
        skipped.push(s)
        continue
      }
      if (s.bars) {
        // 逐柱上色：整组那一格若是配色 / 样式以前写的，删掉（走到这里说明不是用户手改的）；单根手改过的柱照旧不动
        if (cur !== undefined) removed.set(k, { panel: s.panelId, gid: s.gid, prop: s.prop })
        let edited = false
        for (const gid of s.bars) {
          const bk = ownedKey({ panel: s.panelId, gid, prop: s.prop })
          const bar = effectiveOverride(panel.overrides, gid, s.prop)
          const barMine = prevOwned.get(bk)
          if (bar !== undefined && !(barMine && same(bar.value, barMine.value)) && !yields(panel, gid, s.prop)) {
            edited = true
            continue
          }
          written.set(bk, { panel: s.panelId, gid, prop: s.prop, value: color })
          if (bar !== undefined && same(bar.value, color)) continue
          patchesOf.set(s.panelId, [...(patchesOf.get(s.panelId) ?? []), { gid, prop: s.prop, value: color }])
        }
        if (edited) skipped.push(s)
        continue
      }
      const memberEdited = covers(panel, s.gid, s.prop).some(
        (n) => effectiveOverride(panel.overrides, n.gid, n.prop) !== undefined && !yields(panel, n.gid, n.prop),
      )
      if (memberEdited) {
        skipped.push(s)
        continue
      }
      written.set(k, { panel: s.panelId, gid: s.gid, prop: s.prop, value: color })
      if (cur !== undefined && same(cur.value, color)) continue
      const list = patchesOf.get(s.panelId) ?? []
      list.push({ gid: s.gid, prop: s.prop, value: color })
      patchesOf.set(s.panelId, list)
    }
  }

  // 上次写下、这次没碰、而 override 仍是那个值的：还是配色的，接着记着
  const owned: ColorKeyOwned[] = [...written.values()]
  for (const [k, o] of prevOwned) {
    if (written.has(k) || removed.has(k)) continue
    const panel = byId.get(o.panel)
    const cur = panel ? effectiveOverride(panel.overrides, o.gid, o.prop) : undefined
    if (cur !== undefined && same(cur.value, o.value)) owned.push(o)
  }

  return {
    panels: panels.flatMap((p) => {
      const patches = patchesOf.get(p.id) ?? []
      const removals = [...removed.values()].filter((r) => r.panel === p.id).map(({ gid, prop }) => ({ gid, prop }))
      return patches.length || removals.length ? [{ panel: p, patches, removals }] : []
    }),
    owned,
    skipped,
    uncolored,
  }
}
