# 各宿主的官方依据与生成的配置形状

查证日期 **2026-09-24**；ZCode / WorkBuddy / Trae 于 **2026-09-28** 重查到官方全文或客户端源码，并新增 MiniMax Code（ADR 0109）。证据等级（`HOSTS[...]["evidence"]` 与本表一致，测试对拍）：

- `official_source`：读到了官方文档全文（直接抓取官方站点页面，或官方文档仓库的源文件）；
- `search_snippet`：本次执行环境的出网代理拦了该站点（HTTP 403），只拿到同一官方域名下的
  搜索摘要——**不是逐字引用**，用之前要在能访问的网络上重核；
- 两者都只证明「接入机制存在」，**不证明 Tavotto 已在该宿主实测通过**（那是 `acceptance.md`）。

文档证明不了的字段一个都不加：没有经核实的超时字段就不写超时，没有经核实的 Skill 目录就走
`instruction_fallback`。所有 profile 共用同一份启动描述（绝对路径的 `command` + `args`，
`env.TAVOTTO_MCP_ROOTS`），不用任何宿主变量语法（`${workspaceFolder}`、`${CLAUDE_PLUGIN_ROOT}`、
`!!js` …）——路径已经是绝对的，变量只会引入「这个宿主认不认」的新问题。

| profile | 证据 | 配置落点（stdout 合并到哪） | 顶层 / 条目字段 | 超时 | Skill |
| --- | --- | --- | --- | --- | --- |
| `cursor` | search_snippet | `<项目>/.cursor/mcp.json`（或 `~/.cursor/mcp.json`） | `mcpServers` / `command` `args` `env` | 未核实，不写 | native：`.cursor/skills/` 或 `.agents/skills/`；用户级 `~/.cursor/skills` |
| `zcode` | official_source | `<项目>/.agents/mcp.json`，或 MCP 设置界面 | `mcpServers` / `command` `args` `env` | `timeoutMs`（毫秒） | native：用户级 `~/.zcode/skills` |
| `dsh` | official_source | Cordis patch：`dsh web --patch <文件>`，或 `$DSH_HOME/profiles/<名>/cordis.patch.yml` | `insert` → `@deepseek-ai/dsh-mcp-client` → `serverName` `transport: stdio` `command` `args` `env` | `toolCallTimeoutMs`（毫秒） | native：`.dsh/skills/` 或 `.agents/skills/` |
| `workbuddy` | official_source | WorkBuddy：插件 → MCP Server → 配置 MCP | `mcpServers` / `command` `args` `env` | 无按服务器字段（CLI 用 `MCP_TOOL_TIMEOUT`），不写 | instruction_fallback |
| `claude-code` | official_source | `<项目>/.mcp.json`（project 作用域） | `mcpServers` / `type: stdio` `command` `args` `env` | `timeout`（毫秒，≥1000） | native：`.claude/skills/` 或 `~/.claude/skills/` |
| `claude-desktop` | official_source | `claude_desktop_config.json`（macOS `~/Library/Application Support/Claude/`，Windows `%APPDATA%\Claude\`） | `mcpServers` / `command` `args` `env`（Windows 另加展开后的 `APPDATA`） | 无该字段 | instruction_fallback |
| `trae` | official_source | 一键链接 `trae://` / `trae-cn://`；MCP 窗口 → 手动添加；或 `<项目>/.trae/mcp.json` | `mcpServers` / `command` `args` `env` | `env` 里的 `START_MCP_TIMEOUT_MS` / `RUN_MCP_TIMEOUT_MS`（毫秒，字符串） | native：`.trae/skills/`（全局国内版 `~/.trae-cn` 官方，国际版 `~/.trae` 待验） |
| `vscode` | official_source | `<项目>/.vscode/mcp.json` | **`servers`** / `type: stdio` `command` `args` `env` | 无该字段 | native：`.github/skills/` 或 `.agents/skills/`；用户级 `~/.copilot/skills` |
| `minimax-code` | official_source | `<项目>/.mcp.json`（mcode 会话主目录，不向上找） | `mcpServers` / `type: stdio` `command` `args` `env` | `timeout`（毫秒） | native：`.agents/skills/` `.claude/skills/` `.minimax/skills/` |

