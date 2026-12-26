# ADR 0215：从数据到图——模型自己写准备 / 分析脚本并运行（护栏）

日期：2026-11-27 · 状态：**Accepted**（维护者 2026-11-27 看过决策页六件事后回复「都按同意」；实现分期见第六节，尚未开工）
**1.0 收敛纪律：新增产品能力。维护者 2026-11-27 给豁免（决策页第 6 条「给 1.0 豁免，并按这个顺序做」，回复「都按同意」），登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0178 从数据到图 v2](0178-data-to-figure-v2.md)、[0138 TAF](0138-tavotto-ai-foundation.md)（Task Core、§四「safe 档不是沙盒」）、
[0147 内置 agent 循环](0147-builtin-agent-runner.md)、[0143 转换成可编辑脚本](0143-convert-to-editable.md)、[0141 写入根绊线](0141-mcp-write-root-tripwire.md)、
[0194 修复的工作区](0194-ai-fix-workspace.md)、[0197 AI 修复的试错](0197-ai-fix-experiments.md)、[0200 托管网关](0200-hosted-ai-gateway-quota.md)。

## 问题

维护者 2026-11-27：「如果我把这些数据直接扔给 Claude 和 Codex，他们都能够直接分析画图，但是 Tavotto 为什么就在这里如此受限。我们要在这里找出来原因，在最大的地方给它补齐。」
举的例子是一份 3.6 GB 的 LAMMPS 轨迹（`.lammpstrj`，595 帧 × 11.5 万原子）。

原因只有一个：**这条路上被执行的代码只能出自 Tavotto 写好的模板，模型一行分析代码都不写**（`ai_data_task.py` 模块说明：「这里不调模型……被执行的代码完全出自模板」；
0178 决定 1 与「不做：模型写 matplotlib」；0138 §四「数据出图 v1 因此不执行模型写的代码」）。连了 AI 也只让它指认哪一列是横轴 / 纵轴 / 分组（「读懂数据」）。
于是每遇到一种新数据——轨迹、两行表头、小数逗号、要先算再画的量——都得先由我们写一段规则或模板。同一天的记分表（90 张表，不连 AI）：
规则路修了一轮之后「好 + 可接受」71%，剩下 26 张画错 / 画不出，全是「读不进」或「要先整理 / 先算」的表。

维护者此前已定的方向（2026-11-18 / 11-19，原话见当时的记录）：配方与模型生成脚本两条路都做；模型在工作区内可写、工作区外只读；可以用命令行、可以联网；
摘要不够时能拿到完整数据文件；自带模型即可用；Windows 不做系统沙盒，「如果写了外部目录，用一下 hook 就好了」；「只能写在工作区内」做不到强制的地方要如实告诉用户。

## 决定

### 一、主路是「两段式」：模型写准备脚本，画图仍走配方

连了 AI 时，一次数据出图分两段：

1. **准备（模型写代码）**：模型看文件开头、抽样与摘要，自己写一个**准备脚本**（Python），把原始文件读成一张整洁的表（CSV）。
   读不认识的格式、合并两行表头、换小数点、逐帧汇总轨迹、按公式算出新的一列，都在这一段。脚本在候选区里试跑，报错喂回给模型改，有轮数上限。
2. **画图（配方）**：在准备好的那张表上，模型**选用或组合现有配方**（0178 的十二类图型），由模板生成画图脚本。
   这一段的核对原样保留：数据指纹与父进程算的期望值逐字节相等、画了多少行、哪些行没画、误差线取自哪几列。

为什么不是「模型直接写一整个 matplotlib 脚本」：现有的核对（期望指纹、`goal.rows_plotted`、没画的行）都建立在「画图脚本出自模板、调用同一份运行时函数」上，
模型自由写的画图脚本一条都用不上。两段式把「模型的自由」放在读取和整理上（用户数据千奇百怪的地方），把「可核对」留在画图上（科学上最怕画错的地方）。
这也是轨迹「先汇总成表再出图」（`ai_data_traj`）的同一个形状，并对得上维护者的原话「模板……供大模型在思考其科学性后选用」「可以进行组合或者拓展」。

**核对分三档，界面如实写**（「依据」那一句与问题面板）：

| 档 | 什么时候 | 能核对到什么 |
|---|---|---|
| A 表直接画 | 原始文件本身就是整洁的表（今天的路） | 全部：数据没变、每个数画对、哪些行没画 |
| B 准备 + 配方 | 模型写了准备脚本 | 画图这一段同 A（对象是准备好的表）；准备这一段只有**来源证明**：原文件 sha256、准备脚本的 sha256、读进多少行 / 帧、写出多少行、丢了多少行及原因（脚本必须自己报）。**「整理 / 计算本身对不对」不核实**，界面写明「这张表由 AI 写的脚本整理得到」并可一键打开脚本 |
| C 自由画图脚本 | 配方画不了的图，用户明确要 | 只有「数据文件没被改、脚本跑得出图」；数据核对结论是 unknown，界面写「未核对」 |

C 档不在第一期。

### 二、「工作区」是什么，脚本落在哪

本 ADR 里的**工作区 = 用户选的那个项目文件夹**（界面上的「项目」）。与 0194 里的「工作区」（Tavotto 自己的 `tavottofile/` 目录）不是一回事，下文不混用。

落盘照「转换成可编辑脚本」（0143）已经走通的形态，不改 Task Core 的写入放行：

- 模型的一切读写、试跑都发生在**候选目录**（Tavotto 自己的目录）里：项目文件经只读快照进来，脚本往项目里写的东西被改道到暂存区（0141 改道模式），**项目里一个字节不变**。
- 用户在界面上**采用**之后，后端才用 `scriptlock.create_script`（只新建、已存在就失败）把三样东西放进 `<数据文件夹>/tavotto_figures/`：
  准备脚本、准备好的表（CSV，开头几行 `#` 记来源文件名 / 字节数 / sha256 / 脚本名）、画图脚本。
- 原有的脚本与数据永远只读；模型只能改 / 删它自己在这次任务里新建的文件。
- 失败、取消、超限：候选目录整个丢掉，项目里什么都没有发生。

### 三、写入范围到底拦不拦得住（平台 × 连接方式）

维护者定的是「只能写在工作区内，做不到强制要如实说」。下面每一格只写三种之一：**拦得住** / **事后发现** / **不保证**；没有实测过的写「未验证」。

| | 内置循环（自带 Key、ChatGPT 账号登录） | Codex CLI 订阅 | Claude Code CLI 订阅 |
|---|---|---|---|
| 工具层的写文件 | 拦得住（路径判据只有一处 `_resolve`，realpath 必须在候选目录内） | macOS / Linux：CLI 自带系统沙盒（`workspace-write`），是 CLI 的行为不是 Tavotto 的保证；Windows：已知故障，现由 Tavotto 代写 | 只有权限规则，没有系统沙盒；钩子（PreToolUse）可拦工具层的写——**未验证** |
| 模型写的 Python 在进程内写文件 | macOS / Linux：拦得住（绊线 + 系统沙盒 `sandbox-exec` / `bwrap`）；Windows：绊线拦 Python 层的写（**Windows 上未验证**），`ctypes` / C 层绕得过 | 同左列（由 Tavotto 代跑时） | 同左列（由 Tavotto 代跑时） |
| 模型跑的命令 / 脚本起的子进程 | macOS / Linux：拦得住（`cmdsandbox` 第①档：可联网、只许写清单内目录）；**Windows：事后发现**（没有系统沙盒，只有起跑快照 + 项目指纹，查到后不自动还原、告诉用户） | macOS / Linux：靠 CLI 的沙盒；Windows：**不保证** | 三个平台都是**事后发现** |

要点，请维护者特别留意：**Windows 上「跑命令」这一格做不到拦住。**「用一下 hook 就好了」能覆盖的是 Python 进程内的写（绊线）和 CLI 工具层的写（钩子，待实测）；
命令自己起的进程往工作区外写，在 Windows 上只能事后靠快照与指纹发现。所以第一期在 Windows 上**不开「跑任意命令」**，只开「跑模型写的 Python」；
任意命令在 Windows 上要不要开、怎么告诉用户，放到第二期单独定。

读取：工作区外只读，沿用 `fixtools/readscope`（主目录 + 项目根 + 环境前缀；凭据目录硬拦 `DENY_HOME_RELATIVE` / `DENY_NAME_PATTERNS` 不放开）。

### 四、发给模型什么（隐私）

维护者 2026-11-27 亲批的那句——「「读懂数据」会把表名、列名、每列的类型和统计摘要，以及每列最多 20 条文字样本发给你连接的 AI；数据行本身不会发送。」——
**只对「读懂数据」这一步成立，不覆盖本 ADR 的路**。走这条路时模型会拿到：

- 文件开头若干行、抽样的数据行（它要看懂格式就必须看到真实的行）；模型需要时可以读工作区里文件的任意部分（维护者 11-19：「当模型需要的时候，它也要能够获得完整的数据文件」）；
- 它写的脚本的运行输出与报错（可能带数据片段、文件路径）；
- 第二期起：它跑的命令的输出；它可以联网（搜索知识、装包）。

所以：① 这条路需要**新的一句隐私说明**，措辞由维护者本人定，定之前不开；② `docs/privacy.md`「Optional AI assistant」一节要补逐项清单（这本来就是数据出图开关打开前的欠账）；
③ 大文件不进上下文——只给开头、抽样与模型自己写的脚本算出来的小结果；④ 数据里的文字可能诱导模型把内容外发（联网之后才成立），维护者 11-19 知情并仍选联网，照录为已接受的风险；
⑤ 遥测照旧不收脚本、路径、列名、图里的文字。

### 五、上限与收场

- 每次任务：轮数、token、墙钟时间、试跑次数都有上限（沿用内置循环的 `Limits` 与 Task Core 的 `Budget`；初值照转换任务：32 轮 / 80 万 token / 900 s，试跑 ≤ 6 次，实测后再调）。
- 结束原因是闭集（沿用 `agent_runner`：completed / max_turns / budget / tool_error_loop / auth / quota / refused / network / cancelled / internal）。失败不抛异常、不留半成品。
- 准备脚本的硬要求（提交前检查，不满足就不让采用）：能解析；只读原始文件；输出恰好一张表到指定位置；自己报告读了多少、写了多少、丢了多少；同一输入重跑两次输出字节相同（不许带时间、随机数）。
- 所有用户当小白：任何一种失败都落到一个明确的终态——「改用不连 AI 的办法画」（退回规则路）、「换一句话再试」、「打开脚本自己改」——不出现报错卡死。
- 花费：自带 Key 时照现有计价表在任务结束后显示本次花费；托管网关需要新增一类任务与上限，不在本 ADR。

### 六、分期（顺序请维护者定）

1. **第一期：内置循环 + 跑模型写的 Python**（自带 Key、ChatGPT 账号登录）。新工具集 `data_prepare`：读文件片段 / 抽样、新建与修改自己的文件、`run_python`（复用 `fixtools/trial.run_python`：绊线 + 禁起子进程 + 有就套系统沙盒）、`check`、`finish`。
   没有任意命令、没有联网。这一期就能接住轨迹、脏格式、两行表头、先算再画。
2. **第二期：命令行与联网**（复用 `cmdsandbox` 第①档）。macOS / Linux 先开；Windows 单独定（见第三节）。
3. **第三期：订阅登录的 Codex / Claude Code CLI 当 agent**。前提是在三个平台用真 CLI 实测写入行为（错题本 L-130），Claude 的钩子实测通过。
4. C 档自由画图脚本、托管网关任务类别：另立。

规则路（不连 AI）继续保留：没连 AI 时的兜底；它的读表与配方同时是第二段的地基。但**不再往规则路里堆新格式**——只修明显的读表缺陷。

### 七、怎么算做成

验收集（已有，在本机）：记分表里规则路「画错 / 画不出」的 26 张表，加 `.lammpstrj`、ReaxFF `species.out`、两行表头的表。
报：完成率（按同一份事先写好的期望评档）、每张表的花费与耗时、失败的终态分布、「原本画对的有没有被改坏」。
真模型只在本机跑、报实际花费；Windows Lab 与 CI 不跑官方模型。第三节里每一个「未验证」的格子在对应那一期开工前实测并回填。

## 要一并修订的地方（合入本 ADR 的实现时）

- 0138 §四「数据出图 v1 因此不执行模型写的代码」、`docs/implementation/ai-foundation/04-security-model.md` §三的推论与 §九第 3 条「不把 safe worker 当成执行模型代码的沙盒」（本 ADR 不拿 safe worker 当沙盒，用的是候选目录 + 绊线 + 系统沙盒，但文字要对上）。
- 0178 决定 1 与「不做：模型写 matplotlib」两处：改成「画图脚本仍出自模板；读取与整理可以由模型写（0215）」。
- `docs/privacy.md`、`docs/1.0-release-readiness.md` §1.8、`docs/rules/backend/ai-data-figure.md` 数据出图一节。
- `agent_runner/__init__.py` 过时的模块说明（写着「还没有接进 ai_bridge」）。

## 维护者的裁决（2026-11-27）

决策页把六件事连同推荐列给维护者，回复原话：「都按同意」。即：

1. 两段式（模型写准备脚本，画图仍走配方）与三档核对口径——同意。
2. 准备这一段「算得对不对」不自动核对，只给来源证明，并如实写在界面上——同意。
3. 第一期三个平台都只开「跑模型写的 Python」，不开任意命令、不联网；命令行与联网放第二期，macOS / Linux 先开，Windows 到时单独定——同意。
4. 新隐私说明，采用草稿原文：「「让 AI 整理数据」时，AI 会读到这份文件的内容（开头、抽样的行，需要时是更多内容）和它写的脚本的运行结果；这些会发给你连接的 AI。」
   实现时外发范围若与这句有出入，要重新给维护者看；这句放在界面哪里、真页面长什么样，落地前仍要给维护者看。
