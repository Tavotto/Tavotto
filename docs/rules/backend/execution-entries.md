# 两条执行入口：safe worker 与 native bridge（ADR 0014 / 0020）

> 原文出自 `src/tavotto/AGENTS.md`「两条执行入口：safe worker 与 native bridge（ADR 0014 / 0020）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_worker_roundtrip.py`、`tests/test_install_dir_bytecode_free.py`、`tests/bridge/test_bridge_namespace.py`、`tests/bridge/test_bridge_thread_model.py`、`tests/test_import_architecture.py`、`tests/test_foundation_first_open.py`、`tests/test_unreadable_import_skip.py`、`tests/test_foreign_abi_path.py`、`tests/test_os_policy_block.py`、`tests/test_gui_backend_neutralized.py`、`tests/test_package_entry.py`、`tests/test_package_entry_parity.py`、`tests/test_package_entry_e2e.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 180
改到: `figsession.py`、`wireproto.py`、`bridge_runner.py`、`bridgeboot.py`、`worker.py` 的装载形态
主题: 两条执行入口：safe worker 与 native bridge → `execution-entries.md`
必守要点: 编辑语义只有一份；用户的同名模块永远赢；native 侧不起后台线程
-->

**Figure 到手之后的编辑语义只有一份**（总纲原则 1）。两条入口的分工：

| | safe worker（`worker.py`） | native bridge（`bridge_runner.py`） |
|---|---|---|
| 解释器 | Tavotto 挑（`pool` 五级优先） | **用户 invocation 里那一个**，绝不静默替换 |
| cwd | 沙盒（写入边界） | **用户的原样**（继承） |
| argv | `[脚本自身]` | **用户的原样** |
| env | bundled 时 `child_env()` 清洗 | **原样继承**；只额外注入 `TAVOTTO_BRIDGE_TOKEN`，且子进程一起来就摘掉 |
| savefig | 吞掉（不写盘）+ 捕获 | **透传**（照常写文件）+ 捕获 |
| 写/删守卫 | 有 | **无**（脚本拥有用户的全部权限——文案必须与此一致，绝不声称沙盒） |
| stdout | 重定向到 stderr | **原样是用户的** |
| 控制通道 | stdin/stdout 行协议 | 127.0.0.1 loopback + 一次性 token |
| 编辑语义 | `figsession.LiveFigureSession` | **同一个** |
| 协议信封 | `wireproto`（worker v1） | **同一个**（只多一个 `continue`） |

改动纪律：

- **safe worker 的 Matplotlib 默认字体索引自救**（反馈 AADF）：握手后、首次执行用户脚本前，若当前
  `fontManager` 里没有指向现存文件的默认 TTF 字体族，则用 Matplotlib 自己的 `FontManager()` 重新枚举，
  仅当新索引确有可用默认字体时合并进原管理器；保留既有字体与对象引用，只移除已失效的默认字体条目。
  不改用户的磁盘字体缓存；枚举也找不到默认字体时保留原错误。正常索引不枚举。放在 build 看门狗内，避免
  字体扫描超过 worker 握手时限；native bridge 保持用户进程原样。看护 `tests/test_worker_font_cache_recovery.py`。
- **`figsession` / `wireproto` 是两条入口共用的。** 改它们等于同时改两条
  入口——先跑 `tests/test_worker_roundtrip.py` 与 `tests/bridge/` 两套。
- **safe worker 与 native bridge 用同一份 `bridgeboot` 装引擎模块**（issue #447 / FO19，
  ADR 0057 §四）：`worker.py` 摘掉 CPython 塞进 `sys.path[0]` 的 engine 目录、按文件路径装
  `bridgeboot`、`load_engine_modules(HERE, _ENGINE_MODULES)` 一次装完整条平铺 import 闭包进
  `tavotto_bridge_runtime.*`，顶层 `manifest` / `overrides` / … 还给用户。`_ENGINE_MODULES`
  必须等于闭包：`tests/test_runtime_build.py` 从它反推 spec 的 datas，
  `tests/test_import_architecture.py` 要求它逐条登记成 worker.py 的 `extra_edges`。
