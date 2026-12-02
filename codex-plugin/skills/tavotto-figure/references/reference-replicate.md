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
    "style": {"line": "细线 ~1pt", "palette": ["#935F21"], "gradient": false, "keep_reference_palette": false}}
   ```
   组成部分名字唯一、同类合并写 `count`；`connections` / `texts.near` / `inside` 只能写清单里的名字；看不清的写进 `note`，**不要编**。这份清单是后面每一轮的对照基准，**之后每个 plan / apply / render 回包的 `reference.outline` 都会带回它**。
3. **拆部件、画**：照常 `tavotto_layout_scene` → `tavotto_layout_edit_plan` → 对照复述 → `tavotto_layout_edit_apply`（细则见 `layout-annotate.md`、`mechanism-diagram.md`）。额度也照旧：6 轮方案 / 2 次写入 / 12 张截图。**不做位图描摹**：不要把参考图转成一堆锚点路径——一个东西一个对象、有名字、参数可调。
4. **对照迭代**：`tavotto_layout_render` 在这幅图有参考图时，缺省回一张**对照图**（左参考、右此刻的画布，两边框同样大，占一张截图额度）；`with_reference: false` 只要截图。每一轮对着结构清单逐项核对：缺了什么、多了什么、位置 / 比例差多少，再改参数 → 改摆位 → 改结构（成本由低到高）。
5. **交付**：`tavotto_reference_finish {coverage, style_gaps?}`——清单里**每个组成部分**交代一条 `{part, status: replicated | approximated | missing, note?}`，`approximated` / `missing` 必须写一句原因，没交代全会被拒并点名缺的。回包的 `honesty_note` 是给用户的诚实说明（可以润色，**不能删掉没复刻的项**），`not_replicated` 是逐项清单。用完额度交付「最好的一版」时同样先调它。

## 免费与高级版（沿用现有判定，不新造）

- 免费：示意图框 + 文字 + 箭头 / 形状。复刻免费用户的参考图，只能得到这些的近似——**如实说**（`edition.scope` 有现成的话）。
- 用到部件语法图元（`glyph` / 现写配方 / `embed`）的算高级版：没有授权时 plan 整批回 `pro_required`（和平时一样，不绕过、也不改用一堆椭圆「冒充」图元，除非用户明说只要免费的）。

## 风格（样式变量还没上）

「映射到当前画布的样式变量」「保留参考配色」这一层要等第 3 期样式变量合入。现在：把风格线索（线宽、颜色、填充、圆角、有没有渐变）写进清单的 `style`，画的时候用你已经会用的缺省调色板；参考图里没复刻出来的风格（渐变、手绘感……）写进 `style_gaps`，不要假装复刻了。

## 不做的事

- 不判断版权、不提示「这张图可能有版权」（用户自负）；不把参考图或清单写进文档；不在日志里留图。
- 不保证像素级一致：目标是结构、比例、关系、风格接近且可编辑。画不出的复杂有机形状选最接近的部件近似，并在 `coverage` 里写 `approximated`。

## 错误码

`reference_unavailable`（Tavotto 太旧）、`reference_too_large`、`reference_unsupported`、`reference_unreadable`、`reference_svg_unsafe`、`reference_not_attached`（还没接收参考图 / 还没写清单，回包 `next` 给了下一步）、`reference_outline_invalid`（`problems` 逐条）、`reference_coverage_invalid`（`missing` 点名缺的）。
