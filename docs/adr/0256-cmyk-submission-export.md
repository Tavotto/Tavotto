# ADR 0256：投稿核对保存时转为 CMYK

日期：2026-12-25 · 状态：**Proposed** · 编号：0256，已用 `adr-reserve.py` 预留。

## 问题

只收 CMYK 的刊（ADR 0218 第 4 期 `color_mode`，rev36 实测 454 本，其中必须 / 未说明 204 本），投稿核对只能提示
「需另行转换」：画布导出是 RGB（ADR 0216），用户得换别的软件转一遍，矢量与文字常常在那一步丢掉。

## 决定（维护者）

* 这类刊在投稿核对保存时**自动**存成 CMYK，颜色略有变化这件事写在原有那一行上；起步页可改回 RGB。
  用户画布、预览、普通导出、工程文件不变；导出对话框不改。
* PDF 与 TIFF 支持，PNG 不支持。个别 PDF 素材转不了时仍存 RGB，并照实写明。
* 目标是 FOGRA39 涂布纸条件；PDF 保持矢量、文字与字体；中性色只用黑版。
* 「只限印刷版要 CMYK」的刊不自动转。

## 实现

* **只在投稿核对**：`/api/pro/submission-check/export/start` 接受布尔 `cmyk`，置在 `ExportJob` 上。它不在
  `ExportRequest` 里，`/api/export/start` 读不到；不带它时导出字节与从前相同。
* **转换在作业内、发布前**（`engine/cmykexport.py` → `rendercore/cmyk.py`）：写到旁边的临时文件，成功才换上。
  任何一步失败整份交付原来的 RGB 文件，不产出半转的文件。
* **PDF**：pikepdf 改写页面与嵌套内容流里的颜色运算符、行内图、图片（含 JPEG、Indexed）、shading（函数与网格）、
  图案、透明组、注释外观；换色用 Pillow `ImageCms`（相对色度 + 黑点补偿）。灰与 CMYK 原样。认不出的写法
  （Lab、专色底下是 RGB、叠印、非 Normal / Compatible / Multiply 的混合模式、带 RGB 的亮度软蒙版等）整份放弃。
  写 OutputIntent；存完重开核验：无残留 RGB、页框、文字指令、字体与字体文件不变。画布文字附件按新页面指纹重挂。
* **源色彩空间不许丢**：带 ICC / CalRGB 的颜色一律先按它自己的参数换算，「中性色只用黑版」也一样；说不准的（带配置文件的
  行内图、没有资源表又被几处不同颜色空间引用的表单）整份不转。按 sRGB 硬算会悄悄出错色，却照样量得出「是 CMYK」。
* **TIFF**：逐条带转换，透明处先合成白底，保留分辨率，嵌 ICC。
* **中性色**：r = g = b 只用黑版。K 取与四色转换**同明度**的那一档，不用 `K = 1 − 灰度`：后者在涂布纸上明显偏浅，
  位图里恰好 r = g = b 的像素会与差一级的像素分出深浅斑点。单黑版压不到四色黑那么深，暗部线性压进 K100 以内。
* **结论只认成品**：作业回执的 `color_space` 由打开成品量出（`cmyk.measure`）。全部成品是 CMYK 才「符合」，
  任何一张仍是 RGB 按图点名，回执没给不下结论。
* **配置文件**：`resources/icc/ISOcoated_v2_300_bas.ICC`（basICColor，zlib 许可证），来源与 sha256 见同目录 README。

## 代价与取舍

* 每个 CMYK 文件嵌一份约 1 MB 的配置文件：矢量小图实测多约 0.8 MB；TIFF 另因四通道变大。
* 总墨量上限 300% 由配置文件保证换色出来的颜色；源文件里原有的 CMYK 不改。
* 起步页为了知道要不要给「色彩」那一行，多一个只读端点 `/api/pro/submission-check/color-mode`。
* 不做：普通导出的 CMYK 选项、PNG / SVG / EPS、叠印与专色、按刊选不同印刷条件。

## 验证

真实导出（matplotlib 曲线、imshow 位图、gouraud 渐变、半透明、hatch、JPEG、混排画布）× PDF / TIFF：残留 RGB
为 0、`pdftotext` 与 `pdffonts` 结果不变、仍是矢量；按 FOGRA39 渲回屏幕与「原图经 sRGB→CMYK→sRGB」比，
平均差 0.2–2.2（0–255）。看护 `tests/test_cmyk_export.py`。
