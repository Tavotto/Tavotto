# axes 遍历、特殊 artist 与 artist family 能力层

> 原文出自 `src/tavotto/AGENTS.md`「渲染引擎核心机制」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_figure_recognition.py`、`tests/test_axes_traversal_authority.py`、`tests/test_engine_family_modules.py`、`test_parasite_axes.py`、`test_artist_families.py`、`test_worker_roundtrip.py`、`tests/test_figure_level_artists.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 80
改到: `axestraversal.ordered_axes`、`spinemodel`、`tickmodel`、`colorbarmodel`、`legendmodel`、`_cls_key`、能力表、3D 数据图元 / 箭头 / marker
主题: axes 遍历、特殊 artist 与 artist family 能力层 → `axes-and-artist-families.md`
必守要点: `fig.axes` 只许出现在白名单函数里；族模块是叶子；能力按真实 getter 实况判不按类名
-->

- **「这张图上有哪些 axes」只有 `axestraversal.ordered_axes` 一处**（看护
  `tests/test_axes_traversal_authority.py` 的源码级门禁）。它住在只依赖标准库 +
  matplotlib 的底层模块 `engine/axestraversal.py`，`manifest` 与 `overrides` 都从它取，
  谁也不反向 import 谁（2026-09-17 拆掉 manifest ↔ overrides 环时从 `manifest._ordered_axes`
  迁出，**只迁移一份、不复制**；按 artist family 继续切出来的模块——`engine/spinemodel.py`、`engine/tickmodel.py`、
  `engine/colorbarmodel.py`、`engine/legendmodel.py`——同样是叶子（族之间只许依赖 `FAMILIES` 里排在
  前面的族；`pathgeom` 是它们共同的基座，`frac_to_display` 住那里），配方门禁 `tests/test_engine_family_modules.py`，依赖清单
  `docs/architecture/figstate-dependencies.md`）。`fig.axes` 之外有
  **两族**：`ax.inset_axes()` / `ax.secondary_[xy]axis()` 挂在 `ax.child_axes`
  上；`mpl_toolkits.axes_grid1`（与 `axisartist`）的
  `host_subplot(...).twinx()` 挂在 `host.parasites` 上（**寄生轴**，#217——
  漏掉它时第二组数据整条不进 manifest，既列不出也改不了，而且不报错）。
  编号顺序是**契约不是实现细节**：`fig.axes` → 子 axes → 寄生轴，**寄生轴
  单独走第二趟**，这样改动前的那份 `axes_i` 序列永远是新序列的严格前缀，
  存量文档里的 gid 一个字节不动。寄生轴的**能力按实况判**：`position` 与
  `visible` 都是死开关（`HostAxesBase.draw` 每帧拿宿主 rect 调
  `apply_aspect`、代画孩子时从不看寄生轴自己的 visible），两条都不出字段、
  各带一个 reason code（`parasite_host_rect` / `parasite_host_draw`）；其余
  （数据范围、刻度、网格、边框、轴标签、曲线）照常给。看护
  `tests/test_parasite_axes.py` + 不变式夹具的 `InvPar` 一格。
- 特殊 artist：轴标签拖动走 `set_label_coords`（恢复时 transform 也要还原）；
  标题拖动要设 `ax._autotitlepos=False`；3D axes 暴露文字类元素 +
  position/visible（可拖动缩放；Axes3D 会按盒比例微调落位，以重建后
  manifest 的真实 bbox 为准）+ 视角（elev/azim/roll，setter 全量带三角避免
  view_init 重置）+ 轴线/背景面板/网格（x/y/z 三轴统一应用、按轴还原）+
  x/y/z 刻度组（TickSet/TickLabel 已泛化到 z；3D 不出 direction/visible）+
  投影方式 proj_type + **轴箭头**（axis_arrows 开关 + arrow_color/width/head；
  `_AxisArrow3D` 在 do_3d_projection 里用 axis3d 的私有几何助手
  `_get_coord_info`/`_get_axis_line_edge_points` 每帧现算落边，隐藏原生
  axis.line、箭头指向坐标增大端，视角旋转/换边自动跟随；matplotlib 升版
  破坏点由 test_axes3d_axis_arrows_roundtrip 看护）。
  数据范围 `xlim` / `ylim` / `zlim`（分组「数据范围」，`get_[xyz]lim`，与 2D 同一对 handler 与同一份「撤销回自动缩放」哨兵，
  `_orig_inverted` 对 3D 多记第三条轴）开放，写回走 `set_[xyz]lim`（`scriptadjust.WRITES`，整图扫描「lim」组在 `AdjGrid3D` 上验过）；
  3D 没有对数轴语义，`_positive_log_range` 对它直接放行。盒内的 spines / scale / invert 仍禁用。看护 `tests/test_axes3d_limits.py`。
