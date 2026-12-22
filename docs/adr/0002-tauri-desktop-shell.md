# ADR 0002：Tauri 2 桌面壳 + Python sidecar

日期：2026-08-17 ｜ 状态：已采纳（实验分支先行，与现有发行链并行验证）

## 背景

此前桌面形态 = PyInstaller 打包 Flask，启动后调 `webbrowser.open` 打开系统
浏览器。问题：不是真正的应用窗口（没有菜单/生命周期/单实例）、5089 固定端口、
`0.0.0.0`-adjacent 的「任何本地页面都能打 localhost API」攻击面、退出靠用户
自己关进程。

## 决定

### 为什么 Tauri 2（而不是 Electron / pywebview）

- 壳只做窗口 + 生命周期 + 菜单，业务全在现有 Flask + React——需要的是最薄的
  系统 WebView 壳。Tauri 2 用系统 WebView（WKWebView / WebView2），壳本体
  ~15MB；Electron 要再背一个 Chromium（+150MB）且与「sidecar 里已经有一个
  Python 运行时」叠加到不可接受。
- pywebview 把窗口进程和 Python 绑死，失去「壳崩了 sidecar 也能被收掉」的
  进程隔离，且菜单/单实例/更新器生态远弱于 Tauri。
- Tauri 自带 updater、单实例、窗口状态插件与 NSIS/dmg bundler，正好替掉
  我们手搓的那部分（Inno Setup 脚本、make_dmg.sh）。

### 为什么保留 Python sidecar（而不是把引擎移进 Rust）

渲染引擎的本体是「在常驻 matplotlib Figure 上做 override」，必须活在 Python
里；PyMuPDF 合成、AI 桥、注册表也全是既有 Python 资产。桌面化的目标是换壳，
不是重写引擎。前端继续由 sidecar 的 Flask 提供（`http://127.0.0.1:<port>`），
**不走 Tauri 的 frontendDist**——保证浏览器模式（`tavotto` CLI/PyPI 安装）与
桌面模式跑的是同一份界面、同一套 API 语义。

## 进程模型与生命周期

```text
Tauri 壳（Tavotto.app / Tavotto.exe）
  │ spawn，stdin 管道保持打开
  ▼
tavotto --desktop-sidecar（PyInstaller onedir，无 matplotlib）
  │ 现有 worker 协议（pool.py）
  ▼
matplotlib worker（用户/内置 Python，独立子进程）
```

- **启动**：壳生成 128-bit 随机 nonce → spawn sidecar（`--desktop-sidecar`）→
  **stdin 首行** JSON `{nonce, parent_pid}` → sidecar 绑 `127.0.0.1:0`（端口 0 =
  OS 分配，天然无「先查再绑」竞态，5089 被占也无感）→ 原子写握手文件
  （`TAVOTTO_DESKTOP_HANDSHAKE` 路径，内容仅 ready/port/pid 或 error，**无密钥**）
  → ready 只说明端口已监听。壳在同一个握手期限内直连该端口，以不带凭据的
  `GET /api/version` 确认 HTTP 服务已响应（200，含 version 与 build。连接中断至多再试两次）
  → 再把窗口从 splash 导航到 `http://127.0.0.1:<port>/#dnonce=<nonce>`，由页面兑换一次性登录凭据。
  握手失败时，子进程若还活着，壳先终止它并等待退出，stdin 缺失或写入失败也一样。
  本次启动返回时，壳尝试清理这一次的握手文件和对应的 `.tmp`，包括没写完或无法解析的内容。
  壳启动时移除继承的独立调试 nonce 和父 PID，确保服务只消费本次 stdin 的首行。
  握手文件放在壳已打开日志的应用目录，使用本次启动的随机文件名。系统临时目录异常时，握手不再单独依赖它。
  服务只新建一次临时文件。Windows 改名遇到暂时拒绝访问或共享、锁冲突时，在原文件上最多再试四次，每次退避 50 ms。
  通知失败就释放端口、撤销会话并以专用退出码结束。此时尚未启动监视线程，不会等待未进入的服务循环。
  已有的退出码和启动阶段仍交给内置救援页，详见 ADR 0130 三之二。
