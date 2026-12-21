# 插件工具评测集

这是 Tavotto 宿主插件的一套 `claude plugin eval` 评测集：给模型一句真实的用户请求，看它能不能**凭工具说明与技能选对 Tavotto 的 MCP 工具、按对顺序调用、该先问用户的先问**。它量的是「工具说明写得对不对」，不量画得好不好。

15 个用例（`c01`–`c15`）覆盖：改图、期刊合规、规范化、刷新、期刊事实、标注、多图排版、审阅（发送 / 读意见）、改进建议、运行参数、数据出图、参考图复刻、报告期刊线索、导出。每个用例目录里有 `prompt.md`（请求，frontmatter 写轮数与回合上限）和 `graders/`（判分条件，都是不调模型的 `tool_used` / `tool_order`）。

## 它怎么工作

- 评测里的 Tavotto MCP 是**模拟的**（`mocks/tavotto/`）：每个工具一份 `<工具名>.md`，正文就是回包；`_tools.json` 是真实工具清单（说明与 schema），模型看到的就是它。
- 评测沙盒里**没有**用例里说的项目目录 `/Users/demo/paper`，所以带路径的用例都在 frontmatter 的 `append_system_prompt` 里交代了这一点（只讲环境，不提该用哪个工具）。
- 每个 mock 的回包要**给得出下一个工具必需的值**，否则模型走不完（例：`tavotto_layout_story` 必须回字符串 `base_revision` 与短号 `P1…`，`tavotto_layout_arrange_plan` 才调得起来）。

## 怎么跑（会花 Claude 额度，跑前先问维护者）

真跑会让每个用例的每一轮都调一次 Claude（外加不调模型的判分），费用按列表价计入你的额度或 API 账单；上一轮（2026-12-17，15 例 × 2 轮，Sonnet，无基线臂）约 2.6 美元。**没有维护者同意不要真跑。**

在仓库根（先 `git status` 确认工作区干净、已 fetch 最新 main）：

```sh
claude plugin eval codex-plugin \
  --trust-plugin --ablation none --model sonnet \
  --threshold 1 --max-cost-usd 5 --no-publish \
  --json codex-plugin/evals/results/run.json
```

- `--ablation none`：不跑「不装插件」基线臂（省一半钱；要看插件到底带来多少提升再改成 `with-without`）。
- `--max-cost-usd`：硬性费用上限，到顶就停并保留已跑的部分结果。
- `--case 'c07*'` / `--tag layout`：只跑某几个用例。`--runs 1`：每例只跑一轮。
- `--no-publish`：报告只留本机，不上传 claude.ai。
- 结果默认写到 `codex-plugin/evals/results/<时间戳>/`（`aggregate-result.json` 与 `report.html`）。**这个目录已 `.gitignore`，不入库**（里面有本机路径与模型轨迹）；结论写进 PR 说明即可。

不花钱的结构校验：

```sh
python -m pytest tests/test_plugin_evals.py        # 用例 / mock / 工具清单同源
python codex-plugin/evals/regen_tools.py --check   # _tools.json 与真实工具清单是否一致
claude plugin validate codex-plugin                # 插件清单本身
```

## 工具说明改了之后：重生成 `_tools.json`

`mocks/tavotto/_tools.json` 必须与真实 `server._tools()`（全部条件开关打开、内嵌画布关）一致，否则评测量的是一份过期的说明。改了任何工具的说明 / schema，或新增 / 改名工具：

```sh
python codex-plugin/evals/regen_tools.py          # 写回 _tools.json
```

然后给新增的工具补一份 `mocks/tavotto/<工具名>.md`（回包形状抄 `codex-plugin/mcp/tavotto_mcp/bridge.py` 的真实返回，必要时给下一个工具要用的值），需要的话补用例。漏了重生成或漏了 mock，`tests/test_plugin_evals.py` 会变红。脚本需要能 `import tavotto`（仓库 venv，或 `PYTHONPATH=src`）。

## 约定

- 项目路径一律用假的 `/Users/demo/paper`；mock 与用例里不放本机路径、用户名、密钥。
- 改判分条件、阈值、提示词措辞，等于改「尺子」，先问维护者。
- 细则：`docs/rules/plugin/plugin-and-marketplace.md` 文末「工具评测集」一节。
