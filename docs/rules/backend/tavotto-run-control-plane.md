# `tavotto run` 的控制面（ADR 0021，Beta）

> 原文出自 `src/tavotto/AGENTS.md`「`tavotto run` 的控制面（ADR 0021，Beta）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/native/`（含 `test_run_cli_integration.py`、`test_native_inconsistent.py`）、`tests/test_windows_regressions.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 190
改到: `runcli.py`、`runspec.py`、`nativerelay.py`、`nativesession.py`、`envlease.py`、`enginesession.py`、`desktopproc.py`
主题: `tavotto run` 的控制面 → `tavotto-run-control-plane.md`
必守要点: 确认前一行用户代码不跑；Tavotto 只写 stderr；屏障释放必经 `release_barrier()`
-->

进程关系是**倒过来的**——用户的 Python 是 **CLI 的子进程**，sidecar 只是
通过一条认证 relay 连上去：

```text
用户终端 → tavotto run CLI ─┬─ 用户的 Python（Bridge Runner）
                            └─ Tavotto 桌面 sidecar
```

| 模块 | 职责 |
|---|---|
| `runcodes.py` | **稳定错误码 + 中英文案的唯一出处**；`RunError`；退出码闭集 |
| `runspec.py` | 严格 invocation 解析（`--` 强制）、解释器体检、cwd vs project_root、status file |
| `runcli.py` | `tavotto run` 本身：拥有 stdio / env / cwd / 子进程，按顺序编排 |
| `nativehandoff.py` | 一次性交接凭据（0700 目录 / 0600 文件 / 墓碑 / 过期 / realpath 判据） |
| `nativerelay.py` | 两侧认证 + **纯字节**转发。**不许 import 任何引擎语义** |
| `nativesession.py` | sidecar 侧注册表 + **单 reader** 传输 + 状态闭集 + live route |
| `nativeperm.py` | "记住这个项目和这个 Python"（绑定 项目 × 解释器 × schema） |
| `envlease.py` | **环境占用的唯一一张表**：safe worker / native 会话 / pip 安装三方共用 |
| `desktopproc.py` | **桌面拥有的**用户 Python（P06，ADR 0125）：spawn / 进程组·Job / stdio 排空 / 取消 / 确认结束；复用上面的 relay 认证 accept、`NativeTransport`、`NativeSession`、`envlease` |
| `enginesession.py` | **"谁来渲染"的唯一判据**（按 `execution_profile` 路由） |

改动纪律（每一条都有用例，改之前先看它们）：

- **`tavotto run` 的 CLI 必须继续拥有用户的 Python。** 让 sidecar 去 spawn 会同时失掉
  stdin / stdout / cwd / env / Ctrl+C 五样（ADR 0021 §1）。桌面里直接运行 `.py` 没有 CLI，那是**第二类**
  进程所有权（见下一节），不是对这条的绕过：只有 `desktopproc.start` 一个 spawn 点。
- **确认之前一行用户代码都不许跑。** 顺序是产品语义的一部分
  （`test_not_a_single_line_runs_before_the_user_confirms`）。
- **Tavotto 的话只写 stderr。** stdout 是用户程序的——所以也没有 `--json`。
  **`--help` 是唯一的例外**：它在解析阶段就返回，一个子进程都没起，stdout 此刻
  不归任何用户程序，而 `--help` 是用户要的输出（POSIX），所以走 stdout 退 0；
  用法错误照旧 stderr 退 2。两个流向一起钉在
  `tests/native/test_run_cli_integration.py`（ADR 0021 §10.1，issue #198）。
- **`creationflags` 必须显式声明是哪一类**：GUI 拥有的隐藏子进程用
  `CREATE_NO_WINDOW`，CLI 拥有的控制台子进程用 `INHERIT_CONSOLE`
  （`test_windows_regressions` 按闭集判）。
