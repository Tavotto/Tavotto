# ADR 0008：浏览器模式与桌面模式共享同一道本地会话认证

日期：2026-08-21　状态：已实施

## 背景（1.0 发布门禁审计确认的 P0）

桌面 sidecar 自 ADR 0002 起就有完整认证（一次性 nonce → HttpOnly cookie +
Host/Origin 校验 + 401 兜底）；浏览器/PyPI 模式却是**无认证的 localhost 应用**，
而它暴露的不是只读预览，而是目录浏览、项目打开/创建、布局与自动保存写入、
**写回源文件**、AI CLI 调用这类高权限能力。ADR 0002 定义的威胁模型（本机
其他页面/进程访问 loopback、drive-by localhost、DNS rebinding）对两种模式
同样成立——「桌面有认证、浏览器明确旁路」是审计确认的 P0 发布阻断项。

## 决定

**浏览器模式与桌面模式共享同一个安全中间件（`src/tavotto/security.py`），
差别只是「谁负责拉起窗口、nonce 怎么交接」，而不是「是否需要认证」。**

- `SessionState`（原 `desktop.DesktopState`，后者现为别名）泛化为：
  多枚一次性 nonce（relaunch 交接用，带 TTL）+ 有界的多 token 并存
  （两个浏览器上下文不互顶）+ 可选的本机 API secret。
- bootstrap 端点泛化为模式无关的 `POST /api/session/bootstrap`
  （`/api/desktop/bootstrap` 保留为同一处理器的兼容别名）；nonce 只允许
  兑换一次，随后签发 `HttpOnly; SameSite=Strict` cookie。
- 所有 `/api/*`、素材、导出、SSE、渲染图片路径默认拒绝未认证请求
  （401 `session_auth_required`）；公共面收敛到首屏 HTML、`/assets/*`、
  `/favicon.ico` 与 `/api/version`（实例探测的判据，只回版本号）。
- Host 只认 `127.0.0.1:<port>` 一种写法（堵 DNS rebinding 与 localhost
  花式拼写）；带 Origin 的请求必须严格同源。
- 浏览器模式启动：`main()` 生成 256-bit nonce，落地 URL 以 fragment 携带
  （`#dnonce=…`，fragment 不进 HTTP 请求行与访问日志）；前端
  `bootstrapDesktopSession()` 本来就是模式无关的，原样复用。
- cookie 参数按模式定：桌面是会话级（窗口即进程）；浏览器带
  Max-Age=30d（服务器常驻、浏览器会整个重开）。token 只在进程内存里，
  服务器一重启即全部作废——Max-Age 不是把有效期放宽的许可。

### 本机进程凭据（`engine/session_client.py`，纯标准库）

浏览器模式启动时把随机 secret 写进 `data_dir()/session/port-<端口>.json`
（目录 0700、文件 0600，退出删除）。**能读这份文件的进程本来就能读用户的
任何文件；网页（含 DNS rebinding 页面）读不到**——这是「同一用户的本机
进程」的身份证明，安全边界没有放宽。持有者两条路：

1. 请求头 `X-Tavotto-Auth: <secret>`——CLI 冒烟、`tavotto open` 交接的
   `/api/projects/open`、开发者手工 curl 都走这条（`handoff._http_json`
   自动附带）。
2. `POST /api/session/relaunch {"secret"}` 换一枚新的一次性 nonce——
   「已有实例在跑，把浏览器指过去」因此是一次**安全的 token 交接**
   （审计要求第 10 条），不是裸探测端口后直接开地址。

### 桌面模式的差异（全部保留）

- nonce 经 stdin 管道交接（环境变量对同用户进程可见），**不写**磁盘凭据
  文件——桌面的实例复用由壳的单实例 argv 转发负责，不需要 relaunch。
- `/api/session/relaunch` 在桌面模式回 404。

### 显式旁路（开发专用）

`--insecure-no-auth` flag / `TAVOTTO_INSECURE_NO_AUTH=1`：不装
`SessionState`，guard 全放行，启动时打印明显警告。用途只有三个：
vite dev proxy（Origin 是 `localhost:5173`，严格同源过不了）、Playwright
e2e（测界面行为，多标签页用例与 cookie 手续互相绞）、手工 curl 调试。
pytest 的 `test_client` 天然无状态即旁路，行为与从前零差异。

