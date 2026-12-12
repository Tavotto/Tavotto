/**
 * 视口缓动。
 *
 * 这里守的两条纪律，都是「加了动画反而更差」的典型死法：
 *
 * 1. **任何直接操纵都要掐断在飞的补间**。不掐的话补间与用户抢着写 zoom/pan，
 *    滚轮滚一下画面会在两个目标之间抖。
 * 2. **连按以补间的终点为基准**，不是以当前这一帧的中间值。否则连按三下 ⌘+
 *    只放大到「一下半」，用户以为按键丢了。
 *
 * 另外：滚轮 / 捏合（zoomAt）永远瞬时——跟手的东西加缓动就是变粘。
 */
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'

import { MAX_ZOOM, TOOLBAR_FIT_CLEARANCE, useViewportStore } from './viewportStore'
import { BASE_PX_PER_MM } from '@/lib/units'
import { emptyProject } from '@/types/document'
import { activateCanvas, createCanvasAndActivate } from './canvasSession'
import { useDocumentStore } from './documentStore'

const VIEW = { left: 0, top: 0, width: 800, height: 600 }

/**
 * 等补间真的停下来。**不能用固定延时**：jsdom 的 rAF 是 setTimeout 模拟的，
 * 一个文件里几十个定时器排队时它比真浏览器慢得多，写死 320ms 会量到一个
 * 「跑了 90%」的中间值——这种用例平时绿、CI 慢一点就红。
 */
async function settle(): Promise<void> {
  let last = ''
  for (let i = 0; i < 200; i++) {
    await new Promise((r) => setTimeout(r, 20))
    const { zoom, panX, panY } = useViewportStore.getState()
    const now = `${zoom}|${panX}|${panY}`
    if (now === last) return
    last = now
  }
  throw new Error('补间在 4s 内没有停下来')
}

function setReducedMotion(reduce: boolean) {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: reduce && q.includes('prefers-reduced-motion'),
    media: q,
    addEventListener() {},
    removeEventListener() {},
  }))
}

beforeEach(() => {
  setReducedMotion(false)
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0 })
  useViewportStore.getState().setViewRect(VIEW)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

const zoom = () => useViewportStore.getState().zoom

describe('setZoomCentered', () => {
  it('补间到目标，且以视口中心为锚点', async () => {
    useViewportStore.getState().setZoomCentered(2)
    await settle()
    expect(zoom()).toBeCloseTo(2, 6)
    // 锚在中心：中心那个点在世界坐标里没动
    const s = useViewportStore.getState()
    expect(s.panX).toBeCloseTo(400 - 400 * 2, 6)
    expect(s.panY).toBeCloseTo(300 - 300 * 2, 6)
  })

  it('reduced-motion：同步落终态，不等帧', () => {
    setReducedMotion(true)
    useViewportStore.getState().setZoomCentered(3)
    expect(zoom()).toBe(3)
  })
})

describe('zoomBy（顶栏 ± 与 ⌘±）', () => {
  it('连按以补间终点为基准累加，不会「吃掉」按键', async () => {
    const vp = useViewportStore.getState()
    vp.zoomBy(1.25)
    // 第一段还在飞的时候就按第二、第三下
    vp.zoomBy(1.25)
    vp.zoomBy(1.25)
    await settle()
    // 调用方写 setZoomCentered(zoom * 1.25) 的老写法在这里会停在 1.25
    expect(zoom()).toBeCloseTo(1.25 ** 3, 6)
  })

  it('缩小同样累加', async () => {
    const vp = useViewportStore.getState()
    vp.zoomBy(1 / 1.25)
    vp.zoomBy(1 / 1.25)
    await settle()
    expect(zoom()).toBeCloseTo(1 / 1.25 ** 2, 6)
  })

  it('连按到顶仍钳在 MAX_ZOOM', async () => {
    const vp = useViewportStore.getState()
    for (let i = 0; i < 30; i++) vp.zoomBy(1.25)
    await settle()
    expect(zoom()).toBe(MAX_ZOOM)
  })

  it('钳到 MAX_ZOOM', async () => {
    useViewportStore.getState().setZoomCentered(999)
    await settle()
    expect(zoom()).toBe(MAX_ZOOM)
  })

})

