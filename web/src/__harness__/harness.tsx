/* 前后对照的临时外壳：挂真实组件。不进提交。场景由 ?s= 选，主题 ?theme=dark */
import '@/index.css'
import '@/i18n'
import { useEffect } from 'react'
import { createRoot } from 'react-dom/client'

import { literal } from '@/i18n'
import { applyTheme } from '@/lib/theme'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { Inspector } from '@/components/inspector/Inspector'
import { LeftPanel } from '@/components/left/LeftPanel'
import { ExportDialog } from '@/components/ExportDialog'
import { SettingsDialog } from '@/components/SettingsDialog'
import { ForeignScriptCard } from '@/components/PreparationCard'
import { DataDraft } from '@/components/datastudio/DataDraft'
import { setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'
import { renderKey, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useAssetStore } from '@/store/assetStore'
import { useProjectStore } from '@/store/projectStore'
import { useProfileStore } from '@/store/profileStore'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useWorkspaceStore } from '@/store/workspace'
import { useConvertStore } from '@/store/convertStore'
import { useForeignScriptStore } from '@/store/foreignScriptStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { prepareKey, usePrepareStore } from '@/store/dataPrepareStore'
import { bindCanvasStyle } from '@/store/styleBinding'
import { showHint } from '@/lib/onboarding/hints'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { seedExactRender } from '@/test/renderFixtures'
import { oldProject } from '@/test/oldProject'
import { emptyProject, type PanelObject } from '@/types/document'

const params = new URLSearchParams(location.search)
const scene = params.get('s') ?? '01'
const s = () => useDocumentStore.getState()

const f = (prop: string, type: string, value: unknown, extra = {}) => ({ prop, type, value, ...extra })
const textFields = (text: string, size: number) => [
  f('text', 'text', text),
  f('fontsize', 'number', size, { min: 3, max: 36, step: 0.5, unit: 'pt' }),
  f('color', 'color', '#000000'),
  f('weight', 'enum', 'normal', { options: ['normal', 'bold'] }),
  f('style', 'enum', 'normal', { options: ['normal', 'italic'] }),
  f('fontfamily', 'enum', 'serif', { options: ['serif', 'sans-serif', 'monospace'] }),
  f('rotation', 'number', 0, { min: -180, max: 180, step: 5, unit: '°' }),
  f('alpha', 'number', 1, { min: 0, max: 1, step: 0.05 }),
  f('visible', 'bool', true),
]
const el = (gid: string, role: string, label: string, bbox: number[], editable: unknown[], extra = {}) => ({ gid, role, label, bbox, editable, draggable: false, ...extra })

const panelOf = (over: Partial<PanelObject> = {}): PanelObject =>
  ({ id: 'p1', type: 'panel', x: 10, y: 10, w: 80, h: 60, fileId: 'Fig1.pdf', fileKind: 'pdf', name: 'Fig1', nativeW: 80, nativeH: 60, script: 'fig1.py', overrides: [], ...over }) as PanelObject

async function doc(objects: PanelObject[], page = { w: 180, h: 120 }, base: () => ReturnType<typeof emptyProject> = emptyProject) {
  await s().switchDocument(base(), 'd_shot')
  s().commit(literal('准备'), (d) => {
    d.page = page
    d.objects = objects.map((o) => ({ ...o }))
  })
  useAssetStore.setState({ byId: Object.fromEntries(objects.map((o) => [o.fileId, { id: o.fileId, mtime: 1, kind: 'pdf' }])) } as never)
}

