# worker 协议、计时、超时与关停

> 原文出自 `src/tavotto/AGENTS.md`「渲染引擎核心机制」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_worker_protocol.py`、`test_loginpath.py`、`test_tex_diagnostics.py`、`test_worker_roundtrip.py`、`test_worker_exit_report.py`、`test_pool_lru_lease.py`、`test_workerd_client.py`、`test_build_watchdog.py`、`test_windows_regressions.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 60
改到: `engine/pool.py`、`executionfact.py`、`wireproto.py`、`workerd_client.py`、`texdiag.py`、`loginpath.py`、超时 / 关停 / 计时
主题: worker 协议、计时、超时与关停、TeX 分类 → `worker-protocol-and-lifecycle.md`
必守要点: 协议 v1 信封原样回显、`request_id` 对不上 kill；patch 规范化唯一权威 `patchspec.py`；kill 之后必 reap；TeX 先于缺依赖判
-->

- **worker 协议 v1（2026-08-18）**：请求带 `protocol_version/request_id/
  worker_generation/render_revision/canonical_patch_hash` 信封，命令
  ping/build/render/render_png/preview_png/export/cancel/shutdown，
  错误带 code + retryable；generation/revision/hash 由 worker **原样回显**
  （校验归调用方，`request_id` 对不上当场 kill 会话）。无 `protocol_version`
  的老信封仍按旧形状回应（双栈，手工调试用）。patch 规范化与哈希的**唯一
  权威实现**是 `engine/patchspec.py`（纯标准库，父子进程共用同一份），
  golden vectors 在 `tests/golden/patch_vectors.json`——Rust supervisor 要
  逐字节复现，改任一侧必须同步另一侧。cancel 只是尽力而为的 no-op，硬取消 =
  kill + 重启。完整契约见 `docs/adr/0003-worker-protocol-v1.md`，改协议前先读。
- **固定 chart 任务（ADR 0182，#1877）**：`pool.acquire_chart()` 与用户脚本共用池、LRU/租约、环境代次和退役围栏；
  池键含独立任务身份，`execspec.safe_spec(task="chart")` 只产生固定 safe/module 目标，`worker_argv` 只发 `--task chart`。
  v1 `chart` 在 build 之前分派；probe、脚手架、EPS 都不读取用户脚本，不发 execution fact；native 不接受该命令。
  task 固定沙盒 cwd，与 build 共用文件操作守卫。业务字节/结构预算唯一出处是 `chartwire`，共享传输负责有界读写与超时，
  workerd 消费 Python 提供的 `max_frame_bytes` 并以 `bounded_chart_tasks` 声明支持；旧 supervisor 走 Python 池。
  kill 未确认不得复用或销账，Python 与 workerd 都保留同一池的围栏。看护 `tests/test_chart_process.py`（真实两条控制面）。
- **转换校验的写入线索**：只有带项目改道写入根的 worker，v1 build 响应才带
  `redirected_write_attempts`；它是既有 `writetripwire.redirected()` 中至多 64 条项目相对路径，
  在文件真正打开前记录，可能包含失败或后来删除的写入，不能用作文件存在或内容一致的证明。
  Python 池和 workerd 池均记录同次 build 的值，失败清空，旧 worker 缺字段为 unknown；
  legacy 响应不加字段。只有转换层消费并先去路径、脱敏、限量才展示，不进遥测。看护
  `tests/test_convert_output_evidence.py`。
- **`external_modules`（诊断包「脚本源码」，ADR 0118 修订 2026-11-15）**：v1 build 成功响应与 `script_error` 等脚本失败的错误 `extra`（`V1Handler` 在 `ensure_built` 抛 `ProtocolError` 时并入）可选带脚本自己加进 `sys.path` 的项目外目录里加载过的本地 `.py` 绝对路径（≤ 20 条）；没有就不带键，响应形状不变，加字段不升版本，workerd 原样透传，敏感运行的错误白名单剥掉它。判据与父进程持久化见 `diagnostics.md` 的 optional-source。看护 `tests/test_diag_external_modules.py`。
- **转换校验的沙盒文件回报（#1809）**：与 `redirected_write_attempts` 同条件（只有带改道根的 worker）的 v1 build 响应另带
  `sandbox_files: {names: [会话沙盒里此刻还在的文件相对名，≤200], truncated: bool}`，排除 `__pycache__` / `*.pyc` / `_tavotto_*`
  引擎内部文件。只给名字不给内容，仅供 `ai_convert` 比对「来源里能确定的写出」有没有被写出（沙盒 cwd 的相对写入校验后即销毁，
  只有这里看得到）；legacy 响应剥掉，池（Python / workerd）按 build 记录、失败清空、缺字段为 unknown，不进界面 / 诊断包 / 遥测 / 日志。
  同条件的响应另带 `inputs_read: {files: [{path, mtime_ns}], truncated}`（观察器记到的项目内只读输入，供旧结果新鲜度判断；
  无观察报告为 null）；worker 另把沙盒里的这些文件（有界）拷进改道区 `.tavotto-sandbox/`，供父进程在沙盒销毁前比内容。同样不出界面 / 诊断包 / 遥测。
  看护 `tests/test_convert_missing_outputs.py`。
- **计时管道与性能基线（2026-08-18）**：worker 的 build/render/export 响应带
  `timings`（`script_build_ms` / `patch_apply_ms` / `canvas_draw_ms` /
  `manifest_ms`；**没有 `svg_ms`**——SVG 序列化与 draw 在 matplotlib 里分不开），
  `pool` 补 `queue_wait_ms` / `total_ms` 并把冷启动那次的 build 计时折叠进来，
  `app.py` 再补 `worker_get_ms`（取/spawn 会话，既不属于 worker 也不属于 build，
  **漏了它冷启动的十几秒在数据里就凭空消失**）。`worker_get_ms` 的分段（含 `probe_*_ms` 探测子段，嵌在 `resolve_python_ms` / `env_decide_ms` 里、不可相加）见 `diagnostics.md` 的「渲染池健康摘要」。全部是加字段，协议不升版；
  legacy 信封一个字节不加。基线报告与「值得做的优化」清单在
  `docs/perf-baseline.md`，重测走 `python scripts/bench_render.py`。
- **声明输入的同版执行账**：可选私有`input_declaration`随每个可执行请求进入同一子Worker；无声明不加字段。实际捕获的`captured_inputs`与冻结`captured_build`同execution_id返回，父共享接收器只接受winning实例，并保留该次runtime/descriptors/source SHA，不用cached build时现量的runtime覆盖它——回执装配同样吃冻结capsule（`receipt.from_worker`），同一执行、同一封存档案的身份不随第二次build的现采runtime漂移。捕获的fact以可选`selection_revision`记下它candidate被批准时的声明行修订，回执以私有`captured_selection_revision`携带同一出处；报告只在该出处与冻结选择相等时展示封存摘要（详见`preparation-and-receipts.md`）。计划冻结的声明选择随build请求下传到载荷构造处（`_input_declaration_payload(expected=…)`→`payload_for(expected_selection=…)`）：同一次存储读里核对并拼装，选择已变抛`DeclaredInputsConflict`、准备边界折算成`preparation_plan_stale`，不带期望的其余可执行命令保持原行为（Codex #1925 P2）。普通safe和legacy合同保持。workerd可在同一session内更换child；仅带捕获事实的回复由Rust在本次dispatch的proc锁内取得可信`supervisor_child_pid`并覆盖子自报同名字段，普通回复不新增该字段。Python只在有效同版fact/capsule及当前执行锁内用该元信息更新WorkerdWorker的child PID；EngineWorker不消费它。receipt仍按真实PID/launcher ppid核对，迟到回复或runtime自报不提升权限。看护`tests/test_declared_input_worker.py`、`test_cached_build_response_receipt_keeps_the_frozen_capsule_identity`与Rust session定向用例。
  原finish读取流封存输入时，响应另有可选私有sibling `captured_input_archive`，不改闭式captured_build；pool在同一winning执行锁内验证descriptor与fact的revision并同步接受/清空。该步骤不在pool锁中读大文件；回执在已知out_dir/captured-inputs中完整核字节，IO后复核当前执行资格。cached只返回原封存，当前批准清单或同名源文件不能替换历史内容；缺/坏descriptor仅使附件缺失，不继承上次附件。看护`tests/test_declared_input_worker_archive.py`。
  **先测量后优化**：那份文档里被数据否掉的两条（挪 SVG 顺序省 draw = 图例 bbox
  错 0.18–0.32 分数，写回自检必报 divergence；`draw_without_rendering` 只省 8%）
  别再重试。**「只为布局」的 draw 不重采样图片**（2026-09-24）：manifest 开头的 `fig.canvas.draw()` 与几何组
  之后的 `draw_without_rendering()` 都套 `overrides.image_pixels_skipped(fig)`——含大图的图热态 448 → 266ms，
  预览 / 导出不走这里。新加一处「只为量布局」的 draw 也要套上；要像素的 draw 绝不能套（`tests/test_manifest_image_pixels.py`）。
