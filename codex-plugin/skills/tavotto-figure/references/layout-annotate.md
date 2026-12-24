# 往组图排版上加标注、改已有的矢量对象

用户想在**项目里的一份排版**（`tavottofile/<名>.json`，桌面「排版」里那份组图）上加矢量标注（箭头、文字、显著性括号、
连线、外框），或改画布上已有的文字 / 箭头 / 形状 / 路径（含用户手画的，见文末「改已有的」）时用这里的工具。
单张图里由脚本画出的元素（曲线、柱子、坐标轴文字）走 `tavotto_apply_overrides`，不走这里。

## 四步

1. `tavotto_layout_scene`：读场景。回每张子图（短号 `P1`、`P2`…）、坐标轴（`gid`、毫米框、范围）、元素（`gid`、角色、显示名）、
   空白区（`free`）、图里的字体 / 字号 / 线宽，以及 `base_revision` 与 `scene.fingerprint`。`unmeasured` 里的子图只有外框。
2. `tavotto_layout_annotate mode=plan`：用**描述**（不是坐标）说要加什么，回核对结果、**复述**（`echo`）和一张局部图。不写盘。
3. 拿复述逐条对照用户的原话。对不上就改描述，回到第 2 步。
4. `tavotto_layout_annotate mode=apply`：`items` 与第 2 步**一字不差**，带回 `echo_digest`。写完把复述原话告诉用户，并说明可以撤销。
   用户要撤销：`tavotto_layout_annotate mode=undo`（带 `undo_token`）。

### 矢量对象很多时分页读

`vector_objects` 一页最多 150 个，按画布叠放次序自下而上；`vector_objects_total` 是符合 `select` 的总数。回包带
`vector_objects_next_offset` 就还没读全（`vector_objects_note` 写着还差多少）：同样的参数再调一次，加 `offset`（那个值）与
`base_revision`（第一页回的），直到不再带 `next_offset`。要改的对象可能在后面的页里，没读全就别下「画布上没有」的结论。

- `layout_changed`：翻页期间排版被改过，从第一页重读。
- `bad_arguments`：`offset` 不是非负整数、超出总数，或 `offset > 0` 没带 `base_revision`。
- `engine_capability_missing`：已装的 Tavotto 版本不能分页，改用 `select` 缩小。

## 描述怎么写

每个元素 `{kind, name, …}`，`name` 在这一批里唯一（别的元素用 `item` 锚点引用它；本批里没有这个名字时，`item` 锚点也可以指画布上已有对象——用场景里给的 `name` / `groups[].name`，重名的 `referable: false` 会回 `ambiguous_ref`）。位置一律写锚点：

```json
{"anchor": {"data":    {"panel": "P1", "axes": "axes_0", "x": 8, "y": 0.6}}, "offset_mm": [0, -2]}
{"anchor": {"element": {"panel": "P1", "gid": "axes_0.lines_1", "point": "n"}}}
{"anchor": {"panel":   {"id": "P2", "point": "nw"}}, "offset_mm": [1, 1]}
{"anchor": {"item":    {"name": "peak_arrow", "point": "e"}}}
```

**标签让位**：文字锚在对象上（`at` 是 `item` 锚点）、**没写** `offset_mm` 和 `attach` 的，引擎自动把它放在目标旁边**不压叠**的位置：先试目标的右 / 上 / 下 / 左（锚点写的那一边优先），每边试几档间距，再不行加一根引线外移；放不下整批不落地，回 `label_no_room`，`field` 里是 `标签名>被压的对象`——换个目标、缩短文字或挪开相邻对象。`place: "fixed"` 关掉让位（位置原样）；`place: ["n", "e"]`（`e` 右 / `n` 上 / `s` 下 / `w` 左 / `in` 目标内部 的子集）指定优先序；**目标是容器**（椭圆 / 矩形，把别的零件包在里面，或比标签大得多，如细胞、细胞核）时，标签默认先试写在容器里面（居中、贴内边、四个内角，不压里面的零件），不想要就写不含 `in` 的 `place`；标签写在核外、包着核的细胞里也行（只要整个在细胞内部、不压细胞轮廓）；写了 `offset_mm` / `attach` 就是你要的位置，不动。