- **屏障释放必经 `bridge_runner.release_barrier()`**：保存 patch → 恢复成
  脚本原样。下一个屏障 `rebase()` 重新采基准 + 重放。任何绕过它的释放路径
  都会让**故障路径上的语义比正常路径更宽松**（ADR 0021 §8.1）。
- **Figure 当前快照资格与已保存历史分开**：native release 已可能发出却无确定响应，或活屏障控制连接断开
  （runner 会释放屏障继续脚本），只撤当前屏障 receipt 的资格，不伪造成功执行事实。明确未发送 / 还原失败且连接仍活
  不撤；冷开时明示的已保存历史引用仍按文档合同读取。HTTP 返回的真实执行事实与 SSE 同样消费，不能按动作名猜是否执行；
  跨项目 approve 的归属来自已连接 session 的项目短 id，不能使用当前标签页。看护 `tests/native/test_native_release_outcome.py`、
  `test_native_api.py`、`web/src/store/nativeSessionSnapshot.test.ts`。
- **不许再写第二处 `pool.get()` 分支**：`app.py` 里所有"谁来渲染"都经
  `enginesession.resolve()`（结构性守卫
  `test_native_api::test_the_resolver_is_the_only_place_that_branches`）。
- **native 会话绝不进池**：LRU 淘汰会杀掉用户正在跑的脚本。
- **图与文档不一致只挡、不杀**（ADR 0080 / 0021 §9.3，Codex #549 第八轮）：`NativeSession`
  按 v1 render 结果的 `unrestored`（结构化字段，不解析 warning）记下「与文档不一致」的 stem
  与那份列表的 canonical hash；期间只放行同一份列表的重渲染（报 0 即解除），换列表的编辑、
  `export`、`preview_png` 一律 `native_figure_inconsistent`（409，与 offline 同一条路；导出
  作业里它和 offline 一样在拿 live 图那一步抛出）。「查标记 → 发请求 → 按响应更新」整段在
  会话的 `_figure_lock` 里（传输允许并发等待者，不锁就会在检查通过后排到不一致的 Figure
  上执行）；export / preview_png 临时套用再还原的那次失败同样在锁里记账（锚在会话列表上）；
  continue 成功后切 CONTINUING / DETACHED 也在同一段锁里（锁一放、状态还是 BARRIER 的
  那一瞬，等锁的渲染会把帧发给已经离开控制循环的 runner）。任何一张图不一致时 continue / detach 拒绝、terminate 放行；runner 侧
  `release_barrier()` 恢复不回去同样不放行（回同一个码、重放回编辑态；控制通道断了就按
  终止退出，ADR 0021 §8.1），两层各自成立。runner 的 `INCONSISTENT_CODE` ↔
  `runcodes.NATIVE_FIGURE_INCONSISTENT` 是严格同源对。看护 `tests/native/test_native_inconsistent.py`。
- **环境占用只有 `envlease` 一张表**：加第二张就保证了它们迟早不一致。
- **连接过的 socket 一律 `shutdown(SHUT_RDWR)` 再 `close()`。** Linux 上
  `close(fd)` **不唤醒**另一个线程里阻塞着的 `recv(fd)`——那个系统调用还持着
  底层的 file description，于是**套接字不拆、FIN 不发**，对端永远等不到 EOF；
  macOS 会让阻塞中的 `recv` 带 `EBADF` 返回，**所以这类缺陷本机恒绿、CI 恒红**。
  产品上的形状：用户按了 Ctrl+C，脚本收到了也退出了，但 runner 停在"脚本
  结束"那个屏障上等控制通道说话——通道没关、屏障不放、终端再也回不来。
  判据要两条：一条量**不变式本身**（替身 socket 记 `shutdown` / `close` 的
  调用顺序，任何平台都红），一条量行为（对端看不看得到 EOF，只有 Linux 红）。
  只留后者等于把判据的有效性押在 CI 的平台组合上。
