/**
 * 对比舞台的玻璃（ADR 0206 修订 2026-12-22）：画得了时换成玻璃板 + 蒙版，画不了时一处不差地退回分隔线与细框。
 * jsdom 没有画布：这里给一份只够走通流程的假画布与假图，像素对不对在 `lib/glassLens.test.ts`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { queryAllOf, queryAtMostOne, requireOne } from '../../test/requireOne'
import type { GroupView } from './changePlanModel'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const W = 400
const H = 200
let reduceMotion = false
let reduceTransparency = false
let root: Root
let host: HTMLElement
let Stage: typeof import('./CompareStage').CompareStage
let TooltipProvider: typeof import('../ui/Tooltip').TooltipProvider

beforeEach(async () => {
  vi.resetModules()
  reduceMotion = true
  reduceTransparency = false
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('transparency') ? reduceTransparency : q.includes('motion') ? reduceMotion : false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
  vi.stubGlobal('Image', class {
    onload: (() => void) | null = null
    naturalWidth = W
    naturalHeight = H
    set src(_: string) {
      queueMicrotask(() => this.onload?.())
    }
  })
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(W)
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(H)
  const px = (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation((() => ({ fillRect() {}, drawImage() {}, putImageData() {}, getImageData: (_x: number, _y: number, w: number, h: number) => px(w, h), createImageData: px })) as never)
  Stage = (await import('./CompareStage')).CompareStage
  TooltipProvider = (await import('../ui/Tooltip')).TooltipProvider
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const g = (key: string, x: number, size = 0.1, extra: object = {}): GroupView =>
  ({ key, summary: key, reviewers: [], commentNumbers: [], fromNote: false, boxes: [{ before: [x, 0.3, size, size], after: [x, 0.6, size, size], ...extra }] }) as GroupView
const show = async (over: Partial<Parameters<typeof Stage>[0]> = {}) => {
  await act(async () =>
    root.render(
      <TooltipProvider>
        <Stage before="/b.png" after="/a.png" aspect={2} mode="slide" groups={[g('g1', 0.1), g('g2', 0.6)]} activeId={null} {...over} />
      </TooltipProvider>,
    ),
  )
}
const one = (s: string) => requireOne(host, s)
const none = (s: string) => expect(queryAtMostOne(host, s)).toBeNull()
const windows = () => queryAllOf(host, '[data-glass-window]').length
const KNOB = '[data-change-plan-knob]'

it('滑动：玻璃板与图等大、左缘在分隔线，裁切与它同一条边；默认不蒙，图面干净', async () => {
  await show()
  expect(one('[data-glass-slab]').style.transform).toBe(`translateX(${W / 2}px)`)
  expect(one('img[src="/a.png"]').style.clipPath).toContain(`${W / 2}px`)
  expect(one(KNOB).hasAttribute('data-glass-knob')).toBe(true)
  none('[data-change-plan-mask]')
})

it('滑动：点清单里一组 = 只开那几处的窗、不再叠蓝框；留边距那一处不开窗', async () => {
  await show({ activeId: 'g1' })
  expect(windows()).toBe(2)
  expect(one('[data-change-plan-box="g1"]').className).toContain('opacity-0')
  await show({ activeId: 'g1', groups: [g('g1', 0.1, 0.1, { room: true })] })
  none('[data-change-plan-mask]')
})

it('切换：默认全部改动开窗，悬停一组只剩那一组；改动占大半张图就不蒙、退回细框', async () => {
  await show({ mode: 'toggle' })
  expect(windows()).toBe(4)
  await show({ mode: 'toggle', activeId: 'g2' })
  expect(windows()).toBe(2)
  const big = { ...g('big', 0), boxes: [{ before: [0, 0, 0.9, 0.9], after: [0, 0, 0.9, 0.9] }] } as GroupView
  await show({ mode: 'toggle', activeId: 'big', groups: [big] })
  none('[data-change-plan-mask]')
  expect(one('[data-change-plan-box="big"]').className).toContain('opacity-100')
})

it('系统开了「减少透明度」：没有玻璃与蒙版，分隔线、圆把手与细框照旧', async () => {
  reduceTransparency = true
  await show({ activeId: 'g1' })
  none('[data-glass-slab]')
  none('[data-change-plan-mask]')
  expect(one(KNOB).className).toContain('size-[26px]')
  expect(one('[data-change-plan-box="g1"]').className).toContain('opacity-100')
})

it('入场：从右侧滑到一半，途中按方向键立即停在用户的位置；读数不跟着动画跳', async () => {
  reduceMotion = false
  const frames: FrameRequestCallback[] = []
  vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => frames.push(f))
  vi.stubGlobal('cancelAnimationFrame', () => {})
  await show()
  const left = () => one('[data-change-plan-divider]').style.left
  expect(left()).toBe('100%')
  await act(async () => frames.splice(0).forEach((f) => f(performance.now() + 100)))
  expect(parseFloat(left())).toBeLessThan(100)
  expect(parseFloat(left())).toBeGreaterThan(50)
  expect(one(KNOB).getAttribute('aria-valuenow')).toBe('50')
  await act(async () => void one(KNOB).dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true })))
  expect(left()).toBe('0%')
  await act(async () => frames.splice(0).forEach((f) => f(performance.now() + 5000)))
  expect(left()).toBe('0%')
})
