# 注册表、静态扫描与试运行探测

> 原文出自 `src/tavotto/AGENTS.md`「渲染引擎核心机制」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_registry.py`、`test_foreign_source.py`、`test_discover.py`、`test_discover_problems.py`、`test_script_probe.py`、`test_asset_library.py`、`test_project_scan.py`、`test_project_scan_zero_exec.py`、`test_notebook_script.py`
> `src/tavotto/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：冲突只报告不裁决；probe 失败不写注册表、取得会话后复查取消且只退役当次实例；导入即扫描只读零执行、看不全 = partial 不是「没有」

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 130
改到: `engine/registry.py`、`discover.py`、`probe.py`、`projscan.py`、`/api/registry/*`、`/api/project/scan*`、`engine/notebookscript.py` / `/api/notebook/*`
主题: 注册表、静态扫描与试运行探测 → `registry-discovery-and-probe.md`
必守要点: 冲突只报告不裁决；probe 失败不写注册表；导入即扫描只读零执行、看不全 = partial 不是「没有」
-->

- 素材扫描用 `os.walk` 当场剪枝隐藏目录（.venv/.git/.rendered/.qa_*）与隐藏文件，
  不是 rglob 后过滤——既是噪音也是性能（图库旁边常年躺着工具产物）。
- 新脚本 / stem 变化：改**图库目录下的 `tavotto_registry.json`**（注册表随图库走；
  `engine/registry.py` 只负责加载校验，重复 stem 仍直接报错；
  一脚本多产物 / 归属有歧义的 stem，裁决结果记在各图库自己的注册表文件里，勿改）。
  `entry` **不限于 main/render/__main__**——worker 就是 `getattr(module, entry)()`，
  任何合法标识符都行；`script` 键是图库**相对路径**（POSIX 分隔符），
  子目录里的脚本照样登记（worker 会把脚本自己所在目录也加进 sys.path）。
- **守卫里多做了事就按 `__main__` 跑（Guardian cl-b941e8b82f，2026-11-16 维护者拍板）**：函数入口是
  `getattr(module, entry)()`，模块不以 `__main__` 名义执行，`if __name__ == "__main__":` 守卫整段不跑——守卫里
  `main()` 前后的 `plt.style.use` / `rcParams` / 种子 / 全局赋值全丢，图**静默**按默认样式出。判据唯一出处
  `discover.guard_does_more_than(tree, entry)`：守卫只调一次 `entry()`（或 `sys.exit(entry())` / `raise SystemExit(entry())`，
  外加 `plt.show()` / `pass`）= 两种跑法结果相同，保持函数入口；多出任何语句、有 `else`、调了两次 = 让守卫自己跑。
  静态起草 `_entry_of`（选中的函数档被它包着就回 `__main__`）、试运行候选 `entry_candidates_of`（`__main__` 挪到第一）、
  登记入口对照 `entryfresh.is_stale`（守卫**调到**登记的函数且多做了事才算过时）三处同一把尺。不在 worker 里复刻守卫语义
  （第三路径审查）。看护 `tests/test_entry_guard_body.py`。
- **修静态扫描漏的写法时枚举整族，判不全要有运行时回路（错题本 L-140 升级，2026-11-06）。**
  修复前列出同一语义的语法族并补回归，无法静态证明时保留未知、走保守分支，或把运行时事实并回原决定；
  不为每份反馈只补一个特例。为什么：目录变量已被识别后，`parents[N]` 与分号连写仍漏扫，用户反复反馈，
  修复轮数耗尽（#1582、#1634）；惰性 import 静态不可见，校验已报缺包却没回到依赖决定（#1494）。
  2026-11-17 再犯：缺参数判据只认 `sys.argv[N]` 下标，更常见的一行拆包 `a, b, c = sys.argv[1:4]` 抛 `ValueError`
  没人列到（#1805 → #1974）；切片可达长度这类数值判据要穷举对拍，挑几个例子会漏边界。
  2026-11-19 包内相对导入的判据改了一轮，定向复核又报嵌套定义与解包两处漏判（#2055）；AST 判据先自己列嵌套作用域、解包、海象再交评审。看护：只靠人记。
