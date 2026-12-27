/**
 * CanvasHud：画布左下角按需出现的浮层——2026-10-07 起**只有工具提示**（设计审计 §10.1）。拖动中的几何读数
 * 搬到了选区旁边（`canvas/MeasureChip`，用例在 `canvas/measureChip.test.tsx`）。
 *
 * 钉住的事实：
 *   1. 非交互 + 非选择工具：只显示工具提示，且对读屏器隐藏；它是一颗胶囊（单行浮动条）；
 *   2. 拖动进行中不说工具提示，也不再有任何读数盒；
 *   3. 非交互 + 选择工具：什么都不渲染。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { CanvasHud, HUD_NOTICE_GAP, hudLift, NotificationRail } from '@/components/StatusBar'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { formatMessage, literal, msg, setLocale } from '@/i18n'
import { requireOne } from '@/test/requireOne'
import { useNoticeRailStore } from '@/store/noticeRailStore'
import { useDocumentStore } from '@/store/documentStore'
import { useInteractionStore } from '@/store/interactionStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let container: HTMLDivElement
let root: Root

const mount = () => {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => root.render(<CanvasHud />))
}

beforeEach(async () => {
  localStorage.clear()
  useUiStore.setState({ tool: 'select' })
  useSelectionStore.getState().clear()
  useInteractionStore.getState().end()
  useInteractionStore.getState().setCursor(null)
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_hud')
})

afterEach(async () => {
  await act(async () => root.unmount())
  container.remove()
  useInteractionStore.getState().end()
  useInteractionStore.getState().setCursor(null)
  await setLocale('zh-CN')
})

describe('CanvasHud：只有工具提示', () => {
  it('非交互 + 绘制工具：只显示工具提示，对读屏器隐藏，是一颗胶囊', () => {
    useUiStore.setState({ tool: 'rect' })
    mount()
    expect(container.textContent).toBe('拖动绘制矩形；Esc 取消')
    const hud = container.querySelector<HTMLElement>('[data-canvas-hud]')!
    expect(hud.getAttribute('aria-hidden')).toBe('true')
    expect(hud.querySelector('p')!.className).toContain('rounded-full')
    // 与底部工具条、通知轨同一条中线
    expect(hud.className).toContain('items-center')
    expect(hud.className).toContain('inset-x-3')
  })

  it('拖动中：不说工具提示，也没有读数盒（读数在选区旁边）', () => {
    useUiStore.setState({ tool: 'rect' })
    mount()
    act(() => {
      useInteractionStore.getState().begin('draw')
      useInteractionStore.getState().setCursor({ x: 1, y: 2 })
    })
    expect(container.innerHTML).toBe('')
  })

  it('非交互 + 选择工具：什么都不渲染', () => {
    mount()
    expect(container.innerHTML).toBe('')
  })
})

describe('hudLift：底部通知轨有通知时，工具提示抬到通知上方', () => {
  it('没有通知 / 量不到容器：不抬（按工具条位置的缺省落）', () => {
    expect(hudLift(null, 800)).toBeNull()
    expect(hudLift(700, null)).toBeNull()
  })

  it('有通知：bottom = 容器底边 − 通知顶边 + 缝（提示的底边正好在通知顶边之上）', () => {
    expect(hudLift(790, 892)).toBe(892 - 790 + HUD_NOTICE_GAP)
  })

  it('通知顶边在容器底边之下（量的时机错开）：不给负数', () => {
    expect(hudLift(920, 892)).toBe(0)
  })
})

describe('通知轨的顶边：窗口尺寸变了要重量（读它的浮动胶囊才不会按旧位置避让）', () => {
  it('窗口变矮、通知没重渲染：resize 后共用的顶边跟着换', () => {
    let top = 600
    const orig = Element.prototype.getBoundingClientRect
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const r = orig.call(this)
      return this.hasAttribute('data-toast-layout') ? ({ ...r.toJSON?.(), top, bottom: top + 40 } as DOMRect) : r
    }
    try {
      container = document.createElement('div')
      document.body.appendChild(container)
      root = createRoot(container)
      act(() => useUiStore.getState().setStatus(literal('渲染完成')))
      act(() => root.render(<TooltipProvider><NotificationRail /></TooltipProvider>))
      expect(useNoticeRailStore.getState().top).toBe(600)
      top = 420 // 窗口变矮：通知跟着底边锚上移，但没有新的渲染
      act(() => window.dispatchEvent(new Event('resize')))
      expect(useNoticeRailStore.getState().top).toBe(420)
    } finally {
      Element.prototype.getBoundingClientRect = orig
      act(() => useUiStore.setState({ status: null }))
    }
  })
})

describe('NotificationRail 让开覆盖层的属性栏', () => {
  const railRight = (besideInspector: boolean) => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root.render(<TooltipProvider><NotificationRail besideInspector={besideInspector} /></TooltipProvider>))
    const rail = container.querySelector<HTMLElement>('[data-notification-rail]')!
    const v = rail.style.right
    act(() => root.unmount())
    container.remove()
    return v
  }

  afterEach(() => {
    act(() => useUiStore.setState({ layout: 'wide', rightOpen: true, rightPinned: null }))
  })

  it('窄窗口、属性栏覆盖着画布：画布列里的通知轨右边让出属性栏的宽度（QA-WIN-22：通知卡的按钮钻到属性栏底下）', () => {
    act(() => useUiStore.setState({ layout: 'narrow', rightOpen: true, rightPinned: null, rightWidth: 340 }))
    expect(railRight(true)).toBe('340px')
    // 选择页那一条（没有属性栏）不让
    expect(railRight(false)).toBe('')
  })

  it('属性栏停靠（宽窗口）或关着：不让，画布本来就跟着让位', () => {
    act(() => useUiStore.setState({ layout: 'wide', rightOpen: true, rightPinned: null, rightWidth: 340 }))
    expect(railRight(true)).toBe('')
    act(() => useUiStore.setState({ layout: 'narrow', rightOpen: false }))
    expect(railRight(true)).toBe('')
  })
})

describe('NotificationRail 让开右下角的准备卡 / 角标（QA 1207 P2-1）', () => {
  it('角标在场：轨的右边界收到角标左边；角标消失后恢复', async () => {
    const orig = Element.prototype.getBoundingClientRect
    const rect = (l: number, t: number, r: number, b: number) =>
      ({ left: l, top: t, right: r, bottom: b, width: r - l, height: b - t, x: l, y: t, toJSON: () => ({}) }) as DOMRect
    Element.prototype.getBoundingClientRect = function (this: Element) {
      if (this.hasAttribute('data-prep-pill')) return rect(825, 755, 1060, 790)
      if (this.hasAttribute('data-notification-rail')) return rect(364, 700, 1072, 850)
      return orig.call(this)
    }
    // jsdom 没有布局：offsetParent 恒为 null，这里让轨的「所在列」就是 body 里这个 wrapper
    const col = document.createElement('div')
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get: () => col })
    col.getBoundingClientRect = () => rect(364, 44, 1072, 854)
    document.body.appendChild(col)
    const pill = document.createElement('div')
    pill.setAttribute('data-prep-pill', '')
    document.body.appendChild(pill)
    try {
      container = document.createElement('div')
      document.body.appendChild(container)
      root = createRoot(container)
      act(() => root.render(<TooltipProvider><NotificationRail besideInspector /></TooltipProvider>))
      const rail = container.querySelector<HTMLElement>('[data-notification-rail]')!
      expect(rail.style.right).toBe(`${1072 - 825 + 8}px`)
      await act(async () => pill.remove())
      expect(rail.style.right).toBe('')
    } finally {
      Element.prototype.getBoundingClientRect = orig
      // @ts-expect-error 还原 jsdom 的原型属性
      delete HTMLElement.prototype.offsetParent
      pill.remove()
      col.remove()
    }
  })
})


describe('回执胶囊第二行带路径（导出落在哪个文件夹）', () => {
  it('「已保存到 {路径}」：句子原样、路径放进中间省略控件，路径完整留在 DOM（读屏）里', () => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root.render(<TooltipProvider><NotificationRail /></TooltipProvider>))
    act(() =>
      useUiStore.getState().setStatus(msg('export.exportedCount', { count: 2 }, 'dialogs'), 'done', {
        subline: msg('export.savedTo', undefined, 'dialogs'),
        sublinePath: 'C:\\Users\\王小明\\Desktop\\图',
      }),
    )
    const sub = requireOne(container.ownerDocument.body, '[data-toast-subline]')
    expect(sub.textContent).toContain('已保存到')
    requireOne(sub, '[data-middle-ellipsis="path"]')
    expect(sub.textContent).toContain('C:\\Users\\王小明\\Desktop\\图')
    act(() => useUiStore.setState({ status: null }))
  })
})

describe('打不开的 Origin 工程（错误提示带第二行）', () => {
  it('两行都完整显示、不截断，「复制详情」把两行一起带走', () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { clipboard: { writeText } }))
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root.render(<TooltipProvider><NotificationRail /></TooltipProvider>))
    const first = msg('canvasDrop.importFailed', { name: 'a.opju', reason: '' }, 'workspace')
    const second = msg('backend.origin_import_unsupported', undefined, 'errors')
    act(() => useUiStore.getState().setStatus(first, 'error', { subline: second }))
    const body = container.ownerDocument.body
    const sub = requireOne(body, '[data-toast-subline]')
    expect(sub.textContent).toBe('这份 Origin 工程中有暂不支持的设置，未能打开。原文件没有改动。')
    expect(sub.closest('.toast-stack')!.querySelector('.truncate')).toBeNull()
    act(() => (requireOne(body, '[data-copy-details]') as HTMLElement).click())
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('原文件没有改动。'))
    act(() => useUiStore.setState({ status: null }))
    vi.unstubAllGlobals()
  })
})

describe('带「详情」的提示里的文件名', () => {
  it('整段包成一块（不从名字中间折行），字符不变；不带详情的提示不包', () => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    act(() => root.render(<TooltipProvider><NotificationRail /></TooltipProvider>))
    const file = 'iris-edited.opju'
    const said = msg('topbar.originCopySaved', { file }, 'workspace')
    const body = container.ownerDocument.body
    act(() => useUiStore.getState().setStatus(said, 'info', { list: ['图例的字号'], sticky: true }))
    const kept = requireOne(body, '[data-keep]')
    expect(kept.textContent).toBe(file)
    expect(kept.className).toContain('inline-block')
    expect(kept.parentElement!.textContent).toBe(formatMessage(said))
    act(() => useUiStore.setState({ status: null }))
    act(() => useUiStore.getState().setStatus(said, 'info', { sticky: true }))
    expect(body.querySelector('.toast-stack[data-state="open"] [data-keep]')).toBeNull()
    act(() => useUiStore.setState({ status: null }))
  })
})