/* ---- 右栏：元素页 ---- */
async function elements() {
  const els = [
    el('axes_0.title', 'title', '标题 “Reaction kinetics”', [0.2, 0.02, 0.5, 0.08], textFields('Reaction kinetics', 11), { draggable: true, anchor: [0.45, 0.06], drag_prop: 'pos_frac' }),
    el('axes_0.xaxis.label', 'axis_label', 'X 轴 “Reaction time”', [0.3, 0.9, 0.4, 0.06], textFields('Reaction time', 9), { draggable: true, anchor: [0.5, 0.93], drag_prop: 'pos_frac' }),
    el('axes_0.yaxis.label', 'axis_label', 'Y 轴 “Conversion”', [0.02, 0.3, 0.06, 0.4], textFields('Conversion', 9), { draggable: true, anchor: [0.05, 0.5], drag_prop: 'pos_frac' }),
  ]
  const p = panelOf()
  await doc([p])
  seedExactRender(p, { stem: 'Fig1', size_mm: [80, 60], elements: els } as never)
  useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
  useSelectionStore.getState().set(['p1'])
  useUiStore.setState({ elementPanelId: 'p1', selectedGids: els.map((e) => e.gid), rightTab: 'properties', rightOpen: true })
}

async function runtime() {
  const p = panelOf({ fileId: 'runtime:show.py#show', fileKind: 'runtime', name: 'show', script: 'show.py', source: { script: 'show.py', entry: '__main__', stem: 'show', captureSource: 'pyplot', fingerprint: 'sha256:x', sizeMm: [80, 60] } } as never)
  await doc([p])
  seedExactRender(p, { stem: 'show', size_mm: [80, 60], elements: [] } as never)
  useInspectorPrefs.getState().setAdvancedOpen('panel', true)
  useSelectionStore.getState().set(['p1'])
  useUiStore.setState({ rightTab: 'properties', rightOpen: true })
}

async function group() {
  const POS: Record<string, number[]> = { axes_0: [0.05, 0.15, 0.25, 0.7], axes_1: [0.38, 0.15, 0.2, 0.7], axes_2: [0.62, 0.15, 0.2, 0.7], axes_3: [0.85, 0.15, 0.03, 0.7] }
  const G = 'group:axes_3'
  const ax = (gid: string, label: string, extra = {}) => el(gid, 'axes', label, POS[gid]!, [f('position', 'rect', POS[gid])], { resizable: true, ...extra })
  const manifest = {
    stem: 'Fig1', size_mm: [100, 80],
    elements: [
      el('figure', 'figure', '整张图', [0, 0, 1, 1], []),
      ax('axes_0', '子图 1'),
      ax('axes_1', '子图 2', { parent_gid: G }),
      el('axes_1.images_0', 'image', '热图', POS.axes_1!, [], { resizable: true, geom_gid: 'axes_1' }),
      ax('axes_2', '子图 3', { parent_gid: G }),
      ax('axes_3', '色条轴', { parent_gid: G, is_colorbar: true, colorbar_gid: 'axes_3.colorbar' }),
      el('axes_3.colorbar', 'colorbar', '色条', POS.axes_3!, [], { resizable: true, geom_gid: 'axes_3', host_gid: 'axes_1', owner_gids: ['axes_1', 'axes_2'], mappable_gid: 'axes_1.images_0' }),
    ],
    groups: [{ gid: G, kind: 'shared_colorbar', members: ['axes_1', 'axes_2', 'axes_3'], subplot_gids: ['axes_1', 'axes_2'], colorbar_gid: 'axes_3.colorbar', mappable_gid: 'axes_1.images_0', bbox: [0.38, 0.15, 0.5, 0.7], resizable: true }],
  }
  const p = panelOf({ w: 100, h: 80, nativeW: 100, nativeH: 80 })
  await doc([p])
  seedExactRender(p, manifest as never)
  useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
  useSelectionStore.getState().set(['p1'])
  useUiStore.setState({ elementPanelId: 'p1', selectedGids: [G], rightTab: 'properties', rightOpen: true })
}

async function pageHint() {
  await doc([panelOf(), panelOf({ id: 'p2', fileId: 'Fig2.pdf', name: 'Fig2', x: 95 })])
  useUiStore.setState({ rightTab: 'properties', rightOpen: true })
  showHint('layout_page_bounds')
}

