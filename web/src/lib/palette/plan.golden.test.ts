/**
 * 系列判定、槽分配、写入计划与排序的同源对拍（ADR 0248 第 5 期）：引擎侧的 `engine/paletteplan` + `engine/palettecolor`
 * 是宿主工具 `tavotto_palette` 用的那一份，这里核 TS（桌面）与它逐项一致。向量由
 * `scripts/dev/gen_palette_plan_vectors.py` 生成，另一侧是 `tests/test_palette_plan.py`。
 */
import { describe, expect, it } from 'vitest'
import vectors from '../../../../tests/golden/palette_plan_vectors.json'
import type { Manifest } from '@/lib/api'
import { aliasCovered } from '@/lib/aliasOverrides'
import type { PanelObject } from '@/types/document'
import { paletteById } from './catalog'
import {
  canvasSlots,
  collectSeries,
  readColorKeys,
  reconcile,
  unidentifiedPanelIds,
  type ColorKeyTable,
} from './colorKeys'
import { mergeOwned, planPalette } from './plan'
import { initialScheme, rankPalettes } from './rank'

describe('推荐配色与 engine/paletteplan 同源', () => {
  it.each(vectors.cases.map((c) => [c.name, c] as const))('%s', (_name, c) => {
    const manifest = c.manifest as unknown as Manifest
    const panel = { id: 'p1', type: 'panel', overrides: c.overrides } as unknown as PanelObject
    const series = collectSeries([panel], () => manifest)
    expect(series).toEqual(c.expect.series)
    expect(unidentifiedPanelIds([panel], () => manifest).length > 0).toBe(c.expect.unidentified)
    const table = readColorKeys(c.table) ?? (c.table as unknown as ColorKeyTable)
    const rec = reconcile(table, series)
    expect(rec.table.keys).toEqual(c.expect.keys)
    const slots = canvasSlots(rec.groups, rec.unlabeled)
    expect(slots).toEqual(c.expect.slots)
    const yields = new Set(c.yields.map(([g, p]) => `${g}\u0000${p}`))
    const plan = planPalette(
      { ...rec.table, owned: mergeOwned(rec.table.owned, c.canvasOwned as ColorKeyTable['owned']) },
      paletteById(c.scheme)!,
      rec.groups,
      [panel],
      (_p, gid, prop) => yields.has(`${gid}\u0000${prop}`),
      (_p, gid, prop) => aliasCovered(manifest, gid, prop),
      rec.unlabeled,
    )
    expect({
      panels: plan.panels.map((p) => ({ id: p.panel.id, patches: p.patches, removals: p.removals })),
      owned: plan.owned,
      skipped: plan.skipped,
      uncolored: plan.uncolored,
    }).toEqual(c.expect.plan)
    expect(rankPalettes(slots).map((r) => r.palette.id)).toEqual(c.expect.rank)
    expect(initialScheme(slots)).toBe(c.expect.initialScheme)
  })
})
