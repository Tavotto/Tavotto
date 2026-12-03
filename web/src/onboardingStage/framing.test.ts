/** 舞台取景的纯函数部分与守卫（`framing.ts`）。判据的主语：给定世界外框与那一段画布，算出的缩放与平移；画布自行适应后视口回到目标 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useViewportStore } from '@/store/viewportStore'
import { frameTarget, frameWhenSettled, holdFraming, resetFraming } from './framing'

afterEach(() => {
  resetFraming()
  vi.useRealTimers()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('frameTarget', () => {
  it('图宽取那一段的 82%（上限 720），中心落在那一段的中心', () => {
    const world = { x: 100, y: 50, w: 400, h: 300 }
    const region = { left: 100, right: 600, top: 0, bottom: 800 }
    const f = frameTarget(world, region)
    expect(f.zoom).toBeCloseTo(((600 - 100 - 40) * 0.82) / 400)
    const cx = f.panX + (world.x + world.w / 2) * f.zoom
    const cy = f.panY + (world.y + world.h / 2) * f.zoom
    expect(cx).toBeCloseTo(350)
    expect(cy).toBeCloseTo(400)
  })
  it('同样的输入永远同样的输出（没有时序）', () => {
    const a = frameTarget({ x: 0, y: 0, w: 300, h: 200 }, { left: 0, right: 2000, top: 0, bottom: 900 })
    const b = frameTarget({ x: 0, y: 0, w: 300, h: 200 }, { left: 0, right: 2000, top: 0, bottom: 900 })
    expect(a).toEqual(b)
    expect(a.zoom * 300).toBeCloseTo(720)
  })
})

describe('holdFraming', () => {
  it('没有目标时不干预；有目标后画布自行适应会被当场改回', async () => {
    const off = holdFraming()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, fitted: false })
    useViewportStore.setState({ zoom: 2, fitted: true })
    expect(useViewportStore.getState().zoom).toBe(2)
    off()
  })
})

describe('有目标之后，画布自行「适应」当场改回', () => {
  /** 画布可视区 800×600（屏幕左上角在 0,0），里面一张图：屏幕上的外框随视口（zoom / pan）换算，世界外框 (100, 50) 起 400×300 */
  const mountStage = () => {
    const stage = document.createElement('div')
    stage.setAttribute('data-canvas-stage', '')
    const fig = document.createElement('div')
    fig.setAttribute('data-object-id', 'p1')
    stage.append(fig)
    document.body.append(stage)
    const rect = (x: number, y: number, w: number, h: number) => ({ left: x, top: y, right: x + w, bottom: y + h, width: w, height: h, x, y, toJSON: () => ({}) }) as DOMRect
    vi.spyOn(stage, 'getBoundingClientRect').mockImplementation(() => rect(0, 0, 800, 600))
    vi.spyOn(fig, 'getBoundingClientRect').mockImplementation(() => {
      const { zoom, panX, panY } = useViewportStore.getState()
      return rect(panX + 100 * zoom, panY + 50 * zoom, 400 * zoom, 300 * zoom)
    })
  }
  const view = () => {
    const { zoom, panX, panY } = useViewportStore.getState()
    return { zoom, panX, panY }
  }
  /** 先跑一次 `frameWhenSettled` 定下目标（可视区 150ms 不变后量一次、设上），回这份目标 */
  const settle = () => {
    vi.useFakeTimers()
    mountStage()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    const region = { left: 0, right: 800, top: 0, bottom: 600 }
    const off = frameWhenSettled(() => region)
    vi.advanceTimersByTime(200)
    off()
    const want = frameTarget({ x: 100, y: 50, w: 400, h: 300 }, region)
    expect(view().zoom).toBeCloseTo(want.zoom)
    expect(view().panX).toBeCloseTo(want.panX)
    expect(view().panY).toBeCloseTo(want.panY)
    return view()
  }

  it.each([
    ['直接置 fitted（带别的缩放与平移）', () => useViewportStore.setState({ zoom: 2.4, panX: -300, panY: 40, fitted: true })],
    ['瞬时适应（fit）', () => useViewportStore.getState().fit(210, 297)],
    ['带补间的适应（fitAnimated，用户点「适应画布」）', () => useViewportStore.getState().fitAnimated(210, 297)],
    ['适应一块矩形（fitRect）', () => useViewportStore.getState().fitRect({ x: 0, y: 0, w: 500, h: 500 })],
  ])('%s：同一拍（同步）回到目标，之后几帧也不被补间带走', async (_, fitNow) => {
    const want = settle()
    const off = holdFraming()
    fitNow()
    // 同一拍：不等下一帧、不等微任务
    expect(view()).toEqual(want)
    // 之后：微任务与补间的几帧走完仍在目标上（补间要被掐掉，不能把视口拖回适应结果）
    await Promise.resolve()
    vi.advanceTimersByTime(1000)
    expect(view()).toEqual(want)
    expect(useViewportStore.getState().fitted).toBe(false)
    off()
  })
})
