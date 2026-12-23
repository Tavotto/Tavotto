# 构建产物不跨 job 抽取、缓存枚举与 push main 上的缓存种子（CI02）

> 原文出自 `.github/AGENTS.md`「门禁纪律」（2026-09-18 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`.github/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`.github/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_merge_queue_workflows.py::TestBuildReuseAndCaches` / `::TestCacheSeed` / `::TestLandingAudit`、`tests/test_ci_baseline.py`
> `.github/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：缓存是枚举（多一条就红）；字体仅归档、精确键、命中不跳校验；Tauri apt 只缓存 .deb；唯一数据边 `frontend → plugin-candidate` 按 content_digest 核；rust-cache 一条腿一把 `shared-key`；`cache-seed` 不是门禁、`full-ci` PR 上是首验

<!-- agents-route
sheet: .github/AGENTS.md
order: 90
改到: 任何 `actions/cache` / setup-node / rust-cache、`cache-seed` job、artifact 传递、`scripts/ci/ci_baseline.py`
主题: 构建复用与缓存（CI02）→ `build-reuse-and-caches.md`
必守要点: 缓存是枚举（多一条就红）；字体仅归档、命中不跳校验；apt 只缓存 .deb；跨 job 数据边按 content_digest 核
-->

- **构建产物不跨 job 抽取、缓存按下载 / 编译分类（CI02，2026-09-16；字体归档补充见下）**：九种 recipe（web 应用 / MCP 画布 / 插件候选 / playground /
  wheel / workerd / 内置 runtime / PyInstaller / .app）逐行量过——0 行值得新抽取，唯一的数据边仍是 `frontend → plugin-candidate`
  （消费者用 **checkout 的 HEAD** + **清单里的 content_digest** 核，不信 artifact 的名字）。ci.yml 里的缓存是**枚举**：
  `actions/cache` 的 CPython 归档保持三处（两处消费者 + `cache-seed` 的种子步，key 含 `runner.os` / `runner.arch` / 锁 hash，恢复在
  `build_worker_runtime.py` 之前）、setup-node 的 pnpm store 按 `web/pnpm-lock.yaml`、rust-cache 各自点名 `workspaces` **并带一个
  以 (workspace, profile) 命名的 `shared-key`**（`workerd` / `desktop-shell` / `workerd-release`，见下一段）；venv / site-packages /
  用户目录 / 测试结果 / **Playwright 浏览器目录**一律不缓存（`tests/test_merge_queue_workflows.py::TestBuildReuseAndCaches`，
  多一条 `actions/cache` 就红——先回文档改数字）。两条派工时的前提被日志推翻，改之前先读：Windows 腿「装浏览器」的 245s 里
  **203–226s 是 `--with-deps` 装 Media Foundation**，浏览器下载只 17–27s——所以 `windows-exe-smoke` 两片的
  `pnpm exec playwright install ${{ matrix.browsers }}` **不带 `--with-deps`**（实验，由 CI02 那个 PR 的 full-ci run 判，红则一行加回；
  `posix-e2e` 的系统依赖是 apt 真依赖，保留（2026-12-22 起单独成步，见下面最后一条）；两条整条浏览器安装命令都被合同钉着）。TypeScript 的类型检查只在
  `frontend` 的 `pnpm build`（第一条命令 `tsc -b`）里，`web/tsconfig.json` 的 references **集合**（app / node / e2e）就是它的
  覆盖面——少一份没有红灯，只是那一类错误从此没有执行位置。数字、反证与下一步：
  `docs/implementation/ci-foundation/CI02_BUILD_REUSE.md`。