- **用户脚本的 `sys.path` 顺序（safe 与 native 同一语义）**：脚本所在目录在 `sys.path[0]`，与 `python 脚本.py`
  逐字相同；safe worker 在此之外把项目根（图库根）**追加到末尾**（site-packages 之后，
  `worker._put_project_on_path`），所以项目根里的 `paper_style.py` 之类帮手模块照样 import 得到，但项目根里恰好有
  同名文件夹（整份库源码 `celerite/`）**盖不住**环境里装好的同名发行包——没装时才退回项目根那一份。**绝不要把项目根
  `insert(0)`。** 静态侧是同一个模型，三处要一起改：`importscan._search_roots`（项目根排在标准库之后，只有项目根里的
  `random.py` 遮蔽不了标准库）、`importshadow.detect(late_roots=…)`（项目根里的同名包要有 traceback 帧证据才算遮蔽，
  且说明改为「装同名发行包能修」）、`diagdetail` 的遮挡扫描（不再列项目根）。看护 `tests/test_syspath_order.py`。
- **两条入口里都绝不能出现裸的兄弟模块 import。** engine 目录在 bridge 里是
  **临时**上 `sys.path` 的（装完就收回），用户项目里完全可能有同名的
  `manifest.py` / `overrides.py` / `config.py`。兄弟模块一律在**模块层**平铺 import
  （装载期解析，那一刻 engine 目录在 `sys.path[0]`、用户同名模块已从 `sys.modules`
  摘走），函数体内的裸兄弟 import 在用户代码之后才执行、命中的是用户的文件；新平铺
  进来的模块要登记进 `bridge_runner._PHASE2` / `bridgeboot._TOPLEVEL_TO_RESTORE`
  （`overrides._sibling(...)` 那条延后访问器 2026-09-17 随 manifest ↔ overrides 环一起删掉；
  结构性守卫：`tests/bridge/test_bridge_namespace.py::test_no_bare_sibling_import_survives_in_overrides`，
  装载清单与 `tests/import_architecture_baseline.json` 的 `extra_edges` 对拍在
  `tests/test_import_architecture.py`）。
- **装载引擎代码的那一段不写字节码**（QA REL-01-B1）：engine 目录就是安装目录（macOS 上在
  签过名的 `.app` 里），用户解释器不一路带 `-B`（会关掉用户整个进程的缓存；native 档明令不加标志；
  safe worker 只在解释器启动期带，见下一条）。所以 `worker.py` / `bridge_runner.py` 按文件装 `bridgeboot` 的那一下、
  `load_engine_modules` 的装载窗口、`projectenv._PROBE_SRC` 执行 `worker.py` 那一段各自把
  `sys.dont_write_bytecode` 打开、finally 还原；一次性的 `discover.TARGET_PARSE_ARGS` 直接带 `-B`。
  新增「用户解释器执行安装目录里的引擎代码」的入口，要在 `tests/test_install_dir_bytecode_free.py`
  加一条（它两条边都钉：安装目录零 .pyc、项目外的用户模块照常缓存）。
- **safe worker 不往用户项目目录里写字节码**（2026-09-28 Windows 实测：entry=main 按模块 import 脚本，
  项目里多出 `__pycache__/fig_data.cpython-312.pyc`，而 `python fig_data.py` 从不写它）：`worker.build`
  在第一次 import 用户代码之前装 `_suppress_project_bytecode`——`SourceFileLoader.set_data` 对落在项目根 /
  脚本目录之下的 `.pyc` 不写，**但当前解释器的包目录（`sysconfig` 的 stdlib / purelib / platlib）之下的照写**
  （项目根里的 `.venv` 是用户的环境）；只认包目录、不认整个前缀——前缀包住项目或就是项目根（`python -m venv .`）时
  项目源码照样不写。只挡项目目录、不是 `-B`：项目外的包照常缓存。native 档不装（它的契约是与 `python fig.py`
  逐字相同）。看护 `tests/test_install_dir_bytecode_free.py`（两种 entry + 项目内 `.venv` + 前缀包住项目 + venv 就在项目根）。
  **守卫在解释器启动之前就生效**（#736）：项目本来就在 PYTHONPATH 上、里面有 `sitecustomize.py`（或 `.pth` import
  项目模块）时，那些代码在 site 初始化阶段就被 import，早于 `build()`。所以非内置解释器以
  `runtime.worker_args(bundled=False)` = `-B -X tavotto_project_bytecode` 起（Python 池、workerd 规格、
  `deprepair.worker_self_test` 三条路径同一个出处）：启动期整个进程不写，worker.py 第一段
  `_startup_bytecode_guard` 看到标记就按命令行上的项目根装守卫、再把字节码写入还给用户（他自己设了
  `PYTHONDONTWRITEBYTECODE` 就保持不写）；之后 import 的包照常缓存。代价只在启动期（site 初始化时 import 的
  site-packages 小模块不写缓存）；`-B` 会经 `sys.flags` 传给用户脚本用 multiprocessing 起的子进程（它们不写字节码，
  结果不变）。内置 runtime 没有标记，`-B` 一路有效。看护同一文件的
  `test_project_code_imported_at_interpreter_startup_writes_no_bytecode`（项目里的 sitecustomize 当传感器、先证明它活着）。