- **退出（正常）**：窗口关闭 / ⌘Q → Tauri `RunEvent::Exit` → 关 sidecar stdin →
  sidecar 收到 EOF：停 watcher → `pool.shutdown_all(wait=True)` 同步等 worker 退 →
  中断 AI 子进程 → 删握手文件 → 退出。壳限时（10s）等不到则 kill 兜底。
- **退出（壳崩溃/被 kill）**：stdin EOF 同样触发（这是选 stdin 而不是显式
  shutdown API 的原因——它把正常退出与异常退出合并成同一条可靠信号）；另有
  父 PID 监视（POSIX `getppid` 变化 / Windows `WaitForSingleObject`）兜底。
  实测 `kill -TERM` 壳后 sidecar 5 秒内自退，无孤儿。
- **单实例**：tauri-plugin-single-instance，第二次启动聚焦已有窗口，绝不再起
  一套后端。
- **窗口状态**：tauri-plugin-window-state 记忆大小/位置；最小 1024×680
  （三栏工作台断点下限）。

### 关窗询问闸（2026-09-03，issue #223）

改造前壳里**没有** `WindowEvent::CloseRequested` 处理，「关窗前问一句」全靠
前端的 `beforeunload`（ADR 0024：`dirty`/`saving`/`save_error`/`conflict` 四档
才拦）。而 `beforeunload` 是**浏览器**的机制——WKWebView / WebView2 在**窗口**
被关掉时派不派它取决于壳，本仓库从未在真机上验证过。所以桌面上这句话由壳来问：

```text
关闭按钮 / Alt+F4 / 任务栏关闭
  → WindowEvent::CloseRequested
  → CloseGate（main.rs）：armed 且未确认 → prevent_close + 发 tavotto:close-requested
  → 前端 CloseGuardDialog：hasUnsavedWork(saveState) ?
        否 → 立刻答 close                  （不弹空提示）
        是 → 先答 hold（我接手了），再弹「保存 / 不保存 / 取消」
  → resolve_close_request(decision) → close 则壳调 window.close()（第二遍放行）
```

四条不变式：

- **默认不拦**（`armed == false`）。只有前端注册好监听器之后才 `arm_close_guard`。
  splash / error 页在 `tauri://` 源下没有这个监听器，在它们上面拦一下等于让
  关闭按钮「按了没反应」——那比不问更坏。
- **超时的主语是「前端有没有接手」，不是「用户有没有回答」。** 前端一收到事件
  就先答 `hold`，此后用户想多久都行；`CLOSE_ACK_TIMEOUT`（2 s）只针对没人接手
  的情形。量错这个主语的表现是用户读对话框读到第三秒、窗口在他面前关掉。
  **而「接手」有两种结局，看门狗必须分得出三件事**：没人接手 / 接手了说继续关 /
  **接手了说取消**。第三种曾经被漏掉——待决状态写成一个 `acknowledged: bool`，
  「取消」把它重置成 false，而那次请求的看门狗还在睡，醒来看到 false 就按
  「没人接手」放行：用户明明点了取消，窗口两秒后自己关掉。现在待决状态是
  `CloseAsk`（`Idle` / `Waiting(n)` / `Held(n)` / `Confirmed`），**只有
  `Waiting(n)` 那一档的看门狗会开火**，取消让那一代回到 `Idle`。
- **必须有看门狗。** webview 卡死时若只 `prevent_close()` 而没有兜底，得到的是
  一个**关不掉的窗口**；用户只能杀进程，那连防抖窗口内的最后一次编辑都保不住。
  超时放行 = 退回改造前的行为（磁盘自动保存 + 本机崩溃恢复副本兜着）。
  为了让这一条**判得动**，「拦窗口」收成唯一入口 `hold_window()`（拦 + 问 +
  起看门狗三件事在同一个函数里，经 `CloseHold` trait 注入），Rust 侧用记录型
  fake 断言三件事都发生且代号一致。**不要退回「在源码里搜 `spawn_close_watchdog`」
  那种判据**：`if false { spawn_close_watchdog(…) }` 也含那个 token，子串看不见
  可达性，那是个空门禁。Python 侧只数「能拦住窗口的地方有几个」（应为一个）。
