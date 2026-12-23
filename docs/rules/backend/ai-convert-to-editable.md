# 生成可编辑版本（convert_to_editable）与转换任务

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_ai_convert.py`、`tests/test_convert_write_tool.py`、`tests/test_convert_fidelity.py`、`tests/test_convert_unsandboxed.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 241
改到: `ai_convert.py`、`convertwrite.py`
主题: 生成可编辑版本 convert_to_editable → `ai-convert-to-editable.md`
必守要点: 改 convert_to_editable 与转换任务前先读本细则；全文在细则里
-->

## 生成可编辑版本（`convert_to_editable`，ADR 0143，1.0 登记例外，默认开）

位图库（Pillow / OpenCV / plotly / ROOT）画的图，改图助手在候选工作区 `cache/ai_convert/<sid>/` 里**新建**一份 Matplotlib 版脚本
`<原名>_matplotlib.py`；入口仍是 `ai_bridge.run(..., convert={library, original_rel})`（同一张会话表、同一份历史、同一套取消 / 幂等），
适配器 `ai_convert.ADAPTER` 注册在 `ai_tasks.ADAPTERS`，不看 TAF 实验开关（逃生口 `ai.convert.enabled=false` /
`TAVOTTO_NO_CONVERT_TO_EDITABLE=1`）。**不变式**：原脚本字节不变（转换会话 `revert` 一律 `ai_revert_not_applicable`）；Agent 只写候选里的
那一个新文件（提交前：候选树其余逐字节不变、项目指纹不变、项目里原脚本不变）；任务 `commit` 只留存候选、`writes_user_files=False`；
写进项目只有 `ai_convert.adopt` → `scriptlock.create_script` → `atomicio.create_new_bytes`（O_EXCL，存在即失败，重名加序号，
永不覆盖），采用前再核原脚本 sha256 与候选摘要。校验 = 在用户同一路由下 probe 一遍（紧挨原脚本的 `tavotto_convert_probe_<sid>.py`
临时文件，后端建、跑完删），必须捕获到 Matplotlib 图。看护：`tests/test_ai_convert.py`、`tests/test_ai_convert_app.py`。
候选工作区（含 `project_context/` 里按项目相对路径复制的文件）在 Windows 上可能超 260 字符：Tavotto 自己的 mkdir / 读写 / 遍历 / 删除一律经 `engine/longpath.py` 的 `long()`（`\\?\` 前缀，非 Windows 原样）；交给 Codex 的 `-C` 与提示词里的路径保持普通形式。仍放不下（`WinError 206` / `ENAMETOOLONG`）时 `create_candidate` 回闭集码 `workspace_path_too_long`（400，前端一句话 + 「关闭」），不是 `internal_error`。

校验的写入绊线错误沿 `probe.error.params.worker_code` 传给转换层，不能被通用
`script_probe_failed` 丢掉原因。转换层统一提示候选 / 临时目录的写入边界，删除仅为输出准备的
目录创建，保留正常 Matplotlib `savefig` 捕获；不沿用「改写到项目里」的通用 MCP 指导，也不按错误文本猜原因。

**项目依赖上下文（2026-10-25，ADR 0143）**：`convertcontext` 只读静态提名 helper/字体/数据，按预算复制到
`project_context/`；`context.json` 记原项目相对路径、来源/视图各自完整 SHA256 与未覆盖项，不扫描拷贝整个项目、
不跟随链接、不读敏感路径或环境；文本视图经同一 `readscope` 脱敏并标注。内置 `list_dir(path)` 可浏览子目录，写仍只有一个候选；check/留存/续跑/采用均核
起跑资源与快照摘要。生成代码使用原项目资源位置；看护 `tests/test_convert_context.py`（含读时换链接、资源漂移与删缓存后重开）。
`input_read_policy` 说明是否有已确认的项目读取映射，不暴露目标路径、不复制外部数据；映射只覆盖缺失的只读打开，
不覆盖 exists/glob。生成代码保持原输入路径串，让读取失败进入校验修复，不因快照缺项新增静默跳过分支。
同一 `inputremap.fingerprint` 绑定起跑读取策略；检查、续跑与采用拒绝映射漂移。旧清单无字段仍按旧契约处理。

转换运行检查与采用后重开共用发现逻辑的首个入口；主入口失败或不出图，不能改跑辅助函数取得部分图后放行。
真实错误交回既有有界修正流程。看护 `tests/test_ai_convert_app.py`（真 worker 主入口失败、辅助函数可出图、修正后采用）。

**输出完整性线索**：转换检查用 `convertcontext.file_reference_hints` 列原源码的静态文件名字面量，
再列本次 worker 的改道写入尝试；两份都只保留经 `readscope` 脱敏的 basename、去重、限量并标记截断。
前者可能是输入，后者可能失败或之后被删除；动态路径、helper、临时目录、C 扩展和外部程序也可能漏记。
没有 worker 记录是 `null`，不是空列表；完整性始终 `unknown`，不能从出图或名单推断所有输出 / 内容等价。
线索随 comparison 留存并交给 check 与采用前界面，项目原件仍不受校验写入影响；看护
`tests/test_convert_output_evidence.py`（真实 worker / 暂存恢复 / 删除反例）。

**缺输出判定（#1809）**：R / MATLAB 来源里**字面量路径、位于顶层普通语句**的写出调用（`convertsrcwrites.certain_writes`：R 的
`write.csv` / `saveWorkbook` / `write_xlsx` / `saveRDS` / `cat(file=)` 等，MATLAB 的 `writetable` / `xlswrite` / `fopen(..,'w')` 等；
图形输出与读取不算，变量 / 拼接 / 分支 / 循环 / 函数体 / 绝对路径 / `..` 一律不算）才是「能确定的写出」。每次校验运行前清空改道区，
运行后以改道区里**最后还在**的文件名为准（写了又删、写失败都算没写出）；有缺项时 `run_validation` 回 `status: "missing_outputs"`
（其余字段同 ok），不当 ok。`ConvertAdapter._render` 只在「编排器接着真会修正」（`_correction_pending`：`max_corrections` 与
`corrections` / `agent_runs` 余量）时记 `output.source` / `source_outputs_missing` 失败，进有界修正，提示只含缺的文件名；
修正之后仍缺**不判失败、不挡采用**，缺项随 `comparison.output_evidence` 带出。该对象新增字段：`source_writes` / `missing_outputs`
（`null` = 没法判定：非 R / MATLAB、没有能确定的写出、无改道记录、沙盒 cwd 下 worker 没回报或回报被截断；`[]` = 都写出了；否则
`[{name, line}]`）/ `missing_truncated` / `output_check`（`written` | `missing` | `unknown`）/ `corrected`。`completeness` 仍恒 `unknown`：
文件名在不证明内容和计算一致。沙盒 cwd 下合并改道区与 worker 回报的 `sandbox_files`（任一里有就算写出）。内置执行器的 `check` 对同一组缺项只报一次，再次出现照常放行。看护 `tests/test_convert_missing_outputs.py`
（静态抽取正反例 / 真 worker 判定 / 成功、补齐、仍缺、无法确认四种终态）。

**内容核对（#1809 第二层）**：候选写出了的「能确定的写出」，若项目里已有同名旧结果（脚本旁优先、其次项目根），`convertcompare`
在校验窗口内（候选文件还在改道区；沙盒 cwd 的文件由 worker 先拷进改道区 `.tavotto-sandbox/`，各 ≤ 8 MiB、合计 ≤ 64 MiB）逐个比：
csv / tsv 按单元格（数值相对 1e-9 / 绝对 1e-12，文本原样，行列数须一致），xlsx 用标准库读（逐表顺序、逐格值、**不信 `<dimension>`**，
不比样式，不依赖 openpyxl），txt / log 逐行原样；不比原始字节。每个文件 `files[]` 一行：`state` = `missing` | `match` | `differs` |
`incomparable`；`differs` 带 `diff_count` 与至多 5 处坐标（`{sheet, cell}` / `{row, col}` / `{line}` / `{kind: shape | sheets}`，**没有值**）；
`incomparable` 带 `reason` ∈ `no_previous` / `stale`（旧结果 mtime 早于候选这次读过的任一输入，输入 mtime 来自 worker 回报的
`inputs_read`）/ `format` / `too_large`（超大小 / 时间 / 单元格预算）/ `inputs_unknown`（观察记录缺失、截断或为空）/ `compare_failed`
（比较器自身异常——任何异常都只是 incomparable，不是校验失败）。内容差异**不**自动进修正：「让 AI 再对一次」是用户点的一次有界修正
（`POST /api/ai/convert/<sid>/realign` → `prepare_realign` / `run_realign`，提示只有文件名、坐标和计数；修正前整份备份，没产出新的
可采用候选就原样还原，仍 `ready`；还原逐个文件、以及每次写 meta.json（唯一写入处 `_write_meta`）都短暂重试 Windows 的占用拒绝（轮询不持锁地读 meta），仍放不回时由采用时的摘要核对兜底；
用户中途放弃才删）。`status.realigning` 为真时采用 409 `convert_resume_busy`。
采用 `POST /adopt` 可带 `specified_outputs: [{name, file}]`：只认清单里 `missing` 的名字，`file` 只留 basename，登记进 meta 与采用回执，
被指定的文件一个字节都不动。看护 `tests/test_convert_output_content.py`。

**R / MATLAB 来源（ADR 0143 修订，2026-10-23）**：`POST /api/ai/convert` 多一个可选 `source_language`（`python` 缺省 | `r` | `matlab`）。
r / matlab 时 `library` 必须缺省，后端用 `sourcelang.detect`（纯标准库；`.R` / `.r` / `.m` 纯文本、≤ 1 MB、UTF-8；`.m` 带 Objective-C 特征或
MATLAB 特征不足一律 None）复核文件与声明一致，对不上 400 `convert_source_language_mismatch`。**不运行 R / MATLAB**：对照只用请求给的 `path` 或脚本旁
同名位图（`ai_convert.sibling_original`），没有原图时 `comparison.reference=null`、`verification="unknown"`（界面说一句“请并排看一眼再采用”）。
提示词是 `ai_prompt_pack` convert 一节的变体（逐步搬运 + R→Python / MATLAB→Python 对照表）。Python 里没有可靠对应时 Agent 首行写
`TAVOTTO_NEEDS_INPUT: <原因>` → `ConvertExecutor` 抛 `ai_tasks.NeedsInput` → 结局 `needs_input`（完整导出指引清洗后限长 8,192 字，只进 `unmet[].detail`，
不进日志 / 遥测）；已写出可运行草稿也不能覆盖明确报告的数据/计算语义缺口，不进入采用。纯视觉未知项独立验收，见 ADR 0143「流程验收与视觉验收分开」；无标记照旧检查候选。新脚本缺包：校验运行前 `convertdeps.ensure(project, rel, cancel)`（app 对所有来源注入 `task_hooks["deps"]`；`cancel` = `TaskRun.cancel_event`）
走 `deprepair.joint_plan_for` → `create_joint_plan` → `prepare`（不新写 pip 路径；取消经 `deprepair.cancel_status` 传到安装）。**名单**：只装 `engine/autoinstall_dists.txt`
（PEP 503 名；14 个种子 ∪ 30 个常见大包 ∪ PyPI 30 天下载前 1000（ClickHouse 公开 PyPI 数据集）− 排除名单（pip/setuptools/wheel 等管理环境与打包工具），`scripts/dev/refresh_autoinstall_list.py` 生成，spec datas 带上）里的包；名单外的包不自动装。**每个环境问一次**：
`project_venv` / 已存在的受管一代名单内直接装；系统 Python / 内置 runtime 永不装；其余环境（Conda / 指定 / 环境变量 / 用户采用）第一次出卡片，点主按钮才记
`ai.convert.auto_install_envs`（解释器路径 sha256 前 16 位 + 种类 + 名，无明文路径；设置页可撤销），装的动作是现有链条的标准动作（受管环境）。
**不自动装的分支都是真卡片**：`ConvertAdapter.hold` → `NeedsInput(reason_code="dependency_decision", data=card)`（`ai_tasks.NeedsInput` 带 `reason_code` / `data`，进
`unmet[]`），结局 `needs_input`、候选不删（`meta.json` `awaiting_dependencies`）；`POST /api/ai/convert/<sid>/dependencies {action:"install", impact_digest}` 起作业
（`ai_convert.prepare_resume` / `run_resume`：装 → 校验**同一个候选** → 留存；装依赖这一步不重跑 Agent，但装好后校验才暴露出**可修正**失败〔`ai_convert.correction_prompt` 闭集，如写项目目录被绊线拦下〕时，`run_resume(correct=ai_bridge.correct_convert)` 让原会话同一连接〔`meta.json` 的 `ai`〕的 Agent 修正**恰好一次**：起一个 Task Core 会话〔`convert={"resume": …}`、`envelope_for(correction_round=True)` 预算 1 次 Agent / 0 次修正 / 1 次校验、`parent_task_id` 指回原任务〕在同一候选上改，由它的提交前检查校验并 `stage`；仍不过 → `failed`，不循环；不可修正 / 取消 / 仍缺依赖 / Agent 起不来 → 行为不变），`discard` 取消正在进行的安装或修正（取消传到修正会话，进程组一并结束）。换了环境（系统 / 内置卡选完环境且解释器变了）前端发 `{action:"replan"}`：`run_resume(ensure=convertdeps.ensure)` 按此刻环境重判同一个候选（不带摘要，复用同一续跑作业与忙碌判定）。授权口径两种：点过卡片 = 前端回显卡片摘要（服务端不自回显，
对不上回新卡片）；已记过同意的环境 = 服务端回显同次调用算出的摘要（维护者 2026-10-23 裁决）。开关 `ai.convert.auto_install=false` / `TAVOTTO_NO_CONVERT_AUTO_INSTALL=1`
（关着或计划不可执行时没有可执行动作，校验以 `missing_dependency` 失败，不修正）。
运行时缺包（ADR 0143「运行时观察到的缺包」）：校验运行报 `missing_dependency` 且 `params.module` 点名时，`ai_convert._runtime_dependency_retry` 把模块名并入 `convertdeps.ensure(runtime_modules=)`（同一棵决定树，不新写 pip 路径），装好后只重跑校验一次；卡片 `runtime_modules` 存进 `dependency_card`，`run_resume` 取回并传给 `resolve/ensure` 重算计划。
晚到的停止（ADR 0143 修订二）：`run_resume` 里依赖步骤返回 `installed`（过提交点，取消被拒）而取消标记已置位时，`run_validation` 在 `_ensure_dependencies` 处返回内部状态 `installed_stopped`，
续跑把候选留成 `meta.json` `deps_installed`（不删、不自动校验、`installed` 如实记录），`prepare_resume` 也接受这个状态；用户点继续 = `{action:"replan"}`。依赖步骤返回 `cancelled`（或没装过东西）才删候选。
前端续跑传输错误一律先 `GET /api/ai/convert/<sid>` 对账再决定，后端 POST 不做幂等（409 即对账触发点）。
会话元数据：sidecar 与 `meta.json` 记 `source_language`；`library` 在 r / matlab 时为 null；遥测不新增事件。看护：`tests/test_sourcelang.py`、
`tests/test_ai_convert_foreign.py`、`tests/test_ai_convert_foreign_app.py`、`tests/test_convertdeps.py`。

### Codex 运行事实（TVD-BCZ0，`ai_agents.CliRunFacts`）

第三方 CLI 的内部步骤看不见（exec trace 的 `agent_run` 是 `opaque`），几分钟的会话判不了根因。`CodexAgent.run_facts()` 给出的
`CliRunFacts` 在 `ai_bridge._consume` 里与 `_classify` 读**同一条** stdout 逐行累计，**只有数字 / 布尔 / 闭集码**：事件数、
命令数 / 失败 / 被拒（`status=declined`）/ 起了没结束、文件改动数与工作区内外（`-C` 目录，只给计数，不给路径）、是否改到目标文件名、
`error` / `turn.failed` 次数、最后事件与最后 item 类型（`CLI_EVENT_TYPES` / `CLI_ITEM_TYPES`，集合外归 `other`）、首个事件延迟 /
最长无事件间隔 / 末尾空闲（毫秒）、接口是 `official` 还是 `relay`（只看 base_url 有没有，不带地址与标签）。判据只用事件里**结构化**字段，
不匹配自由文本（Codex 的 error 没有结构化 code，所以只计数）；唯一例外是 `fail_status`：最近一次 `error` / `turn.failed` 的 message **开头**是 Codex 自己拼的 `unexpected status <三位数>` 或 `exceeded retry limit, last status: <三位数>` 时只取那个 100–599 的数字（`codex_http_status`，原文不留；`merge_run_facts` 取最后一个非空的），进 `cli_fail_status`——第三方中转回 400 / 404 这类不在失败分类表里的状态时，诊断包靠它分清「协议不认」与「密钥 / 额度」（2026-11-14 一份用户反馈：中转每次几秒就失败、包里定不了根因）。写入两处：`agent_run` span 的 `cli_*` / `endpoint_kind` attributes
（登记在 `exectrace.ATTRIBUTES`，词表由 `ai_bridge` 用上述常量登记），与「AI 会话结束」日志（`_cli_log_facts`，多次进程用
`merge_run_facts` 合并；码类经 `logsafe.known` 放行）。新增事实先加常量集合 / ATTRIBUTES，再由 `tests/test_codex_run_facts.py` 钉住。
会话里的 `cli_runs` 是 `SESSION_INTERNAL_KEYS`，不进任何响应。

**「改到目标文件名」（`target_touched`）只看得见 `file_change` 事件**：模型把 `apply_patch` 当 shell 命令跑、或用重定向写文件时事件流里只有 `command_execution`（真模型复现时见过写成了而 `target_touched=False`）。所以进程结束时另记工作区根下目标文件此刻`target_on_disk`（普通文件、不是符号链接）与 `target_bytes`；判「到底写没写出来」以这两项为准。

### 转换任务的写入被拒 / 时限 / 长静默（TVD-BCZ0）

- **提示词**：`ai_prompt_pack.convert_prompt` 对所有来源加 `rule_write_fail`（写目标文件失败就说明原因并停，不换位置写）；R / MATLAB 来源另加
  `rule_foreign_no_search`（这台机器不运行 R / MATLAB，不查找安装或源码，不做全盘 / 主目录搜索，只读工作目录与原项目目录）。看护：
  `tests/test_ai_convert_foreign.py::test_convert_prompts_forbid_searching_…`。
- **失败码 `agent_write_denied`**（`ai_tasks.UNMET_REASON_CODES`）：提交前检查 `candidate.target` 判“目标缺失”时，若本次运行事实
  （桥在每个 CLI 进程结束时把 `merge_run_facts(cli_runs)` 放进 `cand.extras["run_facts"]`）显示 `file_changes_failed > 0` 或
  `commands_declined > 0`（`ai_convert.write_denied`），原因码是 `agent_write_denied`，否则仍是 `target_missing`。它**不可修正**
  （`convert_fix_text` 不收它，不再起一轮 Agent）。前端 `convert.fail.agent_write_denied` 一句话 + 「重试」，文案走既有 `convert.fail.<reason>` 映射。
  **第二种形状（Windows 沙盒起不来）**：命令在启动前就被策略拒绝，事件流里没有 `command_execution`，上面两个计数都是 0。
  `write_denied` 另判：`events > 0` 且 `last_event == "turn.completed"` 且 `commands == 0` 且 `file_changes == 0`（有命令没写入仍是 `target_missing`）。
- **Windows 上的 Codex 沙盒（TVD-BCZ0 根因）**：Codex 0.164.0 在 Windows 的默认沙盒起不来，模型自述“当前会话为只读沙箱，所有命令在启动时被策略拒绝”，
  连 `pwd` 都不行，正常退出 → 转换判 `target_missing` 或回 `TAVOTTO_NEEDS_INPUT`（Lab run `20261101T084752Z-227df5`）。同环境只加
  `-c windows.sandbox="unelevated"`（受限令牌，不需要管理员；`elevated` 要建沙盒用户，不采用）后两次转换分别跑了 39 / 59 条命令并写出目标文件
  （Lab run `20261101T090337Z-e765ae`）。`CodexAgent.build_command` / `build_fix_command` 在 `os.name == "nt"` 时追加
  `ai_agents.CODEX_WINDOWS_SANDBOX_ARGS`（本次调用级覆盖，**不写用户的 `~/.codex/config.toml`**）；`endpoint_args` 里已显式给了 `windows.sandbox`
  就不重复。非 Windows 不变。看护：`tests/test_ai_agents.py::test_codex_argv_*`、`tests/test_windows_regressions.py::test_codex_on_windows_runs_with_unelevated_sandbox`。
- **总时限**：`ai_convert.convert_timeout_s(lines) = min(1800, 900 + 2 × lines)`（`source_line_count` 数原脚本行数）。`envelope_for` 把它写进
  `budget.max_wall_s`，并把 `timeout_extra_s = 时限 − 900` 记进候选 `extras`；桥的进程看门狗用 `TIMEOUT_S + timeout_extra_s`。没有候选的任务
  （改图等）额外为 0，仍是 900 s。
- **长静默进度**：进行中的 `CliRunFacts` 挂在会话 `cli_live`（`SESSION_INTERNAL_KEYS`，进程结束摘掉）。`ai_bridge.get()` 对 running 的转换会话在
  `task.activity` 里给闭集值 `writing_long`，判据 `CliRunFacts.generating_silent(45 s)`：收到过事件、无未完成命令、最后事件不是
  `turn.completed` / `turn.failed` / `error`、最后 item 是 reasoning / agent_message / file_change / 已完成的 command_execution（或刚 `turn.started`），
  且静默 ≥ `LONG_WRITE_IDLE_MS`。只用结构化字段；事件一来静默清零，下一次轮询自然恢复。前端 `convertStore` 轮询时把它写进条目 `activity`，
  进度行只换文字（`convert.writingLong`），不加横条 / 弹窗。
- **转换的任务清单（2026-11-25，用户拍板）**：`ai_bridge.get()` 对 running 的转换会话另给 `task.stage = {step: read|write|verify, round}`
  （`_convert_stage`，闭集码 + 整数）：编排器在提交前 / 后的校验阶段（`TaskRun.phase` ∈ verifying / ready_to_commit / committing）= verify；
  否则候选里的新脚本有内容 = write，没有 = read；`round` = 1 + 已记账的自动修正次数（修正时回到 write、轮次 +1）。内置执行器写到一半自己要的
  `check` **不改** `TaskRun.phase`，所以仍算 write（用户裁决：它还在写，清单不来回跳）。`TaskRun.phase` 只观察、不参与判定。前端
  `convertStore` 轮询时写进条目 `stage`，准备卡显示「读懂原脚本 → 写 Python 版本 → 运行校验」（`ui/TaskChecklist`）；「和原图对照」是 ready
  之后用户自己做的事，不进清单；缺包仍是那张装依赖卡，装好继续时清单停在「运行校验」。看护：`test_ai_convert.py::test_convert_stage_reads_phase_target_and_corrections`、
  `test_ai_tasks.py::test_run_phase_follows_the_orchestrator_for_progress_ui`。
- **改图的任务清单（2026-11-26，用户拍板）**：改图会话（非转换、非 `plan_only`、`task_type` 为空或 `figure_edit`）由 `_EditStage` 记
  `sess["stage"] = {step: read|edit|verify, round}`（进 `SESSION_DTO_KEYS`，刷新后接回）并推 `ai.stage`。判据只用文件事实：目标脚本（TAF / 内置是
  候选里那一份，否则是脚本本身）与开始时字节不同 = edit（每个输出行最多每秒读一次）；Agent 进程退出 = verify；有界修正起新进程 = edit、轮次 +1。
  只前进，emit / 读文件失败都不抛。不用事件流的 `file_change`（shell 写的改动看不见）。前端 `Transcript.editSteps`：进行中按它勾，改成功后
  清单收掉（2026-12-22 用户，取代「全勾留着」；见 ui-visual-discipline「改完只留三样」）；没改 / 失败不画。有清单时状态那句话在清单标题上，状态行只留执行器与耗时。看护：`test_ai_figure_edit.py::test_edit_stage_*`。

**宿主入口（ADR 0248 第 3 期）**：`engine/converthost.py` 把候选 / 写入 / 提交前检查 / 对照 / 留存与采用原样开放给宿主插件的 `tavotto_convert`（改写由宿主模型做，校验 runner 与桌面同一份 `engine/convertrun.make_runner`）；规则全文在 `docs/rules/plugin/convert-for-hosts.md`。