- 前端渲染态分键与假实时预览（渲染平面 / 历史平面）的规则在
  `web/AGENTS.md`——引擎侧只需知道：render 请求带 `inline_svg` 时 SVG 与
  manifest 必须同一次响应返回；SSE 的 render.started/done 只带 fileId。
- **export 的两个可选「保留文字」字段（ADR 0144，加字段协议）**：`svg_fonttype`（`"none"`，仅 `format=svg`）与 `svg_text_path`
  （要带 `svg_path`，可与 `snapshot_only` 同用；应答多 `svg_text` / `svg_text_error`）。只给成品用，path 基准字节与 #1185 等价证人不动；
  旧 worker 静默忽略，父进程只对签名里有这两个参数的 worker 带上，回退为 path 版。看护 `tests/test_worker_svg_pair.py`、`tests/test_export_svg.py`。
- **export 的 `transparent`（QA 1207 P1-5，加字段协议，2026-12-08）**：严格布尔、只给 `format=pdf`、不与 `svg_path` 同用（否则 `bad_request`）；
  `do_export` 里 `savefig(transparent=True, facecolor="none", edgecolor="none")`——figure / axes 底色画这一次时去掉、画完还原；应答多 `transparent: true`，
  旧 worker 不认字段、应答里没有，调用方（`app._serialize_figure_with_worker`）据此退回「只去页面底」并记 warning。给位图用的中间 PDF；矢量成品不走它
  （`app._export_produce_transparent_pass` 分两遍）。Python 池、workerd、bridge、native 四处 `export(..., transparent=)` 只在传了时带上，workerd 原样透传。
  看护 `tests/test_export_transparent_figure.py`。
- **复现所选原件时的背景（ADR 0046 §6）**。协议 v1 的可选字段 `saved_background_from` 只传源格式。
  仅限现成的无编辑 Figure，和去底的 `transparent` 请求互斥。worker 按该图同格式的第一次保存选择
  `transparent`、`facecolor`、`edgecolor`，只用于本次序列化，并回传源格式。已按来源建立编辑基准的会话沿用已有背景。
  磁盘 PDF 需要独立背景时另存一对同次绘制的 PDF 和 SVG，运行时素材的预览和导出照旧。
  看护 `tests/test_export_transparent_figure.py`、`tests/test_export_svg.py`、`tests/bridge/test_bridge_savefig_params.py`。
- **export 的 `data_points`（ADR 0208 §二，加字段协议，2026-11-24）**：`[{axes: gid, x, y}]`（数或串，至多
  `wireproto.MAX_DATA_POINTS` = 256 个；不与 `snapshot_only`、`svg_path` / `svg_text_path` 同用——配对 SVG 的单次绘制与测量钩子叠用没验证过），回包多 `data_points` 与 `draw_manifest`（**这次导出绘制**
  量出的 manifest，锚点的元素框也取它）。逐点 `{status: "ok", xy: [x, y], in_view}`（图幅分数、top-origin）或
  `{status: "unresolvable", reason: not_axes | units | out_of_domain | not_finite}`。换算**只用那根轴自己的 `transData`**
  （`manifest.measure_data_points`，与 `capture_preview_manifest` 同一个渲染器与 `in_frame`），不在外面按 `xlim / xscale`
  重算；对数 / logit 轴先判定义域。**挂在导出上、不挂在预览上**：tight / constrained 布局下 PNG 预览与 PDF 成品的坐标轴差
  0.08–0.33 mm（2026-11-24 实测），对齐的真值是成品。状态中立与 export 相同；旧 worker 不认识这个字段、回包没有这个键，
  调用方据此判「换算不了」。Python 池、workerd、native 三处 `export(..., data_points=)` 只在传了时带上（不传逐字节不变），
  workerd 原样透传、不改 Rust。看护 `tests/test_export_data_points.py`（`draw_manifest` 对角 + 导出 PDF 栅格化后的红点像素，
  三种布局 × 有无图幅）、`tests/test_export_data_points_planes.py`（两条控制面真往返 + native 帧）、`tests/test_export_data_points_truth.py`
  （真池子：换算点 = 导出 PDF 里实画的点；这次导出 = 脚本自己存的磁盘原件——没改动的子图合成时用它；重复导出稳定；带改动时同样成立）。
- **export / preview_png 都是状态中立的一次性动作**：应用自己那组 patches 出图后
  必须把 `state.applied` 还原回去（还原那次的 warnings 丢弃）。不还原的话历史版本
  恢复与画布导出（每个面板各带一套 overrides）会把别人的状态留在常驻 figure 上，
  前端的 lastPatches 与 worker 真实状态错位，「全量列表」的还原就还错了东西
  （test_export_is_state_neutral 看护）。**中立的是 override 状态，不是 matplotlib 的
  绘制缓存**：那次别的 dpi 的 savefig 会把图例文字的像素偏移留在 figure 上，manifest
  对此的防线在自己那边（隐藏图例按文档 dpi 现排，`legend-model.md`），不在这里补 draw。
  `/api/engine/preview_png` 的常驻 worker 路径按请求分配临时文件。页签与主预览即使取同一面板、
  同一变体、同一宽度也不能共享可写文件。会话内读完字节后只回收本次在输出目录生成的文件，
  HTTP 响应直接持有字节（`tests/test_engine_variants.py`）。
- **worker 请求一律有超时**（`pool.BUILD_TIMEOUT/REQUEST_TIMEOUT/EXPORT_TIMEOUT`；
  build 用**静默看门狗**而不是平坦上限（ADR 0050）：`worker.log` 还在长就一直等，
  连着 `BUILD_IDLE_TIMEOUT`（20 分钟）没长才判死，`BUILD_HARD_TIMEOUT`（4 小时）
  兜底拦一直打印的死循环。**判据两条控制面同一条**——Python 池 `stat` 日志、
  workerd 收 `idle_timeout_ms` 后 `stat` 同一个文件。注册表的 `cost` **不再参与
  引擎侧超时**（它只剩「冷启动可能要几分钟」那句预测文案）；ADR 0048 的分档已删除。
  画布前端按同一个信号续期（#1207）：日志长大时引擎发 SSE `render.progress {pj, id}`
  （`ProgressListeners`，节流 `PROGRESS_EMIT_INTERVAL`；订阅者含排在同一把 `w.lock` 后面
  的重试；workerd 路径由 `_relay_log_growth` 转述），`renderStore.ts` 的看门狗是租约
  （窗口 `WATCHDOG_MS` 2 / 5 / 15 分钟，总上限 `RENDER_HARD_CAP_MS` 对齐
  `BUILD_HARD_TIMEOUT`）。没有进度通道的消费者（MCP 内嵌画布、SSE 断线）退回「请求开始起
  一个窗口」。改节流或总上限要同步另一侧（`tests/test_build_watchdog.py` 钉着；ADR 0050 补注）。
  测试可 monkeypatch）：超时即 kill 并报 `code=worker_timeout`，会话由下一次
  `get()` 原地重建——**状态未知的 worker 绝不复用**。超时实现是「读线程 +
  join」而不是 select（Windows 的 select 不接管道）。无超时的 readline 会让一个
  死循环脚本持着 `w.lock` 把整个会话占死，连 shutdown 都抢不到锁
  （test_request_timeout_kills_and_rebuilds_worker 看护）。
