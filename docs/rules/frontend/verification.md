# 验证

> 原文出自 `web/AGENTS.md`「验证」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`scripts/tailwind-scan-check.mjs`（反向判据的金丝雀 `tracking-widest` 常驻在本文件这一行，删了它门禁红）、`e2e/a11y.spec.ts`、`e2e/overflow.ts`

<!-- agents-route
sheet: web/AGENTS.md
order: 10
改到: 任何前端改动的验证方式、`index.css` 的扫描面、e2e 定位与溢出尺子
主题: 验证 → `verification.md`
必守要点: `pnpm build` 才是类型检查；`web/src` 改了要重建 playground 产物；横向溢出只用 `e2e/overflow.ts` 一把尺
-->

- `cd web && pnpm test`（vitest+jsdom；NODE_OPTIONS 里禁用了 node 内建
  webstorage，否则 jsdom localStorage 被遮蔽）。
- `pnpm build` = 类型检查（`tsc -b`）+ 打包。**别用 `tsc --noEmit` 当类型检查**：
  根 tsconfig 是 `files:[]`+references 的方案文件，`--noEmit` 不走项目引用、
  什么都不编、恒假绿。**新增或改 e2e spec 与 vitest 测试文件、解完冲突、合过 main 后都跑 `tsc -b`（或 `pnpm build`）；
  它红时不信任何 e2e 结论（错题本 L-173 升级，2026-12-03）。** `tsc -b` 把 `web/e2e` 一起查，
  而 Playwright 用 esbuild 不查类型，build 红之后跑的 e2e 用的是旧前端产物。只点名单份配置时用
  `-p tsconfig.app.json` 或 e2e 那份，别用 `-p .`。为什么：新 spec 在 Playwright 里跑得过、`tsc -b` 报 TS2339，
  整层前端构建红（2026-11-18）；2026-11-30 解冲突后 `npx tsc --noEmit -p .` 零输出当通过，换 app 配置报 28 个错；
  2026-12-02 同样拿 `-p .` 当绿，CI 的 `pnpm build` 报未定义类型与合 main 后新字段策略表缺键（#2505）。2026-12-04 再犯：两个新 vitest 文件里有只读元组转型与未用导入，本机与子代理都只跑了 `npx tsc --noEmit -p .`、vitest 不查类型，全绿推上去，CI `frontend` 的 `pnpm build` 红（#2586）；给子代理的验证清单里也写 `tsc -b`。看护：只靠人记。
- 跑过 `scripts/build_frontend.py` 之后包内 `src/tavotto/web/` 优先于 `web/dist`，
  改完前端要么再同步一次，要么把它删掉退回开发态。
- **改了 web/src**：playground 产物 `python scripts/build_browser_playground.py`（/try，网站
  仓库提交，`--check` 防漂移）照旧；Codex 内嵌画布 `python scripts/build_mcp_widget.py`
  **不再入库**（ADR 0043）——本地构建只为试用，CI 从每次 checkout 现建并验证完整插件，
  两个各改 `web/src` 的 PR 不再为同一份 HTML 相撞。
- **Tailwind 的扫描面 = `web/src`，散文不再被扫**（2026-09-14，issue #322）：`src/index.css`
  第一行 `@import 'tailwindcss' source('../src')`（路径相对那个 CSS 文件）。此前没有显式声明，
  Tailwind 按 vite 根自动探测、连 `.md` 与 `e2e/` 一起扫，扫描器又不分代码和注释——一句
  散文里出现某个「还没人真用过」的工具类名，它就被当成用到了，往产物 CSS 里凭空加一条规则
  （2026-09-03 #210 的 PR：一条 e2e 注释给 `canvas.html` 加了一条淡出动画的规则；#319 反证时
  又量到本文件的一句话独自吊着一条规则）。现在 `.md` / `e2e/` / `scripts/` / 三个 HTML 入口
  都在面外，文档可以正常写类名。**`web/src` 里的代码注释仍在面内**（含 `*.test.tsx`），
  那里的完整类名照样会进产物（`ui/Checkbox.tsx` 注释里的 `accent-ink-2` 就是活例）——
  要提就写成不成立的形态或用中文描述。三条构建链共用这一份 CSS，声明一次三份产物都收窄。
  门禁 `scripts/tailwind-scan-check.mjs` 接在 `pnpm build` 后、读产物 CSS，两向各一条：
  正向抽 11 处真实用法（字面量 / 模板字符串 / 变体 / 任意值 / `@utility` / 主题 token）必须在；
  反向靠一只**常驻在本文件里的金丝雀**——`tracking-widest` 是产品里没人用的真实工具类，
  它只出现在这段散文里，产物里**不许**有它的规则；本文件里这个词被删掉时门禁同样红（少了
  输入的反向判据恒真）。哪天产品真要用它，换一只并把脚本里的 `CANARY` 一起换。
  画布不再入库，看不到 diff 了——判据换成 CI `plugin-candidate` job 里真起 server 读回
  的资源与构建物逐字相同；想本地对比就构建两次到不同 `--out` 再 diff。