- **runner 这一侧，握手之后对端 reset 与对端 EOF 是同一个结论：父进程走了**（#240）。
  CLI 撤掉 relay 之后 runner 只要再写一个字节（进屏障先发 `barrier` 事件），对端内核
  就回 RST，紧接着的 `recv` 读到 EOF 还是 `ECONNRESET` 只看 RST 与 `recv` 谁先到——
  纯时序。归错的形状是 Ctrl+C 之后一串 Tavotto 的 traceback + 退出码 1（而不是脚本的
  130），或者 `plt.show()` 屏障上的断线变成用户脚本的崩溃。归类只在
  `bridge_runner.Control` 一处（`ConnectionError` 一族，不放宽到 `OSError`；握手期间
  照旧大声失败）。判据用 `SO_LINGER(1, 0)` 的假父进程把次序钉死（只发 RST 不发 FIN，
  runner 不可能先读到 EOF）：`tests/bridge/test_bridge_parent_gone.py`。
- **native 面板"出自哪一档"只有一个出处**：`enginesession.profile_of()`。
  `/api/runtime/status` 的 `execution_profile` 与渲染路由读的是同一份，
  另立一份迟早在某个边角上分叉，而分叉的那一侧会在界面上显示成"能编辑"。

## 桌面拥有的脚本进程（P06，ADR 0125）

`ExecutionSpec.owner` 区分 native 档的两类进程所有权；`desktop` 的启动身份只由 `execspec.desktop_native_spec()` 构造，
`owner/env_source/stdin` 给 safe 即 `ValueError`（不是 safe 的开关）。纪律（看护 `tests/native/test_desktop_owned_process.py`、
`test_desktop_owner_scope.py`、`tests/test_execspec_desktop_owner.py`）：

- **`force_kill` / `shutdown` 永远是放手，不是 kill**——终端拥有的会话靠它不被误杀（EX09）。结束桌面拥有的进程只有
  `NativeSession.cancel_owned()`；终端会话调它抛 `native_process_not_owned`。
- **断开不是结束**：控制连接断了进程与租约照旧；租约只在所有者**确认**进程组 / Job 空之后放
  （`NativeSession._release_lease` 对 owned 会话看 `owned.finished`）。确认不了就持有，不谎报。
- **启动前取租约**（`envlease.acquire_native` 先于 spawn）；spawn 失败 / 连不上 / 提前退出都由所有者收进程、确认后放租约。
- **只动自己的组**：`start_new_session` / Job；不按 PPID 猜、不遍历进程表；取消发给本进程自己的 pgid / Job。
- **stdout / stderr 持续排空且不进控制协议**（用户输出里的伪控制帧不是协议）；stdin 通道（`pipe` / `null`）由桌面持有。
- 公开投影（`stable_payload` / `launch_context` / 回执 / `public_state` / 诊断）只带 `argv_count` / `run_config` / env 键名；
  值只在进程内（`session.spec` 私有，`repr` 不带值）。
- `creationflags` 声明 `CREATE_NO_WINDOW`（GUI 拥有的隐藏子进程）；Windows Job 代码在 CI 以替身 kernel32 单测，**真机 not_run**。
- `preparation.plan_for(execution="native")` 只改计划里的 `LaunchContext`，默认 `safe`；入口接线与输入见下一节（P07，ADR 0126）。

## 桌面拥有的脚本：输入与入口（P07，ADR 0126）

看护 `tests/native/test_desktop_input_bridge.py`（真 spawn 用户 Python）、`tests/test_desktop_open_to_edit_e2e.py`（真服务子进程 + HTTP）、
`web/src/store/nativeInput.test.ts`。纪律：

- **输入桥只属于 `stdin=bridge`**：`bridge_argv` 仅此档多 `--input-bridge`；terminal / `pipe` / `null` 命令行逐字节不变。runner 里提问的阻塞读
  在提问的主线程上，不起后台线程；`input_request` / `input_reply` 两个键名与 `nativesession.INPUT_REQUEST_EVENT` / `INPUT_REPLY_KEY` 严格同源。
