# 私有完整 Python（统一实施包 U05，ADR 0063，2026-09-21）

> 随 U05 新增；`src/tavotto/AGENTS.md` 只留速查行。这里是这一主题规则的**唯一全文**。改规则改这里，并同步那一行。
> 架构决策在 `docs/adr/0063-private-python-provisioning.md`；目标资格另立一份 ADR（0064，随 PR C）。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_private_python.py`、`tests/test_private_python_tls.py`、`tests/test_private_python_transaction.py`、`tests/test_private_python_bundle.py`
> `src/tavotto/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：只补基础解释器来源、安装器仍是 pip；校验先于一切执行；下载 / 缓存认原锁 SHA；证书按平台原生校验、失败报 `private_python_tls`；`enabled` 全 false 直到目标资格取得（来源链与签名细节见细则）

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 170
改到: `engine/privatepython.py`、`engine/tlstrust.py`、`resources/private_python_lock.json`、`managedenv.base_python` 的末级、代记录的 `base_runtime`
主题: 私有完整 Python（ADR 0063 / 0111 / 0112）→ `private-python.md`
必守要点: 安装器仍是 pip；校验先于一切执行；下载 / 缓存认原锁 SHA；失败报 `private_python_tls`；`enabled` 全 false 到资格取得
-->

它只回答一个问题：**受管环境的基础解释器从哪来**（这台机器没有合格 Python 时）。装包仍是 U04 的代事务
（`docs/rules/backend/dependency-repair-and-packages.md`「事务：受管环境按代」）+ pip；本模块交出去的只是一条解释器路径。

- **模块与输入唯一**：`engine/privatepython.py`（纯标准库，Flask 侧；被 `managedenv` / `deprepair` import）；输入只有
  `src/tavotto/resources/private_python_lock.json`（schema 1，按 `<os>-<arch>` 分目标：url / sha256 / size / `python_rel` /
  `enabled`；`python` 块钉 version / release / flavor）。**不造第二个安装器、第二份安装锁**（D05）：pbs install_only 自带
  venv / ensurepip / pip，`create_generation_venv` / `pip_install_joint_argv` 一个字节不改；uv 不下载、不进锁（U02 runtime spike 那份 ADR（0056）里的
  钉法留作「base 没有 pip 时」的备选）。两个 macOS 目标的 CPython 来源与 `packaging/runtime-lock.json` 是同源对
  （`docs/rules/repo/same-origin-pairs.md`）；Windows 用 pbs 而不是内置 runtime 那份 embeddable（没有 venv / ensurepip）。
- **基础解释器的优先级只有 `managedenv.base_python()` 一处**：系统合格 base（`bootstrap.find_base_python(accept=区间)`）
  → **已供应的**私有 Python（`privatepython.python_of()`，只看磁盘、不联网、不起子进程，**且只在目标仍提供这条路时**
  ——`offered()` 为假就当磁盘上那份不存在，行为回到 U04）。私有 Python 不压过用户已有的合格 Python；它不是渲染 runtime，
  `pool._prioritized_candidates()` 不变。
- **目录按内容命名、不可变；账不是指针**：`<data_dir>/private-python/runtimes/<cpython-<版本>-<sha256 前 12 位>>/`；
  解包 + 成员校验 + 真起一次都在 `runtimes/.staging-<id>-<pid>/`，提交点 = `os.replace` 到最终目录；`python_of` 只看
  最终目录里的解释器（且可执行），staging 对它不存在——应用中途被杀留下的半个解包**不可能**被当成可用 runtime，
  下一次供应按 pid 存活 / 时限清掉。「现在该用哪份」= 锁文件那份的 id，不设第二个指针文件；`ledger.json` 是账。
- **校验先于一切执行**（判据的主语：磁盘上这个文件此刻的字节）：整份归档 sha256 与锁一致 → `.part` 改正式名 →
  逐成员校验（绝对路径 / `..` / 不在 `archive_root/` 下 / 软链接指出根目录 / 硬链接 / 设备文件一律
  `private_python_invalid_archive`——**这是我们自己的第一道**，`tarfile` 的 `data` 过滤器只是第二道）→ 落点 realpath
  在 `data_dir` 之下 → 常规文件 + 可执行位 → **真起一次**（`-I -c`，自报版本必须等于锁的版本）→ 才改名。
  坏 hash / 截断 / 错期望值的路上解释器执行计数为 0、无新目录、`.part` 当场删；hash 不符**绝不重试**，
  传输层失败才有界重试；缓存里对不上的归档不是复用对象。
