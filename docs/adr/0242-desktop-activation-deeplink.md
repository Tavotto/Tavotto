# ADR 0242：桌面应用链接一键激活（`tavotto://activate`）

日期：2026-12-15 · 状态：**Proposed**
编号：0242，已用 `adr-reserve.py` 预留。
相关：[0002](0002-tauri-desktop-shell.md)（桌面壳）、[0008](0008-unified-local-session-auth.md)（会话认证）、[0193](0193-paid-edition-license.md)（激活码形状）、
[0198](0198-closed-source-pro-extension.md)（Pro）。`docs/rules/desktop/remote-window-and-handoff.md`（单实例 argv 转发）。

## 问题

买到激活码的用户要做三件事：复制码、打开 Tavotto、找到「Pro」入口粘进去。官网激活码页（`/premium/code/#TVK-…`）已经有码，却只能让用户自己搬运。
希望官网页上多一个「在 Tavotto 中激活」按钮：点一下，桌面应用被叫起来、Pro 页打开、码已填好。

## 决定

### 一、链接形状与威胁模型

`tavotto://activate?code=TVK-XXXX-XXXX-XXXX`。

- scheme 固定 `tavotto`；host 只认 `activate`——**只接受这一个动作**，其他 host / 路径一律丢弃（以后要加动作另开 ADR）。
- `code` 严格校验：`TVK-` + 三段、每段 4 位 `[0-9A-Za-z]`（大小写不敏感，统一转大写）。不合形状、缺失、重复出现、带用户信息 / 端口的链接整条丢弃；
  除 `code` 外的参数、片段一概忽略、不传给前端。字母表（Crockford）不在这里判：与 `CodeCapsule.normalizeCode` 一致，认不认是服务端的事。
- **只预填，不自动提交**。链接是任何网页都能发出的外部输入；若到达即联网激活，恶意页面就能替用户把码绑到这台电脑上（占名额）。
  所以链接只把码放进格子，用户看到格子里的码、再点一下「激活」才联网。这一条是整个方案的安全前提，不因「少点一下」放松。
- 不绕过任何认证：链接不带会话；前端预填走的仍是现有 `/api/license/activate`（会话认证照旧，ADR 0008）。
- 隐私：激活码是凭据。壳与前端**都不把码写进日志 / 诊断 / 遥测 / 事件载荷**；壳→前端的事件不带码（见三），码只在 `take_pending_activate` 的返回值里出现一次。

### 二、壳（Rust）

- 解析的唯一出处：`src-tauri/src/main.rs::parse_activate_url()`，输入任意字符串、输出 `Option<String>`（规整后的 `TVK-XXXX-XXXX-XXXX`）。
  前端 `web/src/lib/activateLink.ts::parseActivateCode()` 是同源镜像（页面侧再校一遍，防纵深），两侧同读 `tests/golden/activate_link_vectors.json`。
- 到达路径三条，汇到同一个槽：
  1. **Windows 冷启动 / 已运行**：系统把 URL 作为 argv 交给 `Tavotto.exe`。冷启动读 `std::env::args()`；已运行则被单实例插件拦下、argv 转发给现有进程（与 `--open` 同一条通道，不另起第二个进程）。
  2. **macOS**：`RunEvent::Opened { urls }`（冷启动与已运行都走它；macOS 不会为此再起第二个实例）。
  3. 任何路径解析失败 = 静默丢弃，不弹窗、不记码。
- 槽：`AppState.pending_activate: Mutex<Option<String>>`，新到的覆盖旧的。入槽后聚焦主窗口，并向主窗口发**不带载荷**的事件 `tavotto:activate-pending`。
- 前端用命令 `take_pending_activate`（只许主窗口；读一次即清空，与 `take_previous_exit` 同形）取码。为什么不直接把码放进事件：冷启动时页面还没加载、事件会丢；
  「事件 = 提醒，命令 = 取货」让冷启动（页面挂载时取一次）与已运行（收到提醒时取一次）走同一条路径。引擎重启 / 页面重载后槽里没取走的码仍在，不丢。
- ACL 三处：`build.rs`（`take_pending_activate`）、`capabilities/main.json`（`allow-take-pending-activate`）、`generate_handler`。远程实例窗口**不给**。

