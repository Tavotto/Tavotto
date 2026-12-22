/** 同步器跟随选中和文档，不能连带重画无关的工作台分支。 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { App } from '@/App'
import type { PanelsResponse } from '@/lib/api'
import { applyOpenRequest, resetUrlOpenRequestClaimForTests } from '@/lib/openRequest'
import { useAssetStore } from '@/store/assetStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useDocumentStore } from '@/store/documentStore'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'

const redraw = vi.hoisted(() => vi.fn())
vi.mock('@/hooks/useServerEvents', () => ({ useServerEvents: () => {} }))

// 只缩小工作台的内容。Workspace 里的同步器与 React 更新路径仍走真实实现。
vi.mock('@/components/WorkspaceFrame', () => ({
  WorkspaceFrame() {
    const gid = useUiStore(s => s.selectedGids.at(-1))
    return <div data-selection={gid} />
  },
}))
vi.mock('@/components/ExportDialog', () => ({
  ExportDialog() {
    const open = useUiStore(s => s.exportOpen)
    const gid = useUiStore(s => open ? s.selectedGids.at(-1) : null)
    redraw()
    return open ? <div data-export-selection={gid} /> : null
  },
}))

it('选中与文档更新只驱动订阅者，关闭中的对话框不重画，重新打开读到最新值', async () => {
  const project = useProjectStore.getState()
  const ui = useUiStore.getState()
  const doc = useDocumentStore.getState()
  const host = document.createElement('div')
  document.body.appendChild(host)
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const root = createRoot(host)
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline'))))
  try {
    useProjectStore.setState({ phase: 'open', init: async () => {} })
    await act(async () => root.render(<App />))
    expect(redraw).toHaveBeenCalled()
    redraw.mockClear()
    await act(async () => useUiStore.getState().setSelectedGid('axes_0.title'))
    expect(host.querySelector('[data-selection]')?.getAttribute('data-selection')).toBe('axes_0.title')
    await act(async () => useDocumentStore.setState(s => ({ doc: { ...s.doc, objects: [...s.doc.objects] } })))
    expect(redraw).not.toHaveBeenCalled()
    await act(async () => useUiStore.getState().setExportOpen(true))
    expect(host.querySelector('[data-export-selection]')?.getAttribute('data-export-selection')).toBe('axes_0.title')
  } finally {
    act(() => root.unmount())
    host.remove()
    useProjectStore.setState(project, true)
    useUiStore.setState(ui, true)
    useDocumentStore.setState(doc, true)
    vi.unstubAllGlobals()
  }
})

it.each([true, false])('打开地址与本次工作台共用新清单，首份成功为 %s', async (success) => {
  const project = useProjectStore.getState()
  const assets = useAssetStore.getState()
  const native = useNativeSessionStore.getState()
  const ui = useUiStore.getState()
  const doc = useDocumentStore.getState()
  const host = document.createElement('div')
  document.body.appendChild(host)
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const root = createRoot(host)
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline'))))
  const original = location.href
  const first = { figures_dir: '/project', panels: [] }
  const receive = vi.fn(async () => {})
  let release!: (ok: typeof first | null) => void
  const start = new Promise<typeof first | null>((resolve) => { release = resolve })
  const load = vi.fn(async () => first as PanelsResponse | null).mockReturnValueOnce(start)
  const id = '0123456789abcdef0123456789abcdef'
  try {
    resetUrlOpenRequestClaimForTests()
    window.history.replaceState(null, '', '/?native=' + id)
    useProjectStore.setState({ phase: 'open', init: async () => {} })
    useAssetStore.setState({ load })
    useNativeSessionStore.setState({ receive })
    await act(async () => root.render(<App />))
    expect(window.location.search).toBe('')
    expect(load).toHaveBeenCalledTimes(1)
    expect(receive).not.toHaveBeenCalled()
    await act(async () => release(success ? first : null))
    expect(load).toHaveBeenCalledTimes(success ? 1 : 2)
    expect(receive).toHaveBeenCalledTimes(1)
    expect(receive).toHaveBeenCalledWith(id)
    // 后来的单实例交接仍要看到刚写入的文件，不能复用第一次的清单。
    await act(async () => { await applyOpenRequest({ native: id }) })
    expect(load).toHaveBeenCalledTimes(success ? 2 : 3)
    expect(receive).toHaveBeenCalledTimes(2)
  } finally {
    release(null)
    act(() => root.unmount())
    host.remove()
    useAssetStore.setState(assets, true)
    useNativeSessionStore.setState(native, true)
    useProjectStore.setState(project, true)
    useUiStore.setState(ui, true)
    useDocumentStore.setState(doc, true)
    window.history.replaceState(null, '', original)
    resetUrlOpenRequestClaimForTests()
    vi.unstubAllGlobals()
  }
})
