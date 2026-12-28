# 渲染性能基线（Phase E）

日期：2026-08-18 ｜ 复现命令：`python scripts/bench_render.py --python .venv/bin/python --repeat 9`

这份文档是**测出来的**，不是估出来的。它存在的理由只有一个：Tavotto 之后的任何
「优化」都必须先在这里指出一个具体的数字，改完再回到这里给出同一张表的前后对照。
没有数字支撑的改动一律不做——那不是优化，是赌。

## 机器与版本

| 项 | 值 |
|---|---|
| 机器 | Apple M4 Pro（12 核）/ macOS 26.6.1 / `macOS-26.6.1-arm64-arm-64bit-Mach-O` |
| Flask 侧 | Python 3.13.11 + Flask 3.1.3 + PyMuPDF 1.28.2（`.venv`，无 matplotlib） |
| 渲染 worker | Python 3.13.11（Homebrew，来源 `system`）+ matplotlib 3.10.8 + numpy 2.4.3 |
| supervisor | `tavotto-workerd` release 构建（cargo 1.95.0） |
| 图库 | `examples/figures`（3 个面板 / 2 个脚本，全部 `cost=light`、**纯矢量**） |

## 方法（以及几个刻意的选择）

* 走**真实的 HTTP 端点**（`/api/engine/render`、`/api/engine/svg`、`/api/export`），
  不直接 import 引擎：用户等的是那条链路的总时间，绕过 Flask 量出来的数字好看但没用。
* 热态每个面板发 **9 次** override（每次都真的改一个 `fontsize`，绝不让 worker
  走「什么都没变」的捷径），取**中位数**——偶发的一次 GC / 磁盘抖动会把均值拉走。
* 每条控制面各起一次服务，**数据目录都是全新的临时目录**；否则「冷启动」量到的
  是上一轮留下的热态。
* **HOME 不隔离**（与 `smoke_app.py` 刻意不同）。matplotlib 的字体缓存在用户目录里，
  重置 HOME 等于每次冷启动都要重建一次字体缓存——实测在这台机器上是 **9 秒**，
  它会盖过所有别的数字，而真实用户一台机器只付一次。要量「新机器上的第一次」用
  `--fresh-home`，那是首次体验问题，见下面的观察 4。

## 基线

### 控制面：Python 池（`TAVOTTO_WORKERD=0`）

| 面板 | cost | 冷 wall | 冷 worker_get | 冷 build 往返 | 冷 script_build | 热 wall(中位) | queue_wait | patch_apply | canvas_draw | manifest | worker total | SVG | 导出 wall |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `Fig1_kinetics.pdf` | light | 458.3 | 160.8 | 267.9 | 87.8 | 28.1 | 0.0 | 0.0 | 11.6 | 14.7 | 27.0 | 38.4KB | 64.6 |
| `Fig2_correlation.pdf` | light | 322.8 | 2.1 | 294.8 | 116.0 | 25.0 | 0.0 | 0.0 | 8.8 | 14.5 | 24.0 | 36.4KB | 53.6 |
| `Fig2_yield.pdf` | light | 18.2（warm） | 0.1 | — | — | 17.4 | 0.0 | 0.0 | 7.4 | 8.4 | 16.4 | 28.0KB | 20.6 |

### 控制面：workerd（release）

| 面板 | cost | 冷 wall | 冷 worker_get | 冷 build 往返 | 冷 script_build | 热 wall(中位) | queue_wait | patch_apply | canvas_draw | manifest | worker total | SVG | 导出 wall |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `Fig1_kinetics.pdf` | light | 453.2 | 335.7 | 87.9 | 87.7 | 28.4 | 0.0 | 0.0 | 11.6 | 14.7 | 27.2 | 38.4KB | 64.4 |
| `Fig2_correlation.pdf` | light | 322.6 | 181.8 | 114.9 | 114.7 | 25.7 | 0.0 | 0.0 | 8.8 | 14.6 | 24.7 | 36.4KB | 52.8 |
| `Fig2_yield.pdf` | light | 18.3（warm） | 0.1 | — | — | 19.2 | 0.0 | 0.0 | 8.0 | 8.4 | 17.9 | 28.0KB | 21.4 |

单位全部是毫秒（SVG 列除外）。列的含义：

| 列 | 谁量的 | 含义 |
|---|---|---|
| `wall` | bench 客户端 | 整次 HTTP 往返 |
| `worker_get` | `app.py` | 取（必要时 spawn）会话——**既不属于 worker 也不属于 build** |
| `worker_get` 分段 | `pool.acquire` | `resolve_python_ms` / `env_decide_ms` / `launcher_prewarm_ms` / `watch_sync_ms` / `retire_wait_ms` / `pool_wait_ms` / `spawn_gate_ms` / `env_probe_ms` / `fingerprint_ms` / `spawn_ms`（Python 池）/ `handshake_ms`（workerd）/ `evict_ms`，只有进过那一段才有键；`worker_get_ms` 仍是总数，分段是加法 |
| `build 往返` | `pool` | 整条 build 命令（含子解释器启动与 `import matplotlib`） |
| `script_build` | worker | build 里 worker 自己那一段（跑脚本 + instrument + 首次预览） |
| `queue_wait` | `pool` | 排队多久（Python 池 = 抢 `w.lock`；workerd = 在 Rust 合并队列里等的时间，2026-12-22 起由它自报，下面的旧数据不含，口径见 ADR 0004 §6） |
| `patch_apply` / `canvas_draw` / `manifest` | worker | 应用 override / `savefig(svg)` / 重建 manifest |
| `worker total` | `pool` | 那一次 render 的 worker 往返 |
| `SVG` | bench 客户端 | `/api/engine/svg` 的响应体大小（前端每次渲染都要下载 + 解析） |

「warm」= 那一次并没有真的跑脚本：一脚本多产物时第二个 stem 的「第一次」已经是热的。

**`svg_ms` 为什么没有单列**：SVG 序列化与 draw 在 matplotlib 里是同一趟
（`print_svg` 边画边写），分不开，合并在 `canvas_draw_ms` 里（ADR 0003 §9）。

## 补测：含 imshow 的面板 + 预览 dpi

`examples/figures` 全是纯矢量图，量不出预览 dpi 的任何影响。另建一个只有一张
imshow 面板（600×800 随机矩阵 + 色条）的图库跑同一条链路，Python 池，repeat=9：

| 预览 dpi | 热 wall(中位) | canvas_draw | manifest | worker total | SVG |
|---|---|---|---|---|---|
| 200（默认） | 55.8 | 27.8 | 25.8 | 54.5 | 662.2KB |
| 100 | 46.6 | 18.7 | 25.7 | 45.4 | 165.6KB |
| 72 | 45.7 | 17.5 | 26.0 | 44.4 | 93.0KB |

同一个旋钮在纯矢量图上**完全无效**（同一次会话内背靠背对照，`examples/figures`）：

| 预览 dpi | Fig1 热 wall | Fig2_corr 热 wall | Fig2_yield 热 wall | SVG |
|---|---|---|---|---|
| 200（默认） | 28.1 | 25.0 | 17.4 | 38.4 / 36.4 / 28.0KB |
| 72 | 28.0 | 25.6 | 17.6 | 38.4 / 36.4 / 28.0KB（**字节数完全相同**） |

## 观察

1. **热态一次 override ≈ 17–28ms，其中 manifest 与 canvas_draw 各占一半左右。**
   `patch_apply` 恒为 0.0ms——override 的应用本身不是成本，**画**才是。
   manifest 内部再拆一层（探针，Fig1）：`fig.canvas.draw()` 6.0ms + 逐元素
   `get_window_extent` 8.5ms；`savefig(svg)` 另有 12ms（它自己又画了一遍）。
   **一次 render 画了两遍图**，这是热态最大的一块结构性开销（见「值得做的优化」1）。

2. **`queue_wait` 恒为 0.0ms。** 两条控制面都是——bench 是串行发的，没有并发。
   这条数据只能说明「串行场景下不排队」，**不能**说明真实用户不会排队（用户在慢图上
   连拖十几下正是 workerd 合并队列存在的理由）。要量排队必须先有并发压测，
   那是另一件事，本阶段没做。

3. **两条控制面的热态没有差别**（27.0 vs 27.2ms，差异在噪声内），冷启动总时间
   也一样（~455ms），但**成本落点不同**：Python 池把子解释器启动 + `import
   matplotlib` 记在第一条 build 上（`build 往返` 267.9ms vs `script_build` 87.8ms），
   workerd 把它记在 `open_session` 的握手里（`worker_get` 335.7ms，随后 build 只剩
   87.9ms）。这符合 ADR 0004 的设计（握手在会话建立时完成），也说明
   **workerd 的价值不在单请求快慢上**——它在队列合并、超时强杀、代序隔离上，
   本基线的串行场景根本触不到。

4. **首次体验是另一回事**：`--fresh-home`（模拟一台没跑过 matplotlib 的新机器）下
   Fig1 的冷启动 wall 从 458ms 涨到 **9867ms**，多出来的 9.4 秒全是 matplotlib
   重建字体缓存。它一台机器只付一次，但**用户第一次点开图看到的就是这九秒**。
   Windows 桌面版把 `MPLCONFIGDIR` 改道到数据目录（不往安装目录写），所以这九秒
   在那里同样会发生一次。

5. **导出（`/api/export`）21–65ms**，含 worker 全质量重渲染 + PyMuPDF 合成；
   imshow 面板 163ms。相对热渲染贵，但它不是交互路径，本阶段不动。

6. **run-to-run 噪声约 ±5%**（同一台机器、同一命令、无其它负载）。任何小于
   10% 的「改进」在这台机器上都读不出来，不要拿它当结论。

## Phase E 做了什么、没做什么

### 做了：缓存键诚实化 + 原子写入（E1）

`/api/render` 的磁盘缓存键从 `sha1(id|mtime|w)` 换成
`sha1(id|内容 sha1|w|后端-版本)`：

* mtime 回答的是「什么时候被碰过」，不是「里面是什么」。**可观察差异**：
  内容没变而 mtime 变了（touch、从备份还原、同步工具、重跑脚本出了同一张图）
  现在**照常命中**，以前会白重渲染一张 3200px 的预览。
* 反过来，换了 PyMuPDF 版本、同一个 PDF 渲出来的像素可能已经不一样，以前照旧命中，
  现在必然失效。
* 内容哈希用进程内 `{路径: (mtime, size, sha1)}` memo 免掉每次全文件哈希——
  **mtime/size 只是「要不要重算」的信号，身份永远是内容**。
* 缓存写入改临时文件 + `os.replace`；读到零字节（上一次写到一半被杀）当场删掉重建。
  看护：`tests/test_render_cache.py`（16 线程同键并发必须每个都拿到能解码的完整 PNG；
  把实现换回直写会立刻红）。

这一条的动机不是性能，是**正确性**：并发同键请求以前真的可能读到半个 PNG。

### 做了：端到端计时管道（E2）

worker（`build`/`render`/`export` 的 v1 响应）→ pool（`queue_wait_ms` /
`total_ms` / 冷启动折叠进来的 `build_total_ms`）→ `app.py`（`worker_get_ms`）→
`/api/engine/render` 响应体 + 一行结构化 INFO 日志 → 前端 `renderStore.timings`
（只存不显示，UI 归 Phase F）。全部是**加字段**，协议版本不升（ADR 0003 §1）。

计时管道自己踩过一次坑，值得记下来：第一版只量了 worker 内部，冷启动的
`script_build_ms` 根本不在 render 的响应里（build 是**另一条命令**），
`worker_get` 更是完全没人量——于是一次用户等了 10 秒的渲染，数据里只有 30ms。
**一个漏项就足以让整份性能数据说谎**，所以现在这三段全部显式量出来。

### 做了：预览 dpi 变成请求可带（E3-2，唯一过阈值的一条）

`/api/engine/render` 与 worker 协议 `render` 的 payload 新增可选 `preview_dpi`
（不给就是 worker 的 `--preview-dpi`，信封形状对既有调用方一字不变）。
数据见上面的补测表：含 imshow 的面板 200→100 让 `canvas_draw` 从 27.8 降到
18.7ms（−33%）、热 wall 从 55.8 降到 46.6ms（−16%）、**SVG 从 662KB 降到 166KB
（−75%）**；纯矢量图上一分钱都不值（字节数完全相同）。

**前端不接**——「编辑期降质换快显」是交互取舍，归 Phase F 判断。后端先把旋钮
留出来，Phase F 只需决定要不要发这个字段、什么时候发。

### 没做：manifest 的重复 draw（E3-1，被数据否掉）

嫌疑最大的一条：一次 render 画了两遍图（manifest 一遍 6.0ms，`savefig(svg)`
一遍 12ms）。两种实现都试了，**两种都被实测否决**：

* **把 SVG 挪到前面、manifest 复用 savefig 之后的布局**（省 7.4ms，占热态 26%）：
  bbox 直接错了。图例文字的 bbox 偏差 **0.18–0.32 figure 分数**——SVG 是按
  `preview_dpi=200` 画的，offsetbox 的落位于是留在 200dpi 的坐标里，而 manifest
  按 figure 自己的 dpi 换算。写回自检的容差是 0.5%，这个改动会让**每一次写回
  都报 replay_divergence**。数据损坏级，不可能通过。
* **`fig.canvas.draw()` 换成 `draw_without_rendering()`**（bbox 逐元素完全一致，
  最大偏差 0.000000）：只省 2.3ms（15.7 → 13.4ms），占热态 **8%，低于 15% 阈值**；
  而且在 3D + constrained_layout 的图上会多打一条
  `constrained_layout not applied because axes sizes collapsed to zero` 警告。
  收益不够，噪音是真的，不做。

### 做了：「只为布局」的 draw 不重采样图片（2026-09-24，一张用户图）

上面那两条否决都是在 `examples/figures`（纯矢量、25–68 个元素）上量的。2026-09-23 beta 用户的一张
PRB 三联图（(a) 面板是一张 2340×1920 的 PNG 以 lanczos 显示，(b)(c) 是 rasterized `pcolormesh`）
把「画两遍」的真实代价量出来了——**贵的不是「画」，是那张图的重采样**：

| 本机（M 系 / Python 池 / 热态 7 次中位） | canvas.draw（Agg） | `draw_without_rendering()` | 其中那一个 `AxesImage.draw` | 逐元素 `get_window_extent` ×284 | `savefig(svg, dpi=200)` |
|---|---|---|---|---|---|
| 修前 | 204.0 | 195.7 | 185.1 | 8.4 | 215.8 |

`draw_without_rendering()` 照样重采样，所以它在这里也只省 8ms——当年的否决在这张图上同样成立。
manifest 与几何 override 之后那次布局刷新要的只是布局与包围盒，图片元素的包围盒由 extent 决定、
与像素无关；于是这两次 draw 套上 `overrides.image_pixels_skipped`（这张 figure 里图片的 `draw` /
`make_image` 在实例上换成空操作，出来即删），预览 SVG 与导出不走这里、像素一个不少：

| `scripts/bench_render.py`，同一张图、同一台机器 | 热 wall | canvas_draw | manifest | 冷 build 往返 |
|---|---|---|---|---|
| 修前（825cd041） | 448.5 | 216.3 | 224.7 | 1139.9 |
| 修后 | **266.0（−41%）** | 217.5 | **38.7** | 941.6 |

拖动松手（真几何 patch，同一张图）：拖子图 443 → 259ms、拖文字 453 → 260ms。用户的 M2 Pro 上
同一段是 manifest 236 + 绘图 202ms，比例一致——**这张图本身重，不是那台机器慢**。

正确性：示例图库 + CompatBench 全部语料 + 专挑的图片边角（imshow+色条 / figimage / AnnotationBbox
里的 OffsetImage / constrained layout）共 87 张，跳过与不跳过的 manifest 逐字段相同；唯一的浮点差异
在 constrained layout 上（2.2e-16），与「不跳过连着 build 两次」本身的差异同量级。看护：
`tests/test_manifest_image_pixels.py`（数 `matplotlib.image._resample` 的调用次数，不跳过时 ≥1 证明尺子是活的）。

剩下的 217ms 是预览 SVG 那一遍（它真要像素）。热态里图片没变时重采样结果是可以复用的，但缓存键要覆盖
数据 / cmap / norm / alpha / 插值 / 变换 / dpi，另开一条做。

### 做了：预览 SVG 那一遍的重采样按实参内容缓存（2026-09-24，同一张用户图）

