# 桌面感知与更新

> 原文出自 `web/AGENTS.md`「桌面感知与更新」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`lib/desktop.test.ts`、`hooks/menuActions.test.tsx`、`components/UpdateNoticeDialog.test.tsx`、`store/updateStore.test.ts`

<!-- agents-route
sheet: web/AGENTS.md
order: 270
改到: `lib/desktop.ts`、`hooks/menuActions.ts`、`lib/updateNotice.ts`、`UpdateNoticeDialog`
主题: 桌面感知与更新 → `desktop-and-update.md`
必守要点: 组件不得直接 import `@tauri-apps/*`；只查一条更新通道；菜单转发与键盘同一个让位判据
-->

- **前端唯一桌面感知点是 `web/src/lib/desktop.ts`**：组件不得直接 import
  `@tauri-apps/*`；每个能力都有浏览器回退（vitest 看护）。菜单事件 id 与
  `src-tauri/src/main.rs` 严格同源（`tavotto:menu`）。
- **菜单转发只有一个分派点 `hooks/menuActions.ts` 的 `runMenuAction()`**（2026-09-26）：
  每一条都落到键盘 / 顶栏 / 命令面板 / 属性页已经在调的那个函数上，不新增能力。
  菜单加速键可能先于 keydown 截获按键（Windows 一定如此），所以挂了加速键的几条与
  `useKeyboard` 问**同一个**让位判据 `yieldsCanvasShortcuts()`——焦点在输入框 / 对话框里
  时 ⌘D / ⌘0 / ⌘1 / ⌘± 什么都不做，⌘S 照存。不带修饰键的前端键位（Delete、?、工具字母）
  **不挂**菜单加速键：挂上等于输入框里打不了那个字。看护 `hooks/menuActions.test.tsx`
  （逐键比「按键」与「菜单转发」的效果，画布那一格必须真的有效果）。
- `checkUpdateOnStartup()` 按 `isDesktop()` 只查一条更新通道（桌面归 Tauri，
  浏览器归 `/api/update/*`）。壳侧细节见 `src-tauri/AGENTS.md`。
- **桌面更新经壳的自有命令，不直接用 `@tauri-apps/plugin-updater`**（ADR 0121）：`checkDesktopUpdate` →
  `desktop_update_check`（带 `uiLang`），`installDesktopUpdate` → `desktop_update_install`（`Channel` 收
  Started/Progress/Finished，换来源重下时 `Started` 再来一次、进度归零），返回实际来源。来源顺序、回退、
  超时全在 Rust 侧（`app_update.rs`），前端不重算（2026-11-05 起检查与下载的来源可以不同：大陆环境镜像答检查、GitHub 先下载，
ADR 0121 §九；前端拿到的 `source` 仍是实际下载来源，只进「技术详情」）。错误是 `DesktopUpdateError`（稳定 `code` + 逐来源
  `attempts`），**壳回的字符串不当句子显示**。来源（镜像 / GitHub）与失败记录**只进「技术详情」折叠区**
  （`updateStore.desktopSource` / `desktopAttempts`），不新增横幅、不进主文案。看护 `lib/desktop.test.ts`、
  `store/updateStore.test.ts`、`components/settings/updateStates.test.tsx`。
- 桌面壳启动时，非空的 `TAVOTTO_NO_UPDATE_CHECK` 由主窗口注入为布尔值 `__TAVOTTO_NO_UPDATE_CHECK__`。
  `checkUpdateOnStartup` 即使取不到偏好也遵守它，跳过启动时的查新、下载与插件联网更新。
  本地技能同步照常，手动检查与偏好写入不受影响。没有标记的旧壳照常检查。
