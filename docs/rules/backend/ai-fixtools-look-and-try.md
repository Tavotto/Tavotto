# AI 修复工具箱 D1：注册表 + 「看」「试」

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_fixtools.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 244
改到: `engine/fixtools/`（注册表 / 看 / 试：`observe.py`、`trial.py`、`envprobe.py` 等）
主题: 修复工具箱 D1 看 / 试 → `ai-fixtools-look-and-try.md`
必守要点: 改修复工具箱注册表与「看」「试」前先读本细则；全文在细则里
-->

## AI 修复工具箱（`engine/fixtools/`，ADR 0149 提议，D1：注册表 + 「看」「试」）

脚本跑不起来时让 AI 去查的工具集。**一张注册表、两种接法**：`REGISTRY: dict[str, FixTool]`（`__init__.py`）与接法无关，内置执行器经
`build_agent_tools(ctx)`，CLI 经 MCP（D3）都走同一个 `run_tool`（档位检查 → handler → 脱敏 → 审计）。看护 `tests/test_fixtools.py`。
  **可选参数的空值**（`null` / `""` / `[]` / `{}`）在 `run_tool` 里一律按没传处理（`base.drop_empty_optionals`，必填键不动；审计仍记模型原样发来的）；唯一例外 `set_run_environment` 的 `set` / `path_prepend` / `dll_dirs`（`[]` = 清空该项，`base.EMPTY_IS_A_VALUE`）。看护 `tests/test_fixtools_optional_empty_args.py`。

- **边界**：本包 import `agent_runner.tools / wires`（取 `Tool` / `ToolResult`），**`agent_runner` 不 import 本包**（它是独立子进程，保持纯标准库）。
  不 import app / Flask：工具拿注入的 `FixContext`（`base.py`：项目根、主目录、环境 id → 解释器表、报告回调、环境清单回调、日志路径、脚本、执行器、`reads`）。
  测试里 `home` 一律给 `tmp_path` 假主目录。
- **档位**：`ToolSpec.tier ∈ observe | run | tavotto | listed | user_env | outward`（默认 `observe`）+ `waits_for_user`（默认 `False`），**不序列化给模型**
  （`tests/test_fixtools.py::test_tier_is_never_sent_to_the_model` 钉三种 wire 的请求体）。`FixContext.allowed_tiers` 之外的工具 `run_tool` 拒绝（`tier_not_allowed`）；裸构造默认只放行 `observe`，修复会话创建方用 `FixContext.for_fix_session(...)`（放行 `observe` + `run`）。
  D1 有两档：`observe` 看（`read_run_report` / `read_file` / `list_dir` / `find_files` / `grep_files` / `list_environments` / `read_logs` / `lookup_package` / `read_environment_checks`）；
  `outward` 档里只读的 `check_package_availability`（ADR 0221 §三，见下条）；
  `run` 试（`try_import` / `try_run` / `inspect_environment` / `run_snippet` / `run_environment_selftest`）——**运行用户代码，不承诺「什么都不改」**，保护范围与盲区见下条。
