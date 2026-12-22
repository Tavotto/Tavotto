---
level: fix
area: export
---
## [en] Files changed by another program right after a write-back are no longer treated as Tavotto's version

Fixed an issue where an original file changed or removed by another program right after Tavotto wrote it could be recorded as the version Tavotto had written, or make a completed write-back report an error.

## [zh] 写回后随即被其他程序修改的文件，不再被当作 Tavotto 写入的版本

修复了原始文件在写回后随即被其他程序修改或删除时，可能被误记为 Tavotto 写入的版本，或使已完成的写回显示失败的问题。