- **会话池上限 = `pool.max_alive()`，不是常数（ADR 0159）**：`clamp(3, (可用内存 + 池内活会话×500MiB)×0.5÷500MiB, 8)`（池自己会话占的内存算回预算，否则上限随会话增多而自降、振荡），读不到内存回 3，有效读数下降不足 `MAX_ALIVE_HYSTERESIS`（2）沿用旧值，`TAVOTTO_MAX_ALIVE` 覆盖；淘汰只在 `acquire()` 且活会话数 > 上限时发生；
  淘汰、冷启动容量、未确认退役的拒绝线、发布账本**只问这一个函数**（`tests/test_pool_adaptive_cap.py` 用 AST 钉「别处不许读 `MAX_ALIVE`」；
  测试里 `pool.MAX_ALIVE` 是覆盖钩子，conftest 默认钉成 3）。读内存的 `engine/sysmem.py` 纯标准库，读不到一律下限，且不许在持 `_lock` 时调。
  读数通常缓存 60 秒。上次有读数且池未满时，前台新键首次填满后需要额外会话，按 ADR 0159 提前复核一次。并发共享测量，热命中和后台请求不触发提前复核。
  Windows 前台新键将触发淘汰时可按 ADR 0159 复核已建会话的工作集和提交量峰值，预算充足最多再留一席，仍封顶 8。只认本次测过的会话和进程，不带入普通迟滞，缺失峰值沿用常规预算。
  workerd 的 `max_sessions` 只是兜底，渲染池拿到客户端时写进 `session_cap = pool.workerd_session_cap()`（池能取到的上界 + 一次性会话余量），**绝不比池紧**——比池紧时它悄悄杀掉池以为还活着的会话，`require_built` 导出直接 `svg_source_unavailable`。
  取会话带闭集意图 `purpose`（`foreground` 缺省 / `neighbour`，`acquire_purpose()` 上下文，请求体可选字段）：`neighbour` 命中热会话不刷新 `last_used`；
  需要冷启动而别的活会话已满上限 → `background_render_deferred`（HTTP 409，不是失败，前端保留旧画面）；淘汰时「仅后台用过」的会话先走。
- **正在收尾 ≠ 关不掉**：被淘汰 / 摘除的会话从 `_detach_for_retirement` 起带 `_retiring`，`_shutdown_retired` 收完才放下。它们照样占冷启动名额，
  但名额被它们占满时 `acquire` **出锁等**（`_wait_for_retirement`，连续 `RETIRE_WAIT` 秒一条都没收完才报 `session_dead`）；关闭已失败的围栏照旧当场拒绝。
  图数多过上限时整画布改样式，每张图都走这条路——当场拒绝的话用户看到的是「多半是内存不够」。
- **LRU 淘汰不收「刚取到、还没发请求」的会话（两条控制面）**：`acquire` 给会话打 `ACQUIRE_LEASE`（30 秒）租约，
  Python 池首条请求拿到 `w.lock`、workerd 首次 `_call` 进入 `hold` 后清零；租约内上限淘汰（`max_alive()`）跳过它（上限因此是软的）。否则淘汰线程的优雅
  `shutdown()` 与该调用方的首条请求在 `w.lock` 上竞争，淘汰一赢，worker 按 shutdown 正常退出（退出码恒为 0），
  调用方被读成「自己以退出码 0 结束了」——4 张图同时重渲、上限为 3 时稳定丢一张。**只有 LRU 淘汰**摘除会话时先置 `_evicted`；
  排在后面的老引用请求认出它，一个字节不写，回 `session_dead` + `extra["evicted"]`（不解释退出码），
  `app._engine_attempt` 只对这一种重新取会话重试一次。用户取消（`force_kill`）/ 超时 / 看门狗 / 失效重建 / 切项目 / 整体关停
  都不置、不重试——重试会把用户刚停掉的脚本又跑起来；真崩溃同样不重试。workerd 的 `unknown_session` 透明重开进行中被 `force_kill` 时，
  新开的会话当场关掉、请求不再发（`WorkerdWorker._call_observed`）。看护 `tests/test_pool_lru_lease.py`、`tests/test_workerd_pool.py`。
  **忙的会话同样不收**：租约在第一条请求开始就清零，之后 build 跑几秒、build → override 两条请求之间会话都是「最久未用」候选——
  4 张图同时冷启动、上限 3 时被收掉的恰是正在 build 的那条，重取又淘汰别的，重试用完用户就见到报错。`pool.hold(worker)`
  计数（`request` / workerd `_call` 与 `app._engine_attempt` 整次尝试都握着），`_is_leased` 一并看它；忙时上限是软的，忙完下次取会话再收。按候选顺序跳过受保护会话、继续收够空闲名额；后台请求不挤掉前台会话。
  候选默认按 LRU。仅在同项目连续两轮相同的前台轮换超过容量时，按 ADR 0159 调整腾一席的优先顺序。上限、租约、围栏和复用条件保持不变。看护 `tests/test_pool_adaptive_cap.py`。
