# AI 修复工具箱 D2a：「改」组、run_command、系统组件、link_data_file

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_fixtools_change.py`、`tests/test_fixtools_command.py`、`tests/test_fixtools_link.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 245
改到: `fixtools/change.py`、`fixtools/snapshots.py`、`fixtools/executors.py`、`fixtools/command.py`、`fixtools/cmdsandbox.py`、`fixtools/link.py`、`engine/syscomponents.py`
主题: 修复工具箱 D2a 改 / run_command / 系统组件 → `ai-fixtools-change.md`
必守要点: 改修复工具箱「改」组、run_command、系统组件、link_data_file 前先读本细则；全文在细则里
-->

### D2a：「改」组（`change.py` / `snapshots.py` / `executors.py`，ADR 0149 §七）

工具：`install_packages`（`listed`）、`switch_execution` / `switch_workdir` / `set_run_environment`（见下专节）/ `fix_entry`（登记的入口已不在脚本里：同 `entryfresh.reconcile`，只改注册表一个字段，不弹卡不打快照、幂等，TVD-CHR5）/ `change_python` / `convert_script` / `rollback`（`tavotto`）、`select_environment`（`user_env`）。`run_command` 见下面专节。
看护 `tests/test_fixtools_change.py`。`FIX_SESSION_TIERS` 放行 observe / run / tavotto / listed / user_env / outward，**放行 ≠ 不问**：要不要问用户由各工具自己经 `FixContext.ask` 把关
（`change.approve`：没有 `ask`、回答不是 `yes`、`ask` 抛了、超时，一律 `needs_approval` 且审计记 `blocked`；通过则审计记 `approved_by=user`）。

- **执行都在既有出处里，本包不自己拼命令**：装 / 卸包 = `deprepair._pip_install` / `_pip_uninstall`（同一份 argv、只装 wheel、镜像回退）+ `pool.mutating_environment`（环境独占锁），
  需求串先过 `depresolve.parse_requirement`（`-r` / URL / 路径 / extras / 标记死在那里）；**名单** = `convertdeps.in_allowlist`（`autoinstall_dists.txt`，PyPI 公开下载量生成）：名单内不问、名单外 `ask`；
  `convertdeps.describe_env` 判为系统自带 / 内置 runtime 的解释器永不装（`env_not_installable`）。切运行方式 = `execpolicy.set_mode`（`safe` → `safe_only`，`native` → `compatible`；
  把用户明确选过的 `safe_only` 放宽要先问）。换环境 = `projectenv.remember(..., automatic=False, trigger="user_selected")`。
  执行器全部可经 `FixContext` 注入（`installer` / `uninstaller` / `freezer` / `python_changer`）；**测试一律注入假的，不往真实环境装包**。
  `change_python` 缺省接 `executors._default_python_changer`（#1342 `pyversionfix` 的公开入口 `plan_python_change` → `apply_python_change`：只在 Tavotto 受管环境另建、不碰用户环境、私有 Python 锁里没有的版本不下载；本机关了 `TAVOTTO_AUTO_PYTHON_CHANGE` 或版本推不出就如实报错，不换；修复会话暂无进度事件通道，下载进度不推前端）。**依赖安装在途先等**（TVD-22EY）：`apply_python_change` 开头若 `deprepair.installing(project)`（读 `_active_jobs`）为真，等它结束（不设时钟上限，维护者裁决 2026-11-02：只要这个项目在途作业的进度记录还在变——`deprepair.project_progress`，别的项目的进展不算（Codex #1632 P2）——就一直等；连续 `pyversionfix.INSTALL_STALL_SECONDS`=600 没有进展才判卡住；`INSTALL_WAIT_POLL`=0.5，响应取消；开始等时报阶段 `waiting`，准备卡片显示「正在等另一个安装完成…」）；判卡住或竞态里撞上 `dependency_install_busy` → 执行器映射成 `env_busy`（与 `_default_installer` 同码）并在 message 里写明 Retryable、可再调；`ERROR_IN_USE_BY_NATIVE` 原样透传、不标可重试（要用户自己结束脚本）。工具结果契约没有额外字段，可重试只写在 message 里，可经 `python_changer` 注入替换；`convert_script` 没有执行器（见下，只记交接）。