/**
 * `tweening`：补间在走时为真，落定或被掐断即假。舞台把它挂成 `data-view-tweening`，
 * e2e 等它消失再量几何（#720 的 posix-e2e：补间半路量「居中」偏了 3.5 px）。
 */
describe('tweening：补间在走 / 落定', () => {
  it('补间起步即为真，落定后为假', async () => {
    useViewportStore.getState().fitAnimated(100, 60)
    expect(useViewportStore.getState().tweening).toBe(true)
    await settle()
    expect(useViewportStore.getState().tweening).toBe(false)
  })

  it('直接操纵掐断补间：当场为假', () => {
    useViewportStore.getState().setZoomCentered(3)
    expect(useViewportStore.getState().tweening).toBe(true)
    useViewportStore.getState().zoomAt(1.1, 10, 10)
    expect(useViewportStore.getState().tweening).toBe(false)
  })

  it('reduced motion 下同步落终态，不留在「在走」', () => {
    setReducedMotion(true)
    useViewportStore.getState().fitAnimated(100, 60)
    expect(useViewportStore.getState().tweening).toBe(false)
  })
})

describe('直接操纵掐断补间', () => {
  it('滚轮缩放（zoomAt）掐断，且自己永远瞬时', async () => {
    useViewportStore.getState().setZoomCentered(4)
    useViewportStore.getState().zoomAt(2, 0, 0) // 滚轮插进来
    const afterWheel = zoom()
    expect(afterWheel).toBeCloseTo(2, 6) // 瞬时生效，没有缓动
    await settle()
    expect(zoom(), '补间被掐断后不该再把 zoom 拖向 4').toBeCloseTo(afterWheel, 6)
  })

  it('平移掐断', async () => {
    useViewportStore.getState().setZoomCentered(4)
    useViewportStore.getState().panBy(10, 10)
    const held = { ...useViewportStore.getState() }
    await settle()
    expect(zoom()).toBeCloseTo(held.zoom, 6)
    expect(useViewportStore.getState().panX).toBeCloseTo(held.panX, 6)
  })

  it('瞬时 fit 掐断（切画布/载入文档走它，必须一步到位）', async () => {
    useViewportStore.getState().setZoomCentered(8)
    useViewportStore.getState().fit(100, 100)
    const settled = zoom()
    await settle()
    expect(zoom()).toBeCloseTo(settled, 6)
  })
})

describe('revealRect', () => {
  it('把区域挪到视口中央（装得下就不改缩放）', async () => {
    useViewportStore.getState().revealRect({ x: 100, y: 50, w: 10, h: 10 })
    await settle()
    const s = useViewportStore.getState()
    // 区域中心应当落在视口中心
    expect(s.panX + 105 * BASE_PX_PER_MM * s.zoom).toBeCloseTo(400, 3)
    expect(s.panY + 55 * BASE_PX_PER_MM * s.zoom).toBeCloseTo(300, 3)
  })
})

/**
 * 舞台还没量到尺寸时收到的 `fit`（审计 T03）。
 *
 * 从 Project Picker 进工作台的那个空档里 `viewW/viewH` 还是 0，算不出缩放。
 * 改造前那一次 `fit` 就地丢掉，于是新项目沿用上一个项目留下的缩放——用户
 * 创建完项目第一件事是先把缩放调回来。现在它挂起，舞台第一次上报尺寸时补上。
 */