- **管道 EOF 先问死因，再说话（#435）**。EOF 之后两条控制面都先给子进程
  `EXIT_GRACE`（1.5 秒，Python 与 Rust 同一个数——两侧各自钉在 `tests/golden/exit_grace_ms.txt`，
  不拿正则扫对方的源码，没有解析器就分不清注释 / 字符串 / 原始字符串）自己退出，拿到退出状态才 kill
  兜底（`pool.exit_report` / `WorkerProc::reap_after_eof`）——EOF 那一刻直接 kill，
  退出码永远是 TerminateProcess / SIGKILL 的那一个，真正的死因就被盖掉了。
  退出状态 `{"code", "signal", "lingered"}` 随 `session_dead` 的信封带出（Rust 放在
  `error.exit`，Python 池放在 `WorkerError.extra["exit"]`；加字段不升协议版本），
  **怎么解释归 Python 侧一处**：`pool.describe_exit` 是退出码 → 人话的唯一表
  （Windows NTSTATUS 的两种写法——Python 的无符号 DWORD 与 Rust 的 i32——查到
  同一条；**只在 Windows 成立的一列单独放 `_NT_EXIT_EXPLANATIONS`**——退出码 3 在
  Windows 是 C 运行时收下的 abort()，在 POSIX 只是某个 `os._exit(3)`，abort 走信号 6），`pool.session_dead_message` 是两条控制面共用的那句话：它怎么死的 /
  worker.log 这一代**空不空要说出来** / 日志在哪。文案说「渲染进程退出了」，
  不说「崩溃（无响应）」——进程既没崩也不是无响应，它是退出了。
  worker 自己开着 `faulthandler`（stderr 重配之后装，记的是那一刻的 fd）：硬崩溃
  的 Python 栈落在 worker.log。worker.log 跨代追加：spawn 前 `pool.start_log_generation`
  量它现在多大 = 这一代的起点（`_log_offset`），并落盘到旁边的 `worker.log.start` 给诊断包
  读——两条控制面都在 Python 里量，只写这一处。脚本的 `sys.exit(0)` 是正常结束（`python fig.py`
  的语义）；非零按异常从哪个模块抛出来分两条 code（`worker._script_exit_error`）：
  **抛出点那一帧**（最内层）的模块来历（`f_globals["__name__"]`，不看路径分量——脚本放在
  叫 `click/` 的目录里路径会撒谎；不看整条栈——控制流经过 click 不等于 click 退出的）
  是 argparse / click 等命令行解析库 → `script_needs_arguments`（脚本要参数而
  safe 档不带参数，出路是默认值或 `tavotto run`；argparse 的 usage 打在 stderr，
  `pool._attach_script_output` 把 worker.log 尾巴接到 traceback 前面，两条控制面
  同一处拼），否则 `script_exited`——都不再把 worker 带走。`ensure_built` 放行
  `ProtocolError`。裸 `Exception` 通常归 `script_error`；入口脚本直接读取本次运行的 `sys.argv` 时下标越界、
  或把它（或它的一个常量切片）拆包时个数不够，且实际失败的字节码、列表身份与回溯能共同确认这个事实，才归 `script_needs_arguments`（详见
  `figure-capture-and-execution.md`；不能确认时保留原错误）。probe 原样透传错误码。
  **守卫拦下的关键文件操作不洗成完整成功（P01a，`safe_file_operation_blocked`，AC-02）**：safe 的删除 /
  改名 / `write_text` 守卫与 savefig 拦截靠「悄悄跳过」工作，脚本看不到异常——脚本 `os.replace` 缓存后读它，
  拿到旧值 1（直接 Python 是 2）却 `ok`。守卫一字不动，另有一本带外账本 `figcapture.BlockedFileOps`
  （`worker.BLOCKED_OPS`）：守卫每拦一次记「操作类别 + 影响的路径」，**最外层**（晚于输入观察器与相对读回退，看到的是脚本交出的原始路径，不是回退改写后的；沙盒档项目里有旧 `stage.png` 时
  装在回退之下会永远对不上，#952 第三轮 P1）的 open / `os.stat` 包装在
  **拦下之后**看到脚本打开（读，含 `r+`/`a+`）或 stat 了受影响路径，才算 material；脚本自己以 `w`/`x` 重写
  该路径则清掉嫌疑（成功重写的后代同时记入「已重写」集合，目录级污点盖不到它——`rmtree` 后重建目录再写再读；目录重建**只在直跑也会得到同样成功结果之后**才记：`os.mkdir` 成功、或 `makedirs(exist_ok=True)` / `Path.mkdir(exist_ok=True)` 撞上守卫留下的目录（外层吞掉），豁免该目录自身的状态查询；非 `exist_ok` 的 `os.mkdir` 撞上还在的目录（直跑里它成功）抛 `FileExistsError` 是守卫造成的分叉，本身记为观察；被删目录之下没重建就 `open(...,'w')` 写子文件（直跑里 `FileNotFoundError`）也是分叉，不给「已重写」豁免、记为观察；`makedirs` / `mkdir(parents=True)` 建被删目录之内的子目录会连父目录一起重建，不带 `parents` 的算分叉；里面没被重写的文件仍受污点；后来的阻断撤销豁免）；相对只读读还要按回退的同一判据（`install_relative_read_fallback(...).resolve`）解析出实际会读的项目路径一并比对（绝对路径的阻断 + 沙盒里相对路径的回读）；守卫按签名取参，`dst=` / `src=` / `path=` 关键字与位置参数等价（**只在底层 open 成功返回之后清**；`x` 撞上被我们拦删而留下的旧文件抛 `FileExistsError` 时不清，且这次失败本身就是一次观察——直接运行里删除生效、`x` 会成功，不等回读；**只对直跑结果会让该路径不存在的事件**生效：删除、删除目录、改名/移动的源；被拦的写入、改名/移动的目的、savefig 目标直跑后同样存在，`x` 两边都失败，不走这条捷径），`shutil.move` 进已存在目录只记 `dst/basename(src)` 与源，不把整个目录记成受影响，被拦截的 `savefig` 目标记**有效目标名**（`figcapture.savefig_effective_names`：无后缀且无 `format=` 时**只**记补了 `rcParams["savefig.format"]`/`png` 后缀的名字、不记字面名（matplotlib 不会写它，否则同名无关旧文件被读会误判），`format=` 显式则字面名）、只认读内容、不认 `exists`（校验打印不判失败），先于拦截的读、读别的路径、从没回读（`test_workdir_mode` 那种顺手删过期输出）都不算。
  **暂存覆盖层（#1813，ADR 0127 修订 2026-11-09）**：上面那些「悄悄跳过」里，**写 / 改名 / 删除**不再让常见的「写临时文件 → `os.replace` → 读回」判 material。
  safe worker 常规运行（与 MCP 授权根运行；校验运行的改道层、写回的隔离重放各有自己的改道，不叠加）在 `ledger.install()` 与绊线之后装
  `writetripwire.install_overlay(项目, <会话目录>/overlay)`：`Path.write_text`、`os.remove|unlink|rmdir|rename|replace`、`Path.unlink`、`shutil.rmtree|move`
  里**落在项目内**的那些，换进本次运行的暂存区（复用校验运行改道层的视图：白名单 / 写时复制 / 同一份 `_resolve`；每次 build 开始与脚本结束各丢一次，
  窗口只在脚本运行期间开），读**内容**的入口（`open` / `io.open` / `Path.open|read_*` / `os.open` / numpy `DataSource.open`）看覆盖后的视图，项目逐字节不变。
  **存在性 / 元数据探测不是「覆盖层接管」的入口**（`os.path.exists|isfile|isdir|getsize`、`Path.exists|is_file|is_dir`、`stat` 等）：对覆盖层里有状态的路径，答案仍取覆盖层视图，
  但**照旧让账本看见对项目路径的这次探测**（命中就按老规矩 material → 回退 native）——探测答「在」之后脚本常走 C 层读（h5py / sqlite…），覆盖层够不着，
  读到旧值或缺失就是 safe 里的静默错图；覆盖层只能比旧行为更好、不能更差。没有覆盖层状态的路径探测与以前一致。**覆盖层包装装在账本外面**——先换路径，账本看到的是暂存路径，覆盖层看得到的读不命中它；
  覆盖层自己探测项目文件时账本静音（`BlockedFileOps.quiet_if`）。被覆盖层接住的操作照样 `ledger.blocked(..., overlay=True)` 记一笔：**够不着的观察**
  （`os.stat` / `Path.stat`、`os.path.lexists|islink`、`listdir` / `scandir` 与 glob 等）仍命中——`stat` 类是 material（确定偏差），列目录是弱信号（suspect），
  子进程 / C 层读是 `unobserved` 盲区，规矩与以前完全一样；覆盖层事件造成的 `FileNotFoundError` 是脚本真实会遇到的，`explains` 不认。
  **覆盖层模拟不了的一律交回原来的守卫**（跳过并记账，行为一字不差）：项目里已有目录的 `rmdir/rmtree/改名/移走`、项目里的符号链接（删 / 改名 / 移走）、
  哪里都没有的源（删除 / 改名一个不存在的路径）、`shutil.move` 进目录 / 带自定义参数。**不改的既有契约**：`open('w')` 改写已有文件不拦（只有覆盖层里**已有状态**的路径
  才继续走覆盖层，免得读回更早的那份）——**唯一例外**（ADR 0127 修订 2026-11-28）：写打开项目里已有的普通文件被 `PermissionError` 拒绝（别的程序占着 / 只读）且父文件夹可写时，这一笔改写进覆盖层、脚本照常跑完，build 带 `locked_writes`（项目相对路径，只给本机界面的胶囊，不进回执 / 遥测 / 诊断 / 日志、不进账本），其余形状原样抛（看护 `tests/test_worker_locked_write.py`）；`mkdir` / `copy*` / `write_bytes` / 指向项目外的符号链接原样；3.10 的 `pathlib._NormalAccessor` 不改道（`Path.rename|replace` 在 3.10 仍是今天的行为）。
  不区分大小写的卷上键与暂存路径折成小写。看护 `tests/test_worker_overlay.py`（真 worker，逐字节核项目前后）。
  **savefig 的副本**（ADR 0239 D1-1）：`_patched_savefig` 末尾经 `writetripwire.saving_figure` 往覆盖层真写一份，仅当 `figcapture.saved_file_readers` 在脚本或已载入的用户模块里认出读回写法。
  渲染期间**不静音**（draw 回调是用户代码）；写失败连上一版副本一起撤掉；脚本自己写打开同一路径（`w` / `a` / `r+`、`os.open`）时，脚本该看到的内容先落到项目里、副本让位，写照旧真落盘（`_hand_back_saved`，同时经 `on_landed` 清账本嫌疑）。
  读过副本之后又起子进程、或脚本以异常 / 非零退出收场 → `saved_copies_unreliable` 为真，按 blocked 回退。看护 `tests/test_worker_savefig_overlay.py`。

  material 非空时 build 以该 code 结束——脚本跑到末尾、`except Exception` 吞掉了异常、或因读不到而崩
  （原因是守卫不是 `missing_input`）、或随后 `sys.exit` 非零，一律如此。载荷只有类别（`operations`）、
  `required_execution="preserve_file_semantics"` 与 `adapter_available=false`，没有路径（message 会进
  app.log）。**拦下超过 200 次也不丢**：事件账上限 `MAX_EVENTS=200`，超出的操作并入按 (op, kind) 的溢出路径集合
  （去重；超 `MAX_SPILL_PATHS=2048` 粗化为父目录；目录也超则记「丢失」，此后任何观察都算命中），
  所以清理几百个缓存再回读第 201+ 个路径照样判失败，拦下几百次但从不回读照旧成功；只有拦下上千个互不相干
  的目录之后才会退化成「之后任何观察都算」，这是宁可误报不假成功的取舍。**状态查询入口**：除 `os.stat` 外，
  `os.path.exists`/`lexists`/`isfile`/`isdir`/`islink` 逐个包装——Windows 3.12+ 它们是 C 实现、不经 `os.stat`，
  不包就观察不到（CI Windows 腿抓到的 `os.remove` 后 `os.path.exists` 假成功）；被拦截的 savefig 目标仍只认读内容。
  盲区写在明处：C 扩展直接 `fopen`、子进程、`os.access` 等未包装的状态查询观察不到，
  账本不宣称它们干净。
  **三档保真度与 savefig 衍生的失败（V2 PR3a，用户 2026-10-14 裁决 D1–D5 的执行侧证据）**：账本在 `material()`（确定偏差）之外
  多记一档弱信号（`suspects()`，只有 (kind, via) 计数）：savefig 目标被 stat（`exists` 校验打印；`via=stat`）、stat / `os.open` /
  守卫放行的改名删除在受影响路径上 `FileNotFoundError`（`probe_failed` / `move_failed`，可能被脚本 `except OSError` 吞掉）、
  `listdir` / `scandir`（`glob` / `os.walk` 经它）列了含受影响路径的目录（`listing`）、被守卫静默跳过的改名其源就是 savefig 目标（`rename_src`）。
  `exists()` / `isfile` / `Path.exists` 这类探路本来靠 stat 落空作答，不算 `probe_failed`。弱信号**不阻断**：build 成功，
  `runtime.fidelity.level=suspect`；没有任何信号是 `none_observed`（只表示这些通道没看到，`unobserved` 列着盲区）；`deviated` 才对应失败。
  **savefig 目标衍生的 `FileNotFoundError` 是守卫造成的**：直接运行时 `savefig(p)` 之后 `p` 必然存在，所以终局异常链里指向被拦截
  savefig 目标（或被拦改名路径）的 `FileNotFoundError`（`getsize` / `Path.stat` / `os.replace(p, q)` / `os.open(p)`）由 `explains(exc)` 升为确定偏差，
  非零 `sys.exit` 之前查过 savefig 目标状态的由 `explain_exit()` 升级——一律走 `safe_file_operation_blocked`，**排在 `missing_input_of` / `enoent_fact` 之前**，
  不再弹 `missing_input` 让用户去指认脚本自己的输出。`fidelity` 段（`level` / `blocked` / `intercepted` / `signals` / `unobserved`，闭集枚举 + 计数，无路径）
  随成功的 `runtime` 进回执（`ExecutionReceipt.fidelity`，不进公开语义身份），随失败的 `error.extra.fidelity` 进诊断；worker.log 留一行 `[fidelity]`。
  `adapter_available` 仍为 false：它的意思是"这个失败之后桌面是否已会自动换到按真实文件运行的路径"，没接通之前不承诺；终端 `tavotto run` 一直可用。pool 的镜像常量 `FILE_OPERATION_BLOCKED_CODE` 与
  `file_operation_blocked_params`、HTTP `_worker_error_payload`、probe 透传同一份载荷。看护
  `tests/test_worker_blocked_file_ops.py`。`SystemExit`
  的载荷若不是整数（`sys.exit("…")`）不进 message——那是用户的文字，message 会进 app.log
  再随诊断包出门；退出状态按 CPython 的规则记 1，文字只在 traceback 区的 `SystemExit: …`。**协议管道上的
  一行先判 UTF-8、再解析 JSON，两条控制面同一口径**：非 UTF-8 字节是「管道上有垃圾」
  （protocol_mismatch，杀掉重建，那一行以 U+FFFD 代替坏字节带出去），不是 EOF——Rust 读线程
  按字节读（`read_until` + `std::str::from_utf8`，`BufRead::lines()` 会把一行坏字节当 Err 交回来，
  活着的 worker 被判成「崩溃」并被杀掉），Python 池 Popen 用 `errors="surrogateescape"`、
  `_parse_line` 在 `json.loads` 之前查 U+DC80–U+DCFF 的残留。**不许先 lossy 再解析**：坏字节夹在
  合法 JSON 字串里时 U+FFFD 之后的信封照样合法、request_id 也对得上，一条被篡改的响应会被当成
  正常结果收下（评审 #443 第九轮）。非 JSON 的一行同样是 protocol_mismatch，不许让 `json.loads`
  的异常炸出去。看护：`tests/test_worker_exit_report.py`、`tests/test_worker_protocol.py` 的
  `test_non_utf8_bytes_inside_a_json_response…` / `test_a_non_json_line…`、
  `workerd/tests/supervisor_behaviour.rs` 的 `a_dead_worker_reports_how_it_died…` /
  `non_utf8_bytes_on_the_protocol_pipe…` / `non_utf8_bytes_inside_a_json_envelope…`。
  **safe worker 的协议只走 `main()` 里 dup 出的私有不可继承 fd；公开 fd 1 / Win32 标准输出一律改指 stderr
  （worker.log）**（TVD-5J0Y）：`redirect_stdout` 只换得了 Python 层，脚本 `subprocess.run(...)` 起的子进程、
  C 扩展直写 fd 1 走的是 OS 层，曾把一行 print 写进协议管道 → protocol_mismatch。敏感运行再把 fd 1/2 换成丢弃管道。
  看护：`tests/test_run_argv_privacy.py` 的 `test_ordinary_native_and_child_stdout_never_reach_the_protocol_pipe`（两条控制面）。
  **请求之间死掉的 worker 只有一个答案**（QA LONG-03-B1）：`EngineWorker.request` 拿锁时已看得见它死了、
  写管道撞上 `BrokenPipeError` / 管道已关、写进去后读到 EOF，三处都走同一条带退出状态的 `session_dead`——
  不许有 code 为空的「worker 进程已退出」，也不许让 `OSError` 冒成 internal_error
  （`test_worker_exit_report.py` 的 `test_a_worker_killed_between_requests_is_always_session_dead`）。
  `session_dead`（shutdown 之后的 EOF 除外）顺带丢掉那条解释器的进程内体检结论（`pool.forget_python_verdict`）。
