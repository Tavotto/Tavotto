---
level: feature
area: r
---
## [en] R scripts can be pointed to data that has moved

When “Run with R” fails because a data file is no longer where the script looks for it, Tavotto now shows “Data file not found”, as it already does for Python. Point to the file once and the script runs again. The location is remembered for this project, neither the script nor the project's files are changed, and saving edits back to the script uses the same data.

A complete path written into the script, such as one from another computer, still has to be corrected in the script.

## [zh] R 脚本找不到数据文件时，可以指定新位置

用 R 运行脚本时，如果数据文件已不在原位置，现在会与 Python 一样显示“找不到数据文件”。指定一次后，脚本会自动重新运行。Tavotto 会在本项目内记住这个位置，不修改脚本，也不向项目文件夹添加数据；把修改存回脚本时，使用的也是同一份数据。

脚本中写死的完整路径（例如其他电脑上的路径），仍需在脚本中修改。
