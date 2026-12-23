/**
 * 宿主插件「按期刊调整样式」（`engine/journaladjust`）与桌面 `adjustStyleToJournal` 严格同源（ADR 0248 第 6 期）：
 * 同一份向量，这边走桌面的真入口，Python 侧走 `compute` / `write_style`（`tests/test_journaladjust.py`）。
 *
 * 唯一的已知差别（Desk 卡 c-ec90c64989）：跟随着样式时桌面原地改那套样式，插件新建一套——所以这里比画布内容与
 * 样式内容，不比样式 id。
 */
import { describe, expect, it, vi } from 'vitest'
import vectors from '../../../tests/golden/journal_adjust_vectors.json'
import { figureFamilyOptions } from '@/components/settings/StyleProfileFields'
import type { ProfileRecord } from '@/lib/api'
import { isProjectCenteringOverride } from '@/lib/projectCenteringMarker'
import { PAGE_PT_PROPS } from '@/lib/stylePresets'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { adjustStyleToJournal, journalStylePlan } from './journalStyle'
import { useProfileStore } from './profileStore'
import { useRenderStore } from './renderStore'
import { resetStyleBindingSession, startStyleBindingSync } from './styleBinding'

vi.mock('@/lib/journalUi', async (orig) => ({ ...(await orig<object>()), journalCatalogUi: () => true }))

globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
  String(input).includes('/api/engine/render')
    ? new Promise<Response>((_, reject) =>
        init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))),
      )
    : Promise.resolve(new Response('{}', { status: 200 }))) as typeof fetch

type Data = Record<string, unknown>

/** 服务端清洗（`profilestore._validate_style`）对样式内容补的那一项 */
const cleaned = (data: Data): Data => ({ palette: [], ...data })

function fakeLibrary(records: { id: string; display_name: string; data: Data }[]) {
  const put = (rec: ProfileRecord) => {
    const list = useProfileStore.getState().styles
    useProfileStore.setState({
      styles: list.some((r) => r.id === rec.id) ? list.map((r) => (r.id === rec.id ? rec : r)) : [...list, rec],
    })
    return rec
  }
  const record = (r: { id: string; display_name: string; data: Data }) =>
    ({ ...r, kind: 'style', revision: 1, built_in: false, read_only: false }) as unknown as ProfileRecord
  useProfileStore.setState({
    styles: records.map(record),
    loaded: true,
    error: null,
    create: async (_k, name, data) => put(record({ id: 'NEW', display_name: name, data: cleaned(data) })),
    save: async (_k, id, data) => {
      const cur = useProfileStore.getState().styles.find((r) => r.id === id)!
      return put({ ...cur, data: cleaned(data), revision: cur.revision + 1 })
    },
  })
}

const json = <T>(v: T): T => JSON.parse(JSON.stringify(v))

describe('按期刊调整样式：桌面与宿主插件写下同样的内容', () => {
  it('页面 pt 的属性表一致', () => {
    expect([...PAGE_PT_PROPS].sort()).toEqual(vectors.page_pt_props)
  })

  it.each(vectors.cases)('$name', async (c) => {
    resetStyleBindingSession()
    useRenderStore.getState().clear()
    fakeLibrary(json(c.records) as never)
    // 与应用里一样开着样式绑定的同步：打开画布那一刻它把已有的图与文字记成「看过了」
    const stop = startStyleBindingSync()
    // 对象放进项目里再打开（不是打开后塞进去）：样式绑定的会话记账把它们当「本来就在」，不当新加的图 / 文字
    const project = emptyProject()
    Object.assign(project.canvases[0], json(c.canvas), { id: project.canvases[0].id })
    await useDocumentStore.getState().switchDocument(project, `d_ja_${c.name}`)
    const manifests = c.manifests as unknown as Record<string, never>
    for (const o of useDocumentStore.getState().doc.objects) {
      if (o.type === 'panel' && manifests[o.id]) seedExactRender(o as PanelObject, manifests[o.id])
    }
    const families = figureFamilyOptions(manifests)
    const renderable = families.options.filter((o) => !families.unavailable.includes(o))

    const expected = c.expected as { edits: unknown[]; data?: Data; objects?: unknown; page?: unknown; style?: Data }
    expect(json(journalStylePlan(renderable)!.edits)).toEqual(expected.edits)

    const applied = await adjustStyleToJournal(renderable)
    stop()
    expect(applied).toBe(expected.edits.length > 0)
    if (!expected.edits.length) return

    const doc = json(useDocumentStore.getState().doc)
    // 项目级「文字上下居中」那条是桌面每次提交时按项目字段补的（ADR 0241），不属于样式写入
    const objects = doc.objects.map((o) =>
      o.type === 'panel' ? { ...o, overrides: o.overrides.filter((p) => !isProjectCenteringOverride(p)) } : o,
    )
    expect(objects).toEqual(expected.objects)
    expect(doc.page).toEqual(expected.page)
    const { id, ...style } = doc.style as unknown as Data & { id: string }
    expect(style).toEqual(expected.style)
    expect(useProfileStore.getState().styles.find((r) => r.id === id)!.data).toEqual(expected.data)
  })
})
