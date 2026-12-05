/**
 * 故事线新手引导的入口层（`StoryHost`，ADR 0229 第 5 层；替换三步原生教程的 `NativeTutorial` 测试）在 jsdom 里能钉住的部分：
 * 什么时候自己出现（含升级迁移、启动即进项目、项目列表没取到）、让位匿名统计询问、引导层的边界（inert / 按键不漏 /
 * 外部文件拒收）、离开 / 走完 / 回到原项目各自写下的状态与遥测。
 *
 * 引导本身（各站、舞台、连接区）由 `story/storyOnboarding.test.tsx` 测；这里把它换成一个只暴露回调的替身，判据的主语是
 * 入口层与 `onboardingStore` 的状态、`captureTelemetry` 收到的事件。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { configureOnboardingPersistence, migratePersisted, ONBOARDING_FLOW_VERSION, useOnboardingStore } from '@/store/onboardingStore'
import { homeVariant, runTutorialEntry } from '@/lib/onboarding/tutorial'
import { useProjectStore } from '@/store/projectStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { resetTutorialAutoOpenForTest } from './autoOpen'
import type { StoryOnboardingProps } from './story/StoryOnboarding'

const telemetry = vi.hoisted(() => ({ capture: vi.fn() }))
vi.mock('@/lib/telemetry', () => ({ captureTelemetry: telemetry.capture }))

/** 引导本身的替身：只把外层给的回调与「回到哪个项目」露成按钮 / 属性 */
vi.mock('./story/StoryOnboarding', () => ({
  StoryOnboarding: (p: StoryOnboardingProps) => (
    <div data-story-stub="" data-return-to={p.returnTo?.name ?? ''}>
      <button data-stub-next="" onClick={() => p.onStationDone?.('data')} />
      <button data-stub-leave="" onClick={() => p.onLeave()} />
      <button data-stub-finish="" onClick={() => p.onFinish('data')} />
      <button data-stub-return="" onClick={() => p.onReturn?.()} />
    </div>
  ),
}))

const { StoryHost } = await import('./StoryHost')

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  localStorage.clear()
  configureOnboardingPersistence(null)
  useOnboardingStore.getState().resetOnboarding()
  useProjectStore.setState({ phase: 'none', recent: [], pinned: [], project: null, listsLoaded: true } as never)
  useTelemetryStore.setState({ askOpen: false } as never)
  resetTutorialAutoOpenForTest()
  telemetry.capture.mockClear()
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => setTimeout(() => cb(performance.now()), 0))
  vi.stubGlobal('cancelAnimationFrame', (id: number) => clearTimeout(id))
  host = document.createElement('div')
  host.id = 'root'
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

async function mount() {
  await act(async () => {
    root.render(<StoryHost />)
  })
}
async function relaunch() {
  act(() => root.unmount())
  root = createRoot(host)
  resetTutorialAutoOpenForTest()
  useOnboardingStore.setState({ surface: 'none' })
  await mount()
}