- 界面用 agent-browser 实测；黄金路径 E2E `cd web && pnpm e2e`（Playwright，
  先 `python scripts/build_frontend.py`）。本机普通和性能测试都只跑 `chromium`，单 worker 串行。
  WebKit 和英文项目交给 CI。不要在本机设置 `CI=true` 或 `CI=1` 来跑浏览器测试。
  只看清单可用 `pnpm e2e --list`，不会启动浏览器。`e2e/mcp-canvas.spec.ts` 还要
  `python scripts/build_mcp_widget.py`——`canvas.html` 不再入库（ADR 0043），没建过的
  工作区上那四条会以 ENOENT 红，CI 每次 checkout 现建所以看不到这一幕。
- **控件的可访问名是必填的，靠外面包一层 `<label>` 不算数**（2026-09-07，#299 webkit 腿）：
  HTML-AAM 给 `button` 的取名方式是「name from content」，`Toggle` 那颗 `<button role="switch">`
  的内容只有两个装饰用的 `<span>`——`<label>` 包着它只保证点文字能切换，**不给它取名**。
  chromium 大方地把标签文字算了进去，所以 posix 腿一直是绿的；webkit 按规范办事，axe 当场
  报 `button-name` critical。同一屏还有 `ColorField` 的两个输入框（取色盘 + 十六进制），
  一行可见标签既不是 `<label for>` 也指不了两个控件，报 `label` critical。
  **两个组件的名字现在是类型必填的**：`ColorField` 要 `ariaLabel`，`Toggle` 要
  `aria-label` 或 `aria-labelledby`（二选一，联合类型）——一次性补齐会漏，类型必填才不会烂。
  给名字时**用渲染那句可见文字的同一个表达式**，别另写一句同义的（审计 T39 担心的分叉）；
  `SettingRow` 的标签自带 `settingRowLabelId(controlId)`，那一族用 `aria-labelledby` 指它。
  看护：`e2e/a11y.spec.ts` 的「图内编辑的属性栏」——它把属性栏里每个折叠区**一个不剩地展开**
  再扫（`aria-expanded="false"` 且非弹层触发器、非禁用），收起来的控件 axe 看不见，
  「这一屏干净」原本只说明「默认展开的那部分干净」。锚点 `data-inspector-panel`。
- **横向溢出只有一把尺子：`e2e/overflow.ts` 的 `horizontalOffenders(page, rootSel)`。**
  逐个元素扫、只认 `overflow-x: visible`，并且**只量 HTML 元素**——SVG 里的
  `scrollWidth` / `clientWidth` 量的不是页面宽度（样式页示例图那条 `rotate(-90)` 的轴标题
  报 `sw=66 cw=21`，两个数是同一段字的两种量法），主语错了只会产出假红。这条原先只补进了
  `settings-shell.spec.ts` 那一份抄本，另外两份带着盲区活到 2026-09-07 才被发现（#299），
  所以现在只留一份，新用例一律 import 它、别再抄第四份。
- **本机跑 e2e 前先 `python scripts/build_frontend.py`，并带齐 PYTHONPATH 与解释器变量（错题本 L-072
  升级，2026-11-03）。** worktree 里 `PYTHONPATH` 用绝对路径指向本树的 `src`；共享 venv 不装
  matplotlib 时渲染另给 `TAVOTTO_WORKER_PYTHON`；本机有没有 AI CLI 会改变分支，结论要注明。
  为什么：漏 `PYTHONPATH` 测的是主工作区那棵树，漏 `build_frontend` 一路绿却测了旧界面，五个不同日子
  反复出现（#207、#819）。看护：只靠人记。
