import { devices } from '@playwright/test'
import { defineConfig, inCI } from './e2e/playwrightConfig'

/**
 * 「黄金路径」端到端：用真实浏览器操作真实界面，打的是**打包后的应用**。
 *
 * 为什么值得单独一套：这类问题（首次启动、中文路径、缺 Python、文件占用、
 * 端口冲突）在 jsdom 里一个都复现不了，而它们恰恰是「只在别人电脑上发生」
 * 的那一类。失败时留完整 trace，定位这种问题快得多。
 *
 * 服务端由 e2e/fixtures.ts 按用例各自拉起——每个场景要的环境不一样
 * （空的用户目录 / 中文路径 / 没有 Python / 端口被占），共用一个 webServer
 * 反而测不出东西。
 */
/**
 * 只能在源码形态下跑的 spec：要 `tests/support/e2e_change_plan_app.py` 的假模型入口（`AppOptions.planModel`），
 * 打包产物（`TAVOTTO_EXE`，windows-exe-smoke）里没有这个入口。只在给了 `TAVOTTO_EXE` 时不列它们——不是跳过：
 * 功能登记表核的是 posix-e2e 的真跑报告（源码形态），那里照常执行（ADR 0097）。
 */
const SOURCE_ONLY = process.env.TAVOTTO_EXE ? ['change-plan.spec.ts', 'review-hand-to-agent.spec.ts', 'layout-arrange.spec.ts', 'assistant-data-chat.spec.ts', 'a11y-change-plan.spec.ts'] : []

/**
 * WebKit 这条腿本地默认不跑，CI（`CI=true`）照常跑；本地要量 WKWebView 时设 `TAVOTTO_E2E_WEBKIT=1`。
 * 原因：2026-12-21 维护者的 Mac 上 WindowServer 两次 abort（崩在 captureWindowList → IOSurface 创建失败，
 * 第二次崩时持有 12,597 个 IOSurface / 50 GB），整个登录会话随之被注销、所有 App 被杀；两次崩溃前
 * 都是多个 worktree / agent 并行跑 WebKit e2e 的高峰（崩前 10 分钟 389 个 Playwright WebKit 进程退出）。
 * 用 testIgnore 而不是删 project：project 集合要与 ci.yml 的分片 matrix 对拍（TestPlaywrightShards）。
 */
const RUN_WEBKIT = Boolean(process.env.CI) || process.env.TAVOTTO_E2E_WEBKIT === '1'