- **3D 轴上的数据图元进元素表（2026-10-18，ADR 0135；用户的「三维连续场云图」曲面 / 底投影 / 色条一样也点不中）**：
  `Poly3DCollection`（surface / trisurf / bar3d）→ `axes_i.fill_j`、`Path3DCollection` → `scatter_j`、`Line3DCollection` →
  `linecoll_j`、`QuadContourSet3D` → `collections_j`、`Line3D` → `lines_j`——**与 2D 共用同一段登记**
  （`_collection_gid_prefix` 唯一出处，序号仍是所属列表下标；2D 的 gid 一个没挪，3D 以前没有这些 gid）。
  **只放 3D 下真生效且重放一致的字段**：颜色 / 色图 / vmin / vmax / 透明度 / 线宽 / 线型 / 花纹 / marker / 大小（各族
  按 2D 同一张能力表，`collection_caps()` 实况）。**不放**：Collection / Patch 的 `zorder`（`computed_zorder=True` 时 `Axes3D.draw` 每帧按深度重写，只对这两族，
  三版读源码核实；`manifest._without_dead_zorder`；脚本关了 `computed_zorder` 才给）——**`Line3D` 的 zorder 是活的、照给**（Codex #1159 P1）、位置 / 数据偏移 / `set_data_3d`、`depthshade`
  下的逐点颜色与深度 alpha。**不可拖**（`draggable=False`，前端落到 ADR 0100 的 `series` 理由）；面状色图集合代理宿主
  子图那条（`_is_area_field`）对 3D 不成立。实测坑与对策（三版 matplotlib 一致）：
  * 3D 集合的 `get_facecolor` / `get_sizes` / `get_linewidths` 读到的是**深度排序后**的上一帧——字段值与 handler getter
    一律走脚本顺序的那份（`overrides.collection_face_rgba` / `collection_edge_rgba` / `collection_sizes` /
    `collection_linewidths`，`_sizes3d` / `_linewidths3d` / 未排序的 `_facecolors`）；`pathgeom._drawn_offsets` 用 draw 时的
    `_offset_zordered`，逐点大小的散点轮廓才对得上号；
  * `Poly3DCollection` 的面色 / 边色 / alpha **与应用顺序无关**：mplot3d 的 `set_alpha` 烤进 `_facecolor3d`（`None`
    清不掉）、`set_edgecolor` 按当时的 alpha 合成，热会话逐步累加与冷启动重放因此分叉。改完一律按原始设定 + 此刻 alpha
    规范化（`overrides._canonical_poly3d_colors`，经 `_set_coll_color` / `_set_alpha_pinned`）：三者设定都回到脚本原样时放回首次触碰前
    记下的四份数组（`_POLY3D_NATIVE` 快照，撤销逐位回到 mplot3d 留下的状态），否则按原始设定 + 此刻 alpha 重建（口径同 2D
    `Collection.set_alpha`，alpha 同时落在面与边上）；
  * `Axes3D.draw` 只给**可见**集合重投影：隐藏的元素几何按此刻视角补投影（`manifest._refresh_hidden_3d_projections`），
    否则先转视角再隐藏热态 ≠ 冷启动，写回 409；
  * `linewidth=0` 的集合上虚线被缩放成全 0，SVG / PDF 的 `set_dashes` 抛 ValueError——Collection 的线宽 / 线型 setter 之后
    `overrides._heal_zero_dashes` 把全 0 的 dash 退成实线（`_us_linestyles` 原样保留，2D 同样受益）；
  * 超点数预算（160×160 曲面）退回 bbox 且**早退**（不展开每个面）。
  独立 `ScalarMappable` 色条与共用 Norm 实例的曲面 / 3D contourf 因为登记了而自动是色阶兄弟（`scale_siblings` 没改）：
  从色条改 cmap 三者一起变、撤销回自定义色图；从曲面改 cmap 只改曲面（兄弟窄 override 压过广播，同 2D）。
  3D 的容器（误差棒 / 茎 / 柱）与 `Patch3D` 暂不做：成员**全部**（含 stem 的 baseline）不当独立曲线登记，如实留在 `unsupported`；
  2D 的 stem baseline 仍是单独可编辑的普通曲线（Codex #1159 P2）。
  看护 `tests/test_mplot3d_data_artists.py`（含 `tests/support/mplot3d_probe.py`）与 `tests/test_invariants_engine.py` 的
  `Inv3D` / `Inv3DP` / `Inv3DS` + `K-3d-*`。存量缺口（共用 Norm 的两个 mappable 各叠窄 `vmin` / `vmax`，2D 同样复现）见 ADR 0135「不做」。
