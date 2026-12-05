/**
 * 画布工具搬家（2026-09-30 重设计 A1）：文字 / 标注 / 序号 / 适应从顶栏搬到画布底部的浮动工具条，
 * 缩放菜单搬到画布标签行，写回搬进「⋯」第一项。搬家不许丢入口，也不许换钩子：
 *
 *   * 浮动工具条里 `data-tool="select|text"`、`data-fit-canvas` 都在，点了生效；
 *   * 快速编辑（`mode === 'fast_edit'`）时工具条整个不在（与搬家前顶栏一样）；
 *   * 顶栏里不再有这几颗（一个入口只有一个家）；
 *   * 缩放菜单在标签行里、菜单里仍有「适应画布」；
 *   * 写回是「⋯」菜单第一项，计数 n 在项右侧、没内容时禁用并写出原因。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { CanvasTabs } from '@/components/CanvasTabs'
import { CanvasToolbar } from '@/components/CanvasToolbar'
import { TopBar } from '@/components/TopBar'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useOnboardingStore } from '@/store/onboardingStore'
import { useUiStore } from '@/store/uiStore'
import { NOTICE_FIT_ROOM, TOOLBAR_FIT_CLEARANCE, useViewportStore } from '@/store/viewportStore'
import { useWorkspaceStore } from '@/store/workspace'
import { emptyProject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

let root: Root
let host: HTMLDivElement

async function mount(node: React.ReactNode) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<TooltipProvider>{node}</TooltipProvider>)
  })
}

const q = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel)

beforeEach(async () => {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_toolbar')
  useUiStore.setState({ tool: 'select' })
  useWorkspaceStore.setState({ mode: 'layout' })
})

afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  useUiStore.setState({ tool: 'select' })
})

describe('浮动工具条', () => {
  it('带着 data-tool / data-fit-canvas 钩子：选择 / 文字 / 标注 / 钢笔 / 序号 / 适应一个不少', async () => {
    await mount(<CanvasToolbar />)
    const bar = q('[data-canvas-toolbar]')
    expect(bar, '浮动工具条没渲染').toBeTruthy()
    expect(bar!.querySelectorAll('[data-tool="select"]')).toHaveLength(1)
    expect(bar!.querySelectorAll('[data-tool="text"]')).toHaveLength(1)
    expect(bar!.querySelectorAll('[data-fit-canvas]')).toHaveLength(1)
    expect(bar!.querySelectorAll('[data-tool="pen"]')).toHaveLength(1)
    // 选择 / 文字 / 标注 ▾ / 钢笔与铅笔 ▾ / 序号 / 适应 = 六颗按钮
    expect(bar!.querySelectorAll('button')).toHaveLength(6)
  })

  it('点「文字」切到文字工具，再点一次回到选择；点「选择」回到选择', async () => {
    await mount(<CanvasToolbar />)
    const text = q('[data-tool="text"]')!
    await act(async () => text.click())
    expect(useUiStore.getState().tool).toBe('text')
    expect(text.getAttribute('data-active')).not.toBeNull()
    await act(async () => text.click())
    expect(useUiStore.getState().tool).toBe('select')
    await act(async () => text.click())
    await act(async () => q('[data-tool="select"]')!.click())
    expect(useUiStore.getState().tool).toBe('select')
  })

  it('点「适应」按页面尺寸取景（与 ⌘1 同一个动作）', async () => {
    await mount(<CanvasToolbar />)
    const calls: number[][] = []
    const real = useViewportStore.getState().fitAnimated
    useViewportStore.setState({ fitAnimated: (w: number, h: number) => void calls.push([w, h]) })
    try {
      await act(async () => q('[data-fit-canvas]')!.click())
    } finally {
      useViewportStore.setState({ fitAnimated: real })
    }
    const page = useDocumentStore.getState().doc.page
    expect(calls).toEqual([[page.w, page.h]])
  })

  it('取景给底部让位：排版 = 工具条那一档；单图编辑再多让一行通知（常驻的「已为编辑新建画布」+ 首次提示 + 渲染完成三条叠起来不盖住图下沿）', async () => {
    useWorkspaceStore.setState({ mode: 'layout' })
    await mount(<CanvasToolbar />)
    expect(useViewportStore.getState().fitBottomClear).toBe(TOOLBAR_FIT_CLEARANCE)
    await act(async () => useWorkspaceStore.setState({ mode: 'fast_edit' }))
    expect(useViewportStore.getState().fitBottomClear).toBe(TOOLBAR_FIT_CLEARANCE + NOTICE_FIT_ROOM)
    await act(async () => useWorkspaceStore.setState({ mode: 'layout' }))
    expect(useViewportStore.getState().fitBottomClear).toBe(TOOLBAR_FIT_CLEARANCE)
  })

  it('单图编辑时工具条也在（2026-10-21：单图编辑的舞台画着标注，可以画可以选）', async () => {
    useWorkspaceStore.setState({ mode: 'fast_edit' })
    await mount(<CanvasToolbar />)
    expect(q('[data-canvas-toolbar]')).not.toBeNull()
    expect(q('[data-tool]')).not.toBeNull()
  })
})

describe('顶栏里不再有搬走的入口', () => {
  it('没有文字 / 适应 / 写回按钮，但「⋯」钮在', async () => {
    await mount(<TopBar />)
    expect(q('[data-topbar] [data-tool]')).toBeNull()
    expect(q('[data-topbar] [data-fit-canvas]')).toBeNull()
    expect(q('[data-topbar] [data-zoom-menu]')).toBeNull()
    expect(q('[data-topbar] [data-write-back="open"]')).toBeNull()
    expect(q('[data-topbar] [data-more-menu]')).toBeTruthy()
    // 导出仍是顶栏唯一的锚点
    expect(q('[data-topbar] [data-onboarding-anchor="export"]')).toBeTruthy()
  })
})

describe('缩放菜单在画布标签行', () => {
  it('data-zoom-menu 在标签行里，且只有一个', async () => {
    await mount(<CanvasTabs />)
    expect(host.querySelectorAll('[data-zoom-menu]')).toHaveLength(1)
    expect(q('[data-zoom-readout]')).toBeTruthy()
  })
})

describe('写回在「⋯」菜单「文件」组', () => {
  const openMenu = async () => {
    const more = q('[data-more-menu]')!
    await act(async () => {
      more.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, ctrlKey: false }))
      more.click()
    })
  }
  const item = () => document.body.querySelector<HTMLElement>('[data-write-back-entry="menu"]')

  it('写回在「文件」小标题下；没有可写回内容时禁用，原因在 title 而不占第二行', async () => {
    await mount(<TopBar />)
    await openMenu()
    const menu = document.body.querySelector('[role="menu"]')
    expect(menu, '菜单没打开').toBeTruthy()
    // 菜单以分组小标题开头，禁用的写回不再占首位
    expect(menu!.firstElementChild).not.toBe(item())
    expect(menu!.firstElementChild!.getAttribute('role')).not.toBe('menuitem')
    expect(item()!.previousElementSibling).toBe(menu!.firstElementChild)
    expect(item()!.getAttribute('data-disabled')).not.toBeNull()
    expect(item()!.getAttribute('data-write-back')).toBe('open')
    expect(item()!.getAttribute('title')).toBeTruthy()
    expect(item()!.querySelectorAll('span.text-xs')).toHaveLength(0)
  })
})

describe('「⋯」菜单的「开始教程」与顶栏胶囊不重复', () => {
  const openMenu = async () => {
    const more = q('[data-more-menu]')!
    await act(async () => {
      more.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, ctrlKey: false }))
      more.click()
    })
  }
  const entry = () => document.body.querySelector('[data-onboarding-anchor="help-tutorial"]')

  it('胶囊在显示时菜单没有这一项；胶囊消失（记了看过）后才出现', async () => {
    useOnboardingStore.setState({ status: 'not_started', welcomeSeenAt: null, surface: 'none' })
    await mount(<TopBar />)
    expect(q('[data-tutorial-chip]')).toBeTruthy()
    await openMenu()
    expect(entry()).toBeNull()
    await act(async () => useOnboardingStore.setState({ welcomeSeenAt: Date.now() }))
    expect(q('[data-tutorial-chip]')).toBeNull()
    expect(entry()).toBeTruthy()
  })
})

/**
 * 工具与动作分两种外观（2026-10-07 设计审计 §10.1）：工具 = 32 圆形图标钮、激活 = 墨色实底 + aria-pressed；
 * 动作 = 28 带字 ghost 钮；中间一道竖线。条里 ←/→ 挪焦点（ARIA toolbar），鼠标点工具不拿焦点。
 * 主语：认 `data-tool` / `data-toolbar-item` / `data-fit-canvas`，判的是 aria-pressed 与按钮的 `h-8 / h-7` 档。
 */
