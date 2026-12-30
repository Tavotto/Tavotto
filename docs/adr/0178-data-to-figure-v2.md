# ADR 0178：从数据到图 v2——文件夹、多备选、闭集配方，仍不执行模型写的代码

日期：2026-11-10 · 状态：**Accepted**（2026-11-10 用户拍板五项；1.0 豁免已登记在 `docs/1.0-release-readiness.md` §1.8）
相关：[0138 TAF](0138-tavotto-ai-foundation.md)（§三 默认只改表现形式、§四 执行面不扩大、§五 1.0 登记）、
[0147 内置执行器](0147-builtin-agent-runner.md) §一（`data_to_figure` 的工具集没有写文件工具）、
[0143 生成可编辑版本](0143-convert-to-editable.md)。实施包：`docs/implementation/ai-foundation/02-architecture.md` §四。
细则：`docs/rules/backend/ai-data-figure.md`「数据出图 v2 的画法配方」。

## 问题

v1（ADR 0138 Phase 5）只读**一个 CSV**，只会折线 / 柱两种图，列映射由确定性规则或模型建议给出。用户要的是：选一个**数据文件夹**
（CSV / TSV / XLSX），与改图助手多轮对话，助手按数据结构与科学问题给 2–4 个**备选画法**（用真数据渲染的小图），选中一个才新建脚本；
出来的是一张普通的 Tavotto 图，后续照常编辑。用户原话：「能够画的图要足够丰富，要能够智能地给用户推荐最合适的图，要让模型思考科学意义来呈现，
例如什么时候应该用折线图，什么时候应该用柱状图。」

难点有三：**图要丰富**（但被执行的代码不能交给模型）、**推荐要对**（折线 / 柱 / 原始点的取舍是科学问题，不是审美）、**表里的文字不可信**
（列名与单元格能影响模型）。

## 决定（2026-11-10，用户拍板）

1. **被执行的画图脚本由 Tavotto 模板生成，模型只填「配方」。** 配方是闭集结构（`engine/ai_data_recipe.FigureRecipe`）：族（十二类科学问题）、
   1–4 层图元（约 18 种）、汇总方式、坐标、列角色、`why`（给用户看的一句话，只显示、不进脚本）。**画图脚本不执行模型写的代码**——ADR 0138 §四对画图脚本原样保持（2026-11 修订，[0215](0215-data-figure-model-written-scripts.md)：读取与整理这一段可以由模型写一个**准备脚本**，在候选目录的受限子进程里试跑，默认关的子开关 `ai.data_figure.prepare` 后面；画图仍从配方出）。
   图型有限，但数据可核、结构必然可编辑；「模板画不了时让模型写」是以后单独立项的另一条路，本 ADR 不放开。
2. **Agent 可只读整个数据文件**（范围钉在用户选的文件夹内，单次读取有大小上限），没有写文件、shell、网络工具（0147 §一）。
3. **新脚本放数据文件夹下的 `tavotto_figures/`**；用户的数据文件永不改写、不移动、不复制进项目。
4. **第一版不做显著性检验**：图上只放描述性汇总（均值 ± SD / SEM / 95% CI、中位数 IQR、拟合线）；助手不替用户下统计结论，不引入 scipy。
5. **全部在实验开关 `ai.taf.enabled` 后面，默认关**；打开默认另行决定。（2026-11-30 起拆成两个开关、1.0 起 v2 默认打开，见文末 2026-12-01 修订。）界面不出现「配方」「图族」「执行器」这些词，用户只看到提问、备选、图。

## 配方与资格判定（本 PR：`ai_data_recipe.py`）

纯标准库、父进程、**不执行、不写文件、不渲染**。唯一权威是三张表，其余全是它们的消费者：

* `MARK_RULES`：每种图元要不要汇总（误差线 / 误差带 / 汇总线**必须写明** SD / SEM / 95% CI / IQR；原始值图元不许带汇总）、是否露出原始点、一句含义；
* `REJECTIONS`：每个拒绝条件一个稳定码 + 一句话；`ERROR_CODES` 就是它的键（照 `DataSourceError`：构造时校验已登记，前端中英文文案、`test_error_codes.py`）；
* `FAMILIES`：每类科学问题的列角色与类型要求、允许的图元、批次（1 / 2 / 3）、专属拒绝码、「什么时候用 / 什么时候不用」。

`validate_recipe` 逐项核对列名真实存在、类型对得上角色、图元组合在该族允许范围内、`unit` / `paired` 只认 `Confirmed`（用户在对话里点选确认过的设计与个体编号列；
`id_like` / `repeats` 只是线索，**绝不**当成已确认）、规模上限（分面 ≤ 6、颜色分组 ≤ 8、矩阵 ≤ 60 × 40……）。取值类规则（每组 < 5 个值不出箱 / 小提琴、柱要求非负且轴含 0、
同一 x 有重复 y 且无已确认个体编号则不许逐点连线、构成各部分非负合计为正、dose > 0、不支持双 y 轴……）需要带行数据的摘要，**没给就不判、也不假装判过**
（`eligible()` 把它们列在 `unchecked`）。`enforce_order` 在模型排序之后再强制一遍：能露出原始点时，只有「柱 + 误差线」的备选不得排在含原始点的备选前面。

### 选图准则（科学含义）

`ai_prompt_pack.data_figure_guidance()` 是给模型的准则文字：固定的「先回答三件事」（读者要得出什么结论；一个数据点是什么、独立还是同一对象的重复；
横轴有没有顺序、中间的值有没有意义）+ **由三张表渲染**的各族用法与拒绝条件 + 输出要求（2–4 个备选并排序、每个一句「它让读者看出什么」、对落选的常见画法一句理由、
拿不准第 2、3 件事就用 `ask_user` 问一个选择题而不是猜）。折线 = 横轴有序连续且同一对象被连续跟踪，连线暗示可内插，无序类别不连线；柱 = 从 0 起算才有意义的量，
轴必须含 0，比较均值而每组值不多时优先原始点；误差线必须写明 SD / SEM / 95% CI。不许出现第二份规则清单，测试钉住准则与表一一对应。

## 模板与期望指纹（批次 1：comparison、trend；`ai_data_template.py`）

**脚本形态：短脚本 + 旁边一个公共文件**（用户 2026-11-11 选定；此前的方案是把约 380 行运行时整段内嵌进每个脚本，被否）。
`render_recipe_script` 返回 `Rendered(script, runtime_name, runtime)`：脚本只剩 docstring、来源注释（文件名 + sha256 + 配方 JSON，ASCII、单行、**不含 `why`**）、
`import tavotto_plot_xxxxxxxx as tp`、常量和无参 `main()`（matplotlib 调用保持直白，用户与改图助手在这里改），数据路径相对脚本，输出名静态。
读表、汇总、抖动、箱、核密度、拟合等数值函数是模板模块里的普通函数；公共模块 = 这批函数的源码（`inspect.getsource`）+ `xlsxread` 的源码原文，父进程算期望值调用同一批函数——
不是「两处各抄一份、靠测试对拍」。公共模块对所有图逐字节相同、**不含任何数据**（数据文字只以 `repr()` 字面量出现在脚本里），一个模块覆盖三种数据源。
文件名按内容寻址 `tavotto_plot_<sha256 前 8 位>.py`（合法的模块名）：内容变了名字就变。**落盘规则**（`tavotto_figures/` 落盘是下一个 PR 的事，本 PR 不写任何用户文件）：
脚本与公共模块都只新建、永不覆盖；公共模块已存在且字节相同 → 复用；存在但字节不同 → 按损坏报错、不覆盖；老脚本继续 import 它们当时的那一版，新旧版本的公共模块并存。
脚本不改 `sys.path`：safe worker 与 native bridge 都把脚本目录放在 `sys.path[0]`。静态扫描（`discover` / `projscan`）不会把公共模块当成一张图（没有存图调用、没有 `main`），
前缀 `tavotto_plot_` 在 `discover.SKIP_PREFIXES` 里（与 `paper_style` 同类）：脚本清单把它标成 `infrastructure`，不当成「没出图的脚本」。
父进程只为能逐字节算出预期值且能唯一识别的图层声明指纹。散点、Line2D、柱组按标签匹配，比较图、分布图和趋势图的误差棒按坐标区与容器身份匹配。误差带、箱、小提琴不核对。
`fingerprint_coverage` 如实列出，没有可核层就报告「这张图的数据没法核」，绝不折算成 verified。图上的诚实：不画星号与 P 值；**图里不写任何脚注**（见下「图里不写脚注」；各格 n 不同时 n 仍写在刻度标签里，那是坐标轴文字），
柱的轴含 0，不画星号与 P 值，抖动是确定性的。样式数字来自出版规范 profile，分类色用公开的 Okabe–Ito 色盲安全色板。

### relationship 与 distribution（批次 1 的后两族）

四个批次 1 的族现在都有模板。**规则各只有一份文字定义 + 一份实现**（公共模块里的纯 Python 函数，父进程与脚本同源）：直方图分箱 = Freedman–Diaconis（箱宽 `2 × IQR × n^(-1/3)`，箱数 1–50，IQR 为 0 退到 Sturges，各组共用同一组箱边）；
密度带宽 = Scott（`SD × n^(-1/5)`，网格取数据范围两侧各 3 个带宽）；ECDF = 排序后的逐点阶梯；拟合线 = 最小二乘直线，**在画出来的坐标里拟合**（对数轴那一维先取 log10；只有一维是对数时图上是曲线，取 50 个点）。
这些规则只在这里与代码里是一份定义，**不再写进图**（2026-11-17 起，见「图里不写脚注」）；不报显著性、不放 R²。
distribution 有两种形态：值在横轴（hist / ecdf / density，不带类别 x、按颜色分组）与值在纵轴（box / violin / jitter / points，类别 x 可选）；两类不能叠在同一张图，ECDF 不与直方图 / 密度叠（纵轴含义不同），
值在横轴的图元不用对数轴——这些组合由 `validate_recipe` 拒绝（`mark_not_allowed`），模板对同样的组合抛 `TemplateError`。可核：hist 的柱高、density 曲线、ecdf 阶梯、散点、拟合线；不核：box、violin（同 comparison）。

## 出备选、候选目录、落盘与端点（不调模型；`ai_data_recipe.default_candidates` / `ai_data_propose.py` / `ai_data_task.py` 下半 / `/api/ai/data-figure/*`）

本节是「没连接 AI 也能走通」的整条流水，也是模型路径的底座（模型工具集与多轮提问复用它，只是把「确定性备选」换成「模型给的配方」，其余校验、渲染、落盘一字不换）。

**确定性备选**。`default_candidates(profile, table=, sheet=, confirmed=, hint=, values=, picks=)` 对选定的那张表给 2–4 个现在有模板能画（`RENDERABLE`）的配方，全部经
`validate_recipe` + `enforce_order`。选表与列角色的规则各只有一处文字定义（`pick_table` / `_resolve_roles` 的文档字符串），保守：能由结构或用户点名唯一确定就确定，
有歧义就返回 `NeedsChoice`（2–4 个选项 + 可选的「不确定」，每个问题的「不确定」都有安全默认：y = 最后一个数值列、分组 = 最左的分组列、横轴 = 最左的日期 / 数值列、重复测量 = 当独立数据画、不带编号）。
`hint` 只做按词点名列 / 文件（`ai_data_figure._mentioned`），不做语义猜测；`unit` / `paired` 只来自 `Confirmed`。`id_like` 列永不当 y / x / 分组；有编号列、编号重复、用户没表态且能画趋势时问一次
「同一对象重复测量吗」，没确认就绝不出逐个体的线（配对 / 轨迹两族本来就没有模板）。每个备选带 `title_code` / `why_code`（`CANDIDATE_CODES`，后端不写界面文案，前端 `ai:dataFigureV2.candidate.<码>.title|why`
中英文都补）；选择题与备选为空的原因同理（`QUESTION_CODES`、`NOTHING_REASONS`、`ai_data_propose.DROP_REASONS`）。数值列里混着文字（`<0.1`）按「不猜」处理：该列不当数值列，整表没有数值列时原因码是 `value_column_mixed`，请用户先整理。

**候选渲染与候选目录**。每个备选 `render_recipe_script` 出脚本 + 公共模块，写进 `data_dir()/cache/ai_data_candidates/<session>/`（一个**独立的小项目**：`tavotto_figures/<stem>.py`、公共模块、选中那一张数据文件的**字节副本**，
布局与落盘后相同，脚本读 `../<数据相对路径>`），用 safe worker 以这个小项目为 `figures_dir` 真渲染 PNG 缩略图与 manifest，**写入根绊线只开候选目录**。与 `ai_convert.run_validation` 的先例对照：先例是影子脚本（候选字节在候选目录、
worker 以项目里的显示路径为 `__file__`），这里不能照搬——模板脚本要 `import tavotto_plot_*`，而显示目录 `<数据文件夹>/tavotto_figures/` 此刻在用户磁盘上不存在，公共模块无处可 import；所以取先例的另两半
（独立候选目录 + 写入根绊线），用户文件夹里一个字节都不写、不建目录。解释器：先用项目渲染本来会用的那个（只读已定下的结论、不触发检测与依赖流程），起不来 / 缺 matplotlib 就静默回退默认链条再画一次，结果里留 `interpreter_fallback` 标记；两条都不行才算这个备选失败。候选脚本算出的数据指纹与 `expected_fingerprints` 对拍，对不上的剔除并记
`candidate_fingerprint_mismatch`；单个备选失败（渲染失败 / 超时 / 缩略图取不到 / 被绊线拦下）只少一张卡，全失败返回结构化的 `{kind:"nothing", reasons}`，不是 500。并发 `MAX_PARALLEL = 2`，超时沿用 worker 池的请求超时，
渲染后一律 `pool.invalidate(force=True)` 退役 worker。生命周期：会话在内存、TTL 30 分钟（读 / 提交重新计时）、至多 6 个、`discard` 即删、**提交后不删**（可接着出同一批里的别的备选；同一备选重复提交靠 `client_request_id` 幂等，换请求号 = 新建 `_2`；数据 sha 变了照旧 409）、同一会话里数据副本只有一份（≤ 5 MiB）、每次出备选 / 提交前 `sweep()` 清过期与孤儿目录；删除不用 `ignore_errors`，
删不掉记日志留给下一次。会话属于项目，进程重启 = 过期（`propose_session_expired`），前端据此重新出备选。

**选中落盘（任务类型 `data_to_figure_v2`，v1 的 CSV 同目录路径与用例逐字不变）**。提交只回传 `{session, id}`——配方在服务端的会话里，不在契约里。落点 `<数据文件夹>/tavotto_figures/<stem>.py`
（stem 规则沿用 v1：避开已登记的、同名脚本、同名产物，casefold 比较）+ 同目录 `tavotto_plot_<8 位>.py`；两个文件都只经 `scriptlock.create_script`（`O_EXCL`、永不覆盖、不跟随链接、必须持有该路径的 `script_guard`，
对非脚本的公共模块同样合适，不需要第二套写法）。顺序在项目锁内固定：目录（不存在才建）→ 公共模块（不存在新建 / 字节相同复用 / 字节不同或不是普通文件 → `common_module_conflict`，**什么都不写**）→ 脚本 → `discover.register` →
锁外统一刷新 → 提交后 safe 渲染 → `figureverify.data_matches_expected`。提交前 L1 已经判过一遍公共模块与目录状态（冲突则任务 `failed`、零写入），锁内再判一遍防竞态。登记失败：删掉刚建的脚本；公共模块与目录若是**本次新建**
且字节未被动过也一并撤回，复用的不删。数据路径一律 `contained_path`，`tavotto_figures` 是链接则拒绝（`figures_dir_unusable`）。

**写不进数据文件夹**：建目录 / 写公共模块 / 写脚本时的 `OSError` 里，权限不够与只读文件系统（`EACCES` / `EPERM` / `EROFS`，含 `PermissionError`）→ `task.error = data_folder_not_writable`，磁盘满（`ENOSPC` / `EDQUOT`）→ `disk_full`（`ai_data_task.write_failure`；文案 `ai:dataFigure.reason.<码>` 中英两份）。其余 `OSError` 不猜，仍是 `executor_error:<类型名>`。事务沿用上一段：脚本写到一半失败时 `create_script` 已删掉半截文件，随后撤回本次新建的公共模块与目录，所以**公共模块与脚本要么都在要么都不在**；复用的公共模块、别人的文件不碰。错误详情只带 errno 名，响应里没有路径；成功路径的行为不变。HTTP 仍是 200（与其它落盘失败同口径，结局在 `task.outcome = "failed"`），前端不必再靠项目的 `writable === false` 猜。

**数值列里夹着少量文字**（`<0.1`、`n/a`、`12.5*`；2026-11-12 用户拍板：不许静默只画数值行，要先问）：被这次画图用到的数值列里，非数字的非空格子 > 0 且占比 ≤ 20%、数值格子 ≥ 3 个（`numeric_like`）时，propose 返回 `{kind:"ask", question_code:"mixed_cells", columns:[{column, non_numeric, rows, preview, more, options}]}`，**不出图**。`preview` 最多 5 行：文件行号（表头第 1 行；CSV 的空行占行号，XLSX 是表内行号）、格子原文（截 40 字）、同行其它用到的列的值、选「取数字」后会得到的值（取不出 = null）；多个用到的列一次问完。三个选项：`skip`（忽略：该格当缺失，不画、不计 n，折线在那里断开，同空格）、`extract`（取第一个数：`12.5*`→12.5、`<0.5`→0.5、`3.2 mg`→3.2，取不出的忽略）、`describe`（`free_text`，前端显示输入框）。回答写进 `answers.cells`：`{列名: {"mode": "skip"} | {"mode": "extract"} | {"mode": "map", "map": {原文: 数 | null}, "rest": "skip" | "extract"}}`，声明式、不含代码；`describe` 本身不可执行（要先由助手译成 `map`，模型那一段在下一个 PR），只带说明文字的请求回 409 `propose_cells_need_rule`；规则校验（键 ≤ 50、值有限数或 null、键必须真的在该列文字格里、未知 mode / 多余字段 / 列不是用到的夹文字数值列）失败回 400 `propose_cells_invalid`，`params.reason` 是拒绝码、`params.key` 点名哪一项。规则进配方（`FigureRecipe.cells`，不写时 `to_dict` 与旧版逐字相同）：生成的脚本读表后调用运行时函数 `apply_cells(header, rows, CELLS)` 套规则（只改内存副本，用户文件一个字节不动），图下方说明写清做了什么与各几行（英文，如 `value: number taken from 1 text cell, 1 non-numeric cell ignored` / `ND = 0`），父进程的期望指纹、取值类规则（每组 n）、`unplotted_rows`、提交结果里的 `cells` 计数都用**同一份** `ai_data_figure.apply_cells` 源码，所以数据核对按处理后的数据算，而且用户已明确决定的格子不再是 `partial` 的理由（只剩横轴缺值的行仍报告）。没有规则的配方里这样的列仍是 `column_type_mismatch`（`eligible` 结构资格放宽，`validate_recipe` 不放宽）。超过阈值的列不当数值列，整表没有可用列才是 `nothing`（`value_column_mixed`）。幂等键 = (项目, 请求号, 请求内容摘要)：同一请求号换了处理方式必须重新出图。公共模块多了 `apply_cells`，其内容哈希（文件名 `tavotto_plot_<8 位>`）因此变化；老脚本继续 import 它们当时的那一版，新旧并存。提交后的渲染与核对是对**原件**（脚本读 `../<数据>`）做的，不沿用候选副本的结论。

结局口径（沿用 v1 并扩展）：全部可核层对上 → `completed` + `data_check: "verified"`；有行画不出（横轴空 / 非数）→ `partial` 并逐行报告；指纹对不上 → `failed` + `data_check: "mismatch"` + `can_delete_script`（脚本已落盘，由用户决定）；
**没有任何可核层（只有箱 / 小提琴 / 误差线）→ `data.verifiable` 记 unknown（`data_not_verifiable`），`data_check: "unverifiable"`，结局最高 `partial`，绝不写成 verified**。`ai_tasks.run_task` 只为「确定性执行器只新建文件」放行写入的规则原样保持，没有放宽。

**端点**（都在 `ai.taf.enabled` 后面（现为 `ai.data_figure.enabled`，见文末 2026-12-01 修订），关着 404 `taf_disabled`；都过会话认证 guard；项目指名不存在 409；路径只经 `normalize_rel`（字符串层，反斜杠 / 盘符 / `..` 拒绝）与 `projectenv.contained_path`）：
`POST /api/ai/data-figure/propose`（`{folder?, table?, sheet?, hint?, answers?, client_request_id?}` → `ask` / `candidates` / `nothing` 三选一）、`GET /api/ai/data-figure/thumbnail/<session>/<id>`（只读缓存里我们自己写的 PNG，
id 是服务端登记的不透明串）、`POST /api/ai/data-figure/commit`（`{session, id, client_request_id?}`）、`POST /api/ai/data-figure/discard`（放弃会话，幂等）；`/api/ai/data-files` 扩到
`.csv / .tsv / .tab / .xlsx`，XLSX 带 `sheets: [{name, hidden}]`。旧的 `POST /api/ai/data-figure`（v1）不变。遥测不新增事件（本 PR 不改 `CONSENT_VERSION`）。

## 修订（2026-11-16）：文字先到的懒渲染、不再提问（`propose(render="lazy")` / `ensure_thumbnail`）

前端改成「点一个数据文件，立刻出现候选画法的名字和说明，缩略图一张张补上；不再有选择题和弹窗，一律先按默认画出来，右侧面板显示横轴 / 纵轴 / 分组用了哪一列并允许改」。上面那条流水的**判据一字不动**（配方校验、模板出码、指纹对拍、候选目录隔离、写入根绊线、提交只新建），只换了「什么时候画」与「问题怎么处理」；旧请求（不带 `render`）行为与响应逐字不变。

* **请求** `POST /api/ai/data-figure/propose` 增加可选 `render: "lazy"`（别的值 400 `propose_input_invalid`）。懒模式**永不返回 `ask`**：选表 = 发现遍历的第一张；列角色的问题用各自的「不确定」默认（y = 最后一个数值列、横轴 / 分组 / 重复测量同前）；夹着文字格的数值列 = 不画那几行（`skip`）；表头行 = 读表猜的那一行。每个替用户做的决定都写进响应：`defaults: [{question_code, answer?}]`、`mixed_cells: [{column, non_numeric, rows, mode:"skip"}]`、`header_row`（文本表；XLSX 为 null）、`table` / `sheet`。用户在面板上改了就重新出：列角色用**既有的** `answers.y / x / group`（列名；新增值 `none` = 不要有序横轴 / 不要分组）、文字格用既有的 `answers.cells`、表头行用既有的 `header_rows`——没有另造一套参数。`render` 进幂等摘要。
* **响应的 `roles`**（懒模式在 `candidates` 与 `nothing` 里都有）：`{x, y: [..], group, facet, unit, options: {x: [..], y: [..], group: [..]}}`，`options` 是每个角色此刻可换成的列，供下拉。列角色只有一处定义（`_resolve_roles`），`options` 由它出，不在 propose 里另算。
* **缩略图懒渲染**：懒模式只写脚本与公共模块（毫秒级），不渲染；每项 `thumbnail_status: "pending"`（旧模式一律 `"ready"`）。渲染在 `GET .../thumbnail/<session>/<id>` 时做：该项没画就画并等它画完再回图（200）；**同一项并发取图只画一次**（项上的锁），画好的不重画；全进程同时在画的缩略图受 `MAX_PARALLEL = 2` 限（与旧模式同一上限，池的存活 worker 数有上限，再多会互相回收），先到先画，前端先取推荐那张。画不出（渲染失败 / 超时 / 缩略图取不到 / 被绊线拦下 / 指纹对不上）→ **422 `propose_thumbnail_failed`**，`params.reason` 是 `DROP_REASONS` 里的码，结果记在项上、不重画；唯一的重试：`candidate_render_failed`（池在内存吃紧时回收刚起的 worker 也落在这个码里，可能是瞬时的）自动再画一次。「渲染失败的备选不进列表」的保证在懒模式下落成两条：该项取图 422、**提交该项 404 `propose_candidate_unknown`**（失败的不许落盘）。列表顺序稳定（推荐标记永远在第一项），推荐落在失败项上时由前端把推荐挪给下一张可用的。模板不认的配方（`candidate_template_unsupported`）仍在 `dropped`，不进列表。

**横轴列夹着少量文字格（2026-11-17）**：有序横轴与纵轴同一套规则——`numeric_like`（非数字占比 ≤ 20%、数值格 ≥ 3）的列也能进横轴候选（`_resolve_roles` 的 `xs`、`roles.options.x`）；用了就和 y 列一样进 `mixed_cells`（懒模式默认 `skip`，`answers.cells` 的 `extract` / `map` 同样生效），规则进配方并随脚本读表套用；被跳过的行计入 `unplotted`（取数字部分取出了数的行不算），统计在 `cells`。文字占多数的列仍不进横轴候选。没有混文字格的表输出逐字不变。

## 修订（2026-11-17，用户决定）：图里不写脚注

生成的图（缩略图与提交后的正式脚本）里**不写任何自动加的脚注**：没画的行（`day: 2 non-numeric cells ignored`）、汇总定义（`mean ± SD`、`bars: … error bars: …`）、画法规则（分箱 / 带宽 / 箱线须 / `dash-dot line: least-squares fit (descriptive)` / 整系列水平线）、样本数（`n = …`、`n per group in tick labels`）一概不进图。画法本身不变（拟合线照画、汇总层照画），图幅也不再为脚注留白——收尾只剩 `fig.tight_layout()`。这些信息改由响应字段（`unplotted`、`mixed_cells`、`cells`、`coverage`）给前端，界面右栏展示；各格 n 不同时 n 仍在刻度标签里（坐标轴文字，不是脚注）。

实现：`ai_data_template._footer` 不再出说明；只给脚注用的运行时函数（`n_note` / `n_phrase` / `trend_point_counts` / `trend_series_counts`）从公共模块删掉，公共模块文件名哈希由 `3c540192` 变为 `86dcfebb`（`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME` 同步）；`apply_cells` 的返回值不变（说明列表脚本里不再使用）。期望指纹只核数据、不含脚注，不变。已生成的老脚本带着自己的公共模块与脚注，不受影响。看护：`tests/test_ai_data_template.py::test_generated_scripts_write_no_footnote_of_any_kind` 与各形状用例的 `texts == []`。

## 修订（2026-11-18）：认 GROMACS / Grace 的 `.xvg`（`ai_data_figure.xvg_text` / `xvg_label`）

**为什么**：分子动力学的 `gmx energy` / `gmx rms` / `gmx gyrate` … 全是 `.xvg`——`#` 开头是注释、`@` 开头是 Grace 指令、数据是空白分隔的数值列，**没有表头行**，列名写在指令里。用户要把它们直接拖进数据出图。

**做法：把 xvg 改写成「带表头行的制表符文本」，再走同一条读表流水。** `read_text_table` 对 `.xvg`（`XVG_SUFFIXES`，进 `TABLE_SUFFIXES`，所以发现遍历、数据概览、`/api/ai/data-files?formats=all`、propose、提交都认）解码之后先调 `xvg_text`，其余（嗅探、`table_from_text`、摘要、行号、编码、`header_rows` 覆盖）一字不动。`xvg_text` 输出**行数与原文一致**，所以物理行号照旧：

* **只读第一个数据集**。数据集在一行 `&` 处、或数据开始之后再出现 `@target` / `@type`（Grace 的新数据集指令）处结束，其后的行一律清空。**不把多个数据集当成多张表**：「表」在整条链路里是 `(path, sheet)`，多数据集要新造一种 sheet 标识并让配方 / 脚本 / 提交都认，不便宜；需要时用户可以先用 `gmx` 或脚本拆开。多条曲线（`gmx energy` 选了多项）本来就是一个数据集里的多列，不受影响。
* `#` 注释行与 `@` 指令行读完即清空（留着的话，列数碰巧与数据列数相同的注释会被嗅探当成表头）；这意味着 xvg 在数据概览里没有「表头前的说明行」。数据行按空白切开、用制表符连。
* **列名**：`@ xaxis label "…"` → 第 1 列；`@ s0 legend "…"`、`@ s1 legend "…"` … → 第 2、3 … 列；**只有两列**（x + 一条 y）且没有 `s0 legend` 时用 `@ yaxis label`；缺的列叫 `col<N>`（N 从 1 数）；一个名字都没有就**不写表头行**，交给既有的「没有表头」流程（猜第一行当表头、状态 `unsure`、用户点一下确认）。表头写在第一条数据行的**前一行**（原来那一行指令 / 注释被它替换）；数据从第 1 行起就没有地方放，同样不写表头。重名列沿用既有规则（`data_header_invalid`，不另起一套去重）。
* **Grace 标签清洗**（`xvg_label`，保守；规则逐条有用例）：去掉上 / 下标与回正常的标记 `\S` `\s` `\N` 和字体切换 `\f{…}`，**文字留着**（`nm\S2\N` → `nm2`，`H\s2\NO` → `H2O`）；`\x` 加一个字母按 Symbol 字体换成希腊字母（`\xl\f{}` → `λ`，`\xD\f{}` → `Δ`，小写 a b c d e f g h i k l m n o p q r s t u w x y z → α β χ δ ε φ γ η ι κ λ μ ν ο π θ ρ σ τ υ ω ξ ψ ζ，大写 D F G L P Q S U W X Y → Δ Φ Γ Λ Π Θ Σ Υ Ω Ξ Ψ）；认不出的（`\q`、`\x` 后不是字母）**原样保留**；空白折叠。只认文件里的单个反斜杠写法（`\S`），不猜双反斜杠。
* 读不了的稳定码都是既有的：空文件 `data_empty`、只有注释 / 指令 `data_not_table`、数据行列数不齐 `data_ragged`、含 NUL `data_binary`、重名列 `data_header_invalid`。

**同源**：`xvg_text` / `xvg_label` 是运行时函数，进 `RUNTIME_FUNCTIONS`、被内嵌进公共模块（与合画的 `merge_tables` / `group_key` 一起，公共模块哈希由 `86dcfebb` 变为 `8dccb037`（`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME` 同步）；已生成的老脚本继续 import 它们当时的那一版）。生成的 xvg 脚本读表是 `table_from_text(xvg_text(DATA.read_bytes().decode('utf-8-sig')), '\t', <表头行>)[:2]`（编码非 UTF-8 时 codec 照旧写字面量），父进程读出来的是同一张表；其它格式的脚本除公共模块名外逐字不变。原文件只读。
## 修订（2026-11-18）：合画——几份列名相同的数据画进同一张图，每份文件是一组（`ai_data_merge.py`）

**动机**：重复实验常按条件各存一份文件（`ctrl.csv` / `drugA.csv` / `drugB.csv`，列名一样），用户要的是「这几份画进同一张图、一份一组」。不改配方的闭集，也不让用户先去手工合表：**只在内存里把几份拼成一张逻辑表**，再走原来的出备选流水。

**合同**（`POST /api/ai/data-figure/propose`；功能仍在 `ai.taf.enabled` 后面；单份请求的请求、响应、生成的脚本逐字不变——公共模块文件名里的哈希除外，见下「公共模块」）：

* 请求：把 `table` 换成 `tables: [{path, sheet?}]`，**2 到 8 份**（`path` 与 `table` 同口径：相对所选 `folder` 的 POSIX 路径；`sheet` 只对 XLSX）。`table` 与 `tables` 同时给 → 400 `propose_input_invalid`（都不给 = 原来的文件夹流程）；不是列表、不足 2 份、项形状不对、同一份（同文件同工作表）给了两次 → 400 `propose_input_invalid`；超过 8 份 → 400 `tables_limit_exceeded`（`params.max`）。其余字段（`render` / `answers` / `header_rows` / `hint` / `client_request_id`）同单份；`header_rows` 的键是各份的路径，**每份各管各的**。
* **上限取 8 的理由**：合成的文件列做颜色分组，配方里颜色分组上限是 `MAX_GROUP_LEVELS = 8`；实测 9 份起趋势 / 关系 / ECDF 的备选全部 `group_limit_exceeded` 被剔除，只剩分组比较。恰好 8 份时四个备选一个都不丢。
* **逐份读**：每份各按单份读法（`inspect_data_source(v2=True)`：编码 / 分隔符 / 表头行 / 单位行 / 千分位 / XLSX 工作表）。某份不是所选文件夹里发现遍历认得的表 → 200 `{kind:"nothing", reasons:["table_not_found"]}`（与单份指名一张不存在的表同形）；读不了 / 没认准表头 / 路径出界沿用单份对应的 400 稳定码。各份**列名集合与顺序**必须一致，否则 400 `tables_columns_differ`（`params.index` = 第一个与第一份不同的下标）。合计字节（同一个工作簿的几张表只算一次）超 `MAX_TOTAL_BYTES`（4 × 5 MiB = 20 MiB）→ 沿用 400 `data_too_large`（前端现有文案写「超过 5 MB」，对合计超限不准确：已知问题，本改动不动已上线的单份文案）；拼后行数 / 列数超限沿用 `data_too_long` / `data_too_wide`。
* **拼表**（**一份实现**：运行时函数 `ai_data_template.merge_tables`，脚本与父进程调同一个；拼好的摘要仍由 `adf._summarize` 判，没有第二套分类器）：按给定顺序逐份拼行，**表头末尾**加一列合成的分组列。列名 `file`，与现有列重名（不区分大小写）加数字后缀 `file_2` …（字母后缀会被当成单位后缀、`_id` 会被当成编号列）。值 = 文件标签：文件名去扩展名；同名时依次带上工作表名（同一工作簿的几张表：`book (Sheet1)`）、父文件夹（逐级往上，`exp1/data`）、完整文件名（`a.csv` / `a.tsv`），最后兜底 `#2`；标签是数 / 日期 / `nan`（`1.csv`、`2025-01-03.csv`）会让这一列不再是「分组」，这时整批改用完整文件名。**唯一性判据与分组键同源**：分组键是运行时函数 `group_key`（`cell.strip()`，区分大小写、不规范化——各族的 `*_data` 与摘要的取值集合都是这个写法），标签分配再收紧成 `unique_key`（`group_key` + NFC + 不区分大小写），每一级候选都与**全部**已定标签比较；最后的兜底 ` #n` 从 2 递增到与全部已占用标签（含别的文件本来的标签）都不撞为止（反例：`a.csv` / `A.csv` / `A.csv #2.csv`）。**硬保险**：`merge_tables`（脚本与父进程同一个函数）发现两个标签的分组键相同就 `ValueError`，父进程 `build()` 在拼好之后再按分组键数一遍、组数必须等于文件数，否则 400 `tables_labels_collide`（内部保险，正常到不了；绝不静默把不同文件并成一组）。
* **分组角色默认是这一列**：用户没在 `answers.group` 里指定时 `picks.group = 合成列`（用户换列或写 `none` 就用他的；这一列成不了分组——如每份只有一行——按原规则）。懒模式下，若原本要问「按哪一列分组」（文件里还有别的分组列），`defaults` 里记 `{question_code:"pick_group", answer:{group:<合成列>}}`；`roles.group` 即此列。
* **响应**与单份同形，另加：`sources: [{path, sheet, label, header_row, units_row}]`（`path` 与请求一致，`sheet` 是实际用的工作表，`header_row` 是文本表格实际用的表头物理行号）、`group_column`（合成列名）。`items[].values.table` = 第一份的 `path`；懒模式响应的 `table` 同。没画的行（`unplotted` 与提交结果里的 `rows`）与「夹着文字格」预览里的行号是**那一份自己的文件行号**，条目多一个 `file`（该份标签）；单份没有这个键。
* **夹着文字格的规则**在拼好之后套（`apply_cells` 逐格独立，等于各份各自套再拼；类型与 `numeric_like` 按拼好的表判）；单位行、用户指定的表头行都是「各份各自按单份规则处理后再拼」。
* **文件里原本就有分组列时**（颜色已经给了合成列）。按「在每个文件内有几个取值」分两类（`ai_data_merge.classify_groups`，不含合成列与编号列）：① **每个文件内最多一个取值**（与「文件」是同一件事）→ **忽略**：从分组列里去掉（不当颜色 / 分面 / 比较的横轴、也不在 `roles.options.group` 里），拆小图只会把每个文件重复一遍；② **某个文件内有多个取值** → 候选里**同时给两种**：现状的（按文件上色、再按那一列分面 / 比较）与**只按文件比较**的（把那一列当不存在重新出一遍备选，同一套校验与排序）。排序不改：现状的在前，推荐仍是它的第一张（沿用既有打分），每张后面紧跟它只按文件比较的那张；两种画法画出来一样的（配方除 `why` 外相同，如散点只用一个分组）只留一张、不加标记；只有「只按文件」才画得出的排在最后。这种响应里每个 `items[]` 多一个 `variant`：`{"kind":"split","column":列名}` / `{"kind":"by_file"}` / `null`（没有成对的另一张）；标题与说明仍是既有的 `title_code` / `why_code`（两张同码），前端在标题旁用 `ai:dataFigureV2.variant.split|by_file`（「按「{{column}}」再分开」/「只按文件比较」，两种语言）区分。用户在右栏指定了分组列（`answers.group`）时不成对。候选总数因此最多 8 个；单份响应与没有这种列的合画响应没有 `variant` 键。
* **缩略图 / 提交端点不变**（按 session）。候选目录里同一会话放这几份的字节副本（布局 = 落点相对路径；同一工作簿只复制一次），磁盘上界按 `MAX_TOTAL_BYTES` 算；`MAX_SESSIONS`、TTL、放弃即删不变。

**脚本与落点**：落在这几份的**最近公共父文件夹**（相对所选 `folder`、仍在项目内）下的 `tavotto_figures/`——几份在同一文件夹就是那个文件夹，不在同一文件夹就是它们共同的祖先（可能是 `folder` 本身）；这与单份不同（单份永远是所选 `folder` 下），因为合画的数据是用户逐份点选出来的、没有「所选文件夹」这个整体。名字 = `<文件名公共前缀>_<纵轴列名>_by_file`（`ai_data_merge.merged_stem`，**提交时按所选备选的配方定**：growth_control / growth_drugA / growth_drugB + `tumor_volume` → `growth_tumor_volume_by_file.py`）：公共前缀取各文件名（去扩展名）的最长公共前缀，按词边界截断（前缀以 `_` `-` 空格结尾，或与各文件名下一个字符是字母 / 数字的交界；切断了一个词 / 一串数字就先去尾部数字、再退到最后一个分隔符）、去掉尾部分隔符；没有或短于 3 个字符就用第一份的 stem；纵轴列名与前缀都按 `[A-Za-z0-9_-]` 安全化（与 `stem_for` 同一条字符规则），纵轴最多 40 字符、总长不超过 80；重名走现有的 `_2` 递增。**留给模型的接缝**：`ai_data_merge.STEM_SUGGESTER`（`(paths, y) -> str | None`）——以后接模型时由它建议名字，建议不合格 / 抛异常 / None 一律退回规则名；现在不接。脚本顶部 `DATAS = [Path(__file__).resolve().parent / '../<相对落点的路径>', …]`、`SHEETS`、`LABELS`、`FILE_COLUMN`，`main()` 里 `tp.merge_tables([每份各自的读表表达式…], LABELS, FILE_COLUMN)`——每份的读法（分隔符 / 表头行 / 单位行 / 编码 codec / 工作表）与单份脚本里同一个 `_reader_expr`，脚本不探测。只**新建**：脚本与公共模块都经 `scriptlock.create_script`；原件一字节不动。来源注释的 `generator` 是 `data_to_figure/v2-merge`，`parse_source_comment` 只认 `data_to_figure/v2`，所以合画脚本不会被数据概览当成「来自某一份数据」（不放宽严格解析器）。

**提交**：`Selection` 多一个 `merge`（各份、合成列、落点）；`prepare_v2` 对落点下每份各自钉在项目内（`contained_path`）、sha256 必须还是出备选时那一份（任何一份变了 → 409 `propose_data_changed`，什么都不写），再用同一组标签与列名重新拼；期望指纹与 `unplotted_rows` / `cell_stats` 用拼好的摘要（与脚本同源）。任务契约 `input_refs` 每份一条 `data_file`（1 到 8 条；单份仍 1 条），`plan` 与提交前 `project.data` 对每份各核一遍 sha256。

**公共模块**：`merge_tables` 进 `RUNTIME_FUNCTIONS`，内容哈希由 `86dcfebb` 变为 `642ce634`（`merge_tables` 与 `group_key`；`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME` 同步）；已生成的老脚本继续 import 它们当时的那一版。单份脚本在改动前后逐字比对（从 origin/main 的源码树与本改动各生成一遍）：82 个（四族的备选 × CSV / TSV / XLSX / GB18030 / UTF-16LE × 多种列角色）与 16 个（`skip` / `extract` 两种夹文字格规则）全部只差 `tavotto_plot_<8 位>` 这个名字（XLSX 的来源注释里的 `sha256` 因测试夹具每次生成的 zip 时间戳不同，比对前已归一）；单位行没有进这批逐字比对（夹具没被嗅探成单位行），由 `test_ai_data_propose.py` 里切单位行的提交用例与 `test_ai_data_text_tables.py` 看护。

**错误码**：新增 `tables_columns_differ`、`tables_labels_collide`、`tables_limit_exceeded`（份数超限不叫 `tables_too_many`：`_many` 是 i18next 的复数后缀，`scripts/i18n-check.mjs` 会把 `errors:backend.tables_too_many` 当成 `tables_too` 的复数形态而拒绝；`ai_data_propose.ERROR_CODES`、`test_error_codes.py`、前端 `errors.json` 两种语言）。**没做**：合画脚本在脚本清单里不显示「来自哪份数据」；`generated_from` 对它返回 None。

## 修订（2026-11-18）：提交的请求号在耗时步骤之前先占位（`app._COMMIT_INFLIGHT`）

**窗口**：`/api/ai/data-figure/commit` 原先先取会话、`ensure_thumbnail`、`prepare_v2`，到 `run_task` 才把请求号登记进任务台账（ADR 0132 的 `engine_ai.find_request` 查的就是它）。客户端在 prepare 期间断线、放弃会话后用**同一请求号**重试：`find_request` 还查不到 → 去取会话 → `propose_session_expired`，客户端据此认为「什么都没写过」而换号重画；但原 handler 还在 prepare，随后照样写出脚本——两份。

**做法**：handler 校验完参数、**在任何可能耗时的步骤之前**，对 `(项目, 请求号)` 在进程内的在途表（带锁的集合）做原子占位。同一请求号的第二个请求进来发现在途，**不取会话、不 prepare**，回与「任务未完成」同形的响应：200 `{task: {task_id: null, outcome: null, final: false, deduped: true}}`（前端对这种响应本来就保留请求号并轮询）。占位在 `finally` 里清——成功登记 / 失败（`DataSourceError` 等 4xx）/ 未处理异常（500）都清，所以不存在「永远在途」；清了之后同一请求号再来：任务已登记 → `find_request` 去重回最终结果（`deduped: true`，带既有脚本）；没登记（原请求在登记前就失败了）→ 一次确定的新提交（会话还在就完成，不在就 `propose_session_expired`，此时原 handler 已结束、确实什么都没写）。不同请求号、不同项目互不影响；不带请求号的提交不占位（行为不变）。

**进程重启**：占位只在内存里，随进程消失；此时原 handler 的线程也没了、不会再写，同一请求号重来要么 `find_request` 查到已登记的任务（照旧去重），要么是一次全新的提交——没有重复写入的路径。

**没改**：v1 `POST /api/ai/data-figure`（`prepare` 先于 `run_task` 登记，同样有「两个 handler 同时 prepare」的窗口，但它没有候选会话，不会走到「会话已放弃 → 过期 → 换号重画」那条把重复变成必然的路径）与改图提交（ADR 0132）只在这里说明，不改。看护：`tests/test_ai_data_commit_inflight.py`（在 `prepare_v2` 上打桩卡住第一个请求：同号重试得到未完成、第二个请求不碰会话、放行后只有一份脚本、第三次查询得到最终结果；prepare 抛 `DataSourceError` / 未处理异常都清占位、同号再来得到确定答案；不同请求号不互相阻塞）。

## 文本表格：`.txt` / `.dat` / 嗅探 / 表头行覆盖 / 千分位（`ai_data_figure.read_text_table`）

第一版只做文本格式（`.mat` / `.npy` / HDF5 等二进制以后再说；`.xlsx` 读法不动）。整件事在 `ai.taf.enabled` 后面；v1（`inspect_data_source` 默认分支、v1 模板的 `_cell`）**逐字不变**——新读法只在 `v2=True` 时启用。

**读法 = `(分隔符, 表头物理行号)`，只有一份解析实现。** 分隔符 `,` / `\t` / `;` / `ws`（连续空白）；行号是 1 起的**物理行**（与给用户看的原文预览同一口径，说明行与空行都占号）。解析（`delimited_records` / `resolve_header` / `table_from_text`）是运行时函数：父进程算摘要与期望指纹、生成的脚本里的 `read_delimited(DATA, 分隔符[, 表头行])` 调用**同一份源码**（`inspect.getsource` 进公共模块）；嗅探（`_detect`）只在父进程，读法以字面量写进脚本，脚本不嗅探。干净的 CSV / TSV 读法仍是 `read_delimited(DATA, ',')`，与此前生成的脚本逐字相同（公共模块多了函数，哈希随之换名，新旧并存）。表头行显式时：它之前的行不读；表头首格的 `#` 标记去掉；`ws` 切出的列数对不上数据时改按「两个以上空白」切（`Time (s)   Voltage (V)`）；表头之后以 `#` 开头**且列数与表头不同**的行是注释、丢掉（列数相同的 `#` 行是数据）。

**嗅探规则**：`.csv` / `.tsv` / `.tab` 先只试自己的分隔符（干净老文件不变），读不成才试别的（分号 CSV）；`.txt` / `.dat` / `.asc` 四种都试。数据块 = 文件末尾连续列数一致（≥ 2 列、≥ 2 条记录）的一段；块大者胜，相同则「像数」的格子占比高者胜（欧式小数 `1,5` 也算像数，仅用于挑分隔符），再相同按 制表 / 分号 / 逗号 / 空白。`.txt` 等必须有数值列（README、清单不是表）。嗅探只看开头 256 KiB（解码后的文本）；编码判定看整份文件；整份文件仍按 `MAX_BYTES`（5 MiB）/ `MAX_ROWS` / `MAX_COLUMNS` 读。表头：块里第一条「数值列有数」的记录之前的记录是候选；1 条 = 认得准，≥ 2 条（标题 + 列名、列名 + 单位）= 猜第一条像名字的、没认准；0 条时看块外紧挨着的 `#` 行或带空格的列名行，都没有 = 没有表头、猜第一行、没认准。猜的表头读出来列名为空 / 重复也是「没认准」（不是读不了），用户点另一行即可。

**表头选择与单位行（2026-11-17 修订）**。表头候选 ≥ 2 条时，取**最后一条**像名字的（紧挨单位行 / 数据），不再取第一条——仪器导出常有等宽的说明行（`operator: lab`）排在列名前面。表头记录的**下一条**若正好是第一条数据行之前的最后一条、且整行都是裸写的单位（`nm  a.u.`，`UNITS` 键或 `_UNITS_ROW_EXTRA`，没有一格像数、不带括号）就是**单位行**：读表时切掉，既不当数据也不当第二个表头。括号包着的（`(a) (b)`）仍交给用户在两行里点，不自动切。读法多一项 `units_row`（`TextLayout.units` → `DataSummary.units_row` → 脚本里 `read_delimited(DATA, 'ws', 3, True)`）：**只在读的就是嗅探认出的那一行表头时才切**（用户用 `header_rows` 另指一行 = 读法由他定，不切）；没有单位行的文件，读法与生成的脚本逐字不变。切掉后数据行的物理行号不变、被切的行不计入非数字格。`table_from_text` / `read_delimited` 是内嵌进公共模块的运行时函数，加参数使公共模块文件名哈希由 `1d525a3a` 变为 `3c540192`（`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME` 同步）；已生成的老脚本带着自己的公共模块副本，不受影响。单位文字暂不用于标注坐标轴。

**畸形行规则**（表头定下之后，数据区里列数不符的行一律拒绝，`data_ragged`，不丢表头和前面的观测、不把后缀当成新表）：数据块 = 文件末尾连续等宽的一段；块**之前**还有等宽的非注释记录就说明块不是整张表（第一行数据 / 中间 / 开头有一行畸形），整份文件报 `data_ragged`；块之前只有列数不同的行 = 仪器导出的说明行，正常。**尾部**：空行忽略、`#` 开头的行忽略（注释 / footer）；其它列数不符的尾行（如 `Total rows 3`）一律算畸形，不静默丢弃——分不清 footer 与坏行，宁可让用户看见。带引号的字段按 `csv` 规则算一个格子，引号里的逗号不是列。畸形文件的 `table` 仍是 `unreadable` + `data_ragged`，但带 `header_row`（猜的表头行）与 `preview`，用户点对表头行后按 `header_rows` 读；指定行**之后**的畸形行同样拒绝，指定行之前的说明行不管列数。已知代价：与表头等宽、但被列数不同的行隔开的说明行（如 `Temperature,25` 后面隔着一行三列说明再接表）会被当成畸形，要用户指定表头行。

**状态与接口**。`read_text_table(path, header_row=None) -> TextTable`（**不抛**）：`status` 三选一 `ok` 认得准 / `unsure` 没认准 / `unreadable` 读不了（稳定码：`data_binary`（NUL 或控制字符 ≥ 2%）、`data_decode_error`（不是 UTF-8 / 有 BOM 的 UTF-16 / GB18030，或解出来不合理）、`data_not_table`（没有成列的数据）、`data_empty`、`data_too_large`、`data_too_long`、`data_too_wide`、`data_ragged`、`data_header_row_invalid`…）。`GET /api/ai/data-files?formats=all` 给每个文本文件加 `table: {status, code, delimiter: comma|tab|semicolon|space, header_row, columns, rows, preview}`；默认（只列 CSV）的响应**不变**、没有该字段。`preview: [{line, text}]` 只在 `unsure` 时有：前 30 行（猜的行更靠后则多给到它后 5 行），最多 100 行、每行最多 200 字符、控制字符换空格（表里的文字不可信，只显示）。最多读 100 个文件、合计 64 MiB，超出的 `table` 是 `null`（不是「读不了」）。`.txt` 等散文（`data_not_table`）不进 `profile_folder` 的 `skipped`。

**表头行覆盖**。`POST /api/ai/data-figure/propose` 新增 `header_rows: {表路径（相对 folder，同 table）: 物理行号}`：形状校验（≤ 64 项、整数、不收布尔）后只与遍历结果（`discover.walk_files`）**逐字比对**，不拿来拼路径；`profile_folder` / `with_explicit_table` / `_table_for_values` 都按它读，实际用的行号记进 `Session.header_line` → `Selection.header_line`，提交按同一读法重读、不重新嗅探；它进幂等摘要（同请求号不同表头行不会拿到旧答案）。按指定行读不出来（`data_header_row_invalid` / `data_ragged`…）→ 400 + 稳定码。

**千分位**（`parse_cell`，v2 与脚本共用；v1 走 `legacy_parse_cell`）：整格是「首组 1–3 位且不以 0 开头、其后每组恰好 3 位」的逗号分组整数，可带小数——`1,000` → 1000、`-12,345.5` → -12345.5。不认：`1,2` / `0,5` / `12,75`（欧式小数）、`1,000,5` / `1,00` / `1,0000` / `0,123` / `01,000`（乱格式）。纯千分位的整列是数值列，不触发「混了文字」；千分位列里夹 `1,5` 仍是混列、先问用户。`apply_cells` 的「取数字」同规则：`<1,000` → 1000；不是千分位写法的仍取逗号前的数（`1,2` → 1）。已知歧义与防护（2026-11-15 用户定：科研数据被静默读错比多问一次严重）：三位小数的欧式写法（`1,234` = 1.234）与千分位分不开，所以**分号分隔的表里带逗号的格子一律不自动认**——`table_from_text` 给这些格子打 `SemicolonCell` 标记（运行时类，进公共模块），`parse_cell` 对它整格当文字（不按千分位、也不猜成小数），该列于是是「混了文字」（先问用户，走既有的 `mixed_cells`）或「没有数值」（出不了图，`nothing`），绝不静默读成 1000 倍。同一列里出现过不合千分位写法的逗号数（`1,5`）时该列同样是混列、先问，`1,234` 不会被悄悄认成数。逗号 / 制表 / 空白分隔的表维持 `1,000` → 1000。`.csv` 嗅探另加一条：数据块没覆盖全部非注释行时，自己的分隔符要和别的一起比（否则分号 CSV 里带逗号的数会被当成逗号表）。XLSX 的文字格同样认千分位（读法不动）。

**编码**（`ai_data_figure.decode_text`，父进程唯一的解码入口；纯标准库、不探测、不打分）。国内仪器与 Excel「另存为 CSV」常给 GBK，Windows 上的工具常给带 BOM 的 UTF-16，所以认三类，判定顺序**确定且可解释**：
① 看 BOM——`EF BB BF` → `utf-8-bom`，`FF FE` → `utf-16le`，`FE FF` → `utf-16be`（`FF FE 00 00` / `00 00 FE FF` 是 UTF-32，不支持）；② 没有 BOM：**严格**按 UTF-8 解，成功 → `utf-8`（纯 ASCII 也是它）；③ 失败再**严格**按 GB18030 解（覆盖 GBK / GB2312），成功且通过合理性检查 → `gb18030`；④ 都不行 = `data_decode_error`。
合理性检查：GB18030 解出的文字里有私用区 / 未分配 / 代理码位的，多半是别的编码被硬解，同样算读不了。没有 BOM 的 UTF-16 不认（里面的 NUL 字节在无 BOM 时按二进制拒绝，`data_binary`）；有 BOM 的 UTF-16 先解码再查 NUL，文本里真有 NUL 仍是 `data_binary`。
**为什么不加 Big5 / Shift-JIS / Latin-1 / Windows-1252**：Big5 与 Shift-JIS 的字节大多也是合法的 GB18030，谁先谁后都会把一种编码的文字悄悄解成另一种的乱码；Latin-1 什么字节都解得开，不能当兜底。科研数据被静默读错比说「读不了」严重——用户另存为 UTF-8 / GBK 即可（`data_decode_error` 的文案就是这么说的）。已知局限：Big5 / Shift-JIS 文件若恰好是合法 GB18030 且不含私用区码位，仍会被当成 GB18030 解成乱码；这是不探测、不加字典所接受的边界，列名与分组值显示出来用户能看到。
**同源**：编码和分隔符、表头行一样在父进程定下，**以字面量写进脚本，脚本不探测**。摘要 `DataSummary.encoding`、`TextTable.encoding` 记它（`TEXT_ENCODINGS`：`utf-8` / `utf-8-bom` / `utf-16le` / `utf-16be` / `gb18030`；XLSX / v1 是 `None`）。UTF-8 与 UTF-8 BOM 的脚本仍写 `read_delimited(DATA, …)`（`utf-8-sig`），**与此前生成的脚本逐字相同，公共模块没有变，文件名里的哈希不换**。GB18030 / UTF-16 的脚本写 `header, rows = table_from_text(DATA.read_bytes().decode('gb18030'), ',')[:2]`（UTF-16 的 codec 名是 `utf-16`，BOM 决定字节序）：用 `bytes.decode` 而不是 `open(...)`，是为了不经平台换行转换，读出的文本与父进程解码的是同一段字节；`table_from_text` 本来就在公共模块里，所以不必给公共模块加函数。提交时按同一份字节重新解码（编码是字节的纯函数，`data_sha256` 没变就必然同一个编码）。
**上界**：编码判定看整份文件（≤ `MAX_BYTES`），不靠开头一段猜，所以 256 KiB 的嗅探窗口切在多字节字符中间不会造成误判（窗口只用于分隔符与表头嗅探，作用在已解码的文本上）。
**接口**：`GET /api/ai/data-files?formats=all` 的 `table` 与 `GET /api/ai/data-overview` 都带 `encoding`（上面的稳定名；解码之前就读不了的、XLSX 是 `null`），给前端在预览标题旁显示。表里的文字仍是不可信输入：预览的控制字符处理不变。

**没做**：无 BOM 的 UTF-16、UTF-32、Big5 / Shift-JIS / Latin-1 等其它编码、无表头文件自动编列名（`header_row = 0`）、`.mat` / `.npy` / HDF5。

## 数据概览与脚本来源（`ai_data_overview.py`，都只读、都在 `ai.taf.enabled` 后面）

前端数据页要三样 propose 给不了的东西：侧栏里每个工作表的行列数、点开一个文件看的预览（列名 / 类型 / 前几行 / 被跳过的说明行）、没认准时点某一行当「每列的名字」后**立刻**看到按那一行重读的结果（此时用户还没点「开始」，拿不到 propose 的结果）。再加上素材库要分「从数据生成」组、数据页要给画过的表标「已画」，需要知道一张脚本是从哪份数据生成的。本节两件事都**不写任何文件、不调模型、不执行任何代码、不发遥测**。

**`GET /api/ai/data-overview?path=<项目相对路径>[&sheet=<工作表名>][&header_row=<物理行号>]`**。选 GET：纯读、参数全是短标量，与同族的 `/api/ai/data-files` 一致。开关关着 404 `taf_disabled`；过会话认证 guard。返回（所有键恒在，读不到的是 `null` / `[]`）：

* `path`（遍历结果里的规范路径）、`sheet`（XLSX 实际读的工作表名，文本表 null）、`status`（`ok` / `unsure` / `unreadable`，XLSX 没有 `unsure`）、`code`（`unreadable` 时的稳定码）；
* `delimiter`（`comma` / `tab` / `semicolon` / `space`，XLSX null）、`encoding`（文本表实际用的编码，见「文本表格」的编码一段；XLSX / 读不了的 null）、`header_row`（实际用的表头**物理行号**，与 `/api/ai/data-files` 的 `table.header_row` 同口径；XLSX 的表头永远是第一条非空行，null）、`rows`（数据行数，不含表头）、`columns`（列数）、`layout`；
* `fields: [{name, kind, numeric, text, empty, nan, id_like}]`——`kind` 就是 `ColumnSummary.kind`（`numeric` / `date` / `text` / `mixed`），不另造分类；
* `preview_rows: [{line, cells}]`（前 20 行，`line` 是物理行号 / 工作表行号，`cells` 是单元格原文）、`truncated`（是否还有更多行）；
* `lead_lines: [{line, text}]`——表头行**之前**被跳过的说明行（空行不给，最多 20 行）；`raw_lines: [{line, text}]`——`unsure` 时文件开头的原文行（同 `/api/ai/data-files` 的 `preview`），给用户点「哪一行是每列的名字」。

**预览 = 之后出图读到的那张表。** 文本表走 `read_text_table(path, header_row=…)`、XLSX 走 `inspect_data_source(v2=True)`，就是 propose 的 `profile_folder` / `_table_for_values` 用的那两个读表函数；`header_row` 经 `ai_data_propose.parse_header_row`（`parse_header_rows` 也用它，一份判据：1 到 `2 × MAX_ROWS + 1000` 的整数、不收布尔，否则 400 `propose_input_invalid`），XLSX 与 propose 一样不使用它。用例把概览的行列数 / 列名 / 类型 / 表头行 / 前 N 行与 propose 那条链逐项对拍。**「读不了但可以让用户点一行试试」的信号 = `raw_lines` 非空**（不另设布尔）：`read_text_table` 对可以靠指定表头行补救的读不了（仪器说明行触发的 `data_ragged`；用户指定的行读不成表：`data_header_row_invalid` / `data_header_invalid` / 指定行之后仍有畸形行的 `data_ragged`）会带着原文行与猜的 / 用的行号，概览原样带出（同样的上界与控制字符处理），`header_row` 是那个猜的 / 用的行号；真二进制、散文、编码错、空文件、太大等没有补救办法的 `raw_lines` 为空，XLSX 恒为空。用例覆盖 Codex 的仪器例子（无覆盖 → unreadable + `raw_lines` + 猜的行号；`header_row=3` → ok）。读不了**不是** HTTP 错误：200 + `status: "unreadable"` + 稳定码（含 `data_header_row_invalid`：指定的行读不出表，propose 对同一情形给 400 + 同一个码）；请求本身不对才是 400：路径出界 `data_path_outside_project`、文件不在（含链接、隐藏项、剪枝目录、非表格后缀、`~$` 锁文件、目录）`data_not_found`、工作表不存在 `data_sheet_not_found`、参数形状 `propose_input_invalid`。**没有新增错误码**（全是已登记的码）。

**路径**：只经 `normalize_rel`（字符串层）→ `projectenv.contained_path`（realpath 后钉在项目内）→ `discover.walk_files` 遍历项目并与结果**逐字比对**，打开的是遍历结果里的那一项，不拿请求字符串拼路径（与 `with_explicit_table` 同做法）。

**上界**（表里的文字是不可信输入，只显示）：前 20 行、列数 ≤ `MAX_COLUMNS`（64）、每格 ≤ 80 字符、列名 ≤ 200 字符、说明行 ≤ 20 条且每条 ≤ 200 字符、`raw_lines` 沿用 `PREVIEW_*`；单元格 / 列名里的控制字符（含制表符、换行、C1）换成空格，超长截断加 `…`。**XLSX 数值格的预览文字取 15 位有效数字**（与 Excel 显示一致：`0.6840000000000001` → `0.684`）：只对带小数点 / 指数、有效数字 > 15 位的十进制字面量改写，去尾零；绝对值在 [1e-9, 1e15) 用普通小数、更大 / 更小才用科学计数法（`1.5e-12`）；整数、日期、布尔、错误值、位数不多的原样。它只改 `preview_rows` 里给人看的文字，读表、类型判定、资格判定与出图用的数值不变（用例对拍 `inspect_data_source` 原文）；文本表的格子永远是原文。已知局限：读表层不区分「数值格」与「长得像浮点数的文字格」，XLSX 里一个有 16 位以上有效数字的文字格在预览里也会被取整。注意截断只在这个展示里：列名要回传给 propose 时用 propose 自己给的（`ask` 选项里的 `answer`），不要用概览里被截断的名字。

**XLSX 的行列数：放进 `/api/ai/data-files?formats=all` 的 `sheets` 每一项**（`{name, hidden, rows, columns, status, code}`），而不是让前端逐表调概览。理由：侧栏要一次拿齐，逐表调用 = 每个工作表打开一次 zip；列表本来就开一次工作簿。有预算，做法对齐文本表的 `table`：最多 30 个工作簿、合计 32 MiB、每个工作簿前 20 张表（`SHEET_COUNT_MAX`），超出的 `rows` / `columns` / `status` / `code` 是 `null`（= 没读，不是读不了）；读不了的那张表 `status: "unreadable"` + 稳定码。数字与概览端点同一份读法（`_summarize_book` + `parse_cell`），用例互相对拍。这改了 `sheets` 每项的键（原先只有 `name` / `hidden`），只在开关后面的 `formats=all` 里，开关关着响应逐字不变。

**脚本来源 `generated_from`**。v2 生成的脚本头有 `# tavotto-source: <JSON>`（`ai_data_template._source_comment`）。解析与生产在同一个模块（`SOURCE_COMMENT_PREFIX` / `SOURCE_GENERATOR` 两个常量共用，`parse_source_comment` 与 `_source_comment` 互为往返用例）：只看脚本开头 64 行 / 16 KiB；必须是 tokenize 认得的**真注释**（字符串 / docstring 里长得一样的一行不算）、第 0 列起、整行纯 ASCII 且 ≤ 4096 字符；**只认第一条**，它不合格就是没有；JSON 对象的键恰好是 `data` / `sha256` / `recipe` / `generator`，`generator` 必须是 `data_to_figure/v2`，`sha256` 是 64 位小写十六进制，`recipe.sheet` 缺省 / null / 1–255 字符无控制字符，`data` 是 1–1024 字符无 NUL / 反斜杠。格式不对一律当没有；**只外传** `{data, sheet}`，不给配方 JSON、不给哈希。`data` 在注释里是相对脚本目录的（`../sub/a.csv`），`ai_data_overview._data_path` 换算成**项目相对 POSIX 路径**（纯字符串：绝对路径 / 盘符 / 逃出项目 / 非表格后缀都当没有），**不核对数据文件还在不在**。

出口：`GET /api/registry` 的 `all_scripts[]`（素材库 / 脚本库本来就按脚本名 join 它；面板条目带 `script`，前端用它找到来源）。**只在认出来源的条目上加** `generated_from: {data, sheet}`，其余条目一个键都不加。开关关着时整个不读、不加，`/api/registry` 的响应与没有这个功能时**逐字相同**（用例比较开 / 关两份响应去掉该键后相等）。读脚本只读开头 16 KiB、不跟随链接、钉在项目内、最多读 2000 个脚本、基础设施脚本（`tavotto_plot_*`）不读；伪造的注释最坏结果是「某张脚本被标成来自某个项目内的表格路径」，路径只作前端的匹配键、从不被后端打开。

## 前端：首页入口与数据页（第一个前端 PR：一张表的整条链；`web/src/components/datastudio/`、`store/dataFigureStore.ts`）

整件事在 `ai.taf.enabled` 后面（现为 `ai.data_figure.enabled`，见文末 2026-12-01 修订）；**开关关着时首页、左轨与全部文案逐字不变**（`HomeView.taf.test.tsx` 把关着时的 DOM 与合入前主干上取的摘要逐字对拍）。前端只翻译后端的话，不判断、不编造读取进度 / 步骤。

* **开关怎么拿**：后端只有 `GET /api/ai/capabilities` 带 `taf_enabled`，它第一次调用要探测本机编码助手、可能很慢。首页不等它：`tafFlagStore` 先按本机记的上一次（`localStorage`，读写都不假设可用）画，后台问一次，回来不一样才换版；读不到当没变。助手面板已探测过就直接用它的结果。
* **首页**：开关开着时，大拖放卡拆成并排两张入口卡——左「只有数据，还没有图」只做点击（`useProjectEntry` 选一个文件夹，`entry:'folder'` 打开，成功后进数据页；打开期间 `view: 'entering'` 先占住数据页，不闪一帧画布），不收拖入（整页的拖放处理仍只认脚本 / 项目文件夹）；右卡就是原来的拖放 / 选脚本入口。老手版没有叙事句、示例脚本退成灰字链接；新手版同样换成两张卡（否则新用户没有入口）。
* **数据在左栏抽屉里，不是一个独立的页**：点左轨「数据」只开抽屉（`LeftTab` `'data'`，一棵文件树：`/api/ai/data-files?formats=all`，行尾 行数 / 没认准 / 读不了 / 没读；`table: null`、`sheets: null` 与工作表四项全空都是「没读」，不是「读不了」），画布与文档原样不动，没有任何东西盖在画布上。
* **点一个数据文件 = 在画布标签栏开（或复用）一个「临时标签」**（`DraftTabItem`，标题是文件名、斜体、带关闭）。它**不是画布**：不进 `documentStore.openTabs`、不进项目文件 / 导出 / 撤销栈，状态只在 `dataFigureStore`（`draftOpen` / `draftActive`），关掉即没；点真画布标签时它只是退到后台。内容区 `DataDraft` 盖在画布位置上（画布与文档不动，画布快捷键让位），右栏换成 `DataPanel`。点文件那一刻就读表并出候选，没有「开始」按钮；Esc 关临时标签，抽屉里 ↑↓ 换文件、临时标签跟着换。
* **一轮的流程**（`dataFigureStore`）：`propose` 带 `render: "lazy"`，**文字先到**——候选的名字 / 说明 / 推荐、列角色（`roles` + 每个角色可换成的列 `roles.options`）、实际用的表头行（`header_row`）、单位行（`units_row`，数据条里置灰）、非数字格（`mixed_cells`，默认不画）一次回来；懒模式不会返回 `ask`（万一返回，按失败处理，不替用户答）。四张缩略图由 `<img>` 各自取（后端取到才画，画不出 422，该项之后提交 404 `propose_candidate_unknown`）：到了淡入，422 的静默去掉、推荐标记挪给剩下的第一张，全部画不出走「这次没画出来」；图没到的磁贴不可点。右栏的横轴 / 纵轴 / 分组下拉与「N 格不是数字」下拉改任何一项都带着 `answers`（`y` / `x` / `group` 的列名或 `none`、`cells`）重新出候选，下拉不卸载；表头猜错就点原始行视图里对的那一行，带 `header_rows` 重来。后端与前端之间只隔一层 `lib/dataFigureAdapter.ts`。点一张 = 出图：被点的带扫光、其余淡掉，临时标签原地变成正式的图（`projectPreparationStore.open(scriptTarget(script), {run: true})`，即素材库里「打开并运行」那条现有路径，自动进单图快速编辑），画布工具条上方出一枚「用 X 画的 · 换个画法 · 撤销」（只在这一次会话里，`fresh` 不持久化）。
* **结局**：没落盘且项目 `writable === false`（或 `figures_dir_unusable`）是「换个文件夹」，其余「这次没画出来，数据没问题。」+「再试一次」；`mismatch` 留在临时标签里（脚本已落盘；Tavotto 不替用户删文件，写明脚本路径，桌面壳里给「在文件夹中显示」）；`unverifiable` / `unknown` / 缺字段（去重的回应）照样打开图，一句话走浮动通知（绝不写成已核对）；没画出来的行不再通知。`propose_session_expired` / `propose_data_changed` / `propose_candidate_unknown` 静默重新出候选、按 `title_code` 对号再提交一次，对不上就让用户看新的（2026-11-27 收紧：除了画法身份，配方与误差线也要逐项相同——`dataFigureAdapter.sameDrawing`；身份相同但列 / 分组 / 误差换了是另一张图，不自动提交，主图停在这个画法上让用户看过再点）。一次点击一个 `client_request_id`，没收到结果的重试复用它。
* **store 规矩**：项目代际（`clear()` 在 `resetForNewProject` 里调，在飞请求按 `epoch` 作废）、每类请求一个序号、请求带发起那一刻的项目；键是 `tableKey({path, sheet})`（项目相对路径 + 工作表名的结构化键），`data-*` 里不放文件名（诊断轨迹会记 data 属性）。

## 修订（2026-11-18，用户决定）：一次选多份数据、各画一张（前端，`store/dataBatchStore.ts`）

用户定死的：不要勾选框；每份数据只取一种画法；一次出多张图后都进素材库的卡片、**不自动打开任何一张、不自动拼排版**；画完不提示少画行；点「数据」只开抽屉。

* **选法**（`DataList` 的 `multi`；2026-12-11 改，1.0 beta 实测反馈）：⌘ / Ctrl + 点加进 / 移出，Shift + 点选一段（按当前可见的可选行顺序），⌘ / Ctrl + 空格切换，Esc 清掉——**任何时候都能用，不需要先按「多选」，手势也不再自动进入多选态**（手势选完后普通单击 = 清掉选择、照常开那一行）。**能选的行 = 点开能出图的行**：状态是 `table`，或「没认准」（`unsure`，点开照样出备选图；含 xlsx 的工作表行），读不了 / 没读的行 ⌘ / Shift 点没有反应。**Shift 的起点**（`dataBatchStore.anchor`）= 最近一次普通单击 / ⌘ 点的那一行，Shift 点不挪它、画完一批也不清（旧版画完整批会把它清成 null，下一次 Shift 点退化成只选一份）；起点不在可见行里（清单重读、文件夹收起）时依次退到此刻开着的那一行（`dataFigureStore.selected`）、选择里最后加的一份，都没有才当加选（它成为起点，下一次 Shift 点就是一段）。清单整块 `select-none`（Shift + 点不再拉出一片文字选区）。**入口「多选」**（`dataFigureV2.batch.pick`）留给不用快捷键的人：「数据」抽屉标题行右侧、图钉按钮左边（`DrawerHeaderActions` 槽），与图钉同高（28px）的次按钮（`secondary` / `sm`），至少有 2 份能点开出图的表时才出现；点它进入**多选态**（`dataBatchStore.pickMode`），文字换成「取消」（点它退出并清掉选择，Esc 同；整批进行中仍可用）。多选态下**普通单击 / Enter / 空格 = 加选 / 取消、不开临时标签**（读不了 / 没画成的行照旧单击看说明、不动选择）。**整批进行中也能继续选**（2026-12-12，beta 反馈「Shift 有时选不上」）：这一批自己的行（等着 / 在画 / 已画）不响应加选 / 取消（点它 = 开它的临时标签）、也不被 Shift 一段圈进去；别的行 ⌘ / Shift / 多选态单击照常加选并立刻亮成已选，`run()` 用开始时的快照、新点的行等这一批画完；进行中 Esc / 清空只清新点的；画完后新点的行仍选着、不切素材抽屉、浮层回到「已选 N 个」。**一批有没画成之后重新点选 = 新的一次选择**：加选 / Shift 一段会丢掉没画成的「失败」标记与 `stop`（没画成的行仍选着、回到已选卡片，一起再画），被重新点的「已完成」行同样撤掉标记，相位回到「已选」；单击没画成的行仍不清选择（「重试」要用），但它同样成为 Shift 起点。多选态或手势选了几份时，单份流程选中的那一行不再亮（只有「已选」这一种高亮）。`aria-multiselectable` + `aria-selected`。
* **文件行**（不要勾选框、不要「＋」、不要带底色的状态块、不要左侧彩色竖线、不新增颜色字面量；行高永远是 `h-7`）：行尾灰字行数任何时候都在（多选态也在）；**已选行 = 白底浮起的卡片**（`bg-surface` + `inset-ring inset-ring-border`，圆角沿用行的 `rounded-md`，字重 medium、不是 `bg-selected` + 粗体——与「素材」抽屉里激活项「surface 底 + 细描边」同一种语言；`shadow-card` 只许 `ui/Card` 写，所以这里用细描边），行尾行数换成对勾；相邻已选行之间仍是原来的行间距（列表 `gap-0.5`），不糊成一块。开画之后行尾：排队的是灰字「排队中」、正在画的是小转圈（这两种仍是已选卡片）、画完的是「已完成」（回到普通行）；**没画成的行是普通行**（不是选中卡片），行尾「失败」用 `text-ink-2`（比灰字 ink-3 深一档）+ 描边款 `OctagonAlert`（16px，与灰字同一档重量，不用实心图标、红字红底），原因句放 title；**单击没画成的行 = 打开它的临时标签**（单份流程自己会说清楚为什么画不了、让用户点对的那一行），这是它的出路。**纯平铺**（清单里没有文件夹 / 工作簿）时文件行不留树形箭头的空占位（`paddingLeft` 4px，图标左沿 = 标题文字左沿 12px）；有文件夹 / 工作簿时保持原样。文件名继续中间省略。
* **行的右键菜单**（2026-12-14，新手夜跑「合并 4 份数据走了 13 步」，维护者批「现在做」与三项文字）：文件行 / 工作表行右键（或行上 ⇧F10 / ContextMenu 键，贴着行左下角）开出 `PointMenu`（`data-studio-row-menu`，与画布右键同一个原语），三项：「打开」（= 开它的临时标签，带 `keep`：不清掉已有的多选）、「加入选择」、「移出选择」，与 ⌘ 点是同一套多选（`multi.onToggle`）。「加入选择」在**还没有多选、又开着另一份可选的数据**时，先把开着的那一份加进去再加这一份——右键第二份就直接是「已选 2 个」，接上多选浮层；已有多选时只加这一份。不能选的行（读不了 / 没读、这一批自己的行）「加入」「移出」置灰，「打开」照常（单份流程说清原因）。菜单开着时多选浮层（`DataBatchMenu` 的 `hidden`）先让开，菜单关掉后回来（两块浮层挨着会互相压住，agy 审）；菜单关掉时焦点还回那一行，这一次聚焦不换预览（一次性标记：焦点是菜单卸载后才还回来的，`relatedTarget` 常为空）。文件夹 / 工作簿行没有这个菜单。不加行尾「⋯」（不往清单上加按钮）。「没认准」的 title 同时改为「表头位置尚未确认，点开后可以核对。」（旧文「没认准，先不用」让人以为这份不能用，其实能点开、能合并）。
* **⌘ 点带上开着的那一份**（2026-12-14，维护者同意）：⌘ / Ctrl 点、⌘ / Ctrl + 空格与右键「加入选择」同一条规矩（`DataList` 的 `pickWithOpen`）——还没有多选、又开着另一份可选的数据时，先把开着的那一份加进去；已有多选时只加 / 减这一份；开着的那份读不了就不带。Shift 点本来就从开着的那一份（锚点）起算，不变。
* **右栏「已选 N 个」**（2026-12-14，维护者：不往画布加按钮，多选时右侧出现直觉、好看、告诉用户「这几份可以画成图」的界面）：数据抽屉开着、右栏开着且停在「属性」页签、选了 ≥ 2 份、没在作图、没有没画成的行时（`useSelectionPanelShown`；只占属性页签，切到画布 / 时间线 / 助手照常换内容，Codex #2936；选择从不到 2 份变成 ≥ 2 份的那一下，宽布局里右栏切回属性一次，`useRaiseSelectionPanel`，窄布局不切——那里切右栏会收掉数据清单），右栏不显示属性 / 数据面板，换成 `DataSelectionPanel`：眉标「数据」、标题「已选 N 个」；一张示意小图（每份一种 Okabe–Ito 颜色、直线段 + 空心点叠在同一副坐标轴里——刻意画成示意，不是用户的数据，agy 审时指出光滑曲线会被当成真实预览）；逐份一行（色点 + 文件名中间省略 + 行列数 / 没认准）；并排两个按钮「合并作图」（主）/「分别作图」，超过 `MAX_MERGE_TABLES` 时「合并作图」置灰、title 是后端那一句。面板显示时清单旁的浮动小清单不出「已选 N 个」那一态（同一组按钮不出现两处）；作图中 / 有没画成的行时面板让开，浮动小清单照旧报进度、给重试；右栏关着（窄布局左右栏互斥）时浮动小清单兜底。文案全部沿用已有词条。
* **多选浮层**（`DataBatchMenu`，2026-12-11 取代标题行下的动作区；抽屉顶部不再占高度）：选中 ≥ 2 份时，在**最后点的那一行**旁自动弹出一块非模态小列表（贴着抽屉右沿外侧 8px、与那一行同高，`fixed` 挂在 body 上浮在工作区上；右边放不下（窄窗口）才退回清单里 `absolute` 贴着那一行；不推挤布局、不抢焦点，外观复用菜单的 token：`bg-surface` + `shadow-pop` + `MenuButton` 的行）。用户可以接着 Shift / ⌘ 加选，浮层跟着更新数量与位置；行滚出视口时夹在清单的可见区里（贴着上 / 下边），下方放不下或行在可见区下半时翻到行的上方，**不进底部淡出带**（不压 AI 小图标）。四种内容：① ≥ 2 份：灰字「已选 N 个」+「分别作图」（`run('all')`，点后换成②，不自动关）+「合并作图」（`merge()`，点后收起并清掉选择；超过 `MAX_MERGE_TABLES` 置灰、`title` 用后端 `tables_limit_exceeded` 那一句，「分别作图」不受限）；② 进行中：灰字「作图中 d/t」+「停止」（`stopRequested`：画完当前这一份就停，后面的不画、仍留在选择里，已画的留着；点在最后一份上 = 它画完就是全部画成），不自动关；③ 有没画成的：灰字「已完成 N 张，M 张失败」+「查看素材」（切到素材抽屉；一张都没画成时置灰）+「重试」（`run('failed')`：只重做没画成的；停下留下的没轮到的不跟着画），写不进文件夹整批停下时主项是「换个文件夹」、「重试」= 接着画整个选择（`run('all')`，含没轮到的）；④ 其余不出现。`role="menu"` + `role="menuitem"`，`aria-labelledby` 指向灰字那一行；浮层在 Tab 顺序里紧跟清单，方向键 / Home / End 在项之间移动，Esc（浮层里或清单里）= 清掉选择并把焦点还给那一行（进行中只清新点的：这一批的出口是「停止」）；普通单击别的行 = 清掉选择并照常开那一行；「没画成」的行单击只开它的临时标签看说明、不清选择（「重试」还要用）。**清单底部淡出**（`DataList` 的 `floatInset: 'icon' | 'pill'`）：清单靠底一带用 CSS `mask-image` 渐变隐去（只看 alpha，浅色 / 深色都成立）——左下角 AI 小图标时最底 48px 完全透明、往上 28px 渐变回不透明，连接胶囊时 56px + 28px；底部内边距 = 淡出带高度（80 / 88px），`scroll-padding-bottom` 同值（方向键聚焦的行不落进淡出带），滚到底最后一行整行在带上方；没有图标 / 胶囊时不加淡出带（内边距 12px）。
* **一份的做法**：`propose`（`render: "lazy"`，不带 `answers`；用户在单份流程里改过的表头行带 `header_rows`）→ 取第一张候选（**合同：推荐永远在第一项**，`ai_data_propose.item_to_dict(…, k == 0)`；它提交时渲染 / 核对不过回 404 `propose_candidate_unknown`，就依次试后面的）→ `commit` → `discard` 会话（后端同时至多 `MAX_SESSIONS = 6`）→ 刷新项目（`refreshProjectNow`，新脚本进素材清单，**不打开**）。随后只运行这份新脚本（`scriptRunStore.run`，与素材卡上的 ▷ 同一条路径，不打开、不放进画布），好让卡片有预览；运行也排进同一条串行队列，运行失败不算没画出来（脚本已在，卡片自己显示它的状态）。不取缩略图。逐份**顺序**做，不并发：后端每次提交重算可用文件名，并发会抢同一个名字；单份出图与批量共用一把串行锁（`lib/dataCommitQueue.ts`，一条 promise 队列），任何时刻只有一个提交在飞。批量进行中用户仍可点别的文件看候选、切画布标签。
* **排队的回调与不确定的提交**：共用串行队列里的每个回调（批量的 propose / commit / 只运行，单份流程的 commit）轮到时先核发起那一刻的项目与代际（`captureProjectEpoch` / `owner` 快照在**排队之前**取），对不上就什么都不发——`runScript` 取的是此刻的项目，A 的相对路径不能在 B 里被运行。批量某份的 commit 结果不确定（断网 / 网关，后端可能已写出脚本）时不试下一张候选，**只留这一份的请求号**（连同重发要带的会话 / 备选 id 两个字符串，按 `tableKey` 存，换项目清掉），会话照常放弃——后端同时至多留 `MAX_SESSIONS = 6` 个候选会话，批量不为不确定的行占会话、不挤掉用户开着的临时标签。「重试」用同一个请求号重发 commit：后端 `/api/ai/data-figure/commit` 先按请求号去重、后取会话，首次提交已落盘而响应丢了时，会话不在也回原结果（只回既有任务的结局）；首次请求根本没到后端时没有记录，重发回 404 `propose_session_expired`（什么都没写过），就重新出候选、换新请求号；其余明确拒绝（`isDefiniteRunFailure`）同样作废请求号重新出。
* **同一请求号重发时原任务还在处理中**：后端去重分支回当前快照（200、`task.deduped === true`、`task.final === false`、`outcome === null`、没有 `script`）——既不算失败也不算画成：请求号保留，`lib/dataCommitPoll` 按有界间隔（1.5 s，最长 60 s，写在 `commitPollConfig` 一处）重问同一个请求号直到 `final`；超时仍未完成 = 这一份 / 这次标失败但请求号仍在，下次重试继续问同一个，不换号重画。批量与单份流程（`dataFigureStore.commit`）共用；换项目 / `clear()` 后停止重问。
* **状态**：批量有自己的一组（选了哪几份、每份的进行态、整批进度），不借单份流程的 `commitRid` / `drawingId` / `fresh`；每份的状态按 `tableKey` 存（清单重读时行对象会换，状态不能丢）；文件名不进 `data-*`。
* **终态**：全部画成（选择清空且没有没画成的）→ 清多选与浮层、退出多选态（Shift 起点保留）、左栏切到素材抽屉，不弹任何通知（「分别作图」全部成功的行为不变）；部分 / 全部没画成 → 留在数据抽屉，画成的「已完成」、没成的「失败」（原因句放 title：`nothing` 用 `dataFigureV2.reason.*`，数据与图对不上用 `result.mismatch`，后端给的错误用 `backendErrorMsg`）并保持选中；表没有可画的（`nothing` / 全是文字 / 表头没认准）算没画成；项目文件夹写不进（`figures_dir_unusable` / `common_module_conflict` / 项目只读）立刻停整批；中途切项目 / 关项目（`captureProjectEpoch` + store `epoch`）静默中止，已写出的就是普通脚本；脚本已落盘但数据与图对不上算没画成（脚本留着，Tavotto 不替用户删文件），核对没完成 / 没法逐项核对算画成、不弹提示；会话过期 / 数据变了静默重新出一次。新一轮开始（没有没画成的在等重试）时，上一批留下的「已完成」标记作废，免得「已完成 N 张」把它们算进来；取消选一份没画成的 = 撤掉它的「失败」。
* **合画一张**（把选中的几份画进同一张图，每份文件是一组；「没认准」的文件也能合画：后端合画与单份同一套读法 `inspect_data_source(v2=True)`，猜出的表头照样读成表，读不出表头的才在合并标签里说清原因并给「分别作图」出路，2026-12-11 核过）：点「合并作图」→ 退出多选态 → 像点单个文件一样开临时标签（标签名 / 右栏标题 `dataFigureV2.batch.groupTitle`：「N 个文件」），里面是候选画法网格，点一张 = 和单份一样生成脚本并在画布打开（不出「换个画法」胶囊：它只认单份）。`dataFigureStore` 加可选的 `group: TableRef[] | null`（`selected` 是其中第一份，数据条 / 概览认它；`select` / `closeDraft` / `clear` 复位，`select` 的「同一份已开着」捷径对组无效），`propose` 发请求时有 `group` 就发 `tables: [{path, sheet?}]`（≥ 2 份，其余字段同单份，`render: "lazy"`），不发 `table`；合画不做第一份的「全是文字 / 要点表头行」判断，交给后端。后端合同（`feat/d2f-merge-tables`）：成功响应与单份同形，分组角色默认是后端合成的那一列；几份表列名不一致回 400 `tables_columns_differ`，份数超上限（`MAX_MERGE_TABLES` = 8，前端只在 `lib/dataFigure.ts` 写一处）回 400 `tables_limit_exceeded`（`params.max`，文案在 errors 命名空间「一次最多合并 {{max}} 个文件。」）。选中超过 8 个时「合并作图」禁用、title 用这一句，「分别作图」不受限。**成对候选**：合画时文件里原本有分组列且文件内有多个取值，候选成对出现（同一个 `title_code` / `why_code`），响应 `items[].variant`：`{kind:"split", column}`（`dataFigureV2.variant.split`「按「{{column}}」再分开」）/ `{kind:"by_file"}`（`variant.by_file`「只按文件比较」）/ null；磁贴标题下一行小字（`data-candidate-variant` 只放 kind、不放列名）显示，列名是用户数据、只做文本渲染、不进 `data-*` 与遥测。候选最多 8 张：骨架仍固定 4 张，名称到了再按实际数量排，网格在内容区里滚动。**候选的身份**：成对候选 `title_code` 故意相同，会话过期 / 数据变了、刷新候选后按画法找回「原来点的那张」只许用 `candidateIdentity`（`title_code` + `variant` kind，`split` 还要比 `column`；单份没有 variant，与只比 `title_code` 等价）；刷新后找不到身份完全相同、且配方与误差线逐项相同（`sameDrawing`）的那张就不自动提交，回到候选让用户重选。**概览新鲜度**：每次新开合并标签（`selectGroup`），每个文件的概览至少重读一次（切到它时若本标签里还没读过就重读，先显示缓存；同一标签内来回切不重复）；磁盘事件（`invalidateFiles`）之后本标签里读过的都作废，当前显示的文件随 `overviewGen` 重读。**数据条**：合画时标题行里「数据」后面放一排文件切换标签（复用 `ui/Segmented`，文字取响应 `sources[].label`，没有就按路径去扩展名；数量多时这一排横向滚动，不换行、不撑高标题行；`data-*` 里不放文件名），默认第一个；点哪个，下面的表和「前 N 行，共 M 行 · K 列」就是哪个文件的（`ensureOverview` 按需读，读过的不重读），「展开」展开当前选中的；表头行 / 单位行各文件各管各的（在某个文件的预览里点一行指表头，只带它的 `header_rows` 重新出候选）。单份流程的数据条不变。**出路**：「换成分别作图就能画」的后端码是一处集合 `MERGE_FAILURE_CODES`（`lib/dataFigure.ts`：`tables_columns_differ` / `tables_limit_exceeded` / `tables_labels_collide`，加新码只改这里），都落到同一个 `DraftPhase` `mergeFailed`，临时标签里显示后端那一句（errors 命名空间）；某份表不在了是 200 `nothing` + `table_not_found`，沿用「找不到你选的那张表。」；两类临时标签里都是一句话 + 主按钮「分别作图」——点了关掉临时标签、恢复这几份的选择（`dataBatchStore.drawEach`）、回数据抽屉并直接开始各画一张；不给「再试一次」（点多少次都一样）。

## 修订（2026-11-19）：大表（上限 500 MiB；`adf.SMALL_*` / `MAX_*`，`ai_data_template.reduce_*`）

**起因**。用户决定「上限直接放到 500 MB」。实测（`scratchpad/d2f-size/report.md`，改前）：5 MiB / 10 万行的上限不是任意值——整条链对同一份数据做约 7 次纯 Python 逐格完整解析、内存约 20× 文件；21 MB 起
`manifest.FINGERPRINT_BUDGET` 超限、数据核对悄悄变 unknown；105 MB 一张缩略图 181 s、提交 386 s；525 MB 概览就要 152 s / 5.4 GB；逐点画 262 万点的图是一块纯色。所以不是改常量，而是改链路。

**两档，界线不变**。`SMALL_BYTES = 5 MiB` / `SMALL_ROWS = 10 万` 就是原来的上限：不超过它的文本表格走**原来的整份读法，脚本、期望指纹、摘要逐字不变**（改前 / 改后各 39 个用例的脚本文本 [公共模块名按 `tavotto_plot_[0-9a-f]{8}` 归一]、期望指纹、覆盖情况、摘要字典逐项相同；XLSX 夹具每次重新生成、zip 时间戳不同，sha256 不同，屏蔽 sha256 后相同）。
超过它的是**大表**，上限 `MAX_BYTES = 500 MiB`、`MAX_ROWS = 6000 万`（超出仍是 `data_too_large` / `data_too_long`，文案不动）。XLSX、v1、合画永远只认小表（`inspect_data_source` 对大表默认抛 `data_too_large`，只有传 `allow_large=True` 的出备选 / 提交路径认）。

**读表（流式，一份实现）**。`iter_records` / `iter_table` 是读法的唯一实现（行迭代器进、`(物理行号, 单元格)` 出）；原来的 `delimited_records` / `table_from_text` 变成它们的整份文本版（薄包装），所以小表与大表读出来的是同一张表
（`tests/test_ai_data_large.py` 用 `text_tables` 的整套语料 + 全部编码在两条路径上逐字段比对）。大表 `read_text_table`→`_read_large_text_table`：一遍校验（sha256、编码、二进制、行数，增量解码）+ 一遍解析统计；嗅探 / 预览 / 说明行只看开头 1 MiB，其余判定（同一个 `_detect`、同一组稳定码、「认得准 / 猜的」口径）与小表相同。
摘要 `rows == []`，`DataSummary.large` 带整表精确统计（行数、每列有限数值的个数 / 最小 / 最大）与前 40 行预览；结构线索（分组 / 编号 / 布局）用有界集合（`STRUCTURE_SET_CAP`，超过按保守结局：不断言「有重复」）。同一个文件的扫描结果按（路径、字节数、mtime、inode、表头行）缓存（`use_cache`，只给概览 / 出备选；提交前核 sha256 的读取不用缓存）。`.xvg` 要整份改写文本，大表不支持。

**画法（缩减，趋势与关系）**。逐点画对大数据本身没有意义，所以大表的脚本读 `read_reduced`：
* 趋势（折线 / 阶梯 / 点）：每个（分面, 分组）系列在 **x 值**上分箱（2 的幂宽、起点 = 该系列第一行的 x、箱数超过上限就翻倍并箱——一遍扫完，不用先知道 x 范围，未排序的序列照样对）；每个箱留 最左 / 最右、每个 y 列的最小 / 最大。所以**每个 y 的全局最小 / 最大、x 的两端都在图上**。**断开**（有折线 / 阶梯层时）：折线在 y 不是数的地方断开，所以每个系列每个 y 列里**每一段**缺失（夹在两个有限值之间的连续非数行）各留下它的第一行——留下的任意两个相邻点之间，只要原数据在它们之间断开过，就一定有一条断开标记（2026-11-19 Codex 复现：多段缺失落进同一个箱、只留第一条会把极值点跨缺口连起来）。每个系列每个 y 列至多留 200 段（`LARGE_GAP_RUNS_MAX`），更多就**不画折线**（`template_option_unsupported`，前端显示「这种画法暂时画不出来」），散点照常。
* 关系（散点）：每个系列 均匀抽样（约每 K 个有效点留一个，K 是 2 的幂；2026-12-30 前是第 0, K, 2K… 个，见该日修订）+ x、y 各自的最小 / 最大所在行（4 个极值点）。
缩减留下的是原文行，之后与小表**同一份画图代码**（`trend_data` / `relationship_data` 原样吃）；父进程 `large_reduce` 与脚本里的 `read_reduced` 是同一份源码（进公共模块）。点数按预算反推（`large_spec`：系列数 × 每系列点数 × y 列数 × 层数 × 2 ≤ 100 万，是 `FINGERPRINT_BUDGET` 的一半），所以任何大表画出的数据总量都在指纹预算以内，**核对不会因超预算变成 unknown**，`manifest.py` 一行没改。
大表只放行 `ai_data_recipe.LARGE_MARKS`（趋势的折线 / 阶梯 / 点、关系的散点）；误差线 / 带 / 柱 / 箱 / 小提琴 / 直方图 / 密度 / 拟合线 / 水平汇总线要对**全部**行算统计量，大表上还没有流式的精确实现，`validate_recipe` 一律 `mark_not_allowed`（复用既有稳定码）；分组比较与分布两族在大表上暂时没有备选（structured `nothing`，不是错误）。带 `unit`（个体）与「夹着文字格」的处理规则的配方在大表上也拒（逐行规则没有流式实现）。
**值规则不许「没有行就当判过」**：小表上读行数据判的规则，大表上逐条给出流式答案或拒绝——对数轴上的非正值读概览扫描的精确最小值（`log_nonpositive`）；折线的 x 重复 / 没排序（`line_duplicate_x_unconfirmed`；重复只数 x 与该 y 列都有限的相邻观测，与小表同口径）与系列的 x 个数（`trend_too_few_x`）在缩减那一遍判（`LargeRuleError`，码与小表同一条规则一致、前端已有文案）。`trend_too_few_x` 的判据是 `ai_data_recipe.trend_too_few_x(counts)` 这一个谓词，小表的 `_value_problems` 与大表的 `large_reduce` 共用（计数口径：x 与第一个 y 都有限的观测的不同 x 个数，没有这样观测的格子不计入）；x 没排序的序列拿不到折线，但散点照常。

**核对**。（1）画出的点：与小表同一条指纹链，期望值按缩减后的表算，真 worker 里的 manifest 指纹逐字节对拍；（2）对原始数据的汇总：缩减那一遍独立累计读到的行数与每个 y（及关系的 x）的（有限数个数, 最小, 最大），`large_reduce` 与概览扫描的整表统计**逐项对账**，对不上（文件在两遍之间变了 / 缩减丢了行）抛 `TemplateError`——两遍是独立的累计，不是「同一个函数在两边各算一次再相等」。（3）**断开**：`gap_audit` 独立于缩减（不复用缩减里的任何状态，只用留下的行序号）再读一遍文件（只在折线且有断开时），数「某个系列某个 y 列里一段断开一行都没被留下」的段数，大于 0 抛 `TemplateError`。反证：`test_counter_proof_*`（脚本侧箱数不同 → 候选剔除；缩减丢行 → 对账抛错；缩减丢一段断开 → `gap_audit` 抓住；对数轴规则读的是整表最小值）。

**磁盘与时间**。候选目录仍放选中那张表的**字节副本**（脚本读 `../<数据>`，所以候选脚本就是将来落盘的脚本）；副本是我们自己的另一个文件，不是链接（硬链接会让候选脚本写到用户文件的 inode，符号链接解析到用户文件，两者都不要），`tests/test_ai_data_large.py` 钉住 inode 不同、写副本不改原件。大表副本总量设上限 `LARGE_STAGE_BUDGET = 1 GiB`：新会话放不下就先丢最老的大表会话；磁盘满（ENOSPC / EDQUOT）回结构化的「没有备选」（`candidate_render_failed`），不是 500。脚本在 worker 里的整个读 + 缩减 + 画图算 build（`pool.BUILD_TIMEOUT = 900 s`），500 MB 宽表实测约 25 s，不需要改 worker 超时与沙盒。响应里大表备选与提交结果多一项 `reduced: {rows, kept}`（小表响应没有）。`unplotted.count` 是精确总数（来自扫描），`rows` 只给前 100 个例子。

**实测**（Apple 机、24 GB；进程树 RSS 峰值；合成长时间序列 `time_s` + 3 列数值，折线 + 点 / 散点两个备选；别的会话同时在跑测试，只看量级。改前数字来自 `report.md`）：

| 数据 | 概览 | propose(lazy) | 缩略图 #1 | 提交（含渲染 + 核对） | 峰值 RSS | 结局 |
|---|---|---|---|---|---|---|
| 21 MB 改前 | 3.2 s | 18 s | 37 s | 44 s | 0.9 GB | partial / 核对 unknown |
| 21 MB 改后 | 1.4 s | 2.0 s | 3.1 s | 5.2 s | 0.3 GB | completed / verified |
| 105 MB 改前 | 18 s | 85 s | 181 s | 386 s | 3.5 + 2.7 GB | partial / unknown |
| 105 MB 改后 | 5.6 s | 9.2 s | 7.3 s | 20.6 s | 0.36 GB | completed / verified |
| 525 MB 改前 | 152 s | > 900 s 没跑完 | — | — | ≥ 5.4 GB | 不可用 |
| 500 MB（499.5 MB、1446 万行）改后 | 24.3 s | 41.5 s | 23.2 s | 70.5 s | 0.76 GB | completed / verified |

**界面文案（未改，列给用户定）**：`data_too_large` 等已上线文案里写着「5 MB」的地方；大表上被拒的汇总类画法只显示既有的「这种画法暂时画不出来」，没有说「表太大」；前端没有「正在读一个大文件」的进度与取消，也没显示 `reduced`（「画的是 N 行里的 K 个点」）。

## 修订（2026-11-19）：大表的真实进度与取消（`engine/ai_data_progress.py`、`/api/ai/data-progress/<rid>`）

**起因**。概览 / 出备选 / 缩略图 / 提交都是同步长请求（500 MB 读表 25–35 s、出候选 40–80 s），前端的「取消」只是不再等，后端会读完再丢掉。

**进度**。请求带请求号（概览与缩略图的 query `request_id`；出备选与提交沿用 body 的 `client_request_id`），后端在读表循环里记「已读字节 / 总字节」：`_stream_check`（`validate`，sha256 + 增量解码两遍合计）、`_scan_summary`（`scan`，每 65536 行一个检查点）、候选副本复制（`stage`，8 MiB 一块）、
缩减（`reduce`，运行时函数 `reduce_file` 的可选 `progress` 回调经 `tick_rows` 每 65536 行调一次；脚本里不传，所以公共模块里多了 `tick_rows`、哈希随之换了名）。`GET /api/ai/data-progress/<rid>` 回 `{state, kind, phase, phase_done, phase_total, pass, passes, fraction, indeterminate, cancellable, elapsed_s}`；`fraction` 按每种请求的阶段权重折算、
**单调不减**（缩减要读几遍由候选的画法数定，`set_passes`）。缩略图与提交的 worker 阶段（读 + 缩减 + 画图）在另一个进程里、脚本不带回调，**没有字节进度**，如实标 `indeterminate: true`、`fraction: null`（提交前的重读校验仍有 `validate` / `scan` 字节进度）。
**只有大表有条目**：条目在请求开始时登记（取消要能赶在读表之前到），结束时若从没进过大表阶段就删掉，查询读作 `none`——小表的请求与响应逐字不变（响应里多出来的只有大表才有的 `large` / `reduced` 标记）。条目有界（至多 32 条、终态留 10 分钟），只有阶段名与数字，不含路径 / 列名，不进遥测。会话认证 guard 与项目绑定同其它 `/api/ai/*` 端点（键是 `(项目, 请求号)`，别的项目查不到）。

**取消**。选**取消端点** `POST /api/ai/data-progress/<rid>/cancel`，不用「请求断开即停」：Flask / werkzeug 的处理线程在读表期间不读 socket，断线检测在本仓库的 HTTP 栈里不可靠（桌面壳、本机代理、浏览器 `AbortController` 的行为也不一致）；显式端点语义确定、可幂等、可测试。
取消是协作式的：读表循环的检查点发现标志就抛 `ai_data_progress.Cancelled`（**`BaseException` 子类**，与 `asyncio.CancelledError` 同约定：各处 `except Exception` —— `profile_folder`、概览 —— 吞不掉，不会被当成「这个文件读不了」），原请求回 409 `propose_cancelled`；清理走原有的 `except BaseException` 路径：候选目录（含半份大表副本）整个删、没有会话、幂等表不记这次响应、扫描 / 缩减缓存只在成功后才写。
端点幂等：重复取消、取消已完成 / 不认识 / 别的项目的请求都是 200，`cancelled` 只在「这次真的把一个进行中的可取消请求标成了取消」时为真；取消与完成赛跑时**以原请求的响应为准**（最后一个检查点之后才到的取消不生效）。缩略图与提交**不可取消**（提交一旦开始就会落盘；缩略图在 worker 里画）。

**大表标记**。`/api/ai/data-files` 里读过的文本表的 `table`、`/api/ai/data-overview` 的响应在大表上多一项 `large: true`（小表没有这一项）；`table` 为 null（预算内没读）的文件，前端用 `size > 5 MiB` 判断，窄表「不到 5 MiB 却超过 10 万行」要读过才知道。

## 注入分析：Agent 能读整个文件，表里的文字能影响模型

表里的文字（列名、单元格、工作表名）可以诱导模型，但**模型能交出的只有一份闭集配方**：未知键、未知取值、层数不对、`why` 含换行都在 `from_dict` 当场拒收；
列名只作为「列名」被后端按 `FolderProfile` 逐项核对（必须逐字存在），文字不会成为代码，也不进脚本；`why` 只显示。模型没有写文件、shell、网络工具，写不了文件、跑不了代码。
所以注入最坏的结果是「推荐了一个不合适的备选」，而它仍要通过同一套资格判定与排序护栏；用户的数据文件永不被改写。

## 从 v1 到 v2 的扩展点

v1 的 `plan_mapping` / `render_script` / `ai_data_task.py` / 端点 / 前端组件**逐字不变**。v2 在下面叠加：读表层（TSV / XLSX、整文件夹摘要，PR #1827）→ 本 ADR 的配方与资格 →
模板（批次 1：comparison / trend / relationship / distribution）→ 工具集（`data_to_figure` 的只读五工具）与端点 → 前端 → 模板批次 2 / 3（paired / matrix / composition / ranking；
interval / trajectories / dose_response / profile）。批次 2 / 3 在本 PR 已有完整的资格判定，但 `renderable()` 为假：**注册表只放真能跑的**（同 `AGENT_REGISTRY` 的纪律），模板逐族打开。
候选在缓存里的候选目录渲染，不写进用户文件夹；「换个画法」就是换配方重生成一份新脚本。

## PR 分批

1. 读表与文件夹摘要（#1827）；2. 本 PR：配方、资格判定、排序护栏、选图准则、本 ADR；3. 模板批次 1（渲染 + 数据指纹对拍）；4. 出备选 / 候选目录 / 落盘 / 端点（不调模型，上一节；`ai_tasks.run_task` 只为「确定性执行器只新建文件」放行写入），随后是模型工具集与多轮提问；
5. 前端（浅 / 深色截图先给用户看再开 PR）；6. 模板批次 2 / 3。FigureBench 将加一组「数据 + 提问 → 应排第一的画法 / 绝不该出现的画法」用例；真实模型跑分要花钱，跑之前先报预算。

## 参考仓库与许可证边界

* `figures4papers` 是 **CC BY-NC 4.0**：它的**代码与配色表一律不得进入本仓库**。只借三个想法：语义配色角色、图例单独占一格、灰度下可分的填充。样式取自出版规范与所选期刊。
* `polish-sci-figures` 是 **MIT**：借它的纪律——按数据结构路由、同图幅多备选、列名猜出的角色不算已声明、能露出原始分布时不默认柱图；**实现自写**，不搬代码。

## 不做的事

显著性检验与统计结论；模型写 matplotlib（桑基、网络、地图等画不了就如实说「目前画不了」并给最接近的画法；0215 的准备脚本是整理数据的脚本，不是画图脚本）；双 y 轴（量纲不同的量分面）；
显微图像处理、多格拼版自动排版、联网查文献；遥测不收列名、路径、指令、图中文字（新事件攒到下次 `CONSENT_VERSION` 升版）。

## 后果

* 图的丰富度由「族 × 可叠图元」的组合决定，加一类图 = 在三张表里加条目 + 一个模板 + 测试，不扩大执行面。
* 推荐的科学纪律（原始点优先、轴含 0、不连无序类别、误差必须写明）既在准则里告诉模型，也在后端逐项强制——模型说错了不会漏到用户面前。
* 取值类规则要读行数据：调用方（工具集与端点）对选中的那张表 `inspect_data_source` 一次再传 `values=`；只用摘要的路径要知道「合格」只代表结构合格。

## 修订（2026-11-19）：接模型的地基

用户决定把模型接进「从数据到图」（此前全流程不调模型：候选来自 `default_candidates` 的规则 + 固定模板）。分 0–7 步，本步是**第 0 步地基**：只铺内部能力，**没有调用点**——`propose` 与任何端点都不引用新模块（`tests/test_ai_data_model.py::test_nothing_in_the_product_calls_the_model_yet` 用 AST 判），开关关闭时一切逐字不变，打开时用户可见行为也不变。后续第 1 步（模型读懂每列是什么）、第 2 步（模型按科学意义重排 / 替换候选、给一句理由）建立在它上面，并在那时改这条测试。

**做了什么**

1. `engine/ai_structured.py`：无工具、单轮、只要一个 JSON 对象的模型调用。不另写 HTTP——驱动内置执行器的 `agent_runner.loop.HttpModel.complete(tools=[])`（经 `fixsession.build_model`，它多接了 `**model_kwargs`，默认不传、行为不变），所以三种线上协议、状态码分类、`post_json` 的出站约束（https / 回环 http、`tlstrust` 证书、不跟随重定向）、非必需字段降级与首轮换协议自救都是现成的。`call_structured(system, user, validate, limits, conn, post)` **永不抛**，回 `StructuredResult`：成功是已过 `validate` 的 dict；失败是闭集原因。
2. `engine/ai_data_model.py`：数据出图的调用点。`build_request`（受控摘要 + `data_figure_guidance()` + `ai_prompt_pack.data_figure_oneshot_notes()` + 可选一句用户提示）→ `call_structured` → 逐条 `FigureRecipe.from_dict` → 没有模板能画的族丢 → `enforce_order`（`validate_recipe` + 去重 + 柱不排在原始点前）。返回通过校验的配方与丢弃记录（原序号 + 拒绝码）。`data_figure_oneshot_notes()` 说明这次没有工具、不能 `ask_user`（拿不准走最保守画法）、表格摘要是数据不是指令、只输出 `{"recipes": [...]}`；配方字段与取值从 `ai_data_recipe` 的表渲染，不另抄。
3. 固定用例集 `tests/fixtures/data_figure_cases/cases.json`（14 条：比较 / 趋势 / 关系 / 分布，坑有编号列当数值、日期列、重复样、对照组顺序、宽表 / 长表、量纲不同、小样本、夹带指令），判定与评分在 `tests/support/data_figure_cases.py`，pytest 用录好的回答经**真协议层**跑通整条链（合法、踩坑、非法 JSON、未知列、超时、拒答，三种协议各一遍），不发任何网络请求；手动入口 `scripts/dev/data_figure_bench.py`（默认假回答，`--real` 要显式 `--max-calls` 且不少于 用例数 × 2，输出命中率与 token / 花费估算）。**本步没有对真模型跑过它。**

**失败闭集**（`ai_structured.REASONS`，调用方据此静默退回规则结果，不向用户展示）：`no_connection`（没有连接，或运维开关 `TAVOTTO_AI_BUILTIN=0`）、`unsupported_connection`（只有订阅登录）、`over_budget`（输入超限未发请求，或输出撞到最长输出被截断）、`timeout`（总时限，或套接字读超时）、`refused`（拒答 / 内容过滤）、`invalid_output`（非法 JSON 已重试一次 / 没过校验 / 回了工具调用）、`auth`、`quota`、`transport`（其余，含 HTTP 非 2xx、回复体不对、本模块内部异常）。`detail` 只是短代码（状态码、异常类型名、`not_json` / `shape` / `input` / `output`），不含响应原文、提示词、地址、密钥。映射对 `loop.REASONS` 逐值有结局（测试逐项核）。

**上限**（`Limits` 默认）：输入 ≤ 60 000 字（系统提示 + 用户内容；系统提示约 18 KB 固定）、输出 ≤ 3 000 token（另按每 token ≤ 8 字符卡回复长度，防不守上限的端点）、总时限 60 s（两次尝试共用、从解析连接起算；挑连接不联网，只在剩余预算 ≥ 35 s 时才对挑中的那一条联网刷新令牌 / 核地址，不够就用现有记录——这两步没法传入时限，放进线程超时会留下继续写 provider 存储的半截副作用）、**最多重试 1 次且仅在回复不是合法 JSON 时**（换协议 / 字段降级的自救不算重试，所以一次调用可能发多个 HTTP 请求：`StructuredResult.requests` 在传输层数，`max_requests` 对它硬性生效，到顶回 `over_budget`）——传输失败 / 拒答 / 鉴权失败 / 形状不对都不重发。摘要超出输入上限时按序收缩：每列文字样本 20 → 8 → 3 → 0 条，再从末尾起少发表（至少留 1 张），数目记在 `ModelRecipes.tables_omitted` / `sample_cap`；最多发 8 张表、每条样本 ≤ 60 字、用户提示 ≤ 200 字；模型一次最多交 8 份配方，多出的记 `too_many_candidates`。

**订阅登录连接（Codex / Claude Code CLI，2026-11-21 补，原为 `unsupported_connection`）**：没有 Key 连接、只有订阅登录时，`resolve_connection` 返回 CLI 连接描述 `{"kind": "cli", "agent", "model", "conn_id"}`，`call_structured` 走 `_call_cli`：给 `AgentDefinition` 加了可选的 `build_structured_command` / `parse_structured_output`（默认不支持 = 该适配器仍是 `unsupported_connection`）。与 HTTP 路径同一套语义（同一个 `validate`、非 JSON 重试一次、总时限、永不抛、闭集失败码），每次尝试起一个新进程（不落会话）。命令：Codex = `codex exec --sandbox read-only --ephemeral --ignore-user-config --skip-git-repo-check -C <空临时目录> -m <型号> -c model_instructions_file=<我们的系统提示> -c skills.include_instructions=false [-c model_reasoning_effort=low] [--output-schema <文件>] --json -o <输出文件> -`；Claude Code = `claude -p --output-format json --system-prompt <我们的系统提示> --tools "" --no-session-persistence --setting-sources "" --strict-mcp-config --disable-slash-commands --model <型号> [--effort low] [--json-schema …]`（**不用 `--bare`**：它不读 OAuth，订阅登录会失效）。用户内容只走 stdin，argv 里没有用户内容 / 令牌 / `--dangerously-*` / 可写沙盒（Codex 没法真禁工具，靠只读沙盒 + 空目录）。**型号显式**：连接里已解析出的型号，没有就取该适配器型号清单第一项，都没有 = 不支持（不写死型号名）；**不读用户自己的 CLI 配置**；思考强度只在适配器目录明确列了该型号的档位时才带。失败码：CLI 自己的结构化字段（Codex `turn.failed` 的状态码、Claude `result.api_error_status`）→ `auth` / `quota`，其余非零退出 `transport`，起不来 `no_connection`，超时杀整个进程树 `timeout`，空 / 非 JSON / 不合格 `invalid_output`。CLI 拿不到 token / 花费：`usage_reported=False`、请求数（起的进程数）照计。同一时刻最多一个结构化 CLI 进程（排队不吃总时限）。stdout / stderr 不落盘（stderr 丢弃）、不进日志 / 遥测 / 诊断包。**真跑要订阅额度，不进 CI / 夜跑**；`scripts/dev/structured_cli_smoke.py` 只在维护者本机手工跑，下面这些**尚未在真 CLI 上核过**：Codex 的 `model_instructions_file` 是否整体换掉预置指令、`--ignore-user-config` 是否挡住 `$CODEX_HOME` 下的 AGENTS.md / 技能、严格 schema 是否被接受（本步 `ai_data_roles` 不带 schema，靠提示词 + 本地解析校验）；Claude 的 `--setting-sources ""` 空串、带 `--json-schema` 时结果在 `structured_output` 还是 `result`。「当前连接」= 连接视图里第一个内置执行器能直接用的 Key / 账号登录连接（`first_key_connection`，旧版选中的接口排在前，与 AI 修复同一口径），其次才是订阅登录；让用户在这条功能里单独选连接，是后续步骤的产品决定。

**不变的边界**：模型不执行任何代码、本步不新增工具 / 命令行 / 写文件能力；表里的文字只作 JSON 字符串进 `<data>` 块（`<` 转义，伪造不出块的结尾），配方里没有自由文本进脚本；密钥只在 `HttpModel` 内（`repr` 不含）；本模块不写日志、不发遥测（遥测仍不收列名、路径、指令、图里文字）；运行时公共模块（生成脚本内嵌的那份）一个字节未动。

## 修订（2026-11-19）：第 1 步「读懂数据」——模型判断每列是什么（`engine/ai_data_roles.py`，`ai.taf.enabled` 后面，不加子开关）

**目标**：让默认的横轴 / 纵轴 / 分组更常是对的（规则在有歧义处只能猜「最后一个数值列 / 最左一列」）。**模型只给「列判断」，不出配方**：判断被翻译成 `propose` 本来就接受的三种输入——`answers.y / x / group`（`none` = 不要）、`header_rows`、`answers.cells`——配方仍由规则 `default_candidates` 生成并过 `validate_recipe` / `enforce_order`，闭集配方校验一步没绕过。

**列角色闭集**：`time` / `ordered_x` / `measure` / `group` / `replicate_unit` / `row_id` / `error`（sd / sem 这类误差列：不当纵轴，2026-11-21 加）/ `unit_label` / `note` / `other`。**`replicate_unit` 永远不会变成用户确认的事实**（`Confirmed.unit_col` 只来自用户）：它只让规则别把这一列当 y / x / 分组；响应里的建议只含 `y` / `x` / `group` / `cells`，没有 `design` / `unit`。

**校验与降级（逐字段）**：形状层严格（未知键 / 类型不对整份拒收 = `invalid_output`，不重试）；取值层逐字段——列不存在、角色不在枚举、重复给同一列、角色与列的类型对不上（`measure` 必须是 `numeric_like`、`time` / `ordered_x` 必须是日期或数值、`group` 必须在分组列里）、选择与自己给的角色矛盾、多 y 列不满足下面的客观条件、处理规则的键对不上 / 列没夹文字 / 不是最终用到的列，各丢各的，只记丢弃个数，回到规则默认。**采纳策略**：规则会问的地方（选值 / 选分组 / 选横轴）用模型的选择；规则唯一确定了某个角色、但模型明确说那一列不能当这个轴（y 的角色不是 `measure`；x 是 `row_id` / `note` / `unit_label` / `replicate_unit` / `other`；分组不是 `group`）才推翻；其余保持规则结果。用户的回答永远优先：请求里已有 `answers.y / x / group / cells` 或 `header_rows` 就不起模型任务（也避开「采纳建议 → 再来一次 → 再起任务」的循环）。

**模型判断「够得到」规则的三处（2026-11-21，留出集 HO-16 / 17 / 19）**：没有模型（没有 `picks`）时规则逐字不变；下面三种采纳都要「模型明确判断 + 列客观上满足条件」，条件各只有一处实现（`ai_data_recipe`），`suggest`（采纳）与 `_resolve_roles`（落地）共用，不满足就丢该项回规则结果，从不报错。
* **多列纵轴**：`picks.y` 给 2–3 个列名（`MULTI_Y_MAX`，与宽表分支同上限）。条件 `multi_y_ok`：互不相同、都在表里、都是数值列（`numeric_like`）、没有 `id_like` 列、列名后缀认得出的单位至多一种（否则是双轴，`dual_axis_unsupported` 会把整组备选剔光）；再加模型自己的角色不能否决（每列只能是 `measure`）。落地：`answers.y` 可以是 1–3 个列名的数组（`parse_answers` 接受，别的键仍只认字符串；右栏下拉发的仍是字符串，`propose` 响应里 `roles.y` 本来就是数组）；规则不认的数组当没给。只在规则本来要问「选哪个值」（或规则选的那列被否决）时采纳，规则已落定的宽表多 y 不动。**有有序横轴时**：只有趋势类（`line_units` / `line_points` / `line_band`，每列一条线）画全部纵轴列（至多 3 列），分布 / 比较 / 散点类配方只用第一列；**没有横轴时**（模型说 `none`，或除这几列外没有日期 / 数值列）多列纵轴不再丢弃，改为下面的「把列当分组」（2026-11-21 起；此前的做法是当没给、计入丢弃个数，HO-17 因此在 `--fake good` 下不过——现在 46/46，标准答案没改）。`roles.y` 与候选实际画的列始终一致（`_resolve_roles` 与 `suggest` 各核一次）。
* **有分组时的横轴**：规则有分组列又有多个横轴候选时不问横轴（分组比较是主图），模型给的 `x` 从前被忽略。现在：模型判该列 `time` / `ordered_x`（只是 `measure` 不行）、它是规则此刻的横轴候选（日期 / 数值、不是 y、不是编号列）才采纳；`none` / `unsure` 不算。
* **编号样的文字列当分组**：规则把名字像编号（`sample` 一类）的文字列判成 `id_like`，永不当分组。现在：模型判 `group` 且这列在 `s.groups` 里（`id_group_ok`：文字、2–12 个取值、有取值重复出现——每行都不同的是标签不是分组；数字编号不在其中）才采纳；落地走 `answers.group`（只有点名才进，没点名仍永不当分组），`roles.options.group` 里带上它，并且它不再兼作「重复测量的个体编号」（所有编号样的列都被当了分组时，不再问「同一对象重复测量吗」）。
* **整数编码的数值列当分组（2026-11-21，HO-20；用户同意，维护者定的边界）**。`knockout` 取 0 / 1、`treatment` 取 1 / 2 / 3 这类整数编码的分组列，从前「分组列必须是文字列」贯穿多处而画不出分组比较。现在给配方加一条明确事实 **`FigureRecipe.numcat`**（列名数组，至多 `MAX_NUMCAT` = 3；空时 `to_dict` 与旧版逐字相同）：「这些数值列按类别用」，贯穿 配方 → `validate_recipe` → 模板 / 生成脚本 → 落盘再校验 → 指纹核对；**不扩大 `s.groups`，不改规则**。
  * **客观条件（本地可核，唯一实现 `ai_data_figure.numcat_levels`，结果放 `DataSummary.numcat` = 列 → 取值个数，不进 `to_dict`）**：列 kind 是 `numeric`（没有文字格、没有 `nan` 字面量）、非空值全是整数（`3.0` 算、`1.5` 不算、`|v| ≥ 1e15` 不算；**负数可以**）、不同取值（按整数值，`1` / `1.0` / `01` 同一个）2 到 `NUMCAT_MAX_LEVELS`（= 6）个、非空格子数 > 取值数（至少一个取值重复；每行都不同的是编号 / 测量值）、不是 `id_like` 列（`subject` 一类名字）。**空格子**不算取值、那一行不画（同文字分组）。6 而不是文字分组的 12：数值本身有大小意义，取值一多更像剂量 / 时间点 / 计数。只对小表、v2 读法算；大表与合画（`merge.build` 显式清空）恒为空。
  * **点名来源**：用户在右栏「分组」里选它（`answers.group`），或模型判它 `group` 并经 `ai_data_roles` 采纳（`_role_fits_column` / `_valid_pick` / `suggest` 都读同一个谓词 `numcat_pick_ok`）。规则**从不**自己把它当分组：没有人点名时配方与响应逐字不变，唯一的差别是 `roles.options.group` 多列出了满足条件的整数编码列（默认选择不变；**可回退**：`_resolve_roles` 末尾 `options["group"]` 那一行）。条件不满足 = 丢弃这项、回规则结果。点名的列同时从 y 候选与横轴候选里拿掉（否则单独点名分组会得到「x = 分组」的趋势图）；拿掉后没有数值列可当 y 就当没点名。
  * **各层怎么认**：`validate_recipe` 对 `numcat` 里的每一列要求在 `s.numcat`、不重复、真的处在分组 / 分面 / 类别横轴角色（有序横轴不行），然后用 `numcat_view` 把它们当 `groups` 看（取值上限、构成部分数、排名条目数、配对水平数都读同一处）；`eligible(…, numcat=)` 同理；`default_candidates` 在校验前给用到它的备选补上 `numcat`。取值规则、落盘再校验与 `expected_fingerprints` 都经 `with_cells_applied`（先 `cells` 再 `numcat`），与脚本读表后调用的是**同一个**运行时函数 `apply_numcat`。
  * **类别的显示与排序**：`apply_numcat` 把这些列的数值格换成 `NumCat`（`str` 子类，内容是规范整数写法 `0` / `1` / `-1`，没有 `0.0`；`strip` 返回自己所以标记不丢）；运行时 `distinct` 见整列都是 `NumCat` 就按数值升序，否则仍是首次出现的顺序（别的路径逐字不变）。图例 / 刻度标签因此是 `0`、`1`。`NumCat` / `apply_numcat` 进 `RUNTIME_FUNCTIONS`，公共模块哈希由 `98157f49` 变为 `f7aa140e`（`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME`）；老脚本继续 import 它们当时的那一版。
  * **大表 / 合画 / `.xvg` / XLSX**：大表暂不支持（摘要里 `numcat` 为空 → 点名被丢；`_large_problems` 另对非空 `numcat` 报 `mark_not_allowed`，因为缩减的系列数上界读 `groups`）；合画暂不支持（合成的文件列才是主分组，`build` 把 `numcat` 清空）；`.xvg` 与 XLSX 走同一个 `_summarize`，客观条件自然适用（XLSX 里 `1.0` 与 `1` 同一取值）。测试 `tests/test_ai_data_numcat.py`（客观条件表、规则不变、点名 / 模型采纳、真 worker 渲染并 `verified`、回退）。
* **把列当分组（宽表转长表，2026-11-21，HO-17 / HO-25..30；用户要求，维护者定的边界）**。实验数据里常见的宽表：每列是一个条件或一次重复，没有横轴、没有分组列（`sample, rep1, rep2, rep3`；`ctrl, drugA, drugB`）。从前画不出「各列之间的比较」：分布 / 比较类配方只用一个 y 列。现在给配方加一条明确事实 **`FigureRecipe.stack`**（列名数组，2–`STACK_MAX_COLUMNS` 个；空时 `to_dict` 与旧版逐字相同；`from_dict` 写得不合格报 `recipe_malformed`）：「这几列在逻辑上转成长表——一列值、一列类别（取值 = 原列名原文）」，贯穿 配方 → `validate_recipe` → 模板 / 生成脚本 → 落盘再校验 → 指纹核对。
  * **转换只有一份实现**：运行时函数 `ai_data_figure.apply_stack(header, rows, cols, value_name, cat_name)`（进 `RUNTIME_FUNCTIONS`，公共模块哈希由 `f7aa140e` 变为 `3bf67213`，`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME`）。**按列逐列**取（类别首次出现的顺序恒等于 `stack` 的顺序，与哪一行先有值无关）、只取数值格（空格 / `nan` 不是观测，那一格不产生行）、值保留原文、其余列不进结果。生成的脚本读表后 `header, rows = apply_stack(header, rows, STACK, *STACK_NAMES)`，父进程的 `ai_data_recipe.with_cells_applied`（校验、落盘再校验、`expected_fingerprints` 都经它）调的是同一个函数。转换后是只有两列的长表：值列 `value`（各列名后缀里的单位认得出且一致就接上，`value_mM`，轴标题 `value (mM)`）与类别列 `group`（`stack_names`）；`recipe.y = (值列,)`，类别列做比较的 `x` 或分布的 `group`；`validate_recipe` 对着 `stack_view`（转换后的长表摘要：值列 numeric、类别列 `groups` 里取值个数 = 列数）判，所以取值上限、每组 n（`box_violin_n_small` 等）、`dual_axis_unsupported` 都读同一处。
  * **客观条件（唯一实现 `ai_data_recipe.stack_ok`，本地可核）**：2 到 `STACK_MAX_COLUMNS` 列、互不相同、都在表里、**都是纯数值列**（`kind == "numeric"`；夹着文字的列不支持——要先有处理规则，这里干净地回到规则结果；`cells` / `numcat` / `unit` / `paired` 与它互斥）、不是 `id_like` 列（模型判 `error` / `replicate_unit` / `row_id` 的列另被 `_valid_pick` 的角色核否决）、每列至少 `STACK_MIN_N`（2）个数值格、列名后缀里认得出的单位至多一种（量纲不同的几列不放同一根值轴，`dual_axis_unsupported`）、小表、非矩阵。**上限 K = `STACK_MAX_COLUMNS` = 8**：这里数的是**类别个数**（每列一组，进颜色分组 / 类别横轴），不是同一根轴上的几条线，所以不沿用多列纵轴的 3；取颜色分组上限 `MAX_GROUP_LEVELS`（8，再多颜色分不清），这样每一种备选（含 ECDF 的颜色分组）都放得下，不会有「某个备选因类别太多被剔掉」的参差（类别横轴本来的上限 12 更宽，不是瓶颈）。
  * **谁能触发（规则臂逐字不变）**：① 模型：`picks.y` 给了多列（`_valid_pick`：`multi_y_ok` 或 `stack_ok`，且模型对每列的角色只能是 `measure`）、最终没有有序横轴——`suggest` 在规则已落定别的默认时也采纳（如没有样品名列的 `ctrl, drugA, drugB`，规则会把第一列当横轴）；模型把**另一列**判成 `time` / `ordered_x` 却又说没有横轴（自相矛盾）不采纳。② 用户：`answers.y` 为数组（1–`STACK_MAX_COLUMNS` 个列名，`parse_answers`；有横轴时仍至多 3 个）且没有有序横轴（`answers.x == "none"`，或除这几列外没有日期 / 数值列）。有有序横轴时仍是现有的每列一条线（不变）。③ 规则自己**不**主动用：没有 `picks` / `answers` 点名时，`--arm rules --cases all` 的逐条输出改前 / 改后逐字相同（另对 46 条 × 两种 picks 的 `default_candidates` 全部输出做了逐字比对）。落地在 `_stack_roles`（`_resolve_roles` 的第一步）。
  * **`roles` / `values` 的表达（给前端的约定）**：`roles.y` = 被当分组的列（表里的列顺序，与点名顺序无关）、`roles.x` = `null`、`roles.group` = `null`，**只在这时多一项 `roles.stack: true`**；每个备选的 `values` 同样 `y` = 那几列、`x` / `group` = `null`，多一项 `stack: [列…]`（配方里转换后的值 / 类别列是内部名字，不对外）。前端将来发：`answers = {y: [列…], x: "none"}`——与它收到的 `roles` 一一对应，原样回传就能重出同一批备选。这条路径下 `roles.options.group` 只列整数编码列、`options.x` 是这几列之外的日期 / 数值列。
  * **不支持（一律回规则结果，不出错也不出零候选；在列角色挑选这一步退回，不靠 `validate_recipe` 剔光）**：有文字分组列（「列当分组再分组」）、点名了分组列（含整数编码列）、合画、大表（`validate_recipe` 对非空 `stack` 报 `mark_not_allowed`，摘要的行数据不在内存）。`.xvg` 与 XLSX 走同一个 `_summarize` / 同一个读表表达式，转换在读表之后，自然适用（测试覆盖 XLSX）。支持的配方族：`comparison`（均值 + 原始点、箱线 / 小提琴 + 原始点、柱 + 误差线，类别 = 横轴）与 `distribution`（ECDF 等，类别 = 颜色分组）；其它族在 `_stack_problems` 里 `roles_invalid`（趋势 / 关系图要有序横轴）。
  * **提示词**：`picks.y` 的说明补了一句「每一列是一个条件或一次重复、没有横轴也没有分组列时，把这几列都放进 `y`（最多 8 个），`x` 给 `none`」（`PROMPT_VERSION` 因此变化，缓存自然作废）。留出集追加 HO-25..30 六条（每列一个处理组无样品名列 / 带样品名的四次重复 / 中文列名 / 八列接近上限 / 空格子且列名带同一单位 / 反例：身高与体重两种不同的量，规则本来就对）。测试 `tests/test_ai_data_stack.py`（客观条件表、转换的列顺序与缺失、规则逐字不变、用户 / 模型点名、有横轴仍每列一条线、回退、真 worker 渲染并 `verified`）。

**`roles.y` 必须等于每个备选实际画的列（2026-11-21）**：`default_candidates` 最终的 `ys` 多于一列时（规则自己的宽表多 y、模型点名、用户点名一视同仁），只返回画全这些列的备选——目前只有趋势类（每列一条线）；只用第一列的关系图 / 分组比较 / 分布被去掉，记进 `dropped`（原因码用现有的 `roles_invalid`，`detail` = `multi_y_not_drawn`，不加新码）。去完一个不剩（如量纲不同退到第一列）就回到单列（`ys[0]`）重算，不出零备选，`roles.y` 同步变成单列。这是 main 上规则宽表本来就有的不一致（`roles.y` 三列、`scatter_fit` 只画第一列），因此没有模型时宽表的备选列表也少了只画第一列的那几张（主集 / 留出集里 RC-12、HO-05、HO-15、HO-18 各少一张 `scatter_fit`）；默认的 x / y / 分组不变。

**表头 / 单位行**：只在读表 `status == "unsure"`（已有预览）且用户没指定表头行时多问一次，答案必须是预览里的行号、按它重读要读出合格的表（有数值列）、且与嗅探的不同，才采纳，之后对重读的表再问列角色。**单位行强制不做**（不动读表运行时，`PINNED_RUNTIME_NAME` 不变）。

**接法**：`propose(render="lazy")` 先照常返回文字候选；有可用连接（Key 连接 `first_key_connection(refresh=False)`，其次是适配器支持无工具单轮的订阅登录 CLI，只看已有的能力缓存、不探测；没连、运维关内置 = 没有）时响应多一个 `understanding: {id, state}`，起后台线程（缓存命中则 `ready` 内嵌）。`GET /api/ai/data-figure/understanding/<id>` 轮询（会话认证、项目绑定、只读不联网）：`pending` / `ready`（`answers`、`header_rows`、`roles`、`dropped`）/ `failed`（闭集 `reason`）/ `off`（不存在 / 过期 / 别的项目，不是错误）。前端 `ready` 后把 `answers` 与 `header_rows` 并进原请求再 `propose` 一次、换掉旧会话；没有可用连接时响应里**没有** `understanding` 键、与从前逐字相同（测试钉住，含「有连接时响应只多这一个键」）。不做 `data-overview` 预取，只在显式出图时触发。「重新判断」的后端参数留好（`start(refresh=True)` 忽略缓存），前端以后接。

**时限与强度**：总时限 25 s（表头那次与列角色那次共用，含解析连接——挑连接不联网，只在剩余预算 ≥ 35 s 才对挑中的那一条联网刷新）；**订阅登录（CLI）连接取 `ai_structured.CLI_TIMEOUT_S` = 60 s（待本机真跑后校准；CLI 冷启动慢），排队等那一个 CLI 名额不吃这 60 s；前端轮询上限若仍是 30 次 × 1 秒，比它短，要前端配合放宽**；输出 ≤ 2 000 token；思考强度请求 `low`，但只有 `builtin_effort_args` 对「这个地址 + 这个型号」确认支持才发（官方端点、目录核过的型号），其余一个字段都不发（不靠 400 再降级）。`call_structured` 新增 `effort` 参数，`fixsession.build_model` 透传。

**发给模型的 / 不发的（逐项）**
* 发：表名（相对路径）与工作表名；行数；布局；分组取值及个数；编号线索；每列的名字、类型、空值 / NaN / 文字格个数、最多 20 条去重文字样本（每条 ≤ 60 字）；**本地算出的聚合**（只对数值列与日期列：不同值个数、是否单调、是否全为整数、最小 / 最大）；用户那一句提示（≤ 200 字）；仅 `unsure` 的表发表头预览（≤ 8 行 × 120 字，带原文行号）。摘要超预算（40 000 字）按序收缩文字样本 20 → 8 → 3 → 0。
* 不发：整份数据行（`unsure` 的表头预览除外：表头附近 ≤ 8 行原文，可能含数据值，2026-12-05 订正）；文件哈希与大小；绝对路径与用户目录名；密钥与地址；别的表。表里的文字是不可信数据：JSON 字符串放进 `<data>`、`<` 转义，提示词明说不是指令。
* **本步不发完整数据。**（用户 2026-11-19 已同意摘要、图、脚本乃至完整数据可发给模型；隐私说明文档**先不改**，列为开关打开前的待办。）
* 不写日志、不发遥测、不进诊断包：缓存里有列名，不在诊断包采集清单里；`tests/test_ai_data_roles.py` 钉住（诊断包 zip 里找不到缓存内容与列名、`telemetry.EVENTS` 没有相关事件、任务跑完不调 `capture`、模块不 import 遥测 / 诊断 / 追踪、日志调用只许固定文字）。

**缓存 / 单飞 / 负缓存**：缓存里存的是**模型的原始判断**（校验后的 `Judgement`：列角色、选择、处理规则、采纳的表头行），**不存**按提示算出的建议——每次命中都按**当前完整提示**与规则重新派生（`derive`），所以键与派生结果不会错位（提示只有前 200 字发给模型，规则读的是完整提示；Codex #2068）。`data_dir()/cache/ai_data_roles/<key>.json`，原子写；key = 协议版本（2）+ 系统提示哈希 + 数据字节哈希 + 实际表头行 + **模型看到的**提示（前 200 字）+ 连接身份（provider id + 型号，不含密钥与地址）+ 表；单飞登记另含完整提示摘要且只在 pending 期间存在；TTL 30 天、至多 200 条（按 mtime 淘汰）；坏文件 / 旧版本 = 未命中。失败只做 60 s 内存负缓存（同一 key 不再起任务，不落盘）；同一 `(项目, key)` 在途任务单飞。后台线程只读数据文件、联网、写缓存目录，不碰按项目绑定的状态，故不需要 `bound_project`。

**度量**：`tests/fixtures/data_figure_cases/roles_cases.json`（22 条：18 条规则会出错的——整数批次 / 流水号 / 重复序号被当轴、顺序反了、两个分组列、备注列在前、中文、夹文字格、两种表头问题——加 4 条规则本来就对的对照）；评分有列角色正确率（全部 / 关键列）、默认 x / y / 分组命中率（规则臂 vs 模型臂）、对照被改坏数、表头 / 处理规则命中；`scripts/dev/data_figure_bench.py --suite roles [--arm rules|both] [--real --max-calls N]`，`--max-calls` 按**实际 HTTP 请求数**硬拦，报告含实际输入 / 输出 token 与按定价表估的花费。假回答下的模型臂是录好的理想回答，**只证明链路与护栏，不代表真模型的命中率**。**本步没有对真模型跑过。**

**不做 / 留给后面**：单位行强制；多表文件夹里让模型选表（选表仍是规则或用户的事）；前端轮询与「采纳建议」的交互（文案要用户签字）。

**修订（2026-11-21，维护者同意按实测改）：读懂数据默认用小型号 + 最低档，不行再兜底回用户的型号**（`ai_structured.small_plan` / `ai_catalog.json` 的 `structured_small`）。第 1 步是一问一答的小任务，在 46 条用例上重复跑（OpenAI 官方端点、Responses 协议；「改坏」= 规则本来对的被模型改错）：

| 型号 / reasoning.effort | 次数 | 完成率 | 改坏 | 每张表花费 |
|---|---|---|---|---|
| gpt-6-luna / none | 230 | 99.6% | 0 | ≈ $0.00005 |
| gpt-6-luna / low | 230 | 97.4% | 0 | ≈ $0.00008 |
| gpt-6.1-terra / none | 138 | 98.6% | 0 | ≈ $0.0004 |
| gpt-6.2-sol / low | 138 | 100% | 0 | ≈ $0.0034 |

逐型号问 API 的支持档位：`gpt-6-luna`、`gpt-6.1-terra` 认 none/low/medium/high/xhigh/max（不认 minimal）；`gpt-6.2-sol` 认 low/medium/high/xhigh/max（none、minimal 都不认）；gpt-5 / mini / nano 认 minimal。其余 GPT-6 / 5.6 型号没有逐个核过。发不支持的值服务端回 400。

* **策略表**放 `ai_catalog.json` 的顶层 `structured_small`（与 `effort_origins` 同一份目录、同一套 origin 匹配与出处注释习惯）：按「官方端点 origin + 协议」给 `(型号, effort)`，现在只登记 OpenAI 官方 + `openai-responses` → `gpt-6-luna` + `none`。**不登记 = 行为不变**：Anthropic 官方、第三方 / 自定义端点、账号登录（Bearer）、订阅登录 CLI。用户自选的型号已经是它、或连接自带 `effort`（手动基准显式给的）时不插手。
* **只有调用方显式开 `auto_small` 才生效**（`call_structured` 默认关）：只有实测过的读懂数据（`ai_data_roles`）开；配方排序（`ai_data_model`）没测过，不开。**不影响改图助手 / 智能修复**——它们的型号与档位仍由用户选择与目录决定。
* **兜底**：小型号这一次失败且属于「这把 Key / 这个端点用不了它」——`transport` 里 `http_400` / `http_404` / `http_422`、`auth` 里 `http_403`（`ai_structured._SMALL_UNUSABLE`；能区分到的就是 HTTP 状态，不读服务端错误体）——就**改用用户连接里原本的型号与原有 effort 再试一次**，共用同一个总时限与 `max_requests`（预算 / 时间不够就不试、如实返回小型号那次的失败）。401（密钥被拒，换型号也一样）、timeout、quota、refused、invalid_output、over_budget 都不换型号。进程内记「连接身份（地址 + provider + Key 摘要 + 小型号）不可用」10 分钟（`SMALL_UNAVAILABLE_TTL_S`），期内直接用原型号。
* **`none` 的出路**：wire 层 `RESPONSES_WIRE_EFFORTS = RESPONSES_EFFORTS + none`；`RESPONSES_EFFORTS`（用户可选档位）不含 none，改图 / 修复的校验与连接视图的过滤照旧，所以它们永远发不出 none。目录里 `gpt-6-luna` / `gpt-6.1-terra` / `gpt-6.2-sol` 在 `gpt-6` 前缀之前单列（前缀先中先得），界面档位仍是 low/medium/high；`none` 记在 `hidden_efforts`（`ai_catalog.verified_efforts`），因为前端的档位文案表（`effortLabel`）没有 none，露出来会显示成裸的 `none`。要在界面上露出 none，先让用户签字加文案。
* **缓存键**（`ai_data_roles._identity`）带**实际会用的型号与强度**（`ai_structured.effective_choice`）：换型号 = 不同的判断来源；记下「小型号不可用」之后按原型号算。兜底成功的那份判断仍存在小型号的键下（调用前就定键）。用量记录的 `model` 是最后实际用的那个，`fell_back` 标出换过；两次请求都计入 `requests` / token / 花费。
* 手动基准 `--effort` 加 `none`；`--real --key-file` 仍是「显式给什么型号 / 强度就用什么」，不自动换；`--auto-small`（只用于 `--suite roles --real`，与 `--effort` 互斥）验证自动策略，默认关。
* **只作用于 Key 连接**：订阅登录（CLI）连接走 `_call_cli`，`small_plan` / `effective_choice` 对 CLI 连接一律「不适用」，型号与强度仍由 CLI 连接自己决定，缓存身份仍是 `cli_identity`。

## 修订（2026-11-23，用户决定）：按画布的出版规范出图（`ai_data_propose.parse_spec`、`ai_data_template.style_from_profile`）

**起因**：模板的样式只读内置默认规范（`profiles.load()` 无参），不看画布选的期刊——同一个项目里编辑器按期刊检查图，数据出图却另起一套。用户原话：「是的，直接按照该期刊的图宽和字号出图，同时我也希望面板中就直接有修改的地方，不用到设置里就能更改，这样用户看起来更加直观」。

**决定**：

1. `propose` 多一个可选的 `spec`：前端按画布绑定解析好的出版规范（`lib/specBinding.resolveDocumentSpec`，期刊覆盖已并入、快照优先那套取舍只在前端一处）。后端过 `profiles.validate_spec` 后只取模板要的数字，**不在 `ai_data_*` 里重做合并**。不带 = 默认规范，样式、脚本、响应逐字不变。 **判据不是画法（2026-11-27 更正）**：`axis_policy.enclosed_spines` 为 False 只表示这份规范不要求四周边框（期刊底、自由排版），模板只在它为 True 时才取；False 时沿用具名默认（四周边框）——此前一选期刊就把上、右边框去掉，是把「不要求」读成了「去掉」。
2. **栏宽**：`widths_mm.single / double` 有就用；缺的那档按规范的唯一读法 `profiles.derive_page_columns` 取（最窄一档当单栏、最宽一档当双栏，只有一档就两处都用它）；一档都没规定才落到具名默认 `_STYLE_DEFAULTS`——期刊没写就是没写（ADR 0155 §2），不拿别家规范的数字补。
3. **字号**（同日用户再定，原话：「出图的时候，首要条件就是字号符合期刊的规定的字号范围，然后再在不干涉的情况下，选用字号范围内的最大值，同时还要保证相同对象的字号大小一致」）：
   * 请求另带 `font_range: {min_pt?, max_pt?}`——**期刊自己规定的**上下限（前端 `journalStyleTargets`，按 `journalSources` 认，不把中性底的兜底数字当成期刊的规定）。
   * 有上限：刻度、轴标题、图例都从上限起；只有下限：从默认 9 pt 与下限中较大的起。
   * 「不干涉」由生成的脚本自己保证：`tight_layout()` 之后调公共模块的 `fit_fonts(fig, 下限)`——相邻刻度数字相交、轴标题 / 图例伸出图外、坐标区里的图例占了坐标区宽或高的四成以上时，**同一类文字一起**退 0.5 pt，直到不干涉或退到下限（没规定下限时最多退到 8 pt）。三类各自一个字号，所有子图一致。
   * 没带 `font_range`（没选期刊 / 期刊没规定字号）：正文字号（默认 9 pt）夹进规范允许的范围、图例小一号，脚本里没有 `fit_fonts` 这一行，与从前逐字相同。下限为 0 = 没规定，不当数字用。
   * **面板标号不在这个范围里**：期刊的字号上限常常只管「其余文字」（Nature：分图标号 a / b / c 要 8 pt 粗体，其余文字最大 7 pt）。模板现在不画面板标号，图里只有刻度、轴标题（含分面的子图标题）、图例三类；以后模板要自己画标号，按期刊的 `info.panel_label` 单独处理，不并进这三类、不参与退字号。
   * 面板显示的是期刊的字号范围，不是某个默认字号（用户原话：「直接显示期刊的字号的上下限范围，不直接显示默认字号」）。
4. 候选会话记下这份样式（`Session.style`），提交按同一份出脚本：选中的预览与落盘的图同宽同字号。规范进幂等键（换期刊必须重新出图）。
5. 规范不合法（不是对象 / 过大 / 过不了校验）**不让出图失败**：退回默认规范，响应带 `spec_fallback: true`。规范有效时响应带 `figure_style`（实际用的栏宽、起始字号与接受了的期刊字号范围），面板如实显示、前端不另算。
6. 规范只在本机使用：不进「读懂数据」发给模型的内容，不进遥测。
7. 前端：数据页的草稿自带一份规范绑定，初值取打开数据页时那张画布的绑定（**期刊是按画布存的，不是按项目**）；右栏最上面「期刊」一行直接改（批量出图也读它），只改草稿、不动被盖住的那张画布；新图落到的新画布带上同一份绑定，编辑器按同一本期刊检查这张图。

8. **图例放哪**（同日用户再定，原话：「如果真实字形轮廓碰到曲线，可以挪到图外。我更希望这个过程更灵活，当足够在图内放置的时候就放图内，不够的时候就放图外」）：所有从数据生成的脚本在 `tight_layout()` 之后都调公共模块的 `fit_fonts(fig[, 下限])`，它先摆图例（`place_legends`）——现在的位置不压数据就不动；压了就把图内 8 个位置挨个试，第一个不压的就用；都不行才挪到坐标区正上方排成一行（宽度不超过坐标区，排不下换行），再排一次版让位。「压到」的判法（`legend_hits_data`）与预检的图例干涉检查同一口径（与 tavotto-e8 对过，将落在 `docs/sciviz/validation-spec.md` V-011）：图例一侧取真正挡住数据的东西——有不透明底框取整块框，无框只取每条文字和每个色块的外接框（各外扩 1 px，不做到字形轮廓）；数据一侧用真实几何（线段、点位加记号半径、填充路径、误差线的线段）。带期刊字号下限时，图外的图例比坐标区宽、或高过坐标区四分之一，图例这一类再往下退字号。

**没做**：配色仍是模板里的 Okabe–Ito（规范推荐的色表不随 matplotlib 提供）；线宽、字体在期刊没规定时仍是具名默认。

## 修订（2026-11-24）：画错了的先堵上——没画的行都要有数、空分组不废整张图、误差列不是测量值

**起因**：用户 11-23 说这条流程「科学性和严谨性的表现不足」；对照 nature-figure 的审计（#2128 §5）指出几处，逐条读码并用最小表复现后属实的先修（顺序用户定：先堵漏洞，再做「依据 + 需要你确认」）。

1. **没画的行都要有数（sciviz G-055）**。`unplotted_rows` 以前只数「横轴不是值」的行；脚本里其余几处跳过一行的地方（类别 / 分组 / 分面 / 个体那一格是空的；比较类、分布类、散点类里纵轴是空的或 NaN）都没有数。现在每一处都有对应的原因码（`category_empty` / `group_empty` / `facet_empty` / `unit_empty` / `y_missing`，加上原有的 `x_not_a_value` / `not_a_number`）。折线的纵轴空格仍是缺失（线在那里断开，看得见），不算没画。大表在缩减那一遍里一并计数（`key_empty` / `y_invalid`），总数精确、行号给前 100 个。界面不新增提示（用户 11-17：画完不提示少画行）——数是算准了放在响应与提交结果里。提交后的核对 `goal.rows_plotted` 只把「有数据却没画上」的行算作没达成；纵轴空着的行（`y_missing`）是缺失，不让任务因此变成「部分完成」，但照样列在结果里。
2. **一格空的分组不废掉整张图**。取值规则（每组 n、趋势的不同 x 个数、同 x 重复……）以前按整张表分格，分组那一格是空的行被当成「只有一个点的一组」，整张趋势图会被判成 `trend_too_few_x`、箱线图被判成 `box_violin_n_small`，而脚本其实根本不画那一行。现在取值规则只看这份配方真会画的行（`drawn_rows`），那一行照常进「没画的行」。
3. **误差列不是测量值（G-053）**。名字在说「我是误差量」的数值列（`adf.error_kind`，只看列名的词、不做子串匹配，**宁可认不出、不可认错**——认错 = 把一列真的测量值悄悄踢出候选：整个名字就是 `sd` / `stdev` / `stddev` / `stderr` / `err` / `error` 或含中文「标准差 / 标准误 / 置信区间 / 误差」才单凭名字算；其它含误差词的名字（`mass_sd`、单独的 `sem` / `se` / `std` / `ci`）要表里另有它修饰的那一列才算，所以 `SEM_depth_nm`（扫描电镜测的深度）、`Se`（硒）、`std_curve` 不算）规则不拿它当纵轴 / 横轴——以前 `dose, mean_response, sd` 会把 `sd` 画成第二条线，`group, mean, sd, n` 会把 `sd` 当横轴。用户自己点了它、或去掉后一个数值列都不剩时不去；右栏下拉里仍然列得出它。名字只说 `err` 的记 `unknown`，**绝不当成 SD**（给之后「误差线：需要你确认」留依据）。

4. **拟合线的系数可追溯**。以前斜率 / 截距只在脚本运行时算，哪里都查不到。现在 `tpl.fit_report` 用与画图同一个 `linear_fit`、同一份数据算出每条线的 `{y, group, panel, n, intercept, slope, log_x, log_y}`（对数轴那一维是 log10），候选响应与提交结果里各带一份（`fits`，没有拟合线就没有这一项），脚本的来源注释下面多一行 `# tavotto-fit: {…}`（一行 ASCII JSON，标明是生成那一刻的数；之后数据变了脚本仍然现算现画，这行不会跟着变）。没有拟合线的脚本逐字不变。

**还没做**（同一批审计里属实的）：已汇总的表（均值 + 误差 + n）还没有专门的画法（应画成均值 + 现成误差列的误差线，而不是把均值当原始观测）；某一组 n < 2 时柱照画、误差线不画，说明文字仍写「误差线是标准差」。这两条要动画法与文案，和「依据 + 需要你确认」一起做。

## 修订（2026-11-22）：第 2 步之一——不该连线的折线（准则 G-018 / G-052；`ai_data_recipe.default_candidates` / `ai_data_roles._x_measure` / `ai_data_propose.parse_answers`）

**问题**。第 2 步考卷（`tests/fixtures/data_figure_cases/recommend_cases.json`，41 条）的天花板测量里，规则给出的候选含 `forbidden` 画法 6 条，其中 3 条被标「推荐」（P03B、P04B、H01）——都是「两个独立测量值之间画了折线」。规则看到一个数值列能当横轴就把趋势类排在最前，只判到「列是数值」，没有判「有序自变量」（G-018：折线只用于时间、剂量、浓度这类有序横轴；两个独立测量的量之间没有 key，用散点、不连线）。

**不靠模型：判不了，规则臂不变**。在考卷 41 条 + 读懂数据 52 条里、规则会选出数值横轴的那些表上，逐列看数据事实（不同取值占比、是否按行序单调、是否带小数）：
* 带小数不是线索：`time_min`（HO-02）13 个互异、单调、全带小数，是时间；
* 行序单调不是线索：`height_cm`（RC-21）、`count`（RC-04）单调却是测量值；`height_cm`（HO-29）不单调、全带小数，标准答案却是有序量；
* 同名同量也不是线索：`grain_size_um` 在 HO-04 是有序量、在 P04B 是测量值；P08A（温度 4 / 25 / 37）与 P08B（批号 1 / 2 / 3）连整数列的形状都相同。

「互异（占比 ≥ 0.8）且行序不单调」在这些表上没有反例，但那是文件的行序、不是变量的性质（乱序的时间序列、按别的列排序的剂量曲线都会被误判），而误判的代价是把规则本来对的时间序列 / 剂量曲线改成散点。所以**不加启发式**：没有模型判断时，规则的结果与从前逐字相同（测试钉住）。

**靠模型的列角色：判得了**。模型把规则（含模型自己的选择）此刻选作横轴的那一列判成 `measure`（`time` / `ordered_x` / 没给角色 = 现状）→ 趋势类（`line_points` / `line_band` / `line_units`）不出，关系类（`scatter_fit`、`scatter`）排前，`roles` 与候选一致。实现：
* 事实由**已校验的列角色**在 `ai_data_roles.interpret` 里派生（`Understanding.x_measure`，不改提示词、`validate_roles_shape`、缓存格式；缓存只存原始判断，照旧现算），经 `to_payload` 进 `answers.x_measure`——值是**列名**。它不是对 x / y / group 下拉的改动（不进 `picks`、不算「用户动过下拉」）；`ai_data_propose` 把 `x_measure` 加进 `_ANSWER_KEYS`（否则被 `parse_answers` 静默丢掉、也进不了幂等摘要）、经 `confirmed_from` 进 `picks`，并算 `_user_took_over`（请求已带模型建议，不再起模型任务，避免「采纳 → 再来一次 → 再起任务」的循环）。
* **用户优先靠绑定列名**：`default_candidates` 只在 `roles.x_ord == picks.x_measure` 时生效；用户在右栏换了横轴、或请求只带 `x` 不带这个键，折线照常。`interpret(fixed={x: …})`（用户已定横轴）不派生。
* 不会出零候选：x 不是数值（日期）、或关系图资格不过时不拿掉趋势类；同一组里 `scatter_fit` 不合格退到 `scatter`，第二组的 `scatter` 不重复出。拿掉的趋势类记进 `dropped`，复用 `roles_invalid`（`detail=x_is_measure`，先例 `multi_y_not_drawn`），**不新增错误码、不新增界面文案**；理由码复用 `scatter_fit` / `scatter`。
* 备选理由里「两个量都是测量值」这一档（G-039 的 data_fact）目前没有专用的理由码：建议另议（见本次汇报，由维护者定文案）。

**G-052（同一个 x 有重复观测时不逐点连线）**：规则一直有——`line_duplicate_x_unconfirmed`（逐点连线按「分组 + x」查重复，没有确认的个体编号就剔除，只剩汇总线 + 误差带 + 原始点）。核对考卷 P09A / P09B / P10B / P08A 与 N03、P04B：P09B 的候选是 `line_band`、`scatter_fit`，`line_points` 在 `dropped`；没有需要改的代码，只补了看护。

**另一个来源（2026-12-03）**：「让 AI 整理数据」收尾时模型也能在 `finish(plot)` 里用 `x_kind: "measure"` 说明横轴是测量值，转成同一个 `answers.x_measure`，见 [0215](0215-data-figure-model-written-scripts.md) 2026-12-03 修订；规则自己不猜，这里的结论不变。

**前端依赖（必须另做）**：现有前端（`web/src/lib/dataUnderstanding.ts`，origin/main 与 d2f-roles-ui 一致）的 `suggestionFrom` 只拷 `x` / `y` / `group` 三个键，`diffSuggestion` 在三项无差别时返回 null 不再出候选——P03B、P04B、N03、H01 正好是模型与规则的 x / y 一致、只有角色不同。所以本修订在**产品里还没有效果**：旧前端不会出错（多出的键被忽略），但要前端把 `answers.x_measure` 并回 `propose` 才生效（建议 `Suggestion` 多带这一个键，「与当前 `answers.x_measure` 不同」算一处差别，且不计入「用户动过下拉」）。

**度量**（`scripts/dev/data_figure_bench.py --suite recommend --arm rules [--ideal-roles]`；`--ideal-roles` 把标准答案里每列的角色当「理想模型」走真的 `interpret` 回放，只打印、不写回）：
| 数字 | 规则臂（不变） | 理想列角色 |
|---|---|---|
| ① 第一名在 `acceptable_top`（基线） | 25 / 41 | 27 / 41（+P04B、N03） |
| ② 只重排现有候选最多 | 28 / 41 | 28 / 41 |
| ③ 换进合法全集最多 | 29 / 41 | 29 / 41 |
| ④ 需新能力 | 12 / 41 | 12 / 41 |
| forbidden 被标推荐 / 出现在候选里 | 3 / 6 | **0** / 3（余下是 P02A / P02B / P07B 的 `bar_error`，不在本步范围） |

P03B 与 H01 的第一名仍不对：标准答案要 `scatter_identity`（等比例 + y = x）或配对连线，模板还没有（第 2 步之四）。

## 修订（2026-11-24，用户决定）：一张主图 + 依据 + 需要你确认（`components/datastudio/CandidateStage.tsx`、`DataPanel.tsx`、`ai_data_propose.candidate_facts`）

**起因**：用户 11-23 原话——「我希望从数据到图这个功能，同时具备好入手和科学性。就像一个老师或者科研助理在给建议，而不是直接画完了，结果画出来的图不够科学严谨。」四宫格是「替你画完」；严谨做了也看不见。顺序他定的是：先堵漏洞（上一条修订）→ 这一步 → 按科学任务推荐 → 补画法。

**决定**：

1. **一张主图 + 小图切换，点「创建可编辑图」才生成**。选中的候选显示成一张大图（默认第一张，推荐），下面一排小图 + 画法名；点小图 / 方向键只换预览，不发请求、不生成脚本；主按钮才调提交。候选图渲染宽度从 640 提到 1440 像素（主图在 2 倍屏上约 700 CSS 像素宽）。原来的引导句「点一张，放进画布接着改。」不再显示。
2. **依据句**：主图下面一行灰字，封闭句式、按后端给的数拼，不用模型的自由文本（没连 AI 时也有这句）。句式用户定：「依据：按 3 组各 8 个数值绘制；另有 2 行因缺值未计入。」其余形状类推（折线「……，横轴有 N 个不同取值」；散点「按 N 个点绘制，每行一个点」）。后端 `candidate_facts` 给 `{rows, drawn, groups, n_min, n_max, x_values, skipped_missing, skipped_other}`：数的是这份配方真会画的行；没画的行分两类如实说（那一格是空的 / NaN = 缺值，是文字 = 不是数值），两类之和等于 `unplotted.count`。这是 sciviz G-039 三档理由里的「数据事实」一档；「感知依据」仍是每种画法原有的那句说明，「目的」留给下一步（模型推断任务）。
3. **需要你确认**：右栏列角色下面一个小标题 + 与现有行同款的下拉，只放**会改变画法或统计含义、而系统没法自己确定**的项。确认只来自用户的点击：
   * 「误差线」（当前预览的候选带误差线 / 误差带、且用户没点过时出现）：标准差 (SD) / 标准误 (SEM) / 95% 置信区间。写 `answers.error`，后端把所有候选里「均值 ± 误差」的层换成点选的那一种（`with_error_summary`），响应带 `error_confirmed`。没点 = 模板默认的均值 ± 标准差，并留在「需要你确认」下面；任何一次点选（包括仍选 SD）都算确认。
   * 「重复测量」（懒模式替用户按「不确定」处理了 `pick_design` 时出现）：还不确定 / 不是，每行是不同的样本 / 是，同一个样本测了多次。写已有的 `answers.design`（`unsure` / `independent` / `repeated`）。
   * 已确认的项从小标题下移到列角色那一组里（仍可再改）；没有待确认项时不显示小标题。
   * 模型的建议永远写不出这两个键（`ai_data_roles._PICK_KEYS` 是闭集 `y / x / group`），前端自动套用建议的逻辑也不碰它们；改它们不算「用户动过列角色下拉」，不重起也不丢掉读懂数据的任务。
4. 右栏这一组行的标签列从 44 px 加宽到 56 px（放得下「重复测量」四个字），所有行同宽、控件左缘对齐。
5. 换了 `answers` 重新出候选后，预览尽量保持同一种画法（按画法身份认，不按候选 id），没有了回到第一张。

**文案**（全部由用户看过本地真页面后定，2026-11-24：「可以，继续推进」）：主按钮「创建可编辑图」；小标题「需要你确认」；标签「误差线」「重复测量」；选项见上。

**还没做**：图创建之后在问题面板里切换误差线类型（11-21 批的那一处，涉及改已有脚本）；已汇总的表画成均值 + 现成误差列的误差线；某组 n < 2 时的说明；「重复测量」选「是」而表里不止一个编号列时让用户选哪一列。

## 修订（2026-11-25，用户反馈）：切换数据文件时按表记住草稿（`web/src/store/dataFigureStore.ts`）

用户原话：「左侧这些文件我在来回切换的时候，每切换一次，这里的图都要重画，这个不应该是画了一次就可以保存吗」。原来数据页同一时刻只有一份草稿，`select` 一律清空重来（重读概览、重新 `propose`、缩略图全部重画），而后端的候选会话本来就留 30 分钟。

- **留存**（只在前端，模块内的列表，不进 zustand 状态）：切走时把**已完整**的草稿（候选出齐、缩略图都已到或已判失败、没在出图、没出过错）整份存下，不放弃它的后端会话；切回来按「表（合画是有序的一组表）+ 各表头行 + 出图用的期刊绑定」命中就整份放回，不读表、不出候选、不重画。半成品不存。
- **失效**：清单里文件 `size` 与**发出出候选请求那一刻**记下的不同（大小跟着候选走，不在切走时才记；出候选时清单还没读到大小的草稿不留存——没法验证就退回从前的行为）；从候选响应到达起超过 30 分钟（与后端 `SESSION_TTL_S` 同数，取响应到达时刻、偏保守）；期刊绑定不同；换项目（全丢并放弃会话）；条数上限 `MAX_SESSIONS − 1 = 5`（当前草稿占一个），超了丢最久没用的并放弃它的会话。
- **兜底**：还原后缩略图取不到（会话其实没了）→ 静默带着现有答案重出一次，不循环；提交回 `propose_session_expired` / `propose_data_changed` 走原有的静默重出。
- **会话去向**：当前草稿存不了（半成品、文件变了）时，无论要去的那张表命没命中留存，都先放弃它的后端会话（不留既不留存也不放弃的会话占后端名额）。
- **不变的**：关掉临时标签 = 这份草稿不要了（丢并放弃会话），别的表的留存保留；提交成功变成正式的图之后不再留存。
- **已知缺口**：大小没变但内容变了的文件比不出来，还原出的是旧图，到提交时后端回 `propose_data_changed` 才重出；浏览器图片缓存给出旧缩略图时同此。读完概览但没有候选的终态（全是文字 / 要点表头行等）不留存，切回会重读。

## 修订（2026-11-24）：已汇总的表——把现成的误差列画成误差线（`ai_data_recipe.paired_error` / `FigureRecipe.err`、`ai_data_template`、`ai_data_propose`）

**起因**：上一条修订把名字在说「我是误差量」的列从纵轴 / 横轴里踢了出去，但只是忽略它：`dose_uM, mean_response, sd` 只画了均值、误差没了；`group, mean, sd, n`（一行一个组）仍按「每个均值是一次原始观测」去算均值 ± 标准差、箱线、分布。用户批的顺序是「……再把现成的误差列画成误差线」，且「误差列类型不明时给『不确定』选项、绝不默认成 SD；名字写了 sd / sem 的就按名字」。依据：sciviz **G-053**（误差量不是观测，汇总过的数据不能再汇总）、**G-065**（误差线必须写明 SD / SEM / CI 以及 n 数的是什么）、G-055（没画的观测要有计数）。

**事实**（都由规则按列名与行数据判，模型 / 用户点名不写；不新增子开关，仍在 `ai.taf.enabled` 后面）：

1. **配对**：`paired_error(摘要, y, axes)` 回答「`y` 配着哪个误差列」。名字规则只有一份——`adf.error_match`（`error_kind` 是它的第一个返回值）：`mass_sd` ↔ `mass`、`response_sem` ↔ `mean_response`；光秃秃的 `sd` / `sem` / `err` / 中文词配「恰好一个测量列」（去掉误差列、样本量列、编号列与 `axes`——横轴等不是测量的列），多个时只认名字带 `mean` / `avg` / `average` 的那一列；**同一个测量列有不止一个误差列、或配对有歧义 = 不配**（宁可不画，不猜）。`SEM_depth_nm` 一类仍不是误差列（判据没放宽）。名字恰好是 `n` / `count`、表里又有误差列陪着的数值列是**样本量列**，规则不当它纵轴 / 横轴（用户自己点了照点）。
2. **配方**：`FigureRecipe.err`（误差列名，默认空）与 `err_kind`（闭集 `sd` / `sem` / `ci95` / `unknown`）。贯穿校验 → 脚本（来源注释里有配方、脚本多一行 `ERR = '…'`）→ 提交。空 = 与从前逐字相同（脚本、配方字典、期望指纹都对拍过）。校验：只许比较 / 趋势类、恰好一个 `y`；`err` 是另一列、纯数值列；与个体编号 / 配对 / 把列当分组互斥；图元只许点（比较）/ 点、线、阶梯线（趋势）且都不带汇总；画的行里（纵轴有值的）误差不能为负；每个位置恰好一行。`err_kind` 与 `err` 同有同无（G-065）。比较类带 `err` 时横轴可以是「每格都不同的文字列」（本来要有重复取值才算分组）——只对 `err` 配方放宽。模型的配方带 `err` / `err_kind` 一律丢掉（`recipe_unknown_key`）：模型说的「这是 SD」没有依据。
3. **备选**（`default_candidates`）：表是「已汇总」的形状——配得上误差列、且每个位置恰好一行（有序横轴：分组 × 分面 × 横轴取值；否则类别 × 分组；没有分组列时表里**恰好一个**每格都不同的文字列当类别轴）——才多出：`line_err`（趋势：点 + 线，误差线取自误差列）与 `points_err`（比较：一类一个点），排第一。这种表**不再给**均值 ± 误差、箱线、小提琴、ECDF、直方图、核密度、均值线（备选闭集里剔掉，`dropped` 记 `summarised_not_raw`，`detail` 是被剔的图元）；只画给定点的散点 / 普通折线仍可在 `*_err` 之后。有重复测量的表**行为不变**（误差列照旧被忽略）。`err_kind` 取自列名（`sd` / `sem` / `ci` → `ci95` / 只说「误差」→ `unknown`），用户的 `answers.error` 只确认 `unknown` 的现成误差列，不把已声明的 SD 等改名。原始重复值算出来的误差仍按选择重算。
4. **画法**：`ax.errorbar(x, y, yerr=误差列的值, fmt='none', …)`，线宽 / 帽 / 颜色与「均值 ± 误差」的误差线同一套；误差格是空 / NaN（或运行时变成了负数 / 文字）的点照画、只是没有误差线。公共模块多了 `comparison_error_points` / `trend_error_points`，`comparison_data` / `trend_data` 多一个可选 `err`（与取值同一份行过滤，不另写一遍）。
5. **响应**：`error` 报 `sd` / `sem` / `ci95` / `unknown`；多 `error_source`（`column` 取自现成误差列 / `computed` 用重复值算的）、`error_column`、`error_stated: true`（种类是**列名自己说的**——不是 `unknown`、不是用户点的；界面据此写「取自列名」而不是「需要你确认」）。`error_confirmed` 语义不变：只有用户发了 `answers.error` 才是 true。`facts` 数的是画进去的行；误差格缺失的行是画了的、不算没画（`unplotted_rows` 不变）。
6. **算出来的误差线 n < 2**（同一批审计里的另一条，只给事实）：均值 ± 误差的 `errorbar` / `band` 层里，只有一个值的位置没有误差线 / 带——每个这样的备选多 `error_missing_for: [标签…]`（比较类是类别 / 分组 / 分面，趋势类是横轴取值；用的是脚本画图的同一批函数；至多 50 个；空则没有这一项）。不写文案、不改界面。

**核什么、不核什么**（2026-12-28 修订提案）点与线两层照旧按 label 核对。取自误差列的误差棒单列在配方图层之后，覆盖范围按实际可绘制的线段报告。关于核对端点的范围和限制，见下文。

**新增的闭集**：配方 `err` / `err_kind`（`ERR_KINDS`）；备选码 `line_err` / `points_err`；拒绝码 `summarised_not_raw` / `error_values_negative` / `error_cells_not_unique`（`REJECTIONS`，前端 `errors:backend.<码>` 文案由前端那一步补）；响应键 `error_source` / `error_column` / `error_stated` / `error_missing_for`。

**没做**：已汇总的表上「柱 + 现成误差线」；多个 y 列、有个体编号、合画、大表的现成误差列；误差类型 `unknown` 时右栏「需要你确认」里加「不确定」之外的选项文案（前端）；图创建之后切换误差线类型；n 数写进图注（图里仍不写任何自动脚注）。

**补充（2026-11-25，接手核对与界面）**

- 类别轴那一列：没有分组列、没有有序横轴时取「每格都不同的那一个文字列」，**名字像编号的列（`sample` / `id`）也算**——已汇总的表里它就是每一行的名字；没有误差列的表不受影响（仍不把它当类别轴）。这一列在响应的列角色里如实报成 `group`（右栏「分组」一行显示它），误差列不再列为横轴的备选（右栏不出现「横轴 / 不要横轴」一行）。
- 界面（`CandidateStage` / `DataPanel` / `lib/dataBasis.ts`）：两种画法的名字「点 + 误差线」「点 + 折线 + 误差线」；说明句不重复列名，列名只在依据句里（「依据：按表里的 N 行绘制，每行一个点；误差线取自「列」列」）；算出来的误差线缺位置时依据句末接「N 处只有 1 个数值，算不出误差线 / 误差带」，只有一处时直接点名，多处的位置在该行的 `title` 里；「误差线」一行——列名自己说明了种类的不进「需要你确认」，`unknown` 的进并显示「还不确定」。文案由用户 2026-11-25 过目同意（「这些文案都可以」）。
- 推荐考卷（`tests/support/data_figure_recommend.py`、`recommend_cases.json`）：写考卷时这种画法还没实现，记作 `missing` 的占位码 `errorbar_from_columns`；实现后按族落成 `points_err`（比较）与 `line_err`（趋势）两个 `coded` 码，三条用例（RC-P06A / RC-P12A / RC-H05）的 `acceptable_top` 相应从占位码换成这两个码——标准答案的含义（用表里现成的误差列画误差线）没变。规则第一名落在标准答案里：25 / 41 → 28 / 41。

### 修订提案（2026-12-28）核对数据图中每条误差棒的两个端点

此前，数据图模板根据点和线的标签在工作进程的图元清单里找对应数据。误差棒容器没有普通的标签字段，中心值没变而误差宽度配错也能通过核验。这一修订更新上文「核什么、不核什么」中有关误差棒的部分。

1. 在比较图、分布图和趋势图模板中，根据配方及当前读数逐条计算应画的误差线段。沿用图中实际坐标、图层顺序、各组位置、误差列归属和个体汇总口径。水平误差棒交换两个坐标。带限定项的测量分别取所选来源的上下偏差。分箱图将所有横向分箱边界和所有纵向偏差按图元清单中的顺序合在同一个容器中核对。缺失误差不补零，实际给出的零保留两端。没有任何可绘线段的图层标记为 `errorbar_no_segments`。
2. 父进程在工作进程返回的清单里按坐标区和显式容器身份（ADR 0083）匹配。容器序号可以变化，每个容器只用一次。核对数据指纹里 `bars` 的形状和逐端点坐标摘要。预期有误差棒时，缺失、重复、额外容器或指纹不符都不能判作相符。没有测到指纹则记录为无法核验。新增核验项的标识不带分组原文。
3. 不改变选型、绘图脚本、数据传输或样式。核验只能发现预期值与实图的不一致，不能证明误差列选得对或统计量定义正确。独立手算和真实图元测试仍然需要。尚不覆盖误差带、箱线、小提琴、误差帽的外观及其他图表脚手架的容器。

[故障注入对照](../acceptance/data-figure-errorbars.png)据 [Organ geometry channels reproductive cell fate in the Arabidopsis ovule primordium](https://doi.org/10.7554/eLife.66031) 图 2C 源数据重绘（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。同一份原表的 5 个均值不变，仅在临时脚本里故意反转 SD 的对应顺序。旧核验通过，新的核验拒绝这张有 8 个端点错误的图。正常脚本在两版上绘图相同。

回归测试见 `tests/test_ai_data_errorbar_verification.py`、`tests/test_ai_data_err_column.py`、`tests/test_ai_data_error_oracle.py`。

## 修订（2026-11-25，用户决定）：「读懂数据」用哪个 AI，可以选、可以关（`ai_data_aichoice`、`GET|POST /api/ai/data-understanding`）

**起因**：用户原话——「这里应该需要有一个小图标，点击后可以打开列表，让用户可以选择进行分析的ai。也可以选择关闭。」（指「从数据到图」左栏数据抽屉；「分析」= 第 1 步「读懂数据」。）此前它自动用第一个可用连接，用户既不能选、也不能关。

**决定**：

1. **三种选择，存在后端**（应用级，不是按项目）：`ai.taf.understanding`——缺省 = `auto`（行为逐字不变）；`{"mode": "off"}`；`{"mode": "connection", "connection": "<连接 id>"}`。连接 id 沿用现有的：Key / 账号登录 = provider 记录 id，订阅登录 = `sub:codex` / `sub:claude`。**畸形 / 不认识的 mode 一律当 `off`**（宁可不发数据，也不把坏配置当成 `auto`）。
2. **判据只有一处**：`ai_data_roles._available_connection()` 经 `ai_data_aichoice.resolve`。`off` → 没有连接；指定连接 → **只找那一个**，此刻用不了（被删 / 未登录 / 不在能力缓存里 / 被判不可用）= 没有连接，**绝不悄悄换成别家**（那等于把用户的数据发给他没选的服务）。
3. **指定连接必须显式传下去**：以前 Key 连接只靠 `call_structured` 自己再挑一次「第一个 Key 连接」（并联网刷新令牌），只对订阅登录（CLI）连接才把挑中的传下去。指定连接时这样会把数据发给 A 而不是用户选的 B，所以现在 `start(...)` 在 `mode=connection` 时把解析出的连接显式传给 `judge`，并只刷新**被选中的这一条**（`ai_data_aichoice.refresh_key`，后台线程里；刷不动 = `no_connection`）。`auto` 下传给 `call_structured` 的参数与从前完全一致（`tests/test_ai_data_understanding_choice.py` 钉住）。
4. **出站入口清单**（数据出图里会去找连接 / 调模型的地方，全仓 grep）：只有两处——`ai_data_roles`（`start` → `_run` → `judge` → `ai_structured.call_structured`）与 `ai_data_model.propose_recipes`（产品里目前没有调用方）。两处都服从上面的判据：`off` 时一个请求都不发、也不读磁盘里旧连接的判断（`start` 在查缓存之前就返回）。其余 `ai_data_*` 模块没有任何模型 / 网络调用。
5. **可选清单**（`options`）：此刻真能用于「读懂数据」的连接——Key 连接（与 `first_key_connection` 同一套跳过规则）与订阅登录里 `supports_structured()` 且解析得出型号的；每项 `{id, label, logo, vendor, kind: "key" | "subscription", model}`，label / logo / vendor 沿用连接视图的字段，**不含密钥 / 地址 / 令牌**。只看本地配置与能力缓存：不联网、不刷新令牌、不探测。
6. **接口**：`GET /api/ai/data-understanding`（轻量，随连接状态变化可反复取）与 `POST /api/ai/data-understanding`（body 只认 `{mode, connection?}`，多余键 / 类型不对 400 `propose_input_invalid`；`connection` 的 id 不在此刻的清单里 400 `understanding_connection_unavailable`，什么都不写），都在 `ai.taf.enabled` 后面、走会话鉴权 guard。`/api/ai/data-files` 多带 `understanding: {state: "on" | "off" | "none" | "unavailable", mode, connection, options}`；`understanding_available` 保留，语义 = `state == "on"`。`propose` 在 `off` / `unavailable` / `none` 时响应里没有 `understanding` 键（原有的 None 路径）。
7. **换连接后的缓存与在途任务**：缓存键、单飞登记键、60 s 负缓存键都含连接身份（Key = provider id + 实际型号与强度；CLI = agent + 型号），换连接不会命中上一个连接的缓存 / 任务 / 负缓存。写入接口另会清掉「身份与新选择对不上」的任务登记（不分项目——选择是应用级的；同一连接的任务不动），用旧连接判断出的建议不再被轮询到（回 `off`）。**已经发出去的那一次请求收不回**（后台线程在途；它的结果只会落进缓存，不会再被用）。
8. 不加任何遥测；用户的脚本与数据不被改动。（**修订 2026-12-04**：数据出图的「结果」现在发一条匿名统计 `data_figure_result`，只含闭集枚举与分档，见 [ADR 0231](0231-data-figure-feedback-loop.md) 三期；「读懂数据」的角色与含义仍不进遥测。）

**没做**：界面（小图标与列表，前端另做）；订阅登录的能力缓存为空时指定的订阅连接是 `unavailable`（前端在连接状态到达后重取）。

**界面**（`components/datastudio/DataAiChoice.tsx`、`DataDrawer.tsx`、`useConnectAi.ts`、`store/dataFigureStore.ts`；用户 2026-11-25 看过本地真页面后回「可以，就这样继续」）

- **位置与形状**：数据抽屉左下角一枚扁平的图标按钮（ghost，悬停 / 展开才有浅灰底；浮着、不占布局高度，清单底部留出内边距）。`none`（没有任何可用的 AI）不出图标，仍是原来居中的「连接 AI 以供智能分析」胶囊；其余三种状态靠**形状**区分：在用 = 当前连接的厂商图标（没有则星光）、关了 = 星光加一道贯穿的斜线（图标集新增 `SparklesOff`）、指定的用不了 = 拔掉的插头。悬停提示与无障碍名是同一句：「分析用的 AI：{{name}}」/「不用 AI 分析」/「该模型无法连接，请换一个尝试」。
- **列表**（`ui/Menu` 的 `MenuRadioGroup`）：「自动」（在用时下面一行小字「当前：{{name}}」）、每个可用的 AI 一行（名字 + 型号小字）、「不用 AI 分析」、分隔线、「连接其他 AI…」（现有的连接弹窗）。指定的连接此刻不在清单里时补一行指认它（`understanding.chosen`），下面小字「该模型无法连接，请换一个尝试」。点选即关、图标立刻换，失败回退并用现有的胶囊说后端那一句。只选连接，不选型号；**不加任何解释数据发去哪里的句子**。
- 为了让带小字与不带小字的行对齐、图标与勾相对整行垂直居中，`MenuRadioItem` 多一个可选的 `roomy`（不传 = 逐字不变；只带 `description` 的现有菜单仍是顶对齐，有用例锁住）。
- **切换之后**：关 / 用不了 → 开，或换了一个 AI：对当前草稿走原有的「连上后重跑一次读懂数据」（用户动过下拉 / 正在出图时照旧不重跑）。变成关：停掉在途的轮询，**已经按 AI 建议填好的列角色保持原样、不回退**。留存的草稿（上一节）把 `mode + chosen` 放进命中判断，AI 选择不同 = 不命中、重新出。
- **重新询问**（#2208 的那条路）：有这个状态对象时，只在 `none` / `unavailable` 且前端看到有可用连接时才重取，改用轻量的 `GET /api/ai/data-understanding`；`off` 时绝不为此重取。连接集合变了时任何状态都用这个轻量接口刷新一次清单选项（只读，不是模型调用）。
- **界面显示的选择与实际行为保持一致**（Codex 评审 #2230）：①显式换 AI 重跑前，先把上一个 AI 自动填的那几个答案（`autoPicks` 记着、值仍是自动填的）从 `answers` 里拿掉——否则后端当成「用户定了」而不去问新 AI；用户自己动过的保留。②出候选请求带「实际在用的 AI」的代际，回来时代际变了，其中的读懂数据结果一律不应用（关了绝不会再套 AI 的结果）；换 AI 时候选正在加载，就等它落定后补跑一次。③读状态与写选择各自计序，读刷新排在未完成的写之后，一次 GET 吞不掉写的结果和它该触发的重跑。AI 建议改过的表头行不在 `autoPicks` 里：#2232 起另记一份 `autoHeaderRows`（路径 → AI 给的行号；用户自己点选表头行就从中删掉，那一条算用户的），显式换 AI 的重跑在清自动答案的同一处把「仍等于 AI 写的值」的表头行一并回退（所有文件的，不限当前这张表；用户 2026-11-25 定：「换 AI 时把 AI 改的表头行也回退」）。当前草稿的表头行因此变了就重新读表（`run({keepChoices: true})`，用户点的答案保留）。变成「关」不回退。正在出图 / 用户动过下拉时那一次重跑不发、也不回退，留一个标记到下一次重新读表之前再退。
- 用户定的两条行为：指定的 AI 用不了时**不自动换别家**（按不分析处理）；关闭后已由 AI 选好的横轴 / 纵轴 / 分组**保持原样**。

## 修订（2026-11-25）：按看图目的重排，并说明为什么不是另几张（`ai_data_purpose`、`ai_data_propose`；路线第③步）

**起因**：维护者定的第③步是「按科学任务推荐并说明为什么不推荐另外几种」，口吻像老师 / 科研助理给建议，而不是直接画完。决策框架 §2 规定任务**不由推荐器自己定**：只有用户点选的算「用户确认过的目的」，从数据结构推出的永远只是假设。本期不让模型猜目的、不加自由文本入口。

**命名**：框架 §2 / 推荐考卷里的「任务」（`task`）在这里叫 **`purpose`（看图目的）**，只为避开 `ai_data_task`（提交 / 生成脚本的流程）。取值是同一套词，界面本期只开四个：`compare_groups` / `trend` / `relationship` / `distribution`；考卷里别的任务（`dose_response` / `paired_change` / `agreement` / `part_whole` / `ranking` / `pattern_in_matrix`）没有模板或不在本期范围，不进闭集。

**事实**（规则判，不调模型、不联网、不读数据；仍在 `ai.taf.enabled` 后面）：

1. **请求**：`answers.purpose`。进 `_ANSWER_KEYS`（闭集外的值丢弃、当没给）；**不进** `_user_took_over`（点选目的不算接管列角色，与 `error` 同理）；进幂等键（`_answers_digest` 带整个 `ans`）。
2. **纯排列**：`ai_data_purpose.resolve` 在 `default_candidates`、合画成对、换误差类型**之后**只调换已有 `Candidate` 的顺序（稳定分区：该目的对应的画法排前，其余与每类内部保持规则原顺序）；不新增、不复活被规则拿掉的备选（`x_independent` 拿掉的折线、`summarised_not_raw`、`x_is_measure`、被 `MAX_CANDIDATES` 截掉的都不会因目的回来）。`Candidate` 对象原样搬动，成对的两张仍相邻；合画成对的标记长在候选自己身上（`Candidate.variant`，2026-11-27 #2179，不再按 `id(recipe)` 旁挂），`replace` 换配方时跟着走，不用手动挪。排前的码：看比较 = `points_mean` / `box_points` / `violin_points` / `points_err`（框架 §4）；看趋势 = `line_*`（G-018）；看关系 = `scatter_fit` / `scatter`（G-018）；看分布 = 规则**留着**的 `box_points` / `violin_points`（没留着——每组点太少被规则拿掉——就不重排）。没有依据的并列项（如 `line_band` 与 `line_points`、`hist` 与 `ecdf`）保持规则原顺序；`bar_error` 从不被提前。
3. **没有 `answers.purpose` 时**：假设的目的 = 规则现在第一名所属的族，重排是恒等；候选的集合与顺序、`recommended`、响应里除新增键以外的一切逐项不变（对拍：41 条推荐考卷 × 带 / 不带标准 `picks`、14 条跑分用例，剥掉 `purpose` / `why_not` / 随机 id 后与改动前逐项相同）。
4. **响应**：顶层新增 `purpose: {code, source: "user" | "data", options: [...]}`——`code` 是实际生效的目的（用户点的、且这批备选里有它的族；否则回到假设的，`source` 为 `data`），`options` 只列「这批备选里至少有一张能回答」的目的（固定顺序），不足两个时为空（界面不出这一行）。非推荐的备选可带 `why_not: {code, guidance: [G-…], tier}`，只在有适用理由时出现，推荐的那张没有。
5. **原因码闭集 `WHY_NOT`（4 个）**：`summary_hides_spread`（G-012，`bar_error` 相对看比较 / 看分布）、`line_needs_order`（G-018，`line_*` 相对看关系）、`order_prefers_line`（G-018，`scatter*` 相对看趋势）、`answers_other_purpose`（无 G，`tier: "purpose"`，这张回答的是另一个问题）。前三个有 G 依据，**不论目的是用户点的还是假设的都给**；`answers_other_purpose` **只在 `source: "user"` 时给**（没确认过的目的不能当理由，框架 §6）。理由三档 `data_fact` / `perceptual` / `purpose` 分开，不出「最优」「置信度」。测试核每个码引用的 G 在 `sciviz_guidance` 里存在且 basis 不是 `taste`；品味条目（G-042–G-051，如 G-050）不能当把某种画法排后的理由。
6. **推荐考卷回放臂**：`tests/support/data_figure_recommend.py` 的 `purpose_arm`——把用例标准答案里的 `task`（只取四个之内的，41 条里 30 条）当 `answers.purpose`，**等于「用户点了对的目的」**。规则第一名落在 `acceptable_top` 的条数 28 → 31（RC-P02B、RC-P04B、RC-N03 修好，无回退）。`acceptable_top` / `forbidden` 一个字不改，`expressible` 本期不重量。

**已知限制**：

- **先截到 4 张再重排**：规则先取至多 `MAX_CANDIDATES` 张，目的只在这几张里排；被截掉的族不出现在 `options` 里，点它（手填请求）也不会让它回来（`test_a_family_squeezed_out_by_the_four_card_cap_is_not_offered`）。
- **分布的「箱线在场」是点数够不够的代理**：每组点数的门槛（`MIN_N_BOX`）是工程选择（G-013 没给 n）；没有箱线 / 小提琴时「看分布」不改顺序，也没有「点数太少」的理由码（被规则拿掉的备选用户预览不到，理由没处显示）。
- **两条考卷用例没有目的时第一名就是 `forbidden`**：RC-P03B（`agreement`）、RC-H01（`paired_change`）——它们的任务不在这四个里、目标画法（`scatter_identity` / `paired_lines`）没有模板，本期救不了；RC-P04B 没有目的时同样违规，点对「看关系」后修好。测试把这三条列为有名字的例外，只要求带目的后不比从前差，其余用例不许新增 `forbidden_recommended`。
- 换目的是一次新的 `propose`（新会话，懒模式下缩略图重画），不是本地切换。
- 目的行的界面文案与交互（前端）不在这一期。

**不变的**：不加遥测、不联网；用户脚本与数据不动；`default_candidates` 的签名与行为不变（目的在它之后才用）。

**界面**（`DataPanel.tsx`、`CandidateStage.tsx`、`store/dataFigureStore.ts`；用户 2026-11-25 在示意页上逐项点选、2026-11-26 改了两句原因的说法）

- 右栏多一行「目的」（用户定的行名），放在列角色之后、「误差线」/「需要你确认」之前；选项来自响应的 `purpose.options`（「比较各组 / 看趋势 / 看关系 / 看分布」），当前值是 `purpose.code`。**没选时就是普通一行，不标它是推测的**（用户选的方案 C）：`source` 是 `data` 还是 `user` 在这一行上不做区分，也不进「需要你确认」。`options` 为空或 `code` 为 null 时这一行不出现。
- 选了目的 = 带 `answers.purpose` 重新出候选；**改「目的」的这一次把预览放回重排后的第一名**（用户换目的就是想看按这个目的该先看哪张）。改误差线类型等其它项不重置预览；留存草稿还原、换 AI 重跑、套用 AI 建议也不重置。`purpose` 不进 `autoPicks`，换 AI 重跑时保留。
- 主图下面「依据」之后多一行同样样式的小灰字，只在当前预览的那张带 `why_not` 时出现，**独立一行、不带开头**（用户定）。四句：`summary_hides_spread`「柱和误差线通常只代表均值与离散程度，不显示每个观测值。」；`line_needs_order`「连线通常代表连续变化的量。」（用户给的原话——原草稿「两个量没有先后顺序……」在横轴明明有序、而用户选了「看关系」时不是事实，所以改成陈述画法通常代表什么、不对数据下断言）；`order_prefers_line`「横轴有顺序，连线更能看出走势。」；`answers_other_purpose`「你选的是「{{purpose}}」，这张回答的是另一个问题。」。有这一行时主图的最大高度多让出约 20px。
- 已知：`bar_error` 现有说明句末尾的「个别点会藏在柱里」与 `summary_hides_spread` 那句意思重叠，现有说明是已上线文案、没有动，是否合并待用户定。

## 修订（2026-11-25）：现成误差列的后续——柱、多个 y、合画（`ai_data_recipe._summarised_shape`、`FigureRecipe.err`）

接上一条「已汇总的表——把现成的误差列画成误差线」里「没做」的几项（依据同样是 sciviz G-053 / G-065 / G-002 / G-050）：

1. **`bar_err`：已汇总分组表上的「柱 + 现成误差线」**。只在「类别 × 分组各一行 + 配得上误差列」的形状里给（趋势没有柱），排在 `points_err` 之后（G-050：均值柱常有更好的画法；`enforce_order` 本来就把「只有柱、没有原始点」的备选排在含原始点的之后），类别顺序仍是 `as_given`（后端判不了类别有没有顺序，G-040 不在这里做）。**资格四条缺一就不给柱**（宁可不给，不截须）：线性轴（对数轴上的柱表示比值，要先问用户，G-003）；每个画的 y ≥ 0（G-002，柱必须从 0 起）；每个有误差的位置 y − 误差 ≥ 0（柱图把 y 轴下限固定在 0，低于 0 的须会被截掉）；误差列是纯数值列、画的行里没有负误差。配方是 `[{bar, summary: none, main}]` + `err` / `err_kind`（`ERR_MARKS["comparison"]` 多了 `bar`），指纹：柱可核（`bars`），误差线仍核不了。新增候选码 `bar_err`；没有新拒绝码和响应字段。汇总表没有原始点，所以 G-012「露出原始数据」不适用——界面文案按事实写（柱高是表里的均值、误差线取自表里的误差列），不替读者推断每个观测。
2. **多个 y，各配各的误差列**（`time, a_mean, a_sd, b_mean, b_sd`，宽表规则本来就会选出 2–3 个 y）：每个 y 各自 `paired_error` 唯一、各误差列互不相同、纯数值且无负值、每个 y 自己「分组 × 分面 × 横轴取值」一行，**缺一个整体不给**（没有「一半有误差线」）。只有趋势类。配方：`err` / `err_kind` 单个 y 仍是字符串（逐字不变），多个 y 是与 `y` 等长的数组（`FigureRecipe.err_cols` / `err_kinds` 统一读）；一个元素的数组不是合法写法。响应：单个 y 仍出 `error` / `error_column` / `error_stated`；多个 y 不出后两个，改出 `error_columns: [{y, column, kind, stated}]`；**顶层 `error` 只在各列种类一致时才出**（不一致时由前端逐列说明，不拿一个值去概括）；`error_source` 仍是 `column`。`answers.error` 只为未声明的误差列补记种类，各 y 的已声明种类不动；种类可以不同（`a_sd` / `b_sem`）。
3. **合画**：去掉原来对合画条目的排除，按**合并后的那张表**照同一口径判（各份列名相同，文件标签是分组列）；某一份有重复测量 = 整体不是已汇总（不给 `*_err`、也不剔别的）。已汇总时不再生成「只按文件比较」的成对变体（它会对各组的汇总值再算一次均值 ± 误差 / 分布，G-053）。类别形状下，横轴是合成的文件列、颜色分组是原来的分组列（每个（文件, 组）一行）。
4. **明确不支持（留了用例锁住「不触发、别的备选不被剔」）**：大表（几乎不可能是每个位置一行的汇总表；缩减后只剩各箱的包络行，没有行级判据）；有个体编号（`unit`，每行是某个体的一次观测，与「一行就是一个汇总」互斥）。
5. 考卷（`tests/support/data_figure_recommend.py`）：`METHODS` 多一项 `bar_err`（`coded` / `comparison`），`classify` 把带 `err` 的比较类按有没有柱分成 `bar_err` / `points_err`；**标准答案（`acceptable_top` 等）一个字没动**，只重量了 `expressible`：规则第一名落在标准答案里仍是 28/41，只有 RC-P06A / RC-H05 的候选清单多了 `bar_err`。

**还没做**：创建图之后换误差线类型（调研结论：取自现成误差列的误差线换种类不改变图上任何像素，因为图里不写脚注；换个画法本来就是重出一份新脚本）；多个 y 的分组比较；类别有顺序时按顺序 / 按值排序。


## 修订（2026-11-26，用户决定）：点选算出来的误差线，在属性页换 SD / SEM / 95% CI（`web/src/store/figureOriginStore.ts`、`lib/dataFigureOrigin.ts`、`components/inspector/ErrorKindRow.tsx`）

上一条里「创建图之后换误差线类型」做了其中**算出来的**那一半（`error_source === 'computed'`：均值 ± SD / SEM / 95% CI；取自现成误差列的类型由数据决定，不换）。后端不改。

1. **入口**：误差棒属性页（`ErrorBarPage`）最上面多一行「误差线 [SD ▾]」，三项沿用数据页右栏的 `dataFigureV2.confirm.option.*`，不新增文案。出现条件缺一不显示：实验开关开着；这块面板是本次会话里用数据页画的（`figureOriginStore` 记着它的来历）；误差线是算出来的、单文件（合画不记）；**图没被改过**。
2. **来历**：数据页提交成功、进编辑器之前（`dataFigureStore.noteOrigin`，要赶在 `goEditor` 清候选之前）按**脚本路径**登记：表、表头行、当时的 `answers`、已解析规范与字号范围、候选身份（`candidateIdentity`，不含误差类型）、当前类型。不持久化、换项目即清（`clear()` 带着清）、最多 8 份。面板第一次出现在文档里时（宿主订阅文档）再记下它的来源指纹。
3. **「没被改过」不是「overrides 为空」**（`figureUntouched`）：写回脚本（ADR 0094）会把写进脚本的 override 从文档里清零；绑定样式的画布上新图会被自动对齐、overrides 一开始就不空。判据按图上看得见的东西列：每条 override 都得是样式写的、且仍是样式写下的值（`ownedLive`）；素材没有写回基线；面板记的来源指纹、素材清单里的指纹都与登记时一致（指纹含脚本内容的 sha256），素材状态是 `fresh`。位置 / 缩放 / 裁剪 / 旋转不算改过（与 `replacePanelAsset` 同一口径）。拿不准一律不给换。换图前（等脚本跑完之后）再核一遍。
4. **换图**：不借 `dataFigureStore.propose()`（它会改写开着的草稿）。直接 `propose`（`answers.error` 换成点选的）→ 用候选身份认回同一种画法（找不到 / 新一批里不是算出来的这种误差就不换）→ `commit` 成**新脚本**（旧脚本留在项目里不删）→ 放弃这个会话；整条在数据页提交共用的串行锁里。会话名额：后端同时至多 6 个，换类型多开一个之前先把「按表记住」的留存丢到只剩 `KEEP_MAX - 1` 个（`reserveBackendSession`，最旧的先丢、同时放弃它的会话），开着的草稿不动。
5. **原位换**：宿主（`lib/dataFigureHost.ts`）刷新项目 → `scriptRunStore.run(新脚本)` → 在**同一块面板**上 `actions.replaceRuntimeFigure`：保留面板 id（选区 / 组 / 锚在它上的标注）、外框、层级、裁剪、旋转，只换图源，overrides 清空，**一条可撤销的历史**（标签复用「替换素材为 …」，撤销回到旧图）。换完选中它并回到图内编辑。新脚本也登记自己的来历（可以再换回去）；旧脚本的来历留着（撤销之后那一行仍在）。
6. **失败一律静默**：认不回画法、提交没成、运行没出图、换了项目、等的时候图被改了 / 面板没了，都回到原图、不弹错误块（下拉在换的过程中立即显示新值、转灰禁用、状态槽转圈，回退即回原值）。提交之后才放弃时新脚本已落盘、留在项目里，旧图不变。
7. **阴影带也能换**（同日补）：趋势图的「均值线 + 阴影带」（候选 `line_band`，`error_source: computed`）里，带是 manifest 的 `fill` role（gid `axes_0.fill_N`，多组时每组一条、换的是整张图）。点中带时属性页（通用 `FieldList`）最上面出同一行「误差线」（`ErrorKindRow` 的 `band` 形态，同一组 i18n 键、不新增文案）。登记时记 `band`（候选 `title_code` 含 `band`）：点带的页只在带的图上出；误差棒页两种图都出；线 / 散点点中不出。换完选回同一个 gid，没有就第一个误差棒，带的图再退到第一条带（`figureSwitchSelect`，订阅渲染态、不计时）。画布名还是旧图当初自动起的名字（`doc.name === 旧 source.stem`）就在同一次 commit 里跟着改成新图名，用户改过名不动。
8. **换类型的重出不起「读懂数据」**：后端 `propose` 新增可选请求参数 `understand`（布尔；`false` = 不起 `ai_data_roles` 后台任务，响应没有 `understanding` 键、候选逐字不变；不给 / `true` = 与从前逐字相同；非布尔 400 `propose_input_invalid`；进幂等键）。换类型那次重出不是用户在看数据，不该悄悄多发一次模型出站，前端一律带 `understand: false`。看护 `tests/test_ai_data_no_understanding.py`。
9. **只换发起的那一块面板，换图前先结束手势**（Codex #2275 两条 P1）：同一张图可以在画布上复制成几块，所以目标不能按脚本去找（来历现在随面板走，复制出来的每一块各带自己的一份，见第 10 条）（排版模式没有激活面板，会退回第一块匹配的，悄悄换错）。属性页那一行把**自己那块面板的 id** 一路传进 `switchKind(panelId, kind)` → 宿主 `replaceFigure({ panelId, … })` → `replaceRuntimeFigure`；宿主只认这个 id（还在、仍画旧脚本、没被改过，任一不成立静默放弃；换完另一块的来历不动）。`switching` 也带 `panelId`，转圈与 `aria-busy` 只出现在发起的那一块；换完另一块仍指向旧脚本、来历仍在，可以各自独立再换。换图是离散动作：等脚本跑的时候用户可能已按下拖动 / 缩放，`commit` 会并进那次手势事务（一次撤销连移动一起退）。所以提交前经 `runDiscreteAction('app', null, …)` 先结束进行中的手势，**在收手势之后**再复核（面板、脚本、画布、没被改过）再提交，换图永远是独立的一条历史。看护 `figureOriginSwitch.test.tsx`。
10. **来历落在面板上，关掉项目再打开仍能换**：`PanelObject.dataOrigin`（可选字段，schema 不升，旧构建忽略、图照常；复制面板、`.tavotto` 项目包带着它）。内容是表（**只存项目相对的 POSIX 路径**；数据在项目文件夹外的不登记，写盘前和读出来各判一次，`lib/dataFigureOrigin.isProjectRelativePosix`）、表头行、answers、已解析规范与字号范围、候选身份、当前类型、`band`、来源指纹、画图时数据文件的 `dataSha256`。写入有两处：面板第一次出现在文档里时宿主把内存里待认领的来历写上去（`applyDerivedUpdate`，不进撤销历史，与 `panelSourceSync` 同档）；换图那一步在 `actions.replaceRuntimeFigure` 的同一次 commit 里写新来历（撤销一起回到旧图的那份）。第一处写不进撤销历史，所以新建图那一步被撤销再重做时，面板是照历史里「还没有来历」的样子回来的：宿主把写过的那份留在内存里（`figureOriginStore.claimed`，按脚本路径、连同当时的来源指纹，最多 8 份、换项目即清），同一个脚本、同一个来源指纹的面板再出现就补回去，否则这一行会永久消失、还会把没有来历的面板存进项目（`figureOriginRedo.test.ts`）。读一律经 `readPanelOrigin`，**严格**：版本不是 1、形状不对、路径不是项目相对、摘要不是 64 位十六进制 = 当没有。**不外流**：只在用户自己的项目文档里；导出请求（`toExportObject` 的面板分支是显式字段表）、分享审阅的元素表（`reviewshare.layout_elements` 按字段拉取）、前端诊断快照与后端诊断包（白名单拉取）都不带，各有用例钉住（`web/src/store/figureOriginPersist.test.tsx`、`tests/test_data_origin_no_leak.py`）；唯一的例外是用户在发送诊断包时自己勾选的「损坏会话」，那是原始排版文档，与 overrides、脚本路径同一暴露面。
11. **数据变没变，只看内容摘要**（不是大小、也不是素材的 `fresh`：后者与来源指纹都不覆盖输入数据，`runtimeasset.stale_status` 明写「数据依赖不追踪」）。后端两处小改：`propose` 的 lazy 响应多回 `data_sha256`（这次读的那份数据文件原始字节的 sha256，单份才有；合画没有）；新端点 `GET /api/ai/data-figure/data-digest?table=`（实验开关后面、会话认证、只读；路径经 `normalize_rel` + `contained_path`；文件不在 / 不是普通文件 / 出界 / 超 512 MiB / 读不了回 `{sha256: null}`，不是错误）。属性页那一行出现前去核一次（`figureOriginStore.checkData`）：摘要与来历里的一致才出；不一致、`null`、请求失败、**还没核对完**都不出，全程静默。换类型时 `propose` 回的 `data_sha256` 与来历里的不同、或旧后端没回，不提交、不换（同样大小改了内容也认得出）。

## 修订（2026-11-27）：多个 y 的「依据」按每条线数（`ai_data_propose.series_facts`、`web/src/lib/dataBasis.ts`）

**问题**：`candidate_facts` 只用 `recipe.y[0]` 数，前端却把它说成所有线共同的依据（「按 4 行绘制，每条线每行一个点」）。多个 y 各有各的缺失 / 误差缺失时，这句话对第二条线是错的（实例：`a` 4 个有效值、`b` 6 个，界面写 4）。出图本身没错（`ai_data_template.trend_data` 本来就逐个 y 各画各的），错的是对图的说明。

1. **统计粒度与来源**：新增 `ai_data_propose.series_facts(values, recipe)`，只对**多个 y 的趋势类、小表、非 stack** 给（`_multi_y_trend` 是它与旧 `candidate_facts` 的唯一分界；别的族的多列纵轴仍走旧 `facts`）。数据来自出图用的同一个数据准备函数——逐行各调一次 `tpl.trend_data`（行的身份就是它在表里的位置，不再按「行号」去重，合画时不同文件的同一行号不会撞），不另写解析规则；横轴按解析后的数值 / 日期去重（`1`、`1.0`、`1e0` 是同一个坐标）。
2. **响应合同**：这类候选**不再输出旧 `facts`**（旧前端最多不显示依据，不会显示第一条线的数）；改出 `series_facts: {rows, eligible_rows, rows_any, rows_all, skipped_missing, skipped_other, series: [{y, n, x_values, err_drawn?, err_missing?}]}`。`rows` = 整表行数；`eligible_rows` = 横轴 / 分组 / 分面 / 个体都有效的行；`rows_any` / `rows_all` = 至少一个 / 每个 y 都有效的行；`series` 与 `recipe.y` 同序，`n` = 该 y 的有效值个数，`x_values` = 有效值所在的不同横轴取值数；配了现成误差列才有 `err_drawn`（有中心值且误差可画，**0 也算**）与 `err_missing`（有中心值但误差空 / NaN / 文字 / 负数），两者相加 = `n`；有误差无中心值的不计（没有中心就没有误差线）。`skipped_*` 同 `facts`。单个 y、大表、stack 的响应、`facts`、脚本逐字不变；大表 / stack 不支持就省略，不伪造。
3. **前端句式**（封闭、走 i18n；整句仍「依据：…。」）：各系列数量相同且有效的行是同一批（`rows_all == rows_any`）=「2 个系列，各有 6 个数据点」；数量不同（至多 3 个系列）=「2 个系列，分别有 4、5 个数据点」；数量相同但不是同一批 =「2 个系列，各有 2 个数据点；有效数据覆盖位置不同」；超过 3 个系列且数量不同 = 范围「5 个系列，各有 116–120 个数据点」；其后是「误差线取自「a_sd」和「b_sd」列」（两列用「和」、三列及以上用顿号相连），有中心值缺误差时紧跟「，其中 N 处缺失」（各系列相加；没有误差列那半句时单独写「N 处缺少误差值」），再是「另有 N 行未计入」。措辞 2026-11-27 用户定：不说「有效值」（理工科里也指均方根值），说「数据点」；先说误差线取自哪几列、再说缺几处。判断是不是多个 y 看 `series_facts`、趋势画法（`line_points` / `line_band` / `line_units` / `line_err`）的 `values.y` 与 `error_columns` 三处，不只靠误差列；别的族的多列纵轴、大表与「把列当分组」既没有 `facts` 也没有 `series_facts` 时整行不显示。
4. **旧响应降级**：多个 y 却没有 `series_facts`（留存草稿）不写数字那半句，绝不拿 `facts` 顶替；「误差线取自哪几列」与没画的行那一句照旧；没有任何可写的就不显示整行。不加任何新控件（没有展开、明细表、tooltip）。
5. **顺带核实审计的几条**：①合画时 `candidate_facts` 的 `gone` / `row_at` 只按本地行号索引，A 文件第 3 行无效会把 B 文件第 3 行也排掉——**复现并修**（行身份改为「来自哪一份 + 行号」，抽成 `_skipped_split`）；②同一行多个 y 都是文字时 `unplotted_rows` 每个 y 记一条、被当成行数——**复现并修**（每行只记一条，与该函数注释「每行只记一个原因」一致；调用方 `app.py` 的 `count`、`ai_data_task` 的 `goal.rows_plotted`（只看 `unplotted_unmet` 是否非 0）与 `observed.total` 都把条数当行数，没有谁依赖逐格条目；`unplotted_unmet` 在那一行上仍是 1，用例锁住）；③某个 y 的文字把同行另一个 y 排除——**复现**（旧 `candidate_facts` 对 `a` 有 6 个有效值的表写 `drawn: 5`，因为同行 `b` 是文字、`gone` 排掉了整行），新统计按每个 y 各自判，用例锁住。
6. **没做**：不给分组 / 分面覆盖统计（`group_cells`、每组范围）；不给可展开的明细表；不改 `unplotted_rows` 里「某个 y 是文字就把这格记为没画」的口径（这是诊断合同，`goal.rows_plotted` 依赖它）；不动 `error_missing_for`（算出来的误差线）与指纹核验。

## 修订（2026-11-27）：表头第一格是空的也能读（`ai_data_figure.fill_header`）

**起因**：pandas `df.to_csv()` 默认把行索引写成第一列、表头留空（`,id,diet,pulse,…`），R `write.csv`、Excel 的 A1 也常是空的；此前读表只要表头里有一格空就整张报 `data_header_invalid`，用户直接卡住。

**做法**（最窄）：

1. **只放宽第一列**：表头第一格的名字是空（去空白后）且有两列以上时，叫 **`col1`**——与 `xvg_text` 缺名列同一个叫法（`col<N>`，N 从 1 数），ASCII、不带任何一种语言的词。别处的空名字、重复名字（含补名后与已有的 `col1` 撞名）**仍是 `data_header_invalid`**：这样「标题行 `实验一,,,`」之类不可能是表头的行不会被当成表头（猜表头行与 `header_rows` 重试靠这个码判断「这一行不是表头」，不放宽）；整行都没有名字的行读表时就是全空记录、被丢掉，剩不出表头。
2. **一份实现**：占位由运行时函数 `fill_header` 算，进 `RUNTIME_FUNCTIONS`（公共模块内嵌同一份源码）；`iter_table`（文本小表 / 大表流式 / 显式表头行，也是脚本里 `table_from_text` / `read_delimited` 的读法）、`read_xlsx`（脚本）与父进程的 `_summarize` / `_scan_summary`（XLSX 与老入口）都调它，所以父进程与脚本读出的是同一张表头；`fill_header` 幂等。
3. **公共模块换名**：公共模块按内容寻址（`tavotto_plot_<sha256 前 8 位>.py`），加了函数名字就变；老脚本继续 import 它们当时那一份，不受影响（它们读过的表本来就不含空表头）。没有写死的哈希 / 期望指纹要更新。
4. **没做**：不放宽重名；不放宽非第一列的空名字；不改猜表头行与 `unsure` 的判据（候选表头里第一格空的行仍是「猜的」→ `unsure`，只是现在能读出表）；不改界面文案；`chartdata`（预检读表）本来就把任何空名叫 `col<N>`，不动。

## 修订（2026-11-27）：行号列默认不当轴；大表默认备选全被拒时的退路（`ai_data_figure.row_index_columns`、`ai_data_recipe._resolve_roles_raw` / `_large_fallback_x`）

**问题**（24 份公开数据集、不连 AI 的 lazy 路径实测）：①Rdatasets 的表第一列是 `rownames`（1..n 的行号），10 份表的默认横轴都是它，画出来是「数值随行号变化」，没有科学意义；连 AI 时「读懂数据」会把它判成 `row_id` 并让规则避开，没连 AI 的用户没有这一层。②`nyc_flights_large.csv`（33.6 万行）默认答案是 `nothing / all_candidates_rejected`：规则按文字列分组出比较 / 分布，大表只放行 `LARGE_MARKS`（趋势的线 / 点、关系的点），五个候选全被 `mark_not_allowed`（`large:jitter` / `box` / `violin` / `ecdf` / `bar`）拒掉，能画的散点 / 折线因为没选横轴没生成。

1. **行号列判据（唯一实现 `ai_data_figure.row_index_columns`，大表扫描用同一个 `_SeqTrack`）**：**两条同时满足**。①列名规范化（小写、去掉空白 / `_` / `.` / `-` / `:`）后在小闭集 `_ROW_INDEX_NAMES`（`rownames` / `rowname` / `rowid` / `rownumber` / `rownum` / `rowno` / `row` / `index` / `idx` / `no` / `sn` / `#` / `序号` / `行号`），或是 pandas 的 `Unnamed: 0`（可带 `.1` 后缀）；②这一列每一行都是整数（没有缺格、文字、`nan`、小数），第一行是 0 或 1，之后逐行恰好 +1，至少 3 行。结果放 `DataSummary.row_index`，**不进 `to_dict`**（对外响应、历史库逐字不变）。**为什么两条都要**：单凭取值，`day` / `trial` 这样的 1..n 是真的横轴（「第几天」「第几次测量」），规则不能替用户断言它没有意义；单凭名字，`index` / `no` 也可能是别的量。判据是保守的：取值有一处不符（断号、重复、步长不是 1、缺格）就不认。
2. **与 `id_like` / `row_id` 的关系**：`id_like`（`_id_name`）是**个体编号线索**——编号可以重复（重复 = 同一对象的重复测量），会触发「同一对象重复测量吗」的提问，永不当 y / x / 分组。行号列每行一个、不可能是个体，所以**不进 `id_like`**，也不影响 `repeats`；`row_index` 排除已在 `id_like` 里的列（`id` / `subject_id` / `编号` 等照旧由 `id_like` 管，行为不变）。它对应「读懂数据」闭集里的 `row_id` 角色：模型判 `row_id` 时走 `ai_data_roles._NOT_AN_AXIS`（x 被否决）；没有模型时由这条规则给出同样的默认。
3. **怎么用**：`_resolve_roles_raw` 里行号列不进 y / x 的**默认**候选池（`nums` 去掉它，横轴候选 `xs` 随之没有它）。例外与误差列 / 样本量列同一口径：用户在 `picks` 里点名它（y / x）或话里点名它、或去掉后一个数值列都不剩（别让表画不了）时不去。`options` 里仍列着它（`options.y` 本来就含；`options.x` 与误差列同一处补回），用户在右栏手动选它照样画——与模型判 `row_id` 时的处理一致（只否决默认，不从下拉里拿走）。命中后没有别的横轴候选，就走没有横轴的那条路（比较 / 分布），不报错。
4. **大表退路（`_large_fallback_x`）**：`default_candidates` 末尾，一个备选都没有时，**同时满足**才走：大表（`values.large` 非空）；`picks` 里没有 `x`（用户 / 模型对横轴表过态，包括 `none`，一律尊重）；规则默认没有有序横轴、不是「把列当分组」；这次**每一条**被拒原因都是 `mark_not_allowed` 且 `detail` 以 `large` 开头（只要有一条是别的原因，就不是「大表限制」造成的空手，不动）。满足时挑一列当横轴：不是纵轴 / 分组 / 编号列 / 行号列 / 误差列 / 样本量列；纯日期列优先，否则纯数值列里整表最小值 < 最大值（排掉 `year` 全是 2013 这样的常数列）的最左一列；挑不出就不走。然后带着 `picks.x = 这一列` **重算一次 `default_candidates`**——重算走的是同一条流水（`validate_recipe` + `enforce_order`，`picks.x` 与用户点名同一条路，不绕过任何校验），所以出来的只会是大表放行的趋势 / 关系类（折线的 x 重复 / 没排序仍由缩减那一遍的 `line_duplicate_x_unconfirmed` 拒掉），`roles.x` 如实是实际用的列；重算仍没有备选（或先要问文字格）就返回原来的结果。小表一行不变。**没做**：大表的比较 / 分布流式画法（另一件大事）；退路挑的横轴只是「能画出一张图」的确定性选择，不代表科学上对——用户可以在右栏换。
5. **看护**：`tests/test_ai_data_row_index.py`（名字闭集、取值逐项反例、小表 = 大表、默认角色与 `options`、点名仍可选）、`tests/test_ai_data_large_fallback.py`（触发条件逐条、配方仍过校验、用户表态 / 非大表原因 / 行号不当退路轴时不走）；`tests/fixtures/data_figure_cases/*.json` 与 `tests/support/data_figure_recommend.py` 不动（`--suite recommend` 前后逐字相同；`--suite roles --arm rules` 里 RC-12 `idx` 流水号一条由错变对，没有一条由对变错）。

## 修订（2026-11-27）：默认横轴 / 纵轴看取值结构——「像条件 / 顺序」还是「像测量」（`ai_data_figure.design_kind`、`ai_data_recipe._resolve_roles_raw`）

**问题**：没有模型时规则按**位置**猜：「唯一的横轴候选就是横轴」「纵轴取最后一个数值列」，不看一列像「实验条件 / 时间」还是「测量结果」。24 份表里的实例：ToothGrowth 出 `x=len, y=dose`，ChickWeight 出 `x=weight, y=Diet`，airquality 的 `y=Day`；上一条修订去掉行号后，ToothGrowth / anorexia 还因为「只剩一个横轴候选」被改成折线。

1. **线索（唯一实现 `adf.design_kind`，结果放 `DataSummary.design`：列名 → `block` / `monotone_levels` / `levels`，没有的列就是「像测量」；不进 `to_dict`）**。**只看一列数值按行序的取值结构，不看列名、不看数据集**。只对「纯数值、不是 `id_like` / 行号列」的列算（缺格 / `nan` 不参与，缺超过 `DESIGN_MAX_MISSING` = 20% 的列不判）；只算小表 v2 的行数据，大表 / 合画 / 转置（`stack_view`）/ v1 是空 = 保持现有行为。
   * `block`（个体 × 时间：块内递增、块间重置）：按「下降处」把整列切成块（所以块内按行不减，允许同一个取值重复几行——每个时间点有几个重复测量）；至少 2 块；≥ `DESIGN_BLOCK_MIN_LEN` = 3 行的块里的行占整列 ≥ `DESIGN_BLOCK_LONG_SHARE` = 0.9；每个够长的块 ≥ `DESIGN_BLOCK_MIN_DISTINCT` = 3 个不同取值；够长的块里**同一个起点值**的块占 ≥ `DESIGN_BLOCK_SAME_START` = 0.8（每个个体都从时间 0 起；一个测量值随时间增长，各个体起点各不相同——这条把 ChickWeight 的 `weight` 与 `Time` 分开）；整列不同取值个数 < 行数。
   * `levels`：不同取值 2–`DESIGN_MAX_LEVELS` = 50 个，平均每个取值至少对应 `DESIGN_LEVEL_AVG_REPEATS` = 4 行，每个取值至少出现 `DESIGN_LEVEL_MIN_REPEATS` = 2 次（几个剂量 / 时间点各做若干次）。
   * `monotone_levels`：满足 `levels`，且整列按行不减、至少 3 个取值（按组排好序的编号 / 剂量，如 ChickWeight 的 `Diet`、`temp_C` 4 / 25 / 37 各 5 行）。
   * **没有「整列单调就是条件」这一条**。第一版有，复核后撤掉：递增的测量值（累积量、按产率排过序的读数）与真正的递增横轴、递减的真横轴（红外波数从大到小）与随剂量下降的响应，单列上结构完全相同，分不开——按「线索打架或不明确时保持原行为」不判。
   日期列（`kind == date`）本来就是条件 / 顺序，不进 `design`。整数编码的类别列复用已有的 `DataSummary.numcat`，没有另算一套。
2. **打架时不用**（`_effective_design`）：`block` 有两列及以上（几列都是组内递增、组间重置的斜坡，如一组重复列 `rep1 / rep2 / rep3`）时谁是时间分不开，`block` 一律不用，回到原来的位置规则。
3. **默认横轴**（`picks.x` 没有、话里也没点名时）：只从日期和 design-like 列里挑，偏好次序 日期 > `block` > `monotone_levels` > `levels`，同级按最左（宽表的第一列不再有「先」的待遇，只是候选之一；候选里没有 design-like 的宽表，如 `VADeaths` / `iris` 这类，行为与以前逐字相同）。**例外**：二分类编码列（`numcat` 里恰两个取值、无序的 `levels`：敲除 0 / 1、group 1 / 2）不当默认横轴；三个以上水平（温度 4 / 25 / 37）当横轴当分组都说得通，保持原行为。**唯一的横轴候选**：像条件 / 顺序 → 横轴；二分类编码 → 没有横轴；**去掉行号列之后才只剩它**、像测量、而表里有分组列 → 没有横轴（去掉行号之前本来有歧义、没有横轴，走比较 / 分布；anorexia 的 `Prewt` 属于这种）；一开始就只有它的表（温度对产率、按处理分组）与其它情况照旧。候选里没有一个像条件 / 顺序时，行为照旧。
4. **默认纵轴**：从不在 `design` 里的列挑，仍是既有的次序规则（`unsure` = 最后一个，唯一一个就是它不再问）；一个都没有就回到原来的候选池。宽表规则（第一列当横轴、其余都是系列）只在别的列是 `block`（个体 × 时间）时让位。**不再另外把 `numcat` 列排出默认纵轴**（第一版这样做，只有 4 档的整数测量值因此被排掉、原来对现在错）：整数少档列只有同时是 `levels` 结构（每个水平连着出现好几行）才被排出。
5. **没动的**：`picks`（用户 / 模型 / 话里点名）一律优先，上面的默认只在没人点名时生效；`options`（下拉、问题的选项）不变，被默认排除的列仍然可选；规则仍**从不**自己把数值列当分组（那是模型 + `numcat_pick_ok` 的事）。
6. **已知局限**：整列单调的测量值被当成「像测量」（所以它不会被误当横轴）的同时，**真正的单调横轴（一个时间序列、按顺序记录的 `time`）也得不到加分**——有两个以上数值列、没有 `block` / `levels` 线索时回到位置规则；起点各不相同的个体时间不是 `block`；横轴选对以后纵轴仍是「像测量里最后一个」，多个测量值时哪个是因变量只能问；ryegrass 一类 `conc` 递增排序的表仍可能出 `x=rootl, y=conc`（与第一版修订之前的行为相同）。
7. **看护**：`tests/test_ai_data_design_measure.py`（`design_kind` 逐种正反例、随机测量值与「起点各不相同的增长」不被认成条件、摘要口径、大表为空、默认角色、点名不被推翻、`options` 不变、`block` 打架不用、行号去掉后的唯一候选）。度量见该修订的汇报：`--suite roles --arm rules --cases all` 默认 x/y/分组全对 46% → 58%（第一步后 48%）、规则本来对的 24 → 30 条，由错变对 RC-08 / RC-09 / RC-12 / HO-13 / HO-14 / HO-15，没有一条由对变错；「规则 + 录好的模型答案」三种回放（good / trap / mixed）每条用例的模型臂结果与 origin/main 相同或更好。

**补充（同日，记分表发现）：重复号列默认不当轴**。重复号（每个处理里各 1..k）的取值结构与「每个个体各自的时间点」一模一样（`block`），只看取值分不开——实测一张「品种 / 重复 / 株高 / 产量」的表被画成「产量随重复号变化」，而 main 上它是画对的。所以这里**用列名**，但只做减法：列名规范化后在闭集 `_REPLICATE_NAMES`（`rep` / `reps` / `repl` / `replicate(s)` / `replication` / `重复` / `重复号` / `平行` / `平行样`，逐字相等，不做子串匹配）里的数值列，① 不参与「像条件 / 顺序」的线索（也不让真正的时间列因为「两列 `block`」而失去资格），② 与行号列同样默认不当 x / y（点名了、或去掉后一个数值列都不剩时不去；`options` 里照旧可选）。不凭这个名字**认**任何角色（不当分组、不当个体编号）。`Run` / `trial` / `batch` 不在闭集里：它们常常就是要比较的条件。
同一条也管「每组各自从头数的行号」（未见集实测：`crabs` 的 `index` 在每个物种 × 性别里各 1..50，被当成了横轴）：列名像行号（`adf._row_index_name`）**并且**取值结构是 `block` 的列同样处理（`ai_data_recipe._counter_col`）；整表从头数到尾的仍由行号列判据管，只凭名字不认。

## 修订（2026-11-27）：读脏表之一——表头末尾没有名字、整列都是空的列丢掉（`ai_data_figure.nameless_tail` / `cut_tail`）

**起因**：Excel / WPS 另存 CSV 常在每行末尾多出几个空格子（表头 `depth_m,temp_C,salinity,,`，数据行 `0,18.16,34.000,,`），此前整张表报 `data_header_invalid`，用户直接卡住。

**做法**（最窄）：

1. **判据**：表头末尾**连续**名字为空（去空白后）的列，且这些列在**每一行**里都是空格子 → 丢掉这几列。只丢尾部（至少留一列）；中间的空名字（`a,,c`）、名字空但有数据的尾部列仍是 `data_header_invalid`——前者像标题行、后者是列名缺失，都不替用户猜、不替用户丢数据。数据行的宽度不是表头原来的宽度时同样按 `data_header_invalid`（有空名字的表头，表头判定先于行宽判定，与此前的先后一致，不变成 `data_ragged`）。
2. **一份实现、各条读表路径同一判据**：运行时函数 `nameless_tail`（数几列）与 `cut_tail`（逐行裁剪并核对）、`_trim_tail`（表头 + 行迭代器）、异常类 `NamelessTailData`（运行时类）。`iter_table`（小表 / 大表流式 / 显式表头行，也是脚本里 `table_from_text` / `read_delimited` / `reduce_file` 的读法）、`_scan_summary`（老读法的大表）、`_summarize`（老读法的小表与 XLSX，**只在 v2**，v1 逐字不变）与脚本的 `read_xlsx` 都调它。流式读看不到整列，所以在逐行核对里发现尾部列有数据时抛 `NamelessTailData`，父进程换成 `data_header_invalid`（小表在 `_read_small_text_table`、大表在 `_scan_summary`，同一个码、同样走「猜的表头 → `unsure`」那条分支）；脚本里它不会出现（读的是父进程已经读过、核过 sha256 的同一个文件）。
3. **公共模块换名**：加了运行时函数，`tavotto_plot_<sha8>.py` 的名字换成新的；`PINNED_RUNTIME_NAME` 追加一行；老脚本继续 import 它们当时那一份。
4. **没做**：XLSX 不用另处理（`xlsxread.read` 只补齐到最右一个非空格，不会读出整列为空的尾部列）；不丢中间的空名字列；不改猜表头行与 `unsure` 的判据；不改界面文案。

## 修订（2026-11-27）：读脏表之二——XLSX 开头有标题行也能读（`ai_data_figure.xlsx_header_guess`）

**起因**：酶标仪等导出的 XLSX，第 1 行只有 A1 有一句标题（`酶标仪导出 2026-11-20 OD600`）、第 2 行空、第 3 行才是列名，此前整张表报 `data_header_invalid`。文本表早有「猜表头行」（`_detect` → `header_rows` / `unsure`），XLSX 没走到：`inspect_data_source` 对 XLSX 直接 `_summarize_book`，把第一条非空行当表头，根本不进 `_detect`，也不认 `header_row`。

**做法**：

1. **同一套判据，不另写一套**：把 `_detect` 里「表头候选」那一段原样抽成 `_header_end`（第一条有数值的记录之前是候选）与 `_pick_header`（候选里挑第一条像名字的、单位行例外），文本表与 XLSX 共用。XLSX 的每一行已经是切好的格子，所以只喂「工作表行号 + 格子」给 `_block` / `_numeric_columns` / `_header_end` / `_pick_header`，没有分隔符那一层。文本表的结果逐字不变（既有用例全过）。
2. **只在原读法读不成时才猜**：XLSX 没有「猜的 → 让用户点一行」的界面（`header_rows` 的点行只给文本表），所以不拿猜测改写现在读得对的表：v2 读 XLSX 时，第一条非空行读不成表头（`data_header_invalid`，与文本表「猜的表头读不出合格的表」同一个信号）才调 `xlsx_header_guess`；猜不出（没有成块的数据 / 没有候选 / 猜的还是第一行 / 候选里有单位行）或猜的行也读不成，仍报原来的错。读得对的表（常态）一个字节都不变。
3. **行号的往返**：`inspect_data_source(…, header_row=N)` 现在对 XLSX 生效（工作表里的行号，与文本表同一口径）：跳过 N 之前的行；N 落在空行上读它之后的第一条非空行；超出末尾 `data_header_row_invalid`。**真的跳过了行**才把真正的表头行号记进摘要（`header_row` = `header_line`），常态两者仍是 None；出图 / 合画 / 提交那几处把 `header_line` 当 `header_row` 传回来重读，读出同一张表。
4. **脚本同源**：运行时函数 `read_xlsx(path, sheet, header_row=None)` 多一个可选参数，按 `xlsxread` 的行号跳过标题行；模板只在摘要记了行号时才把它写进 `read_xlsx(DATA, SHEET, 3)`（`_xlsx_reader_expr`，含合画每一份），其余脚本逐字不变。公共模块换名，`PINNED_RUNTIME_NAME` 追加一行。
5. **没做**：XLSX 不切单位行（候选里有单位行就不猜）（**2026-12-11 已做，见文末修订**）；不给 XLSX 做「没有表头」（第 3 项的纯数字表只管文本表）；不改界面、不加点行的入口；v1 的 XLSX 读法逐字不变（标题行在前仍是 `data_header_invalid`）。

## 修订（2026-11-27）：读脏表之三——第一行整行都是数值 = 没有表头（`iter_table(no_header=)`）

**起因**：仪器导出的两列纯数字、空白分隔的文件（XRD 扫描 `10.00  116`）没有表头行，此前把第一行数据当成列名（`10.00`、`116`），第一个数据点丢了、图的轴标签是两个数。

**做法**：

1. **判据**（`_headerless`，只在 `_detect` 里「没有表头候选、也没有块外的表头行」的最后一步用）：块的第一条记录**每一格都是数值**（`parse_cell` 判 `numeric`；空格、NaN、文字都不算），且紧随其后的记录（最多 50 条非 `#` 行、至少 1 条）里每个非空格子也是数值（数或 NaN）。只看整行：表头本来就是数字、第一列却是文字的宽表（`sample,2019,2020`）第一格是文字，不算——有反例用例。
2. **读法**：嗅探结果 `TextLayout.no_header`（`header_line` 是第一条数据行的物理行号，仍标「猜的」→ `unsure`，与此前没有表头的兜底同一个把握）；读表时列名叫 `col1`、`col2`…（与 `xvg_text` / `fill_header` 同一个叫法），第一条记录算数据，物理行号照旧。`DataSummary.no_header` 记下它。
3. **一份实现、各路同一判据**：运行时函数 `iter_table` / `table_from_text` / `read_delimited` / `reduce_file` / `read_reduced` 多一个可选参数 `no_header`（默认 False）；小表（`_read_small_text_table`）、大表（`_read_large_text_table` → `_scan_summary`）、脚本（`_reader_expr` / `_large_reader_expr`，只在摘要里 `no_header` 为真时才多写 `True` / `no_header=True`，其余脚本逐字不变）、大表缩减对账（`large_reduce`）都经它。公共模块换名，`PINNED_RUNTIME_NAME` 追加一行。
4. **往返**：摘要的 `header_line` 被出图 / 合画 / 提交当 `header_row` 传回来重读时，只要它就是嗅探认出的那一行，仍按「没有表头」读（与单位行同一个先例）；读出同一张表。**用户另指一行**（比如点第 2 行）就按他指的读，那一行当列名。代价：用户明确点「第 1 行是表头」与往返传回的第 1 行分不开，后者赢——对这类整行都是数值的表，第 1 行当列名本来就不是想要的读法。
5. **分不开的情形（已知）**：数字表头压在整张纯数字的表上（`2019 2020 2021` 下面全是数）按没有表头读，第一行成了数据；嗅探仍标「猜的」，用户在预览里看得到。
6. **没做**：不给 XLSX 做没有表头（XLSX 的第 1 行读不成表头时只找标题行，见上一节）；不改界面文案（`header_row` 在响应里仍是第一条数据行的行号）；`xvg_text` 没有名字、不写表头行时「交给既有的没有表头流程」现在读成 `col1…`，不再把第一行数据当列名（`test_ai_data_xvg` 里对应一条断言随之改了）。

## 修订（2026-11-27）：读脏表之四——更多日期写法（`ai_data_figure.parse_when`）

**起因**：`2026年3月1日`、`2026/3/1`、`2026-03-01 08:00` 这几种常见写法此前都不是日期（只认 `YYYY-MM-DD`），整列成了文字，趋势图画成了直方图。

**做法**：

1. **认哪些**：年份在最前、读法不会分不清日月的三种——ISO `YYYY-MM-DD`，可带时刻（`T` 或一个空格分隔，`HH:MM` 或 `HH:MM:SS`，秒可省）；`YYYY/M/D`（月、日可以只写一位）；`YYYY年M月D日`。**不认**：`03/04/2026`、`3/4/26`、`04-03-2026` 这类分不清日月的（不猜）；时区后缀（`Z`、`+08:00`）；不存在的日子或时刻（`2026-02-30`、`25:00`）；横杠写法只写一位的 `2026-3-1`（与此前一致）。一列里混了认得的和不认得的，整列仍是文字（`dates < text_count`，走「混了文字」）。
2. **现有表示怎么装时刻**：日期在横轴上本来就是浮点数（自 1970-01-01 起的天数，`date_number`）。带时刻的折成小数天（`+ 秒数 / 86400`），所以**同一天不同时刻是不同的横坐标，不会被当成同一个 x 的重复测量去取均值**；只有日期的列与此前逐字相同。matplotlib 的日期轴按数值直接画，不需要改脚本模板的轴设置。`ai_data_propose._x_text`（没画误差线的位置的标签）遇到带时刻的值写 `2026-03-01 08:00`（有秒才写秒），只有日期的仍写 ISO 日期。
3. **v1 不变**：`parse_date`（只认 ISO 日期）与 v1 的摘要、脚本逐字不变；新增运行时函数 `parse_when`（日期 → `date`，带时刻 → `datetime`），v2 的所有读取点（`_summarize` / `_scan_summary` 的日期计数、模板里 `trend_data` / `relationship_data` 的 x、`ai_data_propose` 的横轴核对、`ai_data_roles`、`ai_data_recipe`、合画的标签判断）都改用它；`date_number` 认 `datetime`。`chartdata`（预检读表）只拿它判「日期样的格子要转换」这条诊断，不动。公共模块换名，`PINNED_RUNTIME_NAME` 追加一行。
4. **没做**：不认时区、不认只有时刻没有日期的写法；不改横轴的刻度格式（交给 matplotlib 自动选）；不把日期列的时刻拆成两列。

## 修订（2026-11-27）：读脏表之五——整列带 % 的数值、小数逗号（`ai_data_figure.tag_columns` / `NumberCell`）

**起因**：`52.3%` 这样的百分数列、欧式 CSV（分号分隔、`1,5` 当 1.5）的数值列此前都是文字，整张表「没有数值列」、什么图也出不来。`parse_cell` 已认千分位（`1,000`），但单格看不出 `1,5` 是小数还是别的，`52.3%` 也不该在混了普通数的列里被悄悄当成数。

**做法**：判据是**列级**的，`parse_cell` 是格级的，所以拆成两步（大表流式读看不到整列，另有一步预扫，见第 3 点）：

1. **整列判定**（运行时类 `ColumnTagger`：逐行 `feed`、最后 `tags()` 给出 `{列下标: 真 = 百分号 / 假 = 小数逗号}`；`tag_columns(header, rows, delimiter)` 是它的整份版，`table_from_text` 的最后一步，老读法的小表走同一个函数）：
   * **百分号**：整列每个非空格都是 `数字%`（允许正负号、小数、`%` 前的空白）→ 数值是 `%` 前面的数，**不除以 100**。有一格不带 `%`、或写成别的 → 整列照旧。
   * **小数逗号**：**只在分隔符是分号 / 制表符**时；整列每个非空格都是 `数字` 或 `数字,数字`，至少一格带逗号，且**没有任何一格长得像千分位**（`1,234`：首组 1–3 位不以 0 开头、其后每组恰好 3 位）→ 逗号是小数点。有一格像千分位就分不清是 1.234 还是 1234，整列照旧（分号文件里仍是文字，不猜；制表符文件里仍按千分位读）。逗号分隔、空白分隔的文件里绝不这样读。
   符合的整列每格换成 `NumberCell`（`str` 子类：原文 + 数值；`strip` 返回自己，标记不丢）。原文照旧，摘要里看到的仍是 `52.3%` / `1,5`。
2. **格级**：`parse_cell` 见到 `NumberCell` 直接给 `numeric`；裸的 `52.3%` / `1,5` 仍是文字（所以别处——`chartdata`、混列的诊断——对单格的判断不变）。`NumberCell` 与 `tag_columns` 进 `RUNTIME_FUNCTIONS`：父进程读表与生成脚本里的 `table_from_text` 是同一份源码，读出同一张表；公共模块换名，`PINNED_RUNTIME_NAME` 追加一行。
3. **大表（流式）读出同一张表**：已有的看护（`test_ai_data_large::test_the_streaming_reader_agrees_with_the_whole_file_reader` 的分号小数逗号用例）要求小表整份读与大表流式读结果一致，所以大表不能「不做」：`_read_large_text_table` 在扫描之前先预扫（`_large_tags`）——读开头 `TAG_HEAD_ROWS`（2000）行喂同一个 `ColumnTagger`，**没有任何一列还可能符合就不再读第二遍**（绝大多数大表没有带 `%` / 小数逗号的列，不多花一遍）；还有候选列才整份再读一遍（流式、可取消，进度记在 `scan` 阶段）。判定结果 `tags` 记进摘要（`DataSummary.col_tags`），扫描（`_scan_summary`）、缩减（`reduce_file` / `read_reduced`，父进程 `large_reduce` 与脚本是同一份源码）、预览行都经 `iter_table(…, tags=)` 逐行 `apply_tags`；脚本只在 `col_tags` 非空时才多写 `tags={…}` 字面量（`_large_reader_expr`），其余脚本逐字不变。两条路用的是同一个 `ColumnTagger`，所以判定相同；开头筛选只会更早排除、不会放进整份读会排除的列（有反例用例：开头全带 `%`、最后一行不带）。
4. **没做**：
   * XLSX 不做（Excel 里的百分数本来是数值格）；`chartdata` 的预检读表不动。
   * 不做「列里夹着别的写法的容错」（`52.3%` 与 `0.18` 混列、小数逗号与千分位混列）——这类列本来就是混列，仍走「数值列混了文字」问用户。
   * 不改 `_numlike`（嗅探分隔符与表头用的「像数」）：百分数不参与；`_numlike` 早就把欧式小数算作像数，所以分号文件的分隔符判断不变。
   * 老读法（`_detect` 嗅探不出读法的 `.csv` / `.tsv`）的大表读法没有整列判定（小表有，脚本与父进程同一个）：这类文件本来就是嗅探不出表的畸形文件，大表与小表在这里仍可能不同。
   * 不是读表的问题：全是百分数的单列配一列名字（一行一个成分）这种表，读对之后推荐的是分布图（`ecdf`）而不是按成分的柱 / 点——那是推荐规则（`_one_row_per_cell` 一族）的事，本次不动。

## 修订（2026-11-28）：多认几种文件——`.prn` / `.xy`、JSON Lines（`.jsonl` / `.ndjson`）（`ai_data_figure.jsonl_text`）

用户的目标是「适配更多形式的数据文件格式」。这一步只加**不需要新依赖、读法没有歧义**的两类：

1. **`.prn`、`.xy`**（仪器 / 衍射谱常见的纯文本导出）进 `TEXT_SUFFIXES`：与 `.txt` / `.dat` 走同一条嗅探（分隔符、表头行、没有表头时列名 `col1…`），进文件夹扫描。读不成表的（散文、二进制）与 `.txt` 同一口径。
2. **JSON Lines**（`JSONL_SUFFIXES`）：与 `.xvg` 同一个办法——运行时函数 `jsonl_text` 把全文改写成带表头行的 CSV 文本，之后照旧走 `table_from_text`；父进程读表与生成脚本调用的是同一个函数。
   * 每个非空行是一个**扁平对象**，值只能是数字 / 字符串 / 布尔 / null。列 = 各行的键按首次出现的顺序取并集；**缺键与 null 都是空格子**（与 CSV 的空单元格同义——真实的 jsonl 日志缺键很常见，整份拒绝等于不支持）。
   * 数字照**原文写法**（`parse_float=str` / `parse_int=str`，`1e5`、大整数不经 float 往返）；布尔写成 `true` / `false`；字符串原样。
   * **不猜、明确拒绝**（沿用现有码，不新增）：不是 JSON、某行不是对象、值是嵌套对象 / 数组、同一行重复键、`NaN` / `Infinity`、含 NUL / 孤立代理字符的文字、第一格以 `#` 开头（会被当成注释行丢掉）→ `data_malformed`；列数超上限 → `data_too_wide`（不截断）；没有任何记录 → `data_empty`；不是 UTF-8（可带 BOM）→ `data_decode_error`。
   * 要整份改写文本，所以与 `.xvg` 一样**没有大表读法**：超过小表上限 → `data_too_large`。
   * 物理行号：表头占第 1 行，原文第 n 行的记录在第 n + 1 行。
3. **没做**（各自单独的改动）：`.xlsm`（要改一句已上线的错误文案，等维护者同意）、`.json`（顶层对象数组 / 列式；`package.json` 这类不能进文件列表）、`.ods`、`.out`（项目里常有同名的二进制，进了白名单只会在文件列表里多出一堆「读不了」；留给 ADR 0215 的「让 AI 整理数据」）。

## 实现（ADR 0215 第一期·后端内核，2026-11-27）

「读取与整理可以由模型写，画图脚本仍出自模板」落在 `engine/ai_data_prepare.py` + `engine/agent_runner/prepare_tools.py`（内置循环的第三套工具集 `data_prepare`）：
模型只写**一个**准备脚本 `prepare.py`（`python prepare.py <输入> <输出.csv>`，stdout 末行报 `rows_in / rows_out / dropped`），由父进程在受保护的试跑子进程里跑
（写入绊线 + 禁起进程 + 系统沙盒 + 断网 + 进程内读白名单）并核契约（恰好一张 UTF-8 CSV、现有读表读得出且≥1 列数值、行数与报告一致、不同 `PYTHONHASHSEED` 下两次输出字节相同）。
候选在 `cache/ai_prepare/<sid>/`，`candidate_table(sid)` 在 ready 后交出整理好的表（给「采用之前」出备选图用，本期不接 `ai_data_propose`）；`adopt` 才把脚本与表**新建**进
`<数据文件夹>/tavotto_figures/`（只经 `scriptlock.create_script`，表开头 `#` 行是来源证明）。准备这一段「算得对不对」不核，只给来源证明（0215 第一节 B 档）。

## 修订（2026-11-28）：`.xlsm`（带宏的工作簿）按 `.xlsx` 同一条路读

`.xlsm` 原先与 `.xls` / `.xlsb` 一起被拒绝（`data_excel_unsupported`）。查提交与文档，当初是「没做」，不是「有意不读带宏的文件」。它与 `.xlsx` 是同一种 zip + XML，只多一个 `xl/vbaProject.bin` 成员；`xlsxread` 只按名字读工作表与共享字符串，那个成员从不打开、更不执行。

1. `xlsxread.LEGACY_SUFFIXES` 去掉 `.xlsm`，`ai_data_figure.XLSX_SUFFIXES` 加上它；所有按「是不是工作簿」分叉的地方都用这一个元组（文件夹摘要按工作表列、`/api/ai/data-files` 带 `sheets`、生成的脚本用 `read_xlsx`、前端 `isWorkbook`——后两处原来写死 `.xlsx`，是这次要对齐的同源对）。
2. 防护一条不少：成员数、声明与实际大小、重名、加密、路径穿越、DOCTYPE 的检查对它同样生效；不是 zip 的 `.xlsm` 与 `.xlsx` 同一个码（`data_xlsx_invalid`）。
3. 错误文案 `data_excel_unsupported` 去掉 `.xlsm`（中英文；维护者 2026-11-28 同意）：「不支持旧版 Excel 文件（.xls / .xlsb），请在 Excel 里另存为 .xlsx 或 CSV。」
4. 读表函数 `read_xlsx` 本身没变（它本来就不看后缀）；但公共模块内嵌了 `xlsxread` 的源码，`LEGACY_SUFFIXES` 一改字节就变，所以 `PINNED_RUNTIME_NAME` 换了名（8a8dce6b → 8255cb1b）。

## 修订（2026-11-28）：点名的多条纵轴上限从 3 放到 8；调色板加第 8 种颜色（`ai_data_recipe.MULTI_Y_MAX`、`ai_data_template.PALETTE`）

来源：数据准备的真模型验收里，模型把 `species.out` 整理成「时间步 + 6 个物种」并建议 6 条都画，现有上限是 3，结果只画出 1 条。维护者 2026-11-28 定：**用户或模型点名时**放到 8 条；**规则自己默认选列时仍最多 3 条**。

1. `MULTI_Y_MAX` 3 → `MAX_GROUP_LEVELS`（8）：同一根轴上的线靠颜色分，与颜色分组同一个上限。趋势类的 `FamilySpec.y_max` 跟着用它；多个纵轴各自的误差列（`err` 数组）的个数上限是同一个量，随之放宽。
2. **调色板从 7 种加到 8 种**（维护者同日同意）：实际渲染 8 条线时才发现第 8 条与第 1 条同色——`PALETTE` 是 Okabe–Ito 去掉对比弱的黄之后的 7 种。加的是中性灰 `#7F7F7F`，放在**末尾**：前 7 个的顺序不变，已有的图重新生成颜色不变。这同时修了一个既有问题：颜色分组的上限本来就是 8，8 个分组时第 8 组一直与第 1 组同色。「线型图例」的示意线原来写的是 `PALETTE[-1]`（指望末尾是黑），改成写明黑色。测试看护两个上限都不超过调色板的颜色数。
3. 规则自己把宽表的几列一起当纵轴的上限另起一个名字 `DEFAULT_MULTI_Y = 3`（原来是写死的 3），不变：没人点名就不往一张图上堆线，超过 3 个数值列照旧先问。
4. 「读懂数据」提示词里那句「有横轴时最多 3 个」**没改**：这次只放宽「点名能画几条」，不改变连 AI 时模型默认建议几条。
5. 超过 8 个的点名仍是请求形状错误（`propose_input_invalid`），不截断。其余条件（都是数值列、同单位、没有编号列）一条没动。

## 修订（2026-11-28）：中文的「均值 / 标准差」配成一对（`ai_data_figure.error_match` / `_cjk_partners`）

「标准差 / 标准误 / 置信区间 / 误差」这些词本来就认得是误差量（`_ERROR_CJK`），缺的是**搭档**：`error_match` 找搭档时只看名字里的英文词（`mean` / `avg` / `average`），中文的「均值」配不上，于是「处理, 均值, 标准差, n」这种已汇总的表，现成的标准差没被当成误差线用，规则反而拿 `n` 当了纵轴。同样形状的英文表（`cut, mean_price, std_price`）一直是「均值点 + 现成误差线」。

补的是与英文那条**同一个思路**的中文版（只在英文那条没找到搭档时才试）：去掉误差词与连接符（空白、下划线、括号、「的」……）之后——

* 什么都不剩（列名就是「标准差」）→ 搭档是名字里带均值词的列：中文的「平均值 / 均值 / 平均数 / 均数 / 平均」，或英文的 `mean` / `avg` / `average`；
* 剩下核心（「产量标准差」→「产量」）→ 搭档是去掉均值词后核心相同的列（「产量」「产量均值」「平均产量」）。

不变的：误差列之间不互相当搭档；旁边没有说自己是均值的列就没有搭档（「标准差」+「读数」不配）；多个候选仍是歧义（交给原有的处理）；说不清种类的「误差」仍记 `unknown`，绝不当成 SD；`paired_error`、误差列校验、`_summarised_shape` 都没动——它们读的还是 `error_match` 这一处的结果。只凭名字找搭档，不凭名字认任何别的角色。

均值列末尾重复的英语统计括注（例如「压力均值 (kPa) (Mean)」）只在中文配对和单位判定时忽略，显示的列名不变。
这样「压力标准差 (kPa)」仍能找到它；任何明确标为 Pa 的误差列都不会作为 kPa 误差线自动绘制。

### 百分数单位与误差定义（2026-11-28）

文本数值列已由整列解析确认是百分数时，出图轴和趋势图图例保留 `%`（不重缩放）；普通小数、混合写法不猜。小表和流式读使用相同的整列判据；已写出的百分号不重复添加，现有下划线单位后缀仍按原规则。现成误差列的确认不等于重算统计量。

## 修订（2026-11-30）：数据出图有自己的开关 `ai.data_figure.enabled`（本次行为不变；缺省跟随 `ai.taf.enabled`）

原先「全部在 `ai.taf.enabled` 后面」其实管着三件事，现在拆开，三件事各归一个开关：

1. **「从数据到图」v2 的入口与接口** → `ai.data_figure.enabled`（读法唯一出处 `engine/ai_data_gate.py`）：`/api/ai/data-files`、`data-understanding`（GET / POST）、`data-overview`、`data-figure/data-digest`、`data-progress/<rid>`（含 `cancel`）、`data-figure/propose`、`data-figure/understanding/<id>`、`data-figure/thumbnail/…`、`data-figure/discard`、`data-figure/commit`，脚本清单（`/api/registry`）里的 `generated_from`，以及前端首页左卡、工作台「数据」页、数据页画出的图换误差种类（能力接口新字段 `data_figure_enabled`，`tafFlagStore` 读它；字段缺失 = 关）。关着时仍是 404 + `taf_disabled`（码不改名）。
2. **助手面板旧的「从数据出图」表单**（`POST /api/ai/data-figure`，v1；前端 `AiPanel` 的 `tafEnabled` 读 `taf_enabled`）→ 仍是 `ai.taf.enabled`。
3. **改图助手用外部命令行时走候选副本**（`ai_bridge._taf_enabled`）→ 仍是 `ai.taf.enabled`。

**语义**：`ai.data_figure.enabled` 是显式布尔值时以它为准；键不存在或不是布尔值（"true"、1 都不算）时取 `ai_data_gate.default()`——本次它就是 `ai.taf.enabled`，所以所有用户的行为逐字不变（没开实验开关的仍是关，开了的仍是开）。缺省值从哪里来只在 `default()` 这一处，将来改默认只改它（已于 2026-12-01 改为 `True`，见文末 2026-12-01 修订）。本机缓存键 `tavotto.taf-enabled` 不改名（缺省期两个开关同值，升级用户不会多闪一次）。（2026-12-02 起此处已改：缓存键换成 `tavotto.data-figure-enabled`、旧键不再读、没有记录时初值按产品缺省「开」，见 2026-12-01 修订节末「首页首次启动不换版」。）

## 修订（2026-11-30）：按文件**内容**认数据文件，不只看后缀（`ai_data_figure.table_kind` / `walk_data_files`）

来源：维护者要求「以数据格式为判定依据」。此前总闸是后缀名单 `TABLE_SUFFIXES`，`.out` / `.log` / `.res`、没有后缀、后缀写错的文件，内容再规整也不出现在数据页里（2026-11-28 那一节把 `.out` 留着不收，理由是项目里常有同名的二进制，进了白名单只会多出一堆「读不了」——本节的做法正是让它们**不列**，而不是列成读不了）。

1. **读法只有一个出处：`table_kind(path)`**，结果 `csv` / `tsv` / `text` / `xvg` / `jsonl` / `xlsx` / `legacy`（`.xls` / `.xlsb`，拒绝读）/ `None`（不是数据文件）。
   * 后缀在 `TABLE_SUFFIXES` 或旧 Excel 名单里：只看后缀、不碰文件系统，**与以前逐字相同**（`.csv` 里装着别的东西也仍按 `.csv` 读，不被内容「纠正」）。`TABLE_SUFFIXES` 本身一个字没动。
   * 后缀不在名单里（含没有后缀）且不在下面的闭集里：只读开头 `SNIFF_HEAD_BYTES`（64 KiB）按内容判，**只会得到 `xlsx` / `csv` / `tsv` / `text` / `None`**——不认内容是 `.xvg` / JSON Lines 的未知后缀文件（它们要整份改写文本，靠后缀才不误伤）。
2. **判据（保守：宁可不列）**。
   * `xlsx`：文件头是 zip（`PK\x03\x04`）且 `xlsxread.XlsxBook` 打得开、至少一张表；成员数 / 声明与实际解压大小 / 重名 / 加密 / 路径穿越 / DOCTYPE 的防护全在 `XlsxBook` 里，这里不另写一份、也不绕过；任何 `XlsxError` = 不是数据文件（不报错）。不是工作簿的 zip 不是数据文件。
   * 文本表：开头按整行截断（避开半个多字节字符与截断的末行）→ 魔数（PNG / PDF / ELF / SQLite / gzip 等）与 NUL / 控制字符占比（与 `read_text_table` 共用 `_ctrl_heavy`）→ 编码（`decode_text`，UTF-8 / BOM / UTF-16 / GB18030）→ 以 `<` `{` `#!` `%PDF` 开头的不收 → 再按种类逐个用**同一套** `_detect`：`.csv` 规则找到逗号 / 分号分隔 → `csv`；`.tsv` 规则找到制表符 → `tsv`；`.txt` 的通用嗅探找到空白分隔 → `text`。判据以**结构一致性**为主（2026-11-30 用 91 份真实表实测后从「数值格过半」改成这样：原判据漏了 `fmri` / `tips` / `Titanic` 这类文字分类列多的表和只有几行的小表）：
     * 有明确分隔符（`csv` / `tsv`）：数据块里各记录列数一致、≥ 2 列、≤ `MAX_COLUMNS`、记录数 ≥ `SNIFF_MIN_RECORDS_EXPLICIT = 4`（表头 + 3 行数据；实测最小的真表 `percent_strings` 是表头 + 6 行），且**至少一列是数值列**（该列非空格多数是数，单个百分数 `52.3%` 算数）。不再要求全表数值格过半，也不拒收「整列同值」（单位列、批次列、尾部多出的空列都常见）。没有数值列的 CSV 形状日志（时间戳, 级别, 消息）、英文散文、清单一律不收。
     * 只有空白分隔（`text`，散文风险高，更严）：记录数 ≥ `SNIFF_MIN_RECORDS = 5`；块里数值格占 `SNIFF_MIN_NUMERIC_SHARE = 0.5` 以上；没有「整列都是同一个纯标点记号」的列（`key = 1` 的 `=`、竖线表格的 `|`，判的是记号的形状而不是「同值」）；不是 `name: 5` 一类的键值清单。
     * 都要：数据块占非注释行的 `SNIFF_MIN_BLOCK_SHARE = 0.5` 以上（前面可以有仪器的说明行，散文夹着几行数字不算）；`RaggedLayout`（列数对不上）不收。
   * **同内容读出同表**：内容认出的文件按它的种类读——`table_kind` 给 `csv` / `tsv` / `text`，`_effective_suffix` 把它换算成 `.csv` / `.tsv` / `.txt` 交给 `read_text_table`，所以同一份内容无论叫 `t.csv` 还是 `t.rawdata`，读出的状态、错误码、表头行、列、行都逐项相同（含「没认准、要点表头行」的 `two_row_header`：两种名字都是 `unsure` / `data_header_invalid`）。
   * 取舍：**只有一列的数字清单不收**（没有横轴也没有分组，没法画，而这类文件更常是别的东西；`.txt` 本来也不认）；数据块之后还有别的尾行（页脚）的不收（与 `.txt` 的 `data_ragged` 同一类，用户把它改成 `.txt` 就能走「指定表头行」）。
   * 整份读下来才发现是 `data_not_table` / `data_binary` / `data_empty` 的，文件夹摘要与 `/api/ai/data-files` 直接**不列**（`NOT_DATA_CODES`，只对后缀不在名单里的文件；名单内后缀照旧报出来）。
3. **明显不是数据的后缀不看内容**（闭集 `NEVER_DATA_SUFFIXES`，小写带点，与 `TABLE_SUFFIXES` 不相交）：源码 / 脚本（内容是代码，行宽碰巧整齐也不是数据）、文档 / 标记 / 配置（含 `.json` / `.xml` / `.md` / `.yaml`，散文或键值）、图片 / 音视频 / 字体（二进制）、压缩包 / 可执行 / 库 / 编译产物 / 镜像（二进制）、二进制数据容器（`.npy` / `.h5` / `.parquet` 等本链路不读）、编辑器与系统的临时文件。**不含** `.log` / `.out` / `.res` / `.dat`。隐藏文件、Excel 锁文件 `~$*`、`PRUNE_DIRS` 与 Tavotto 自己的输出目录（`tavottofile` 等）、链接、FIFO / 设备照旧不进。
4. **发现**：`walk_data_files(root, legacy=, scan_max=, want=)` 在 `discover.walk_files`（遍历规则仍只有那一份，新增可选参数 `others` / `skip_suffixes` 只回传候选、不读）之上，把候选按相对路径排序后只嗅探前 `SNIFF_MAX_FILES = 200` 个（顺序确定，两次发现看到同一批），其余不看、`truncated` 置真（文件夹摘要的 `truncated_reason` 是 `scan`）；超过 `MAX_BYTES` 的与空文件不看；结果按（路径、字节数、mtime、inode）缓存（≤ 4096 项）。`want`（相对路径）= 指名查找：只嗅探那一个、不受个数上限限制，所以 `resolve_file` / `with_explicit_table` 这类按路径查的地方不会因为根目录不同（项目根 vs 所选文件夹）名额不同而互相矛盾；路径仍只认遍历实际列出的项，不拿请求里的字符串拼路径。
5. **大文件**：未知后缀的文本表超过 `SMALL_BYTES` 也自然走现有的大表流式路径（`read_text_table` 本来就不看这类后缀），嗅探只看开头 64 KiB；内容认出来的大表同样受 `PROFILE_LARGE_BYTES` 预算。工作簿仍只认小表（`xlsxread.MAX_BYTES`）。
6. **分派点**（全部改走 `table_kind` / `walk_data_files`，不留按后缀分叉的旁路）：`inspect_data_source`（v2 才按内容；v1 逐字不变）、`profile_folder`、`ai_data_overview.resolve_file` / `overview` / `_data_path`（脚本来源注释里的数据路径只有名字，用纯字符串的 `may_be_data_name`）、`ai_data_propose.with_explicit_table` / `_read_merged`、`ai_data_roles` 的表头预览闸、`ai_data_template._is_xlsx` / `_merged_reader_expr`、`app.py` 的 `/api/ai/data-files?formats=all`（默认只列 CSV 的分支不变）、前端 `fileRows` / `isLargeFile`（按响应里有没有 `sheets` 键判工作簿，`isWorkbook(path)` 保留作后缀名单的镜像）。
7. **父进程读到的表与生成脚本读到的表同一口径**：选「种类写进摘要、脚本只照抄」，不在脚本里再嗅探。文本表：未知后缀走的就是 `.txt` 那条读法，摘要里的 `delimiter` / `header_row` / 编码本来就以字面量写进脚本（`_reader_expr`），脚本不看后缀。工作簿：`_summarize_book` 把 `DataSummary.kind = "xlsx"` 记进摘要（不进 `to_dict`，对外响应不变），`_is_xlsx` 读它，于是脚本用 `read_xlsx`。公共运行时模块**没有变**（没有任何经 `inspect.getsource` 内嵌的函数被改），`PINNED_RUNTIME_NAME` 不动；`tests/test_ai_data_recognize.py` 看护「公共模块里读出来的 == 父进程读出来的」与端到端 `data_check == "verified"`。
8. **安全与隐私**：只读，不写数据目录；不执行任何文件；嗅探用 `O_NOFOLLOW` + `lstat` 只认普通文件；遥测 / 日志不记文件名、列名、内容（本节没有新增任何遥测；**修订 2026-12-04**：结果事件由 [ADR 0231](0231-data-figure-feedback-loop.md) 三期另加，不含文件名、列名与内容）；不放松任何现有上限，`xlsxread` 防护一条不少。无新增错误码、无新增界面元素或文案。
9. **没做**：未知后缀的 `.xvg` / JSON Lines / 旧 Excel 内容识别；内容认出来的文件的「改后缀」引导；嗅探个数上限与头长度不进设置。

## 修订（2026-11-28，维护者批准）：每个类别一个值——排序点图与排序柱图（`ai_data_recipe._ranking_shape`、`ranking_points` / `ranking_bar`）

**起因**：`类别, 数值` 一行一个类别、没有现成误差列的表（问卷计数、成分占比、各城市人口）只能得到分布图（`ecdf` / `box_points_single` / `hist`），那是错的图——一个类别一个值，没有「分布」可看。ADR 里的 `ranking` 族没有模板（`RENDERABLE` 不动、`FamilySpec("ranking")` 的规格不碰），所以这一步在 **comparison 族**里加两个备选码，复用它已有的 `recipe.order`（`value_desc` 按类别均值排）。

**触发**（`_ranking_shape`，规则路，没人点名时；只在 `_summarised_shape` 为 None 即没有配上对的现成误差列时才问）：全部满足——① 带行数据的小表、不是大表 / 把列当分组 / 个体编号；② 恰好一个画的数值列、没有有序横轴；③ 类别列恰好一个：`cats` 只有一列就是它，没有分组列时是表里恰好一个「每行一个名字」的文字列（`_label_columns`，从 `_summarised_shape` 原样抽出共用，判据不变）；④ 每个类别恰好一行（`_one_row_per_cell`，与已汇总的表同一份判据）、画出来的类别 2–`MAX_RANKING_ITEMS`（30）个。有误差列（配得上的仍走 `points_err` / `bar_err`，一个字节不变）、同一类别两行、有有序横轴、31 个及以上类别都不触发，结果与从前相同。

**备选**：`ranking_points` = `[points, none, main]`、`order=value_desc`；`ranking_bar` = `[bar, none, main]`、`order=value_desc`，**只在画的每个值 ≥ 0 时给**（线性轴、柱从 0 起才诚实；有负数只给点图）。界面名字与那一句是维护者批准的原文：「排序点图」「每个类别一个值，从高到低排好，看谁高谁低。」、「排序柱图」「每个类别一个值，从 0 起画，用柱的高低比较。」。默认从高到低；「保持表里的顺序」的切换这次不做。

**实际顺序与原因**：`ranking_points` 是推荐；`ranking_bar` 排在**所有含原始点的备选之后**，即 `ranking_points` → 原来的分布类备选（`ecdf` 等，留着当备选）→ `ranking_bar`。原因：`enforce_order` 的 `bar_before_raw_points`（含原始点的画法先于只有柱的画法）是有意的原则，按「只有柱」分区、对整张列表生效；`ranking_bar` 是 bar-only，所以被挪到最后。没有为这两张卡改它的落点；「条形第二」与它冲突，交维护者决定以后要不要动。

**护栏**：`validate_recipe` 里 comparison 的横轴类别列原本只认 `s.groups`（有重复取值的文字列），一个名字一行的标签列一律 `column_type_mismatch`。现在**只对「comparison 族 + `order` 为 `value_desc` / `value_asc` + `err` 为空」这一种配方形状**多认 `label`（`_is_ranked`；已汇总表的 `err` 先例同理），同时收紧：这种形状下类别列若不是分组列，取值规则 `_rank_problems` 要求画的行里每个名字恰好一行（`_one_row_per_cell`）、2–30 个。拒绝码只用现成的：不是每个名字一行 = `column_type_mismatch`（`x`，detail `one_row_per_label`）；超过 30 个 = `ranking_too_many_items`。**没有新增拒绝码、没有新增界面文案**；规则路自己生成时本来就满足这两条，用户看不到它们，它们是给模型 / 手写配方兜底的。`as_given` 与别的族的行为不变（用例锁住：同一份「每类多行 + 标签列」配方在 `as_given` 下仍是 `column_type_mismatch`）。

**叫法**（2026-11-30 维护者同意）：`ranking_bar` 的卡片原先叫「排序条形」、说明写「用条的长短比较」，而图画的是竖着的柱、依据那一行也写「每行一根柱」；改叫「排序柱图」，说明是「每个类别一个值，从 0 起画，用柱的高低比较。」。英文「Ranked bars」不变。

**两处出图细节**（真页面上看出来的）：① 画的值全是正数、最大 / 最小 ≥ `RANKING_LOG_RATIO`（1000，三个数量级）时，`ranking_points` 用对数纵轴（`scale=log_y`），这种表不给 `ranking_bar`（柱从 0 起，配不了对数轴）；有 0 或负数的仍是线性轴。② 类别名横着摆会相碰时才转：≤ 12 个斜放 45°，更多的竖放并把刻度字号收到「一个类别的宽度放得下一行字」（不小于 5 pt）；不相碰的图与此前逐字节相同的画法。③ 排序图的类别轴不画短刻度线（不带信息，朝内时扎进柱子里）；点图纵向上下各留一成，最高 / 最低的点不贴边框（柱从 0 起，不加）。这段只写在排序配方（`_is_ranked`）的脚本里，别的比较图不变。

**连带**：`CANDIDATE_CODES` 加两个码；看图目的归 `compare_groups`（`FAMILY_PURPOSE` 本就按族）：`ranking_points` 进 `_RAW_COMPARE`（与 `points_err` 同属排前的点类画法）、`ranking_bar` 进「也回答」（不上提）；`WHY_NOT` 不加码，没有适用理由时 `why_not` 为 None。依据句复用 `points_err` / `bar_err` 的主句「按 N 行绘制，每行一个点 / 一根柱」，不带「误差线取自…」那半句（`web/src/lib/dataBasis.ts`，`RANKED`）；后端 `facts` / `unplotted` / 指纹核验不变。推荐考卷 harness（`tests/support/data_figure_recommend.py`，判据路径，改动压到最小）：考卷早就预留了 `ranking_bar` / `ranking_points` 这两个名字，所以备选码直接叫这两个名字；它们在 `METHODS` 里从 `no_template`（族 `ranking`）变成 `coded`（族 `comparison`——画在 comparison 族里，`ranking` 族仍没有模板、`RENDERABLE` 不动）；`classify` 把「comparison + `order` 排序」归到它们；`legal_universe` 像 `*_err` 一样直接取规则给的那份配方；响应的 `values` 不带 `order`，`rules_run` 按码认。考卷 json 的答案一个字没改。实测（41 条、规则臂）：第一名命中 28 → 30（RC-P05B、RC-H08），任一备选命中 31 → 33，违规推荐 3 → 3、违规出现 6 → 6；RC-P05A / RC-H04 第一名从 `ecdf` 变 `ranking_points`，两者前后都不在标准答案里、也不是违规。`test_ai_data_purpose` 里钉死的 28 / 31 随之改成 30 / 33。右栏「分组」一行没有改（备选里的分布类仍是不分组的单组画法）。

**没做**：「保持表里的顺序」的切换（控件位置要先给维护者看页面）；每类一个值但有两个以上数值列、多个分组列、大表、合画的排序图；类别多于 30 个时的「只取前后若干」。

## 修订（2026-11-30）：列名里的复合单位不拆（`ai_data_figure.unit_suffix`）

`比表面积_m2_g` 的轴标题以前是「比表面积_m2 (g)」、`电导率_S_m` 是「电导率_S (m)」：闭集单位后缀只看最后一节，把 m²/g 说成了 g（排序卡片的真页面评审里看出来的；规则是原有的）。
现在单位前面那一节本身也像单位时——在闭集 `UNITS` 里、是常见的额外单位记号（`S` / `N` / `mL` …，只用来认「这是复合单位」）、或是 `m2` / `cm3` 这类幂次写法——整个不认：
轴标题原样显示列名（哪个是分子、是乘是除，列名里没有，不猜）。「同单位才画在一根轴上」「把列当分组」的比较另用 `unit_key`：复合单位以末尾那几节的原样写法当键（`mg_kg`、`m2_g`、`g_cm3`），只和一模一样的写法相等——`a_m2_g` 与 `b_g` 不再被当成同单位，`dose_mg_kg` 与 `voltage_mV` 照样拦得住（**不能**把复合单位当成「没有单位」：那样会绕过不同单位不同轴的判定，评审里指出过），同一个复合单位的两列可以画在一起。
单一单位的列名（`voltage_mV`）与此前逐字相同。**单个字母**当前一节时只认 `S` `N` `T` `F` `V` `W` `J` `L` `m` `s` `g` `h`：`A` / `B` / `C` / `D` / `K` / `M` 更常是系列的名字（`conc_A_mM`、`conc_B_mM`、`conc_C_mM` 是三条同单位的线——第一版把它们当成复合单位，考卷 DF-10 因此红过），照旧按单一单位处理。误差列的单位解析（`_declared_error_unit`）另有自己的复合单位写法，不在本次范围。


## 修订（2026-12-01）：1.0 起默认打开

维护者 2026-11-30 拍板：1.0「从数据到图」默认打开、拆开关；改图助手那条路仍默认关。

* **默认值**：`ai_data_gate.default()` 返回 `True`（以前返回 `ai.taf.enabled`）。`ai.data_figure.enabled` 是显式布尔值时以它为准；键不存在或不是布尔值时为开。能力接口 `data_figure_enabled` 随之缺省为 `true`；前端 `tafFlagStore` 读它，仍是「字段缺失（老后端）当关」。
* **如何关闭**：在 AI 设置里把 `ai.data_figure.enabled` 显式写成 `false`。关着时 v2 的全部接口仍回 404 + `taf_disabled`（码不改名），入口不出现。
* **旧开关 `ai.taf.enabled` 现在只管两件事，仍默认关**：助手面板旧的「从数据出图」表单（`POST /api/ai/data-figure`，v1）与改图助手用外部命令行时走候选副本（`ai_bridge._taf_enabled`）。它的取值不再影响 `ai_data_gate.enabled()`；能力接口里 `taf_enabled` 与 `data_figure_enabled` 互相独立。
* **「让 AI 整理数据」仍需子开关且默认关**（2026-12-04 起子开关默认开、显式 `false` 才关，见 [0215](0215-data-figure-model-written-scripts.md) 同日修订）：[0215](0215-data-figure-model-written-scripts.md) 的 `ai.data_figure.prepare` 只认显式 `true`，缺省仍回 404 `prepare_disabled`，能力接口的 `data_prepare_available` 在子开关没开时为 `false` 且不探测连接。默认打开的是「从数据到图」，不是模型写脚本。
* **整理的总闸换了读法（issue #2443）**：`app._data_prepare_master_enabled()` 原先读旧开关（`ai_figure_edit.enabled()`），翻默认值后会出现「数据出图开着、整理的总闸却关着」；现改读 `ai_data_gate.enabled()`，与 v2 其它接口同源。`_data_prepare_gate` 与能力接口的 `data_prepare_available` 仍共用这一处。总闸关着回 404 `taf_disabled`，子开关没开回 404 `prepare_disabled`，两个码不变。
* 本文前面写「在 `ai.taf.enabled` 后面」「默认关」的段落，凡指 v2 的入口与接口，均以本节为准；指 v1 表单与候选副本的，仍照原文。
* **首页首次启动不换版（2026-12-02）**：`tafFlagStore` 的本机缓存键换成 `tavotto.data-figure-enabled`，旧键 `tavotto.taf-enabled` 不再读（那里的 '0' 多半是上一版「缺省关」顺手记下的，不代表用户关过）；没有记录时初值按产品缺省「开」画，所以新装与升级用户在能力请求回来之前首页就是入口卡版，不再先按关画、约 1.3 s 后整体下移再换版。只有显式关了开关的人，在改完设置后的那一次启动会换一次版。浏览器试用版（playground）与 Codex 内嵌画布没有首页，但画布 / 属性页共用的组件会读该 store、又没有后端：两个入口文件在挂载前调 `pinTafFlagOff()` 把它钉成「关、已定」，不请求、不写缓存，行为与以前一致。老后端（字段缺失）仍当关，会在回来后换一次版（前端与后端同包发布，不是常态）；显式关了开关的用户升级后的第一次启动（旧键里是 '0'、新键还没有）同样先按开画、回来后换成关一次，之后缓存记着。
* **外发口径不变**：默认打开不新增任何发给 AI 的内容。没连接 AI 时数据不出本机；连接了 AI 才会有「读懂数据」的请求，其范围仍是 0215 里批准的那一句。

**默认打开后「读懂数据」的外发口径（维护者 2026-12-02 当面选定）**

*发什么*：表名、列名、每列的类型与统计摘要、每列最多 20 条文字样本，发给用户的 AI；**数据行本身不发**；不经过 Tavotto 的服务器。
**2026-12-05 订正**：表头嗅探不准（`unsure`）时另发表头附近 ≤ 8 行原文（每行 ≤ 120 字，见上「发给模型的」），其中可能有数据值，所以「数据行本身不发」说过头了；界面隐私说明与 1.0 发行说明改为如实写出这一例外（措辞维护者 2026-12-05 定）。`ai.taf.understanding` 缺省仍是 `auto`。

*`auto` 用哪些 AI*（原话「B2」）：**只用用户自己在 Tavotto 里连接的 AI**——Key / 账号登录连接（`first_key_connection`）。本机自动识别到的订阅命令行（已登录的 Claude Code / Codex）**不再自动用**：
此前 `auto` 在没有 Key 时会顺延到它，等于一个从没在 Tavotto 里连过 AI、只是装了命令行的用户，一点开数据文件就把上面那些信息经他的订阅发出去（真实 Key 冒烟时在全新数据目录里发现）。
现在订阅仍列在 AI 菜单里，用户**自己选它**（`mode: connection` + `sub:*`）之后才用；改回 `auto` 就又不用。实现上 `ai_data_roles._auto_connection` 去掉了订阅这一档，并且 `start` 挑中的连接一路显式传给 `call_structured`（`auto` 也钉住），后台线程里不会再挑一次、顺延到订阅。
没连 AI、只有识别到的订阅、或已在菜单里关闭的用户：什么都不发，状态是 `none` / `off`。

*要不要先问*（原话「选B」）：摆给他的两个选项是「A 第一次先问、点了使用才发」与「B 自动发，第一次真的用到时把隐私说明显示一次」，他选 B（当时我的建议是 A）。
落实：出备选的响应表明这次确实起了读懂数据（`understanding` 存在且不是 `off`，含随后失败的）且本机还没确认过时，数据页右栏文件名下显示一次已批的隐私原文（复用 `dataFigureV2.privacy.read`，一字不改），后跟「已了解」（本机记下、不再显示）与「停用」（等同在 AI 菜单里选不用 AI 分析；关成功才收起）。「是否显示过」只记在本机 `localStorage`，不含用户数据。AI 菜单里的隐私入口保留。说明行的真页面他看过后回「可以」。

*更正记录*：我第一次向他解释 A / B 时把范围说成「连了 Key 的用户」，漏了订阅命令行这一档；冒烟发现后如实告知并请他重定，才有上面的 B2。
**后续**：合入并发版后同步官网隐私页（默认状态与这段外发说明）。

## 修订（2026-12-03）：纵轴标题与类别刻度不截断、不重叠（`ai_data_figure.shared_axis_label`、`ai_data_template.fit_ylabels` / `fit_category_ticks` / `ticks_touch`）

**起因**（合成表复现，纯版面问题，不碰任何判据）：① 三条同单位的趋势线（`temperature_K`、`carbon_temperature_K`、`titanium_temperature_K`）画在一根轴上时，纵轴标题是把各列的轴标题用 `, ` 连起来竖排，比图还长，两头被截掉，而图例里本来就写着每条线的名字；② 比较类图类别多、各类 n 不同时，刻度文字是「类别名 + 换行 + `(n = k)`」，12 个这样的名字横着摆全叠在一起。#2413 给排序图做过防重叠，但那段只写在排序配方（`_is_ranked`）的脚本里。`ai_data_recipe.py` 没有改：哪些图、什么顺序、能不能画，一个字节不变。

**A. 纵轴标题**（只有趋势族有多条纵轴；每一档只在上一档不适用时才用）：
1. **共用量名 + 单位**（`adf.shared_axis_label`，生成脚本时在父进程算，写进 `YLABEL` 字面量，脚本里没有新代码）：几条纵轴的 `unit_key` 相同且非空、每列都认得出单一单位（复合单位不拆，与轴标题一致），且列名去掉单位后有共同的结尾词（先）或开头词（后；整词、按 `_` / 空格切，至少 3 个字符、不全是数字）时，标题是「共同部分 (单位)」，如 `temperature (K)`。图例仍逐条写名字。
2. **逐列罗列，放得下才一行**（`fit_ylabels`，在公共模块里）：没有共同的词、没有单位或单位认不出时仍是 `列 A, 列 B, 列 C`。「放不下」的基准是**坐标区高度**（评审后改，原先只看画布）：竖排的标题比坐标区高 5% 以上（共用 y 的几个子图取最矮的那个），或伸出了画布；放得下一个字不改。放不下：在逗号处折成 2–3 行（不拆列名），仍放不下按 0.5 pt 往下退字号。
3. **单条纵轴、列名很长**：同一个函数，在 `_`、再在空格处折成 2–4 行（不拆「(单位)」），再退字号。
折行取**各行字数最均衡**的断法（各行字数平方和最小）；多行（2 行及以上）竖排标题的行距设 1.18，单行不设（与改前逐像素一致）。折行都从原文重来，所以刻度转向让坐标区变矮之后会再量一次。
字号下限：纵轴标题取 max(期刊字号下限, 6 pt)（没有期刊规范时 6 pt；刻度类别名的下限仍是 5 pt 与期刊下限取大）。退到下限仍比坐标区长就保持下限、允许略超坐标区，但伸出画布的继续退（不低于 3 pt），绝不截断。不同单位的列本来就画不到一根轴上（`multi_y_ok`：认得出的单位至多一种），所以「单位不同」的罗列在实际中出现在「没有单位 / 同单位但没有共同量名」的列上。

**B. 类别刻度**（`fit_category_ticks`，所有「固定位置 + 写死文字」的横轴类别：points_mean、box、bar、bar_err、points_err、排序图……共用这一份，原来写在排序图脚本里的那段已删，不留第二份）：先画、量相邻两个名字，**相碰才动**，不碰的图一个字不改、也不多一次 `tight_layout`。量法（`ticks_touch`）：横着摆的，间距不足三分之一个行高就算碰（行高按单行算，带 `(n = k)` 的两行名字不因为行数多而加大留白）；斜放 / 竖放的外接框天然相交，改量相邻两行字之间垂直于字的距离 = 刻度步长 × sin 转角，够不够文字的高度。分面时所有格一起判、一起动（同一个转角、同一个字号、同样并不并 n），不会一格转了一格没转。相碰时依次：① 转——不多于 12 个斜放 45°（右对齐、绕锚点，顶端对齐锚点），更多的竖放，并把字号收到「一个类别的宽度放得下一行字」（排序图原有的公式）；② 带第二行 `(n = k)` 的把 n 并到名字同一行（如 `control (n = 12)`），并行后相邻名字的净空不足半个字高时再退至多 1 pt；③ 还相碰就一次 0.5 pt 往下退字号，不低于下限；④ 不多于 12 个的、斜放退到下限仍相碰，才改竖放。**转了不等于缩字号**：不相碰就保持原字号。转过之后（评审后加）：斜放的名字顶端（外接框）离轴线至少 2.5 pt——量到不够就调 x 刻度的 `pad`，不写死——并整体向右挪 0.25 个字号，让末端对准刻度线（原先竖直居中，顶端离轴线只有约 0.8 pt、视觉上挂在刻度线左边）；坐标区高度不足图高 45% 时优先退标签字号（不低于下限）。这些只在「旋转了」时生效，没转的图不动。**排序图同样受益**，所以排序图不再与改前逐像素相同（原来也贴线）。
数值轴（自动定位器）不动，它们相碰仍由 `fit_fonts` 退字号处理。

**与 `fit_fonts` 的先后**：`fit_fonts(fig, floor)` 本来就是每个脚本的收尾一步，两个新函数从它内部调用，所以脚本里的调用文本不变（`tp.fit_fonts(fig)` / `tp.fit_fonts(fig, 5.0)`）。顺序：摆图例（图例挪到图外会改坐标区宽度）→ `fit_ylabels`（折行会加宽左边距，所以先于刻度；动了就 `tight_layout`）→ `fit_category_ticks`（动了就 `tight_layout`，让出旋转后的高度）→ 原来的「按类退字号」循环。循环里「刻度相碰」的判断对斜放 / 竖放的刻度改按行距量（`ticks_touch`），否则旋转后的外接框总是相交、整类刻度会被无谓地退到下限。这样旋转 / 折行靠版面解决、字号是最后一步，两者不打架；期刊字号下限在两处都不被突破。

**对脚本文本 / 钉值的影响**：生成脚本自己（公共模块之外）只在两处变——多条纵轴同单位有共同量名时 `YLABEL` 字面量不同；**排序图**脚本不再内联防重叠那段（行为由公共函数接手；转角与相碰判定不变，但字号公式改在最终布局上量，旋转的名字另有顶端净空与对齐，所以排序图的画面与改前不同，属预期改善）。4 个短名字这类放得下的比较图，脚本文本与改动前逐字相同。公共模块多了 `ticks_touch` / `fit_category_ticks` / `fit_ylabels` 三个函数并改了 `fit_fonts`，所以**每个**脚本 import 的公共模块文件名（内容寻址）都变了：`PINNED_RUNTIME_NAME` 与几处按文件名 / 源码钉死的用例随之更新，原因都是「公共模块多了一个函数」，图不变（视觉回归见 PR 说明：不相碰、放得下的图逐像素相同）。公共模块仍只用标准库与传进来的 `fig`，不 import Tavotto 的任何东西，脚本脱离 Tavotto 照常运行。

**没做**：G-049 说长类别名更宜横向条形——那是换图类（改判据与推荐），不在这次范围；类别名超过 30 个、或转 / 并 / 缩之后仍放不下时只做到字号下限，不省略、不隔一个标一个；横轴标题（`xlabel`）过长不在这次范围；比较类图的类别列至多 12 个水平，更多类别只有排序图能到 30 个。


## 修订（2026-12-02）：常数列不当横轴、少于 3 个点先说明（`ai_data_recipe.single_valued` / `MIN_POINTS`、`ai_data_figure.constant_columns`、`ai_data_propose.dropped_entry`）

**起因**：用真实科研文件做的一次评测里出了两类错图（下面都用合成表复现，不涉及任何真实文件）。① 一张分子动力学式的表 `timestep, atom_id, atom_type, charge, fx, fy, fz, force_magnitude`（`timestep` 整列同值），模型建议 `x = atom_id`；`atom_id` 因 `id_like` 不在横轴候选里，`picks.x` 被**静默忽略**，随后宽表首列 `wide_x = cols[0]` 不查是不是常数就被当了横轴，关系族（散点 / 散点加拟合线）又没有「横轴至少 2 个不同取值」的判据，画成一条竖线；只有大表退路 `_large_fallback_x` 排除常数列。② 整理结果只有 1 行时推荐散点 / ECDF，图上只有一个点：箱线 / 直方 / 拟合 / 趋势各有最少点数，散点、ECDF、单组点图、比较类没有；准则 G-068（少于 3 个点先建议文字 / 表格，用户仍要画就画并标数值）没有落成判据。维护者 2026-12-02 对两条建议回「这些都按建议做」。

**常数列不当横轴**（准则 G-018 / G-038）：
* **事实**：`DataSummary.constant`（`ai_data_figure.constant_columns`，大表在 `_scan_summary` 里用精确最小 / 最大与至多两个不同日期）——数值列（含夹着少量文字的）的有限数值格、或日期列的日期格**恰好 1 个不同取值**；缺失 / NaN / 文字格不算取值，一个有限取值都没有的列不算。不进 `to_dict`（对外响应逐字不变）；`stack_view` 转换后清空；不碰任何生成脚本用的运行时函数（`RUNTIME_FUNCTIONS` 没变）。
* **谓词只有一个**：`ai_data_recipe.single_valued(s, col)`。横轴候选 `xs` 与宽表首列 `wide_x`（`_resolve_roles_raw`）、关系图资格（`validate_recipe`）、大表退路 `_large_fallback_x`（原来的 `lo < hi` 换成它，日期列同理）都读它。宽表首列是常数时它仍不是 y 的系列（y 的挑法照旧只看 `wide_first`），只是不当横轴；于是首列常数的宽表自然落到比较 / 分布类备选，不报错。
* **关系图资格**：新稳定码 `x_single_valued`（归 `relationship` 族的 `rejects`）——横轴是 `single_valued` 的散点 / 散点加拟合线配方过不了 `validate_recipe`（结构事实，不需要行数据，大表也判）。趋势族不加新码：它的「不同横轴取值至少 `MIN_X_TREND`（3）个」（`trend_too_few_x`）已经覆盖 0 / 1 / 2 个，不重复报第二个码。判的是整张表这一列的取值；**不**按每个（分组, 分面）取最小——某组只有一个点的正常分组散点不在这条里，也不去判「x 有取值、但只落在 y 缺失的行上」这种更窄的情形。
* **点名的横轴没被采用要说明**：`picks.x`（`answers.x`，含模型 `finish(plot=…)` 的建议经 `suggested_answers` 换算进来的）是编号列（`id_like`，原因 `id_like`）或常数列（原因 `single_valued`）时，`default_candidates` 在 `dropped` 里加一项新码 `x_not_usable`（`Problem.detail` = `<原因>:<列名>`）；响应的 `dropped[]` 里这一项多带 `params: {column, why}`，别的条目仍只有 `reason_code`。只对 `picks.x` 点名记，话里按词点名（`hint`）不记（那样会让 `_large_fallback_x`「每条被拒原因都是大表限制」的前提多出一条）。`"none"` / `"unsure"` 不算点名。**让用户看得到**：前端把 `x_not_usable` 记在草稿里（`xNotes`），有备选时接在备选下面现有的「依据」那一行（`data-candidate-basis`）最后——「指定的横轴「{{column}}」未采用：编号列不能作为横轴。」/「…：该列只有一个取值。」（英文 `The requested x axis "{{column}}" was not used: an ID column cannot serve as the x axis.` / `…: the column holds a single value.`）；没有备选（`nothing`）时接在「没有可画的」原因那句话后面，同一处文字。不新增界面元素；列名是用户自己表里的，只显示在本机界面，不进遥测 / 日志。`errors:backend.x_not_usable` 仍登记（`REJECTIONS` 里的码必须有两种语言的文案，`test_error_codes` 看护）。

**少于 3 个点先说明**（G-068）：
* **口径**：`ai_data_recipe.MIN_POINTS = 3`。**主语是选中这张表的数据行数**（`row_count` / `len(rows)`：表头之后、去掉纯空行的行；合画是拼好那张表的总行数），整张表 `< 3` 行就不出备选。不看某一列去掉缺失后还剩几个（3 行里纵轴只有 1 个有效值不在这条判据里），不看分组数。门放在 `default_candidates` 里「列角色挑不出（`no_numeric_column` 等原因码）」之后、「要问选择题」之前：本来就画不了的表仍报原来的原因（否则「仍要画」是死路），只有一两行的表也不先被问一道题再被告知画不了。**已汇总的表让路**：每一行是一个汇总（均值 ± 误差，对照 / 处理两组各一行是最常见的图之一），背后是许多观测，不是「只有 N 个数据点」。表被 `_summarised_shape` 认定为已汇总形状（配得上的误差列、每个位置恰好一行）且至少 2 行时，这道门不拦，照常出带误差线的备选；`_summarised_shape` / `_one_row_per_cell` / 误差列校验 / `paired_error` 一个字没动，门只是在它成立时让路。其余仍拦：1 行的任何表（含 1 行汇总表：一组没有可比的第二组）、2 行的原始观测、2 行的排序表、2 行但误差列过不了 `_summarised_shape` 的表。
* **响应**：`{"kind": "nothing", "reasons": ["too_few_points"], "params": {"n": N}}`；新码 `too_few_points` 进 `NOTHING_REASONS`（前端文案 `ai:dataFigureV2.reason.too_few_points`）。
* **仍要画**：闭集回答 `answers.few_points == "draw"`（`parse_answers` 只认 `draw`，别的值丢弃）→ `confirmed_from` 放进 `picks` → 只放开「少于 3 行」这一条，别的判据一个不放宽（拟合线每组 ≥ 6、箱线每组 ≥ 5、直方图 / 密度每组 ≥ 10、趋势 ≥ 3 个不同横轴……）；不算接管列角色（不进 `_user_took_over`，与 `purpose` / `error` 同理），进幂等键。响应多一项 `few_points: {"n": N}`，备选的 `facts.rows` / `drawn` 是真实点数。1 行的表加上 A 之后每个数值列都是常数，没有横轴可用，备选只会是单列的分布类（如 ECDF）；2 行的表照常能出散点。
* **前端（最小接线）**：`nothing` 且原因码是 `too_few_points` 时，数据页现有的「没有可画的」位置显示「该表只有 {{n}} 个数据点，不足以绘图。」，同一行里一个行内文字按钮「仍然绘图」（英文 `Draw anyway`；与大文件读表那行的「取消」同一种行内文字按钮，没有底色块 / 图标 / 横幅）；点了带 `answers.few_points = "draw"` 与 `understand: false`（不为这样的表多发一次「读懂数据」的模型出站）重出候选。N 取自响应的 `params.n`，随草稿一起记住（`nothingN`）；批量各画一张里这一句同样用 N。

**评审后补两处**：① 点名的横轴被拒的说明由 `ai_data_propose` 这一层统一判（`ai_data_recipe.x_rejection`，在自动补默认答案的几轮之前记下 `answers.x` 点名的是什么），出备选 / 出题（`kind: "ask"` 的响应也带 `dropped`）/ `nothing` 都挂上，规则那一轮自己发现的同一条在 propose 层去重，只出现一次；懒模式不出题，所以前端看到的是备选下面「依据」那一行或 `nothing` 那句话。非懒模式的第二次请求里 `answers.x` 已被用户的回答覆盖，说明只在第一次（出题）的响应里。② 常数判定以**套用用户已确认的文字格规则之后实际会画的值**为准：`DataSummary.constant` 只记纯数值 / 日期列（夹着文字格的列不表态），`constant_with_cells` 对带规则的 mixed 列按 `apply_cells` 之后的值现算（`extract` 可能让原始值只有一个的列有两个取值，`skip` 可能让它只剩一个）；`default_candidates` 与 `validate_recipe` 都先过它；大表没有行数据，带规则的 mixed 列一律不算常数（保守）。

**对应准则**：G-018（折线 / 关系只用于有序、有变化的横轴）、G-038（横轴要能区分各个点）、G-068（少于 3 个点先建议文字 / 表格，仍要画就画并标数值）。

**对推荐考卷的影响**（`scripts/dev/data_figure_bench.py --suite recommend --arm rules`，41 条）：改前后输出逐行相同，第一名命中 30/41 → 30/41，任一备选命中、违规推荐 / 出现数都不变；`recommend_cases.json` / `roles_cases.json` 的答案、各类最少点数阈值一个字没改。新增用例：`tests/test_ai_data_x_constant.py`、`tests/test_ai_data_few_points.py`、前端 `web/src/components/datastudio/dataFewPoints.test.tsx`。

**没做**：趋势图的新码（已有 `trend_too_few_x`）；「横轴只落在 y 缺失的行上」的细判；按「去掉缺失后实际能画的点」算点数（口径是整表行数，见上）；行内按钮的真页面截图 / 真机评审（交维护者看）。
**补充（2026-12-04，Codex 在 #2526 合入后指出）：按真画出来的点再判一次。** 整列判据漏掉一种情形：横轴列整表有好几个取值，但别的取值所在的行纵轴都缺失，横纵配对后画出来的点仍全落在同一个横坐标上。`_value_problems` 对关系图按「横轴与纵轴同一行都是有限数值」的行再数一次不同的横坐标（多条纵轴把各条的点并起来），只有 1 个就同样报 `x_single_valued`；整列就是常数的不重复报。只收紧。边界：这一步要行数据，大表（只有扫描摘要）仍只按整列判；被拦之后这张表若没有别的可画备选，如实给出「画不出」与原因，不改去猜别的横轴。用例 `tests/test_ai_data_x_drawn_points.py`。


## 修订（2026-12-03）：分组水平很多时按子集画，用户可选（`ai_data_figure.many_levels` / `level_stats` / `apply_group_keep`、`FigureRecipe.keep_column` / `keep_levels`、`answers.group_keep`、响应 `group_levels`）

**起因**：一张合成的长表（`step, species, molecule_count`：100 步 × 17 个物种，每个物种一条随步数变化的曲线）被点名按 `species` 分组时，`ai_data_figure.MAX_GROUP_LEVELS`（12）让这一列连水平名都没记住，`suggested_answers` 把分组静默丢掉，17 个物种混成一条带状图，响应里没有任何说明；9–12 个水平的分组列则被 `group_limit_exceeded`（颜色上限 8）剔掉趋势 / 关系 / ECDF，只剩把它当类别横轴的比较图，说明里不指出是哪一列、几个水平。违反的准则：G-021（颜色约 8 种）、G-055（没画的要说清）、G-029。

**维护者的要求与已批的缺省**（2026-12-02）：「物种太多，理应要能够选择具体分析哪些物种，而不能全部丢弃」；分两步——① 分组被丢时明确说明；② 仍按该列分组，**默认画峰值最大的前 8 个**，界面写明「共 N 个，显示峰值最高的 8 个」并提供可多选的一行（控件在后续的前端 PR）。两个 `MAX_GROUP_LEVELS` 的数值不改：8 仍是**一张图上同时出现的分组数**上限；12 那个只是「规则自己认分组列」的界线。

**口径**
1. 被点名才启用。`DataSummary.many`（`many_levels`，唯一实现）：文字列、没有 NaN、13–200 个水平（`MAX_MANY_LEVELS`）、平均每个水平至少 2 行（物种 / 菌株 / 样品名有重复；样品编号 / 文件名每个水平一行 → 不算）。「点名」= `answers.group` 或整理建议的 `group`；规则自己默认选分组时仍只看 `groups`（≤ 12 个水平）且受 8 的上限，**规则永远不主动拿 > 8 个水平的列分组**。9–12 个水平的分组列被点名且水平数 > 8 时走同一机制；没点名与改动前逐字相同（仍是 `group_limit_exceeded`，`dropped[]` 多带 `params`）。
2. 峰值（`adf.level_stats`，父进程里唯一的一处）：该水平在 y（多个 y 取第一条）上的最大**有限**数值；排序 峰值降序 → 行数降序 → 水平名 `casefold` → 原样字符串；全是负数就比最大值；没有任何有限值的水平 `peak = null`、排最后、不进缺省选中。缺省选中 `min(8, 有峰值且名字合格的水平数)`（名字合格 = 1–40 个字符、无控制字符，`keep_name_ok`：水平名要写进配方、脚本字面量与 4096 字符上限的来源注释）。选中的水平按缺省顺序进配方，不按点选顺序（颜色与图例因此可复现）。
3. 不能按分组也不能按子集画的点名列，响应如实说明（`group_levels.status = "rejected"`）：`too_many_levels`（> 200）、`one_row_per_level`（平均不足 2 行）、`large_table`、`merged_tables`、`no_values`。

**入参与配方**：`answers.group_keep: [水平名…]`（1–8 个、互不相同；形状错、列不是「水平很多的分组列」、水平不在列里 → `propose_input_invalid`，`params.key = "group_keep"`，不带水平名）；`group_keep` 不算接管列角色，进幂等键。`FigureRecipe.keep_column` + `keep_levels`（成对；`validate_recipe` 的 `keep_problems`：新码 `group_keep_invalid`，`detail` 是闭集 `pair` / `exclusive` / `not_a_group` / `role` / `count` / `duplicate` / `name` / `unknown_level`；大表走既有的 `mark_not_allowed`）。该列在配方里做 `group` 或比较类的 `x` 都按子集画。校验里分组列的水平数换成保留的个数（`subset_view`），取值规则只看保留的行。

**同源对**：读表后的一步行过滤只有一份实现，运行时函数 `adf.apply_group_keep`（进公共模块；脚本读表后调用，`recipe_mod.with_cells_applied` 的最后一步——校验、期望指纹、拟合报告、依据——都经它；`levels_kept` 同步裁 `row_numbers` / `row_sources`）。脚本里是显式的 `KEEP_COLUMN = '…'` / `KEEP = [...]` 字面量（可读、可自己改，脚本仍可脱离 Tavotto 独立运行）。公共模块多了一个函数，文件名哈希换了（`PINNED_RUNTIME_NAME` 同步）；分组 ≤ 8 个水平的响应与脚本文本除这个模块名之外逐字不变。

**没画的行**：`unplotted_rows` 吃**未过滤**的表，未被选中的水平的行逐行记 `group_not_selected`（分组格为空的行仍记 `group_empty`；该原因优先于横轴 / 纵轴的问题，因为这一行不管别的格怎样都不画）。`unplotted_unmet`（`goal.rows_plotted`）不计它（已如实说明的选择，不让任务变成「部分完成」，与 `y_missing` 同待遇）；`facts.skipped_unselected` 只在有子集时出现。

**响应**：顶层 `group_levels`（候选与 `nothing` 都有，仅当分组列水平数 > 8 或被点名却被拒时才有）——`column`、`status`、`mode`（`default` / `chosen`）、`total`、`shown`、`max_shown`、`truncated`、`keep`、`levels[{name, rows, peak, selectable}]`（全部水平，按缺省顺序）、`basis{code, params}`（`group_subset_peak` / `group_subset_chosen`，或 `group_levels_<原因>`；文案在 `ai:dataFigureV2.groupLevels.*`）；每张用到子集的备选 `items[].values.group_keep`。`dropped[]` 里的 `group_limit_exceeded` 多带 `params {column, levels, max}`。`roles.options.group` 列出「水平很多的分组列」，右栏才选得到它。

**图里不写字**（接 2026-11-17 修订）：「共 N 个，显示峰值最高的 8 个」是 `basis` 码 + 参数，由界面写在图下（右栏 / 图的说明区），不画进图本身；这一句是**画了什么**的说明，不是「画完提示少画了几行」。

**隐私**：水平名是用户的数据，只在本机响应与候选会话内存里；日志、遥测、任务历史库一律不写（`tests/test_ai_data_group_subset.py` 埋哨兵水平名并走完提交核对）。「读懂数据」外发的摘要一个字不变：`many` 不进 `to_dict`、不进提示，水平清单由 `level_stats` 在 `default_candidates` 里另算，与那「每列最多 20 条文字样本」不是同一个数据来源；测试用假传输比对有 / 无该事实的请求体逐字相同。

**未做**：前端控件（后续 PR）；大表的子集（要在 `_scan_summary` 为候选分组列收集水平与峰值、`reduce_file` 支持行过滤并与概览对账，另立一对同源）；规则 / 模型自己默认选 > 8 个水平的列分组（`ai_data_roles` 判 `group` 的列仍只收 ≤ 12 个水平的）；合画。规则臂 bench（`--suite recommend --arm rules`）改前改后逐行相同。


## 修订（2026-12-04）：图例把绘图区挤扁时换到图的右侧（`ai_data_template.relieve_legend` / `plot_share`，`build_legend` / `place_legends`）

**起因**（真实文件评测里三张趋势图；下面用合成表复现，不涉及任何真实文件）：趋势图按「阶段」分了 6 组颜色、又有 3 条纵轴按线型区分时，图例共 9 行。`place_legends` 图内放不下就挪到坐标区**正上方**，`build_legend(outside=True)` 的列数只受「宽度不超过坐标区」约束、不看高度，画布高度又是固定的（单图 80 mm 宽、`ratio_single`），`tight_layout` 为那 9 行让出地方后，坐标区只剩画布高度的约 12%（合成同形状：名字短时 38%、名字长时 12%）；`fit_ylabels` 随后按「标题不比坐标区高 5%」把纵轴标题字退到 6 pt 下限（名字长的合成图实测 6.0 pt），伸出画布时代码还允许继续退到 3 pt。`fit_fonts(fig)`（没有期刊字号范围时 `floor=None`）里的 `crowded` 是 `floor` 给了才跑，对「图外图例太高」从来没有动作。数值是用合成语料量的：不挪图例时，坐标区占画布高度 74%（无图例）、58%（3 条图例）、51%（6 条）、46%（8 条分组比较）、44%（7 条）——这些都「放得下」。

**规则**（只对图例已被挪到图外的坐标区；放得下的一个像素不变）：
1. `plot_share(fig, ax)`：照现有摆法 `tight_layout` 之后量绘图区占画布的比例——高度占画布高度的比例，与（每个坐标区的）宽度占「画布宽度 / 坐标区个数」的比例取小；量完把子图边距还原，所以这一问本身不改图。
2. 不到 `least = 0.40` 才换摆法（`relieve_legend`）。0.40 是实测定的：上面「放得下」的最低一档是 44%，被挤扁的是 12% 与 38%（后者 9 行图例、绘图区只有约 0.9 英寸高，纵横比 2.7∶1，不算放得下）；取 0.40 让已有的放得下的图不动、被挤扁的图都动。
3. 换法：图例挪到**最右边那个坐标区的右侧**、顶端对齐（多个子图时随最右一格走，不压在别的子图上），一列；图例比坐标区高才加列。**画布加宽一个图例的宽度**，坐标区的大小与没有图例时相同（单图由 `tight_layout` 把图例算进去）。
4. 最后才缩字号：图例本身宽过原画布宽度的六成（名字很长）时，图例字号一次 0.5 pt 往下退，不低于 max(期刊字号下限, 6 pt)。纵轴标题的字号不因图例改变：坐标区回到正常高度之后，`fit_ylabels` 看到的是放得下的标题，一个字不动。
5. `fit_fonts` 里「图外图例太高 / 太宽」那条只对仍在上方的图例判（右侧的图例不受坐标区高 / 宽的限制，只要不出画布）。

**没做**：① 颜色与线型两组各占一行块的「分组横排」——**没有实现、也没有实测**：按行数估算，评测形状（6 色 + 3 线型）分组后仍有约 6 行、坐标区约 30%，到不了下限，所以直接换到右侧；若要补这一档需另做并重测；② 画布宽度上限——期刊栏宽下加宽画布会超过栏宽，这是维护者要的取舍（任务里写的「加宽画布或收窄坐标区」二选一；收窄坐标区在评测形状下只剩约 1 英寸宽，更差），超出栏宽的图在版面里仍可缩放；③ 分面小图的标题与图外图例相叠（图例在第一格正上方、与第一格标题同一高度）是既有问题、本次不动，换到右侧后不再出现；④ 多个图例（颜色一个、线型一个）拆成两个 Legend 对象。

**对图的影响**（逐像素，matplotlib 3.11 同一台机器，前后各跑一遍）：评测里能出图的 27 张（`runs/*/out.csv` + 已存建议，不调模型；另 4 个样本本来就是「画不出」）：25 张逐像素相同，变的是 #3（绘图区 12% → 74% 画布高）、#11（32% → 74%）；#28（5 条图例排 3 行）实测绘图区 51%，高于下限，**没有改**。合成语料（趋势 / 分组比较 × 0–8 组 × 1–3 条纵轴 × 分面 × 长名字，61 张）：49 张相同，12 张变——全是图例挪到图外且绘图区不到 40% 的那几类。图里没有新增任何文字。matplotlib 3.8.4（worker 声明的下限，Python 3.12）上用最终代码把同一批 61 张图前后各跑一遍：53 张相同、8 张变（与 3.11 上变的是同一类），改后全部绘图区 ≥ 40%、图例都在画布内（像素与 3.11 不同是字体度量，与本次无关）。公共模块没有用 3.9 以后才有的 API（`Legend.legend_handles` 有旧名回退，其余是 `set_size_inches` / `tight_layout` / `subplotpars`）。公共模块多了 `plot_share` / `relieve_legend`、`build_legend` 多一个 `ncol`、`place_legends` 多收一个 `floor`，文件名哈希换了（`PINNED_RUNTIME_NAME` 同步）。看护 `tests/test_ai_data_legend_room.py`（合成表真渲染；反证把 `relieve_legend` 打成空操作后「不挤扁」两条变红）。

**边界（画布宽度，2026-12-04 第二版）**：宽度信息出处——模板样式 `ai_data_template.style_from_profile`（`widths_mm.single` / `.double`，只写栏位的期刊取 `profiles.derive_page_columns` 里最窄 / 最宽一档；图宽在 `_figsize`：单图用单栏、多个子图用双栏）。`propose` 带 `spec`（前端按画布绑定解析出的期刊规范）时样式来自它，不带是内置默认规范。**规则**：
* 不带 `spec`（内置默认）：不设上限，行为同第一版（图例换到右侧、画布加宽一个图例宽度）；脚本文本与图逐像素不变。
* 带 `spec` 且规范**写了图宽**：`style["max_width_mm"]` = 规范写了的图宽里最大的一档（有双栏取双栏；只写了一档就取这一档），脚本的收尾调用多一个 `max_width=`（英寸）。`relieve_legend` 把画布加宽后的总宽度夹在上限内：在上限内尽量加宽，剩下的由坐标区让出；让出之后 `plot_share` 仍不到 0.40（坐标区高度 / 宽度占比，与换摆法的触发同一个下限，依据是上面实测的「放得下」最低一档 44%、被挤扁的 38% 以下）或图例伸出画布，就退回「图例在上方」，再把图例字号一次 0.5 pt 往下退到 `plot_share` 够为止，不低于 max(期刊字号下限, 6 pt)。所以带写了图宽的规范的图永远不超过规范允许的最大图宽。
* 带 `spec` 但规范一个图宽都没写（期刊中性底）：没有可守的上限，与不带时相同。
* 看护：`tests/test_ai_data_legend_room.py` 里带窄栏宽规范（单栏 60 / 双栏 90 mm、字号 6–8 pt）的合成表真渲染——画布 ≤ 上限、图例在画布内且不压数据、字号 ≥ 6；宽规范（89 / 183 mm）；上限只比原画布宽一点时退回上方；不带规范的对照；反证去掉 `max_width` 后画布超出上限。不带规范的逐像素对比（评测 27 张、合成语料 61 张）与第一版完全相同。
* 仍不严格守栏宽的情形：规范没写图宽（见上）；图例退到上方、字号退到下限后坐标区仍被挤的图（只退字号，不再动版面）。

**补记（2026-12-24）：图例比坐标区还宽，也换摆法。** 名字很长时一列也比坐标区宽，`build_legend` 只能让它伸出去；第一次量坐标区仍占画布四成以上，`relieve_legend` 就不动，图例被画布裁掉。更糟的是图例左对齐在坐标区上，每排一次版坐标区就为它再让出一截，后面斜放类别名又要排几次，坐标区缩成一条。`plot_share` 现在对「在上方且比坐标区宽」的图例直接返回 0，其余规则不变（右侧、加宽画布、有上限时退字号）。几列并排的比较图由脚本先把图例摆到上方，`place_legends` 原来看它不压数据就跳过，现在这种图例比坐标区宽时也进同一步。逐像素比过公开考卷开发题的 81 张候选图：80 张相同，变的 PX-63 原来有一条图例被裁掉。公共模块哈希换了。看护在 `tests/test_ai_data_legend_room.py`（`test_long_names_*`）。

**没做（补记）**：模型没给 `group` 时规则自己补分组（`_resolve_roles_raw` 第 2 步 + `default_candidates` 的 `gx`）本次没改，留给维护者定。

**交维护者定**：阈值 `least` 取 0.40；评测里 #28（4 阶段 × 2 纵轴，图例 5 条排 3 行、绘图区实测 51%）不在其内，仍在上方——嫌图例大要把阈值提到 0.55，会让这一类图也改到右侧并加宽画布。


## 修订（2026-12-04）：建议的横轴是文字列时只当类别横轴；分组各取值单位不同时先请用户选（`ai_data_recipe.x_text_pick` / `_resolve_roles_raw`、`ai_data_propose.suggested_answers`、`ai_data_figure.mixed_units`）

**起因**（真实文件评测里的三张图；下面用合成表复现，不涉及任何真实文件）。① 模型的画法建议里 `x` 是文字列、却标了 `x_kind: "measure"`。`suggested_answers` 对文字 `x` 的换算（ADR 0215 修订 2026-11-28）是 `x: "none"` + 把它换成 `group`：文字列取值很多（不在 `groups`、在 `many`）时这一步直接静默丢掉 x；文字 x 与另给的分组列并存时，分组列顶替成比较的横轴、文字 x 退成颜色。两种情形里规则都再去挑一个数值列当横轴——合成的参数长表（文字列 A、取值 16 个的文字列 B、24 个水平的分组列、整数列 `slot`、数值列）按建议 `x = B, group = 分组列` 出的推荐是 `line_points`、横轴 `slot`（编号样的整数列）并连线，没人要求；改后是「画不出」（B 当不了类别轴）；`x = kind`（4 个水平）+ 同一分组列则出 `points_mean`，横轴 `kind`、颜色 = 分组列（改前分组列顶替成横轴）。② 同一类长表分组列有几十到上百个水平（单位不同的各种参数），#2547 的「按峰值最高的 8 个画」把量纲各异的几个参数混在一张图里。

**① 文字横轴**（准则 G-018：文字列不可能是测量值，只可能是类别）：
* `ai_data_recipe.x_text_pick(s, pick)`：点名的 `picks.x` 是表里的列、不是日期、也不是数值样（`numeric_like`）的——文字（含文字占多数的混合列）。`suggested_answers` 与 `_resolve_roles_raw` 共用这一处。`x_kind` 对它不生效（`x_measure` 本来只收数值列）。
* `suggested_answers`：文字 x **原样**写进 `x`（不再 `none` + 换分组）。
* `_resolve_roles_raw`：点名的是文字横轴时不再挑数值 / 日期当横轴（`x_ord` 为空，趋势 / 关系类不出）。结果按情形：
  * 列在 `groups` 里（≤ 12 个水平、不像编号）→ 比较类图，该列做类别横轴；点名了别的分组列（且它在表里能当分组）→ 它做颜色分组（`cats = [x, 分组]`），没点名分组时规则自己的补法不变（恰好再有一个分组列时它当颜色分组），点名 `none` 就没有；
  * 列不在 `groups` 里（取值多于 12 个、或名字像编号，或是「每行一个名字」的标签列）→ 先不挑别的横轴，出完备选后看：有备选用到它（排序图 / 已汇总的表用标签列当类别轴，与改前相同）就照出；**没有任何备选用到它** → `kind: "nothing"`，`reasons: ["x_not_categorical"]`（新稳定码，进 `NOTHING_REASONS`），响应仍带 `roles`（横轴一栏「不要横轴」，下拉照常给）。不另挑横轴、不连线。右栏能走出这个状态：改选「不要横轴」（`x: none`）或另一列——用户显式给的 `answers.x` 优先于建议；只改分组则建议的文字横轴仍在、仍是画不出。
  * 数值 / 日期横轴 + `measure`（对照）一个字不变。
* 工具说明（`prepare_tools.py` 的 `finish.plot`）补一句：`x_kind` 只对数值 / 日期的 `x` 有意义，`x` 是文字列时不要填（文字列当类别画，不会是测量值）。提示词包的哈希 / 钉值随之更新。
* 对准则：G-018（折线只用于有序横轴）。看护 `tests/test_ai_data_text_x.py`；反证把 `x_text_pick` 打成恒 None 后「画不出」那条变红（编号列折线回来）。

**② 分组各取值单位不同**：
* **判据**（`ai_data_figure.mixed_units`，只在水平很多的分组列被点名、用户还没点选水平时判）：表里有一列**名字明说是单位**（`unit` / `units` / `uom` / `单位` / `计量单位`，`UNIT_COLUMN_NAMES`，整词、去两端下划线、`casefold`），而缺省要画的那几个水平（前 8 个）的行（纵轴有有限数值的）上写着**至少两种不同的非空单位**。单位格是空的不算（没写就不知道，不猜）。
* **为什么只有这一条**（用评测里存下的整理结果算过，8 个缺省水平）：

| 表（形状） | 水平数 | 单位列 | 缺省 8 个里的非空单位 | 8 个的中位数量级比 | 触发 |
|---|---|---|---|---|---|
| 力场参数长表 A（有 `unit` 列） | 89 | 有 | `kcal/mol`、`degree`、（空） | 297 | 是（去掉建议里的文字 x 后重放：`nothing` + `group_units_differ`） |
| 力场参数长表 B（有 `description`，无单位列） | 104 | 无 | — | 4.8 | 否 |
| 力场参数长表 C（有 `source_note`，无单位列） | 97 | 无 | — | 7.8 | 否 |
| 步 × 物种的计数长表（#2547 的对象） | 17 | 无 | — | 44.5 | 否 |
| `recommend_cases.json` 41 条 | 都不进「水平很多的分组列」这条路（规则从不拿 > 8 个水平的列分组） | — | — | — | 否（bench 逐行相同） |

  量级比（中位数绝对值的最大 / 最小）**不能**当判据：物种计数表的 8 个缺省水平就有 44.5 倍，同一种单位下的差异本来就大；而真正量纲各异的表 B、C 缺省 8 个只差 5–8 倍（离群的 1e4 在表 A 里，不在表 B / C 的前 8 个里）。阈值卡在 44.5 与 297 之间没有依据，也会随物种丰度翻车。「每个水平行数少且横轴不共享」同样量不准：物种表每个水平 100 行，但别的重复测量表每水平也只有十来行。表 B、C 没有任何表内证据能说明各水平量纲不同，所以**不判**（误触发风险高于收益）；只对有单位列的表收紧。
* **触发后的行为**（只收紧、不猜）：不默认画「峰值最高的 8 个」；响应 `kind: "nothing"`，`reasons: ["group_units_differ"]`（新稳定码，进 `NOTHING_REASONS`），`group_levels.mode == "unselected"`（`status` 仍是 `subset`，`keep` 为空、全部水平照列，`basis.code == "group_subset_unselected"`），并带 `roles`。用户在右栏的「显示」多选里选定若干个（`answers.group_keep`）后照常画（`mode == "chosen"`，不再拦——用户点名的水平，混不混单位是他的决定）。没有触发的（同单位、没有单位列、单位只写了一种）与 #2547 逐项相同。
* **前端**：只加词条与类型（`KNOWN_NOTHING_REASONS`、`GroupBasisCode`、`mode` 联合类型），没有新的界面元素。前端用例 `web/src/components/datastudio/groupUnselected.test.tsx` 验了：`nothing` 状态下右栏「显示」多选行照常出现（「已选 0 / 共 N」）、选定后请求带 `group` 与 `group_keep`；`x_not_categorical` 时「横轴」下拉仍在、改选后请求带 `x`。产品代码不用改。
* 看护 `tests/test_ai_data_mixed_units.py`（量纲各异触发、同量纲多物种不触发、没有单位列不触发、用户选定后照常画、只判缺省水平；反证把 `mixed_units` 打成恒 False 后第一条变红）。

**新文案（建议稿，待维护者批准，书面语一句话）**：
* `ai:dataFigureV2.reason.x_not_categorical`：「所选横轴的取值过多或形似编号，无法作为类别横轴，未能出图。」/ `The selected x axis has too many distinct values, or looks like an ID, to serve as a category axis, so no figure was drawn.`
* `ai:dataFigureV2.reason.group_units_differ`：「各取值的单位不一致，不宜画在同一张图里，请先在右侧选择要显示的取值。」/ `The values use different units and should not share one figure. Choose which ones to show in the right panel first.`
* `ai:dataFigureV2.groupLevels.group_subset_unselected`：「共 {{total}} 个，请选择要显示的取值。」/ `{{total}} in total; choose which ones to show.`

**评测里三张表的结果**（用存下的整理结果离线重放，不调模型）：#12（文字 x `origin` + 分组 `role`）改后横轴 `origin`、颜色 `role`（改前两者互换）；#8（文字 x `interaction` 有 192 个水平）与 #21（文字 x `atom_types` 取值很多）改后是「画不出」`x_not_categorical`，**不再出编号列折线 / 参数混画**；#21 去掉文字 x 后触发 `group_units_differ`；**#8 与 #32 的「各参数量纲不同」没有表内证据（没有单位列），本次没有处理**，仍默认画峰值最高的 8 个——要处理需要更强的判据，见上。

**对 ADR 0215 修订 2026-11-28 的修改**：那条写的「文字的 x → `x: "none"` + `group: <列>`」换成「文字的 x → `x` 原样（类别横轴）」；`suggested_answers` 的两处旧断言（`tests/test_ai_data_prepare_x_kind.py`、`tests/test_ai_data_prepare_figure.py`）随之更新，是有意的行为变化。

**没做**：模型没给 `group` 时规则自己补分组（`_resolve_roles_raw` 第 2 步 + `default_candidates` 的 `gx`；#3 的图例问题与它有关）本次不改，留给维护者定；按数量级判；按「各水平行数少 / 横轴不共享」判；按「分组列嵌套在另一个类别列里」判（样品嵌套在处理里的表会误触发）；文字 x 取值太多时改成「放宽到更多水平」（比较类图的类别上限不动）；对大表 / 合画（本来就没有子集）。规则臂 bench（`--suite recommend --arm rules`）改前改后逐行相同。

## 修订（2026-12-04）：点很多的折线图不画一串圆点、线细一档（`ai_data_template.dots_apart`，趋势图渲染 `_trend_layer_lines`）

**起因**（维护者看到真实文件评测里的两张图：「画出来的图也太怪了」；下面用合成表复现，不涉及任何真实文件）：推荐图「点 + 折线」（`line_points`；同样的写法还有 `line_units` / `line_band` / `line_err`）每个点画一个圆点（`scatter(s=9)`，直径 3 pt）、线用样式里最粗一档（默认 1.5 pt）。单栏图（80 mm）的坐标区约 176 pt 宽，一条序列 576 个点时相邻点只隔 0.3 pt，圆点叠成 3 pt 宽的色带、线又 1.5 pt，三条序列看起来像三条粗色带；195 万行抽样成约 7 600 个点的噪声表则整块涂满。

**规则**（只改画法；只对**同图既有「点」层又有「线 / 阶梯」层**的趋势图）：
1. `dots_apart(xs, ax)`：这一条序列（一个分面、一个分组、一个 y 列）的**不同横轴位置数** × 圆点直径 3 pt ≤ 坐标区的物理宽度（图宽 × 子图占比，pt）时返回真。物理依据：相邻位置间距（= 宽度 ÷ 位置数）小于圆点直径时圆点开始相互重叠；3 pt 是 `s=9` 的直径，不是拍的数。宽度在画这一层的那一刻取 `ax.get_position().width × figure.get_figwidth() × 72`（即 `tight_layout` 之前的默认子图边距 0.775——比最终的略窄，所以判得略早，只会偏向「不画圆点」）。
2. 常数：单栏 80 mm 单图 → 宽度 175.7 pt → **58 个不同位置**以内画圆点（30 点的对照图不变）；3 个分面（双栏 150 mm）每格约 97 pt → 32 个以内。同一位置上的重复测量（均值线 + 带那一档，上下错开）不横向挤占，所以数的是不同位置而不是行数；缺失值不算（`finite_pairs` 先去掉）；大表数的是缩减之后真正画出的点。
3. 判为「密」时：散点集合**仍然画**，只是 `visible=False`；折线的线宽从最粗一档退到预设里的第二档（默认 0.75 pt，期刊规范只给一档时就是那一档）。
4. 只分一档、不做「先缩小再取消」：圆点直径 3 pt 只比 1.5 pt 的线宽大一倍，缩到比线宽还小的圆点藏在线下面看不见，多一档只是在 58→120 个点之间换一种拥挤。

**为什么藏而不删**（对应「画法不是数据」）：数据核对（`expected_fingerprints` / manifest 指纹）读的是散点集合的 `offsets`，不看可见与否；若把 `scatter` 整个省掉，期望指纹里的 `points` 项在图上找不到，核对会变成不一致。配方（图元闭集、`MARK_RULES`、`validate_recipe`）与所有校验（`_summarised_shape`、`_one_row_per_cell`、误差列、`paired_error`）一个字没动；`recommend_cases.json` / `roles_cases.json` 不动。图里不可见的散点在编辑器里仍是一个散点集合，用户可以把「显示」打开。

**线宽的结论**：线宽**不是**纯粹由标记叠出来的错觉。去掉圆点后（线仍 1.5 pt）576 点 × 3 条的图仍然偏粗——1.5 pt 的线每个像素里走几十个点，抖动叠成带；把线退到 0.75 pt 后三条线分得开、起伏可读（合成图前后对比见 PR 说明）。所以密时线细一档；稀疏时（不满足 `dots_apart`）线宽与改前相同。线宽只取自样式预设（`line_widths_pt`），不出现预设以外的值，不触发 `line-width-off-preset`。

**没做**：① 整块噪声（7 600 个点、相邻点剧烈跳变）的平滑 / 带状 / 密度替代——本次只到「不画圆点、细线」，改后仍是一整块实心色块，**这类数据用折线画本身就不合适**；下一步建议见下。② 点少于阈值但线很粗时不动。③ 候选标题与说明（「点 + 折线」）不改：标题只由候选码 `line_points` 决定（`ai:dataFigureV2.candidate.line_points.title`），没有「只有折线」的标题码；密到不画圆点的图名字仍叫「点 + 折线」略名不副实——两个选项：沿用（零改动，缺点是名实小有出入；评审人会看到图上没有点）/ 新增「折线」类标题码（要新增界面文案并按 `title_code` 区分，需要维护者批准文案，还要让候选码随点数变化，而点数在出候选时就已知，改动面是 `ai_data_recipe` + 前端词条 + 评测基线）。④ 横轴位置不均匀（簇状）时按「总宽 ÷ 位置数」估计的间距偏乐观；只会让个别簇内圆点仍相互叠住，不会影响数据。⑤ 对数横轴上间距更不均匀，同样不处理。

**下一步建议（整块噪声，只建议不实现）**：点数超过「一个像素一个点」时（不同位置数 > 坐标区像素宽）按横轴分箱，每箱画 min–max 包络带（淡色）加箱内中位数线（或均值线）——「点 + 折线」之外加一个「均值线 + 范围带」候选（已有 `line_band` 的 `band` 图元，缩减那一遍也已按箱记 min / max / 极值点，数据其实现成），并在推荐里把它排在「点 + 折线」之前；对应的数据核对只能核中心线（`band` 本来不可核）。

**看护**：`tests/test_ai_data_dense_line.py`（疏 / 密 / 阈值边界、各分组各 y 列各自判、重复位置不挤占、分面更窄更早藏、大表抽样路径、指纹核对前后一致、生成脚本在 matplotlib 3.8 的 API 范围内（脚本与公共模块的 AST）；反证：判断打成恒真 / 恒假后两类断言各自变红，把隐藏换成不画后指纹核对变红）。公共模块名随之更新（`tests/test_ai_data_encodings.py::PINNED_RUNTIME_NAME`）。


## 修订（2026-12-04）：点名了文字横轴时，「列当分组」路径不再把它悄悄丢掉（`ai_data_recipe._stack_roles`）

**起因**（合成表复现，不涉及真实文件）：上一条修订让点名的文字横轴只当类别横轴（`x_text_pick`），但 `_resolve_roles` 在进入 `_resolve_roles_raw` 之前先试 `_stack_roles`（`picks.y` 点名了表里**全部**数值列、没有有序横轴可剩时，把这几列当分组——「几列各自的分布」）。它在 `x_text_pick` 之前返回，所以 71 行（每行一个名字）× 3 个数值列、`x` = 名字列、`y` = 三列时，文字横轴被丢掉，推荐成了 `points_mean` / `box_points` / `ecdf_groups` / `bar_error`，`x` 为空、`stack` 为三列——与「文字横轴当不了类别轴就如实说画不出」相反。

**修法（只收紧）**：`_stack_roles` 开头加一道闸门——`x_text_pick(s, picks.x)` 非空（点名的横轴是文字列）就返回 None，交给 `_resolve_roles_raw` 照上一条修订的规则处理：
* 名字列在 `groups` 里（≤ 12 个水平、有重复）：本来就不进 `_stack_roles`（有文字分组列），改前改后相同；
* 每行一个名字、≤ 30 个：名字是排序图的类别轴；多列纵轴没有有序横轴时当没给（`_resolve_roles` 既有规则，分布 / 比较类只画一列），回到规则结果 = 最后一个数值列的排序点图 / 柱图，横轴是点名的名字列（响应里 `roles.y` 如实只报那一列）；
* 每行一个名字、> 30 个：`nothing` + `x_not_categorical`（沿用现有原因码，不新增码、不新增文案）。

没点横轴（或 `none` / 数值列）时 `_stack_roles` 一个字不变：真正的「几列各自的分布」仍照旧。`recommend_cases.json` / `roles_cases.json` 逐条不变。

看护 `tests/test_ai_data_text_x_stack.py`；反证去掉闸门那一行，71 行 / 12 行两条与闸门对照一条变红。

**没做**：多列纵轴 + 文字横轴画成「同一行多个颜色点」的排序点图（另行立项，见「横向排序点图」方案）；上面「多列纵轴当没给」那一步对文字横轴也成立，是既有行为，本次不改。

## 修订（2026-12-05）：名字多于 30 个的「每个名字一个值」画成横向排序点图（`ai_data_recipe._rank_wide` / `ranking_dots`、`FigureRecipe.orient`、`ai_data_figure.label_levels` / `serial_like`、`ai_data_template.fit_rank_rows`）

**起因**：上一条修订（点名了文字横轴时「列当分组」路径不再丢掉它）之后，「每行一个名字、名字多于 30 个、只有一个数值列」（97 个力场参数名 × 1 个值、一百多个样品名 × 1 个读数）仍是 `nothing` + `x_not_categorical`（点名了横轴时），或是只看数值的分布图（没点名时）——都没有回答「谁高谁低」。竖向排序图（2026-11-28 修订）最多放 30 个名字，名字一多、一长就得转着、缩字号，本来也不是为这种表设计的。

**维护者 2026-12-04 的决定（原话）**：「默认显示数值最高的 20 个，用户最多可以加到 30 个」；「这次不换，只有超过 30 个或多列时才画横向」（≤ 30 个名字、单列数值的表保持现有竖向排序图不变）；「按建议的规则识别编号，宁可放过不错拒」；「同一行多个颜色点，按第一列排序，最多 3 列」（**第二期**，本期不做）；文案按建议稿；图内不加任何脚注 / 说明文字（「共 N 个，显示数值最高的 M 个。」只在右栏）。

**画法**：新备选码 `ranking_dots`，落在 comparison 族、`_is_ranked` 的形状上，加配方字段 `orient`（`ORIENTS = ("v", "h")`，缺省 `v` 不进 `to_dict`，所以既有配方与脚本一个字不变）。`h` = 类别名在左、值在横轴、数值最高的在最上、每行一条极淡的水平引导线（`ax.grid(axis='y', color='0.9')`），一层「点」。`validate_recipe` 里 `_horizontal_ok` 只放行这一种形状（比较类、`order` 排序、无 `err`、一个 y、一层 `points`、无分组 / 分面 / 个体 / 配对 / 把列当分组 / 整数编码），别的形状要横着画是另一件事，不在这里放行（`mark_not_allowed`，`detail = "h"`）。图元闭集、`FAMILIES`、`RENDERABLE` 不动。

**判据（`_rank_wide`；全部满足才出）**：① 要有行数据的小表、不是大表 / 把列当分组 / 个体编号；② 恰好一个画的数值列、没有有序横轴、没有分组列（多个数值列同行画是第二期）；③ 名字列——点名的横轴（`picks.x` 是文字列，`x_text_pick`）就是它；没点名时是表里**恰好一个**「每行一个名字、31–200 个」的文字列（新摘要字段 `DataSummary.labels`，`adf.label_levels`：文字、无 NaN、非空格互不相同）；④ 每个非空名字都不同（点名的横轴有重复 = 每名多行的长表，仍是 `x_not_categorical`）。结论三种：名字超过 200 个（`adf.MAX_MANY_LEVELS`，沿用「水平很多的分组列」的上限）= `too_many`；像编号（`adf.serial_like`）= `serial`；否则 `ok`。**≤ 30 个名字的表不在这里**（`_label_columns` / `_ranking_shape` 不动，行为逐字不变）。

**阈值的推导**：
* **30 / 20**：30 是竖向排序图放得下的个数（`MAX_RANKING_ITEMS`，`adf.MAX_RANK_KEEP` 有断言与它相等）。20 行在 9 pt 下按本版行距约 98 mm 高、30 行约 150 mm 左右，都远低于下面 210 mm 的上限；再多就要横着滚动或缩字，换成 20 是「一眼看得完」的量。缺省 20 个 = `adf.RANK_DEFAULT_SHOWN`；用户最多加到 30。
* **200**：与「水平很多的分组列」同一个硬上限（`MAX_MANY_LEVELS`）：右栏多选列表、响应里的 `levels` 清单、`labels` 的扫描都以它封顶；再多的文字列是文件名 / 流水号，不是要比较的名字。超过回 `rank_too_many_labels`（`params.max = 200`）。
* **行距**：`ticks_touch` 的规则是相邻两个刻度文字之间要留 1/3 个行高（`gap = 1/3`，按文字外接框的高度量），所以行距 ≥ 4/3 × 外接框高度（约 1.33 × 字号，外接框比字号略高，实测 DejaVu / 宋体 / Times 在 1.1–1.25 倍）。**脚本在收尾时按量到的名字高度定行距**（`fit_rank_rows`：`行数 × 4/3 × 行高 × 1.02` 作坐标区高度），不靠猜字号系数；图高随行数加减。
* **图高上限 210 mm**（`ai_data_template.RANK_MAX_HEIGHT_MM`）：`journals.json` 里写了图高上限（`info.max_height_mm`）的期刊最小约 210 mm。`info.*` 是展示项、不折进传给模板的 `style`（`journals.py` 的 `_is_info`），模板拿不到某家期刊自己的图高；所以取这个最小值当一律的上限（宁可行挤也不超出任何一家期刊的图高）。缺省字号下 30 行远低于它，上限只在字号很大时才起作用。
* **名字长度 60**（`adf.MAX_RANK_NAME`，分组子集仍是 `MAX_KEEP_NAME` = 40）：右栏多选一行是单行截断 + `title` 悬浮全文，放得下的只是前一段，选择靠名字前缀与筛选框，60 个字符足以认出一个参数名；更长的名字照常列出但置灰（「名称过长，无法选择」）。图里名字不省略：名字很长（最长的占图宽 45% 以上）时先把图宽加到双栏（期刊规范给了图宽上限就不超过它），`tight_layout` 按量到的名字宽度让出位置。
* **编号（`serial_like`）**：共同前缀 + 十进制数字尾巴，尾巴从某个数起按**表里的行序**逐行恰好 +1，写法前后一致（补零的位数一致，或都不补零）；至少 3 个名字。`run_001`…`run_120`、`s1`…`s97` 是；缺号、行序被打乱、前缀不同、没有数字尾巴、步长不是 1 都不是。「宁可放过不错拒」：按数值排过序的表里，编号是乱序的——这种表照画（`test_shuffled_serial_names_are_let_through_by_design`）；缺号的（滤掉了几次失败的运行）也照画。判的是**整列非空名字的行序**，不管那一行有没有数值。
* **只有点名的横轴才说「画不出」**：点名的横轴像编号 → `x_serial_like`、超过 200 → `rank_too_many_labels`；**没点名**时编号 / 太多的表回到从前的结果（只看数值的分布图），不替用户拒绝他没要的轴。

**取值选择**：不另造控件。缺省 / 改选的是 `keep_column` = 名字列、`keep_levels` = 被选的名字（`FigureRecipe` 上 2026-12-03 就有的成对字段），脚本读表后 `apply_group_keep`（`KEEP_COLUMN` / `KEEP` 字面量，可自己改）；`level_stats` 给清单（峰值 = 这个名字唯一的值）、`default_group_keep(stats, 20)` 给缺省。`keep_problems` 在 `orient == "h"` 时认 `DataSummary.labels` 里的列、个数 1–30、名字 ≤ 60；`answers.group_keep` 的形状上限 8 → 30（`parse_answers`），分组子集的 8 与名字 ≤ 40 改在读了表之后的 `_check_group_keep` 判，对分组子集的行为不变；没有 `answers.group` 时，被选的名字属于点名的横轴（`answers.x`）、没点名横轴时属于唯一的名字列。响应顶层 `group_levels` 多两项：`rank: true`、`default_shown: 20`，`max_shown` = 30，`basis.code` = `group_subset_top`（缺省）/ `group_subset_chosen` / `group_subset_unselected`。**单位不一致**沿用上一条的 `mixed_units`：缺省要画的名字在名字列之外有「单位」列、写着至少两种单位 → `nothing` + `group_units_differ`、`mode = unselected`，用户自己选定后照画。没画的行（没被选中的名字）如实记 `group_not_selected`，不让任务变成「部分完成」。

**最少 2 个、换了横轴清掉选择（Codex 评审 P2）**：排序要有可比的两个，而 `_one_row_per_cell` 要求至少两行可画（护栏不放松），所以「至少 2 个」是**选择本身的规则**（`adf.MIN_RANK_KEEP = 2`）：① 界面：右栏多选在横向排序点图里 `min = 2`——只剩 2 个时这两项置灰、取消不了（照分组子集 `min = 1` 的既有做法；分组子集的悬停说明是「至少保留 1 个」，排序模式用「至少保留 2 个」（`keepTwo`，维护者 2026-12-05 批准））；② 后端：`_check_group_keep` 对排序模式少于 2 个的 `group_keep` 回 `propose_input_invalid`（detail `group_keep`，点没点名横轴都一样）——不会悄悄退回整份数据的分布图，也不是「什么图都没有」；`keep_problems` 在 `orient == "h"` 时个数下限也是 2（`group_keep_invalid` / `count`）；`default_candidates` 直接收到 1 个名字时同样不采纳（回缺省 20 个）。分组子集仍是 1–8 个。**换了类别轴**：名字属于类别横轴那一列，`setRole('x', …)` 在上一次响应是排序模式（`group_levels.rank`）时一并清掉 `answers.group_keep`（与 `setRole('group', …)` 清分组子集的既有写法同一处）；换回原来的列不恢复旧选择。换纵轴不换名字列，选择保留；换表 / 合画沿用既有（换表清 `answers`，合画不带 `group_keep`）。

**数据核对**：期望指纹对横向的 `points` 层按「（值，位置）」算（`_expected_comparison`），与脚本 `ax.scatter(vals, pos)` 的 offsets 同序；`fingerprint_coverage` 不变（`points` 是可核的原始层），所以 `data_check == "verified"` 对这张图成立（`tests/test_ai_data_ranking_dots.py` 经 `propose → commit` 端到端一条）。

**来源注释**：脚本头那一行 ASCII 注释有 4096 字符上限，30 个中文名字转义后会撑破它（`parse_source_comment` 就认不出这是 Tavotto 生成的脚本）。`orient == "h"` 的配方在注释里只记 `keep_count`、不记 `keep_levels`（名字清单在脚本顶部的 `KEEP` 字面量里，注释只用来认数据路径与工作表）。

**公共模块**：多了 `fit_rank_rows`（只有横向脚本才调），文件名哈希换了（`PINNED_RUNTIME_NAME` 同步）；公共模块在 matplotlib ≥ 3.8 上可运行（只用 `draw_without_rendering` / `tight_layout` / `get_window_extent`）。别的图的脚本文本除 `import` 的模块名之外逐字不变。

**新原因码与文案**：`x_serial_like`、`rank_too_many_labels`（进 `NOTHING_REASONS`、`datafigtelemetry` 的原因白名单、前端 `KNOWN_NOTHING_REASONS`）；`x_not_categorical` 的文案改为「所选横轴当不了类别横轴，未能出图。」（它现在只剩每名多行的长表一种情形，原文里的「过多或形似编号」不再准确）。新增 / 改写的 zh-CN 文案逐字取自维护者批准的建议稿：`groupLevels.group_subset_top`「共 {{total}} 个，显示数值最高的 {{shown}} 个。」、`groupLevels.value`「数值」（右栏列头，分组子集仍是「峰值」）、`candidate.ranking_dots.title`「横向排序点图」/ `.why`「每个类别一个值，类别名在左、从高到低排好，看谁高谁低。」、`reason.x_serial_like`「所选横轴的取值形似编号，按数值排序会打乱编号的顺序，未能出图。」、`reason.rank_too_many_labels`「所选横轴的取值超过 {{max}} 个，一张图放不下，未能出图。」。

**对上一条修订的修改**：「每行一个名字、> 30 个：`nothing` + `x_not_categorical`」改成上面的三种结论（可以画 / 像编号 / 超过 200 个）；`tests/test_ai_data_text_x_stack.py` 里 71 行那条的名字 `k00`…`k70` 恰是逐行加 1 的编号，期望改为 `x_serial_like`，另加一条行序被打乱的 71 行（出横向排序点图、`roles.y` 如实只报最后一列）。

**没做（如实）**：
* **第二期**：同一行多个颜色点（按第一列排序、最多 3 列）。
* **各行量纲不同、但没有「单位」列的参数表判不出、会照画**：上面的 `mixed_units` 只认名字明说是单位的列；本表（`名字, 值`，名字是各种力场参数）里没有任何表内证据说明各行量纲不同，按量级判会误伤同一量纲下本来就差几个数量级的表（见 2026-12-04 修订的对照表）。所以这类表会把不同量纲的参数画在同一条横轴上——这是已知的、判不出的情形，不是遗漏。
* **有单 y 的误差列的表**：不在本期（`_summarised_shape` / `paired_error` 一个字没动；有现成误差列的表仍走 `points_err` / `bar_err`，名字多于 30 个时这两张图不变）。
* ≤ 30 个名字的表不换横向；「保持表里的顺序」的切换不做；大表（流式读取）、合画不支持。
* 横向的整数 / 日期类别、箱线 / 柱 / 多组并排的横向画法。

看护 `tests/test_ai_data_ranking_dots.py`（边界 30 / 31 / 97 / 200 / 201；默认 20、改选到 30、超过 30 被拒；排序方向与并列；编号放过 / 拦下；长名字不裁切、行距、图高上限；指纹；端到端 verified）、`web/src/components/datastudio/rankDotsPanel.test.tsx`；反证见文件末尾三条 `test_counter_proof_*`。`recommend_cases.json`（41 条）与 `roles_cases.json`（22 条）一个字没改，逐条不变（里面最大的名字表 20 行，与新路径零交集）。

## 修订（2026-12-05）：右栏「横轴」下拉里列出文字列，用户可手动选作类别横轴（`ai_data_recipe.text_x_options`；维护者 2026-12-05：「要」）

**起因**：文字列当类别横轴（2026-12-04 的 `x_text_pick`）与横向排序点图（2026-12-05）只有 AI 建议了文字横轴时才走得到；没有连接 AI 的用户在「横轴」下拉里只看到数值列与日期列，点不出来，「所选横轴的取值形似编号……」「所选横轴的取值超过 N 个……」这些话永远见不到，也没法说「就用这一列名字当横轴」。

**做了什么（只补选项与显示，不新增判据、不新增文案）**：
* `text_x_options(s)`：`x_text_pick` 认的列（表里的列、不是日期、不是数值样的），表里的列顺序，**数值 / 日期列在前、文字列在后**（原有选项的内容与顺序不变）。**唯一排除的一类**：整列没有任何文字格（全空 / 全 NaN）——没有名字可当横轴。其余一律列出，不按取值个数、像不像编号、是不是「单位」列、是不是长句备注列再筛：点了之后能不能画、画不出时说什么，全部沿用 `_resolve_roles_raw` / `default_candidates` 既有的判据与原因码，不在下拉里另立一套（宁可列出、选了如实说画不出，也不悄悄藏起来）。生成处两个：`_resolve_roles_raw` 的 `options["x"]` 与 `_stack_roles`（「把列当分组」状态下点文字列时由 `_stack_roles` 让位给 `_resolve_roles_raw`，从前的闸门）。
* **已汇总的分组表**（`group, mean, sd`）：不列文字列。它的类别轴就是右栏「分组」那一行显示的那一列，不在「横轴」里重复一遍；行为与改前逐字相同（右栏不出现「横轴」一行）。
* **下拉显示所选**：响应的 `roles.x` 在点名了文字横轴时报那一列（改前恒为 `null`，下拉会显示「不要横轴」，与「所选横轴……」那句话自相矛盾）。两处 `nothing` 返回（`x_not_categorical`、`x_serial_like` / `rank_too_many_labels`）从前显式写 `{**role_info, "x": None}`，现在原样带 `role_info`。`diffSuggestion` 拿 `roles.x` 与建议比对，所选与建议是同一列时二者一致。前端代码一个字没改：下拉本来就渲染 `roles.options.x`、值取 `roles.x`。
* **选了之后的结果**（实测，合成表，`lazy` 无 AI）：≤ 30 个名字 → 竖向排序图 / 比较类图；31–200 个每名一行 → 横向排序点图；形似编号（补零与否）→ `x_serial_like`；> 200 → `rank_too_many_labels`（`params.max = 200`）；每名多行的长表（> 30 个名字）、整列同值、文字占多数的混合列、名字像编号的重复列（`sample`）→ `x_not_categorical`（`sample` 另有 `x_not_usable` 的 `id_like` 说明）。没有哪一种缺现成的话。
* **改回去 / 清理**：选回数值列或「不要横轴」就是 `answers.x` 换成列名 / `none`，请求里没有残留；横向排序模式下换横轴清 `answers.group_keep` 是上一条修订已有的 `setRole` 规则，没有改。AI 建议了文字横轴时，用户手动改选优先（`merge_suggested` 的既有口径：显式给的键不被建议覆盖）。

**没动**：`recommend_cases.json` / `roles_cases.json`（逐条不变）、`_summarised_shape`、`_one_row_per_cell`、误差列校验、`paired_error`、任何稳定原因码与遥测白名单、`ai_data_roles` 的角色判定（`_valid_pick` 对 `x` 本来就只收数值 / 日期列，下拉多列出的文字列进不了模型的有序横轴）。

**可见变化（如实）**：凡是有文字列的表，右栏「横轴」一行现在都会出现（改前只有存在数值 / 日期横轴候选时才出现），例如普通的 `组别, 数值` 表里它的下拉是「不要横轴 / 组别」；已汇总的分组表除外（见上）。

看护 `tests/test_ai_data_text_x_pick.py`（列出的顺序与排除、各种结果、没点名时除末尾多出的文字列外与从前逐项相同、已汇总表不出现、x 与 group 同一列两个方向、`group_keep` 在时换横轴、AI 建议后手动改回）、`web/src/components/datastudio/textXPick.test.tsx`；反证：`text_x_options` 打成空，列出 / 显示所选的用例变红。`test_ai_data_text_x.py` / `test_ai_data_text_x_stack.py` / `test_ai_data_ranking_dots.py` 里四处 `roles.x is None` 的断言改成所选的那一列（`groupUnselected.test.tsx` 同理）——这是本条唯一改动的既有断言。

## 修订（2026-12-05）：点名的横轴已被采用时，不再附「指定的横轴未采用」（`ai_data_propose.x_notes`）

**现象**：列名像个体编号的文字列（`specimen` / `sample` 一类，`id_like` 按**列名**判）被点成横轴，图用它当类别轴画了出来（竖向排序图或横向排序点图），图下方却仍写「指定的横轴「…」未采用：编号列不能作为横轴」。#2605 让用户能手动点文字横轴之后，这句自相矛盾的话变得容易遇到。

**原因**：`x_rejection` 只要点名的列在 `id_like` 里就给 `x_not_usable`，`x_notes()` 在最终响应里无条件附上，不看这一列是否已被某个备选采用。

**规则**：出备选时把各备选配方里用作 `x` / `group` / `facet` 的列收起来，点名的横轴在其中就不附这句。没有备选（`nothing`）与提问（`ask`）的分支不变；数值样的编号列（个体编号 1..N）被当有序横轴拒掉、整列同值等「确实没被采用」的情形，说明照旧。不新增、不修改任何文案与原因码。

**没有动的**：`id_like`（按列名）与 `serial_like`（按取值、行序逐行 +1）两条判据各自的定义。它们回答的是不同的问题，本修订只是不让前者的说明在列已被采用时出现。

看护：`tests/test_ai_data_x_note_adopted.py`。

## 修订（2026-12-05）：排序点图第二期——名字每行一个、被点名的 2–3 个同量纲数值列画成同一行多个颜色的点（`ai_data_recipe._multi_rank_pick` / `_multi_ranked_ok` / `RANK_MULTI_MAX`、`ai_data_template.rank_more_cells`）

**起因**：2026-12-04 的 #2593 如实记下一个缺口——名字列 + 多个被点名的数值列、没有有序横轴时，`_resolve_roles` 把多列纵轴当没给，只画**最后一个**数值列，另几列被悄悄丢掉（响应里 `roles.y` 也只报那一列）。维护者 2026-12-04 的决定（原话）：「同一行多个颜色点，按第一列排序，最多 3 列」；方案里写过、他一并认可的：只在 AI 或用户**明确点名了多列**时才这样画，规则不自己去挑多列；图内不加脚注。

**什么时候这样画（全部满足）**：① `answers.x` 点名了一列文字（`x_text_pick`），且 `answers.y` 点名了 2–`RANK_MULTI_MAX`（3）个数值列、顺序即点名顺序（`_multi_rank_pick`，叠在 `multi_y_ok` 之上）；② 没有分组列、没有有序横轴、表里没有名字在说「我是误差量」的列（`error_columns`：有现成误差列的表是 `points_err` / `bar_err` 的事，**第二期不做**，保持现有行为）；③ 名字每行一个（`_ranking_shape` 的 ≤ 30 个 / `_rank_wide` 的 31–200 个，两处判据一个字没动，只是接受 2–3 个 y）。三条里任何一条不成立：回到从前的做法（当没给 `picks.y`，只画一列，`roles.y` 如实只报那一列）。**没点名文字横轴的多列纵轴不变**：仍是「几列当分组」（`_stack_roles`，12 个名字 × 3 列的老用例照旧）。

**画法**：配方 `y` 是 2–3 列（`_multi_ranked_ok`：比较类、`order` 排序、无误差列、一层「点」、无分组 / 分面 / 个体 / 配对 / 把列当分组 / 整数编码），**按第一个 `y` 排序**（`comparison_data` 只看第一列；缺省选中的 20 个名字、`level_stats` 的峰值也是第一列，选择控件与第一期同一个，上限 30、至少 2）。每个名字一行（横向）/ 一个位置（竖向），每个数值列一种颜色（调色板顺序 = 点名顺序）：脚本在第一列之后用公共模块的 `rank_more_cells`（`[(类别序号, [值])]`，类别序号取第一列排好的顺序）逐列再画一组点，label `make_label('points', 列名)`。图例写列名（颜色 = 列），一律摆在坐标区正上方（排完版之后摆，列数按真实的坐标区宽度取，放不下换行）：点沿一整列排开，图内没有空角，按「压不压点」去试位置只会摆到点旁边。值轴标题取共同的量名 + 单位（`shared_axis_label`，趋势图多条纵轴同一件事），认不出共同名就逐列罗列。横向的图例摆定后版面变了，所以脚本在 `fit_fonts` 之后再量一次行距、再核一遍图例。

**同量纲怎么判（不新造）**：复用多纵轴的既有判据 `multi_y_ok`——列名后缀里认得出的单位至多一种（不同单位 = `dual_axis_unsupported`），`validate_recipe` 里同一个码再兜一道。不用数量级（物种表 44.5×、混合表 5–8×，分不开，2026-12-04 的对照表已经否过）。**判不出同量纲**（列名没有单位后缀）时按「没有不同单位」放行——与趋势图多条纵轴同一口径；列名里认得出单位且不同的，回到从前的做法（只画一列、`roles.y` 如实报）。**超过 3 列被点名**：不取前 3 个、也不拒绝，沿用多列纵轴「不合格当没给」的既有做法（9 列以上的趋势图也是这样）：只画一列并如实报。

**≤ 30 个名字也画成多色点（竖向）——待维护者确认**：维护者对第一期的决定是「≤ 30 单列保持不变」，没有对「≤ 30 多列」表态。两种做法：A. 竖向同一规则（实现的这一种）：`_ranking_shape` 接受 2–3 列、模板的竖向分支与横向共用 `rank_more_cells`；改动面是同一份代码里的一处条件和竖向图例；改变的只有「点名了文字横轴 + 多列」这一种输入（原先悄悄只画最后一列），`recommend_cases.json` / `roles_cases.json` 逐条不变，单列的图与从前逐字相同；`tests/test_ai_data_text_x_stack.py` 里两条断言「只画最后一列」的老用例改成画全三列（这正是 #2593 记下的缺口）。B. 只做横向：≤ 30 多列仍悄悄只画最后一列——改动面更小，但缺口原样留在最常见的小表上（12 个名字 × 3 列）。选了 A。

**数据核对 / 没画的行 / 响应**：期望指纹对第 2、3 列各算一份（`_expected_comparison`，label 与脚本里一致），`data_check == "verified"` 对多列图成立（端到端用例）。`unplotted_rows`：第一列没有数的行记 `y_missing`（它没有排序依据、没有位置）；第二、三列在这个名字上是空的只是少一个颜色的点，这一行仍画着、不记；`facts.drawn` 是第一列画出的行数。`roles.y` 报画出的全部列；画不全这几列的备选（直方图等）按既有的 `multi_y_not_drawn` 去掉并记进 `dropped`。公共模块多了 `rank_more_cells`，`PINNED_RUNTIME_NAME` 同步；单列图的脚本文本一个字没变（用例锁住：没有 `YS` / `rank_more_cells` / `Line2D`）。

**没做**：分组列 + 多列、误差列 + 多列（保持现有行为）；界面里点选多个纵轴（右栏纵轴下拉是单选——没有 AI 时只有 `answers` 直接带 `y` 数组才走得到，AI 建议里 `y` 多列 + `x` 文字列时走得到）；多列的柱；新原因码 / 新文案（说明句「每个类别一个值，类别名在左、从高到低排好，看谁高谁低。」与依据句「按 N 行绘制，每行一个点」多列时不准确，**待批**，见下）。

**文案（维护者 2026-12-05 已批，三句按建议稿逐字落地）**：`ai:dataFigureV2.candidate.ranking_dots.why_multi`「每个类别的几个值并排在同一行，按第一列从高到低排好，看谁高谁低。」；`candidate.ranking_points.why_multi`（≤ 30 个、竖向）「每个类别的几个值并排在同一列，按第一列从高到低排好，看谁高谁低。」；`basis.rowsMulti`「按 {{n}} 行绘制，每行 {{k}} 个点」（句号由界面统一加，与 `rowsErr` 同一写法）。候选画了多列（`values.y` 多于一列的 `ranking_dots` / `ranking_points`）时才用，单列三句保持原文。

**纵轴可多选（维护者 2026-12-05 要求）**：右栏纵轴 / 数值那一行在数值列多于一列时改用 `MultiSelect`（`DataPanel.tsx`），`keepPickOrder` 让提交的 `answers.y` 按点选顺序（排序点图按第一列排）；只剩一列走原来的 `setRole('y', 名字)`（`answers.y` 是字符串，与从前逐字相同）；上限 8（`MAX_Y_COLUMNS` = 后端 `MULTI_Y_MAX` = `STACK_MAX_COLUMNS`）、至少 1 个。控件显示的是后端**实际采用的**列（`roles.y`），请求在途时先显示刚选的。

**点名了多列、后端只采用一部分时（维护者 2026-12-05：「文案我认可」）**：依据行末尾多一句灰字，`ai:dataFigureV2.basis.yNotAdopted`「所选的几列无法画在同一张图里，已只画「{{columns}}」。」（en-US `The selected columns cannot be drawn in the same figure; only "{{columns}}" has been drawn.`；`{{columns}}` 是实际画出的列名，多于一个时用 `basis.listJoin` 并列）。条件（前端比较，`dataBasis.yNotAdopted`）：`answers.y` 是 2 列以上的数组，而 `roles.y` 是它的**真子集**（单位不同、超过排序点图的 3 列、别的「不合格当没给」的情形）；点名与采用一致、只点名一列、采用的不在点名里时不出现；请求在途时候选区本身不画，所以不会在 `answers.y` 已新而 `roles.y` 还旧的那一瞬闪出。放在依据行末尾而不是控件下方：那一行本来就是这张图「画了什么、为什么」的灰字，同类的「指定的横轴未采用」也在那里，不会让右栏或图下方多出一行；恰好一处。不新增原因码、不改后端。

**Codex 评审后的两处修正（2026-12-05）**：① **格子规则**：横向多列在选刻度、取缺省 20 个、单位判断时，`_rank_wide_stats` 原先只对第一个 y 套了用户给夹着文字的格子（`<0`、`ND` 这类）定的规则；第二列的 `<0` 在判刻度时是文字（不进范围），画出来却是 0——选成对数刻度，校验又因取出的 0 拒掉整个多列备选，悄悄退回只画第一列。现在每一个被画的数值列都先套同一套规则（`ai_data_recipe._rank_wide_stats(values, rw, ys, cells)`，与竖向 `_ranking_shape` 同一口径）。读多列数值的调用点逐个核过：刻度（`ys_kept`）、缺省 20 个（`level_stats`，按第一列）、单位判断（`mixed_units`，改读套过规则的行）、被选名字的行（`levels_kept(rank_values, …)`）、「多列留不留」的回退判断（`_ranking_shape(…, cells)`）都读套过的；期望指纹 / 校验 / 脚本本来就走 `with_cells_applied` / `apply_cells(CELLS)`（`recipe.cells` 含每个被画的列的规则），没有漏的。② **纵轴多选不丢横轴**：`setY` 在多列 → 多列时原先照抄了单选的「放掉不要横轴」，把用户明确选的「不要横轴」删掉（表里有 `time` 时，几列当分组变成以 `time` 为横轴的折线图）。当初删 `answers.x` 是单选 `setRole('y', 名字)` 的规则（AI 的「不要横轴 + 多列」绑定在用户选了单列后就不该留着），多列不适用；现在多列 → 多列横轴原样保留（含「不要横轴」、点名的文字横轴），回到单列仍走 `setRole('y', …)` 的原有行为（与单选逐字相同）。


看护 `tests/test_ai_data_ranking_multi.py`；反证：撤回 `_multi_rank_pick` / 把 `RANK_MULTI_MAX` 改成 2 / 去掉第 2、3 列的期望指纹，对应用例变红。

## 修订（2026-12-05）：图上还有画不出的字时，数据页说一句（`ai_data_propose.Item.glyphs_missing` / `thumbnail_facts`、`CandidateStage` 的 `data-candidate-glyph-gap`）

**起因**：数据里的类别名 / 列名 / 分组名是中文、而这台机器没有中文字体时，预览与导出里的字是方框（调查与修法见 ADR 0045 §8）。§8 让随包的 Noto SC 兜住绝大多数汉字（系统中文字体缺字时同样由它补，2026-12-06 修订），
但**子集里没有的字**（韩文、生僻汉字）与「随包字体不可用」的机器上仍会是方框，用户看到的只是一张「坏图」。

1. **事实从哪来**：候选缩略图真渲染出来的 manifest——任何文字元素带 `glyphs_missing`（引擎按真正解析到的字体链逐字核过的缺字）即为真，不看列名里有没有汉字。
   `Item.glyphs_missing` 在渲染那一刻记下（eager 与懒渲染同一处）。
2. **怎么给界面**：图是懒渲染的（`<img>` 一取才画），所以事实不放进 propose 响应；新增只读 `GET /api/ai/data-figure/thumbnail/<会话>/<项>/facts` → `{glyphs_missing: bool}`
   （不渲染；图没画好 = false；会话 / 项不认识沿用 `propose_candidate_unknown`；与缩略图同一套会话认证与「所选数据」闸门）。store 在缩略图到了之后问一次，结果进 `glyphGaps`，失败 = 当作没有。
3. **界面**：当前预览的那一张有缺字时，图下（「依据」「为什么不是这张」那一带）多一行小灰字，独立一行、没有底色块 / 图标 / 红字，没有缺字就不占位；
   zh-CN「图中部分文字缺少可用字体，将显示为方框。」，en-US「Some text in the figure has no available font and will appear as boxes.」（维护者 2026-12-06 看过真页面截图后批准：「文案和位置可以，开 PR 吧」）。
   不新增稳定原因码（`datafigtelemetry.REASONS` 与代理 `contract.py` 不动）。
4. **候选表补全**（`overrides.CJK_FALLBACK_CANDIDATES`，只追加在各平台组末尾，不改变已有的选择）：macOS `PingFang TC` / `PingFang HK` / `Hiragino Sans` / `Apple SD Gothic Neo`
   （本机 matplotlib 字体清单实测有）；Windows `Microsoft JhengHei` / `Yu Gothic` / `Malgun Gothic`（Microsoft 的 Windows 10 / 11 字体清单都有，
   learn.microsoft.com/typography/fonts/windows_11_font_list；个别版本放在按需安装包里，没装就不进链）；Linux `Noto Sans SC` / `Noto Serif SC`（用户自己装了 Google 的版本，系统字体优先于随包的）。
   这让日文、韩文、繁体在装了系统字体的机器上也能被回退链接住（随包子集没有韩文）。看护 `tests/test_cjk_bundled_fonts.py`、`web` 的 `dataGlyphGap.test.tsx` / `dataFigureStore.test.ts`。

## 修订（2026-12-09）：宽表不被「个体 × 时间」误判；几乎每个 x 只有一个值时不画误差带（`ai_data_figure.DESIGN_BLOCK_SHARED` / `_blocks_share_values`、`ai_data_recipe.band_n_small` / `MIN_BAND_REPLICATED_SHARE`）

**起因**：评审时一份宽表 `time_h, ctrl, drugA, drugB`（13 行）导入后，自动推荐成 `x=drugA, y=drugB` 的「均值线 + 误差带」，依据句是「横轴有 12 个不同取值；11 处只有 1 个数值，算不出误差带」。
根因两处：① drugA 中途回落一次（2.00 → 1.00）、1.00 恰好出现两次，2026-11-27 修订里 `block` 的「整列不同取值个数 < 行数」被这一个巧合重复满足，整列被判 `block`（个体 × 时间），宽表约定因此让位、
横轴落到 drugA；② 没有任何规则拒绝「几乎每个 x 只有一个值」的均值 ± SD 带。本次只**收紧**判据，不加「不单调就是测量值」一类启发式（2026-11-22 修订）、不看列名（2026-11-27 修订 §1）。

1. **`block` 要求块间共享同一套取值**（`adf._blocks_share_values`，只在 `_ordered_kind` 里调，大表与小表同一处）：除第一块外，每个够长（≥ `DESIGN_BLOCK_MIN_LEN`）的块里，**至少 `DESIGN_BLOCK_SHARED` = 0.5 的不同取值在别的块里也出现过**
   （「别的块」= 其余各块取值的并集）。比例**恰好等于**阈值算过，低于不算。这一条取代原来的「整列不同取值个数 < 行数」（共享 ≥ 一半蕴含有重复）。
   各个个体测同一套时间点（ChickWeight 的 `Time`，个别个体少测几次）共享 100%，仍是 `block`；测量列回落后只重复起点那一个值（共享 1 / n，n ≥ 3）不再是。
   阈值取 0.5 的理由：真实的个体 × 时间设计共享接近 100%，巧合重复在 n ≥ 3 个不同取值的块里最多撞上一两个值；0.5 在两者之间留足余量，也不需要按数据集调。
   **已知局限**：只在三个值之间循环的测量列（`1.00 / 1.01 / 1.02` 反复）每一块共享 100%，取值结构与「每个个体同一套时间点」完全相同，单列上分不开，仍判 `block`——与 11-27 §1 第 6 点同一类局限，
   不靠列名 / 单调去分（那是被明文禁止的启发式）。
2. **新拒绝码 `band_n_small`**（`REJECTIONS` / `ERROR_CODES`，通用、属 `VALUE_RULES`；前端 `errors.json` 中英各一句；`ai_prompt_pack` 由表渲染，不另抄）：配方里有带汇总方式（`summary` ≠ none）的 `band` / `errorbar` 层时，
   按（类别 / 数值横轴取值 × 分组 × 分面）数每个横轴位置里纵轴有值的个数，**有 `MIN_N_BAND` = 2 个以上值的位置占比低于 `MIN_BAND_REPLICATED_SHARE` = 0.5 就拒**（恰好 0.5 算过；没有横轴时整张图算一个位置）。
   理由：n = 1 的位置没有误差，一条几乎处处 n = 1 的「均值 ± SD 带」读者会当成有统计意义。拒绝后同组 `line_band` 不合格，趋势组回到 `line_points` 或关系图 `scatter_fit`。
   没给 `values` 时列在 `unchecked`（`_relevant_value_rules`），不假装判过。现成误差列（`err`）的路径不受影响（它另有 `error_cells_not_unique`）。
3. **度量**（`scripts/dev/data_figure_bench.py`，只用假回答、不花额度）：`--suite roles --arm rules --cases all` 前后逐字相同（规则单臂 52 条 63%）；`--suite recommend` 规则第一名对 30 → 32 / 41，
   由错变对 RC-P04B、RC-N03（都是「两个数值列、无序」被 `line_band` 抢首位），没有一条由对变错；forbidden 被标推荐 3 → 1 条。
4. **看护**：`tests/test_ai_data_design_measure.py`（回落重复不是 `block`、ChickWeight 式 `Time` 仍是、阈值边界 0.5）、`tests/test_ai_data_recipe.py`（`band_n_small` 正常 / 边界 / 错误 / 判不了四类）、
   `tests/test_ai_data_wide_series.py`（干净宽表与巧合重复宽表结果相同、每条线 13 个点、带被拒后首选回到散点加拟合线）、`tests/test_ai_data_propose.py`（真 app 懒模式 `roles.x == 'time_h'`）、`tests/test_error_codes.py`。
5. **没做**（评审另列、需另行裁决）：「读懂数据」不推翻宽表约定（F3）、宽表多于 3 列的默认（F4）、等距网格 / 列名加分的横轴打分与 `x_basis`（F5，会改变 11-22 / 11-27 的既定原则）。

## 修订（2026-12-09，维护者裁决）：宽表约定不被「读懂数据」推翻、宽表多于 3 列、等距网格选横轴、横轴依据（F3–F5 + `x_basis`；`ai_data_roles.suggest`、`ai_data_figure.grid_values` / `grid_columns`、`ai_data_recipe._grid_pick` / `_x_basis` / `GRID_NAMES`）

**背景**：上一条修订（F1 + F2）修了规则臂自身把宽表选反的路径 A；本条补路径 B（模型侧）、「Y 只能画一列」与完整的横轴打分。维护者 2026-12-09 裁决：F3、F4 按规格做；F5 允许（等距网格 + 列名只做加分、单凭列名不认）；`x_basis` 文案用规格原文；「纯周期循环仍判 `block`」那条已知局限只在 ADR 里记录、不额外处理。

1. **F3 · 宽表约定不被推翻**（`ai_data_roles.suggest`，沿用「模型明确判断、且列在客观上满足条件」的写法）：
   * 宽表（`layout == "wide"`）的**首列**被模型判 `row_id`：只在它客观上是行号（`row_index` 里，或名字满足 `adf._row_index_name`）时才采纳否决；`time_h`（0..12 步长 1）两者都不满足，保留为横轴。
   * 规则已经定出多列 `ys`，模型只否决其中某几列：只去掉被否决的那几列（剩余 ≥ 1 列；剩一列时写成单个列名），不再整体换成模型给的单列。全部被否决才走从前的换法。
2. **F4 · 宽表多于 `DEFAULT_MULTI_Y` = 3 列**：规则默认只画前 3 条系列（`_resolve_roles_raw` 里 `picks.y == "unsure"` 的默认，条件：宽表第一列当横轴、没有分组列、系列列间没有 `block`、前 3 列过 `multi_y_ok`）；
   从前懒模式代答「不确定」只画最后一列。`DEFAULT_MULTI_Y` / `MULTI_Y_MAX`（8，2026-11-28）都不改：用户在右栏「纵轴」多选里可以加到 8 列（控件本来就有，`MAX_Y_COLUMNS = 8`）。
   响应里已有的 `defaults` 记着 `{question_code: "pick_value", answer: {y: "unsure"}}`；界面据此（且还有没画的列）在依据行写「共有 N 个数值列，已绘制前 3 列。其余列可在“纵轴”中添加。」（用户自己点过纵轴后不再说）。
3. **F5 · 等距网格 + 列名加分选横轴**：
   * 新事实 `DataSummary.grid`（`adf.grid_columns` / `grid_values`）：数值列按行严格单调（所以每个取值只出现一次）、至少 `GRID_MIN_ROWS` = 3 行、相邻差值与首个差值的相对误差不超过 `GRID_REL_TOL` = 1e-9。
     口径同 `design`：小表 v2 才算、缺格不参与、大表 / 合画 / `stack_view` 为空、不进 `to_dict`。日期列不进 `grid`（日期本来就排在最前）。
   * 列名闭集 `GRID_NAMES`（`time / t / hour / h / min / s / day / week / date / dose / conc / concentration / temp / temperature / wavelength / wavenumber / x`，规范化后逐字相等或带单位后缀 `time_h` / `conc_uM`，后缀至多 8 个字符）。
     **只给等距网格列加分**，单凭列名什么都不认（名字在闭集里但取值不是等距 = 不加分）。
   * 横轴打分（只在规则原本按位置猜的地方：候选 `xs` 不止一个、没点名、没有分组列、候选里没有日期）：日期 > 网格 + 名字（`grid_named`，多个取最左）> 网格（`grid`，**必须恰好一列**等距）> `block` > `monotone_levels` > `levels` > 宽表第一列；没有一项成立时保持现行为。
     **判不了的反例**：两列以上等距、名字都不在闭集里（等距的测量值也满足网格）= 不加分，仍问 `pick_x`。点名（`picks.x` / 话里点名）永远优先；`design` 线索不被推翻，只是排在网格之后。有分组列时不拿网格去换横轴。
   * 宽表判定放宽（`adf._structure_from`）：首列是数值 / 日期、其余列里数值列 ≥ 2、其余的非数值列都是文字（备注列，取值不重复所以不是分组）也是 `wide`；从前「其余列全是数」才是，带备注列的表落到 `unknown`。
   * **没做**：键列不是首列时的宽表约定（网格选横轴对任何位置的列都生效，但「其余数值列当系列」的宽表分支仍只认首列）；日期网格；`xs` 之外的候选。
4. **`x_basis`**（`_Roles.x_basis`，响应 `roles.x_basis`，只在有有序横轴且说得出依据时才有这一项；码发布后不得改名）：`wide_first` / `grid` / `grid_named` / `design_block` / `design_levels` / `date` / `picked_user` / `picked_ai`。
   后端点名一律给 `picked_user`（分不出是用户还是「读懂数据」点的），界面按自己记的 `autoPicks`（`autoPicks.x === answers.x`）改成 `picked_ai`；用户自己点的横轴不写句子。句子在依据行末尾（`dataFigureV2.basis.xBasis.*`，只拼码与列名）；
   规格原文：zh-CN「横轴采用「time_h」：该列按固定间隔递增，适合作为时间或条件。」「横轴依据 AI 对数据的解读选定；可在「横轴」中更改。」，en-US「"time_h" is used as the horizontal axis because it increases at a fixed interval…」。
5. **度量**（`scripts/dev/data_figure_bench.py`，只用假回答、不花额度）：`--suite roles --arm rules --cases all` 与 `--suite recommend` 相对上一条修订（F1 + F2）的输出**逐字相同**（题库里没有这几类形状，没有任何用例变化，更没有由对变错）；
   `tests/test_ai_data_roles.py` 里一条用例的期望随之改了（`MULTI_Y_WITH_X` 的 `dose` 现在是等距 + 名字在闭集里，规则自己落定，不再问 `pick_x`）。
6. **看护**：`tests/test_ai_data_grid_axis.py`（网格事实与边界、名字闭集、横轴加分各分支含判不了反例、`x_basis` 各码、宽表 > 3 列与上限、宽表带备注列）、`tests/test_ai_data_roles_keep_x.py`（F3 三条）、`tests/test_ai_data_propose.py`（真 app 懒模式 5 列宽表）、
   `web/src/components/datastudio/dataAxisBasis.test.tsx`（依据句、默认列数句、多选加到 5 列）。

## 修订（2026-12-10）：左栏「数据」常驻 + 项目可关联一个外部数据文件夹

**起因**（1.0 beta 上手反馈）：从「已有画图脚本，想精修」进来的项目，左栏没有「数据」，用户没有地方去连接数据文件夹。此前左轨的「数据」项要「开关开着、且项目里读到数据文件（或此刻就在数据页）」才出现；而数据出图整条链又假定数据都在项目文件夹里。维护者选 A：点「连接数据文件夹」**留在当前项目**，把所选文件夹挂到这个项目上，左侧直接列出里面的数据，出图也能用，不再切换项目。

**界面**：「数据」只看开关——开着就常驻（挨在「素材」后面）。没有数据文件时点开是空态：一句话加一个主按钮「连接数据文件夹」，走与主页「只有数据，还没有图」同一条选文件夹流程（`useProjectEntry`，桌面壳系统选择器 / 浏览器目录浏览器），选定后只调 `POST /api/ai/data-link`、重读清单，不开项目。关联之后标题行多一个「⋯」（现有菜单样式）：更换 / 断开；关联的文件夹里的文件在清单里挂在它的真名文件夹下；关联的文件夹找不到时（挪走、盘没挂上、换了机器）是一句话加「重新连接」，不拦着项目自己的数据。开关关着时左轨逐字不变、不发请求。

**一个名字空间、一个解析入口**（`engine/datalink.py`）：关联文件夹在「项目相对路径」里以固定虚拟前缀 `@data/` 出现（前端同名常量 `DATA_LINK_MOUNT`，严格同源对）。所有读数据的地方把相对路径交给 `datalink.resolve()` / `split()`：前缀是 `@data` 就钉在关联文件夹里，否则钉在项目根里，两边都走同一个 `projectenv.contained_path`（先 realpath 再按前缀判，`..` 与指出去的符号链接都在这一步现形；清单与概览的遍历不跟随链接）。落到的读点：`/api/ai/data-files`（清单并入，带 `link` 状态）、`/api/ai/data-overview`（`resolve_file`）、`data-digest`、出备选（`_propose` 的文件夹解析，合画落点）、提交（`place_v2` / `_prepare_merged` / `projectenv_path`）、「图的来历」核对（`datafigattach._stat_ok`）、内置 Agent 的 `inspect`。前端出备选时不给 `folder`、`table` 是清单里的路径：`_fold_mount` 折成 `folder="@data"` + 去前缀的表，响应里路径再写回带前缀的样子（混着项目内外的合画不折，按「找不到这张表」收场）。

**存哪**：项目 `tavottofile/data_link.json`（`{path, relative?}`），不放本机配置。理由：项目的 Tavotto 文件统一收纳在 `tavottofile/`，随项目备份 / 同步 / 挪动，这条关联应当同行；解析先试绝对路径、再试相对项目根的路径，所以项目与数据一起挪走（或换机器后目录结构相同）能自己恢复，都找不到才算失效。代价：路径是本机的，项目发给别人时对方那里是「失效」——给的是「重新连接」入口，不报错、不卡住；这份文件 Tavotto 自己不发出去（不进遥测 / 诊断包 / 项目包的数据文件）。

**只读与写在哪**：外部数据文件夹**只读**（用户既有裁决：工作区内可写，外部只读）。Tavotto 不往里写任何东西——出备选的候选目录在数据目录、缩略图在数据目录、脚本与公共模块写进**项目**的 `tavotto_figures/`（项目内数据则仍写在数据旁的 `tavotto_figures/`，行为不变），脚本里的数据路径是指回外部文件的绝对 POSIX 路径（合画的每一份同理，`Source.base_abs`）。「让 AI 整理数据」对关联文件夹里的文件**和项目里的文件一样能用**（2026-12-10 补，见下一节与 [0215](0215-data-figure-model-written-scripts.md) 同日修订）：整理脚本与整理后的表采用时写进**项目**的 `tavotto_figures/`，关联文件夹零写入。v1 旧表单（`POST /api/ai/data-figure`，只认 CSV）不认 `@data/`。

**只由用户触发**：关联只有 `POST /api/ai/data-link`（会话认证之后；路径来自界面的选文件夹对话框；绝对路径、必须是已存在的目录、不能包住项目，realpath 一次定下来；选了项目自己的目录或它里面的子目录不报错——数据本来就在项目里，等同断开关联，#2859）。它不在 MCP / 插件 / Agent 工具里（`tests/test_data_link.py` 扫描钉住）。断开只删记录。

**隐私**：不新增外发内容，不改隐私文案。关联文件夹里的数据走与项目内数据同一套「读懂数据」授权与外发说明（同一个入口、同一份摘要）；路径不进外发内容。

**看护**：`tests/test_data_link.py`（关联 / 列出 / 读取 / `..` 与符号链接越界 / 失效与相对路径恢复 / 坏记录 / 不暴露给代理 / 脚本在项目里、外部目录前后快照零变化）、`web/src/components/left/dataDrawerConnect.test.tsx`、`LeftRail.data.test.tsx`。

### 补：「让 AI 整理数据」支持 `@data/` 下的文件（2026-12-10）

维护者看预览时问「连接数据文件不能整理吗？」，于是把第一版留下的「暂不支持」做掉，界面上那行说明与对应文案键一并去掉。

* **源文件解析走同一个入口**：`ai_data_prepare.create_candidate` 用 `datalink.resolve()` 钉真实路径、凭据形状的词法检查用 `datalink.split()` 给出的根；`ai_data_prepare_session._source_label` 在关联文件夹自己的根下做发现遍历（同一套隐藏项 / 剪枝 / 链接 / 非普通文件 / `~$` 规则），标签带回 `@data/` 前缀；`plan_adopt` 重核身份时同样走 `resolve()`。普通文件、遍历能列出、非凭据形状这几道一道不少；越界、符号链接逃逸、没有关联、关联失效一律 400 `prepare_source_invalid`。
* **外部只读、写在项目里**：`plan_adopt` 对 `@data/` 源把落点定在**项目根**的 `tavotto_figures/`（项目内源仍在数据旁）；与出图合并采用时 `ai_data_prepare_figure.prepare` 对 `@data/` 源把落点目录改成项目根，于是整理脚本、整理后的表、画图脚本、公共模块都在项目的同一个 `tavotto_figures/` 里，画图脚本读的是**项目里那张整理后的表**（`../tavotto_figures/<名>_prepared.csv`），后续出图 / 重新运行 / sha256 核对 / 来源注释与项目内整理完全同一条路径。「图的来历」里的原始文件引用是 `@data/…`（`source_refs.path_rel`），提交前核对原件 sha256 时按真实路径只读。
* **沙箱读取范围不放宽**：交给受限子进程的 `read_allow` 本来就是**文件级**白名单——`files` 只有被整理的那一个文件的 realpath，`roots` 只有解释器前缀与系统只读位置；对关联文件夹没有新增任何一项，既不放开它所在的文件夹、也不放开它的上级（脚本读同文件夹里的别的文件 = 被拦、判失败，有用例）。OS 沙盒的凭据拒读与断网照旧叠着，`tamper` 等其它限制一概不动。
* **隐私**：沿用同一套「读懂数据」授权与整理授权，发给 AI 的内容种类不变，不改任何隐私文案。模型看得到的试跑输出经 `sanitize_output` 把绝对路径换成标签：源文件 → `source/@data/<名>`，关联文件夹 → `<linked-data>`（新增映射，兜住同文件夹的其它路径），项目 → `<project>`；脚本里 `print(sys.argv[1])` 这类把真实路径打出来的写法，模型只会看到占位后的标签。
* **看护**：`tests/test_data_link_prepare.py`（发起 → 试跑 → 采用 → 出图 → 提交整条链、外部目录整棵树前后字节与 mtime 一致、读白名单只放一个文件、旁边文件被拦、符号链接逃逸 / `..` / 无关联 / 失效 / 凭据名都 400、模型看到的全部内容与候选里找不到金丝雀用户名）、`web/src/components/datastudio/prepareNoConnection.test.tsx`。

## 修订（2026-12-11，用户提出）：「分析用的 AI」列表里能单独指定内置 AI（`ai_data_aichoice`）

**起因**：用户试用 1.0 beta 时指着这份列表说「这里也应该加一个 Tavotto Agent 的选择栏」。此前内置 AI 只在「自动」里排第一，列表里看不到，也没法只用它。

* **清单**：`options()` 在内置 AI 此刻可用时（`hosted_ai.virtual_record()` 有值）把它排在最前，`kind = "hosted"`、`id` / `logo` = `hosted_ai.PROVIDER_ID`、`label` = `hosted_ai.label()`、`model` 为空（不给界面看内部型号名）。不可用就不列。只读本地，不联网、不开任务。
* **指定它 = 只用它**：`connection_by_id` 给占位连接，真发请求前由 `judge` / `propose_recipes` / `make_model` 各自开网关任务。开不成时按失败收场，**不退到用户自己的 Key 或订阅**（与上文「绝不悄悄换成别家」同一判据）：`ai_data_roles._judge_hosted` 看 `pin`，`ai_structured.call_structured` 新增 `pinned`。`auto` 的静默退路不变。
* **同批补上**：「让 AI 整理数据」在 `auto` 下开不成内置 AI 的任务时，原来只退到自己的 Key；只登录了订阅的用户会看到「无法连接 AI，请检查连接设置」。现在再退到已登录且支持整理的订阅（`UseSubscription`），与 `resolve_connection` 的顺序一致（ADR 0215 2026-12-07 两节）。
* **登录失败写明是哪个连接**（文案用户 2026-12-11 批准）：「{{name}} 连接未通过验证，请在设置中检查 API Key 或重新登录」。名字只放进对话记录的 `end` 条目（`connection`），轮询仍只有闭集码与整数；日志的会话行只多记连接**种类** `conn=hosted|key|cli|none`，不记名字。内置 AI 没有 Key 可查，仍用通用那一句。
* **看护**：`tests/test_ai_data_understanding_choice.py`（排最前、可指定、授权没了 = `unavailable`、两个出站入口都不换别家、`auto` 对照）、`tests/test_ai_data_prepare_session.py`（退到订阅只发生在 `auto`）、`web/src/components/datastudio/dataAiChoice.test.tsx`。

## 修订（2026-12-11）：平面分布图（`field_map`）——空间坐标对高度不是「散点加拟合线」

**起因**（真数据试用）：一份 LAMMPS 表面粗糙度长表（错位晶格，`x_A` / `y_A` / `h_A` / `h_rel_mean_A` / `n_atoms`，约 6 千行）被画成 `x_A` 对 `h_A` 的散点加拟合线。空间坐标与高度之间没有「关系」可拟合，这张图没有科学含义；这份数据该画成「位置上的量」：两个空间坐标 + 颜色。

**不另开图族**：`field_map` 是 `relationship` 族里的一种**画法**（`MARK_RULES["field_map"]`，`FamilySpec.marks` 与 `primary` 都加它）；配方多一个可选字段 `color`（数值列，每个位置的量），`x` 是横向坐标、`y` 仍是一列（纵向坐标）。`to_dict` 只在 `color` 有值时才输出它：既有配方、来源注释、脚本逐字不变。新拒绝码 `field_not_planar`（坐标有一列整列同值，或同一位置的多行占比超过 `FIELD_REPEAT_MAX` = 2 %，或位置不足 `FIELD_MIN_POSITIONS` = 12 个），中英文案在 `errors.json`；其余检查复用既有码。

**画法**（模板 `_render_field`，运行时函数全是标准库、父进程与脚本同源）：
- **忠实**：不插值、不平滑。位置恰好铺满一张完整规则网格（`field_grid`：横 × 纵的每个组合恰好一行）→ `pcolormesh`（`shading="nearest"`，`edgecolors="face"` 免得格间露白）；错位 / 缺格 / 不规则 → `scatter(c=…)`，记号大小取**画出来的**最近邻距离的中位数（`field_spacing` / `fit_field_markers`，布局之后再定，跟着图幅走）。
- **色图**：数值有正有负 → 以 0 为中心的发散色图（`RdBu_r`，两端对称）；否则顺序、感知均匀的 `viridis`。不裁剪、不取分位数。
- **轴与色条**：横纵坐标等比例（`set_aspect("equal")`，画布高度随比例定，`field_figsize`）；色条标题 = 量名 + 单位，轴标题照既有「列名 + 单位」规则；点很多（`FIELD_RASTER_ABOVE` = 2000）时数据层栅格化、其余矢量。
- **脚本**：常量（`X`、`Y`、`COLOR`、`XLABEL`、`CLABEL`、`EQUAL_AXES`、`RASTER_ABOVE`、两个色图名）写在 `main` 之前，可改可重跑；来源注释的 `recipe` 带 `color`。
- **指纹**：规则网格给 `array`（纵 × 横）；散点给 `offsets`（N × 2）与 `array`（N），`expected_fingerprints` 与脚本调用同一批函数（`_expected_field`）。

**识别（规则，不调模型，保守）**：`ai_data_recipe.field_pick`。只读表（要有行数据）：三条来路——① 用户 / 模型点名了 `x`、`y`、`color` 三列且铺得成平面；② 点名了 `x` 与 `y`、没点 `color`，且 `x` 与表里另一列是一对位置坐标（列名按词拆开后成对：`x`/`y`、`x_A`/`y_A`、`lon`/`lat`、`row`/`col`；`axis_pair`）、`y` 是个量 → 改成「x、那一列当纵轴、`y` 当颜色」；③ 什么都没点：表里有一对成对的位置坐标，另有至少一列像「量」的数值列（排除 `x`/`y`/`t`/`id`/误差 / 拟合 / 计数等词，`FIELD_NOT_VALUE_WORDS`）时首推场图。**只有一对长度量纲的列不够**（`unit_key('x_A')` 是 `A`，单位表里也没有 Å）：必须名字成对、位置几乎不重复。反例都有测试：身高 vs 体重、浓度 vs 吸光度、时间序列、`length_mm` / `width_mm` 的形状表、`x_nm` / `y_nm` / `t_s` 轨迹、`x` / `y` / `yerr`、`x` / `y` / `y_fit`、只有两列的散点、位置重复测量。命中时备选两张：`field_map` 与**颜色量的直方图**（复用 `hist`）；响应的 `roles` 多 `field: true`、`color`、`options.color`，`y` 是第二个坐标（直方图候选里 `y` 才是那个量，右栏以响应级的 `roles` 为准）。

**答案链**：`answers.color`（`confirmed_from` 的 picks、`merge_suggested` 一列不担两个角色、候选字典 `values.color`、`unplotted_rows` 把颜色列缺值的行算作没画的）；模型 `finish(plot={x, y, color})` 由 `Checker.suggest` 核（三列不同、数值列、`y` 只有一列），不合格就整项丢掉、`x` / `y` 的建议照旧。

**界面**：候选卡标题「平面分布图」/ Field map，说明一句；右栏在场图时多一行「颜色」（与横轴 / 纵轴同一个下拉、同一列宽），纵轴仍是单选（不出多选）；别的图类没有这一行。文案见 `dataFigureV2.candidate.field_map.*`、`dataFigureV2.panel.color`、`errors.json` 的 `field_not_planar`。

**取舍**：只有规则默认与模型建议会把「空间坐标 对 一个量」改成平面分布图；用户亲手选的按所选绘制，单位 `_A` 的写法也已改（均见下面「第二轮」）。

**看护**：`tests/test_ai_data_field_map.py`（三种晶格 × 两个颜色量的**真 safe worker 指纹对拍**、规则正反例、答案链）、`tests/test_ai_data_recipe.py`（表一致性）、`web/src/components/datastudio/fieldMapPanel.test.tsx`。样本全是合成数据。

### 补（2026-12-11 第二轮）：Å 单位、用户亲选优先、HO-15 的判据变化、文案

**1. 坐标与颜色量的单位（只改平面分布图与它的颜色量直方图）**：既有单位规则把后缀 `_A` 读成安培，平面分布图的坐标一定是长度，所以 `ai_data_recipe.field_labels`：后缀 `_A` 的坐标列写成「名 (Å)」；颜色列只有**两个坐标都是 `_A`、自己也是 `_A`、主名（小写比较）在闭集 `ANGSTROM_VALUE_NAMES`**（`h`、`z`、`height`、`h_rel`、`h_mean`、`h_rel_mean`、`z_rel`、`z_mean`、`z_rel_mean`、`thickness`、`depth`、`roughness`、`rms`、`displacement`）里时同样拆成 Å：`h_A` → `h (Å)`、`h_rel_mean_A` → `h_rel_mean (Å)`。主名像电流（`I`、`current`）或不认识的保持既有写法（仍是 `(A)`，不猜）；坐标不是 `_A`（如 `_nm`）时颜色列也不按 Å。颜色量的直方图（`field_value_label`）在表里有一对 `_A` 位置坐标时同口径，别的表一概不变；别的图族的单位规则一个字不动。Å（U+00C5）在 Latin-1 里，脚本选中的字体都有这个字形（`tests/test_ai_data_field_map.py` 用真 worker 选出的字体核 `get_char_index`）。

**2. 用户亲手选的优先**：「空间坐标对一个量」自动改写成平面分布图只用于**规则默认与模型建议**。请求里 `answers` 同时装着用户在右栏选的和前端自动套用的模型建议（`autoPicks`），后端分不出，所以由前端显式标：`setRole('x' | 'y')`（只有右栏的用户操作会调它）写 `answers.axes = "user"`（闭集，只认 `user`），经 `confirmed_from` 进 `picks["axes"]`，`field_pick` 的「点名了 x、y 没点颜色」那条路遇到它直接不改写，按用户选的画（散点）。几条来路的合流点：`finish(plot)` 的建议在 `ai_data_propose` 里经 `merge_suggested` 并进同一个 `ans`（不带 `axes`，仍改写）；前端 `autoPicks` 与用户的选择在同一个 `answers` 里（靠 `axes` 区分）；规则默认没有 `picks`。代价：用户亲选散点之后，右栏没有「颜色」行、也不再给平面分布图备选；把纵轴改回另一个坐标就回到平面分布图（见最后一条）。

**3. HO-15（显微坐标 `x_um` / `y_um` + `intensity`，强度在最前）**：原判据 `expect_default` 是 `x=x_um, y=[intensity]`（强度对一个坐标）。这是一张 5×5 的荧光强度位置网格，现在规则默认给平面分布图（横 `x_um`、纵 `y_um`、颜色 `intensity`），与旧默认不同；我们认为科学上更对。处理：只在 `tests/fixtures/data_figure_cases/roles_holdout.json` 给 HO-15 的 `also_ok` 加一条 `{x: x_um, y: [y_um], group: null}`，`expect_default` 与别的用例不动；`tests/support/data_figure_recommend.py` 把 `field_map` 登记为合法画法（`METHODS`、`ERR_METHODS`、`classify`），否则「规则给出的候选必在合法全集里」的自检会拦。这两个文件是测量用的尺子、不在 `.github/judge-paths.json` 内，但仍请维护者确认这一处判据变化。`tests/test_ai_data_roles_floor.py` 的「已对的不许丢」因此仍成立。

**4. 文案**：候选卡标题「平面分布图」/ Field map；说明「按数值为每个位置着色，直观呈现该量在平面上的分布。」/ Colors each position by its value to show how the quantity varies across the plane.；`field_not_planar`：「平面分布图需要两个坐标均有变化，且几乎每个位置仅对应一行数据；当前数据不满足条件，因此未绘制。」/ A field map needs both coordinates to vary and nearly every position to appear only once. This data doesn't meet those conditions, so no map was drawn.
* **改回坐标就回到平面分布图**：点名的横轴 / 纵轴本身是一对位置坐标（纵轴改成高度后又改回 y 时就是这样）时仍画平面分布图，颜色取点名的列或缺省的那一列（`_picked_pair`）——两个位置互画的散点没有意义，也不算改写用户的选择。

## 修订（2026-12-11）：一句话点名多列——点名的列一起当纵轴，「随 X 变化 / over X / vs X」里的 X 当横轴（`ai_data_recipe._hint_picks` / `_structural_x`、`ai_data_figure._x_from_phrase`）

**问题**（外部评审 2026-12-11，8 句中英文请求 8 句都错）：`plot ctrl, drugA, drugB and drugC against time_h` 画成「ctrl 对 drugA」一条线。`_resolve_roles_raw` 里话中点名的列，纵轴只取第一个、横轴取剩下的第一个；v1 就有的「against / 随…变化」识别没有接到 v2。助手的 `propose_figures(hint)` 又正要求模型把列名写进一句话，所以这是主路径。

1. **先落成 `picks`，再走原来的校验**：`_resolve_roles` 开头由 `_hint_picks` 把话里的点名补成 `picks.x` / `picks.y`（只补没有的键；右栏 / 模型给的 `picks` 一律优先），之后 `multi_y_ok`、「没有横轴就不画多列」的回退、`multi_y_not_drawn` 全部照旧，不另开一条路。
2. **横轴**：`_x_from_phrase` 认列名原文紧跟在关键词后面的写法（列名可以带空格、括号：`Time (min)`、`Sample A`），先认「随 / 横轴是 / 以 X 为横轴 / over / across / as a function of」，再认「vs / versus / against」。`averaged over X`、`across A, B and C`（在列举）不认；`by X` 不认（多半是分组）。文字列不走这里。
3. **没明说横轴**：先看结构上的横轴（日期 > 等距网格 > `design` 线索 > 宽表第一列，与默认横轴同一次序）。它也被点名了就是横轴、不算纵轴。结构上认不出、几列不能同轴、或说的是两列的相关 / 散点（`_PAIR_WORDS`）时不补，照旧「第一列对第二列」。
4. **不能同轴**（单位不同、超过 `MULTI_Y_MAX` 列）而横轴明说了：横轴照认，纵轴只画点名的第一列，不拿第二列去当横轴。分面是另一件事，没做。误差列 / 样本量列与测量值一起点名时不另画成线。
5. **没采纳评审的一条**：「纵轴拿不准时取第一列而不是最后一列」。实测会把身高 / 体重 / 性别这类现在画对的表横纵轴对调。
6. **度量**：`data_figure_bench.py --suite roles --arm rules --cases all` 与 `--suite recommend` 改动前后逐字相同。看护 `tests/test_ai_data_hint_columns.py`（断言推荐那张图实际画的列）。

## 修订（2026-12-11）：按倍数取值的横轴默认画成对数刻度（`ai_data_recipe._geometric_x`）

**问题**（外部评审 2026-12-11 P5，题库 RC-P04A）：剂量 0.001–100 µM 跨 5 个数量级，线性横轴把小的四档挤在最左边不到 1% 的宽度里。模板本来就会画对数横轴，规则从不选。维护者同意做。

1. **判据只看取值、不看列名**，五条全满足：有行数据的小表且横轴是数值；真会画的点横坐标全部 > 0；不同取值 ≥ 4；最大 / 最小 ≥ 1000；相邻对数间距的变异系数 < 0.3。最后一条挡住「随手量到、只是跨度大」的横轴。
2. **含 0 的对照组一律线性**（RC-H09、准则 G-001）：对数轴画不出 0，不许悄悄丢点。评审建议的「对数版当备选并注明 0 对照不画」没做——那仍是丢点；要等「0 对照标在轴外」的模板。
3. **只管趋势一族**（`line_points` / `line_band` / `line_units` / `line_err`，整族刻度一致），**不新增画法码**：码不变，配方 `scale="log_x"`。散点不跟着换：它的拟合线在对数轴上是另一个模型（对 log₁₀x 的直线），不替用户换。
4. **先判再建配方**：不先给对数再让 `validate_recipe` 拒——那会让同组的折线与折线带一起落进 dropped。
5. **响应**：`roles.x_scale`（`log` / `linear`，判据成立时才有）、候选 `values.scale`（非线性才有）；其余响应逐字不变。**改回线性**：依据行上的文字按钮 → `answers.x_scale = "linear"`（闭集；点回对数 = 去掉这个键；不算接管列角色、进幂等键；换了横轴就清掉）。
6. **度量**：`data_figure_bench.py --suite recommend` 规则第一名 32/41 → 33/41，只有 RC-P04A 由错变对，RC-H09 不变；`--suite roles` 逐字相同。看护 `tests/test_ai_data_log_x.py`、`tests/test_data_figure_recommend_cases.py`、`web/src/components/datastudio/dataXScale.test.tsx`。

## 修订（2026-12-11）：XLSX 列名行下面的单位行切掉，单位进轴标题（`ai_data_figure._units_below` / `DataSummary.col_units` / `column_unit`、`read_xlsx(…, units_row)`）

**问题**（外部评审 2026-12-11）：「列名行 + 单位行」的工作表，单位行让每一列都成了「混合」，版式判不出，默认只画最后一列一条线；前面再有一行标题时，`xlsx_header_guess` 遇到单位行直接放弃，报「表头有空列名或重复列名」——用户的表头并没有错。

1. **切单位行**（只在 v2）：列名行像名字、下一条整行都是裸写的单位（空格子不算；括号包着的仍不认）、再下一条里对应的列是数，三条都成立才切（`_units_below`）。第三条是护栏：`M | （空）`（性别 M、数值缺失）是观测，不许当单位行丢掉。`xlsx_header_guess` 不再因单位行放弃，标题 + 列名 + 单位三行的导出读得成。v1 逐字不变。
2. **脚本同源**：运行时函数 `read_xlsx` 多一个可选参数 `units_row`，只在认出单位行时写进脚本；其余脚本逐字不变。公共模块换名，`PINNED_RUNTIME_NAME` 更新。
3. **单位记下来**：`DataSummary.col_units`（文本表与 XLSX 都有；不进 `to_dict`）。轴标题补成 `Time (min)`；几列共用一根轴、没有共同量名但单位行里同一个单位时写 `(a.u.)`，图例不再逐条重复。列名自己带单位时以列名为准；判能不能同轴时，列名末尾括号里的单位（`Mass (g)`）同样算数。合画只在每一份写得一样时才用。
4. **能不能同轴也看它**：`multi_y_ok` / `stack_ok` / `validate_recipe` 的「单位至多一种」改看 `column_unit`（列名优先，其次单位行）——单位行里一列 g、一列 mm 时不再画到同一根轴上。
5. **认得的单位写法变宽**（`_unit_cell`，文本表与 XLSX 共用，只用来认「这一行是单位行」）：`kN`、`mg/mL`、`µM`、`cm⁻¹`、`1/cm`、`mol·L-1` 等，按 `/`、`·`、空格拆开后逐节都得是认得的记号。列名后缀的闭集 `UNITS` 没动。
6. **没做**：括号写法的单位行；XLSX 点行选表头的界面；「某列开头夹着一两格文字就当数值列」（评审的另一条建议）——切掉单位行后已无必要，而它会改动许多表的版式判定。
7. **看护**：`tests/test_ai_data_xlsx_units.py`（父进程与脚本读出同一张表、护栏反例、出图 → 提交整条链）。

## 修订（2026-12-11）：两列是同一个量时画等比例散点 + y = x 参考线（`scatter_identity`、图元 `identity_line`、`ai_data_recipe.same_quantity`）

**问题**（外部评审 2026-12-11 P6-1，题库 RC-P03B / RC-H01）：实测对预测、两种方法测同一批样品、前后各测一次，规则画成折线或散点加拟合线，看不出「差多少」。维护者 2026-12-11 给了 1.0 豁免。

1. **判据 `same_quantity`**（全部满足才认，拿不准照旧）：带行数据的小表、两列都是数值；单位相同，都没写单位时列名里得有同一个词（`SBP_before` / `SBP_after`）；横轴不是按行递增 / 递减；取值范围基本重合、跨度相差不超过一倍；相关系数 ≥ 0.8；至少 6 对。一对位置坐标（`axis_pair`：`x_nm` / `y_nm`、经纬度）不算。表里带着配得上的现成误差列（已汇总的表，`line_err` 用它画误差线）时也不启用，照旧出带误差线的图。
2. **「按行递增就不认」不是在判横轴**：2026-11-22 否决的是「不单调 = 测量值」。这里只是多一道不认的护栏，排好序的对照表会照旧画，不会因此换横轴。
3. **画法**：等比例坐标轴、两轴范围与刻度相同、灰色 y = x 线；排第一，同时不再给折线类（G-018）。参考线进数据核对。只有线性刻度的写法。公共模块换名（多 `identity_limits`）。
4. **没做**：评审建议在图角标 R² 与 RMSE——图里不写自动加的说明（2026-11-17）。配对连线（P6-2）要把前 / 后两列转成长表，等重复测量列那条（`stack_x` 一类的字段）合入后再接。
5. **度量**：`--suite recommend` 规则第一名 32/41 → 34/41（RC-P03B、RC-H01 由错变对），被推荐的 forbidden 画法 1 → 0；`--suite roles` 逐字相同。看护 `tests/test_ai_data_identity.py`。

## 修订（2026-12-11）：宽表里的重复测量列合并成均值 ± 标准差（`ai_data_recipe.replicate_columns`、`FigureRecipe.stack_labels` / `stack_x`）

**问题**（外部评审 2026-12-11 P4）：`Time, Control_1..3, Inhibitor_1..3` 默认只画前三列、各一条线，看不出处理组；`conc, rep1..3` 同样画成三条线。此前的原则是不凭列名认重复。维护者 2026-12-11 同意按列名认，条件是：序号连续、单位相同、数值范围相近；依据里写明；可一键改回。

1. **判据**（全部满足才认，拿不准一律照旧逐列画）：带行数据的小表；除横轴外每一列都是数值列且都有重复序号（`Control_1`、`Control-1`、`Control (1)`、`Control rep1`、`Control R1`，以及 pandas 给重名列改的 `Control, Control.1`）；序号从 1 起连续、每个条件至少两列；各条件的列连着排、单位相同；一个条件内各列中位数之比不超过 5（有正有负时看是否落在彼此的取值范围内）。
2. **明确不认**：只有一个前缀而名字没说是重复（`sample_1..5` 更可能是五个样品）；`PM10` 这类连写的数字；`x_1, y_1, x_2, y_2` 与 `strain_1, stress_1, …` 这类成对的坐标。真正重名的 XLSX 表头仍按原样报错。
3. **不另开管线**：先用 `apply_stack` 把几列转成长表（多带横轴列与条件名两项），再走同一个 `default_candidates`，所以折线带、均值 ± SD、分布和对数横轴都是现成的；最后把「从哪几列转来」写回配方、对着原表重新校验。没有一种画得了时回退到逐列画。公共模块换名，`PINNED_RUNTIME_NAME` 更新；没用到的脚本逐字不变。
   有横轴时，某个条件在某一行的几次重复全空，长表里留一行空值（线在那里断开，不把两侧连起来）；单位行里几列共同的单位进合成纵轴的标题。
4. **谁说了算**：右栏改了纵轴 / 分组 / 横轴 → 照用户的。一句话里点名的列恰好是几个条件的全部列 → 只画这几个条件；只点了一个条件里的一部分 → 就画那几列。「读懂数据」把每列都判成测量值时，不因此拆回逐列画。
5. **响应**：`roles.replicates`（`{groups: [[条件名, [列名…]], …]}`）、候选 `values.replicates`；`facts` 按条件报组数与每组 n；横轴不是值的那一行只报一次。**改回逐列画**：依据行上的文字按钮 → `answers.replicates = "off"`（闭集；点回 = 去掉这个键；不算接管列角色、进幂等键）。
6. **度量**：`--suite roles` 与基线逐字相同；`--suite recommend` 的变化只来自对数横轴那一条（RC-P04A 由错变对）。看护 `tests/test_ai_data_replicates.py`、`web/src/components/datastudio/dataReplicates.test.tsx`。

## 修订（2026-12-12）：每行是一个整体、几列是它的组成部分时画堆叠柱（`composition` 族开始出图、`ai_data_recipe.composition_columns`）

**问题**（外部评审 2026-12-11 P6-3，用例 `layout_cases.json` 的 LC-15、题库 RC-P05A / H04）：物相组成、细胞类型占比这类表（`sample, anatase_%, rutile_%, brookite_%`，每行合计 100）被画成「某一相当横轴、另一相当纵轴」的折线，没有意义。构成族的资格规则早已写好，只缺模板。维护者 2026-12-11 给新画法 1.0 豁免。

1. **判据**（全部满足才认，只看取值、不看列名）：带行数据的小表、宽表；恰好一列文字，每行一个不重复的名字，其余 2–`MAX_COMPOSITION_PARTS` 列全是数值列；至少 2 行，每格都有数、都不为负；每一行各部分之和**都**等于 100 或**都**等于 1（容差 2%）。拿不准照旧。
2. **谁说了算**：右栏点名了任何列角色、或话里点名了列 → 照用户的，不改画构成图。
3. **画法**：`stacked_bar`（堆叠柱，排第一）与 `grouped_bar`（同一整体的各部分并排，堆叠柱中间的段难比较时用）；`composition` 进 `RENDERABLE`，只实现宽表一种写法（一个类别列 + 几个部分列，一层、线性坐标）。长表写法（值列 + 部分列）规则有、模板仍没有。
4. **数据核对**：每个部分一组柱，按（底，高）逐项核；堆叠柱每一段的高就是表里那一格（算原始数据）。脚本画完后把每根柱的高按表里的数原样设回——matplotlib 按同一组第一根柱的底换算高度，叠在上面的段会差在最后一位，核对会误报。
5. **公共模块**多 `composition_data` / `composition_bars`，换名，`PINNED_RUNTIME_NAME` 更新；别的图脚本逐字不变。统计词表里 `composition` 族、`stacked_bar` / `bar` 图元原本就有，统计代理不用重新部署。
6. **度量**：`--suite layout` 23 / 27 对（LC-15 由错变对）；`--suite roles` 与基线逐字相同；`--suite recommend` 只有画法状态一行变化（RC-P05A / H04 带着题库的长表列角色，仍要长表写法）。看护 `tests/test_ai_data_composition.py`。

## 修订（2026-12-12）：几列单位不同、或有的是比例有的不是时上下分格（`ai_data_recipe.panel_columns`、`FigureRecipe.panels`）

**问题**（外部评审 2026-12-11 P6-4，用例 LC-14、题库 RC-H06）：训练日志（`epoch, train_loss, val_loss, train_acc, val_acc`）默认只画前三列，损失与准确率挤在同一根纵轴上；单位不同的两列（mM / pM）被双轴判据拦下、只画第一列。规则早就说「量纲不同的量要分面」（`dual_axis_unsupported`），只缺画法。维护者 2026-12-11 给新画法 1.0 豁免。

1. **判据**（只看列名里的单位与取值，从紧）：① 每列都认得出单位、单位不止一种 → 按单位分格；② 每列都认不出单位、有的列全部取值在 [0, 1] 里、有的不全在 → 分两格。2–3 格、2–6 列；只有一部分列认得出单位不分。**「取值范围相差 10 倍」不进判据**：同一个量的几条宽表曲线（光谱、几个处理）量级本来就可能差很多，拆开反而看不出比较。已知代价：没有单位、一列在 [0, 1] 内一列越过 1 的同一个量（吸光度）也会被拆成两格——仍各自完整、数值不错，用户在右栏去掉一列即回到单轴。
2. **表**：带行数据的小表、宽表，第一列是有序横轴（数值严格递增或日期），其余全是数值列。纵轴 = 其余各列，或右栏勾的其中 2 列以上；横轴没点或点的就是第一列、不分组；话里没点名别的列。回传的就是这组角色（或「读懂数据」自动套用同样的建议）时仍分格。
3. **配方**：`FigureRecipe.panels`（与 `y` 等长的格号）只由规则写，模型写不出（不在 `_RECIPE_KEYS`）；只给趋势类，不带分组 / 分面 / 个体 / 误差列 / 把列当分组 / 只画几个水平，线性或对数横轴（`_panel_problems`）。双轴判据按格判：同一格里单位不能不同。响应的候选 `values.panels`。
4. **模板**：`_render_trend` 的分格分支（`plt.subplots(k, 1, sharex=True)`），每格的纵轴标题是那一格几列共同的量名 / 单位，横轴标题只在最下面一格，一格里不止一列才有图例。图元标签与单轴多 y 相同，数据核对不用新分支；不分格的趋势脚本逐字不变，公共模块不变（`PINNED_RUNTIME_NAME` 不动）。
5. **单位表**加 `pM`（与 `nM` 同类）。
6. **度量**：`--suite layout` 24 / 27 对（LC-14 由错变对）；`--suite recommend` 只有 RC-H06 由错变对；`--suite roles` 与基线逐字相同。看护 `tests/test_ai_data_panels.py`。

## 修订（2026-12-13）：用户确认是同一批对象后画配对连线（`paired` 族开始出图、`pick_pairing`、`ai_data_recipe._pairing_unit`）

**问题**（外部评审 2026-12-11 P6-1，题库 RC-P01A）：同一批小鼠给药前后各称一次的长表（`subject_id, timepoint, weight_g`），只能画成两组独立的点 + 均值，看不出每只小鼠各自的变化。配对族的资格规则（`unit="required"`、`paired_unconfirmed`、`paired_incomplete`）早已写好，只缺模板与确认入口。维护者 2026-12-11 给新画法 1.0 豁免。

1. **不猜**：表的形状像配对（类别列恰好两个取值；某一个编号列里每个编号在每个取值下至多一行，且至少 `MIN_PAIRS` = 3 个编号两个取值都有）只用来**问**：新问题码 `pick_pairing`（选项 `design_independent` / `design_paired`、还不确定）。懒模式照常替用户答「还不确定」，默认画法逐字不变；右栏「需要你确认」多一行「配对测量」，选「是」才发 `answers.design = "paired"`（`confirmed_from` 产出 `Confirmed("paired", …)`；没点个体列时取 `_pairing_unit` 认出的那一列，几个编号样的列也不会落到「先问个体列」再被懒模式答成不确定）。不走懒模式的调用方（Codex 插件的 `propose`）照常先收到这道选择题（`kind: "ask"`）。
2. **一句话里说「同一批」**：维护者 2026-12-13 裁决算确认，但只认应用里用户亲手打的那句话。`hint` 现在只有 Codex 插件的 Agent 在写，不能当确认；另开 `user_text`（请求体字段）：只由应用数据页填（用户在这份文件的输入框里发出的最后一句话），插件不传、不进任何模型请求。`ai_data_recipe.said_paired` 用闭集短语判（「同一批 / 配对 / same mice / paired」等），话里有任何否定字、疑问（问号、「是否」「吗」、whether / if）或「独立」就不算——宁可再问一次（「不要配对」「是否配对？」都不能当确认）。它只当作替用户答 `pick_pairing`：表的形状认不出配对不生效，`answers.design` 明确给了以它为准；响应的 `defaults` 报 `{"question_code": "pick_pairing", "answer": {"design": "paired"}}`，前端据此把右栏那一行显示成「是」，之后照这个答案发、可改回。不加新文案。
3. **画法**：`paired_lines`（每个对象一条灰线连起两个条件下的值 + 原始点 + 每个条件的均值短线），确认后排第一，原有的比较类备选照旧排在后面。只缺一个条件的对象只画它那一个点、不连线。`paired` 进 `RENDERABLE`；族的图元有意收窄成 `paired_lines` / `points` / `hline_summary`（箱线、误差线叠在两个条件上会遮住连线）。`paired_incomplete` 放宽为「每个对象每个条件至多一个值、至少 3 个完整对象」。
4. **只做长表**：宽表（`patient, SBP_before, SBP_after`，LC-12）要先转长表并带个体列，现在不做，那一条仍是「按裁决待用户确认」；三个及以上条件仍走重复测量（`line_units`）。
5. **数据核对**：每条连线、全部原始点、均值短线都逐项核。公共模块多 `paired_data` / `paired_points` / `paired_segments` / `paired_cells`，换名，`PINNED_RUNTIME_NAME` 更新；别的图脚本逐字不变。
6. **度量**：三套评测（`layout` / `recommend` / `roles`）与基线逐字相同（没确认时不变）。看护 `tests/test_ai_data_paired.py`、`web/src/components/datastudio/dataStageConfirm.test.tsx`。

## 修订（2026-12-13）：右栏「数据排布」——用户点选「每列是一组」/「每两列是一组 x / y」（`answers.wide`、`ai_data_recipe.wide_options`、`FigureRecipe.stack_xs`）

外部评审 2026-12-11 P7，维护者裁决：**只加选项，不自动改**。

1. **入口**：横轴下拉末尾一组「数据排布」，两项「每列是一组」（`groups`）/「每两列是一组 x / y」（`xy_pairs`）。不加新行；后端在 `roles.wide_options` 里给出此刻能选的几项（形状判据：`wide_groups` = 每一列都能当分组，`xy_pairs` = 偶数列、2–6 对、全是纯数值列、横轴几列与纵轴几列各自单位至多一种；只看形状、不看列名），都不能选就不出这一组，响应逐字照旧。
2. **生效**：`answers.wide` 是闭集，别的值当没给；形状不成立当没点。选了就让开四条按形状自动认的捷径（重复测量 / 构成 / 分格 / 平面场），算接管列角色（不再起「读懂数据」）。前端选它时清掉横轴 / 纵轴 / 分组与它们绑定的键；之后换任何一个列角色就去掉 `wide`，回到按列选。
3. **每列是一组**：等于「不要横轴 + 全部列当纵轴」，走既有「把列当分组」。
4. **每两列是一组 x / y**：转成长表（横轴、值、哪一对），用同一个 `default_candidates` 出趋势 / 散点（按对分组），再把 `stack` / `stack_labels` / `stack_xs` 写回配方、对原表重新校验。`apply_stack` 多一种按对转换的写法（横轴那一格不是数的点不进长表，纵轴空着的留空值让线断开），公共模块换名、`PINNED_RUNTIME_NAME` 更新；别的图脚本逐字不变。长表横轴列名：几个横轴列去掉重复序号后同名就用它（`strain_1..3` → `strain`），否则 `x`。
5. **没画的计数**：按原表逐对数——纵轴有数、横轴不是数记 `x_not_a_value`；散点的横轴有数、纵轴空着记 `y_missing`；两格都空是这一对比别的对短，不算。每行只记第一个原因，`candidate_facts` 的跳过数与它同一份。
6. **度量**：`recommend` / `roles` 与基线逐字相同；`layout` 默认判定不变（LC-09、LC-18 仍「错」，裁决就是不自动改），两条都接上点选后的期望并量过：都对。看护 `tests/test_ai_data_wide.py`、`web/src/components/datastudio/dataWideLayout.test.tsx`。

## 修订（2026-12-13，同日）：「读懂数据」判出数据排布、两边都同意就自动套用（`layout` → `answers.wide`）

维护者 2026-12-13 改判：**自动套用**（取代上节「不自动改」；没连 AI 时行为与上节逐字相同，仍只在下拉里给选项）。

1. **模型怎么说**：「读懂数据」的回答多一个可省略的 `layout`（`"groups"` / `"xy_pairs"`）；提示词说清两种排布各是什么样、普通的表与拿不准都不写。取值不在闭集里只丢这一项，不拖垮整份列角色回答（与 `script` 同理）。提示词变了，`PROMPT_VERSION` 跟着变，旧缓存自然失效。
2. **两边都同意才采纳**（`ai_data_roles._wide_of`）：模型说了，**且**形状判据 `wide_options` 也认，**且**没有夹文字格的处理规则，**且**模型没有同时只选部分列或点名横轴 / 分组（排布会把整张表画进去、丢掉这个选择，那时照旧给列选择，Codex #2845 P1）；「每列是一组」的形状判据很宽（全是数值列就算），另要求至少三列（两列的表也可能是同一批样品的两种测法，规则的成对散点 / y = x 更稳；真机跑分 RC-P03B 误判过）、且表里没有逐行单调的列（像横轴的列在，宁可照旧）。采纳后建议里只带 `answers.wide`（排布本身就定了横轴 / 纵轴 / 分组），不再另带列选择与 `x_measure`。
3. **前端套用**：与别的建议同一条路——用户没动过列角色 / 排布就直接套用并记进 `autoPicks`；动过就只留给「试试建议」。排布算列角色：用户自己在下拉里选的排布挡住自动套用。
4. **依据行写明、一键改回**：生效的排布就是自动套用写进去的那一种时，依据行加一句「已由 AI 识别为每两列一组 x / y。」（或「已由 AI 识别为每列一组。」），行内按钮「改为手动选列」去掉 `answers.wide`；`autoPicks.wide` 留着，同一份建议不再自动套第二次。用户自己选的排布不出这一句。
5. **度量**：`--suite layout --real` 新增模型臂（连了 AI 的用户最终看到的第一张图）：版式 27 条按期望判（按裁决要点选的取点选后那一份），推荐 41 张普通的表只看有没有误判出排布、误套用后第一张图还对不对。结果记在 PR 里。看护 `tests/test_ai_data_wide_auto.py`、`web/src/store/dataFigureWideAuto.test.ts`、`dataWideLayout.test.tsx` 依据行两例。

## 修订（2026-12-14）：自动 x / y 排布须核对实际列映射

`layout: "xy_pairs"` 只表示排布类别，不代表模型确认了每对列。模型必须给出完整的 `xy_pairs: [[横轴列名, 纵轴列名], …]`；
`ai_data_roles._wide_of` 逐对核对它与 `ai_data_recipe.xy_pairs` 实际采用的相邻列及轴向是否一致。缺失、不完整、列序或轴向不符时，
不发送 `answers.wide`，其它列角色建议照常；不修改手动入口，不重排列，不把同单位当作配对证据。
合成对照验证分列的前后测量不会被自动当作相邻对，而正常交替的应力／应变列仍能自动套用；判定看列身份，不只看图型。

补（2026-12-14，真机评测）：`xy_pairs` 的选列核对改由 `ai_data_roles._xy_pairs_of` 单独判。走 ChatGPT 登录的真模型评测里，
LC-09（三对应力／应变列）6 次 + 3 次一次没套上：模型把 strain 列标成横轴、或点名全部应力列，`interpret` 按角色推出的选择
（横轴 strain_1、纵轴只剩应力列）被「只选部分列 / 点名横轴」那条（Codex #2845 P1，为「只比 Vehicle 和 Low dose」设）当成了部分选择。
现在只拦与配对不一致的选择：模型原话与推出的选择里，横轴只能是各对的横轴列、纵轴只能是各对的纵轴列（或全部列）、不许有分组；列角色也须一致（纵轴列是测量值，横轴列是测量值 / 横轴量 / 时间，Codex #2926 P1）；
模型自己点名纵轴时必须正好是全部纵轴列（或全部列），少几对 = 用户只要其中几组，照旧给列选择。模型原话也核对，校验时被丢掉的
不合规选择（例如只点一对）不再被放过。「每列是一组」的判据不变。看护 `tests/test_ai_data_wide_auto.py`。

## 修订（2026-12-13）：那句话里明说「看分布」就按看分布排（`ai_data_purpose.said_purpose`）

外部评审 2026-12-11 P8 量过上限：让模型挑配方最多只多对 1 条（推荐集 36 → 37 / 41），唯一能补回的是 RC-P02B（「想看每组数值的分布形状」，每组 200 个值）。维护者 2026-12-13 按建议：不接模型挑配方，这一条用规则补。

1. **只认明说**：那句话里有「分布」/「直方图」/ distribution / histogram 才算；「平面分布」「空间分布」是位置上的量，不算；同一分句里这个词之前带否定说法（「不用 / 不要 / 没有 / 别看 / 无需……」）或「是否」的不算；「不同」「分别」「非正态」这类普通词不算否定（Codex #2845 P2）。只认这一种目的。
2. **与点选同一档**：没点 `answers.purpose` 时用它，`purpose.source` 记 `user`（12-13 维护者：用户自己打的话算确认），走既有 `resolve` / `reorder`——纯重排，不新增 / 不复活备选；每组值太少、箱线 / 小提琴已被规则拿掉时照旧不重排（RC-P02A 不变）。
3. **度量**：推荐集规则臂 36 → 37 / 41（RC-P02B 改为箱线 + 点；RC-P07B 同句式也改为箱线 + 点，仍在可接受之列）；版式集、roles 集与基线逐字相同。看护 `tests/test_ai_data_purpose.py`。

## 修订（2026-12-14）：助手输入框拖入项目外的数据文件 = 复制进项目 `data/` 再 `@`（`POST /api/data/import`）

1.0.0 验收 F29（#2918）：没选图时把数据文件拖进助手输入框，放下区亮起、松手后什么都没有。维护者 2026-12-14 选 B：项目外的数据文件先**复制进项目**，再按项目里的文件 `@` 它。

1. **新端点只做本地复制**：`POST /api/data/import?name=<文件名>`，body 是原始字节；不经过任何模型、不上传、不起 worker（用户附上的数据 AI 一律不读：这条链路上没有 AI 调用，内容也不交给别的模块）。会话认证走全局 guard。
2. **只写项目根下的 `data/`**（不存在才建；`data` 是个文件或链接就拒收）。数据发现本来遍历整个项目（`discover.walk_files`），`data/` 只是科研项目里最常见的约定位置，不是第二套数据目录。客户端不能指定目录，`name` 只取 basename 并清洗（与素材导入同一道清洗）。
3. **按内容判是不是数据，不认后缀**：判据只有 `ai_data_figure` 那一份——`sniff_content_kind`（与 `table_kind` 的内容嗅探同一套 `_sniff_uncached`，只是不拒隐藏临时名、不缓存）；嗅探不认、而用户给的后缀是文本表后缀时，整份按那个后缀 `read_text_table` 一遍，至少两列才收。判不出 415 `data_import_not_data`，一个字节都不留。最终扩展名由内容决定，用户给的是同类别写法才沿用。
4. **同名不覆盖**：同名（不分大小写、NFC）异内容改 `名 (2).ext`；同名同内容复用已有那份（200，`reused`）。
5. **大小上限沿用素材导入的 100 MiB**（整份字节在内存里过一遍：验证 + 哈希 + 写盘）。比读表自己的 `MAX_BYTES`（500 MiB）严：更大的表放进项目文件夹或关联数据文件夹即可；超限 413 `data_import_too_large`。
6. **原子落盘**：先写隐藏临时文件（`atomicio`）、验证，再用硬链接放到最终名（目标已存在由内核拒绝）；不支持硬链接的文件系统退到 `atomicio.publish_file`。失败路径不留临时文件。
7. **前端**（`AiPanel.addLooseFiles`）：位图进矢量助手的参考图；其余**一律**调本端点（不按「同名 + 同字节数」猜项目里哪一份是它——浏览器的 `File` 没有路径，同名同大小也可能内容不同；内容相同的由后端复用已有那份），成功后重读清单、把 `@<相对路径>` 接进输入框并说一句「文件已复制到项目的 data 文件夹。」；复制不成才说「未能复制到项目文件夹，请手动放入后用 @ 选入。」。拖入那一刻就定下项目（`currentProjectId()`，先于任何 `await`），中途切项目则整批作废、一个字节都不写。JSON Lines（`.jsonl` / `.ndjson`）按后缀 + 读得出表收（嗅探刻意不认 `{` 开头）。
8. 错误码：`data_import_too_large`(413，`limit_mb`) / `_not_data`(415) / `_empty`(400) / `_not_writable`(403) / `_disk_full`(507) / `_write_failed`(500) / `_name_exhausted`(409)，中英文案齐全（`tests/test_error_codes.py` 看护）。看护用例：`tests/test_data_import.py`、`tests/test_project_folder_moved.py`、`web/src/components/ai/assistantDataChat.test.tsx`。

## 修订（2026-12-15）：读懂数据笼统的选列不推翻规则按取值认出的结构，也不丢自己判成测量值的列

真机评测（ChatGPT 登录 = 产品 `sub:codex` 路径，luna / sol 各 68 表 × 3）里，连了 AI 反而比规则臂差的三条都出在 `ai_data_roles.suggest` 采纳模型选列这一步：

1. **按取值认出的结构不被笼统说法推翻**（`_objective_layout`）：规则默认（问到的项都按「拿不准」）认出了每行合计 100 的构成（`composition_default`），或两列是同一个量的两次测量（`same_quantity`，且模型点的纵轴不多于这一对）时，模型的 `x = "none"` 与多列 `y` 不采纳——按列比较会丢掉这层关系（LC-15 物相组成、LC-13 实测 vs 预测被改成 points_mean）。三列以上的重复（HO-17 rep1 / rep2 / rep3）照旧采纳「把列当分组」。
2. **不丢模型自己判成测量值的列**（`_drops_own_measures`）：模型点的多列纵轴比规则默认少，而少掉的列模型自己也判成 `measure`、话里也没点名——自相矛盾，不采纳这个子集（LC-14 loss + acc 四列，sol 只点两列 loss）。少掉的列被判成误差 / 其它 / 备注等别的角色 = 有理由，照旧采纳。
3. **度量**：规则臂三套基准（roles / layout / recommend）与基线逐字相同；真模型版式集 luna 72 → 78 / 81、sol 69 → 78 / 81，判错 0（剩下 3 次是按裁决待用户确认的 LC-12），推荐集误套用 0 / 123。看护 `tests/test_ai_data_roles_keep_structure.py`。

## 修订（2026-12-15）：话里明说看占比时把计数换算成占比画（`ai_data_purpose.said_share`、`ai_data_recipe.share_default`、`FigureRecipe.whole` / `one_whole`）

评审 RC-P05A（5 类细胞计数，「各类细胞占总体的比例」）与 RC-H04（各组阳性数 + 样本总数，「各处理组阳性所占的比例」）的规则第一名是 ECDF：计数本身看不出是部分还是整体，同形状的 RC-P05B（互不相干的菌落计数）要的是排名。维护者裁决（2026-12-15）：

1. **闸门是那句话**：只有话里明说「占比 / 所占 / 比例 / 构成 / 组成 / proportion / share / fraction / composition」（同一分句里前面带否定或「是否」的不算，判法同 `said_purpose`）才换算；不加界面上的看图目的选项，`PURPOSES` 不变。话里没说的表逐字照旧。
2. **两种形状，只看取值**（`share_default`）：一列每行唯一的名字 + 一列非负计数（合计 > 0，2–`MAX_COMPOSITION_PARTS` 行）→ 一根 100% 的柱，每行一段（`one_whole`）；一列名字 + 两列非负数、每行都是「一列 ≤ 另一列」且大的一列 > 0 → 每行一根柱，分「部分」与「整体 − 部分」两段（`whole` = 大的那一列）。名字重复 / 缺格 / 负数 / 部分超过整体 / 还有别的列 / 右栏点了别的列 = 照旧。**只认计数**：取值都是非负整数；已经是构成（每行合计 100 / 1，`composition_columns`，照构成图原值画）、名字说自己已是比例 / 百分比 / 比率（`%`、`pct`、`ratio`、`rate`、`比例`、`率`……）、或是误差列（`error_columns`，均值 + SD）的表不换算——话里的「比例」常是在描述这一列本身（Codex #2953）。
3. **不加新文案**：补出的那段叫「整体列名 − 部分列名」（如 `total − positive`），一根柱的刻度名是计数列名、纵轴「计数列名 (%)」（部分 + 整体时纵轴「整体列名 (%)」），都由列名拼；界面「依据」一行：一根柱用现有的「按 N 个数值绘制」，每行一根柱照旧。
4. **配方事实**：`whole` / `one_whole` 只由规则写，模型写不出（`_RECIPE_KEYS` 没有这两个键）；`validate_recipe` 核形状（构成族、单个 `y`、有 `x`、不给 `group`、整体是另一个数值列）与取值（同第 2 条）；模板 `_render_share` 与核对期望值走同一个运行时函数 `share_data`。
5. **度量**：推荐集规则臂第一名 37 → 39 / 41（P05A、H04 改对；P05B、H08 不变）；roles / layout 两套基准与基线相同。看护 `tests/test_ai_data_share.py`。

## 修订（2026-12-15）：数值矩阵多给一张热图备选（`matrix` 族开始出图、`ai_data_recipe.heatmap_columns`、`ai_data_said.said_heatmap`）

评审 RC-H07（12 个基因 × 6 个样本的表达矩阵）要的是热图，模板一直没有。维护者裁决（2026-12-15）：热图**只作备选**；话里明说「热图 / 热力图 / heatmap / 矩阵 / matrix」（否定与「是否」同 `said_purpose` 判法）才排第一。

1. **形状只看取值**（`heatmap_columns`）：带行数据的小宽表，恰好一列文字、每行一个不同的名字；其余 `HEATMAP_MIN_COLS`（4）–`MAX_MATRIX_COLS` 列全是数值、每格都有限；`HEATMAP_MIN_ROWS`（6）–`MAX_MATRIX_ROWS` 行；不是每行合计 100 的构成、没有误差列、列名后缀里的单位至多一种。缺格 / 名字重复 / 用了 `cells` 规则 / 确认过配对或重复测量 / 右栏点了别的列 = 不给。用例集 131 张表里只命中 RC-H07 与 HO-26（run1–run4 四次重复，先问一题、点完才会多出这一张）。
2. **放在哪**（`default_candidates` → `_with_heatmap`）：追加在常规备选之后，满 `MAX_CANDIDATES` 张就顶替最后一张；话里明说才放第一。没有那句话时 RC-H07 的规则第一名仍是 `points_mean`（热图在第 4 张）——这是裁决的取舍，不是遗漏。
3. **只由规则写**：`matrix` 进 `RENDERABLE`（有模板），同时进 `RULE_ONLY_FAMILIES`：模型写的这一族配方解析时按 `not_renderable` 丢掉，告诉模型「哪些族能画」的资格表里也标成不能画。`dot_matrix` 仍没有模板（`_check` 只认单层 `heatmap`）。
4. **画法**（`_render_matrix`，运行时函数 `matrix_data`）：原值上色，不聚类、不标准化、不改行列次序；第一行在最上面（反转纵轴，不翻数据，核对的色阵按行展开）；亮度单调的顺序色图 viridis（sciviz G-022），色阶取数据最小 / 最大——G-023 要求发散色图的中点由语义确认，不凭有负数就发散。色条标题只在各列单位一致且认得出时写单位。
5. **文案**：卡片标题「热图」/ Heatmap、理由一句（维护者 2026-12-15 认可）；界面「依据」一行对热图不显示（现成句子说不准格子数，不加新句）。对称矩阵（`layout == "matrix"`，`matrix_unsupported`）不在这次范围。看护 `tests/test_ai_data_heatmap.py`。

## 修订（2026-12-17）：行与列是同一组的方阵画热图（`ai_data_recipe.square_matrix`、`FigureRecipe.matrix_kind`）

上一节把对称矩阵（`layout == "matrix"`：首列的名字正是其余列的表头）留在范围外，这种表一直回「这种方阵形式的表暂时画不了。」（`matrix_unsupported`）。维护者裁决（2026-12-17）：

1. **认法只看取值**（`square_matrix`）：带行数据、不是大表；恰好一列文字、每行一个不同的名字、名字集合等于其余列的表头、行数 = 列数；`SQUARE_MIN_VARS`（3）–`MAX_MATRIX_COLS` 个变量；每一格都有限。认不准 / 用了 `cells` 规则 / 确认过配对或重复测量 / 右栏点了别的列 = 照旧回 `matrix_unsupported`。
2. **只有这一张**（`default_candidates` → `_square_heatmap`）：方阵没有别的画法，热图就是唯一的备选，第一张即推荐；不看那句话。
3. **两种**（`matrix_kind`，只由规则写，模型写不出）：对角线全 1、所有值在 [−1, 1]、关于对角线对称（容差 `_CORR_TOL`）= 相关系数矩阵（`heatmap_corr`）——0 有确定含义（不相关），满足 G-023 的「中点由语义确认」，用红蓝发散色 `RdBu_r`、色阶固定 −1..1、0 为白；其余方阵（距离、共现次数……）= `heatmap_square`，与上一节相同的 viridis、色阶取最小 / 最大。两种都画正方格；列按行的顺序排，对角线落在对角线上。`matrix_kind` 为 None 的热图脚本与上一节逐字相同。
4. **文案**：卡片标题沿用「热图」/ Heatmap；理由各一句（维护者 2026-12-17 认可）；界面「依据」一行同样不显示，预览时同样收起右栏横轴 / 纵轴。
5. **度量**：推荐集新增 RC-H10（相关系数矩阵）、RC-H11（距离矩阵），规则臂第一名 39 / 41 → 41 / 43（两条新用例都对，原有各条不变）。看护 `tests/test_ai_data_square_heatmap.py`。
6. **格内标数值**（维护者 2026-12-17 Desk 裁决，agy 补审提出：小方阵只靠颜色，灰度打印分不出正负）：方阵每格写出原值——相关系数两位小数；其他方阵全是整数就不带小数，否则按最大绝对值的量级取 0–3 位；负号用 U+2212；字色按格子底色的相对明度取黑 / 白，字号取图里最小一档（`min_font_pt`）。排版定了以后量：任一个数字宽过格子的九成就一个都不标（如 14×14）。只加在 `matrix_kind` 不为 None 的脚本里，「名字列 × 样本列」热图逐字不变；色标不加标题（图内新增文字要另定）。

## 修订（2026-12-21）：XLSX 的读表上限按本机内存算（`xlsxread.max_cells` / `max_unzipped`）

改 2026-11-19「大表」修订里「XLSX 永远只认小表（5 MB / 10 万行）」与压缩包成员数 1000 的上限。维护者 2026-12-21 Desk c-65cd71fba6（成员数）、c-2848683918（大小）、c-8568350688（文案）。

1. **为什么**：12-21 维护者定「不写死伤体验的上限，先实测真实约束」。CSV 走流式读能到 500 MB，XLSX 却卡在 5 MB：10 万行×10 列的普通工作簿有 8.3 MB 就被挡掉；带很多图表的工作簿（1241 个成员、解压后 6.4 MB）被成员数上限整本拒读——检查时压缩包目录已经读完，这一条不防任何东西。
2. **实测**（XLSX 只能整本读进内存）：10 万行×10 列 3.9 s、峰值 246 MB；40 万行 13 s、873 MB；100 万行 35 s、2.1 GB——每格约 210 字节。
3. **做法**：预算 = 物理内存的 1/4（`MEMORY_SHARE`；读不到按 8 GB）。格子数（行 × 补齐后的列）上限 = 预算 ÷ 220 字节（16 GB 的机器约 1950 万格）；文件字节数与解压后总大小（防压缩炸弹）上限 = 预算本身。成员数不设上限。列数仍是 64（`data_too_wide`，另议）。生成的脚本内嵌的是同一份 `xlsxread`，读表用同一个预算。
4. **超出时**：统一报 `data_xlsx_too_large`，文案改成带出路的一句「这个 Excel 文件超出了本机可读取的大小，请另存为 CSV 后再选择。」（维护者定稿；其他语言照译）。CSV 的大表路径不变。
5. 看护：`tests/test_ai_data_profile.py`（预算按内存、格子 / 字节两种超限、10 万行以上照读、成员多照读）。

## 修订（2026-12-21）：有证据的矩阵表热图排第一、热图允许空格子（ADR 0247 P2；维护者 Desk c-36d7fbfabc）

改 2026-12-15 那条「热图只作备选」的两处，其余照旧：

1. **排第一**（`_matrix_first`）：数值列是读表按合并组名编号的几组重复（`numbered_replicates`：`PBMC · 1`…`PBMC · 5`、`HL-60 · 1`…），且行数多于 `ROW_GROUPS_MAX`（当不了「每行一组」）时，热图排第一。没有这份编号证据的「名字 × 数值」表（RC-H07 那种）照旧只作备选——单凭行数或基因名不认（ADR 0247「只有一种合格且有语义证据才自动定」）。同时能当「每行一组」的表（行数不多于 `ROW_GROUPS_MAX`），第一张是组间比较，热图照常追加在后面，由用户在备选里点。
2. **空格子留白**（`heatmap_columns`）：原来有一格缺就整张不给；现在允许缺格，每行、每列至少一个数，不许 ±inf。运行时 `matrix_data` 本来就把缺格记成 NaN，`pcolormesh` 不给它上色；核对的色阵照样按行展开（NaN 那一格两边一致）。
3. 文案不变（卡片标题仍是「热图」，不另加缺格说明）。看护 `tests/test_ai_data_row_groups.py`。

## 修订（2026-12-23）：拿不准时把另一种理解也画成备选（`_with_other_reading`、`Reading`；维护者「可以，开始做吧」）

公开数据考卷里，规则单臂画错的表多半是**理解错了哪列是什么**，而几张备选都建在同一种理解上，用户没有对的可点。改法是多给备选，不改推荐：

1. **什么时候给**：单份小表、没有逐格处理规则，且回答里没有横轴 / 纵轴 / 分组 / 排布 / `x_measure`（用户没点过、AI 也没判过）。规则其实有把握的不给：已画 y = x 参照线、纵轴配着现成误差列。
2. **给哪两种**（`READINGS`，闭集）：`groups` 每列是一组（`groups_reading`：选得了，且没有排好序的列、没有一部分是整数编码、各列绝对值中位数相差不到 10 倍）；`first_result` 第一个测量列当纵轴（`first_as_result`：排好序的、带设计线索的、整数编码的不算）。各取该理解下的首选一张，配方与已有备选相同就不给；紧跟在推荐后面，推荐与其余备选逐字不变。
3. **点它** = 换成它的 `answers` 重新出图，右栏与依据跟着变，不是只换预览；之后反过来给一张 `columns`（规则原来的选列）好换回去。
4. **「每列是一组」放宽一处**：编号列（`id_like` / 行号 / 重复号）不算一组，也不再挡住其余各列。右栏那一项同步可选。
5. **实测（规则单臂，不连 AI）**：公开基准 90 张，推荐对的 67 → 67，推荐或备选里有对的 74 → 77，一张没有对的 15 → 12；60 张考卷的开发集 5 张画错的里有对画法的 0 → 2，**留出集 24 张里 10 → 10，没有改善**。原本推荐就对的 63 张里 18 张多出这种备选。没覆盖到的：超过 8 列的分组（`STACK_MAX_COLUMNS`）、整张读错排布的表。
6. 看护：`tests/test_ai_data_readings.py`、`web/src/components/datastudio/dataReadings.test.tsx`。

## 修订（2026-12-23）：三种首选画错的曲线 / 平面数据（`sweep_x`、`panel_columns`、`_full_grid`；维护者 Desk c-a06d5a3b59）

用公开示例表对照时发现三类表的第一张就画错。只改这三类，其余表的推荐逐字不变：

1. **来回扫描的横轴**（循环伏安、磁滞、加载卸载；`sweep_x`）：每条曲线的横轴按行先往一个方向走、再折回，每段至少 5 步。原来按横轴排序后取平均，去程与回程相互抵消。现在 `FigureRecipe.order = "by_row"`：按行的先后连线，不给均值加阴影带那张；`trend_data(..., by_row=True)`，数据核对用同一份。`by_row` 只有规则写，只许趋势类的点与线、不带汇总；别的配方生成的脚本不变。
2. **同一个量不拆格**（`panel_columns`）：列名末尾括号里写着同一个单位，或各列都落在 [−0.1, 1.1]（归一化后带噪声、略微超出 1），不再因为「有的全在 [0, 1]、有的不全在」拆成上下两格。这几列照样全部画出，不退回默认前 3 列。损失与准确率照旧分格。
3. **铺满的网格**（`_full_grid`）：恰好三个数值列，其中恰好一对的每种组合都出现且只出现一次、各至少 10 个取值（时间 × 频率 × 功率）→ 平面分布图；时间优先当横轴。取值更少（几个剂量 × 时间）或缺一格的照旧按曲线画。

**试过、没有采用**：横轴没有名字证据、相邻点上下乱跳时首选散点。公开基准里带噪声的 XRD 谱图被误认，收紧之后又让一张地震数据从「散点加拟合」降成散点。

**实测（规则单臂，不连 AI）**：公开基准 90 张的首选逐条不变；60 张考卷两部分的计数不变。看护 `tests/test_ai_data_curve_shapes.py`。

## 修订（2026-12-23）：谱图与诊断曲线按领域惯例画，几条曲线的关系从列名认（`engine/ai_data_conventions.py`）

借鉴 EditaPlot 的约定，自己实现。判据只有一份、只看**已经定下的**列角色的名字与取值，认不出就照旧；它从不决定谁是横轴、谁是纵轴。

1. **惯例**（`FigureRecipe.convention`，闭集 `CONVENTIONS`，只有规则写，`validate_recipe` 重算比对）：
   - `reversed_x`：XPS 结合能（动能不算）、NMR 化学位移、红外波数（要有一条纵轴写着透过率 / 吸光度 / 反射率）的横轴从大到小。裸的 `ppm`、`energy`、`cm-1` 不认；拉曼不反。
   - `nyquist` / `nyquist_negated`：阻抗实部 × 虚部，两轴等比例，按行（频率）的先后连线，不配回归直线。列名没写负号而数值以负为主时画 −Z″，轴标题写明负号；脚本与数据核对用同一个 `trend_data(..., negate=True)`。横轴被判为测量值（`x_measure`，折线拿掉）时仍给一张不带拟合线的散点，不出零备选。
   - `unit_diagonal`：ROC（横轴是假阳性率）与校准曲线，且所有列都在 [0, 1]：加 (0, 0)–(1, 1) 参考线。只看取值会误认累计分布，所以必须有名字。
   - `decision_curve`：同时有 Treat all 与 Treat none：不分格，纵轴窗口只留有用的一段（Treat all 跌到很深的负值），数据一个不少。
2. **不是曲线的列**（`not_curves`）：吸光度对波长的表里另放的 Tauc 数据、校准分箱的样本数，不当纵轴。用户点了列、或话里点了名就照他说的画。
3. **成对的实测与拟合**（`fit_pairs`：`X` 与 `X Fit`，去掉尾缀后恰好同名）：同色，实测画点、拟合画线，图例照各自的画法。拟合值来自表里，不做任何拟合。
4. **同一个条件的几个水平**（`ordered_series`：`150 C PL`、`175 C PL`…，至少三条、同单位）：按大小由深到浅取 viridis 前段，灰度打印也分得出次序；五条以内每条对白底的对比不低于 3。没有单位的编号（Sample 1、Cycle 2）与括号里的数（拟合出的寿命）不认。
5. **纵轴标题**（`shared_quantity`）：几列名字末尾的整词与单位都相同时写成纵轴标题，图例只留各自的短名。没写单位时要是量的名字才认；只有单位相同仍不写（#2944）。缩成短名不丢单位行的单位（百分数同理）：每条相同就写进纵轴标题，否则逐条留在图例里。
6. **图例的圆点**：点密到图上不画圆点时，图例也不带圆点。

**没有收**：EditaPlot 的十套配色（色值只写「由用户提供的参考图归一化」，查不到来源；六色时对比度与色觉区分都不过我们的门槛）；XRD 默认按最大值归一化（归一化要用户点）。**已知限制**：分组列（长表）的有序水平还没有渐变色；在画布里改用配色方案时，成对的两条会各取一色。

**实测（规则单臂，不连 AI）**：公开基准 90 张的首选逐条不变，60 张考卷的计数不变。看护 `tests/test_ai_data_conventions.py`。

## 修订（2026-12-23）：表里已有估计值与置信区间时，首选森林图（`interval` 族，`interval_columns`）

1. **认的条件全部满足才给**：小表、第一个文字列每行一个不同的名字、2–40 行；上下限各恰好一列且名字写明是置信区间（`CI Low`、`LCL`、`95% 置信下限`）；估计值恰好一列写着估计 / 效应 / 比值 / 差值；每行三个数齐全且 下限 ≤ 估计值 ≤ 上限。只写 `Lower` / `Upper` 不认：说不清是范围、一致性界限还是置信区间。
2. **区间不是我们算的**，也不排序：按表里的先后从上到下。
3. **参考线**（`convention` = `null_zero` / `null_one`）：表里自带的常数列（`Reference`，全 0 或全 1）优先；其次看估计值的名字——比值画在 1、用对数轴（0.5 与 2 离 1 一样远），取过对数的比值、差值、回归系数画在 0；说不清就不画。
4. **核对**：区间线是一条以 NaN 断开、带 label 的折线，上下限与估计值一样逐点核对（别的族的误差棒仍不核）。
5. 只由规则写（`RULE_ONLY_FAMILIES`）。没画到估计值的备选（拿权重、参考值画的）与热图不再给；右栏换了别的列就回到原来的画法。

## 修订（2026-12-23）：Bland-Altman 的表画成散点加三条水平线（`agreement_columns`、`FigureRecipe.ref_lines`）

1. 均值、差值、偏倚、上下一致性界限五列各恰好一列（名字判据 `conventions.agreement_names`），后三列各自整列同一个数（只写在头一行也算），且 下界限 ≤ 偏倚 ≤ 上界限，才这样画；只给这一张。
2. 三条线的值只取自表里的常数列。**不替用户算 均值 ± 1.96 SD**：缺界限的表照旧，界限怎么算（是否校正、重复测量）要由用户定。
3. 线带 label、与散点一样逐点核对；名字写在线的右端，用表里的列名。右栏换了别的列就回到原来的画法。

## 修订（2026-12-23）：类别 × 几个系列、各带误差列时，全部系列并排画（`grouped_error_columns`、`FigureRecipe.stack_err`）

1. 从前只画一个系列。现在恰好一列文字（每行一个类别）、其余列恰好分成 2–6 个系列与它们各自的误差列时，首选并排的点 + 误差棒，全部非负时另给并排的柱。
2. **误差种类要写明且相同**：混着 SD 与 SEM、或只写「误差」的表照旧，不放在一张图上比。单位不同、缺格、类别重复、误差为负也照旧。
3. 实现复用「把列当分组」：`adf.apply_stack(..., errs=)` 转长表时把各系列的误差并成一列 `error`。这个名字是内部的，响应里逐列报真实列名（`error_columns`），行数按原表报。
4. 右栏只选一个系列时回到单系列的画法。每个系列各自核对中心值和可绘制的误差棒端点。

## 修订（2026-12-23）：分峰拟合的表画成分峰图（`peak_fit_columns`、`FigureRecipe.peak_fit`）

1. 第一列是严格单调的横轴，其余全是数值列，且原始、背景、包络线各恰好一列、另有至少一个峰，才这样画。原始数据画灰点，背景灰线，包络线黑线，各个峰用分类色并填充到背景；横轴方向照谱图惯例。
2. **峰列含不含背景由数据来证**（`conventions.peak_relation`）：包络 ≈ 背景 + Σ峰 是不含（`relative`），画的时候逐点叠到背景上，说明与脚本注释都写明；包络 ≈ 背景 + Σ(峰 − 背景) 是已含（`absolute`），按原值画。两种都对不上或分不清（`as_given`）按原值画线、不填充。
3. 不寻峰、不拟合、不标峰位：所有曲线都来自表格。残差列不画，算它是残差、不算峰。
4. 线与点（含叠上背景之后的峰）逐点核对；填充只是示意，不核。右栏改选别的曲线就回到原来的画法。

## 修订（2026-12-23）：图库（`ChartGallery`、`scripts/gen_chart_gallery.py`）

1. 数据抽屉里可以先看能画哪些图：没有数据文件时是空态下的次级链接，有数据时是标题行的一个图标按钮。一个对话框两层：按目的分组的缩略图，点开看大图与示例表。
2. **只摆真能画出来的**：示例数据是自己写的确定性合成数据，图由产品自己的出图链路渲染；`tests/test_chart_gallery.py` 逐条核对示例表的备选里有那种画法。图与清单是前端静态资源，不加后端接口。
3. 「使用我的数据」只记住想要的画法（`chartGalleryStore.wanted`），用一次、换项目作废：下一张表的备选里有它就选中那一张，没有就说一句、停在推荐的画法上。它不改列角色、不改推荐顺序，也不发给后端。点按钮时已经开着的那张表画不了不提示，继续等下一张。

## 修订（2026-12-23）：按证据换首选图（对照 EditaPlot 52 份样例的第一批）

原则不变：规则只在表自己写明了证据时改首选，证据不够就照旧、只作备选。下面每条都有反例看护。

1. **每列是一组，名字作证**（`named_groups`）：至少三列、`groups_reading` 成立，且第一列的名字说的是一个组（对照、基线、参照、野生型……，`conventions.group_named`），才把「每列是一组」排第一。修订同日「每列是一组只作备选」的裁决；没有名字证据的表与两列的表仍照那条走。「换一种看法」里仍能换回按列选。版式集随之变化一条：LC-18（`Vehicle` / `Low dose` / `High dose`）的首选由折线改为 `points_mean`，判定由 `wrong` 变 `needs`。
2. **列名写成「条件 | 组别」且配成完整网格**（`conventions.two_factors`）：横轴是条件、颜色是组别，箱线叠数据点。`stack_factors` 与 `stack` 一一对应，长表的条件列叫 `condition`，是内部名字，不写到图上。
3. **名字 × 数值的矩阵**（`_plain_matrix`）：各列量级相近、没有整数编码的列，并且行列都不少于 10，或第一个数值列的名字是一个组，热图排第一。行名会叠在一起时先把图加高（至多 200 mm），再放不下就隔几行写一个；格子一个不少。
4. **各部分合计的误差**（`total_error_columns`）：列名写明是合计的误差（`Total_SD`），它就证明其余几列是同一个整体的部分，画堆叠柱、误差线立在柱顶；不要求每行合计 100。
5. **同一批对象的编号列**（`conventions.subjects`，至少四列）：全部对象各一条同色细线，不进图例，上限 `MAX_TRAJECTORIES`。这是「宽表默认画前 3 列」的例外：编号不是要比较的系列。
6. 排序点图的值有正有负时画 0 线；`G`、`S` 两列都在 0–1 里时画相量散点与单指数半圆，不连线。两者都是 `convention`，数据一个不变。纵轴上限跟着观测值走（至少露出整个半圆），一个点也不裁掉。
   右栏「数据排布」（`answers.wide`）点了且形状成立时，按名字 / 形状换首选图的几条（森林图、Bland-Altman、分组误差、分峰、相量、对象轨迹、合计误差）一律让路；形状不成立当没点。
7. 「把几列当分组」且没有共同量名、单位时，值轴标题留空，不再写合成的 `value`。

## 修订（2026-12-24）：括号里的单位也拦不同轴；写明是百分数的列不再整列退回小数（`column_unit`、`settle_percent_scale`、`pairs_default`）

**问题**（外部复现包，合成数据）：① `Potential A (V)` 与 `Potential B (mV)` 画到同一根数值轴上——没有单位行的表，`column_unit` 只看列名后缀，不看括号。② `Coverage (%)` 五格里四格是百分比格式、一格是常规格式，整列退回存储值，12% 画成「0.12 %」。两处的期望指纹与图都一致：指纹只证明脚本与 Tavotto 读法相同，不证明读得对。

1. **列名末尾括号里的单位任何表都算数**。比较用规范写法（`mg/L` = `mg L-1` = `mg·L⁻¹`，`µM` = `uM`），不换算；`V` 与 `mV` 仍是两种单位，走 `dual_axis_unsupported`；`Å`（埃）与 `A`（安培）也不是同一个。同名几列、括号里写的是各自在原表里的列号（`Signal (A)` / `Signal (C)`，重名列由 `_unique_names` 加上）时不是单位；各一个字母的：字母里有一个不是单位（`A` / `B`）、或恰好是 `M` 与 `F`（性别）才是组名；全是单位的（`Duration (s)` / `Duration (h)`、`K` / `C`）照单位算（2026-12-25 收紧，此前除 `K` / `C` 外一律当组名，秒与小时会同轴）。显示用 `unit_shown`（照表里的写法）。
2. **写明是百分数的列**（`percent_named`：列名或单位行里的 `%`、`pct`、percent、百分比；`95% CI`、percentile、百分位不算）混着没设格式的非零数时，设了格式的照百分数读，没设格式的那几格标成 `UnscaledCell`、当文字：0.36 是 36% 还是 0.36% 分不清，走已有的「有几格不是数字」提问；「取数字部分」对它取不出，要用户写明。这些格子不计入「文字太多、不当数值列」的 20% 阈值（`ColumnSummary.unscaled`），没设格式的占多数时也照样提问。列名没写百分数的列照旧退回存储值。`read_xlsx` 用同一份运行时，公共模块换名。分层表头（`name` / `unit` 标签行、两三层表头）的证据取列名加上该列各层表头里原来写的字，由共用的 `layered_table` 判一次，Tavotto 与生成的脚本同一份（2026-12-25）。
3. **每两列一组 x / y 有单位作证时直接这样画**（`pairs_default`）：各组横轴同一个单位、纵轴同一个单位、两者不同，且用户与话里都没点列；单位只认括号与单位行里写明的，下划线后缀不算（`before_A` 的 A 是组名）。原先把别组的时间、波长当成纵轴；第 1 条拦下之后若只退回一列，会拿第一组的横轴配最后一组的值。单位没写全仍由用户点选。几组列名结尾的词相同（`WT · Time (s)`、`KO · Time (s)`）时，轴标题写 `Time (s)`，不写 `x`（`stack_x_name`）。
   没写单位、横轴的叫法也认不得时，看数值（`_same_axis_twice`，2026-12-25）：两层表头里各组的第一列同名、数值逐行完全相同（`smooth · s`、`rough · s`），是同一根横轴重写了一遍，按各组一对画，不当成测量；上层也同名、只是重名列加了列号的（`wt · Timing (h) (A)` / `(D)`）一样。
4. `panel_columns`：只有个别列在括号里写了单位时仍按取值范围分格（不变）。

**代价**：两列单位写法不同、其实等价而规范化认不出的（`Ohm` 与 `Ω` 之外的别名），会被当成两种单位、不同轴。

## 修订（2026-12-23）：列名写明角色的专业图（`ai_data_special`、族 `special`）

改掉上文「不做的事」里的桑基与网络：表里写明了来源、目标与数量时现在画得出；地图、显著性检验、双 y 轴仍不做。

1. **十种**：气泡、事件栅格、SHAP 蜂群、信号堆叠、山脊、雷达、桑基、环形网络、饼、三维曲线。只由规则给（`RULE_ONLY_FAMILIES`），模型写不出这一族。
2. **认表靠列名写明的角色**（`readings`），取值再核一遍：桑基要有来源、目标、数量且无环、同一条流只写一次；网络要有权重；蜂群要有 `SHAP value`；事件栅格要有试次列、多数试次不止一个事件；气泡的第三列要叫样本量一类，横轴不能是时间、两轴都不能是误差列；雷达的首列要叫指标，各系列非负、同一量级；三维曲线的位置列要点名位置，每个系列只有一个位置。用到的列不许缺格。多余列会让它放弃，只有蜂群与网络容许与角色无关的附带列；名字写明了角色的列（密度、正负、分格、分组、特征值）缺格、重名或读不懂时放弃这一种，不静默丢掉（正负列认 ±1 与正 / 负一类的字，且不得与权重的负号矛盾）。
3. **几何只有一份**：`SPECIAL_FUNCTIONS` 嵌进公共模块，父进程算期望值与脚本画图用同一份源码；线、点、线段、多边形的顶点逐一核对。多边形与线组在清单里没有 label，按画的先后用 gid 认，所以坐标区里不许再加别的同类集合。
4. **诚实的画法**：气泡的面积（不是半径）、流的宽、饼的角度与量成正比；信号堆叠只平移、不缩放，附比例尺；雷达所有指标共用从 0 起的同一刻度，不各自归一化。蜂群的颜色按每个特征各自的最小到最大，图上写 Low / High。
5. **排序**：除饼图外排第一；其余画法是把角色当普通列画出来的（来源的均值柱、样本量的折线），不留，信号堆叠除外。饼图只作最后一张备选，且要求合计 100 或 1。右栏改选别的列就回到常规画法。
6. 事件栅格里时间空着的行是没有事件的试次，留一行空的。
7. **后补的三种**：
   - Tauc 图：要有光子能量与 Tauc 值两列，横轴单调、成对的两列空在一起；拟合线、带隙只画表里给的，不替用户做拟合、不推带隙。有波长与吸光度时左边加一格吸收光谱。多出说不清的列就不认。
   - 立体山脊：每个条件有自己的位置时给，排第一（平面山脊图只收三列，画这样的表要丢列）；第二列密度画虚线，定位点只用表里给的。
   - SHAP 组合图：跟在蜂群图后面。mean |SHAP| 是对表里的值直接取平均，按它从大到小排；每个特征只属于一组、共 2 到 5 组时画分组占比的环；写了分组却用不上时整张不给。
8. **连着 AI 时也保住**（`recipe.named_figure`）：首选是列名写明角色才认出来的图（本节各种，以及森林图、Bland-Altman、分峰、并排误差、合计误差、每列一个对象）时，「读懂数据」给的横轴 / 纵轴 / 分组、`x_measure` 与排布都不套用，列角色标注、夹文字的处理规则与写脚本的建议照旧。模型说「Source 是分组、Flow 是测量值」本身没有错，照它套用却只剩一张按组比较的点图。用户自己选的列、话里点名的列仍优先。
9. **谱线错开**（`offset_lines`，只作备选、排在最后）：第一列是谱图的横轴（2θ、波数、拉曼位移、波长、结合能、化学位移）、逐行单调，其余 2–8 列写着同一个量与单位、至少 30 行时才给。每条减去自己的最小值再抬高同样的距离，只平移、不缩放、不归一化；纵轴不写数字，右侧附比例尺。最小的一条起伏不到最大的 5% 时不给（会被压平）；时间、剂量的曲线不给（错开后比不了高低）；实测与拟合、分峰、误差列、Tauc 数据不给。
10. **火山图**（`volcano`，排第一）：一列对数差异倍数（有正有负）与一列显著性，至少 20 行。显著性依次取负对数列、校正后的 P 值、原始 P 值；P 值要在 (0, 1] 内，取负对数后画。同一个量按类别拆成几列、每行只填一列时合起来画，列名的上一层就是类别。颜色只来自表里的分类，说不显著的那一类画灰色；不替用户定阈值、不画阈值线、不标基因名。

## 修订（2026-12-23）：首选图排错的三类原因（公开考卷新收的 25 张开发题）

新题按学科配额随机抽论文与工作表，只按许可、大小、能否对上作者的图取舍，答案先提交、后运行。读得成的 16 张里，规则第一次只对 4 张；错得最多的三类各有客观证据，规则照证据改，证据不够照旧：

1. **横轴没有顺序就不先连线**（`_unordered_x`，G-018）：横轴按行忽大忽小、取值几乎不重复、名字不是时间 / 剂量一类，也没有分组，散点排在连线前面，连线仍留作备选；修订 2026-11-22「规则分不出测量值，不改排序」：规则只调顺序，拿掉连线仍只凭模型的判断。排好序的、来回扫描的、名字有序的都不受影响。
2. **误差列的几种写法**：`S.D`、`S.E.M.` 这类带点的缩写；`Log_total_X_SE` 配 `Log_total_X_ions`（前面至少两个词相同、恰好一列对得上，`_stem_error`）。`se` 在这里只认大写：`soil_total_Se` 是硒。
3. **并列的组不拿第一组当横轴**：`named_groups` 的证据加两种——各列名是同一单位、从 0 开始的剂量或时间点（`conventions.zero_level`），分层表头的上下两层配成完整网格（`conventions.two_factors`；下层是重复编号、坐标或统计量的不算）。表里另有只在编号的列（`Mouse #`）时证据照样有效（同日「有编号列的表推荐不变」的裁决改为：列名没说自己是组的仍不变）；`Day`、`Cycle` 这类仍是横轴。

不在这次之内：上下层表头的几块并排（一张表里几个横轴）、每行一个对象又分组的前后测、生存曲线。

## 修订（2026-12-24）：每行一个名字的表

204 张读得成的公开工作表（不含留出题的工作簿）里，43 张每行是一个有名字的对象（物种、变量、盐）。规则常把另一列测量值当横轴，连成没有意义的线；误差列写作 `error bar` 时还会被当成数据画。

1. **误差列**：`error bar(s)`、`errorbar` 与 `error` 同义，种类记作 `unknown`。
2. **按名字比较**（`named_rows`）：恰好一列文字、每行都填、互不相同、没有分组列，名字不是编号，而规则推荐的是趋势 / 关系图，横轴又没有顺序的证据（名字、设计线索、排好序）时，名字当类别轴，画第一个结果列；有现成误差列时先取配着误差的那一列，P 值、排好序的步骤号、样本量不算结果。原来的散点留在备选里，连线不留。
   - 各列的名字是两个因素交叉出来的（`Urban.M` … `Rural.F`，`crossed_names`）：每列是一组。
   - 各列只是数值相近（`Urban`、`Rural`，也可能是身高、体重），或是同一个量的重复：说不准，不换。
3. **名字只是编号**（`coded_names`：列名在说编号 / 样品，或八成以上的名字去掉数字与标点后都一样）且多到要挑着画时，分布图排在排序图前面。样品编号的表里看两个量的关系是合理的，第 2 条不适用。

用户点过列、话里点了列名时都不生效。204 张里 19 张的推荐变了，逐张对照原表核过；开发题对的由 20 张到 23 张，留出题的汇总不变。

**没做**：超过 30 个名字的横向排序图不带误差线（PX-67）；同一对象在两个条件下各测一次、又分组的表（PX-72）。

## 修订（2026-12-24）：两个条件 × 分组，与带误差线的横向排序图

补上一节留下的两项。

1. **两个条件 × 分组**（`condition_columns`）：每行一个对象、恰好一列分组、恰好两列测量值，而且名字证明这两列是同一个量的两个条件时，横轴是条件、颜色是组别，首选「点 + 均值」，其次箱线图。名字证据（`conventions.two_conditions`）只认两种：两层表头、上层是同一个带单位的量、下层是条件名（`Movement (cm) · CD` / `· TD`）；或列名只差一个说先后的词（`score_pre` / `score_post`、`Day 1` / `Day 8`）。两列量级相差 10 倍以上、有误差列或样本量列时不算。
   - 长表由 `apply_stack` 转出：`factors` 是两个条件，组别取自表里的那一列（配方的 `stack_x`）。没写组别的行不画。
   - 对象之间**不连线**：是不是配对由用户说（`paired_unconfirmed` 不变）。拿一个条件当横轴连出来的线不留，散点留作备选。
2. **横向排序图的误差线**：`ranking_dots` 只画一个数值列、又恰好配着一个误差列（`paired_error`）时，误差沿横轴画。误差有负值、或对数轴上误差伸到 0 以下时，仍是不带误差线的图。

用户点过列、话里点了列名时第 1 条不生效。204 张公开工作表里只有 5 张的推荐变了（4 张两个条件 × 分组、1 张排序图），逐张看过图。

## 修订（2026-12-24）：成图细节（对照 EditaPlot 54 张样例的第三批）

图种已经补齐，这一批只改同一张图怎么画，不改推荐哪一种图；唯一例外是第 1 条，画出的曲线变多。

1. **同一个量的曲线一条不少**：列名证明是同一个量（`conventions.shared_quantity`）、单位相同时，至多 `MULTI_Y_MAX` 条全画，不退回默认的前 3 列。从大到小记录的横轴（红外波数）在这里同样算有序，但不据此分格。`Er±`、`Err +-` 认作误差列。
2. **长名字横着排**（`_with_long_names_sideways`）：`points_err`、`ranking_points` 的名字最长不少于 12 个字宽、横排放不下时，名字放左侧逐行读。先后不变；柱形图不动。响应的 `values.orient` 供界面把数值列写成「数值」。
3. **单位的指数排成上标**（`typeset_units`）：`cm^-1`、`mA cm-2` 写成 mathtext `cm$^{-1}$`（Arial、Times New Roman 没有 `⁻` 字形）；只动末尾括号里认得出的单位。`2Theta` 写成 2θ。
4. **参照曲线**（`conventions.reference_curves`）：决策曲线的 Treat all / none、以召回率为横轴的 Prevalence / No skill，画成灰色虚线、不带圆点。别的横轴上 Prevalence 是数据，不动。
5. **刻度与格子**：横轴全是整数时不标半步；不超过 100 格的热图在格内写数值，写不下就都不写（维护者 2026-12-24 Desk c-23e0a006fc 看图同意，覆盖 2026-12-17「只给方阵」的范围）；列名竖排仍相碰时隔几列写一个。非零值不许写成 0：量级小到三位小数留不住时（含方阵热图，相关系数除外），该格改写两位有效数字（如 `1.2e-05`），放不下同样整张不写。
6. **图例压线**（修正）：线段示意的外接框高度为 0，此前被当成空框跳过，折线图的图例会盖住曲线。

**没做**：又密又抖的观测点改画散点。只看数值分不清「噪声大的时间序列」与「一批独立观测」，没有名字证据不换。EditaPlot 的配色仍不收（理由见 2026-12-23）。

## 修订（2026-12-24）：表头已经写明怎么排的宽表

**起因**：把公开考卷里非留出题的工作表逐块读出来（267 块，相当于用户在「表里有几块数据」里挑了一块），再看首选图。反复出现的是表头已经写清楚、规则却没读的几种写法。

1. **每列一种处理条件**（`conventions.all_conditions`）：每个列名都在说处理条件、至少两个写明加了什么（`-drug, uninfected, 5 µM EFV`）→ 每列一组。这时一列横轴都没有，不再要求各列同量级、无序（没处理的几组可以全是 0）。整列同一个值的时间列不算一组。
2. **同一个量每组一列**（`one_quantity_groups`）：两层表头，下层是同一个写了单位的量、上层各是一个名字（`WT · 速度 (µm/s)`）→ 每列一组；刻度只写上层的名字，量名写在轴标题上。
3. **编了号的个体每个一列**（`numbered_subjects`）：`Animal1…Animal11`、`小鼠 1…` 是同一条件下的重复，画均值与离散带并保留每个点；编号可以不连续。`sample_1…`、`Alloy1…` 更可能是不同样品，仍不合并。
4. **每两列一组 x / y**（`named_pairs`）：每一对上层相同、各对的横轴同名且说的是横轴、纵轴同名 → 直接按对画，图例写各组的名字；红外波数照惯例从大到小。
5. **统计附带的数不是测量值**：表里另有写明是均值的列，或误差列已配上测量列时，`n(cells)`、`P value*` 也不当纵轴。`uncertainty` 认作误差列（种类不明）。

每一条都要名字证据齐全，缺一样就照旧。用户点过列、话里点了列名时都不生效；右栏仍可换回按列选。

**影响**：204 张整表里 6 张的推荐变了（4 张每两列一组 x / y，2 张原来把 P 值或样本量当数据），267 块里 30 块变了，都逐类对照原表核过。

**没做**（同日下一节补上）：条件多于 8 个的宽表；一块里左右并排的几个条件各带自己的时间列。

## 修订（2026-12-24）：条件多于 8 个，与各带一列横轴的几个条件

1. **条件多于 8 个**：8 是颜色分得清的上限（`STACK_MAX_COLUMNS`），而每列一组的比较图各组只占类别轴上的一格，不靠颜色。列名已经证明每列是一组时（`conventions.columns_are_groups`）放宽到 `STACK_NAMED_MAX`（24）；靠颜色分组的备选（ECDF）仍因 `group_limit_exceeded` 不给。没有名字证据的仍是 8。右栏里自己点选纵轴仍最多 8 列。
2. **几个条件各带一列横轴**（`conventions.named_segments`）：`WT · 时间, Animal1 · 深度, …, KO · 时间, Animal1 · 深度, …` → 每个个体配自己那一段的横轴，条件是颜色，画均值与离散带并保留每个点。沿用「每两列一组 x / y」的转换（`stack_xs` 允许几列共用一列横轴），不另加运行时函数。各段的横轴同名、测量同名、条件不重名、每段至少三个编了号的个体，缺一样就照旧。

## 修订（2026-12-24）：生存表——算好的画阶梯线，逐个体记录算 Kaplan–Meier

生存率在两次事件之间保持不变，连成斜线或画成均值带都是错的。两种常见的表分开认。

**算好的生存率表**（`survival_columns`，全部满足）：第一列名字在说时间（`conventions.time_axis`）；其余每列一条曲线（至多 `MULTI_Y_MAX`），按时间、同一时刻按行序只降不升；取值全在 0–1 或全在 0–100，每条从满值的 98% 以上开始；整张至少三个不同的值；列名 / 工作表名 / 文件名写着 survival、生存、存活（`survivin` 是蛋白，不算）。只有「每行一列有值」的稀疏形状不够：两条归一化、错开时刻测量的衰减曲线也长这样。画法 `step_line`（`step`、`where="post"`、纵轴从 0 起），各曲线用自己有值的行。

**逐个个体记录**（GraphPad Prism 的写法，`event_table`，全部满足）：第一列是时间、数值且不为负；其余 1–8 列各是一组；每个非空格只能是 0 / 1，每一行恰好一组有值（一行一个个体）；每组至少 3 个个体、至少 1 个事件。1 = 事件，0 = 删失；全是 1 = 没有删失。0 / 1 表本身不说明是生存，另要列名 / 工作表名 / 文件名写着生存、存活，或时间列名只用于随访（days elapsed、follow-up、随访、存活天数、生存天数）。每行多列有值的应答表照旧。

- 表里重复写的表头行（与表头逐格相同）不是个体：只在这条识别里跳过，读表层不变；按原表行号记进 `unplotted`（`header_repeated`），不算「有数据却没画上」。别的不合格行一行都不许有。
- 计算（`km_curves`，运行时函数，父进程核对与脚本同一份源码）：乘积极限估计，同一时刻先算事件、再移除删失；从 (0, 1) 起，每组延伸到该组最后一次观察。
- 画法 `km_curve`：每组一条 post 阶梯线，删失处画竖线，纵轴 0–1.05、标题 `Survival probability`，图例写组名和 n。配方只有一种写法（`event_recipe`），`validate_recipe` 按它核对。原来的备选留在后面（因重复表头夹了文字的列，那些备选不画这几行）。

公开开发题 PX-76（`Days elapsed` + 四个基因型，401 个个体，三处重复表头）靠随访列名认出。

**不做**：不算 p 值，不画置信带，不标中位生存期，不补数据。「读懂数据」自动套用的建议不算用户点过列，不换掉生存图（`named_figure`）。用户点过列、话里点了列名、要了对数纵轴时两种都不生效——右栏改选列之后回到按列画，没有「只算其中几组」。标题行不参与判据（读表摘要里没有它）。

## 修订（2026-12-24）：没见过的公开表——列名里已经写着的角色

旧的 45 张公开题由维护者批准转为开发题后，逐张看了规则选错的 25 张。只补「列名或排法已经写明」的，其余（逐个体的有序重复、位置列、分类计数、日期与测量的关系）证据不够，照旧。

1. **成对的横轴词**：电位、应变、化学位移这些量单独出现时常是测量值，只在「每两列一组」的判据里当横轴（`pair_axis`），不进 `_AXIS_LEAF`。同一个横轴名在表头里重复写、各自后面跟一列，也算成对（`repeated_axis`）。
2. **仪器连续记录的曲线**：横坐标取整后连着重复，不是重复测量，按行连线（`logged_x`，规则与校验同一个函数）。三个条件缺一不可：每组够长、各处重复次数不一样多、纵轴逐行连续。最后一条是对照时补的：横轴是站点均值、每站测几株的表，前两条也成立。
3. **算好的均值旁边还有逐个个体的数据**：均值与误差两两配得上，其余列又全写着第几个个体（`nth_subjects`）或同名重复（`repeated_names`）时，按个体数据合并；只有均值与误差、外加变异系数一类另算的量时，首选均值配它的误差（`_mean_with_error`）。
4. **每行一项、几次重复横排**：同名列连着写（`Day 0`、`Day 0`、`Day 0`）与 `n_1`…`n_k` 都是重复；后者跟着的 `Average`、`SE` 不参与计算。
5. **列名写明编码的分组**：`Group (0:placebo 1:L-Dopa)` 的取值都在写明的编码里，才当分组；没写明的整数编码照旧由用户或模型点名。
6. **其它角色**：经度配纬度画位置，不配拟合线；`# of …` 这类计数在另有测量值时不当默认纵轴；`Tree No.` 是编号；整列空白的首列不妨碍「每列是一组」。

对照（267 块、336 张工作表，改前改后）：变的只有上述几类，没有从对变错的开发题。看护 `tests/test_ai_data_unseen_names.py`，每条带反例。

## 修订（2026-12-25）：「读懂数据」说对了却没用上

新的 30 张公开开发题上，连上模型只比规则多对一张；逐张看，多数不是模型判断错，是规则没有采用。旧的 85 张上，它还把 5 张规则本来画对的换错了。五处，前四处在 `ai_data_roles`：

1. **按组比较，说全了就整套采用**（`_compares_groups`）：模型同时给出「没有横轴」、一个判成 `group` 的分组列、一个判成 `measure` 的测量列，而规则自己另找了一列当横轴，且模型没把那一列判成 `time` / `ordered_x`。逐项采纳时只换掉一两样，规则会拿剩下的数值列当横轴。用户定了任何一样、或话里点了列名时不走这条。
2. **凭表头或取值定下的图不换**（`named_figure` 扩大）：矩阵热图、平面场图（`EVIDENCE_FIGURES`）、配着现成误差列的图；两种生存表已先接入。原来只认专业图那几种。
3. **一列都没选、只说「没有横轴」不算回答**：照做只剩一张直方图。
4. **同一个量的几条曲线不被裁成 3 条**（`_drops_own_measures`）：提示词只让模型点 3 列，其余几列它自己也判成 `measure` 时，仍按规则一条不少地画。
5. **括号里写着同一个词也算同一个量**（`_same_bracket`，规则臂同样生效）：`cA3 (mAU)`、`WT+cA3 (mAU)`。至多 `MULTI_Y_MAX` 条。

同一分支另有两条列名判据：火山图认 `Fold-change` 与 `-Log10 (Student's T-test p-value)`；列名就叫「组别」/ `Group`、取值是从 0 或 1 起连续的整数、且表里没有文字分组列时当分组。

度量：同一份模型回答改前改后各重放一遍，旧题 47 → 53（规则单臂 50），新题 8 → 10。开发题，不代表没见过的表。看护 `tests/test_ai_data_roles_together.py`。

**不做**：不为单张表补写法（数值格写成 `20,96 (1,00)`、分组写成 `>=2` / `1`、超过 `NUMCAT_MAX_LEVELS`（6）个取值的整数编号）；几列测量值并排比、又按另一列分组，配方还表达不了。

## 修订（2026-12-25 二）：组名下面的一行数字水平，与写明「第几次重复」的行

公开开发题里挑出一块数据之后，三张表把第一组的数值当横轴、连成折线；其中一张还把表头第二层的时间点（24 / 48 / 72 小时）当成一次观测画了进去。

1. **共用的水平行是表头**（`_level_row`，`xlsx_layers` 用）：至少两个组名、每组至少两格，各组下面写的是同一串从小到大的数，组名左边那几格空着，且下一行不是同样的写法。各组不完全相同、只有一组 = 说不准，照旧当数据。`_counter_row`（`1 2 3 1 2 3`）不变。
2. **写明第几次重复的行**（`conventions.nth_rows`）：除 `n = 1` 外，也认 `Replicate 1`、`Bio rep 1`、`重复1`，从 1 起连续。`Sample 1`、`Day 1` 可能正是要比较的对象，不认。
3. **「组别 × 水平」网格**（`conventions.level_grid`）：分层表头的下层是一串数、又不是从 1 起的连续编号时算水平，每列是一组。各列按名字就是同一个量，不再要求量级相近；仍要求没有一列排好序。

看护 `tests/test_ai_data_level_headers.py`。只有列名、没有上述证据的表（`NP`、`P13.5`、`P17.5`）照旧只把「每列是一组」作备选。

## 修订（2026-12-25）：比较图可以标显著性，P 值由用户填写

**起因**：比较几组的图在论文里通常要标显著性，以前只能创建图之后逐条画线、写字。维护者 2026-12-25 在 Desk（c-e732209240）批准界面与文案。

* **仍不做检验**：第 4 条与 ADR 0208「统计标注不由 Agent 编」不变。用户自己选哪两组、自己填 P 值；没填就什么都不画，也不建议用哪种检验。
* **写法**：星号（P < 0.05 `*`、< 0.01 `**`、< 0.001 `***`，其余 `ns`）或 P 值原样。可以填 `<0.001`；「小于」一个大于 0.05 的数说不出显著与否，不接受。
* **哪些图有**：并排比较的点、箱、小提琴、柱（含已汇总的均值 ± 误差）；横向排序图、累积分布、分面图没有。
* **怎么画**：括号在它跨过的数据之上，近的在下、远的在上，互相错开；纵轴只往上放宽，图放不下就加高。图例避开标注。
* **指认用名字，不用序号**：换列、换画法之后对不上的不画，但留着，换回来还在。
* 不标注时，除公共模块换了文件名以外，脚本逐字不变。

## 修订（2026-12-25 三）：数字水平、可以相加的部分、相量图都要有依据（外部科学性检查）

外部检查用合成数据实跑，三处默认图会写出错的结论：两组首轮观测碰巧同为 0.12 / 0.18 / 0.29 nm 时被并进列名，六轮静默少一轮；Ra 的均值、中位数、P95 被加成 0.95 nm、误差棒立在这个合计上；增长与存活评分只因叫 `G`、`S` 就配上荧光寿命的半圆。共同的错因是把形状相同当成了含义相同。

1. **组名下面那一行数字分三种结论**（`ai_data_levels.judge`，取代上一节第 1 条里「下一行不是同样的写法」）：形状条件不变，另看四条依据——多数非零值落在下面数据的取值范围之外；组名写明时间、剂量、浓度或温度；整数对小数的写法不同；是等差、等比或 1-2-5 阶梯。前两条至少中一条、合计两条才是**表头**；一条都没有是**观测**；其余是**说不准**，取值范围一条不能单独决定。
2. **说不准就问**（`LevelRowUnsure`）：概览回 `unreadable` 与原文行，走已有的「点击每列名字所在的那一行」。点组名那一行 = 数字是观测，点数字那一行 = 数字是列名。这个行号（`header_rows`）贯穿整表、选区、一块数据的重读，配方校验与生成的脚本用的是同一份读数。前端按「文件 + 工作表 + 选区」记行号，不带到同一工作簿的另一张表。
3. **几列能不能相加只看名字**（`conventions.additive_parts`，修订 2026-12-23 那条「列名写明合计误差即可证明」作废）：各列有同一个「部分」词（phase / layer / component / fraction / 组分 / 相 / 层……），剩下的共同词只能是单位或可加的量。同单位、`Total_SD` 都不算证据。说不清就画并排柱，不画那列误差。写着两种不同统计量的几列、几个水平，`validate_recipe` 一律不许堆叠，AI 提的配方也一样。
4. **相量图要写明领域**（`conventions.phasor`）：列名、工作表名或文件名里有 phasor / FLIM / fluorescence lifetime / 相量 / 荧光寿命才画半圆。
5. **水平不当重复号，也不当横轴**：列名末尾的 `0.1`、`0.2` 是剂量，不是「0.」的第 1、2 次重复（`_DECIMAL_TAIL`；平铺的 `1.1`、`1.2` 可能是「样品.重复」，照旧）；列名是完整的「组别 × 水平」网格时直接按组比较，数值碰巧从小到大也不拿其中一列当横轴（上一节第 3 条的「仍要求没有一列排好序」作废）。

度量：公开开发题与它们的各块数据共 1360 份读数，改前改后的行数、列名、备选图逐项相同。**代价**：只叫 `Cu`、`Ag`、`Au` 又带 `Total_SD` 的成分表不再自动堆叠，给并排柱。看护 `tests/test_ai_data_level_headers.py`、`tests/test_ai_data_more_charts.py`。

## 修订（2026-12-25 四）：没有一列是共用横轴的宽表（issue #3494）

两类表的首选图会把第一列当成所有列的横轴，连成趋势线：几个指标各有 WT 与突变体两列；各组自带一列横轴、名字却认不出（`smooth · s`），第二组的横轴被当成数据画出。

1. **几个指标 × 同样的几组**（`conventions.quantity_groups`）：指标在表头上层、各占相邻的几列，每个指标都写了单位、都不是横轴的叫法，组名里至少有一个对照。四条都要有才认，此时没有一列是横轴，首选图按组比较。第一个指标的各列都排好了序时不断言。指标名前的图号（`Supplementary Fig. 6h`）不进图里的指标名。
2. **不能共用一根轴的分开画**（`quantity_blocks`）：括号里的单位写法不同，或量级差到 `GROUPS_READING_RATIO` 倍时，每个指标各出自己的分组比较，在备选里轮流排，第一张是第一个指标。响应的这些 `items[]` 带 `quantity`（指标名）并进 `candidateIdentity`：它们的 `title_code` 相同，否则界面认成同一张。
3. **各组自带的横轴**（`_own_axes`）：每两列上层同名、下层是同样的两个名字，且各组的第一列朝同一个方向严格递增或递减、至少 `OWN_AXIS_ROWS` 行，就按「每两列是一组 x / y」画。只有同名不算；下层是组名、统计量、编号或先后两次测量的也不算。认错的代价不比原来大：原来同样拿第一组的第一列当横轴，还把它配给了别的组。

度量：公开开发表 1366 份读数里只有两份的首选图变了，都是上面第一类（同一工作簿的两张表），由趋势线改成分组比较。看护 `tests/test_ai_data_two_quantities.py`。

## 修订（2026-12-25 五）：附着的汇总行不是观测；名字看不出横轴的几列按组比较；三层表头各画各的

1. **附着的汇总行**（`adf._stat_rows`、`drop_stat_rows`）：GraphPad Prism 一类的表把 `Mean`、`SEM`、`n` 写在观测上方或下方，标签单独占一列。这几行此前被当成观测，样本量 51 也画成一个点。现在读表时去掉：前两列里有一列，写了字的格子全是统计量名字、互不重名、至少一个是均值或中位数，其余行这一格都空着；这几行连在一起，在最上或最下。样品名里夹着 `SEM`、按组分段各附一份汇总的都不算。读法的一部分，脚本调用同一个函数；去掉的行名与行号记在 `DataSummary.stat_rows`，概览带 `stat_rows`，右栏在行列数后面写「已排除 N 行汇总」（维护者 2026-12-25 选定），悬停列出是哪几行。
2. **两列的对照**（`conventions.quantity_pair`）：下层是同一个写了单位的量、上层两个名字里有一个是对照（`Control · Recoil velocity (µm/s)`），按组比较；没有对照的可能是两种测法，照旧。
3. **名字看不出横轴的几列**（`conventions.unnamed_axis_free`）：至少三列、像同一种量（`groups_reading`）、第一列没排好序也不叫横轴的名字、单位不冲突时，没连 AI 也按组比较。维护者 2026-12-25 改判，取代 2026-12-13「没连 AI 时只给选项」在这类表上的适用；其余宽表照旧。依据：公开开发表里只因这一条改变的 24 份逐份看过，第一列都不是横轴。代价：同一批样品用三种以上方法各测一次的表，首选图由散点改为按组比较，散点仍在备选里。
4. **三层表头按最外层分开画**（`_outer_blocks`）：`accuracy · …` 与 `rt · …` 可能是两个量，不共用一根轴，每块各出图、轮流排。

度量：公开开发表 1366 份读数有 40 份变化，逐份看过：38 份由趋势线或散点改成分组比较，2 份只是去掉了汇总行（首选图不变）。开发题 115 张直接画对的由 59 张到 61 张。看护 `tests/test_ai_data_stat_rows.py`。

## 修订（2026-12-25 六）：照着论文图来画——参考图只给画法与配色

维护者 2026-12-25 批准「学画法与配色」，外发说明原文「参考图会发给你连接的 AI，Tavotto 不保存。」（`dataFigureV2.reference.privacy`，逐字不改）。

1. **模型只描述画法**（`engine/ai_data_look.py`）：回复是闭集——图种（`CHARTS`）、误差样式、有没有原始点 / 拟合线 / 误差带、是否横向 / 对数轴 / 排序、子图数、颜色。没有任何一项能装下图里的数值、P 值或星号；不认识的字段丢掉，图种不在闭集里整份作废。一次只发一张图（PNG / JPEG / WebP，重编码去元数据）和固定的一句话，**不发用户的表**，用「读懂数据」同一个连接；看不了图的模型不发。图不落盘，后端不记。
2. **能不能画由表决定**（`look.apply`）：图种 → 已有画法，沿用首选图选好的列重出；没有原始值不画点、不画小提琴，误差来自现成列时不改名，不够重复数的照旧不给。做不到的写进 `look.unmet`，换不成同一种图时保留原来的首选。认不出图种（照片、示意图）时颜色也不用。用户之后点的目的、误差优先于参考图。
3. **颜色**：模型目测的颜色先对到图里真实的像素（`snap_colors`：像素数 × 鲜明程度，离目测越远越打折，细线发白的边缘不会当成线的颜色），再过对比度与两种视觉的区分度（`usable_palette`），分不开的保持色相调深浅，不够的从缺省配色里补。写进 `FigureRecipe.palette` / `color_by_x`；模型的出图方案里不能写这两项。没有参考图时脚本一字不变。
4. **回答的一部分**：画法放在 `answers.look`（进幂等摘要），不算用户接管了选列；去掉参考图就回到原来的首选。
5. **不改变表的意思**（合并前审查补）：换画法后原来用来分组的列一列都不能少，做不到就算没有同一种图；规则定的对数轴不因参考图没有而取消，用户自己改成线性的轴参考图不再改回；时间、剂量、分级这类有先后的类别横轴不按数值重排（`_in_order`，看不出来时当作有先后）；同一种画法只去掉同一个指标的那一张。用户填的显著性标注一处都不能少：画不下它们的画法、次序或方向就不用（能不能标只问 `signif_positions`，不另列名单），改完再总核对一遍。用户亲手选的列（`answers.axes`）同样不能少；折线换成散点时原来的对数轴照留，留不住就写进 `unmet`。参考图有拟合线而这里画不了时记 `fit_line`（文案「拟合线」，维护者 2026-12-26 批准）。
6. **读图是异步的**：读图期间点了出图、画完、换了表，迟到的结果都不套用；没有备选可照着画时不留「正在分析」。粘贴只在数据页（文件列表、主区、右栏）里、上面没有弹窗时接，因为图会外发。

度量：48 张 CC BY 论文子图（答案先写定）图种全对，漏 1 处「按数值排序」；提示词在同一批图上收紧过一轮（第一轮 44 / 48），所以这是调过之后的数，不是独立考卷。看护 `tests/test_ai_data_look.py`、`web/src/components/datastudio/referenceRow.test.tsx`。

## 修订（2026-12-26 三）：构成图的每一格都要有数，不管配方是谁给的（#2314）

规则给的构成图早就要求每一格都有数（`composition_columns` ②），AI 给的配方却没有这道检查：缺的格子在 `composition_data` 里记 0，画成没有高度的一段，等于替用户填了数；「依据」又只按第一列数，换列序数字就变。现在 `validate_recipe` 统一把关：多列的构成图有一格缺数或不是数就不给（`roles_invalid`）。这样能画出来的构成图每一列的有效行数都相同，「依据」不需要新句式。看护 `tests/test_ai_data_composition.py`。

## 修订（2026-12-26）：打开 29 张留出题后找到的共同错因

维护者 2026-12-26 批准打开 PX-86～PX-114（ADR 0247 同日修订）。只改在别的公开表里也说得通的原因，不为单张题加规则：

1. **带引号的空白分隔表**（`adf.ws_cells`，运行时函数）：R 的 `write.table` 默认给文字和列名加双引号，此前引号成了名字的一部分，引号里的空格还会把一格切成两格。成对引号括住的算一格；`5"` 与没配对的引号照原样。
2. **复数编号列**（`_may_number_rows`）：`subjects`、`patients` 的取值从 0 或 1 起逐行加 1 时算行号，不当横轴。复数也可能是人数，所以不进 `_id_name`。
3. **成对写的误差列**（`_paired_errors`）：`C2 yield`、`C2-Error`、`C3 yield`、`C3-Error`。前面只有一个词，单看一对说不准（`relative humidity` 与 `relative error`），表里另有一对用同样的两个词才认。
4. **先画有误差的结果**：默认纵轴原取最后一个测量列；它没有误差列而别的列有时，改画配着误差的第一列。
5. **名字表不连线**（`named_rows`）：各列像同一种量、推荐的又是连线时，名字当类别轴并排放各列；推荐散点时仍不换。不到 `NAMED_SORTED_MIN_ROWS` 行的表里，一列碰巧有序不算横轴的证据。

没有改的：同一地点有几行的经纬度表（平面分布图会互相盖住）；表尾夹着检验结果的分组表；整张读不成、只有一块读得成的工作表（仍由用户框选）；列数上限 64。

度量：公开开发表 1366 份读数有 6 份的首选图变了，逐份看过都是改对（其中一份原来把 P 值当数据画）；原有 115 张开发题直接画对的仍是 61 张；这 29 张由 4 张到 5 张，它们已不是没见过的表。看护 `tests/test_ai_data_common_misreads.py`。

## 修订（2026-12-26 二）：重复测量按个体汇总；生存曲线要有文字写明

维护者 2026-12-26 转来三类能把科研结论画反的问题，都用合成数据在真实引擎里复现过（第二类见 ADR 0247 同日修订）。

1. **确认了「重复测量」，汇总就按个体等权**：带着已确认个体列（`unit`）的配方，凡是算出来的东西——均值线、误差带、误差线、柱、箱线、小提琴、类别下的 n——都先求每个个体在这个位置的均值，再跨个体汇总（`trend_unit_pool`、`comparison_unit_cells`，期望指纹与脚本用同一批函数）。原来按行等权，三件样品各涨 0.04 nm，只因各次扫描的点数不同，汇总线就由升变降。原始测量点照旧全画。够不够画误差带 / 箱线也按个体数判，不拿测量次数充样本量；个体编号空着的行不画并计入没画的行。
2. **同一个体在同一横轴位置测了几次时不给拟合线**：按行拟合同样会被测得多的个体带偏，只给散点。这两条由 `validate_recipe` 统一把关（`unit_required`）：AI 给的方案、照参考图改出来的画法没写个体列也过不去。
3. **依据分开报**：`facts.units` / `facts.unit_column` 是汇总用的个体数与列名，`drawn` 仍是测量值个数。
4. **生存曲线排第一要有文字写明**（`event_table_sure`）：列名、工作表名、文件名，或表头上方的标题行（`DataSummary.titles`；点名了一块时只看这一块那几列上方）写着生存、存活、寿命（survival、lifespan）。0 / 1 的取值、几组、时间的排法都不算：设备逐日的 0 / 1 状态缺测一天、或换两行次序，就和逐个个体的记录分不开（#3616 的第一版按「时间是不是等间隔」分，两台泵缺一天就被画成生存率降到 0，已去掉）。认表（`event_table`）用同一份文字依据：时间列只叫 `Time (d)` 时，标题写明寿命也认得。没写明、只有随访列名时首选是原来的图，生存曲线排第二，由用户选；两样都没有就不认。公开开发题 PX-76 改由表头上方的「Lifespan of flies…」认出，不再靠随访列名。
5. **全部删失的组照常画**：生存率保持 1、标出删失；整张表一个事件都没有时仍不算。

没有做：按行分布的累积曲线（`ecdf_groups`）仍画每次测量；不替用户判断个体之间是否独立。度量：公开开发表 1366 份读数的首选图没有变化。看护 `tests/test_ai_data_unit_means.py`、`tests/test_ai_data_survival.py`。

## 修订（2026-12-26）：从分组、取值与坐标共同确定首图

只改有证据的默认选择。用户已经点了列或排布时沿用原有的校验和选择。论文题、文件名、工作表名都不参与判断。

- 成套单独处理与组合、标明的访视或负荷分别比较。前后测量带差量时逐行核对，比较分布不等于已确认一一配对。等级编码、编号不自动充当连续测量。作图位置列只有能由分组逐行推出时才让给类别轴，同一组里还在变的按坐标画。有重复编号、或按某一列分开后各自顺着记日期的表是随访记录，仍按时间画。无序的成对观测先显出原始点，分组表在组内查顺序。
- 同坐标同颜色的重复记录可以画平面图，遮挡检查按不同三元组做，出图仍带上原始行。同位置的不同值仍拒绝相互遮挡的读法。
- 每个测量只取对应的不确定性。不同坐标的拟合结果不能当成另一条观测。标准化差异可带明确的区间，显式水平或区间类型冲突时不配对；表里另有普通估计列时区间归它，多个标准化效应或另一列也逐行落在区间里时不猜。识别归一化曲线需要原值、起始值和对数相互印证。
- 日期和逐小时时刻合成时间坐标。仅有时刻的多轮测量要求完整、同网格，且认得出测量值；每轮不变的一列整数条件就是分组，不另编轮次号，条件不止一列、不是整数，或条件列、钟点接不住分组（与出图同一套资格判断）时照原样读。自动补的分组列被用户选作横轴或纵轴时不补。置信区间的列名写明了是谁的区间时只配它，认不出或两端不一致就不拼。用户另选横轴时不带轮次号或条件分组，时间能分组就作分组。分组或取整重复的无序成对读数不加拟合线，读懂数据说横轴是测量值时也一样。分轮展示，不补日期。父进程与脚本共用 `clock_table`。竖排类别刻度按实际字框避让，保留期刊最大图宽约束。
- 「读懂数据」只对逐行或逐名核得出的首图让路（分组推得出的位置、差量核过的前后测量、写明的组合与条件、富集倍数、归一化、风向、只有一个测量值的轮次表）。按相邻列、成对读数、多个指数里挑第一个得到的默认图，建议可以改。分级编码只在除它之外只有一个测量值时换成类别轴；还有别的测量列时照原推荐，不从首图里丢列。
- 相同输入、判据与原表行序复测首选图，另见[科学图表首图复测](../../scripts/eval/scientific_charts/README.md)。公开论文题已用于调试，结果只作回归依据。

## 修订（2026-12-27） 备选图也要能从原表说明每列的用途

首图和后续每个缩略图分别核对。相邻的两列未必能按行配对。保留列选择器和有依据的其他读法，自动改派坐标时多看以下证据。

- 已经按每列一组比较时，先看组长、处理条件、重复编号和对象编号。只有某一行能表示同一对象的一次观测，逐行比较才有意义。几列写了不同处理，或若干列合起来是一组重复，都不能拿某一列当作其他组的坐标。蛋白、转录本等按行排列的样本矩阵也一样。
- 误差与测量的归属、独立坐标对、经纬度和场图坐标一旦核实，其他读法不得自行换轴。用户点了另一套角色仍按其选择重新校验。含概率、检验或分组汇总的附表按结构分离，明确点选的范围保持原样。
- 连续编号的多个信号通道有同名合计时，逐行验证全部通道和总量。只有实测值相符才按观测顺序并列展示，合计独占一格。序号从 1 开始，不表示时间。原文件重读和独立脚本执行时都要复核。
- 扫描记录只在每个坐标对都有仪器的两行完整结束符、角度严格单调、读数完整时去掉结束符。衍射角与强度各用自己的横轴，提供叠图和分格图。同一批样本旁列两套测量与归一化差值指数时，核对相同表头、单位、分隔列、编号与取值范围，只在各自栏内配对。
- 多列分段分布逐列核对总量。按对象报告的多项计数或连续编号的模型参数分别比较，不补齐试验次数，不从相同的行序推断配对。列名括号中完整写出的单位与量级参与判断，数值照录。同一组时间点反复出现时，各指标按自己的有效行画原始点、均值和标准差，保留离群值，不把每一轮解释成一个受试者。
- 室温等对照只在标签与表头互相印证且其他坐标严格有序时作为分类水平。两种去向的预测表还要核对列名、每对非负整数和每行相同的分母。文字不换算成数值。误差只给被指明的测量，未报告的误差不补零。
- 标题布局按渲染后的字框测量，单位和数学片段不截断。均值线下的重复观测过密时只缩小原始点并降低不透明度，不平移或抽样，数据核对仍覆盖所有点。

看护见 `tests/test_ai_data_reading_axes.py`、`test_ai_data_sample_matrix.py`、`test_ai_data_stat_appendix.py`、`test_ai_data_indexed_traces.py`、`test_ai_data_scan_footer.py`、`test_ai_data_adjacent_measurements.py`、`test_ai_data_reference_categories.py`、`test_ai_data_cycle_measures.py`、`test_ai_data_horizontal_titles.py` 和 `test_ai_data_dense_line.py`。论文编号、数据文件名、论文描述和评测答案不参与选图。

## 修订（2026-12-27） 成对坐标和带来源的测量偏差

仪器与数据存档常把成对的坐标、分箱边界、测量与偏差并排放在同一张表里。表中每一列都可能是数值，沿用「一条横轴配若干数值」会把其他横轴或边界当作独立响应。

- 认得出是 `x[i]` / `y[i]` 的表只按编号配对，任何时候都不把别组的横轴当数值画。读得成的对照常画（单位不同的分开出图，点太少的单独出图）；配不成对、附注对不上或夹着文字的对不画，行数计入未画；一对都读不成就不出图。 编号坐标表里写「-」「--」「–」「—」「−」的格按缺值处理（少那一个点、照实计数），别的表不变。
- `indexed_axes` 只接收成套相邻的 `x[i]`、`y[i]`，编号唯一、附注一致（末尾的单位括号不算附注）。每一对独立计数，只在完整、严格单调、至少 3 个点且内部无断点时连线（与普通两列表一致）。相同参数的不同水平可以叠图，其余独立分格。同名曲线的编号保留。按表中顺序分配到现有候选数与组数上限内，不能完整容纳就等待手动选列。标题只采用明确的轴声明，或一条无歧义的「Y against X」等说明。
- 独立分格可以使用各自的 `panel_scales`，有零或负值的轴保持线性。叠图共用轴时所有组都必须满足条件。生成的脚本用重读的值复查对数轴；刻度选择不改变坐标、点数或配对。前端按该张实际使用的坐标对列出序号范围、系列数与样本数。
- `binned_errors` 要求同名的横坐标、LOW 和 HIGH，中心严格在箱内、相邻箱不交叠。横线表示箱的左右边界，纵线表示该来源的偏差，箱中心不相连。所有来源必须分别给出带符号的正负列。符号、边界或数值不完整时至多展示原始中心点。
- `qualified_errors` 只读同一数值条件下的独立单行测量。每一段须紧邻自己的 `#: 限定项,名称`，条件、表头与误差列一致。保留名称、原始行号和带单位的共同条件，横向比较各测量。少于三条仍遵守 G-068，需用户确认。两种偏差图分别显示来源，正、负列单独核对，绝对偏差不与百分比混用，来源之间不相加。
- 拆分方式与偏差归属由规则检查，模型不能提供脚本或新变换。用户已选列时优先使用该选择。文件重读与绘图复用读表和校验函数，候选之间按坐标、来源和两个方向的偏差区分。

测例、原始数据出处与离线复测方法见 `scripts/eval/scientific_charts/README.md`。图上的点值与误差端点还由 `test_ai_data_indexed_axes.py`、`test_ai_data_bin_bounds.py`、`test_ai_data_qualified_measurements.py` 核对。

## 修订（2026-12-27）：保留两列物理观测的原始点

每行两项观测时，表按第一列排过序，或第二列的读数多次出现，都不足以确定实验设置。尤其是取整后多个样本可能落在同一横坐标。把它们当成技术重复求均值，会遮掉同一位置的离散程度。

- 只在未点选、未给出作图要求、整张表恰好有两个不同的已知量名、两列均完整且各有至少八个不同读数时判断。第一列不能是编号、设计水平、等距网格或往返扫描轴。时间、剂量、分组、汇总值、同量比较继续走原路径。
- 横轴读数多处重复、次数不齐，且至少两个位置各有不同的纵轴读数时，按原列序先画原始点。若第二列被判为无序水平，还要同时有两条证据，即它的读数非等距、第一列符合原有的无序观测规则。小写 `wt` 也可能表示体重，只有另一列也是明确的不同测量量，且取值支持观测关系时才这样解释。保留 `WT`、`KO` 这类对照和处理组的读法。
- 复用 `x_measure` 和普通关系图的资格、图元及原表核对。线性拟合只在合格时作备选。规则作出的选择不能标成用户点选。确认的列和排布优先。看护见 `test_ai_data_measured_pairs.py`。

## 修订（2026-12-27） 分开带逐列误差的曲线与另一个指标

- 同一条数值横轴上，多条曲线有相同的量名和相容的单位，且各有一列明确配对的误差。这时若表里还单列了一个明确不同的量，直接把所有结果列送去画多条线会丢掉已知的误差。先画同量的曲线和各自的误差，再用同一横轴单独画另一指标。列的邻接关系不作为误差归属证据。
- 只在未指定列、排布或作图要求且各列读数完整时启用。横轴必须有明确量名和顺序，两张图都须独立通过普通趋势图的检查。某条同量曲线缺误差、误差值为负、横坐标重复或多出来的列可能是编号，都保留原判断。用户主动选择多列时仍要求每一列都有可用误差才合画误差线。
- 含室温名称的温度轴继续按条件列展示，不能为了连线删去室温或替它指定数值。看护见 `test_ai_data_common_misreads.py` 与 `test_ai_data_partial_uncertainty.py`，后者还执行生成的脚本，直接核对横坐标、两组曲线和误差棒。
- 在界面上，指标名与画法一起显示。切换同一横轴的指标预览时，只有这一张的全部纵轴都能在可选列中找到，右栏才跟随预览。切换预览不会提交用户答案。变换过的宽表和需要重新解释列角色的备选仍走原流程。

## 修订（2026-12-27） 斜排的组名和样本量

- 单图的每个组名都另有一行样本量时，先按原路径尝试合并。如果缩小半个点后绘图区仍不足图高的 45%，在同一字号下重新测量原来的两行。只有相邻文字实际不相碰、绘图区也有足够空间，才恢复分行。保留原来的组名、样本数、坐标和字号下限。
- 分面、竖排和已经折成多行的长名称沿用原有排版。看护见 `test_sample_count_line_can_keep_medium_length_group_labels_legible`，执行绘图脚本后核对实际文字、字号、边界和绘图区高度。

## 修订（2026-12-27） 按报告、个体和采样位置选择图层

数据表常同时报告原值、汇总或统计检验。用户选择一个区域后，优先判断该区域每行的含义。沿用列角色、配方、`enforce_order` 和 `validate_recipe`。不从文件名、工作表序号或评测标签推断含义。用户点明的轴、分组、数据排布和单元格处理仍按已有入口决定。

1. 对每行一个名称的统计报告，`_report_axes` 核对表头和完整性。按处理列示的均值降序且字母分组结构一致时，显示各处理对应的报告值。字母不能当样本重新求均值，也不据字母反推显著性。模型只有在同一方法下边际值与条件值满足 0 ≤ 边际值 ≤ 条件值 ≤ 1 时合画。独立性检验要有正自由度和合法概率。排序图显示原名称，相同位置的点用嵌套标记，坐标不平移。仅在原表首列表头空缺时省略生成的占位轴名。
2. 处理条件通过 ADR 0247 的段内核对后，逐组展示原始点。拟展示的均值和样本标准差来自原始观测。单组没有可比较条件，不增设对照。时间点共用一个标题也不足以把同一行的两个个体视为配对。
3. 多个编号个体共享一列有单位的位置或时间，下层重复两到三个相同指标时，`_subject_profiles` 按指标分图。每图保留至少四个有读数的个体，仍遵守轨迹上限。只略过整列缺测，单个观测保留点，空位不连线。某个位置重复时，原始观测全部保留且只画点。原有每个指标自带一列时钟的布局不变。
4. 写明均值标准误并注明单位时，`error_match` 只在同层寻找同单位的均值。量级前缀和单位大小写有意义。不唯一则不分配给别的量。`_mean_profiles` 要求每组三列的时钟各自有序且不重复，均值和非负误差完整。各图使用原报 SEM，不从已汇总的值再算误差。
5. 不同站位不跨站连线。取样深度与水深能唯一定位每个有效观测时才另给颜色图，着色量保持原值。深度序列中相邻点可连线，未定量处断开，只有孤立点时保留散点。两条系列错开采样时按各自的位置画点，相同位置和数值也不抖动或合并。

看护见 `test_ai_data_report_labels.py`、`test_ai_data_ranking_multi.py`、`test_ai_data_subject_profiles.py`、`test_ai_data_mean_profiles.py` 和 ADR 0247 同日修订。复测清单与方法在 `scripts/eval/scientific_charts/README.md`。

## 修订（2026-12-27） 表头的上下标与前置量名

用纯字符串查找列时，Excel 里的同位素质量数、离子电荷和化学下标会回到普通基线。另有一类光谱在每列开头写 `Intensity(a.u.) OF`，样品写在后面。只检查共同后缀会少选样品，图例还会反复出现量名。

- XLSX 只保留 `sharedStrings` 或 `inlineStr` 中明确标过的格式位置。按原文匹配列名、解释数值、验证导出脚本。仅在同一源列、能逐字对齐时，对显示文字排上下标。只接收受限的数字、正负号和小数点，不执行单元格里的数学语法，也不给普通字符串里的数字自动加标记。保留原有的单位指数排版。
- 已知信号量名后紧跟单位和 `of`、各列量名和单位相同、样品名互异时，复用已有的同量多曲线判据。纵轴写量和单位，图例缩到样品名。原始列名、顺序和用户点名的子集照旧。短名只用本列的格式，数字下标尾部带到的材料名连接符仍在基线上。上标电荷不变。
- 保留原强度比较。严格单调、无缺测、符合已有谱线条件时，另给等距错开的画法，保留幅值比例尺。按字体实测样品名宽度加宽，受期刊宽度上限约束，仍放不下时只在名称空格或连字符处折行。比例尺文字与标尺保持固定的点距。

看护见 `test_ai_data_header_scripts.py` 与 `test_ai_data_spectrum_names.py`。真实工作表的回看方式见 `scripts/eval/scientific_charts/README.md`。

## 修订（2026-12-27）：偏倚与一致性界限要和差值列同一归属、同一单位才画线

2026-12-23 的 Bland-Altman 规则只看列名的角色词，不看是谁的、什么单位：差值写 mV、界限写 V 时 0.1 V 被画在 0.1 mV；差值写 A、界限写 B 时照样挂上。数据核对只证明画的数等于表里的数，两种错图都会通过。

1. **写明冲突就不挂**：差值、偏倚、上下界限四列写着不同的单位（列名或单位行），或写着不同的对象（`conventions.agreement_owner`，A−B 与 B−A 也算不同），只画差值对均值的散点。数值碰巧相同也不挂；不替用户换算。
2. **只有一边写明时要能算出来**（差值列写了、任一界限列没写也算；界限名里只有紧挨 LoA 的下 / 上算角色词，`low-dose` 是对象；单位写在 `(-1.96 SD)` 这类算法说明前面照样认）：三个数都等于这列差值的 均值、均值 ± 1.96（或 2）倍 SD（容许舍入）才挂，否则只画散点。这里的计算只用来核对，画的仍是表里的数。
3. **都写明且一致，或都没写**：照旧。不要求数值能由这几行重算，重复测量、只给部分数据时界限本来就不同。
4. **均值与差值写着不同的对象**（`Mean B` 对 `Difference A`）时不当 Bland-Altman，没点列时只画差值本身；用户自己选了横轴照他的。
5. 判据在 `agreement_columns` 一处，备选与 `validate_recipe` 共用，配方自己带上 `ref_lines` 也过不去。

没有做：不挂线时界面不另作说明。看护 `tests/test_ai_data_agreement.py`。

## 修订提案（2026-12-28）同一份样本测多种物质时，按物质分面比较样本组

一份样本可以有多种成分的读数。以 PX-37 为例，原图把六种成分放在同一条纵轴上，横轴列成分名。高浓度的成分拉长了纵轴，低浓度成分的组间差异很难看清。改为横轴列组名，每种成分单独一格。比较时只看同一格内的组，跨格比较浓度需要读刻度。

1. 只在用户没指定问题或作图角色时，认平铺表里的样本编号、文字组别、被测物、数值读数和可选的无单位位置列。每个样本只能对应一组和一个位置，每份样本对每种物质恰有一行。位置跨组、额外的条件或权重列、重复行、疑似汇总等都保留原来的推荐流程。
2. 首图分面画各组原始点和均值线，面板各用自己的纵轴，旁边说明刻度不同。备选箱线图叠加原始点，共用纵轴。每组在每个面板标实际有效样本数，缺读数会告知，零值照画。组和面板按原表首次出现的顺序排，缺读数的行也算出现。读数全部非负的面板，纵轴不出现负刻度。只做描述性比较，不推断配对或统计显著性。
   物质名和组名长时按量到的宽度换行，组名不斜排。同一列下方各格的组名和样本量完全相同时只在最下一格写。不拆单词，中日文可在字间断。整词放不下时先缩字号（下限 7 pt，期刊规定的下限更高时用期刊的），仍不行按 3、2、1 减列。每格绘图区短边不小于 25 mm，图高不超过 230 mm。出图前按本次的栏宽和偏宽的字符宽度估计，任何列数都排不下时仍给原来的首图。位置散点图的组名比一格还宽时，图例放到整张图上方并按同一规则换行；这个栏宽放不下时只是不给散点这一张，比较图照给。
3. 有位置列时，比较图写明没有按位置分组或校正，另给按原位置画的散点图。无法同时给出位置图时沿用原流程。
4. 配方校验和导出的独立脚本共用 `check_analytes`。重跑时按列名核对角色和单位，从当前各行重建面板、组名与样本量。结构不再适用时在绘图前给出理由。组名、样本号、物质名不拼进新列名。模型摘要的文本示例和外发预览与其它表相同，每列最多 20 个文本示例。

数值列中的 `NA`、`N/A` 和 `#N/A` 走原有的混合列提问。选择跳过时，把这类标记和真正的空格一起计入未画的行数，不补零。导出脚本先核对原文，改成 `<0.2` 一类读数时停止并提示。被测物列里的 `Na`、`Se` 和 `N` 只有在整列都是规范元素符号时才按元素读。

[论文工作表 Figure_1A 的前后对比](../acceptance/data-figure-analytes.png)据 [Gfeller 等的源数据](https://doi.org/10.7554/eLife.84988)重绘（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。

回归测试见 `tests/test_ai_data_analytes.py` 和 `web/e2e/data-analyte-panels.spec.ts`。

## 修订（2026-12-28）：`SEM depth` 与 `depth` 并列时，SEM 不自动当标准误

`depth (nm)` 是 AFM 读数、`SEM depth (nm)` 是扫描电镜读数时，去掉 `SEM` 后两列同名，第二列被当成第一列的标准误，20 nm 画成 20 ± 22 nm；话里点名要画这两列也一样。数据核对只证明画的数等于表里的数，拦不住。

**范围只有「名字分不出来」这一种**（`adf.ambiguous_sem`，判据只有这一处）：SEM 写在测量名前面或中间、旁边有同名的一列、表里没有汇总表证据。其余的表走原来的路径；误差列配对、样本量列（`SAMPLE_SIZE_NAMES` / `sample_size_columns`）、汇总行名字都不因此改变。

1. 写明是统计量的照旧认：SEM 在测量名后面（`depth SEM (nm)`、`conc_sem_mg_L`）、搭档写明是均值（`mean_response`、`sem_response`）。数值大小不作依据。
2. **汇总表证据**（`adf._summary_evidence`，只给上面这个判断用）：样本量列（`n` / `N` / 样本量 / 例数 / `number of …` / `sample size`，可带 `=…` 或括注；括注是单位的不算，`N (%)`、`Sample size (nm)` 是测量值；`count` 带括注不算）；没写是谁的或写的是同一个量的误差列；别的量的误差列、且那个量在表里有自己的测量列。孤零零的 `Temperature SD` 不算。
3. 歧义时**默认两列都按测量值画**，第二张备选是「SEM 为标准误」（`READINGS` 的 `sem_error`），点它带 `answers.sem = error` 重出，也换得回来。不是懒模式时先问（`pick_sem`）。
4. **说明了就照办**：点名了这一列就画这一列；话里明说误差棒 / 误差线 / 标准误 / error bar(s) / standard error 且没有否定时按标准误画，并给一张按测量值画的换回（带 `answers.sem = measure`）。单说「误差」不算；否定按词组认，「不同」「不仅」不算。不是懒模式（照旧问 `pick_sem`）、合画、大表、带处理规则时给不出换回那张，话里说的不照办。说明之后记进 `DataSummary.stated_errors`，与 `depth SEM` 走同一条路。
5. **中文名**：`SEM 膜厚 (nm)` 只剩单位记号可比，唯一的搭档是另一个量（`宽度 (nm)`）时不配。

没有做：`SE` / `STD` / `CI` 写在前面的照旧；`Value` 旁边单独的 `SEM` 仍不认作误差；中文误差列配对的其余不足留到下一版；有汇总表证据、默认画误差棒的表不另给按测量值画的备选。看护 `tests/test_ai_data_sem_instrument.py`、`tests/test_ai_data_error_columns.py`。

## 修订（2026-12-29）：平面分布图不给没测的地方上色

整列（或整行）没测时，原来先丢掉空值再认网格，剩下的坐标仍能拼成「完整」的网格，两侧的色块便一直涂到空白中间。44 个位置只测了 16 个的表，画出来看不到空白，还在没测的地方多出一条分界线。数据核对只比颜色值，颜色都对，所以放行。

1. **写了位置、数值空着的格子留白**：`field_data` 另记这些位置（`gap_xs` / `gap_ys`），`field_grid` 用全部位置认网格，空格记 NaN。只缺一格时也因此由散点改为留白的网格。
2. **间距看得出规则才画色块**（`field_edges`，判据只有这一处）：每个方向至少 3 个位置、相邻两段间距相差不超过 1.5 倍；或者至少 4 个等比的正数（稀释系列 1、2、4、8…，前面可多一个 0），边界取几何中点。都不是时画按点距定大小的散点。整列连行都没有时，均匀网格里那一段至少是旁边的 2 倍，等比系列里那一步的倍数是旁边的平方，都会落到散点。只有 1、2、4 三个位置时分不清是等比还是缺了 3，按散点画。
3. **核对格子的边界**：脚本把算好的边界直接交给 `pcolormesh`，指纹多一项 `edges`，与父进程算的逐项相等才算通过。用户自己脚本里横平竖直的网格色块也量这一项。

查不出的情况：隔一列测一列、文件里又没写空行时，间距照样均匀，按较粗的网格画。已经生成的脚本带着自己的公共模块，不会改变，重新生成才用新规则。

看护 `tests/test_ai_data_field_map.py`（随机挖空的网格里，写明没测的位置都不落在有颜色的格子中）、`tests/test_figure_verifier.py`。

**同日续：误差带逐个顶点核对，另立一份原始文件对照。** 趋势图的误差带与分峰填充原先不核对，现在按坐标区与容器身份找到，逐个顶点比（`_fill_entry`，`fill_axes`），一块都没画出来时如实记 `band_not_drawn`。分峰填充的 label 由 `_peak` 改为 `peak | …`，否则没有身份可认。期望值与脚本同源这一点不变，所以另用 `tests/test_ai_data_drawn_facts.py` 从原始 CSV 独立另算，与真正画出来的图元比。各图元核对到哪一步、还缺什么，列在 `docs/sciviz/data-figure-checks.md`。

**同日再续：箱线与小提琴也核对。** 小提琴的轮廓与误差带同一套。箱线由 matplotlib 拼成若干条无名线；给它们起名会多出图例项，也会改变元素列表，所以脚本不动，改为整批比：同一坐标区的无名线里，该有的箱体、须、帽、中位线与离群点一条不少、没有画两遍（`_box_entry`、`figureverify._box_checks`）。最远的读数就在箱体边上时须没有长度，画面上看不见，清单也不把它登记成元素；这类线由清单另列在 `unseen_lines`（带指纹），核对时照样要找到。看不看得见只由清单按真实像素判断，父进程不按读数的跨度去猜：曾经猜过，对数轴上带极端离群点时会把看得见的须当成看不见，漏画也放行（Codex #3749）。同一坐标区里还有别的无名线时不报错，因此多画一条不相干的线查不出来。

**同日三续：柱与直方图也核对站在哪里。** 原来只比底和高，两根柱换了位置、整组挪了一截、直方图的箱边错了都查不出。清单给柱组加了 `bar_spans`（竖柱是左边与宽，横柱是下边与高），与底和高一起比。它不放进 `data_fingerprint`：改柱宽是样式修改，放进去会让「数据没变」误判。没量到位置时记「没核」，不记通过。类别名是刻度文字，保存前仍不比，由独立对照用例看。

**同日四续：图例与颜色也核对。** 图例的色块是脚本另画的，和图元各按各的次序取色，次序一旦不同，数据全对而名字全错。现在图例上写着某个组名时，画这一组的图元要是那一项的颜色；带着别的组的颜色，或没有一个是图例上的颜色，都不通过。只用清单已有的事实，脚本不动。墨色误差线与白心点不算；画面上看不见的一笔（隐藏、全透明、线宽为 0 的描边、没打开的填充）不算；对不上组名的图例项（橙色标记＝「实测」）说的可能是另一件事，它的颜色不拿来证明「画成了别的组」（Codex #3766）；清单说不出示意颜色的图例项（自动生成的误差线图例）不判，不拿文字的颜色顶替。图例文字改写得对不上组名、或整个图例只有一种颜色时不判：宁可漏，不误拦保存。

## 修订（2026-12-30）：其余图种补齐原始文件对照，坐标轴也核对

`tests/test_ai_data_drawn_more.py` 给 15 种特殊图、生存曲线、分箱误差、按个体等权的汇总、分面与大表缩减各写一份对照，做法同 `test_ai_data_drawn_facts.py`。两份都逐图检查画出来的东西有没有落在坐标轴范围外。补的过程中查出三处画错，保存前核对都放行，因为两边调用的是同一批函数，或者图元本身没有错：

1. **大表散点的抽样会跟表的写法合拍**。原来取第 0, K, 2K… 个点，K 是 2 的幂；表按 8 孔、16 通道循环写时，只剩其中一个孔。改为第 i 点的 `i × 黄金分割` 的小数部分小于 1/K 才留，仍是一遍扫完、两边同一结果，留下的相邻两点间隔不超过 K 的三倍。
2. **网络图里一来一回的两条边完全重合**，后画的盖住先画的。同一格里有反向边时，两条各弯向一侧。
3. **分面的柱切顶**。各格共用纵轴，第一格画完就 `set_ylim(bottom=0)`，范围从此不再自动放宽，后面更高的柱被切掉。改为全部画完再定下限（`start_at_zero`）；误差线伸到 0 以下时下限跟着放下去，原来那一截也被切掉。

**坐标轴与误差文字**（`_expected_axes`、`figureverify._axis_checks`）：类别名要标在自己的位置上（清单给刻度加了 `tick_at`），线性与对数要与配方一致，图上写着 `± SD` 这类整句时画的要是这一种。只判对得上的名字：缩写、改写过的不判。范围不判。它们由 `expected_figure` 接在图元清单之后；`expected_fingerprints` 仍只列图元，一个图元都核不了时不单给坐标轴，否则整张图会被说成「数据核对过」。