- **图内箭头（FancyArrowPatch）**：脚本 `add_patch` 的独立箭头 manifest 带
  `arrow_endpoints`（figure 分数、y 向下），可整体拖动 / 拖单个端点
  （override `endpoints_frac`=[ax,ay,bx,by]，setter 经箭头自身 transform 逆变换
  后 `set_positions`）；arrowstyle / linestyle 两类箭头都可改
  （识别不出的自定义样式报 "custom"，选它=不动）。前端交互语义见
  `docs/rules/frontend/hit-and-selection-geometry.md`「图内箭头交互」。
  * **改线型只虚杆、头保持实线（2026-11-11，TVD-AVZ0）**：matplotlib 对整条箭头（杆 + 头）
    一起加虚线，`->` 的头被切碎。`("arrowpatch", "linestyle")` 的 setter 装一个实例级 draw 钩子
    （`_SolidHeadRenderer`：一次 draw 里第二个起的不同 path 对象用实线画），restore 拆钩子；
    脚本自己画的虚线箭头不碰。`simple` / `fancy` / `wedge` 只有一条轮廓，照旧整体虚线。
    导出 .py 时脚本用同一画法的公共 API 版复现（`scriptadjust._arrow_dashes` / `_SolidHead`：实例级 draw 钩子 + 包一层
    renderer，间隙色那一遍按前景色认而不是私有的 `_dash_pattern`）；改这里的判据要两边一起改，`tests/test_script_adjust*.py`
    的整图扫描（`AdjText`，箭头样式采 `<|-|>`）盯着头是不是实线。
    看护：`tests/test_arrow_dashed_solid_head.py`。
  * **纯箭头注释同样可拖（2026-09-24，用户的流程图：10 根箭头全是
    `ax.annotate("", xy=…, xytext=…)`，一根都拖不动）**。annotate 的 arrow_patch 每次
    draw 由 `update_positions` 按注释的 `xy` / `xyann` 重定位——**改 patch 下一帧就弹回**，
    这条事实不变；变的是 setter 改的对象：`endpoints_frac` 落到**注释本身的两个锚点**
    （`overrides._set_annotation_arrow`：头经 `xycoords`、尾经 `textcoords` 的变换逆算，
    先写 `xy`——'offset …' 的尾以头为原点），`[尾, 头] = [xytext, xy]`，与独立箭头的
    posA / posB 同口径（未扣 shrink）。manifest 的端点**从注释算**（`annotation_arrow_display`），
    不读 patch 上一帧留下的像素缓存。拖过的注释 `annotation_clip=False`：'data' 锚点离开
    数据范围时 matplotlib 默认整条不画，而端点是 figure 锚定的。原样是 `_AnnAnchors`
    （xy / xyann / clip 三样），只活在 originals 里。
  * **只对「逆算得回去」的开放**（`annotation_arrow_owner`，判不出就不宣称）：文字为空、
    两端坐标系都是 renderer 无关的可逆写法——'data'、'{figure,subfigure,axes}
    {points,fraction}'、尾端另加 'offset …'，以及它们的二元组。**'pixels' 不算**
    （#552 评审）：逆算出的是应用那一刻 dpi 下的原始像素值，导出换 dpi 后像素值不变、图幅
    变了，箭头落到别处（热态 ≠ 导出）。points 系的负值**不换参考角**：3.8.4 / 3.10.8 / 3.11.1
    的 `_get_xy_transform` 都从左下角线性延伸，拖过参考边坐标变号照样落在请求处
    （`test_points_anchors_dragged_across_their_reference_edge_stay_put` 钉住）。**'fontsize' 也不算**：变换按注释当前字号缩放，
    端点先落、字号后改时锚点跟着字号漂，而 `_must_replay` 不因字号变化重放端点——为一条
    看不见的空注释的字号把它拉进几何档不值得。points / fraction 与 dpi、字号都无关。Artist /
    可调用对象 / Transform / Bbox / 'polar' 不出端点。**有字的注释不出端点**：箭尾从文字框
    算，拖尾巴就是拖字，字自己已能拖（`pos_frac`），两条 override 写同一个 `xyann` 只会互相
    盖写。
  * **「可拖」始终绑在「此刻是纯箭头注释」上**（#552 评审）：有字的注释被清空文字、拖了箭头、
    再恢复文字——端点那条 override 还在列表里但**失效**：setter 按这一轮将要落成的文字
    （`state.pending` 里的 `text`，没有就是此刻的文字）重新裁决，不是纯箭头就把锚点放回
    脚本原样、不发 warning（warning 会阻断写回，而它只是失效）；**裁决一变就重放**
    （`_must_replay` 比这一轮的裁决与上次落下的 `_mm_endpoints_live`），文字变了而端点值没变
    时也会被重新裁决。**不是每轮都重放**：constrained / tight 布局在锚点落下后会重排，热态每轮
    重算会追着布局走，与只算一次的全量重放分岔（等价矩阵写回腿像素门实测 409）。判据不看
    列表序，热态与全量重放判出同一个结果。「失效」这个裁决**留在记号上**（`False`，只在端点
    override 被撤掉时清）：清掉的话下一轮无变化的渲染把 None ≠ False 当成裁决变了、再撤一次
    锚点，恢复文字后用户拖过的字被拽回去（#552 第五轮评审）。
  * 看护：`test_arrowpatch_endpoints_and_style_roundtrip`（独立箭头）、
    `test_annotation_endpoints_bind_to_empty_text_through_clear_drag_restore`、
    `test_pure_arrow_annotation_drags_via_its_anchors`（出 / 不出端点的判据、拖完不弹回、
    导出 PDF 在新位置、还原逐位）、`test_pure_arrow_annotation_head_dragged_out_of_axes_stays_drawn`、
    等价矩阵 `s3-pure-arrow-annotation`（含写回后重开）与
    `test_text_annotation_arrow_never_exposes_endpoints`。
