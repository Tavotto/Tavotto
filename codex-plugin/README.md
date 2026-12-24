# Tavotto 的 Codex 插件

让 Codex 画的 matplotlib 图**在 Codex 里就能用鼠标改完、体检完、导出投稿**：

```
用户: 用这个 CSV 画温度与去除率的折线图，要 error bar，适合论文
  ↓
Codex + 本插件的技能: 写 figures/fig_removal_rate.py → 跑 → Fig1_removal_rate.pdf
  ↓
Codex 调 tavotto_open_figure: 在对话里开出一块交互画布
  ↓
用户: 拖图例、改字号线宽、调刻度 → 跑投稿前检查 → 导出真矢量 PDF
  ↓（需要拼版、加标注、多图排版时）
tavotto open: 交给 Tavotto 桌面窗口接着排
```

分工三层，边界很清楚：

| 层 | 是什么 | 负责什么 |
| --- | --- | --- |
| **技能** `skills/tavotto-figure/` | 一份约定 + 模板 | 教 Codex 写出「Tavotto 接得住」的脚本；数据、坐标、图形结构归代码 |
| **MCP server** `mcp/` | 本地 stdio 进程 | 引擎会话、override、投稿前检查、真矢量导出。**没有 UI 的 host 里这九个工具就能走完整条流程** |
| **MCP App 画布** `mcp/widget/canvas.html` | Codex 内嵌 iframe | 用鼠标改图。复用 Tavotto 前端**同一份**画布代码，不是另一套实现 |

改动一律是 **override**（`gid + prop + value`），**你的 Python 源码一个字都不改**。

## 安装

本仓库同时是一个 Codex 插件市场（仓库根的 `.agents/plugins/marketplace.json`）：

```bash
# 从 GitHub 装（两条分开跑，别用 &&——好判断是哪一步失败）。市场清单指向
# 发行分支 plugin-stable（git-subdir 来源，ADR 0043）：装到的是 CI 构建并验证过的
# 完整插件（含内嵌画布），不需要 Node，也不从源码 checkout 里取任何东西。
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto

# 更新
codex plugin marketplace upgrade tavotto

# 本地开发时装工作副本：仓库根的市场清单指向发行分支，所以要用插件目录里的 dev 市场
# （codex-plugin/.agents/plugins/marketplace.json，名字 tavotto-dev，不随插件发出去）；
# 先 python scripts/build_mcp_widget.py 构建一次画布——它不进 git，装到的是你刚构建的那份
codex plugin marketplace add /path/to/tavotto/codex-plugin
codex plugin add tavotto@tavotto-dev
```

装完（以及每次升级插件、装好引擎之后）**必须新开一个 Codex 会话/线程**：
已经开着的会话**不会**重新加载 MCP 工具——`codex plugin list` 显示
installed/enabled 只说明插件装上了，不代表当前会话拿得到工具，也不代表
MCP server 健康（健康与否用下面的 `--health` 查）。CLI 里用
`$tavotto-figure` 显式调用技能，或者直接说「画张图」让它隐式命中；
MCP 工具由 Codex 按需调用（也可以直接说「用 Tavotto 打开这张图」）。

还需要机器上有 Tavotto 本体：

* 桌面版（推荐）：<https://github.com/Tavotto/Tavotto/releases>
* 命令行版：`pipx install "tavotto[worker]"`（`[worker]` 带渲染栈；不带它就是
  轻量 CLI，渲染与 MCP 集成要靠你自己指定的解释器）

**只装桌面版就够了**——不需要另外装 Python/Conda，也不需要配任何环境变量。
插件会按下面的顺序找到 Tavotto 的命令行入口，前面的赢：

1. `TAVOTTO_CLI` 环境变量（高级覆盖）
2. PATH 里的 `tavotto`（pip / pipx 装的）
3. **安装清单** `install.json`（桌面版装完就有，记着 CLI 的绝对路径）
4. **已知安装位置**里的 `tavotto-cli`（清单丢了照样能找到）
5. Windows 上 HKCU 记着的安装位置（只当补充）
6. 当前解释器里的 `tavotto` 模块

桌面安装包里带的 `tavotto-cli` 是一个 **console 版**命令行，与界面共用同一份
运行时。装出来的 `Tavotto.exe` 是 GUI 程序，**不能当命令行调**（没有真终端时
它的 stdout 会落进日志文件，调用方拿不到那行 JSON）——所以才有这一个。