那 217ms 里约 170ms 是 (a) 面板的两次 lanczos 重采样（1005×1753，data 阶段的 MaskedArray 一次、
RGBA 一次），图没变时输入逐字节相同。缓存**没有**装在 artist 那一层（要枚举 cmap / norm / clim / alpha /
插值阶段……漏一个 = 预览显示旧图），而是装在 `matplotlib.image._resample`：它是纯函数，norm / cmap /
alpha 数组在进来之前已经算进 `data` 了。键 = 数据内容的 sha256（含 dtype / shape / mask）+ 输出尺寸 +
仿射矩阵 + `alpha=` / `resample=` 实参 + 它自己读的 getter（interpolation / resample / filternorm /
filterrad / origin）。

- **只在 `preview_hybrid._save_with` 里查**（contextvar）：manifest 的布局 draw、导出、别的线程一律直通。
- **版本闸**：`_resample.__code__.co_names` 必须落在三档（3.8.4 / 3.10.8 / 3.11.1）的并集里。3.11 就多读了
  一个 `image_obj.origin`——哪一版再多读一个，缓存不装、退回原路径（宁慢不旧）。
- 命中与写入都给副本：调用方会就地改返回值（`out_alpha[out_mask] = 1`）。只缓存 ≥ 2¹⁸ 元素的输入，LRU 64 MiB。

| `scripts/bench_render.py`，同一张图、同一台机器、交替各两轮 | 热 wall | canvas_draw | manifest | 冷 build 往返 | 导出 wall |
|---|---|---|---|---|---|
| 修前（af7c2cf4） | 261.6 / 259.2 | 216.7 / 215.1 | 38.6 / 37.6 | 1067.4 / 968.9 | 531.2 / 474.8 |
| 修后 | **106.4 / 103.1（−60%）** | **61.4 / 59.4** | 38.2 / 37.2 | 941.1 / 930.6 | 495.3 / 473.1 |

第一次（未命中）多付一次哈希：28 MB 的 float32 RGBA 约 8ms。

正确性（`tests/test_preview_resample_cache.py`，在 3.8.4 / 3.10.8 / 3.11.1 三档各跑一遍）：开缓存与不开的
预览 SVG 逐字节相同（未命中 / 命中 / 再命中 / 换 dpi，`svg.hashsalt` 钉住）；14 种图上改动 × rgba 与 data
两个阶段各一次，改完不是旧图、且改动真的改变了画面；直接调 `_resample` 逐维扰动实参。变异：从键里逐项
拿掉 12 项全红；存活的两项如实记在用例里——mask（C 那一层读的是 `.data`，mask 进键是不押注它的保险）与
origin（3.10 不读它；在 3.11.1 上拿掉它由 `origin_nearest` 抓红）。

### 没做：队列（E3-3）

`queue_wait` 恒为 0.0ms（观察 2），没有任何数据支撑去动它。workerd 已经有合并
队列，Python 池是参考实现，不加复杂度。

## 假实时预览（Phase G）：客户端那一半的账

日期：2026-08-18 ｜ 复现：`cd web && npx playwright test e2e/fake-realtime.spec.ts`

后端的 `timings` 回答的是「matplotlib 那边花了多久」。它看不见另一半——**用户从
按下鼠标到画面动起来等了多久**。Phase G 把这半边也量出来了，出处是
`web/src/lib/previewTrace.ts` 维护的计时环（`window.__MM_PREVIEW_TIMINGS__`）。

### 真浏览器（Chromium，Playwright，`examples/figures` 的 Fig1_kinetics）

| 项 | 实测 | 说明 |
|---|---|---|
| `preview_first_frame` | **12–30ms** | pointerdown → 第一帧预览落进 DOM。含 2px 起拖阈值与一次 rAF 等待，所以下限就是一两帧 |
| `preview_frame_count / move_count` | 40 / 40 | **这条脚本里合并率为 0**：Playwright 的 `mouse.move` 是一次一等，每一步都赶得上自己那一帧 |
| `commit_to_authority_ms` | **36–37ms** | pointerup → 权威 SVG 换上画布，整条 HTTP 链路 |
| 拖动期间 `/api/engine/render` | **0 次**（40 次 pointermove） | 用例直接数 network request，不是数 mock |

对照同一台机器同一个面板的后端热态中位 **28–32ms**（上面的基线表）：
commit→权威 的 36ms 里，matplotlib 那段占了八成以上，**剩下的都在网络与 JSON**。
这也说明「继续压前端」没有意义——要更快只能压 worker 那一段。

### DOM 写入本身的代价（jsdom，非浏览器）

浏览器里量不到「单纯写一帧要多久」（一帧里还有布局与绘制）。这张表是 jsdom 里
纯 DOM 写入的成本，**只用来回答「预览本身会不会成为瓶颈」**，不是帧预算：

| 操作 | 中位 | p95 |
|---|---|---|
| transform 首帧（含采 base） | 0.37ms | 0.51ms |
| transform 后续帧 | 0.24ms | 0.27ms |
| 样式首帧 `line.color` | 0.27ms | 0.36ms |
| 样式帧 `scatter.facecolor`（`<defs>` + 5 个 `<use>`） | 0.04–0.07ms | 0.16ms |
| **100 次 pointermove → 1 帧（总）** | **0.25ms** | 0.26ms |

最后一行是 rAF 合并的证据：一百次 `previewTransform` 加起来与**一次**落地写入
同一量级——被合并掉的 99 次几乎不要钱。（SVG fixture 18.8KB；真实
Fig1_kinetics 的 SVG 是 38.4KB，同一量级。）

### 这几个数字**不**是什么

* 不是「拖动一定 30ms 内跟手」的保证。首帧含一次 rAF 等待，掉帧的页面上会更久。
* 不是重图的数字。`examples/figures` 全是 `cost=light` 的纯矢量小图；
  heavy 脚本的 commit→权威 仍然是**秒到分钟**级——预览的价值恰恰在那里最大，
  但没有样本就不写数。
* jsdom 那张表不能当浏览器帧预算用：jsdom 没有布局也没有绘制。
## 界面动效（Phase H）：加了动画之后还剩多少余量

日期：2026-08-18 ｜ 复现：`cd web && npx playwright test e2e/motion.spec.ts`
（数字由 CDP `Performance.getMetrics` 前后取差得到，除以帧数）

动效的问题从来不是「加一个 180ms 的过渡贵不贵」，而是**它跟正在跟手的东西
抢不抢主线程**。所以先量的是没有动效时的余量。

### 余量：拖动画布对象时主线程占用多少

| 场景（140 帧，Chromium） | 主线程/帧 | 其中脚本 | 样式+布局 | 掉帧 |
|---|---|---|---|---|
| 空转（12 个对象） | 0.11ms | 0.02 | 0.00 | 0 |
| 拖 1 个对象（12 个对象） | **1.96ms** | 1.38 | 0.13 | 0 |
| 拖 1 个对象（48 个对象） | **1.77ms** | 1.22 | 0.11 | 0 |

两条结论：60Hz 预算 16.7ms **只用掉约一成**；而且 12 → 48 个对象代价不变——
immer 的结构共享 + `ObjectView` 的 memo 是有效的，**代价随选区大小走，
不随画布规模走**。动效的开销落在这段余量里。

### 侧边抽屉：动 width 到底贵多少

停靠态的抽屉动宽度会连锁触发「画布列重排 → `CanvasStage` 的 ResizeObserver →
两次 setState → OverlaySvg 重渲染」。这条链是真的，但代价可接受：

| 逐帧改动（120 帧） | 主线程/帧 | 其中脚本 | 样式+布局 | 掉帧 |
|---|---|---|---|---|
| `transform`（覆盖态走这条） | 0.51ms | 0.02 | 0.04 | 0 |
| `width`（停靠态走这条） | **1.60ms** | 0.38 | 0.30 | 0 |

所以停靠态就用 width（画布本来就该跟着让位），覆盖态用 transform。
抽屉内容包在**定宽的内层**里、外层 `overflow: hidden`——这不是样式偏好：
不包的话那 180ms 里抽屉子树每帧重排，文字按钮跟着挤；包起来之后每帧重排的
只剩画布列。e2e 里直接断言「内容层宽度全程不变」。

### 这几个数字**不**是什么

* 不是低端机的数字。同一台 M 系 Mac、60Hz、Playwright 的 Chromium；
  Windows 的 WebView2 与集显机器没有样本，**没测就不写**。
* 不是「动效永远免费」。上面两张表是**同一时刻只有一件事在动**。抽屉开合
  与面板拖动同时发生的情况没有量过（实际也几乎不会同时发生）。
* 拖动那张表里的「48 个对象」指画布上的对象总数，拖的始终是 1 个。
  多选拖动的代价随选区线性增长，那才是这条链的真实上界。

## 路径几何（manifest 的 `geometry`）：加了多少账

选中轮廓与命中判据从 bbox 换成**真实路径**之后，`build_manifest` 每次要多
取一遍路径并抽稀（`engine/pathgeom.py`）。这是加在**每一次渲染**上的固定
成本，所以单独量了一遍：同一个进程里把 `pathgeom.element_geometry`
monkeypatch 成返回 None 做开/关对照（`manifest_ms` 的中位，各 9 次）。

| 图 | 关 | 开 | 增量 | manifest JSON | geometry 元素 / 点数 |
|---|---|---|---|---|---|
| `examples/figures` Fig1_kinetics | 17.19 | 18.01 | **+0.82ms** | 26.9→27.8KB | 2 / 33 |
| `examples/figures` Fig2_correlation | 16.41 | 17.39 | **+0.98ms** | 26.3→26.4KB | 1 / 2 |
| `examples/figures` Fig2_yield | 9.35 | 9.58 | +0.23ms | 17.4→17.4KB | 0 / 0 |
| 合成「重」图：8×20000 点带噪谱线 + 2 块 fill_between | 235.2 | 261.6 | **+26.3ms**（+11%） | 25.6→130.3KB | 11 / 5352 |

真实图库上是 **+0.2～1.0ms**（占 manifest 的 2～6%、占热渲染往返的 3～4%），
JSON 只多几百字节。合成的重图上是 +26ms —— 但那张图本身的 manifest 就要
235ms，比例仍是一位数末尾。

### 两条被数据逼出来的实现选择

1. **取路径必须一次拿 numpy 数组，不能逐段迭代。**
   `Path.iter_segments()` 在两万点的谱线上要跑两万次 Python 循环：八条线
   **+550ms**，比整次渲染还慢。换成 `Path.cleaned()`（一次 C 调用返回
   vertices/codes 两个数组）之后同一段是 **2.9ms**。
2. **超长路径先按段取极值，再交给 RDP。**
   噪声让几乎每个点都成为 RDP 的转折点，栈递归退化成上万次 numpy 调用
   （单条 20000 点 26ms、八条 360ms）。改成先切 150 段、每段留 x/y 的上下沿
   （`_block_extremes`，1.8ms/条）之后，点数直接落到 600 的上限之内，而且
   **每个留下的点都是曲线上的真实点**——纵向包络逐段精确，测试拿 bbox 当尺子
   看住这一点。这一档之后不再跑 RDP：它只能再省一半点，却要多花五倍时间。

### 还没量的

* geometry 对**前端**的账（多几百个点的 `<path>` 描边、命中时的距离计算）
  没有单独量过。命中是 pointerdown/move 时的一次 O(点数) 扫描，点数有 600
  的硬上限，量级上应当远低于一帧；但**没测就不写**。
* 总点数预算（`TOTAL_BUDGET = 8000`）用完之后的降级路径没有性能样本——
  它本来就是安全阀，不是常态。

## 值得做的优化（按数据支撑排序，标注归属阶段）

1. **首次启动的 9.4 秒字体缓存**（观察 4）——目前只在 `--fresh-home` 下暴露，
   但每个新用户都会付一次，而且发生在他第一次点开图的时候。可做的方向：安装/首启
   时后台预热一次字体缓存，或在冷启动 SSE 里如实告诉用户「首次准备渲染环境」。
   **归属：产品体验，不属于本阶段的引擎优化**，先记在这里。
2. **冷启动里 ~180ms 的子解释器启动 + import**（`build 往返 − script_build`，
   两条控制面各自的形态见观察 3）。真正能砍它的是**预热一条空闲 worker**，
   而不是让 import 变快。**归属：Phase F 之后**，且必须先回答「预热几条、
   按什么策略」——预热的内存代价是每条会话一整个 matplotlib。
3. **编辑期降质快显**：数据只支持一种情况——**含 imshow 的面板**。那里
   `preview_dpi` 200→100 省 16% 的往返和 75% 的传输；纯矢量面板上做这件事是
   零收益（见补测第二张表）。**归属：Phase F，已做**：前端只对
   manifest 里有 `role=="image"` 元素的面板、且只在防抖那一路带
   `preview_dpi: 100`，松手/结束事务由 `flushRender` 按默认 dpi 定稿
   （`web/src/hooks/useEngineSync.ts`，vitest 看护）。纯矢量面板一律不带。
4. **拖动期间的 matplotlib 往返（Phase G，已做）**：以前拖一个图内元素只有
   松手才渲染（这条本来就对），但**属性页的 scrub 与取色每改一个值就发一次**。
   现在这两类走 `render:'none'` + SVG 局部预览，整轮只在收尾发一次
   （`web/src/store/svgPreviewStore.ts` 的能力表 + `useEngineSync` 的渲染策略）。
   收益按上面的表算：一次三十步的取色从「最多 30 次 × 28ms 的往返」降到 1 次。
5. **并发下的排队行为完全没有数据**（观察 2）。「用户连拖十几下」是 workerd
   合并队列的立项理由，却从来没被量过。**归属：需要一个并发压测脚本**，
   本阶段没做，也不该靠猜。
6. **manifest 的逐元素 `get_window_extent`（8.5ms / 26 元素）**：目前占热态约
   30%，但它是「量每个元素在哪」这件事本身的成本，没有明显的重复计算可砍。
   真要动得先有更大的图库样本（本基线只有 25–68 个元素的小图）。**归属：待定，
   证据不足。** 2026-10-30 补测发现最终 SVG 清单之外还有一份前置完整清单会被丢弃；
   下面只去掉这份被丢弃的测量，最终清单与必要的前置布局仍保留。

### 补测：前置清单测量（2026-10-30）

同一台 macOS 机器、同一 Python 3.13.16 / Matplotlib 3.11.2 进程：合成图包含
6 个子图、72 条线、6 个图例、18 个标注，使用 constrained layout。每种路径先
预热 2 次，再交替测 7 次；每对样本的完整 manifest 和 SVG 字节均相同。
这量的是进程内的参数应用、布局、SVG 绘制和最终清单，**不含 HTTP、浏览器与上屏**，
不能与上面的端到端 wall 数字直接比较，也不能推断所有图的收益。

| 中位数（范围，ms） | 原路径 | 优化后 | 中位数变化 |
|---|---:|---:|---:|
| 前置准备 | 302.4（294.0–312.2） | 222.6（220.3–249.0） | −26.4% |
| 进程内整次绘制 | 631.5（620.3–647.0） | 569.3（550.7–587.9） | −9.8% |

前置阶段继续做 Agg 布局、图例布局、隐藏 3D 投影和刻度登记；最终清单仍由
SVG renderer 测量。`tests/test_preview_prepare_equivalence.py` 对普通布局、
tight / constrained 布局、裁切图幅、3D、公式与位图组合检查警告、清单及 SVG 等价。

## 大图预览基线（issue #181，修复前）

日期：2026-08-28 ｜ 提交：`b23f8d9` + 本分支的合成 fixture ｜ **这是 before-fix
基线**，任何针对 [ADR 0022](adr/0022-complexity-aware-editor-preview.md) 的改动
都要回到这张表给出前后对照。

上面那份 Phase E 基线量的是**普通科研图**（25–68 个元素、纯矢量、SVG 几十到
几百 KB）。issue #181 是另一个量级的问题：多面板 `pcolormesh`，预览 SVG 里
每个 cell 一个 `<path>`。这一节把那个量级测出来。

### 复现对象

合成 fixture `tests/fixtures/large_figures/issue_181_large_pcolormesh.py`
（**不含任何用户数据**，`np.random.default_rng(181)` 现生成）：2×2 图，三格
`pcolormesh`（默认 n=470 → 每格 220 900 个 quad）+ 一格普通曲线 + 色条 +
标题/轴标签/图例。规模旋钮 `TAVOTTO_ISSUE181_MESH_N`。

摊成可用图库并跑基线：

```bash
python tests/support/large_figures.py /tmp/issue181-lib --python "$(command -v python3)"
TAVOTTO_ISSUE181_MESH_N=470 python scripts/bench_render.py \
    --python .venv/bin/python --figures /tmp/issue181-lib --repeat 3 --plane python
```