/* ---- 左栏：样式 / 配色 ---- */
const styleRecord = { id: 's1', kind: 'style', schema_version: 1, revision: 1, display_name: '投稿用', name_key: '', version: '', created_at: 0, updated_at: 0, built_in: false, read_only: false, is_default: false, derived_from: '', warnings: [], data: { element: { title: { fontsize: 12 }, axis_label: { fontsize: 9 } }, background: '#ffffff', pt_basis: 'page' } }
let lid = 0
const lineEl = (gid: string, label: string) => ({ gid, role: 'line', label: gid, identity: `l1:${(++lid % 3).toString(16).padStart(16, '0')}`, bbox: [0, 0, 1, 1], draggable: false, editable: [f('color', 'color', '#1f77b4'), f('label', 'text', label)] })
async function styles(detached: boolean, vision?: string) {
  const a = panelOf({ id: 'A', fileId: 'A.pdf', name: 'A' })
  const b = panelOf({ id: 'B', fileId: 'B.pdf', name: 'B', x: 95 })
  await doc([a, b], { w: 180, h: 120 }, oldProject)
  for (const p of [a, b]) {
    const ids = ['Control', 'Drug A']
    seedExactRender(p, { stem: 'f', size_mm: [80, 60], elements: [el('axes_0', 'axes', 'ax', [0, 0, 1, 1], []), el('axes_0.title', 'title', 'title', [0, 0, 1, 0.1], textFields('t', 11)), ...ids.map((l, i) => ({ ...lineEl(`axes_0.lines_${i}`, l), identity: `l1:${String(i).repeat(16)}` }))] } as never)
  }
  useProfileStore.setState({ styles: [styleRecord], loaded: true, error: null } as never)
  useSelectionStore.getState().clear()
  useUiStore.setState({ leftTab: 'style', leftOpen: true, layout: 'wide' } as never)
  if (detached) {
    bindCanvasStyle('s1')
    s().commit(literal('脱离'), (d) => void (d.style!.detached = true))
  }
  if (vision) {
    const m = await import('@/store/cvdPreviewStore')
    m.useCvdPreviewStore.setState({ vision } as never)
  }
}

async function canvasPage(mode: 'plain' | 'chosen' | 'bound') {
  const mk = (gid: string, label: string, color: string, n: number) => ({ gid, role: 'line', label: gid, identity: `l1:${String(n).repeat(16)}`, bbox: [0, 0, 1, 1], draggable: false, editable: [f('color', 'color', color), f('label', 'text', label)] })
  const defs: [string, [string, string, number][]][] = [
    ['A', [['Catalyst', '#c0392b', 1], ['Blank', '#7f8c8d', 2]]],
    ['B', [['Catalyst', '#1f77b4', 1], ['Blank', '#7f8c8d', 2], ['Inhibitor', '#2a9d8f', 5]]],
    ['C', [['Linear fit', '#222222', 3], ['Observed', '#e9a23b', 4]]],
  ]
  const ps = defs.map(([id], i) => panelOf({ id, fileId: id + '.pdf', name: id, x: 4 + i * 60, w: 55, h: 42, overrides: [{ gid: 'axes_0.title', prop: 'fontsize', value: 9 }] }))
  await doc(ps, { w: 180, h: 120 }, oldProject)
  defs.forEach(([, ls], i) => seedExactRender(ps[i], { stem: 'f', size_mm: [80, 60], elements: [el('axes_0', 'axes', 'ax', [0, 0, 1, 1], []), el('axes_0.title', 'title', 'title', [0, 0, 1, 0.1], textFields('t', 11)), ...ls.map(([l, c, n], k) => mk(`axes_0.lines_${k}`, l, c, n))] } as never))
  useProfileStore.setState({ styles: [styleRecord], loaded: true, error: null } as never)
  useSelectionStore.getState().clear()
  useUiStore.setState({ leftTab: 'style', leftOpen: true, layout: 'wide' } as never)
  if (mode !== 'plain') {
    const m = await import('@/store/paletteActions')
    m.applyPaletteScheme('crameri.batlowS', [])
    defs.forEach(([, ls], i) => { const p = s().doc.objects.find((o) => o.id === ps[i].id) as never; seedExactRender(p, { stem: 'f', size_mm: [80, 60], elements: [el('axes_0', 'axes', 'ax', [0, 0, 1, 1], []), el('axes_0.title', 'title', 'title', [0, 0, 1, 0.1], textFields('t', 11)), ...ls.map(([l, c, n], k) => mk(`axes_0.lines_${k}`, l, c, n))] } as never) })
  }
  if (mode === 'bound') bindCanvasStyle('s1')
}

