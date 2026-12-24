---
level: fix
area: platform
---
## [en] Scripts run in your own Python no longer fail when the data folder path is long on Windows

On Windows, when Tavotto's data folder was in a very deep location, some scripts that run in your own Python produced no figure. Tavotto now uses shorter paths there, so these scripts can run normally.

## [zh] Windows 上数据文件夹路径较长时，用自己的 Python 运行脚本不再失败

在 Windows 上，如果 Tavotto 的数据文件夹位置很深，用您自己的 Python 运行的部分脚本会无法出图。现在 Tavotto 在这里使用更短的路径，这些脚本可以正常运行。