- **静态扫描（`engine/discover.py`）不再只认字符串字面量**：抽象求值覆盖
  模块级常量、f-string、`Path(...) / "x"`、`.with_suffix()/.with_name()/.joinpath()`、
  `os.path.join()`、`.format()`、`%`、`+` 拼接、`Path(__file__)` 自命名，
  以及**跨函数传播**（`save_panel(fig, "Fig1")` → 包装函数里的 `OUT / f"{stem}.pdf"`）
  与常量 for 循环展开。递归扫子目录（剪掉 .venv/__pycache__/node_modules…）。
  手动生成/合并：`python -m tavotto.engine.discover <figures_dir> --write`
  （现有条目永远优先，冲突 stem 只报告不裁决）。
  * **静态来源不是执行证据**：项目注册表条目仍只有 `entry/cost/notes/stems`（T09b），不写来源字段。
    `build_draft` / `merge` 只生成草稿，不写来源历史；首次打开、静态刷新、交接与命令行登记显式传
    `write_config(static_discovery=True)`，在项目锁内对比写入前的归属，只将成功新增的候选记到本机
    `runconfig.captures[script].discovered`。原子写失败不记证据；重扫不重新定性已有未知 stem。
    `discover.registered_stem_origins` 将当前归属与本机证据对应；真实捕获消耗本次产出的 discovered 候选，
    尚未运行的候选保留。历史缺失或损坏按未知处理，完整清单规则见 [RuntimeFigureAsset](runtime-figure-assets.md)。
  * **通配输出名的磁盘比对有界（#684）**：每份 `discover()` 报告共用一份惰性输出索引，
    每个目录只列一次，宿主解析的所有脚本 / 模式 / 输出格式共用（目标解析器子进程各自受限）；
    复用 `scanbudget` 的目录项、墙钟与取消预算，
    剪掉 `PRUNE_DIRS` 与隐藏项、不跟随链接 / Windows 路径替身，层级沿用素材预算。
    默认墙钟从第一次实际通配查找才开始，前面的枚举 / AST 不扣它；显式给的预算保留原期限。
    预算耗尽 / 读不全时所有通配模式留在 `unresolved`，`unresolved_reasons` 给出闭集原因，
    冲突判定前撤下整份共享索引的通配认领（含先前匹配成功的脚本），不把局部命中当完整认领；
    各脚本自己的字面量 stem 照常可用，包括与通配结果重叠的那一个。
    文件名与扩展名统一沿用 pathlib glob 的平台语义（Windows Unicode `IGNORECASE`、POSIX 区分大小写），
    不是 `.lower()` / `normcase`。T02 的 `glob_disk=False` 仍然不列磁盘。
    看护 `tests/test_discover_output_budget.py`（真目录 / 真链接、预算 / 取消 / 超时与报告原因）。
  * **读不动 / 解析不了与「确认非绘图」分开（U03，ADR 0057 §五）**：`read_source` 按 PEP 263
    声明 / BOM 解码（`tokenize.detect_encoding`），`inspect_script` 回 `{info, problem, parser,
    entry_candidates}`，problem ∈ {io_error, decode_error, syntax_error}；报告多 `problems` 表，
    `script_inventory` 的每条多 `problem` / `parser`（`reason` 闭集不变，`unparseable` 仍是那一档）。
    宿主判语法错误而项目此刻决定的解释器是另一个时，`analyze_in_interpreter` 在它里面 `-I`
    起子进程跑**同一份**分析（合成 `tavotto.engine` 命名空间包；只解析，绝不 import 用户
    脚本；按内容缓存）：它认就按它的结果算（`parser == "target"`，脚本不从列表消失），它也不认
    才是确认的语法错误。目标解释器由调用方给（`pool.peek_worker_python`：只读路径、不复检，T02；
    导入即扫描从不给），`discover` 自己不挑解释器、不 import pool。
- **登记的入口必须对照当前源码（`engine/entryfresh.py`，TVD-CHR5）**：`entry` 是首次打开时起草的函数名，脚本之后被改写成顶层直接画图
  时 `getattr(module, entry)()` 只会撞 `AttributeError`。判据 `is_stale`：入口是函数名、源码能解析、顶层作用域**没有**这个名字
  （def / async def / class / 赋值 / import 进来的同名都算还在；`import *`、模块级 `__getattr__`、读不动 / 解析不了 = 判不出 = 不动）；
  名字还在、但被一个多做了事的 `__main__` 守卫调用（上一条）也算过时，重判得 `__main__`。
  `reconcile` 按 `probe.entry_candidates(static_only=True)` 重判，**只改这一条的 `entry` 字段**（经 `discover.write_config`，其余键原样），
  消费点只有四处且都调同一函数：app 的 `_reconcile_registered_entry`（磁盘面板 `_disk_panel_rel`、runtime 素材 `_resolve_runtime_asset`、
  准备目标 `entry is None` 分支）、准备会话规划 `prepsession._plan_of`（`effective_entry`：只纠正「就是登记的那个」，调用方显式给的入口不碰）、
  AI 修复工具 `fix_entry`（`tavotto` 档，运行报告多 `entry_stale` 事实）。**刷新项目 / 静态合并不碰它**（「现有条目永远优先」）。
  纠不出时 worker 报闭集码 `script_entry_missing`（`worker.SCRIPT_ENTRY_MISSING` ↔ `pool.SCRIPT_ENTRY_MISSING_CODE` ↔ 两份语言包 `errors.json`）。
  看护 `tests/test_entry_fresh.py`。
