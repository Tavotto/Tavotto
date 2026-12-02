/**
 * 故事线引导的外层组件（`StoryOnboarding`）：舞台画框换成一个记录器（只记它收到的命令），按左栏的锚点（`data-story-*`）点一遍。
 * 判据的主语：组件交给外层的回调（走完 / 离开 / 回到原项目）、关副本的两个出口、发给舞台的演示号、窄窗时左栏显示的话。
 * 舞台本身（真工作台、取景）不在这里测：取景与左栏选择在 `stageCamera.test.ts` / `storyModel.test.ts`，舞台在 `onboardingStage/`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { t } from '@/i18n'
import type { StageProgress } from '@/onboardingStage/protocol'
import type { StageFrame as RealStageFrame } from './StageFrame'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

type FrameProps = Parameters<typeof RealStageFrame>[0]
const frames: FrameProps[] = []
vi.mock('./StageFrame', () => ({
  StageFrame: (p: FrameProps) => {
    frames.push(p)
    return null
  },
}))
const api = vi.hoisted(() => ({ close: vi.fn(), beacon: vi.fn() }))
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  closeOnboardingStage: api.close,
  closeOnboardingStageOnUnload: api.beacon,
}))
vi.mock('@/components/settings/connectAi/useCapsWatch', () => ({ refreshCaps: () => Promise.resolve() }))
// 减少动态效果：按下主按钮、导出第一拍都直接落到之后那一刻，不走计时
vi.mock('@/lib/motion', async (orig) => ({ ...(await orig<typeof import('@/lib/motion')>()), prefersReducedMotion: () => true }))

const { StoryOnboarding } = await import('./StoryOnboarding')

let root: Root
let host: HTMLDivElement
const last = () => frames.at(-1)!
const q = (sel: string) => host.querySelector<HTMLElement>(sel)
const click = (sel: string) =>
  act(async () => {
    const el = q(sel)
    if (!el) throw new Error(`没有 ${sel}`)
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
const next = () => click('[data-story-next]')
const step = () => q('[data-story-step]')?.getAttribute('data-story-step')
const heading = () => q('h1')?.textContent ?? ''

const PROGRESS: StageProgress = {
  type: 'tavotto-stage-progress',
  tool: 'select',
  texts: [],
  live: 'ready',
  render: { status: 'ready', error: false, rev: 2 },
  selected: ['axes_0.ylabel'],
  issues: [],
  ylabel: null,
  legendMoved: false,
  suggest: 'idle',
  todo: null,
  applied: false,
  exported: false,
  demo: 'idle',
  elementEdit: true,
  checked: true,
}
const report = (over: Partial<StageProgress>) => act(async () => last().onProgress?.({ ...PROGRESS, ...over }))

const props = { onFinish: vi.fn(), onLeave: vi.fn(), onReturn: vi.fn() }
const mount = (extra: Partial<Parameters<typeof StoryOnboarding>[0]> = {}) => act(async () => root.render(<StoryOnboarding {...props} {...extra} />))

beforeEach(() => {
  frames.length = 0
  for (const f of [api.close, api.beacon, props.onFinish, props.onLeave, props.onReturn]) f.mockReset()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

/** 数据路走到精修（接引擎）并做完 */
async function dataToRefineDone() {
  await click('[data-story-option="data"]')
  await next() // → 出图（推荐的那张先选上）
  await next() // → 精修
  expect(step()).toBe('refine')
  expect(last().live).toBe('line_band')
  await report({ ylabel: 'Conversion (–)' })
}

describe('收尾与离开交给外层', () => {
  it('数据路走完：关副本，外层做「选择数据文件夹」', async () => {
    await mount()
    await dataToRefineDone()
    await next() // → 助手
    expect(step()).toBe('assistant')
    await next() // → 导出
    await click('[data-story-next]') // 导出
    await report({ ylabel: 'Conversion (–)', exported: true })
    await next() // → 收尾
    expect(step()).toBe('finish')
    expect(q('[data-story-next]')!.textContent).toContain(t('onboarding.story.finish.primaryData', { ns: 'dialogs' }))
    await next()
    expect(props.onFinish).toHaveBeenCalledWith('data')
    expect(api.close).toHaveBeenCalledTimes(1)
    expect(props.onReturn).not.toHaveBeenCalled()
  })

  it('老用户：收尾的主按钮是「回到〈项目名〉」，回调 onReturn，不走 onFinish', async () => {
    await mount({ returnTo: { name: '论文图 3' } })
    await click('[data-story-option="script"]')
    await next() // → 运行
    await next() // → 打开
    await next() // → 精修
    expect(last().live).toBe('script')
    await report({ legendMoved: true, selected: [] })
    await next() // → 助手
    await next() // → 导出
    await next() // 导出
    await report({ legendMoved: true, exported: true })
    await next() // → 收尾
    expect(q('[data-story-next]')!.textContent).toContain(t('onboarding.story.finish.primaryReturn', { ns: 'dialogs', name: '论文图 3' }))
    await next()
    expect(props.onReturn).toHaveBeenCalledTimes(1)
    expect(props.onFinish).not.toHaveBeenCalled()
    expect(api.close).toHaveBeenCalledTimes(1)
  })

  it('跳过：关副本，外层 onLeave', async () => {
    await mount()
    await click('[data-story-leave]')
    expect(props.onLeave).toHaveBeenCalledTimes(1)
    expect(api.close).toHaveBeenCalledTimes(1)
  })

  it('页面卸载时用 sendBeacon 那一条出口关一次副本', async () => {
    await mount()
    await act(async () => window.dispatchEvent(new Event('pagehide')))
    expect(api.beacon).toHaveBeenCalledTimes(1)
    expect(api.close).not.toHaveBeenCalled()
  })
})

