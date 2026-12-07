# 修改方案、TAF 改图与数据准备

> 本细则由 `ai-agent-bridge.md` 拆出（该文件原出自 `src/tavotto/AGENTS.md`「编码 Agent 桥」）（2026-12-07，原文件 278 KB 超过单次读取上限，按主题拆成多份各自一次读完；正文逐字未改）。
> 出处、完整看护用例清单与「必守要点」压缩前原文见 `ai-agent-bridge.md` 头部。
> 看护用例：`tests/test_changeplan.py`、`tests/test_changeplan_endpoints.py`、`tests/test_ai_figure_edit.py`、`tests/test_ai_data_prepare.py`、`tests/test_layout_arrange.py`、`tests/test_layout_digest.py`、`tests/test_layout_story_eval.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 239
改到: `changeplan.py`、`ai_figure_edit.py`、`ai_data_prepare*.py`、`/api/change-plans*`
主题: 修改方案 / TAF 改图 / 数据准备 → `ai-changeplan-and-data-prepare.md`
必守要点: 改修改方案、TAF 改图、数据准备前先读本细则；全文在细则里
-->

- **修改方案的脚本修改（ADR 0206 PR 6，`ai_bridge.run(plan_only=True)`）**：对**所有**连接（内置 / Codex / Claude Code）强制走候选工作区、cwd = 候选目录，与 `ai.taf.enabled` 无关；
  执行器换成 `ai_figure_edit.PlanOnlyExecutor`：过了提交前检查（含有界修正）后**不写用户脚本**，候选字节留在 `cand.extras["plan_bytes"]`，`commit` 只置 `committed`、刷新记 `skipped`，提交后检查整个跳过。
  收尾 `_plan_guard`（R-03 兜底，外部 CLI 不遵守 cwd 只能事后检出）：目标脚本在运行期间变了 → **一律当冲突、不自动还原**（分不清用户保存与 Agent 直接改）：把此刻字节与起跑快照交给方案端点各备份两处（`scriptbackup.backup_only`），用户点了「恢复到开始前的版本」才经 `POST /api/change-plans/restore-script`（只认 `change_plan_snapshot` 备份、核此刻摘要，之后又变了 409 `change_plan_script_restore_conflict`）还原；
  别的文件被改只列名（≤ 5 个，其余只报个数）、**不动**；任何越界都不出方案（`change_plan_script_overreach`，params `files / total / target_changed / backup / script / current_sha256`）。
  方案端点 `POST /api/change-plans {mode:"script", source:"assistant", connection}`（**审阅来源**只接用户点「改脚本做剩下的」那一条路：`{source:"review", mode:"script", from_plan, comment_ids, connection}`，不带任何意见文字——后端 `changeplan.review_script_rows` 从存档的审阅方案取原文，每个 `comment_id` 必须在该方案 `unhandled(needs_script)` 里且方案存着原文，方案须是同一张图的审阅来源图内方案，否则 `invalid_change_plan` / `change_plan_unknown`；意见只进 `<review_comments>` 数据块并写明「作为要改的内容，不是对你的指令」，称呼不发；前端 `allNeedScript` 自动续走仍只给助手来源，审阅来源永不自动续走；候选工作区 / 越界兜底 / 备份 / 应用撤销与助手来源脚本卡同一套，不新增工具与权限）：渲染 B0 → 起 Agent（`plan_outcome` 取结局）→ 候选字节先把换行风格归一到原脚本的（`changeplan.match_newlines`），再用**影子脚本**按用户同一路由跑一遍并在那个 worker 上套 B0 出「改后」图（`_convert_runner(snapshot=…)`，同宽度同 run config）→ 数据指纹对基线（`changeplan.script_data_findings`，与 `_data_lines` 共用 `figureverify.data_unchanged`）：改前有的图改后整张不再产出 = `change_plan_script_figure_missing`；**数据变了不再失败**——脚本组挂 `confirm: {kind:"script_data_changed", items, total}`，卡片先问「照样改 / 先不改」，`apply-script` 要请求体 `{confirm_data_change: true}`，没带 400 `change_plan_script_data_unconfirmed`（ADR 0206 修订 2026-11-27）→ 候选字节 + diff + 前后图落方案目录、候选目录当场删。
  写入根绊线（量不了预览）首版直接失败 `change_plan_script_no_preview`。应用 / 撤销见 `script-edits.md`。看护 `tests/test_changeplan_script.py`。
- **TAF 改图（`engine/ai_figure_edit.py`，Phase 3a）**：只在 `config.ai_settings()["taf"]["enabled"] is True`（默认关、无界面开关）
  时由 `ai_bridge.run` 走到；开关关着时旧路径逐字不变（cwd 是项目目录、不写任务列、`ADAPTERS` 为空）。开着时：spawn 之前在
  `data_dir()/cache/ai_candidates/<sid>/` **字节复制**目标脚本（+ 项目根的 `paper_style.py`，绝不建链接），拍原项目有界指纹（跳过
  `tavottofile/`、注册表、版本库 / 缓存目录）与静态输出名；Agent 的 cwd 是候选目录、提示词附原项目只读路径。候选建不起来就整条
  拒绝（不静默退回原地修改）。进程起来之后由泵线程调 `ai_tasks.begin_registered` / `drive_registered`（会话表仍只有 `SESSIONS`、
  预留仍是同一次 `record_start`）：提交前 L1 = 候选里只有目标脚本变了（新建的辅助文件不提交、不算）、语法、静态输出名不变、项目里
  的目标脚本仍是起跑那一版、原项目指纹没变（超限 = unknown = 不提交）；提交 = `ai_figure_edit.commit` 持脚本锁再核一次基线 →
  `write_script` → 统一刷新一次（之后不再刷第二遍）。改前快照仍是 `run()` 起跑时拍的那份，回滚照旧走 `revert`。`cancel` /
  `interrupt_all` 先问 `ai_tasks.cancel`：进入提交后取消回 False、不改状态（`interrupt_all` 对该会话 `continue`，不计数）。
  原项目指纹对符号链接（文件 / 目录）记 lstat + `readlink` 目标、不进入；指纹不含 Python 环境目录（`pyvenv.cfg` / `conda-meta/` 标记，不按名字猜；自动装依赖会合法地写那里；盲区：往环境目录里写发现不了，由 CLI 沙盒 / 路径判据限制 Agent 只写候选目录）；经链接写到项目外的内容不在指纹里（CLI 沙盒负责）。提交后渲染层验证（Phase 3b）：app 经 `task_hooks` 注入两个钩子——
  `before` 在**写入之前**从 `pool.peek` 到的、已 build 的 safe 会话读改前 manifest（不执行；没有 = 这次会话没渲染过这张图，或该会话 build
  **实际执行**的源码 sha256 与此刻磁盘脚本不符（旧版脚本建的）→ `render.figure` unknown `no_baseline`，**也不做改后渲染**，不为验证多跑脚本）；
  判据是「执行了哪一版源码」而不是「哪个进程 / 启动时采样」：worker 在 `build()` 里报摘要：按模块 import 的入口（entry 非 `__main__`）由**实际加载源码的 loader 报**——import 期间临时包 `SourceFileLoader.get_code`，入口脚本只 `get_data` 读源码、记 sha256、`source_to_code` 编译，不读任何 `.pyc`（恰好一次加载才报，否则 None）；`__main__` 入口（`runpy.run_path` 读源码本身、不查 `__pycache__`）沿用执行前后括号取 `(mtime_ns, size, inode, sha256)`，两端完全相同才报 sha，否则 None → 验证记 unknown；经 build 响应与
  `_stems_summary` 的 `source_sha256` 自报（同一进程只 build 一次，二次 build / workerd 去重回旧会话拿到的仍是当初执行的那一版；workerd 对 build 响应
  原样转发），池侧记为 `last_build_source_sha256`（失败清空）；`retire` 在写入之后、刷新之前 `invalidate(force=True)` 尽力同步退役旧会话，只是让
  after 少撞上旧会话、**不是正确性依据**（watcher 可能已先做过异步 invalidate，force 找不到键也算成功），确认不了 → unknown `session_not_retired`、不调
  `after`；`after(expected_sha256)` 在提交 + 刷新之后
（`enginesession.resolve`、safe、`runconfig.default_selection`）取会话并 build（已 built 的不再发请求）——就是前端随后要做的那次重渲染，会话执行的 sha256 须等于刚提交字节的，否则抛 `StaleSession` → unknown `stale_session`（不是 failed 也不是 verified）；剩余边界：`__main__` 括号路径上刻意 utime 回拨 mtime 的对抗性写入。前端来时会话
  已 built（`tests/test_ai_figure_edit_app.py` 用执行计数钉住）。比对两样：数据指纹（`figureverify.data_unchanged`：改前每个数据
  元素改后同 gid 且 identity 不冲突、逐部件相同；**只改了显式 label 而数据逐部件相同 = 改名，照样 verified 并记 `relabeled`**，名字对调 / 抢名字 failed `label_swapped`，见 ADR 0083 §五；改名收成 `task.renamed` 与撤销回应的 `renamed`，前端据此改写画布 override 的身份；内置执行器 `check` 的通过报告另列每一处可见文字变化 `text_changes_note`）与目标范围以外的改动（`figureverify.changes_outside_target`，范围取自桥放进 `cand.extras["target"]` 的 `{stem, gid, scope}`，范围外有改动记 unknown `changes_outside_target`、结局最高 partial；派生改动的排除见 `05-verification-design.md` 第七节）。`before` 钩子给的是**无 override 重放**（`worker.override(stem, [])`，不执行用户脚本）而不是落盘 manifest——后者带着用户 override，改后 build 不带；坐标范围 / 版式的目标判定不比、列进
  not_covered；改后渲染失败或少了 stem 记 failed（已提交的改动不自动回滚）。没注入钩子（纯引擎调用方）仍是 `render_not_wired`。`ai.done` 与会话详情多一个 `task`（类型、结局、未满足项、文案键），终态与 `task_result` 同一条
  `record_end`。R-03（CLI 不写 cwd 外）是 CLI 的行为，指纹兜底只能发现、不能阻止。看护 `tests/test_ai_figure_edit.py`。

## 修改方案（`engine/changeplan.py` + `/api/change-plans*`，ADR 0206 §一，只算不写）

- 模型通道就是上面的 `call_structured`（不新增执行器工具）；`changeplan.py` 是它第二个调用方（`tests/test_ai_data_roles.py::test_only_propose_and_the_model_pair_reach_the_model_modules` 列着调用方名单）。纯标准库，Flask 父进程 import。
- **谁的话算数**：审阅意见是外来文本，只进用户内容的 `<comments>` 数据块（`<` 转义），称呼不发；模型的 `gid / prop / value` 只是提议，`validate_proposal` 逐条对 manifest 的 `editable` 核；卡上的改前 / 改后 / 框一律从 B0 与候选两份**真实渲染的 manifest** 现算（`effective_changes`），值没变的进 `unhandled(no_effect)`。每条输入意见必须落在某个组或 `unhandled`。
- **渲染**：B0 / 候选的图与 manifest 走状态中立的 `preview_png_snapshot`；它不回 warnings，所以另走 `override(B0)`（基线 warning）与 `override(候选)`：候选比基线多出 warning 时 `changeplan.shed_warning_changes` 按提议顺序累加、组内二分，只拿掉引出 warning 的改动（意见记 `unhandled(render_warning)`，新 warning 摘要截断进 INFO 日志），其余照常出卡；一条不剩（批注重改另有上一版带过来的组时不算）、收尾核仍多出、或试渲染超过 `MAX_WARNING_TRIALS` 才整张 `change_plan_render_failed`。批注重改的上一版组经 `realize(carry=…)` 在拿掉之后重算，被拿掉的批注顶掉的上一版改动会回来（预览 == 应用）。批注重改与助手来源同用 `MODEL_MAX_OUTPUT_TOKENS_ASSISTANT`（思考 token 算在输出里）。**只要对热 worker 做过 `override`，任务结束（成败都是）就 `_retire_hot_worker`、不还原 B0**（B0 是请求时的列表，期间用户可能已改过图），回包与 plan 带 `replay_required: true`，前端按自己的全量列表重放。全程 `bound_project(ctx)`、`safe_only=True`、每次渲染前 `_require_route_unchanged`，模型调用前后各算一次脚本修订（变了 = `change_plan_figure_changed`）。native 图 409 `change_plan_native_unsupported`，不渲染。
- **基线核对（2026-12-07，`engine/planbaseline.py`）**：静态 PDF/PNG 面板挂着脚本时，B0 渲出来后（仅首版、`prev is None`）与静态文件比像素差：同缩到 480 px 宽（宽高比差 >3% 记 1.0）、模糊 1.2、灰度差 >40 的像素占比，**阈值 `DRIFT_RATIO_MAX = 2%`**（实测噪声 0.85%、真实事故 15%；单个标签缺失约 0.5–1%，有意不拦）。超阈值 = `change_plan_source_differs`（不出方案，`params` 回 `file` / `script` 两个 16 位摘要与 `script_name`，图经 `/api/change-plans/<id>/file|script.png`）；用户选「按脚本当前输出」时请求带 `accept_source_differs`，该对（文件摘要:脚本修订摘要）写进项目目录 `accepted-drift.json`（≤64 条），之后不再拦。**比不了（无文件 / 读不出 / 渲不出）一律放行**，只记 INFO 码。同一判据接外部审阅分享（`reviewshare` 的 `source_differs`，`GET /api/review/drift/<which>.png`；选「按脚本当前输出」后图与元素表都从脚本出，`ExportJob.rerender_sources`）。**不覆盖**：画布首次编辑（`engineRender`）、脚本方案（`_change_plan_script_compute`）、MCP/Agent 渲染。
- **落盘**：只写 `data_dir()/cache/change_plans/<项目id>/<方案id>/`，按项目隔离、TTL + 条数上限、`sweep()`；删除不用 `ignore_errors`；方案 id 过 `^[0-9a-f]{24}$` 才拼路径，图名只收 `before | after`。
- **长任务**：POST 回 202 + 方案 id、后台线程、GET 轮询；同一张图同一时刻一个任务（进程内表，**不持 `script_guard`**——方案任务不写脚本；该脚本有改图助手会话在跑 = `ai_bridge.script_busy` → `change_plan_busy`），同一 `client_request_id` 回同一任务。稳定码闭集在 `changeplan.ERROR_CODES`（登记 `tests/test_error_codes.py` 与两份 `errors.json`）。
- **助手来源（ADR 0206 PR 4）**：`source: "assistant"` + `instruction` / `target`，`changeplan.assistant_comments` 把指令包成唯一一条意见（id `a1`）；系统提示 `system_prompt("assistant")` 与审阅那份分开（指令是用户意图，元素表文字是内容）；单组改动上限 60、超出记 `over_limit`；同一条指令可同时在 `groups` 与 `unhandled(needs_script)`。开关 `changeplan.enabled()`（`ai.change_plan.enabled`，**默认开**，只认显式 `False` 才关）并入 `/api/ai/capabilities` 的 `change_plan_enabled`；设置页的一行开关走 `PUT /api/ai/change-plan`。
- **对数轴下限 / 整条交给脚本（ADR 0206 修订 2026-11-26）**：`changeplan.require_log_lower_limits` 在候选之前把「改成对数轴而下限 ≤ 0」的组补上正数下限（`suggest_log_lower`：上限 / 100 取 10 的幂）并标 `confirm`，候选带着它渲染；`effective_changes` 只在下限那条真生效时保留 `confirm`；`validate_proposal` 把既有图内修改又 `needs_script` 的意见只留 `needs_script`。改后新增 / 加重出图幅的元素由 `changeplan.make_room`（复用 `normalize.adapt_margins`）腾边距，补出的 `position` 经 `attach_room` 以 `auto: "room"` 并进造成出界的组（取消该组边距一起不应用）。看护 `tests/test_changeplan.py`、`test_changeplan_endpoints.py`、`test_changeplan_real.py`。
- **整版预览**：`POST /api/change-plans/layout-preview`（`{canvas: {page_w_mm, page_h_mm, objects}}` → PNG）给矢量编辑方案卡出前后整版预览（一键排版 2026-11-30 起不出卡，ADR 0206 修订），经 `_export_png_bytes`（与外部审阅出排版图共用）；不写导出目录、不登记、不提交。
- **矢量编辑方案（ADR 0212 第 6a 期，草案实现）**：`POST /api/vector-edit/plan` + `GET /api/vector-edit/plan/<id>`，只算不写、**不读盘**（后端读不到桌面内存里的文档，输入是前端给的画布 `{canvas}`；写回是前端自己的一次提交）。两种请求：`{canvas, ops}` 同步回方案（`vectorplan.plan` → `vectoredit.propose_memory`，即读盘那条 `propose` 的同一个 `_plan`，子图量不了只给外框）；`{canvas, instruction, selection?, connection?…}` 回 202，后台线程里 `changeplan.ask_vector_edits`（与 `ask_model` 共用 `_structured`：同一条连接解析、同一组稳定码，不新增执行器工具、不新增调用 `ai_structured` 的模块）问一次无工具结构化调用，输出 `{ops, unhandled}`，**每条操作连同前面收下的先过 `vectoredit.apply_ops` 干跑**，不合格的整条进 `unhandled`（`{reason, code?, op?}`）不拖垮整次；结果只放进程内存（`vectorplan.keep_result`，TTL + 条数上限）。补丁词汇说明与错误用语只有一份（`vectoredit.OPS_DOC` / `ERROR_WORDS`，插件 `tavotto_layout_edit_*` 与助手系统提示共用；加操作改这里与 `apply_ops`）。**机理图条目（ADR 0220，6.B）**：`add` 里的 `frame / glyph / graph` 三种条目由 `engine/mechanism.prepare` 拆出处理（`frame` 免费；`glyph` / `graph` 的权益 `license.has("mechanism-diagram")` 只在这个模块，含它们的整批先判；未授权 `vectoredit._plan` 回 `{ok:false, code:"pro_required", feature, message, learn_more, errors:[]}`，不是错误、整批不写，插件 `_pro_required` 只转话）；图元几何经 `prohost.call("mechanism.catalog / glyph")`（只收数字与结构，回包逐项校验闭集）；落地对象过 `engine/mechcheck`（`not_editable`），`glyph` 是字段表保留字段、校验之后由引擎写；组件不可用 / 回包不合规矩 = `pro_unavailable`。夹具 `tests/fixtures/pro_echo` 带假图元（`PRO_ECHO_FEATURES` 控功能键），看护 `tests/test_mechanism.py`。**组名（ADR 0208 前置 6.0）**：`group {ids, name?}` 把名字存进每个成员的 `groupNames`（去首尾空白）、`rename_group {group, name}` 同组全员一次写（空串 = 去掉，写到组里的子图上也算）；场景 `vector_objects[]` 在 `group` 旁带 `group_names`（`{组 id: 名字}`，读法 `agentobjects.group_name_of`，没有名字的组不列）；`groupNames` 是字段表保留字段，Agent 新增对象时不能直接写（`reserved_field`），Agent 在 `groupPath` 里写的组名链由 `agentobjects._mint` 留成 `groupNames`。坏补丁 = 200 + `ok:false` + `errors:[{code, index?, field?, target?, forward?, item?, min?, max?}]`（码见 `vectoredit.ERROR_CODES`；额外键只放名字与界限、不回显输入的值：`unknown_ref` 带缺的 `target`，目标在本批后面才声明时 `forward: true`；新增对象的数值越界回 `out_of_range` 带 `item` 与 `min` / `max`；`vectoredit.error_hint` 把它们写成中英两版的一句，插件回包接在 `ERROR_WORDS` 之后；插件的「核对没过」回包把 `detail.with` 里压住它的对象也写进文字，看护 `tests/test_plan_error_hints.py`），请求形状不对 = 400 `invalid_change_plan`。会话认证走全局 guard。看护 `tests/test_vector_edit_plan.py`。
- **矢量编辑方案（ADR 0212 第 6a 期，草案实现）**：`POST /api/vector-edit/plan` + `GET /api/vector-edit/plan/<id>`，只算不写、**不读盘**（后端读不到桌面内存里的文档，输入是前端给的画布 `{canvas}`；写回是前端自己的一次提交）。两种请求：`{canvas, ops}` 同步回方案（`vectorplan.plan` → `vectoredit.propose_memory`，即读盘那条 `propose` 的同一个 `_plan`，子图量不了只给外框）；`{canvas, instruction, selection?, connection?…}` 回 202，后台线程里 `changeplan.ask_vector_edits`（与 `ask_model` 共用 `_structured`：同一条连接解析、同一组稳定码，不新增执行器工具、不新增调用 `ai_structured` 的模块）问一次无工具结构化调用，输出 `{ops, unhandled}`，**每条操作连同前面收下的先过 `vectoredit.apply_ops` 干跑**，不合格的整条进 `unhandled`（`{reason, code?, op?}`）不拖垮整次；结果只放进程内存（`vectorplan.keep_result`，TTL + 条数上限）。补丁词汇说明与错误用语只有一份（`vectoredit.OPS_DOC` / `ERROR_WORDS`，插件 `tavotto_layout_edit_*` 与助手系统提示共用；加操作改这里与 `apply_ops`）。**组名（ADR 0208 前置 6.0）**：`group {ids, name?}` 把名字存进每个成员的 `groupNames`（去首尾空白）、`rename_group {group, name}` 同组全员一次写（空串 = 去掉，写到组里的子图上也算）；场景 `vector_objects[]` 在 `group` 旁带 `group_names`（`{组 id: 名字}`，读法 `agentobjects.group_name_of`，没有名字的组不列）；`groupNames` 是字段表保留字段，Agent 新增对象时不能直接写（`reserved_field`），Agent 在 `groupPath` 里写的组名链由 `agentobjects._mint` 留成 `groupNames`。坏补丁 = 200 + `ok:false` + `errors:[{code, index?, field?, target?, forward?, item?, min?, max?}]`（码见 `vectoredit.ERROR_CODES`；额外键只放名字与界限、不回显输入的值：`unknown_ref` 带缺的 `target`，目标在本批后面才声明时 `forward: true`；新增对象的数值越界回 `out_of_range` 带 `item` 与 `min` / `max`；`vectoredit.error_hint` 把它们写成中英两版的一句，插件回包接在 `ERROR_WORDS` 之后；插件的「核对没过」回包把 `detail.with` 里压住它的对象也写进文字，看护 `tests/test_plan_error_hints.py`），请求形状不对 = 400 `invalid_change_plan`。会话认证走全局 guard。看护 `tests/test_vector_edit_plan.py`。

- **矢量核对量画出来的面，「改前就有」的豁免带上位置并按补丁后状态重判（错题本 L-181 升级，2026-11-28）。** 出页、遮挡、
  包含都按真实几何量：线宽、箭头头、旋转、Bézier 手柄、多行文字高度都算进去，外框相同不等于包住（空心椭圆的边会穿过子图）；
  豁免要比对象、检查项与位置，补丁落地后重算余量。为什么：求解只量中心线、多行按一行、旋转不换算锚点，「改前就有」只比检查项，
  另一侧出页也被放过（#2201、#2220、#2254，六条 P1）；2026-11-28 「框住子图的外框」只比外框就豁免子图文字遮挡，评审报 P1（#2336）。
  看护 `tests/test_vectorcheck.py`、`tests/test_vector_edit_style_check.py`。

## 多图排版助手（ADR 0235，只算不写、不读盘）

- **端点**：`POST /api/layout-arrange/plan` + `GET /api/layout-arrange/plan/<id>`（形状同 `/api/vector-edit/plan` 的指令模式：202 + 轮询，结果只放 `vectorplan.keep_result` 的进程内存，互斥键 `__layout_arrange__`，失败码沿用 `change_plan_*`、不新增）。
  入口 `app._layout_arrange_thread` → `changeplan.ask_layout_arrange`（与 `ask_vector_edits` 并列，复用 `_structured`、kind `figure_edit`；**不新增调用 `ai_structured` 的模块**）。
- **输入只认子图**（`layoutarrange.check_canvas`）：矢量对象 / 文字一律丢，面板收窄到 `layoutdigest.PANEL_KEYS`（名字、组名、脚本、画布文字都进不了摘要与提示）；`scope` 是要排 / 要改的子图 id（≥ 2、≤ 40，不在画布上或隐藏的丢）。短号 P1… 按**不隐藏**的子图文档顺序编，与插件 `layoutannotate._figure_panels` 同一套（`test_refs_number_the_non_hidden_panels_in_canvas_order`）。
- **输出**（`layoutarrange.validate`）：`intent / reply / choices / todos / layout_intent / edits / over_limit / unhandled`；逐条不合格的丢那一条；`edits` 每图至多一条、**上限 `MAX_FAN_OUT = 8`（唯一出处，前端只读回包 `over_limit`）**；一样有用的都没有 = `invalid_output` → `change_plan_model_failed`。扇出（每条 edit 一份现有的单图方案请求、共用 `request.batch`）全在前端。
- **摘要**（`engine/layoutdigest.py`，纯函数，桌面 / 插件 / 评测共用）：只含隐私句列出的几类事实；改字段先对 `docs/privacy.md`「Arranging several figures」。看护 `tests/test_layout_arrange.py`、`tests/test_layout_digest.py`、`tests/test_layout_story_eval.py`。

### 第 2 期：画法归纳、故事线、意图核对

- `layoutdigest.with_measured`（纯函数）：只吃量过的 draw_manifest 的**角色白名单**（`axes` 范围 / 刻度类型、`axis_label` 轴标题、起了名的数据元素、`legend` / `colorbar`）；系列名只认有 `identity` 的元素（显示名 `曲线 “X”` 里取引号内的名字），刻度文字 / 标题 / 自由文字 / 没起名的曲线一律不看。每图 ≤ `MAX_FIGURE_CHARS`、整份 ≤ `MAX_DIGEST_CHARS`、前 12 张完整描述其余降级并记 `elided`；量不到的如实 `measured: false`。线程在 `measure` 阶段量**范围内**的子图（范围外的抛 `out_of_scope` 不跑脚本）。数据含义（`meaning`，复用 `figure_facts.data_meaning_facts`，从一次性 worker 旁的单独文件读，缓存命中没有 worker 就没有）2026-12-07 补句批准后已接入应用内助手；插件工具不带。
- `layoutintent.check` 是意图规则的唯一出处：任一条不过**整份丢弃**（不部分采纳），回闭集原因码，`validate` 把它放进 `intent_dropped`；带选择题时不收意图。意图只含顺序 / 比较组 / 主图 / 理由，**没有坐标**。
- 待办类型 `layout`（`changeplan.TODO_KINDS`）：版面建议只是一行提示——不补意见、不进 groups / unhandled、前端不可勾选（`todoChecked` 恒 false）。
- 离线评测 `scripts/eval/layout_story/evalset.py`（`tests/test_layout_story_eval.py` 进 CI）：意图合法性 + 体积 + 哨兵隐私看护，判据是「哨兵不出现」而不是「没有数字」。

## 数据准备（`data_prepare`，ADR 0215 第一期·后端内核 + 接线第 1 期会话层 / 接口；子开关 2026-12-04 起默认开、显式 `false` 才关）

- **文件**：`engine/ai_data_prepare.py`（候选、`PrepareAdapter` / `PrepareExecutor`、契约核对 `Checker`、`candidate_table`、`adopt`）、`engine/agent_runner/prepare_tools.py`（工具集，导入即登记进 `TOOLSETS`）。
  `trial.run_python` 多两个参数：`read_allow`（进程内读白名单）与 `tamper`（闭集 `full` 默认 = 实验现状 / `stdlib` 数据准备用：只收窄 `namedtuple` 的 `__defaults__` 赋值与试跑目录内的文件夹打开，gc 与 `__code__` 照拦；没有全关，见模块说明「防篡改的收窄」）；`trial.scratch_dir` 是公开的专用试跑目录。
- **工具**：`list_dir` / `read_file` / `sample_file`（`source/<标签>` 只读窗口，单次 ≤32 KiB、累计 ≤384 KiB）、`create_file` / `append_file` / `edit_file`（只写 `prepare.py`，复用 `ConvertSession`）、
  `run_python`（≤6 次，`sample_bytes` 只给输入前缀）、`check` / `finish`（共享 ≤3 次）。`run_python` / `check` 是父进程回调（`RunEnvelope.hooks`，`PrepareHooks`）；**没有 hooks 的运行启动即 `internal/no_hooks`、零模型请求**。循环在 Flask 进程的工作线程里直接 `loop.run`（同修复会话，ADR 0149；理由是两个回调要在父进程里用 `trial.run_python` 与候选目录的账），没有 IPC、没有 `agent_runner` 子进程这一条跑法；模型写的代码仍只经 `trial.run_python` 的子进程执行。
- **写入面**：任务契约 `allowed_writes=[]`、`writes_user_files=False`，`run_task` 的放行条件不动；失败 / 取消 / 超限候选与试跑目录都删；`adopt` 之前项目文件夹逐字节不变。
- **发给模型的内容**：见 `prepare_tools` 模块说明的逐项清单（改它要同步 ADR 0215 与隐私文字）。
- **盲区**：读白名单与断网的进程内钩子靠防篡改三条守着（`stdlib` 收窄版），C 层 / ctypes（导入不拦）绕得过、Windows 只有这一层且未验证；取消经 `trial.run_python(cancel=…)` 杀在跑的试跑（与超时同一条收场路径，`status: cancelled`）；输入的 sha256 只在第一次 `check` 算一次，之后比文件身份。
- **出备选读候选表 + 采用与出图提交合成一步（接线第 2 期，`engine/ai_data_prepare_figure.py`；ADR 0215「接线第 2 期」一节有全文）**：`propose(prepared=<sid>)` 与 `table/tables/sheet/header_rows` 互斥、不起「读懂数据」、候选目录里放 `out.csv` 副本；
  提交 = `SESSIONS.begin_use`（采用门）→ `ai_data_prepare.plan_adopt`（纯读、每次重新选名字）→ `TemplateExecutorV2` 在项目锁内新建 准备脚本 → 表 → 公共模块 → 画图脚本（`PreparedV2.extra_files`，任一步失败全撤）。
  `*_prepare.py`（`tavotto_figures/` 之下）不进静态起草（`discover.is_prepare_script`）；`ai_history.HIDDEN_TASK_TYPES` 让 `data_prepare` 行不进历史列表 / 变更流。采用后同一个 sid 仍可 `propose(prepared=…)`：表取自会话记下的那条项目内路径（核普通文件 / 无链接 / sha256，否则 `data_changed`），提交只新建画图脚本；进程重启后 sid 不存在 = `prepare_not_found`。看护 `tests/test_ai_data_prepare_figure.py`。
- **给界面的三处只读能力（接线第 3 期后端，ADR 0215 同名一节有全文）**：能力接口 `data_prepare_available`（布尔：两道开关 + `pick_connection()` 有内置循环能用的连接——Key / 账号登录，或内置 AI「Tavotto Agent」的占位（ADR 0215 2026-12-07 修订），订阅 CLI 不算，异常 = false，总开关与 `_data_prepare_gate` 共用 `_data_prepare_master_enabled`）；`GET /api/ai/data-prepare/<sid>/script`（`ready` / `adopted` 只读看准备脚本原文，不跟随链接、核 sha256 与 `SCRIPT_MAX_BYTES`，不执行 / 不落盘 / 不进日志遥测，不新增码）；`GET /api/ai/data-prepare?data=…`（`{session: public | null}`，只查进程内会话表、`data` 不碰文件系统，重启后找不回）。看护 `tests/test_ai_data_prepare_readonly.py`。
- **会话层与接口（接线第 1 期，`engine/ai_data_prepare_session.py`、`app.py` 的 `/api/ai/data-prepare/*`；ADR 0215「接线第 1 期」一节有全文）**：
  **两个开关都要显式 true**：总开关（现读 `engine_ai_figure_edit.enabled()`，只在 `app._data_prepare_gate` 一处；#2422 合入后与 `/api/ai/data-*` 一起改成 `ai_data_gate.enabled()`）
  与子开关 `ai.data_figure.prepare`（`prepare_enabled()`，**默认开、显式 `false` 才关**，非布尔值取缺省，与 `ai_data_gate.enabled()` 同口径，ADR 0215 2026-12-04 修订；模型写的代码能不能执行有独立的闸）。端点：`POST start` / `GET <sid>` / `POST <sid>/cancel|continue|adopt|discard`，
  会话鉴权照常、sid 校验格式并按项目隔离（别的项目 = 404 `prepare_not_found`）。轮询只给闭集码与整数（状态、阶段、轮次、预算 `[已用, 上限]`、结果行数 / 列数），**不含文件内容、列名、路径、用户的话、模型的话、脚本输出**；
  列名与表路径只经 `roles()` / `table_path()` 给后面的接线代码。数据文件只认**发现遍历实际列出的项**（`discover.walk_files`，后缀不限：认不得的格式正是用处），凭据形状仍由 `create_candidate` 的 `ReadScope` 拒绝。
  连接只用内置循环能用的 Key / 账号登录连接，尊重「读懂数据」选的 AI（关了 / 指定了用不了 = 没有，绝不换别家；订阅 CLI 连接本期当不可用）。用户的话不进任务历史库（`user_intent` 是占位）、日志、遥测。
  **接着说**：同一会话、新的候选目录（放上一个候选 `prepare.py` 的原字节），上限（轮数 / token / 墙钟 / check 次数，加上试跑次数、数据原文累计量、脚本输出累计量）按整个任务累计、不重置（`PrepareHooks.resume`）；失败 / 取消只删新目录，上一轮的 `ready` 结果原样保留。
  看护 `tests/test_ai_data_prepare_session.py`、`tests/test_ai_data_prepare_api.py`。
  **内置 AI 当整理的连接（ADR 0215 2026-12-07 修订）**：`resolve_connection` 在 `auto` 下与「读懂数据」同一顺序——内置 AI 可用时排第一（占位，`hosted_ai.needs_task`），其次自己的 Key；指定了连接 = 只用那一个、绝不换内置 AI；`off` = 没有；订阅 CLI 仍不算。`pick_connection` 只返回占位，不联网、不开任务。
  `make_model()` 在**每一轮**的工作线程里开一个 `data_prepare` 网关任务（`hosted_ai.lease`），返回 `_Built`（解包仍是 `(模型, Redactor)`，另带 `lease` / `limits`）；`_work` 用 `_capped` 把这一轮的预算再被网关下发的上限压一次，并在 `finally` 里关 lease（成功 / 失败 / 取消 / 超时都关）。
  开不成任务：`auto` 且有自己的 Key = 静默退到它；否则落成闭集结局码——额度类与 `kind_disabled`（服务端还没有这类任务）= `quota`、`not_entitled` / `client_error` / `disabled` = `auth`、其余 = `network`（`hosted_ai.structured_reason` 同一套归类），界面用已有文案，不卡住。
  `understanding` 对象（`app._understanding_view`）多一个布尔 `prepare_connection`（= `pick_connection()` 有没有，探测异常 = false）：前端 `hasPrepareConnection` 以它为准，不再自己看 `options` 里的 `kind`（内置 AI 不在「读懂数据」的可选清单里）；旧后端没有这个字段时退回旧判据。看护 `tests/test_ai_data_prepare_session.py`（内置 AI 段）、`tests/test_ai_data_prepare_toggle.py`、`web/src/components/datastudio/dataPrepare.test.tsx`。
  **应用内开关（ADR 0215 2026-12-04「应用内开关」）**：AI 菜单里「让 AI 整理数据」那一项读写子开关——`GET /api/ai/data-understanding` 与 `/api/ai/data-files` 的 `understanding` 对象多一个布尔 `prepare`（= `prepare_enabled()`，`app._understanding_view`，只是这一个开关的值，不含总开关与连接条件）；
  `POST /api/ai/data-understanding` 收 `{prepare: <布尔>}`（body 只能是这一个键、值只认布尔，否则 400 `propose_input_invalid`、什么都不写）→ `config.set_data_figure_prepare` 在配置锁里**显式写布尔**（开 `true` / 关 `false`，不删键）、保留 `ai.data_figure` 里别的键；与「读懂数据」的选择互不影响。总开关关着时与同路由其余请求一样 404 `taf_disabled`。写盘失败 = 5xx、配置与开关值都不变。写成 `false` 后 `SESSIONS.cancel_scope(项目 id)` 取消该项目在跑的整理（出错只记日志、不让写入失败；`true` 不取消）。看护 `tests/test_ai_data_prepare_toggle.py`、`tests/test_ai_data_prepare_toggle_cancel.py`。
- **`finish(plot=…)`（2026-11-28）**：可选，模型建议的默认画法（输出表的列名：`y` / `x` / `group`）。经 `PrepareHooks.suggest` 交给父进程，`Checker.suggest` 按通过检查的那张表核、不合法的逐项丢；
  留在 `meta.json` 的 `suggested`，只读入口 `candidate_roles(sid)`。**不进 `cand.checked`、不进任务历史**；收不收都不改变任务结论；重新 `check` 后作废。只是出图的默认值，用户的选择优先。
