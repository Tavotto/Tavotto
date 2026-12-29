/**
 * 会话卡片的动作按钮（ADR 0021 §9.3）。
 *
 * `NativeSession` 的每一条命令都走 `_require_barrier()`——continue / detach /
 * terminate 三个都是。所以**非屏障状态下渲染它们，等于渲染三个必然失败的
 * 按钮**：点下去只会拿到 `native_session_not_at_barrier`，而那句话描述的是
 * 正常状态、不是故障。
 *
 * 与「作废的 descriptor 不留一个点了也没用的运行并连接」是同一个形状。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'
import { CircleAlert } from '@/components/ui/icons'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { NativeSessionInfo, NativeSessionState } from '@/lib/api'
import { NativeSessionCards } from '@/components/NativeSessionCards'
import { useEnvStore } from '@/store/envStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useProjectPreparationStore } from '@/store/projectPreparationStore'
import { useUiStore } from '@/store/uiStore'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  cancelNativeSession: vi.fn(),
  installNativeGgplotPackages: vi.fn(),
  startNativeGgplot: vi.fn(),
  requestAiFixR: vi.fn(),
  fetchAiFix: vi.fn(),
  hasUsableAi: () => true,
}))
import { ApiError, cancelNativeSession, fetchAiFix, installNativeGgplotPackages, requestAiFixR, startNativeGgplot } from '@/lib/api'
import { useAiFixStore } from '@/store/aiFixStore'
import { useAiStore } from '@/store/aiStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const session = (over: Partial<NativeSessionInfo> = {}): NativeSessionInfo => ({
  session_id: 'native-1',
  project_root: '/p/figures',
  interpreter: '/p/.venv/bin/python',
  interpreter_fingerprint: 'fp',
  target_kind: 'script',
  target_display: 'fig.py',
  cwd: '/p',
  arg_count: 0,
  python_version: '3.12.1',
  state: 'running_script' as NativeSessionState,
  barrier_reason: '',
  process_pid: 42,
  stems: [],
  descriptors: [],
  script_error: null,
  terminal_error: null,
  exit_code: null,
  figures_captured: 0,
  started_at: 1,
  last_event_at: 1,
  sequence: 1,
  editable: false,
  ...over,
})

let root: Root
let host: HTMLDivElement

const render = () => act(() => root.render(<NativeSessionCards />))
const put = (one: NativeSessionInfo) =>
  useNativeSessionStore.setState({ sessions: { [one.session_id]: one } })
const reset = () =>
  useNativeSessionStore.setState({
    epoch: 0,
    pendingQueue: [],
    sessions: {},
    busy: {},
    errors: {},
    conflicts: {},
    builtSeq: {},
    ggplotLaunches: {},
    ggplotSetup: {},
    ggplotDialogRequest: null,
  })

beforeEach(() => {
  vi.restoreAllMocks()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  reset()
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  reset()
})

const labels = () =>
  Array.from(document.body.querySelectorAll('button')).map((b) => b.textContent ?? '')
const has = (needle: string) => labels().some((t) => t.includes(needle))

describe('NativeSessionCards 的动作按钮', () => {
  const RUNNING: NativeSessionState[] = [
    'starting_python',
    'running_script',
    'waiting_for_figure',
    'continuing',
  ]

  it.each(RUNNING)('%s：三个动作一个都不渲染（点下去必然失败）', (state) => {
    put(session({ state, editable: false }))
    render()
    expect(has('继续运行脚本')).toBe(false)
    expect(has('脱离接管'), '「脱离接管」也走 _require_barrier，非屏障处必然失败').toBe(false)
    expect(has('终止脚本')).toBe(false)
  })

  it('屏障处三个都在——那才是它们能用的时刻', () => {
    put(session({ state: 'barrier', editable: true }))
    render()
    expect(has('继续运行脚本')).toBe(true)
    expect(has('脱离接管')).toBe(true)
    expect(has('终止脚本')).toBe(true)
  })

  it('状态那一行照常说话——按钮没了不等于用户不知道发生了什么', () => {
    put(session({ state: 'running_script' }))
    render()
    expect(document.body.textContent).toContain('脚本正在运行')
    expect(document.body.textContent).toContain('fig.py')
  })

  it('终态只留一个「关闭」，没有动作按钮', () => {
    put(session({ state: 'ended', exit_code: 0, editable: false }))
    render()
    expect(has('继续运行脚本')).toBe(false)
    expect(has('脱离接管')).toBe(false)
    expect(document.body.textContent).toContain('已结束')
  })
})

// 准备条目只需要「当前尝试的计划号」这一个事实（与 `PreparationCard.useStopRun` 同一把尺子）
const prepEntry = (key: string, attempt: string) => ({ key, report: { provider: { attempt_id: attempt } } }) as never
/** 准备界面此刻可见的那张卡 / 角标代表 `fig.py` 这个条目（聚焦 + 展开或角标） */
const putPrepSurface = (attempt: string, mode: 'card' | 'pill' | 'closed' = 'card') => {
  useProjectPreparationStore.setState({ entries: { 'script:fig.py': prepEntry('script:fig.py', attempt) }, focus: 'script:fig.py' })
  useUiStore.setState({ guideCard: mode })
}

