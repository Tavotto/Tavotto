/**
 * 主页（新手版 / 老手版）：哪一版只由 onboarding 状态决定；三个导入入口（按钮 /
 * 拖放区 / 拖放）都落到「打开脚本所在的目录」，给的是 .py 时接着「打开并运行」**那个**脚本；示例入口分「开始教程」与「只打开示例」；
 * 最近项目只摆点得开的那几条，其余功能在「全部项目」里一个不少。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ProjectStatus, RecentProject } from '@/lib/api'
import { ProjectPicker } from '@/components/ProjectPicker'
import { configureOnboardingPersistence, FIRST_STEP_TTL_MS, useOnboardingStore, type OnboardingStatus } from '@/store/onboardingStore'
import { useProjectStore } from '@/store/projectStore'
import { useForeignScriptStore } from '@/store/foreignScriptStore'
import { useProjectPreparationStore } from '@/store/projectPreparationStore'
import { useTutorialStore } from '@/lib/onboarding/tutorial'
import { useUiStore } from '@/store/uiStore'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { PRODUCT_NAME } from '@/lib/brand'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const desktop = vi.hoisted(() => {
  const state: { handler: ((d: unknown) => void) | null; offs: number } = { handler: null, offs: 0 }
  return {
    state,
    isDesktop: vi.fn(() => true),
    pickScriptFile: vi.fn(async (_title?: string): Promise<string | null> => '/Users/me/paper/plot.py'),
    nativeFileDropAvailable: vi.fn(async () => false),
    onNativeFileDrop: vi.fn(async (h: (d: unknown) => void) => {
      state.handler = h
      return () => {
        state.handler = null
        state.offs++
      }
    }),
  }
})
vi.mock('@/lib/desktop', async (orig) => ({ ...(await orig<Record<string, unknown>>()), ...desktop }))

const notebook = vi.hoisted(() => ({ runNotebook: vi.fn(async (..._a: unknown[]) => true) }))
vi.mock('@/lib/notebookRun', () => notebook)

const tutorial = vi.hoisted(() => ({
  runTutorialEntry: vi.fn(() => 'started'),
  openSampleProject: vi.fn(async () => ({ ok: true, kind: 'opened' })),
}))
vi.mock('@/lib/onboarding/tutorial', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  ...tutorial,
}))

/** 浏览器目录浏览器的 has_file 应答：选的文件夹里有没有被问的那个文件 */
let browseHasFile = false
const browseCalls: string[] = []
let tutorialApi: 'ok' | 'broken' | 'none' | 'pending' = 'ok'
globalThis.fetch = (async (url: unknown) => {
  const u = String(url)
  if (u.includes('/api/tutorial')) {
    if (tutorialApi === 'pending') return new Promise<Response>(() => {})
    if (tutorialApi === 'none') return new Response('{}', { status: 404 })
    return new Response(JSON.stringify({ available: tutorialApi === 'ok', problems: [] }), { status: 200 })
  }
  if (u.includes('/api/projects/browse')) {
    browseCalls.push(u)
    const asked = new URL(u, 'http://x').searchParams.has('has_file')
    return new Response(JSON.stringify({ path: '/srv', parent: '/', dirs: [], ...(asked ? { has_file: browseHasFile } : {}) }), { status: 200 })
  }
  return new Response('{}', { status: 404 })
}) as typeof fetch

const NOW = Date.now()
const recentOf = (path: string, extra: Partial<RecentProject> = {}): RecentProject => ({
  path,
  name: path.split('/').pop()!,
  last_opened: NOW - 2 * 3600_000,
  exists: true,
  current: false,
  ...extra,
})
const RECENT: RecentProject[] = [
  recentOf('/data/tutorial/Tutorial', { name: 'Tutorial', tutorial: true }),
  recentOf('/Users/me/Desktop/poster', { last_opened: NOW - 26 * 3600_000 }),
  recentOf('/Users/me/gone', { exists: false }),
  recentOf('/Users/me/Projects/kinetics'),
  recentOf('/Users/me/Research/paper_figures'),
  recentOf('/Users/me/Research/thesis'),
  recentOf('/Users/me/Research/old'),
]

let root: Root
let host: HTMLDivElement
const open = vi.fn(async (_path: string, _create?: boolean): Promise<ProjectStatus> => ({ open: true }))
const remove = vi.fn(async (_path: string) => {})
/** 「打开并运行」：脚本库 ▶ 同一个入口；这里只看主页有没有、对哪个脚本发起 */
const prepOpen = vi.fn(async (..._args: unknown[]) => {})
const ranScript = (script: string) => [{ script, reuse_last_success: true }, { run: true }]

function setOnboarding(status: OnboardingStatus) {
  useOnboardingStore.setState({ status })
}

async function mount() {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<ProjectPicker />)
  })
}

const main = () => host.querySelector<HTMLElement>('main')!
const buttonByText = (text: string) =>
  [...document.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent?.includes(text))
const click = async (el: HTMLElement) => {
  await act(async () => el.click())
}