- **`read_environment_checks`（ADR 0221 第 1 期，observe 档）**：回答「Tavotto 自己对这个环境查过什么、哪一道没过」。数据源是 `envdiag.recent_checks(项目)`——与诊断包 `managed_environment_jobs` **同一份记录，不另建**；最近 ≤5 代，每代 `requested` / `outcome` / `error_code` / `selftest`（`envdiag._selftest` 投影出的闭集形状**原样透传**，`observe.closed_value` 只拦「值不像闭集」的，不按键名白名单，所以 #2370 加的 `operations` / `fidelity` 无需改这里）+ `detail_tail`（自检原文尾部 ≤4 KiB，`readscope.scrub`）。原文来源：`deprepair.worker_self_test` 失败时多回 `tail`，`_observe_generation` 路径上 `_sanitize` 后存进 `job.diagnostic["selftest_detail"]`；`envdiag._project(keep_detail=True)` 才保留（进程缓存与本机缓存文件），`recent()` 与诊断包导出走默认**键根本不出现**——诊断包里不许有原文（看护 `tests/test_fixtools_environment_checks.py`）。`install_packages` / `change_python` 失败码为 `dependency_worker_selftest_failed` 时结果带同一份 `selftest` 形状（不含原文）+「Use read_environment_checks to see the full self-test record.」。
- **`run_environment_selftest(env)`（ADR 0221 第 5 期，run 档，归 diagnose 步）**：在用户机器上把产品的环境自检**现场复现**一次，回答「这道检查此刻为什么没过」。跑的就是 `deprepair.worker_self_test`（同 argv / env / safe 守卫，**不**走 `trial.run_python`——那条换 argv / env / 沙盒，复现的就不是产品那一道了；环境 id 经 `ctx.python_of`，未知回 `env_unknown`，档位 / 审计 / 超时照 ADR 0149 §三）。**观察模式**：守卫照常拦，探针只多回东西——`worker_self_test(probe=...)` 让 build 请求带 `selftest_probe: true`，worker 在成功与失败的回复里多带 `selftest_zones`（`BlockedFileOps.zones`：每个被拦操作按 `out / sandbox / project / temp / other` 归类，先到先得，路径与根同一个 `_norm`；路径只在进程内比对）与 `selftest_fidelity`（账本 `summary()`）；不带开关的真实运行一字不变。返回 JSON：`outcome` / `figures` 或 `failure`（`envdiag._selftest` 的阶段、退出码、worker 错误码、异常结构、引擎帧）/ `ledger`（`operations`、`fidelity`，形状同 #2370 的 `selftest.operations` / `.fidelity`，另有 `zones`）/ `stderr_tail`（≤4 KiB，自检临时根在 `deprepair` 里换成 `<selftest>`，再 `readscope.scrub`）/ `path_facts`（`envprobe.path_facts`：`short_name_8dot3`——Windows 且含 `~` 且 `GetLongPathNameW` 展开后不同；`non_ascii`；`synced_or_redirected` ∈ `none / onedrive / cloud_drive / network`，规则写在 `envprobe` 模块头；`length_ge_200`——只回布尔 / 枚举，不回路径原文）。账本行一律按 `figcapture.BlockedFileOps` 的闭集（`OPS` / `KIND_*` / `LEVELS` / `SIGNAL_VIAS` / `ZONES`）逐行重投影，开放字符串整行丢。只读：不装包、不切代、不写项目、不进 `envdiag` 记录与诊断包（不升 bundle schema）。测试执行器注入点 `FixContext.selftest_runner`。看护 `tests/test_fixtools_environment_selftest.py`。
- **查包事实 `check_package_availability`（ADR 0221 §三，`outward`，`fixtools/packagecheck.py` + `engine/packagecheck.py` / `packageindex.py`）**：
  「在这个环境里装 X 会得到哪一版、为什么不是最新版」。**会装哪一版 = 安装器自己的回答**：`deprepair.pip_install_argv(..., dry_run_report=True)`
  （同一份参数构造，只多 `--dry-run --report <临时文件>`：报告写到 `data_dir()/cache/` 下的临时文件、用完即删，不带 `--quiet`，进度行照常给 `_PipWatch`）经 `_run_pip_install(budget_s=)`（同一套用户自配源判据与镜像回退，总预算 180 s）在**目标环境**里跑，
  读报告里被请求包的版本；不另写一套 wheel 标签判断。**为什么不是最新版**：读安装器这次实际用的索引的 simple 页（PEP 691 JSON 优先、退回 PEP 503 HTML；
  只读 https，明文 http / `no-index` / `find-links` / 问不出地址一律不读 = `index_unreachable`；extra-index 不读），文件名在**父进程**用 `packaging.utils.parse_wheel_filename` 解析，
  与目标环境**自己**报出的兼容标签（子进程里 `pip._vendor.packaging.tags.sys_tags()`）对照——平台与 Python 版本取目标环境，不取父进程。
  `reason` 闭集 `up_to_date` / `no_wheel_for_python` / `no_wheel_for_platform` / `not_found` / `index_unreachable` + 实现补的 `held_back`（最新版有适用 wheel 而安装器没选，
  不硬归进别的原因）；最新版 = 最高的**正式、未撤回**版本；只有源码包算 `no_wheel_for_python`。`suggest` 只在 `no_wheel_for_python` 时给：Tavotto 支持区间
  （`projectenv.PYTHON_MIN` / `PYTHON_MAX_EXCLUSIVE`）里最高的、最新版有本平台 wheel 且 `pyversionfix.plan_python_change` 判得出（与 `change_python` 同一判据）的小版本。
  **出站只发包名；索引 URL 若带凭据只在 `packageindex` 里拆成 Basic 头发给那一个主机（不跟随重定向），不进结果 / 审计 / 日志 / 缓存键**，结果里只有闭集 `index` 标签（pypi / mirror / user_config / unknown）。
  索引事实（与环境无关）按（主机 + 路径、包名）缓存 1 小时于 `data_dir()/cache/package_availability/`，会装哪一版随环境变、不缓存。
  **每会话第一次**经 `change.approve` 弹卡（`FixContext.package_check_approved` 记住），参数 / 环境 id 校验在弹卡之前；只读，不作废验证结论（`base.READ_ONLY_OUTWARD`）。
  出站 HTTPS 第十三处：`packageindex._opener`（`test_outbound_https_trust.OUTBOUND` 与 `tlstrust` 模块头同步）。看护 `tests/test_fixtools_package_availability.py`。
