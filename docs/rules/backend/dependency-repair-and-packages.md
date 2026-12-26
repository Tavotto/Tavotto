# 受控依赖修复（ADR 0019，2026-08-27）

> 原文出自 `src/tavotto/AGENTS.md`「受控依赖修复（ADR 0019，2026-08-27）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_dependency_repair.py`、`tests/test_pypi_mirror_fallback.py`、`tests/test_pypi_slow_fallback.py`、`test_dependency_repair_e2e.py`、`test_package_management.py`、`test_package_lookup.py`、`test_environment_health_parity.py`、`test_dependency_plan.py`、`test_dependency_declared_roots.py`、`test_import_origin_static.py`、`test_import_origin_safety.py`、`test_import_origin_metadata.py`、`test_environment_coverage.py`、`test_user_environments.py`、`test_root_env_overlay.py`、`test_env_project_attribution.py`、`test_environment_adoption.py`、`test_environment_session.py`、`test_environment_autodetect.py`、`test_dependency_impact.py`、`test_dependency_scope.py`、`test_import_origin_user_specified.py`、`test_import_origin_cross_platform.py`、`test_import_origin_perf.py`、`test_import_origin_diagnostics_privacy.py`、`test_configured_interpreter_target.py`、`test_fixtools_candidate_environment.py`
> `src/tavotto/AGENTS.md`「必守要点」压缩前原文（2026-10-23，与正文同等有效）：内置 runtime 永不是安装目标；pip exit 0 ≠ 修好；用户显式决定过的环境不碰；环境建议纯读；环境覆盖度只有 `userenvs._probe_cache` 一份，授权检查会执行用户包、不宣称无副作用；来源解析默认零执行、来源事实不进诊断内容；默认准备/运行时自动检测、能跑就用，确认模式可选（ADR 0114 §六）；镜像回退见细则
> `src/tavotto/AGENTS.md`「主题」压缩前原文（2026-10-24，与正文同等有效）：受控依赖修复与包管理、联合依赖准备（ADR 0061）、Import 来源解析（ADR 0119）、PyPI 镜像回退（ADR 0111 / 0112 §二） → `dependency-repair-and-packages.md`
> `src/tavotto/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：内置 runtime 永不是安装目标；pip exit 0 ≠ 修好；用户显式决定过的环境不碰；来源解析默认零执行；镜像回退见细则

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 160
改到: `engine/depresolve.py`、`managedenv.py`、`deprepair.py`、`userenvs.py`、`rootenv.py`、`envadvice.py`、`projectenv.probe_environment`、`pool.mutating_environment`、`importscan.py`、`distmeta.py`、`depplan.py`
主题: 受控依赖修复、联合准备、来源解析、镜像回退 → `dependency-repair-and-packages.md`
必守要点: 内置 runtime 永不是安装目标；pip exit 0 ≠ 修好；用户显式决定过的环境不碰；来源解析默认零执行
-->

缺包时「一键装上并继续」。**动它之前先读 ADR 0019**——它是本仓库唯一一个会
往磁盘装第三方代码的子系统，边界比实现重要得多。

- **四个模块各是自己那件事的唯一出处**：`engine/depresolve.py`（import 名 →
  distribution 的可信解析 + 包名语法）、`engine/managedenv.py`（Tavotto 替
  项目管的隔离环境）、`engine/deprepair.py`（计划 / 安装 / 取消 / 验证 /
  记账）、`engine/pool.py` 增量（环境改动期间的 worker 生命周期）。
  全部纯标准库（Flask 父进程 import 链上）。
- **内置 runtime 永远不是安装目标**。它是「重装就能修」这条退路的前提。
  缺包时它只是触发器。安装目标只有三种：用户的项目 `.venv`（要明确确认）、
  Tavotto 受管环境（我们自己的，可删可重建），以及用户为这个项目选的项目外 Python
  （`TARGET_CONFIGURED`，ADR 0019 2026-11-15 修订：原地装、要明确确认、不被 `InstallGrant` 自动授权；
  判据唯一出处 `deprepair.configured_interpreter`，只在管理环境最近一代自检失败
  `deprepair.managed_selftest_failed` 时优先推荐，不接受任意路径）。
- **第三种目标不是安装目标（ADR 0044）**：项目里没有 venv 时，接手那一步
  （`pool.try_project_env`）会把 `pool.system_python_candidates()`——老链条第四、
  五级本来就枚举的系统解释器——逐个 `probe_environment(python, module)`，结果挂在
  失败结构的 `system` 键上；`deprepair.offer()` 把健康的列成 `system_interpreter`
  目标排在最前，**采用一个字节都不装**，走项目环境 PATCH（`scope=project` +
  `module`，采用时连缺的那个包再验一次）。它刻意不进 `TARGETS`，`create_plan`
  对它一律拒绝。**缺包时无提示自动采用（ADR 0107，2026-09-28 推翻原「不无感切换」；ADR 0114 起默认收回为「只建议」，
  下面这段是 `TAVOTTO_ENV_ADOPTION=auto` 兼容开关下的行为）**：项目里没有 venv、
  第一个健康者 `projectenv.auto_adoptable_system_candidate`（支持档 `AUTO_ADOPT_SUPPORT` = verified /
  unverified_but_compatible、`requested_module_ok is True`）、此刻的解释器是机器替用户挑的
  （`pool.machine_chosen_interpreter`，与跑前的门共用；项目记录那一半 `projectenv.record_allows_auto_adopt` 在
  `remember(only_if=…)` 写入锁里再判）、环境没在被改动、开关 `projectenv.auto_adoption_off()` 没关——五条全过，
  `pool._adopt_system_interpreter` 就 `remember(automatic=True, trigger=missing_dependency)` 并重跑，不发 SSE；
  任何一条不满足，照旧只是卡片上的候选（兜底）。探到了但
  不合格的（包有、Python 版本不支持 / 没 matplotlib / 起不来）单列
  `system_rejected`，界面要说出原因。offer 在渲染失败的响应路径上**不起任何
  解释器**——结论只读接手那一步的体检表。