- **快照**（`snapshots.py`）：除 `rollback` 外每个会改东西的工具执行前先 `snapshots.take`，存 `data_dir()/cache/fix_snapshots/<会话>/<id>.json`：项目设置里 `execution_policy` / `environment` 两个键的原值（含「没有」）+
  数据改指与工作目录设置、目标环境的 `pip freeze` 解析成 `{规范名: 版本}`（只留 `名==版本` 行，URL / 路径行不存）+ 环境目录顶层条目名。**打不出快照就不改**（`snapshot_failed`）；快照 id 进工具返回与审计行 `snapshot` 字段；每会话留最近 30 份。
  `rollback` 只认本会话 + 本项目的快照、id 形状固定（`snap_<时间>_<6 位十六进制>`）；设置**精确恢复**（原来没有的键清掉，并 `projectenv.reset_cache`）；包按 freeze 差异——快照后新装的卸掉
  （`pip` / `setuptools` / `wheel` 不卸），被改版本 / 被卸掉的装回快照里的版本，走同一条 `executors`。
- **`run_command`**：D2a 拆出、#1374 以两档落地，见 D2a 之后的「`run_command`」一节。
- **`convert_script`（交接，ADR 0149 §七 2026-10-24 修订）**：不写任何文件、不打快照、不弹卡，只在 `ctx.handoff` 记 `{kind:"convert", script:<项目相对 posix 路径>, library}`，让会话收尾后界面接上 ADR 0143 的「生成可编辑版本」流程（校验 / 对照 / 采用，原脚本不动）。
  脚本必须在项目内（解析符号链接后）、是 `.py` 文件；`library` 取 `rasterhint.LIBRARIES`，缺省取准备报告里 `no_figure_hint`（`raster_script`）指认的库，两者都没有 = `bad_arguments`；`ai_convert.enabled()` 为假 = `unavailable`。
  `finish` 的 outcome 多一个 `convert`：只有 `ctx.handoff` 已设置才合法（否则 `bad_arguments`）；会话公开状态在 outcome 为 `convert` 时带 `handoff`（只 `kind` / `script` / `library` 三键），审计照记 `finished: convert`。内置循环与 CLI 的 MCP 回调共用同一个 `finish`。
- **#1361 三条**：`_copy_project` 只复制普通文件（FIFO / socket / 设备及指向它们的链接跳过、记 `skipped["special"]`、结果 `copy_incomplete`，复制前再 `S_ISREG` 核一次防枚举后被换成 FIFO）；
  `list_environments` 列满 30 条时如实报 `[showing 30 of N …]`，本项目当前 / 选过的环境排前，`match` 参数按名字 / 来源 / 路径片段筛（被列出的才登记 id）；`_copy_project(…, reads)` 回传实际复制了内容的链接目标，`try_run` 逐个 `ctx.note_read(…, "try_run")`。
- **freeze 的「可用」按成败判（#1371 P1）**：`default_freezer` 成功回文本（全新空环境是 `""`）、失败回 `None`；快照的 `freeze_available` = 拿到了没有，不按输出是否为空。

### `run_command`：任意命令，两档（`fixtools/command.py` / `fixtools/cmdsandbox.py`，#1374，ADR 0149 §七修订）

`tier=user_env`、`waits_for_user`。看护 `tests/test_fixtools_command.py`。参数：`argv`（列表）或 `command`（字符串，`shlex` 拆，**不经 shell**）二选一；`timeout_s`（默认 60、上限 300）；`outside_sandbox`（布尔，第②档开关，必须配 `reason`）；`reason`（一句给用户看的话，≤300 字，没沙盒的机器上可不给）；`cwd`（`scratch` 默认 / `project`，`project` 只给第②档）。
先过**硬拦表**（`hard_block_reason`，命中**不问用户**直接 `hard_blocked`，审计 `blocked`，两档都适用）：sudo 类、磁盘 / 关机类、起 shell（先剥掉 `env` / `nohup` / `timeout` / `nice` 等包装器再判）、管道进 shell、shell 语法、`dd of=/dev/…`、对根 / 盘符 / 主目录的递归删改权限、
**宿主代理入口**（`osascript` `launchctl` `open` `systemd-run` `systemctl` `loginctl` `busctl` `gdbus` `dbus-send` `xdg-open` `xdotool` `docker` `podman` `nsenter` `crontab` `at` `schtasks` `reg` `wmic` …）、指向 `ReadScope` 硬拦区的参数。硬拦表是**第一道**，不是安全边界——沙盒才是（`env_contains_project` 之类的结构检查也在问用户之前）。
**装包 / 建环境 / 改 wheel 的形状拦截**（`fixtools/installguard.py`，错误码 `use_install_tools`，硬拦表之后、弹卡与起进程之前，两档都适用，审计 `blocked`）：pip / `python -m pip` / uv / conda 家族 / poetry 等的写操作、`python -m venv|ensurepip|wheel`、`setup.py install`、对 `.whl` 的 mv / cp / zip 等改动，一律拒并指向 `install_packages` / `change_python`（第六轮评测：DeepSeek 把别的 Python 小版本的 wheel 改标签后硬装）。只读查询（`pip list|show|freeze|check|index`、`conda list|info|env list`、`uv pip list`…）放行，其余认不出的拒；清单见模块文档，`tests/test_fixtools_command.py` 有逐条表。小实验（`run_snippet`）起不了进程、写不进项目、断网，pip 起不来（`tests/test_fixtools_snippet.py`）。`install_packages` 的需求串里 `.whl` / 压缩包文件名也不收（`depresolve.parse_requirement`）。

