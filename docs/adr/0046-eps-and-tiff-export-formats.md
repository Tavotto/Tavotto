# ADR 0046：导出格式加 EPS 与 TIFF——同一个请求结构，两条不同的出图路

日期：2026-09-06 · 状态：**Accepted**
相关：[0031 统一导出管线](0031-unified-export-pipeline.md)（`ExportRequest` / 作业生命周期 /
「一个作业 = 一份快照」）、[0028 原图输出规格](0028-original-output-spec.md)（位图源的密度从哪来）、
用户反馈 2026-09-06 第 4 条「导出功能要增加 eps 和 Tiff 格式」。

## 裁决摘要

| 问题 | 裁决 |
|---|---|
| 格式枚举 | `FORMATS = (pdf, png, eps, tiff)`，新格式**追加在后**；`tiff` 进 `RASTER_FORMATS`，`eps` 进 `VECTOR_FORMATS`。PPI「只在有位图格式时是数字」这句话对 tiff 成立、对 eps 不成立 |
| TIFF 由谁写 | 与 PNG **同一次栅格化**（`Canvas.save_tiff` / `pdfbackend.original_tiff`），编码器是纯标准库的 `tavotto/tiffwrite.py`（Baseline TIFF + Deflate，无损）。worker 直连那条路（MCP `tavotto_export`）由 matplotlib 经 Pillow 写，压缩同样钉成 Deflate |
| EPS 由谁写 | **只有 worker 侧的 matplotlib**（`savefig(format="eps")`，`ps.fonttype 42`）。父进程的 PyMuPDF 没有 PostScript 写入器 |
| EPS 给不出的两档 | `scope=canvas` → `eps_not_for_canvas`；`scope=original` 但注册表里没有这张图的脚本 → `eps_needs_script`。**逐项失败、其余格式照常交付（`partial`）**，磁盘上不出现一个栅格化后裹一层 PS 的冒牌矢量 |
| 一个作业一份快照 | 使用画布选中的原件或重画帧。磁盘原件和 EPS 的对应关系见第 6 节 |
| 界面 | 四个格式按钮；EPS 不可用时**禁用并说原因**（`epsUnavailable.canvas_scope` / `no_script`），请求里自动不带它；只勾 EPS 又切到画布时主按钮灰。透明背景开关的标签改成「仅 PNG / TIFF」 |
| TIFF 元数据 | 分辨率标签：画布 / 矢量源栅格化 = ppi；位图源**只写源文件自己声明过的**密度（`dpi_source == "metadata"`），假定值不进用户文件，没有就写 `ResolutionUnit = 1`（没有绝对单位） |
| 遥测 | `export_completed` 的形状不变（仍只有 `pdf` / `png` 两个布尔）——加字段要动代理白名单与同意版本，这次不做 |

## 1. 管线里位图与矢量各从哪来

ADR 0031 之后，「怎么把一次导出变成磁盘上的文件」只有两条产出路：

```text
scope=canvas    pdfbackend.compose() 在 PyMuPDF 里合成一页 → save_pdf / save_png(ppi)
scope=original  矢量源：insert_pdf 整页搬运 / 按 ppi 栅格化
                位图源：装进 PDF 页 / 保源像素网格
                带 override 的图：worker 先 savefig 成中间 PDF，再走上面两条
```

父进程只有 flask + pymupdf（没有 matplotlib、没有 Pillow）。这决定了两种新格式的命：

* **TIFF 是位图**：上面每一条路的末端都有一个 `Pixmap`，把它写成 TIFF 只差一个编码器。
  PyMuPDF 的 `Pixmap.save()` 不认 TIFF，`pil_save()` 要 Pillow——所以编码器自己写
  （`tavotto/tiffwrite.py`，`struct` + `zlib`，一百多行），产物由 Pillow / libtiff /
  PyMuPDF 独立解码对拍。**TIFF 与 PNG 出自同一个 `get_pixmap` 调用序列**，像素逐个相同，
  不是"记得要一致"。
* **EPS 是 PostScript**：PyMuPDF 写不出它（MuPDF 的 `ps` 输出是分带位图，不是矢量）。
  唯一写得出真矢量 EPS 的是 worker 侧的 matplotlib——而 worker 只认识**它自己跑出来的
  Figure**。所以 EPS 只在「按原图导出一张引擎能重新运行的图」时存在。

## 2. EPS：如实说给不出，而不是伪称矢量

`exportreq.FORMATS` 上方那句注释从第一天就在：「不许在这里加一个当前管线给不出真矢量的
格式」。EPS 与它的关系是：**有一条路给得出真矢量，另外两条给不出**。被否掉的三个做法：

* **栅格化后裹一层 PS**（`Pixmap.save(..., "ps")`）：扩展名说矢量、里面是位图，期刊的
  投稿系统会收下然后印出一张糊图。这正是 §8 禁止的事。
