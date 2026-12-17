/**
 * 「添加到画布」只在**当前画布**里去重（2026-12-11）：
 *
 * 打开 / 运行一张图会为它新建一张单图画布（2026-10-21 用户拍板，不改）。此前 `addFigureToLayout`
 * 按整份文档去重，于是在「图 1」上点这张图的「＋」会被带走到它自己的画布、还说「已经在画布上」，
 * 打开过的图再也加不进组合画布。现在：本画布已有 → 聚焦；只在别的画布上 → 复制过来（带着它在那边的
 * 改动）、留在当前画布；`openFastEdit` 仍按整份文档找。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CapturedFigureDescriptor, PanelInfo } from '@/lib/api'
import { type PanelObject } from '@/types/document'
import { useAssetStore } from './assetStore'
import { activateCanvas, createCanvasAndActivate } from './canvasSession'
import { useDocumentStore } from './documentStore'
import { useRuntimeAssetStore } from './runtimeAssetStore'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'
import { useViewportStore } from './viewportStore'
import {
  addFigureToCanvasAt,
  addFigureToLayout,
  openFastEdit,
  startWorkspaceModeSync,
  useWorkspaceStore,
} from './workspace'
import { oldProject } from '@/test/oldProject'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const s = () => useDocumentStore.getState()
const info = (id: string): PanelInfo => ({
  id,
  name: id,
  folder: '.',
  kind: 'pdf',
  native_w_mm: 40,
  native_h_mm: 30,
  mtime: 1,
})
const desc: CapturedFigureDescriptor = {
  asset_id: 'rt_bar',
  script: 'bar.py',
  entry: 'bar.py',
  stem: 'bar',
  capture_source: 'savefig',
  execution_profile: 'safe',
  original_artifact: null,
  size_mm: [50, 40],
  source_fingerprint: 'f',
  can_writeback_artifact: false,
  can_writeback_source: false,
}
const panelsOn = (canvasId: string) =>
  (canvasId === s().activeCanvasId ? s().doc.objects : s().canvases.find((c) => c.id === canvasId)!.objects).filter(
    (o): o is PanelObject => o.type === 'panel',
  )
const canvasJson = (canvasId: string) =>
  JSON.stringify(s().canvases.find((c) => c.id === canvasId)!.objects)
const status = () => useUiStore.getState().status

let stopMode: () => void = () => {}

beforeEach(async () => {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: q.includes('prefers-reduced-motion'),
    media: q,
    addEventListener() {},
    removeEventListener() {},
  }))
  localStorage.clear()
  useWorkspaceStore.getState().clear()
  await s().switchDocument(oldProject(), 'd_addcur')
  const assets = [info('a.pdf'), info('b.pdf')]
  useAssetStore.setState({ panels: assets, byId: Object.fromEntries(assets.map((a) => [a.id, a])) })
  useRuntimeAssetStore.setState({
    assets: [{ id: 'rt_bar', script: 'bar.py', stem: 'bar', descriptor: desc, size_mm: desc.size_mm } as never],
  })
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, fitted: false })
  stopMode = startWorkspaceModeSync()
})
afterEach(() => {
  stopMode()
  useWorkspaceStore.getState().clear()
  vi.unstubAllGlobals()
})

/** 「图 1」放着 b.pdf；a.pdf 单独在自己的单图画布上、带一条用户改动，然后回到「图 1」 */
function setup() {
  addFigureToLayout('b.pdf')
  const combined = s().activeCanvasId
  openFastEdit('a.pdf') // a.pdf 不在任何画布上 → 新画布放它
  const own = s().activeCanvasId
  expect(own).not.toBe(combined)
  s().commit({ kind: 'test' } as never, (d) => {
    const p = d.objects.find((o) => o.type === 'panel') as PanelObject
    p.overrides = [{ gid: 'g1', prop: 'color', value: '#ff0000' }]
    p.crop = { x: 0.1, y: 0.1, w: 0.5, h: 0.5 }
  })
  activateCanvas(combined)
  return { combined, own }
}

