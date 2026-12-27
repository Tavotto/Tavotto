<h1 align="center">Tavotto：AI 画好的科研图，改到能直接投稿</h1>

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/Tavotto/Tavotto?label=release&color=111111"></a>
  <a href="https://github.com/Tavotto/Tavotto/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/Tavotto/Tavotto?style=flat&label=stars&color=111111"></a>
  <a href="https://pypi.org/project/tavotto/"><img alt="PyPI" src="https://img.shields.io/pypi/v/tavotto?label=PyPI&color=3775A9&logo=pypi&logoColor=white"></a>
  <a href="https://github.com/Tavotto/Tavotto/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-AGPL--3.0-111111"></a>
  <br>
  <img alt="macOS" src="https://img.shields.io/badge/macOS-000000?logo=apple&logoColor=white">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-0078D4?logo=windows&logoColor=white">
  <img alt="Linux (beta)" src="https://img.shields.io/badge/Linux%20(beta)-FCC624?logo=linux&logoColor=black">
  <img alt="Codex" src="https://img.shields.io/badge/Codex-412991?logo=openai&logoColor=white">
  <img alt="Claude Code (beta)" src="https://img.shields.io/badge/Claude%20Code%20(beta)-D97757?logo=claude&logoColor=white">
</p>

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.md">English</a> ·
  <b>简体中文</b> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.zh-TW.md">繁體中文</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ja-JP.md">日本語</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ko-KR.md">한국어</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.de-DE.md">Deutsch</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.es-ES.md">Español</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.fr-FR.md">Français</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.it-IT.md">Italiano</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Tavotto/Tavotto/blob/main/README.ru-RU.md">Русский</a>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/hero-window.zh.png" width="100%"
       alt="macOS 上的 Tavotto 桌面窗口，排版已保存到项目，已选中图 (a)，右栏显示它的位置、尺寸和缩放。">
</p>

**AI 画好了你的科研图，Tavotto™ 把它改到能直接投稿。** Tavotto 是免费开源的科研绘图排版工具：它可以打开 AI 或你的脚本已经画好的图（matplotlib；ggplot2 为实验性支持），也可以由数据文件直接出图，并在画布上修改标题、图例、曲线和版面，还能按毫米拼成多图版面。脚本一行不动，改动保存在项目文件夹内；导出之前，再按期刊规范（字号下限、栏宽、dpi）检查一遍。

<p align="center">
  <img src="https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/demo.zh.gif" width="100%"
       alt="图内编辑的演示：双击图 (a) 进入图内，选中图例，把它拖到新位置，再把字号从 8 pt 调到 10 pt，图随即重画。">
</p>

## 下载

<p align="center">
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS.dmg"><img alt="下载 macOS Apple Silicon 版" src="https://img.shields.io/badge/macOS-Apple%20Silicon-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-macOS-Intel.dmg"><img alt="下载 macOS Intel 版" src="https://img.shields.io/badge/macOS-Intel-2868b7?style=for-the-badge&logo=apple&logoColor=white&labelColor=1b1b18"></a>
  <a href="https://github.com/Tavotto/Tavotto/releases/latest/download/Tavotto-Windows-Setup.exe"><img alt="下载 Windows x64 版" src="https://img.shields.io/badge/Windows-x64-2868b7?style=for-the-badge&logo=windows&logoColor=white&labelColor=1b1b18"></a>
  <br>
  <a href="#pypi-安装linux-与服务器"><img alt="用 PyPI 安装" src="https://img.shields.io/badge/PyPI-pipx%20install-2868b7?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1b1b18"></a>
  <a href="#在-codex-里用-tavotto插件"><img alt="安装 Codex 插件" src="https://img.shields.io/badge/Codex-plugin-2868b7?style=for-the-badge&logo=openai&logoColor=white&labelColor=1b1b18"></a>
  <a href="docs/guide/ai-hosts.zh-CN.md#在-claude-code-中使用-tavottobeta"><img alt="安装 Claude Code 插件" src="https://img.shields.io/badge/Claude%20Code-plugin%20(Beta)-2868b7?style=for-the-badge&logo=claude&logoColor=white&labelColor=1b1b18"></a>
</p>

