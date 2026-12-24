import { act } from 'react'
import * as scheduler from '@/store/renderScheduler'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Manifest } from '@/lib/api'
import { setLocale } from '@/i18n'
import { useKeyboard } from '@/hooks/useKeyboard'
import { userEditCount } from '@/lib/overrideCounts'
import { openTimeline } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useTimelineStore } from '@/store/timelineStore'
import { isTimelineOpen, useUiStore } from '@/store/uiStore'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject, type PanelOverride } from '@/types/document'
import { engineLabel } from '../inspector/roles/registry'
import { TooltipProvider } from '../ui/Tooltip'
import { sampleValues } from '../inspector/pendingGlyph'
import { editGroups, editValue } from './editListModel'
import { TimelineTab } from './TimelineTab'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const TITLE = 'axes_0.title'
const LINE = 'axes_0.lines_0'
const COPY = 'axes_0.copy_abcd1234'

// 摆放缩到一半：页面上的 pt = 脚本 pt × 0.5
const panelOf = (id: string, overrides: PanelOverride[]): PanelObject =>
  ({
    id, type: 'panel', fileId: `${id}.pdf`, fileKind: 'pdf', script: 'a.py',
    x: 0, y: 0, w: 40, h: 30, nativeW: 80, nativeH: 60, overrides,
  }) as PanelObject

const field = (prop: string, type: string, value: unknown, value_original?: unknown) => ({
  prop, type, value, ...(value_original === undefined ? {} : { value_original }),
})
const manifest = {
  stem: 'a', size_mm: [80, 60],
  elements: [
    { gid: 'figure', role: 'figure', label: '整张图', bbox: [0, 0, 1, 1], draggable: false, editable: [] },
    { gid: TITLE, role: 'title', label: '标题 “Rate”', bbox: [0.1, 0, 0.8, 0.1], draggable: true,
      editable: [field('fontsize', 'number', 12, 10), field('weight', 'enum', 'bold', 'normal')] },
    { gid: LINE, role: 'line', label: '曲线 “A”', bbox: [0.1, 0.1, 0.8, 0.8], draggable: false,
      editable: [field('color', 'color', '#ff0000', '#0000ff')] },
  ],
} as unknown as Manifest

const edits: PanelOverride[] = [
  { gid: TITLE, prop: 'fontsize', value: 11 },
  { gid: LINE, prop: 'color', value: '#ff0000' },
  { gid: 'figure', prop: 'text_box_centering', value: 'glyph' },
  { gid: TITLE, prop: 'fontsize', value: 12 },
  { gid: TITLE, prop: 'weight', value: 'bold' },
]

