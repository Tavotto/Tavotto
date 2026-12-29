---
level: fix
area: platform
---
## [en] Updates on Windows no longer leave installers behind

On Windows, each in-app update left a copy of the installer, about 210 MB, in the system temporary folder. Tavotto now removes these copies when it starts, including those left by earlier versions.

## [zh] Windows 更新后不再残留安装包

在 Windows 上，每次在应用内更新后，系统临时文件夹中都会留下一份约 210 MB 的安装包。现在 Tavotto 会在启动时清理，以前版本留下的也会一并清除。