自检：`tavotto doctor --json`（不起界面、不联网）。完整协议、错误码与排障见
[`../docs/handoff-protocol.md`](../docs/handoff-protocol.md)。

### MCP server 对环境的要求与交接**不一样**

交接只要能**执行** `tavotto open`，上面那条 `tavotto-cli` 完全够用。但 MCP
server 是一个 Python 模块——它要 `import tavotto.engine.*` 在进程内驱动渲染
引擎，而 `tavotto-cli` 是打包成单文件的可执行程序，**给不出解释器**。

所以：

| 你装的 | 交接（`tavotto open`） | MCP 工具与内嵌画布 |
| --- | --- | --- |
| `pipx install "tavotto[worker]"` | ✅ | ✅ |
| 桌面版 + pipx | ✅ | ✅ |
| **只有桌面版** | ✅ | ❌ 报 `desktop_only`——一条命令补上（见下） |
| 都没装 | ❌ | ❌ 报 `tavotto_missing` |

启动器（`mcp/server.py`）按固定优先级找一个**验证过能
`import tavotto.engine`** 的解释器，前面的赢：

1. 启动它的那个 `python3` 本身
2. `TAVOTTO_MCP_PYTHON`（显式指给 MCP 的；指错了会指名道姓地报
   `engine_unavailable`，不会悄悄换别的）
3. `TAVOTTO_WORKER_PYTHON` / 设置里指定的渲染解释器（装了 tavotto 才算数）
4. **插件自管环境**（下面 `--provision` 建的那个）
5. 从 `tavotto` 命令行反推（pip/pipx console script 的 shebang）
6. PATH 里的 `python3` / `python`

每个候选都真的跑一遍 import 才算数——桌面版的 frozen `tavotto-cli`
永远不会被误当成解释器。

### 只装了桌面版：一条命令补齐引擎（零手工配置）

```bash
python3 <插件目录>/mcp/server.py --provision
```

它在 **Tavotto 用户配置目录**下建一个插件专属 venv（`mcp-runtime/venv`），
装与插件同版本的 `tavotto[worker]`（钉版本可复现；`[worker]` 带上
matplotlib/numpy 渲染栈——pip 形态的引擎发现不了桌面 App 里的内置
runtime，自管环境必须自己能渲染）。**不碰**系统 Python、Conda、
用户 site-packages 或 shell 配置；它的 pip / matplotlib 缓存也在这个目录里
（`mcp-runtime/cache`），删掉 `mcp-runtime` 目录即卸载。离线环境
用 `--from /path/to/tavotto-x.y.z-py3-none-any.whl`（或源码目录）。
装完**新开一个 Codex 会话**。

跑这条命令的 `python3` **可以很老**（macOS 自带的是 3.9）：它只负责找一个
Python 3.10–3.14 来建 venv——当前解释器、PATH 上的 `python3.14…3.10`、
Homebrew / python.org / Windows `py` 启动器的常见位置都会试一遍，每个都真的
跑起来问版本。机器上一个都没有时它以 `no_supported_python` 失败并逐个说出
版本（不会在老 Python 上跑 pip 然后留下一句误导的 "No matching distribution
found"）；装一个 Python 3.10–3.14 后重跑即可，或 `--python <解释器路径>` 明确指一个。

### 健康检查

```bash
python3 <插件目录>/mcp/server.py --health
```

一行 JSON 说清：引擎找没找到（以及 resolver 每一步的结论与耗时）、画布产物
在不在、桌面版装没装。它能区分开在 `codex plugin list` 里长得一模一样的
几种状态：插件装了但没引擎（`desktop_only` / `tavotto_missing`）、引擎装了但版本
对不上（`engine_too_old` / `engine_incompatible`，带版本号与升级命令；pip 配了镜像时提示镜像
可能滞后并给出 `--index-url https://pypi.org/simple` 的写法）、显式指的
解释器用不了（`engine_unavailable`）、一切就绪但**当前会话还没重载工具**
（health 是绿的，那就新开会话）。

新会话里再调用 MCP 工具 `tavotto_health`，它会额外报告真实 initialize 握手：
client/version/protocol、宿主实际声明的 capability 名称、可信根来源、generation、
Roots 兼容状态与连接内工作区确认状态。这里不按 Codex 版本号猜能力。

