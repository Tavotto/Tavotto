---
level: security
area: platform
---
## [en] In-app updates confirm the package really is the announced version

The desktop app already accepted only update packages signed by Tavotto. It now also checks that the signed package is the version being offered, so a compromised download server cannot pass off an older genuine release as a new one. If the versions differ, the package is not installed and the app tries the next download source.

## [zh] 应用内更新会核对安装包的真实版本

桌面版原本只接受由 Tavotto 签名的更新包，现在还会核对该安装包是否确为所提示的版本，避免下载服务器遭到入侵时，以旧版本冒充新版本。若版本不一致，应用不会安装该更新包，并会尝试下一个下载来源。
