# ADR 0130：原生救援页——sidecar 起不来时，由壳检查修复版本、重新尝试、发送最小启动诊断

日期：2026-10-15 · 状态：**Proposed**（随 PR E 评审）
相关：[0002 Tauri 桌面壳](0002-tauri-desktop-shell.md)、[0121 更新来源编排](0121-app-update-source-order-and-fallback.md)、
[0118 发送问题反馈](0118-diagnostics-send-report.md)、[0129 异常退出标记](0129-abnormal-exit-marker.md)、[0105 远程实例窗口](0105-desktop-remote-instance-window.md)；
规则见 `src-tauri/AGENTS.md`「原生救援」。

## 问题

Python sidecar 起不来（缺文件、被杀软拦、握手超时、端口 / 权限问题）时，主窗口停在 `shell/error.html`。这时 React 没有挂载、
引擎不在，用户手里只有一句报错原文：既不能检查是不是已有修复版本，也不能把「到底死在哪一步」告诉维护者。
而这恰恰是最需要这两件事的时刻。

## 决策

### 一、范围：只有「从未进入编辑态」的启动失败

救援动作只在 `RescueState.entered == false` 时可用。`boot_engine` 在把主窗口导航到应用页**之前**置位 `entered`，之后**永不复位**。
引擎启动后再失败（例如重启引擎失败）落到同一张 error.html 时，用户可能有未保存的工作、而本 PR 没有保护它的手段
（多窗口 / 远程窗口 / React 失联时的未保存工作保护是后续项，见下），所以此时页面只说明原因、不提供任何会结束进程或装包的动作
（`editing_state_unknown`）。**不靠超时推断「干净」。**

### 二、八条命令，三处同步，Rust 端再查调用方

`rescue_status` / `rescue_retry` / `rescue_update_check` / `rescue_update_install` / `rescue_reinstall`（见下「三之二」）/ `rescue_diag_preview` / `rescue_diag_send` / `rescue_diag_save`，
全在 `src/rescue.rs`；`build.rs`、`generate_handler!`、独立的 `capabilities/rescue-page.json`（`windows:["main"]`、`local:true`、**无 remote**）同步。
`local:true` 且不含任何 remote URL，所以 `127.0.0.1` 上的引擎页（`main.json`）和远程实例窗口（`remote-*.json`）一条都拿不到。
ACL 之外 Rust 端再查一道（`rescue::decide`）：窗口 label 必须是 `main`，**当前 URL** 必须是壳自带的 `error.html`
（`tauri://localhost` 或 `http(s)://tauri.localhost`，主机名整串相等），且没有进过编辑态。capability 将来被配错 / 放宽，命令仍然拒绝。
`desktop_update_check` / `desktop_update_install` 也补了「只许主窗口」的 Rust 端检查。

### 三、更新走同一个协调器

救援页的检查 / 安装与应用内更新共用 `UpdateState`（同一把 `try_lock`、同一个 `Pending` 候选句柄）、同一个 `updater_builder`、同一份公钥与来源编排（ADR 0121）。
实现抽成 `update_check` / `update_install` 两个函数，旧命令与救援命令都调它们。新增 `run_install_expecting(.., expect)`：
页面把用户**看到并确认**的版本号随安装请求带给壳，句柄里的版本对不上就回 `candidate_changed`（不下载、不清句柄、可重新确认）。
网络 / 清单失败是 `Err`，页面显示「检查失败，可重试」，只有 `Ok(None)` 才说已是最新；验签失败由插件拒绝（`apply` 之前不落盘）。

### 三之二、文件丢失时的「重新安装」（TVD-QMDV 增补）

