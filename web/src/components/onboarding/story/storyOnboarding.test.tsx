/**
 * 故事线引导的外层组件（`StoryOnboarding`）：舞台画框换成一个记录器（只记它收到的命令），按左栏的锚点（`data-story-*`）点一遍。
 * 判据的主语：组件交给外层的回调（走完 / 离开 / 回到原项目）、关副本的两个出口、发给舞台的演示号、窄窗时左栏显示的话；
 * 助手站左栏渲染出的四件事（列哪几格、哪一格点亮、各高度档出现哪些元素）、连接区（未连 / 已连收起 / 更换展开、高级版那一行）与主按钮。
 * 舞台本身（真工作台、取景）不在这里测：取景与左栏选择在 `stageCamera.test.ts` / `storyModel.test.ts`，舞台在 `onboardingStage/`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { i18n, t } from '@/i18n'
import type { StageProgress } from '@/onboardingStage/protocol'
import { connectCapsOf, connection } from '@/components/settings/testCaps'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { LicenseStatus } from '@/lib/api'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { useAiStore } from '@/store/aiStore'
import { useLicenseStore } from '@/store/licenseStore'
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
const watch = vi.hoisted(() => ({ refresh: vi.fn(() => Promise.resolve()), active: [] as boolean[] }))
vi.mock('@/components/settings/connectAi/useCapsWatch', () => ({
  refreshCaps: watch.refresh,
  useCapsWatch: (active: boolean) => {
    watch.active.push(active)
  },
}))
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
  example: null,
  applied: false,
  exported: false,
  demo: 'idle',
  elementEdit: true,
  checked: true,
}
const report = (over: Partial<StageProgress>) => act(async () => last().onProgress?.({ ...PROGRESS, ...over }))

const props = { onFinish: vi.fn(), onLeave: vi.fn(), onReturn: vi.fn() }
const mount = (extra: Partial<Parameters<typeof StoryOnboarding>[0]> = {}) =>
  act(async () =>
    root.render(
      <TooltipProvider>
        <StoryOnboarding {...props} dataFigure {...extra} />
      </TooltipProvider>,
    ),
  )
const LICENSE_ON: LicenseStatus = { enabled: true, licensed: false, state: 'none', features: [], exp: null, email_hint: '', needs_refresh: false }

beforeEach(() => {
  frames.length = 0
  watch.refresh.mockClear()
  watch.active.length = 0
  useAiStore.setState({ caps: null })
  // 许可入口默认不出现（正式安装、上线开关关着）；要看高级版那一行的用例自己打开
  useLicenseStore.setState({ status: { enabled: false }, failure: null, busy: false })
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

  it('助手示例的结果：站名下与收尾回顾按舞台报来的示例 id 出字；没报 id（没出成 / 离线）按默认那一条', async () => {
    const demoDone = { ylabel: 'Conversion (–)', demo: 'done' as const, suggest: 'ready' as const }
    const result = () => q('[data-story-station="assistant"] [data-story-station-result]')?.textContent
    for (const example of ['ticks', null] as const) {
      const id = example ?? 'weight'
      await mount()
      await dataToRefineDone()
      await next() // → 助手
      await report({ ...demoDone, example })
      await next() // → 导出
      expect(result()).toBe(t(`onboarding.story.assistant.example.${id}.short`, { ns: 'dialogs' }))
      await click('[data-story-next]') // 导出
      await report({ ...demoDone, example, exported: true })
      await next() // → 收尾
      expect(q('[data-story-recap]')!.textContent).toContain(
        t('onboarding.story.finish.doneAssistantDemo', { ns: 'dialogs', todo: t(`onboarding.story.assistant.example.${id}.todo`, { ns: 'dialogs' }) }),
      )
      await act(async () => root.unmount())
      root = createRoot(host)
    }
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

const toAssistant = async () => {
  await mount()
  await dataToRefineDone()
  await next()
  expect(step()).toBe('assistant')
}
const tasks = () => [...host.querySelectorAll<HTMLElement>('[data-story-task]')].map((x) => x.getAttribute('data-story-task'))
const later = () => t('onboarding.story.connect.later', { ns: 'dialogs' })
const cont = () => t('onboarding.story.continue', { ns: 'dialogs' })

describe('「从数据到图」关着（进引导时固定）：只有脚本路', () => {
  it('第一站直接讲脚本路、没有两选一；站名线路按脚本路；助手站三格；收尾是「导入我的脚本」', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await mount({ dataFigure: false })
    expect(q('[data-story-option]')).toBeNull()
    expect(q('[data-story-step] h1')!.textContent).toContain(t('onboarding.story.start.scriptOnlyLead', { ns: 'dialogs' }))
    expect(q('[data-story-next]')!.hasAttribute('disabled')).toBe(false)
    expect(q('[data-story-route] li')!.textContent).toContain(t('onboarding.story.station.script', { ns: 'dialogs' }))
    await next() // → 运行
    expect(step()).toBe('run')
    await next() // → 打开
    await next() // → 精修
    expect(last().live).toBe('script')
    await report({ legendMoved: true, selected: [] })
    await next() // → 助手
    expect(tasks()).toEqual(['env', 'review', 'edit'])
    // 三格仍是两列（2 + 1）
    expect(q('[data-story-tasks]')!.getAttribute('data-cols')).toBe('2')
    await next() // → 导出
    await next() // 导出
    await report({ legendMoved: true, exported: true })
    await next() // → 收尾
    expect(q('[data-story-next]')!.textContent).toContain(t('onboarding.story.finish.primaryScript', { ns: 'dialogs' }))
    expect(host.textContent).not.toContain(t('onboarding.story.finish.primaryData', { ns: 'dialogs' }))
    await next()
    expect(props.onFinish).toHaveBeenCalledWith('script')
    // 舞台从头到尾没被要过数据路的快照
    expect(frames.some((f) => f.story != null && !String(f.story).startsWith('script'))).toBe(false)
  })

  it('没传开关：等产品自己的读法落定后取一次，落定前只铺底色；之后开关再变也不跳', async () => {
    useTafFlagStore.setState({ enabled: true, settled: false, refresh: () => Promise.resolve() })
    await mount({ dataFigure: undefined })
    expect(q('[data-story-pending]')).not.toBeNull()
    await act(async () => useTafFlagStore.setState({ enabled: false, settled: true }))
    expect(q('[data-story-option]')).toBeNull()
    await act(async () => useTafFlagStore.setState({ enabled: true }))
    expect(q('[data-story-option]')).toBeNull()
  })
})

describe('助手站', () => {
  it('没连 AI：四件事、分层连接区第一层、主按钮「稍后」（文字样式）；进站刷新一次能力表并开始轮询', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    expect(watch.refresh).toHaveBeenCalled()
    expect(watch.active.at(-1)).toBe(true)
    expect(tasks()).toEqual(['data', 'env', 'review', 'edit'])
    expect(q('[data-story-tasks]')!.getAttribute('data-cols')).toBe('2')
    expect(q('[data-story-connect] [data-connect-layered="root"]')).not.toBeNull()
    expect(q('[data-connect-starter="subscription"]')).not.toBeNull()
    expect(q('[data-connect-starter="key"]')).not.toBeNull()
    expect(q('[data-connect-starter="other"]')).not.toBeNull()
    // 许可不可用：高级版那一行不出现、不占位
    expect(q('[data-connect-starter="extra"]')).toBeNull()
    expect(q('[data-story-connected]')).toBeNull()
    expect(host.querySelectorAll('[data-story-next]').length).toBe(1)
    expect(q('[data-story-next]')!.textContent).toContain(later())
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('ghost')
    // 离开助手站：停止轮询
    await next()
    expect(watch.active.at(-1)).toBe(false)
  })

  it('「从数据到图」开着：四格两两成行，第一格是「分析数据并出图」', async () => {
    useAiStore.setState({ caps: connectCapsOf([], { data_figure_enabled: true }) })
    await toAssistant()
    expect(tasks()).toEqual(['data', 'env', 'review', 'edit'])
    expect(q('[data-story-tasks]')!.getAttribute('data-cols')).toBe('2')
    expect(q('[data-story-task="data"] [data-story-task-name]')!.textContent).toBe(t('onboarding.story.assistant.task.data.name', { ns: 'dialogs' }))
  })

  it('示例播放时第四格点亮，播完熄灭；四格都不是按钮', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    expect(q('[data-story-task="edit"]')!.hasAttribute('data-active')).toBe(true)
    expect(host.querySelectorAll('[data-story-task][data-active]').length).toBe(1)
    expect(q('[data-story-tasks] button')).toBeNull()
    await report({ ylabel: 'Conversion (–)', demo: 'done' })
    expect(host.querySelectorAll('[data-story-task][data-active]').length).toBe(0)
  })

  it('第一层点「填一个 API Key」进第二层（Key 类厂商），「←」回到第一层', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    await click('[data-connect-layer-open="key"]')
    expect(q('[data-connect-layered="keys"]')).not.toBeNull()
    expect(q('[data-connect-outbound]')).not.toBeNull()
    await click('[data-connect-layer-back]')
    expect(q('[data-connect-layered="root"]')).not.toBeNull()
    await click('[data-connect-layer-open="other"]')
    expect(q('[data-connect-layered="all"]')).not.toBeNull()
    expect(q('[data-connect-other]')).not.toBeNull()
  })

  it('已连接：连接区收成一行「已连接 〈名称〉  更换」，主按钮「继续」；点「更换」展开分层连接，「← 已连接 …」收回', async () => {
    useAiStore.setState({ caps: connectCapsOf([connection('deepseek', { label: 'DeepSeek' })]) })
    await toAssistant()
    expect(q('[data-story-connected]')!.textContent).toContain(t('onboarding.story.connect.connectedLine', { ns: 'dialogs', name: 'DeepSeek' }))
    // 收起成一行：仍在同一个固定高度的槽里（主按钮不跳位），里面没有分层连接
    expect(q('[data-story-connect]')!.hasAttribute('data-collapsed')).toBe(true)
    expect(q('[data-connect-layered]')).toBeNull()
    // 已连接收起时外发说明照样在、不隐去
    expect(q('[data-connect-outbound]')!.hasAttribute('data-hidden')).toBe(false)
    expect(q('[data-story-next]')!.textContent).toContain(cont())
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('primary')
    // 已连接时四件事仍在
    expect(tasks()).toEqual(['data', 'env', 'review', 'edit'])
    await click('[data-story-connect-change]')
    expect(q('[data-story-connect] [data-connect-layered="root"]')).not.toBeNull()
    expect(q('[data-connect-layer-back]')!.textContent).toContain('DeepSeek')
    await click('[data-connect-layer-back]')
    expect(q('[data-story-connected]')).not.toBeNull()
  })

  it('已连接后更换：进到某一家的 Key 表单（第三层）时「继续」让位为文字样式，表单的「连接」是唯一实心按钮；返回后「继续」恢复', async () => {
    useAiStore.setState({ caps: connectCapsOf([connection('kimi', { label: 'Kimi' })]) })
    await toAssistant()
    await click('[data-story-connect-change]')
    await click('[data-connect-layer-open="key"]')
    await click('[data-connect-entry-open="deepseek"]')
    expect(q('[data-connect-layered="vendor"] [data-connect-key-form="deepseek"]')).not.toBeNull()
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('ghost')
    expect([...host.querySelectorAll('[data-story-left] [data-variant="primary"]')].map((b) => b.hasAttribute('data-connect-key-submit'))).toEqual([true])
    await click('[data-connect-layer-back]')
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('primary')
    // 收起（取消更换）之后也恢复
    await click('[data-connect-layer-back]')
    await click('[data-connect-layer-back]')
    expect(q('[data-story-connected]')).not.toBeNull()
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('primary')
  })

  it('第二层每一行整行可点、行尾「›」、行上没有别的按钮；点进去第三层只有这一家的输入框 + 唯一一颗「连接」+「去 … 获取」', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    await click('[data-connect-layer-open="key"]')
    const rows = [...host.querySelectorAll('[data-connect-layered="keys"] [data-connect-entry]')]
    expect(rows.length).toBeGreaterThan(1)
    for (const r of rows) expect(r.querySelectorAll('button').length, r.getAttribute('data-connect-entry')!).toBe(1)
    expect(q('[data-connect-layered="keys"] [data-connect-action]')).toBeNull()
    await click('[data-connect-entry-open="deepseek"]')
    const body = q('[data-connect-layered="vendor"] [data-connect-layer-body]')!
    expect(body.querySelectorAll('input').length).toBe(1)
    expect(body.querySelectorAll('[data-connect-key-submit]').length).toBe(1)
    expect(body.querySelector('[data-connect-key-link]')).not.toBeNull()
    expect(document.activeElement).toBe(body.querySelector('input'))
    // 未连接：全页唯一的实心按钮就是表单的「连接」，「稍后」仍是文字样式
    expect([...host.querySelectorAll('[data-story-left] [data-variant="primary"]')].length).toBe(1)
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('ghost')
    // 外发说明在连接区下方同一个位置
    expect(q('[data-connect-layered] [data-connect-outbound]')).toBeNull()
    expect(q('[data-story-below] > [data-connect-outbound]')).not.toBeNull()
  })

  it('第一行左侧是分层专用的短句「有 ChatGPT 订阅」；未连接时全页没有实心主按钮', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    const row = q('[data-connect-starter="subscription"]')!
    expect(row.textContent).toContain(t('settings.connectAi.starter.subscriptionLayered', { ns: 'dialogs' }))
    expect(row.textContent).not.toContain(t('settings.connectAi.starter.subscription', { ns: 'dialogs' }))
    expect(q('[data-story-left] [data-variant="primary"]')).toBeNull()
  })

  it('外发说明：第一层、第二层、已连接都在连接区下方；高级版那一层只隐去、仍占位（主按钮不跳位）', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    useLicenseStore.setState({ status: LICENSE_ON })
    await toAssistant()
    const note = () => q('[data-story-below] > [data-connect-outbound]')
    expect(note()!.textContent).toContain(t('settings.connectAi.outbound.reference', { ns: 'dialogs' }))
    expect(note()!.textContent).toContain(t('settings.connectAi.outbound.drawing', { ns: 'dialogs' }))
    expect(note()!.hasAttribute('data-hidden')).toBe(false)
    await click('[data-connect-layer-open="extra"]')
    expect(note()).not.toBeNull()
    expect(note()!.hasAttribute('data-hidden')).toBe(true)
    expect(note()!.getAttribute('aria-hidden')).toBe('true')
    await click('[data-connect-layer-back]')
    expect(note()!.hasAttribute('data-hidden')).toBe(false)
  })

  it('「示例播放中 / 重播示例」在左栏最底一行，与「跳过，直接进入工作台」同一行', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    const leave = q('[data-story-leave]')!
    expect(leave.parentElement!.querySelector('[data-story-demo-playing]')).not.toBeNull()
    expect(q('[data-story-below] [data-story-demo-playing]')).toBeNull()
    await report({ ylabel: 'Conversion (–)', demo: 'done' })
    expect(leave.parentElement!.querySelector('[data-story-replay]')).not.toBeNull()
  })

  it('在助手站期间连上（能力表轮询到新的可用连接）：收成「已连接」一行，「稍后」换成「继续」', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    expect(q('[data-story-next]')!.textContent).toContain(later())
    await act(async () => useAiStore.setState({ caps: connectCapsOf([connection('kimi', { label: 'Kimi' })]) }))
    expect(q('[data-story-connected]')!.textContent).toContain('Kimi')
    expect(q('[data-story-next]')!.textContent).toContain(cont())
  })

  it('许可可用：第一层第 4 行是高级版，进去是激活码胶囊与「购买」，不出现价格', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    useLicenseStore.setState({ status: LICENSE_ON })
    await toAssistant()
    const rows = [...host.querySelectorAll('[data-connect-layered="root"] [data-connect-starter]')].map((x) => x.getAttribute('data-connect-starter'))
    expect(rows).toEqual(['subscription', 'key', 'other', 'extra'])
    expect(q('[data-connect-starter="extra"]')!.textContent).toContain(t('onboarding.story.connect.pro', { ns: 'dialogs', product: 'Tavotto' }))
    await click('[data-connect-layer-open="extra"]')
    expect(q('[data-connect-layered="extra"] [data-story-pro]')).not.toBeNull()
    expect(q('[data-license-capsule]')).not.toBeNull()
    expect(q('[data-license-action="buy"]')).not.toBeNull()
    expect(q('[data-story-pro]')!.textContent).not.toMatch(/[¥$￥]|\d+\s*元/)
  })

  it('还没读过许可状态：进助手站时读一次', async () => {
    const load = vi.fn(async () => useLicenseStore.setState({ status: LICENSE_ON }))
    useLicenseStore.setState({ status: null, load })
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    expect(load).toHaveBeenCalledTimes(1)
    expect(q('[data-connect-starter="extra"]')).not.toBeNull()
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
    // 窄窗：四件事与连接区照常在，右侧看不到示例，第四格不点亮
    expect(host.querySelectorAll('[data-story-task]').length).toBeGreaterThanOrEqual(3)
    expect(host.querySelectorAll('[data-story-task][data-active]').length).toBe(0)
    expect(q('[data-story-connect]')).not.toBeNull()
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

describe('助手站左栏实测降档（LEFT_FITS：挂上之后量，取放得下的最高一档）', () => {
  // jsdom 没有布局：按元素桩出各块的高度——标题 100、连接区及以下 300、四件事按它此刻的档（带说明 200 / 只留名称 120 /
  // 只留名称且收紧 90），内容区可用高度 = ROOM。各档要的高度：full 600、names 520、names + compact 490
  let room = 1000
  const height = (el: HTMLElement): number => {
    if (el.hasAttribute('data-story-tasks')) return el.closest('[data-story-compact]') ? 90 : { full: 200, names: 120 }[el.getAttribute('data-tier') as 'full' | 'names']
    if (el.tagName === 'H1') return 100
    if (el.hasAttribute('data-story-below')) return 300
    return 0
  }
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return height(this)
    })
    vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
      return this.hasAttribute('data-story-step') ? room : 0
    })
  })
  afterEach(() => vi.restoreAllMocks())
  const enter = async () => {
    useAiStore.setState({ caps: connectCapsOf([], { data_figure_enabled: true }) })
    await toAssistant()
  }
  const tier = () => q('[data-story-tasks]')!.getAttribute('data-tier')
  it('放得下：每格图标 + 名称 + 说明，两两成行（最高一档）', async () => {
    room = 1000
    await enter()
    expect(tier()).toBe('full')
    expect(q('[data-story-step]')!.getAttribute('data-story-fit')).toBe('0')
    expect(host.querySelectorAll('[data-story-task-hint]').length).toBe(4)
    expect(host.querySelectorAll('[data-story-task] [data-story-glyph]').length).toBe(4)
    expect(q('[data-story]')!.hasAttribute('data-story-compact')).toBe(false)
  })
  it('带说明放不下：先藏说明，只留名称，仍两两成行', async () => {
    room = 560
    await enter()
    expect(tier()).toBe('names')
    expect(q('[data-story-tasks]')!.getAttribute('data-cols')).toBe('2')
    expect(host.querySelectorAll('[data-story-task-hint]').length).toBe(0)
    expect(host.querySelectorAll('[data-story-task-name]').length).toBe(4)
  })
  it('名称也放不下：连接区收紧、四件事仍是两列带图标（不收成一排纯文字），不滚动', async () => {
    room = 495
    await enter()
    expect(tier()).toBe('names')
    expect(q('[data-story-tasks]')!.getAttribute('data-cols')).toBe('2')
    expect(host.querySelectorAll('[data-story-task] [data-story-glyph]').length).toBe(4)
    expect([...host.querySelectorAll('[data-story-task-name]')].map((x) => x.textContent)).toEqual(['分析数据并出图', '修复运行环境', '按审阅意见修改', '按一句话改图'])
    expect(q('[data-story]')!.hasAttribute('data-story-compact')).toBe(true)
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(false)
    expect(q('[data-story-fit-fade]')).toBeNull()
    expect(q('[data-story-next]')).not.toBeNull()
  })
  it('最低一档仍放不下：左栏内容区可滚动、底部渐隐；外发说明仍在、不隐去', async () => {
    room = 300
    await enter()
    expect(tier()).toBe('names')
    expect(q('[data-story]')!.hasAttribute('data-story-compact')).toBe(true)
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(true)
    expect(q('[data-story-fit-fade]')).not.toBeNull()
    const note = q('[data-story-below] > [data-connect-outbound]')!
    expect(note.hasAttribute('data-hidden')).toBe(false)
    expect(note.textContent).toContain(t('settings.connectAi.outbound.drawing', { ns: 'dialogs' }))
  })
  it('窗口变高后（内容区尺寸变了）从最高一档重量', async () => {
    room = 450
    await enter()
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(true)
    room = 1000
    // 内容区尺寸变化由 ResizeObserver 报（jsdom 没有，就直接换语言触发同一条重量）
    await act(async () => {
      await i18n.changeLanguage('en-US')
    })
    expect(tier()).toBe('full')
    await act(async () => {
      await i18n.changeLanguage('zh-CN')
    })
  })
})
