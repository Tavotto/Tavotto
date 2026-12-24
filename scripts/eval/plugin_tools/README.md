# 插件工具评测集

这是 Tavotto 宿主插件的一套 `claude plugin eval` 评测集：给模型一句真实的用户请求，看它能不能**凭工具说明与技能选对 Tavotto 的 MCP 工具、按对顺序调用、该先问用户的先问**。它量的是「工具说明写得对不对」，不量画得好不好。

15 个用例（`c01`–`c15`）覆盖：改图、期刊合规、规范化、刷新、期刊事实、标注、多图排版、审阅（发送 / 读意见）、改进建议、运行参数、数据出图、参考图复刻、报告期刊线索、导出。每个用例目录里有 `prompt.md`（请求，frontmatter 写轮数与回合上限）和 `graders/`（判分条件，都是不调模型的 `tool_used` / `tool_order`）。

## 它怎么工作

- 评测里的 Tavotto MCP 是**模拟的**（`mocks/tavotto/`）：每个工具一份 `<工具名>.md`，正文就是回包（带 `mode` 的按 `mode` 取 `fixtures/<工具名>-<mode>.json`）；`_tools.json` 是真实工具清单（说明与 schema），模型看到的就是它。
- 评测沙盒里**没有**用例里说的项目目录 `/Users/demo/paper`，所以带路径的用例都在 frontmatter 的 `append_system_prompt` 里交代了这一点（只讲环境，不提该用哪个工具）。
- 每个 mock 的回包要**给得出下一个工具必需的值**，否则模型走不完（例：`tavotto_layout_story` 必须回字符串 `base_revision` 与短号 `P1…`，`tavotto_layout_arrange` 的 `mode=plan` 才调得起来）。

## 怎么跑（会花 Claude 额度，跑前先问维护者）

真跑会让每个用例的每一轮都调一次 Claude（外加不调模型的判分），费用按列表价计入你的额度或 API 账单；上一轮（2026-12-17，15 例 × 2 轮，Sonnet，无基线臂）约 2.6 美元；2026-12-24 约 3.0 美元。**没有维护者同意不要真跑。**

评测集放在 `scripts/eval/plugin_tools/`，**不在插件目录里**（不随插件分发）。而 `claude plugin eval` 要求评测目录是插件根之内的真目录：软链会被拒（`is a symlink — refusing to write there`），仓库挂的 worktree 太多时也会拒绝启动（2026-12-24 实测，2.1.358）。所以在仓库外导出一份不带 git 的副本来跑：

```sh
R=$(mktemp -d)                                    # 仓库外的临时目录
git archive HEAD codex-plugin scripts/eval/plugin_tools | tar x -C "$R"
mv "$R/scripts/eval/plugin_tools" "$R/codex-plugin/evals"
cd "$R/codex-plugin"
claude plugin eval . \
  --trust-plugin --ablation none --model sonnet \
  --threshold 1 --max-cost-usd 5 --no-publish -j 3 \
  --output-dir "$R/out" --json "$R/run.json"
```

- 导出的是已提交的内容，改了没提交的不会带进去。
- `--ablation none`：不跑「不装插件」基线臂（省一半钱）。
- `--max-cost-usd`：硬性费用上限，到顶就停并保留已跑的部分结果。
- `--case 'c07*'` / `--tag layout`：只跑某几个用例；`--runs 1`：每例只跑一轮。
- `--no-publish`：报告只留本机，不上传 claude.ai。
- 结果在 `--output-dir`（`aggregate-result.json` 与 `report.html`）和 `--json` 指的文件里，**不入库**（里面有本机路径与模型轨迹）；结论写进 PR 说明即可。

不花钱的结构校验（在仓库根）：

```sh
python -m pytest tests/test_plugin_evals.py                  # 用例 / mock / 工具清单同源
python scripts/eval/plugin_tools/regen_tools.py --check      # _tools.json 与真实工具清单是否一致
claude plugin validate codex-plugin                          # 插件清单本身
```

## 对比成绩时要分开记的两件事

每个带项目路径的用例都在 frontmatter 的 `append_system_prompt` 里有一句**评测环境说明**（项目目录在沙盒里不存在，不必去读）。它属于评测环境，不是工具说明的一部分，也不提该用哪个工具。重跑对比时，要把「环境说明 / mock 修正带来的变化」和「工具说明、技能文字改动带来的变化」分开记，不要把两者算在同一次差异里（例如 toolroute 分支上对数据出图、改进建议、多图排版三处说明的修复，要和这里的 mock 修正分开看）。

## 工具说明改了之后：重生成 `_tools.json`

`mocks/tavotto/_tools.json` 必须与真实 `server._tools()`（全部条件开关打开、内嵌画布关）一致，否则评测量的是一份过期的说明。改了任何工具的说明 / schema，或新增 / 改名工具：

```sh
python scripts/eval/plugin_tools/regen_tools.py   # 写回 _tools.json
```

然后给新增的工具补一份 `mocks/tavotto/<工具名>.md`（回包形状抄 `codex-plugin/mcp/tavotto_mcp/bridge.py` 的真实返回，必要时给下一个工具要用的值），需要的话补用例。漏了重生成或漏了 mock，`tests/test_plugin_evals.py` 会变红。脚本需要能 `import tavotto`（仓库 venv，或 `PYTHONPATH=src`）。

## 约定

- 项目路径一律用假的 `/Users/demo/paper`；mock 与用例里不放本机路径、用户名、密钥。
- 改判分条件、阈值、提示词措辞，等于改「尺子」，先问维护者。
- 细则：`docs/rules/plugin/plugin-and-marketplace.md` 文末「工具评测集」一节。

## 已知局限

- 评测集随仓库、不随插件包分发；目前每次跑都要先建那个本机符号链接。符号链接指向的评测目录能否被 `claude plugin eval` 识别，我只验证了命令不报错，没有真跑确认；第一次真跑前先用 `--runs 1 --case` 选一个用例试。
- `tavotto_fix` 的 mock 只有 start 形状的固定回包，没有多步流程（需要 `type: agent` 的 mock，会额外调用模型，要维护者批准后再做）。
- 参考图复刻（c13）的 attach mock 回包写死 `edition.licensed: true`（按高级版口径），免费版口径没有单独的用例。
