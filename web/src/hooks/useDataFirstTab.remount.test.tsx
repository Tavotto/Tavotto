// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { beforeEach, describe, expect, it } from 'vitest'
import { useDataFirstTab } from '@/hooks/useDataFirstTab'
import { useProjectStore } from '@/store/projectStore'
import { useUiStore } from '@/store/uiStore'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

function Probe() {
  useDataFirstTab(true)
  return null
}

function mount() {
  const root = createRoot(document.createElement('div'))
  act(() => root.render(<Probe />))
  return () => act(() => root.unmount())
}

describe('useDataFirstTab：卸载重挂不重复替用户切页签', () => {
  beforeEach(() => {
    useProjectStore.setState({ project: { id: 'pj-remount', tutorial: false } as never })
    useUiStore.setState({ leftOpen: true, leftTab: 'assets' })
  })
  it('用户切回素材后，画布清空导致重挂，也不再切到数据', () => {
    const unmount = mount()
    expect(useUiStore.getState().leftTab).toBe('data')
    unmount()
    act(() => useUiStore.setState({ leftTab: 'assets' }))
    mount()
    expect(useUiStore.getState().leftTab).toBe('assets')
  })
})