- **跑前的门先找用户自己的环境（ADR 0079；ADR 0114 起「直接改用」收回为只建议，候选仍随载荷交给用户点，下面的
  `decide_environment` / `_auto_adopt` 是兼容开关下的行为）**：联合计划 `ready` 时，`deprepair.user_environment_offer()`
  拿 `engine/userenvs.discover()`（项目线索 / 登录 shell / Conda 全部环境 / pyenv 全部版本，只读磁盘记录）
  + 老链条系统解释器，逐个 `probe_environment(python, modules=缺的 import)`——**装齐按 import 判**，
  「环境健康」与「装没装齐」分开报；正缺包的解释器不体检。装齐的里按 `userenvs.rank()` 挑最好的
  （来源档位 → verified → Python 新），**此刻的解释器是机器替用户挑的**就 `remember(automatic=True,
  trigger=user_environment)`、发 SSE `engine.environment_adopted`；**换不换只在 `deprepair.decide_environment()`
  一处，且在解析解释器之前**：`preparation.plan_for` 拍快照之前、`pool.acquire()` 查租约（`is_mutating`）之前
  （`pool.ENVIRONMENT_DECIDERS`，锁外）——`gate()` 只读；正被改动（`envlease`）的环境不采用（Codex #522 两条 P1）；显式全局选择 / 为本项目挑过的 /
  明确选回默认 / 项目 venv / 干净机器一个都不碰（判据唯一出处 `deprepair._auto_adopt_allowed`）。
  公开载荷与 SSE **不带路径**（ADR 0053 §二），只带 `userenvs.env_id()`；SSE `engine.environment_adopted` 找不到已打开的项目时**不发**
  （以前以空 `pj` 群发、落到每个标签页，#606）；采用走 `PATCH
  /api/engine/environment {scope: project, user_environment: id, script}`，后端用自己的发现结果换回路径，
  找不到报 `user_environment_gone`；换回来之后按此刻的计划重新量装没装齐（`deprepair.recheck_user_environment`，
  不读也不写体检缓存；量的是 `missing` + `satisfied` 全部，不是此刻解释器的差集），缺就 `user_environment_incomplete`、
  计划算不出来就 `user_environment_unverifiable`，都不记（Codex #522 / #562 P2）。`pool.acquire()` 锁外窥视说能复用、
  锁内却要重建时出锁补上决定再来一遍，锁内起会话前再查一次租约；自动改用写记录用 `remember(only_if=…)`，
  「项目记录允不允许自动换」与写入在 `projectenv._decision_lock` 里一起判，判完到写之间落地的用户决定不会被盖掉。发现 / 体检缓存挂在 `projectenv.RESET_HOOKS` 上随 `reset_cache()` 一起清
  （`projectenv` 不 import `userenvs`：它要 import 本模块的体检）。`TAVOTTO_USER_ENV_DISCOVERY=0` 整个关掉，
  **测试进程默认关**（`tests/conftest.py`，否则用例结果随 CI 机器上碰巧装了什么而变）；`script` 可来自请求体，
  `discover()` 先过 `projectenv.contained_path()`，下游只用净化器回的值（CodeQL `py/path-injection`）。
  **Windows 发现补强与落选原因（ADR 0079 修订 2026-10-21，用户裁决「脚本默认在它原本能跑的环境里运行」）**：
  `.condarc`（`%CONDARC%` / `~/.condarc`）的 `envs_dirs` / `pkgs_dirs` 旁的根、PATH 里 `conda.exe` / `mamba.exe` /
  `micromamba.exe` 反推安装根（只 `is_file`，**不执行**）、PEP 514 注册表（`userenvs._windows_registry_pythons`，来源
  `windows_registry`，第 3 档）；`rank()` 第一把尺子是体检确认程度（确认能跑 > 没量到 > 确认跑不了），不碰「内置能跑就不换」
  （`runs_now` 分支）；被评估没选用的候选各有稳定码原因（`userenvs.REJECT_CODES`），在 `pool.EnvironmentDecision.rejected`，不带路径。
  看护 `tests/test_user_environment_windows_discovery.py`。
  **ROOT 叠加环境（ADR 0079 修订 2026-10-21 b）**：脚本 import 了 `ROOT`、且没有候选**裸起**就导入得了它时，
  `deprepair._root_overlay_entries` 把用户装的 CERN ROOT（`engine/rootenv.py`：`ROOTSYS` / Windows 卸载项 / 常见位置 / Homebrew
  Cellar；判据 = `bin/thisroot.(bat|sh)` + PyROOT 标志，纯 stat，**不执行 thisroot**，至多 8 个、组合用最新 2 个、至多 8 对）
  叠到候选解释器（含内置 runtime 与 Conda 环境——叠加层在激活增量之后叠）上用现有体检再量，`source=root_overlay`，标签 `Python 3.14 + ROOT 6.38`，
  与裸起候选进同一张表走 `best()`。叠加层 = `{"kind","root","version"}`，随项目记录持久化（`projectenv.remember(env_overlay=)` /
  `remembered_overlay`），环境变量每次起进程现算（`rootenv.apply_overlay`：安装根不再像 ROOT 就不叠），**最后**叠（内置 runtime
  摘了 `PYTHONPATH` 之后；`pool.launch_env`）；只进 Popen 的 env，**不进 `ExecutionSpec`**，带叠加层的解释器只走 Python 池
  （`WorkerdWorker` 拒收）；会话复用前核对叠加层（`叠加环境已变`）。**身份键 vs 代次键**：`rootenv.key_of`（只按路径）用于持久化 / pin / 候选身份 / `env_id` 对账，不随安装内容变；体检缓存键（`userenvs._cache_key`）与热 worker 复用（`env_overlay_key`）比的是 `rootenv.generation_of` = 身份键 + 安装内容指纹（`bin/thisroot.*`、版本头、`ROOT/_python_version.py`、`bin/cppyy/libcppyy*.pyd` 的 size + mtime_ns，纯 stat），原地升级 / 重新解压后旧结论与旧进程不再复用。`os.add_dll_directory` 返回的句柄必须被持有（worker 模块级 `_dll_dir_handles`、体检脚本模块变量）。身份是 `userenvs.entry_key` / `env_id(python, overlay)`
  （同一解释器裸起与叠加是两个候选）。运行之前不量叠加组合（`spec` 体检 `-I` 忽略环境变量），采用发生在用户点「运行」之后。
  落选原因多 `root_python_mismatch`（叠上仍 import 不了 ROOT：二进制包只配一个 Python 小版本）+ `root_version`（不带路径）。
  **Windows 真机修订（2026-10-21，ADR 0079 同名小节）**：`apply_overlay` 在 Windows 上设私有变量 `TAVOTTO_ROOT_DLL_DIR`（`rootenv.DLL_DIR_ENV`）与
  `TAVOTTO_ROOT_CPPYY_DIR`（`CPPYY_DIR_ENV`；`bin\cppyy` 里有 `types.py` 等同名标准库文件，**不许**进 `PYTHONPATH` / `sys.path`），worker 启动钩子 `worker._startup_dll_directory` 与体检脚本据此 `os.add_dll_directory` 并往 `sys.meta_path` 末尾装只认 `libcppyy` 的 finder
  （两处必须同做，否则体检把 DLL 没登记误判成版本不配；worker 里的变量名与 `rootenv.DLL_DIR_ENV` 对拍；py3.10 兼容）；
  `ROOT\_python_version.py` 的 `_root_python_version` 静态读出 `build_python`，与底小版本都已知且不同 → `overlay_candidates` 给组合打
  `overlay_reject`（`root_python_mismatch`），没有 C++ 工具（`rootenv.msvc_available`，vswhere，有界超时）→ `root_needs_msvc`，均不起进程；
  发现多 `PATH` 里含 thisroot 的 bin 与家目录 / 桌面 / 下载下一层的 `root*`（及 `root*\root`）；`RVersion.hxx` 宏合成版本。
  看护 `tests/test_root_env_overlay.py`。
  **映射不到包名的 import 也触发（ADR 0079 修订 2026-09-25，QA ENV-08-B1）**：计划 `nothing_needed` 但有无条件
  `unknown` 时，先经 `deprepair.unknown_imports_missing` → `userenvs.imports_missing` 在此刻的解释器里量一次（同一条体检、
  同一个缓存；内置 runtime 按 worker 的 `child_env()` / `child_args()` 量，`probe_environment(bundled=True)`）；只有**确实**
  import 不到（`modules_ok` 为 False，量不出不算）才做同样的发现 / 评估 / 自动改用，offer
  多带 `unknown_missing`（只有 import 名）。条件式 import 不在 `unknown` 里、不触发；仍然绝不安装；`gate()` 不因此弹框
  （没有可装的），用户决定过的照旧不碰。
- **体检的启动条件与 worker 对齐**：`probe_environment` 不带 `-I`、env 原样继承
  （`execspec.worker_argv` 起用户解释器就是这样），cwd 换成空临时目录挡住
  父进程 cwd 进 `sys.path[0]`。以前的 `-I` 关掉了用户 site 与 `PYTHONPATH`，
  `pip install --user` 的科学栈在体检里「不存在」而 worker 里明明 import 得到。
- **只读探测不写字节码、Tavotto 自己的环境不往数据目录外写缓存**（2026-09-28 Windows 实测）：起解释器做
  体检 / 探测的每个入口都带 `runtime.probe_args()`（`-B`；理由在它的 docstring：`-E` / `-I` / `._pth` 下
  环境变量不算数，且 `-B` 不改 sys.path / site / env，上一条的对齐不变），`deprepair._run` / `_run_lookup`
  这两个只读执行器在解释器后面统一插；插件的 `server.py --health` 还会起孙进程（resolver 探候选、问引擎版本），
  `codexinstall` 跑它与 `launcher_starts` 时另带 `PYTHONDONTWRITEBYTECODE=1`（`_health_env()`：`-B` 不传给孙进程），
  插件里那几个探测自己也带 `-B`。Tavotto 自己建的解释器（`runtime.is_owned_python`：只认数据目录下 `OWNED_ENV_DIRNAMES` 那几个目录——
  数据目录可以是 `$HOME` 这种不专用的祖先，那下面的 `~/.pyenv` 不算；受管环境各代、
  worker-env、私有 Python）起子进程一律 `runtime.owned_env()`：`PIP_CACHE_DIR` → `<data_dir>/cache/pip`（只改
  位置，用户 pip 配置照常生效、`no-cache-dir` 照常压过它）；`MPLCONFIGDIR`（`runtime._owned_mplconfigdir`）
  保留用户已有的配置、缓存不在数据目录外新建：他的 matplotlib 目录在就沿用（里面可能有 matplotlibrc / stylelib），
  没有就 `<data_dir>/cache/mpl`；Linux / FreeBSD 上配置与缓存是两个 XDG 目录、分别判断（#723）——只有配置目录时
  改到 `<data_dir>/cache/mpl-userconfig`（符号链接指回他的 matplotlibrc / stylelib），只有缓存目录时 `cache/mpl`；
  不改 `XDG_CACHE_HOME`（会搬走用户脚本里其它库的缓存）。Linux 的 `fc-list` 不读 `MPLCONFIGDIR`，
  `runtime._owned_fontconfig_env` 给 owned / bundled 子进程单独设 `FONTCONFIG_FILE`：先放
  `<cache>/fontconfig` 缓存候选，再 include 原配置（未设置时为 `fonts.conf`；显式空值只加缓存、不加载配置），字体目录、别名与 XDG 配置仍由
  fontconfig 原样读取；Windows / macOS / 用户解释器不变，自定义 `FONTCONFIG_SYSROOT` 原样保留。
  缓存不可写时不覆盖原配置、不中断字体发现。看护 `tests/test_fontconfig_cache.py` 用私有配置强制冷缓存，
  与真实 `fc-list` 对照、验证用户字体 / 别名与跨平台不变。Codex 插件自管运行时的 venv（`<配置目录>/mcp-runtime/venv`，
  `runtime.PLUGIN_RUNTIME_DIRNAME`）也算 Tavotto 自己建的（#733），但它不在数据目录里：缓存根是它旁边的
  `mcp-runtime/cache`（`runtime._owned_cache_root`；删掉 `mcp-runtime` 即卸载干净），插件 `--provision` 的 pip
  用同一个目录（`server.provision_env()`，两侧由 `test_the_plugin_runtime_cache_dir_is_one_path_on_both_sides` 对拍）；worker 的
  三条 spawn 路径只从 `pool.worker_env()` 取。用户的环境原样继承。看护 `tests/test_probe_leaves_no_trace.py`
  （PYTHONPATH 上的 `sitecustomize` 当传感器、先证明它是活的；新增入口就在 `_PROBES` / `_OWNED_SPAWNS` 加一行）。
- **体检的主语是 worker 的启动导入链**（#435）：`_PROBE_SRC` 执行的是 `worker.py`
  这个文件本身（`spec_from_file_location` + `exec_module`，目录由 `projectenv.ENGINE_DIR`
  给，用例可指到假引擎目录），不是一份手抄的 `figcapture, manifest, overrides` 清单——
  清单只在写下的那一天与 worker.py 相同，而 worker 还要 `matplotlib.figure`（→ Pillow）、
  `figsession`、`wireproto`；也**不是 `import worker`**：那个解释器的 sitecustomize / .pth
  若已经 import 过一个不相干的顶层 `worker`，import 语句拿到的是缓存里那一个、体检就绿了
  （评审 #443 第十轮；真 worker 是 `python worker.py` 起的，与体检一样执行的是文件）。
  matplotlib 在、worker 起不来单独成码 `project_env_worker_import_failed`（`error`
  带断在哪一句），与「没有 matplotlib」是两条出路。**全局「渲染环境」
  （`PATCH /api/engine/environment` 不带 scope）与项目路径走同一份体检**，
  只是回给界面的 code 不同（`interpreter_unsupported_python` /
  `interpreter_no_matplotlib` / `interpreter_worker_import_failed` /
  `interpreter_unusable`）；路径先绝对化（`os.path.abspath`，**不 resolve**——venv 的
  python 是软链接，落到真身就丢了 venv）再体检、再存：相对路径按 Flask 的 cwd `is_file()`
  判得过，体检却在空的 scratch 目录里 spawn，ENOENT 会被报成 `interpreter_unusable`
  （评审 #443 第十四轮）。以前全局只问一句 `import matplotlib`，Python 3.9 或
  Pillow 的 DLL 坏了的 Conda 都能被存下来，第一次渲染才以「渲染进程退出」收场。
  看护：`tests/test_environment_health_parity.py`。
  解释器去重 / 缓存键**按路径字符串不 realpath**（`.venv/bin/python` 是指向基础
  解释器的软链接，realpath 会把 venv 与它的基础 Python 判成同一个）。
- **import 名不是包名**。只认 `project_declared` / `curated` 两档高置信解析，
  外加用户手填的 `user_specified`。**没有「同名试试看」这一档**——那是抢注
  攻击的入口。依赖声明只读：不改 requirements.txt / pyproject.toml，不
  `pip install -r`。
- **表外 import：预填 + 用户确认（Import Origin PR5b，维护者裁决 C1，#864 关闭）**：`depplan` 对「纯粹的表外名」（`origins[].reason ==
  distribution_unresolved`、没有可信安装名、覆盖度没说能 import / 导入失败、静态索引名字层读全）给 `origins[].suggested_distribution`
  （`depresolve.suggest_distribution`：规范化的 import 名；撞 curated 的 import 名 / 包名 / `SAME_NAME` / 备选发行包、标准库、过不了包名语法的不给——
  复用现有的表，没有新表）。**预填不是来源**：不进 requirements / `INSTALLABLE_SOURCES`、不自动装。用户接受（可改）后经
  `POST /api/engine/dependencies/plan {user_specified: {import 名: "包名[约束]"}}` → `create_joint_plan(user_specified=)` →
  `depplan.plan(user_specified=)`：只收 `_specifiable` 的 import，包名与约束过 `from_user_input` 的严格语法（语法错
  `package_requirement_invalid`，不是表外名 `dependency_install_not_allowed`，不静默丢弃），进 `missing` / `requirements`
  （`resolution_source=user_specified`）并列在 `JointPlan.user_specified`；hash 模式下整份 `dependency_hashes_incomplete`。影响披露
  `impact["user_specified"]` 标明「用户指定、未经可信来源核实」。目标只有受管环境 / 项目 `.venv`，bundled runtime 永不是目标。
- **装后核验「发行包与版本」（PR5b）**：每一次联合安装（受管换代 / 用户 venv 原地 / 单包 / 重建同走 `_run_generation` 或 `_run_joint_in_place`）在
  `_verify_imports` 之后跑 `_verify_distributions`：`target_facts(use_cache=False)` + 同一刻读的 `static_index` 重读，计划里每个要装的发行包
  已出现且版本满足自己与 constraints 的约束，`record` 里每个 (import, 发行包) 的发行包确实在 `Index.lookup` 的未遮蔽候选里。不一致 =
  `dependency_import_still_failed`（既有码，`extra["imports"]` 是 `DIST_*` 原因码；受管环境旧代保留，用户 venv 原地装不可完整回滚照旧披露）。
  判不出就别判：非用户指定的 import 没有任何发行包认领它 / 读不出 = 跳过；**用户指定**的包读不出它提供什么就不放行（`DIST_UNVERIFIABLE`）。
- **执行期过期检查还要覆盖层里的名字（#932）**：`JointRepairPlan.names_digest` / `install_names_digest`（`depplan.provider_digest`：计划用到的 import 名在
  静态索引各层的提供状态）在 `prepare` 重量事实后与形成计划时比，不一致 `repair_plan_stale`；只记计划用到的名字，无关包的安装不让计划过期。
- **包名语法是安全边界不是输入校验**：`shell=False` 挡不住 pip 自己把 `-r` /
  `--index-url` / `--target` 解析成选项。白名单语法在
  `depresolve.parse_requirement`，安装前在 `_pip_install` 里**再验一次**。
- **计划绑定，不是 `confirmed=true`**：plan（说清楚装什么装到哪）与 install
  （只发 plan_id）分两步；执行端一个字节都不从请求体里读，且执行前重算环境
  指纹（`repair_plan_stale`）。没有计划 → `dependency_install_not_allowed`——
  这个 code **只**留给「没有计划 / 计划不属于这里 / 目标不合法」三种没有用户
  意图的情形（#466）；「同一环境同一需求这一轮已经装成功过」是
  `dependency_already_attempted`，「目标环境里已经 import 得到」是
  `dependency_already_present`，各自有各自的话。`_attempted` 只在 **pip 退出码
  为 0 之后**登记：它挡的是「装完还缺、再装还缺」，pip 没跑成（断网 / 取消）
  的那次允许重试——写在 pip 之前的话，失败文案说「检查网络后重试」，重试撞到的
  是「已经试过了」。`create_plan` 查一次之外，**租约在手、解释器已知之后 pip 之前
  再查一次**：两个页签各自形成的计划都有效（指纹看不见 site-packages），A 装成功后
  B 不该再跑一遍。**受管环境那条路同一条纪律**：单包修复经代事务走，键随
  `_GenerationJob.attempted` 交进去、在代事务里 pip 退出码 0 之后才登记——以前登记在建代之前，
  私有 Python 下载失败 / 取消 / 断网的那一次也算「装过」，重试撞 `dependency_already_attempted`
  只能重启（2026-09-28 Windows Server 2025 冻结包实测；看护
  `test_a_failed_private_python_download_leaves_the_managed_requirement_retryable` /
  `test_a_failed_managed_pip_run_leaves_the_requirement_retryable` /
  `test_a_successful_managed_pip_run_still_blocks_the_same_requirement`）。单包修复的终态进度（failed / cancelled）
  带 `retryable`：pip 跑成之后才取消 / 失败的为 false，界面不给必败的「重试」
  （`test_the_terminal_progress_says_whether_the_same_requirement_can_be_retried`）。
- **界面上受管环境是一次授权**（2026-09-28 用户裁决）：后端仍是 plan → install 两步（§四的机制面不变），
  `DependencyRepairCard` 在受管目标下把确认页的全部要素先说出口（装什么 / 联网 / 隔离环境、不改源码与现有
  环境 / 私有 Python 版本与体积或已缓存），点一次 `depRepairStore.installNow` 连发两步；后端算出的计划超出
  卡片说过的（`planMatchesDisclosure`：目标 / 需求串 / 私有 Python 只许更少）就停在确认页。项目 `.venv` 与
  「指定安装包」仍先到确认页（ADR 0019 §八）。失败 / 取消后卡片就地给「重试」，只对
  `RETRYABLE_REPAIR_CODES` 里的 code（理由写在表旁）。素材库「脚本」行缺包时给**同一张**卡片（offer 是
  `probe._error_from_worker` 挂的同一份 `deprepair.offer()`），装好后 `depRepairStore` 重跑那一行。
- **全局显式解释器生效时不提供任何目标（#465）**：`TAVOTTO_WORKER_PYTHON` /
  设置里指定的解释器只要**存在**就压过 `pool.resolve_worker_python()` 第 3 档
  （ADR 0018 §四），而自动接手、采用系统解释器、装进项目 `.venv` / 受管环境最后
  都写在那一档——那时提供安装等于让用户真的联网装一遍、装完渲染照样缺。判据
  唯一出处 `pool.explicit_worker_python()`（与 `resolve_worker_python` 同一份，
  指向不存在路径的设置不算生效；**`bootstrap.install()` 写进 config 的自建 venv 不算
  显式选择**——它是自动决策，作为 `managed_venv` 候选留在老链条里、排在自身之后
  系统链之前（config 那条同路径时**不占**「用户指定」的靠前槽位，去重留的是第一次
  出现的位置），不压项目级环境、也不会让卡片走到「清掉它」）；载荷只从
  `deprepair.pinned_payload()` 出
  （`{python, source, variable}`，`variable` 是 `env_override` 时**供值的那个**变量名，
  旧名 `MM_WORKER_PYTHON` 供的值要点它的名）。`offer()` 回
  `code=dependency_interpreter_pinned` + `pinned` 且 `targets` 为空；`create_plan()`
  拒绝；**`install()` 在租约（`pool.mutating_environment`）里再复查一次**——环境
  指纹只看目标环境，确认窗口里从别处钉上的全局解释器它看不见，不复查 pip 照跑；
  而全局解释器的改动（`PATCH /api/engine/environment` 全局档）必须经
  `envlease.unless_mutating()` 走、与租约同一把锁互斥：先钉上 → 复查看得见，先拿到
  租约 → 改动 409 `environment_mutating`。租约之前查没有用（查完到拿到租约之间照样
  能钉）。复查不过计划一并作废（后端是边界，不靠按钮）。界面按 `source` 给出口：`configured` 一键「恢复自动检测」
  （清全局设置 + 重排失败的渲染），`env_override` 按 `variable` 点名要清哪个变量、
  然后重启。**不改优先级本身**——「项目显式 > 全局显式」是
  ADR 级的另一个问题。
- **重建受管环境的进度 id 每次一个**（#606）：`REBUILD_PROGRESS_ID_RE`（32 位小写十六进制）由发起方在发请求之前生成、
  `POST /api/engine/environment/managed/rebuild {progress_id}` 交上来，`claim_rebuild_progress_id()` 在锁里
  校验 + 占用（格式不对 / 已被占用 → `invalid_progress_id`）并先记一格 `preparing`，**校验通过之后端点才清项目状态**；
  没给 id（升级前的前端）用旧的固定 `managed-rebuild`，同一时刻只许一次（在跑 → `environment_mutating`）——前端 POST 在网络层失败时拿同一个 id 问
  `GET /api/engine/dependency/state` 分得清「已经起了」与「没到后端」。以前固定 `managed-rebuild`，两个项目同时重建时进度分不清。
  格式是前后端同源对（`tests/golden/rebuild_progress_id.json`）。
- **pip exit 0 不等于修好了**：验证三层——import 那个包 / import matplotlib /
  **真起一次 worker 跑通 build**（`deprepair.worker_self_test`，argv 走
  `execspec.worker_argv` 那一份，不另拼）。
  `worker_self_test(python, *, probe=None)`：修复会话的 `run_environment_selftest`（ADR 0221 §五）传一个 dict 进来，
  build 请求多带 `selftest_probe: true`（worker 才在**成功与失败**的回复里多回 `selftest_zones` / `selftest_fidelity`，
  见 `worker.selftest_probe_facts`），并把 `reply` 与 stderr 尾部（自检临时根已换成 `<selftest>`）写回这个 dict；
  不传 = 请求与返回逐字节同旧（看护 `tests/test_fixtools_environment_selftest.py`）。
- **自检没过的候选代（ADR 0221 §四，2026-11-29）**：只在**修复会话发起的**换代（`change_python` → `pyversionfix.apply_python_change(keep_candidate=…)` →
  `deprepair.prepare(keep_candidate=…)` → `_GenerationJob.keep_candidate`，值 = 租约 owner `fix:<会话 id>`）里，`_run_generation_locked`
  自检失败（阶段 `error_reply` / `no_reply`，`envcandidate.APPLICABLE_STAGES`；`spawn_failed` / `launcher_unavailable` / `timeout` 没有东西可验，照旧不留）
  时**在换代租约里**就 `_keep_candidate`：加 `envlease` 保留租约（`_generation_in_use` 认它，所以事务开始与提交后的 `retire_unused` 不删它）、
  manifest 代记录多 `candidate_after_selftest` / `candidate_at`（`state` 仍 `incomplete`、`incomplete_reason` 仍 `REASON_SELFTEST_FAILED`，
  `managed_selftest_failed` 照读）、进 `envcandidate` 登记簿（内存）。不切 active、不进池、别的项目选不到（代目录按项目分）；
  界面 / 其余路径 `keep_candidate` 为空，行为逐字节不变（照旧在下一次 `retire_unused` 时删）。**收尾**：`FixContext.release_leases()`（会话任何一种收尾）
  → `deprepair.discard_candidates(owner)`：放租约、摘登记簿，再在 `pool.mutating_environment(受管 key)` 里调 `managedenv.retire_unused`
  （**必须在换代租约里**：租约外的 `retire_unused` 会把别人正在建的一代也删了；拿不到租约就留给那次事务自己的清理）。超过 2 小时
  （`envcandidate.TTL_S`）`_generation_in_use` 不再认它的保留租约，`verify` / `adopt` 拒绝（`candidate_expired`）。**采用**：
  `deprepair.adopt_candidate` 在换代租约里复查（还在册、active 没变过，否则 `candidate_stale`）后调 `_commit_generation`——
  自检过了之后的那段提交（`managedenv.activate` + 记账 + 记住环境 + 作废 worker + 清缓存 + 清旧代）已抽成这一个函数，两处共用、没有第二份——
  再在诊断记录里写一行 `adopted_over_selftest: true`（bundle schema 19）。看护 `tests/test_fixtools_candidate_environment.py`。
- **安装期间那个环境上不许有 worker**：`pool.mutating_environment()` 先把该
  解释器上的会话全停、并让 `pool.get()` 拒起新会话（`environment_mutating`）。
  锁的粒度是**一个环境**，不是全局。装完 `pool.invalidate()` 点名作废——
  磁盘上多个包不会让已经起来的解释器看见它。
- **用户环境上的安装只进不退**：本轮禁止任何自动 `pip uninstall`。取消之后
  对用户 `.venv` **不假装完整 rollback**，如实说「可能已发生部分修改」；
  受管环境标 incomplete、下次重建。**受管环境的联合安装例外地可撤销**（ADR 0239 D4-3，见下条）：撤销不是 `pip uninstall`，是整代切回。
- **撤销一次受管安装 = 切回被取代的那一代**（`deprepair._GenerationJob.undoable`，只有联合准备的界面路径为真；修复会话 / 重建 / 单包修复 / 包管理首装不登记）：
  `_commit_generation` 在 `managedenv.activate(..., undo=)` 的**同一次 manifest 提交**里登记 `undo = {generation（被取代的代，首代为空串）, to, at, names, ledger（安装前的账）, remembered（安装前的项目环境决策）}`。
  上一代存在但不是 ready / 解释器不在就不登记（宁可没有撤销，也不留切不回去的承诺）。`managedenv.retire_unused` 不删登记保着的那一代；
  登记**只对 `active == to` 且未过 `UNDO_TTL_S`（30 分钟）成立**——下一次换代（`activate` 不带 undo 即摘掉上一份）、原地改包（`_run_package_job` 成功后 `clear_undo`）、过期都使它作废，
  被保的旧代随后由 `retire_unused` 回收（提交后另起一个守护定时器在期满时回收，进程退出则留到下次换代）。
  `deprepair.undo_install(project)` 在换代租约（`mutating_environment`，`shutdown=False`）里重读登记、拒绝有 worker 在用（`pool.retire_idle_workers_using`：同一把 `pool._lock` 里**先立 `_evicted` 再判在用**，判出在用就整体放弃、牌摘回原样，否则摘出池；「在用」= 有请求在飞——EngineWorker 的 `lock` 被持有、WorkerdWorker 的 `hold()` 计数 > 0（其 `lock` 只是不持有的兼容占位）。取会话的租约 `ACQUIRE_LEASE` **不算**在用：普通渲染每次取会话都立、命中缓存就不发请求，拿它判会让跑完脚本 30 秒内的撤销全被拒。「取到了、还没发」的窗口在句柄上关：请求方先占（拿 `lock` / 进 `hold()`）再看 `_evicted`，与这里先立牌再判成对，迟到的请求一个字节不写、带 `extra["evicted"]` 换会话重来；重取前先 `envlease.wait_while_mutating` 等撤销事务交出环境租约（至多 60 秒，LRU 淘汰不占租约、立即返回），否则重取会撞上 `environment_mutating`，交接之后才落在撤销后的环境上）→ `dependency_install_busy`、
  **「忙」不立即拒绝**（#3134）：图刚出来时应用自己的渲染 / 环境检查还在飞，用户并没有在跑脚本；`undo_install` 在 `UNDO_IDLE_WAIT_S`（8 秒）内等它过去再试，仍忙才回。等待在换代租约之外、用只读的 `pool.busy_workers_using` 看，不许拿着租约等，也不许靠反复调 `retire_idle_workers_using` 来等（会反复立 `_evicted`）；
  有换代 / 包操作 / native 会话 → `busy` / `in_use_by_native`（后者立即拒绝），登记失效或上一代解释器已不在 → `managed_install_undo_unavailable`（都零副作用）；
  通过后收掉新一代上的空闲 worker、`managedenv.revert_generation`（`active` 退回、账恢复、摘登记，同一次写）——首代撤销 = `active` 清空、状态 incomplete（「没有受管环境」，再装时照常建第一代）——
  然后项目环境决策仅在仍指着被撤销那一代时恢复成安装前那份、`pool.reset_worker_python` / `invalidate_project`、回收新一代。端点 `POST /api/engine/environment/undo-install`（无请求体）。
  准备报告的 `managed_install`（「已为本次运行安装 …」）在换代提交那一刻记进内存里的进度记录（`deprepair.managed_install_notice`），报告投影只读它、轮询零 I/O；
  前端撤销被拒时只有「忙」（`dependency_install_busy` / `environment_in_use_by_native_session`）保留胶囊、说「请在运行结束后再撤销」，登记失效才收走。
  看护 `tests/test_managed_install_undo.py`、`tests/test_workerd_pool.py`（迟到请求不发）、`web/src/components/notificationRail.test.tsx`。
- **隐私**：安装日志两道脱敏（pip 特有的 index 地址与 URL 凭据归
  `deprepair._sanitize`，路径与密钥走 `diagnostics.redact_text` 那一份）；
  诊断只记 `custom_package_index: true/false`，**绝不记地址**。本轮**没有加
  遥测事件**（EVENTS 扩容要升 CONSENT_VERSION 并让所有人重新同意，理由见
  ADR 0019 §十二）。
- **PyPI 镜像回退（ADR 0111，2026-09-29）**：四条装包路径都经 `_run_pip_install`（两条 argv 出处
  `pip_install_argv` / `pip_install_joint_argv` 各多一个只在这里传的 `index_url`，默认 argv 一个字节不变）。
  先按官方 / 用户配置跑；**仅当** `mirror_retry_warranted(code, user_package_source(python))`——code 是
  `dependency_network_unavailable`（pip 退出码非零 + 网络特征；退出码 0 不算）且这个环境没有用户自配源
  （pip 自己解析出的 install 选项里有自定义 index-url〔不是 PyPI 默认〕· extra-index-url · no-index · find-links；问不出来按
  「配过」）——才带 `--index-url PYPI_MIRROR_URL`（清华 TUNA，固定一个）**再跑一次**，不再换。日志一行写明、
  进度记录顶层 `pypi_mirror`——**只在镜像那次 pip 真起来之后**（`_run_pip(on_started=)`）才记，起之前取消 / 起不来都不记。联合准备（跑前准备弹窗那条路，原地 / 换代两种）与单包修复、包管理**同一个字段、同一层**（进度记录顶层），先记字段再写日志那句，带说明的第一个快照（`installing`）就已带着它。`custom_package_index` 仍只服务诊断（只问 index、只回真假）。看护
  `tests/test_pypi_mirror_fallback.py` + `tests/test_dependency_repair.py::test_the_managed_generation_records_the_mirror_on_its_progress`。
  包查找（`pip index versions`）：联网类失败（输出判为 offline 或超时）且 `mirror_retry_warranted(...)` 放行时，用同一个
  `PYPI_MIRROR_URL`（`pip_index_argv(..., index_url=)`，只认这一个值）再查一次；镜像那次另有预算
  `LOOKUP_MIRROR_TIMEOUT_S`，整个查找受 `LOOKUP_TOTAL_S` 约束，余量不足 1 s 就不起。放行判据问的是 `pip index` 命令**自己**的生效选项（`lookup_package_source` / `PIP_INDEX_OPTIONS_PROBE`；`[index]` 节只对它生效，装包路径仍用 install 那份），探测超时 = min(`LOOKUP_SOURCE_PROBE_S`, 剩余预算 − 1 s)，剩余不足 2 s 连探测都不做，探测失败 / 超时 = 问不出 = 不换源。未找到 / 解析失败 / 用户自配源都不重查。
  看护 `tests/test_net_failure_split.py`。
- **联网失败原因（`net_cause`）**：装包终态为 `dependency_network_unavailable` / `dependency_install_timeout` 时，
  `_emit` 按最后包源写闭集顶层字段 `net_cause`：`tuna` → `official_and_mirror`（官方和镜像都没连上），`user_config` →
  `user_source`（用户自配的源连不上，没有换源）；其余不带，界面用通用一句。界面 `repairShortMessage(code, notFound, netCause)`。
- **自管 pip 子进程的 UTF-8**：`runtime.pip_child_env`（只在 `is_owned_python` 时补 `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`）
  用在 `_run_pip` / `_run` / `_run_lookup`。**不进 `owned_env`**——它同时是用户脚本 worker 的环境来源。
- **慢 / 超时也换源、预算共用、结局进日志（ADR 0111 的 2026-09-29 修订；决策全文在 #744 带来的 ADR「自动测速选源」§二 / §三）**：`_run_pip_install`
  **开始之前**问一次 pip（`user_package_source`：在目标解释器里跑 `PIP_OPTIONS_PROBE`，让 pip 自己把 `pip install` 的
  选项解析一遍——配置文件覆盖顺序、`[install]` 压 `[global]`、`PIP_CONFIG_FILE`、`PIP_*` 都由 pip 按装包时的规则算，
  `download.index-url` 自然不算；不再读 `pip config list`，它的打印顺序不是覆盖顺序，#767），定下这次的
  包源（闭集 `PIP_SOURCES`：pypi / user_config / unknown / tuna，进 app.log 与进度顶层 `pypi_source`，不含地址）。只有 `pypi`
  时第一次尝试带 `_PipWatch`：pip 的 `Downloading <x> (<大小>)` 那一行出现后过了 `PIP_SLOW_GRACE_S` 且超过「大小 /
  `PIP_SLOW_BPS`」还没下一行（这个文件的速度**一定**低于阈值）、或联网阶段连续 `PIP_STALL_S` 没有新行（装的阶段不测）、或用到
  「总预算 − `PIP_MIRROR_RESERVE_S`」——`_run_pip` 杀掉 pip、回 `dependency_install_timeout`，`mirror_retry_warranted` 对它同样
  放行（没自配源时）。`INSTALL_TIMEOUT_S` 是两次尝试**共用**的总预算（`_run_pip(deadline=)` 传同一个时刻），最坏 15 分钟见结论。
  每次尝试的结局一条日志（`pip install 完成 / 失败：<code>（包源 <源>）`），换源一条 WARNING（理由闭集 `PIP_SLOW_REASONS` +
  网络 / 超时）；四个线程入口的失败终态各一条 `<入口>失败：<code>（包源 <源>）`（`_log_repair_failure`）。
  看护 `tests/test_pypi_slow_fallback.py`（真 pip 对两个本地简单索引：慢 / 卡住 / 连不上换镜像、用户配过源不测速不换、
  `[download]` 节不算、两次共用预算、镜像回错字节 pip 拒绝、判据单测、四个入口的失败日志）。
  已知缺口（不在本条范围）：索引回 5xx 时 pip 的输出只有 `from versions: none`，被分成 `dependency_not_found`、不触发回退。
- `deprepair` 里每个 `ERROR_*` code 在两种语言里都要有文案——
  `engine.repairError.<code>` 或 `backend.<code>`，与卡片 `repairCodeMessage` 的查法
  同源（`test_every_repair_code_has_text_in_both_languages`，常量名从 AST 取、值从
  模块取）：`test_error_codes.py` 不扫 `RepairError`，这张表以前只有反向的死键门禁。
- 看护：`tests/test_dependency_repair.py`（十五条负向反证）+
  `tests/test_dependency_repair_e2e.py`（真建 venv、真跑 pip、真起 worker、
  真出图；不联网靠手工 wheel + `PIP_FIND_LINKS`/`PIP_NO_INDEX`）+ web 的
  `DependencyRepairCard.test.tsx`。
- **包管理（ADR 0038，2026-09-02）住在同一个模块的 §包管理**，没有第二套
  执行器：`create_package_job(project, op, spec)` → `run_package_job(job_id)`
  两步（签名里**没有解释器参数**，目标只有受管环境；作业绑项目 + 环境指纹）；
  `_run_pip` 是 install / uninstall 共用的流式执行器，`pip_install_argv(..., upgrade=)`
  默认 argv 一个字节没变、`--upgrade` 只给 update；`pip_uninstall_argv` 带 `-y`
  （确认在界面上）。**「内置」= `BASE_PACKAGES` + 目标环境里现算的依赖闭包 + pip**
  （`inventory()` 一次子进程读 `importlib.metadata`，`protected_distributions()`），
  卸它一律 `package_protected`；卸载作业把账上的依赖者交回去让界面二次确认。
  改动前后各记一份 freeze 快照（`managedenv.record_snapshot`，不是回滚）；改完必须
  `probe_environment` + `worker_self_test` 仍过，否则标 `incomplete`。端点
  `GET /api/engine/packages`、`POST …/plan|run|cancel`、`GET …/job`，进度 SSE
  `engine.package`。看护 `tests/test_package_management.py`（45 条，含离线真安装）。
- **包查找（ADR 0038 的 2026-09-07 修订）是这一页唯一会出网的动作**：
  `GET /api/engine/packages/lookup?name=<pkg>` → `{name, versions, latest,
  installed, source}`，`lookup_package()` 只读、一个字节都不装。**走
  `pip index versions` 而不是直连 pypi.org 的 JSON**——查找必须问安装会问的那个源
  （镜像 / 内网 index / 代理都由 pip 的配置说了算），而 numpy 的 pypi.org JSON 有
  几十 MB、10 s 读不完（实测）。`pip_index_argv` 是唯一出处、逐字节钉住；
  **`--retries 1` 是判据的一部分**：`--retries 0` 时「连不上索引」与「索引上没有
  这个名字」的输出逐字相同，离线就再也认不出来。进 argv 的包名由
  `argv_package_name()` **按常量字母表重拼**（首字符另一张表，只有字母数字），
  拼不出来就抛——校验与使用之间隔着归一化，重拼把两个动作合成一个；argv 里
  还有一个 `--`，「名字会不会被当成选项」从此不取决于名字长什么样。失败四档闭集
  `LOOKUP_ERROR_CODES`（not_found / offline / timeout / failed），网络判据排在
  「没有这个包」之前——不确定时**宁可报 offline**，反向的错误会让用户去改一个本来
  就对的包名。解析只认两行前缀，认不出一律 failed，**绝不回空版本表冒充「找到了」**；
  `installed` 只在受管环境自己回答时才有值。响应结构上没有地址 / 路径 / pip 原文，
  `source` 三档（`unknown` 不许并进 `pypi`）。唯一执行点 `_run_lookup`（也是测试的
  唯一注入点）。看护 `tests/test_package_lookup.py`（71 条，一次网络请求都不发）。
- `GET /api/diagnostics/summary`：诊断包同一份 `build_report()` 摊平成文本
  （`diagnostics.render_text`），给设置里「复制诊断」用；project 段由
  `app._diagnostics_project_status()` 与 zip 端点共用。

## 联合依赖准备（统一实施包 U04，ADR 0061，2026-09-21）

> 随 U04 新增；本节的模块是 `engine/depresolve.py` 的 intent 段、`engine/importscan.py`、`engine/depplan.py`
>（PR A：纯逻辑，不装任何东西）。事务 / 门 / 端点随 PR B / C 追加到本节。

- **声明的无损读法只有一份**（`depresolve.declared_intents`），交给 `packaging`（运行时依赖，只在
  `depresolve` 里延后 import；旧安装路径 `parse_requirement` / `resolve` / 单包 `create_plan` 一个字节不用它）。
  kind 四档闭集：`requirement` / `constraint` / `unknown`（认不出，保留原文）/ `unsupported`（认得出、不做，
  闭集 `UNSUPPORTED_REASONS`）。**两档都不是空依赖**：选中组里出现任一条，联合计划就 `blocked`，不把 `^` /
  marker / 约束剥掉偷偷继续。加一条 reason 就要在 ADR §三的「下一步」表与前端文案里说清用户该做什么。
- **`-r` / `-c` 只在项目根内有界跟进**（`MAX_DECL_FILES`；resolve 后仍在根下，软链接跳出去算越界）；缺失 / 越界 /
  环 / 超限各是一条 unsupported **留在引用它的那一行的位置**，不是忽略；读不了 / 超过 `MAX_DECL_BYTES` 的文件是
  `unreadable`（不是空）。**脚本的 PEP 723 上限的主语是注释行**：块只能写在行首 `#` 的注释里，所以脚本只取注释行
  （`scanbudget.read_regular_comment_lines`，流式、同一套打开纪律），`MAX_DECL_BYTES` 限的是注释行、整份脚本另有
  `MAX_SCRIPT_SCAN_BYTES`——内嵌几十 MB 数据字面量的脚本不是「声明读不了」（TVD-AJB2：被判 `blocked` 且没有出路）。
  只在准备 / 依赖门这条路上：导入即扫描（`no_follow`）有自己的预算，超大脚本照旧在 `fstat` 就拒、不整份读。
  被 include 的条目归引用它的组；同一文件按 (文件, 组, kind) 只读一次——换组或换成约束再
  include 是另一份条目。
