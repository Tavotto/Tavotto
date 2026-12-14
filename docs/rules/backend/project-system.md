# 项目系统（后端侧）

> 原文出自 `src/tavotto/AGENTS.md`「项目系统（后端侧）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_projects.py`、`test_paths_and_baked.py`、`test_project_refresh.py`、`test_project_watch.py`、`test_project_readiness.py`、`test_original_spec.py`、`test_tutorial.py`、`test_onboarding_stage.py`、`test_tiff_assets.py`、`test_asset_import.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 220
改到: `app.py` 的 `PROJECTS` / `_request_ctx` / `bound_project`、`project_refresh.py`、`project_watch.py`、`readiness.py`、`originalspec.py`、`tutorial.py`、`tiffprobe.py`、`assetimport.py` / `POST /api/assets/import`
主题: 项目系统（后端侧） → `project-system.md`
必守要点: 指名不存在的项目 409 绝不落默认项目；派生刷新只有 `app.refresh_project()`；readiness 只报告不动手
-->

- **项目（多开，2026-08-16 起）**：`app.py` 无默认路径；`PROJECTS: dict[id, ProjectCtx]`
  同时端着多个图库，`DEFAULT_PROJECT` 只是「不带 pj 的请求落到哪」。未打开项目时
  API 回 409 `code=no_project`，前端渲染 ProjectPicker。用户级配置在
  `engine/config.py`（macOS `~/Library/Application Support/Tavotto/config.json`，
  测试用 `TAVOTTO_CONFIG_DIR` 重定向——conftest 已全局隔离；用例里**别调
  `monkeypatch.undo()`**，它会连这层隔离一起撤掉，要局部换东西用 `monkeypatch.context()`）。
  **读-改-写配置只有 `with config.transaction() as cfg:` 一个入口**（与收藏、最近列表
  同一把锁）：各模块各持各的锁再 `load()` → `save()` 会互相丢更新（Codex #550）；
  `config.py` 之外直接调 `config.save()` 由 `tests/test_config_transaction.py` 的 AST
  门禁拦下。
  每项目设置（导出/备份目录、`allow_write_back` 只读）经
  `PATCH /api/project/settings`；写回类端点先过 `_write_back_forbidden()`。
- **每标签页一个项目**：请求靠 `pj` 认领（`_request_ctx()`）——**查询参数与
  请求头两条路都必须认**：fetch 统一带头，但 `<img src>` 与 EventSource 加不了头，
  只做一条会让一半 API 串到别的项目上。指名一个不存在的 pj 一律 409，
  **绝不悄悄落到默认项目**（那会让标签页对着另一个图库继续编辑）。
  `open_project()` 复用已打开的 ctx，**不再拆别人的台**（旧实现每次切换都
  stop_watcher + shutdown_all + interrupt_all）；关项目走 `close_project()`。
  registry 因此不能再是模块全局：`engine/registry.Registry` 可实例化，
  模块级函数代理到默认实例（老调用方式与测试不动）。worker 池键与
  watcher 也都带项目路径（`pool.norm_dir`，三处同一把尺）。
  **写回基线（baked overrides）同样按项目分键**：`baked_overrides/<项目id>.json`，
  `load_baked(ctx)` / `append_baked(stem, patches, ctx)` 默认取 `current_ctx()`；
  旧的全局 `baked_overrides.json` 只作一次性迁移源（按 `ctx.registry.for_stem`
  过滤搬入，**不删旧文件**——别的项目还要迁；迁过一次分键文件即唯一权威，
  哪怕是空 dict）。`scan_panels` 里的 baked 表是**局部变量**，绝不再做模块级
  缓存——那就是「A 项目扫一遍素材，B 项目的基线全被换掉」。
  **基线绑定文件身份（2026-08-31）**：写回 commit 时随版本条目记
  `files: {名字: {sha1, mtime_ns, size}}`，「文件还是不是写回时那份」的唯一
  判据是 `_baked_matches_file`（size 异→失效；mtime_ns 同→有效零 IO；
  mtime 变 size 同→读 sha1 定夺，touch/网盘同步不误判），`scan_panels`
  据此随 `baked_overrides` 下发 `baked_current`。**失效时基线照发**——
  失效的是「文件长这样」这个假设，不是用户的那组修改；前端
  `isJustBakedBaseline` 读 `baked_current` 决定要不要重新走引擎渲染。
  用户在 Tavotto 之外重跑自己的构建脚本刷新产物，就是这条判据存在的理由：
  没有它，画布预览会永久停在「脚本原值」而图内编辑显示 script+overrides
  （两边都不报错）。旧条目无 `files` 时退回「mtime 晚于写回 ts+120s → 失效」。
  SSE 事件带 `pj`，前端只处理属于本标签页项目的那些。