- **独立形状（Patch family）可拖动（2026-09-21，用户的流程图脚本：框拖不动）**：
  `ax.patches` 里登记成 `patch` 的形状 `draggable=True`，manifest 的 `anchor` 是
  **包围盒左下角**（figure 分数、y 向下，`Patch.get_window_extent()` 不需要
  renderer），`drag_prop == "pos_frac"`——与文字同名、同一套前端交互。setter
  `overrides._set_patch_pos_frac` 不逐类写位置（Rectangle 是 `set_xy`、Circle 是
  `set_center`、Polygon 是顶点数组…），而是把平移**叠在 artist 级 transform 上**
  （`ScaledTranslation` 记英寸、挂 `dpi_scale_trans`：导出改 dpi 时平移量不变），
  一份实现盖住整族与用户子类；基准 transform 记在 `_mm_pos_base`，每次应用先回到
  基准再量，重放 / 二次拖动才幂等；原样 = 基准 transform，还原即放回。`pos_frac`
  已在 `_FRAC_ANCHORED`，图幅 / 子图落位一变照样重放。**柱不拖**：它们进了柱形
  系列（skip_ids），位置是数据。框里的文字是独立 Text，引擎侧拖框只挪框；「拖框带着框里的字
  与连着框的箭头」是**前端**按几何判的（2026-09-24，`lib/elementGeom.patchContents`，全文见
  `docs/rules/frontend/hit-and-selection-geometry.md`）——每件内容写自己的 `pos_frac` /
  `endpoints_frac`，引擎这边没有新机制。
  看护：`test_patch_shapes_are_draggable_via_pos_frac`、等价矩阵 `s7-patch-drag`
  （含写回后重开）。
- **整张图 / SubFigure 上直接挂的元素一处登记（2026-11-12，ADR 0100 修订）**：`manifest._register_figure_level`
  登记 `texts` / `legends` / `patches` / `lines` / `images` / `artists` 并递归进 `subfigs`；`fig.add_artist` 不按类型
  改道，`artists` 按族分派到与子图里同一套角色。gid：根图 `fig.<列表>_j`（`texts` / `legend` / `artists` 是已发出的
  名字），SubFigure 是 `fig.subfigs_k.<同上>`。图级形状 / 文字 / 线可拖（线是 `("line", "pos_frac")`，与形状同一套
  transform 平移；子图里的曲线不宣称）。`ConnectionPatch` 不出端点（两端归 xyA / xyB）。SubFigure 里的图例按
  `transSubfigure` 换算。SubFigure 子图的 `position` 仍是局部分数（兼容取舍，见 ADR）。
  看护：`tests/test_figure_level_artists.py`。