describe('addFigureToLayout：只在当前画布去重', () => {
  it('图在别的画布上：复制到当前画布，不切走，带着那边的 overrides 与裁剪，新 id', () => {
    const { combined, own } = setup()
    const ownBefore = canvasJson(own)
    const src = panelsOn(own)[0]
    expect(addFigureToLayout('a.pdf')).toBe('added')
    expect(s().activeCanvasId).toBe(combined)
    const copy = panelsOn(combined).find((p) => p.fileId === 'a.pdf')!
    expect(copy).toBeTruthy()
    expect(copy.id).not.toBe(src.id)
    expect(copy.overrides).toEqual([{ gid: 'g1', prop: 'color', value: '#ff0000' }])
    expect(copy.crop).toEqual({ x: 0.1, y: 0.1, w: 0.5, h: 0.5 })
    expect(canvasJson(own)).toBe(ownBefore) // 来源画布一个字节不动
    expect(useSelectionStore.getState().ids).toEqual([copy.id])
    // 单图 → 多图排版时说话的是既有的「已进入多图排版」，不另起新文案
    expect(status()).toMatchObject({ key: 'fastEdit.enteredLayout' })
  })

  it('一步撤销就拿掉这份副本，来源画布仍不动', () => {
    const { combined, own } = setup()
    const ownBefore = canvasJson(own)
    const past = s().past.length
    addFigureToLayout('a.pdf')
    expect(s().past.length).toBe(past + 1)
    s().undo()
    expect(panelsOn(combined).some((p) => p.fileId === 'a.pdf')).toBe(false)
    expect(canvasJson(own)).toBe(ownBefore)
  })

  it('再点一次：本画布已有，只聚焦，不再复制', () => {
    const { combined } = setup()
    addFigureToLayout('a.pdf')
    const n = s().doc.objects.length
    useSelectionStore.getState().set([])
    expect(addFigureToLayout('a.pdf')).toBe('focused')
    expect(s().doc.objects).toHaveLength(n)
    expect(s().activeCanvasId).toBe(combined)
  })

  it('本画布已有：聚焦，不切画布', () => {
    const { combined } = setup()
    expect(addFigureToLayout('b.pdf')).toBe('focused')
    expect(s().activeCanvasId).toBe(combined)
  })

  it('多张别的画布上都有：优先它自己的单图画布', () => {
    const { combined, own } = setup()
    // 另一张多图画布上也放了 a.pdf（带不同改动），排在单图画布之前
    const multi = createCanvasAndActivate('多图')
    addFigureToLayout('a.pdf') // 此刻 multi 上没有 a.pdf，会从 own 复制（红）
    addFigureToLayout('b.pdf')
    s().commit({ kind: 'test' } as never, (d) => {
      const p = d.objects.find((o) => o.type === 'panel' && o.fileId === 'a.pdf') as PanelObject
      p.overrides = [{ gid: 'g9', prop: 'color', value: '#00ff00' }]
    })
    // 多图画布排到单图画布之前：若只看顺序就会选中它
    const order = s().canvases.map((c) => c.id)
    s().reorderCanvases(order.indexOf(multi), Math.min(order.indexOf(own), order.indexOf(multi)))
    expect(s().canvases.findIndex((c) => c.id === multi)).toBeLessThan(s().canvases.findIndex((c) => c.id === own))
    activateCanvas(combined)
    expect(panelsOn(combined).some((p) => p.fileId === 'a.pdf')).toBe(false)
    addFigureToLayout('a.pdf')
    const copy = panelsOn(combined).find((p) => p.fileId === 'a.pdf')!
    expect(copy.overrides).toEqual(panelsOn(own)[0].overrides)
  })

  it('runtime 图同样：别的画布上有就复制过来', () => {
    addFigureToLayout('b.pdf')
    const combined = s().activeCanvasId
    openFastEdit('rt_bar')
    const own = s().activeCanvasId
    activateCanvas(combined)
    expect(addFigureToLayout('rt_bar')).toBe('added')
    expect(s().activeCanvasId).toBe(combined)
    expect(panelsOn(combined).some((p) => p.fileId === 'rt_bar')).toBe(true)
    expect(panelsOn(own)).toHaveLength(1)
  })

  it('哪儿都没有的图：照旧新建（行为不变）', () => {
    addFigureToLayout('b.pdf')
    expect(addFigureToLayout('a.pdf')).toBe('added')
    expect(panelsOn(s().activeCanvasId).map((p) => p.fileId).sort()).toEqual(['a.pdf', 'b.pdf'])
  })
})

describe('openFastEdit 仍按整份文档找', () => {
  it('图在别的画布上：切过去，不复制', () => {
    const { combined, own } = setup()
    expect(openFastEdit('a.pdf')).toBeDefined()
    expect(s().activeCanvasId).toBe(own)
    expect(panelsOn(combined).some((p) => p.fileId === 'a.pdf')).toBe(false)
  })
})

describe('拖放（addFigureToCanvasAt）', () => {
  it('runtime 图（有描述符）拖到画布：落在落点、新建一张', () => {
    addFigureToLayout('b.pdf')
    const before = s().doc.objects.length
    expect(addFigureToCanvasAt('rt_bar', { x: 100, y: 80 })).toBe('added')
    expect(s().doc.objects.length).toBe(before + 1)
    const p = panelsOn(s().activeCanvasId).find((x) => x.fileId === 'rt_bar')!
    // 落点压住 b.pdf 时新图缩小避开，但仍盖着落点（2026-12-11 加图自动缩放）
    expect(p.x <= 100 && 100 <= p.x + p.w && p.y <= 80 && 80 <= p.y + p.h, JSON.stringify(p)).toBe(true)
  })

  it('图在别的画布上：拖进来是带着改动的副本，落在落点，留在当前画布', () => {
    const { combined, own } = setup()
    const ownBefore = canvasJson(own)
    expect(addFigureToCanvasAt('a.pdf', { x: 100, y: 80 })).toBe('added')
    expect(s().activeCanvasId).toBe(combined)
    const copy = panelsOn(combined).find((p) => p.fileId === 'a.pdf')!
    expect(copy.overrides).toHaveLength(1)
    expect(copy.x + copy.w / 2).toBeCloseTo(100, 0)
    expect(canvasJson(own)).toBe(ownBefore)
  })

  it('本画布已有：拖放仍是「再摆一张」（既有语义不变）', () => {
    addFigureToLayout('b.pdf')
    expect(addFigureToCanvasAt('b.pdf', { x: 100, y: 80 })).toBe('added')
    expect(panelsOn(s().activeCanvasId).filter((p) => p.fileId === 'b.pdf')).toHaveLength(2)
  })

  it('没有描述符的 runtime 图（还没跑过）：什么都不加', () => {
    useRuntimeAssetStore.setState({ assets: [{ id: 'rt_new', script: 'n.py', stem: 'n' } as never] })
    addFigureToLayout('b.pdf')
    const n = s().doc.objects.length
    expect(addFigureToCanvasAt('rt_new', { x: 1, y: 1 })).toBe('missing')
    expect(s().doc.objects).toHaveLength(n)
  })
})
