import { test as base, expect, type Locator, type Page } from '@playwright/test'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { copyFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, realpathSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import net from 'node:net'
import os from 'node:os'
import path from 'node:path'

const REPO = path.resolve(import.meta.dirname, '..', '..')

/**
 * 启动被测应用。
 *
 * 默认打的是**打包产物**（`TAVOTTO_EXE`），CI 上就是 PyInstaller 出来的
 * .exe——「本地能跑、装完就崩」的问题只有这样才拦得住。本地没有产物时
 * 退回 `python -m tavotto`，方便边写边跑。
 *
 * 本地跑之前记得 `python scripts/build_frontend.py`：包内 `src/tavotto/web/`
 * 优先于 `web/dist`，只跑 `pnpm build` 的话测的还是上一次的界面。
 */
function launchCommand(offline = false, planModel?: string, dataChatModel = false): { cmd: string; args: string[] } {
  const exe = process.env.TAVOTTO_EXE
  // 离线入口是 Python 脚本：打包产物（.exe）没有它，调用方必须自己 skip（见 import-origin.spec.ts）
  // 假模型入口是 Python 脚本：打包产物（.exe）没有它，用到的用例只在源码形态下跑
  if (exe && !offline && !planModel && !dataChatModel) return { cmd: exe, args: [] }
  const py = process.env.TAVOTTO_PYTHON ?? path.join(REPO, '.venv', 'bin', 'python')
  return {
    cmd: py,
    args: offline
      ? [path.join(REPO, 'tests', 'support', 'e2e_offline_app.py')]
      : planModel
        ? [path.join(REPO, 'tests', 'support', 'e2e_change_plan_app.py')]
        : dataChatModel
          ? [path.join(REPO, 'tests', 'support', 'e2e_data_chat_app.py')]
          : ['-m', 'tavotto'],
  }
}

/** 像素对照要和实际重画共用解释器。源码启动时 PATH 上的 python3 可能是另一版 Matplotlib。
 * 测打包产物时保留外部夹具的解释器选择，绝不把应用可执行文件当成 Python。 */
export function figurePython(): string {
  return process.env.TAVOTTO_WORKER_PYTHON || process.env.TAVOTTO_PYTHON ||
    (process.env.TAVOTTO_EXE ? (process.platform === 'win32' ? 'python' : 'python3') : launchCommand().cmd)
}

export async function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = net.createServer()
    srv.once('error', reject)
    srv.listen(0, '127.0.0.1', () => {
      const port = (srv.address() as net.AddressInfo).port
      srv.close(() => resolve(port))
    })
  })
}

export interface AppOptions {
  /** 图库目录；不给就用 examples/figures 的一份拷贝 */
  figures?: string
  /** 不带 --figures 启动：模拟「首次启动，用户目录为空」 */
  noProject?: boolean
  /** 额外环境变量（用来伪造「没装 Python」「只有 .cmd 的 CLI」等场景） */
  env?: Record<string, string>
  /** 指定端口（测端口冲突时用） */
  port?: number
  /**
   * 改图助手「先出修改方案卡」（ADR 0206，`ai.change_plan.enabled`，产品默认开）。**e2e 默认关**：既有的助手用例（草稿 / 账本 / 会话错误卡 /
   * 重启恢复 / 执行追踪 / CLI 更新）验的是「发送 → 改脚本的会话」这条路，假 CLI 对结构化调用的答复也不是一份方案，开着它那些用例走的是另一条路。
   * 要测方案路径的用例显式传 `changePlan: true`。
   */
  changePlan?: boolean
  /**
   * 用 `tests/support/e2e_change_plan_app.py` 起：把修改方案的模型缝换成假件（e2e 绝不真调模型），模式见该文件。
   * 隐含 `changePlan: true`。只在源码形态（`python`）下可用，不能与 `TAVOTTO_EXE` 的打包产物一起用。
   */
  planModel?: 'ok' | 'answer' | 'arrange' | 'log' | 'unsupported_sync' | 'unsupported_thread' | 'review' | 'draw'
  /**
   * 用 `tests/support/e2e_offline_app.py` 起（`python -m tavotto` 的同一个入口，只多套了「受管环境能在离线机器上建出来」
   * 的补丁，见该文件）。只在源码形态（`python`）下可用，不能与 `TAVOTTO_EXE` 的打包产物一起用。
   */
  offline?: boolean
  /**
   * 用 `tests/support/e2e_data_chat_app.py` 起：助手「从数据出图」的会话换成按规则回话的假模型（e2e 绝不真调模型），规则见该文件。
   * 只在源码形态（`python`）下可用，不能与 `TAVOTTO_EXE` 的打包产物一起用。
   */
  dataChatModel?: boolean
  /**
   * 开着会话认证起（默认关，见下面 `TAVOTTO_INSECURE_NO_AUTH`）：用例用 `RunningApp.loginURL`（带 `#dnonce=`）进页面换 cookie。
   * 只有「要页面 cookie 才给」的能力需要它（浏览器模式下的「允许并运行」= 用户点一次才换 native，ADR 0127 修订 2026-10-30）。
   */
  auth?: boolean
  /**
   * 「从数据到图」（`ai.data_figure.enabled`，1.0 起产品缺省为开）。不给 = 不写这个键，跟随产品缺省（开）：首页画的是带「只有数据，还没有图」的入口卡版；
   * `false` = 显式写关，首页是改版前的叙事句 / 单拖放区版。要看护两种首页的用例各传一次。
   */
  dataFigure?: boolean
}