- **派生状态刷新只有一条编排**（ADR 0025 + 0026）：`app.refresh_project()`
  → `engine/project_refresh.refresh_project_index()`。四个调用方
  （`/api/project/refresh`、`/api/registry/scan`、probe 成功、手工登记）
  加上项目 watcher 全部走它，**谁都不许自己 `discover.merge`、自己 reload
  注册表、自己发第二套 `registry.changed` / `assets.changed`**。
  `engine/project_watch.py` 只负责**发现**：整棵树的轻量快照
  （文件集合 + `(size, mtime_ns)`）、防抖批次、调刷新。它自己发的事件只有
  `panel.file_changed`（这张图的源码变了，请重渲染）与 `project.error`。
  worker 失效在两边各管一半：注册表**关系**变了归刷新，脚本**内容**变了
  与 `paper_style*` 归 watcher。「哪些文件算素材」只有 `iter_assets()`
  一处判据，脚本遍历只有 `discover.iter_all_scripts()` 一处，
  「谁认领了这个 stem」只有 `discover.claims_of()` 一处。
- **「这张图能不能进图内编辑」只有一处判据（ADR 0027，2026-08-29）**：
  `engine/readiness.py`，主语固定为 `/api/panels` 的那一个**素材 id**。
  六个互斥状态（`editable` / `auto_linkable` / `needs_probe` / `conflict` /
  `source_missing` / `layout_only`）+ 稳定 `reason_code`（十个，闭集），
  判定表的机器可读版本是 `REASONS_BY_STATUS`。HTTP：
  `GET /api/project/readiness`；`/api/panels` 每项的 `capability` 是**同一次
  计算的投影**，不是第二次判定。
  * **别处不许另起同义状态**，前端也不许按 `script` 有没有值自己再判一遍
    ——改造前那三处（`/api/panels` 的 `script`、`/api/registry` 的
    `candidates`、`probe.script_inventory()` 的 `reason`）主语各不相同
    （素材 / stem / 脚本），三句话都对却合不成一句。
  * **只组合已有事实，不新增解析能力**：内存里的注册表 + `discover` 静态
    报告 + 文件存在性 + 目录可写性。**注册表优先于静态报告**（注册表文件
    就是人工裁决的落处）；**冲突绝不自动裁决**（不看文件名、不看 mtime）。
  * **只报告不动手**：`can_probe` / `can_manual_link` / `can_rescan` 只说
    "界面可以提供这个动作"，执行仍归 `/api/registry/probe`、`PUT /api/registry`、
    `POST /api/project/refresh`。不执行用户脚本、不写盘、不改注册表、不发
    SSE、不返回绝对路径。
  * **「没测量」不是「测量结果是零」**：`conflicts: null` = 这一轮没跑静态
    扫描；`registry_valid: null` = 项目里没有注册表文件；`capability` 缺席
    = 这一轮还不知道。三档都不许压成两档。
  * 缓存挂在 `RefreshState.readiness`，键是输入的内容签名；刷新在事实真的
    动了之后额外清一次（依赖方向是 readiness → refresh，**反过来会成环**）。
  * **`foreign_source`（ADR 0143 修订「项目内入口」，加字段、老前端忽略）**：`layout_only` + `no_source_candidate` 的素材，
    若同目录有同主干名、`sourcelang.detect_file` 认得出语言的 `.R` / `.r` / `.m`（`engine/foreignsource.py`），就带
    `{script, language}`，其余一律 `null`；有歧义不给、不猜。它是**素材级**事实（同 stem 的两份素材可在不同目录），不进 stem 级的能力表；
    候选文件的 `(路径, 大小, mtime_ns)` 在 `body_sig` 里。这些文件**不是**脚本：不进 `iter_scripts` / 注册表 / 探测 / 依赖准备。
