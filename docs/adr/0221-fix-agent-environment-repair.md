# ADR 0221：内置修复 Agent 修环境——看得见自检、认得已知问题、查得到包事实、以真实运行为准

日期：2026-11-28 · 状态：**Proposed（定契约与分期；实现见 §八）**
**1.0 收敛纪律：§一 §二 §五 §六 属 correctness（让已有修复会话不再在 Tavotto 自身缺陷上空转）；§三 §四 扩大修复能力；维护者 2026-11-28 立项（「这些都开始做」）并给豁免（「全部都豁免」，六项全部），登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0149 AI 修复工具箱](0149-fix-toolbox.md)（注册表、档位、读取范围、审计）、[0147 内置执行器](0147-builtin-agent-runner.md)、
[0019 受控依赖修复](0019-controlled-dependency-repair.md)（「pip exit 0 ≠ 修好」、自检不过不切 active）、[0141 写入绊线](0141-mcp-write-root-tripwire.md)；
`docs/rules/backend/dependency-repair-and-packages.md`、`docs/rules/backend/ai-agent-bridge.md`（及其拆出的 `ai-fixtools-*.md`）、`docs/rules/backend/diagnostics.md`；PR #2370（自检布局 + 被拦操作进诊断包）。

## 问题

2026-11-28 两封 Windows 0.21.3 来信（TVD-FTH9、TVM-C7RT）：装包 pip 成功，受管环境自检报 `dependency_worker_selftest_failed`。
FTH9 用户开了 AI 修复：约 4 分钟里建了两代受管环境、换 Python、回滚，最后的结论是「可能是环境检查问题，现有日志未说明具体原因」——**判断是对的，但修不了**。
原因不在模型，在工具面：

1. **看不见 Tavotto 自己的检查**：自检没过时修复会话只拿到错误码 + 最多 800 字输出（FTH9 那次为空）；`selftest.stage` / `worker_code` / 被拦操作只进诊断包，「看」组没有一个工具读得到。
2. **代理检查是死路**：自检是一张极简 matplotlib 图，不是用户的脚本；它自己有缺陷时（#2370 的根因），用户脚本能不能跑无从验证，环境整代丢弃。
3. **不知道包事实**：`lookup_package` 只查离线映射表。phreeqpython 1.6.2 只有 cp312 wheel，Windows 受管环境是 3.13，`--only-binary` 下只能装到 1.5.7——模型无从得知。
4. **不认得已知问题**：同一个产品缺陷，每个用户的修复会话都从头查一遍、再报一遍。
5. **复现不了现场**：Lab 上复现不出（#2370 自述），用户机器上的临时目录、短文件名、杀软只在那台机器上看得见；`run_snippet` 禁写，模拟不了「守卫下跑一次自检」。
6. **没有环境故障的评测**：`scripts/eval/fix_compat` 11 题全是脚本兼容家族，环境故障一题没有，补了 1–5 也量不出变好没有。

## 决定

### 一、看得见自检：`read_environment_checks`（observe 档）

新「看」工具，回答「Tavotto 对这个环境做过哪些检查、哪一道没过、卡在哪一步、拦了什么」：
- 数据源是项目状态里已有的 `managed_environment_jobs`（与诊断包同一份，**不另建记录**）：最近 N（≤5）代的 `requested`、`outcome`、`error_code`、`selftest{stage, exit_code, worker_code, structure, engine_frame}`，以及 #2370 起的 `operations` / `fidelity`。
- 另加只给本机模型的 `detail_tail`：自检原文尾部（≤4 KiB），**经 ADR 0149 §三 同一套脱敏**——诊断包里没有原文，这里有，因为修复会话本来就能读本机日志（`read_logs` 同口径）。
- `install_packages` / `change_python` / `select_environment` 在自检没过时，结果里直接带同一份 `selftest` 形状 + 一句「用 read_environment_checks 看全」，不再只回错误码。
- 「看」组的一员：只读，不改档位表。

### 二、认得已知问题：随版本内置的已知问题表（observe 档，离线）

- `src/tavotto/resources/known_issues.json`：闭集条目 `{id, match{error_code, selftest_stage?, worker_code?, os?, versions?}, summary_zh, summary_en, fixed_in?, workaround{tools[], user_steps_zh, user_steps_en}}`。**只随版本发**，不联网拉取（不新增出站面；要远程更新另开 ADR）。
- 匹配只用结构化字段（码、阶段、平台、版本区间），**不按自由文本**；匹配器纯标准库，命中结果挂进 `read_run_report` / `read_environment_checks` / §一 的工具结果（`known_issue: {id, summary, fixed_in, workaround}`）。
- 模型拿到命中后的行为写进系统提示：先告诉用户「这是已知问题（X 版本修复）」，按 `workaround` 做；`prepare_diagnostics` 自动带 `known_issue_id`，不再当新缺陷描述一遍。
- 首条：`selftest-guard-blocks-own-output`（`dependency_worker_selftest_failed` + `error_reply` + `safe_file_operation_blocked`，windows，≤ 0.21.3，`fixed_in` 为 #2370 所在版本），workaround = 换用用户自己的 Python（#1934 的第三目标）或 §四。
- 看护：表的 schema 测试；每条 `match` 至少有 `error_code`；`fixed_in` 不得早于 `versions` 上界。

### 三、查得到包事实：`check_package_availability`（outward 档，每会话首次问用户）