- **第①档（默认，加固沙盒内）**：`cmdsandbox.sandbox_kind()` 找 sandbox-exec / bwrap 并**探一次**（加固后的沙盒里真能跑 Python 才算可用）；没有 → 这台机器只有第②档，默认调用**直接弹第②档的卡**（见下「Windows / 无沙盒」）。可写清单 `command_writable_dirs`：命令自己的临时目录（`data_dir()/cache/fix_commands/<uuid>`，cwd 与 TMPDIR / TEMP / TMP 都是它，用完 `trial._remove_tree` 带重试清理）、
  目标 Python 环境前缀（`writable_envs`：`ctx.env_prefixes`（取前缀里的解释器）+ 已登记 env id 的解释器前缀，**所有候选统一**按 `convertdeps.describe_env` 判种类，系统自带 / 内置 runtime 一律不放；落在或盖住 Tavotto 安装目录 / 应用包 / 内置 runtime 的前缀、找不到解释器的前缀、浅到只有一两级的路径也不放；**项目内的 `.venv` 只放那个子目录**）、pip / conda 用户缓存（标准位置 `~/.cache/pip`、`~/Library/Caches/pip`、`~/.conda`，不读 pip.conf）。
  **可写前缀若是项目根或其上级 → `env_contains_project`**（问用户之前拒）。**允许联网**。凭据位置（`DENY_HOME_RELATIVE` 里实际存在的）在沙盒里连读都拒（bwrap 目录换空 tmpfs、文件盖 `/dev/null`；macOS `deny file-read*`）。
  环境：`cmdsandbox.clean_env` 去掉密钥类变量（名字带 KEY / TOKEN / SECRET / PASSWORD / AUTH …）与宿主代理入口变量（`DBUS_SESSION_BUS_ADDRESS` `DBUS_SYSTEM_BUS_ADDRESS` `XDG_RUNTIME_DIR` `DISPLAY` `WAYLAND_DISPLAY` `XAUTHORITY` `SSH_AUTH_SOCK` `GPG_AGENT_INFO` `DOCKER_HOST` …），`TMPDIR` 指向临时目录，`TAVOTTO_PROJECT` 给项目路径（项目只读）。
  卡：`{kind:"approve", tool:"run_command", summary, command(完整、已脱敏), cwd:"scratch", sandbox:"hardened"}`。沙盒拒写失败（退出码非 0 且输出含 `Operation not permitted` / `Read-only file system` / `PermissionError` …）→ 结果末尾加 `sandbox_denied:` 提示，说明可以申请第②档，**不替模型申请**。
- **第①档逃逸面与对策**（#1371 评审点名）：Linux：`/run` 空 tmpfs（user D-Bus 总线、`systemd-run --user`、docker.sock、`/run/dbus` 全不可见；`/var/run` 若是独立目录同样覆盖，常见情形是指向 `/run` 的链接）、`/tmp` 空 tmpfs（X11 路径套接字）、`--unshare-ipc/pid/uts`、`--new-session`（没有控制终端，无法 TIOCSTI 注入按键）、`--die-with-parent`；
  `/etc/resolv.conf` 常是指向 `/run/systemd/resolve/…` 的链接，所以 `/run` 清空后把那几个 resolv 文件只读放回（**只放文件**，不放带 varlink 套接字的目录）。项目恰在 `/tmp` 下时只读挂回。
  macOS：见下面的 profile 与白名单。
