---
level: improvement
area: platform
---
## [en] Two copies of Tavotto activating at the same moment now share one device

If two Tavotto processes activated a license for the first time at the same moment, each could create its own device key and use up two device slots. They now wait for each other and share one key.

## [zh] 两个 Tavotto 同时首次激活时，只占用一个设备名额

两个 Tavotto 进程恰好同时首次激活时，过去可能各自生成一把设备密钥，占用两个设备名额；现在会依次进行，共用同一把密钥。
