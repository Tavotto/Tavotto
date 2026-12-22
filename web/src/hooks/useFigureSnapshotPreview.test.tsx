/**
 * 归档预览的请求归属闸（L-123）：预览请求按**文档归属项目**发，不要求它就是
 * 当前认领的项目——在 B 里打开仍开着的 A 的最近排版时，服务端能从 A 取到归档。
 * A 真关掉了的 409 由 API 层按请求项目判定（只认当前项目），不会把 B 甩出画布；
 * hook 落 failed，画布给「近似预览」角标。
 */
import { act } from 'react'
import { createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useFigureSnapshotPreview } from './useFigureSnapshotPreview'
import { setCurrentProjectId } from '@/lib/session'
import type { PreviewOwner } from '@/lib/previewOwner'
import type { PanelObject } from '@/types/document'

const fetchPreview = vi.fn()
vi.mock('@/lib/api', () => ({ fetchFigureSnapshotPreview: (...args: unknown[]) => fetchPreview(...args) }))

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const SNAPSHOT = { version: 1, sourceId: 'Fig1.pdf', patchHash: 'p'.repeat(8), receiptId: 'r'.repeat(8), snapshotId: 's'.repeat(8) }
const PREVIEW = { preview_source: 'figure_snapshot', figure_snapshot: SNAPSHOT, svg: '<svg/>', size_mm: [40, 30] }

const panel = {
  id: 'p1', type: 'panel', fileId: 'Fig1.pdf', fileKind: 'pdf',
  x: 0, y: 0, w: 40, h: 30, overrides: [], figureSnapshot: SNAPSHOT,
} as unknown as PanelObject

const ownerOf = (pj: string | null): PreviewOwner => ({
  pj,
  key: `owner-${pj}`,
  still: () => true,
  refresh: () => ownerOf(pj),
})

let host: HTMLDivElement, root: Root
let latest: { url: string | null; loading: boolean; failed: boolean }

/** 每次渲染都换新的 Probe 组件实例，让 effect 按新 owner 重跑 */
function mountWith(owner: PreviewOwner): void {
  let renders = 0
  const Probe = () => {
    renders += 1
    latest = useFigureSnapshotPreview(panel, true, owner)
    return createElement('div', { 'data-probe': renders })
  }
  act(() => {
    root.render(createElement(Probe))
  })
}

beforeEach(() => {
  fetchPreview.mockReset()
  setCurrentProjectId(null)
  URL.createObjectURL = vi.fn(() => `blob:mock/${Math.random()}`)
  URL.revokeObjectURL = vi.fn()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

describe('归档预览的请求归属闸', () => {
  it('同一面板再次启用时，第一帧不能暴露已经撤销的旧网址', async () => {
    const owner = ownerOf('proj-A')
    const frames: Array<string | null> = []
    const Probe = ({ enabled }: { enabled: boolean }) => {
      latest = useFigureSnapshotPreview(panel, enabled, owner)
      return createElement('div', { ref: (el: HTMLDivElement | null) => { if (el) frames.push(latest.url) } })
    }
    fetchPreview.mockResolvedValueOnce(structuredClone(PREVIEW)).mockImplementationOnce(() => new Promise(() => {}))
    const show = (enabled: boolean) => act(async () => root.render(createElement(Probe, { enabled })))
    await show(true)
    const old = latest.url
    expect(old).toBeTruthy()
    await show(false)
    expect(URL.revokeObjectURL).toHaveBeenCalledWith(old)
    frames.length = 0
    await show(true)
    expect(fetchPreview).toHaveBeenCalledTimes(2)
    expect(frames.length).toBeGreaterThan(0)
    expect(frames).not.toContain(old)
    expect(latest).toMatchObject({ url: null, loading: true })
  })

  it('文档归属项目 ≠ 当前项目：仍按归属项目请求并落到预览位（A 还开着）', async () => {
    setCurrentProjectId('proj-B')
    fetchPreview.mockResolvedValue(structuredClone(PREVIEW))
    await act(async () => mountWith(ownerOf('proj-A')))
    expect(fetchPreview).toHaveBeenCalledTimes(1)
    // 请求带的是正文归属项目，不是此刻认领的 B
    expect(fetchPreview.mock.calls[0][4]).toBe('proj-A')
    await act(async () => {})
    expect(latest).toMatchObject({ url: expect.any(String), loading: false, failed: false })
  })

  it('归属项目已关闭（请求失败）：落 failed，画布给近似预览角标', async () => {
    setCurrentProjectId('proj-B')
    fetchPreview.mockRejectedValue(new Error('no_project'))
    await act(async () => mountWith(ownerOf('proj-A')))
    await act(async () => {})
    expect(latest).toMatchObject({ url: null, loading: false, failed: true })
  })

  it('同一项目照常请求并落到预览位', async () => {
    setCurrentProjectId('proj-A')
    fetchPreview.mockResolvedValue(structuredClone(PREVIEW))
    await act(async () => mountWith(ownerOf('proj-A')))
    expect(fetchPreview).toHaveBeenCalledTimes(1)
    expect(fetchPreview.mock.calls[0][4]).toBe('proj-A')
    await act(async () => {})
    expect(latest).toMatchObject({ url: expect.any(String), loading: false, failed: false })
  })
})