### 机器与版本

| 项 | 值 |
|---|---|
| 机器 | Apple M4 Pro（12 核）/ macOS 26.6.2 / `macOS-26.6.2-arm64-arm-64bit-Mach-O` |
| Flask 侧 | Python 3.13.11 + Flask 3.1.3 + PyMuPDF 1.28.2（`.venv`，无 matplotlib） |
| 渲染 worker | Python 3.13.11（Homebrew，来源 `system`）+ matplotlib 3.10.8 + numpy 2.4.3 |
| 控制面 | Python 池（`TAVOTTO_WORKERD=0`）；**workerd 这一轮没测** |
| 热态样本 | 3 次取中位 |

### 数据（before fix）

| 指标 | 值 | 出处 |
|---|---|---|
| `svg_bytes` | **126 132 735**（120.3 MiB） | `bench_render.py` |
| `svg_path_count` | **662 772** | 同上（= 3 × 470² 个 quad + 72） |
| `svg_image_count` | 1 | 同上（色条渐变） |
| SVG 里的元素总数（= 插进 DOM 后的节点数） | **663 533** | 逐 tag 数了一遍 |

（`svg_path_count` 2026-08-29 从 662 773 更正为 **662 772**：`bench_render.py`
的分块计数漏了「减去重叠区里数得完整的那些」，每有一个 `<path` 恰好整个落在
5 字节重叠区里就多报一个。判据已修，`tests/support/preview_hybrid_probe.py`
的 `_svg_file_stats` 与它同一条，并有一条三种数法互比的用例
（`test_the_two_ways_of_counting_the_same_svg_agree`）。那 72 个正是 hybrid
之后剩下的全部矢量 path——两条独立路径上数出来的同一个数。）
| `manifest_ms`（热，中位） | 206.3 | worker 自报 |
| `canvas_draw_ms`（热，中位） | 11 789.1 | worker 自报（`savefig(svg)`，见 ADR 0003 §9） |
| `total_ms`（热，中位） | 11 992.7 | worker 自报 |
| 热 `wall_ms`（客户端整次往返，中位） | 11 995.7 | `bench_render.py` |
| 冷 `wall_ms` | 24 334.2 | 同上 |
| 冷 `script_build_ms` | 11 969.1 | worker 自报 |
| 冷 `script_exec_ms`（**用户脚本自己那一段**） | **74.6** | worker 自报 |
| 导出 `wall_ms`（单面板 PDF，dpi 600 + PyMuPDF 合成） | 22 503.2 | `bench_render.py` |

`inline_svg=True` 那条**真实前端链路**单独量了一次（前端恒发它，见
`web/src/lib/api.ts`）：

| 指标 | 值 |
|---|---|
| worker 响应里的 `svg` | 126 132 735 字节 |
| Flask 交给浏览器的 JSON | **134 187 191 字节（128.0 MiB）** |
| 一次 render 之后 Flask 进程的峰值 RSS | **1 245 MB** |
| worker 进程峰值 RSS | not measured（`ru_maxrss` 只统计被 `wait()` 过的子进程，这条路径上它已被丢弃） |
| 浏览器 DOM 节点数 / WebView2 内存 | not measured —— 见下 |

### 这几个数字说明什么

1. **成本几乎全是 Tavotto 自己的预览 SVG，不是用户的脚本。**
   `script_exec_ms = 74.6`，而 `script_build_ms = 11 969.1`：用户的
   `pcolormesh` 调用 75 毫秒就返回了，剩下的 11.9 秒全花在**我们**把它
   序列化成矢量 SVG 上。「让用户自己 `set_rasterized(True)`」这条出路因此
   在数据上就站不住——慢的不是他的图，是我们的表示法。
2. **`canvas_draw_ms` 占热态的 98%。** 不是 manifest（206ms，1.7%）、不是
   patch apply（0.006ms）、不是排队（0ms）。任何不动预览表示法的优化
   （更快的 manifest、更好的队列、缓存）在这张图上最多省下 2%。
3. **JSON 比 SVG 还大 8 MB**：`ensure_ascii=False` 之后仍要转义，加上 manifest。
   issue #181 报的「134MB」正是这个数——它是 **worker → Flask → 浏览器**
   三跳里每一跳都要完整持有一遍的那个 payload。
4. **1.2 GB 峰值 RSS 出现在 Flask 侧，而 Flask 侧连 matplotlib 都没装。**
   放大发生在「读回 → 解析 JSON → 再编码 JSON」这三步的中间副本上，与
   渲染无关。**这正是「先 read 再判断太大」为什么不算保护**。
5. **663 533 个节点**是浏览器那一半的账。Phase G 量过 DOM 写入本身的代价
   （见上文），那里的量级是几十到几百个节点。

### 没测的，以及为什么

* **浏览器 / WebView2 的实际内存与冻结时长**：`dangerouslySetInnerHTML`
  一份 126 MB 的 SVG 正是 issue #181 的症状本身，在本机跑它只会得到一次
  无响应，量不出可比的数字。这项要在 ADR 0022 的安全闸落地**之后**，
  用受控规模（临近阈值）在真浏览器里测，属于后续 Session。
* **workerd 控制面**：本轮只测 Python 池。两条控制面在这条路径上走的是同一份
  `figsession.do_render`，差异在信封传输——大 payload 下它可能不一样，但那是
  另一个问题，没有数据就不写进来。
* **多面板并发**：#181 的用户环境是多个大 mesh 面板同时在画布上。本基线只测
  一个面板；并发下的排队行为在 Phase E 就已经标注为「完全没有数据」。

## 大图预览：Session 01 安全闸之后（issue #181）

日期：2026-08-28 ｜ 同一台机器、同一个 fixture（n=470）、同一条链路
（`pool.one_shot` + `override(inline_svg=True)`，前端恒发 `inline_svg`）。

| 指标 | 修复前 | 修复后 | |
|---|---|---|---|
| worker 响应里的 `svg` | 126 132 735 字节 | **不存在** | `preview.mode = raster` |
| `read_text()` 调用次数 | 1 | **0** | 判定在读之前（`stat().st_size`） |
| 交给浏览器的 JSON | 134 187 191 字节 | **≈ 97 400 字节** | **1378×** |
| 服务进程峰值 RSS | 1 245 MB | **≈ 25 MB** | **50×** |
| manifest 元素数 | 95 | 95 | 语义保真（不变量 1） |

（后两行取整：JSON 里带着 `timings`，那几个浮点数的位数每次不同，峰值 RSS
同样有百分之几的抖动。两次独立测量分别是 97 392 / 97 391 字节、
24.8 / 25.7 MB——量级是结论，末位不是。）

raster 档下用户实际看到的那张图（`preview_png`，宽度钉死
`previewbudget.RASTER_PREVIEW_WIDTH_PX = 1200`）：

| 指标 | 矢量预览 SVG | 位图预览 PNG | |
|---|---|---|---|
| 出图耗时 | 11 789 ms | **210 ms** | **56×** |
| 字节数 | 126 MB | **1.1 MB** | **112×** |
| base64 之后（MCP 那条路） | — | 1.5 MB | 受控，不是百 MB 级 |

### 还没解决的（这一轮刻意没碰）

* **`canvas_draw_ms` 一分钱没省**：12.3 秒的 `savefig(svg)` 照旧要跑一次
  ——安全闸只是不让那份产物进内存与 DOM，没有让它不产生。真正砍掉这一段是
  Session 02/03（复杂度分析器 + hybrid：mesh 层直接 rasterize，根本不生成
  那 66 万个 `<path>`）。**Session 03 已兑现，见下文。**
* **软闸（8–16 MiB）今天不改变任何行为**，见 ADR 0022 §4。**Session 03 起
  它生效**（越过它且名单没收满 ⇒ 全收、重画一遍）。
* **浏览器侧仍未实测**：闸落地之后可以用「临近阈值」的受控规模在真浏览器里
  量 DOM 节点数与 WebView2 内存了，但那是 Session 05 的事。

## 大图预览：hybrid 之后（issue #181，Session 03）

日期：2026-08-29 ｜ 同一台机器、同一个 fixture（n=470）｜出处
`python tests/support/preview_hybrid_probe.py --n 470 --bench`。

**A/B 在同一进程同一次运行里交替**：同一张 Figure、同一个会话，一次按正常
预算渲（hybrid），紧接着把六个闸全抬走再渲一次（纯矢量对照）。**不同时刻的
两次跑是两个样本，不是对照**——机器负载、热缓存、别的进程都会偏向其中一侧。
热态取 3 次中位。

| 指标 | 纯矢量（= 修复前） | hybrid | |
|---|---:|---:|---|
| 预览 SVG `svg_bytes` | 126 132 735 | **1 838 682** | **68.6×** |
| `<path>` | 662 772 | **72** | **9205×** |
| `<image>` | 1 | 4 | 三块 mesh 各一张 + 色条色带 |
| 热 `canvas_draw_ms`（中位） | 11 118.0 | **320.0** | **34.7×** |
| 热 `manifest_ms`（中位） | 185.6 | 185.7 | 不变（语义那一步没动） |
| 热 `preview_plan_ms`（中位） | 0.039 | 0.041 | 1 : 271 000 |
| 热 `total_ms`（中位） | 11 302.4 | **505.8** | **22.3×** |
| **冷 build**（`instrument_all`，含首次预览） | 11 420.5 | **537.4** | **21.3×** |
| `preview.mode` | vector | hybrid | |
| `preview.rasterized_artist_count` | 0 | 3 | |

纯矢量那一列**逐字节复现了修复前基线**（126 132 735 字节、662 772 个
`<path>`）——同一个 fixture、同一台机器，两个月前用另一条链路（HTTP +
`bench_render.py`）量的。对照组不是重新叙述一遍旧数字，是当场量出来的。

三次独立测量的 `canvas_draw_ms`：hybrid 339.2 / 331.6 / 320.0，vector
11 369.9 / 11 257.6 / 11 118.0；冷 build hybrid 564.5 / 556.2 / 537.4，
vector 11 371.8 / 11 433.6 / 11 420.5。**量级是结论，末位不是。**
（`preview_plan_ms` 含计时包装自身的开销；分析器的裸开销 0.0165 ms 见下一节。）

### 这几个数字说明什么

1. **省下来的正是「我们自己的表示法」那一段。** `canvas_draw_ms` 从 11.1 秒
   降到 0.32 秒，而 `manifest_ms` 一动没动（185.6 → 185.7 ms）——后者是语义
   那一步，它本来就不该变，不变就是不变量 1 的一个旁证。
2. **冷 build 与热 render 同步下降**（21.3× / 34.7×）。接线点只有
   `figsession.render()` 一处，两条路走的是同一段代码。只在 render request 上
   rasterize 的实现会让这张表的「冷 build」一行原地不动——用户第一次打开图
   仍然要等 11 秒，而那正是 issue #181 报的症状。
3. **预览 dpi 这个旋钮终于有用了。** 修复前它在纯矢量 mesh 上一分钱不值
   （dpi 72→300 耗时与体积一模一样）；hybrid 之后 mesh 层是 `<image>`，同一张
   n=200 的图 dpi 72 是 310 KB、dpi 200 是 600 KB。手势中降 dpi 这条既有策略
   从此在大图上真的省钱。
4. **1.8 MB 仍然不算小**，但它比 8 MiB 软闸低一个数量级，也比 16 MiB 硬闸低
   一个数量级——这张图从此走的是正常的内联 SVG 那条路，不再触发 raster 降级。
5. **72 个 `<path>`** 就是这张图上「语义编辑层」的全部：坐标轴、刻度、图例、
   第四格那两条普通曲线。**它们一个都没被 rasterize**——hybrid 的契约在数字上
   是这一行。

### 还没解决的

* **浏览器侧仍未实测**（DOM 节点数、WebView2 内存、首帧时间）。现在有了
  受控规模的产物（1.8 MB / 76 个节点），这一测终于跑得起来——Session 05。
* **`manifest_ms` 现在是热态里最大的一段**（185.7 ms，占 37%）。它里面有一次
  `fig.canvas.draw()`（量包围盒必须有 renderer）。Phase E 量过一次「去掉重复
  draw」，被数据否掉；在 hybrid 之后它的占比变了，值得重新量一次。
* **导出仍然是 22.5 秒**（单面板 PDF，dpi 600 + PyMuPDF 合成）。那是不变量 2
  要求的：导出走的是用户原来的矢量语义，一个 `<path>` 都不少。

## 前端 SVG payload 的驻留字节（issue #181，Session 04）

日期：2026-08-29 ｜ 出处 `web/src/store/svgMemoryBudget.test.ts` 的
「真实巨型 payload」一组（跑 `cd web && pnpm test`）。**四版各 12 MiB 的真
字符串**过一遍真的 `renderStore.render()`，不是声明出来的字节数。

**A/B 在同一次运行里交替**（同一进程、同一条 `render()` 代码路径，紧挨着的
两趟，只改输入）：对照那一趟让四个变体**全都挂在画布上**，于是每一份 payload
都被 pin 住、一份都驱逐不掉——那正是 Session 04 之前的驻留形状。

| 指标 | 全被 pin（= 本 Session 之前） | 预算可以动手 | |
|---|---:|---:|---|
| 驻留 SVG payload（`residentSvgBytes`） | 48 MiB | **12 MiB** | **4×** |
| `byKey` 条目 | 4 | 4 | 不变 |
| 带 manifest 的条目 | 4 | 4 | 不变（不变量 4） |
| 还挂着 `svg` 的条目 | 4 | 1 | |

把两个预算常量临时改成 `Number.MAX_SAFE_INTEGER` 再跑一遍，得到的是同一组
数（48 / 144 MiB）——两种「关掉预算」的方式互相印证。

**这几个数是用两把独立的尺子量的。** 一把是 `residentSvgBytes`（我们自己的
记账），另一把是 V8 的 `process.memoryUsage().heapUsed`（`v8.setFlagsFromString
('--expose-gc')` + `vm.runInNewContext('gc')` 取到真 gc，连跑四次再读）：

| 场景 | 记账 | V8 heapUsed 增量 |
|---|---:|---:|
| 1 文件 × 4 变体 × 12 MiB，预算关 | 48 MiB | 48.1 MiB |
| 1 文件 × 4 变体 × 12 MiB，预算开 | 12 MiB | 12.1 MiB |
| 3 文件 × 4 变体 × 12 MiB，预算关 | 144 MiB | 144.2 MiB |
| 3 文件 × 4 变体 × 12 MiB，预算开 | 36 MiB | 36.2 MiB |

**第一次量的时候两侧的 heapUsed 一模一样**（42.5 MiB vs 42.5 MiB），看起来像
「预算没省下任何内存」。真正的原因是 `NODE_OPTIONS=--expose-gc` **传不到
vitest 的 worker 线程**，`globalThis.gc` 是 undefined，量到的其实是「这一趟总共
分配了多少」——两侧当然相同（都渲了 4 × 12 MiB），与留下多少无关。尺子量不了
那个维度时，它会恒等成立，而恒等成立看起来就像「没有差别」。

### 这几个数字说明什么

1. **省的是 payload，不是语义。** 两侧的 `byKey` 条目数与带 manifest 的条目数
   **逐个相同**——撤销落点、版本恢复、几何权威一个都没少。这是本节唯一重要
   的一行：「budget exceeded → delete PanelRender」能省下同样的字节，代价却是
   把这一列一起清零。
2. **3 文件那一档触发的是每文件预算，不是全局预算**（36 MiB < 64 MiB）。两条
   闸各管一维：一个大文件的老档不该把别的文件的近期档挤掉。
3. **12 MiB 这个量级不是随手编的。** Session 03 之后 #181 那张图的预览 SVG 是
   1.8 MB；12 MiB 对应的是更大的数据集，或者矢量层本身就巨大、hybrid 收不动
   的那一类。普通科研图是几十到几百 KB，4 档合起来 1 MB 上下，**这套预算在
   它们身上一次都不会触发**（`预算之内的普通图一份都不丢` 那条用例钉着）。

### 还没量的

* **浏览器里的真实堆**（WebView2 / Chromium 渲染进程）。上面量的是 Node 的
  V8 堆，与浏览器同一个引擎但不是同一个进程；DOM 那一侧的开销更是另一回事
  ——Session 05 一起测。
* **驱逐之后重画一次的往返成本**。撤销回到被清掉的那一档时同步器会重排一次
  渲染；在 heavy 脚本上那是分钟级，而画面在此期间由引擎位图顶着（内嵌画布里
  没有位图可顶）。这条取舍值得在真机上量一次。

