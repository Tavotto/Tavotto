---
level: fix
area: platform
---
## [en] Windows no longer keeps leftovers from interrupted R write-backs

If Tavotto was force-closed while it was checking a change against your R script on Windows, the temporary isolation profile it had created stayed in your user folder. Tavotto now removes such leftovers the next time it runs that check.

## [zh] Windows 上不再遗留中断的 R 写回产生的临时配置

在 Windows 上，如果 Tavotto 正在用您的 R 脚本核对修改时被强制结束，它建立的临时隔离配置会留在您的用户目录中。现在，Tavotto 会在下一次进行这项核对时清除这类遗留。
