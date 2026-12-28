---
level: fix
area: data-figure
---
## [en] Bland–Altman plots no longer attach a bias or limits that belong elsewhere

When the bias and limits of agreement were in a different unit from the differences (V against mV), or were labelled for another group, the lines were still drawn on the plot at the wrong height. These lines are now drawn only when their unit and group match the differences. Otherwise the plot shows the points alone.

## [zh] Bland-Altman 图不再画上单位或分组不符的偏倚与一致性界限

偏倚和一致性界限的单位与差值不同（例如 V 与 mV），或标明属于另一组时，此前仍会画在图上，位置有误。现在只有单位和分组都与差值一致时才画这三条线，否则只画数据点。