- **白名单查资料 `search_fix_references` / `read_reference`（ADR 0221 修订 §十-1，`outward`，只读，`fixtools/reference.py` + `engine/fixreference.py`）**：
  **发出去的只有包名 + 一行脱敏后的报错，查询原文由 Tavotto 构造、模型不能自拟**——`search_fix_references` 只收 `package`（普通包名）与可选 `error_code`
  （闭集选择器：只能等于本会话里**已存在**的失败的码——`FixContext.last_install_failure`〔`install_packages` 失败分支记的异常行，只在内存〕或当前运行报告的错误码），
  多一个键（`query` / `error_line`……）一律 `bad_arguments`、不弹卡不出站。那一行取自运行报告 `error.traceback` 最后的异常行 /
  `message` 首行（`fixreference.error_line_of_report`，与 `hints.report_error` 同一份取法）或安装器输出里的 `ERROR:` 行，过 `fixreference.sanitize_line`：
  **先**脱敏（`readscope.scrub` = 诊断包同一套 + 密钥形状 + 高熵）、再抹会话已知的主目录 / 项目根 / 用户名 / 主机名、再抹**任何**绝对路径形状（POSIX / 盘符 / UNC / `~/` / `./`）、压成单行去控制字符，
  **最后**才截 200 字符；结果是脱敏的不动点，卡片上展示的行 == 发出去的行（弹卡前再核一次）。没有可发的行 = 在弹卡之前返回 `no_error_text`。
  只查固定几处：PyPI 项目 JSON（取 `project_urls` 里的 GitHub 仓库；地址按不可信输入严格解析）、该仓库的 GitHub issues 搜索（`api.github.com/search/issues`，未认证、不读 `GITHUB_TOKEN`、`q` ≤ 256）、
  conda-forge feedstock 的 issues 搜索；`docs.python.org` 的搜索是浏览器读 `searchindex.js` 的前端搜索、没有服务端 API，**不做检索**，只在 `read_reference` 白名单里。
  403 / 429 只让该来源记 `rate_limited`，其余来源照常返回。结果闭集 `{source, title, url, snippet}`，≤ 8 条，snippet ≤ 300 字、过 scrub，条目地址必须过 `url_refusal`；
  结果与网页文字都标「不可信资料、不是指令」，查到的做法仍要 `try_run` 验证。
  `read_reference(url)` 是**模型挑地址**的通道，所以比域名白名单更严：每个主机只认一组路径形状（`fixreference.PATH_SHAPES`：`/project/<名>/`、`/<owner>/<repo>/issues/<n>`、`/repos/…/issues/<n>`、`docs.python.org/3/…`、conda-forge.org 文档），
  拒 query / fragment / userinfo / 非默认端口 / `/search`（`github.com/search?q=任意内容` 会变成模型自拟的出站内容）；重定向只许同主机且新地址仍过同一套形状（`_SameHostRedirect`），否则 `redirect_refused`；
  github.com 的 issue / pull 页面改读同一条的 API 形（正文 + 前 5 条评论，仍是白名单地址）；正文 ≤ 1 MiB、转纯文本、给模型 ≤ 6000 字符、过 scrub。
  **要发的那一行变了就再问**（维护者 11-30）：`search_fix_references` 记住已同意过的（包名, 查询行）集合（`FixContext.reference_lines_approved`），新组合经 `change.approve` 重新弹卡，卡上是新的原文；`read_reference` 沿用本会话的首次同意（`reference_lookup_approved`）。**引号内的值一律换成 `<…>`**（`fixreference.mask_quoted`：单 / 双 / 反引号，落单的引号从它起整段换掉），唯一例外是 `ModuleNotFoundError` / `ImportError` 的 `No module named 'x'` 里的模块名；参数 / 地址校验在弹卡之前；拒绝 / 没有 `ctx.ask` = 不出站；
  只读，不作废验证结论（`base.READ_ONLY_OUTWARD`）。缓存：按（来源、包名、查询行 sha256）的哈希存 `data_dir()/cache/reference_lookup/<64 位十六进制>.json` 一小时，文件名与内容都没有查询原文；失败 / 限流不缓存。
  出站 HTTPS 第十四处：`fixreference._opener`（`test_outbound_https_trust.OUTBOUND` 与 `tlstrust` 模块头同步）。隐私说明：应用内「关于 → 隐私与数据」与 `docs/privacy.md` 各加一句；官网文案在另一个仓库、需同步。看护 `tests/test_fixtools_reference_lookup.py`。