beforeEach(() => {
  tutorialApi = 'ok'
  // 本文件看护的是「开关关着」的正式主页版式（叙事句 + 单拖放区）；1.0 起缺省为开，这里显式钉成关（开着的版式见 HomeView.taf.test.tsx）
  useTafFlagStore.setState({ enabled: false, settled: true })
  configureOnboardingPersistence(null)
  useOnboardingStore.getState().resetOnboarding()
  useTutorialStore.setState({ status: null, meta: null, busy: null, failure: null })
  useProjectStore.setState({ phase: 'none', project: null, recent: RECENT, opened: [], switching: false, open, remove })
  open.mockClear()
  remove.mockClear()
  prepOpen.mockClear()
  notebook.runNotebook.mockClear()
  useProjectPreparationStore.setState({ open: prepOpen })
  desktop.isDesktop.mockReturnValue(true)
  desktop.pickScriptFile.mockClear()
  desktop.nativeFileDropAvailable.mockResolvedValue(false)
  desktop.state.handler = null
  desktop.state.offs = 0
  useUiStore.setState({ status: null })
  useForeignScriptStore.setState({ offer: null })
  tutorial.runTutorialEntry.mockClear()
  tutorial.openSampleProject.mockClear()
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

describe('两版切换判据', () => {
  it.each([
    ['not_started', 'newcomer'],
    ['active', 'newcomer'],
    ['paused', 'newcomer'],
    ['completed', 'returning'],
    ['skipped', 'returning'],
  ] as const)('onboarding %s → %s', async (status, variant) => {
    setOnboarding(status)
    await mount()
    expect(main().dataset.homeVariant).toBe(variant)
  })

  it('状态在屏上变了，版式跟着变（同一窗口里走完教程再回来）', async () => {
    await mount()
    expect(main().dataset.homeVariant).toBe('newcomer')
    await act(async () => setOnboarding('completed'))
    expect(main().dataset.homeVariant).toBe('returning')
  })

  it('渲染主页不写 onboarding（派生状态不覆盖偏好）', async () => {
    const writes: string[] = []
    configureOnboardingPersistence({ read: () => null, write: (raw) => writes.push(raw), remove: () => {} })
    await mount()
    expect(writes).toEqual([])
  })
})

describe('新手版', () => {
  it('一句大问题 + 拖放区（即主导入入口）；没有三步说明卡与重复主按钮；示例教程是次按钮，暂停过的人看到「继续」', async () => {
    await mount()
    expect(host.querySelector('ol')).toBeNull()
    const dropzone = host.querySelector<HTMLButtonElement>('[data-home-dropzone]')!
    expect(dropzone).not.toBeNull()
    expect(host.querySelector('h1')!.textContent).toContain('把画好的图，打磨成投稿终稿')
    expect(host.querySelector('[data-home-newcomer-subtitle]')).toBeNull()
    const importBtn = host.querySelector<HTMLButtonElement>('button[data-home-import]')!
    expect(importBtn).toBe(dropzone)
    const primary = host.querySelector<HTMLButtonElement>('[data-onboarding-anchor="tutorial-entry"]')!
    expect(primary.className).not.toContain('bg-ink')
    expect(primary.textContent).toContain('用示例体验')
    await click(primary)
    expect(tutorial.runTutorialEntry).toHaveBeenCalledWith('picker')
    await act(async () => setOnboarding('paused'))
    expect(host.querySelector('[data-onboarding-anchor="tutorial-entry"]')!.textContent).toContain('继续示例教程')
  })

  it('教程入口不依赖后端的教程资源（三步教程是内置演示，ADR 0136）：资源坏了 / 没有教程 API / 探测没回来，入口都在且可点', async () => {
    for (const api of ['broken', 'none', 'pending'] as const) {
      tutorialApi = api
      useTutorialStore.setState({ status: null, failure: null })
      await mount()
      const entry = host.querySelector<HTMLButtonElement>('[data-onboarding-anchor="tutorial-entry"]')
      expect(entry, api).not.toBeNull()
      expect(entry!.disabled, api).toBe(false)
      expect(host.textContent).not.toContain('请重新安装')
      // 导入入口不受影响
      expect(host.querySelector('[data-home-import]')).not.toBeNull()
      act(() => root.unmount())
      host.remove()
    }
  })

  it('新手引导脚本路收尾交过来「导入我的脚本」（ADR 0229）：引导层收起后主页照自己的入口做一次，取走即清', async () => {
    useOnboardingStore.setState({ surface: 'story' })
    useOnboardingStore.getState().requestFirstStep('script')
    await mount()
    // 引导层还盖着：不动
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    await act(async () => useOnboardingStore.setState({ surface: 'none' }))
    await act(async () => new Promise((r) => setTimeout(r, 0)))
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
    expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'plot.py' })
    expect(useOnboardingStore.getState().firstStep).toBeNull()
  })

  it('从「全部项目」视图打开引导并走完（#2564 Codex P2）：选择器当场出现——切回主页、主页接走那一步', async () => {
    await mount()
    await click(host.querySelector<HTMLButtonElement>('[data-home-all]')!)
    expect(host.querySelector('[data-home-back]')).not.toBeNull() // 在「全部项目」视图
    await act(async () => useOnboardingStore.setState({ surface: 'story' }))
    useOnboardingStore.getState().requestFirstStep('script')
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    await act(async () => useOnboardingStore.setState({ surface: 'none' }))
    await act(async () => new Promise((r) => setTimeout(r, 0)))
    expect(host.querySelector('[data-home-back]')).toBeNull() // 回到了主页
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
    expect(useOnboardingStore.getState().firstStep).toBeNull()
  })

  it('交过来的那一步过了时效（没被当场接走）就丢掉：之后回到主页也不突然弹选择器', async () => {
    const realNow = Date.now
    useOnboardingStore.getState().requestFirstStep('script')
    // 时间往后拨过时效
    Date.now = () => realNow() + FIRST_STEP_TTL_MS + 1
    try {
      await mount()
      await act(async () => new Promise((r) => setTimeout(r, 0)))
      expect(desktop.pickScriptFile).not.toHaveBeenCalled()
      expect(useOnboardingStore.getState().firstStep).toBeNull()
    } finally {
      Date.now = realNow
    }
  })

  it('「导入我的脚本」：桌面壳原生选 .py → 打开它所在的目录', async () => {
    await mount()
    await click(host.querySelector<HTMLButtonElement>('[data-home-import]')!)
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
    expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'plot.py' })
    // 选的是哪个脚本就运行哪个：同一文件夹里换个脚本导入，不能只恢复上次的排版
    expect(prepOpen.mock.calls).toEqual([ranScript('plot.py')])
  })

  it('浏览器模式：退回服务器端目录浏览器，标题说的是「脚本所在的文件夹」', async () => {
    desktop.isDesktop.mockReturnValue(false)
    await mount()
    await click(host.querySelector<HTMLButtonElement>('[data-home-import]')!)
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(document.querySelector('[role="dialog"]')!.textContent).toContain('选择脚本所在的文件夹')
  })

  it('最近项目：最多三张卡、只摆点得开的、教程显示徽标、时间是「打开于」', async () => {
    await mount()
    const items = [...host.querySelectorAll<HTMLElement>('[data-home-recent]')]
    expect(items.map((li) => li.dataset.homeRecent)).toEqual([
      '/data/tutorial/Tutorial',
      '/Users/me/Desktop/poster',
      '/Users/me/Projects/kinetics',
    ])
    expect(items[0].textContent).toContain('教程项目')
    expect(items[1].textContent).toContain('打开于')
    expect(host.textContent).toContain('7 个')
    await click(items[1].querySelector<HTMLButtonElement>('button[aria-label="打开项目 poster"]')!)
    expect(open).toHaveBeenCalledWith('/Users/me/Desktop/poster', false)
  })
})

