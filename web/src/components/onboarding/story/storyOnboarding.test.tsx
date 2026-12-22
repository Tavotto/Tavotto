/**
 * 故事线引导的外层组件（`StoryOnboarding`）：舞台画框换成一个记录器（只记它收到的命令），按左栏的锚点（`data-story-*`）点一遍。
 * 判据的主语：组件交给外层的回调（走完 / 离开 / 回到原项目）、关副本的两个出口、窄窗时左栏显示的话、收尾回顾列出的几行；
 * 助手站左栏渲染出的块（短标题、连接区：未连 / 已连收起 / 更换展开、高级版那一行；各排版档）、主按钮与右侧的气泡。
 * 舞台本身（真工作台、取景）不在这里测：取景与左栏选择在 `stageCamera.test.ts` / `storyModel.test.ts`，舞台在 `onboardingStage/`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { i18n, t } from '@/i18n'
import { STAGE_TABLE } from '@/onboardingStage/candidates'
import type { StageProgress } from '@/onboardingStage/protocol'
import { connectCapsOf, connection } from '@/components/settings/testCaps'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { LicenseStatus } from '@/lib/api'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { useAiStore } from '@/store/aiStore'
import { useLicenseStore } from '@/store/licenseStore'
import { PRO_NAME } from '@/lib/brand'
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

const { StoryOnboarding, CAPS_WAIT_MS } = await import('./StoryOnboarding')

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
  copy: null,
  render: { status: 'ready', error: false, rev: 2 },
  selected: ['axes_0.ylabel'],
  issues: [],
  ylabel: null,
  legendMoved: false,
  exported: false,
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
  // 进引导时的能力表预取（`loadCaps(false)`）：默认不发请求；要量它的用例自己换一个桩
  useAiStore.setState({ caps: null, loadCaps: () => Promise.resolve() })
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

  it('站名条是胶囊样式的进度：一条灰槽里各站等宽，当前站标 aria-current，站名条里没有能点的东西；切站时排法不变（固定另起一行）', async () => {
    await mount()
    // 单例：页面上只有一条站名条，下面的断言才是在说「这一条」（L-078）
    const routes = () => host.querySelectorAll<HTMLElement>('[data-story-route]')
    expect(routes()).toHaveLength(1)
    const route = routes()[0]!
    expect(route.tagName).toBe('OL')
    expect(route.className).toContain('rounded-full')
    expect(route.className).toContain('grid-flow-col')
    expect(route.className).toContain('basis-full')
    expect(route.querySelectorAll('button, a, [role="tab"], [tabindex]')).toHaveLength(0)
    expect(route.querySelectorAll('[aria-current="step"]')).toHaveLength(1)
    const before = route.className
    await dataToRefineDone()
    expect(routes()).toHaveLength(1)
    expect(routes()[0]!.className).toBe(before)
    const current = routes()[0]!.querySelectorAll('[aria-current="step"]')
    expect(current).toHaveLength(1)
    expect(current[0]!.getAttribute('data-story-station')).toBe('refine')
  })

  it('助手站不留结果：站名下没有结果行，收尾回顾只列做过的几件（没有连 AI 时不出连接那一行）', async () => {
    await mount()
    await dataToRefineDone()
    await next() // → 助手
    await next() // → 导出
    expect(q('[data-story-station="assistant"] [data-story-station-result]')).toBeNull()
    await click('[data-story-next]') // 导出
    await report({ ylabel: 'Conversion (–)', exported: true })
    await next() // → 收尾
    const dlg = (key: string, values: Record<string, unknown> = {}) => t(key, { ns: 'dialogs', ...values })
    const preview = last().preview!
    expect([...host.querySelectorAll('[data-story-recap] li')].map((x) => x.textContent)).toEqual([
      dlg('onboarding.story.finish.doneData', { name: STAGE_TABLE }),
      dlg('onboarding.story.finish.doneFigure', { name: t(`dataFigureV2.candidate.${preview}.title`, { ns: 'ai' }) }),
      dlg('onboarding.story.finish.doneYlabel', { text: 'Conversion (–)' }),
      dlg('onboarding.story.finish.doneExport'),
    ])
  })

  it('跳过：关副本，外层 onLeave', async () => {
    await mount()
    await click('[data-story-leave]')
    expect(props.onLeave).toHaveBeenCalledTimes(1)
    expect(api.close).toHaveBeenCalledTimes(1)
  })

  it('页面卸载时用 sendBeacon 那一条出口关一次副本（只关舞台报上来的那一份）', async () => {
    await mount()
    await act(async () => window.dispatchEvent(new Event('pagehide')))
    expect(api.beacon).toHaveBeenCalledTimes(1)
    expect(api.beacon).toHaveBeenLastCalledWith([])
    expect(api.close).not.toHaveBeenCalled()
  })

  it('出图站提前备好、还没进精修站的副本（舞台经 onCopies 报上来）：跳过引导与页面卸载都关它（#2556 Codex P2）', async () => {
    await mount()
    await act(async () => last().onCopies?.(['warm0001']))
    await act(async () => window.dispatchEvent(new Event('pagehide')))
    expect(api.beacon).toHaveBeenLastCalledWith(['warm0001'])
    await click('[data-story-leave]')
    expect(api.close).toHaveBeenLastCalledWith(['warm0001'])
  })

  it('外层收起时（没经过离开 / 收尾，直接卸载）也关掉报上来的副本', async () => {
    await mount()
    await act(async () => last().onCopies?.(['warm0002']))
    await act(async () => root.unmount())
    expect(api.close).toHaveBeenLastCalledWith(['warm0002'])
    root = createRoot(host)
  })

  it('舞台报过副本短 id：离开引导与页面卸载都只关这一份', async () => {
    await mount()
    await dataToRefineDone()
    await report({ copy: '0123abcd' })
    await act(async () => window.dispatchEvent(new Event('pagehide')))
    expect(api.beacon).toHaveBeenLastCalledWith(['0123abcd'])
    await click('[data-story-leave]')
    expect(api.close).toHaveBeenLastCalledWith(['0123abcd'])
  })
})

const toAssistant = async () => {
  await mount()
  await dataToRefineDone()
  await next()
  expect(step()).toBe('assistant')
}
const bubble = (id: string) => q(`[data-story-bubbles] [data-story-bubble="${id}"]`)
const later = () => t('onboarding.story.connect.later', { ns: 'dialogs' })
const cont = () => t('onboarding.story.continue', { ns: 'dialogs' })

describe('站做完的回调（onStationDone）只在离开一站时交站名', () => {
  it('脚本路：第一屏点「继续」只交 null（开始），运行之后离开才交 script；之后每站各一次', async () => {
    const done = vi.fn()
    await mount({ returnTo: { name: '论文图 3' }, onStationDone: done })
    await click('[data-story-option="script"]')
    await next() // → 运行（仍是脚本站）
    expect(step()).toBe('run')
    expect(done.mock.calls).toEqual([[null]])
    await next() // 运行 → 打开
    expect(done.mock.calls).toEqual([[null], ['script']])
    await next() // → 精修
    await report({ legendMoved: true, selected: [] })
    await next() // → 助手
    await next() // → 导出
    await next() // 导出
    await report({ legendMoved: true, exported: true })
    await next() // → 收尾
    await next() // 回到原项目
    expect(done.mock.calls.map(([x]) => x)).toEqual([null, 'script', 'open', 'refine', 'assistant', 'export'])
  })

  it('数据路：每站离开时各交一次；精修站「跳过这一步」不交', async () => {
    const done = vi.fn()
    await mount({ onStationDone: done })
    await click('[data-story-option="data"]')
    await next() // → 出图
    await next() // → 精修
    await click('[data-story-skip-step]')
    expect(step()).toBe('assistant')
    await next() // → 导出
    await next() // 导出
    await report({ exported: true })
    await next() // → 收尾
    expect(done.mock.calls.map(([x]) => x)).toEqual(['data', 'figure', 'assistant', 'export'])
  })
})

describe('「从数据到图」关着（进引导时固定）：只有脚本路', () => {
  it('第一站直接讲脚本路、没有两选一；站名线路按脚本路；助手站右侧没有数据相关的气泡；收尾是「导入我的脚本」', async () => {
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
    expect(bubble('fix')).not.toBeNull()
    expect(bubble('data')).toBeNull()
    // 氛围气泡是装饰：对读屏隐藏；强调气泡（用户点名的四件）照常读（2026-12-12）
    const shown = [...document.querySelectorAll<HTMLElement>('[data-story-bubbles] [data-story-bubble]')].filter(
      (el) => !el.closest('[aria-hidden="true"]'),
    )
    expect(shown.length).toBeGreaterThan(0)
    expect(shown.every((el) => el.hasAttribute('data-emph'))).toBe(true)
    expect(document.querySelectorAll('[data-story-bubble-ambient]:not([aria-hidden="true"])')).toHaveLength(0)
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
  it('没连 AI：左栏只有短标题 + 分层连接区第一层 + 主按钮「稍后」（文字样式），没有外发说明；进站刷新一次能力表并开始轮询', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    expect(watch.refresh).toHaveBeenCalled()
    expect(watch.active.at(-1)).toBe(true)
    expect(heading()).toBe(`${t('onboarding.story.assistant.lead', { ns: 'dialogs' })} `)
    expect(q('[data-story-heading-rest]')).toBeNull()
    // 内容区只有标题与「连接区 + 按钮」两块：没有四件事、选项、可粘贴的写法
    expect([...q('[data-story-step]')!.children].map((x) => x.tagName === 'H1' || x.hasAttribute('data-story-below'))).toEqual([true, true])
    expect(q('[data-story-tasks]')).toBeNull()
    expect(q('[data-connect-privacy]')).toBeNull()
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

  it('右侧是气泡矩阵（「从数据到图」开着时有「分析数据并出图」）；舞台这一站淡出', async () => {
    useAiStore.setState({ caps: connectCapsOf([], { data_figure_enabled: true }) })
    await toAssistant()
    expect(q('[data-story-bubbles]')).not.toBeNull()
    expect(bubble('data')).not.toBeNull()
    expect(last().hidden).toBe(true)
    await next() // → 导出
    expect(q('[data-story-bubbles]')).toBeNull()
    expect(last().hidden).toBe(false)
  })

  it('第一层点「填一个 API Key」进第二层（Key 类厂商），「←」回到第一层', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    await click('[data-connect-layer-open="key"]')
    expect(q('[data-connect-layered="keys"]')).not.toBeNull()
    expect(q('[data-connect-privacy]')).toBeNull()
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
    expect(q('[data-story-next]')!.textContent).toContain(cont())
    expect(q('[data-story-next]')!.getAttribute('data-variant')).toBe('primary')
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
    // 第三层也没有「隐私政策」链接（只在真连接弹窗里）
    expect(q('[data-connect-privacy]')).toBeNull()
  })

  it('第一行左侧是分层专用的短句「有 ChatGPT 订阅」；未连接时全页没有实心主按钮', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    const row = q('[data-connect-starter="subscription"]')!
    expect(row.textContent).toContain(t('settings.connectAi.starter.subscriptionLayered', { ns: 'dialogs' }))
    expect(row.textContent).not.toContain(t('settings.connectAi.starter.subscription', { ns: 'dialogs' }))
    expect(q('[data-story-left] [data-variant="primary"]')).toBeNull()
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
    expect(q('[data-connect-starter="extra"]')!.textContent).toContain(t('onboarding.story.connect.pro', { ns: 'dialogs', product: 'Tavotto', pro: PRO_NAME }))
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

})

describe('窗框让位', () => {
  it('macOS 红绿灯（overlay 窗框）：左栏上内边距固定 40（矮窗也不收），品牌标与红绿灯隔开约 19px；别的窗框不加', async () => {
    await mount()
    expect(q('[data-story-left]')!.style.paddingTop).toBe('')
    await act(async () => root.unmount())
    vi.stubGlobal('__TAURI_INTERNALS__', {})
    vi.stubGlobal('__TAVOTTO_WINDOW_CHROME__', 'overlay')
    root = createRoot(host)
    await mount()
    expect(q('[data-story-left]')!.style.paddingTop).toBe('40px')
  })
})

describe('助手站连接区等能力表（首启时主页阶段没人放能力表；Lab 打包版先画一行、再长出两行）', () => {
  const rowsOf = () => [...host.querySelectorAll('[data-story-connect] [data-connect-starter]')].map((el) => el.getAttribute('data-connect-starter'))
  const slot = () => q('[data-story-connect]')!

  it('进引导就预取一次能力表（不强刷）；已有能力表时不取', async () => {
    const load = vi.fn(() => Promise.resolve())
    useAiStore.setState({ caps: null, loadCaps: load })
    await mount()
    expect(load).toHaveBeenCalledWith(false)
    await act(async () => root.unmount())
    root = createRoot(host)
    load.mockClear()
    useAiStore.setState({ caps: connectCapsOf([]) })
    await mount()
    expect(load).not.toHaveBeenCalled()
  })

  it('能力表还没到：第一层一行都不画（「其他方式」也不画），槽按常见的 3 行留高；到了之后各行一次出现、整块淡入', async () => {
    useAiStore.setState({ caps: null, loadCaps: vi.fn(() => Promise.resolve()) })
    await toAssistant()
    expect(rowsOf()).toEqual([])
    expect(q('[data-story-connect-pending]')).not.toBeNull()
    expect(slot().getAttribute('data-rows')).toBe('3')
    expect(slot().getAttribute('data-caps')).toBe('pending')
    await act(async () => useAiStore.setState({ caps: connectCapsOf([]) }))
    expect(rowsOf()).toEqual(['subscription', 'key', 'other'])
    expect(q('[data-story-connect-pending]')).toBeNull()
    expect(slot().getAttribute('data-rows')).toBe('3')
    expect(slot().hasAttribute('data-caps')).toBe(false)
    expect(q('[data-story-connect-rows]')!.className).toContain('animate-fade-in')
  })

  it('挂上时能力表已经在（预取到了）：直接是各行，不另淡入', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    expect(rowsOf()).toEqual(['subscription', 'key', 'other'])
    expect(q('[data-story-connect-rows]')!.className).not.toContain('animate-fade-in')
  })

  it('强刷回来内容没变（新对象、同一份内容）：连接区的 DOM 一点不动', async () => {
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
    const seen: MutationRecord[] = []
    const mo = new MutationObserver((r) => seen.push(...r))
    mo.observe(slot(), { subtree: true, childList: true, attributes: true, characterData: true })
    await act(async () => useAiStore.setState({ caps: connectCapsOf([]) }))
    await act(async () => useAiStore.setState({ caps: connectCapsOf([]) }))
    mo.disconnect()
    expect(seen.map((r) => `${r.type} ${(r.target as Element).tagName ?? ''} ${r.attributeName ?? ''}`)).toEqual([])
  })

  it(`等了 ${CAPS_WAIT_MS / 1000} 秒还没到：退回只有「其他方式」一行，槽高收到 1 行`, async () => {
    useAiStore.setState({ caps: null, loadCaps: vi.fn(() => Promise.resolve()) })
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      await toAssistant()
      expect(rowsOf()).toEqual([])
      await act(async () => vi.advanceTimersByTime(CAPS_WAIT_MS - 100))
      expect(rowsOf()).toEqual([])
      await act(async () => vi.advanceTimersByTime(200))
      expect(rowsOf()).toEqual(['other'])
      expect(slot().getAttribute('data-rows')).toBe('1')
      expect(q('[data-story-connect-pending]')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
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
  it('助手站：左栏同宽窗（短标题 + 连接区 + 按钮），右侧不挂气泡', async () => {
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
    expect(heading()).toBe(`${t('onboarding.story.assistant.lead', { ns: 'dialogs' })} `)
    expect(q('[data-story-connect]')).not.toBeNull()
    expect(q('[data-story-bubbles]')).toBeNull()
    expect(q('[data-story]')!.hasAttribute('data-story-narrow')).toBe(true)
  })
  it('没有 matchMedia 的环境按宽窗处理，不抛', async () => {
    vi.stubGlobal('matchMedia', undefined)
    await mount()
    expect(q('[data-story]')!.hasAttribute('data-story-narrow')).toBe(false)
  })
})

describe('精修站等的是一张能操作的图', () => {
  const tick = (ms: number) => act(async () => vi.advanceTimersByTime(ms))
  const rendering = { status: 'rendering', error: false, rev: 1 }
  const start = async () => {
    await mount()
    await click('[data-story-option="data"]')
    await next()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await next()
    expect(step()).toBe('refine')
    expect(last().live).toBe('line_band')
  }
  afterEach(() => { vi.useRealTimers() })

  it.each([null, rendering])('副本已打开，首图还在等 %o，整个开局只用一次 6 秒', async (render) => {
    await start()
    await tick(2000)
    await report({ live: 'opening', render: null })
    await tick(3000)
    await report({ render })
    await tick(999)
    expect(last().live).toBe('line_band')
    await tick(1)
    expect(last().live).toBeNull()
    // 迟到的成功不能重新接通已放弃的引擎。
    await report({})
    expect(last().live).toBeNull()
  })

  it('首图已可操作就停表，等用户输入多久都不退回', async () => {
    await start()
    await tick(5999)
    await report({})
    await tick(60_000)
    expect(last().live).toBe('line_band')
  })

  it('收到副本失效立即退回，不等计时器，已输入的标题仍能完成这一步', async () => {
    await start()
    await report({ live: 'failed', ylabel: 'Time (min)', render: rendering })
    expect(last().live).toBeNull()
    expect((q('[data-story-next]') as HTMLButtonElement).disabled).toBe(false)
  })

  it('重画只等 4 秒，后来的标题不能被计时器里的旧标题覆盖', async () => {
    await start()
    await report({})
    await report({ ylabel: 'Seconds', render: rendering })
    await tick(3999)
    await report({ ylabel: 'Time (min)', render: rendering })
    expect(last().live).toBe('line_band')
    await tick(1)
    expect(last().live).toBeNull()
    expect(host.textContent).toContain('Time (min)')
    expect(host.textContent).not.toContain('Seconds')
  })

  it('离开并重进精修，第一次的计时器不能提前退回', async () => {
    await start()
    await tick(5500)
    await click('[data-story-back]')
    await report({ live: 'off', render: null })
    await next()
    await tick(5999)
    expect(last().live).toBe('line_band')
    await report({})
    await tick(10_000)
    expect(last().live).toBe('line_band')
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
  // jsdom 没有布局：按元素桩出各块的高度——标题 100、连接区及以下按档（正常 400 / 收紧 340），内容区可用高度 = ROOM。
  // 各档要的高度：正常 500、收紧 440
  let room = 1000
  const height = (el: HTMLElement): number => {
    if (el.tagName === 'H1') return 100
    if (el.hasAttribute('data-story-below')) return el.closest('[data-story-compact]') ? 340 : 400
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
    useAiStore.setState({ caps: connectCapsOf([]) })
    await toAssistant()
  }
  const fit = () => q('[data-story-step]')!.getAttribute('data-story-fit')
  it('放得下：最高一档（连接区不收紧），不滚动', async () => {
    room = 1000
    await enter()
    expect(fit()).toBe('0')
    expect(q('[data-story]')!.hasAttribute('data-story-compact')).toBe(false)
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(false)
  })
  it('正常一档放不下：连接区收紧，不滚动；主按钮仍在', async () => {
    room = 460
    await enter()
    expect(fit()).toBe('1')
    expect(q('[data-story]')!.hasAttribute('data-story-compact')).toBe(true)
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(false)
    expect(q('[data-story-fit-fade]')).toBeNull()
    expect(q('[data-story-next]')).not.toBeNull()
  })
  it('收紧一档仍放不下：左栏内容区可滚动、底部渐隐', async () => {
    room = 300
    await enter()
    expect(fit()).toBe('1')
    expect(q('[data-story]')!.hasAttribute('data-story-compact')).toBe(true)
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(true)
    expect(q('[data-story-fit-fade]')).not.toBeNull()
  })
  it('窗口变高后（内容区尺寸变了）从最高一档重量', async () => {
    room = 300
    await enter()
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(true)
    room = 1000
    // 内容区尺寸变化由 ResizeObserver 报（jsdom 没有，就直接换语言触发同一条重量）
    await act(async () => {
      await i18n.changeLanguage('en-US')
    })
    expect(fit()).toBe('0')
    expect(q('[data-story-step]')!.hasAttribute('data-story-fit-scroll')).toBe(false)
    await act(async () => {
      await i18n.changeLanguage('zh-CN')
    })
  })
})
