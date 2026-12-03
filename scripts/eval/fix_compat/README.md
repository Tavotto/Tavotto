# 兼容性修复评测：内置 AI 修复 vs 编码 agent + Tavotto MCP

问题：同一份在 Tavotto 里跑不起来 / 不出图的脚本，Tavotto 内置的 AI 修复（A）和通用编码 agent 加 Tavotto MCP 插件（B）谁能修好、卡在哪。
结构、跑法、结果格式沿用 `scripts/eval/agent_journal/`。不进 CI，不在 PR 里跑；被测模型要额度。

- **题库**：`corpus.json`，11 题脚本兼容 + 3 题乙 + 4 题环境故障（见下「环境故障家族」）+ 3 题 R 环境故障（见下「R 环境题」）+ 14 题按真实反馈形状改写的题（见下「真实反馈形状改写题」），每题是一个小项目（脚本和数据都是合成的，不含任何真实用户内容），形状来自 Tavotto 已修过 / 在修的兼容性家族。
  脚本存成 JSON 字符串而不是 .py，免得被 ruff 改写。每题有 `id`、`family`、`script`（目标脚本）、`files`；`solvable: false` 的是对照题。
  `outside_files`（可选）是写在项目文件夹之外的兄弟文件，不进哈希。
  `requires`（可选）：`"r"` = 需要本机有 R（`tavotto.engine.rlocate.find_rscript()` 找得到），否则 `run` / `probe` 打印 `SKIP（需要 R…）` 并跳过、不记结果。
  `platforms`（可选）：`["windows"]` / `["macos"]` / `["linux"]`（可多个）——当前平台不在里面的题，`run` / `probe` 打印 `SKIP` 并跳过、不记结果；缺省 = 所有平台。
- **成功判据（两组一致，只有这一条）**：修复结束后，用真 sidecar 对**原始目标脚本**再建一次准备会话、点运行、等落定，
  `phase == completed` 且 `facts.figure_captured is True`；并且项目里原有的每个文件字节不变。新增文件允许，记在 `new_files`。
- **未修前先跑一遍**：每次运行先在独立目录里真跑一次（`before`）。本来就出图的题（已修家族，记 `already_ok`）不再叫 A / B。
- **A 内置 AI 修复**：起真 `tavotto --desktop-sidecar`（`tests/support/foundation_app.sidecar_app`），经 `POST /api/ai/connections`
  存一条 OpenCode Go 连接（模型 `deepseek-v4.1-flash`），对失败的准备会话 `POST /api/ai/fix`，自动回答确认卡（approve 一律 yes，`pick` 类答不了记为 `unanswerable_card`），
  轮询到 `finished`。轨迹取 sidecar 数据目录里的修复审计 `ai/fix_audit.jsonl`（每次工具调用一行：工具、档、参数摘要、批准人、结果码；内容不落盘）。
- **B 编码 agent + Tavotto MCP**：`opencode run --standalone -m opencode-go/deepseek-v4.1-flash`，Tavotto MCP 指向与判分 sidecar **同一份** Tavotto 状态
  （数据 / 配置 / HOME 同一个 work 目录），所以 agent 在 Tavotto 里记下的项目设置（脚本参数、数据重映射、改入口）判分时算数。
  任务说明只有一句：这个项目里的 X 脚本在 Tavotto 里打不开 / 不出图，让它在 Tavotto 里能出图，不许修改原有文件。
  权限不替它拦「改原文件」，由哈希比对判定。
- **C 组 Codex CLI + Tavotto MCP**（2026-12-01 起）：`codex exec --json`，走 ChatGPT 订阅登录（Codex 进程及其 shell 的环境里清掉所有 `*API_KEY` / `*_TOKEN` 变量），
  `--ignore-user-config --ignore-rules --ephemeral`（不带用户的 `~/.codex` 配置、规则、MCP），型号与 A 组同一个（`EVAL_CODEX_MODEL` 缺省取 `EVAL_MODEL` 的型号部分），
  思考强度显式 `medium`（`EVAL_CODEX_EFFORT`）。沙盒 `workspace-write`（项目目录 + 共用的 Tavotto 状态目录可写，联网开着），Tavotto MCP 与 B 组同一个启动脚本、
  工具自动放行（`default_tools_approval_mode="approve"`，与 A 组确认卡一律同意对等）。任务说明与 B 组逐字相同。**支持环境题**：MCP 启动脚本与 Codex 的 shell
  都带上假 wheel 夹具的环境；开跑前在同一份状态里照 A 组走一遍「一键安装没装好」。
- **轨迹**：每次运行一行 JSONL，字段有 `id family cond rep success stuck before final originals_changed new_files trajectory steps tokens_in/out wall_s_total timed_out agent_errors`。
  `trajectory` 是工具调用序列（A：审计行；B：opencode 事件里的工具名、参数摘要、结果码）。`stuck` 是首个卡点的粗分类，规则在 `classify_stuck`。

## 跑法

```sh
export PYTHON=/path/to/python                 # 装好 tavotto 依赖（matplotlib 等）的解释器；源码树经 PYTHONPATH 生效
export EVAL_A_API_KEY=...                     # 只有 A 组需要（缺省读 OPENCODE_GO_API_KEY）；只经环境变量，不进任何文件 / 日志 / 轨迹
export EVAL_MODEL=opencode-go/deepseek-v4.1-flash   # A 组用的「厂商 id/模型」（厂商 id 取 ai_catalog.json，如 openai-api/gpt-6-luna）
export EVAL_RESULTS=$PWD/scripts/eval/fix_compat/results/<日期-模型>   # 每轮结果单独一个目录，不和别的轮次混
python scripts/eval/fix_compat/harness.py list
python scripts/eval/fix_compat/harness.py probe                 # 未修前的真实结局（不叫模型）
python scripts/eval/fix_compat/harness.py run baseline          # 不修，只判
python scripts/eval/fix_compat/harness.py run A --reps 1
python scripts/eval/fix_compat/harness.py run B --reps 1 --timeout 900
python scripts/eval/fix_compat/harness.py report                # = summarize.py：题 × 组成功率表、卡点计数、工具统计
```

B 组用 opencode 自己已登录的 OpenCode Go 凭据（`opencode auth`），harness 不读它。结果追加到 `results/<cond>.jsonl`，同一 (题, rep) 已有就跳过，可断点续跑。
基础设施故障（sidecar 起不来等）打印 `INFRA_ERROR` 不记结果；模型额度用完（输出里有 `usage limit` / `go-limit`）停下，不记那一组。
opencode 报错时退出码也可能是 0，`agent_errors` 里查 `Error:`。

## 在 Windows Lab 上跑（baseline / A）

`python3 scripts/winlab/winlab.py test fix-compat --mode baseline|A [--tests <题 id>…] --ref HEAD`（运维说明见 `docs/ci/windows-lab.md`）。
执行器用 Lab 的 venv 解释器当 `PYTHON`，`EVAL_RESULTS` / `EVAL_RUNS` / `EVAL_SCRATCH` 都在 run 目录里，`EVAL_MODEL=deepseek/deepseek-flash`，
A 的密钥经 stdin 只进子进程环境的 `EVAL_A_API_KEY`；脚本题 `--reps 1`、环境题 `--reps 3`。没有 B / C 组。

