# 布局版本、项目文件收纳与文档落盘

> 原文出自 `src/tavotto/AGENTS.md`「布局层（R18）」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_versions.py`、`test_layoutannotate.py`、`test_layout_timeline.py`、`test_document_persistence.py`、`test_package.py`、`test_ai_revert_atomic.py`、`test_project_layout_save.py`、`test_layout_session.py`、`test_layout_recovery_backend.py`、`test_layout_recovery_acceptance.py`、`test_layoutdir.py`；SVG格式隔离与共同打开顺序：`tests/test_chart_documents_v4.py`、`tests/test_layout_session_open_intent.py`、`tests/test_layout_open_intent_http.py`。

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 200
改到: `/api/versions`、`/api/styles`、`/api/package`、`tavottofile/`、`atomicio.py`、`documents.loads_document`、自动保存槽位、`engine/layoutsession.py`、`/api/layout-session`
主题: 布局版本、项目文件收纳与文档落盘 → `layout-versions-and-documents.md`
必守要点: `atomicio` / `project_layout_dir()` 唯一权威（ADR 0120）
-->

- **布局版本**：`/api/versions/<docId>` 系列，快照存项目 `tavottofile/versions/`（旧位置 `layouts/_versions/` 只读兼容，格式见下条「新存储」），
  自动检查点去重 + 滚动清理（保手动裁自动）；恢复=前端 commit（可撤销），
  与「写回原始文件」的 baked 历史完全无关。
  **上限有两条，谁先咬到算谁的**（2026-09-03，issue #221）：条数
  `VERSION_KEEP_TOTAL=120` 与字节 `VERSION_KEEP_BYTES=24 MB`。条数单独用不住
  体积——每条条目里塞的是**整份文档**，于是文件大小 = 条数 × 文档大小，而每次
  追加都要把整个文件「读 → 追加 → 裁 → 整写」（实测 1.16 MB 的文档塞满 120 条
  = 约 140 MB / 单次追加 547 ms）。`_save_versions` 逐条序列化再拼，**量大小与
  写文件共用同一批字节**（分两次序列化的话，削掉的开销会原样回来），拼出来的
  与 `dumps_json({"versions": kept})` 逐字节相同。至少留最新一条。
  **列表可以带「草图」而不带正文**（2026-09-06 审计 T04 补做）：
  `?sketch=<对象数>&sketchText=<字数>` 时每条元信息多一个 `sketch`
  （页面尺寸 + 每个对象的 type/x/y/w/h，面板另带 fileId/fileKind），
  **overrides / 脚本一个字节都不带**。这是前端列表能画缩略图而不退化成
  「一次打开拉 120 份整份文档」的做法——列表端点为了数对象数本来就已经把
  整份文件解析过一遍，草图是那份内存数据的投影（实测 24 MB 预算下
  170 → 183 ms，不需要缓存）。**尺寸由调用方给**：「一张缩略图画几个对象」
  是前端 `components/CanvasThumb.tsx` 的事，Python 侧的
  `VERSION_SKETCH_MAX_*` 只是传输封顶，不是第二份权威。schema 3 按检查点的
  `canvasId` 取那**一张**画布（缩略图画的是一张页面）；页面尺寸取不出来就
  整条不发草图——**「不知道」是独立一档**，编一个 A4 出来的话用户会看到一张
  比例是假的图而没有任何提示。坏文档只赔掉自己那张缩略图，不让整条时间线 500。
- **排版时间线（ADR 0101，2026-09-27）**：节点类型 named / moment / auto / manual 的判据只在
  `app._version_kind`（前端不从 auto + name 自己猜）。**命名节点永不自动清理**：条数上限只数
  未命名节点、`_sacrifice_order` 里没有命名节点；命名节点自己超出 `VERSION_KEEP_BYTES` 时
  **拒绝再命名**（409 `named_budget_exceeded`，写之前判、磁盘零改动），已有的一条不删，
  删名字 / 删节点永远放行。未命名的牺牲顺序：普通自动 → 关键时刻 → 手动。
  **两条条数上限在 `_save_versions` 里跑，每一次写入都过**——不靠调用方记得调
  `_prune_versions`：取消命名、`auto` 开关这类改类别的写入同样会让某一档越过上限（#679）；
  这次调用交回的那一条与最新一条不参与牺牲（`_sacrifice_order` 的 `keep`）。关键时刻是闭集
  `VERSION_MOMENTS`（与前端 `LAYOUT_MOMENTS` 严格同源），**不去重**。节点缩略图存
  `versions/thumbs/<排版 id>/<vid>.<webp|png>`，**不进时间线 JSON**（有没有 = 文件在不在；
  记进 JSON 的话每挂一张图就多一次整写），`_sweep_version_thumbs` 按目录清孤儿、只认
  `_VERSION_ID_RE` 的名字——它在时间线 JSON 提交**之后**跑，连目录都列不出来也只记日志，
  不让已成功的写入回 500（前端一重试就多一个节点，#679）；换缩略图格式先原子写新图、落地后再删旧格式（删不掉只记日志；两张同时在时取较新的那张，新图胜出，#679）；PUT 的 256 KiB 上限卡在读取本身（`_read_body_capped`，
  chunked 请求没有 Content-Length）。列表端点的 `budget` 在文件没超上限时不量 `namedBytes`（缺席，
  不冒充 0）。
- **新存储与首写迁移（ADR 0140，D1b → D2）**：`engine/versionstore.py` 是版本时间线的存储——每版一个
  自描述信封 `<doc_id>.vx/s/<vid>.json` + 小索引 `<doc_id>.vx/index.json`（唯一提交点），追加只写一个
  信封 + 索引，与历史长度无关。`app.py` 的 `/api/versions/*` 全部经 `_Timeline`：
  **读**（`_open_timeline`，不写盘）——`versionstore.has_store` 为真读新存储，否则读旧单文件
  （`_LegacyTimeline`，与迁移同一套校验 `read_legacy_versions`）；响应形状两边逐字段相同
  （`tests/test_versions_store_wiring.py` 同一组操作对拍）。
  **写**（`_timeline_for_write`，版本锁内）——旧文件先迁进新存储（`migrate_legacy`：旧文件**冻结**，从不改、
  不删、不改名；先写迁移记录 → 逐条信封 → 读回校验 → 写索引提交），之后一律写新存储；迁移在索引提交前被打断，
  读侧一直以旧文件为权威，下一次写入重跑到一致。回滚后的旧程序在冻结的旧文件上追加、再升级：迁移记录的 sha 不符 →
  只把迁移点之后新增的条目按 id 去重导入（已在新存储里删掉的不复活、已有条目不覆盖；旧程序的改名 / 删除不回流）。
  **#264**：旧文件读不出来（截断 / 乱码 / 形状不对 / 非有限数）→ 新存储开一份空历史、旧文件原样保留，
  列表响应带 `legacy_unreadable: {name, size}`（只有文件名与大小，不含路径），写入不再 409 卡死。
  新增的响应字段只有：`legacy_unreadable`，以及信封坏的那一条在列表里带 `damaged: true`（只赔掉自己，其余照常；
  取它的正文回 409 `versions_unreadable`）；索引读不出来 / 来自更新的格式同样回 409 `versions_unreadable`，零改动。
  **显式修复**（D3）：`POST /api/versions/<docId>/rebuild` 在版本锁内从信封重建索引，只写新索引、不删任何文件，
  响应带 `added` / `dropped`（见 ADR 0140 §九）。`atomicio` 不对 `os.replace` 做重试（会覆盖外部写入，#1241）。
  **策略只有一处**：`versionstore.legacy_policy`（现行条数 + 24 MB 字节策略，D2 不改语义）与常量 `KEEP_*` / `MOMENTS` /
  `VERSION_ID_RE` / `is_named` / `kind` 是唯一出处，`app` 的 `VERSION_KEEP_*` 等是别名（按 `is` 钉死），新存储经
  `app._version_policy` 调用，上限按调用时刻的 `app.VERSION_KEEP_*` 传入（测试仍可改写）；列表的 `budget` 按
  「旧文件会占的字节」（`_legacy_bytes`）算，与旧实现同值。`app._load_versions` / `_save_versions` 是旧格式读写器，
  **产品代码不再调用**，留作迁移对拍参照与测试造旧文件 / 模拟回滚后的旧程序用（D3 清理）。
  铁律：新索引**绝不与旧文件 `<doc_id>.json` 同名**（旧程序整写会毁掉它）；先信封后索引、删除先索引后信封；
  所有写在 `<doc_id>.versions` 跨进程锁内（迁移也在锁内：并发迁移会把先追加完的版本盖回去），模块内不取锁。
  项目归属旁证（`_project_owner_evidence`）认旧文件也认 `<doc_id>.vx/`。
  看护：`tests/test_versionstore.py`、`tests/test_versions_store_wiring.py`、`tests/test_versions_migrate_on_write.py`。
- **论文样式**：`/api/styles`（`layouts/_styles.json`）；前端按角色映射成
  override / 标注属性一次 commit 应用，绝不写回源文件。
- **项目文件绑定**：`/api/layout-session/project-file/<doc_id>` 与其 reserve、confirm、intent 子路由使用同一工作副本。
  读和 reserve 持自动保存槽位锁，核实际正文修订。confirm 持命名正文锁，复核保存回执和关联票据。
  schema 3 升级到 4 保留原槽位和关联，外部改写槽位后旧修订无法预留新关联。看护 `tests/test_layout_recovery_acceptance.py`。
- **项目包**：`POST /api/package` 的整份排版导出按正文 schema 选号，旧包继续使用原素材 SHA-1 清单。
  `canvas_id` 指定单个画布，`canvas_ids` 指定多选范围。两者只能用一个。选择非空，且每个 ID
  在请求与正文中各出现一次。保留正文画布顺序，当前画布未选时以第一张入包画布为打开项。
  先裁取正文，再从导出副本收集素材、快照和执行依赖，并生成可安装的 v4 包。
  含计算图表的便携包在清单中带 `documentpackage.CHART_PACKAGE_FORMAT`。`/api/package/open`
  按内容分流，`/api/package/inspect` 只核验，`/api/package/install` 校验成员、重放计算图表并独占发布新目录。
  `packagebudget` 定义全部预算。安装仅发布资源，打开已安装的项目时由原文档 writer 提交正文。
- **文档显式引用全质量 Figure 配对（X03，2026-10-15）**：面板 `figureSnapshot` 是版本 1 的闭集
  `{version, sourceId, patchHash, receiptId, snapshotId}`，可选 `executionOwner={script, run_config}`；
  owner 只从已验归档派生、纳入内容 ID，不信客户端自报。导出 wire 字段为 `figure_snapshot`。
  后端 `svgstore.validate_reference` 核闭集、类型与 hash；引用必须与该面板的源和规范化 patch 匹配，
  不从预览或磁盘 current marker 推造。引用指向保存时的 PDF/SVG **同一版本**，包括后来的 PDF-only 导出；
  冷态无当前回执时可按明确引用读档，已知新回执则必须相符（授权边界见 `export-pipeline.md`）。
  **保存先冻结、再单次原子写正文**：命名保存和自动保存都在文档锁内冻结，成功的引用随正文一起落盘，
  不先写一份无引用正文再补写。某来源冻结失败时清掉**本次待保存正文**里的旧引用，返回
  `svg_snapshot_warnings`，文档仍保存（该字段只是后端事实，**前端保存 / 另存为 / 顶栏都不展示**；缺快照到真正导出 SVG 时由 `svg_snapshot_missing` 一句话说明（没有脚本的来源仍报中性的 `svg_source_unsupported`））；成功响应的 `figure_snapshots` 是这次正文实际写下的引用表。
  前端只把响应合回同一项目 / 文档加载轮次且源、patch 与执行代仍匹配的面板，不让晚到的保存响应复活旧引用。
  可信 `figure_snapshot_invalidation` 的实际执行事实、源或 override 改变会清除相关引用（含非当前画布）；
  不能从 HTTP 成功、descriptors 或 ready 猜执行；失败、零图、部分输出、开始后取消也撤该 owner 的旧输出全集，
  未开始的依赖/权限门与取消不撤。owner 按项目内 script + opaque run_config 隔离，未知 native 配置只撤已接纳精确 receipt，不宽清后来重绑定的同名来源。
  纯几何变化保留。实际重跑的失效属于正文变化：走普通 dirty / 自动保存队列，并标脏已绑定的项目文件；不新增撤销条目。
  即使面板当前已无引用，也必须排一笔后续保存，避免前次在途保存把上一轮运行的引用最后写回磁盘。
  只有已落盘保存响应的引用合并可用 `snapshotSeq` 跳过再次保存；执行失效不能共用此旁路。
  实际执行事件先经项目/恢复归属接纳；同 execution ID 只补新增旧 receipt 事实，不反复撤本代新引用；
  增量也只作用首次真实消费的文档安装代，后来主动打开历史文档不重放旧事件。
  在途保存晚回旧 owner/receipt 时拒合并，并按请求之后的新代次排一次纠正保存，不自循环。
- **项目配对存储与不可变 archive**：`engine/svgstore.py` 只有收到应用校验过的 `storage_root` 才使用
  项目 `tavottofile/figure_snapshots/`；缺省仍是数据目录下带 TTL 的缓存，不能把二者混为永久项目资产。
  项目身份可搬迁（不要求旧机器绝对路径相等），源 / patch / 静态原件 hash / 输入改指仍逐项核对。
  `snapshots/` 的内容寻址 ID 覆盖完整来源 identity、执行回执身份及 generation、PDF/SVG 两份字节 hash与可选 owner；
  归档与 blob 读回均核完整性。新运行 `activate` 只撤销旧代 current lookup，**不删除不可变 archive**，
  历史文档的明确引用仍可在其授权条件下读到保存版本；archive 的保留不等于旧图获准冒充当前运行。
  项目资产**没有 TTL，也不为新资产驱逐被引用的 archive**。容量先判再写，`MAX_SNAPSHOTS=256` 数的是
  current 与 archive 元数据**合计**（首次保存一个变体通常占两条），并非 256 个都可同时激活的变体；
  总预算 512 MiB，相同内容的 blob 共用字节成本。`svgstore.save` 满额只拒新增（`SnapshotBudgetExceeded`），
  不动任何已有字节。**满额回收（2026-11-24 维护者裁决，一份用户反馈：同一次运行里每拖一次就多一个
  current 变体，单变体 SVG 约 12 MB，三十来次编辑占满后该项目再也导不出 SVG）**：只有
  `app._save_svg_snapshot` 在拒绝后调 `svgstore.reclaim`，再重试一次。回收单位是**变体**（current 条目
  与它的 archive 共用 blob，一起删）；始终保留：任一已存文档 / 排版版本 / 自动保存 / 本次待写正文里
  以子串出现其快照 ID 的（`app._svg_reference_corpus` 扫项目 `tavottofile/`、旧 `canvases/` 与数据目录
  `layouts/`，不按键名解析，宁多留不误删；版本时间线里**自动检查点不算引用**（维护者同日裁决：每两分钟一条、
  最多上百条，算的话长时间编辑大图会再占满；恢复很旧的自动检查点后导出 SVG 走一句话的重跑提示），命名 / 手动 /
  时刻节点照算，读不懂的版本按原始字节算）、每个来源最新的一个、`RECLAIM_GRACE_SECONDS` 内新写的、
  带输入捕获的 v2 记录。从最旧删到两项预算都回到一半以下；**扫不全（超限 / 读错 / 列不出目录）或删光候选
  也放不下这一对，就一个都不删**，照旧报满；删到一半失败（如 Windows 共享冲突）如实报告已删的数量。
  **扫描到删除持全部文档锁条带**（升序、跨进程，`app._all_document_locks`），与文档 / 版本 / 自动保存的提交互斥；
  本线程正持文档锁（保存时冻结）就改由后台线程回收、这次照旧报满，下一次保存写进去。回收不出空间 5 分钟内不重扫。
  只存在于前端内存、从没落盘的引用不受保护：被回收后导出 SVG 走普通的 `svg_snapshot_missing`。
  磁盘写入沿用锁、受限路径与 `atomicio`，只读项目副本也可核验不可变引用，不因读档创建写锁文件。
  自动捕获 / 保存 / 导出不暗中运行脚本。旧项目无明确引用时，执行源需当前进程已观察的回执，
  否则由用户明确再运行并接纳，不能借 current marker 或 preview metadata 猜旧配对仍是当前版本。
  无明确引用的静态源仍按当前原件精确 hash 授权，见 `export-pipeline.md`；明确文档引用由
  `load_document_snapshot`核原archive完整ref、source/patch、历史静态hash及实际当前remap指纹，
  不要求一份当前原件同时等于所有历史版本。原`load_snapshot`的逐维精确查询不变。
  原图、画布、保存和打包必须消费同一历史PDF/SVG配对；当前普通file资源仍独立核SHA，
  不因历史渲染对存在而声称历史磁盘原件已恢复。项目包打开仍只检视、不自动安装资产。
  看护：`tests/test_svgstore.py`、`tests/test_export_svg.py`、`tests/test_export_request.py`、
  `web/src/store/figureSnapshot.test.ts`、`web/src/store/figureSnapshotInvalidation.test.ts`、
  `web/src/store/projectSave.test.ts`、`web/src/lib/autosave/diskWriter.test.ts`。
- **Figure捕获输入的正式冷存**：`svgstore.save`的私有`captured_input_archive`仅用于项目`storage_root`，
  不塞入公开receipt。有附件才写metadata v2及`input_archive={version:1,revision,graph_size_bytes}`，
  并将完整descriptor绑定snapshot ID；引用和marker仍v1，无附件旧公式/字节保持，不给旧archive补签。
  `svgstore_inputs`只管理同一store内`inputs/graphs/<revisionhex>.json`与
  `inputs/blobs/<sha[:2]>/<sha[2:]>`，复用原guard和atomicio无覆盖发布；不是第二个store或锁。
  图的canonical bytes、逻辑成员预算、资源闭包及受检读取只消费`inputdeclaration`；复制时同流核SHA/size及
  regular/no-follow/起止身份，零字节合法，不先verify再无核copy。receipt revision与显式script/run_config须一致，
  opaque sourceId不推归属。图内原请求字符串不产生本机读权。
  `svgstore.input_store_budget()`是默认累计输入政策入口：单声明沿projectcopy的50,000成员/2GiB，
  累计去重blob另限50,000份/2GiB，单graph与累计graph均64MiB，graph数沿MAX_SNAPSHOTS；
  这是新增输入维度，不改原render 512MiB、metadata 1MiB及旧目录4,096项，也不扩大整包上限。
  准入先核既有typed树全部成员及最终去重预算，输入全部发布后才进入原metadata/current流程。
  输入阶段失败清本attempt成员，旧marker不动；后续immutable archive已提交而entry失败时，必须保其输入，
  不把原多文件store夸成整库ACID。GC从所有archive及仍current entries追引用，不凭marker单独删历史输入。
  输入暂存名消费atomicio原`<目标名>.<pid>.<序号>.tmp`权威。持原guard的mutation在准入前只回收typed目录内
  合法目标对应、regular/no-reparse且身份未变的中断tmp，再按实际已提交记录清理完整无引用孤儿；
  不需第二锁、PID租约或时间阈值。只读检视不忽略、不删除半成品；未知名字和链接继续拒绝。
  `load_input_archive`按完整历史ref只读，其他load/inspect在有附件时核全闭包；full inspect也核孤儿成员，
  输入总量单列`inputs.total_bytes`，不喂入PDF/SVG解析器。无TTL、无原源回读、不授执行权，返Path仍非租约。
  app的执行源、明确运行后自动捕获与静态PDF/SVG绑定，在实际ExecutionReceipt仍在手时以私有keyword
  将附件交给同一`_save_svg_snapshot`；FrozenSource继续只携公开receipt，不把Path/graph塞进渲染wire。
  同receipt的旧v1缓存不能阻挡本次实际附件生成独立v2引用，旧archive不覆；已有同graph附件或没有新附件才沿原早退。
  `_package_svg_assets`从正式load或文档显式引用reader取得已核附件并完整转交staging save，复制时再核实际流，
  不回读当前原文件、不重跑脚本。无附件不新增下游keyword或响应字段，原best-effort保存/严格显式引用边界保持。
  应用接线与资源包核验不等于声明UI、引用搬迁或安装已完成。看护：
  `tests/test_inputdeclaration_resources.py`、`tests/test_svgstore_inputs.py`、`tests/test_svgstore_input_archive.py`。
  应用接线看护：`tests/test_svg_input_capture_handoff.py`、`tests/test_svg_input_cold_staging.py`、`tests/test_svg_input_save_e2e.py`。
- **迁移只归档，不授当前执行权**：`svgstore.save(archive_only=True)`只用于显式项目store，
  与activate互斥；沿原锁、预算及发布链写不可变档案，不写entry/marker，缺省行为不变。
  `packagerelocation.prepare_relocation`消费活跃Prepared与原核验权威，仅在data_dir自有暂存准备
  完整oldRef→newRef和全部正文位置；保原序patch、receipt、配对字节及捕获图。新根整份规则
  只经`inputremap.fingerprint_rules`生成一个指纹，调用者安装时须与实际设置核对。多个旧ref
  可收敛为一个新ref，映射不丢行，captures集合从新store重算。历史输入按选中ref惰性物化，
  同时至多一份，经原freezer在进入/正常退出核同一事实；script影子与项目数据角色分开。
  publication_files是核闭合成员后的受检流计划，排除锁及临时view；再次复制仍核实际字节。
  不写最终目录、正文、registry、默认运行配置或机器授权，不把历史view当当前运行输入。
  看护：`tests/test_svgstore_archive_only.py`、`tests/test_package_relocation.py`、
  `tests/test_package_relocation_e2e.py`、`tests/test_svg_document_snapshot_sources.py`。
- **项目文件统一收纳在项目内的 `tavottofile/`（2026-08-17 定版）**：命名画布
  布局直接放 `tavottofile/`，导出默认 `tavottofile/export/`（settings.export_dir
  可覆盖；建不出来退回数据目录，测试读响应里的 export_dir 而不是猜路径），
  布局版本历史 `tavottofile/versions/`。**这条规则的唯一出处是
  `project_layout_dir()`**，`project_status()` 用 `document_dir` 把它交给界面
  （「另存为」那一屏要回答「存到哪」，审计 T04）——前端自己拼
  `<项目>/tavottofile` 抄不到下面这两条分支。旧位置（项目 `canvases/`、项目同级
  `<项目名>-exports/`、数据目录 layouts/ 与 layouts/_versions/）只读兼容、
  合并列出，重名以 tavottofile 为准；**素材扫描的 EXCLUDE_DIRS 必须含
  tavottofile**，否则导出成图会混进素材面板。autosave / styles 等
  跨项目或内部机制仍留在数据目录。
- 项目文件绑定按项目和工作副本 id 定位。会话接口 `/api/layout-session/project-file/<doc_id>` 的 GET 与
  POST `/reserve` 在同一槽位锁内读取磁盘修订。POST `/confirm` 在命名文件锁内经与 GET 共用的
  `_layout_read_source()` 解析实际来源（规范位置 → 旧项目 `canvases/` → 数据目录），复核该文件修订。
  读取与确认使用 `contained_path` 返回的实际路径。解析后超出对应项目根或数据根、或落在不同文档锁带
  的候选按不存在处理；列表也跳过这些候选。票据中的保存目标仍是项目规范位置，提交时再核对仍有效的票据。
  DELETE `/intent/<sequence>` 只取消相应的待确认意图。看护：`tests/test_layout_project_file_http.py`。
- **单一存储：schema 4 与 schema 3 同一套目录 / 列表 / 版本历史（#1920 合同，ADR 0182 §3）**：
  正文 `schema` 号是唯一区分——命名保存、自动保存槽位、版本时间线、项目包与「打开」列表
  都不按格式分叉，没有 `documents/v4` 命名空间、没有第二套文档端点或会话域。schema 4 只表示
  「这份项目里有计算图表」：没有图表状态时仍写 3（前端 `buildProject()` 按正文内容选号）。
  `documents.validate_document` 按号分派——2 / 3 走原骨架判据，4 交给
  `validate_chart_document`（来源附件身份在同一入口校验）；保存、自动保存、槽位探测、
  恢复候选、版本节点与教程校验都调这一个入口，不另设判据；项目包按同一
  `SUPPORTED_SCHEMAS` 集合准入，schema 4 的 `chartSource` 随包封存。
  带格式标记的包在用户确认安装后将附件落入目标项目的 `chart_sources/`。首次给既有文档加入计算图表是
  **原地升级**：同一 documentId、同一文件 / 槽位 / 时间线，正文提交为 schema 4，既有历史节点保留；
  升级前用整份项目时间线节点做备份（`takeProjectCheckpoint` 原语已就位），备份没落定不得继续写图表。
  `tests/test_chart_document_upgrade.py` 看护后端的同一时间线与来源冻结失败时的写入边界。
  `web/e2e/chart-document.spec.ts` 从桌面绑定入口验证备份拒绝和之后的保存恢复。
  版本节点正文按 schema 分派：
  2 是单画布检查点，3 / 4 是整份项目；恢复整份项目节点换的是同一 documentId 的全部画布。
  无项目时已有冻结附件经 `documentassets.load_source` 核验，并以完整场景节点索引经
  `chartmodel.verify_scene` 核绑定后可直接保存，不起项目 worker。
  命名排版按实际读到的目录选附件根；槽位恢复与读取按同一次读取的正文 revision 核 owner 新鲜度，
  旧 owner 待核对时用本次请求的项目上下文，不让旧项目中的同摘要附件掩盖缺失。附件缺损在
  恢复列表与启动恢复中保留 `chart_source_mismatch` 原因。包导入先校验正文，再逐面板核完整引用，
  仅 blob 写入按摘要去重。损坏 ZIP 附件（含 CRC、DEFLATE、LZMA）进入缺失清单，`verified_chart_sources` 只列已核实引用。
  看护：`tests/test_chart_document_upgrade.py`、`tests/test_package.py`。
- **目录派生唯一权威 `engine/documentformat.py`，守卫收紧到每一级**：`named_dir` / `autosave_dir` /
  `versions_dir` 是命名文档、自动保存槽位与版本时间线路径的唯一出处；调用方传
  `project_layout_dir()`（项目 `tavottofile/`）或数据目录 `layouts/`，不得自己拼。schema 3 / 4
  共用同一组派生（函数已无格式参数）。从权威根开始，根本身及每个自有子目录都过 `_directory`——
  不是目录、`is_symlink()`、`resolve()` 与「父目录 + 名字」对不上（符号链接 / 目录联接，包括仍指向
  同一项目内部的）一律 `layout_outside_project`；未打开项目时的 `layouts/_versions` 旧派生同样过
  这道守卫，不再有绕过守卫的旧分支。读侧不建目录，只有 `create=True` 才逐级创建。
- **文档类落盘只有一份实现：`engine/atomicio.py`（ADR 0023，2026-08-29 定版）**。
  tmp → flush → **fsync 文件** → `os.replace` → fsync 目录 → 失败清 tmp +
  抛 `AtomicWriteError(code, …)`；序列化走 `allow_nan=False`，
  **NaN/∞ 在碰磁盘之前就被拒**（写出去的 `NaN` 不是 JSON，浏览器
  `JSON.parse` 读不动，表现为"这份文档打不开"而文件看着好端端的）。
  新增写入点一律调它，**再抄一遍 tmp+replace 视为回退**。
  schema 判据同理只有 `engine/documents.py` 一份。
  收纳目录里 Tavotto 自己的文件（现只有 `_styles.json`）由
  `RESERVED_DOCUMENT_FILENAMES` **枚举**——不要改成「`_` 开头」的前缀规则，
  画布名净化会把 `（图一）` 变成 `_图一_`，前缀规则会把用户的文档藏起来。
- **排他目录发布**：`atomicio.publish_directory_if_absent`仅接同父不同名的真实自有目录，
  拒symlink/reparse；调用方先受检复制并同步各文件/子目录，叶子再同步stage、复核源身份，
  委托原排他rename，最后同步parent。默认文件发布调用/IO不变；POSIX目录不尝试硬链接，
  不回退覆盖式rename。碰撞保原FileExistsError，真实故障沿AtomicWriteError；parent同步失败
  可能已发布，调用方须依目录身份保留目标/回执，不能递归伪回滚。该叶子不复制或清理目录。
- **读侧也有一道非有限数闸：`documents.loads_document()`**（2026-09-03，
  issue #222）。写侧挡住的只是**我们自己写出去的**那份；外部工具往
  `tavottofile/*.json` 写一个 `NaN` 之后，Python 的 `json.loads` 照读不误，而
  每一份经过后端交给浏览器的字节都会在 `JSON.parse` 上炸掉。**读文档的 JSON
  一律走它**，新增读取点别用裸 `json.loads`。消费点四个拒（命名画布 GET /
  自动保存 GET / 版本时间线 / 项目包里的 layout.json），两个**有意**只当
  「读不出来」（`document_summary` 的契约就是读不出来 → `None`，它的两个调用方
  都不能抛；`_autosave_newer_than` 是旧前端的兜底，不能因为一个坏槽位把用户
  锁死）。`DocumentError` 是 `ValueError` 的子类——`except ValueError` 会把这道
  闸整个吞掉，`_load_versions` 里单独 re-raise 就是为这个（吞掉的后果不是
  少显示几条：下一次创建检查点会在空列表上整份写回）。
- **「另存为」与自动保存共用同一份冲突判据**（2026-09-03，issue #222）：
  `POST /api/layouts/<name>?base_revision=…` 走 `_revision_conflict` +
  `REVISION_ABSENT` + `_external_change`，**不许写第二份**。锁是
  `_document_lock(path)`（按落盘路径，自动保存 / 另存为 / 槽位清理共用，
  **不可重入**）。GET 交出 `X-Tavotto-Revision` 且不用 `send_file`
  （句柄会在 Windows 上挡住下一次 `os.replace`）。
- **锁带与判据的唯一出处是 `engine/doclock.py`**（2026-11-25，ADR 0208 第 2 期）：`DocumentLock` / `lock_stripe` /
  `REVISION_ABSENT` / `revision_conflict` 从 `app.py` 搬进引擎，`app.py` 的 `_DocumentLock` / `_lock_stripe` /
  `_revision_conflict` / `REVISION_ABSENT` 只是别名（等锁上限仍读 `app.DOCUMENT_LOCK_TIMEOUT_S`）。插件的排版写入口
  （`engine/layoutannotate.py`）与桌面保存是两个进程写同一个 `tavottofile/<名>.json`，**必须用同一把锁、同一个判据**，
  不许在插件侧另写一份。Agent 写入（加标注 0208、编辑补丁 0212）写前留撤销副本（`state/agent-undo/`），撤销只在文件还是那次写下的那一份时恢复。
  `GET /api/layouts/<名>/agent-additions?base_revision=` 只读：从基线到磁盘修订号的每一步都是 Agent 写入、画布以外与画布上
  `objects` / `layoutGroups` 以外的键都没变时才回 `available: true`，并给每张画布的对象差（新加 / 改前改后 / 删前 / 两份 id 顺序 /
  布局组前后；判据在 `layoutannotate.agent_additions`）。桌面拿它做**字段三方合并**（`web/src/lib/agentMerge.planAgentMerge`：
  Agent 改过的字段桌面还是基线的值、删的对象桌面没改过、Agent 重排时桌面没重排、布局组桌面没动，才并），不自己判链。
- **⌘S 写回项目里绑定的排版文件（ADR 0096，2026-09-26）**：同一个端点
  `POST /api/layouts/<name>?target=project`，**不加端点**。这一档必须开着项目
  （`current_ctx()`，否则 409 `no_project`——不许静默退回数据目录）；冲突判据、锁、
  原子写与另存为一字不差（`_revision_conflict` / `_document_lock` / `atomicio`）。
  开着项目时（含另存为）落点只能在当前项目的 `tavottofile/` 下：`_project_layout_target`
  拒两种符号链接逃逸（`tavottofile/` 解析后不在项目根内、目标文件本身是链接）→
  400 `layout_outside_project`；只读卷 / 无写权限（EROFS / EACCES / EPERM）→ 403
  `layout_read_only`，磁盘满照旧 atomicio 的通用映射。响应带 `name` / `file`（相对项目根），
  GET 开着项目时带 `X-Tavotto-Layout-File`（⌘S 会写到哪，百分号编码）——界面原样说，不自己拼。
  **自动保存仍只写数据目录的槽位**，不写项目文件。
- **排版的目录形态（ADR 0211 第二期，`engine/layoutdir.py` 是唯一出处；写入端默认开）**：`tavottofile/<名>.tavotto/layout.json`
  是当前权威正文，旁边的 `<名>.json` 是**占位**（`{"schema": PLACEHOLDER_SCHEMA, "tavotto_layout_dir": "<名>.tavotto"}`，旧版据 schema 判
  「来自更新的 Tavotto」）。目录里还有 `package_manifest.json`（容器版本、工作副本 docId、`layout_revision` 提示、占位与留底修订号；
  第三期 `.tavotto` 容器骨架）与 `legacy/`（迁移留底、覆盖时两边都留）。规则：
  ① **锁键、会话绑定的 `file`、`X-Tavotto-Layout-File` 永远是逻辑路径 `<名>.json`**（锁带只看文件名，用 `layout.json` 当键所有排版会共用一条）；
  **修订号永远是当前正文那份字节的 hash**，清单里的 `layout_revision` 只是提示。② **所有读 `tavottofile/*.json` 的地方都要认占位**：
  列表 / 读取 / 冲突摘要 / 会话绑定确认 / 插件与 Agent（`layoutannotate`）/ `runtimeasset.saved_layouts_use_stem` / `tutorial.saved_layouts` 经 `layoutdir.locate()` /
  `list_layouts()` / `is_placeholder()`，不自己拼 `<名>.json` 当正文读；`_svg_reference_corpus` 是递归扫描，天然覆盖目录形态。
  ③ **任何写入口都不许把正文写在占位上**（`app.api_layout_save`、`layoutannotate.write_canvas` / `undo` 都经 `layoutdir.write`）。
  ④ **迁移只在写入时发生、与那次保存分开**：同级暂存目录备齐（`layout.json` = 旧文件同一份字节、留底、清单）→ 整个目录一次发布 →
  **最后**原子地换占位 → 再做这次保存；中断后两边正文逐字节相同（PENDING / DIR），下一次写入续完。「真 `<名>.json` + 目录」
  按清单里的留底修订号分：相等 = 迁移中断（PENDING），不等 = 旧版覆盖了占位（CONFLICT，当外部修改：读给外来的 `<名>.json`、409 的
  `revision` 与明确覆盖的基线是同一份；覆盖时外来的与被取代的 `layout.json` 都留进 `legacy/`）。⑤ 打开 / 列出 / 读取一个字节都不写。
  ⑥ 开关 `layoutdir.WRITER_ENABLED`（**PR 3 起默认 True**；环境变量 `TAVOTTO_LAYOUT_DIR_WRITER=0` 应急关、`=1` 强制开）只管**创建与迁移**；已是目录形态的排版无论开关都写进目录。要对拍改造前行为的用例显式关开关。
  ⑦ 守卫：`<名>.tavotto` 目录 / `layout.json` / 清单是链接 → 400 `layout_outside_project`；目录名只差大小写 / Unicode 形式 → 409
  `layout_name_collision`；清单容器版本比本构建新 → 只读（409 `layout_dir_too_new`）；Windows 保留名 / 末尾点或空格 / 超长 / 同名普通文件占着
  目录名 → 退回 `<名>.json`。留底的只读位只在 POSIX 设（Windows 上只读属性会让整夹删除失败）。
- **自动保存写进项目（ADR 0211 第二期 PR 2，开关后面）**：`PUT /api/autosave/<id>?project_write={"name","base"}` 在槽位（本机崩溃缓冲）**写成之后**、
  锁外调 `app._autosave_into_project`（文档锁不可重入，条带可能相同）。只有前端明说要写、开关开着、开着项目且归属是它、文档有内容（空白排版不建目录）时才写，
  其余响应里没有 `project_layout`（与改造前逐字相同）。结局 `saved` / `external_change`（不覆盖、带 `revision` 与摘要）/ `read_only` / `busy`（瞬时失败，已退避重试，**不判只读**）/
  `skipped` / `refused` / `failed`。判只读与瞬时在 `layoutdir.classify_write_failure`（POSIX：`EROFS` / `EACCES` / `EPERM` = 只读；Windows：`EACCES` / `EBUSY` / winerror 5·32·33 = 瞬时，19 = 只读）；
  暂存目录 `mkdir` 直接抛的 `PermissionError` 也要分档。冲突基线：绑定的修订号；本机绑定丢了（挪走）则对清单 `doc_id` 且清单 `layout_revision` 提示对得上才算「还是我写的」。
  `project_status().autosave_into_project` 告诉前端开关；候选 `project-history` 带 `work`（`find_by_doc_id` 唯一才认，两份目录记着同一个 docId = 不猜）。
  R 样式写回沿用同一个逻辑排版与本机恢复槽位。恢复脚本时，只有排版内容仍与写回结果相同才允许恢复，其中自动保存刷新 `updatedAt`
  不算一次内容编辑。已存在的备份仍可按原先的精确修订号恢复。
- **写前判冲突读修订号用 `atomicio.existing_revision()`，不用 `content_revision()`**（#674 评审 P1）：
  后者把「不存在」与「读不出」（mode 000、被别的程序独占）揉成一个 `None`，而 `_revision_conflict`
  对 `None` 的解释是「被删了，放行重建」——一份读不出却换得掉的文件会被闭眼整份覆盖。
  `existing_revision` 只有 `FileNotFoundError` 才回 `None`，别的 `OSError` 抛出，调用方回 409
  `revision_unreadable`、一个字节都不写。另存为 / ⌘S（`api_layout_save`）与自动保存 PUT 两处都走它；
  `content_revision` 只留给「报告当前修订号」这类不据以写入的读。
- **自动保存槽位有磁盘兜底上限**（2026-09-03，issue #221）：
  `AUTOSAVE_KEEP_SLOTS=64` / `AUTOSAVE_KEEP_BYTES=64 MB`，写完之后在锁**外**
  跑 `_prune_autosave_slots()`，按 mtime 从旧到新删，永不动刚写的那一份，
  删之前在该文件自己的锁里重新 stat 一次。~~这是兜底不是主路径：主清理在
  前端（被 `tavotto.docIndex` 的 12 条挤出去的槽位会被 DELETE 掉）~~——**2026-09-29 起（#715 PR-B，
  ADR 0108（`docs/adr/0108-desktop-stable-origin-and-backend-session-state.md`）§三）这是唯一的清理路径**，前端不再按本机索引删磁盘；参与清理的只有**记着归属**的槽位
  （见下条），各项目「上次开着的」那一份永不删，**没有归属的旧槽位在找回入口（PR-C）上线前一个都不删**
  （它们多半正是换了 origin 之后界面上找不回来的排版）。
  同一次清理顺带跑 `atomicio.reap_orphan_tmps()`（QA 2026-09-24 SCI-05-B2）：
  进程被杀在 `os.replace` 之前留下的 `<doc>.json.<pid>.<n>.tmp` 不以 `.json`
  结尾，上限永远数不到。判据是**年龄 + pid 已死**——一小时内一律不碰、pid
  还活着的留到一天后（pid 复用 / Windows 量不了存活）；只认 `_next_tmp` 起的
  名字，命名与判据同在 `atomicio`。
- **会话状态以后端为准（2026-09-29，#715 PR-B，ADR 0108（`docs/adr/0108-desktop-stable-origin-and-backend-session-state.md`）§三；2026-10-11 文档恢复可靠性修复重写了读取、last 语义、锁与提交顺序，ADR 0120（`docs/adr/0120-document-restore-verdict-and-recoverable-last.md`），见下）**：`engine/layoutsession.py`（纯标准库）
  是 `data_dir()/state/layout-sessions.json` 的唯一读写方（`state_path()` 是位置的唯一出处）。内容：
  `projects{<normalize_path_identity(项目路径)>: {last, prev, pending}}`、`no_project{...}`（没开项目那一组）、
  指针形状都是 `{doc_id, name, at}`；`owners{槽位 doc_id → 项目键 | null}`（`null` = 确认过写它时没开项目；没有这条 = 不知道，两档）；
  `owner_revisions{槽位 doc_id → 记归属那一刻正文的 revision}`。`version` 仍是 1（新字段是增量，不升级、不碰正文 schema）。
  #674 的 `bindings` 未进 main，本文件暂不带。**不能放**在 `_autosave/`（清理按文件名扫）、`layouts/`、
  项目 `tavottofile/`（会随项目拷到别人机器上）。
  - **读取结果四档**（`_read()` 回 `(state, status)`，`GET /api/layout-session` 的 `index`）。**这一档替代了旧合同
    「读坏了（不是 JSON / 形状不对 / 非有限数）当成空的，下一次写整份替换」**——那条把「文件不存在」「读不动」
    「字节坏」「来自更新版本」「某个无关字段是 NaN」全部当成首次空状态，下一次普通写入就把一份可能完整、
    可能更新的文件整份抹掉：`missing`（不存在，首次空）；`ok`（逐字段清洗：坏字段丢、其余保留，**未知顶层键与组内
    未知键原样保留**，非有限数的字段丢弃；NaN 用标准 `json.loads` 接受，不再整份作废）；`recovered`（字节坏，原字节先存
    `state/layout-sessions.corrupt-<ms>-<sha256 前 12 位>-<primary|bak>.json`——**按内容命名**，主文件与 bak 同一毫秒里字节不同也不会互相替换；
    相同字节只存一份、写完读回核对相等才算保存成功、最多留 3 份且不裁本次加载存下的——再用 `layout-sessions.json.bak`，
    那是每次成功写主文件后同 payload 再写的一份）；`degraded`（读失败拿不到字节 / 字节坏且无可用 bak / `version` 比
    `FORMAT_VERSION` 新）。读失败与未来格式**拒绝一切写回**——**未知 `version` 永远不用 v1 覆盖**，这条对 `.bak` 同样成立：主文件坏而 bak 是更新版本写的、主文件不在而 bak 是未来格式或读不动、
    bak 存在却读不动，都按只读处理（正文照存，`metadata:"failed"`）；坏 bak 的字节同样先留副本、留不下就拒写；导出默认值文件来自未来 / 读不动时也不整份替换（503）（`SessionStateUnavailable`，是 `OSError`）：拿空状态覆盖一份
    可能完整的文件，就是把一次读故障变成永久丢数据；字节坏的那种原字节已备份，写入放行。degraded 时槽位清理一个都不删
    （不知道谁受保护就当都受保护）。备份都在 `state/`，不在 `_autosave/`。只读路径（`read_status` / `read_readonly`，
    候选发现与 `/owner` 用）**不写任何东西、不拿锁**（主文件只被整份原子替换，读到的永远是完整的一份）。
    Windows 上普通读句柄可短时挡住替换。会话账本写入在原会话锁内对共享冲突有限重试；
    一直占用时保留旧账本并返回既有失败。回归见 `tests/test_windows_regressions.py::test_session_save_with_open_reader`。
  - **`last` 只指向可恢复的正文**（R3）。每组三个指针：`last`（durable）、`prev`（上一份 durable，容量 1）、
    `pending`（最新的打开意图但槽位还没有有效正文，容量 1，**不替换** durable last）。`PUT /api/layout-session/last`
    在槽位的 `_document_lock` 里验「槽位文件在、能读、过 `loads_document` + `validate_document`」（`_slot_recoverable`）再调
    `set_last(..., slot_ok=)`：通过 → durable（`prev ← 旧 last`、`last ← 新`、同一份的 pending 清掉），回
    `{ok, last, state:"durable"}`；不通过 → 只写 pending，回 `{ok, last:<durable 或 null>, pending, state:"pending"}`。
    **pending 只是「最新的、还没 durable 的意图」**：任何更晚的 durable `set_last(X)` 都清掉本组 pending（不管它指着谁），
    否则 A→B(pending)→A(durable) 之后 B 迟到的首次保存会晋升过期的 pending、把 last 顶回 B。
    **durable `set_last` 总是前进 `at` 并写盘，哪怕 (doc_id, name) 没变**：`at` 是前端判「谁的打开更晚」的排序令牌，再次明确打开
    同一份排版必须让它严格前进（`max(now_ms, 本组 last/pending 的 at + 1)`，同一毫秒、时钟回拨也一样），否则别的 profile 里还悬着的
    pending 会被当成更新的而翻案；`prev` 不动、pending 清掉。晋升（`commit_slot`）同样严格前进。「同值不写」只留给每次保存都调的
    `record_owner` / `commit_slot` 的归属部分（以及同值的 pending 意图）；前端自己对每帧推送去重。
    **验证到发布到底串行了什么**：验槽位 + `set_last` 在槽位的 `_document_lock` 里（**只在本进程内**互斥），所以本进程的清理 /
    DELETE 删不掉验证与发布之间的槽位；**别的进程**（共用数据目录）不持这把锁，所以发布时 `set_last` 在**跨进程会话锁**里
    再调一次 `slot_check`（app 传的只 stat 回调：文件还在、`(mtime_ns, size)` 与验证时一致），不是 → 只记 pending。
    所有槽位删除（`DELETE`、清理的 `remove_slot_unless_protected`、教程重置的 `delete_slot`）都把 unlink 放在跨进程会话锁里，
    于是「删」与「发布」被同一把跨进程锁串行：要么发布先到（删除方在锁里重判保护，删不掉），要么删除先到（发布看到槽位没了，记 pending）。
    没有新增锁；`slot_check` 不解析正文、不取文档锁。验证（读整份正文）本身仍在会话锁之外，所以内容被别的进程**改成另一份有效正文**
    不在这里拦（签名变了会降级为 pending）。
    旧前端的正常顺序是「先 PUT last、再首次自动保存」：early PUT 只记 pending，**首次正文落盘成功的那个提交**
    （`commit_slot`）把匹配的 pending 晋升为 last——不留悬空 last，也不靠前端记得补一次。`last` 对旧前端仍是 `{doc_id,name,at}`。
    **不要**只在 `set_last` 里「文件不存在就拒绝」：那会让旧前端的 early PUT 永远失败又不补记。
    `GET` 回 `{last, prev, pending, index}`，三个指针回之前都按 owner 冲突过滤；`prev` / `pending` 指着的槽位不在时照常回。
    逐指针在槽位文档锁内重读会话状态和正文 revision；指针换槽位就释放旧锁、重试新槽位（连续变动时报
    `index: degraded`）。旧记录没有 `owner_revisions` 时也不能拿 F 的旧归属快照拼上 G 的新正文 revision。
    清理保护 = 各组 `last` + `prev` + `pending`。
  - **owner 与正文按同一个顺序提交**（R6）。`PUT /api/autosave/<id>` 在**同一把 `_document_lock(p)`** 里：判冲突 → 写正文 →
    读 revision → `commit_slot(doc_id, key, revision)`（记归属、记 `owner_revisions[doc]=revision`、晋升 pending）。
    以前归属在锁外记，F/G 两个项目同 docId 交错保存时旧请求的归属回调能晚于新正文落地、把归属改回旧项目（A24）。
    **锁顺序全局固定：槽位文档锁 → 会话锁**——自动保存、DELETE（先文档锁再 `forget_documents`）、清理
    （`remove_slot_unless_protected`）、`PUT last`（验槽位 + `set_last`）、教程重置（`forget_project` + 删槽位）都按它；会话锁内不读
    任何正文、不调需要文档锁的函数，要槽位 revision 的判据由调用方在锁外算好传进来。`_document_lock` 不可重入，别在持锁时再取别的路径的锁。
    响应 `{ok, saved_at, revision, metadata}`：`metadata` = `"ok"` / `"failed"`（会话状态写不进去或读不到可信状态）/
    `"owner_unknown"`（pj 已失效，按保数据合同照写正文，归属不知道、不记、不晋升）。**元数据失败不让这次保存失败，
    revision 一律如实回**（客户端据此推进基线，不会误以为正文没写进去）；下一次保存补记。**这不是跨文件崩溃事务**：
    进程死在「正文已落盘、元数据未提交」之间时，靠 `owner_revisions[doc]` 与槽位当前 revision 对不上来识别——
    该归属是**待核对**（`owner_is_stale`），处理**不对称，安全优先**：① `set_last` 里待核对**不解除**冲突——记录说是别的项目的，
    正文被外部动过也不能让另一个项目认领（409 `layout_foreign`）；② `view_for` / `last_for` 对**任何**项目（含老主人）都不回待核对的指针，
    不自动恢复未核对的内容；③ `/owner` 回 `{owner:"unknown", evidence:null, verified:false}`，不再往下翻旁证；
    ④ 候选发现里它对每个项目都只出现在 `scope=unknown`（用户可「恢复副本」）、绝不在 `scope=project`。
    **没有 `owner_revisions` 的旧记录（含 scalar owners）按现状信任**——兼容边界，不是保证。比较 revision 在会话锁外读文件。
  - **槽位文档锁也是跨进程的**（2026-10-11）：`_document_lock(path)` = 64 个条带，每个条带 = 进程内线程锁 +
    `state/doclocks/<条带>.lock` 上的文件锁（与会话锁共用 `layoutsession.acquire_file_lock`）。两个后端进程共用一个数据目录、
    从同一个 `base_revision` 保存同一个 doc id 时，「判冲突 → 写正文 → 读 revision → `commit_slot`」是同一个原子段，
    恰好一个成功、另一个 409，归属与 `owner_revisions` 对着最终正文（否则 F 会把 G 的正文 revision 记成自己的）。
    条带下标 = `zlib.crc32(NFC+casefold 后的文件名)`（组合 / 分解写法在 macOS 上是同一个文件）：**不能用 `hash()`**（每个进程盐不同），也**不能用整条路径字符串**（符号链接别名 / 大小写不同的写法
    会让两个进程选到不同的锁）；锁文件（会话锁与条带锁）都在**数据目录 realpath** 下的 `state/`，别名写法打开同一个文件。自动保存 / 另存为 / ⌘S / 槽位清理 / DELETE / `PUT last` /
    教程重置共用这套条带；**没有任何一条路同时持两个文档锁**（不可重入；清理一次只处理一个槽位），
    顺序全局是 文档锁 → 会话锁。等不到（30 s，要大于持锁方的合理停顿）抛 `SessionStateUnavailable`，
    `@app.errorhandler` 回 503 `session_unavailable`，此时一个字节没写；清理里等不到只是这次不清它。锁文件打不开
    **失败即关门**：锁文件打不开、文件系统拒绝咨询锁（ENOLCK / EOPNOTSUPP / EINVAL）也抛 `SessionStateUnavailable`，不退回只有线程锁。
    真两进程回归 `tests/test_layout_recovery_backend.py`（POSIX）；Windows 的 `msvcrt` 腿只有 CI 验证。
  - **版本时间线的互斥也是跨进程的**（审计 D0，2026-10-20）：`/api/versions/<docId>` 的创建 / 改名 / 复制 / 删除 / 缩略图都是
    「读整份 → 改 → 整写」，原来只被进程内 `threading.Lock()` 保护，两个后端进程共用数据目录时后写的整份盖掉先写的（两边都 200）。
    现在统一经 `_versions_lock(doc_id)` = 复用 `_document_lock`，锁名取 `<doc_id>.versions`（**不用 `<doc_id>.json`**：条带只看文件名，
    用 `.json` 会与同一文档的自动保存共用条带，版本追加几十 MB 的读写期间自动保存被堵）。不可重入，时间线端点持锁期间不取别的文档锁 / 会话锁；
    等不到（30 s）→ 503 `session_unavailable`，历史零写入。版本 id = `v<毫秒>-<6 位随机进程区分段><序号>`（仍匹配 `_VERSION_ID_RE`），
    并在锁内对已有 id 核重名（`_fresh_version_id`），撞了就重取、不覆盖。**这只修丢更新；整份写回的存储形状（#263）问题仍在。**
    回归 `tests/test_versions_multiprocess.py`（真两进程 POSIX；Windows 的 `msvcrt` 腿只有 CI 验证）。
  - **`/owner` 与候选发现读的是一致的快照**：两者都在**槽位的文档锁**里同时读会话状态（owners / owner_revisions / status，只读、不拿会话锁）
    和槽位正文——别的项目的保存（正文 + `commit_slot` 都在这把锁里）插不进两次读之间，否则会拿 G 的新正文去对还没有 G 归属的旧状态，
    把别人的槽位报成 this。`/owner` 回的 `revision` 就是这份快照里正文的。候选发现**按条目**各取自己的槽位锁、各读一次状态
    （页级快照做不到：它在条目被改写之前读的）；一页最多 `limit` 次短暂持锁。`/owner` 锁等不到回 `unknown`（`revision:null`），
    候选等不到整页回 503 `candidates_unavailable`——都不猜。这两个只读端点因此会建（空的）锁文件，锁文件是互斥基础设施不是状态。
  - **教程副本的发布与清理意图标记也是跨进程串行的**：`engine/tutorial.ensure_tutorial_copy` 在 `state/tutorial.lock`
    （`layoutsession.acquire_file_lock`，30 s）里跑。两个进程同时首次打开 / 重置教程时，副本 rename 与共享标记
    `state/tutorial-cleanup-pending` 的写入 / 失败回滚必须串行，否则一个进程发布后退出、另一个进程 rename 失败的回滚分支会把对方
    留下的共享标记删掉，下次打开就漏掉旧固定 ID 槽位的清理。拿不到锁回 409 `tutorial_locked`，绝不在无锁时继续。
  - **跨进程文件锁**（C2）：模块锁 `_LOCK` = 进程内线程锁 + `state/layout-sessions.lock` 的文件锁（POSIX `fcntl.flock`、
    Windows `msvcrt.locking`，纯标准库，非阻塞 + 10 ms 重试），多个进程共用一个数据目录时读改写不丢更新；拿不到（5 s）抛
    `SessionStateUnavailable`。**锁文件打不开 / 文件系统不支持咨询锁（网络盘等）时同样抛它，绝不退回只有线程锁**（会静默丢更新、互相覆盖）；
    每个进程只记一次日志。**数据目录所在文件系统不支持咨询锁 = 不支持的部署**：保存会可见地 503 失败（前端显示保存失败并保留本机崩溃副本），
    清理跳过、会话读回 `index:"degraded"`，而不是冒静默覆盖的险。导出默认值
    （`export-defaults.json`）不在这次范围，仍只有线程锁。`tests/test_layout_recovery_backend.py` 有真两进程交错回归（POSIX 跑过；
    Windows 的 `msvcrt` 那条腿留给 CI，本机未验证）。
  - 端点：`GET /api/layout-session`、`PUT /api/layout-session/last` 按 `_request_ctx()` 认项目（指名不存在的
    项目 409、没有项目 = `no_project` 组），回给前端的只有 `{doc_id, name, at}`、不带路径；会话状态写不进去 `PUT last` 回
    503 `session_unavailable`；导出默认值
    `GET/PUT /api/preferences/export-defaults`（`state/export-defaults.json`，只守「不大的 JSON 对象」，
    语义在前端 `lib/exportDefaults.ts`）。都在 ADR 0008 认证之下，错误码复用 `bad_request`。
  - `DELETE` 与槽位清理删掉的槽位，归属（含 `owner_revisions`）与指向它的 last / prev / pending 一并清；清理顺带丢掉磁盘上已不在的槽位的归属。
    清理删每个槽位走 `remove_slot_unless_protected`：**在会话状态锁里**重判「此刻是不是某组的 last / prev / pending」→ 删 → 忘掉记录，
    `protected_doc_ids()` 只是快照，并发的 `set_last` 能在快照与删除之间把旧槽位记成新 last（或推成 prev）。
    丢「磁盘上已不在的槽位」的归属同理：扫描快照只挑候选，`drop_owners_not_in` 在锁里当场再看文件
    （快照之后并发保存刚建出的槽位不丢归属，否则它永远不进配额）。**没有归属的老槽位仍一个都不删**——候选发现没有放宽这一条。
  - 教程重置 / 资源升级换副本（`_clear_tutorial_local_state`）一并清教程项目的 last / prev / pending 与教程画布槽位的归属（ADR 0039 §5）。
  - **别的项目的排版不认（2026-10-01，#715 Windows 真机验收 P1）**：判据只有 `owner_conflict(state, doc_id, key)`
    （owners 里**确知**是别的项目 / 别的组；没有记录 = 不知道，不算；待核对的归属也不算「确知」）。`set_last` 撞上它抛 `ForeignLayoutError`、
    一个字节不写，端点回 `409 layout_foreign`（不显示给用户，前端据此作废本机缓存那一条、不重推）；`last_for`
    读到指着别的项目槽位的旧记录（修复前写下的）回 `None`。前端的同一条判据是 `web/src/lib/docOwnership.ts`
    （按本机「最近文档」索引），两侧互为纵深。自动保存 PUT 照旧按 pj 改记归属，前端负责只在用户真改过 / ⌘S 之后
    才以当前项目的 pj 写（只打开不算，#773 Codex P2）；失效的 pj 记成「不知道」，不覆盖已有归属。
    前端本机不知道归属时的证据端点 `GET /api/layout-session/owner?doc_id=`（`_layout_owner_evidence`），回
    `{owner, evidence, verified}`：owners 有记录即定论（别的项目 = `other`，素材再像也不翻案；`verified` = revision 对得上或旧记录）→
    当前项目 `tavottofile/versions/<id>.json` → 槽位里非 runtime 面板的素材**全部**在当前项目目录内且至少一张
    （这两条 `verified:false`）；都没有回 `unknown`。只读、不改任何记录。
  - **候选发现 `GET /api/layout-session/candidates?scope=project|unknown&limit=50&cursor=`（P03，只读）**：索引丢了 / last 指不到时，
    从 `AUTOSAVE_DIR` 的**真实槽位**里列出能找回的（不要求先知道 docId，owners 只是线索：不存在的文件不列）。
    只枚举 docId 形状的 `*.json` 普通文件（不跟随符号链接、不接受任何路径），按 mtime 新→旧、游标分页（游标是
    `(mtime_ns, 文件名)` 的不透明编码）；每页最多读 `limit`（≤100）个文件、字节有预算（至少读一个），单文件 > 32 MB 不读、
    `status:"too_large"`；目录条目超过 20000 时只看了目录原序的前一部分，响应带 **`truncated: true`**（游标另带第一页的目录指纹，后面的页重算，对不上——翻页期间有槽位被保存 / 新建 / 删除，
    按 mtime 的顺序变了、某行可能被漏——也标 `truncated: true` 并照常返回这一页，之后每一页都保持）（`next_cursor` 为 null 也不等于列完了，
    调用方不得据此自动采用唯一候选或判定为空）；一页里被 scope 过滤掉的不返回，所以一页可能不满、`next_cursor` 仍非空——调用方循环翻页。
    每项 `{doc_id, name, updatedAt, mtime, revision, schema, status: ok|invalid|too_new|too_large|chart_source_mismatch, canvases, objects, owner:
    this|unknown, evidence, runtime:[{script,figure}], panels:[…], sketch?}`（非 ok 的 `canvases`/`objects` 是 `null`，不冒充 0；
    `runtime`/`panels` 最多 5 个、绝对路径只留最后一段；`sketch` 复用时间线的 `_version_sketch`，不带 overrides / 脚本）。
    `scope=project` 只回 `this`（owners 可信记录 / 时间线 / 素材全在项目里），`scope=unknown` 只回 `unknown`（含待核对的归属）；
    `owner=other` 两个 scope 都不回。**runtime 文档**（`runtime:<脚本>#<图名>`）没有 owners / last / 时间线就只出现在 `unknown`——
    `/owner` 与这里都不为 runtime 面板作证，也不凭脚本同名 / fingerprint / mtime 自动归项目。一个坏文件只让自己
    `invalid`；不写任何东西、不回路径、不运行脚本。**恢复副本不加端点**：前端读源正文（带 revision）→ 用户确认时再读一次比对 →
    固定目标 id 走正常 `switchDocument` + 自动保存，源槽位与源归属不动。
  - **项目自己的时间线作为恢复证据（ADR 0211 第一期，2026-11-25）**：`GET /api/layout-session/project-history`
    列当前项目 `tavottofile/versions/*.vx` 里有内容的排版（`engine/projecthistory.py`：目录名过 `valid_doc_id`、不跟符号链接、
    条目与读信封个数 / 字节有上界、索引只读不写），每项 `{doc_id, name, vid, ts, canvasId, schema, canvases, objects, mode, owner,
    revision, node_newer}`，不回路径。只有空节点的 `.vx`（旧版每次加载留下的空 `open`）不进候选。`mode` 在槽位文档锁里判：
    owners 记着别的项目且那条路径**确定不存在**（`FileNotFoundError` / `NotADirectoryError`；其余 `OSError` 当它还在）= 挪走
    （`owner:"moved"`）；路径还在 = 复制（`copy`，新 docId，旧项目零改动）；待核对 / 会话状态 degraded / 槽位坏 / 挪走但槽位已不在 → `copy`；
    其余有可恢复槽位 → `slot`，没有槽位 → `node`。先筛掉没有内容的 `.vx` 再截个数（≤ 200），没列全回 `truncated:true`。`node_newer`：槽位那张画布与节点内容不同、且节点 `ts` 晚于槽位正文的 `updatedAt`
    （只算单画布节点）。`POST …/project-history/claim {doc_id, revision}` 在同一把槽位锁里重判，仍是 `slot` 且 revision
    对得上才 `record_owner`（owners + owner_revisions），否则 409 `claim_refused`、零改动。`owner_conflict` 判据不变：认领之前
    `PUT last` 仍按旧归属 409。空白排版（`_doc_objects` 为空）的 `open` 关键时刻 `POST /api/versions` 回 `skipped`、不建目录。
    空白排版上 `close` 同样不写（`_MOMENTS_SKIPPED_WHEN_BLANK`）。`mode` / `owner` 闭集是严格同源对（见 `same-origin-pairs.md`）。
    看护 `tests/test_project_history_restore.py`（含 `test_vocabulary_mirrors_are_literal`）。
  - **本机设置随认领迁移（ADR 0211 第一期 5，`engine/projectmigrate.py`）**：认领时 owner 是 `moved`（旧路径确定不在）才迁；
    复制不迁。改指表（`inputremap.migrate_rules`：`to` 在旧项目根内的换新根，项目外原样；`from` 是旧根内的绝对路径——脚本按 `__file__` 拼的——时另加一条 `from` 换根的（取新根的 `realpath`），原规则留着；新键下同一处的规则不覆盖）、
    运行配置（`runconfig.migrate_store`：配置 / 默认 / 捕获史，**不搬 `launches` 启动记录**）、输入转录（`inputtranscript.migrate_store`）
    各自幂等，新键下已有就不动；路径比对先 `realpath`（`/var` ↔ `/private/var`）再按卷归一大小写。运行许可 / 执行策略 / 记住的解释器
    **不迁**（ADR 0021 §7.1，`NOT_MIGRATED_SETTINGS` 钉住）；渲染缓存与 baked_overrides 不迁（派生物）。一项失败只记日志、不让认领失败，
    新项目设置里留 `moved_from` 待办，下次打开项目（`_open_project`）重试，全成才摘掉；旧键原样保留。改指表真变了时与用户指认同一套收尾
    （`_stop_remap_dependent_work` + `input_remap_changed`）。**复制**（维护者 2026-11-26 拍板）：前端按复制另开新 docId 的那一刻调
    `POST …/project-history/copied {doc_id}`，后端锁里重判仍是 `copy` 且 owner 是 `other`（旧路径还在）才 `projectmigrate.copy_remap`——
    **只拷改指表**（同一套换根口径），运行配置 / 输入转录不跟，复制源一个字节不动，幂等。看护 `tests/test_project_move_migrate.py` + `web/e2e/project-move-remap.spec.ts`。
  - 看护 `tests/test_layout_session.py`（模块与旧端点）与 `tests/test_layout_recovery_backend.py`（读取四档、last/pending 晋升、owner 同序、
    清理保护、候选发现、跨进程）。
- **显式计算图表格式（ADR 0182）**：v4端点复用上述view/锁/认证/原子写，目录和namespace由documentformat唯一派生，不给旧端点发现schema4，也不借旧版本目录。v4布局清单的document_dir是后端派生的实际命名保存目录，前端不拼路径；legacy清单形状不变。
  同一会话文件的document_open_intents在每项目保存共享sequence/latest/witness，只有明确打开分新序，普通保存不能让旧意图变新。witness只覆盖该项目两个namespace实际last/pending；旧程序混写导致不一致时stale，普通写不洗白。view_for默认旧四键，只有显式include_open_intent=True（HTTP query=1）增加open_intent；ok含共同snapshot及latest，untracked/stale无猜测latest，unavailable无猜测snapshot。客户端两GET快照一致才自动采用共同latest，不能比较两组at/mtime。自动repair只确认当前同地址意图或晋升，不能创建新序；被取代回superseded、缺证据回unconfirmed且零写，future/非法账本仍拒写。明确请求跨格式共用发送顺序；保存队列/revision仍按格式隔离。完整开关、线格式和旧客户端边界见ADR 0182，专项看护见本页头部。
- **命名文件关联（ADR0096/0108）**：`layoutsession`在既有会话文件/锁/atomicio里以(project,namespace,working docId)保存版本化`document_project_files`；不进schema3/4，不以标题/mtime/portable project.id猜目标。`read_project_file`核实际AS revision，外改/旧客户端混写使轴unknown/dirty且保原named revision；未知future只读unavailable、修改503，不洗白。用户轴为每editor实例身份+序数，只比较同actor顺序或精确base_axis，派生回执不推进轴、不同actor不能取max。
  显式GET `/api/layout-session/project-file/<doc_id>`无缓存；reserve捕获规范name/file、真实已刷AS revision/axis及绑定代次，只有pending intent变，不提前绑定；named POST可选`working_doc_id`/`binding_intent`，正文成功后按完整服务器票据CAS关联；显式confirm在实际named锁内核读到的revision；cancel仅清匹配当前seq的pending。旧请求缺省URL/body/实参数量/响应不增字段；v4别名共用view/认证/namespace。
  AS可选`project_file_edit`是闭式axis/base_axis/base_revision，调用公共`validate_project_file_edit`，同文档锁内以实际旧revision prepare→原子写正文→同证据commit_slot。拒绝轴/未知谱系409 stale_write且正文零改；坏输入400。锁序始终document→session，禁止嵌套两个不可重入document stripe锁。正文成功而元信息失败如实回revision并单列project_file unavailable/metadata failed，不能报正文失败诱导覆盖；失效pj仍沿原保正文合同但不记未知归属。显式打开应在首次AS之前捕获安装基线票据，不能用等待期间已编辑的轴冒充named同步基线。看护`tests/test_layout_project_file_binding.py`、`tests/test_layout_project_file_http.py`。
  既有“重新加载/明确覆盖”的用户裁决可显式追加`project_file_recovery={revision,expected}`：revision为此次实际观察的AS正文（真实缺席为null），expected为原样完整GET view，含旧tracked revision/unknown。同AS锁内以实际正文重算同一view，规范JSON严格型别CAS防bool/int/float混同及绑定ABA；新轴必须是不同于current/named synced的非null显式分支。只有本次正文成功后才能提交新轴，保named目标/revision/synced，仍dirty；自动重试不得重捕proof或清掉query。写前拒绝409且零正文，后写元信息/目标竞态失配仍200+failed并保真实body revision；正常同址pending晋升继续沿commit_slot，不分新打开序。无edit/无有效项目的proof400，future503，缺省旧路径不变。看护`tests/test_layout_project_file_recovery_http.py`。
- 前端文档模型的对应字段（lockedGids / layoutGroups 等）见 `web/AGENTS.md`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 版本上限条数 + 字节两条；命名节点不参与裁剪、超上限拒绝再命名（ADR 0101）
- 文档落盘只有 `atomicio`（NaN/∞ 落盘前拒）、读侧同样有闸
- `project_layout_dir()` 是收纳规则唯一出处
- 另存为与自动保存共用 `_revision_conflict`、锁不可重入、GET 不用 `send_file`
- 槽位清理顺带 `atomicio.reap_orphan_tmps`（只认 `_next_tmp` 的名字，年龄 + pid 已死，一天后只看年龄）
- ⌘S 写回项目（ADR 0096）：`target=project` 必须开着项目、落点只在 `tavottofile/`（符号链接逃逸拒）、只读卷有自己的 code
- 排版目录形态（ADR 0211 第二期）：`engine/layoutdir.py` 是唯一出处；占位不是排版、锁与修订号规则见上；写入端默认关

## 速查表原要点（#815 精简时迁入，原文照搬）

- 文档落盘只有 `atomicio`；`project_layout_dir()` 是收纳规则唯一出处；会话状态以后端为准、槽位清理只动有归属的
