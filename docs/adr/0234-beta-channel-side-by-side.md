# ADR 0234：测试版独立安装——「Tavotto Beta」与正式版并存

日期：2026-12-07 · 状态：**Accepted（维护者 2026-12-07 定下五项方向并审阅通过全文；实现在 1.0 发布后分四期进行，线上部署逐次经维护者当面确认）**
**不进 1.0：1.0 发布后再做，不申请 1.0 豁免。** 1.0 之前对外发的测试包照旧是正式版身份（见「问题」末段）。
相关：[0121 应用内更新](0121-app-update-source-order-and-fallback.md)（来源编排、验签公钥）、[0193 高级版授权](0193-paid-edition-license.md)（设备密钥）、
[0187 外部审阅](0187-external-review-share.md)（审阅设备密钥）、hostconnect（「接入 AI 编辑器」唯一安装器）、
codexinstall（Codex 插件钉命令）。
本仓库是公开仓库：本文不写云账号标识、密钥位置、资源 id。

## 问题

1.0 收尾时用 `release.yml`（`publish=false`）打了测试包，准备交给维护者本人和外部测试者。安装后发现：
**测试包就是正式版**——名字是 Tavotto，装到正式版的位置，等于把正式版升级成了测试版。原因是仓库里没有「测试版通道」，
应用身份全部写死：

| 共用的东西 | 现在从哪来 |
| --- | --- |
| 应用标识 `com.tavotto.tavotto` | `src-tauri/tauri.conf.json`、`engine/brand.py` 的 `DESKTOP_BUNDLE_ID`、`packaging/tavotto.spec` 的 `bundle_identifier`（严格同源） |
| 名字 `Tavotto` | 同上的 `productName` / `CFBundleName`；界面上是 `web/src/lib/brand.ts` 的 `PRODUCT_NAME` |
| 安装位置 | macOS `/Applications/Tavotto.app`；Windows NSIS 的安装目录与卸载注册项都按 `${PRODUCTNAME}` |
| 设置与数据 | `engine/config.py` 的 `config_dir()` / `data_dir()`，目录名写死 `Tavotto` |
| 壳的数据（窗口状态、前端 localStorage、日志、端口记忆） | Tauri 按应用标识推导的 app_config / app_data / app_log 目录；`engine/handoff.py` 按 `DESKTOP_BUNDLE_ID` 拼日志路径 |
| 单实例 | `tauri_plugin_single_instance`，按应用标识 |
| 自动更新 | `tauri.conf.json` 的 GitHub `latest.json` + `app_update.rs` 的镜像 / 边缘节点清单，都是正式版的 |
| 被外部程序发现 | 安装器与首启维护的**安装清单**（Codex 插件靠它找 CLI）；「接入 AI 编辑器」写进各宿主的 `tavotto` 那一条 MCP |

后果：维护者不能在日常使用的机器上试测试版；外部测试者若已装正式版，也会被覆盖；测试版改过的设置、迁移过的数据，退回正式版时不保证读得懂。

1.0 之前对外发的测试包不受本 ADR 影响：拿到它的人机器上没有正式版，覆盖问题不存在；维护者本人用另一个系统账户或 Windows Lab 试。

## 已定方向（维护者 2026-12-07，「都按推荐」）

1. **数据完全分开**：测试版有自己的设置、数据、日志、窗口状态；不读不写正式版的这些目录。
2. **只在测试版之间自动更新**：测试版只查测试版的更新清单，永远不升到正式版；正式版永远查不到测试版。
3. **测试版默认不改 AI 插件的连接配置**：不写各宿主的 MCP 条目、不装 Codex 插件、不进安装清单。
4. **授权码共用**：在正式版激活的 Pro，测试版直接可用，不占第二个设备名额。
5. **1.0 之后做。**

## 决定

### 一、通道是构建时定死的一个值，运行时只读

- 通道闭集：`stable` / `beta`。**构建时**写进产物（壳：Tauri 配置叠加层；sidecar：打包时生成的只读常量），运行时不从环境变量、命令行、配置文件读，**用户无法把正式版切成测试版或反过来**。
- 源码树运行（`python -m tavotto`、`pnpm dev`）一律 `stable`，开发流程不变。
- 后端只在 `engine/brand.py` 读一次通道，派生出下面所有带通道的值；前端从后端会话信息拿通道，不自己猜（与「Python 不决定界面语言」同一个方向反过来：身份归后端，展示归前端）。

### 二、身份：标识、名字、安装位置

| | 正式版 | 测试版 |
| --- | --- | --- |
| 应用标识 | `com.tavotto.tavotto` | `com.tavotto.tavotto.beta` |
| 应用名 / 安装目录名 | `Tavotto` | `Tavotto Beta` |
| 图标 | 现有 | 现有图标加「BETA」角标（另出图，过 agy 审） |
| 关于页 / 窗口标题 | `Tavotto 1.x.y` | `Tavotto Beta 1.x.y-beta.n` |

- 壳用 `src-tauri/tauri.beta.conf.json` 叠加层改 `identifier` / `productName` / 图标 / 更新地址（先例：`tauri.intel.conf.json`）。`brand.py` 的 `DESKTOP_BUNDLE_ID` 改成按通道派生；**三处同源的看护用例改为按通道逐一比对**，不删。
- **导出格式、项目包格式、文件扩展名、`PACKAGE_KIND` 等一律不带通道**：测试版和正式版的文件互通。`PRODUCT_NAME` 仍是 `Tavotto`；界面显示名另加 `DISPLAY_NAME`（测试版是 `Tavotto Beta`），只用在应用名出现的地方。
- **Windows 安装器**：`PRODUCTNAME` 不同，安装目录和卸载注册项自然分开。要逐条核 `installer.nsi` 里所有按名字找「旧安装」的补丁（`OldMainBinaryName` 一带），**测试版安装 / 卸载绝不碰正式版的注册项和目录**，反之亦然。

