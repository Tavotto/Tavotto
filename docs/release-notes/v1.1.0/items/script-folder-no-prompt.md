---
level: breaking
area: other
---
## [en] Scripts now run from their own folder without asking

Before, when a script searched for data with a wildcard such as `*.csv` and the project folder and the script’s folder matched different files, you were asked where to run. Now the script runs in its own folder, as Python would, and the run record says so, which may change which data is used. To use the project root instead, change the run folder in the render environment settings. Other unclear cases still ask.

## [zh] 按通配符找数据且两处不同时，默认在脚本目录运行

以前，脚本用通配符（例如 `*.csv`）查找数据，而项目文件夹与脚本文件夹匹配到不同的文件时，会询问在哪里运行。现在直接在脚本文件夹运行（与 Python 一致）并记入运行记录，使用的数据可能因此不同。想换成项目根目录，可在渲染环境里改运行目录。其他不明确的情况仍会询问。