/* ---- 导出 ---- */
async function exportDialog() {
  const manifest = { stem: 'Fig1', size_mm: [80, 60], elements: [el('axes_0.xticks', 'ticks', 'x 刻度', [0.1, 0.9, 0.8, 0.05], [f('fontsize', 'number', 9), f('direction', 'enum', 'in')])] }
  const a = panelOf({ w: 65, h: 50, nativeW: 65, nativeH: 50, x: 4, y: 4, script: undefined })
  const b = panelOf({ id: 'p2', fileId: 'Fig2.pdf', name: 'Fig2', w: 65, h: 50, nativeW: 65, nativeH: 50, x: 80, y: 4, script: undefined })
  await doc([a, b], { w: 150, h: 112.5 }, oldProject)
  const k1 = renderKey('Fig1.pdf', [])
  const k2 = renderKey('Fig2.pdf', [])
  const entry = (fileId: string) => ({ fileId, rev: 1, manifest: { ...manifest, size_mm: [65, 50] }, svg: null, status: 'ready', error: null, code: '', module: '', traceback: '', warnings: [], timings: {}, stale: false, lastPatches: '[]', wantPatches: '[]', previewDpi: null })
  useAssetStore.setState({ byId: { 'Fig1.pdf': { id: 'Fig1.pdf', kind: 'pdf', mtime: 1 }, 'Fig2.pdf': { id: 'Fig2.pdf', kind: 'pdf', mtime: 1 } } } as never)
  useRenderStore.setState({ byKey: { [k1]: entry('Fig1.pdf'), [k2]: entry('Fig2.pdf') } as never, latest: { 'Fig1.pdf': k1, 'Fig2.pdf': k2 }, tracked: {}, building: {} })
  useSelectionStore.getState().set([])
  useUiStore.getState().setExportOpen(true)
}

async function exportScript() {
  const p = panelOf({ w: 80, h: 60 })
  await doc([p], { w: 180, h: 120 }, oldProject)
  useAssetStore.setState({ byId: { 'Fig1.pdf': { id: 'Fig1.pdf', kind: 'pdf', mtime: 1, script: 'fig1.py' } } } as never)
  seedExactRender(p, { stem: 'Fig1', size_mm: [80, 60], elements: [] } as never)
  useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
  useUiStore.getState().setExportOpen(true)
}

/* ---- 设置 / 时间线 ---- */
async function settings() {
  await doc([panelOf()])
  useProjectStore.setState({ phase: 'open' } as never)
  useUiStore.getState().setSettingsOpen(true, 'spec')
}
async function timeline() {
  await doc([panelOf()])
  useUiStore.setState({ rightTab: 'timeline', rightOpen: true })
}

/* ---- 转换候选 ---- */
async function convert() {
  const status = {
    session: 'sid-r', state: 'ready', script: 'fig.R', target_name: 'fig_matplotlib.py', library: null, source_language: 'r', has_preview: true,
    comparison: { original: { path: 'fig.pdf' }, candidate: { figures: 1, width_mm: 80, height_mm: 60 }, aspect_delta: null, pixel_diff: null, reference: null, verification: 'unknown', output_evidence: { source_references: ['input.csv', 'report.xlsx'], source_truncated: false, write_attempts: ['report.xlsx'], attempts_truncated: false, completeness: 'unknown' } },
  }
  useForeignScriptStore.getState().setOffer({ script: 'fig.R', language: 'r' })
  useConvertStore.setState({ entries: { 'fig.R': { phase: 'ready', session: 'sid-r', error: null, reason: null, status, adopted: null, library: null, sourceLanguage: 'r', path: null, detail: null, card: null, envBase: null } } } as never)
  useUiStore.setState({ guideCard: 'open' } as never)
}