<p align="center"><sub>系统要求：Apple Silicon 需 <b>macOS 14</b> 及以上，Intel 需 <b>macOS 15</b> 及以上，或 Windows x64（Windows ARM 没有构建、也没有验证过）。Linux 走 PyPI（beta）。什么算支持，唯一出处是 <a href="docs/support-matrix.json"><code>docs/support-matrix.json</code></a>。</sub></p>

## 能做什么

### 从数据文件开始

在**从数据出图**中选择一个 CSV、TSV 或 Excel 文件，Tavotto 会在大图预览中给出几种画法。预览下方写明这张图依据哪些数据画成（分组、数值、未纳入的行及原因），另有一份简短清单只询问需要你确认的事项，例如误差棒表示 SD、SEM 还是 95% CI。点击**创建可编辑图**之前，不会生成任何图。连接 AI 后（激活 Pro 后默认使用 Tavotto Agent），打开数据文件时**读懂数据**会自动运行，把表名、列名与统计摘要发给所用的 AI；表头不明确时，可能发送少量含数据值的原文。**让 AI 整理数据**会发送文件内容以整理成表，选中模拟轨迹、结构或日志文件时会自动开始。各自发送哪些内容、如何关闭，见 [docs/privacy.zh-CN.md](docs/privacy.zh-CN.md)。

**图库**先展示各种图的样子和示例数据，选中一种，再换成你自己的数据。除柱形、折线、散点、箱线等常用图外，还可以绘制森林图、火山图、Bland-Altman 图、分峰拟合图、桑基图、雷达图、SHAP 蜂群图、山脊图等专业图。也可以添加一张论文图，让 Tavotto 按相同的图形与配色绘制你的数据；这张参考图只发给你连接的 AI，原图的数值与显著性标记不会照抄。

### 在图里改

双击一张图，Tavotto 把你的脚本跑一遍，并把那个 matplotlib `Figure` 留在内存里。从左边的树里选，或直接在画布上点标题、刻度、曲线、图例、箭头，改字号、颜色、线型或位置；拖动时图跟着光标走，松手时 matplotlib 才跑一次。[能改什么](docs/guide/editing-reference.zh-CN.md)。

比较各组的图可以标注显著性：选择两组并填写 P 值，图上即画出括号与星号。P 值由你填写，Tavotto 不做统计检验。

![在图 (a) 内部编辑：左边是元素树，页面在视野里，选中标题，右栏是它的内容、字体、字号和颜色。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/canvas-edit.zh.png)

### 把多张图排进一页

图按脚本画出来的尺寸放在以毫米计的版面上，可吸附、对齐，编成行、列或网格，一键加 (a)(b)(c) 标注，再在上面画箭头、比例尺和放大框。绘制示意图与收尾时，画布还提供钢笔与铅笔、锚点编辑、路径查找器、渐变与剪切蒙版；画布上绘制的内容导出为 PDF、SVG、EPS 和 PNG 时与画布所见一致。

![画布：三幅图排在 150 × 125 毫米的页面上，选中 (a)，右栏以毫米显示它的 X、Y、宽、高。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/layout.zh.png)

### 投稿前检查并导出

导出 PDF 时文字保持为真正的矢量文字，另可导出 PNG、TIFF 和 SVG（PNG、TIFF 可选 300 到 1200 dpi；单独导出一张有脚本的图时还有 EPS）。同时，图会按**最终物理尺寸**对照出版规范检查：字号低于下限、栏宽不对、位图分辨率不够。结果分为要改、需留意、无法核验和建议四类，不会锁住导出按钮；导出时仍未处理的项会记进随成图写出的投稿前检查报告。整页导出的 PDF 为每张分图附带书签与图层。[格式、等级与规范](docs/guide/export-and-preflight.zh-CN.md)。

**分享审阅**可为单张图或整份排版生成一个链接，合作者无需安装任何软件，在浏览器中即可针对具体元素留下意见。意见会回到**审阅**页签，助手可据此生成修改方案。

![导出弹窗：整版或每张图单独导出，PDF 与 PNG 600 dpi，按「通用可读性」检查显示 1 条建议。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/preflight.zh.png)

### 让 AI 改图，先看修改方案