方位点：`nw n ne w center e sw s se`。`data` 的坐标是数据坐标，引擎从这次导出实测换算，别自己算毫米。

| kind | 键 |
| --- | --- |
| `arrow` | `from`、`to`；`head`（`end` / `both` / `none`）、`headEnd`（`triangle` / `open` / `bar` / `dot` / `diamond` / `stealth`）、`strokePt`、`color` |
| `text` | `text`、`at`、`attach`（框上哪个方位点对到 `at`，缺省 `w`）、`sizePt`、`bold`、`italic`、`fontFamily`、`color`、`provenance`、`place`（见下「标签让位」）|
| `shape` | `shape`（`ellipse`〔缺省〕/ `rect` / `triangle` / `diamond` / `polygon` / `star`）、`at`、`size_mm`、`attach`、`fill`、`strokePt`、`color`、`stroke`（`false` = 无描边）、`rotationDeg`（−360–360，绕中心顺时针）、`sides`（`polygon` 缺省 6、`star` 缺省 5；3–12）、`starRatio`（只 `star`，0.05–0.95，缺省 0.382 = 正五角星） |
| `curve` | `points`（曲线依次经过的点 `[[x, y], …]`，毫米、y 向下，至少 3 个；尖角写 `[x, y, "corner"]`）、`at`、`attach`、`closed`、`smooth`（`false` = 全是直线段）、`size_mm`（可省，写了按它缩放）、`fill` / `fillOpacity`（闭合时）、`stroke`、`dash`、`headStart` / `headEnd`（不闭合时）、`rotationDeg`、`strokePt`、`color` |
| `bracket` | `between`（两个位置）、`side`（`above` / `below`，缺省 `above`）、`gap_mm`、`tick_mm` |
| `connector` | `from`、`to`、`route`（`straight` / `elbow-h` / `elbow-v` / `curve`）、`bend`（只 `curve`：拱高 / 两端距离，−1–1，缺省 0.25，正数往行进方向左侧弯）、`headEnd` |
| `box` | `fit`（本批里要框住的元素名）、`padding_mm`、`dash`、`cornerRadius` |

**一条画很多个**：`shape` / `curve` 可带 `repeat`，每个都是独立对象、合成一组，只算一条。
- 成片：`"repeat": {"cols": 8, "rows": 3, "gap_mm": [1, 1], "stagger": true, "jitter_mm": 0.3}`，`at` / `attach` 说的是整片；
- 沿线：`"repeat": {"along": "mem", "gap_mm": 0.2, "side_mm": 2, "turn": true}`，不写 `at`；`along` 是本批先声明的曲线 / 形状，或画布上已有对象的名字；`count` 与 `gap_mm` 二选一；`side_mm` 正数往左侧（闭合的往外侧）离开。
锚在条目名上 = 整批，锚在 `"名字 3"` 上 = 第 3 个。

写错的键不会被悄悄丢掉：整批回 `bad_item`。字号、字体不写就照图里的。故意压在数据上的标注写 `over_data: true`。

## 必守

- **认不准就问**：用户说的「那条线」「处理组」对应场景里不止一个元素，或一个都对不上时，把候选（显示名 + 子图）列给用户选，**不要自己挑**。
- **复述里 `intent: "unnamed"`**：锚到的元素在脚本里没有 `label=`，复述只说得出 `gid`。告诉用户「这个箭头指向的是 P1 里的第 2 条曲线（脚本没给它起名字）」，让用户确认。
- **统计标注不编**：星号、n.s.、p 值、n 只能来自用户的话（`provenance: "user"`）或数据里算出来的结果（`"data"`）；不写来源整批回 `needs_confirmation`，先问用户。
- `failed` 非空不能写入；`unverified` 是量不了的项（比如那张子图没有脚本），写入后照实告诉用户这几项没核。
- 加标注只追加，不改用户已有的东西。桌面正开着这份排版时会自动并进去（一步可撤销），用户不用处理。