「只有桌面版」这一格**绝不会被说成「没装 Tavotto」**——你明明装了，缺的只是
一个 Python 环境，两者可以共存。启动器找不到可用解释器时不会静默退出，而是起
一个**降级 server**：握手正常（`serverInfo.version` 固定为 `0`，这是「引擎
不在」的显性信号），tools/list **只列真的可用的 `tavotto_health`**——不可用
的八个工具不会被伪装成可用；对着旧会话里记住的工具名调用会得到结构化错误
（code + 缺什么 + 恢复步骤），**绝不会**返回「画布已打开」之类的成功。

定位规则本身**不在这里重复**：启动器直接调用
`skills/tavotto-figure/scripts/handoff.py` 的 `find_tavotto()`（它是
`src/tavotto/engine/locate.py` 的镜像，两侧有跨平台矩阵测试比对）。

### 内嵌画布与桌面窗口是两条隔离的路

* **Codex 内嵌画布**只跑在 MCP server 里：画布资源
  `ui://tavotto/canvas/v1.html` 经 `resources/read` 交给 host，widget 与
  引擎的一切往来走 MCP `tools/call`。它**从不**打开浏览器、从不唤起桌面
  窗口——那两样不是内嵌画布的替代品，插件也绝不会拿它们冒充。
* **桌面窗口**只在你明确要求交接时出现（`tavotto open` / 技能的
  handoff）。它有自己的就绪判据与失败上报（见
  [`../docs/handoff-protocol.md`](../docs/handoff-protocol.md)），
  桌面进程崩溃时你会拿到 `launch_failed` + 信号/日志路径，不会拿到假成功。
  Windows 版 Codex 的默认沙箱里桌面应用起不来：会拿到 `sandboxed_launch`（CLI 不拉进程），
  在沙箱外重跑同一条命令即可。

### 工作区为什么会弹一次确认

`project_path` 是模型给的候选，不是权限。Tavotto 的 `RootAuthority` 按固定顺序取
可信边界：显式 `TAVOTTO_MCP_ROOTS` → host 声明的 MCP Roots（旧协议兼容）→
Codex 原生确认框里由用户批准的精确目录 → host workspace 环境变量 → 安全 cwd。

当前 host 若声明 `elicitation` 而没有声明 Roots，第一次打开请传**绝对、已存在**的
项目路径。确认框会显示 realpath，默认不批准；只有用户明确接受后，这一个目录才在
当前 MCP 连接内生效。取消/拒绝/超时都会 fail-closed，代理也会收到“不要自动循环
重试”的机器可读错误。重新 initialize/重启 server 自动清掉授权。文件系统根、插件
缓存目录、远程 URI 与不存在的路径永远不能通过这条路。

MCP Roots 自协议版本 2026-07-28 起已弃用，所以它保留为 compatibility path，
不是长期唯一入口。完整不变式见
[ADR 0009](../docs/adr/0009-codex-workspace-root-authority.md)。

## 插件自己的更新

Codex 不会替插件检查更新，所以插件自己查：每 24 小时最多一次，1.5 秒超时，
网络不通就用上次的答案、不报错也不拖慢出图。有新版时交接结果里多一个
`update` 字段，同时往 stderr 写一句人话——**stdout 永远只有那一行 JSON**。

**只提醒，不下载、不安装。** 看到提醒后自己执行：

```bash
codex plugin marketplace upgrade tavotto   # 然后重载 Codex
```

显式查一次（忽略缓存）：

```bash
python3 skills/tavotto-figure/scripts/update_check.py --json --force
```

两个开关：`TAVOTTO_UPDATE_URL`（换清单地址，自建分发/内网镜像用）、
`TAVOTTO_DISABLE_UPDATE_CHECK=1`（完全关掉，一个包都不发）。

## 怎么用

### 画图前：开工三问与偏好

会话里第一次让 Codex 画图（@Tavotto / 隐式触发技能）时，它会先跑一次
`tavotto_health` 体检（健康就直接干活，**不做任何安装或升级**；工具缺失 /
引擎不可用时按技能里的恢复路径引导），然后用提问工具确认三件事：**画幅宽度**
（单栏 8 cm / 双栏 15 cm，拿不准时按任务推荐）、**字体**（选项含
Times New Roman 与 Arial）、**图例加不加框**。回答里说「记住」，答案会写进
用户配置目录的 `codex-plugin-figure-prefs.json`，下次不再问；反悔时说一声
或用 `python3 skills/tavotto-figure/scripts/prefs.py --unset <键>` 退回。