## 复杂度分析器开销（issue #181，Session 02）

日期：2026-08-29 ｜ 同一台机器、同一个 fixture ｜ 判据实现
`src/tavotto/engine/preview_complexity.py`，阈值 `engine/previewbudget.py`。

分析器进 render 热路径，所以它要回答的问题不是「快不快」，而是**「与它要省下
的那件事相比够不够便宜」**。分母因此取 `savefig(svg)`——那正是 complexity-aware
hybrid 要砍掉的那一段。

复现：

```bash
python tests/support/preview_complexity_probe.py \
    --issue181-n 470 --bench --bench-repeat 7
```

| 图 | 分析器（7 次取中位） | `savefig(svg)` | 比 |
|---|---|---|---|
| 普通科研图（两条曲线 + 图例，SVG 20 KB） | **0.0055 ms** | 11.6 ms | **1 : 2 109** |
| #181 fixture（n=470，SVG 126 MB） | **0.0165 ms** | 10 540 ms | **1 : 638 782** |

抖动（min/max）：普通图 0.0051 / 0.0144，fixture 0.0160 / 0.0406——**两张图的
分析耗时是同一个量级**，因为判据吃的是 artist 数量与 shape 元数据，不是数据量。
一块 220 900 个 cell 的网格与一块 576 个 cell 的网格，读的都是
`get_coordinates().shape` 那一个元组。

### 分析器算出来的账 vs 后端真的画出来的

| | 模型（`savefig` 之前） | 后端实测（`savefig` 之后） |
|---|---|---|
| primitive | **662 704** | 662 772 个 `<path>` + 1 个 `<image>` |
| vertex | 3 314 300 | —— |

差的 69 个是坐标轴、刻度、图例边框那些结构件——分析器**有意不数它们**（一个
是一个节点，撑不爆 DOM），所以这不是误差而是口径。落在数据层上的 99.99%
它都算到了。

逐族的精确度另有对拍看护（`tests/test_preview_complexity.py::test_model_matches_what_the_svg_backend_actually_emits`）：
同一张图带 / 不带那个 artist 各 `savefig` 一次，差分出它自己摊出来的节点数与
顶点数。**十二格里 primitive 全部逐个相等**；vertex 七格精确相等、
`poly_tail_heavy` 0.948、contour 0.916，另三格（已是位图 / 两格不可见）两侧
都是 0——那三格比的是「都为 0」，不是比值，0/0 的判据挡不住任何东西。

### 这几个数说明什么

1. **判定可以无条件地做。** 0.0055 ms 对普通图是白送的——不需要「只在大图上
   才分析」这种会自己制造分类错误的开关。
2. **它指向的节省是 10.5 秒里的绝大部分**，而不是 12 秒里的 2%（对比
   Session 01：安全闸让产物不进内存与 DOM，`canvas_draw_ms` 一分钱没省）。
   真正兑现这笔节省是 Session 03——Session 02 只产出「该 rasterize 谁」的名单。
   **兑现了**：`canvas_draw_ms` 11 118.0 → 320.0 ms，见上一节。
3. **分析器不看数据量**：n 从 24 涨到 470（数据量 383 倍）它只从 0.013 ms 涨到
   0.0165 ms。会随规模涨的实现基本都在某处遍历了 path 或复制了数组，
   `test_quadmesh_paths_are_never_built` 与那条 50 ms 的粗闸盯的就是它。

## 浏览器侧首次实测（issue #181，Session 06）

日期：2026-08-29 ｜ 出处 `tests/support/browser_dom_probe.mjs` ｜
**这是 01–04 每一节都写着「还没量」的那一项**：产物挂进真 Chromium 之后，
DOM 有多少节点、渲染进程吃多少内存、开关几次会不会涨。

### 方法（以及一个先量错了的对象）

* 挂法与 `PanelView` 一致：一次 `innerHTML` 塞进去，等两帧再读数。
* 节点数与 JS 堆取自 **Chromium 自己的** CDP `Performance.getMetrics`
  （`Nodes` / `JSHeapUsedSize`），不是我们数标签数出来的。
* 卸载后 `HeapProfiler.collectGarbage` 强制回收再读一次，量的才是
  「留下了多少」而不是「分配了多少」。

**渲染进程 RSS 第一版量错了对象**：按 `ps | grep -- '--type=renderer'` 全局
求和，得到 5.7 GB——那是这台机器上**所有** Chromium（含用户自己开着的浏览器）。
它稳定、可复现、量纲也对，唯独主语不是被测对象。正确取法是启动前快照已有的
renderer pid、启动后取差集，只认新出现的那个。见
`docs/adr/0022-complexity-aware-editor-preview.md` §9。

### 两把尺子不能互相相除

| 尺子 | #181 修复前 | hybrid 之后 |
|---|---:|---:|
| SVG 元素总数（数标签，与 before 基线同一把） | 663 533 | **818** |
| Chromium `Nodes`（浏览器自己数） | not measured | **2 887** |

同一批产物上两者差 **2.0–3.5 倍**，且比值不是常数（四种形状实测：
paths ×2.0、lines ×2.5、dense ×2.6、mesh ×3.5——越是「元素少但每个都带
包裹 `<g>`」的图，倍数越高）。**修复前那一列的
`Nodes` 永远不会有真值**——把 126 MB 挂进 DOM 就是 #181 的症状本身，量它
只会得到一次无响应。所以「663 533 → 2 887」这种写法是错的，两个数出自两把尺。

### hybrid 产物（n=470，1 838 682 字节 / 818 个元素）

| 指标 | 值 |
|---|---:|
| DOM 节点（CDP `Nodes`） | **2 887** |
| JS 堆（挂着时） | **2.47 MB** |
| 渲染进程 RSS | **107–125 MB**（空白页基线 73 MB） |
| 解析 + 插入（`parseMs`） | 70–84 ms |
| **到画出来（`renderedMs`）** | **80–92 ms** |

**两个计时数，谁都不冒充谁。** `parseMs` 只到 `innerHTML` 赋值返回；用户卡住
的是 `renderedMs`（再等两帧，布局与首次栅格化都算进去）。上一版只报前者、
却把它叫「挂载耗时」——那个数漏掉了一段真实的停顿，而漏掉的比例随规模涨：
mesh 上 +16%，40 000 条折线上 261 → 399 ms（**+53%**）。

### 生命周期：开关 5 次

| 轮次 | 挂载 nodes / heap / RSS | 卸载 + GC 后 nodes / heap / RSS |
|---|---|---|
| 1 | 2 897 / 6.25 MB / 107 MB | 6 / 0.62 MB / 102 MB |
| 2 | 2 887 / 2.47 MB / 112 MB | 6 / 0.62 MB / 107 MB |
| 3 | 2 887 / 2.47 MB / 117 MB | 6 / 0.63 MB / 112 MB |
| 4 | 2 887 / 2.47 MB / 121 MB | 6 / 0.63 MB / 116 MB |
| 5 | 2 887 / 2.47 MB / 125 MB | 6 / 0.63 MB / 119 MB |

**DOM 与 JS 堆每一轮都完全归位**（6 个节点 / 0.63 MB）。RSS 五轮共涨
17–18 MB——allocator retention，不是 0.8 / 1.4 / 2.0 / 2.6 / 3.2 GB 那种
线性增长。**不要把 Chromium 正常的 retention 叫成 Tavotto 泄漏。**

### 字节闸看不见节点数

四条复杂度预算量 primitive 数，两条字节闸量产物字节数。**没有一条量节点数**
——而渲染进程的代价按节点走。

下表每一行都由 `tests/support/large_preview_svg.py --shape <名字>` 生成、由
`tests/support/browser_dom_probe.mjs` 实测（命令见下面「复现」）。**shape 是
参数不是描述**：换一台机器重跑同一条命令得到同一张图（数据全部出自
`rng(181)`）。

| shape | 判据裁决 | `svg_bytes` | SVG 元素 | DOM 节点 | 解析 | **到画出来** | RSS |
|---|---|---:|---:|---:|---:|---:|---:|
| `mesh --n 470` | `hybrid` / `complexity_budget` | 1 838 682 | 818 | 2 887 | 70–84 ms | 80–92 ms | 107–125 MB |
| **`lines --n 40000`** | **加节点闸之前：`vector` / `normal`——无闸触发**<br>今天：`raster` / `complexity_budget` | 9 334 177 | 80 156 | **200 531** | 256–265 ms | **396–402 ms** | 317–359 MB |
| `dense --n 560` | `raster` / `svg_hard_limit` | 22 469 114 | 1 278 | 3 336 | 894–933 ms | 936–970 ms | 216–235 MB |
| `paths --n 40000 --vector`（形状对照） | 抬闸 | 25 580 012 | 40 157 | 80 537 | 532–548 ms | 636–654 ms | 348–363 MB |
| 上一行 `--copies 4`（形状对照） | 每面板都合规 | 102 320 048 | 160 628 | **渲染进程被打死** | — | — | — |

空白页基线：13 个节点 / 0.61 MB 堆 / 73–74 MB RSS。

**第二行曾经是可达的，本轮把它堵上了**：`estimated_primitives = 40 000` 在
`TOTAL_VECTOR_PRIMITIVE_BUDGET`（50 000）之内；8.90 MiB 越过了 8 MiB 软闸，
但软闸调 `escalate_plan` 时 `line` 按契约不在 `RASTERIZABLE_FAMILIES` 里，
返回 `None`；16 MiB 硬闸也没到。**四条复杂度预算加两条字节闸，一条都没拦住
它**，而它在浏览器里是 20 万个 DOM 节点、约 375 ms 的首帧、350 MB 渲染进程。
表里那一行写的是**加节点闸之前**的裁决；今天它落 `raster` /
`complexity_budget`（见下）。
40 000 次 `plot()` 是普通 matplotlib 写法。多面板画布把它乘上面板数，而
**每个 live 面板都被 pin 住、按设计永不驱逐**（Session 04 §7）。

**最后一行不是「慢」，是死**：102 MB / 16 万个元素挂进去，渲染进程直接没了
（CDP 报 `Target page, context or browser has been closed`）。那正是 issue
#181 报告的那个结局。

**字节数不是节点数的代理，两个方向都成立**：

* `dense` 22.5 MiB 只有 3 336 个节点——字节全在 path 的 `d` 属性里。这一条
  **字节闸看见了**（越过 16 MiB 硬闸 → `raster`）。
* `lines` 8.90 MiB 却有 20 万个节点——**字节闸看不见**，因为它根本没超。

贵的是**大量细小的、不可 rasterize 的 primitive**，不是大量字节。按字节推断
「密集曲线是风险」只对了一半：密集曲线确实贵，但拦住它的是字节那把尺子；
折线海便宜得多（字节上），却曾经是唯一一个没有任何一把尺子拦得住的。

### 缺口补上了：阈值锚在哪

`TOTAL_VECTOR_NODE_BUDGET = 24 000` 判「收完之后矢量层还剩多少个 SVG 元素」。
阈值不是拍的，锚在**100 ms 这条人机边界**上——下面三档是同一条命令
（`--shape lines --n <N>`）扫出来的，浏览器读数取自各自的 `--vector` 对照：

| 条线 | 模型 `estimated_nodes` | SVG 元素 | DOM 节点 | 解析 | **到画出来** | 单面板 RSS | 今天的裁决 |
|---:|---:|---:|---:|---:|---:|---:|---|
| 10 000 | 20 000 | 20 156 | 50 532 | 58–63 ms | **98–102 ms** | 142–156 MB | `vector` |
| 20 000 | 40 000 | 40 156 | 100 533 | 120–129 ms | 187–195 ms | 203–223 MB | **`raster`** |
| 40 000 | 80 000 | 80 156 | 200 534 | 235–252 ms | 363–386 ms | 317–356 MB | **`raster`** |

阈值 24 000 正好落在第一行（20 000）与第二行（40 000）之间，而**那两行的
「到画出来」正好跨过 100 ms**。用的是 `renderedMs` 不是 `parseMs`：按解析口径
第一行才 60 ms，看起来还能再放宽一倍——那正是口径错了会做出的错决定。

`dense`（560 × 2000 点）**故意留着不拦**：它只有 1 278 个元素，代价在**字节**
而不是节点，那是字节闸的辖区，节点闸看不见也不该看见。它今天由 16 MiB 硬闸
接住，落 `raster` / `svg_hard_limit`。

`Line2D` 每条摊 **2.01** 个元素（一个 `<path>` + 一个 `<g>`，对拍实测 400 条 =
400 path + 400 g），逐实例着色且几何共享的散点同样翻倍（500 个 `<use>` +
501 个 `<g>`）。**primitive 数与节点数在 mesh 上恰好相等，在这两族上差一倍**
——`primitive_count` 那条对拍证明不了节点口径，所以补了第二条。

### 回归看护落在哪儿（Session 05）

上面这些数字要一直成立，靠的是三层，各管一维：

| 层 | 在哪 | 判据 | 是不是门禁 |
|---|---|---|---|
| 结构（DOM 节点 / `<path>` 数） | `web/e2e/large-figure.spec.ts` | 落到 hybrid/raster、整页节点 < 20 000、`<path>` 比纯矢量低两个数量级 | **是**（随 `pnpm e2e` 进 `windows-exe-smoke`） |
| 可观测（这一版是哪一档） | 诊断快照 `schema_version: 2` | 每个面板报 `preview_mode` / `preview_reason` / `svg_resident` / `svg_evicted`，顶层报 `preview_memory` | 不适用 |
| 绝对内存（渲染进程） | `large_preview_svg.py` + `browser_dom_probe.mjs --browser msedge` | 渲染进程 RSS / JS 堆 / DOM 节点，5 轮 open/close | **否**——出 JSON 产物 |

**为什么内存那条不做门禁**：绝对内存在托管 runner 上会飘，按字节做一条闸只会
得到一个随机红的检查，而随机红的检查最后一定会被人忽略掉——比没有检查更坏。
结构性的那条不飘：同一台机器上节点数是确定的。

### 还没量的

* **Windows WebView2 的 renderer private bytes**：本机没有 Windows 环境，
  **not locally measured**。issue 原始报告是 6.47 GB；上面所有数字来自
  macOS 上的 headless Chromium，**不是同一个渲染引擎、不是同一个平台**，
  不能拿来宣称 §8 的内存验收项已满足。CI 接线已经就位
  （`windows-exe-smoke` 里那两条命令，`--browser msedge`），**但那一档只在
  merge_group / `full-ci` 上跑，本地无从复现**。Edge 与 WebView2 同一个
  Chromium 引擎、同一个平台，比 macOS 上的 headless Chromium 近得多，
  **但它不是 WebView2 本身**——产物里 `browserChannel` 如实写着量的是谁。
* **完整编辑器里的读数**：上面挂的是裸页面里的一份预览 SVG，量的是这一份
  payload 的 DOM 代价本身（也就是 #181 归咎的那一步）。真实画布还有工具栏、
  命中层、检查器，绝对值会更高。

## 复现

```bash
# 基线（两条控制面）
python scripts/bench_render.py --python .venv/bin/python --repeat 9

# 只测一条控制面 / 换图库 / 量预览 dpi 这个旋钮
python scripts/bench_render.py --python .venv/bin/python --plane python \
    --figures ~/papers/figures --preview-dpi 100

# 「新机器上的第一次」（含字体缓存重建，不是稳态）
python scripts/bench_render.py --python .venv/bin/python --fresh-home
```

`--json` 会把每次测量的原始数字（含被中位数吃掉的那些）落盘，方便事后做前后
对比。**这一句说的是 `scripts/bench_render.py`**——下面那个浏览器探针不认识
`--json`，传给它会当场退出（上一版会把它 `Number()` 成 `NaN`、一轮都不跑，
再输出一份空结果）。

### 浏览器侧（issue #181，Session 06）

上面「字节闸看不见节点数」那张表，每一行的两条命令：

```bash
# 1. 走真链路出一版预览 SVG（**worker 解释器**，要 matplotlib）
python tests/support/large_preview_svg.py /tmp/mesh.svg  --shape mesh  --n 470
python tests/support/large_preview_svg.py /tmp/lines.svg --shape lines --n 40000
python tests/support/large_preview_svg.py /tmp/dense.svg --shape dense --n 560
python tests/support/large_preview_svg.py /tmp/paths.svg --shape paths --n 40000 --vector

# 2. 挂进真 Chromium，量节点数 / JS 堆 / 渲染进程 RSS，开关 5 次
node tests/support/browser_dom_probe.mjs /tmp/mesh.svg --cycles 5

# 多面板那一行：同一份 payload 并排挂 4 次（渲染进程会死，探针如实记一行）
node tests/support/browser_dom_probe.mjs /tmp/paths.svg --cycles 2 --copies 4
```