5. 采用之后才往项目里写文件——同意。
6. 给 1.0 豁免，仍在默认关的实验开关（`ai.taf.enabled`）后面；分期顺序照第六节——同意。（总开关已改为 `ai.data_figure.enabled` 并于 1.0 默认打开，见文末 2026-12-01 修订；子开关 `ai.data_figure.prepare` 曾默认关，2026-12-04 起默认打开，见文末同日修订。）

## 修订（2026-11-28）：用户用自己的话说想分析什么——数据页要有对 Agent 说话的入口

维护者指出（原话）：「按照我们现在这个路径，是不是缺少了用户直接和Agent对话，说希望分析这组数据的什么内容的入口，没有直接和Agent沟通的桥梁，只能点击按钮出图」。

核实的现状：数据页全是点选（选文件、选「看图目的」——一个只用来重排已有备选的闭集、回答规则问的选择题、换横轴 / 纵轴）；没有任何地方能打一句话。后端的数据准备任务本来就带「用户的请求」（首条消息末尾的 `Request from the user:`，`RunEnvelope.instruction`），但没有入口把这句话送进去；本 ADR 原文也只在失败收场处提到「换一句话再试」。如果接线时只做一个「让 AI 整理这份数据」的按钮，就又回到「只能点按钮出图」，没有补上本 ADR 要补的缺口。

决定（维护者同意）：**「说一句话」是第一期接线的一部分，不另拖一期。**

1. 数据页选中文件后有一个输入框，用户直接说想分析什么（「每一帧的平均 z 坐标」「沉积速率随粗糙度怎么变」）；不说也行，留空时用默认的那句（把这份文件整理成能画图的表）。
2. 这句话送给模型，决定准备脚本算什么（哪些量、怎么聚合、丢哪些行）；出图仍走第一节的两段式——从现有配方里选 / 组合。
3. 结果出来后可以**接着说**（「改成按时间分段平均」）：在同一个任务里继续改准备脚本，不从头来。第五节的上限（轮数、token、墙钟、试跑次数）按**整个任务**计，不因多说了几句而重置；到上限的收场不变。
4. 没连 AI 时输入框不出现，照旧是规则路。
5. 这句话只进数据准备任务，**不**改规则路的选列与推荐，也不进遥测。

随之而来、落地前仍要给维护者看的两件事：

- **隐私说明的范围变了**：已批准的那句讲的是文件内容与脚本运行结果，没有讲「你打的这句话也会发给你连接的 AI」。外发范围有出入，改后的句子要连同真页面重新给维护者看。
- **新界面**：输入框放哪、多轮时之前说过的话怎么显示，先出本地真页面（浅色 + 深色）再开 PR；界面硬规则照旧（一句话、不撑大卡片、不加带底色的状态块）。

第七节的验收随之加一条：验收集里的每份数据，除了默认那句，还要各配一句具体的分析要求来跑（例：`.lammpstrj` 配「每一帧每种原子的个数」），如实报成功 / 失败。

## 修订（2026-11-28）：第一次真模型验收——整理这一段很稳，「画哪张图」会把用户的话丢掉；收尾时让模型顺带给默认画法

后端内核合入（#2356）后第一次用真模型驱动（本机，OpenAI 官方端点 `gpt-6.2-sol`，进程内 `loop.run` + `make_hooks`，数据是公开数据集、自造的脏表、自造的小 LAMMPS 轨迹与 `species.out`；维护者真实的 3.6 GB 轨迹**没有**跑）。

**第一段（模型写准备脚本）**：15 项全部 `finish`，每项 6–8 轮、19–34 s，没有一项撞到上限（32 轮 / 900 s / 6 次试跑 / 3 次 check）；33 MB、33.7 万行的表 24 s。合计约 31.6 万输入 / 1.3 万输出 token。两行表头展开成长表、宽表转长表、5.4 万行聚合成 5 行均值 ± 标准差、轨迹按帧数原子 / 求 z 的均值与最大值、`species.out` 取两个物种——都对。

**第二段（把 `out.csv` 交给规则选图）**：15 项里推荐的图 7 项对、3 项不理想、5 项画错（逐项人工判，没有预先写好的标准答案）。典型的错：「看油耗和马力的关系，按气缸数分组」——表整理对了（车型、气缸数、马力、油耗），规则却拿气缸数当横轴。**模型整理表时知道哪列该当横轴 / 纵轴 / 分组，但工具没让它说，表一交出去意图就丢了。**

决定（在做端点之前改，免得接口定型后再动）：

1. `finish` 多一个可选的 `plot`：`{"y": [列], "x": 列|null, "group": 列|null}`，都是**输出表**的列名。父进程按通过检查的那张表核（`Checker.suggest`）：`y` 只收数值列、去重、至多 8 个；`x` / `group` 只收表里有的列、不与 `y` 相同、彼此不同；`y` 一个都不合法就整份不收。不合法的逐项丢掉，**收不收都不改变这次任务的结论**。
2. 留在候选的 `meta.json`（`suggested`），只读入口 `candidate_roles(sid)`；**不进任务历史**（列名不进历史）。表重新 `check` 过，上一份建议作废。
3. 它只是之后出图的**默认值**：用户在下拉里选了别的就以用户的为准。没有新出站（方向是模型 → 应用）。
4. 系统提示词加一段「做哪张表」：请求没说要分析什么时，做研究者最可能拿去画的那张、小到能读的表——轨迹 / 长日志是每帧一行的汇总量，不是每个原子一行。（上一轮默认那句对轨迹导出了每个原子一行的长表；改后是每帧的原子数与 z 的最小 / 平均 / 最大。）

重跑 10 项（同一型号）：模型给的建议 10 项都说得通。但「建议 → 现有 `propose` 的 `answers`」不是照抄就行，接 `propose` 的那个 PR 要解决、并用这批存下的表回放验证：

- 文字列当横轴（「按处理比较」）在现有规则里是**主分组**而不是 `x`：要翻译成 `x: none, group: 那一列`。
- 多条纵轴有上限：6 个物种只画出了 1 个。
- **每个类别一行**的表（问卷计数、成分占比、均值 ± 标准差）规则里没有柱 / 点的画法，仍给分布图；中文的「均值 / 标准差」列也没被认成现成的误差列。这两条与模型无关，是规则路自己的缺口。

## 已知盲区（如实写）

- 绊线只防「合作但有 bug」的脚本：`subprocess`、`ctypes`、C 层 `fopen` 绕得过；在 Windows 上没有验证过（8.3 短名、UNC、大小写）。
- Windows 没有系统沙盒；`run_python` 在 Windows 上只靠进程内守卫（0197 已接受的同一条风险）。
- 外部 CLI 的沙盒与写入行为是 CLI 的行为，不是 Tavotto 的保证；只在 macOS 实测过一次（风险登记 R-03）。
- 模型写的准备脚本「算得对不对」没有任何自动核对；用户能做的是打开脚本看，以及看「读进 / 写出 / 丢掉」的行数。

## 接线第 1 期：会话层与接口（2026-11-30，只有后端）

范围：把已合入的内核（`ai_data_prepare`）接成**会话 + HTTP 接口**。**没有界面入口**，默认关；前端、文案、隐私说明放哪里与长什么样、与出图提交的原子合并、`ai_data_propose` 的接线都在后面的 PR。

**进程边界（核实结论）**：循环在 Flask 进程的工作线程里直接 `loop.run`，与修复会话同形（[0149](0149-fix-toolbox.md) D2b「内置执行器的循环在本进程线程里跑」）。
0147 §一说的「独立子进程」是改图 / 转换那两套工具集的跑法，不是对所有任务的要求；0215 第二节（候选目录 + 绊线 + 系统沙盒）与第四节都没有要求循环在子进程。
本任务的理由是**两个父进程回调**：`run_script` / `check` 要用 `fixtools.trial.run_python` 与候选目录的账（输入 / 输出 sha256、两次字节相同），这本来就只能在父进程里做；循环本身只调模型、调工具。三条必须成立且有用例看护：
模型写的代码只经 `trial.run_python` 的受限子进程（循环线程里没有 `exec` / `import` 它）；密钥只在内存（`HttpModel` 与会话的 `Redactor`，写进 `prepare.py` 的内容含密钥就拒写）；`agent_runner` 与新模块保持纯标准库（Flask 父进程 import 链）。
没有 IPC，`ai_data_prepare.inprocess_agent` 只剩测试用。

**开关**：两个都显式 `true` 才可用（子开关 `ai.data_figure.prepare`，读 `config.ai_settings()["data_figure"]["prepare"] is True`；与在途 #2422 把数据出图总开关挪进去的 `ai.data_figure` 同一命名空间），缺一个一律 404。总开关（当时读 `ai_figure_edit.enabled()`，`app._data_prepare_gate` 里一处；`taf_disabled`；现读 `ai.data_figure.enabled`，见文末 2026-12-01 修订）与本功能自己的子开关 `ai.data_figure.prepare`（`prepare_disabled`，默认关——2026-12-04 起默认开、显式 `false` 才关，见文末同日修订）。

**状态机**：`running`（`phase` ∈ reading / writing / running / checking）→ `ready` / `failed`（`reason`）/ `cancelled`；`ready` →（接着说）`running` → `ready`；`ready` →（采用）`adopted`。
`phase` 闭集：`reading writing running checking cancelling`。`reason` 闭集：`max_turns budget tool_error_loop auth quota refused network internal cancelled timeout check_not_passed`。

**接口**（会话鉴权照常，sid = 12 位小写十六进制、按项目隔离）：`POST /api/ai/data-prepare/start`（`{data, instruction?, client_request_id?}`）、`GET /api/ai/data-prepare/<sid>`（轮询）、
`POST …/<sid>/cancel`、`…/continue`（`{instruction, client_request_id?}`）、`…/adopt`、`…/discard`。轮询只有闭集码与整数：`{sid, state, round, phase, reason, last_round, has_result, budget: {turns, tokens, seconds, checks: [已用, 上限]}, result?: {rows_in, rows_out, dropped_rows, columns, numeric_columns, accounting, determinism}}`；
不含文件内容、列名、路径、用户的话、模型的话、脚本输出。稳定码：`prepare_disabled prepare_no_connection prepare_source_invalid prepare_input_invalid prepare_busy prepare_not_found prepare_not_ready prepare_budget_exhausted prepare_python_unavailable`，
加内核已有的 `prepare_exists prepare_candidate_changed prepare_target_exists data_changed figures_dir_unusable prepare_names_exhausted data_folder_not_writable disk_full`。

**上限与累计**：总量取第五节（32 轮 / 80 万 token / 900 s、试跑 ≤ 6、check+finish ≤ 3；数据原文累计 ≤ 384 KiB、脚本输出累计 ≤ 120 000 字符）。**同时运行 ≤ 2 个会话，运行中 + 待采用 ≤ 8 个，同一份数据已有一个在跑再起 = `prepare_busy`**；终态的只留最近 8 个。
**接着说**（本 ADR 2026-11-28 修订第 3 条）= 同一个会话 id、新的候选目录（放上一个 `ready` 候选 `prepare.py` 的原字节）、新的一轮 `run_task`；第 N 轮的上限 = 总上限 − 前面各轮已用，
**七项都累计不重置**：轮数、token、墙钟（各轮实际运行时间之和，用户看结果的空闲不算）、check 次数、试跑次数、数据原文累计量、脚本输出累计量（后四项经 `PrepareHooks.resume` 带进 `PrepareSession`）。
再跑一轮前先算剩余：轮数 < 2、token < 20 000、墙钟 < 50 s（`Checker.check` 全量那一遍的最短要求）或 check 次数已满 = `prepare_budget_exhausted`，**一次模型请求都不发**。
这一轮失败 / 取消 / 超限：只删新目录，会话回到 `ready`，上一轮的可用结果原样保留（轮询的 `last_round` 记这一轮的结局）；成功才换过去并删旧目录。续跑期间 `ready` 的结果不对外（不能采用、不能再接着说、不能弃用，`table_path()` 回 None）。
首条消息改为说明 `prepare.py` 已存在，并带上本任务里之前**成功轮次**的用户请求（已发给过同一个 AI，不是新增外发内容；失败 / 取消的那一轮的话不列，因为脚本没有回答它）。

**取消**：经 `ai_tasks.cancel`（与「进入提交」互斥的那道门，不另置旁路 Event）。第一轮 = 会话 `cancelled`、候选清掉；「接着说」那一轮 = 只放弃这一轮，会话回到 `ready`。取消的 Event 一路传给 `fixtools/trial.run_python(cancel=…)`（可选参数，缺省 None 时行为逐字不变）：等子进程时每 ≤ 0.1 s 看一次 Event，置位就走**与超时同一条**收场路径（POSIX 杀进程组 / Windows `proc.kill()`、收尾、清理），返回 `status: "cancelled"`（与 `timeout` 可区分，调用方不把它当脚本失败喂给模型）；沙盒、读写白名单、`tamper`、环境、资源上限一行没动。循环在两次模型请求之间停。置位到线程收尾之间仍有一小段，期间轮询是 `state: running`、`phase: cancelling`（闭集值）；停下后第一轮变 `cancelled`（候选清掉），接着说的那一轮回到 `ready`。

**清理**：候选目录超龄（24 小时）由 `prune_expired` 删（建新候选时与启动时各一次，只按年龄，不清「不是我的」——两个 Tavotto 进程可能共用数据目录）；会话表里待采用超龄 / 候选目录没了的会话下次访问时摘掉；失败 / 取消 / 超限即时删；进程退出没有额外动作（线程是 daemon，残留靠超龄清理，同修复会话）。
采用只一次（`adopting` 门 + 终态 `adopted`，重复点击不会得到 `_2` 号副本），失败（目标已存在 / 目录不可用 / 写失败）会话仍是 `ready`、结果还在、项目里不留半套。