向助手说明要改什么（「把图例移到左上角，7 pt」）。助手的回答可以直接点选、调整，图上随即显示效果；需要修改时，它会先给出**修改方案**：改后的图与具体改动，可对比前后、逐项取消勾选，一次应用且可一步撤销。需要改脚本的请求会在私有副本上完成；点击**应用**后，Tavotto 先自动保留两份备份，再写入你的脚本。可以用 ChatGPT 订阅（**Continue with ChatGPT**）或 Claude 订阅登录，也可以用 DeepSeek、Kimi、智谱 GLM、MiniMax、阿里云百炼、OpenAI、Anthropic 等的 API Key，或任何兼容的自定义地址；激活 [Pro](#pro) 后，内置的 Tavotto Agent 无需自备 Key 即可使用。除明确的「写回原文件」外，这是**唯一**会改动你脚本的路径，而且须由你发起。

![设置里的「改图助手」：最上面是 Pro 会员专享的 Tavotto Agent，下面是 DeepSeek、Kimi、智谱 GLM、MiniMax、百炼等，每家一个「连接」按钮。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/connect-ai.zh.png)

### 让 Codex 或 Claude Code 直接修改排版

通过插件或**设置 → 改图助手 → AI 编辑器**接入后，Agent 可以排列多张图，调整版面上箭头、文字与形状的样式和对齐，并添加依据数据定位的箭头、标签与显著性括线。每批改动保存前都会经过检查（不超出页面、不遮挡数据与文字、符合期刊的字号与线宽要求），并直接应用到你已打开的排版中（可一步撤销）。[各助手的接入方法](docs/guide/ai-hosts.zh-CN.md)。

### 在脚本原本能跑的环境里打开

Tavotto 会找到你写这个脚本时用的 conda、venv 或系统 Python，并在那里运行。找不到的包会点名告诉你，你自己的环境从不被修改。在终端里，`tavotto run -- python figure.py` 会接管你平时那条命令画出的图（[Beta](docs/compatibility/tavotto-run.md)）。

![运行关联脚本之后：素材库里 fig1_kinetics.py 显示「已生成 1 张图」，产出的图在新画布里打开，右栏显示它的尺寸和原始尺寸。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/run-script.zh.png)

### 排版随项目保存，早先的版本都能找回

排版在编辑过程中持续保存在项目文件夹内，移动或复制文件夹时，排版也会一并保留。时间线会在你停下编辑后（最多每两分钟一个）、以及导出、写回、打开和离开项目时自动留一个节点；⌘S（Ctrl+S）为当前版本命名。任一节点都可以和当前画布对比，再恢复；恢复之前的状态也会先保存下来。

时间线的**修改**视图列出当前图的每处修改及其前后值，任意一处都可以单独撤回，其余修改保持不变。

![右栏的时间线页签，列出两个命名的版本「三幅图」「下排 52 mm」，下面是一条自动保存的版本。](https://raw.githubusercontent.com/Tavotto/Tavotto/main/assets/readme/timeline.zh.png)

### 界面支持十一种语言

English、简体中文、繁體中文、日本語、한국어、Deutsch、Español、Français、Italiano、Português (Brasil)、Русский。首次打开时跟随系统语言，之后可在**设置 → 通用 → 界面语言**中切换。

## 为什么用它

|  | 改脚本再重跑 | 导进矢量编辑器收尾 | Tavotto |
|---|---|---|---|
| 把图例挪 3 毫米 | 改数字、运行、看、再改 | 拖一下 | 拖一下 |
| 知道点中的是图例而不是路径 | 在代码里 | 不知道 | 知道：标题、图例、刻度、数据系列、色条 |
| 数据更新后改动还在 | 在 | 不在，手工排版作废 | 在，回放到重新跑出的图上 |
| 以毫米排多图版面 | 在代码里手排 | 可以 | 可以 |
| 导出前按期刊规范检查 | 没有 | 没有 | 有 |

专业矢量编辑器的绘图工具仍然更全。它只是不知道你点中的那个东西是图例，也让图和画出它的代码分了家。

## Pro

现有的免费功能将始终免费。Pro 在此之上增加新功能：

| 功能 | 说明 |
| --- | --- |
| **Tavotto Agent** | 内置 AI 并附带额度，无需自备 API Key |
| **一键排版** | 一步排好整页的多张图，或单图内的多个子图 |
| **样式刷**（1.1 新增） | 保存一张图的颜色、线条与字体，点击即可套用到其他图或整份排版 |
| **机理图绘制**（1.1 新增，超前体验） | 写下主题，画出整张可编辑的矢量机理图；使用你自己的 AI 订阅 |
| **投稿核对** | 按期刊作者指南核对每张图，调整指南明确规定的项目，并保存待投文件与核对报告；期刊只接受 CMYK 时可直接存成 CMYK |
| **批注重改** | 在修改方案的预览图上留下批注，继续调整 |
| **外部审阅** | 每天可新建 20 个审阅链接（免费版为 1 个） |

授权方式（含买断）见 [tavotto.com/zh/premium](https://www.tavotto.com/zh/premium/)。激活授权码之前，Tavotto 不会发出任何授权请求。

## 如何开始使用

### 桌面版，三步

1. **安装。** 点上面的按钮下载，打开 `.dmg` 或运行 `.exe`。安装包自带 Python 和 numpy、matplotlib、pandas、scipy、seaborn、Pillow，不用自己装 Python。下载约 230 MB（macOS；Intel 版约 240 MB）/ 200 MB（Windows）。
2. **打开你的图或数据。** 把 matplotlib 脚本（`.py`）拖进窗口，打开存放绘图脚本的文件夹，或在**从数据出图**中选择一个数据文件。新手导览在真实工作台中以示例副本进行，带你完成一张图从数据到导出的完整流程。
3. **改图并导出。** 双击一张图进入图内编辑，在版面上排好，再点导出。写出任何文件之前都会先跑一遍投稿前检查。

Windows 安装包及其安装的全部程序文件均已代码签名。签名信誉尚在积累期间，首次运行时 SmartScreen 仍可能弹出提示：请点「更多信息 → 仍要运行」，或先对照 Release 页的 `SHA256SUMS.txt` 核验下载。更多见[安装详解](docs/guide/install-advanced.zh-CN.md)。

### 在 AI 编程助手里用

装了桌面版，就打开**设置 → 改图助手 → AI 编辑器**，在你用的编辑器那一行点**接入**。

| 助手 | 装了桌面版 | 没装桌面版 |
| --- | --- | --- |
| Codex | 点「接入」 | [Codex 插件](#在-codex-里用-tavotto插件) |
| Claude Code、WorkBuddy | 点「接入」 | [插件（Beta）](docs/guide/ai-hosts.zh-CN.md#在-claude-code-中使用-tavottobeta) |
| Cursor、VS Code、Trae、ZCode、Claude Desktop | 点「接入」 | [配置生成器（实验）](docs/guide/ai-hosts.zh-CN.md#在其他-ai-编辑器--客户端中使用实验) |
| DeepSeek Harness、MiniMax Code | 暂不支持 | [bundle（Beta）或配置生成器](docs/guide/ai-hosts.zh-CN.md#在-deepseek-harness-中使用-tavottobeta) |

### PyPI 安装（Linux 与服务器）

```sh
pipx install "tavotto[worker]"
tavotto
```

浏览器会打开 `http://127.0.0.1:5089`。需要 Python 3.10 及以上；Python 太旧时，`uv tool install --python 3.12 "tavotto[worker]"` 会自带一份。`tavotto --figures <目录>` 直接打开某个图库。更多（uv、SSH 连远程服务器、用你自己的 Python 环境）见[安装详解](docs/guide/install-advanced.zh-CN.md)。

在中国大陆从 PyPI 下载可能很慢甚至卡住，改用国内镜像：

```sh
pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/
```

## 在 AI 编程助手里安装

不用桌面版「接入」按钮时的 Codex 安装。其他助手，以及命令以外的细节，都在[完整说明](docs/guide/ai-hosts.zh-CN.md)里。

### 在 Codex 里用 Tavotto（插件）

只想在 Tavotto 里用 AI，不需要这一节：在应用里打开**设置 → 改图助手**即可。

> **普通用户不要克隆或构建这个仓库。** 源码安装只用于参与 Tavotto 开发。

| 你要做什么 | 需要安装什么 |
| --- | --- |
| Codex 画完图后，在 Tavotto 桌面窗口里继续拖拽修改 | Tavotto 桌面版 + Codex 插件（不需要 Python 引擎） |
| 在 Codex 里直接使用 Tavotto 画布、投稿前检查、修改与导出工具 | Codex 插件 + Tavotto Python 引擎 |
| 修改 Tavotto 本身 | 见下方「贡献者：从源码开发」 |

#### 完整的 Codex 集成

在终端依次运行：

```sh
codex plugin marketplace add Tavotto/Tavotto --sparse .agents/plugins
codex plugin add tavotto@tavotto
pipx install "tavotto[worker]"
```

在中国大陆，`pipx` 那一行卡住时改运行 `pipx install "tavotto[worker]" --index-url https://mirrors.aliyun.com/pypi/simple/`。

然后**关闭当前 Codex 会话并新开一个会话**。插件的 skill 与 MCP 工具不会在已经打开的会话里热重载。引擎是用 `pip`/`pipx` 装的话，`tavotto codex install` 会替你做那两条 `codex plugin` 步骤，并跳过已经正常的部分；`tavotto codex doctor` 只诊断、不改动。

<details>
<summary><b>Windows：插件已启用但没有工具，或只装了 Codex 桌面版（没有 Git，<code>PATH</code> 上没有 <code>codex</code>）</b></summary>

插件显示已启用却一个工具都没有时，运行 `tavotto codex install`。只装了 Codex 桌面版的话，跳过那两条 `codex plugin` 命令，交给 Tavotto：它会自己找到 `%LOCALAPPDATA%\OpenAI\Codex\bin\<一串哈希>\codex.exe` 这个自带的 CLI；Codex 起不来 `git` 时，改从 GitHub 下载插件发行分支的压缩包，并逐个文件对照构建清单：

```powershell
pipx install "tavotto[worker]"
tavotto codex install
```

没有 Python 引擎时，在 PowerShell 里手动做同样的事：

```powershell
$codex = (Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
$dir = "$env:LOCALAPPDATA\Tavotto\codex-marketplace"
Invoke-WebRequest https://github.com/Tavotto/Tavotto/archive/refs/heads/plugin-stable.zip -OutFile "$env:TEMP\tavotto-plugin-stable.zip"
Expand-Archive "$env:TEMP\tavotto-plugin-stable.zip" $dir -Force
& $codex plugin marketplace add "$dir\Tavotto-plugin-stable"
& $codex plugin add tavotto@tavotto
```

本地市场没有 `codex plugin marketplace upgrade`：升级用 `tavotto codex upgrade`，或删掉 `$dir\Tavotto-plugin-stable` 后重新下载。成因与症状见[完整说明](docs/guide/ai-hosts.zh-CN.md)和 [`codex-plugin/README.md`](codex-plugin/README.md)。

</details>

新会话里可以直接说：

> 用 Tavotto 画这张图。先运行 Tavotto 健康检查；健康后再画，最后在 Tavotto 里打开。不要安装或升级任何已经可用的组件。

插件装在你本机的 `~/.codex` 配置里，因此只有会读取本机插件的 Codex 界面才能加载它：终端里的 Codex CLI 与 Codex 桌面应用。不读取本机插件的界面（纯云端会话、不认 `~/.codex/plugins` 的 IDE 集成）永远不会出现 Tavotto 工具，先在终端的 `codex` 会话里验证。

#### 只交给桌面版收尾

装桌面版 + 插件（上面的两条 `codex plugin` 命令；这条路不需要 `pipx` 那行）。让 Codex「在 Tavotto 里打开」时，插件的 skill 会用自带的交接脚本完成交接，它会自己找到桌面版内置的命令行：

```sh
python3 <插件目录>/skills/tavotto-figure/scripts/handoff.py path/to/figure.py
```

别让 Codex 直接跑裸的 `tavotto open`：桌面安装包**刻意不改你的 PATH**，那条命令只在 PyPI 安装之后才存在。脚本与产物应放在同一目录，产物优先保存为矢量 PDF。

#### 让 Codex 代你安装

把下面一句完整发给 Codex：

> 请严格按照 README 的「在 Codex 里用 Tavotto（插件）」执行普通用户安装。不要 clone 或构建源码，不要运行 pnpm、npm、cargo、Tauri、测试或 editable install。只安装 Codex 插件和所需的 Tavotto 引擎，运行健康检查；需要新会话时明确告诉我并停止。

## 常见问题

**能直接改 matplotlib 生成的 PDF 吗？** 能，前提是画出它的脚本就在旁边：`tavotto open figures/Fig1.pdf` 会对应到同一项目里的脚本、重新运行，让你改图本身，而不是一张压平的图片。项目里找不到脚本的 PDF 仍然可以放进版面、排版、加标注和导出，但不能在图内编辑。

**会改我的脚本吗？** 不会。改动以 override 的形式存在排版里，回放到重新跑出的图上。「写回原文件」是一个明确的操作，还可以按项目锁死。可选的 AI 助手是另一个会改脚本的入口，且只在你主动发起时才改：它会先给出修改方案，点击「应用」后才写入脚本。

**数据会上传吗？** 不会。渲染、排版和导出都在你的电脑上完成。除非你使用审阅链接、Tavotto Agent 等本身需要上传的功能，Tavotto 不会上传你的图、脚本、项目或数据。你连接了 AI 时，请求只发给那个 AI，经它的命令行工具或直接发到它的 API。见[隐私](#隐私)。

**Claude、Codex、ChatGPT 写的绘图脚本能用吗？** 能。任何 matplotlib 脚本都行，包括 seaborn、pandas 画的图。让智能体来画时，脚本和产物放在同一个文件夹、产物存成矢量 PDF；插件会教智能体这个约定。

**要自己装 Python 吗？** 桌面版不用，它自带。PyPI 安装需要 Python 3.10 到 3.14。

**支持 R 与 ggplot2 吗？** 实验性支持。单面板的 ggplot2 图可以与 matplotlib 图放进同一版面，标题、坐标轴范围与刻度类型、颜色、柱、点、线和误差棒均可编辑。R 使用你本机已安装的版本，**用 R 运行**会自动查找。具体范围见 [`docs/support-matrix.json`](docs/support-matrix.json)。

**plotly、Pillow 画的图呢？** 它们不是 matplotlib 对象，不能在图内编辑。Tavotto 会如实说明，并可以请你连接的 AI 另存一份可编辑的 matplotlib 版新脚本，原脚本不动。

## 隐私

渲染、排版与导出都在本机完成。除非你使用审阅链接、Tavotto Agent 等本身需要上传的功能，Tavotto 不会上传你的图、脚本、项目或数据。

Tavotto 会主动：
- 在启动时检查更新，并在后台下载新版本（来自 GitHub Releases，或按时区使用 `dl.tavotto.cn`）；
- 每天至多同步一次期刊规范目录；
- 已激活 Pro 时，每天刷新一次授权（授权过期 30 天后停止）；
- 已接入 Codex 时，更新 Codex 插件；
- 存在审阅链接时，查询新的审阅意见。

匿名用量统计在你同意之前**保持关闭**，且从不包含图、脚本、路径或文字。诊断包保存在本机，经脱敏处理，只有在你确认后才会发送。详见 [docs/privacy.zh-CN.md](docs/privacy.zh-CN.md) 与[事件契约](docs/analytics/telemetry-events.md)。Tavotto 把文件放在哪：[docs/guide/files-and-data.zh-CN.md](docs/guide/files-and-data.zh-CN.md)。

Windows 安装包及其安装的全部程序文件均已代码签名，签名来自维护者的 Certum 代码签名证书或原发布者（Python、Microsoft）。完整内容见[签名政策](docs/code-signing-policy.md)。安全问题请走[私密报告](https://github.com/Tavotto/Tavotto/security/advisories/new)，不要开公开 issue。

## 参与开发

欢迎提 issue 与 PR，改动怎么验、代码库刻意守着哪些边界，见 [CONTRIBUTING.md](CONTRIBUTING.md)。提交 PR 需签署贡献者许可协议（CLA）：首次提 PR 时 CI 会提示，到 [cla.tavotto.com](https://cla.tavotto.com) 使用 GitHub 账号在线签署即可。反馈问题时，**设置 → 帮助与诊断 → 导出诊断包**会把通常需要的信息一次收齐（密钥与个人路径已脱敏）。在桌面版中，**帮助 → 报告问题**无需 GitHub 账号即可联系作者。

**贡献者：从源码开发。** 这条路只用于修改 Tavotto 本身，不是普通安装失败后的退路（构建界面需要 node 和 pnpm）：

```sh
git clone https://github.com/Tavotto/Tavotto.git && cd Tavotto
python -m venv .venv && .venv/bin/pip install -e ".[worker,dev]"
.venv/bin/python scripts/fetch_fonts.py   # 批准的字体（不在 git 里）
python scripts/build_frontend.py
.venv/bin/tavotto
```

## 基于 Tavotto 的项目

以下项目基于 Tavotto 的开源代码开发，由各自的作者维护，并非 Tavotto 官方项目。如需收录你的项目，欢迎提交 PR。

| 项目 | 简介 |
| --- | --- |
| [omicverse/tavotto-omicos](https://github.com/omicverse/tavotto-omicos) | OmicOS 的 Figure Studio 运行时，基于 Tavotto 修改 |
| [eveque-dev/fig-weave](https://github.com/eveque-dev/fig-weave) | 面向 Python 与 R 的科研图表编辑 |
| [hongzhongDaLv/r-tavotto-web](https://github.com/hongzhongDaLv/r-tavotto-web) | 通过 WebR 在浏览器中运行 R 的 ggplot2 编辑器 |
| [pawafa666-eng/plot-workbench](https://github.com/pawafa666-eng/plot-workbench) | Windows 本地科研绘图工作台，支持模板与 Excel/CSV 导入 |
| [ljpyztd-cyber/BatFig-Public](https://github.com/ljpyztd-cyber/BatFig-Public) | 面向电池与材料研究的本地 Matplotlib 图表编辑器 |
| [w1-23/WORKBENCH](https://github.com/w1-23/WORKBENCH) | 复用 Tavotto 编辑模块的独立图件工作台 |

同时感谢所有贡献代码的朋友，特别是为计算图表（SVG）付出大量心血的 [kingside33](https://github.com/kingside33)，以及每一位提交问题反馈的用户。

## 支持项目

Tavotto 免费开源，由一个人维护。如果它为你节省了时间，欢迎支持它的持续开发：在 **爱发电** 用支付宝或微信支付，或在 **Ko-fi** 一次性或按月支持。支持完全自愿，不解锁任何功能；钱用在哪里、支持者墙，见 [tavotto.com/zh/support](https://www.tavotto.com/zh/support/)。

<p>
  <a href="https://afdian.com/a/Tavotto"><img alt="在爱发电支持 Tavotto" src="https://img.shields.io/badge/%E5%9C%A8%E7%88%B1%E5%8F%91%E7%94%B5%E6%94%AF%E6%8C%81-946CE6?style=for-the-badge"></a>
  <a href="https://ko-fi.com/tavotto"><img alt="Support Tavotto on Ko-fi" src="https://img.shields.io/badge/Support%20on%20Ko--fi-FF5E5B?style=for-the-badge&logo=kofi&logoColor=white"></a>
</p>

### 赞助者

在 [爱发电](https://afdian.com/a/tavotto) 选择**赞助人**方案、或在 [Ko-fi](https://ko-fi.com/tavotto/tiers) 选择每月 $50 **Sponsor** 档的支持者，会带头像列在这里，赞助期间一直保留。图片自动更新。

<a href="https://www.tavotto.com/zh/support/"><img src="https://www.tavotto.com/api/supporters/sponsors" alt="Tavotto 赞助者" width="720"></a>

## 许可证

[AGPL-3.0-only](LICENSE)。

自己使用、修改、在实验室内部部署都不受限制，**用它排出来的图和导出的 PDF 完全属于你**——许可证不影响你的作品。受约束的是分发：如果你把改过的 Tavotto 分发给别人，或架成别人能通过网络访问的服务，需要向这些用户提供对应的源码。

### 贡献

贡献按 Tavotto 贡献者许可协议（CLA）接受：**你保留自己贡献的著作权**，同时授权项目在社区版许可证下继续分发它，并在适用时按另行约定的商业条款分发。Tavotto 的著作权人可以提供另行授权的版本。

首次提交 PR 时，CI 会提示你到 [cla.tavotto.com](https://cla.tavotto.com) 使用 GitHub 账号在线签署个人 CLA（经著作权人联署后生效）。企业贡献及其他详情见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [docs/legal/](docs/legal/)。

### 商标

**Tavotto™** 是 Tavotto 项目的未注册商标。开源的著作权许可不等于商标许可：欢迎 fork，也可以说明自己基于 Tavotto，但不应让人误以为是官方发行版。见 [TRADEMARKS.md](TRADEMARKS.md)。

---

如果 Tavotto 为你节省了一个下午，欢迎为仓库点亮 Star。