## 出错时

| code | 怎么办 |
| --- | --- |
| `layout_changed` | 排版在这期间被改过：重新 `tavotto_layout_scene`，用新的 `base_revision` 重出方案 |
| `scene_stale` | 子图或它的图变了：同上 |
| `echo_mismatch` | 要写的描述不是出方案时那一份：重新出方案、重新对照用户原话 |
| `anchor_unresolvable` | 锚点量不到（`detail.reason`：子图没量、元素没有墨迹几何、数据点不在坐标轴范围里……）：换一个锚点 |
| `needs_confirmation` | 统计文字没写来源：问用户 |
| `undo_unavailable` | 撤销副本存不下（数据目录只读 / 磁盘满），这次没写：告诉用户，腾出空间后重试 |
| `undo_stale` | 写入之后排版又被改过，不能一步撤销：告诉用户，在桌面里手动删 |
| `layout_annotate_unavailable` | 这个 Tavotto 版本没有这项能力：请用户升级后新开会话 |
| `bad_select` | `tavotto_layout_scene` 的 `select` 写错了（`detail.field` 指出哪一项）：改了重读 |

## 改已有的（`tavotto_layout_edit mode=plan` → `tavotto_layout_edit mode=apply`）

同样三步：`tavotto_layout_scene` 读场景（`vector_objects` 列出能改的对象：id、类型、名字、文字、毫米框、是不是 Agent 加的、
锁定 / 隐藏、所在组；`select` 筛，如 `{"types": ["arrow"], "anchored_to": "P1"}`）→ `tavotto_layout_edit mode=plan` 出方案 →
对照复述 → `tavotto_layout_edit mode=apply`（`ops` 一字不差 + `echo_digest`）。撤销同样用 `tavotto_layout_annotate mode=undo`。

`ops` 是一列操作，按顺序执行、整批成或整批不动。服务端重算，**不要自己算坐标**：

```json
[{"op": "set", "id": "a_x1", "set": {"strokePt": 0.75, "color": "#c0392b"}},
 {"op": "move", "id": "a_x1", "to": {"anchor": {"data": {"panel": "P1", "axes": "axes_0", "x": 8, "y": 0.6}}}, "attach": "to"},
 {"op": "align", "ids": ["a_x1", "a_x2", "a_x3"], "mode": "left"},
 {"op": "pathfinder", "ids": ["p_c1", "p_c2"], "mode": "unite"}]
```