describe('浮动工具条：工具 vs 动作', () => {
  it('工具 32 + aria-pressed，激活是墨色实底；动作 28', async () => {
    await mount(<CanvasToolbar />)
    const select = q('[data-tool="select"]')!
    const text = q('[data-tool="text"]')!
    expect(select.className).toContain('h-8')
    expect(select.getAttribute('aria-pressed')).toBe('true')
    expect(select.className).toContain('bg-ink')
    expect(text.getAttribute('aria-pressed')).toBe('false')
    expect(text.className).not.toContain('bg-ink')
    expect(q('[data-fit-canvas]')!.className).toContain('h-7')
    await act(async () => text.click())
    expect(q('[data-tool="text"]')!.getAttribute('aria-pressed')).toBe('true')
    expect(q('[data-tool="select"]')!.getAttribute('aria-pressed')).toBe('false')
  })

  it('条里 → / End 挪焦点，事件被认领（不推画布上的选中对象）', async () => {
    await mount(<CanvasToolbar />)
    const items = [...host.querySelectorAll<HTMLElement>('[data-toolbar-item]')]
    expect(items.length).toBe(6)
    items[0].focus()
    const ev = new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true })
    act(() => {
      items[0].dispatchEvent(ev)
    })
    expect(ev.defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(items[1])
    act(() => {
      items[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true }))
    })
    expect(document.activeElement).toBe(items[5])
  })

  // Codex #833：鼠标打开标注菜单、点「插入形状」——Radix 关菜单时默认把焦点还给触发器，下一个 ← / → 就被
  // 工具条吃掉（换焦点），推不动刚插入的形状。指针打开的回到打开前的焦点；键盘打开的照旧回到触发器
  describe('标注菜单关掉后的焦点', () => {
    // Radix FocusScope 在卸载后的 setTimeout(0) 里归还焦点；act 只保证 React 更新，
    // 菜单已移除不代表焦点已归还。固定并推进这一步，鼠标侧的否定断言也不能提前假绿。
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
    afterEach(async () => {
      try {
        await act(async () => { await vi.runOnlyPendingTimersAsync() })
      } finally {
        vi.useRealTimers()
      }
    })
    const trigger = () => q('[data-tool-menu="annotate"]')!
    const firstShape = () => document.body.querySelector<HTMLElement>('[data-mark-tool="triangle"]')!
    const shapes = () => (useUiStore.getState().tool === 'triangle' ? 1 : 0)

    it.each([
      ['焦点原在别处', true],
      ['焦点原在 body', false],
    ])('鼠标打开、选一个形状工具（%s）：焦点不落回触发器', async (_n, elsewhere) => {
      await mount(<CanvasToolbar />)
      const other = document.createElement('button')
      document.body.appendChild(other)
      if (elsewhere) other.focus()
      await act(async () => {
        trigger().dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, ctrlKey: false }))
      })
      expect(document.body.querySelector('[role="menu"]'), '菜单没打开').toBeTruthy()
      await act(async () => firstShape().click())
      await act(async () => { await vi.runOnlyPendingTimersAsync() })
      expect(document.body.querySelector('[role="menu"]')).toBeNull()
      expect(shapes()).toBe(1)
      expect(document.activeElement).not.toBe(trigger())
      if (elsewhere) expect(document.activeElement).toBe(other)
    })

    it('键盘打开、选一个形状工具：焦点回到触发器', async () => {
      await mount(<CanvasToolbar />)
      trigger().focus()
      await act(async () => {
        trigger().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
      })
      expect(document.body.querySelector('[role="menu"]'), '菜单没打开').toBeTruthy()
      await act(async () => firstShape().click())
      await act(async () => { await vi.runOnlyPendingTimersAsync() })
      expect(document.body.querySelector('[role="menu"]')).toBeNull()
      expect(shapes()).toBe(1)
      expect(document.activeElement).toBe(trigger())
    })
  })

  it('鼠标按下工具不拿焦点（点完「选择」接着按方向键是在微调对象）', async () => {
    await mount(<CanvasToolbar />)
    const ev = new MouseEvent('mousedown', { bubbles: true, cancelable: true })
    act(() => {
      q('[data-tool="select"]')!.dispatchEvent(ev)
    })
    expect(ev.defaultPrevented).toBe(true)
  })
})