工具超时的唯一出处是包里 Codex 配置的 `tool_timeout_sec`（1800 秒）；有经核实字段的
宿主按单位换算（DSH / Claude Code / ZCode / MiniMax Code 都是毫秒 → 1 800 000；Trae 写进 `env`，启动超时同样由
`startup_timeout_sec` 换算）。Codex 的这份配置自 ADR 0109 起叫 `codex.mcp.json`（由 Codex 清单的
`mcpServers` 指向）——插件根不再有 `.mcp.json`，因为 Claude Code / ZCode / WorkBuddy / MiniMax Code 都会自动读那个名字。Codex 的字段名（`tool_timeout_sec`、
`startup_timeout_sec`、`env_vars`、`cwd`）不抄给任何别的宿主。

## 逐家说明

### Cursor（search_snippet）

- 来源：<https://cursor.com/docs/mcp>、<https://cursor.com/docs/skills>（摘要）。VS Code 官方文档的
  「MCP 配置发现」表也独立列出 Cursor 的 `.cursor/mcp.json` / `~/.cursor/mcp.json`。
- stdio 字段 `type` `command` `args` `env` `envFile`；插值 `${env:NAME}` `${workspaceFolder}` 等（我们不用）。
- Skill：项目 `.agents/skills/`、`.cursor/skills/`；用户级官方 `~/.cursor/skills`，另读 `~/.agents/skills`、`~/.claude/skills`、`~/.codex/skills`
  （2026-11-06 核实）。桌面「接入」写 `~/.cursor/skills/tavotto-figure/`。**待验**：同时接入 Claude Code 时 `~/.claude/skills` 里的同名技能会不会出现两份。
- MCP Apps：未核实，画布一栏 `not_run`。

### ZCode（official_source，2026-09-28 重查）

- 来源：<https://zcode.z.ai/en/docs/plugin>、`/mcp-services`、`/skill`、`/configuration`（全文），以及官方 dmg
  3.14.3 里的 CLI 0.16.9（`Contents/Resources/glm/zcode.cjs`）源码。
- 项目 MCP 配置 `.zcode/config.json`（形状未核实，本工具不生成它）；`.agents/mcp.json` 用
  `mcpServers`，**只在同作用域的 `.zcode` 配置没有定义任何 MCP 服务时才读**（不合并）。条目的超时字段
  **只认 `timeoutMs`**（毫秒；连接与工具调用共用，默认 30 s）——`timeout` 被静默忽略。
- **插件**：清单按 `.zcode-plugin/plugin.json` → `.claude-plugin/plugin.json` → `.codex-plugin/plugin.json`
  找第一个；`${CLAUDE_PLUGIN_ROOT}` 与 `${ZCODE_PLUGIN_ROOT}` 都在 command / args / cwd / env 里替换。
  插件根 `.mcp.json` 会被读，再被清单同名条目**整条替换**（与 Claude Code 同方向）。市场：界面
  Settings → Plugins → Add marketplace，或 `zcode plugins marketplace add <owner/repo|git url|目录> [--sparse <路径>]`
  + `zcode plugins install tavotto@tavotto`；先读 `.claude-plugin/marketplace.json`，`git-subdir` 支持。
  **同一份 Claude 清单直接可装**（ADR 0109），清单里为它加了 `timeoutMs`。市场条目不写 `version`
  （Claude Code 要求版本只在 plugin.json）——ZCode 按条目 `version` 判更新，所以**不会提示有新版**，
  更新要手动 `zcode plugins update tavotto@tavotto`。
- Skill：用户级官方 `~/.zcode/skills`，设置里可逐技能开关（2026-11-06 核实）；桌面「接入」写 `~/.zcode/skills/tavotto-figure/`；SKILL.md 的 `description` 不超过 1024 字符（`tests/test_host_skills.py` 看护）。
- 客户端能力：**不回 `roots/list`**、不声明 elicitation、不渲染 MCP Apps；server 进程的 cwd 是工作区目录，
  授权落到 `RootAuthority` 的 cwd 兜底（主目录本身会被拒）。工具结果超过约 50 KB 截断后交给模型。
