/** 右栏「显著性」：默认不标注；填完整的一条才重出；没填完 / 填错的不发；切换写法、删除、收起时补送。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { SignifAnswer, SignifEnd } from '@/lib/signif'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { SignifSelect } from './SignifSelect'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as never

const AT: SignifEnd[] = [['A', ''], ['B', ''], ['C', '']]
const OLD = { a: ['X', ''] as SignifEnd, b: ['Y', ''] as SignifEnd, p: '0.5' }
const sent = vi.fn((v: SignifAnswer | null) => {
  useDataFigureStore.setState((s) => {
    const { signif: _old, ...rest } = s.answers
    return { answers: v ? { ...rest, signif: v } : rest }
  })
})
const real = useDataFigureStore.getState().setSignif
let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(s: string) => document.querySelector<T>(s)!
const all = (s: string) => [...document.querySelectorAll<HTMLElement>(s)]
const click = (el: HTMLElement) => act(async () => el.click())
const byText = (t: string) => all('[data-signif-editor] button').find((b) => b.textContent === t)!
const type = (i: number, text: string) =>
  act(async () => {
    const el = all('[data-signif-row] input')[i] as HTMLInputElement
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, text)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
const enter = (i: number) => act(async () => void all('[data-signif-row] input')[i]!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })))
const last = () => sent.mock.calls.at(-1)?.[0]

beforeEach(async () => {
  sent.mockClear()
  useDataFigureStore.setState({ answers: {}, setSignif: sent as never })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><SignifSelect at={AT} busy={false} /></TooltipProvider>))
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useDataFigureStore.setState({ answers: {}, setSignif: real })
})

describe('显著性标注的填写', () => {
  it('默认不标注；点开给一条空的，没填 P 值什么都不发', async () => {
    expect(q('[data-signif-trigger]').textContent).toBe('不标注')
    await click(q('[data-signif-trigger]'))
    expect(all('[data-signif-row]')).toHaveLength(1)
    await enter(0)
    expect(last() ?? null).toBeNull()
  })

  it('填好回车就重出；再加一条、换成 P 值、删掉一条', async () => {
    await click(q('[data-signif-trigger]'))
    await type(0, '0.004')
    await enter(0)
    expect(last()).toEqual({ as: 'star', pairs: [{ a: AT[0], b: AT[1], p: '0.004' }] })
    expect(q('[data-signif-trigger]').textContent).toBe('已标注 1 处')
    await click(byText('添加比较'))
    await type(1, '<0.001')
    await enter(1)
    expect(last()!.pairs[1]).toEqual({ a: AT[1], b: AT[2], p: '<0.001' })
    await click(all('[role=radio]').find((b) => b.textContent?.includes('P 值'))!)
    expect(last()!.as).toBe('p')
    await click(all('[data-signif-row] button[title="删除这处比较"]')[0]!)
    expect(last()!.pairs.map((p) => p.p)).toEqual(['<0.001'])
  })

  it('填错的那一条标出来、不发出去；别的照发', async () => {
    await click(q('[data-signif-trigger]'))
    await type(0, '1.5')
    await enter(0)
    expect(last() ?? null).toBeNull()
    expect(q('[data-signif-row] input').getAttribute('aria-invalid')).toBe('true')
  })

  it('没按回车就收起：补送一次；这张图上没有的那几条留着', async () => {
    await act(async () => useDataFigureStore.setState({ answers: { signif: { as: 'star', pairs: [OLD] } } }))
    expect(q('[data-signif-trigger]').textContent).toBe('不标注')
    await click(q('[data-signif-trigger]'))
    await type(0, '0.02')
    await act(async () => void q('[data-signif-editor]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })))
    await act(async () => void (await new Promise((r) => setTimeout(r, 20))))
    expect(all('[data-signif-editor]')).toHaveLength(0)
    expect(last()!.pairs).toEqual([OLD, { a: AT[0], b: AT[1], p: '0.02' }])
  })

  it.each([
    ['换了一张表', () => useDataFigureStore.setState({ selected: { path: 'b.csv', sheet: null }, answers: {} })],
    ['清空了项目', () => useDataFigureStore.getState().clear()],
  ])('开着浮层%s：旧的 P 值不补送到新草稿', async (_name, leave) => {
    useDataFigureStore.setState({ selected: { path: 'a.csv', sheet: null } })
    await click(q('[data-signif-trigger]'))
    await type(0, '0.004')
    await act(async () => leave())
    await act(async () => root.render(<TooltipProvider>{null}</TooltipProvider>))
    // 新草稿自己的空浮层收起时送个 null 无妨；带 P 值的一条都不许有
    expect(sent.mock.calls.filter(([v]) => v)).toEqual([])
  })
})
