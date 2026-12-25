---
level: improvement
area: canvas
---
## [en] Multi-panel figures with dense tick labels refresh faster

Opening or editing a multi-panel figure with many tick labels or a multi-family font fallback chain previously repeated the same font lookup and file stat checks across every text element during each render. Tavotto now reuses resolved font lookups and element indices within a single measurement pass while keeping the rendered figure and inspector metadata unchanged, and clears the cache as soon as the pass ends or font settings change.

## [zh] 多面板密集刻度图的刷新更流畅

打开或编辑包含大量刻度标签或多族字体回退链的多面板图时，每次渲染都会为每个文字元素重复执行字体链解析与字体文件状态检查。现在单次测量过程内会复用已解析的字体结果与元素索引，在渲染画面和属性面板信息完全不变的前提下减少冗余查找，并在单次测量结束或字体配置变化后立即失效。
