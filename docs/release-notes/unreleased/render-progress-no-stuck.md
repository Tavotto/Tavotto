---
level: fix
area: interface
---
## [en] Preparing indicator no longer gets stuck

The "Preparing figure" indicator could stay on after a connection drop, even though the figure had finished. It now clears once the request ends or the connection is restored.

## [zh] 「正在准备图」不再一直停留

连接中断后，即使图已处理完，左侧的「正在准备图」仍可能一直显示。现在请求结束或连接恢复后，这一提示会自动消失。