- **试运行探测（`engine/probe.py`）**：stem 真的只有运行期才知道时（遍历数据
  目录、读配置、命令行参数），把脚本**跑一遍**按真实产出登记——worker 本来
  就在 build 阶段拦 savefig 并按真实文件名捕获，跑得起来 = 能参数化。
  静态仍解不出的报 `dynamic_names`，交给这条路；**绝不猜，也绝不静默跳过**
  （静默跳过 = 用户拿到空注册表却不知道为什么）。
  界面入口：顶栏项目菜单 / 设置 →「脚本注册表」（扫描 / 试运行 / 手工裁决）。
  * **任意项目内 `.py` 都可主动 probe（2026-08-26，Compatibility Bridge
    Session 3）**：`probe.script_inventory()` 是「项目里有哪些 .py、各自
    什么状态」的唯一清单（稳定 reason code：registered / static_candidate /
    dynamic_stems / no_static_output / infrastructure / unparseable），
    walk 规则复用 `discover._iter_py`（同一个实现的两个视图）——**发现维
    放宽只影响「列给用户挑」，自动静态起草的候选口径（`iter_scripts` +
    SAVE_FUNCS）一字不变**。`/api/registry/probe` 的路径校验一律在 realpath
    之后（`..` 回溯 / symlink 逃逸 / 项目外绝对路径 / 目录 / 非 .py 各有
    稳定 code），解释器仍走 pool 的 runtime selection，前端指定不了。
  * **probe 错误是结构化的**（`probe.ERROR_*` 稳定码表：script_not_found /
    script_path_outside_project / unsupported_script_type /
    script_probe_failed / script_no_figure / missing_dependency /
    execution_timeout / execution_cancelled / invalid_entry /
    multiple_stem_conflict，以及从 worker 原样透传的 script_needs_arguments /
    script_exited——脚本要命令行参数 / 脚本自己 `sys.exit`，#435）：主文案按 code
    由前端换语言，traceback 只进诊断详情。`session_dead` 只在退出状态说明是
    被杀 / 未知时才归 execution_cancelled（`pool.exited_on_its_own`）；进程自己
    死的归 script_probe_failed 并带退出码的解释——把一次真崩溃报成「被中断」
    是撒谎。通用 `script_probe_failed` 在 `params.worker_code` 保留底层稳定原因码，
    消费方据此提供任务特定的修正指导，不解析本地化文案 / traceback 来猜原因。
    写入拒绝另带 `params.write_violation`（worker 已相对化的 path / event，有界）；转换反馈沿应用 runner 传递这份现场，不能复用 MCP 的不同写入范围建议。
    **失败不写注册表**；产出 stem 已被另一份**仍在磁盘上的**脚本
    登记时报 `multiple_stem_conflict` 而不是静默抢走（裁决走 PUT
    /api/registry 的手工路——那才是用户显式指认；归属脚本已不存在的死条目
    照旧顺畅重登记）。**同名不同脚本（ADR 0162）**：证明不了两份写的是同一个文件（`artifacts` 无交集）时不报冲突，
    后登记的这份以 `原图名@脚本文件名` 分开登记、别名表 `stem_aliases` 写进它的条目；别名是执行身份
    （`ExecutionSpec.stem_aliases`，唯一来源 `registry.stem_aliases_for`），捕获层收图后改名（`figcapture.apply_stem_aliases`），
    首次分开那次执行不物化、不沿用活会话（`stem_aliases_added`，池 `_aliases_current` 判过期）。
  * **probe 可取消、同脚本互斥（2026-08-26，Session 5）**：app 层
    `_PROBES` 按 (项目 id, script) 登记在跑的试运行（第二个请求 409
    `probe_in_progress`）；`POST /api/registry/probe/cancel` 置取消
    Event 并 `pool.force_cancel`（**当场 kill**，不走优雅关停——shutdown
    要抢被 build 占着的 `w.lock`，等到超时的取消不叫取消）。**按 owner（T09b）**：
    只杀这次试运行取到、自己建的那条（`expected_worker`，所有权来自
    `pool.acquired_here`），别人正在用的同键会话 / 同键替换者不碰——全文在
    `preparation-and-receipts.md`「准备会话」末段。
    `probe(should_cancel=...)` 一旦判取消**不再尝试下一个 entry**，被杀
    worker 的失败如实归类 `execution_cancelled`（不报「脚本坏了」）；
    取消可能先于 worker 入池：共享 build 编排在初次 / 环境 fallback 每次取得会话后、
    执行前再检查作业的取消 Event，只收掉当次取得的实例，不连带收掉后来替换的会话。
    取消输给成功——脚本在取消前跑完就照常登记。SSE `probe.started` 在
    执行开始前发出（前端状态机 starting_runtime → running 的边界）。
    看护 `tests/test_asset_library.py`（cancel sentinel：30s 内返回 +
    会话从池里消失 + 注册表零改动）。
  * **entry 候选静态化**（`discover.probe_entry_candidates`，绘图宽口径
    `PLOT_FUNCS` 只喂它，不进起草）：main/render 零参可调才试、裸顶层绘图
    直接 `__main__`、自定义零参绘图函数上限 4 个——盲试不存在的 entry 也要
    把顶层跑一遍，纯属浪费冷启动。**成功路径只执行一次**：热会话留池复用，
    失败 entry 各自新建 worker（看护 `tests/test_script_probe.py` 的
    execution-count 用例）。

- **换入口只在「入口猜错」时**（T01，准备会话收敛）：`probe.entry_retry_allowed(exc)` 是唯一判据；缺参
  （`script_needs_arguments`）/ 要输入 / 读不到数据 / 缺包 / 超时 / 取消 / 起会话前的两道门都停在第一个入口，不再把
  顶层代码按入口数重跑一遍。登记（冲突判据 + 改指代次 + `discover.register`）的唯一实现是 `probe.register_probed`——试运行
  与准备会话的 `script` 目标执行成功之后都走它。`/api/registry/probe` 与 `script` 目标共用 app 里的
  `_resolve_project_script`（越界 / 非 .py / 不存在三种拒绝各有稳定 code）。看护 `tests/test_script_probe.py::TestEntryLoopStopsOnNonEntryFailures`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 注册表随图库走、冲突只报告不裁决
- probe 绝不猜也绝不静默跳过，失败不写注册表、错误码闭集
- 同脚本互斥、取消当场 kill
- 读不动 / 解码不了 / 语法错误与「确认非绘图」分开（`inspect_script`），宿主判语法错误交项目解释器再解析一遍（只解析不执行）

