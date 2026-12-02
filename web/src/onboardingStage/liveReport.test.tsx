/**
 * 舞台向外层报接引擎状态的两条约定（`liveReport.ts`）。判据的主语：舞台经 `postToParent` 发给上级窗口的进度消息序列里的 `live`。
 *
 * 前两组只测纯函数与小 hook；第三组把真的 `StageApp` 挂起来（上级窗口换成一个记录器、`/api/onboarding-stage/open` 换成手里
 * 攥着的一个 Promise），按外层真实会发的命令序列走一遍，看报出去的 `live` 序列。
 */
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { IconProvider } from '@/components/ui/Icon'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { initI18n } from '@/i18n'
import { EngineError } from '@/lib/api'
import { setEngineTransport } from '@/lib/engineTransport'
import { OFF_PROGRESS, reportedLive, useLiveOffNotice } from './liveReport'
import { IDLE_COMMAND, STAGE_COMMAND, STAGE_PROGRESS, type StageCommand, type StageMessage, type StageProgress, type StageTemplate } from './protocol'

class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver

let root: Root | null = null
let host: HTMLDivElement | null = null
const mount = async (node: React.ReactNode) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root!.render(node))
}
afterEach(() => {
  act(() => root?.unmount())
  host?.remove()
  root = null
  host = null
})

describe('reportedLive：要了接引擎就不报 off', () => {
  it.each([
    [null, 'off', 'off'],
    [null, 'ready', 'off'],
    [null, 'failed', 'off'],
    ['line_band', 'off', 'opening'],
    ['line_band', 'opening', 'opening'],
    ['line_band', 'ready', 'ready'],
    ['script', 'failed', 'failed'],
  ] as const)('cmd.live=%s 舞台=%s → %s', (cmdLive, state, out) => {
    expect(reportedLive(cmdLive, state)).toBe(out)
  })
})

describe('useLiveOffNotice：cmd.live 由有值变成 null、且之后没有进度上报挂着时发一条空进度，只发一次', () => {
  it('null → 有值 → 有值（换模板）→ null → null', async () => {
    const post = vi.fn()
    let set: (v: StageTemplate | null) => void = () => {}
    function Probe() {
      const [live, setLive] = useState<StageTemplate | null>(null)
      set = setLive
      useLiveOffNotice(live, false, post)
      return null
    }
    await mount(<Probe />)
    expect(post).not.toHaveBeenCalled()
    await act(async () => set('line_band'))
    await act(async () => set('script'))
    expect(post).not.toHaveBeenCalled()
    await act(async () => set(null))
    expect(post).toHaveBeenCalledTimes(1)
    expect(post).toHaveBeenCalledWith(OFF_PROGRESS)
    await act(async () => set(null))
    expect(post).toHaveBeenCalledTimes(1)
  })
  it('之后进度上报还挂着（离线退路可操作）：不另发空进度，由上报自己重报真实进度', async () => {
    const post = vi.fn()
    let set: (v: StageTemplate | null) => void = () => {}
    function Probe() {
      const [live, setLive] = useState<StageTemplate | null>('line_band')
      set = setLive
      useLiveOffNotice(live, true, post)
      return null
    }
    await mount(<Probe />)
    await act(async () => set(null))
    expect(post).not.toHaveBeenCalled()
  })
  it('空进度的形状过得了外层的校验', async () => {
    const { isStageMessage } = await import('./protocol')
    expect(isStageMessage(OFF_PROGRESS)).toBe(true)
    expect(OFF_PROGRESS.type).toBe(STAGE_PROGRESS)
    expect(OFF_PROGRESS.live).toBe('off')
  })
})