**隐私与记录**：日志只记会话号、状态与闭集码、轮数，不记指令、文件名、路径、列名、脚本、模型输出；异常只记类型名（不带 traceback，路径会出现在消息里）。不发遥测事件（**修订 2026-12-04**：整理会话第一轮失败 / 取消时发一条匿名结果事件 `data_figure_result`，只含闭集原因码与轮数，见 [ADR 0231](0231-data-figure-feedback-loop.md) 三期；会话号、指令、脚本、对话一概不发）。任务历史库里的 `user_intent` 是占位 `data_prepare`（用户的话只在内存里）；
但任务契约的 `input_refs` 带数据文件的项目相对路径，与别的数据任务一样落在本机的任务历史库里（不进日志与遥测）。解释器 = `pool.resolve_worker_python(项目, discover=False)`，失败 = `prepare_python_unavailable`。

**下一个 PR（采用与出图提交合并）需要的接口**：`SESSIONS.table_path(sid, scope)`（`ready` 才有）、`SESSIONS.roles(sid, scope)`（模型建议的画法，列名）、`SESSIONS.adopt` 里的 `dp.adopt`（现在只采用「脚本 + 表」；要与画图脚本同一事务，需要把 `adopt` 拆成「准备」与「新建」两步，或让 `ai_data_task` 的提交接收一组要一起新建的文件）、
`SESSIONS.public()`；`ai_data_propose` 要能接受「表在候选目录而不在项目里」的输入（现状只认项目内的表）。

**凭据文件名（2026-11-30，只收紧）**：`fixtools/readscope.DENY_NAME_PATTERNS` 补了精确文件名（`kubeconfig aws_credentials known_hosts authorized_keys passwd shadow wallet.dat auth.json oauth.json`，`credentials` 本已有）与「主干恰好是 `secret secrets token tokens apikey api_key api-key access_token refresh_token password passwords`、扩展名是 txt csv tsv json yaml yml toml ini cfg conf xml xls xlsx dat log md properties（或没有扩展名）」。**不是「任意扩展名」**：第一版写成 `token.*` 时，严格试跑的进程内守卫（共用这张表）把标准库的 `token.py` / `secrets.py` 与 `.pyc` 也拦了，`import tokenize` / `import secrets` 直接失败（`test_ai_data_prepare.py` 与 `test_fixtools.py` 里 5 个用例变红），所以排除代码类扩展名；
文件名一律不分大小写比；**不做子串匹配**（`tokens_per_layer.csv`、`secretion_rate.csv` 仍可读）。`ReadScope` 被修复会话、转换上下文、`trial` 的 `strict_deny`、CLI 权限规则（`deny_spec`）共用，收紧对它们同样适用。看护 `tests/test_readscope_name_rules.py`。

**AI 历史列表（现状，未改）**：列表端点是 `GET /api/ai/history`（`ai_history.list_sessions`）。现有的排除只有行上的 `plan_only` 标记（修改方案的候选会话，由 `ai_bridge` 起会话时写），**没有按 `task_type` 过滤**；数据出图 v2、转换成可编辑脚本的任务行现在都在列表里，前端按 `task.task_type` 渲染（数据出图有专门的状态文字，其余走通用）。`data_prepare` 的行（`prompt` 为占位 `data_prepare`、`script` 为空）同样会出现，前端对未知 `task_type` 怎么显示未验证。要排除需要给 `run_task` 的登记加 `plan_only` 一类的标记（动 Task Core），或给列表加按类型过滤（动 `ai_history`），都不在本期。

## 接线第 2 期：出备选读候选表，采用与出图提交合成一步（2026-11-30，只有后端）

范围：`/api/ai/data-figure/propose` 能读第 1 期整理好的表，`/api/ai/data-figure/commit` 把准备脚本、整理好的表、画图脚本**一次新建、要么全有要么全无**。**没有界面、没有用户可见文案、不动 i18n**；两道开关（总开关 + `ai.data_figure.prepare`）都要开，不带 `prepared` 的请求逐字不变。

**输入形状**：`propose` 的请求体多一个 `prepared: <会话 sid>`，与 `table` / `tables` / `sheet` / `header_rows` 互斥（给了 = 400 `propose_input_invalid`）；`folder` 忽略，取原始数据所在的文件夹。
app 层按会话取（`ai_data_prepare_figure.resolve`）：不在 / 别的项目 404 `prepare_not_found`，不是 `ready` 409 `prepare_not_ready`，候选字节或原始数据此刻已变 409 `prepare_candidate_changed` / `data_changed`。
候选目录里放 `out.csv` 的字节副本（占位路径 `tavotto_figures/prepared_table.csv`），缩略图在副本上渲染，**项目里一个字节不写**；概览、列角色、备选、懒渲染、`goal.rows_plotted`、没画的行都原样在这张表上工作。
**不起「读懂数据」**（`understanding` 键没有，零次模型请求）；本期**没有新增发给模型的内容**。

**建议画法的换算**（`ai_data_propose.suggested_answers`，纯函数）：`finish(plot=…)` 的 `{y, x, group}` →默认 `answers`：`y` 只收表里的数值列、去重、至多 8 个（`SUGGEST_MAX_Y` = `MULTI_Y_MAX`）；数值 / 日期的 `x` → `x`；
**文字的 `x` → `x: "none"` + `group: <列>`**（同时另给了合格的 `group` 时分组留着、`x` 记 `none`）；`group` 只收文字分组列 / 整数编码类别列；与纵轴相撞的 `x` / `group` 丢掉；纵轴一个都不合法 = 整份忽略走规则，不报错。用户请求里显式给的 `answers` 逐键优先。**规则（维护者 2026-11-30 认可）：文字 `x` 与另给的合格 `group` 并存时，留 `group`、`x` 记 `none`（不静默改写用户或模型点名的分组）。**

**提交事务**：会话记着「读的是整理好的表」（`Session.prepared`）；提交时 `begin_use` 拿**采用门**（`adopting`，跨整个任务；失败 / 去重 / 抛异常一律放回 `ready`，文件落盘了才进 `adopted` 并收候选目录），
`ai_data_prepare.adopt` 拆成 `plan_adopt`（纯读：核候选字节 `prepare_candidate_changed`、核原始数据 `data_changed`、**每次提交尝试时重新选空闲的名字**、算出带来源 `#` 行的字节）与原来的新建。
`ai_data_prepare_figure.prepare` 按**最终要写的那份字节**重读表（读表行号、`sha256`、期望指纹都从它来；与候选里的表逐行对不上就在写任何文件之前失败），把配方里的 `table` 改写成真名，再交给 `TemplateExecutorV2`：
项目锁内 **准备脚本 → 整理好的表 → 公共模块 → 画图脚本**，全部经 `scriptlock.create_script`（只新建、已存在即失败），任一步失败（重名赛跑 `prepare_target_exists`、`disk_full`、`data_folder_not_writable`、登记失败 `register_failed`…）撤回本次已建的（字节仍是自己的才删）、目录若是本次建的也撤，
会话仍是 `ready`。任务类型仍是 `data_to_figure_v2`（`allowed_writes` 上限由 2 改成 4）；`input_refs` 指向**原始文件**（`data_changed` 照旧）。提交成功后**同一批**里别的备选不能再提交（409 `prepare_not_ready`），但重新出备选**不必再跑一次 AI 整理**，见下一段。

**来源注释与核对档位**：画图脚本的来源注释仍是 `SOURCE_GENERATOR`，`data` 指向 `tavotto_figures/` 里那张表、`sha256` 是那张表（含 `#` 行）的字节——「这张图来自哪份数据」链路（`parse_source_comment` / `annotate_generated_from` / `figureOrigin`）对数据所在目录没有假设，
前端读这个字段的地方不用改；追溯到原始文件与准备脚本靠那张表开头的 `#` 行（原文件名 / 字节数 / sha256 / 脚本名 / 脚本 sha256 / 行数）。响应里 `prepared: {tier: "B", session, source_bytes, source_sha256, script_sha256, out_sha256, rows_read, rows_written, rows_dropped, accounting, determinism, suggested_roles}`
（`tier` 闭集 = `"B"`；提交响应的 `prepared` 另带 `prepare_script` / `table` / `script`）；`data_check` 的对象是落盘后的表。失败时 `reason_code` 取任务的 `error`。`data_check == "mismatch"` 时 `can_delete_script` 只删画图脚本，另两件留下。

**准备脚本不是图**：`discover.is_prepare_script`——`tavotto_figures/` 之下的 `<stem>_prepare[_n].py` 不进静态起草（`iter_scripts`）、清单里标 `infrastructure`；别处同名的画图脚本不受影响。采用只新建文件，没有任何路径执行它。

**AI 历史**：`ai_history.HIDDEN_TASK_TYPES = ("data_prepare",)`，`list_sessions` 与 `changes_since` 的 SQL 都不返回这类行（行照常写库）；不动 Task Core 的结构。

**新增稳定码**：无新码（复用 `prepare_not_found` `prepare_not_ready` `prepare_disabled` `prepare_candidate_changed` `prepare_target_exists` `data_changed` `figures_dir_unusable` `prepare_names_exhausted` `disk_full` `data_folder_not_writable` `propose_input_invalid`）。

**采用之后再出备选（同一张整理好的表再画第二张图）**：会话进 `adopted` 时记下已落盘的表（项目相对路径、字节数、sha256、准备脚本路径、原始文件标签、来源证明事实、模型建议的画法；只在进程内、会话还在时有；单独采用与出图合并的采用都记）。
此后 `propose(prepared=<同一个 sid>)` 仍可用：表取自**会话记下的那一条路径**（不拿请求字符串拼），读之前核它仍是普通文件、路径上没有链接（含上级目录）、字节与采用时一致，不一致 409 `data_changed`、什么都不写；
走的是「显式指名」的口子，不放开数据发现对 `tavotto_figures/` 的剪枝。响应的 `prepared` 多 `reused_table: true`，档位仍是 B、来源证明照带。随后的 `commit` 只新建画图脚本（+ 公共模块），不再新建准备脚本和表，不改会话状态；
提交时再核一遍表（`data_changed`）。**现状**：进程重启后会话表没了，sid 不存在 → `prepare_not_found`；怎么从项目里找回已采用的表由界面那一期定，本期不实现。

**Codex 定向评审三条的修法（2026-11-30）**：① 提交的撤销在这些文件的 `script_guard` **还握着**时做（`TemplateExecutorV2.commit` 里 `ExitStack` 内的 `except`）；退出 guards 之后只剩删本次新建的空目录。（本 PR 之前的单文件提交里，公共模块的撤销也是在退出 guard 之后做的，这次一并进了锁内；脚本自己的登记失败回删原本就在锁内。）
② 已采用的表的读取**不跟随链接并绑定文件身份**（`_read_regular_nofollow`：`lstat` → `O_NOFOLLOW` 打开 → 对 fd `fstat` 核普通文件 / 字节数 / 同一身份 → 从 fd 读 → 读完再 `lstat`；Windows 没有该标志，靠身份比对，写法照 `prepare_tools._read_raw`），上级目录的链接照 `contained_path` 的 realpath 比较；
出备选只用那份读到的字节（写进 `CANDIDATE_ROOT` 下的临时目录，用完即删），不再按项目路径读；提交时（项目锁内、新建任何文件之前）与提交前检查各再核一遍（`PreparedV2.recheck`），不符 `data_changed`、一个字节都不写。
③ 采用门按**文件实际有没有落盘**（`executor.candidate.committed`）收尾，不看 `run_task()` 是否正常返回：终态登记（`record_end`）抛错时文件与注册表已提交，会话仍进 `adopted` 并记下已采用的表；HTTP 响应与普通表的提交一致（未处理异常 → 500，不新造码）。


## 接线第 3 期（后端部分）：给界面的三处只读能力（2026-12-01，只有后端）

范围：三处**只读**接口，供之后的输入框使用。**没有界面、没有用户可见文案、不动 i18n、不新增稳定码**；不改 `start` / `continue` / `cancel` / `adopt` / `discard` / `propose` / `commit` 的任何行为，不碰 `trial` / `ReadScope` / 开关语义。三处都要两道开关（总开关 + `ai.data_figure.prepare`）都开，和别的 `/api/ai/data-prepare/*` 同一个 `_data_prepare_gate`。

**① 能力接口多一个布尔 `data_prepare_available`**（`GET /api/ai/capabilities`，与 `data_figure_enabled` 同一处并入、不进 `engine_ai.capabilities` 的缓存）：总开关开 **且** 子开关开 **且** `pick_connection()` 有结果才为 `true`；`pick_connection` 只读本地配置与能力缓存（不联网、不刷新令牌），
订阅（`kind == "cli"`）连接不算（本功能目前只有内置循环）；探测抛任何异常 = `false`；开关关着时根本不探测连接。字段里只有布尔，**不含连接名 / 提供方 / Key 的任何信息**。总开关那一半与 `_data_prepare_gate` 共用 `_data_prepare_master_enabled()`（翻默认值只改这一处，见 issue #2443）。老后端没有这个字段：前端当 `false`。

**② 采用前后只读看脚本**：`GET /api/ai/data-prepare/<sid>/script` → `{script, sha256, bytes}`（`Cache-Control: no-store`）。`ready`：读候选目录里那份 `prepare.py`；`adopted`：读项目里落盘的那份（会话记下的路径）。
已采用的那份读法与已采用的表同一套（`ai_data_prepare_figure._read_regular_nofollow`：不跟随链接、`O_NOFOLLOW` 打开后对 fd 核普通文件与身份、读完再核一次）；候选那份把「目录不是链接」绑到实际读取上（`_read_in_dir_nofollow`）：有 `dir_fd` 的平台（按 `os.supports_dir_fd` 判）先 `lstat` 目录、`O_DIRECTORY | O_NOFOLLOW` 打开目录 fd 并核同一身份，之后只经目录 fd 打开 / 读文件（检查之后目录被换成链接也读不到链接那头）；没有 `dir_fd`（Windows）只能读前读后各 `lstat` 一次目录（非符号链接 / 联接、`(dev, ino)` 不变）并沿用 `_read_regular_nofollow` 的前后身份比对——读取仍按路径，只能事后发现，比 POSIX 弱。再加大小上限（`SCRIPT_MAX_BYTES` = 模型写脚本时 `create_file` 的内容上限 200 KB，超过不读）。
核对：字节的 sha256 必须与会话核过的一致（候选 = **会话内存里已核的候选**的 `script_sha256`（`PrepareSessions.ready_script`，取自 `cand.checked`），磁盘上的 `meta.json` 与它不一致也拒绝——脚本与 `meta.json` 被一起改成彼此一致不放行；已采用 = 采用时记下的 `meta.script_sha256`，采用写的就是候选字节原样）、必须是严格 UTF-8。
不符一律既有码：候选 `prepare_candidate_changed`（409），已采用 `data_changed`（409，与已采用的表同码）；`running` / `failed` / `cancelled`（含采用门被占着）`prepare_not_ready`（409）；不存在 / 别的项目 `prepare_not_found`（404）。
只回文本：**不执行、不落盘、不进日志 / 遥测 / 任务历史库**（用例钉着）。

