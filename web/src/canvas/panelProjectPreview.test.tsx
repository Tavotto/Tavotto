import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { PanelView } from './PanelView'
import { usePanelThumbSrc } from '@/components/changePlan/usePlanFigure'
import { clearVariantPngCache } from '@/hooks/useVariantPng'
import { setCurrentProjectId } from '@/lib/session'
import { pinDocumentOwner } from '@/store/documentStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import type { PanelObject } from '@/types/document'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const disk: PanelObject = {
  id: 'p', type: 'panel', fileId: 'same.pdf', fileKind: 'pdf', x: 0, y: 0, w: 80, h: 60,
  nativeW: 80, nativeH: 60, overrides: [],
}
const runtime: PanelObject = {
  ...disk, fileKind: 'runtime', fileId: 'runtime:two.py#two', script: 'two.py',
  source: { script: 'two.py', entry: '__main__', stem: 'two', captureSource: 'pyplot', fingerprint: 'sha256:x', sizeMm: [80, 60] },
}
const archived: PanelObject = {
  ...disk, overrides: [{ gid: 'axes_0.title', prop: 'fontsize', value: 16 }],
  figureSnapshot: { version: 1, sourceId: disk.fileId, patchHash: 'patch', receiptId: 'receipt', snapshotId: 'archive' },
}
let root: Root, host: HTMLDivElement
const calls: { path: string; project: string | null; header: string | null; signal?: AbortSignal | null }[] = []
let preview: () => Promise<Response>
const local = (url: string) => new URL(url, 'http://localhost')
const mounted = () => host.querySelector('img')?.getAttribute('src')
const show = (obj: PanelObject) => act(async () => { root.render(<PanelView obj={obj} />) })
function Thumb({ panel, enabled = true }: { panel: PanelObject; enabled?: boolean }) {
  const url = usePanelThumbSrc(panel, enabled)
  return url ? <img src={url} /> : null
}

beforeEach(() => {
  // 在 B 查看尚未编辑的 A 排版，两边均有同名素材。
  setCurrentProjectId('owner-A')
  pinDocumentOwner()
  setCurrentProjectId('active-B')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  calls.length = 0
  preview = async () => new Response('<svg/>', { headers: { 'X-Tavotto-Preview-Exact': '1' } })
  URL.createObjectURL = vi.fn(() => 'blob:owner-image')
  URL.revokeObjectURL = vi.fn()
  vi.stubGlobal('fetch', vi.fn(async (raw: string, init?: RequestInit) => {
    const url = local(raw)
    calls.push({ path: url.pathname, project: url.searchParams.get('pj'), header: new Headers(init?.headers).get('X-Tavotto-Project'), signal: init?.signal })
    if (url.pathname === '/api/runtime/status') return Response.json({ id: runtime.fileId, cached: true, status: 'fresh', registered: true })
    if (url.pathname === '/api/runtime/preview') return preview()
    if (url.pathname === '/api/figure-preview') return Response.json({
      preview_source: 'figure_snapshot', figure_snapshot: archived.figureSnapshot, svg: '<svg/>', size_mm: [80, 60],
    })
    return new Response('', { status: 404 })
  }))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  useRuntimeAssetStore.getState().clear()
  clearVariantPngCache()
  vi.unstubAllGlobals()
  setCurrentProjectId(null)
})

it.each(['pdf', 'raster', 'svg'] as const)('画布的 %s 图片 URL 指向正文项目', async kind => {
  await show({ ...disk, fileKind: kind, fileId: kind === 'raster' ? 'same.png' : 'same.' + kind })
  expect(mounted()).toBeTruthy()
  expect(local(mounted()!).searchParams.get('pj')).toBe('owner-A')
})

it('运行时状态与预览都取 A 的数据，B 的同名素材表不变', async () => {
  await show(runtime)
  expect(mounted()).toBe('blob:owner-image')
  expect(calls.map(c => [c.path, c.project, c.header])).toEqual([
    ['/api/runtime/status', 'owner-A', 'owner-A'], ['/api/runtime/preview', 'owner-A', 'owner-A'],
  ])
  expect(useRuntimeAssetStore.getState().byId).toEqual({})
})

it('B 的同名图无缓存时仍读 A 的图，预览读取失败的近似图也归 A', async () => {
  useRuntimeAssetStore.setState({ byId: { [runtime.fileId]: {
    status: 'needs_rerun', cached: false, checked: true, registered: null, profile: 'safe',
  } } })
  preview = async () => new Response('', { status: 503 })
  await show(runtime)
  expect(mounted()).toBeTruthy()
  const src = local(mounted()!)
  expect(src.pathname).toBe('/api/runtime/preview')
  expect(src.searchParams.get('pj')).toBe('owner-A')
  expect(host.textContent).toContain('近似预览')
  expect(useRuntimeAssetStore.getState().byId[runtime.fileId].cached).toBe(false)
})

it('从运行时面板换回磁盘图后，旧请求立刻取消', async () => {
  preview = () => new Promise(() => {})
  await show(runtime)
  const pending = calls.find(c => c.path === '/api/runtime/preview')
  expect(pending?.signal?.aborted).toBe(false)
  await show(disk)
  expect(pending?.signal?.aborted).toBe(true)
  expect(local(mounted()!).searchParams.get('pj')).toBe('owner-A')
})

it('方案卡沿用已归档的图，不重跑旧脚本或借用当前磁盘图', async () => {
  await act(async () => { root.render(<Thumb panel={archived} />) })
  expect(calls.map(c => [c.path, c.project])).toEqual([['/api/figure-preview', 'owner-A']])
  expect(mounted()).toBe('blob:owner-image')
  await act(async () => { root.render(<Thumb panel={archived} enabled={false} />) })
  expect(mounted()).toBeUndefined()
  expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:owner-image')
})

it('无效的显式归档不向磁盘或运行时请求借图', async () => {
  await act(async () => { root.render(<Thumb panel={{ ...disk, figureSnapshot: null } as unknown as PanelObject} />) })
  expect(mounted()).toBeUndefined()
  expect(calls).toEqual([])
})

it('方案卡的普通磁盘图也只属于 A，停用立即卸下', async () => {
  await act(async () => { root.render(<Thumb panel={disk} />) })
  expect(local(mounted()!).searchParams.get('pj')).toBe('owner-A')
  await act(async () => { root.render(<Thumb panel={disk} enabled={false} />) })
  expect(mounted()).toBeUndefined()
})