| op | 键 |
| --- | --- |
| `set` | `id`（多个对象改成一样写 `ids`）、`set`（字段表里这一类的键 + `x y w h rotationDeg name locked hidden`；值有上下限） |
| `move` | `id`（或 `ids`）+ `by_mm: [dx, dy]`，或 `to`（锚点，同上）+ `attach`（方位点；箭头可写 `from` / `to` = 把箭尾 / 箭头尖对过去）。锚在它上面的箭头、连接线、标签自动重新对准，不用另写；同一批里点名移动过的以你写的为准 |
| `resize` | `id`（或 `ids`）+ `scale`（倍数），或 `w` / `h`（毫米）；中心不动，`keep`（方位点）可换成别的点不动。不收文字（字号用 `set sizePt`） |
| `delete` | `id` 或 `ids` |
| `align` | `ids`、`mode`（`left hcenter right top vcenter bottom`）、`to`（缺省 `"selection"`；`"page"`、`{"key": id}`、`{"panel": "P1"}`） |
| `distribute` | `ids`（≥ 3；给 `gap_mm` 时 ≥ 2）、`axis`（`h` / `v`）、`gap_mm` |
| `order` | `id`、`to`（`front back forward backward`）；组里的对象默认整组一起动，`alone: true` = 只动它、不越出所在的组。或 `to: {"above": id}` / `{"below": id}`：只动它，放到那个对象紧上 / 紧下 |
| `group` / `ungroup` | `ids` + `name` / `group`（组 id，取 `vector_objects` 的 `group`） |
| `rename_group` | `group`（组 id，取 `vector_objects` 的 `group`）、`name`（空串 = 去掉名字）：同组每个成员一起写；场景里 `group_names` 是 `{组 id: 名字}`；`group` 的 `name` 也真存下来 |
| `rotate` | `id`、`deg`（绝对角度，顺时针为正，绕框中心） |
| `pathfinder` | `ids`、`mode`（`unite minus_front minus_back intersect exclude divide trim merge crop`） |
| `offset` / `outline_stroke` / `simplify` | `id` + `delta_mm`、`join` / 无 / `tolerance_pt` |
| `convert_to_path` | `ids`（形状 / 箭头 → 同 id 的路径，画面不动） |
| `move_anchors` | `id`、`anchors`（`[{sp, i}]`）、`by_mm: [dx, dy]`（页面上的位移，旋转过的路径服务端换算）；锚点连同两侧手柄一起动 |
| `move_handle` | `id`、`anchor`（`{sp, i}`）、`which`（`in` / `out`）、`to_mm: [x, y]`（页面上的点）、`break_smooth`（缺省 false：平滑点另一侧手柄保持共线；true：只动这一侧、锚点变尖角） |
| `add_anchors` | `id` + `anchors`（在每个锚点**后面那一段**的中点加）；都不给 = 每一段的中点；或 `at: {sp, seg, t}`（第 sp 条子路径第 seg 段、0 < t < 1 处）。曲线一点不变 |
| `delete_anchors` / `average_anchors` | `id`、`anchors`（平均要 ≥ 2 个）。删到闭合子路径不足 3 个会变开放；子路径不足 2 个整条去掉；删光 = 路径一起删 |
| `convert_anchors` | `id`、`anchors`、`to`（`smooth` / `corner`；缺省 = 桌面的「切换」：选中的全是平滑点 → 尖角，否则 → 平滑） |
| `cut_path` | `id`、`anchors`：在这些锚点处断开；相邻两个都选 = 剪掉它们之间那段。第一段留原对象，其余各成新路径（样式照搬、没有名字、紧挨着往上放，复述里写新 id） |
| `join_paths` | `id` + `anchors: [甲, 乙]`（同一对象里两个**端点**：同一条子路径的两端 = 闭合，两条子路径的端点 = 连成一条）；或 `ids: [甲, 乙]`（两个路径对象取最近的一对开放端点合成一个，**留最后一个**的 id 与样式、删另一个）。两端重合合成一个锚点，否则补直线 |
| `reverse_path` | `id`：起点 / 终点互换，端型字段不跟着换 |
| `make_compound` / `release_compound` | `ids`（≥ 2，子路径并进最靠后的那个、奇偶填充）/ `id`（≥ 2 条子路径拆成各自的对象，第一条留原 id） |

**路径锚点的写法**（只收 `path`；形状先 `convert_to_path`）：

- 场景里每个路径带 `subpaths: [{sp, closed, count}]`，锚点不多时还带 `anchors: [{sp, i, at_mm, smooth, in_mm?, out_mm?}]`
  （页面毫米坐标、已按旋转换算）。锚点太多的路径只有计数，清单有上限（每个路径 60、整次 400；`select: {ids: [...]}` 点名读时放宽到 200），
  回包里的 `anchors_note` 会说。**不要自己猜锚点下标**：没清单就先点名读，或让用户在桌面里处理。
- 锚点地址 `{sp, i}` 指的是**这一条操作执行时**的状态：同一批里前面的加 / 删 / 剪 / 连会让后面的下标变。每条复述末尾写着「现为
  sp0 闭合 8 个；sp1 开放 3 个」，加锚点还列出新锚点的地址；一批里要连着改，就照这个往下数，或分两批（先出方案、写入，再读场景）。