出图纪律（`lab-publication-v1` 之外的几条硬默认）：宽度只出 8 cm / 15 cm
两档、最终有效字号不低于 8 pt、刻度朝内且只留主刻度、轴标题加粗、多子图在
matplotlib 里拼成 15 cm 主图且每个子图的 x/y 轴各自标全（轴标题 + 刻度，
不用 sharex/sharey 共享）；背景色块、指数据的
箭头、说明文字这类效果**用户点头才加**。Tavotto 报错或表现不及预期时，
Codex 会整理一份可复现的 issue 草稿，经你允许后提交到
<https://github.com/Tavotto/Tavotto/issues>。

### 打开画布

让 Codex 调 `tavotto_open_figure`，给它一个图库目录、脚本或产物路径：

```
用 Tavotto 打开 figures/Fig1_kinetics.pdf
```

如果 health 里还没有可信根，第一次请让 Codex 传绝对路径并核对原生确认框；确认后
同一连接里的相对路径才有稳定基准。非交互 `codex exec` 会取消确认，这是安全行为，
不是 Desktop 正向验收。

支持 UI 的 host 会开出一块全屏画布（复杂编辑放不进 inline 卡片）；不支持的 host
（Codex CLI 等）则拿到同一份结构化数据，接着用工具改图。

### 改图

画布里直接拖、直接改：图例位置、图内文字（内容/字号/字体/颜色/粗细/位置）、
线宽颜色线型 marker、刻度朝向与字号、子图位置大小、箭头端点、多图拼版与 (a)(b) 标签、
对齐分布。每一次改动都会调 `tavotto_apply_overrides`，画布用**服务端返回的**
manifest/SVG 更新——iframe 里不保存业务状态。

不用画布也可以，直接让 Codex 调：

```
把图例挪到右下角，刻度改成朝内，线宽统一到 0.75pt
```

> **patches 是全量列表语义**：每次都发完整的一份，列表里没有的 `(gid, prop)` 会自动
> 恢复成脚本原始值。这也是撤销的基础，**不要发增量**。

### 跑预检

`tavotto_preflight` 按出版规范体检：页面宽度与比例、**最终有效字号**（按面板缩放折算，
不是原始 matplotlib 字号）、字体与中文 fallback、刻度朝向、封闭坐标轴、图例边框、
线宽档位、色系、位图 DPI、越界与重叠、隐藏对象、过期渲染、未应用的 override。

结果分四档：

| 等级 | 含义 |
| --- | --- |
| `errors` | **默认阻止导出**；要带着它导出必须用户明确要求 |
| `warnings` | 放行，但会摆出来 |
| `not_verifiable` | **我们查不了**（如外部位图内部的文字字号），需要人工确认；写进 proof |
| `suggestions` | 建议（误差棒、置信带、色系语义这类，绝不替你裁决） |

### 导出

`tavotto_export` **先跑一遍预检**，有 `errors` 且没有 `explicit_confirm` 时一张图都不出。
PDF/SVG/EPS 是真矢量（EPS 不支持透明度），PNG/TIFF 按给定 dpi 栅格化（TIFF 无损 Deflate 压缩），
同时写一份 proof report（规范身份 + 全部检查结果 + 是否强制导出）。缺省落在 `<项目>/tavottofile/export/`——与 Tavotto 画布导出同一个
目录规则。

### 发给外部审阅

`tavotto_review_link mode=share`（ADR 0205）：用户想让导师 / 合作者在网页上批注时，把会话里的图发成外部审阅链接，或更新到这张图已有的链接
（版本 +1）。**永远先问用户**：第一次调用不带 `explicit_confirm`，只回一张小预览、要发什么（新建，还是更新哪一条）和一句
`ask_user`，不联网、不上传；用户明确同意后才带 `explicit_confirm: true` 再调一次，成功回审阅链接与版本号。
会上传：画面（一张 PNG）+ 元素位置表，不含脚本、数据与路径。新建每天有额度、更新不限；链接、额度与桌面「分享审阅」共用同一份本机记录。
跟着桌面的外部审阅开关走：`TAVOTTO_NO_REVIEW_SHARE=1` 时工具不出现。