- **存不成就不关。** 「保存」之后仍 `hasUnsavedWork`（写盘失败 / 冲突未决）时
  窗口留着并说明原因——照关的话，用户按下的那个「保存」就是一句谎话。

**⌘Q / 系统注销不走这条路**（那是 `RunEvent::ExitRequested`），仍然只有自动保存
与崩溃恢复副本兜底，见「已知限制」。真机验收清单在
[`docs/acceptance/desktop-close-guard.md`](../acceptance/desktop-close-guard.md)。

## 认证模型（一次性 bootstrap）

威胁模型：本机其他进程/浏览器页面对 `127.0.0.1:<port>` 的任意访问
（drive-by localhost 攻击、DNS rebinding）。

1. nonce 经 **stdin** 传入而不是环境变量——macOS/Linux 上同用户进程可读他进程
   env（`ps eww`），管道不可见。`TAVOTTO_DESKTOP_NONCE` env 仅作调试回退，
   读到立即 `os.environ.pop`（不让 worker/AI 子进程继承）。任务书原型写的是
   env 传递；实现改为 stdin-first 正是为满足其中「不暴露给其他进程」这条更硬
   的约束。
2. 壳把 nonce 放在首个 URL 的 **fragment**（不进 HTTP 请求行 → 不进任何日志）。
3. 前端启动代码（`web/src/main.tsx` → `lib/desktop.ts`）先清 fragment，再 POST
   `/api/desktop/bootstrap`；后端核对（constant-time）后**当场作废** nonce，
   签发进程内随机 token，落 `HttpOnly + SameSite=Strict` 会话 cookie。
   错误猜测不作废 nonce（否则任何本地进程可在真页面 bootstrap 前用错误值 DoS）。
4. 此后 `/api/*`、`/exports/*`、`/api/render`、SSE 一律凭 cookie（401 否则）；
   `/`、`/assets/*`、bootstrap 本身公开（不含用户数据，页面得先加载起来）。
   同时校验 Host（仅 `127.0.0.1:<port>` 一种写法）与 Origin。
5. ~~**浏览器/CLI 模式完全不变**~~（**已被 ADR 0008 推翻**，2026-08-21：浏览器
   模式现在与桌面共用 `security.py` 的同一道会话认证——「浏览器模式无认证」
   是 1.0 审计确认的 P0，本条只保留历史语境）：钩子在会话状态缺席时直接放行，
   bootstrap 端点 404。

## 桌面/浏览器模式边界

| | 浏览器模式（`tavotto`） | 桌面模式（`--desktop-sidecar`） |
|---|---|---|
| 端口 | 5089 顺延探测 | `127.0.0.1:0` OS 分配 |
| server | `Flask.app.run` | werkzeug `make_server`（可优雅 shutdown） |
| 打开方式 | `webbrowser.open` | 壳窗口导航，绝不开系统浏览器 |
| 认证 | 无（保持现状） | nonce → HttpOnly cookie + Host/Origin |
| updater | Python updater（GitHub Releases） | 完全停用，升级归 Tauri 层 |
| 退出 | 用户关进程 | 壳退出 → EOF → 全链路同步收尾 |

前端唯一的桌面感知点是 `web/src/lib/desktop.ts`（Tauri 检测、bootstrap、菜单
事件、原生目录选择、导出文件 reveal），组件不得直接 import `@tauri-apps/*`；
每个能力都有浏览器回退（vitest 看护）。

## WebView 安全边界

- 导航守卫：壳内页面只允许 shell 自带页（splash/error）与 sidecar 源的根路径
  `/`；同源其他路径（如 `/exports/x.pdf`）拒绝——导出文件走原生「在文件夹中
  显示」（`reveal_export` 命令，仅接受「目录 + 纯文件名」）；外部 http(s)/mailto
  一律交系统默认程序，WebView 永不加载外部网页。