describe('老手版', () => {
  beforeEach(() => setOnboarding('completed'))

  it('示例按钮只打开示例项目（不重开教程）', async () => {
    await mount()
    await click(host.querySelector<HTMLButtonElement>('[data-home-sample]')!)
    expect(tutorial.openSampleProject).toHaveBeenCalledTimes(1)
    expect(tutorial.runTutorialEntry).not.toHaveBeenCalled()
  })

  it('拖放区是一颗按钮：点它 = 选择文件', async () => {
    await mount()
    const zone = host.querySelector<HTMLButtonElement>('[data-home-dropzone]')!
    expect(zone.tagName).toBe('BUTTON')
    await click(zone)
    expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'plot.py' })
  })

  const dropOn = async (el: HTMLElement, data: { uris?: string; files?: string[] }) => {
    const types = [...(data.uris ? ['text/uri-list'] : []), ...(data.files?.length ? ['Files'] : [])]
    const dt = {
      types,
      getData: (f: string) => (f === 'text/uri-list' ? (data.uris ?? '') : ''),
      files: (data.files ?? []).map((name) => ({ name })),
      dropEffect: 'none',
    }
    const ev = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', { value: dt })
    await act(async () => {
      el.dispatchEvent(ev)
    })
    return ev
  }

  it('放下带路径的 .py：直接打开它所在的目录', async () => {
    await mount()
    const ev = await dropOn(host.querySelector('[data-home-dropzone]')!, { uris: 'file:///Users/me/fig/plot.py', files: ['plot.py'] })
    expect(ev.defaultPrevented).toBe(true)
    expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: 'plot.py' })
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(prepOpen.mock.calls).toEqual([ranScript('plot.py')])
  })

  it('放下的 .py 没有路径（浏览器 / 桌面壳的常态）：说清是哪个文件，退回选择器', async () => {
    await mount()
    // 用户在选择器里取消：那句说明留着，什么都不打开
    desktop.pickScriptFile.mockResolvedValueOnce(null)
    await dropOn(main(), { files: ['figure.py'] })
    expect(host.textContent).toContain('「figure.py」')
    // 文案里的产品名是插值出来的：调用点漏传就会露出原样占位符（#688）
    expect(host.textContent).toContain('「figure.py」')
    expect(host.textContent).toContain(PRODUCT_NAME)
    expect(host.textContent).not.toContain('{{')
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
    expect(open).not.toHaveBeenCalled()
    // 选中了：打开它所在的目录，说明收起
    await dropOn(main(), { files: ['figure.py'] })
    expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'plot.py' })
    expect(host.textContent).not.toContain('「figure.py」')
  })

  it('放下的不是 .py：报错、什么都不打开', async () => {
    await mount()
    await dropOn(main(), { files: ['fig.pdf'] })
    expect(host.querySelector('[role="alert"]')!.textContent).toContain('fig.pdf')
    expect(open).not.toHaveBeenCalled()
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
  })

  describe('Jupyter 笔记本（ADR 0179）：打开所在文件夹，再抽成同名 .py 运行', () => {
    it('放下带路径的 .ipynb：打开所在目录、接着转成脚本并运行（路径是打开后的项目相对名），不走 .py 的 prepare', async () => {
      await mount()
      const ev = await dropOn(host.querySelector('[data-home-dropzone]')!, { uris: 'file:///Users/me/fig/论文 图.ipynb', files: ['论文 图.ipynb'] })
      expect(ev.defaultPrevented).toBe(true)
      expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: '论文 图.ipynb' })
      expect(notebook.runNotebook.mock.calls).toEqual([[{ path: '论文 图.ipynb' }, { skipped: 0 }]])
      expect(prepOpen).not.toHaveBeenCalled()
      expect(host.querySelector('[role="alert"]')).toBeNull()
    })

    it('目录没打开成功就不转', async () => {
      open.mockRejectedValueOnce(new Error('cannot open'))
      await mount()
      await dropOn(main(), { uris: 'file:///Users/me/fig/a.ipynb', files: ['a.ipynb'] })
      expect(notebook.runNotebook).not.toHaveBeenCalled()
    })

    it('桌面壳选择器选了 .ipynb：同一条路', async () => {
      desktop.pickScriptFile.mockResolvedValueOnce('/Users/me/paper/a.ipynb')
      await mount()
      await click(host.querySelector<HTMLButtonElement>('[data-home-dropzone]')!)
      expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'a.ipynb' })
      expect(notebook.runNotebook.mock.calls).toEqual([[{ path: 'a.ipynb' }, { skipped: 0 }]])
    })

    it('只有文件名（没有路径）：像 .py 一样说清是哪个文件、退回选择器，不是「打不开」', async () => {
      desktop.pickScriptFile.mockResolvedValueOnce(null)
      await mount()
      await dropOn(main(), { files: ['a.ipynb'] })
      expect(host.textContent).toContain('「a.ipynb」')
      expect(host.textContent).toContain(PRODUCT_NAME)
      expect(host.querySelector('[role="alert"]')).toBeNull()
      expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
      expect(open).not.toHaveBeenCalled()
    })

    describe('浏览器拖入 .ipynb（拿不到路径）→ 选文件夹', () => {
      const pickFolder = async () => {
        await act(async () => {})
        await click(document.querySelector<HTMLButtonElement>('[data-dir-browser-confirm]')!)
        await act(async () => {})
      }
      beforeEach(() => {
        desktop.isDesktop.mockReturnValue(false)
        browseHasFile = false
        browseCalls.length = 0
      })

      it('选对文件夹：打开它并转成脚本运行', async () => {
        browseHasFile = true
        await mount()
        await dropOn(host.querySelector('[data-home-dropzone]')!, { files: ['fig.ipynb'] })
        await pickFolder()
        expect(browseCalls.some((u) => u.includes('has_file=fig.ipynb'))).toBe(true)
        expect(open).toHaveBeenCalledWith('/srv', false, { entry: 'script', script: 'fig.ipynb' })
        expect(notebook.runNotebook.mock.calls).toEqual([[{ path: 'fig.ipynb' }, { skipped: 0 }]])
      })

      it('选错文件夹：一句话说没找到，不开项目不转；对话框还在', async () => {
        await mount()
        await dropOn(host.querySelector('[data-home-dropzone]')!, { files: ['fig.ipynb'] })
        await pickFolder()
        expect(document.querySelector('[role="dialog"]')!.textContent).toContain('这个文件夹里没找到「fig.ipynb」')
        expect(open).not.toHaveBeenCalled()
        expect(notebook.runNotebook).not.toHaveBeenCalled()
      })
    })
  })

  describe('R / MATLAB 脚本（ADR 0143 修订）：不再被当成“不是脚本”，走入口卡', () => {
    it.each([
      ['/Users/me/fig/fig.R', 'fig.R', 'r'],
      ['/Users/me/fig/fig.r', 'fig.r', 'r'],
      ['/Users/me/fig/fig.m', 'fig.m', 'matlab'],
    ])('放下带路径的 %s：打开所在目录、不运行、记下待提议', async (uri, name, language) => {
      await mount()
      const ev = await dropOn(host.querySelector('[data-home-dropzone]')!, { uris: `file://${uri}`, files: [name] })
      expect(ev.defaultPrevented).toBe(true)
      expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: name })
      expect(prepOpen).not.toHaveBeenCalled() // 不是可运行的 Python 脚本：不走“打开并运行”
      expect(useForeignScriptStore.getState().offer).toEqual({ script: name, language })
      expect(host.querySelector('[role="alert"]')).toBeNull()
    })

    it('桌面壳选择器选了 .R：同一条路（打开所在目录 + 待提议）', async () => {
      desktop.pickScriptFile.mockResolvedValueOnce('/Users/me/paper/fig.R')
      await mount()
      await click(host.querySelector<HTMLButtonElement>('[data-home-dropzone]')!)
      expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'fig.R' })
      expect(prepOpen).not.toHaveBeenCalled()
      expect(useForeignScriptStore.getState().offer).toEqual({ script: 'fig.R', language: 'r' })
    })

    describe('浏览器拖入 .R（拿不到路径）→ 选文件夹', () => {
      const pickFolder = async () => {
        await act(async () => {}) // 目录浏览器的首次列举落地
        await click(document.querySelector<HTMLButtonElement>('[data-dir-browser-confirm]')!)
        await act(async () => {}) // has_file 应答落地
      }
      beforeEach(() => {
        desktop.isDesktop.mockReturnValue(false)
        browseHasFile = false
        browseCalls.length = 0
      })

      it('选对文件夹：打开它并出外语脚本卡', async () => {
        browseHasFile = true
        await mount()
        await dropOn(host.querySelector('[data-home-dropzone]')!, { files: ['fig.R'] })
        expect(document.querySelector('[role="dialog"]')).not.toBeNull()
        await pickFolder()
        expect(browseCalls.some((u) => u.includes('has_file=fig.R'))).toBe(true)
        expect(open).toHaveBeenCalledWith('/srv', false, { entry: 'script', script: 'fig.R' })
        expect(useForeignScriptStore.getState().offer).toEqual({ script: 'fig.R', language: 'r' })
        expect(prepOpen).not.toHaveBeenCalled()
        expect(document.querySelector('[role="dialog"]')).toBeNull()
      })

      it('选错文件夹：一句话说没找到，不开项目不出卡，对话框还在；换对文件夹后出卡', async () => {
        await mount()
        await dropOn(host.querySelector('[data-home-dropzone]')!, { files: ['fig.R'] })
        await pickFolder()
        expect(document.querySelector('[role="dialog"]')!.textContent).toContain('这个文件夹里没找到「fig.R」，请选它所在的文件夹')
        expect(open).not.toHaveBeenCalled()
        expect(useForeignScriptStore.getState().offer).toBeNull()
        browseHasFile = true
        await pickFolder()
        expect(open).toHaveBeenCalledWith('/srv', false, { entry: 'script', script: 'fig.R' })
        expect(useForeignScriptStore.getState().offer).toEqual({ script: 'fig.R', language: 'r' })
      })

      it('取消选择：什么都不出，待定也清掉（之后普通导入选文件夹不会冒出卡）', async () => {
        await mount()
        await dropOn(host.querySelector('[data-home-dropzone]')!, { files: ['fig.m'] })
        await act(async () => {})
        const cancel = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find((b) => b.textContent === '取消')!
        await click(cancel)
        expect(document.querySelector('[role="dialog"]')).toBeNull()
        expect(open).not.toHaveBeenCalled()
        expect(useForeignScriptStore.getState().offer).toBeNull()
        browseHasFile = true
        await click(host.querySelector<HTMLButtonElement>('[data-home-dropzone]')!)
        await pickFolder()
        expect(open).toHaveBeenCalledWith('/srv', false, { entry: 'folder' })
        expect(useForeignScriptStore.getState().offer).toBeNull()
      })
    })

    it('目录没打开成功就不提议', async () => {
      open.mockRejectedValueOnce(new Error('cannot open'))
      await mount()
      await dropOn(main(), { uris: 'file:///Users/me/fig/fig.R', files: ['fig.R'] })
      expect(useForeignScriptStore.getState().offer).toBeNull()
    })

    it('只有文件名（没有路径）：像 .py 一样说清是哪个文件、退回选择器', async () => {
      desktop.pickScriptFile.mockResolvedValueOnce(null)
      await mount()
      await dropOn(main(), { files: ['fig.m'] })
      expect(host.textContent).toContain('「fig.m」')
      expect(host.textContent).toContain(PRODUCT_NAME)
      expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
      expect(open).not.toHaveBeenCalled()
    })

    it('壳的拖放事件交来外语脚本（foreign_script）：开所在文件夹并出卡；fig.pdf 仍照旧说不收', async () => {
      desktop.nativeFileDropAvailable.mockResolvedValue(true)
      await mount()
      await act(async () => desktop.state.handler?.({ kind: 'foreign_script', folder: '/Users/me/fig', script: '/Users/me/fig/fig.R', name: 'fig.R', ignored: 0 }))
      expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: 'fig.R' })
      expect(useForeignScriptStore.getState().offer).toEqual({ script: 'fig.R', language: 'r' })
      await act(async () => desktop.state.handler?.({ kind: 'unsupported', name: 'fig.pdf' }))
      expect(host.querySelector('[role="alert"]')!.textContent).toContain('fig.pdf')
    })
  })

  it('放下带 file:// 路径的 pdf：说不收，不拿它当项目去开（#688）', async () => {
    await mount()
    await dropOn(main(), { uris: 'file:///Users/me/fig/fig.pdf', files: ['fig.pdf'] })
    expect(host.querySelector('[role="alert"]')!.textContent).toContain('fig.pdf')
    expect(open).not.toHaveBeenCalled()
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
  })

  it('最近项目：最多五行、带路径与相对时间；⋯ 菜单里能移除', async () => {
    await mount()
    const rows = [...host.querySelectorAll<HTMLElement>('[data-home-recent]')]
    expect(rows).toHaveLength(5)
    expect(rows.some((r) => r.dataset.homeRecent === '/Users/me/gone')).toBe(false)
    const poster = rows[1]
    expect(poster.textContent).toContain('/Users/me/Desktop/poster')
    expect(poster.textContent).toContain('1天前')
    const more = poster.querySelector<HTMLButtonElement>('button[aria-label="poster 的更多操作"]')!
    await act(async () => {
      more.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    const items = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    expect(items.map((i) => i.textContent)).toEqual(['打开', '从列表移除'])
    await click(items[1])
    expect(remove).toHaveBeenCalledWith('/Users/me/Desktop/poster')
  })
})