- 打开项目会连接项目配置里的全部 MCP 服务——不可信仓库里先看 `.zcode/config.json`。

### DeepSeek Harness（official_source）

- 来源：deepseek-ai/deepseek-harness `packages/mcp/mcp-client/README.md`、`docs/config-catalog.md`、
  `docs/user/guide/mcp-memory.md`、`packages/skill/skill-filesystem/README.md`（2026-09-23 的提交）。
- 官方 client 包 `@deepseek-ai/dsh-mcp-client`，**直接 stdio**，不绕经 Codex。`args` 不过 shell；
  `env` 叠在被清洗过的环境上（凭据样式变量与 `DSH_*` 会被剥掉——`TAVOTTO_MCP_ROOTS` 不受影响）。
- `toolCallTimeoutMs` 默认 60 000 ms，导出大图不够，生成时换算成 1 800 000。
- `serverName` 须匹配 `[A-Za-z0-9_-]{1,32}`；工具暴露为 `mcp__tavotto__<原名>`——Skill 按语义找工具，
  不硬编码暴露名。
- 生成的 YAML 不含 `!!js` 标签（**不生成要宿主执行的代码**；本工具也从不读取 / 执行用户的 YAML）。
- Skill 根：`<项目>/.dsh/skills`、`<项目>/.agents/skills`、`$DSH_HOME/skills`、`~/.agents/skills`；
  frontmatter 要 kebab-case `name` + `description`（`tavotto-figure` 满足）。
- **插件 / 能力复核（2026-09-28，deepseek-harness `21638c56`）**：DSH 的插件是 **npm 包（bundle）**，
  `package.json` 里 `"dsh": {"bundle": {"patch": "./cordis.patch.yml"}}`，用 `dsh plugin --profile <名> add <包>`
  （pnpm 转发，也收绝对路径 / git 地址 / tarball）或 Web 的 Plugins 页安装；**不读** `.claude-plugin/`、
  `.codex-plugin/` 或任何 marketplace.json，也不从插件里发现 Skill。bundle 的 `dsh-mcp-client` 行没有
  「本包目录」变量（`${CLAUDE_PLUGIN_ROOT}` 只在 `hooks-claude-code` 里替换 hooks 命令），指向包内
  `mcp/server.py` 要靠 `!!js`——**配置生成器**不生成宿主执行的代码，所以它仍打印 YAML patch。
- **Bundle 形态（ADR 0104，2026-09-28）**：同一份插件目录兼作 npm 包 `tavotto-dsh`（`package.json` 的
  `dsh.bundle.patch` → `dsh/cordis.patch.yml`），装法 `dsh plugin --profile web add
  "git+https://github.com/Tavotto/Tavotto.git#plugin-stable&path:/codex-plugin"`。缺的「包目录」由胶水插件
  `dsh/index.js` 按 `import.meta.url` 算出，作为服务 `tavotto` 提供——与 dsh-web-app 的 `webStartup` 同一个
  做法，补丁里的 `!!js` 只读 `ctx.tavotto` 的字段、没有用户代码。POSIX 上经 `/bin/sh mcp/launch`
  起，不依赖执行位；Windows 上 command 就是 `mcp/launch.cmd`，由 MCP SDK 的 cross-spawn 拼 `cmd /d /s /c`；超时由 Codex 配置（`codex.mcp.json`）的 `tool_timeout_sec` 换算；技能靠第二个 `dsh-skill-filesystem`
  提供者（`providerName: tavotto`、`includeDefaultRoots: false`）进目录；`cwd: !!js process.cwd()` 与 DSH 官方
  MCP 指南同一写法，授权目录 = dsh 启动目录。与 YAML patch 二选一（同名 serverName 后者加载失败）。
  客户端能力：`capabilities: {}`（**不回 roots**，授权只能靠 `TAVOTTO_MCP_ROOTS`，生成器已这样做）、
  不支持 elicitation、不渲染 MCP Apps（只投影文本与图片）；未知字段静默忽略；同名 server 后者加载失败；
  结果超过约 12 500 token 落盘成预览 + 路径；server instructions 上限 32 KiB。