第 1 步的解释器**不能用 `.venv`**：按依赖边界它刻意不装 matplotlib
（`tests/conftest.py` 头一句写着这件事），要的是 worker 那一侧的那个。
第 2 步要 `web/node_modules`（`cd web && pnpm install`）与 Playwright 的
Chromium（`pnpm exec playwright install chromium`）。

## 发布终审（Session 23，2026-09-02）：main vs 产品体验分支的交错 A/B/C

机器：Apple M4 Pro / 24 GB / macOS 26.6.2；解释器 `.venv`（Python 3.13.11）+ worker
`/opt/homebrew/opt/python@3.13`（matplotlib 3.10.8）；图库 `examples/figures`；
`scripts/bench_render.py --plane python --repeat 7`，A / B / C **交错**各跑 3 轮取中位
（不同时刻的两次跑是样本不是对照）。A = `origin/main`（`c12c229c`），B = 分支 `9d8dadc5`，
C = 分支去掉 fonttype 42 那一笔（`5d35686e`）。

| 面板 | 指标 | A main | B 分支 | C 分支-42 |
|---|---|---|---|---|
| Fig1_kinetics | 冷 wall | 452.0 | 472.9 | 470.7 |
| | 冷 script_build | 95.0 | 108.6 | 110.0 |
| | 热 wall（中位） | 31.3 | 36.2 | 36.0 |
| | 热 manifest | 17.7 | 22.4 | 22.1 |
| | 热 canvas_draw | 11.4 | 11.5 | 11.4 |
| | 导出 wall | 63.8 | **98.2** | 63.7 |
| Fig2_correlation | 热 wall / manifest | 28.0 / 17.2 | 31.2 / 20.0 | 30.9 / 19.8 |
| | 导出 wall | 55.2 | **74.9** | 54.6 |
| Fig2_yield | 热 wall / manifest | 18.9 / 10.0 | 21.0 / 12.0 | 21.2 / 12.2 |
| | 导出 wall | 20.4 | **54.6** | 20.9 |

结论（单位 ms）：

* **热渲染慢 ~15%，全部落在 manifest 步骤（+27%，约 5 ms/次）**，`canvas_draw` 持平。是 13–22
  十轮的累计代价（B ≈ C）。`manifest._glyph_scan` 每次 7 µs，不是它。记 P2（T-127）：
  **阈值**——manifest 超过 main 的 1.3× 算回归、2× 升 P1；复现：上面那条命令在两棵树上交错跑。
* **导出多出的 20–35 ms 全部来自 fonttype 42**（C 与 A 持平）：TrueType 子集化的固定代价，换来
  完整的 PDF 文本层与 Type 0 嵌入（T-122）。微基准：单张简单图 `savefig(pdf)` 10 → 28 ms，
  字节 12.5 KB → 9.9 KB。
* 冷启动 +4%（script_build +14%，绝对 13 ms）：worker 端 import 面变大，同一族。

### 文档层（`scripts/bench_document.py`，新增）

| 对象数 | 字节 | validate | write_json | read | revision | autosave PUT | autosave GET | 版本追加（已满 120） |
|---|---|---|---|---|---|---|---|---|
| 100 | 23 KB | 0.0 | 0.29 | 0.15 | 0.03 | 0.74 | 0.10 | 9.3 |
| 1 000 | 230 KB | 0.0 | 1.4 | 1.3 | 0.1 | 4.25 | 0.17 | 102.5 |
| 5 000 | 1.16 MB | 0.0 | 7.3 | 7.2 | 0.39 | 20.8 | 0.47 | **547** |

自动保存本身是线性的（1 MB 文档 21 ms 往返）。**版本时间线每条塞整份文档**：上限是条数（120）
不是字节，1 MB 的文档塞满后单文件约 140 MB，每次追加要「读 → 追加 → 裁 → 整写」547 ms。
记 P2（issue #221）；阈值：1 000 对象的追加超过 250 ms 升 P1。

#### 加了字节上限之后（2026-09-03，issue #221）

`VERSION_KEEP_BYTES = 24 MB` 与条数上限并存，谁先咬到算谁的。**交错 A/B**（同一进程里
A = 上限形同不存在 / B = 24 MB，逐次轮流跑，取中位），所以绝对值只在同一次跑内部可比。

**两次跑的 load average 都记下来**（16:52 那次 ≈ 10，十几个 agent 并行；17:55 复核那次 ≈ 3）
——不记的话，下一个人看到 2.81 与 2.88 对不上，会去查一个不存在的回归。第一次跑
（load ≈ 10）：

| 对象数 | 字节 | A 追加 | A 文件 / 条数 | B 追加 | B 文件 / 条数 | A/B |
|---|---|---|---|---|---|---|
| 100 | 22 KB | 10.4 ms | 1.4 MB / 61 | 10.6 ms | 1.4 MB / 61 | 0.99× |
| 1 000 | 225 KB | 112.9 ms | 14.1 MB / 61 | 112.2 ms | 14.1 MB / 61 | 1.01× |
| 5 000 | 1.14 MB | 641.1 ms | 70.9 MB / 61 | **223.0 ms** | 24.4 MB / 21 | **2.88×** |

复核重跑（**load average ≈ 3**，独立脚本名，只走 stdout 不落共用文件）：
5 000 对象 614.8 → 218.4 ms（**2.81×**），文件 70.9 → 24.4 MB、61 → 21 条。
比值 2.81 vs 2.88 的差别在负载，不在实现；两臂在同一次跑里始终交错。

前两行的 1.00× 是**对照而不是失败**：文件没到 24 MB，上限本来就不该咬——两臂在这里逐字
相同，正好说明第三行那 2.88× 不是噪声。代价写明白：1.14 MB 的文档从 61 条检查点减到 21 条
（换来单次追加与整条读路径都只跟 24 MB 有关，与文档大小无关）。1 000 对象仍是 112 ms，
**这一档本来就在 250 ms 阈值之下，本次改动对它没有影响**。

（表里只到 61 条而不是 120：自动检查点内容相同会去重，bench 每次塞的是同一份文档。）

### watcher 空闲（真进程，`examples/figures`，渲染一次后）

6 个 5 秒采样：app + worker 合计 CPU **0.0–0.1%**，RSS 147 MB，主进程 3 线程 / 56 fd；
`touch` 三个脚本后三次采样 CPU 仍 0.0%（批次合并成一次刷新，日志 3 行）；`kill` 后无孤儿子进程。

## issue #220（2026-09-03）：manifest 回归的根因与修复后的三臂交错

机器同上（Apple M4 Pro / macOS 26.6.2），解释器 `.venv`（Python 3.13.11）+ worker
`/opt/homebrew/opt/python@3.13`（matplotlib 3.10.8）；命令与「发布终审」那节**逐字相同**
（`scripts/bench_render.py --python .venv/bin/python --plane python --repeat 7`），
A / M / D **交错**跑 2 轮取中位。本机同时有别的进程在跑，**load average 5.0–7.2**——
绝对值不与「发布终审」那节可比，同一次交错跑内部可比。

A = `c12c229c`（回归前）、M = `d7c36a21`（当时的 main，含 #228 与 #258）、D = 本次修复。

| 面板 | 指标 | A 回归前 | M main | D 修复后 |
|---|---|---|---|---|
| Fig1_kinetics | 热 manifest | 19.2 | 22.1 | **12.3** |
| | 热 wall | 33.0 | 36.2 | 26.9 |
| | 热 canvas_draw | 11.4 | 11.4 | 11.6 |
| Fig2_correlation | 热 manifest / wall | 17.2 / 27.9 | 19.4 / 30.5 | **11.7** / 23.0 |
| Fig2_yield | 热 manifest / wall | 10.8 / 19.5 | 11.8 / 20.9 | **7.5** / 16.6 |

倍率（manifest，对 A）：main **1.15 / 1.13 / 1.10**（阈值 1.3× 未越线，与 issue 记的 1.27
同向、幅度小一些——那次的机器更闲）；修复后 **0.64 / 0.68 / 0.70**，比回归前还快三成。

**#258 没有让它变大**：微基准（只量 `build_manifest`，5 轮交错）上 `98a866ca`（#228 落地）
21.94、`d7c36a21`（再加 #258）21.82，差值在噪声内。回归整段来自 #228。

**根因不在 ADR 0034/0035 的模型里**，在调用次数上：`TickLabel.live()` 与
`drawn_tick_label_entries()` 都调 `ax.get_[xyz]ticklabels()`，matplotlib 每次都要重跑一遍
`Axis._update_ticks()`（locator + formatter + 视区取舍，`Fig1_kinetics` 上单次约 0.4 ms）。
`build_manifest` 对**每个**刻度伪元素问三次：`_fields_for` 的 text 字段、几何分支、以及
#228 新加的缺字形扫描（`live_text = artist.live()`）——第三次正是这次回归。cProfile 上
`get_ticklabels` 的 cumtime 0.744 → 0.949 s / 40 次 build，`_update_ticks` 调用数
2760 → 3280，与 wall 的差值同量级。

修法是 `overrides.ticklabel_memo()`：一次 `build_manifest` 之内同一条轴只算一次。它顺带
把回归**之前**就存在的两次重复也去掉了，所以 D 比 A 还快。看护
`tests/test_manifest_ticklabel_cost.py`（判的是 `_update_ticks` 的**调用次数与刻度条数无关**，
不是 wall time——性能数字写进用例就是偶发红）。

## RenderCore 候选后端：真实 PDF 上的基线与 P0（ADR 0077）

日期：2026-09-23 ｜ 机器：Apple M4 Pro（12 核）/ macOS 26 / Python 3.13.11 / pikepdf 10.13.0.post1（qpdf 12.3.2）/ pypdfium2 5.13.0 /
PyMuPDF 1.28.2 ｜ 复现：`<rc-venv>/bin/python scripts/dev/bench_rendercore.py --src <装着 PDF 的目录> --tree main=<main 的 src> --tree new=<分支的 src>`

输入是作者本机的 18 份真实 PDF（matplotlib 子图、CAD 施工图 85 种字体、OCR 扫描件、2551×3401 pt 海报、中英文论文、
/Rotate 90 + CropBox 的导出图），**不入库**；脚本对任意目录都能跑。每棵树每轮一个全新进程、ABBA 交错、各项取中位数。
方法上的两条教训：两棵树要在进程里核对 `tavotto.__file__`（zsh 不拆词的 `for t in $o` 让两轮都跑在同一棵树上，
数字「很漂亮」）；合规的 before / after 是**交错**的两组样本，不是先后两次。

### 基线：默认后端 vs 候选后端（契约层函数，6 轮 ABBA）

| 场景 | PyMuPDF | RenderCore（main a9aa23a0） |
|---|---|---|
| 六子图拼版 → PDF | 135 ms | 58 ms |
| 8 格旋转 / 翻转 / 半透明 → PDF + PNG300 | 249 ms | 149 ms |
| 16 张 1600 px 预览、16 线程并发 | 554 ms | 182 ms |
| **尺寸探测 × 13** | **4.3 ms** | **126 ms** |
| **海报（29 张内嵌图）→ PDF + PNG300** | **323 ms** | **436 ms** |
| 冷启动到第一次导出完成 | 349 ms | 405 ms |

加粗的两行是候选后端**更慢**的地方，根因与修法见 ADR 0077。

### P0 之后（main a9aa23a0 vs P0，4 轮 ABBA）

| 场景 | main | P0 |
|---|---|---|
| 素材库扫描 13 个 PDF（首次） | 155 ms | 14.7 ms |
| 同上（之后每次，`/api/panels` 的常态） | 133 ms | 0.25 ms |
| 海报画布 → PDF | 132 ms | 35 ms |
| 海报画布 → PDF + PNG300 | 446 ms | 350 ms |
| figure7 画布 → PDF | 89 ms | 14.6 ms |
| 预览缓存命中（40 MB 源） | 27 ms | 0.03 ms |
| 启动 0.5 s 后第一次导出 | 240 ms | 134 ms |

### 这几个数字**不**是什么

* 不是 HTTP 端到端：量的是契约层函数（`pdfbackend.*`），不含 Flask 与前端。
* 首次扫描（14.7 ms / 13 个）仍比 PyMuPDF（4.3 ms）慢：PDFium 没有读 `/UserUnit` 的公开接口，每份仍要 pikepdf 打开一次
  （~0.4 ms）；常态（复用）远快于它，而 `/api/panels` 绝大多数时候是常态。
* 海报 PDF + PNG300 剩下的差距在 PNG 编码（单线程 zlib）——那是 P1 的事，不在这张表里。

### P1 之后（main / P0 / P1，每项 18 次独立进程交错，中位数；峰值 = 父进程 + render child）

| 场景 | main | P0 | P1 | 峰值 MB main → P1 |
|---|---|---|---|---|
| A4 整页 → PNG600 + TIFF600 | 775 ms | 777 ms | 199 ms | 624 → 334 |
| CAD 画布 → PNG600 | 243 ms | 220 ms | 96 ms | 345 → 213 |
| figure7 → PNG600 | 217 ms | 139 ms | 90 ms | 224 → 172 |
| 扫描件原图 → TIFF300 | 176 ms | 172 ms | 85 ms | 224 → 234 |
| CAD 原图 → PNG300 | 307 ms | 300 ms | 110 ms | 465 → 243 |
| 海报 → PDF + PNG300 | 438 ms | 349 ms | 315 ms | 209 → 193 |

同批源上旧后端：海报 → PDF + PNG300 323 ms、扫描件原图 → TIFF300 154 ms、A4 600 ppi 单进程峰值 257 MB。前两项 P1 已更快；
第三项仍高（像素在 child 与父进程各一份，进程边界的代价），超预算的大图交给 P2。测法的教训：macOS 自带的 bash 3.2 没有关联数组，
`${T[$t]}` 展开成空串、`startswith("")` 恒真——三棵树全跑成了 main，数字「一模一样」。守卫要先拒绝空的期望路径。

### P2：超出单张预算的大尺寸（旧后端 / main / P2，每项 2 轮交错）

| 导出 | 旧后端（PyMuPDF） | main（RenderCore） | P2 |
|---|---|---|---|
| A4 论文页 @ 1200 ppi → PNG（139 M 像素） | 1844 ms，峰值 857 MB | 拒绝（`pixel_budget_exceeded`） | 653 ms，173 + 88 MB |
| A3 CAD @ 600 ppi → PNG + TIFF（70 M） | 1466 ms，459 MB | 拒绝 | 691 ms，159 + 89 MB |
| A3 海报 @ 1200 ppi → PNG（278 M） | 5199 ms，1622 MB | 拒绝 | 2325 ms，166 + 149 MB |

条带的内存只和一带（16 M 像素）一样大，与页面尺寸无关。PNG 体积比旧后端大（CAD 1.4 → 2.3 MB）：RenderCore 的 PNG 从 U07 起不做
行滤波，旧后端做——不是 P2 的差异，另立题目。

## 快速编辑与渲染恢复（2026-12-15）

### 测量边界

起点为 `102e298b5`。并行的画布导出修复 #2946 进入主线后，在 `62f1c0499` 重测作为对照。
下表 P50 / P95 / P99 取排序后第 `ceil(N × p)` 个观测，单位 ms。每个操作系统、控制面、冷热状态独立统计。
HTTP 数据从提交预览请求到读完响应，涵盖排队和往返。它只能给输入到屏幕显示正确图形的耗时提供下界。
下列样本都来自源码运行。打包程序、物理输入、用户项目分布和长期稳定性需单独验收。

### macOS 27.2，Apple M4 Pro，12 核，24 GiB，Python 3.13.13，Matplotlib 3.11.2

共享机器上用相同的 `examples/figures` 副本执行
`python scripts/bench_render.py --python .venv/bin/python --repeat 60 --plane both --json /tmp/render.json`。
每次运行前安装字体并构建 release workerd。每个格子为 Fig1_kinetics 双曲线、改标题字号的 60 次热请求。
冷请求每组 1 次，不能估计冷 P95。机器负载在各轮间有变化。

| 版本 | Python 池 | workerd |
| --- | --- | --- |
| 起点 | 186 / 277 / 628 | 193 / 283 / 414 |
| #2946 | 245 / 434 / 563 | 202 / 284 / 363 |
| `c05f84c2b`，局部复用字体查找结果 | 174 / 322 / 532 | 184 / 309 / 382 |