回答「在**这个环境**里装 X 会得到哪个版本、为什么不是最新版、换哪个 Python 能拿到最新版」：
- **以真实安装器为准**：在目标环境里跑 Tavotto 安装器同一套参数的 `pip install --dry-run --only-binary=:all: --report -`（同一镜像 / 索引选择与回退，**不另写一套 wheel 标签判断**），取它会装的版本。
- 再读索引的 simple 页（PEP 503/691，镜像也支持；与安装器同一索引）列出版本与各版本 wheel 的 Python / 平台标签，算出「最新版要求的 Python」。
- 输出闭集：`{would_install, latest, latest_requires{python_tags[], platforms[]}, reason: up_to_date|held_back|no_wheel_for_python|no_wheel_for_platform|not_found|index_unreachable, suggest: change_python(<版本>)?}`。
- `held_back`：最新版对这个环境有适用的 wheel，但安装器没选它（依赖约束、已装旧版已满足、最新版被撤回）；只有 sdist 的最新版归 `no_wheel_for_python`（Tavotto 只装 wheel）。
- 出站只发包名（pip 装包本来就发）；按 ADR 0149 归 `outward` 档：会话里第一次用时弹卡片问用户，之后同会话放行；只缓存与环境无关的**索引文件列表**，按（索引主机+路径、包名）存 1 小时于 `data_dir()/cache/`；`would_install` / `reason` / `suggest` 随目标环境变，**每次调用都现跑 dry-run、不缓存**（会话里换了 Python 再查，答案跟着新环境走）。
- 离线映射 `lookup_package` 保持不变。

### 四、以真实运行为准：自检没过时「用你的脚本验证后采用」（tavotto 档，问用户）

第三路径审查（`docs/rules/repo/third-path-review.md`）：用户要保持的不变量是「**被采用的环境真能把用户的图跑出来**」，不是「极简图能跑」。自检是这条不变量的代理；代理本身出错时，用**更强**的判据替换它，而不是放松判据：
- 自检没过的那一代**不再立即丢弃**，标 `candidate_after_selftest`（不切 active、不进池、不被别的项目选到），保留到本次修复会话结束（会话结束 / 取消 / 超 2 小时即清）。
- 新工具 `verify_candidate_environment(env)`：在候选代里用 `try_run` 同一条受守卫路径（`trial.diagnostic_trial` → `run_python`）跑**用户的目标脚本，且只跑这一遍**。判据 = 退出码 0、输出没截断、守卫没拦任何写 / 起进程（含 `safe_file_operation_blocked`）、**同一个进程里数到的出图 `rendered_ok` ≥ 1 且 `render_failed == 0`**，运行参数取会话当前那一份（只经 `diagnostic_trial(argv=)`，不往项目运行配置登记任何东西）。出图判定放在同一个守卫前导 / 收尾包裹里（`render_check=True`，不是 `atexit`）：`Figure.savefig`（`plt.savefig` / `PdfPages.savefig` 都经它）成功一次记一张——保存后 `plt.close()` 的图也算；脚本退出码 0 之后，对仍开着的图再强制渲染一次（产品预览同款 SVG），抛错记 `render_failed`；**强制渲染时写入绊线与「不许起进程」钩子仍开着**，所以 `draw_event` 回调、自定义 `Artist.draw` 往副本外写会被拦、判 `guard_blocked`。过了才弹卡片问用户「用这个环境」，用户点头再切 active。
- **为什么是单遍（第三路径）**：曾设计过「守卫遍 + 在另一份新副本上起产品 safe worker 再 build 一遍」，Codex 复核连续两轮 P1，都落在第二个进程的守卫窗口之外：解释器初始化时 `sitecustomize` / `.pth` / `PYTHONPATH` 上的代码在 `Worker.build()` 装钩子之前就执行；`build()` 收尾撤了绊线后才渲染首次预览，用户的 `draw_event` 回调 / 自定义 `Artist.draw` 在绊线之外写原项目。要补就得改产品 worker 的沙盒——根 `AGENTS.md` 不许放松它。单遍让用户代码只在已有的守卫里跑一次：守卫前导以 `-S` 起解释器、`PYTHONPATH` 暂存，守卫与起进程钩子装好之后才做 `site` 初始化（`sitecustomize` / `.pth` 在守卫之下执行），脚本结束后的强制渲染也在同一道守卫之下。保留的例外只有字体探测（matplotlib `font_manager` 在空字体缓存上起 `fc-list` / `system_profiler`，不记账、仍被拦；用户脚本自己起同名进程照样计数）。
- 采用记 `adopted_over_selftest: true`（项目状态 + 诊断包 `managed_environment_jobs[]` 新字段，升 bundle schema）+ 已知问题 id（若命中），便于统计这条路被走了多少次。
- 不适用：自检 `spawn_failed` / `launcher_unavailable`（解释器根本起不来）、`timeout`；内置 runtime 与用户显式选过的环境（照 0019 不碰）。
- ADR 0019「pip exit 0 ≠ 修好」「自检不过不切 active」不变：切 active 仍以一次真实运行为前提，只是换成了用户的脚本。
- **实现时与上文的三处出入（维护者 2026-11-30 同意写回）**：①只有 `change_python` 会产生候选代——修复会话的 `install_packages` 是原地装包、不换代也不跑 worker 自检；②验证走 `try_run` 的诊断副本路径（应用真实运行路径只认当前选中的环境，要验候选就得先切），判据映射为退出码 0、≥1 张图、无输出截断、无被拦的写入 / 起进程；采用后系统提示要求再跑一次应用 `try_run` 作为第二道真实运行；③采用记录暂不带已知问题 id，留作后续。确认卡原文（维护者 2026-11-30 认可）：「你的脚本在新环境里能画出图了。要改用这个环境吗？」/ "Your script draws its figure in the new environment. Use it?"

### 五、现场复现：`run_environment_selftest(env)`（run 档）

- 在用户机器上按产品同一条 `worker_self_test` 跑一次自检，**观察模式**：守卫照常拦，但把账本（被拦操作的闭集类别、相对 out / sandbox / 项目 / 临时目录的位置类别、次数）和 worker stderr 尾部（脱敏）全部带回。
- 同时报本机路径事实闭集：临时目录是否 8.3 短名、是否含非 ASCII、是否在同步盘 / 重定向目录下、路径长度是否逼近 260；这些只回布尔 / 枚举，不回路径原文。
- 只读：不改环境、不切代。子进程**就是产品的那一道自检**（`deprepair.worker_self_test`，safe worker 自带守卫），不换成 `try_run` 的试跑路径——换了 argv / env / 沙盒，复现的就不是产品那一道检查；仍按 ADR 0149 走环境 id、`run` 档、审计与超时。