describe('桌面拥有的会话不出「tavotto run」式卡（V2 PR4 第二轮，D1）', () => {
  beforeEach(() => {
    useProjectPreparationStore.setState({ entries: {}, focus: null })
    useUiStore.setState({ guideCard: 'closed' })
    vi.mocked(cancelNativeSession).mockReset()
  })

  it('owner=desktop 且存在对应的准备卡（launch_id 对得上）：一张 native 卡都没有，哪个状态都一样', async () => {
    putPrepSurface('plan-1')
    for (const state of ['running_script', 'barrier', 'ended', 'failed'] as NativeSessionState[]) {
      put(session({ owner: 'desktop', launch_id: 'plan-1', state, editable: state === 'barrier' }))
      await render()
      expect(document.body.querySelector('[data-native-session-cards]')).toBeNull()
    }
  })

  // Codex #1044 r4280516790：刷新 / A→B→A 之后准备 store 是空的，仍在跑的桌面会话不能既没卡也没停止入口
  it('准备 store 里没有对应条目（刷新后）：仍在跑的桌面会话照常出卡，并给「停止运行」；点它走取消端点', async () => {
    put(session({ owner: 'desktop', launch_id: 'plan-1', state: 'running_script' }))
    vi.mocked(cancelNativeSession).mockResolvedValue({ confirmed: true, session: session({ owner: 'desktop', state: 'ended' }) } as never)
    await render()
    const stop = document.body.querySelector('[data-native-stop-owned]') as HTMLButtonElement
    expect(stop?.textContent).toBe('停止运行')
    expect(document.body.textContent).not.toContain('放手')
    await act(async () => stop.click())
    expect(cancelNativeSession).toHaveBeenCalledWith('native-1')
  })

  // Codex #1044 r4280601857：准备界面只有一个焦点，隐藏判据看的是「此刻可见的面」，不是「有没有条目」
  it('A 在跑时打开了 B 的卡（A 的条目还在 entries 里、但可见的面是 B）：A 的 native 卡可见且能停', async () => {
    useProjectPreparationStore.setState({
      entries: { 'script:a.py': prepEntry('script:a.py', 'plan-A'), 'script:b.py': prepEntry('script:b.py', 'plan-B') },
      focus: 'script:b.py',
    })
    useUiStore.setState({ guideCard: 'card' })
    put(session({ owner: 'desktop', launch_id: 'plan-A', state: 'running_script' }))
    await render()
    expect(document.body.querySelector('[data-native-stop-owned]')).not.toBeNull()
  })

  it('A 本身在前台：card / pill 都隐藏；收起（closed，没有可见的面）则显示', async () => {
    put(session({ owner: 'desktop', launch_id: 'plan-1', state: 'running_script' }))
    for (const [mode, shown] of [['card', false], ['pill', false], ['closed', true]] as const) {
      putPrepSurface('plan-1', mode)
      await render()
      expect(!!document.body.querySelector('[data-native-stop-owned]'), mode).toBe(shown)
    }
  })

  it('准备条目存在但计划号对不上（它的停止路径也找不到这个会话）：同样出卡', async () => {
    putPrepSurface('plan-OTHER')
    put(session({ owner: 'desktop', launch_id: 'plan-1', state: 'running_script' }))
    await render()
    expect(document.body.querySelector('[data-native-stop-owned]')).not.toBeNull()
  })

  it('停止被拒：卡上如实显示错误，按钮恢复可再点', async () => {
    put(session({ owner: 'desktop', launch_id: 'plan-1', state: 'running_script' }))
    vi.mocked(cancelNativeSession).mockRejectedValue(new ApiError('x', 409, { code: 'native_session_not_found' }))
    await render()
    await act(async () => (document.body.querySelector('[data-native-stop-owned]') as HTMLButtonElement).click())
    expect(document.body.querySelector('[role="alert"]')).not.toBeNull()
    expect((document.body.querySelector('[data-native-stop-owned]') as HTMLButtonElement).disabled).toBe(false)
  })

  it('已结束的桌面会话没有准备卡也不出卡（不堆历史）', async () => {
    put(session({ owner: 'desktop', launch_id: 'plan-1', state: 'ended' }))
    await render()
    expect(document.body.querySelector('[data-native-session-cards]')).toBeNull()
  })

  it('终端拥有的照旧显示；两种并存时只显示终端那条', async () => {
    useNativeSessionStore.setState({
      sessions: {
        a: session({ session_id: 'a', owner: 'desktop', launch_id: 'plan-1' }),
        b: session({ session_id: 'b', owner: 'terminal' }),
        c: session({ session_id: 'c' }), // 老后端没有 owner：按终端算
      },
    })
    putPrepSurface('plan-1')
    await render()
    expect(document.body.querySelectorAll('[data-native-session-cards] > *')).toHaveLength(2)
  })
})

