# AI 扮演新用户试用（novice-walk）

用途：找出「第一次用的人会卡在哪里」。只给一个目标，不教操作，让模型看着真界面一步步做，记下困惑、没反应的点击和放弃的位置。

它是**观察，不是门禁**：模型会点错，所以单次失败不代表产品有问题，也不拦 PR、不拦发版。同一处连续几晚卡住、或机器记录里有「点了画面没有变化」，才开 issue。

## 怎么跑

```sh
uv run --no-project --with anthropic python scripts/novice_walk.py "/Applications/Tavotto beta.app" --out /tmp/novice              # 六个任务全跑
uv run --no-project --with anthropic python scripts/novice_walk.py <包> --tasks merge-runs,recolor-bars --max-steps 15 --out ...    # 只跑几个
uv run --no-project --with anthropic python scripts/novice_walk.py --source --python .venv/bin/python --out ...                     # 源码树（先 scripts/build_frontend.py）
```

需要 `node`（用 `web/node_modules` 里的 Playwright）和 `ANTHROPIC_API_KEY`（按 API 计费；脚本取到后立刻从环境里摘掉，不传给被测的软件）。产物：`report.md`（每个任务做没做成、卡点、机器记录）、`results.json`、`shots/<任务>/NN.png`。

## 口径

- **看到的和人一样**：一张 1440×900 截图，加上看得见的控件（编号、上面写的字、位置）。没有字的图标按钮只叫「图标按钮」，不透露读屏名；想知道是什么要先把鼠标停上去。
- **任务话里不许出现按钮名、快捷键、界面词**。加任务时按这一条自查，否则等于把路告诉它了。
- **做没做成由另一次独立判定给出**，看第一张、最后一张图和操作记录，不采信扮演者自己说的「做完了」。
- **每个任务一份全新的隔离环境**（`beta_walkthrough.py` 的 `Backend`：临时 HOME / 配置 / 数据目录，遥测、期刊同步、诊断上传、联系作者全关），不碰真实用户的任何目录。
- **数据全部仿造**（`tests/fixtures/ugly_real/`），发给模型的只有这些画面。产品里不连任何 AI。
- 缺省跳过新手引导；`--first-run` 从第一次打开开始。
- 不设 token 上限（维护者 2026-12-11）；每个任务最多 `--max-steps` 步，报告里写明用量与约合多少美元。

## 与交付前走查的分工

[`beta-walkthrough.md`](beta-walkthrough.md) 是固定步骤、机器判定、必须全过才交包；这里没有固定步骤，看的是人会不会迷路。前者能说「坏了」，后者只能说「这里可能难懂」。
