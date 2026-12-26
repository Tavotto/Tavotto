---
level: fix
area: platform
---
## [en] Uninstalling after a silent install no longer asks for a language

On Windows, if Tavotto had only ever been installed silently (with `/S`), uninstalling it showed an English "Installer Language" prompt first, and reinstalling the same version in passive mode (`/P`) stopped there until someone answered. Silent installs now record the language, so neither happens.

## [zh] 静默安装后卸载不再询问语言

在 Windows 上，如果 Tavotto 只通过静默方式（`/S`）安装过，卸载时会先弹出英文的「Installer Language」语言选择框；以被动模式（`/P`）重装同一版本也会停在这一步，直到有人应答。现在静默安装会一并记录语言，以上两种情况不再出现。
