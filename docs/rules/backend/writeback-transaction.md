# 写回事务（prepare → verify → commit）

> 原文出自 `src/tavotto/AGENTS.md`「诊断与排障」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_write_back.py`、`test_worker_roundtrip.py` 末节、`web` 的 `WriteBackDialog.test.tsx`、`tests/test_export_otf_fonts.py` / `test_export_cjk_cff_fonts.py` 的写回用例（staging 换字体程序）；故障注入矩阵 `tests/test_writeback_fault_injection.py`（夹具 `tests/support/faultkit.py`，每个事务阶段注入失败后统一断言原件完整 / 不报成功 / 可重做 / 重开一致 / 如实报告；新增写入入口照它加参数化）

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 300
改到: `_write_source_files`、`pool.one_shot()`、`REPLAY_PIXEL_TOL`、`/api/update_source`、`history/restore`
主题: 写回事务 → `writeback-transaction.md`
必守要点: prepare 两道校验；verify 全量重放 + 几何 + 像素；热态不是这组 patches 就报 `fresh_only`
-->

- 「写回原始文件」撞上 Windows 独占锁（PDF 被阅读器打开）回 409
  `code=file_locked`，带上是哪个文件、回滚结果如何，并清掉 `.updating`
  半成品——不接住的话用户拿到 500 + traceback，图库里还多个垃圾文件。
- **写回是个事务（`_write_source_files`，数据损坏级）**：不变式是
  **热态所见 == 写进文件的 == 重开后重放出来的**，三段
  prepare → verify → commit，任一环不过一律 409 且**原文件零改动**。

  * **prepare**：请求可带 `expected_mtime`（前端 assetStore 里该素材的
    mtime，只比**点名的那一份**——同 stem 的另一载体客户端没有 mtime，硬比
    必然误报），对不上回 409 `source_changed`；worker 在 spawn 时记下脚本的
    `script_sha1`（`pool.script_sha1()`，两条控制面同源），写回前重算，
    对不上回 409 `script_changed`——watcher 轮询 2 秒，那个窗口里热会话跑的
    还是旧代码，而写回是覆盖原件的动作。
  * **verify**：staging 的 PDF/PNG **由 `pool.one_shot()` 起的一次性 worker
    全量重放产出，不用热会话**。热会话是增量的，「现在的样子」未必等于
    「从零按这组 patches 重放一次的样子」（FigS3 事故就是这个差）。一次性
    worker 不进 `_workers`，目录独立（`cache/engine/_replay-…`，登记进
    `_oneshot_bases` 免得被 prune 删掉），workerd 那边靠独立 out_dir +
    `TAVOTTO_REPLAY_NONCE` salt env 绕开 spec 哈希复用，用完 `discard()`——
    它返回时**进程已被 wait 回收、句柄已关、exact base 已删、`_oneshot_bases`
    已注销**（注销排在删除之后：重试期间目录仍算 active）；删不掉也注销并留日志，
    好让 `prune_engine_cache()` 还有机会回收。写回的泄漏用例只对**本次
    `one_shot()` 建出来的 base** 负责，不许再用 `ENGINE_CACHE.glob("_replay-*")`
    断言全局为空——ENGINE_CACHE 全进程共用，那样会把别的测试文件的残留算到
    自己头上（run 32937999297 就是这么误报的）。
    **重放不碰原件**（QA-WIN-51，Codex #1697）：`one_shot(isolate_writes=写回目标们)` 让重放脚本对这些目标的**写**
    （`open` 写模式 / `savefig(handle)` / `os.open` / `Path.write_*` / `os.replace|rename|shutil.move|copy*` 到目标）被
    `writetripwire.install_isolation` 换到该一次性 worker 目录里的暂存副本（随 `discard()` 一起删），脚本读回仍看到自己写的；
    只认这几个精确路径，别的写与授权根绊线都不装。不能忠实模拟的写（`os.truncate|symlink|link`、目录级改动）在审计事件里
    失败（写回整体失败，原件不动）。所以复核基线永远是 prepare 时的 `(mtime_ns, size, sha1)`，**不 rebase、不豁免**：重放窗口里的
    外部改动一律 409 `source_changed`。已知盲区（同绊线）：C 层写 / 外部进程 / 硬链接别名。
    同一次写回只 build 一次（override + PDF + PNG 共用）。
    热会话最后应用的正是这组 patches 时（`worker.last_patch_hash`），把两份
    manifest 逐元素比 bbox/anchor（容差 0.5% figure 分数）与 size_mm（0.01mm），
    有分歧回 409 `replay_divergence` + 分歧清单。几何过了还要过**像素门**
    （ADR 0049，issue #81）：两侧各出一张 `render_png` 探针图逐像素比——
    颜色 / 线型 / 字体 / 透明度这类几何不变的纯属性分歧只有像素量得到
    （PR #49 的 facecolor 恢复顺序 bug 报了 0 处分歧）。比较器是
    `pdfbackend.compare_png`（判据结构与 `scripts/ci/pixelcompare.py` 同构但
    **逐 RGBA 通道比**——等亮度换色与纯 alpha 差异灰度量不到；灰度等值图上
    两份一致，对拍用例钉住，Flask 边界内不许 import 科学栈），阈值
    `app.REPLAY_PIXEL_TOL`；分歧作为 `field: "pixels"` 进同一份清单。
    **热态不是这组 patches 就不比**（历史恢复、跨面板同步都是），响应据实回
    `replay: "fresh_only"`——假报一次，用户学到的就是「这个提示可以无视」；
    比过且过了才在 `verification` 里报 `pixels: "ok"`。manifest 经 JSON 落盘，
    numpy 标量可能被 `default=` 写成字符串，比之前一律 `float()` 化。
    worker 的 warnings（元素不存在 / 编辑的对象已找不到（目标身份对不上，ADR 0083）/
    属性不支持 / 应用失败 / 还原失败）**一条即阻断**，回 409 `code=write_back_warnings`
    + warnings 列表。
    重放导出报了 `future_props`（更新的 Tavotto 写下、这一版认不出的修改，引擎跳过不算 warning）同样阻断，回 409
    `code=write_back_future_props` + `props`：画布与重放里都没有它们，写回的话原文件少了这些修改、项目文件里却还在，
    换回新版本又是另一张图——说清楚请更新后再写回，原文件零改动。真 warning 与它同时出现时按 warning 报。
    staging 阶段**任何异常都要 unlink 掉所有 `.updating` 临时文件**
    （以前只有 file_locked 那条路径清理，PDF 成功 PNG 失败就留垃圾）。
    三个失败出口（verify / 落盘准备 / 替换撞锁）的清理都走 `_discard_updating`，
    **尽力而为**：清不掉（Windows 短暂锁住）只记日志，第二个 OSError 不许盖掉
    触发清理的原错（Codex #595 P2：verify 段以前没兜，409 又变回 500）。
    一次性 worker 在 verify 段崩溃 / 超时 / 缺依赖（`WorkerError`）同样是
    **409**，响应是 worker 错误体原样（`code` / `traceback` / `module`，前端
    按 code 出文案）外加 `stage: "verify"`——commit 段不调 worker，走到这里
    原件必然零改动（QA 2026-09-24 SCI-04-B1；以前回 500）。
  * **verify 全过之后、commit 之前**：staging 的 PDF 过一遍 `artifactinspect.normalize_worker_pdf`——与导出同一道
    生产者边界：matplotlib 的 Type 42 把 CFF 字体（`.otf`、苹方 / 冬青黑体 / Noto Sans CJK 这类字体集）写进
    TrueType 槽（`FontFile2` 里是 `OTTO`），刻进原件前换成同字形序号的真 TrueType。不换的话原件在 MuPDF 一类
    阅读器里画错字、文字层读不回。放在 409 的分支之后：失败出口不碰 staging。
  * **备份根目录（2026-12-08）**：项目设置 `backup_dir` 覆盖一切；没设置时是 `<项目>/tavottofile/original_backups/`（`app.project_backup_dir`），没有项目时才是数据目录 `cache/original_backups/`（`legacy_backup_dir`）。旧位置里已有的备份不迁移、不删，新备份不再写那里；`BACKUP_KEEP` 清理只管当前根。事务不变式不变。
  * **commit**：备份 → 落盘 → 逐个 `tmp.replace(target)`。备份与替换**两轮不许
    交错**（QA 2026-09-24 SCI-05-B1：「备份一个、换一个」时第二个目标备份撞上
    磁盘满，PDF 已换、PNG 未换、`.updating` 残留、500）。备份目录**每次写回独占**
    （`_new_backup_dir`：`<月日_时分秒>`，同秒已占用接 `-2`、`-3`，
    `mkdir(exist_ok=False)` 即占有）——按秒共用时，同一 stem 一秒内写回两次，
    第二次会覆盖掉第一次写回前的原件备份、失败清理还会删掉它（Codex #595 P2）。
    prepare 冻结候选原件的纳秒 mtime、长度和内容 hash；目标按本次重放的归属收窄后，
    在备份前以及备份完成、首个 replace 之前复核所有实际目标。验证或备份期间出现外部
    新版本回 409 `source_changed`，保外部新字节、清本次 staging、不追加写回历史；
    长度与 mtime 完全相同也要量内容。prepare 时读不到、或读取前后元信息变化的原件
    没有可核验的基准：**不跳过**，回 409 `write_back_persist_failed`（`params.reason`
    写明哪个文件），原件不动。被归属规则排除的文件不作为提交判据。
    这两次复核保护已观测的长验证/备份窗口，不把项目锁称为针对外部程序的原子 CAS；
    最终检查与 OS replace 之间仍存在外部写入窗口。代价：每次复核都把原件完整读一遍
    （分块 sha1），大文件写回因此变慢——正确性优先的自觉取舍，不许为省时间退回只比
    stat。看护：`tests/test_writeback_concurrent_source.py`。
    **落盘**（ADR 0023 §3.1，issue #252）分两半、处置相反：任何 replace **之前**
    先拷齐备份，并 fsync 备份、staging、备份目录与新建目录的父目录——任一步失败
    （建目录 / 磁盘满 / 权限 / fsync）一个原件都还没动：删掉本次的备份（含半截的）
    与本次目录、清 tmp，回 409 `write_back_persist_failed`（params `reason`）；
    整个替换循环**之后**再尽力 fsync 各目标的父目录，失败只记 ERROR、不回滚、
    不改响应。后者绝不许并进替换循环的 `except OSError`（也就是不许直接换成
    `atomicio.publish_file`）：那会回滚别的目标、独独留下刚换好的这一个，还对
    用户报「已回滚」。
    **发布身份先封存，未知不授权回滚（2026-12-22）**：全部暂存文件的 `(mtime_ns, size, sha1)` 在备份与首个
    replace 之前一次量好，有一份量不出就整件事不做（409 `write_back_persist_failed`，原件零改动）。`_rollback`
    只在「发布身份已知、目标当前身份已知、两者相等」时才拿备份恢复；其余（外部改过、读不出来）一律保留现状与备份，
    列进 `kept_external`。以前两次都读不出时 `None == None` 会放行，拿旧备份盖掉外部新版。
    第 2+ 个撞锁时**把已经换掉的从本次备份恢复回去**（PDF 新 / PNG 旧比整件事失败糟糕得多），
    响应带 `rolled_back` / `rollback_failed`，`updated` 的语义是「仍处于已被
    换掉状态的文件」（回滚成功即为空）。落盘后用 `probe_asset` 比页面尺寸与
    重放 manifest 的 size_mm（容差 0.5mm），不符只记 ERROR + 响应
    `post_check: "size_mismatch"`——**此时不再自动回滚**，文件已换、备份仍在，
    如实报告就是最有用的。
  * **回执只认本次发布的那一版（2026-12-22）**：`source_sha1` 与随基线入账的 `files` 身份取自首个 replace 前封存的
    暂存身份，**不许从目标路径重读**——替换之后外部又改了它，重读会把别人的文件连同本次 patches 记成基线。发布后另量
    一次目标只用于留痕与决定尺寸自检量谁（不是我们的就不量），外改 / 删掉都不改变「这次写回已完成」的结论。
    同一原则在模型侧是 `DocumentPublish.OwnReceipt`。
  * 成功响应（update_source 与 history/restore 同构）：`updated` /
    `backup_dir` / `warnings: []` / `patch_hash`（patchspec 权威）/
    `source_sha1` / `manifest_hash`（canonical JSON 的 sha256）/
    `verification`。baked 版本条目同样带 `patch_hash`（旧条目无该键，读取兼容）。
  * 代价要认：每次写回都多跑一遍脚本（heavy 的分钟级）。这是正确性优先的
    自觉取舍，**不许为省时间跳过 verify**。
  * `/api/export`（画布合成）同样收集 warnings，但**只透出不阻断**——成图
    已经出来了，前端在结果区列出。
  * 「写回可携带画布标注」的前端换算规则见 `web/AGENTS.md`；后端入口是
    `pdfbackend.annotate_asset`（导出合成同一组 `_draw_*` 矢量），只有 PNG 的
    素材回 `annotations_need_pdf`。
  * 改替换、回滚或回执的先后次序，同步改模型 `scripts/dev/startup_models/WriteBack.tla` 并重跑（反例与未消除的两处空隙见同目录 README）。
  * 看护：`tests/test_write_back.py`（假 worker，全部分支）+
    `tests/test_worker_roundtrip.py` 末节（真 matplotlib + Flask 全链路，
    含 workerd 路径的一次性会话不泄漏）+ `web` 的 `WriteBackDialog.test.tsx`。

## 不写别的图写的文件

写回目标原本是「`src` 同名、`WRITE_BACK_EXT` 里存在的那几个」。同一 stem 下两张**不同**的图（`panel.png` 甲 /
`panel.pdf` 乙）时，这会拿甲去覆盖乙的产物。`app._own_write_back_targets` 按 verify 段一次性 worker（刚 build）的
描述符，从目标里去掉**另一张捕获图的原件**（`original_artifact`，补认领的乙即 `panel.pdf`）；`src` 本身是别的图的原件 →
409 `write_back_foreign_file`（`{file}`），在任何临时文件产生之前、原件零改动。判据的主语是「别的图在这次运行里写的」，
不是「这张图没存过的格式」：磁盘上同名、这次运行没有任何图写过的文件（手工导出 / 旧脚本留下的）照旧是目标——
曾按格式收窄，把这类项目的写回误拦成 409（`tests/test_hatch_rc_context_writeback.py`）。
看护 `tests/test_same_stem_other_figure.py`。

## 不写脚本用 PdfPages 写的 PDF（#1370 PR2）

多页 PDF 不是任何一张图的 savefig 原件，写回只能把**一张图**刻进文件，覆盖它会丢掉其余各页。`app._pdf_pages_paths` 从 build
响应的 `pdf_pages` 摘要（pool 存为 `last_build_pdf_pages`）取这次运行里 PdfPages 写过的位置（`scope` 为 `project` / `execution`
的相对路径，换算到项目目录里的同名位置——safe 档的 PdfPages 写在沙盒里，而用户自己跑同一份脚本写出的就是项目里这个路径；
`unresolved` 不外发路径、也就不核）。`src` 是它 → 409 `write_back_multipage_pdf`（`{file}`，`WriteBackMultipagePdfError`，
`WriteBackForeignFileError` 的子类、响应先于父类判），对**所有 stem** 一视同仁（包括认领了它某一页的 stem）；其余目标里
是它的被去掉，同目录的普通 savefig 原件照常写回。两道：`_write_source_files` 在 `_write_back_prepare` 之后用**热会话**的摘要
早拒（连一次性 worker 都不起，不必把脚本全量重放），`_own_write_back_targets` 用重放 worker 的摘要再核（热会话没有摘要的情形），
都在任何临时文件产生之前、原件零改动。**只写了 1 页的 PdfPages 同样拒绝**：它不是任何图的 savefig 原件，覆盖它抹掉的是脚本的整份输出。
带画布标注的写回要先画在 PDF 上、PNG 再由它栅格化：同名 PDF 被守卫（或「别的图的原件」那条）去掉后没有载体，
`_own_write_back_targets(need_pdf=True)` 抛对应的 409（`write_back_multipage_pdf` / `write_back_foreign_file`，指向被去掉的 PDF），
**不是**只写 PNG 并丢标注——前端写回成功后会把标注对象从画布摘掉，等于静默丢编辑；以前这里走到 `assert pdf_tmp is not None` 成 500（Codex #1394 P2）。
保守取舍：不分辨「PdfPages 之后又被同路径 savefig 覆盖」的病态顺序，一律拒（引导去导出，不丢数据）。前端在 `UpdateSourceButton`
的失败出口挂一条通知轨胶囊（`lib/writeBackMultipageNotice.ts`：一句话 + 「导出」，打开现有导出对话框；不是横条）。
看护 `tests/test_pdfpages_record_pages.py`、`web/src/lib/writeBackMultipageNotice.test.ts`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- `expected_mtime` / `script_sha1` 两道 prepare 校验
- verify 用一次性 worker 全量重放 + 几何 + 像素（`pdfbackend.compare_png` 逐 RGBA 通道）
- 热态不是这组 patches 就报 `fresh_only` 不假比
- commit 第 2+ 个撞锁回滚
- 泄漏断言只对本次 `one_shot()` 的 base 负责
- verify 段 `WorkerError` 回 409（worker code 原样 + `stage: "verify"`）
- commit 先备份全部并 fsync 备份与 staging 再替换（失败 409 `write_back_persist_failed`，删本次备份），备份目录每次写回独占（同秒接 `-2`），替换后目录 fsync 只记日志不回滚
- 三个失败出口清 `.updating` 都尽力而为不盖原错