describe('标注菜单：一张形状列表 + 预设；钢笔单独一格', () => {
  const openMenu = async () => {
    await mount(<CanvasToolbar />)
    await act(async () => {
      q('[data-tool-menu="annotate"]')!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, ctrlKey: false }))
    })
    return document.body.querySelector<HTMLElement>('[role="menu"]')!
  }

  it('十种形状同一组单选（都是拖画工具），有键位的带键位；没有「插入形状」那一段；预设在分隔线下面', async () => {
    const menu = await openMenu()
    const radios = [...menu.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
    expect(radios.map((r) => r.dataset.markTool)).toEqual([
      'arrow', 'line', 'rect', 'ellipse', 'triangle', 'diamond', 'polygon', 'star', 'brace', 'arc',
    ])
    expect(new Set(radios.map((r) => r.closest('[role="group"]')))).toHaveProperty('size', 1)
    expect(radios.find((r) => r.dataset.markTool === 'rect')!.textContent).toContain('R')
    expect(menu.querySelector('[data-insert-shape]')).toBeNull()
    expect(menu.textContent).not.toContain('插入形状')
    expect(menu.querySelector('[role="menuitemradio"][data-mark-tool="pen"]')).toBeNull()
    const presets = menu.querySelector<HTMLElement>('[data-perf-open-presets]')!
    expect(presets.previousElementSibling?.getAttribute('role')).toBe('separator')
    expect([...menu.querySelectorAll('[role="menuitem"]')]).toEqual([presets])
  })

  it('点三角形 = 切到三角形工具（拖着画），不在画布中心直接落一个', async () => {
    const menu = await openMenu()
    await act(async () => menu.querySelector<HTMLElement>('[data-mark-tool="triangle"]')!.click())
    expect(useUiStore.getState().tool).toBe('triangle')
    expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
  })

  it('钢笔与铅笔收在同一格（不多一颗一级按钮）：菜单里两把单选、带键位；选了就切过去，再选一次回到选择；格子显示正在用 / 上次用的那把', async () => {
    await mount(<CanvasToolbar />)
    const trigger = () => q('[data-tool-menu="path"]')!
    expect(trigger().getAttribute('data-tool')).toBe('pen')
    const open = async () => {
      await act(async () => {
        trigger().dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, ctrlKey: false }))
      })
      return document.body.querySelector<HTMLElement>('[role="menu"]')!
    }
    let menu = await open()
    // 点格子只打开菜单、不换工具（与「标注 ▾」同一个做法：整颗钮是菜单的触发器）
    expect(menu).toBeTruthy()
    expect(useUiStore.getState().tool).toBe('select')
    const radios = [...menu.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
    expect(radios.map((r) => r.dataset.pathTool)).toEqual(['pen', 'pencil'])
    expect(radios[0].textContent).toContain('P')
    expect(radios[1].textContent).toContain('N')
    await act(async () => radios[1].click())
    expect(useUiStore.getState().tool).toBe('pencil')
    expect(trigger().getAttribute('aria-pressed')).toBe('true')
    expect(trigger().getAttribute('data-tool')).toBe('pencil')
    menu = await open()
    await act(async () => menu.querySelector<HTMLElement>('[data-path-tool="pencil"]')!.click())
    expect(useUiStore.getState().tool).toBe('select')
    // 没在用时显示上次用的那把
    expect(trigger().getAttribute('data-tool')).toBe('pencil')
    // 快捷键切到钢笔：格子跟着换
    await act(async () => useUiStore.getState().setTool('pen'))
    expect(trigger().getAttribute('data-tool')).toBe('pen')
  })
})