/* ---- 数据页 ---- */
async function data(kind: 'thinking' | 'scripting') {
  const candidates = candidatesFromResponse([{ id: 'c0', title_code: 'line_points', why_code: 'line_points', recommended: true, unplotted: { count: 0, code: null }, thumbnail_url: '/t/c0', thumbnail_status: 'pending' as const }], 'pa')
  useDataFigureStore.setState({ selected: { path: 'data/film.csv', sheet: null }, group: null, draftOpen: true, draftActive: true, drawingId: null, phase: 'ready', session: 'S', bindingCaptured: true, candidates, thumbs: { c0: 'ready' }, understanding: kind === 'thinking' } as never)
  if (kind === 'scripting')
    usePrepareStore.setState({ sessions: { [prepareKey('data/film.csv', 'pa')]: { sid: 's', path: 'data/film.csv', pj: 'pa', epoch: 0, state: 'running', round: 1, phase: 'reading', reason: '', lastRound: null, result: null, question: false, serverRev: 0, rev: 0, items: [], pending: null, auto: true } } } as never)
}

const SCENES: Record<string, { seed: () => Promise<void>; view: () => React.ReactNode }> = {
  plain: { seed: () => canvasPage('plain'), view: () => <LeftPanel /> },
  chosen: { seed: () => canvasPage('chosen'), view: () => <LeftPanel /> },
  bound: { seed: () => canvasPage('bound'), view: () => <LeftPanel /> },
  '01': { seed: elements, view: () => <Inspector /> },
  '02': { seed: runtime, view: () => <Inspector /> },
  '03': { seed: group, view: () => <Inspector /> },
  '06': { seed: exportDialog, view: () => <ExportDialog /> },
  '07': { seed: exportScript, view: () => <ExportDialog /> },
  '09': { seed: pageHint, view: () => <Inspector /> },
  '10': { seed: () => styles(true), view: () => <LeftPanel /> },
  '11': { seed: () => styles(false), view: () => <LeftPanel /> },
  '12': { seed: () => styles(false, 'deuteranomaly'), view: () => <LeftPanel /> },
  '20': { seed: settings, view: () => <SettingsDialog /> },
  '23': { seed: timeline, view: () => <Inspector /> },
  '27': { seed: () => data('thinking'), view: () => <DataDraft /> },
  '28': { seed: () => data('scripting'), view: () => <DataDraft /> },
  '30': { seed: convert, view: () => <ForeignScriptCard /> },
}

function App() {
  const def = SCENES[scene]!
  const inRow = ['01', '02', '03', '09', '23'].includes(scene)
  useEffect(() => void ((window as never as { __ready: boolean }).__ready = true), [])
  return (
    <TooltipProvider>
      <div className="relative flex h-screen overflow-hidden bg-bg text-ink">
        {inRow && <div className="flex-1" />}
        {def.view()}
      </div>
    </TooltipProvider>
  )
}

;(async () => {
  useUiStore.setState({ layout: 'wide' } as never)
  applyTheme(params.get('theme') === 'dark' ? 'dark' : 'light')
  setCurrentProjectId('pa')
  useProjectStore.setState({ project: { id: 'pa', figures_dir: '/Users/demo/kinetics', name: 'kinetics' } } as never)
  try {
    await SCENES[scene]!.seed()
  } catch (e) {
    console.error('seed', String((e as Error).stack))
  }
  createRoot(document.getElementById('root')!).render(<App />)
})()
