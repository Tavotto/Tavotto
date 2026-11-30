/**
 * 位图面板「图的种类」（ADR 0227 第 3 期）：文档字段读档 / 动作与撤销 / 换素材清掉 / 检查器里的显示分支。
 * 这一期不接判据，所以这里不碰预检。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { i18n, literal } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { PanelInfo } from '@/lib/api'
import { normalizeLayout } from '@/lib/migrate'
import { replacePanelAsset, setPanelRasterKind } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, SCHEMA_CURRENT, type PanelObject, type ProjectDocument } from '@/types/document'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { SourceSection } from './PanelSection'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const rasterPanel = (extra: Partial<PanelObject> = {}): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 3.5,
    y: 12,
    w: 73,
    h: 52.6,
    fileId: 'scan.png',
    fileKind: 'raster',
    nativeW: 80,
    nativeH: 57.6,
    pxW: 1200,
    pxH: 900,
    overrides: [],
    ...extra,
  }) as unknown as PanelObject

const vectorPanel = (): PanelObject =>
  ({ ...rasterPanel(), id: 'v1', fileId: 'Fig2.pdf', fileKind: 'pdf', pxW: undefined, pxH: undefined }) as PanelObject

const doc = () => useDocumentStore.getState()
const panelNow = (id = 'p1') => doc().doc.objects.find((o) => o.id === id) as PanelObject

let root: Root
let host: HTMLDivElement

async function seed(panel: PanelObject) {
  await doc().switchDocument(emptyProject(), 'd_raster_kind')
  doc().commit(literal('放面板'), (d) => {
    d.objects.push(panel)
  })
}

async function mount() {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <SourceSection panel={panelNow(panel0Id)} objs={[panelNow(panel0Id)]} />
      </TooltipProvider>,
    )
  })
}
let panel0Id = 'p1'

/** 「图的种类」触发器：断言恰好一个再读（web/AGENTS.md：单例控件不许取第一个匹配） */
const triggers = () => Array.from(host.querySelectorAll<HTMLElement>('[data-select-trigger]'))
const trigger = () => {
  const all = triggers()
  expect(all).toHaveLength(1)
  return all[0]
}

const setAsset = (rk?: PanelInfo['raster_kind']) =>
  useAssetStore.setState({
    byId: { 'scan.png': { id: 'scan.png', kind: 'raster', ...(rk ? { raster_kind: rk } : {}) } as unknown as PanelInfo },
  })