describe('系统拖放（桌面壳交来真实路径，ADR 0092）', () => {
  beforeEach(() => {
    setOnboarding('completed')
    desktop.nativeFileDropAvailable.mockResolvedValue(true)
  })
  afterEach(() => vi.useRealTimers())

  const fire = async (d: unknown) => {
    await act(async () => desktop.state.handler!(d))
  }
  const status = () => useUiStore.getState().status

  it('.py：直接打开它所在的文件夹，不弹选择器；通知说出是哪个脚本', async () => {
    await mount()
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/plot.py', name: 'plot.py', ignored: 0 })
    expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: 'plot.py' })
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(JSON.stringify(status())).toContain('home.import.openedScript')
    expect(JSON.stringify(status())).toContain('plot.py')
    expect(prepOpen.mock.calls).toEqual([ranScript('plot.py')])
  })

  it('同一文件夹里先后拖入两个不同的 .py：各运行各的（2026-10-21 诊断包：画布上一直是第一张图）', async () => {
    await mount()
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/a.py', name: 'a.py', ignored: 0 })
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/b.py', name: 'b.py', ignored: 0 })
    expect(open.mock.calls).toEqual([
      ['/Users/me/fig', false, { entry: 'script', script: 'a.py' }],
      ['/Users/me/fig', false, { entry: 'script', script: 'b.py' }],
    ])
    expect(prepOpen.mock.calls).toEqual([ranScript('a.py'), ranScript('b.py')])
  })

  it('文件名以空白开头：只开项目、不运行（后端会 strip 脚本名，可能跑错同目录的另一个脚本，Codex #1267）', async () => {
    await mount()
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/ plot.py', name: ' plot.py', ignored: 0 })
    expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'folder' })
    expect(prepOpen).not.toHaveBeenCalled()
  })

  it('项目没打开成：不运行脚本', async () => {
    open.mockRejectedValueOnce(new Error('nope'))
    await mount()
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/plot.py', name: 'plot.py', ignored: 0 })
    expect(open).toHaveBeenCalledTimes(1)
    expect(prepOpen).not.toHaveBeenCalled()
  })

  it('文件夹直接当项目；多拖了几个说只用了哪个', async () => {
    await mount()
    await fire({ kind: 'folder', folder: '/Users/me/paper', name: 'paper', ignored: 0 })
    expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'folder' })
    // 拖进来的是文件夹：只开项目，不替用户挑脚本运行
    expect(prepOpen).not.toHaveBeenCalled()
    expect(JSON.stringify(status())).toContain('home.import.openedFolder')
    await fire({ kind: 'script', folder: '/a', script: '/a/b.py', name: 'b.py', ignored: 2 })
    expect(JSON.stringify(status())).toContain('home.import.droppedMany')
    expect(JSON.stringify(status())).toContain('"total":3')
  })

  it('切换项目进行中：壳交来的放下不接（它不经过页面的 onDrop 闸），切完再放照常开', async () => {
    await mount()
    act(() => useProjectStore.setState({ switching: true }))
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/plot.py', name: 'plot.py', ignored: 0 })
    await fire({ kind: 'unsupported', name: 'fig.pdf' })
    expect(open).not.toHaveBeenCalled()
    expect(host.querySelector('[role="alert"]')).toBeNull()
    act(() => useProjectStore.setState({ switching: false }))
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/plot.py', name: 'plot.py', ignored: 0 })
    expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: 'plot.py' })
  })

  it.each([
    ['fig.R', 'r'],
    ['fig.r', 'r'],
    ['calc.m', 'matlab'],
  ])('壳交来外语脚本 %s：打开所在文件夹、出外语脚本卡（与选择器同一入口），不运行、不提示“请重新选择”', async (name, language) => {
    await mount()
    await fire({ kind: 'foreign_script', folder: '/Users/me/fig', script: `/Users/me/fig/${name}`, name, ignored: 0 })
    expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: name })
    expect(useForeignScriptStore.getState().offer).toEqual({ script: name, language })
    expect(prepOpen).not.toHaveBeenCalled()
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(host.querySelector('[role="alert"]')).toBeNull()
    expect(host.textContent).not.toContain('dropForeign')
  })

  it('壳交来的外语脚本：项目没打开成就不出卡；多拖了几个说只用了哪个', async () => {
    open.mockRejectedValueOnce(new Error('nope'))
    await mount()
    await fire({ kind: 'foreign_script', folder: '/a', script: '/a/f.R', name: 'f.R', ignored: 0 })
    expect(useForeignScriptStore.getState().offer).toBeNull()
    await fire({ kind: 'foreign_script', folder: '/a', script: '/a/f.R', name: 'f.R', ignored: 2 })
    expect(useForeignScriptStore.getState().offer).toEqual({ script: 'f.R', language: 'r' })
    expect(JSON.stringify(status())).toContain('home.import.droppedMany')
  })

  it('壳交来笔记本（notebook）：开所在文件夹、转成脚本运行；多拖了几个把没处理的个数交给它说', async () => {
    await mount()
    await fire({ kind: 'notebook', folder: '/Users/me/fig', notebook: '/Users/me/fig/a.ipynb', name: 'a.ipynb', ignored: 0 })
    expect(open).toHaveBeenCalledWith('/Users/me/fig', false, { entry: 'script', script: 'a.ipynb' })
    expect(notebook.runNotebook.mock.calls).toEqual([[{ path: 'a.ipynb' }, { skipped: 0 }]])
    expect(prepOpen).not.toHaveBeenCalled()
    await fire({ kind: 'notebook', folder: '/Users/me/fig', notebook: '/Users/me/fig/b.ipynb', name: 'b.ipynb', ignored: 2 })
    expect(notebook.runNotebook.mock.calls[1]).toEqual([{ path: 'b.ipynb' }, { skipped: 2 }])
  })

  it('壳交来笔记本：项目没打开成就不转', async () => {
    open.mockRejectedValueOnce(new Error('nope'))
    await mount()
    await fire({ kind: 'notebook', folder: '/a', notebook: '/a/n.ipynb', name: 'n.ipynb', ignored: 0 })
    expect(notebook.runNotebook).not.toHaveBeenCalled()
  })

  it('不支持的类型：说不收，什么都不打开', async () => {
    await mount()
    await fire({ kind: 'unsupported', name: 'fig.pdf' })
    expect(host.querySelector('[role="alert"]')!.textContent).toContain('fig.pdf')
    expect(open).not.toHaveBeenCalled()
  })

  it('页面自己的 drop（只有文件名）不再弹选择器：等壳的事件；壳没发才降级', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    await mount()
    const dropFile = async () => {
      const ev = new Event('drop', { bubbles: true, cancelable: true })
      Object.defineProperty(ev, 'dataTransfer', {
        value: { types: ['Files'], getData: () => '', files: [{ name: 'figure.py' }], dropEffect: 'none' },
      })
      await act(async () => {
        main().dispatchEvent(ev)
      })
    }
    await dropFile()
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/figure.py', name: 'figure.py', ignored: 0 })
    await act(async () => {
      vi.advanceTimersByTime(3000)
    })
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(open).toHaveBeenCalledTimes(1)

    // 壳这次没交来路径：等满了才退回选择器
    open.mockClear()
    await act(async () => {
      vi.advanceTimersByTime(3000)
    })
    await dropFile()
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    await act(async () => {
      vi.advanceTimersByTime(1500)
    })
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
  })

  it('等壳期间开始切换项目：到点的降级不再弹选择器、不说话（放下时没在切，到点时在切）', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    await mount()
    const ev = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', {
      value: { types: ['Files'], getData: () => '', files: [{ name: 'figure.py' }], dropEffect: 'none' },
    })
    await act(async () => {
      main().dispatchEvent(ev)
    })
    act(() => useProjectStore.setState({ switching: true }))
    await act(async () => {
      vi.advanceTimersByTime(3000)
    })
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(host.textContent).not.toContain('「figure.py」')
    expect(open).not.toHaveBeenCalled()
  })

  it('能力探测与订阅先后不定：订阅先好、探测还没回，壳的事件与页面 drop 同时到也不弹选择器', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    let answer: (ok: boolean) => void = () => {}
    desktop.nativeFileDropAvailable.mockReturnValue(new Promise<boolean>((r) => (answer = r)))
    await mount()
    expect(desktop.state.handler).not.toBeNull()
    const ev = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', {
      value: { types: ['Files'], getData: () => '', files: [{ name: 'figure.py' }], dropEffect: 'none' },
    })
    await act(async () => {
      main().dispatchEvent(ev)
    })
    await fire({ kind: 'script', folder: '/Users/me/fig', script: '/Users/me/fig/figure.py', name: 'figure.py', ignored: 0 })
    await act(async () => {
      vi.advanceTimersByTime(3000)
    })
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    expect(open).toHaveBeenCalledTimes(1)
    await act(async () => answer(true))
  })

  it('探测先回 true、订阅还没装好：还不算「能」，页面 drop 等满才降级（事件丢了也有退路）', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    let listen: (off: () => void) => void = () => {}
    desktop.onNativeFileDrop.mockImplementationOnce(
      (h: (d: unknown) => void) =>
        new Promise<() => void>((r) => {
          desktop.state.handler = h
          listen = r
        }),
    )
    await mount()
    // 订阅没装好：说明仍是「选择所在文件夹」，不提前宣称拖进来就开
    expect(host.querySelector('[data-home-dropzone]')!.textContent).toContain('拖入 .py 后选择所在文件夹')
    const ev = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', {
      value: { types: ['Files'], getData: () => '', files: [{ name: 'figure.py' }], dropEffect: 'none' },
    })
    await act(async () => {
      main().dispatchEvent(ev)
    })
    expect(desktop.pickScriptFile).not.toHaveBeenCalled()
    await act(async () => {
      vi.advanceTimersByTime(1500)
    })
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
    await act(async () => listen(() => {}))
    expect(host.querySelector('[data-home-dropzone]')!.textContent).toContain('.py · .ipynb · .R · .m')
  })

  it('探测回 true 但订阅失败：算「不能」，页面 drop 立即降级、不白等', async () => {
    desktop.onNativeFileDrop.mockImplementationOnce(() => Promise.reject(new Error('event not allowed')))
    await mount()
    expect(host.querySelector('[data-home-dropzone]')!.textContent).toContain('拖入 .py 后选择所在文件夹')
    const ev = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', {
      value: { types: ['Files'], getData: () => '', files: [{ name: 'figure.py' }], dropEffect: 'none' },
    })
    await act(async () => {
      main().dispatchEvent(ev)
    })
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
  })

  it('拖放区的说明跟着能力走：拿得到路径说「拖进来」，拿不到如实说还要选一次', async () => {
    await mount()
    expect(host.querySelector('[data-home-dropzone]')!.textContent).toContain('.py · .ipynb · .R · .m')
    act(() => root.unmount())
    host.remove()
    desktop.nativeFileDropAvailable.mockResolvedValue(false)
    await mount()
    expect(host.querySelector('[data-home-dropzone]')!.textContent).toContain('拖入 .py 后选择所在文件夹')
  })

  it('只有主页订阅：离开主页（进编辑器 / 全部项目）就退订，壳的事件落空', async () => {
    await mount()
    expect(desktop.state.handler).not.toBeNull()
    await click(host.querySelector<HTMLButtonElement>('[data-home-all]')!)
    expect(desktop.state.handler).toBeNull()
    expect(desktop.state.offs).toBe(1)
  })
})