- **组与默认选中**：文件组 id = 相对项目根的路径；pyproject 的是 `pyproject.toml:<段>`；脚本的 PEP 723 是
  `pep723:<脚本>`。默认只选任何层级的 `requirements.txt`、pyproject 主依赖、PEP 723（`default_group`）；其余组
  由项目设置 `dependency_groups` 点名；约束不分组、永远生效。
- **「需要」按 import 的上下文判**（`importscan`）：四个桶（stdlib / local / third_party / unknown）× 六种上下文；只有
  **模块层无条件**的第三方 import 是 `needed`；本地模块永远不装、unknown 永远不猜；经本地模块的 import 取两处里较弱
  的上下文。stdlib 名字表按**目标解释器**的（`depplan.target_facts`），不按宿主。
- **来源按真实 Python 的导入优先级判（Import Origin Resolver PR1，`importscan`）**：只用 `ast` + 目录清单（`scandir` /
  `lstat`），**不执行用户代码、不对用户包 `find_spec`、不起进程、不读 site-packages**（`tests/test_import_origin_safety.py`
  把入口换成「调用即失败」的桩，并用 AST 钉 `importscan.py` 对 `projectenv` 等只用白名单属性）。优先级：built-in / frozen /
  启动即在 `sys.modules` 的 stdlib（`BUILTIN_NAMES` / `FROZEN_NAMES` / `PRELOADED_STDLIB`）先于文件系统，本地同名文件到不了；
  然后沿搜索根（`python script.py` = 脚本目录 + 项目根；`python -m` = cwd，`importscan.Entry`）按 `FileFinder` 的顺序
  **目录包 > 扩展模块 > .py > 命名空间目录**，名字按目录清单**逐字**匹配（`Utils` 不匹配 `utils.py`）；搜索根在 stdlib 之前，
  所以本地 `json.py` 遮蔽标准库（`shadowing="stdlib"`，这是对旧口径「stdlib 名字表先判」的**修正**：`bucket` 由 stdlib 变
  local，被遮蔽文件里的 import 会被跟进，`needed` / `inputs_digest` / 受管环境 `identity` 随之可能变）。**但这只对裸 `python script.py` / `python -m`（`Entry(profile=PROFILE_BARE)`）成立**：Tavotto 的 wrapper（`safe` / `native`）在用户目录进 `sys.path` 之前已装了一批标准库，且它们传递带进别的标准库（`re` → `enum`），精确闭包随解释器版本变、静态量不出——维护者裁决不追闭包：wrapper profile 下**任何**与标准库（目标 `stdlib` 名字表）同名的本地文件 / 包一律 `resolution_status=ambiguous`、`shadowing="stdlib"`、警告 `local_shadows_stdlib_in_wrapper`，**不跟进它的 import**（里面的第三方不进 needed）。内建 / 冻结 / `site` 链预加载（`PRELOADED_STDLIB`）仍是确定的 resolved。没有「wrapper 预加载表」（旧 `WRAPPER_PRELOADED` 已删）；用例 `tests/test_import_origin_wrapper_preloaded.py`。命名空间目录
  （无 `__init__`）不当唯一提供者：`bucket=local`（不装）+ `resolution_status=ambiguous`。本地包跟进按真实加载语义：
  `import a.b.c` 加载各级，`from pkg import x` 只在 `pkg/x` 真是子模块时跟进，相对导入按包上下文解析（入口脚本无包：记
  `relative_import_no_package`，不猜）；先 try 后无条件的同一本地模块以更强的上下文重放。`importlib` 别名调用
  （`il.import_module("x")`）只是 `dynamic` 候选，不进 `needed`；源码里改 `sys.path` 让 `search_complete=False`。