- **子图里位置不是数据的线可拖（2026-11-18，ADR 0100 修订）**：`ax.lines` 里的线按 **transform** 判，不按所在
  列表判。`manifest._layout_anchored_line`：x、y 都不经过 `transData`（沿 matplotlib 依赖图 `_parents` 找），并且挂在
  `transAxes` / `transSubfigure` / `transFigure` / `dpi_scale_trans` 上 → `draggable=True`，与图级的线同一套
  `("line", "pos_frac")`。数据曲线、`axhline` / `axvline`、`get_[xy]axis_transform()`、`transData + 平移`、
  认不出依赖的自定义 transform 都不拖；3D 与色条轴不拖。
  看护：`tests/test_axes_layout_lines_drag.py`。
  **逐段 / 逐点（2026-11-19）**：可拖且顶点 ≤ `LINE_POINTS_MAX` 的线出 `line_points`，`("line", "points_frac")` 写全部顶点
  （2 到 `LINE_POINTS_MAX` 个，双击加 / 删拐点会改个数），整条平移也写它；pin 表与 `pos_frac` 共用、带 `points` 标记。看护 `tests/test_layout_line_points.py`。
  集合与位图同一条判据（`_layout_anchored_artist`：散点看 offset transform，线组 / 图形集合 / 位图看自己的
  transform；`ContourSet`、`FigureImage` 不拖）；量框只有 `pathgeom.layout_extent`（锚点与 setter），选中框
  `layout_ink_extent`；平移 `overrides._set_translated_pos_frac`；可拖的位图包 SVG 组、退出合成、不代理回宿主。
  看护：`tests/test_axes_layout_collections_drag.py`。
  `ax.table` 同一套（`artist` 角色，`("artist", "pos_frac")` 按类型分派到平移）；看护 `tests/test_axes_table_drag.py`。
  标准 `Table` 的 `get_window_extent` 会改格子宽高，自动字号只会从当前值缩小。首次量框前记住各个标准 `Cell`
  及文字的位置、格子宽高和字号，登记结束和每次重放前恢复。临时导出和缩略图先按当前图幅排一遍格子，结束时恢复
  已显示的排版和编辑参数，失败也要恢复。撤销和 native 放行按原始输入重放，脚本继续运行后再登记时
  重新读取输入，不给已替换的格子写回旧值。看护 `tests/test_table_layout_replay.py` 和 `tests/bridge/test_bridge_svg_pair.py`。
- 散点 marker 可整体替换（set_paths，首改前缓存原始路径，"original" 还原）；
  散点/扁平线的 bbox 走 `_padded_bbox`（PathCollection 用 datalim 换算，零厚度边
  垫 4px，否则进不了 manifest）。
