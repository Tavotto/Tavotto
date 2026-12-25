---
level: fix
area: export
---
## [en] Writing styles to an R script again after you add a step

If you wrote styles to an R script, then added your own line such as `p <- p + labs(...)` after the Tavotto adjustment block, writing again stopped with a message about consecutive top-level assignments. It now works; the existing block and your line are left as they are.

## [zh] 在 R 脚本里追加语句后可以再次写入样式

此前将样式写入 R 脚本后，如果在 Tavotto 调整段后面自行追加 `p <- p + labs(...)` 一类语句，再次写入会失败并提示赋值语句不连续。现在可以正常写入，原有调整段和您追加的语句均保持不变。