### WorkBuddy（official_source，2026-09-28 重查）

- 来源：<https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide>，以及
  WorkBuddy 5.6.2 自带的 agent 运行时（`app.asar.unpacked/cli`，即 CodeBuddy CLI 2.147.0）与 GUI 主进程源码。
- 手贴配置：WorkBuddy 自己的界面（插件 → MCP Server → 配置 MCP）；不写 `.codebuddy`（另一个产品）或猜一个
  `.workbuddy` 路径。形状 `mcpServers` / `type`（可省，按 `command` 推断 stdio）。不读按服务器的超时字段。
- **插件**：清单按 `.codebuddy-plugin` → `.workbuddy-plugin` → `.claude-plugin` 找第一个（市场清单同序）；
  `${CLAUDE_PLUGIN_ROOT}` / `${CODEBUDDY_PLUGIN_ROOT}` 都替换。**合并方向与 Claude Code 相反**：先清单
  `mcpServers`，再用插件根 `.mcp.json` 与 `mcp/*.json` 按名覆盖——所以插件根有 Codex 形状的 `.mcp.json`
  时，Tavotto 按 `./mcp/launch.cmd` 在会话目录里起、ENOENT（隔离实测）；加 `.codebuddy-plugin/` 清单也盖不掉。
  ADR 0109 因此把 Codex 的配置改名 `codex.mcp.json`，插件根不留任何自动读取的 MCP 配置。市场来源支持
  `owner/repo`、git、https、zip、目录；插件来源支持 `git-subdir`（字段与 Claude Code 相同，要本机有 git）。
  界面入口：插件市场 → 添加市场（`Tavotto/Tavotto`）→ 安装 tavotto；没有一键 deep link。
- 客户端能力：**不回 `roots/list`**、不声明 elicitation；server 进程的 cwd 是会话工作目录，授权落到 cwd 兜底
  （实测根来源 `cwd`）。**支持 MCP Apps**（`_meta.ui.resourceUri`、`text/html;profile=mcp-app`，与 `widget.py`
  的键一致），但画布渲染没有实机验过。
- 已知宿主行为：WorkBuddy 5.6.2 一轮后回收 CLI 进程（ADR 0078 已处理会话接力）。GUI 里 CLI 带
  `--strict-mcp-config` 起、插件 MCP 由 GUI 读出再投给 CLI，合并规则与 CLI 相同。
- 连接器商店审核与完整 Buddy 应用不在范围内。
- Skill：官方未写明用户级目录；本机存在 `~/.workbuddy/skills`，桌面「接入」写那里，**待验**宿主是否真的读它（2026-11-06）。

### Claude Code（official_source）

- 来源：<https://code.claude.com/docs/en/mcp>、`/skills`、`/plugins`、`/desktop`。
- 作用域：local（默认，`~/.claude.json` 按项目）/ project（`<项目>/.mcp.json`）/ user（`~/.claude.json`）。
  本工具生成 **project** 片段；交互会话第一次用会请用户批准。
- 等价 CLI（**只打印、不执行**）用 `claude mcp add-json`，参数就是 `.mcp.json` 里那一条的 JSON：

  ```sh
  claude mcp add-json --scope project tavotto '{"type":"stdio","command":"<python>","args":["<包>/mcp/server.py"],"env":{"TAVOTTO_MCP_ROOTS":"<项目>"},"timeout":1800000}'
  ```

  不用 `claude mcp add --transport stdio … -- <命令>`：它没有按服务器设超时的选项，会丢掉 `timeout`。

  二选一：用了 `.mcp.json` 就不要再用 `claude mcp add` 在 local / user 作用域登记同名 `tavotto`，
  否则会遮蔽项目那份。核对用 `/mcp` 或 `claude mcp get tavotto`，再调 `tavotto_health` 看
  `server.package_dir`。
- `.mcp.json` 里无 `type` 视为 stdio，写 `type: "stdio"` 是完整形式；`timeout` 是毫秒、下限 1000。
- Skill：`.claude/skills/<名>/SKILL.md`（项目）或 `~/.claude/skills/`（个人）——复制**整个**
  `tavotto-figure/` 目录。