- **macOS profile**（`cmdsandbox.macos_profile`）：`allow default` 基线 + `deny file-write*` 只放清单内目录与 `/dev/null`（不放 `/dev/tty`）+ `deny appleevent-send` + `deny mach-lookup` 后**只放** `MACH_LOOKUP_ALLOW` + `deny process-exec` 指向 `EXEC_DENY` + `deny network-outbound (remote unix-socket)` 只放 `/private/var/run/mDNSResponder` + `(deny signal)` 只放 `self` / `children` / `same-sandbox`
  （写成 `(deny signal (target others))` 实测拦不住同用户的别的进程）。**mach-lookup 白名单来源**：Apple 自带 `/System/Library/Sandbox/Profiles/system.sb` 的基础块与 `(system-network)` 块，取其中只读查询的最小子集——DNS `com.apple.dnssd.service`；系统代理与网络配置 `com.apple.SystemConfiguration.configd` / `.DNSConfiguration` / `.SCNetworkReachability`、`com.apple.networkd`
  （Python 的 `_scproxy` 靠 configd 读系统代理，国内常见的系统代理 / TUN 环境下 pip 要它）；证书链校验 `com.apple.trustd` / `.agent`（curl / git 等系统 TLS 客户端）；用户与组查询 `com.apple.system.opendirectoryd.libinfo` / `.membership`、`com.apple.system.DirectoryService.libinfo_v1`。
  **刻意不放**：`cfprefsd`（能代写用户偏好 = 宿主代写）、`launchservicesd`、`pasteboard`、`securityd` / `SecurityServer`（钥匙串）、`tccd`、任何 XPC 应用服务。先严再按用例放。真机核实：Python 联网 / DNS、pip download、curl HTTPS、uv 在此 profile 下可用，`bootstrap_look_up` 对 launchservicesd 返回拒绝而 trustd 通过。
- **第②档（沙盒外执行，用户单独点头）**：`outside_sandbox: true` + `reason`。顺序固定：参数 / 硬拦表 → **规模预检**（`list_scripts`：项目内 `.py` / `.pyw` / `.R` / `.r` / `.m`，**按后缀保守纳入、读原始字节、不要求能解码**（cp1252 / GBK 声明编码的合法 `.py` 同样护着，判不出语言的 `.m` 也备份）；跟随目录链接按真实路径去重防环、不进 `ReadScope` 硬拦区 / 环境前缀 / `.git` `node_modules` `.venv` 等；
  **1000 个 / 32 MiB / 20 万目录项封顶，超限 `scripts_too_large`，不问用户**）→ 弹**单独的 danger 卡** → 点了才打快照 → `scriptlock.script_guards`（排序、非阻塞抢全、抢不齐退避，30 s 超时 `scripts_busy`，不起命令）→ **锁内读基线** → 起命令 → **锁内核对**，被改 / 被删的经 `snapshots.restore_script`（持锁、`write_script` 原子写、保留权限位）写回原字节。
  卡：`{kind:"approve", tool:"run_command", danger:true, summary:"…会在沙盒外运行，可以修改你电脑上的文件", command, reason, cwd, scripts:<备份个数>, sandbox:"outside", details}`；前端红色强调（`danger-tinted` 主按钮「在沙盒外运行」、次按钮「不了」，完整命令在可见区，理由与备份说明在折叠详情里以守「一句话读懂」）。只对这一条命令有效，不记成长期授权（再来一次照样问）。
  结果多 `scripts_backed_up: N` / `scripts_restored: N (…)` / `scripts_not_backed_up` / `scripts_restore_failed`（后者 `is_error`，`code=scripts_restore_failed`，让模型告诉用户）。**不自动升级**：第①档任何失败都不会让第②档无卡执行（`test_a_refused_write_in_the_sandbox_suggests_tier2_but_never_runs_it`）。