## 导入即扫描（T02，`engine/projscan.py` / `scanbudget.py` / `/api/project/scan*`）

项目被认领 / 启动恢复时，前端（`projectStore` 的统一认领与 `init()` 恢复）调一次 `POST /api/project/scan`，
后端在后台线程里做一次**有界、只读、零执行**的结构检查，给轻量准备条一份真实报告。它**不是**准备会话
（`prepsession`，T01）：会话的「检查」要问环境决策（`preparation.plan_for` → `decide_environment`，有解释器体检
与写配置的副作用），是用户选定目标之后的明确动作；扫描发生在选目标**之前**，只许读。报告里每个目标带
`session_target`（= 创建会话端点的请求体）——扫描只提供候选证据，不另造素材扫描器或关系判定器。

- **复用，不新造**：脚本走 `discover.iter_all_scripts(budget=)`（同一份剪枝 / `MAX_DEPTH`），素材走
  `project_refresh.iter_assets(budget=)`（同一份素材边界），分类走 `probe.inventory_entry`（与 `script_inventory`
  同一份 reason 判据，抽出的纯函数）。`scanbudget` 只给这两个遍历一个共同的预算 + 账本；不带 `budget` 的老调用方
  逐字不变（符号链接目录照旧会被下探，既有行为）。
- **零执行（可证明）**：`projscan.py` 不 import `pool` / `preparation` / `deprepair` / `subprocess` 等（AST 门禁）；解析
  永远 `target_python=None`（宿主判语法错误 = `syntax_error` + `parser=None`，**未核验**）；环境线索只读磁盘记录
  （`userenvs.discover(ask_login_shell=None)`——只读登录 shell **已被明确问过**的缓存答案（T05 的检查动作才会去问）、`projectenv.discover`、`remembered_record`——记住的解释器只 `stat`），
  不问登录 shell、不体检；扫描期间 `Popen` / `os.exec*` / `posix_spawn*` / `socket.connect` 被换成会炸的桩仍通过。
  **有副作用、扫描路径不得调用**：`pool.resolve_worker_python`（任何形态，含 `discover=False`——有记住的解释器时它仍会
  `import matplotlib`）、`preparation.plan_for`、`deprepair.decide_environment` / `gate` / `joint_plan_for`、
  `userenvs.discover` 的默认形态、`projectenv.first_open_candidate` / `probe_environment`、`discover.analyze_in_interpreter`、
  `GET /api/engine/dependencies`。**读候选线索**用 `pool.peek_worker_python`（`project_refresh._target_parser` 与
  `script_inventory` 已改用它：每次刷新不再复检记住的解释器）。已登记的唯一例外：宿主 `ast.parse` 真的判了语法错误时，
  非扫描路径的刷新 / 清单仍会用记住的解释器做一次**静态**再解析（`-I -B`，FO12），扫描从不走。
- **链接判别先于类型判别**：带预算的两种遍历只用 `lstat` / `DirEntry.stat(follow_symlinks=False)` 的元数据判目录；符号链接与 Windows name-surrogate 重解析点（含 junction）不查目标，目录递归前再核一次。`symlinked_dir` 保留协议名，文案覆盖文件与目录；非路径替身的云盘 tag 保留占位文件判据。普通文件系统并发替换的最后一次检查到实际读取之间仍有竞态，扫描不声称提供操作系统级的原子 no-follow 打开。
- **不写用户项目**（`open_project` 缺注册表时起草并写注册表是既有 deliberate-boundary，不在这里）；只有 Tavotto 自己的
  内存账。报告里没有绝对路径：脚本 / 素材 / 账本用项目相对 POSIX 路径，项目外的环境只给不透明 `id`
  （`userenvs.env_id`），异常原文（含路径）不出门。
- **预算**（`scanbudget`，新常量；单文件上限与 `importscan.MAX_SOURCE_BYTES` 同值）：目录项 10 万、脚本 400、素材 2 万、
  单文件 1 MiB、累计源码 32 MiB、素材层级 12、墙钟 20 s、取消回调。每一项超限都进账本（`issues`，闭集 code），
  `state` 变 `partial`；**partial + 没找到脚本绝不报「静态项目 / 没有脚本」**（outcome 是 `unchecked`）。设计内的静默剪枝
  （`depth_limit`）只记 `note`，一个脚本都没找到时才升级成 partial。读不动的目录、符号链接目录（不跟进，防环与越界）、
  云盘占位文件（`st_flags` SF_DATALESS / Windows RECALL 位，只看 stat，不读）、过大文件、病态 AST 都是「未核验」条目：
  照样列出、可手动选为目标。通配输出名不上磁盘比对（`glob_disk=False`，避免无界 `rglob`）。