### 三、数据：除授权外全部分开

- `config_dir()` / `data_dir()` 的目录名按通道：测试版是 `Tavotto Beta`（Linux 是 `tavotto-beta`）。`TAVOTTO_CONFIG_DIR` / `TAVOTTO_DATA_DIR` 覆盖照旧优先（测试用）。
- 壳的目录随应用标识自动分开；`handoff.py` 等按标识拼路径的地方改用派生值。
- 随之分开、**接受**的后果：
  - 外部审阅的设备密钥在数据目录 → 测试版是另一台审阅设备，免费额度各算各的。
  - 高级版组件装在数据目录 → 测试版第一次用要再下载一次。
  - 匿名统计的安装 id 分开；新手引导、AI 连接（改图助手自己的 API 设置）在测试版里要重新设一次。
- **项目文件仍是同一份**：用户在测试版里打开正式项目，测试版若升级了项目格式，正式版可能打不开——与任何一次「先升级再降级」相同的已知代价。测试版首次打开一个项目时**不额外弹窗**（避免堆文案）；在发给测试者的说明里写清楚。

### 四、授权：唯一共用的一块

- 授权模块（`engine/license.py`）的目录**固定解析到正式版的数据目录**（`<正式版 data_dir>/license/`），与通道无关：同一把设备密钥、同一份令牌，测试版不占第二个设备名额。
- 两个应用可能同时运行、同时刷新令牌：实现前要核 `license.py` 的写入是否「写临时文件再替换」；不是就先改成这样，并补并发写的用例。
- 测试版**不迁移、不删除**授权文件；卸载测试版不影响正式版的授权。

### 五、更新：测试版只认测试版清单

- 测试版的三个来源（GitHub / 国内镜像 / 边缘节点）都换成测试版清单，例如 `…/updater/beta/latest.json`；GitHub 来源指向一个固定的预发布 Release，而不是 `releases/latest`（它本来就不含预发布）。
- 验签公钥不变（ADR 0121「来源只决定从哪下，不决定信谁」）。
- 版本号：`1.x.y-beta.n`。macOS 的 `CFBundleShortVersionString` 只能是数字，构建时按 Tauri 的规则映射，实现时核对；测试版到正式版的「升级」不存在，所以映射只要求测试版之间单调递增。
- **第一期测试版不开自动更新**（清单与发布链路还没搭好时，更新入口显示「测试版请手动下载新包」或直接隐藏，以过 agy 审的为准），第三期接通后再开。

### 六、外部连接：测试版默认不写

- `tavotto hosts connect` / `codex install` 在测试版里**不执行写入**，返回稳定的 `error_code`（暂名 `beta_channel`）；界面上「接入 AI 编辑器」不可点，悬停说明一句（文案先给维护者看）。`hosts list` 照常只读。
- 测试版**不写安装清单**：外部程序（Codex 插件等）只会发现正式版。
- 测试版自己的改图助手不受影响：它的 MCP 只出现在**本次调用**的参数里，不写任何宿主配置（`ai_agents.py` 现有做法）。
- 以后若要让测试版也能接 AI 编辑器，另开修订：宿主里写一条独立的 `tavotto-beta` 条目、接入前先问用户。

### 七、诊断与统计带上通道

诊断包、匿名统计、反馈里加一个 `channel` 字段，便于区分测试版的问题。诊断包契约要同步（发版时的 `ack_diag_contract` 那一项）；只加一个字段，不涉及新的个人信息，隐私说明不改。

## 实施顺序

1. **身份与数据**：通道常量、`tauri.beta.conf.json`、`brand.py` 派生值与同源看护、`config_dir()` / `data_dir()`、授权目录固定、`hosts connect` / `codex install` / 安装清单在测试版不写、关于页与显示名。测试版的自动更新暂时关闭。
2. **构建与验收**：`release.yml` 加 `channel` 输入（默认 `stable`，现有行为不变），产出 `Tavotto Beta` 包；Windows Lab 安装检查加「并存」用例：先装正式版 → 再装测试版 → 两者都能启动、数据目录各自独立 → 卸载测试版后正式版完好、授权仍在，反过来再跑一遍。macOS 同等检查在本机做。
3. **测试版更新通道**：测试版清单的生成与发布（GitHub 预发布 + 镜像 / 边缘节点）。涉及 infra 与线上部署，**每次部署当面经维护者确认**。
4. **诊断 / 统计的 `channel` 字段**。

每期一个 PR，按风险档走评审。

## 后果

- 维护者和测试者可以在日常机器上同时装正式版和测试版，互不覆盖。
- 应用身份从「写死」变成「按通道派生」，三处严格同源要一起改，看护用例同步加强；以后再加通道（如内部 nightly）只需扩闭集。
- 测试版的使用体验与正式版有意不同：要重新设置 AI 连接、不能接入外部 AI 编辑器、第一期不能自动更新。这些都在发给测试者的说明里写清楚。
- 未覆盖：同一台机器上测试版改过格式的项目被正式版打开的问题（见第三节），本 ADR 只记录、不解决。
