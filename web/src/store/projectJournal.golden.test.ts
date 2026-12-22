/**
 * 宿主插件「设项目期刊」（`engine/projectjournal`）与桌面「选期刊」严格同源（ADR 0248 第 6 期）：
 * 同一份向量，这边走 `selectJournal`，Python 侧走 `apply_pick`（`tests/test_projectjournal.py`）。
 */
import { afterEach, describe, expect, it } from 'vitest'
import catalogVectors from '../../../tests/golden/journal_vectors.json'
import vectors from '../../../tests/golden/project_journal_pick_vectors.json'
import { loadCatalog } from '@/lib/journals'
import { builtinEntryById } from '@/lib/specBinding'
import { emptyProject } from '@/types/document'
import { selectJournal } from './actions'
import { useDocumentStore } from './documentStore'
import { useJournalCatalogStore } from './journalCatalogStore'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

afterEach(() => useJournalCatalogStore.setState({ catalog: loadCatalog() }))

describe('选期刊写下的画布内容与宿主插件一致', () => {
  it.each(vectors.cases)('$name', async (c) => {
    useJournalCatalogStore.setState({ catalog: loadCatalog(catalogVectors.catalog) })
    await useDocumentStore.getState().switchDocument(emptyProject(), `d_pj_${c.name}`)
    useDocumentStore.getState().silent((d) => {
      d.page = { ...d.page, ...c.canvas.page }
      const profile = (c.canvas as { profile?: unknown }).profile
      if (profile) d.profile = structuredClone(profile) as never
    })
    for (const id of c.picks) selectJournal(id)

    const doc = useDocumentStore.getState().doc
    const { snapshot, snapshotVersion, ...profile } = JSON.parse(JSON.stringify(doc.profile))
    const base = builtinEntryById('journal-base-v1')!
    expect(snapshot).toEqual(base.data)
    expect(snapshotVersion).toBe(base.version)
    expect({ w: doc.page.w, h: doc.page.h }).toEqual(c.expected.page)
    expect(profile).toEqual(c.expected.profile)
  })
})