- **「这张图有多大」的事实层只有一处（ADR 0028，2026-08-29）**：
  `engine/originalspec.py`。它回答**文件自己说了什么**，一个字不掺画布信息
  （没有 x/y/w/h、没有画布缩放、没有页面裁切）——「按原图导出」的**决策**在
  前端 `web/src/lib/originalSpec.ts`，本模块不做决策。
  * `/api/panels` 每项的 `original_spec` 与 `native_w_mm`/`native_h_mm` 是
    **同一次计算的两个投影**。改造前位图那一档在 `scan_panels()` 里现猜一个
    ppi（`600 if png else 300`），猜完既不说也没有别处能对账。
  * **物理密度先量后猜**：PNG 的 `pHYs`、JPEG 的 JFIF 密度、JFIF 只给长宽比
    时 Exif 的 `XResolution`/`YResolution`（纯标准库解析）。读不到才落到
    `ASSUMED_DPI`（取值与改造前逐位相同）并报 `dpi_source: "assumed"`。
  * **别把密度交给图像库的「默认 dpi」**：旧后端时代实测（PyMuPDF 1.28.2 的
    `Pixmap.xres`）它对「没有 pHYs」与「写着 96 dpi」一律回 96，两个不同的答案被压成
    同一个值——而「不知道」正是这里最需要分出来的那一档。RenderCore 的 `rasterio.header_info()`
    同样只报文件自己声明的密度。
  * pHYs 存每米整数像素，300 dpi 读回来是 299.9994；量化误差上界 0.0127 dpi，
    所以「离最近整数 < 0.02 就还原成整数」是去掉编码损失，不是四舍五入。
  * 没测量的维度一律 `None`：矢量不编像素数与 dpi，位图不编 viewBox，
    PDF 的透明度是 `None` 而不是 `False`。
- **TIFF 素材（issue #534，2026-09-24）**：`project_refresh.IMG_EXT` 含 `TIFF_EXT`（`.tif` /
  `.tiff`），「哪些文件算素材」仍只有 `iter_assets()` 一把按后缀的尺（watcher / inventory 不读文件头）。
  **列进来不等于用得了**：支持范围的唯一判据是 `tavotto/tiffprobe.py`（纯标准库、只读头与第一个 IFD），
  渲染后端不另判一遍——`scan_panels` 与 `safe_resolve` 在后端之前把范围之外的 TIFF 拦下；RenderCore 的
  画布合成走 `rc_sources.StaticSourceResolver`、**不经 `safe_resolve`**，`_export_produce_rendercore`
  的 `_StaticInProject.resolve` 在解析器把路径核进项目根之后补同一道闸（漏了它，浮点 TIFF
  会被画成全黑交付——第一版就漏在这里，用例抓到）。
  * **范围**：经典 TIFF（`II` / `MM`、条带或瓦片、样本交错），**只取首页**（与多页 PDF 同一条规则）；
    灰度（可带 alpha、`WhiteIsZero` / `BlackIsZero`）/ RGB（可带 alpha）/ 8 位调色板 / JPEG 压缩的
    YCbCr；8 位与 16 位无符号整数（16 位取高 8 位、不做自动对比度），1 位只在灰度；压缩：无 / LZW /
    Deflate（8、32946）/ PackBits / JPEG / CCITT G3、G4。
  * **范围之外一律拒绝、不出错图**，七个 code 闭集 `tiffprobe.ERROR_CODES`（浮点 / 有符号、CMYK / Lab、
    32 位等位深、ZSTD 等压缩、BigTIFF、平面存放、读不出头）——范围是 U10 前对两个后端逐格实测定的
    （BigTIFF / 平面存放 RenderCore 解得开，放开是后续一步）。同一个 code 出现在三处：`/api/panels` 的 `unsupported: [{id, name, folder,
    code}]`（不进 `panels`，也不静默消失）、按 id 取文件的 422（`_unsupported_tiff`）、导出作业的失败
    （`_export_tiff_error` → `ExportRequestError`）。文案在 `errors:backend.<code>`，params 只有 `file`。
  * **密度**：`originalspec.raster_dpi` 按签名认 TIFF，读 `XResolution` / `YResolution` + 单位（英寸 /
    厘米；单位 1 只是纵横比 = 没写），解析只在 `tiffprobe.density`；读不到按「其余 300」假定并报 `assumed`。
  * **写回只重写同名 .pdf / .png**（`WRITE_BACK_EXT`）：画布上这张是 JPEG / TIFF 时它自己一个字节都不会
    变。判据只有 `_write_back_format_error`；写文件的两条路（`/api/engine/update_source`、
    `/api/engine/history/restore`）都在起 worker 之前问它，`_write_source_files` 在 prepare 之前再问一次
    （扼流点：将来多一个调用方忘了早检也不会「零个目标、报成功、记基线」），统一经
    `_write_back_error_response` 报 400 `write_back_format_unsupported`（以前 JPEG 会报成功并记下基线）。
  * 看护 `tests/test_tiff_assets.py`（判据逐格 + 两条后端经真端点端到端 + 范围之外三处同一个 code）。