- **native 的函数入口只有一种来源**（ADR 0127 修订 2026-11-18）：库式模块（没有守卫、顶层不画图）由 `discover.native_entry_of` 判 `call`，
  桌面 / MCP 的 native 启动带 `--entry`，`bridge_runner.run_script_entry` 跑完模块再调它；别的场合 native 仍是 `python fig.py` 原样。
  够不到入口（`unreachable`）不起 native。终端 `tavotto run` 不带入口。看护 `tests/test_native_function_entry.py`。
- **`bridge_runner` / `bridgeboot` 启动阶段不许 import matplotlib**，
  钩子挂在 `sys.meta_path` 的后置 import 回调上。
- **native 侧不许起后台线程**：Figure 归主线程，`LiveFigureSession` 有线程
  身份断言兜底（源码判据在 `test_bridge_thread_model.py`）。
- **spike 不是产品**：`python -m tavotto.engine.bridge_spike` 没有稳定契约、
  没有接进 `tavotto` CLI，别在文档 / 官网 / release notes 里提它。
  **产品入口是 `tavotto run`**（`docs/rules/backend/tavotto-run-control-plane.md`）。

## 包里的脚本按模块运行（ADR 0196）

**主语是「产品此刻怎么跑这份脚本」**：脚本在包里（`plots/__init__.py` + `plots/fig.py`）且顶层有相对导入（`from .helpers import tidy`）时，`python plots/fig.py`
必然 `ImportError: attempted relative import with no known parent package`。这时两条入口都按 `python -m plots.fig` 的方式运行它，
**只在原样跑必然失败的形状上生效**——所以不违背「与 `python fig.py` 一致」（维护者 2026-11-19 裁决）。

- **判据唯一出处** `engine/pkgentry.resolve`（AST 零执行，判不出就不改，一律回 None）：登记入口是 `__main__`（桌面 native 由 `plan_for` 传登记入口、函数入口同样不改；`nativefallback.launch` 不知道登记入口时传 `None` = 整份脚本，判据照常——safe 对函数入口的包脚本本来就是 ImportError 而不是被拦，不会走到回退）；脚本顶层**直接语句**里有
  `ImportFrom.level > 0`（`try` / `if` / `def` 里的不算，`level` 不超过包层数）；脚本目录往上每一级都有 `__init__.py`（普通文件）；包根的上一级仍在项目根内
  （项目文件夹本身也是包时，包链含项目文件夹名、`sys.path[0]` 是项目上一级，不再往外爬；ADR 0196 修订 2026-11-19）；路径无符号链接 / junction；包名与 stem 是合法标识符；命名空间包 / 读不了 / 语法错误 / 影子脚本都不改。
- **装配点只有两个构造函数**：`execspec.safe_spec`（safe）与 `execspec.desktop_native_spec`（桌面拥有的 native；`_native(package_as_module=True)`）。所以池的三条 spawn 路径、
  `preparation.plan_for`、MCP 打开图、`nativefallback.launch`（Safe→Native 回退）同源，别处不另判。**终端 `native_spec`（`tavotto run fig.py`）不改**：
  不传 `package_as_module`，`ExecutionSpec.__post_init__` 也拒绝终端拥有的 native 带 `module_name`。
