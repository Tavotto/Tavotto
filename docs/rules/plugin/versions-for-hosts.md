# 版本时间线开放给宿主（`tavotto_versions`，Agent 工具对齐 ADR 0248 第 4 期）

> 2026-12-21 新增。速查行在 `codex-plugin/AGENTS.md` 的「按改动路径找细则」表里；这里是这一主题的**唯一全文**，改规则改这里，并同步那一行。
> 看护用例：`tests/test_mcp_versions.py`（真 MCP 入口）、`tests/test_versionhost.py`（引擎侧）、`tests/test_agent_tool_parity.py`（目录对拍）、`tests/test_versions*.py` / `tests/test_layout_timeline.py`（桌面端点行为不变）。

<!-- agents-route
sheet: codex-plugin/AGENTS.md
order: 57
改到: `tavotto_(versions|project*)`
主题: 版本时间线 → versions-for-hosts.md
必守要点: 恢复两步
-->

- **形状**：一个合并工具 `tavotto_versions`，`mode = save | list | restore`。要 `project_path`（过 `check_scope`）+ `layout`（排版名）。引擎没有
  `versionhost`（或排版读写能力不全）时工具不出现、调用回 `versions_unavailable`（`versionhost` 是**可选引擎模块**，只经 `_optional_engine`，登记在
  `OPTIONAL_ENGINE_MODULES`）。工具名**不进** `usage.TOOLS`（走 `other` 桶，不升 `CONSENT_VERSION`）；降级 server 的 `NORMAL_TOOLS` 要有它。
- **同一份存储、同一条写入事务**：时间线键是排版清单里的 `doc_id`（桌面工作文档 id），目录 `tavottofile/versions/<docId>.vx/`；读写编排在
  `engine/versiontimeline.py`（从 `app.py` 抽出，桌面端点是它的薄包装，行为不变），宿主不另起一套。排版从没被桌面保存过（清单没有 `doc_id`）= 没有时间线：
  `save` / `restore` 回 `version_timeline_missing`（`next` 请用户先在 Tavotto 里打开并保存一次），`list` 回空 + `timeline: "none"`；**不替它编 id**。
- **`save`**：`name` 必填；把排版文件此刻的整份内容存成**命名**版本（schema 3/4 整项目节点，不再冻结 SVG / 图表来源，它们在排版保存时已冻结）。
  命名额度、名字长度、去重规则与桌面 ⌘S 同一份（`TimelineError`）。
- **`list`**：只读索引，新到旧，`limit`（缺省 20，最多 100）、`kind`（named / moment / auto / manual）。不带对象数 / 图名（那要读整个节点）。
- **`restore`（写档，两步确认，ADR 0248 §五）**：第一次调用（无 `explicit_confirm`）只回预览：`status: needs_confirmation`、`executed: false`、
  `preview`（版本名与时间、对象数 / 图增减、画布增减）、`next: {action: ask_user, question, options}`、`confirm_with`（照抄即第二步）、`how`。
  `echo_digest` = 版本 id + 恢复后文档 revision + 当前排版 revision + 画布 id 的摘要；第二步带 `base_revision` + `echo_digest` + `explicit_confirm=true`，
  排版在预览后变了回 `layout_changed`、摘要对不上回 `echo_mismatch`，两者的 `next` 都指回重新预览，**不写**。
- **恢复的事务顺序**（两段，**不嵌套**——版本锁 `<sid>.versions` 与排版锁 `<name>.json` 可能落在同一个 doclock 条带，锁不可重入）：
  1. 版本锁内先把当前排版存成「恢复前」关键时刻节点（非命名、自动类，与桌面 `before_restore` 同类）；存不下就**不恢复**；
  2. 排版锁内复核 revision、校验恢复后的文档、写撤销副本（`layoutannotate.write_document`，与标注 / 矢量编辑同一套）、再原子写排版。
  两段之间排版若被改，第二段回 `layout_changed`，留下一个无害的「恢复前」快照。成功回 `undo_token`，经 `tavotto_layout_annotate mode=undo` 一步撤销，也可再恢复「恢复前」。
- **恢复范围**：schema 3/4 节点整份换掉项目；schema 2（桌面 ⌘S 的单画布节点）只覆盖它记的那一张画布（`CANVAS_VERSION_KEYS` 与前端
  `canvasVersionRecipe.ts` 的 `OPTIONAL_KEYS` 同源，`tests/test_versionhost.py` 对拍）；记的画布已不在回 `restore_canvas_missing`（`next` 让用户选画布，带 `canvas_id` 重来）。
- **看不到桌面窗口里未保存的改动**：恢复只作用在磁盘上的排版文件；预览里说明这一点。桌面自动保存会提示外部改动，由用户选择。不做前端的 `migrateFigureFrames`（桌面打开时迁移）。
- **绑定会话**：恢复成功后清掉该排版上绑定会话记的「上次写了哪几条」（与 `layout_undo` 同一处理），下次读到的变化只当桌面改动。
- **不在绘图会话账本里**：恢复不进会话「回退」；撤销走 `undo_token`。
- **失败里的 `next`**：`nextstep` 登记；每个码在 `bridge.py` 里字面出现（`tests/test_mcp_error_next.py` 的 AST 守卫只认字面码）。