const layer = () => document.querySelector<HTMLElement>('[data-story-host]')
const stub = () => document.querySelector<HTMLElement>('[data-story-stub]')
const q = (sel: string) => document.querySelector<HTMLElement>(sel)
const ob = () => useOnboardingStore.getState()
const flush = () => act(async () => new Promise((r) => setTimeout(r, 5)))
async function click(el: Element | null) {
  expect(el).not.toBeNull()
  await act(async () => {
    ;(el as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
  })
}
const events = () => telemetry.capture.mock.calls.map(([name, props]) => [name, props] as const)

describe('什么时候自己出现', () => {
  it('第一次打开（没开始过、停在主页）：出现引导，只显示不记「做过选择」；点「跳过」之后下次启动不再出现', async () => {
    await mount()
    expect(stub()).not.toBeNull()
    expect(ob().status).toBe('not_started')
    expect(ob().welcomeSeenAt).toBeNull()
    await click(q('[data-stub-leave]'))
    expect(layer()).toBeNull()
    expect(ob().welcomeSeenAt).toBeTypeOf('number')
    await relaunch()
    expect(layer()).toBeNull()
  })

  it('出现后没做选择就退出应用：下次启动停在主页仍出现；第一站点「继续」= 开始（记 tutorial_started，之后不再自动弹）', async () => {
    await mount()
    await relaunch()
    expect(stub()).not.toBeNull()
    await click(q('[data-stub-next]'))
    expect(ob().status).toBe('active')
    expect(ob().welcomeSeenAt).toBeTypeOf('number')
    // 开始 + 这一站完成（step_id = 站名）
    expect(events()).toEqual([
      ['tutorial_started', { source: 'picker', tutorial_version: ONBOARDING_FLOW_VERSION }],
      ['tutorial_step_completed', { step_id: 'data', tutorial_version: ONBOARDING_FLOW_VERSION }],
    ])
    // 同一站再点「继续」：不重复记开始、也不重复记这一站
    await click(q('[data-stub-next]'))
    expect(events()).toHaveLength(2)
  })

  it('启动时项目就开着：不弹，也不记「做过选择」（顶栏胶囊接手）', async () => {
    useProjectStore.setState({ phase: 'open' } as never)
    await mount()
    expect(layer()).toBeNull()
    expect(ob().welcomeSeenAt).toBeNull()
  })

  it('项目列表没取到（后端暂时不可达）：先不判；取到了再判', async () => {
    useProjectStore.setState({ listsLoaded: false } as never)
    await mount()
    expect(layer()).toBeNull()
    act(() => useProjectStore.setState({ listsLoaded: true } as never))
    await flush()
    expect(stub()).not.toBeNull()
  })

  it('升级迁移：旧版（v4 三步教程）completed / skipped 的 blob → 新手态 → 自动出现 → 走完后是老手版且不再迁移', async () => {
    for (const status of ['completed', 'skipped'] as const) {
      act(() => root.unmount())
      root = createRoot(host)
      resetTutorialAutoOpenForTest()
      useOnboardingStore.setState({
        ...migratePersisted({ schemaVersion: 1, flowVersion: 4, status, completedSteps: ['done'], welcomeSeenAt: 5, completedAt: 9 }),
        surface: 'none',
      })
      useProjectStore.setState({ recent: [{ path: '/me/paper', name: 'paper' }] } as never)
      expect(homeVariant(), status).toBe('newcomer')
      await mount()
      expect(stub(), status).not.toBeNull()
      await click(q('[data-stub-finish]'))
      expect(homeVariant()).toBe('returning')
      expect(migratePersisted({ ...ob(), schemaVersion: 1 }).status).toBe('completed')
    }
  })

  it('上次关应用时引导正进行到一半：再出现；暂停 / 完成 / 跳过的不自己出现', async () => {
    useOnboardingStore.setState({ status: 'active', welcomeSeenAt: 1 })
    await mount()
    expect(stub()).not.toBeNull()
    for (const status of ['paused', 'completed', 'skipped'] as const) {
      useOnboardingStore.setState({ status, welcomeSeenAt: null })
      await relaunch()
      expect(layer(), status).toBeNull()
    }
  })
})

describe('让位匿名统计询问', () => {
  it('询问开着时只铺底色：不挂引导（不进场、不抢焦点）；表态之后才开始', async () => {
    useTelemetryStore.setState({ askOpen: true } as never)
    const outside = document.createElement('button')
    document.body.appendChild(outside)
    outside.focus()
    await mount()
    await flush()
    expect(layer()).not.toBeNull()
    expect(layer()!.dataset.waitingConsent).toBe('true')
    expect(stub()).toBeNull()
    // 焦点不被这一层拿走（询问框自己持有焦点）
    expect(layer()!.contains(document.activeElement)).toBe(false)
    act(() => useTelemetryStore.setState({ askOpen: false } as never))
    await flush()
    expect(stub()).not.toBeNull()
    expect(layer()!.contains(document.activeElement)).toBe(true)
  })
})

describe('引导层的边界', () => {
  it('开着时应用根 inert；离开后还原', async () => {
    await mount()
    expect(host.hasAttribute('inert')).toBe(true)
    await click(q('[data-stub-leave]'))
    expect(host.hasAttribute('inert')).toBe(false)
  })

  it('层里的按键不冒泡到 window（工作台快捷键不在看不见的画布上生效）', async () => {
    await mount()
    const onWindow = vi.fn()
    window.addEventListener('keydown', onWindow)
    await act(async () => {
      q('[data-stub-next]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', metaKey: true, bubbles: true }))
    })
    window.removeEventListener('keydown', onWindow)
    expect(onWindow).not.toHaveBeenCalled()
  })

  it('系统拖进来的文件：拒收（dropEffect none），不读文件内容，只说一句', async () => {
    await mount()
    const filesRead = vi.fn(() => [])
    const dt = { types: ['Files'], dropEffect: 'copy' }
    Object.defineProperty(dt, 'files', { get: filesRead })
    const ev = new Event('dragover', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', { value: dt })
    await act(async () => {
      stub()!.dispatchEvent(ev)
    })
    expect(ev.defaultPrevented).toBe(true)
    expect(dt.dropEffect).toBe('none')
    expect(filesRead).not.toHaveBeenCalled()
    expect(q('[data-story-external-notice]')!.textContent).not.toBe('')
  })
})

describe('离开、走完、回到原项目', () => {
  it('开始过之后「跳过」：记成跳过（不是完成），不记完成遥测', async () => {
    await mount()
    await click(q('[data-stub-next]'))
    telemetry.capture.mockClear()
    await click(q('[data-stub-leave]'))
    expect(ob().status).toBe('skipped')
    expect(events()).toEqual([])
  })

  it('收尾主按钮：记完成（done + tutorial_completed），收起', async () => {
    await mount()
    await click(q('[data-stub-next]'))
    telemetry.capture.mockClear()
    await click(q('[data-stub-finish]'))
    expect(layer()).toBeNull()
    expect(ob().status).toBe('completed')
    expect(events().map(([n]) => n)).toEqual(['tutorial_step_completed', 'tutorial_completed'])
    expect(events()[0]![1]).toEqual({ step_id: 'done', tutorial_version: ONBOARDING_FLOW_VERSION })
  })

  it('从帮助菜单进来时项目开着：引导拿到「回到〈项目名〉」；回去时项目原样开着', async () => {
    const project = { open: true, name: 'paper', id: 'p1' }
    useProjectStore.setState({ phase: 'open', project } as never)
    await mount()
    expect(layer()).toBeNull()
    await act(async () => {
      runTutorialEntry('help')
    })
    expect(stub()!.dataset.returnTo).toBe('paper')
    await click(q('[data-stub-return]'))
    expect(layer()).toBeNull()
    expect(ob().status).toBe('completed')
    expect(useProjectStore.getState().project).toBe(project)
    expect(useProjectStore.getState().phase).toBe('open')
    // 回到原项目不交接任何「第一步」（工作台里没有主页去接，也不该有）
    expect(ob().firstStep).toBeNull()
  })
})
