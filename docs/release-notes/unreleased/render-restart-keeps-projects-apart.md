---
level: fix
area: canvas
---
## [en] Figures with the same name in two projects no longer get mixed up after the renderer restarts

If the background renderer stopped unexpectedly while two projects with a figure of the same name were open, one project could then show or export the other project's figure, with no error message. Each project now always gets its own figure back after a restart.

## [zh] 渲染服务重启后，不同项目中的同名图不再混淆

同时打开两个含有同名图的项目时，如果后台渲染服务意外退出并重新启动，其中一个项目可能显示或导出另一个项目的图，且没有任何提示。现在，渲染服务重启后，每个项目都会恢复为自己的图。