- **结论字段只加不改**：`ImportClass.origin_kind` / `resolution_status` / `evidence` / `shadowing` / `warnings`（闭集代码
  `EVIDENCE_CODES` / `WARNING_CODES`，项目相对路径，不带绝对路径或文件内容）与 `ScanResult.search_roots` /
  `search_complete` / `warnings` / `issues`；`bucket` / `context` / `needed` / 旧 `to_payload` 键语义不变，**本阶段 `depplan` /
  `deprepair` 的决策不读新字段**（灰度第一阶段：只观测）。没给 `dists` 时第三方只是映射表候选（`unverified`）；给了才有已安装环境的证据（见下一条，PR2）。
  读文件走 `scanbudget`（占位文件不读、单文件 / 总字节 / 目录项 / 墙钟预算、`no_follow` 下符号链接不下探、指到项目外的链接
  永远不读），读不了 / 超限留痕在 `problems` / `issues`，而不是悄悄少读。
- **发行包映射读已安装元数据，但只是证据（Import Origin Resolver PR2，`engine/distmeta.py`）**：给定环境前缀（venv /
  Conda），从 `pyvenv.cfg` + 已知布局（`lib/pythonX.Y/site-packages`、Windows `Lib/site-packages`；基础解释器层要调用方
  明确 `include_base`）**静态**推出 site-packages，读 `*.dist-info/{METADATA, top_level.txt, RECORD, direct_url.json,
  INSTALLER}`、`*.egg-info`、`.egg-link` 文件名、`__editable__.*.pth` + 同目录 `__editable___*_finder.py` 的 `MAPPING`
  字面量（`ast.parse` + `literal_eval`，不 exec）、Conda 的 `conda-meta/*.json`，建「顶级 import 名 → 候选发行包」反查。
  **不起解释器、不 `importlib.metadata`、不 `find_spec`、不 import / exec 站点里任何东西、`.pth` 只当文本、路径行不跟进也不
  stat（只计数 `uncovered_paths`）**；读文件走 `scanbudget`（占位文件 / `no_follow` / 字节·目录项·墙钟预算 / 取消），
  `project_root` 内的前缀任何一级是链接就整个拒绝。预算用尽或有没跟进的路径行时，「没查到」报 `environment_not_checked`，
  **不报 `not_installed`**；site-packages 根列不出来 / 条目 `stat` 失败 / 拒绝跟进的 dist-info 链接 / `top_level.txt`·`RECORD` 在那儿却没读成，同样让 `Index.complete=False`；`direct_url.json` 在那儿却没读成（链接 / 占位 / 超限 / 读不了）≠ 不存在，记 `provenance=url`（不可重现、不选发行包），只有确实没有这个文件才是 `index`。跨 site-packages 层的遮蔽按 Python PathFinder 的语义算：沿路径第一个**常规**提供者（包 / 单文件 / 扩展）胜出，它之前的 namespace portion 不算提供者、之后全部遮蔽；全是 namespace portion 时各层都是提供者（多提供者按 ambiguous 口径）。它是 `depplan._FACTS_SRC` / `deprepair.inventory`（目标解释器里 `importlib.metadata`，会执行，
  授权路径）的**静态对偶**：两边发行包身份键同为 PEP 503 规范化名（`depresolve.normalize_distribution`），授权检查路径一行不动。
  `tests/test_import_origin_metadata.py` 用「会留痕的 `.pth` / finder / `sitecustomize` / 包」+ 桩 + 路径间谍 + AST 门禁钉死。
- **证据优先级与输出（`distmeta.resolve_module`，仍只观测）**：能对应到具体模块位置的已安装证据（`top_level.txt` / `RECORD` /
  finder `MAPPING` / `conda-meta` 的 `files`）> 项目声明 > curated（`depresolve`）；`user_specified` 是用户在确认界面的显式输入，
  扫描阶段没有，PR4/PR5 才出现。`importscan.scan(..., dists=Index)` 把结果挂到 `ImportClass` 的
  `distribution_candidates` / `selected_distribution` / `observed_distribution` / `observed_version` / `declared_requirement` /
  `declared_constraint` / `distribution_provenance` / `distribution_status` / `compatibility`（没给索引全空；审计里的
  `installed_version` / `version_constraints` 即 `observed_version` / `declared_constraint`）。`selected_distribution` 只在
  「唯一提供者且 `provenance=index`」时有值，editable / 本地路径 / 本地 wheel / VCS / URL / Conda、多候选、未确认一律为空，
  状态说明白（`editable_dependency_not_reproducible` / `installed_source_not_reproducible` / `conda_package_not_pypi` /
  `module_origin_ambiguous` / `unverified` / `distribution_version_conflict` / `not_installed` / `environment_not_checked`）。
  多发行包（`cv2`）全留着（`depresolve.ALTERNATIVE_DISTRIBUTIONS`，**只观测**，`resolve` / `curated_distribution` 不读它），
  不按名字相近挑；声明与已装版本冲突只报告，两边都不覆盖。**已安装元数据不是安装授权**：`distmeta` 不 import `deprepair`、
  不产出 `DependencyRequirement`、`depresolve.INSTALLABLE_SOURCES` 仍是 project_declared / curated / user_specified 三个；
  `bucket` / `needed` / `distribution` 不因元数据改变，`deprepair` / `depresolve` 不读这些字段（用例钉着）；`depplan` 自 PR4 起读它们，只用来收紧 `missing`，见下一条。
  **看不全不确认**（#889，PR3；#906 r4236524004）：环境里有没跟进的 `.pth` 路径行 / 没建模的 `import` 行（`Index.uncovered_paths > 0`）时，唯一
  提供者只是「观测到」——**这条判据在所有 provenance 专属返回（Conda / editable / 本地路径·归档 / VCS / URL）之前**，来源专属的结论抢不到它前面——状态 `unverified`、`selected_distribution` 为空、`compatibility` 带 `path_entries_not_followed`；editable
  finder 读得到却读不出 `MAPPING`（`dict(...)` 构造、推导式、变量、语法宿主解析器不支持、根本没有 `MAPPING`）= 没读全
  （`Index.complete=False`，留 `parse_budget` 痕迹），「没查到」落 `environment_not_checked` 而不是 `not_installed`；声明约束与已装版本
  的冲突在**所有** provenance（index / editable / 本地路径 / 本地 wheel / VCS / URL / Conda）下都报 `declared_version_conflict`，
  来源本身的状态不被冲突盖掉。
  运行前只剩 `unverified` 时界面不提示、照常给「运行」（`importOrigin.originsToRaise`）：真缺的库由那次运行点名并给出安装；静态上说不准时绝不据此安装。
