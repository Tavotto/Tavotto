# ADR 0159：worker 池上限按内存自适应，后台补渲染不挤掉前台

日期：2026-11-02 · 状态：**Proposed**（反馈 TVM-Y37X「越改越慢」；2026-11-02 在 origin/main 上压测定位）
相关：[0003 worker 协议 v1](0003-worker-protocol-v1.md)、[0004 workerd supervisor](0004-workerd-supervisor.md)、[0128 跨图对齐](0128-smart-alignment.md)（邻居补渲染）；
`docs/rules/backend/worker-protocol-and-lifecycle.md`、`docs/rules/backend/process-boundaries.md`、`docs/rules/frontend/render-state-keying.md`。

## 动机

同一张图编辑 400 次不变慢（热渲染约 105 ms）。慢的是**会话池写死 `MAX_ALIVE = 3`** 时的 LRU 轮转：

| 轮流渲染的脚本数 | 中位耗时 | 冷启动 |
| --- | --- | --- |
| 2 / 3 | 约 105 ms | 0 次 |
| 4 / 6 | 约 1580 ms | **每次都冷启动**（15 倍） |

LRU 在「循环访问的工作集 > 容量」时命中率塌到 0。Windows 上冷启动本身可达 20–40 s，所以掉下这个悬崖体感就是「越用越慢、新开的图也慢」。
前端自己制造轮转：进图内编辑时 `crossFigureNeighbours` 给视口里所有可见的带脚本邻居补渲染（ADR 0128），SVG 预算驱逐之后 `svgEvicted` 又触发重画。

## 决定