- 左栏工作区右键「在 Finder / 文件资源管理器 / 文件管理器中打开」（2026-09-26）走
  `reveal_project_dir`：只收此刻存在的绝对目录，选中顶层第一个 `.py`（没有就选中目录
  本身）。**只 reveal、从不 open**——macOS 的 `.app` 也是目录，`open_path` 会把它当应用
  启动。浏览器模式不摆这一项、也不在后端补：服务器可能不在浏览器那台机器上（`ssh -L`），
  为此加一个 spawn 进程的端点不值。
- capability 最小化（`src-tauri/capabilities/main.json`）：远程上下文
  （`http://127.0.0.1:*`）只拿 `core:event:default` + `dialog:allow-open`，
  不开放 shell/fs/任意 opener。
- 菜单剪贴板项用预定义角色（macOS WKWebView 没有这些菜单角色时输入框里
  ⌘C/⌘V 完全失效）；撤销/重做是自定义项，事件转发给前端按焦点分派
  （文本框 → 原生 execCommand，画布 → 文档 undo 栈）。

## 打包（PyInstaller onedir，不用 onefile）

onefile 每次启动要把整个运行时解压到临时目录——科学栈体量下是数秒到数十秒的
冷启动税，且杀软最爱盯着它。保留 onedir（`packaging/tavotto.spec` 原封不动），
Tauri 把整个 `dist/Tavotto/` 目录作为资源打进壳
（`bundle.resources: {"../dist/Tavotto": "sidecar/Tavotto"}`）。既有边界全部
维持：sidecar 不含 matplotlib；`worker.py`/`manifest.py`/`overrides.py` 仍是
磁盘上的真 .py（外部解释器要按路径读）；wheel/sdist 不含 `src-tauri/`（hatchling
白名单本来就不收）；可写数据一律 `engine/config.data_dir()`。

sidecar 可执行解析顺序（`src-tauri/src/sidecar.rs`）：`TAVOTTO_SIDECAR_EXE`
（开发/排障）→ 打包资源 → 源码树 `.venv`（向上找 `pyproject.toml`）。

构建入口：`python scripts/build_desktop.py`（版本同步 → 前端 → PyInstaller →
Tauri bundler）。

## 平台范围

- **macOS**：`.app` + `.dmg`。签名/公证沿用已趟通的经验（全量 Mach-O 自内向外
  签、hardened runtime、notarytool + staple）；PyInstaller onedir 作为嵌套资源
  意味着签名必须继续「签**所有** Mach-O」，Tauri 的 `signingIdentity`
  只签壳本体。

  ~~**macOS 尚无内置科学运行时**——worker 仍按现有优先级找用户 Python，
  这是下一阶段的产品化缺口。~~
  **2026-08-18 更新：这个缺口已补上。** macOS `.app` 现在与 Windows 一样自带
  内置渲染 runtime（上游是 python-build-standalone 的 `install_only` 发行版，
  可重定位、逐个可签名），装完即可渲染，不依赖 Homebrew / Conda / 系统 Python。
  两个后果要记住：
  * 嵌套 Mach-O 从几十个变成五百多个，且全在 `Contents/Resources` 下，
    **`codesign --deep` 既签不到也验不出**（它们被当作*资源*封进签名）。
    签名与验收统一走 `scripts/codesign_macos.py`（读魔数、深度降序、逐个 verify
    并核对架构）。
  * `.app` 是签过名的，运行时**一个字节都不能往里写**，否则代码签名当场作废、
    下次启动报「应用已损坏」——worker 一律带 `-B` 起，字节码与 Matplotlib
    字体缓存改道到数据目录（`engine/runtime.child_args/child_env`）。

  自 ADR 0076 起按架构各发一个 dmg（arm64 / x86_64，各自原生构建与冒烟，
  不做 universal2）。详见 docs/RELEASING.md。
- **Windows**：NSIS 安装包（替代 Inno Setup 的候选，旧链路暂不删）。内置
  CPython runtime（`packaging/runtime-lock.json` 那套）继续作为独立资源目录
  随包分发（在另一条在途改动里，见「与主工作树的边界」）。