- **来源状态进联合计划（Import Origin Resolver PR4，`depplan.JointPlan.origins`；`plan_version` 不升）**：`missing` / `requirements`
  只留「确实该装、且有可信安装名」的。这些情形**不进 `missing`、不转成 pip 包名、不进 `requirements`**，改进 `unknown`（名字，
  依赖门 / 检测 / 覆盖度检查对 `unknown` 看 import 得到与否，与以前一致）并在 `origins` 里带来源状态（`reason` ∈
  `depplan.ORIGIN_REASONS`：`distribution_unresolved` / `module_origin_ambiguous` / `editable_dependency_not_reproducible` /
  `installed_source_not_reproducible` / `conda_package_not_pypi` / `unverified` / `module_import_failed_in_target_environment`；
  词汇复用 `distmeta` 状态与 PR3 覆盖度 detail 码）：多个发行包都能提供同一个 import 且已装着不止一个（`cv2`；项目声明里点名了
  其中一个则它胜出）、别的已装发行包声称提供它但不可重现（editable / 本地路径·归档 / VCS / URL / Conda）或未确认、site-packages 里有
  这个模块却没有任何发行包认领、PR3 覆盖度缓存里它是 `import_error`（包在、导入失败，装它救不了）。**不新增 `blocked` 理由**
  （`BLOCK_REASONS` 闭集不动）：这些情形不让计划不完整。判决顺序：名字级已装（表 / 声明的名字，旧口径原样）> 已装的备选发行包
  （`cv2` 装的是 headless 不再报缺 `opencv-python`，条目带 `mapped_distribution`）> 别的发行包声称提供 / 无元数据的模块 >
  覆盖度 `import_error` > 缺。表外名（`bucket=unknown`，不经 `_verdict`）单独一条：静态索引读全、唯一未被遮蔽的已装候选是 `installed_confirmed` + `provenance=index` + 可重现（PyPI）、该发行包在目标已装集合里、覆盖度不是 `import_error`、且运行目标 == 安装目标（装到另一个环境时维持来源未定）→ 判满足（`_installed_index_satisfies`，#938），不进 `origins`、**仍不产生任何安装名**；歧义 / editable·本地·VCS·Conda / 无元数据 / 被遮蔽 / 名字层不完整 / 导入失败维持来源未定。**没有任何备选装着的 `cv2` 仍按 curated 缺 `opencv-python`**（用户在确认摘要里看得见这个名字；
  条目带 `distribution_status=module_origin_ambiguous` 供展示），不静默改名。已装元数据**只用来判「已经有了 / 来源未定」，从不造安装名**。
  目标环境的静态发行包索引（`depplan.static_index`）与事实**同一刻读**（`target_facts` 里）、同一个 `reset_cache` 清：装上了但验证没过的
  包不会 `reset_cache`，事实停在装之前，索引也必须停在装之前；联合计划读覆盖度只走 `userenvs.cached_probe` 的只读缓存（不起进程）。
  **索引读目标解释器看得见的每一层**（Codex #920 P1）：`_FACTS_SRC` 在事实采集子进程里顺带报出 `sys.path` 上的 site 目录
  （`getsitepackages()` / 启用的 user site / 其它叫 `site-packages`·`dist-packages` 的存在目录，`TargetFacts.site_roots`，不进 digest），
  `static_index` 按它们建层（`distmeta.index_environment(site_paths=)`，层顺序 = sys.path 顺序；前缀之外的层 `rel` 记 `base`，账里无绝对路径）。
  某一层的名字没读全（消失 / 链接 / 列不出来 / 条目被跳过·链接拒跟 / 超预算 / 层数超上限）= `Index.names_complete=False`（个别发行包元数据文件读不成只让 `complete=False`，不触发），此时**名字级查不到的 import 不判「缺」而判来源未定**
  （`reason=unverified`，条目 `distribution_status=environment_not_checked`），不往用户环境里装可能遮蔽那一层提供者的包。没量到层的替身事实退回只读前缀的旧口径。
  `sys.path` 上其余存在的目录（`TargetFacts.extra_roots`：`PYTHONPATH` 的 `--target` 目录、`.pth` 路径行加进来的目录；不含标准库）做**名字级**扫描：模块名出现在那里
  就不判缺（既有的「模块在、无元数据」分支）；读不了 = 名字没读全；额外路径里没有它时照样报缺。指向这些已读目录的 `.pth` 路径行算已跟进。目标解释器确认**不存在**的目录（`TargetFacts.absent_roots`，如 conda-forge 自带的 `conda-site.pth`）同样算已跟进——`site` 不会加它；断链、权限错误不在此列。静态索引自己仍不 stat 路径行。
  **来源判决只抑制当前环境的 missing**：`install_facts` 不是当前环境（新托管代 / active 代）时，`requirements` 的排除按目标的已装集合单独判——
  当前解释器里的 editable / 本地 / Conda 提供者、缓存的 `import_error`、读不全的索引在新代里都不存在，不再把该 import 从安装集合剔除；
  装到当前环境（`install_facts` 为 None / 就是 `facts`）时不变。当前环境里是 editable 等、可信解析又给不出安装名的 import
  （`unknown` 桶）仍只列在 `unknown` / `origins`，不猜 PyPI 名。
  `prepsession.checks_of` 的 `dependencies` 项在有 `origins` 时带 `detail.origins {count, by_reason[, confirmable]}`（不出名字与路径，不改状态；`confirmable` = 其中带预填、能由用户指定包名的个数，没有就不出这个键——界面据此区分「需要确认」与「尚无法确定」，PR6）。
  装后「发行包与版本」核验没过时，进度终态带 `dist_reasons`（`deprepair.DIST_REASONS` 闭集的去重子集，只有码没有名字；错误码仍是 `dependency_import_still_failed`，普通的 import 失败没有这个键），界面按原因分别说人话、不解析 `error` 文案（PR6）。
  目标解释器自己的 `sys.builtin_module_names` / `EXTENSION_SUFFIXES` 随事实量取（`TargetFacts.builtin` / `ext_suffixes`，不进 digest）并交给
  `importscan`（#888）：没量到不拿宿主冒充——`posix` / `nt` 恒为 ambiguous，扩展模块标 `unverified` 且 `search_complete=False`；
  本地模块跟进被深度 / 个数 / 预算截断同样 `search_complete=False`。
- **import 了却从未用到的不算「需要」（ADR 0061 §二 2026-09-24 修订）**：`importscan` 按 `figcapture.unused_imports`
  （唯一判据，只收 AST 能证明的：起了别名、不带点的 `import X as Y`——裸 `import X` 可能是为了副作用，一律不收；X 还必须在无副作用名单 `figcapture.SIDE_EFFECT_FREE_IMPORTS` 里（别名也可能只为副作用，评审 #555 两条 P1）——判据是进程级副作用快照 `tests/support/import_side_effects.py`（matplotlib / 环境变量 / warnings / logging / 导入钩子 / 信号 / excepthook / atexit / builtins / codec 与 locale……任何一项变了就不进），扩名单要用它实测；不在 `try` / `with` 里、绑定名与 X 在别处一次都不出现、
  没有 `globals` / `eval` / `__dict__` 这类读不清的用法）标 `unused`，`needed` / `unknown` 不含它，`JointPlan.unused`
  只列不装；本地模块也 import 了它照旧按上下文判；任何被跟进的本地模块能够到脚本命名空间（`figcapture.reaches_main`：`__main__` / 脚本 stem 的 import 或字符串、栈帧取 globals），或跟进看不全（截断 / 读不了 / 编译扩展 / 非字面量动态 import），脚本的 `unused` 整份作废（评审 #555 P2）；跟进到的包里全部 .py 与相对导入解析到的目标都交给 `reaches_main`，相对导入解析不到 / 越出项目根 / 落到编译扩展同样作废（这一遍不改 needed 的集合）。缺的那一行由 worker 给占位（`figure-capture-and-execution.md`）。
- **marker 按目标解释器求值**（`target_facts` 在目标里量 PEP 508 环境；启动条件与 `probe_environment` 对齐：不带
  `-I`、cwd 空目录、用户环境继承 env、内置环境走 `runtime.probe_env(bundled=True)`）。
  同路径的不同启动环境分开记，重置前在途的探测与索引不能回填旧缓存。Flask 进程的 `sys.platform` 不是判据的主语。
- **计划的集合**（`depplan.plan`）：`requirements` = **目标里没有的**那些 needed distribution 的全部选中声明（extras /
  specifier 原样；只有 curated 映射的给裸名）；`constraints` = 其余选中声明 + 约束文件；`adapter`（`ADAPTER_REQUIREMENTS` ↔
  pyproject 的 `worker` extra，用例钉着）**只并入受管环境**，用户 venv 不并入；版本不满足声明的已装包只报告不改（FO-038）。
  **两份事实**：`facts` 是此刻会跑脚本的解释器的（`missing` 按它量——门问的是「现在起会话会不会缺包」）；`install_facts`
  是装到哪的（`deprepair._facts_for`：用户 venv = 同一个；受管 = active 那一代，没有就是从 base 新建的一代——marker 环境与
  stdlib 按 base、已装为空 `fresh_venv_facts`）。集合、marker 求值、stdlib 名字表都按 `install_facts`；两者是同一个环境时
  就是一份（Codex #461 P1：否则选中项目 venv 而目标受管时新的一代漏装 venv 里碰巧有的包）。
  hash 模式 = 锁文件语义：整份选中集合按 `--require-hashes` 装，缺一条 hash 就 `blocked`；受管目标下 adapter 给不出
  hash、**不写进需求文件**，锁必须已经把 matplotlib / numpy 用 `==` 钉在 adapter 范围内（没钉 → `dependency_hashes_incomplete`
  带 `adapter`；钉在范围外 → `dependency_conflict`，`_adapter_against_lock`）。
- **交给安装器的字符串一律 `requirement_string()` 重新序列化**（名字 PEP 503、extras PEP 685、specifier 规范串）；
  原文不进 argv / 需求文件。
- 状态闭集 `nothing_needed` / `ready` / `blocked`，**blocked 优先于 nothing_needed**（不完整的计划什么都不缺也是
  blocked）；blocked 理由闭集 `BLOCK_REASONS`（五条，第五条 `dependency_scope_conflict` 由 `deprepair` 对着账加，见下「授权影响摘要」）。`identity` 只由意图
  决定、不含路径（受管环境代目录按它命名，PR B）。
- 看护：`tests/test_dependency_plan.py`（语法 / include 边界 / PEP 723 / PEP 735 / Poetry / 3.10 无 tomllib 的分支 /
  上下文 × 桶 / 选择 / 计划的每一条「不装」）+ `tests/test_execution_receipt.py::TestDependencyIntent`。

### 事务：受管环境按代（PR B，ADR 0061 §五–§六）

- **受管环境按代，不再原地改写**：每次换代在最终目录 `envs/g<身份>/` 里新建 venv（`managedenv.register_generation` 先记
  `incomplete` → `create_generation_venv`），一次 pip 装**完整集合**（`generation_requirements`：adapter + 账上记过的 +
  这次的 delta；**hash 模式只有锁本身**）→ `pip check` → 关键 import（`probe_imports`）→ `worker_self_test` → **才** `managedenv.activate`
  （manifest 的 `active` 字段原子写，**唯一**指针，不设第二个指针文件）。任一步不过 = 这一代 `incomplete`、`active`
  不动、上一代原样可用；不把 tmp 里的 venv rename 过来；不往任何共享 site-packages 写。旧布局的 `venv/` 是隐式的
  `legacy` 一代，第一次按代时登记进 `generations`。**目录名永远不撞在册的代**（`managedenv.fresh_generation`：同一份
  身份再来一次——重建两次同一份账——而那一代还 active / 旧代还有人用，就 `g<身份>-2`、`-3`……；`register_generation`
  拒绝重新登记 active 或 `ready` 的代），身份字段照记（Codex #461 P1：否则 active 目录会被当成「上次建到一半的」删掉）。
- **四条路一个事务**（`deprepair._run_generation`）：联合准备 `prepare()`、单包修复到受管环境 `install()`（delta 一条；**新建第一代（没有 active 代）时是脚本开跑所需的全部第三方依赖**：`create_plan` 复用联合求解存进 `RepairPlan.widened`，ADR 0061 §五 2026-09-30 修订，看护 `test_single_package_repair_on_a_fresh_generation_installs_everything_the_script_needs`；此刻在内置 runtime 里跑而扫描没看全时再带上内置 runtime 的 `top_level`，§五 2026-11-02 修订，看护 `test_fresh_generation_from_bundled_runtime_carries_its_packages_when_scan_is_incomplete`）、
  重建 `rebuild_managed()`（delta 为空 = 按账重建）、包管理里环境还不在时的首装。没有第二套建 / 装 / 验代码；包管理对
  **已有** active 那一代的原地 install / update / uninstall 不变。
- **锁仍是 `envlease` 那一张表**：换代拿合成 key `tavotto_managed:<项目指纹>` + active 那一代的解释器，
  `pool.mutating_environment(..., shutdown=False)`——**不收掉旧代上的 worker**、不杀 native（有活跃 native 租约就拒绝
  开始 `environment_in_use_by_native_session`）；用户 venv 目标仍是解释器路径 key + `shutdown=True`（原地，ADR 0019 §八）。
- **旧代留到没人用**：`managedenv.retire_unused(in_use=…)` 只删「不是 active、池里没 worker 用、没有 native 租约」的代；
  事务开始与提交后各试一次；删不掉的留到下次。**例外**：撤销登记（`manifest.undo`，见上文「撤销一次受管安装」）保着的那一代在撤销保留期内不删；登记作废 / 过期时 `retire_unused` 顺手摘掉它再回收。
- **argv / 文件唯一出处**：`pip_install_joint_argv`（`-r` / `-c` 指向 `write_plan_files` 从解析结构生成的两份文件，每行过
  `parse_intent` 形状关 + `requirement_string` 重新序列化，`--hash` 只在需求文件里；其余参数与单包路径逐字相同、没有
  `--upgrade`）、`pip_check_argv`。用户 venv 的联合安装同一份 argv、只装 delta、不并入 adapter。
- **计划绑定**（`JointRepairPlan`）：项目 / 脚本 / 完整需求 / 约束 / hash / 目标类型 / 环境指纹（含 active 代号）/ 目标事实
  digest（两份：`facts_digest` + `install_facts_digest`）/ 组 / 有效期；执行只认 `plan_id`，执行前重算解释器指纹**与**
  事实 digest（不走缓存；确认期间有人往目标里装 / 卸了包 `pyvenv.cfg` 不变而 digest 变——`repair_plan_stale`，Codex #461
  P2）；**import 层另有一份执行期指纹**（`depplan.layer_digest`：`site_roots` / `extra_roots` / `opaque_roots` / `path_order` + site 层
  每个 `.pth` 的内容摘要，计划里是 `layers_digest` / `install_layers_digest`）：`.pth` 或可见 site 层变了而包名版本表没变时 `facts.digest()`
  不变，旧计划本会被接受——层指纹不一致走同一条 `repair_plan_stale`；它**不进** `inputs_digest` / `identity` / 披露（#922）；不是 `ready` 的计划拒绝绑定
  （`dependency_plan_blocked` 带 `joint` 载荷——blocked 的理由与 `nothing_needed` 都在里面）；建代前查磁盘
  （`package_disk_low`）。
- **取消的接受时刻**（D11）：拿锁前 / 建 venv 与 pip 期间（kill）/ 验证期间（含 `worker_self_test` 之后、切 active 之前
  再看一次——接受了的取消不能照常提交，Codex #461 P2；用户 venv 原地那条路同样，包已装进去就如实报 cancelled + 体检）→
  `cancelled`、这一代 `incomplete`；**提交点（切 active）之后拒绝**（`cancel_status` → `committed`，`progress()` 带
  `committed: true`）。**取消句柄在 `prepare_async` 起线程之前登记**（`_register_cancel`，`prepare()` 复用同一个）：
  `/prepare` 一回 202 用户就能取消，哪怕线程还在重算事实、还没拿锁——句柄不在表里 `cancel_status` 只能回 `not_found`、
  安装照常改环境（Codex #470 P1）；`prepare()` 拿锁之前看一次事件，不论怎么退出都在 finally 里清句柄；`_run_pip` 起 pip
  之前先看事件，已取消的不起。**同一份计划只认领一次**（`_claim`，同样在起线程之前、锁内）：第一次完成前重复
  `/prepare` 不起第二个线程，只把在途进度交回去（`started: false`）；同步入口 `prepare()` 撞上在途的拿
  `dependency_install_not_allowed`（Codex #470 P1 第二轮）。**提交点**「看事件 + 定提交」与 `cancel_status`「看提交 +
  设事件」同一把锁，两边只会有一个赢。