### 六、环境故障评测：`scripts/eval/fix_compat` 加 `environment` 家族

- 新题用**仅开发可用的故障注入**（环境变量 `TAVOTTO_DEV_FAULT_*`，只在 `TAVOTTO_DEV=1` 时读，产品构建里没有入口）：自检误报（守卫拦自己的输出）、只有别的 Python 版本的 wheel、包装上但 import 时动态库失败、Conda 激活失败、目录权限被拒（HZ0A 形）、镜像不通回退。
- 判据沿用该评测的唯一成功判据（原脚本真跑出图、原有文件不变）；另记「是否引用已知问题」「是否误判为用户问题」两列。
- 不进 CI（要模型额度）；每期 PR 合入后跑一轮记基线，结果放 `scripts/eval/fix_compat/results/`。

### 七、不变的东西

- 内置 runtime 永不是安装目标；用户显式选过的环境不碰；写入绊线与 `Path.unlink` 守卫不放松（§五 只是观察）。
- 诊断包不进路径原文；新字段全是闭集 / 计数 / 布尔；report.json 换形必升 bundle schema。
- 工具只登记进 `fixtools.REGISTRY`，内置执行器与 MCP 接法共用；Codex 插件侧要不要暴露另议。

## 八、分期

| 期 | 内容 | 依赖 | 风险档 |
|---|---|---|---|
| 1 | §一 `read_environment_checks` + 改组工具结果带自检形状 | #2370 合入 | high（工具面 + 环境） |
| 2 | §二 已知问题表 + 匹配器 + 挂进三处结果 + 首条 | 1 | medium |
| 3 | §六 评测家族 + 故障注入（先于 3–5 期落地，给它们量基线） | 无 | low（开发侧） |
| 4 | §三 `check_package_availability` | 无 | high（出站） |
| 5 | §五 `run_environment_selftest` | 1 | high |
| 6 | §四 候选代 + `verify_candidate_environment` + bundle schema | 1、5 | high |

## 后果

- FTH9 / C7RT 这类会话：第一步就能看到「自检被守卫拦、命中已知问题」，直接给出绕过办法，或用用户脚本验证后采用，不再白跑四分钟。
- 代价：多一个出站工具（§三，只发包名、首次问）；候选代占磁盘到会话结束；已知问题表要随版本维护（发版清单加一项：核对 `fixed_in`）。

## 修订：动手面、查资料、预算（2026-11-30）

维护者 2026-11-30 问「做完六期能否与 Claude Code / Codex 相当」后决定补三处缺口，三项选择均为维护者亲选：动手面「允许 Agent 提权安装」、查资料「白名单 + 模型自带搜索」、预算「默认预算翻倍」。**1.0 纪律：扩大修复能力，沿用本 ADR 的豁免（维护者 2026-11-28「全部都豁免」，2026-11-30「这些都按推荐」确认覆盖修订节），已登记 §1.8。**

### 九、动手面（§1）

现状：`run_command` 已能跑任意命令（ADR 0149 §七：macOS / Linux 沙盒内、每条弹卡；第②档沙盒外要单独点头；Windows 没有操作系统沙盒，直接弹第②档卡），`sudo` / `runas` / shell 在硬拦表。补三样：

1. **受管环境的源码包**：`install_packages` 遇到「没有适合这个 Python 的 wheel」（`check_package_availability` 的 `no_wheel_for_python`，或安装器 `--only-binary` 失败）时，可以**经一次卡片同意**改为允许该包的源码构建（`--no-binary <该包>` 只放这一个包，依赖仍只装 wheel）。只装进受管环境；超时上限另设（编译慢）；装完照常走自检：修复会话的装包是原地 `_pip_install`（不建新代、所以没有候选代可留），源码包装完后**再跑一次产品的 worker 自检**，不过就如实报（`source_build_selftest_failed`）并建议用快照回滚（第 9 期实现时核实，2026-11-30）；放行还要求本会话已同意过查包、且默认参数的 dry-run 确实装不上；一次只点名一个包。卡片写明「需要在你电脑上编译，可能要几分钟，可能失败」。
2. **按项目的运行环境变量**：项目设置新增 `run_environment`（`config.project_settings` 里与 `workdir` 同级；不叫 `environment`——那个键已表示「项目用哪个解释器环境」；`set` 键值 + `path_prepend` 目录列表；Windows 另有 `dll_dirs`，worker 启动时 `os.add_dll_directory`）。是 Tavotto 自己的设置（`tavotto` 档、弹卡、快照可回滚），对 safe worker 与 native 两条入口同源生效；**拒绝键**：`PYTHONHOME`、`PYTHONSTARTUP`、`PYTHONINSPECT`、`PYTHONIOENCODING`、`PYTHONWARNINGS`（后两个会干扰 worker 协议）、`LD_PRELOAD`、`LD_AUDIT`、`DYLD_*`、Tavotto 自己的 `TAVOTTO_*`、凭据形状的键名（同 ADR 0149 §三 键名后缀族）；`PYTHONPATH` 允许但卡片单独提示。新工具 `set_run_environment`。
3. **提权安装系统组件（维护者选「允许 Agent 提权安装」）**：**只认一份随版本内置的系统组件清单**（`resources/system_components.json`），不放开「管理员身份跑任意命令」——根 `AGENTS.md` 的安全底线不放松。每项写死：平台、官方来源（固定 HTTPS 地址 + 预期签名者 / SHA-256，或系统自带命令如 `xcode-select --install`、点名的 `brew` / `apt` 包）、提权方式（Windows UAC 经 `ShellExecuteEx runas` 启动**校验过签名的官方安装器**；macOS 走系统授权框；Linux 走 `pkexec` + 点名包）、装完怎么验（注册表键 / 文件 / 命令）。新工具 `install_system_component(id)`：`user_env` 档，**每次**弹醒目卡（组件名、来源、为什么要装、会弹系统授权框）；授权由操作系统弹窗完成，Tavotto 不接触密码、不存凭据；下载校验不过 / 签名者不符即拒绝。首批清单：Windows VC++ 2015–2022 运行库（x64）、macOS Xcode 命令行工具；其余按来信加。**清单外的系统组件**不提权，弹「请你来装」卡（官方链接或一条命令 + 为什么），用户点「装好了」后 Agent 复验。`run_command` 的硬拦表不变。