- **Linux**：只保架构兼容（代码零平台假设、bundler 天然支持 deb/AppImage），
  本轮不构建不承诺。
- 不做 iOS/Android。

## 已知限制与回退路径

- 旧 PyInstaller 直发链路（`desktop.yml`：Inno Setup / make_dmg.sh）**原样保留**，
  Tauri 链路（`desktop-tauri.yml`）完成等价验证（含 Windows 真 exe 门禁）之前
  不删；任何时刻可回退到旧安装包。
  ——**2026-08-17 更新**：等价验证完成，Windows NSIS 已带内置渲染 runtime 并过
  `--expect-source bundled` 门禁；旧链于 v0.3.0 退役删除（含 Inno Setup 与
  免安装 zip），回退路径改为检出历史 tag 走旧链构建。
- ~~桌面壳的 Tauri updater 本轮只留了位置~~ ——**2026-08-18 已接**：
  `tauri-plugin-updater` + `tauri-plugin-process`，界面在「设置 → 检查更新」
  （桌面模式整段换成壳的更新器，Python updater 仍然停用）。清单
  `latest.json` 由 `scripts/make_updater_manifest.py` 在全部 matrix 腿
  （Windows / macOS arm64 / macOS x86_64，ADR 0076）都跑完之后合成。要点见下节。
- 画布级 ⌘C/⌘V 在桌面菜单预定义角色下的行为需人工回归一轮（文本框内已保证）；
  发现异常的回退方案是把剪贴板项换成自定义转发（同撤销/重做路径）。
- 双击 .tavotto 项目包 / 文件关联未做。
- **关窗询问闸只盖 `CloseRequested`**：⌘Q（macOS 应用菜单的退出角色）与系统
  注销走 `RunEvent::ExitRequested`，不经过它。那两条仍只有磁盘自动保存
  （1 s 防抖）+ 本机崩溃恢复副本兜底，最多丢防抖窗口内的一次编辑，下次启动
  会弹恢复。要盖住它们得再拦一次 `ExitRequested`，风险是把「退不掉的应用」
  换给用户，因此单独立项（issue #223 的后续）。
  ——**2026-12-04 修订（用户拍板做 A）**：上一段有两处与事实不符，先更正：
  1. **⌘Q 与系统注销并不经过 `RunEvent::ExitRequested`**（核对的是锁定版本
     tauri 2.11.5 / tauri-runtime-wry 2.11.4 / tao 0.35.3 / muda 0.19.3 的源码）。
     `ExitRequested` 只有两个来源：最后一个窗口 `Destroyed`（`code: None`，
     tauri-runtime-wry `lib.rs:4316`）与 `app.exit()` / `request_exit`
     （`Message::RequestExit`，`lib.rs:4356`）。macOS 预定义的退出角色是
     `terminate:`（muda `macos/mod.rs:994`），tao 的应用委托只实现了
     `applicationWillTerminate:`（tao `macos/app_delegate.rs:131`）→ `LoopDestroyed`
     → `RunEvent::Exit`，不可拦；Windows 预定义的「退出」是 `PostQuitMessage(0)`
     （muda `windows/mod.rs:1224`），注销 / 关机是 `WM_ENDSESSION` → `loop_destroyed()`
     （tao `windows/event_loop.rs:2384`），也都直达 `RunEvent::Exit`。所以只在
     `ExitRequested` 里 `prevent_exit()` 对 ⌘Q 毫无作用。
  2. 「下次启动会弹恢复」不准确：防抖窗口里那一笔**还没进本机副本**——本机副本只在
     `flushAutosave` 里写，而防抖计时器还没到点，下次启动没有东西可恢复，那一笔就是丢了。

  **现在的做法**：「退出 Tavotto」（macOS 应用菜单，⌘Q）与「文件 → 退出」（其他平台）
  换成壳自己的菜单项 `shell-quit`（文案与 ⌘Q 加速键不变；Windows 原本就不带加速键），
  点击经 `app.exit(0)` 进 `ExitRequested` → 退出冲刷闸 `QuitGate`（`main.rs`）。闸照
  关窗询问闸的骨架（默认不拦、前端注册好监听器才 `arm_quit_guard`、代号、接手、看门狗，
  拦的唯一入口 `hold_app()`，行为由记录型 fake 单测钉住），三处不同：**不问用户**（前端
  只静默冲刷：取消防抖 → `flushAutosave`（本机副本同步写好、磁盘那笔排队）→ 答 `hold` →
  等写盘空闲 → 答 `done`，写不成 / 超时也答 `done`）；**没有取消**；**两条看门狗**——
  `QUIT_ACK_TIMEOUT`（= `CLOSE_ACK_TIMEOUT` 2 s）内没接手就放行，接手了也在
  `QUIT_FLUSH_TIMEOUT`（5 s，从拦下算）到点放行（前端自己 4 s 先放手）。`code: None`
  （最后一个窗口已销毁）与重启码一律放行，重复 ⌘Q 只再拦一次、不起新的一代。放行后经
  `request_app_exit()`（全壳唯一的 `app.exit` 调用点，`exit_guard_tests.rs` 允许名单）
  再进一次 `ExitRequested`（闸已 `Approved`，直接过）→ `RunEvent::Exit`（收 sidecar、
  写 clean、退出时装更新），不绕过它。关窗 / Alt+F4 / ⌘W 仍走原关窗询问闸，不变。

  **仍然盖不住的**（只有 1 s 防抖自动保存兜底，最多丢防抖窗口内的一次编辑）：macOS 的
  Dock「退出」、⌘Tab 切换器里按 Q、系统注销 / 关机（都直达 `terminate:`）；Windows 的
  注销 / 关机（`WM_ENDSESSION`）。要盖 macOS 那几条得给 tao 的应用委托在运行时补
  `applicationShouldTerminate:`（返回 `NSTerminateLater` 再 `replyToApplicationShouldTerminate:`），
  那时主线程跑在模态 run loop 里，IPC 与看门狗的回调能否送达无法在本机验证，正踩「退不掉 /
  卡住注销」的红线，本次不做。另一条没验证的：WKWebView / WebView2 的 localStorage 在进程
  紧接着退出时是否已经落盘；可靠的是前端答 `done` 之前等到的那次磁盘写入。