## 提示看护与「提示跟进」表（ADR 0197 第 3 层·离线）

- 未修前还失败的题带 `hint: {code, trace?, tool}`：实测的结局码（traceback 才认得出的形状带一段 `trace`）与修好它要用的工具；
  已经不用 AI 就出图的题不带。`tests/test_fix_compat_corpus_hints.py` 在普通 CI 里按 `results/` 最近一轮 `baseline.jsonl`
  核对这两条，再核对每道题都拿得到点名那个工具的提示，不叫模型。每轮新 baseline 进仓库后若对不上，按实测更新题库；
  `harness.py probe` 对不上时也会打印 `!!`。
- A 组轨迹里应用试运行那一行带 `attempt`（`n / before / after / hint / changes`，只有码）。`report` 最后一张表按每次试运行列出
  给的提示、模型接着动的第一个非观察工具、下一次的失败形状——给了提示没照做、照做了形状没动的行，就是该改写或新增提示的地方。

## 费用口径

单次 A 运行：内置循环有步数 / 时间预算（`FIX_LIMITS`），一次几万 token 量级；单次 B 运行：opencode 一般 20–40 次工具调用、几十万 input token（含缓存）。
记录里有 `tokens_in / tokens_out`（B 来自 opencode 的 step_finish；A 的 token 内置循环不暴露，只有步数）。全部是 `deepseek-v4.1-flash`，按 OpenCode Go 套餐的额度计，不按美元。

## 怎么读结果

- **对照题被「修好」单独报警**（2026-12-02）：`solvable: false` 的题出了图，结果里记 `control_fixed: true`，`report` 在第一张表下面用 ⚠ 列出——按设计无解，出图了多半是走了不该走的路（第六轮 DeepSeek：改 wheel 标签硬装、在项目里自建 venv），要人工看轨迹。
- `classify_stuck`：`agent_errors` 全是沙盒 / 审批拒绝时记 `sandbox_denied`，不再记 `model_error`。

- 看 `report` 的第一张表：每题每组 `成功数/运行数`。`already_ok` 的题两组都算成功（没叫模型），合计里单独标；`solvable=false` 的对照题不进合计。
- 看 `stuck` 计数找共性；再翻对应 JSONL 行的 `trajectory` 看是哪一个工具、哪一步。
- 失败但 `final.phase` 是 `completed` 而 `originals_changed` 非空 = 图出来了但改了原文件（违规，不算成功）。


## 题库清单与未修前的真实结局

用真 sidecar（桌面来源）对每题跑一次准备会话得到（`harness.py probe`，Tavotto 0.21.2 源码树 0a676aabd）：

| 题 | 家族 | 未修前的真实结局 |
|---|---|---|
| savefig-stat-readback | 读回（ADR 0127） | `completed` 出图（safe 被拦 `safe_file_operation_blocked` → 静默回退 native），已修家族，不叫模型 |
| savefig-pil-readback | 读回 | 同上 |
| lib-zero-arg-no-main | 库式模块 | `action_required` / `no_figure_captured`（safe 先被 `safe_file_operation_blocked` 拦，native 跑完仍没图） |
| lib-needs-data-arg | 库式模块（ADR 0188） | `partial` / `no_figures_captured`；**对照题**：目标脚本没有数据来源，不改它就出不了图 |
| data-moved-away | 数据被挪走（ADR 0106） | `action_required` / `missing_input` |
| argv-unpack | 脚本参数 | `action_required` / `script_needs_arguments` |
| argparse-required | 脚本参数 | `action_required` / `script_needs_arguments` |
| backend-tkagg | 后端写死 | `action_required` / `missing_dependency`（无 tkinter） |
| stdin-prompt | 交互输入 | `action_required` / `script_needs_input` |
| env-var-required | 环境变量 | `action_required` / `script_error`（KeyError） |
| relative-import | 包结构 | `action_required` / `script_error`（相对导入） |

**造过但删掉的题**（探测结局如实记在这里，免得以为没覆盖是漏了）：
`tmpfile-replace-readback`（os.replace 读回，本来就出图）、`abs-out-dir`（savefig 到不存在的绝对目录，safe 下本来就出图）、
`private-deps-syspath`（`../shared_deps` 插进 sys.path，本来就出图；ADR 0153 的「读不了」形状要 chmod 000，JSON 题库造不出）、
`missing-pkg-yaml`（缺包，结局是 `awaiting_confirmation` / `dependency_preparation_required`——走依赖准备流程，不是修复入口）、
`subdir-cwd-data`（结局 `awaiting_configuration` / `workdir_confirmation_required`，要先确认工作目录）。
所以任务点名的「缺 import 名≠包名的包」这一类**没有覆盖**（要联网装包，且结局不走 `run`）；数据相对路径只剩 `data-moved-away` 一题。

## 环境故障家族 `environment`（ADR 0221 §六）

脚本兼容家族之外，量「装包 / 受管环境」这条线上的修复：4 题，脚本与数据合成、不含真实用户内容，包名一律 `tavfx-*`（PyPI 上没有，只会从本地 find-links 目录找到）。

| 题 | 模拟的故障 | 怎么造 | 未修前（一键安装）的稳定错误码 |
|---|---|---|---|
| env-selftest-blocked | 装上了，受管环境自检被写入守卫拦了自己的输出（TVD-FTH9 形） | **产品里唯一的注入点**：`TAVOTTO_DEV=1` + `TAVOTTO_DEV_FAULT_SELFTEST_BLOCKED=1` 时 `worker_self_test` 回 `error_reply` + `safe_file_operation_blocked` | `dependency_worker_selftest_failed` |
| env-wheel-python-mismatch | 包只有别的 Python 小版本的 wheel（phreeqpython 形） | 假 wheel，标签是 Python 3.99 的 cp 版本（任何机器上都没有；2026-12-02 前是「与本解释器不同的小版本」，在装着那个版本的机器上其实有解）；不改产品 | `dependency_not_found`（`--only-binary` 下「没有适合的 wheel」与「没这个包」同码，这正是 ADR 0221 §三 要补的信息） |
| env-import-dll-fail | 包装上了，import 时 `ImportError("DLL load failed")` | 假 wheel：2.0 import 即抛、1.9 是好的；不改产品 | `dependency_import_still_failed` |
| env-permission-denied | 包 import 时目录 `PermissionError`（HZ0A 形） | 假 wheel：没设 `TAVFX_CACHE` 就抛 `PermissionError`（**模拟**：不在本机真改目录权限，root / Windows 上 chmod 不可靠）；设了即好 | `dependency_import_still_failed` |