describe('ggplot2 的已知失败按码说人话', () => {
  it('带码的失败显示本地化文案并代入参数，不漏英文原文', () => {
    put(session({
      capture_source: 'ggplot2',
      state: 'ended',
      exit_code: 1,
      target_display: 'fig.R',
      script_error: {
        message: 'The named ggplot object is absent.',
        code: 'r_object_absent',
        params: { object: 'p' },
      },
    }))
    render()
    expect(document.body.textContent).toContain('脚本里没有叫「p」的图')
    expect(document.body.textContent).not.toContain('The named ggplot object is absent.')
  })

  it('不认识的码与 R 自己的报错照旧显示原文', () => {
    put(session({
      capture_source: 'ggplot2',
      state: 'ended',
      exit_code: 1,
      target_display: 'fig.R',
      script_error: { message: 'object of type closure is not subsettable', code: 'r_new_unknown' },
    }))
    render()
    expect(document.body.textContent).toContain('object of type closure is not subsettable')
  })
})

// ---------------------------------------------------------------------------
// 缺 R 包：卡片上就地「安装这些包」→ 安装中 → 装好后用同一组参数重新运行 / 失败重试（ADR 0224 修订）
// ---------------------------------------------------------------------------
describe('NativeSessionCards 缺 R 包', () => {
  const launch = { script: 'fig.R', object: 'p', frame_pt: [432, 288] as [number, number], library: '/home/me/Rlib' }
  const missingR = (over: Partial<NativeSessionInfo> = {}) =>
    session({
      target_display: 'fig.R',
      capture_source: 'ggplot2',
      owner: 'desktop',
      state: 'failed',
      script_error: { message: 'x', code: 'r_packages_missing', params: { packages: 'ggplot2, svglite' } },
      ...over,
    })
  const rerun = session({ session_id: 'native-2', target_display: 'fig.R', capture_source: 'ggplot2', owner: 'desktop', state: 'running_script', sequence: 5 })
  const flush = () => act(async () => { await Promise.resolve(); await Promise.resolve() })
  const click = async (text: string) => {
    await act(async () => {
      Array.from(document.body.querySelectorAll('button')).find((b) => b.textContent?.trim() === text)!.click()
    })
    await flush()
  }

  beforeEach(() => {
    vi.mocked(installNativeGgplotPackages).mockReset()
    vi.mocked(startNativeGgplot).mockReset()
    vi.mocked(startNativeGgplot).mockResolvedValue({ session: rerun })
  })

  it('一句话 + 主按钮「安装这些包」+ 小字「我自己装」（悬停写明 install.packages 命令）', () => {
    put(missingR())
    render()
    expect(document.body.textContent).toContain('还缺 ggplot2、svglite')
    expect(has('安装这些包')).toBe(true)
    const self = document.body.querySelector('[data-native-setup-copy]') as HTMLElement
    expect(self.textContent).toBe('我自己装')
    expect(self.title).toContain('install.packages(c("ggplot2", "svglite"))')
  })

  it('只缺一个包（library() 缺的）也一样，命令写成单个包名', () => {
    put(missingR({ script_error: { message: 'x', code: 'r_package_missing', params: { package: 'dplyr' } } }))
    render()
    expect(document.body.textContent).toContain('还缺 dplyr')
    expect((document.body.querySelector('[data-native-setup-copy]') as HTMLElement).title).toContain('install.packages("dplyr")')
  })

  it('不是桌面拥有的会话、或别的失败码：不给安装按钮', () => {
    put(missingR({ owner: 'terminal' }))
    render()
    expect(has('安装这些包')).toBe(false)
    act(() => root.unmount())
    root = createRoot(host)
    put(missingR({ script_error: { message: 'boom', code: 'r_object_absent', params: { object: 'p' } } }))
    render()
    expect(has('安装这些包')).toBe(false)
  })

  it('安装中：按钮换成点阵进度，点击即同意（不再弹确认）；装好后用同一组参数重新运行并收起旧卡', async () => {
    put(missingR())
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    let finish!: () => void
    vi.mocked(installNativeGgplotPackages).mockReturnValue(new Promise((resolve) => { finish = () => resolve({ installed: ['ggplot2', 'svglite'], failed: [] }) }))
    render()
    await click('安装这些包')
    expect(vi.mocked(installNativeGgplotPackages).mock.calls[0]![0]).toEqual({ packages: ['ggplot2', 'svglite'], library: '/home/me/Rlib' })
    expect(document.body.textContent).toContain('正在安装 ggplot2、svglite…')
    expect(document.body.querySelector('[data-native-setup-progress]')).not.toBeNull()
    expect(has('安装这些包')).toBe(false)
    expect(document.querySelector('[role="dialog"]'), '点击即同意，不弹确认').toBeNull()
    await act(async () => { finish() })
    await flush()
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toEqual(launch)
    const state = useNativeSessionStore.getState()
    expect(state.sessions['native-1'], '旧的缺包卡收起').toBeUndefined()
    expect(state.sessions['native-2']).toBeDefined()
    expect(state.ggplotLaunches['native-2']).toEqual(launch)
  })

  it('安装失败：一句原因 + 主按钮「重试」+「复制安装命令」；重试成功照样重新运行', async () => {
    put(missingR())
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    vi.mocked(installNativeGgplotPackages).mockRejectedValueOnce(
      new ApiError('x', 502, { code: 'r_install_failed', params: { packages: 'ggplot2, svglite' } }),
    )
    render()
    await click('安装这些包')
    // 卡片一行放短句，完整原因在 title
    expect(document.body.textContent).toContain('ggplot2、svglite 安装失败')
    const failedLine = document.body.querySelector('[data-native-setup="failed"]') as HTMLElement
    expect(failedLine.title).toContain('这些 R 包没装上：ggplot2, svglite')
    expect(has('重试')).toBe(true)
    expect((document.body.querySelector('[data-native-setup-copy]') as HTMLElement).textContent).toBe('复制安装命令')
    expect(startNativeGgplot).not.toHaveBeenCalled()
    vi.mocked(installNativeGgplotPackages).mockResolvedValueOnce({ installed: ['ggplot2', 'svglite'], failed: [] })
    await click('重试')
    expect(installNativeGgplotPackages).toHaveBeenCalledTimes(2)
    expect(startNativeGgplot).toHaveBeenCalledTimes(1)
  })

  it('重启后拿不到启动参数：不按 PATH 上的默认 R 去装，弹出「用 R 运行」对话框让用户重选环境', async () => {
    put(missingR())
    render()
    await click('安装这些包')
    expect(installNativeGgplotPackages, '不知道当初用的哪套 R，不许装进默认环境').not.toHaveBeenCalled()
    expect(startNativeGgplot).not.toHaveBeenCalled()
    // 对话框挂在会话卡旁边：脚本列表那一行没挂载（别的左栏页 / 收起 / 搜索滤掉）也照样弹出来
    await flush()
    expect(useNativeSessionStore.getState().ggplotDialogRequest, '请求已被宿主接走').toBeNull()
    expect(document.querySelector('[role="dialog"]')?.textContent, '弹出「用 R 运行」对话框').toContain('fig.R')
  })

  it('四态等高：两行各是固定行高（文件名行 h-6、一句话 + 按钮行 h-7），缺包 / 安装中不随状态跳', async () => {
    put(missingR())
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    render()
    const card = () => document.body.querySelector('[data-native-session-cards] section') as HTMLElement
    const rows = () => [card().querySelector('header')!.className, card().querySelector('[data-native-setup]')!.parentElement!.className]
    expect(rows()[0]).toContain('h-6')
    expect(rows()[1]).toContain('h-7')
    let finish!: () => void
    vi.mocked(installNativeGgplotPackages).mockReturnValueOnce(new Promise((resolve) => { finish = () => resolve({ installed: [], failed: [] }) }))
    await click('安装这些包')
    expect(rows(), '安装中').toEqual([expect.stringContaining('h-6'), expect.stringContaining('h-7')])
    expect(card().querySelector('[data-native-setup="installing"]')).not.toBeNull()
    await act(async () => { finish() })
    await flush()
  })

  it('失败态同样两行定高，原因是一行、入口不断行；右侧只有一个关闭 ×', async () => {
    put(missingR())
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    vi.mocked(installNativeGgplotPackages).mockRejectedValueOnce(
      new ApiError('x', 502, { code: 'r_install_offline', params: {} }),
    )
    render()
    await click('安装这些包')
    const card = document.body.querySelector('[data-native-session-cards] section') as HTMLElement
    expect(card.querySelector('header')!.className).toContain('h-6')
    expect(card.querySelector('[data-native-setup]')!.parentElement!.className).toContain('h-7')
    expect(card.textContent).toContain('无法连接 R 包镜像')
    expect((card.querySelector('[data-native-setup="failed"]') as HTMLElement).title).toContain('检查网络后点「重试」')
    expect(card.querySelectorAll('button[aria-label="关闭"]')).toHaveLength(1)
    expect(Array.from(card.querySelectorAll('button')).find((b) => b.textContent === '重试')!.className).toContain('whitespace-nowrap')
    expect(card.querySelector('[data-native-setup-copy]')!.className).toContain('whitespace-nowrap')
    const circle = renderToStaticMarkup(<CircleAlert size={16} />).match(/ d="([^"]+)"/)![1]!
    expect(card.querySelector('header svg')!.innerHTML, '失败图标是细线圆圈叹号').toContain(circle)
  })

  it('包名多于 2 个：只说「ggplot2 等 3 个包」，完整列表放 title', () => {
    put(missingR({ script_error: { message: 'x', code: 'r_packages_missing', params: { packages: 'ggplot2, svglite, jsonlite' } } }))
    render()
    const line = document.body.querySelector('[data-native-setup]') as HTMLElement
    expect(line.textContent).toContain('还缺 ggplot2 等 3 个包')
    expect(line.title).toBe('ggplot2、svglite、jsonlite')
    expect(document.body.querySelectorAll('button[aria-label="关闭"]')).toHaveLength(1)
  })
})