- **身份不变（硬要求）**：`ExecutionSpec.module_name` 是正交字段，`target_kind` / `target` / `stable_payload()` 一字不变，描述符、资产 id、修订、注册表条目都照旧。
  **不要把 `target_kind` 翻成 `module`**（那会把 `target` 变成模块名，身份就换了）。argv 只在判据成立时多 token：worker `--as-module <模块名>`；bridge
  `--as-module <模块名>`（`--target-kind script --target <脚本>` 不变：runner 的描述符 / 资产 id / 指纹由它派生，翻成 module 会让指纹里的 `target_kind` 变）；没有相对导入的脚本 argv 逐字节不变（golden）。
- **`sys.path[0]` 不传，子进程自己推**：`bridgeboot.package_path_root(脚本路径, 模块名)`（safe worker 与 bridge 同一个）从脚本路径往上数层得出包根的上一级，
  对不上就回 None——worker 照旧 `run_path`、bridge 回退成按脚本运行，**绝不猜**。这样 `sys.path[0]` 与 `co_filename`（`executionfact.on_user_entry`、各处 `_script_frame_line` 比的路径）同源。
  cwd 规则不变（safe 沙盒 / 桌面脚本目录或项目根），脚本目录**不**上 `sys.path`（与 `python -m` 一致）；safe 仍把项目根追加在末尾。
- **safe worker 保留全部守卫**：`runpy.run_module(alter_sys=True)` 在原来 `run_path` 的位置调用——守卫装好、绊线 arm 之后才 import 父包的 `__init__.py`（那是用户代码）；
  入口脚本经 `_capture_entry_sha` 只从源码编译并记摘要（`run_module` 走 loader，不这么做会读旧 `.pyc`，`pre == post` 的括号论证不再成立）；
  顶层包名已被别处的模块占用在 `sys.modules` 里时照旧 `run_path`。
- 看护 `tests/test_package_entry.py`（判据 + 装配）、`tests/test_package_entry_parity.py`（真 `python -m` / bridge / safe worker 逐字段对拍，safe 不写 `__pycache__`，普通子目录脚本 argv 逐字节不变）、
  `tests/test_package_entry_e2e.py`（真 sidecar：包里脚本 `completed`、图身份是 `plots/fig.py`、原文件不变；safe 被拦后回退 native 同样按模块运行）。
  静态模型（`importscan` 的 `sys.path`）仍按脚本目录解析，包内**绝对**同级导入（`import helpers`）按模块运行时与 `python -m` 一样失效；改判据要同看 ADR 0188 的反查前提。

## 跳过读不了的 import 位置（ADR 0153）

**safe 与 native 同装一个查找器，这是对 native「与 `python fig.py` 一致」的有意偏离**（用户 2026-10-30 裁决，反馈包 TVD-HZ0A）：
`sys.path` 里某处「找到了模块、origin 打开却抛 `PermissionError`」时，CPython 就地失败、不往后找；用户脚本往 `sys.path` 塞了当前账户读不了的
项目外目录（别的账户建的依赖夹）时，整个 `import pandas` 就挂在上面。

- **唯一装配点** `bridgeboot.install_unreadable_import_skipper()`：`worker.py`（装好 `bridgeboot` 之后，传回调写 worker.log）与 `bridge_runner.py`
  （不写 stderr）各调一次，别另写第二份。查找器 `bridgeboot.UnreadableImportSkipper` 挂在 `sys.meta_path` **紧挨 `PathFinder` 之前**，
  不抢内置 / 冻结模块；常规路径与 `PathFinder` 那一次查找逐字相同，只多一次 `open(origin)`。
- **只在读不了时生效**：文件加载器 + origin 抛 `PermissionError` + 缓存字节码也读不了；去掉候选只在副本上做，`sys.path` / `__path__` 不动；
  全部读不了 → 返回最初的 spec，由 loader 原样抛最初的 `PermissionError`；不吞别的异常、不改写 `ImportError`。
- **留痕**：worker.log 的 `[import-skip] {json}`（safe）+ 回执 `runtime.import_skips`（两条入口；公开面只有模块名，路径只在诊断包的私有回执里，
  唯一投影 `receipt.project_import_skips`）。
