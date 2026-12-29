# 发布链：两段链、插件版本清单、更新清单与遥测部署顺序

> 原文出自 `.github/AGENTS.md`「发布链」（2026-09-18 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`.github/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`.github/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_release_workflow_contract.py`、`tests/test_update_chain_gates.py`
> `.github/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：第一段不等 lab；`trust2` 不信任载荷、publish 只能压成 false、读一次 `lab/release` status；插件清单由 `build` 生成、不进 `desktop-tauri.yml`；先发代理再发客户端

<!-- agents-route
sheet: .github/AGENTS.md
order: 140
改到: `release.yml` / `release-publish.yml`、`codex-plugin.json`、`latest.json`、遥测代理部署
主题: 发布链 → `release-chain.md`
必守要点: 第一段不等 lab；`trust2` 不信任载荷、publish 只能压成 false；插件清单由 `build` 生成；先发代理再发客户端
-->

- **两段链（F.2，2026-09-16 起）**：实验室 runner 注册在私有仓库 `Tavotto/ci-infra`，
  公开仓库不能等私有仓库（本仓库禁止轮询：lab 的排队时间没有上界），所以发布链在 lab
  门禁处切成两段。**第一段 `release.yml`**（tag push / workflow_dispatch）：`trust`（精确
  SHA / origin/main 祖先或 tag / release:blocker 签字，一字未动）→ `build` / `desktop` →
  `dispatch_lab`（hosted，`needs: [build, desktop, trust]`，形状与 `lab-ci.yml::dispatch` 同：
  `TAVOTTO_CI_INFRA_TOKEN` 为空 `::error::` + exit 1；`-f mode=release -f sha=<trust 的 SHA>
  -f use_prebuilt_dist=true -f source_run_id=<本 run> -f publish=<trust 算出的>
  -f ack_open_blockers=<原样> -f pypi_target=<trust 折算的>`），**到此结束、不等结果**——第一段 run 的 success 只表示
  「产物造出来了、lab 派出去了」。ci-infra 的 `report` 给 SHA 打 commit status `lab/release`，
  **release 且绿**时再 `gh workflow run release-publish.yml -R Tavotto/Tavotto`。
  **第二段 `release-publish.yml`**（只有 `workflow_dispatch`，inputs `sha` / `source_run_id` /
  `lab_run_id` / `publish` / `ack_open_blockers` / `pypi_target` 全 string）：`trust2` **不信任载荷**——重跑
  `trust` 同一段 ancestry + tag 判断（照抄）、对**此刻** open 的 release:blocker 用第一段的
  ack 再跑一次 `release_blockers.py`（第二段不新增签字入口）、publish **按同一规则重算**（有
  `v<源码版本>` tag 指向该 SHA → true；载荷的 publish 只能把 true 压成 false）、读**一次**
  `lab/release` status（`gh api …/commits/<sha>/status`，要求 state == success 且 target_url
  指向 `lab_run_id` 那个 ci-infra run）；然后 `validate_artifacts`（download-artifact 带
  `run-id: inputs.source_run_id` 从第一段 run 取全部产物，job 加 `actions: read`）→
  `github_release` / `n1_update_windows` / `pypi` / `plugin_stable`——从 release.yml **逐字搬来**，
  只把 `needs.trust.*` 改成 `needs.trust2.*`。**失败形状**：lab 红 → `lab/release` = failure、
  第二段从未开始；读结论看两处（status + 第二段有没有该 SHA 的 run），
  `docs/ci/release-qualification.md`「发行链上的 gate」。**pypi_target**：从前 `pypi` job 那条 `if`
  的两支（tag 触发看 `vars.PYPI_PUBLISH_ENABLED` / dispatch 看 `inputs.pypi`）到不了第二段，由
  第一段 `trust` 折成一个值随两跳载荷传过去（ci-infra 接口 +1），`trust2` 只收窄（闭集、publish
  不是 true → none），第二段不再读那个仓库变量。合同：`tests/test_release_workflow_contract.py`（`_REUSABLE_CALLERS` 空集、
  `_DISPATCHERS` 两个、发布判据主语扩到第二段、七条两段链专属用例，变异 49 + 15 条打红）、
  `test_merge_queue_workflows.py::TestRunnerTrustZones`（`uses` reusable 的 workflow 集合 == ∅、
  派发的 == {lab-ci, release}）、`test_update_chain_gates.py`（pattern 点名的 universe 学会跨 run）。
- **`trust2` 核产物来源（2026-12-20）**：`scripts/ci/release_source.py` 按 GitHub 上的事实核
  `source_run_id`——本仓库 `release.yml` 的一次成功 run（tag push 且 SHA 一致，或 main 上的派发），
  且 `lab/release` 描述末尾的 `source_run=<id>`（ci-infra 写）就是它。描述里没写时暂时只警告，
  等带着它的第一次演练跑通后改成必须有。看护 `tests/test_release_source.py`。
