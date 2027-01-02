---
level: fix
area: export
---
## [en] The edited Python script can be exported after elements are removed from the script

If you had edited a text or colorbar in Tavotto and the script later stopped drawing it, exporting the edited Python script failed, while the image formats were exported normally. The script is now exported with the remaining edits, and the edits that no longer match anything are reported as not written.

## [zh] 脚本删去部分元素后，仍可导出修改后的 Python 脚本

如果在 Tavotto 中修改过某段文字或色条，之后脚本不再绘制它，导出修改后的 Python 脚本会失败，而图片格式可以正常导出。现在脚本会带着其余修改正常导出，已找不到对应元素的修改会列为未写入。