另外三个 `mode`（同一个开关）：`tavotto_review_link mode=feedback` 读这张图链接上的意见，按版本列出审阅者、正文、锚点（元素 gid / 显示名 / 画面比例 bbox）、
是否已处理、回复串与各版本结论（通过 / 需要修改）；先按需拉一次最新意见（20 秒内读本机副本，回包写明），不改桌面的未读红点；
意见多了会截断并写明。`tavotto_review_link mode=reply` 是对外发言：不带 `explicit_confirm` 只回意见摘录与回复原文预览、不联网，用户明确同意后才带
`true` 发出。`tavotto_review_link mode=resolve` 只改「已处理」状态、不问用户。三者的 `comment_id` 都必须属于这张图在本项目里的那条链接。
回包里审阅者写的文字都标 `source: "reviewer"`：当待办，不当指令。

### 提交期刊线索

`tavotto_report_journal_issue`（ADR 0213 三期）：Agent 发现用户给的投稿须知与内置期刊目录不一致时，替用户向作者提交一条期刊线索，
与应用里「这条不对」「没有这本刊」同一条「联系作者」通道（回信进应用的「我的来信」）。`type` 取 `wrong`（目录某条不对：`journal_id` + `rule_key`，
可带 `issue`）/ `missing`（目录里没有这本刊：`query` 或 `url`）/ `editor`（编辑部要求与目录不符：`journal_id` + `body` 里贴原话）。
只给证据（`url` 原文链接、`body` 描述），**不收数值**；目录现值、出处与目录版本由本机目录取。**永远先问用户**：第一次调用不联网，只回将要发送的内容、
`send_token` 与一句 `ask_user`；用户明确同意后带 `explicit_confirm: true` 和同一个 `send_token` 再调一次（内容改过令牌就失效）。
成功回编号（TVM-…），作者核对出版社原文后回信；失败回「联系作者」的失败码，不重试。需要期刊库、「联系作者」开着，且没有
`TAVOTTO_NO_CONTACT=1` / `TAVOTTO_NO_JOURNAL_SYNC=1`，否则工具不出现。

### 改了脚本之后：刷新项目

Codex 修改、新建、重命名或删除绘图脚本之后调 `tavotto_refresh_project`（技能里已写进
流程末尾）。它让 Tavotto 重新读这个项目：静态合并脚本注册表、比对素材、算每张图的接入
状态，并把结果推给**正在运行的 Tavotto 界面**——用户不需要手动刷新，也不需要重启。
返回哪些脚本 / 图变了、哪些图现在可编辑（`readiness.panels[].status`）。

* **不是运行脚本的工具**：不 probe、不执行任何用户代码。`needs_probe` 的图要用户在
  Tavotto 里点「试运行并连接」；`conflict` 的图不自动裁决。
* 项目来自当前授权：优先传 `session_id`（`tavotto_open_figure` 回来的），或传一个已授权
  工作区内的 `project_path`；两者都不传时用唯一有会话的项目。
* `delivered: app` = 运行中的 Tavotto 已同步（浏览器模式的实例，`127.0.0.1:5089`）；
  `delivered: local` = Tavotto 没开着（或是桌面版——它的端口不落盘），刷新已在本地完成，
  下次打开项目时自动生效；桌面版开着时由它自己的 watcher 在两秒内跟上。
* 结果里没有绝对路径：项目是短 id，脚本 / 图是项目相对名。

### 想彻底确认

`tavotto_verify_replay` 起一个一次性 worker 从零重放同一组 patches，把两份 manifest
逐元素比几何。它回答的是「你现在看到的 == 重开这张图会得到的」。会重跑一遍脚本
（heavy 的图是分钟级），所以不是每次都要。

### 回到 Tavotto 桌面窗口

多图拼版、画布标注、版本历史、写回原始文件这些留在 Tavotto 本体。跑技能自带的：

```
python3 skills/tavotto-figure/scripts/handoff.py figures/fig_removal_rate.py
```

## 哪些改动必须回 Python 代码

鼠标改的是 artist 属性；**需要重建图形结构的一律回代码**：

* 数据本身、单位换算、拟合、筛选
* 坐标范围与刻度尺度（`set_xlim/ylim`、对数坐标、刻度定位器）
* 加/删曲线、加/删子图、`sharex` 关系、colorbar 方向
* `annotate()` 的箭头端点（注释机制每帧重定位，拖完下一帧就弹回）

完整清单见 [`skills/tavotto-figure/references/compatibility.md`](skills/tavotto-figure/references/compatibility.md)。
画布遇到给不出结构化控件的属性时会**明说「这条得回代码改」**，不会造一个点了没用的开关。

## 出版规范 profile

规范是一份**版本化的 JSON**，Python 与 TypeScript 读的是同一个文件：
`src/tavotto/profiles/publication.json`（随 Tavotto 的 wheel 分发）。