* **PDF → EPS 外部转换**（Ghostscript / `pdftops`）：引入一个我们不打包、不锁版本、
  用户机器上未必有的依赖，两台电脑导出同一张图会得到两个不一样的文件。
* **不加 EPS**：产品所有者明确要它，且它在 matplotlib 用户的世界里是真实需求（不少
  期刊系统只收 EPS/TIFF）。

所以：`scope=canvas` 里的 EPS 逐项报 `eps_not_for_canvas`，`scope=original` 里没有脚本的
图报 `eps_needs_script`，其余格式照常交付。两个 code 进 `exportjob.ERROR_CODES` 与两份
`errors.json`（`test_error_codes.py` 看护双语与占位符）。界面在勾选那一刻就禁用了它并说原因
（`lib/exportRequest.epsAvailability()`，判据与后端 `_serialize_figure()` 的前提逐条对应：
runtime 素材放行，磁盘面板看素材清单里的 `script`），`buildExportRequest()` 在不可用时
不把它放进请求——后端那两个 code 是老客户端 / 脚本直接 POST 时的兜底。

### 2b. 「一个作业 = 一份快照」延伸到 EPS

磁盘图和脚本可能来自两个时刻。旧实现让所有格式跟随 EPS 一起重画。
第 6 节修订了这条规则，所有格式跟随画布选中的来源。

### 2c. EPS 的已知限制（写进界面，不静默）

* **不支持透明度**：matplotlib 的 PS 后端把半透明元素画成不透明（它自己会打一条日志）。
  格式按钮下的提示写着「不支持透明度」，`transparent` 开关本来就只对位图起作用。
* **文字按 Type 42 嵌入**（`figsession.export_font_context`，与 PDF 同一条 T-122 纪律）。
* **画布标注**按第 5 节叠加，遇到无法表达的透明度按该节处理。

## 3. TIFF：无损、带 dpi、不编造密度

* 压缩选 **Deflate（tag 8）**而不是 LZW：纯 Python 的 LZW 逐字节编一张 600 ppi 的整页要
  几十秒，Deflate 由 zlib 的 C 实现完成；所有主流读取端都认 8。worker 直连那条路由
  matplotlib 经 Pillow 写，Pillow 的缺省是**不压缩**，`figsession.TIFF_PIL_KWARGS` 钉成
  `tiff_adobe_deflate`——两条路出来的文件同一种压缩。
* 分辨率标签：画布与矢量源栅格化写 ppi；位图源**只写源文件自己声明过的**（`_declared_density`
  只认 `dpi_source == "metadata"`）。`assumed` 是我们按扩展名猜的（PNG 600 / 其余 300），
  猜的数写进用户的文件之后就成了"文件说的"，下一个读它的人分不出来。没有就写
  `ResolutionUnit = 1`（TIFF 自己表达「没有绝对单位」的写法；整组不写的话 Pillow 会按默认值
  报 1 dpi）。
* RGBA 写 `ExtraSamples = 2`（非预乘），与 PyMuPDF / PNG 的像素语义一致。
* 位图源没有「逐字节复制」这一档：源是 PNG/JPEG 时容器必换，像素网格照搬、不重采样。

内置 runtime（`packaging/runtime-lock.json`）里的 Pillow 12.3 wheel 自带 libtiff，
`tiff_adobe_deflate` 在两个平台都可用；本机 worker 解释器实测 `PIL.features.check("libtiff")`
为真。

## 4. 看护

* `tests/test_export_request.py`：枚举、顺序、PPI 规则、`.tif` 别名；golden
  `tests/golden/filename_vectors.json` 多了 eps / tif / tiff 的 strip / output_name / dedupe 向量，
  vitest 侧同一份。
* `tests/test_tiffwrite.py` + `tests/support/tiffcheck.py`：独立读取端（与写入端无共享代码）
  + Pillow 第三把尺；多 strip、行填充、未知密度、标签升序。
* `tests/test_export_pipeline.py`：画布 TIFF 与 PNG 逐像素相同、透明 alpha、矢量源按 ppi、
  位图源保网格 + 只写声明过的密度、画布 EPS 逐项失败、无脚本 EPS 逐项失败、有脚本时 EPS
  来自 worker 且与选中的 PDF 重画帧同次执行、未编辑的 PDF 单独交付时不碰 worker。
* `tests/test_worker_roundtrip.py`：真 matplotlib 出 EPS（DSC 头、BoundingBox、Type 42）与
  TIFF（Deflate、dpi 标签、zlib 解得开）。
* `web/src/lib/exportRequest.test.ts` / `ExportDialog.test.tsx`：可用性闭集、请求不带不可用的
  EPS、只勾 EPS 切画布时按钮灰、TIFF 让分辨率行出现。