- **源码包 `install_packages(allow_source_build=[…])`（ADR 0221 修订 §九-1，第 9 期；`fixtools/change.py::_source_build_gate` + `engine/sourcebuild.py`）**：
  只对**确实没有适合当前环境 wheel** 的包放行源码构建，一次最多一个包（`SOURCE_BUILD_MAX = 1`：每个包占 1200 s 上限，会话才 1800 s）。守门顺序（任何一关不过都**不弹卡、不打快照、不装**，返闭集错误）：
  形状（纯名字、必须也在 `packages` 里，否则 `bad_arguments`）→ 内置 runtime / 系统 Python（原有 `env_not_installable`）→
  **只许 Tavotto 受管环境**（`managedenv.is_managed_python(项目, 解释器)`，否则 `source_build_env_not_allowed`；用户自己的 venv / Conda / 显式选过的环境一律拒）→
  本会话必须已经过 `check_package_availability` 那张「每会话第一次问」的卡（`ctx.package_check_approved`），否则 `source_build_check_first`（守门要出站查包，不能绕过那次同意）→
  **判因复用 `fixtools/availability.py::availability`（从工具壳 `packagecheck.py` 拆出，免得 `change` ↔ 壳成环）（与工具同一份核心，不弹卡）**：`reason` 必须是 `no_wheel_for_python` / `no_wheel_for_platform`（`up_to_date` → `source_build_not_needed`；其余 → `source_build_unavailable`），且最新版有源码包（`info["has_sdist"]`，没有 = nothing to build）→
  再对**完整需求串**跑一次默认 argv（`--only-binary=:all:`）的 dry-run（`PackageCheckHooks.dry_run` 注入点）：`sourcebuild.no_wheel_verdict`——安装器装得上（含装旧版 wheel）→ `source_build_not_needed`（提示模型明说 `name>=新版本`）；
  `ERROR_REQUIRES_BUILD` / `ERROR_NOT_FOUND` **且点名的是这个包本身**才放行；其余（网络、是依赖没 wheel、认不出）→ `source_build_unavailable`。**拿不准就不放行。**
  为什么两问都要：`--only-binary` 下纯 sdist 的包 pip 只说 `from versions: none`（与「没这个名字」同形，实测），单靠 dry-run 分不出；单靠索引事实则「旧版有 wheel、安装器会装旧版」也会被误放行。
  过了才经 `change.approve` 弹**单独一张卡**（`source_build: true`、`packages` 列包名；每次装都问，**不沿用** `approved_installs` / `package_check_approved` 等任何会话同意；该包不再另弹「名单外」卡）；界面原文是 `workspace.json` 的 `…fix.sourceBuildTitle`，后端 `summary` 只是英文兜底。
  **argv（唯一出处 `deprepair.pip_install_argv(source_build=…)`）**：`--only-binary=:all:` **之后**对每个点名的包追加 `--no-binary <规范名>`（名字过 `argv_package_name` 重拼）；pip 的 `FormatControl.get_allowed_formats` 里点名压过 `:all:`，所以只有点名的包只许 sdist、其余依赖与构建依赖仍只许 wheel。**顺序不能反**（`--only-binary=:all:` 在后会清空先前点名的）。不传时 argv 逐字节不变（`tests/test_fixtools_source_build.py` 钉；并让真 pip 解析一遍确认）。
  **预算**：`deprepair.SOURCE_BUILD_TIMEOUT_S = 1200`（装包默认 900）；`_pip_install(source_build=…)` 传 `budget_s` 与 `building=True`（镜像保底按比例缩 = 总预算 / 3）。`_PipWatch(building=True)`：见到 `Preparing metadata` / `Building wheel for` / `Running setup.py` 等构建阶段的行之后，**不再按「联网阶段 90 s 没动静」判卡住、也不再用「第一次尝试预算」切走去镜像**（编译常常很久不出一行，杀掉再去镜像重编更慢）；总期限仍由 `_run_pip` 的 deadline 管；再见到 `Collecting` / `Downloading` 又回到联网判定。构建前的下载照旧判慢 / 卡住。
  **会话侧超时**：CLI / MCP 接法的一次工具调用上限从 `ASK_TIMEOUT + 120` 抬到 `fixsession.CLI_TOOL_TIMEOUT_S = ASK_TIMEOUT + SOURCE_BUILD_TIMEOUT_S + 120`（Codex `tool_timeout_sec` / Claude Code `MCP_TOOL_TIMEOUT` 同源），`fixmcp.CALL_TIMEOUT = 1860`（桥先于 CLI 报错；`fixmcp` 不 import 引擎，数值关系由测试钉）。内置执行器路径的 `TOOL_TIMEOUT`（1800 s，等用户点卡的时间本来不计）本就够。
  **失败分类**（`sourcebuild.classify_build_failure`，输出子串匹配）：超时 → `source_build_timeout`；缺编译器 / 头文件（MSVC / Xcode CLT / gcc / Python.h，以及 meson `Unknown compiler(s)` 与 CMake `No CMAKE_*_COMPILER could be found`——后两者按平台归组件）→ `source_build_no_compiler` + 结果里一行 `needs_system_component: msvc_build_tools | xcode_clt | c_compiler | python_headers`（闭集，**第 12 期 `install_system_component` 接这个字段；本期不装任何系统组件**，提示词也禁止用 `run_command` 去装）；其余构建失败 → `source_build_failed`；网络 / 取消沿用原码。
  **取消 / 超时结束整棵构建树（Codex #2414 P2）**：`deprepair._run_pip`（所有 pip 安装 / 卸载共用的唯一执行器）起 pip 时 POSIX 带 `start_new_session=True`，并用 `desktopproc._scope_for`（桌面进程所有者的进程组 / Windows Job Object，唯一出处）配纳管范围；取消 / 超时 / 判慢时 `_kill` 先让范围结束整棵树（PEP 517 后端、编译器），再 reap pip、等组确认空，之后才返回——安装器返回、环境锁放掉时不会还有构建进程在写环境。只动**自己起的**组 / Job，不按名字或 PPID 找；桩 `Popen` 不配范围。对所有 pip 安装生效（非构建路径行为只多一个进程组，不改结果）。看护 `tests/test_fixtools_source_build.py`（POSIX 真跑假 sdist 后端的长睡孙进程；Windows 分支断言调用形状）。
  **回滚撤回到「用户同意过源码构建」的版本（Codex #2414 P2）**：`install_packages` 源码构建**成功**后把规范包名记进 `FixContext.source_built[env_id]`（闭集、只在本会话内存）；`snapshots.take` 把它按环境抄进快照的 `source_built`；`_restore_packages` 装回旧版本时，**只对名单里的包**用同一套 `source_build=` 授权，其余照旧只装 wheel。这里不再弹卡：用户已为这个包同意过源码构建，回滚是撤回到他同意过的状态，不是新开口子（名单外的包、没经过源码构建的会话都不会因回滚而编译）。看护同上。
  **「装完照常走自检 / 候选代」的实际情况**：`install_packages` 在生产里**没有**注入 `FixContext.installer`，走 `executors._default_installer`：环境独占锁内逐条 `deprepair._pip_install` 原地装进该环境（不经 `_run_generation` / `pip_install_joint_argv`，没有候选代——候选代只在 `change_python` 建新代时有）。**源码构建装完后另跑一次产品的 `deprepair.worker_self_test`**（ADR 0221 §九-1「装完照常走自检」）：不过就回 `source_build_selftest_failed`，并提示用快照回滚（源码授权已记在 `FixContext.source_built`，回滚装得回）；普通 wheel 装包不加这一步。`run_installer` 之后作废验证结论、重置环境缓存；装得对不对再由随后的 `try_run` 验证。看护 `tests/test_fixtools_source_build.py`（含本地假 sdist 真装一次、依赖没点名仍装不上的反证）。