- **EOF 粘性只属于 stdin 家族**（input / readline / read）；`getpass` 不受它影响也不制造它。
- **Pending 在后端、先到先得**：`answer_input` 在锁里认领再发；迟到 / 重复 / 错 id / 终端拥有的会话一律 `native_input_not_pending`（409）。
  事件与 `diagnostics()` 里没有提示词和答案；口令值不落任何盘（用例做字节扫描）。
- **取消是真终止**：准备会话取消、`POST /api/native/sessions/<id>/cancel`、关闭项目都走 `cancel_owned()`；`force_kill` 对 native 会话永远是放手。
- **入口只是换 runner**：`execution: "native"` 的 `script` 目标走同一个准备会话 / 同一个 `PreparationService` 状态机，只有 `_native_preparation_runner`
  替换 `pool.build_owned`；不另建状态机。省略 `execution` = safe，逐字节不变。
- 脚本自己的异常以 `script_error` + 真实 traceback 收场（进程放行跑完、退出码保留），不吞；native 路径不自动修复缺依赖。

## 显式输入声明的native捕获

显式输入的native捕获复用`inputdeclaration`唯一freezer：desktop按实际cwd与原运行配置匹配，terminal只在正面已知无参数且项目/入口/cwd匹配时可取得候选；未知参数不猜配置。声明行内冻结的改指批准在候选生成时对照`inputremap.snapshot()`现表重核：整表换代报`DeclaredInputsConflict`（重查记录现表代次就修得回来）；行内批准的规则被撤销/改指/重复时刷新救不回来（行没变，重查只会冻结同一行），降级为`DeclaredInputsError`——捕获暂停、启动照常，直到用户编辑声明，与safe侧「worker规则不再匹配已批声明即暂停捕获」同一语义（Codex #1925 P2）。桌面拥有的启动把计划观察到的代次一并带到分派点，且候选的现表对照取在**环境激活之后**（Codex #1925 P1：激活窗口里被动到的表到不了子进程的捕获握手，spawn之前收场）；批准里的目标资源缺失/类型不对只是`DeclaredInputsError`——launch降级为无捕获照常运行，与terminal、safe同一口径，不冒充计划过期。`spec.script_source`存在时候选的字节身份是启动脚本（runner侧`script_path`同理），scope身份仍是原脚本（ADR 0194 §二）。函数入口与包脚本按模块运行（ADR 0127/0196）与脚本分支同一捕获边界：实际目标源码读取前begin、绑定真实编译字节与执行id；父包import不冒领目标声明，import期（目标字节尚未绑定）的屏障只透传控制面、不销毁还武装着的pending capture——目标读取边界的屏障照常出证据（Codex #1925 P2）。父侧在原认证ACK中传私有候选，`nativerelay`只搬运调用方提供的通用握手字段，不解析引擎语义；无声明ACK/argv/事件保持。runner在实际源码读取前begin、绑定真实编译字节与执行id，每次barrier在引擎读取前finish，成功continue只resume原baseline，变化后不能重新授证。`NativeSession`只在首次进入同execution_id/snapshot_epoch的屏障保存私有fact，释放/EOF沿原状态机撤当前资格；getter不查当前磁盘。build与render/continue共用原Figure锁；仅有正证的本地build响应加原执行id，回执拒绝旧响应搭配新屏障。两条原有native回执入口复用同一投影，缺省JSON/identity不变；full graph不进SSE/公开状态。看护`tests/bridge/test_bridge_declared_inputs.py`、`tests/native/test_native_declared_inputs.py`、`tests/test_declared_input_native_launch.py`。

同一次finish在自有out_dir封存原输入字节时，barrier私有帧可另携`captured_input_archive` opaque descriptor，与fact一起冻结在同一epoch slot。两个getter共享原资格判据、不读磁盘；重复barrier不能追加/替换附件，缺字段的新epoch不继承旧slot。同lineage未变时可复用同一cache键，键不作为执行身份；真实新屏障仍需显式同版传递。回执从父已知缓存根核每份字节，并在IO后再核epoch/execution/fact/descriptor，EOF或release使当前附件失效，已保存历史不重写。封存详情与预算只有`preparation-and-receipts.md`一份权威。看护`tests/native/test_native_input_archive.py`、`tests/test_declared_input_archive_receipt.py`。