- **改界面行为、默认开关或加常驻控件前，在 `web/e2e/` 里搜被改的文案、锚点与入口，钉旧行为的一并改；入队前加 full-ci 让 PR 跑一次 Linux e2e（错题本 L-155 升级，2026-11-27；错题本 L-107 升级，2026-11-27）。**
  PR 阶段 posix-e2e 全是 skipped，合并队列才第一次真跑；翻默认值前 grep 依赖旧入口的造法（例如 PATH 里的假 CLI），逐个决定钉旧值还是改走新入口；
  叠放栈在栈顶本地跑一次全量 e2e。为什么：示例图尺寸断言比错对象（#1223、#1736）；失败卡主按钮改名、工作目录默认行为改了，钉旧流程的 spec 在队列里连踢数次（#1828、#1846）；
  11-21 工具条加了钢笔，别人的 spec 写死 5 颗钮（#2030）。2026-11-25 方案卡默认开，既有助手 e2e 夹具没关，posix-e2e 六七条红、连坐排在后面的 PR（#2191）；
  空画布选图卡吃掉画图工具的第一下点击，钢笔 spec 红（#2227）。2026-11-26 新登录方式默认开后隐藏了订阅登录，5 个靠假 CLI 当「已登录 AI」的 spec 红（#2228）；
  新按钮的无障碍名含「文字」，工具条 spec 的按名取钮严格模式撞名，连坐两个 PR（#2174）。2026-12-02 数据出图翻成默认打开，首页换成入口卡版，首页 e2e 里钉旧首页布局的四条与拖放点阵用例在 posix-e2e 红，被踢出队列两次（#2479）。2026-12-05 再犯：两个翻上线开关的 PR 各被踢出合并队列：高级版授权入口打开后工具条多了按钮，Windows 窄窗 e2e 写死按钮数（#2411）；海外审阅线路打开后英文界面改走 global，审阅交给 Agent 的回环假服务只接管了 cn，`chromium-en` 两条红、被踢两次（#2609）——翻开关前把依赖旧值的假服务与写死的数量一起 grep，并跑受影响的工程（`chromium-en`、Windows exe）。2026-12-08 再犯：新加的图改成缩进页面，features.spec.ts 里钉「比页面大的图等比缩到约 1.15 倍页面」的旧断言没一起改，posix-e2e 两次尝试都红、被踢出合并队列（#2661）。2026-12-11 再犯：长文件名改成中间省略，PR 阶段 posix-e2e 全 skipped，合并组里 script-input.spec.ts 两次尝试都红、被踢两次——Linux 字宽下盒宽带小数，`clientWidth` 取整后差 0.03 px 判成放不下，有空位的短名也被省略（#2744）。2026-12-12 再犯：加图改成自动缩放后，features.spec.ts 里「比页面大的图加进来」同一条断言又没跟着改，posix-e2e 两次都红、被踢出队列，同组两个无辜 PR 跟着红（#2808）。2026-12-18 再犯：删画布不再弹确认框，钉旧确认框的 spec 没改，posix-e2e 重试也红，连坐三个 PR（#3089）；实验开关接口多返回一项，后端用例改了、e2e 里的整份相等断言没改，又连坐两个（#3078）。看护：只靠人记。
