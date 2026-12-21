# 转成可编辑开放给宿主（`tavotto_convert`，Agent 工具对齐 ADR 0248 第 3 期）

> 2026-12-21 新增。速查行在 `codex-plugin/AGENTS.md` 的「按改动路径找细则」表里；这里是这一主题的**唯一全文**，改规则改这里，并同步那一行。
> 看护用例：`tests/test_mcp_convert_host.py`（真 MCP 入口）、`tests/test_converthost.py`（引擎侧）、`tests/test_agent_tool_parity.py`（目录对拍）。
> 桌面转换任务本体的规则在 `docs/rules/backend/ai-convert-to-editable.md`，这里只写宿主一侧多出来的部分。

- **形状**：一个合并工具 `tavotto_convert`，`mode = start | status | adopt | discard`。引擎没有 `converthost`、或「转成可编辑」被关
  （`ai.convert.enabled=false` / `TAVOTTO_NO_CONVERT_TO_EDITABLE=1`，与桌面同一个逃生口）时工具不出现、调用回 `convert_unavailable`
  （`converthost` 是**可选引擎模块**，只经 `_optional_engine`，登记在 `OPTIONAL_ENGINE_MODULES`）。工具名**不进** `usage.TOOLS`（走 `other` 桶，
  不升 `CONSENT_VERSION`）；降级 server 的 `NORMAL_TOOLS` 要有它。
- **谁做什么**：改写由**宿主自己的模型**做，`start` 的 `content` 就是整份新 Matplotlib 脚本；Tavotto 不调任何模型。Tavotto 负责桌面转换里
  不靠模型的那一半，**且是同一份代码**：候选工作区（`ai_convert.create_candidate`，原脚本字节不动）、写入（`convertwrite.write`，**目标路径只有
  Tavotto 定**，工具参数里没有路径；UTF-8、非空、≤ 2 MiB）、校验（`ConvertAdapter._precommit` 的全部检查，含「项目指纹不变」与影子脚本真跑一遍）、
  并排对照（`ai_convert.comparison_of`）、留存与采用（`ai_convert.stage` / `adopt`：新建不覆盖、采用前再核原脚本 sha256 与候选摘要）。
  校验运行的 runner 与桌面是同一份（`engine/convertrun.make_runner`，`app._convert_runner` 只是它的壳）。
- **流程**：`start`（项目 + 脚本 [+ `library` / `source_language` / `original`]）→ 回 `convert_id`、`guidance`（做法说明，与桌面提示词是同一批模板，
  `ai_prompt_pack.convert_host_guidance`）、`target_name`；宿主写好整份脚本，`start` 带 `convert_id` + `content` → 通过 = `status: ready`
  （含 `comparison`、`adopt_adds`，预览图走 image 内容块、不进结构化结果）；不过 = `status: needs_fix`（`checks[]` 每条带 `reason` 与可修的 `fix`
  文字，与桌面修正指令同一份）。同一候选最多提交 `MAX_SUBMISSIONS`（3）次，用完丢弃。`status` 看状态；`discard` 丢弃。
- **adopt 两步确认**（ADR §五）：宿主没有「采用」按钮。第一次 `adopt` 只回预览（`status: needs_confirmation`、`executed: false`、会新建哪个文件、
  对照）+ `next: ask_user`，一个文件都不写；用户同意后同一个 `convert_id` 带 `explicit_confirm=true` 再调才写。预览绑定当时的候选摘要、一次性：
  没预览就带 `explicit_confirm`、或候选在预览后重新提交过，都只回预览。新建的是原脚本旁的 `<名>_matplotlib.py`（重名加序号，永不覆盖），
  之后桥刷新注册表、`next` 指向 `tavotto_open_figure`。
- **宿主里不替用户装包**：桌面转换校验前按用户的依赖决定自动装包 / 停住等确认；宿主里**不接依赖钩子**（装包要用户点头、宿主没有卡片）。缺包照实报
  `missing_dependency`，`next` 指向 `tavotto_fix`（先预览、用户同意才装），装好后用同一个 `convert_id` 再交。
- **候选与进程**：未留存的候选只在本进程内存（有界 8 个，进程退出时清掉）；留存（`ready`）后落盘在数据目录 `cache/ai_convert/`（与桌面共用），
  换进程后 `status` / `adopt` / `discard` 带 `project_path` + `convert_id` 仍可用。`convert_id` 记住它的项目，之后可省 `project_path`，
  但每次调用前按**当前**授权根重新过 `check_scope`（宿主改根后一律拒）。项目路径只来自授权，结果里没有绝对路径。
- **宿主修复会话里的 `convert_script`**：仍不给（`HOST_WITHHELD`），`WITHHELD_ROUTES` 指向本工具。
- **隐私一句**（草稿，待维护者定稿）：「转换时读到的脚本和预览图，会交给你在编辑器里使用的 AI。」——工具说明里有，开始前由模型转告用户。
  Tavotto 自己不发任何网络请求；校验会在用户电脑上**运行这份新脚本**（与桌面转换同一套：写入只许落候选目录、项目指纹复核）。