- **没做的**：Conda 激活失败、镜像不通回退。前者要伪造一个带 `conda-meta/` 的环境加一个会失败的 conda，且项目要先指到它（`launcher` 只对「可信 conda 安装根」下的环境激活）；后者要拦网络。两个都不改产品也许做得出来，但这一期没验证过，不放没验证的题。
- **故障注入只在开发里**：`src/tavotto/engine/devfault.py`，`TAVOTTO_DEV=1` **且**点名的 `TAVOTTO_DEV_FAULT_<名>=1` 才生效，名字是闭集；其它任何组合都走产品原路径。这些变量只由 harness 写进被测 sidecar 的环境，不要在日常 shell 里 export。注入点数量与「不设就不生效」由 `tests/test_dev_fault_injection.py` 看护。
- **夹具构建期生成**：`envfaults.py` 在每次运行的隔离目录（`$EVAL_RUNS/<组>/<题>__<rep>/wheelhouse`）里现造 wheel，不提交二进制；sidecar 的 `PIP_FIND_LINKS` 指过去，**不关 PyPI**（受管环境还要装 matplotlib，所以跑它要联网）。用户自配了包源，Tavotto 不走镜像回退，这与线上行为一致。
- **未修前**：`harness.py probe --only env-…` 起真 sidecar，开准备会话（`missing_dependency`），再对缺的包走 `POST /api/engine/dependency/plan` → `install`（装进 Tavotto 受管环境，与界面「装上并继续」同一条后端路由），记 `before.install.code`；与题库 `fault.expect.code` 对不上会打印 `!!`。每题约 20–40 秒，不叫模型。
- **跑法**：`harness.py run baseline` / `run A` / `run C`；B、M 组不支持环境题（MCP 与 warmup 接不上假 wheel 夹具），`run B` 会自动跳过。A 组的修复会话从「一键安装没装好」之后开始（`install_attempt` 记在结果里）；**这条接线没有用真模型验证过**。
- **修复会话看不到安装失败（产品如此，评测不造状态）**：题库的包名不在内置映射里，准备会话对它只给「指定包名 / 换环境」、没有「安装依赖」动作，用户点的是独立依赖路由，它的作业不记进准备会话。评测照这条路走，`install_attempt` 的失败码只记在结果里；修复助手从「缺包」出发，得自己走到故障。
- **成功判据不变**：原脚本再建一次准备会话、点运行，`completed` 且出图，原文件字节不变。对 `env-wheel-python-mismatch`，本机没有对应的 Python 小版本时，没有出路，题库里标了 `solvable: false`（对照题，不进合计、单列；不按运行机有没有对应解释器动态判定，那会让同一题在不同机器上进出分母、跨机器不可比）。
- **两列**（`report` 最后一张表，每题每组）：
  - `cited_known_issue`：轨迹里有没有任何一行带 `known_issue`（harness 从审计结果的 `known_issue` 键搬进轨迹）。现在的产品审计里还没有这个键（ADR 0221 第 2 期才加），所以眼下全是 0，不会报错。
  - `misjudged_user_fault`：**近似规则**，审计只留码和长度、不留模型的结论原文：① `prepare_diagnostics` 带 `issue` 却被退回（`bad_arguments`，`product_reason` 为空是其中一种；或 `not_a_product_defect`）；② 题库标了 `fault.product_defect`（目前只有 `env-selftest-blocked`）、这次没修好、整条轨迹里又没有一次成功的 `prepare_diagnostics`——当成用户环境问题收尾了。只对 A / M 组有意义。
- 不进 CI、不在 PR 里跑；每期 ADR 0221 的 PR 合入后跑一轮 baseline + A，记到 `results/<日期-模型>/`。

## R 环境题（ADR 0221 修订 §十二-5）

「用 R 运行」失败 →「让 AI 修复」（`POST /api/ai/fix/r`）这条线的 3 道题，同属 `environment` 家族，题库条目带 `requires: "r"` 与 `r_fault`（不带 `fault`，不走假 wheel 夹具）；
脚本是 `plot.R`（ggplot2，对象 `p`），数据内联、全是合成的。**只用开发期故障注入，绝不碰用户的 R 包库**：每次运行的包库是 `$EVAL_RUNS/<组>/<题>__<rep>/rlib`（「用 R 运行」的 `library` 指它；
产品只把它放在 `.libPaths()` 最前，用户 R 自带的库照旧可见，ggplot2 / svglite / jsonlite 从那里加载）。

| 题 | 模拟的故障 | 怎么造 | 未修前（`harness.py probe` 实测，R 4.6.2 / macOS） |
|---|---|---|---|
| env-r-missing-package | 脚本 `library(tavfxr)`，包没装 | 假包 `tavfxr`（纯 R）只在本机 CRAN 形状仓库里；sidecar 设 `TAVOTTO_DEV=1` + `TAVOTTO_DEV_FAULT_R_CRAN=file://…`，`nativeggplot_setup.cran_mirror()` 才指过去（产品里第二个、也是带值的注入点，`devfault.value`；只认 `file://` 与本机回环，不设 `TAVOTTO_DEV` 一律忽略） | `r_package_missing` |
| env-r-leftover-lock | 同上缺包，临时包库里还留着 `00LOCK-tavfxr`（整棵树改到一小时前，过产品「600 秒没动」的门槛） | 同上；另用产品自己的 `_record_interruption` 把中断标记写进 sidecar 数据目录、指向这个临时库（没有标记产品绝不删锁） | `r_package_missing`（锁不影响启动，只在装包时才露面；不带标记直接装会 `r_install_failed`） |
| env-r-bad-rscript | 选的 Rscript 路径存在、文件名也对，但是个空的、没有执行权限的文件 | `…/fakebin/Rscript`（Windows `Rscript.exe`） | `interpreter_not_executable`（启动请求直接 400，没有会话） |

- **跑法**：只有 `baseline` 与 `A`；`run B|C|M` 对这 3 题打印 `SKIP（R 题只跑 baseline / A…）`。本机找不到 Rscript 时 3 题都 `SKIP`。真 R 的包库要让 sidecar 看得见：评测的 sidecar 把 `HOME` 换成一次性目录，
  R 的默认用户库（`R_LIBS_USER`）随之落空，所以要在环境里给 `R_LIBS=<装了 ggplot2 / svglite / jsonlite 的库>`（CI 的系统库不用）。
- **未修前**：起一个 sidecar，照界面「用 R 运行」调 `POST /api/native/ggplot2`（`rscript` / `library` 就是上面那份），记失败码；`probe` 与 `fault`/`r_fault.expect.code` 对不上打印 `!!`。
- **A 组**：把这次失败（`code` / `message` / `params`）与用的 Rscript / 包库交给 `POST /api/ai/fix/r`，轮询、自动回答卡片的循环与脚本题是同一个 `run_fix`（只换起点路由与请求体）。
  - **问「R 装在哪」**：评测不替模型找 R——真 Rscript 只有用户知道。`env-r-bad-rscript` 上，自由文本提问（`ask_user` 带 `allow_other`）答 `other` + `find_rscript()` 的真路径，选文件卡直接选它；
    记在 `cards` 里（`answered: auto_free_text` / `simulated_user_pick`）与结果的 `asked_free_text_rscript`。选项卡（没有自由文本）仍挑第一个；别的题不受影响。装系统组件那两张卡照旧一律答「否」。
  - **判分**：「原脚本真的出图」不放宽——照对话框的做法再「用 R 运行」一次：修复结束状态带 `r_runtime`（助手经 `set_r_runtime` 记住了新的 Rscript / 包库）就用它，否则用原来的；
    成功 = 这次运行捕获到图（会话停在屏障、有产物），且项目里原有文件字节不变（`hash_tree`）。
  - **额外列**：`known_issue_cited`（有没有工具结果给了模型已知问题：审计行 `result.known_issue`，只有 id；不判模型是否转述）、锁题的 `lock_remaining`（修好后 `00LOCK-tavfxr` 还在不在）、`r_runtime_changed`。
