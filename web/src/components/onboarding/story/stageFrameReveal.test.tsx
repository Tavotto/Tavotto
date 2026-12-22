/**
 * 外层画框换组（出图 → 精修）时凭什么露出舞台（`StageFrame`）。判据的主语：`[data-story-window]` 的不透明度——
 * 遮着（0）/ 露出（不是 0）。只认「这一刻」的落定消息；减少动态效果下没有淡出淡入，但照样遮到落定（≥200ms）或上限 `SWAP_MAX_MS`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { STAGE_READY, STAGE_SETTLED, type Moment } from '@/onboardingStage/protocol'
import { SWAP_MAX_MS, type StageCamera } from './stageCamera'
import { StageFrame } from './StageFrame'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

const reduce = (on: boolean) =>
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.includes('prefers-reduced-motion') ? on : false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))

beforeEach(() => {
  vi.useFakeTimers()
  host = document.createElement('div')
  document.body.append(host)
  vi.spyOn(host, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}) } as DOMRect)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const render = (moment: Moment, camera: StageCamera) =>
  act(() => root.render(<StageFrame moment={moment} preview={null} story="s" focus="none" target={null} pressing={false} camera={camera} live={moment === 'C' ? 'line_band' : null} />))
const fromStage = (data: unknown) => {
  const source = host.querySelector('iframe')!.contentWindow
  act(() => {
    window.dispatchEvent(new MessageEvent('message', { data, origin: window.location.origin, source }))
  })
}
const hidden = () => host.querySelector<HTMLElement>('[data-story-window]')!.style.opacity === '0'
/** 按 5ms 一段推进、每段各自 act：React 在每段之后就渲染、跑 effect（与真浏览器一样及时），不把整段攒到最后才渲染 */
const wait = (ms: number) => {
  for (let left = ms; left > 0; left -= 5) act(() => vi.advanceTimersByTime(Math.min(5, left)))
}

/** 停在出图站（舞台已报 ready、这一刻已落定），然后进精修站（换组：视口宽变了） */
const enterRefine = () => {
  render('B', 'figure')
  fromStage({ type: STAGE_READY })
  fromStage({ type: STAGE_SETTLED, moment: 'B' })
  wait(50)
  expect(hidden()).toBe(false)
  render('C', 'refine')
}

describe.each([
  ['减少动态效果', true, 0],
  ['普通动态', false, 130],
])('换组露出（%s）', (_, reduced, outMs) => {
  beforeEach(() => reduce(reduced))

  it('换组当场遮住；上一刻（出图）的落定不算数，没有这一刻的落定就一直遮到 `SWAP_MAX_MS` 上限', () => {
    enterRefine()
    expect(hidden()).toBe(true)
    fromStage({ type: STAGE_SETTLED, moment: 'B' }) // 晚到的上一刻落定
    wait(outMs + SWAP_MAX_MS - 10)
    expect(hidden()).toBe(true)
    wait(20)
    expect(hidden()).toBe(false)
  })

  it('这一刻的落定来得早：仍至少遮 200ms（从开始遮算起）；来得晚：收到后 40ms 内露出', () => {
    enterRefine()
    wait(outMs + 10)
    fromStage({ type: STAGE_SETTLED, moment: 'C' })
    wait(150)
    expect(hidden()).toBe(true)
    wait(100)
    expect(hidden()).toBe(false)
  })

  it('舞台收回落定（刚换图源、钉住那一帧还没摆好）：已报的落定不算数，一直遮着，重新报了才露出（issue #2712）', () => {
    enterRefine()
    wait(outMs + 10)
    fromStage({ type: STAGE_SETTLED, moment: 'C' })
    fromStage({ type: STAGE_SETTLED, moment: 'C', settled: false })
    wait(500)
    expect(hidden()).toBe(true)
    fromStage({ type: STAGE_SETTLED, moment: 'C' })
    wait(45)
    expect(hidden()).toBe(false)
  })

  it('落定消息晚到（600ms）：此前一直遮着，收到后一个轮询内露出', () => {
    enterRefine()
    wait(outMs + 600)
    expect(hidden()).toBe(true)
    fromStage({ type: STAGE_SETTLED, moment: 'C' })
    wait(45)
    expect(hidden()).toBe(false)
  })

  it('诊断属性：舞台报了落定 → data-reveal-by=settled；没报、兜底到点 → cap；都带换组起点到露出的毫秒数与舞台首次报到时间', () => {
    enterRefine()
    wait(outMs + 10)
    fromStage({ type: STAGE_SETTLED, moment: 'C' })
    wait(300)
    const win = () => host.querySelector<HTMLElement>('[data-story-window]')!
    expect(win().dataset.revealBy).toBe('settled')
    expect(Number(win().dataset.revealMs)).toBeGreaterThanOrEqual(200)
    expect(Number(win().dataset.stageFirstMs)).toBeGreaterThanOrEqual(0) // 换组起点之后第一次报到，不再是换组前那条 READY 的负数（issue #2712）
  })

  it('诊断属性：舞台一直不报这一刻的落定 → 到 SWAP_MAX_MS 兜底露出，data-reveal-by=cap', () => {
    enterRefine()
    wait(outMs + SWAP_MAX_MS + 20)
    expect(hidden()).toBe(false)
    const win = host.querySelector<HTMLElement>('[data-story-window]')!
    expect(win.dataset.revealBy).toBe('cap')
    expect(Number(win.dataset.revealMs)).toBeGreaterThanOrEqual(SWAP_MAX_MS)
  })
})

/** 舞台页比用户晚报 READY：用户已经在出图站点了「继续」进到精修站，这时才报到（慢机器、引擎压慢的真实顺序） */
describe.each([
  ['减少动态效果', true],
  ['普通动态', false],
])('首次就绪晚于换组（%s）', (_, reduced) => {
  beforeEach(() => reduce(reduced))
  const lateReady = () => {
    render('B', 'figure')
    wait(50)
    render('C', 'refine')
    wait(50)
    fromStage({ type: STAGE_READY })
  }

  it('舞台刚报 ready、这一刻还没落定：不露出（按真实可见性判：内联不透明度与 data-ready 都看）；落定后才露出', () => {
    lateReady()
    wait(500)
    expect(hidden()).toBe(true)
    fromStage({ type: STAGE_SETTLED, moment: 'B' }) // 上一刻的落定不算数
    wait(500)
    expect(hidden()).toBe(true)
    fromStage({ type: STAGE_SETTLED, moment: 'C' })
    wait(45)
    expect(hidden()).toBe(false)
    const win = host.querySelector<HTMLElement>('[data-story-window]')!
    expect(win.dataset.revealBy).toBe('settled')
  })

  it('舞台一直不落定：到 SWAP_MAX_MS 兜底露出，data-reveal-by=cap', () => {
    lateReady()
    wait(SWAP_MAX_MS - 10)
    expect(hidden()).toBe(true)
    wait(200)
    expect(hidden()).toBe(false)
    expect(host.querySelector<HTMLElement>('[data-story-window]')!.dataset.revealBy).toBe('cap')
  })
})