describe('挂起的适配（舞台还没量到尺寸）', () => {
  /** 回到「舞台未挂载」：视口尺寸为 0，且没有挂起的适配 */
  function unmounted() {
    useViewportStore.getState().setViewRect({ left: 0, top: 0, width: 0, height: 0 })
  }

  it('量不到视口时先记下来，第一次量到尺寸再适配', () => {
    unmounted()
    useViewportStore.setState({ zoom: 1.75, panX: 999, panY: 999 })
    useViewportStore.getState().fit(150, 100)
    // 还没量到尺寸：一个字段都不该动（此刻算出来的只能是错的）
    expect(zoom()).toBeCloseTo(1.75, 6)

    useViewportStore.getState().setViewRect(VIEW)
    const s = useViewportStore.getState()
    // 与「量到尺寸之后直接 fit」逐位相同
    const wPx = 150 * BASE_PX_PER_MM
    const hPx = 100 * BASE_PX_PER_MM
    const want = Math.min((800 - 72) / wPx, (600 - 72) / hPx)
    expect(s.zoom).toBeCloseTo(want, 6)
    expect(s.panX).toBeCloseTo((800 - wPx * want) / 2, 6)
    expect(s.panY).toBeCloseTo((600 - hPx * want) / 2, 6)
  })

  it('只补最后一次：连着切两份页面尺寸不同的文档，落在后一份上', () => {
    unmounted()
    useViewportStore.getState().fit(150, 100)
    useViewportStore.getState().fit(40, 30)
    useViewportStore.getState().setViewRect(VIEW)
    const wPx = 40 * BASE_PX_PER_MM
    const hPx = 30 * BASE_PX_PER_MM
    expect(zoom()).toBeCloseTo(
      Math.min(MAX_ZOOM, Math.min((800 - 72) / wPx, (600 - 72) / hPx)),
      6,
    )
  })

  /**
   * 适应模式跟着舞台走（审计 B01 / B17 / B57）：侧栏是在舞台量过一次尺寸之后
   * 才展开的，首次那一下按整窗宽度算出来的比例装不下画布——用户还没动过视口，
   * 尺寸变了就该按同一个取景框重算。
   */
  it('还在适应模式：之后再上报尺寸（侧栏展开 / 改窗口大小）按同一个取景框重算', () => {
    unmounted()
    useViewportStore.getState().fit(150, 100)
    useViewportStore.getState().setViewRect(VIEW)
    expect(useViewportStore.getState().fitted).toBe(true)
    useViewportStore.getState().setViewRect({ left: 0, top: 0, width: 1000, height: 700 })
    const wPx = 150 * BASE_PX_PER_MM
    const hPx = 100 * BASE_PX_PER_MM
    const want = Math.min((1000 - 72) / wPx, (700 - 72) / hPx)
    expect(zoom(), '舞台变大、仍在适应模式：重新适配').toBeCloseTo(want, 6)
    expect(useViewportStore.getState().panX).toBeCloseTo((1000 - wPx * want) / 2, 6)
  })

  it('只挪位置不改尺寸（页面滚动）不重算', () => {
    unmounted()
    useViewportStore.getState().fit(150, 100)
    useViewportStore.getState().setViewRect(VIEW)
    const held = { ...useViewportStore.getState() }
    useViewportStore.getState().setViewRect({ ...VIEW, left: 40, top: 30 })
    expect(zoom()).toBeCloseTo(held.zoom, 6)
    expect(useViewportStore.getState().panX).toBeCloseTo(held.panX, 6)
  })

  /**
   * 中间的直接操纵会退出适应模式：`zoomAt` 那些各自 `leaveFitMode()`。
   * 判据用**瞬时**的 `zoomAt`（带缓动的会在 fit 之后把 zoom 又写回目标值，
   * 于是就算适配照常执行断言也是绿的）。
   */
  it('用户动过视口之后：再上报尺寸不重新适配（视口是他的）', () => {
    unmounted()
    useViewportStore.getState().fit(150, 100)
    useViewportStore.getState().setViewRect(VIEW)
    useViewportStore.getState().zoomAt(1.5, 0, 0)
    expect(useViewportStore.getState().fitted).toBe(false)
    const held = zoom()
    useViewportStore.getState().setViewRect({ left: 0, top: 0, width: 1000, height: 700 })
    expect(zoom(), '用户动过就不该再被适配覆盖').toBeCloseTo(held, 6)
  })

  it('平移 / 定位 / 还原同样退出适应模式', async () => {
    useViewportStore.getState().fit(150, 100)
    expect(useViewportStore.getState().fitted).toBe(true)
    useViewportStore.getState().panBy(3, 3)
    expect(useViewportStore.getState().fitted).toBe(false)
    useViewportStore.getState().fitAnimated(150, 100)
    expect(useViewportStore.getState().fitted).toBe(true)
    useViewportStore.getState().revealRect({ x: 10, y: 10, w: 20, h: 20 })
    expect(useViewportStore.getState().fitted).toBe(false)
    useViewportStore.getState().fit(150, 100)
    useViewportStore.getState().restoreView({ zoom: 1, panX: 5, panY: 5 })
    expect(useViewportStore.getState().fitted).toBe(false)
    await settle()
  })

  /**
   * 判据要量的是「适配有没有被丢掉」，所以这里用**瞬时**的 `zoomAt`：
   * 换成带缓动的 `setZoomCentered` 会让补间在 fit 之后把 zoom 又写回目标值，
   * 于是就算适配照常执行，断言也是绿的——一条恒真的用例。
   */
  it('用户在量到尺寸之前自己动了缩放：挂起的适配作废', () => {
    unmounted()
    useViewportStore.getState().fit(150, 100)
    useViewportStore.getState().zoomAt(3, 0, 0)
    expect(zoom()).toBeCloseTo(3, 6)
    useViewportStore.getState().setViewRect(VIEW)
    expect(zoom(), '用户动过就不该再被适配覆盖').toBeCloseTo(3, 6)
  })
})