- **用户看到的 = 实际执行的**：命令（`argv` 拼成一行）超过 `CARD_COMMAND_CHARS`（8000）字符，或 `reason` 超 300 字，审批**之前**就拒（`command_too_long_to_show` / `bad_arguments`），两档都适用；卡上的 `command` 不截断（脱敏只会让它更短）。
  参数开头的 `~/`（只读工具脱敏后的主目录路径）在政策检查、审批和执行之前统一展开；不启用 shell，也不展开变量、通配符或命令替换。
- **进程树**：命令的直接进程退出（或超时被叫停）后，`_reap_tree` 结束并**确认**整棵受管进程树退出，才收输出、才核对 / 放锁。POSIX：命令在自己的新会话 / 进程组里，`killpg(SIGKILL)` 到 `ProcessLookupError`（组里一个不剩）才算干净；Windows：Job Object（`KILL_ON_JOB_CLOSE`）终止并等活动进程归零，起不来退回 `taskkill /T`（Windows 路径未在 Windows 上实测）。确认不了时结果带 `processes_left`。这样后台孙进程既绕不过时限，也不会在第②档核对、放锁之后才去改脚本。盲区：自己 `setsid` 逃出进程组的进程 POSIX 上追不到（Linux 沙盒内有 `--unshare-pid`，随 init 退出全被收掉）。
- **快照与可写清单同源**：快照覆盖 `writable_envs` 里**每一个**命令获准写入的环境（`change_python` 新建、只靠 `env_prefixes` 进来的都算；没登记 id 的现场登记 `cmd_env_<hash>`），不只会话创建时的前缀。
- **Windows / 无沙盒**：#1358 之前没有沙盒，只有第②档（备份 + 单独点头照旧）：不带 `outside_sandbox` 的调用也直接弹第②档的卡，不返回错误让模型重试（TVD-V7R4，模型没重试时用户点了批准却什么都没发生）。没给 `reason` 时卡上没有 `reason` 字段，前端显示 `aiFix.outsideNoSandbox`。这不算自动升级：有沙盒的机器上第①档失败仍只提示。
- **Windows 的程序名**：不经 shell 时 CreateProcess 只补 `.exe`，所以审批之前由 `_windows_program` 解析不带路径的程序名：`conda` → 环境所属安装的 `Scripts\\conda.exe`（`launcher.find_conda_exe`），PATH 上的 `.bat` / `.cmd` → 全路径；卡上显示解析后的路径。盲区：批处理由 cmd.exe 解释，参数里的 `&` 等不经我们转义（同 `.bat` 全路径，用户在卡上看到完整命令，第②档本来就能跑任意程序）。
- **审计行**：多 `sandbox ∈ {hardened, outside, none}`（`none` = 没执行：被拒 / 没沙盒 / 未获同意）与 `command_tier ∈ {1, 2}`；命令、理由的文字**不进审计**（只记长度），`outside_sandbox` 布尔照记。执行前打快照（设置 + 目标环境 freeze）。
- **活动与看门狗**：前端把 `activity.tool=run_command` 映射成「正在运行命令…」；命令在跑是在途工具，不算卡住；等卡片也不算。
- **已知盲区（如实）**：
  - 第①档 Linux：**抽象命名空间 unix 套接字**仍可达（X11 在 Linux 上也走抽象地址；不 `--unshare-net` 才能联网装包）。seccomp-bpf 看不到 `connect` 的地址，不能「只拦抽象地址」；整个禁 `socket(AF_UNIX)` 会弄坏 asyncio / multiprocessing 且可用 `socketpair` 绕——不做。
  - 第①档：联网 + 能读项目与主目录 = 命令可以**外传它读得到的东西**；只有 `DENY_HOME_RELATIVE` 里的凭据位置被藏起来，项目里的 `.env` 之类靠硬拦表挡参数、挡不住命令自己去读。环境前缀与 pip / conda 缓存可写 = 命令能在用户环境里放任何东西（装包的本意），缓存可被投毒。
  - 第①档 macOS：sandbox-exec 是 Apple 标 deprecated 但仍可用的接口，`allow default` 基线只显式拒了上面几类；mach 白名单外的服务一律拒，个别系统工具可能因此异常，需要时走第②档或按用例放。沙盒内允许起子进程（包括 shell），硬拦表只看 argv[0]，所以 `python -c` 之类能做的事都在沙盒里。
  - 第②档的备份**只覆盖项目内的用户脚本**：其它文件、项目外、环境、数据文件不保护。命令期间用户在**外部编辑器**里保存同一份脚本（不走 `scriptlock`）会被当成命令的改动，结束后恢复成命令前的版本；命令把脚本换成同名目录 / 链接则恢复失败（如实报）；命令新建的文件不删；基线在内存里，Tavotto 在命令期间被杀就无法恢复。
  - 第②档持锁期间，界面里保存这些脚本会**阻塞等待**（不是失败），命令结束才落盘（最长 300 s 加快照时间）；锁只管走 `scriptlock` 的入口。审批卡开着期间的编辑不是盲区——基线在点头之后才取。

