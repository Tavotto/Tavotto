/**
 * 选期刊 = 一次提交（ADR 0155）：绑定与页宽在同一条历史里，⌘Z 一步全退回；确认走胶囊 toast。
 * 夹具期刊（`fx-*`），无真实数据。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/journal_vectors.json'
import { literal } from '@/i18n'
import { loadCatalog } from '@/lib/journals'
import { CHECK_PROFILE_ID, DEFAULT_PROFILE_ID } from '@/lib/profile'
import { bindingFor, builtinEntryById } from '@/lib/specBinding'
import { emptyProject } from '@/types/document'
import { clearJournal, selectJournal } from './actions'
import { startAutosave, useDocumentStore } from './documentStore'
import { useJournalCatalogStore } from './journalCatalogStore'
import { useUiStore } from './uiStore'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const s = () => useDocumentStore.getState()
let stop: (() => void) | null = null

beforeEach(async () => {
  localStorage.clear()
  useJournalCatalogStore.setState({ catalog: loadCatalog(vectors.catalog) })
  useUiStore.getState().setStatus(null)
  await s().switchDocument(emptyProject(), 'd_journal')
  s().commit(literal('页宽'), (d) => {
    d.page = { ...d.page, w: 120 }
  })
  stop = startAutosave()
  useDocumentStore.setState({ dirty: false })
})

afterEach(() => {
  stop?.()
  stop = null
  useJournalCatalogStore.setState({ catalog: loadCatalog() })
})

describe('选期刊', () => {
  it('绑定与页宽同一次提交：撤销一步，两样一起退回', () => {
    const depth = () => s().past.length
    const before = depth()
    selectJournal('fx-cols-inherit') // 栏位 57 / 121 / 184，当前 120 → 121

    expect(s().doc.profile?.id).toBe('journal-base-v1')
    expect(s().doc.profile?.journalRef?.id).toBe('fx-cols-inherit')
    expect(s().doc.page.w).toBe(121)
    expect(depth()).toBe(before + 1)
    expect(s().dirty).toBe(true)

    expect(s().undo()).not.toBeNull()
    expect(s().doc.page.w).toBe(120)
    expect(s().doc.profile).toBeUndefined()
    expect(depth()).toBe(before)
  })

  describe('页面变窄会裁到已排好的内容时，页宽不动', () => {
    const put = (...boxes: [x: number, w: number][]) =>
      s().commit(literal('放入'), (d) => {
        d.page = { ...d.page, w: 130 }
        d.objects = boxes.map(([x, w], i) => ({
          id: `p${i}`, type: 'panel', x, y: i * 40, w, h: 30, fileId: `p${i}.pdf`, fileKind: 'pdf', nativeW: w, nativeH: 30, overrides: [],
        })) as never
      })

    it('原来在页面里、换栏宽后会越界：绑定照写，页宽留着，提示不说改了页宽', () => {
      put([1.5, 127], [1.5, 60])
      selectJournal('fx-cols-inherit') // 130 → 121 会裁掉第一张
      expect(s().doc.profile?.journalRef?.id).toBe('fx-cols-inherit')
      expect(s().doc.page.w).toBe(130)
      expect(useUiStore.getState().status).toMatchObject({ key: 'journal.picked' })
      clearJournal()
      expect(s().doc.page.w).toBe(130)
    })

    it('裁不到（含原来就越界的那张）：照旧换成栏宽', () => {
      put([1.5, 119], [20, 200])
      selectJournal('fx-cols-inherit')
      expect(s().doc.page.w).toBe(121)
    })

    it('转过的标注按实际占的外框算：会裁到就不动，裁不到就照换', () => {
      const shape = (x: number, w: number, h: number) =>
        s().commit(literal('放入'), (d) => {
          d.page = { ...d.page, w: 130 }
          d.objects = [
            { id: 'p0', type: 'panel', x: 1, y: 0, w: 50, h: 30, fileId: 'p0.pdf', fileKind: 'pdf', nativeW: 50, nativeH: 30, overrides: [] },
            { id: 'p1', type: 'panel', x: 1, y: 80, w: 50, h: 30, fileId: 'p1.pdf', fileKind: 'pdf', nativeW: 50, nativeH: 30, overrides: [] },
            { id: 's', type: 'shape', shape: 'rect', x, y: 40, w, h, rotationDeg: 90 },
          ] as never
        })
      shape(110, 8, 30) // 没转的框到 118，转后到 129
      selectJournal('fx-cols-inherit')
      expect(s().doc.page.w).toBe(130)
      clearJournal()
      shape(95, 30, 8) // 没转的框到 125，转后只到 114
      selectJournal('fx-cols-inherit')
      expect(s().doc.page.w).toBe(121)
    })

    it('单图编辑没有页面，不会裁：照旧换成栏宽', () => {
      put([1.5, 127])
      selectJournal('fx-cols-inherit')
      expect(s().doc.page.w).toBe(121)
    })
  })

  it('期刊没规定栏宽：只写绑定，页宽不动', () => {
    selectJournal('fx-delta')
    expect(s().doc.profile?.journalRef?.id).toBe('fx-delta')
    expect(s().doc.page.w).toBe(120)
  })

  it('确认是胶囊 toast（uiStore 状态），改了页宽时说出新宽度', () => {
    selectJournal('fx-cols-inherit')
    const st = useUiStore.getState()
    expect(st.status).toMatchObject({ key: 'journal.pickedWidth', ns: 'dialogs' })
    expect(st.status?.values).toMatchObject({ name: 'Fixture Columns Inherit', w: 121 })
    expect(st.statusTone).toBe('done')

    selectJournal('fx-delta')
    expect(useUiStore.getState().status).toMatchObject({ key: 'journal.picked' })
  })

  it('保存带着期刊覆盖与精简出处（不只存 id）', () => {
    selectJournal('fx-beta')
    const p = s().doc.profile!
    expect(p.journal && Object.keys(p.journal).length).toBeGreaterThan(0)
    expect(p.journalSources?.['widths_mm.double'].quote).toContain('FIXTURE')
    expect(p.snapshot).toBeTruthy()
  })
})

describe('不按期刊', () => {
  const lab = () => builtinEntryById(DEFAULT_PROFILE_ID)!

  it('退回选期刊之前的规范与页宽，一步撤销回到期刊', () => {
    s().commit(literal('绑课题组规范'), (d) => {
      d.profile = bindingFor(lab())
    })
    selectJournal('fx-cols-inherit') // 120 → 121
    expect(s().doc.profile?.journalRef?.id).toBe('fx-cols-inherit')
    const depth = s().past.length

    clearJournal()
    expect(s().doc.profile?.id).toBe(DEFAULT_PROFILE_ID)
    expect(s().doc.profile?.journalRef).toBeUndefined()
    expect(s().doc.profile?.journalSources).toBeUndefined()
    expect(s().doc.page.w).toBe(120)
    expect(s().past.length).toBe(depth + 1)
    expect(useUiStore.getState().status).toMatchObject({ key: 'journal.cleared' })

    expect(s().undo()).not.toBeNull()
    expect(s().doc.profile?.journalRef?.id).toBe('fx-cols-inherit')
    expect(s().doc.page.w).toBe(121)
  })

  it('从一本期刊换到另一本，退路仍是最初那份（不是上一本期刊）', () => {
    s().commit(literal('绑课题组规范'), (d) => {
      d.profile = bindingFor(lab())
    })
    selectJournal('fx-cols-inherit')
    selectJournal('fx-beta')
    clearJournal()
    expect(s().doc.profile?.id).toBe(DEFAULT_PROFILE_ID)
    expect(s().doc.page.w).toBe(120)
  })

  it('选期刊之前没有绑定：退回检查依据（通用可读性），与没选期刊时同一份检查', () => {
    expect(s().doc.profile).toBeUndefined()
    selectJournal('fx-beta')
    clearJournal()
    expect(s().doc.profile?.id).toBe(CHECK_PROFILE_ID)
    expect(s().doc.page.w).toBe(120)
  })

  it('没有退路记录（旧数据）：退回默认规范、页宽不动', () => {
    selectJournal('fx-cols-inherit')
    s().commit(literal('抹掉记录'), (d) => {
      delete d.profile!.journalPrev
    })
    clearJournal()
    expect(s().doc.profile?.id).toBe(CHECK_PROFILE_ID)
    expect(s().doc.page.w).toBe(121)
  })

  it('选期刊之后用户手改过页宽：规范照退，页宽保留他的值；一步撤销', () => {
    selectJournal('fx-cols-inherit') // 120 → 121
    s().commit(literal('手改页宽'), (d) => {
      d.page.w = 133
    })
    const depth = s().past.length
    clearJournal()
    expect(s().doc.profile?.id).toBe(CHECK_PROFILE_ID)
    expect(s().doc.profile?.journalRef).toBeUndefined()
    expect(s().doc.page.w).toBe(133)
    expect(s().past.length).toBe(depth + 1)
    s().undo()
    expect(s().doc.profile?.journalRef?.id).toBe('fx-cols-inherit')
    expect(s().doc.page.w).toBe(133)
  })

  it('手改页宽后换到一本没规定栏宽的期刊：仍记着「期刊设的宽度」，「不按期刊」不把手改值当成期刊设的而退回', () => {
    selectJournal('fx-cols-inherit') // 120 → 121
    s().commit(literal('手改页宽'), (d) => {
      d.page.w = 133
    })
    selectJournal('fx-delta') // 没规定栏宽：页宽不动
    expect(s().doc.page.w).toBe(133)
    clearJournal()
    expect(s().doc.profile?.id).toBe(CHECK_PROFILE_ID)
    expect(s().doc.page.w).toBe(133)
  })

  it('没按期刊选过时什么都不做（不进历史）', () => {
    const depth = s().past.length
    clearJournal()
    expect(s().past.length).toBe(depth)
  })
})