- **关停必须闭环：`kill()` ≠「进程已经退出并释放了文件」**。`Popen.kill()`
  两个平台上都只是发出请求（POSIX 是 SIGKILL，Windows 是 TerminateProcess），
  调用返回时进程可能还在，它打开的句柄一定还在。`EngineWorker.shutdown()` /
  `force_kill()` 统一走 `_terminate_and_reap()`：**发 shutdown → 等自然退出 →
  超时 kill → 再 `wait()` 一次 → 关 stdin/stdout/log**，每一步有界、幂等、
  不碰模块级 `_lock`。worker 收到 shutdown 就 `raise SystemExit(0)`，**协议上
  不回普通成功信封**——父进程读到 EOF 是预期现象，不是故障，但 EOF 之后仍然
  必须 reap。少了这一步，Windows 上后脚的 `rmtree` 撞 sharing violation
  （merge_group run 32937999297：`_replay-…` 目录残留污染了后面的测试文件）。
  一次性目录的删除走 `_remove_oneshot_tree()`：**不许 `ignore_errors=True`**
  （它把失败变成静默的空操作），撞锁做 0.35 秒封顶的有限退让，最终失败要记
  exact path + 异常 + 尝试次数 + 脚本名。看护：`test_windows_regressions.py`
  的假 Popen 锁窗口三条 + `test_worker_roundtrip.py` 的真 worker exact-base 用例。
  **supervisor 那一侧同一条纪律**：`workerd_client` 的两处 kill（半启动回收、
  shutdown 超时）走 `_kill_and_reap()`，收尸排在「重新 open 同一个日志文件」
  与 `self._log.close()` 之前——workerd 的 stderr 就绑在那个文件上。看护：
  `test_workerd_client.py` 的假 supervisor 两条（每处 call site 各一条，
  合并成一条就抓不到只漏改一处的回归）。

- **脚本里的 `input()` 不走协议管道（ADR 0099，2026-09-26）**。safe worker 的 `sys.stdin` 就是协议管道：
  build 期间 `scriptinput.install()` 换掉 `builtins.input` / `sys.stdin` / `getpass.getpass`，每一问写成会话缓存目录
  `out/script-input/` 里的 `req-<n>.json`，父进程在 **`ensure_built` 这一次请求期间**由 `inputbroker.serving()` 轮询作答
  （两条控制面同一个 context manager；Rust 与信封一个字节不动，build 响应只加 `script_inputs` 字段）。协议循环读的是
  `main()` 开头定死的 `protocol_in`，不是 `sys.stdin`。等人上限 `scriptinput.INPUT_WAIT_TIMEOUT` **必须小于**
  `BUILD_IDLE_TIMEOUT`（到点 EOF，看门狗轮不到杀等人的 worker；超时与作答用 `claim-<n>.json` 的 `O_EXCL` 定案，超时赢了父进程当场收起那一问、迟到的答案不记住）；发问与作答各往 worker.log 写一行（getpass 的作答只写固定标记，口令绝不进日志），静默计时各清零一次。
  没人能答 → `ScriptNeedsInput`（**BaseException**，脚本的 `except Exception` 吞不掉）→ `script_needs_input`；超时后脚本没接住
  EOF → `script_input_timeout`。写回的 `one_shot(script_inputs=热态 last_build_script_inputs)` 严格重放、从不问人。
  看护：`tests/test_script_input.py`（两条控制面）、`tests/test_script_input_api.py`。
