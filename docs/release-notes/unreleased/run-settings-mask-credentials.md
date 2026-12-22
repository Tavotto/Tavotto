---
level: security
area: agents
---
## [en] The plugin hides credentials in run settings

When the plugin reads a script's run arguments and environment variables, passwords, keys and tokens it can recognise are shown as *** and are no longer sent to the AI. The saved values do not change. A value that does not look like a credential, by name or content, is still shown.

## [zh] 插件查看运行参数时遮住口令

经插件查看脚本的运行参数和环境变量时，能识别出的口令、密钥和令牌会显示为 ***，不再发给 AI。保存的原值不受影响。名称和内容都看不出是口令的，仍会照常显示。
