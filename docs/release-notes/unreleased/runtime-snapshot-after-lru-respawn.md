---
level: fix
area: export
---
## [en] Autosave keeps SVG snapshots for runtime figures after background restarts

In projects with many scripts, a runtime figure captured from `plt.show()` could be evicted from the worker pool and reloaded during preview or PDF export. Subsequent autosaves then repeatedly failed to store its SVG snapshot, leaving the figure without a cached snapshot for cold SVG export. Autosave now archives the live worker snapshot without altering the explicit-run source marker.

## [zh] 脚本被后台回收重拉后，自动保存仍会保留运行图的 SVG 快照

在包含多个脚本的项目中，通过 `plt.show()` 捕获的运行图在后台进程被回收后，若因预览或 PDF 导出重新拉起，此后每次自动保存都会反复保存快照失败，导致重启后导出 SVG 缺少可用快照。现在自动保存会正常归档当前进程的快照，不再反复报错，也不改动显式运行记录的来源标记。
