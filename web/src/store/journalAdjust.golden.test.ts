/**
 * 宿主插件「按期刊调整样式」（`engine/journaladjust`）与桌面 `adjustStyleToJournal` 严格同源（ADR 0248 第 6 期）：
 * 同一份向量，这边走桌面的真入口，Python 侧走 `compute` / `write_style`（`tests/test_journaladjust.py`）。
 *
 * 唯一的已知差别（Desk 卡 c-ec90c64989）：样式内容要变、画布又跟随着样式时桌面原地改那套，插件新建一套——所以这里
 * 比画布内容与样式内容，不比样式 id。
 *
 * 判据是「只改不合要求的」（Desk 卡 c-485b067c20）：每条向量还要在重渲染后再判一次「都符合」，并能一次撤销。
 */
import { describe, expect, it, vi } from 'vitest'
import vectors from '../../../tests/golden/journal_adjust_vectors.json'
import { figureFamilyOptions } from '@/components/settings/StyleProfileFields'
import type { Manifest, ProfileRecord } from '@/lib/api'
import { isProjectCenteringOverride } from '@/lib/projectCenteringMarker'
import { PAGE_PT_PROPS } from '@/lib/stylePresets'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { adjustStyleToJournal, journalStylePlan } from './journalStyle'
import { useProfileStore } from './profileStore'
import { useRenderStore } from './renderStore'
import { bindCanvasStyle, editBoundStyle, resetStyleBindingSession, startStyleBindingSync } from './styleBinding'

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

function rendered(manifest: Manifest, panel: PanelObject): Manifest {
  const out = json(manifest)
  for (const p of panel.overrides) {
    for (const e of out.elements) {
      for (const f of e.editable) if (e.gid === p.gid && f.prop === p.prop) f.value = p.value as never
    }
  }
  return out
}

describe('按期刊调整样式：桌面与宿主插件写下同样的内容', () => {
  it('页面 pt 的属性表一致', () => {
    expect([...PAGE_PT_PROPS].sort()).toEqual(vectors.page_pt_props)
  })

  it.each(vectors.cases)('$name', async (c) => {
    // 先换到一份空文档：上一条向量的对象与这一条同 id，别让样式绑定的会话记账串到下一条
    await useDocumentStore.getState().switchDocument(emptyProject(), `d_ja_blank_${c.name}`)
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

    const expected = c.expected as unknown as {
      edits: unknown[]
      kept: string[][]
      data?: Data | null
      objects?: unknown
      page?: unknown
      style?: Data | null
      new_style?: boolean
    }
    const plan = journalStylePlan(renderable)!
    expect(json(plan.edits)).toEqual(expected.edits)
    expect(plan.kept.map((k) => [k.panel, k.gid, k.prop])).toEqual(expected.kept.filter((k) => k[2] !== 'fontfamily'))
    const before = json(useDocumentStore.getState().doc)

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
    if (expected.style) {
      const { id, ...style } = doc.style as unknown as Data & { id: string }
      expect(style).toEqual(expected.style)
      expect(useProfileStore.getState().styles.find((r) => r.id === id)!.data).toEqual(expected.data)
    } else {
      expect(doc.style).toBeUndefined()
    }
    if (!expected.new_style) expect(useProfileStore.getState().styles).toHaveLength(c.records.length)

    // 重渲染回来（override 写过的读回写下的值）再判一次：都符合，按钮不再出现
    for (const o of useDocumentStore.getState().doc.objects) {
      if (o.type === 'panel' && manifests[o.id]) seedExactRender(o as PanelObject, rendered(manifests[o.id], o as PanelObject))
    }
    expect(json(journalStylePlan(renderable)!.edits)).toEqual([])

    // 一次撤销：画布内容整个回来
    useDocumentStore.getState().undo()
    const undone = json(useDocumentStore.getState().doc)
    expect(undone.objects).toEqual(before.objects)
    expect(undone.page).toEqual(before.page)
    // 改了已有样式的那一次：撤销不推回库，画布脱离样式（ADR 0081 §十二，既有行为）
    const edited = before.style && !before.style.detached && expected.new_style
    expect(undone.style).toEqual(edited ? { ...before.style, detached: true } : before.style)
  })
})

