/** 舞台取景的纯函数部分与守卫（`framing.ts`）。判据的主语：给定世界外框与那一段画布，算出的缩放与平移；画布自行适应后视口回到目标 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useViewportStore } from '@/store/viewportStore'
import { frameTarget, frameWhenSettled, holdFraming, MAX_FRAME_ZOOM, MIN_FRAME_ZOOM, resetFraming } from './framing'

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

describe('eager：精修那几刻不等落定，画布一直在精修站的取景上（Lab 打包版：进站 177%、几秒后缩到 142%）', () => {
  /** 同上：可视区左上角 (0,0)、宽随 `viewW` 变；世界外框 (100, 50) 起 400×300 的一张图 */
  const mount = () => {
    canvasDom({ stageW: () => useViewportStore.getState().viewW })
  }

  const region = () => ({ left: 0, right: useViewportStore.getState().viewW, top: 0, bottom: 600 })
  const target = () => frameTarget({ x: 100, y: 50, w: 400, h: 300 }, region())
  const zoom = () => useViewportStore.getState().zoom

  it('挂上的下一帧就设上目标（不等 150 ms 落定）；可视区每变一次下一帧跟上；落定只回调、不再变', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] })
    mount()
    useViewportStore.setState({ zoom: 1.77, panX: 0, panY: 0, viewW: 968, viewH: 600, fitted: true, tweening: false })
    const done = vi.fn()
    const off = frameWhenSettled(region, done, 150, { eager: true })
    // 不等 150 ms：下一帧（DOM 排好那一帧）
    vi.advanceTimersByTime(16)
    expect(zoom()).toBeCloseTo(target().zoom)
    expect(useViewportStore.getState().fitted).toBe(false)
    // 右栏展开、可视区收窄：每一步当场跟上
    for (const w of [886, 731, 640, 628]) {
      useViewportStore.setState({ viewW: w })
      vi.advanceTimersByTime(16)
      expect(zoom()).toBeCloseTo(target().zoom)
    }
    const settledZoom = zoom()
    const writes: number[] = []
    const unsub = useViewportStore.subscribe((s) => writes.push(s.zoom))
    vi.advanceTimersByTime(400) // eager：连着两次检查量到同一个目标才算落定
    expect(done).toHaveBeenCalledTimes(1)
    expect(writes).toEqual([]) // 落定那次是复核：与此刻视口一致，不再写
    expect(zoom()).toBe(settledZoom)
    unsub()
    off()
  })

  it('不带 eager：仍是等落定后才设（其余几刻的老行为不变）', () => {
    vi.useFakeTimers()
    mount()
    useViewportStore.setState({ zoom: 1.77, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    const off = frameWhenSettled(region)
    expect(zoom()).toBe(1.77)
    vi.advanceTimersByTime(200)
    expect(zoom()).toBeCloseTo(target().zoom)
    off()
  })

  it('复核：已有目标、新目标与视口差不到 1% 时不写视口；差得多时照设', () => {
    vi.useFakeTimers()
    mount()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    let off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    const want = target()
    // 视口被挪了不到 1%（例如换源时的一点舍入）：复核不动它
    useViewportStore.setState({ zoom: want.zoom * 1.005, panX: want.panX + 1 })
    const before = { ...useViewportStore.getState() }
    off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    expect(useViewportStore.getState().zoom).toBe(before.zoom)
    expect(useViewportStore.getState().panX).toBe(before.panX)
    // 差得多：照设
    useViewportStore.setState({ zoom: want.zoom * 1.2 })
    off = frameWhenSettled(region)
    vi.advanceTimersByTime(200)
    off()
    expect(zoom()).toBeCloseTo(want.zoom)
  })

  it('图刚出现时右栏还没展开（可视区尺寸也还没变）：不把那一档当成落定，等右栏到位、连着两次量到同一个目标才报', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] })
    mount()
    useViewportStore.setState({ zoom: 1.77, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: true, tweening: false })
    let right = 800 // 右栏还在屏外：可放图的那一段是整宽
    const done = vi.fn()
    const off = frameWhenSettled(() => ({ left: 0, right, top: 0, bottom: 600 }), done, 150, { eager: true })
    vi.advanceTimersByTime(160) // 第一次检查：量到整宽那一档，只记下、不报
    expect(done).not.toHaveBeenCalled()
    right = 520 // 右栏滑进来（transform，可视区尺寸不变）
    vi.advanceTimersByTime(160)
    expect(done).not.toHaveBeenCalled() // 和上一次不一样：再等一轮
    vi.advanceTimersByTime(160)
    expect(done).toHaveBeenCalledTimes(1)
    expect(zoom()).toBeCloseTo(frameTarget({ x: 100, y: 50, w: 400, h: 300 }, { left: 0, right: 520, top: 0, bottom: 600 }).zoom)
    off()
  })

  it('DOM 比 store 晚一帧排好（WebView2）：逐帧跟随不振荡、不发散，收敛到目标；缩放始终在合理区间', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] })
    useViewportStore.setState({ zoom: 1.59, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800, lag: true })
    let right = 800
    const zooms: number[] = []
    const unsub = useViewportStore.subscribe((st) => zooms.push(st.zoom))
    const off = frameWhenSettled(() => ({ left: 0, right, top: 0, bottom: 600 }), undefined, 150, { eager: true })
    // 右栏一帧帧滑进来（可视区尺寸不变），之后再看几秒（Lab：钉住的那几秒里逐帧取景）
    for (let i = 0; i < 300; i++) {
      if (right > 520) right -= 14
      vi.advanceTimersByTime(16)
    }
    off()
    unsub()
    const want = frameTarget({ x: 100, y: 50, w: 400, h: 300 }, { left: 0, right, top: 0, bottom: 600 })
    expect(zooms.every((z) => z >= MIN_FRAME_ZOOM && z <= MAX_FRAME_ZOOM), zooms.join(' ')).toBe(true)
    expect(useViewportStore.getState().zoom).toBeCloseTo(want.zoom, 2)
    // 右栏只往一个方向动：目标缩放只该一路变小，不来回
    const turns = zooms.slice(1).filter((z, i) => (i > 0 ? Math.sign(z - zooms[i]!) !== Math.sign(zooms[i]! - zooms[i - 1]!) : false)).length
    expect(turns, zooms.map((z) => z.toFixed(3)).join(' ')).toBe(0)
  })

  it('算出来的缩放不在合理区间（量错了）：不设，视口留在原样', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] })
    useViewportStore.setState({ zoom: 1.4, panX: 0, panY: 0, viewW: 800, viewH: 600, fitted: false, tweening: false })
    canvasDom({ stageW: () => 800 })
    const done = vi.fn()
    // 取景区域只剩 60px 宽：目标缩放 = (60 − 40) × 0.82 / 400 ≈ 4%
    const off = frameWhenSettled(() => ({ left: 0, right: 60, top: 0, bottom: 600 }), done, 150, { eager: true })
    vi.advanceTimersByTime(2000)
    off()
    expect(useViewportStore.getState().zoom).toBe(1.4)
    expect(done).not.toHaveBeenCalled()
  })
})