describe('助手站', () => {
  it('没有连接区、没有「稍后」：只有一颗主按钮「继续」', async () => {
    await mount()
    await dataToRefineDone()
    await next()
    expect(step()).toBe('assistant')
    expect(q('[data-story-connect]')).toBeNull()
    expect(host.querySelectorAll('[data-story-next]').length).toBe(1)
    expect(q('[data-story-next]')!.textContent).toContain(t('onboarding.story.continue', { ns: 'dialogs' }))
  })

  it('演示号只增不减：每次进助手站、重播、重来、换路之后再进，发给舞台的号都比之前任何一个大', async () => {
    await mount()
    const sent = () => frames.map((f) => f.demo ?? 0).filter((n) => n > 0)
    const expectFresh = (before: number[]) => {
      const now = last().demo ?? 0
      expect(now).toBeGreaterThan(Math.max(0, ...before))
    }
    await dataToRefineDone()
    let before = sent()
    await next()
    expectFresh(before)
    // 重播
    await report({ ylabel: 'Conversion (–)', demo: 'done' })
    before = sent()
    await click('[data-story-replay]')
    expectFresh(before)
    // 退回精修、「重来」、再进
    await click('[data-story-back]')
    expect(last().demo).toBe(0)
    before = sent()
    await next()
    expectFresh(before)
    // 换路之后再进
    await click('[data-story-back]')
    await click('[data-story-back]')
    await click('[data-story-back]')
    expect(step()).toBe('start')
    await click('[data-story-option="script"]')
    await click('[data-story-option="data"]')
    await next()
    await next()
    await report({ ylabel: 'Conversion (–)' })
    before = sent()
    await next()
    expect(step()).toBe('assistant')
    expectFresh(before)
  })
})

describe('窄窗（< 960）只留左栏', () => {
  const stubMatchMedia = (matches: boolean) =>
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query.includes('max-width: 959px') ? matches : false,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
  it('助手站换用不提右侧的说法，「示例播放中」「重播示例」都不出', async () => {
    stubMatchMedia(true)
    await mount()
    await click('[data-story-option="data"]')
    await next()
    await next()
    // 窄窗：精修不要求动手，继续直接可按
    expect((q('[data-story-next]') as HTMLButtonElement).disabled).toBe(false)
    expect(heading()).toContain(t('onboarding.story.live.dataPickNarrow', { ns: 'dialogs' }))
    expect(q('[data-story-answer]')).not.toBeNull()
    await next()
    expect(step()).toBe('assistant')
    expect(heading()).toContain(t('onboarding.story.assistant.restNarrow', { ns: 'dialogs' }))
    expect(q('[data-story-demo-playing]')).toBeNull()
    await report({ demo: 'done' })
    expect(q('[data-story-replay]')).toBeNull()
    expect(q('[data-story]')!.hasAttribute('data-story-narrow')).toBe(true)
  })
  it('宽窗：助手站仍是原文与「示例播放中」', async () => {
    stubMatchMedia(false)
    await mount()
    await dataToRefineDone()
    await next()
    expect(heading()).toContain(t('onboarding.story.assistant.rest', { ns: 'dialogs' }))
    expect(q('[data-story-demo-playing]')).not.toBeNull()
  })
  it('没有 matchMedia 的环境按宽窗处理，不抛', async () => {
    vi.stubGlobal('matchMedia', undefined)
    await mount()
    expect(q('[data-story]')!.hasAttribute('data-story-narrow')).toBe(false)
  })
})

describe('不接引擎的一站收到 off：上一条路的进度不再算数', () => {
  it('精修退回出图后舞台报 off，再进精修时按新的进展判', async () => {
    await mount()
    await dataToRefineDone()
    expect((q('[data-story-next]') as HTMLButtonElement).disabled).toBe(false)
    await click('[data-story-back]')
    expect(last().live).toBeNull()
    await report({ live: 'off', ylabel: null, selected: [], render: null })
    await next()
    expect(step()).toBe('refine')
    // 新一轮：还没改，主按钮不可按
    expect((q('[data-story-next]') as HTMLButtonElement).disabled).toBe(true)
  })
})
