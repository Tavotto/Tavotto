# 排版标注与矢量编辑工具（ADR 0208 第 2 期、ADR 0212 第 5 期）

> 2026-11-25 新写（ADR 0208 第 2 期 ②），速查行在 `codex-plugin/AGENTS.md` 的「按改动路径找细则」表里；这里是这一主题的**唯一全文**。
> 2026-11-26 补上改已有矢量对象的两个工具（ADR 0212 第 5 期 ①）；同日补路径锚点逐点编辑（第 4 期，细则在 `references/layout-annotate.md`）。
> 看护用例：`tests/test_mcp_layout_annotate.py`（真 stdio + 真 worker：读场景 → 方案 → 写入 → 撤销、快照子图不量、摘要不对拒写）、
> `tests/test_mcp_layout_edit.py`（同上，编辑补丁）、`tests/test_layoutannotate.py` / `tests/test_vectoredit.py`（引擎层）、
> `tests/test_mcp_server.py::test_tools_list_shape`。

<!-- agents-route
sheet: codex-plugin/AGENTS.md
order: 135
改到: `tavotto_(layout|reference)_*`
主题: 标注/待办/绑定 → `layout-annotate.md` `suggest-todos.md` `layout-binding.md`
必守要点: 量子图同成品；写入带 echo_digest
-->

- **只翻译**：读排版、求解、核对、复述、写入、撤销全在 `engine/layoutannotate.py`（加）与 `engine/vectoredit.py`（改）。桥只做三件 MCP 才有的事：授权范围
  （`check_scope`）、每张子图的「量」、把结果压成工具结果。不许在桥里求解或改坐标。
- **量子图与成品合成同一个判定**（`bridge._layout_measure`）：带它在排版里的改动（`panel.overrides`）现跑一次导出、
  `data_points` 实测、拿这次绘制的 manifest；排版里真正冻结的（`figureOrigin`，或与子图输入对不上的 `figureSnapshot`）、
  三个运行时标记不一致或 R 脚本的、没有登记脚本的子图**在成品里不是现画的，这里也不量**（`composed_from_snapshot` / `runtime_panel` / `no_script`），只给外框。
  拿现跑的结果冒充快照里的那张图 = 对齐到一张用户看不到的图。**判据只有引擎 `layoutannotate.panel_script` 一份**（桥的 `_panel_script` 与桌面 `_vector_measure_precheck` 都调它），
  细则见 `layout-binding.md`：脚本图常规带的 `figureSnapshot` 引用 + `fileKind: "runtime"` 是活图的标记，不是冻结（#2914）。
- **`layout_edit_plan` / 写入的核对失败要说原因（#2914 F27）**：`page` 失败的 `detail` 带 `page_mm` / `bounds_mm` / `overflow_mm`（哪一边多出多少），`server._failed_text` 把它写进文字；
  方案 / 写入工具缺 `base_revision` 回 `bad_arguments`（`missing: "base_revision"`，F28），不再落成 `layout_changed`。
- **场景的矢量对象分页**：`tavotto_layout_scene` 的 `offset` + `base_revision`；一页 `vectoredit.VECTOR_OBJECTS_SHOWN` 个，顺序 = 画布 `objects` 顺序。
  `offset > 0` 必带 `base_revision`，对不上回 `layout_changed`（量子图前后各核一次），不给错位的一页。一次列全时回包与没有分页时逐字节一致；
  引导句与 `vector_objects_next_offset` / `_offset` / `_note` 只在没列全或后续页出现，由 `server._page_vector_objects` 写（引擎只切片），
  旧插件因此看不到它不认识的参数。旧引擎（无 `vectoredit.SCENE_PAGING`）照旧提示用 `select`，带 `offset` 回 `engine_capability_missing`。
  看护 `tests/test_mcp_layout_paging.py`。
- 量用的是 `open_figure` + `Session.acquire()`（唯一 worker 入口不变）；量时打开的会话 id 回在 `opened_sessions` 里，
  受会话预算约束，Agent 用完可以关。
- **写入必须带方案的 `echo_digest`**：服务端重新求解、重新核对，描述变了（哪怕复述不变）就 `echo_mismatch`。
  工具说明要求 Agent 先拿复述对照用户原话、写完把复述念给用户；认不准指哪个元素时列候选给用户选。