- **残余失败先走一键安装，兜底才是一句话**：`bridgeboot.unreadable_folder_fact`（项目外、脚本运行期间新加进 `sys.path`、不在解释器前缀 / 包目录下，且文件是查找器登记过的「命中但读不了」的模块文件——数据文件的权限错误不算）→ 错误带
  `unreadable_folder.{folder, module}`（只有名字）→ `pool.unreadable_folder_error`：模块能映射到 PyPI 包名（`depresolve` 现有的表）且这个项目里还没装过它（记账只在安装成功提交后，`deprepair._run_install` → `pool.note_unreadable_install`，按项目区分） →
  **现有的 `missing_dependency` 错误**（一键装进受管环境，下次运行查找器跳过读不了的那一处）；`app.py` 的可信解析给不出安装名、或装过一次后同一处仍读不了 →
  稳定码 `import_folder_unreadable`（一句话卡；Windows 上主按钮是「修复权限」，见下）。AI 修复提示词 3g：装进受管环境有效、换解释器无效、不改脚本不动文件夹。
- 看护 `tests/test_unreadable_import_skip.py`（含两条入口各一条真 worker 端到端、变异：删掉装配调用即红）。
- **一键修复权限（Windows，ADR 0153 修订 2026-10-30）**：`engine/folderrepair.py`（Flask 侧，纯标准库）。完整路径只在失败事实的私有键
  `unreadable_folder_private`（worker / bridge 同一份 `bridgeboot.unreadable_folder_facts`；敏感运行的白名单不放行），
  `pool.unreadable_folder_error` 换成服务端令牌就地丢弃（**不进 `err.extra` / 公开投影 / 遥测 / 日志**）；`params.repair_token` 是前端按钮的唯一入口。
  `POST /api/engine/folder-repair {token}`：只收令牌、要 `_page_authenticated()`、路径动手前 `validate_target` 对真实路径再验（每一条拒绝一个用例）、
  提权前 `scan_for_links` 不跟随地拒绝子孙里的重解析点 / 超限，一次 UAC 提权跑 `icacls <目录> /setowner *S-1-5-32-544 /T /C /L /Q` + `icacls <目录> /reset /T /C /L /Q`（argv 由 `build_commands` 唯一给出；不用 takeown，其确认值随语言变；提权脚本内先以备份语义（SeBackupPrivilege + `FILE_FLAG_BACKUP_SEMANTICS | OPEN_REPARSE_POINT`，`folderrepair._WALK_SOURCE`）遍历整棵树再动手：201 链接 / 203 超限 / 202 遍历失败；Windows 真机手动用例 `scripts/dev/verify_folder_repair_windows.ps1`）、事后复核仍读不了算失败。
  不放宽任何一条验证；加新的拒绝条件加在 `validate_target` 并配用例。 静态关卡：脚本会改 `sys.path`（`importscan` 的 `sys_path_modified`）时，表外无可信映射的未装模块不在运行前问包名，记入 `JointPlan.deferred_unverified` 先跑一次（`depplan.plan`）；延后不看目标环境静态索引读没读全（那只决定预填，ADR 0153 补记 2026-11-18）。看护 `tests/test_folder_repair.py`。

## 中和写死的 GUI 后端（ADR 0195）

**safe 与 native 同装一个包装，这是对 native「与 `python fig.py` 一致」的有意偏离**（维护者 2026-11-19 裁决）：Tavotto 永远不弹窗口，脚本写死 `matplotlib.use("TkAgg")` / `"Qt5Agg"` / `"MacOSX"`
之类时，没有对应 GUI 库的环境只会 `missing_dependency`，换 Python 救不了。

- **只对 GUI 后端**：判据唯一出处 `bridgeboot.GuiBackendNeutralizer.is_gui_backend`，以 matplotlib 自己的后端登记表（`backend_registry` INTERACTIVE / 旧版 `rcsetup.interactive_bk`）为准、大小写不敏感，判不出 = 不动。
  Agg / pdf / svg / ps / cairo / `module://…` 原样尊重；用户先选了显式非交互后端（`use("pdf")`）再要 GUI 时不换掉它。
- **唯一装配点** `bridgeboot.install_gui_backend_neutralizer()`：包 `matplotlib.use` 与 `pyplot.switch_backend`（pyplot 首次建图按 `rcParams["backend"]` 切后端也经它，故 `rcParams["backend"]` / `MPLBACKEND` / matplotlibrc 也被挡）。
  `worker.py` 在 `matplotlib.use("Agg")` 之后、`figcapture.freeze_trusted_surface` 之前装 `patch_matplotlib`，pyplot 载入时（与 show 捕获同一时刻）装 `patch_pyplot`；`bridge_runner.py` 只在 `PostImportHook` 回调表里登记（`matplotlib` / `matplotlib.pyplot`），**不提前 import matplotlib**。别另写第二份。
