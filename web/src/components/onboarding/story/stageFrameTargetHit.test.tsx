/**
 * 圈出来的真控件点得动（12-07 beta 上手反馈：导出站圈着「开始导出」却点不动）。判据的主语：外层画框里 `[data-story-target-hit]`
 * 这块透明按钮——舞台报了指示圈位置才出现、位置 = 圈的位置（虚拟坐标，与 iframe 同一层变换）、点它调外层给的 `onTarget`；
 * 这一站能直接操作 / 按下那一拍 / 没给 `onTarget` 时不出现。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { STAGE_READY, STAGE_RECTS, STAGE_SETTLED, isStageMessage, type StageTarget } from '@/onboardingStage/protocol'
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

const box = { x: 900, y: 40, w: 80, h: 32 }
const render = (o: { target?: StageTarget; interactive?: boolean; pressing?: boolean; onTarget?: () => void } = {}) =>
  act(() =>
    root.render(
      <StageFrame
        moment="G"
        preview={null}
        story="s"
        focus="none"
        target={o.target === undefined ? 'export-button' : o.target}
        pressing={o.pressing ?? false}
        camera="topbar"
        interactive={o.interactive ?? false}
        onTarget={o.onTarget}
        targetLabel="导出"
      />,
    ),
  )
const fromStage = (data: unknown) => {
  const source = host.querySelector('iframe')!.contentWindow
  act(() => {
    window.dispatchEvent(new MessageEvent('message', { data, origin: window.location.origin, source }))
  })
}
const hits = () => host.querySelectorAll<HTMLButtonElement>('[data-story-target-hit]')
const settle = () => {
  fromStage({ type: STAGE_READY })
  fromStage({ type: STAGE_SETTLED, moment: 'G' })
  fromStage({ type: STAGE_RECTS, rects: { target: box } })
  act(() => vi.advanceTimersByTime(50))
}

describe('圈出来的真控件点得动', () => {
  it('协议认 target 这一块位置', () => {
    expect(isStageMessage({ type: STAGE_RECTS, rects: { target: box } })).toBe(true)
  })

  it('舞台报了圈的位置：盖一块同位置的透明按钮，点它调 onTarget，可达名是左边主按钮的文字', () => {
    const onTarget = vi.fn()
    render({ onTarget })
    settle()
    expect(hits()).toHaveLength(1)
    const b = hits()[0]
    expect([b.style.left, b.style.top, b.style.width, b.style.height]).toEqual(['900px', '40px', '80px', '32px'])
    expect(b.getAttribute('aria-label')).toBe('导出')
    act(() => b.click())
    expect(onTarget).toHaveBeenCalledTimes(1)
  })

  it('还没报圈的位置、没给 onTarget、这一站能直接操作、按下那一拍、没有圈：都不出现', () => {
    const onTarget = vi.fn()
    render({ onTarget })
    fromStage({ type: STAGE_READY })
    expect(hits()).toHaveLength(0)
    settle()
    expect(hits()).toHaveLength(1)
    render({})
    expect(hits()).toHaveLength(0)
    render({ onTarget, interactive: true })
    expect(hits()).toHaveLength(0)
    render({ onTarget, pressing: true })
    expect(hits()).toHaveLength(0)
    render({ onTarget, target: null })
    expect(hits()).toHaveLength(0)
  })
})
