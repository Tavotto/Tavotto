# 页面加载失败页

> 这里是这一主题规则的**唯一全文**；`src-tauri/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。

<!-- agents-route
sheet: src-tauri/AGENTS.md
order: 35
改到: `src-tauri/src/page_failure.rs`、`page_failure_win.rs`、`shell/page-failed.html`、`capabilities/page-failed.json`
主题: 应用页没加载出来 / 页面进程没了时的失败页 → `page-failure.md`
必守要点: 判定只在 `page_failure::Machine`；接手过且引擎还在就不许从这里重启；不给 `rescue_*` 权限；日志只写闭集码
-->

- **与救援页是两件事**：救援页（`rescue-page.md`）管「引擎没起来、从未导航到应用页」；这一页管「已经导航到应用页之后，页面自己没出来」。
  此时 `RescueState.entered` 已经置位、救援命令一律拒绝——不改那条语义，也不给这一页任何 `rescue_*` 权限。
  HTML 已经到了但脚本没起来归 `web/index.html` 的开机看门狗。
- **判定只在 `page_failure::Machine`**（纯函数，有单测）：
  页面接手之前失败（导航失败，或进程没了）自动重试一次，再失败显示 `load`；用户重新加载后再失败显示 `again`；接手之后进程没了显示 `crash`。
  **macOS 先静默重新加载一次**（`SILENT_RELOADS`，维护者 2026-12-22 定），再停止才显示：额度在每次启动引擎、用户亲手重新加载时给，页面接手**不**回填，否则会一直静默重载。
  「文档到了」不回填重试额度，只有页面接手才回填——否则「加载完、进程又死」会无限重试。
  同一次失败可能先后报导航失败与进程退出两个事件，只算一次。
- **「接手」= 前端来 arm 关窗闸或退出闸**（`note_page_mounted`）。这两道闸在界面挂载后才 arm，用户能编辑一定在它之后。
  `ever_mounted` 只进不出，引擎重启也不清。
- **「重新启动」只在 `again` 上，且从未有页面接手过、或引擎已经自己退出时允许**（`may_restart`，点击那一刻壳里再核一次，不靠页面藏按钮）。
  引擎都没了，重新加载不可能成功，所以接手过的会话这时也落到 `again`；引擎还在就回到 `load`，不落到一颗按了会被拒绝的按钮上。重启的次序与 `rescue_retry` 相同：收 sidecar → 写 clean → `restart()`，出口登记在 `exit_guard_tests.rs`。
- **信号来源**：Windows 旁听 WebView2 的 `NavigationStarting` / `NavigationCompleted` / `ProcessFailed`（`page_failure_win.rs`）。完成事件不带地址，
  所以在开始事件里认出应用页、记导航号，完成时按号对；用户取消（`OPERATION_CANCELED`）与被取代的导航不算失败。只认渲染进程退出；
  「无响应」不算退出；浏览器进程整体退出时这个窗口显示不了任何页面，只记日志。macOS 只有内容进程终止一个信号，没有导航失败；
  这个回调装上就顶掉 Tauri 默认的自动重新加载，所以远程实例窗口与壳自带页面要自己 `reload()`。Linux 没有对应回调，不接。
- **去应用页与去失败页都用 `navigate`，不用 `eval`**：页面进程没了时脚本不会执行。事件回调里不直接导航、不写盘，挪到别的线程再排回来。
- **重新加载用当前引擎的落地地址**（`Landing`，含 nonce）。nonce 已兑换时页面得到 403 后会再问一次 ping，会话 cookie 还在就照样进。
  一次性的交接请求（`?open=`）只在从未接手过时重放。
- **页面没了就放开关窗闸与退出闸**（`release_page_gates`），否则失败页上点关闭要白等看门狗；新页面挂载后会重新 arm。
- **命令只许主窗口、且当前就在这一页上**（`rescue::shell_page` 整串比对，ACL 之外再查一道）；capability 是独立的 `page-failed.json`（`local`、无 remote）。
- **日志**：`[page] <原因码> detail=<WebView2 枚举名> action=<retry|load|again|crash|none>`，追加进 `sidecar.log`（失败页「日志文件」指的那一份；发行版的壳没有控制台）。
  不写地址、nonce、路径；不进上传的启动诊断。
- 看护：`page_failure.rs` 单测、`tests/test_desktop_page_failure.py`、`web/src/lib/pageFailedPage.test.ts`、`tests/test_desktop_i18n.py`；
  真机 `tests/desktop_windows/test_page_failure.py`。