**③ 找回本项目里还活着的会话**：`GET /api/ai/data-prepare?data=<项目相对路径>` → `{session: <与轮询同形的 public() 状态> | null}`。`running` / `ready` / `adopted` 里最新建的一个；没有 = `null`（200，不是 404；失败 / 取消的会话没有可接回的东西，也是 `null`）。
只按项目隔离地查进程内会话表（`PrepareSessions.find_live`；**纯内存比对，不调 `_sweep_locked`、不碰文件系统**，清理留在 `start` / `get` 等原有路径。后果：可能回一个候选其实已在磁盘上失效的 `ready` 会话，这是可接受的，随后的 `get` / `propose` / `script` 会各自核、各自报 `prepare_not_found` / `prepare_candidate_changed`）；`data` 只经 `normalize_label`（纯字符串规整，与起会话同一套）后与会话记下的数据标签比对，**不拿它拼路径、不碰文件系统**，写法不合法 / 没带 = `null`。
**现状**：会话表只在内存里，进程重启后 = `null`（如实返回，不做持久化）；已经 `adopted` 的会话重启后同样找不回，怎么从项目里的 `tavotto_figures/` 认回已采用的表是以后的事。

**新增稳定码**：无。看护 `tests/test_ai_data_prepare_readonly.py`。


## 修订（2026-12-01）：采用与出备选的期望值取自会话内存（issue #2452）

第 3 期读脚本的接口已经这么做，本修订把同一条规矩补到 #2433 的三条路上（出备选 `resolve`、出图提交 `prepare`、单独采用 `adopt`）。
此前它们用磁盘上 `meta.json` 里的哈希去比候选目录里的 `prepare.py` / `out.csv`：表（或脚本）与 `meta.json` 被**一起**改成彼此一致时，会被当作「AI 整理、已核过」的结果画图并落盘。前提是能写 Tavotto 自己的缓存目录（同一用户下的本机进程），功能在两道默认关的开关后面——纵深防御上的缺口。

现在 `plan_adopt(expected=…)`：会话路径一律带上内存里核过的事实（`expected_of(cand.checked)`：脚本与表的 sha256、原始数据的 sha256，以及来源证明要用的 `report` / `columns` / `numeric_columns` / `rows_out` / `determinism` / `accounting`），磁盘 `meta.json` 与它任何一项不一致即 `prepare_candidate_changed`，一个字节都不写；
出图提交那条路的期望值是出备选时已按会话内存核过、留在候选会话（内存）里的那一份事实。两份文件各只读一次（核的与写出去的是同一份字节），文件或候选目录是链接一律拒绝。
**没有做**：候选目录的读取没有改成目录句柄绑定（`_read_in_dir_nofollow` 那一套）；`candidate_table()` 仍按磁盘 meta 的大小 / mtime 判「还在不在」（它只决定出备选读哪条路径，提交与采用时字节都会按内存里的期望值再核）——出备选到提交之间表被换掉，缩略图可能画的是换过的表，但提交会被拒。
新增稳定码：无。看护 `tests/test_ai_data_prepare_expected.py`。


## 修订（2026-12-01）：整理是一段对话——AI 可以问用户、没做成可以接着说、界面看得到每一步（只有后端）

**起因**：维护者看输入框原型后的原话——「这里的AI输入聊天框看上去一点都没有AI的感觉，用户得不到反馈，只有AI一步完成的时候，才能看到效果，万一AI一步没有完成，需要用户回复内容，这里就失效了。」
核对后端后三处确实做不到：工具集里没有「问用户」；第一轮没做成会话就是终态，只能另起一个不带记忆的；轮询按第 1 期的约定只有闭集码与整数，界面拿不到 AI 说的任何话（连 `finish` 的总结也拿不到）。本修订补这三处，**不动**脚本执行、写入范围、读白名单、外发上限、两道开关。

**① AI 可以问用户一句并等回复**。工具集多一个 `ask_user(question)`：不跑任何东西、不改任何文件，把问题（截到 600 字）当这一轮的结束语交出来，这一轮就此结束。系统提示里写明只在「没有用户就做不下去」时用（请求能指向明显不同的表而数据里看不出、文件里没有用户要的东西），能自己合理决定或看数据就能知道的不问。
会话多一个状态 `asking`（等回复、手里还没有可用结果）；已有可用结果时 AI 反问 = 仍是 `ready`（上一轮的结果原样可用、可采用），`last_round = {ok: false, reason: "asked"}`。两种情况轮询里 `question: true`。
**选择题**（维护者 2026-12-01：「当AI给出的问题是一个选择题的时候，就直接出现几个选择气泡让用户选」）：`ask_user` 可带 `options`——2–4 个不同的短语（每个截到 60 字，去首尾与连续空白、去重；不合要求是工具错误，模型可改了再问），记在对话记录那条 `question` 上（过密钥过滤），界面画成可点的选项；点一个 = 把那句话当回复发出去，用户仍可自己打字。下一轮的「对话到这里」里问题后面附上当时给的选项。轮询不带选项的字。

**一次问几件事**（修订 2026-12-22，ADR 0245 第三期，Desk c-d4098875f3 / c-dcb51faf8c）：`ask_user` 另可带 `fields`（1–4 项，每项 `label`、2–6 个短选项、可选 `initial`；过密钥过滤、去重、截断，`initial` 不在选项里取第一个；与 `options` 二选一，不合要求是工具错误），记在对话记录那条 `question` 上，界面画成改图助手的「先问清」表单，点「确定」= 把「项：值；项：值」当回复发出去；下一轮「对话到这里」附上当时给的表单。整理与出图对话两套工具相同。
**只认 `ask_user`**（2026-12-23 修订，见文末）：模型只说了一段话就停下（没调工具）仍按没做成算（`check_not_passed`），那段话在对话记录里，用户可以接着说。
用户的回复 = 同一个会话的下一轮（`continue`）。等回复期间**不留候选目录**（这一轮写了一半的脚本不留）：下一轮从头写，省掉「没通过检查的脚本凭什么放行」这一整类问题；代价是 AI 在写了脚本之后才问的话要重写（提示里要求先看数据、要问就先问）。等回复的会话与待采用的同一个保留时间（`RETAIN_S`），计入在活会话数上限。

**② 没做成之后可以在同一个会话里接着说**。`continue` 现在收 `ready`（照旧）以及没有可用结果的 `asking` / `failed` / `cancelled`：后三种在同一个会话 id 下重新登记数据、从头做一份新候选（数据文件没了 / 变了照 `create_candidate` 的稳定码拒绝，会话原样不动）。`adopted` 与在跑的仍拒绝（`prepare_not_ready`）。
**上限照旧按整个任务累计、不重置**：轮数 / token / 墙钟由会话累计；试跑次数、check 次数、数据原文累计量、脚本输出累计量经 `resume` 带进新一轮，没有脚本时也带（`resume.script_sha256 = None` = 候选里不许已有 `prepare.py`、与第一轮同一条检查）。所以外发范围不因为多说几句而变大；撞过上限的会话接着说仍是 `prepare_budget_exhausted`（任何模型请求之前）。
下一轮的首条消息带「对话到这里」（`resume.dialogue`）：当前可用脚本之后双方说过的话——用户的请求与 AI 经 `ask_user` 问的话，最多 8 条、每条 2000 字。都是已经发给过同一个 AI、或它自己说的。不带的两种：已有结果时那一轮没做成（不是反问）的那句请求（沿用原有规则：脚本没有回答它）、用户自己取消的那一句。

**③ 对话记录**。会话在内存里记一份（上限 240 条）：用户的话（没写 = 标 `default`，不回英文默认要求）、AI 做的每一步（闭集码 `reading | writing | running | checking`，连着的同类并成一条带次数）、AI 说的话（`note` 途中的话 / `question` / `summary`，每条截到 4000 字，**先过这次连接的密钥过滤器**再留）、每一轮的结局（闭集码）。
新接口 `GET /api/ai/data-prepare/<sid>/transcript` → `{rev, items}`（`no-store`、两道开关、按项目隔离，别的项目 / 不存在 404 `prepare_not_found`）。轮询只多两个字段：布尔 `question` 与整数 `transcript_rev`（界面据此决定要不要再取一次）；**轮询仍然不含任何文字**。
对话记录**只在内存里**：不落盘、不进日志、不进任务历史库、不进遥测、不进诊断包；进程重启即没有。它回给的是带会话鉴权的本机界面，内容是用户自己打的话与 AI 回给他的话。

**外发范围**：没有新的类别。用户回复 AI 的话与他第一次写的要求走同一条路发给同一个 AI；AI 自己的提问在下一轮回到它那里。已批的说明原文（「你写的要求…会发给你连接的 AI」）是否要为「回复」改字，由维护者看真页面时定，本期不动文案。

**新增稳定码**：无（`asked` 只是 `last_round.reason` / 对话记录里的结局码）。看护 `tests/test_ai_data_prepare_dialogue.py`；`test_polling_has_only_closed_codes_and_integers` 的字段集合随之多两项。
**盲区**：模型问不问、问得好不好只在真模型上才看得出来，剧本模型测不了；本期没有做真模型验收。

## 接线第 3 期（前端）：数据页的整理对话（2026-12-01）

范围：只动 `web/`。当时在两道默认关的开关后面（数据出图总开关 + `ai.data_figure.prepare`；现两道都默认开，见文末 2026-12-04 修订），并且只有「整理此刻可用」（`data_prepare_available`，订阅连接不算）时才出现；不可用时数据页与此前逐字相同。

**放在哪、长什么样**（维护者 2026-12-01 在本地真页面上看过几轮后定稿，原话「没什么问题，就这样。继续推进」）：数据页右栏、文件名与列角色之间是一段对话（`PrepareThread`）——用户的话是靠右的气泡；AI 每一轮一张任务清单（现成的 `TaskChecklist`，四步「读取文件 / 编写脚本 / 试运行 / 检查结果」一开始列全、进行中高度不变，一轮结束收成一行）；
进行中只显示 AI 最新的一句途中的话，结束后只留总结或提问；底部是多行自增高的输入框（Enter 发送、Shift+Enter 换行、进行中换成「停止」）。对话区有高度上限、内部滚动并贴底，不把下面的列角色一路推走。
**选择题**：AI 的提问带 `options` 时在问句下画成一组可点的选项（只在这条提问是最新一条且在等回复时），点一个 = 把那句话当回复发出去，仍可自己输入；回复后旧提问不再显示选项。
**对齐**（维护者：「文字和按钮还有整个框没有视觉对齐」）：整段对话一条内容左线（= 清单图标左缘）、一条内容右线、发送 / 停止按钮的圆心与清单右侧箭头同一条竖线；清单、输入框、气泡同一圆角，单行输入框与收起的清单行同高。

**怎么提交**：这份文件已有本地会话且是 `ready` / `asking` / `failed` / `cancelled` → `continue`；没有会话或已 `adopted` → `start`；`continue` 回 `prepare_not_found` 退回 `start`；没做成 / 已停止后空着也能发（= 默认要求再来一次）。对话记录按轮询里的 `transcript_rev` 变了才取。
**对话文字只在内存里的 store**：不写 localStorage / sessionStorage，不进遥测与 console。

**隐私说明**：两句已批原文一个字不动。放置定为输入框下方可展开的小入口（「发送给 AI 的内容」）；另一种放法（常显一行）与切换它的演示开关已删。维护者 2026-12-01 单独确认：AI 反问后用户回复的话（含点选项）由原文里的「你写的要求」涵盖，不改字（他在「不改字 / 加『和回复』」两个选项里选的前者）。

**顺带改的数据页既有界面**（都在总开关后面；维护者当面同意）：① 备选区的空 / 失败 / 提问状态改为在可用空间里居中（此前贴左上角）；② 用户点了某一行当表头、按它仍读不成表时，中间那句换成「以第{{n}}行作为表头时无法确认这张表格。」（文案是他亲定的），整理可用时下面多一行「可在右侧输入要求，由 AI 整理该文件。」；没点过行时原句不变；
③ 失败原因是数据本身读不成（`DATA_READ_FAILURE_CODES`）时，标题用「这次没画出来。」，不再写「数据没问题」；其余原因标题不变。
**文案口吻**：本期新写的文案一律书面语（维护者：「你以后写文案都这样正式一点，别像现在这样口语化」）；已上线的文案不动。

**没有验的**：真模型上的提问与选项质量（演示与用例都是剧本模型）；数据页没有 e2e 用例，本期没有新增（对演示页跑过 axe 的 critical / serious 扫描，浅 + 深为 0）；Windows 真机。
看护：`dataPrepare.test.tsx`、`prepareThread.test.tsx`、`prepareChoices.test.tsx`、`pickRowFailed.test.tsx`、`draftFailedTitle.test.tsx`。


## 修订（2026-12-01）：总开关换成 `ai.data_figure.enabled`（issue #2443）