- **push main 上的缓存种子（CI02 §4.1 (a)，2026-09-16 用户拍板）**：GitHub 缓存的作用域是「当前 ref + 默认分支」，合并组候选 ref
  （`gh-readonly-queue/main/pr-N-<sha>`）与 PR 首跑都读不到别人的缓存，而 push main 上原先没有任何产缓存的 job——合并资格这条唯一的
  常规执行点上三类缓存 **0% 命中**（合并组 run `35015416419` 的 12 个 job 没有一行 `Cache restored`），**每个候选各 save ≈ 1.8 GB**
  死重（已合入候选的 ref 没了、条目还挂着、没人清），仓库 10 GB 配额被顶穿后按最近访问淘汰，先走的是小而常用的 cpython / pnpm。
  所以 CI01「push main 只跑落地审计、不重复打包」的合同改成「落地审计 **+ 缓存种子**」：`cache-seed` 五条腿，每条 = 一个
  (os, rust-cache `shared-key`)——ubuntu·`workerd`、ubuntu·`desktop-shell`、macos·`desktop-shell`、macos·`workerd-release`、
  windows·`workerd-release`——各做「restore → 让消费者的准备步骤**真跑一次** → save」：pnpm store 每个 os 一次（`pnpm install
  --frozen-lockfile`）、CPython 归档挂在 `workerd-release` 两条腿（`build_worker_runtime.py --clean` 整跑，脚本没有「只下载」开关且
  产品脚本不动）、rust-cache 跑消费者那一组 cargo 命令（dev = `clippy --all-targets` + `test`；release = `build --release`）。
  **它不是门禁**：不在任何 Gate 的 needs / --required 里，红了不影响合并，也不加 `continue-on-error`（红着可见）。事件条件
  `push || (pull_request && full-ci)`：push main 是种子；带 `full-ci` 的 PR 上跑的是**首验**（PR 作用域的缓存 main 读不到），让五条腿
  的每一步先在 PR 自己的 run 上执行过，而不是第一次执行就落在合入 main 那一刻；merge_group 上不跑。
  **key 对齐是成败所在**：pnpm / CPython 的 key 只含 os / arch / 锁 hash，种子与消费者写逐字相同的 with 块即可；rust-cache 的
  自动键含 **job id**，所以四处消费者都加了 `shared-key`（代替 job id 那一段；os / arch / rustc / `CARGO*` `RUST*` 环境变量 /
  Cargo.toml + Cargo.lock 仍由 action 并入），同一把键只对应**一种** cargo profile（dev 与 release 的 target/ 不是一份，
  所以 `workerd` ≠ `workerd-release`），`desktop-shell` 原先冗余的 `key: ${{ matrix.os }}` 一并收掉。一条腿一把键而不是一个 os
  一条腿：rust-cache 的 Post 步会把整机共用的 `~/.cargo/registry` 修剪到自己 workspace 的依赖集再 save，同一个 job 里两个实例会
  互相修剪，先声明的那份缓存里没有自己的 `.crate`。合同 `tests/test_merge_queue_workflows.py::TestCacheSeed` 六条 +
  `TestLandingAudit`（push 上的 job 集合 == {landing audit, cache-seed}）+ `TestBuildReuseAndCaches` 的三张枚举。**验法**：合入后
  第一次 push main 才有种子，之前入队的候选仍冷；看**下一个** merge_group run 的 `workerd` / `desktop-shell` / `windows-exe-smoke` /
  `macos-app-smoke` 日志有没有 `Restored from cache key "v0-rust-…" full match: true`（rust-cache）、`Cache restored from key:
  cpython-…`（actions/cache）、`Cache restored from key: node-cache-…`（setup-node）——不能看 PR 的第二次 run，那本来就暖。
  数字、变异反证与已知边界：`docs/implementation/ci-foundation/CI02_BUILD_REUSE.md` §4.1。