- **`matplotlib_patched` 不许被触发**：已基线的 `matplotlib` 模块里，包装必须先于基线冻结（safe 在冻结之前；native 基线首次存盘才拍，晚于 import 钩子）；pyplot 是首次见到的模块，`figcapture._module_origin_ok` 认引擎目录来源。基线之后才替换会被 `_changed_entries_are_library` 判成被 patch——别把装配挪到冻结之后。
- **native 的 `plt.show()`** 本来就不调用真 show（进屏障 / `block=False` 立即返回），不进 GUI 主循环。
- **留痕**：worker.log `[gui-backend] {"backend": "tkagg"}`（safe）+ 回执 `runtime.gui_backends_neutralized`（两条入口；native `--report` 同名字段）；只有登记表里的后端名，公开投影唯一出处 `receipt.project_gui_backends`。
- 看护 `tests/test_gui_backend_neutralized.py`（模拟无 tkinter 的真子进程：safe / native 各七种写法、`MPLBACKEND`、非 GUI 对照、`save_moment` 仍 `restored`；变异：去掉装配，端到端必须红）。

## 跳过外来 ABI 的私有依赖文件夹（ADR 0154）

脚本把 `pip install --target` 出来的私有目录插到 `sys.path` 最前，里面的编译扩展是为**别的** Python 小版本编的（TVD-ZCR4：cp312 的 `.kegg_python` 对 3.14 的环境）。
换 Python 版本救不了；让那个目录对这个项目不生效，**脚本与目录都不动**。

- **识别**只有一处 `bridgeboot.foreign_abi_facts`（worker `_foreign_abi_fact` 与 bridge `_foreign_abi_extra` 共用）：异常链里有 `ImportError`、证据文件（`ImportError.path` / traceback 帧）
  落在 `sys.path` 目录 D 下、D 不在解释器包目录 / 脚本目录 / 项目根（或其祖先）之下、D 下该顶层包里有 ABI 标签不符的扩展（`abi3` 与无标签算兼容）。不解析报错文字。
  `pool.foreign_abi_error` → 稳定码 `import_folder_abi_mismatch`（先于缺依赖与读不了判）；路径只在私有键，换成 `pathignore` 令牌就地丢弃。
- **补救**：名单存项目设置 `ignored_import_paths`（`engine/pathignore`，唯一出处；项目根与祖先永不收）；`ExecutionSpec.ignored_paths` → `--ignore-paths`（`worker_argv` / `bridge_argv` 同一个参数，
  三条 spawn 路径从 `pathignore.paths_for` 取，进 argv 所以会话身份随之变）；`bridgeboot.IgnoredImportPaths` 装在读不了查找器 / `PathFinder` 之前，只管顶层导入，**只对名单里的目录生效**，
  用户的同名模块照旧赢，`sys.path` 不动。改名单 = `pathignore.remember`（令牌端点 `POST /api/engine/path-ignore` 与 AI 修复的 `ignore_import_folder` 工具共用）+ 关这个项目的会话。
- 看护 `tests/test_foreign_abi_path.py`（识别的误判面、过滤器、名单与令牌、argv 同源、两条真入口端到端；变异：不装过滤器端到端必须红）。

## Windows 系统安全策略拦下编译扩展（TVD-4H2M，ADR 0148 修订 2026-12-01）

「智能应用控制」/ WDAC / AppLocker 拒绝装载没有签名的 `.pyd`：换 Python、装包、装 VC++ 运行库、改脚本都必败。
- **识别**只有一处 `bridgeboot.os_policy_block_facts`（worker `_os_policy_fact` 与 bridge `_os_policy_extra` 共用；非 Windows 恒空）：沿异常链（≤16 层，下一环取法同 traceback：有 `__cause__` 走它，否则 `__suppress_context__` 为假才走 `__context__`；遇 `ModuleNotFoundError` 即停，缺依赖的装包诊断不被更早已处理的策略错误盖掉）找 `ImportError`，其 `.msg` 是
  CPython 加载器的形状，系统文案等于**本进程** `ctypes.FormatError` 对闭集 `OS_POLICY_WINERRORS`（与壳共用 `tests/golden/windows_policy_blocks.json` 验证，ADR 0130）的结果（去首尾空白与结尾句点再比，与「找不到错误号」占位文案相同的不算），
  或回退形状 `DLL load failed with error code <号> while importing <模块名>`。不匹配任何语言的字面量。`module` 取被拦文件相对 `sys.path` 目录的顶层段（`ImportError.name` 只是扩展最后一段）。
