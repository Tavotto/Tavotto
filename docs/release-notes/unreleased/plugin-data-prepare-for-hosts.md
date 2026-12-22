---
level: feature
area: agents
---
## [en] Editor assistants can tidy messy data files

The Tavotto plugin for Codex and other AI editors now has a `tavotto_data_prepare` tool. When a data file cannot be plotted as it is (several tables on one sheet, a trajectory, an instrument export), the assistant in your editor writes a script that turns it into one tidy table. Tavotto runs and checks that script on your computer in the same way as data preparation in the desktop app. Nothing is added to your project until you have seen a preview and agreed; then the script and the tidy table are created as new files, and the original data file is left unchanged. What the assistant sees is the file's column names, its first rows and the script's results.

## [zh] 编辑器里的助手可以整理不规整的数据文件

Codex 等 AI 编辑器中的 Tavotto 插件新增 `tavotto_data_prepare` 工具。当数据文件无法直接用于绘图时（一张工作表内有多块表、轨迹文件、仪器导出文件等），由编辑器中的助手编写脚本，将其整理为一张规整的表。Tavotto 在您的电脑上运行并检查该脚本，方式与桌面应用中的数据整理相同。在您查看预览并同意之前，项目中不会新增任何内容；同意后，脚本与整理好的表以新文件的形式创建，原始数据文件保持不变。助手能看到的是文件的列名、开头几行以及脚本的运行结果。