- **Artist family 能力层（2026-08-21）**：`_cls_key` 从「逐个类名的 isinstance 表」
  改成**按 family 认**——任何 `Patch` 子类归 `patch`、任何 `Collection` 子类归
  `collection`、认不出来的 Artist 归 `artist`。**唯一的例外是线组**
  （`LineCollection` / `EventCollection` → `linecoll`，排在 `collection` 之前）：
  它对外那套 prop 名是 `color`（Line2D 口径）而不是 `edgecolor`，gid 也是
  `axes_i.linecoll_j`，两者都已经发出去了——族抽象省的是实现里的重复，不是
  改掉已承诺接口的理由（裁决记在 `docs/audit/2026-08-21-matplotlib-source-audit.md` §14）。同一条 prop 只写一次：
  `_COLLECTION_CAPS` / `_PATCH_CAPS` / `_GENERIC_CAPS` 三张表经 `_install_caps`
  （**setdefault**，族里的专用契约永远优先）注册给 family key。于是 pie 的
  Wedge、axhspan 的 Rectangle、stairs 的 StepPatch、`pcolormesh` 的 QuadMesh、
  `contour` 的 ContourSet、`eventplot` 的 EventCollection、以及**用户自己继承的
  子类**都不用再各写一份。完整对象模型与支持矩阵在
  `docs/architecture/matplotlib-artist-capability-map.md`，升级 matplotlib 走
  `docs/ci/matplotlib-upgrade-checklist.md`。
  * **能力按真实 getter 实况判，不按类名**（`collection_caps()`）。颜色映射中的
    Collection **不给 facecolor**：它的 facecolors 每次 draw 由
    `update_scalarmappable()` 从数组重算，`set_facecolor` 在屏幕上一个像素都不
    会变（3.10.8 / 3.11.1 实测一致）。`pcolor` 的 PolyQuadMesh 与 `hexbin` 的
    PolyCollection 都是 PolyCollection 的子类却永远映射——按类名开放就是
    「界面说改了、画面没动」。反过来 **stroke 对任何 Collection 都开放**：
    此刻没有边不代表加不上边（给 pcolormesh 加网格线是常见需求）。
  * **渐变色带出 `gradient` 而不出 facecolor**（ADR 0167）：`gradient_detect` 认出「≥ 8 条同向轴对齐、逐条一色、颜色在变」的
    PolyCollection 时，manifest 发两端颜色（起端 / 止端按屏幕方向）；`_gradient_apply` 按原两端连线上的位置重新配色、从
    `_mm_gradient_base`（第一次改之前的逐条颜色）算，热态 == 重放；基准与还原值取**源颜色设定**（`_original_facecolor`），不取合成了 Artist alpha 的 `get_facecolor()`。
    override 值带 `screen_start`（"high"/"low"，manifest 发出），引擎按数据坐标顺序配色、不依赖 setter 运行时的坐标变换（`invert_y` 与它同序）；缺失时才退回当时变换。没认出的填充一个字节不变。
  * **渐变峰的图例色块跟着改**（ADR 0167 修订）：`gradient_legend_candidates` 在同一子图里找两端原色对得上的色块（`gradient_swatch_groups`，
    序号只按数据坐标），互相唯一才自动配；`gradient` 的值记 `legend: [集合, 色块] | null`，`_gradient_apply` 先还原上次跟着改的那块再改新的。
  * **gid 一个都没变**：`axes_i.scatter_j` / `axes_i.fill_j` / `axes_i.patches_j`
    的序号取的一直是所属列表（`ax.collections` / `ax.patches`）的下标，不是
    「第几个散点」，所以把从前没登记的那些补登记进来不挪动任何已有名字。
    被 stem 容器消费掉的 markerline 另外登记**旧 gid 别名**（只进 `state.index`、
    不进元素表）——历史 override 仍落在同一个 artist 上，界面上不多出条目。
  * **Collection 的包围盒有第二条路**：多数 Collection 的 `get_window_extent`
    回的是无穷大空框（`pcolor` / `hexbin` / `contour` / LineCollection 实测都是），
    老代码判 `width<=0 and height<=0` 恰好成立，于是元素被**静默丢掉**。退路是
    `get_tightbbox(renderer)`（公开 API，与裁剪框求交，永远有限、永远在子图里）。
    已经量得出有限框的继续走原路，包围盒一个像素不变——写回自检比的就是它。
  * **认不出来的 Artist 只开 `visible` / `zorder`**，不开 alpha：前两者由 draw
    的公共机制兑现、任何子类都逃不掉，alpha 要靠每个 artist 自己在 draw 里读。
    宁可少开放，不可开放了却不生效。
  * **manifest 多一个可选的 `unsupported` 诊断清单**（`manifest.census`，
    instrument 时采一次，不是每帧）：画在图上、既没进元素表也不是结构件的那些，
    按类名 + 归属报出来。容器消费掉的成员不算漏。旧前端不认识这个键会原样忽略，
    写回自检只比 gid 集合与几何。
  * **花纹两项（图案 / 线宽）在柱形与形状上同口径可编辑（2026-10-08，Windows beta 用户的分组柱状图：
    选中「柱 7」，纹理一栏写着「由脚本生成」）**。`hatch`（预设 + 重复字符的密度档位，`HATCHES`）、
    `hatch_linewidth` 对 `patch` / `bar` / `bar_series` 三处发字段、注册 setter；系列级的 `ALIAS_GROUPS` 一行点名这两项
    （广播与单柱叠加时撤销才回得到脚本原样）。**`hatch_linewidth` 按真实 setter 是否存在发，不按版本号**：它是
    3.10 起的 per-artist 属性（之前只有全局 `rcParams['hatch.linewidth']`）。旧版本上重放新存的 override 是**静默
    空操作、不报 warning**（warning 会阻断写回，而用户在界面里已经找不到那一行去撤它）。
    **纹理颜色 `hatchcolor` 是第三项（#874 第二步，2026-10-12；先决的钉住修复见 `override-application-and-replay.md`）**：
    `patch` / `bar` / `bar_series` 三处发字段、注册 setter（`_PATCH_CAPS` 一行 + `bar_series` 的 `_bprop` 一串 + `ALIAS_GROUPS`
    点名）。**按真实 setter 判（`hasattr(pt, "set_hatchcolor")`），不按版本号**：只有 matplotlib ≥3.11 发——≤3.10 的花纹色是边色的
    副产品（每次 `set_edgecolor` 覆盖），独立编辑会被下一次边色 / 不透明度写入冲掉，不发比发一条改了又回去的好；
    旧版本重放新存的 override 同样是静默空操作。manifest 形状：`{"prop": "hatchcolor", "type": "color", "value": "#rrggbb",
    "follows_edge": bool}`——`value` 是**画出来的**色号（跟随边框时是边色的实况），`follows_edge` 说它为什么是这个色；
    写回取 `'#rrggbb'` 或字面量 `'edge'`（前端 `controls/HatchColorField.FOLLOW_EDGE`，严格同源）。`value_original` 走 `_field_values`
    的口径（hex）。**Collection（`fill_between` / 散点）第一版不做**（它们的 alpha 钉住照旧）。看护 `tests/test_hatchcolor_editing.py`、
    `tests/test_hatch_mode_restored.py`（撤空后模式回到「未设」）。
    Collection（`fill_between` / 散点）的 `hatch` 不变，没有线宽项。
    **散点标记只有线条（`|` / `x`…）时不发 `hatch`（2026-12-25）**：按标记路径有没有面积判（`manifest._paths_have_area`），不用
    `is_filled()`；已带花纹的照发，好清掉。看护 `tests/test_scatter_hatch_offered.py`。
  * **颜色字段不把「没有颜色」显示成一个实色（2026-09-19，#427）**：`overrides.to_hex`
    见到 alpha 为 0 的颜色报 `NO_COLOR`（`"none"`）——没设边色的 patch、`'none'`、空心
    marker 都是；半透明照报 RGB（alpha 另有字段）。之前 `mcolors.to_hex` 默认丢 alpha，
    透明黑显示成 `#000000`，检查器摆出一条并不存在的黑边。Patch 族的 `facecolor`
    走 `manifest._patch_face_hex`：`fill` 是这一组的开关，关着时字段值仍是**开了会画
    的那个色**（`_original_facecolor` 配 artist 的 alpha 重算，与 `bbox_visible` 下的
    `bbox_facecolor` 同一模型；界面 `visibleWhen: FILLED` 收起它）。前端 `ColorField`
    认 `NO_COLOR` 画成「无」色块，两侧常量严格同源（`tests/test_no_color_pair.py`）。
  * 开发工具 `scripts/dev/matplotlib_artist_census.py`（`--api --with-seaborn`）
    普查任意脚本或代表性 API 的 artist 图与 Tavotto 覆盖度。**只用于开发/审计，
    产品路径不依赖它**——`instrument()` 的语义化遍历才是权威。