- **答案复用要上下文全对上；冷重放用执行转录；口令不进记账（ADR 0099 §九，T08）**。每一问带 `context` 摘要
  （上一问之后的输出 + 前面的回答，口令只记占位）；`scriptanswers.recall()` 只有 (运行配置, 序号, 读取方式, 提示, 上下文)
  全对上才回填，否则只给建议、重新问（没有界面 = `script_needs_input`）。上下文摘要是无盐 sha256、可枚举，**只记在
  本机侧表**（`scriptanswers.contexts_path()`，数据目录，绑定所属答案），项目文件 `_script_inputs.json` 里没有它
  （ADR 0099 §十，T12）；换机器 / 答案被别处改过 = 只当建议。build 成功后 `inputbroker.finished()` 把问答绑成
  执行转录（`inputtranscript`，数据目录，按 (脚本, 运行配置) 绑这批产物）；`serving()` 进门冻结策略：有转录就按转录重放、
  不读之后改过的项目答案文件；答案管理按 (脚本, 运行配置, 序号) 改 / 删，只作废对应配置的转录（明确重算）；显式整脚本删除才清全部配置。
  **不变量：读者校验（Codex #816 r2/r3/r8/r9 收口）**。转录绑定时带「答案状态基线」`basis`（整脚本级 + 配置级两个作废令牌），基线在 build 开始时由 `serving()` 取、`finished()` 绑定时带上；答案管理改 / 删（`inputtranscript.forget`）先换令牌；`lookup()` 比对转录基线与**当前**令牌，对不上 = 当转录不存在（回到项目答案 + 上下文匹配），绝不重放旧值。因此作废 / 绑定 / 写盘的先后、build 在飞时被改答案、写盘失败都不是正确性前提（`bind` 里先作废旧绑定、基线不符不绑只是清理）。**绑定中止必须收回热结果**：`finished()` 抛错（`StaleTranscriptError`）时，两种 worker（`EngineWorker` / `WorkerdWorker`）的 `ensure_built` 在重抛前置 `built=False`、`build_failed=True`，下一次渲染 / 导出重新走 `ensure_built`，不复用未绑定的热结果。**读必须 fail-closed（r4224223190 / r4224295365）**：凡据以做决定的读（比基线、绑不绑、`lookup` 成不成立）用严格读 `_load`——只有文件不存在才是初始（空），读失败 / 损坏 / 形状不对 / 更新版本一律 `StoreUnreadable`：`bind` 不绑也不写、`lookup` 当没有；写一律是对严格读到的当前值做读-改-写，读失败就中止、绝不写 `{}` 抹掉令牌；写不动时只有存储里**没有任何令牌**才允许删存储作废旧绑定，否则 `StaleTranscriptError`。`scriptanswers` 同理：写路径（remember / update / forget）严格读答案文件与本机上下文侧表（`AnswersUnreadable`），纯读（recall / load / digest）仍当「没有」= 重新问。**没有基线的 build 不存在（r4224357981）**：`serving()` 进门取基线 / `_frozen_policy()` 读转录失败（`OSError` / `ValueError`）= 这次 build 直接失败，稳定 code `script_input_transcript_failed`（`WorkerError`），脚本没跑、worker 不算已 build、不被复用。防御层：`bind(basis=None)` 不绑，并**作废该 (脚本, 配置) 现有的绑定**，作废（或读存储）失败抛 `StaleTranscriptError`，`finished()` 置 build_failed。看护 `tests/test_input_transcript.py`（基线）、`tests/test_build_binding_abort.py`。
  管理投影保留不透明 `run_config`，无参数旧条目缺省；重跑按引用取回参数，不回落到空 argv 或当前草稿。getpass 那一问在 worker 记账里只有
  `secret: true`：build 响应、热会话、转录都没有值，重放时重新问，没人答 → `reason=secret_required`，绝不填空。
  问答去向计数（`InputFacts`）经 `facts_projection` 进 T04 任务诊断。不向协议 stdin 写答案；native / 子进程 input 不变。
  看护：`tests/test_script_input_context.py`、`tests/test_script_input_transcript_api.py`、`tests/test_input_transcript.py`。

## TeX 工具链失败的分类（`texdiag`）

`text.usetex` 的失败在两条错误收口（`pool.EngineWorker._error_of` / `pool._worker_error`）按 matplotlib 的固定模板分四码，
**先于缺依赖判**（LaTeX 日志不会落进 `missing_dependency` 的 pip 出口）：`tex_command_missing`（`command` 闭集）/
`tex_package_missing`（`.sty` / `.tfm`，文件名白名单清洗）/ `tex_compile_failed`（LaTeX 的 `! …` 行）/ `tex_failed`
（落在 matplotlib 的 TeX 模块里但认不出原因；`dviread.find_tex_file` 那句分不清 kpsewhich 缺失与文件缺失，也归这里）。
build 与之后的 render / export 同一收口；超时 / 取消保持各自的码。参数经错误转换合同 `pool.recovery_params`，渲染端点 /
试运行探测 / 准备会话同一份。分类只读已发生的那次执行，不另起探测、不执行用户代码。worker 继承父进程 PATH。从 Finder / Dock 启动的
桌面版只有 GUI 的最小 PATH（没有 `/Library/TeX/texbin`、`/opt/homebrew/bin`），所以 macOS sidecar 启动时（`desktop.run` 最前）调一次
`engine/loginpath.apply_to_environ()`：继承的 PATH 原样在前，只读 `/etc/paths` 与 `/etc/paths.d/*`（文件名排序、逐行一个目录，不执行
`path_helper`、不起 shell），把存在且未出现的目录追加在末尾，不改既有顺序、不去重既有项；非 macOS 不变。选「改一次 `os.environ`」而不是只在
几处 worker env 构造里补：worker（`pool.worker_env` 对用户环境回 None = 继承）、`_has_matplotlib` 探测、用户脚本自己 `subprocess` 调的命令、
`ai_agents.spawn_env` 全都继承同一份，探测与 worker 天然同一套 PATH，没有「漏补一处」的第二条路（`ai_agents.spawn_env` 补的是猜测的
安装目录，判据不同，保持不动，它读到的 `os.environ` 已含本补全）。代价：装完 TeX 后要重启 Tavotto 才读到新装的 `/etc/paths.d/TeX`，
文案正是这么说的「装完重启 Tavotto」；宏包装上后同一会话重跑即重新验证（kpathsea 每次编译现查，
不依赖环境代）。看护 `tests/test_loginpath.py`（PATH 补全与 worker / 探测同一份）、`tests/test_tex_diagnostics.py`（stub）与 `tests/test_tex_toolchain_real.py`（真 TeX，没有时 environment-blocked）。

## 用户停止构建（`POST /api/engine/stop`，画布角标「停止」）

与 `/api/engine/invalidate` 共用目标解析（`app._engine_session_target`）与原语（`pool.invalidate`），差别三处：`any_source=True`（同一项目、脚本、运行配置下，来源图 / 已采用图幅那类带「所选产物身份」的会话一并杀，否则停止找不到真正在跑的 worker——Codex #2827）、`force=True`（当场 `force_kill`，
不抢 `w.lock`——死循环脚本占着它时优雅关停永远走不到 kill）与**作废在途请求**。后者靠 `_STOP_MARKS[(项目, 脚本, 运行配置)]`（按运行配置区分：停 A 不让同脚本另一份配置 B 的准备阶段渲染跟着 409）：渲染请求起跑时记 `time.monotonic()`，
取到会话后若停止标记比它新，回 409 `render_stopped` 并发 `render.failed`、不起跑脚本（准备阶段池里没有会话可杀，只能由请求自己认账；
不杀它取到的会话——可能已被停止之后的「重新运行」共用）。只作用于**这一份**运行配置；native 会话不杀（`stopped: false, reason: native_session`）；
没有会话可杀仍 200（与「跑完」赛跑，输了不是错误）；关停未确认回 `stopped: false, reason: session_dead`、不抛。前端入口是 `renderScheduler.stopBuildOf`：先撤掉这个文件各面板已排的防抖渲染（否则定时器触发后会自己重开构建），再调 `renderStore.stopBuild`——它先 abort 在途请求再调端点，
变体条目回到发请求之前的样子（不是 error）、`wantPatches` 保留（同步器不自动重发）；`resumeBuild` = `markStale`。看护：`tests/test_engine_stop.py`、
`web/src/store/renderStopBuild.test.ts`、`web/src/canvas/panelStopBadge.test.tsx`。

## 在项目副本里运行（ADR 0255，默认开）

`TAVOTTO_PROJECT_COPY=0` 关掉。`pool._open_replica` 是两条控制面（Python 池、workerd）唯一的入口；建不起来（`ReplicaUnavailable`）就走原来的安全运行，守卫、覆盖层与回退原生因此仍是活路径：考它们的用例标 `@pytest.mark.no_project_copy`。