### 系统组件：`install_system_component` / `ask_user_to_install`（`engine/syscomponents.py`、`fixtools/syscomponents.py`、`resources/system_components.json`，ADR 0221 §九-3，修订分期第 12 期）

看护 `tests/test_system_components.py`（所有下载 / 签名校验 / 提权 / 注册表都是 `SystemComponentHooks` 桩，autouse 夹具让真实实现「被调到就失败」）。**不放开「管理员身份跑任意命令」**：修复 Agent 能请用户装的系统组件只有随版本内置的那一份清单；`run_command` 的硬拦表（sudo / runas / pkexec …）一字不动，系统提示明令不得用它装系统组件。

- **清单**：`resources/system_components.json`（schema 1，`validate_manifest` 严格闭集：未知键 / 非 https / 地址主机不在 `redirect_hosts` / `.exe` 之外的文件名 / 参数不是简单开关 / 提权 argv 不是绝对路径，整份拒收）。每项 `{id, platforms, mode, title_zh/en, why_zh/en, source, elevation, verify, manual}`。`mode=auto`（才下载 + 提权）：`vcredist_x64`（Windows）、`xcode_clt`（macOS）；`mode=manual`（只给「请你来装」卡）：`msvc_build_tools`（Windows）、`c_compiler` / `python_headers`（Linux，按 `/etc/os-release` 的 `ID` / `ID_LIKE` 选 apt / dnf / pacman / zypper 一条命令，认不出给通用一句话）。**id 与第 9 期源码构建模块（`sourcebuild`）的 `needs_system_component` 闭集对齐**；新增一项 = 改清单 + 过评审，不是改代码。Linux 的 `pkexec` + 点名包自动装 ADR 写了但本期不做（只给命令，用户自己 sudo）。
- **`install_system_component(id)`**（`user_env` 档、`waits_for_user`）：唯一参数是清单 id，**卡片文字 / 来源 / 参数全部来自清单，模型写不进去**。顺序：id 在清单（否则 `unknown_component`）→ 平台适用（`not_for_this_platform`）→ `mode=auto`（`manual_only`）→ 已装好（verify 过）直接回、**不弹卡** → **每次**弹 danger 卡 `{kind:"approve", tool:"install_system_component", danger:true, component, title, why, source, elevation}` → 安装。不打快照（不改设置也不改环境里的包；系统组件 Tavotto 回滚不了，结果里不写 rollback）。
- **Windows 流程**：下载到 `data_dir()/cache/system_components/<随机>/`（**唯一出站** `syscomponents._opener`，经 `tlstrust`；大小上下限；只许 https；重定向只许清单 `redirect_hosts`、最多 4 跳；开头必须是 `MZ`）→ 以 `CreateFileW(FILE_SHARE_READ)` **持住文件**（拒写拒删）→ 记 SHA-256 → PowerShell `Get-AuthenticodeSignature` 取事实 → `judge_signature` 判（纯函数：`Valid` + 叶证书 `CN`、`O` 各恰一个且精确相等 + 链根 `CN` 在清单闭集内；清单给了 `root_sha1` 就另加指纹）→ 再比一次 SHA-256、并确认下载目录里**只有这一个文件**（提权安装器会从自己的目录加载 DLL；`workdir_changed_after_check`）→ **同一路径**经 `ShellExecuteExW` 动词 `runas` 启动，参数只有清单里写死的 `/install /quiet /norestart`，等退出（≤ `wait_s`）→ 以注册表 verify 为准（64 / 32 位视图都读；退出码只用来区分 `authorization_declined`（UAC 被拒 1223）/ `install_still_running`（超时：提权进程杀不掉，**文件不删**）/ `installer_failed` / 3010、1641 重启提示）。任何一步不过：删整个下载目录、回闭集错误码、**绝不启动**（`signature_invalid` / `signer_mismatch` / `signature_check_failed` / `file_changed_after_check` / `file_lock_failed` / `download_*`）。**为什么用 PowerShell 不用 `WinVerifyTrust` ctypes**：要取叶证书主题与链根精确比对，手写 `CryptQueryObject` / `CertGetNameStringW` 的 ABI 在没有 Windows 机器时无法验证，写错就是静默的校验漏洞；PowerShell 5.1 随系统自带、不依赖第三方包，用 `%SystemRoot%` 绝对路径、`-NoProfile -NonInteractive`、文件路径走环境变量。起不来 = 没通过。
- **macOS 流程**：`/usr/bin/xcode-select --install`（系统自己弹窗确认并下载，Tavotto 不提权、不下载）后**有界、可取消的轮询** `xcode-select -p`（`poll_s` / `wait_s`），到点没好回 `install_not_finished`，如实说用户可能还在答弹窗，不假装成功。
- **`ask_user_to_install(id)`**（默认档，同 `ask_user`；`waits_for_user`）：弹「请你来装」卡 `{kind:"approve", tool:"ask_user_to_install", manual:true, component, title, why, link, how}`，答 `yes` = 「装好了」、`no` = 「先不装」（复用 approve 的两个答案，不新增卡类型）。已装好不弹卡；`yes` 后 Tavotto 自己跑 verify：过 → `installed`（`mutated`，作废旧的验证结论）；不过 → `not_verified`（**不采信用户的话**）；`no` → 平静的 `user_declined`（不是错误）。
- **Tavotto 进程本身从不提权**，不接触密码、不存凭据；授权由操作系统弹窗完成。真实 Windows 路径（ctypes / winreg / PowerShell 签名）**本机无法执行，由 Windows Lab 真机验**。
- **工具超时（已知缺口）**：卡片等待最长 600 s + 安装等待最长 300 s，在本基线上超过 `fixmcp.CALL_TIMEOUT`（660 s），CLI 接法下桥可能在安装中途放弃这次调用；第 9 期把 `CALL_TIMEOUT` 抬到 1860 s 之后才装得下，所以本期要排在第 9 期之后合入，或合并时一起检查这两个常量。`install_not_finished` / `install_still_running` 的结果文字要求模型改走 `ask_user_to_install`，不再次弹提权卡。
- **残余风险（如实）**：Windows 的真实路径（`default_lock_file` / `default_check_signature` / `default_launch_elevated` / 注册表 verify）本机一行都没执行过；链根按**名字**比（`root_cn`）不按指纹（`root_sha1` 为空，等 Windows Lab 取到真实指纹再填）；同一用户的别的进程在锁住之前的瞬间不是威胁模型内（目录是本次新建的随机名）。

