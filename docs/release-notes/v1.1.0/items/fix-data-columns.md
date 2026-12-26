---
level: fix
area: data-figure
---
## [en] Data figures no longer misread rows and columns

Error columns pair with their values. Summary rows such as Mean, SEM and n, time points under group names and repeated x columns are no longer plotted as data, groups named once stay separate and different units get separate axes. Cyclic curves follow measurement order, long legends move right, and a column like Sample can be the x axis when it has few, well-repeated values. An AI-suggested stacked bar chart, which could treat a missing value as 0, is now offered only when every part has a value.

## [zh] 数据出图不再误读列和行

误差列正确配对成误差棒；Mean、SEM、n 等汇总行、组名下的时间点和重复的横轴列不再当作数据；只写一次的组名按组分开；不同单位不再同轴；循环曲线按测量顺序连线，长图例移到右侧。「Sample」这类列在取值少且重复足够时可作横轴。AI 推荐的堆叠柱形图此前可能把缺失值按 0 绘制，现在各部分数值齐全时才给出。