describe('真舞台：接引擎期间报出去的 live 不出现 off；不再接引擎时外层收到 off', () => {
  const sent: StageMessage[] = []
  const fakeParent = { postMessage: (m: StageMessage) => sent.push(m) } as unknown as Window
  let resolveOpen: ((r: Response) => void) | null = null
  const openCalls: string[] = []

  beforeAll(() => {
    initI18n()
    setEngineTransport({
      render: () => new Promise(() => {}),
      previewPngUrl: () => Promise.reject(new EngineError('stage has no engine')),
      panelSrc: () => null,
    })
  })
  beforeEach(() => {
    sent.length = 0
    openCalls.length = 0
    resolveOpen = null
    vi.spyOn(window, 'parent', 'get').mockReturnValue(fakeParent)
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (String(url).startsWith('/api/onboarding-stage/open')) {
          openCalls.push(String(url))
          return new Promise<Response>((ok) => (resolveOpen = ok))
        }
        // 其余请求（能力表、渲染、检查……）一律挂起：这里只看接引擎状态
        return new Promise(() => {})
      }),
    )
  })
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  const lives = () => sent.filter((m): m is StageProgress => m.type === STAGE_PROGRESS).map((m) => m.live)
  /** 连续相同的折成一个，只看状态的变化 */
  const changes = (xs: string[]) => xs.filter((x, i) => i === 0 || x !== xs[i - 1])

  it('数据路：出图 → 精修（接引擎，夹具首次加载）→ 退回出图', async () => {
    const { StageApp } = await import('./StageApp')
    const post = (cmd: StageCommand) =>
      act(async () => {
        // 与真 iframe 收到的同形：同源、来自上级窗口
        window.dispatchEvent(new MessageEvent('message', { data: cmd, origin: window.location.origin, source: fakeParent as unknown as MessageEventSource }))
        await new Promise((r) => setTimeout(r, 0))
      })
    await mount(
      <IconProvider>
        <TooltipProvider>
          <StageApp initial={IDLE_COMMAND} />
        </TooltipProvider>
      </IconProvider>,
    )
    await post({ ...IDLE_COMMAND, moment: 'B', preview: 'line_band', focus: 'main', target: 'candidate' })
    // 精修：要了接引擎，夹具（story）还没加载
    const refine: StageCommand = { ...IDLE_COMMAND, type: STAGE_COMMAND, moment: 'C', preview: 'line_band', story: 'line_band-0', focus: 'canvas', target: 'ylabel', interactive: true, live: 'line_band', refineLeft: 72 }
    await post(refine)
    // 等夹具加载完、open 请求发出
    for (let i = 0; i < 50 && openCalls.length === 0; i++) await act(async () => void (await new Promise((r) => setTimeout(r, 20))))
    expect(openCalls.length).toBe(1)
    await act(async () => {
      resolveOpen?.(new Response(JSON.stringify({ project: { id: 'pj-stage-copy' } }), { status: 200, headers: { 'content-type': 'application/json' } }))
      await new Promise((r) => setTimeout(r, 20))
    })
    for (let i = 0; i < 30 && !lives().includes('ready'); i++) await act(async () => void (await new Promise((r) => setTimeout(r, 20))))
    const during = changes(lives())
    expect(during).toContain('ready')
    // 从第一次报出接引擎状态到 ready：中间没有 off
    const fromOpening = during.slice(during.indexOf('opening'))
    expect(fromOpening[0]).toBe('opening')
    expect(fromOpening).not.toContain('off')
    expect(openCalls.length).toBe(1)

    // 退回出图：不接引擎、也不挂进度上报（不可操作）——外层最后收到的是 off，之后不再有旧的 ready
    sent.length = 0
    await post({ ...IDLE_COMMAND, moment: 'B', preview: 'line_band', focus: 'main', target: 'candidate' })
    await act(async () => void (await new Promise((r) => setTimeout(r, 500))))
    expect(lives().at(-1)).toBe('off')
    expect(lives().slice(lives().indexOf('off'))).toEqual(['off'])
    expect(sent.filter((m) => m === OFF_PROGRESS).length).toBe(1)
  }, 20000)

  it('数据路：精修接引擎 → 退回离线版（仍可操作）：外层最后收到的是真实进度带 off，不是空进度', async () => {
    const { StageApp } = await import('./StageApp')
    const post = (cmd: StageCommand) =>
      act(async () => {
        window.dispatchEvent(new MessageEvent('message', { data: cmd, origin: window.location.origin, source: fakeParent as unknown as MessageEventSource }))
        await new Promise((r) => setTimeout(r, 0))
      })
    await mount(
      <IconProvider>
        <TooltipProvider>
          <StageApp initial={IDLE_COMMAND} />
        </TooltipProvider>
      </IconProvider>,
    )
    const refine: StageCommand = { ...IDLE_COMMAND, moment: 'C', preview: 'line_band', story: 'line_band-0', focus: 'canvas', target: 'ylabel', interactive: true, live: 'line_band', refineLeft: 72 }
    await post(refine)
    for (let i = 0; i < 50 && openCalls.length === 0; i++) await act(async () => void (await new Promise((r) => setTimeout(r, 20))))
    await act(async () => {
      resolveOpen?.(new Response(JSON.stringify({ project: { id: 'pj-stage-copy' } }), { status: 200, headers: { 'content-type': 'application/json' } }))
      await new Promise((r) => setTimeout(r, 20))
    })
    for (let i = 0; i < 30 && !lives().includes('ready'); i++) await act(async () => void (await new Promise((r) => setTimeout(r, 20))))
    expect(lives()).toContain('ready')
    sent.length = 0
    await post({ ...refine, live: null, reset: 1, target: 'tool-text' })
    await act(async () => void (await new Promise((r) => setTimeout(r, 500))))
    expect(lives().at(-1)).toBe('off')
    expect(lives().slice(lives().indexOf('off'))).not.toContain('ready')
    expect(sent.filter((m) => m === OFF_PROGRESS).length).toBe(0)
  }, 20000)
})