### 三、注册 scheme

- **Windows（NSIS，`installMode: currentUser`）**：`windows/installer.nsi` 安装段写 `HKCU\Software\Classes\tavotto`（`URL Protocol`、`DefaultIcon`、`shell\open\command` = `"$INSTDIR\Tavotto.exe" "%1"`）；
  每次安装 / 覆盖安装 / 应用内更新（passive）都重写，所以安装目录变了也跟着改。卸载段只在 `shell\open\command` 仍指向本安装目录时删整个键（别人接管了就不动）。
  不引入 `tauri-plugin-deep-link`：它在 Windows 上只是写同样的注册表、在 macOS 靠 Info.plist，而取 URL 我们已有单实例 argv 与 `RunEvent::Opened`，多一个 crate 只多一份依赖面。
- **macOS**：`src-tauri/Info.plist` 加 `CFBundleURLTypes`（`CFBundleURLName` = bundle id，`CFBundleURLSchemes` = `tavotto`），Tauri 打包时合并进 `.app`；LaunchServices 在首次运行 / 拖进「应用程序」时登记，卸载（删 .app）后系统自行清理。
- **MSIX**：Tavotto 自己不发 MSIX 包（`msix_breakaway.rs` 处理的是被 Codex 的 MSIX 宿主拉起的情形），无需 `windows.protocol` 扩展。
- **Linux / 浏览器模式**：不注册、不处理（桌面壳之外没有这条链接的接收方）。
- 未装 Tavotto 时点链接：浏览器无反应或提示「没有应用可打开」。官网因此保留「复制激活码」，按钮是次要入口。

### 四、前端

- `lib/desktop.ts` 加 `onDesktopActivate(handler)`（订阅 `tavotto:activate-pending`，并在订阅时先取一次）与 `takePendingActivate()`；唯一桌面感知点不变。
- `lib/activateLink.ts`：`parseActivateCode`（校验）+ `receiveActivateLink(raw)`（决定怎么办）。App 挂载时订阅；同一函数也听 `window` 的 `tavotto:activate-link` 事件（`detail.code`），
  它只是浏览器 e2e 里模拟「链接到达」的接缝，过的是同一道校验。
- `receiveActivateLink` 的规则：
  - 形状不对：丢弃。
  - 授权入口没开（`status.enabled === false`，`PRODUCTION_LIVE` 关）：丢弃，Pro 页根本不存在。
  - 已激活 / 买断 / 过期 / 失效中（不是「没有激活」）：**不覆盖、不预填**；只把 Pro 页打开给用户看当前状态。
  - 其余（`none` / `revoked`）：`licenseStore.prefill = code`，`uiStore.proOpen = true`。
- `LicenseRow`（Pro 页那一份，`autoEnter`）消费 `prefill`：展开胶囊、把码填满、**这一次不自动提交**（`CodeCapsule` 的 `holdSubmit`，用户改动任何一格即恢复正常的「填满自动提交」），
  右侧出主按钮「激活」并把焦点落在它上面；回车同样等于点它。消费后立刻清掉 `prefill`。
- 新界面文案：沿用现有 `settings.license.action.activate`（「激活」/ Activate），不新增文案。

### 五、不做

- 不做「应用没装时的引导」（链接对没装的用户只是无反应；是否在官网按钮旁加一行很淡的说明，由官网 PR 的待定项决定）。
- 不做自动提交、不做「点击后弹出确认」——格子里已填好的码就是确认。
- 不做其他动作（`tavotto://open` 等）：链接面越小越好。
- 不改 `tavotto run` / `--open` 的任何行为。

## 后果

- 新增外部入口（任何网页可以拉起 Tavotto 并预填一个码）：`risk:high`。残余风险是用户被诱导点「激活」绑上别人的码——与用户手输别人给的码同级，名额与撤销由服务端治理。
- 同源对：`parse_activate_url` ↔ `parseActivateCode`，golden `tests/golden/activate_link_vectors.json`，Rust 单测与 vitest 各跑一遍。
- 真机未验（需 Windows / macOS 真机装包后点链接）：见 PR 描述。
