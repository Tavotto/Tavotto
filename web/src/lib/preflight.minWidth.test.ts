/** 图文件最小宽度（ADR 0218 第 4 期）：两侧求值器由 golden `journal-min-width-*` 对拍，这里量叠加语气与投稿核对一行。 */
import { describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/journal_vectors.json'
import foldVectors from '../../../tests/golden/journal_v2_fold_vectors.json'
import { pickJournal } from './journalPick'
import { applyV2, type V2Patch } from './journalV2'
import { loadCatalog } from './journals'
import type { JournalOverride } from './profile'

const catalog = loadCatalog(vectors.catalog)
const bound = (id: string) =>
  applyV2(pickJournal('fx-beta', catalog, { pageW: 85 }).binding, {
    catalog_rev: 2,
    ...(foldVectors.cases.find((c) => c.id === id)!.expected as unknown as Omit<V2Patch, 'catalog_rev'>),
  }).journal as JournalOverride

describe('最小宽度叠到期刊绑定上', () => {
  it('原文写必须的抬到 warn，只是建议的不抬级', () => {
    expect(bound('width-min-single-floor').min_width_mm).toBe(80)
    expect(bound('width-min-single-floor').severity?.['page-width-min']).toBe('warn')
    expect(bound('width-min-advised-keeps-strength').min_width_mm).toBe(65)
    expect(bound('width-min-advised-keeps-strength').severity?.['page-width-min']).toBeUndefined()
  })
})
