# ADR 0240：计算图表包带画布呈现——套用了裁剪 / 旋转的原图导出仍可再编辑

日期：2026-12-13 · 状态：**Accepted**（维护者 2026-12-13 裁决：「要能再编辑」）
编号：0240，已用 `adr-reserve.py` 预留。
相关：[0028](0028-original-output-spec.md) §6（原图导出套用画布呈现，所见即所得）、[0182](0182-svg-computational-chart-editing.md)（自包含计算 SVG）、
[0161](0161-drag-corner-scale-edge-canvas.md)（单图留白）。

## 问题

ADR 0028 §6 让原图导出套用画布上的裁剪 / 旋转 / 翻转 / 透明度。计算图表的原图 SVG 原本嵌着自包含包（ChartBundle），
重新打开时按包冷重放。包的合同是**一个摘要两用**：

* `rendered.canonical_sha256` = 文件里可见图的摘要；
* 读包时核「可见图没被外部改过」，冷重放时核「按包重算的图 == 可见图」（`verify_replay`）。

套用呈现后可见图是**合成图**（裁过、转过、带留白），按包重算的是**未合成的图**，两者必然不同：嵌进去的包能被提取，
重新打开却必然 `chart_source_mismatch`（Codex #2850 定向复核复现）。不嵌则数据集、绑定与编辑记录全丢。

## 决定

包升到 **`tavotto.chart-bundle/3`**，只在可见图是合成图时写；没有呈现的导出字节与 v1 / v2 完全相同。v3 比 v2 多两个字段：

| 字段 | 含义 |
| --- | --- |
| `artwork.canonical_sha256` | 按包重算的**未合成图**的可见摘要；冷重放（`verify_replay`）核它 |
| `presentation` | 导出时画布上的呈现：`frame_mm`（计算图显示框，必填）、`crop` / `rotation` / `flip_h` / `flip_v` / `opacity`（只带非缺省的，判据与导出请求 `original` 同名字段相同，crop 即 `ir._crop`）、`pad_mm`（单图留白，只用于摆回面板） |

`rendered.canonical_sha256` 仍是合成图的摘要，**只用来**发现「保留了元数据却改了图」。两个摘要各管一件事。

* **写**：原图导出走合成路径（`_export_produce_original_annotated`）且有计算快照（无标注、无剪切蒙版）时，SVG 用同一份快照嵌 v3：
  `embed_chart(合成图, …, artwork_svg=快照未合成图, presentation=…)`。有标注 / 剪切蒙版的合成仍不嵌（标注不属于计算图，不变）。
* **读**：`extract_chart` 闭集校验 v3 字段；`/api/svg/chart/inspect` 冷重放通过后多回 `restored_presentation`。
* **还给面板**：绑定对话框首次确认（面板还没有 `chart`）时，`applyRestoredPresentation` 在同一事务里、帧采纳之前把呈现写回面板：
  面板从「整个文件」收回到图的框（扣掉留白、保持当前缩放），原生尺寸 = `frame_mm`，`chartFrame.originPt` 先对齐计算框原点，
  帧适配因此零位移、不挪动裁剪。重新打开后的面板与导出时看起来一样；再导出与第一次逐像素相同（判别用例）。
  留白（`pad_mm`）写回单图画布的 `framePad`（`restoreFramePad`，紧凑记号清掉）——画布与导出只从那里取留白，不写回就会丢正留白、
  露出负留白裁掉的部分（Codex #2851）。多图排版不用单图留白，只还面板呈现。

## 兼容

* 1.0.0 读到 v3 包：`chart_model_unsupported`（未知 schema 一律拒绝、不回退成普通 SVG，ADR 0182 原合同）。文件仍是合法 SVG，
  可作普通图摆放；只是旧版不能把它当计算图恢复。只有带呈现的导出写 v3，影响面限于这类文件。
* 没有呈现的计算图表原图导出：字节与从前相同（看护 `test_without_presentation_bytes_stay_v1_v2`）。

## 看护

* `tests/test_chart_bundle.py`：v3 往返、冷重放核未合成图（拿合成图核反而拒绝）、外部改图拒绝、呈现闭集与取值、中性值丢弃、artwork 与 presentation 必须同给。
* `tests/test_chart_eps_export.py::test_original_look_on_a_chart_reopens_editable_and_reexports_the_same`：导出 → 经 `/api/svg/chart/inspect`
  冷重放重新打开（模型、原序编辑、呈现都回来）→ 按回来的状态再导出，PDF 逐像素相同；把冷重放改回核可见图则三种呈现全红。
* `web/src/lib/chartPresentation.test.ts`、`ChartBindDialog.test.tsx`：面板几何、呈现字段、帧原点与单条历史。

## 补记（2026-12-30）：图自带的样式随文件走

面板记着的来源样式（哪些 override 是图本来的样子，目前只有 Origin 导入会记）写进 SVG 根下的惰性
`<metadata id="tavotto-source-styles">`，内容只有原场景摘要与 `gid` / `prop` / `value`，上限 256 KiB。

- **为什么不放进包**：包是闭集字段，旧版读到多出的字段整个打不开；根属性会进可见图摘要，旧版重放比对失败。
  `<metadata>` 不进可见图摘要，旧版读包时看不见它。
- **权威在包**：打开时画面只由包里的 `overrides` 决定。这段里的值只用来判断哪些算用户改过，以及
  「恢复整张图」退到哪里（用户改过的来源项，原值只有这里有）。
- **缺失或不可信时**：被别的软件清掉、JSON 写坏、字段不是闭集、超限、项重复、场景摘要不符，整段当作没有；
  点名了图里没有的对象，只丢那几项、其余照用（刻度组按 `<轴>.xticks` 寻址，认它所属的轴）。无论哪种都照旧打开，
  画面不变，丢掉的来源样式算作已修改。两段同名节点本身就是重复 id 的 SVG，按通用安全校验拒收，不为它放宽。
- **旧版实测**：1.0.0、1.0.1、1.0.2、1.0.3、1.1.0、1.1.1 打开带与不带这段的同一文件，结果与画面逐一相同
  （原本就打不开的样本两者同一个错误码）。

看护 `tests/test_chart_source_styles.py`。
