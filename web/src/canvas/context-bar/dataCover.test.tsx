/**
 * 「数据」临时标签盖住画布时（#2860）：画布上选着图，切到数据页打开 csv，
 * 画布那条浮动工具条（改图里的内容 / 裁剪 / 贴合内容 / 取消裁剪）不能漏到数据页预览上；
 * 回到画布后选区一个字没动，工具条自己回来。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { literal } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useKeyboard } from '@/hooks/useKeyboard'
import { beginCrop } from '@/store/actions'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useViewportStore } from '@/store/viewportStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { useQuickEdit } from '../quickEditStore'
import { ContextBar } from './ContextBar'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const panelOf = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 10,
    y: 10,
    w: 80,
    h: 60,
    fileId: 'Fig1.pdf',
    fileKind: 'pdf',
    nativeW: 80,
    nativeH: 60,
    overrides: [],
  }) as unknown as PanelObject

/** Enter / Esc 走的是全局键盘层，不是工具条自己的监听——所以得把它一起挂上 */
function Keys() {
  useKeyboard()
  return null
}

let root: Root
let mountEl: HTMLDivElement

/** 工具条是单例：可见时恰好一条、让位时零条；多于一条就在这里红，不取第一个匹配 */
const bar = () => {
  const all = document.querySelectorAll<HTMLElement>('[data-context-bar]')
  expect(all.length).toBeLessThanOrEqual(1)
  return all[0] ?? null
}

beforeEach(async () => {
  localStorage.clear()
  document.body.innerHTML = ''
  Object.defineProperty(window, 'innerWidth', { value: 1200, configurable: true, writable: true })
  Object.defineProperty(window, 'innerHeight', { value: 800, configurable: true, writable: true })
  useUiStore.setState({
    elementPanelId: null,
    selectedGids: [],
    editingTextId: null,
    cropTargetId: null,
    cropBaseline: null,
    tool: 'select',
    layout: 'wide',
    leftOpen: false,
    rightOpen: false,
    exportOpen: false,
    settingsOpen: false,
    confirm: null,
  })
  useDataFigureStore.setState({ draftActive: false })
  useQuickEdit.getState().close()
  useInteractionStore.getState().end()
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, originX: 0, originY: 0, viewW: 900, viewH: 700 })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_cropbar')
  useDocumentStore.getState().commit(literal('放面板'), (d) => {
    d.objects.push(panelOf())
  })
  useDocumentStore.setState({ past: [], future: [] })
  const anchor = document.createElement('div')
  anchor.setAttribute('data-object-id', 'p1')
  document.body.appendChild(anchor)
  useSelectionStore.getState().set(['p1'])
  mountEl = document.createElement('div')
  document.body.appendChild(mountEl)
  root = createRoot(mountEl)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <Keys />
        <ContextBar />
      </TooltipProvider>,
    )
  })
})

afterEach(async () => {
  await act(async () => root.unmount())
  useSelectionStore.getState().clear()
  document.body.innerHTML = ''
})

describe('数据页盖住画布时让位', () => {
  it('选着一张图时，数据临时标签激活 → 单选浮动条不画；切回画布又回来', async () => {
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(1)
    await act(async () => useDataFigureStore.setState({ draftActive: true }))
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(0)
    expect(useSelectionStore.getState().ids).toEqual(['p1'])
    await act(async () => useDataFigureStore.setState({ draftActive: false }))
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(1)
  })

  it('裁剪条同样让位（正在裁剪时切到数据页）', async () => {
    await act(async () => beginCrop('p1'))
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(1)
    expect(bar()!.getAttribute('data-context-bar-mode')).toBe('crop')
    await act(async () => useDataFigureStore.setState({ draftActive: true }))
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(0)
    await act(async () => useDataFigureStore.setState({ draftActive: false }))
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(1)
    expect(bar()!.getAttribute('data-context-bar-mode')).toBe('crop')
  })

  it('真入口：左栏「数据」点开 growth.csv（select）→ 浮动条让位；收起数据页签后回来（#3011）', async () => {
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(1)
    await act(async () => {
      useDataFigureStore.getState().select({ path: 'growth.csv', sheet: null })
    })
    expect(useDataFigureStore.getState().draftActive).toBe(true)
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(0)
    await act(async () => useDataFigureStore.getState().deactivateDraft())
    expect(document.querySelectorAll('[data-context-bar]')).toHaveLength(1)
  })
})