export default defineConfig({
  testDir: './e2e',
  // Agent 专用长时间性能基准由 playwright.perf.config.ts 启动，常规黄金路径不运行它。
  // exec-trace-perf.spec.ts 是墙钟性能预算，与 perf-agent 一样只经 playwright.perf.config.ts（performance-agent workflow）跑
  testIgnore: ['perf-agent.spec.ts', 'exec-trace-perf.spec.ts'],
  // 每个用例都要起一次后端（含冷启动的 matplotlib 会话），给足时间
  timeout: 180_000,
  expect: { timeout: 15_000 },
  fullyParallel: false, // 端口与临时目录都是真实资源，串行更好排查
  workers: 1,
  retries: inCI ? 1 : 0,
  reporter: [
    ...(inCI
      ? ([['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]] as const)
      : ([['list']] as const)),
    // 功能登记表（ADR 0097）：posix-e2e 设了它就多写一份 JSON 报告，下一步
    // `scripts/ci/feature_registry.py verify-run` 据此判「登记的用例真的执行并通过」
    ...(process.env.TAVOTTO_E2E_JSON
      ? ([['json', { outputFile: process.env.TAVOTTO_E2E_JSON }]] as const)
      : []),
  ],
  use: {
    // 失败时留下完整操作轨迹：这类问题往往看一遍 trace 就明白了
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
    screenshot: 'only-on-failure',
    locale: 'zh-CN',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
      // error-recovery-en / preparation-card-en 自带 en-US locale、由 chromium-en 跑：
      // 基础 project 再跑一遍就是同一份内容双倍的串行启动与渲染等待
      testIgnore: ['error-recovery-en.spec.ts', 'preparation-card-en.spec.ts', 'perf-agent.spec.ts', 'exec-trace-perf.spec.ts', ...SOURCE_ONLY],
    },
    // WebKit 是 macOS 桌面壳（WKWebView）与 Safari 用户的引擎（审计 P1-03）：
    // 只跑黄金路径与可访问性——全量跑三遍只是把门禁拉长三倍，而剩下那些
    // spec 测的是与引擎无关的后端行为。zh-CN：spec 里的可达名是中文。
    {
      name: 'webkit',
      use: { ...devices['Desktop Safari'] },
      // 本地默认整条跳过（见文件顶部 RUN_WEBKIT）
      testIgnore: RUN_WEBKIT ? [] : ['**/*'],
      // twin-axes-pick 进这条腿的理由与上面同源：⌥ 点击轮换（issue #216）唯一
      // 没被量到的维度就是「另一个引擎里 altKey 到不到得了命中层」，那只有
      // 换引擎跑才回答得了。这一腿在 merge_group / full-ci 上真会执行
      // （ci.yml 的 windows-exe-smoke 单独一片执行 `pnpm e2e --project=webkit`）。
      // 本机只选 chromium，CI 的完整 project 集合与 ci.yml 的 matrix 由
      // tests/test_merge_queue_workflows.py::TestPlaywrightShards 对拍，加 / 删 / 改名
      // 一个 project 就要回去改那张 matrix）。
      testMatch: [
        // Delayed renders exercise pointer routing and resize status in WKWebView as well as Chromium.
        'drag-sync.spec.ts',
        'golden-paths.spec.ts',
        // 开机看门狗：动态 import 失败的拒绝、整页重载与 sessionStorage 计次在 WKWebView 里要亲自量（macOS 桌面壳）
        'boot-recovery.spec.ts',
        // 首次保存遇到外部版本，快速切走时两端的本机恢复副本都必须保住。
        'autosave-conflict.spec.ts',
        'dark-draft-arrow.spec.ts',
        'a11y.spec.ts',
        // 1.0 新界面的无障碍门禁（S16）：助手 / 数据 / Pro / 提示卡 / 引导 / 救援页；axe 与键盘走得进在 WKWebView 里要亲自量一遍
        'a11y-1-0-surfaces.spec.ts',
        'keyboard-golden-path.spec.ts',
        'chart-document.spec.ts',
        // WKWebView 和 Chromium 各自合成变换、SVG 图像和多层剪切，实际比对画布、预览和导出文件。
        'export-parity.spec.ts',
        // WebKit 缩放 SVG 的文字盒与 Chromium 不同，按原始坐标核对公式和文字的位置。
        'export-preview.spec.ts',
        'twin-axes-pick.spec.ts',
        // Tree pointer selection precedes default focus; verify the WebKit sequence and touch taps.
        'tree-selection-routing.spec.ts',
        // Translated panels must not trap transient spine text behind sibling artwork.
        'spine-feedback.spec.ts',
        // 性能探针（ADR 0075）量的就是用户那台 WKWebView：rAF / MessageChannel 的
        // 时序与合成 PointerEvent 在 WebKit 里成不成立，只有这一腿答得了
        'perf-probe.spec.ts',
        // 画布页签条的纵向溢出：只有 WebKit 把那 1px 画成一根常驻的竖滚动条（用户截图），
        // chromium 量得到数、画不出条——用户那台引擎必须亲自量一遍
        'canvas-tabs-scroll.spec.ts',
        // 排版时间线（ADR 0101）：节点缩略图在浏览器里用 canvas 合成——WKWebView 编不出
        // webp（退回 png）、画 SVG 会不会 taint 画布，只有这个引擎答得了
        'layout-timeline.spec.ts',
        // 同名素材跨项目重开，核对实际解码的像素和请求归属。
        'layout-project-isolation.spec.ts',
        // 位图加载期间旧图仍须显示：macOS 桌面壳使用 WebKit。
        'render-swap-continuity.spec.ts',
        // 时间线行的真实双击（前导 click 序列）与显式钮：WebKit 的事件序列要亲自量
        'timeline-row-actions.spec.ts',
        // 顶栏窄宽度下两两不重叠：量的是字宽，WebKit 的字体度量与 chromium 不同
        'topbar-narrow.spec.ts',
        // 树行键位与分栏手柄（UI 2.0 PR7）：Esc 回滚 / 双击复位靠 pointer capture 与 WebKit 的事件序列，
        // 选中加粗的字宽锁量的是 WKWebView 自己的字体度量
        'tree-list-refine.spec.ts',
        // 故事线新手引导（ADR 0229）：同源舞台 iframe、左栏的字宽与真实布局（线路排法、按钮不出视口）在 WKWebView 里
        // 要亲自量一遍，用户的 macOS 桌面壳就是这个引擎
        'story-onboarding.spec.ts',
        // 主页最近项目卡超长路径：旧 WebKit（Safari 17）里 button 的 flex-col 不拉伸子项致卡片溢出，只有这个引擎量得出
        'home-recent-card-layout.spec.ts',
      ],
    },
    // 英文 locale（审计 P1-02/P1-03）：a11y spec 是语言无关写法；
    // 英文的完整流程覆盖在 i18n.spec.ts（两种语言各走一遍）。
    {
      name: 'chromium-en',
      use: { ...devices['Desktop Chrome'], locale: 'en-US' },
      testIgnore: SOURCE_ONLY,
      // inspector-overflow：英文标签更长，撑破的多半是它——两种语言各量一遍
      testMatch: [
        // 画布线条太细（ADR 0208）：标题 / 文案中英两套（「线条太细」/「Line too thin」），定位走 data-*，两种语言各走一遍
        'canvas-line-width-locate.spec.ts',
        // 助手草稿与提交可靠性（ADR 0132）：状态说明是中英两套文案，定位走 data-*，两种语言各走一遍
        'ai-draft.spec.ts',
        // 改图助手的修改方案卡（ADR 0206 PR 4）：卡片 / 弹窗 / 状态文案中英两套，定位走 data-*，两种语言各走一遍
        'change-plan.spec.ts',
        // 排版 / 单图审阅交给 Agent（ADR 0206 修订 2026-12-04）：一组卡、叠放翻页的文案中英两套，定位走 data-*
        'review-hand-to-agent.spec.ts',
        // 运行中会话的恢复（PR4b）：占位与锁的文案是中英两套，定位走 data-*
        'ai-restore.spec.ts',
        // 执行记录（ADR 0151 PR3）：Waterfall 的标签 / 指标 / 图例是中英两套，英文更长；定位走 data-*，两种语言各走一遍
        'exec-trace.spec.ts',
        // 执行器与模型两级选择器：家族 / 型号显示名是后端给的，其余文案中英两套，定位走 data-*
        'ai-model-picker.spec.ts',
        // CLI 比模型清单旧：「更新 Codex」与失败卡的文案中英两套，英文更长；定位走 data-*
        'ai-cli-update.spec.ts',
        'a11y.spec.ts',
        // 1.0 新界面的无障碍门禁（S16）：英文文案更长，语言无关写法两种语言各走一遍
        'a11y-1-0-surfaces.spec.ts',
        'a11y-change-plan.spec.ts',
        // 拖页面边（渐进式画布改版 裁决 5）：标注是中英两套文案（宽 / W），定位走 data-*，两种语言各走一遍
        'page-edge-resize.spec.ts',
        // 说明条 + 不推挤（UI 2.0 PR10）：构建不一致芯片不位移、刷新失败 Notice 顺着滑出；英文文案更长，两种语言各量
        'notice-no-push.spec.ts',
        'error-recovery-en.spec.ts',
        // 树与列表精修（UI 2.0 PR7）：英文标签更长（截断 / 字宽锁最容易出事），选择器全是稳定 data-*，两种语言各量一遍
        'tree-list-refine.spec.ts',
        // 准备引导卡（T13b）：英文文案同样一句话、一个主按钮，可达名与布局在英文下照样成立
        'preparation-card-en.spec.ts',
        // 改图助手输入框：英文胶囊 / 菜单说明更长，量弹层盒子在两种语言下都不被裁
        'ai-composer.spec.ts',
        'inspector-overflow.spec.ts',
        // 导出检查的计数芯片与逐条清单（2026-10-16 精修 03）：语言无关写法，英文标签更长，两种语言各量一遍
        'export-checks.spec.ts',
        // 同步修改 → 标准写回窗口（ADR 0037 末节）：语言无关写法，两种语言各走一遍
        'sync-overrides.spec.ts',
        // 导出对象头的「示意」标注与透明背景棋盘格（PR3）：英文标注更长，撑破对象头的话先在这里红
        'export-preview.spec.ts',
        // 导出位置行（b3 反馈）：英文「Change…」更长、路径从左省略；语言无关写法，两种语言各走一遍
        'export-location.spec.ts',
        // 素材卡 / 属性栏底部：英文文案更长，量盒子位置两种语言各一遍
        'inspector-assets.spec.ts',
        // 新手黄金路径（渐进式编辑 P06）：只认 data-* 锚点与落盘产物，不认显示文案——两种语言各走一遍
        'newcomer-golden-path.spec.ts',
      ],
    },
  ],
})
