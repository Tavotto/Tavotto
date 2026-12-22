---
level: fix
area: export
---
## [en] An interrupted write to original files no longer risks overwriting a newer version

Fixed an issue where, if writing back to the original files was interrupted, an older backup could overwrite a newer version just saved by another program.

## [zh] 写回原始文件中断时，不再可能覆盖较新的版本

修复了写回原始文件中断时，较旧的备份可能覆盖其他程序刚保存的较新版本的问题。