### `link_data_file`：缺数据时把 AI 找到的文件接上（`fixtools/link.py`，ADR 0106 修订 / ADR 0149 §七修订，2026-10-24）

看护 `tests/test_fixtools_link.py`（含真子进程的整链用例）、`tests/test_missing_input.py::test_the_endpoint_and_ai_repair_share_one_link_function`。

- **一律问**：approve 卡 = 模型给的一句话 `summary` + 折叠 `details`（脚本要的串、完整路径、`evidence`、规则含义）。没有 `ctx.ask` / 非 yes = `needs_approval`，规则与快照都不写。
- **判据都在弹卡之前**：默认 `mode=file` 的 `requested` 必须在 `inputremap.known_requests`（报告 `missing_input` 载荷 ∪ 脚本里以常量出现且此刻找不到的路径 ∪ 已经接上的：靠现有规则才读得到的常量与现有 `file` 规则的 `from`，TVD-6Z9R）里（按 `match_request` 规范化比对），否则 `requested_unknown`；其 `via` 不是 `open`（C++ 读取器：ovito `import_file`、h5py 等）→ `link_unreachable`（要改脚本，AI 不改）。Python 的探路（exists / isfile / isdir / stat / getsize / listdir / glob / os.walk）都查改指表，它们问的路径、「先检查、再自己 raise」认出的路径与 stat / getsize / listdir 落空直接到终局认出的路径都按 `open`，接得上；glob 与文件夹条目推文件夹规则（ADR 0106 修订 2026-11-09 / 2026-11-14）。
  `chosen` 过 `ctx.scope.check`（凭据位置 `denied`、范围外 `outside`）、存在、`inputremap.rule_for_choice` 当场推得出规则，才打扰用户。