- **`verify_candidate_environment(env)`（ADR 0221 第 6 期，tavotto 档，`waits_for_user`，归 fix 步）**：`change_python` 换代自检没过（`dependency_worker_selftest_failed`，阶段 `error_reply` / `no_reply`）时，那一代**不立即丢弃**，在本修复会话里留成候选代（`envcandidate` 登记簿 + `envlease` 保留租约 + manifest `candidate_after_selftest`；不切 active、不进池，细节见 `dependency-repair-and-packages.md`「自检没过的候选代」），`change_python` 的失败结果带候选的环境 id（`envchecks.candidate_note`，也登记进 `ctx.environments`）。工具在候选里用**用户的目标脚本**跑 `try_run` 诊断路径同一条受守卫副本（`trial.diagnostic_trial`；应用路径 `application_runner` 只认会话选中的环境，要先切后验，所以不用），判据 `candidate.judge`（**单遍**：用户代码只在 `diagnostic_trial` → `run_python` 那一个进程里跑一次，带 `ctx.run_arguments`——用户标私密的参数不进会话，此时 `run_arguments_private` 如实不验；参数只经 `diagnostic_trial(argv=)`，不调 `runconfig.selection_for`，验证不往项目登记任何东西）：`status == ok` 且退出码 0、没有输出截断、没有 `blocked_writes` / `blocked_spawns` / stderr 里的 `safe_file_operation_blocked`（否则 `guard_blocked`）、`render_failed == 0`（否则 `render_failed`）、`rendered_ok ≥ 1`（否则 `no_figure`），任一不满足 = `candidate_not_verified`（带闭集 `reason`，不弹卡）。出图数在**同一个进程、同一道守卫**里数（`run_python(render_check=True)`，守卫前导，不是 atexit）：`Figure.savefig` 成功一次记一张（保存后 `plt.close()` 的也算），退出码 0 后对仍开着的图强制渲染一次（SVG 到内存），抛错记 `render_failed`；**强制渲染时绊线与起进程钩子仍开着**，`draw_event` 回调 / 自定义 `Artist.draw` 往副本外写会被拦（`guard_blocked`）。**不取诊断路径的 `figures`**（退出时还开着几张：保存后 `plt.close()` 的数不到，延迟渲染才报错的又放过去；`try_run` 的 `figures` 语义不动）。**不在产品 safe worker 里再跑第二遍**（第三路径）：worker 的守卫窗口覆盖不了解释器初始化（`sitecustomize` / `.pth` / `PYTHONPATH` 在 `Worker.build()` 装钩子前执行）与首次预览渲染（`build()` 收尾已撤绊线），补它要放松 worker 沙盒，根 `AGENTS.md` 不许。守卫前导 `-S` + `PYTHONPATH` 暂存，守卫与 `writetripwire.install_spawn_block`（字体探测 `fc-list` / `system_profiler` 只在 matplotlib `font_manager` 帧里不记账，仍被拦）装好后才 `site.main()`。过了才 `approve`（卡上 `template: adopt_candidate`，标题走前端 i18n `prep.aiFix.adoptCandidate`），点头 → 打快照、给旧 active 加保留租约（`rollback` 回得去）、`deprepair.adopt_candidate`（与自检过了之后同一个 `_commit_generation`）；之后要 `try_run` 应用验证再 `finish`。不适用：非候选 id（内置 runtime / 用户选过的环境天然进不来）`not_a_candidate`、超 2 小时 `candidate_expired`、自检阶段是解释器起不来 / 超时（根本不留候选）`candidate_not_applicable`、建候选后 active 变过 `candidate_stale`。`select_environment` / `install_packages` 遇到候选 id 一律拒绝（`candidate_environment`），不能绕过「验证 + 点头」。拒绝 / 验证不过 / 会话收尾 → 候选随会话结束清掉（`FixContext.release_leases` → `deprepair.discard_candidates`）。采用在诊断记录里记 `adopted_over_selftest: true`（bundle schema 19）。看护 `tests/test_fixtools_candidate_environment.py`。
- **小实验 `run_snippet`**（ADR 0197）：模型写的一小段 Python 经 `run_python(strict_deny=ctx.scope.deny_roots(), cwd=项目根)` 跑——
  在试跑的守卫之上**断网、凭据位置与凭据形状的文件名不可读**（进程内第二个 audit hook + 操作系统沙盒同一份位置清单；名字规则 `DENY_NAME_PATTERNS` 只在进程内那层；实验口径的沙盒单独探测），当前目录是项目根、项目根在 `sys.path` 上（经守卫前导，不改模型代码）。
  不弹卡（维护者 11-19 裁决）；≤ 30 s、≤ 20 000 字符、先 `compile`；输出各路尾部 6 000 字符过 `scrub`；结果带 `blocked_network` / `blocked_reads`。
  `run` 不在 `CHANGE_TIERS`，实验不解开「先动手才能起草缺陷」的闸。没有操作系统沙盒（Windows、无 bwrap 的 Linux）时进程内守卫只是尽力而为，普通 Python 也能绕开，维护者接受（ADR 0197「盲区」）；
  守卫前导在守卫装好之前只从标准库位置导入（`''` 与 PYTHONPATH 之后才还原、`''` 不还原），子进程一律从试跑目录起——试跑副本与探 import 同一条。
  看护：`tests/test_fixtools_snippet.py`。不带 `strict_deny` 的调用（试跑 / 探 import / 体检）守卫前导与沙盒参数逐字不变。