- **插件形态（ADR 0103，2026-09-28）**：`codex-plugin/.claude-plugin/plugin.json` + 仓库根
  `.claude-plugin/marketplace.json`（`git-subdir → plugin-stable`），装法
  `claude plugin marketplace add Tavotto/Tavotto --sparse .claude-plugin` 与
  `claude plugin install tavotto@tavotto`。插件的 MCP 条目写在 plugin.json 里、与 Codex 配置**同名**。
  （ADR 0103 时 Codex 配置就是插件根 `.mcp.json`，Claude Code 先读它再按名替换；ADR 0109 起它改名
  `codex.mcp.json`，插件根没有 `.mcp.json` 了，Claude Code 只看到清单这一条——2.1.283 `mcp list` 实测只有
  `plugin:tavotto:tavotto` 一个、Connected。）条目同时带 `timeoutMs`（给 ZCode），Claude Code 忽略它。
  授权走 `roots/list`（启动目录 + `/add-dir`），不写 `TAVOTTO_MCP_ROOTS`。插件版不需要上面这段配置。
- 桌面 **Code 标签页**读 `claude_desktop_config.json` + `~/.claude.json` + `.mcp.json`，同名时桌面
  配置优先、stdio 的 user 作用域优先于 `.mcp.json`（与 CLI 的优先级不同）；独立 CLI **不读**
  `claude_desktop_config.json`。所以 CLI 通过 ≠ Code 标签页通过 ≠ 桌面聊天通过，各记各的。

### Claude Desktop 本地聊天（official_source）

- 来源：<https://modelcontextprotocol.io/docs/develop/connect-local-servers>（2026-07-28 版源文件）、
  <https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop>。
- `claude_desktop_config.json` 的 `mcpServers`，`command` 与路径须为绝对路径；Settings → Developer →
  Edit Config 打开的就是它。改完**完全退出**再开；「+」→ Connectors 里看工具；日志
  macOS `~/Library/Logs/Claude/mcp*.log`、Windows `%APPDATA%\Claude\logs`。
- 官方排障：Windows 上 server 环境里可能没有 `APPDATA`，要在 `env` 里写展开后的值——Tavotto 的
  配置目录在 Windows 上正是 `%APPDATA%\Tavotto`，所以 Windows 上生成时带上 `APPDATA`。
- 没有项目 cwd / Roots：配置生成器（`--project-root`）授权来自 `TAVOTTO_MCP_ROOTS`；桌面「接入」按钮写 `TAVOTTO_MCP_SCOPE=local`，范围是本机任意位置、只拦凭据类文件（ADR 0009 §1b，2026-11-05）。
- Windows 商店版（MSIX，2026-12-11 静态查看 18.57950.2）：数据目录不是 `%APPDATA%\Claude`，见 ADR 0237 第 13 条。桌面「接入」按钮已处理，
  配置生成器仍只提示上面那个位置。
- Linux 没有官方 Claude Desktop；`.mcpb` 扩展是可选包装，本轮不做。
- 宿主内置的 Node / 云端代码执行环境不是本机 Python，路径也不是本机文件系统——不能传给本地 Tavotto。

### Trae / TraeCode（official_source，2026-09-28 重查）

- 来源（CN 与国际版分别读全文）：<https://docs.trae.ai/ide/add-mcp-servers>、`/mcp-server-install-links`、
  `/model-context-protocol`、`/use-mcp-servers-in-agents`、`/skills`；<https://docs.trae.cn/ide_add-mcp-servers>、
  `ide_mcp-server-install-links`、`ide_skills`、`ide_marketplace`。
- 添加：**一键链接** `trae://trae.ai-ide/mcp-import?type=stdio&name=tavotto&config=<…>`（国内版 `trae-cn://`），
  `config` 是单个条目的 JSON → Base64 → URL 编码，点开后 Trae 弹「手动配置」由用户确认；或 MCP 窗口 → 手动添加，
  粘贴 `mcpServers` JSON；或项目级 `.trae/mcp.json`（设置里要打开「启用项目级 MCP」）。链接里是本机绝对路径，
  只能在本机由生成器给出。