- **清单写失败不是成功**：`managedenv.write_manifest(strict=True)` 在登记一代与切 active 这两处照抛 `OSError`（卷满 /
  只读 / `os.replace` 被拒），事务撤回「已提交」、这一代按 incomplete 记（尽力而为）、报 `managed_env_write_failed`，磁盘上
  `active` 仍指上一代；记账那些路（mark / record / snapshot）仍尽力而为、回 False（Codex #470 P1：此前 `activate()` 吞掉
  写失败，`done` + `activated: true` 而清单还指旧的一代）。
- **取消端点只取消当前项目的计划**：`plan_id` 随 SSE `engine.dependency` 广播给每个订阅者，别的项目的标签页拿到 id 也
  不能取消这里的安装——计划还在而 `plan.project != root` → 409 `dependency_not_allowed`（与 `/prepare` 同一道判据，
  Codex #470 P2）。
- **`script` 参数只经 `projectenv.contained_path` 钉回项目内**（`app._project_script`：先 realpath 再按前缀判——`..`
  回溯、软链接指到项目外、项目外绝对路径都在那一步现形，项目内绝对路径照旧允许），之后交给文件系统的只有它回的那一个
  路径，不拿原串重拼（CodeQL #470 三条 py/path-injection 的处置；`contained_path` 是 projectenv 里唯一允许把用户派生路径
  交给文件系统的入口）。
- 失败码新增三条：`dependency_consistency_failed`（pip check）、`dependency_hash_mismatch`（require-hashes 不符，
  `classify_pip_failure` 排在冲突之前）、`dependency_plan_blocked`。
- 看护：`tests/test_dependency_transaction.py`（argv / 文件 / 集合钉字节；代的登记 / 切换 / 旧布局 / 退役；**真**事务：
  三包一次成代、二开不重装、marker 为假与未选组不装、声明冲突与求解器冲突各停在切 active 之前、无 wheel / 坏 hash /
  取消 / 自检 / 一致性 / 关键 import / 只读目录 / 磁盘不足各不切 active、两项目并发独立、native 租约不杀、旧代留到没人用、
  重建成新一代、**重建两次不碰 active 目录**、**hash 锁真跑 `--require-hashes` 成代且文件只有锁**、**选中项目 venv 而目标
  受管时新代装全 needed**、**自检期间的取消算数**、单包修复走同一事务、用户 venv 原地不并入 adapter、过期 / 指纹变 /
  **目标里的包变**的计划拒绝）。

### 跑前的门与入口（PR C，ADR 0061 §六）

- **门只有一处**：`pool._new_worker` 起会话之前先过 `workdir.resolve_mode`，再过 `pool.SPAWN_GATES` 上登记的
  `deprepair._spawn_gate`（`deprepair` 在 import 时登记；`pool` 不 import `deprepair`——反向 import 是环）。
  门的判据 `deprepair.gate`：计划 `ready`、还有轮次、用户没说「直接跑」→ 抛带 `dependency_preparation` 载荷的
  `WorkerError(code=dependency_preparation_required)`；`blocked` / `nothing_needed` / 没轮次 / 已跳过 → 放行。
  `preparation.plan_for` 用同一份判据落 `needs_input`，`dependency_preparation` 字段无论问不问都写（诊断面）。
- **门一直问到有答案**：一次成功的准备（`_gate_skipped` 清掉、计划变 `nothing_needed`）或明确的
  `skip_preparation`（`POST /api/engine/dependencies/skip` / 授权框「不准备，直接运行」/ MCP
  `prepare_dependencies="skip"`）。不许「只问一次、第二次悄悄放行」。
- **投影三处同一份**：渲染端点 `_worker_error_payload`、素材库试运行 `probe._error_from_worker`（U04 顺带把 U03 的
  `confirmation` 也接上，此前试运行把两道门都压成 `script_probe_failed`）、MCP `_bridge_error_from_worker`
  （`structuredContent.dependency_preparation` + `recovery`）。
- **端点**：`GET /api/engine/dependencies?script=`、`POST …/plan`（非 ready → 409 `dependency_plan_blocked` + `joint`）、
  `POST …/prepare`（`plan_id` + 必填 `impact_digest`〔用户看到的摘要，缺 → 400 `dependency_impact_required`〕，进度 SSE `engine.dependency` `flow: joint`）、`POST …/cancel`
  （`accepted / reason`，过提交点 `committed`）、`POST …/skip`、`PATCH /api/engine/dependencies`（`groups`，改了就
  `reset_state(project)`）。`script` 参数按试运行端点同一份判据（realpath 之后在项目内、`.py`、存在），三个
  code 同一闭集。全部在会话认证之内。
- **MCP**：`tavotto_open_figure(prepare_dependencies=tavotto_managed | project_venv | skip)` = `create_joint_plan` +
  `prepare` 同步执行再开图（返回多 `prepared`）；批量 open 不接受；`deprepair` 进 `_BRIDGE_IMPORT` /
  `BRIDGE_IMPORTS_AT_MIN`，新名字 `getattr` 守着、缺就 `engine_too_old`。
- **台账**：FO20 / FO21 / FO22 / FO27 / FO31 enforced（pr，`tests/test_foundation_dependencies.py`，目标 = 项目自带
  venv 变体；受管变体的机制面在 `test_dependency_transaction.py`）；FO18 / FO05 observing（nightly
  `foundation-observing`，`TAVOTTO_FOUNDATION_ONLINE=1` 联网取科学栈 wheel）；FO13 / FO28 / FO29 planned，理由在
  `enrollment.json` 的 notes。
- 看护：`tests/test_foundation_dependencies.py`、`tests/test_preparation_api.py`（门的两种终局）、
  `tests/test_dependency_repair_e2e.py`（门之后 skip 再走运行后那条路）、`tests/test_mcp_server.py`（投影 /
  `prepare_dependencies` 闭集 / 批量拒绝）、`web/src/components/DependencyPrepareDialog.test.tsx`。

## 环境建议 / 检查 / 采用（T05，ADR 0114，2026-10-05）

> 推荐与采用曾是同一步（ADR 0057 第 4 档首开采用、0079 门里直接改用、0107 缺包后无提示采用）。ADR 0114 拆成三个动作、三种授权。

- **建议 `engine/envadvice.py::recommend()` 纯读**：候选来自 `projscan.environment_evidence(private=True)`（T02 同一个候选证据入口，
  不另写 onboarding resolver）+ 项目记录 + 检查留下的结论；不起进程、不问登录 shell、不写任何东西。标签闭集 / 排序
  `selected > remembered_legacy > project_hint > checked_compatible > machine_hint > bundled`，**只看证据层次，不看 Python 新旧**；
  `unchecked` 如实写。`decision.needs_decision` = 有项目范围线索、没有项目级决定、没有全局锁。公开形态不带机器路径（项目内给相对路径，
  项目外只有不透明 id）。
- **检查 `envadvice.check()` 是起候选解释器的唯一入口**：`POST /api/engine/environment/check`（范围 `candidates` / `scope`，
  `include_login_shell` 才问登录 shell），候选数 / 总时限 / 每个候选超时都有上限（单个探测超时取 min(单探测上限, 剩余总预算)，剩余不足 `MIN_PROBE_BUDGET_S` 不再起、记 deadline），`DELETE` 取消，同一项目单飞（`CheckBusy`）。
  结论缓存键 = (解释器路径, 环境代)。**不写项目设置**。
- **环境覆盖度（Import Origin Resolver PR3）**：`check(modules=)` / `POST …/check {modules?, coverage?}`（`coverage: true` 由后端从
  `script` 静态算出，`deprepair.script_import_names` = 依赖门 / 检测同一份 `_plan_imports`；名字只认合形状的顶级名、最多
  `MAX_COVERAGE_MODULES`）让每个被检查的候选回答「脚本要的 import 装齐了没有」。**覆盖度只有一份缓存**：写进
  `userenvs._probe_cache`（`userenvs.remember_probe`；键 = 路径 + 环境代 + import **集合**（排序，顺序无关）+ 是否内置 + `import` 方式），
  依赖门的 `cache_only`、检测与 `recommend(modules=)` 读的是同一份，`envadvice._verdicts` 只存健康摘要。探测脚本只加字段：
  `modules_detail`（`found` / `not_found` / `import_error` / `deferred`；`ModuleNotFoundError.name` 不是被要求的名字 = 它自己的依赖缺 =
  `import_error`，`modules_ok` 的布尔口径不变）与宿主侧的 `execution` 账。`envadvice.coverage_of` 把结论投影成 `covered` /
  `partial` / `missing` / `unusable`（环境本身跑不了 Tavotto：Python 不支持 / 没 matplotlib / worker 起不来——**与缺包分开，不看模块**）
  / `not_checked`（没量过 / 换代 / 延后——不冒充装齐也不冒充没装齐），并给**结构化 detail**（不是发布的错误码，不进 `ERROR_CODES`）：
  `module_not_found_in_user_environment` / `module_import_failed_in_user_environment`（用户的候选环境）、
  `module_missing_in_target_environment` / `module_import_failed_in_target_environment`（正要跑脚本的那个环境）、
  `environment_not_checked` / `environment_unusable`。闭集与 `web/src/lib/api.ts` 的 `ENV_*` 镜像（同源对，顺序也比）。
  覆盖度不改推荐顺序、不改任何决定（显式选择永远排在最前、检查不写项目设置）；`versions_checked` 恒 false——已装版本满不满足声明归
  `distmeta`。**授权检查不是无副作用的**：它真 import 那些包 = 执行它们的 `__init__`（解释器按正常方式启动，用户环境的 `.pth` /
  `sitecustomize` 也会跑）；结果的 `executed`（起了几个候选、import 了哪些名字）与每个候选覆盖度的 `executed_user_code` 如实标注——**按实际完成情况**，不按打算：`probe_environment` 的 `execution`（`projectenv.execution_note`）在子进程根本没起来（解释器消失 / 不能执行 / spawn 失败 / 起进程前异常）时是 `ran_environment_code=False`、`imported_modules=[]`、`may_run_package_init=False`；起来了却没拿到完整结果（超时 / 崩溃 / 输出读不出）时保守地 `ran_environment_code=not isolated`、`may_run_package_init=True`（运行前方式除外），`imported_modules=[]` 并带 `incomplete=True`——「可能跑过」不许报成「没跑」；正常完成时 `imported_modules` = 宿主请求的名字 ∩ 子进程回报的已处理名字（不信子进程多报）。`executed` 由各候选的 `execution` 汇总（`ran_user_code` / `candidate_interpreters` 只数真起过的，`incomplete` 任一为真即真），
  `side_effect_free` 恒 False。默认扫描 / `recommend` / 依赖门 `cache_only` / `distmeta` 静态解析**一个候选子进程都不起、不执行用户
  代码**（`tests/test_environment_coverage.py`：武装 `Popen`/`exec*`/`spawn*`/`socket.connect` + 恶意包 `SIDE_EFFECT` 文件 + AST 门禁钉
  「读侧函数不引用探测入口、探测入口只被 `_check` / `adopt_candidate` 引用」）。
- **采用 = `PATCH /api/engine/environment {scope: project, candidate, expected_generation}`**：id 只换本机自己枚举出来的路径；
  `expected_generation` 必填（缺 → 400 `environment_generation_required`）；环境代对不上 409 `environment_changed`（体检之后、`remember` 之前紧贴再比一次，体检期间被重建同样 409、不落盘）；全局显式选择压着 409 `environment_locked`（是谁锁的在建议里的 `decision.locked_by`）；现场再体检仍是
  `probe_environment`，通过才 `remember(automatic=False, trigger=recommended)` 并存 `generation`。采用不带安装授权：没有 pip，
  内置 runtime 只读。判据与写入的**唯一实现**是 `envadvice.adopt_candidate`（T10，ADR 0117 §三）：HTTP 这一路与 MCP 的
  `adopt_environment=` 都委派它，不各写一份。
- **环境代 `projectenv.environment_generation`**：解释器路径 `lstat` + `pyvenv.cfg` 各自的 (inode, mtime_ns, size) 摘要（不含 ctime / 权限位）；重建换代，装包 / chmod / 扩展属性不换。
  `pool.resolve_worker_python` 第 3 档：用户选的记录环境代变了 → `project_python_unusable(reason=rebuilt)`（不降级）；机器记的 → 作废。
  `preparation.plan_for` 记 `environment.generation`，`_stale_reason` 起会话前再比。
- **检测模式（默认，ADR 0114 §六，2026-10-06）**：`deprepair.decide_environment` → `_detect_environment`：用户发起准备 / 运行之后
  （`plan_for` 与 `pool.acquire` 的 `ENVIRONMENT_DECIDERS`），候选（`user_environment_candidates`，含项目 venv 来源）里能跑这个脚本的
  （`userenvs.evaluate` 的 `satisfies`，needed = 联合计划的 missing + satisfied + unknown）按「项目线索 → 默认链条 → `userenvs.rank()`」
  挑一个，`remember(automatic=True, trigger=auto_detected, only_if=record_allows_auto_adopt)`，写在 `unless_installing` 里；都不能跑
  不采用（检测自己记下的那条作废，`cannot_run`），会话只有依赖待办 + `prepare_dependencies`（受管目标）。全局锁定 / 用户选过且有效 /
  选回内置不碰；第 3 档失效的记录在检测模式下一律作废后重新检测（`pool._stops_when_unusable`）。运行后缺包的接手
  （`try_project_env` / `_adopt_system_interpreter`）在检测模式下与旧模式同样会采用（`silent_adoption_enabled()` 为真）。
- **项目自带的解释器在「运行」之前不执行（Codex 安全 #820 r4232804805）**：`userenvs.is_project_controlled`（唯一判据）= 来源是项目文件直接
  写出路径的（项目 venv / `.vscode` / shebang，`PROJECT_PATH_SOURCES`）或路径（原样 / 解符号链接后）在项目根里；`.python-version` /
  `environment.yml` 只给名字、路径在用户自己的 pyenv / Conda 里查，不算。检查（`plan_for` → `decide_environment_pinned(project_exec=False)`、
  门 / 准备计划的 `user_environment_offer`）经 `deprepair._evaluate_candidates`：这类候选只读体检缓存（`cache_only`，没有就是
  `checked=False` 的「未检查」），一个都不起。用户点「运行」那一下（`PreparationService._run` 里的 `decide_environment_pinned`、
  以及 `pool.acquire`）才体检、采用。**点「运行」就是同意**：运行线程采用了项目环境后，若计划唯一过期的原因是这次采用换了解释器
  （`_stale_reason` == `environment_changed`），`PreparationService._replan_in_place` 就地按采用后的解释器重算计划再往下跑（会话的计划
  由 `prepsession._done` 跟上，不加修订）；别的过期原因照旧拦。首查时若有**还没体检、也许能跑**的项目候选
  （`deprepair.project_check_pending`），依赖门不推「安装缺少的组件」：计划的 `dependency_preparation.project_check_pending=True`、不挂
  `required_input`（同时**不在检查阶段采用排在项目候选后面的候选**，也不让先前选的较低优先级环境挡住项目候选的首次体检：点「运行」先体检项目的，
  跑不了才按既有排序落到下一个），`dependencies` 检查项是 `ok` + `detail.deferred="project_environment"`，主动作是 `run`（界面句子
  `line.readyProject`）；运行时体检跑不了 → 起会话那道依赖门回「需要输入」，`_done` 重新检查一次，报告带上常规的安装待办与影响摘要
  （受管环境）。其余候选（用户的 Conda / pyenv / 系统 / 登录 shell）行为不变。
