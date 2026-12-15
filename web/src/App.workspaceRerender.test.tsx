/** 同步器跟随选中和文档，不能连带重画无关的工作台分支。 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { App } from '@/App'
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