/**
 * 适应模式是**每张画布各自的**（Codex 对 #337 的评审）：切画布还原会话时
 * `restore()` 曾直接 `setState({ zoom, pan })`，`fitted` 与 `lastFit` 原样留着上一张
 * 画布的——从一张没会话（刚 fit 过）的画布切到一张存了自定义视口的画布，下一次
 * 侧栏开合 / 窗口缩放就按上一张的取景框重算，把用户还原出来的视口丢掉；反过来，
 * 离开时在适应模式的画布切回来却不在适应模式，侧栏一开又装不下（审计 B01 那一幕）。
 */
describe('切画布还原会话：适应模式跟着会话走', () => {
  const vp = () => useViewportStore.getState()
  const view = () => ({ zoom: vp().zoom, panX: vp().panX, panY: vp().panY })
  const fitFor = (w: number, h: number, pageW: number, pageH: number) => {
    const wPx = pageW * BASE_PX_PER_MM
    const hPx = pageH * BASE_PX_PER_MM
    const zoom = Math.min((w - 72) / wPx, (h - 72) / hPx)
    return { zoom, panX: (w - wPx * zoom) / 2, panY: (h - hPx * zoom) / 2 }
  }

  beforeEach(async () => {
    localStorage.clear()
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_vp')
    vp().setViewRect(VIEW)
  })

  it('切回存了自定义视口的画布：退出适应模式，之后舞台尺寸变化不再覆盖它', () => {
    const doc = useDocumentStore.getState()
    const c1 = doc.activeCanvasId
    const page = doc.doc.page
    // c1 上用户自己缩放过（不在适应模式），c2 是新画布——没会话，落进 fit
    vp().fit(page.w, page.h)
    vp().zoomAt(1.5, 0, 0)
    const custom = view()
    expect(vp().fitted).toBe(false)
    const c2 = createCanvasAndActivate()
    expect(vp().fitted).toBe(true)

    activateCanvas(c1)
    expect(view()).toEqual(custom)
    expect(vp().fitted, '还原出来的是用户自己的视口，不在适应模式').toBe(false)
    vp().setViewRect({ left: 0, top: 0, width: 1000, height: 700 })
    expect(view(), '侧栏开合 / 窗口缩放不许把还原出来的视口按别的画布的取景框重算').toEqual(custom)
    expect(c2).not.toBe(c1)
  })

  it('离开时在适应模式的画布切回来仍在适应模式，且按此刻的舞台尺寸重算', () => {
    const doc = useDocumentStore.getState()
    const c1 = doc.activeCanvasId
    const page = doc.doc.page
    vp().fit(page.w, page.h)
    expect(vp().fitted).toBe(true)
    createCanvasAndActivate()
    // 在 c2 上用户动过视口，舞台也变过尺寸
    vp().zoomAt(2, 0, 0)
    vp().setViewRect({ left: 0, top: 0, width: 1000, height: 700 })

    activateCanvas(c1)
    expect(vp().fitted, 'c1 离开时在适应模式，回来也在').toBe(true)
    const want = fitFor(1000, 700, page.w, page.h)
    expect(vp().zoom).toBeCloseTo(want.zoom, 6)
    expect(vp().panX).toBeCloseTo(want.panX, 6)
    expect(vp().panY).toBeCloseTo(want.panY, 6)
  })
})

