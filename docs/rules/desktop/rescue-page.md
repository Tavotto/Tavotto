# 原生救援页（ADR 0130）

> 原文出自 `src-tauri/AGENTS.md`「进程关系与安全边界（2026-08-17，与浏览器模式并行）」（2026-10-24 迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src-tauri/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> `src-tauri/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：只在「从未进入编辑态」时可用；只许主窗口壳自带 `error.html` 调用，`main.json` / `remote-*.json` 不得出现 `allow-rescue-*`；重新尝试 = 重启整个应用；只有 `rescue_diag_send` 联网

<!-- agents-route
sheet: src-tauri/AGENTS.md
order: 30
改到: `src-tauri/src/rescue.rs`、`src-tauri/src/shell_report.rs`、`shell/error.html`、`capabilities/rescue-page.json`、`tests/golden/diag_shell_report.json`、`sidecar/safe_start.rs`、`sidecar/startup_phase.rs`、`sidecar/startup_error.rs`、`sidecar/install_check.rs`
主题: sidecar 启动救援页 → `rescue-page.md`（策略看护 `test_os_policy_block.py`）
必守要点: 只在「从未进入编辑态」时可用；只许主窗口壳自带 `error.html` 调用，`remote-*.json` 不得出现 `allow-rescue-*`
-->

- **原生救援页**（ADR 0130，`src-tauri/src/rescue.rs` + `src-tauri/src/shell_report.rs` + `shell/error.html`）：sidecar 起不来时由壳自己检查修复版本、重新尝试、发送最小启动诊断。
  四条别改坏：① **只在「从未进入编辑态」时可用**——`RescueState.entered` 在 `boot_engine` 导航到应用页**之前**置位、永不复位，置位后七条 `rescue_*` 命令一律拒绝
  （`editing_state_unknown`），不靠超时推断干净；② **只许主窗口的壳自带 `error.html` 调用**（`rescue::decide` 查 label + 当前 URL，ACL 之外再查一道）；
  capability 是独立的 `rescue-page.json`（`local:true`、无 remote、`windows:["main"]`），`main.json` 与 `remote-*.json` 不得出现 `allow-rescue-*`；
  ③ **更新走同一个协调器**（同一个 `UpdateState`，安装带 `expected_version`，对不上 `candidate_changed`）；
  ③之二 **失败码是 `sidecar_not_found` 或 `sidecar_spawn_failed`（排除 `spawn_hint` 明确的占用、权限、威胁和策略限制，Windows 签名无法验证先提示核对来源），或引擎没握手（`sidecar_exited` / `sidecar_timeout`）且安装文件核对为 `missing` / `unreadable`（Windows 明确报告文件占用时提示等待后重启）/ `corrupted` 时主按钮是「重新安装」**（`rescue_reinstall`，判据只有 `rescue::reinstall_reason`，页面正文按 `rescue_status.reinstall_reason` 挑；握手前退出、文件完好却 `module_missing` / `dll_load` 时理由为 `damaged`（TVD-3HE6），核对为 `corrupted`（启动期要读的 JSON / `base_library.zip` 内容与清单摘要不符，TVD-T56B）时同样是 `damaged`；清单本身不在而引擎（exe + `_internal`）在时核对判 `missing`，核对为 `unknown` 但在 `interpreter` 阶段因 Tavotto 自家模块 `FileNotFoundError` 退出时理由也是 `missing`（`rescue::own_file_lost`，TVD-EDXB）；不重装时正文另按 `rescue_status.hint`（`rescue::startup_hint`：`policy` / `killed` / `busy` / `denied` / `flagged` / `handshake_file`（本次 `serving` 阶段通知写入失败））挑，页面不按码自己猜；ADR 0130「三之二」TVD-MHQJ 增补：清单 `install-files.txt` 由 `scripts/build_desktop.py` 写、`sidecar/install_check.rs` 核，两侧读 `tests/golden/desktop_install_manifest.json`）：唯一允许同版本安装的路径，
  放宽版本判据只在 `app_update::reinstall_builder`，门禁 `rescue::decide_reinstall`（可信页面 + 未进编辑态 + 失败码）；普通更新路径仍只装更新版本；
  ④ **重新尝试 = 重启整个应用**（收 sidecar → 写 clean → `restart()`），不重试已经创建的进程。只有创建进程前的 `file_in_use` 允许有限退避，Windows 内置服务的启动组件与主程序共用 2 秒等待预算，组件占用不阻断最后一次创建尝试（ADR 0130 三之二）。失败码满足 `rescue::safe_start_applies`（目前只有 `sidecar_timeout`）时重启前留一次性标记 `safe-start-once`，下一次启动读到即删并经 stdin hello 的 `safe_start` 让 sidecar 不恢复上次项目（`sidecar/safe_start.rs`，字段两侧读 `tests/golden/desktop_safe_start.json`；ADR 0130「四」TVD-DT76）。shell 报告只含闭集字段（`STAGES` / `CODES`，locate 失败时另有 `install_files` 三个布尔值，spawn 失败时另有闭集 `spawn_error`，握手超时与握手前提前退出（`rescue::startup_phase_applies`）另有闭集 `startup_phase` 与安装文件核对 `install_check`（intact / missing / unreadable / corrupted / unknown）——sidecar 往日志写 `TAVOTTO_STARTUP_PHASE=<阶段>`，闭集两侧读 `tests/golden/desktop_startup_phase.json`；握手前提前退出（`rescue::startup_error_applies`）在 Windows 上另有闭集 `startup_error`——钩子写 `TAVOTTO_STARTUP_ERROR=<类别>`，`none` = 没有未处理异常，闭集两侧读 `tests/golden/desktop_startup_error.json`，TVD-3HE6）与 `startup_error_detail`（内置异常类名 / winerror / errno / Tavotto 模块名，一项不合形状整行不要，TVD-T56B），不收 `msg` / 日志路径 / 环境变量；
  **只有 `rescue_diag_send` 联网**，由用户单独点击触发；端点是编译期常量，环境变量只能关。协议常量、失败码、上传地址向量、包内容以
  `tests/golden/diag_shell_report.json` 为唯一出处（Rust 与 `tests/test_diag_shell_contract.py` 各读）。发行边界：只能救援已带此功能且壳能运行的客户端。