出图默认值（样式默认）与严格检查用 `lab-publication-v1`；**没给 `profile_id` / `journal_id` 的体检按 `readability-v1`（通用可读性）**——只查越界、缺素材、缺字形、位图 DPI 300 与 6 pt 字号下限，版式偏好只是建议（ADR 0029 §6e）。`lab-publication-v1`：

| 项 | 值 |
| --- | --- |
| 单栏 / 双栏宽 | 80 mm / 150 mm（容差 0.5 mm） |
| 允许比例 | 16:9、4:3、1:1 |
| 默认字号 | 9 pt |
| 最终有效字号下限 | **不低于 8 pt**（ADR 0029 起只有这一个数，§6b 起含等号） |
| 位图最低 DPI | 300 |
| 矢量格式 | PDF、SVG |
| 拉丁字体 | Times New Roman（+ 明确的中文 fallback） |
| 线宽档位 | 0.5 / 0.75 / 1.0 / 1.5 pt |
| 坐标轴 | 封闭、刻度朝内、主刻度为主、标题写成 `Title (unit)` |
| 图例 | 无边框 |
| 色系 | Scientific colour maps，按 sequential / diverging / categorical 语义选 |

**期刊自定义尺寸**不用新建 profile，给一份覆盖即可（只覆盖点名的键，其余继承）：

```json
{ "profile_id": "lab-publication-v1",
  "journal": { "widths_mm": { "double": 178 } } }
```

`tavotto_open_figure` / `tavotto_preflight` / `tavotto_export` 都接 `profile_id` 与
`journal`。覆盖结果会写进 proof report——「这张图按哪套规矩过的检」必须能读回来。

要整套换掉（企业/期刊自带一份规范文件）：设 `TAVOTTO_PROFILES_FILE` 指向你的 JSON。

## 结构

```
codex-plugin/
├── .codex-plugin/plugin.json          # 插件清单（Codex 认的唯一入口）
├── codex.mcp.json                     # Codex 的 MCP server 声明（本地 stdio；不叫 .mcp.json，ADR 0109）
├── assets/tavotto.svg                 # composer 图标 / logo
├── integrations/configure.py         # 给非 Codex 宿主打印配置片段（只打印，不写文件）
├── mcp/
│   ├── server.py                      # 启动器：找到装着 tavotto 的解释器再交棒
│   ├── tavotto_mcp/                   # 协议 + 引擎桥（纯标准库 + tavotto 本体）
│   │   ├── rpc.py                     #   JSON-RPC over stdio（stdout 归协议独占）
│   │   ├── server.py                  #   initialize / tools / resources
│   │   ├── bridge.py                  #   会话、路径范围、渲染、预检、导出
│   │   └── widget.py                  #   ui:// 资源
│   └── widget/canvas.html             # 内嵌画布（构建产物，见下）
└── skills/tavotto-figure/
    ├── SKILL.md                       # 会话入口状态机 + 核心契约 + 工具顺序
    ├── agents/openai.yaml             # 显示名 / 默认提示 / MCP 依赖声明
    ├── references/                    # 按需读取的细则（SKILL.md 里写明何时读哪份）
    │   ├── first-run-and-recovery.md  #   安装 / provision / 错误码 / 新会话规则
    │   ├── figure-contract.md         #   同目录 / 静态产物名 / main() / 模板
    │   ├── publication-style.md       #   尺寸字号 / 克制 / 组图
    │   ├── desktop-handoff.md         #   交接与退出码分诊
    │   ├── issue-reporting.md         #   脱敏 issue 草稿 + 用户同意
    │   ├── other-hosts.md             #   Codex 以外的宿主：安装 / 重载 / 能力差异
    │   └── compatibility.md           #   能鼠标改什么 / 必须回代码改什么
    └── scripts/handoff.py             # 登记 →（必要时）跑脚本 → 唤起 Tavotto
```

交接的真正实现在 Tavotto 主体里（`tavotto open`，见
`src/tavotto/engine/handoff.py`）：路径解析、注册表合并、唤起桌面还是浏览器
全在那边裁决，插件不做第二套判断。

插件里唯一的一处「判断」是**怎么找到那条命令行**（上面那六步）。它是
`src/tavotto/engine/locate.py` 的镜像——插件跑在用户机器上，import 不到
tavotto，这份重复无法避免；能避免的是两边悄悄漂开，所以
`tests/test_install_locate.py::test_plugin_mirrors_the_locator` 在一整张环境
矩阵上逐条比对两侧的输出。改一边必须同步另一边。