## 与审计最低验收标准的对照

审计 §4.3 的 10 条中 9 条照单实现；唯一刻意偏离是第 2 条的「动态 loopback
端口」：浏览器模式**保留首选端口 5089 +占用顺延**。理由：安全性质由认证
交付（每个请求都要 256-bit token 的 cookie 或本机凭据，Host/Origin 钉死，
端口可猜与否不再影响攻击面）；固定首选端口是实例复用（`resolve_port` /
`tavotto open` 交接探测）与既有工作流的基础，换成动态端口要把发现机制
整个重写、收益为零。fragment 一次性 nonce（第 2 条后半）照常。

## 验收

- `tests/test_browser_auth.py`：默认 deny（读写端点各一组）、DNS rebinding
  Host 矩阵、跨源拒绝、nonce 重放、伪造 cookie、本机凭据头、relaunch 交接
  一次性与多会话并存、凭据文件 0600 与退出清理、旁路档回归。
- `tests/test_desktop_sidecar.py`：桌面路径原有护栏全部保留（更名后同参）。
- `scripts/smoke_app.py`：真产物上**先断言未认证 401、再凭凭据文件继续**
  ——打包链路里认证没生效会当场红，而不是绿着发出去。
- e2e / bench 显式走 `TAVOTTO_INSECURE_NO_AUTH=1`（各自注释了理由）。

## 修订（2026-09-29，[ADR 0108](0108-desktop-stable-origin-and-backend-session-state.md)，issue #715）

桌面 sidecar 的端口**不再每次都变**：优先绑壳记住的端口（被占时本次退回系统分配）。认证边界一个字不改——Host /
Origin 仍只认 `127.0.0.1:<实际端口>` 一种写法（`state.port` 取自真正 bind 上的 socket），端口可猜与否本来就不影响
攻击面（见上文「与审计最低验收标准的对照」）。浏览器模式的 5089 顺延不变。

## 修订（2026-10-16，[ADR 0131](0131-agent-verification-entry.md) 第六节，交接三态）

桌面 sidecar 现在会发布一份**范围受限、只读**的交接状态凭据：`<data_dir>/session/handoff-status-<端口>.json`（目录 0700、
文件 0600、原子写，`{port, pid, token, scope: "handoff_render_status", created}`，退出删除、启动清陈旧）。上文「桌面模式的差异」
里的前两条**原决定不变**：nonce 仍只经 stdin 交接、**不写**会话凭据（没有 secret / nonce 上盘），`/api/session/relaunch` 在桌面仍回 404。
放宽的只有一件事：磁盘上多了一枚 `SessionState.status_token`——256 位随机、与 nonce / 会话 token / api secret 都无关，
guard 只在「`GET /api/handoff/render-status`」上认它，换不到 nonce / cookie，带去任何其它端点都是拒绝。用途仅是让 `tavotto open`
查「某项目某 stem 最近一次渲染成败」。威胁模型与上文同一个论证（能读该目录的同用户进程本来就能读用户的任何文件；
网页读不到；Host / Origin 钉死），泄露的后果仅是看到那一条渲染结论。浏览器模式不变（已有完整凭据文件）。

## 修订（2026-10-18，[ADR 0131](0131-agent-verification-entry.md) 第六节修订，#1154）

上一条修订的 scoped token 边界**一个字不放宽**：它仍只对 `GET /api/handoff/render-status` 有效。新增的显示确认写入口
`POST /api/handoff/display-ack`（重复交接已显示的图时由前端回当前渲染状态）走会话 cookie / 完整 secret，
带 scoped token 去访问是 401（`tests/test_handoff_render_receipt.py::test_ack_rejects_the_scoped_status_token_and_missing_credentials`）。
写入量受 `LEDGER` 的 128 条 / 10 分钟上限约束，确认不绕过它。

## 已捕获图形的 MCP 授权

已认证的桌面页面可针对一张已捕获的 R 图签发本机编辑授权。它属于
`POST /api/native/edit`，绑定项目、脚本、stem、执行 ID 和屏障代次，最多保留一小时。
授权的调用集合为预览 SVG、预览 PNG 和原图导出。服务器使用捕获对象渲染并返回字节，
临时文件由服务端分配。MCP 关闭视图时不会发送释放或结束原 R 会话的请求。

