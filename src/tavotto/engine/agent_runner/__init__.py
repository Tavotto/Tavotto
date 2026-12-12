"""改图助手的内置执行器（ADR 0147，提议）：自己跑「模型 ↔ 工具」循环，不借 Codex / Claude Code CLI。

本包是核心循环：协议层 `wires`、工具层 `tools`、循环与预算 `loop`、进程入口 `__main__`，外加按任务分的工具集（`figure_edit`、`convert_to_editable`、
`data_prepare`）。有两种跑法，**循环与工具集是同一份**：

* **独立子进程**（`python -m tavotto.engine.agent_runner`）：改图助手与「转成可编辑版本」经 `ai_bridge` / `ai_agents.BuiltinAgent` 起它，只经 stdout 的事件行与父进程说话。
* **Flask 进程的工作线程里直接 `loop.run`**：AI 修复（`fixsession`，ADR 0149：工具要碰应用状态）与「让 AI 整理数据」（`ai_data_prepare_session`，ADR 0215：
  `run_script` / `check` 是父进程回调，要用 `fixtools.trial` 的受限子进程与候选目录的账）。模型写的代码在这两处都**不在本进程执行**，只经 `trial.run_python` 的子进程；
  本包因此必须保持纯标准库（Flask 父进程 import 它）。

边界（`docs/rules/backend/ai-builtin-agent-runner.md`「内置执行器」一节）：

* 纯标准库、Python 3.10 可跑；**不 import 科学栈、不 import `ai_bridge` / `ai_agents` / `ai_tasks`**（本包跑在
  独立子进程里，只经 stdout 的事件行与父进程说话）；唯一的内部依赖是 `tlstrust`（出站 HTTPS 的信任来源）。
* 密钥只经环境变量 `TAVOTTO_AGENT_API_KEY`；提示词只经文件 / stdin；事件与 stderr 不带文件内容、提示词、密钥。
* 失败一律不抛：结局写进最后一条 `done` 事件。
"""