- 会走到项目上一级的脚本不用副本：两处备副本之前都先问 `outsidereach.rules_out_copy`。这次运行的目录（`Replica.holder` / `figcapture.copy_holder`，不是副本的上一级：中间垫着与项目上级同样多的 `=`）里由我们写的文件都要登记进 `replicaputback._OURS`，漏了会被当成脚本的结果搬到用户那里。遍历、搬、删副本内外的文件之前都用 `projectreplica.is_plain_dir` / `_is_link` 查，`Path.is_symlink()` 认不出 Windows 目录联接。
- 起好会话、登记进池之前再核对一次原项目有没有变（`is_current`）；连着变两次就这次不用副本（`paused`）。
- 打开项目时 `prepare` 在后台先备一份；`create` 遇到正在备的就等它，不另起一份。判断「用户改过」要比全四项身份，少比一项就会盖掉保留时间戳的改动。
- 用完交还（`release`）留作下次增量同步，至多 2 份空闲；一份只能交还一次。旧进程是否退出说不清时只许删，不许交还。备副本前 2 秒内动过的文件下次一律重拷。
- 副本里的存图推迟到有人要看那个文件时再画（`deferredsave`），用保存那一刻的快照；新增一种「看文件」的途径先加进它的用例 `LOOKS`。会绕过 Python 读图片的库不许进 `_KNOWN`。
- `worker.spec` 永远是原项目（身份、回执、监听、授权）；只有拼 argv 用 `Replica.execution_spec`，路径只在那里换。`ExecutionSpec` 新增字段必须登记进 `projectreplica.SPEC_FIELDS`（换 / 留 / 不带路径），漏登记用例变红。守卫经 `--guard-root` 护原项目。
- 一份副本只给一个进程、只跑一次：build 失败后重试、workerd 重开都要新副本，且随请求重发的声明输入要跟到新的那份。
- 进程**确认退出**后才删；删不掉只记日志，绝不让关停变成「未确认」。崩溃残留由 `projectreplica.sweep` 按属主 pid 清；`recover` 抛错或 `Report.keep` 为真的不许删。
- 删副本之前先问 `Replica.unsaved` / `unsure`；新增一条删除路径也要问。`expect_child` 必须在起进程之前，`note_child` 抛错就停掉进程。
- 回包、错误、日志尾里的副本路径一律换回原项目路径（`map_back` / `to_project`），出门的事实里不许出现副本路径。
- 副本里存图真做，但自动布局的结果存完即还原（`pathgeom.keep_layout`），编辑基础与不用副本时一致。
- 转换校验（影子脚本 / 改道区）、固定 chart 任务、终端里的 `tavotto run` 都不用副本。R（及以后 Python 以外的语言）只在有用户指认过的数据要放进去时才用（ADR 0259）。
- 指认过的数据只经 `Replica.provide` 在开跑前放进副本，登记成「源身份 None」：没变就不放回项目，崩溃恢复靠运行说明里的 `provided` 认出它们。写回重放的工作区按同一份清单再放一次（`missingdata.put_for_replay`），数据变了就拒绝。
- 桌面发起的原生运行由 `desktopproc._enter_replica` 备副本。`session.spec` 仍是原项目；子进程发来的每一帧只在 `NativeTransport._dispatch` 换回项目路径，输出尾巴在 `OutputTail.text` 换。`script_end` 屏障、`exit` 帧、所有者确认退出三处各放回一次（可重做），只有最后一处交还副本。
- 脚本跑完由 `pool.settle_replica` → `replicaputback.put_back` 放回项目，是唯一的放回入口。用户同时改过的绝不覆盖（脚本那份另存 `_script`）；改写已有文件先备份再原子替换；没跑完、被新会话取代的只放新文件；已有的脚本源码（`sourcelang.is_source`）永不改写；写回的隔离重放绝不放回。
- 「今天不落盘」的写（存图、`Path.write_text`、会话沙盒里的相对写）要在写的那一刻经 `writejournal` 记下；新增一种这样的写，必须包进 `not_landing()`，否则会被放回去；这样写过的路径后来再 `open('w')` 也不放回。脚本自己写过的文件在回执里不报 hash（`writejournal.touched`），否则准备流程会当成数据在运行期间变了。记账在 `deferredsave.finish()` **之后**才停。
- 放回里每一次覆盖 / 删除 / 改名，前一步必须是 `target.untouched`；会重试的写在重试体里。有着落的才进 `Report.done`，其余由 `_outstanding` 算成没放成；决定不放的只许写在 `_todo` / `_owed_after_crash` 里。没放成的经 `failed_writes` 或 `tell_later` 让用户看到，不许只记日志。
- `Replica.synced` 随放回更新：放回的文件不许在下次运行时被当成用户的改动。

看护：`tests/test_project_replica.py`、`tests/test_project_replica_run.py`（同一批用例跑两条控制面）、`tests/test_replica_putback.py`（放回、冲突、中断恢复）、`tests/test_replica_nothing_lost.py`（重核、没保住不删、失败看得到）、`tests/test_replica_every_failure.py`（每种放不成的原因 × 清单 × 时机，新增一种失败先加进 `REASONS`）、`tests/test_outside_reach.py`（哪些写法算走出项目，新增一种先加进 `OUT`）、`tests/test_native_replica.py`（原生运行）、`tests/test_declared_input_worker.py`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 协议 v1 信封原样回显、`request_id` 对不上 kill
- patch 规范化唯一权威 `patchspec.py`（↔ Rust 逐字节）
- build 用静默看门狗（ADR 0050）
- 管道 EOF 先 `EXIT_GRACE` 内问退出状态再 kill，退出码进信封、解释只在 `pool.describe_exit` / `session_dead_message`，worker 开 faulthandler、脚本 `sys.exit(0)` 是正常结束（#435）
- `_terminate_and_reap()` / `_kill_and_reap()` 闭环
- export / preview_png 状态中立
- 请求之间死掉的 worker（拿锁时已死 / 写管道 BrokenPipe / 读到 EOF）一律同一个带退出状态的 `session_dead`，非 shutdown 的 `session_dead` 丢掉那条解释器的体检结论（`pool.forget_python_verdict`）

## 预览发布：同代指针 + 逐图隔离（P01b #958 → P08a）

脚本 worker 的磁盘目录和池键一样，必须区分同项目下的完整脚本名。保留项目摘要前缀供诊断筛日志，
再按项目和完整脚本名取摘要。替换标点、去掉子目录分隔符或截短脚本名都会使不同脚本共用预览、沙盒和导出目录。
原有缓存仍由正常回收机制管理。看护 `tests/test_engine_cache_prune.py`。

写预览的是 worker / native 子进程，读的是 app 进程（`/api/engine/svg`、manifest 读取、
runtimeasset 物化，全经 `figcapture.usable_preview_path` / 各 worker 的 `svg_path`）——
**进程内内存标记对读方无效**，每一条保证都必须是读方能观测到的东西。

**同名预览的并发准备**（`PreviewStage`）。同一输出目录、同一 stem 的顺序以取得准备资格为准，
不比较墙钟、文件时间或不同会话的帧号。画图前在账本锁内换掉上一轮资格，为本次的 SVG、清单和数据说明
创建独占目录。绘制期间不持锁，也不重新创建目录。新请求可以收回上一轮未完成的目录，取消时只清理本次的
三个文件，删除资格前必须再次核对归属。资格文件名用完整 stem 的摘要，与账本一样区分大小写。
下次准备回收中断进程留下的临时件。若文件仍被占用，留下已失效的清理凭据。句柄释放后同一 stem
下次成功发布时，核对凭据、目录归属和当前资格再清理。已发布的整套预览在下一次成功提交前仍可读取。入口已备齐独立产物时（例如原生 R），提交时在同一把锁内取得资格。

发布前核对资格与三个文件的归属。返回内联 SVG 前核对当前指针的序号及本次清单，防止另一个会话或重入
绘制抢先更新后回传错配内容。`preview_superseded` 表示本请求已失效，v1 保留请求标识且禁止重试，
它不作废后继者的预览，也不属于 `preview_poisoned` 那类致命会话错误。