「从数据到图」自 1.0 起默认打开（[0178](0178-data-to-figure-v2.md) 2026-12-01 修订）。本功能的总闸随之由旧开关 `ai.taf.enabled` 改读 `ai.data_figure.enabled`（`app._data_prepare_master_enabled()`，`_data_prepare_gate` 与能力接口的 `data_prepare_available` 仍共用这一处）：显式 `false` 回 404 `taf_disabled`，缺省与显式 `true` 放行总闸。
（2026-12-04 起作废，见文末同日修订）子开关 `ai.data_figure.prepare` 不变：只认显式 `true`、默认关，没开回 404 `prepare_disabled`，此时 `data_prepare_available` 为 `false` 且不探测连接。所以默认状态下「让 AI 整理数据」仍不可用；上文「两个都显式 `true` 才可用」「`ai.taf.enabled` 与子开关都显式为 true 才可达」现为「`ai.data_figure.enabled` 不是显式 `false`，且子开关显式为 `true`」。
隐私两句原文不变，外发范围不变。

## 修订（2026-12-03）：建议的画法带上「横轴是顺序还是测量值」（`prepare_tools.finish` / `ai_data_prepare.Checker.suggest` / `ai_data_propose.suggested_answers`、`merge_suggested`）

**起因**（合成表复现）。整理出「一行一个个体」的表（每个原子一行：`atom_id, atom_type, charge, x, y, z`，几千到几万行），模型收尾时建议 `x = z`——一个坐标，是每个个体量到的**测量值**，不单调、大量重复。出图规则却把任何数值横轴当作有序自变量，趋势类排第一：`line_points` 因同一个 x 有重复被拒，`line_band`（每个 x 取均值 ± SD 再连线）成了推荐，画出来是一团连线。规则里本来有「横轴是测量值」这条路（`answers.x_measure`，[0178](0178-data-to-figure-v2.md) 2026-11-22 修订，令 `roles.x_independent` 成立、趋势类被拿掉、散点排前），但它只有「读懂数据」一个来源；`finish(plot)` 这条建议路径没有对应字段，整理表给出的 x 一律被当成有序。

**维护者批准的做法（2026-12-02，「这些都按建议做」）**：让 AI 整理完给建议时多填一项「横轴是顺序还是测量值」，是测量值就推荐散点。**不做**「规则自己猜横轴是不是测量值」——此前的决定（0178 同一修订：单调性、重复数都找得到反例）不变，也没有证据说新的猜法没有反例；所以不看单调性、不看重复数、不看行数来改推荐。

* **字段**：`finish.plot.x_kind`，闭集 `"ordered" | "measure"`（`ai_data_prepare.X_KINDS`）。`ordered` = 横轴是有先后的自变量（时间、步数、剂量、位置扫描；点之间连线有意义）；`measure` = 横轴本身是对每个个体 / 每条记录量到的值（一个原子的坐标、一个样本的另一项指标；该画成散点看关系）。工具说明与系统提示各加一两句固定英文说明何时用哪个（one row per time step / dose level → `ordered`；one row per atom / per sample → `measure`；拿不准就不给）。
* **校验（`Checker.suggest`）**：只收闭集里的值，别的（`"scatter"`、数字、空串、列表、大小写不同）丢掉；`x` 没给 / 不是表里的列 / 就是纵轴时，`x_kind` 没有意义、一并丢。建议本来就是「不合法就丢、不影响任务结果」，这里照旧；存进候选的 `suggested`（`meta.json`），`candidate_roles` 原样给出，采用时随 `adopted_table.roles` 一起记下，所以采用之后再出备选照样生效。
* **转换（`ai_data_propose.suggested_answers` + `merge_suggested`）**：`x_kind == "measure"` 且建议的 x 是数值列时，`suggested_answers` 多给 `x_measure = <那一列的列名>`；`merge_suggested` 只在**那个 x 真的被采用**（用户没给 x、也没因撞列被丢）、用户自己也没给 `x_measure` 时才把它补进 `answers`。转出来的就是既有的 `answers.x_measure`，经 `confirmed_from` 进 `picks.x_measure`，`default_candidates` 里的 `x_independent` 照旧只在 `roles.x_ord == picks.x_measure` 时生效——不新造第二条路。`ordered` / 缺省 / 非法值：不设，行为与从前逐字相同。日期横轴不转（`x_independent` 要数值横轴）。
* **与用户回答的优先级**：用户显式回答永远优先（`merge_suggested` 既有规则）。用户自己选了别的横轴（含 `x: none`）时，建议的 x 不进 `answers`，`x_measure` 随之不设，**不会落到用户选的那一列上**。
* **与「读懂数据」的关系**：`ai_data_roles` 不改。整理好的表本来就不再起读懂数据（`prepared is None` 才起），所以同一次出图里两个来源不会同时存在；若请求里已带 `x_measure`（前端把读懂数据的建议并回），以请求里的为准、建议里的不覆盖。
* **为什么不做规则启发式**：见上；这次的变化只发生在模型明确说了 `measure` 时，走的是既有机制，不是判据放宽。`ai_data_recipe.py` 没有改。规则臂评测（`data_figure_bench.py --suite recommend --arm rules`）改前改后逐行相同。
* **隐私**：`x_kind` 是模型返回的内容，不是外发内容；提示里多出的两句话是发给模型的固定文字，不含用户数据，已批的外发说明（两句原文）不需要改、也没有改。`x_kind` 与列名一样不进任务历史、遥测与日志（同其余建议字段）。
* **没验的**：模型会不会真的填这个字段、填得对不对，只有真模型才看得出——本期全程剧本模型，之后用真实文件重跑评测来验。
看护 `tests/test_ai_data_prepare_x_kind.py`。

## 修订（2026-12-04）：建议的文字横轴原样当类别横轴；`finish.plot` 说明补一句 `x_kind`

第 169、233 行写的「文字的 `x` → `x: "none"` + `group: <列>`」**作废**：换成文字的 `x` 原样写进 `x`（类别横轴，比较类图），`x_kind` 对它不生效；当不了类别轴的（取值太多等）由规则如实说画不出（`x_not_categorical`）。理由与每种情形的结果见 ADR 0178 修订（2026-12-04）。`finish.plot` 的工具说明补一句：`x_kind` 只对数值 / 日期的 `x` 有意义，`x` 是文字列时不要填。其余（`x_measure` 随数值 x 一起、用户显式回答逐键优先）不变。

## 修订（2026-12-04）：子开关 `ai.data_figure.prepare` 默认打开

**现行口径**：子开关 `ai.data_figure.prepare` 缺省为**开**，显式 `false` 才关；上文所有「只认显式 `true`」「默认关」「两个都显式 `true` 才可用」「订阅 / 默认状态下仍不可用」的描述，以本节为准（2026-12-01 的子开关「不变」一段同样作废）。

**依据**：维护者 2026-12-03 说「「让 AI 整理数据」的子开关在我们这些功能做好后就打开」；2026-12-04 第三次真实 AI 评测（同一批 34 个文件：合理 17→18、不对 0→0、全部跑通）后明确回复「打开」。

**做法**：`ai_data_prepare_session.prepare_enabled()` 与总开关 `ai_data_gate.enabled()` 同一写法——`ai.data_figure.prepare` 是**显式布尔值**时以它为准；键不存在或不是布尔值（`"false"`、`0`、`null`、`data_figure` 不是对象……）时取 `prepare_default()`（`True`，缺省值的唯一出处）。所以要关必须写 `false`（布尔），字符串 `"false"` 关不掉。两道闸的关系不变：总开关 `ai.data_figure.enabled` 显式 `false` 时整理仍不可用（`taf_disabled`）。

**不变**：模型写的代码的执行护栏（写入绊线、禁起进程、读白名单、断网、系统沙盒、预算 / 轮数 / 核对）、「整理此刻可用」的连接条件（`pick_connection()`：只有 Key / 账号登录连接，订阅连接不算；探测异常 = 不可用）、两句隐私原文与外发范围、遥测、`ai.data_figure.feedback` 与其它开关的默认值、全部判据与评测样例。显式 `false` 时回 404 `prepare_disabled`、`data_prepare_available` 为 `false` 且不探测连接，行为与此前「关」逐字相同。

**未验证**：Windows 上默认打开后的整理（没有系统沙盒，见「已知盲区」）未在真机跑过。

**默认开的配套条件：隐私说明第一次自动展开**（维护者 2026-12-04 选「A」）。默认打开后，用户有 Key / 账号登录连接就能看到整理输入框并直接发送；而已批的说明收在折叠的「发送给 AI 的内容」入口里，不展开也发得出去。所以：这台机器上第一次看到整理输入框时，`PrivacyNote` 默认**展开**；成功发出一次整理要求、或手动收起之后，以后默认折叠（与此前一样）。记法照 `UnderstandingNotice` 的同一机制（`web/src/store/prepareNoticeStore.ts`，本机 `localStorage` 键 `tavotto.data-prepare-notice`，只记 0 / 1、不含用户数据、本机级不随换项目清）；读不到或抛错按「没看过」算（宁可多展开一次），存不下只在这次会话内记住。展开态就是现有展开态，不加弹窗、横条、底色或图标，不新增文案；发送当下不把正在看的说明收起，下次再进入才折叠；引导舞台不涉及。看护 `web/src/components/datastudio/prepareNotice.test.tsx`。

**外发路径核实**（默认开之后）：整理会话只有一个入口，`POST /api/ai/data-prepare/start`，前端只从 `dataPrepareStore.submit` 调它，而 `submit` 只由输入框的发送（含空着发 = 默认要求）与点选 AI 反问的选项两处用户动作触发；没有自动、后台或其它端点（含 codex-plugin）发起整理的路径。「读懂数据」是另一条路，只发表名、列名、类型与统计摘要，不含数据行，有自己的首次提示。

**隐私说明精简（2026-12-04，维护者批准，原话「可以」）**：`dataFigureV2.privacy.send` 由「「让 AI 整理数据」时，你写的要求、这份文件在项目里的路径和大小、文件的内容（开头、抽样的行，需要时是更多内容），以及 AI 写的脚本和运行结果，会发给你连接的 AI。」精简为「你写的要求、这份文件（路径、大小和内容），以及 AI 写的脚本和运行结果，会发给你连接的 AI。」（外发范围不变）；en-US 同义改写为 “What you write, this file (its path, size and contents), and the scripts the AI writes and their results are sent to the AI you connected.” 上文 2026-11 / 12-01 各处记录的旧原文保留作历史。「读懂数据」那句不动。

**测试**：后端 `tests/test_ai_data_prepare_default_on.py`（不设置 = 开；显式 `false` = 关；非布尔值取缺省；总开关关着不可用；连接条件不变）；原先靠「不设置 = 关」的用例改为显式 `false`。

## 修订（2026-12-04）：应用内开关（AI 菜单里的「让 AI 整理数据」）

**起因**：子开关 `ai.data_figure.prepare` 默认打开（上一节）之后，用户想关掉只能改配置文件，应用里没有任何入口。维护者 2026-12-04 同意在应用里补一个开关。

**位置**：数据页左下角「分析用的 AI」小图标的菜单（`DataAiChoice`）里，列表（自动 / 各个 AI / 不用 AI 分析）下方、分隔线之后、「连接其他 AI…」之上的一行带勾的开关项（与菜单里既有的开 / 关项同一个控件 `MenuCheckItem`，不另造样式；文字起点与下一行「连接其他 AI…」对齐，靠 `MenuCheckItem` 新增的可选 `className` 在这个菜单里加缩进，默认版式不变）。标签 zh-CN「让 AI 整理数据」、en-US “Prepare data with AI”（取自既有的错误提示文案 `prepare_disabled` 里的名字；新键 `dataFigureV2.aiChoice.prepare`，**没有新增任何说明句、气泡或副文案**）。勾着 = 开。点一下写相反的值，菜单不关。

**显示条件**：与这个菜单本身相同——菜单随「读懂数据」的选择对象出现：有可用连接或用户做过选择（`state` 不是 `none`）、总开关 `ai.data_figure.enabled` 没关（关着时这些接口回 404、菜单不出）、后端给了 `prepare` 字段（旧后端没有 = 不出这一行）。没有连接（`none`）时菜单整个不出、只有居中的「连接 AI」胶囊，所以这一行也不出。「读懂数据」被用户关掉（`off`）、或在用的是订阅连接时这一行仍在，但整理输入框因连接条件不满足而不出（连接条件没有放松，见上）。

**读写口径**：读 = `understanding.prepare`（`GET /api/ai/data-understanding`、`/api/ai/data-files`，与菜单其余内容同一个对象、同一份重取）；写 = `POST /api/ai/data-understanding` 的 `{prepare: <布尔>}`（与选 AI 同一个接口、同一个前端 `setUnderstandingChoice`）。落盘 = `ai.data_figure.prepare` **显式布尔**：关 `false`、开 `true`——不删键，这样以后缺省值再变也不会改掉用户在界面里做的选择；`ai.data_figure` 里别的键不动。写成功后前端重新探测整理是否可用，输入框随之消失 / 出现，不需要重启；写失败时勾选不变，用状态胶囊说一句。

**关掉时正在进行的整理**（Codex 评审后的修订）：写成 `false` 成功后，后端取消**所有项目里在跑的整理**（开关是应用级的，别的项目里在跑的同样没人能读、能停；`SESSIONS.cancel_scope(None)`，与 `cancel` 同一条路径：循环在两轮模型请求之间停、在跑的试跑被杀、候选目录删掉）；取消请求出错不让写入失败、只记日志。已整理好（`ready`）/ 在等回复 / 已采用的结果与用户项目里的文件不动；写成 `true` 什么都不取消。已发出的取消是协作式的：线程停下来之前（最多到下一次模型请求边界），同一份数据仍算「在跑」，此时对它再起会回 `prepare_busy`，停下后即可重新开始；上一个会话是 `ready` / `asking` / `failed` / `cancelled` 都不挡同一份数据的再次开始（`start` 只拦同一份数据**在跑**的会话与全局上限）。前端写成功后放下本地**全部**整理会话（在跑 / 整理好 / 在等回复 / 失败 / 取消）与对应的候选读取，整理对话随之消失，探测置为不可用；再打开就重新探测。`tick` 里命中 `prepare_disabled` / `taf_disabled` 的分支保留作兜底。`PrepareThread` 的发送、输入框与点选 AI 反问的选项另加「整理此刻可用」作第二道保险。可用性探测只认最新一次（请求序号；开关每次切换都使在途探测作废），连点时旧响应不会盖掉新的。写 `false` 失败：不清会话，勾选回到原状（以后端此刻的值为准）。看护 `tests/test_ai_data_prepare_toggle_cancel.py`、`tests/test_ai_data_prepare_toggle.py`、`web/src/components/datastudio/dataPrepareToggle.test.tsx`、`web/src/store/prepareProbeOrder.test.ts`、`web/src/store/prepareDisabledPoll.test.ts`。