桌面只在用户操作后写出项目和图形对应的 0600 发现文件。凭据与主会话 secret 独立，
只进入本机请求头。MCP 的项目根校验先于文件发现。服务器重新核对内存授权与捕获代次，
因此磁盘里过期或遗留的发现文件不授权访问。

## 修订（2026-12-11）：发行构建不接受 `--insecure-no-auth`

「显式旁路（开发专用）」在官方冻结产物里不再可用：带 `--insecure-no-auth` 或 `TAVOTTO_INSECURE_NO_AUTH=1` 启动一个**发行构建**时，进程在解析参数之后、
任何启动副作用（数据迁移、安装清单、占端口）之前以退出码 2 退出，stderr 一句说明（`app.main`）。判据是 `engine/buildchannel.insecure_no_auth_allowed()`：
源码 / pytest / wheel 放行；发行构建拒绝；CI 的 e2e 验收构建放行——Playwright 夹具（`web/e2e/fixtures.ts`）与 Windows Lab 的 e2e-exe 要在冻结 exe 上用这个旁路，
所以 `ci.yml` 的 `windows-exe-smoke` 在 PyInstaller 步骤声明 `TAVOTTO_BUILD_CHANNEL=acceptance`（验收标记编进 PYZ，正式发行链拒绝它，看护 `tests/test_build_channel.py`）。
桌面壳（`src-tauri`）、`scripts/smoke_app.py`、`scripts/ci/package_smoke.py`、安装后自检都不带这个旁路（后两者主动摘掉该变量）。

## 修订（2026-12-20）端口复用时按会话撤销文件

桌面和浏览器先独占实际监听端口，再发布该端口的凭据文件。文件名、字段、凭据范围及认证入口保持不变。
同一数据目录的发布、旧记录清理、退出撤销共用一把跨进程写锁。先独占创建私有临时文件，改名成功后再清理旧记录。
同一端口切换桌面与浏览器模式时，旧进程即使还在等待 worker 退出，也已不再拥有监听端口。
退出时在锁内同时核对 PID 和本次会话的值，防止延迟收尾或重复的退出回调删掉新会话。
Windows 通过已有的 `procalive` 查询进程状态。交接查询忽略已确认退出的实例，文件年龄不能单独淘汰仍在运行的会话。

读者依旧直接读取原子发布的文件，请求权限始终由服务在内存中核验。锁或文件不可用时，
桌面可继续启动并把外部交接报告为未验证。浏览器不会在正式凭据发布失败时绕过认证。
跨进程串行化仅覆盖使用这把锁的版本，进程在文件操作中被强制终止或系统持续拒绝删除时仍可能留下文件。

## 修订（2026-12-22）：确认卡只认发起任务的浏览器登录

「过得了认证」不等于「用户在页面上点了」（ADR 0127 修订 2026-10-30 已为「允许并运行」立过这条）。AI 修复的确认卡沿用它，并再收一层：

* 回答接口只认会话 cookie，带本机凭据头的请求一律 403（`fix_confirm_other_page`）。
* 会话状态给每枚 cookie 记一个**登录标识**。兑换 nonce 时请求里还带着有效旧 cookie（同一浏览器重新打开）→ 沿用旧标识；否则是新登录。
  刷新、多标签页、「已有实例时再打开浏览器」都不受影响；relaunch 与命令行交接不变。
* 发起任务时记下标识，批准类回答必须来自同一个登录。拒绝 / 跳过任何页面登录都可以：换了浏览器或清了 cookie 的人有出路。
  别的登录点拒绝 / 跳过会**结束整个会话**（只拒一步的话会话仍归原登录、也没法重新发起），之后在本浏览器重新发起即归自己。
* 判据只有一处（`app._card_login` / `app._card_answer_allowed`），新增的确认卡用它，不另写。
* 会话 cookie 名带端口（`tavotto_session_<端口>`）：cookie 按主机不按端口隔离，同名时后开的实例会顶掉先开那个的登录，续接也就断了。
* 没有会话认证（测试、`--insecure-no-auth`）时无从区分，照旧放行。桌面版只有 cookie 一条路，行为不变。
* 需要自动点卡片的脚本（评测工具）先换一个页面登录，发起与回答都用它。

**边界**：确认卡防的是模型直接调用工具，不防被运行的代码。上文的威胁模型不变。
