/**
 * 「位图可能是线条图」那一行的就地确认（ADR 0227）：「是线条图」「是照片」两颗钮直接设面板的图的种类
 * （用户确认），问题列表跟着重算，一次一步撤销。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import vectors from '../../../../tests/golden/journal_vectors.json'
import { setLocale } from '@/i18n'
import { loadCatalog } from '@/lib/journals'
import { JOURNAL_UI_DEV_KEY } from '@/lib/journalUi'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { selectJournal } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useJournalCatalogStore } from '@/store/journalCatalogStore'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useUiStore } from '@/store/uiStore'
import { runValidation, useValidationStore } from '@/store/validationStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { ProblemPanel } from './ProblemPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const panel = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 10,
    y: 10,
    w: 76.2,
    h: 57.2,
    fileId: 'scan.png',
    fileKind: 'raster',
    nativeW: 76.2,
    nativeH: 57.2,
    pxW: 1200,
    pxH: 900,
    overrides: [],
  }) as unknown as PanelObject

/** fx-zulu 从出版社继承了通用下限：unset 掉，只剩按图类的线条图 600 / 照片 300 */
const catalog = () => {
  const cat = structuredClone(vectors.catalog) as Record<string, any>
  cat.journals['fx-zulu'].rules.min_raster_dpi = { unset: true, src: 's20', quote: 'FIXTURE none' }
  return loadCatalog(cat as never)
}

let host: HTMLDivElement
let root: Root
const doc = () => useDocumentStore.getState()
const panelNow = () => doc().doc.objects.find((o) => o.id === 'p1') as PanelObject
const rules = () => Array.from(host.querySelectorAll<HTMLElement>('[data-issue-rule]')).map((e) => e.dataset.issueRule)
const confirmBtn = (kind: string) => host.querySelector<HTMLButtonElement>(`[data-raster-kind-confirm="${kind}"]`)
const click = async (el: Element | null) => {
  expect(el).not.toBeNull()
  await act(async () => {
    el!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
}
const revalidate = async () => {
  await act(async () => {
    runValidation()
  })
}

beforeEach(async () => {
  await setLocale('zh-CN')
  localStorage.clear()
  localStorage.setItem(JOURNAL_UI_DEV_KEY, '1')
  // 位图图类提示是「建议」档：分级之后默认收起，这里按用户展开过算
  useInspectorPrefs.setState({ foldOpen: { 'problems:suggest': true } })
  useJournalCatalogStore.setState({ catalog: catalog() })
  useUiStore.setState({ problemFilter: null, problemScope: null, problemCursor: null, problemView: 'figure', problemDrill: null, problemContext: null, leftTab: 'problems', leftOpen: true, layout: 'wide' })
  useValidationStore.setState({ results: [], issues: [], ready: false } as never)
  await doc().switchDocument(emptyProject(), 'd_rk_confirm')
  doc().commit({ key: 'x', literal: '准备' } as never, (d) => {
    d.page = { w: 100, h: 80 }
    d.objects = [panel()]
  })
  useAssetStore.setState({
    byId: { 'scan.png': { id: 'scan.png', kind: 'raster', mtime: 1, raster_kind: { status: 'line_art', basis: 'auto', version: 1 } } },
  } as never)
  selectJournal('fx-zulu')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <ProblemPanel />
      </TooltipProvider>,
    )
  })
  await revalidate()
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useJournalCatalogStore.setState({ catalog: loadCatalog() })
})

describe('位图图类提示行上的就地确认', () => {
  it('自动识别成线条图、400 dpi 低于线条图 600：提示在，两颗钮在', () => {
    expect(rules()).toContain('raster-dpi-kind-hint')
    expect(rules()).not.toContain('raster-dpi')
    expect(confirmBtn('line_art')?.textContent).toBe('是线条图')
    expect(confirmBtn('photo')?.textContent).toBe('是照片')
  })

  it('提示组的副标题写「线条图需 ≥ 600 dpi」（无箭头）；确认后的分辨率警告组仍是「→ ≥ 600 dpi」', async () => {
    // 条目行第二行「图名 · 当前值 · 线条图需 ≥ 600 dpi」（提示，没有箭头）；确认后是「当前值 → ≥ 600 dpi」
    const metas = () => Array.from(host.querySelectorAll('[data-problem-item-meta]')).map((e) => (e.textContent ?? '').replace(/\s+/g, ' '))
    expect(metas().some((m) => m.endsWith('线条图需 ≥ 600 dpi') && !m.includes('→'))).toBe(true)
    await click(confirmBtn('line_art'))
    await revalidate()
    expect(metas().some((m) => m.includes('→ ≥ 600 dpi'))).toBe(true)
    await setLocale('en-US')
    await act(async () => doc().undo())
    await revalidate()
    expect(metas().some((m) => m.endsWith('Line art needs ≥ 600 dpi'))).toBe(true)
  })

  it('「是线条图」：用户确认线条图，提示变成位图分辨率偏低；一步撤销回到提示', async () => {
    const before = doc().past?.length
    await click(confirmBtn('line_art'))
    expect(panelNow().rasterKind).toBe('line_art')
    expect(doc().past?.length).toBe((before ?? 0) + 1)
    await revalidate()
    expect(rules()).toContain('raster-dpi')
    expect(rules()).not.toContain('raster-dpi-kind-hint')
    await act(async () => doc().undo())
    expect('rasterKind' in panelNow()).toBe(false)
    await revalidate()
    expect(rules()).toContain('raster-dpi-kind-hint')
    expect(rules()).not.toContain('raster-dpi')
  })

  it('「是照片」：用户确认照片（300 dpi 够了），提示消失、也没有分辨率警告；撤销后提示回来', async () => {
    await click(confirmBtn('photo'))
    expect(panelNow().rasterKind).toBe('photo')
    await revalidate()
    expect(rules()).not.toContain('raster-dpi-kind-hint')
    expect(rules()).not.toContain('raster-dpi')
    await act(async () => doc().undo())
    expect('rasterKind' in panelNow()).toBe(false)
    await revalidate()
    expect(rules()).toContain('raster-dpi-kind-hint')
  })
})