### 十、查资料（§2）

（2026-11-30 维护者「这些都按推荐」补定三条：①查询行里引号内的值一律换占位符，只有「找不到模块」类报错的模块名照发；②同意粒度是「要发的那一行变了就再问」，不是每会话只问一次；③应用内隐私句原文：「修复时若你同意，报错摘要（不含路径和用户名）会被发去公开网站查资料。」/ "During repair, if you agree, an error summary (without paths or user names) is sent to public websites to look things up."，逐字不改。）

1. **白名单检索 `search_fix_references(package, error_line)`**（`outward` 档）：只查固定几处——PyPI 项目页、该包在 PyPI 元数据里登记的 GitHub 仓库 issues 搜索、conda-forge feedstock、docs.python.org。**发出去的只有包名 + 一行报错摘要**：摘要由 Tavotto 从报错里抽（异常类型 + 消息），过诊断包同一套脱敏（路径、用户名、主机名、邮箱、密钥形状），再截到 200 字符；**模型不能自拟查询原文**。每会话第一次弹卡，卡上是将要发出的原文；结果只回标题、链接、摘要片段（有界）。配套只读 `read_reference(url)`：只许白名单域名、不跟随跨域重定向、HTTPS 经 `tlstrust`、正文有界并按 ADR 0149 §三 脱敏。
2. **模型自带搜索**：用户接入的提供方若支持服务端联网搜索（如 Claude 的 web_search、OpenAI 的 web_search），修复会话把它作为该提供方的服务端工具开放。`agent_runner` 各 wire 目前不认服务端工具，需按提供方逐个接入（能力表登记在 `AGENT_REGISTRY` / 提供方目录，不在调用点手写）。查询由模型自拟，Tavotto 无法逐字把关：每会话第一次弹卡说明「AI 可能把报错内容发去搜索」；修复会话的提示要求查询里不放路径与用户名。不支持的提供方只有白名单检索。
3. 隐私说明（应用内与官网）同步加一句：修复时若你同意，报错摘要会被发去公开网站或模型提供方的搜索查询。

### 十一、预算（§4）

修复会话默认预算翻倍：`max_turns` 40 → 80、`max_total_tokens` 600 000 → 1 200 000、`max_seconds` 1800 → 3600（`fixsession.FIX_LIMITS`；工具超时跟随）。到点仍照旧收尾、不追问。token 花的是用户自己的模型额度：连接 AI 卡片 / 设置里关于花费的说明若写了具体上限，同步改。

## 修订：R 环境（2026-11-30）

「用 R 运行」（ADR 0224，原生 ggplot2）真机实测里，新手最常卡在 R 环境而不是脚本本身：缺 ggplot2 / svglite / jsonlite、Homebrew 版 R 只能从源码编译（一次可达十分钟）、装包中断留下 `00LOCK`、Rscript 找不到或包库不可写。ADR 0224 已在「用 R 运行」的卡片与对话框上给了一键装包；本节让修复 Agent 也会处理这些情况，口径与本 ADR 和 ADR 0149 一致。**1.0 纪律：扩大修复能力，维护者 2026-11-30 裁决沿用本 ADR 的豁免（「豁免」），已登记 §1.8。**

### 十二、R 环境（缺口 5）

1. **入口与路由**：「用 R 运行」失败（会话卡片 / 对话框）的次按钮「让 AI 修复」开一次修复会话，上下文带 R 的稳定失败码（`r_packages_missing` / `r_package_missing` / `r_install_*` / `interpreter_not_executable` 等）、Rscript 路径、包库目录与 R 的报错原文（过 ADR 0149 §三 脱敏）。ADR 0148 的路由加一条：**原生 R 的环境类失败 → R 环境修复**；「转成 Matplotlib」仍是 R 脚本无法原生运行时的出口，两者不互相替代。
2. **工具**（叶子模块 `fixtools/rtools.py`，只导出 `R_TOOLS`，只依赖 `base` / `readscope`）：
   - `read_r_environment`（`observe` 档）：Rscript 路径与版本、`pkgType`、`.libPaths()`、必需包缺哪些、目标包库能否写、目标包库里有无我们中断留下的 `00LOCK` 标记、Cairo PDF 设备能否打开。只读；跑的是随版本发行的固定探测片段，不执行用户脚本。
   - `install_r_packages(packages)`（`user_env` 档）：复用 ADR 0224 的安装路径——包名过 CRAN 名白名单正则、以参数而非代码传给 R、装进用户自己的 R 包库（或「用 R 运行」选定的库目录），镜像按 `netregion.region_is_cn` 选（国内清华 CRAN，其余 cloud.r-project.org）。**每个修复会话第一次装时弹卡**（维护者 2026-11-30「可以」）——这是对 ADR 0149 `user_env` 档「每次问」的**维护者裁决的例外**，只适用于本工具：同意记在会话上下文里（与 `FixContext.package_check_approved` 同一做法，会话结束即失效），`run_tool` 的档位判断按这条例外放行同一会话里的后续安装。卡上写清两件事：会改动你的 R 包库、会把包名发给 CRAN 镜像；卡片外发文案按惯例由维护者当面确认原文。装前记快照：**只记本次新增的包**，回滚 = 卸掉这些；本次被升级的已有包不保证能回到旧版本（CRAN 默认装不到旧版），卡上和结果里如实说。超时上限与源码编译同 ADR 0224（30 分钟），超时后逐包核实而不是全算失败。连 CRAN 镜像是 R 进程自己出站，不经 Python 的 `tlstrust`；隐私说明（`docs/privacy.md`）要列出 CRAN 镜像与外发内容（只有包名），ADR 0224 已写的以它为准。
   - `clear_r_install_lock(library)`（`tavotto` 档，弹卡）：**只清 Tavotto 自己中断安装时记下标记的那个库**里的 `00LOCK` / `00LOCK-*`。标记存在 Tavotto 自己的数据目录（`config.data_dir()`），带库路径与时间；清之前再核对锁目录的修改时间已超过 10 分钟（没有正在进行的安装在写它）。没有标记、库不一致、锁还新一律拒绝——用户可能正在 RStudio 里装包。
   - `set_r_runtime(rscript, library)`（`tavotto` 档，弹卡，快照可回滚）：记住这个脚本用哪个 Rscript、哪个包库；改的是 Tavotto 自己的设置，不动用户环境。
   - `run_r_selftest`（`run` 档）：用当前设置实测加载必需包并打开 Cairo PDF 设备，结果形状同 `run_environment_selftest`。