- **目标**：绘图证据（已登记 / 静态产图 / 动态图名）才是 `plot`；工具 / 测试 / 样式模块是 `auxiliary`，不默认当目标、缺包
  缺参不阻塞别的绘图脚本；读不动 / 没核验的是 `unknown`（可手动选）。默认目标只在**恰好一个尚未连接的绘图脚本**时给；
  多个就让用户选（`choose_target`），不同作用域（最近的依赖声明目录）的 requirements 不混装。
  **「已连接」= 登记了且真有可编辑的图（T11）**：`projscan._linked_scripts`——登记的图名里至少一个在项目里有同名图文件，或被某次执行
  捕获过（`probe.was_captured`，与 `unlinked_stems` 同一判据）；目标多一个 `linked` 字段。打开项目时静态扫描先写进注册表的字面量图名
  不算（脚本一次没跑、什么都打不开）——否则只有脚本的项目报 `already_connected`（「图可以直接编辑」）、首跑入口被藏起来。
  只读：文件名比对 + 数据目录 cache 元数据；`linked` 集合进 `evidence_revision`。**判据唯一出处 `probe.linked_scan`**（`linked_scripts` 只取集合；扫描路径注入不跟随链接的探测、相对 stem 校验与预算），第二个消费者是
  素材库脚本清单：`GET /api/registry` 的 `all_scripts[].linked`（T13b：修前前端只看 `registered`，从没运行的脚本显示「已关联 1 张图」）；
  看护 `tests/test_script_probe.py::test_all_scripts_linked_uses_the_scan_predicate`。
  **带运行配置的 cache 只在该配置此刻还能运行时才算证据**（`runconfig.executable_configs_of`）：敏感配置重启后只剩 ID 占位（`argv is None`，打开会得到 `run_config_secret_missing`）、登记读不出 / 来自新版本（`run_config_unreadable` / 新版本 `run_config_unsupported`）时素材清单（`runtimeasset.list_assets`）整个报错、连无参数变体也打不开，该脚本**整个**当没有证据（`executable_configs_of` 原样抛 `RunConfigError`，`probe.captured_stems` 接住回空集；`register_probed` 也因此不声称「已不再关联」），不报 `already_connected`、不藏准备入口。
  **连接性是三态**：预算 / 取消 / 超时在检查前或检查中耗尽（任何原因、任何未连接个数）时 `linkage_known=False`，每个目标的 `linked` 是 `None`（未知，不是临时的 True/False），`target_choice` 一律 `incomplete`、`phase` 为 `action_required / scan_incomplete`，不得落成 `connected` / `single` / `ambiguous`，也不给 `prepare` 动作（仍可重扫 / 手选）——不要再按未连接个数分支。
- **报告**：`phase` 是准备会话词汇的子集（`scanning` / `awaiting_confirmation` / `awaiting_configuration` / `completed` /
  `action_required` / `cancelled`，子集关系由测试钉着），`outcome` 单列事实；`checks` 里环境与依赖恒为 `unknown`
  （`environment.verified` 恒 False，不给推荐），依赖只说声明文件与条数（不带原文行）。`evidence_revision` 是内容证据的
  哈希（脚本签名 / 素材 / 环境线索指纹 / 声明文件 / 账本），耗时与 `observation_seq` 不进；`observation_seq` 单调，进度只动它。
- **服务**（`ScanService`）：单飞（在跑就返回同一轮）；`FRESH_S`（30 s）内的终局报告被重复认领直接复用，之后重扫但
  脚本解析走 `{相对路径: ((size, mtime_ns), 解析结果)}` 缓存（内容证据没变不重解析，不重新体检环境）；`epoch` 进程内单调，
  `drop`（项目关闭）后线程醒来发现自己不是当前条目就丢弃结果；`cancel` 只取消扫描（没有执行 / 安装 / worker 归它所有）。
  SSE `project.scan`（`pj` / `scan_id` / `epoch`）只是「重读」提示。
- **端点**：`POST /api/project/scan`（体只认 `force` / `reason`；202 起新一轮，200 复用）、`GET`（补拉，不会开始扫描；
  404 `project_scan_not_started` = 未开始或后端重启过，客户端重新 POST）、`POST …/cancel`。项目按 `current_ctx()` 认领。

看护：`tests/test_project_scan.py`（行为与服务）、`tests/test_project_scan_zero_exec.py`（哨兵 + 进程 / 网络桩 + AST 门禁）。

## 试运行的终局诊断快照（T04）

`/api/registry/probe` 每次落地（成功或失败）冻结一份 `probe.diagnostic_projection`（`kind=script_run`），响应多一个可选键
`diagnostic: {kind, ref}`（老客户端忽略）。投影只取：终局词汇（`ready` / `error` / `cancelled`）、`error.code`、argv 个数与
`rc_…` 引用、捕获张数、耗时；`error.message` / `params` / `traceback`、`stems`、`entry`、`descriptors`、`stem_conflicts` 不进。

## SVG 图片素材（2026-10-18）

`project_refresh.SVG_EXT` 是静态 SVG 的素材边界。只读零执行；SVG 与同名 PDF 分别保留。
`svgasset.read` 有界读取并复用 `rendercore.svgcheck.parse_svg` 的完整静态白名单。
只删除 Matplotlib 完全匹配的惰性标准 DTD，任何剩余 DTD、实体、外部资源和活动内容仍拒绝；
响应只发送校验过的同一份字节，带 sandbox CSP 与 nosniff。两种已有图片端点均先经项目
路径与会话认证，文件变化后重新校验。物理单位与 viewBox 尺寸换算使用 SVG 的 96 px/in 口径。

只做整图预览、摆放和原图 SVG 导出，不宣称静态 SVG 已有跨格式渲染闭包；不支持的导出
明确报错。看护：`tests/test_svg_assets.py`，含去掉静态白名单后的反证。

## 脚本内容指纹 `sha256` 与「接到 …」（ADR 0211 第一期 6，2026-11-26）