describe('editGroups', () => {
  it('按元素分组、最近动过的在前；pt 按页面算，重复的只列生效那条，记号不列', () => {
    const p = panelOf('p1', edits)
    const groups = editGroups(p, manifest)
    expect(groups.map((g) => [g.gid, g.rows.map((r) => r.prop)])).toEqual([
      [TITLE, ['fontsize', 'weight']],
      [LINE, ['color']],
    ])
    expect(groups[0].rows[0]).toMatchObject({ before: { text: '5 pt' }, after: { text: '6 pt' } })
    expect(groups[1].rows[0]).toMatchObject({ before: { color: '#0000ff' }, after: { color: '#ff0000' } })
    // 与「N 项已修改」同一批：去掉那条被遮住的重复项，数目相同
    expect(groups.flatMap((g) => g.rows)).toHaveLength(userEditCount(edits) - 1)
  })

  it('枚举说属性面板上的那个名字，不露引擎原值', () => {
    expect(editValue('weight', 'bold')?.text).not.toBe('bold')
    expect(editValue('fontfamily', ['Arial', 'sans-serif'])?.text).toBe('Arial')
  })

  it('标题被引擎截断、又带公式：补全再换成可读文本；none 说「无」', () => {
    const text = 'Yield (mg $\\mathrm{L^{-1}}$)'
    const m = { ...manifest, elements: [{ gid: TITLE, role: 'ylabel', label: 'Y 轴 “Yield (mg $\\mathr…”', bbox: [0, 0, 1, 1], draggable: true,
      editable: [field('text', 'text', text), field('fontsize', 'number', 9, 8)] }] } as unknown as Manifest
    const [g] = editGroups(panelOf('p1', [{ gid: TITLE, prop: 'fontsize', value: 9 }]), m)
    expect(engineLabel(g.label!)).toBe('Y 轴 “Yield (mg L⁻¹)”')
    expect(editValue('text', text)?.text).toBe('「Yield (mg L⁻¹)」')
    expect(editValue('edgecolor', 'none')?.text).toBe('无')
  })

  it('单根柱子并进它的系列一组，各自仍能单独撤回；样张取每根柱子的颜色', () => {
    const S = 'axes_0.barseries_0'
    const bar = (k: number, c: string) => ({ gid: `${S}.bar_${k}`, role: 'bar', label: `柱 ${k + 1}`, bbox: [0, 0, 1, 1], draggable: false, editable: [field('facecolor', 'color', c)] })
    const m = { ...manifest, elements: [
      { gid: S, role: 'bar_series', label: '柱形系列 1', bbox: [0, 0, 1, 1], draggable: false, editable: [field('linewidth', 'number', 1)] }, bar(0, '#111111'), bar(1, '#222222'),
    ] } as unknown as Manifest
    const groups = editGroups(panelOf('p1', [0, 1].map((k) => ({ gid: `${S}.bar_${k}`, prop: 'facecolor', value: '#333333' }))), m)
    expect(groups).toMatchObject([{ gid: S, label: '柱形系列 1', rows: [
      { part: '柱 1', targets: [{ gid: `${S}.bar_0`, prop: 'facecolor' }] },
      { part: '柱 2', targets: [{ gid: `${S}.bar_1`, prop: 'facecolor' }] },
    ] }])
    expect(sampleValues(S, m)('facecolor')).toEqual(['#111111', '#222222'])
    expect(sampleValues(S, m)('linewidth')).toBe(1)
  })

  it('没有渲染结果时照样列出；元素没了单列一组且不给名字', () => {
    const lost = [{ gid: 'axes_0.lines_9', prop: 'color', value: '#111111' }]
    expect(editGroups(panelOf('p1', lost), null)).toMatchObject([{ gone: false, rows: [{ prop: 'color' }] }])
    const [g] = editGroups(panelOf('p1', lost), manifest)
    expect(g.gone).toBe(true)
    expect(g.label).toBeUndefined()
    // 引擎说「在、只是没列」的不算找不到
    const listed = { ...manifest, unlisted_override_gids: ['axes_0.lines_9'] } as Manifest
    expect(editGroups(panelOf('p1', lost), listed)[0].gone).toBe(false)
  })

  it('图内副本：撤回副本连同它身上的样式一起清', () => {
    const p = panelOf('p1', [
      { gid: COPY, prop: 'copy_of', value: { src: 'axes_0.texts_0', text: 'x', at: [0, 0] } },
      { gid: COPY, prop: 'color', value: '#111111' },
    ])
    const rows = editGroups(p, null)[0].rows
    expect(rows[0]).toMatchObject({ copy: true, targets: [{ prop: 'copy_of' }, { prop: 'color' }] })
    expect(rows[1].targets).toEqual([{ gid: COPY, prop: 'color' }])
  })
})

