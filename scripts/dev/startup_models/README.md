# 启动、画面一致性与编辑保存的有限状态检查

这组小模型用来找事件顺序上的反例。改启动或渲染协议前，先写清谁拥有当前项目、哪一版画面可以提供几何、程序要等谁返回。把反例变成能在产品上失败的用例，再改实现。模型和产品代码各自维护，修改协议时要一起更新。

## 复现

使用 Python 3.10 以上、可从命令行运行的 Java。在仓库根目录执行，第二个参数指向一个尚不存在的输出目录。运行器只读本地文件，校验工具的 SHA-256，不下载依赖。

```sh
python scripts/dev/startup_models/check.py scripts/dev/startup_models/tla2tools-1.8.0.jar /tmp/tavotto-model-results
```

`tla2tools-1.8.0.jar` 是 [TLA+](https://github.com/tlaplus/tlaplus) 2026-12-16 构建的 1.8.0（提交 7c00e6c），原样存放，各组件的许可证在 jar 内。上游会用同一个网址更换 v1.8.0 的文件，2026-12-24 换过一次，合并队列因此停住，所以 CI 用仓库里的这一份。更换时把 jar 与 `check.py` 里的 SHA-256 一起改，并重跑全部模型。

每组条件写出 `case.cfg` 和 `result.log`。根目录 `results.json` 记录源码、配置和工具摘要，另有判定、退出码、生成状态数和去重状态数。在 PR 上，`sha` 是实际受检的合并提交，`pr_head` 是待合入的分支提交。单独运行时缺少的标识保留为空。用一个 TLC 线程检查全部可达状态，每组最多运行 120 秒。解析失败、超时、状态数为零、负对照没有找到指定违例或候选模型出现错误都不能通过。

以下数字来自 2026-12-21（`DesktopHandshake`、`SupervisorEpoch` 与 `WriteBack` 三行为 2026-12-22），macOS arm64，OpenJDK 21.0.8，TLC 1.8.0。各行仅列 `candidate` 配置。另有正常启动、失联、断连及故意去掉保护的对照。共 416 组，其中 49 组应通过，324 组应违反指定不变量，43 组应违反指定时序性质。

| 模型 | 生成 / 去重 | 范围 | 产品侧的对照 |
| --- | --- | --- | --- |
| [DesktopHandshake](DesktopHandshake.tla) | 778 / 486 | 至多两次启动，第二次由用户发起。区分监听、HTTP 可用、首页替换、认证成功和进入编辑。失败时区分发出终止请求、退出、回收状态和清理文件。每次启动最多三次探测，凭据至多兑换一次，登录请求断开后用同一枚最多再发三次。 | [sidecar.rs](../../../src-tauri/src/sidecar.rs)、[桌面救援](../../../tests/test_desktop_rescue.py)、[启动页恢复](../../../web/e2e/boot-recovery.spec.ts) |
| [PublishHandshake](PublishHandshake.tla) | 65 / 53 | 一次启动，调试变量、不可用的临时目录、创建失败、已有临时文件、策略拒绝、连续占用 1 至 5 次。检查监听、通知发布和退出清理。 | [桌面服务](../../../src/tavotto/desktop.py)、[真进程与 Windows 读句柄](../../../tests/test_desktop_sidecar.py)、[安装版](../../../tests/desktop_windows/test_render_edit.py) |
| [EnvironmentSelection](EnvironmentSelection.tla) | 372 / 122 | 两次明确选择在同一范围或不同项目中交错。检查最新成功写入、探测对象与授权身份、项目切换、旧回包及旧图。 | [选择与提交](../../../src/tavotto/engine/envadvice.py)、[状态合并](../../../web/src/store/envStore.ts)、[并发保存](../../../tests/test_environment_order.py)、[旧图回写](../../../web/src/store/envMutationOrdering.test.ts) |
| [BootstrapInstall](BootstrapInstall.tla) | 206 / 97 | 重复提交、安装任务启动失败、安装期间换解释器、事件与请求先后次序、第二次点击及进程重启。 | [安装](../../../src/tavotto/engine/bootstrap.py)、[状态合并](../../../web/src/store/envStore.ts)、[线程测试](../../../tests/test_bootstrap.py)、[迟到回包](../../../web/src/store/envBootstrapOrdering.test.ts) |
| [EnvironmentProbe](EnvironmentProbe.tla) | 159 / 100 | 一个解释器路径、两次选择变更和一次只读重试。检查启动、合并、作废、状态显示与保存失败。 | [解释器选择](../../../src/tavotto/engine/pool.py)、[项目决定](../../../src/tavotto/engine/projectenv.py)、[首开](../../../tests/test_first_open_environment.py)、[并发体检](../../../tests/test_engine_prewarm.py)、[环境状态](../../../tests/test_environment_adoption.py)、[版本](../../../tests/test_bootstrap.py) |
| [EditAttempt](EditAttempt.tla) | 75 / 48 | 一次改图与至多一轮修正。可在进度通知、准备环境、启动中或退出后接受取消。检查进程归属、脚本占用、候选释放、管道及提交。 | [进程与回调](../../../src/tavotto/engine/ai_bridge.py)、[切换项目](../../../tests/test_ai_figure_edit.py)、[真实改图子进程](../../../tests/test_ai_connections.py) |
| [SessionPublication](SessionPublication.tla) | 1524 / 776 | 同一端口的两次会话，桌面和浏览器两个文件名。旧进程清理与新会话发布、发现和清旧交错，覆盖同 PID 和发布失败。 | [凭据文件](../../../src/tavotto/engine/session_client.py)、[进程交错](../../../tests/test_desktop_sidecar.py)、[交接查询](../../../tests/test_handoff_render_receipt.py) |
| [ProjectStartup](ProjectStartup.tla) | 850 / 442 | A、B 和未认领的标签页，最多两次切换。初次读取加至多六次重试。列表分别模拟最慢的一项。 | [启动读取](../../../web/src/lib/startupProbe.ts)、[项目状态](../../../web/src/store/projectStore.ts)、[浏览器验证](../../../web/e2e/boot-recovery.spec.ts) |
| [SavedFrame](SavedFrame.tla) | 898 / 264 | B 中两次查看 A 的同名图，编辑后移交 B。区分磁盘、运行时、有效与损坏的归档，允许取消后回调。 | [画布](../../../web/src/canvas/panelProjectPreview.test.tsx)、[归档](../../../web/src/hooks/useFigureSnapshotPreview.test.tsx)、[双项目像素](../../../web/e2e/layout-project-isolation.spec.ts) |
| [PreviewStaging](PreviewStaging.tla) | 114 / 58 | 两个进程为同一张图预览。第一方可以迟到、取消、意外退出或在发布后等待内联读取。第二方完成发布，文件解锁后再清理。 | [临时文件](../../../src/tavotto/engine/figcapture.py)、[两种完成顺序与中断](../../../tests/test_preview_publish_atomic.py) |
| [PreviewIsolation](PreviewIsolation.tla) | 66 / 45 | 一次捕获失败与一次成功替换交错，覆盖未发布、读取被拒、恢复可读、写入失败及标记失败。 | [捕获与重建](../../../src/tavotto/engine/figsession.py)、[失败隔离](../../../tests/test_preview_publish_atomic.py) |
| [PreviewPublication](PreviewPublication.tla) | 102 / 88 | 同一键先后两次发布，第一轮任一步可失败。旧读者仍持有第一代文件，覆盖代号占用、账本缺失、序号倒退与回滚交错。 | [发布](../../../src/tavotto/engine/figcapture.py)、[强制切换持锁者](../../../tests/test_preview_publish_atomic.py) |
| [MountedEdit](MountedEdit.tla) | 136 / 82 | 带存档的同一面板，最多连续编辑两次、重开一次，覆盖同键换图、同图换键和解码延迟。 | [画布](../../../web/src/canvas/PanelView.tsx)、[实际挂载](../../../web/src/canvas/panelCrossfade.test.tsx)、[浏览器试验](../../../web/e2e/fake-realtime.spec.ts) |
| [PreviewRead](PreviewRead.tla) | 1,333 / 285 | 一份只读预览，至多替换一次。响应头或响应体可以永远没有进展，失败响应也能卡在读错误体。 | [存档读取](../../../web/src/lib/figureSnapshotPreviewApi.test.ts)、[素材核对](../../../web/src/store/validationSourceFacts.test.ts) |
| [ExportReview](ExportReview.tla) | 529 / 156 | 在 B 查看 A 的排版，两次打开导出窗口，一次正文或会话换代。用户可以取消，旧答复可在新选择后返回。 | [切换与取消](../../../web/src/store/exportProject.test.ts)、[两项目和成品像素](../../../web/e2e/layout-project-isolation.spec.ts) |
| [RefineDeadline](RefineDeadline.tla) | 111 / 66 | 单次进入精修，开副本和首图共 3 拍，重画 2 拍，允许在重画时继续输入标题。 | [引导](../../../web/src/components/onboarding/story/StoryOnboarding.tsx)、[模拟时钟](../../../web/src/components/onboarding/story/storyOnboarding.test.tsx)、[浏览器故障注入](../../../web/e2e/story-onboarding.spec.ts) |
| [VisualConsistency](VisualConsistency.tla) | 4246 / 1038 | 同源两个变体，三次请求，两次切换。允许旧请求取消后迟到。响应身份独立于可重复的版本号。 | [几何归属](../../../web/src/store/geometryAuthority.test.ts)、[渲染清理](../../../web/src/store/renderLifecycle.test.ts)、[真实画布](../../../web/e2e/render-swap-continuity.spec.ts) |
| [FirstFigureRepair](FirstFigureRepair.tla) | 2359 / 1034 | 进入单图编辑一次。首图已排在试画前，至多一次原生图幅校正与一次按下。字体结果可晚到，允许一次用户编辑、停止、源失效、移除或项目切换。 | [进编辑](../../../web/src/store/pdfRedrawOnEditEntry.test.ts)、[导出前](../../../web/src/store/pdfRedrawPrep.test.ts)、[重开](../../../web/e2e/render-swap-continuity.spec.ts) |
| [AssetHandoff](AssetHandoff.tla) | 290 / 141 | 一次点击运行、最多两次项目切换和一次清单换连接。磁盘已有同名 PDF，脚本可能失败、只生成 PNG、产生运行时图或生成其它图。旧清单可以晚到。 | [交接](../../../web/src/lib/openRequest.test.ts)、[素材刷新](../../../web/src/store/assetStore.test.ts)、[超时](../../../web/src/lib/api.restoreTimeout.test.ts)、[真实脚本](../../../web/e2e/boot-recovery.spec.ts) |
| [SaveOwnership](SaveOwnership.tla) | 351 / 182 | 两份文档，首份可能在写入时重开，外部程序也能改动磁盘。探测、写入和回执分开，冲突时还可继续编辑。 | [磁盘队列](../../../web/src/lib/autosave/diskWriter.test.ts)、[文档状态](../../../web/src/store/saveStateMachine.test.ts)、[真实保存与恢复](../../../web/e2e/autosave-conflict.spec.ts) |
| [OverwriteConsent](OverwriteConsent.tla) | 69 / 39 | 同一槽位可产生新冲突，查看摘要和确认之间可以换文档。每次覆盖只授权屏幕上那一次冲突。 | [冲突操作](../../../web/src/components/documentBanner.test.tsx)、[摘要返回后切换](../../../web/src/store/saveStateMachine.test.ts) |
| [RecentSelection](RecentSelection.tla) | 202 / 85 | 从跨项目提示、读取和丢失确认到绑定完成。允许后来一次选择失败、重开相同文档或项目切走再切回。 | [打开顺序与恢复稿](../../../web/src/store/recentOpenOwnership.test.ts)、[落盘归属](../../../web/e2e/autosave-conflict.spec.ts) |
| [DraftRetention](DraftRetention.tla) | 1548 / 864 | 同文档、同名、同时间戳的两份副本。审阅、重新加载期间可编辑、切项目再返回、替换副本、读盘失败或空间不足。随后模拟定时器、自动测量、离开窗口或手动保存。 | [副本与自动保存](../../../web/src/store/recoveryChoice.test.ts)、[重启与写盘回执](../../../web/src/store/slowSnapshotSave.test.ts)、[双标签页](../../../web/e2e/autosave-conflict.spec.ts) |
| [SaveAdmission](SaveAdmission.tla) | 465 / 244 | 等待绑定确认、重试、冲突按钮和排队期间可重新打开同名文档、切换项目再返回，或产生另一场冲突。返回后可主动再存一次。 | [等待确认](../../../web/src/store/documentUnconfirmedOpen.test.ts)、[项目队列](../../../web/src/store/projectSave.test.ts)、[失败按钮](../../../web/src/store/saveFailureActions.test.ts)、[浏览器实测](../../../web/e2e/autosave-conflict.spec.ts) |
| [DocumentPublish](DocumentPublish.tla) | 349 / 216 | 用户按所见摘要确认。生成临时文件、等待占用解除、发布后回执期间，外部版本最多改变两次。区分新建、替换失败、替换后目录同步失败。 | [单文件、占用与回执](../../../tests/test_document_persistence.py)、[项目与迁移](../../../tests/test_project_layout_save.py) |
| [WriteBack](WriteBack.tla) | 6273 / 3993 | 一次写回依次替换两个文件，外部编辑器最多改两次。身份读不出、备份失败、文件被占用、恢复失败与回滚时读不出可任意组合。 | [身份、回滚与回执](../../../tests/test_write_back.py)、[同大小同时间的外部改动](../../../tests/test_writeback_concurrent_source.py)、[逐步故障](../../../tests/test_writeback_fault_injection.py) |
| [DocumentExchange](DocumentExchange.tla) | 415 / 237 | 从最后一次成功核对开始，允许两次外部改写或删除。逐步区分首次交换、核对、恢复前的观察、恢复、再次核对以及中途退出。 | [真实退出与部分失败](../../../tests/test_document_exchange.py)、[自动保存到项目](../../../tests/test_autosave_into_project.py)、[另存副本](../../../web/src/store/saveFailureActions.test.ts) |
| [WindowHandoff](WindowHandoff.tla) | 412 / 268 | 接管、让出、分叉或启动恢复。一次上下文变化，至多两个排队动作、一次重名及一次重试。 | [编辑权与恢复](../../../web/src/store/docWindow.test.ts)、[双标签页](../../../web/e2e/autosave-conflict.spec.ts) |
| [CloseRedraw](CloseRedraw.tla) | 552 / 290 | 字段最后一次输入、一次自动重画、原稿保存和最多一次补存。试画可在回执前或后返回，也可能一直没返回。 | [关窗](../../../web/src/lib/closeGuard.test.ts)、[重开曲线](../../../web/e2e/render-swap-continuity.spec.ts) |
| [SavedInputs](SavedInputs.tla) | 4609 / 1848 | 离开文档时分别追踪当前画布和画布列表。最多两次合入已保存的来源，一次输入变化，一次所有者变化。 | [关窗答复](../../../web/src/lib/closeGuard.test.ts)、[切换判定](../../../web/src/store/figureSnapshot.test.ts)、[修改标题后重开](../../../web/e2e/render-swap-continuity.spec.ts) |
| [LeaveDocument](LeaveDocument.tla) | 3188 / 1423 | 离开旧文档时本机空间已满、磁盘冲突、写后读不到、等待时稿件变化、挂起一次写盘或等待丢失确认。目标可以是新项目、普通本机稿、恢复稿或示例。 | [稿件身份与离开](../../../web/src/store/recoveryChoice.test.ts)、[示例](../../../web/src/lib/onboarding/tutorial.test.ts)、[两种切换入口](../../../web/e2e/autosave-conflict.spec.ts) |
| [ProjectWriteQueue](ProjectWriteQueue.tla) | 256 / 184 | 一笔在途，一笔排队。回执和发出下一笔之间允许切项目、改绑、并入外部编辑、重新载入。区分绑定确认、老后端、元信息失效和失败。 | [队列与项目归属](../../../web/src/store/autosaveIntoProject.test.ts)、[元信息对账](../../../web/src/store/documentUnconfirmedOpen.test.ts)、[手动保存](../../../web/src/store/projectSave.test.ts) |
| [VectorMetrics](VectorMetrics.tla) | 65 / 36 | 两张以 PDF 定义的图。自动布局、矢量绘字、栅格化、命中框、混排段间的偏移、保存失败和退出后再调用。 | [预览与命中](../../../tests/test_preview_layout_geometry.py)、[混排落笔](../../../tests/test_mixed_math_cjk_runs.py)、[原生会话再次显示](../../../tests/bridge/test_bridge_svg_pair.py) |
| [LayerPairing](LayerPairing.tla) | 44 / 28 | 数据底图和可拖贴图共存。区分脚本自定义方法、绘制期间临时方法以及导出中断。 | [拖动与撤销](../../../tests/test_axes_layout_collections_drag.py)、[用户方法与异常](../../../tests/test_worker_svg_pair.py) |
| [SoakQualification](SoakQualification.tla) | 2291 / 1217 | 两个项目，五个读回时刻。一次延迟改写或过期显示，一次报告与记录交接，控制进程可能在写出摘要后退出失败或失联。 | [落盘与重算](../../../tests/test_browser_soak.py)、[收尾](../../ci/browser_soak_job.sh) |
| [StyleBrush](StyleBrush.tla) | 1050461 / 271827 | 两张图、两份文档。点图后等待渲染，期间可以改图、撤销、按住拖动、切换文档或按 Esc；写入后再量一次并重排边距。 | [点图套用的次序](../../../web/src/store/brushStore.test.ts)、[套用规则](../../../styleops/src/proofs.rs) |
| [StyleBrushBatch](StyleBrushBatch.tla) | 19537 / 5123 | 两张图逐张读，全部有结果后一起写。期间可以改图、按住拖动、切换文档或按 Esc，一次渲染可以出错或没有回音。 | [批量套用的次序](../../../web/src/store/brushStore.test.ts) |
| [SupervisorEpoch](SupervisorEpoch.tla) | 104666 / 37267 | 两个渲染会话共用一个 workerd，进程至多退出两次。旧会话号、旧读线程收尾与新进程的握手、开会话、渲染和强关交错。 | [会话号](../../../workerd/src/supervisor.rs)、[等待表](../../../src/tavotto/engine/workerd_client.py)、[跨进程旧号](../../../workerd/tests/supervisor_behaviour.rs)、[迟到的读线程](../../../tests/test_workerd_client.py)、[两个项目的同名图](../../../tests/test_worker_roundtrip.py) |

## 读反例

- `PublishHandshake/swallow-error` 在通知文件写入失败后仍进入服务循环，窗口拿不到端口。`first-error` 会在下一次改名原本能成功时提前退出，`repeat-policy` 则把重试扩大到了策略拒绝。`await-serve` 在监听成功但无法通知时一直等。模型把释放端口、删除自己的临时文件和撤销自己的状态凭据视为能完成的操作，未模拟持续拒绝删除、进程被强杀或多进程复用端口。
- `EnvironmentSelection/old-write` 允许慢探测在较新选择保存后覆盖它。反过来，`failed-supersedes` 把保存失败算成成功，导致仍有效的上一次选择也被丢弃。`waiting-for-second` 把作废旧图推迟到第二次选择返回，第一项已生效时旧帧仍能落到画布。`abandoned-read` 检查补读没有收尾的情形，允许用户一直留在当前项目。服务端按同一进程受理的顺序建模，界面假定需要的补读能成功，分别核对同一设置的两次操作。模型不覆盖跨进程写盘、请求在到达前乱序或网络永久中断。
- `BootstrapInstall/queue-twice` 让两个请求在第一条线程开始前都拿到执行机会，第二条线程可能在第一轮结束后才开始。`late-post` 让上一轮响应结束第二次点击的等待。`retired-boot` 让旧进程回放的进度覆盖新进程。`launch-stuck` 检查后台线程未能启动时能否离开运行态。模型分开检查服务端和界面，覆盖一轮后台安装、一次重复提交、两次点击与一次重启。它假定进程身份唯一、底层操作最终返回，不证明网络一定可达或实际磁盘可写。
- `EnvironmentProbe/old-candidate` 把用户换环境放在读取候选与准许体检之间。`join-before-reset` 让同路径的新请求等到旧探测，`delete-after-check` 在判定失效后换掉项目选择，`split-status` 把两条不同记录的解释器路径和授权拼在一起。模型用不同编号代表同一进程可观察的不同选择，假设探测最终返回。它不判断磁盘上两次相同字节的写入、跨进程配置竞争或环境能否真正导入包。实现另测原地安装后重置、重建、磁盘写满，以及用实际绘图进程核对项目环境。
- `EditAttempt/callback-leak` 中，进度投递报错后，任务已准备丢弃候选，运行进程还在。`skip-admission` 在准备环境时收到取消仍起新进程，`miss-inflight` 漏掉已经启动但尚未登记的子进程。假定系统最终完成进程启动和退出，取消由任务层接受。模型不证明进程号永不复用或退出需要多久。真实测试扣住登记前的窗口，并在删除候选时检查子进程已收回。
- `SessionPublication/unlock-before-delete` 在核对和删除之间让下一实例发布，`pid-only` 会把同一进程的新会话误判成旧的。`old-mode` 留下另一个模式的过期文件，`trust-stale-status` 让读者采用已结束进程的状态。模型仅对共同遵守锁的写者和可判定进程存活的情况给出结论。未覆盖 PID 重用、系统永久拒绝删除、跨设备共享数据目录或外部进程直接改文件。
- `DesktopHandshake/forget-credential` 在登录请求断开后丢掉凭据，服务恢复了也进不去。`endless-login` 不限次数地重发，`redeem-twice` 让服务端对同一枚凭据签发两次会话。模型同时覆盖「请求没送到」和「已兑换但答复丢失」，后者重发只会被拒绝，落到失败页。不包括失败页上由用户点击的「重新加载」，那一步由[启动页恢复](../../../web/e2e/boot-recovery.spec.ts)覆盖。
- `DesktopHandshake/kill-without-wait` 模拟启动管道中断。只发终止请求就返回，父进程仍欠一次回收。`tmp-left-behind` 和 `parsed-only` 分别遗留临时文件和坏文件，`unlink-before-exit` 让子进程在清理后又写出临时文件。模型假定操作系统允许终止进程和删除文件。Unix 的产品测试用 `ps` 在测试自身执行 `wait` 前观察父子进程，并检查本次的两个文件和相邻的对照文件。
- `ProjectStartup/id-only` 先发 A 的请求，切到 B 再回 A，旧请求的错误清空当前项目。还要检查发出时的认领代次。另一个反例 `fall-back-to-default` 说明临时读失败时再问默认项目会误开其它文档。
- `SavedFrame/reused-key` 在重开时复用已撤销地址。`late-reply` 则让旧请求在重开后分配新地址。用户可停留在查看或编辑态，已存图像只能显示，命中和写几何仍需当前编辑帧。模型假定每次读取最终得到成功或失败的答复，像素、解码与编辑后实际移交由浏览器用例检查。
- `PreviewStaging/shared-parts` 让两个进程共用临时文件，先提交的一方会拿走另一方的图。`read-latest-by-name` 允许提交后重新取同名结果，旧的编辑信息就可能配上新图。`forget-busy-writer` 在旧进程退出且句柄暂时占用时丢掉清理记录。模型按开始准备预览的先后排序。清理的前提是句柄最终释放，且同一张图随后有一次成功发布。永久占用和不再打开的项目不在此范围内。
- `PreviewIsolation/observe-after-draw` 等到捕获失败才取序号，会把新一代当成自己的旧图。`unlocked-fallback` 和 `stamp-blindly` 会把失效标记留给成功的发布者。模型只处理账本与标记的竞争，假设新一代已备好完整的文件。
- `PreviewPublication/unlocked-cleanup-after-name-reuse` 允许失败者放锁后删除后继者刚提交的目录，`publish-svg-only` 允许先切换指针再交付清单，`retry-without-bound` 在同名目录始终被占用时重试过多。模型假设单文件移动和账本替换原子完成，不覆盖超出保留期的旧读者、磁盘损坏或外部进程删文件。
- `MountedEdit/drop-on-edit` 让画布在连续编辑时丢掉上一次已显示的画面，`check-key-only` 会借用同键的另一张图，`use-before-painted` 在新图可见前允许命中。模型只覆盖跨变体候选，假设响应会到达、解码有机会执行。存档像素、挂载时刻和实际命中由组件及浏览器测试核对。
- `PreviewRead/silent-body` 可在收到响应头后一直等待。模型只要求本地计时与收尾有机会运行，允许底层网络永远不再回调。`retry-rejected` 在收到 HTTP 错误后因读错误体超时又发请求，`retired-409` 则让旧回复退出当前项目。这里假定首次连接失败后仍有剩余时间，最多补读一次。实际的 15 秒首次限额、30 秒总预算，以及脚本与写入不在补读路径上，由实现测试检查。
- `ExportReview/stale-approval` 让第一次的确认代替稍后的取消。`late-after-stop` 在用户中途取消后恢复导出请求。`switch-after-edit` 漏掉排队后对正文和会话的复核。`auto-start` 则把同意切项目当成了同意写文件。两次并行读取合成一份结果，真实请求的取消由测试逐一检查。模型到重新打开表单为止，未模拟后端导出、磁盘写入或图像内容。失败后手动重试一次仍须重新确认，次数限制和过时按钮由组件外的[状态测试](../../../web/src/store/exportProject.test.ts)检查。
- `RefineDeadline/ready-without-first-render` 在副本已就绪而渲染无回应时撤掉计时器，舞台可能一直不能操作。`extra-copy-budget` 和 `typing-extends-budget` 让副本回包和第二次输入各自续期。`old-title` 在退回快照时丢掉新输入。模型只假设计时器会推进，不要求服务器答复。每拍代表两秒，边界以组件测试的毫秒时钟复核。离开再重进、脚本路图例、真实浏览器的帧和网络均在该模型之外。
- `VisualConsistency/retain-old-image` 让第二个响应缺 SVG，旧画面和新几何被当成同一版。这里单独检查版本配对。另一个对照 `missing-first` 专查第一张图就没有画面的情形。位图的后续解码需要真实浏览器验证。
- `VisualConsistency/release-new-task` 中，旧任务收尾时释放了后来者的等待。相同错误也发生在同名 PDF 的字体请求上。导出用例检查实际文档写入。
- `FirstFigureRepair/late-facts` 中，先来的图幅校正让晚到的字体结果无法继续。`late-cancel` 则在等待期间停止，迟到的结果仍能写入。只允许接续同一面板的那次尺寸同步，旧项目和用户编辑都不允许被替换。
- `FirstFigureRepair/drop-on-press` 重现按下标题时丢掉有效回包。`apply-on-press` 抢先提交，`forget-cancel` 在取消后误用空闲状态，`stopped-while-held` 漏掉等待期间的停止。`queue-held-by-pointer` 让指针占住队列，`pointer-never-returns` 取消超时后有一条永远等不到松手的路径。模型只看同一面板一次按下和是否采用结果。浏览器用真实响应、保存回读及重开后的路径做对照。
- `AssetHandoff/late-success` 让新的一次刷新失败，再放行更早的成功。失败也必须推进请求序号。`unrelated-run` 和 `prefer-pdf` 分别查脚本没有产出指定图、只产出 PNG 时能否误开旧文件。真实脚本用例在错误回到界面前放回旧 PDF，核对错误卡、脚本运行次数和渲染请求数。换连接的次数只对某一笔首读计数，文件变化触发的另一次刷新由浏览器用例单独计数。
- `SaveOwnership/replay-unseen` 中，写入前查到磁盘原稿，下一笔排队保存拿这份原稿的版本号覆盖了它。浏览器用例用真实文件构造该次序，核对旧槽位的 PUT 数、原始字节、本机恢复副本和后一个文档的落盘内容。另有负对照检查重开后收到上一轮的成功或冲突回执。
- `OverwriteConsent/same-document` 和 `after-summary` 分别在等待用户确认和等待读取摘要期间换掉目标。确认时和真正执行前都要核对这条冲突的身份。
- `RecentSelection/newer-fails` 让后一次打开失败，只有第一次读取成功。前一次不再能接管画布。`early-copy` 检查在用户确认之前移动本机稿的行为。产品测试覆盖 200、404、503 的两两组合和两个返回顺序，共 18 组。浏览器测试还检查下一笔编辑实际写入哪个文件。
- `DraftRetention/other-tab`、`single-slot` 和 `no-space` 分别检查用户看到的版本、两个待恢复副本共存、备份写失败。`old-timer`、`measured-text` 和 `before-unload` 分开检查自动写入来源。`block-explicit` 要求确认保存仍可成功。浏览器会在真实后端运行时装入另一页写的副本，在恢复后推进页面时钟 31 秒，检查写盘次数、原稿字节和屏幕上的对象。模型把一次读改写视为原子步骤，未覆盖两个进程在本机存储的最后一次比对与写入之间同时写入。
- `SaveAdmission/unchecked-confirm` 让 A 的保存穿过等待，写了后来才打开的排版。`coalesce-across-projects` 把切回 A 后的新保存并入已经失效的旧请求。`late-get` 让迟到的重载结果收掉新的冲突按钮。这个模型只管发请求、提示归属和已排队请求能否继续。真正写盘时的版本与副本检查见 `SaveOwnership` 和 `DraftRetention`。
- `DocumentPublish/summary-path-reread` 和 `adopt-external-reply` 揭示了凭路径重新读取摘要或写入回执会借用别人的版本号。`trust-before-sleep` 揭示了重试必须重新核对内容。`replace-new-file` 模拟用替换代替排他新建。`replay-after-sync-error` 模拟已发布后重写。`external-between-check-and-replace` 单独放开最后一次复核与替换之间的外部写入，产生覆盖反例。保留这组旧协议的反例，单独核对下面的交换过程。
- `WriteBack/unknown-equals-unknown` 把两个读不出的身份当作相等，`measure-after-replace` 在替换之后才量「我们发布的版本」，两者都会让回滚用旧备份盖掉外部新版。`publish-unknown` 发布了说不清身份的文件，回执无从认领。`backup-one-at-a-time` 备份一个换一个，第二份备份失败时留下一新一旧。`adopt-external-receipt` 把外部版本记进回执。`edit-between-check-and-replace` 和 `edit-between-check-and-restore` 单独放开最后一次核对与替换、恢复之间的外部写入，仍有覆盖反例。这两处空隙产品尚未消除。模型把恢复视为一步，不含半截写入、进程中途退出、断电和目录项落盘。
- `DocumentExchange` 跟踪由应用换下、应在磁盘或恢复文件里找到的外部版本。`destructive-publish` 和 `destructive-rollback` 分别丢失第一次和第二次竞争时的字节。`reap-after-crash` 让临时文件清理误删恢复文件。`ack-after-rollback` 把已经恢复外部版本的保存报成了成功。`stalled-restore` 检查最终能否结束。这里的进程退出保留系统已经完成的文件操作。模型假定外部编辑只写正文路径，并把文件内容抽象为不同的值。它不覆盖断电、其他程序改写恢复文件、一直持有旧文件句柄的编辑器或文件系统内部的执行顺序。
- `WindowHandoff` 区分原窗口、同一文档重新打开、同一项目切走再切回和新的只读选择。`wrong-queue` 把旧动作退回给新窗口，`run-after-first` 让前一项切换后的文档收到后一项，`drop-queued` 误丢正常交接的动作。`silent-peer` 去掉超时就不能保证等待结束。模型假定磁盘调用会结束，未模拟多个写者同时争用存储，也不保证浏览器崩溃后的持久性。
- `CloseRedraw/early-close` 在首笔保存完成、试画尚未返回时答复壳可以关闭。`earlier-saved` 借用旧回执，`late-failure` 忽略补存失败，`no-deadline` 卡在试画，`always-stay` 让正常保存也关不掉。模型假定每次磁盘调用都有结果。浏览器测试仅替换壳的事件通道，并不验证操作系统实际关窗。
- `SavedInputs/raw-reference` 在成功写盘后把回填的快照误判为新编辑，导致关窗失败。`one-receipt-only` 只能识别第一次合入。`adopt-current` 将稍后编辑的内容也当作用户点保存时的内容。`derived-as-receipt` 把仍需写入的派生更新也当成已保存。模型从来源通过校验时开始，不判断图形内容。
- `LeaveDocument/project-ignores-flush` 在本机写满且磁盘冲突时换掉旧项目。`other-write` 借用另一份快照的回执，`new-primary` 在另一窗口已存进度时仍接收旧稿，`late-progress` 用模板覆盖等待期间到达的进度。`replaced-question` 和 `invisible-question` 检查无法回答确认框时队列能否继续，`borrow-answer` 让后一项的同意被前一项取走。`vanished` 和 `other-body` 在离开时仍信任已经消失或替换的副本。`primary-only` 忽略了移到恢复槽的原文。最后一次来源比较和安装在模型中是一步，不涵盖两个进程同时修改同一个本机键，也不证明持久存储不会损坏。
- `ProjectWriteQueue` 单独检查工作副本的发送目标和回执归属。移除项目、文件、修订或载入检查，会把旧回执交给后来打开的排版。`retarget-at-dispatch` 和 `inherit-foreign-revision` 会让旧快照带着用户刚采纳的新修订写回。`lose-own-revision` 会把同一队列里合法的下一笔也挡住。模型允许一次外部改绑，假设槽位可写，未覆盖多次改绑绕回相同内容、跨标签页锁或服务器内部故障。
- `VectorMetrics/layout-probe` 在自动布局时提前换用 PDF 度量，影响下一次导出的轴位置。`split-label` 中首段原点相同，后面的公式因量法不同而偏移。`copied-context` 检查回调同时保留绘制函数和上下文的情形。模型区分各阶段的度量来源。实际点坐标要用真实渲染器检查。它不预言 Matplotlib 多次重跑布局会收敛到哪一个位置。
- `LayerPairing/inspect-group` 先替换方法再判资格，普通图也会失去配对证据。跳过检查则误认脚本自定义的 `draw` 或 `can_composite`。检查器还分别验证漏掉可拖分组、把图片并入背景、成功或中断时未归还用户方法。是否确实能拖动由真实 SVG 的分组和坐标验证。
- `SoakQualification/after-exit` 中，应用关闭时文件受损，前端最后一次读回仍正确。`retry-label` 中，本次收到的是上轮的原始记录，摘要中的重试次数却已经更新。`digest-only` 中，截短后的记录与重新计算的哈希一致。真实测试分别破坏磁盘文件、改写运行标识和删除最后一行。在模型里，执行器的超时事件能结束等待。模型不证明托管平台能调度执行器，也不防范同时伪造全部记录。
- `StyleBrush/any-document` 在切换文档后仍写入等待中的图，`write-after-esc` 在取消后写入。`old-figure` 用改动之前的元素表计算，`ask-once` 在图被撤销后不再请求渲染，最后无故报失败，`write-in-drag` 在用户还按住拖动时写入，会并进那次拖动，`no-deadline` 遇到不回来的渲染无法结束。`fit-reached` 是见证例，确认收回边距的那一步确实走得到。模型不判断哪一处该写成什么值，那由 Rust 内核的证明看护。
- `StyleBrushBatch/one-by-one` 读到一张写一张，中途取消会留下改了一半的画布。`read-once` 不重读中途改过的图，`stop-at-broken` 遇到出错的图就停住。`partial-reached` 是见证例，确认有一张读不到时其余照样写得成。
- `SupervisorEpoch/sequence-only-draw` 和 `sequence-only-close` 让会话号每次启动都从头编号，先恢复的会话拿到另一条会话还握着的旧号，旧句柄于是画进或关掉别人的会话。`reused-pid` 只在号里加 PID，第二次重启复用 PID 时同样出错，所以产品的会话号还带启动时刻。`clear-all-pending` 中旧进程的读线程清掉了新进程的握手。`ignore-old-reader` 和 `refuse-stale` 看似安全，却让等待者得不到答复或会话无法恢复。模型把开会话视为一步，不含请求超时、LRU 淘汰、同规格会话复用、部分写入和反复崩溃后停用。产品在读线程不收尾时另有超时兜底。

## 结论边界

模型假定可持续执行的自动步骤最终有机会执行。截止时间只抽象成超时事件，不计算秒数。首页始终没有提交时，只能要求可见提示。探测结果、密钥、进程退出、文件和字形都以抽象值表示。模型没有覆盖所有操作系统调度、崩溃、进程回收、字体解析、导出内容或断电持久化。显示尺寸、科学语义、像素、资源和耗时仍由真实测试判断。成功率以实际场景数计算，不能把模型状态数当作启动次数。

[CI 的 invariants 任务](../../../.github/workflows/ci.yml)在托管的 Ubuntu 环境使用 JDK 21 和固定摘要的 TLC。网络下载、摘要校验、反例检查或候选验证失败会使该任务失败。运行器核对模型清单、正反对照、最后一行状态统计和反例轨迹。诊断工件 `protocol-models-<run>-<attempt>` 单独上传，保留七天。桌面程序和常规产品测试不需要 Java。