## ggplot2 原生适配器

适配器通过 `OwnedLaunch.ggplot_target` 在现有拥有者、注册表、认证传输和环境租约中启动 R。调用方指定项目内的 R 脚本、脚本生成的对象名和 SVG 点数尺寸。R 在完成控制握手、确认绘制包可用后执行脚本。用户标准输出仍由拥有者排空。

R 打不开文件时，错误本身只有「cannot open the connection」（按 R 的界面语言翻译），文件名在同一个调用的警告里。`ggplot_bridge.R` 只对 R 自己的这一句附上那条警告原文；其他错误照旧只给错误原文，不附无关警告。看护 `tests/test_native_ggplot_capture.py::test_owned_r_failure_names_the_file_r_could_not_open`。

找不到数据文件（ADR 0259）：桥在 `exit` 帧里另带 `failure = {report, cwd}`（错误在前、最近的警告在后，以及失败时的目录）。它只在 `nativesession._find_missing_input` 里看一眼，不存、不进事件历史和诊断包；认得出时公开状态多一个 `missing_input`（形状同 Python 的弹窗载荷）。新语言的桥交出同样两个字段即可，识别、弹窗、放置、重跑都不用改。看护 `tests/test_native_ggplot_missing_data.py`（真 R）与 `tests/test_missing_data_any_language.py`。

当前适配器支持普通文本的图标题、副标题、图注、四边坐标轴标题、名称唯一的图例标题、带独立图例键的普通文字条目和同侧名称唯一的单层分面标签的 RGB 颜色。副标题和图注按各自独立的绘制位置与文字绑定编辑。图例条目要求标题可唯一识别图例、条目文字在所属图例内唯一。图例条目的身份同时约束图例标题、绘制位置和文本，编辑和活态导出必须带上这份身份。适配器按实际 gtable 路径查找单个文本图元，用 grid 绘图清单定位它的 viewports 并读取点击区域。预览、清单和导出共享这些目标。它保留单次 `ggplot_build()` 和 gtable 的结果，按全量修改列表从原始 gtable 生成 SVG 预览或 Cairo PDF。两种设备分别绘制。更改画笔颜色不重跑统计图层与随机位置计算。显式输入声明仍须由来源适配器取得证据，现有 R 启动入口会拒绝这种声明。

单面板图的刻度文字使用实际绘制的轴侧、内部 guide gtable 和文字图元路径。每侧只提供一组简单的文字编辑目标，单独修改该组文字的画笔颜色。身份同时绑定轴侧与捕获得到的整组标签，并与图例条目一样要求编辑和活态导出携带目标身份。

连续色条刻度文字依赖本次构建识别出的普通 `GuideColourbar` 与实际绘制 guide 的唯一纯文本标题，再从 guide 中定位唯一文字组。编辑身份绑定绘制位置、色条标题和整组刻度标签。

`tests/test_native_ggplot_capture.py` 使用真实 R 核对颜色变化、其它 SVG 内容、统计调用次数、随机数状态及撤销结果。用例也核对桌面拥有者取消后由原注册表与租约完成收尾。

R 在 `script_end` 屏障已经执行完用户脚本。结束会话撤销活态编辑资格，已核对的归档回执仍可用于同一个项目进程里的保存和原图导出。实际再次启动的执行仍按原有来源账本撤销此前的回执。

桌面显式启动和保存恢复的使用边界见[原生 ggplot2](../../implementation/tavotto-core-v02-ggplot2.md)。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- CLI 拥有用户的 Python
- 确认前一行用户代码不跑
- Tavotto 只写 stderr（`--help` 唯一例外）
- 屏障释放必经 `release_barrier()`
- socket 先 `shutdown(SHUT_RDWR)` 再 `close()`