describe('时间线页签的「修改」视图', () => {
  let host: HTMLDivElement
  let root: Root
  const q = (sel: string) => [...host.querySelectorAll<HTMLElement>(sel)]
  const live = (id: string) => useDocumentStore.getState().doc.objects.find((o) => o.id === id) as PanelObject

  beforeEach(async () => {
    localStorage.clear()
    useRenderStore.getState().clear()
    await useDocumentStore.getState().switchDocument(emptyProject(), 'edit-list-test')
    const a = panelOf('p1', edits)
    const b = panelOf('p2', [])
    useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [a, b] } }))
    seedExactRender(a, manifest)
    useUiStore.setState({ layout: 'wide', rightOpen: true, rightTab: 'timeline', elementPanelId: null, selectedGids: [] })
    useTimelineStore.setState({ view: 'edits' })
    useSelectionStore.getState().set(['p1'])
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => root.render(<TooltipProvider><TimelineTab /></TooltipProvider>))
  })
  afterEach(() => {
    act(() => root.unmount())
    host.remove()
    useTimelineStore.setState({ view: 'versions' })
  })

  const expand = (gid: string) => act(async () => q(`[data-edit-group="${gid}"] [data-edit-card]`)[0].click())

  it('多项的卡默认收起、同时只展开一张；只改一项的直接写在卡上', async () => {
    expect(q(`[data-edit-group="${LINE}"] [data-edit-undo]`)).toHaveLength(1)
    expect(q(`[data-edit-group="${TITLE}"] [data-edit-undo]`)).toHaveLength(0)
    await expand(TITLE)
    expect(q(`[data-edit-group="${TITLE}"] [data-edit-undo]`)).toHaveLength(2)
    expect(useUiStore.getState().selectedGids).toEqual([TITLE])
    await expand(TITLE)
    expect(q(`[data-edit-group="${TITLE}"] [data-edit-undo]`)).toHaveLength(0)
  })

  it('撤回一处只清那一处，⌘Z 一次放回来', async () => {
    await expand(TITLE)
    const past = useDocumentStore.getState().past.length
    await act(async () => q(`[data-edit-group="${TITLE}"] [data-edit-row="fontsize"] [data-edit-undo]`)[0].click())
    expect(live('p1').overrides.map((o) => `${o.gid}.${o.prop}`)).toEqual([
      `${LINE}.color`, 'figure.text_box_centering', `${TITLE}.weight`,
    ])
    expect(useDocumentStore.getState().past.length).toBe(past + 1)
    await act(async () => useDocumentStore.getState().undo())
    expect(live('p1').overrides).toEqual(edits)
  })

  it('换到没改过的图说「没有修改」，没选图说先选一张；点元素名定位过去', async () => {
    await act(async () => q(`[data-edit-group="${LINE}"] button`)[0].click())
    expect(useUiStore.getState().elementPanelId).toBe('p1')
    expect(useUiStore.getState().selectedGids).toEqual([LINE])
    await act(async () => { useUiStore.getState().setElementPanel(null); useSelectionStore.getState().set(['p2']) })
    expect(q('[data-edit-row]')).toHaveLength(0)
    const empty = q('[data-edit-list-empty]')[0].textContent
    await act(async () => useSelectionStore.getState().clear())
    expect(q('[data-edit-list-empty]')[0].textContent).not.toBe(empty)
  })

  it('没渲染过的图不自动跑脚本，由用户点「加载」；渲染失败时照样能逐处撤回', async () => {
    const spy = vi.spyOn(scheduler, 'requestRender')
    const p = panelOf('p3', edits)
    await act(async () => {
      useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects: [p] } }))
      useSelectionStore.getState().set(['p3'])
    })
    expect(q('[data-edit-list-load] button')).toHaveLength(1)
    expect(q('[data-edit-row]')).toHaveLength(0)
    expect(spy).not.toHaveBeenCalled()
    await act(async () => useRenderStore.getState().patch(renderKeyOf(p), { fileId: p.fileId, status: 'error' }))
    expect(q('[data-edit-group]')).toHaveLength(2)
    await act(async () => q('[data-edit-row="color"] [data-edit-undo]')[0].click())
    expect(live('p3').overrides.some((o) => o.prop === 'color')).toBe(false)
    spy.mockRestore()
  })

  it('元素名跟着界面语言走（引擎发的是中文）', async () => {
    expect(q(`[data-edit-group="${TITLE}"] .font-medium`)[0].textContent).toBe('标题 “Rate”')
    await act(async () => { await setLocale('en-US') })
    expect(q(`[data-edit-group="${TITLE}"] .font-medium`)[0].textContent).toBe('Title “Rate”')
    await act(async () => { await setLocale('zh-CN') })
  })

  it('颜色写出色号；展开后每一行都有改前 → 改后', async () => {
    const row = q(`[data-edit-group="${LINE}"] [data-edit-row="color"]`)[0]
    expect(row.textContent).toContain('#0000FF')
    expect(row.textContent).toContain('#FF0000')
    await expand(TITLE)
    expect(q('[data-edit-arrow]').map((a) => a.textContent)).toEqual(['→', '→'])
  })

  it('Esc 退出图内编辑时留在「修改」；「版本」照旧由 Esc 关掉', async () => {
    const Keys = () => { useKeyboard(); return null }
    const el = document.createElement('div')
    const keys = createRoot(el)
    const esc = () => act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })) })
    await act(async () => keys.render(<Keys />))
    await act(async () => useUiStore.setState({ elementPanelId: 'p1', selectedGids: [] }))
    await esc()
    expect(useUiStore.getState().elementPanelId).toBeNull()
    expect(useUiStore.getState().rightTab).toBe('timeline')
    useTimelineStore.setState({ view: 'versions' })
    await esc()
    expect(isTimelineOpen(useUiStore.getState())).toBe(false)
    act(() => keys.unmount())
  })

  it('从菜单 / 快捷键打开时间线回到「版本」', async () => {
    expect(q('[data-timeline-view="edits"]')).toHaveLength(1)
    await act(async () => openTimeline())
    expect(q('[data-timeline-view="versions"]')).toHaveLength(1)
    expect(q('[data-timeline-panel]')).toHaveLength(1)
  })
})