**不变**：执行护栏、连接条件、两句隐私原文、遥测、其它开关的默认值、全部判据。
看护 `tests/test_ai_data_prepare_toggle.py`、`web/src/components/datastudio/dataPrepareToggle.test.tsx`。

## 修订（2026-12-07）：内置 AI（Tavotto Agent）也能当「让 AI 整理数据」的连接；订阅登录之后做

**起因与决定**：维护者 2026-12-07 就两件事回复「两个都同意……先做第一个」：①「让 AI 整理数据」支持内置 AI（Tavotto Agent）；②支持订阅登录（Codex / Claude Code）。**本节只做①**；②仍是上文的第三期，本期订阅 CLI 连接继续算不可用（`resolve_connection` 排除 `kind == "cli"`，未变）。

**做法**：
- **连接**：整理的连接条件由「Key / 账号登录」扩成「Key / 账号登录 / 内置 AI」。`ai_data_prepare_session.resolve_connection` 尊重「读懂数据」选的 AI，口径与「读懂数据」一致（`ai_data_roles._auto_connection`）：`auto` = 内置 AI 可用时排第一，其次自己的 Key（维护者 2026-11-21 的顺序）；**指定了某个连接 = 只用那一个，绝不换成内置 AI**；`off` = 没有。`pick_connection`（起会话、能力接口、`understanding.prepare_connection`）只返回占位连接，不联网、不开任务。
- **网关任务**：`hosted_ai.KINDS` 与网关 / 账本的任务类型都新增 `data_prepare`（infra 同批；额度与 `convert` 同档：放行线 30,000、上限 600,000 微元，32 轮、总 600,000 token、单次输出 16,384）。每一轮（含「接着说」的下一轮）开一个任务、这一轮结束（任何结局）关掉；这一轮的预算 = 整个任务剩余量与网关下发上限取小，整个任务的累计规则不变。
- **开不成任务**：`auto` 且有自己的 Key = 静默退到它（与「读懂数据」同一做法）；没有退路 = 安静的失败结局，额度类与 `kind_disabled`（服务端还没部署这类任务）= `quota`、未授权 = `auth`、网络 / 熔断 = `network`，界面用已有文案（「AI 的可用额度已用完」等），不报错、不卡住。
- **界面**：整理输入框出不出现改读后端的 `understanding.prepare_connection`（`hasPrepareConnection`，取代只看 `options` 的 `usesKeyConnection`——内置 AI 不在「读懂数据」的可选清单里，所以只看清单会把它误判成不可用）。订阅连接仍不出现。

**外发**：用内置 AI 时，整理会话发给模型的内容不变（见 `prepare_tools` 的逐项清单），只是目的地换成 Tavotto 的网关 `ai.tavotto.cn`，再由网关转给上游模型商；网关不存请求与回复内容（ADR 0200 §九）。

**隐私文字（待维护者批准，代码未接）**：已批的 `dataFigureV2.privacy.send` 一字未动。它说内容「会发给你连接的 AI」；走内置 AI 时内容还会经 Tavotto 的转发服务，而 `docs/privacy.md`「Tavotto Agent」一节写的是「数据摘要」、没有覆盖整理发出的整份文件内容与脚本。建议批准一句新文字（zh-CN / en-US 草稿见交付说明）与 `privacy.md` 的补句后再接线；在批准前，内置 AI 当整理连接的默认路径（`auto`）会在没有更准确说明的情况下发出文件内容——这是上线前要先定的一件事。

**1.0 豁免**：`docs/1.0-release-readiness.md` §1.8 中 0215 那一行（「此外还要有 Key / 账号登录连接」）的条件随本节扩大；是否沿用原豁免由维护者定，本节不改登记表。

**未验证**：真实网关上 `data_prepare` 的开任务 / 额度（infra 尚未部署，部署前开任务会得到 `kind_disabled`，已按上面的落点兜住）；真模型（DeepSeek 经网关）整理质量未评测。

**测试**：`tests/test_ai_data_prepare_session.py`（内置 AI 段：auto 取内置、指定 / 关 / 订阅不换别家、开 `data_prepare` 任务、上限压预算、各失败码、auto 退自己的 Key、每轮必关）、`tests/test_ai_data_prepare_toggle.py`（`prepare_connection`）、`web/src/components/datastudio/dataPrepare.test.tsx`。

## 修订（2026-12-07）：写脚本能得到更深的结果，就优先写脚本——Agent 要知道怎么分析，选中文件时自动开始

**起因与维护者原话（2026-12-07）**：真实案例是 LAMMPS 轨迹 `random_roughness_sq2.0.lammpstrj`（表面粗糙度模型）被规则当表格读，画出一张没有意义的图；理想结果是脚本按帧算表面高度的 Ra / Rq / Sq 等再出图。维护者说：「Agent 分析脚本这件事情，不能光有工具，一定要让 Agent 知道如何分析，只要写脚本能够得到更深层次更好的结果，就优先写脚本进行分析。」

**决定**（两条合一）：
1. **让 Agent 知道怎么分析**：整理 Agent 的系统提示（`prepare_tools.PREPARE_SYSTEM_PROMPT`）原来只有「把原始文件整理成一张整洁的表」，分析方法只有末尾一小段（轨迹按帧给每帧量）。现把「What table to make」换成一套短的分析方法 `How to analyse`：先说出数据是什么与科研问题；选能回答问题的**派生量**，只搬运原始列是最后手段；口径（公式、参照、单位、分箱、剔除了什么）写进脚本并写进 `finish` 的总结；表要小到能读（每帧 / 每步 / 每组 / 每个区间一行，不是每个原子一行）。再按数据类型各给几行要点——分子动力学轨迹（按帧；表面高度 → Ra / Rq / Sq / 峰谷差及随时间的变化；温度 / 能量、RDF、MSD 与扩散系数、配位数、沿一轴的密度剖面）、仪器谱图（峰位置与峰高、归一化、基线、保留仪器单位）、时间序列日志（按步 / 时间窗聚合、保留各列单位）、多文件 / 多次测量（每个 x 给均值与误差、写明 sd 还是 sem 与重复数）、多块拼接的文件（先拆块并给每行标块）。需要的取舍数据定不了时按文件自己的标签取、说明取了哪种，只有两种读法会得出不同科研结论时才 `ask_user`。篇幅控制在约 7 KB 以内（测试 `test_the_prompt_teaches_how_to_analyse_not_only_how_to_tidy` 限 12 KB 并按要点断言，不是逐字金样）；超出就该挪成按需读取的参考，不继续往提示里堆（现有工具集里 `read_file` 只读候选目录与登记的数据文件，没有内置只读参考的读根，所以本期不做参考文件）。既有硬规则、脚本契约、`ask_user` / `finish` 约定**一字未动**。
2. **路由：谁来判断「写脚本更深」**：
   - **读懂数据**（`ai_data_roles`）的回答多一项可选的 `script: {recommended, reason}`：原始列只是中间量（轨迹 / 逐原子 / 逐记录、要聚合或算派生量才有意义、多块拼接的仪器导出）时模型给 `true`。`reason` 是闭集码（`SCRIPT_REASONS`：`trajectory` / `per_record` / `needs_derived` / `multi_block` / `other`，不在闭集里降成 `other`）。**附加判断，坏了只丢这一项**，不拖垮整份列角色回答（其余字段的整份拒收规矩不变）；没给 / 不建议 = false，payload 里没有 `script` 键。提示词因此改变，`PROMPT_VERSION` 随之变，旧缓存整体失效重问（旧缓存里的回答没有这项判断，不会被当成「不建议」沿用）；`Judgement.from_json` 对没有该键的旧文件照常读。payload：`script: {recommended: true, reason_code}`，只在建议时出现。
   - **前端自动启动**（`dataPrepareStore.autoStart`，`DataDrawer` 的 `onSelect` 与读懂数据的结果两处调用）：用户在清单里**点选**单个文件（不是合画、不是多选、不是方向键漫游的 `onFocusRow`、不是出图中），且「整理此刻可用」（探测可用 + 后端说有整理能用的连接 `prepare_connection`；`dataPrepareStore.prepareUsable` 一个纯函数，输入框的 `usePrepareAvailable` 与 `autoStart` 共用），且这份文件没有任何整理会话（`ready` / `failed` / `cancelled` / `asking` 一律不再起，也不替用户「接着说」），下列任一成立就等于用户发了一次空要求（`submit(path, '')`，即默认要求）：① 文件名属于需要脚本的格式（`web/src/lib/prepareAuto.ts`：后缀 `lammpstrj` / `dump` / `xyz` / `gro` / `log` / `out`，文件名 `XDATCAR` / `OUTCAR` / `POSCAR` / `CONTCAR`、`log.*`；前五个中的 `xyz` / `lammpstrj` / `dump` / `log` / `out` 与 `databinding` 的数据文件后缀集合一致，`gro` 与 VASP 文件名是维护者点名的结构 / 轨迹格式；整理会话本来就能读任何后缀的登记文件）；② 读懂数据回了 `script.recommended`（且这份文件是用户点选的那份）。每个（项目, 文件）**只自动起一次**（模块级记录，会话被放下 / 采用 / 失败之后也不再自动起；整理不可用时不占用这一次）。整理在跑时，主图上方那一行（`AiLine`）显示 `scripting`（「AI 正在编写并运行分析脚本，完成后将在此给出图」），规则先画出的那张图在这期间不当结果。
   - **外发说明保持可见**：自动启动的会话里，右栏已批准的整理外发说明（`PrivacyNote`，原文一字未改）保持展开，不管这台机器上是否「看过」；用户手动收起后不再展开。手动发送的行为不变。

**不新增外发内容类别**：自动启动之后发给 AI 的仍然只有 `prepare_tools` 模块说明里「发给模型的内容」的那七项（系统提示、首条消息、`source/…` 窗口、模型自己的脚本、试跑结果、`out.csv`、接着说的原话），隐私说明原文不变。本修订只改**系统提示的内容**与**何时启动**；「读懂数据」仍只发表名、列名、类型与统计摘要，新增的 `script` 是模型的**输出**，不是新的外发。

**这改写了 2026-12-04 修订里的一句事实**：该节「外发路径核实」写道「没有自动、后台或其它端点发起整理的路径」，`submit` 只由输入框发送与点选 AI 反问选项两处用户动作触发。现在**多了一条用户点选文件触发的自动路径**（仍只有 `POST /api/ai/data-prepare/start` 一个入口，仍只经 `dataPrepareStore.submit`；仍不是后台任务：只在用户点选一个文件、整理此刻可用、且从未对这份文件起过之后发生；codex-plugin 没有这条路径）。这等于用户点选一个轨迹 / 日志 / 被判需要脚本的文件，就把这份文件的内容发给了他连接的 AI——**这是行为上的变化，正是维护者要的**，但它把「发送」从显式动作变成了「点选」，隐私说明必须在眼前（上一条）。关掉「让 AI 整理数据」子开关即整条路径不可达。

**1.0 登记**：本修订扩大了「模型写准备脚本」已登记豁免（`docs/1.0-release-readiness.md` §1.8 的 0215 一行）的触发方式，不是新能力；维护者 2026-12-07 同意「需要脚本才能读的格式自动开始」，并说「只要写脚本能够得到更深层次更好的结果，就优先写脚本进行分析」。§1.8 该行「裁决」栏已追加「2026-12-07：选中需要脚本或 AI 建议脚本的文件时自动开始整理（用户 12-07 同意）」。

**看护**：后端 `tests/test_ai_data_roles.py`（`script` 的解析 / 缺省 / 降级 / 随提示进缓存键 / 旧缓存文件）、`tests/test_ai_data_prepare.py`（提示含分析方法要点且有篇幅上限）、`tests/test_ai_data_prepare_trajectory_eval.py`（轨迹 → 派生量离线评测）；前端 `web/src/components/datastudio/prepareAutoStart.test.tsx`、`prepareAutoStartList.test.tsx`（后缀触发、`script.recommended` 触发、合画 / 多选 / 方向键漫游 / 已有会话 / 只一次 / 不可用不触发，`scripting` 提示行，自动会话的外发说明展开）。

**评测**：新增一个只用合成数据的离线用例（`tests/test_ai_data_prepare_trajectory_eval.py`）：合成 LAMMPS dump（6 帧 × 144 原子，表面起伏随帧增大），判据是「每帧一行、含 Ra / Rq / Rz 类派生量、数值与独立算法一致」，金样脚本过、只搬运原始列的脚本能过契约但过不了判据（行数 = 原子数 × 帧数）。**没有跑真模型**。建议要跑一次真模型评测（本地，用本次提示 vs 旧提示各跑同一批「原始列只是中间量」的文件，如合成轨迹、谱图、多块日志，对比「是否算了派生量、行数是否合理、口径有没有写进总结」），与读懂数据的 `script` 判断在 `data_figure_bench.py --suite roles` 上的命中率；每次跑真模型前先问维护者。

## 修订（2026-12-07）：订阅登录（Codex / Claude Code）也能当「让 AI 整理数据」的连接（第六节第 3 期，叠在上一节内置 AI 之上）