export interface RunningApp {
  baseURL: string
  /** `auth: true` 时启动日志里的登录地址（带 `#dnonce=`）；否则 null */
  loginURL: string | null
  port: number
  home: string
  figures: string
  dataDir: string
  proc: ChildProcess
  /** 应用进程的 stdout/stderr（含 app.log 同款启动日志），失败诊断用 */
  logs: string[]
  stop(): Promise<void>
}

/** 起一个**全新用户目录**的实例：每个场景都真的从零开始。 */
export async function startApp(opts: AppOptions = {}): Promise<RunningApp> {
  const workdir = mkdtempSync(path.join(os.tmpdir(), 'tavotto-e2e-'))
  const home = path.join(workdir, 'home')
  const dataDir = path.join(workdir, 'data')
  for (const d of [home, dataDir, path.join(workdir, 'AppData', 'Roaming'),
                   path.join(workdir, 'AppData', 'Local')]) {
    mkdirSync(d, { recursive: true })
  }

  let figures = opts.figures
  if (!figures && !opts.noProject) {
    figures = path.join(workdir, 'figures')
    cpSync(path.join(REPO, 'examples', 'figures'), figures, { recursive: true })
    // 改图方案 / 审阅会先核「图文件 = 脚本此刻的输出」（engine/planbaseline.py，对不上就停下出选择卡）。仓库里提交的示例 PDF 是在有 Times
    // 的机器上出的，Linux CI 上脚本回落到别的字体，比对占比 11%–14%（阈值 2%）；用假模型的用例要走方案流程，所以在这台机器上用同一套脚本重出一遍
    if (opts.planModel) {
      // 跑脚本的解释器要有 matplotlib + numpy：依次试 TAVOTTO_PYTHON、python3、python；都不行就保留提交的 PDF（比对在有 Times 的机器上本来就一致）
      const candidates = [process.env.TAVOTTO_PYTHON, 'python3', 'python', path.join(REPO, '.venv', 'bin', 'python')].filter((c): c is string => !!c)
      const py = candidates.find((c) => spawnSync(c, ['-c', 'import numpy, matplotlib'], { timeout: 60_000 }).status === 0)
      if (py) {
        for (const script of ['fig1_kinetics.py', 'fig2_comparison.py']) {
          const r = spawnSync(py, [script], { cwd: figures, env: { ...process.env, MPLBACKEND: 'Agg' }, timeout: 120_000 })
          if (r.status !== 0) throw new Error(`重出示例图失败 ${script}: ${r.stderr?.toString().slice(-500)}`)
        }
      }
    }
  }

  // A fresh test user must not fetch a newer release and cover unrelated controls.
  // Preserve supplied/shared settings; explicit "Check now" still uses force=1.
  const configDir = opts.env?.TAVOTTO_CONFIG_DIR ?? path.join(workdir, 'config')
  if (configDir) {
    mkdirSync(configDir, { recursive: true })
    const configFile = path.join(configDir, 'config.json')
    if (!existsSync(configFile)) {
      writeFileSync(
        configFile,
        JSON.stringify({
          updates: { auto_check: false },
          ai: {
            change_plan: { enabled: opts.changePlan === true || !!opts.planModel },
            ...(opts.dataFigure === undefined ? {} : { data_figure: { enabled: opts.dataFigure } }),
          },
        }),
        'utf8',
      )
    }
  }

  const port = opts.port ?? (await freePort())
  const { cmd, args } = launchCommand(opts.offline, opts.planModel, opts.dataChatModel)
  const proc = spawn(
    cmd,
    [...args, '--port', String(port), '--no-browser',
     ...(figures ? ['--figures', figures] : [])],
    {
      env: {
        ...process.env,
        TAVOTTO_DATA_DIR: dataDir,
        TAVOTTO_CONFIG_DIR: path.join(workdir, 'config'),
        TAVOTTO_ALLOW_SHUTDOWN: '1',
        // e2e 测的是界面行为，不是会话认证；认证有自己的真 HTTP 套件
        // （tests/test_browser_auth.py）与 smoke_app 的强制断言。开着的话
        // 每个 page.goto 都得先带 fragment 换 cookie，与多标签页用例互相绞。
        TAVOTTO_INSECURE_NO_AUTH: opts.auth ? '0' : '1',
        // 匿名用量统计硬关。两件事：① e2e 每次都是全新的配置目录，
        // 同意态是 unset，首启询问框会盖在画布上，之后每一次点击都点在
        // 遮罩上；② 就算它不挡路，CI 也绝不该产生真实的产品事件。
        TAVOTTO_NO_TELEMETRY: '1',
        // 远程期刊目录（ADR 0155 §10）：e2e 不连生产；要测它的用例用 page.route 假后端，不走真实远端
        TAVOTTO_NO_JOURNAL_SYNC: '1',
        // 「发送问题反馈」发行版默认开启、内置端点是生产（ADR 0118）。e2e 绝不连生产：默认硬关；
        // 要测它的用例（diagnostics-send.spec.ts）显式传 '0' + 回环端点。
        TAVOTTO_NO_DIAG_UPLOAD: '1',
        // 「联系作者」（ADR 0145）同理：线路是内置的两个生产主机，e2e 默认硬关；要测它的用例（contact.spec.ts）显式传 '0' + 回环端点。
        TAVOTTO_NO_CONTACT: '1',
        // 打开 Origin 工程默认关（1.1.0）；它的 e2e 照跑
        TAVOTTO_ORIGIN_PROJECTS: '1',
        // 「外部审阅」（ADR 0187 / 0233）：两条线路内置的也是生产主机，打开 Pro 页 / 分享审阅就会去查额度，每次都叫醒线上数据库、按格计费
        // （2026-12-17 一天 596 次来自 CI）。不硬关（那样「分享审阅」入口会从所有用例里消失），改指到没人监听的回环端口：界面照常、请求出不了本机。
        TAVOTTO_DIAG_DEV_LOOPBACK: '1',
        TAVOTTO_REVIEW_ENDPOINT: 'http://127.0.0.1:9',
        TAVOTTO_REVIEW_ENDPOINT_GLOBAL: 'http://127.0.0.1:9',
        HOME: home,
        USERPROFILE: home,
        APPDATA: path.join(workdir, 'AppData', 'Roaming'),
        LOCALAPPDATA: path.join(workdir, 'AppData', 'Local'),
        ...(opts.planModel ? { TAVOTTO_E2E_PLAN_MODE: opts.planModel } : {}),
        ...opts.env,
      },
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  )
  const logs: string[] = []
  proc.stdout?.on('data', (b) => logs.push(String(b)))
  proc.stderr?.on('data', (b) => logs.push(String(b)))

  const baseURL = `http://127.0.0.1:${port}`
  const deadline = Date.now() + 120_000
  for (;;) {
    if (proc.exitCode !== null) {
      throw new Error(`应用在就绪前退出（code=${proc.exitCode}）\n${logs.join('')}`)
    }
    try {
      const r = await fetch(`${baseURL}/api/version`)
      if (r.ok) break
    } catch {
      /* 还没起来 */
    }
    if (Date.now() > deadline) {
      throw new Error(`120s 内没起来\n${logs.join('')}`)
    }
    await new Promise((r) => setTimeout(r, 500))
  }

  let loginURL: string | null = null
  if (opts.auth) {
    const until = Date.now() + 30_000
    while (!loginURL && Date.now() < until) {
      loginURL = logs.join('').match(/http:\/\/127\.0\.0\.1:\d+\/?#dnonce=[\w-]+/)?.[0] ?? null
      if (!loginURL) await new Promise((r) => setTimeout(r, 200))
    }
    if (!loginURL) throw new Error(`启动日志里没有登录地址\n${logs.join('')}`)
  }

  return {
    baseURL,
    loginURL,
    port,
    home,
    figures: figures ?? '',
    dataDir,
    proc,
    logs,
    async stop() {
      try {
        await fetch(`${baseURL}/api/shutdown`, { method: 'POST' })
      } catch {
        proc.kill()
      }
      await new Promise((r) => setTimeout(r, 800))
      if (proc.exitCode === null) proc.kill('SIGKILL')
      // 等进程真的退出再删目录（Windows 上子进程握着 sandbox 目录会 EBUSY）；删不掉只重试，不抛出去盖住主失败
      for (let i = 0; i < 60 && proc.exitCode === null && proc.signalCode === null; i++) {
        await new Promise((r) => setTimeout(r, 250))
      }
      try {
        rmSync(workdir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
      } catch (e) {
        console.warn(`清理 ${workdir} 失败（已忽略，避免盖住主失败）：${String(e)}`)
      }
    },
  }
}

/**
 * 造一个「文件名只有运行时才知道」的图库，用来测**接入状态**那条路径。
 *
 * 里面必须**有一张真图**：Prompt 08 起「试运行并连接」挂在**那张图那一行**上，
 * 不再挂在一份脚本清单上。只放脚本不放图的话，接入状态是一句诚实的「这个项目
 * 里还没有图」——界面没错，是这份夹具跟不上被测的那个契约了。
 * （实测：这条用例在合并队列的 windows-exe-smoke 上第一次真跑起来就红在这里。）
 *
 * 图的 stem 静态解不出来（脚本里的文件名来自运行期变量），项目里又确实有一个
 * 产图脚本，所以它的状态是 `needs_probe`——正是这条用例要的那一行。
 */
export function writeRuntimeNamedProject(dir: string): void {
  mkdirSync(dir, { recursive: true })
  // 真图一张：拿现成的样例 PDF 改个名，省得在 TS 里手搓 PDF
  copyFileSync(
    path.join(REPO, 'examples', 'figures', 'Fig1_kinetics.pdf'),
    path.join(dir, 'Runtime_map.pdf'),
  )
  writeFileSync(
    path.join(dir, 'render_map.py'),
    [
      'import matplotlib',
      'matplotlib.use("Agg")',
      'import matplotlib.pyplot as plt',
      'from pathlib import Path',
      '',
      'NAMES = None  # 运行期才决定，静态扫描解不出',
      '',
      'def main():',
      '    for name in (NAMES or ["Runtime_map"]):',
      '        fig, ax = plt.subplots(figsize=(2, 2))',
      '        ax.plot([0, 1], [1, 0])',
      '        fig.savefig(Path(f"{name}.pdf"))',
      '        plt.close(fig)',
      '',
    ].join('\n'),
    'utf-8',
  )
  writeFileSync(path.join(dir, 'tavotto_registry.json'),
                JSON.stringify({ version: 1, scripts: {} }), 'utf-8')
}

/**
 * 新手引导（ADR 0229；之前是三步教程的欢迎页，ADR 0136）在「新手态、还没做过选择、停在主页」时会自己整屏盖上来——
 * `noProject` 启动的用例每一条都是这个形状。默认替它们记成「做过选择了」（只在
 * `tavotto.onboarding` 那一格还不存在时写，用例自己摆的、应用后来写的都不覆盖），
 * 测引导本身的用例 `test.use({ firstRunWelcome: true })` 要回真实的首次启动。自己摆一格的用例用下面的常量，别手写。
 */
/**
 * 当前教程纪元，必须等于 `web/src/store/onboardingStore.ts` 的 `ONBOARDING_FLOW_VERSION`
 * （e2e 的 Node 侧不引应用源码；`src/lib/onboarding/e2eFlowVersion.test.ts` 看护两者相等）。
 * 低于它的预置状态会被迁回新手态——要测旧版迁移的用例才写旧值。
 */
export const ONBOARDING_FLOW_VERSION = 5

/**
 * 动画卡提示（ADR 0177）的种类，必须等于 `web/src/lib/onboarding/hints.ts` 的 `CARD_HINTS`
 * （`src/lib/onboarding/e2eFlowVersion.test.ts` 看护两者相等）。默认状态把它们都记成「学会了」：
 * 卡片是窗口右下角的一张浮卡，拖边 / 平移 / 挪对象的用例会把它招出来、盖住右下角的东西。
 * 要测卡片的用例自己摆状态（`hint-cards.spec.ts`）。
 */
export const CARD_HINTS = ['fit_canvas', 'edge_crop', 'ruler_guides', 'shift_axis', 'no_snap', 'arrow_nudge', 'shift_rotate', 'dblclick_text', 'shift_draw', 'space_pan', 'shift_multi', 'shortcut_help', 'quick_layout'] as const
const CARDS_LEARNED = Object.fromEntries(CARD_HINTS.map((k) => [k, { shows: 0, lastAt: 0, done: true }]))

/**
 * 「新功能」卡（ADR 0254）这一版介绍的那几项，必须等于 `web/src/lib/featureAnnouncement.ts` 的 `CURRENT` 各项 id
 * （`src/lib/onboarding/e2eFlowVersion.test.ts` 看护）。它是一张居中的模态卡，用过两天以上的老用户一进工作台就会出、挡住画布，
 * 所以夹具替每个用例记成看过；要测它的用例自己清掉那一格。没有要介绍的写空数组。
 */
export const CURRENT_ANNOUNCEMENTS = ['preview', 'gallery', 'origin', 'styleBrush', 'diagram'] as const

/**
 * 老手的一格：新手引导走完过（`completed`），主页是老手版、不会自动出现引导。要「老手版主页」的用例直接用它，
 * 不要自己手写一格（缺 `schemaVersion` / 旧 `flowVersion` 的一格会被读成新手态，引导盖住页面）
 */
export const COMPLETED_ONBOARDING = JSON.stringify({
  schemaVersion: 1,
  flowVersion: ONBOARDING_FLOW_VERSION,
  status: 'completed',
  currentStep: null,
  completedSteps: [],
  skippedSteps: [],
  hintSeen: {},
  hintStats: CARDS_LEARNED,
  startedAt: 1,
  completedAt: 2,
  tutorialProjectId: null,
  tutorialDocumentId: null,
  pausedBy: null,
  welcomeSeenAt: 1,
})

const WELCOME_SEEN = JSON.stringify({
  schemaVersion: 1,
  flowVersion: ONBOARDING_FLOW_VERSION,
  status: 'not_started',
  welcomeSeenAt: 1,
  hintStats: CARDS_LEARNED,
})

/** 每个用例自带一个干净实例；用例里按需 `await app()` 拿到它。 */
export const test = base.extend<{ app: (o?: AppOptions) => Promise<RunningApp>; firstRunWelcome: boolean }>({
  firstRunWelcome: [false, { option: true }],
  page: async ({ page, firstRunWelcome }, provide) => {
    await page.addInitScript((ids) => {
      try {
        if (window.localStorage.getItem('tavotto.announcement.seen') === null) {
          window.localStorage.setItem('tavotto.announcement.seen', JSON.stringify(ids))
        }
      } catch {
        /* about:blank 之类没有 localStorage 的页面 */
      }
    }, [...CURRENT_ANNOUNCEMENTS])
    if (!firstRunWelcome) {
      await page.addInitScript((blob) => {
        try {
          if (window.localStorage.getItem('tavotto.onboarding') === null) {
            window.localStorage.setItem('tavotto.onboarding', blob)
          }
        } catch {
          /* about:blank 之类没有 localStorage 的页面 */
        }
      }, WELCOME_SEEN)
    }
    await provide(page)
  },
  // 第二个参数是 Playwright 的「交出去再收回来」回调。名字不叫 use 是因为
  // lint 会把 `use(...)` 当成 React Hook 调用（它是位置参数，随便起名）。
  // 第一参必须写成对象解构（哪怕不取任何内置 fixture）——Playwright 靠这个
  // 语法形态解析依赖，写普通标识符它在加载期直接拒收。
  // oxlint-disable-next-line no-empty-pattern
  app: async ({}, provide, testInfo) => {
    const started: RunningApp[] = []
    await provide(async (o?: AppOptions) => {
      const a = await startApp(o)
      started.push(a)
      return a
    })
    // 失败时先把后端现场保下来再清理：app.log 在 dataDir 里，rmSync 之后
    // 就什么都不剩了——CI 只收集 test-results/**，拷进去才带得走。
    const failed = testInfo.status !== testInfo.expectedStatus
    for (const [i, a] of started.entries()) {
      if (failed) {
        try {
          cpSync(a.dataDir, testInfo.outputPath(`app-${i}-data`), { recursive: true })
        } catch { /* 数据目录可能没建出来 */ }
        console.log(`[e2e] app-${i} 进程输出（尾部）:\n${a.logs.slice(-40).join('')}`)
      }
      await a.stop()
    }
  },
})

export { expect }

/** 舞台先挂载占位文档；只有恢复门 ready 才能开始编辑（ADR 0120）。 */
export async function waitForDocumentReady(page: Page): Promise<void> {
  const stage = page.locator('[data-canvas-stage]')
  await expect(stage).toHaveCount(1, { timeout: 60_000 })
  await expect(stage).toHaveAttribute('data-document-state', 'ready', { timeout: 60_000 })
}

/** 同一浏览器任务中选取并测量屏幕上唯一的当前节点。两步之间若恰好重挂 SVG，
 * 先拿到的旧句柄会脱离文档，返回全零矩形，伪装成整幅图移动了一次。 */
export function liveElementBox(page: Page, target: string | { selector: string }) {
  return page.evaluate((current) => {
    const selector = typeof current === 'string'
      ? `[data-element-svg] [id="${CSS.escape(current)}"]`
      : current.selector
    const nodes = document.querySelectorAll(selector)
    if (nodes.length !== 1) throw new Error(`${selector} 应只有一个挂载节点，实际 ${nodes.length}`)
    const { x, y, width, height } = nodes[0].getBoundingClientRect()
    if (!(width > 0 && height > 0)) throw new Error(`${selector} 的屏幕矩形为空`)
    return { x, y, width, height }
  }, target)
}

/** 素材预览 PNG 可早于快速编辑与引擎正文到达，不能拿它当图内编辑已就绪。 */
export async function waitForFigureEdit(page: Page): Promise<void> {
  await waitForDocumentReady(page)
  await expect(page.locator('[data-workspace-context-bar]'))
    .toHaveAttribute('data-workspace-mode', 'fast_edit', { timeout: 60_000 })
  await expect(page.locator('[data-canvas-stage] [data-display="exact"]'))
    .toHaveCount(1, { timeout: 60_000 })
}

/**
 * 挪目录，带有界重试。Windows 上目录里任何一个文件正被打开（渲染进程、自动保存、杀毒扫描），改名都会被拒：
 * 资源管理器里用户看到「文件夹正在使用」再点重试，这里照做。只重试 EBUSY / EPERM；一直占着不放照样红。
 */
export async function moveDir(from: string, to: string, timeoutMs = 5_000): Promise<void> {
  const deadline = Date.now() + timeoutMs
  for (;;) {
    try {
      renameSync(from, to)
      return
    } catch (e) {
      const code = (e as NodeJS.ErrnoException).code
      if (Date.now() >= deadline || (code !== 'EBUSY' && code !== 'EPERM')) throw e
      await new Promise((r) => setTimeout(r, 250))
    }
  }
}

/**
 * 单图编辑 → 多图排版：把素材库里另一张图加到画布（画布上有两张图才是排版，没有「回排版」按钮）。
 *
 * 模式由激活画布上的图数推出（`workflows-and-original-spec.md`）：只有一张图是单图编辑，第二张进来切成多图排版。
 * 聚焦素材卡按 Shift+Enter（「添加到画布」），等页面纸（`[data-page-sheet]`，单图编辑里不画页面）出现。
 * 调用前画布上已有一张图（刚 `dblclick` 打开过另一张）；`cardId` 默认 `Fig2_correlation.pdf`。
 */
export async function addSecondFigure(page: Page, cardId = 'Fig2_correlation.pdf'): Promise<void> {
  const card = page.locator(`[data-card="${cardId}"]`)
  // 整段放进重试：每一轮都按当时的样子重新对一遍侧栏（窄屏抽屉的遮罩与收起动画、进图内编辑后左栏换成元素树、
  // 列表反复重挂卡片，都会让某一步落空；Windows 上两条 flaky 就是这样——遮罩正在收起时被摘掉、抽屉被我们点关后卡片不在）。
  // 已在画布上的图再按 Shift+Enter 只是聚焦它，所以重试安全
  await expect(async () => {
    // 窄屏下侧栏是盖在画布上的抽屉，开着时有一层遮罩盖住左轨：只认还开着的遮罩，点遮罩左上角（右侧抽屉盖不到）
    const scrim = page.locator('[data-scrim="true"][data-state="open"]')
    if (await scrim.count()) await scrim.first().click({ position: { x: 4, y: 4 }, timeout: 3_000 })
    // 素材库要先开（rail 是 toggle，已开着再点是收起，按 aria-expanded 判）
    const rail = page.locator('[data-rail="assets"]')
    if ((await rail.getAttribute('aria-expanded', { timeout: 3_000 })) !== 'true') await rail.click({ timeout: 3_000 })
    // 素材卡聚焦后 Shift+Enter = 「添加到画布」（与卡上悬停出现的 `[data-card-add]` 同一个动作）。不用悬停点那颗钮：
    // 渲染刚回来时素材列表会反复重挂卡片（元素一直「不稳定 / 被摘掉」），悬停要等稳定会一直等；聚焦不需要稳定
    await card.focus({ timeout: 3_000 })
    await page.keyboard.press('Shift+Enter')
    await expect(page.locator('[data-page-sheet]')).toHaveCount(1, { timeout: 4_000 })
  }).toPass({ timeout: 90_000 })
  await expect(page.locator('[data-view-tweening]')).toHaveCount(0, { timeout: 30_000 })
}

/**
 * 排版里拖图的边之前等「按下去会改图幅」。引擎位图挂上到 `onLoad` 之间拖边也按改大小处理（#3337），这里仍先等位图
 * 不再待换（`data-engine-bitmap="pending"`），让用例从落定的画面起手，再等手柄上的 `data-edge-action`（与手势同一个判据）。
 * 先点选了图再调。
 */
export async function waitForEdgeResize(page: Page): Promise<void> {
  await expect(page.locator('[data-engine-bitmap="pending"]')).toHaveCount(0)
  await expect(page.locator('[data-handle="e"]')).toHaveAttribute('data-edge-action', 'size')
}

/**
 * 刷新后（工作区把图恢复在画布上、没选中）点一下画布上唯一的图选中它。
 *
 * 点**画布对象容器** `[data-object-id]`，不要点里面的 `<img>`：预览刷新时同一个容器里新旧两张 `<img>` 会短暂叠放，
 * 叠放顺序（z 序）与 DOM 顺序不一致——`getByRole('img').first()` / `.last()` 都可能选中被盖住的那张，点击一直卡在
 * 「<img> intercepts pointer events」（负载高时 30 s 超时，ai-draft / ai-restore 反复出现）。容器的中心点由命中测试落到
 * 最上面那张图上，那张图是它的后代，Playwright 认作命中自己。取景补间（`data-view-tweening`）期间图在动，先等它落定。
 */
export async function selectCanvasFigure(page: Page): Promise<void> {
  await expect(page.locator('[data-view-tweening]')).toHaveCount(0, { timeout: 30_000 })
  const figure = page.locator('[data-canvas-stage] [data-object-id]')
  await expect(figure).toHaveCount(1, { timeout: 30_000 })
  await figure.click({ timeout: 30_000 })
}

/**
 * 幂等地打开左栏「图内元素」。rail 按钮是 **toggle**（对已激活 tab 再点
 * 一次 = 收起），而 `enterElementEdit` 在 wide 布局下会自动把左栏切到
 * 元素树——盲点击会在时序上把刚自动打开的面板关掉：树在收起动画
 * （~150ms）里仍可被 resolve，click 一开始元素就 detach，随后面板永久
 * 关闭（CI #453 的 900s 挂死，两轮同形状）。按 `aria-expanded` 判态，
 * 不在才点，点完等状态坐实。按稳定钩子 `data-rail` 找按钮（无障碍名是本地化文案，
 * en-US 腿里对不上），并断言恰有一个。
 *
 * **「读 → 点」不是原子的**（#991）：自动切换发生在读之后、点击之前，这一下点击就
 * 是把刚开的面板关掉。慢机 / 打包版上这个窗口足够宽——本机无节流也量到过
 * （READ false @377ms → 自动切到元素树 @401ms → CLICK @470ms → 收起 @481ms）。
 * 所以整段「读 + 点 + 坐实」放进 `toPass` 重试：被关掉时下一轮读到 false 再点一次。
 * 这样重试不会掩盖真缺陷：自动切换是一次性的（只在 `leftTab !== 'elements'` 时触发，
 * 我们点开后就是 no-op），一次重试之内不会再被它翻回去；点击真的打不开时每一轮都
 * 失败，`toPass` 照样超时变红。
 *
 * `nav` 默认按 `data-rail` 找；量无障碍名的用例（a11y）传自己的定位器。
 */
export async function openElementsTab(
  page: Page,
  nav: Locator = page.locator('[data-rail="elements"]'),
): Promise<void> {
  await expect(nav).toHaveCount(1)
  await expect(async () => {
    if ((await nav.getAttribute('aria-expanded')) !== 'true') await nav.click()
    await expect(nav).toHaveAttribute('aria-expanded', 'true', { timeout: 3_000 })
  }).toPass({ timeout: 30_000 })
}

/**
 * 打开左栏「工作区」抽屉（切项目、项目级动作都在这里）。顶栏项目名是开关：
 * 抽屉已经开着时再点会把它收起，所以先看 `aria-expanded`，没开才点。
 */
export async function openWorkspace(page: Page) {
  const trigger = page.locator('[data-project-switcher]')
  await expect(trigger).toBeVisible()
  if ((await trigger.getAttribute('aria-expanded')) !== 'true') await trigger.click()
  await expect(page.locator('[data-workspace-list]')).toBeVisible()
}

/**
 * 两条路径是不是同一个目录：按**文件系统身份**比，不比字符串。
 *
 * Windows runner 的临时目录是 8.3 短名（`C:\\Users\\RUNNER~1\\…`），后端记的可能是展开后的
 * 长名、大小写也可能不同；macOS 的 `/var` ↔ `/private/var` 同理。`realpathSync.native`
 * 在 Windows 上走 GetFinalPathNameByHandle，会展开短名；Windows 上再不分大小写。
 * （Codex #550 之后 windows-exe-smoke 实测：拼两种写法进 CSS 选择器，一行都对不上。）
 */
function sameDir(a: string, b: string): boolean {
  const norm = (p: string) => {
    let r = p
    try {
      r = realpathSync.native(p)
    } catch {
      /* 目录不在了：按原样比 */
    }
    return process.platform === 'win32' ? r.toLowerCase() : r
  }
  return norm(a) === norm(b)
}

/**
 * 在工作区抽屉里点开一个项目，按**路径身份**（`data-project-path` + `sameDir`）或教程标记
 * 找行——不按可达名（会重名、会随语言变），也不把路径拼进 CSS 选择器（转义与写法差异
 * 都会让它对不上）。行是抽屉打开时刷新出来的，等到出现为止。
 */
export async function switchProjectVia(page: Page, target: { path: string } | { tutorial: true }) {
  await openWorkspace(page)
  const list = page.locator('[data-workspace-list]')
  let row
  if ('tutorial' in target) {
    row = list.locator('[data-workspace-row][data-project-tutorial]')
  } else {
    const rows = list.locator('[data-workspace-row][data-project-path]')
    const indexOf = async () => {
      const paths = await rows.evaluateAll((els) =>
        els.map((e) => e.getAttribute('data-project-path') ?? ''),
      )
      return paths.findIndex((p) => sameDir(p, target.path))
    }
    await expect.poll(indexOf, { message: `工作区抽屉里找不到 ${target.path}` }).toBeGreaterThanOrEqual(0)
    row = rows.nth(await indexOf())
  }
  await row.locator('[data-workspace-open]').click()
}

/**
 * 主页 → 「全部项目」（新建 / 打开文件夹 / 粘贴路径 / 完整最近列表）。主页两版上这颗
 * 入口都在（没有最近项目时文案是「新建项目或按路径打开」），认的是 `data-home-all`。
 */
export async function showAllProjects(page: Page) {
  await page.locator('[data-home-all]').click()
  await expect(page.locator('[data-home-back]')).toBeVisible()
}
