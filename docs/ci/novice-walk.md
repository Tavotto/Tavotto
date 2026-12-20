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

## 机器计数与「连续两晚变差」（ADR 0239 P0）

每个任务除了模型的判定，还记一组**机器计数**（`results.json` 的 `metrics`、报告里「机器计数」一行），只来自浏览器看到的接口与 `data-*`，**不发给模型**：

- 首图耗时（任务开始到第一次渲染成功，含模型思考）与**点运行到出图**（第一次渲染成功之前最后一次认领准备动作到出图；中间被问、被拦时模型的思考都在那之前，不算进来）；
- 准备会话账本里的**脚本执行次数**、其中原样运行几次、执行语义换了几次，以及被拦下的闭集码；
- 先后出现过的对话框标题、准备动作次数、渲染成功 / 失败次数。「出图」认三条路：脚本图重画 `POST /api/engine/render`、「添加所选图」跑完后取运行时图 `GET /api/runtime/preview`、数据出图的候选缩略图 `GET /api/ai/data-figure/thumbnail/…`（不含 `/facts`）；走了哪几条记在 `figure_via`。

**报警只看机器计数**：执行次数或回退次数变多、点运行到出图慢一倍以上且多 10 秒，**连续两晚**都比前一晚差，报告顶部出一行 `⚠ 连续两晚变差 …`，企业微信摘要带上它。模型的点击数会被它自己点错放大，不作数。

失败路径任务（`missing-package`、`data-elsewhere`、`write-then-read`）的样例只在本任务里放进项目（`TASK_FILES`），不进共享样例包，其余任务与走查数到的脚本数不变。口径限制写在报告里：

- 夜跑是**浏览器模式**，安全运行被拦后不会像桌面窗口那样静默改用原样运行（ADR 0127：`not_desktop_initiated`），所以 `write-then-read` 量到的是浏览器路径；
- 修 R 与 AI 修复两条路不在夜跑里（产品不连 AI）；
- 三个失败路径任务约每晚多 1–1.5 美元。

## 与交付前走查的分工

[`beta-walkthrough.md`](beta-walkthrough.md) 是固定步骤、机器判定、必须全过才交包；这里没有固定步骤，看的是人会不会迷路。前者能说「坏了」，后者只能说「这里可能难懂」。

## 证据留存、问题聚合与独立监督（影子，质量体系第一期）

只加观察，**不改上面任何判定**；新判据都是影子运行，转正式要维护者拍板。

- **导出留存**：任务期间新写进项目、路径带 `export` 目录的文件（`edit-and-export` 的 PDF / PNG / 报告）在隔离环境删除前复制到运行目录 `exports/<任务>/`，并在 `results.json` 该任务行记 `artifacts`（`name` / `size` / `path`；空列表也写，表示这一晚是带留存的格式，旧报告没有这个键）。
- **`scripts/qa/collect.py`**：读若干运行目录的 `results.json`，按「引用的界面原文（主锚点）/ 机器错误类型」聚成问题，写 `issues.json` + `digest.md`。分流：机器确认的错误首次出现即 `repro`；只有模型看到的卡点在最近 5 个有效运行日出现 ≥3 天才 `escalate`；跨任务同一处算一项；「模型自己点错」单列、不升级；没跑起来的任务是 `infra`。**不开 issue、不发通知**。指纹的取法与局限写在脚本头注释里。
- **`scripts/qa/health.py novice <根目录>`**：独立于夜跑检查它有没有「失明」——最近一次有效报告是否超过「周期 + 宽限」、任务数是否不足、部分任务没跑起来（`novice_walk.py` 只有全部失败才非零退出，所以必须看逐任务结果）、截图与导出证据是否缺失。输出 `ok / degraded / blind / unknown`（退出码 0 / 1 / 2 / 3）与一句人话；`--json` 给机器读。