/**
 * 按工具条实际放不放得下收成图标（2026-12-05，#2411：高级版「一键排版」出现后，1024 宽 + 属性栏覆盖层
 * 下带字放不下，右端几颗钻到属性栏底下）。jsdom 不排版：scrollWidth / clientWidth 打桩，ResizeObserver
 * 换成能手动触发的假实现。撤掉修法（只按窗口 < 900 收）这几条就红。
 */
describe('浮动工具条：放不下时收成图标', () => {
  const size = { barScroll: 400, barClient: 400, hostClient: 800 }
  let observers: Array<() => void> = []
  const props: Array<[object, string, PropertyDescriptor | undefined]> = []
  const stub = (obj: object, key: string, get: (this: HTMLElement) => number) => {
    props.push([obj, key, Object.getOwnPropertyDescriptor(obj, key)])
    Object.defineProperty(obj, key, { configurable: true, get })
  }
  const fire = async () => {
    await act(async () => observers.forEach((cb) => cb()))
  }
  /** 单例先断言恰好一个再读（web/AGENTS.md：不取首个匹配、不认 class） */
  const compact = () => {
    expect(host.querySelectorAll('[data-canvas-toolbar]')).toHaveLength(1)
    expect(host.querySelectorAll('[data-canvas-toolbar] [data-fit-canvas]')).toHaveLength(1)
    const labels = host.querySelectorAll('[data-canvas-toolbar] [data-fit-canvas] [data-toolbar-label]')
    expect(labels).toHaveLength(1)
    // 整条的名字层一齐收、一齐放：不许一部分收了一部分没收
    const states = new Set([...host.querySelectorAll('[data-canvas-toolbar] [data-toolbar-label]')].map((el) => el.getAttribute('data-toolbar-label')))
    expect(states.size).toBe(1)
    return labels[0].getAttribute('data-toolbar-label') === 'compact'
  }

  beforeEach(() => {
    observers = []
    vi.stubGlobal(
      'ResizeObserver',
      class {
        cb: () => void
        constructor(cb: () => void) {
          this.cb = cb
          observers.push(cb)
        }
        observe() {}
        disconnect() {
          observers = observers.filter((c) => c !== this.cb)
        }
      },
    )
    const isBar = (el: HTMLElement) => el.hasAttribute('data-canvas-toolbar')
    stub(HTMLElement.prototype, 'scrollWidth', function () {
      return isBar(this) ? size.barScroll : 0
    })
    stub(HTMLElement.prototype, 'clientWidth', function () {
      if (isBar(this)) return size.barClient
      return this.querySelector(':scope > [data-canvas-toolbar]') ? size.hostClient : 0
    })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    for (const [obj, key, desc] of props.splice(0).reverse()) {
      if (desc) Object.defineProperty(obj, key, desc)
      else delete (obj as Record<string, unknown>)[key]
    }
  })

  it('放得下时带字；放不下收成图标（名字仍在 aria-label）；回到够宽再展开，中间不来回跳', async () => {
    Object.assign(size, { barScroll: 400, barClient: 400, hostClient: 800 })
    await mount(<CanvasToolbar />)
    expect(q('[data-canvas-toolbar]')).not.toBeNull()
    expect(compact()).toBe(false)

    // 内容比条宽（max-width 卡住了）→ 收成图标
    Object.assign(size, { barScroll: 520, barClient: 460, hostClient: 484 })
    await fire()
    expect(compact()).toBe(true)
    expect(q('[data-fit-canvas]')!.getAttribute('aria-label')).toBeTruthy()

    // 收起后条变窄、不再溢出，但看得见的那段还容不下带字的整条（520）→ 保持收起，不跳回去
    Object.assign(size, { barScroll: 300, barClient: 300, hostClient: 530 })
    await fire()
    expect(compact()).toBe(true)

    // 够宽了（≥ 520 + 24 的边）→ 展开
    Object.assign(size, { hostClient: 560 })
    await fire()
    expect(compact()).toBe(false)
  })
})