- **测试与 e2e 取元素别用「第一个匹配」：用登记过的稳定 `data-*` 锚点，唯一的控件断言恰好一个，按名取用 `exact: true`（错题本 L-078 升级，2026-11-27）。**
  `.first()` 与 `querySelector` 取首个都会把「多出一个」藏起来，选择器还会随别人加的同 role 元素换主语。为什么：浮动条加了一行同 role 的常驻说明排在前面，
  播报断言换了主语、PR 被踢出队列而产品没坏（#296）；11-03 字体行用例按翻译后的 aria-label 取第一个，评审报 P1（#1678）；
  2026-11-26 两个 PR 对唯一的回退会话与重连选项用 `.first()`，各报一条 P1（#2240、#2253）。2026-11-27 两次被踢出合并队列：新加的角标 aria-label 含「文字」，`getByRole('button', { name: '文字' })` 默认按子串匹配到两个（#2174）；打开排版对话框新增的恢复行也叫「新排版」，`{ name: /新排版/ }` 偶发匹配两个，改按 `data-layout-row` 取（#2339）。2026-12-02 新登记功能的 e2e 按 role 加写死的中文可访问名取三个序列控件，文案或翻译一改，功能登记门就超时而产品没坏，评审报 P1，改成各自的 `data-*` 锚点（#2469）。2026-12-03 抽组件的新用例里取元素的帮手用 `querySelector` 返回首个，重复渲染照样绿；同一文件还按一个产品里没有的锚点名断言「不含对话框外壳」，这条恒真，评审报两条 P1（#2521）——反向断言用的锚点先在产品源码里搜得到。2026-12-04 再犯：数据页隐私说明的新用例用帮手取首个提示与表单，多渲染一份照样绿，评审报 P1（#2581）。2026-12-05 再犯：工具条收起状态的新断言用 `querySelector` 取首个、靠 class 排除图标，评审报 P1，改成 `data-toolbar-label` 锚点并先断言各恰好一个（#2411）。2026-12-12 再犯：新加的「点了没反应」探测 spec 只按中文可访问名找助手与排版面板，换语言或改译文就枚举不到任何控件、照样绿，评审报 P1（#2801）。2026-12-07 再犯：引导左栏胶囊的新用例用 `querySelector` 取首个站名条，渲染出两条照样绿，评审报 P1（#2636）。2026-12-14 再犯：工具条让位的新用例用帮手先 `querySelectorAll` 取全集、再返回第 0 个，多渲染一份照样绿，评审报 P1，改成断言恰好一条 / 零条（#2875）——经变量中转，看护认的 `querySelectorAll(…)[0]` 写法拦不到。看护：`tests/test_first_match_selector_guard.py`——扫 `web/e2e` 与 vitest 用例里的 `.first()`、`.nth(0)`、`getAll…()[0]`、`querySelectorAll(…)[0]`，旧债按文件登记在 `tests/first_match_selector_baseline.json`，处数超过登记值即红；确有理由的一处在同行或上一行写 `first-ok: <理由>`。`getByRole` 不带 `exact` 的子串撞名它拦不到，仍靠评审。**第二层（2026-12-17 起，只观察、不判红，`ENFORCE_HELPERS`）**：同一个测试文件里再扫自写帮手里用 `querySelector` 取首个、先取全集经局部变量再取 `[0]`，并把 `web/src/test/` 等测试辅助模块纳入范围；旧债登记在 `tests/first_match_helper_baseline.json`，新增只出观察报告。取单例请用公共工具 `requireOne()` / `queryAtMostOne()`（`web/src/test/requireOne.ts`）与 `expectOne()`（`web/e2e/expectOne.ts`），零个和多个都明确失败；中文文案的 `getByRole` / `getByText` 不判（测文案本身时合理）。转阻断需维护者批准。2026-12-18 再犯：结构块的新用例用 `querySelector` 取首个配色行，渲染两份照样绿，评审报 P1，改用 `requireOne`（#3079）。2026-12-19 再犯：快捷编辑卡片的新 e2e 按 role 取对齐控件，默认弹层里只有这一个分段控件，评审报 P1，改成 `[data-prop="ha"] [data-value="right"]`（#3124）。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- `pnpm build` 才是类型检查
- `web/src` 改了要重建 playground 产物
- `ColorField` / `Toggle` 的可访问名类型必填
- 横向溢出只用 `e2e/overflow.ts` 一把尺

## 定时阈值（错题本 L-090 升级，2026-11-05）

