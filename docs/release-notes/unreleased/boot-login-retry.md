---
level: fix
area: platform
---
## [en] A dropped connection at startup no longer forces you to reopen the app

If the sign-in request between the window and the local Tavotto service was dropped while the app was starting, the window stopped at an error page, and "Reload" could not get past it. Tavotto now retries the request automatically. If it still fails, "Reload" continues the startup once the connection works again.

## [zh] 启动时连接中断后，不必再重新打开应用

启动过程中，如果窗口与本机 Tavotto 服务之间的登录请求中断，窗口会停在错误页，点击「重新加载」也无法进入。现在 Tavotto 会自动重试；如果仍未成功，连接恢复后点击「重新加载」即可继续启动。