- 位移与手柄目标是**页面上的坐标**（不是对象内的比例）；服务端按对象的旋转换算，包围盒随曲线实际范围重算，画面上没点名的锚点不动。
- 错误：`bad_value` 的 `field` 是 `anchors`（写法不对）/ `anchors:unknown`（地址不存在）/ `anchors:duplicate`（重复）/
  `anchors:not_end`（`join_paths` 点的不是端点）/ `at`、`at:unknown`；`bad_op` 的 `field` 是 `no_open_ends`（两个对象都没有开放端点）、
  `not_compound`（释放的不是复合路径）、`empty_result`；`out_of_range` 的 `field` 是 `x y w h subpaths nodes`（改完超出范围）。

- **能改用户手画的**，但每次都复述、都能一步撤销；复述逐条是「谁：字段 前 → 后」，原话念给用户。
- 桌面正开着这份排版时会按字段自动并进去（一步可撤销）；用户在桌面里也改了同一处（同一对象的同一字段，或改了你删的）才会在保存时让用户选。
- 认不准是哪个对象（「那支箭头」有三支）就列候选（名字 + 位置）给用户选。
- 只核这次动到的对象；`failed` 非空不能写入。拆组 / 删除让布局组成员不足 2 个时，约束一并去掉，复述里会说。
- 布尔 / 偏移收路径与封闭形状（矩形、椭圆、多边形…会先转为路径，结果是路径），轮廓化另收直线 / 弧线 / 箭头，简化只收
  `path`（形状先 `convert_to_path`）；回 `kernel_unavailable` = 这台机器的几何内核没装上，其余操作照常，告诉用户这一步可在桌面里做。
- 方案没出来时 `errors` 是 `[{code, index, field}]`（`index` 从 0 数）：`bad_op` 写法不对、`unknown_object` id 不在这张画布、
  `not_vector` 点名了子图 / 图片、`bad_field` 这一类没有这个字段、`bad_value` / `out_of_range` 值不对。

## 看一眼画好的样子：`tavotto_layout_render`（画—看—改闭环）

只读、免费，不改文档；回一张 PNG（`image` 块）+ `facts`（这一块里每个对象的类型 / 名字 / 毫米框 / 组、互相交叠的对）。写入之后也能看——看到的是**真落到画布上**的样子，不是方案时的模拟。

- 区域三选一：`region: "frame"`（缺省，最新的示意图框；`frame` 可点名一个；没有框就给整页并说明）、`"page"`、`region_mm: [x, y, w, h]`。`max_px` 是长边像素，缺省 1000、最大 1600；图超过 1.5 MB 会自动降到 800，回包里写明。
- 图只在这次会话里：不写进文档、项目目录或数据目录（渲染的临时文件用完即删），不进日志。**每张截图都会发给用户连接的 AI**，所以别反复截图：改完一处再看。
- **额度（每幅图一份，引擎记，回包里的 `drawing` 随时能看）**：方案最多 6 轮（`edit_plan` / `annotate_plan`，**含失败的**）、写入最多 2 次（真写进去才算）、截图最多 12 张（不占方案轮数）。剩 1 以下回包会提醒「收敛」：只做最关键的一处改动，或直接交付当前这一版。
- 用完回 `drawing_budget_exhausted`（`kind` = rounds / writes / renders，`reason` 是原因，`next_step` 是下一步）：**已经写入过的那一版就是交付版**，把它交给用户、如实说哪里还不完美，并告诉用户「可以说『把 X 改成 Y』，或在属性栏里调相关参数」；**还没写入过**时轮数用完，引擎**额外放行恰好一次**「退路方案」：只能含示意图框、文字、箭头 / 连接线（其它类型会被点名拒绝，且不扣这一次；回包里 `fallback: true`），出方案、核对通过后写入，并说明这是简化版；这一次用过（哪怕核对没过）就不再放行。
- **方案轮数用完、还没写入过**时，拒绝回包里多一个 `best_version`：引擎在这幅图的每一轮里留着核过的方案，按「核对全过 > 相似度 > 轮次靠后」选出最好的一版；
  把它的 `ops`（标注那条路是 `items`）、`base_revision`、`echo_digest` **原样**交给回包里 `apply_tool` 指的那个现有写入工具即可（仍算一次写入、仍会重算重核；排版在这期间被改过就不会给）。
  写完把 `note_draft` 那句话告诉用户，并补上具体哪一处还不对。一份核过的都没有时，引擎把最近一次有内容的输入削成「示意图框 + 文字 + 箭头」的简化版重新核过再给（用掉的就是上面那唯一一次退路名额）；削不出 / 核不过就不给，名额还在就照上面那条自己出一次退路方案，名额也没了就什么都不要写，如实告诉用户。