- 事实 `os_policy_block = {winerror, policy, module?}` 不带路径与文案；敏感运行的白名单放行它，`module` 只按 `_module_attributable_to_script` 带出（bridge 带参数运行一律不带）。
  native 两个出口都带：屏障上的 `script_error` 与没到屏障时的 `exit` 帧（`nativesession.os_policy_block()` → `app._native_run_error`）。
- `pool.os_policy_block_error` → 稳定码 `module_blocked_by_os_policy`（紧随 foreign ABI、先于缺依赖与读不了判）。
- 看护 `tests/test_os_policy_block.py`（误判面、敏感纪律、两条真入口端到端——非 Windows 上由脚本自己替换平台与 `FormatError`，是模拟）、
  `tests/test_windows_regressions.py` 里只在 Windows 跑的真文案用例。

## 图片内容与扩展名不符（TVD-3MWS）

用户把 JPEG 存成 `x.png`：matplotlib 对 `.png` 直接用 PNG 解码器、不嗅探内容，`plt.imread` 以 `SyntaxError: not a PNG file` 收场；直接用 Python 跑同样失败，**与安全运行 / 环境无关**。失败那一刻把这条事实交给失败卡和 AI 修复，不改脚本、不改图片、不自动转换格式。

- **识别**只有一处 `bridgeboot.image_format_facts`（worker `_image_format_fact` 与 bridge `_image_format_extra` 共用）：异常链（≤16 层）里有 PIL 的解码失败（`UnidentifiedImageError`，或抛出点在 PIL 包里的 `SyntaxError`，按模块 / 帧认、不解析消息）；
  PIL / `matplotlib.image` 帧里的 `fp` / `filename` / `fname` 一类局部变量取到被读的文件，且在项目根或脚本目录之内（项目外一律不报）；读前 16 字节嗅探真实格式，与扩展名所属格式不同才产出 `{file?, claimed, actual, ext}`。
  一致 / 嗅探不出 / 读不了 / 任何意外 → `{}`，绝不盖掉原来的脚本错误。敏感运行：`file` 与任一 argv token 有关（casefold 子串，任一方向）就不带，只带格式；该键在 `diagnostic_response` 的敏感白名单里（值本身已按此清洗）。
- **失败码** `pool.image_format_error` → `image_format_mismatch`（在读不了之后、缺依赖之前判；格式名 / 扩展名按闭集核对，畸形事实不信），参数来自 `pool.recovery_params`。
  失败卡一句话 + 现成的「再试一次」主按钮（不新增端点）；AI 修复系统提示 3i 明令不怀疑安全运行 / 环境、不改脚本、不动图片，`change_python` 对它直接 `python_change_not_applicable`。
- 看护 `tests/test_image_extension_mismatch.py`（识别的误判面、失败码转换、真 safe worker 往返、真 native bridge；变异：判据恒返回 `{}`，worker 往返必须红）。

## 写入根绊线：MCP 来源的 safe 运行（#898，ADR 0141）

**绊线，不是沙盒。** 只对 **MCP 来源**的 safe 运行装（桥 `_spawn_worker` 传 `write_roots=allowed_roots()`）；GUI / native / CLI 完全不动。
worker 在脚本 build 期间用 `sys.addaudithook` 的 `open` 事件（及 `os.rename|remove|mkdir…`、`shutil.copy*|move|rmtree`）按**事件发生时的真实 cwd** 解开符号链接后比对白名单，
根外 → `PermissionError`；脚本吞掉它，build 结束时也以稳定码 `write_outside_roots` 失败（越界的尝试发生过）。静态读源码证不了的 `os.chdir` / `contextlib.chdir` / 跨文件 helper 切目录再写，靠它在运行期兜住。
根外 `mkdir` 的目标已是目录时，钩子直接抛 `FileExistsError`，**不执行创建系统调用**，让 `exist_ok=True` 正常完成无写入操作；检查后目录消失也不会获准创建。新目录与其他写入仍拒绝。