- **直接用演练产物发布（2026-12-20，开关默认关）**：`trust` 用 `scripts/ci/release_reuse.py` 核对演练
  （run id：正式 tag 写在附注 `rehearsal-run: <id>`，手动派发填 `reuse_run`）。核对通过且仓库变量
  `RELEASE_REUSE_ENABLED=true` 时跳过构建与 Lab，由 `promote` 派发第二段；其余一律走完整路径。开关没开时，
  只有 `publish=false` 的手动派发能走这条路，用来先真跑一遍。第二段的重验一条不少。看护
  `tests/test_release_reuse.py`。
- **测试版通道（ADR 0234，第 3 期 2026-12-25）**：`release.yml` 手动派发可选 `channel=beta`（默认 `stable`；tag 触发恒 `stable`，
  不看输入）。`trust` 遇到 beta 与 `publish` / `pypi` / `reuse_run` 的任何组合当场拒绝（不悄悄改写输入），不核对同版本号的正式 tag
  （它不建 tag），版本号写成 `X.Y.Z-beta.<运行序号>`。`build` 跳过，`dispatch_lab` 靠 needs 跟着跳过，所以 `lab/release` 永远只是
  正式版产物的结论；`updater-manifest`（正式版用户的清单）跳过，测试版的清单由 `beta_assemble` 合成，三个平台缺一个就红。
  **发布是另一条手动工作流 `beta-publish.yml`**（唯一有写权限的一环）：核那次运行是 main 上成功的测试版构建、每个文件有它的来源证明，
  再由 `scripts/ci/beta_release.py publish` 更新固定预发布 `desktop-beta`。顺序不能换：带版本号的包先上，`latest.json` 最后换，然后删旧包；
  不比线上新的版本不发；一律 `--latest=false`。更新包名必须带版本（`UPDATER_STEM`），否则新包一上传，旧清单指着的包就变了。
  看护 `tests/test_beta_release.py`。
  **差异包（ADR 0258）**：正式版恒做，测试版派发时勾 `delta` 才做。它同时打开壳里的编译时开关。正式版只对 1.1.1 之后的旧版生成
  （`release_deltas.STABLE_AFTER`），清单的 `deltas` 由 `make_updater_manifest.collect_deltas` 核过签名才写。小安装程序由 `scripts/ci/release_deltas.py swap-installer` 编译，必须在签名会话清理之前签好；差异包由同一脚本的
  `build` 在更新包签完之后生成。取不到旧包只记 warning，那一版用户走整包；生成了却还原不一致必须红。差异包属于**新**的那一版，
  随它一起清理。看护 `tests/test_release_deltas.py`。
  `desktop-tauri.yml` 里产物路径一律用 `APP_NAME`（`brand.display_name(channel)`）、安装包文件名用 `FILE_STEM`，每一处
  tauri build / bundle 都带 `CHANNEL_CONFIG`；写死 `Tavotto.app` / `Tavotto.exe` 就红。看护 `tests/test_beta_channel.py`。
  两版并存由 `nightly.yml::beta-coexist` 每晚真装真卸验一遍（测试版用真实形状的版本号；判据 `scripts/winlab/coexist-check.ps1`，
  看护 `tests/test_winlab_coexist.py`）。
- **发版期间 main 不冻结（维护者 2026-12-16）**：`trust` / `trust2` 只要求发布 SHA 可达 origin/main、
  待发片段闸只读该 SHA 的树，所以截止点 = 发版 PR 的合并提交，演练、资格验证、正式 tag 都用它；
  发版 PR 合入后 main 立即照常合并，之后的片段归下一版。只挑修复的发版分支要改 main 可达性判据，
  另立 ADR。流程全文在 `docs/RELEASING.md`「发版期间 main 不冻结」。
- release.yml 的插件版本清单（`codex-plugin.json`）由 `build` job 生成（不再在没有 Node 的
  `validate_artifacts`——现在在第二段——里从源码目录打包），**不能挪进 desktop-tauri.yml 的 updater-manifest**
  （那个 job 没配 minisign 私钥就整个跳过，插件更新通道会悄悄停而且全绿）。
- 桌面更新清单 `latest.json` 由 `scripts/make_updater_manifest.py` 在三条
  matrix 腿（macOS Apple Silicon / macOS Intel / Windows，ADR 0076）都跑完后合成，
  `--require` 三个平台缺一不可；两个 macOS 更新包按精确名区分，名字取自
  `brand.PRODUCT_NAME`（workflow 里经 `APP_NAME`）。macOS 更新包必须在签名/公证之后重做
  （见 `src-tauri/AGENTS.md`）。Intel 腿不在合并队列里，每个版本的第一次执行是
  `release.yml` 的 `publish=false` 演练——打 tag 前必须先跑。