- **回到开始**：`tavotto_layout_annotate mode=undo` 加 `session: true`，由新到旧把这次绘图会话里自己写入的几步全部撤掉；撤到某一步发现排版被用户 / 桌面改过就停在那里，回包写明撤了几步、停在哪，**不要硬退**，把情况告诉用户；某一步的撤销备份被清理 / 读不到时（`stopped.code = undo_backup_unavailable`）也是停下、不当作退完（只有能证明文档已回到那次写入之前才算），让用户在编辑器里手动撤销或说『把 X 改成 Y』。
- 这幅图接收过参考图（`references/reference-replicate.md`）时，本工具缺省回**对照图**（左参考、右此刻的画布，同样大的框，仍只占一张截图额度）；`with_reference: false` 只要截图。plan / apply / render 回包的 `reference.outline` 是你写的结构清单，每一轮照它对照。
- 看不了图的宿主 / 模型：用 `facts`（对象名、毫米框、交叠的对）代替图，照样能判断「标签压没压住、有没有出框」。

## 整页检查与交出文件：`tavotto_layout_preflight` / `tavotto_layout_export`

用户要「整页检查一下」或「把这页排版导出成 PDF / PNG / TIFF / SVG」时用它们（`tavotto_preflight` / `tavotto_export` 只认单张图的会话）。预检是只读的，判据与桌面「问题」面板同一份（每张子图的图内检查 + 画布线宽、画布文字压住图内文字等画布级检查），回包与 `tavotto_preflight` 同形；量不到的子图落在 `not_verifiable`，`skipped_checks` 里是这个入口还没核的项，**两者都不是「通过」**。导出先跑同一份预检：有 `error` 或无法核验项且没有 `explicit_confirm`（用户明确说「带着这些问题也要导」才置 true）一张都不出。排版里有剪切蒙版、路径文字、原图字体、竖排文字、计算图表或冻结快照子图时整页拒绝（`layout_export_unfaithful`，`refusals` 点名，`explicit_confirm` 也绕不过）：如实告诉用户，请他在 Tavotto 桌面里导出。`pdf_options` 与桌面导出对话框的 PDF 选项同名同义，缺省全开。

## 样式变量：按角色写样式，不逐对象写死颜色

画机理图 / 示意图时**不要自己挑色值、线宽**：条目写 `role`，改一个变量整幅图跟着变。