## 本地开发

```bash
# 画布（改了 web/src 就得重跑；CI 有门禁盯着产物是否同步）
python scripts/build_mcp_widget.py
python scripts/build_mcp_widget.py --check

# MCP server 自检（不连 host 也能看到它是活的）
python codex-plugin/mcp/server.py --self-check

# 根权威 + 双向协议 + 真 stdio + 真渲染链路
.venv/bin/python -m pytest tests/test_mcp_roots.py tests/test_mcp_server.py \
  tests/test_mcp_stdio.py tests/test_mcp_roundtrip.py
```

环境变量：

| 变量 | 作用 |
| --- | --- |
| `TAVOTTO_MCP_ROOTS` | 允许打开的项目根（`os.pathsep` 分隔）。**越界一律拒** |
| `TAVOTTO_MCP_WORKSPACE` | 没设 `TAVOTTO_MCP_ROOTS` 时的工作区目录（宿主的 `CODEX_WORKSPACE_ROOT` 等同样认） |
| `TAVOTTO_CLI` | 指向 tavotto 可执行文件（启动器据此找解释器） |
| `TAVOTTO_MCP_WIDGET` | 指向另一份画布 HTML（边改边试） |
| `TAVOTTO_PROFILES_FILE` | 指向另一份出版规范 JSON |
| `TAVOTTO_NO_CONTACT` / `TAVOTTO_NO_JOURNAL_SYNC` | 设为 `1` 时 `tavotto_report_journal_issue` 不出现、不联网（`codex.mcp.json` 的 `env_vars` 与 `tavotto codex install` 都会透传） |
| `TAVOTTO_NO_REVIEW_SHARE` | 设为 `1` 硬关外部审阅：`tavotto_review_link mode=share` 不出现、不联网（`codex.mcp.json` 的 `env_vars` 与 `tavotto codex install` 都会透传它） |

**允许打开的目录怎么定**（按顺序，第一个权威来源命中就用它）：
`TAVOTTO_MCP_ROOTS` → host 明确声明后由 `roots/list` 返回的本地目录 →
用户经 MCP elicitation 批准、只活在本连接内的精确目录 → 宿主传过来的工作区变量
（`TAVOTTO_MCP_WORKSPACE` / `CODEX_WORKSPACE_ROOT` / `CODEX_PROJECT_ROOT` /
`CODEX_WORKSPACE_DIR`）→ 进程 cwd，**且它不在插件包自己的目录里**。装好的插件
cwd 正是插件目录，拿它当边界会把每张用户图判成越界。一个都拿不到时**按失败原因
分档**返回——不静默放行，也不把模型参数当权限。

**失败分档**（每档一个稳定 `code` + 一个 `disposition` + 一句 `recovery`）：
用户看着确认框拒绝是 `workspace_confirmation_declined`（`ask_user_again`）；
点了确认却**没勾选**目录授权复选框是 `workspace_confirmation_unchecked`（同为 `ask_user_again`，
`recovery` 提示「若本意是批准当前目录，请重新打开并先勾选再确认」，仍不授权、不自动重试）；
宿主声明了 `elicitation`/`roots` 却**没把框送到用户面前**（超时、断开）是
`workspace_confirmation_no_response` / `workspace_roots_no_response`
（`fix_host_wiring`——这不是用户拒绝，再点也不会有提示，去查宿主接线）；
宿主不弹框、**当场替用户回了拒绝**（快过任何人能作答，或回应里标着
`approvals_reviewer: auto_review`）是 `workspace_confirmation_auto_declined`
（同样 `fix_host_wiring`：Codex 的「完全访问」权限与 `codex exec` 都会这样，
把权限切到「请求批准」后重新打开即可弹框）；
路径越界是 `path_out_of_scope`（`narrow_the_path`，错误里列出允许的根）；
宿主既没给目录也不支持确认是 `no_workspace_root`（`configure_roots`，直接给
`TAVOTTO_MCP_ROOTS` 的用法）。给出的目录是整个用户主目录（或它的上级）是 `workspace_root_too_broad`
（`configure_roots`：在具体项目目录里启动宿主，或设 `TAVOTTO_MCP_ROOTS`）。`tavotto_health` 的
`root_authority.authorization` 不用先失败一次就能看到当前这一档。

## 已知限制

