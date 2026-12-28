---
level: breaking
area: platform
---
## [en] Scripts that read back, rename or replace their own files now open as editable figures

Tavotto now runs a script in a temporary copy of its project, so scripts that save a figure and read it back, or that rename and replace files, run to completion and stay editable. Data files the script writes are placed back in your project when it finishes. If you changed the same file in the meantime, your version is kept and the script's version is saved next to it with "_script" in the name. An existing file is backed up before it is replaced. Figures the script saves are not written to the project, including for scripts that Tavotto previously had to run directly with your own Python; use Export instead. Projects larger than 2 GB or with more than 50,000 files run as before.

## [zh] 会读回、改名或替换自己文件的脚本，现在也能打开并编辑

Tavotto 现在会在项目的临时副本中运行脚本。先存图再读回、或对文件改名和替换的脚本，都可以正常运行完毕，图也可以继续编辑。脚本写出的数据文件会在运行结束后放回您的项目。如果您在此期间也修改了同一个文件，会保留您的版本，脚本的版本另存在旁边，文件名带有“_script”。替换已有文件之前会先备份。脚本存的图不会写入项目，包括以前需要用您自己的 Python 直接运行的那些脚本；需要图片时请使用导出。超过 2 GB 或 5 万个文件的项目，仍按原来的方式运行。