- **批准字体只缓存下载归档（2026-10-02）**：原先按「约 12 MiB、不值得扩大枚举」每腿重下；
  #782、精确 main nightly、#784 在测试前反复遇到官方 Liberation 归档 GET 504 后，重新裁定这项可靠性成本。
  CI 只新增 **11 个** `actions/cache` step（10 个原字体消费者 + `cache-seed`），nightly 的 `windows-install`
  新增 1 个。`Native ggplot2`、`Foundation U06 rendercore`、`Private Python targets` 和性能验证也复用同一归档键与校验步骤。
  路径严格为 `build/fonts-cache/*.tar.gz`：当前唯一归档 2,385,008 bytes；`.part`、解包后的
  字体 / 许可证、可执行代码、构建产物一概不缓存，Noto 原始文件仍按原来源每次下载。ADR 0060、URL、
  allowlist、许可证、下载器、重试 / 超时与 safe extraction 均不改；这仍是 CI02 第一类「下载 bytes」。
  key = `approved-font-archives-v1-` + `runner.os` + `hashFiles(fonts_allowlist.json, fetch_fonts.py)`，
  无 `restore-keys`、无跨 OS 归档开关；字体字节与架构无关，OS 用于 action 压缩格式的兼容。
  **缓存不是信任来源**：每次无条件执行原 `fetch_fonts.py` + `--check`；读取归档先重算批准 SHA，
  坏 / 旧 / 半截归档从同一官方 URL 重取，网络返回 hash 不符当场失败不重试；
  传输失败重试合计约 1 分钟（2026-12-12，#2777：托管 runner 短时解析不了域名，原来约 6 秒撑不过去）；提取后逐张字体与许可证再核
  各自的 hash，cache-hit 永不作为绕过依据。仓库里仍零字体二进制、每 job 独立重建包内字体树。
  `cache-seed` 既有五腿中以 `fonts` 字段选择三个 OS 各一腿，真跑同一套 fetch/check；沿用原 push main /
  full-ci PR 条件与非门禁身份，不加 job / needs / 权限。消费者可读默认分支种子，PR ref 的缓存不进入 main。
  同时冷启动的 hosted job 各有下载目录，action 负责不可变缓存的保存竞争；不引入共享可写 `.part`。
  远端缓存不可原地覆盖：坏的 exact-hit 会在本 job 安全重取，但后续 job 仍会再次遇到该条目；
  需维护者删除坏条目或改变键才能修复远端。这里不增加自动删除缓存或写权限。
  基线采集器把归档恢复记为 setup、fetch/check 种子记为 install、Post 保存记为 post；
  新步骤必须登记，不允许落进 other（`tests/test_ci_baseline.py`）。
  合同：`TestApprovedFontArchiveCaches`、原缓存枚举与 `tests/test_fetch_fonts_cache.py`；
  首验看 full-ci 三 OS 的 restore/save，再看后续同 ref run 的 hit；默认分支复用只能在合入后的种子 / 消费者上验。
  变异反证与来源记录见 `docs/implementation/ci-foundation/CI02_BUILD_REUSE.md` §4.2。

- **Tauri 的 Linux 系统依赖只缓存 .deb（2026-10-24）**：`desktop-shell` 与 `cache-seed` 的 src-tauri 腿原先各跑一句
  `apt-get update && apt-get install`，实测 10-20 以来 57 次：中位 0.6 分钟，约 12% 慢到 7–16 分钟（azure 镜像慢，
  单个 25 MB 的 libwebkit2gtk 卡 9 分钟），约 7% 吃满 job 的 20 分钟被取消、快速检查聚合门判红。仍属第一类「下载 bytes」，
  `actions/cache` 枚举由此多 **2 个** step（`desktop-shell`、`cache-seed`），path 严格为 `${{ runner.temp }}/tauri-apt-debs/*.deb`，
  不缓存 `/var/lib/apt/lists`（索引随镜像漂移，命中路径靠本地 .deb 不需要它）。key = `tauri-apt-debs-v1-` + `ImageOS-ImageVersion`
  （由前一步写进 `APT_IMAGE_KEY`，runner 的这两个变量不在 `env` 上下文里）+ `hashFiles('scripts/ci/tauri-linux-apt-packages.txt')`；
  `restore-keys` 只回落到同一 `ImageOS`、`ImageVersion` 之前的前缀。包列表唯一出处是那个文本文件，ci.yml 不再点名包。
  三步（识别镜像 / 缓存 / 安装）两处逐字相同、只有 `if:` 不同；逻辑在 `scripts/ci/install_tauri_linux_deps.sh`：**精确命中**
  （`cache-hit == 'true'`）→ 把 apt 的索引目录指到一个空目录后 `apt-get install <缓存目录>/*.deb`，不 update、不碰网络（2026-12-22 前写的是 `--no-download`，apt 配本地 .deb 必报 `Pathname to install is not absolute`，命中路径从没成功过），装不上（镜像升级后版本冲突等）退回网络路径；
  **未命中** → 三个镜像（runner 默认 / archive.ubuntu.com / mirrors.edge.kernel.org）各给一份 180 s 总预算（update 与下载共用，3 × 180 s < 安装步的 12 分钟），`Acquire::Retries=3`、
  `Acquire::http(s)::Timeout=30`，先 `--download-only` 进缓存目录再 `--no-download` 安装，装完剪掉版本 != 已装版本的旧 .deb
  （restore-keys 带回的旧版本会让命中路径同包装两版）；安装步自己 `timeout-minutes: 12`，慢下载早失败，不吃满 job 的 20 分钟。
  **Tauri 镜像回退使用临时源配置副本**：runner 使用 `mirror+file:/etc/apt/apt-mirrors.txt` 时，将副本中的 URI 改为所选镜像；apt 更新、下载和安装均读同一副本，原 `/etc/apt` 和 `Signed-By` 不改，无法安全隔离则失败。
  性能探针的 `playwright install --with-deps` 自己 apt-get update，前面先跑 `scripts/ci/apt_use_reachable_mirror.sh`：依次探 InRelease，azure 不通时在 runner 全局源文件和 apt-mirrors.txt 中改主机到第一个可达镜像，保留签名；azure 通或全部不通时不改。
  **缓存不是信任来源**：网络路径由 apt 按签名索引校验；PR / merge_group 读 push main 上 `cache-seed` 种的条目（默认分支作用域），
  精确键命中不再保存，所以不会像合并候选那样每个 ref 各 save 一份。合同：`tests/test_merge_queue_workflows.py::TestTauriAptCache`
  （两处逐字相同 / key / 超时 / 脚本桩跑三条路径）与 `TestBuildReuseAndCaches` 的枚举。**验法**：首次运行 miss 并保存；
  第二次起日志出现 `Cache restored from key: tauri-apt-debs-v1-…` 且安装步输出「已用缓存的 N 个 .deb 装好，未访问网络」。