- **配置唯一出处** `execspec.worker_argv` 的 `--write-roots`（JSON 数组）；`safe_spec(write_roots=)` 是唯一构造入口，三条 spawn 路径（`EngineWorker` / `WorkerdWorker` / `_spawn_spec`）同源。
  绊线是 worker 的**身份**：workerd 规格哈希（`argv + env + cwd`）因 argv 不同而不同，Python 池键 / 缓存目录并入 `execspec.write_roots_key`——MCP 与 GUI 取同一脚本是两条会话。不用环境变量传。
- **白名单**：授权根（= MCP `RootAuthority` 快照里可信的根，与 `check_scope` 同一份）+ 会话沙盒与会话缓存目录 + 临时目录 + `MPLCONFIGDIR` / matplotlib 缓存与配置目录 +
  平台用户缓存目录 + seaborn / scikit-learn 数据目录（`writetripwire.infrastructure_roots`，每项带理由）。**不放行** `sys.prefix` 整体，只放行 `__pycache__` 里的 `.pyc` 形状；不放行整个用户数据目录或整个 `%LOCALAPPDATA%`。
- **窗口**：脚本 build（`arm(True)` … `finally` 里 `arm(False)`）。窗口外引擎自己的协议请求（导出到任意临时目录）不拦。
- **盲区（如实，用例断言「不挡」）**：ctypes、`subprocess` / `os.system`、C 层 `fopen`（h5py / netCDF / sqlite3 的 C 层）、`dir_fd` 相对打开、脚本自己关开关、build 窗口之外的线程 / `atexit`。**文案与回执里绝不称沙盒。**
- **回滚**：引擎能力 `write-root-tripwire`（`capabilities.FEATURES`）；去掉它桥就不传参。`write_outside_roots` **不在** `execpolicy.BLOCKED_CODES`，不触发换 native 重跑。
- 新增引擎模块 `writetripwire` 在 `worker._ENGINE_MODULES`（私有包闭包）与 `packaging/tavotto.spec`、`tests/import_architecture_baseline.json` 登记。看护 `tests/test_mcp_write_tripwire.py`。

### 改道模式：AI 转换 / 改图的校验运行（ADR 0143 修订 2026-10-30）

校验运行的 `write_roots` 由 `ai_convert.validation_roots(cand)` 给（唯一出处：登记键、探测、硬杀同一份）：候选目录 + 成对的 `redirect-project:` / `redirect-dir:` 条目
（`writetripwire.redirect_entries` / `split_roots`）。worker 见到它就在 `install(redirect=)` 里包装 Python 层写入口，**落在项目内的写**换到 `<候选目录>/redirected/<项目相对路径>`，
项目外且不在白名单的写仍 `write_outside_roots`。**MCP 来源的 `write_roots` 不含改道条目，绊线语义不变**——不要把改道扩到 MCP（那里绊线就是要失败）。
读回（打开读取、`os.path.exists|isfile|isdir|getsize` 与 `Path.exists|is_file|is_dir`）看同一改道区与白名单；不跟随符号链接的查询仍查链接本身，追加 / 读写模式写时复制；限制与盲区（`stat|listdir|glob|Path.stat`、C 层写由校验后的项目指纹兜住）见 `writetripwire` 头注与 ADR 0143 后续修订。
候选目录指纹 `ai_figure_edit._tree` 不看根下 `redirected/`。
同一套视图实现还服务 safe worker 的常规运行：**暂存覆盖层**（`writetripwire.install_overlay`，#1813，`overlay` 模式）——只接管项目内的 `Path.write_text` / 删除 / 改名，
模拟不了的交回守卫而不是 `write_outside_roots`；与校验改道、隔离重放互斥（`worker._overlay_wanted`）。细则见 `worker-protocol-and-lifecycle.md`「暂存覆盖层」。看护 `tests/test_convert_shadow_validation.py`（真 worker）、`tests/test_write_redirect.py`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 两条入口都经 `bridgeboot` 把引擎模块装进私有包（safe 的清单 `_ENGINE_MODULES`、native 的 `_PHASE1/_PHASE2`），用户的同名模块永远赢
- 兄弟模块只在模块层平铺 import 并登记（函数体内裸 import 会命中用户文件）
- native 侧不起后台线程
- 装载引擎代码那一段不写字节码（用户解释器不加 `-B`）
