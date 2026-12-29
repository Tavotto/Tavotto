# backend 的 pytest 分片（CI03a）

> 原文出自 `.github/AGENTS.md`「门禁纪律」（2026-09-18 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`.github/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`.github/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_merge_queue_workflows.py::TestGates`、`tests/test_pytest_shard.py`
> `.github/AGENTS.md`「必守要点」压缩前原文（2026-10-23，与正文同等有效）：backend-fast 当前 4 片、backend-platforms 4 片（各自独立约束）；选项必须 `=` 形式；进程内自验并集 == 全集；不带 `--shard` 是 no-op；lab 常规套件 = 同机 N 片并行、片号是变量、每片退出码进控制流；权重表只影响平衡不影响覆盖；不加 `-n auto`

<!-- agents-route
sheet: .github/AGENTS.md
order: 50
改到: `backend-fast` / `backend-platforms` 的 `--shard`、`_lab-qualification.yml` 的常规套件、`tests/support/shard.py`、`shard_weights*.json`
主题: pytest 分片（CI03a）→ `pytest-shards.md`
必守要点: 选项必须 `=` 形式；进程内自验并集 == 全集；不带 `--shard` 是 no-op；权重表只影响平衡不影响覆盖；不加 `-n auto`
-->

- **backend 的 pytest 按文件分片（CI03a，2026-09-16）**：`backend-fast` / `backend-platforms`
  的 matrix 各有一根 `shard` 轴，命令是 `python -m pytest --shard=K/N --shard-manifest=… --junitxml … -rs`（两个
  conftest 选项**必须 `=` 形式**：pytest 预解析会把未知选项的下一个 token 当路径去找 conftest，
  空格形式在路径已存在时 rc 4「unrecognized arguments」）。**片数两个 job 不必相同**：
  `backend-fast` 2026-10-12 起是 4 片（`shard: [1, 2, 3, 4]`，命令 `--shard=K/4`；#896）：
  2026-10-09 由 2 片改 3 片后（两次 #853 合并组 run 37900187745 / 37906698476 的 3.10 / 3.14
  分片 1 撞 60 分钟），合并组每片仍实测 46–59.5 分钟，分片 1 又普遍比分片 2 慢 15–20 分钟，
  #882 / #860 的分片 1 在 57–60 分钟处被取消；故再加一片。job 上限 90 **暂不收回**，等四片在
  main 合并组上有实测再定。必需检查登记在三个 Gate 名字上（不是具体分片 job 名），加片无需改仓库设置。
  CLA 独立服务测试只用约 37 秒，不是这次容量瓶颈；给常规套件加片、不抬超时。`backend-platforms`
  2026-09-30 起是 3 片（`shard: [1, 2, 3]`，命令 `--shard=K/3`）——套件继续变大，2 片下
  Windows 已经吃到 60 分钟上限（#679 run 36685053740 分片 1 撞点被取消：不是挂死，进度
  一直在走，10%→50% 这一段用了 39 分钟，只是太慢；同日另两组分片分别是 39:41 与
  47:45，余量已经很薄）。上限本身是防挂死的止血阀（2026-08-28 没有上限时堵过合并队列
  8 小时 20 分），2026-10-10 起 `backend-platforms` 的上限是
  90（与 `backend-fast` #894 同档）：Windows 3 片里单片实测 55 分钟，#919 的 windows-latest 2 在 60:16
  被取消（run 38044245065），维护者拍板抬到 90；合并队列的等待上限是 180 分钟
  （`scripts/ci/merge_queue_ruleset.py`，已与线上同步），90 仍在其内且留 ≥30 分钟余量。
  重平衡权重 / 继续加片（#636）仍是把它收回来的路径。**2026-10-21 起 `backend-platforms` 是 4 片**
  （`shard: [1, 2, 3, 4]`，命令 `--shard=K/4`；90 分钟上限不动）：#1219 合入后的 6 个合并组里 Windows
  三片 46–80 分钟、#1219 自己那组 82 分钟；同一文件在不同 runner 上能差一倍，重平衡权重只能把中位最重片
  从 73.6 压到 67 分钟、压不住 runner 快慢，而 runner 排队等待实测 0 分钟、每片固定开销 2–3 分钟，所以加片。
  **2026-10-24 起 `backend-platforms` 是 8 片**（`shard: [1..8]`，命令 `--shard=K/8`；90 分钟上限不动），权重表同时改按
  **Windows 8 次合并组逐文件中位数**重算（`python tests/support/shard.py --from-junit-runs RUN_DIR …`：每个目录一次运行，
  先按次累加、再逐文件取中位——直接 `--from-junit` 喂多次运行是累加，一台慢 runner 会把它跑过的那批文件整体抬重）。
  起因：10-23～24 的合并组 Windows 四片 39–88 分钟、最慢片中位 74，套件中位涨到 256 分钟，合并组被这一片拖到
  75–80 分钟而其余 job 早已跑完。留一法交叉验证（7 次的中位权重分片、量第 8 次的真实耗时）：Windows 最重片
  4 片新表 68、8 片新表 38（最坏 39），macOS 8 片 21；同一张表下 backend-fast（Ubuntu 4 片）的最重片持平或变轻
  （3.10：61 → 54）。macOS 与 Windows 共用一个片数（合同与基线解析器按「一个 job 一个 N」写）；公开仓库 + Enterprise，
  并发不是约束。同一 PR 里 **`backend-fast` 由 4 片改 6 片**（`--shard=K/6`）：platforms 压下去之后它是合并组最长腿
  （4 片实测 62–63 分钟），新表模拟 6 片最重片 3.10 28–38、3.14 34–38，与 Windows 8 片持平；8 片会被 Windows 那条腿盖住。
  **2026-10-31 权重表改「Ubuntu 与 Windows 两张中位表逐文件取最大值」**（`--from-junit-runs` 各出一张，再
  `python tests/support/shard.py --max-of WIN.json UBU.json …`）：10-24 那版只按 Windows 算，而 backend-fast 跑在 Ubuntu 上，
  同一文件两边能差一个数量级（`tests/test_conda_launch_context.py`：Ubuntu 1587 秒、Windows 124 秒、旧表 3.69 秒），
  旧表下 backend-fast 最慢片（第 6 片）实测 54–69 分钟、其余片 30–45 分钟。一张表同时喂 6 片（Ubuntu）和 8 片（Windows / macOS），
  取最大值保证任何一边都不会把某个重文件低估成近似 0。以后重算也要两个 lane 一起量，别再只按一个 OS。
  **2026-11-24 按同一口径重算**（10 个合并组，旧表 687 个文件、当时 973 个，286 个走默认权重）：留一法模拟最慢片
  pytest 时间 backend-fast 6 片 p50 53→49、最坏 68→55 分钟；Windows 8 片 p50 58→51 分钟。同时 `weights_from_junit`
  认收集阶段条目（整模块 importorskip，junit 里 `classname=""`、模块在 `name`），否则 3.10 的 junit 喂不进来。
  **2026-11-24 `backend-fast` 由 6 片调到 12 片**：普通 PR 不跑 backend-platforms，PR 的 CI 墙钟就是这条腿；
  6 片实测 41–58 分钟 / 片（准备约 10 分钟）。同一权重表留一法模拟最慢片 pytest 时间 p50 49→27、最坏 55→28 分钟。
  合并组里仍被 backend-platforms 的 Windows 腿盖住，按系统拆片数另开 PR。
  **2026-12-20 `backend-fast` 改为每个 Python 版本 15 片**（`--shard=K/15`）。#3156 的 run 50614791337 有 2 片
  触及 50 分钟。补齐 21 个慢文件的权重后，run 50622924529 仍有 4 片超时，已经跑完各自的 77% 至 99%。
  将这两轮与 50607583665 的逐文件耗时按现有权重重新分配。缺测文件优先取同版本其他轮次的中位数，
  其次取其他 Linux 版本的中位数。超时片按至少 50 分钟等比摊回，仍可能低估。模拟 14、15、16 片的
  最慢片分别约 41、39、37 分钟。选 15 片，保留 50 分钟会话上限和逐片覆盖检查，Windows 与 macOS 片数不变。
  **2026-11-24 起 `backend-platforms` 片数按系统分**：Windows 16、macOS 8，matrix 改成 `include`（每格 `{ os, shard, of }`，
  命令 `--shard=${{ matrix.shard }}/${{ matrix.of }}`，显示名用 `name:` 保持 `backend-platforms (<os>, <片号>)`）。Windows 8 片每片
  47–55 分钟、是合并组最长腿，留一法模拟 16 片最慢片 pytest p50 51→28 分钟；macOS 不加：每个合并组已占 11 个 macOS job、
  4 组并行 44 个，Enterprise macOS 并发上限 50。合同按系统核：片号恰好 1..of、of 等于定好的数（`_EXPECTED_SHARD_COUNTS`）。
  上面「macOS 与 Windows 共用一个片数」那条从此失效。
  **2026-12-18 起 matrix 改成 os × shard 的轴 + `exclude`**（`include` 的格不受 exclude 影响），命令的 N 按系统取；
  `full-ci` PR 上去掉 macOS 全部片，合并组不变（理由见 `ci-lanes.md`）。
  **2026-12-25 起 macOS 8 → 10 片（维护者批准）**：最近 22 个合并组的 176 片中位 55、最慢 70 分钟，31 片超过 60 分钟；
  #3430 因一片撞上 75 分钟的会话上限被踢出队列。按比例估算 10 片每片中位约 44、最慢约 56 分钟，与 Windows 接近，合入后以实测为准。
  会话上限不变。每个合并组占 13 个 macOS job，5 组并行 65 个，略超并发上限 60；12 片时最慢的是 Windows，不再受益。
  **2026-12-25 权重表按同一口径重算，片数不变**：旧表 1040 个文件，当时实有 1543 个，503 个走默认权重；backend-fast 的
  `(3.10, 2)` 在合并组里撞上 50 分钟会话上限（run 51805969453，截断时已跑完 5353 条、没有失败），#3516 因此被踢出队列。
  取 8 个成功合并组的 junit（Windows 8 次、Ubuntu 24 次），留一法模拟最慢片的 pytest 时间：backend-fast 15 片最坏
  42 → 36 分钟，Windows 16 片最坏 49 → 42，macOS 10 片最坏 55 → 48。样本只含成功的组，更慢的 runner 不在其中。
  若仍有片撞上限，再加片：同一张新表模拟 backend-fast 18 片最坏 31 分钟。
  **2026-12-26 `backend-fast` 改为 18 片，会话上限 50 → 80 分钟**（维护者批准）：近 23 个合并组 940 个成功分片最长 48 分钟；
  run 51915568850 的 `(3.10, 3)` 分到慢 runner，50 分钟只跑完 1743/3089 条、没有失败，#3609 被踢出队列。按同一速度跑完约需
  90 分钟，18 片后约 75，故上限取 80。权重表没动，Origin 测试合入后再重算。
  **2026-12-27 Windows 16 → 20 片（维护者批准）**：run 52093832365 的 Windows 第 10 片分到慢约四成的 runner，撞上 60 分钟会话
  上限（已跑完九成、没有失败），无关的 #3682 被踢出队列；同样带它的另外两组 44、51 分钟通过。取 8 个成功合并组的 junit 留一法
  模拟最慢片 pytest 时间：16 片重算权重后中位约 44 分钟（完全均衡也要 39），20 片约 36；慢四成时约 50，留在上限内。会话上限不变。
  **2026-12-29 起合并组的 macOS 不跑只起渲染进程的那批后端测试、10 → 9 片**（维护者批准，Desk c-e9768cf943）：
  `tests/support/macos_post_merge_only.txt` 名单里的文件不在合并组的 macOS 上跑（`--defer-files=…`，先去掉名单再分片，
  其余文件的并集自验照旧），改由合入后全套检查在 macOS 上跑全集（10 片）。Linux、Windows 每个合并组照跑全部。
  **进名单的条件**：跑的时候对系统的使用只有「渲染池起进程」（worker、启动前的解释器检查、读可用内存），不开端口、不建符号
  链接、不起别的进程；从 2026-12-01 起没在 macOS 后端失败过；macOS 上耗时 ≥10 秒。新文件默认留在合并组。
  **条件每次跑都现场核**（`tests/support/system_use.py`，审计钩子）：越过的那条用例当场红，处理办法是把那一行从名单里删掉，
  不放宽规则。PR 的 Linux 分片与合入后的 macOS 分片都核，Windows 不核。只在 macOS 上走的分支要到合入后才核得到。
  不用指纹当凭据：回看历史，两周后 108 个里只剩 24 个还算有效。
  也不能只读源码：第一版只查文件里有没有系统字眼，170 个里实际只有 8 个不起进程（夹具与产品代码在起，#3748）。
  **加文件之前这样量**：逐个文件单独起进程，并先 import `tavotto.app` 与 `tavotto.engine.deprepair`。环境检测（会问登录
  shell）由 `deprepair` 在 import 时登记进 `pool`；单独跑没人加载它就走不到，分片里前面的文件早已加载，于是单跑绿、进 CI 红。
  数据：run 52395008180 的 macOS 后端共 603 分钟，名单 103 个文件占约 141；模拟 9 片最慢约 64、平均 51 分钟（原 10 片最慢
  71、平均 60）。GitHub 已把 macOS 并发上限定在 60 并拒绝再提高，每组 macOS job 13 → 12（另有 1 个 Intel）。
  2026-12-01 至 12-29 未成功的 562 个合并组里，macOS 后端点得出名字的失败用例落在 16 个文件，都不在名单里。
  回退：清空名单，片数加回 10。
  改任一个 job 的片数
  要同步改：`tests/test_merge_queue_workflows.py::test_pytest_shards_agree_between_the_matrix_and_the_command`
  按 job_id 各自的期望片数、`tests/test_ci_baseline.py` 里对 `live_workflow[...]["matrix"]`
  的断言，以及 `.github/workflows/ci.yml` 里那个 job 的实测评论。
  分片在**同一进程 collection 之后**做（`tests/conftest.py` → `tests/support/shard.py`）：每个进程
  算出全部 N 片，自验 **nodeid 集合**的并集 == 全集、两两不交、每片非空、无重复，任一条不成立
  rc 4——不是静默跑全集，也不是静默跑空集。**不带 `--shard` 时钩子是 no-op**，nightly.yml /
  desktop-tauri.yml 的 pytest 命令没有它，跑的仍是全集，
  `tests/test_merge_queue_workflows.py::TestGates::test_unsharded_pytest_lanes_stay_unsharded` 钉住。
- **唯一按组拆开的文件：`tests/test_invariants_engine.py`（#2498，2026-12-02）**：分片单位一般是文件；
  这一个文件按 `tests/support/invariant_figures.py` 的 `INVARIANT_GROUPS` 拆成 `<文件>::a/b/c` 三个单位
  （`tests/support/shard.py` 的 `SPLIT_UNITS`，组由用例的 `stem` 参数或 `invariant_rest` 标记决定，分不出组就
  `ShardError`，不猜）。理由：它一个文件约 1552 s，慢 runner 上 3–5 倍时整片被它拖过 90 分钟上限
  （run 46796374416 / 46760871779）；它的 module 级 fixture 每个进程自己 build 图库、各图用例只用自己那张图，
  CI invariants 一步 2026-11-25 起就按同样三组分三个进程跑，三组的 nodeid 集合与 `TAVOTTO_INVARIANT_GROUP`
  选出来的逐条相同。拆开的代价是每组各 build 一次图库。权重表仍按文件记；总权重按 `SPLIT_UNITS` 的份额摊到
  三组，其余文件的默认权重仍按文件表算。不要再往 `SPLIT_UNITS` 里加文件，除非它同样有按组隔开的 fixture。
- **lab 的常规套件是同机 N 片并行（2026-09-19 起）**：`_lab-qualification.yml` 的「常规测试套件」
  在同一台 16 核 VM 上按 `for k in $(seq 1 "$N")` 起 N 个 `--shard="$k/$N"` 进程、逐个 `wait`、
  任一片非零整步红。覆盖面与从前的单进程全集相同（N 片的并集就是全集，每个进程自己自验），
  被切开的只有时间：单进程 46 分钟 → 四片并行约 13 分钟（2026-09-19 实测，见
  `docs/ci/release-qualification.md`）。slow / 操作序列 harness 那两条命令仍不带 `--shard`。
  `::test_lab_pytest_runs_every_shard_in_one_step` 钉四件事：片号是变量 `"$k/$N"` 不是字面量、
  `seq 1 "$N"` 循环与 `wait` 在同一个 step、每片退出码进 `rc` 并 `exit "$fail"`、别的命令不带
  `--shard`。同机并行的隔离靠一次实跑证明（本机 4 片、lab 首跑），不是靠推断。
  漏片兜底三层：进程内自验 → 静态合同（轴恰好是 `1..N`、命令里的 N 与轴长度同一个数：
  `::test_pytest_shards_agree_between_the_matrix_and_the_command`）→ matrix 语义（任一片不
  success，`needs.backend-fast.result` 就不是 success，Gate 闭集没动）。**job id 不变**，显示名
  变成 `backend-fast (3.10, 1)`，required contexts 仍只有三个 Gate，仓库设置不用重登记。
  权重表 `tests/support/shard_weights.json` 只影响片间平不平衡、不影响覆盖（表坏了是 rc 4 不是
  错分），从 CI 上传的 junit artifact 重算：`python tests/support/shard.py --from-junit …`。
  **2026-12-28 起表里是相对值**：Windows、macOS 各自的逐文件中位耗时先按本系统平均片长折算再合并。只按 Windows / Linux
  的秒数取最大值时，macOS 最慢片达 72 分钟、有一组撞上 75 分钟上限；合并后模拟最慢片 Windows 45→39、macOS 63→59 分钟。
  **2026-12-29 起 macOS 单独用 `shard_weights_macos.json`**（`shard.weights_path()`；Linux、Windows 的表与分法不变）：
  15 个成功合并组里只用更早的组定权重、预测后 11 组，macOS 10 片的最慢片平均 71 → 64 分钟，没有一组变慢；跑的测试与台数不变。
  重算：下载若干成功合并组的 macOS 分片 junit，每组一个目录，`python tests/support/shard.py --from-junit-runs 目录… --source … --measured …`；
  用到的 run 编号写在表的 `source` 里。
  不许为了并行放宽任何产品断言、不加 `-n auto`。设计、本机实测、负例与已知边界：
  `docs/implementation/ci-foundation/CI03A_PYTEST_SHARDS.md`。
- **用例级挂死看门狗（#1226，2026-10-21）**：`backend-fast` / `backend-platforms` 的 pytest 步骤设
  `TAVOTTO_TEST_HANG_SECONDS=900`。任一用例（含 setup / teardown）超过它，`tests/conftest.py` 的
  `pytest_runtest_protocol` 包装钩子起的 daemon 计时线程打出 nodeid、所有线程栈、本进程的子进程树，
  `os._exit(1)`——一个点名的红灯，代替「整片跑满 90 分钟被取消、顺带踢走队列里无关的 PR」。同一开关让
  ≥60 秒（`TAVOTTO_TEST_SLOW_NOTE_SECONDS`）的用例结束时写一行 `[slow-test …]`，被取消的 job 也留得下
  时间线。本机不设变量 = 整个机制关闭。机制在 `tests/support/hang_watchdog.py`，合同在
  `tests/test_hang_watchdog.py`（含「ci.yml 两条分片 pytest 步骤都设了、且 300 < 值 ≤ 1800」）。
  不用 `faulthandler.dump_traceback_later(exit=True)`：它全进程只有一个定时器，会和 pytest 内置的
  `faulthandler_timeout` 互相覆盖，也打不出 nodeid。10-20 的那几次取消**不是挂死**而是慢（见 #1226
  的结论评论）：所以 900 秒只管真挂死，慢的那类由 `[slow-test]` 时间线和权重重算处理。
- **整片会话上限与落盘证据（#3057，2026-12-17）**：用例级看门狗管不到「整片慢」——2026-12-17 Windows 第 7 片
  没有一条用例超过 102 秒、整片却慢到 2.4 倍，跑满 90 分钟被取消，日志里看不出停在哪。三条腿的 pytest 步骤另设
  `TAVOTTO_TEST_SESSION_SECONDS`（backend-fast 80 / Windows 60 / macOS 90 分钟，约为近期合并组成功分片最大值的
  +19%～+30%；macOS 2026-12-28 由 75 抬到 90：成功分片已到 74 分钟，两组只因超时被踢出）：到点由同一套机制点名在跑的用例、已开始 / 已结束条数、线程栈与子进程树后退出 1。证据同时写进
  `TAVOTTO_TEST_EVIDENCE_DIR` 下的 `pytest-progress.txt`（每条用例开始时覆写）与 `hang-report.txt`，由
  `if: always()` 的「分片证据」artifact 带走——取消 / 超时后这一步实测照跑，日志流取不回时证据仍在。step 超时 =
  会话上限 + 3 分钟，只兜计时线程失灵；backend-fast job 超时 = 准备 12 分钟 + step 超时。**runner 失联**
  （job 注释 "lost communication with the server"、后续步骤无结论）机器已不在，这些都救不了，只能事后按形状识别。
  合同在 `tests/test_hang_watchdog.py`（会话 + 2～10 分钟 ≤ step < job，会话上限 ≥ 实测最大值 × 1.15）；套件变长或加片要回头量。
- **用例结束时不许留下 render child（#1285，2026-10-22）**：同一个 pytest 进程里，某条用例经应用 / facade 用了进程级共享的
  `renderhost.shared()` 而没人关，`python -m tavotto.rendercore.renderchild` 就活到整片结束，之后同片里「此刻没有子进程」
  一类断言随分片组成随机红。`tests/conftest.py` 两个 autouse fixture（逻辑在 `tests/support/render_children.py`）：
  `_render_children_reaped` 按**用例**判——本用例期间新建的**非共享** `RenderHost` 起的 child 仍活着就失败，打出 pid 与
  完整命令行，随后只杀登记过的 PID（先于用例建好的、模块 / 会话 fixture 持有的宿主归它的 fixture）；
  `_render_shared_host_reaped_per_module` 按**模块**收进程级共享实例（`shutdown_shared()` 连绑定一起丢）。不按用例收：
  每条都关会让下一条重起 child，test_rendercore_app 实测慢约 20%。按模块收同样保证共享 child 不跨模块活下去。
  `describe_children()` 的 `ps` 带 `-ww`：Linux procps 在 stdout 非终端时把命令行截在 80 列。反证见
  `tests/test_render_children_guard.py`。
- **只在合并组红、PR 绿、几个 Python 版本同一片整齐地红：先查同片的进程内副作用**（2026-12-13，#2830）。
  分片按权重重排后，合并组那棵树可能把新文件与某个按 `process_time` 计预算的用例排进同一片；新文件经测试辅助函数的
  `functools.cache` 把整棵源码 AST 留在进程里（约 346 万对象），之后每次完整 GC 都走一遍，计时用例超预算。复现：下载合并组
  该片的 `shard-manifest.json` 拿到同片文件清单，同进程先跑可疑文件再跑计时用例，在用例前打印 `len(gc.get_objects())`。
  修法是缓存只留小结果、用完 `cache_clear()`，不抬预算。测试辅助函数上的 `cache` / `lru_cache` 不缓存 AST、大文本或大结构。