失败码是 `sidecar_not_found`，或 `sidecar_spawn_failed` 且文件缺失、格式不对、签名无法验证或错误暂时无法归因时，页面主按钮换成
「重新安装 Tavotto」（`rescue_status.reinstall`，判据只有 `rescue::reinstall_reason`），「重新启动」退到「其他选项」。
`rescue_reinstall` 走同一个协调器（同一把锁、内置公钥、`run_install_expecting`），区别只有一处：**允许同版本**——`app_update::reinstall_builder`
在 `UpdaterBuilder` 上设 `version_comparator(remote >= current)`，仅 `run_reinstall` 使用（回退来源重新 check 用的也是这个放宽过的工厂，仍须报同一版本）；
普通更新路径传进去的 `make` 没有这个判据，「只装更新版本」不变，`reinstall_guard_tests.rs` 用 `syn` AST 钉死：`.version_comparator(..)` 在全部生产源码里只有一处，`run_reinstall` / `update_reinstall` / `reinstall_builder` 的任何引用（含 `use … as` 改名）只许出现在规定的外层 fn。
放行门禁 `rescue::decide_reinstall` = `decide`（可信页面 + 从未进入编辑态）+ 当前失败满足 `reinstall_reason`（否则 `reinstall_not_applicable`）。

**引擎没握手且安装文件缺 / 读不了时也重装（TVD-MHQJ 增补，2026-11-18）**：Windows Lab 实测（0.21.2）杀软隔离或锁住 `_internal` 里一个 `.pyd`，
PyInstaller 在入口之前就导入失败，日志没有任何启动阶段标记，三个布尔值的 `install_files` 照样全真；窗口化 bootloader 再弹英文
「Unhandled exception in script」，不关就是握手超时，关掉是退出码 1 的 `sidecar_exited`。所以：① 构建时在 sidecar 目录写安装文件清单
`install-files.txt`（`scripts/build_desktop.py::write_install_manifest`，每个文件一行相对路径；签名会改字节的 exe / dll 不记大小，数据文件另带摘要见下「内容核对」；格式两侧读
`tests/golden/desktop_install_manifest.json`）；② `sidecar_exited` / `sidecar_timeout`（`rescue::install_check_applies`）后壳逐项核对
（`sidecar/install_check.rs`，有缺 = `missing` 优先于打不开 = `unreadable`，清单不在 / 写坏 / 超过 10 秒 = `unknown`），结论进 `FailureInfo.install_check`
与 shell 报告 `failure.install_check`；③ `reinstall_reason`：`missing` 同 `sidecar_not_found`（正文「文件丢失」），`unreadable` 仅在核对未报告共享冲突时同 `sidecar_spawn_failed`
（正文只说无法启动或读取文件），`intact` / `unknown` 不放行；`rescue_status.reinstall_reason` 告诉页面挑哪一句，页面不按码自己猜；④ `packaging/rthooks/pyi_rth_tavotto_no_crash_dialog.py`
排在 `runtime_hooks` 第一个，Windows 冻结产物里未处理的异常写日志后 `os._exit(1)`，不再弹框白等 60 秒。
清单比当前旧或拿不到：`reinstall_unavailable` / `all_sources_failed`，不降级；清单比当前新则装新版（同样修好）。无论成败，结束时清掉候选句柄，
同版本候选不会留给 `rescue_update_install`。

**按出错类别给出路（TVD-3HE6 增补，2026-12-14）**：握手前提前退出时壳在 Windows 上收集未处理异常的类别（`failure.startup_error`，见下「报告」）。
① 文件完好（`intact`）却以 `module_missing` / `dll_load` 退出 → `reinstall_reason` 为 `damaged`（内容坏了：核对只看在不在、读不读得了），主按钮「重新安装」，
正文提示检查系统兼容性。② 不重装时 `rescue::startup_hint` 给 `rescue_status.hint`，页面只按它挑正文。
`os_policy` → `policy`（请管理员核查策略），`none` + 退出码 1 + `intact` → `killed`（只能确认提前退出，不能归因于杀毒软件）。
其他类别（`permission` / `other`）与不收集的平台用默认正文。

**服务已监听但就绪通知未写入（2026-12-20）**。只有本次日志中最后一个阶段是 `serving`，进程在握手前
以 `desktop_startup_phase.json` 约定的 73 退出，且没有未处理异常的证据时，才提示检查剩余空间与日志目录写权限
（`handshake_file`）。已有安装核对、系统策略或文件占用的证据仍然优先。这个本机提示不增加诊断字段，
不自动重启或重装。即使启动标记写入失败，也不能只凭退出码推断文件权限。