describe('「全部项目」：设计稿上没有位置的功能都在这儿', () => {
  it('浏览更多 → 新建 / 打开文件夹 / 路径框 / 失效目录 / 教程入口；返回主页回来', async () => {
    await mount()
    await click(host.querySelector<HTMLButtonElement>('[data-home-all]')!)
    expect(buttonByText('新建项目')).toBeDefined()
    expect(buttonByText('浏览…')).toBeDefined()
    expect(host.querySelector('input[aria-label="项目路径"]')).not.toBeNull()
    expect(host.querySelector('section[aria-label="已不存在的目录"]')).not.toBeNull()
    expect(host.querySelector('[data-onboarding-anchor="tutorial-entry"]')!.textContent).toContain('用示例了解')
    await click(host.querySelector<HTMLButtonElement>('[data-home-back]')!)
    expect(main().dataset.homeVariant).toBe('newcomer')
  })

  it('一条最近项目都没有：主页仍有通往「新建 / 按路径打开」的入口', async () => {
    useProjectStore.setState({ recent: [] })
    await mount()
    const link = host.querySelector<HTMLButtonElement>('[data-home-all]')!
    expect(link.textContent).toContain('新建项目或按路径打开')
    await click(link)
    expect(host.querySelector('input[aria-label="项目路径"]')).not.toBeNull()
  })

  it('返回当前项目（设置里「切换项目」进来时）在主页上也有', async () => {
    useProjectStore.setState({ project: { open: true, id: 'p', name: 'cur', figures_dir: '/cur' } })
    await mount()
    expect(buttonByText('返回当前项目')).toBeDefined()
  })
})

