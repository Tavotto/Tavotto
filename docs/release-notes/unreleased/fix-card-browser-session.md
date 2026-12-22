---
level: breaking
area: fix-ai
---
## [en] Repair confirmation cards are answered in the browser that started the repair

In the browser version, the buttons on an AI repair confirmation card now work only in the browser that started that repair. If you switch browsers or clear cookies while a card is waiting, stop the repair and start it again. Scripts that answered these cards with the local credential header need to sign in as a page first. The desktop app is unchanged.

## [zh] 修复确认卡在发起修复的浏览器里回答

浏览器版中，AI 修复确认卡上的按钮现在只在发起这次修复的浏览器里生效。卡片等待期间如果换了浏览器或清除了 Cookie，请停止后重新发起修复。此前用本机凭据请求头回答卡片的脚本，需要先以页面身份登录。桌面版没有变化。