**起因**：用户 2026-12-07 反馈「我刚刚已经登录了 gpt。但是我打开 lammpstrj 文件的时候，它似乎还是不能用写脚本的方式来进行分析，画出来的图还是很丑」——整理的连接条件当时只认自填 Key / 账号登录 / 内置 AI，订阅登录被 `resolve_connection` 排除在外。同日维护者对上一节两件事回复「两个都同意……先做第一个」，本节做第二个。

**一、连接**：`resolve_connection` 放行 `kind == "cli"`（`sub:codex` / `sub:claude`），条件有二：
- **`auto` 顺延到订阅（用户 2026-12-07 改判，推翻 2026-12-02「B2」对整理的限制）。** 协调者转述用户原话：「1.批。2.用订阅。3.可以用我的订阅」（第 2 条答的是「`auto` 要不要顺延到已登录的订阅」）。`auto` 的顺序因此是：内置 AI → 自己的 Key → 已登录的订阅。这**只对「让 AI 整理数据」**：「读懂数据」的 `ai_data_roles._auto_connection` 仍不顺延（B2 原样，另有用户决定前不动）。多份订阅同时登录时，按能力缓存里现有的连接顺序（`ai_data_aichoice.cli_conns()`，与 AI 菜单里订阅出现的顺序一致）取**第一个适配器支持整理的**；不是随机、也不是「最近用过」。用户在菜单里指定了某个连接 / 选了「不用 AI 分析」时不顺延。隐私句按**实际用到的连接**选（`prepare_connection_kind`），所以顺延到订阅时界面显示的是订阅那句。
- 适配器支持整理的命令（覆写了 `build_prepare_command`，目前 Codex、Claude Code）且连接里有已解析的型号；不满足 = 没有。
**指定了某个连接 = 只用那一个，绝不换成别的**：指定的订阅起不来（没装 / 进程起不来 / 退出报错）一律是失败的结局（`internal` / `auth` / `network` / `budget`），**不退到内置 AI、不退到自己的 Key**，也不重试。`prepare_connection_kind` 报 `"cli"`（`ai_data_prepare_session.connection_kind` 是种类的唯一判处，`app._understanding_view` 只转发）。

**二、方案：CLI 经 MCP 回调本进程，不让 CLI 自己在候选目录里干活。** 备选是改图助手（0147 / 0206 / 0212）那一种：CLI 起在候选副本里自己读、自己写、自己跑命令，收尾靠起跑快照 + 项目指纹事后核。整理不走它，理由三条（都来自本 ADR 已有的约束）：
1. `run_python` / `check` 只有由父进程经 `fixtools/trial.run_python`（写入绊线 + 禁起进程 + 系统沙盒 + 断网 + 读白名单）跑，`cand.checked` 的账（输入 / 输出 sha256、同一输入两次字节相同）才可信；CLI 自己跑出来的表无从核对。
2. `source/` 的窗口读、抽样与整任务累计上限（`SOURCE_WINDOW_MAX` / `SOURCE_TOTAL_MAX`，加密钥形状脱敏）**就是外发范围**（第四节）；几个 GB 的轨迹不能让 CLI 自带的 `Read` / `cat` 整份读进去。
3. 写入拦不拦得住（第三节）：Claude 没有系统沙盒、Codex 在 Windows 的沙盒有已知故障；只有「写入只发生在父进程、判据只有 `_resolve` 一处」三个平台都拦得住——这也是这一格能从「事后发现 / 不保证」升成「拦得住」的唯一办法。
所以走「AI 修复」「转换」已有的先例（`fixmcp.py` 的 `fix-mcp` 子命令，新增第三种模式 `--prepare-id`；回调端点 `GET /api/ai/data-prepare/<sid>/mcp/tools`、`POST …/mcp/tool`；一轮一枚 scoped token，`X-Tavotto-Prepare-Token`，只对这两个路径与这个会话有效，这一轮结束即失效，令牌只在子进程环境里、不进 argv、不进轮询）。**工具是 `DataPrepareToolset` 现成的那一套**，在本进程里、同一个候选目录、同一批父进程回调上执行（`engine/ai_data_prepare_cli.py`）；接缝是 `PrepareExecutor` 的 `agent` 回调，状态机、候选、预算累计、`ready` 的判据、接着说、采用都是原来的一份。

**三、第三节那张表里订阅两列的新写法**（本节之后以此为准；内置循环那一列不变）：
- **工具层的写**：拦得住，三个平台一样（写入只发生在父进程，判据 `_resolve`）。CLI 自己：Codex `--sandbox read-only`（macOS / Linux 是系统沙盒、Windows 沿用 `windows.sandbox="unelevated"`，写被拦，仍是 CLI 的行为）；Claude `--tools ""` 不给任何自带工具、`dontAsk`、`--settings` 的 allow 只有本服务的 MCP 工具、deny 把读 / 搜 / 命令 / 写 / 联网再拒一遍（纵深）。**CLI 自带命令行也被拿掉，没有「跑命令」那一格**；模型写的 Python 由 Tavotto 在 `trial.run_python` 里代跑（同内置列）。
- **读**：Claude 没有读的手段（连 `Read` 都没有）；**Codex 自带命令行的读不受只读沙盒限制**（它是 CLI 的行为、不是 Tavotto 的保证，与 0149 D3 修复会话同一条已接受的风险）。所以隐私句不承诺「只发这份文件」，见第六节。CLI 的工作目录是每轮新建的**空**目录，不是项目、不是候选。
- **会话不落历史**：Codex `--ephemeral`、Claude `--no-session-persistence`——数据原文经工具结果进了模型上下文，不留在 `~/.codex/sessions` / `~/.claude`。`--ignore-user-config` / `--setting-sources ""` 不读用户自己的配置，用户自己的 MCP 服务与 hooks 不会被拉进来；**不注入第三方接口**（`fix_cli_command` 会按用户给这个 Agent 选的接口改写命令，整理不走它：订阅连接就是订阅，不换目的地）。型号显式给。登录态仍在 `CODEX_HOME` / Claude 自己的位置，Tavotto 不读不存。

**四、收尾纪律**：
- **`finish` / `ask_user` 通过的那次调用在 `tool_lock` 里把本轮关门**，之后迟到的任何调用（含 `edit_file`）一律拒——否则迟到的写会改掉已核过的字节。取消、超时、工具调用超次数同样在同一把锁里先于执行判断。
- 取消 / 超时 / 收尾：只结束**自己起的**那个进程（`ai_bridge._terminate`：POSIX `killpg` 自己的进程组、Windows `taskkill /T /PID`，绝不按名字杀），再等在途工具退出才返回、才删候选与 CLI 的空工作目录；`finish` 之后给 CLI 20 秒自己退出。墙钟用的是整个任务剩余的那一份（`remaining().seconds`）。
- **`done` 的形状与结局码的闭集与内置循环相同**，所以 `_finish_round`、状态机、轨迹、对话记录、「接着说」不动：`tool` 事件由回调里的执行发出，对话里的「读了 / 写了 / 试跑 / 检查」步骤与内置循环同一份；CLI 的输出不当结论、不入日志（只读掉、不读会写满管道）；失败码来自 stderr 的内容无关分类（`cli_failure`：`auth` → `auth`、`network` → `network`，其余 `internal`）；CLI 正常退出但没调 `finish` = 与内置循环里「模型只回了文字」同一处理（`check_not_passed`，除非之前 `check` 已通过）。起不来 / 没装 = `internal`。前端除隐私那一句外无感知。
- **真机核对（2026-12-07，Codex 0.174、Claude Code 2.1.337，隔离目录）**：Codex `--sandbox read-only` 下它自带命令行**写**被拦（`operation not permitted`），但**读不受限**（`ls ~`、`cat /etc/hosts` 都成功）——模型若不听提示词的「不用命令行」，理论上能读到本机别的文件并随对话发给 OpenAI；已批隐私句只覆盖「这份文件、脚本与结果」，这一点没有被它覆盖，要靠提示词约束、而不是 Tavotto 能保证的。Claude Code 用 `--tools ""`，没有命令行可用。
- **管不到的（如实）**：模型的轮数与 token 在 CLI 里看不见——只有墙钟、工具层上限（试跑 / check 次数、数据原文与脚本输出累计量）和每轮 `MAX_TOOL_CALLS`（150）次工具调用有效；用量里 token 记 0（`usage_reported` 假）；订阅不按量计费，界面不显示花费。

**五、隐私（用户 2026-12-07 已批，一字不改）**：整理经订阅登录发给 OpenAI / Anthropic 是一条**新的外发路径**。已批的 `dataFigureV2.privacy.send` / `sendHosted` 一字未动；新增 `dataFigureV2.privacy.sendCli`，**已批文字**（`PrivacyNote` 在 `prepare_connection_kind === 'cli'` 时用它；`docs/privacy.md`「Optional AI assistant」一节写了同一句英文，`tests/test_ai_data_prepare_cli.py` 逐字钉住 zh / en / privacy.md 三处）：
> 你写的要求、这份文件（路径、大小和内容），以及 AI 写的脚本和运行结果，会通过你已登录的订阅账号发给对应的模型服务商（OpenAI 或 Anthropic），由其按各自的条款处理。使用 GPT 订阅时，它还可能读取本机其他文件。

**2026-12-08 补一句（用户选 C）**：上一节「真机核对」查出 Codex 只读沙盒拦写不拦读。用户 12-08 对「怎么处理」答「2 C」：**功能保持现状**（`auto` 顺延、Codex 与 Claude Code 两种订阅都能用于整理，不加读取限制），**只改隐私说明**——在上面已批句末尾接上用户认可的半句「使用 GPT 订阅时，它还可能读取本机其他文件。」，原句一字未动。英文对应句："When you use a GPT subscription, it may also read other files on this computer." zh / en / `docs/privacy.md` 三处逐字一致，由 `tests/test_ai_data_prepare_cli.py` 钉住。

**六、1.0 豁免**：`docs/1.0-release-readiness.md` §1.8 中 0215 那一行已登记「用户 12-07 同意：订阅也用于整理，auto 顺延」。

**七、第六节第 3 期的前提这次没有满足**：「在三个平台用真 CLI 实测写入行为（L-130），Claude 的钩子实测通过」。本节没有用钩子（换成了拿掉自带工具），也没有真 CLI 的实测——**这不挡本地提交，但挡合入后默认可用之前的验收**。要用真 CLI 在真机上核的：
1. Codex：`--ephemeral` + `--ignore-user-config` + `-m <型号>` + `exec -` 读 stdin 的组合在实际版本上能起、登录态（`CODEX_HOME`）不丢；MCP 服务能被拉起、`default_tools_approval_mode="approve"` 让工具免审批；`--sandbox read-only` 下它的自带命令确实写不进去（macOS / Linux / Windows 各一次，Windows 带 `windows.sandbox="unelevated"`）。
2. Claude Code：`--tools ""` 不影响 MCP 工具；`--setting-sources ""` 与 `--settings` 同用时 allow / deny 仍生效（即使不生效，`dontAsk` + `--allowedTools` 也只放行 MCP 工具）；`--no-session-persistence` 在 `-p` + stdin 下可用；订阅登录态在 `--setting-sources ""` 下不丢（结构化路径已在用，整理多了 MCP）。
3. 一次真实整理（一份 `.lammpstrj`）：整轮能到 `ready`，超时 / 取消真的收掉整个进程组（Windows 的 `taskkill /T`）。
4. Codex 自带命令行的读：确认隐私句措辞据实（它可能读到工作目录之外的文件，但本轮的工作目录是空的、提示词只让它用 Tavotto 的工具）。

**测试**：`tests/test_ai_data_prepare_cli.py`（命令行契约：两个适配器的 argv / 权限 / 令牌与提示词不进 argv / 不注入第三方接口；回调认证：错令牌 / 别的会话 / 轮结束 / 路径与方法；一整轮端到端：假 CLI 进程用真的 `fixmcp.Callback` 打真 server 走完 `ready`、迟到调用被拒且核过的字节不变、越界写被工具拒绝且工作区外零新增、`ask_user`、取消只杀自己的进程、墙钟与调用次数 = `budget`、非零退出的闭集失败码、起不来 / 退出都不换别家、接着说累计不归零、`auto` 不顺延到订阅）、`tests/test_ai_data_prepare_session.py` / `tests/test_ai_data_prepare_toggle.py`（连接解析、`prepare_connection_kind == "cli"`）、`web/src/components/datastudio/prepareNotice.test.tsx`。

## 修订（2026-12-08）：Codex 插件可以显式发起整理（ADR 0236）

维护者 2026-12-08 拍板：外部 Agent（Codex 插件的 MCP 工具）**可以**显式发起整理与「读懂数据」。**截至本修订尚未实现**（ADR 0236 第 2b 期），
所以上文 :379 与 :433 「codex-plugin 没有这条路径」此刻仍是事实；实现之后改为：没有自动、后台的发起路径，插件只在 Agent 显式调用工具时发起，
会话、开关（两道都开）、连接解析、试跑沙盒与数据页同一份，不另起一套。详见 [0236](0236-data-figure-agent-tools.md)。

## 修订（2026-12-10）：关联的外部数据文件夹里的文件也能整理

维护者要求「让 AI 整理数据」支持 `@data/` 下的文件（ADR 0178 同日修订「补」一节）。本文件的约定对它**一字不变**：同一套「读懂数据」授权与整理授权、同一份外发内容种类、同一个试跑沙盒。只有三处落点不同：

1. **源文件**经 `datalink.resolve()` 钉死（越界 / 符号链接逃逸 / 失效仍回 `prepare_source_invalid`）；凭据形状的拦截、普通文件、发现遍历能列出这几道照旧。
2. **写在项目里**：整理脚本与整理后的表采用时落在项目根的 `tavotto_figures/`，关联文件夹零写入。
3. **读白名单**仍是文件级：`files` 只有被整理的这一个文件。没有放宽任何一项（不放开它所在的文件夹或上级）。

模型看到的试跑输出、工具返回与提示词里不含绝对路径（`sanitize_output` 把源文件换成 `source/@data/<名>`，关联文件夹换成 `<linked-data>`）。

