---
level: fix
area: canvas
---

## [en] Keep background PNG redraw review from interrupting open dialogs
If another modal dialog (such as Export, Settings, or Styles) is opened while a script-backed PNG redraw or reconstruction check is still running in the background, the pending review now yields cleanly instead of popping the comparison dialog on top of the active dialog.

## [zh] 后台 PNG 重画对照不再打断已打开的对话框
当脚本重画或对照校验仍在后台运行期间用户打开了其他模态对话框（如导出、设置或样式）时，待弹出的对照确认现在会静默让位，不再叠压到正在操作的对话框之上。