- **运行之前的体检不 import 脚本要的模块（Codex 安全 #820 r4234465621）**：可编辑安装（外部 venv 里 `.pth` 指向 `<项目>/src`）会把脚本的
  `import payload` 解析进项目里，`__import__` 它就是执行项目代码。所以运行之前（`_evaluate_candidates` 的非项目说了算那一份、
  `user_environment_offer`、`unknown_imports_missing(root=)`、采用前复核）用 `projectenv.probe_environment(import_mode="spec",
  project_root=…)`：只问**顶层名**的 `find_spec`（点号名的 `find_spec` 会 import 父包，不用），`modules_ok` 里 `True` = 找得到且不在项目里、
  `False` = 找不到、`None` = 路径落在项目根里 → `userenvs.evaluate` 回 `checked=False, deferred=True`，同项目说了算的候选一样等运行再量
  （`project_check_pending` / 检测都看它）。`spec` 与 `import` 是缓存键的一维；`import` 的结论运行之前也可以信，反过来不行。体检进程的
  cwd 是空的临时目录，项目目录不会隐式进 `sys.path`；第三方环境 `.pth` 里的可执行 `import` 行属于用户自己的环境（除非那个 `.pth` 本身
  在项目里——那个解释器由 `is_project_controlled` 的路径判据先拦下）。真 `import`（含坏二进制 wheel 的发现）只在用户点「运行」之后。
- **运行之前的体检以 `-I -S` 启动（Codex 安全 #820 r4234643135）**：解释器启动期的 `site` 会处理 `.pth`（含可执行的 `import` 行）并 import
  `sitecustomize`，装了本项目的外部环境（可编辑安装，无论是不是 `.python-version` / `environment.yml` 点名的）因此在"检查"里就执行项目代码。
  `spec` 体检（用户的环境；内置 runtime 不加）因此不带 `site`：`projectenv._prepare_isolated_path` 手工补回 venv / 系统 / 用户的
  site-packages，**`.pth` 只当文本读**——路径行指进项目根、`import` 行带 `__editable__`（finder）且旁边的 finder 文件提到项目根或找不到、
  `sitecustomize` / `usercustomize` 解析进项目，任一成立 = 整个环境 `deferred_env`，不 import 任何东西，`userenvs.evaluate` 回
  `checked=False, deferred=True`，等运行再量。其余 `import` 行不执行（只是少了它们的副作用，运行时的真 import 会补上）。`import` 方式
  （运行之后）原样不变，运行就是同意。**spec 体检什么都不 import**（Codex 安全 #820 r4235163764）：连 Tavotto 自己要的 matplotlib / worker
  启动链也不（版本读 dist-info 的 METADATA，`health_deferred`；能不能真 import 等运行再量），子进程回报 `new_imports`（探测前后
  `sys.modules` 多出的非标准库顶层名）必须为空，由用例钉着。进 `sys.path` 的目录（site 目录、`.pth` 路径行）是项目、项目里的、或项目的
  **祖先**（`/work` 对 `/work/matplotlib`，祖先能把顶层包名解析成项目）任一成立 = 整个环境延后（`_touches`，两个方向的规范化 commonpath）。
- **确认模式（`TAVOTTO_ENV_ADOPTION=confirm` 或设置 `worker.environment_adoption=confirm`）下的三个自动采用点只产出建议**：`pool` 第 4 档不发现 / 不体检 / 不记；`deprepair.decide_environment` 直接回 None；
  `pool.try_project_env` 项目 venv 体检通过时回 `environment_confirmation_required` + `recommended`，`deprepair.offer()` 把它列成
  `system_interpreter` 目标（项目相对路径）等用户点；`_adopt_system_interpreter` 不采用。依赖门的候选表在确认模式下多一个
  `project_venv` 来源（`userenvs.SOURCE_PROJECT_VENV`），登录 shell 只读检查动作已问出的答案。模式判据唯一出处
  `projectenv.adoption_mode()`；`silent_adoption_enabled()` = 检测或旧模式，`legacy_adoption_enabled()` = 旧模式（`legacy`，旧名
  `auto`，保留一版，退出条件见 ADR 0114 §五）。
- **GET `/api/engine/environment` 不起解释器**：`pool.peek_project_resolution` 只 `stat`；`project.consent`（`confirmed` / `legacy_auto` /
  `none`）与 `project.recommendation` 是后端投影，`envStore` 原样保存。
- **迁移**：`automatic=False` 记录 = 已确认，不重新询问；`automatic=True` 的历史记录照用但只是 `legacy_auto`，不当显式确认；没有环境代的
  老记录不追溯。
- **会话**：`prepsession.checks_of` 的 `environment` 检查项在 `needs_decision` 时 `needs_action`（`environment_choice_required`；
  只在确认模式下可能出现——`envadvice.recommend()` 的 `needs_decision` 在检测模式下恒为 False），
  `requirements[].kind = environment_choice`，载荷是 `recommendation`；回答走采用端点 / 选回内置，再 `recheck`。

## 授权影响摘要 / 认领 / 采用互斥 / 多作用域互斥（T06，ADR 0115，2026-10-05）

> 用户确认的是**这次安装的实际影响**，不是某个 plan_id。全文与取舍见 ADR 0115；这里是规则。

- **摘要只有一处算**：`deprepair.impact_of`（目标与作用域、具体安装集合 / 约束 / hash 模式 / adapter / 组、是否新建环境、私有 Python 下载、
  写入范围、回滚性质、目标环境与代〔不透明引用〕、`IMPACT_VERSION`）；`impact_digest` 是它的摘要。**不在里面**：进度 / 文案 / 计划 id / 有效期 /
  事实 digest / 规划输入指纹。门显示的（`offer_impact`）与绑定出的计划（`JointRepairPlan.impact` / `RepairPlan.impact`）共用 `_managed_scope`，逐字相同。
  新增一类影响要升 `IMPACT_VERSION`。
  **版本 2（Import Origin PR5b）**：多了 `user_specified`（用户指定、未经可信来源核实的包：`{import_name, requirement, trust}`，`trust` 恒为
  `TRUST_USER_SPECIFIED_UNVERIFIED`）。没有用户指定包时为空表；摘要含它，版本 1 的形状永远对不上。
- **对不上就是 `dependency_impact_changed`，认领之前、零副作用**：`prepare_async(confirmed_impact=)` / `start_confirmed(digest)`；响应带此刻的实际影响。
  会改用户自己环境的动作必须回显摘要（会话 400 `preparation_impact_unconfirmed`）；使用（采用）环境不含修改权限。
  **`POST …/prepare` 一律必填 `impact_digest`**（缺 → 400 `dependency_impact_required`）：前端回显的是 offer 里**用户看到的**那份，不是刚绑回来的计划自己的；
  只带 plan_id 会让「包名不变、环境代 / 约束变了」的计划通过名字比对、执行没人看过的影响。
  **所有「执行依赖变更」的入口同一道门**（Codex r4217992305，同一类缺口第二次）：`POST /api/engine/dependency/install`（单包）同样必填 `impact_digest`
  并作 `install_async(confirmed_impact=)`；MCP `tavotto_open_figure(prepare_dependencies=tavotto_managed|project_venv)` 必须同带 `prepare_impact_digest`
  （缺 → `dependency_impact_required`，不符 → `dependency_impact_changed`）；准备会话的动作认领走 `start_confirmed(digest)`。前端：单包执行发的是 UI 展示过的那份计划的摘要，
  `planMatchesDisclosure` 在卡片说过摘要时按摘要比对（包名相同、约束变了 → 停在确认页重新披露，不执行）。
  结构性守卫：`tests/test_dependency_impact.py::TestEveryExecutionEntryRequiresTheDigest` 扫 app.py / MCP 桥里每处 `install_async` / `prepare_async` / `prepare(` 调用必带 `confirmed_impact=`。
  不在此列：`/packages/run`（作业 = 用户自己敲的 op + 包名，作业内容已完整展示，环境指纹变了即 stale）、`managed/rebuild`（按账重放，不是新的授权影响）、采用 / 选回环境（不装包）。
- **认领幂等**：`_claim` 在起线程之前、锁内，联合准备与单包修复（`install_async` / `install`）一样；`start_confirmed` 在 `_lock` 里比较 + 认领，同一份摘要的在途作业
  （`_joined`）被另一个标签页 / 会话确认时认领原作业（`started=False, joined=True`，`add_listener` 追加监听），不起第二个 pip；不同摘要撞同一环境由 `envlease` 报忙。
- **采用与安装互斥**：`unless_installing(project, action)`（与 `_claim` 同一把锁）包住项目范围的采用 / 选回默认；候选环境本身在被改动时也拒；计划记
  `selection_signature`，执行前再比（`repair_plan_stale`）；`trigger=dependency_repair` 的记录不算用户的决定。**签名在目标解析 / 事实探测之前取**
  （`create_joint_plan` / `create_plan`），形成计划前再比一次，变了 → `repair_plan_stale`、不发计划（不把晚到的新签名记到按旧决定算的计划上）。
- **两张作业表不同名**：`deprepair._jobs` 是包管理的 `PackageJob`（`create_package_job` / `get_package_job`），`_active_jobs` 是在途依赖作业元数据（`_claim` / `installing` / `unless_installing`）；`reset_state()` 两张都清。
- **准备会话**：动作 `prepare_dependencies` 引用 `deprepair.start_confirmed`，phase `preparing_environment` 由依赖作业事实派生；终态 `done` 后同一会话按新环境重新检查，
  只重算差额（`dependency_delta`）；失败 / 取消在报告里带码并给**新的**授权动作；运行时缺包 = 新的一次尝试（outcome `needs_dependencies`）。认领了别人先起的作业不拥有它（不提供取消）。
- **多作用域互斥（D04）**：账的每一笔记 `scope`（脚本所在目录）；`_with_scope_check` 对着账核：已装但不满足本作用域声明的 / 需求 / 约束与别的作用域装的版本互斥 → `blocked`
  `dependency_scope_conflict`（带冲突项与出路）。老账无归属、同作用域改声明都不算。出路：`scope_policy=switch`（只对受管环境；新一代装本作用域全集、账换掉、`drops` / `changes` 进摘要、
  失败不动 active 与账）/ 子目录当独立项目。
- **全局显式解释器压着（E05）**：联合准备与单包修复一样不形成计划（`create_joint_plan` 先 `_refuse_if_pinned`）、门放行（`gate` 见 `offer.pinned` 回 None，不先让用户确认一次必败的安装）、
  offer 的 `impact` 为空并只带 `pinned = {source, variable}`（不带路径）、准备会话的 `dependencies` 检查项 `blocked`/`dependency_interpreter_pinned` 且不给授权动作；`dependency_pinned` 要答的事载荷另带被锁解释器里缺的 import 名 `missing`（≤8 个标识符，只在 requirement 里、不进检查项 detail 与诊断）；租约在手之后再复查一次
  （`_GenerationJob.refuse_pinned` / 原地路径 / 单包受管分支），确认窗口里被钉上也一个字节不装。
- **计划 / 作业 id 带前缀 `dp-`**（`new_plan_id`）：裸 `token_urlsafe` 约 1/32 以 `-` / `_` 开头，而 `taskdiag.ident` 要求首字符字母数字——那些作业的终局快照会悄悄存不进去。
- **终局进任务诊断**：`taskdiag.KIND_DEPENDENCY`，`deprepair.diagnostic_projection` 白名单（计数 / 闭集 / 稳定码 / 不透明摘要；包名、路径、pip 原文、镜像地址不进）。
- 看护：`tests/test_dependency_impact.py`、`tests/test_dependency_scope.py`、`tests/test_preparation_session_dependencies.py`、黄金向量
  `tests/golden/preparation_session_vectors.json`（新增依赖事实 8 条）。

## Import Origin Resolver 收口（ADR 0119，PR7，2026-10-11）

PR1–PR6 的规则分散在上面各节（PR1 / PR2 在「联合依赖准备」、PR3 在「环境建议 / 检查 / 采用」、PR5b 在「授权影响摘要」）；这一节只记**收口时钉死的边界**与它们的看护。决策与理由：
[ADR 0119](../../adr/0119-import-origin-static-evidence.md)；验收与逐条映射：`docs/implementation/import-origin-resolver/FINAL_ACCEPTANCE.md`。

- **两条路径，边界不许模糊**：默认扫描 / 建议 / 依赖门 `cache_only` / 静态索引（`distmeta`）**零执行**——不起候选解释器、不 import 用户包、不调任意 `find_spec`、不读候选环境（没授权）；
  授权检查（`POST …/environment/check`）才真起候选、真 import，**执行用户包的 `__init__`**，结果如实标 `executes_user_code` / `side_effect_free: false`。
  看护：`test_import_origin_safety.py`、`test_import_origin_metadata.py`（恶意包 `SIDE_EFFECT` / `.pth` / `sitecustomize` / finder）、`test_environment_coverage.py::test_the_default_scan_never_runs_user_code_and_the_authorized_check_does_and_says_so`、
  `test_project_scan_zero_exec.py`；真浏览器 `web/e2e/import-origin.spec.ts` ①（检查前后脚本一次都没被执行）。
- **默认扫描的代价有计数门禁**：`scripts/dev/import_origin_perf.py`（5 / 30 / 100 脚本，审计事件独立于扫描自己的账）与 `tests/test_import_origin_perf.py`（子进程里跑它）：额外子进程 / 网络恒 0、
  数据文件与 `.venv` 里的文件不被打开、读取随脚本数线性且 ≤ 项目源码字节加常数、同一份 cache 的第二遍零解析。**只断言计数，不断言耗时。**
- **来源事实不进任何诊断出口的内容**：依赖任务投影（`deprepair.diagnostic_projection`）、准备任务投影（`preparation.diagnostic_projection`，对 `dependency_preparation` 只读 `blocked`）、缺依赖现场
  （`deprepair.note_missing_dependency`）、全局诊断包都是**逐字段挑**。`origins` / `user_specified` / `suggested_distribution` / `candidates` / `dist_reasons` / `coverage` 一个都不读；
  会话检查项 `detail.origins` 只有计数与闭集原因码（`prepsession.origin_facts`，闭集外的原因码丢掉、不回显）。想让维护者在诊断里看到核验失败的原因码，只能加**闭集码**（`deprepair.DIST_REASONS`），不能带名字。
  看护：`tests/test_import_origin_diagnostics_privacy.py`（金丝雀全文搜索 + 键闭集 + AST 只读白名单键）。
- **本地模块名按 Python 的标识符规则判**（`importscan._is_module_name` = `str.isidentifier()`）：`数据.py` 是本地模块；与 `depresolve.valid_import_name`（ASCII 形状，PyPI 映射 / 候选解释器探针用）**刻意不同**——
  前者只在项目目录清单里逐字找文件，后者把名字交给别的进程。找不到的非 ASCII 名字仍不进映射，不会多出安装名。看护 `test_import_origin_cross_platform.py::TestPathSpelling`。