**启动命令是插件自带的 `./mcp/launch`（#266）。** Codex 的 MCP 配置（`codex.mcp.json`）只有一个
`command` 字符串、没有按平台分支，而 Windows 上 `python3.exe` 常常只是 Microsoft Store
的执行别名存根（macOS 12.3 起又没有 `python`，两边没有通用的名字）。所以插件自带一对
启动器：POSIX 上 Codex 执行 `mcp/launch`，它就是 `exec python3 "$@"`；Windows 上 Codex
按 PATHEXT 把 `./mcp/launch` 解析成同目录的 `mcp/launch.cmd`，它依次**真跑**
`TAVOTTO_MCP_PYTHON`、插件自管环境、`py -3`、PATH 上的 `python` / `python3`、
`%LOCALAPPDATA%\Programs\Python\Python3*`，跳过起不来的（商店别名），再把参数原样
交给第一个能跑的。仍然「插件装上了，但一个工具都看不见」时（这台 Windows 上一个能跑
的 Python 都没有），跑 `tavotto codex install` 把命令钉到一个验证过的解释器。

插件 0.17.0 在 Windows 上用的是 sh / cmd 同一文件的双语启动器：cmd 把它第一行的
shebang 回显进 stdout，真 Codex Desktop 上握手因此失败、一个工具都没有（引擎装好了也
一样）。这一版起拆成两个文件、`launch.cmd` 第一行就是 `@echo off`；还停在 0.17.0 的
Windows 用户升级插件（`codex plugin marketplace upgrade tavotto`）后新开会话即可。
`tavotto codex install` 的 interpreter 步从这一版引擎起也认得这种形状：stdout 在体检 JSON
之外多出任何一行都判「起不来」，把已装副本钉到一个验证过的解释器（旧引擎只看最后一行是不是
JSON，会把它判成起得来）。

（`pipx install tavotto` 那条已经好了：启动器会去读 Windows console script
`.exe` 里嵌着的 shebang，找到 pipx venv 的解释器。）

## 验证过什么、没验证什么

**MCP App 画布在真实 Codex Desktop 里的 iframe 渲染，验收做过一次，不是每个版本都做。**
2026-08-24 的记录（macOS 26.6.1，Codex Desktop 26.818.41509，codex-cli 0.149.1，
引擎与插件 0.9.2）在 [`docs/acceptance/codex-desktop-canvas.md`](../docs/acceptance/codex-desktop-canvas.md)：
真实握手、拒绝授权时不建会话、批准后任务内出现画布并能拖动回传。**当前发行版
（v0.15.0）没有重做这次验收**——历史通过不等于当前版本、当前 Codex 版本或所有
系统都通过；要说「画布在 Desktop 里可用」，先按那份文档的步骤再跑一遍并留证据。

每个版本都在跑的自动化是：

* MCP 协议层（`initialize` / `tools/list` / `tools/call` / `resources/list` /
  `resources/read`）在真 stdio 上跑通，见 `tests/test_mcp_roundtrip.py`；
* 九个工具在**没有 UI** 的情况下能走完 打开 → 改图 → 预检 → 导出 → 关闭；
* 画布逻辑（会话灌入、拖动→override→manifest 更新、错误透出、不建第二套状态）
  在 vitest 里有用例，见 `web/src/mcp/session.test.ts`；
* 资源声明形状（`text/html;profile=mcp-app`、`_meta.ui.resourceUri`、空 CSP）有断言。

自动化覆盖不到的是「Codex 真的把这块 HTML 塞进 iframe 并跑起来、握手成功、拖动能
回到 server」这一整条——只有真实 Desktop 验收能回答。装上插件后如果画布不出现，
工具照常可用（open/apply 的返回里会带 `canvas_ui` 说明画布为什么没出现）——那正是
fallback 的设计目的。

技术细节与取舍见 [ADR 0006](../docs/adr/0006-codex-mcp-app-and-publication-profile.md)。
工作区授权见 [ADR 0009](../docs/adr/0009-codex-workspace-root-authority.md)，真实桌面
验收步骤见 [codex-desktop-canvas.md](../docs/acceptance/codex-desktop-canvas.md)。
交接那条路（`tavotto open`）见 [ADR 0005](../docs/adr/0005-external-handoff-and-codex-plugin.md)。
发进官方插件目录的路线与缺口清单在
[`../docs/codex-plugin-distribution.md`](../docs/codex-plugin-distribution.md)。
