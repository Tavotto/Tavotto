# .github/ — CI、发布与验证链规则（速查表）

仓库级路由与不变量在根 `AGENTS.md`；引擎与后端在 `src/tavotto/AGENTS.md`，前端在
`web/AGENTS.md`。本层规则的**全文按主题**在 `docs/rules/ci/`：先在下表按改动路径找到
主题，读那一份细则（各 1–6 KB）与它点名的合同用例，再动手。看护用例在细则头部。下表是生成的：改细则头部的 `agents-route` 块，再
`python scripts/dev/gen_agents_sheets.py --write`，别手改；这里不放第二份全文。

## 本层不可破坏

- **CI 按发生时机分工**：PR = 快速反馈；merge_group = 完整合并资格的唯一常规执行点；
  `full-ci` 标签 = 在 PR 自己的 SHA 上提前跑全套（macOS 后端各片除外）；push main = 落地审计 + 缓存种子
  （非门禁）。覆盖面一条不减，改的只是时机（只起渲染进程的后端测试在 macOS 上改到合入后跑：`pytest-shards.md`）。required checks 只有三个稳定 Gate，判定
  收敛在 `scripts/ci/aggregate_gate.py`；merge_group 与 full-ci 永远不许 deferred。
  **PR 级 workflow 只对 base 是 main 的 PR 触发**（四个都是 `pull_request.branches: [main]`）：
  叠栈 PR 靠 Codex 评审 + 本地验证；下层合入后**先 retarget（GitHub 自动）、后 rebase push**，
  那次 push 才出结论——改 base 本身是 `edited`，不起 run。
- **四条 workflow 顶层 `TAVOTTO_NO_TELEMETRY=1`**：CI 绝不产生真实的产品事件。
- **新增的核心不变式测试提交前必须手工反证一次**（拿掉修复确认它红），结论写进 PR；
  判「最近跑过没有」要数**有结论的 run**——空转的门禁比没有门禁更坏。
- **「在 Gate 的闭集里」≠「在 PR 上会跑」**：把 fast 档 job 改成重型条件，Gate 依旧绿而
  它守的东西合并前一次都不验；`test_every_fast_lane_job_actually_runs_on_a_plain_pull_request` 看住。
- **job id 不变、显示名可变**：矩阵化 / 分片只改显示名，`needs:` / `--required` / required
  contexts 读的都是 id，仓库设置不用重登记。
- **缓存是枚举、产物不跨 job 抽取**：`actions/cache` 只有 CPython / 批准字体的下载归档，恢复后重核 SHA；pnpm store 按锁文件，
  rust-cache 一条腿一把 `shared-key`；venv / site-packages / 测试结果 / Playwright 浏览器一律不缓存。
- **runner 信任区**：监听 PR / merge_group / review / issue_comment 等不可信载荷事件的 workflow 只许 hosted runner；`tavotto-lab`
  只在 `_lab-qualification.yml`；未部署的池不进 `.github/actionlint.yaml`。
- **发布链切两段**：`release.yml` 造产物、派 lab、不等结果；`release-publish.yml` 只有
  `workflow_dispatch`，`trust2` 不信任载荷、按同一规则重算 publish。
- **pwsh 步骤最后一条原生命令故意非零退出时，脚本必须显式 `exit 0` 结尾**。
- 每个「只在别人电脑上发生」的 bug 先变成 `tests/test_windows_regressions.py` 的用例再谈修。

## 按改动路径找细则