- **归档来源按序三处（ADR 0111，2026-09-29）**：安装包附带的归档（`runtime.private_python_bundle_dirs()`：冻结产物的
  `_internal/private-python/`，`TAVOTTO_PRIVATE_PYTHON_BUNDLE` 排他覆盖）→ `downloads/` 里校验过的缓存 → 锁 URL。每一处都
  **整份 sha256 等于锁**才用（macOS Developer ID 签名派生归档的唯一例外见下段）；包内那份对不上就当它不在（WARNING、不删、往下走），**不复制**进 `downloads/`，之后仍是
  成员校验 → staging → 真起 → `os.replace` 那一条链。`offer_payload()` 带 `origin`（`ORIGINS`：`bundled` / `cached` /
  `download`；前两种 `download_bytes=0`、`cached=true`），供应进度的 `private_python` 段同名字段，账记 `origin`。
  **执行只从计划说过的那一处取**（`provision(required_origin=)`，`_GenerationJob.private_plan`）：来源变了（包内 / 缓存
  没了或坏了、下载计划后多出本地归档、已就位的没了）→ `private_python_source_changed`，锁换了（id 不同）→ 同样；事务收成
  `repair_plan_stale`，绝不换源、绝不变成联网下载；执行时 runtime 已在则照常。
  打包侧（`scripts/stage_private_python.py` → `tavotto.spec`）见 `packaging/AGENTS.md`。看护
  `tests/test_private_python.py::TestBundledArchive`、`tests/test_private_python_bundle.py`。
- **macOS 签名派生归档（ADR 0111，2026-10-04）**：只有 frozen macOS、无非空 bundle override，固定包内资源
  private_python_bundle.json 与归档均在执行 sidecar 同一真实 .app 内，才可按 manifest 的
  传输摘要验收。manifest 必须绑定原锁完整来源；系统 `/usr/bin/codesign` 严格验 sidecar + 外层 .app 的
  Apple Developer ID 证书及同 Team ID（取自已验 sidecar，不信 manifest、不缓存）。原锁 / source id / GC 不变；
  unsigned、Windows、Linux、override、下载和缓存只认原 SHA。供应把包内字节快照到 data_dir 临时文件，同一
  句柄校验并解包，来源变了仍 source_changed，绝不回退下载；不向 app 写。签名构建与原生验收详见 ADR 修订。
- **离线三档**：有校验过的缓存 → 零请求（FO24）；无缓存连不上 → `private_python_offline`，有界、不建目录（FO25，
  safe_stop 不计自动成功）；来源回 4xx / 5xx → `private_python_source_unavailable`（要升级 Tavotto，不是重试）。
  **证书校验失败不是离线**：有界重试后最后一次失败的根是 `ssl.SSLCertVerificationError`（缺根 / 过期 / 主机名不符 /
  被中间设备换证书）→ `private_python_tls`，文案说「证书校验失败」而不是「检查网络」；别的 `SSLError`（协议层）仍归
  offline。每次传输失败一条 WARNING：根异常类型与信任来源按闭集明文（`logsafe.known`），消息本机原样、诊断包里哈希。
- **来源队列：主地址 → 镜像，自动测速选源（ADR 0112，2026-09-29）**：镜像地址只从锁推导（`python.mirrors` 的
  `base` + release + 主地址的文件名，唯一出处 `privatepython.mirror_urls`；`validate_lock` 钉住「url 是 pbs 这个 release 的发行地址」
  这一前提），不逐目标另写。换源的三种理由：传输层失败用完 `DOWNLOAD_ATTEMPTS`（按来源计）/ HTTP 4xx·5xx / 太慢（还有下一个来源且
  此前没有来源因慢被放弃时，收字节满 `SLOW_GRACE_S` 后按全程平均速度估的剩余时间 > `SLOW_ETA_S`）；因慢放弃的来源排队尾、不测速地
  再试一次；只有一个来源时不测速。**镜像不是信任来源**：hash 不符不换源、不重试，镜像篡改停在 `private_python_hash_mismatch`。
  每个来源从零下（不续传）。每次换源一条 WARNING、完成一条 INFO、供应失败一条 WARNING（code + 来源主机，主机名按 `logsafe.known`
  对固定常量 `SOURCE_HOSTS` 判明文——不从这份来源的 url 现推，那样恒真；与锁一致由用例钉住）；账记 `downloaded_from`，进度 `private_python.source_host` 报此刻在下的主机（`downloading_from`）。
