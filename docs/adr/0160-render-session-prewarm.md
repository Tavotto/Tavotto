# ADR 0160：打开项目后在后台预热一条渲染会话，并合并并发的解释器体检

日期：2026-11-02 · 状态：**Proposed**
相关：[0003 worker 协议 v1](0003-worker-protocol-v1.md)、[0013 RuntimeFigureAsset](0013-runtime-figure-assets.md)、[0021 tavotto run 产品契约](0021-tavotto-run-product-contract.md)；`docs/rules/backend/worker-protocol-and-lifecycle.md`、`runtime-figure-assets.md`。
依据：反馈包 TVD-ZWV6 / TVM-Y37X（0.19.2 Windows，微软商店版 Python 3.11，项目在 U 盘）。

## 动机

重启应用、打开上次项目后第一次渲染 `Animal_4_ERSP_raw`（runtime 图）耗时 20.9s / 40.6s，其中 `worker_get_ms` 为 11.3s / 28.6s；热渲染稳定 1.4s。
sidecar 就绪后会话迟了约 20s 才打开，期间另一张图的准备会话（safe 路由）同时在跑，还有 4 路并发的解释器解析。冷启动本身消不掉，只能挪到用户感知之前，并让重复工作不再互相拖慢。

## 决定

1. **预热 = 只取会话**。`POST /api/engine/prewarm {id}` 在后台线程里走 `_engine_worker(id)`（与渲染开头同一扇门，「谁来渲染」仍只在 `enginesession.resolve()`），
   起解释器、开会话，**不 build**（不跑用户脚本）、不出图、不写项目目录、不碰注册表、不发 SSE、不进写回。runtime 图同样只取会话：
   端点只读绝不执行的规则不变，执行仍由第一次真渲染惰性触发（lazy rehydrate 不变）。native 档的 runtime 图不预热（native 会话不进池）。
2. **选图与时机**。项目解释器还没定下来（`pool.peek_project_resolution` 为空）时不预热：取会话会先做「换不换解释器」的决定（写用户配置），不该发生在用户什么都没点的时候。前端叶子组件 `<PrewarmSync />`（不经 React 订阅文档，用 store.subscribe，触发后退订）在项目 `open`、文档就位并再等 1.5s 且浏览器空闲后，为画布上**第一个**带脚本且当时没在渲染的面板发一次（每个项目一次）。
3. **节流**（`engine/prewarm.py`）：同一 (项目, 面板) 本进程一次，失败也不重试；同时最多一路；池里已活 `MAX_ALIVE-1` 个会话时不预热（给前台留位，不触发 LRU 淘汰）；
   前台渲染取会话期间不开始，登记后被前台抢先则放弃且不记「已预热」。失败只记日志，界面零反应。
4. **复用**。用户在预热完成前点这张图：`pool.acquire()` 在池锁上排队，进锁后命中同一条会话（`created` 只有一次调用为 True），不会再起第二个。
5. **前台优先：争用点与改法**。冷启动时渲染、准备会话、预热各自解析解释器，每一路都先跑一遍 `python -c "import matplotlib"`
   （体检结论要等第一个探测落地才进缓存，`pool.resolve_worker_python` / `select_worker_python`）——N 路并发 = N 个同样的子进程抢同一块慢盘与 CPU。
   `pool._has_matplotlib_once` 把同一 (解释器, 启动上下文) 上同时的探测合并为一个，后来者共享**成功的结论**；领头者抛异常时后来者各自重来
   （`CaptureDeferred` 取决于调用线程的锁状态，不能继承）。
   未改的争用点（如实记录）：`acquire()` 在池锁内构造会话，不同脚本的冷启动在池锁上串行；准备会话里的 build 与前台 build 争 CPU，没有可让路的代码点，不硬做。

6. **环境决定只许纯空操作**（Codex #1638 P1）。冷会话的 `acquire()` 会先跑 `ENVIRONMENT_DECIDERS`，检测模式下它会体检候选环境、
   启动项目自带的解释器导入依赖、甚至记住新的环境决定。预热走内部意图 `pool.PURPOSE_PREWARM`（不在 `PURPOSES` 里，渲染接口不接受）：
   `acquire()` 在跑 deciders 之前问只读判据 `environment_decision_is_noop`（`deprepair` 登记；确认模式，或检测模式下解释器不是机器挑的——
   决定函数第一步就返回的那些情形），不是空操作就抛 `prewarm_environment_needs_decision`，一个子进程没起、一条记录没写，留给第一次真渲染走原路径。
   端点用同一判据先行返回 `skipped / environment_needs_decision`。前台渲染一行不变。
   代价：机器自己记住的解释器（自动采用的项目 venv 等）不预热。未覆盖：`resolve_worker_python` 对记住的解释器首次做的
   `import matplotlib` 体检仍会在预热里跑一次（只跑解释器、不跑项目脚本；结论缓存）。

## 指定单图启动时提前导入内置依赖

桌面首次启动携带明确的项目和单图名时，壳把图名作为提示传给服务。浏览器打包入口沿用同一参数。
实际要打开哪一张仍由前端交接决定。只恢复上次项目、选择多图、原生确认、安全启动及壳内重启均跳过。
服务查到脚本后可在后台用打包的解释器启动一个空白进程，提前导入 Matplotlib。此时不传项目路径或脚本，
不做项目环境决定，不探测用户解释器，不建立项目会话，不执行脚本。解释器有覆盖、项目有记忆记录、
存在外部导入配置、工作目录待确认、可用容量不足两条等情形直接跳过。等待期限由池的
`_STARTUP_IMPORT_TTL_MS` 控制，过期和退出由 [workerd](0004-workerd-supervisor.md) 回收。

