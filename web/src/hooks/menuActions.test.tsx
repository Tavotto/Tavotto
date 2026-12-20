/**
 * 系统菜单的转发（`runMenuAction`）与键盘是**同一条路**。
 *
 * 菜单加速键可能先于 webview 的 keydown 截获按键（Windows 上一定如此；macOS 取决于
 * WKWebView 先不先把键交给页面）。于是同一个 ⌘D，有的机器走 `useKeyboard`、有的
 * 机器走菜单转发——两条路的让位判断只要差一点，就是「⌘D 在输入框里变成了创建副本」
 * 这种只在一个平台上发作的坏法。这里逐个加速键比：同一个焦点位置，按键和菜单
 * 转发落下的效果必须一模一样；画布上那一格必须**真的有效果**（对照：否则两边
 * 「都没反应」也会相等）。
 *
 * ⌘E（导出）与 ⌘S（保存）不在比较表里：⌘S 两条路都「在输入框里也照存」，⌘E 的
 * 菜单一直是「项目开着就开导出框」——这是这次改动之前就有的形状，不在本文件的主张里。
 */
import { createElement } from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { readDiagnosticTrace } from '@/diagnostics'
import { literal } from '@/i18n'
import type { Manifest, ManifestElement } from '@/lib/api'
import { MENU_ACTIONS, type MenuAction } from '@/lib/desktop'
import { useArrangeStore } from '@/store/arrangeStore'
import { useContactStore } from '@/store/contactStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useDocumentStore } from '@/store/documentStore'
import { useProjectStore } from '@/store/projectStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useViewportStore } from '@/store/viewportStore'
import { useWorkspaceStore } from '@/store/workspace'
import { canvasToDoc } from '@/types/document'
import type { CanvasData, PanelObject } from '@/types/document'
import { runMenuAction } from './menuActions'
import { useKeyboard } from './useKeyboard'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const panel = (id: string, x: number, y = 20): PanelObject => ({
  id,
  type: 'panel',
  fileId: `${id}.pdf`,
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x,
  y,
  w: 40,
  h: 30,
})

let root: Root | null = null
const zoomBy = vi.fn()
const setZoomCentered = vi.fn()
const fitAnimated = vi.fn()

function Harness() {
  useKeyboard()
  return createElement(
    'div',
    null,
    createElement('input', { 'aria-label': 'field' }),
    createElement('div', { role: 'dialog' }, createElement('button', null, 'ok')),
  )
}

const doc = () => useDocumentStore.getState()

function seed() {
  const canvas: CanvasData = {
    id: 'c1',
    name: 'Fig 1',
    page: { w: 300, h: 200 },
    objects: [panel('p1', 10), panel('p2', 120, 60)],
    guides: [],
  }
  useDocumentStore.setState({
    doc: canvasToDoc(canvas),
    canvases: [canvas],
    activeCanvasId: 'c1',
    openTabs: ['c1'],
    past: [],
    future: [],
    txn: null,
  })
  useSelectionStore.getState().set(['p1', 'p2'])
  useUiStore.setState({
    tool: 'select',
    elementPanelId: null,
    selectedGids: [],
    status: null,
    settingsOpen: false,
    shortcutHelpOpen: false,
  })
  zoomBy.mockClear()
  setZoomCentered.mockClear()
  fitAnimated.mockClear()
}

/** 两条路都会碰到的全部可观察效果 */
const observe = () => ({
  objects: doc().doc.objects.length,
  history: doc().past.length,
  zoomBy: zoomBy.mock.calls.map((c) => c[0]),
  zoomCentered: setZoomCentered.mock.calls.map((c) => c[0]),
  fit: fitAnimated.mock.calls.length,
})

type Where = 'input' | 'dialog' | 'canvas'
const focusAt = (where: Where): HTMLElement => {
  const el =
    where === 'input'
      ? (document.querySelector('input') as HTMLElement)
      : where === 'dialog'
        ? (document.querySelector('[role=dialog] button') as HTMLElement)
        : document.body
  if (where === 'canvas') (document.activeElement as HTMLElement | null)?.blur()
  else el.focus()
  return el
}