- **联网只有一条路**：每次现建的 `urllib.request.build_opener(tlstrust.https_handler(ctx))`——代理只从
  `HTTP(S)_PROXY` / `NO_PROXY` 环境变量来、在下载那一刻读（与 `updater` / `telemetry` / pip 同一张脸；
  出站 HTTPS（私有 Python、遥测、检查更新、无 git 时的插件压缩包）都经 `tlstrust`，`tests/test_outbound_https_trust.py` 按 AST 钉）、`User-Agent: Tavotto/<版本>`、
  不带身份；**不读** pip.conf / uv 配置 / 用户配置 / 项目设置（对 `config` 只调 `data_path` / `data_dir`，AST 钉）。
  **证书按平台原生校验**（2026-09-28 起）：上下文唯一出处 `engine/tlstrust.client_context()` = `truststore.SSLContext
  (PROTOCOL_TLS_CLIENT)`（Windows CryptoAPI 建链、缺根按需补装；macOS SecTrust；Linux OpenSSL + 系统 CA——与 pip 一致）。
  起因：干净 Windows 的证书库起初没有 ISRG Root X1（归档 302 到 `release-assets.githubusercontent.com`），
  `ssl.create_default_context()` 只枚举已装的根，下载两次 `CERTIFICATE_VERIFY_FAILED` 却报成 offline、日志一个字没有。
  `privatepython.py` 自己仍不 import `ssl`（AST 钉），`tlstrust.py` 里没有 `CERT_NONE` / `_create_unverified_context` /
  给 `check_hostname` / `verify_mode` 赋值（AST 钉）；truststore 只在 `tlstrust` 里延后 import，import 不了退回
  `ssl.create_default_context()` 并 WARNING 一次（不静默）。
- **授权绑在计划上**：没有合格 base 且本目标提供私有 Python 时，`create_plan` / `create_joint_plan` 在计划上挂
  `private_python` 载荷（`offer_payload()`：id / 版本 / 目标 / `download_bytes` / `cached` / `network_required`，
  无机器路径），`offer()` 的受管目标同样带它；界面必须把 `download_bytes` 说出口。执行端按
  `_GenerationJob.provision_private` 在**锁内、建 venv 之前**先供应（进度状态 `downloading_python`，`result.download`
  带 stage / 字节数）；包管理首装的授权在作业（`PackageJob.private_python`）上、重建的授权是调用方回传用户看过的载荷 id + `origin` + `download_bytes`（`rebuild_managed(private_python_id=, seen_origin=, seen_download_bytes=)`，`resolve_rebuild_offer` 与此刻 `offer_payload()` 逐项一致才供应；来源或下载量变了 = `repair_plan_stale`、零请求；端点在占 id 前先拒）——都不是静默下载；两者都没有授权（或连私有 Python 都不提供）时没有 base 才是 `managed_env_unavailable`。设置→包管理的能力载荷（`list_managed_packages().capability`）带 `private_python`（可自动准备）/ `checking`（后台还在探，不闪）/ `rejected_python`（装着的 Python 因版本区间被拒：版本 + 方向 + 支持范围，来自 `managedenv.rejected_python_versions()`）。
  锁文件 `enabled=false` 且没开逃生门时行为与 U04 逐字相同。
- **干净机器的第一份计划**（PR B）：一个渲染解释器都没有时 `deprepair.private_python_target()` 以私有 Python 为目标
  ——已供应就真量，没落盘用替身（`private_fresh_facts()`：`privatepython.standin_marker_env` + adapter 已有 + 宿主 stdlib）；
  替身只服务披露，计划带下载（`JointRepairPlan.replan`）时事务供应后按真解释器重算（`_replan_on_base`）——重算前先比
  规划输入的指纹（`JointPlan.inputs_digest`：声明意图 + 脚本与本地模块的字节），下载期间输入变了即 `repair_plan_stale`、
  一个字节不装；执行前重量走同一条路（`_facts_for_plan`）。`_facts_for` 没 base 时也用它量新的一代。`nothing_needed` 在干净机器上照样成计划
  （环境本身就是要的），门（`gate`）按 `clean_machine` 也问——**判据不是有没有下载载荷**：私有 Python 被别的项目
  供应过之后本项目照样一个解释器都没有、照样要建自己的一代，载荷那时是「已就位」（`present_payload()`：required=False、
  零字节、不联网），界面照样说出口（Codex #475 P1）；`preparation.plan_for` 在 `no_worker_python` 时也问门。
  受管目标的可用性（`joint_targets`）看**有没有基础解释器**（每次都建新的一代），没有且提供私有 Python → 可用 + 下载
  载荷；基础解释器就是私有 Python → 可用 + 已就位载荷。