正式取会话仍需完整通过环境决策、依赖和工作目录检查。只有前台普通脚本最终选定同一个内置解释器且无额外环境时
才允许接手。一次性重放、图表任务、后台邻图和会话预热都走原路径。只在真正复用且握手成功时记录
`preloaded_handshake_ms`，它是 `handshake_ms` 内的一段，不能与后者相加。

### macOS 内置进程的首开成本

macOS 的内置 Python 随包携带标准库源码。构建脚本在空目录里用目标解释器隔离导入 Matplotlib，
仅给这次实际加载的包内标准库源码生成带源码哈希校验的字节码。缓存路径相对于运行时根目录，
安装后仍带 `-B`，既可读取缓存也不会改动应用签名。Windows 嵌入式解释器自带压缩的标准库，保持原样。

在 macOS 的全新副本中，首次加载本地扩展可能占掉几秒。内置空白进程先导入 Matplotlib 所需的
`PIL.Image`，让它和环境体检先加载的 NumPy 在时间上错开。这个顺序只在内置 macOS 的 `-B`、
`-X tavotto_coretext` 与单独的 `--wait-argv` 同时成立时生效。用户解释器与常规工作进程不改顺序。
不加探测进程，不提前获得项目上下文，接手条件和过期回收不变。首开及可重复使用的区别见
[实测](../perf-baseline.md#2026-12-16-首开与安装版复核)。

### macOS 固定计算图表和 safe 脚本的首次字体发现

用数据重算已有 SVG 时，界面先向专用进程确认计算引擎的版本。这个进程用空字体缓存启动时，
Matplotlib 的字体发现可能在进程握手之前调用 `system_profiler`，让绑定请求等上数十秒。
对 [固定 chart 任务](0182-svg-computational-chart-editing.md) 复用现有的 Core Text 路径查询。
它只接受固定任务，不会装载用户脚本。即使使用外部解释器，也只在首次导入字体管理器期间，
对同一线程、已知调用方和系统自带命令的精确查询生效。自定义程序和查询失败均沿用原调用。
Matplotlib 自己负责合并目录、选择字体面和写缓存，外部解释器不额外收集字体菜单信息。

空缓存的普通脚本也会卡在同一次查询，早于脚本运行。普通脚本用外部解释器时，只有
`runtime.worker_args` 的项目字节码标记与 `worker_argv` 的首参数 `--script` 同时存在时，
才在导入 Agg 的同一范围复用字体路径查询。导入退出（包括失败）即撤销，脚本自己执行的
命令、`MPLCONFIGDIR`、自选字体、native bridge 和普通 import 不变。

检查依赖时，`projectenv._PROBE_SRC` 按文件加载专用的 `tavotto_probe_worker` 模块，
验证真实的 worker 导入链。这个模块也在导入 Agg 时使用相同的字体路径查询。
否则用户缺一个包，在看到修复提示前可能先等每个候选解释器各查一遍系统字体报告。
隔离的静态检查仍只读元数据，不加载 worker。包清单、候选解释器顺序、激活、实际导入结果、
超时与重试规则不变。对照时需以同机原始 Matplotlib、空缓存和完整字体面为准。

### Windows 内置进程的系统字体

首次生成可编辑对象清单时，字体菜单需要逐一打开已登记的字体面，读取覆盖范围与本地化名称。
Windows 对文件的访问会在此形成串行等待。已启动的空白进程可以在导入 Matplotlib 后、接收项目参数前，
用同一个字体读取器计算这两个值。条件是 Windows、隔离模式、禁止写字节码且只传 `--wait-argv`。
不额外起进程，不延长接手期限。预读取可能增加握手等待，验收看从启动到首图的总时间。

- 只取系统 API 返回的 Windows 目录下 Fonts 这一层的普通文件，并与 Matplotlib 已登记的路径相交。
  跳过重解析点。用户目录、项目目录、远程路径或缓存里随意填写的路径都不能增加读取范围。
- 每张脸必须按登记索引打开且完整测量，前后核对原有 `font_file_key`。和 macOS 共用同一份数量上限，
  只传覆盖判定和名称，不保留字体句柄。接手后仍由清单按当前文件身份及面索引取值，单项取出即删除。
- 输入重映射、指定写入范围或文件位于项目内时不采用对应结果。读取失败、身份变化或没命中时
  走原清单计算路径。没有新的持久化缓存，不更改字体选择、排版、编辑、导出或输入回执的判据。

## 后果

- 冷启动成本不变，只是在用户点图之前发生；点得早则与预热合并为同一次。
- 预热会过与渲染相同的取会话前置，但门只**抛**异常（载荷挂在异常上，由渲染响应带给前端弹窗），不发 SSE、不登记待弹窗：依赖门（`deprepair._spawn_gate`）、工作目录门（`pool._workdir_gate`）要问时预热静默失败，真渲染时才弹。环境决定在项目已有解释器时只复用该决定，未定则不预热。

## 看护

`tests/test_engine_prewarm.py`：只一次 / 失败静默 / 前台让路 / 池满不预热 / native 不预热 / 零副作用（无事件、无写盘、无 build）/ 探测合并 / 真池只建一条会话；
`web/src/lib/prewarm.test.ts`：选图规则与失败吞掉。

启动预加载由 `tests/test_app_main_startup.py`、`tests/test_workerd_pool.py`、`tests/test_workerd_client.py`、
`tests/test_windows_picker_metadata.py`、`tests/test_worker_roundtrip.py` 和
`workerd/tests/supervisor_behaviour.rs` 看护。覆盖显式打开与跳过、
进程交接前后、错误输入、超时和退出时回收。安装版按首次真实绘制单列握手记录。
