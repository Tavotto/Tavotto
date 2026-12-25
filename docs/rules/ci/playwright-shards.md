# windows-exe-smoke 的 Playwright 分片（CI03c）

> 原文出自 `.github/AGENTS.md`「门禁纪律」（2026-09-18 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`.github/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`.github/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_merge_queue_workflows.py::TestPlaywrightShards`、`tests/test_playwright_shard_check.py`、`tests/test_feature_registry.py`
> `.github/AGENTS.md`「必守要点」压缩前原文（2026-10-23，与正文同等有效）：Windows 三片完整构建（chromium 内部原生 `--shard=1/2`、`2/2` + webkit/chromium-en 一片，`others` 用 `\|` 隔开）；POSIX 三片按 planned list 对拍 active 用例；必需步骤不加 `if:`；`others` == 其余各片的 projects；artifact 名带 shard；step 级 `timeout-minutes`

<!-- agents-route
sheet: .github/AGENTS.md
order: 60
改到: `windows-exe-smoke` matrix、`posix-e2e` 原生 `--shard`、`web/playwright.config.ts` 的 project 集
主题: Playwright 分片（CI03c）→ `playwright-shards.md`
必守要点: 各片 projects 并集 == 全集、POSIX 按 planned list 对拍；必需步骤不加 `if:`；artifact 名带 shard；step 级 `timeout-minutes`
-->

## 分片依据

2026-12-20，CI run 50607583665 的 Windows Chromium 第 3 片达到 45 分钟上限，POSIX 第 3、4 片达到 35 分钟上限。
工作表的 100 个用例在一个文件中，按用例数量分片会把耗时较长的原生副本重开集中到相邻两片。
这些用例随「保存为 Origin 工程副本」那一片合入，届时按图形主题分成 8 个 spec、共用一个辅助文件。每个样例仍有独立的项目、应用进程和浏览器上下文。
`test.describe.configure({ mode: 'parallel' })` 允许 Playwright 跨片分配这些样例。每台机器仍用 1 个 worker。

本次调整前后分别用源码版、设置 `TAVOTTO_EXE` 的打包版运行 `playwright test --list --reporter=json`。
按项目、测试名称及预期状态对照移动的样例，其他用例连同原 ID 一起对照。源码版均为 888 条，打包版均为 870 条。
这些数字用于说明本次调整。新增 spec 随 Playwright 自动收集，完整性以当前版本的清单为准。

2026-12-24，Windows Chromium 从五片改为七片。第 4 片近期成功时用 34–43 分钟，#3403 的合并组里用满 45 分钟，90 条用例全部通过仍判红。
用一次五片全绿的合并组（run 51413806807）的逐条耗时按文件重新分配估算：最长一片由约 34.5 分钟降到约 26 分钟；六片只降到约 30 分钟，八片不再明显缩短。

2026-12-25，POSIX 从七片改为九片。第 5 片正常要 26–31 分钟，#3531 的合并组里用满 35 分钟，已跑完的用例全部通过仍判红。
同一次全绿的合并组（run 51784845804）里七片用时为 16、21、26、12、30、19、21 分钟：总量不大，只是分得不匀。
按逐条耗时估算，九片时最长一片约 20–25 分钟；八片几乎不变。步骤上限不动。

| 环境 | 分片 | 步骤上限 | job 上限 |
| --- | --- | --- | --- |
| Windows 打包版 | 1–7 片各跑 `--project=chromium --shard=i/7`，第 8 片跑 webkit，第 9 片跑 chromium-en | 45 分钟 | 60 分钟 |
| POSIX 源码版 | 9 片各跑 `--project=chromium --project=chromium-en --shard=i/9` | 35 分钟 | 65 分钟 |

装依赖另有时限（见 `build-reuse-and-caches.md` 末条），不算在 Playwright 步骤里；POSIX 的任务时限因此是 65 分钟。

步骤上限早于 job 上限，给失败时的日志、trace 和 artifact 留出上传时间（#373）。
两条腿的 job id、必需步骤、Gate 的依赖和必需检查保持原样。每片的 artifact 名都带片号，任一片失败则该腿失败。

## Windows 打包版（CI03c）

- 矩阵 `include` 每行指定 `browsers`、`projects` 和 `others`。`others` 按矩阵顺序列出其他所有片的
  `projects`，用 `|` 分隔，值里不能有逗号。每片都完整构建、检查产物并执行三个冒烟场景，必需步骤不加 `if:`。
- `tests/test_merge_queue_workflows.py::TestPlaywrightShards` 对照 `web/playwright.config.ts` 核对项目、
  引擎与片号。新增 project 时同步矩阵。
- 每片运行前，`scripts/ci/playwright_shard_check.py` 用 Playwright 自己的 `--list`
  核对 (project, file:line:col, title) 集合。各片两两不交、并集等于全集，同一 project 的片号恰好覆盖 1..N。
  清单不全返回 1，无法读取返回 2。原始设计和反例见 `docs/implementation/ci-foundation/CI03C_PLAYWRIGHT_SHARDS.md`。

## POSIX 源码版（#768）

每片先列全量 Chromium 和 chromium-en，再按执行命令中的相同参数生成本片计划。
`feature_registry.py verify-run --expected-list` 逐条核对本片计划中的 active 用例和 project 的实际结果。
全量登记由 frontend 静态资格和下述全量计划共同核验。

## WebKit-only 注册用例防假绿（#1021 审核补强）

Chromium / chromium-en 的各 shard 真跑前，额外生成一次两者**未分片**的
`playwright test --list`，由 `feature_registry.py verify-run --all-planned-list`
检验每一条 active 注册引用至少被这两个 POSIX project 中的一项以
`expectedStatus=passed` 收集。只有 WebKit 拥有的用例不能只凭 frontend
“全浏览器有登记”就被错判为真实运行通过；须改变注册策略或在另一条腿补齐
运行期验证后才放行。任何缺少全量清单的分片调用都返回 rc=2，各 Runner
不得拿局部 JSON 假冒完整覆盖。