- **去重 / 取消 / 租约 / GC / 配额**：同一个 id 并发只下一次（`_inflight`：一个下载线程、若干消费者各自等；跨进程靠
  staging 带 pid + 最终目录已在就复用）；取消按消费者（D11）——一个取消只是它自己以 `private_python_cancelled` 退出
  （事务收成 `cancelled`、这一代**没登记**），最后一个消费者放弃时下载才中止；提交点之后取消无效。
  `retire_unused(in_use=…)` 只删「不是当前那份、且 `deprepair._private_runtime_in_use` 为假」的旧 runtime：任一项目
  受管环境的任一代记着它为 base（`managedenv.referenced_base_runtimes()`，venv 挪不走 base）或池里 / envlease 上有
  会话用着它就不删；事务提交后各试一次。下载前 `require_free_disk`（归档 × `EXTRACTED_FACTOR` + 余量）→
  `private_python_disk_low`，计划阶段就查一次。
- **跨进程失败后收敛到已就位的那一份**（#2800，2026-12）：`_provision_once` 包住 `_provision_attempt`——这次供应以任何非 `cancelled` 的 `ProvisionError` 失败、而此刻 `python_of(source)` 已有值（另一个进程同时把校验过的那一份 `os.replace` 到了最终目录），就记一条 WARNING（只带稳定 code）并回那一份，不把失败报给用户；最终目录里没有就照实报原错误。依据同上一条：最终目录只可能来自完整校验过的 staging。`_reap_orphans` 在量不到 pid（Windows，`_pid_alive` 回 None）时 `stat` 失败**不再当过期**删 staging，留到下次。看护 `TestConsumers::test_a_failed_attempt_*`、`test_a_staging_whose_age_cannot_be_read_*`。
- **写失败可诊断 + Windows 共享冲突有界重试**（TVD-22EY，2026-11）：`private_python_write_failed` 一律经 `_write_failed(step, exc, …)` 产出，`ProvisionError.detail` 带闭集 `step`（`WRITE_STEPS`：mkdir / staging / archive_read / archive_write / archive_replace / snapshot / extract / commit_rename / unexpected）、`exc_type`（闭集）、整数 `winerror` / `errno`，**不带路径**；`_run_inflight` 的 WARNING 同样记这几项（`logsafe.known`）。最终目录改名（`commit_rename`）与 `.part` 改名（`archive_replace`）经 `_replace_with_retry`：`PermissionError` 或 `winerror in (5, 32)` 有界重试（`SHARING_RETRY_DELAYS_S`，5 次尝试、总等待约 3 秒），**退避等待不持 `_lock`**，每次尝试重新在锁内做 `_check_abort` / 「别的进程已就位」（`final.exists()` / 校验过的归档）判定；其它错误（磁盘满等）不重试。**解包前打开归档（`_open_archive`）用同一组延时重试**（#2800）：对方刚把同一份归档放到位、还没解完时，打开会短暂被拒，此刻最终目录也不在，`_provision_once` 的收敛接不住；重试用完仍报 `private_python_invalid_archive`。看护 `tests/test_private_python.py::TestConsumers::test_commit_rename_*` / `test_archive_rename_sharing_conflict_is_retried` / `test_archive_briefly_unopenable_is_waited_out`。
- **隔离**：写入只在 `data_dir/private-python/` 之下；不改 PATH、shell、注册表、默认 Python、用户 `.python-version`
  （用例：HOME 指空目录跑完仍为空、`os.environ` / cwd 前后相同、新文件全在私有目录下）；真起时摘掉 `PYTHON*` /
  `VIRTUAL_ENV` / `CONDA_PREFIX`。Windows 注册表前后快照由目标验证腿（PR C）取。
- **能力按目标开**：锁文件每个目标的 `enabled` 在无系统 Python 的资格取得前保持 `false`（06 §2）；2026-10-01 起五个目标
  全开（依据与 `macos-x86_64` 的例外见 ADR 0064 2026-10-01 修订）。测「能力关」的用例用逃生门 `=0` 钉住，别靠锁里本机目标碰巧关着；
  `TAVOTTO_PRIVATE_PYTHON=1|0` 是工程 / CI 目标腿的逃生门（与 `TAVOTTO_RUNTIME_HOST_ARCH` 同一档），不是产品设置。
  换版本 = 改锁（新 sha256 → 新 id → 新目录）+ 每个目标重新取得资格，不自动追最新。