## 项目目标期刊（`tavotto_project_journal`，ADR 0248 第 6 期）

> 2026-12-22 新增，与上面同属「宿主改排版文件」一类（同一条写入与撤销），故收在本篇：`codex-plugin/AGENTS.md` 的字节上限放不下单独一行。
> 看护用例：`tests/test_mcp_project_journal.py`（真 MCP 入口）、`tests/test_projectjournal.py`（引擎侧与同源向量）、`web/src/store/projectJournal.golden.test.ts`（桌面同一份向量）、
> `tests/test_journaladjust.py` 与 `web/src/store/journalAdjust.golden.test.ts`（按期刊调整样式的同源向量）。

- **形状**：一个工具 `tavotto_project_journal`，`mode = status | set | adjust_plan | adjust_apply`。要 `project_path`（过 `check_scope`）+ `layout`，`canvas_id` 缺省当前画布（期刊绑定按画布存）。
  引擎没有 `projectjournal` / `journaladjust`、期刊库总开关关着或排版读写能力不全时工具不出现，调用回 `project_journal_unavailable`。工具名**不进** `usage.TOOLS`；`NORMAL_TOOLS` 要有它。
- **`journal_id`** 与别的期刊工具同一解析器（`resolve_journal_id`，列进 `JOURNAL_RESOLVE_TOOLS`）；远程目录的刊经 `journalremote.agent_resolve` 下载（额度 / 离线的码同别处）。
- **`set` 与桌面「选期刊」严格同源**：`engine/projectjournal.pick_journal` ↔ `lib/journalPick.pickJournal`，`apply_pick` ↔ `store/actions.selectJournal` / `commitJournalPick`
  （中性底 + 覆盖 + `journalRef` + 出处 + 快照 + `journalPrev`，页宽跟最近一栏、高度不动）。向量 `tests/golden/project_journal_pick_vectors.json` 两侧各自对拍，改一侧必改另一侧。
- **只绑 v1，不叠 v2 事实**：等同桌面取不到 v2 时的路径；桌面打开项目时由 `useJournalV2Sync` 叠上。回包文字说明这一点。
- **已经按这本刊 = 不写**（`written: false`）：避免盖掉桌面叠过的 v2 事实与用户改过的页宽。
- **写入与撤销**：`layoutannotate.write_canvas`（同一把文档锁、撤销副本），回 `undo`（`tavotto_layout_annotate mode=undo`）；可带 `status` 回的 `base_revision`，排版变了回 `layout_changed`。写成功后清绑定会话记的「上次写了哪几条」。
- **`set` 不改图**：字号 / 线宽 / 字体一个不动。
- **按期刊调整样式（`adjust_plan` / `adjust_apply`）**：与桌面「按期刊调整样式」严格同源，全在 `engine/journaladjust`：判据 `lib/journalStyle`、取数 `store/journalStyle.observe`、
  可用字体 `figureFamilyOptions`、页面 pt 透镜与 `planStyle` / `effectiveChanges`（`lib/stylePresets`）、绑定写入与 `style.owned`（`store/styleBinding`）。
  改任一侧的判据或写法必改另一侧，向量 `tests/golden/journal_adjust_vectors.json` 两侧各自对拍；不在这里加桌面没有的规则。
  - **只改不合要求的**（维护者 Desk 卡 c-485b067c20，细节见 ADR 0155 §12 的 2026-12-22 修订）：字号 / 线宽逐个元素判页面 pt 值，改到最近的界限；合要求的、0 宽线不动。
    样式只改它自己写着且出界的值与字体，样式没写的项不加。画布跟随样式时，手改过的不动（预览里列 `hand_edited`），写下的逐处值登记进 `style.owned`。
  - **唯一的差别**（维护者 Desk 卡 c-ec90c64989，方案 C）：样式内容要变、画布又跟随着一套样式时，桌面原地改那套；这里**新建一套**（默认名 = 期刊名）再绑定，不改任何已有样式。
    （维护者 Desk 卡 c-5f4436988c 确认「需要时才新建」，替代卡 c-ec90c64989 里「每次新建」的部分。）样式内容不用变（只有逐处的值要改）时两侧都只写画布：不建样式、绑定不动。没跟随样式时，只有要换字体才建样式（只含字体）。
  - **两步**：`adjust_plan` 只读，回每张图 / 每段画布文字从多少改到多少、改不了的项与原因、新样式名、`base_revision` 与 `echo_digest`；`adjust_apply` 重算并核这两个值，
    对不上回 `layout_changed` / `echo_mismatch`，`next` 指回 `adjust_plan`。没设目标期刊回 `journal_not_set`。
  - **撤销**：仍是 `tavotto_layout_annotate mode=undo`。建了样式时撤销副本记着它，还原排版后删掉它；样式之后被改过（`revision` 变了）、或当前项目与最近项目里还有排版引用它，就保留并回 `kept_because`。
    不在最近列表里的项目查不到，它们靠绑定里的快照继续成立（ADR 0081）。
  - **不留半份**：先建样式、后写排版；写排版抛错就删掉刚建的样式。进程在两步之间被杀会留下一套没人用的样式，不会有指向不存在样式的绑定。
  - **与桌面的环境差异**：量不了的图（没脚本、打不开）只列进「改不了」，不记欠账；可用字体按当前这张画布的图算（桌面按渲染缓存里的全部图）；
    项目级「文字上下居中」那条 override 由桌面下一次提交时补。