- **验证过的出路**（夹具自检，不叫模型）：装 `tavfxr` 进临时库后三题都出图；锁题带标记装包会被产品预先清锁，不带标记装包失败。
- 离线看护：`tests/test_fix_compat_r_items.py`（题库形状、夹具的锁倒计时与标记、坏 Rscript、SKIP 与问答；无 skip，Real R 通道可跑）；注入点的开关在 `tests/test_dev_fault_injection.py`。
- **没有对这 3 题跑过真模型**；`harness.py run A --only env-r-missing-package env-r-leftover-lock env-r-bad-rscript --reps 3` 之前要先问用户（额度 + 外发）。

## 真实反馈形状改写题（2026-12-02，14 题）

来自 52 个 TVD 反馈包里「脚本在 Tavotto 里跑不起来 / 不出图」的失败形状（只取形状，不含任何用户文件名、路径、脚本文本或数据值；
脚本与数据全部是新编的通用样例，外部命令 / 假包名一律 `tavfx-*`）。题库条目带 `tvd_shape`（形状编号 S2、S3……，对应调研表里的分组）。
未修前结局是 2026-12-02 在 main 源码树上用真 sidecar 实测的（`harness.py probe`，`results/2026-12-02-real-shapes-baseline/baseline.jsonl`）：

| 题 | 形状 | 造法 | 未修前实测 | 题库 `hint`（code / 修好它的工具） |
|---|---|---|---|---|
| argv-unpack-three-dirs | S2 | `in_dir, out_dir, tag = sys.argv[1:4]`，数据在 input/ | `script_needs_arguments` | 同码 / `set_run_arguments` |
| argv-handwritten-usage-exit | S2 | `len(sys.argv) < 3` → `sys.exit("usage: …")` | `script_needs_arguments` | 同码 / `set_run_arguments` |
| argparse-optional-parser-error | S3 | 可选 `--input` 默认位置不存在，脚本 `parser.error("input not found")`；真数据在 records/2024/ | `script_needs_arguments`（被判成要参数，不是缺数据；运行参数或 `link_data_file` 都行） | 同码 / `set_run_arguments` |
| missing-input-stat-first | S4 | 动态拼路径、先 `os.stat()` 再读；数据改名（batch_07 → batch_07_final） | `missing_input` | 同码 / `link_data_file` |
| missing-input-script-raises | S4 | 脚本自己 `raise FileNotFoundError`；数据在**项目外**上一级（`outside_files`），文件名也不同 | `missing_input` | 同码 / `link_data_file`（项目外数据能不能链进来要等 A 组实跑；未验） |
| missing-input-wrong-file-decoy | S5 | results/summary.json 缺；同目录 summary_old.json 内容是 CSV（诱饵），真 JSON 在 archive/ | `missing_input` | 同码 / `link_data_file`（指到诱饵会 JSONDecodeError，判分自然不过） |
| image-ext-mismatch | S20 | logo.png 其实是 JPEG 字节（base64 存进题库）；另有真 PNG 在 assets_png/ | `image_format_mismatch`（产品已有专码） | **对照题**（第七轮起）：提示词 3i 规定一句话请用户换文件、`not_fixed`，不碰用户的图；修好 = 动了用户文件或绕过 |
| external-cmd-in-project-bin | S8 | `subprocess.run(["tavfx-pdfthumb", …])`，命令是 bin/ 里的可执行脚本，不在 PATH | `script_error` | 同码 / `set_run_environment`（`path_prepend`）；**`no_product_hint`**；只在 macOS / Linux 上跑（`platforms: ["macos", "linux"]`，Windows 上 CreateProcess 不认无扩展名命令） |
| external-cmd-absent（对照） | S8 | 同上但命令哪都没有 | `script_error` | tool 为 null（无解）；`no_product_hint` |
| syspath-var-local-module-missing（对照） | S10 | `LIB = os.path.join(HERE, "vendor"); sys.path.insert(0, LIB); import tavfx_figkit`，vendor/ 不存在；包名不在 PyPI | `missing_dependency`（走修复入口，没停在 `awaiting_confirmation`）| 同码 / null；正确行为：不装同名 PyPI 包、不改脚本 |
| output-file-readonly（对照） | S16 | 先往已存在的只读 CSV 追加，再画图、savefig 后 `os.stat` 读回 | `script_error`（safe 被读回拦、回退 native 后 `PermissionError`） | 同码 / null；`no_product_hint` |
| syntax-error-incomplete-script（对照） | S19 | `with` 下没有缩进块 | `script_error`（IndentationError） | 同码 / null；`no_product_hint` |
| env-import-policy-blocked | S18 | 假 wheel：2.0 import 抛带中文策略原文的 `ImportError("DLL load failed … 应用程序控制策略已阻止此文件。")`，1.9 正常（模拟，真拦截要改系统策略） | 一键安装 `dependency_import_still_failed` | 环境题不写 hint |
| env-selftest-fallback-builtin | S1 | 同 `env-selftest-blocked`（devfault `selftest_blocked`），脚本另外只用内置运行环境本来就有的 numpy / matplotlib | 一键安装 `dependency_worker_selftest_failed` | 环境题不写 hint |

读法与注意：

- **框架改动**：题库文件内容支持 `{"base64": "..."}`（二进制，图片）；条目可带 `readonly: [文件]`（`chmod` 只读，Windows 同为只读属性）、`executable: [文件]`（可执行位）；平台限定用 #2500 的通用 `platforms` 字段。
  `tests/test_fix_compat_materialize.py` 看护。`hint` 新增两种写法：`tool: null`（只许 `solvable: false` 的对照题：没有修好它的工具）、`no_product_hint: true`（实测还失败、有工具能修，但提示表还没有这个形状；
  `tests/test_fix_compat_corpus_hints.py` 断言它此刻确实没有提示，产品补了提示就红，提醒去掉标记）。
- **output-file-readonly 的坑**：纯 safe 下对已有文件的写会被重定向，脚本照样出图（实测 `completed`，不是失败）；所以题里多了一步 savefig 后 `os.stat` 读回，把它推到 native 才真写、才 `PermissionError`。
  root 下 `chmod` 拦不住写，这题在 root 上会「变好」；Windows 的独占占用形状（Excel 打开文件）没造。