- **离线教程项目（ADR 0039，2026-09-02）**：资源在包内
  `tavotto/resources/tutorial_project/`（经 `engine/tutorial.resource_root()`，
  `importlib.resources` → 源码树兜底，与 `profiles_path()` 同一条纪律），**绝不在
  那里写**；可写副本在 `<data_dir>/tutorial/v<版本>-<资源指纹>/Tutorial/`
  （`ensure_tutorial_copy()`：首次复制 / 幂等复用 / 缺文件只补缺的 / `reset=True`
  临时目录 + 两段 rename 原子替换，失败旧副本原样在）。目录名带**内容指纹**：改了
  资源就换目录，不靠「记得升 `tutorial_version`」。「教程由哪些文件组成」只有
  `resource_files()` 一个出处——加一张图不用改任何清单，wheel / sdist / spec datas
  的对账测试都读它。三个端点 `GET /api/tutorial`、`POST /api/tutorial/open|reset`
  走既有 `open_project()`：**不起草、不 probe、不起 worker**；`validate_tutorial_resources()`
  纯静态。重置只清 `_autosave/<document_id>.json` + `baked_overrides/<pid>.json`，
  别的项目一个字节不碰。教程进最近列表、带 `tutorial` 标记。前端（Prompt 21）
  不得再从仓库根 `examples/` 读文件。
- **新手引导的示例副本（ADR 0229，2026-12-02）**：模板在包内 `tavotto/resources/onboarding_stage/<模板>/`
  （闭集 `engine/onboardingstage.TEMPLATES`，经 `resource_root()`，同教程的纪律），副本在
  `<data_dir>/onb/<短 id>/kinetics/`（每一段都短：Windows 没开长路径时一条路径最多 259 字符，开副本前按真实根目录量最深那条，超限回 `stage_path_too_long`、前端退回离线；旧名 `onboarding_stage/` 下的残留清扫照样认）——**每个舞台实例一份**（几个引导窗口 / 标签页各用各的，
  2026-12-03 起；之前是固定位置、开一份关掉其它的，别的窗口的 close 会关掉正在用的副本）。短 id 由后端在 open 时
  生成（`new_token()`）并随回包返回，前端只原样带回来关自己那份；**请求里的字符串只用来查进程内登记表 `_STAGE_COPIES`、
  从不拼路径**，查不到当已关、静默成功。副本照常经 `open_project()` 打开，但 `_open_project` 按 `is_stage_path()` 判为 ephemeral：
  **永不成为默认项目**（含 `close_project` 接任默认时跳过它）、**不进最近列表**——不带 pj 的请求与下次打开应用
  都落不到这份临时副本上。两个端点 `POST /api/onboarding-stage/open|close`：open 不关别人的副本，同时开着的上限
  `_STAGE_MAX_COPIES`（4），到上限回收最久没有请求的那份（被回收页之后的请求回 409 `no_project`，前端立即静默退回离线、
  保留进度），超过 `_STAGE_IDLE_S`（20 分钟）没有任何请求的副本在下一次 open 时清掉；close（`{copies: [短 id…]}`）
  只关点名的那几份、删目录并清掉它们 id 名下的修改方案 / 脚本备份 / 写回基线。
  （助手站的示例建议 `suggest` 已删：助手站不再演示，2026-12-03。）每份副本记属主（进程号 + 时刻，有年龄上限）：别的
  活着的进程的副本不删（open 回 409 `stage_busy`）；属主已不在的在下一次 open 或启动清扫
  （`_sweep_onboarding_stage`）时删掉。逃生口 `TAVOTTO_NO_ONBOARDING_STAGE=1`（ADR 0229）：open 回 503
  `stage_disabled`、前端整程走离线快照版，close 照常可用。看护 `tests/test_onboarding_stage.py`。