/**
 * 取景任意矩形（加图后「页面 ∪ 那张图」）：落点按矩形算，舞台尺寸变了仍按同一块
 * 矩形重算——不能退回按 (0, 0) 起点的页面算（那样伸出页面左上的那截就出屏了）。
 */
describe('fitRectAnimated', () => {
  const expected = (vw: number, vh: number, r: { x: number; y: number; w: number; h: number }) => {
    const pad = 72
    const k = BASE_PX_PER_MM
    const z = Math.min((vw - pad) / (r.w * k), (vh - pad) / (r.h * k))
    return { zoom: z, panX: (vw - r.w * k * z) / 2 - r.x * k * z, panY: (vh - r.h * k * z) / 2 - r.y * k * z }
  }

  it('按矩形取景、进入适应模式；舞台变尺寸后按同一块矩形重算', () => {
    setReducedMotion(true)
    const rect = { x: -10, y: -5, w: 110, h: 70 }
    useViewportStore.getState().fitRectAnimated(rect)
    let want = expected(VIEW.width, VIEW.height, rect)
    let s = useViewportStore.getState()
    expect(s.fitted).toBe(true)
    expect(s.zoom).toBeCloseTo(want.zoom)
    expect(s.panX).toBeCloseTo(want.panX)
    expect(s.panY).toBeCloseTo(want.panY)

    useViewportStore.getState().setViewRect({ ...VIEW, width: 1100 })
    want = expected(1100, VIEW.height, rect)
    s = useViewportStore.getState()
    expect(s.zoom).toBeCloseTo(want.zoom)
    expect(s.panX).toBeCloseTo(want.panX)
    expect(s.panY).toBeCloseTo(want.panY)
  })

  it('同一刻连着两次取景：第一段补间还没走一帧就被第二次（落点 = 当前位置）接管，读数回到第二次的落点，不停在被掐断那段的终点', () => {
    const st = () => useViewportStore.getState()
    const page = { x: 0, y: 0, w: 150, h: 100 }
    setReducedMotion(true)
    st().fitRectAnimated(page) // 先停在排版取景上（瞬时）
    setReducedMotion(false)
    // 等价于点一下加了好几张图：先按单图取景（落点很大），紧接着又按排版取景（落点 = 当前位置）
    const here = { zoom: st().zoom, panX: st().panX, panY: st().panY }
    st().fitRectAnimated({ x: 40, y: 30, w: 30, h: 20 }) // 单图取景：补间开始，zoom 还没动
    expect(st().readoutZoom).toBeGreaterThan(here.zoom)
    st().fitRectAnimated(page) // 排版取景：落点就是 `here`
    expect({ zoom: st().zoom, panX: st().panX, panY: st().panY }).toEqual(here)
    expect(st().readoutZoom).toBeCloseTo(here.zoom)
  })

  // #706 评审 P2：会话只记 `fitted` 时，切走再切回按页面重新适配，伸出页面的那截图被裁掉，
  // 之后窗口缩放也只按页面算
  it('切画布标签再切回：仍按那块矩形取景；之后舞台变尺寸也按它重算', async () => {
    setReducedMotion(true)
    await useDocumentStore.getState().switchDocument(emptyProject(), 'd_fitrect')
    useViewportStore.getState().setViewRect(VIEW)
    const c1 = useDocumentStore.getState().activeCanvasId
    const { w, h } = useDocumentStore.getState().doc.page
    const rect = { x: -10, y: -5, w: w + 20, h: h + 10 } // 页面 ∪ 伸出左上的一张图
    useViewportStore.getState().fitRectAnimated(rect)

    const c2 = createCanvasAndActivate()
    expect(useViewportStore.getState().fitFrame(), '新画布取景的是页面').toBeNull()
    activateCanvas(c1)
    let want = expected(VIEW.width, VIEW.height, rect)
    let s = useViewportStore.getState()
    expect(s.fitted).toBe(true)
    expect(s.zoom).toBeCloseTo(want.zoom)
    expect(s.panX).toBeCloseTo(want.panX)
    expect(s.panY).toBeCloseTo(want.panY)

    useViewportStore.getState().setViewRect({ ...VIEW, width: 1100 })
    want = expected(1100, VIEW.height, rect)
    s = useViewportStore.getState()
    expect(s.zoom).toBeCloseTo(want.zoom)
    expect(s.panX).toBeCloseTo(want.panX)
    expect(s.panY).toBeCloseTo(want.panY)

    // 取景页面的那张画布回来仍按页面算，不沾 c1 的矩形
    activateCanvas(c2)
    want = expected(1100, VIEW.height, { x: 0, y: 0, w, h })
    expect(useViewportStore.getState().zoom).toBeCloseTo(want.zoom)
    expect(useViewportStore.getState().panX).toBeCloseTo(want.panX)
  })
})

