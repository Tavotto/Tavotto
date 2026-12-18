# 导出：先预检与产物核验（ADR 0068）

> 2026-09-25 迁自 `codex-plugin/AGENTS.md`「导出产物核验（2026-09-21，统一实施包 U08，ADR 0068）/ MCP server 与内嵌画布」（#608：Codex 自动拼接的 32 KiB 上限），
> 正文一字未改。速查行在 `codex-plugin/AGENTS.md` 的「按改动路径找细则」表里；这里是这一主题的**唯一全文**，
> 改规则改这里，并同步那一行。
> 看护用例（`codex-plugin/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_mcp_export_inspection.py`、`tests/test_mcp_server.py`

<!-- agents-route
sheet: codex-plugin/AGENTS.md
order: 90
改到: `bridge.export`、`layout_export`、`layoutexport.py`、`_inspection_summary`、导出前预检
主题: 导出：先预检与产物核验 → `export-preflight-and-inspection.md`
必守要点: error 或 `not_verifiable` 且没确认就一张不出；与 HTTP 导出同检查器；「未核验」不是「已核验」；整页画不忠实就拒
-->

## 导出先预检（原「MCP server 与内嵌画布」一节）

- **导出先预检**：有 error **或 `not_verifiable`** 且没有 `explicit_confirm` 时
  一张图都不出（`needs_confirm`，与导出对话框同一判据；`blocking` 仍只表示
  error）。PNG 的 dpi 与 profile 的 `min_raster_dpi` 比一次，复用同一个
  `raster-dpi` id 与同一张 severity 表。默认格式取**这次调用**的 profile，
  默认导出目录也要过 `check_scope`。强制导出与确认项都记进 proof。

## 按期刊 id 导出（ADR 0155 §9；总开关关着时整段不存在）

- `journal_id` 只是 `profile_id` + `journal` 的另一种写法：解析在引擎（`journals.select_for_agent`），桥的 `journal_selection` 只翻译，
  `journals` 是**可选引擎模块**（`OPTIONAL_ENGINE_MODULES`，只经 `_optional_engine`，不进 `_BRIDGE_IMPORT` / `BRIDGE_IMPORTS_AT_MIN`，不抬高最低引擎版本；旧引擎 = 开关关）。
- 与手写 `profile_id` / `journal` 同时给报 `journal_id_conflict`，不猜谁赢；开关关着报 `journal_catalog_disabled`；未知 id 报 `journal_unknown`。
- 结果（open / preflight / export）与 proof report 带 `journal_ref {id, catalog_rev, retrieved}`（也在 `profile` 印章里），之后不带参数的调用沿用会话里的期刊。看护：`tests/test_mcp_server.py`「内置期刊库的 Agent 入口」一组、`tests/test_journal_agents.py`。

## 导出产物核验（原「导出产物核验」一节）

- **`bridge.export` 与 HTTP 导出接的是同一份检查器接线** `engine/artifactinspect.inspect_produced`
  （`engine_exportjob.run(..., inspect=_inspect)`，`backend="worker"`）：每个封口的临时文件在提交点之前
  重新打开量事实，不合格的那一项以 `artifact_rejected` 进 `partial`、**不发布**；合格的 `files[].manifest`
  原样带出（`verdict / checks 四值 / notes / sha256 / px / size_pt…`）。旧键（`path / bytes / vector / dpi /
  status / error`）一个不动。位图 `Produced` 带期望像素（图幅 × dpi，与 `artifactcheck` 同一换算），
  `size` 那一维才量得到。契约层 `probe_asset` 按需 import（`_probe_asset`），不进桥的常驻 import 闭包。
- **来源与四身份随 manifest 走（U09，ADR 0070）**：这条路是 worker 直接序列化、没有 RenderPlan，`_produce` 每个格式经
  `engine_artifactinspect.execution_provenance()` 用与 HTTP 候选路同一份算法补齐——回执从**这条会话**的账本装配
  （`report_origin=build` + pid 核过，体检结果冒充不了）、源是这次执行的 Figure（`kind=figure`，semantic 身份对格式
  不变）、`identity{semantic, render, artifact, run}` 与 `provenance{sources, receipts, nodes}` 进 `files[].manifest`；
  装配失败不影响导出，但要进 `warnings` 说「产物身份未核验」。桥**不**新增 import（回执 / 绑定都在 `artifactinspect` 里算）。
