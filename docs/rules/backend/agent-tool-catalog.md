# Agent 工具目录（agenttools）

> 出处：新建（2026-12-17），登记在 `src/tavotto/AGENTS.md` 路由表；依据 ADR 0248（`docs/adr/0248-agent-tool-parity.md`）第 0 期。
> 看护用例：`tests/test_agent_tool_parity.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 345
改到: `engine/agenttools/`
主题: Agent 工具目录 / 路线对拍 → `agent-tool-catalog.md`
必守要点: 新加或改名任何 Agent 工具（宿主 MCP、内置 runner 工具集、fixtools）都要同步登记目录；全文在细则里
-->

## 用途

工具散在三处定义：宿主 MCP（`codex-plugin/mcp/tavotto_mcp/server.py::_tools()`）、内置 runner 的任务工具集
（`agent_runner/tools.py`、`data_figure_tools.py`、`prepare_tools.py`，加 fix-mcp 转换模式的 `write_conversion_target`）、
`fixtools.REGISTRY`。`engine/agenttools/catalog.py`（纯标准库）是它们的**登记簿**：每个工具一条 `ToolSpec`
（路线、任务、组、档、条件组、实现位置、`pair`）。第 0 期只登记，不改任何运行行为，`description` / `input_schema` 仍在原处。

- 条目按「路线 × 任务」拆：同名不同义的（各任务的 `read_file`、`ask_user`、`finish`、`check`……）是不同条目，不许合并。
  key：宿主 `host:tavotto_x`，内置 `builtin:<task>:<name>`。
- 宿主 `tavotto_x` 与内置 `x` 是同一能力时用 `pair` 互指（对称、跨路线、同组）。
- 非 fix 工具的 `tier` 是登记值，运行时未使用，第 2 期起接入时复核；fix 工具的档与 `fixtools.REGISTRY` 对拍。

## 四个桶与 PLANNED_TOOLS

每个没有 `pair` 的工具必须落在且只落在一个桶里：

- `VIA_MERGED`：合并成组的对应。多个内置工具对应宿主一个合并工具（形状是多对一，所以不用一对一的 `pair`）。
  第 3 期：`convert_script` ↔ `host:tavotto_convert`（`CONVERT_HOST`，修复会话里的转换入口由「转成可编辑」工具覆盖）。
  第 2 期：内置 `fix` 任务的 33 个工具 ↔ `host:tavotto_fix` 的 `mode=tool`（同一个 `fixtools.REGISTRY`、同一套档位与两步确认）。
  不算覆盖的：`pick_file`（EXCLUDED）、`propose_fix` / `ask_user` / `finish`（宿主走 `next: ask_user` / `mode=finish`）、
  扣下的 `prepare_diagnostics`（缺口，第 11 期）、R 专属的 5 个（宿主只起 Python 修复会话，缺口留第 8 期，与「原生 R / ggplot2 在插件里」一起做）。
  `tests/test_agent_tool_parity.py` 真起一个宿主会话，核「已覆盖的真调得到、没覆盖的真调不到」。

- `EXCLUDED`：工具对齐方案 §五明确不对齐的项（内置不给 health / guide / refresh_project；宿主不给 pick_file、propose_fix 改 `next: ask_user`），每项带原因。
- `LOOP_NATIVE`：内置循环自己的原语（候选文件读写、跑脚本、`check`、`finish`、`ask_user`），宿主 Agent 自带等价能力，**不是缺口**；
  任务级入口的对齐另按期号走（转成可编辑 = 第 3 期，整理数据 = 第 7 期，修复 = 第 2 期）。
- `KNOWN_GAPS`：当前只在一条路线有、要补的工具，值是 ADR 分期号；补一项删一行（`GAP_MISSING_ROUTE` 记缺在哪条路线）。
- `PLANNED_TOOLS`：ADR 分期里还没有现有工具的新名字，只供对照，不进目录；测试只核它们不与现有名字重名，工具落地时从这里删掉。

## 新加工具必须登记

新加、改名、删除任一路线上的工具，都在同一个 PR 里改 `catalog.py`（加条目、必要时进某个桶或填 `pair`）。
`tests/test_agent_tool_parity.py` 与真实产出逐名对拍：宿主 `_tools()`（全部条件组打开，含 `fix_host`）、四套 `Toolset.tools()`、
`fixtools.REGISTRY`、`fixmcp.CONVERT_TOOL_NAME`——多了或少了即红；并核条件组名是真开关（全关只剩无条件的工具）、
三个桶互不交叠且不含目录外的名字、`EXCLUDED` 恰为 ADR 列的那几项。