1. **上限按内存自适应**，唯一出处 `pool.max_alive()`（淘汰、冷启动容量、`_pending_retirements` 的拒绝线、发布账本都问它）：
   `clamp(MIN_ALIVE=3, (可用物理内存 + 池内活会话数 × SESSION_MEMORY_ESTIMATE) × MEMORY_SAFETY_FACTOR(0.5) ÷ SESSION_MEMORY_ESTIMATE(500 MiB), MAX_ALIVE_CEILING=8)`；
   可用内存读不到 → 一律 3（下限），不对缺失的读数套用迟滞。读数通常缓存 60 s。
   - **池刚满时复核**：空池时的估算没有包含后续已驻留的会话。若上次有效测量时未满且上限小于 8，
     在池已满、前台要新键时复测可用内存，沿用同一公式。未扩容就不在窗口内继续复测；
     扩容后要等新上限也被填满。后台、热命中和指定上限不触发提前读取，并发测量共享结果。
     读内存不持池锁。
   - **自己会话占的内存算回预算**：`available` 是扣掉池内会话之后的余量，不加回来就会「会话越多 → 上限越小 → 淘汰 → 内存回来 → 上限变大 → 冷启动」自激振荡。活会话数在 `max_alive()` 重算时锁外近似读（`list(_workers.values())` 在 GIL 下原子，差一两个只让估计偏一点）。
   - **迟滞**：自适应上限的下降量小于 `MAX_ALIVE_HYSTERESIS`（2）时沿用旧值（只掉 1 不采纳），掉 2 以上才算真的内存吃紧。
   - **淘汰只发生在 `acquire()`**，且只在活会话数 > 上限时；上限回升或抖动从不主动杀热会话。环境变量 `TAVOTTO_MAX_ALIVE`（整数，夹到 [1, 64]，非整数忽略）覆盖自适应，给 Lab 压测用。
   - 读取在新模块 `engine/sysmem.py`，**纯标准库**（Flask 父进程规则）：Windows `ctypes GlobalMemoryStatusEx`、macOS `vm_stat`（free+inactive+speculative）、Linux `/proc/meminfo` 的 `MemAvailable`。
   - Windows 把已建好的会话按峰值复核（2026-12-20）。初版取不到 workerd 的子进程号，现在两条控制面都有用于回执核验的 `child_pid`。前台新键即将挤掉会话且常规预算刚好用满时，父进程可在池锁外用 [GetProcessMemoryInfo](https://learn.microsoft.com/en-us/windows/win32/api/psapi/nf-psapi-getprocessmemoryinfo) 查询池内每个进程。只要求有限查询权，用完关闭句柄。取[工作集和提交量](https://learn.microsoft.com/en-us/windows/win32/api/psapi/ns-psapi-process_memory_counters)两个峰值中更大的一个。
     任一会话仍在执行、建图未成功、正在收尾、身份变化、峰值缺失或大于 250 MiB，均沿用常规估算。macOS 和 Linux 也沿用常规估算。
     全部合格时，已驻留的每条按峰值的两倍预留，至少 250 MiB。设这些预留合计为 R，给下一条未知会话仍预留完整的 500 MiB。只有 `R + 500 MiB ≤ (可用物理内存 + R) × 0.5` 时才允许在常规上限之上多留一席，最多 8 条。等价地，给新会话留额后，至少还有与整个池预算相同的空闲内存。
     额外容量只绑定被测会话及其进程，身份变更时重算，不计入常规迟滞。缓存到期时，在这一席已被占用的情况下需要重新核全池峰值，以 `R ≤ (可用物理内存 + R) × 0.5` 续用。没有更改租约、关闭确认、在途任务或后台准入规则。
   - `max_alive()` 不许在持 `_lock` 时调（macOS 读内存是带超时的子进程）。
2. **取会话带意图**（闭集 `purpose`，请求体可选字段，缺省 `foreground`）：`foreground` / `neighbour`。
   - `neighbour` 命中热会话：**不刷新 `last_used`**，也不摘掉会话的「仅后台用过」标记。
   - 淘汰排序：先「仅后台用过」的会话（`_background_only`），其余默认按 LRU。用户刚离开的图优先保留。
   - 补充（2026-12-15）：内存只容纳 3–5 条会话时，按相同顺序查看 6 张图会让 LRU 反复收掉下一张图的会话。同一项目连续两轮按完全相同的顺序访问互异的前台会话，且轮长大于容量时，允许在新建会话需要腾一席时调整顺序。保留上一张图，在其余候选中先收下一轮最晚才会用的。候选顺序与访问记录不符、其他项目占位、仅后台会话、收尾未确认或一次要收多席时仍走原顺序。租约、使用中和关闭围栏的保护对两种顺序都生效。
   - 访问历史只随同项目的活会话共享，连续访问同一键只记一次。只存进程内散列，最多 `4 × MAX_ALIVE_CEILING` 条。它只影响优先级，复用、失效和身份判断始终核对原键。没有预先执行脚本，也不为轮换增加容量。
3. **后台补渲染不挤掉前台**：`neighbour` 需要新会话（冷启动 / 重建）而池里**别的**活会话已占满上限时不做，抛 `WorkerError(code="background_render_deferred")`，
   `/api/engine/render` 回 **409** `{"code": "background_render_deferred", "deferred": true}`；不发 `render.preparing` / `render.failed`，不进交接结论，不报错。
   前端把它当「暂不补渲染、保留旧画面」：状态回到发请求前，`wantPatches` 清掉、`deferredPatches` 记下，同步器不以后台身份重发同一版；
   用户进编辑 / 改值 / 脚本变更后它不再是「纯邻居」，照常以前台发。判定「纯邻居」的唯一函数是 `useEngineSync.renderPurposeOf`；调度仍只住 `renderScheduler`。

### 2026-12-30 补充：一次任务要同时用的会话

打开项目时池是空的，量到的上限会缓存一分钟；随后画布把几张图都起起来，一键排版取这些**已有**会话时沿用旧值，当场淘汰再串行重建
（4 核 8 GB 的 Windows 上 5 张图首开多花约 8 s）。`pool.reserve_sessions(任务, 张数)`：按同一条预算（已在的会话按两倍峰值、至少半个预算
记账，量不到峰值或还没起的按整个预算，合计仍只用可用内存的一半）判断这么多条能否同时活着；能就在任务期间把 `max_alive()` 至少抬到这个
张数（不超过天花板 8），任务结束后 30 s、或 180 s 没人续期自动失效。放不下、读不到内存、给了环境变量上限时什么都不改。
多个任务的张数**求和**记账、合计夹在天花板内，放不下的那个一张张来；两三张的小任务同样看内存与显式上限。只有本项目当前任务的
取消 / 清单失败才开始倒计时，关项目当场撤。

看护：`tests/test_pool_adaptive_cap.py`「任务期间的席位」一组。

## 协议兼容

- 请求加一个可选字段 `purpose`；不带 = `foreground`，行为与改动前一致。老前端 + 新后端、新前端 + 老后端（忽略未知字段，等于永远前台）都成立。
- 未知取值 400 `invalid_purpose`。
- 前台请求的字节形状不变：前端只在 `neighbour` 时才带 `purpose`。

## 后果

- 内存充裕的机器上，4–8 张图轮流渲染的冷启动从「每次」降到「每个脚本一次」；内存紧张的机器仍是 3，与改动前一致。
- 池可能比 3 多占最多 5 个 worker 的内存（约 2.5 GiB 估计值）：这是用户机器上的实际占用，所以安全系数取 0.5 且上限封顶 8。
- 邻居补渲染在池满时被推迟：跨图对齐候选在该邻居拿到 manifest 之前出不了线（与 ADR 0128 里「邻居还没渲染」同一状态），换来的是不再把用户正在编辑的图挤出去。

## 看护

`tests/test_pool_adaptive_cap.py`：上限公式的夹紧与读取失败回落、环境变量覆盖、单一出处（AST）、4/6 脚本轮流的冷启动计数、邻居不刷新 LRU / 不淘汰前台 / 先于前台被淘汰、
上限不随池内会话增多而下降、边界抖动下热会话不被反复淘汰（含迟滞）、`/api/engine/render` 的 purpose 透传、400 与 409 契约；`web/src/store/renderStore.test.ts` 与 `hooks/useEngineSync.test.ts` 的暂缓与意图用例。

## 未验证

Windows / macOS 真机的内存读数与 Lab 压测（`TAVOTTO_MAX_ALIVE` 对照）未在本 PR 里跑。
