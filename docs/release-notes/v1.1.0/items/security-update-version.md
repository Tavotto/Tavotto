---
level: security
area: platform
---
## [en] Updates verify the package’s real version

Besides the signature, the app now checks that the package really is the announced version, so an old one cannot pose as new. On a mismatch it does not install and tries the next source.

## [zh] 应用内更新核对安装包真实版本

除签名外还核对版本是否与提示一致，避免旧版本冒充新版本；不一致时不安装并尝试下一个下载来源。