describe('2026-10-07 设计审计 §4.2：叙事句 / 卡片网格 / 拖放接收态', () => {
  beforeEach(() => setOnboarding('completed'))

  const chip = (kind: string) => host.querySelector<HTMLButtonElement>(`button[data-home-chip="${kind}"]`)

  it('老手版的叙事句里嵌两枚 chip：最近项目直接打开最近那一个（跳过已不存在的），脚本 chip = 导入', async () => {
    useProjectStore.setState({ recent: [recentOf('/Users/me/gone', { exists: false }), ...RECENT.slice(1)] })
    await mount()
    const narrative = host.querySelector<HTMLElement>('[data-home-narrative]')!
    expect(narrative.contains(chip('recent'))).toBe(true)
    expect(narrative.contains(chip('script'))).toBe(true)
    expect(chip('recent')!.textContent).toContain('poster')
    await click(chip('recent')!)
    expect(open).toHaveBeenCalledWith('/Users/me/Desktop/poster', false)
    open.mockClear()
    await click(chip('script')!)
    expect(desktop.pickScriptFile).toHaveBeenCalledTimes(1)
    expect(open).toHaveBeenCalledWith('/Users/me/paper', false, { entry: 'script', script: 'plot.py' })
  })

  it('没有可打开的最近项目：句子只剩脚本那一半', async () => {
    useProjectStore.setState({ recent: [] })
    await mount()
    expect(chip('recent')).toBeNull()
    expect(chip('script')).not.toBeNull()
  })

  it('最近项目是 Card interactive 网格（两版都是），不是 hover 行', async () => {
    await mount()
    const items = [...host.querySelectorAll<HTMLElement>('[data-home-recent]')]
    expect(items.length).toBeGreaterThan(0)
    for (const li of items) {
      const card = li.querySelector<HTMLElement>('[data-card]')!
      expect(card.dataset.interactive).toBe('true')
    }
  })

  it('切换项目期间最近项目卡置灰：data-disabled 在、不带 hover 描边 / 按压类；结束后恢复', async () => {
    await mount()
    const cards = () =>
      [...host.querySelectorAll<HTMLElement>('[data-home-recent] [data-card]')]
    expect(cards().length).toBeGreaterThan(0)
    for (const c of cards()) {
      expect(c.dataset.disabled).toBeUndefined()
      expect(c.className).toContain('hover:outline-border')
    }
    await act(async () => useProjectStore.setState({ switching: true }))
    for (const c of cards()) {
      expect(c.dataset.disabled).toBe('true')
      expect(c.className).not.toContain('hover:outline-border')
      expect(c.className).not.toContain('bg-surface-active')
    }
    await act(async () => useProjectStore.setState({ switching: false }))
    for (const c of cards()) expect(c.dataset.disabled).toBeUndefined()
  })

  it('⋯ 常显（不靠悬停揭出）；置灰的卡里 ⋯ 跟着淡下去', async () => {
    await mount()
    const trigger = () => host.querySelector<HTMLElement>('[data-home-recent] [data-row-menu-trigger]')!
    expect(trigger().className).not.toMatch(/(^|\s)opacity-0(\s|$)/)
    expect(trigger().className).not.toMatch(/(^|\s)opacity-40(\s|$)/)
    await act(async () => useProjectStore.setState({ switching: true }))
    expect(trigger().className).toMatch(/(^|\s)opacity-40(\s|$)/)
    await act(async () => useProjectStore.setState({ switching: false }))
  })

  it('右键最近项目卡开出同一份菜单，「从列表移除」移的是这一条', async () => {
    const remove = vi.fn(async () => {})
    useProjectStore.setState({ remove })
    await mount()
    const li = host.querySelector<HTMLElement>('[data-home-recent]')!
    await act(async () => {
      li.querySelector('button')!.dispatchEvent(
        new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 10, clientY: 10 }),
      )
    })
    const menu = document.querySelector<HTMLElement>('[data-row-point-menu]')
    expect(menu).not.toBeNull()
    const item = [...menu!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(
      (el) => el.textContent === '从列表移除',
    )!
    expect(item.getAttribute('title')).toBe('从列表移除，不删文件')
    await act(async () => {
      item.click()
    })
    expect(remove).toHaveBeenCalledWith(li.dataset.homeRecent)
  })

  it('拖放区静态时没有虚线；带文件拖进页面才是接收态（accent 虚线 + 浅底）', async () => {
    await mount()
    const zone = host.querySelector<HTMLElement>('[data-home-dropzone]')!
    expect(zone.className).not.toMatch(/dashed/)
    const ev = new Event('dragenter', { bubbles: true, cancelable: true })
    Object.defineProperty(ev, 'dataTransfer', { value: { types: ['Files'] } })
    await act(async () => {
      main().dispatchEvent(ev)
    })
    expect(zone.dataset.dragging).toBe('true')
    expect(zone.className).toContain('outline-dashed')
    expect(zone.className).toContain('bg-accent-subtle')
  })
})