- **给模型看的文字里「未核验」永远不是「已核验」**：`server._inspection_summary` 三组各自点名
  （未通过 / 已核验 / 未核验），一组都不省；没有 manifest = 整份未核验。这条入口只有 standard 政策
  （必需 = 完整性 + 核心尺寸）；严格政策走 HTTP 的 `inspection` 段。
  成品字号 `text_size`（ADR 0203）在这条入口上没有规范下限，恒为 `not_applicable`，三组里都不出现（不多一行「未核验」）。
- 桥新增 import `artifactinspect` → **三处同源**一起改：`scripts/make_plugin_manifest.BRIDGE_IMPORTS_AT_MIN`、
  `codex-plugin/mcp/server.py` 的 `_BRIDGE_IMPORT` 探测串（resolver 用它判老引擎够不够用，漏了它 = 交棒后桥
  ImportError 崩死；`test_mcp_resolver.py::test_bridge_import_probe_matches_the_bridge` 对拍）、桥本身；它晚于
  v0.15.0，所以 `MIN_TAVOTTO_VERSION` 在 v0.16.0 发版时抬到 0.16.0（发那一版的 PR 里才能写这个号）。
- 替身 worker 写出的文件也要过得了检查：`tests/support/artifactbytes.py`（stdlib 最小合法 PDF / PNG）。
  看护：`tests/test_mcp_export_inspection.py`（独立读取器 + 坏文件负例 + unknown 不说已核验 + 同一份接线）。

## 整页排版的预检与导出（工具对等第 1 期，待 ADR 合入后补引用）

- `tavotto_layout_preflight`（只读）/ `tavotto_layout_export`：同一份 `engine/preflight.run`（图内 + 画布级判据），同一个合成器 `rendercore.job.produce`（桌面画布导出同一条），产物核验同 `tavotto_export`（`artifactinspect.inspect_produced`）。入口 `bridge.layout_preflight` / `bridge.layout_export`，排版 → 导出对象 / 预检 spec 的翻译在 `engine/layoutexport.py`（复用 `drawingreview.export_objects` + `unfaithful_reason`，不另写一套合成）。
- 门同单图导出：有 error **或** `not_verifiable` 且没有 `explicit_confirm` 一张不出（`preflight_blocked`）；`forced` 只表示带着 error 导出。
- **画不忠实 ≠ 可确认的风险**：剪切蒙版 / 路径文字 / 原图字体 / 竖排 / 计算图表 / 冻结快照子图等整页拒绝（`layout_export_unfaithful`，`refusals` 点名），`explicit_confirm` 不能绕过。EPS 与桌面一样画布范围没有（`eps_not_for_canvas`，该格式如实失败，`status: partial`）；含脚本子图的 SVG 因没有执行回执的 SVG 伴随件，同样按格式如实失败。
- 子图来源是**这次现画**的 worker PDF（`_layout_measure`，带排版里的 override），不是归档快照：产物 provenance 记 `origin: static`。`skipped_checks` 列出本入口没核的项（math 排版、源字体），**不能当通过**。
- 看护：`tests/test_mcp_layout_export.py`（真 stdio + 真 worker）。`engine/layoutexport.canvas_spec` 是 `web/src/lib/preflight.ts` `buildSpec` 的 Python 镜像，同源向量 `tests/golden/layout_spec_vectors.json`（pytest 与 vitest 各跑一遍），改任一侧的画布 spec 字段先改向量。
- 不能忠实交付的对象逐个点名（id + 类型 + 原因）：预检列进 `not_verifiable`（`layout-object-not-exportable`），导出整页拒绝并带 `next: ask_user`；部分格式没出成也带 `next`。完整移植 `toExportObjects` 是第 1 期后续（`layoutexport.refusals` 里留了 TODO）。
