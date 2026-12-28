---
level: fix
area: export
---
## [en] Exporting several figures of one script one by one runs it once

When an export has to run a script again (for example right after reopening a project), figures from
the same script that are exported one after another now share that run instead of running the script
once per figure. On Windows, projects whose scripts run in their own folder still run the script for
each figure, so that the folder can be renamed right after an export.

## [zh] 逐张导出同一脚本的多张图时只运行一次脚本

导出需要重新运行脚本时（例如刚重新打开项目），接连单独导出的同一脚本的图现在共用这一次运行，不再每张各运行一遍。Windows 上在脚本所在文件夹中运行的项目仍逐张运行，以便导出后可以立即重命名文件夹。
