# AI 修复开放给宿主（`tavotto_fix`，Agent 工具对齐 ADR 第 2 期上半（该 ADR 合入后补编号））

> 2026-12-17 新增。速查行在 `codex-plugin/AGENTS.md` 的「按改动路径找细则」表里；这里是这一主题的**唯一全文**，改规则改这里，并同步那一行。
> 看护用例：`tests/test_mcp_fix_host.py`（真 MCP 入口）、`tests/test_fixhost.py`（引擎侧）、`tests/test_mcp_error_next.py`（`next` 指向）、`tests/test_mcp_compat.py` / `tests/test_desktop_mcp_serve.py`（可选引擎模块登记）、`tests/test_fixmcp.py` / `tests/test_ai_fix_endpoint.py`（桌面 / CLI 路径不变）。

<!-- agents-route
sheet: codex-plugin/AGENTS.md
order: 56
改到: `tavotto_(fix|convert|palette)`
主题: 修复、转换、配色 → fix-for-hosts.md convert-for-hosts.md palette.md
必守要点: 两步确认
-->

- **形状**：一个合并工具 `tavotto_fix`，`mode = start | tool | status | finish`（修复箱 44 个工具不平铺成 MCP 工具）。`start` 要
  `project_path`（过 `check_scope`）+ 项目内相对 `script`；`tool` 要 `fix_id` + `tool` + `arguments`；`status` 可带 `describe=[工具名]`
  取完整参数结构；`finish` 取消 / 取回已收尾的结果。引擎没有 `fixhost` 时工具不出现、调用回 `fix_unavailable`（`fixhost` 是**可选引擎模块**，
  只经 `_optional_engine`，登记在 `OPTIONAL_ENGINE_MODULES`）。工具名**不进** `usage.TOOLS`（走 `other` 桶，不升 `CONSENT_VERSION`）；
  降级 server 的 `NORMAL_TOOLS` 要有它。
- **会话放在 MCP 进程里**（维护者同卡 `where=plugin`：保持在插件进程，不做委托给桌面；不是运行中的桌面 Tavotto）：桌面 sidecar 只发布 scoped 只读 token（ADR 0008 修订），插件进程拿不到能 POST 的凭据；
  所以用同一个 `fixsession.FixSessions` 类与 `fixtools.run_tool` 在进程内起会话（`host=True`：无工作线程，宿主就是驱动者），桌面关着也能用；
  代价：桌面界面看不到这个会话，`SESSIONS.active()` 的单槽只在本进程内有效；新 `start` 会先结束这个进程里没收尾的旧宿主会话。
  空闲期限 `HOST_IDLE`（30 分钟，宿主在等用户回话），不是 CLI 的 `STALL_IDLE`。
- **宿主不给**：`pick_file`（文件选择框）、`prepare_diagnostics`（它的 `send` 卡会谎称已上传）、`convert_script`（交接单没有消费者；出路是第 3 期的 `tavotto_convert`，见 `convert-for-hosts.md`）——
  `base.HOST_WITHHELD`，`offered()` 返回 False，调用回 `tool_unavailable`。
- **两步确认**（Agent 工具对齐 ADR §五）：档位为 `user_env` / `listed` 的工具，与会弹批准卡的工具（含 `propose_fix`），宿主里**第一次调用只回预览**
  （`status: needs_confirmation`、`executed: false`、`next: {action: ask_user, question}`、`confirm_with`），工具函数一次都不进；用户同意后用
  **完全相同的 `tool` 与 `arguments`** 带 `explicit_confirm=true` 再调才执行。预览按 `sha256(工具 + 规范化参数)` 对号，一次性、30 分钟有效、至多 16 份；
  没有预览就带 `explicit_confirm` 也只回预览。执行中弹出的 `approve` 卡仅在已确认的调用里答是（`ctx.host_confirmed`，调用结束即清）。
  **`outward` 联网只读工具**（`check_package_availability` / `search_fix_references` / `read_reference`）不在宿主里多加预审，照桌面同一套分级（`outward=same`）：工具自己的批准卡把关，同一会话同意过一次就不再问，卡落成预览。`ask_user` 的 `choice` 卡不自动答：回 `needs_user_answer` + `next: ask_user`，把问题原样交给用户。
- **读取范围：宿主会话 Tavotto 不限**（维护者 Desk 卡 c-72ead3ca20 `scope=none`，覆盖此前 c-9a8370a467 的「同桌面」；2026-12-21 起桌面修复会话也不限，Desk 卡 c-f13704c3c3）：
  `FixContext.read_unrestricted=True` -> `ReadScope(unrestricted=True)` 不再拦「在不在可读根里」（不限主目录、项目、解释器前缀），能读哪些由宿主自己的权限决定。
  **只保留凭据硬拦**（`DENY_*` 名单与 Tavotto 自己的密钥位置）。CLI 会话不传该参数，范围不变。动手类工具（`user_env` / `listed`）仍两步确认；
  项目路径本身仍要过 `check_scope`（那是打开哪张图的授权，不是读取范围）。