- stdio 条目只有 `command` `args` `env`：**没有 `cwd`**，**`command` 里不能有空格**（生成器遇到就报错叫人换解释器）；
  超时写在 `env` 里 `START_MCP_TIMEOUT_MS` / `RUN_MCP_TIMEOUT_MS`（毫秒）。变量只有 `${workspaceFolder}`（我们不用）。
- **登记 ≠ 智能体能调用**：内置智能体自动带上全部 MCP；自定义智能体要在 MCP 一栏勾上 tavotto。
- 客户端能力（文档列出的）：tools、日志、超时；**没有 roots、elicitation、MCP Apps**——授权只靠 `TAVOTTO_MCP_ROOTS`。
- Skill：项目 `.trae/skills/<名>/SKILL.md`；全局国内版官方 `~/.trae-cn/skills`（2026-11-06 核实），国际版 `~/.trae/skills` 仅第三方说法、**待验**；桌面「接入」只写已存在的编辑器目录；项目
  `.agents/skills` 要在设置里开开关才认。**不照抄** `.cursor/skills` / `.claude/skills`（文档没说认）。
- 插件：国内版 IDE 的「插件市场」是官方货架（清单格式、上架与从 GitHub 安装都没有文档），国际版没有；
  企业版 TraeCode CLI 2.0 的安装包里有 `.claude-plugin` / `.codex-plugin` 清单的字样，但要企业账号，未验证。
- CN / 国际版、IDE / SOLO 不互相推定。

### MiniMax Code（official_source，2026-09-28 新增）

- 来源：开源仓库 <https://github.com/MiniMax-AI/minimax-code>（`c593d3d5`）的 `packages/local-runtime-v2/docs/project-mcp.md`、
  `src/service/mcp/project-config.ts`、`plugin-system/`；npm `@minimax-ai/code` 0.5.8（命令 `mcode`）。
- 项目 MCP：只读会话主目录下的 `.mcp.json`（不向上找，免批准自动加载），形状与 Claude Code 相同：`mcpServers` /
  `type` `command` `args` `env` `timeout`（毫秒）。同名条目 ACP > 项目 > 用户。走项目文件时 server 的 cwd 与
  `roots/list` 都是项目目录——生成器仍写 `TAVOTTO_MCP_ROOTS`。
- **不走插件**：它认 `.claude-plugin/plugin.json` 与 `${CLAUDE_PLUGIN_ROOT}`，但兼容模式遇到未知字段整条丢弃——
  Claude 清单里给 ZCode 的 `timeoutMs` 会让 tavotto 被丢掉；插件进程的 cwd 与 roots 都是用户主目录（Tavotto 拒绝，
  ADR 0109）；CLI 也不收 GitHub / 第三方市场。所以只给项目 `.mcp.json` 这条路。
- Skill：工作区 `.agents/skills`、`.claude/skills`、`.minimax/skills`。
- 客户端能力：声明 `roots`（不 listChanged），不声明 elicitation，不渲染 MCP Apps。
- `mcode exec` 即使配了自定义 provider 也要先登录 MiniMax 账户（0.5.8 实测），真宿主工具流程没跑。

### VS Code（GitHub Copilot Agent，official_source）

- 来源：microsoft/vscode-docs 源文件（`docs/agents/reference/mcp-configuration.md` DateApproved
  2026-09-16、`docs/agent-customization/{mcp-servers,agent-skills,agent-plugins}.md`）。
- `.vscode/mcp.json` 顶层是 **`servers`**；stdio 条目 `type`（必需）`command`（必需）`args` `env`
  `envFile` `cwd`（默认工作区目录）。**工作区根的 `.mcp.json` 是另一种可移植格式（`mcpServers`）**，
  也是 Claude Code 的项目文件——本工具不往那里写，两个宿主各用各的入口，互不覆盖。
- Agent Host 直接读可移植格式，VS Code 会把 `.vscode/mcp.json` 的服务转发给它（用了 `${input:…}` 的除外；
  我们不用）。