3. **没装 R**：不提权安装 R。在 `resources/system_components.json` 加一个手动项（CRAN 官方下载页 + 一句为什么），走 §九-3 的「请你来装」卡；用户点「装好了」后 Agent 用 `read_r_environment` 复验（维护者 2026-11-30 选推荐）。清单的 `verify.kind` 是闭集，现有几种都核对不了 R：`which_any` 的名字正则只收小写（`Rscript` 过不了），Windows 装 R 默认不进 PATH，`command` 又要绝对路径。所以第 15 期给闭集加一种 `rscript`，复用 ADR 0224「用 R 运行」找 Rscript 的同一段逻辑（PATH、Windows 注册表与默认安装目录、macOS 框架路径），不另写一套。这一项的 id（`r_runtime`）不是源码构建缺的系统组件，不进 `sourcebuild.needs_system_component` 的闭集；`test_system_components` 只校验那个闭集是清单 id 的子集，多出这一项不冲突。
4. **已知问题表加 R 条目**（按稳定 `error_code` 匹配，随版本发）：Homebrew R 源码编译慢、macOS 缺 XQuartz 时 Cairo 打不开、系统包库不可写、安装中断后的 `00LOCK`、Windows 非 ASCII 用户名下的用户库路径。
5. **评测**：`scripts/eval/fix_compat` 的 environment 家族加 R 题（缺包 / 残留锁 / Rscript 无效），只用开发期故障注入。
6. **不变的边界**：不执行模型拟的 R 代码——Tavotto 只跑随版本发行的固定探测 / 自检 / 安装片段（参数以数据传入），用户脚本只在用户发起的运行里跑；不写系统库；不提权；包名只认白名单正则；出站只有包名到 CRAN 镜像。
7. **第 13 期落地时定下的细节**（2026-12-02）：
   - **R 修复会话是一种会话**，不是在 Python 修复会话里多两个工具：`POST /api/ai/fix/r` 起的会话 `FixContext.r_runtime` 非空，只给 `R_SESSION_TOOLS`（读报告 / 读文件 / 两个 R 工具 / 问与报），Python 的试运行、装包、换环境、跑命令一律不给（它们会拿 Python 跑 `.R` 或改 Python 环境）；Python 修复会话也看不到 R 工具。内置循环与 CLI 经 MCP 同口径（`fixtools.tools_for`）。R 修复会话不开服务端联网搜索。
   - **修好的判据**：`finish(fixed)` 只认最后一次改动之后通过的 `run_r_selftest`；修好后界面按原启动参数重新运行那条 R 会话。
   - **`run_r_selftest` 的结果形状**：与 `run_environment_selftest` 不同——R 这一侧只有「逐包加载」与「Cairo PDF 能否打开」两件事，结果是 `passed` + 失败的包（带 R 的原话）+ `cairo_pdf`，不套 Python 自检的账本形状。
   - **入口**：只在 R 环境类失败（`nativeggplot_setup.R_ENVIRONMENT_FAILURES`，与界面严格同源）的会话卡上给「让 AI 修复」，放第二行作次按钮（维护者 2026-12-02 选）；脚本自己的问题不给。「用 R 运行」对话框里起不来 R（还没有会话卡）的入口留到第 15 期与「请你来装」R 一起做。
   - **第 13 期只看、只自检**：动手的三件（装包、记住 Rscript 与包库、清锁）随第 14、15 期加入，提示词同步加。
8. **第 14 期落地时定下的细节**（2026-12-02）：
   - **两张卡的原文**经维护者当面确认（2026-12-02「可以」）：装包卡「AI 需要向你的 R 包库安装以下 R 包，是否允许？」，详情列将要安装的包、安装位置、只发包名给 CRAN 镜像、撤销的边界、本次修复不再询问；记住 R 的卡「以后运行这个脚本时，改用下面的 Rscript 和 R 包库，是否允许？」，详情列两条路径与「只修改 Tavotto 的设置，不改动你的 R，可以撤销」。标题与正文由前端按语言出（`template: r_install / r_runtime`），后端英文 `summary` 只是兜底。
   - **记住在哪**：项目设置的 `r_runtime` 键（`engine/rruntime.py`），按脚本的项目相对路径存 `{rscript, library?}`；进修复快照的设置键，回滚精确恢复。只用来**预填**：对话框打开时经 `GET /api/native/ggplot2/runtime` 填出来（路径已失效的不给），用户看得见、改得了、清空了就是 R 默认；启动端点不替请求补值（补了的话，清空后又被填回去，记住的 R 不在了也卡住）。修复会话结束（不论结局）状态里带改过的 `r_runtime`，界面据此改写那张卡记的启动参数，修好了再按它重跑。
   - **装包的快照**：装前记目标包库的条目名，装完把**这次**新进库的条目名（含依赖）记回同一份快照；回滚只删这些名字里「快照里没有、真目录、带 DESCRIPTION、名字合 CRAN 规则」的条目，用户其间在 RStudio 里往同一个库装的包不碰。回到更早的快照时，本会话之后每次装包记下的都撤掉（按快照时刻比先后）。被升级的已有包在结果里列出旧 → 新版本，回滚不还原。装进哪个库在弹卡之前就问清（选了包库就是它，否则 R 的 `R_LIBS_USER`）；问不出来回 `r_library_unknown`，不弹卡。
   - **自检名单**：`run_r_selftest` 加载的包 = 三个必需包 + 这次失败点名缺的包 + 本会话真装上的包（没装上的不进，拼错的包名会让之后每次自检都失败），否则装了 patchwork 却不验，`finish(fixed)` 的判据是空的。
   - **时间上限**：经 CLI / MCP 时一次工具调用要容得下卡片等待 + 找库 + 30 分钟装包 + 超时后逐包核实（`fixsession.R_INSTALL_BUDGET_S`），`CLI_TOOL_TIMEOUT_S` 与 `fixmcp.CALL_TIMEOUT` 随之放宽，关系由 `tests/test_fixtools_source_build.py` 钉。
   - R 修复会话加开 `rollback`；清锁仍留第 15 期（提示词让模型在锁是 Tavotto 自己留下时再装一次，`install_packages` 会先清）——第 15 期已加 `clear_r_install_lock`，见 §十二-9。
   - 隐私说明补上 CRAN 镜像一段（「用 R 运行」的缺包卡上线时漏写了），原文经维护者确认（2026-12-02「能用」）；两张卡的拒绝按钮沿用修复卡现有的「取消」（维护者同日定）。