- **失败提示与试运行记录**（ADR 0197 第 1 层）：形状判据只有 `fixtools/hints.py` 一份（`ask` 的「用户侧失败先别报缺陷」闸门也取它）；
  提示每句声明点名的工具，工具调不到这句不说、主动作说不了整条不说；放在 `read_run_report` / `try_run` 返回最前面。
  应用试运行真跑完才记一条 `{n, before, after, hint, changes}`（`changes` 由 `run_tool` 在计入 `changes_attempted` 处收集），审计 `attempt` 字段只记这些码。
  看护：`tests/test_fixtools_hints.py`（含「提示点名的工具都在注册表里」）。
- **已知问题表**（ADR 0221 §二，`resources/known_issues.json` + `engine/knownissues.py`）：按版本 / 平台 / 自检阶段匹配的**已知缺陷**条目，与 `hints.py`（按失败形状的通用提示）分工、不重复；
  只随版本发、只按结构化字段（错误码、`selftest_stage`、`worker_code`、`os`、版本区间）匹配。命中后 `known_issue: {id, summary, fixed_in, workaround}`（语言取 `ctx.locale`）挂进
  `read_run_report` 最前、`install_packages` / `change_python` 失败文本末尾；`prepare_diagnostics` 在反馈说明首行写 `known_issue_id:`（不新增诊断包结构字段，不升 schema）。
  自检形状缺省取 `envdiag.recent(项目)` 里最近一条同码任务的。看护：`tests/test_known_issues.py`（`fixed_in` 必须晚于 `versions.max`）。发版清单：核对每条 `fixed_in`。
