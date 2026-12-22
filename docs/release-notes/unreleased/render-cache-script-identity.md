---
level: fix
area: canvas
---
## [en] Scripts with similar names in one project no longer show each other's figure

When a project held scripts whose names differed only by punctuation, such as `series 1.py` and `series_1.py`, or very long names sharing the same beginning, Tavotto could reuse the same cache folder for both and display the wrong figure. Each script now gets its own cache folder, so every figure you open is the one its script drew.

## [zh] 同一项目中名称相近的脚本不再显示彼此的图

项目中如果有名称只差标点的脚本（例如 `series 1.py` 和 `series_1.py`），或名称很长且开头相同的脚本，此前可能会共用缓存，显示成另一个脚本的图。现在每个脚本使用各自的缓存，打开的图就是该脚本绘制的图。