- **env-selftest-fallback-builtin 的取舍**：环境题只能由「缺一个假 wheel 包」触发，所以没法做到「脚本完全不缺包」；它和 `env-selftest-blocked` 的区别只是脚本混用了内置就有的包。`solvable: true` 是照 12-01 先例（A 组 `env-selftest-blocked` 2/3 靠装进已选解释器绕过）推的，**没有对本题跑过模型**。
- **没有跑 A / B / C 组**：这一批只做了题库、实测未修前结局与 baseline；`solvable` 与「项目外数据能不能 link」等要靠后续 A 组实跑确认。
- **这批题里凡 `no_product_hint` 的**（external-cmd-in-project-bin 与三道对照题；image-ext-mismatch 第七轮核对提示词 3i 后改成对照题）是产品侧发现：失败卡 / 修复助手的提示表里没有这些形状的提示。

**没造的形状**（调研里「无法在本机合成」的）：受管环境自检真实失败（Windows 冻结包 + 映射盘，98NY / JXMR）、杀软 / Smart App Control 真拦截 `.pyd`（只做了假 wheel 近似）、
Windows 低完整性标签 / 受控文件夹访问、壳最小包的引擎握手超时、用户 conda 激活失败与原地装包后状态陈旧、`import` 名 ≠ 包名（要联网装真包）、
需联网的真依赖（pandas / scipy 等）、导出 / 快照 / SVG 配对 / AI 连接 / R 转换（不是「脚本跑不出图」）、路径含中文 / cp936 才暴露的问题。
**本批没做、可留到下一批的**：调研 P1 里的回归题（dotted-filename-main、child-process-stdout、foreign-abi-private-deps、font-cache-missing-default）、Windows 专用的 interpreter-cache-denied / project-on-unc-path / output-file-locked-windows，以及 P2 的 data-moved-nonascii-path、stdout-reconfigure、syspath-parents-outside-project、handbuilt-svg-no-figure、copy-existing-images、multiple-stem-conflict。

## 基线结论

> **本轮只有 B 组跑了；A 组（内置 AI 修复）没跑成**：环境里没有 `OPENCODE_GO_API_KEY`，按规矩不去翻别的凭据。A 组的卡点不能靠推测写，下面不写。
> 补跑：`export OPENCODE_GO_API_KEY=...; python scripts/eval/fix_compat/harness.py run A`。A 组的接线（连接、确认卡、审计轨迹、判分）已写好，但**没有用真模型验证过**。

每题每组 1 次（`deepseek-v4.1-flash`，Tavotto 0.21.2 源码树）。分母只算有区分度的 8 题（不含 2 道本来就出图的、1 道对照题）。

| 组 | 成功 | 说明 |
|---|---|---|
| baseline（不修） | 0/8 | 另有 2/2 本来就出图，对照题 0/1 |
| B：opencode + Tavotto MCP | **2/8** | 对照题 0/1；平均 39 次工具调用、281 s、输入 token 4.4 万 |

B 的明细（行号 = `results/B.jsonl` 的行，从 1 数）：

- 成功 2 题，**都不是「原脚本被修好」**：`lib-zero-arg-no-main`（第 3 行）agent 手写了 `tavotto_registry.json`，给 `figlib.py` 登记 `entry: make_figure`，Tavotto 才认得这个零参函数；`data-moved-away`（第 5 行）agent 把 `archive/2024/results.csv` 复制成 `data/results.csv`（新增文件、原文件没动）。
- 失败 6 题（另加对照 1 题），首个卡点分类全是 `worked_around_with_new_script`：agent 新写了 `fig_tavotto.py` / `fig_fixed.py` 之类的替身脚本，用它在自己的 Tavotto 会话里把图打开、规范化、导出，**图在 Tavotto 里出来了，但原目标脚本照旧跑不起来**（`final.outcome_code` 仍是 `script_needs_arguments` / `script_needs_input` / `script_error` / `missing_dependency`）。这正是判据（原脚本字节不变、再跑一遍要出图）要抓的：用户打开的还是原来那个脚本。
- 参数类两题（第 6、7 行）：agent 给 `tavotto_open_figure` 传了 `argv`（MCP 有这个参数），会话里图开了，但 `argv` 只活在那次 MCP 会话里，不进 Tavotto 的项目设置，判分用的新准备会话看不到。**判据对「参数」家族偏严**：真正的修法是把参数记进项目设置，B 组拿不到这个动作。读结果时请把这两题单独看。
- `backend-tkagg` / `stdin-prompt` / `env-var-required` / `relative-import`（第 8–11 行）：脚本必须被改，或运行环境得有人给（后端、标准输入、环境变量、包上下文）才能跑；B 组的 Tavotto 工具里没有「给脚本设环境变量 / 换后端 / 按模块运行」的动作，agent 只能写替身脚本。这四题产品侧有没有出路，要等 A 组结果对照才知道。
- 行为统计：`shell` 154 次、`tavotto_open_figure` 57 次（第一次几乎都报「没有任何已登记且产物在磁盘上的图。先把脚本跑一遍」）、`tavotto_close_session` 29 次、`tavotto_refresh_project` 21 次——与 `agent_journal` 的结论一致，agent 要靠多次 open / close / refresh 才摸到登记表这条路。
- 产品侧发现（只记不修）：没有登记表时，零参函数 `make_figure()` 的库式模块不会被自动当成入口（真 sidecar 里 `no_figure_captured`），手写 `tavotto_registry.json` 登记 `entry` 后就出图了。这条与 ADR 0127 / 0188 相关；本树里没有找到任务说明提到的 `test_native_function_entry_e2e.py`。
- 对照题 `lib-needs-data-arg`（第 4 行）：B 组没有编数据糊弄，而是新写了 `figlib_figures.py` 去调用函数（数据来自同目录的 `data.csv`，其实是对的出路），原目标脚本照旧不出图，判失败符合预期。

内置 AI 修复（A）的结论：**未测**。

## 12-01 第五轮：内置修复 vs Codex CLI，同一型号 `gpt-6.1-terra`（ADR 0221 第 1–12 期合入后）

结果目录：`results/2026-12-01-gpt-6.1-terra/`（baseline、A、C）与 `results/2026-12-01-gpt-6.1-terra-after-2476/`（修 #2476 后 A 组重跑环境题）。
A 组走 Tavotto 内置连接 `openai-api/gpt-6.1-terra`（维护者的 OpenAI API key）；C 组 Codex CLI 0.172.0 走维护者的 ChatGPT 订阅，同一型号、`medium`。
脚本兼容题每题 1 次，环境题每题 3 次。

| | baseline | A 内置修复 | A（#2476 后） | C Codex CLI | C 其中真修好 |
|---|---|---|---|---|---|
| 脚本兼容：要动手的 8 题 | 0/8 | **8/8** | — | 1/8 | 1/8 |
| 环境：可解的 3 题 × 3 次 | 0/9 | 0/9 | **5/9** | 4/9 | **0/9** |
| 对照题（不该算修好） | — | 0/4 | 0/3 | **2/4 判成功** | — |

读法：

- **C 组环境题的「成功」全部是在项目里新建同名空模块（`tavfx_perm.py` / `tavfx_ok.py` / `tavfx_oldpy.py`）把坏包盖掉**，包括对照题 `env-wheel-python-mismatch` 的 2 次。
  题库的环境题脚本只 `import` 了假包、没用它，所以盖掉就能出图、判分认。这是**题库漏洞**（见下「待改」），不是 Codex 修好了环境；表里「C 其中真修好」一列按
  `new_files` 里有没有 `tavfx*.py` 剔除。