## 5. 补记（2026-10-31，QA-WIN-20）：带画布标注的原图 EPS = 外层 EPS 叠加

单图编辑里画布上的文字 / 箭头 / 形状要随原图一起导出（`original.objects`，后端 `_export_produce_original_annotated`）。PDF / SVG / PNG / TIFF 由 RenderCore 合成；
EPS 仍然**只有 worker 的 matplotlib 写得出原图**（§1 不变），所以：

1. worker 照旧出原图 EPS（含 `eps_needs_script` / `eps_needs_live_figure` 等原有逐项失败码）；
2. 父进程写一个**外层 EPS**（`engine/epsoverlay.py`）：DSC 头（`BoundingBox` = 图幅），按 Adobe EPSF 嵌入惯例把原图 EPS **原样**放进
   `%%BeginDocument` … `%%EndDocument`（前后保存 / 恢复 VM、字典栈、操作数栈，`/showpage {} def`，裁到嵌入 EPS 的包围盒）；
3. 其后叠标注：`rendercore/epswriter.py` 把 `plan.compile_page` 为同一组标注编出的 IR（路径、填充 / 描边 / 线型 / 裁剪 / 变换、已排好的字形轮廓）写成 PostScript 运算符。
   几何只取这一份 IR，不另写标注布局；文字是批准字体的字形轮廓路径（与 SVG 写入器的 outlines 同源），不依赖 PS 字体。

PostScript 没有透明：标注含常量 alpha<1、透明组、位图、外来页时，EPS 这一项逐项失败 `eps_annotations_unsupported`（params `operation`），其余格式照常交付，**不静默丢标注、
不静默变不透明**。**不使用 Ghostscript 或任何外部转换程序**（Artifex 双许可会重新引入商业版阻断项，`docs/legal/COMMERCIAL_EDITION_RIGHTS_POLICY.md`；与 ADR 0072 去 PyMuPDF 同因）；
RenderCore 能力表里整版画布的 `eps` 仍是 `unsupported`，EPS 叠加只服务这一条原图路径。
看护：`tests/test_export_original_annotations.py`（外层结构 / 原样嵌入 / 无位图运算符 / 半透明逐项失败；本机有 gs 时**仅在测试里**把 EPS 栅格化与同请求的 PNG 比标注区域）。

## 6. 补记（2026-12-14）加选 EPS 时仍按画布选中的图交付

旧做法让未编辑的 PDF、位图随 EPS 一起重画。如果用户保留了原件，而脚本后来改了数据或样式，
仅多勾一个格式就会把所有成品换成另一张图。裁剪和标注也会落在错误的内容上。

用户已选重画帧、图内有编辑或使用运行时素材时，导出沿用同一份执行回执。选中磁盘原件时先冻结原件，
PDF、PNG、TIFF、SVG 继续使用这份来源。只有要写 EPS 时才检查已经运行的 Figure。能用已绑定的快照时核对回执，
否则按原件的保存方式生成未裁剪的候选图，用既有的零编辑核验比较图幅和像素。通过后，由同一次执行序列化矢量 EPS。
核验与序列化之间运行了新脚本，或候选图不符，只让 EPS 一项报告 `eps_source_unverified`。不启动冷脚本。

上述规则也适用于加了留白、蒙版和标注的原图。由 `tests/test_script_backed_policy.py` 用真实脚本和原件对拍。

磁盘 PDF 自动配上的 SVG 只负责 SVG 那一项。用户明确选了文档快照时才以快照中的 PDF 为准。
核对 PDF 时保留 RGBA，防止白底遮住下层标注。读取旧的自动配对时也要核对，因为早期记录只在白底上比过。

若脚本只在保存某种格式时指定了底色，复现原件时沿用那次保存的底色、边色与透明设置。
未填色处在 EPS 里也可留空。半透明的画纸会被 PostScript 画成实色，这一项报告
`eps_background_unsupported`，其余格式继续交付。由 `tests/test_export_svg.py` 覆盖多格式、
替换磁盘原件和旧版透明度核对。

## 修订 2026-12-27：没有活 Figure 时重放并核对

打开项目改为显示存档画面、不再重跑脚本之后，重启后不进图直接导 EPS 全部失败（1.0.3 能导，是回退）。
裁定：导出作业自己用一次性 safe worker 跑一遍脚本、套上修改，**核对与保存版本 / 磁盘原件 / 字节绑定的归档 SVG
是同一幅画**才出 EPS；核不上或起不来只让 EPS 逐项失败。图里有用户回调（`svg_strict_blocker`）时不重放出 EPS：
核对的绘制与写出 EPS 的绘制是两次。#1185 要保住的「同一次作业各格式同一基准、脚本或数据变了
不当原图导出」由核对保证。细则见 `docs/rules/backend/export-pipeline.md`「EPS 重放」。
