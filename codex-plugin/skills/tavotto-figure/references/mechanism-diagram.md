# 画机理示意图（示意图框 + 形状 + 箭头 + 文字）

## 先选走哪条

- **从零画一整张**（机理图、流程图、装置或结构示意图）→ `tavotto_layout_draw mode=plan`（Pro），见下一节。
- 只在图旁边补一小块示意、或给已有的图添东西 → 从「用什么画」读起，免费。
- 回了 `pro_required`：把那句话和链接转给用户，问要不要改用免费的画法；**不要**自己换一种方式绕过去，也不要反复重试。

## 从零画一整张（Pro 超前体验）

新排版如果要按栏宽出图，第一次就给 `page_mm`（宽、高，单位毫米）。同一进程里草稿还在时，后续 `svg` 和 `edits` 沿用这个尺寸。已有排版以实际页面为准。写入前看回传的 `page_mm`，把同一次预览的 `base_revision` 和 `echo_digest` 一起带回。期间另存过排版要重新预览。

图由你自己的模型来画，质量取决于模型：当前若是小型或快速型号，先建议用户换成智能程度较高的型号，用户不换就照画。

1. `tavotto_layout_draw mode=plan` 只传 `project_path`、`layout`（没有现成排版就起个新名字，可加 `page_mm`）→ 拿到写法说明、页面大小、已占的位置。
2. 照说明把整张图写成一段 SVG，传 `svg`。从证据确定读图顺序、主过程和分支。标出条件、适用范围与不确定性。
   - 复杂图把总体、界面剖面、对照和局部放大放在一张图上。按内容取舍，避免把不同条件画成连续步骤。相同部件可用 `defs` 和 `use` 复用。宿主传完整图，`data-detail` 空组只用于桌面模型的中间稿。
   - 主体、嵌套部件、连线和引线分别命名。曲线在端点、极值和曲率转折处设锚点，用手柄控制弧线。保留可改文字、上下标和单位。
   - 默认平涂和清晰线描，体积感靠明度分面、轮廓粗细和少量排线。不画装饰性的渐变底、玻璃高光、球面反光、外发光和投影；浓度梯度、色标等带信息的渐变保留。
   - 自己挑的颜色保持克制。用户点名的、页面已有的、学科约定俗成的颜色照原色，写在根标签 `data-keep` 上（写法见第一步的说明）；漏写的过艳颜色落图时会收低。
   - 按实际预览核对可辨性和图例。`edits.old` 仍从上一版原始 SVG 抄取。
3. **看回来的预览图**，对照量出的问题逐处查：有没有漏、箭头指得对不对、字有没有压住或出界、每样东西认不认得出、比例和朝向对不对。
   按第一步的写法给图上的连线标上相同的序号。用 `links` 逐条核对 `<desc>` 中的关系和对应的连线。省略 `symbol` 表示单向 →。保留作者指定的双向 ↔、可逆 ⇌、抑制 ⊣ 和无向关联 —，核对标记落在哪端。把假说、预测与适用条件写进 `what`，也在图例或标签里说明。
   先看原文证据，再核对每条连线。`problem` 只是位置或端点疑点，空值也可能是量不准。确认画错的再改，不改清单编号，不把关联补成因果。
4. 要改就传 `edits`（`old` 从上一版逐字抄，全文只出现一次），不用整段重写。通常改一到两轮就够；`edits_missed` 里的几条没有改到。
5. 满意后 `tavotto_layout_draw mode=apply` 带回 `base_revision` 与 `echo_digest`，不用再传 SVG。告诉用户画了什么、存在哪份排版、可以一步撤销，并把 `links` 里的关系逐条列给用户核对。

科学内容拿不准的地方照实告诉用户，不要编造数值或机制。写入后的小改动用 `tavotto_layout_edit mode=plan`，导出用 `tavotto_layout_export`，都免费。

| code | 怎么办 |
| --- | --- |
| `draft_missing` | 上一版不在了：用 `svg` 传完整的一段 |
| `edits_missed` | 一处也没对上：`old` 要逐字抄，且全文只出现一次 |
| `layout_changed` | 排版刚被改过：重新出一次方案 |

## 在图旁边补一块示意（免费）

用户要在图旁边画「配体结合 → 受体激活 → 下游信号」、实验流程、装置示意这类**示意图**时读这里。写入入口和改已有对象一样：
`tavotto_layout_scene` → `tavotto_layout_edit mode=plan`（`ops` 里放一个 `add`）→ 对照复述 → `tavotto_layout_edit mode=apply`。

## 用什么画

全部用免费的原生条目：示意图框 `frame`、自由曲线 `curve`、形状 `shape`、箭头 `arrow`、连接线 `connector`、文字 `text`、括号 `bracket`。**没有预制图元**（没有现成的膜、受体、细胞器），
用曲线和形状拼：膜 = 一条弯曲的 `curve`，磷脂头用 `repeat.along` 沿它排（`side_mm` 一正一负就是内外两层），细胞 / 细胞器 = 闭合的 `curve`（6–10 个点的不规则轮廓），颗粒 / 离子 / 阵列 = 一条带 `repeat` 的形状，反馈回路 = `route: "curve"` 的连线，仪器 = 矩形加文字。写法见 `layout-annotate.md`。

- 一个看得见的东西 = 一个对象，写清楚 `name`；曲线只给峰、谷和转弯处的点，不要密密地描摹轮廓。
- 画不像的地方（复杂有机形状）照实告诉用户是示意，每个对象都可以单独改；要精细插画时，建议用户导入自己的 SVG。

## 一个 `add` 里写什么