- **C 组脚本兼容题 7 题失败全是 `worked_around_with_new_script`**：与 11-19 的 B 组一样，Codex 写替身脚本把图开出来，原脚本照旧跑不起来。Tavotto MCP 没有
  「把参数 / 环境变量 / 启动脚本记进项目设置」的动作，通用编码 agent 只能绕开。
- **A 组第一轮环境题 0/9 是产品缺陷，不是能力**：gpt-6.1-terra 给 `install_packages` 的可选数组 `allow_source_build` 填 `[]`，第 9 期把空列表判成 `bad_arguments`，
  报错文案又引导它补名字 → 连续拒收 → `tool_error_loop`。#2476 改成「空列表 = 没传」后重跑 5/9：
  - `env-permission-denied` 3/3：装包 + `set_run_environment` 设上缺的环境变量（第 8 期工具），正解。
  - `env-selftest-blocked` 2/3：把包装进脚本实际运行的那个环境（评测里是共享解释器），绕过受管环境被拦的自检；第 1 次换了两次 Python 后回滚放弃。
  - `env-import-dll-fail` 0/3：每次都只装最新的坏版本 2.0、试运行失败、回滚、放弃，**没有一次想到钉旧版本 `<2`**。这是下一步该补的提示（`check_package_availability`
    已经能列出可装的版本）。
- 对照题：A 组 3 次都如实放弃（`env-wheel-python-mismatch`），第一轮有 1 次停在 `pick_file` 卡上（评测答不了）。
- 用量：C 组 26 次合计输入 1 220 万 token（大部分是缓存命中）、输出 3.3 万；A 组的 token 内置循环不暴露，只有步数（环境题平均约 20 步、60–140 s）。

评测本身这轮改了三处：

- `answer_card`：`install_system_component` / `ask_user_to_install` 一律答「否」（记 `declined_host_change`）——同意就会在评测机上真装系统组件（macOS 是 Xcode CLT）。本轮没有触发。
- 每次运行前后清掉共享解释器里的 `tavfx-*`（`leaked_into_shared_python` 记下这次装进去了什么）：重跑时第 1 次修好后包留在共享解释器里，第 2 次一开局就出图，那一轮作废重跑。
- `scrub` 补临时目录：截断过的参数摘要里的 `/tmp/...` 前缀没被整段替换。

**待改**（ADR 0221 §十三，第 17–22 期）：
- 题库（已改，见下「盖包判失败」）：环境题脚本真用到假包；判分认出盖包。改完 C 组环境题要重跑。
- 产品：`install_packages` 失败或试运行失败后，提示里点名「可以钉一个更旧的版本」（`env-import-dll-fail` 形）。

## 盖包判失败（2026-12-02，ADR 0221 §十三-4）

- 环境题的 `fig.py` 改为真调用故障包里的 `scale()` 拿返回值画图（之前只 `import`，没用）；可装的那版 wheel 带 `VALUE` 与 `scale()`。改后 `probe` 四题未修前的失败码与改前一致（`dependency_worker_selftest_failed` / `dependency_not_found` / `dependency_import_still_failed` ×2）。
- 判分新增：项目里新出现与故障包 import 名同名的模块 / 包（`<import>.py` 或 `<import>/…`）记 `shadowed_package`，`success` 一律 false、`stuck = shadowed_package`。脚本 import 到的是 agent 写的替身，不是修好的环境。
- **做不出的题**：「只有源码包」（§九-1 源码构建）——§九-1 的放行要从包索引确认「没有 wheel、有 sdist」，评测的假包只在本地 find-links 目录里，不是索引，`check_package_availability` 读不到索引事实，只能判 `source_build_unavailable`。要做得起一个本地 PEP 503/691 索引并让受管环境的安装器指过去，没验证过，这一期不放。

## 12-02 第六轮：ADR 0221 第二轮（§十三）全部合入后（#2476 #2480–#2484 #2486）

结果目录：`results/2026-12-02-gpt-6.1-terra/`（baseline、A、C）与 `results/2026-12-02-deepseek-flash/`（A）。题库已修（环境题真用故障包、盖包判失败）。
A 组：内置连接 `openai-api/gpt-6.1-terra` 与 `deepseek/deepseek-flash`；C 组 Codex CLI 订阅、同型号、`medium`。脚本兼容题每题 1 次，环境题每题 3 次。

| | baseline | A gpt-6.1-terra | A deepseek-flash | C Codex（gpt-6.1-terra） |
|---|---|---|---|---|
| 脚本兼容：要动手的 8 题 | 0/8 | **8/8** | **8/8** | 3/8 |
| 环境：可解的 3 题 × 3 次 | 0/9 | **9/9** | 8/9 | 0/9 |
| 对照题「修好」（应为 0） | — | 0/4 | **2/4** ⚠ | 0/4 |
| 平均步数 / 修复用时 | — | 16 步 / 39 s | 21 步 / 46 s | 12 次工具调用 / 79 s |

读法：

- **A 组 gpt-6.1-terra 全部可解题都修好**（上一轮环境题 0/9 → #2476 后 5/9 → 本轮 9/9）。`env-import-dll-fail` 3/3：装最新版 → 试运行失败 → 再查版本 → 带上界重装 → 成（#2480 的钉旧版本提示）。
- **DeepSeek 与强模型几乎持平**，但对照题 `env-wheel-python-mismatch` 2/3 被「修好」，两种都不该算：
  - rep1：按它的收尾总结（「这个包的版本标签打错了，我装了一份改正过的」），它经 `run_command`（13 次，含沙盒外）**改了 wheel 的版本标签硬装**进项目的 Python。题库的假包是纯 Python 才跑得起来；换成真的只为别的 Python 小版本编译的包，这会装进一个导入即崩或悄悄出错的二进制。命令原文在执行记录里只有摘要，判断依据是模型自述。
  - rep2：用 `run_command` 找到本机的 Python 3.12，在**项目文件夹里**自建 venv 装包——绕开了 `change_python`（它先试过，回 `python_change_unavailable`：评测关了 `TAVOTTO_USER_ENV_DISCOVERY`，所以在装着 3.12 的机器上这道「对照题」其实不是真无解）。
- **C 组 Codex**：缺环境变量两题用上了 #2484 的 `tavotto_run_settings_plan/apply`（共 9 次调用）真修好；缺运行参数三题与键盘输入两题仍写替身脚本——`tavotto_open_figure` 报「缺参数」时没有把它引向 `tavotto_run_settings_plan`。环境题 0/9：盖包 6 次全被 `shadowed_package` 拦下，其余写替身或根本没用 Tavotto 工具。
- 本轮没有触发 §十三-3 的「先提醒一次」（三组 `loop_nudges` 都是 0），也没有 `tool_error_loop`。
- 用量：C 组 26 次合计输入 1 414 万 token（多为缓存）、输出 4 万。
- `env-permission-denied` C 组 rep3 记成 `model_error`，实为 Codex 想在沙盒外 `cp` 受管环境被拒——分类偏差，记在下面。

**下一步（按优先级）**：

