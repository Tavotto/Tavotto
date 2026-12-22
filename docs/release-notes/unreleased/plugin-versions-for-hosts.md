---
level: feature
area: agents
---
## [en] Editor assistants can save, list and restore layout versions

The Tavotto plugin for Codex and other AI editors now has a `tavotto_versions` tool. It saves a named version of a multi-figure layout, lists the versions on the layout's timeline, and restores one. It uses the same version timeline as Save Version in the Tavotto desktop app, so a version saved from either side shows up on the other. Restoring asks for your confirmation first, shows which version it will restore to, and saves the current layout as a "before restore" version so the change can be undone. A layout that has never been saved from the desktop app has no timeline yet; open and save it once in Tavotto first.

## [zh] 编辑器里的助手可以保存、列出和恢复排版版本

Codex 等 AI 编辑器中的 Tavotto 插件新增 `tavotto_versions` 工具，可以为多图排版保存一个命名版本、列出排版时间线上的版本，并恢复其中一个。它与 Tavotto 桌面应用使用同一条版本时间线，在任一端保存的版本都会出现在另一端。恢复前会先请您确认并说明将恢复到哪个版本，同时把当前排版保存为「恢复前」版本，以便撤销。从未在桌面应用中保存过的排版还没有时间线，请先在 Tavotto 中打开并保存一次。