- 局部图（方案里的 PNG）走真合成（`layoutannotate.preview`），子图源是这次量时导出的 PDF；画不出来不让方案失败。
- **引线跟随**（ADR 0208 §六，2026-12-22）：`apply_ops` 结束时与每个 `add` 之前各算一次 `anchorfollow.follow`——目标上的锚点移动了多少，端点就移动多少
  （不按 `offset_mm` 重解，手动挪过的偏移保留）。这一批里点名 `move` / `rotate` / 改几何 / 改路径锚点的对象不碰，避免挪两次。改动记在挪了目标的那一步名下，
  桌面按步取消时一起取消。目标身份只认 `item.id` / `item.group` / `item.local_id`，不按显示名找。单落点对象按持久锚点的 `attach`（贴锚点的方位点）反推原来指着哪；连接线框按曲线实际范围收（`fit_path_box`）。画在目标里面的形状改尺寸时跟中心、不跟边（ADR 0208 2026-12-23 修订）；同一批里只改宽高的文字 / 形状仍跟目标。看护 `tests/test_anchor_follow.py`。
- **编辑**（`tavotto_layout_edit` 的 `plan` / `apply`）：补丁只点名对象 id（取场景的 `vector_objects`，`select` 筛；
  `anchored_to` 收子图短号，桥不翻译、引擎按 `panels_by_ref` 换成对象 id）。选择条件写错整次拒（`bad_select`），不当成全选。
  方案回包**不带**改后的整张对象表（`objects`），只带动到的；局部图（`vectoredit.preview_edit`）画改后的整张画布、框住改前与改后的位置。
  撤销与标注共用 `tavotto_layout_annotate mode=undo`（同一份按文件留存）。拆组 / 删除后成员不足的布局组约束在写入层去掉并写进复述（#2244）。
  几何内核没装上时四个几何操作回 `kernel_unavailable`，工具文案说明其余操作照常。
  路径锚点操作（`move_anchors` … `release_compound`）不用内核；锚点地址 `{sp, i}` 取场景 `vector_objects[].anchors`（有上限，超出只给 `subpaths` 计数），
  含义是**该条操作执行时**的状态，复述末尾的「现为」是后续地址的依据；桥与 server 不翻译、不校验地址（校验在 `vectoredit`）。
  核对的锚定端（尖端余量）取对象上落盘的 0208 锚点与本批 `move` 的锚点，**只认补丁跑完仍成立的**（端点离锚点解出的位置
  ≤ 锚点残差限；数据锚点为此现量）。只改了颜色 / 名字 / 锁定这类不改占地的字段（`vectoredit.PAINT_ONLY`）时，改之前就失败的
  同一项标 `preexisting`、不挡写入、照实说；挪了、改了形就按改后完整核对。
- **参考图复刻**（ADR 0223 第 4 期；`tavotto_reference` 的 `attach` / `outline` / `finish`，引擎 `engine/referenceimage.py`，细则给 Agent 的在 `references/reference-replicate.md`）：
  入参二选一：`path` 过 `check_scope`（越界照常拒，回包 `next` 指向 `data_base64`）、`data_base64`（同一个 10 MB 上限，编码前先按长度挡）；图经引擎重新生成一张**无元数据的 PNG**（EXIF / GPS / ICC 结构上带不出去）、SVG 只经 `svgcheck.parse_svg(tolerant=True)`（ADR 0189 受限解析，与导入同一个）再画、渐变压成纯色、PDF 只取首页；
  参考图与结构清单**只存在 `drawingsession` 账本的内存里**（随账本过期，不写进文档、项目目录或数据目录；SVG / 传内容的 PDF 的临时 PDF 用 `TemporaryDirectory`，出来就删；渲染子进程的 `render-*.rgba` 用完即删，崩溃遗留的由 `sweep_stale` 在下次接收 / 渲染时清掉，只清自己的前缀且超过 10 分钟）。回包里 `reference` 键**只在有参考图时才出现**
  （没有参考图的绘图会话，plan / apply / render 回包与以前逐字段一致）。接收不扣方案 / 写入 / 截图额度；有参考图时 `tavotto_layout_render` 缺省回对照图（同样占一张截图额度）。
  复刻用的条目全部免费（图元 2026-12-22 撤掉，ADR 0220 修订）；引擎留着 `edition` / `used_pro` 与 `mechanism.catalog_view` 三个空壳，只给旧插件配新引擎用，别当死代码删。样式变量的映射层等第 3 期合入后再接。