- `role`（形状）：`membrane`（膜）、`membrane_protein`（膜蛋白）、`soluble`（可溶分子）、`nucleic`（核酸）、`organelle`（细胞器）、`accent`（强调）；文字另有 `text` / `text.muted`，箭头 / 连线另有 `arrow` / `arrow_accent`。
- 想精确指一个变量：`style: {fill | color | strokePt | sizePt: {"ref": "roles.accent.fill"}}`（路径如 `roles.<角色>.fill|line|stroke`、`stroke.thin|normal|bold`、`text.color`、`arrow.line`）。**直接写的字面值永远压过 role**。未知角色 / 变量、颜色字段引用了线宽变量会点名拒绝（`unknown_role` / `unknown_token` / `bad_ref`）。
- 改变量：`edit_plan` / `edit_apply` 的补丁 `{"op": "set_tokens", "tokens": {路径: 值}, "preset"?: "color" | "gray", "reset"?: [路径]}`（`gray` = 灰阶预设；`reset` 回缺省）。引用它的对象一起重写，**一次写入、一个 undo_token**；用户手改过的对象保留原值、不再跟变量走，复述里会写「N 处因为被手动改过而保留」——照实告诉用户。
- `set` 一个引用着变量的字段：写字面值 = 断开，写 `{"ref": 路径}` = 重新挂回。缺省配色是白底、无暖调的配色 C；用户要黑白就 `preset: "gray"`，不要逐个改色。
- **示意图框与框级覆盖**：示意图框默认是 `container` 角色（线色 `container.line`、线宽 `container.stroke`，不涂底；要涂底写 `style: {fill: {"ref": "container.fill"}}`），直接写 `color` / `strokePt` 字面值压过它；形状也可以写 `role: "container"`。框条目可带 `tokens: {"preset"?: "gray", "values"?: {路径: 值}}`——只对这个框和框里的条目生效（叠在画布级之上，存在外框线上）；对已有的框改它，用补丁 `{"op": "set_tokens", "frame": "示意图框 · 名字", "tokens": {…}}`（`reset` 回到画布级的值）。这样「这一幅按期刊 A 的样式、那一幅按海报样式」不用逐个改色。
- **整幅示意图 vs 标注**：`tavotto_layout_annotate mode=plan / apply` 只收箭头 / 文字等标注条目，条目里带 `frame` 会被拒（稳定码 `scene_needs_edit_plan`，回包 `next` 指向 `tavotto_layout_edit mode=plan` 的 `add`，条目原样搬过去；这是用法错误，不占方案轮数）。画整幅示意图一律走 `edit_plan` 的 `add`。

## 想清楚「几张图怎么排」：`tavotto_layout_story`

用户说「帮我把这几张图排成一个故事」时，先 `tavotto_layout_story`（只读、免费）读摘要：每张图的短号、毫米框、图型、轴标题与范围、系列名、有无图例与色条、与上一张是否一致；`measured: false` 的图只有外框，别替它编内容。
然后用文字回答：先讲哪张、哪几张放一起比较、哪张是主结果，**以及为什么**。只给意图，不要编毫米坐标；目的不明（看不出要比较什么、哪张是主结果）就先问用户，别猜。真正排版与写入在 Tavotto 里的排版助手完成。

## 直接排：`tavotto_layout_arrange mode=plan` / `tavotto_layout_arrange mode=apply`（高级版）

想清楚意图之后（见上一节），要真排：用 `tavotto_layout_story` 回的 `base_revision` 与短号，调 `tavotto_layout_arrange mode=plan`，`intent` 给 `order`（每张图恰好一次）、`compare`（要比较的几组）、`emphasis`（主图）与必填的 `rationale`；用户说了主图占几行几列、放哪一侧时，再给 `span: [行数, 列数]` 与 `placement`（left / top / right / bottom；「其余放右边」= 主图在左），没说就省略、按自动规则排。它**只算不写**，回复述 `echo` 与 `echo_digest`：对照用户的话核一遍，再带同一份 `intent`、`base_revision` 与 `echo_digest` 调 `tavotto_layout_arrange mode=apply`。写入回 `undo_token`，撤销用 `tavotto_layout_annotate mode=undo`。
- 没有高级版授权：回结构化 `pro_required`（不是错误，一个字没写），把那句话转给用户即可，不必重试。
- 意图没排成（`intent.applied=false`）：方案是按图的位置排的，写不写问用户。
- 向用户说版面只转述 `echo` 里「实际版面」那一行（按求解结果算的），不要按意图或自己的推断说位置；主图超过 2×2 或整版三分之二时排不成，照实说。
- 桌面开着同一份排版时按字段三方合并并入：桌面碰过位置的那张图整份不并，会回到另存 / 覆盖。
