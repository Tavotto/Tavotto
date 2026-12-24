---
level: fix
area: canvas
---
## [en] The property panel shows "None" and "Mixed" where they apply

Fills without an outline, such as the band drawn by `fill_between`, were shown with a black outline color, and hollow scatter points were shown with a black fill. Both now show no color. When the points, bars or tick labels of one element have different values, for example three point colors or one semi-transparent bar, the panel used to show only the first value or the average. It now shows "Mixed".

## [zh] 属性栏如实显示「无」和「多个值」

没有描边的填充区域（例如 `fill_between` 画的色带）此前显示为黑色描边，空心散点显示为黑色填充，现在均显示为没有颜色。同一元素的各个点、各根柱或各个刻度文字取值不同时（例如三种颜色的散点，或其中一根柱半透明），此前只显示第一个值或平均值，现在显示「多个值」。