/**
 * 适应取景给底部浮动工具条让位（#770 评审 P2）：竖版页高度受限时，页面底边必须落在工具条顶边
 * （舞台底边上方 52px）之上、再留 ≥ 8px 的缝；工具条隐藏（让位 0）时回到上下对称的留白。
 */
describe('适应取景：底部让位', () => {
  const TOOLBAR_TOP_FROM_BOTTOM = 52
  const GAP = 8
  const pageBottomPx = () => {
    const s = useViewportStore.getState()
    return s.panY + 280 * BASE_PX_PER_MM * s.zoom // 竖版页：150 × 280 mm
  }

  beforeEach(() => {
    useViewportStore.getState().setViewRect(VIEW)
  })
  afterEach(() => {
    useViewportStore.getState().setFitBottomClear(0)
  })

  it('有工具条：页面底边在工具条顶边之上，留 ≥ 间隙', () => {
    useViewportStore.getState().setFitBottomClear(TOOLBAR_FIT_CLEARANCE)
    useViewportStore.getState().fit(150, 280)
    expect(pageBottomPx()).toBeLessThanOrEqual(VIEW.height - TOOLBAR_TOP_FROM_BOTTOM - GAP + 0.01)
  })

  it('没有工具条：上下留白对称', () => {
    useViewportStore.getState().setFitBottomClear(0)
    useViewportStore.getState().fit(150, 280)
    const s = useViewportStore.getState()
    expect(VIEW.height - pageBottomPx()).toBeCloseTo(s.panY, 6)
  })

  it('适应模式里工具条出现 / 消失会按同一取景框重算', () => {
    useViewportStore.getState().fit(150, 280)
    const before = useViewportStore.getState().zoom
    useViewportStore.getState().setFitBottomClear(TOOLBAR_FIT_CLEARANCE)
    expect(useViewportStore.getState().zoom).toBeLessThan(before)
    expect(pageBottomPx()).toBeLessThanOrEqual(VIEW.height - TOOLBAR_TOP_FROM_BOTTOM - GAP + 0.01)
    useViewportStore.getState().setFitBottomClear(0)
    expect(useViewportStore.getState().zoom).toBeCloseTo(before, 9)
  })

  it('animated 与 fitRect 入口同样让位（同一个 fitTarget）', async () => {
    useViewportStore.getState().setFitBottomClear(TOOLBAR_FIT_CLEARANCE)
    useViewportStore.getState().fitAnimated(150, 280)
    await settle()
    expect(pageBottomPx()).toBeLessThanOrEqual(VIEW.height - TOOLBAR_TOP_FROM_BOTTOM - GAP + 0.01)
  })
})
