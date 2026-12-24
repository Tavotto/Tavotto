# 色条：方向、延伸与大小

> 原文出自 `src/tavotto/AGENTS.md`「渲染引擎核心机制」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_colorbar_orientation.py`、`test_colorbar_resize.py`、`test_figure_recognition.py`、`test_colorbar_groups.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 110
改到: `colorbarmodel.py`（`_cb_reorient`、`extend`、`follow_map`）、色条轴 position
主题: 色条：方向、延伸与大小 → `colorbar.md`
必守要点: 就地结构改造、`fig.axes` 顺序不动；色阶兄弟只认 `scale_siblings`；布局归属只认显式宿主
-->

- **色条方向（2026-08-18）**：**就地**结构改造，不是普通 setter，也不是销毁
  重建。`colorbarmodel._cb_reorient`（整个色条族——`ColorbarProxy`、方向 / 延伸、
  `_cb_release_aspect` / `_cb_restore_aspect`、`colorbar_maps` / `follow_map` / 随行表——
  2026-09-18 起住在 `engine/colorbarmodel.py`，`overrides` 只展开它的 `HANDLERS` / `RESTORE`
  并在 axes position 那两处留调用点）在同一个 Axes 对象上换 orientation/ticklocation
  → 按 `_cb_place` 重算落位（竖↔横逐位可逆）→ `_reset_locator_formatter_scale()`
  + `_draw_all()` 让 matplotlib 自己重建色带/outline/刻度/xlim,ylim → 把长轴标签
  搬到新长轴（**旧轴那份要清掉**）。`fig.axes` 顺序一个字节不动 → gid 稳定 →
  撤销 / 写回 / 重开全链路照旧。落位参照取 `state.pending` 里**这一次改完之后**
  的宿主 position（只看实况的话，热会话与全量重放会算出两个位置）；用户自己
  摆过色条轴时不动它的落位，交给 position override。翻完要 `invalidate_tick_cfg`
  （locator 被整套换过）并重算 `axes_follow`。色条另有**稳定语义身份**
  `cbar:<宿主 gid>:<序号>`（manifest 的 `colorbar_key`），与 `axes_i.colorbar`
  一起登记在 index 里。manifest 还报 **`mappable_gid`**（「我给谁上色」）：
  由 `cb.mappable` 在 **`state.elements`** 里反查得来——**不是** `state.index`，
  index 里还有容器消费掉的成员别名，那些 gid 指着同一个 artist 却不在元素表
  里，界面按它 find 会扑空。脚本自己造的 `ScalarMappable` 没有登记成元素时
  **整条字段不发**（界面据此不摆那个「选中对方」的入口，见
  `web/src/components/inspector/ColorScaleLink.tsx`）。
  **两端延伸三角 `extend`**（neither/both/min/max）同样是就地结构改造，两个坑：
  ① `cb._inside` 是按 extend 切出来的那段 boundaries，**只在 `__init__` 里设过
  一次**——只改 `cb.extend` 就 `_draw_all()` 会拿 259 条边界配 256 块颜色，当场
  TypeError，两者必须一起改；② 落位其实由 matplotlib 自己的
  `_ColorbarAxesLocator` 每帧从 `get_position(original=True)` 重算，它顺手把
  `box_aspect` 改成 `aspect*shrink`，却在 extend=='neither' 时**提前 return
  不收回去**——不管这一点的话「开了又关」的色条比从没开过的宽 10%，而且回不去。
  修法是每次改 extend 前把 box_aspect 放回基线（基线在 `ColorbarProxy.__init__`
  即 instrument 时采，那一刻才是脚本原样），做完的落位与原生
  `fig.colorbar(..., extend=…)` **逐位相同**（用例是这么断言的）。翻转之后
  `_colorbar_info['aspect']=False`：落位归我们，locator 不能再按 aspect 反推厚度。
  **色条轴上的 patch 一律不登记成可编辑形状**——延伸三角就是 PathPatch，而且每次
  `_draw_all()` 都被删掉重建。看护 `tests/test_colorbar_orientation.py`。
  **色条的大小与长度（2026-09-13，用户反馈「色条拖不动」）**：色条伪元素 manifest 上
  `resizable` + `geom_gid` 指向它的轴（`axes_i`，与位图代理宿主同一机制；色条轴
  `position_locked` 时不宣称，两处判据同源），几何写的是色条轴的 `position`。
  `fig.colorbar(im, ax=ax)` 的轴带 `box_aspect=20`，`set_position` 给多宽都被
  `apply_aspect` 按回高度的 1/20——所以 `_set_axes_position` 落到色条轴时
  `_cb_release_aspect`：box_aspect 清掉、`_mm_box_aspect0` 基线清掉、
  `_colorbar_info['aspect']` 关掉（与 `_cb_reorient`「落位从此归我们」同一处置），
  三个值只在第一次记进 `_mm_cb_aspect_stash`，撤销 position 时 `_cb_restore_aspect`
  放回。`("axes","position")` 的脚本原样记 **`get_position(original=True)`** 而不是
  active：aspect 约束的轴（`aspect="equal"` 子图、带 box_aspect 的色条轴）active 是
  每次 draw 从 original 现算的结果，回灌成 original 之后再改图幅会与全新重放分岔
  （实测 6×4 改 4×6 色条轴高度 0.77 → 0.34）。看护 `tests/test_colorbar_resize.py`
  （热会话 vs 全新重放逐位相同、撤销后再改图幅仍一致）。
  **色阶兄弟（2026-09-21，用户的 PRB 三联图：从色条换色图，紧挨着色条的那块网格
  纹丝不动）**：脚本把**同一个 norm 对象**交给几块 `pcolormesh` / `imshow`、只挂
  一条色条，就是在声明它们是同一个色阶——matplotlib 眼里 vmin / vmax 经共用的 norm
  天然一起变，cmap 却各拿各的引用。判据是 norm 的**对象身份**（不是名字、不是数值
  相等），唯一出处 `colorbarmodel.scale_siblings(state, mappable)`（只在登记表里找，
  色条代理不算；**原样采不到的也不算**——`state.has_handler(a, "cmap")` 经 FollowState 协议问
  `HANDLERS`，没有数组、归线组族的 LineCollection 传了共用 norm 也不进组，它没在映射）。三处消费它：① 色条的 `cmap` setter 写到 mappable **和全部兄弟**
  （`_set_cb_cmap`，带 state），撤销 `_restore_cb_cmap` 让兄弟**各回各的原样**
  （别名组在色条动手之前替它们采的，采不到退回 mappable 的那份）；② 别名组
  `overrides._alias_colorbar_mappable` 把兄弟的 `(gid, cmap/vmin/vmax)` 一并算进组员
  ——vmin / vmax 不必逐个写（norm 是同一份），但兄弟的「脚本原样」必须在色条动过
  之前采下来；③ manifest 的色条条目发 `scale_gids`（兄弟的 gid，不含 mappable 本人，
  没有兄弟就不发；**只发此刻真在映射的**——组员按 family 定、一次会话里恒定，事实按
  `color_mapping_is_live` 说，有数组却写死颜色的线组是组员但不发；`scale_gids` 说的是**覆盖关系**，与色条自己的
  三个控件开不开闸（`colorbar_mapping_is_live`）是两个问题：闸关着时先前的 cmap override 仍在给
  兄弟上色，兄弟页「回到脚本原样」要靠这份关系找到它——所以照发；「摆不摆链接」由前端按色条
  有没有 cmap 字段判，见 `inspector-presentation-registry.md`），`_cmap_alias_gids` 也把兄弟算进「脚本原样记在谁名下」。前端
  （`lib/colormapAlias.ts` 的 `colorbarCovers`）据此把「与色条共用色阶」与「回到脚本
  原样」扩到整组——组里**任何一块**被哪条色条盖着，那条色条就在组里（两块各挂一条色条时
  A 的 override 落在 mesh_b 上，从 B 那边清不掉 A 就什么都不会变）。`cmap_original` 各说各的：
  判据是**自己名下**（色条 = 它的 mappable）有没有被采过原样——自己被 override，或一条盖着
  自己的色条广播在生效；兄弟自己的窄 override 不算证据（它从没改过我），「只改了兄弟」时
  不报，否则 A 的选择器会拿 B 的原样当 A 的、点回去清的却是 B。**〔修订（2026-10-18，用户裁决，ADR 0135）：原「兄弟自己的 cmap override 压过色条（`_rank` 的组内次序：窄的排在广播之后）」作废〕**
  色阶组里**任一成员**（图元、色条，含独立 `ScalarMappable` 的色条）改 cmap = 整组改——「点曲面换配色」要整图一起变；
  没有色条、只是两块共用 norm 也同样（判据同一个：共用 norm 对象 = 同一色阶）。实现：`ALIAS_GROUPS[(collection|image, cmap)]`
  = `_alias_scale_group`（与色条那条互为镜像的广播）、setter `_set_member_cmap`、撤销 `_restore_member_cmap`（各回各的原样）、
  独立 mappable 色条由 `_sync_standalone_colorbars` 每轮收尾跟上（原样记在 `_mm_orig_cmap`）；组里**只有几条独立色条、没有已登记图元**时，色条的 cmap 也写到组里其它色条（`_set_cb_cmap` → `scale_colorbars`），色条 cmap 的别名组含同组其它色条；组的结构性成员表只有一处出处 `manifest._cmap_alias_gids`（mappable / 共用 norm 的兄弟——不看此刻是否在映射 / 全部同组色条），它同时回答「脚本原样记在谁名下」与 manifest 的 `cmap_group_gids`（前端 `colormapAliasGids` 据此在写 cmap 时清同组其它成员的旧 override，含映射被关掉的成员与独立色条同伴）。**文档里多条 cmap
  override（历史文档 / MCP / 手写）：文档序靠后的赢**（同档位、`sorted` 稳定，热态逐步累加与冷启动同序；不报 warning、
  不阻断写回）；前端写入口 `actions.setColormapOverride`（单选）/ `setColormapOverrides`（多选批量）在同一次 commit 里清掉被写元素所在组里其它成员的 cmap override，文档里只留一条。
  被否的方案：保留「窄压过广播」（用户要整图一起变）；撤销时整组回到被点成员的原样（组员原样各是各的，会丢）。已接受的代价：
  2D 里两块共用 norm、只想改其中一块的少见用法也会整组变。vmin / vmax 本来就经共用 norm 联动，不在此列。`apply` 里「对等广播端共用一份原样」只看组员表的**第一个**（色条 → 它的
  mappable / 独立 mappable 的令牌），兄弟组员不参与——独立 mappable 的色条与登记网格共用
  norm 时，按同名去兄弟身上找会把别人的色图当成自己的原样（`J-standalone-*` 看护）。
  色条的原样**就是组员的原样**（resolver 上的 `_shared_value`：cmap 与它的 mappable 同值、
  vmin / vmax 与全部组员同值）：组员名下已有的记录优先复用，不读 getter——分两步「先改组员
  自己的、下一轮再改色条」时 getter 读到的是改过的实况，全撤会停在中间态（`K-*` 看护）。撤销时
  兄弟自己那条排在色条前面、先被还原并收走记录的，色条的 restore 不再碰它（记录不在 = 已在原样上）。看护 `tests/test_invariants_engine.py` 的 `H-shared-*`（含撤色条 /
  撤兄弟 / 全撤三种减法，像素 + 全量 manifest）、
  `test_worker_roundtrip.py::test_colorbar_colormap_reaches_every_mappable_sharing_its_norm`。