## 应用内更新（2026-08-18）

桌面版的升级**全程留在软件里**：检查 → 下载（带进度）→ 安装 → 重启。
用户不再需要去 Releases 页面手动下载覆盖安装。

- **两条升级通道互斥**。浏览器 / pip / pipx 走 Python updater
  （`/api/update/*`，pip 装 wheel）；桌面壳走 Tauri updater（下载签名过的
  安装包就地替换）。后端在桌面模式把 `/api/update/*` 整个关掉，
  `checkUpdateOnStartup()` 按 `isDesktop()` 只查一条——两条同时插手会出现
  「一边说有新版、一边说不支持」。
- **前端唯一桌面感知点仍是 `web/src/lib/desktop.ts`**：
  `checkDesktopUpdate` / `installDesktopUpdate` / `relaunchDesktop`，
  每个都有浏览器回退（vitest 看护）。组件不 import `@tauri-apps/*`。
- **check 拿到的句柄要留住**。`installDesktopUpdate` 用的是上一次 check 的
  那个 `Update` 对象，没有句柄直接抛——不在安装那一刻偷偷补一次 check，
  否则用户看到的版本号与真正装上去的可能不是同一个。
- **签名**。更新包用 minisign 签名（与代码签名/公证是两回事）：私钥只在 CI
  的 `TAURI_SIGNING_PRIVATE_KEY` secret 里，公钥写死在 tauri.conf.json 的
  `plugins.updater.pubkey`。校验不过 `downloadAndInstall` 当场抛错。
  **没有配私钥时构建就地关掉 `createUpdaterArtifacts`**（否则打包器直接失败），
  并打一条 warning——安装包照发，只是这一版进不了自动更新。
