---
level: fix
area: platform
---
## [en] Updating on Windows while an AI editor is connected no longer leaves a broken install

If an AI editor was connected to Tavotto during a manual update, the installer could fail partway and leave files missing, so Tavotto would not start. The installer now checks before changing anything and asks you to close the AI editor first.

## [zh] Windows 上连接着 AI 编辑器时更新，不再装出缺文件的软件

手动更新时如果 AI 编辑器还连着 Tavotto，安装可能中途失败并缺少文件，导致 Tavotto 无法启动。现在安装程序会在改动任何文件之前先检查，并提示您先关闭 AI 编辑器。
