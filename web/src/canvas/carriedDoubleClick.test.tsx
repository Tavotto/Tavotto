/**
 * 第一下点击让版面挪了的双击（issue #3588）：第二下仍算给第一下点中的元素。
 * 真实的左右栏交换与取景在 `e2e/narrow-dblclick.spec.ts`；这里钉判据与接线。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Manifest } from '@/lib/api'
import { literal } from '@/i18n'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, useViewportStore } from '@/store/viewportStore'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject } from '@/types/document'
import { armCarriedDoubleClick, DOUBLE_PRESS_MS } from './carriedDoubleClick'
import { PanelView } from './PanelView'
import { useQuickEdit } from './quickEditStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let stage: HTMLDivElement
let outside: HTMLDivElement
let disarm = () => {}

/** 第二下（及之后的松手 / click / dblclick）有没有落到指针下的东西上 */
const reached: string[] = []

/** 事件时间戳的时钟（jsdom 里不是 `performance.now()`） */
const now = () => new Event('t').timeStamp

function fire(target: EventTarget, type: string, init: MouseEventInit = {}) {
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, ...init })
  Object.assign(ev, { pointerType: 'mouse', pointerId: 1 })
  target.dispatchEvent(ev)
  return ev
}

/** 版面挪了：左栏收起、舞台原点左移、适应模式重新取景 */
const moveView = () => useViewportStore.setState({ originX: -300, panX: 50 })

beforeEach(() => {
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, originX: 0, originY: 0, viewW: 900, viewH: 700 })
  stage = document.createElement('div')
  stage.setAttribute('data-canvas-stage', '')
  outside = document.createElement('div')
  document.body.append(stage, outside)
  reached.length = 0
  for (const el of [stage, outside]) {
    for (const type of ['pointerdown', 'pointerup', 'click', 'dblclick']) {
      el.addEventListener(type, () => reached.push(type))
    }
  }
})

afterEach(() => {
  disarm()
  stage.remove()
  outside.remove()
})

describe('判据', () => {
  const arm = () => {
    const complete = vi.fn()
    disarm = armCarriedDoubleClick({ clientX: 100, clientY: 100, timeStamp: now() }, complete)
    return complete
  }
  const second = (target: EventTarget, init: MouseEventInit = {}) => {
    fire(target, 'pointerdown', { clientX: 100, clientY: 100, ...init })
    for (const type of ['pointerup', 'click', 'dblclick']) fire(target, type, { clientX: 100, clientY: 100, ...init })
  }

  it('图挪开了：第二下整个收掉，松手时补做一次', () => {
    const complete = arm()
    moveView()
    second(stage)
    expect(complete).toHaveBeenCalledTimes(1)
    expect(reached).toEqual([])
  })

  it('取景没变、但指针下已经是盖上来的属性栏：同样收掉', () => {
    const complete = arm()
    second(outside)
    expect(complete).toHaveBeenCalledTimes(1)
    expect(reached).toEqual([])
  })

  it('版面没挪：一个事件都不拦，走浏览器自己的双击', () => {
    const complete = arm()
    second(stage)
    expect(complete).not.toHaveBeenCalled()
    expect(reached).toEqual(['pointerdown', 'pointerup', 'click', 'dblclick'])
  })

  it.each([
    ['按在别处', { clientX: 120 }],
    ['带修饰键', { altKey: true }],
    ['右键', { button: 2 }],
  ])('%s：不接手', (_name, init) => {
    const complete = arm()
    moveView()
    second(stage, init)
    expect(complete).not.toHaveBeenCalled()
    expect(reached).toContain('pointerdown')
  })

  it('隔得太久：是两次单击，不接手', () => {
    const complete = vi.fn()
    disarm = armCarriedDoubleClick(
      { clientX: 100, clientY: 100, timeStamp: now() - DOUBLE_PRESS_MS - 100 },
      complete,
    )
    moveView()
    second(stage)
    expect(complete).not.toHaveBeenCalled()
  })

  it('第一下按住拖出去过：不接手', () => {
    const complete = arm()
    fire(window, 'pointermove', { clientX: 140, clientY: 100, buttons: 1 })
    moveView()
    second(stage)
    expect(complete).not.toHaveBeenCalled()
  })

  it.each([
    ['拖开后松手', 250],
    ['拖开又拖回原处', 100],
  ])('第二下按住%s：收掉，但不补做双击', (_name, upX) => {
    const complete = arm()
    moveView()
    fire(stage, 'pointerdown', { clientX: 100, clientY: 100 })
    fire(window, 'pointermove', { clientX: 250, clientY: 100, buttons: 1 })
    for (const type of ['pointerup', 'click']) fire(stage, type, { clientX: upX, clientY: 100 })
    expect(complete).not.toHaveBeenCalled()
    expect(reached).toEqual([])
  })

  it('接手过一次就撤掉，之后的点击照常', async () => {
    arm()
    moveView()
    second(stage)
    await new Promise((r) => setTimeout(r, 0))
    second(stage)
    expect(reached).toEqual(['pointerdown', 'pointerup', 'click', 'dblclick'])
  })
})

describe('图内命中层接线', () => {
  const manifest = {
    stem: 'Fig1',
    size_mm: [100, 80],
    elements: [
      { gid: 'figure', role: 'figure', label: '整图', bbox: [0, 0, 1, 1], editable: [], draggable: false },
      {
        gid: 'axes_0.texts_0',
        role: 'text',
        label: '文字',
        bbox: [0.6, 0.6, 0.2, 0.1],
        editable: [{ prop: 'text', type: 'text', value: '注' }],
        draggable: false,
      },
    ],
  } as unknown as Manifest
  const panel = {
    id: 'p1',
    type: 'panel',
    x: 0,
    y: 0,
    w: 100,
    h: 80,
    fileId: 'f1',
    fileKind: 'pdf',
    nativeW: 100,
    nativeH: 80,
    script: 'fig.py',
    overrides: [],
  } as unknown as PanelObject
  const size = { width: mmToWorld(100), height: mmToWorld(80) }
  const at = { clientX: 0.7 * size.width, clientY: 0.65 * size.height }
  let root: Root

  beforeEach(async () => {
    localStorage.clear()
    useUiStore.setState({ tool: 'select', elementPanelId: 'p1', selectedGids: [], status: null })
    useQuickEdit.getState().close()
    useSelectionStore.getState().clear()
    useInteractionStore.getState().end()
    useRenderStore.getState().clear()
    useRenderStore.setState({ render: async () => {} })
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_carried_dblclick')
    useDocumentStore.getState().commit(literal('加面板'), (d) => {
      d.objects.push(panel)
    })
    seedExactRender(panel, manifest)
    root = createRoot(stage)
    await act(async () => {
      root.render(<PanelView obj={panel} />)
    })
  })

  afterEach(async () => {
    await act(async () => {
      root.unmount()
    })
  })

  it('第一下点中文字、版面挪开、第二下落在属性栏上：打开那个文字的快捷编辑卡', async () => {
    const layer = stage.querySelector('[data-authority="ready"]') as HTMLDivElement
    layer.getBoundingClientRect = () => ({ left: 0, top: 0, ...size }) as DOMRect
    await act(async () => {
      fire(layer, 'pointerdown', at)
      fire(window, 'pointerup', at)
    })
    expect(useUiStore.getState().selectedGids).toEqual(['axes_0.texts_0'])
    await act(async () => {
      moveView()
      fire(outside, 'pointerdown', at)
      fire(outside, 'pointerup', at)
    })
    expect(useQuickEdit.getState().target).toMatchObject({ gid: 'axes_0.texts_0', focusText: true })
  })
})