- 注册表条目可选 `sha256`：登记那一刻脚本文件的内容指纹（`registry.script_fingerprint`，小写十六进制，>16 MB / 读不出不记）。
  写入时机只有本来就写注册表的那几下：首次打开起草（`build_draft`）、统一刷新**并入新脚本**（`merge` 带草稿里的指纹，
  已有条目原样、不为刷新指纹单独写盘）、试运行 / 手工登记（`_register_locked`：取此刻字节；脚本此刻读不到就沿用旧指纹）。
  只读打开不写。用户改了脚本、之后没再登记过，指纹就是旧的——对不上退回让用户选。
- 读：`Registry.fingerprint_of()`；非法值当没有；**不进 `entries()`**（`project_refresh` 拿它比相等判 worker 过期）。
  不进本机缓存 / 诊断包 / 遥测（诊断包里 `config.json` 的 `projects` 只留条数；注册表原文不进包）。
  v0.21.3 的 `load_data` 只取已知键（读到 `sha256` 忽略、不报 `registry_invalid`）；它的 `_register_locked` 整条重写被登记的那个
  脚本（那一条的 `sha256` 丢掉，下次本版登记补上），`merge` 只改 stems、保留其余键。
- `GET /api/registry/relink-candidates?script=`（只读）：脚本确实登记着且文件不在 → `matches`（与指纹字节相同的项目脚本，
  不按文件名 / mtime 猜）+ `scripts`（项目全部 .py，手选用）。接回**不另起写入口**：前端 `store/scriptRelink.relinkScript`
  对选中的那份跑现有试运行登记（`/api/registry/probe`，失败零改动；门照旧弹框），跑成了且这张图的就绪度归属换到它才重画；
  只给磁盘图（`runtime:` 图的身份里带脚本路径）。旧条目被认领走 stem 后留 `stems: []` 的空壳（与试运行登记一贯行为相同，维护者 11-26 定：不清理）。
- **参数随接回带走**（维护者 2026-11-26 拍板，`engine/scriptrelink.py`）：`POST /api/registry/relink/prepare {from, to}` 把旧脚本键下的
  运行配置（每条映射成新脚本的新引用、默认随之映射）、答案（含本机上下文侧表）、输入转录复制到新脚本键下并在本机项目设置记待办
  `script_relink_pending`，回映射后的默认配置；试跑用它。`POST …/relink/finish {from, to, ok}`：`ok` 且注册表里新脚本确实认领了图 → 留下；
  否则原样删掉这次加的（新键下不留残留）。门（还差一个决定）不收尾；停在两步之间的待办由下一次 `prepare` / `relink-candidates` 按注册表事实
  收尾（`settle_stale`）。新键下本来就有状态 → 什么都不带。运行许可 / 解释器信任 / 启动记录不带。旧键一个字节不动。
- 按钮文案（`store/scriptRelink.relinkTarget`，不截断）：同名换文件夹「接回 scripts/」、在项目根「接回 项目根目录」、改了名「接回 new.py」，
  文件夹路径超过 24 字符只写最后一级；悬停是完整项目相对路径。
  看护 `tests/test_script_relink.py`、`store/scriptRelink.test.ts`、`components/inspector/ScriptRelinkAction.test.tsx`、`e2e/script-relink.spec.ts`。

## 磁盘文件 → 图：注册表的 `artifacts`（#1251，2026-10-22）

同一脚本里两张**不同**的图写同 stem 的不同文件（`panel.png` 甲 / `panel.pdf` 乙，乙以 `panel-2` 补认领，#1250）时，
文件名 stem 回答不了「这个文件是哪张图写的」。注册表每个脚本条目因此多一个**可选**字段
`artifacts: {项目相对路径(POSIX): stem}`：

- **写入**：`probe.register_probed`（试运行 / 准备会话的登记）与改指表对账（`app._resync_registration`）把一次执行描述符里的
  `original_artifact`（#1250 起按这张图自己存过的格式绑定）经 `probe.descriptor_artifacts` 传给 `discover.register(artifacts=…)`。
  默认整条替换（以这次执行为准，空映射也替换——不沿用陈旧文件）；带运行配置的执行 `append` 并进去（同一张图换了文件时新的让位旧的）。
  **没有执行证据的写入（PUT /api/registry 手工裁决、AI 新建脚本）不传 `artifacts`，沿用已知映射**，只按本次 stems 修剪；
  被别的脚本认领走的 stem / 文件，原脚本里的映射随之摘掉（一个文件只属于一个脚本）。
  **「有歧义就不记」的单一判据是 `registry.unambiguous_artifacts`**（读路径 `load_data` 用它）：同一路径被两个及以上脚本认领就整条不要，退回按文件名 stem，与 JSON 里脚本键的顺序无关，第三个认领者也加不回来；`clean_artifacts` 对同一脚本内归一后同名却指向不同图的键同样丢弃。写路径 `discover.register` 靠「本次执行写出了它，别处认领摘掉」保证落盘文件里没有争用，所以读到争用只会来自手写 / 合并出来的文件。没有映射时文件字节与此前逐字节一致。