- **macOS 的更新包必须在签名/公证之后重做**。`tauri build` 顺手打的那个
  `.app.tar.gz` 里装的是**还没签名**的 .app，更新器换上去之后 Gatekeeper 当场
  拦下，用户拿到一个打不开的应用。发行链里那一份是签完 + `stapler staple`
  之后重新 tar、重新 `tauri signer sign` 的。
- **macOS 两个架构各一个更新包**（ADR 0076）：`Tavotto.app.tar.gz` → `darwin-aarch64`，
  `Tavotto-Intel.app.tar.gz` → `darwin-x86_64`，按**精确名**匹配——宽模式会让一个包同时
  认下两个平台，把装不上的更新推给另一个架构的用户，比「查不到更新」糟糕得多。
- **清单是单独一个 job**：每条 matrix 腿只知道自己那一份，`latest.json`
  必须等三条都跑完才拼得出来（`--require` 三个平台，缺一个即失败）。拼接逻辑在 `scripts/make_updater_manifest.py`
  （有包没签名、一个包都没有，都是硬错误——宁可不发清单，也不发一份装到
  一半才发现对不上的），看护 `tests/test_updater_manifest.py`。

- **2026-10-12 修订（[ADR 0121](0121-app-update-source-order-and-fallback.md)）**：检查 / 下载改走壳自有命令，国内镜像与 GitHub
  按顺序尝试、下载失败也换来源；前端不再直接调用插件（上文「前端唯一桌面感知点」「check 拿到的句柄」两条的句柄现在留在 Rust 侧，
  语义不变：安装用的就是 check 时那一版）。

## 修订（2026-09-29，[ADR 0108](0108-desktop-stable-origin-and-backend-session-state.md)，issue #715）

- **端口不再每次都变。** 上文「启动」一条与「桌面/浏览器模式边界」表里的 `127.0.0.1:0` 改为：壳把记在
  `app_config_dir()/desktop-port` 的端口作为 stdin 首行的 `preferred_port` 交给 sidecar（首次在 20000–29999 里随机），
  sidecar 以 `apply_bind_options(exclusive=True)` 直接 bind，占不到约 2.5 s 内重试、再退回端口 0；连续 3 次落空
  才改记。stdin 首行因此是 `{nonce, parent_pid, preferred_port}`；握手文件格式不变，壳按握手里的实际端口导航。
- **「本机崩溃恢复副本下次启动恢复」的前提是 origin 稳定。** 副本（`tavotto.autosave.<id>` / `tavotto.recovery.<id>`）
  在 localStorage 里，按 origin 隔离；改造前每次启动换端口，这句在桌面版上并不成立。现在它在「端口拿到了」的
  那些启动上成立；端口被占的那一次仍读不到——「上次打开的排版」等关键状态因此另由后端记（ADR 0108 §三，PR-B）。

## 修订（2026-10-14，[ADR 0129](0129-abnormal-exit-marker.md)）：引擎监视、重启与退出标记

- **监视线程。** 握手成功后每约 1 s `Sidecar::poll_exit()`（`try_wait`；`shutdown` 会 take 掉 child，之后回 `None` = 正常关闭，不是崩溃）。壳没让它退而它退了：写标记（闭集 `signal`/`nonzero`/`zero`）、向主窗口发 `tavotto:engine-exited`、可经 `current_engine_exit` 回读。
- **`restart_engine`。** 关旧句柄 → `Sidecar::start`（端口记忆）→ 新 nonce → 导航，与首启共用 `boot_engine`；`AppState.port` 随之可变（不再是 `OnceLock`）。仅主窗口；远程实例窗口无此权限。
- **`session-state.json`**（`app_config_dir()`）：`running` / `clean` + 版本 / 启动时刻（+ 引擎退出类型），setup 读旧值后写 `running`，`RunEvent::Exit`（sidecar 收掉之后）写 `clean`；`take_previous_exit` 取走即清空。绕过 `Exit` 的退出路径（Windows 更新器装包前的 `process::exit(0)` 经 `on_before_exit`、e2e 更新口）先写 `clean`。上文「退出（正常）」「退出（壳崩溃/被 kill）」两条不变。