- 前端侧（sessionStorage 的 pj、schema 3、画布会话、自动保存、剪贴板、撤销
  防线等）见 `web/AGENTS.md`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- `pj` 查询参数与请求头两条路都认，指名不存在的 409 绝不落默认项目
- 基线按项目分键、绑定文件身份（`_baked_matches_file`）
- 派生刷新只有 `app.refresh_project()` 一条编排
- readiness 六态十码闭集、只报告不动手、「没测量」不压成零
- `originalspec` 先量后猜
- TIFF 范围只在 `tiffprobe`（候选后端静态源不经 `safe_resolve`，单独补闸）

## 没有写入权限的项目（2026-10-30，维护者拍板）

* **事实**：`project_status().writable`（`os.access(项目, W_OK)`，与 readiness 同一判据）。Windows 上目录 ACL
  不一定反映在 `os.access` 里——判不出时前端不弹，失败时走下面第三条的稳定码。
* **出口是另存一份**：`POST /api/project/save-as {parent}` → `engine/projectcopy.copy_project`，复制到
  `parent/<项目名>`（重名加序号）。只拷普通文件内容（**不带只读权限位**，否则副本出生就只读）、不跟随符号链接、
  体量护栏 `MAX_BYTES` / `MAX_FILES` 在写第一个字节前拒绝（`project_copy_too_large`）、中途失败清掉半成品。
  项目级设置按路径存在用户配置里，**不随副本走**。打开副本是前端的事（`projectStore.open`）。
* **用户坚决不另存**：`PATCH /api/project/settings {readonly_save_as_declined: true}` 按项目路径记住，之后不再问；
  项目照常只读运行。脚本因此没写出的输出文件：worker 把「接收文件的文件夹没有写入权限」的 `OSError`
  （EROFS，或 EACCES / EPERM 且父文件夹 `W_OK` 为假、目标存在则须可读）归成 `output_folder_read_only`
  （`worker._write_denied_by_folder`；判据主语是**文件夹**，读不了某个文件仍是 `script_error`）。
  默认沙盒档里 Tavotto 的写守卫本来就不让项目内的写落盘，所以这个码只在脚本目录档 / 项目根档 / native 档出现。
* **从没打开过的只读文件夹**也能打开：`_open_project` 写不进注册表（无 `W_OK` 或 EROFS/EACCES/EPERM）时，静态扫描草稿只留在内存（`Registry.load_data(..., "<memory>")`），一个字节都不写进去；之后的刷新写不了走已有的 write_failed 路径。另存出的副本里注册表照常落盘。
* 看护用例：`tests/test_readonly_project_save_as.py`、`tests/test_error_codes.py`。