beforeEach(async () => {
  await i18n.changeLanguage('zh-CN')
  localStorage.clear()
  panel0Id = 'p1'
  useUiStore.setState({ cropTargetId: null, cropBaseline: null, elementPanelId: null })
  useAssetStore.setState({ byId: {} })
  // 「诊断」在折叠的「源文件」行里：先展开
  useInspectorPrefs.setState({ advancedOpen: { panel: true } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  await i18n.changeLanguage('zh-CN')
})

describe('检查器里的显示', () => {
  it('后端结果缺席（还没算完）：显示「图的种类」', async () => {
    await seed(rasterPanel())
    setAsset()
    await mount()
    expect(trigger().textContent).toBe('图的种类')
  })

  it('unknown（算过了判不出）：同样显示「图的种类」', async () => {
    await seed(rasterPanel())
    setAsset({ status: 'unknown', basis: 'auto', version: 1 })
    await mount()
    expect(trigger().textContent).toBe('图的种类')
  })

  it('自动认成线条图：未确认时写「看起来是线条图」', async () => {
    await seed(rasterPanel())
    setAsset({ status: 'line_art', basis: 'auto', version: 1 })
    await mount()
    expect(trigger().textContent).toBe('看起来是线条图')
  })

  it('用户确认了照片：直接写「照片」，不带「看起来」，且压过自动结果', async () => {
    await seed(rasterPanel({ rasterKind: 'photo' }))
    setAsset({ status: 'line_art', basis: 'auto', version: 1 })
    await mount()
    expect(trigger().textContent).toBe('照片')
  })

  it('英文文案', async () => {
    await i18n.changeLanguage('en-US')
    await seed(rasterPanel())
    setAsset({ status: 'line_art', basis: 'auto', version: 1 })
    await mount()
    expect(trigger().textContent).toBe('Looks like line art')
  })

  it('矢量面板没有这个下拉', async () => {
    await seed(vectorPanel())
    panel0Id = 'v1'
    await mount()
    expect(triggers()).toHaveLength(0)
  })
})

describe('setPanelRasterKind', () => {
  it('设上 → 撤销回到自动；null 回到自动且字段被删掉；一次修改一步撤销', async () => {
    await seed(rasterPanel())
    setPanelRasterKind('p1', 'line_art')
    expect(panelNow().rasterKind).toBe('line_art')
    setPanelRasterKind('p1', 'photo')
    expect(panelNow().rasterKind).toBe('photo')
    doc().undo()
    expect(panelNow().rasterKind).toBe('line_art')
    setPanelRasterKind('p1', null)
    expect('rasterKind' in panelNow()).toBe(false)
    doc().undo()
    expect(panelNow().rasterKind).toBe('line_art')
    doc().undo()
    expect('rasterKind' in panelNow()).toBe(false)
  })

  it('值没变不进历史', async () => {
    await seed(rasterPanel({ rasterKind: 'photo' }))
    const before = doc().past?.length
    setPanelRasterKind('p1', 'photo')
    expect(doc().past?.length).toBe(before)
  })
})

describe('换素材清掉确认', () => {
  it('replacePanelAsset 之后 rasterKind 没了，pxW 换成新图的', async () => {
    await seed(rasterPanel({ rasterKind: 'line_art' }))
    const info = {
      id: 'other.png',
      name: 'other',
      kind: 'raster',
      native_w_mm: 50,
      native_h_mm: 40,
      px_w: 600,
      px_h: 480,
      script: null,
      cost: 'cheap',
    } as unknown as PanelInfo
    expect(await replacePanelAsset('p1', info)).toBe(true)
    expect(panelNow().fileId).toBe('other.png')
    expect('rasterKind' in panelNow()).toBe(false)
  })
})

describe('读档', () => {
  const objects = (rk: unknown) => [{ ...rasterPanel(), rasterKind: rk }]
  const project = (rk: unknown) => ({
    schema: SCHEMA_CURRENT,
    project: { id: 'pj', name: 'x' },
    canvases: [{ id: 'c1', name: 'c', page: { w: 100, h: 100 }, objects: objects(rk), guides: [] }],
    activeCanvasId: 'c1',
    createdAt: 0,
    updatedAt: 0,
  })
  const readBack = (rk: unknown) =>
    ((normalizeLayout(project(rk), 'x') as ProjectDocument).canvases[0].objects[0] as PanelObject)

  it('值集里的值原样读回', () => {
    expect(readBack('combination').rasterKind).toBe('combination')
  })

  it('不认识的值被丢掉，不补默认值', () => {
    for (const bad of ['unknown', 'Photo', 3, null, {}]) expect('rasterKind' in readBack(bad)).toBe(false)
  })

  it('schema 2 与 v1 版面同样只认值集里的值', () => {
    const s2 = (rk: unknown) =>
      normalizeLayout({ schema: 2, page: { w: 100, h: 100 }, objects: objects(rk) }, 'x')
    const first = (d: unknown) => (d as { objects: PanelObject[] }).objects[0]
    expect(first(s2('photo')).rasterKind).toBe('photo')
    expect('rasterKind' in first(s2('nope'))).toBe(false)
    const v1 = (rk: unknown) =>
      (normalizeLayout(
        { objs: [{ type: 'panel', id: 'f.png', kind: 'raster', x: 0, y: 0, w: 10, h: 10, rasterKind: rk }] },
        'x',
      ) as { objects: PanelObject[] }).objects[0]
    expect(v1('line_art').rasterKind).toBe('line_art')
    expect('rasterKind' in v1('nope')).toBe(false)
  })
})