同一个 `add` 最多 80 条（含示意图框时；纯标注批 12 条）。条目互相锚定最稳，同一批里的先声明、后引用。顺序：框 → 大的背景形状 → 小形状 → 箭头 → 文字。
**分区域画**：一批放不下，就按区域分批；后一批的 `item` 锚点可以指向**画布上已落地的对象**——用 `tavotto_layout_scene` 读出里给的名字（`vector_objects[].name` 对象显示名，或 `groups[].name` 组名），同批里的条目优先，名字不在这一批里才找画布。`referable: false` 的名字重了（回 `ambiguous_ref`）。每个新区域各带自己的示意图框（一个 `add` 最多一个框）。

```json
[{"op": "add", "items": [
  {"kind": "frame", "name": "frm", "title": "EGFR 信号", "at_mm": [5, 18], "size_mm": [72, 50]},
  {"kind": "shape", "name": "mem", "shape": "rect", "frame": "frm", "block": "细胞膜", "size_mm": [60, 4], "attach": "center", "role": "membrane",
   "at": {"anchor": {"item": {"name": "frm", "point": "center"}}}},
  {"kind": "shape", "name": "rec", "shape": "ellipse", "frame": "frm", "block": "细胞膜", "size_mm": [7, 14], "attach": "center", "role": "membrane_protein",
   "at": {"anchor": {"item": {"name": "mem", "point": "center"}}}},
  {"kind": "shape", "name": "lig", "shape": "ellipse", "frame": "frm", "size_mm": [4, 4], "attach": "center", "role": "accent",
   "at": {"anchor": {"item": {"name": "rec", "point": "n"}}, "offset_mm": [0, -9]}},
  {"kind": "arrow", "name": "bind", "frame": "frm",
   "from": {"anchor": {"item": {"name": "lig", "point": "s"}}},
   "to": {"anchor": {"item": {"name": "rec", "point": "n"}}}},
  {"kind": "text", "name": "t_lig", "text": "EGF", "sizePt": 7, "attach": "w", "frame": "frm",
   "at": {"anchor": {"item": {"name": "lig", "point": "e"}}, "offset_mm": [1.5, 0]}},
  {"kind": "text", "name": "t_rec", "text": "EGFR", "sizePt": 7, "attach": "n", "frame": "frm",
   "at": {"anchor": {"item": {"name": "rec", "point": "s"}}, "offset_mm": [0, 1.5]}}
]}]
```

- **框**：`at_mm` 左上角、`size_mm` 宽高（画布毫米）。把后面所有条目都放进去（`frame: "frm"`），框要比内容大一圈。
  条目（箭头 / 文字 / 形状 / 括号 / `box`）的位置若**全部**用 `item` 锚点锚在框或已归入框的条目上，`frame` 可以省，引擎会自动归入并在复述里写「N 个条目按锚点归入示意图框「…」」；
  只要有一个锚点落在别处（子图、图内元素、数据点、框外对象）就不归；直接锚在框上的位置，「方位点 + `offset_mm`」算出的落点在框外（容差 0.5 mm）也不归（箭头要两端都在框内），所以框边外的图例 / 说明自然留在框外；仍想明确不归的写 `"frame": null`。往画布上已有的示意图框里补条目也一样：锚点全落在那个框里的对象上，就沿用那个框的组。要放进框下的结构块（`block`）仍须显式写 `frame`。
- **`block`**：把属于同一结构的条目分成一个小组（至少两个成员，否则回 `not_editable`）。
- **位置写锚点**：`{"anchor": {"item": {"name": 条目的 name, "point": nw|n|ne|w|center|e|sw|s|se}}, "offset_mm": [dx, dy]}`，**别自己算毫米**。之后挪动或缩放一个对象，锚在它上面的箭头和标签会跟着走，不用另写 `move`。
- **颜色写 `role`**，不要写死色值，见 `layout-annotate.md` 的「样式变量」。
- **文字不能压在别的对象上**（回 `checks_failed` / `text` 项）：标签放在对象外侧、离它 1–3 mm。
- 名字（`name`）在这批里唯一。显示名由引擎按「角色 + 名字」生成，落地后每个东西可单独选中、改色、拆组。

## 出错时

错误是 `[{code, index, field}]`，**`field` 会点名哪个条目、哪里不对**，照它改，不要猜。

| code / field | 怎么办 |
| --- | --- |
| `bad_item`：`没有预制图元…` | 写了 `glyph` / `graph` 条目：改用形状、箭头、文字拼 |
| `bad_op`：`items: at most N per add` | 一次写太多：删掉不必要的标签，或按区域拆成两批（后一批用 scene 里给的名字锚在前一批落下的对象上） |
| `unknown_ref` | `item` 锚点指到的名字既不在这个 `add` 里，画布上也没有这个显示名 / 组名（用 scene 里给的名字） |
| `ambiguous_ref` | 画布上有两个对象（或一个对象与一个组）叫这个名字：改锚在不重名的对象上，或先给其中一个改名 |
| `duplicate_name` | 条目重名 |
| `label_no_room` | 锚在对象上的标签放不下（`field` = `标签名>被压的对象`）：换个目标、缩短文字、挪开相邻对象，或给标签写明 `offset_mm` / `attach` 自己定位置 |
| `not_editable` | 落地后不够好改（分组 / 命名不合规矩、该用原生形状却画成路径）：按 `field` 里的核对项改 |
| `checks_failed` | 核对没过（文字压到别的对象、箭头悬空……）：看 `failed` 里的 `check` 与 `with` 挪开 |

写入后把复述原话念给用户，并说明可以一步撤销（`tavotto_layout_annotate mode=undo`）。