- 用户级（2026-12-11 核实，官方文档 + 1.148.0 程序文件）：Copilot 智能体读 `$COPILOT_HOME/mcp-config.json`，未设时是
  `~/.copilot/mcp-config.json`；顶层 `mcpServers`，stdio 条目带 `tools: ["*"]`。用户目录的 `mcp.json` 归 Local harness，官方 2027-02 移除。
- 核对：MCP: List Servers → Show Output；Chat 的 Configure Tools 勾选工具；MCP: Reset Cached Tools。
  受限模式（未信任工作区）不会启动工作区服务。
- Skill：项目 `.github/skills/`、`.claude/skills/`、`.agents/skills/`；用户级官方 `~/.copilot/skills`，本地会话另读 `~/.claude/skills`、`~/.agents/skills`（2026-11-06 核实）。桌面「接入」写 `~/.copilot/skills/tavotto-figure/`。**待验**：与 Claude Code 同时接入时的同名技能。
- MCP Apps：支持，受设置 `chat.mcp.apps.enabled` 控制；组织策略禁用时如实告知，**测试与生成器都不替用户改设置**。
- 远程窗口（SSH / WSL / Dev Containers）不在首版承诺内。

### Antigravity（仅桌面「接入 AI 编辑器」按钮，`engine/hostconnect.py`；不在配置生成器里；第三方资料，未真机验证）

- 来源：第三方资料 + 本机残留目录（2026-10-29），**工具能否在 Antigravity 里加载未验证**。
- 配置：`mcpServers` / `command` `args` `env`（与 Cursor 同形）。路径新旧两处都写：`~/.gemini/config/mcp_config.json`
  （2.0 起共享，本机残留是 0 字节空文件，按 `{}` 处理）与 `~/.gemini/antigravity/mcp_config.json`（旧）。
  Windows 的 `~` 是 `%USERPROFILE%`。
- 「装了没有」只认 `~/.gemini/config` 或 `~/.gemini/antigravity` 存在；`~/.gemini` 本身 Gemini CLI 也会建，不算。
- 没有已知深链协议，不写超时字段；Skill：官方 `~/.gemini/config/skills`（2026-11-06 核实），桌面「接入」写 `~/.gemini/config/skills/tavotto-figure/`；执行器（`agy -p`）不在范围。

## 失败分档（宿主里「没工具」不是一件事）

| 现象 | 分档 | 怎么分辨 | 下一步 |
| --- | --- | --- | --- |
| 宿主 MCP 列表里 tavotto 红 / 起不来 | 服务器没启动 | 宿主日志；`<python> <包>/mcp/server.py --health` 在终端跑不跑得起来 | 重新生成配置（`--python` 指一个真能跑的解释器）；包目录挪过就重新生成 |
| 列表里是绿的，但对话里没有工具 | 工具没发现 / 当前智能体未启用 | VS Code Configure Tools、Trae 智能体 MCP 栏、DSH 等 `mcp__tavotto__*` 出现 | 在所用智能体里启用；重开对话 |
| 只有 `tavotto_health` 一个工具 | 引擎不可用（降级 server） | health 的 `code`：`desktop_only` / `tavotto_missing` / `engine_too_old` / `engine_incompatible` / `engine_unavailable` | 按 code 只修那一项（provision / pipx / 升级引擎） |
| 工具在，但打开图报 `path_out_of_scope` / `no_workspace_root` | 项目未授权 | health 的 `roots` / `root_authority.source` | 用正确的 `--project-root` 重新生成；要放开整台机器就用按钮写的 `TAVOTTO_MCP_SCOPE=local`（只拦凭据类文件，ADR 0009 §1b），不要把 `TAVOTTO_MCP_ROOTS` 设成 HOME（会被拒） |
| 工具正常、没有画布 | UI 没显示 | `checks.canvas_resource.ok` 为真但宿主不渲染 MCP Apps | 这是宿主能力 / 设置；工具流程照常走完，不要把外部窗口叫「内嵌画布」 |
| 宿主提示被管理员 / 策略禁止 | 组织策略 | 宿主的策略提示 | 找管理员；**不要**把「全部工具自动批准 / 关闭安全策略」当通用修复 |