第一轮优化后，Python 池和 workerd 的 HTTP P95 均超过 300 ms。两者变化方向不同，尚不能据此推断桌面提速。

### Windows Server 2025，4 vCPU，8 GiB，Python 池

用 `python scripts/winlab/winlab.py test render-bench --mode all --ref <sha>`。每组轮换 20 轮，
只对热样本算分位数，单独保留冷样本与 LRU 淘汰计数。轮换包含不同脚本，不能当作单一双曲线的上屏耗时。

| 版本和运行 ID | 2 脚本，40 次 | 3 脚本，60 次 | 4 脚本，80 次 | 6 脚本，120 次 | 6 脚本冷 / 淘汰 | 另测冷启动 5 次 |
| --- | --- | --- | --- | --- | --- | --- |
| 起点 `065704Z-3d1597` | 301 / 350 / 418 | 285 / 337 / 397 | 278 / 323 / 356 | 271 / 349 / 371 | 10 / 9 | 5619 / 5756 / 5756 |
| #2946 `072429Z-d8e284` | 301 / 343 / 353 | 276 / 349 / 357 | 275 / 356 / 384 | 267 / 357 / 370 | 10 / 9 | 5616 / 5791 / 5791 |
| `c05f84c2b` · `073554Z-a3da76` | 257 / 289 / 299 | 238 / 280 / 291 | 236 / 288 / 318 | 230 / 274 / 307 | 12 / 11 | 5622 / 5725 / 5725 |
| `c2d2f36a9` · `090149Z-f104d2` | 257 / 298 / 345 | 249 / 290 / 328 | 236 / 287 / 362 | 229 / 285 / 307 | 12 / 11 | 5431 / 5686 / 5686 |

以上 ID 前缀为 `20261215T`。第一轮热请求变快，6 脚本多了 2 次淘汰。冷启动样本少且明显超出 3 秒，需单列。

### 固定数据图表的故障注入

在 macOS 运行下列命令。只执行仓库的固定图表任务。每次先运行干净首绘，再由独立子进程在绘制期间退出，
或令一次启动返回 EAGAIN。核对原始输入、每条线的每个 SVG 顶点、编辑后的属性及恢复前后完整回复。
JSONL 保留各次种子、注入位置、计数、摘要和计时，JSON 保留环境、分位数与失败原因。对照版本没有自动恢复，两个故障各 0/3。
下表为 `ca97a8aa3` 的结果。每类复用相同的 300 个种子，不能相加成 900 个独立项目。

```sh
cargo build --release --locked --manifest-path workerd/Cargo.toml
for pair in python-draw workerd-draw python-spawn; do
  .venv/bin/python scripts/ci/render_reliability.py \
    --plane "${pair%-*}" --fault "${pair#*-}" --trials 300 --seed 20261215 \
    --json "/tmp/$pair.json" || exit 1
done
```

| 控制面与故障 | 首绘正确 | 注入后正确 | 死亡检出 P95 | 检出至发起恢复 P95 | 故障至冷恢复 P50 / P95 / P99 |
| --- | --- | --- | --- | --- | --- |
| Python 绘制中断 | 300/300 | 300/300 | 10.75 | 0.12 | 2102 / 4042 / 5691 |
| workerd 绘制中断 | 300/300 | 300/300 | 31.60 | 0.06 | 1883 / 3021 / 3528 |
| Python 临时启动失败 | 300/300 | 300/300 | 同步返回 | 2.80 | 2413 / 4515 / 6170 |

绘制中断分别在绘制开始、第一条线结束、绘制结束触发 111、99、90 次。恢复包含新建进程，无热备。
300 次全成功仅在独立同分布假设下给出约 99.006% 的单侧 95% 下界。这组不同数据共享实现和环境，
不能据此外推到全部脚本、全部故障或真实用户首绘成功率。

### 自动检查

PR 的 pytest 和 Vitest 覆盖调度、撤销、取消、关闭、无效输出、重试边界和度量反例。
PR 在临时 Runner 上检验双曲线图。受信实验室的 `_lab-qualification.yml` 另执行上述故障试验和下列性能检查。

```sh
python scripts/ci/benchmark.py --mode release --check-render-budget --check-render-matrix --check-cold-start --repeat 60
```

| 固定语料 | 改动 | HTTP P95 上限 |
| --- | --- | ---: |
| `examples/figures/fig1_kinetics.py` | 标题字号，保留两条曲线 | 300 ms |
| `tests/support/decay_series.py` | 标题字号，保留六条衰减曲线 | 800 ms |
| `tests/fixtures/figurebench/multi_panel/figure.py` | 左上标题字号，保留四个子图各自的曲线 | 1,500 ms |

后两例在临时目录生成 PDF 后打开，生成耗时不计入热请求。`--inline-svg` 请求与桌面相同的响应。要求完整样本、
清单中新字号与 SVG 字形缩放一致、字形引用可解析、每条曲线的路径与首绘逐一相同、导出成功。每图独立计算
P50、P95、P99，任一图超预算或相对基线退化超过 25% 都会失败，且不更新基线。原始顺序与核对计数见
`benchmark.json` 的 `render_samples` 和 `matrix_evidence`。此处看的是同图热编辑的一致性，独立的科学正确性
由 CompatBench 等验证。早期 HTTP 对照组采用渲染后另取 SVG 的协议，单独记录。资格检查通过仍需补齐桌面端到端、
长稳及支持矩阵的独立证据。

### 服务冷启动与桌面反馈（2026-12-15 UTC）

`--check-cold-start` 每次新启服务和 Python 渲染进程。固定 `scripts/winlab/fixtures/renderbench/fig1_line.py`，
计时从启动到收到含 SVG 的首个完整响应，包含列图时间。逐次扣除回包的脚本执行时间，再求分位数。
依赖和字体已装好，沿用现有缓存。这一段不含 WebView、应用窗口及物理显示。单独进程跑原生 Matplotlib 参考，
核对标题、双曲线形状和每个数据点的指纹、规范化 SVG。任一失败、缺样本或缺可靠计时均失败。

2026-12-20 修订。此原稿由 `savefig("fig1_line.pdf")` 定义。单独用 SVG 后端重新测字会让标题、
刻度和图例相对 PDF 移动，不能作为这张图的定位真值。参考进程记录原生 PDF 绘制实测的文字宽高、
下伸和基线，按字符串、字体属性和数学模式取出度量，交给原生 SVG 后端。画两次的文字、字体、
角度和基线必须一一相符，单位换算后的基线误差只容许 1e-9 磅。缺少度量立即失败。没有导入产品渲染器。
`tests/test_render_reliability.py` 另用 PDFium 从生成的 PDF 读取标题、轴名、两项图例的字形原点，
按单精度坐标核对 SVG 的平移。预览和参考 SVG 的整图摘要仍须完全相等，预算及计时边界保持不变。

PR 做一次正确性检查，固定机每版本至少 60 次并要求 P95 ≤ 3000 ms。
`benchmark.json` 的 `cold_evidence` 保留各次尝试、失败位置、语料哈希和解释器选择方式，
`cold_budget` 给出各阶段的分位数。

本地对照采用同一版测量脚本，自动选择解释器。A 为主线，B 为本分支。按 ABBABAAB 交错，每组 15 次。
macOS 为上面的 M4 Pro，Linux 为 arm64 隔离容器，2 核配额、4 GiB、Python 3.13.15。

| 观测范围 | 版本 | 样本数 | P50 / P95 / P99，ms |
| --- | --- | ---: | ---: |
| macOS 启动至首图响应扣脚本 | `62f1c0499` | 60 | 2678.9 / 3618.4 / 4358.2 |
| macOS 启动至首图响应扣脚本 | `870ffcc55` | 60 | 2037.2 / 3086.8 / 4078.5 |
| Linux 启动至首图响应扣脚本 | `62f1c0499` | 60 | 1289.8 / 1851.3 / 2218.0 |
| Linux 启动至首图响应扣脚本 | `870ffcc55` | 60 | 1226.1 / 1762.7 / 1878.0 |

两平台的正确性检查各 120/120。macOS 的 P95 仍超预算，Linux 只代表该容器的服务端场景。

Windows Lab 在同一台 Server 2025 上用 `python scripts/winlab/winlab.py test render-bench --mode cold`。
两轮顺序分别为 ABBA 和 BAAB。每组 3 次调用，每次 5 个新进程，保留切换版本后首次建立字节码缓存的样本。
此处 HTTP 包含脚本。启动加 HTTP 将同一次的两段相加，不含中间列图等步骤，不能与上表直接比较。

| 观测范围 | 版本 | 样本数 | P50 / P95 / P99，ms |
| --- | --- | ---: | ---: |
| 首图 HTTP | `41afb3ead` | 60 | 5735.5 / 6077.7 / 16757.3 |
| 服务启动加首图 HTTP | `41afb3ead` | 60 | 7734.2 / 11530.1 / 19008.3 |
| 脚本执行 | `41afb3ead` | 60 | 134.6 / 162.3 / 177.0 |
| 首图 HTTP | `c7ffb05fa` | 60 | 4685.0 / 4875.8 / 5266.6 |
| 服务启动加首图 HTTP | `c7ffb05fa` | 60 | 6577.5 / 7309.9 / 13742.8 |
| 脚本执行 | `c7ffb05fa` | 60 | 136.2 / 173.8 / 203.5 |

Windows Lab 冷启动仍超预算。另在托管 Windows 上安装打包版，由真实回车确认字号。
以 WebView2 中第一次实际几何变化、正确字形和两条曲线都就绪、再等两个动画帧分别计时。
这是 DOM 几何证据，仍须另测实际上屏。两次运行的机器负载不同，不能把整次耗时差归因于一处修改。