- **同一套推导与落盘**：文件模式写入只经 `inputremap.link`（= `rule_for_choice` + `add_rule`；`POST /api/engine/input-remap` 调的也是它）。快照先于写入，`settings_keys()` 含 `input_remap`；
  回滚经 `inputremap.restore_raw`（项目锁 + 换代），**只在改指表真的变了才动**，别的回滚不让它换代。应用侧通知 `FixContext.on_input_remap_changed(state, "added"|"restored")` 由 `app._fix_remap_notifier` 在 `bound_project` 下做收会话 / 取消试运行 / SSE（工作线程没有请求上下文）。
- **`try_run` 带规则**：副本里的守卫进程按文件加载 `figcapture`（`TAVOTTO_TRIAL_ENGINE_DIR`，用完摘掉 `sys.path` 与模块）并 `install_input_remap(rules_for(项目))`；规则里落在被复制脚本目录内的绝对 `from` 另加一条换算到副本路径的（`trial_remap_rules`，脚本用 `__file__` 拼路径时才命中）。
  装不上如实报 `input_remap: …could not load…`，不静默当没有。自定义 runner 仅在有规则时多收一个 `input_remap` 关键字。
- **已知取舍**：同一处的旧 `file` 规则（`remap_target` 里 `file` 优先）会盖住后来的 `prefix` 规则——与弹窗行为一致，没有为此改规则优先级。重新指认已接上的一串时，`inputremap.link` 把会被旧 `file` 规则盖住的新 `prefix` 规则收窄成 `file` 规则（替换旧的），新选择不会白选；`read_run_report` 的 `data_links` 列出生效规则，供 AI 判断「读到的是用户指认的那份」；每条的 `requested` 是 `known_requests` 里经这条规则改道的具体串（`prefix` 规则的 `from` 只放 `applies_to`，拿它当 `requested` 会 `requested_unknown`）。
- **旧前缀没有具体文件名（TVD-DSSV）**：动态拼出来的文件可能没有留在本轮报告或规则里，不从目录前缀臆造文件。`read_run_report` 给现有 `prefix` 规则返回 `prefix_id`；`mode=prefix` 的 `requested` 只接受该标识，`chosen` 是存在且通过读取范围的目录。标识用本进程密钥绑定项目、完整规则与改指代次；重启 / 变代后必须重读报告。变更影响整条前缀，**即使用户刚选过目录也另弹确认卡**，写明所有匹配路径、较具体规则优先及 native 不应用改指；确认后重验目录、在项目锁内核对规则和代次、打快照并替换，竞争时拒绝。目标相同只报无变化。脚本和数据不改；`try_run` 走安全试运行的规则，不能据此声称 native 已修好。

- **诊断三缺口（覆盖率测量补）**：① 项目内同名包遮蔽——`engine/importshadow.py`（纯函数、只读文件系统）对 `No module named 'a.b'` / `cannot import name … (项目内路径)` 判「父包目录在脚本目录 / 项目根下、缺的子模块不在里面」（脚本目录在 `sys.path[0]`、先于已装的包；项目根被 worker 追加在末尾、排在 site-packages 之后，所以项目根里的同名包要 traceback 里有一帧落在它里面才算，`search_order=after_site`，装同名发行包能修）；`read_run_report` 与应用 `try_run` 共用 `runreport.project_run_report`，以当前错误为准、`project_package_shadow` 放最前，历史失败不覆盖当前判断；诊断副本 `try_run` / `try_import` 按自己的导入范围调用 `base.shadow_note`。`regular` 包装同名包不管用；无 `__init__.py` 或扩展包路径的 namespace 可由安装真包修复，提示词 3f 同此。② 安装失败只按安装器输出分类，并带脱敏后的 `ERROR:` 一两行（`detail`），由 `install_packages` 回给模型；不再另起 `pip index` 探测，以免忽略私有源设置并泄露包名。`dependency_not_found` 不断言包不存在，也可能仅没有当前 Python / 平台的可用版本；取消事件贯穿安装。③ `read_logs(worker)` 按 `diagnostics.owned_worker_logs(项目)` 取当前项目最近一份日志。看护 `tests/test_fixdiagnostics.py` / `tests/test_fixdiagnostics_report.py`。