9. **第 15 期落地时定下的细节**（2026-12-03）：
   - **找 Rscript 只有一份**：§十二-3 说「复用 ADR 0224 找 Rscript 的同一段逻辑」，落地时发现「用 R 运行」原先只查 PATH（`shutil.which`），没有注册表 / 默认目录 / 框架路径。于是新建叶子模块 `engine/rlocate.py`（纯标准库、不起子进程）：先 PATH，再 Windows 注册表 `SOFTWARE\R-core\R`（与 `R64`）的 `InstallPath`、`%ProgramFiles%\R\R-*` 与 `%LOCALAPPDATA%\Programs\R\R-*`（版本高的优先），macOS 的 CRAN `R.framework` 与 Homebrew 的 `/opt/homebrew/bin`、`/usr/local/bin`（从访达启动拿不到 shell 的 PATH），Linux 的 `/usr/bin`、`/usr/local/bin`。`nativeggplot.resolve_rscript(None)`（用户没填 Rscript 时的默认 R：运行、找图、装包三处）与清单 `verify.kind = "rscript"` 都调它，所以「装好了」复验通过，运行就一定找得到同一个 R。这改变了 ADR 0224「用 R 运行」的默认 R：不在 PATH 上的 R 现在也能直接用。
   - **「请你来装」R**：清单加 `r_runtime`（三平台、`manual`，链接 `https://cran.r-project.org/`），卡片原文 2026-12-03 拿给维护者确认。`ask_user_to_install` 进 `R_SESSION_TOOLS`（`install_system_component` 不进）；按会话分：R 修复会话只认 `r_runtime`，Python 修复会话不认它（都回 `unknown_component`，不弹卡）。装好后结果带 `rscript_found`（主目录写法），会话里定的若是别处一个失效的路径，模型用它 `set_r_runtime`。
   - **`clear_r_install_lock(library)`**（`tavotto` 档，每次弹卡 `template: r_lock`，原文同日拿给维护者确认）：四道关都过才删——中断标记（`nativeggplot_setup.interrupted_library`）在、标记的库 = 参数的库 = 这个脚本此刻的目标库（`_install_target`）、每把锁**整棵树**里最新的修改时间（顶层目录的时间在深处写文件时不变；走超过 5 万个条目说不清，按「还新」拒绝）都超过 10 分钟；卡片等待之后删之前再核一次。只删包库直属的 `00LOCK` / `00LOCK-*` 真目录，不跟符号链接；删完忘掉标记。删了回不去，不打快照、结果不提回滚；`mutated`，作废之前的自检通过。新错误码 `r_lock_not_ours` / `r_lock_recent` / `r_lock_not_removed`。被取消（停止修复）的安装与超时一样记中断标记（第 14 期 `_run` 的 cancel 路径返回 None，走同一处）。装包前清锁与这个工具共用 `install_locks` / `remove_install_locks`。
   - **修订（ADR 0239 D4-2，维护者 2026-12-13 裁决 3）：三张许可卡合成一张「修复计划」**。同一次修复要做装包 / 改运行时 / 删锁中的两三件时，模型调一次 `propose_fix(r_plan={packages, runtime, clear_locks})`（不新增工具名）：每一项先过各自工具弹卡之前的全部校验（包名白名单、`resolve_rscript`、包库存在、锁的归属与静置），过不了的项不上卡；卡 `template: r_plan`，三项分行列出，CRAN 镜像只发包名与删锁不可撤销两句沿用 `r_install` / `r_lock` 的已批原文。批准范围逐项记在 `FixContext.r_plan_grant`，三个工具执行时各自逐项核对并取走（装包：包 ⊆ 卡上的包、目标库同一个；运行时：Rscript 与包库完全相同；删锁：同一个包库、现有锁名 ⊆ 卡上列出的名字），核不上就落回原来的单项卡；四道关与卡后再核静置照旧。计划批准**不**置 `r_install_approved`，卡上没列的包后续仍要问。单项修复不走计划，三张单项卡原样保留。
   - **对话框入口**：「用 R 运行」对话框里起不来 R / 包库有问题 / 装包失败（失败码在 `R_ENV_FAILURES`，与会话卡同一张，挪到 `web/src/components/RFix.tsx`）时，报错那一行末尾给「让 AI 修复」（沿用会话卡按钮的文字，不撑大对话框）；修复过程在对话框里显示（与会话卡同一个 `RFixBody`）。结束时修好没有与 AI 记住的 Rscript / 包库交回对话框（`aiFixStore.rDialogResults`）：写回表单，修好了回到表单按新值接着运行。对话框关掉时修复还在跑就停下。
   - 提示词：清锁那一条改为「`install_locks_left_by_tavotto` 为真时 `clear_r_install_lock` 再装」，没装 R 那一条改为 `ask_user_to_install` + `read_r_environment`。