- **独立 mappable 的色条认得出它描述的图（2026-09-24，用户的 PRB 三联图 (a)：离线渲染好的
  COMSOL 场图 `imshow` 成 RGB，旁边的色条是 `ScalarMappable(PowerNorm, cmap)` 用 `cax=` 单独
  建的——从色条换色图位图不动、拖 (a) 色条不跟）**。`instrument` 在第一次 `colorbar_maps`
  之后按序做两件事、再重查一遍：
  ① `adopt_equal_scales`：mappable 不画在任何地方时，把**色图相同、norm 签名逐项相同**
  （`_norm_signature`：类型 + 上下限 + clip + 形状参数，认不全的 norm 不认）、自己没有色条
  的已画图元的 norm 换成色条那一份——画面一个像素不变，此后走原有的色阶兄弟那一套。这是
  「对象身份」判据唯一的放宽，只在 orphan mappable 上成立。
  ② `bind_raster_fields`：剩下的 orphan 色条在三 / 四通道位图里找吻合的那张（抽样：落在
  色图上的不透明像素 ≥ 60%、铺开色图全长 ≥ 10%、norm 可逆），绑成 `RasterField`。
  **原样是模式**：色图 / norm 签名没变时画脚本原件（同一个数组对象，不拷贝）；变了才重着色。
  **反解是按颜色查表，不是按像素求解**：`_ColourTube` 把色图每一格周围 `_FIELD_TOL` 以内的
  全部 8 位颜色列成「颜色 → 最近格」表（大小只跟色图有关），重着色 = N 项的「格 → 新颜色」
  + 按**二维**小块（`_FIELD_TILE`，块像素数与图的宽高比无关）逐块查表写进一份 uint8 缓冲；
  「在色图上」还要连成片（`_field_mask`，八邻域 ≥ 3、封顶到实际邻居数——单行色带只有两个），
  照片里偶然落进容差带的孤点不算；**配对的吻合度问同一个函数**（`_field_fit` 在行列各自
  均匀的连续窗口里抽样，`_sample_windows`），两侧判据不同源就会报已绑定却换不了色。
  查色表只在作用域里有候选位图时才建；按色图的**真实颜色**建（`_cmap_entries`：按色图自己的
  N 格取样、8 位去重、同色取平台中点——离散调色板的每一种颜色都在，连续色图再细也只剩几百
  上千种；**分段取样、边取边去重、超上限即停**，峰值与 N 无关，N 超 2²⁴ 只看格数就不配对），
  多段建表逐段取最近格、总耗时线性；去重后超过 `_FIELD_MAX_COLOURS`（16384）种的调色板不配对。
  **紧凑查色表按内容共用（#546）**：`_shared_colour_tube` 以真实 float32 RGB、float64 色图位置
  与容差为身份，等价色图副本也共用；色图原地修改后不得命中旧表。键只留两个 SHA-256 摘要
  （合计 64 字节，另有 tuple / bytes / 弱引用字典的小额开销），直接对数组缓冲取摘要，不复制
  颜色字节。采样数组每次命中仍会临时生成（每个去重颜色 20 字节），不会作为第二份表常驻。
  缓存仅持有弱引用：每种仍被绑定字段使用的色图一张表，最后一个使用者释放后不留表或键；
  缓冲、边缘缓存、norm 与撤销原件仍归各字段所有，32 MiB dense 表每轮独立现建、不共用可变数组。
  用户可重写 `Norm.inverse` 并原地改入参：重着色只交 `t.copy()`（最多 16384 × 8 字节），
  不能把共用的色图位置交给回调；一张图换色不得改掉另一张图或缓存键对应的颜色事实。
  叠加物原样，它们的抗锯齿边缘在同一轮分块里逐块现算、逐块应用，按「离底色距离 / 邻域线芯
  距离（下限 0.6）」带过底色变化；逐块结果只在总量不超 `_FIELD_EDGE_CACHE`（16 MiB）时留作
  下次换色的缓存，超了整份放弃、每次逐块重算（#538 评审第六轮：密集阴影线的图边缘占三分之一，
  按与图同长的表常驻峰值斜率 21.9 B/像素）。常驻内存 = 输出本身（3–4 B/像素）+ 有上限的
  边缘缓存 + 每种活跃色图共用的一张紧凑表；32 MiB 的直查表每次现建、不常驻。**没有像素数上限、也不先数唯一
  颜色**——查表不会失败，配对了就一定重着色得出来。换图用 `_show` 换引用、清重采样缓存，
  不走整份拷贝的 `set_data`。钩在 `make_image` 而不是 `draw`（多图合成时 `Axes.draw` 绕过 draw）。
  宿主回退：`colorbar_maps._host_of` 在 `mappable.axes` 与 `parents` 之后认绑定位图 / 共用
  norm 的图元所在的子图——供 `host_gid`、颜色身份与方向翻转落位使用，不证明布局归属或随行。
  **认领范围（#527 评审 P1）**：①② 都只在原生色条声明的宿主（`declared_parents(include_capture=False)`）
  里找，`cax=` 建的没有声明才在全图找、且排在声明过宿主的色条之后（`_orphan_scopes`）；
  一个图元只归一条色条；「作用域里有图元被**脚本**交了这个 norm 就不再认领 / 配对」
  （`_shares_norm_by_script`）只看本作用域、且认领来的（`_mm_adopted`）不算（#538 评审第七 /
  八轮：同一个 ScalarMappable 交给左右两个子图各建一条色条，或再挂一条 `cax=` 通用色条，
  先认领的图挡住了后面的色条）。（#527 评审 P2 与 #538 评审两轮 P2——嵌照片的图报已绑定却反解失败、
  全图数颜色的内存、按行分块的极宽图——根子都在旧的「按唯一颜色暴力求最近格」，改成查表后
  这三件事一起消失。）manifest
  的 `mappable_gid` 在反查不到时回退到绑定的位图。看护 `tests/test_figure_recognition.py`
  （含热会话 == 全量重放逐字节、噪声 / BoundaryNorm / 贴端点的平图三个反例、嵌照片的图、
  900 万像素的图、内存随像素的斜率 < 6 B、极宽图的块内峰值）与
  `tests/test_colour_tube_cache.py`（8192 色 × 四张绑定图的真实数组 / tracemalloc 常驻计数，
  含键开销；不把 Python 分配追踪当进程 RSS 或原生桌面帧率）。