- **读取**：`Registry.for_artifact(rel)` 是**「磁盘文件 → 图」的唯一解析出处**——先查 `artifacts`，查不到再退回按文件名 stem
  （老注册表、手写注册表、静态起草登记的图都没有这张表）。app 层包成 `_disk_panel_rel` / `_disk_panel`，凡主语是「磁盘上的这个文件」的解析
  （素材清单、渲染/写回/历史恢复的 worker 解析 `_resolve_engine_worker`、`update_source`、两图同步、AI 目标、准备目标描述符、作废重建、
  `_has_runnable_script`、交接结论表的 stem）都走它，不再各自 `for_stem(path.stem)`。主语是 stem 的（runtime 素材、worker 返回的 stem、
  `_stem_known`）才直接 `for_stem`。新增消费点照此判断，别回到 `for_stem(path.stem)`。
- **兼容**：新版本读没有该字段的老文件 = 行为与按 stem 完全一致；旧版本读新文件，`load_data` 只取已知键，未知键忽略（旧版本整条重登记该脚本时会丢掉
  映射，回落按 stem，不崩）。
  `Registry.entries()` 在该脚本有映射时带 `artifacts` 键（与磁盘条目同形）：`project_refresh` 用「登记时的条目 == 此刻 `entries()`」判一次执行是否仍有效，少这个键会让刚跑完的活 worker 被当成过期收掉（`tests/test_export_svg.py` 的 EPS 同基准用例钉着）。表是派生数据，坏条目（非字符串 / stem 不在本脚本 stems 里 / 同一路径被两个脚本认领）静默丢弃，不让注册表打不开。
- **写回**：打开 `panel.pdf` 得到乙（`panel-2`），编辑与基线归乙；`_write_source_files(stem=…)` 的目标仍是 `src` 同名的 `WRITE_BACK_EXT` 文件，
  经 `_own_write_back_targets` 去掉别的图的原件（`panel.png`），只写 `panel.pdf`。`write_back_foreign_file` 守卫不变（`src` 本身是别的图的原件才拒）。
- **一张图的全部文件**：描述符新增可选字段 `artifacts`（该图写过的**所有**磁盘文件，含 `original_artifact`；`original_artifact` 语义不变，仍是首选原件与写回目标）。
  捕获层 `figsession.artifacts_of` 与 `original_artifact` 同源（`figcapture.find_artifacts`：它写文件时的 stem、只认它存过的格式、每个存在的都收；
  不知道格式时只取首个，不把别的图的文件算进来）。乙存 `panel.pdf` + `panel.svg` 时两个都记到 `panel-2`。空时 payload 里没有这个键（旧描述符字节不变）；
  worker ↔ 主进程协议是加字段，旧一侧忽略，没有严格同源对。`probe.descriptor_artifacts` 汇总各图的文件：**同一路径被两张不同的图都声称（都存过 `panel.pdf`）时不记**
  ——那里没有「谁最后写」的证据（该判据在捕获层 `note_savefig_writer`，#1250 的原件归属只按「自己存过的格式」绑定），不记 = 退回按文件名 stem，不猜。
- **CLI 与 app 的回执键**：`tavotto open <panel.pdf>` 的目标 stem 由 `handoff.resolve_target` 经 `Registry.artifact_stem` 解出（同脚本另一张图写的 `panel.pdf` → `panel-2`），
  app 记交接回执（`_handoff_target_stem` / display-ack）用的是 `_disk_panel_rel` → 同一个 `Registry.artifact_stem`。**CLI 轮询的键 == app 记账的键，由这一个函数算出，不许各写一份。**
  CLI 打开 `?open=panel-2` 时前端按 stem 没有磁盘面板（`panel-2` 不是文件名），落到 runtime 素材 `panel-2`，这就是乙。注册表不存在 / 读不了 = 文件名 stem（与此前一致，损坏的报错仍由 `ensure_registered` 给）。