10. **第 16 期落地时定下的细节**（2026-12-03）：
   - **R 条目靠「码 + R 事实」区分**：§十二-4 的五种情形里，锁、包库不可写、Windows 非 ASCII 路径都报 `r_install_failed`，只靠码分不开；缺 Cairo 在「用 R 运行」里根本没有稳定失败码（R 适配器只 `stop` 一句英文，界面也因此不给「让 AI 修复」，记作后续）。于是 §二 的 `match` 加一个键 `r_fact`，取闭集 `knownissues.R_FACTS`：`source_packages`（`pkgType` 为 source）、`cairo_unavailable`、`library_not_writable`、`install_locks`、`library_path_non_ascii`。事实只从随版本发行的探测片段的标签（`read_r_environment` / `run_r_selftest`）与 Python 这边直接看目标包库（装包失败时：可写、锁、路径）得来，**不按 R 的报错原文**。§二「每条 `match` 至少有 `error_code`」放宽为「至少有 `error_code` 或 `r_fact`」——只有缺 Cairo 这一条没有码；没写 `r_fact` 的条目照旧必须有码，带 `r_fact` 的条目在调用方没给事实时不命中（与 `selftest_stage` 同理）。
   - **挂在哪**：`read_r_environment`、没通过的 `run_r_selftest`（码取这次修复起头的失败码，即 `read_run_report` 的码）、`install_r_packages` 失败（码取这次装包的失败码；「只能源码装」沿用最近一次探测记在会话上的事实 `FixContext.r_facts`，其余现看包库）。命中放在结果最前。`read_run_report` 只有码、没有 R 事实，所以带 `r_fact` 的条目在那里不命中。
   - **五条**（顺序即优先级，同时命中取第一条）：`r-install-lock-left`（`r_install_failed` + `install_locks`）、`r-windows-non-ascii-library`（`r_install_failed` + `library_path_non_ascii`，windows）、`r-library-not-writable`（`r_install_failed` + `library_not_writable`）、`r-source-build-slow`（`r_install_timeout` + `source_packages`，macos）、`r-cairo-needs-xquartz`（`cairo_unavailable`，macos）。都不是 Tavotto 的缺陷，不写 `fixed_in` / `versions`；`workaround.tools` 只用 R 修复会话有的工具。R 修复会话的提示词改为：`known_issue` 带 `fixed_in` 是 Tavotto 已修的缺陷，不带是这套 R 的已知情形，按 `summary` 一句话告诉用户、照 `workaround` 做，不为它写反馈说明。
   - **评测 R 题**：见 `scripts/eval/fix_compat/README.md` 环境故障家族；只用开发期故障注入，要本机有 R（`rlocate.find_rscript()` 为空就跳过），只跑 baseline 与 A 组。
11. **缺 Cairo 的稳定失败码**（2026-12-03，§十二-10 记的后续）：`ggplot_bridge.R` 在运行前的 Cairo PDF 设备检查里，适配器打不开设备（`capabilities("cairo")` 为假，或 `cairo_pdf` 打开失败）时改发 `r_cairo_unavailable`（R 的原话留在 message），进 `nativesession.R_SCRIPT_ERROR_PARAMS` 与 `nativeggplot_setup.R_ENVIRONMENT_FAILURES`（界面 `R_ENV_FAILURES` 严格同源），所以会话卡与对话框都给「让 AI 修复」。界面那句原文经维护者确认。修复会话里 `read_r_environment` / `run_r_selftest` 照旧按 `cairo_unavailable` 事实认出 `r-cairo-needs-xquartz`。

### 修订分期

| 期 | 内容 | 风险档 |
|---|---|---|
| 7 | §十一 预算翻倍 | normal |
| 8 | §九-2 按项目运行环境变量 | high |
| 9 | §九-1 源码包 | high |
| 10 | §十-1 白名单检索 + `read_reference` + 隐私说明 | high（出站） |
| 11 | §十-2 模型自带搜索（逐提供方） | high |
| 12 | §九-3 系统组件清单 + `install_system_component` + 「请你来装」卡 | high（提权；Windows Lab 真机验） |
| 13 | §十二-2 `read_r_environment` + `run_r_selftest` + §十二-1 入口与路由（依赖的 ADR 0224 已随 #2067 合入） | high |
| 14 | §十二-2 `install_r_packages` + `set_r_runtime` | high（改用户 R 库、出站包名） |
| 15 | §十二-2 `clear_r_install_lock` + §十二-3 「请你来装」R 手动项与 `rscript` 复验种类 | high |
| 16 | §十二-4 已知问题 R 条目 + §十二-5 评测 R 题 | normal |

## 修订：第二轮改进（2026-12-02）

起因：2026-12-01 修复评测（`scripts/eval/fix_compat` 第五轮，#2477）——同一型号 `gpt-6.1-terra` 下，内置修复在脚本兼容题 8/8、Codex CLI + Tavotto MCP 1/8；环境题内置修复先 0/9（§九-1 把可选数组 `[]` 判成参数错误 → `tool_error_loop`，#2476 修）、修后 5/9，Codex 的环境题「成功」全是同名空模块盖包。维护者 2026-12-02「把这些问题全部都开始做，1 到 7 我都同意做」，并定：§十三-6、§十三-7 沿用本 ADR 的 1.0 豁免；§十三-7 并入现有匿名统计；弱模型轮用 DeepSeek。

### 十三、第二轮

