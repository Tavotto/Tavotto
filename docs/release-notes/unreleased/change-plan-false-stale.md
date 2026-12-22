---
level: fix
area: assistant
---
## [en] A change plan is no longer marked "outdated" when you have not changed the figure

When you opened a PDF figure that has its own script and asked the assistant for a change, Tavotto could finish switching the figure to its script-drawn version just as the plan came back. The plan card then said the figure had been changed and the plan no longer matched, even though you had not touched anything, and you had to generate it again. This happened most often on slower computers. That automatic switch is now ignored when checking whether a plan still fits, and applying the plan keeps it. Plans still become outdated when you change a setting, the data file or the script.

## [zh] 没改过图，修改方案不再被误判为「已过期」

打开带脚本的 PDF 图并让助手改图时，方案刚回来，Tavotto 恰好把这张图换成了脚本重画的版本。方案卡随即提示「原图改过了，这版对不上」，其实你什么都没动，只能重新生成。电脑较慢时更容易遇到。现在核对方案是否仍然适用时不再计入这一步自动切换，应用方案时也会保留它；你改了设置、换了数据文件或改了脚本，方案仍会提示已过期。