- **画不画只有一个判据（2026-09-24，用户的 PRB 双联图：两张 `set_axis_off()` 的 imshow
  位图，点左图右缘选中的是右图看不见的「Y 刻度文字」）**：`axestraversal.axis_drawn(ax,
  which)` 与 `frame_drawn(ax)`，与 `Axes.draw` 同一个合取式——`axison`（3D 轴**只看**
  `_axis3don`：`Axes3D` 自己把 `axison` 置 False）× `Axis.get_visible()`，边框 / 背景再乘
  `get_frame_on()`。轴不画时它的刻度组、单条刻度、轴标签在 build 里以 `not_drawn` 丢掉
  （正常缺席，不报进 dropped 诊断），`spine_geometry` 整侧不出，`_axes_fields` 经
  `_axes_prop_drawn` 收掉按了不生效的刻度线 / 网格 / 边框 / 背景色旋钮；只关边框时四侧
  命中区仍在（刻度控得了）、`visible` 如实报 False。轴标签 Text 的 `.axes` 是 None，宿主
  取登记时挂的 `_mm_drag` / `_mm_axis`。
- **面状色图集合与位图同一个几何代理（2026-09-24，同一用户的三联图 (b)(c)：pcolormesh 铺满
  子图，子图拖不动）**：`manifest._is_area_field`——QuadMesh / TriMesh / PolyCollection（含
  pcolor、hexbin、tripcolor）/ 填充的 ContourSet，且 `color_mapping_is_live`——与 imshow 一样
  发 `resizable` + `geom_gid = 宿主 axes`；不填充的等值线、散点、线组不算（子图里有空白可点）。
  宿主 `position_locked`（次坐标轴 / 寄生轴）时**位图与网格都不宣称**，与色条代理同一判据
  （插图 ADR 0100 起不再锁：落 position 时摘下定位器）。
  代理元素的 bbox 与 `clip_bbox` 求交（前端拿它出吸附参考线、当键盘轮换探针），别的角色
  仍是数据范围口径。看护 `tests/test_figure_recognition.py`、
  `test_manifest_geometry.py::test_quadmesh_outline_is_clipped_to_what_is_drawn`。