- **错误码闭集** `privatepython.ERROR_CODES`（十一条 `private_python_*`，`private_python_tls` 2026-09-28 加、`private_python_source_changed` 2026-09-30 加），文案在 `web/src/i18n/locales/*/errors.json` 的
  `engine.repairError`（与 deprepair 同一张表；`tests/test_private_python.py` 钉两种语言都有）。
- 看护：`tests/test_private_python.py`（锁 / 同源对 / 目标名 / 逃生门；本地供应服务 + 假归档跑真实状态机：正例、主地址慢 / 404 / 连不上换镜像、因慢放弃的主地址在镜像失败时回头、单来源不测速、镜像篡改拒绝（`TestMirrorFallback`）、
  缓存零请求、坏缓存不复用、篡改 / 截断 / 错期望值 / 离线 / 死代理对照 / 404 / zip-slip 六种 + 成员校验逐形状 /
  起不来 / 版本不符 / 无可执行位 / 磁盘配额；并发去重、消费者取消、最后一个取消中止、提交前中止、提交后取消无效、
  退役、孤儿 staging；HOME / 环境隔离、AST 判 import 闭集；`TestRealArchive` 真 pbs 归档要
  `TAVOTTO_PRIVATE_PYTHON_REAL=1`）+ `tests/test_private_python_tls.py`（本地 HTTPS 回环 + 每会话现造的私有 CA：
  缺根 → `private_python_tls` 且日志带异常、主机名不符同样拒、注入带根的上下文（truststore / 标准库各一）能下、协议层
  SSLError 与连不上仍是 offline、truststore 缺失时响亮退回；AST 钉不降级 / 只有一处 import / spec 收得进）
  + `tests/test_private_python_transaction.py`（真事务：一次授权供应 + 建代、
  资格未取得时行为不变、offer / 单包计划带下载、重建 / 首装只在带授权时下载（无授权零请求）、离线 safe_stop 不登记代、坏 hash 旧 active 原样、
  下载期间取消无残留、两项目共享一份、有代记着的旧 runtime 不删；`TestCleanMachine` 四条干净机器；`TestRealChain`
  真归档要 `TAVOTTO_PRIVATE_PYTHON_REAL=1`）+ `tests/test_foundation_private_python.py`（FO24 / FO25 / FO26 经产品 HTTP
  入口，进程内 test_client）+ `web/src/components/DependencyPrepareDialog.test.tsx` + `tests/test_mcp_server.py` 的干净机器一条。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 只补受管环境的**基础解释器来源**、安装器仍是 pip（不下载 uv）
- 锁文件是唯一输入、两个 macOS 目标与 `packaging/runtime-lock.json` 同源
- 目录按内容命名不可变 + staging + 真起一次 + `os.replace`，`python_of` 只看最终目录
- 校验先于一切执行（整份 sha256 → 逐成员校验 → 可执行位 → 真起）
- 离线有缓存零请求、无缓存有界 `private_python_offline`
- 联网只有 urllib（TLS 默认、代理只从环境变量）
- 授权绑在计划的 `private_python` 载荷上、重建 / 首装只在带授权时下载
- 取消按消费者、提交点后无效
- 旧 runtime 有代记着（`referenced_base_runtimes`）就不退役
- `enabled` 按 ADR 0064 §四 逐目标翻（例外写进 ADR），`TAVOTTO_PRIVATE_PYTHON` 只是工程逃生门

## 速查表原要点（#815 精简时迁入，原文照搬）

- 只补基础解释器来源、安装器仍是 pip；校验先于一切执行；归档来源包内 → 缓存 → 锁 URL（主地址慢或失败换镜像）、下载/缓存认原锁 SHA，macOS 包内签名派生物另验同 Team 的 app 封条（ADR 0111 修订）；证书按平台原生校验、失败报 `private_python_tls`；`enabled` 全 false 直到目标资格取得
- 版本不合时自动换 Python（ADR 0114 §七，`engine/pyversionfix.py`）也走这里的私有 Python：基础解释器只经 `managedenv.base_pick(within=)` 挑（先系统、后私有，私有的锁里只有一个版本，不在需要范围内就不是候选），下载字节进计划、复用同一条进度通道与取消；只往受管环境另建一代，用户的环境不碰