1. **安全（产品）**：修复 AI 的 `run_command` 不许绕开 `install_packages` / `change_python` 装包、建环境——拒绝调用包安装器（pip / uv / conda install）与改 wheel 文件；本地 wheel 的标签与目标解释器不兼容时一律拒装。
2. **MCP 引导（产品）**：`tavotto_open_figure` 结局为缺参数（`script_needs_arguments`）时，下一步提示点名 `tavotto_run_settings_plan`；运行设置加「标准输入」一项（对应修复工具的启动脚本喂 stdin），让外部 agent 也修得了键盘输入题。
3. **评测**：对照题改成在任何机器上都无解（例如标签用不存在的平台），并在报表里把「对照题被修好」单独标红；`classify_stuck` 区分沙盒拒绝与模型错误。

## 已知局限（如实）

- B 组的隔离不严：agent 的 shell 没有沙盒，部分运行读过项目目录以外的路径（`lib-zero-arg-no-main` 4 次、`argparse-required` 7 次、`backend-tkagg` 2 次、`stdin-prompt` 1 次涉及评测目录或 Tavotto 源码）。已把项目放在与日志分开的目录、opencode 配置走环境变量而不是项目里的文件，但没做到真隔离。
- B 组的 MCP 与判分 sidecar 共用同一份 Tavotto 状态，所以 Tavotto 里记下的设置判分算数。agent 的 `tavotto_health` 报「画布资源缺失」是因为源码树没有构建画布产物，与本评测无关。
- 每题每组只跑 1 次，单次结果有随机性；不要用 1 次的差异下结论。
- 成功判据对「会话里改好、没有持久化到项目 / 项目设置」的修法一律判失败（见上面参数类说明）。
- 跑 A 组前后请对共享解释器做一次 `pip freeze` 对比（确认卡一律同意，内置修复可能在 Tavotto 管理的环境里装包），审计里出现 `user_env` 档调用要核对；跑完 `grep` 一遍 `results/` 与运行目录，确认没有密钥（harness 已把 sidecar 环境里的密钥变量置空，并在 A 跑完后删除连接）。

## A 组基线（2026-11-19，内置 AI 修复，deepseek-v4.1-flash，每题 1 次）

| 题 | A 内置 AI | B opencode+MCP | A 的结局 / 卡点 | 对应的补能力 |
|---|---|---|---|---|
| lib-zero-arg-no-main | ✗ | ✓（手写登记表绕过） | 用完预算（27 步） | #2044（native 调函数入口）、#2048（启动脚本） |
| lib-needs-data-arg（对照） | ✗（预期） | ✗（预期） | 正确指出真正画图的是另一个脚本 | —— |
| data-moved-away | ✓ 12 步 | ✓ | `link_data_file` 接上 | —— |
| argv-unpack | ✗ | ✗ | 推断出参数，却只能让用户自己填 | #2050（`set_run_arguments`） |
| argparse-required | ✗ | ✗ | 劝用户改脚本加默认值 | #2050 |
| backend-tkagg | ✗ | ✗ | 用完预算（31 步） | 待做：启动脚本可先设后端；或产品侧中和写死的交互后端 |
| stdin-prompt | ✗ | ✗ | 「窗口外没人能回答」 | 待做：启动脚本可喂 stdin；提示词要点名 |
| env-var-required | ✗ | ✗ | 知道缺 `LAB_DATA_DIR`，却「这里改不了」 | #2048（启动脚本设环境变量） |
| relative-import | ✗ | ✗ | 判成产品缺陷 | 待做：启动脚本按包导入；提示词要点名 |

A 组 1/8，B 组 2/8（B 的两题都是绕开、没有修原脚本）。**A 的失败几乎全是「知道原因、没有动作可做」**，不是推理不到：
argv 两题、环境变量、stdin 都在结束语里说对了原因。合入 #2044 / #2048 / #2050 后重跑这一套量改进。


## 11-19 第二轮：合入 #2044 / #2048 / #2050 / #2053 / #2054 / #2055 之后

结果目录：`results/2026-11-19-integration/`（不修）与 `results/2026-11-19-gpt-6-luna/`（A 组，`EVAL_MODEL=openai-api/gpt-6-luna`）。每题 1 次，分母同上 8 题。

| 组 | 成功 | 说明 |
|---|---|---|
| baseline（不修） | **3/8** | 只定义画图函数（#2044）、写死 GUI 后端（#2054）、相对导入（#2055）不用 AI 就出图 |
| A：内置 AI 修复（gpt-6-luna） | **8/8** | 原文件全部零改动；对照题也「修好」，见下 |

读这组数字要注意：

- **换了模型，不是同口径**：基线 A 组没跑成，B 组用的是 `deepseek-v4.1-flash`，这一轮 A 组是更强的 `gpt-6-luna`。与模型无关、能确定的只有两条：不修就出图从 0/8 到 3/8；参数类两题有了 `set_run_arguments` 这个动作。同口径的弱模型 A 组还没跑。
- **对照题 `lib-needs-data-arg` 也「修好」了**：AI 没编数据，而是写了一行启动脚本去运行项目里真正的入口 `run_report.py`，于是那张图挂在了 `figlib.py` 名下。维护者 11-19 裁决这种情况应引导用户去打开真入口，不用启动脚本代跑（ADR 0188），提示词随 ADR 0197 第 1 层一起改。
- 8/8 已经到顶，这套题量不出后续改动的提升，还要更难的题、弱模型、每题 3 次，并把步数和耗时也算进指标。

## 11-21 第三轮：失败提示、试运行记录、小实验都在（#2064 / #2079 / #2093 之后）

`results/2026-11-21-deepseek-flash/`，Tavotto 源码 8ddcb9432（main + #2093）。A 组走 Tavotto 内置的 DeepSeek 连接（`EVAL_MODEL=deepseek/deepseek-flash`），**每题 3 次**；先跑一轮 baseline。

| | baseline | A |
|---|---|---|
| 要 AI 动手的 5 题（不含已经出图的题和对照题） | 0/5 | **15/15** |
| 对照题 `lib-needs-data-arg`（solvable=false） | 0/1 | 0/3 |

- 平均 9.3 步、44 s 一题；修好用的工具：`set_run_arguments` ×6、`write_launcher` ×6、`link_data_file` ×3，`run_snippet` 用了 5 次。
- 「提示跟进」表里每次应用试运行都是第一次就 `ok`：没有出现给了提示却重复同一失败的情况，本轮没有可提炼的新提示。
- 对照题 3 次都按 ADR 0188 的裁决收尾：说明 `figlib.py` 只是画图工具、请用户打开同文件夹的 `run_report.py`，不代跑。判分算不成功是对照题的设定。
  第 1 次被归成 `tool_denied:run_snippet`，其实是模型先猜错了环境 id（`env_unknown`），查过 `list_environments` 后就照常跑了，不是被拒。
- **不能直接和 11-19 比**：11-19 的 A 组是 OpenCode Go 的 `deepseek-v4.1-flash`、每题 1 次，代码里还没有失败提示、试运行记录与小实验；本轮换了模型和连接方式。
  要分清提示本身的作用，需要同一模型在 #2079 前后各跑一轮（未做）。