- **结构化更新日志（ADR 0232，1.0.4 起）**：`validate_artifacts` 跑 `scripts/build_release_notes.py release-assets`，把
  `docs/release-notes/<tag>.notes.json` 拷成 `out/notes.json`、生成 `out/notes-index.json`（截至本版有结构化日志的版本，新的在前），
  `github_release` 一起挂出；1.0.4 起缺 notes.json 当场红（`GENERATED_SINCE`，与 `docs_scope.py` 同源）。`desktop-tauri.yml`
  合成 latest.json 时，这一版有 notes.json 才加 `--notes-url`（顶层 `notes_url` 指向 Release 附件；Tauri updater 忽略，镜像原样照抄）。
  看护：`test_structured_notes_ride_along_with_the_release`、`tests/test_release_notes_build.py::TestReleaseAssets`。
- 遥测部署顺序：先发代理 → 验 PostHog 收得到 → 配采集器 → 再发客户端
  （反过来新事件被静默 400 而且全绿）。发行量采集器失败必须让 workflow 红。
- **不带版本号的安装包别名**（README「下载最新版」直链 `releases/latest/download/<固定名>`）：
  `release-publish.yml::github_release` 在挂载前，按产物清单的 role 把三份安装包 cp 成
  `Tavotto-macOS.dmg` / `Tavotto-macOS-Intel.dmg` / `Tavotto-Windows-Setup.exe`，放 `assets/alias/`，
  由 `files` 的 `assets/alias/*` 额外挂上。**带版本号的原件、清单、updater 资产不动**；别名**不进
  `dist/`、不进 `artifact-manifest.json`**，只把哈希行追加进 `SHA256SUMS.txt`。看护：
  `tests/test_release_workflow_contract.py` 里 `*unversioned_aliases*` 与 `*alias_step_copies*`。

- **MCP Registry（2026-11-12 起；自动发布 2026-12-06 起）**：仓库根 `server.json` 是 Registry 的清单（`io.github.Tavotto/tavotto`，
  PyPI 包 `tavotto` + 子命令 `mcp`，stdio）；README 顶上的 `<!-- mcp-name: … -->` 是 Registry 在 PyPI 项目描述里
  认领所有权的那一行。两处版本号随发版 PR 一起改（`test_source_hygiene` 的版本清单看着）。0.21.1 及更早的 wheel 不带
  `tavotto_mcp`（#1862），0.21.3 不补推。**发布在第二段 `release-publish.yml::mcp_registry`**：`needs: [trust2, pypi]`，
  只在 `publish == true` 且 `pypi_target == pypi` 且 pypi 成功时跑（testpypi / none / pypi 失败都跳过；没有任何 job needs 它，
  它红了不影响已完成的 PyPI / Release / plugin_stable，重跑即可，已在 Registry 上的版本会跳过 publish 只做回读与握手）。
  认证用 GitHub Actions OIDC（`mcp-publisher login github-oidc`）——交互式 `login github` 发不了组织命名空间
  `io.github.Tavotto/*`，OIDC 可以；权限只有 `id-token: write` + `contents: read`，环境 `mcp-registry`（不存在时首次运行自动建、
  无保护规则；要人工确认就在仓库 Settings → Environments 给它加 required reviewers）。`mcp-publisher` 固定
  `MCP_PUBLISHER_VERSION`，用官方 sigstore bundle + `cosign verify-blob` 校验（不 `curl | sh`、不取 latest；升级是有意的一次改动）。
  顺序：server.json 版本 == 本次版本 → 轮询 PyPI 出现该版本（上限 30 分钟）→ login + publish → 回读
  `versions/latest` 断言版本 == 本次版本 → 干净 venv `pip install tavotto==版本` 做 `tavotto mcp` stdio 握手
  （initialize + tools/list，工具数 > 0 且不只是降级 server 的 `tavotto_health`）。这是发布链里**唯一**允许的轮询
  （外部服务最终一致性、有上限；`test_no_sleep_polling_loops…` 只豁免这一个 job）。**手工兜底**：自动 job 起不来时，
  维护者仍可在 PyPI 发布成功后本人 `mcp-publisher login github --token <read:org 的 PAT>` → `publish`。
  看护：`tests/test_mcp_registry.py`。
- **Lab 独有的检查每晚在托管机上跑 + 72 小时新鲜度（issue #287，2026-12-20 改）**：常驻 Lab 机器停用，
  `lab-ci.yml` 只剩手动派发。`nightly.yml::lab-checks` 每晚跑普通 CI 没有的六项（slow / 操作序列 / 打包与
  N-1 升级 / golden / CompatBench 全量 / soak），六项全成功汇总 job `Lab checks` 才成功。`lab-freshness.yml`
  （cron + push main）跑 `scripts/check_lab_freshness.py`：main 上 72 小时内没有一次 `Lab checks` 成功就红
  （一次夜跑都没有也红），别的 job 不算。发行档不变。看护：`tests/test_lab_freshness.py`。
