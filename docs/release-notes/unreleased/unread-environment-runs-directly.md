---
level: improvement
area: platform
---
## [en] Scripts run directly when Tavotto cannot tell in advance whether a library is missing

In some Python environments, Tavotto cannot tell before a run whether every library is installed. It used to say that the source of a library could not be determined. It now runs the script as usual, and if a library really is missing, it names the library and offers to install it.

## [zh] 无法预先判断是否缺库时，直接运行脚本

在部分 Python 环境中，Tavotto 无法在运行前确认所需的库是否齐全，此前会提示「库的来源暂时无法确定」。现在会照常运行；如果确实缺少某个库，会指明名称并提供安装。