beforeEach(() => {
  useProjectStore.setState({ phase: 'open' })
  useViewportStore.setState({ zoomBy, setZoomCentered, fitAnimated })
  useWorkspaceStore.getState().clear()
  useArrangeStore.setState({ alignRef: 'selection' })
  seed()
  const el = document.createElement('div')
  document.body.appendChild(el)
  root = createRoot(el)
  act(() => {
    root!.render(createElement(Harness))
  })
})

afterEach(() => {
  act(() => root?.unmount())
  root = null
  document.body.innerHTML = ''
  useWorkspaceStore.getState().clear()
})

/** 挂了加速键、且前端 keydown 本来就认的那几条 */
const ACCELERATED: [MenuAction, KeyboardEventInit][] = [
  ['menu-duplicate', { key: 'd', metaKey: true }],
  ['menu-zoom-in', { key: '=', metaKey: true }],
  ['menu-zoom-out', { key: '-', metaKey: true }],
  ['menu-zoom-actual', { key: '0', metaKey: true }],
  ['menu-zoom-fit', { key: '1', metaKey: true }],
]

describe.each(['canvas', 'input', 'dialog'] as const)('焦点在 %s', (where) => {
  it.each(ACCELERATED)('%s 与按键落下的效果相同', (action, key) => {
    const target = focusAt(where)
    act(() => {
      target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...key }))
    })
    const byKey = observe()

    seed()
    focusAt(where)
    act(() => runMenuAction(action))
    const byMenu = observe()

    expect(byMenu).toEqual(byKey)
    // 对照：画布上那一格必须真的有效果，否则两边「都没反应」也相等
    const untouched = { objects: 2, history: 0, zoomBy: [], zoomCentered: [], fit: 0 }
    if (where === 'canvas') expect(byMenu).not.toEqual(untouched)
    else expect(byMenu).toEqual(untouched)
  })
})

