---
level: fix
area: export
---
## [en] An interrupted write to original files no longer risks overwriting a newer version

If writing back to the original files was interrupted while another program had just changed one of them and the file could not be read, the older backup could be restored over the newer version. Tavotto now restores a backup only when it can confirm that the file is still the one it wrote; otherwise it leaves the file as it is and keeps the backup.

## [zh] 写回原始文件中断时，不再可能覆盖较新的版本

修复了写回原始文件中断时，若文件恰好被其他程序修改且暂时无法读取，较旧的备份可能覆盖较新版本的问题。现在仅在确认文件仍为本次写入的版本时才会恢复备份，否则保留文件现状，备份也会保留。