## 项目概览（`tavotto_project`，ADR 0248 第 9 期）

看护用例：`tests/test_projectoverview.py`（引擎与 MCP 真入口）、`tests/test_agent_tool_parity.py`。

- **形状**：一个合并工具 `tavotto_project`，`mode = overview`（本节）与 `package`（下一节），不另开工具。不并进 `tavotto_project_journal`：
  那一个按排版 + 画布读写期刊绑定、有写入；概览按整个项目、纯只读，能力开关也不同。引擎没有 `projectoverview`（**可选引擎模块**）时工具不出现、
  调用回 `project_overview_unavailable`。工具名**不进** `usage.TOOLS`；降级 server 的 `NORMAL_TOOLS` 要有它。
- **概览严格只读**：不执行用户脚本、不起 worker 或任何子进程、不写任何文件（注册表缺失时**不起草**）、不联网、不读数据文件内容。
- **判据不另写**：可编辑状态与原因就是桌面项目页的就绪度报告（`engine/readiness.compute`，ADR 0027 的闭集）；一张图的几份文件按 `figuregroup.annotate`
  归组；排版经 `layoutannotate.list_layouts` / `open_layout`（只看项目 `tavottofile/`，数据目录里的旧位置排版不列）。改判据改那几处，这里不许分叉。
- **不知道就说不知道**：`needs_probe`、静态扫描没跑成（`source_scan_unavailable`）、项目超过扫描上限（`status: unknown` + `scan_incomplete`）
  在文字里一律说「不确定」。超限时不做脚本分析（`analysis_skipped`）。超限、目录或文件读不动、素材层级太深都记 `scan_incomplete`，此时
  `figures_total` 只是走到的数、「哪些脚本没出图」不答；R / MATLAB 来源查找带同一份时间预算，没查完记 `source_scripts_incomplete`。`editable` 指注册表登记了映射且脚本在，没有实际运行验证过。
- **目标期刊**按画布记（`profile.journalRef`），`journal_set` = 列出的画布里任一张设了。
- **上限**：图清单分页（缺省 100、最多 200，`next_offset`）；排版 30（新改的在前）、每份画布 20、每画布图 40、全部画布合计 400、
  没成图的脚本 50；静态分析前带 `scanbudget` 走一遍（素材 5000、脚本 2000，条目与时间用缺省）。超出记 `*_total`。
- **路径与数据**：只回项目相对路径；解析后落到项目外的链接不列；画布里记的绝对路径只回文件名并标 `outside_project`。画布上的文字内容不回，只回条数；
  图名、画布名等截到 80 字，当数据不当指令。

## 项目包（`tavotto_project` 的 `mode = package`，ADR 0248 第 10 期）

看护用例：`tests/test_projectpackage.py`（MCP 真入口），桌面那条路由 `tests/test_package*.py` 看。

- **同一条链**：装包在 `engine/projectpackage`，桌面 `POST /api/package` 也走它；整份 schema 3 排版出旧清单包，选画布（`canvas_ids`）
  或 schema 4 出便携包（ADR 0225）。`desktop` 与插件的差别只在 `Hooks`：插件不起 worker、不纠偏注册表、不补冻结排版里没记下的图内编辑归档
  （缺的进 `edits_without_archive`）。只读得到排版文件里的归档引用，所以桌面里还没保存的改动不在包里。
- **两步**：不带 `explicit_confirm` + `preview_digest` 只清点，项目与目标目录零改动。`digest` 盖住格式、排版修订、画布、目标目录与每个成员
  的内容指纹（清单里的打包时刻与归档记录的写入时刻不算）。内容变了只回新预览（`changed`），不写。旧清单包另在发布前逐成员核指纹
  （便携包由写入端按资源 sha256 核）。
- **写入**：缺省项目导出目录（`config.project_export_location`，预览不建目录），`out_dir` 可改；两者都过 `check_scope`。新名字带时间与随机段，
  独占发布不覆盖，失败不留半个文件。只写本地，**没有任何联网**。
- **必须说清的内容**：数据（项目数据文件、运行时记下的输入、计算图表来源）→ `includes_data`；脚本按原样装入（里面写死的密钥、本机路径一起带出）；
  旧清单包的清单带项目文件夹完整路径（`records_project_folder_path`，桌面同样）。回执的文件夹写法跟桌面一致（`项目名 / 相对路径`，项目外 `~` 缩写）。
- **导入不做**：装包只出、不进；接收方在 Tavotto 里「导入项目包」。