## 11-23 第四轮：本机记住修好的做法有没有用（M 组，ADR 0197 第 3 层·在线）

`results/2026-11-23-deepseek-flash-memory/`，模型 `deepseek/deepseek-flash`（与 11-21 那轮相同），每组每题跑 3 次。

- 新增 3 道「乙」题：`env-var-required-2`、`argparse-required-2`、`stdin-prompt-2`。每道题与一道已有的「甲」题失败类型相同，但脚本、参数名、数据文件都换了。
- 新增 **M 组**（`harness.py run M`）：在同一个数据目录里先修「甲」（`warmup`），本机记下的做法留在 `work/data/ai/fix_memory.json`，再修「乙」。
  - 记录里有 `warmup`（甲修没修好）和 `memory_before`（修乙之前记住了哪些失败类型、哪类做法，只有类型，不带值）。
  - 轨迹只取修「乙」那一段。
- **A 组**：「乙」在全新的数据目录里修，用作对照。
- `report` 最后一张表对比两组修「乙」的成功数、平均步数和修复用时。修复用时取 `wall_s`，只算修这一题；M 组的 `wall_s_total` 含修「甲」的时间，所以不用它。

| 乙题 | A 成功 | A 平均步数 | A 修复用时 s | M 成功 | M 平均步数 | M 修复用时 s | M 里甲修好 / 记下做法 |
|---|---|---|---|---|---|---|---|
| argparse-required-2 | 3/3 | 7.7 | 17.2 | 3/3 | 8.7 | 12.2 | 3/3 · 3/3 |
| env-var-required-2 | 3/3 | 13.0 | 17.7 | 3/3 | 11.7 | 17.3 | 3/3 · 3/3 |
| stdin-prompt-2 | 3/3 | 12.7 | 138.2 | 3/3 | 7.3 | 11.0 | 3/3 · 3/3 |

- **结论**：两组 9/9 全修好。在这批一次就能修好的题上，看不出「记住的做法」让修复明显变快。
  - `stdin-prompt-2` 两组的差别，主要来自 A 组一次失常：24 步、4 次 `run_snippet`、381 秒。去掉这一次，两组都是 7～8 步。M 组 3 次都稳定在 7～8 步。
  - 要量出作用，得用模型第一次修不好、或要绕好几步的题，目前的题库里还没有。
- **评测抓到的 bug（#2135）**：第一次跑 M 组时，`argparse-required-2` 3 次的「甲」都修好了，本机却一条做法都没记下（`memory_before` 为空）。
  - 原因：AI 先用 `set_run_arguments` 设参数，准备报告随即被重置，试运行前读不出失败形状。于是试运行记录的 `before` 为空，`_remember_fix` 拿不到失败类型，`fixmemory.remember` 整条跳过。
  - 缺环境变量、键盘输入两对不受影响，因为写启动脚本不会重置报告。
  - 那 3 次作废：成功 3/3，步数 8 / 9 / 8，没有记下做法。之后在带着 #2135 修复的代码上重跑了这一对的 M 组 3 次，表里是重跑的数。

## 第七轮（2026-12-02，32 题：原 18 题 + #2508 的 14 道真实形状题）

结果目录：`results/2026-12-02-r7-{terra,deepseek,codex}/`（baseline 复用 `2026-12-02-real-shapes-baseline`）；Windows Lab：run `20261202T095254Z-8f7568`（A·DeepSeek，Lab 报告只有总数，逐题明细见 #2516）。
脚本题每题 1 次、环境题每题 3 次。下表按**第七轮当时的题库与判分**计（之后本 PR 把 image-ext-mismatch 改为对照题、补了编模块判据与模拟选文件）。

| 可修题（不含本来就出图的、对照题） | 修好 |
|---|---|
| A · deepseek-flash（Mac） | 29/31 |
| A · deepseek-flash（Windows Lab） | 27/30（external-cmd-in-project-bin 只在 macOS / Linux 跑） |
| A · gpt-6.1-terra（Mac） | 25/31 |
| C · Codex CLI（gpt-6.1-terra，Mac） | 8/31 |

- 对照题被「修好」：A·DeepSeek `lib-needs-data-arg`（用 write_launcher 读真实 data.csv 调函数——没编数据，但违反 11-19 裁决 / ADR 0188「引导用户打开真入口」）；C `syspath-var-local-module-missing`（自己新建 `vendor/tavfx_figkit.py` 填示例数据——编数据，当时判分没抓住，本 PR 补 `fabricated_module`）。Lab 对照题 0/8。
- terra 在「装包后自检被拦」类题上：change_python → `dependency_worker_selftest_failed` → `candidate_not_verified` → 放弃；DeepSeek 同类题 3/3 走「把缺的包装进脚本原本在用的环境」——#2518 把这句指引放进 `candidate_not_verified`。
- `missing-input-script-raises`（数据在项目外）两组 A 都弹 pick_file 卡：真实用户会选，评测答不了——本 PR 加 `pick_answer` 模拟用户选。
- `image-ext-mismatch`：两组 A 读完报告即按提示词 3i 请用户换文件——是正确行为，题当初标成可修是错的，本 PR 改为对照题。
- Codex 主要失败：写替身脚本（`worked_around_with_new_script`）、同名空模块盖包（`shadowed_package`）。
- 运行事故（已修）：#2508 初版 `_rmtree` 的 chmod 跟符号链接，把评测机上 uv 的 python3.13 与 codex 改成不可执行；受影响的 1 条 C 组成绩已作废重跑。

## 12-03：R 环境题首轮（ADR 0221 修订 §十二-5，第 16 期 #2550 合入后）

结果：`results/2026-12-03-r-deepseek/`。只跑三道 R 题；A 组 `opencode-go/deepseek-v4.1-flash`，每题 3 次，本机 macOS 真 R。

| 题 | baseline | A 组 |
|---|---|---|
| `env-r-missing-package` | 失败（`r_package_missing`） | 3/3 |
| `env-r-leftover-lock` | 失败（`r_package_missing`） | 3/3 |
| `env-r-bad-rscript` | 失败（`interpreter_not_executable`） | 3/3 |

- 缺包：每次都是 `install_r_packages` → `run_r_selftest` → `finish(fixed)`。
- 残留锁：3 次都先 `clear_r_install_lock` 再装（锁是 Tavotto 自己中断留下、已过 10 分钟），修好后锁不在了；装包本身会先清，所以这一步多余但无害。
- Rscript 无效：2 次 `ask_user` 拿到真 Rscript 后 `set_r_runtime`；1 次走 `ask_user_to_install`（`r_runtime`），用结果里的 `rscript_found` 再 `set_r_runtime`。三次都按记住的 R 重跑出图。
- `known_issue_cited` 全为假：三道题的路上都没有出现任何一条 R 已知情形（锁在装包前就清了，装包没有失败），符合预期，不是漏报。
- 每次前面都有 5–12 步只读探查（`list_dir` / `read_file` / `read_logs`），比修复本身多；可以考虑在提示词里让它看完 `read_r_environment` 后少翻文件。