- **`ax.artists` 里的锚定框与插框可拖（ADR 0100）**：`AnchoredOffsetbox` 一族（`AnchoredText`、
  `AnchoredSizeBar`、`AnchoredDrawingArea` …）与 `AnnotationBbox` 仍按 role `artist` 登记，但
  `draggable = overrides.offsetbox_draggable(art)`（manifest 与 setter 同一判据；AnnotationBbox
  按 `boxcoords` 查注释那张可逆表，'offset pixels' 不宣称），`anchor` 与 setter 量同一个框
  （`offsetbox_frame`：AnnotationBbox 不含箭头）。拖过之后框**以左下角挂在写下的点上**（锚定框
  改 lower left + borderpad 0 + figure 分数锚点；AnnotationBbox 改 box_alignment (0, 0)），原样
  记在 `_mm_offsetbox_native`、撤销放回——保留原挂点再平移的话框的像素宽高随 dpi 不成比例，
  预览与 manifest 两次成图差 0.1–0.3 mm。`AnchoredOffsetbox.draw` 不开 SVG 组，`manifest._svg_group`
  给它包一层（只多一个 `<g id=gid>`，别的后端 `open_group` 是空操作），前端的乐观预览才找得到它。
  插图 manifest 带 `inset_of`（宿主 gid），前端拖宿主时带着挪过的插图。看护 `tests/test_drag_coverage.py`。
- **框里的文字可编辑**（2026-10-26 用户反馈：`AnnotationBbox(HPacker([TextArea, TextArea]))` 的柱上标注改不了字）：
  登记框时顺着 OffsetBox 树（`AnnotationBbox.offsetbox` / 锚定框自身 → `HPacker` / `VPacker` → `TextArea._text`）把每段非空
  文字登记成 role `text`，gid `<框的 gid>.texts_k`（`manifest._register_offsetbox_texts`）。文字、字号、颜色、字重、字体照常走
  text handler，TextArea 每次 draw 现量、框随之变大变小；**落位归打包器**：不宣称可拖（拖的是外框），`rotation` / `ha` / `va` /
  `zorder` 按 `_mm_offsetbox_box` 从字段里拿掉（`_OFFSETBOX_TEXT_FIXED`）；外框隐藏时不输出其中的文字（看不见的字不可点、不进预检）。
  叶子还收 `DrawingArea` / `AuxTransformBox` 里 `add_artist` 进去的 `Text`（`AnchoredDrawingArea` 一族、比例尺标签同理）。
  `fig.add_artist(...)` 贴在整张图上的锚定框 / 插框按 `fig.artists_j` 同一套登记（外框可拖、框里文字可编辑）；图级的其他
  artist 仍不登记。框里的文字带 `drag_host`（外框 gid）：按住它拖起来时前端 `inFigureMoveOf` 改拖外框（方向键同一处），
  点一下仍是选中这段字。看护 `tests/test_offsetbox_text.py`、`web/src/canvas/dragCoverage.test.tsx`、`e2e/drag-coverage.spec.ts`。
- 面板翻转（flip_h/flip_v，先翻转后旋转）：导出按 dpi 位图嵌入
  （show_pdf_page 无镜像；flipH = 行倒序 + 旋转 180°），与 opacity<1 同一取舍。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- `fig.axes` 只许出现在白名单函数里
- 族模块（`axestraversal` / `spinemodel` / `tickmodel` / `colorbarmodel` / `legendmodel`，基座 `pathgeom`）是叶子、只依赖排在前面的族、只迁移一份、`HANDLERS` 只经展开登记、`RESTORE` 必须并进 `_RESTORE`
- 编号顺序 `fig.axes` → 子 axes → 寄生轴是契约
- 能力按真实 getter 实况判不按类名（映射中的 Collection 不给 facecolor）
- 认不出的 Artist 只开 visible / zorder
- 纯箭头注释拖动写注释锚点、有字的不出端点
- 独立形状可拖（`pos_frac`，平移叠在 transform 上、先回基准再量）
- 画不画只问 `axis_drawn` / `frame_drawn`
- 面状色图集合同位图代理宿主（3D 轴上的不代理）
- 3D 数据图元与 2D 同族同 gid 规则、只放真生效的字段、zorder 被深度覆盖不放、面色 / 边色 / alpha 与顺序无关、隐藏的补投影
- **曲线与网格线的线型原样（2026-12-23）**：`Line2D.get_linestyle()` 对自定义虚线只回 `'--'`，当原样会在撤销时把脚本的虚线换成标准虚线。
  原样一律经 `overrides._get_line_ls` 取（自定义的回 `(offset, seq)`）。看护 `tests/test_undo_custom_dash.py`。
