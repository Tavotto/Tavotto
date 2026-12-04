/** 舞台取景的纯函数部分与守卫（`framing.ts`）。判据的主语：给定世界外框与那一段画布，算出的缩放与平移；画布自行适应后视口回到目标 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useViewportStore } from '@/store/viewportStore'
import { frameTarget, frameWhenSettled, holdFraming, MAX_FRAME_ZOOM, MIN_FRAME_ZOOM, resetFraming, whenStable } from './framing'

afterEach(() => {
  unsubs.splice(0).forEach((u) => u())
  resetFraming()
  vi.useRealTimers()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

/**
 * 画布的 DOM：`[data-canvas-stage]` > 世界层 `[data-world-transform]`（style 里是**已经排进 DOM 的** translate / scale）> 图
 * （世界外框 (100, 50) 起 400×300）。`lag: false`：store 一变当场排进 DOM；`lag: true`：要等下一帧才排进去（WebView2 上
 * store 刚设、DOM 还没重排的那一帧）。外框都按世界层此刻 style 里的变换算
 */
function canvasDom({ stageW, lag = false }: { stageW: () => number; lag?: boolean }) {
  const stage = document.createElement('div')
  stage.setAttribute('data-canvas-stage', '')
  const layer = document.createElement('div')
  layer.setAttribute('data-world-transform', '')
  const fig = document.createElement('div')
  fig.setAttribute('data-object-id', 'p1')
  layer.append(fig)
  stage.append(layer)
  document.body.append(stage)
  const commit = () => {
    const { zoom, panX, panY } = useViewportStore.getState()
    layer.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`
  }
  commit()
  let pending = 0
  const unsub = useViewportStore.subscribe(() => {
    if (!lag) return commit()
    cancelAnimationFrame(pending)
    pending = requestAnimationFrame(commit)
  })
  const committed = () => {
    const m = /translate\(([-\d.e+]+)px, ([-\d.e+]+)px\) scale\(([-\d.e+]+)\)/.exec(layer.style.transform)!
    return { panX: Number(m[1]), panY: Number(m[2]), zoom: Number(m[3]) }
  }
  const rect = (x: number, y: number, w: number, h: number) => ({ left: x, top: y, right: x + w, bottom: y + h, width: w, height: h, x, y, toJSON: () => ({}) }) as DOMRect
  vi.spyOn(stage, 'getBoundingClientRect').mockImplementation(() => rect(0, 0, stageW(), 600))
  vi.spyOn(layer, 'getBoundingClientRect').mockImplementation(() => {
    const { panX, panY } = committed()
    return rect(panX, panY, 0, 0)
  })
  vi.spyOn(fig, 'getBoundingClientRect').mockImplementation(() => {
    const { zoom, panX, panY } = committed()
    return rect(panX + 100 * zoom, panY + 50 * zoom, 400 * zoom, 300 * zoom)
  })
  unsubs.push(unsub)
  return { unsub }
}
const unsubs: (() => void)[] = []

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
    canvasDom({ stageW: () => 800 })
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

describe('取景落定（每轮只写一次视口；精修那几刻 `stable`：连着两次量到同一个目标才报）', () => {
  const mount = () => {
    canvasDom({ stageW: () => useViewportStore.getState().viewW })
  }
  const region = () => ({ left: 0, right: useViewportStore.getState().viewW, top: 0, bottom: 600 })
  const target = () => frameTarget({ x: 100, y: 50, w: 400, h: 300 }, region())
  const zoom = () => useViewportStore.getState().zoom
  const fake = () => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] })

  it('落定之前不写视口（不逐帧跟随）；可视区收窄途中也不写；安静后一次设到位，只写一次', () => {
    fake()
    mount()
    useViewportStore.setState({ zoom: 1.77, panX: 0, panY: 0, viewW: 968, viewH: 600, fitted: true, tweening: false })
    const writes: number[] = []
    const unsub = useViewportStore.subscribe((st, prev) => {
      if (st.zoom !== prev.zoom) writes.push(st.zoom)
    })
    const done = vi.fn()
    const off = frameWhenSettled(region, done, 150, { stable: true })
    for (const w of [886, 731, 640, 628]) {
      useViewportStore.setState({ viewW: w })
      vi.advanceTimersByTime(16)
    }
    expect(writes).toEqual([])
    vi.advanceTimersByTime(400) // 两轮检查
    expect(done).toHaveBeenCalledTimes(1)
    expect(writes).toHaveLength(1)
    expect(zoom()).toBeCloseTo(target().zoom)
    unsub()
    off()
  })

  it('不带 stable：仍是安静一轮就设（其余几刻的老行为不变）', () => {
    fake()
    mount()
    useViewportStore.setState({ zoom: 1.77, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    const off = frameWhenSettled(region)
    expect(zoom()).toBe(1.77)
    vi.advanceTimersByTime(200)
    expect(zoom()).toBeCloseTo(target().zoom)
    off()
  })

  it('复核：已有目标、新目标与视口差不到 1% 时不写视口；差得多时照设', () => {
    fake()
    mount()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    let off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    const want = target()
    useViewportStore.setState({ zoom: want.zoom * 1.005, panX: want.panX + 1 })
    const before = { ...useViewportStore.getState() }
    off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    expect(useViewportStore.getState().zoom).toBe(before.zoom)
    expect(useViewportStore.getState().panX).toBe(before.panX)
    useViewportStore.setState({ zoom: want.zoom * 1.2 })
    off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    expect(zoom()).toBeCloseTo(want.zoom)
  })

  it('stable：图刚出现时右栏还没展开（可视区尺寸也还没变）：不把整宽那一档当成落定、也不写视口；右栏到位、连着两次一致才设并报', () => {
    fake()
    mount()
    useViewportStore.setState({ zoom: 1.77, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: true, tweening: false })
    let right = 800
    const done = vi.fn()
    const off = frameWhenSettled(() => ({ left: 0, right, top: 0, bottom: 600 }), done, 150, { stable: true })
    vi.advanceTimersByTime(160)
    expect(done).not.toHaveBeenCalled()
    expect(zoom()).toBe(1.77)
    right = 520 // 右栏滑进来（transform，可视区尺寸不变）
    vi.advanceTimersByTime(160)
    expect(done).not.toHaveBeenCalled()
    expect(zoom()).toBe(1.77)
    vi.advanceTimersByTime(160)
    expect(done).toHaveBeenCalledTimes(1)
    expect(zoom()).toBeCloseTo(frameTarget({ x: 100, y: 50, w: 400, h: 300 }, { left: 0, right: 520, top: 0, bottom: 600 }).zoom)
    off()
  })

  it('DOM 比 store 晚一帧排好（WebView2）：世界外框按已排进 DOM 的世界层换算，设一次就到位，之后不再变', () => {
    fake()
    useViewportStore.setState({ zoom: 1.59, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800, lag: true })
    const zooms: number[] = []
    const unsub = useViewportStore.subscribe((st, prev) => {
      if (st.zoom !== prev.zoom) zooms.push(st.zoom)
    })
    const off = frameWhenSettled(() => ({ left: 0, right: 520, top: 0, bottom: 600 }), undefined, 150, { stable: true })
    for (let i = 0; i < 300; i++) vi.advanceTimersByTime(16)
    // 可视区又变了一次（再落定一轮）：仍只按世界外框算，结果一样，不再写
    useViewportStore.setState({ viewH: 601 })
    for (let i = 0; i < 60; i++) vi.advanceTimersByTime(16)
    off()
    unsub()
    const want = frameTarget({ x: 100, y: 50, w: 400, h: 300 }, { left: 0, right: 520, top: 0, bottom: 600 })
    expect(zooms, zooms.join(' ')).toHaveLength(1)
    expect(zooms[0]).toBeCloseTo(want.zoom, 6)
  })

  it('算出来的缩放不在合理区间（量错了）：不设，视口留在原样，也不报落定', () => {
    fake()
    useViewportStore.setState({ zoom: 1.4, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800 })
    const done = vi.fn()
    const off = frameWhenSettled(() => ({ left: 0, right: 60, top: 0, bottom: 600 }), done, 150, { stable: true })
    vi.advanceTimersByTime(2000)
    off()
    expect(useViewportStore.getState().zoom).toBe(1.4)
    expect(done).not.toHaveBeenCalled()
    expect(MIN_FRAME_ZOOM).toBe(0.25)
    expect(MAX_FRAME_ZOOM).toBe(4)
  })
})

describe('whenStable：报「放好了」之前等画面稳定（CI：同一缩放下图宽 916 → 430 露在外面）', () => {
  const fake = () => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame', 'Date'] })
  const region = () => ({ left: 0, right: 520, top: 0, bottom: 600 })

  it('还在等副本（waiting 为真）时不报；等完、外框连着几帧不变才报', () => {
    fake()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800 })
    let off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    let waiting = true
    const done = vi.fn()
    off = whenStable(region, () => waiting, done)
    vi.advanceTimersByTime(500)
    expect(done).not.toHaveBeenCalled()
    waiting = false
    vi.advanceTimersByTime(16 * 6)
    expect(done).toHaveBeenCalledTimes(1)
    off()
  })

  it('视口还在补间时不报', () => {
    fake()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800 })
    const off0 = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off0()
    useViewportStore.setState({ tweening: true })
    const done = vi.fn()
    const off = whenStable(region, () => false, done)
    vi.advanceTimersByTime(500)
    expect(done).not.toHaveBeenCalled()
    useViewportStore.setState({ tweening: false })
    vi.advanceTimersByTime(16 * 6)
    expect(done).toHaveBeenCalledTimes(1)
    off()
  })

  it('稳定之后取景差过 1%（例如面板外框被改过）：在遮着的时候重新设上，再报', () => {
    fake()
    useViewportStore.setState({ zoom: 2.5, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800 })
    const done = vi.fn()
    const off = whenStable(region, () => false, done)
    vi.advanceTimersByTime(16 * 12)
    expect(done).toHaveBeenCalledTimes(1)
    expect(useViewportStore.getState().zoom).toBeCloseTo(frameTarget({ x: 100, y: 50, w: 400, h: 300 }, region()).zoom)
    off()
  })

  it('一直不稳定：到上限照常报', () => {
    fake()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800 })
    const done = vi.fn()
    const off = whenStable(region, () => true, done, 1000)
    vi.advanceTimersByTime(900)
    expect(done).not.toHaveBeenCalled()
    vi.advanceTimersByTime(200)
    expect(done).toHaveBeenCalledTimes(1)
    off()
  })
})