- **posix-e2e 的系统依赖与浏览器单独计时，.deb 同样缓存（2026-12-22）**：原先 `pnpm install`、`playwright install --with-deps`
  和测试挤在一步的 35 分钟里；合并组 run 51063249771 的 `posix-e2e (5/5)` 从 Ubuntu 源以 18 kB/s 下 22.7 MB 花了 21 分钟，
  测试跑了 10 分钟、81 条全过仍判超时，踢掉了无关 PR。抽 45 个 job 的日志：这一段中位约 32 秒，另有 2 次约 6 分钟。
  现在是单独的几步：`装 web 依赖`（3 分钟）→ 列包（2）→ 缓存 → `装 Playwright 的系统依赖`（12）→
  `装 Playwright 的浏览器`（7）→ 测试步（仍是 35，里面不许装任何东西）；job 级 45 → 65，只为装得下各步最坏和。
  **依赖一个不少**：包清单由 `scripts/ci/playwright_linux_deps_list.sh` 现场向当前版本的 Playwright 要（桩 `sudo` 截下它本要执行的
  `apt-get install`，认不出就红），仓库里不手抄。字体包（wqy-zenhei、ipafont、unifont、freefont、loma）在托管镜像上本来没有，
  中文界面与 matplotlib 的字体回退都会用到，删了渲染会变。装包复用 `scripts/ci/install_tauri_linux_deps.sh`（第二个参数给清单），
  限时换镜像同上；缓存命中后另用 `dpkg-query` 核清单里每个包都装上了，缺一个就退回网络路径。浏览器下载用
  `scripts/ci/retry_download.sh`（每次 120 秒、3 次），只许包 `playwright install`，绝不包测试；装不成就红并写明是安装失败。
  `actions/cache` 枚举再多 **2 个** step（`posix-e2e`、`cache-seed` 的 ubuntu·`workerd` 腿），path
  `${{ runner.temp }}/playwright-apt-debs/*.deb`，key = `playwright-apt-debs-v1-` + `ImageOS-ImageVersion` + 清单哈希，
  回落到同一镜像版本的前缀；由 push main 的 `cache-seed` 种。合同 `TestPosixE2EInstall` 与缓存枚举。
  **验法**：合入后第一次 push main 种下之后，下一个 merge_group 的安装步应输出「已用缓存的 N 个 .deb 装好，未访问网络」。