- 六个工具同 `tavotto_review_link mode=share` 处置：**不进** `usage.TOOLS`（走 `other` 桶，不升同意版本）；引擎没有
  `layoutannotate`（旧引擎）时不出现在 tools/list，调用回 `layout_annotate_unavailable`；有它没有 `vectoredit` 时
  只缺两个编辑工具，`select` 参数同样回这个码。

## 从零画整张机理图 `tavotto_layout_draw`（ADR 0223 修订 2026-12-24，Pro）

- 权限只在引擎 `drawhost.licensed()` 判；桥与 server 只转 `pro_required`。没有授权时不读排版、不扣轮数、不写盘。
- 宿主的模型写 SVG，这里不调模型。写法说明只有一份（`svgdraw.writing_rules`），**不要**在工具描述或 references 里另抄。
- 不带 `svg` / `edits` = 只要说明，不扣轮数；带了才扣一轮。SVG 只在 `drawhost` 的进程内存里（按项目 + 排版 + 画布，最多 16 组、每组 8 版）；写坏的那版也留着，下一次可以只传 `edits`。
- `base_revision = "new"` 表示还没有这份排版：`commit` 在文档锁里核过没有同名文件才新建。撤销回到空白排版，不删文件。
- 普通的 `tavotto_layout_edit mode=plan` 仍拒收 `draw_svg`。两个工具走遥测 `other` 桶；写入成功由引擎记一条 `mechanism_diagram`。
- 看护 `tests/test_mcp_layout_draw.py`。

## 多图排版摘要 `tavotto_layout_story`（ADR 0235 第 2 期）

- 只读、免费、不写盘、不读用户数据文件：`bridge.layout_story` 读排版 → 同一个 `layoutarrange.check_canvas`（面板白名单，名字 / 组名 / 脚本 / 画布文字出不来）→ `layoutdigest.build` + 量过的 `with_measured`，与桌面内置助手发给模型的是**同一份摘要**。回包：`digest`、`panels_by_ref`、`unmeasured`、`base_revision`。
- **不带数据含义**（那条补句没批准，也不进插件工具）、不带显示名；各图已有的「(a)」形序号标签文字（每图至多一个、≤8 字）进摘要的 `label`（隐私句 2026-12-08 已覆盖），别的画布文字一个字不带。**不进 `usage.TOOLS`**（走 `other` 桶，同 `tavotto_layout_scene`）；引擎没有 `layoutdigest` / `layoutarrange` / `layoutannotate` 时不出现在 tools/list，调用回 `layout_story_unavailable`。
- 引擎模块要登记进 `bridge.OPTIONAL_ENGINE_MODULES`（`layoutarrange`、`layoutdigest`），否则 `_optional_engine` 抛「不是登记过的可选引擎模块」。
- 看护：`tests/test_mcp_layout_annotate.py::test_layout_story_is_a_free_read_only_digest_over_real_stdio`（真 stdio）；`tests/test_mcp_server.py::test_tools_list_shape` 钉工具顺序。

## 直接排 `tavotto_layout_arrange mode=plan` / `tavotto_layout_arrange mode=apply`（ADR 0235 第 4 期，高级版）

- 两步：plan 只算不写（复述 `echo` + `echo_digest`），apply 带回同一份 `intent` / `base_revision` / `echo_digest` 才写；撤销复用 `tavotto_layout_annotate mode=undo`（同一个撤销留存，同一把文档锁）。
- 授权只在引擎 `quicklayout.plan` / `layoutarrangeapply.solve` 里判（`license.has` 登记位置不新增），**MCP 层不判权益**：无授权在起 worker 之前回结构化 `pro_required`，由 `_pro_required` 转给 Agent。
- 落位与桌面 `applyPlanToDoc` 是严格同源对（黄金向量 `tests/golden/layout_arrange_apply_vectors.json`，登记在 `docs/rules/repo/same-origin-pairs.md`）；只写一张画布的 `objects` / `page` / `layoutGroups`，**页面变了桌面就不能三方合并**，所以固定 `keep` 画布模式。
- 遥测走 `other` 桶（`tests/test_mcp_usage.py` 例外清单），工具描述预算 9000 不抬：细则放 `references/layout-annotate.md`。


**超前体验（2026-12-24）**：从零画整张目前只给 Pro 用户，开关只有 `drawhost.EARLY_ACCESS` 一处；放开给所有人时改成 False，不另写判据（ADR 0223 修订 2026-12-24 第 6 条）。