<!-- BEGIN GENERATED: agents-routes -->
| 改到 | 主题（细则在 `docs/rules/ci/`） | 必守要点 |
| --- | --- | --- |
| `.github/workflows/ci.yml` 的事件 / `needs` / Gate 闭集、`scripts/ci/aggregate_gate.py` | CI 分层 → `ci-lanes.md` | 时机分工与覆盖面不变；三个稳定 Gate；`cancel-in-progress` 只对 PR 开；监听 `pull_request` 的 workflow 都带 `branches: [main]` |
| `ci.yml` 那 15 个重型 / 快线 job 的任何一行、`post-merge-*.yml`、`scripts/ci/post_merge_*` | 合入后全套检查 → `post-merge-suite.md` | 改 ci.yml 后跑 `post_merge_suite.py --write`；缺格不算绿也不算红；只发信号不撤回 |
| 任何新门禁 / 豁免表 / 「最近跑过没有」的判据 | 门禁纪律 → `gate-discipline.md` | 手工反证一次写进 PR；豁免要写得出理由、区分「豁免」与「使能」；数有结论的 run；别人电脑上的 bug 先写用例 |
| `.github/judge-paths.json` 里的任一路径（workflow、`scripts/ci/`、Gate 看护用例、Guardian 夹具、根 `AGENTS.md`……） | 判据路径 → `judge-guard.md` | 不自动入队、先报维护者；新门禁 / 看护用例 / 豁免表同 PR 登记进名单；observe 不判红 |
| `docs/features/registry.json`、`web/e2e/features.spec.ts`、任何带 `@feature:` 标签或被登记的 e2e、`scripts/ci/feature_registry.py`、`web/scripts/e2e-skip-scan.mjs` | 功能登记表（ADR 0097）→ `feature-registry.md` | 每个 active 功能至少一条真浏览器 e2e、不许带 skip / fixme / fail；下线改 `removed` + `feature:removal` 标签、不许删条目 |
| `python-lint` job、`pyproject.toml` 的 `[tool.ruff]` | Ruff 这一格 → `ruff-lint-lane.md` | 规则与豁免只在 `pyproject.toml`，CI 不 `--fix`；check 与 format 两个独立结论；新增 sys.path 源码根要回来审 `src` |
| `backend-fast` / `backend-platforms` 的 `--shard`、`_lab-qualification.yml` 的常规套件、`tests/support/shard.py`、`shard_weights*.json` | pytest 分片（CI03a）→ `pytest-shards.md` | 选项必须 `=` 形式；进程内自验并集 == 全集；不带 `--shard` 是 no-op；权重表只影响平衡不影响覆盖；不加 `-n auto` |
| `windows-exe-smoke` matrix、`posix-e2e` 原生 `--shard`、`web/playwright.config.ts` 的 project 集 | Playwright 分片（CI03c）→ `playwright-shards.md` | 各片 projects 并集 == 全集、POSIX 按 planned list 对拍；必需步骤不加 `if:`；artifact 名带 shard；step 级 `timeout-minutes` |
| 任何装本项目 / 打 wheel / PyInstaller 的 job 的「批准字体」步、`package` 与两条 app smoke 腿的「退役扫描」步、`scripts/ci/retirement_scan.py` | PDF 后端边界（后端侧细则）→ `../docs/rules/backend/pdf-backend-boundary.md` | 装项目的腿先 `fetch_fonts.py`；产物出来后扫原生库名单 + METADATA + 字体；没有 `pip install` 再点名 pymupdf |
| `package` job 的冒烟步骤、`scripts/ci/package_smoke.py` | package 冒烟隔离（CI03b）→ `package-smoke-isolation.md` | venv / workdir 在 `runner.temp`；端口向系统租、就绪 = 版本端点 + 本实例凭据；`/tmp/smoke` + `sleep 8` + curl 不许回来 |
| 任何 `actions/cache` / setup-node / rust-cache、`cache-seed` job、artifact 传递、`scripts/ci/ci_baseline.py` | 构建复用与缓存（CI02）→ `build-reuse-and-caches.md` | 缓存是枚举（多一条就红）；字体仅归档、命中不跳校验；apt 只缓存 .deb；跨 job 数据边按 content_digest 核 |
| `runs-on`、workflow 事件、`.github/actionlint.yaml`、可复用 workflow | runner 信任区（CI04）→ `runner-trust-zones.md` | PR / merge_group / review / issue_comment 只许 hosted；审查和评论事件只由只读的 `review-budget.yml` 消费；事件闭集 |
| 任何 `shell: pwsh` 步骤 | pwsh 退出码 → `pwsh-exit-codes.md` | 最后一条原生命令故意非零时显式 `exit 0`；失败路径全是 `throw` |
| `tests/compat/`、`tests/test_equivalence_matrix.py`、`tests/test_invariants_engine.py`、`scripts/smoke_app.py`、`nightly.yml`、`scripts/bench_render.py`、`tests/desktop_windows/` | 验证链（按层）→ `verification-chain.md` | CompatBench 与 acceptance 不合并；未声明失败一律 `product_bug`；等价性与不变式不互相替代；冒烟带 `--expect-*` |
| `scripts/ci/agent_verify.py` 的 `SCENARIOS`、新增给开发 Agent 调用的验证场景 | Agent 统一验证入口（ADR 0131）→ `agent-verification.md` | 只认登记场景、argv 只调已有验证器；写 `claim` / `unverified`；非 passed 永不聚合成 passed；不进 CI、不改基线 |
| `scripts/winlab/` | Windows Lab 常驻真机 → `windows-lab.md` | 只跑维护者代码、不注册 runner；ForceCommand 只放行登记任务；构建只直连、代理无 direct 出站；凭据不进仓库 |
| `scripts/evidencebox/` | 证据机（ADR 0166）→ `evidence-box.md` | 不是 runner、无凭据；只跑 origin/main；执行容器断网、非 root、根只读、即删；信任级同 hosted |
| `release.yml` / `release-publish.yml`、`codex-plugin.json`、`latest.json`、遥测代理部署 | 发布链 → `release-chain.md` | 第一段不等 lab；`trust2` 不信任载荷、publish 只能压成 false；插件清单由 `build` 生成；先发代理再发客户端 |
| `desktop-shell` job、`src-tauri` 的 cargo 三件、fast 档 job 的 `if:` | desktop-shell 与 Gate 闭集 → `desktop-shell-lane.md` | 三条腿（ubuntu + macos + windows）都跑 fmt / clippy / test；`bundle.resources` 空目录就够；改 fast 档条件先看闭集用例 |
| `frontend` / `plugin-candidate` job、`scripts/plugin_stage.py`、`scripts/plugin_publish.py`、`plugin-stable.yml` | Codex 插件候选（ADR 0043）→ `codex-plugin-candidate.md` | 候选只验证不发布；有产物时 `test_plugin_candidate.py` 不许 skip；`plugin_stable` 投影同一份 zip；发行分支不触发源码 CI |
<!-- END GENERATED: agents-routes -->