- **手动检查失败先自动重查一次**：`checkDesktop({ retry: true })`（设置里的「检查更新」按钮、菜单、`fetchNewerDesktopBuild` 即版本过新横幅）失败后等 `MANUAL_CHECK_RETRY_MS` 静默重查一次，仍失败才写 `desktopError` / 报 `docBanner.updateCheckFailed`；后台检查（`checkUpdateOnStartup`）不传 `retry`、失败不弹提示。仍只查一条更新通道。看护 `store/updateBackground.test.ts`。
- **后台自动下载 + 「新版已就绪」胶囊**（2026-11-04，ADR 0121 §八）：偏好 `status.auto_download`（后端用户配置，默认开；
  `autoDownloadOn()` 只认后端明确回报的 true，取不到按关）。开着时 `checkUpdateOnStartup()` 先取偏好、再 `checkDesktop()`、
  再 `downloadDesktopInBackground()`；`pendingUpdateNotice` 的 `desktopAutoDownload` 让询问框让位；下好 → `desktopReady`，
  顶栏 `DesktopUpdateChip`（形态同 `BuildMismatchChip`）→「现在重启」= `restartNow()`（`installDesktop` 用壳里已下好的包，再 relaunch）。
  后台失败静默（不写 `desktopError`）。**进度节流**在 `desktop.ts` 的 `makeProgressHandler`（前台安装与后台下载共用）：Started /
  Finished 立即发，Progress 只在比例变化 ≥0.5% 或距上次 ≥100 ms 时发。看护 `store/updateBackground.test.ts`、
  `components/desktopUpdateChip.test.tsx`、`components/settings/updateAutoDownload.test.tsx`、`lib/desktop.test.ts`。
- **查到新版怎么说出口**（2026-09-12）：启动时弹一次 `components/UpdateNoticeDialog.tsx`
  （与 `TelemetryConsentDialog` 同一层挂载，项目选择页与工作区都有）；「该不该弹、弹什么」
  只在 `lib/updateNotice.ts` 判——桌面只看 `desktopUpdate`（桌面模式 `status` 可能一直
  是 null）、pip/pipx 给「立即更新」、源码检出只把命令写在框里。**每个版本只问一次**：
  「稍后」与 × / Esc 都按版本记（localStorage `tavotto.update.dismissed`），更新的版本
  才再弹；「⋯」上的圆点不受它影响。**让位给更急的框**：遥测同意在问、`tavotto run`
  交接确认在等时不弹。框里**没有**第二套升级逻辑，三个通道的按钮全部落到 `updateStore`
  既有的 action 上，下载 / 升级中 `busy` 锁住关闭。**页脚不随进度撤掉**（2026-10-07 设计审计 §10.2）：
  进行中同一副按钮原位置灰，主按钮上写进度（「正在下载 42%」）；失败是一条危险 `Notice` + 收起的「日志」；
  发行说明（markdown）经助手同一份 `ai/Markdown` 渲染（不开裸 HTML）；Esc = 稍后。
- **更新内容按语言分组（ADR 0232 §四，2026-12-21）**：`checkDesktop` 查到 `hasNotes` 的新版就不等待地调
  `fetchDesktopUpdateNotes`，回来时**核对候选版本**再放进 `updateStore.releaseNotes`（换版本 / 无新版即清掉）。判据全在
  `lib/releaseNotes.ts`（纯函数）：界面 `zh*` 读 `zh-CN`、其余读 `en`，单条缺语言只这一条回退；组序 升级前须知 → 新功能 →
  改进 → 修复，安全修复置顶在修复组并标「安全」；多版合并时每条标版本。组名与「安全」取自日志 `labels`（与日志同语言）。
  画面统一走 `components/ReleaseNotes.tsx`（弹窗与「设置 → 更新」共用，升级前须知默认展开、其余收起带条数，高度由外框
  限定、不撑大卡片）；任何取不到 / 形状不对都**静默退回** `notes` 双语摘要。看护 `lib/releaseNotes.test.ts`、
  `store/updateReleaseNotes.test.ts`、`components/UpdateNoticeDialog.test.tsx`。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 每个版本只问一次、让位给更急的框