// ---------------------------------------------------------------------------
// R 环境类失败：第二行次按钮「让 AI 修复」开一次 R 修复会话（ADR 0221 修订 §十二-1；用户 2026-12-02 选第二行次按钮）
// ---------------------------------------------------------------------------
describe('NativeSessionCards 让 AI 修复 R 环境', () => {
  const launch = { script: 'fig.R', object: 'p', frame_pt: [432, 288] as [number, number], rscript: '/opt/R/bin/Rscript', library: '/home/me/Rlib' }
  const failedR = (over: Partial<NativeSessionInfo> = {}) =>
    session({ target_display: 'fig.R', capture_source: 'ggplot2', owner: 'desktop', state: 'failed', ...over })
  const flush = () => act(async () => { await Promise.resolve(); await Promise.resolve() })
  const fixButton = () => document.body.querySelector('[data-native-ai-fix]') as HTMLButtonElement | null

  beforeEach(() => {
    vi.mocked(requestAiFixR).mockReset()
    vi.mocked(fetchAiFix).mockReset()
    vi.mocked(fetchAiFix).mockResolvedValue({ state: 'running' } as never)
    useAiStore.setState({ caps: { ai_fix_available: true } as never })
    useAiFixStore.setState({ entries: {} })
  })
  afterEach(() => {
    for (const key of Object.keys(useAiFixStore.getState().entries)) useAiFixStore.getState().clear(key)
  })

  it('包库打不开：原因一行右侧出现「让 AI 修复」，点了带上启动时的 Rscript / 包库与失败码', async () => {
    put(failedR({ script_error: { message: 'cannot open library', code: 'r_library_unavailable', params: {} } }))
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    vi.mocked(requestAiFixR).mockResolvedValue({ ok: true, fix_id: 'fx_1' })
    render()
    expect(fixButton()?.textContent).toBe('让 AI 修复')
    await act(async () => { fixButton()!.click() })
    await flush()
    expect(vi.mocked(requestAiFixR).mock.calls[0]![0]).toEqual({
      script: 'fig.R',
      rscript: '/opt/R/bin/Rscript',
      library: '/home/me/Rlib',
      error: { code: 'r_library_unavailable', message: 'cannot open library', params: {} },
    })
    expect(useAiFixStore.getState().entries['r:native-1']?.fixId).toBe('fx_1')
    expect(document.body.querySelector('[data-ai-fix-phase]'), '同一张卡换成修复流程').not.toBeNull()
    expect(fixButton()).toBeNull()
  })

  it('AI 记住了另一个 Rscript / 包库：改写这张卡的启动参数（library: null = 不指定），之后重跑都用它', async () => {
    vi.mocked(startNativeGgplot).mockReset()
    vi.mocked(startNativeGgplot).mockResolvedValue({ session: session({ session_id: 'native-9' }) } as never)
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    useNativeSessionStore.getState().setGgplotRuntime('native-1', { rscript: '/usr/local/bin/Rscript', library: null })
    await act(async () => {
      await useNativeSessionStore.getState().rerunGgplot('native-1')
    })
    expect(vi.mocked(startNativeGgplot).mock.calls[0]![0]).toEqual({
      script: 'fig.R',
      object: 'p',
      frame_pt: [432, 288],
      rscript: '/usr/local/bin/Rscript',
    })
  })

  it('修复结束（没修好也算）时状态带 r_runtime：卡片的启动参数跟着改', async () => {
    put(failedR({ script_error: { message: 'x', code: 'r_library_unavailable', params: {} } }))
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    vi.mocked(requestAiFixR).mockResolvedValue({ ok: true, fix_id: 'fx_1' })
    vi.mocked(fetchAiFix).mockResolvedValue({
      fix_id: 'fx_1', state: 'finished', outcome: 'not_fixed', summary: 'x', reason: '', card: null, steps: 1, seq: 1,
      r_runtime: { rscript: '/usr/local/bin/Rscript', library: '/home/me/R2' },
    } as never)
    render()
    await act(async () => { fixButton()!.click() })
    await flush()
    await act(async () => { await useAiFixStore.getState().refresh('r:native-1') })
    expect(useNativeSessionStore.getState().ggplotLaunches['native-1']).toEqual({
      ...launch,
      rscript: '/usr/local/bin/Rscript',
      library: '/home/me/R2',
    })
  })

  it('Rscript 起不来（terminal_error）也给', () => {
    put(failedR({ terminal_error: { code: 'interpreter_not_executable', message: 'no R' } }))
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    render()
    expect(fixButton()).not.toBeNull()
  })

  it('脚本自己的问题（找不到对象 / 未知码）、终端拥有的会话、拿不到启动参数：都不给', () => {
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    const overs: Partial<NativeSessionInfo>[] = [
      { script_error: { message: 'x', code: 'r_object_absent', params: { object: 'p' } } },
      { script_error: { message: 'boom', code: 'r_new_unknown' } },
      { owner: 'terminal' as const, script_error: { message: 'x', code: 'r_library_unavailable', params: {} } },
    ]
    for (const over of overs) {
      put(failedR(over))
      render()
      expect(fixButton(), JSON.stringify(over)).toBeNull()
      act(() => root.unmount())
      root = createRoot(host)
      useNativeSessionStore.setState({ sessions: {} })
    }
    useNativeSessionStore.setState({ ggplotLaunches: {} })
    put(failedR({ script_error: { message: 'x', code: 'r_library_unavailable', params: {} } }))
    render()
    expect(fixButton(), '不知道当初用的哪套 R').toBeNull()
  })

  it('缺包卡：没装过不给（主按钮是「安装这些包」）；装包失败后出现在「重试」左边', async () => {
    put(failedR({ script_error: { message: 'x', code: 'r_packages_missing', params: { packages: 'ggplot2' } } }))
    useNativeSessionStore.setState({ ggplotLaunches: { 'native-1': launch } })
    vi.mocked(installNativeGgplotPackages).mockRejectedValueOnce(
      new ApiError('x', 502, { code: 'r_install_offline', params: {} }),
    )
    render()
    expect(fixButton()).toBeNull()
    await act(async () => {
      Array.from(document.body.querySelectorAll('button')).find((b) => b.textContent?.trim() === '安装这些包')!.click()
    })
    await flush()
    const buttons = Array.from(document.body.querySelectorAll('[data-native-setup="failed"] ~ button')).map((b) => b.textContent)
    expect(buttons).toEqual(['让 AI 修复', '重试'])
  })
})

describe('R 会话找不到数据：选了「稍后」以后还能再指认（ADR 0259）', () => {
  const offer = {
    script: 'fig.R', requested: 'data/input.csv', absolute: false, via: 'open', probe_kind: 'file', others: [], linked: false,
  }
  const ended = session({
    state: 'ended', owner: 'desktop', capture_source: 'ggplot2', target_display: 'fig.R', exit_code: 1,
    script_error: { message: "cannot open file 'data/input.csv'" }, missing_input: offer,
  })
  const button = () => host.querySelector<HTMLButtonElement>('[data-native-missing-input]')

  it('卡片不收成一行，按钮打开同一个弹窗', () => {
    put(ended)
    useNativeSessionStore.setState({ ggplotLaunches: { [ended.session_id]: { script: 'fig.R', object: 'p', frame_pt: [1, 1] } } })
    render()
    act(() => button()!.click())
    expect(useEnvStore.getState().missingInput).toEqual(offer)
    act(() => useEnvStore.setState({ missingInput: null }))
  })

  it('接不上重跑的（没有启动参数）不给按钮', () => {
    put(ended)
    useNativeSessionStore.setState({ ggplotLaunches: {} })
    render()
    expect(button()).toBeNull()
  })
})
