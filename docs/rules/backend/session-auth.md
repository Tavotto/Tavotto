# 会话认证（ADR 0008，勿破坏）

> 原文出自 `src/tavotto/AGENTS.md`「会话认证（ADR 0008，勿破坏）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_browser_auth.py`、`scripts/smoke_app.py` 的 401 硬断言

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 230
改到: `security.py`、`session_client.py`、任何新端点
主题: 会话认证（ADR 0008） → `session-auth.md`
必守要点: 旁路只有三个；用户可控的路径碰文件系统 / 子进程前只经 `app.safe_resolve` / `projectenv.contained_path`
-->

**会话认证在 `src/tavotto/security.py`，桌面与浏览器模式共用一道边界**
（2026-08-21，1.0 审计的 P0 修复）：一次性 nonce →
`POST /api/session/bootstrap` → HttpOnly + SameSite=Strict cookie，
Host 只认 `127.0.0.1:<port>`、带 Origin 必须同源，`/`、`/assets/*`、
`/api/version`、bootstrap/relaunch 之外全部 401 兜底。浏览器模式的 nonce
在落地 URL 的 fragment（`#dnonce=`），另写 0600 的本机凭据文件
（`engine/session_client.py`，**纯标准库**——Flask 父进程与 handoff 都
import 它）：本机 CLI/冒烟凭 `X-Tavotto-Auth` 头直连，二次启动/交接凭
`/api/session/relaunch` 换新 nonce（实例复用 = 安全的 token 交接）。
**桌面 sidecar 不写完整凭据**（nonce 只经 stdin），只写一份 scoped 只读的
`handoff-status-<端口>.json`（0600，`SessionState.status_token`，ADR 0008 2026-10-16 修订、ADR 0131 §六）：
guard 只在 `GET /api/handoff/render-status` 上认它，带去任何其它端点（含 relaunch）一律拒；
**新增类似的 scoped 凭据必须同样“按路径+方法限定、与主 secret 无关”**，别把它做成第二个通用 token。
**登录请求没送到不等于凭据已用掉**（2026-12-22）：连接断开（没有任何响应）时页面用同一枚 nonce 最多再试三次；
服务端 `redeem` 在锁内核对并作废，同一枚至多兑换一次，已兑换的重试得 403，再由 ping 判断 cookie 是否落地。
迟迟没有回应的不自动重发（中止会丢掉那份 cookie）；会话失败页的「重新加载」先把服务端没答复过的 nonce 放回 fragment
（`desktop.restoreUnspentCredential`）。**不要**为此在服务端给 nonce 加「短窗口内可重复兑换」。
**旁路只有三个**：pytest 的 test_client（无状态天然旁路）、
`--insecure-no-auth` / `TAVOTTO_INSECURE_NO_AUTH=1`（vite dev proxy、
e2e、手工 curl；启动时打印警告；**发行构建拒绝启动**，只有源码与 CI 验收构建放行，ADR 0008 2026-12-11 修订）。看护 `tests/test_browser_auth.py` +
smoke_app 的「未认证必须 401」硬断言——**别再让任何新端点绕过 guard**。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- nonce → bootstrap → HttpOnly cookie
- **用户可控的路径**（请求 / 注册表 / 设置里来的）碰文件系统或子进程之前只经两个净化器——`app.safe_resolve`（面板 id）与 `projectenv.contained_path`（项目内任意候选，realpath + `startswith(root + sep)`），sink 用的必须是它们**回的那一条**
  - 例外有两类。第一类：**用户亲手选的输出文件夹**（项目设置 `export_dir` / `backup_dir`，投稿核对的投稿文件夹 `engine/submissionreport.target_folder`）。它们本来就在项目外，信任是「用户自己选的位置」这一档（投稿文件夹另要求绝对路径、建得出来、是可写目录）；写进去的**文件名**一律先过导出的文件名规则（`exportreq.check_filename`，不许带路径分隔），sink 用的是 `folder / 名字`。
  - 第二类：**用户亲手选的数据文件夹**（只读，`engine/datalink.link`，ADR 0178 修订 2026-12-10）：只收绝对路径、已存在、与项目互不包含的目录；选定之后的每次读取都经 `datalink.resolve()` → `contained_path` 钉在该文件夹内，不往里写；关联接口不在 MCP / 插件工具里。
- 守卫要写成静态分析认得的 barrier 形状（`== root` 与 `not startswith` 分开两段），否则 CodeQL `py/path-injection` 照报

- **「人在页面上点了」只认会话 cookie（ADR 0127 修订 2026-10-30）**：本机凭据头（`X-Tavotto-Auth`）能过 guard，但**不等于用户在页面上点了**。
  需要「用户确认」的动作（目前只有准备会话的 `confirm_native_run`）用 `app._page_authenticated()` 区分：cookie 有效且请求不带本机凭据头；
  无会话状态（测试 / `--insecure-no-auth`）fail closed。「允许并运行」点过之后按项目 × 脚本记住（ADR 0127 修订 2026-12-18）：记录只由这一个动作写；有记录时回退仍要求**这次运行的认领**也是 `_page_authenticated()`（`_Attempt.page`），记录顶替的是点击、不是「人在页面上」。持有凭据文件的同用户进程可经 relaunch 换 cookie——它本来就有同用户权限，这道闸防的是 MCP / AI 工具链，不是它。

## 确认卡的回答（2026-12-22，ADR 0008 同日修订）

要用户点头的卡片，批准只认**发起任务的那个浏览器登录**：会话 cookie、不带 `X-Tavotto-Auth`、登录标识相同（同一浏览器续签沿用标识）。
拒绝 / 跳过任何页面登录都可以；别的登录的拒绝结束整个会话（发起的登录拒绝只拒这一步）。会话 cookie 的名字带端口（cookie 不分端口，同名会让两个实例互相顶掉登录），读写都经 `security.cookie_name` / `session_cookie`。用 `app._card_login()`（发起时记下）与 `app._card_answer_allowed()`（回答时比），新卡片接同一处。
边界：防模型直接调用工具，不防被运行的代码。看护 `tests/test_browser_auth.py::test_confirm_card_needs_the_browser_login_that_started_it`。
