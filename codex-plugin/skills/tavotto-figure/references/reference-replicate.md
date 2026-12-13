# 照参考图复刻（ADR 0223 §四）

用户给了一张图（文件）、说「照这个画一个」时读这里。入口是三个只管会话的工具 + 你已经会用的闭环工具；**参考图只在这幅图的绘图会话内存里**，不写进文档、项目目录或数据目录（渲染时的临时交换文件用完即删，万一崩溃遗留，下次接收 / 渲染时会清掉自己的过期临时文件）。

## 流程

1. **接收**：`tavotto_reference_attach {project_path, layout, path | data_base64}` 二选一。`path` 是图片文件（PNG / JPG / WebP / SVG / PDF 首页，按内容认格式；**路径要在授权的项目 / 工作区里**，越界照常被拒，回包 `next` 会指到另一种传法）；`data_base64` 是你自己读出的图片内容的 base64（同样 10 MB 上限、同样去元数据与受限解析）——图在 Downloads 之类授权范围外时用它，**不用让用户挪文件**。
   - 上限 10 MB（超了回 `reference_too_large`，一句话告诉用户先缩小）；EXIF / 位置 / 色彩配置一律去掉，方向摆正，长边缩到约 1000 px；SVG 经受限解析只当图片看，有脚本 / 外链 / 实体的回 `reference_svg_unsafe`，不要劝用户「再试一次」，请换 PNG / JPG。
   - 回包把这张图（image 块）给你看，并带 `edition`（免费 / 高级版口径，见下）。**这张图和之后每一轮的截图都会发给用户连接的 AI**——连接 AI 页已写明，不用再对用户念一遍，但别无谓地反复截图。
   - 接收不占方案轮数 / 写入 / 截图额度。再调一次 = 换一张参考图，旧的结构清单作废。
2. **写结构清单**：看图，调 `tavotto_reference_outline {outline}`：
   ```json
   {"parts": [{"name": "细胞膜", "position": "中间一横带"}, {"name": "受体", "count": 2, "position": "膜上方", "inside": "细胞膜"}],
    "connections": [{"from": "配体", "to": "受体", "kind": "arrow"}],
    "texts": [{"text": "受体", "near": "受体"}],
    "style": {"line": "细线 ~1pt", "palette": ["#935F21"], "gradient": false,
              "palette_map": [{"role": "membrane", "fill": "#935F21"}]}}
   ```
   组成部分名字唯一、同类合并写 `count`；`connections` / `texts.near` / `inside` 只能写清单里的名字；看不清的写进 `note`，**不要编**。这份清单是后面每一轮的对照基准，**之后每个 plan / apply / render 回包的 `reference.outline` 都会带回它**。
3. **拆部件、画**：照常 `tavotto_layout_scene` → `tavotto_layout_edit_plan` → 对照复述 → `tavotto_layout_edit_apply`（细则见 `layout-annotate.md`、`mechanism-diagram.md`）。额度也照旧：6 轮方案 / 2 次写入 / 12 张截图。**不做位图描摹**：不要把参考图转成一堆锚点路径——一个东西一个对象、有名字、参数可调。
4. **对照迭代**：`tavotto_layout_render` 在这幅图有参考图时，缺省回一张**对照图**（左参考、右此刻的画布，两边框同样大，占一张截图额度）；`with_reference: false` 只要截图。每一轮对着结构清单逐项核对：缺了什么、多了什么、位置 / 比例差多少，再改参数 → 改摆位 → 改结构（成本由低到高）。
5. **交付**：`tavotto_reference_finish {coverage, style_gaps?}`——清单里**每个组成部分**交代一条 `{part, status: replicated | approximated | missing, note?}`，`approximated` / `missing` 必须写一句原因，没交代全会被拒并点名缺的。回包的 `honesty_note` 是给用户的诚实说明（可以润色，**不能删掉没复刻的项**），`not_replicated` 是逐项清单。用完额度交付「最好的一版」时同样先调它。

## 免费与高级版（沿用现有判定，不新造）

- 免费：示意图框 + 文字 + 箭头 / 形状。复刻免费用户的参考图，只能得到这些的近似——**如实说**（`edition.scope` 有现成的话）。
- 用到部件语法图元（`glyph` / 现写配方 / `embed`）的算高级版：没有授权时 plan 整批回 `pro_required`（和平时一样，不绕过、也不改用一堆椭圆「冒充」图元，除非用户明说只要免费的）。

## 风格：缺省照搬参考图配色；要统一成画布的样式变量就明写 `keep_reference_palette: false`

- **统一画布配色**（只在清单里**明写** `style.keep_reference_palette: false` 时）：对象逐个写 `role`（`membrane` / `membrane_protein` / `soluble` / `nucleic` / `organelle` / `accent`，箭头 `arrow`，文字 `text`，示意图框 `container`），或 `style: {字段: {"ref": "路径"}}`，**不写死颜色**；
  这样复刻结果的颜色、线宽、圆角、字号都跟当前画布 / 示意图框的样式变量一致，改变量全图跟着变。清单 `style.line_weight`（`thin` / `normal` / `bold`）只用来**挑线宽 token**（`stroke.thin` …），`style.corner_size`（`small` / `medium`）目前**只记录**（圆角还没有 token 绑定，不会给提示）；**不要**因为参考图线更粗就去改变量或写字面值。
- **缺省照搬参考图配色**：清单里给 `style.palette_map`：`[{role, fill?, line?, stroke?}]`（你从参考图里挑出的主色，对应到哪个角色；`palette` 列出参考图里看到的主色，没对上角色的会在交付说明里点名），`keep_reference_palette` 不写就按 true。只列了 `palette` 而没给 `palette_map` 没法照搬，回包会提醒你补。
  `tavotto_reference_outline` 回包的 `style_plan.frame_tokens` 就是落成**示意图框级覆盖**的值：新建框时放进框条目的 `tokens`，已有的框用 `set_tokens {frame: 框名, tokens: frame_tokens.values}`。**只改这个框**：框外与画布的样式变量不受影响，画布之后改变量，这个框也不跟着变；对象仍逐个写 `role`。不要把颜色写死到对象上。
- 交付回包 `style` 与 `honesty_note` 会写明实际用了哪套（`palette_used`: `canvas` / `reference`）、框级覆盖是否真的落在**这次复刻写下 / 改过的示意图框**上（`frame_override_applied`；别的框恰好有同样的值不算，找不到这次复刻的框就是 `palette_used: "unverified"`，不能说已保留）、哪些颜色没对上角色（`unmatched_colors`）。要保留配色却没写框级覆盖，如实回 `canvas`，别说成保留了。
- 渐变、手绘感这类样式变量表达不了的，仍写进 `style_gaps`，不要假装复刻了。

## 不做的事

- 不判断版权、不提示「这张图可能有版权」（用户自负）；不把参考图或清单写进文档；不在日志里留图。
- 不保证像素级一致：目标是结构、比例、关系、风格接近且可编辑。画不出的复杂有机形状选最接近的部件近似，并在 `coverage` 里写 `approximated`。

## 错误码

`reference_unavailable`（Tavotto 太旧）、`reference_too_large`、`reference_unsupported`、`reference_unreadable`、`reference_svg_unsafe`、`reference_not_attached`（还没接收参考图 / 还没写清单，回包 `next` 给了下一步）、`reference_outline_invalid`（`problems` 逐条）、`reference_coverage_invalid`（`missing` 点名缺的）。
