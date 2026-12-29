---
level: fix
area: assistant
---
## [en] “Make editable version” works with an API key connection

If the only AI you had connected used an API key, making an editable version of a script always failed because Tavotto looked for Codex instead. It now uses the AI you have connected and selected, the same one that edits your figures.

## [zh] 只用 API Key 连接 AI 时，可以「生成可编辑版本」

如果只通过 API Key 连接了 AI，「生成可编辑版本」以前会去找未安装的 Codex，因此总是失败。现在会使用您已连接并选中的 AI，与改图时使用的一致。
