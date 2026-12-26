/**
 * 画布角标「位图原件 · 重新生成」（T-005）：单选一张有脚本、没动过的位图原件时才出；
 * 按钮交给 `redrawWithScript`（点了才跑脚本，打开项目 / 渲染画布都不跑）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const redraw = vi.hoisted(() => vi.fn(async () => true))
const fetchFacts = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (orig) => {
  const real = await orig<typeof import('@/lib/api')>()
  return { ...real, fetchRuntimeStatus: vi.fn(), fetchRuntimeAssets: vi.fn(), engineRender: vi.fn(), fetchPanelFontFacts: fetchFacts }
})
vi.mock('@/store/actions', async (orig) => ({
  ...(await orig<typeof import('@/store/actions')>()),
  redrawWithScript: redraw,
}))

import { t } from '@/i18n'
import { engineRender } from '@/lib/api'
import { PanelView } from '@/canvas/PanelView'
import { useKeyboard } from '@/hooks/useKeyboard'
import { useRenderStore } from '@/store/renderStore'
import { useAssetStore } from '@/store/assetStore'
import { usePdfFontFacts } from '@/store/pdfFontFacts'
import { useViewportStore } from '@/store/viewportStore'
import { setCurrentProjectId } from '@/lib/session'
import type { PanelInfo } from '@/lib/api'
import { useSelectionStore } from '@/store/selectionStore'
import { requireOne } from '@/test/requireOne'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const png = (extra: Partial<PanelObject> = {}): PanelObject => ({
  id: 'p1', type: 'panel', fileId: 'plot.png', fileKind: 'raster', script: 'figure.py', figureFrame: 1,
  nativeW: 127, nativeH: 81.28, pxW: 360, pxH: 230, x: 10, y: 10, w: 63, h: 47, overrides: [], ...extra,
})
const label = (key: string) => t(`panelBadge.${key}`, { ns: 'workspace' })

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  useRenderStore.getState().clear()
  useSelectionStore.getState().clear()
  useViewportStore.getState().setSpaceDown(false)
  redraw.mockClear()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

const show = (p: PanelObject) => act(() => root.render(<PanelView obj={p} />))
const select = (...ids: string[]) => act(() => useSelectionStore.getState().set(ids))
const button = () => host.querySelector<HTMLButtonElement>('[data-badge-redraw]')

describe('位图原件角标', () => {
  it('没选中不说；单选时说「位图原件」并给「重新生成」', () => {
    show(png())
    expect(button()).toBeNull()
    select('p1')
    show(png())
    expect(host.querySelector('[data-panel-badge]')?.textContent).toContain(label('bitmapOriginal'))
    expect(button()?.textContent).toBe(label('redraw'))
    expect(host.querySelector('[data-badge-hint]')?.getAttribute('title')).toBe(label('redrawHint'))
  })

  it('点按钮交给 redrawWithScript；画出角标本身不跑脚本', () => {
    select('p1')
    show(png())
    expect(engineRender).not.toHaveBeenCalled()
    act(() => button()!.click())
    expect(redraw).toHaveBeenCalledWith('p1')
  })

  it('点说明钮（data-badge-hint）展开/收起唯一说明气泡，整层隔离画布手势且不触发重新生成（#3621）', () => {
    const parentPointerDown = vi.fn()
    const parentClick = vi.fn()
    const parentDoubleClick = vi.fn()
    select('p1')
    act(() =>
      root.render(
        <div
          onPointerDown={parentPointerDown}
          onClick={parentClick}
          onDoubleClick={parentDoubleClick}
        >
          <PanelView obj={png()} />
        </div>,
      ),
    )

    const hintBtn = requireOne<HTMLButtonElement>(host, '[data-badge-hint]')
    expect(hintBtn.getAttribute('aria-expanded')).toBe('false')
    expect(document.querySelectorAll('[data-badge-hint-popover]')).toHaveLength(0)

    act(() => hintBtn.click())
    expect(hintBtn.getAttribute('aria-expanded')).toBe('true')
    const pop = requireOne<HTMLElement>(document, '[data-badge-hint-popover]')
    const shell = requireOne<HTMLElement>(document, '[data-popover]')
    expect(pop.textContent).toBe(label('redrawHint'))
    expect(redraw).not.toHaveBeenCalled()
    expect(parentClick).not.toHaveBeenCalled()

    // 整块浮层外壳（含 padding）与正文上的 pointerdown / click / dblclick 都不得冒泡到画布面板手势
    act(() => {
      shell.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true }))
      shell.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))
      shell.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }))
      pop.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }))
      hintBtn.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }))
    })
    expect(parentPointerDown).not.toHaveBeenCalled()
    expect(parentClick).not.toHaveBeenCalled()
    expect(parentDoubleClick).not.toHaveBeenCalled()

    act(() => hintBtn.click())
    expect(hintBtn.getAttribute('aria-expanded')).toBe('false')
    expect(document.querySelectorAll('[data-badge-hint-popover]')).toHaveLength(0)
  })

  it('聚焦说明钮（data-badge-hint）按 Space 不被画布平移快捷键截走（#3621）', () => {
    function Harness() {
      useKeyboard()
      return <PanelView obj={png()} />
    }
    select('p1')
    act(() => root.render(<Harness />))
    const hintBtn = requireOne<HTMLButtonElement>(host, '[data-badge-hint]')
    hintBtn.focus()

    const down = new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true, cancelable: true })
    act(() => {
      hintBtn.dispatchEvent(down)
    })
    expect(down.defaultPrevented).toBe(false)
    expect(useViewportStore.getState().spaceDown).toBe(false)

    // 先在画布上按住 Space 进入平移态，再切焦点到说明钮后松开 Space，平移态必须正常清除
    hintBtn.blur()
    act(() => {
      document.body.dispatchEvent(
        new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true, cancelable: true }),
      )
    })
    expect(useViewportStore.getState().spaceDown).toBe(true)

    hintBtn.focus()
    act(() => {
      hintBtn.dispatchEvent(
        new KeyboardEvent('keyup', { key: ' ', code: 'Space', bubbles: true, cancelable: true }),
      )
    })
    expect(useViewportStore.getState().spaceDown).toBe(false)
  })

  it('多选时不给', () => {
    select('p1', 'p2')
    show(png())
    expect(button()).toBeNull()
  })

  it.each<[string, Partial<PanelObject>]>([
    ['没脚本', { script: null }],
    ['带编辑', { overrides: [{ gid: 'axes_0.title', prop: 'text', value: 'x' }] }],
    ['矢量原件', { fileId: 'plot.pdf', fileKind: 'pdf' }],
  ])('%s：不给', (_name, extra) => {
    select('p1')
    show(png(extra))
    expect(button()).toBeNull()
  })
})

describe('PDF 原件：画布上没有角标，也不在后台问字体事实（2026-12-11）', () => {
  const pdf = (extra: Partial<PanelObject> = {}) => png({ fileId: 'plot.pdf', fileKind: 'pdf', pxW: undefined, pxH: undefined, ...extra })
  const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  beforeEach(() => {
    setCurrentProjectId('A')
    useAssetStore.setState({ byId: { 'plot.pdf': { id: 'plot.pdf', kind: 'pdf', mtime: 1, script: 'figure.py' } as unknown as PanelInfo } })
    usePdfFontFacts.getState().clear()
    fetchFacts.mockReset().mockResolvedValue({ id: 'plot.pdf', readable: true, type3: true, missing_glyphs: true })
  })

  it.each<[string, Partial<{ type3: boolean; missing_glyphs: boolean }>]>([
    ['Type 3', { type3: true, missing_glyphs: false }],
    ['缺字', { type3: true, missing_glyphs: true }],
  ])('单选一张 %s 的 PDF 原件：没有角标、没有「重新生成」，也不请求字体事实、不跑引擎', async (_name, facts) => {
    fetchFacts.mockResolvedValue({ id: 'plot.pdf', readable: true, ...facts })
    select('p1')
    show(pdf())
    await flush()
    expect(host.querySelector('[data-panel-badge]')).toBeNull()
    expect(button()).toBeNull()
    expect(fetchFacts).not.toHaveBeenCalled()
    expect(engineRender).not.toHaveBeenCalled()
  })

  it('引擎环境缺字、保留了原件（held）：同样没有任何角标', async () => {
    select('p1')
    show(pdf())
    act(() => usePdfFontFacts.getState().hold('plot.pdf'))
    await flush()
    expect(host.querySelector('[data-panel-badge]')).toBeNull()
    expect(button()).toBeNull()
  })
})

describe('窄面板上的角标不换行挤成竖排', () => {
  /** jsdom 没有布局：给整枚角标一个自然宽度、给面板一个屏幕宽度，再让组件重新量一次 */
  const withWidths = (natural: number, panelPx: number) => {
    const chip = () => host.querySelector<HTMLElement>('[data-panel-badge]')!
    Object.defineProperty(HTMLElement.prototype, 'scrollWidth', { configurable: true, get() { return (this as HTMLElement).hasAttribute('data-panel-badge') ? natural : 0 } })
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', { configurable: true, get() { return (this as HTMLElement).hasAttribute('data-state') ? { clientWidth: panelPx } : null } })
    return chip
  }
  afterEach(() => {
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollWidth
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).offsetParent
  })

  it('整枚放得下：文字、按钮、说明钮都在，不换行（nowrap）', () => {
    select('p1')
    const chip = withWidths(184, 640)
    show(png())
    expect(chip().className).toContain('whitespace-nowrap')
    expect(chip().hasAttribute('data-badge-compact')).toBe(false)
    expect(chip().textContent).toContain(label('bitmapOriginal'))
    expect(button()!.textContent).toBe(label('redraw'))
  })

  it('面板比整枚角标还窄：收成只有图标，按钮仍可点，完整文字留在悬停提示里', () => {
    select('p1')
    const chip = withWidths(184, 80)
    show(png())
    expect(chip().hasAttribute('data-badge-compact')).toBe(true)
    expect(chip().textContent).not.toContain(label('bitmapOriginal'))
    expect(chip().getAttribute('title')).toContain(label('bitmapOriginal'))
    expect(chip().getAttribute('title')).toContain(label('redraw'))
    act(() => button()!.click())
    expect(redraw).toHaveBeenCalledWith('p1')
  })
})