**同代发布**（`figcapture.publish_preview`）：每次发布写一个**不可变**的 `.gen-<序号>/<stem>.svg|json`，
账本 `.preview-ledger` 里该 stem 的记录（`seq` / `svg_bytes` / `capabilities`）就是**指针**，也是完成描述符；
切换它（一次 `os.replace`）是唯一提交点。要 SVG + manifest 成对的读方用 `usable_preview_generation`
一次解出，两份出自同一次发布；只要一份的用 `usable_preview_path`（指向账本里那一代）。没有指针 = 无预览，
目录里碰巧同名的文件、`.part` 临时件、被取代的旧代目录（落后 `GENERATION_GRACE` 个序号**且**过了 `GENERATION_GRACE_SECONDS` 秒才清，
刚解出旧路径的读方不会撞上刚删的文件）读方都看不见。

持账本锁排他创建代目录。账本缺失或代名被占用时，扫描现存的合法代号一次，在最大代号之后只尝试一次。
禁止先删同名目录。任何指针的序号超过账本总序号时拒绝发布。提交前失败的目录清理和提交后撤掉旧失效标记都在放锁前完成，
防止失败者误删后继者刚提交的新一代。异常发生时要在锁内再读账本，若指针已切换或无法确认，保留文件交给正常回收。

失败语义：提交前任何一步失败，新代目录撤掉、账本不动——**上一版整套原封不动，没有「还原」这一步**；
账本**存在但读不出来 / 格式坏**（`PreviewLedgerUnreadable`）发布失败并如实报错，**不许**当空账本重建
（会丢已发布的其它图）；账本不存在才是首次发布。完成计数（`published_preview_stems`）= 账本有记录且指针指向的
SVG 字节数对得上，不数文件。

**逐图隔离**（`LiveFigureSession.instrument_all`）：一张图在「建状态 / 出预览」里的普通异常只属于这张图——
记进 `failures`（`preview_capture_failed`）、从活会话撤掉，其它图照常发布；build 响应带 `failed_figures`，
native 另带 `figure_facts`（逐图 `state` / `generation` / `capabilities` / `saved_originals` / 时刻）与
`capture_summary`。不是 `except: pass`：失败图动过的 Figure 要核对恢复（`failed_restore_owed`，还原不了照样挡 continue）；
选定产物上下文（`artifact_source`）、线程归属这类不属于单张图的异常原样抛；产物目录 / 账本的问题（发布段）
仍整批失败。safe worker 传 `raise_if_none_live=True`（一张活图都不剩时把第一个失败原样抛出，build 仍失败）。
能力只按实际完成的工作声明：`preview` + `live_edit`（同代发布过的活图）与 `original_readonly`（**这个 Figure
对象**本次运行成功 save 的原产物，`SavefigObservations.saved_originals` 按 Figure 身份认领并对账字节数 / mtime，
绝不按 basename 或目录扫描找替身）是独立的事实——Saved Stage 的磁盘原件与之后 Unsaved Final 的活对象不必相同。

逐图失败时只隐藏本次开始时看到的上一代。新批次在准备第一张图之前一次性记录各 stem 的序号，
活图重建沿用本会话实际发布的序号。没有上一代就不删，后继者已经发布也不删。
`hide_failed_preview` 在账本锁内比较并摘除指针，写回失败就在同一把锁内落失效标记。
读盘权限不足而无法确认归属时，或必须写标记却写不下时，用 `PreviewPoisoned` 终止失败的会话，
禁止给后继者盖失效标记。初次及复核均读到坏格式的账本仍按原规则隔离，发布方不能用空账本替换它。

### 保留的兜底层级（P01b）

发布前失败保留上一版。逐图捕获失败必须隐藏归属于本次的旧预览。若无法安全摘除指针，
按下列层级处理。被新请求取代的绘制不进入这些兜底路径。

1. **磁盘失效标记**（`.<stem>.preview-invalid`，`hide_failed_preview` 或显式 `mark_preview_invalid` 必须检查返回值）：读方回「无预览」。
2. **会话作废**：`PreviewPoisoned`（`protocol_code = preview_poisoned`，非 retryable，build 里也不归 `script_error`）。
   父进程在**三条控制面**上同样处理：Python 池 `_error_of` 与 workerd `_to_worker_error`
   （`preview_poisoned ∈ _FATAL_CODES`）判死会话、下一次 `get()` 重建；native `_request` 把传输标 `poison`
   （既有的「会话不再可信」机制）；bridge 同。同时 `figcapture.poison_preview_dir(out_dir)` 把
   `out_dir` 记进**读方进程**的作废表，`usable_preview_path` 对它回「无预览」，直到新一代会话 build 成功
   （`clear_preview_poison`：作废之后没重新发布的指针摘掉再解除）。

新增会改预览发布的失败路径时，别在某一级里加 `except OSError: pass`——先问「这一级失败后读方还有没有拦截」。

## 实际执行事实（X03 快照资格）

`executionfact` 的 48 位不透明 ID 只在 worker 即将进入用户代码的边界产生，v1 成功/错误响应与请求级短文件为独立通道；
marker 不含脚本、路径、argv 或输出，读写失败不阻止科学运行。owner 由父进程可信 spec 的项目/script/run_config 提供，
不是从描述符子集、HTTP 成功或 Figure 数量推断。正常轮询早通知；导出按 owner 同步刷新关闭轮询间隔。
两条证据都丢失时以 dispatch 时序记 unknown，不能说没执行，也不伪造 started。执行中尚无事实时旧快照导出临时拒绝，
confirmed pre-send/排队取消/依赖门不撤旧代；unknown 的迟到结果不能污染更新执行。单次验证 `one_shot` 不替代当前图。
safe 回执的私有 instance 含实际 execution ID，透明重开不靠未变化的 worker generation 冒充同一次执行；公开语义身份不变。
看护：`tests/test_execution_observation.py`、`tests/test_execution_receipt.py`、`tests/test_svg_execution_lifecycle.py`。
- **后台预热与解释器体检单飞（2026-11-02，ADR 0160，TVD-ZWV6）**：`POST /api/engine/prewarm` 只经 `_engine_worker` **取会话**
  （不 build / 不出图 / 不写盘 / 不发事件），节流与去重全在 `engine/prewarm.py`（每 (项目, 面板) 一次、同时一路、池里已活
  `MAX_ALIVE-1` 条不预热、前台取会话时让路）；native 档不预热。同一解释器上同时的 `import matplotlib` 体检只跑一个
  （`pool._has_matplotlib_once`，只共享成功结论）。看护 `tests/test_engine_prewarm.py`。
- **worker 给脚本的运行面要和 `python script.py` 对拍（错题本 L-137 升级，2026-11-05）。** 替换或包一层脚本看得见的
  东西时（`sys.stdout`、入口导入、标准句柄），以裸跑为准列差集：替身比对真对象的公开属性，脚本名夹具带点号，
  输出用例含 `os.write(1)` 和不 capture 的子进程。为什么：三份用户反馈各撞一处，夹具都比真实脚本规整。
  `StdoutTail` 没有 `reconfigure` / `buffer`，第一行就调它的脚本一张图也出不来（#1541）；`import_module(stem)` 把
  `4-51.名称` 的点号当包分隔符（#1590）；`redirect_stdout` 只换 Python 层，子进程打一行字就进协议管道（#1643）。看护：只靠人记。
- **起后台线程或线程池的地方配好收尾，用例与夹具在 reset / teardown 里 join（错题本 L-064 升级，2026-12-01）。** 自建
  `ThreadPoolExecutor` 或线程，在同一处写好收尾：先让在飞的任务停得下来（事件或时限），再 `shutdown(cancel_futures=True)` 或 join 等它退出；
  `shutdown(wait=False)` 只是不再接活，在飞的任务照样让非 daemon 线程活到解释器退出；确实要限时放弃的才标 daemon；
  替换、包装 close 时把原来的也调上；夹具开头先停掉进程级后台线程。新增后台线程的 PR 本机整文件跑一次并看进程退出码，不只看摘要。
  为什么：线程在 fixture teardown 与 monkeypatch 撤销后才投递，调用到真函数，空闲机器量不到、CI 每个 session 漏一条（2026-09-20，#440）；
  2026-11-27 前面用例留下的 AI 心跳线程按全局路径建库，Windows 合并组红（#2319）；2026-11-28 量子图的线程池从不 shutdown，后来又把 close
  换成只收新资源的那个，会话收尾门禁抓到非 daemon 线程后 `os._exit(1)`——摘要全绿、退出码 1，一天内把至少五个 PR 踢出合并队列；
  第一次修复只补了 close、漏收的路径还在，第二次改成 daemon 线程加时限才止住（#2344、#2350、#2389）。
  看护：`tests/test_thread_leak_gate.py`（会话收尾的非 daemon 线程门禁；Windows 后端分片只在合并组跑，所以它可能到合并组才响）。
