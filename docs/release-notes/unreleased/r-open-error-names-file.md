---
level: fix
area: r
---
## [en] R errors now name the file that could not be opened

When an R script reads a file that does not exist, or saves into a folder that does not exist, the session card used to show only “cannot open the connection”. It now also shows the message R gives for the file, including its name.

## [zh] R 脚本打不开文件时，会显示是哪个文件

R 脚本读取不存在的文件，或向不存在的文件夹保存结果时，会话卡片以前只显示“cannot open the connection”（中文版 R 显示“无法打开链结”）。现在会一并显示 R 给出的说明，其中写有该文件的名称。