- **把文件作为素材放进项目（ADR 0176，`POST /api/assets/import`）**：拖 / 粘贴文件进画布的后端那一半，逻辑在 `engine/assetimport.py`（纯标准库、Flask 父进程一侧）+ `app.py` 的端点。
  * **只写当前项目的项目根**，客户端只给 `name`（basename，清洗：NFC、非法 / 控制字符换 `_`、去首尾空白与点、Windows 保留名前缀 `_`、长度截断，最后过 `exportreq.check_filename`），不能指定目录；会话认证走全局 guard，不得绕过。
  * **类型按内容判**（魔数 / 文本形状，`assetimport.sniff`），后缀不参与；扩展名集合与素材扫描同一份（`EXTENSIONS` ↔ `project_refresh`，`tests/golden/asset_import_extensions.json`）。上限 `MAX_BYTES` 卡在读取本身（`_read_body_capped`，不靠 `Content-Length`）。
  * **「能不能成为素材」只有 `app._asset_probe` 一份**，`scan_panels` 与本端点共用：落盘前在隐藏临时文件上验证（TIFF 先 `tiffprobe.check`），验证不过一个字节不留；落盘后再用 `iter_assets` 核一遍真在清单里，不在就撤回（`asset_import_not_visible`）。
  * **`raster_kind` 是只读事实，判据还没接（ADR 0227 第 2 期）**：`scan_panels` 只给位图素材挂 `raster_kind = {status: line_art | photo | combination | unknown, basis: "auto", version}`（`engine/rasterkind.lookup`，纯标准库；像素统计经 `pdfbackend.raster_kind_stats` → `rendercore/rasterstats`）。**扫描从不同步读像素**：缓存（按 (路径, mtime_ns, size)，LRU 4096）里有才带；没有就**不带这个键**——**缺席 = 还没算，`unknown` = 算过了、判不出**——并交给唯一的 daemon 后台线程（有界队列 2048、按缓存键去重、队满丢弃、退出不 join），下次扫描就有。矢量 / PDF 不挂。结论只是「看起来」：预检经面板输入的 `raster_kind` 读它（用户确认的按该类门槛判，只是自动识别的最多多一条建议级提示，`engine/preflight.py` ↔ `web/src/lib/preflight.ts`，ADR 0227 第 5 期），导出不读它。`/api/assets/import` 的响应不是面板条目形状，不带。
  * **不覆盖**：同名同内容（sha256）复用；同名异内容改名 `名 (2).ext`；占用判据是「同层同基名（不分大小写、NFC）的任一素材扩展名」，因此也避开同 stem PDF / 位图互相让位。放最终名字用硬链接（目标存在内核拒绝），不支持硬链接退到持锁查一次再 `atomicio.publish_file`；落盘只经 `atomicio`。
  * 新增错误码必须在 `assetimport.ERRORS`（`ERROR_CODES` 被 `test_error_codes` 读）与两份 errors.json 同时出现。
- **开发脚本、联调服务器与演示实例同时隔离数据目录和配置目录，别写用户真实设置（错题本 L-028 升级，2026-11-27；错题本 L-051 升级，2026-11-27）。**
  `TAVOTTO_DATA_DIR` 只挪数据目录；AI 连接、全局解释器、最近列表在 `engine/config.py` 的配置目录里，要另设 `TAVOTTO_CONFIG_DIR`。
  脚本里两个都 `os.environ.setdefault` 到临时目录再 import 应用；起预览或往里塞演示数据前先打印 `config.config_path()` 核落点，收工核对用户配置没变。
  pytest 有 conftest 全局隔离，脚本、`run.sh` 起的服务和演示实例都没有。为什么：2026-09-21 复现时把测试 venv 写进真实配置的全局解释器，
  次日正式 App 装了包仍报缺依赖（#469）；2026-09-22 造假项目的开发脚本没设数据目录，每跑一次往用户最近列表塞一条（#497）；
  2026-11-25 界面演示只设了 `TAVOTTO_DATA_DIR`，塞的两条假 Key 落进用户真实配置；2026-12-14 正式版「最近项目」里满是 pytest / tmp 目录（#2869，测试文件在仓库外跑、没有 conftest）。
  看护：**pytest 进程**由 `engine/config.py` 的 `RealUserDirInTest` 守卫挡住（没设环境变量覆盖、默认目录又不在系统临时目录下就直接失败；`tests/test_real_user_dir_guard.py`，conftest 的 `TAVOTTO_DATA_DIR` 也无条件覆盖）；脚本、`run.sh` 起的服务和演示实例仍只靠人记。
