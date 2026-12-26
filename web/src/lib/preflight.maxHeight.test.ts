/** 成图最大高度（ADR 0218 第 4 期）：两侧求值器由 golden `journal-max-height-*` 对拍，这里量取哪条上限与叠加。 */
import { describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/journal_vectors.json'
import foldVectors from '../../../tests/golden/journal_v2_fold_vectors.json'
import { pickJournal, requirementRows } from './journalPick'
import { applyV2, type V2Patch } from './journalV2'
import { loadCatalog } from './journals'
import { pageHeightCap } from './preflight'
import { loadProfile, type JournalOverride } from './profile'

const cap = (journal: JournalOverride, width: number) => pageHeightCap(loadProfile('journal-base-v1', journal), width)

describe('pageHeightCap', () => {
  const sized = { max_height_small_mm: 195, max_height_large_mm: 234 }
  it('页宽等于小开本栏宽（含容差）用小开本上限，否则用大开本的', () => {
    expect(cap(sized, 119)).toEqual(['max_height_small_mm', 195])
    expect(cap(sized, 119.5)).toEqual(['max_height_small_mm', 195])
    expect(cap(sized, 119.6)).toEqual(['max_height_large_mm', 234])
    expect(cap(sized, 84)).toEqual(['max_height_large_mm', 234])
  })
  it('几条都管得着时取最宽松的；没规定 = 不判', () => {
    expect(cap({ ...sized, max_height_mm: 240 }, 174)).toEqual(['max_height_mm', 240])
    expect(cap({}, 174)).toBeNull()
  })
})

describe('叠到期刊绑定上', () => {
  const catalog = loadCatalog(vectors.catalog)
  const patchOf = (id: string): V2Patch => ({
    catalog_rev: 2,
    ...(foldVectors.cases.find((c) => c.id === id)!.expected as unknown as Omit<V2Patch, 'catalog_rev'>),
  })
  const bound = (id: string) => applyV2(pickJournal('fx-beta', catalog, { pageW: 85 }).binding, patchOf(id))
  const severity = (id: string) => (bound(id).journal as JournalOverride).severity?.['page-height']

  it('原文写必须的抬到 warn，只是建议的不抬级', () => {
    expect((bound('height-single-cap').journal as JournalOverride).max_height_mm).toBe(235)
    expect(severity('height-single-cap')).toBe('warn')
    expect((bound('height-advised-keeps-strength').journal as JournalOverride).max_height_mm).toBe(228.6)
    expect(severity('height-advised-keeps-strength')).toBeUndefined()
  })

  it('要求清单里最大高度只列一次：有参与检查的，就不再列旧目录的展示项', () => {
    const sources = bound('height-single-cap').journalSources!
    const info = { ...sources.max_height_mm, affects: 'info' as const }
    const paths = (s: typeof sources) => requirementRows(s).map((r) => r.path)
    expect(paths({ ...sources, 'info.max_height_mm': info })).not.toContain('info.max_height_mm')
    expect(paths({ 'info.max_height_mm': info })).toContain('info.max_height_mm')
  })
})