- **结构归属（ADR 0102，2026-09-28）**：色条挂在谁下面只认它**声明的**宿主
  `colorbarmodel.declared_parents`：自动色条读 `_colorbar_info["parents"]`，手动 `cax=` 读三条入口
  经 `figcapture.install_colorbar_capture` 原样调用后记录的显式 `ax`。不伪造 matplotlib 布局元数据。
  出处 `manifest._colorbar_structure`：1 个宿主 → 色条轴 `parent_gid` = 宿主；
  ≥2 个 → manifest `groups` 里一个 `group:<色条轴 gid>`（成员 = 宿主 + 色条轴，成员 `parent_gid`
  = 组），色条元素报 `owner_gids`。缺少声明、宿主不在元素表、跨 SubFigure、两组重叠
  → 不成组、不改归属，**不按位置 / 颜色 / norm 猜**。组是派生结构、不进文档，颜色来源仍只是
  `host_gid` / `mappable_gid` / `scale_gids`，保留旧 `colorbar_key`。缺声明时报 `owner_status=undeclared`，
  前端给出 `cax=cax, ax=ax` / `ax=[b, c]` 关联方式。单宿主随行只认同一（子）图的声明；
  多宿主不进任何宿主的 `axes_follow`（`follow_map`）：拖 B 不带走共享色条。子图显示编号排除色条轴，gid 不变。
  颜色认领与 key 不消费新增布局记录；方向落位单独读有效声明与该宿主 pending position。
  同 SubFigure 组保留归属但 `resizable=false`（ADR 0100 的局部坐标限制），逐组检查坐标空间。
  旧手动共享 cax 的 orientation + 明确 position 可重放；其他共享翻转仍 warning，不开放控件。
  看护 `tests/test_colorbar_groups.py`、`tests/test_colorbar_capture.py`（像素、布局、数组与调用形态）。

- **`cmap` 的取值有两种（ADR 0210 修订 2026-12-24）**：注册名，或自带色标的定义 `{name, stops, discrete}`。定义只在 `colorbarmodel.set_member_cmap` 经 `colorscale.resolve_cmap`
  造成 Colormap——新增写色图的路径必须走它，不许自己 `set_cmap(取值)`；不注册名字。manifest `accepts_definition` 说这条字段收不收定义，事实里的 `definition` 说这张是写进来的。
  看护 `tests/test_cmap_definition.py`（热态 = 冷重放、撤销、色条与图像联动、导出脚本在没有 Tavotto 的解释器里同一张查找表）。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 就地结构改造、`fig.axes` 顺序不动
- `_inside` 与 `extend` 一起改
- 改 extend 前 box_aspect 放回基线
- `("axes","position")` 原样记 `get_position(original=True)`
- 色条轴上的 patch 不登记
- 共用 norm 对象的 mappable 是色阶兄弟（`scale_siblings` 唯一判据），色条的 cmap / vmin / vmax 与别名组落到整组、manifest 发 `scale_gids`
- 独立 mappable 色条认领同签名 norm、绑定已成色位图（`RasterField`）