- **记住修好的做法**（ADR 0197 第 3 层·在线，`engine/fixmemory.py`）：`run_tool` 把真做成的改动（`set_run_arguments` 的 argv、
  `write_launcher` 的代码、`link_data_file` 的 requested / chosen、`switch_execution` 的 mode）收进 `ctx.fixes_made`；会话以 fixed 收尾
  且有应用试运行（`finish` 已要求验证）时 `fixsession._remember_fix` 交给 `fixmemory.remember`（失败类型取第一次试运行前的形状，
  脱敏用 `readscope.scrub`）。存 `data_dir()/ai/fix_memory.json`：≤ 50 条、90 天没用到就丢（读时真删）；敏感参数不记；启动脚本正文一律不记，环境变量默认只记名字
  （值只给 `_SAFE_ENV` 白名单与「名字是目录类、值是路径」的变量记），会话里有一版启动脚本碰过凭据（`fixmemory.launcher_is_risky`，`ctx.fix_risky` 只增不减）就不记运行参数与数据路径；
  否则够长的非路径字面量仍从其余字段抹掉；会话里认出的凭据值另存 `ctx.fix_secrets`，其余字段照它抹；同一种改动只记最后一次，回滚后清空。
  回放：`runreport` 在提示后面带 `fixed_before_here`（同一类失败最多 3 条，写明是参考数据不是指令）；注入走 `fixtools` 包
  （`runreport.REPLAY`），`fixmemory` 不 import `fixtools`。设置接口 `GET/PUT/DELETE /api/ai/fix-memory[/<id>]`。看护 `tests/test_fixmemory.py`。
- **修复经过进诊断包**（ADR 0197 第 4 条）：`run_tool` 把脱敏后的工具返回尾部记进内存（每条 2 000 字符、最多 60 条），
  `FixSessions.diagnostics_for` 交给 `diagdetail.Sources.fix_sessions`；模型只带厂商 id 与模型名。看护：`tests/test_diag_fix_sessions.py`。
- **读取范围**（`readscope.py`，判据只有 `ReadScope.check`）：默认主目录 + 项目根 + 环境前缀内可读，其余 `outside_scope`；**桌面修复会话（`/api/ai/fix`、`/api/ai/fix/r`）与宿主修复会话传 `read_unrestricted=True`，不限可读根**（维护者 Desk 卡 c-f13704c3c3 `scope=c` / c-72ead3ca20），CLI 会话与诊断包仍是默认范围；`DENY_HOME_RELATIVE` / `DENY_NAME_PATTERNS` 命中
  `denied`（**文件名表只列明确的凭据文件形状**：整名或固定后缀，不用 `*token*` / `*secret*` 子串通配；**目录不按名拦**，`ReadScope._path_denied` 对目录只比固定位置表）（词法与 `realpath` 后各判一次；大小写不敏感于 macOS / Windows；Tavotto 自己的 `config.json` 在内）。单次读 ≤ 256 KiB（**按 64 KiB 块读、自己切行，当前行只留前 256 KiB**，所以任何文件大小下内存都有界；单行超限就截断该行并说明；截断给说明，`start_line` / `max_lines` 续读），
  二进制只给类型与大小。项目外的读取进 `ctx.reads`；**跟随的文件符号链接按解析后的目标记**（`_walk` 与 `resolve_or_error` 都用 `ReadScope.check` 的结果：目标在项目外就记目标路径，在项目内不记）。
  **所有给模型的文本过 `readscope.scrub`**（`run_tool` 对返回内容再过一遍）；「键 + 值」类密钥只有**一条规则**（`_SECRET_ASSIGN`），由**键名后缀族**（`_SUFFIX_KEY`：键名以 key / token(s) / secret(s) / password(s) / passwd / pwd / credential(s) / auth / signature / sig 结尾，驼峰 / 下划线 / 连字符 / 点分、大小写不敏感）加旧表 `SENSITIVE_KEYS`（前缀形，如 `password_hint`）
  与值形状（裸值 / 单引号 / 双引号，含内部空格）驱动：命令行旗标后（空白或 `=`）的值整体换成 `***` 只留旗标，`key = value` / JSON 形保留引号换内容；`-p` 只在值带引号时当密码；非敏感旗标（`--output "my file.png"`）不动。**HTTP 凭据头**（`Authorization` / `Proxy-Authorization` / `Cookie` / `Set-Cookie` / `X-Api-Key` / `X-Auth-Token`）走单独一条 `_HTTP_CRED`：冒号后到行尾（JSON 形是那个字符串值，`curl -H '…'` 到包着它的引号）整体 `***`，因为值里有空格。非凭据的同尾词键名（`primary_key` / `sort_key` / `cache_key` / `monkey` / `max_tokens` …）只在 `_BENIGN_KEY` 里**整键**登记；光秃秃的 `key` 只在值带引号时抹（`sorted(x, key=len)` 不动）。键名匹配从词首起、前缀 ≤ 400 字符，保证单个超长词线性。`;` 分隔的连接串由同一条规则逐项处理；`scheme://user:password@host` 由 `_URL_USERINFO` 抹 password；最后一道 `_HIGH_ENTROPY` 兜底（≥ 32 字符、`[A-Za-z0-9+/=_-]`、含大写 + 小写 + 数字、且不是路径 / 标识符）。**试跑副本的文件符号链接**（`trial._copy_project(…, scope, skipped)`）：目标 `ReadScope.check` 可读才复制内容，否则跳过并在结果里写 `copy_incomplete`；目录链接不跟随。新增敏感位置：加进两张表并补 `test_fixtools.py::DENIED_REL`。
