/**
 * AI 修复卡片（ADR 0149「问与报」）。判据的主语：**渲染出来的 DOM**——「卡片一句话读懂」那把尺子（默认可见区至多一句话、
 * 至多一个主按钮）、点击发出的回答、详情默认折叠；中英文各跑一遍。后端 / store 的网络面用假的。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/desktop', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/desktop')>()),
  isDesktop: vi.fn(() => false),
  pickAnyFile: vi.fn(),
  pickDirectory: vi.fn(),
}))

import { setLocale } from '@/i18n'
import { isDesktop, pickAnyFile, pickDirectory } from '@/lib/desktop'
import { aiFixFlow } from '@/components/AiFixFlow'
import { useAiFixStore, type AiFixEntry } from '@/store/aiFixStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { visibleBlocks, visiblePrimaryButtons, visibleSentenceCount } from '@/test/visibleBlocks'

let host: HTMLDivElement
// 有些用例把 store 的 answer 换成桩；要走真实实现的用例用这一份
const realAnswer = useAiFixStore.getState().answer
let root: Root

const REF = { session_id: 's', script: 'plot.py', attemptId: null }
const entry = (patch: Partial<AiFixEntry>): AiFixEntry => ({ phase: 'waiting', ref: REF, fixId: 'fx_1', ...patch })

let onRepair: ((token: string) => Promise<string | null>) | undefined

function Harness({ e }: { e: AiFixEntry }) {
  const ui = aiFixFlow('script:plot.py', e, onRepair)
  return (
    <section data-card>
      <p data-title>{ui?.title}</p>
      {ui?.slot}
      {ui?.details ? <details data-details>{ui.details}</details> : null}
      {ui?.primary}
      {ui?.ghost}
      {ui?.note}
    </section>
  )
}

const render = async (e: AiFixEntry) => {
  await act(async () => root.render(<Harness e={e} />))
  return host.querySelector('[data-card]')!
}
const click = async (sel: string) => {
  await act(async () => (host.querySelector(sel) as HTMLElement).click())
}

beforeEach(() => {
  onRepair = undefined
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  useAiFixStore.setState({ entries: { 'script:plot.py': entry({}) } })
  vi.mocked(isDesktop).mockReturnValue(false)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useAiFixStore.getState().reset()
  useDiagSendStore.setState({ open: false, presetNote: '', sentCount: 0 })
  await setLocale('zh-CN')
})

const CARDS: Record<string, Partial<AiFixEntry>> = {
  running: { phase: 'running' },
  activity: { phase: 'running', activity: { tool: 'install_packages', phase: 'start', detail: 'colorcet', at_ms: 1 } },
  stalledApproval: { phase: 'running', stalled: { reason: 'cli_waiting_approval', detail: 'change_python' } },
  stalledDelivery: { phase: 'running', stalled: { reason: 'cli_tool_not_delivered', detail: 'install_packages' } },
  stalledIdle: { phase: 'running', stalled: { reason: 'stalled', detail: '' } },
  autoStopped: { phase: 'done', outcome: 'failed', reason: 'cli_waiting_approval' },
  approve: { card: { id: 'c1', kind: 'approve', summary: '把 numpy 降到 1.26。', details: '因为 ABI', reads: ['~/Desktop/data.csv'], not_read: 'x' } },
  approvePkgs: { card: { id: 'c1', kind: 'approve', summary: '建一个环境并装上 colorcet。', packages: ['colorcet'] } },
  sourceBuild: { card: { id: 'c1', kind: 'approve', tool: 'install_packages', summary: 'built on your computer', packages: ['foo==1.0'], source_build: true } },
  command: { card: { id: 'c1', kind: 'approve', tool: 'run_command', summary: 'Run this command', command: 'python -m pip install colorcet', cwd: 'scratch' } },
  commandOutside: {
    card: { id: 'c1', kind: 'approve', tool: 'run_command', summary: 'x', command: 'make install', danger: true, reason: 'It writes to /opt/tools.', cwd: 'project', scripts: 3 },
  },
  commandNoSandbox: {
    card: { id: 'c1', kind: 'approve', tool: 'run_command', summary: 'x', command: 'conda install poppler', danger: true, cwd: 'scratch', scripts: 3 },
  },
  sysInstall: {
    card: { id: 'c1', kind: 'approve', tool: 'install_system_component', summary: 'x', component: 'vcredist_x64', title: 'Microsoft Visual C++ 运行库（x64）', why: '有些 Python 包需要它才能加载。', source: 'https://aka.ms/vs/17/release/vc_redist.x64.exe', danger: true },
  },
  sysManualLink: {
    card: { id: 'c1', kind: 'approve', tool: 'ask_user_to_install', summary: 'x', component: 'msvc_build_tools', title: 'Microsoft C++ 生成工具', why: '缺 C/C++ 编译器，从源码编译 Python 包需要它。', link: 'https://visualstudio.microsoft.com/visual-cpp-build-tools/', how: '', manual: true },
  },
  sysManualCommand: {
    card: { id: 'c1', kind: 'approve', tool: 'ask_user_to_install', summary: 'x', component: 'c_compiler', title: 'C 编译器', why: '缺 C 编译器，从源码编译 Python 包需要它。', link: '', how: 'sudo apt install build-essential python3-dev', manual: true },
  },
  serverSearch: { card: { id: 'c1', kind: 'approve', tool: 'server_web_search', summary: 'Allow the AI to send details of the error to a web search?' } },
  rInstall: {
    card: { id: 'c1', kind: 'approve', tool: 'install_r_packages', summary: 'x', template: 'r_install', packages: ['ggplot2', 'svglite'], library: '~/Library/R/arm64/4.6/library', mirror: 'cn' },
  },
  rRuntime: {
    card: { id: 'c1', kind: 'approve', tool: 'set_r_runtime', summary: 'x', template: 'r_runtime', rscript: '/opt/homebrew/bin/Rscript', library: '~/Library/R/arm64/4.6/library' },
  },
  rLock: {
    card: { id: 'c1', kind: 'approve', tool: 'clear_r_install_lock', summary: 'x', template: 'r_lock', library: '~/Library/R/arm64/4.6/library', locks: ['00LOCK-ggplot2', '00LOCK-svglite'] },
  },
  rPlan: {
    card: {
      id: 'c1',
      kind: 'approve',
      tool: 'propose_fix',
      summary: 'x',
      template: 'r_plan',
      plan: {
        install: { packages: ['ggplot2', 'svglite'], library: '~/Library/R/arm64/4.6/library', mirror: 'cn' },
        runtime: { rscript: '/opt/homebrew/bin/Rscript', library: '~/Library/R/arm64/4.6/library' },
        lock: { library: '~/Library/R/arm64/4.6/library', locks: ['00LOCK-ggplot2'] },
      },
    },
  },
  rManual: {
    card: { id: 'c1', kind: 'approve', tool: 'ask_user_to_install', summary: 'x', component: 'r_runtime', title: 'R', why: '这台电脑上没有找到 R，请从 CRAN 官方网站下载并安装。', link: 'https://cran.r-project.org/', how: '', manual: true },
  },
  choice: { card: { id: 'c1', kind: 'choice', summary: 'data.csv 在哪个文件夹？', options: [{ id: 'a', label: '桌面' }, { id: 'b', label: '文档' }], allow_other: true } },
  pick: { card: { id: 'c1', kind: 'pick', summary: '请选一下数据文件。', pick: 'file' } },
  send: { card: { id: 'c1', kind: 'send', summary: 'AI 写的说明', wants_source: true } },
  done: { phase: 'done', outcome: 'not_fixed', summary: '装不上这个包。' },
  failed: { phase: 'done', outcome: 'failed', reason: 'quota' },
}

const RUN_ENV_CARD: Parameters<typeof entry>[0] = { card: { id: 'c1', kind: 'approve', tool: 'set_run_environment', summary: "Set environment variables for this project's scripts?", details: 'Project: /p\n  A=1' } }

describe.each(['zh-CN', 'en-US'] as const)('一句话读懂（%s）', (lang) => {
  it.each(Object.keys(CARDS))('%s：可见区至多一句话、至多一个主按钮，详情默认折叠', async (name) => {
    await setLocale(lang)
    const e = entry(CARDS[name])
    useAiFixStore.setState({ entries: { 'script:plot.py': e } })
    const card = await render(e)
    expect(visibleSentenceCount(card, lang), name).toBeLessThanOrEqual(1)
    expect(visiblePrimaryButtons(card), name).toBeLessThanOrEqual(1)
    const details = card.querySelector('details')
    if (details) expect(details.open).toBe(false)
  })
})

describe('内置 AI 额度用完、这次用的是自己的 Key', () => {
  it('卡片里一行灰字；没有胶囊、没有「改用我自己的 Key」按钮', async () => {
    const card = await render(entry({ phase: 'running', hostedFallback: { reason: 'daily_limit', retry_at: null, label: 'DeepSeek', kind: 'key' } }))
    expect(card.querySelector('[data-ai-fix-hosted-fallback]')?.textContent).toBe('今日额度已用尽，已切换为你的 DeepSeek Key')
    expect(card.textContent).not.toContain('改用我自己的')
    expect(visiblePrimaryButtons(card)).toBeLessThanOrEqual(1)
  })

  it('没有退路时不出现这一行', async () => {
    const card = await render(entry({ phase: 'running' }))
    expect(card.querySelector('[data-ai-fix-hosted-fallback]')).toBeNull()
  })
})

describe('R 修复计划卡（ADR 0239 D4-2）：三项合成一次确认', () => {
  it('三项分行列在可见区；镜像与删锁不可撤销的原文照旧在详情里；一个确认按钮', async () => {
    await setLocale('zh-CN')
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.rPlan))
    expect(card.querySelector('[data-title]')?.textContent).toBe('AI 将按以下步骤修复 R 环境，是否允许？')
    const rows = Array.from(card.querySelectorAll('[data-ai-fix-plan-row]')).map((n) => [n.getAttribute('data-ai-fix-plan-row'), n.textContent])
    expect(rows).toEqual([
      ['install', '将要安装：ggplot2、svglite'],
      ['runtime', '改用 Rscript：/opt/homebrew/bin/Rscript'],
      ['lock', '将要删除：00LOCK-ggplot2删除后不能撤销'],
    ])
    const lines = Array.from(card.querySelectorAll('[data-ai-fix-r-line]')).map((n) => n.textContent)
    expect(lines).toContain('只会把包名发送给 CRAN 镜像（中国大陆使用清华大学镜像，其他地区使用 cloud.r-project.org），不发送其他内容。')
    expect(lines).toContain('这些锁由 Tavotto 此前中断的安装留下，已超过 10 分钟没有变化；删除后不能撤销。')
    expect(card.querySelectorAll('[data-ai-fix-confirm]')).toHaveLength(1)
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'yes')
  })

  it('只列计划里有的项：没有删锁就没有删锁一行，也没有「不能撤销」那句', async () => {
    await setLocale('zh-CN')
    const { lock: _lock, ...rest } = CARDS.rPlan.card!.plan!
    const card = await render(entry({ card: { ...CARDS.rPlan.card!, plan: rest } }))
    expect(card.querySelector('[data-ai-fix-plan-row="lock"]')).toBeNull()
    expect(card.querySelector('[data-ai-fix-r-line="lock-note"]')).toBeNull()
    expect(card.querySelector('[data-ai-fix-plan-row="install"]')).not.toBeNull()
  })

  it('English', async () => {
    await setLocale('en-US')
    const card = await render(entry(CARDS.rPlan))
    expect(card.querySelector('[data-title]')?.textContent).toBe('Allow the AI to repair the R environment with these steps?')
    expect(card.querySelector('[data-ai-fix-plan-row="runtime"]')?.textContent).toBe('Switch to Rscript: /opt/homebrew/bin/Rscript')
  })
})

describe('R 修复会话的两张卡（ADR 0221 修订 §十二-2，原文经维护者确认）', () => {
  it('装 R 包：一句问话 + 「允许安装」；详情里列包（顿号）、位置、镜像、撤销与只问一次', async () => {
    await setLocale('zh-CN')
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.rInstall))
    expect(card.querySelector('[data-title]')?.textContent).toBe('AI 需要向你的 R 包库安装以下 R 包，是否允许？')
    expect(card.querySelector('[data-ai-fix-packages]')?.textContent).toBe('将要安装：ggplot2、svglite')
    const lines = Array.from(card.querySelectorAll('[data-ai-fix-r-line]')).map((n) => n.textContent)
    expect(lines).toEqual([
      '安装位置：~/Library/R/arm64/4.6/library',
      '只会把包名发送给 CRAN 镜像（中国大陆使用清华大学镜像，其他地区使用 cloud.r-project.org），不发送其他内容。',
      '新安装的包可以撤销；已有的包如果被升级，无法恢复到原来的版本。',
      '本次修复中再安装其他包时不再询问。',
    ])
    expect(card.querySelector('[data-ai-fix-confirm]')?.textContent).toBe('允许安装')
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'yes')
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it('记住 Rscript 与包库：一句问话 + 「确认」；没有包库时不出那一行', async () => {
    await setLocale('zh-CN')
    let card = await render(entry(CARDS.rRuntime))
    expect(card.querySelector('[data-title]')?.textContent).toBe('以后运行这个脚本时，改用下面的 Rscript 和 R 包库，是否允许？')
    expect(Array.from(card.querySelectorAll('[data-ai-fix-r-line]')).map((n) => n.textContent)).toEqual([
      'Rscript：/opt/homebrew/bin/Rscript',
      'R 包库：~/Library/R/arm64/4.6/library',
      '只修改 Tavotto 的设置，不改动你的 R，可以撤销。',
    ])
    expect(card.querySelector('[data-ai-fix-confirm]')?.textContent).toBe('确认')
    card = await render(entry({ card: { ...CARDS.rRuntime.card!, library: undefined } }))
    expect(card.querySelector('[data-ai-fix-r-line="library"]')).toBeNull()
  })
})

describe('R 修复会话第 15 期的两张卡', () => {
  it('清除安装锁：一句问话 + 「允许删除」；详情里列包库、锁名（顿号）与不能撤销', async () => {
    await setLocale('zh-CN')
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.rLock))
    expect(card.querySelector('[data-title]')?.textContent).toBe('AI 需要删除上次中断的安装在 R 包库中留下的锁，是否允许？')
    expect(Array.from(card.querySelectorAll('[data-ai-fix-r-line]')).map((n) => n.textContent)).toEqual([
      '包库：~/Library/R/arm64/4.6/library',
      '将要删除：00LOCK-ggplot2、00LOCK-svglite',
      '这些锁由 Tavotto 此前中断的安装留下，已超过 10 分钟没有变化；删除后不能撤销。',
    ])
    expect(card.querySelector('[data-ai-fix-confirm]')?.textContent).toBe('允许删除')
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'yes')
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it('请你来装 R：可见区是清单里那句话，下面是 CRAN 官方链接，按钮「装好了」「先不装」', async () => {
    await setLocale('zh-CN')
    const card = await render(entry(CARDS.rManual))
    expect(card.querySelector('[data-title]')?.textContent).toBe('这台电脑上没有找到 R，请从 CRAN 官方网站下载并安装。')
    expect(card.querySelector('[data-ai-fix-link]')?.getAttribute('href')).toBe('https://cran.r-project.org/')
    expect(card.querySelector('[data-ai-fix-installed]')?.textContent).toBe('已安装')
  })
})

describe('回答', () => {
  it.each([
    ['zh-CN', 'AI 可能会把报错内容发去联网搜索，要允许吗？', '允许', '取消'],
    ['en-US', 'Allow the AI to send details of the error to a web search?', 'Allow', 'Cancel'],
  ] as const)('联网搜索卡（%s）：文案走 i18n 不用后端兜底句；允许 / 不允许回 yes / no', async (lang, title, allow, decline) => {
    await setLocale(lang)
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.serverSearch))
    expect(card.querySelector('[data-title]')?.textContent).toBe(title)
    const confirm = card.querySelector('[data-ai-fix-confirm]') as HTMLElement
    expect(confirm.textContent).toBe(allow)
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'yes')
    const ghost = Array.from(card.querySelectorAll('button')).find((b) => b.textContent === decline) as HTMLElement
    await act(async () => ghost.click())
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it('设置环境变量卡：标题走 i18n（定稿中文），不用后端的英文句子', async () => {
    await setLocale('zh-CN')
    // 不进上面「一句话读懂」的清单：定稿标题是两句（问句 + 「可以撤销」），照维护者批的原文（Desk c-f5026eb4fa）
    const card = await render(entry(RUN_ENV_CARD))
    expect(card.querySelector('[data-title]')?.textContent).toBe('为这个项目的脚本设置环境变量？之后每次运行都会带上，可以撤销。')
  })

  it('清除环境变量的卡：标题说清除，不说设置', async () => {
    await setLocale('zh-CN')
    const card = await render(entry({ card: { ...RUN_ENV_CARD.card!, template: 'env_clear' } }))
    expect(card.querySelector('[data-title]')?.textContent).toBe('要清除这个项目脚本的环境变量吗？之后每次运行都会生效，可以撤销。')
  })

  it('别的浏览器里发起的卡：被拒后按钮下方出一句灰字；换了卡就没了', async () => {
    await setLocale('zh-CN')
    const realFetch = globalThis.fetch
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ code: 'fix_confirm_other_page' }), { status: 403, headers: { 'Content-Type': 'application/json' } })) as typeof fetch
    try {
      const e = { ...entry(CARDS.approve), fixId: 'fx_1' }
      useAiFixStore.setState({ answer: realAnswer, entries: { 'script:plot.py': e } })
      await act(async () => useAiFixStore.getState().answer('script:plot.py', 'yes'))
      const after = useAiFixStore.getState().entries['script:plot.py']
      const card = await render(after)
      expect(card.querySelector('[data-ai-fix-other-page]')?.textContent).toBe('这次修复是在别的浏览器里发起的。请回到那里确认，或取消后重新发起。')
      const next = await render({ ...after, card: { ...after.card!, id: 'c2' } })
      expect(next.querySelector('[data-ai-fix-other-page]')).toBeNull()
    } finally {
      globalThis.fetch = realFetch
    }
  })

  it('修复 / 取消：回 yes / no；详情里有查看过哪些文件，没有「没读」固定行', async () => {
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.approve))
    expect(card.querySelector('[data-ai-fix-confirm]')?.textContent).toBe('修复')
    expect(card.querySelector('[data-ai-fix-reads]')?.textContent).toContain('~/Desktop/data.csv')
    expect(card.querySelector('[data-ai-fix-reads]')?.textContent).not.toContain('没读')
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', 'yes')
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it('选择题：点选项就答；「我自己填」带文字；没有主按钮', async () => {
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.choice))
    expect(visiblePrimaryButtons(card)).toBe(0)
    await click('[data-ai-fix-option="b"]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', 'b')
    const input = card.querySelector('input') as HTMLInputElement
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '~/lab')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await click('[data-ai-fix-other]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'other', '~/lab')
  })

  it('选文件：桌面走原生选择器，选了才回答（取消不回答）；浏览器粘贴路径', async () => {
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    vi.mocked(isDesktop).mockReturnValue(true)
    vi.mocked(pickAnyFile).mockResolvedValueOnce(null).mockResolvedValueOnce('/Users/x/lab/d.csv')
    await render(entry(CARDS.pick))
    await click('[data-ai-fix-pick]')
    expect(answer).not.toHaveBeenCalled()
    await click('[data-ai-fix-pick]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', '/Users/x/lab/d.csv')
    expect(pickDirectory).not.toHaveBeenCalled()
    vi.mocked(isDesktop).mockReturnValue(false)
    const card = await render(entry(CARDS.pick))
    expect(card.querySelector('[data-ai-fix-path]')).not.toBeNull()
  })

  it('发送卡：主按钮只打开发送对话框（预填说明），不自己发送；「不发送」回 no', async () => {
    const answer = vi.fn(async () => {})
    const openSend = vi.fn()
    useAiFixStore.setState({ answer, openSend } as never)
    const card = await render(entry(CARDS.send))
    expect(card.querySelector('[data-ai-fix-send]')?.textContent).toBe('查看并发送')
    await click('[data-ai-fix-send]')
    expect(openSend).toHaveBeenCalledWith('script:plot.py')
    expect(answer).not.toHaveBeenCalled()
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', 'no')
  })

  it('运行中可取消；done 的主按钮「知道了」清掉条目', async () => {
    const cancel = vi.fn(async () => {})
    useAiFixStore.setState({ cancel } as never)
    await render(entry(CARDS.running))
    await click('[data-ai-fix-cancel]')
    expect(cancel).toHaveBeenCalledWith('script:plot.py')
    const card = await render(entry(CARDS.done))
    expect(visibleBlocks(card).map((b) => b.text)).toContain('装不上这个包。')
    await click('[data-ai-fix-dismiss]')
    expect(useAiFixStore.getState().entries['script:plot.py']).toBeUndefined()
  })
})

describe('不出现「执行器」概念', () => {
  it.each(['zh-CN', 'en-US'] as const)('%s：所有卡的文字里没有「执行器」/ executor', async (lang) => {
    await setLocale(lang)
    for (const name of Object.keys(CARDS)) {
      const card = await render(entry(CARDS[name]))
      expect(card.textContent ?? '', name).not.toMatch(/执行器|executor/i)
    }
  })
})


describe('进度与卡住（D3）', () => {
  it('运行中：显示后端给的那一句活动，包名带进去；没有活动时回到通用一句', async () => {
    const card = await render(entry(CARDS.activity))
    expect(card.querySelector('[data-title]')?.textContent).toBe('正在安装 colorcet')
    expect((await render(entry({ phase: 'running' }))).querySelector('[data-title]')?.textContent).toBe('AI 正在查找原因…')
    await setLocale('en-US')
    expect((await render(entry(CARDS.activity))).querySelector('[data-title]')?.textContent).toBe('Installing colorcet')
  })

  it('另一处正在装同一个环境：排队等与等满时限各有一句（中英都有），不显示成通用一句', async () => {
    const wait = (phase: 'waiting' | 'wait_timeout') =>
      entry({ phase: 'running', activity: { tool: 'install_packages', phase, detail: '', at_ms: 1 } })
    const title = async (phase: 'waiting' | 'wait_timeout') =>
      (await render(wait(phase))).querySelector('[data-title]')?.textContent
    expect(await title('waiting')).toBe('正在等待另一处安装完成…')
    expect(await title('wait_timeout')).toBe('另一处的安装仍未完成，可以稍后重试，或取消本次操作。')
    await setLocale('en-US')
    expect(await title('waiting')).toBe('Waiting for another installation to finish…')
    expect(await title('wait_timeout')).toBe("The other installation hasn't finished. Try again later, or cancel this operation.")
  })

  it('运行中是一块任务清单：固定四步、走到哪听后端的 stage；第 2 轮写在进行中那步的胶囊里；没有进度条', async () => {
    const steps = (card: Element) =>
      [...card.querySelectorAll('[data-ai-fix-steps] [data-task-step]')].map(
        (li) => `${li.getAttribute('data-task-step')}:${li.getAttribute('data-step-state')}`,
      )
    // 还没有 stage（刚起 / 老后端）：正在找原因
    let card = await render(entry({ phase: 'running' }))
    expect(steps(card)).toEqual(['diagnose:active', 'fix:pending', 'verify:pending', 'finish:pending'])
    expect(card.querySelector('[data-ai-fix-steps] [data-task-title]')?.textContent).toBe('AI 修复')
    expect(card.querySelector('[role="progressbar"]')).toBeNull()
    card = await render(entry({ ...CARDS.activity, stage: { step: 'fix', round: 1 } }))
    expect(steps(card)).toEqual(['diagnose:done', 'fix:active', 'verify:pending', 'finish:pending'])
    expect(card.querySelector('[data-task-meta]')).toBeNull()
    // 验证没过又回去修：第 2 轮，已打的勾不收回
    card = await render(entry({ ...CARDS.activity, stage: { step: 'fix', round: 2 } }))
    expect(steps(card)).toEqual(['diagnose:done', 'fix:active', 'verify:pending', 'finish:pending'])
    expect(card.querySelector('[data-task-step="fix"] [data-task-meta]')?.textContent).toBe('第 2 轮')
    card = await render(entry({ phase: 'running', stage: { step: 'finish', round: 2 } }))
    expect(steps(card)).toEqual(['diagnose:done', 'fix:done', 'verify:done', 'finish:active'])
    await setLocale('en-US')
    card = await render(entry({ phase: 'running', stage: { step: 'verify', round: 2 } }))
    expect(card.querySelector('[data-task-step="verify"]')?.textContent).toContain('Test run')
    expect(card.querySelector('[data-task-meta]')?.textContent).toBe('Round 2')
  })

  it('卡住：一句话原因 + 一个「停止」主按钮；点它取消，详情默认折叠', async () => {
    const cancel = vi.fn(async () => {})
    useAiFixStore.setState({ cancel } as never)
    const card = await render(entry(CARDS.stalledApproval))
    expect(card.querySelector('[data-title]')?.textContent).toBe('AI 在等待批准')
    expect(card.querySelector('[data-ai-fix-stop]')?.textContent).toBe('停止')
    expect(card.querySelector('details')?.open).toBe(false)
    await click('[data-ai-fix-stop]')
    expect(cancel).toHaveBeenCalledWith('script:plot.py')
  })

  it('三种卡住原因各有一句话；自动停止后落成失败的一句话', async () => {
    for (const k of ['stalledApproval', 'stalledDelivery', 'stalledIdle'] as const) {
      const t = (await render(entry(CARDS[k]))).querySelector('[data-title]')?.textContent
      expect(t, k).toBeTruthy()
      expect(t).not.toContain('prep.aiFix')
    }
    expect((await render(entry(CARDS.autoStopped))).querySelector('[data-title]')?.textContent).toBe('AI 卡在它自己的审批上，已自动停止')
  })

  it('修复工具没接上 AI（CLI 一步没走就退出）单说一句，不落成笼统的「没能修好」', async () => {
    const t = (await render(entry({ phase: 'done', outcome: 'failed', reason: 'cli_no_tools' }))).querySelector('[data-title]')?.textContent
    expect(t).toBe('修复工具没能连上 AI，这次什么也没改')
  })
})

it('确认卡的详情里列出将要安装的包（默认折叠）', async () => {
  const card = await render(entry(CARDS.approvePkgs))
  expect(card.querySelector('[data-ai-fix-packages]')?.textContent).toBe('将要安装：colorcet')
  expect(card.querySelector('details')?.open).toBe(false)
})

describe.each(['zh-CN', 'en-US'] as const)('系统组件的卡（%s）', (lang) => {
  it('提权安装：danger 主按钮「允许安装」、来源在可见区、理由折叠；点了才回 yes / no', async () => {
    await setLocale(lang)
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.sysInstall))
    expect(card.querySelector('[data-title]')?.textContent).toContain('Microsoft Visual C++')
    expect(card.querySelector('[data-title]')?.textContent).toContain(lang === 'zh-CN' ? '授权框' : 'authorization dialog')
    expect(card.querySelector('[data-ai-fix-source]')?.textContent).toBe('https://aka.ms/vs/17/release/vc_redist.x64.exe')
    const confirm = card.querySelector('[data-ai-fix-confirm]')!
    expect(confirm.getAttribute('data-variant')).toBe('danger-tinted')
    expect(confirm.getAttribute('data-ai-fix-danger')).toBe('true')
    expect(confirm.textContent).toBe(lang === 'zh-CN' ? '允许安装' : 'Allow install')
    expect(card.querySelector('details')?.open).toBe(false)
    expect(card.querySelector('[data-ai-fix-why]')).not.toBeNull()
    expect(answer).not.toHaveBeenCalled()
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', 'yes')
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it.each(['sysManualLink', 'sysManualCommand'])('请你来装（%s）：一句理由 + 链接或命令 +「装好了」/「先不装」', async (name) => {
    await setLocale(lang)
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS[name]))
    expect(card.querySelector('[data-title]')?.textContent).toContain(lang === 'zh-CN' ? '缺' : '')
    if (name === 'sysManualLink') {
      const a = card.querySelector('[data-ai-fix-link]') as HTMLAnchorElement
      expect(a.getAttribute('href')).toBe('https://visualstudio.microsoft.com/visual-cpp-build-tools/')
      expect(a.getAttribute('rel')).toContain('noreferrer')
      expect(card.querySelector('[data-ai-fix-how]')).toBeNull()
    } else {
      expect(card.querySelector('[data-ai-fix-how]')?.textContent).toBe('sudo apt install build-essential python3-dev')
      expect(card.querySelector('[data-ai-fix-link]')).toBeNull()
    }
    expect(card.querySelector('[data-ai-fix-installed]')?.textContent).toBe(lang === 'zh-CN' ? '已安装' : 'I’ve installed it')
    expect(card.querySelector('[data-ai-fix-skip]')?.textContent).toBe(lang === 'zh-CN' ? '先不装' : 'Not now')
    expect(visibleSentenceCount(card, lang)).toBeLessThanOrEqual(1)
    await click('[data-ai-fix-installed]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', 'yes')
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it('两个工具各有「正在…」一句话', async () => {
    await setLocale(lang)
    for (const tool of ['install_system_component', 'ask_user_to_install']) {
      const card = await render(entry({ phase: 'running', activity: { tool, phase: 'start', detail: '', at_ms: 1 } }))
      const title = card.querySelector('[data-title]')?.textContent ?? ''
      expect(title).not.toBe('')
      expect(title).not.toContain('activity.')
      expect(title).not.toBe(lang === 'zh-CN' ? 'AI 正在处理…' : 'AI is working…')
    }
  })
})

describe.each(['zh-CN', 'en-US'] as const)('run_command 的卡（%s）', (lang) => {
  it('第①档：完整命令在可见区（等宽块），主按钮是普通的确认', async () => {
    await setLocale(lang)
    const card = await render(entry(CARDS.command))
    const block = card.querySelector('[data-ai-fix-command]')
    expect(block?.textContent).toBe('python -m pip install colorcet')
    expect(block?.getAttribute('data-danger')).toBeNull()
    expect(card.querySelector('[data-ai-fix-confirm]')?.getAttribute('data-variant')).toBe('primary')
    expect(card.querySelector('[data-title]')?.textContent).not.toContain('prep.aiFix')
  })

  it('没沙盒且 AI 没给理由：折叠详情里换成兜底句，有理由时不出现', async () => {
    await setLocale(lang)
    const card = await render(entry(CARDS.commandNoSandbox))
    expect(card.querySelector('[data-ai-fix-reason]')).toBeNull()
    expect(card.querySelector('[data-ai-fix-no-sandbox]')?.textContent).toContain(lang === 'zh-CN' ? '沙盒' : 'sandbox')
    expect(card.querySelector('[data-ai-fix-confirm]')?.getAttribute('data-ai-fix-danger')).toBe('true')
    expect(visibleSentenceCount(card, lang)).toBeLessThanOrEqual(1)
    const withReason = await render(entry(CARDS.commandOutside))
    expect(withReason.querySelector('[data-ai-fix-no-sandbox]')).toBeNull()
  })

  it('第②档：完整命令、「允许运行」/「取消」；理由与备份说明在折叠详情里；点了才回 yes / no', async () => {
    await setLocale(lang)
    const answer = vi.fn(async () => {})
    useAiFixStore.setState({ answer } as never)
    const card = await render(entry(CARDS.commandOutside))
    expect(card.querySelector('[data-ai-fix-command]')?.getAttribute('data-danger')).toBe('true')
    expect(card.querySelector('[data-ai-fix-command]')?.textContent).toBe('make install')
    const confirm = card.querySelector('[data-ai-fix-confirm]')!
    expect(confirm.getAttribute('data-ai-fix-danger')).toBe('true')
    expect(confirm.getAttribute('data-variant')).toBe('danger-tinted')
    expect(confirm.textContent).toBe(lang === 'zh-CN' ? '允许运行' : 'Allow')
    expect(card.querySelector('[data-ai-fix-skip]')?.textContent).toBe(lang === 'zh-CN' ? '取消' : 'Cancel')
    expect(card.querySelector('[data-title]')?.textContent).toContain(lang === 'zh-CN' ? '项目以外' : 'outside your project')
    // 理由、备份说明默认折叠：不在可见文字块里
    const visible = visibleBlocks(card).map((b) => b.text).join('\n')
    expect(visible).not.toContain('/opt/tools')
    expect(card.querySelector('details')?.open).toBe(false)
    expect(card.querySelector('[data-ai-fix-reason]')?.textContent).toContain('/opt/tools')
    expect(card.querySelector('[data-ai-fix-outside-note]')?.textContent).toContain(lang === 'zh-CN' ? '备份' : 'backed up')
    expect(visibleSentenceCount(card, lang)).toBeLessThanOrEqual(1)
    expect(answer).not.toHaveBeenCalled() // 渲染本身不答
    await click('[data-ai-fix-confirm]')
    expect(answer).toHaveBeenCalledWith('script:plot.py', 'yes')
    await click('[data-ai-fix-skip]')
    expect(answer).toHaveBeenLastCalledWith('script:plot.py', 'no')
  })

  it('进行中显示「正在运行命令…」', async () => {
    await setLocale(lang)
    const card = await render(entry({ phase: 'running', activity: { tool: 'run_command', phase: 'start', detail: '', at_ms: 1 } }))
    expect(card.querySelector('[data-title]')?.textContent).toBe(lang === 'zh-CN' ? '正在运行命令…' : 'Running a command…')
  })
})

describe('没修好、原因是项目外文件夹读不了：结果卡给「修复权限」（ADR 0153 修订）', () => {
  const unreadable = () => entry({ phase: 'done', outcome: 'not_fixed', summary: '请为当前账户授予读取权限', repairToken: 'rt-9' })

  it('有令牌：一句话 + 一个主按钮「修复权限」，不再是只有「知道了」，也不再转述让用户自己动手的话', async () => {
    onRepair = vi.fn().mockResolvedValue(null)
    const card = await render(unreadable())
    expect(card.querySelector('[data-title]')?.textContent).toBe('脚本用到的项目外文件夹无法读取，需要修复它的权限')
    expect(card.textContent).not.toContain('授予')
    expect(card.querySelector('[data-ai-fix-dismiss]')).toBeNull()
    const btn = card.querySelector('[data-ai-fix-repair-folder]') as HTMLButtonElement
    expect(btn.textContent).toBe('修复权限')
    expect(visiblePrimaryButtons(card as HTMLElement)).toBe(1)
  })

  it('点一次：只交令牌；成功后收起结果卡', async () => {
    onRepair = vi.fn().mockResolvedValue(null)
    useAiFixStore.setState({ entries: { 'script:plot.py': unreadable() } })
    await render(unreadable())
    await click('[data-ai-fix-repair-folder]')
    expect(onRepair).toHaveBeenCalledWith('rt-9')
    expect(useAiFixStore.getState().entries['script:plot.py']).toBeUndefined()
  })

  it('取消 / 没修成：后端那一句话放在按钮下面，结果卡留着，不自动重试', async () => {
    onRepair = vi.fn().mockResolvedValue('你取消了管理员确认，权限没有改动。')
    useAiFixStore.setState({ entries: { 'script:plot.py': unreadable() } })
    const card = await render(unreadable())
    await click('[data-ai-fix-repair-folder]')
    expect(card.querySelector('[data-ai-fix-repair-error]')?.textContent).toBe('你取消了管理员确认，权限没有改动。')
    expect(onRepair).toHaveBeenCalledTimes(1)
    expect(useAiFixStore.getState().entries['script:plot.py']).toBeDefined()
  })

  it('没有令牌（非 Windows / 其它失败）：保持原来的「知道了」', async () => {
    onRepair = vi.fn()
    const card = await render(entry({ phase: 'done', outcome: 'not_fixed', summary: '装不上这个包。' }))
    expect(card.querySelector('[data-ai-fix-repair-folder]')).toBeNull()
    expect(card.querySelector('[data-ai-fix-dismiss]')).not.toBeNull()
    expect(card.querySelector('[data-title]')?.textContent).toBe('装不上这个包。')
  })
})

