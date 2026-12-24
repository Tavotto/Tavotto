import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { statusDismissTimer, useUiStore } from '@/store/uiStore'
import { NotificationRail } from './StatusBar'
import { STACK_GAP, STACK_PEEK, stackOrder, stackPlaces } from './toastStack'

let root: Root
let host: HTMLElement
beforeEach(() => {
  vi.useFakeTimers()
  useUiStore.getState().setStatus(null)
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  act(() => root.render(<NotificationRail />))
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  useUiStore.getState().setStatus(null)
  vi.useRealTimers()
})

const toast = (tone: string) => host.querySelector<HTMLElement>(`[data-status-tone="${tone}"][data-state="open"]`)!
const say = (text: string, tone?: 'error') => act(() => useUiStore.getState().setStatus(literal(text), tone))
const pointer = (type: 'pointerover' | 'pointerout', el: HTMLElement) =>
  act(() => void el.dispatchEvent(new MouseEvent(type, { bubbles: true, relatedTarget: document.body })))

it('收拢：后面那条只露一道边，且不比前面宽；展开：一条接一条、留缝', () => {
  const sizes = [{ w: 200, h: 36 }, { w: 500, h: 52 }, { w: 100, h: 36 }]
  const folded = stackPlaces(sizes, false)
  folded.forEach((p, d) => expect(-p.y + sizes[d].h * p.sy).toBeCloseTo(36 + STACK_PEEK * d))
  expect(500 * folded[1].sx).toBeLessThan(200)
  expect(stackPlaces(sizes, true).map((p) => -p.y)).toEqual([0, 36 + STACK_GAP, 36 + 52 + 2 * STACK_GAP])
})

it('错误排在不会自己走的提示前面，只让几秒就走的普通提示', () => {
  expect(stackOrder(1, { error: true })).toBeGreaterThan(stackOrder(9, {}))
  expect(stackOrder(1, { urgent: true, error: true })).toBeGreaterThan(stackOrder(9, { error: true }))
  expect(stackOrder(9, { passing: true })).toBeGreaterThan(stackOrder(10, { error: true }))
})

it('普通提示走了，错误自己回到最前面', () => {
  say('磁盘空间不足', 'error')
  say('已撤销')
  expect(toast('info').dataset.stack).toBe('front')
  expect(toast('error').dataset.stack).toBe('back')
  act(() => void vi.advanceTimersByTime(6000))
  expect(toast('error').dataset.stack).toBe('front')
})

it('指针移上去展开并停表，离开后收拢、续表', () => {
  say('磁盘空间不足', 'error')
  say('已撤销')
  pointer('pointerover', toast('error'))
  expect(toast('error').dataset.stack).toBe('front')
  act(() => void vi.advanceTimersByTime(20_000))
  expect(toast('info')).toBeTruthy()
  pointer('pointerout', toast('error'))
  act(() => void vi.advanceTimersByTime(200))
  expect(toast('error').dataset.stack).toBe('back')
  expect(statusDismissTimer.running).toBe(true)
})

it('打开对话框后，留在遮罩下面的那条重新排回最前，不剩一枚空壳', () => {
  say('已撤销')
  // 之前垫在另一条后面：内容被 data-stack=back 淡掉
  const left = toast('info')
  left.dataset.stack = 'back'
  act(() => useDialogLayerStore.setState((s) => ({ open: 1, epoch: s.epoch + 1 })))
  expect(toast('info').dataset.stack).toBe('front')
  act(() => useDialogLayerStore.setState({ open: 0 }))
})