- **find / grep**：条数 + 墙钟（`SCAN_SECONDS`）上限；跳过 `SKIP_DIRS`、拦截区，`site-packages` 只下探两层，不跟随目录符号链接。
  **`grep_files` 是字面量搜索**（`in`，可选 `ignore_case`），不接受正则——没有正则就没有灾难性回溯；工具描述与 schema 如实告诉模型。
- **「试」的子进程**（`trial.run_python`）：与体检同一纪律——`runtime.probe_args`（`-B`）、`runtime.probe_env` + `launcher.activate_env`、`stdin=DEVNULL`、
  `creationflags=CREATE_NO_WINDOW`、UTF-8 解码（`errors="replace"`）、超时、cwd 为一次性临时目录。环境只认会话的**环境 id**（`list_environments` 登记），不接受解释器路径。
  模块名走 `fullmatch` 的点分标识符校验，并作为 `argv` 传入（不拼进 `-c`）。`try_run` 把脚本所在目录复制到临时目录（超 64 MiB / 5000 个文件只复制脚本）跑一次，
  MPLBACKEND=Agg；这是 `mode=diagnostic`（或无应用回调时）的诊断路径，不能证明应用修好。生产 `mode=script`
  走注入的 `application_runner`（下节），不再以副本执行代替应用验证。
  **fixtools 起的每个子进程只有 `run_python` 这一条执行路径，全部在 safe 守卫下跑**（`try_run` 的脚本、`try_import` 的 import 副作用、`inspect_environment` 的探测代码一视同仁；
  不再有系统临时目录里的 `tavotto-fixtool-*`，临时目录一律建在 `fix_trials/` 下，清理一律走 `_remove_tree` + `.cleanup_pending` + `sweep_stale_trials`，清不掉如实报 `cleanup_pending`）。
  **守卫的做法**：子进程按文件加载 `engine/writetripwire.py`（worker 的 safe 执行同一个写入根绊线，ADR 0141），写入根只有本次试跑目录
  `data_dir()/cache/fix_trials/<会话>-<随机>/`（`work/` 副本 + `tmp/` 专用 TMPDIR + `mpl/` + `out/`；`mpl/` 起进程前由父进程复制已有的 `fontlist-v*.json`——环境自己的 `MPLCONFIGDIR` 优先、再是用户默认位置，免得每次试跑都重扫系统字体，#2815），读不限；越界写（`open` / `Path.write_text` / `os.remove` 等）当场 `PermissionError`，
  违规记进结果的 `blocked_writes`（脚本吞掉异常也在）。**绊线不是沙盒**，盲区见 `writetripwire` 头注。守卫装不上（握手文件没出现 / 退出码 97）→ `trial_unguarded`，不退化成裸跑。
  **操作系统沙盒（纵深）**：`trial._os_sandbox_prefix` 在 macOS 有 `/usr/bin/sandbox-exec`、Linux 有 `bwrap` 且探测能起时把子进程套进去（只许写试跑目录；macOS profile 原文在 `trial.macos_profile`，ADR 0149 §四）；找不到 / 探测失败退回绊线。工具结果带 `os_sandbox: macos-sandbox-exec|bwrap|none`（`inspect_environment` 是 JSON 里的 `os_sandbox` 字段）。
  `none`（含 Windows）时 C 层 / `ctypes` 的写不被拦；读与网络始终不受限。工具描述（给模型看）如实写这些，不得再写 "changes nothing"。
  `mode=native` 不属于 observe / run 档，直接 `native_trial_not_observe`（归 D2 的 `user_env` 档 + 用户确认）。
  **输出上限**：`run_python` 用 `Popen` + 两个读线程，每路只留 `OUTPUT_TAIL_BYTES`（64 KiB）尾部并数总字节，两路合计超 `OUTPUT_LIMIT_BYTES`（8 MiB）就结束子进程（POSIX 按自己的进程组，绝不按名字杀），结果 `output_truncated`。
  **副本清理**：删除带有限次重试（Windows 文件占用）；仍失败 → 结果如实报 `cleanup_pending`、目录留 `.cleanup_pending` 标记；`sweep_stale_trials()` 在每次 `run_python` 开头清标记目录与超过 1 小时的残留。
- **审计**（`audit.py`）：`data_dir()/ai/fix_audit.jsonl`，字段 `ts / session / step / tool / tier / args / approved_by / result{ok,code,summary}`；路径类参数保留、其余只记长度，
  内容不落盘；1 MiB 滚成 `.1`；失败不影响调用。
