---
level: improvement
area: canvas
---
## [en] Switching figures no longer stalls while another figure is starting up

When one figure is cold-starting its background Python session, rendering or editing other already-open figures no longer waits behind it, and multiple figures can start up concurrently within the pool's session limit.

## [zh] 某张图冷启动时不再阻塞其他图的渲染与切换

当某张图正在冷启动后台渲染会话时，切换或编辑其他已打开的图不再被全局池锁挡住等待；多张图也可在会话上限内并发启动。