/**
 * 调整之后再发生事（Desk 卡 c-485b067c20 的场景）：逐处写下的值在跟随着样式的画布上算样式写的
 * （ADR 0081 §十三），之后照跟随的老规矩走；没跟随的画布上就是普通 override。
 */
describe('按期刊调整之后', () => {
  const base = vectors.cases.find((c) => c.name.startsWith('跟随着合要求的样式'))!
  const manifest = (base.manifests as unknown as Record<string, Manifest>).a
  const sizes = () => {
    const panel = useDocumentStore.getState().doc.objects.find((o) => o.id === 'a') as PanelObject
    return Object.fromEntries(panel.overrides.filter((p) => p.prop === 'fontsize').map((p) => [p.gid, p.value]))
  }

  async function adjusted(follow: boolean, extra: { id: string; display_name: string; data: Data }[] = []) {
    await useDocumentStore.getState().switchDocument(emptyProject(), `d_after_blank_${Math.random()}`)
    resetStyleBindingSession()
    useRenderStore.getState().clear()
    fakeLibrary([...(json(base.records) as never as { id: string; display_name: string; data: Data }[]), ...extra])
    const stop = startStyleBindingSync()
    const project = emptyProject()
    Object.assign(project.canvases[0], json(base.canvas), { id: project.canvases[0].id })
    if (!follow) delete (project.canvases[0] as { style?: unknown }).style
    await useDocumentStore.getState().switchDocument(project, `d_after_${Math.random()}`)
    const panel = () => useDocumentStore.getState().doc.objects.find((o) => o.id === 'a') as PanelObject
    seedExactRender(panel(), manifest)
    expect(await adjustStyleToJournal(['Arial'])).toBe(true)
    expect(sizes()).toEqual({ 'axes_0.text_0': 7, 'axes_0.text_2': 9 })
    seedExactRender(panel(), rendered(manifest, panel()))
    return { stop, panel }
  }

  it('样式之后改了这一项：逐处的值跟着样式走', async () => {
    const { stop } = await adjusted(true)
    await editBoundStyle({ kind: 'element', role: 'text', prop: 'fontsize', value: 11 })
    expect(sizes()).toEqual({ 'axes_0.text_0': 11, 'axes_0.text_1': 11, 'axes_0.text_2': 11 })
    stop()
  })

  it('换一套样式：按新样式写', async () => {
    const other = { id: 's4', display_name: '另一套', data: { element: { text: { fontsize: 8.5 } }, pt_basis: 'page' } }
    const { stop } = await adjusted(true, [other])
    bindCanvasStyle('s4')
    expect(sizes()).toEqual({ 'axes_0.text_0': 8.5, 'axes_0.text_1': 8.5, 'axes_0.text_2': 8.5 })
    stop()
  })

  it('脱离样式：写下的值原样留着，仍然都合要求', async () => {
    const { stop } = await adjusted(true)
    bindCanvasStyle(null)
    expect(sizes()).toEqual({ 'axes_0.text_0': 7, 'axes_0.text_2': 9 })
    expect(journalStylePlan(['Arial'])!.edits).toEqual([])
    stop()
  })

  it.each([true, false])('之后新加进画布的图（跟随样式=%s）：不替它按期刊改，只照样式；不合要求就再提示', async (follow) => {
    const { stop, panel } = await adjusted(follow)
    const added = { ...json(panel()), id: 'n', fileId: 'Fig_n', overrides: [] }
    useDocumentStore.getState().commit({ key: 'history.addPanel', ns: 'workspace' } as never, (d) => {
      d.objects.push(added)
    })
    const n = () => useDocumentStore.getState().doc.objects.find((o) => o.id === 'n') as PanelObject
    seedExactRender(n(), manifest)
    await new Promise((r) => setTimeout(r, 0))
    // 合要求的样式只写了刻度字号，这张图没有刻度：两种情况下都没有写 text 的字号
    expect(n().overrides.filter((p) => p.prop === 'fontsize')).toEqual([])
    expect(journalStylePlan(['Arial'])!.edits.length).toBeGreaterThan(0)
    stop()
  })
})