- **隐私一句**（维护者定稿原文，逐字）：「修复时读到的日志和文件内容，会交给你在编辑器里使用的 AI。」——工具说明与 `first-run-and-recovery.md` 都有，开始前由模型转告用户。
- **不给的三个工具各有出路**（`fixhost.WITHHELD_ROUTES`，回 `tool_unavailable` + `next: ask_user`）：`convert_script` → 改用 `tavotto_convert`；`prepare_diagnostics` →「在 Tavotto 里点『联系作者』并附诊断」（第 11 期补齐）；`pick_file` → 请用户直接说出路径。
- **跨进程环境锁**：`envlease` 只在进程内有效，桌面修复与宿主修复互相看不见；`pool.mutating_environment` 现在同时取 `envfilelock.hold`
  （数据目录 `env-locks/` 下按环境路径的 flock / msvcrt 非阻塞文件锁，进程退出由系统释放；锁文件建不出来时放行）。所有往环境写包的路径
  （修复工具装 / 卸包、依赖准备）共用它。拿不到锁时（`lock=wait`，同卡）：**桌面排队等**——每 2 s 重试、界面显示「正在等另一处装完」
  （经 `ctx.on_wait` 记成会话活动，轮询算进展、不被看门狗当卡住），等满 10 分钟给一句话 + 下一步（重试 / 取消），取消事件置位即停（`cancelled`）；
  **宿主不等**（MCP 进程里 `DEFAULT_WAIT=False`，`fixhost.call` 显式 `wait=False`），回 `executed:false` + `next: ask_user`「Tavotto 里正在修这个环境，等它完成后再试？」。
  界面文案走 i18n（`workspace.json` 的 `prep.aiFix.activity.waiting` / `waitTimeout`，中英两份；引擎只发状态码 `waiting` / `timeout`，会话活动 phase 为 `waiting` / `wait_timeout`）。未覆盖：`run_command`（任意命令）、`install_system_component`、`change_python`（只另建一代受管环境）。
- **没有验证运行**：宿主会话没有 `application_runner`，`finish(fixed)` 回 `verified: false` 并指向重新 `tavotto_open_figure`。
- **失败里的 `next`**：`missing_dependency` 与带 `missing_input` 的打开失败，桥在引擎带 `fixhost` 时附 `fix_target`（项目 + 项目相对脚本）、
  记下脱敏摘要（`note_fix_failure`，起会话后并进 `read_run_report`），`nextstep` 据此指向 `tavotto_fix(mode=start)`；缺 `fix_target` 时保持原来的
  `ask_user`。只改指向，判据（码）不动。
- **遥测**：宿主会话收尾沿用 `ai_fix_session`（provider 取已有闭集值 `other`），不新增枚举；是否要把宿主会话计入该事件由维护者定。
- **R 源不开 Python 修复会话**（ADR 0248 第 8 期）：`.R` 起 **R 修复会话**（`ctx.r_runtime`，与桌面 `POST /api/ai/fix/r` 同一份
  `fixhost.r_session_inputs`）；`.Rmd` / `.Rnw` 回 `fix_r_unsupported`。引擎没有 `fixhost.R_REPAIR_SUFFIX` 时桥自己拒（更旧的引擎会把 `.R`
  当 Python 开）。工具只给 `base.R_HOST_SESSION_TOOLS`：不装包、不清锁、不请用户安装、没有 `propose_fix`。插件不运行脚本，手里没有那次失败的记录，
  报告写 `no_failure_report`。`run_r_selftest` 起一个 `--vanilla` 探针进程（不跑用户脚本；超时只结束它自己那一组进程），不用确认；
  `set_r_runtime` 两步确认，只改 Tavotto 设置，回话写明要在桌面重新「用 R 运行」才生效。
  给用户的四段话是维护者批准的原文（Desk 卡 c-9610aa48cb），改字要重批：更换 R 的确认、自检通过后的收尾（`fixhost`）、
  `.Rmd` / `.Rnw` 与旧版 Tavotto 各一句（`bridge`，同码 `fix_r_unsupported`，`next` 原样用报错文字）。R 收尾的回包正文只放给用户的话，
  给 AI 的下一步在 `after_user`。
- **`config.json` 跨进程写**：桌面与 MCP 进程共用一份。`config._LOCK` = 线程锁 + `config.lock` 文件锁，所有写路径都经它；
  读不拿文件锁（原子替换）。插件记 R（`rruntime.remember(expected=…)`）是严格写：真拿到文件锁、锁里核对旧值、落盘前
  文件字节没变，否则一个字节不写；桌面不给 `expected`，不支持文件锁的磁盘上照旧记得住。看护 `tests/test_rruntime_concurrency.py`。