describe('导入中：发起的那个入口说「打开中」', () => {
  it('拖放区换标题、不变淡；最近项目卡发起的打开不借用它', async () => {
    let done!: (s: ProjectStatus) => void
    const pending = vi.fn(() => new Promise<ProjectStatus>((r) => (done = r)))
    useProjectStore.setState({
      open: (async (..._a: unknown[]) => {
        useProjectStore.setState({ switching: true })
        const r = await pending()
        useProjectStore.setState({ switching: false })
        return r
      }) as never,
    })
    await mount()
    const dz = () => host.querySelector<HTMLButtonElement>('[data-home-dropzone]')!
    const idle = dz().textContent!
    expect(idle).not.toContain('打开中')

    await click(dz())
    expect(dz().textContent).toContain('打开中')
    expect(dz().getAttribute('aria-busy')).toBe('true')
    expect(dz().className).not.toContain('disabled:opacity-40')
    await act(async () => done({ open: false }))
    expect(dz().textContent).toBe(idle)

    // 点的是最近项目卡：拖放区只是暂时点不动，不改标题
    await click(host.querySelector<HTMLButtonElement>('[data-recent-path="/Users/me/Projects/kinetics"] button, button[data-recent-path="/Users/me/Projects/kinetics"]') ?? buttonByText('kinetics')!)
    expect(dz().textContent).toBe(idle)
    expect(dz().className).toContain('disabled:opacity-40')
    await act(async () => done({ open: false }))
  })
})