## 修订（2026-12-11）：`finish(plot.color)` 与界面语言

**起因**：真数据试用里整理对了表，但（一）收尾给的建议只能说「x、y、分组」，表是「空间坐标 + 高度」时，规则只好把它当散点；（二）界面是中文，模型的总结与提问却是英文——用户没写要求时（选中文件自动开始）模型没有任何语言线索。

**一、`finish(plot)` 多一个可选的 `color`**（ADR 0178 同日修订「平面分布图」）：两个位置坐标作 `x` / `y`、每个位置的量作 `color`。`Checker.suggest` 在**父进程**核对输出表：`color` 必须是输出表里的数值列、与 `x`（也得是数值列）和 `y`（只有一列）都不同；任一条不满足就只丢 `color`（`x` / `y` / `group` 的建议照旧，没有 `color` 的老建议逐字不变）；收下的 `color` 与 `x`、`y` 一起存进候选的 `suggested`，`suggested_answers` 再按「数值横坐标 + 单列纵轴 + 不同的数值列」换算成 `answers.color`，`merge_suggested` 保证一列不担两个角色、用户给的优先。系统提示词与工具描述写明何时用：**两个都是位置、每个位置一个值时**用 `color`，**不要**把空间坐标当 `x`、高度当 `y`（那会被画成散点加拟合线）。

**二、界面语言只以语言代码进首条消息**：请求体的 `locale`（`start` 与 `continue`，只取语言部分，`normalize_language`，闭集 `zh` / `en`，认不出 = 没有）存在会话上（`PrepareJob.language`），经 `PrepareHooks.language` 进首条消息的一行 `Interface language: Simplified Chinese (zh).`；用户没写请求（默认那一句，`PrepareHooks.no_request`）时再多一句「下面这句只是默认，把给用户看的总结 / 问题 / 选项按界面语言写」。「接着说」沿用会话起头记下的语言，新的请求带了就以新的为准；三种首条消息（首轮、接着说、带之前的对话）都带同一行。系统提示词增一段：**给用户看的每一句话按用户自己请求的语言写；首条消息说用户没写请求时按界面语言写**。没带 / 闭集外的语言：首条消息与此前逐字相同。CLI 路径复用同一个 `first_message`，同样生效。

**隐私**：外发内容的**种类没有变**（`prepare_tools` 模块文档里「发给模型的内容」那一列表多写了第 2 条后面的「界面语言：只有语言代码」）；语言代码不是用户数据，首条消息本来就带着环境说明等非用户内容。**界面隐私文字（`dataFigureV2.privacy.*`）一字未改**——如果维护者认为一个语言代码也要在文字里点出，请单独定稿，本次没有擅改。

**看护**：`tests/test_ai_data_prepare_language.py`（闭集、首条消息有无语言行、默认请求那一句、接着说沿用与更新、系统提示词与文档列表）、`tests/test_ai_data_prepare_api.py` 末尾一条（两个端点把 `locale` 传到会话）、`tests/test_ai_data_prepare_suggest.py`（`finish.plot` 工具模式的字段集）。


---

## 修订（2026-12-16）：`finish(plot.y_scale)`——分析需求里的纵轴刻度要落到图上（#3010）

**起因**：真机验收里用户写「比较 control 和 treated 的生长曲线，纵轴用对数坐标」，模型的总结写「对数纵轴上实际画出的量」，推荐的「点 + 折线」却是线性纵轴。根因：用户这句话只送进整理模型；模型回给 Tavotto 的只有一张表和 `finish(plot)`（`y` / `x` / `group` / `x_kind` / `color`），**没有任何坐标轴刻度的通道**，配方层的 `scale`（`log_y` 等，ADR 0178）只会按判据自动设；总结是自由文字，没有人核对它与图是否一致。模型只好自己多算了 `ln` 列去「凑」对数。

**决定（维护者 2026-12-16 批准）**：
1. `finish(plot)` 多一个可选的 `y_scale`，闭集 `linear` / `log`（缺省线性）。`Checker.suggest` 只收 `log`，与有合法 `y` 的建议同进同出；`suggested_answers` / `merge_suggested` 换算成默认 `answers.y_scale`，用户已给的（依据行上点了「纵轴改用线性刻度」）以用户的为准。`answers.y_scale` 闭集 `log` / `linear`，不算接管列角色，进幂等键。
2. 配方层（`ai_data_recipe.default_candidates`）只对趋势类生效：**画出来的每个纵轴值都 > 0**（与 `validate_recipe` 的 `log_nonpositive` 同一口径；夹文字的格子先套用户的处理规则，大表看概览扫描的最小值）才给 `scale: log_y`（横轴也是对数时合成 `log_xy`）。含 0 或负值整张保持线性、一个点不丢，响应 `roles.y_scale = "linear"` 并带 `roles.y_scale_note = "nonpositive"`；原先就没有刻度要求的表，响应与配方逐字不变。
3. 界面：依据行末尾一句「纵轴已采用对数刻度。」+ 行内「纵轴改用线性刻度」（改回线性后是「纵轴改用对数刻度」）；退回线性时只说原因，不给切换。与横轴的 `x_scale` 同一模式。
4. 整理模型的系统提示词新增「Axes」一条：Tavotto 默认画线性轴，要对数纵轴就保留原始列、设 `y_scale: "log"`，不要为此另算对数列；总结里不得声称按某种坐标绘制，除非 `plot` 确实让它如此。其余坐标轴 / 样式要求做不到时要在总结里说明。

**不做**：没有给 `x_scale`、坐标范围、图幅等别的图形选项开通道（需要时再按同一形状加）；不用关键词解析用户原话；不检查总结文字（靠提示词约束，图上的依据行才是事实来源）。

**看护**：`tests/test_ai_data_y_scale.py`（对数 / 缺省线性 / 与对数横轴合成 / 含 0 与负值退回并说明 / 用户改回线性与闭集 / 只看真会画的点 / 建议换算与用户优先）、`tests/test_ai_data_prepare_suggest.py`（`Checker.suggest` 的 `y_scale` 闭集、工具模式与提示词）、`web/src/components/datastudio/dataYScale.test.tsx`。

## 修订（2026-12-21）：整理 agent 多一个看表结构的工具 `look_table`（ADR 0249 第 1 期）

工具集加 `look_table`：对 `source/<标签>` 返回工作表清单、≤40 行×26 列的格子窗口（A1 坐标、每格 ≤40 字）、合并单元格、Tavotto 认出的几块与规则读法（`engine/ai_data_layout.py`）。
外发清单第 3 条补上它：返回的内容按 UTF-8 字节数计进同一个原文累计上限 `SOURCE_TOTAL_MAX`，同样过 `scrub_secret_shapes`；属于已批准隐私说明里「这份文件的内容」，文字不改（维护者 2026-12-21 Desk c-048ec56e03 / c-67018f696d）。

## 修订（2026-12-22）：宿主里的整理数据（ADR 0248 第 7 期、ADR 0236 §二）

Codex / Claude Code 等经插件工具 `tavotto_data_prepare` 整理数据。与上文的区别只有两处：**脚本由宿主自己的模型写**（Tavotto 不调任何模型、
不需要 AI 连接）；进程、会话在 MCP 进程内（桌面看不见，重启即丢）。候选、试跑、校验、采用是同一份代码，边界不放宽
（维护者 Desk 卡 c-90653a5f2c：本机运行，与桌面同级）。交给宿主 AI 的内容见 `engine/preparehost` 模块说明，范围不超过本 ADR 发给模型的内容。
隐私一句（维护者定稿原文，Desk 卡 c-000c55b711，逐字）：「整理数据时，数据文件的列名、开头几行和脚本的运行结果，会交给你在编辑器里使用的 AI。」

## 修订（2026-12-22）：整理脚本可以 import Tavotto 的读表模块（ADR 0249 第 2 期）

「不许 import tavotto」留一个例外：公共运行时模块 `tavotto_plot_<8 位>.py`（`ai_data_template.runtime_module`，只用标准库、不含数据；`read_xlsx` / `read_delimited` 与规则读表、生成的画图脚本同一份源码）。
* **试跑**：`run_trial` 把当前这一版模块写进试跑目录的 `work/`，与 `prepare.py` 同级（守卫把脚本目录放回 `sys.path` 最前）；它不算多余产物。首条消息多一行模块名（`PrepareHooks.runtime_module`），系统提示加「Reading a table」一节。
* **采用**：`plan_adopt` 按 AST 找脚本 import 的 `tavotto_plot_*`；不是当前这一版（检查之后升级过）= `prepare_candidate_changed`。只采用表时模块随脚本落进 `tavotto_figures/`（不存在就建、字节相同就复用、被改过 / 是链接 = `prepare_target_exists`，本次已建的一起撤回）；采用并出图时由出图提交那份公共模块一并落下（`_build` 核同一目录、同一版本）。
* 「采用只带一个脚本」的契约不变：模块是 Tavotto 生成的公共文件，不是模型写的第二个脚本。发给模型的内容不变（模块名是 Tavotto 自己的文件名）。

## 修订（2026-12-22）：`finish(reading)`——表本身已经整齐时，脚本由 Tavotto 写（ADR 0249 第 3 期）

`finish` 多一个可选的 `reading`（`sheet` / `region` / `header_row`，只认 XLSX）：某一块本身就是要的表、不用计算也不用改形状时，模型只说读哪一块，不写脚本。
* **谁写脚本**：`ai_data_prepare_reading.build` 先用规则读表按这一块读一遍，读得成才按固定模板生成 `prepare.py`（读表那一句与生成的画图脚本同一个 `_xlsx_reader_expr`；行列原样，单位行写回第二行），替换候选里已有的那份。
* **契约不变**：之后的检查（跑两遍、报告行、输出表）、暂存、采用、来源证明与模型自己写的脚本是同一条路，`finish` 照占一次检查次数。另核输出表读回来的列名与行数和规则读到的相同，不同 = `reading_changed`；模型改过脚本之后这一条不再适用。
* **读不成**（范围是空的、表头行在块外、不是 XLSX、参数形状不对）：回稳定码，脚本不动、不占检查次数。
* 没有选「直接带着 `region` 去出图、不落脚本」：那要改采用契约与界面；现在这样采用后仍是「脚本 + 表」，重跑照旧。
* 发给模型的内容不变：错误里只有稳定码，脚本读回属于已有的第 4 条。
* 来源证明第一行仍写「made by an AI-written script」：对这种脚本偏保守（读哪一块是 AI 定的，脚本是 Tavotto 写的），文字未改。

看护 `tests/test_ai_data_prepare_reading.py`。

## 修订（2026-12-23）：写在结束语里的问题也是在问用户

真模型评测（ADR 0249「评测」）里，没做成的 12 次有 10 次是模型把问题写在结束语里、没有调 `ask_user`：用户看到的是「没有做成」，而不是那句问话。
* 一轮正常结束、没有 `finish` / `ask_user`、没有通过检查时，看**最后一次工具调用之后**说的话：带问号（半角或全角）= 在等回复（`asking`，对话记录里标 `question`），否则仍是 `check_not_passed`。只认问号，不猜语气；出错、超限、取消的结局不受影响。
* 订阅 CLI 此前丢弃全部输出，现在在内存里留最后一段话（`AgentDefinition.prepare_said`），与内置循环一样作为文字事件进对话记录；仍不当结论、不入日志。助手的「从数据出图」不取。

看护 `tests/test_ai_data_prepare_cli.py`、`tests/test_ai_data_prepare_dialogue.py`。

## 修订（2026-12-23）：「发送给 AI 的内容」一律默认收起

维护者看真页面后定：浮层自己打开会盖住下面的选项，「这里不要默认展开」。取代 2026-12-04 的「第一次自动展开」与 2026-12-08 的「外发说明保持可见」：

* 第一次看到、自动启动的整理、手动发送，都只留输入框下那一行入口（锁 + 「发送给 AI 的内容」），点了才展开。已批的三句原文一字未动。
* 「看过没有」的本机记忆（`prepareNoticeStore`）没有用处了，删掉；旧机器上留下的 `tavotto.data-prepare-notice` 键不再读，无害。

看护 `prepareNotice.test.tsx`、`prepareAutoStart.test.tsx`。

## 修订（2026-12-25）：交卷时先试画一次；误差列由写表的一方说明

开发用的公开考卷里，规则读不成的 28 张表交给整理之后，表多半是对的，首选图却常常错。原因不在整理，而在交接：几列放在一起比较时出图规则一次只画一列，别的悄悄没了；名字看不出是误差的列（`dg2(t)`）没人认得；整张画不出来时模型也不知道。

* **试画一次**：`finish` 的表通过检查之后，`Checker.review_plot` 用出备选的同一套规则（`ai_data_prepare_plot.review`）看首选图画了哪些列。会漏掉建议的纵轴、用不上建议的横轴 / 分组、说明了的误差画不上、或一张也画不出，就回 `plot_incomplete` 并说明原因与该写成什么形状。**一次任务只退回一次、不占检查次数**，时间不够不退回，原样再交就收；试画自己出错一律放行。
* **`finish(plot.error)`**：与 `y` 逐项对应的误差列。`Checker.suggest` 核过才留，数目对不上或有一项不合法就整项丢掉（错配比不画更糟）；出备选时写进 `DataSummary.stated_errors`，有它就不再凭名字猜。名字没说是哪一种误差的仍记 `unknown`，不当成 SD。
* **提示里写明哪种表画得成哪种图**：曲线、比较、已求过均值的表各是什么形状。表里既有重复值又有算好的均值与误差时用重复值。
* **发给模型的内容不变**：退回的话里只有它自己写的列名，和横轴上重复的至多三个取值（来自它自己的输出表，`run_python` 的预览本来就给它看）。
* 随带修正（直接读表也适用）：`Standard deviation`、`Std. Deviation`、`Std. Error of Mean` 这类写全了的英文列名认作误差列；此前只认缩写。

看护 `tests/test_ai_data_prepare_plot.py`、`tests/test_ai_data_prepare_suggest.py`。