**创建进程时的文件占用（2026-12-16）**：安装版关窗重开实测 `os error 32`。仅当操作系统明确拒绝创建进程并报告
`file_in_use`，在同一条命令上等待 50、150、300、500、1000 ms 后重试，一旦创建成功就不再尝试。
不重复握手、写入凭据、打开项目或运行脚本。其他错误立即停止，保留最后一次失败的分类。
`spawn_hint` 对占用、访问拒绝、安全软件标记和策略限制分别给出 `busy`、`denied`、`flagged`、`policy`，
这四类不再允许同版本重装。文件缺失、损坏、签名无法验证及未能归因的失败保留原有重装入口。更新通道不可用也显示对应原因。

Windows 创建进程时按 [SDK 的错误定义](https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/shared/winerror.h#L13803-L14044)
识别明确阻止文件的应用控制错误，与组策略错误一起给出核查安全策略的提示。与启动期及 worker 加载扩展使用相同的错误号集合，
由 `tests/golden/windows_policy_blocks.json` 校验。无效策略、保留号或一般访问拒绝均不能据此归为策略阻止。
[错误 577](https://learn.microsoft.com/en-us/windows/win32/debug/system-error-codes--500-999-) 单独给出 `signature`，
先提醒核对安装来源。只有用户选择重新安装才走原有验签通道，不改系统策略，不自动重装。
未经用户操作不下载、不发送诊断，不建议用户关闭安全软件或添加信任例外。

**Windows 启动组件的短暂占用（2026-12-20）**

用户只打开一次项目，壳最多创建一个服务进程。Windows 下用 1.0.1 和 1.0.3 的独立副本逐个独占
`_internal` 顶层 19 个 Python 扩展、9 个非 API 集 DLL 和基础库压缩包，另测无锁对照。

- 7 个扩展和 4 个 DLL 会让已创建的进程以 `dll_load` 退出。
- 占用 `base_library.zip`、带版本号的 Python DLL 或 `VCRUNTIME140.dll`，窗口化加载器
  在 Python 入口前就卡住，23 秒内没有握手。1.0.3 上三次都观察到该进程自己的对话框。
- 另 15 个即使被占用也能握手。不能对整个安装目录作一刀切的判断。

等到握手失败才看占用，已过了安全重试的边界。壳只对 Windows 内置服务在创建前
只读打开上述 14 个文件并立即释放。版本化 DLL 由 `build.rs` 在打包时从服务本身的
`_internal` 顶层确定，缺失或有歧义就不猜。启动时不枚举安装目录，不碰独立的 worker runtime、
外部指定的服务或用户脚本。缺失、权限与策略错误仍交给正常启动链路。

只有明确的 32 或 33 才暂缓创建。所有组件和主程序共用五次等待，合计最多 2 秒的计划等待时间。
最后一次不因 Python 扩展或其依赖推迟，避免某个导入以后变成可选却挡住启动。
加载器本身的三个输入还会再查一次，已经释放就立刻创建，仍报占用则以这次读文件的系统错误进入
`launch` 阶段的 `file_in_use` 救援，避免创建一个卡在对话框上的进程。正常的 60 秒握手预算不变。
检查与加载之间若又发生争用，已有进程不重跑。
未握手的服务在安装核对阶段读到共享冲突时，报告仍记 `unreadable`，本机提示等待并重新启动，不提供同版本重装。
缺文件仍优先，明确的系统策略提示优先于占用提示。核对不把路径、错误原文或新增字段发给诊断服务。
更换内置 Python、打包器或启动导入时，用隔离副本逐个锁住和释放顶层组件，复核阻断握手的集合与正常启动开销。

**内容核对（TVD-T56B 增补，2026-12-19，维护者裁决）**：1.0.2 上有一份包是 `intact` + `other`：引擎在导入期以未处理异常退出，救援页只有「重新启动」。
实测把导入期要读的包内 JSON 清零或截断，得到的正是这组事实（文件在、也读得了，只是内容坏了）；那位用户是不是这个原因没有证据。
清单升到 v2：启动期引擎要读、且发行链签名不改字节的文件（`_internal/base_library.zip` 与 `_internal/tavotto/` 下的 `.json`，判据 `build_desktop.manifest_hashes_content`）
在路径后带 TAB + sha256，`install_check` 在「缺」「读不了」都排除之后比内容，对不上 = `corrupted` → `reinstall_reason` 为 `damaged`（复用已有正文与按钮，不看出错类别）。
不给全部文件记摘要：签名会改 exe / dll，而核对在启动失败后当场跑、有 10 秒上限。exe 里的字节码归档与原生库内容坏了仍核不出来。
「导入期读了哪些数据文件」由 `tests/test_install_manifest.py` 用审计钩子实量，漏一个就红。

**安装不完整时核对不出（TVD-EDXB 增补，2026-12-21，维护者裁决甲）**：1.0.3 上有一份包是 `unknown` + `other`，细节为导入期 `tavotto.engine.styletokens`
抛 `FileNotFoundError`：用户机器上缺了 `profiles/style_tokens.json`（正式安装包里有）。清单格式合法，清单还在的话这会是 `missing`，所以清单大概率一起丢了
（升级先卸旧版再展开新文件，展开没完成）。`unknown` 不放行，用户只有「重新启动」。两条都归「文件丢失」（`REASON_MISSING`，复用已有正文与按钮）：
① 清单本身不在、但同目录可执行文件与 `_internal` 都在 → `install_check` 判 `missing`（正式安装包都带清单；没有引擎的目录如开发构建仍是 `unknown`；清单在却读不了仍是 `unknown`）；
② 核对为 `unknown`、握手前退出、阶段仍是 `interpreter`（入口刚开始，只读包内文件）、细节是 Tavotto 自家模块抛的 `FileNotFoundError` → `reinstall_reason` 为 `missing`
（`rescue::own_file_lost`）。阶段过了导入期、模块不是 Tavotto 的、或核对为 `intact` 时都不放行：读的可能是用户文件，或重装修不好。
系统策略拦截（`startup_error = os_policy`）先于安装核对：无论核对结论是什么都不放行重装、仍给 `policy` 正文（#3163 评审：清单丢失不能把「联系管理员」换成「重新安装」）。

### 四、重新尝试 = 重启整个应用

不做同进程重试：收 sidecar（`shutdown_sidecar`，幂等）→ 写 `clean`（`restart()` 不走 `RunEvent::Exit`）→ `restart()`。
新进程从零开始，不可能有双 sidecar、孤儿 worker、旧 nonce、旧端口页面；重复点击由 `retrying` 旗标幂等。
`Sidecar::start` 顺带修了一处泄漏：stdin 句柄拿不到时没有 kill 已 spawn 的子进程。

**握手超时后的「重新启动」走安全启动（TVD-DT76 增补）**：sidecar 在写 ready 之前要同步恢复上次项目（`open_registry` / 静态扫描 / 素材扫描 / 起 watcher），
挂住的系统调用（离线网络盘、OneDrive 按需下载、超大目录）不受扫描预算限制；恢复同一个项目的重启永远同一个结果。失败码满足 `rescue::safe_start_applies`
（判据只有这一个出处，目前只有 `sidecar_timeout`）时，`rescue_retry` 在收 sidecar 之前（幂等闸之后，只第一次点击）往 `app_config_dir()` 写一个**一次性标记文件**
`safe-start-once`（内容 = 写入的 Unix 秒）；下一次启动 `boot_engine` 的首次启动路径 `safe_start::take` 读到即删，过期（>10 分钟）或损坏的也删但不生效，
并在 stdin 首行 hello 里加 `"safe_start": true`。Python 侧 `app.main` 在恢复项目**之前**经 `desktop.read_hello` 读掉首行（再原样交给 `desktop.run`，首行只读一次），
`safe_start` 时跳过 `engine_config.last_project()`——`--figures` 显式参数不受影响，直接进项目选择页。
选一次性文件而不是内存标志，是因为重新尝试是整个应用重启，内存带不过去；标记不改「最近项目」、不写 `last_project`、读到即删，不会误留状态。页面文案与按钮不变，只有按钮行为变。

### 五、shell 最小报告（`src/shell_report.rs`）

* **内容**：`manifest.json`（`source=shell`、`partial=true`、`schema_version` 与引擎 `BUNDLE_SCHEMA_VERSION` 同值）+ `report.json`
  （版本 / build 档、平台 / 架构 / `distribution=desktop`、失败阶段、稳定错误码、退出码）。阶段与错误码是闭集（`rescue::STAGES` / `CODES`），
  不在闭集里的值写 `unknown`——**自由文本没有任何路径进包**。locate 阶段失败时 `failure.install_files` 记 `sidecar_dir` / `internal_dir` / `exe` 三个布尔值
  （资源目录拿不到整体为 `null`），区分「exe 被隔离」与「安装不完整」；非 locate 失败为 `null`。launch 阶段 spawn 失败时 `failure.spawn_error`
  记系统错误的类别（闭集 `rescue::SPAWN_ERRORS`：`access_denied` / `virus_detected` / `blocked_by_policy` / `signature_unverified` / `bad_executable` / `file_in_use` / `not_found` / `other`，
  由 `rescue::spawn_error_kind` 按平台错误号归类；不记错误号以外的任何原文），其余为 `null`。同样两种失败（`rescue::install_check_applies`）另有 `failure.install_check`（见「三之二」增补）。握手超时与握手前提前退出（`sidecar_exited`，TVD-MHQJ 2026-11-18；判据 `rescue::startup_phase_applies`）时 `failure.startup_phase` 记 sidecar 卡在 / 崩在启动的哪一步（闭集 `sidecar::startup_phase::PHASES`：
  `interpreter` / `imports_done` / `housekeeping` / `pdf_backend` / `project_open` / `serving`，加 `none` = 本次启动没留下任何标记，多半是解释器根本没跑起来、杀软在扫 / 拦）：
  sidecar 往 fd 2（= `sidecar.log`）写独占一行的 `TAVOTTO_STARTUP_PHASE=<阶段>`，壳 spawn 前记下日志长度，超时或发现退出后只读**本次新增**的末尾至多 64 KiB、取最后一个合法标记；
  其余失败码为 `null`，闭集外的值归 `none`。握手前提前退出（判据 `rescue::startup_error_applies`，只有 `sidecar_exited`；TVD-3HE6 增补，2026-12-14）时
  `failure.startup_error` 另记退出前那个未处理异常的类别（闭集 `sidecar::startup_error::KINDS`：`os_policy`（应用程序控制策略 / 组策略拒绝装载，与 TVD-4H2M 同一判据
  `bridgeboot.os_policy_block_facts`）/ `module_missing` / `dll_load` / `permission` / `other`，加 `none` = 没有 Python 层面的未处理异常，多半是被外部结束）：
  Windows 冻结产物的运行时钩子在写堆栈之前往 fd 2 写独占一行的 `TAVOTTO_STARTUP_ERROR=<类别>`（`startupphase.mark_error`，只在 `--desktop-sidecar` 下；分类模块装载不了时写 `other`），
  壳与启动阶段同一读法取本次新增部分里最后一个合法标记。堆栈本身在入口改道之后进 app.log，不进包。钩子只装在 Windows，所以壳只在 Windows 上收集
  （`sidecar::startup_error::collected_here`），别的平台为 `null`——那里「没有标记」说明不了任何事。闭集两侧读 `tests/golden/desktop_startup_error.json`。
  `failure.startup_error_detail`（TVD-T56B 增补，2026-12-19，维护者裁决）是同一次异常的细节，`null` 或四项：`exception`（内置异常类名，闭集；自定义类取最近的内置基类，
  沿显式 cause 走到底）、`winerror`、`errno`（0–99999，别的为 `null`）、`module`（回溯里离出错点最近的 Tavotto 自家模块名，形状固定）。钩子在类别行之后另写一行
  `TAVOTTO_STARTUP_ERROR_DETAIL=…`，壳逐项核形状，一项不合就整行不要；新的类别行使旧细节作废；类别为 `none` / `null` 时没有细节。异常原文、路径、别家模块名都不在。
  error.html 的 `msg` / `log` 只显示、不进任何 invoke 参数；
  不读项目目录、不依赖 Python；stderr、日志路径、nonce、token、环境变量、堆栈都不在。
* **协议**：与引擎 `diagsend.py` 同一套外层协议——`init`（`client_request_id` = 每次新生成的 UUIDv4）→ multipart 上传（字段按服务端顺序、文件字段最后）→ `complete`
  （丢响应 / `in_progress` / `upload_missing` 有界重试）→ 回执 `TVD-…`；失败码归并同一张表；上传地址只认 `https://<桶>-<appid>.cos.<区域>.myqcloud.com/`；
  不跟随任何重定向；响应里的 sha256 / size 与本机不一致是失败不是回执。
* **跨语言契约样例**：`tests/golden/diag_shell_report.json` 一份，Rust 测试与 `tests/test_diag_shell_contract.py` 各读一遍：端点、schema 版本、类别、开关环境变量名、
  失败码词汇与可重试性、`classify` 向量、上传地址向量、两份文档的内容、init 请求体的键集合，以及 **Rust 写出的整包字节**
  （Python 用标准库 `zipfile` 与 `diagsend.zip_problem` 读它）。两侧不各抄一份 schema。
* **目的地不可改写**：端点是编译期常量 `PRODUCTION_ENDPOINT`；环境变量只有 `TAVOTTO_NO_DIAG_UPLOAD=1` / `TAVOTTO_DIAG_UPLOAD=0` 两个，**只能关**，没有任何一个能改地址。
  回环形态 `Endpoint::loopback` 只在 `#[cfg(test)]` 里存在。
* **授权**：预览（`rescue_diag_preview`）与保存（`rescue_diag_save`）只在本机备包、不联网，且用的是**同一份字节**与同一个幂等键；
  只有 `rescue_diag_send` 联网，而它只由用户在页面上单独点「发送」触发（结构测试：`shell_report::send` 在 `rescue.rs` 里只有一个调用点）。
  这里没有统计开关可读，统计关闭不影响发送。同一时刻只有一次发送（双击不发两份）；失败保留同一份包与同一个幂等键，
  服务端会话已关 / 过期（`expired` / `session_closed` / `not_found`）才丢弃换新键。
* **依赖**：只用已在依赖树里的 `reqwest`（updater 插件带的 rustls）、`sha2`（Cargo.toml 显式声明，树内已有）；ZIP 用「只存不压」的手写写手（几百字节，不引入 zip crate）。

### 六、页面（`shell/error.html`）

默认一句话 + 一个主按钮「重新启动」；检查修复版本、发送启动诊断、保存、技术详情（报错原文与日志路径）全部折叠。没配置的能力如实说明
（无更新通道不放检查按钮；发送被关闭时发送键不可用、保存仍可用）。中英文文案内联，沿用 `?lang=`；行为由 `web/src/lib/rescuePage.test.ts` 在 jsdom 里对假 `invoke` 跑页面脚本验证。

## 边界（发行说明必须写明）

这只能救援**已经包含此能力、且原生壳还能运行**的客户端：

* 已发布的旧客户端没有这张页面，仍需外部安装器（官网下载新安装包）；
* 壳自身无法运行（缺运行库、被系统阻止启动、签名 / 公证失败）时，这里的一切都不会出现；
* 更新通道不可达（国内镜像与 GitHub 同时不通）时，救援页只能如实显示「检查失败」并提供保存诊断。

## 本 PR 不做（后续项）

* **原生菜单走原生对话框**（菜单「检查更新」在主 WebView 失联时直接用原生对话框展示候选 / 错误 / 确认）；本 PR 的菜单行为不变。
* **安装前保护未保存工作**：多窗口 / 远程窗口 / React 失联时的全应用未保存工作协调、「放弃本次未保存修改并安装」的原生确认。正常入口的直接安装路径也尚未迁入统一的安装前守卫
  （本 PR 只统一了协调器与候选身份）。
* 取消进行中的发送（`/v1/reports/cancel`）：页面没有「取消」按钮，失败后服务端会话 15 分钟自然过期。
* 真窗口验证：Windows 半边只在 CI 编译；macOS / Windows 真窗口的重启、保存对话框、真实接收服务联调均未验。

## 接收服务

契约不变（`v1.0.0`，`InitBody` 拒绝未知字段，所以壳**不新增**任何 init 字段）。来源标记 `source=shell` / `partial=true` 写在包内的 `manifest.json`，
服务端从 `manifest.json` 只读 `schema_version` / `tavotto_version`，多出的键被忽略（已用 infra 检出的 `zipcheck.inspect_bundle` 实测接受）。
若希望管理端列表里把 shell 报告单独分诊，需要 infra 另行读取 `manifest.partial`；这不是接收的前置条件。