- **素材盘点与交接落地（真机验证补的回归）**：`project_refresh.iter_assets` 里「同目录同名 PDF 压掉位图」的「同名」= 同一张图（`figure_key_of` → `Registry.artifact_stem`），
  不是文件名 stem 相同：注册表说 `panel.png`（甲）与 `panel.pdf`（乙）是两张图时各是一份素材，同一张图存的多种格式照旧矢量优先。`/api/panels` 在 stem 与文件名 stem
  不同时才发 `stem`（没有映射的项目响应不变）；前端凡主语是「这张图」的匹配都走 `lib/panelStem.ts`（`panelStemOf` / `panelStemOfFileId`，`stem ?? 文件名 stem`）：`openRequest.findByStem`、Figure 选择器、素材库「同源」配对、`useServerEvents` 的 `panel.file_changed`（stems → 文档面板，否则乙不会标 stale）、`pngRebuild`；主语是文件名的（导出文件名、写回目标文件名与报错里的名字）仍用 `stemOf`。**前端不拿异步加载的素材清单去推断「这个文件是哪张图」**：`panel.file_changed` 事件由后端 `_panel_files_of_stems`（`figure_key_of` / `Registry.artifact_stem`，与素材盘点同一出处）直接带上这些图在磁盘上的**所有**文件 id（`files`，与 `/api/panels` 的 `id` 相同；含被同一张图的 PDF 让位隐藏的位图——`iter_assets(include_shadowed=True)`，排版里留着的 PNG 面板不能因为素材盘点不再列它就收不到事件；同 stem 另一张图的文件不算）；**只发完整的列表**：枚举用 `strict=True`，任何一处读不动就不带 `files`（前端退回按文件名 stem），不「部分带」、不发空数组。`artifacts` 的键是**磁盘上的真实文件名**（`figcapture.find_artifacts` 列目录取，扩展名大小写原样，`panel.PDF`），与素材盘点的 id 逐字相同，`for_artifact` 精确匹配、不做大小写归一（只有一个出处：真实文件名）；判「是不是真磁盘」用 import 时的 `_DISK_ISFILE`，不拿 `os.path.isfile` 模块属性比（worker 沙箱会替换它）；列目录用 import 时捕获的真 `os.scandir`（`_DISK_SCANDIR`）——worker 的 `install_probe_observer` 会把 `os.scandir` / `listdir` 换成记账版，Tavotto 自己找原件的列目录不是用户脚本的探测，不能进缺失输入诊断；CLI `tavotto open <手输路径>` 先经 `handoff._real_rel` 逐级列目录规范成磁盘真实文件名（精确同名优先，否则取唯一的不区分大小写匹配）再查映射，前端非 runtime 面板按 fileId 精确匹配，不依赖 `assetStore`、没有跨事件状态；事件没有 `files`（老后端 / 后端算不出）才退回按文件名 stem；`pngRebuild`（重建为可编辑图）的 stem 由后端 `GET /api/panel-stem?id=<fileId>`（`Registry.artifact_stem`）给出权威值——**不从素材清单取**：被同一张图的 PDF 让位隐藏的 PNG 不在 `/api/panels` 里（e2e `guarded-png-activation` 的单图场景就是这样），清单也可能被试运行的刷新清空；取不到就不猜、交给 Figure 选择器，绝不退回文件名 stem；这一步 await 在 guard / origin 捕获之后、回来立刻复核，所以
  `?open=panel` 落到甲、`?open=panel-2` 落到乙，**两者都落在磁盘素材上**，CLI 等的键仍是 `Registry.artifact_stem` 算的那个。协议没变，老 `?open=<stem>` 链接照旧。
  `runtimeasset.has_disk_original` 按 `artifacts` 判一张图有没有自己的原件，乙不再同时以磁盘素材与 runtime 素材双列（没有映射条目的图仍按文件名找）。
- **已知未覆盖**：同一路径被两张图都写过时（见上）退回按文件名 stem，不论谁最后写。
看护 `tests/test_artifact_stem_map.py`（注册表 / register 语义 / 假 worker 端点 / 真 worker 同 stem 夹具登记→解析）。
- **`/api/registry` 的 `foreign_scripts`（ADR 0143 修订「项目内入口」）**：项目内认得出语言的 `.R` / `.r` / `.m`（`discover.iter_foreign_scripts` = `_iter_py` 换后缀，
  同一套剪枝；`sourcelang.detect_file` 判语言，判不出的不列）。**独立于 `all_scripts`**：它们不进探测、依赖准备、可运行脚本判据，也不被静态起草 / 注册表认领。

- **`.ipynb` 抽成同名 `.py`（ADR 0179，`engine/notebookscript.py`，纯标准库、Flask 父进程一侧）**：`/api/registry` 的 `notebook_scripts` = 项目内**还没转**的笔记本（`discover.iter_notebooks` = `_iter_py` 换后缀，同一套剪枝；
  只看文件名与文件头、**不解析笔记本**；同目录里有一份标记指名它、且 mtime 不早于它的 `.py` 就是「已转过」，不列）。独立于 `all_scripts`，不进探测 / 依赖准备 / 静态起草。
  * **抽取是纯函数**（`extract`）：只认 nbformat 4；只取单元 `source`，`# %%` 分隔、Markdown 留 `# ` 注释；IPython 专有语法**让 `ast.parse` 指出哪一行不合法再注释**（不按行首猜，括号里的 `% 3` 续行不会误伤），保留原文 `# [notebook] …`，
    Python 型单元魔法（`%%time` 等）只注释首行、其余整单元注释；整份 `ast.parse` 核验不过不落盘（`notebook_syntax_error` 只带 `{cell, line}`，不带内容）。
  * **落盘 `place`**：同目录同基名，候选名 `名.py` / `名 (notebook).py` / `名 (notebook 2).py`…；正文相同复用；**仅当**有标记、标记指这个笔记本、现有正文哈希 == 标记哈希（没被改过）才原子替换；其余一律不碰、看下一个候选（判断不了就当改过）。
    名字不分大小写比较、符号链接当用户的、基名过 `assetimport.clean_name`、写入先隐藏临时文件再 `place_exclusive` / `publish_file`、`assetimport.LOCK` 串行化。路径只经 `projectenv.contained_path`。
  * 端点 `POST /api/notebook/extract`（JSON，项目相对路径）与 `/api/notebook/import`（字节，只写项目根）都在会话 guard 之后；错误码 `notebook_*` 在 `notebookscript.ERRORS` 与两份 errors.json 同时出现，写入失败复用 `asset_import_*`。
  * 看护 `tests/test_notebook_script.py`（含「被改过的生成件不被覆盖」反证）、`tests/test_error_codes.py`。

- **登记撞上 Windows 共享冲突时重试整段读-改-写（2026-12-18）。** `discover.register` 遇到注册表替换被拒（WinError 5 / 32 / 33）就重读注册表
  再并入、再写，合计约 1 秒；试运行、准备会话、R 取图共用这一处。不许改成只重放 `os.replace`：期间别的进程写进去的登记会被盖掉（ADR 0140 §九）。
