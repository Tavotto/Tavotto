---
level: breaking
area: other
---
## [en] Scripts now run from their own folder without asking

Before, when the project folder and the script’s folder held different matching data files, you were asked where to run. Now the script runs in its own folder, as Python would, and the run record says so, which may change which data is used. To use the project root instead, change the run folder in the render environment settings. Other unclear cases still ask.

## [zh] 两处都有匹配数据时，默认在脚本目录运行

以前，项目文件夹与脚本文件夹都有匹配但内容不同的数据文件时，会询问在哪里运行。现在直接在脚本文件夹运行（与 Python 一致）并记入运行记录，使用的数据可能因此不同。想换成项目根目录，可在渲染环境里改运行目录。其他不明确的情况仍会询问。