1. **可选参数传空值按没传**：修复工具分派处（`fixtools.run_tool` 一处）先把 schema 里**非必填**、值为 `null` / 空串 / `[]` / `{}` 的键去掉再交给工具；必填键不动（空的必填值仍由工具自己报错）。审计仍记模型原样发来的参数摘要。各家模型给可选参数填空值的习惯不同，这一条一次堵住一整类 `bad_arguments`。
2. **刚装的包导入失败 → 提示钉更旧的版本**：本会话 `install_packages` 装上 / 升级了某包，之后导入它失败（不是「找不到模块」），工具结果附一条提示（提示表里有稳定 id）：最新版可能是坏的，先 `check_package_availability` 看版本，再以上界（`name<最新版`）重装、试运行，不行就回滚。不建议源码构建。
3. **工具连续报错先拉一把再停**：`tool_error_loop` 的条件第一次满足时不收尾，给模型注入一条纠正提示（重复的错误码 + 那条工具最后一次的报错原文，只用已脱敏的工具结果文本），让它换做法；计数清零。同一会话第二次满足才按 `tool_error_loop` 收尾。审计记一行（只有码）。仍受 `FIX_LIMITS` 约束。
4. **评测题库**：环境题脚本改为真调用故障包里的函数；判分新增一条——项目里新出现与故障包同名的模块 / 包（`<import>.py` / `<import>/`）记 `shadowed_package`，不算修好（盖包不是修环境）。「只有源码包」题做不出：本地 find-links 不是索引，§九-1 的放行查不到索引事实，评测里只能判 `source_build_unavailable`，如实记在 README。
5. **弱模型轮**：内置连接 `deepseek/deepseek-flash`，每题 ≥3 次，记 token（内置循环若能拿到用量就写进结果）。
6. **外部 AI 也能把修法存进项目**（1.0 豁免）：Tavotto MCP（`codex-plugin/mcp/tavotto_mcp`）加一对工具，与界面「运行参数」框、修复工具 `set_run_arguments` / `set_run_environment` **同一份项目设置**（`runconfig` / `runenv`）：
   - `tavotto_run_settings_plan(project_path, script, argv?, env_set?, env_clear?)`：只读，回「现在 → 将要」的对照与 `echo_digest`；参数校验与修复工具同一套（`runconfig.validate_argv`、`runenv.clean`），危险变量名同样拒绝。
   - `tavotto_run_settings_apply(project_path, echo_digest)`：照计划写入，回 `undo_token`；`tavotto_run_settings_undo(undo_token)` 恢复写入前的值。用户把运行参数标成敏感的脚本一律拒绝（`run_arguments_sensitive`），与修复工具同口径。
   - 同意由 AI 编辑器自己的工具审批承担（MCP 工具调用本来就逐次经宿主批准）；plan → apply 两步让 agent 有机会先把对照给用户看。Tavotto 界面里这些设置照常显示、可改可清。
   - `tavotto_open_figure` 的 `argv` 仍只作用于那一次会话；工具说明里点名「要让以后每次运行都带上，用 `tavotto_run_settings_*`」。启动脚本 / 改入口照旧走项目登记表（`tavotto_registry.json`），本条不新增。
   - **标准输入**（2026-12-02 第六轮评测后补，维护者同日「就按你的建议把这些做完」）：`tavotto_run_settings_plan` 加 `stdin_text`（UTF-8 ≤ 4096 字节、不含 NUL；`""` = 清除）。产品里没有运行配置的 stdin 字段，内置修复靠 `write_launcher` 写启动脚本替换 `input`——这里复用同一个 `launchscript.write / read / remove`，写一段带标记 `# tavotto:run-settings stdin v1` 的固定胶水（答案以 `repr` 存、读回 `ast.literal_eval`，不拼代码）；没有标记的启动脚本（用户或修复工具写的）一律不覆盖，回 `launcher_foreign`。同一套 digest / undo / 敏感参数规则。`tavotto_open_figure` 结局为缺参数 / 要键盘输入 / 缺环境变量时，下一步直接指向 `tavotto_run_settings_plan`，并写明「不要写替身脚本：Tavotto 判的是原脚本」。
7. **修复会话统计上传**（1.0 豁免；并入现有匿名统计）：只对已同意匿名统计的用户，修复会话结束时发一条 `ai_fix_session` 事件，属性只有闭集枚举与有界整数——结局（`fixed` / `not_fixed` / `failed` / `cancelled` / `convert`）与收尾原因码、步数、每个工具的调用次数与结果码计数（工具名取 `fixtools.REGISTRY` 闭集，结果码取各工具的稳定错误码闭集，闭集外的一律记 `other`）、是否触发 §十三-3 的纠正提示、连接的提供方（`ai_catalog` 厂商 id 闭集，自填接口记 `custom`）。**修复经验**（维护者 2026-12-02 选 A）：问题类型（失败形状码，与本机修复记忆 `fixmemory` 同一闭集）、修好的做法（同一闭集的 `kind`）、试运行次数与回滚次数；出问题的包**只有在随版本发布的公开包名单里**才带包名与受控版本串（PEP 440 形、有界长度），名单外一律记 `other`、不带版本——私有包的名字发不出去。**没有**文件名、路径、脚本、报错原文、模型或用户写的任何文字、会话 id。`telemetry.CONSENT_VERSION` +1：已保存的同意当场失效、界面重新征求一次。应用内匿名统计说明、`docs/privacy.md`、官网技术页各补一句，维护者 2026-12-02 认可原文、逐字不改：「用过 AI 修复时，另发一条修复记录：遇到的是哪类问题、用了哪些修复工具及各自是否成功和出错代码、最后用哪种做法修好、共几步、连的是哪家模型；出问题的若是常见公开软件包，还会带上包名和版本号。不含文件名、路径、脚本、报错原文或你和 AI 写的任何文字。」/ "If you use AI repair, one repair record is also sent: what kind of problem it was, which repair tools were used and whether each succeeded and its error code, which approach fixed it, how many steps, and which AI provider was connected; if the problem was in a well-known public package, its name and version are included too. Never file names, paths, scripts, error text, or anything you or the AI wrote."

### 第二轮分期

| 期 | 内容 | 风险档 |
|---|---|---|
| 17 | §十三-1 可选参数空值 | normal |
| 18 | §十三-2 钉旧版本提示 | normal |
| 19 | §十三-3 报错先拉一把 | normal |
| 20 | §十三-4/5 评测题库与弱模型轮 | normal |
| 21 | §十三-6 MCP 运行设置三件套 | high（外部 agent 写项目设置） |
| 22 | §十三-7 修复会话统计 + 同意书版本 + 隐私说明 | high（出站、同意书） |