定时阈值别贴分布边缘；放宽要附实测数字加变异反证。判「有界」优先数工作量，不用墙钟。为什么：帧数阈值贴在
「不播」上沿，量到的是 runner 抖动，挡住整队无关 PR；合成拖动按帧数判会把慢机误判；同一 run 两条腿数值不同是
最强的归属证据（#308、#504）；2026-11-03 断言 `< 50 ms` 量到负载，把 #1659 踢出队列（#1660）；同日后端用例的 5 s 等待上限把 #1655 踢出（#1659），两边都是墙钟的比例断言把 #1686 踢出（#1691，只放宽比例，墙钟还在）。
2026-11-06 Windows 后端分片把 #1774 踢出：断流夹具把 `PIP_STALL_S` 缩到 1.5 s，pip 还未连上假索引就被
无进展判据换源，`official.requests` 为空。设阈值时分清进程启动与被测阶段；要测连接后的停顿，就用请求到达的
事实同步，再控制后续进展，避免启动负载抢走目标场景（合并组 run 42061412907）。
2026-11-20 桌面壳更新试探用例沿用生产的 500 ms 停滞阈值，macOS runner 一次调度停顿就判停滞、换成镜像，把发版 PR #2069
踢出队列；这个用例此前按已收字节改过检查点（错题本 L-152），夹具一侧稳了，墙钟阈值本身仍贴着 runner 抖动。
2026-11-23 同一组更新试探用例在 macOS 分片又红一次，把无关的 #2107 踢出队列。同日 SVG 导入的「墙钟 0.3 s + 余量 1 s」
上限用例在合并组量到 1.304 s，先把带它进来的 #2034 踢出；改成按解析单位校准后，2026-11-24 又把无关的 #2035、#2138
踢出（差 2 ms 到 40 ms）——墙钟上限换多少种算法都贴着 runner 抖动，修复 #2151 改按 CPU 时间计。2026-11-24 剩下那条「墙钟 0.3 s + 余量 1 s」的 SVG 用例在 3.10 分片量到 1.38 s，把无关的 #2177 踢出；修复 #2198 不再计时，改成算到第 10 个色标时把截止时间拨到「已经过了」，判实现会不会在下一个色标停下。同日桌面壳更新试探用例（`manual_mainland_stays_on_github_when_it_will_finish_soon_enough`，500 ms 停滞阈值）在两次 main 推送的 macOS cache seed 腿各红一次（#2166 等合入后的推送 run），2026-11-25 又把无关的 #2154 踢出队列，至今未改。2026-11-30 校验 store 那条 300 ms 的性能预算用例在合并组量到 304 ms，把只改文档的 #2424 踢出队列。2026-12-01、2026-12-02 文档历史栈的逐步撤销属性用例（store 目录下的 documentHistory 属性测试）两次撞上 vitest 默认的 5 s 用例超时，各把一个无关 PR 踢出合并队列（#2395，以及只改文档的 #2478），两次都是重排了事、至今未改——没写超时的属性用例，默认超时就是它的墙钟阈值，样本数乘单步成本要离它远，或按工作量封顶。2026-12-17 桌面项目查询的成功用例只给 0.5 s 超时，替身线程来不及回应就判失败，把无关的 #3060 弄红（#3064）；#3133 只放宽成功那一次到 2 s，没有附实测数字。2026-12-18 三个无关 PR 各被一条写死的墙钟上限踢出：接口解析超时用例的 0.7 s 上限（#3095）、预览分析的 1.0 ms 上限量到 1.111 ms（#3078）、孙进程收尾的 1.0 s 上限量到 1.30 s（#3092）；同日另一条断言耗时分桶等于「1 秒内」，慢机器上落进下一桶（#3107），分桶字符串也是墙钟阈值，看护认不出。孙进程那条改按事件判、预览那条改取五次最快（#3114）。2026-12-24 SVG 导入的 CPU 时间上限（允许 2.38 s，Windows 分片量到 2.44 s）把 #3272 移出队列：已按 CPU 时间计、按机器快慢折算，仍因 0.06 s 之差判红。2026-12-25 同一条用例又把两个无关 PR 弄红：#3498 量到 2.45 s（允许 2.36 s）、#3509 量到 2.32 s（允许 2.31 s），慢机器折算系数都是 1.0，等于没有折算。看护：`tests/test_wallclock_threshold_guard.py`——`tests/**/*.py` 里「耗时变量或 `monotonic()/perf_counter()/time.time() - t0` < 常数」的 `assert`，以及 vitest / e2e 里 `expect(Date.now() - t0 …).toBeLessThan…`，没有 `wallclock-ok: 实测 …`（必须带数字）标注就红；存量按「文件 + 行文本」登记在 `tests/wallclock_threshold_baseline.json`，改动那一行的文本（比如放宽上限）即变成新违例。拦的是「写了墙钟阈值却没附实测数字」；阈值是否贴着分布边缘、变异反证做没做，仍靠评审，`expect.poll` / 测试超时这类默认墙钟也拦不到。
