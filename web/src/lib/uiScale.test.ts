import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const invoke = vi.fn()
vi.mock('@tauri-apps/api/core', () => ({ invoke: (...a: unknown[]) => invoke(...a) }))

const width = (w: number) => Object.defineProperty(window, 'innerWidth', { value: w, configurable: true, writable: true })
const shell = (on: boolean) => {
  if (on) Object.assign(window, { __TAURI_INTERNALS__: {} })
  else delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__
}

async function load() {
  const scale = await import('./uiScale')
  const ui = await import('@/store/uiStore')
  const vp = await import('@/store/viewportStore')
  return { ...scale, ui: ui.useUiStore, uiMod: ui, vp: vp.useViewportStore, shownZoom: vp.shownZoom }
}

beforeEach(() => {
  vi.resetModules()
  localStorage.clear()
  invoke.mockReset().mockResolvedValue(undefined)
  width(1440)
  shell(true)
})
afterEach(() => {
  shell(false)
  vi.useRealTimers()
})

describe('界面大小', () => {
  it('选一档：请壳缩放、写进偏好、生效倍率跟着变', async () => {
    const m = await load()
    m.ui.getState().setUiScale(125)
    await vi.waitFor(() => expect(m.appliedUiScale()).toBe(1.25))
    expect(invoke).toHaveBeenCalledWith('set_ui_scale', { percent: 125 })
    expect(JSON.parse(localStorage.getItem(m.uiMod.UI_PREFS_KEY)!).uiScale).toBe(125)
  })

  it('壳拒绝：选中的档弹回原处，生效倍率不动', async () => {
    invoke.mockRejectedValue(new Error('denied'))
    const m = await load()
    m.ui.getState().setUiScale(125)
    await vi.waitFor(() => expect(m.ui.getState().uiScale).toBe(100))
    expect(m.appliedUiScale()).toBe(1)
    expect(JSON.parse(localStorage.getItem(m.uiMod.UI_PREFS_KEY)!).uiScale).toBe(100)
  })

  it('存着不认识的档位按 100% 读；重置布局不动界面大小', async () => {
    localStorage.setItem('tavotto.ui', JSON.stringify({ prefsVersion: 3, uiScale: 300 }))
    const m = await load()
    expect(m.ui.getState().uiScale).toBe(100)
    m.ui.getState().setUiScale(110)
    m.ui.getState().resetLayoutPrefs()
    expect(m.ui.getState().uiScale).toBe(110)
  })

  it('1440 的窗口放大到 125%：属性栏仍固定；窗口本来就窄的照旧是浮层；用户选过的优先', async () => {
    const m = await load()
    await m.applyUiScale(125)
    width(1152)
    window.dispatchEvent(new Event('resize'))
    m.ui.getState().setLayout(m.uiMod.layoutFor(window.innerWidth))
    expect(m.ui.getState().layout).toBe('medium')
    expect(m.uiMod.isRightOverlay(m.ui.getState())).toBe(false)
    m.ui.setState({ rightPinned: false })
    expect(m.uiMod.isRightOverlay(m.ui.getState())).toBe(true)
    m.ui.setState({ rightPinned: null })
    await m.applyUiScale(100)
    expect(m.uiMod.isRightOverlay(m.ui.getState())).toBe(true)
  })

  it('换档时自己定过的视口：屏幕上的大小、位置与百分比都不变；「100%」仍是屏幕上的 100%', async () => {
    const m = await load()
    m.vp.setState({ zoom: 2, panX: 100, panY: 50, readoutZoom: 2, fitted: false, viewW: 800, viewH: 600 })
    await m.applyUiScale(125)
    const s = m.vp.getState()
    expect(s.zoom).toBeCloseTo(1.6)
    expect([s.panX * 1.25, s.panY * 1.25]).toEqual([100, 50])
    expect(m.shownZoom(s.readoutZoom)).toBeCloseTo(2)
    s.setView({ zoom: 0.01, panX: 0, panY: 0 })
    expect(m.shownZoom(m.vp.getState().zoom)).toBeCloseTo(0.25)
  })

  it('连点两档只认最后一次', async () => {
    const m = await load()
    let first!: () => void
    invoke.mockImplementationOnce(() => new Promise<void>((r) => (first = r)))
    const a = m.applyUiScale(125)
    await vi.waitFor(() => expect(first).toBeTypeOf('function'))
    await m.applyUiScale(110)
    first()
    await a
    expect(m.appliedUiScale()).toBe(1.1)
  })

  it('菜单弹出位置折回窗口逻辑像素', async () => {
    Object.assign(window, { __TAVOTTO_WINDOW_CHROME__: 'menu-button' })
    const m = await load()
    await m.applyUiScale(125)
    const { showDesktopAppMenu } = await import('./desktop')
    await showDesktopAppMenu(8, 44)
    expect(invoke).toHaveBeenLastCalledWith('show_app_menu', { x: 10, y: 55 })
    delete (window as unknown as Record<string, unknown>).__TAVOTTO_WINDOW_CHROME__
  })

  it('开机：放大档等壳完成；壳没回应也会到点放行；浏览器不碰壳', async () => {
    localStorage.setItem('tavotto.ui', JSON.stringify({ uiScale: 125 }))
    let m = await load()
    await m.bootUiScale()
    expect(m.appliedUiScale()).toBe(1.25)

    vi.resetModules()
    m = await load()
    invoke.mockImplementation(() => new Promise(() => {}))
    vi.useFakeTimers()
    let done = false
    void m.bootUiScale().then(() => (done = true))
    await vi.advanceTimersByTimeAsync(m.BOOT_SCALE_TIMEOUT_MS + 1)
    expect(done).toBe(true)

    shell(false)
    invoke.mockClear()
    await m.bootUiScale()
    expect(invoke).not.toHaveBeenCalled()
  })
})