describe('不带加速键的几条', () => {
  it('删除：画布上删对象，输入框里交给原生删字', () => {
    const exec = vi.fn(() => true)
    Object.defineProperty(document, 'execCommand', { value: exec, configurable: true })

    focusAt('input')
    act(() => runMenuAction('menu-delete'))
    expect(exec).toHaveBeenCalledWith('delete')
    expect(doc().doc.objects).toHaveLength(2)

    focusAt('canvas')
    act(() => runMenuAction('menu-delete'))
    expect(doc().doc.objects).toHaveLength(0)
  })

  it('对齐按 arrangeStore 的参照落到 alignSelectedTo：一条历史', () => {
    useArrangeStore.setState({ alignRef: 'page' })
    act(() => runMenuAction('menu-align-right'))
    const xs = doc().doc.objects.map((o) => o.x + o.w)
    expect(xs).toEqual([300, 300])
    expect(doc().past).toHaveLength(1)
  })

  it('单选时对齐的参照是画布，不是它自己（与属性页的单选行同一条规则）', () => {
    useArrangeStore.setState({ alignRef: 'selection' })
    useSelectionStore.getState().set(['p2'])
    act(() => runMenuAction('menu-align-right'))
    const p2 = doc().doc.objects.find((o) => o.id === 'p2')!
    expect(p2.x + p2.w).toBe(300)
    expect(doc().past).toHaveLength(1)
  })

  it('单图编辑里对齐与创建副本照常生效（与排版同一口径，按键与菜单一致）', () => {
    useArrangeStore.setState({ alignRef: 'page' })
    useSelectionStore.getState().set(['p1'])
    useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
    const before = observe()
    act(() => runMenuAction('menu-align-right'))
    const aligned = doc().doc.objects.find((o) => o.id === 'p1')!.x
    expect(aligned).not.toBe(10)
    expect(observe()).not.toEqual(before)
    // 创建副本：菜单与 ⌘D 都落一份（副本是图 = 第二张图，模式订阅会切到多图排版；本用例没挂订阅，只量文档）
    const n = doc().doc.objects.length
    act(() => runMenuAction('menu-duplicate'))
    expect(doc().doc.objects).toHaveLength(n + 1)
  })

  it('没选东西时对齐要说出口，而不是点了没反应', () => {
    useSelectionStore.getState().set([])
    act(() => runMenuAction('menu-align-left'))
    expect(doc().past).toHaveLength(0)
    expect(useUiStore.getState().status).not.toBeNull()
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  describe('图内编辑态：对齐的是选中的图内元素，不是版面上的面板', () => {
    const text = (gid: string, x: number, y: number): ManifestElement =>
      ({
        gid,
        role: 'text',
        label: gid,
        bbox: [x, y, 0.2, 0.05],
        editable: [],
        draggable: true,
        anchor: [x, y],
        drag_prop: 'pos_frac',
      }) as ManifestElement
    const live = () => doc().doc.objects.find((o) => o.id === 'p1') as PanelObject
    const positions = () => doc().doc.objects.map((o) => [o.id, o.x, o.y])

    /** 与属性页对齐工具条同一个场景：权威就位、面板在画布选区里、选着两个图内文字 */
    function enterElementEdit({ exact = true } = {}) {
      useRenderStore.getState().clear()
      useRenderStore.setState({ render: vi.fn() })
      if (exact) {
        const p = live()
        const manifest: Manifest = {
          stem: 'p1',
          size_mm: [80, 60],
          elements: [text('t1', 0.1, 0.1), text('t2', 0.4, 0.3)],
        }
        useRenderStore.getState().patch(renderKeyOf(p), {
          fileId: p.fileId,
          rev: 1,
          manifest,
          svg: '<svg/>',
          status: 'ready',
          stale: false,
          lastPatches: JSON.stringify(p.overrides),
          wantPatches: JSON.stringify(p.overrides),
        })
        useRenderStore.setState((s) => ({ latest: { ...s.latest, [p.fileId]: renderKeyOf(p) } }))
      }
      // 画布选区里有两个面板：走错到 alignSelectedTo 的话，面板会在版面上动
      useSelectionStore.getState().set(['p1', 'p2'])
      useUiStore.setState({ elementPanelId: 'p1', selectedGids: ['t1', 't2'] })
    }

    it.each(['layout', 'fast_edit'] as const)('%s：写图内 override、面板不动、一条历史', (mode) => {
      enterElementEdit()
      if (mode === 'fast_edit') useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
      const before = positions()
      act(() => runMenuAction('menu-align-left'))
      expect(positions()).toEqual(before)
      expect(live().overrides.some((o) => o.gid === 't2')).toBe(true)
      expect(doc().past).toHaveLength(1)
    })

    it('权威没就位：与工具条同一句「正在同步」，什么都不写', () => {
      enterElementEdit({ exact: false })
      const before = positions()
      act(() => runMenuAction('menu-align-left'))
      expect(positions()).toEqual(before)
      expect(live().overrides).toEqual([])
      expect(doc().past).toHaveLength(0)
      expect(useUiStore.getState().status).not.toBeNull()
    })

    it('创建副本：⌘D 与菜单同一个出口——选着可复制的图内元素时原地写 copy_of，整张图不被复制（ADR 0207）', () => {
      const title = {
        gid: 'axes_0.title', role: 'title', label: 'Title', bbox: [0.4, 0.05, 0.2, 0.06], anchor: [0.5, 0.1],
        editable: [{ prop: 'text', value: 'T' }], draggable: true, drag_prop: 'pos_frac',
        text_block: { center: [0.5, 0.1], w: 0.2, h: 0.06, asc: 0.045, text: 'T', math: false, size: 10, color: '#000', weight: 'normal', style: 'normal', rotation: 0, ha: 'center' },
      } as unknown as ManifestElement
      const host = { gid: 'axes_0', role: 'axes', label: 'axes_0', bbox: [0.1, 0.1, 0.8, 0.8], editable: [{ prop: 'position', value: [0.1, 0.1, 0.8, 0.8] }], draggable: false } as unknown as ManifestElement
      const run = (how: 'key' | 'menu') => {
        enterElementEdit({ exact: false })
        const p = live()
        useRenderStore.getState().patch(renderKeyOf(p), {
          fileId: p.fileId, rev: 1, manifest: { stem: 'p1', size_mm: [80, 60], elements: [host, title] }, svg: '<svg/>',
          status: 'ready', stale: false, lastPatches: JSON.stringify(p.overrides), wantPatches: JSON.stringify(p.overrides),
        })
        useUiStore.setState({ elementPanelId: 'p1', selectedGids: ['axes_0.title'] })
        if (how === 'menu') act(() => runMenuAction('menu-duplicate'))
        else act(() => { document.body.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, key: 'd', metaKey: true })) })
        return { objects: doc().doc.objects.length, copies: live().overrides.filter((o) => o.prop === 'copy_of').length, history: doc().past.length }
      }
      const byKey = run('key')
      seed()
      const byMenu = run('menu')
      expect(byMenu).toEqual(byKey)
      expect(byMenu).toEqual({ objects: 2, copies: 1, history: 1 })
    })

    it('只选了一个图内元素：说出口，也不退回去挪面板', () => {
      enterElementEdit()
      useUiStore.setState({ selectedGids: ['t2'] })
      const before = positions()
      act(() => runMenuAction('menu-align-left'))
      expect(positions()).toEqual(before)
      expect(doc().past).toHaveLength(0)
      expect(useUiStore.getState().statusTone).toBe('error')
    })
  })

  it('每一个 menu-align-* 的后缀都是 alignSelectedTo 认得的模式（落下一条历史）', () => {
    for (const a of MENU_ACTIONS.filter((x) => x.startsWith('menu-align-'))) {
      seed()
      // 等距要 ≥3 个对象：补一个
      act(() => {
        doc().commit(literal('third'), (d) => {
          d.objects.push(panel('p3', 250, 140))
        })
      })
      useSelectionStore.getState().set(['p1', 'p2', 'p3'])
      const before = doc().past.length
      act(() => runMenuAction(a))
      expect(doc().past.length, a).toBe(before + 1)
    }
  })

  it('项目没开时只认「打开项目」、撤销/重做、报告问题与开设置的三条', () => {
    useProjectStore.setState({ phase: 'none' })
    const pickerOk = new Set(['menu-open-project', 'menu-undo', 'menu-redo', 'menu-contact-author', 'menu-settings', 'menu-check-updates', 'menu-diagnostics', 'menu-shortcut-help'])
    for (const a of MENU_ACTIONS) {
      if (pickerOk.has(a)) continue
      act(() => runMenuAction(a))
    }
    expect(useUiStore.getState().settingsOpen).toBe(false)
    expect(useUiStore.getState().shortcutHelpOpen).toBe(false)
    expect(observe()).toEqual({ objects: 2, history: 0, zoomBy: [], zoomCentered: [], fit: 0 })

    const exec = vi.fn(() => true)
    Object.defineProperty(document, 'execCommand', { value: exec, configurable: true })
    focusAt('input')
    act(() => runMenuAction('menu-undo'))
    expect(exec).toHaveBeenCalledWith('undo')
  })

  /**
   * 矩阵（来信 TVM-3W7D 的复盘）：菜单里**每一条**在主页上都必须有看得见的回应——要么做事（开对话框 / 改状态），
   * 要么在状态区说一句为什么不行。加一条新菜单不用回来改这里：它自动进矩阵。
   * 撤销 / 重做例外：主页上没有可撤销的东西，系统菜单本来就是这样（文本框里交给原生编辑）。
   */
  it('主页上每一条菜单都有回应：能用的做事，不能用的说一句「打开项目后才能使用」，并在诊断轨迹里记一笔', () => {
    const silentOk = new Set<MenuAction>(['menu-undo', 'menu-redo'])
    const contactOpen = vi.fn()
    useContactStore.setState({ capability: { enabled: true, unread: 0 } as never, unread: 0, setOpen: contactOpen })
    const showPicker = vi.fn()
    const isNeedProject = () => useUiStore.getState().status?.key === 'menu.needProject'
    for (const a of MENU_ACTIONS) {
      if (silentOk.has(a)) continue
      useProjectStore.setState({ phase: 'none', showPicker })
      useUiStore.setState({ settingsOpen: false, settingsSection: null, shortcutHelpOpen: false, status: null })
      contactOpen.mockClear()
      showPicker.mockClear()
      const traceBefore = readDiagnosticTrace().length
      act(() => runMenuAction(a))
      const ui = useUiStore.getState()
      const responded =
        ui.settingsOpen ||
        ui.shortcutHelpOpen ||
        contactOpen.mock.calls.length > 0 ||
        showPicker.mock.calls.length > 0 ||
        isNeedProject()
      expect(responded, `${a} 在主页上点了没有任何回应`).toBe(true)
      if (isNeedProject()) {
        const last = readDiagnosticTrace().at(-1)
        expect(readDiagnosticTrace().length, a).toBe(traceBefore + 1)
        expect(last, a).toMatchObject({ type: 'menu.ignored', operation: a, project_phase: 'none' })
      }
    }
  })

  it('启动探测那一瞬（loading）被忽略的菜单不弹提示，只在诊断轨迹里记一笔', () => {
    useProjectStore.setState({ phase: 'loading' })
    useUiStore.setState({ status: null })
    act(() => runMenuAction('menu-save'))
    expect(useUiStore.getState().status).toBeNull()
    expect(readDiagnosticTrace().at(-1)).toMatchObject({ type: 'menu.ignored', operation: 'menu-save', project_phase: 'loading' })
  })

  it('设置 / 快捷键帮助 / 左右栏落到 uiStore 既有的 action', () => {
    act(() => runMenuAction('menu-settings'))
    expect(useUiStore.getState().settingsOpen).toBe(true)
    act(() => runMenuAction('menu-diagnostics'))
    expect(useUiStore.getState().settingsSection).toBe('diagnostics')
    act(() => runMenuAction('menu-shortcut-help'))
    expect(useUiStore.getState().shortcutHelpOpen).toBe(true)
    const left = useUiStore.getState().leftOpen
    act(() => runMenuAction('menu-toggle-left'))
    expect(useUiStore.getState().leftOpen).toBe(!left)
  })

  it('帮助 →「报告问题…」开应用内「联系作者」（有未读先看来信）；联系作者关着时退到设置页「诊断」', () => {
    useUiStore.setState({ settingsOpen: false })
    const setOpen = vi.fn()
    useContactStore.setState({ capability: { enabled: true, unread: 0 } as never, unread: 0, setOpen })
    act(() => runMenuAction('menu-contact-author'))
    expect(setOpen).toHaveBeenLastCalledWith(true, 'write')
    useContactStore.setState({ unread: 2 })
    act(() => runMenuAction('menu-contact-author'))
    expect(setOpen).toHaveBeenLastCalledWith(true, 'letters')
    expect(useUiStore.getState().settingsOpen).toBe(false)

    useContactStore.setState({ capability: null, unread: 0 })
    act(() => runMenuAction('menu-contact-author'))
    expect(setOpen).toHaveBeenCalledTimes(2)
    expect(useUiStore.getState().settingsOpen).toBe(true)
    expect(useUiStore.getState().settingsSection).toBe('diagnostics')
  })

  it('主页上（还没打开项目）「报告问题…」照样开联系作者；联系作者关着时开「发送问题反馈」（Codex #2822）', () => {
    useProjectStore.setState({ phase: 'none' })
    useUiStore.setState({ settingsOpen: false })
    const setOpen = vi.fn()
    useContactStore.setState({ capability: { enabled: true, unread: 0 } as never, unread: 0, setOpen })
    act(() => runMenuAction('menu-contact-author'))
    expect(setOpen).toHaveBeenLastCalledWith(true, 'write')

    const diagOpen = vi.fn()
    useContactStore.setState({ capability: null })
    useDiagSendStore.setState({ capability: { enabled: true } as never, setOpen: diagOpen })
    act(() => runMenuAction('menu-contact-author'))
    expect(diagOpen).toHaveBeenCalledWith(true)
    // 主页上直接开「发送问题反馈」，不绕道设置
    expect(useUiStore.getState().settingsOpen).toBe(false)
  })

  it('主页上（还没打开项目）「设置… / 检查更新… / 诊断」都开设置（来信 TVM-3W7D：以前点了毫无反应）', () => {
    useProjectStore.setState({ phase: 'none' })
    useUiStore.setState({ settingsOpen: false, settingsSection: null })
    act(() => runMenuAction('menu-settings'))
    expect(useUiStore.getState().settingsOpen).toBe(true)

    useUiStore.setState({ settingsOpen: false, settingsSection: null })
    act(() => runMenuAction('menu-check-updates'))
    expect(useUiStore.getState().settingsOpen).toBe(true)
    expect(useUiStore.getState().settingsSection).toBe('about')

    useUiStore.setState({ settingsOpen: false, settingsSection: null })
    act(() => runMenuAction('menu-diagnostics'))
    expect(useUiStore.getState().settingsOpen).toBe(true)
    expect(useUiStore.getState().settingsSection).toBe('diagnostics')
  })
})