| 观测范围 | 版本 | 样本数 | P50 / P95 / P99，ms |
| --- | --- | ---: | ---: |
| [首次几何变化](https://github.com/Tavotto/Tavotto/actions/runs/49575025939) | `7c9a24e5c` | 60 | 339.9 / 359.5 / 398.6 |
| [正确 SVG](https://github.com/Tavotto/Tavotto/actions/runs/49575025939) | `7c9a24e5c` | 60 | 340.0 / 364.7 / 496.9 |
| [再两帧](https://github.com/Tavotto/Tavotto/actions/runs/49575025939) | `7c9a24e5c` | 60 | 342.3 / 366.8 / 498.7 |
| [首次几何变化](https://github.com/Tavotto/Tavotto/actions/runs/49586164965) | `9290efbcb` | 60 | 18.4 / 22.2 / 28.6 |
| [正确 SVG](https://github.com/Tavotto/Tavotto/actions/runs/49586164965) | `9290efbcb` | 60 | 241.6 / 270.8 / 282.4 |
| [再两帧](https://github.com/Tavotto/Tavotto/actions/runs/49586164965) | `9290efbcb` | 60 | 243.4 / 272.7 / 284.4 |
| [首次几何变化](https://github.com/Tavotto/Tavotto/actions/runs/49605667297) | `47f239788` | 60 | 25.4 / 30.9 / 43.4 |
| [正确 SVG](https://github.com/Tavotto/Tavotto/actions/runs/49605667297) | `47f239788` | 60 | 355.1 / 379.7 / 479.3 |
| [再两帧](https://github.com/Tavotto/Tavotto/actions/runs/49605667297) | `47f239788` | 60 | 357.8 / 382.5 / 481.8 |

`47f239788` 安装测试完成且 60 轮均稳定，热图 P95 仍超过 300 ms。按键到请求开始、响应结束分别为 4.0、347.4 ms（各自 P95）。不能从一次较快的运行推断已经稳定达标。

前一版安装测试未记录系统动画设置。另用本地 Chromium 明确开启减弱动态效果复现，第一次 DOM 变更后预览的字号还未变。限定画布内关闭过渡后，第一次变更已能量到宽度改变。
固定位置标题以外的几何、拖动和屏幕反馈仍需分别验收。

### 机理图标注排版的文档写回次数（2026-12-26，ADR 0163）

在 Linux 上用 Vitest 4.1.12 和 jsdom 运行两版的 `LayerObjects` 与 `TextView`。
固定排版读数与历史时钟，保留实际的文档存储与撤销机制。先装入对象，再用
`useDocumentStore.subscribe` 数前后 `doc` 引用变化的次数。整组调整字号时只数
提交后的排版修正。此处不测墙钟时间、字体下载或导出耗时。

| 一轮布局内的读数 | 主干 `f7ff661` | 本次 | 核对 |
| --- | ---: | ---: | --- |
| 48 个标签首次显示，16 px 高的旧框量得 23 px | 48 | 1 | 无撤销记录 |
| 32 个贴字标签放大一半，同时改宽和高 | 64 | 1 | 一次撤销还原全部原框 |
| 96 个标签收到一轮字体更新，其中 76 个变高 | 76 | 1 | 其余 20 个保留原对象 |
| 同一批标签尺寸不变 | 0 | 0 | 文档引用不变 |
| 96 个 10.5 pt 标签，原框高已是 17.5 px | 96 | 0 | 旧读数舍入到 18 px |

横排标签交替旋转 90° 和 −25°，轮换左、中、右对齐。以框上边对齐点在纸面上的
坐标检查偏移。分数像素组原先最大的偏移是 0.094 mm，本次在 0.00001 mm 内。
初始量取用 CSS 的边框盒，字体更新由同一轮 ResizeObserver 交付。一次里既有
应并入撤销的对象，又有无关对象时，故意分两笔，以免撤销时带走旁边的尺寸修正。

回归用例在 `web` 目录执行 `pnpm test src/canvas/textReflow.test.tsx src/canvas/textMeasurement.test.tsx`。
前者按文档变更次数和实际撤销结果断言，后者分别核对单个标签的毫米尺寸和页面坐标。
实际排版另由 `pnpm exec playwright test --project=chromium label-follows-text.spec.ts` 核对。

### Windows 安装版首开

`nightly.yml` 的 Windows 无 Python 档每晚新增一次真窗口首开。手动派发时选 `cold_opens`
可在同一台机器上再测 60 次。常规套件和追加用例单独核对，全部要求实际执行且成功。
原始产物 `nightly-cold-open-<run>-<attempt>` 内的 `cold-open-1-00.json` 为单次冒烟。
另取 `cold-open-60-*.json`，按 `ordinal` 核对没有漏样和重复，逐项保留失败和所处阶段。
在成功样本上对 `observed_ms` 排序取第 ⌈n×p⌉ 项，单次冒烟不参与分位数。

每次使用临时数据和配置目录，先用另一份无脚本项目完成测试夹具要求的存储清理和重载，关窗并确认已跟踪的子进程退出。
计时从第二次创建真实桌面进程之前开始，直接打开 `Fig1_kinetics`。记录首次观察到窗口、驱动就绪、
可编辑 SVG 就绪和驱动回报的时间，逐张检查标题字形引用、两条不同曲线、渲染响应和落盘，再关窗核对退出。
`observed_ms` 扣去网页端已经观察到结果到轮询取数之间的时间，包含脚本、驱动和回传开销。
`readyOnAttach` 为真时，首次测量已能看到图，只能给出上界。此处是新进程、系统缓存可复用，
没有清空操作系统或 WebView2 的缓存，也不能从 DOM 推断物理屏幕已经显示。
不与扣除脚本的 HTTP 预算混算，不以托管机器单次延迟作硬性结论。

### 竞争与恢复的反证

- 在同一文件首图未返回时触发 Type 3 原件的后台试画。先后次序由屏障控制，核对请求峰值、执行证据开关、最终标题和曲线是否存在。
  [旧版 CI](https://github.com/Tavotto/Tavotto/actions/runs/49605145895) 中，先有首图，再有缺字试画和同版重画。第三次请求在首图请求发出后 3104 至 3424 ms 执行，3185 ms 的右键丢失。
  测试扣住第二个响应，立即右键选择同类，再放回响应。要求逐帧存在唯一可命中的坐标轴、两次完整请求串行、没有第三次请求、自动保存含重画记号。
  位移测量在同一浏览器任务中找唯一节点并读矩形，拒绝零尺寸。跨任务持有的旧节点在 SVG 切换后会报零位置。
  `web/src/store/pdfRedrawOnEditEntry.test.ts` 还覆盖反向次序、缺字、坏图、缺几何、超时、关图、项目切换和校正期间的编辑。
  `web/src/store/renderSchedulerVariants.test.ts` 在第一次发布绘制状态时同步请求另一副本，旧版副本抢先抵达。
- 在渲染、写盘都未结束时退出。恢复本机副本，再在对应版本写成前退出一次。旧版第二次已无副本可恢复。
  `web/src/store/slowSnapshotSave.test.ts` 检查写盘回执与内容身份，`web/e2e/fake-realtime.spec.ts` 关页后重开核对主版本与本机编辑。
  这两个用例不能覆盖所有系统级崩溃或断电。
- 前端验证在 `web/` 运行 `pnpm test src/store/pdfRedrawOnEditEntry.test.ts src/store/renderSchedulerVariants.test.ts src/store/slowSnapshotSave.test.ts`
  和 `pnpm exec playwright test e2e/fake-realtime.spec.ts --project=chromium --workers=1`。

### 首开和真实窗口的阶段结果（2026-12-15 22:32 UTC）

同一行给出毫秒的 P50 / P95 / P99。首开用每次耗时减同一次首次渲染的 `script_exec_ms` 后再排序。
失败保留在分母，不用重跑成功或追加热请求代替。进程冷启允许操作系统缓存命中。

| 提交与范围 | 成功 / 尝试 | 含脚本 | 扣除脚本执行 |
|---|---:|---:|---:|
| `0e1cf39d1` 打包服务和 Chromium 151，首次就绪 | 300/300 | 2455.83 / 2870.64 / 3692.33 | 2416.79 / 2826.09 / 3651.31 |
| `b3fc4b49c` Windows 安装版，首次就绪 | 59/60 | 3820.08 / 4458.50 / 4518.16 | 3750.92 / 4382.00 / 4438.15 |

- Mac 在上述 M4 Pro 环境每轮创建数据目录、Matplotlib 缓存和浏览器，固定双曲线。
  校验第一次生成的数据与 SVG、浏览器就绪结果和最终画面。扣脚本后 293 次在 3 s 内，
  到最终稳定图的 P95 为 2918.86 ms。这组没有 Tauri 窗口，不能据此通过 Mac 桌面上屏门槛。
- [安装版运行 49654137932](https://github.com/Tavotto/Tavotto/actions/runs/49654137932) 使用 Windows Server 2025 和 WebView2。
  0/60 在 3 s 内。成功样本从创建进程到发出渲染请求 P95 为 2111.00 ms，首次请求到可编辑图扣脚本为 2286.18 ms。
  各阶段分位数不能相加。第 14 次停在主页，整组成功率 98.33%，未达到 99%。
  同一安装版连续 60 次调整标题，Enter 到可见预览为 18.00 / 21.40 / 28.40 ms，到精确图为
  188.60 / 204.20 / 254.00 ms，额外等待帧后 P95 为 206.50 ms。保存重开核对 14 pt 字号、字形和两条曲线。
- 受控复现另行记录。后端已打开目标项目，只让最近项目列表断连或返回 503，会使旧版停在首页。
  `1ac3a80d3` 让已确认的项目直接进入工作台，仍要先关上文档恢复门。
  两种注入均能继续进入原项目，真实的 409 `no_project` 仍回到选择器。
  见 `web/src/store/projectStore.startupRetry.test.ts`。安装版的失败当时缺少请求状态，无法确认同因。
  `31c1b844a` 给后续失败样本加了请求阶段、状态和回环服务的只读核对，取证不会重新打开项目。
- 手动派发 `cold_opens` 还采 60 次面板选择与拖动，每轮检查可见轮廓、位移和撤销。
  `nightly-panel-drag-<run>-<attempt>` 保留输入、帧间隔及 Long Task 样本。拖动首反馈从第一次移动算起，
  选择从按下算起。帧间隔不能替代单次主线程阻塞，WebView 观察点也不能给出显示器上屏时刻。

### 2026-12-16 首开与安装版复核

Windows Server 2025，NSIS 安装、内置运行时、WebView2，仍按上节的 `cold_opens` 流程。
每次从启动进程算到 WebView 中的标题与两条不同曲线就绪。每行 60 个独立进程，全部打开正确，
扣脚本后进入 3 s 的均为 0 次。单位 ms，分位数按 P50 / P95 / P99 排列。两轮托管机器不同，
无法由前后差值判定因果。先逐次扣脚本，再求分位。各段的分位数不能直接相加。

| 提交与运行 | 含脚本 | 扣除脚本 | 发请求前 P95 | 从请求到可编辑扣脚本 P95 |
| --- | ---: | ---: | ---: | ---: |
| [f9d63ae55](https://github.com/Tavotto/Tavotto/actions/runs/49665332343) | 4723.99 / 4926.93 / 5058.30 | 4640.27 / 4826.29 / 4905.78 | 2272.85 | 2588.82 |
| [dd3ce53f5](https://github.com/Tavotto/Tavotto/actions/runs/49682126106) | 5235.88 / 5320.91 / 5743.91 | 5121.72 / 5192.04 / 5632.07 | 3025.06 | 2244.36 |

- 预加载接手 60/60，握手 P95 从 908.4 降到 46.2 ms。首开整体仍超预算。
  60 次零失败在独立同分布假设下给出的单侧 95% 成功率下限是 95.13%，不能证实 99%。
- dd3ce53f5 标题编辑 60 次，首次反馈 22.50 / 26.70 / 33.80 ms，精确图 309.80 / 341.80 / 380.50 ms，
  后者超过 300 ms。保存重开核对面板、14 pt、字形和两条曲线通过。选择和拖动各 60 次，
  选择 P95 15.6 ms，首个可见反馈（均为吸附线）17.3 ms，位移 56.3 ms。
  实际帧回调间隔 P95 / P99 为 23.3 / 25.3 ms，P95 超过 20 ms。
- 上表和下列 Mac 试验均采用当时的计时。旧 `script_exec_ms` 含应用的脚本退出清理，
  扣除后偏乐观。`b63ac4904` 起只扣导入与执行入口本身，保留总等待和各阶段。
  见 [ADR 0003](adr/0003-worker-protocol-v1.md)。
  `tests/support/installed_render.py` 按同一提交和平台校验序号，生成 `cold-open-summary-60.json`。
  `complete` 仅统计被测流程完成，失败序号仍计入分母。`ready_on_attach` 标出观察器接入时已就绪的上界样本。
  `unconfirmed_first_response` 列出多次响应或 HTTP 状态不明等无法配对的样本，保留总等待，不用于请求分解。
  单次冒烟另记，不能替代系列。清理失败或漏跑仍由原测试及 JUnit 核对挡住。

#### Mac 单图启动对照

M4 Pro，24 GB，macOS 27.2，打包服务与 Chromium 151。每次新启浏览器、服务、数据目录和字体缓存，
系统文件缓存可复用。用 `scripts/winlab/fixtures/renderbench/fig1_line.py` 双曲线，
本地 `Tavotto --no-browser --port <空闲端口> --figures <语料副本> --open-stem fig1_line`，
经正常登录和可见画布核对。没有原生窗口开销，主机有并发负载。两组分开求分位。

| 方案 | 含脚本 | 扣除脚本 | 扣脚本后 ≤3 s |
| --- | ---: | ---: | ---: |
| f9d63ae55 | 3605.58 / 4543.48 / 4978.37 | 3565.51 / 4484.55 / 4906.62 | 5/60 |
| dd3ce53f5 | 2923.87 / 3619.53 / 4073.39 | 2863.75 / 3537.19 / 3989.21 | 40/60 |
| dd3ce53f5 | 2541.36 / 3323.05 / 5242.67 | 2482.05 / 3240.64 / 5130.64 | 64/72 |
| 只预编译 | 2328.97 / 3291.91 / 5641.67 | 2277.30 / 3235.12 / 5494.32 | 67/72 |
| 预编译并调整顺序 | 2331.80 / 3202.75 / 3655.22 | 2270.02 / 3153.03 / 3553.57 | 66/72 |
| 预编译并提前探测环境，未采用 | 2300.71 / 3527.75 / 4352.26 | 2249.53 / 3466.85 / 4293.64 | 64/72 |

第一组每种 60 次，P95 差 -947 ms（95% 区间 -1451 到 -495 ms）。
第二组以 dd3ce53f5 为基准，使用同一组旧计时和前端，只改表内因素。四个方案按全排列各做三轮，
种子 892016 打乱各组顺序。预编译只增加体检中实际加载的 109 个标准库缓存。
预编译与调整顺序合用的 P50 差 -212 ms（95% 区间 -328 到 -142 ms），
P95 差 -88 ms（95% 区间 -736 到 +509 ms）。按配对组重抽样 3500 次，种子 64157。
P95 改善尚不确定。两组各自所有首次生成的数据、SVG、浏览器几何、全窗口像素对照通过，
退出后未发现被测进程残留。

另比较同一预编译方案下的两种导入顺序。交替创建 12 对文件副本，逐份核对签名和字节，每份启动两次。
首次启动中位数 4851 → 4089 ms（11/12 对更快），第二次 1821 → 1720 ms。
新副本不能代表全新系统安装。48 份图形像素一致，全窗口有 1 份差异，限于保存状态的文字。
本轮采图后即关闭，不用于判断保存成功。独立在 150 个支持样例上对照 dd3ce53f5 和调整顺序方案，
同一运行时的语义、几何、曲线、SVG 和 RGBA 无组间差异。两组对外部解释器基准均有 6 张三维图
归一化包围框末位浮点差异，最大 4.44e-16。

#### 长时间混合使用

每组 8 小时，先预热 8 轮，再测试 120 轮，1200 次属性编辑、120 次故障恢复。包括进程组中的
浏览器与后台服务，均无桌面外壳。对比稳定段首尾各 10 轮内存中位数和各 100 次编辑的 P95。
内存增长上限 10%，两组均未通过。两台环境采用不同内存统计口径，不合并。

| 运行环境 | 真实请求 | 内存 | 首次反馈 P95 与变化 | 精确图 P95 与变化 |
| --- | ---: | ---: | ---: | ---: |
| Mac，Chromium 无界面，物理占用 9290efbcb | 1670 | +20.09% | 19.4 ms，+11.7% | 240.2 ms，+12.7% |
| Linux ARM64，2 CPU 配额，4 GB，PSS 7c9a24e5c | 1668 | +22.02% | 65.6 ms，+13.7% | 352.4 ms，+5.1% |

### Windows 系统字体与首开（2026-12-16）

[安装版 537433c6c](https://github.com/Tavotto/Tavotto/actions/runs/49715059346) 在 Windows Server 2025、
WebView2 上重新执行了上述 60 次首开。全部正确，按 P50 / P95 / P99 排列，单位 ms。
总等待 3843.6 / 3894.6 / 4110.4，扣脚本 3766.2 / 3819.2 / 4037.6，0 次在 3 秒内。
标题首次更新 17.9 / 23.6 / 34.8，精确更新 212.5 / 223.6 / 252.9，保存重开通过。
选中 P95 15.8，拖动出现吸附线 16.3，实际位移 52.8，
帧回调间隔 16.5 / 23.4 / 24.2。位移与帧间隔的 P95 仍超预算。
各轮托管主机不同，以下用同机交替测试区分改动的影响。

对照包取自该次运行。空白进程接手前读取系统字体菜单的覆盖与名称，见 [ADR 0160](adr/0160-render-session-prewarm.md)。
实验副本只替换了两份 Python 源码与对应的已校验字节码，其余文件逐个核对。每台机器按种子 2251617
交替 12 对，每组 5 次。新数据目录、字体缓存、内置服务和独立 Chromium 151，1280 × 860，
从启动到首个可编辑 Fig1_kinetics，核对标题字形、两条路径摘要、引用和进程退出。允许操作系统文件缓存。
未启动 Tauri，结果不能代替上面的正式窗口。每行 60 次，时间单位 ms。先逐次扣脚本，再取分位数。

| Windows 主机与版本 | 含脚本 | 扣脚本 | 扣脚本 ≤3 秒 | 图形可编辑化 P95 |
| --- | ---: | ---: | ---: | ---: |
| Windows 11，9700X，32 GB，原包 | 3192.0 / 3266.1 / 3341.8 | 3125.6 / 3198.4 / 3275.8 | 0/60 | 1009.0 |
| Windows 11，9700X，32 GB，实验 | 2804.5 / 2893.9 / 2931.8 | 2736.4 / 2825.2 / 2863.4 | 60/60 | 572.7 |
| Server 2025，双路 EPYC 7543，512 GB，原包 | 9049.9 / 9604.4 / 10006.5 | 8802.0 / 9284.0 / 9728.1 | 0/60 | 2345.5 |
| Server 2025，双路 EPYC 7543，512 GB，实验 | 8460.0 / 9299.1 / 10369.7 | 8244.3 / 9004.5 / 10070.9 | 0/60 | 1634.1 |

按成对组重采样 12000 次计算差值的 95% 区间，保留忙时样本。
Windows 11，9700X，32 GB 的总等待 P95 变化 -11.4%，区间 [-457, -313] ms。
Server 2025，双路 EPYC 7543，512 GB 的总等待 P95 变化 -3.2%，区间 [-749, -129] ms。
服务器 P99 在实验版更高，60 个样本的 P99 即本组最大值。服务器仍未达标。
两台机器另用全新工作进程做英文、中文与已有字体缓存三组对照。修改标题和字号、导出，再撤销，
核对对象清单、曲线路径、输入、原文件、PDF 字节、PNG 像素与去除时间和随机标识的 SVG 结构。
三组一致。每台仅一张双曲线图，不能由此推算整个支持范围 99% 的成功率。

### macOS 固定计算图表首次绑定（2026-12-16）

在源码版从已有 SVG 绑定数据，空缓存的 Matplotlib 可能在握手前用 `system_profiler` 枚举字体。
在一次有跟踪的 Chromium 复现中，从绑定请求起算，19.88 秒收到测试清理的关机请求，34.21 秒才建成会话，
随后先关闭、再发 chart 请求，34.24 秒返回 503 `unknown_session`。这里的 503 是超时清理的结果。
只对固定任务复用 [Core Text 路径查询](adr/0160-render-session-prewarm.md)，相同绑定请求用时 1.63 秒。
原 20 秒等待上限未动。另一次普通外部脚本等首图超过 90 秒，单独复跑通过，原因仍待复核。

**复测口径。** macOS 27.2、M4 Pro 12 核、24 GiB，Python 3.13.13、Matplotlib 3.11.2、NumPy 2.5.4。
以 `730119841` 和只改 `worker._macos_font_probe` 的候选各启动 60 次，30 对各自先行，
用 Python `Random(8914251)` 打乱成对顺序。每次独立进程、空 HOME、独立配置与资料目录，
取消继承 `MPLCONFIGDIR` 和 XDG 目录。强制两边使用相同外部 Python 与 release workerd。
依次用 `chartprocess.run_request` 发 probe、`scripts/ci/render_reliability.py` 的 `chart(20261215)`
和同一请求，分别按单调时钟计时。每次 `check_chart`，核对完整回包摘要，关闭并等待池退出。
从进程树每约 220 ms 采样一次。保留同机高并发负载，两个版本的一分钟负载中位数均为 35.51。
表中各列为最近秩 P50 / P95 / P99，单位 ms。

| 阶段 | 原版 | 候选 |
|---|---|---|
| 取得引擎身份，含进程启动 | 21122 / 39178 / 48800 | 1493 / 2756 / 3212 |
| 紧接着的第一次绘制 | 581 / 1040 / 1669 | 555 / 1088 / 1262 |
| 逐次相加，取得身份至首绘结束 | 21823 / 39755 / 49820 | 2016 / 3762 / 4251 |
| 同输入再次绘制 | 63 / 163 / 287 | 64 / 174 / 222 |

两边都由 workerd 完成，120 次字体索引按记录排序后相同，每次 1454 个 TrueType 条目，图形回包相同。
原版 60 次均采到系统报告进程，候选 0 次。两阶段合计 3 秒内完成从 0/60 变为 49/60，P95 仍超标。
按 60 对有放回重采样 12000 次（种子 1726254），合计 P95 差的 95% 区间为 −40021 至 −28271 ms。
重复绘制差值区间 −43 至 +69 ms，未证实热态收益。这是固定图表的计算链路，未计桌面启动和显示。
首次试跑曾遇到一次原版 60 秒握手超时、回退后累计 108.66 秒，单列保留在正式采样之外。
功能反证见 `tests/test_worker_font_cache_recovery.py`，端到端用例为 `web/e2e/chart-recompute.spec.ts`。

### macOS 普通脚本首次绘制（2026-12-16）

沿用上节的 M4 Pro、Python 3.13.13、Matplotlib 3.11.2、外部解释器和 release workerd。
以 `971819550` 和只扩大首次字体路径查询适用范围的副本各跑 60 次。按种子 8914251 打乱
30 对 AB 和 30 对 BA。每次新进程、新主目录、空字体缓存。两组一分钟系统负载中位数
34.32 和 35.79，保留全部慢样本。使用同一对中的相同 Python 哈希种子、固定 SVG 标识盐和时间戳。

对 `examples/figures/fig1_kinetics.py` 依次用 `pool.acquire`、`ensure_built`、
`override`（空列表）取得首次结果，再把标题从 9 改为 14 pt、撤销、重做、导出。
计时含阶段之间的记录、读取和摘要开销，不含桌面与屏幕呈现。最近秩 P50 / P95 / P99，单位 ms。

| 阶段 | 原版 | 候选 |
|---|---|---|
| 取会话，含进程启动 | 27413 / 43445 / 49744 | 1654 / 3550 / 5876 |
| 取会话至首次绘制结束 | 29059 / 47990 / 51776 | 3445 / 6661 / 12790 |
| 逐次扣脚本后 | 28988 / 47733 / 51678 | 3357 / 6472 / 12345 |
| 首次字号修改 | 187 / 349 / 451 | 183 / 345 / 874 |

60 对首绘均缩短。逐对重采样 12000 次（种子 1726254），含脚本首绘 P95 差的 95% 区间
为 −45007 至 −33452 ms。扣脚本后仅 15/60 在 3 秒内，仍超标。首次字号修改差值区间
−133 至 +258 ms，未证实热态收益。原版 60/60 采到系统报告进程，候选 0/60。
每次核对字体表（含 1454 个 TrueType 条目）、两条曲线（36 和 32 个顶点）、标题和原文件。
60 对首次、修改、撤销、重做的清单和预览 SVG 均一致，最终 PDF、SVG 和 PNG 逐字节一致。
这张图的同机重复不代表全部用户脚本。功能反证覆盖查询次数、完整字体清单、非预期入口及自定义命令。

### Windows 安装版与桌面交互（971819550）

[Windows Server 2025、WebView2、4 核、1024 × 688、DPR 1](https://github.com/Tavotto/Tavotto/actions/runs/49745202416)。
沿用上文的独立目录和 60 次真实重启。首图 60/60 通过结构校验，总等待 3214 / 3526 / 3651 ms，
逐次扣脚本后 3152 / 3455 / 3583 ms，仅 2/60 在 3 秒内。进程启动至首次绘图请求 P95 2168 ms，
其中启动至页面计时原点、页面内至发出首请求各自 P95 为 1072、1109 ms。各阶段的分位数不相加。
托管主机不同，跨次结果仅作记录。

60 次真实字号编辑的首次可见变化 P95 15.1 ms，精确图 191.6 ms，再等帧 193.6 ms。
保存与新进程重开核对 14 pt、字形和曲线。60 次拖动的选中、首个提示和实际位移 P95
为 15.7、13.4、46.2 ms。帧回调实时间隔 P95 20.6 ms 超过 20 ms，P99 21.4 ms 低于 33.3 ms。
窗口中的 DOM 变化和浏览器回调均不能证明显示器物理呈现时间。一次安装环境不足以断言全平台达标。

### macOS 依赖体检与重试开销（2026-12-16）

在缺依赖的英文报错路径上两次超过 120 秒，采样显示后台仍在做项目环境体检。
体检以 `tavotto_probe_worker` 方式导入渲染器，之前没走正式绘图使用的 Core Text 字体查询。
按 `tests/test_worker_font_cache_recovery.py` 里的缺包场景，比较 8379c15fd 与 c7d31b497。
M4 Pro、Python 3.13.13、Matplotlib 3.11.2，每次空字体缓存。普通外部环境健康 / 缺包各一对，
耗时从 39.17 / 45.33 秒降至 1.45 / 2.44 秒。用同一个虚拟环境传内置标志的两对为
31.20 / 32.23 秒降至 2.43 / 1.48 秒。核对了 1,454 个字体条目、体检字段和缺包码。
后两对只覆盖启动参数。四对均为定位样本，不据此估算桌面冷启动 P95。

同一进程构图失败后再次提交曾叠加文件访问包装函数，还会保留已保存的半张图、旧输入或上轮的 DPI。
复现方法见 `tests/test_worker_overlay.py` 的失败重跑用例。每次对同一不存在的路径做一次
`os.lstat`，以 `sys.setprofile` 数对应 Python 函数的调用次数。Mac 的最小复现连续抛错 4 次，
第 5 次出图。旧版分别进入 51、602、5,853、63,204、791,255 次，末次总耗时 21.83 秒。
修复后复用同一层守卫，每次清空账本并恢复本轮的输入和绘图状态。下表逐步加入部分 SVG、DPI
改动和本地模块复用（Windows 另核对本地模块输入与暂存写入），每行在同一进程中单独提交
1,000 次，999 次预期失败后一次正确出图。没有脚本自动重试。

| 平台和调度器 | 首段失败 P95（ms） | 末段失败 P95（ms） | 每次探路进入次数 | 旧图混入 |
| --- | ---: | ---: | ---: | ---: |
| macOS，workerd | 212.36 | 290.74 | 1 | 0 |
| Linux arm64，Python | 173.46 | 236.67 | 1 | 0 |
| Linux arm64，workerd | 176.32 | 213.66 | 1 | 0 |
| Windows Server 2025，双路 EPYC 7543，Python | 189.12 | 192.13 | 1 | 0 |
| 同一台 Windows，workerd | 186.99 | 185.11 | 1 | 0 |

对比扣除冷启动后的前 100 次失败与末 100 次失败。Mac 与 Linux 仍有超过 10% 的延迟退化，
不能因路径调用次数稳定就判断达标。以上开发样本早于 e86cba63c 中的快照引用修正。
重试测试还暴露了标题位置错误。快照解码后，旧对象地址会与新对象复用，导致改变 DPI 时
标题偏移仍按旧分辨率计算。用 `tests/test_save_moment.py` 人为复用旧键，
从 100 降到 72 DPI 时 6 pt 应从 8.33 变成 6 像素。修复后用内置环境 Matplotlib 3.11.1
重跑 `tests/support/save_moment_corpus.py`，138 个结果完全一致，6 个无法序列化。
另 8 个脚本单独配齐数据、工作目录或参数后，9 张图在 100、72、125、200、100 DPI
依次变更时与原图逐像素一致。不能把无法快照的样本算成通过。

### 受控故障与长时间运行（2026-12-16）

在上述 Windows Server 2025 上，730119841 的固定数据图表路径，
用 `scripts/ci/render_reliability.py` 的 `--seed 20261215 --trials 300`，
分别选 Python / workerd 的 draw 和 Python 的 spawn。三组用同一套 300 个输入。
每组首图正确和注入后正确恢复均为 300/300，恢复图与该输入的干净对照摘要一致。
绘图时退出的识别 P95 为 28.3 / 54.3 ms，三组发起恢复 P95 均低于 10 ms。
恢复完成 P95 为 4.07 / 4.60 / 4.63 秒。没有热备进程，无法验证热备 3 秒预算。
这些结果只覆盖指定故障与双曲线语料。

Linux arm64 560c9f855 的浏览器混合长测用时 28,802 秒，完成 1,200 次属性编辑、
120 轮切换和 120 次恢复，退出无残留。预热后比较首末各 10 轮的稳定内存，
总 PSS 增长 22.67%，RSS 增长 20.15%，其中浏览器 PSS 增加约 190 MiB，
渲染相关子进程合计约 20 MiB。前后各 100 次编辑，精确图后下一帧 P95 从 345.9 增至
591.1 ms，退化 70.9%。两项都未达标。这次全程连接浏览器调试器，须与未连接的测试分开看。
新的[浏览器混合耐久流程](ci/release-qualification.md#浏览器混合耐久测试-browser_soakpy)
用页面内测量，另采集进程数据。正式周测需要可用的受信 Linux 执行机。发行长测与普通资格检查共用本次的临时执行机，仍须实跑并留存完整证据。

### 启动清单与科学语料对照（2026-12-16）

Mac 上固定 1fd4577b1 的打包后端，分别加载 c7d31b497 与 b9adb4588 的前端源码构建。
全新用户目录和浏览器，用 1280 × 860 的 Chromium 直接打开 `fig1_line`。
按种子 892016 打乱 60 对实验，每个版本各 30 次先运行。每次检查渲染响应、
曲线路径、样式、标题字形和子进程退出。两版各 60/60 次成功，摘要一致。
`/api/registry` 与 `/api/runtime/assets` 在每个样本中分别由 2 个请求减为 1 个。
`/api/panels` 含事件流建立时的对账，各两次。真实变更必须补问，不能靠丢弃通知减少请求。

首图总耗时 P50 / P95 从 6,705 / 11,001 ms 变成 7,084 / 12,078 ms，
只有 20 对更快，配对差值的中位数为 +509 ms。逐次扣脚本后的 P95 从 10,845 变成 11,909 ms。
前台请求发出前的页面耗时 P95 为 991 与 996 ms。机器负载均值（一分钟）的中位数为 46.3 与 45.9。
成对重采样 5,000 次，首图总耗时 P95 差值的 95% 区间为 −1,847 至 +3,775 ms。
减少重复请求可以确认，耗时没有证明改善，需排查慢样本与并发影响。这个对照没有启动原生窗口。

另在 macOS 用 Python 3.13.13、Matplotlib 3.11.1、NumPy 2.5.2、pandas 3.0.5、SciPy 1.18.0，
对照 971819550 与 8379c15fd 两版普通脚本的字体查询。固定语料为 84 个脚本中的 150 张图，
每版 150 个全新工作进程，交替先后顺序。每版 150 张首图均完成，308 次指定编辑、
450 份 PDF / SVG / PNG 输出与另一版一致。检查了对象与几何、脚本及输入摘要、字体清单、
PDF 字节、SVG 结构和 PNG 解码像素。该项只证明两版在这些检查中一致。
撤销后严格还原各 148/150，`ax_constrained_layout` 和 `art_layout_annotations`
两版均有细微几何偏差，保留为未达标。

### 桌面安装与重开（2026-12-16）

- [Windows 无系统 Python 的安装测试](https://github.com/Tavotto/Tavotto/actions/runs/49779741466)
  从 `fb18e8b17` 构建。保存后关窗再启动，救援页报“系统阻止”，底层是 Windows 错误 32（文件被其他进程占用）。
  仅凭这个样本无法确定占用者、首装用户中的发生率或安全软件的责任。该次还发生一次文字工具超时。
- 60 次额外启动均显示可编辑图形。含脚本 P95 6477.8 ms，扣脚本 6360.9 ms，0/60 进入 3 s。
  另 60 次标题修改均未通过原地反馈判据，首个观察到的变化 P95 621.2 ms。保存和重开通过。
  这组数据缺少本分支的全部四个构建阶段。包内代码有这些字段，未留运行中安装的指纹。
  期间已有新版可供桌面更新器下载。因此保留失败，不能将这组数据直接归为这次改动的性能回退或改善。
- 后续每条窗口用例只在新建的临时配置中关闭后台下载。CI 在计时结束后，对照编译目录核对壳、
  服务主程序、监督进程、worker 源码、网页入口和模块脚本，核对当前页面加载的模块，并在本次构建要求阶段数据完整。
  旧安装包的离线分析仍可读取旧格式。正常用户更新偏好不变。
- 两个独立场景。NSIS 复制期间就打开已写完的主程序，核对等待、解除占用及子进程退出。
  已装好但系统报告服务文件正在使用时，仅重试尚未成功的进程创建，累计退避至多 2 秒。
  正常启动、权限拒绝、系统策略、安全软件标记、进程启动后握手失败均不重复执行。不能把条件注入的恢复率当作用户安装成功率。

### 机理图落图、核对和续改（2026-12-26）

对照 `11217d431` 和加入箭头索引、单次解析的本次改动。Linux x86-64 共享虚机，
AMD EPYC 9V74，Python 3.12.14，同一虚拟环境、同一逻辑核。提前构造图稿，先旧、新、新、旧，
交替 6 组。每个新进程每项预热 1 次、计 10 次，两版各 120 次。合并原始样本取中位数与
第 114 个顺序统计量，未删慢值。7 组输入和输出的完整 JSON 摘要逐组相等。
计时只含表中的引擎调用，排除样本生成、校验、模型、进程启动、预览、落盘和导出。

| 场景 | 墙钟 p50 ms，原 → 新 | 墙钟 p95 ms，原 → 新 | 进程 CPU p50 ms，原 → 新 |
|---|---:|---:|---:|
| simple，4 支直箭头，杆头相邻 | 1.653 → 1.403 | 2.894 → 1.779 | 1.652 → 1.402 |
| network，64 支直箭头，先杆后头 | 313.532 → 19.376 | 452.613 → 28.747 | 312.793 → 19.373 |
| curved，40 支曲箭头，先杆后头 | 175.737 → 26.349 | 246.882 → 48.888 | 175.728 → 26.343 |
| texture，240 条短线的复合路径 | 37.674 → 17.480 | 63.281 → 35.533 | 37.665 → 17.476 |
| patch，480 个对象中改一个填色 | 42.221 → 12.596 | 78.893 → 28.836 | 42.212 → 12.591 |
| hidden，同上，相间隐藏一半 | 32.387 → 7.966 | 39.237 → 11.304 | 32.376 → 7.962 |
| review，40 条同端点关系的高亮核对 | 69.494 → 65.984 | 124.658 → 88.239 | 69.421 → 65.968 |

前四项调用 `svgdraw.to_objects`，接下来两项调用 `svgrevise.read`，末项调用
`svgdraw.shown_links`。共享环境负载有波动，不能据此承诺小图或关系核对提速。密集箭头
恰好重叠时，仍需逐个排除遮挡或错误连接。性能用例不涵盖全部图层，也不衡量科学结论是否成立。

在加弯箭头候选预筛前，`simple` 的一次对照中，墙钟 p95 从 2.324 升至 3.930 ms。
另把 `simple` 单独预热 6 次，每进程 100 次，按相同顺序交替 10 组（每版 2,000 次）。
墙钟 p50 从 1.641 到 1.503 ms，p95 从 6.888 到 4.519 ms。两次实验的高分位变化方向不同，
保留两次结果，不能确定小图尾延迟有稳定改善。复测时用 `--case simple --warmup 6 --repeats 100`。

单独隔离弯箭头的距离预筛，比较本分支 `556370f` 和加预筛之后的实现。同样 6 组、每进程
1 次预热和 10 次计时，只跑 `--case curved`。两版各 120 次，墙钟 p50 从 36.721 到 26.829 ms，
p95 从 51.601 到 49.122 ms，进程 CPU p50 从 36.483 到 26.725 ms。输入与输出摘要一致。
用例还用固定种子比较预筛与遍历全部参数时得到的手柄，两者须完全相等。

复现时在新版仓库根目录设置 `old` 指向旧版工作区，使用装好相同依赖的 Python。
可调整 `taskset` 的核号。输出文件写到新临时目录。最后一步核对版本、样本数和输入输出摘要，
有差异时先定位差异，不输出速度对比。

```bash
out=$(mktemp -d)
for i in 1 2 3 4 5 6; do
  for tag in old-a new-a new-b old-b; do
    case "$tag" in
      old-*) src="$old/src" ;;
      new-*) src="$PWD/src" ;;
    esac
    PYTHONPATH="$src" taskset -c 4 python scripts/bench_drawing.py --warmup 1 --repeats 10 \
      > "$out/$tag-$i.json" || exit 1
  done
done
PYTHONPATH="$PWD/src" python scripts/bench_drawing.py \
  --before "$out"/old-*.json --after "$out"/new-*.json
```

## 一键排版的曲线测量开销

在 Linux / Agg 上用 96 份合成科学绘图脚本（359 个主轴）与本层父提交
`5897763` 交替测试。每稿每版 6 次，预热后按线程 CPU 时间取该稿中位数，
去除新增的可选清单字段后比较原有输出。下表各行基于同一批稿件。

| 每次绘制及清单生成 | 父提交 | 加入曲线测量 |
| --- | ---: | ---: |
| 各稿中位数的均值（ms） | 290.006 | 291.697 |
| 各稿中位数的中位数（ms） | 267.672 | 253.173 |
| 各稿中位数的 P95（ms） | 782.652 | 785.012 |

逐稿配对差值的中位数为 +0.993 ms。按新增字段的 JSON 内容及每处 20 字节键名开销估算，清单额外字节数中位数 185，P95 为 1,019。
共享机器和缓存会引入噪声。这项测量只考察绘图进程，不含整页求解、跨进程往返和撤销，
不能据此推断端到端加速。超过点数和曲线预算的稿件只会部分提供测量。