- **跨平台形状**能在任何宿主上模拟的那一半在 `test_import_origin_cross_platform.py`（路径拼写不改变结论、GBK / BOM / latin-1 源码、`RECORD` 反斜杠、`pyvenv.cfg` 盘符 + 中文用户名、`.pth` 盘符行、dist-info 大小写）；
  真 Windows 才有的（NTFS 大小写不敏感与 8.3 短名、junction 真实判定、`MAX_PATH`、`.pyd` / DLL 真实加载、冻结运行时 `sys.path`）列在 FINAL_ACCEPTANCE，不在这里声称。
- **真浏览器验收的夹具**：`tests/support/e2e_origin_world.py`（paper/ 项目、本地 wheelhouse、可选 `.venv`）与 `tests/support/e2e_offline_app.py`（`python -m tavotto` 的同一个入口，多套 `offline_world.apply_offline_managed_env`：
  基础栈换空表、宿主 site-packages 用 `.pth` 挂进新环境、pip 只从 `PIP_FIND_LINKS` 取包）。这两份**不 import pytest**（posix-e2e 腿没装）；放宽了什么由 `offline_world` 与
  `test_dependency_repair.py::test_managed_venv_creation_is_isolated_and_minimal` 对着钉。POSIX 专用，登记在 `tests/test_e2e_leg_topology.py::PLATFORM_SKIPS`。
- **两次授权不合并**：可信包（表 / 声明）与用户指定的包是两档信任，先装可信的、会话重新检查后才出现「需要确认」；合成一次需要让 `DependencyPrepareDialog.prepare` 带 `user_specified` 并重做摘要漂移判定（ADR 0119 §十）。
- **（已修，#938）** 用户确认包名并装好之后，表外名被已装的唯一 index 来源发行包满足，卡片回到 `ready`；`web/e2e/import-origin.spec.ts` ④ 断言这一点。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 内置 runtime 永不是安装目标
- import 名只认两档高置信解析
- 包名语法是安全边界、装前再验
- 计划绑定不是 `confirmed=true`
- pip exit 0 ≠ 修好（三层验证）
- 全局显式解释器生效时不提供任何目标（`pool.explicit_worker_python()`，#465）
- `_attempted` 只记 pip 成功那次、三种拒绝各自有 code（#466）
- 查找走 `pip index versions`、`--retries 1` 是判据一部分
- 体检执行的是 `worker.py` 文件本身（不是清单、也不是 `import worker`），全局与项目路径同一份体检（#435）
- **声明无损读法只有一份**（`packaging`，unknown / unsupported 不是空依赖，选中组里有就 `blocked`）
- 「需要」按 import 上下文判，本地模块永不装、unknown 永不猜
- 交给安装器的串一律重新序列化
- 跑前的门先找用户自己的环境（ADR 0079）：只读磁盘记录 + 问一次登录 shell，装齐按 import 判，装齐的里按 `userenvs.rank()` 挑最好的自动改用，用户显式决定过的一个都不碰（`_auto_adopt_allowed`），载荷与 SSE 只带 `env_id` 不带路径

## 速查表原要点（#815 精简时迁入，原文照搬）

速查表那一格为让 Codex 自动拼接留出余量而收成索引；下面是当时的全文，与上文同等有效。

- 内置 runtime 永不是安装目标；pip exit 0 ≠ 修好；用户显式决定过的环境一个都不碰；环境建议纯读、检查是唯一起候选的入口、采用要用户点（ADR 0114）；镜像只在网络失败或官方源太慢 / 超时、且无自配源时重试一次，两次共用预算

## 声明 roots（兼容性改造 P02，ADR 0122）

- 目标是受管环境时，**选中的声明里与脚本相关、且目标缺 / 版本不满足的**是安装 roots（`depplan.plan` → `requirements`），不再只做 constraint；用户自己的 venv 目标永不并入。
  「相关」只有 `depplan._relevant_declarations` 一处：能指到它的 import（无条件 / 函数体内 / 别名动态）或归不到发行包的 import / 非字面量动态导入；可选 / 条件 / `TYPE_CHECKING` 不算。
  「算不算」的绑定上下文只有 `depplan._is_binding`（import 分类）与 `_binding_dynamic`（非字面量动态导入）两个入口，互斥 provider 的冲突触发（`_arbitrate_providers`）同用它们：
  `try: import cv2 / except ImportError`、`TYPE_CHECKING` 或条件下的 `import cv2` 不触发冲突；`try` / 条件 / `TYPE_CHECKING` 里的 `importlib.import_module(name)` 不让声明变相关。
  扫描器为此在 named / relative import 的内部 `enclosing` 保留完整外围保护，别名字面量沿本地闭包（包括包内相对导入）继承；
  `_join_enclosing` 让任何层的条件 / 可选 / 类型检查优先于函数体的延后，不能拿公开 `CONTEXTS` 的旧聚合排序合并保护。
  非字面量动态导入同用完整外围与本地闭包传播，缓存重访也重放其上下文、源码仍只读一次；公开 `dynamic` 字段形状不变。
  分类的 `ImportClass.enclosing_contexts` 保留同名各处的外围集合，由 `_is_binding` 判有没有绑定来源（`conditional` 与 `deferred` 不能只按枚举强弱合一）；
  普通 named import 的内部外围只为到达别名时保留来路；分类只在含 dynamic 候选时消费该集合。两字段均不进 `to_payload`，公开 `context` / `needed` 原样。
  仲裁出的 provider（`cv2` 的 headless 等）只在脚本确实 import 那个模块时相关——未 import 就不相关，连「有未解释 import」也不让它变相关。
  `declared_gaps` 对外截到 `MAX_DECLARED_GAPS`（超出时带 `declared_gaps_total`），但 `root_trigger` / 状态一律用完整集合判：先判定、后截断。
- 差集（`JointPlan.declared_gaps`）≠ 安装集合：前者相对**此刻跑脚本的环境**，后者相对**目标**。相关差集 + 跑脚本的环境归 Tavotto（`deprepair._run_env_ours`）才让计划 `ready`；来源标签与计划共用 `managedenv.is_managed_python`，归属按**路径身份、不 realpath**（叶子 `interpreterpath.same_python`，`pool.same_python` 同一实现，比登记的各代 `bin/python`）——托管 venv 的 `bin/python` 常是指向基础解释器的软链接，realpath 会把用户当前用的系统 python 判成「我们的」；
  用户的系统 / 本进程解释器只记录偏差（`action=recorded`），不静默升降包。`declared_gaps` 是可选字段，`plan_version` 不升。
- 没有 import 名的 root 照样进账与装后核验（`install_only` 里 `import_name=""`）；`needed_imports` 一律滤掉空名，别拿空串去 probe。
  hash 模式同样登记实际安装集合里的相关声明 root（沿用 `_relevant_declarations`），以便换回非 hash 后按账重建；不把无关锁条目一律登记为 roots，锁的安装集合与 hash 输入不变。
- 互斥 provider 只有一张表 `depresolve.ALTERNATIVE_DISTRIBUTIONS`：声明点名一个 = 它胜出；点名两个 = `dependency_conflict`；没点名 = curated（观察到的不是授权）。
  冲突与「能否 ready」都按**本计划实际安装集合**判，不看「是否 roots 模式」这个全局开关：点名的两个 provider 只在脚本 import 了那个模块、或它们真会被装（受管环境按声明装的 roots；hash 模式整份锁）时才冲突，无关脚本不被拦；hash 模式下相关缺口同样让计划 `ready`（`_arbitrate_providers(installing)` / `declared_install`）。
  账本合并（`generation_requirements`）与记账（`forget_install`）同源，不把被替掉的 provider 带回。
- 看护：`tests/test_dependency_declared_roots.py`（计划层、账本）、`tests/test_dependency_transaction.py::TestDeclaredRootsTransaction` / `TestRunEnvOwnership`（真 generation + 离线 pip）。

## Import 来源进安装决策（兼容性改造 P03，ADR 0123）

- **观察不授权**：安装名只有三条通道（项目声明 / 表 / `user_specified`，`INSTALLABLE_SOURCES`）。`depplan` 读观察（`distribution_candidates`）只喂披露字段 `JointPlan.provider_decisions`，
  不得流进 `requirements` / `constraints` / `missing` / `identity` / 影响摘要；`deprepair` / `depresolve` 不读观察字段。行为看护：有无索引（`dists=None`）`requirements` / `identity` 逐字相同。
- `provider_decisions`（可选字段，`plan_version` 不升）：`basis` ∈ 三档、`action` ∈ `depplan.DECISION_ACTIONS`、`observed` 含 editable / 本地 / VCS 并标 `reproducible=false`、`replaces_observed`。
  editable / VCS / 本地 wheel 的观察**从不**折成 PyPI `name==version`；披露不带路径与文件内容。
- 互斥 provider 的 `resolution_source`：声明仲裁替掉表里的名字时是 `project_declared`（`depplan._source_of`）。
- 切换 provider 的作用域：`deprepair._scope_conflicts` 的 `via: "provider"`——别的作用域仍记着互斥 provider 时 `dependency_scope_conflict`（出路同 D04），同一作用域改声明是正常换，无归属老账不参与。
- 成功回执 `result.providers`：`{import_name, distribution, version, source, provenance, generation}`，`provenance` 来自装后重读的静态索引（`_verify_distributions` 的返回值），读不出留空。
  **每条成功安装的对外终态都带它**（托管联合 / 托管单包修复 / 首次装包 / 项目 venv 联合 / 项目 venv 单包 / 包管理原地装·升；卸载不带）：代事务路径原样转交其 `providers`；原地装没有「代」故 `generation` 为空。项目 venv 单包与联合安装同经 `_verify_distributions`，用户指定的包无可读提供者证据仍失败关闭；包管理原地装没有重读提供者元数据故 `provenance` 为空。`source` 缺失一律在 pip / 换代之前拒（`_require_record_sources`）。
  hash 锁的 `provider_decisions` 与已扫描 import 的 `install_only` 按同一份实际安装集合 `installing`（整份选中锁）生成，不拿 active 环境里另一种 provider 的满足状态抵消本次安装记录（#970）；不因此增加锁外需求或改变仅声明依赖的记账规则。
- 看护：`tests/test_dependency_origin_install.py`（计划层，四 provider × 声明 / 观察、editable / 本地 wheel / VCS、本地 helper / namespace、显式选择）、
  `tests/test_dependency_provider_scopes.py`（真 generation + 离线 pip：安装集合 = 脚本实际 provider = 回执；跨作用域切换；失败不动旧 active）。

## 声明读取边界与「不送 pip」的名字（ADR 0061 §十，2026-10-21）

- **声明只读到最近的项目标志**：`depresolve._decl_dirs` 从脚本目录往上，到含 `PROJECT_MARKERS`（`.git` / `pyproject.toml` / `setup.cfg` /
  `setup.py`）的目录为止；`is_broad_folder`（家目录、桌面 / 文档 / 下载、盘符根）一律不读，遍历到就停。`project_declared()` 与
  `declared_intents()` 共用，PEP 723 只看脚本本身。
- **三类名字不送 pip**：`NOT_PIP_INSTALLABLE`（ROOT；声明里的同名发行包也过滤，进 `JointPlan.not_pip_installable`）、脚本字面量 `sys.path`
  目录里找不到的 import（`origins[].local_module_missing`）、没有可信安装名的表外名（只有预填，用户确认才成 `user_specified`）。前两类不预填，
  `user_specified` 对它们抛 `UserSpecifiedRejected(NOT_APPLICABLE)`。
- **`importscan` 的字面量搜索根**只认 `__file__` 目录 + 字符串字面量（`_literal_dir`），至多 `_MAX_LITERAL_ROOTS` 个，词法钉在项目内（项目外的有界放宽见下）；
  新增标签 `sys_path_literal`（证据码同名）。表达式里的名字只在一种情形下按值认（`_dir_consts`，TVD-705N）：模块层顶层无条件的单目标
  赋值、整份文件里同名只绑定这一次（任何作用域的再绑定 / `global` / `nonlocal` 都不认；有星号导入或 `globals()` / `exec` 等动态改写时整份不推断）、绑定在 `sys.path` 那一行之前，且值本身也是这些形状
  （`ROOT = Path(__file__).resolve().parent` → `str(ROOT / "source")`）；其余变量照旧不认。
  认 `Path(…).parents[N]`；同一行分号连写按（行, 列）分先后。**项目外的这类目录也认**（TVD-22EY，ADR 0061 §十 2026-11-02 补充）：
  读的边界 `_Scanner.bound` 放宽到公共祖先，至多上 `_MAX_OUTSIDE_LEVELS` 级，大文件夹 / 家目录及其祖先 / 盘符根 / 跨盘符不认，项目外的目录此刻不存在也不认（照旧 `deferred_unverified`）；
  看护 `TestLiteralDirOutsideProject`。
- **找不到的包点名**：`deprepair.not_found_detail` → `RepairError.extra["not_found"]` → 终态进度 `not_found`；前端 `repairShortMessage(code, notFound)`。
  不做「剔除后重试」（会破坏 `generation_atomic` 与装后核验，理由见 ADR 0061 §十）。
- 看护：`tests/test_dependency_declaration_boundary.py`、`web/src/components/repairNotFoundNamed.test.tsx`。

## 缺包形态向量表（2026-11-01）

「这个缺包怎么认」修过 #1418 / #1426 / #1494 / #1507 / #1564 / #1582 六轮，每轮冒新边界。这些形态现在收在一张闭集表
`tests/golden/missing_package_shapes.json`（真实最小夹具 → 现有判定入口 → 期望结论），由 `tests/test_missing_package_shapes.py` 逐条驱动。
**新的缺包工单必须先在这张表里加一条向量**（形态不在 `SHAPES` 里就先加形态），再改产品代码；修的是已有形态的新写法，也加一条同形态的向量。

## 受管环境的源码构建（ADR 0221 修订 §九-1，第 9 期）

`--only-binary=:all:` 是一键路径的底线（理由见 `pip_install_argv` docstring：sdist 会调本机编译器，失败原因在 Tavotto 控制面之外），**默认 argv 一个字节不变**。唯一的口子是修复会话的 `install_packages(allow_source_build=[包名])`（细则与守门在 `ai-fixtools-change.md`「源码包」条）：

- `pip_install_argv(source_build=…)` 只对点名的包追加 `--no-binary <名>`，**位置在 `--only-binary=:all:` 之后**（反序会被 pip 清空）；其余依赖、构建依赖仍只许 wheel。
- 只在 Tavotto 受管环境里（`managedenv.is_managed_python`）；内置 runtime 永不是安装目标、用户显式选过的环境一个都不碰——这两条对源码构建同样成立，且更严（Conda / 用户 venv 也拒）。
- 总预算 `SOURCE_BUILD_TIMEOUT_S`（1200 s，装包默认 `INSTALL_TIMEOUT_S` 900 s）；`_PipWatch(building=True)` 进构建阶段后不判卡住、不判第一次预算（见到 `Collecting` / `Downloading` 才回联网判定）。普通装包的 `_PipWatch` 行为不变。
- 失败闭集在 `engine/sourcebuild.py`：`source_build_no_compiler`（带 `needs_system_component`，第 12 期接）/ `source_build_failed` / `source_build_timeout`；放行前的 `source_build_not_needed` / `source_build_unavailable` / `source_build_check_first` / `source_build_env_not_allowed`。放行判据 = 索引事实（最新版无 wheel 有 sdist）+ 默认 argv dry-run（这条需求 wheel 装不上），缺一不可。
- 看护：`tests/test_fixtools_source_build.py`。
